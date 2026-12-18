# -*- coding: utf-8 -*-
"""`print_statement` — цепочка печатной формы/экспорта выписки Sber API (МСП).

Python 3.8+, только стандартная библиотека. Цепочка (references/chains.md №1):

    GET /fintech/api/v1/statement/print?accountNumber&statementDate&format[]=…
        -> int64 taskId                                   (scope GET_STATEMENT_ACCOUNT)
    GET /fintech/api/v1/files/tasks-for-download/{taskId} -> {id, filename, state, url}
        поллинг PROCESSING -> EXECUTED, шаг >= 1 с         (scope FILES)
    GET {api_base_files}/MultiaccountStatements/v1/statement/download/{fileId}
        fileId = id задачи из ответа поллинга (фолбэк — taskId шага 1)
        -> octet-stream, файл сохраняется в out_dir

Экспорт-режим (`files_format="1C"|"MT940"|"camt053"`): первый шаг заменяется на
`GET /fintech/api/v1/statement/files?accountNumber&format&statementDate&encoding`,
дальше тот же taskId-цикл.

Транспорт — контракт `sber_http` (токен только из переменных окружения, никогда
не в аргументах). Для тестов подставляются транспорт и часы: `transport=`,
`sleep=`, `clock=`. Текст поднимаемой `ChainError` собирается из частей, замашенных
каждая по отдельности (`_masked_join`): токен в сообщении не окажется, а `referenceId`
доживёт до вывода — повторный `mask` на готовой строке запрещён.

CLI (из папки скилла, переменные SBERAPI_* уже настроены скиллом онбординга):

    python scripts/print_statement.py 40702810340399653236 2026-12-16 --format PDF
    python scripts/print_statement.py 40702810340399653236 2026-12-16 --files-format 1C

Коды выхода: 0 — файл сохранён (путь в stdout); 1 — цепочка не дошла до файла;
2 — транспорт не настроен (ConfigError); 3 — неверные аргументы.
"""

import json
import os
import sys
import time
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

PRINT_PATH = "/fintech/api/v1/statement/print"
FILES_PATH = "/fintech/api/v1/statement/files"
POLL_PATHS = (
    "/fintech/api/v1/files/tasks-for-download/{taskId}",      # scope FILES
    "/fintech/api/v1/statement/tasks-for-download/{taskId}",  # дубль из docs statement
)
DOWNLOAD_PATH = "MultiaccountStatements/v1/statement/download/{fileId}"

PRINT_FORMATS = ("PDF", "RTF", "EXCEL", "DOCX")
FILES_FORMATS = ("1C", "MT940", "camt053")
ENCODINGS = ("DOS", "WINDOWS", "UTF8")
FORMAT_EXT = {"PDF": ".pdf", "RTF": ".rtf", "EXCEL": ".xls", "DOCX": ".docx"}

MIN_POLL_INTERVAL = 1.0  # лимит группы 5 TPS


class ChainError(Exception):
    """Цепочка не дошла до артефакта. Каждая часть текста уже замашена — печатать можно как есть."""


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


def _json_body(body):
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8", "replace")
    if isinstance(body, str):
        body = body.strip()
        if not body:
            return None
        return json.loads(body)
    return body


def _error(step, status, body):
    """ChainError по ответу банка: cause/message/referenceId дословно, но через mask."""
    notice = parse_notice(body if isinstance(body, (bytes, str)) else b"")
    parts = ["%s: банк ответил %s" % (step, status)]
    if notice.get("cause"):
        parts.append("cause=%s" % notice["cause"])
    if notice.get("message"):
        parts.append("message=%s" % notice["message"])
    if notice.get("referenceId"):
        parts.append("referenceId=%s (его просит поддержка)" % notice["referenceId"])
    raise ChainError(_masked_join(parts))


def _default_transport_and_base():
    """Боевой транспорт из окружения; api_base_files — хост скачивания по контуру."""
    config = get_env_config()

    def transport(method, path, query=None, base=None):
        return request(method, path, query=query, base=base, config=config)

    return transport, config.api_base_files


