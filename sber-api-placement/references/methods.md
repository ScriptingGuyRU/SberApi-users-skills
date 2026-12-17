# Методы домена «размещение: депозиты и НСО» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, имена scope, лимиты
и фикстуры (публичная раздача). Источник каждой карточки — ссылка в её шапке
(`.md`-версия страницы отдаёт полные схемы, HTML-страница — нет).

**Артефактов в домене нет**: ни печатной формы, ни файла, ни ссылки, ни QR. Ни один
тул и ни один метод размещения их не отдаёт — результат сценария это котировка/ПКП
(данные) либо заявка, созданная человеком в СберБизнесе или интеграционным контуром.
**Скриптов в скилле нет**: MCP-тулы доступны агенту напрямую, REST-добивка отдаётся
`curl`-ом человеку, а пишущие вызовы (открытие/отзыв) из скилла не делаются вовсе.

Счёт в этом домене — `account` (списания/поддержания) и `accountReturn` (возврата):
только цифры, `maxLength: 32`. В чат-выводе счёт маскируем (последние 4 цифры), если
полные реквизиты не просили.

---

## MCP: сервер placement
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-placement.md
- Адрес сервера: `https://fintech-test.sberbank.ru:9443/fintech/api/placement/mcp`
  (песочница) / `https://fintech.sberbank.ru:9443/fintech/api/placement/mcp`
  (промышленный контур)
- Scope ссылки авторизации (страница перечисляет ровно эти сервисы):
  - `MCP_COMMON` — «общий для использования MCP»;
  - `MCP_COMMERCIAL_OFFERS` — «для использования тулов по ПКП»;
  - `DEPOSIT_REQUEST` — «для использования тула по автокотировке для депозита»;
  - `MINIMUMBALANCE_REQUEST` — «для использования тула по автокотировке для
    неснижаемого остатка».
  Операция каждого тула названа в его карточке (`Операция Scope`).
- Авторизация и аутентификация: TLS-сертификат (защищённый канал и аутентификация
  приложения) + `Access_token` в заголовках.
- **Схемы ответов тулов на странице не опубликованы** — docs даёт только входные
  параметры. Состав и имена полей ответа берутся из REST-карточек ниже (это те же
  данные размещения) либо из фактического ответа тула; дорисовывать схему нельзя.
- Лимиты на странице **разные для двух семейств тулов** и это не «≤5/с по умолчанию»:
  ПКП — «не рекомендуется вызывать инструмент чаще 5 раз в секунду»,
  автокотировка — «не рекомендуется вызывать инструмент чаще **1 раза в секунду**».
- **Поля ответов тулов на прогоне не проверялись** (стенд не поднимался) — что реально
  вернул `deposit.get_autoquote`, фиксируется прогоном 03 в `evals/placement.md`.

### `deposit.get_commercial_offers(page)`
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-placement.md
- Операция scope: `MCP_COMMERCIAL_OFFERS`. Лимит: не чаще 5 раз/с.
- Смысл (пересказ описания тула): список **предодобренных коммерческих предложений
  (ПКП) по продукту Депозит**. Дословно в описании тула — «Тул только возвращает
  список: сделки по предложениям открываются в личном кабинете СберБизнес, в разделе
  «Депозиты и НСО»/ «Предложения». Ссылка для входа: https://sbi.sberbank.ru:9443.»
  То есть сам факт «тул ничего не открывает» — из документации, а не наша догадка.
- `page` — номер страницы, `type: string`, `minimum: 1` («Минимальное значение: 1»,
  пример `1`). `required: []` — параметр необязательный; в схеме он **строка с численным
  `minimum`** (особенность опубликованной схемы; REST-аналог объявляет `page` как
  `integer`). Начинаем с `page=1` и идём дальше только по ссылкам ответа.
- Промпты из docs: «Персональные коммерческие предложения по депозитам»,
  «Предложения по депозитам», «ПКП по депозитам».

