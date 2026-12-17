# -*- coding: utf-8 -*-
"""`invoice_link` — ссылка на печатную форму счёта на оплату (Sber API, МСП).

Python 3.8+, только стандартная библиотека. Один читающий вызов:

    GET /fintech/api/v1/payment-invoice/{paymentInvoiceId}
        заголовок X-Rq-Uid: uuid4 скрипта (обязателен методом)
        -> 200 {paymentInvoice: {bankStatus, createDateTime, issueDate,
                                 externalPrintLink|link {link, lifeTime, lifeTimeUnit},
                                 uploadedDocId, services[], payer/payeeRequisites, …}}
                                                (scope BILL_INVOICE)

Возвращает {link, life_time, life_time_unit, bank_status, uploaded_doc_id,
created_at}. Ссылка живёт `lifeTime` в единицах `lifeTimeUnit` (пример docs —
72 hour): это артефакт с TTL, отдаём её сразу и называем срок вслух; `expiry_warning`
говорит «ссылка могла истечь», когда срок нулевой/отрицательный, дедлайн уже прошёл,
единица времени неизвестна или счёт в просроченном статусе (тогда — «пересоздай счёт»,
а не «ошибка банка»).

Транспорт — контракт `sber_http` (токен только из переменных окружения SBERAPI_*,
никогда не в аргументах). Каждую часть текста `ChainError` прогоняем через
`sber_http.mask` отдельно и не применяем публичный `mask` к склейке: эвристика
«любой UUID на строке со словом accessToken» на склеенной строке затёрла бы
`referenceId`, который просит поддержка. Тот же паттерн, что в
sber-api-payments/scripts/qr_confirm.py; импорт из соседнего скилла не делается.

Скрипт ничего не создаёт и не платит: оплата счёта
(`POST /fintech/api/v1/payments/from-invoice`) — пишущая операция, её ведёт агент
после подтверждения человеком (правило 10 коллекции).

CLI (из папки скилла, переменные SBERAPI_* уже настроены скиллом онбординга):

    python scripts/invoice_link.py 4763ed99-1825-4897-8c16-03cdceaf7f30

Коды выхода: 0 — ссылка получена; 1 — цепочка не дошла до артефакта;
2 — транспорт не настроен (ConfigError); 3 — неверный аргумент (id не UUID).
"""

import json
import os
import re
import sys
import uuid as uuid_module
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sber_http import (  # noqa: E402
    ConfigError,
    TransportError,
    get_env_config,
    mask,
    parse_notice,
    request,
)

INVOICE_PATH = "/fintech/api/v1/payment-invoice/{paymentInvoiceId}"
SCOPE = "BILL_INVOICE"

# Имя блока ссылки на печатную форму: в контрактах и 200 (get-payment-invoice), и 201
# (autocreate-external) блок — externalPrintLink, `link` в схемах только внутреннее его
# поле; paymentInvoice.link — сокращение из плана/спека. Читаем оба имени (стенд
# разрешит), третьего не выдумываем.
LINK_KEYS = ("externalPrintLink", "link")
CREATED_KEYS = ("createDateTime", "updateDateTime", "issueDate")

# Имена единиц времени жизни ссылки из документов (hour/day/…). Остальные —
# «неизвестная единица»: TTL не рассчитать, предупреждаем, а не молчим.
UNIT_SECONDS = {
    "second": 1, "seconds": 1, "sec": 1,
    "minute": 60, "minutes": 60, "min": 60,
    "hour": 3600, "hours": 3600,
    "day": 86400, "days": 86400,
    "week": 604800, "weeks": 604800,
}

# Статусы счёта, при которых ссылка заведомо нерабочая (enum PaymentInvoiceStatus).
STALE_STATUSES = ("EXPIRED", "DELETED", "CANCELLED")

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                      r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(\.\d+)??"
    r"(Z|z|[+-]\d{2}:?\d{2})?$")
ERROR_SNIPPET = 200


class ChainError(Exception):
    """Ссылка не получена. Каждая часть текста уже замашена — печатать можно как есть."""


