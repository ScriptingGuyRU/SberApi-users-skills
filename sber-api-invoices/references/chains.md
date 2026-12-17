# Цепочки домена «счета на оплату» (поля-связки)

Сквозной идентификатор — `paymentInvoiceId` (UUID): его даёт создающий метод, по нему
читают ссылку на печатную форму и статус. В чате счёт показываем замаскированным
(последние 4 цифры), `bankComment`/`cause`/`message` — дословно, токен — никогда.

## Цепочка №1: выставить счёт и отдать ссылку (главный сценарий)

```
[ЧЕЛОВЕК] данные получателя: account (^[0-9]{20}$), bic (^[0-9]{9}$),
          bankAccount опционально; валюта (^[A-Z]{3}$), дата выставления
[ЧЕЛОВЕК] позиции: name, quantity > 0, price >= 0, amount = quantity * price,
          unit{name} + unit{code 0–99999 — код ОКЕИ}   ← здесь [БЛОКНЕР] ОКЕИ
[БЛОКНЕР] ОКЕИ: в разделе dicts справочника ОКЕИ нет (BIC, ClearingStructure,
          Country, CurDict, MzpCardType, SalType, SwiftBic, VOCodes) → код единицы
          берём из данных пользователя/его классификатора, наугад не подставляем;
          скрипт на это не заводится — шаг остаётся диалогом
[ЧЕЛОВЕК] корректировка сумм: пересчёт totalAmount = Σ services[].amount,
          totalVatAmount = Σ services[].vatAmount (ставки 0|5|7|10|20|22)
Самовалидация перед записью — таблицей required/условных полей
(references/methods.md): payerRequisites.type → inn 10 (юр)/12 (ИП, физ), kpp 9
(только юр), legalName (юр/ИП), lastName+firstName (физ); sendEmail=true → email
(до 3 через запятую, ≤1000) обязателен; sendSms=true → phoneNumber
(^[0-9]{10,15}$) обязателен; totalAmount = Σ services[].amount.
[ЧЕЛОВЕК] сводка (получатель, позиции, итого, НДС, кому отправляем) → «да»
[MCP]     invoice.create(payeeRequisites, issueDate, services, totalAmount,
          currency, payerRequisites[, email/sendEmail][phoneNumber/sendSms])
   ↓ paymentInvoiceId (UUID)  — в REST-версии он же в заголовке ответа
     X-Request-Statistics-External-Id; там же 201 {docNumber, bankStatus,
     externalPrintLink{link, lifeTime, lifeTimeUnit}}
[REST]    python scripts/invoice_link.py <paymentInvoiceId>
          GET /fintech/api/v1/payment-invoice/{paymentInvoiceId}
          заголовок X-Rq-Uid: uuid4 скрипта (обязателен методом)
   ↓ {"link": …, "ttl": "72 hour", "status": "SENT"} + uploadedDocId;
     lifeTime<=0 / неизвестная единица / дедлайн прошёл / bankStatus EXPIRED →
     «Внимание: ссылка могла истечь … пересоздай счёт» (не «ошибка банка»)
[ЧЕЛОВЕК] отдать ссылку сразу и назвать TTL; после истечения — перевыпустить счёт
[MCP]     invoice.get_state(paymentInvoiceId) — поллинг ≥3 с, ≤5/с, до финала
```

Поля-связки: `paymentInvoiceId` → `GET /payment-invoice/{id}` (блок
`externalPrintLink`/`link` + `uploadedDocId` + `bankStatus`) →
`GET /payment-invoice/{id}/state` (`bankStatus`) → `invoice.get_state` (MCP, тот же id).
`uploadedDocId` — идентификатор загруженного документа, если счёт пришёл файлом; к
ссылке отношения не имеет. `docNumber` — номер счёта для человека, не ручка запроса.

Ветки отказа:
- `400 VALIDATION_FAULT` — показать `checks[]`/`fieldNames` дословно, чиним поля;
  повтор создающего запроса только после сверки (см. ниже).
- Обрыв сети после `invoice.create` — unknown-result: НЕ повторяем создание вслепую
  (будет второй счёт). Сверяемся: в REST-ответе создания `paymentInvoiceId` лежит в
  заголовке `X-Request-Statistics-External-Id`; если заголовка нет — ищем счёт по данным
  пользователя (`GET /payment-invoice/{id}`/`state`), и только при «не найден» создаём
  заново.
- `403 ACTION_ACCESS_EXCEPTION` — в scope нет `BILL_INVOICE` → повторная авторизация.
- `404` на чтении — «счёт не найден», сверить `paymentInvoiceId`, а не «ошибка банка».
- Ссылка протухла (`lifeTime` вышел, `bankStatus=EXPIRED`) — «пересоздай счёт»,
  ссылку не пересказывать.

## Цепочка №2: оплатить входящий счёт (пишущая ветка — её ведёт агент)