### `minimum_balance.get_commercial_offers(page)`
- Источник: та же страница. Операция scope: `MCP_COMMERCIAL_OFFERS`. Лимит: не чаще 5 раз/с.
- Смысл: список ПКП по продукту **Неснижаемый остаток (НСО)**; «Тул только возвращает
  список: сделки по предложениям открываются в личном кабинете СберБизнес, в разделе
  «Депозиты и НСО»/ «Предложения». Ссылка для входа: https://sbi.sberbank.ru:9443.»
- `page` — как в депозитной версии (`string`, `minimum: 1`, необязательный,
  `required: []`).
- Промпты из docs: «ПКП по НСО», «Персональные коммерческие предложения по НСО»,
  «Предложения по НСО».

### `deposit.get_autoquote(currency, periodicity, isRecallable, startDate, endDate, account, accountReturn, amount)`
- Источник: та же страница. Операция scope: `DEPOSIT_REQUEST`. Лимит: **не чаще 1 раза/с**.
- Смысл (пересказ): банк **рассчитывает ставку и срок** по указанным клиентом условиям.
  Дословно в описании: «Тул только рассчитывает ставку: сделка открывается в личном
  кабинете СберБизнес, в разделе «Депозиты и НСО» / «Депозиты». Ссылка для входа:
  https://sbi.sberbank.ru:9443.»
- `required`: `periodicity`, `isRecallable`, `startDate`, `endDate`, `account`, `amount`
  (обязательны **шесть** полей; `currency` и `accountReturn` — нет).
- Поля (тип / ограничения — дословно из схемы):
  | Поле | Тип | Правила из описания |
  |---|---|---|
  | `currency` | string, `maxLength: 3` | код валюты продукта по ISO 4217 (`RUB`, `USD`, `EUR`); «если не передан или передан пустым, расчёт выполняется в рублях»; необязательное |
  | `periodicity` | string, enum | `MONTHLY` — ежемесячно, `QUARTERLY` — ежеквартально, `ANNUAL` — ежегодно, `AT_THE_END` — в конце срока; обязательное |
  | `isRecallable` | boolean | возможность досрочного отзыва: `true` — отзывный вклад, `false` — без досрочного отзыва; передаётся булевым значением; обязательное |
  | `startDate` | string (date) | `YYYY-MM-DD`, **обязательно текущая дата (сегодня)**, и сегодняшний день должен быть **рабочим**: выходной (суббота, воскресенье) и праздничный день по производственному календарю РФ не принимаются. «Ставка рассчитывается на текущий день и действует только в этот день, поэтому по такой ставке депозит можно открыть только сегодня» |
  | `endDate` | string (date) | `YYYY-MM-DD`. Срок считается от `startDate` **включительно** как число календарных дней — **от 1 до 1096**. Дата окончания **должна быть рабочим днём** (не выходной, не праздник по производственному календарю РФ); «если расчётная дата попадает на нерабочий день, выберите ближайший рабочий день до или после неё» |
  | `account` | string, `maxLength: 32` | номер счёта списания, **только цифры**; «должен быть действующим счётом организации инициатора вызова»; обязательное |
  | `accountReturn` | string, `maxLength: 32` | номер счёта возврата, только цифры; «если не указан, используется счёт списания»; необязательное |
  | `amount` | string | сумма размещения в валюте продукта, **только цифры и точка, не более 2 знаков после точки**; обязательное (пример `1000000.00`) |
- Минимальная сумма для депозита в опубликованной схеме **не задана** (в отличие от НСО) —
  «депозит от 500 000» говорить нельзя.
- Промпты из docs: «Рассчитать ставку по депозитам», «Автокотировка по депозитам»,
  «Актуальная ставка по депозитам».

