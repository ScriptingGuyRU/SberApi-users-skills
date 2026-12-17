---
name: sber-api-invoices
description: "Счета на оплату Sber API (МСП): выставить счёт через MCP (полная самовалидация payee/payer/services/sums), получить ссылку на печатную форму с TTL (invoice_link.py), оплатить входящий счёт (from-invoice → черновик РПП) и посчитать «сколько счетов оплачено» по bankStatus. Честно называет блокнеры (коды ОКЕИ нет в dicts, ссылка живёт lifeTime, список счетов не отдаётся). Использовать, когда просят «выставь счёт и дай ссылку», «оплати счёт контрагента», «сколько счетов оплачено», «перевыпусти просроченный счёт»."
---

# Sber API: счета на оплату

Скилл доводит счёт от «выставь счёт на 3 позиции» до артефакта: ссылка
`link.link` с названным TTL (`scripts/invoice_link.py`), либо `bankStatus` в таблице.
Сквозной id — `paymentInvoiceId` (UUID из создающего метода). Транспорт — переменные
окружения скилла онбординга (`SBERAPI_*`); токен не просим в чат и не печатаем.
Правила формулировок статуса, маскирования и TTL — общие для коллекции, здесь
продублированы в объёме домена.

## Когда вызывать

- «Выставь счёт ООО Ромашка на 3 позиции, дай ссылку на печатную форму».
- «Отправь счёт по e-mail / по СМС» (условно-обязательные `email`/`phoneNumber`).
- «Оплати входящий счёт от поставщика».
- «Сколько счетов оплачено», «что из выставленного зависло».
- «Счёт просрочен (EXPIRED) — перевыпусти».

## Шаг 0: состояние подключения

Нет переменных `SBERAPI_*` → «сначала настрой подключение скиллом онбординга», токен
в чат не просим. Диагностика транспорта (ничего не отправляет в банк):
`python scripts/sber_http.py check`. Scope: MCP-сервер «Счет на оплату»
(`business-payments/mcp`) — `MCP_COMMON` + `BILL_INVOICE`; REST домена — `BILL_INVOICE`,
для оплаты счёта — `PAY_DOC_RU_INVOICE` (либо `PAY_DOC_RU_INVOICE_ANY`,
либо `PAY_DOC_RU_INVOICE_BUDGET`); для статуса платежа — `PAY_DOC_RU`.
`403 ACTION_ACCESS_EXCEPTION` = scope нет → повторная авторизация с расширенным набором.

## Сценарий: «выставь счёт» (главная цепочка, шаги по порядку)

1. **Данные получателя.** `[ЧЕЛОВЕК]` спрашиваем и не угадываем: `payeeRequisites.account`
   (`^[0-9]{20}$`), `payeeRequisites.bic` (`^[0-9]{9}$`), опционально `bankAccount`;
   `currency` (`^[A-Z]{3}$`, ISO 4217), `issueDate` (ISO 8601). Нет БИК/корсчёта —
   `[REST] GET /fintech/api/v1/dicts?name=BIC` (zip в base64) или `[MCP]` поиск
   контрагента, а не «подставить 044525225 по памяти».
2. **Позиции.** `[ЧЕЛОВЕК]` `services[]` (минимум 1): `name`, `quantity` > 0, `price` ≥ 0,
   `amount` = `quantity * price`, `unit{name, code}`; НДС — `vat` из
   `0|5|7|10|20|22` и `vatAmount`. **`unit.code` — код ОКЕИ, `[БЛОКНЕР]`:** в разделе
   `dicts` справочника ОКЕИ нет (`BIC`, `ClearingStructure`, `Country`, `CurDict`,
   `MzpCardType`, `SalType`, `SwiftBic`, `VOCodes`) → код берём из данных пользователя
   (или его классификатора), наугад не подставляем и не ставим `12` «как в примере».
3. **Корректировка сумм.** Считаем и показываем: `totalAmount` = Σ `services[].amount`,
   `totalVatAmount` = Σ `services[].vatAmount`. Пользователь меняет цену/количество —
   пересчитываем оба, «итого» вслух. При «НДС нет» — `totalVatAmount` = `0` или поле
   отсутствует; ненулевой при всех `vat: 0` — наша ошибка, ловится до отправки.
