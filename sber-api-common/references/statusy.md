# Статусы: как читать и как говорить

Правило для всех скиллов коллекции: промежуточный статус **не** исполненная
операция. Источник enum-значений — карточки методов (ссылки внизу каждого
раздела); значения цитируются дословно, формулировки для человека — наши.

## Правило формулировок

| Ситуация | Нельзя говорить | Нужно говорить |
|---|---|---|
| `CREATED`, `ACCEPTED`, `SIGNED` у платёжного поручения | «платёж исполнен», «деньги ушли» | «черновик создан и подписан, банк ещё не исполнил; статус `SIGNED`» |
| `PROCESSING_RZK`, `DELAYED`, `FRAUDREVIEW` | «застрял», «ошибка банка» | «документ в обработке у банка (`PROCESSING_RZK`), опрашиваю каждые 3 с» |
| `IMPLEMENTED` | «должно дойти» | «исполнено (`IMPLEMENTED`)» + дату/время из ответа |
| `REFUSEDBYBANK`, `REQUISITEERROR`, `FRAUDDENY`, `INVALIDEDS` | «банк отказал» без деталей | «отклонено банком: `REQUISITEERROR` — ошибка реквизитов. Комментарий банка: `<bankComment>`» |
| `CARD2` | «ошибка» | «на счёте не хватает средств, документ в картотеке 2 (ожидает оплаты)» |
| Счёт (`invoice`) в `CREATED`/`SENT` | «счёт оплачен» | «счёт выставлен и отправлен, оплаты нет» |
| Таймаут/обрыв после создающего запроса | «не создалось, повторяю» | «результат создания неизвестен — сверяю по `externalId`, потом решаем о повторе» |
| `EXPIRED`/`OUTDATED`/`SPOILED` | «ошибка банка» | «срок ссылки истёк — пересоздаю задачу» |
| Неизвестное enum-значение | трактовать по аналогии с похожим | показать значение как есть: «банк вернул статус `<значение>`, его нет в карточке метода» |

Общее: `bankComment`/`cause`/`message` — дословно; счёт показывать замаскированным
(последние 4 цифры), кроме случая «покажи реквизиты полностью».

## Рублёвое платёжное поручение (РПП)

Поллинг `GET /fintech/api/v1/payments/{externalId}/state` (MCP-аналог —
`rur_payment.get_state`), ≤5 запросов/с.

**Промежуточные — опрашивать дальше:** `ACCEPTED`, `ACCEPTED_BY_ABS`, `CARD2`,
`CREATED`, `DELAYED`, `DELIVERED`, `DELIVERED_RZK`, `FRAUDALLOW`, `FRAUDREVIEW`,
`FRAUDSENT`, `FRAUDSMS`, `NOT_ACCEPTED_RZK`, `PARTSIGNED`, `PROCESSING_RZK`,
`REQUESTED_RECALL`, `RZK_SIGN_ERROR`, `SENDING_TO_RZK`, `SIGNED`,
`TO_PROCESSING_RZK`, `CHECKERROR`.

**Финальные неуспешные — прекратить опрос:** `DELETED`, `INVALIDEDS`, `RECALL`,
`REFUSEDBYBANK`, `REFUSEDBYABS`, `REQUISITEERROR`, `REFUSED_BY_RZK`, `FRAUDDENY`.

**Финальный успешный:** `IMPLEMENTED`.

Как говорить (коротко, по группам):

