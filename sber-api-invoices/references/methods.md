# Методы домена «счета на оплату» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, scope, лимиты и
фикстуры (публичная раздача). В шапке каждой карточки — официальный `.md`-источник:
он отдаёт полные схемы (обычная HTML-страница сворачивает «Адрес запроса»).
Сквозной идентификатор цепочки — `paymentInvoiceId` (UUID): его даёт создающий метод,
по нему читают счёт, ссылку и статус.

---

## MCP: сервер «Счет на оплату» (`business-payments/mcp`)
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-payment-invoice.md
- URL: `https://fintech-test.sberbank.ru:9443/fintech/api/business-payments/mcp`
  (песочница), `https://fintech.sberbank.ru:9443/fintech/api/business-payments/mcp`
  (промышленный контур).
- Scope ссылки авторизации: `MCP_COMMON` + `BILL_INVOICE`.
  `403 ACTION_ACCESS_EXCEPTION` = сервиса `BILL_INVOICE` в scope нет → повторная
  авторизация с расширенным набором.

### `invoice.create` — создание счёта на оплату (запись)
Обязательные корневые поля: `payeeRequisites`, `issueDate`, `services`,
`totalAmount`, `currency`, `payerRequisites`. Опционально: `payDate`, `ground`,
`comment`, `email`, `sendEmail`, `sendSms`, `phoneNumber`, `totalVatAmount`.

- `payeeRequisites` — обязательно `account` (`^[0-9]{20}$`), `bic` (`^[0-9]{9}$`);
  опционально `bankAccount` (`^[0-9]{20}$`).
- `issueDate` / `payDate` — string, формат `date-time` (ISO 8601).
- `ground`, `comment` — string, `minLength 1`.
- `services[]` — массив, `minItems 1`. В элементе обязательны `name`, `quantity`,
  `price`, `amount`, `unit`:
  - `name` — string, `minLength 1` (не пустая);
  - `quantity` — number, `exclusiveMinimum 0`;
  - `price` — number, `minimum 0`, `multipleOf 0.01`;
  - `amount` — number, `minimum 0`, `multipleOf 0.01`, **равно `quantity * price`**;
  - `vatAmount` — number, `minimum 0`, `multipleOf 0.01`;
  - `vat` — number, enum `0`, `5`, `7`, `10`, `20`, `22` (ставка %);
  - `unit` — объект, обязательны `code`, `name`: `code` — integer **0–99999, код ОКЕИ**
    (см. блокнер ниже), `name` — string `minLength 1` (условное наименование, напр.
    `шт.`), `description` — string (полное наименование, опционально).
- `totalAmount` — number, `minimum 0`, `multipleOf 0.01`, **равен Σ `services[].amount`**
  (полная сумма без учёта НДС).
- `totalVatAmount` — number, `minimum 0`, `multipleOf 0.01`, **равен Σ
  `services[].vatAmount`**. При «НДС нет» — `0` или поле отсутствует; при всех
  `vat: 0` он больше нуля быть не может — самопроверка обязана это поймать до отправки.
- `currency` — string, `^[A-Z]{3}$` (ISO 4217, напр. `RUB`).
- `payerRequisites` — обязательно `type`, enum `PHYSICAL_PERSON`, `LEGAL_ENTITY`,
  `ENTREPRENEUR`. По типам:
  - `LEGAL_ENTITY` — обязательны `legalName`, `inn` (`^[0-9]{10}$`), `kpp`
    (`^[0-9]{9}$`);
  - `ENTREPRENEUR` — обязательны `legalName`, `inn` (`^[0-9]{12}$`);
  - `PHYSICAL_PERSON` — обязательны `lastName`, `firstName`; `inn` опционален, но если
    передан — `^[0-9]{12}$`; `middleName` — опционально;
  - общие поля: `account` (`^[0-9]+$`), `bankAccount` (`^[0-9]+$`), `legalName`
    (`minLength 1`), `inn` (`^(?:[0-9]{10}|[0-9]{12})$`), `kpp` (`^[0-9]{9}$`),
    `lastName`/`firstName`/`middleName` (`minLength 1`).
- `email` — string, `maxLength 1000`, pattern
  `^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:\s*,\s*[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}){0,2}$`
  — **до 3 адресов через запятую**. Условно обязателен: при `sendEmail=true` без `email`
  документ не пройдёт; если `email` указан — `sendEmail` обязан быть `true`.
