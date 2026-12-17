# -*- coding: utf-8 -*-
"""Тесты `waybill_state` — статус ЭлППВ (электронной препроводительной ведомости).

Сеть не нужна: транспорт подставляется инъекцией `transport=` с договором
`transport(method, path, *, query=None, base=None, headers=None) -> (status, headers, body)`
(тот же договор, что у `sber_http.request`; путь уже с подставленным `externalId`).

Что проверяется в первую очередь (Review Focus коллекции):
- парсинг `bankStatus`/`bankComment` из ответа 200 (поля — карточка
  `references/methods.md`, источник — официальный `.md` контракта);
- **неизвестный enum не роняет скрипт**: статус возвращается как есть, а в выводе CLI
  появляется warning-строка «его нет в карточке метода»;
- `403` по Notice: в тексте ошибки дословно `cause` и название нужного scope, при этом
  `referenceId` (UUID-образный, его спрашивает поддержка) **доживает** до вывода —
  это регрессия правила 6 (маска по частям, `_masked_join`);
- токен не протекает ни в stdout, ни в stderr.

Запуск из папки скилла:
    python -m unittest discover -s scripts/tests -v
или из корня коллекции:
    python -m unittest discover -s sber-api-encashment/scripts/tests -v
"""

import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sber_http  # noqa: E402  (импорт после настройки sys.path)
import waybill_state as module  # noqa: E402
from waybill_state import (  # noqa: E402
    ChainError,
    cancel_guidance,
    status_note,
    waybill_state,
)

EXTERNAL_ID = "d6177171-664d-4440-8bbb-c5065272ec6e"
STATE_PATH = "/fintech/api/v1/encashments/waybill/%s/state" % EXTERNAL_ID
TOKEN = "3513f959-bbd5-490a-9f9f-67fb7380fae5-2"
# Валидный hex UUID — мишень эвристики «UUID на строке с меткой секрета»: обязан выжить.
REFERENCE_ID = "22a6dd81-103a-4d3a-8e9b-0ba4b527f5f6"

ORIGINAL_DEFAULT_TRANSPORT = module._default_transport


def patch_default_transport(test, transport):
    module._default_transport = lambda: transport
    test.addCleanup(setattr, module, "_default_transport", ORIGINAL_DEFAULT_TRANSPORT)


def state_body(bank_status="IN_PROCESS", bank_comment="Документ в обработке", **extra):
    """Ответ 200 метода get-encashment-waybill-state (FintechWaybillState)."""
    body = {"bankStatus": bank_status, "bankComment": bank_comment}
    body.update(extra)
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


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


# --------------------------------------------------------------------------- #
# 1. Парсинг
# --------------------------------------------------------------------------- #

