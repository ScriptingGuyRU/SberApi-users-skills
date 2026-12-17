# Методы домена «выписка» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, scope, лимиты и
sandbox-фикстуры (публичная раздача). Источник каждого поля — ссылка в шапке
карточки (`.md`-версия отдаёт полные схемы). Группа методов выписки — **5 TPS**
(источник — обзор группы, карточка ниже).
Выписка доступна за **предыдущие 5 лет + текущий год** (глубже — офис банка).

Связка «номер счёта целиком»: `accountNumber` — `^[0-9]{20}$`; в чат-выводе счёт
маскируем (последние 4 цифры), если пользователь не просил реквизиты полностью.

---

## REST: обзор группы методов выписки (источник лимитов и путей)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/statement-overview.md
- Лимит группы — **5 TPS**: поллинг задач не чаще 1 раза/с (дельта по умолчанию 3 с),
  429 — снизить частоту.
- Глубина истории выписки — предыдущие 5 лет + текущий год.
- Здесь же задокументированы альтернативные пути работы с файлом задачи:
  `GET /v1/statement/tasks-for-download/{taskId}` (наряду с
  `/v1/files/tasks-for-download/{taskId}` из карточки задач) и
  `GET /v1/statement/download/{fileId}` (хост скачивания — `apifiles…`; см.
  карточки ниже). Какой путь для задач рабочий на стенде — фиксируется
  прогоном в `chains.md`.

## REST: сводка по выписке за день
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/summary.md
- `GET /fintech/api/v2/statement/summary` (песок `fintech-test.sberbank.ru:9443`, пром `fintech.sberbank.ru:9443`)
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `accountNumber` (обяз.), `statementDate` (обяз., `yyyy-MM-dd`)
- Ответ: входящий/исходящий остатки и суммарные обороты за один день по счёту.
- Ошибки: стандартный Notice (`cause`, `message`, `referenceId`); 429 = чаще, чем можно.

## REST: выписка по счёту (операции за дату, постранично)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/transactions.md
- `GET /fintech/api/v2/statement/transactions`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `accountNumber` (обяз.), `statementDate` (обяз.), `page` (обяз., integer, с 1),
  `curFormat` (необяз.; формат операции по валютному счёту, напр. `curTransfer`)
- Пагинация: в ответе контейнер `links[]` с `rel: "next"` / `"prev"` и `href`;
  следующей страницы нет — `href` с `rel:"next"` исчезает. Данных за будущую дату нет
  (`WORKFLOW_FAULT`). Внутри операции сначала плательщик, затем получатель.

## REST: инкремент за операционный день
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/statement-increment.md
- `GET /fintech/api/v2/statement/increment`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `accountNumber` (обяз.), `page` (обяз., с 1), период — `statementDate`
  **или** `lastModifyDate` (`YYYY-MM-DDThh:mm:ss[.SSS]`); `lastModifyDateTo` только
  вместе с `lastModifyDate`. `statementDate` и `lastModifyDate` в одном запросе — запрещено.
- Семантика: `statementDate` — с 00:00 текущего дня до момента запроса;
  `lastModifyDate` — с указанного момента до текущего; пара — указанный интервал.
  Паттерн: после каждого ответа сохранять время запроса и следующим шагом передавать
  его в `lastModifyDate`.

## REST: одна операция по выписке
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/transactions-id.md
- `GET /fintech/api/v2/statement/transactionId`
- Scope: `GET_STATEMENT_ACCOUNT` **и** `GET_STATEMENT_TRANSACTION`
- Query: `id` (идентификатор операции из transactions), `accountNumber`, `operationDate`
- Ответ: реквизиты операции (полная карточка платежа из выписки).

## REST: печатная форма одной операции (base64, без отдельного хоста)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/transaction-id-print.md
- `GET /fintech/api/v2/statement/transactionId/print`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `id`, `accountNumber`, `operationDate` (все об.), `format` (об., enum `PDF|EXCEL|DOCX|RTF`, дефолт `PDF`)
- Ответ 200: `{"file": "<base64>"}` (`FintechStatementPrint`) — файл прямо в теле.
- Это fallback ветка, когда хост скачивания файлов (`apifiles`) недоступен.

## REST: файл выписки в печатном формате (задача)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/statement-print.md
- `GET /fintech/api/v1/statement/print`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `accountNumber` (об.), `statementDate` (об.), `format` — **массив**
  (`format[]=PDF|RTF|EXCEL|DOCX`, дефолт `PDF`), об.; `needSign` (bool, выписка с УКЭП
  банка, подпись присоединена к файлу); `singleFile` (bool, единый многостраничный
  файл); `withAttachments` (bool; `true` или не указан — с вложениями, `false` — без).