- `sendEmail` / `sendSms` — boolean.
- `phoneNumber` — string, `^[0-9]{10,15}$` (без `+`, пробелов и скобок; пример
  `79991234567`). Условно обязателен при `sendSms=true`; если указан — `sendSms` обязан
  быть `true`.
- Это запись: только после сводки и «да» от человека (правило 3 коллекции). Ответ —
  `paymentInvoiceId` (UUID), он же приходит в заголовке `X-Request-Statistics-External-Id`
  в REST-версии метода.

### `invoice.get_details(paymentInvoiceId)` — чтение
Единственный параметр — `paymentInvoiceId` (string, format `uuid`). Возвращает
детальную форму счёта: блок ссылки на печатную форму, `bankStatus`, `uploadedDocId`,
`services[]`, `payer/payeeRequisites`, суммы (карточка REST `get-payment-invoice` ниже —
те же поля).

### `invoice.get_state(paymentInvoiceId)` — статус
`paymentInvoiceId` (string, format `uuid`) → `bankStatus` из enum
`PaymentInvoiceStatus` (таблица — в конце файла). Поллинг ≤5 запросов/с, дельта ≥3 с.
Историю «сколько счетов оплачено» метод не отдаёт: он отвечает по одному id.

---

## REST: создание счёта на оплату (autocreate-external)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/edm/payment-invoice/autocreate-external.md
- `POST /fintech/api/v1/payment-invoice`
- Scope: `BILL_INVOICE`
- Заголовки: `Authorization: Bearer <токен>` и **обязательный `X-Rq-Uid`** (string,
  format `uuid`) — сквозной корреляционный ID запроса; генерируем сами (uuid4), в
  ответе приходит эхом.
- Тело (`InvoiceAutoCreateRequest`) — те же поля и контроли, что у MCP `invoice.create`
  (см. карточку выше): обязательны `payeeRequisites{account,bic}`, `issueDate`,
  `services` (`minItems 1`), `totalAmount`, `currency`, `payerRequisites{type}`.
  В REST-схеме `payerRequisites.type` шире: `PHYSICAL_PERSON`, `LEGAL_ENTITY`,
  `ENTREPRENEUR`, `FOREIGN_LEGAL_ENTITY`, `FOREIGN_CITIZEN`; `inn` — 5–12 знаков,
  `kpp` — ровно 9.
- Ответ `201`: `paymentInvoiceId` (uuid), `docNumber`, `issueDate`, `bankStatus`
  (пример `SENT`), `bankComment` (заполняется при `bankStatus = ERROR`), `ground`,
  `comment`, `payDate`, `email`, `payerRequisites` (с `bankName`, `legalAddress`,
  `externalUuid`), `payeeRequisites`, `services[]` (в ответе позиции с `id`, `index`,
  `pricePerExemplar`, `currency`, `externalUuid`, `version`), `totalAmount`, `currency`,
  `totalVatAmount`, `costToPay` (остаток суммы оплаты), `sendSms`, `sendEmail`,
  `phoneNumber`, `externalPrintLink{link, lifeTime, lifeTimeUnit}` — **ссылка на
  печатную форму**.
- Заголовки ответа: `X-Rq-Uid` (эхо) и `X-Request-Statistics-External-Id` =
  `paymentInvoiceId` созданного счёта — его и несём дальше по цепочке.
- `link` — артефакт с TTL (`lifeTime` + `lifeTimeUnit`, пример 72 `hour`): отдать сразу,
  срок назвать вслух.
- Ошибки: `400`/`401`/`403`/`500` → `cause` из
  `VALIDATION_FAULT`, `UNAUTHORIZED`, `WORKFLOW_FAULT`, `ACTION_ACCESS_EXCEPTION`,
  `UNKNOWN_EXCEPTION`, `DATA_NOT_FOUND_EXCEPTION` + `message`, `referenceId` (uuid),
  `internalErrorCode` (пример `433.1.1000`) — дословно, через `mask`.
- Пишущий вызов: повтор после обрыва сети только со сверкой (`invoice.get_state` /
  `GET .../state` по нашему id), вслепую не повторяем — будет второй счёт.

## REST: счёт целиком (печатная форма, позиции, статус)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/edm/payment-invoice/get-payment-invoice.md
- `GET /fintech/api/v1/payment-invoice/{paymentInvoiceId}`
- Scope: `BILL_INVOICE`; параметры: `paymentInvoiceId` (path, uuid, обязателен);
  заголовки — `Authorization` и **обязательный `X-Rq-Uid`** (uuid).
