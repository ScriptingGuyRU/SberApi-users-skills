# -*- coding: utf-8 -*-
"""`waybill_state` — статус ЭлППВ (электронной препроводительной ведомости) Sber API (МСП).

Python 3.8+, только стандартная библиотека. Один читающий вызов:

    GET /fintech/api/v1/encashments/waybill/{externalId}/state
        -> 200 {bankStatus (обязателен), bankComment}   (scope ENCASHMENTS_REQUEST)

Возвращает {"bank_status": str, "bank_comment": str|None}. Артефактов (файла, ссылки,
печатной формы) у домена инкассации нет — скрипт отдаёт только статус и комментарий
банка дословно (`bankComment` не пересказывается).

Зачем скрипт вообще нужен: отмена ЭлППВ доступна только ДО статуса
`RECEIVED_BY_COLLECTOR`, поэтому перед любым «отмени предание» обязан стоять этот
читающий шаг (`cancel_guidance`). Сам вызов отмены (`POST /fintech/api/v1/encashments/
waybill/cancel`) здесь не делается: он требует дайджеста и ЭП (`digestSignatures`) —
крипто-контур интеграции, а не читающий скрипт (правило 10 коллекции).

Неизвестный банком возвращённый `bankStatus` не считается ошибкой: статус возвращается
как есть, а `status_note` даёт warning-строку «его нет в карточке метода» — скрипт не
падает и не выдумывает квалификацию, которой нет в документации.

Транспорт — контракт `sber_http` (токен только из переменных окружения SBERAPI_*,
никогда не в аргументах). Каждую часть текста `ChainError` прогоняем через
`sber_http.mask` отдельно и не применяем публичный `mask` к склейке: эвристика
«любой UUID на строке со словом accessToken» на склеенной строке затёрла бы
`referenceId`, который просит поддержка (тот же паттерн `_masked_join`, что в
sber-api-payments/scripts/qr_confirm.py; импорт из соседнего скилла не делается).

CLI (из папки скилла, переменные SBERAPI_* уже настроены скиллом онбординга):

    python scripts/waybill_state.py d6177171-664d-4440-8bbb-c5065272ec6e

Коды выхода: 0 — статус получен (в том числе незнакомый enum — он в выводе);
1 — статус не получен (ошибка банка/транспорта); 2 — транспорт не настроен
(ConfigError); 3 — неверный аргумент (externalId не UUID).
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sber_http import (  # noqa: E402
    ConfigError,
    TransportError,
    get_env_config,
    mask,
    parse_notice,
    request,
)

STATE_PATH = "/fintech/api/v1/encashments/waybill/{externalId}/state"
SCOPE = "ENCASHMENTS_REQUEST"

# Ручка, за которой отмена уже невозможна (дословно из контракта cancel-encashment-waybill:
# «Отмена ЭлППВ доступна только до достижения статуса RECEIVED_BY_COLLECTOR»).
CANCEL_DEADLINE = "RECEIVED_BY_COLLECTOR"

# enum bankStatus метода get-encashment-waybill-state (get-encashment-waybill-state.md).
# Квалификация «промежуточный/финальный» — группировка документации; `UNCOMPLETED`
# стоит в группе «Окончательные (Успешные)» при неуспешном смысле — оставляем как в
# docs и называем это в references/methods.md, свою группу не выдумываем.
INTERMEDIATE = ("CREATED", "ACCEPTED", "IN_PROCESS", "RECEIVED_BY_COLLECTOR",
                "RECEIVED_BY_CC")
FINAL_UNSUCCESSFUL = ("REJECTED_BY_CLIENT",)
FINAL_SUCCESSFUL = ("COMPLETED", "UNCOMPLETED")
KNOWN_STATUSES = INTERMEDIATE + FINAL_UNSUCCESSFUL + FINAL_SUCCESSFUL

# Отменить можно только до CANCEL_DEADLINE. Полный список «до» в docs не перечислен —
# ниже наш вывод из порядка статусов (создание → приём Банком → обработка → сумку взял
# инкассатор → КЦ); расхождение фиксирует прогон на стенде (chains.md, чек-лист).
CANCELLABLE = ("CREATED", "ACCEPTED", "IN_PROCESS")

# Колонка «как сказать пользователю» (правило 5 коллекции: промежуточный ≠ исполнено).
PHRASINGS = {
    "CREATED": "ведомость создана на стороне Банка — сумку ещё не сдали",
    "ACCEPTED": "ведомость принята Банком — сумки у инкассатора ещё нет",
    "IN_PROCESS": "ведомость обрабатывается в АБС Банка — ждём",
    "RECEIVED_BY_COLLECTOR": "сумку принял инкассатор — отменить ведомость уже нельзя",
    "RECEIVED_BY_CC": "сумка в кассовом центре, идёт пересчёт и подписание",
    "REJECTED_BY_CLIENT": "ведомость отменена клиентом (финал)",
    "COMPLETED": "исполнена: пересчитана и подписана бухгалтером",
    # По группе в документации — «окончательный успешный», по смыслу — не исполнена.
    "UNCOMPLETED": "не исполнена: сумка не сдана инкассатором либо отсутствует при "
                   "приёме в КЦ — нужно обратиться в Банк",
}

ERROR_SNIPPET = 200
_SANDBOX_HINT = ("в песочнице статус зависит от externalId: "
                 "d6177171-664d-4440-8bbb-c5065272ec6e -> CREATED, "
                 "a2e6818e-a7e9-4c26-8010-8c7080716446 -> REJECTED_BY_CLIENT, "
                 "09fa985c-858a-4c6f-b78c-b5b8ba62b720 -> COMPLETED, "
                 "336ff88e-01b5-4c2a-85c5-8a427bd4fc0b -> UNAVAILABLE_RESOURCE_EXCEPTION, "
                 "любое другое валидное значение -> DATA_NOT_FOUND_EXCEPTION")

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                      r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class ChainError(Exception):
    """Статус ЭлППВ не получен. Каждая часть текста уже замашена — печатать можно как есть."""


def _masked_join(parts):
    """Собирает текст ошибки из частей, замаскированных по отдельности.

    Публичный `mask` на склейке не применяется намеренно: тело 401 приходит одной
    строкой, слово `accessToken` попадает на неё рядом с `referenceId`, и эвристика
    «UUID на строке с меткой секрета» затрёт referenceId — именно его спрашивает
    поддержка (правило 6 коллекции).
    """
    return "; ".join(mask(part) for part in parts)


def _json_body(body):
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8", "replace")
    if isinstance(body, str):
        body = body.strip()
        if not body:
            return None
        return json.loads(body)
    return body


def _raw_text(body):
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8", "replace")
    return str(body or "")


def _snippet(value, limit=ERROR_SNIPPET):
    text = value if isinstance(value, str) else str(value)
    return text[:limit]


def _error(status, body):
    """ChainError по ответу банка: cause/message/referenceId дословно, каждая часть через mask."""
    notice = parse_notice(body, details=True)
    parts = ["waybill-state: банк ответил %s" % status]
    if notice.get("cause"):
        parts.append("cause=%s" % notice["cause"])
    if notice.get("message"):
        parts.append("message=%s" % notice["message"])
    if notice.get("referenceId"):
        parts.append("referenceId=%s (его просит поддержка)" % notice["referenceId"])
    if status == 404:
        parts.append("ведомость не найдена — сверь externalId с ответом POST "
                     "/fintech/api/v1/encashments/waybill (он же id твоего создания); "
                     "это не ошибка банка. %s" % _SANDBOX_HINT)
    if status == 403:
        parts.append("в scope ссылки авторизации нет сервиса %s — нужна повторная "
                     "авторизация с расширенным набором; ACTION_ACCESS_EXCEPTION здесь "
                     "означает и «нет прав на операцию», и «запрос доступен только по "
                     "собственной организации»" % SCOPE)
    if status == 401:
        parts.append("токен не принят — обнови его по схеме скилла подключения, "
                     "значение не показывай")
    if status == 429:
        parts.append("превышен лимит домена: не чаще 5 запросов в секунду, дельта "
                     "поллинга >= 3 с")
    if status == 400:
        checks = notice.get("checks")
        if checks:
            parts.append("checks=%s" % _snippet(json.dumps(checks, ensure_ascii=False)))
        else:
            parts.append("ошибка контроля запроса — %s" % _SANDBOX_HINT)
    if status in (500, 503) and not notice.get("message"):
        parts.append("тело ответа (фрагмент): %s" % _snippet(_raw_text(body)))
    if status in (500, 503):
        parts.append("сторона Банка: один повтор, дальше referenceId + internalErrorCode "
                     "в поддержку")
    raise ChainError(_masked_join(parts))


def _default_transport():
    config = get_env_config()

    def transport(method, path, query=None, base=None, headers=None):
        return request(method, path, query=query, base=base, headers=headers,
                       config=config)

    return transport


def _check_id(external_id):
    """Нормализует externalId (UUID) и не даёт чужое значение в путь."""
    value = str(external_id or "").strip()
    if not _UUID_RE.match(value):
        raise ValueError("externalId должен быть UUID (например "
                         "d6177171-664d-4440-8bbb-c5065272ec6e — его даёт создающий "
                         "запрос ЭлППВ), получено: %s" % mask(_snippet(value, 80)))
    return value.lower()


def _as_text(value):
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text or None


def waybill_state(external_id, *, transport=None) -> dict:
    """Статус ЭлППВ по externalId (только чтение).

    Возврат: {"bank_status": str, "bank_comment": str|None}.
    transport=None -> mTLS из окружения (get_env_config/request); тесты передают мок
    `transport(method, path, *, query=None, base=None, headers=None) ->
    (status, headers, body)`.

    Незнакомый `bankStatus` возвращается как есть (квалификацию не придумываем — см.
    `status_note`). `bankComment` — дословно из ответа банка.
    """
    external = _check_id(external_id)
    if transport is None:
        transport = _default_transport()

    status, _headers, body = transport("GET", STATE_PATH.format(externalId=external))
    if status >= 400:
        _error(status, body)
    try:
        payload = _json_body(body)
    except ValueError:
        raise ChainError(_masked_join([
            "waybill-state: банк ответил %s, но тело не JSON" % status,
            _snippet(_raw_text(body))]))
    if not isinstance(payload, dict):
        raise ChainError("waybill-state: неожиданная форма ответа: %s"
                         % type(payload).__name__)

    bank_status = payload.get("bankStatus")
    if not (isinstance(bank_status, str) and bank_status.strip()):
        raise ChainError(_masked_join([
            "waybill-state: ответ %s без bankStatus — статуса ведомости нет "
            "(метод объявляет bankStatus обязательным)" % status,
            "bankComment=%s" % _snippet(payload.get("bankComment") or ""),
            "возьми детальную форму GET /fintech/api/v1/encashments/waybill/%s — "
            "там bankStatus тоже объявлен обязательным" % external]))

    return {
        "bank_status": bank_status.strip(),
        "bank_comment": _as_text(payload.get("bankComment")),
    }


def status_note(info):
    """Warning-строка про незнакомый enum статуса, либо None для известного.

    Банковский статус вне карточки метода — не наша ошибка и не «ошибка банка»:
    показываем значение как есть и говорим, что квалификации у него нет.
    """
    status = str((info or {}).get("bank_status") or "")
    if status in KNOWN_STATUSES:
        return None
    return ("банк вернул статус `%s` — его нет в карточке метода "
            "get-encashment-waybill-state: показываем как есть, промежуточный/финальный "
            "не называем, отмену не подтверждаем" % status)


def phrasing(bank_status):
    """Формулировка «как сказать пользователю» по таблице статуса."""
    status = str(bank_status or "")
    if status in PHRASINGS:
        return PHRASINGS[status]
    return ("статус `<%s>` незнаком: назови его как есть и не говори ни «сдано», "
            "ни «отменено»" % status)


def cancel_guidance(bank_status):
    """Что сказать про отмену ЭлППВ при текущем статусе (отмена — только до `RECEIVED_BY_COLLECTOR`)."""
    status = str(bank_status or "")
    if status in CANCELLABLE:
        return ("отменить ещё можно: статус `%s` до ` %s`. Сама отмена — пишущий вызов "
                "POST /fintech/api/v1/encashments/waybill/cancel с дайджестом и ЭП "
                "(digestSignatures), его делает человек/крипто-контур интеграции, "
                "а не этот скрипт" % (status, CANCEL_DEADLINE))
    if status == CANCEL_DEADLINE or status == "RECEIVED_BY_CC":
        return ("отменить нельзя: достигнут статус `RECEIVED_BY_COLLECTOR` или дальше "
                "(`%s`) — по контракту отмена недоступна; сумку жди в КЦ/в банке" % status)
    if status in FINAL_UNSUCCESSFUL or status in FINAL_SUCCESSFUL:
        return ("документ в финальном статусе `%s` — отменять нечего; опрос прекращаем"
                % status)
    return ("статус `%s` незнаком — отмену не подтверждать: сверь детальную форму "
            "GET /fintech/api/v1/encashments/waybill/{externalId} и спроси человека"
            % (status or "пусто"))


def polling_note(bank_status):
    """Продолжать опрашивать или прекратить (группировка контракта метода)."""
    status = str(bank_status or "")
    if status in INTERMEDIATE:
        return "промежуточный по документации — опрашивать дальше, >=3 с между запросами, <=5/с"
    if status in FINAL_UNSUCCESSFUL or status in FINAL_SUCCESSFUL:
        return "финальный по документации — опрос прекращаем"
    return "группа статуса неизвестна — опрос не зацикливать, решить по человеку"


def _force_utf8():
    """Русский вывод не должен падать/превращаться в «????», когда stdout — pipe.

    Повторяет тот же приём, что `sber_http._force_utf8` (в общей копии он приватный и
    недоступен как API, поэтому локально): при перенаправлении в pipe Python берёт
    локальную кодировку консоли (cp866/cp1251) и на кириллице кидает UnicodeEncodeError.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv=None):
    import argparse
    _force_utf8()
    parser = argparse.ArgumentParser(
        prog="waybill_state.py",
        description="Статус ЭлППВ (GET /fintech/api/v1/encashments/waybill/{externalId}/state): "
                    "bankStatus + bankComment дословно, формулировка для пользователя и "
                    "напоминание про отмену только до RECEIVED_BY_COLLECTOR. Токен и "
                    "сертификаты — только из переменных окружения SBERAPI_*.")
    parser.add_argument("external_id",
                        help="externalId ведомости (UUID из ответа POST "
                             "/fintech/api/v1/encashments/waybill либо из журнала оператора)")
    args = parser.parse_args(argv)

    try:
        info = waybill_state(args.external_id)
    except ValueError as error:
        sys.stderr.write("Неверные аргументы: %s\n" % mask(str(error)))
        return 3
    except ConfigError as error:
        sys.stderr.write("Транспорт не настроен: %s\n" % mask(str(error)))
        return 2
    except ChainError as error:
        # Текст уже замашен по частям (`_masked_join`); повторно гонять его через
        # публичный `mask` нельзя — referenceId в одной строке со словом accessToken
        # будет затёрт.
        sys.stderr.write("Статус ЭлППВ не получен: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("Статус ЭлППВ не получен: %s\n" % mask(str(error)))
        return 1

    print(json.dumps({"external_id": _check_id(args.external_id),
                      "bank_status": info["bank_status"],
                      "bank_comment": info["bank_comment"]}, ensure_ascii=False))
    print("Как сказать: %s" % phrasing(info["bank_status"]))
    if info["bank_comment"]:
        print("Комментарий банка (дословно): %s" % mask(info["bank_comment"]))
    print("Опрос: %s" % polling_note(info["bank_status"]))
    print("Отмена: %s" % cancel_guidance(info["bank_status"]))
    note = status_note(info)
    if note:
        print("Внимание: %s" % note)
    print("Печатной формы/файла у ЭлППВ нет — ни ссылки, ни PDF банк в этом домене не отдаёт.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
