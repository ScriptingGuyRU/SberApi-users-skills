# -*- coding: utf-8 -*-
"""Тесты `invoice_link` — ссылка на печатную форму счёта на оплату + TTL.

Сеть не нужна: транспорт подставляется инъекцией `transport=` с договором
`transport(method, path, query=None, base=None, headers=None) -> (status, headers, body)`
(тот же договор, что у `sber_http.request`, но путь уже с подставленным id).
Часы — `now=` (aware datetime), чтобы срок жизни ссылки считался детерминированно.

Запуск из папки скилла:
    python -m unittest discover -s scripts/tests -v
или из корня коллекции:
    python -m unittest discover -s sber-api-invoices/scripts/tests -v
"""

import contextlib
import io
import json
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import invoice_link as module  # noqa: E402  (импорт после настройки sys.path)
from invoice_link import ChainError, expiry_warning, invoice_link  # noqa: E402

INVOICE_ID = "4763ed99-1825-4897-8c16-03cdceaf7f30"
INVOICE_PATH = "/fintech/api/v1/payment-invoice/%s" % INVOICE_ID
PRINT_LINK = ("https://efs-sbbol-ift-web.testsbi.sberbank.ru:9443/ic/ufs/sbbol-ddm-web/"
              "07.000/rest/external/print-email/47620abf-afb0-42e1-8b1f-db77c2921a33")
UPLOADED_DOC_ID = "0f9e8d7c-6b5a-4321-9876-5a4c3d2e1f00"
TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
REFERENCE_ID = "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"  # валидный hex UUID — мишень эвристики
NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
# Боевой `_default_transport` запоминается до патчей: мок подставляется на время
# теста и возвращается обратно (delattr оставил бы модуль без функции).
ORIGINAL_DEFAULT_TRANSPORT = module._default_transport


def patch_default_transport(test, transport):
    module._default_transport = lambda: transport
    test.addCleanup(setattr, module, "_default_transport", ORIGINAL_DEFAULT_TRANSPORT)


def invoice_body(link_key="externalPrintLink", life_time=72, unit="hour",
                 bank_status="SENT", created="2026-12-17T10:00:00Z"):
    """Ответ GET /payment-invoice/{id}: paymentInvoice.externalPrintLink + uploadedDocId."""
    invoice = {
        "id": INVOICE_ID,
        "docNumber": "1",
        "bankStatus": bank_status,
        "createDateTime": created,
        "uploadedDocId": UPLOADED_DOC_ID,
        link_key: {"link": PRINT_LINK, "lifeTime": life_time, "lifeTimeUnit": unit},
    }
    return json.dumps({"paymentInvoice": invoice}, ensure_ascii=False).encode("utf-8")


def notice_body(cause, message):
    return json.dumps({"cause": cause, "message": message, "referenceId": REFERENCE_ID,
                       "internalErrorCode": "433.1.1000"}, ensure_ascii=False).encode("utf-8")


