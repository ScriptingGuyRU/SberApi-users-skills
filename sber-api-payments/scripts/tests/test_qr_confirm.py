# -*- coding: utf-8 -*-
"""Тесты QR-подтверждения РПП (`qr_confirm`) и генератора `externalId`.

Сеть не нужна: транспорт подставляется инъекцией `transport=` с договором
`transport(method, path, *, query=None, base=None, json_body=None) ->
(status, headers, body)` (расширение договора `sber_http.request`; мок получает
json_body тем объектом, который скилл послал в тело). `make_external_id` сети
не трогает в принципе.

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-payments/scripts/tests -v
"""

import base64
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import qr_confirm as qr_module  # noqa: E402  (мок транспорта для CLI)
import sber_http  # noqa: E402  (импорт после настройки sys.path; проверка маски)
from qr_confirm import ChainError, qr_confirm  # noqa: E402
from make_external_id import main as make_id_main  # noqa: E402
from make_external_id import make_external_id  # noqa: E402

TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
# Валидный UUID: на строке со словом accessToken эвристика `mask` вырезает ровно
# такие значения, поэтому referenceId обязан пережить склейку текста ошибки.
REFERENCE_ID = "95fc1390-bb33-4f34-b16e-9274c46443e7"
QR_PATH = "/fintech/api/v1/payments/qr-confirm"
OPERATION_ID = "87ec1389-aa22-4f23-a15d-8273b35332d6"
DOC_IDS = [
    "739b63f1-a5b2-4150-a152-e22eb39a3386",
    "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6",
]
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake qr png bytes" * 3


def qr_body(**overrides):
    """Ответ 200 метода qr-confirm (поля — из карточки references/methods.md)."""
    body = {
        "operationId": OPERATION_ID,
        "qrCodeLink": "https://m.sberbank.ru/sb/qr/pay/87ec1389",
        "qrCodeData": "https://bank.ru/pay?doc=739b63f1&doc=22a6dd81",
        "qrCodeMobileVersion": "Отсканируйте в приложении СберБизнес версии от 4.0.1 и выше",
        "qrCodeImageBase64": base64.b64encode(PNG_BYTES).decode("ascii"),
        "creationDateTime": "2026-12-17T08:08:13Z",
        "timeToLiveTotal": 300,
        "timeToLiveLeft": 297,
    }
    body.update(overrides)
    for key, value in list(body.items()):
        if value is None:
            del body[key]
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


class Transport(object):
    """Мок-транспорт с записью вызовов (включая JSON-тело POST)."""

    def __init__(self, routes, default=(404, {}, b'{"cause":"DATA_NOT_FOUND_EXCEPTION"}')):
        self.routes = list(routes)
        self.default = default
        self.calls = []  # (method, path, query, base, json_body)

    def __call__(self, method, path, query=None, base=None, json_body=None):
        self.calls.append((method, path, query, base, json_body))
        for pattern, handler in self.routes:
            if path == pattern or path.endswith(pattern):
                status, headers, body = handler(len(self.calls))
                return status, headers, body
        return self.default

    def paths(self):
        return [call[1] for call in self.calls]


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sber-payments-test-")

    def run_qr(self, transport, ids=DOC_IDS):
        return qr_confirm(ids, out_dir=self.dir, transport=transport)


class TestValidationBeforeNetwork(_Base):
    def test_six_ids_raise_valueerror_without_any_call(self):
        transport = Transport([])
        ids = ["id-%02d" % n for n in range(6)]
        with self.assertRaises(ValueError):
            self.run_qr(transport, ids)
        self.assertEqual(transport.calls, [])  # до сети не дошло

    def test_empty_list_raises_valueerror_without_any_call(self):
        transport = Transport([])
        with self.assertRaises(ValueError):
            self.run_qr(transport, [])
        self.assertEqual(transport.calls, [])


