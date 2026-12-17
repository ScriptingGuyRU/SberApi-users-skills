# Методы домена «платежи» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, scope, лимиты и
sandbox-фикстуры (публичная раздача). Источник каждого поля — ссылка в шапке
карточки (`.md`-версия отдаёт полные схемы). Главный идентификатор цепочки —
`externalId` (UUID v4, генерируем мы): один UUID = один платёж.

---

## MCP: сервер payment
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-payment.md
- Scope ссылки авторизации: `MCP_COMMON` + `MCP_PAYMENT`.
- `correspondent_rur.get(searchCriteria)` — поиск рублёвых контрагентов:
  `searchCriteria` — ИНН (10 или 12 цифр), ФИО или наименование. Возвращает карточки
  контрагентов со счетами: номер счёта, БИК, корсчёт, наименование банка.
- `rur_payment.create_invoice(...)` — **создаёт черновик** РПП: обязательный
  `externalId` (UUID), `amount` > 0, `purpose`, реквизиты получателя
  (`payeeAccount`, `payeeBankBic`, `payeeBankCorrAccount`, `payeeInn`, `payeeKpp`,
  `payeeName`), опционально `creditContractNumber`. Подписывает документ человек в
  СберБизнесе — агент никогда не называет это исполненным платежом.
- `rur_payment.get_state(externalId)` — статус черновика/платежа, **≤5 запросов/сек**;
  историю платежей не отдаёт (только состояние по конкретному `externalId`).
- `rur_payment.get_credit_info` — вопросы про ВКЛ (кредитную линию): договор и
  доступная сумма. У ММБ распоряжение рассчитывается автоматически, у КСБ —
  выставляется в СберБизнесе (через него и платёж, и ВКЛ-расходование).

## MCP: контекст счетов (дубликат-карточка из client-info — самодостаточность)
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-client-info.md
  (сервер `client-info`, scope `MCP_CLIENT_INFO`)
- `accounts.get_list(accountNumbers[], status, includeBlocks)` — счета клиента.
  `status`: открытые/закрытые — **по умолчанию только открытые**; `includeBlocks` —
  принести блокировки.
- Смысл для платежей: `BLOCKED`/резервирование/картотека 2 — красный флаг ДО
  создания платёжки: деньги не уйдут или встанут в очередь. Сначала счета, потом платёж.

## REST: обзор группы методов платежей
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/payments-overview.md
- Версия группы 1.0.0; состав: создание РПП, статус, получение документа,
  счета-в-платёж (`from-invoice*` — домен `sber-api-invoices`), QR-подтверждение,
  вебхук финального статуса. РПП подписывается дайджестом (crypto-контур) —
  для агента без крипто-контура создание через REST — `[БЛОКНЕР]`, черновик делает MCP.

## REST: создание рублёвого платёжного поручения
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/create-payment.md
- `POST /fintech/api/v1/payments`
- Scope: `PAY_DOC_RU`
- Обязательные поля (`PaymentIncomingRequest`): `date`, `externalId` (UUID, ≤36),
  `amount`, `operationCode`, `priority` (`1`–`5`), `purpose` (≤210),
  `payerName`, `payerInn`, `payerAccount`, `payerBankBic`, `payerBankCorrAccount`,
  `payeeName`, `payeeBankBic`; далее по схеме `payeeInn`/`payeeKpp`/`payeeAccount`/
  `payeeBankCorrAccount`, `digestSignatures[]` (ЭП по дайджесту:
  `certificateUuid` + `base64Encoded`, `signType` `UKEP_UL`|`UNEP`),
  `departmentalInfo` (бюджетные реквизиты 101–110), `vat`, `isPaidByCredit`,
  `creditContractNumber`.
- `amount`: 0.01–1000000000000000 с ≤2 знаками; **банк фактически возвращает его
  строкой** — конвертировать явно.
- Ответ: `201` с объектом `Payment` (см. карточку получения). Рекомендация docs —
  генерировать уникальный `externalId` на каждый документ.