4. **Самовалидация таблицей required/условных** (`references/methods.md`): обязательны
   `payeeRequisites`, `issueDate`, `services`, `totalAmount`, `currency`,
   `payerRequisites`; `payerRequisites.type` → `LEGAL_ENTITY` требует `legalName` + `inn`
   (10 цифр) + `kpp` (9), `ENTREPRENEUR` — `legalName` + `inn` (12), `PHYSICAL_PERSON` —
   `lastName` + `firstName` (`middleName` опционально); `sendEmail=true` → `email`
   обязателен (до 3 через запятую, ≤1000); `sendSms=true` → `phoneNumber` обязателен
   (`^[0-9]{10,15}$`, без `+` и пробелов). Не хватает поля — спрашиваем, не заполняем
   молча.
5. **Сводка → «да».** `[ЧЕЛОВЕК]` показать: получатель, позиции (наименование,
   количество × цена = сумма), итого, НДС, куда отправляем (e-mail/СМС). Только после
   явного «да» — запись (правило 3 коллекции; на `prod` — отдельное разрешение).
6. **Создание.** `[MCP] invoice.create(...)` → `paymentInvoiceId` (UUID). В REST-версии
   (`POST /fintech/api/v1/payment-invoice`, заголовок `X-Rq-Uid` обязателен) ответ `201`
   отдаёт `paymentInvoiceId`, `docNumber`, `bankStatus` и `externalPrintLink` — id дублируется
   в заголовке ответа `X-Request-Statistics-External-Id`. Обрыв сети после создания —
   unknown-result: вслепую не повторяем, сначала сверка по id (будет второй счёт).
7. **Ссылка на печатную форму.** `[REST] python scripts/invoice_link.py <paymentInvoiceId>` —
   `GET /fintech/api/v1/payment-invoice/{id}` со своим `X-Rq-Uid`, вывод:
   `{"link": …, "ttl": "72 hour", "status": "SENT"}`. Отдать ссылку человеку сразу и
   назвать TTL (`lifeTime`/`lifeTimeUnit`). Скрипт напечатал «ссылка могла истечь» —
   значит срок нулевой/известно, что прошёл/единица неизвестна или счёт в `EXPIRED`:
   перевыпускаем счёт (`invoice.create`), а не зовём поддержку.
8. **Статус.** `[MCP] invoice.get_state(paymentInvoiceId)` — поллинг каждые ≥3 с (≤5/с)
   до финального `bankStatus`; таблица формулировок ниже. Оплаченным счёт называем
   только по статусу банка.

## Сценарий: «оплати входящий счёт» (пишущая ветка — ведёт агент, не скрипт)

1. `[MCP] invoice.get_details(paymentInvoiceId)` (или `[REST] GET
   /fintech/api/v1/payment-invoice/{id}`) — берём `direction` (`INCOMING`),
   `services[]`, `totalAmount`, `currency`, `payeeRequisites`, `costToPay`, `bankStatus`.
   Если пользователь дал ссылку на печатную форму, а не id — id из ссылки/его данных,
   угадывать UUID не разрешается.
2. `[ЧЕЛОВЕК]` сверка: кому, сколько, за что, остаток к оплате → «да». Отдельно спросить
   счёт списания.
3. `[REST] POST /fintech/api/v1/payments/from-invoice` (scope `PAY_DOC_RU_INVOICE`) —
   **черновик РПП по фиксированным реквизитам**: тело `externalId` (новый UUID), `date`,
   `amount`, `purpose` (≤210), `payeeAccount`; сумму и получателя не меняем. Свободные
   реквизиты — `from-invoice-any` (`PAY_DOC_RU_INVOICE_ANY`, дополнительно обязательны
   `payeeBankBic`, `payeeInn`, `payeeName`); бюджетный платёж — `from-invoice-budget`
   (`PAY_DOC_RU_INVOICE_BUDGET`, обязателен `departmentalInfo`: `kbk`, `oktmo`,
   `reasonCode106`, `taxPeriod107`, `docNumber108`, `docDate109`, `paymentKind110`).
   Это запись: из скрипта не делаем (правило 10 коллекции).
