# -*- coding: utf-8 -*-
"""`qr_confirm` — QR на подпись рублёвых платёжных поручений Sber API (МСП).

Python 3.8+, только стандартная библиотека. Один вызов:

    POST /fintech/api/v1/payments/qr-confirm   body {"externalDocIds": [1..5 UUID]}
        -> 200 {operationId, qrCodeLink, qrCodeData, qrCodeMobileVersion?,
                qrCodeImageBase64, creationDateTime, timeToLiveTotal, timeToLiveLeft}
                                                (scope PAY_DOC_RU)

Скрипт разворачивает `qrCodeImageBase64` (PNG) в файл `out_dir/qr-<operationId>.png`
(имя sanitizer-ится: `operationId` приходит из ответа банка и не считается
безопасным) и возвращает {operationId, qr_png_path, time_to_live_left}. QR живёт
`timeToLiveLeft` секунд — картинку показываем сразу, TTL называем вслух.
Подтвердить платёж по QR может только пользователь с типом подписи
«Единственная подпись» (иначе банк отвечает 400/403 — текст читаем дословно).

Транспорт — контракт `sber_http` (токен только из переменных окружения SBERAPI_*,
никогда не в аргументах). Каждую часть текста `ChainError` прогоняем через
`sber_http.mask` отдельно и не применяем публичный `mask` к склейке: эвристика
«любой UUID на строке со словом accessToken/authorization/bearer» на склеенной
строке затёрла бы `referenceId`, который просит поддержка.
Метод пишущий (создаёт операцию подтверждения), поэтому повторов нет даже при
сетевом сбое: обрыв = unknown-result, сверяем по `externalId` через get_state.

CLI (из папки скилла, переменные SBERAPI_* уже настроены скиллом онбординга):

    python scripts/qr_confirm.py 739b63f1-a5b2-4150-a152-e22eb39a3386
    python scripts/qr_confirm.py <id1> <id2> --out-dir out

Коды выхода: 0 — PNG сохранён; 1 — цепочка не дошла до артефакта;
2 — транспорт не настроен (ConfigError); 3 — неверные аргументы (например >5 id).
"""

import base64
import json
import os
import re
import sys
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

QR_CONFIRM_PATH = "/fintech/api/v1/payments/qr-confirm"
MAX_DOC_IDS = 5  # docs: по одному QR подтверждается не более 5 платёжных поручений

# Имя файла из серверного operationId: только безопасные символы. `operationId` —
# данные из ответа банка, их нельзя подставлять в путь как есть ("../../../../evil"
# или "/etc/passwd" уносят файл из out_dir).
_UNSAFE_NAME_RE = re.compile(r"[^0-9A-Za-z_.-]")
NAME_MAX = 36
NAME_FALLBACK = "doc"


def _safe_name(value):
    """Санитизирует серверный id в имя файла: без разделителей, без «..», не длинно."""
    text = _UNSAFE_NAME_RE.sub("_", str(value))[:NAME_MAX]
    text = text.strip("._-")  # "..", "...x" -> "" / "x"; не даёт скрытых каталогов
    return text or NAME_FALLBACK


class ChainError(Exception):
    """QR не получен. Каждая часть текста уже замашена — печатать можно как есть."""