- Для агента это ветка с `[БЛОКНЕР]`: без дайджеста/ЭП сюда не идём, подписывает
  человек в СберБизнесе (или QR — см. карточку qr-confirm).

## REST: платёжное поручение целиком (реквизиты + статус)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/get-payment.md
- `GET /fintech/api/v1/payments/{externalId}`
- Scope: `PAY_DOC_RU`
- Ответ: полный `Payment`: `number`, `date`, `bankStatus`, `bankComment`, `amount`,
  `purpose`, `payer*`/`payee*` (name/inn/kpp/account/bankBic/bankCorrAccount),
  `digestSignatures[]`, `crucialFieldsHash`, приоритет/срочность, `operationCode`.
- Это «карточка платежа» для сверки после unknown-result и для сводки человеку.
  Истории (списка платежей) здесь нет — только документы по нашим `externalId`.

## REST: статус РПП (аналог MCP get_state, шире поля)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/get-payment-state.md
- `GET /fintech/api/v1/payments/{externalId}/state`
- Scope: `PAY_DOC_RU`; поллинг ≤5 запросов/с (дельта по умолчанию 3 с).
- Ответ: `bankStatus` (enum ниже), `bankComment` (дословно), `channelInfo`,
  `crucialFieldsHash`.
- Истории нет и здесь — это дополнение MCP `rur_payment.get_state`, а не журнал.

### Статусы РПП (`bankStatus`) — как сказать пользователю
Финальный успешный — один; всё остальное в момент разговора либо процесс, либо отказ.

| Группа | Значения | Как сказать пользователю |
|---|---|---|
| Промежуточные | `CREATED` | «черновик создан, банк ещё не проверял» |
| Промежуточные | `ACCEPTED` / `ACCEPTED_BY_ABS` | «банк принял документ в обработку» |
| Промежуточные | `SIGNED` / `PARTSIGNED` | «подписан, ждёт исполнения» / «не хватает подписи — документ не ушёл» |
| Промежуточные | `PROCESSING_RZK` / `DELIVERED_RZK` / `SENDING_TO_RZK` / `TO_PROCESSING_RZK` | «идёт бизнес-контроль, это нормально для крупного/подозрительного платежа» |
| Промежуточные | `FRAUDSENT` / `FRAUDREVIEW` / `FRAUDSMS` | «платёж на проверке фрод-мониторинга; возможно, потребуется sms-пароль в СберБизнесе» |
| Промежуточные | `FRAUDALLOW` | «фрод-контроль пройден, идёт дальше» |
| Промежуточные | `CARD2` | «денег не хватило, платёж в картотеке 2 — ждёт поступления» |
| Промежуточные | `DELAYED` | «банк приостановил обработку — читаем `bankComment`» |
| Промежуточные | `CHECKERROR` | «документ сохранён с ошибками заполнения: чиним поля из `checks[]`/`bankComment` (дословно)» |
| Промежуточные | `NOT_ACCEPTED_RZK` / `RZK_SIGN_ERROR` | «банк не принял контроль: читаем `bankComment`, создание не повторяем» |
| Промежуточные | `REQUESTED_RECALL` | «запрошен отзыв» |
| Финальный успешный | `IMPLEMENTED` | «исполнен» + дата/время из ответа |
| Финальные неуспешные | `DELETED` | «документ удалён» |
| Финальные неуспешные | `REFUSEDBYBANK` / `REFUSEDBYABS` / `REFUSED_BY_RZK` | «отклонён банком» + `bankComment` дословно |
| Финальные неуспешные | `REQUISITEERROR` | «ошибка реквизитов — проверь счёт/БИК/назначение» (`bankComment` дословно) |
| Финальные неуспешные | `INVALIDEDS` | «ЭП не прошла проверку — проблема в контуре подписи, не в реквизитах» |
| Финальные неуспешные | `FRAUDDENY` | «отклонён фрод-мониторингом» + `bankComment` |
| Финальные неуспешные | `RECALL` | «платёж отозван» |

Неизвестное значение enum — показать как есть: «банк вернул статус `<значение>`, его
нет в карточке метода». В примерах схемы встречается `PROCESSING` — в таблице
статусов метода его нет, показываем без трактовки.

