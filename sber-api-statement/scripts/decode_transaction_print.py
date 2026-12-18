# -*- coding: utf-8 -*-
"""`decode_transaction_print` — печатная форма одной операции выписки (base64).

`GET /fintech/api/v2/statement/transactionId/print?id&accountNumber&operationDate&format`
(scope `GET_STATEMENT_ACCOUNT`) отвечает `{file: <base64>}` сразу в теле — отдельный
хост скачивания не нужен, поэтому этот путь работает и там, где `apifiles` недоступен
(references/chains.md, fallback цепочки №1).

Транспорт — контракт `sber_http` (токен только из переменных окружения); тесты
инжектируют `transport=`. Тексты `ChainError` собираются из частей, замашенных
каждая по отдельности (`_masked_join`); повторный `mask` на готовой строке запрещён.

CLI (из папки скилла):

    python scripts/decode_transaction_print.py 6540997758406 40702810340399653236 2026-12-16

Коды выхода: 0 — файл сохранён; 1 — форма не получена; 2 — транспорт не настроен.
"""

import argparse
import base64
import binascii
import json
import os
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

PRINT_PATH = "/fintech/api/v2/statement/transactionId/print"
FORMATS = ("PDF", "EXCEL", "DOCX", "RTF")
FORMAT_EXT = {"PDF": ".pdf", "EXCEL": ".xls", "DOCX": ".docx", "RTF": ".rtf"}


class ChainError(Exception):
    """Форма операции не получена. Каждая часть текста уже замашена — печатать можно как есть."""


def _masked_join(parts):
    """Собирает текст ошибки из частей, замаскированных по отдельности.

    Публичный `mask` на склейке не применяется намеренно: строка становится
    однострочной, слово `accessToken` из текста банка попадает на неё вместе с
    `referenceId`, и эвристика «UUID на строке с меткой секрета» затирает
    referenceId — именно его спрашивает поддержка (references/methods.md).
    Тот же паттерн, что в sber-api-payments/scripts/qr_confirm.py; импорт из
    соседнего скилла не делается — скиллы самодостаточны.
    Разделитель частей — «; » (эталон qr_confirm): «, » встречается в тексте
    `message` банка и сливается с ним, «; » читается как граница части всегда.
    """
    return "; ".join(mask(part) for part in parts)


def _default_transport():
    config = get_env_config()

    def transport(method, path, query=None, base=None):
        return request(method, path, query=query, base=base, config=config)

    return transport


def decode_transaction_print(operation_id, account_number, operation_date,
                             fmt="PDF", out_dir="out", *, transport=None) -> Path:
    """Сохранить печатную форму операции в out_dir и вернуть Path.

    `transport` — только именованный (контракт копируют скиллы Tasks 4–8).
    """
    if fmt not in FORMATS:
        raise ChainError("format=%r: допустимо только %s" % (fmt, "|".join(FORMATS)))
    if transport is None:
        transport = _default_transport()

    query = [("id", operation_id),
             ("accountNumber", account_number),
             ("operationDate", operation_date),
             ("format", fmt)]
    status, _headers, body = transport("GET", PRINT_PATH, query=query)
    if status != 200:
        notice = parse_notice(body if isinstance(body, (bytes, str)) else b"")
        parts = ["transactionId/print: банк ответил %s" % status]
        for key in ("cause", "message", "referenceId"):
            if notice.get(key):
                parts.append("%s=%s" % (key, notice[key]))
        raise ChainError(_masked_join(parts))

    try:
        data = json.loads(bytes(body).decode("utf-8", "replace")
                         if isinstance(body, (bytes, bytearray)) else body)
    except ValueError:
        raise ChainError(mask("transactionId/print: ответ не JSON: %s"
                              % (str(body)[:200],)))
    if not isinstance(data, dict) or not data.get("file"):
        raise ChainError("transactionId/print: в ответе нет поля file (base64) — "
                         "сверь ответ с references/methods.md")
    try:
        raw = base64.b64decode(data["file"], validate=True)
    except (binascii.Error, ValueError):
        raise ChainError("поле file не декодируется как base64 — форма повреждена, "
                         "повтори запрос")
    if not raw:
        raise ChainError("поле file распаковалось в пустой файл — повтори запрос")

    name = "operation-%s%s" % (operation_id, FORMAT_EXT[fmt])
    directory = Path(out_dir)
    if str(directory):
        directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    with open(str(target), "wb") as handle:
        handle.write(raw)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="decode_transaction_print.py",
        description="Печатная форма одной операции выписки (base64 -> файл). "
                    "Токен и сертификаты — только из переменных окружения SBERAPI_*.")
    parser.add_argument("operation_id", help="идентификатор операции (id из transactions)")
    parser.add_argument("account_number", help="номер счёта, ^[0-9]{20}$")
    parser.add_argument("operation_date", help="дата операции yyyy-MM-dd")
    parser.add_argument("--format", dest="fmt", default="PDF", choices=FORMATS)
    parser.add_argument("--out-dir", default="out")
    args = parser.parse_args(argv)

    try:
        path = decode_transaction_print(args.operation_id, args.account_number,
                                        args.operation_date, fmt=args.fmt,
                                        out_dir=args.out_dir)
    except ConfigError as error:
        sys.stderr.write("Транспорт не настроен: %s\n" % mask(str(error)))
        return 2
    except ChainError as error:
        # Текст уже замашен по частям (`_masked_join`); повторно гонять его через
        # публичный `mask` нельзя — referenceId в одной строке со словом accessToken
        # будет затёрт.
        sys.stderr.write("Форма операции не получена: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("Форма операции не получена: %s\n" % mask(str(error)))
        return 1
    print("Файл сохранён: %s (формат %s)" % (path, args.fmt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