- Ответ `200`: `paymentInvoice{ id, docNumber, docVersion, createDateTime,
  updateDateTime, issueDate, bankStatus, ground, comment, payDate, email,
  payerRequisites, payeeRequisites, services[], totalAmount, currency,
  totalVatAmount, costToPay, direction (`INCOMING`|`OUTGOING`), sendSms, sendEmail,
  phoneNumber, externalPrintLink{link, lifeTime, lifeTimeUnit}, uploadedDocId (uuid) }`.
- В контракте метода блок называется `externalPrintLink`, внутреннее поле блока — `link`
  (в `get-payment-invoice.md` `link` встречается только так); вариант `paymentInvoice.link`
  — сокращение из плана/спека, документацией не подтверждён (в карточках статуса блока
  ссылки нет). Читающий скрипт `scripts/invoice_link.py` понимает оба имени и не выдумывает
  третье — какое имя отдаёт стенд, фиксирует первый прогон (чек-лист `chains.md`).
  `uploadedDocId` — идентификатор загруженного документа (если счёт пришёл файлом).
- Это источник для «оплати входящий счёт»: сверяем `services[]`, `totalAmount`,
  `currency`, `payeeRequisites` и `direction` до подтверждения человеком.
- `404 DATA_NOT_FOUND_EXCEPTION` = счёта с таким id нет → «счёт не найден», сверить id
  с ответом создания (он же в `X-Request-Statistics-External-Id`), а не «ошибка банка».

## REST: только статус счёта
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/edm/payment-invoice/get-payment-invoice-status.md
- `GET /fintech/api/v1/payment-invoice/{paymentInvoiceId}/state`
- Scope: `BILL_INVOICE`; заголовок `X-Rq-Uid` (uuid) обязателен так же, как в методе выше.
- Ответ `200`: `bankStatus` (enum `PaymentInvoiceStatus`).
- Поллинг ≤5 запросов/с; финальный статус — остановка. Промежуточный ≠ оплачено.

## REST: платёж-черновик по счёту (ветка «оплати входящий счёт»)
Три варианта — **пишущие операции**: их ведёт агент после подтверждения человеком,
не скрипт (правило 10 коллекции). Создают черновик РПП по реквизитам счёта; деньги
двигаются только после подписи (СберБизнес/QR — домен платежей).

- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/create-payment-from-invoice.md
  — `POST /fintech/api/v1/payments/from-invoice`, scope `PAY_DOC_RU_INVOICE`.
  Тело `FintechInvoice` (`CommonInvoice` + `Invoice`): обязательны `externalId` (UUID,
  ≤36), `date` (`^[0-9]{4}-[0-9]{2}-[0-9]{2}$`), `amount`, `purpose` (≤210),
  `payeeAccount` (`^[0-9]{20}$`); далее `paymentNumber`, `operationCode` (`^01$`),
  `deliveryKind`, `priority` (`^[4-5]{1}$`), `urgencyCode`
  (`INTERNAL|INTERNAL_NOTIF|OFFHOURS|BESP|NORMAL`), `vat{type,rate,amount}`;
  специфика счёта: `payeeOrgIdHash` (`^[0-9a-f]{64}$`), `expirationDate`,
  `orderNumber` (≤255). Фиксированные реквизиты: сумму и получателя не меняем.
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/create-payment-from-invoice-any.md
  — `POST /fintech/api/v1/payments/from-invoice-any`, scope `PAY_DOC_RU_INVOICE_ANY`.
  Свободные реквизиты: дополнительно обязательны `payeeBankBic`, `payeeInn`,
  `payeeName`; есть `payeeKpp`, `payeeBankCorrAccount`, `creditContractNumber`,
  `isPaidByCredit`.
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/create-payment-from-invoice-budget.md
  — `POST /fintech/api/v1/payments/from-invoice-budget`, scope
  `PAY_DOC_RU_INVOICE_BUDGET`. Бюджетный платёж: обязателен `departmentalInfo`
  (`kbk`, `oktmo`, `reasonCode106`, `taxPeriod107`, `docNumber108`, `docDate109`,
  `paymentKind110`, `uip`, `drawerStatus101`) и `payerKpp` (у юрлиц — 9 знаков, не с
  двух нулей; у ИП поле не передаётся).