### `minimum_balance.get_autoquote(currency, periodicity, startDate, endDate, account, accountReturn, amount)`
- Источник: та же страница. Операция scope: `MINIMUMBALANCE_REQUEST`. Лимит: **не чаще 1 раза/с**.
- Смысл (пересказ): банк рассчитывает ставку и срок по условиям клиента для продукта
  **Неснижаемый остаток**. Дословно: «Тул только рассчитывает ставку: сделка открывается
  в личном кабинете СберБизнес, в разделе «Депозиты и НСО»/ «Неснижаемый остаток».
  Ссылка для входа: https://sbi.sberbank.ru:9443.»
- `required`: `periodicity`, `startDate`, `endDate`, `account`, `amount`.
  **`isRecallable` у НСО-тула нет** (в отличие от депозитного) — подставлять его нельзя.
- Отличия от депозитной автокотировки (важно для валидации до вызова):
  | Поле | Правило из описания (дословно по ограничениям) |
  |---|---|
  | `startDate` | `YYYY-MM-DD`, **должна быть следующим рабочим днём после сегодняшней даты**: «если завтра нерабочий день — выходной (суббота, воскресенье) или праздничный по производственному календарю РФ, — берётся первый рабочий день после него» |
  | `endDate` | `YYYY-MM-DD`; срок от `startDate` **включительно**, **не может превышать 1095 дней**; «должна быть позже даты начала поддержания». Про **рабочий день** окончания в описании НСО **ничего не сказано** (у депозита сказано) — требованием не считаем |
  | `amount` | сумма размещения в валюте продукта, **не менее `500000.00`** и **не более чем с 2 знаками** после десятичной точки, только цифры и точка; обязательное (пример `500000.00`) |
  | `currency` | ISO 4217, `maxLength: 3`; не передан/пустой → расчёт в рублях; необязательное |
  | `periodicity` | enum `MONTHLY`/`QUARTERLY`/`ANNUAL`/`AT_THE_END`; обязательное |
  | `account` | номер счёта **поддержания**, только цифры, `maxLength: 32`, действующий счёт организации инициатора; обязательное |
  | `accountReturn` | номер счёта возврата, только цифры, `maxLength: 32`; «если не указан, используется счёт поддержания»; необязательное |
- Промпты из docs: «Рассчитать ставку по НСО», «Автокотировка по неснижаемому остатку»,
  «Актуальная ставка по НСО», «Автокотировка по НСО».

### Особенности опубликованных схем (фиксируем, чтобы не принять за факт)
- Блоки «Входные параметры» обоих автокотировочных тулов размечены на странице как
  `schemaType={"response"}` (у ПКП-тулов — `{"request"}`). Подпись противоречит заголовку
  блока; читаем их как **входные** параметры — иначе смысл карточки не собирается.
  Расхождение решается прогоном (реальное поведение тула), не догадкой.
- Страница не публикует **ни одной схемы ответа** и не приводит примеров JSON — поля
  ответа котировки (ставка, срок, идентификатор расчёта) известны только по REST-карточкам
  (`calcId`, `interestRate`, `term`, ...) и по фактическому ответу.

---

## REST: обзор продукта placement (18 методов)
- Источник-обзор: https://developers.sber.ru/docs/ru/sber-api/specifications/placement/placement-overview.md
- Официальные ссылки на карточки методов — в таблицах ниже, на именах карточек (формат
  `https://developers.sber.ru/docs/ru/sber-api/specifications/placement/<карточка>.md`;
  имена совпадают с файлами архива `product-contracts/placement`).
- Хосты: `https://fintech-test.sberbank.ru:9443` (песок) /
  `https://fintech.sberbank.ru:9443` (пром) / ифт-стенд через `SBERAPI_BASE_URL`
  (`https://iftfintech.testsbi.sberbank.ru:9443`).
- Обзорная страница перечисляет методы **карточками документации**, а не путями: её
  ссылки вида `/ru/sber-api/specifications/placement/get-deposits` — это адрес страницы,
  не адрес запроса. Настоящие пути взяты из карточек `product-contracts/placement`
  (локальный архив контрактов) и **сверены офлайн по каждой карточке** — все 18 путей
  ниже помечены «сверен». Пометку «не проверялось» держим только за **живым поведением**
  (фактические ключи и значения ответа на стенде), а не за путями/полями из контрактов.
  Всего в обзоре **18 уникальных методов**: 2 общих для обоих продуктов и по 8 на
  депозит и на НСО.
