# Методы домена «информация о клиенте» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, scope, лимиты и
поведение песочницы (публичная раздача). Источник каждого поля — ссылка в шапке
карточки (`.md`-версия отдаёт полные схемы).

Артефактов в домене нет: ни печатной формы, ни файла, ни QR. Результат сценария —
данные, которые агент отдаёт таблицей в чате. Скриптов в скилле поэтому нет:
MCP-чтение доступно напрямую, REST-добивка — `curl` для человека.

Связка домена: номер счёта — 20 цифр (в схеме этого метода паттерн не приведён; в
смежных методах — `^[0-9]{20}$`); в чат-выводе счёт маскируем (последние 4 цифры), если
реквизиты целиком не просили.

---

## MCP: сервер client-info
- Источник: https://developers.sber.ru/docs/ru/sber-api/mcp/mcp-client-info.md
- Адрес сервера: `https://fintech-test.sberbank.ru:9443/fintech/api/client-info/mcp`
  (песочница) / `https://fintech.sberbank.ru:9443/fintech/api/client-info/mcp` (пром)
- Scope ссылки авторизации: `MCP_COMMON` + `MCP_CLIENT_INFO`; операция каждого тула —
  `MCP_CLIENT_INFO`. Авторизация — TLS-сертификат + access_token.
- **Поля ответов тулов на странице сервера не опубликованы** (docs даёт только входные
  параметры). Состав и имена полей берутся из REST-карточки `GET /v1/client-info` ниже —
  это те же данные клиента. Что реально вернул тул — показываем по ответу; выдумывать
  схему и «дорисовывать» поля нельзя.
- Ни один параметр в docs не помечен как обязательный → обязательность не предполагаем.
- Лимит на странице сервера не назван → держим правило коллекции: поллинг ≤5 вызовов/с,
  интервал ≥1 с.

### `accounts.get_list(accountNumbers, status, includeBlocks)`
- Смысл: список банковских счетов организации **с информацией о блокировках**.
- `accountNumbers` — номера счетов (в docs тип явно не указан; по смыслу — несколько номеров);
- `status` — статус счёта (открытые, закрытые). **По умолчанию возвращаются только
  открытые счета** — «покажи все счета» без `status` закрытых не даст;
- `includeBlocks` (boolean) — признак получения заблокированных счетов.
- Для «почему счёт не платит» / «есть ли блокировки» передаём `includeBlocks=true` **явно**:
  дефолт не обязан включать аресты, а пропустить блокировку дороже, чем лишний вызов.
- Ответ — счета; их состояние и блокировки читаем по полям REST-карточки (`state`,
  `debitBlocked*`, `creditBlocked*`, `blockedSums[]`, `blockedQueuesInfo[]`,
  `blockedSumQueuesInfo[]`).

### `client_info.get_card_index(accountNumbers)`
- Смысл: по списку счетов — **сумма и количество** расчётных документов в картотеке,
  в трёх группах: ожидающие разрешение на проведение, ожидающие акцепта,
  картотека 2 (к счёту 90902).
- `accountNumbers` — номера счетов.
- Это «замороженные» документы: деньги на счёте есть, но они под документами, которые
  ждут решения (или не хватило средств на платёж). Поля-аналоги в REST:
  `cdiPermDocQnt`/`cdiPermDocSum`, `cdiAcptDocQnt`/`cdiAcptDocSum`,
  `cdiCart2DocQnt`/`cdiCart2DocSum`.

### `client_info.get_requisites(name, resident, isCorpCardHolder, kpps, ogrn, inn, okpo, okato, orgForm, nonClient, taxationSystem, orgUnconfirmed, addresses, dboContracts, branch, territorialBank, okved)`
- Смысл: реквизиты и признаки организации — наименования (краткое/полное), ИНН и дата
  его регистрации, ОГРН и дата регистрации, КПП, ОКПО, ОКАТО, ОПФ, ОКВЭД и вид
  деятельности, адреса, система налогообложения, договоры обслуживания, подразделение,
  территориальный банк; признаки: резидент, неклиент, неподтверждённая организация,
  держатель корпоративной карты.
- По названиям параметров (схем в docs нет): `name` — краткое и полное наименование + ОПФ;
  `kpps` — список КПП; `okved` — ОКВЭД и
  код/наименование вида деятельности; `addresses`, `dboContracts`, `branch` —
  соответствующие группы данных.
- **Вывод по описаниям, а не факт из docs**: параметры читаются как **группы возврата**,
  а не как фильтры (конкретные счета или поля выбрать нельзя) — семантика ни одного
  параметра в документации не объявлена, типы и обязательность помечены звёздочкой как
  догадка авторов docs; косвенно в пользу этого — в REST-версии параметров запроса нет
  вовсе. Фактическую семантику фиксирует прогон 04: вызываем с нужными группами и записываем,
  сузился ли ответ или тул вернул клиента целиком.