- Ответ 200: `int64` — идентификатор задачи (например `112346493269132`), **не файл**.
- Если за день были исполненные операции — задача соберёт **архив** (сводный файл +
  доп. документы в запрошенном формате); если нет — один сводный файл.

## REST: файл выписки для экспорта (задача)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/files.md
- `GET /fintech/api/v1/statement/files`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query (параметры передавать **в порядке модели**): `accountNumber`,
  `format` (об., enum `1C|MT940|camt053`, дефолт `1C`), `statementDate` (об.),
  `encoding` (`DOS|WINDOWS|UTF8`, дефолт `WINDOWS`)
- Ответ 200: тот же цикл — `int64 taskId` → задача → скачивание.

## REST: статус задачи на скачивание
- Источники: https://developers.sber.ru/docs/ru/sber-api/specifications/files/task-for-download.md
  и https://developers.sber.ru/docs/ru/sber-api/specifications/statement/statement-task-for-download.md
  (в docs выписок второй путь — `/v1/statement/tasks-for-download/{taskId}`;
  рабочий фиксируется прогоном, см. `chains.md`)
- `GET /fintech/api/v1/files/tasks-for-download/{taskId}`
- Scope: `FILES`
- Ответ 200 (`FintechTaskForDownload`): `id` (int64), `filename` (имя файла, может быть
  `.zip`), `state` — enum `PROCESSING | ERROR | EXECUTED | EXPIRED`, `url` — ссылка на
  скачивание, живёт **24 ч**.
- Скачивать при `EXECUTED`; `EXPIRED` — не «ошибка банка», а «пересоздай задачу».

## REST: скачивание файла выписки
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/statement-download.md
  (в overview группы: `GET /v1/statement/download/{fileId}`)
- `GET {api_base_files}/MultiaccountStatements/v1/statement/download/{fileId}`,
  `fileId` = `id` задачи; `api_base_files`: песок `https://apifiles-test.sberbank.ru:9444`,
  пром `https://apifiles.sberbank.ru:9443` (override `SBERAPI_APIFILES_BASE`).
- Ответ: `application/octet-stream` — бинарный файл; формат = тот, что запрашивали.
- Тот же клиентский сертификат, другой хост; на ифт-стенде проходимость проверяется
  прогоном (`chains.md`).

## MCP: сервер statement
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-statement.md
- Scope ссылки авторизации: `MCP_COMMON` + `MCP_STATEMENT`; лимит ≤5 вызовов/с.
- `statement.get_summary(accountNumber, statementDate)` — итоги/обороты за день.
- `statement.get_rur_transactions(accountNumber, statementDate, page)` — операции;
  если пользователь страницу не указал, агент передаёт `1`; ~100 операций на страницу;
  дальше — по `links.next`.
- `statement.get_rur_increment(lastModifyDate, accountNumber, page[, lastModifyDateTo])`
  — что изменилось с момента `lastModifyDate` (ISO8601). MCP-инкремент требует
  `lastModifyDate` (в REST-версии альтернатива `statementDate`).

## Sandbox-фикстуры ошибок (печатная форма и файлы; дословно из docs)
- `accountNumber=40702810222222222221` → «Для внешнего сервиса недоступны операции
  по счету…» — `"cause": "ACCESS_EXCEPTION"`; при других параметрах тот же номер —
  «Счет с номером … не найден.» — `"cause": "WORKFLOW_FAULT"`.
- `accountNumber=40702810222222222222`, дата ранее `2025-01-02` или позже
  `2025-06-30` → «Счет не является действующим на запрошенную дату.» — `WORKFLOW_FAULT`.
- `accountNumber=40702810222222222223`, `statementDate=2025-01-01` → «Выписка по счету
  за указанную дату не найдена.» — `DATA_NOT_FOUND`.
- `accountNumber=40702810999999999999` (дата любая) → «При выполнении операции
  произошла ошибка…» — `UNAVAILABLE_RESOURCE_EXCEPTION`.
- Дата вне «5 лет + текущий год» → `WORKFLOW_FAULT`.
- `401 UNAUTHORIZED`: банк печатает токен в `message` — вывод только через `mask`.
- `403 ACTION_ACCESS_EXCEPTION` — в scope ссылки авторизации нет `GET_STATEMENT_ACCOUNT`
  (для задач — `FILES`, для операции — `GET_STATEMENT_TRANSACTION`); нужна повторная
  авторизация с расширенным scope.