def _poll_task(transport, task_id, interval, timeout_total, sleep, clock):
    """Поллинг задачи: EXECUTED -> dict; EXPIRED/ERROR/таймаут -> ChainError."""
    started = clock()
    path_index = 0
    while True:
        path = POLL_PATHS[path_index].format(taskId=task_id)
        status, _headers, body = transport("GET", path)
        if status == 404 and path_index + 1 < len(POLL_PATHS):
            # в docs задокументированы оба пути; рабочий уточняется прогоном (chains.md)
            path_index += 1
            continue
        if status == 202:
            task = None  # WorkflowFault без state — считаем «ещё Processing»
        elif status != 200:
            _error("tasks-for-download/%s" % task_id, status, body)
        else:
            try:
                task = _json_body(body)
            except ValueError:
                raise ChainError(mask("tasks-for-download: ответ не JSON: %s"
                                      % (str(body)[:200],)))
            if not isinstance(task, dict):
                raise ChainError("tasks-for-download: unexpected response shape: %r"
                                 % type(task).__name__)
            state = task.get("state")
            if state == "EXECUTED":
                return task
            if state == "EXPIRED":
                raise ChainError("задача %s просрочена (EXPIRED) — ошибка не банка: "
                                 "запроси выписку заново, будет новая задача" % task_id)
            if state == "ERROR":
                raise ChainError("задача %s в статусе ERROR: %s — пересоздай задачу"
                                 % (task_id, mask(json.dumps(task, ensure_ascii=False))[:300]))
            if state not in (None, "PROCESSING"):
                raise ChainError("задача %s в непредвиденном статусе %r — сверь с "
                                 "references/chains.md, поллинг остановлен" % (task_id, state))
        if clock() - started + interval > timeout_total:
            raise ChainError("задача %s не стала EXECUTED за timeout_total=%s с — "
                             "раньше 24 ч ссылка не протухнет, повтори поллинг позже "
                             "или пересоздай задачу" % (task_id, timeout_total))
        sleep(interval)


def _download(transport, task_id, task, api_base_files, out_dir, fmt):
    """Скачать файл задачи: сначала endpoint apifiles, затем url из ответа.

    fileId = `id` задачи из ответа поллинга (references: chains.md, methods.md);
    taskId шага 1 — только фолбэк, если банк не вернул `id`.
    """
    attempts = []
    file_id = task.get("id") or task_id
    if api_base_files:
        path = DOWNLOAD_PATH.format(fileId=file_id)
        try:
            status, _headers, body = transport("GET", path, base=api_base_files)
        except TransportError as error:
            attempts.append("скачивание %s: %s" % (path, mask(str(error))))
        else:
            if status == 200 and body:
                return _save(body, task, out_dir, fmt, file_id)
            attempts.append("скачивание %s: банк ответил %s" % (path, status))
    url = task.get("url")
    if url:
        status, _headers, body = transport("GET", url)
        if status == 200 and body:
            return _save(body, task, out_dir, fmt, file_id)
        _error("скачивание по url задачи", status, body)
    if attempts:
        raise ChainError("скачать файл задачи %s не удалось: %s. Fallback — печатная "
                         "форма одной операции (decode_transaction_print.py), её не "
                         "блокирует хост apifiles" % (task_id, "; ".join(attempts)))
    raise ChainError("задача %s EXECUTED, но ни filename, ни url не отдали — "
                     "создай задачу заново" % task_id)


def _save(body, task, out_dir, fmt, task_id):
    ext = FORMAT_EXT.get(fmt) or ("." + fmt.lower() if fmt else ".bin")
    name = os.path.basename((task.get("filename") or "").replace("\\", "/")).strip()
    if not name:
        name = "statement-%s%s" % (task_id, ext)
    elif not os.path.splitext(name)[1]:
        # формат запомнить из запроса: банк может вернуть имя без расширения
        name += ext
    directory = Path(out_dir)
    if str(directory):
        directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    with open(str(target), "wb") as handle:
        handle.write(body)
    return target


