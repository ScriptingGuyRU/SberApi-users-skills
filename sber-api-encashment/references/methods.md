# Методы домена «инкассация» (карточки)

Пересказ своими словами; дословно — только HTTP-метод+путь, имена/типы полей, enum
статусов, имена scope, лимиты и sandbox-фикстуры (публичная раздача). В шапке каждой
карточки — официальный `.md`-источник: он отдаёт полные схемы (HTML-страница сворачивает
«Адрес запроса» и детали).

Сквозной идентификатор — `externalId` (UUID): его даёт клиент в создающем запросе ЭлППВ,
по нему читают статус (`scripts/waybill_state.py`), детальную форму и отмену. Объект
описывается тремя разными идентификаторами — не путать: `contractId` (договор),
`ino`/`inc` (объект инкассации), `externalId` (ведомость).

---

## MCP: сервер «Инкассация» (`encashment/mcp`)
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-encashment.md
- URL: `https://fintech-test.sberbank.ru:9443/fintech/api/encashment/mcp` (песочница),
  `https://fintech.sberbank.ru:9443/fintech/api/encashment/mcp` (промышленный контур).
- Scope ссылки авторизации: `MCP_COMMON` **и** `MCP_ENCASHMENT`; операция каждого тула —
  `MCP_ENCASHMENT`. `403 ACTION_ACCESS_EXCEPTION` = сервиса нет в scope → повторная
  авторизация с расширенным набором.
- Авторизация/аутентификация по документации сервера: **TLS-сертификат** (клиентский,
  mTLS) + `Access_token` в заголовках. Отсюда следствие: из чат-/мобильного клиента,
  который клиентский сертификат не передаёт, этот сервер не поднимается — ветка
  деградации в `SKILL.md`.
- Лимит: «не рекомендуется вызывать инструмент чаще 5 раз в секунду» (для обоих тулов).
- Поля ответа сервером **не описаны** (на странице нет схем ответов) → ориентируемся на
  REST-аналоги ниже, фактические ключи фиксирует прогон (`references/chains.md`, чек-лист).
- **Расхождение, которое надо знать, а не «чинить» догадкой:** у `page` в схеме объявлен
  `type: string` при `minimum: 1` — несогласование внутри самой документации; у второго
  тула (`get_objects_list_by_contract`) опубликована **та же** входная схема, что и у
  первого, то есть `contractId` в `required`/`properties` **не заявлен**, хотя имя тула и
  примеры промптов («Список объектов инкассации по договору 7665694077109862401») требуют
  договор. Единственный документированный путь к объектам по договору — REST
  `GET /encashments/contracts/{contractId}/objects` (`contractId` обязателен, ≤50
  символов). Что принимает живой сервер — решает `tools/list` (см. карточку ниже).

### `encashment.get_contracts_list` — договоры кассово-инкассаторских услуг (чтение)
- Обязательный вход: `page` — номер страницы, минимум `1`. Пользователь страницу не
  назвал → передаём `1`, а не «все сразу».
- Опционально: `beginDateFrom`, `beginDateTo` (format `date`, пример `1985-02-28`;
  период, в котором подписан договор), `isActual` (boolean, признак действующего договора).
- Смысл: список договоров, по которым организация сдаёт наличную выручку. Дальше по нему
  идут объекты.
- Ориентир состава ответа — REST-аналог (карточка «список договоров» ниже):
  `contracts[]{contractId, contractNumber, contractDateBegin, contractDateEnd,
  contractDateSign, contractStatus, services[]{serviceName}}` + `_links[]{href, rel}`.

### `encashment.get_objects_list_by_contract` — объекты (точки) по договору (чтение)
- Обязательный вход по опубликованной схеме: только `page` (минимум `1`); опционально
  `isActual`, `beginDateFrom`, `beginDateTo`. `contractId` в схеме не заявлен (см.
  оговорку выше) — при этом REST-аналог требует его в path (`maxLength 50`), а примеры
  промптов содержат номер договора.
- Практическое правило для агента: **договор без id не передаём** — `contractId` берём из
  ответа `get_contracts_list` (`contracts[].contractId`), а не «из памяти пользователя»;
  какой параметр реально принимает сервер, сверяем по `inputSchema` в `tools/list` и
  фиксируем в `chains.md` (прогон 01).
