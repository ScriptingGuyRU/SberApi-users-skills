# -*- coding: utf-8 -*-
"""`sber_http` — транспортный хелпер REST-добивки скиллов Sber API МСП.

Python 3.8+, только стандартная библиотека. Секреты читаются строго из переменных
окружения (контракт скилла онбординга `sber-api-mcp-onboarding`): в аргументах
командной строки их нет, в вывод (логи, исключения, тексты ошибок) они не попадают —
всё, что уходит наружу, проходит через `mask`.

Публичный интерфейс (копируется дословно в `scripts/` каждого скилла коллекции):

    get_env_config() -> Config
    request(method, path, *, query=None, json_body=None, headers=None, base=None,
            timeout=30, retries=1, opener=None, config=None) -> (status, headers, body)
    mask(text_or_obj)
    register_secret(value)                      # секрет в общий реестр маскирования
    parse_notice(body_bytes, details=False) -> dict  # cause / message / referenceId
    materialize_pem(pfx_path, password) -> str       # .p12 -> временный PEM (chmod 600)
    open_client_pem(config) -> (pem_path, is_temp)   # + close_client_pem(...) в finally

Договор мок-транспорта (параметр `opener=`, нужен, чтобы тесты не ходили в сеть):

    opener(method: str, url: str, body: bytes|None, headers: dict, timeout: int)
        -> (status: int, headers: dict, body: bytes)

    Сетевой сбой — исключение (`OSError`, `urllib.error.URLError`, `ssl.SSLError`).
    HTTP-ошибки (4xx/5xx) возвращаются как есть: `request` их не преобразует,
    разбор делает вызывающий скилл через `parse_notice`.

Тело ответа с `status >= 400` и ВСЕ заголовки ответа замашиваются НА ГРАНИЦЕ транспорта
(банк печатает токен в тексте 401 и эхом в `WWW-Authenticate`) с сохранением контракта
`bytes`: доменный скилл вправе напечатать `print(status, headers, body)` и не показать
секрет. Маскируются все секреты, которые когда-либо были переданы в `Config` (в том
числе устаревший токен), плюс текущие значения из окружения — см. `register_secret`.

На границе работает только детерминированная маска (`_mask_deterministic`): PEM-блоки,
точные значения секретов и значения сразу после меток `accessToken`/`Authorization`/
`Bearer`. Эвристика «любой UUID в строке, где упомянут токен» остаётся у публичного
`mask` для свободных текстов — на границе она уничтожала бы `referenceId` (артефакт
обращения в поддержку) и `taskId` в компактном JSON.

Повторы: `retries` — число повторных попыток при СЕТЕВОМ сбое, и только для
read-only методов (`GET`, `HEAD`). Ответы 4xx/5xx никогда не повторяются:
для пишущих методов это создаёт второй платёж, для читающих — маскирует проблему.
"""

import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# Хосты по контурам. Скачивание файлов выписки живёт на ОТДЕЛЬНОМ хосте
# (тот же клиентский сертификат, другой адрес) — см. references/transport.md.
API_HOSTS = {
    "sandbox": "https://fintech-test.sberbank.ru:9443",
    "prod": "https://fintech.sberbank.ru:9443",
}
APIFILES_HOSTS = {
    "sandbox": "https://apifiles-test.sberbank.ru:9444",
    "prod": "https://apifiles.sberbank.ru:9443",
}

DEFAULT_TIMEOUT = 30
RETRYABLE_METHODS = ("GET", "HEAD")
MASKED = "***"
NOTICE_FIELDS = ("cause", "message", "referenceId")
BODY_ERROR_SNIPPET = 800


class ConfigError(Exception):
    """Не настроен транспорт: переменная окружения не задана или файл не найден."""


class TransportError(Exception):
    """Соединение с банком не прошло (после разрешённых повторов read-only)."""


def _clean(value):
    return (os.environ.get(value) or "").strip()


# Реестр секретов, которые когда-либо попали в транспорт. Токен переживает
# обновление SBERAPI_ACCESS_TOKEN в уже собранных Config (и в Config другого
# контура, заведённом в той же сессии), поэтому `mask` должен знать не только
# текущее значение переменной окружения.
_SECRETS = set()
_MIN_SECRET_LEN = 6