| Значение | Смысл | Как сказать пользователю |
|---|---|---|
| `CREATED` | документ записан, проверки не выполнялись | «черновик создан, банк ещё не проверял» |
| `SIGNED` / `PARTSIGNED` | подписан / подписан частью подписей | «подписан, ждёт исполнения» / «не хватает подписи — документ не ушёл» |
| `ACCEPTED` / `ACCEPTED_BY_ABS` | принят Банком / принят в АБС | «банк принял документ в обработку» |
| `PROCESSING_RZK` / `DELIVERED_RZK` / `SENDING_TO_RZK` / `TO_PROCESSING_RZK` | движение в системе бизнес-контроля | « идёт контроль, это нормально для крупного/подозрительного платежа» |
| `NOT_ACCEPTED_RZK` / `RZK_SIGN_ERROR` | не прошёл логические контроли / проверка ЭП дала «нет» | «банк не принял: читай `bankComment`» (промежуточный — уточнить у клиента, не повторять создание) |
| `FRAUDSENT` / `FRAUDREVIEW` / `FRAUDSMS` | проверка фрод-мониторинга, может понадобиться sms-пароль | «платёж на проверке у банка; возможно, потребуется подтвердить sms-паролем в СберБизнесе» |
| `FRAUDALLOW` | фрод-проверка пройдена | «прошёл фрод-контроль, идёт дальше» |
| `CARD2` | нет средств, картотека 90902 | «денег на счёте не хватило, платёж в очереди ожидания оплаты» |
| `DELAYED` | обработка приостановлена | «банк приостановил обработку — нужен комментарий из `bankComment`» |
| `CHECKERROR` | сформирован с ошибками в полях | «документ сохранён с ошибками заполнения: правь поля из `checks[]`» |
| `REQUESTED_RECALL` / `RECALL` | запрошен отзыв / отозван | «запрошен отзыв» / «платёж отозван» |
| `IMPLEMENTED` | исполнен | «исполнен» |
| `DELETED` | удалён из действующих | «документ удалён» |
| `REFUSEDBYBANK` / `REFUSEDBYABS` / `REFUSED_BY_RZK` | отвергнут банком / АБС / контролирующей организацией | «отклонён банком» + `bankComment` дословно |
| `REQUISITEERROR` | ошибочные реквизиты | «ошибка реквизитов — проверь счёт/БИК/назначения» |
| `INVALIDEDS` | подпись не верна | «ЭП не прошла проверку — проблема в контуре подписи, не в реквизитах» |
| `FRAUDDENY` | отказ фрод-мониторинга | «отклонён фрод-мониторингом» + `bankComment` |

В примерах схемы ответа встречается и `PROCESSING` — в таблице статусов метода его
нет, поэтому показывай его как есть, без трактовки.

Sandbox-фикстуры (ответ зависит от переданного `externalId`; любое другое значение →
`IMPLEMENTED`):

| `externalId` | `bankStatus` |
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
| `d7a8f2b9-4c3e-4a5f-8b6c-9d1e2f3a4b5c` | ошибка `404.WORKFLOW_FAULT` |

Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/get-payment-state.md

## Счёт на оплату

`GET /fintech/api/v1/payment-invoice/{paymentInvoiceId}/state` → `bankStatus`
из enum (квалификация «финальный/промежуточный» в документации метода не задана —
ниже она наша, и при сомнении показывай значение как есть):

| Значение | Как сказать пользователю |
|---|---|
| `CREATED` | «счёт создан» |
| `PARTSIGNED`, `SIGNED` | «счёт подписан (не полностью / полностью)» |
| `SENT`, `DELIVERED`, `NOT_DELIVERED` | «счёт отправлен контрагенту» / «не доставлен — проверь e-mail/SMS в карточке» |
| `PENDING`, `WAITING`, `RECIPIENT_ACTION_WAITING` | «ждём действия получателя, денег нет» |
| `CLARIFICATION_WAITING` | «получатель запросил уточнения» |
| `RECEIPT_NOTIFICATION_WAITING` | «ждём квитанцию о приёме» |
| `CANCEL_REQUEST_RECEIVED`, `CANCEL_REQUEST_SENT`, `CANCELLED` | «запрошена/отправлена отмена» / «счёт отменён» |
| `PAID`, `CONFIRMED`, `APPROVED`, `COMPLETED` | «оплачено» (уточни, какой именно статус вернул банк) |
| `EXPIRED` | «срок действия счёта истёк — перевыпусти» |
| `REJECTED`, `ERROR` | «отклонён / ошибка» + `bankComment` дословно |
| `DELETED` | «счёт удалён» |

Ссылка на печатную форму живёт `lifeTime` в единицах `lifeTimeUnit`
(`paymentInvoice.link`) — отдавать сразу.
Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/edm/payment-invoice/get-payment-invoice-status.md

## ЭлППВ (электронная препроводительная ведомость)

`GET /fintech/api/v1/encashments/waybill/{externalId}/state`, scope
`ENCASHMENTS_REQUEST`.