- Ориентир состава ответа — REST-аналог: `objects[]{objectName, objectAddress,
  contracts[]{contractId, contractNumber, contractDateBegin, contractStatus,
  objectStatus, services[]{serviceName, INC, INO}}}` + `_links`.

---

## REST: список договоров инкассации
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-contracts.md
- `GET /fintech/api/v1/encashments/contracts`
- Scope: `ENCASHMENTS_REQUEST`.
- Query: `page` — integer, **обязателен**, default `1`, «номер страницы (начиная с 1)»;
  `isActual` — boolean (признак действующего договора); `beginDateFrom`, `beginDateTo` —
  `date` (`^\d{4}-\d{2}-\d{2}$`), период подписания договора.
- Ответ `200`: `contracts[]` (`minItems 1`, `maxItems 120`) с обязательными
  `contractId` (≤254), `contractNumber` (≤254), `contractDateBegin`, `services[]`
  (`minItems 1`, `maxItems 35`, элемент обязателен `serviceName` ≤55); опционально
  `contractDateEnd`, `contractDateSign`, `contractStatus` — enum `WORKS`, `CLOSED`.
  Пагинация — `_links[]{href, rel}`, `rel` = `next`/`prev` (в примере `href` —
  относительная строка запроса `?isActual=true&beginDateFrom=…&page=3`).
- Ход по страницам: только по `_links`, «покажи все» ≠ угадывать число страниц.
- Фикстуры песочницы (зависят от `page`/`isActual`): `page` 1–10 → положительный ответ;
  `isActual=true`/`false` → действующие/недействующие; `beginDateFrom` не позднее текущей +
  `beginDateTo` → договоры за период; `page=88` → «У вас недостаточно прав для совершения
  операции.» с `cause=ACTION_ACCESS_EXCEPTION`; `page=98` → «Запрос списка договоров
  инкассации доступен только по собственной организации.» с `cause=WORKFLOW_FAULT`;
  `page=500` → «При выполнении операции произошла ошибка…» с
  `cause=UNAVAILABLE_RESOURCE_EXCEPTION`; `page>10` → «Договоры не найдены.» с
  `cause=DATA_NOT_FOUND_EXCEPTION`.

## REST: список объектов по договору
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-objects-by-contract.md
- `GET /fintech/api/v1/encashments/contracts/{contractId}/objects`
- Scope: `ENCASHMENTS_REQUEST`.
- Path: `contractId` — **обязателен**, string, `maxLength 50`. Query: `isActual` — boolean;
  `page` — integer, default `1` (в этой карточке обязательность не помечена; minimum — «начиная с 1»).
- Ответ `200`: `objects[]` (`minItems 1`, `maxItems 120`), элемент обязателен полями
  `objectName` (≤254), `objectAddress` (≤4000) и `contracts[]` (`minItems 1`, `maxItems 120`);
  в элементе `contracts[]` обязательны `contractId`, `contractNumber`, `contractDateBegin`,
  `contractStatus` (enum `WORKS`, `CLOSED`), `objectStatus` (enum `WORKS`, `CLOSED`) и
  `services[]` (`minItems 1`, `maxItems 35`), где обязательны `serviceName` (≤55) и `INC`
  (≤254, «индивидуальный номер клиента»), опционально `INO` (≤254, «индивидуальный номер
  объекта (инкассации)»). Пагинация — `_links[]{href, rel}`.
- Оба enum (`contractStatus`, `objectStatus`) — `WORKS`/`CLOSED`: «действует»/«закрыт».
  Двойной статус в одном объекте (договор `WORKS`, объект `CLOSED`) — норма: точка
  закрыта при живом договоре, так и сказать.
- Фикстуры песочницы (те же, что у договоров): `page` 1–10 положительно, `isActual`
  переключает действующие/нет, `page=88` → `ACTION_ACCESS_EXCEPTION`, `page=98` →
  `WORKFLOW_FAULT` («…доступен только по собственной организации»), `page=500` →
  `UNAVAILABLE_RESOURCE_EXCEPTION`, `page>10` → «Объект не найден.» с
  `DATA_NOT_FOUND_EXCEPTION`.

## REST: объект инкассации и доступные счета (мост к ЭлППВ)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-object.md
- `GET /fintech/api/v1/encashments/object`
- Scope: `ENCASHMENTS_REQUEST`.
- Query: `ino` — **обязателен**, string `maxLength 8` («ИНО объекта инкассации»);
  `inc` — опционален, string `maxLength 254` («ИНК объекта инкассации»).