def register_secret(value):
    """Записывает значение в реестр секретов, которые вырезает `mask`.

    Идемпотентно, принимает str/bytes. Короткие значения (< 6 знаков) игнорируются
    сознательно: иначе маска начала бы съедать обычные подстроки в выводах скиллов.
    """
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) >= _MIN_SECRET_LEN:
        _SECRETS.add(value)
    return value


class Config(object):
    """Транспортные настройки, собранные из окружения. Токен не попадает в repr."""

    def __init__(self, base_url, token, ca_bundle, pem_path=None, pfx_path=None,
                 pfx_password=None, env="sandbox", api_base_files=None):
        self.base_url = base_url
        self.token = token
        self.ca_bundle = ca_bundle
        self.pem_path = pem_path
        self.pfx_path = pfx_path
        self.pfx_password = pfx_password
        self.env = env
        self.api_base_files = api_base_files
        # Секреты этого транспорта записываются в реестр сразу: тело ошибки может
        # эхом вернуть любой из них, в том числе после ротации токена в окружении.
        register_secret(self.token)
        register_secret(self.pfx_password)

    @property
    def cert_mode(self):
        """Как подставляется клиентский сертификат — для отчётов и логов."""
        return "pem" if self.pem_path else "pfx"

    def describe(self):
        """Строка для человека: контур и адреса, без единого секрета."""
        return ("контур %s, API %s, файлы %s, сертификат: %s"
                % (self.env, self.base_url, self.api_base_files, self.cert_mode))

    def __repr__(self):
        return ("Config(env=%r, base_url=%r, api_base_files=%r, cert_mode=%r, "
                "token=%r, ca_bundle=%r)"
                % (self.env, self.base_url, self.api_base_files, self.cert_mode,
                   MASKED, self.ca_bundle))


def _require(name):
    value = _clean(name)
    if not value:
        raise ConfigError("переменная окружения %s не задана — настрой подключение "
                          "скиллом онбординга (см. references/transport.md)" % name)
    return value


def _require_file(name):
    value = _require(name)
    if not os.path.isfile(value):
        raise ConfigError("файл из переменной окружения %s не найден: %s" % (name, value))
    return value


def get_env_config():
    """Собирает транспорт из окружения. Бросает ConfigError с именем переменной."""
    env = _clean("SBERAPI_ENV").lower() or "sandbox"
    if env not in API_HOSTS:
        raise ConfigError("SBERAPI_ENV=%s, ожидалось sandbox или prod" % env)

    token = _require("SBERAPI_ACCESS_TOKEN")
    ca_bundle = _require_file("SBERAPI_CA_BUNDLE")

    pem_path = _clean("SBERAPI_PEM_PATH") or None
    pfx_path = _clean("SBERAPI_PFX_PATH") or None
    pfx_password = _clean("SBERAPI_PFX_PASSWORD") or None
    if pem_path:
        if not os.path.isfile(pem_path):
            raise ConfigError("файл из переменной окружения SBERAPI_PEM_PATH "
                              "не найден: %s" % pem_path)
        pfx_path = None
        pfx_password = None
    elif not pfx_path:
        raise ConfigError("клиентский сертификат не задан: нужна SBERAPI_PEM_PATH "
                          "или пара SBERAPI_PFX_PATH + SBERAPI_PFX_PASSWORD "
                          "(см. references/transport.md)")
    else:
        pfx_path = _require_file("SBERAPI_PFX_PATH")
        pfx_password = _require("SBERAPI_PFX_PASSWORD")

    base_url = _clean("SBERAPI_BASE_URL").rstrip("/") or API_HOSTS[env]
    api_base_files = _clean("SBERAPI_APIFILES_BASE").rstrip("/") or APIFILES_HOSTS[env]

    return Config(base_url=base_url, token=token, ca_bundle=ca_bundle,
                  pem_path=pem_path, pfx_path=pfx_path, pfx_password=pfx_password,
                  env=env, api_base_files=api_base_files)


# --------------------------------------------------------------------------- #
# Маскирование секретов
# --------------------------------------------------------------------------- #