| Группа (по документации) | `bankStatus` | Как сказать пользователю |
|---|---|---|
| Промежуточные | `CREATED`, `ACCEPTED`, `IN_PROCESS` | «ведомость создана / принята Банком / обрабатывается» |
| Промежуточные | `RECEIVED_BY_COLLECTOR` | «сумку забрал инкассатор — **отменить уже нельзя**» |
| Промежуточные | `RECEIVED_BY_CC` | «сумка в кассовом центре, идёт пересчёт» |
| Финальные неуспешные | `REJECTED_BY_CLIENT` | «ведомость отменена клиентом» |
| Финальные успешные | `COMPLETED` | «исполнена: пересчитана и подписана бухгалтером» |
| Финальные успешные (по группе в документации) | `UNCOMPLETED` | «не исполнена: сумка не сдана инкассатором или не пришла в КЦ — нужно обратиться в Банк» |

Печатной формы у ЭлППВ нет — не обещай файл и ссылку.
Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/encashment/get-encashment-waybill-state.md

## Задачи на скачивание и статусы файлов

`GET .../files/tasks-for-download/{taskId}` → `state`: `PROCESSING` → `EXECUTED`
(либо `ERROR`, либо `EXPIRED`). Успех — только `EXECUTED`, тогда есть `url` (живёт
24 ч) и `filename`.

`POST /fintech/api/v1/files/downloadState` → `status`:
`PREPARING_FOR_DOWNLOAD` → `READY_FOR_DOWNLOAD`; также `ERROR`, `OUTDATED`,
`SPOILED`, `UNKNOWN_STATUS`.

| Значение | Как сказать пользователю |
|---|---|
| `PROCESSING` / `PREPARING_FOR_DOWNLOAD` | «банк собирает файл, опрашиваю каждые 3 с» |
| `EXECUTED` / `READY_FOR_DOWNLOAD` | «готово, скачиваю сейчас» (ссылка протухнет через 24 ч) |
| `ERROR` | «банк не смог собрать файл — создам задачу заново» |
| `EXPIRED` / `OUTDATED` | «задача просрочена — пересоздаю» (не ошибка банка) |
| `SPOILED` | «файл испорчен — пересоздаю выгрузку» |
| `UNKNOWN_STATUS` | «банк вернул неизвестный статус: `<значение>` + `bankComment`» |

Источники: https://developers.sber.ru/docs/ru/sber-api/specifications/files/task-for-download.md
и https://developers.sber.ru/docs/ru/sber-api/specifications/files/get-download-states.md

## Состояния счетов

`accounts[].state` в `GET /fintech/api/v1/client-info`: `OPEN`, `BLOCKED`,
`RESERVED`, `CLOSED`.

| Значение | Как сказать |
|---|---|
| `OPEN` | «счёт открыт» |
| `BLOCKED` | «счёт заблокирован — платежи не уйдут» + основания (`debitBlocked`, `creditBlocked`, `blockedSums[].cause`, `blockedQueues`) |
| `RESERVED` | «на счёте режим предварительного резервирования — платежи уходят по очереди» |
| `CLOSED` | «счёт закрыт» |

`BLOCKED` — красный флаг перед любым платежом; `blockedQueues=3` означает, что
заблокированы очередности 4–6. Картотека 2 (`cdiCart2DocQnt`, статус `CARD2`) —
это недополученные платежи из-за нехватки средств, а не «ошибка банка».
Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/client-info/get-client-info.md

## Webhook вместо опроса

Если у клиента подключён webhook `wh-payment`, событие приходит **только по финальным
статусам** (`eventType = paydocru.final_status` для набора «Компаниям»,
`b2b2b.paydocru.final_status` — краткий вариант для «Платформам»/«Холдингам»);
промежуточные статусы через него не узнать, поэтому «ждём события» не отменяет один
промежуточный опрос сразу после создания. В `content` есть `bankStatus`,
`bankComment` и `externalId` — статус из вебхура показываем дословно.
Проверяй подключение фактом настроек клиента, а не догадкой: нет webhook → поллинг
`get_state` с интервалом ≥3 с.
Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/payments/wh-payment.md
