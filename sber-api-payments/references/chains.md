# Цепочки домена «платежи» (поля-связки)

Главная цепочка коллекции. Сквозной идентификатор — `externalId`: мы его генерируем
(`scripts/make_external_id.py`, UUID v4) и несём через все шаги; один UUID = один
платёж. В чате счёт показываем замаскированным (последние 4 цифры), `bankComment`
и `cause` — дословно.

## Цепочка №7: платёж контрагенту с QR-подписью — главный сценарий

```
[MCP] accounts.get_list(accountNumbers?, status, includeBlocks)   (сервер client-info)
      контекст счетов; блокировки = красный флаг, платёж не уйдёт — сначала чиним их
[MCP] correspondent_rur.get(searchCriteria)   ИНН 10/12 | ФИО | наименование
   ↓ карточка контрагента: номер счёта, БИК, корсчёт, наименование банка
[ЧЕЛОВЕК] показать найденного контрагента и счёт, получить подтверждение
[REST] python scripts/make_external_id.py  → новый UUID v4 (один UUID = один платёж)
[ЧЕЛОВЕК] сводка (сумма, счёт плательщика, контрагент, назначение) → «да»
[MCP] rur_payment.create_invoice(externalId, amount, purpose, payee*)
   ↓ это ЧЕРНОВИК; подпись — человек в СберБизнес
      развилка подписи:
      (a) [ЧЕЛОВЕК] пауза «подпишите в СберБизнес — скажите, когда подпишете»
      (b) [REST] python scripts/qr_confirm.py <externalId…≤5>
          POST /fintech/api/v1/payments/qr-confirm  (scope PAY_DOC_RU)
             body {"externalDocIds": [1–5 UUID]}
   ↓ 200 {operationId, qrCodeLink, qrCodeData, qrCodeImageBase64,
          timeToLiveTotal, timeToLiveLeft}
          PNG → out/qr-<operationId>.png, показать сразу, назвать TTL;
          подписать может только режим «Единственная подпись»
[MCP] rur_payment.get_state(externalId)   поллинг каждые ≥3 с, ≤5/с
   ↓ промежуточные (CREATED/ACCEPTED/SIGNED/PROCESSING_RZK/CARD2/DELAYED…) — ждём;
     финал (IMPLEMENTED / DELETED/REFUSEDBYBANK/REQUISITEERROR/INVALIDEDS/FRAUDDENY) —
     стоп; при CHECKERROR/REQUISITEERROR показать bankComment дословно
[REST] «покажи платёжку» → карточка платежа GET /fintech/api/v1/payments/{externalId}
       (полные реквизиты) + печатная форма операции transactionId/print (base64→файл)
```

Поля-связки: `externalId` (наш UUID) → `create_invoice` → `get_state(externalId)` →
`qr-confirm.externalDocIds[]` (те же id, ≤5) → `GET /payments/{externalId}` (сверка
реквизитов) → `id` операции из выписки (дата платежа из `Payment.date`) → форма.
`operationId` ответа qr-confirm — идентификатор запроса QR (имя PNG-артефакта), НЕ
платежа.

Ветки отказа:
- Таймаут/обрыв после `create_invoice` — unknown-result: НЕ повторяем создание,
  сверяемся `get_state` по тому же `externalId`; документ мог встать.
- 403 `ACTION_ACCESS_EXCEPTION` на qr-confirm — тип подписи НЕ «Единственная
  подпись» или в scope нет `PAY_DOC_RU`; вариант (a) — пауза в СберБизнесе.
- 404 `DATA_NOT_FOUND_EXCEPTION` — черновика с таким `externalId` нет (создание не
  прошло); начинаем с шага генерации UUID заново, старый id не переиспользуем.
- QR протух (`timeToLiveLeft` истёк) — «пересоздаю QR», не «ошибка банка».
- `CARD2` — нехватка средств: платёж в картотеке 2, деньги дождутся поступления;
  отмена/повтор — решение человека.

## Связь со status-поллингом и webhook
- Поллинг `get_state`: интервал ≥3 с (защитный пол ≥1 с), группа ≤5 rps;
  останавливаемся на финальном значении enum — дальше история недоступна,
  это не «допросить ещё».
- Webhook `wh-payment` (`paydocru.final_status`, только финалы): подключён —
  финальный статус берём из события и поллинг не ведём; не подключён (детект —
  по факту настроек клиента) — поллинг. Один проверочный `get_state` сразу после
  создания нужен в любом случае: промежуточные статусы вебхук не присылает.

## Поиск контрагента без MCP (деградация/альтернатива)
```
[REST] GET /fintech/api/v1/correspondents/rur?page=   scope GET_CORRESPONDENTS
   ↓ correspondents[] {name, inn, kpp, accountNumber, bankBic, bankName,
                       bankCorrAcct, remark, signed}, листание по _links
[REST] GET /fintech/api/v1/dicts?name=BIC|SwiftBic|Country|VOCodes
   ↓ archive = zip в base64 — распаковать, достать реквизиты банка
```

## «Покажи платёжку» (печатная форма одной операции — дубликат подхода statement)
```
[MCP] rur_payment.get_state(externalId) → финальный IMPLEMENTED (иначе формы нет)
[MCP] statement.get_rur_transactions(accountNumber, дата платежа, page=1)
      → id исполненной операции (домен выписок; карточка продублирована здесь)
[REST] GET /fintech/api/v2/statement/transactionId/print?id&accountNumber&operationDate&format=PDF
   ↓ 200 {"file": base64} → файл operation-<id>.pdf   (скрипт decode_transaction_print.py
      лежит в sber-api-statement; здесь — тот же curl-шаг и распаковка вручную)
```
Отсылка текстом, импорта из соседнего скилла нет (R3): без него шаг выполняется
curl-командой из блока деградации SKILL.md.

## Лимиты, TTL и честные блокнеры
- `get_state` — ≤5 запросов/с; дельта по умолчанию 3 с.
- QR: до 5 документов, TTL `timeToLiveLeft` секунд (пример 300) — показывать сразу;
  подписать может только «Единственная подпись».
- Истории платежей нет ни в MCP (`get_state`), ни в REST (`/payments/{externalId}`
  отдаёт только документы по нашим id) — список операций за период дают выписки.
- Черновик ≠ исполнено: `create_invoice` возвращает документ, деньги не двигались.
- `amount` банк отдаёт строкой — конвертировать явно.

### Статус прогона на стенде (заполняется первым прогоном, evals/payments.md)
- [ ] qr-confirm на песке (фикстура `739b63f1-…`) вернул PNG в `qrCodeImageBase64`: …
- [ ] MCP `rur_payment.create_invoice` — черновик виден в СберБизнесе, `get_state`
      отдаёт `CREATED` до подписи: …
- [ ] webhook `wh-payment` на стенде подключён/нет (детект зафиксирован): …
