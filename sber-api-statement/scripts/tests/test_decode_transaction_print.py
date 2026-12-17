# -*- coding: utf-8 -*-
"""Тесты печатной формы одной операции `decode_transaction_print`.

Транспорт — инъекция `transport=` (договор как в sber_http: метод, путь, query,
base), сеть и окружение не нужны. Проверяется: base64 из поля `file` разворачивается
в файл; битый base64 и ошибки банка — `ChainError` без токена в тексте.
"""

import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from decode_transaction_print import ChainError, decode_transaction_print  # noqa: E402

TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
PRINT_PATH = "/fintech/api/v2/statement/transactionId/print"
OPERATION_ID = "6540997758406"
ACCOUNT = "40702810340399653236"
DATE = "2026-12-16"
FILE_BYTES = b"%PDF-1.4\nfake operation form\n%%EOF\n"


class Transport(object):
    def __init__(self, routes):
        self.routes = list(routes)
        self.calls = []

    def __call__(self, method, path, query=None, base=None):
        self.calls.append((method, path, list(query or ()), base))
        for pattern, handler in self.routes:
            if path == pattern:
                return handler(len(self.calls))
        return 404, {}, b'{"cause":"DATA_NOT_FOUND_EXCEPTION"}'


class TestDecode(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sber-statement-test-")

    def decode(self, transport, **kwargs):
        return decode_transaction_print(OPERATION_ID, ACCOUNT, DATE,
                                        out_dir=self.dir, transport=transport,
                                        **kwargs)

    def test_base64_saved_to_file(self):
        body = json.dumps({"file": base64.b64encode(FILE_BYTES).decode("ascii")}).encode()
        transport = Transport([(PRINT_PATH, lambda _n: (200, {}, body))])
        path = self.decode(transport)
        self.assertTrue(os.path.isfile(str(path)), str(path))
        with open(str(path), "rb") as handle:
            self.assertEqual(handle.read(), FILE_BYTES)
        self.assertTrue(str(path).lower().endswith(".pdf"))

    def test_format_and_query(self):
        body = json.dumps({"file": base64.b64encode(FILE_BYTES).decode("ascii")}).encode()
        transport = Transport([(PRINT_PATH, lambda _n: (200, {}, body))])
        path = self.decode(transport, fmt="RTF")
        method, called, query, _base = transport.calls[0]
        self.assertEqual((method, called), ("GET", PRINT_PATH))
        pairs = dict(query)
        self.assertEqual(pairs["id"], OPERATION_ID)
        self.assertEqual(pairs["accountNumber"], ACCOUNT)
        self.assertEqual(pairs["operationDate"], DATE)
        self.assertEqual(pairs["format"], "RTF")
        self.assertTrue(str(path).lower().endswith(".rtf"))

    def test_broken_base64_is_chain_error(self):
        body = json.dumps({"file": "!!!не-base64!!!"}, ensure_ascii=False).encode("utf-8")
        transport = Transport([(PRINT_PATH, lambda _n: (200, {}, body))])
        with self.assertRaises(ChainError) as caught:
            self.decode(transport)
        self.assertIn("base64", str(caught.exception).lower())

    def test_missing_file_field(self):
        transport = Transport([(PRINT_PATH, lambda _n: (200, {}, b"{}"))])
        with self.assertRaises(ChainError):
            self.decode(transport)

    def test_401_body_token_not_leaked(self):
        notice = {"cause": "UNAUTHORIZED",
                  "message": "accessToken not found by value =%s" % TOKEN,
                  "referenceId": "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"}
        transport = Transport([
            (PRINT_PATH, lambda _n: (401, {}, json.dumps(notice, ensure_ascii=False).encode("utf-8"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.decode(transport)
        message = str(caught.exception)
        self.assertNotIn(TOKEN, message)
        self.assertIn("UNAUTHORIZED", message)
        self.assertEqual(len(transport.calls), 1)


if __name__ == "__main__":
    unittest.main()
