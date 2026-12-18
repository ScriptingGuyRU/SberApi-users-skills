# -*- coding: utf-8 -*-
"""Тесты preflight.py скилла sber-api-ift-runner.

Запуск из корня коллекции:
    python -m unittest discover -s sber-api-ift-runner/scripts/tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import preflight  # noqa: E402


def make_env(**over):
    env = {
        "SBERAPI_ENV": "sandbox",
        "SBERAPI_ACCESS_TOKEN": "x" * 32,
        "SBERAPI_CA_BUNDLE": "/ca/bundle.pem",
        "SBERAPI_PEM_PATH": "/certs/client.pem",
        "SBERAPI_BASE_URL": "https://iftfintech.testsbi.sberbank.ru:9443",
    }
    env.update(over)
    return env


class FakeResponse(object):
    def __init__(self, status):
        self.status = status


def ok_opener(request, timeout=None, context=None):
    return FakeResponse(403)


def failing_opener(request, timeout=None, context=None):
    raise urllib.error.URLError("connection refused")


class TestBuildReport(unittest.TestCase):
    def test_all_present_ready(self):
        report = preflight.build_report(make_env(), (3, 11), ok_opener)
        self.assertTrue(report["ready"])
        for check in report["checks"]:
            self.assertTrue(check["ok"], check["name"])

    def test_missing_token(self):
        env = make_env()
        del env["SBERAPI_ACCESS_TOKEN"]
        report = preflight.build_report(env, (3, 11), ok_opener)
        self.assertFalse(report["ready"])
        token_check = [c for c in report["checks"] if c["name"] == "SBERAPI_ACCESS_TOKEN"][0]
        self.assertFalse(token_check["ok"])

    def test_secret_value_never_in_report(self):
        secret = "s3cr3t-token-value-123"
        report = preflight.build_report(make_env(SBERAPI_ACCESS_TOKEN=secret), (3, 11), ok_opener)
        self.assertNotIn(secret, repr(report))

    def test_both_transports(self):
        env = make_env(SBERAPI_PFX_PATH="/c/a.pfx", SBERAPI_PFX_PASSWORD="pw")
        report = preflight.build_report(env, (3, 11), ok_opener)
        self.assertFalse(report["ready"])
        transport = [c for c in report["checks"] if c["name"] == "transport"][0]
        self.assertFalse(transport["ok"])

    def test_no_transport(self):
        env = make_env()
        del env["SBERAPI_PEM_PATH"]
        report = preflight.build_report(env, (3, 11), ok_opener)
        self.assertFalse(report["ready"])
        transport = [c for c in report["checks"] if c["name"] == "transport"][0]
        self.assertFalse(transport["ok"])

    def test_prod_host_rejected(self):
        env = make_env(SBERAPI_BASE_URL="https://fintech.sberbank.ru:9443")
        report = preflight.build_report(env, (3, 11), ok_opener)
        self.assertFalse(report["ready"])
        host = [c for c in report["checks"] if c["name"] == "host"][0]
        self.assertFalse(host["ok"])
        self.assertIn("prod", host["detail"])

    def test_old_python(self):
        report = preflight.build_report(make_env(), (3, 7), ok_opener)
        self.assertFalse(report["ready"])
        py = [c for c in report["checks"] if c["name"] == "python"][0]
        self.assertFalse(py["ok"])

    def test_unreachable_host(self):
        report = preflight.build_report(make_env(), (3, 11), failing_opener)
        self.assertFalse(report["ready"])
        host = [c for c in report["checks"] if c["name"] == "host"][0]
        self.assertFalse(host["ok"])

    def test_prod_env_without_base_url_rejected(self):
        env = make_env(SBERAPI_ENV="prod")
        del env["SBERAPI_BASE_URL"]
        report = preflight.build_report(env, (3, 11), ok_opener)
        self.assertFalse(report["ready"])
        host = [c for c in report["checks"] if c["name"] == "host"][0]
        self.assertFalse(host["ok"])
        self.assertIn("prod", host["detail"])

    def test_pfx_tls_handshake_failure(self):
        env = make_env()
        del env["SBERAPI_PEM_PATH"]
        env["SBERAPI_PFX_PATH"] = "/c/a.pfx"
        env["SBERAPI_PFX_PASSWORD"] = "pw"

        def broken_handshake(host, port, cafile):
            raise OSError("handshake refused")

        report = preflight.build_report(env, (3, 11), ok_opener,
                                        handshake=broken_handshake)
        self.assertFalse(report["ready"])
        host = [c for c in report["checks"] if c["name"] == "host"][0]
        self.assertFalse(host["ok"])

    def test_pfx_tls_handshake_ok(self):
        env = make_env()
        del env["SBERAPI_PEM_PATH"]
        env["SBERAPI_PFX_PATH"] = "/c/a.pfx"
        env["SBERAPI_PFX_PASSWORD"] = "pw"
        calls = []

        def ok_handshake(host, port, cafile):
            calls.append((host, port))
            return True

        report = preflight.build_report(env, (3, 11), ok_opener,
                                        handshake=ok_handshake)
        self.assertTrue(report["ready"])
        host = [c for c in report["checks"] if c["name"] == "host"][0]
        self.assertTrue(host["ok"])
        self.assertEqual(1, len(calls))

    def test_out_dir_created(self):
        cwd = os.getcwd()
        tmp = tempfile.mkdtemp(prefix="sber-ift-preflight-")
        try:
            os.chdir(tmp)
            preflight.build_report(make_env(), (3, 11), ok_opener)
            self.assertTrue(os.path.isdir(os.path.join(tmp, "out")))
        finally:
            os.chdir(cwd)
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