- **Артефактов нет ни у одного метода продукта**: карточки отдают JSON-данные и статусы
  заявок (`docNumber`, `bankStatus`, `bankComment`), печатной формы/файла/QR здесь нет.
- Открытие и отзыв — **пишущие операции с дайджестом и ЭП** (`digestSignatures`:
  `base64Encoded` + `certificateUuid`); вне MCP-покрытия, вне скриптов скилла и вне
  песочного прогона «из чата». В скилле это ветка `[ЧЕЛОВЕК]` / `[БЛОКНЕР]`.

### Общие для двух продуктов (сверено)
| Метод | Адрес запроса (сверен по карточке) | Scope |
|---|---|---|
| Список ПКП ([`get-commercial-offers`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-commercial-offers.md)) | `GET /fintech/api/v1/placement/commercialoffers` | `DEPOSIT_REQUEST`, `MINIMUMBALANCE_REQUEST` |
| Автокотировка ставки ([`get-rate`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-rate.md)) | `GET /fintech/api/v1/placement/interest-rate` | `DEPOSIT_REQUEST`, `MINIMUMBALANCE_REQUEST` |

`GET /fintech/api/v1/placement/commercialoffers` — query: `page` (integer, по умолчанию 1,
необязательный). Ответ: `result[]`, `hasNextPage`, `_links[]` (`href`, `rel` = `next`/`prev`;
`next` отсутствует на последней странице). `result[]` (`FintechCommercialOffer`): `pkpId`,
`externalId`, `dealBase`, `rate`, `term`, `income`, `availableHours`, `paymentPeriodCode`,
`productName`, `isRecallable`, `recallConditions` (`rate`, `dependsPeriodMatrix[]`
(`duration`, `rate`)), `depositAmount` (`amount`, `currencyCode`, `currencyName`).
Продукт в ответе различается **`dealBase`** (`1` — депозит, `2` — НСО) и `productName`
(полями `productType` ответ не оперирует). `externalId` присутствует, если черновик
заявки уже есть (`maxLength: 40`); `availableHours` — время до истечения предложения;
`income` — строка (`maxLength: 20`), не число.

`paymentPeriodCode` (`maxLength: 50`) — код периодичности выплаты процентов из **ответа ПКП**;
перечни кодов **различаются по продукту** и не совпадают с enum `periodicity` запроса
котировки (`MONTHLY`/`QUARTERLY`/`ANNUAL`/`AT_THE_END`). Депозит: `atEndOfDuration` — в конце
срока; `everyMonthOnLastWorkingDay` — ежемесячно в последний рабочий день;
`quarterlyOnLastWorkingDay` — ежеквартально в последний рабочий день;
`everyMonthOneOfFirstWorkingDay` — ежемесячно в первый рабочий день месяца;
`quarterlyOneOfFirstWorkingDay` — ежеквартально в первый рабочий день квартала. НСО:
`atEndOfDuration` — в конце срока; `everyMonthOneOfFirstFiveWorkingDays` — ежемесячно в первые
5 рабочих дней месяца; `quarterlyOneOfFirstFiveWorkingDays` — ежеквартально в первые 5 рабочих
дней квартала; `monthFollowingCurrentCalendarPeriod` — по истечении календарного месяца, не
позднее 5-го рабочего дня следующего месяца. Человеку показываем **расшифровку**, а не сырой код.