class TestHappyPath(_Base):
    def test_png_written_and_contract_keys_returned(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body()))])
        result = self.run_qr(transport)
        self.assertEqual(set(result), {"operationId", "qr_png_path", "time_to_live_left"})
        self.assertEqual(result["operationId"], OPERATION_ID)
        self.assertEqual(result["time_to_live_left"], 297)
        png_path = str(result["qr_png_path"])
        self.assertTrue(os.path.isfile(png_path), png_path)
        with open(png_path, "rb") as handle:
            self.assertEqual(handle.read(), PNG_BYTES)
        name = os.path.basename(png_path)
        self.assertTrue(name.startswith("qr-") and name.endswith(".png"), name)
        self.assertEqual(os.path.dirname(png_path), self.dir)

    def test_post_body_and_path(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body()))])
        self.run_qr(transport)
        method, path, _query, _base, json_body = transport.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(path, QR_PATH)
        self.assertEqual(json_body, {"externalDocIds": DOC_IDS})

    def test_no_token_anywhere_in_returned_data(self):
        # возврат — только id/путь/число: токена там быть не может по построению;
        # mask с известным секретом (env) вырезает его из любого текста
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body()))])
        result = self.run_qr(transport)
        self.assertNotIn(TOKEN, json.dumps({k: str(v) for k, v in result.items()}))
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        self.assertNotIn(TOKEN, sber_http.mask(json.dumps({"echo": TOKEN})))


class TestBadResponses(_Base):
    def test_missing_qr_code_link_raises_chain_error(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body(qrCodeLink=None)))])
        with self.assertRaises(ChainError) as caught:
            self.run_qr(transport)
        self.assertIn("qrCodeLink", str(caught.exception))

    def test_missing_base64_image_raises_chain_error(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body(qrCodeImageBase64=None)))])
        with self.assertRaises(ChainError) as caught:
            self.run_qr(transport)
        self.assertIn("qrCodeImageBase64", str(caught.exception))

    def test_corrupt_base64_raises_chain_error(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body(qrCodeImageBase64="!!!not base64!!!")))])
        with self.assertRaises(ChainError):
            self.run_qr(transport)

    def test_non_json_body_raises_chain_error(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {"Content-Type": "text/html"}, b"<html>gate</html>"))])
        with self.assertRaises(ChainError):
            self.run_qr(transport)