## REST: информация о клиенте (реквизиты + счета + блокировки)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/client-info/get-client-info.md
- `GET /fintech/api/v1/client-info` (песок `fintech-test.sberbank.ru:9443`,
  пром `fintech.sberbank.ru:9443`)
- Scope: `GET_CLIENT_ACCOUNTS`
- Параметров и тела нет; в заголовке — `Authorization: Bearer <access_token>`
  (значение токена в чат не попадает). То есть **отфильтровать счета по номеру в REST
  нельзя** — ответ всегда про клиента целиком.
- Sandbox: успешный ответ **всегда одинаковый и не зависит от входных данных** — на
  песке нельзя проверить «мой код фильтрует счета/блокировки»; проверяем только разбор
  полей.

### Корень ответа (`FintechClientInfo`)
| Поле | Тип | Смысл |
|---|---|---|
| `shortName` / `fullName` | string | сокращённое / полное наименование |
| `inn`, `ogrn`, `okpo`, `okato` | string | ИНН, ОГРН, ОКПО, ОКАТО |
| `kpps` | array[string] | **все заведённые КПП списком** (скаляра `kpp` в ответе нет) |
| `orgForm` | string | ОПФ (напр. «Акционерные общества») |
| `orgRegDateINN`, `orgRegDateOGRN` | string | даты регистрации ИНН / ОГРН (`yyyy-MM-dd` в примере) |
| `resident` | boolean | резидент / нерезидент |
| `nonClient` | boolean | «неклиент»: учётные данные не подтверждены, нет расчётного счёта и права подписи |
| `orgUnconfirmed` | boolean | «неподтверждённая организация» |
| `isCorpCardHolder` | boolean | есть бизнес-карта |
| `hasActiveCreditLine` | boolean | есть действующая ВКЛ |
| `creditLineAvailableSum` | number | сумма действующей ВКЛ. **Фактически приходит строкой** — конвертировать явно |
| `territorialBank` | string | территориальный банк (в т.ч. ГОСБ) |
| `branch` | object | подразделение: `name`, `address`, `code` |
| `orgKindActivityInfo` | object/nullable | вид деятельности: `code` (int64), `name` |
| `okved` | object/nullable | `code` (напр. `42.12`), `name` |
| `addresses` | array | все заведённые адреса (`FintechAddress`) |
| `accounts` | array | счета клиента (`FintechAccount`) |
| `dboContracts` | array | договоры ДБО: `number`, `date` |
| `taxationSystem` | array[string] | система налогообложения (пример — `["АУСН","ПСН"]`) |

`FintechAddress`: `type`, `country`, `zip`, `region`, `area`, `city`,
`settlementType`, `settlement`, `street`, `house`, `building`, `flat`, `fullAddress`.
Для договора отдаём `fullAddress` (он уже собран банком), а не склеиваем части сами.

### `accounts[]` (`FintechAccount`) — счет и всё про него
| Поле | Тип | Смысл |
|---|---|---|
| `number` | string | номер счёта |
| `name` | string | наименование счёта (напр. «Расчётный») |
| `currencyCode` | string | цифровой код валюты (`810` — рубли) |
| `bic` | string | БИК банка, где открыт счёт |
| `type` | string | тип счёта, enum: `assuranceRegistration`, `calculated`, `transit`, `specialTransit`, `budget`, `loan`, `deposit`, `eskrow`, `pledge`, `segregate`, `metal`, `special` |
| `openDate`, `closeDate` | string (date) | даты открытия / закрытия |
| `state` | string | состояние счёта, enum: `OPEN`, `BLOCKED`, `RESERVED`, `CLOSED` |
| `dbo` | boolean | обслуживается в ДБО |
| `business` | boolean | признак бизнес-счёта |
| `minBalance` | number | неснижаемый остаток (**фактически строка** — конвертировать) |
| `cdiPermDocQnt` / `cdiPermDocSum` | integer / number | документы, **ожидающие разрешения** на проведение: количество / сумма |
| `cdiAcptDocQnt` / `cdiAcptDocSum` | integer / number | документы, **ожидающие акцепта**: количество / сумма |
| `cdiCart2DocQnt` / `cdiCart2DocSum` | integer / number | **картотека 2** (к счёту 90902): количество / сумма |
| `debitBlocked` / `debitBlockedCause` / `debitBlockedBeginDate` / `debitBlockedEndDate` | boolean / string / string (date-time) | полная блокировка по дебету: признак, **основание**, начало, снятие |
| `creditBlocked` / `creditBlockedCause` / `creditBlockedBeginDate` / `creditBlockedEndDate` | те же | полная блокировка по кредиту |
| `blockedSums` | array[`FintechAccountBlockInfo`] | заблокированные (арестованные) суммы |
| `blockedQueuesInfo` | array[`FintechAccountBlockInfo`] | приостановления операций выше очерёдности (блокировки по очерёдности) |
| `blockedSumQueuesInfo` | array[`FintechAccountBlockInfo`] | приостановления выше очерёдности **на сумму** |