Sandbox-фикстуры статуса (ответ зависит от переданного `externalId`; любое другое
значение → `IMPLEMENTED`):

| `externalId` | `bankStatus` / ответ |
|---|---|
| `c327a169-fa1d-4225-b293-e103938923ba` | `CHECKERROR` |
| `b64923fd-d561-4202-a567-c5522319a871` | `REQUISITEERROR` |
| `5b7568dc-ce32-4355-ad41-ff1b961a894c` | `INVALIDEDS` |
| `550e8400-e29b-41d4-a716-446655440000` | `ACCEPTED` |
| `3b241101-e2bb-4255-8caf-4136c566a962` | `CARD2` |
| `f47ac10b-58cc-4372-a567-0e02b2c3d479` | `CREATED` |
| `9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d` | `DELIVERED` |
| `a1b2c3d4-e5f6-7890-abcd-ef1234567890` | `RECALL` |
| `123e4567-e89b-12d3-a456-426614174000` | `PARTSIGNED` |
| `d7a8f2b9-4c3e-4a5f-8b6c-9d1e2f3a4b5c` | ошибка `WORKFLOW_FAULT` (404) |

## REST: QR на подтверждение (подпись платёжки)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/qr-confirm.md
- `POST /fintech/api/v1/payments/qr-confirm`
- Scope: `PAY_DOC_RU`. Тело: `{"externalDocIds": [...]}` — **от 1 до 5** уникальных
  значений ≤36 знаков (паттерн UUID); больше 5 платёжек одним QR подтвердить нельзя.
- Подтвердить может **только пользователь с типом подписи «Единственная подпись»**;
  статус документа тоже должен допускать подтверждение.
- Ответ 200 (`QrCodeResponse`): обязательные `operationId` (UUID запроса),
  `qrCodeLink`, `qrCodeData`, `creationDateTime`, `timeToLiveTotal`,
  `timeToLiveLeft` (секунды, пример — 300); опциональные `qrCodeMobileVersion`
  («сканируйте в СберБизнес ≥ 4.0.1») и `qrCodeImageBase64` — PNG картинки QR.
- TTL: показываем картинку сразу, `timeToLiveLeft` называем вслух; истёк —
  пересоздаём QR (это не «ошибка банка»).
- Метод создаёт операцию подтверждения — при обрыве сети НЕ повторяем вслепую,
  сверяемся `get_state` по тем же `externalId`.
- Ошибки (cause дословно): 400 `WORKFLOW_FAULT` (тип средства подписи
  OneTimePassword / неверный статус документа / превышен лимит суммы для массового
  подтверждения по QR), 401 `UNAUTHORIZED`, 403 `ACTION_ACCESS_EXCEPTION`
  («У вас недостаточно прав для совершения операции.» — тип подписи НЕ
  «Единственная подпись» или нет scope), 404 `DATA_NOT_FOUND_EXCEPTION`
  (документа с таким `externalId` нет) / `ACTION_ACCESS_EXCEPTION`,
  500 `UNKNOWN_EXCEPTION`.
- Sandbox-фикстуры (`externalDocIds` → что вернёт песок):

  | `externalDocIds` | результат |
  |---|---|
  | `739b63f1-a5b2-4150-a152-e22eb39a3386` | успешный QR |
  | `175529cd-26bc-4988-b14b-4aa1b7d81b92` | 400 `WORKFLOW_FAULT` — тип подписи OneTimePassword |
  | `998be1fd-4e89-4a3f-b7d0-a952d31a970d` | 400 `WORKFLOW_FAULT` — неверный статус документа |
  | любое другое | 404 `DATA_NOT_FOUND_EXCEPTION` — документа нет |
  | `11456ac4-22b0-4b11-889a-0cd5ccd57223`, `64ba808a-d1c9-441b-acd4-ca5411cdd6fd`, `8c033fef-a81e-47c0-9bd7-097d46a94c67` | 429 `TOO_MANY_REQUESTS` — «технические работы» |
  | `578a808a-d1c9-441b-acd4-ca5411cdd6fd` | 403 `ACTION_ACCESS_EXCEPTION` — недостаточно прав |
  | `64ba808a-d1c9-441b-acd4-ca5411cdd6fd` (одиночный) | 400 `WORKFLOW_FAULT` — операции по счёту недоступны |
  | `64ba808a-d1c9-851b-acd4-ca5423cdd6fd` | 400 `WORKFLOW_FAULT` — превышен дневной лимит суммы |
  | `f6b8595d-d081-40df-80dc-f9e044ec8f2c` | 500 `UNKNOWN_EXCEPTION` |