4. Ответ `201` → `Payment{externalId, bankStatus, bankComment}`. Дальше — цепочка
   статусов платежа как в домене платежей (краткий дубликат в `references/chains.md`,
   без ссылки на соседний скилл как на зависимость): `CREATED`/`ACCEPTED`/`SIGNED` —
   черновик/подпись человеком в СберБизнесе, `IMPLEMENTED` — исполнен, `CARD2` — нет
   средств, `REQUISITEERROR`/`REFUSEDBYBANK` — `bankComment` дословно.
5. `[MCP] invoice.get_state(paymentInvoiceId)` — счёт «оплачен» только когда банк вернул
   `PAID`/`CONFIRMED`/`APPROVED`/`COMPLETED`; создания платёжки-черновика недостаточно.

## Сценарий: «сколько счетов оплачено»

1. На входе — известные `paymentInvoiceId` (из нашего журнала созданий/входящих).
   `[БЛОКНЕР]`: ни MCP-сервер, ни REST домена не отдают список счетов — «покажи все
   неоплаченные» без ids не выдумываем, берём ids из документов пользователя или просим.
2. `[MCP] invoice.get_state(paymentInvoiceId)` по каждому (или
   `[REST] GET /fintech/api/v1/payment-invoice/{id}/state`), ≥3 с между запросами, ≤5/с.
3. Таблица человеку: `docNumber` | `totalAmount` | `bankStatus` | как сказать (колонка
   ниже). Промежуточный статус — «ждём», не «оплачено» и не «завис».

## Формулировки статуса (краткая таблица; полная — references/methods.md)

| Что пришло | Как сказать |
|---|---|
| `CREATED` | «счёт создан, ещё не отправлен» |
| `SENT`/`DELIVERED` | «счёт отправлен контрагенту, оплаты нет» |
| `NOT_DELIVERED` | «не доставлен — проверь e-mail/SMS в карточке» |
| `PENDING`/`WAITING`/`RECIPIENT_ACTION_WAITING` | «ждём действие получателя, денег нет» |
| `PARTSIGNED`/`SIGNED` | «подписан (не полностью / полностью)» |
| `CLARIFICATION_WAITING`/`RECEIPT_NOTIFICATION_WAITING` | «получатель запросил уточнения» / «ждём квитанцию о приёме» |
| `PAID`/`CONFIRMED`/`APPROVED`/`COMPLETED` | «оплачено» + назвать именно вернувшийся статус |
| `EXPIRED` | «срок действия счёта истёк — перевыпускаю», не «ошибка банка» |
| `REJECTED`/`ERROR` | «отклонён/ошибка» + `bankComment` дословно |
| `CANCEL*`/`DELETED` | «отмена запрошена/отправлена/отменён», «удалён» |
| Черновик `from-invoice` (`CREATED`/`ACCEPTED` РПП) | «платёж-черновик создан — подпиши в СберБизнесе»; счёт ещё не оплачен |
| Неизвестный enum | «банк вернул `<значение>`, его нет в карточке метода» |

Черновик ≠ исполнено; `bankComment`, `cause`, `message` — дословно. Полные таблицы —
`sber-api-common` (`references/statusy.md`, `references/oshibki.md`), но скилл работает
и без них: карточки продублированы здесь.

## Запреты (правила коллекции в домене счетов)

1. **Скрипты — только чтение.** `invoice_link.py` читает счёт; создание счёта
   (`invoice.create`) и оплату (`from-invoice*`) делает агент после «да» человека.
2. **Не выдумывать поля, коды и id.** ОКЕИ-код — блокнер; `paymentInvoiceId` — только из
   ответа банка; `externalId` платежа — новый UUID (среда агента), один UUID = один платёж.
3. **Таймаут создающего запроса ≠ «не создалось».** Сначала сверка по id
   (`.../state`), повтор создания — только если документа нет.
4. **Секреты не печатаются.** Токен — не в аргументах и не в выводе: скрипт маскирует
   каждую часть текста ошибки отдельно (`mask` до склейки), поэтому `referenceId`
   доживает до вывода — его спрашивает поддержка. Повторный `mask` на собранной строке
   запрещён.
5. **Ссылку с истёкшим TTL не пересказывать как артефакт** — перевыпустить счёт.

