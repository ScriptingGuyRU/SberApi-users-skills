# -*- coding: utf-8 -*-
"""`risk_report` — проверка контрагента по «светодиодам» и PDF-отчёт Sber API (МСП).

Python 3.8+, только стандартная библиотека. Цепочка (references/methods.md):

    POST /fintech/api/v1/sberrating/traffic-lights
        body {"organizations": [{"inn", "kpp"?}]}     (scope SBERRATING_TRAFFIC_LIGHT)
        -> 200 {warning?, message: {description, organizations[]{inn, kpp,
                                      indicators[]{indicatorSystemName, indicatorName,
                                                   levelSystemName, levelDescription,
                                                   hintText}}}}   — данные, без артефакта
    POST /fintech/api/v1/sberrating/report/link
        body {"inn", "kpp"?}  (inn обязателен)        (scope SBERRATING_REPORT_LINK)
        -> 200 {externalLink} — абсолютная ссылка на PDF-отчёт
    GET /fintech/api/v1/sberbusinessapi/sberrating/files/download-file/{random}/{fileId}
        {random} и {fileId} извлекаются из externalLink (scope SBERRATING_REPORT_FILE)
        -> 200 application/octet-stream (бинарный PDF, сохраняется в out_dir)
        -> 204 «Не удалось получить титульные данные организации» — файла нет

Ровно три вызова, повторов нет. Показатели возвращаются дословно (поля verbatim):
уровни риска — данные банка, а не вывод «надёжный/ненадёжный»; скрипт квалификацию
не выдаёт и не переводит цвета в рекомендации.

Отказ получить PDF цепочку не ломает: если `externalLink` битая, шаг ссылки ответил
`4xx` или файл вернулся `204`, показатели уже на руках — они уходят в результат, а
причина ложится в `warnings`. Отказ первого шага (показателей нет) — `ChainError`.

Транспорт — контракт `sber_http` (токен только из переменных окружения SBERAPI_*,
никогда не в аргументах). Каждую часть текста `ChainError` и предупреждения прогоняем
через `sber_http.mask` отдельно и не применяем публичный `mask` к склейке: эвристика
«любой UUID на строке со словом accessToken» на склеенной строке затёрла бы
`referenceId`, который просит поддержка. Тот же паттерн, что в
sber-api-payments/scripts/qr_confirm.py; импорт из соседнего скилла не делается.

CLI (из папки скилла, переменные SBERAPI_* уже настроены скиллом онбординга):

    python scripts/risk_report.py 7707083893
    python scripts/risk_report.py 7707083893 770801001 --out out

Коды выхода: 0 — показатели получены (PDF может отсутствовать — причина названа);
1 — цепочка не дошла до показателей; 2 — транспорт не настроен (ConfigError);
3 — неверные аргументы (пустой ИНН).
"""

import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sber_http import (  # noqa: E402
    ConfigError,
    TransportError,
    get_env_config,
    mask,
    parse_notice,
    request,
)

TRAFFIC_LIGHTS_PATH = "/fintech/api/v1/sberrating/traffic-lights"
REPORT_LINK_PATH = "/fintech/api/v1/sberrating/report/link"
DOWNLOAD_PATH = "/fintech/api/v1/sberbusinessapi/sberrating/files/download-file/{random}/{fileId}"

# Имена scope-сервисов — дословно из карточек методов (references/methods.md).
SCOPE_TRAFFIC_LIGHTS = "SBERRATING_TRAFFIC_LIGHT"
SCOPE_REPORT_LINK = "SBERRATING_REPORT_LINK"
SCOPE_REPORT_FILE = "SBERRATING_REPORT_FILE"

# Сегмент-маркер ссылки скачивания из контракта download-file.
DOWNLOAD_MARKER = "download-file"
# Идентификатор пути: начинаемся с цифры/буквы, внутри допустимы `.`, `_`, `-`.
# Ограничение по длине (128) — защита от мусора в битой ссылке, а не поле контракта.
_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,127}$")
_INN_RE = re.compile(r"^[0-9]{10}$|^[0-9]{12}$")
ERROR_SNIPPET = 200

# Имя файла из наших же данных: ИНН/файлId sanitizer-ятся, путь не составляем вслепую.
_UNSAFE_NAME_RE = re.compile(r"[^0-9A-Za-z_.-]")
NAME_MAX = 40

# Дозировка сводки: больше N индикаторов подряд в чат не печатаем (полное — в PDF-отчёте).
PRINT_LIMIT = 12


class ChainError(Exception):
    """Показатели не получены. Каждая часть текста уже замашена — печатать можно как есть."""