class TestNoticeErrors(_Base):
    def test_403_reports_cause_and_scope_and_masks_token(self):
        notice = {
            "cause": "ACTION_ACCESS_EXCEPTION",
            "message": "У вас недостаточно прав для совершения операции. "
                       "accessToken not found by value =%s" % TOKEN,
            "referenceId": "95fc1390-bb33-5g34-b16e-9274c46443e7",
        }
        transport = Transport([
            (QR_PATH, lambda _n: (403, {}, json.dumps(notice, ensure_ascii=False).encode("utf-8"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_qr(transport)
        message = str(caught.exception)
        self.assertIn("ACTION_ACCESS_EXCEPTION", message)
        self.assertIn("PAY_DOC_RU", message)  # подсказка: scope ссылки авторизации
        self.assertIn("95fc1390-bb33-5g34-b16e-9274c46443e7", message)  # referenceId жив
        self.assertNotIn(TOKEN, message)
        self.assertEqual(len(transport.calls), 1)  # 4xx не повторяем

    def test_400_workflow_fault_keeps_bank_message(self):
        notice = {
            "cause": "WORKFLOW_FAULT",
            "message": "Подтверждение по QR-коду доступно только пользователям "
                       "с типом средства подписи OneTimePassword.",
            "referenceId": "95fc1390-bb33-5g34-b16e-9274c46443e7",
        }
        transport = Transport([
            (QR_PATH, lambda _n: (400, {}, json.dumps(notice, ensure_ascii=False).encode("utf-8"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_qr(transport)
        self.assertIn("Единственная подпись", str(caught.exception))  # перевод на человеческий
        self.assertIn("OneTimePassword", str(caught.exception))  # текст банка — дословно


class TestUnknownResultGuidance(_Base):
    """qr-confirm — пишущий метод: unknown-result не имеет права звать к слепому повтору."""

    def test_200_without_link_points_to_reconciliation_not_retry(self):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body(qrCodeLink=None)))])
        with self.assertRaises(ChainError) as caught:
            self.run_qr(transport)
        message = str(caught.exception)
        self.assertIn("qrCodeLink", message)
        self.assertIn("get_state", message)  # сверка через MCP
        self.assertIn("/fintech/api/v1/payments/", message)  # и через GET по externalId
        self.assertNotIn("это читающая часть", message)
        self.assertNotIn("повторите запрос", message.lower())
        self.assertNotIn("повтори запрос", message.lower())


class TestReferenceIdSurvivesMasking(_Base):
    """Регрессия F3: `mask` на склейке сжигал referenceId (UUID) из-за слова accessToken в соседней части."""

    notice = {
        "cause": "ACTION_ACCESS_EXCEPTION",
        "message": "У вас недостаточно прав для совершения операции. "
                   "accessToken not found by value =%s" % TOKEN,
        "referenceId": REFERENCE_ID,  # валидный UUID — ровно мишень эвристики
    }

    def _transport(self):
        return Transport([
            (QR_PATH, lambda _n: (403, {}, json.dumps(self.notice, ensure_ascii=False).encode("utf-8"))),
        ])

    def test_uuid_reference_id_survives_chain_error_text(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        with self.assertRaises(ChainError) as caught:
            self.run_qr(self._transport())
        message = str(caught.exception)
        self.assertIn(REFERENCE_ID, message)  # его просит поддержка — обязан дожить
        self.assertNotIn(TOKEN, message)
        self.assertIn("ACTION_ACCESS_EXCEPTION", message)
        self.assertIn("referenceId", message)

    def test_cli_stderr_keeps_uuid_reference_id(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        transport = self._transport()
        original = qr_module._default_transport
        qr_module._default_transport = lambda: transport
        self.addCleanup(setattr, qr_module, "_default_transport", original)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = qr_module.main([DOC_IDS[0]])
        text = err.getvalue()
        self.assertEqual(code, 1)
        self.assertIn(REFERENCE_ID, text)  # печать не должна портить замазанный текст
        self.assertNotIn(TOKEN, text)
        self.assertIn("PAY_DOC_RU", text)


class TestSafeOutputFileNames(_Base):
    """Регрессия F4: имя PNG строится из серверного operationId — только санитизированный фрагмент."""

    def _run(self, operation_id):
        transport = Transport([(QR_PATH, lambda _n: (200, {}, qr_body(operationId=operation_id)))])
        out = os.path.join(self.dir, "out")
        result = qr_confirm(DOC_IDS, out_dir=out, transport=transport)
        return out, result

    def _assert_contained(self, out, result):
        png = str(result["qr_png_path"])
        name = os.path.basename(png)
        self.assertEqual(name, os.path.basename(png))
        self.assertFalse(os.path.isabs(name), name)
        self.assertIsNone(re.search(r"[/\\]", name), name)
        self.assertNotIn("..", name, name)
        self.assertTrue(name.startswith("qr-") and name.endswith(".png"), name)
        self.assertLessEqual(len(name), 64)
        self.assertEqual(os.path.dirname(os.path.realpath(png)), os.path.realpath(out))
        self.assertTrue(os.path.isfile(png), png)
        with open(png, "rb") as handle:
            self.assertEqual(handle.read(), PNG_BYTES)
        self.assertEqual(len(os.listdir(out)), 1)
        self.assertEqual(sorted(os.listdir(self.dir)), ["out"])

    def test_parent_traversal_operation_id_stays_inside_out_dir(self):
        self._assert_contained(*self._run("../../../../evil"))

    def test_backslash_traversal_operation_id_stays_inside_out_dir(self):
        self._assert_contained(*self._run("..\\..\\..\\evil"))

    def test_absolute_posix_operation_id_stays_inside_out_dir(self):
        self._assert_contained(*self._run("/etc/passwd"))

    def test_absolute_windows_operation_id_stays_inside_out_dir(self):
        self._assert_contained(*self._run("C:\\Windows\\Temp\\evil"))

    def test_weird_characters_are_replaced_not_rejected(self):
        out, result = self._run('qr id;rm -rf`x`|&<>"')
        self._assert_contained(out, result)

    def test_long_operation_id_is_trimmed(self):
        out, result = self._run("a" * 300)
        self._assert_contained(out, result)

    def test_empty_operation_id_falls_back_to_doc_id(self):
        out, result = self._run("")
        self._assert_contained(out, result)


class TestContract(_Base):
    def test_transport_positional_raises_typeerror(self):
        with self.assertRaises(TypeError):
            qr_confirm(DOC_IDS, "out", Transport([]))


class TestMakeExternalId(unittest.TestCase):
    def test_returns_uuid4(self):
        value = make_external_id()
        self.assertIsInstance(value, str)
        parsed = uuid.UUID(value)
        self.assertEqual(parsed.version, 4)
        self.assertEqual(str(parsed), value)

    def test_each_call_is_a_new_id(self):
        self.assertNotEqual(make_external_id(), make_external_id())

    def test_cli_prints_uuid4_to_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = make_id_main([])
        self.assertEqual(code, 0)
        printed = out.getvalue().strip()
        self.assertEqual(uuid.UUID(printed).version, 4)


if __name__ == "__main__":
    unittest.main()