def _masked_join(parts):
    """Собирает текст ошибки из частей, замаскированных по отдельности.

    Публичный `mask` на склейке не применяется намеренно: тело 401 приходит одной
    строкой, слово `accessToken` попадает на неё рядом с `referenceId`, и эвристика
    «UUID на строке с меткой секрета» затрёт referenceId — именно его спрашивает
    поддержка (references/methods.md, правило 6 коллекции).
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


def _snippet(value, limit=ERROR_SNIPPET):
    text = value if isinstance(value, str) else str(value)
    return text[:limit]


def _error(status, body):
    """ChainError по ответу банка: cause/message/referenceId дословно, каждая часть через mask."""
    notice = parse_notice(body)
    parts = ["get-payment-invoice: банк ответил %s" % status]
    if notice.get("cause"):
        parts.append("cause=%s" % notice["cause"])
    if notice.get("message"):
        parts.append("message=%s" % notice["message"])
    if notice.get("referenceId"):
        parts.append("referenceId=%s (его просит поддержка)" % notice["referenceId"])
    if status == 404:
        parts.append("счёт не найден — сверь paymentInvoiceId с ответом POST "
                     "/fintech/api/v1/payment-invoice (он же в заголовке ответа "
                     "X-Request-Statistics-External-Id); это не ошибка банка")
    if status == 403:
        parts.append("в scope ссылки авторизации нет сервиса %s — нужна повторная "
                     "авторизация с расширенным набором" % SCOPE)
    if status == 401:
        parts.append("токен не принят — обнови его по схеме скилла подключения, "
                     "значение не показывай")
    if status in (400, 500, 503):
        parts.append("тело ответа (фрагмент): %s" % _snippet(
            notice.get("message") or _raw_text(body)))
    raise ChainError(_masked_join(parts))


def _raw_text(body):
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8", "replace")
    return str(body or "")


def _default_transport():
    config = get_env_config()

    def transport(method, path, query=None, base=None, headers=None):
        return request(method, path, query=query, base=base, headers=headers,
                       config=config)

    return transport


def _check_id(payment_invoice_id):
    """Нормализует paymentInvoiceId (UUID) и не даёт чужое значение в путь."""
    value = str(payment_invoice_id or "").strip()
    if not _UUID_RE.match(value):
        raise ValueError("paymentInvoiceId должен быть UUID (например "
                         "4763ed99-1825-4897-8c16-03cdceaf7f30), получено: %s"
                         % mask(_snippet(value, 80)))
    return value.lower()


def _as_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _pick_link_block(payload):
    """Находит блок ссылки: paymentInvoice.externalPrintLink|link, затем верхний уровень."""
    for level in (payload.get("paymentInvoice"), payload):
        if not isinstance(level, dict):
            continue
        for key in LINK_KEYS:
            block = level.get(key)
            if isinstance(block, dict) and block.get("link"):
                return block
    return None


def _parse_iso(value):
    """Разбирает ISO8601 (в т.ч. с Z) на py3.8 — fromisoformat 'Z' не понимает."""
    text = str(value or "").strip()
    match = _ISO_RE.match(text)
    if not match:
        return None
    year, month, day, hour, minute, second, _frac, offset = match.groups()
    try:
        moment = datetime(int(year), int(month), int(day), int(hour), int(minute),
                          int(second or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    if offset and offset not in ("Z", "z"):
        sign = 1 if offset[0] == "+" else -1
        digits = offset[1:].replace(":", "")
        if len(digits) == 4:
            moment -= sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return moment


def _to_utc(moment):
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def invoice_link(payment_invoice_id, *, transport=None) -> dict:
    """Ссылка на печатную форму счёта + TTL + статус банка (только чтение).

    Возврат: {"link": str, "life_time": int|None, "life_time_unit": str|None,
              "bank_status": str|None, "uploaded_doc_id": str|None,
              "created_at": str|None}.
    transport=None -> mTLS из окружения (get_env_config/request); тесты передают мок
    `transport(method, path, *, query=None, base=None, headers=None) ->
    (status, headers, body)`. Часы функция не читает: TTL считает `expiry_warning`,
    которой точку отсчёта передают явно через `now`.
    """
    invoice_id = _check_id(payment_invoice_id)
    if transport is None:
        transport = _default_transport()

    status, _headers, body = transport(
        "GET", INVOICE_PATH.format(paymentInvoiceId=invoice_id),
        headers={"X-Rq-Uid": str(uuid_module.uuid4())})
    if status >= 400:
        _error(status, body)
    try:
        payload = _json_body(body)
    except ValueError:
        raise ChainError(_masked_join([
            "get-payment-invoice: банк ответил %s, но тело не JSON" % status,
            _snippet(_raw_text(body))]))
    if not isinstance(payload, dict):
        raise ChainError("get-payment-invoice: неожиданная форма ответа: %s"
                         % type(payload).__name__)

    invoice = payload.get("paymentInvoice")
    if not isinstance(invoice, dict):
        invoice = payload
    block = _pick_link_block(payload)
    link = (block or {}).get("link")
    if not link:
        raise ChainError(_masked_join([
            "get-payment-invoice: счёт %s получен, но блока externalPrintLink/link "
            "в ответе нет — печатной формы (ссылки) нет" % invoice_id,
            "bankStatus=%s" % (invoice.get("bankStatus") or payload.get("bankStatus")),
            "bankComment=%s" % _snippet(invoice.get("bankComment") or
                                        payload.get("bankComment") or "")]))

    return {
        "link": str(link),
        "life_time": _as_int((block or {}).get("lifeTime")),
        "life_time_unit": (block or {}).get("lifeTimeUnit"),
        "bank_status": invoice.get("bankStatus") or payload.get("bankStatus"),
        "uploaded_doc_id": invoice.get("uploadedDocId") or payload.get("uploadedDocId"),
        "created_at": next((invoice[key] for key in CREATED_KEYS
                            if invoice.get(key)), None),
    }


def expiry_warning(info, now=None):
    """Строка-предупреждение про TTL ссылки, либо None, если срок явный и не истёк.

    Сомнительны три случая: lifeTime <= 0, неизвестная/отсутствующая единица времени,
    дедлайн (createDateTime + lifeTime) уже прошёл. Плюс просроченный статус счёта:
    там правильный совет — «пересоздай счёт», а не «ошибка банка».
    """
    moment = _to_utc(now) if now is not None else datetime.now(timezone.utc)
    status = str((info or {}).get("bank_status") or "")
    life_time = (info or {}).get("life_time")
    unit = str((info or {}).get("life_time_unit") or "").strip().lower()

    if status in STALE_STATUSES:
        return ("ссылка могла истечь — счёт в статусе %s: назови её недействительной "
                "и пересоздай счёт через invoice.create (просрочка, а не сбой банка)"
                % status)
    if life_time is None:
        return ("ссылка могла истечь — в ответе нет lifeTime/lifeTimeUnit, срок жизни "
                "неизвестен: отдавай ссылку сразу и проверь её вручную")
    if life_time <= 0:
        return ("ссылка могла истечь — lifeTime=%s: срок уже вышел, пересоздай счёт "
                "через invoice.create (просрочка, а не сбой банка)" % life_time)
    seconds = UNIT_SECONDS.get(unit)
    if seconds is None:
        return ("ссылка могла истечь — единица времени жизни %r не знакома скрипту, "
                "TTL не рассчитать: lifeTime=%s %s, проверь срок вручную"
                % (unit or "нет", life_time, (info or {}).get("life_time_unit")))
    created = _parse_iso((info or {}).get("created_at"))
    if created is None:
        return None
    deadline = created + timedelta(seconds=seconds * life_time)
    if deadline <= moment:
        return ("ссылка могла истечь — срок %s %s от %s уже прошёл (дедлайн %s): "
                "пересоздай счёт через invoice.create (просрочка, а не сбой банка)"
                % (life_time, (info or {}).get("life_time_unit"),
                   (info or {}).get("created_at"),
                   deadline.strftime("%Y-%m-%dT%H:%M:%SZ")))
    return None


def _ttl_text(info):
    if info.get("life_time") is None:
        return "TTL не указан банком"
    return "%s %s" % (info["life_time"], info.get("life_time_unit") or "")


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        prog="invoice_link.py",
        description="Ссылка на печатную форму счёта на оплату (GET payment-invoice) "
                    "с TTL и статусом банка. Токен — только из переменных окружения "
                    "SBERAPI_*.")
    parser.add_argument("payment_invoice_id",
                        help="paymentInvoiceId счёта (UUID из ответа invoice.create / "
                             "POST /fintech/api/v1/payment-invoice)")
    args = parser.parse_args(argv)

    try:
        info = invoice_link(args.payment_invoice_id)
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
        sys.stderr.write("Ссылка не получена: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("Ссылка не получена: %s\n" % mask(str(error)))
        return 1

    print(json.dumps({"link": info["link"], "ttl": _ttl_text(info),
                      "status": info["bank_status"]}, ensure_ascii=False))
    if info.get("uploaded_doc_id"):
        print("uploadedDocId=%s — загруженный документ счёта (если создавался файлом)"
              % info["uploaded_doc_id"])
    warning = expiry_warning(info)
    if warning:
        print("Внимание: %s" % warning)
    else:
        print("Срок жизни ссылки: %s — отдай её человеку сразу, после истечения "
              "пересоздавай счёт" % _ttl_text(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
