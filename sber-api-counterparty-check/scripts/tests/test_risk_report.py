# -*- coding: utf-8 -*-
"""Тесты цепочки проверки контрагента `risk_report` (traffic-lights → report/link → файл).

Сеть не нужна: транспорт подставляется инъекцией `transport=` с договором
`transport(method, path, *, query=None, base=None, json_body=None) ->
(status, headers, body)` (тот же договор, что у `sber_http.request`; мок получает
json_body тем объектом, который скилл послал в тело). Ошибок из сети моки не
бросают — `retries` в цепочке нет, а 4xx/5xx возвращаются как есть.

Формы ответов взяты из официальных `.md`-карточек методов:
`traffic-lights-post`, `post-report-link`, `get-report-file`
(https://developers.sber.ru/docs/ru/sber-api/specifications/).

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-counterparty-check/scripts/tests -v
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import risk_report as risk_module  # noqa: E402  (мок транспорта для CLI)
import sber_http  # noqa: E402  (импорт после настройки sys.path; проверка маски)
from risk_report import (  # noqa: E402
    ChainError,
    DOWNLOAD_PATH,
    REPORT_LINK_PATH,
    TRAFFIC_LIGHTS_PATH,
    extract_download_ids,
    risk_report,
)

TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
# Валидный hex UUID: на строке со словом accessToken эвристика `mask` вырезает ровно
# такие значения, поэтому referenceId обязан пережить склейку текста ошибки.
REFERENCE_ID = "95fc1390-bb33-4f34-b16e-9274c46443e7"
INN = "7707083893"
KPP = "770801001"
RANDOM = "43dd9022-9f3a-4cc3-af38-469ccd36398b"
FILE_ID = "9876dcba-1234-5678-9abc-def012345678"
DOWNLOAD_PATH_FULL = DOWNLOAD_PATH.format(random=RANDOM, fileId=FILE_ID)
PDF_BYTES = b"%PDF-1.7\n\x04fake report bytes\n%%EOF\n"


def traffic_lights_body(**overrides):
    """Ответ 200 traffic-lights: организации лежат в message.organizations (контракт)."""
    body = {
        "message": {
            "description": "Продукт «Безопасный бизнес»",
            "organizations": [
                {
                    "inn": INN,
                    "kpp": KPP,
                    "indicators": [
                        {
                            "indicatorSystemName": "BANKRUPTCY_SIGNS",
                            "indicatorName": "Признаки банкротства",
                            "levelSystemName": "RED",
                            "levelDescription": "Красный",
                            "hintText": "В отношении организации введена процедура "
                                        "наблюдения (ЕФРСБ, сообщение №1234567)",
                        },
                        {
                            "indicatorSystemName": "MASS_ADDRESS",
                            "indicatorName": "Массовый адрес",
                            "levelSystemName": "GREEN",
                            "levelDescription": "Зелёный",
                            "hintText": "Адрес регистрации не входит в перечень массовых",
                        },
                    ],
                }
            ],
        }
    }
    body.update(overrides)
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def report_link_body(link="https://fintech-test.sberbank.ru:9443" + DOWNLOAD_PATH_FULL):
    return json.dumps({"externalLink": link}, ensure_ascii=False).encode("utf-8")


def notice_body(cause, message, reference_id=REFERENCE_ID):
    return json.dumps({"cause": cause, "message": message, "referenceId": reference_id},
                      ensure_ascii=False).encode("utf-8")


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
        self.dir = tempfile.mkdtemp(prefix="sber-counterparty-test-")

    def run_report(self, transport, inn=INN, kpp=KPP, **kwargs):
        kwargs.setdefault("out_dir", self.dir)
        kwargs["transport"] = transport
        return risk_report(inn, kpp, **kwargs)

    def good_chain(self, download=(200, {"Content-Type": "application/octet-stream"}, PDF_BYTES)):
        return Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: download),
        ])


# --------------------------------------------------------------------------- #
# Шаг 1: извлечение {random}/{fileId} из externalLink (чистая функция, без транспорта)
# --------------------------------------------------------------------------- #

class TestExtractIds(unittest.TestCase):
    def test_canonical_path(self):
        link = "https://fintech.sberbank.ru:9443" + DOWNLOAD_PATH_FULL
        self.assertEqual(extract_download_ids(link), (RANDOM, FILE_ID))

    def test_query_string_is_ignored(self):
        link = ("https://fintech-test.sberbank.ru:9443" + DOWNLOAD_PATH_FULL +
                "?response-content-disposition=attachment&token=abc123")
        self.assertEqual(extract_download_ids(link), (RANDOM, FILE_ID))

    def test_fragment_and_trailing_slash(self):
        link = "https://host.example" + DOWNLOAD_PATH_FULL + "/#anchor"
        self.assertEqual(extract_download_ids(link), (RANDOM, FILE_ID))

    def test_relative_link_without_scheme(self):
        self.assertEqual(extract_download_ids(DOWNLOAD_PATH_FULL), (RANDOM, FILE_ID))

    def test_percent_encoded_ids_are_decoded(self):
        link = ("https://host/fintech/api/v1/sberbusinessapi/sberrating/files/"
                "download-file/43dd9022%2D9f3a/9876dcba%2Epdf")
        self.assertEqual(extract_download_ids(link), ("43dd9022-9f3a", "9876dcba.pdf"))

    def test_fallback_to_last_two_segments_without_marker(self):
        # ссылка может вести на own host без сегмента download-file — берём два последних
        self.assertEqual(extract_download_ids("https://sbierating.sber.ru/dl/AAA111/BBB222"),
                         ("AAA111", "BBB222"))

    def test_broken_links_return_none(self):
        for link in (None, "", "   ", "https://host/only-one-segment",
                     "https://host/", "/download-file/onlyrandom", "https://host",
                     "https://host/a/../b", "https://host/dl/AA%2FBB/CC",
                     "https://host/dl/../secret", 42, {}, []):
            self.assertIsNone(extract_download_ids(link), "link=%r" % (link,))

    def test_traversal_never_escapes_the_path(self):
        # `%2F` и `..` внутри сегмента — не идентификатор: ссылка считается битой
        link = "https://host/files/download-file/..%2F..%2Fetc/passwd/BBB"
        self.assertIsNone(extract_download_ids(link))

    def test_overlong_id_rejected(self):
        link = "https://host/files/download-file/%s/BBB" % ("a" * 300)
        self.assertIsNone(extract_download_ids(link))


# --------------------------------------------------------------------------- #
# Шаг 2: сама цепочка
# --------------------------------------------------------------------------- #

class TestHappyPath(_Base):
    def test_three_calls_in_contract_order(self):
        transport = self.good_chain()
        result = self.run_report(transport)
        self.assertEqual([c[1] for c in transport.calls],
                         [TRAFFIC_LIGHTS_PATH, REPORT_LINK_PATH, DOWNLOAD_PATH_FULL])
        self.assertEqual(len(transport.calls), 3)  # ровно 3 вызова, не больше

    def test_traffic_lights_are_returned_verbatim(self):
        transport = self.good_chain()
        result = self.run_report(transport)
        parsed = json.loads(traffic_lights_body().decode("utf-8"))
        self.assertEqual(result["traffic_lights"], parsed)

    def test_indicators_survive_parsing_as_is(self):
        transport = self.good_chain()
        result = self.run_report(transport)
        indicators = result["traffic_lights"]["message"]["organizations"][0]["indicators"]
        self.assertEqual(len(indicators), 2)  # >0 индикаторов, ни один не потерян
        self.assertEqual(indicators[0]["indicatorSystemName"], "BANKRUPTCY_SIGNS")
        self.assertEqual(indicators[0]["levelSystemName"], "RED")
        self.assertEqual(indicators[0]["levelDescription"], "Красный")
        self.assertIn("ЕФРСБ", indicators[0]["hintText"])  # hintText дословно

    def test_pdf_is_saved_and_path_returned(self):
        transport = self.good_chain()
        result = self.run_report(transport)
        self.assertIsNotNone(result["pdf_path"])
        self.assertTrue(os.path.isfile(str(result["pdf_path"])), str(result["pdf_path"]))
        with open(str(result["pdf_path"]), "rb") as handle:
            self.assertEqual(handle.read(), PDF_BYTES)
        self.assertEqual(os.path.basename(str(result["pdf_path"])).lower().endswith(".pdf"), True)
        self.assertEqual(result["warnings"], [])

    def test_request_bodies(self):
        transport = self.good_chain()
        self.run_report(transport)
        self.assertEqual(transport.calls[0][4], {"organizations": [{"inn": INN, "kpp": KPP}]})
        self.assertEqual(transport.calls[1][4], {"inn": INN, "kpp": KPP})

    def test_kpp_is_optional(self):
        transport = self.good_chain()
        self.run_report(transport, kpp=None)
        self.assertEqual(transport.calls[0][4], {"organizations": [{"inn": INN}]})
        self.assertEqual(transport.calls[1][4], {"inn": INN})


class TestDegradationWithoutPdf(_Base):
    def test_broken_link_keeps_traffic_lights_and_does_not_raise(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body(
                "https://host.example/files/download-file/only-random"))),
        ])
        result = self.run_report(transport)
        self.assertIsNone(result["pdf_path"])
        self.assertTrue(result["traffic_lights"]["message"]["organizations"])
        self.assertTrue(any("externalLink" in w for w in result["warnings"]),
                        result["warnings"])
        # третьего вызова не было: идентификаторов нет
        self.assertEqual(len(transport.calls), 2)

    def test_204_is_no_title_data_not_bank_error(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (204, {}, b"")),
        ])
        result = self.run_report(transport)
        self.assertIsNone(result["pdf_path"])
        joined = " ".join(result["warnings"])
        self.assertIn("титульн", joined)  # «не удалось получить титульные данные»
        self.assertNotIn("ошибка банка", joined.lower())
        self.assertEqual(len(transport.calls), 3)

    def test_200_with_empty_body_is_warning_not_file(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (200, {}, b"")),
        ])
        result = self.run_report(transport)
        self.assertIsNone(result["pdf_path"])
        self.assertTrue(result["warnings"])

    def test_empty_traffic_lights_answer_is_not_a_crash(self):
        body = json.dumps({"message": {"description": "данных нет",
                                       "organizations": []}}, ensure_ascii=False).encode("utf-8")
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, body)),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (200, {}, PDF_BYTES)),
        ])
        result = self.run_report(transport)
        self.assertEqual(result["traffic_lights"]["message"]["organizations"], [])
        self.assertIsNotNone(result["pdf_path"])


class TestErrors(_Base):
    def test_403_on_traffic_lights_names_cause_and_scope(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (403, {}, notice_body(
                "ACTION_ACCESS_EXCEPTION", "доступ к операции запрещён"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_report(transport)
        message = str(caught.exception)
        self.assertIn("ACTION_ACCESS_EXCEPTION", message)
        self.assertIn("SBERRATING_TRAFFIC_LIGHT", message)
        # данных нет — цепочка остановлена до остальных вызовов
        self.assertEqual(len(transport.calls), 1)

    def test_403_on_report_link_degrades_and_names_scope(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (403, {}, notice_body(
                "ACTION_ACCESS_EXCEPTION", "доступ к операции запрещён"))),
        ])
        result = self.run_report(transport)
        self.assertIsNone(result["pdf_path"])
        self.assertTrue(result["traffic_lights"])
        joined = " ".join(result["warnings"])
        self.assertIn("ACTION_ACCESS_EXCEPTION", joined)
        self.assertIn("SBERRATING_REPORT_LINK", joined)
        self.assertEqual(len(transport.calls), 2)  # скачивания не было

    def test_403_on_download_names_scope(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (403, {}, notice_body(
                "ACCESS_EXCEPTION", "нет доступа к файлу"))),
        ])
        result = self.run_report(transport)
        self.assertIsNone(result["pdf_path"])
        joined = " ".join(result["warnings"])
        self.assertIn("SBERRATING_REPORT_FILE", joined)
        self.assertIn("ACCESS_EXCEPTION", joined)

    def test_warning_field_of_error_body_is_shown_verbatim(self):
        # ошибки External*-контрактов описаны моделью ExternalBaseResponse = {warning}
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (400, {},
                                              json.dumps({"warning": "Некорректный ИНН"},
                                                         ensure_ascii=False).encode("utf-8"))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_report(transport)
        self.assertIn("Некорректный ИНН", str(caught.exception))

    def test_non_json_success_body_raises_chain_error(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, b"<html>gateway</html>")),
        ])
        with self.assertRaises(ChainError):
            self.run_report(transport)
        self.assertEqual(len(transport.calls), 1)

    def test_4xx_is_never_retried(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (429, {}, notice_body("TOO_MANY_REQUESTS",
                                                                   "превышен лимит"))),
        ])
        with self.assertRaises(ChainError):
            self.run_report(transport)
        self.assertEqual(len(transport.calls), 1)


class TestValidation(_Base):
    def test_empty_inn_fails_before_network(self):
        transport = Transport([])
        for inn in (None, "", "   ", "\t"):
            with self.assertRaises(ValueError):
                self.run_report(transport, inn=inn)
        self.assertEqual(transport.calls, [])

    def test_odd_inn_is_soft_warning_and_chain_proceeds(self):
        # ни один из трёх контрактов не объявляет pattern для inn: формат — предупреждение,
        # а не отказ до сети
        transport = self.good_chain()
        result = self.run_report(transport, inn="77070838")
        joined = " ".join(result["warnings"])
        self.assertIn("10", joined)
        self.assertIn("12", joined)
        self.assertEqual(len(transport.calls), 3)  # банк всё-таки спросили

    def test_inn_is_trimmed(self):
        transport = self.good_chain()
        self.run_report(transport, inn="  %s  " % INN)
        self.assertEqual(transport.calls[1][4], {"inn": INN, "kpp": KPP})

    def test_transport_after_out_dir_positionally_is_typeerror(self):
        # контракт брифа: после out_dir — только именованные параметры
        with self.assertRaises(TypeError):
            risk_report(INN, KPP, "out", Transport([]))


# --------------------------------------------------------------------------- #
# Шаг 3: секреты
# --------------------------------------------------------------------------- #

class TestSecrets(_Base):
    def test_401_message_has_no_token(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (401, {}, notice_body(
                "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_report(transport)
        message = str(caught.exception)
        self.assertNotIn(TOKEN, message)
        self.assertIn("UNAUTHORIZED", message)

    def test_reference_id_survives_masking_in_warning_text(self):
        # degrade-ветка (report/link): то же требование к тексту предупреждения
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (401, {}, notice_body(
                "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))),
        ])
        result = self.run_report(transport)
        joined = " ".join(result["warnings"])
        self.assertNotIn(TOKEN, joined)
        self.assertIn(REFERENCE_ID, joined)  # его спрашивает поддержка — обязан дожить

    def test_reference_id_survives_in_chain_error(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (401, {}, notice_body(
                "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))),
        ])
        with self.assertRaises(ChainError) as caught:
            self.run_report(transport)
        message = str(caught.exception)
        self.assertNotIn(TOKEN, message)
        self.assertIn(REFERENCE_ID, message)


# --------------------------------------------------------------------------- #
# Шаг 4: CLI
# --------------------------------------------------------------------------- #

class TestCli(_Base):
    def _patch(self, transport):
        original = risk_module._default_transport
        risk_module._default_transport = lambda: transport
        self.addCleanup(setattr, risk_module, "_default_transport", original)

    def test_cli_prints_indicators_and_disclaimer(self):
        self._patch(self.good_chain())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = risk_module.main([INN, KPP, "--out", self.dir])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("Признаки банкротства", text)
        self.assertIn("Красный", text)
        self.assertIn("ЕФРСБ", text)  # hintText дословно
        self.assertIn("не юридическая", text.lower())
        self.assertNotIn("надёжн", text.lower())  # вердикт скилл не выдаёт
        self.assertIn("Файл сохранён", text)

    def test_cli_reports_204_and_exits_zero(self):
        transport = Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, traffic_lights_body())),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (204, {}, b"")),
        ])
        self._patch(transport)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = risk_module.main([INN, KPP, "--out-dir", self.dir])  # алиас для стиля коллекции
        self.assertEqual(code, 0)  # данные есть — прогон успешный, PDF честно отсутствует
        self.assertIn("титульн", out.getvalue())

    def test_cli_exit_1_when_no_indicators(self):
        self._patch(Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (403, {}, notice_body(
                "ACTION_ACCESS_EXCEPTION", "нет сервиса в scope"))),
        ]))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = risk_module.main([INN])
        self.assertEqual(code, 1)
        self.assertIn("SBERRATING_TRAFFIC_LIGHT", err.getvalue())

    def test_cli_stderr_keeps_reference_id_and_hides_token(self):
        os.environ["SBERAPI_ACCESS_TOKEN"] = TOKEN
        self.addCleanup(os.environ.pop, "SBERAPI_ACCESS_TOKEN", None)
        self._patch(Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (401, {}, notice_body(
                "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))),
        ]))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = risk_module.main([INN])
        text = err.getvalue()
        self.assertEqual(code, 1)
        self.assertIn(REFERENCE_ID, text)
        self.assertNotIn(TOKEN, text)

    def test_cli_bad_inn_exit_3(self):
        self._patch(self.good_chain())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = risk_module.main([""])
        self.assertEqual(code, 3)

    def test_cli_doses_long_indicator_list(self):
        # дозировка сводки: больше PRINT_LIMIT индикаторов подряд не печатаем, остаток — числом
        indicators = [{"indicatorSystemName": "IND_%02d" % n, "indicatorName": "Показатель %02d" % n,
                       "levelSystemName": "YELLOW", "levelDescription": "Жёлтый",
                       "hintText": "Подсказка %02d" % n} for n in range(15)]
        body = json.dumps({"message": {"description": "продукт", "organizations": [
            {"inn": INN, "kpp": KPP, "indicators": indicators}]}}, ensure_ascii=False).encode("utf-8")
        self._patch(Transport([
            (TRAFFIC_LIGHTS_PATH, lambda _n: (200, {}, body)),
            (REPORT_LINK_PATH, lambda _n: (200, {}, report_link_body())),
            (DOWNLOAD_PATH_FULL, lambda _n: (200, {}, PDF_BYTES)),
        ]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = risk_module.main([INN, KPP, "--out", self.dir])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertEqual(text.count("Показатель "), 12)  # PRINT_LIMIT
        self.assertIn("и ещё 3", text)
        self.assertIn("Подсказка 00", text)  # то, что показано, — дословно

    def test_force_utf8_tolerates_streams_without_reconfigure(self):
        # StringIO в тестах и pipe-потоки без reconfigure не должны ронять CLI
        class Bare(object):
            pass

        original_out, original_err = sys.stdout, sys.stderr
        sys.stdout = Bare()
        sys.stderr = Bare()
        try:
            risk_module._force_utf8()
        finally:
            sys.stdout, sys.stderr = original_out, original_err

    def test_cli_unconfigured_transport_exit_2(self):
        def boom():
            raise sber_http.ConfigError("переменная окружения SBERAPI_ACCESS_TOKEN не задана")
        original = risk_module._default_transport
        risk_module._default_transport = boom
        self.addCleanup(setattr, risk_module, "_default_transport", original)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = risk_module.main([INN])
        self.assertEqual(code, 2)
        self.assertIn("SBERAPI_ACCESS_TOKEN", err.getvalue())


if __name__ == "__main__":
    unittest.main()
