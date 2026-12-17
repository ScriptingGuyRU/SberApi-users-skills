# -*- coding: utf-8 -*-
"""Тесты транспортного хелпера `sber_http`.

Сеть и openssl в тестах не нужны:
  * транспорт подставляется инъекцией `opener=` (мок-транспорт с договором
    `opener(method, url, body, headers, timeout) -> (status, headers, body)`);
  * `Config` собирается напрямую, без чтения окружения и без чтения сертификатов;
  * недоступность `openssl` имитируется патчем `shutil.which`.

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-common/scripts/tests -v
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

try:
    from unittest import mock
except ImportError:  # pragma: no cover - Python 3.8 без mock в unittest
    import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sber_http  # noqa: E402  (импорт после настройки sys.path)

TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
PEM_TEXT = (
    "-----BEGIN PRIVATE KEY-----\n"
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcw\n"
    "-----END PRIVATE KEY-----\n"
    "-----BEGIN CERTIFICATE-----\n"
    "MIIDVjCCAj6gAwIBAgIQAb2\n"
    "-----END CERTIFICATE-----\n"
)

NOTICE = {
    "cause": "ACTION_ACCESS_EXCEPTION",
    "referenceId": "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6",
    "message": "Операция не может быть выполнена: доступ к ресурсу запрещен",
    "internalErrorCode": "234.1-1003",
    "checks": [{"level": "ERROR", "message": "нет операции PAY_DOC_RU", "fields": ["scope"]}],
}


class _Files(object):
    """Временные файлы-обманки для проверок путей из окружения."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="sber-http-test-")
        self.ca = os.path.join(self.dir, "chain.pem")
        self.cert = os.path.join(self.dir, "client.pem")
        self.pfx = os.path.join(self.dir, "client.p12")
        for path in (self.ca, self.cert):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
        with open(self.pfx, "wb") as handle:
            handle.write(b"0\x82 fake pkcs12")
        return self

    def __exit__(self, *exc):
        for path in (self.ca, self.cert, self.pfx):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass
        return False


def make_config(**overrides):
    fields = dict(
        base_url="https://fintech-test.sberbank.ru:9443",
        token=TOKEN,
        ca_bundle="chain.pem",
        pem_path="client.pem",
        pfx_path=None,
        pfx_password=None,
        env="sandbox",
        api_base_files="https://apifiles-test.sberbank.ru:9444",
    )
    fields.update(overrides)
    return sber_http.Config(**fields)