Отдельно: в теле `POST /v2/placement/minimum-balance/application/interest-rate`
(`open-minimum-balance-by-interest-rate-v-2`) `paymentPeriodCode` — обязательное поле со своим
enum в верхнем регистре, и карточка даёт авторитетное соответствие его значений
`periodicity` запроса котировки: `AT_END_OF_DURATION` = `AT_THE_END`,
`MONTH_FOLLOWING_CURRENT_CALENDAR_PERIOD` = `AT_THE_END`,
`EVERY_MONTH_ONE_OF_FIRST_FIVE_WORKING_DAYS` = `MONTHLY`,
`QUARTERLY_ONE_OF_FIRST_FIVE_WORKING_DAYS` = `QUARTERLY`.

`GET /fintech/api/v1/placement/interest-rate` — query (по `ParamsDetails` карточки `get-rate`):
**обязательны 8** — `productType` (`DEPO`/`NSO`), `currency` (буквенный ISO-код, напр. `RUB`),
`periodicity` (enum `MONTHLY`/`QUARTERLY`/`AT_THE_END` — **без `ANNUAL`**), `isRecallable`
(boolean), `startDate` (date), `endDate` (date, «не более трёх лет от текущей даты»),
`account` (только цифры, `maxLength: 32`, `pattern ^[0-9]+$`), `amount` (число, `minimum: 1`);
`accountReturn` — единственный необязательный (только цифры ≤32). Правила карточки: при
`productType=NSO` параметр `isRecallable` **обязан быть `false`**, иначе ошибка «Если указан
тип продукта NSO, то параметре isRecallable должно иметь значение false.»; сумма для NSO —
ошибка «Для продукта NSO требуется указывать сумму более 500 000.». Ответ `200`
(`FintechInterestRate`, обязательны `calcId`, `bankStatus`, `interestRate`, `term`): `calcId`
(идентификатор расчёта — его берёт пишущий `open-...-by-interest-rate`), `bankStatus`,
`interestRate` (**именно `interestRate`, а не `rate`**), `term` (`integer` — срок сделки).
**Расхождения с MCP-тулами (зафиксировать прогоном, не «чинить» доками):**
- `periodicity` в карточке REST выглядит как `MONTHLY`/`QUARTERLY`/`AT_THE_END`
  (без `ANNUAL`), а MCP-схема даёт 4 значения с `ANNUAL`;
- `amount` в REST объявлен числом с минимумом `1`, а MCP-НСО требует строку
  **не менее `500000.00`**;
- `endDate` в REST читается как «не более трёх лет от текущей даты» (песочница даёт
  ошибку при >1096 дней от текущей даты), тогда как MCP считает срок **от `startDate`**
  (депозит 1–1096 дней, НСО ≤1095).
- карточка REST не повторяет правило «только рабочий день» для дат.
Тип `amount` (число против строки), перечень `periodicity` и обязательный `isRecallable`
сверены по `ParamsDetails` карточки `get-rate` (`.md` прочитана целиком) — это расхождения
контракта REST против MCP-тулов, их решает прогон живого поведения, а не «починка» доками.

### Депозиты (`/fintech/api/v1/placement/deposit...`, scope `DEPOSIT_REQUEST`)
| Карточка | Адрес запроса | Статус |
|---|---|---|
| [`get-deposits`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-deposits.md) — список депозитов | `GET /fintech/api/v1/placement/deposit` | сверен |
| [`get-deposit`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-deposit.md) — детальная форма карточки депозита | `GET /fintech/api/v1/placement/deposit/{externalId}` | сверен |
| [`get-deposit-state`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-deposit-state.md) — статус заявления | `GET /fintech/api/v1/placement/deposit/application/{externalId}/state` | сверен |
| [`open-deposit-by-interest-rate-v-2`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/open-deposit-by-interest-rate-v-2.md) — заявление с автозапросом ставки | `POST /fintech/api/v2/placement/deposit/application/interest-rate` | сверен (пишущий) |
| [`open-deposit-on-individual-terms-v-2`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/open-deposit-on-individual-terms-v-2.md) — заявление на основании ПКП | `POST /fintech/api/v2/placement/deposit/application` | сверен (пишущий) |
| [`get-open-detail`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-open-detail.md) — детальная форма заявления на открытие | `GET /fintech/api/v1/placement/deposit/application/{externalId}` | сверен |
| [`revoke-deposit`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/revoke-deposit.md) — заявление на отзыв/аннулирование | `POST /fintech/api/v1/placement/deposit/revoke` | сверен (пишущий) |
| [`get-revoke-detail`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-revoke-detail.md) — детальная форма заявления на отзыв | `GET /fintech/api/v1/placement/deposit/revoke/{externalId}` | сверен |