## Лимиты и TTL

- Поллинг статуса — ≤5 запросов/с, дельта по умолчанию 3 с; финал — остановка.
- Ссылка на печатную форму: `lifeTime` + `lifeTimeUnit` (пример 72 `hour`) — отдать
  сразу, срок назвать вслух; хост ссылки отличается от API-хоста и открывается
  в браузере, а не качается по mTLS.
- `amount`/`totalAmount` в ответах банк может отдавать строкой — конвертировать явно.
- `email` — максимум 3 адреса, ≤1000 знаков; `phoneNumber` — 10–15 цифр без `+`.
- Заголовок `X-Rq-Uid` (UUID) обязателен во всех REST-методах домена — скрипт генерирует
  свой uuid4 на каждый запрос.

## Маскирование

Счёт в чате — последние 4 цифры (`…3236`), если реквизиты целиком не просили. Токен не
печатается никогда: скрипт маскирует тело ошибок и заголовки (`sber_http.mask`), банк
показывает токен в тексте `401`.

## Если агент без shell/Python

Скрипт не выполнится (чат-клиент, мобильный). Тогда:

1. **MCP-шаги выполняем**: `invoice.create` после сводки и «да», `invoice.get_details`,
   `invoice.get_state` — всё доступно данными; ссылку берём из блока
   `externalPrintLink`/`link` ответа `get_details`.
2. **REST-добивку отдаём инструкцией человеку** (bash; токен — переменной, не значением;
   `X-Rq-Uid` обязателен):

```bash
# UUID для X-Rq-Uid (в среде агента или человеком):
UUID=$(python -c "import uuid;print(uuid.uuid4())")

# счёт целиком: блок externalPrintLink{link,lifeTime,lifeTimeUnit}, uploadedDocId, bankStatus
curl -sS --cert-type P12 --cert "$SBERAPI_PFX_PATH:$SBERAPI_PFX_PASSWORD" \
  --cacert "$SBERAPI_CA_BUNDLE" \
  -H "Authorization: Bearer $SBERAPI_ACCESS_TOKEN" \
  -H "X-Rq-Uid: $UUID" \
  "$SBERAPI_BASE_URL/fintech/api/v1/payment-invoice/<paymentInvoiceId>"

# только статус (bankStatus)
curl -sS … -H "X-Rq-Uid: $UUID" \
  "$SBERAPI_BASE_URL/fintech/api/v1/payment-invoice/<paymentInvoiceId>/state"
```

3. **Сказать TTL**: «ссылка живёт `lifeTime` `lifeTimeUnit` (пример — 72 часа) — открой
   и отдай контрагенту сразу; истекла — перевыпускаем счёт».
4. **Честно назвать блокнеры**: без клиентского сертификата mTLS из чат-клиента не
   проходит; кода ОКЕИ в `dicts` нет — его даёт пользователь; список счетов банк не
   отдаёт — нужны известные `paymentInvoiceId`; оплата счёта (`from-invoice*`) —
   пишущая операция, её делает агент после подтверждения человеком, а не скрипт.
5. **Плати QR — вне объёма скилла:** отдельный OAuth-контур
   (`https://developers.sber.ru/docs/ru/sber-api/specifications/qr/plati-qr.md`), к счетам
   на оплату отношения не имеет.

## Что в папке

- `references/methods.md` — карточки MCP-тулов и REST-методов домена: пути, scope,
  поля/типы и regex `invoice.create` (полная самовалидация), enum `bankStatus` с колонкой
  «как сказать пользователю», ветки `from-invoice*`, `dicts`/ОКЕИ, фикстуры песочницы;
  в шапке каждой — официальный `.md`-источник.
- `references/chains.md` — цепочки с полями-связками (`paymentInvoiceId` → ссылка/TTL →
  `bankStatus`), ветка оплаты, «сколько оплачено», чек-лист прогона на стенде.
- `scripts/sber_http.py` — транспорт (побайтовая копия общей для коллекции).
- `scripts/invoice_link.py` — ссылка + TTL + статус счёта; CLI
  `python scripts/invoice_link.py <paymentInvoiceId>`.
- `scripts/tests/` — `python -m unittest discover -s sber-api-invoices/scripts/tests`.
