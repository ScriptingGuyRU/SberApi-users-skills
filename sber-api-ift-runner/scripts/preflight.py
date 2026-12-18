# -*- coding: utf-8 -*-
"""Preflight для самопрогона IFT golden-тестов (скилл sber-api-ift-runner).

Проверяет готовность окружения перед серией прогонов: переменные SBERAPI_*,
транспорт (PFX-пара XOR PEM), запрет пром-контура, версию Python, каталог out/
и доступность ифт-хоста по mTLS. Значения секретов никогда не печатаются —
только факт наличия и длина.

Запуск из корня коллекции:
    python sber-api-ift-runner/scripts/preflight.py
Код выхода: 0 — ready, 1 — не ready.
"""
import os
import sys

REQUIRED_ENV = ("SBERAPI_ENV", "SBERAPI_ACCESS_TOKEN", "SBERAPI_CA_BUNDLE")

_LIVE_STATUSES = (200, 401, 403)


def _env_check(env, name):
    value = env.get(name, "")
    if value:
        return {"name": name, "ok": True, "detail": "задана, длина %d" % len(value)}
    return {"name": name, "ok": False, "detail": "не задана или пуста"}


def _transport_check(env):
    pfx = bool(env.get("SBERAPI_PFX_PATH")) and bool(env.get("SBERAPI_PFX_PASSWORD"))
    pem = bool(env.get("SBERAPI_PEM_PATH"))
    if pfx == pem:  # оба или ни одного
        return {"name": "transport",
                "ok": False,
                "detail": "нужна ровно одна пара: SBERAPI_PFX_PATH+SBERAPI_PFX_PASSWORD "
                          "или SBERAPI_PEM_PATH"}
    # структура валидна; существование файлов — информационно, не блокирует
    # (пути могут быть валидны в контуре прогона, отличном от cwd preflight)
    if pem:
        exists = os.path.isfile(env["SBERAPI_PEM_PATH"])
        detail = "PEM: %s" % ("файл найден" if exists
                              else "файл не найден из этой cwd — проверка на прогоне")
        return {"name": "transport", "ok": True, "detail": detail}
    pfx_path = env.get("SBERAPI_PFX_PATH", "")
    exists = os.path.isfile(pfx_path)
    detail = ("PFX: файл найден; живой TLS-проб делается скриптами коллекции (sber_http)"
              if exists else
              "PFX: файл не найден из этой cwd — живой проб на прогоне (sber_http)")
    return {"name": "transport", "ok": True, "detail": detail}


def _host_check(env, opener, handshake):
    base = env.get("SBERAPI_BASE_URL", "").rstrip("/")
    if not base:
        if env.get("SBERAPI_ENV") == "prod":
            return {"name": "host", "ok": False,
                    "detail": "prod-контур по SBERAPI_ENV запрещён для самопрогона: "
                              "задайте ифт-хост через SBERAPI_BASE_URL"}
        return {"name": "host", "ok": True,
                "detail": "SBERAPI_BASE_URL не задан — хост по SBERAPI_ENV (не prod)"}
    if "fintech.sberbank.ru" in base and "fintech-test" not in base and "testsbi" not in base:
        return {"name": "host", "ok": False,
                "detail": "prod-контур (%s) запрещён для самопрогона: только ифт/песок" % base}
    if env.get("SBERAPI_PEM_PATH"):
        return _probe(base, env.get("SBERAPI_ACCESS_TOKEN", ""),
                      env["SBERAPI_PEM_PATH"], env.get("SBERAPI_CA_BUNDLE", ""), opener)
    return _tls_handshake_probe(base, env.get("SBERAPI_CA_BUNDLE", ""), handshake)


def _default_handshake(host, port, cafile):
    import socket
    import ssl
    context = ssl.create_default_context(cafile=cafile or None)
    sock = socket.create_connection((host, port), timeout=15)
    try:
        context.wrap_socket(sock, server_hostname=host)
    finally:
        sock.close()
    return True


def _tls_handshake_probe(base_url, cafile, handshake):
    """PFX-транспорт: stdlib не парсит PKCS#12, поэтому живой mTLS-проб с
    клиентским сертификатом делает первый прогон (sber_http). Здесь — TLS-handshake
    до хоста с проверкой серверной цепочки по CA bundle: сеть и порт живы."""
    from urllib.parse import urlparse
    parsed = urlparse(base_url)
    if handshake is None:
        handshake = _default_handshake
    try:
        handshake(parsed.hostname, parsed.port or 443, cafile or None)
    except OSError as exc:
        return {"name": "host", "ok": False,
                "detail": "TLS-handshake не прошёл: %s" % exc}
    return {"name": "host", "ok": True,
            "detail": "TLS-handshake прошёл; клиентский mTLS — на первом прогоне (sber_http)"}


def _probe(base_url, token, pem_path, cafile, opener):
    import ssl
    import urllib.error
    import urllib.request
    if opener is None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_cert_chain(pem_path)
        context.load_verify_locations(cafile)

        def opener(request, timeout=None, context=None):
            return urllib.request.urlopen(request, timeout=timeout, context=context)
    request = urllib.request.Request(
        base_url + "/fintech/api/v1/client-info",
        headers={"Authorization": "Bearer " + token})
    try:
        response = opener(request, timeout=15, context=None)
        status = getattr(response, "status", None) or getattr(response, "code", None)
    except urllib.error.HTTPError as exc:
        status = exc.code
    except urllib.error.URLError as exc:
        return {"name": "host", "ok": False,
                "detail": "хост недоступен: %s" % exc.reason}
    if status in _LIVE_STATUSES:
        return {"name": "host", "ok": True, "detail": "хост жив, HTTP %s" % status}
    return {"name": "host", "ok": False, "detail": "неожиданный HTTP %s" % status}


def _python_check(py_version):
    ok = py_version >= (3, 8)
    return {"name": "python", "ok": ok,
            "detail": "%d.%d (нужно >= 3.8)" % (py_version[0], py_version[1])}


def _out_check():
    try:
        os.makedirs("out", exist_ok=True)
        return {"name": "out", "ok": True, "detail": "каталог out/ готов"}
    except OSError as exc:
        return {"name": "out", "ok": False, "detail": "out/: %s" % exc}


def build_report(env=None, py_version=None, opener=None, handshake=None):
    """Собирает отчёт готовности. Секретные значения в отчёт не попадают."""
    env = os.environ if env is None else env
    py_version = sys.version_info[:2] if py_version is None else py_version
    checks = []
    env_value = env.get("SBERAPI_ENV", "")
    checks.append({"name": "SBERAPI_ENV",
                   "ok": env_value in ("sandbox", "prod"),
                   "detail": env_value or "не задана"})
    for name in REQUIRED_ENV:
        if name == "SBERAPI_ENV":
            continue  # проверка значения выше
        checks.append(_env_check(env, name))
    checks.append(_transport_check(env))
    checks.append(_host_check(env, opener, handshake))
    checks.append(_python_check(py_version))
    checks.append(_out_check())
    return {"checks": checks, "ready": all(c["ok"] for c in checks)}


def main():
    report = build_report()
    for check in report["checks"]:
        print("[%s] %-18s %s" % ("OK  " if check["ok"] else "FAIL", check["name"], check["detail"]))
    print("=" * 40)
    if report["ready"]:
        print("preflight: ready — можно начинать серию прогонов")
        return 0
    print("preflight: НЕ ready — окружение чиним до прогонов")
    return 1


if __name__ == "__main__":
    sys.exit(main())