- Ответ `201` — объект `Payment` (`bankStatus`, `bankComment`, `externalId`,
  `amount` (фактически строкой), `purpose`, `payer*`/`payee*`, `digestSignatures[]`,
  `crucialFieldsHash`). Дальше — цепочка статусов РПП как в домене платежей:
  `CREATED`/`ACCEPTED` — черновик, исполнен только `IMPLEMENTED`.
- Получение денег по счёту — только на расчётный счёт в Сбербанке, принадлежащий
  организации (формулировка метода).
- Sandbox: произвольные реквизиты → `CREATED`; в `date` передать дату на 10 дней
  позже текущей → `CHECKERROR` (подсказка метода).

## REST: справочники (`dicts`) — и блокнер ОКЕИ
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/dicts/get-dictionary.md
  (метод) и https://developers.sber.ru/docs/ru/sber-api/specifications/dicts/dicts-overview.md
  (перечень справочников)
- `GET /fintech/api/v1/dicts?name=<идентификатор>`; ответ 200 — `{name, archive}`,
  где `archive` = zip в base64.
- Перечень раздела исчерпывается восемью справочниками: `BIC`,
  `ClearingStructure`, `Country`, `CurDict`, `MzpCardType`, `SalType`, `SwiftBic`,
  `VOCodes` — **ОКЕИ в нём нет**. Значит `services[].unit.code` взять из API негде:
  код единицы берём из данных пользователя (или из классификатора ОКЕИ, который он
  принёс), наугад не подставляем — `[БЛОКНЕР]`.

## Плати QR — вне объёма скилла
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/qr/plati-qr.md
- Отдельный OAuth-контур (не `BILL_INVOICE`), к счётам на оплату отношения не имеет:
  здесь не обслуживается.

## Статусы счёта (`bankStatus`, enum `PaymentInvoiceStatus`) — как сказать пользователю
Квалификация «промежуточный/финальный» в документации метода не задана — ниже она наша;
при сомнении показывай значение как есть.

| Значение | Как сказать |
|---|---|
| `CREATED` | «счёт создан, ещё не отправлен» — оплаты нет |
| `PENDING`, `WAITING`, `RECIPIENT_ACTION_WAITING` | «ждём действие получателя, денег нет» |
| `PARTSIGNED`, `SIGNED` | «счёт подписан (не полностью / полностью)» |
| `SENT`, `DELIVERED`, `NOT_DELIVERED` | «счёт отправлен контрагенту» / «не доставлен — проверь e-mail/SMS в карточке» |
| `RECEIPT_NOTIFICATION_WAITING` | «ждём квитанцию о приёме» |
| `CLARIFICATION_WAITING` | «получатель запросил уточнения» |
| `CANCEL_REQUEST_RECEIVED`, `CANCEL_REQUEST_SENT`, `CANCELLED` | «запрошена/отправлена отмена» / «счёт отменён» |
| `PAID`, `CONFIRMED`, `APPROVED`, `COMPLETED` | «оплачено» — назвать именно статус, вернувшийся банком |
| `EXPIRED` | «срок действия счёта истёк — перевыпусти» (пересоздать счёт, не «ошибка банка») |
| `REJECTED`, `ERROR` | «отклонён / ошибка» + `bankComment` дословно |
| `DELETED` | «счёт удалён» |
| Неизвестное значение | «банк вернул статус `<значение>`, его нет в карточке метода» |

Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/edm/payment-invoice/get-payment-invoice-status.md

## Ошибки домена (все REST-карточки)
- `Notice`/`WorkflowFault`: `cause`, `message`, `referenceId` (+ `internalErrorCode`,
  при 400 — `checks[]`/`fieldNames`). Разбирает `sber_http.parse_notice`.
- `401 UNAUTHORIZED` — банк печатает токен в `message` (`accessToken not found by value
  =…`): только через `mask`, `referenceId` сохраняем целиком (его спрашивает поддержка).
- `403 ACTION_ACCESS_EXCEPTION` — в scope нет `BILL_INVOICE` (или `PAY_DOC_RU_INVOICE*`)
  → повторная авторизация с расширенным набором.
- `400 VALIDATION_FAULT` — показать `checks[]`/`fieldNames` дословно; банк называет
  недостающее поле по одному.
- `429 TOO_MANY_REQUESTS` — поллинг чаще, чем можно (≤5/с).
- `500 UNKNOWN_EXCEPTION` / `503 UNAVAILABLE_RESOURCE_EXCEPTION` — один повтор, дальше
  `referenceId` + `internalErrorCode` в поддержку.