def _masked_join(parts):
    """Собирает текст ошибки из частей, замаскированных по отдельности.

    Публичный `mask` на склейке не применяется намеренно: строка становится
    однострочной, слово `accessToken` из текста банка попадает на неё вместе с
    `referenceId`, и эвристика «UUID на строке с меткой секрета» затирает
    referenceId — именно его спрашивает поддержка (references/methods.md).
    Разделитель частей — «; »: «, » встречается в тексте `message` банка и
    сливается с ним, «; » читается как граница части всегда. Этот вариант —
    эталон для остальных скриптов коллекции.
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


def _error(status, body):
    """ChainError по ответу банка: cause/message/referenceId дословно, каждая часть через mask."""
    notice = parse_notice(body if isinstance(body, (bytes, str)) else b"")
    parts = ["qr-confirm: банк ответил %s" % status]
    if notice.get("cause"):
        parts.append("cause=%s" % notice["cause"])
    if notice.get("message"):
        parts.append("message=%s" % notice["message"])
    if notice.get("referenceId"):
        parts.append("referenceId=%s (его просит поддержка)" % notice["referenceId"])
    if status == 403:
        parts.append("scope ссылки авторизации должен включать PAY_DOC_RU; "
                     "403 ACTION_ACCESS_EXCEPTION здесь ещё и про тип подписи — "
                     "подтверждать QR умеет только «Единственная подпись»")
    if status == 400:
        parts.append("подтверждение по QR доступно только пользователям с типом "
                     "подписи «Единственная подпись»; статус документа тоже "
                     "должен позволять подтверждение")
    raise ChainError(_masked_join(parts))


def _default_transport():
    config = get_env_config()

    def transport(method, path, query=None, base=None, json_body=None):
        return request(method, path, query=query, base=base,
                       json_body=json_body, config=config)

    return transport


def qr_confirm(external_ids, out_dir="out", *, transport=None) -> dict:
    """Сформировать QR на подпись 1–5 РПП; вернуть PNG-картинку и TTL.

    Контракт (копируют скиллы Tasks 5–8): после `out_dir` — только именованные
    параметры; транспорт 3-м позиционным аргументом → TypeError.

    Возврат: {"operationId": str, "qr_png_path": Path, "time_to_live_left": int}.
    transport=None -> mTLS из окружения (get_env_config/request); тесты передают
    мок `transport(method, path, *, query=None, base=None, json_body=None) ->
    (status, headers, body)`.
    """
    ids = [str(x) for x in (external_ids or [])]
    if not ids:
        raise ValueError("external_ids пуст: qr-confirm принимает от 1 до 5 "
                         "идентификаторов документов")
    if len(ids) > MAX_DOC_IDS:
        raise ValueError("QR подтверждает не более %d платёжных поручений, "
                         "передано %d — разбейте на партии" % (MAX_DOC_IDS, len(ids)))

    if transport is None:
        transport = _default_transport()

    status, _headers, body = transport("POST", QR_CONFIRM_PATH,
                                       json_body={"externalDocIds": ids})
    if status != 200:
        _error(status, body)
    try:
        data = _json_body(body)
    except ValueError:
        raise ChainError(mask("qr-confirm: ответ не JSON: %s" % (str(body)[:200],)))
    if not isinstance(data, dict):
        raise ChainError("qr-confirm: unexpected response shape: %r"
                         % type(data).__name__)

    if not data.get("qrCodeLink"):
        raise ChainError(
            "qr-confirm: банк вернул 200 без qrCodeLink — артефакта нет, но это "
            "не читающий ответ: операция подтверждения уже создана (creationDateTime). "
            "Сверь rur_payment.get_state(externalId) или "
            "GET /fintech/api/v1/payments/{externalId}; повтор qr-confirm только "
            "после сверки и не вслепую — второй вызов создаёт вторую операцию "
            "подтверждения")
    image = data.get("qrCodeImageBase64")
    if not image:
        raise ChainError("qr-confirm: в ответе нет qrCodeImageBase64 — картинку QR "
                         "не собрать; есть qrCodeData/qrCodeLink — отдайте их человеку "
                         "с TTL timeToLiveLeft=%s с" % data.get("timeToLiveLeft"))
    try:
        png = base64.b64decode(image)
    except ValueError:
        raise ChainError(mask("qr-confirm: qrCodeImageBase64 не декодируется как base64: %s"
                              % str(image)[:80]))
    if not png:
        raise ChainError("qr-confirm: qrCodeImageBase64 распался в пустой файл")

    operation_id = data.get("operationId")
    name = "qr-%s.png" % _safe_name(operation_id or ids[0])
    directory = Path(out_dir)
    if str(directory):
        directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    # Страховка от обхода каталога (симлинки, экзотические значения id): пишем
    # строго внутри out_dir, иначе — человек сохранит QR вручную из qrCodeLink.
    base = os.path.realpath(str(directory))
    resolved = os.path.realpath(str(target))
    if os.path.dirname(resolved) != base:
        raise ChainError("qr-confirm: имя %s выходит за пределы каталога %s — файл не "
                         "создан; сохрани QR из qrCodeLink вручную (operationId=%s)"
                         % (name, base, _safe_name(operation_id)))
    with open(str(target), "wb") as handle:
        handle.write(png)

    return {
        "operationId": operation_id,
        "qr_png_path": target,
        "time_to_live_left": data.get("timeToLiveLeft"),
    }


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        prog="qr_confirm.py",
        description="QR на подпись РПП (до 5 платёжных поручений): PNG в out-dir + TTL. "
                    "Токен и сертификаты — только из переменных окружения SBERAPI_*.")
    parser.add_argument("external_ids", nargs="+",
                        help="externalId платёжных поручений (UUID, 1–5 штук)")
    parser.add_argument("--out-dir", default="out")
    args = parser.parse_args(argv)

    try:
        result = qr_confirm(args.external_ids, out_dir=args.out_dir)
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
        sys.stderr.write("QR не получен: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("QR не получен: %s\n" % mask(str(error)))
        return 1

    print("QR сохранён: %s (operationId=%s)" % (result["qr_png_path"], result["operationId"]))
    print("Живёт %s с — покажите картинку сразу, после истечения QR пересоздайте; "
          "сканирует мобильное приложение СберБизнес, подписать может только режим "
          "«Единственная подпись»" % result["time_to_live_left"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