def print_statement(account_number, statement_date, fmt="PDF", need_sign=False,
                    single_file=False, with_attachments=True, out_dir="out", *,
                    transport=None, poll_interval=3, timeout_total=180,
                    files_format=None, encoding="WINDOWS", api_base_files=None,
                    sleep=None, clock=None) -> Path:
    """Сохранить печатную форму (fmt) или экспорт (files_format) выписки; вернуть Path.

    Контракт (его копируют скиллы Tasks 4–8): параметры цепочки после `out_dir` —
    только именованные; транспорт, переданный 8-м позиционным аргументом, — TypeError,
    а не тихо подменённый транспорт.

    transport=None -> mTLS из окружения (get_env_config/request). Тесты передают
    мок `transport(method, path, *, query=None, base=None) -> (status, headers, body)`
    и `api_base_files`, `sleep`, `clock`.
    """
    if files_format is not None:
        if files_format not in FILES_FORMATS:
            raise ChainError("files_format=%r: допустимо только %s (экспорт); "
                             "печатные форматы — параметром fmt"
                             % (files_format, "|".join(FILES_FORMATS)))
        if encoding not in ENCODINGS:
            raise ChainError("encoding=%r: допустимо только %s"
                             % (encoding, "|".join(ENCODINGS)))
    elif fmt not in PRINT_FORMATS:
        raise ChainError("fmt=%r: допустимо только %s" % (fmt, "|".join(PRINT_FORMATS)))

    if transport is None:
        transport, files_base = _default_transport_and_base()
        if api_base_files is None:
            api_base_files = files_base
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    interval = max(float(poll_interval), MIN_POLL_INTERVAL)

    if files_format is not None:
        # порядок параметров — как в модели запроса (замечание docs/files)
        query = [("accountNumber", account_number),
                 ("format", files_format),
                 ("statementDate", statement_date),
                 ("encoding", encoding)]
        step = "statement/files"
    else:
        query = [("accountNumber", account_number),
                 ("statementDate", statement_date),
                 ("format[]", [fmt])]
        if need_sign:
            query.append(("needSign", True))
        if single_file:
            query.append(("singleFile", True))
        if with_attachments is False:
            query.append(("withAttachments", False))
        step = "statement/print"

    status, _headers, body = transport("GET", PRINT_PATH if files_format is None
                                       else FILES_PATH, query=query)
    if status != 200:
        _error(step, status, body)
    try:
        task_id = _json_body(body)
    except ValueError:
        raise ChainError(mask("%s: taskId не JSON: %s" % (step, str(body)[:200])))
    if isinstance(task_id, float):
        task_id = int(task_id)
    if not isinstance(task_id, int) or task_id <= 0:
        raise ChainError("%s: вместо int64 taskId пришло %r" % (step, mask(task_id)))

    task = _poll_task(transport, task_id, interval, timeout_total, sleep, clock)
    return _download(transport, task_id, task, api_base_files, out_dir,
                     files_format or fmt)


def main(argv=None):
    try:
        import argparse
    except ImportError:  # pragma: no cover
        argparse = None
    parser = argparse.ArgumentParser(
        prog="print_statement.py",
        description="Выписка Sber API файлом: print/files -> poll task -> download. "
                    "Токен и сертификаты — только из переменных окружения SBERAPI_*.")
    parser.add_argument("account_number", help="номер счёта, ^[0-9]{20}$")
    parser.add_argument("statement_date", help="дата выписки yyyy-MM-dd")
    parser.add_argument("--format", dest="fmt", default="PDF",
                        choices=PRINT_FORMATS, help="печатный формат (по умолчанию PDF)")
    parser.add_argument("--files-format", choices=FILES_FORMATS,
                        help="экспорт вместо печатной формы")
    parser.add_argument("--encoding", default="WINDOWS", choices=ENCODINGS)
    parser.add_argument("--need-sign", action="store_true",
                        help="файл с УКЭП банка (подпись присоединена)")
    parser.add_argument("--single-file", action="store_true",
                        help="единый многостраничный файл")
    parser.add_argument("--no-attachments", action="store_true",
                        help="без вложений")
    parser.add_argument("--out-dir", default="out")
    parser.add_argument("--poll-interval", type=float, default=3)
    parser.add_argument("--timeout-total", type=float, default=180)
    args = parser.parse_args(argv)

    try:
        path = print_statement(args.account_number, args.statement_date,
                               fmt=args.fmt, need_sign=args.need_sign,
                               single_file=args.single_file,
                               with_attachments=not args.no_attachments,
                               out_dir=args.out_dir,
                               poll_interval=args.poll_interval,
                               timeout_total=args.timeout_total,
                               files_format=args.files_format,
                               encoding=args.encoding)
    except ConfigError as error:
        sys.stderr.write("Транспорт не настроен: %s\n" % mask(str(error)))
        return 2
    except ChainError as error:
        # Текст уже замашен по частям (`_masked_join`); повторно гонять его через
        # публичный `mask` нельзя — referenceId в одной строке со словом accessToken
        # будет затёрт.
        sys.stderr.write("Выписка не получена: %s\n" % error)
        return 1
    except TransportError as error:
        sys.stderr.write("Выписка не получена: %s\n" % mask(str(error)))
        return 1
    kind = args.files_format or args.fmt
    print("Файл сохранён: %s (формат запроса: %s; при исполненных операциях за день "
          "банк отдаёт архив с доп. документами)" % (path, kind))
    return 0


if __name__ == "__main__":
    sys.exit(main())