- Ответ `200` (`FintechEncashmentObject`): обязательны `objectName` (≤4000),
  `objectAddress` (≤4000), `payerBankBic` (≤9), `payerBankName` (≤4000); опционально
  `ino` (≤8), `inc` (pattern `^[0-9]{1,254}$`), `availableAccounts[]` — элемент обязателен
  полями `account` (≤20, счёт зачисления), `bic` (≤9), `bankName` (≤4000).
- Это единственный метод домена, который отдаёт **счета зачисления** и БИК/наименование
  банка вносителя — именно они потом нужны в `sumByAccounts[]` и в `payerBankBic`/
  `payerBankName` создающего
  запроса. Свободных полей в ответе нет: если `availableAccounts[]` пуст, считать
  «куда вносить» нечем.
- Фикстуры песочницы (по `ino`): `ino=3325355` → положительный ответ с одним счётом;
  `ino=3325356` → с несколькими счетами; `ino=500` → «При выполнении операции произошла
  ошибка…» (`cause=UNAVAILABLE_RESOURCE_EXCEPTION`); `ino=400` → «Найдено более одного
  объекта.» (`cause=VALIDATION_FAULT`); произвольное значение → «Объект не найден.»
  (`cause=DATA_NOT_FOUND_EXCEPTION`).

## REST: создание ЭлППВ — `[БЛОКНЕР]` для агента без крипто-контура
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/create-encashment-waybill.md
- `POST /fintech/api/v1/encashments/waybill`
- Scope: `ENCASHMENTS_REQUEST`.
- Тело (`FintechEncashmentWaybill`), **обязательные** поля по схеме метода:
  `externalId` (format `uuid`), `date` (format `date`), `digestSignatures`, `number`
  (≤100, «номер сумки»; pattern в контракте задан как буквы латиницы и кириллицы, цифры,
  `№`, `_`, `/`, `-` — в исходнике docs он экранирован `^[A-Za-zА-Яа-яЁе№0-9_\\\\/-]{1,100}$`,
  число обратных слэшей в готовом регулярке docs не расшифровано), `objectCode`
  (≤50, «код объекта (ИНК)»), `fromName` (≤2000), `payeeName` (≤2000), `payeeInn` (≤12),
  `payerBankBic` (≤9), `payerBankName` (≤160), `sumByAccounts`, `transKind` (≤2, «шифр
  документа / вид операции», пример `04`), `sourceOfIncome` (≤2000),
  `currencyNominalValues`, `inventoryCreationParameters`. Опционально `extra` (≤255).
- `digestSignatures[]` — 1–2 элемента, обязательны `base64Encoded` (подпись в base64) и
  `certificateUuid` (uuid, «идентификатор сертификата ключа проверки ЭП»).
- `sumByAccounts[]` (`minItems 1`) — элемент обязателен полями `account` (≤20), `bic` (≤9),
  `bankName` (≤160), `sumBySymbols[]` (`minItems 1`, обязательны `symbol` — кассовый символ,
  пример `02`, и `sum` — number).
- `currencyNominalValues[]` (`minItems 1`) — опись содержимого сумки: обязательны
  `currencyCode` (≤3, цифровой код валюты, пример `810`), `nominal` (number),
  `quantity` (integer), `cashType` — enum **`BANKNOTES` | `COINS`** («тип валюты»,
  банкноты/монета).
- `inventoryCreationParameters` — обязательны **`creatorPerson`** (≤200, ФИО создателя) и
  **`contactPhone`** (≤200). Поле `createDateTime` обязательно только в ответе детальной
  формы, не в запросе создания.
- **Уточнение против распространённого пересказа:** `cashType` и `sum` — НЕ поля
  `inventoryCreationParameters`. `cashType` живёт в `currencyNominalValues[]`, `sum` — в
  `sumByAccounts[].sumBySymbols[]`; набор обязательных полей `inventoryCreationParameters`
  — `creatorPerson` + `contactPhone` (схема метода).