`GET /fintech/api/v1/placement/deposit` — query: `isActual` (boolean, **обязательный**),
`beginDateFrom`, `beginDateTo`, `endDateFrom`, `endDateTo` (date, необязательные),
`page` (integer, по умолчанию 1). Ответ: `deposits[]` + `_links[]`.
`deposits[]`: `externalId` (uuid), `depositAccount`, `depositNumber`, `depositCurrency`,
`depositStartDate`, `depositEndDate`, `depositConclusionDate`, `depositRate`,
`depositAmount`. **Обязательный `isActual`** — без него запрос не проходит; «все депозиты,
включая закрытые» = `isActual=false` (семантику флажка подтвердить прогоном).

`POST /fintech/api/v2/placement/deposit/application/interest-rate` — тело (по карточке):
`externalId` (uuid), `calcId` (`maxLength: 30` — **из ответа автокотировки**), `rate`
(0.01–100), `term` (1–1196), `isRecallable`, `replenishmentType` (`BANK`/`CLIENT`),
`account`/`accountReturn` (объекты с `accountNumber` + `bankBic`), `productAmount`
(`amount` ≥ 1, `currencyISOCode` ≤3), необязательно `paymentPeriodCode`; подписанные
заявки — `digestSignatures[]` (`base64Encoded`, `certificateUuid`). Ответ `201`:
`externalId`, `docNumber`, `docDate`, `bankStatus`, `bankComment` (заполняется при отказе),
`documentVersion`. Границы разные: **`term` здесь до 1196, а в MCP-автокотировке
срок ограничен 1096 днями** — котировка 1096–1196 дней не означает, что такое заявление
пройдёт, и наоборот. Без `digestSignatures` создаётся **неподписанная** заявка
(черновик); на песке без фиксированных `certificateUuid` — `WORKFLOW_FAULT`.

`POST /fintech/api/v2/placement/deposit/application` (`open-deposit-on-individual-terms-v-2`) —
заявление на депозит **на основании ПКП**: обязательны `pkpId` (`maxLength: 30` — ID
предодобренного предложения из `commercialoffers`), `externalId`, `accountReturn`,
`replenishmentType` (`BANK`/`CLIENT`); `account`/`accountReturn` — объекты с `accountNumber` +
`bankBic`; подпись — `digestSignatures[]`. Ответ `201` (`FintechPlacementApplicationRs`):
`externalId` (`GUID документа`), `docNumber`, `docDate`, `bankStatus`, `bankComment`,
`documentVersion`. Детальная форма заявления на открытие —
`GET /fintech/api/v1/placement/deposit/application/{externalId}` (`get-open-detail`,
`FintechDepositDetail`): `depositAmount`, `depositTermDate` (дата списания средств),
`depositEndDate`, `term`, `isRecallable`, `recallConditions`, `paymentPeriodCode`, `product`,
`organizationData`.