class Transport(object):
    """Мок-транспорт с записью вызовов (method, path, query, base, headers)."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, path, query=None, base=None, headers=None):
        self.calls.append((method, path, list(query or ()), base, dict(headers or {})))
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[index]

    def paths(self):
        return [call[1] for call in self.calls]

    def headers(self):
        return self.calls[0][4]


class TestParsing(unittest.TestCase):
    def test_parses_print_link_and_uploaded_doc_id(self):
        transport = Transport([(200, {}, invoice_body())])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertEqual(info["link"], PRINT_LINK)
        self.assertEqual(info["life_time"], 72)
        self.assertEqual(info["life_time_unit"], "hour")
        self.assertEqual(info["bank_status"], "SENT")
        self.assertEqual(info["uploaded_doc_id"], UPLOADED_DOC_ID)
        self.assertEqual(transport.calls[0][0], "GET")
        self.assertEqual(transport.calls[0][1], INVOICE_PATH)

    def test_accepts_short_key_link_inside_payment_invoice(self):
        # docs встречаются оба имени блока ссылки — читать оба, не выдумывая третий
        transport = Transport([(200, {}, invoice_body(link_key="link"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertEqual(info["link"], PRINT_LINK)

    def test_accepts_create_response_shape_without_wrapper(self):
        # ответ POST /payment-invoice (201) отдаёт блок ссылки верхним уровнем —
        # его тоже можно подать в этот же разбор
        body = json.dumps({"paymentInvoiceId": INVOICE_ID, "docNumber": "1",
                           "bankStatus": "SENT",
                           "link": {"link": PRINT_LINK, "lifeTime": 72,
                                    "lifeTimeUnit": "hour"}}).encode("utf-8")
        transport = Transport([(201, {}, body)])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertEqual(info["link"], PRINT_LINK)
        self.assertEqual(info["life_time"], 72)

    def test_body_as_str_is_accepted(self):
        transport = Transport([(200, {}, invoice_body().decode("utf-8"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertEqual(info["link"], PRINT_LINK)

    def test_missing_id_is_rejected_before_network(self):
        transport = Transport([(200, {}, invoice_body())])
        for bad in ("", None, "12345", "4763ed99-1825-4897-8c16-03cdceaf7f3/",
                    "../../admin/users"):
            with self.assertRaises(ValueError):
                invoice_link(bad, transport=transport, now=NOW)
        self.assertEqual(transport.calls, [])

    def test_transport_as_positional_raises_typeerror(self):
        # контракт брифа: после payment_invoice_id — только именованные параметры
        with self.assertRaises(TypeError):
            invoice_link(INVOICE_ID, Transport([(200, {}, invoice_body())]))


class TestRequestIdHeader(unittest.TestCase):
    def test_x_rq_uid_is_uuid4_and_is_sent(self):
        transport = Transport([(200, {}, invoice_body())])
        invoice_link(INVOICE_ID, transport=transport, now=NOW)
        value = transport.headers().get("X-Rq-Uid")
        self.assertIsNotNone(value, "заголовок X-Rq-Uid обязателен для метода")
        parsed = uuid.UUID(str(value))
        self.assertEqual(parsed.version, 4)
        self.assertEqual(str(parsed), str(value).lower())

    def test_each_call_gets_its_own_request_id(self):
        transport = Transport([(200, {}, invoice_body())])
        invoice_link(INVOICE_ID, transport=transport, now=NOW)
        invoice_link(INVOICE_ID, transport=transport, now=NOW)
        first = transport.calls[0][4]["X-Rq-Uid"]
        second = transport.calls[1][4]["X-Rq-Uid"]
        self.assertNotEqual(first, second)


class TestNotFound(unittest.TestCase):
    def test_404_says_invoice_not_found_with_reference_id(self):
        transport = Transport([(404, {}, notice_body("DATA_NOT_FOUND_EXCEPTION",
                                                    "Данные не найдены"))])
        with self.assertRaises(ChainError) as caught:
            invoice_link(INVOICE_ID, transport=transport, now=NOW)
        message = str(caught.exception)
        self.assertIn("счёт не найден", message)
        self.assertIn("DATA_NOT_FOUND_EXCEPTION", message)
        self.assertIn(REFERENCE_ID, message)  # его просит поддержка — обязан дожить
        self.assertEqual(len(transport.calls), 1)  # повторов нет

    def test_dict_error_body_is_parsed_too(self):
        # мок транспорта вправе вернуть уже разобранный dict — cause/referenceId не теряются
        transport = Transport([(404, {}, {"cause": "DATA_NOT_FOUND_EXCEPTION",
                                         "message": "Данные не найдены",
                                         "referenceId": REFERENCE_ID})])
        with self.assertRaises(ChainError) as caught:
            invoice_link(INVOICE_ID, transport=transport, now=NOW)
        message = str(caught.exception)
        self.assertIn("счёт не найден", message)
        self.assertIn(REFERENCE_ID, message)

    def test_no_link_in_response_is_not_called_a_link(self):
        body = json.dumps({"paymentInvoice": {"id": INVOICE_ID, "bankStatus": "ERROR",
                                              "bankComment": "Некорректные реквизиты"}}
                          ).encode("utf-8")
        transport = Transport([(200, {}, body)])
        with self.assertRaises(ChainError) as caught:
            invoice_link(INVOICE_ID, transport=transport, now=NOW)
        message = str(caught.exception)
        self.assertIn("печатн", message)
        self.assertIn("ERROR", message)


class TestSecretsNeverLeak(unittest.TestCase):
    """Регрессия правила 6: токен и чужие base64-блобы не попадают в вывод."""

    def test_401_token_masked_and_reference_id_survives(self):
        transport = Transport([(401, {}, notice_body(
            "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))])
        with self.assertRaises(ChainError) as caught:
            invoice_link(INVOICE_ID, transport=transport, now=NOW)
        message = str(caught.exception)
        self.assertNotIn(TOKEN, message)
        self.assertIn(REFERENCE_ID, message)
        self.assertIn("UNAUTHORIZED", message)

    def test_environment_token_never_printed(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        transport = Transport([(401, {}, notice_body(
            "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))])
        patch_default_transport(self, transport)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = module.main([INVOICE_ID])
        text = err.getvalue()
        self.assertEqual(code, 1)
        self.assertNotIn(TOKEN, text)
        self.assertIn(REFERENCE_ID, text)

    def test_non_json_error_body_is_truncated_not_dumped(self):
        blob = "SGVsbG8=" + "A" * 4000  # похожий на base64 блоб из тела ошибки
        transport = Transport([(500, {}, ("<html>%s</html>" % blob).encode("utf-8"))])
        with self.assertRaises(ChainError) as caught:
            invoice_link(INVOICE_ID, transport=transport, now=NOW)
        message = str(caught.exception)
        self.assertNotIn(blob, message)
        self.assertLess(len(message), 1200)

    def test_cli_stdout_has_no_token_on_success(self):
        transport = Transport([(200, {}, invoice_body())])
        patch_default_transport(self, transport)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.main([INVOICE_ID])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn(PRINT_LINK, text)
        self.assertIn("SENT", text)
        self.assertNotIn(TOKEN, text)


class TestTtlWarnings(unittest.TestCase):
    def test_zero_life_time_warns(self):
        transport = Transport([(200, {}, invoice_body(life_time=0))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))

    def test_negative_life_time_warns(self):
        transport = Transport([(200, {}, invoice_body(life_time=-5))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))

    def test_deadline_already_passed_warns(self):
        transport = Transport([(200, {}, invoice_body(life_time=72, unit="hour",
                                                      created="2026-12-01T10:00:00Z"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))

    def test_unknown_life_time_unit_warns(self):
        transport = Transport([(200, {}, invoice_body(unit="fortnight"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))

    def test_missing_life_time_warns(self):
        body = json.dumps({"paymentInvoice": {"bankStatus": "SENT",
                                              "link": {"link": PRINT_LINK}}}).encode("utf-8")
        transport = Transport([(200, {}, body)])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))

    def test_expired_bank_status_says_recreate_not_bank_error(self):
        transport = Transport([(200, {}, invoice_body(bank_status="EXPIRED"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        warning = expiry_warning(info, now=NOW)
        self.assertIn("ссылка могла истечь", warning)
        self.assertIn("пересоздай", warning)
        self.assertNotIn("ошибка банка", warning.lower())

    def test_fresh_link_has_no_warning(self):
        transport = Transport([(200, {}, invoice_body(life_time=72, unit="hour",
                                                      created="2026-12-17T10:00:00Z"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIsNone(expiry_warning(info, now=NOW))

    def test_day_unit_is_understood(self):
        transport = Transport([(200, {}, invoice_body(life_time=3, unit="day",
                                                     created="2026-12-17T10:00:00Z"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIsNone(expiry_warning(info, now=NOW))
        transport = Transport([(200, {}, invoice_body(life_time=1, unit="minute",
                                                      created="2026-12-17T10:00:00Z"))])
        info = invoice_link(INVOICE_ID, transport=transport, now=NOW)
        self.assertIn("ссылка могла истечь", expiry_warning(info, now=NOW))


class TestCli(unittest.TestCase):
    def setUp(self):
        self.captured_stdout = io.StringIO()

    def _run(self, transport, argv=None):
        module._default_transport = lambda: transport
        self.addCleanup(setattr, module, "_default_transport",
                        ORIGINAL_DEFAULT_TRANSPORT)
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(argv if argv is not None else [INVOICE_ID])
        return code, out.getvalue(), err.getvalue()

    def test_cli_prints_dict_with_link_ttl_status(self):
        transport = Transport([(200, {}, invoice_body())])
        code, text, _err = self._run(transport)
        self.assertEqual(code, 0)
        self.assertIn('"link"', text)
        self.assertIn('"ttl"', text)
        self.assertIn('"status"', text)
        self.assertIn("72 hour", text)
        self.assertIn("SENT", text)

    def test_cli_warns_when_life_time_expired(self):
        transport = Transport([(200, {}, invoice_body(life_time=0,
                                                     created="2026-12-01T10:00:00Z"))])
        code, text, _err = self._run(transport)
        self.assertEqual(code, 0)
        self.assertIn("ссылка могла истечь", text)

    def test_cli_bad_id_exits_3_without_network(self):
        transport = Transport([(200, {}, invoice_body())])
        code, _out, err = self._run(transport, ["ne-uuid"])
        self.assertEqual(code, 3)
        self.assertEqual(transport.calls, [])
        self.assertTrue(err.strip())


if __name__ == "__main__":
    unittest.main()