- Дайджест (секция «Дайджест» метода): текстовый документ с перечнем и значениями полей
  запроса, предназначенный для подписания ЭП. **Порядок и количество полей дайджеста
  обязаны совпадать с примером**, иначе подписать не получится:
  `contactPhone`, `creatorPerson`, `date`, `externalId`, `fromName`, `number`,
  `objectCode`, `payeeInn`, `payeeName`, `payerBankBic`, `payerBankName`, `sourceOfIncome`,
  `transKind`, затем `TABLES` и таблицы `Table=currencyNominalValues`
  (`cashType`, `currencyCode`, `nominal`, `quantity`), `Table=sumByAccounts`
  (`account`, `bankName`, `bic`) с вложенной `Table=sumBySymbols` (`sum`, `symbol`),
  разделители `#`.
- Ответ `200` (`FintechDocState`): `externalId` (uuid), `bankComment` (пример
  «Документ в обработке»). В схеме ответа **нет** `bankStatus` — при этом sandbox-сценарии
  описывают «статус в ответе: `bankStatus: SUCCESS`/`WORKFLOW_FAULT`». Читаем то, что
  реально пришло, статус дальше берём методом `/state`, не догадываясь.
- `[БЛОКНЕР]` для скилла: `digestSignatures` требует дайджеста и подписи ЭП
  (`certificateUuid` + `base64Encoded`) — это крипто-контур интеграции (соседний скилл
  `sber-api-integration`/КЭДО), а не переменные `SBERAPI_*`. Без него создающий запрос из
  скрипта не собирается: подпись нельзя «сгенерировать на глаз».
- Фикстуры песочницы: промышленные сертификаты ЭП ставить не нужно, `certificateUuid` —
  фиксированные тестовые значения, любое другое → `WORKFLOW_FAULT`.
  `bb014b5d-8159-40be-97c1-eafeed4a8c3d` (единственная подпись),
  `d5d4f811-f4d4-4205-a70f-58f772eeab72` + `4f29c8ef-b55d-43c7-a321-f2b1303a29cd`
  (первая + вторая подпись) → `bankStatus: SUCCESS`; `base64Encoded="INVALIDEDS"` →
  `bankStatus: WORKFLOW_FAULT`; запрос **без** `digestSignatures` → неподписанная ведомость
  (черновик) — это противоречит `required` в схеме метода и фиксируется как расхождение
  документации; `externalId=bb014b5d-8159-40be-97c1-eafeed4a8c3d` →
  `UNAVAILABLE_RESOURCE_EXCEPTION`, `externalId=2dddbfbe-d24a-498f-8e43-2d70b940e95f` →
  `WORKFLOW_FAULT`.

## REST: статус ЭлППВ (источник `scripts/waybill_state.py`)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-waybill-state.md
- `GET /fintech/api/v1/encashments/waybill/{externalId}/state`
- Scope: `ENCASHMENTS_REQUEST`. Path: `externalId` (uuid) обязателен. Тела запроса нет,
  `X-Rq-Uid` методом не требуется (в контракте только `Authorization` + path-параметр).
- Ответ `200` (`FintechWaybillState`): обязателен `bankStatus`; `bankComment` —
  «банковский комментарий к статусу документа» (read-only, пример «Документ в обработке»).
- `bankStatus` и группы статусов (промежуточные/финальные) — таблица «как сказать» в конце файла.
- Поллинг: промежуточный → продолжать с дельтой ≥3 с, ≤5 запросов/с; финальный → стоп.
- Фикстуры песочницы (по `externalId`): `d6177171-664d-4440-8bbb-c5065272ec6e` →
  `CREATED`; `a2e6818e-a7e9-4c26-8010-8c7080716446` → `REJECTED_BY_CLIENT`;
  `09fa985c-858a-4c6f-b78c-b5b8ba62b720` → `COMPLETED`;
  `336ff88e-01b5-4c2a-85c5-8a427bd4fc0b` → `UNAVAILABLE_RESOURCE_EXCEPTION`; любое другое
  валидное значение → `DATA_NOT_FOUND_EXCEPTION`.

## REST: детальная форма ЭлППВ
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-waybill.md
- `GET /fintech/api/v1/encashments/waybill/{externalId}`
- Scope: `ENCASHMENTS_REQUEST`.
- Ответ `200` (`FintechEncashmentWaybillDetail`) — обязательные поля: `bankStatus`,
  `externalId`, `date`, `number`, `objectCode` (≤50, «код объекта (ИНК)»), `fromName`,
  `payeeName`, `payeeInn`, `payerBankBic`, `payerBankName`, `sumByAccounts[]`, `transKind`,
  `sourceOfIncome`, `currencyNominalValues[]`, `inventoryCreationParameters`.
  Опционально: `bankComment` (≤2000), `extra` (≤255),
  `receivingInventoryByCollectorData{receivingDateTime, collector}` (read-only — ФИО
  инкассатора и время приёма ценностей), `inventoryCancelData{cancelDateTime,
  cancelPerson}` (кто и когда запросил отмену).