_PEM_RE = re.compile(r"-----BEGIN [^-]*?-----.*?-----END [^-]*?-----", re.S)
_TOKENISH_RE = re.compile(
    r"(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?:-\d+)?\b")
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)([^\s\"',;}]+)")
_AUTH_LABEL_RE = re.compile(r"(?i)access[\s_-]?token|authorization|bearer|x-authorization")

# Значение, присоединённое к метке секрета: `"accessToken":"<токен>"`,
# `accessToken not found by value =<токен>`, `Authorization: <токен>`. В отличие от
# `_TOKENISH_RE` (строка целиком) подменяется ТОЛЬКО значение после метки, поэтому
# `referenceId`, `taskId` и `X-Correlation-Id` в компактном JSON (где они стоят в
# одной строке с меткой) остаются целыми. Ограничители
# `, ; { } [ ] " ' < > = :` не дают gap'у перепрыгнуть в соседнее поле JSON.
_TOKEN_ECHO_RE = re.compile(
    r"(?xi)(?P<pre>"
    r"(?<![\w-])(?:access[\s_-]?token|authorization|client[\s_-]?secret|token)\b"
    r"[\"']?[^,;{}\[\]\"'<>=:\n]{0,60}?[=:][ \t]*)"
    r"(?P<val>(?!bearer\b|basic\b|token\b|none\b|null\b|true\b|false\b)"
    r"[^\s\"',;}\]<>]{6,})")


def _mask_echo(match):
    return match.group("pre") + MASKED


def _secret_values():
    """Значения секретов, которые нельзя показывать даже по частям.

    Объединение реестра (`register_secret`, то есть все когда-либо собранные `Config`)
    и текущих переменных окружения — на случай, токен сменили, а `Config` ещё не
    пересобрали, или наоборот. Длинные значения подставляются первыми, чтобы короткое
    не оставило «хвост» от длинного.
    """
    values = set(_SECRETS)
    for name in ("SBERAPI_ACCESS_TOKEN", "SBERAPI_PFX_PASSWORD"):
        value = _clean(name)
        if len(value) >= _MIN_SECRET_LEN:
            values.add(value)
    return sorted(values, key=len, reverse=True)


def _mask_deterministic(text):
    """Маска без эвристики «вся строка»: только PEM, точные секреты, значения по меткам.

    Это слой, который безопасно применять к чужим данным (телам ответов, заголовкам):
    он ничего не вырезает «на глазок», поэтому идентификаторы (`referenceId`, `taskId`,
    `internalErrorCode`) и пользовательские поля выживают, а секреты уходят. Порядок
    важен: `Bearer` обрабатывается раньше, иначе `_TOKEN_ECHO_RE` принял бы само слово
    `Bearer` за значение метки `Authorization`.
    """
    text = _PEM_RE.sub(MASKED, text)
    for secret in _secret_values():
        text = text.replace(secret, MASKED)
    text = _BEARER_RE.sub(lambda m: m.group(1) + MASKED, text)
    return _TOKEN_ECHO_RE.sub(_mask_echo, text)


def _mask_string(text):
    """Маска произвольного текста: детерминированный слой плюс эвристика по UUID.

    `_TOKENISH_RE` (любой UUID-подобный токен в строке, где упомянут `accessToken`,
    `authorization` или `bearer`) остаётся только здесь — для свободных текстов и
    `parse_notice`, где формат значения неизвестен и лучше потерять UUID, чем токен.
    На границу транспорта (`_mask_error_body`, `_mask_headers`) он не распространяется:
    в компактном JSON такая строка содержит ещё и `referenceId`, который поддержка
    просит целиком (references/oshibki.md).
    """
    text = _mask_deterministic(text)
    lines = []
    for line in text.splitlines(True):
        if _AUTH_LABEL_RE.search(line):
            line = _TOKENISH_RE.sub(MASKED, line)
        lines.append(line)
    return "".join(lines)


def mask(value):
    """Убирает токен (и содержимое сертификатов) из строки, bytes или структуры.

    Рекурсивно обходит dict/list/tuple, сохраняя форму структуры; скаляры
    (числа, None, bool) возвращает как есть.
    """
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, bytes):
        return _mask_string(value.decode("utf-8", "replace"))
    if isinstance(value, str):
        return _mask_string(value)
    if isinstance(value, dict):
        return dict((mask(key), mask(item)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return type(value)(mask(item) for item in value)
    return _mask_string(str(value))


# --------------------------------------------------------------------------- #
# Разбор блока ошибки Notice / WorkflowFault
# --------------------------------------------------------------------------- #

def parse_notice(body, details=False):
    """Разбирает тело ошибки банка в {cause, message, referenceId}.

    Принимает bytes/str/None/dict. Тело, не похожее на JSON, не роняет разбор:
    `cause` пустой, в `message` идёт замашенный фрагмент ответа. Все строки
    проходят через `mask` — банк печатает токен в тексте 401.

    `details=True` добавляет `internalErrorCode`, `checks`, `fieldNames`, если они
    были в ответе (нужны для диалога с техподдержкой Банка).
    """
    data = body
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data).decode("utf-8", "replace")
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return {"cause": "", "message": "", "referenceId": ""}
        try:
            data = json.loads(text)
        except ValueError:
            return {"cause": "",
                    "message": mask(text[:BODY_ERROR_SNIPPET]),
                    "referenceId": ""}
    if data is None:
        return {"cause": "", "message": "", "referenceId": ""}
    if not isinstance(data, dict):
        return {"cause": "",
                "message": mask(json.dumps(data, ensure_ascii=False)[:BODY_ERROR_SNIPPET]),
                "referenceId": ""}

    notice = {}
    for field in NOTICE_FIELDS:
        value = data.get(field, "")
        notice[field] = mask(value) if isinstance(value, str) else value
    if details:
        for field in ("internalErrorCode", "error_code", "checks", "fieldNames"):
            if field in data:
                notice[field] = mask(data[field])
    return notice


# --------------------------------------------------------------------------- #
# Клиентский сертификат
# --------------------------------------------------------------------------- #

def materialize_pem(pfx_path, password, prefix="sberapi-"):
    """Распаковывает .p12 во временный PEM (ключ + сертификат), права 600.

    `ssl.SSLContext.load_cert_chain` читает PEM, поэтому контейнер раскрывается
    через `openssl`. Пароль передаётся дочернему процессу переменной окружения
    (`-passin env:...`), а не аргументом командной строки — в списке процессов он
    не светится. Вызвавшая сторона ОБЯЗАНА удалить файл (см. `open_client_pem`).
    Без `openssl` — ConfigError с подсказкой про готовый PEM.

    Временный файл удаляется при ЛЮБОМ неудачном выходе из функции, включая
    исключения, которые здесь не разбираются (`KeyboardInterrupt`, `MemoryError`,
    ошибка в самом коде): расшифрованный ключ не остаётся на диске. Права 600
    возвращаются только на успешном выходе — при неудаче файл уже удалён.
    """
    if shutil.which("openssl") is None:
        raise ConfigError(
            "openssl не найден в PATH, открыть контейнер %s нечем: задай готовый "
            "SBERAPI_PEM_PATH (ключ + сертификат одним файлом) либо установи openssl"
            % pfx_path)
    fd, pem_path = tempfile.mkstemp(prefix=prefix, suffix=".pem")
    os.close(fd)
    _restrict(pem_path)
    child_env = dict(os.environ)
    child_env["SBERAPI_PEM_PASSPHRASE"] = password or ""
    command = [
        "openssl", "pkcs12",
        "-in", pfx_path,
        "-passin", "env:SBERAPI_PEM_PASSPHRASE",
        "-clcerts", "-nodes",
        "-out", pem_path,
    ]
    delivered = False
    try:
        try:
            result = subprocess.run(command, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, env=child_env)
        except OSError as error:
            raise ConfigError("не удалось запустить openssl для %s: %s"
                              % (pfx_path, mask(error)))
        if result.returncode != 0:
            detail = (result.stderr or b"").decode("utf-8", "replace").strip()
            raise ConfigError("не удалось открыть контейнер %s: %s"
                              % (pfx_path,
                                 mask(detail) or "openssl вернул %s" % result.returncode))
        delivered = True
    finally:
        if delivered:
            # openssl перезаписывает файл с правами по умолчанию — 600 возвращаем после
            # раскрытия (на Windows POSIX-биты условны, падать на них не будем).
            _restrict(pem_path)
        else:
            _remove(pem_path)
    return pem_path


def _restrict(path):
    """600 на файл с ключом; там, где права не поддерживаются, просто не мешает."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def open_client_pem(config):
    """Возвращает (путь к PEM, признак временности). Временный файл — 600, наружу не печатается."""
    if config.pem_path:
        return config.pem_path, False
    if not config.pfx_path:
        raise ConfigError("клиентский сертификат не настроен: нужна SBERAPI_PEM_PATH "
                          "или пара SBERAPI_PFX_PATH + SBERAPI_PFX_PASSWORD")
    return materialize_pem(config.pfx_path, config.pfx_password), True


def close_client_pem(pem_path, is_temp):
    """Удаляет временный PEM, подготовленный `materialize_pem`."""
    if is_temp:
        _remove(pem_path)


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def make_ssl_context(config):
    """mTLS-контекст: цепочка доверия из CA-пучка + клиентский сертификат.

    Временный PEM удаляется сразу после загрузки ключа в контекст — на диске
    расшифрованного ключа не остаётся.
    """
    context = ssl.create_default_context(cafile=config.ca_bundle or None)
    pem_path, is_temp = open_client_pem(config)
    try:
        context.load_cert_chain(pem_path)
    finally:
        close_client_pem(pem_path, is_temp)
    return context


# --------------------------------------------------------------------------- #
# Запрос
# --------------------------------------------------------------------------- #

def _join_url(base, path, query):
    if path.startswith("http://") or path.startswith("https://"):
        url = path
    else:
        base = (base or "").rstrip("/")
        url = base + (path if path.startswith("/") else "/" + path)
    pairs = _query_pairs(query)
    if pairs:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(pairs)
    return url


def _query_pairs(query):
    if not query:
        return []
    if isinstance(query, dict):
        query = list(query.items())
    pairs = []
    for key, value in query:
        if value is None:
            continue
        if isinstance(value, bool):
            pairs.append((key, "true" if value else "false"))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if item is None:
                    continue
                pairs.append((key, "true" if item is True else "false" if item is False else item))
        else:
            pairs.append((key, value))
    return pairs


def _auth_header(config):
    token = config.token or ""
    if token.lower().startswith("bearer "):
        return token
    return "Bearer " + token


def _build_headers(config, headers, has_body):
    prepared = {
        "Accept": "application/json",
        "Authorization": _auth_header(config),
    }
    if has_body:
        prepared["Content-Type"] = "application/json"
    for key, value in (headers or {}).items():
        if value is None:
            prepared.pop(key, None)
        else:
            prepared[key] = value
    return prepared


def _encode_body(json_body, body):
    if json_body is not None:
        return json.dumps(json_body, ensure_ascii=False).encode("utf-8")
    if body is None:
        return None
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    if isinstance(body, str):
        return body.encode("utf-8")
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _urllib_opener(config, context):
    """Боевой транспорт: HTTPS с клиентским сертификатом.

    Открыатель собирается один раз на конфигурацию и переиспользует TLS-сессии.
    HTTPError (4xx/5xx) превращается в обычный ответ — решение о повторе принимает
    вызывающий код, а не urllib.
    """
    https = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))

    def opener(method, url, body, headers, timeout):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            response = https.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers.items()), error.read()
        try:
            return response.status, dict(response.headers.items()), response.read()
        finally:
            response.close()
    return opener


def _retry_sleep(attempt):
    """Пауза перед повтором read-only: 1 с, затем 2 с (лимит банка ≤5 rps)."""
    time.sleep(min(2 ** (attempt - 1), 4))


def _mask_error_body(raw):
    """Маскирует тело ошибки на границе транспорта, сохраняя контракт `bytes`.

    Применяется `_mask_deterministic` (PEM + точные значения секретов реестра +
    значения после меток `accessToken`/`Authorization`/`Bearer`), а НЕ эвристика
    «всю строку»: тело 401 приходит одной строкой, и на ней же живут `referenceId`
    (артефакт обращения в поддержку) и `taskId` (ручка поллинга). Тип возвращается
    исходный (`bytes` → `bytes`, `str` → `str`), иначе копии в доменных скиллах
    перестают разбирать JSON и печатают `b'...'`.

    Бинарное тело (gzip 5xx, кусок PDF/QR), которое не декодируется как UTF-8,
    обрабатывается БЕЗ `errors="replace"`: иначе маскирование испортило бы байты, а
    скилл сохранил бы нечитаемый файл. Вместо декодирования с потерями берём обратимое
    представление latin-1 (каждый байт ↔ один символ, обратно — те же байты) и
    дополнительно вырезаем секрет на уровне байтов его UTF-8-представления
    (кириллический пароль контейнера).
    """
    if raw is None or raw == b"" or raw == "":
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
        try:
            return _mask_deterministic(raw.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:
            pass
        masked = _mask_deterministic(raw.decode("latin-1")).encode("latin-1")
        for secret in _secret_values():
            needle = secret.encode("utf-8", "replace")
            if needle and needle in masked:
                masked = masked.replace(needle, MASKED.encode("ascii"))
        return masked
    if isinstance(raw, str):
        return _mask_deterministic(raw)
    return mask(raw)


def _mask_header_value(value):
    """Маска одного значения заголовка ответа (списки и кортежи — поэлементно)."""
    if isinstance(value, str):
        return _mask_deterministic(value)
    if isinstance(value, (bytes, bytearray)):
        return _mask_error_body(value)
    if isinstance(value, (list, tuple)):
        return type(value)(_mask_header_value(item) for item in value)
    return value


def _mask_headers(headers):
    """Значения заголовков ответа замашиваются на той же границе, что и тело ошибки.

    Инфраструктура Сбера отдаёт эхо токена в `WWW-Authenticate` и в своих `X-*-Token`,
    причём и на 2xx; `transport.md` обещает, что вывод `request` безопасен целиком.
    Имена заголовков не меняются, значения — только детерминированный слой, поэтому
    `X-Correlation-Id` с UUID остаётся целым.
    """
    if not isinstance(headers, dict):
        return headers
    return dict((name, _mask_header_value(value)) for name, value in headers.items())


def request(method, path, *, query=None, json_body=None, headers=None, base=None,
            timeout=DEFAULT_TIMEOUT, retries=1, opener=None, config=None, body=None):
    """Один вызов к Sber API. Возвращает (status:int, headers:dict, body:bytes).

    Аргументы:
        method, path   — HTTP-метод и путь (`/fintech/api/v1/...`) или полный URL.
        query          — dict или список пар; значения list дают повторяемый параметр,
                         None отбрасывается, bool уходит как `true`/`false`.
        json_body      — объект для JSON-тела (`ensure_ascii=False`, кириллица verbatim).
        body           — сырое тело (bytes/str), когда JSON не нужен.
        headers        — заголовки поверх дефолтных; то же имя здесь переопределяет
                         дефолт, `None` снимает заголовок вовсе.
        base           — переопределение хоста (например `config.api_base_files`
                         для скачивания файла с отдельного адреса).
        timeout        — секунды на операцию.
        retries        — число повторов при СЕТЕВОМ сбое, только для GET/HEAD.
        opener         — инъекция транспорта (тесты). В проде — None, работает urllib+mTLS.
        config         — готовый `Config`; по умолчанию читается окружение.

    Ответ 4xx/5xx возвращается как есть, повторам не подлежит; его тело предварительно
    проходит детерминированную маску (`_mask_error_body`) — банк печатает токен в тексте
    401, так что `print(status, body)` в доменном скилле безопасен, а `referenceId` и
    `taskId` в этом же теле остаются целыми (их спрашивает поддержка). Заголовки ответа
    замашиваются тем же слоем всегда (2xx тоже): эхо токена приходит в `WWW-Authenticate`
    и `X-*-Token`, имена заголовков не меняются. Тело успешного ответа не меняется: скилл
    обязан показать данные пользователя полностью. Сетевой сбой после исчерпания повторов —
    `TransportError` с замашенным текстом.
    """
    if config is None and opener is None:
        config = get_env_config()
    elif config is None:
        config = _bare_config()

    url = _join_url(base or config.base_url, path, query)
    payload = _encode_body(json_body, body)
    prepared = _build_headers(config, headers, payload is not None)
    if opener is None:
        opener = _urllib_opener(config, make_ssl_context(config))

    attempts = 1 + max(int(retries or 0), 0) if method.upper() in RETRYABLE_METHODS else 1
    last_error = None
    for attempt in range(attempts):
        try:
            status, response_headers, response_body = opener(
                method.upper(), url, payload, prepared, timeout)
        except TransportError:
            raise
        except Exception as error:  # OSError, URLError, ssl.SSLError — сетевой уровень
            last_error = error
            if attempt + 1 < attempts:
                _retry_sleep(attempt + 1)
                continue
            raise TransportError("нет ответа от Sber API (%s %s): %s"
                                 % (method.upper(), url, mask(_text(error))))
        status = int(status)
        response_headers = _mask_headers(response_headers)
        if status >= 400:
            response_body = _mask_error_body(response_body)
        return status, response_headers, response_body
    raise TransportError("нет ответа от Sber API (%s %s): %s"
                         % (method.upper(), url, mask(_text(last_error))))


def _bare_config():
    """Config для тестового транспорта, когда боевое окружение не настроено."""
    return Config(base_url=_clean("SBERAPI_BASE_URL").rstrip("/")
                  or API_HOSTS.get(_clean("SBERAPI_ENV").lower() or "sandbox",
                                   API_HOSTS["sandbox"]),
                  token=_clean("SBERAPI_ACCESS_TOKEN"),
                  ca_bundle="",
                  api_base_files=_clean("SBERAPI_APIFILES_BASE").rstrip("/") or None)


def _text(value):
    if isinstance(value, BaseException):
        return str(value) or value.__class__.__name__
    return str(value)


def error_hint(status, notice, scope=None):
    """Короткая подсказка «что сказать человеку» по коду и Notice (references/oshibki.md)."""
    cause = (notice or {}).get("cause") or ""
    if status == 401:
        return "токен не принят — обнови его по схеме скилла подключения; значение токена не показывай"
    if status == 403:
        if cause == "ACTION_ACCESS_EXCEPTION":
            return ("в scope ссылки авторизации нет операции %s — нужна повторная авторизация "
                    "с расширенным набором" % (scope or cause))
        return "доступ к ресурсу запрещён — проверь согласие пользователя и выбранный счёт"
    if status == 429:
        return "превышен лимит запросов (≤5 rps) — снизь частоту повторов и повтори позже"
    if status in (500, 502, 503):
        return "сторона банка: повтори один раз, при повторе — `referenceId` в поддержку"
    if status == 404:
        return "не найдено — сверь путь и идентификатор с ответом предыдущего шага"
    return "разбери `cause`, `message` и `checks[]` дословно (references/oshibki.md)"


def _force_utf8():
    """Русский текст вывода не должен превращаться в «????» при работе через pipe."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv=None):
    """`python sber_http.py check` — диагностика транспорта, ничего не отправляет в банк."""
    _force_utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else "check"
    if command not in ("check", "--help", "-h"):
        sys.stderr.write("неизвестная команда: %s (доступна только check)\n" % command)
        return 2
    try:
        config = get_env_config()
    except ConfigError as error:
        sys.stderr.write("Транспорт не настроен: %s\n" % mask(str(error)))
        return 2
    print(config.describe())
    pem_path, is_temp = None, False
    try:
        pem_path, is_temp = open_client_pem(config)
        print("клиентский сертификат читается: PEM %s" % ("подготовлен временным файлом"
                                                          if is_temp else "взят из SBERAPI_PEM_PATH"))
    except ConfigError as error:
        sys.stderr.write("Клиентский сертификат открыть не удалось: %s\n" % mask(str(error)))
        return 3
    finally:
        close_client_pem(pem_path, is_temp)
    print("CA-пучок: %s" % config.ca_bundle)
    print("В сеть не ходили — проверка только окружения и файлов.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