class TestParsing(unittest.TestCase):
    def test_returns_bank_status_and_bank_comment(self):
        transport = Transport([(200, {}, state_body("IN_PROCESS", "Документ в обработке"))])
        info = waybill_state(EXTERNAL_ID, transport=transport)
        self.assertEqual({"bank_status": "IN_PROCESS", "bank_comment": "Документ в обработке"},
                         info)
        self.assertEqual("GET", transport.calls[0][0])
        self.assertEqual(STATE_PATH, transport.calls[0][1])

    def test_body_as_str_and_as_dict_are_accepted(self):
        for body in (state_body("COMPLETED").decode("utf-8"),
                     json.loads(state_body("COMPLETED"))):
            transport = Transport([(200, {}, body)])
            self.assertEqual(waybill_state(EXTERNAL_ID, transport=transport)["bank_status"],
                             "COMPLETED")

    def test_missing_bank_comment_is_none_not_crash(self):
        transport = Transport([(200, {}, json.dumps({"bankStatus": "CREATED"}).encode("utf-8"))])
        info = waybill_state(EXTERNAL_ID, transport=transport)
        self.assertEqual({"bank_status": "CREATED", "bank_comment": None}, info)

    def test_bank_comment_is_passed_verbatim(self):
        # правило коллекции: bankComment — дословно, пересказ запрещён
        comment = "Сумка не сдана инкассатором. Отсутствует при приеме в КЦ"
        transport = Transport([(200, {}, state_body("UNCOMPLETED", comment))])
        self.assertEqual(comment, waybill_state(EXTERNAL_ID, transport=transport)["bank_comment"])

    def test_transport_as_positional_raises_typeerror(self):
        # контракт брифа: после external_id — только именованные параметры
        with self.assertRaises(TypeError):
            waybill_state(EXTERNAL_ID, Transport([(200, {}, state_body())]))

    def test_bad_id_is_rejected_before_network(self):
        transport = Transport([(200, {}, state_body())])
        for bad in ("", None, "не-id", "d6177171-664d-4440-8bbb-c5065272ec6/",
                    "../../admin/users", "d6177171-664d-4440-8bbb-c5065272ec6e/../x"):
            with self.assertRaises(ValueError):
                waybill_state(bad, transport=transport)
        self.assertEqual([], transport.calls)

    def test_uppercase_uuid_is_normalised(self):
        transport = Transport([(200, {}, state_body())])
        waybill_state(EXTERNAL_ID.upper(), transport=transport)
        self.assertEqual(STATE_PATH, transport.calls[0][1])

    def test_200_without_bank_status_is_not_called_a_status(self):
        transport = Transport([(200, {}, json.dumps({"bankComment": "пусто"}).encode("utf-8"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        self.assertIn("bankStatus", str(caught.exception))
        self.assertIn("детальн", str(caught.exception))

    def test_non_json_success_body_is_chain_error_not_crash(self):
        transport = Transport([(200, {}, b"<html>gateway</html>")])
        with self.assertRaises(ChainError):
            waybill_state(EXTERNAL_ID, transport=transport)

    def test_unexpected_shape_is_chain_error(self):
        transport = Transport([(200, {}, json.dumps(["bankStatus"]).encode("utf-8"))])
        with self.assertRaises(ChainError):
            waybill_state(EXTERNAL_ID, transport=transport)


# --------------------------------------------------------------------------- #
# 2. Неизвестный enum — не падать, предупредить
# --------------------------------------------------------------------------- #

class TestUnknownStatus(unittest.TestCase):
    def test_unknown_enum_returned_as_is(self):
        transport = Transport([(200, {}, state_body("WAITING_FOR_MONEY", "ожидание"))])
        info = waybill_state(EXTERNAL_ID, transport=transport)
        self.assertEqual("WAITING_FOR_MONEY", info["bank_status"])

    def test_status_note_warns_about_unknown_enum(self):
        note = status_note({"bank_status": "WAITING_FOR_MONEY", "bank_comment": None})
        self.assertIn("WAITING_FOR_MONEY", note)
        self.assertIn("нет в карточке", note)
        self.assertNotIn("ошибка банка", note.lower())

    def test_status_note_is_none_for_known_enum(self):
        for status in ("CREATED", "ACCEPTED", "IN_PROCESS", "RECEIVED_BY_COLLECTOR",
                       "RECEIVED_BY_CC", "REJECTED_BY_CLIENT", "COMPLETED", "UNCOMPLETED"):
            self.assertIsNone(status_note({"bank_status": status, "bank_comment": "x"}),
                              "статус %s обязан быть в карточке" % status)

    def test_cli_prints_unknown_status_with_warning_and_exit_zero(self):
        transport = Transport([(200, {}, state_body("WAITING_FOR_MONEY", "ожидание"))])
        code, out, err = run_cli(transport, [EXTERNAL_ID])
        self.assertEqual(0, code)
        self.assertIn("WAITING_FOR_MONEY", out)
        self.assertIn("нет в карточке", out)
        self.assertEqual("", err)

    def test_cli_known_status_has_no_warning(self):
        transport = Transport([(200, {}, state_body("COMPLETED", "Пересчитана"))])
        code, out, _err = run_cli(transport, [EXTERNAL_ID])
        self.assertEqual(0, code)
        self.assertNotIn("нет в карточке", out)


# --------------------------------------------------------------------------- #
# 3. Формулировки и правило отмены
# --------------------------------------------------------------------------- #

class TestGuidance(unittest.TestCase):
    def test_created_is_not_called_delivered(self):
        # черновик/промежуточный ≠ исполнено
        guidance = cancel_guidance("CREATED")
        self.assertIn("отменить ещё можно", guidance)
        self.assertNotIn("исполнена", guidance)

    def test_received_by_collector_forbids_cancel(self):
        guidance = cancel_guidance("RECEIVED_BY_COLLECTOR")
        self.assertIn("нельзя", guidance)
        self.assertIn("RECEIVED_BY_COLLECTOR", guidance)

    def test_final_statuses_stop_the_question(self):
        self.assertIn("отменять нечего", cancel_guidance("COMPLETED"))
        self.assertIn("отменять нечего", cancel_guidance("REJECTED_BY_CLIENT"))

    def test_unknown_status_does_not_promise_cancel(self):
        guidance = cancel_guidance("WAITING_FOR_MONEY")
        self.assertIn("не подтверждать", guidance)

    def test_script_never_calls_cancel(self):
        # скрипт читающий (правило 10): отмена ЭлППВ требует дайджест/ЭП -> не здесь
        self.assertFalse(hasattr(module, "cancel_waybill"))
        self.assertTrue(module.STATE_PATH.endswith("/state"))
        transport = Transport([(200, {}, state_body("CREATED"))])
        waybill_state(EXTERNAL_ID, transport=transport)
        self.assertEqual(["GET"], [call[0] for call in transport.calls])
        self.assertEqual(1, len(transport.calls))
        code, out, _err = run_cli(Transport([(200, {}, state_body("CREATED"))]),
                                  [EXTERNAL_ID])
        self.assertEqual(0, code)
        self.assertNotIn("отменена", out)


# --------------------------------------------------------------------------- #
# 4. Ошибки Notice: cause + scope, referenceId жив
# --------------------------------------------------------------------------- #

class TestErrors(unittest.TestCase):
    def test_403_names_cause_and_scope_and_keeps_reference_id(self):
        transport = Transport([(403, {}, notice_body("ACTION_ACCESS_EXCEPTION",
                                                     "У вас недостаточно прав"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        message = str(caught.exception)
        self.assertIn("ACTION_ACCESS_EXCEPTION", message)   # cause дословно
        self.assertIn("ENCASHMENTS_REQUEST", message)       # какой scope нужен
        self.assertIn(REFERENCE_ID, message)                # его спрашивает поддержка
        self.assertIn("У вас недостаточно прав", message)

    def test_404_says_waybill_not_found_not_bank_error(self):
        transport = Transport([(404, {}, notice_body("DATA_NOT_FOUND_EXCEPTION",
                                                    "Данные не найдены"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        message = str(caught.exception)
        self.assertIn("ведомость не найдена", message)
        self.assertIn("DATA_NOT_FOUND_EXCEPTION", message)
        self.assertIn(REFERENCE_ID, message)

    def test_dict_error_body_is_parsed_too(self):
        transport = Transport([(403, {}, {"cause": "ACTION_ACCESS_EXCEPTION",
                                         "message": "Нет прав",
                                         "referenceId": REFERENCE_ID})])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        self.assertIn(REFERENCE_ID, str(caught.exception))

    def test_no_retries_on_http_error(self):
        transport = Transport([(500, {}, notice_body("UNKNOWN_EXCEPTION", "сбой"))])
        with self.assertRaises(ChainError):
            waybill_state(EXTERNAL_ID, transport=transport)
        self.assertEqual(1, len(transport.calls))

    def test_429_mentions_rate_limit(self):
        transport = Transport([(429, {}, notice_body("TOO_MANY_REQUESTS", "Лимит"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        self.assertIn("5", str(caught.exception))

    def test_sandbox_exception_fixture_explained_as_sandbox(self):
        # песочница на фиксированном externalId отдаёт UNAVAILABLE_RESOURCE_EXCEPTION
        transport = Transport([(400, {}, notice_body("UNAVAILABLE_RESOURCE_EXCEPTION",
                                                     "При выполнении операции произошла ошибка"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        self.assertIn("UNAVAILABLE_RESOURCE_EXCEPTION", str(caught.exception))


# --------------------------------------------------------------------------- #
# 5. Секреты не протекают
# --------------------------------------------------------------------------- #

class TestSecretsNeverLeak(unittest.TestCase):
    def test_401_token_masked_reference_id_survives(self):
        transport = Transport([(401, {}, notice_body(
            "UNAUTHORIZED", "accessToken not found by value =%s" % TOKEN))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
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
            code = module.main([EXTERNAL_ID])
        text = err.getvalue()
        self.assertEqual(1, code)
        self.assertNotIn(TOKEN, text)
        self.assertIn(REFERENCE_ID, text)

    def test_non_json_error_body_is_truncated_not_dumped(self):
        blob = "SGVsbG8=" + "A" * 4000
        transport = Transport([(500, {}, ("<html>%s</html>" % blob).encode("utf-8"))])
        with self.assertRaises(ChainError) as caught:
            waybill_state(EXTERNAL_ID, transport=transport)
        message = str(caught.exception)
        self.assertNotIn(blob, message)
        self.assertLess(len(message), 1200)

    def test_cli_stdout_has_no_token_on_success(self):
        transport = Transport([(200, {}, state_body("COMPLETED", "Исполнена"))])
        code, out, _err = run_cli(transport, [EXTERNAL_ID])
        self.assertEqual(0, code)
        self.assertIn("COMPLETED", out)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn(TOKEN, _err)

    def test_helper_mask_still_exported(self):
        # маска остаётся на границе транспорта; домен пользуется ей же
        self.assertIn("***", sber_http.mask("accessToken =%s" % TOKEN))


# --------------------------------------------------------------------------- #
# 6. CLI
# --------------------------------------------------------------------------- #

def run_cli(transport, argv):
    """Прогон `main`. `transport=None` оставляет `_default_transport` как есть
    (так тестируются ветки ConfigError/TransportError боевого транспорта)."""
    if transport is not None:
        module._default_transport = lambda: transport
    out = io.StringIO()
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = module.main(argv)
            except SystemExit as exit_error:  # argparse --help/-h
                code = exit_error.code
    finally:
        module._default_transport = ORIGINAL_DEFAULT_TRANSPORT
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def test_help_exits_zero(self):
        code, out, err = run_cli(Transport([(200, {}, state_body())]), ["--help"])
        self.assertEqual(0, code)
        self.assertIn("externalId", out + err)
        self.assertIn("SBERAPI", out + err)

    def test_success_exit_zero_prints_json(self):
        transport = Transport([(200, {}, state_body("RECEIVED_BY_COLLECTOR",
                                                   "Сумка получена инкассатором"))])
        code, out, _err = run_cli(transport, [EXTERNAL_ID])
        self.assertEqual(0, code)
        payload = json.loads(out.splitlines()[0])
        self.assertEqual("RECEIVED_BY_COLLECTOR", payload["bank_status"])
        self.assertIn(EXTERNAL_ID, payload["external_id"])
        # отмена после RECEIVED_BY_COLLECTOR невозможна — обязано прозвучать
        self.assertIn("нельзя", out)

    def test_bad_id_exit_3_without_network(self):
        transport = Transport([(200, {}, state_body())])
        code, _out, err = run_cli(transport, ["ne-uuid"])
        self.assertEqual(3, code)
        self.assertEqual([], transport.calls)
        self.assertTrue(err.strip())

    def test_missing_config_exit_2(self):
        saved = {}
        for name in ("SBERAPI_ENV", "SBERAPI_ACCESS_TOKEN", "SBERAPI_CA_BUNDLE",
                     "SBERAPI_PFX_PATH", "SBERAPI_PFX_PASSWORD", "SBERAPI_PEM_PATH"):
            saved[name] = os.environ.pop(name, None)
        self.addCleanup(lambda: [os.environ.update({k: v for k, v in saved.items() if v})])
        def boom():
            raise sber_http.ConfigError("переменная окружения SBERAPI_ACCESS_TOKEN не задана")
        module.get_env_config = boom
        self.addCleanup(setattr, module, "get_env_config", sber_http.get_env_config)
        code, _out, err = run_cli(None, [EXTERNAL_ID])
        self.assertEqual(2, code)
        self.assertIn("Транспорт не настроен", err)

    def test_chain_error_exit_1(self):
        transport = Transport([(404, {}, notice_body("DATA_NOT_FOUND_EXCEPTION",
                                                    "Данные не найдены"))])
        code, _out, err = run_cli(transport, [EXTERNAL_ID])
        self.assertEqual(1, code)
        self.assertIn("Статус ЭлППВ не получен", err)
        self.assertIn(REFERENCE_ID, err)

    def test_transport_error_exit_1(self):
        def boom(*args, **kwargs):
            raise sber_http.TransportError("TLS handshake failure")
        module._default_transport = lambda: boom
        self.addCleanup(setattr, module, "_default_transport", ORIGINAL_DEFAULT_TRANSPORT)
        code, _out, err = run_cli(None, [EXTERNAL_ID])
        self.assertEqual(1, code)
        self.assertIn("Статус ЭлППВ не получен", err)


if __name__ == "__main__":
    unittest.main()
