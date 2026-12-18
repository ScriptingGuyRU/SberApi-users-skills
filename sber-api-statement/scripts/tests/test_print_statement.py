# -*- coding: utf-8 -*-
"""Тесты цепочки печатной формы выписки `print_statement`.

Сеть не нужна: транспорт подставляется инъекцией `transport=` с договором
`transport(method, path, *, query=None, base=None) -> (status, headers, body)`
(тот же договор, что у `sber_http.request`, но уже со склеенным путём — query
мок получает списком пар, как передал скилл). Часы и пауза — инъекция
`sleep=`/`clock=`, чтобы поллинг в тестах не спал по-настоящему.

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-statement/scripts/tests -v
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import print_statement as print_module  # noqa: E402
from print_statement import ChainError, print_statement  # noqa: E402

TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
REFERENCE_ID = "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"  # валидный hex UUID — мишень эвристики
TASK_ID = 112346493269132
APIFILES = "https://apifiles-test.sberbank.ru:9444"
PRINT_PATH = "/fintech/api/v1/statement/print"
FILES_PATH = "/fintech/api/v1/statement/files"
POLL_FILES_PATH = "/fintech/api/v1/files/tasks-for-download/%s" % TASK_ID
POLL_STATEMENT_PATH = "/fintech/api/v1/statement/tasks-for-download/%s" % TASK_ID
DOWNLOAD_PATH = "MultiaccountStatements/v1/statement/download/%s" % TASK_ID
TASK_NAME = "СберБизнес. Выписка за 2022.04.03 счет 40702810340399653236.zip"
TASK_URL = "https://bf2.testsbi.sberbank.ru:9443/sbns-app/download/b1810b5f-c352-4b78-bd77-58482d9a097e"
PDF_BYTES = b"%PDF-1.4\nfake statement bytes\n%%EOF\n"


def task_body(state):
    body = {"id": TASK_ID, "state": state}
    if state == "EXECUTED":
        body["filename"] = TASK_NAME
        body["url"] = TASK_URL
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


class Clock(object):
    """Фиктивные часы: sleep двигает время, монотонность читается тестом."""

    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Transport(object):
    """Мок-транспорт с записью вызовов; маршруты — список (path, fn) с counter."""

    def __init__(self, routes, default=(404, {}, b'{"cause":"DATA_NOT_FOUND_EXCEPTION"}')):
        self.routes = list(routes)
        self.default = default
        self.calls = []  # (method, path, query, base)

    def __call__(self, method, path, query=None, base=None):
        self.calls.append((method, path, list(query or ()), base))
        for pattern, handler in self.routes:
            if path == pattern or path.endswith(pattern):
                status, headers, body = handler(len(self.calls))
                return status, headers, body
        return self.default

    def paths(self):
        return [call[1] for call in self.calls]


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sber-statement-test-")
        # каталог с артефактами живёт только в этом тесте, иначе после suites
        # в %TEMP% остаются pdf/zip-файлы выписок
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.clock = Clock()

    def run_chain(self, transport, **kwargs):
        account = kwargs.pop("account", "40702810340399653236")
        date = kwargs.pop("date", "2026-12-16")
        kwargs.setdefault("api_base_files", APIFILES)
        kwargs.setdefault("poll_interval", 3)
        kwargs.setdefault("timeout_total", 30)
        return print_statement(account, date, out_dir=self.dir, transport=transport,
                               sleep=self.clock.sleep, clock=self.clock.monotonic,
                               **kwargs)


class TestHappyPath(_Base):
    def test_file_saved_with_task_filename(self):
        polls = {1: task_body("PROCESSING"), 2: task_body("EXECUTED")}

        def poll(_n):
            return 200, {}, polls[_n]

        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, poll),
            (DOWNLOAD_PATH, lambda _n: (200, {"Content-Type": "application/octet-stream"},
                                        PDF_BYTES)),
        ])
        path = self.run_chain(transport)
        self.assertTrue(os.path.isfile(str(path)), str(path))
        with open(str(path), "rb") as handle:
            self.assertEqual(handle.read(), PDF_BYTES)
        self.assertEqual(os.path.basename(str(path)), TASK_NAME)
        # формат запомнить из запроса: задача могла вернуться и без расширения
        self.assertEqual(len(transport.calls), 3)
        self.assertEqual(transport.calls[0][1], PRINT_PATH)
        self.assertEqual(transport.calls[2][1], DOWNLOAD_PATH)
        self.assertEqual(transport.calls[2][3], APIFILES)

    def test_print_query_params(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("EXECUTED"))),
            (DOWNLOAD_PATH, lambda _n: (200, {}, PDF_BYTES)),
        ])
        self.run_chain(transport, fmt="DOCX", need_sign=True, single_file=True,
                       with_attachments=False)
        method, path, query, _base = transport.calls[0]
        self.assertEqual(method, "GET")
        pairs = dict(query)
        self.assertEqual(pairs["accountNumber"], "40702810340399653236")
        self.assertEqual(pairs["statementDate"], "2026-12-16")
        self.assertEqual(list(pairs["format[]"]), ["DOCX"])
        self.assertEqual(pairs["needSign"], True)
        self.assertEqual(pairs["singleFile"], True)
        self.assertEqual(pairs["withAttachments"], False)

    def test_polling_pauses_at_least_one_second(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("PROCESSING")
                                          if _n <= 3 else task_body("EXECUTED"))),
            (DOWNLOAD_PATH, lambda _n: (200, {}, PDF_BYTES)),
        ])
        self.run_chain(transport, poll_interval=0)  # защитный пол не ниже 1 с
        self.assertTrue(self.clock.slept)
        for delta in self.clock.slept:
            self.assertGreaterEqual(delta, 1)

    def test_statement_poll_path_used_after_404_on_files_path(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (404, {}, b"{}")),
            (POLL_STATEMENT_PATH, lambda _n: (200, {}, task_body("EXECUTED"))),
            (DOWNLOAD_PATH, lambda _n: (200, {}, PDF_BYTES)),
        ])
        path = self.run_chain(transport)
        self.assertTrue(os.path.isfile(str(path)))
        self.assertIn(POLL_STATEMENT_PATH, transport.paths())

    def test_download_falls_back_to_task_url(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("EXECUTED"))),
            (DOWNLOAD_PATH, lambda _n: (404, {}, b"{}")),
            (TASK_URL, lambda _n: (200, {}, PDF_BYTES)),
        ])
        path = self.run_chain(transport)
        self.assertTrue(os.path.isfile(str(path)))
        self.assertIn(TASK_URL, transport.paths())


class TestContract(_Base):
    def test_transport_as_eighth_positional_raises_typeerror(self):
        # контракт брифа: параметры цепочки после out_dir — только именованные;
        # транспорт 8-м позиционным аргументом не должен подставляться молча
        with self.assertRaises(TypeError):
            print_statement("40702810340399653236", "2026-12-16", "PDF",
                            True, True, True, "out", Transport([]))

    def test_file_id_taken_from_task_id_not_step_one_task_id(self):
        # fileId = id задачи из ответа поллинга (chains.md, methods.md), taskId — фолбэк
        task = {"id": 900000000001, "state": "EXECUTED",
                "filename": "vypiska.pdf", "url": TASK_URL}
        download_path = "MultiaccountStatements/v1/statement/download/900000000001"
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, json.dumps(task, ensure_ascii=False).encode("utf-8"))),
            (download_path, lambda _n: (200, {}, PDF_BYTES)),
        ])
        path = self.run_chain(transport)
        self.assertTrue(os.path.isfile(str(path)), str(path))
        self.assertEqual(transport.calls[2][1], download_path)


class TestExpired(_Base):
    def test_expired_is_recreate_not_bank_error(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("EXPIRED"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_chain(transport)
        message = str(caught.exception)
        self.assertIn("просрочена", message)
        self.assertIn("заново", message)
        self.assertNotIn("ошибка банка", message.lower())
        # без зацикливания: ровно одна задача, один поллинг, скачивания нет
        self.assertEqual(transport.paths().count(POLL_FILES_PATH), 1)
        self.assertNotIn(DOWNLOAD_PATH, transport.paths())


class TestTimeout(_Base):
    def test_timeout_total_stops_polling(self):
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("PROCESSING"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_chain(transport, timeout_total=10)
        self.assertIn("timeout_total", str(caught.exception))
        # поллинг ограничен: 10 с / 3 с — единицы обращений, не десятки
        self.assertLessEqual(transport.paths().count(POLL_FILES_PATH), 6)
        self.assertNotIn(DOWNLOAD_PATH, transport.paths())


class TestErrorsAreMasked(_Base):
    def test_401_message_has_no_token(self):
        notice = {"cause": "UNAUTHORIZED",
                  "message": "accessToken not found by value =%s" % TOKEN,
                  "referenceId": "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"}
        transport = Transport([
            (PRINT_PATH, lambda _n: (401, {}, json.dumps(notice, ensure_ascii=False).encode("utf-8"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_chain(transport)
        message = str(caught.exception)
        self.assertNotIn(TOKEN, message)
        self.assertIn("UNAUTHORIZED", message)
        self.assertEqual(len(transport.calls), 1)  # 4xx не повторяем

    def test_task_error_state_reports_message(self):
        body = json.dumps({"id": TASK_ID, "state": "ERROR",
                           "message": "При выполнении операции произошла ошибка"},
                          ensure_ascii=False).encode("utf-8")
        transport = Transport([
            (PRINT_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, body)),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_chain(transport)
        self.assertIn("ERROR", str(caught.exception))


class TestExportMode(_Base):
    def test_files_format_uses_files_endpoint(self):
        transport = Transport([
            (FILES_PATH, lambda _n: (200, {}, json.dumps(TASK_ID).encode())),
            (POLL_FILES_PATH, lambda _n: (200, {}, task_body("EXECUTED"))),
            (DOWNLOAD_PATH, lambda _n: (200, {}, PDF_BYTES)),
        ])
        path = self.run_chain(transport, files_format="1C", encoding="UTF8")
        self.assertTrue(os.path.isfile(str(path)))
        method, called_path, query, _base = transport.calls[0]
        self.assertEqual(called_path, FILES_PATH)
        pairs = dict(query)
        self.assertEqual(pairs["format"], "1C")
        self.assertEqual(pairs["encoding"], "UTF8")
        self.assertNotIn(PRINT_PATH, transport.paths())

    def test_unknown_files_format_rejected_without_calls(self):
        transport = Transport([])
        with self.assertRaises(ChainError):
            self.run_chain(transport, files_format="EXCEL")  # печатный, не экспортный
        self.assertEqual(transport.calls, [])


class TestReferenceIdSurvivesMasking(_Base):
    """Регрессия 3F: `mask` на склейке сжигал referenceId (UUID) из-за слова accessToken в соседней части."""

    notice = {
        "cause": "UNAUTHORIZED",
        "message": "accessToken not found by value =%s" % TOKEN,
        "referenceId": REFERENCE_ID,
    }

    def _notice_transport(self):
        return Transport([
            (PRINT_PATH, lambda _n: (401, {}, json.dumps(self.notice, ensure_ascii=False).encode("utf-8"))),
        ])

    def test_401_uuid_reference_id_survives_chain_error_text(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        with self.assertRaises(ChainError) as caught:
            self.run_chain(self._notice_transport())
        message = str(caught.exception)
        self.assertIn(REFERENCE_ID, message)  # его просит поддержка — обязан дожить
        self.assertNotIn(TOKEN, message)
        self.assertIn("UNAUTHORIZED", message)
        self.assertIn("referenceId", message)

    def test_cli_stderr_keeps_uuid_reference_id(self):
        # кто пере-маскирует готовую строку ChainError на границе вывода, снова сожрёт referenceId
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        transport = self._notice_transport()
        original = print_module._default_transport_and_base
        print_module._default_transport_and_base = lambda: (transport, APIFILES)
        self.addCleanup(setattr, print_module, "_default_transport_and_base", original)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = print_module.main(["40702810340399653236", "2026-12-16",
                                      "--out-dir", self.dir])
        text = err.getvalue()
        self.assertEqual(code, 1)
        self.assertIn(REFERENCE_ID, text)  # печать не должна портить замазанный по частям текст
        self.assertNotIn(TOKEN, text)


if __name__ == "__main__":
    unittest.main()