- Составные поля — те же, что в запросе создания: `sumByAccounts[]{account, bic, bankName,
  sumBySymbols[]{symbol, sum}}`, `currencyNominalValues[]{currencyCode, nominal, quantity,
  cashType `BANKNOTES`|`COINS`}`, `inventoryCreationParameters{creatorPerson, contactPhone,
  createDateTime}` (в ответе `createDateTime` обязателен).
- Это источник «кто забрал сумку и когда» (`receivingInventoryByCollectorData.collector`)
  и «кто отменил» (`inventoryCancelData`) — статус-метод этих полей не отдаёт.
- Фикстуры песочницы: `d6177171-664d-4440-8bbb-c5065272ec6e` → `CREATED`;
  `8dc2e3ef-15a3-43f3-90e5-d2f71fb52dd4` → `REJECTED_BY_CLIENT`;
  `336ff88e-01b5-4c2a-85c5-8a427bd4fc0b` → `UNAVAILABLE_RESOURCE_EXCEPTION`; любое другое
  валидное значение → `DATA_NOT_FOUND_EXCEPTION`.
- Оговорка: пример `externalId` в схеме ответа (`6q1e34a-26ef-19a1-9f12-2a36dd3e3208`) — не
  hex UUID, это опечатка документации; формат объявлен `uuid`, поэтому скрипт требует
  валидный UUID и на чужое значение отвечает «аргумент неверен», а не идёт в банк.

## REST: отмена ЭлППВ (пишущая; `[ЧЕЛОВЕК]`/крипто-контур)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/cancel-encashment-waybill.md
- `POST /fintech/api/v1/encashments/waybill/cancel`
- Scope: `ENCASHMENTS_REQUEST`.
- **Доступна только до достижения статуса `RECEIVED_BY_COLLECTOR`; после присвоения этого
  статуса отмена невозможна** (дословная формулировка метода). Значит перед отменой обязана
  стоять читающая проверка статуса — `scripts/waybill_state.py <externalId>`.
- Тело (`FintechEncashmentWaybillCancel`), обязательные поля: `externalId` (uuid),
  `comment` (≤2000), `cancelPerson` (≤200, ФИО пользователя, запросившего отмену),
  `digestSignatures[]` (1–2, обязательны `base64Encoded` + `certificateUuid`).
- Дайджест отмены — три поля в фиксированном порядке: `cancelPerson`, `comment`,
  `externalId` (пример в методе). Сохранять порядок и количество обязательно.
- Ответ `200` (`FintechDocState`): `externalId` (uuid), `bankComment` (пример
  «Документ в обработке»). Отмена — не «уже отменено»: финальный `REJECTED_BY_CLIENT`
  читаем `/state`.
- Фикстуры песочницы: `certificateUuid` — только фиксированные тестовые
  (`bb014b5d-8159-40be-97c1-eafeed4a8c3d` единственная;
  `d5d4f811-f4d4-4205-a70f-58f772eeab72` + `4f29c8ef-b55d-43c7-a321-f2b1303a29cd` две) →
  `bankStatus: SUCCESS`; `base64Encoded="INVALIDEDS"` → `WORKFLOW_FAULT`;
  `externalId=bb014b5d-8159-40be-97c1-eafeed4a8c3d` → `UNAVAILABLE_RESOURCE_EXCEPTION`;
  `externalId=f2f2463c-eb1a-427f-98db-100000000400` → `WORKFLOW_FAULT`; любое другое
  валидное значение → `DATA_NOT_FOUND_EXCEPTION`.
- Из скрипта не делается: требует дайджеста/ЭП (правило 10 коллекции — скрипты читают).

## Таблица статусов ЭлППВ (`bankStatus`) — как сказать пользователю
Группы («Промежуточные/Продолжать опрос», «Окончательные (Не успешные)/Прекратить опрос»,
«Окончательные (Успешные)/Прекратить опрос») — дословно из документации метода; колонка
«отмена» — наш вывод из правила «отмена доступна только до `RECEIVED_BY_COLLECTOR`» и
порядка статусов (полный перечень отменяемых статусов docs не называет → проверять прогоном).