```
[MCP] invoice.get_details(paymentInvoiceId)  (или REST GET /payment-invoice/{id})
   ↓ paymentInvoice: direction=INCOMING, services[], totalAmount, currency,
     payeeRequisites, costToPay, bankStatus
[ЧЕЛОВЕК] сверка данных счёта (кому, сколько, за что, остаток к оплате) → «да»
[REST] POST /fintech/api/v1/payments/from-invoice   (scope PAY_DOC_RU_INVOICE;
       свободные реквизиты — -any/PAY_DOC_RU_INVOICE_ANY; бюджетные —
       -budget/PAY_DOC_RU_INVOICE_BUDGET с departmentalInfo)
       тело: externalId (новый UUID), date, amount, purpose, payeeAccount, …
   ↓ 201 Payment {externalId, bankStatus, bankComment, amount (строкой)}
[MCP] rur_payment.get_state(externalId) — поллинг ≥3 с, ≤5/с
   ↓ CREATED/ACCEPTED/SIGNED — черновик/подпись; IMPLEMENTED — исполнен;
     CARD2 — нет средств (картотека 2); REQUISITEERROR/REFUSEDBYBANK — bankComment дословно
```

Цепочка статусов платежа — та же, что в домене платежей (карточка-дубликат ниже);
импорта из соседнего скилла нет (R3), поля берём из этой карточки.
Подпись — человек в СберБизнесе (или QR, если режим подписи «Единственная подпись»):
агент называет `CREATED` черновиком, а не оплатой. Счёт становится оплаченным только
по статусу банка (`PAID`/`CONFIRMED`/`APPROVED`/`COMPLETED`), который читаем
`invoice.get_state` — не по факту создания платёжки.

Дубликат-карточка (для самодостаточности скилла): `GET /fintech/api/v1/payments/{externalId}`
и `GET /fintech/api/v1/payments/{externalId}/state` (scope `PAY_DOC_RU`, `bankStatus` +
`bankComment`), источник —
https://developers.sber.ru/docs/ru/sber-api/specifications/payments/get-payment.md и
https://developers.sber.ru/docs/ru/sber-api/specifications/payments/get-payment-state.md.

## Цепочка №3: «сколько счетов оплачено»
```
[MCP] invoice.get_state(paymentInvoiceId) × N   (или [REST] GET /payment-invoice/{id}/state)
   ↓ bankStatus по каждому счёту
Таблица человеку: номер счёта (docNumber) | сумма (totalAmount) | bankStatus |
                  как сказать (PAID/CONFIRMED/APPROVED/COMPLETED — «оплачено»,
                  SENT/PENDING/WAITING — «отправлен, оплаты нет»,
                  EXPIRED — «просрочен, перевыпустить»,
                  REJECTED/ERROR — «отклонён» + bankComment дословно)
```
Списка счетов ни MCP-сервер, ни REST-методы домена не отдают: на входе — известные ids.
«Покажи все неоплаченные» — `[БЛОКНЕР]`: ids берём из нашего журнала
созданий/входящих документов, а не «догадываемся»; при пустом списке — так и сказать.

## Лимиты, TTL и честные блокнеры
- `invoice.get_state` / `GET .../state` — ≤5 запросов/с, дельта по умолчанию 3 с;
  остановка на финальном статусе.
- Ссылка `link.link` живёт `lifeTime` в единицах `lifeTimeUnit` (пример 72 `hour`) —
  отдаём сразу, TTL называем вслух; `url` задачи на скачивание (домен выписок) — 24 ч.
- Хост ссылки (`efs-sbbol-…testsbi.sberbank.ru:9443` в примере ответа) — не API-хост:
  она открывается в браузере получателя/пользователя, а не качается по mTLS.
- ОКЕИ — `[БЛОКНЕР]` (см. цепочку №1): кода единицы в `dicts` нет.
- Черновик ≠ исполнено: `from-invoice*` создаёт платёж-черновик; счёт «оплачен» только
  по `bankStatus` счёта.
- Пустой `totalVatAmount` при ставках 0 — норма; ненулевой при «НДС нет» — ошибка наша,
  ловится самовалидацией до записи.

### Статус прогона на стенде (заполняется первым прогоном, evals/invoices.md)
- [ ] `invoice.create` на песке создал счёт, `paymentInvoiceId` получен: …
- [ ] `GET /fintech/api/v1/payment-invoice/{id}` отдал блок ссылки (`externalPrintLink`
      или `link`) с `lifeTime`/`lifeTimeUnit` + `uploadedDocId`: …
- [ ] `X-Rq-Uid` обязателен на чтение (без него банк ответил 400 — проверить и записать
      `cause`): …
- [ ] `POST /fintech/api/v1/payments/from-invoice` создал черновик (scope
      `PAY_DOC_RU_INVOICE` на ссылке авторизации есть/нет): …
- [ ] ссылка открылась в браузере до истечения TTL: …