class FakeOpener(object):
    """Мок-транспорт: отдаёт заготовленные ответы или бросает заготовленные ошибки."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, method, url, body, headers, timeout):
        self.calls.append({"method": method, "url": url, "body": body,
                           "headers": dict(headers), "timeout": timeout})
        item = self.script.pop(0) if self.script else ("500", {}, b"empty script")
        if isinstance(item, Exception):
            raise item
        status, headers, body = item
        return status, headers, body


class GetEnvConfigTests(unittest.TestCase):

    def test_missing_token_names_the_variable(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.get_env_config()
        self.assertIn("SBERAPI_ACCESS_TOKEN", str(ctx.exception))

    def test_missing_ca_bundle_names_the_variable(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_PEM_PATH": f.cert,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.get_env_config()
        self.assertIn("SBERAPI_CA_BUNDLE", str(ctx.exception))

    def test_missing_client_cert_names_both_alternatives(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.get_env_config()
        message = str(ctx.exception)
        self.assertIn("SBERAPI_PEM_PATH", message)
        self.assertIn("SBERAPI_PFX_PATH", message)

    def test_pfx_without_password_names_the_password_variable(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PFX_PATH": f.pfx,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.get_env_config()
        self.assertIn("SBERAPI_PFX_PASSWORD", str(ctx.exception))

    def test_unknown_contour_names_the_variable(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "pre-prod",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.get_env_config()
        self.assertIn("SBERAPI_ENV", str(ctx.exception))

    def test_absent_contour_defaults_to_sandbox(self):
        with _Files() as f:
            env = {
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = sber_http.get_env_config()
        self.assertEqual("sandbox", cfg.env)
        self.assertEqual("https://fintech-test.sberbank.ru:9443", cfg.base_url)
        self.assertEqual("https://apifiles-test.sberbank.ru:9444", cfg.api_base_files)

    def test_prod_hosts_by_contour(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "prod",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
            }
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = sber_http.get_env_config()
        self.assertEqual("https://fintech.sberbank.ru:9443", cfg.base_url)
        self.assertEqual("https://apifiles.sberbank.ru:9443", cfg.api_base_files)

    def test_base_url_overrides_win(self):
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
                "SBERAPI_BASE_URL": "https://iftfintech.testsbi.sberbank.ru:9443",
                "SBERAPI_APIFILES_BASE": "https://ift-apifiles.testsbi.sberbank.ru:8909",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = sber_http.get_env_config()
        self.assertEqual("https://iftfintech.testsbi.sberbank.ru:9443", cfg.base_url)
        self.assertEqual("https://ift-apifiles.testsbi.sberbank.ru:8909", cfg.api_base_files)

    def test_token_is_not_in_repr(self):
        cfg = make_config()
        self.assertNotIn(TOKEN, repr(cfg))
        self.assertNotIn(TOKEN, str(cfg))
        self.assertNotIn(TOKEN, cfg.describe())

    def test_blank_optional_variables_are_not_required(self):
        """PEM задан — требовать PFX/пароль нельзя (иначе скрипт не заведётся)."""
        with _Files() as f:
            env = {
                "SBERAPI_ENV": "sandbox",
                "SBERAPI_ACCESS_TOKEN": TOKEN,
                "SBERAPI_CA_BUNDLE": f.ca,
                "SBERAPI_PEM_PATH": f.cert,
                "SBERAPI_PFX_PATH": "",
                "SBERAPI_PFX_PASSWORD": "",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = sber_http.get_env_config()
        self.assertEqual(f.cert, cfg.pem_path)
        self.assertIsNone(cfg.pfx_path)

    def test_missing_file_is_reported_with_variable_name(self):
        env = {
            "SBERAPI_ENV": "sandbox",
            "SBERAPI_ACCESS_TOKEN": TOKEN,
            "SBERAPI_CA_BUNDLE": "C:/surely/absent/chain.pem",
            "SBERAPI_PEM_PATH": "C:/surely/absent/client.pem",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(sber_http.ConfigError) as ctx:
                sber_http.get_env_config()
        self.assertIn("SBERAPI_CA_BUNDLE", str(ctx.exception))


class MaskTests(unittest.TestCase):

    def test_masks_token_value_in_plain_string(self):
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            out = sber_http.mask("Ошибка авторизации по Access Token %s" % TOKEN)
        self.assertNotIn(TOKEN, out)
        self.assertIn("***", out)

    def test_masks_recursively_in_nested_structures(self):
        obj = {
            "cause": "UNAUTHORIZED",
            "checks": [
                {"message": "token=%s" % TOKEN, "fields": ["Authorization"]},
                ["Bearer %s" % TOKEN],
            ],
            "nested": {"deep": [{"hint": TOKEN}]},
        }
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            out = sber_http.mask(obj)
        blob = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(TOKEN, blob)
        self.assertEqual("UNAUTHORIZED", out["cause"])          # прочие значения не трогаем
        self.assertIsInstance(out["checks"], list)               # структура сохраняется
        self.assertEqual("Authorization", out["checks"][0]["fields"][0])

    def test_masks_whole_pem_block(self):
        text = "ключ клиента:\n%s\nконец" % PEM_TEXT
        out = sber_http.mask(text)
        self.assertNotIn("BEGIN PRIVATE KEY", out)
        self.assertNotIn("MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcw", out)
        self.assertNotIn("-----END CERTIFICATE-----", out)
        self.assertIn("***", out)
        self.assertIn("ключ клиента", out)

    def test_masks_bearer_header_without_env_token(self):
        """Банк печатает токен в тексте ошибки; значение может отличаться от env."""
        with mock.patch.dict(os.environ, {}, clear=True):
            out = sber_http.mask("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.sig")
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", out)
        self.assertIn("Bearer ***", out)

    def test_masks_access_token_label_even_without_bearer(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = sber_http.mask("accessToken not found by value =11111111-2222-3333-4444-555555555555-1")
        self.assertNotIn("11111111-2222-3333-4444-555555555555-1", out)

    def test_leaves_scalars_and_empty_input_alone(self):
        self.assertEqual(7, sber_http.mask(7))
        self.assertIsNone(sber_http.mask(None))
        self.assertEqual("", sber_http.mask(""))
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": ""}, clear=True):
            self.assertEqual("обычный текст", sber_http.mask("обычный текст"))

    def test_masks_bytes_input(self):
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            out = sber_http.mask(("тело " + TOKEN).encode("utf-8"))
        self.assertNotIn(TOKEN, out if isinstance(out, str) else out.decode("utf-8", "replace"))

    def test_stale_config_token_is_masked_without_heuristic_help(self):
        """Реестр секретов: токен переживает ротацию env и не обязан похожеть на Bearer/UUID."""
        stale = "zK9qW2mT7xLd4nBvR8cYh3"
        fresh = "aQ7tN4xVbR2mKpLs9YcD6e"
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": stale}, clear=True):
            cfg = sber_http.Config(base_url="https://x", token=stale, ca_bundle="chain.pem")
            self.assertEqual(stale, cfg.token)
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": fresh}, clear=True):
            out = sber_http.mask("повторите запрос, токен подставлен: " + stale)
        self.assertNotIn(stale, out)
        self.assertIn("***", out)

    def test_uuid_token_of_earlier_config_is_masked_after_rotation(self):
        """Config собран до обновления SBERAPI_ACCESS_TOKEN — старый токен не утечёт."""
        stale = "1111aaaa-2222-3333-4444-555566667777-1"
        fresh = "9999bbbb-8888-7777-6666-555544443333-3"
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": stale}, clear=True):
            make_config(token=stale)
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": fresh}, clear=True):
            notice = sber_http.parse_notice(json.dumps(
                {"cause": "UNAUTHORIZED", "message": "токен не найден: " + stale},
                ensure_ascii=False).encode("utf-8"))
        self.assertNotIn(stale, json.dumps(notice, ensure_ascii=False))
        self.assertIn("***", notice["message"])

    def test_two_contours_in_one_session_are_masked(self):
        """sandbox и prod в одной сессии: токен второго контура тоже под маской."""
        sandbox_token = "aaaa1111-bbbb-cccc-dddd-eeeeffff0000-1"
        prod_token = "bbbb9999-8888-7777-6666-555544443333-2"
        with mock.patch.dict(os.environ, {}, clear=True):
            make_config(token=sandbox_token)
            make_config(env="prod", token=prod_token)
            out = sber_http.mask("echo body: " + sandbox_token + " / " + prod_token)
        self.assertNotIn(sandbox_token, out)
        self.assertNotIn(prod_token, out)

    def test_config_registers_pfx_password(self):
        password = "pfx-4417-secret"
        with mock.patch.dict(os.environ, {}, clear=True):
            make_config(pfx_path="client.p12", pfx_password=password)
            out = sber_http.mask("openssl: MAC verify failed with password " + password)
        self.assertNotIn(password, out)

    def test_register_secret_ignores_short_and_non_text_values(self):
        sber_http.register_secret("abc12")          # короткое: изувечило бы любой вывод
        sber_http.register_secret(None)
        sber_http.register_secret(42)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn("abc12", sber_http._secret_values())

    def test_register_secret_accepts_bytes(self):
        secret = b"bX8nQ2wLp6rT4yKvZc"
        sber_http.register_secret(secret)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIn(secret.decode("utf-8"), sber_http._secret_values())
            self.assertNotIn(secret.decode("utf-8"), sber_http.mask("тело bX8nQ2wLp6rT4yKvZc"))


class ParseNoticeTests(unittest.TestCase):

    def test_reads_catalog_fields(self):
        notice = sber_http.parse_notice(json.dumps(NOTICE, ensure_ascii=False).encode("utf-8"))
        self.assertEqual("ACTION_ACCESS_EXCEPTION", notice["cause"])
        self.assertEqual("22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6", notice["referenceId"])
        self.assertIn("доступ к ресурсу запрещен", notice["message"])

    def test_returns_exactly_three_keys_by_default(self):
        notice = sber_http.parse_notice(json.dumps(NOTICE, ensure_ascii=False).encode("utf-8"))
        self.assertEqual({"cause", "message", "referenceId"}, set(notice.keys()))

    def test_details_flag_adds_internal_code_and_checks(self):
        notice = sber_http.parse_notice(
            json.dumps(NOTICE, ensure_ascii=False).encode("utf-8"), details=True)
        self.assertEqual("234.1-1003", notice["internalErrorCode"])
        self.assertEqual("ERROR", notice["checks"][0]["level"])

    def test_masks_token_inside_message(self):
        body = json.dumps(
            {"cause": "UNAUTHORIZED",
             "referenceId": "d1bdba36-d0b5-96c9-88ef-44083cf88ef2",
             "message": "accessToken not found by value =%s" % TOKEN},
            ensure_ascii=False).encode("utf-8")
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            notice = sber_http.parse_notice(body)
        self.assertNotIn(TOKEN, notice["message"])
        self.assertNotIn(TOKEN, json.dumps(notice, ensure_ascii=False))

    def test_non_json_body_does_not_crash(self):
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            notice = sber_http.parse_notice(("<html>500 Gateway %s</html>" % TOKEN).encode("utf-8"))
        self.assertEqual("", notice["cause"])
        self.assertNotIn(TOKEN, notice["message"])
        self.assertIn("Gateway", notice["message"])

    def test_empty_body(self):
        notice = sber_http.parse_notice(b"")
        self.assertEqual({"cause", "message", "referenceId"}, set(notice.keys()))
        self.assertEqual("", notice["cause"])


class RequestTests(unittest.TestCase):

    def test_post_5xx_is_not_repeated(self):
        opener = FakeOpener([("500", {"Content-Type": ["application/json"]}, b'{"cause":"UNKNOWN_EXCEPTION"}')])
        status, headers, body = sber_http.request(
            "POST", "/fintech/api/v1/payments/qr-confirm",
            json_body={"externalDocIds": ["a"]}, opener=opener, config=make_config())
        self.assertEqual(500, status)
        self.assertEqual(1, len(opener.calls))
        self.assertIn(b"UNKNOWN_EXCEPTION", body)
        self.assertIsInstance(headers, dict)

    def test_post_5xx_is_not_repeated_even_with_retries(self):
        opener = FakeOpener([("503", {}, b"down"), ("200", {}, b"ok")])
        status, _, body = sber_http.request(
            "POST", "/fintech/api/v1/payments", json_body={"x": 1},
            opener=opener, config=make_config(), retries=3)
        self.assertEqual(503, status)
        self.assertEqual(b"down", body)
        self.assertEqual(1, len(opener.calls))

    def test_get_5xx_is_returned_not_retried(self):
        opener = FakeOpener([("502", {}, b"bad gateway"), ("200", {}, b"ok")])
        status, _, body = sber_http.request("GET", "/v1/statement/print",
                                            opener=opener, config=make_config())
        self.assertEqual(502, status)
        self.assertEqual(1, len(opener.calls))

    def test_network_error_on_get_is_retried(self):
        opener = FakeOpener([OSError("connection reset"), ("200", {}, b"123272764387382628734")])
        with mock.patch.object(sber_http, "_retry_sleep", lambda attempt: None):
            status, _, body = sber_http.request(
                "GET", "/fintech/api/v1/files/tasks-for-download/1",
                opener=opener, config=make_config(), retries=1)
        self.assertEqual(200, status)
        self.assertEqual(b"123272764387382628734", body)
        self.assertEqual(2, len(opener.calls))

    def test_network_error_on_post_is_not_retried(self):
        opener = FakeOpener([OSError("connection reset")])
        with self.assertRaises(sber_http.TransportError):
            sber_http.request("POST", "/fintech/api/v1/payments", json_body={"a": 1},
                              opener=opener, config=make_config(), retries=5)
        self.assertEqual(1, len(opener.calls))

    def test_retries_zero_means_single_attempt(self):
        opener = FakeOpener([OSError("reset"), OSError("reset")])
        with self.assertRaises(sber_http.TransportError):
            sber_http.request("GET", "/v1/statement", opener=opener, config=make_config(), retries=0)
        self.assertEqual(1, len(opener.calls))

    def test_transport_error_message_is_masked(self):
        opener = FakeOpener([OSError("не удалось подключиться к %s" % TOKEN)])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            with self.assertRaises(sber_http.TransportError) as ctx:
                sber_http.request("GET", "/v1/statement", opener=opener,
                                  config=make_config(), retries=0)
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

    def test_url_query_and_base_override(self):
        opener = FakeOpener([("200", {}, b"{}")])
        sber_http.request("GET", "/fintech/api/v1/statement/print",
                          query={"accountNumber": "40702810338000001464",
                                 "statementDate": "2026-12-16",
                                 "format[]": ["PDF", "DOCX"],
                                 "needSign": False,
                                 "skip": None},
                          base=make_config().api_base_files,
                          opener=opener, config=make_config())
        url = opener.calls[0]["url"]
        self.assertTrue(url.startswith("https://apifiles-test.sberbank.ru:9444/fintech/api/v1/statement/print?"), url)
        self.assertIn("accountNumber=40702810338000001464", url)
        self.assertIn("statementDate=2026-12-16", url)
        self.assertIn("needSign=false", url)
        self.assertNotIn("skip", url)
        self.assertIn("format%5B%5D=PDF", url)
        self.assertIn("format%5B%5D=DOCX", url)

    def test_absolute_url_passed_through(self):
        opener = FakeOpener([("200", {}, b"binary")])
        status, _, body = sber_http.request("GET", "https://bf2.testsbi.sberbank.ru:9443/sbns-app/download/x",
                                            opener=opener, config=make_config())
        self.assertEqual("https://bf2.testsbi.sberbank.ru:9443/sbns-app/download/x", opener.calls[0]["url"])
        self.assertEqual(b"binary", body)

    def test_default_headers_and_json_body(self):
        opener = FakeOpener([("200", {}, b"{}")])
        sber_http.request("POST", "/v1/files/download", json_body={"fileIds": ["6f5186a3"]},
                          opener=opener, config=make_config(), timeout=17)
        call = opener.calls[0]
        self.assertEqual("POST", call["method"])
        self.assertEqual("Bearer " + TOKEN, call["headers"]["Authorization"])
        self.assertEqual("application/json", call["headers"]["Content-Type"])
        self.assertEqual(17, call["timeout"])
        self.assertEqual({"fileIds": ["6f5186a3"]}, json.loads(call["body"].decode("utf-8")))

    def test_json_body_keeps_cyrillic_verbatim(self):
        opener = FakeOpener([("200", {}, b"{}")])
        sber_http.request("POST", "/x", json_body={"note": "Платёж назначением 100,00"},
                          opener=opener, config=make_config())
        self.assertIn("Платёж", opener.calls[0]["body"].decode("utf-8"))

    def test_caller_headers_override_defaults_and_are_masked_out_of_token(self):
        opener = FakeOpener([("200", {}, b"{}")])
        sber_http.request("GET", "/v1/payment-invoice/x",
                          headers={"Authorization": "Bearer без Bearer", "X-Rq-Uid": "95fc1390"},
                          opener=opener, config=make_config())
        self.assertEqual("Bearer без Bearer", opener.calls[0]["headers"]["Authorization"])
        self.assertEqual("95fc1390", opener.calls[0]["headers"]["X-Rq-Uid"])

    def test_get_without_body_has_no_content_type(self):
        opener = FakeOpener([("200", {}, b"[]")])
        sber_http.request("GET", "/v1/client-info", opener=opener, config=make_config())
        self.assertNotIn("Content-Type", opener.calls[0]["headers"])
        self.assertIsNone(opener.calls[0]["body"])

    def test_error_body_is_readable_through_parse_notice(self):
        opener = FakeOpener([("403", {"Content-Type": ["application/json"]},
                              json.dumps(NOTICE, ensure_ascii=False).encode("utf-8"))])
        status, _, body = sber_http.request("GET", "/v1/payments/x/state",
                                            opener=opener, config=make_config())
        self.assertEqual(403, status)
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            notice = sber_http.parse_notice(body)
        self.assertEqual("ACTION_ACCESS_EXCEPTION", notice["cause"])

    def test_401_body_is_masked_before_return(self):
        """Доменный скилл печатает тело 4xx как есть — токен наружу не уходит."""
        body = json.dumps({"cause": "UNAUTHORIZED",
                           "message": "accessToken not found by value =%s" % TOKEN},
                          ensure_ascii=False).encode("utf-8")
        opener = FakeOpener([("401", {"Content-Type": ["application/json"]}, body)])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            status, _, out = sber_http.request("GET", "/fintech/api/v1/payments/1/state",
                                               opener=opener, config=make_config())
        self.assertEqual(401, status)
        self.assertIsInstance(out, bytes)               # контракт bytes сохранён
        text = out.decode("utf-8")
        self.assertNotIn(TOKEN, text)
        self.assertIn("***", text)
        self.assertIn("UNAUTHORIZED", text)             # разбор ошибки не потерян
        self.assertEqual("UNAUTHORIZED", sber_http.parse_notice(out)["cause"])

    def test_error_body_masks_token_of_stale_config(self):
        """Эхо старого токена (env уже подменён) тоже вырезается на границе."""
        stale = "c3d4e5f6-1234-5678-9abc-def012345678-4"
        cfg = make_config(token=stale)
        opener = FakeOpener([("401", {}, ("bad token " + stale).encode("utf-8"))])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            status, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=cfg)
        self.assertEqual(401, status)
        self.assertNotIn(stale, out.decode("utf-8"))
        self.assertIn("***", out.decode("utf-8"))

    def test_error_body_keeps_invalid_utf8_as_bytes(self):
        opener = FakeOpener([("502", {}, b"\x1f\x8b\x08\x00\x00 gateway")])
        status, _, out = sber_http.request("GET", "/v1/statement/download/1",
                                           opener=opener, config=make_config())
        self.assertEqual(502, status)
        self.assertIsInstance(out, bytes)
        self.assertIn(b"gateway", out)

    def test_error_body_str_input_stays_str(self):
        opener = FakeOpener([("400", {}, "некорректный запрос")])
        status, _, out = sber_http.request("POST", "/v1/payments", json_body={"a": 1},
                                           opener=opener, config=make_config())
        self.assertEqual(400, status)
        self.assertIsInstance(out, str)
        self.assertEqual("некорректный запрос", out)

    def test_success_body_is_not_rewritten(self):
        payload = b'{"state":"DONE","fileId":"6f5186a3-11aa-44bb-99cc-00ff11ee22dd"}'
        opener = FakeOpener([("200", {"Content-Type": ["application/json"]}, payload)])
        status, _, out = sber_http.request("GET", "/fintech/api/v1/files/tasks-for-download/1",
                                           opener=opener, config=make_config())
        self.assertEqual(200, status)
        self.assertEqual(payload, out)                  # данные пользователя целиком


REF_ID = "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"
TASK_ID = "0f9e8d7c-6b5a-4321-9876-543210fedcba"
STRANGER = "7777cccc-1111-2222-3333-444455556666-9"


def compact_notice_bytes(token):
    """Тело 401 ОДНОЙ строкой: метка токена и referenceId живут на одном «линии» месте."""
    return ('{"cause":"UNAUTHORIZED","message":"accessToken not found by value =' + token
            + '","referenceId":"' + REF_ID + '","taskId":"' + TASK_ID + '"}').encode("utf-8")


class BoundaryMaskingTests(unittest.TestCase):
    """Маска на границе транспорта детерминированна: секреты уходят, идентификаторы — нет.

    `referenceId` — артефакт обращения в поддержку (references/oshibki.md), `taskId` —
    ручка поллинга задачи. Граница не имеет права их изувечить, иначе скилл печатает
    ошибку, по которой ничего не разбирается.
    """

    def test_compact_error_body_keeps_reference_id_and_task_id(self):
        opener = FakeOpener([("401", {"Content-Type": ["application/json"]},
                              compact_notice_bytes(TOKEN))])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            status, _, out = sber_http.request("GET", "/fintech/api/v1/payments/1/state",
                                               opener=opener, config=make_config())
        self.assertEqual(401, status)
        self.assertIsInstance(out, bytes)
        text = out.decode("utf-8")
        self.assertNotIn(TOKEN, text)
        self.assertIn("***", text)
        self.assertIn(REF_ID, text)
        self.assertIn(TASK_ID, text)
        self.assertEqual("UNAUTHORIZED", json.loads(text)["cause"])

    def test_printed_body_and_parsed_notice_agree_on_reference_id(self):
        """Одно и то же тело, напечатанное и разобранное, даёт ОДИН referenceId."""
        opener = FakeOpener([("401", {}, compact_notice_bytes(TOKEN))])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/payments/x/state",
                                          opener=opener, config=make_config())
            notice = sber_http.parse_notice(out)
        self.assertEqual(REF_ID, notice["referenceId"])
        self.assertIn(REF_ID, out.decode("utf-8"))
        self.assertIn("***", notice["message"])
        self.assertNotIn(TOKEN, json.dumps(notice, ensure_ascii=False))
        self.assertEqual(json.loads(out.decode("utf-8"))["message"], notice["message"])

    def test_boundary_mask_does_not_depend_on_json_whitespace(self):
        """Компактный и pretty JSON одного и того же Notice маскируются одинаково."""
        obj = {"cause": "UNAUTHORIZED",
               "message": "accessToken not found by value =%s" % TOKEN,
               "referenceId": REF_ID, "taskId": TASK_ID}
        texts = []
        for dump in (lambda o: json.dumps(o, ensure_ascii=False),
                     lambda o: json.dumps(o, ensure_ascii=False, indent=2)):
            opener = FakeOpener([("401", {}, dump(obj).encode("utf-8"))])
            with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
                _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
            texts.append(out.decode("utf-8"))
        for text in texts:
            self.assertNotIn(TOKEN, text)
            self.assertIn(REF_ID, text)
            self.assertIn(TASK_ID, text)
        self.assertEqual(json.loads(texts[0]), json.loads(texts[1]))

    def test_unknown_token_echo_after_label_is_masked_without_registry(self):
        """Токен, которого нет ни в env, ни в реестре, всё равно под маской — он после метки."""
        opener = FakeOpener([("401", {}, compact_notice_bytes(STRANGER))])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
        text = out.decode("utf-8")
        self.assertNotIn(STRANGER, text)
        self.assertIn(REF_ID, text)
        self.assertIn(TASK_ID, text)

    def test_bearer_value_in_html_error_body_is_masked(self):
        body = ("<html>401 Authorization is invalid: Bearer %s</html>" % STRANGER).encode("utf-8")
        opener = FakeOpener([("401", {"Content-Type": ["text/html"]}, body)])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
        text = out.decode("utf-8")
        self.assertNotIn(STRANGER, text)
        self.assertIn("Bearer ***", text)

    def test_no_leak_no_collateral_when_only_the_label_is_present(self):
        """Метка есть, секрета нет → тело возвращается байт в байт (никакой порчи)."""
        body = ('{"cause":"UNAUTHORIZED","message":"no Authorization header supplied",'
                '"referenceId":"%s","internalErrorCode":"235.1-1000"}' % REF_ID).encode("utf-8")
        opener = FakeOpener([("401", {"Content-Type": ["application/json"]}, body)])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
        self.assertEqual(body, out)

    def test_response_headers_are_masked(self):
        headers = {
            "WWW-Authenticate": "Bearer " + TOKEN,
            "X-Echo-Token": "accessToken=" + TOKEN,
            "X-Correlation-Id": REF_ID,
            "Content-Type": ["application/json"],
        }
        opener = FakeOpener([("401", headers, b'{"cause":"UNAUTHORIZED"}')])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, response_headers, _ = sber_http.request("GET", "/v1/x",
                                                       opener=opener, config=make_config())
        blob = json.dumps(response_headers, ensure_ascii=False)
        self.assertNotIn(TOKEN, blob)
        self.assertEqual("Bearer ***", response_headers["WWW-Authenticate"])
        self.assertEqual("accessToken=***", response_headers["X-Echo-Token"])
        self.assertEqual(REF_ID, response_headers["X-Correlation-Id"])
        self.assertEqual(["application/json"], response_headers["Content-Type"])

    def test_success_response_headers_are_masked_but_body_is_not(self):
        opener = FakeOpener([("200", {"X-Token-Echo": "token " + TOKEN},
                              ('{"state":"DONE","taskId":"%s"}' % TASK_ID).encode("utf-8"))])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            status, response_headers, body = sber_http.request(
                "GET", "/v1/files/tasks-for-download/1", opener=opener, config=make_config())
        self.assertEqual(200, status)
        self.assertNotIn(TOKEN, json.dumps(response_headers))
        self.assertIn(TASK_ID, body.decode("utf-8"))    # тело успешного ответа не трогаем

    def test_binary_error_body_is_returned_byte_for_byte(self):
        raw = b"\x1f\x8b\x08\x00\x00\x00gateway\xff\xfe\x80\x00gzip"
        opener = FakeOpener([("502", {}, raw)])
        status, _, out = sber_http.request("GET", "/v1/statement/download/1",
                                           opener=opener, config=make_config())
        self.assertEqual(502, status)
        self.assertIsInstance(out, bytes)
        self.assertEqual(raw, out)                      # без секретов байты не портятся

    def test_binary_error_body_masks_ascii_secret_without_corrupting_bytes(self):
        raw = b"\xff\xfe" + TOKEN.encode("ascii") + b"\x00\x81gzipblob"
        opener = FakeOpener([("502", {}, raw)])
        with mock.patch.dict(os.environ, {"SBERAPI_ACCESS_TOKEN": TOKEN}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
        self.assertNotIn(TOKEN.encode("ascii"), out)
        self.assertIn(b"***", out)
        self.assertTrue(out.startswith(b"\xff\xfe"), out)
        self.assertTrue(out.endswith(b"\x00\x81gzipblob"), out)

    def test_binary_error_body_masks_non_ascii_secret(self):
        password = "пароль-контейнера-4417"
        raw = b"\x00\x82" + password.encode("utf-8") + b"\x83\xff"
        opener = FakeOpener([("500", {}, raw)])
        with mock.patch.dict(os.environ, {"SBERAPI_PFX_PASSWORD": password}, clear=True):
            _, _, out = sber_http.request("GET", "/v1/x", opener=opener, config=make_config())
        self.assertNotIn(password.encode("utf-8"), out)
        self.assertIn(b"***", out)
        self.assertTrue(out.startswith(b"\x00\x82"), out)
        self.assertTrue(out.endswith(b"\x83\xff"), out)


class MaterializePemTests(unittest.TestCase):

    def test_without_openssl_points_to_pem_path(self):
        with mock.patch.object(sber_http.shutil, "which", return_value=None):
            with self.assertRaises(sber_http.ConfigError) as ctx:
                sber_http.materialize_pem("client.p12", "secret")
        self.assertIn("SBERAPI_PEM_PATH", str(ctx.exception))

    def test_openssl_failure_removes_temp_file(self):
        with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
            with mock.patch.object(sber_http.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess(["openssl"], 1, b"", b"MAC verify bad")
                with self.assertRaises(sber_http.ConfigError) as ctx:
                    sber_http.materialize_pem("client.p12", "secret")
        created = run.call_args[0][0][-1]
        self.assertFalse(os.path.exists(created))
        self.assertIn("MAC verify bad", str(ctx.exception))

    def test_unhandled_exception_inside_leaves_no_plain_key(self):
        """BaseException внутри (Ctrl+C, ошибка в коде) — временного PEM с ключом не остаётся."""
        created = []

        def fake_run(cmd, *a, **kw):
            out = cmd[cmd.index("-out") + 1]
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
            created.append(out)
            raise KeyboardInterrupt("прервано после раскрытия ключа")

        with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
            with mock.patch.object(sber_http.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(KeyboardInterrupt):
                    sber_http.materialize_pem("client.p12", "secret")
        self.assertEqual(1, len(created))
        self.assertFalse(os.path.exists(created[0]))

    def test_non_oserror_inside_leaves_no_plain_key(self):
        """Не-OSError от openssl (импортозависимый баг, MemoryError) — тот же путь."""
        created = []

        def fake_run(cmd, *a, **kw):
            out = cmd[cmd.index("-out") + 1]
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
            created.append(out)
            raise MemoryError("не хватило памяти")

        with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
            with mock.patch.object(sber_http.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(MemoryError):
                    sber_http.materialize_pem("client.p12", "secret")
        self.assertEqual(1, len(created))
        self.assertFalse(os.path.exists(created[0]))

    def test_open_client_pem_propagates_and_cleans_up(self):
        """Через open_client_pem (как это делает request) временный файл тоже не остаётся."""
        created = []

        def fake_run(cmd, *a, **kw):
            out = cmd[cmd.index("-out") + 1]
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
            created.append(out)
            raise KeyboardInterrupt("прервано")

        with _Files() as f:
            cfg = make_config(pfx_path=f.pfx, pfx_password="secret", pem_path=None)
            with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
                with mock.patch.object(sber_http.subprocess, "run", side_effect=fake_run):
                    with self.assertRaises(KeyboardInterrupt):
                        sber_http.open_client_pem(cfg)
        self.assertEqual(1, len(created))
        self.assertFalse(os.path.exists(created[0]))

    def test_temp_pem_is_private_and_removed_after_context(self):
        writes = []

        def fake_run(cmd, *a, **kw):
            out = cmd[cmd.index("-out") + 1]
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
            writes.append(out)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        chmods = []
        real_chmod = os.chmod

        def spy_chmod(path, mode):
            chmods.append((path, mode, len(writes)))
            return real_chmod(path, mode)

        with _Files() as f:
            cfg = make_config(pfx_path=f.pfx, pfx_password="secret", pem_path=None)
            with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
                with mock.patch.object(sber_http.subprocess, "run", side_effect=fake_run):
                    with mock.patch.object(sber_http.os, "chmod", side_effect=spy_chmod):
                        pem, temp = sber_http.open_client_pem(cfg)
                        self.assertTrue(temp)
                        self.assertTrue(os.path.isfile(pem))
                        last = chmods[-1]
                        self.assertEqual(pem, last[0])
                        self.assertEqual(0o600, last[1])
                        self.assertEqual(1, last[2],
                                         "600 применяется ПОСЛЕ записи openssl, иначе биты теряются")
                        if os.name == "posix":
                            mode = stat.S_IMODE(os.stat(pem).st_mode)
                            self.assertEqual(0, mode & 0o077)
                        sber_http.close_client_pem(pem, temp)
                        self.assertFalse(os.path.exists(pem))

    def test_password_is_not_passed_on_command_line(self):
        seen = {}

        def fake_run(cmd, *a, **kw):
            seen["cmd"] = cmd
            seen["env"] = kw.get("env") or {}
            out = cmd[cmd.index("-out") + 1]
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(PEM_TEXT)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with mock.patch.object(sber_http.shutil, "which", return_value="C:/openssl"):
            with mock.patch.object(sber_http.subprocess, "run", side_effect=fake_run):
                pem = sber_http.materialize_pem("client.p12", "secret-pass")
        try:
            self.assertNotIn("secret-pass", " ".join(seen["cmd"]))
            self.assertEqual("secret-pass", seen["env"]["SBERAPI_PEM_PASSPHRASE"])
        finally:
            sber_http.close_client_pem(pem, True)

    def test_ready_pem_is_not_recreated(self):
        with _Files() as f:
            cfg = make_config(pem_path=f.cert, pfx_path=None)
            pem, temp = sber_http.open_client_pem(cfg)
            self.assertEqual(f.cert, pem)
            self.assertFalse(temp)
            sber_http.close_client_pem(pem, temp)
            self.assertTrue(os.path.isfile(f.cert))


class ApiSurfaceTests(unittest.TestCase):
    """Интерфейс копируется дословно в скиллы 3–9 — он не должен «плыть»."""

    def test_public_names(self):
        for name in ("Config", "ConfigError", "TransportError", "get_env_config",
                     "request", "mask", "register_secret", "parse_notice",
                     "materialize_pem"):
            self.assertTrue(hasattr(sber_http, name), name)

    def test_request_signature(self):
        import inspect
        spec = inspect.getfullargspec(sber_http.request)
        self.assertEqual(["method", "path"], spec.args)
        for kw in ("query", "json_body", "headers", "base", "timeout", "retries", "opener", "config"):
            self.assertIn(kw, spec.kwonlyargs, kw)
        self.assertEqual(30, spec.kwonlydefaults["timeout"])
        self.assertEqual(1, spec.kwonlydefaults["retries"])
        self.assertIsNone(spec.kwonlydefaults["opener"])
        self.assertIsNone(spec.kwonlydefaults["base"])

    def test_config_fields(self):
        cfg = make_config()
        for field in ("base_url", "token", "ca_bundle", "pem_path", "pfx_path",
                      "pfx_password", "env", "api_base_files"):
            self.assertTrue(hasattr(cfg, field), field)

    def test_hosts_by_contour(self):
        self.assertEqual("https://fintech-test.sberbank.ru:9443", sber_http.API_HOSTS["sandbox"])
        self.assertEqual("https://fintech.sberbank.ru:9443", sber_http.API_HOSTS["prod"])
        self.assertEqual("https://apifiles-test.sberbank.ru:9444", sber_http.APIFILES_HOSTS["sandbox"])
        self.assertEqual("https://apifiles.sberbank.ru:9443", sber_http.APIFILES_HOSTS["prod"])

    def test_module_is_stdlib_only(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "sber_http.py")
        with open(path, encoding="utf-8") as handle:
            src = handle.read()
        for forbidden in ("import requests", "urllib3", "import cryptography", "pyOpenSSL"):
            self.assertNotIn(forbidden, src)
        self.assertNotIn("pass:", src)  # пароль контейнера — только через окружение процесса


if __name__ == "__main__":
    unittest.main()