| Группа (по документации) | `bankStatus` | Как сказать | Отменить можно? |
|---|---|---|---|
| Промежуточные | `CREATED` | «ведомость создана на стороне Банка — сумку ещё не сдали» | да |
| Промежуточные | `ACCEPTED` | «ведомость принята Банком — сумки у инкассатора ещё нет» | да |
| Промежуточные | `IN_PROCESS` | «обрабатывается в АБС Банка — ждём» | да |
| Промежуточные | `RECEIVED_BY_COLLECTOR` | «сумку принял инкассатор» | **нет** |
| Промежуточные | `RECEIVED_BY_CC` | «сумка в кассовом центре, идёт пересчёт и подписание» | нет (статус дальше `RECEIVED_BY_COLLECTOR`) |
| Финальные неуспешные | `REJECTED_BY_CLIENT` | «ведомость отменена клиентом (финал)» | нечего отменять |
| Финальные успешные | `COMPLETED` | «исполнена: пересчитана и подписана бухгалтером» | нечего отменять |
| Финальные успешные (по группе в docs; смысл — неуспешный) | `UNCOMPLETED` | «не исполнена: сумка не сдана инкассатором либо отсутствует при приёме в КЦ — нужно обратиться в Банк» | нечего отменять |
| Вне таблицы | любой другой | «банк вернул статус `<значение>`, его нет в карточке метода» — не называть ни сданным, ни отменённым | не подтверждать |

Значение `INVALIDEDS` в этом домене — **не статус ЭлППВ**: в контрактах создания и отмены
это фикстура-маркер в `base64Encoded`, на котором песочница отвечает `bankStatus:
WORKFLOW_FAULT`. Как статус документа `INVALIDEDS` («подпись не верна») существует в
платёжном/ЭДО-доменах — в перечне метода `/state` его нет.

## Чего в домене инкассации нет (не обещать)
- **Печатной формы, PDF, файла, ссылки или QR на ЭлППВ нет** — ни в MCP-сервере, ни в
  REST-методах домена нет ни одного печатного/файлового метода. «Распечатай ведомость» →
  честный ответ: ведомость существует как документ банка, файл не отдаётся; напечатать
  может человек в СберБизнесе/через отделение.
- Списка/истории ведомостей нет: `/state` и детальная форма работают только по известному
  `externalId`. «Покажи все вчерашние предания» → просим ids (журнал оператора), а не
  «угадываем страницы».
- Отмены после `RECEIVED_BY_COLLECTOR` нет — ни одним методом.
- Создания/чтения самой заявки на инкассацию, графиков вывоза и договоров-счетов здесь нет;
  домен описан как «API по инкассации», версия 1.0.0
  (https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/overview.md).

## Ошибки домена (все REST-карточки)
- Тела `Notice`/`WorkflowFault`: `cause`, `message`, `referenceId` (uuid),
  `internalErrorCode`, при 400 — `checks[]{level, message, fields[]}`. Разбирает
  `sber_http.parse_notice`; наружу — только через `mask` по частям.
- `401 UNAUTHORIZED` — банк печатает токен в `message` (`accessToken not found by value
  =…`): значение уходит в маску, `referenceId` обязан дожить до вывода.
- `403 ACTION_ACCESS_EXCEPTION` — в scope нет `ENCASHMENTS_REQUEST` (REST) /
  `MCP_ENCASHMENT` (MCP) → повторная авторизация с расширенным набором; здесь же
  «недостаточно прав» и «только по собственной организации».
- `400 VALIDATION_FAULT` — показать `checks[]`/`fields` дословно; в песочнице на этом коде
  бывает и «Найдено более одного объекта.» (фикстура `ino=400`).
- `404 DATA_NOT_FOUND_EXCEPTION` — «ведомость/объект/договор не найдены», сверить id,
  а не «ошибка банка».
- `429` — превышен лимит домена (≤5 запросов/с).
- `500 UNKNOWN_EXCEPTION` / `503 UNAVAILABLE_RESOURCE_EXCEPTION` — один повтор, дальше
  `referenceId` + `internalErrorCode` в поддержку.