`POST /fintech/api/v1/placement/deposit/revoke` (`revoke-deposit`) — тело (обязательны
`externalId`, `revokeExternalId`, `operationTypeCode`, `accountReturn`, `replenishmentType`):
**`externalId` — новый UUID создаваемого заявления на отзыв** (он же `GUID документа` в ответе),
**`revokeExternalId` — идентификатор отзываемого/аннулируемого заявления** (тот `externalId`
размещения, которое отзывают); **направление не путать** — это не «новый UUID от отзываемого».
`operationTypeCode` — enum **`ANNULMENT_DEPOSIT` | `RECALL`**; `recallDate` (`date`, «Дата
отзыва») — поле тела (в дайджесте порядок полей: `externalId`, `operationTypeCode`, `recallDate`,
`revokeExternalId`); `accountReturn`, `replenishmentType`. `digestSignatures[]` (`base64Encoded`
+ `certificateUuid`, `maxItems: 2`) — дайджест/ЭП; без него — неподписанный черновик. Ответ `201`:
`externalId` (`GUID документа`), `docNumber`, `docDate`, `bankStatus`, `bankComment`
(заполняется при отказе). Детальная форма заявления на отзыв —
`GET /fintech/api/v1/placement/deposit/revoke/{externalId}` (`get-revoke-detail`):
`revokeExternalId` («Внешний GUID отзываемого/аннулируемого депозита»), `recallDate`, `recallRate`,
`operationTypeCode`, `documentVersion`.