def _masked_join(parts):
    """Собирает текст из частей, замаскированных по отдельности.

    Публичный `mask` на склейке не применяется намеренно: строка становится
    однострочной, слово `accessToken` из текста банка попадает на неё вместе с
    `referenceId`, и эвристика «UUID на строке с меткой секрета» затирает
    referenceId — именно его спрашивает поддержка (references/methods.md,
    правило 6 коллекции).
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
    text = value if isinstance(value, str) else _raw_text(value)
    return text[:limit]


def _error_parts(step, status, body, scope):
    """Части текста про ответ банка: cause/warning/message/referenceId дословно + имя scope.

    Ошибки External*-контрактов описаны моделью `ExternalBaseResponse` = `{warning}`,
    поэтому `warning` читаем наравне с Notice-`message`; ни одно из имён не выдумывается.
    """
    notice = parse_notice(body)
    parts = ["%s: банк ответил %s" % (step, status)]
    if notice.get("cause"):
        parts.append("cause=%s" % notice["cause"])
    if notice.get("message"):
        parts.append("message=%s" % notice["message"])
    if not notice.get("message"):
        payload = _safe_json(body)
        if isinstance(payload, dict) and payload.get("warning"):
            parts.append("warning=%s" % _snippet(str(payload["warning"])))
    if notice.get("referenceId"):
        parts.append("referenceId=%s (его просит поддержка)" % notice["referenceId"])
    if status == 403:
        parts.append("scope ссылки авторизации должен включать сервис %s — без него "
                     "нужна повторная авторизация с расширенным набором" % scope)
    elif status == 401:
        parts.append("токен не принят — обнови его по схеме скилла подключения, "
                     "значение не показывай")
    elif status == 429:
        parts.append("превышен лимит запросов (≤5 rps) — снизь частоту и повтори позже")
    return parts


def _safe_json(body):
    try:
        return _json_body(body)
    except ValueError:
        return None


def _raise(step, status, body, scope):
    raise ChainError(_masked_join(_error_parts(step, status, body, scope)))


def _default_transport():
    config = get_env_config()

    def transport(method, path, query=None, base=None, json_body=None):
        return request(method, path, query=query, base=base,
                       json_body=json_body, config=config)

    return transport


def extract_download_ids(external_link):
    """Из externalLink -> (random, fileId); None, если форму распознать нельзя.

    Берём сегменты пути (query `?...` и fragment `#...` отбрасывает urlsplit), после
    маркера `download-file` идём за следующими двумя; если маркера нет — за двумя
    последними. Значения URL-декодируются и проверяются по алфавиту: `%2F`, `..` и
    прочие «сюрпризы» в путь не попадают — такая ссылка считается битой, а не
    подставляется как есть.
    """
    if not isinstance(external_link, str):
        return None
    link = external_link.strip()
    if not link:
        return None
    try:
        path = urllib.parse.urlsplit(link).path
    except ValueError:
        return None
    segments = [segment for segment in path.split("/") if segment != ""]
    if len(segments) < 2:
        return None
    if DOWNLOAD_MARKER in segments:
        index = _rindex(segments, DOWNLOAD_MARKER)
        tail = segments[index + 1:index + 3]
    else:
        tail = segments[-2:]
    if len(tail) < 2:
        return None
    ids = []
    for segment in tail:
        # `%2F` внутри сегмента распадается в «/» и уже не проходит алфавиту —
        # такая ссылка считается битой, а не подставляется в путь как есть.
        decoded = urllib.parse.unquote(segment)
        if not _ID_RE.match(decoded):
            return None
        ids.append(decoded)
    return ids[0], ids[1]


def _rindex(segments, value):
    for index in range(len(segments) - 1, -1, -1):
        if segments[index] == value:
            return index
    return -1


def _safe_name(value, limit=NAME_MAX):
    """Санитизирует значение в имя файла: без разделителей, без «..», не длинно."""
    text = _UNSAFE_NAME_RE.sub("_", str(value))[:limit]
    text = text.strip("._-")
    return text or "doc"


def _clean_requisites(inn, kpp):
    """ИНН обязателен (контракт report/link); формат — мягкая проверка без отказа."""
    value = str(inn or "").strip()
    if not value:
        raise ValueError("ИНН пуст: проверка контрагента и PDF-отчёт запрашиваются по inn "
                         "(в контракте report/link он в required)")
    warning = None
    if not _INN_RE.match(value):
        warning = ("формат ИНН не похож на 10 или 12 цифр (%s): ни traffic-lights, ни "
                   "report/link pattern для поля не объявляют, поэтому запрос отправлен "
                   "как есть — сверь ИНН, если банк ответит 400"
                   % mask(_snippet(value, 40)))
    kpp_value = str(kpp or "").strip() or None
    return value, kpp_value, warning


def _traffic_lights(transport, inn, kpp):
    """Шаг 1: POST traffic-lights -> разобранный ответ дословно (поля verbatim)."""
    organization = {"inn": inn}
    if kpp:
        organization["kpp"] = kpp
    status, _headers, body = transport("POST", TRAFFIC_LIGHTS_PATH,
                                       json_body={"organizations": [organization]})
    if status != 200:
        _raise("sberrating/traffic-lights", status, body, SCOPE_TRAFFIC_LIGHTS)
    try:
        payload = _json_body(body)
    except ValueError:
        raise ChainError(_masked_join([
            "sberrating/traffic-lights: банк ответил 200, но тело не JSON",
            _snippet(_raw_text(body))]))
    if not isinstance(payload, dict):
        raise ChainError("sberrating/traffic-lights: unexpected response shape: %s"
                         % type(payload).__name__)
    return payload


def _report_link(transport, inn, kpp, warnings):
    """Шаг 2: POST report/link -> externalLink; отказ деградирует в warning."""
    body = {"inn": inn}
    if kpp:
        body["kpp"] = kpp
    status, _headers, payload_body = transport("POST", REPORT_LINK_PATH, json_body=body)
    if status != 200:
        warnings.append(_masked_join(_error_parts("sberrating/report/link", status,
                                                  payload_body, SCOPE_REPORT_LINK)))
        return None
    try:
        payload = _json_body(payload_body)
    except ValueError:
        warnings.append(mask("sberrating/report/link: ответ не JSON: %s"
                             % _snippet(_raw_text(payload_body))))
        return None
    if not isinstance(payload, dict):
        warnings.append(mask("sberrating/report/link: unexpected response shape: %s"
                             % type(payload).__name__))
        return None
    if payload.get("warning"):
        warnings.append(mask("sberrating/report/link: warning=%s"
                             % _snippet(str(payload["warning"]))))
    link = payload.get("externalLink")
    if not link:
        warnings.append("sberrating/report/link: банк ответил 200 без externalLink — "
                        "ссылки на PDF-отчёт нет")
    return link


def _download(transport, link, inn, out_dir, warnings):
    """Шаг 3: download-file -> Path; 204/пустое тело/4xx деградируют в warning."""
    ids = extract_download_ids(link)
    if not ids:
        warnings.append("из externalLink не удалось извлечь пару {random}/{fileId} — "
                        "ссылка имеет непредвиденную форму, PDF-отчёт не скачан; "
                        "ссылку отдайте человеку как есть: %s"
                        % mask(_snippet(link if isinstance(link, str) else _raw_text(link),
                                        300)))
        return None
    random_id, file_id = ids
    path = DOWNLOAD_PATH.format(random=random_id, fileId=file_id)
    status, _headers, body = transport("GET", path)
    if status == 204:
        warnings.append("download-file: банк ответил 204 — «Не удалось получить титульные "
                        "данные организации»: PDF-отчёта нет, это ответ метода, а не сбой; "
                        "показатели выше получены")
        return None
    if status != 200:
        warnings.append(_masked_join(_error_parts("download-file", status, body,
                                                  SCOPE_REPORT_FILE)))
        return None
    if not body:
        warnings.append("download-file: банк ответил 200 с пустым телом — файл не создан; "
                        "ссылку externalLink отдайте человеку")
        return None
    directory = Path(out_dir)
    if str(directory):
        directory.mkdir(parents=True, exist_ok=True)
    target = directory / ("otchet-%s-%s.pdf" % (_safe_name(inn), _safe_name(file_id)))
    base = os.path.realpath(str(directory))
    resolved = os.path.realpath(str(target))
    if os.path.dirname(resolved) != base:
        warnings.append("download-file: имя файла выходит за пределы каталога %s — файл "
                        "не создан; сохрани externalLink вручную" % base)
        return None
    with open(str(target), "wb") as handle:
        handle.write(body)
    if not _raw_text(body)[:5].startswith("%PDF"):
        warnings.append("download-file: файл %s сохранён, но первые байты не `%PDF` — "
                        "проверь, что банк отдал PDF, а не заглушку" % target.name)
    return target


def risk_report(inn, kpp=None, out_dir="out", *, transport=None) -> dict:
    """Показатели риска контрагента + PDF-отчёт файлом (только чтение, три вызова).

    Контракт (копируют скиллы коллекции): после `out_dir` — только именованные
    параметры; транспорт 4-м позиционным аргументом → TypeError.

    Возврат: {"traffic_lights": разобранный ответ traffic-lights (поля verbatim),
              "pdf_path": Path|None, "warnings": [str, …]}.
    transport=None -> mTLS из окружения (get_env_config/request); тесты передают мок
    `transport(method, path, *, query=None, base=None, json_body=None) ->
    (status, headers, body)`.
    """
    clean_inn, clean_kpp, format_warning = _clean_requisites(inn, kpp)
    if transport is None:
        transport = _default_transport()

    warnings = []
    if format_warning:
        warnings.append(format_warning)

    payload = _traffic_lights(transport, clean_inn, clean_kpp)
    top_warning = payload.get("warning")
    if top_warning:
        warnings.append("sberrating/traffic-lights: warning=%s"
                        % mask(_snippet(str(top_warning))))

    pdf_path = None
    link = _report_link(transport, clean_inn, clean_kpp, warnings)
    if link:
        pdf_path = _download(transport, link, clean_inn, out_dir, warnings)

    return {"traffic_lights": payload, "pdf_path": pdf_path, "warnings": warnings}


def _organizations(payload):
    """organizations[] из ответа traffic-lights (контракт кладёт их в message)."""
    message = payload.get("message")
    if isinstance(message, dict):
        organizations = message.get("organizations")
        if isinstance(organizations, list):
            return organizations
    organizations = payload.get("organizations")
    return organizations if isinstance(organizations, list) else []


def _print_summary(result):
    """Сводка для человека: поля дословно, индикаторы дозированно, без вердикта."""
    payload = result.get("traffic_lights") or {}
    organizations = _organizations(payload)
    message = payload.get("message")
    if isinstance(message, dict) and message.get("description"):
        print("Продукт: %s" % message["description"])
    if not organizations:
        print("Показателей нет: банк вернул пустой список организаций — это ответ банка, "
              "а не ошибка цепочки. Проверь ИНН/КПП и scope %s." % SCOPE_TRAFFIC_LIGHTS)
    for organization in organizations:
        print("ИНН=%s КПП=%s" % (organization.get("inn") or "—",
                                 organization.get("kpp") or "—"))
        indicators = organization.get("indicators")
        if not isinstance(indicators, list) or not indicators:
            print("  индикаторов нет")
            continue
        shown = indicators[:PRINT_LIMIT]
        for indicator in shown:
            print("  - %s [%s / %s]" % (indicator.get("indicatorName"),
                                         indicator.get("levelSystemName"),
                                         indicator.get("levelDescription")))
            hint = indicator.get("hintText")
            if hint:
                print("    %s" % hint)  # hintText — дословно, без пересказа
        if len(indicators) > len(shown):
            print("  … и ещё %d индикаторов (полный перечень — в PDF-отчёте)"
                  % (len(indicators) - len(shown)))
    if result.get("pdf_path"):
        print("Файл сохранён: %s" % result["pdf_path"])
    for warning in result.get("warnings") or []:
        print("Внимание: %s" % warning)
    print("Показатели — данные Банка (продукт «Безопасный бизнес»): цвета и тексты "
          "приведены дословно. Это не юридическая, не налоговая и не кредитная оценка, "
          "вывод о сделке принимает человек.")


def _force_utf8():
    """Русский вывод не должен падать/превращаться в «????», когда stdout — pipe.

    Повторяет приём `sber_http._force_utf8` (в общей копии он приватный и недоступен
    как API, поэтому локально) и тот же шаг, что в `waybill_state.py`: при
    перенаправлении в pipe Python берёт локальную кодировку консоли (cp866/cp1251)
    и на кириллице кидает UnicodeEncodeError.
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
        prog="risk_report.py",
        description="Показатели риска контрагента (traffic-lights) и PDF-отчёт "
                    "(report/link -> download-file). Токен и сертификаты — только из "
                    "переменных окружения SBERAPI_*.")
    parser.add_argument("inn", help="ИНН контрагента (10 или 12 цифр)")
    parser.add_argument("kpp", nargs="?", default=None,
                        help="КПП контрагента (необязательно; контракт помечает его nullable)")
    parser.add_argument("--out", "--out-dir", dest="out_dir", default="out",
                        help="каталог для PDF-отчёта (по умолчанию out)")
    args = parser.parse_args(argv)

    try:
        result = risk_report(args.inn, args.kpp, out_dir=args.out_dir)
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
        sys.stderr.write("Показатели не получены: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("Показатели не получены: %s\n" % mask(str(error)))
        return 1

    _print_summary(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