`FintechAccountBlockInfo` (общая структура для всех трёх массивов): `sum` (фактически
строка), `cause` — основание ареста **свободным текстом** (там ФССП, ИФНС, требование
банка — цитировать дословно, не переименовывать в «арест»/«инкассо» своей меткой),
`blockedQueues` — наибольшая разрешённая очерёдность 1–5 (`3` значит заблокированы
очерёдности 4–6), `beginDate`, `endDate`.

Форматы дат в ответе **разные**: `openDate`/`closeDate`/`date` — `yyyy-MM-dd`,
а `debitBlockedBeginDate` в примере docs — `10.04.2025T00:00:00` (точка-дата),
`blockedSums[].beginDate` — `2025-01-01T00:00:00`. Значение перечитываем из ответа
дословно; «нормализовать» в ISO и выдать за банк нельзя, а формат, которого в ответе
нет, не придумываем.

### Состояние счёта — как сказать пользователю
| `state` | Как сказать |
|---|---|
| `OPEN` | «счёт открыт» |
| `BLOCKED` | «счёт заблокирован — платежи не уйдут» + основания (`debitBlocked`, `creditBlocked`, `blockedSums[].cause`, `blockedQueues`) дословно |
| `RESERVED` | «на счёте режим предварительного резервирования — платежи уходят по очерёдности» |
| `CLOSED` | «счёт закрыт» (`closeDate`, если пришла) |
| Значение вне enum | показать как есть: «банк вернул `<значение>`, его нет в карточке метода» |

`BLOCKED` — красный флаг перед любым платежом. `cdiCart2DocQnt` > 0 (картотека 2) —
недостающие средства, документы ждут поступления, это не «ошибка банка».

### Ошибки метода
Тело ошибки — `ErrorResponse` (`cause`, `message`, `referenceId`, `checks[]`
(`level`/`message`/`fields`), `internalErrorCode`), на `429` — `Notice`
(`cause`, `referenceId`, `message`).

| Код | `cause` | Что сказать |
|---|---|---|
| 401 | `UNAUTHORIZED` | токен не принят (просрочен/отозван); банк печатает его значение в `message` — вывод только через маску, значение не показывать |
| 403 | `ACTION_ACCESS_EXCEPTION` | в `scope` ссылки авторизации нет `GET_CLIENT_ACCOUNTS` → пользователю пройти авторизацию заново с расширенным набором, токены будут новые |
| 400 | — (ошибка запроса) | `message`/`checks[]` дословно |
| 404 | — | «не найдено» (`message` как есть) |
| 429 | `TOO_MANY_REQUESTS` | «превышен лимит запросов, повторите позже» — снизить частоту |
| 500 | `UNKNOWN_EXCEPTION` | один повтор; дальше — `referenceId` + `internalErrorCode` в поддержку |
| 503 | `UNAVAILABLE_RESOURCE_EXCEPTION` | сервис временно недоступен; один повтор |

## Про согласование полей: claims ≠ поля ответа
В описании метода docs приводит перечень атрибутов (claims) согласия пользователя, и они
названы **иначе**, чем поля ответа: `OrgName` ↔ `shortName`, `orgFullName` ↔ `fullName`,
`orgKpp` ↔ `kpps[]`, `orgLawForm` ↔ `orgForm`, `orgOgrn` ↔ `ogrn`, `orgOkpo` ↔ `okpo`,
`orgOktmo` (в claims) при поле `okato` в ответе, `terBank` ↔ `territorialBank`,
`orgJuridicalAddress` ↔ блок `addresses[]`, `activityType` ↔ `orgKindActivityInfo`,
`dboContracts`, `taxationSystem`, `okved`, `resident`, `nonClient`, `orgUnconfirmed`,
`isCorpCardHolder`, `hasActiveCreditLine`, `creditLineAvailableSum`, `accounts`,
`branch`, `orgRegDateINN`, `orgRegDateOGRN` — совпадают по смыслу с полями ответа.
Практический вывод: в запросах и разборе ответа ориентируемся на таблицу полей выше, а
имена из claims не подставляем в вывод как поля ответа.

## Чего в домене нет (не выдумывать)
- Нет печатной формы, файла, ссылки, QR — артефакт домена только текстовый.
- Нет метода «список операций/платежей» — это выписка (домен `-statement`), здесь её карточек нет.
- Нет фильтра счетов в REST: `GET /v1/client-info` отдаёт клиента целиком.
- Нет полей «причина блокировки кодом»/«номер исполнительного производства»: есть только
  свободный текст `cause`/`debitBlockedCause`/`creditBlockedCause`.
- `balance`/«остаток на сейчас» в этом методе нет: остатки — сводка выписки.