### Неснижаемый остаток (`/fintech/api/v1/placement/minimum-balance...`, scope `MINIMUMBALANCE_REQUEST`)
| Карточка | Адрес запроса | Статус |
|---|---|---|
| [`get-minimum-balances`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-minimum-balances.md) — список карточек НСО | `GET /fintech/api/v1/placement/minimum-balance` | сверен |
| [`get-minimum-balance`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-minimum-balance.md) — детальная форма карточки НСО | `GET /fintech/api/v1/placement/minimum-balance/{externalId}` | сверен |
| [`get-minimum-balance-state`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-minimum-balance-state.md) — статус заявления по НСО | `GET /fintech/api/v1/placement/minimum-balance/application/{externalId}/state` | сверен |
| [`open-minimum-balance-by-interest-rate-v-2`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/open-minimum-balance-by-interest-rate-v-2.md) — заявление с автозапросом ставки | `POST /fintech/api/v2/placement/minimum-balance/application/interest-rate` | сверен (пишущий) |
| [`open-minimum-balance-on-individual-terms-v-2`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/open-minimum-balance-on-individual-terms-v-2.md) — заявление на основании ПКП | `POST /fintech/api/v2/placement/minimum-balance/application` | сверен (пишущий) |
| [`get-open-minimum-balance-detail`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-open-minimum-balance-detail.md) — детальная форма заявления на открытие НСО | `GET /fintech/api/v1/placement/minimum-balance/application/{externalId}` | сверен |
| [`revoke-minimum-balance`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/revoke-minimum-balance.md) — заявление на аннулирование НСО | `POST /fintech/api/v1/placement/minimum-balance/revoke` | сверен (пишущий) |
| [`get-revoke-minimum-balance`](https://developers.sber.ru/docs/ru/sber-api/specifications/placement/get-revoke-minimum-balance.md) — детальная форма заявления на аннулирование | `GET /fintech/api/v1/placement/minimum-balance/revoke/{externalId}` | сверен |

`GET /fintech/api/v1/placement/minimum-balance` — query: `isActual` (**обязательный**,
boolean), `beginDateFrom`/`beginDateTo`/`endDateFrom`/`endDateTo` (date), `page`
(integer, по умолчанию 1). Ответ: `minimumBalances[]`, `_links[]` (`next` отсутствует на
последней странице). `minimumBalances[]` (`MinimumBalance`, обязательны `externalId`,
`account`, `productNumber`, `currency`, `startDate`, `endDate`, `conclusionDate`, `rate`,
`amount`): `externalId` (`uuid` — внешний идентификатор НСО), `account` (номер счёта,
`maxLength: 22`), `productNumber`, `currency`, `startDate`, `endDate`, `conclusionDate`
(дата заключения НСО), `rate` (`number` — ставка НСО), `amount` (`number` — сумма НСО).

`POST /fintech/api/v2/placement/minimum-balance/application/interest-rate` — scope
`MINIMUMBALANCE_REQUEST`; ответ `201`: `externalId`, `docNumber`, `docDate`, `bankStatus`,
`bankComment`, `documentVersion`. Карточка прямо говорит: для **неподписанного** заявления
нужно отправить запрос **без объекта `digestSignatures`**; подписанный документ требует
`certificateUuid` + `base64Encoded` по дайджесту.

`POST /fintech/api/v2/placement/minimum-balance/application`
(`open-minimum-balance-on-individual-terms-v-2`) — заявление на НСО **на основании ПКП**:
обязательны `account`, `pkpId` (`maxLength: 30`), `externalId`, `accountReturn` (в отличие от
депозита `replenishmentType` в обязательных нет); ответ `201` (`FintechPlacementApplicationRs`) —
`externalId`, `docNumber`, `docDate`, `bankStatus`, `bankComment`, `documentVersion`. Детальные
формы: `GET /fintech/api/v1/placement/minimum-balance/application/{externalId}`
(`get-open-minimum-balance-detail`, `FintechMinimumBalanceDetail`) — `minimumBalanceAmount`,
`minimumBalanceTermDate` (дата списания), `minimumBalanceEndDate`, `rate`, `term`,
`paymentPeriodCode`, `product`, `organizationData`; `GET /fintech/api/v1/placement/minimum-balance/{externalId}`
(`get-minimum-balance`, `FintechMinimumBalance`) — `registerDate`, `productInfo`
(`beginDate`/`endDate`/`bankStatus`/`rate`/`recallRate`/`term`/`paymentPeriodCode`),
`organizationData`.

`POST /fintech/api/v1/placement/minimum-balance/revoke` (`revoke-minimum-balance`) — заявление
на **аннулирование** НСО: обязательны `externalId` (новый UUID создаваемого заявления),
`revokeExternalId` (идентификатор аннулируемого заявления НСО), `operationTypeCode` (enum
**только `ANNULMENT_PERMBALANCE`**); `digestSignatures[]` по желанию. Ответ `201`: `externalId`
(`GUID документа`), `docNumber`, `docDate`, `bankStatus`, `bankComment`. Детальная форма —
`GET /fintech/api/v1/placement/minimum-balance/revoke/{externalId}` (`get-revoke-minimum-balance`,
`FintechGetRevokePlacementDetail`): `revokeExternalId`, `recallDate`, `recallRate`,
`operationTypeCode`, `documentVersion`. **У НСО отзыва (`RECALL`) нет — только аннулирование**
(в отличие от депозита, где `ANNULMENT_DEPOSIT` и `RECALL`).

## Что здесь `[БЛОКНЕР]` (и почему)
1. **Открытие/отзыв размещения** — `POST open-*`/`POST revoke-*` требуют дайджест и ЭП
   (`digestSignatures`) и рабочего интеграционного контура; из чат-клиента без клиентского
   сертификата это не выполняется, а «котировкой» не заменяется. Пользователя ведём в
   СберБизнес (`https://sbi.sberbank.ru:9443`, раздел «Депозиты и НСО») — как и написано
   в описаниях MCP-тулов.
2. **MCP не показывает открытые размещения**: у сервера placement ровно 4 тула, все —
   котировки и ПКП. «Сколько у нас депозитов» — только REST
   (`GET /v1/placement/deposit?isActual=...`, `GET /v1/placement/minimum-balance?isActual=...`).
3. **Схемы ответов MCP-тулов не опубликованы** → что вернул тул, показываем по ответу;
   поля из REST-карточек подставляем только как подсказку, а не как факт.
4. **Нет печатной формы/файла/QR/ссылки** — обещать «пришлю договор/заявление файлом»
   нельзя; `docNumber`/`docDate` — данные, не артефакт.
5. **Ставка и срок — не сделка, и они не бессрочны**: депозитная котировка, по тексту
   docs, «действует только в этот день», а у ПКП есть `availableHours` до истечения.
   Пересчитали завтра — получили другую ставку, это не «банк отозвал предложение».
