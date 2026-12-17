# Транспорт: как скрипты скиллов ходят в Sber API

Скрипты коллекции делают REST-вызов **напрямую** к контуру Sber API по HTTPS с
клиентским сертификатом (mTLS) и Bearer-токеном пользователя. Никаких своих
прокси, второй авторизации и отдельных конфигов: весь транспорт берётся из
переменных окружения, которые уже настроил скилл онбординга
([sber-api-mcp-onboarding](https://github.com/ScriptingGuyRU/sberApi-onbording)).

Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/overview.md
(адреса запросов — в блоке «Адрес запроса» каждой карточки метода).

## Переменные окружения

| Переменная | Обязательна | Назначение |
|---|---|---|
| `SBERAPI_ENV` | нет (по умолчанию `sandbox`) | контур: `sandbox` или `prod`; по ней выбираются оба хоста |
| `SBERAPI_ACCESS_TOKEN` | да | Bearer-токен пользователя СберБизнес. Только из окружения: не аргумент командной строки, не печать, не лог |
| `SBERAPI_CA_BUNDLE` | да | файл цепочки доверенных корней (Сбера/Минцифры) одним PEM-файлом — для проверки серверной стороны |
| `SBERAPI_PFX_PATH` |¹ | клиентский сертификат в контейнере PKCS#12 (`.p12`/`.pfx`) |
| `SBERAPI_PFX_PASSWORD` |¹ | пароль к контейнеру |
| `SBERAPI_PEM_PATH` |¹ | готовый PEM «ключ + сертификат» одним файлом — альтернатива пары PFX+пароль |
| `SBERAPI_BASE_URL` | нет | переопределение хоста API (прогоны на ифт-стенде, свой шлюз) |
| `SBERAPI_APIFILES_BASE` | нет | переопределение хоста скачивания файлов (по умолчанию — отдельный хост `apifiles`, см. ниже) |

¹ Клиентский сертификат задаётся **одним** из двух способов: либо `SBERAPI_PEM_PATH`,
либо пара `SBERAPI_PFX_PATH` + `SBERAPI_PFX_PASSWORD`. Если задан PEM, пара PFX
игнорируется. Без клиентского сертификата банк соединение не принимает.

Нет переменных → скрипт падает с `ConfigError`, в котором названа отсутствующая
переменная. Правильная реакция агента: «сначала настрой подключение скиллом
онбординга», а не просить клиента вставить токен в чат.

## Хосты по контурам

| Что | sandbox | prod |
|---|---|---|
| API (`/fintech/api/...`) | `https://fintech-test.sberbank.ru:9443` | `https://fintech.sberbank.ru:9443` |
| Скачивание файлов (`/MultiaccountStatements/...`) | `https://apifiles-test.sberbank.ru:9444` | `https://apifiles.sberbank.ru:9443` |

Хост скачивания файлов — **отдельный адрес с тем же клиентским сертификатом**:
печатная форма выписки отдаётся не с API-хоста. Если он недоступен (на ифт-стенде
не проверен), цепочка обрывается на последнем шаге — тогда помогает откат на
печатную форму одной операции (`GET /fintech/api/v2/statement/transactionId/print`,
файл приходит полем `file` в base64 прямо в ответе, отдельный хост не нужен).

## Прогон на ифт-стенде

Стенд отличается от песочницы составом доступных scope-сервисов, поэтому хост
задают явно, а не через `SBERAPI_ENV`:

```bat
set SBERAPI_BASE_URL=https://iftfintech.testsbi.sberbank.ru:9443
```

```bash
export SBERAPI_BASE_URL=https://iftfintech.testsbi.sberbank.ru:9443
```

`SBERAPI_APIFILES_BASE` на ифте выставляют отдельно, если скачивание вообще
доступно; если нет — в `references/chains.md` доменного скилла фиксируется
fallback-ветка, а не «работает само».

## Хелпер `scripts/sber_http.py`

Один файл на все скиллы (лежит копией в каждом — скиллы самодостаточны).
Python 3.8+, только стандартная библиотека.

| Что | Как |
|---|---|
| Собрать транспорт | `cfg = get_env_config()` → `Config` с полями `base_url`, `api_base_files`, `token`, `ca_bundle`, `pem_path`, `pfx_path`, `pfx_password`, `env`. Нет настройки → `ConfigError` с именем переменной. `repr(cfg)` токена не содержит |
| Один вызов | `status, headers, body = request(method, path, query=…, json_body=…, headers=…, base=…, timeout=30, retries=1, config=cfg)` |
| Скачивание с другого хоста | `request("GET", "/MultiaccountStatements/v1/statement/download/<fileId>", base=cfg.api_base_files)` → `body` это `bytes` |
| Разбор ошибки | `notice = parse_notice(body)` → `{cause, message, referenceId}` (всё замашено); `details=True` добавляет `internalErrorCode`/`checks` |
| Mask при выводе | `mask(текст или структура)` — рекурсивно вырезает значение токена, пароль контейнера и PEM-блоки; `register_secret(value)` дописывает секрет в общий реестр (`Config` делает это сам) |
| Диагностика | `python scripts/sber_http.py check` — проверяет окружение и файлы, в сеть не ходит. Коды: `0` ок, `2` транспорт не настроен, `3` сертификат не открывается |
| Тесты без сети | `request(..., opener=мок)` — мок получает `(method, url, body, headers, timeout)` и возвращает `(status, headers, body)`. С `opener=` сертификат не читается |

Поведение, на которое опираются все скиллы:

- **4xx/5xx не повторяются никогда.** Повтор пишущего запроса — это второй платёж.
  Ответ возвращается как есть, решает вызывающий код.
- **Тело ответа с `status >= 400` замашивается здесь же, на границе транспорта**
  (контракт `bytes` сохраняется): `print(status, body)` в доменном скилле безопасен,
  отдельного `safe_error_body()` нет. Маскируются секреты всех когда-либо собранных
  `Config`, а не только текущий `SBERAPI_ACCESS_TOKEN`, — устаревший после ротации
  токен или токен другого контура эхом из `message` не уходит. Тело успешного ответа
  не изменяется.
- Повтор (`retries`, по умолчанию 1) — только сетевой сбой (таймаут, сброс
  соединения) и только для `GET`/`HEAD`, с паузой 1 с, затем 2 с.
- Заголовки по умолчанию: `Accept: application/json`, `Authorization: Bearer <токен>`,
  `Content-Type: application/json` при теле. Своим `headers=` можно переопределить
  любой (например добавить обязательный `X-Rq-Uid`) или снять заголовок значением `None`.
  Часть методов fintech-REST ожидает токен в `Authorization` без схемы `Bearer` — если
  пришёл 401/`235.1-1000` при заведомо свежем токене, повтори с
  `headers={"Authorization": cfg.token}`.
- `json_body` сериализуется с `ensure_ascii=False` — кириллица в поле `purpose`
  доходит до банка без `\uXXXX`.
- `.p12` распаковывается во **временный** PEM (права 600), который удаляется сразу
  после загрузки ключа в SSL-контекст. Внешний `openssl` не обязателен, если задан
  `SBERAPI_PEM_PATH`; без openssl и без PEM — `ConfigError` с этой подсказкой.

## Лимиты и сроки, которые нельзя игнорировать

- Поллинги — не чаще **≤5 запросов/с** (интервал ≥1 с; дельта по умолчанию 3 с).
  Группа методов выписки — до 5 TPS. `429 TOO_MANY_REQUESTS` = чаще, чем можно.
- Ссылка `url` из задачи на скачивание живёт **24 ч** — качать сразу, а не
  «покажу ссылку потом».
- Ссылка на печатную форму счёта (`paymentInvoice.link.link`) живёт `lifeTime`
  в единицах `lifeTimeUnit` — тоже сразу.
- `qrCodeLink`/`qrCodeData` из `qr-confirm` ограничены `timeToLiveTotal`/`timeToLiveLeft`.
- Статусы задач протухают: `EXPIRED`, `OUTDATED`, `SPOILED` — это не «ошибка
  банка», а «создай задачу заново».

## Если у агента нет shell/Python (чат-клиент)

Скрипт не выполнится. Тогда транспорт остаётся тем же, но шаги отдаются человеку —
в виде команд, где токен подставляется переменной окружения, а не самим значением:

```bash
curl -sS --fail-with-body \
  --cert-type P12 --cert "$SBERAPI_PFX_PATH:$SBERAPI_PFX_PASSWORD" \
  --cacert "$SBERAPI_CA_BUNDLE" \
  -H "Authorization: Bearer $SBERAPI_ACCESS_TOKEN" \
  "$SBERAPI_BASE_URL/fintech/api/v1/statement/print?accountNumber=<счёт>&statementDate=<ГГГГ-ММ-ДД>&format[]=PDF"
```

Старые `curl` (до 7.71) не читают PKCS#12 — сначала распаковать:

```bash
openssl pkcs12 -in "$SBERAPI_PFX_PATH" -passin env:SBERAPI_PFX_PASSWORD \
  -clcerts -nodes -out /tmp/sberapi-client.pem && chmod 600 /tmp/sberapi-client.pem
# дальше curl --cert /tmp/sberapi-client.pem … ; файл удалить сразу после прогонов
```

Что сказать человеку вместе с командами: какой шаг за каким идёт (см.
`chains.md` доменного скилла), в каком хосте каждый шаг, и что ссылка на
скачивание протухает через 24 ч, а QR — по `timeToLiveLeft`.