## REST/Webhook: уведомление о финальном статусе РПП
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/wh-payment.md
- Событие `paydocru.final_status` (для «Компаниям»; краткий вариант
  `b2b2b.paydocru.final_status` — «Платформам»/«Холдингам») приходит **только по
  финальным статусам**; промежуточные через вебхук не узнать.
- В `content`: `externalId`, `bankStatus`, `bankComment` — показываем дословно.
- Детект «подключено/нет» — по факту настроек клиента (интеграция/личный кабинет),
  не по догадке. Подключен → финал ждём из события, не поллим; но один проверочный
  `get_state` сразу после создания всё равно нужен (промежуточный вебхук не пришлёт).

## REST: контрагенты (альтернативный источник карточек)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/correspondents/get-correspondents.md
- `GET /fintech/api/v1/correspondents/rur?page=`
- Scope: `GET_CORRESPONDENTS`
- Ответ: `correspondents[]` — `name`, `inn`, `kpp`, `accountNumber`, `bankBic`,
  `bankName`, `bankCorrAcct`, `remark`, `signed` (признак «подписан») — и `_links[]`
  (`rel`/`href`) для листания страниц. Когда пользоваться: MCP-сервер payment недоступен
  (чат-клиент без MCP), или нужен постраничный обход всего списка.

## REST: справочники (альтернативный источник БИК/стран/кодов ВО)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/dicts/get-dictionary.md
- `GET /fintech/api/v1/dicts?name=<идентификатор>` — напр. `BIC`, `SwiftBic`,
  `Country`, `VOCodes`.
- Ответ 200: `{name, archive}` — `archive` это **zip в base64**; распаковать и искать
  значение (например БИК → наименование банка и корсчёт). Достаёт там, где
  `correspondent_rur.get` ничего не нашёл по новым реквизитам.

## REST: печатная форма одной операции (мини-блок «покажи платёжку»; дубликат)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/statement/transaction-id-print.md
- `GET /fintech/api/v2/statement/transactionId/print`
- Scope: `GET_STATEMENT_ACCOUNT`
- Query: `id` (идентификатор операции из выписки), `accountNumber`,
  `operationDate`, `format` (`PDF|EXCEL|DOCX|RTF`, дефолт `PDF`)
- Ответ 200: `{"file": "<base64>"}` — файл прямо в теле, отдельный хост не нужен.
- Идентификатор операции (`id`) живёт в выписке — это домен `sber-api-statement`
  (`statement.get_rur_transactions` → `id` исполненного платежа). Здесь карточка
  продублирована для самодостаточности; готового импорта из соседнего скилла нет —
  в цепочке «покажи платёжку» из ответа `GET /fintech/api/v1/payments/{externalId}`
  берём `number` (и `date`) для `operationDate`, а `id` операции — только из выписки
  по дате платежа; поля `transactionId` в ответе get-payment нет (не выдумывать).

## Ошибки домена (все REST-карточки)
- Notice/WorkflowFault: `cause`, `message`, `referenceId` (+ `checks[]`,
  `internalErrorCode` при `details`). `403 ACTION_ACCESS_EXCEPTION` = в scope нет
  `PAY_DOC_RU` (или `GET_CORRESPONDENTS`) → повторная авторизация с расширенным
  набором. `401 UNAUTHORIZED` — банк печатает токен в `message`: только через `mask`.
- `429 TOO_MANY_REQUESTS` — поллинг чаще, чем можно (лимит ≤5/с).
