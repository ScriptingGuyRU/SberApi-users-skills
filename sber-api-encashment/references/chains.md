# Цепочки домена «инкассация» (поля-связки)

Шаги помечены маркерами `[MCP]` / `[REST]` / `[ЧЕЛОВЕК]` / `[БЛОКНЕР]`. Источники шагов —
карточки `methods.md`. В чате реквизиты (счёт, ИНН) показываем замаскированными
(последние 4 цифры), если целиком не просили; `bankComment`/`cause`/`message` — дословно;
токен — никогда.

Сквозные идентификаторы: `contractId` (договор) → `ino`/`inc` (объект) → `externalId`
(ведомость). Каждый — своего метода, подставлять вместо него «похожий» номер нельзя.
Пути в цепочках сокращены: `/v1/encashments/…` означает
`/fintech/api/v1/encashments/…` (полные пути — в `methods.md`).

## Цепочка №1: «какие у нас договоры и точки» — только MCP
```
[MCP] encashment.get_contracts_list(page=1[, isActual][, beginDateFrom, beginDateTo])
   ↓ contracts[]{contractId, contractNumber, contractDateBegin, contractStatus
     WORKS|CLOSED, services[]{serviceName}} + _links[]{href, rel=next|prev}
[MCP] encashment.get_objects_list_by_contract(contractId, page=1[, isActual])
   ↓ objects[]{objectName, objectAddress, contracts[]{contractId, contractStatus,
     objectStatus, services[]{serviceName, INC, INO}}}
[ЧЕЛОВЕК] таблица: номер договора | статус | объект | адрес | INO/INC | статус объекта
```
- `page` обязателен обоими тулами — пользователь страницу не назвал → `1`. Дальше идём
  только по `links`/`_links`, а не перебираем числа.
- `contractId` берём строго из ответа первого тула.
- Лимит: ≤5 вызовов/с.
- `[БЛОКНЕР]` ветки нет, если сервер подключён; если MCP-сервер инкассации в агент не
  подключён (нет `MCP_COMMON`+`MCP_ENCASHMENT` в scope либо клиент не передаёт клиентский
  TLS-сертификат) — те же два шага делаем REST-версией (цепочка №2, шаги 1–2) или
  отдаём curl человеку.

## Цепочка №2 (полный путь домена): договоры → объекты → счёт зачисления → ЭлППВ → статус → отмена
```
[REST] GET /fintech/api/v1/encashments/contracts?page=1[&isActual][&beginDateFrom&beginDateTo]
       scope ENCASHMENTS_REQUEST
   ↓ contracts[].contractId, contractStatus (WORKS|CLOSED), services[].serviceName
[REST] GET /fintech/api/v1/encashments/contracts/{contractId}/objects?page=1[&isActual]
   ↓ objects[].objectName/objectAddress, contracts[].objectStatus,
     services[].INO, services[].INC          ← отсюда берём ino и inc
[REST] GET /fintech/api/v1/encashments/object?ino=<INO>[&inc=<INC>]
   ↓ {ino, inc, objectName, objectAddress, payerBankBic, payerBankName,
      availableAccounts[]{account, bic, bankName}}   ← из этого собирается
                                                        sumByAccounts[] и payerBank*
                                                        (Bic/Name)
[БЛОКНЕР] POST /fintech/api/v1/encashments/waybill — создание ЭлППВ требует дайджеста и
          ЭП (digestSignatures[]: certificateUuid + base64Encoded, 1–2 подписи). Это
          крипто-контур интеграции (скилл интеграции/КЭДО), а не SBERAPI_*: агент без
          контура сюда не идёт и подпись не «дорисовывает». Что агент делает до блокнера —
          считает сумму описи (Σ nominal×quantity по cashType), сверяет разбивку по
          счетам и кассовым символам, готовит поля запроса и показывает сводку человеку.
   ↓ (при наличии крипто-контура) {externalId, bankComment}
[REST] python scripts/waybill_state.py <externalId>
       GET /fintech/api/v1/encashments/waybill/{externalId}/state
   ↓ {bankStatus, bankComment} — поллинг ≥3 с, ≤5/с, до финального статуса
[ЧЕЛОВЕК] решение об отмене: только пока статус ДО `RECEIVED_BY_COLLECTOR`
[БЛОКНЕР]/[ЧЕЛОВЕК] POST /fintech/api/v1/encashments/waybill/cancel
       тело: externalId, comment, cancelPerson, digestSignatures[] (свой дайджест:
       cancelPerson, comment, externalId — порядок фиксирован)
   ↓ {externalId, bankComment} → финальный статус читаем снова /state
```

Поля-связки: `contractId` (шаг 1) → path шага 2; `INO`/`INC` из `services[]` шага 2 →
query шага 3; `availableAccounts[].account/bic/bankName` + `payerBankBic`/`payerBankName`
шага 3 → `sumByAccounts[]`, `payerBankBic`, `payerBankName` шага создания;
наш `externalId` (uuid) → статус, детальная форма и отмена.

Ветки отказа:
- `403 ACTION_ACCESS_EXCEPTION` — в scope нет `ENCASHMENTS_REQUEST` (REST) или
  `MCP_ENCASHMENT` (MCP) → повторная авторизация; в песочнице тот же cause симулируется
  `page=88`, а `page=98` — «только по собственной организации».
- `404`/`DATA_NOT_FOUND_EXCEPTION` на договорах/объектах — «не найдено», сверить id и
  `isActual` (закрытые точки из выборки выпадают), а не «ошибка банка».
- `ino=400`-фикстура (`VALIDATION_FAULT`, «Найдено более одного объекта.») — уточнить
  `inc`: один `ino` может давать несколько объектов.
- Обрыв сети после создающего запроса — unknown-result: вслепую не повторяем (будет
  вторая ведомость), сначала `GET .../waybill/{externalId}/state` по нашему `externalId`
  (один UUID = один документ).
- `WORKFLOW_FAULT` на подписи в песочнице — фикстура `base64Encoded="INVALIDEDS"` или
  чужой `certificateUuid`; в проде это проблема крипто-контура, а не реквизитов.

## Цепочка №3: «статус предания / где сумка»
```
[REST] python scripts/waybill_state.py <externalId>
   ↓ {"external_id", "bank_status", "bank_comment"} + «Как сказать: …» + «Отмена: …»
[REST] (нужны детали) GET /fintech/api/v1/encashments/waybill/{externalId}
   ↓ number, date, objectCode, sumByAccounts[], currencyNominalValues[],
     receivingInventoryByCollectorData{receivingDateTime, collector},
     inventoryCancelData{cancelDateTime, cancelPerson}
```
- Промежуточный статус (`CREATED`, `ACCEPTED`, `IN_PROCESS`, `RECEIVED_BY_COLLECTOR`,
  `RECEIVED_BY_CC`) — «ждём», не «исполнено»; `COMPLETED` — «исполнена: пересчитана и
  подписана бухгалтером»; `UNCOMPLETED` — «не исполнена: сумка не сдана или отсутствует
  при приёме в КЦ — обратись в Банк» (в docs он в группе «окончательные успешные» — это
  группировка документации, смысл читаем из `bankComment` дословно).
- Незнакомый enum — скрипт печатает статус как есть + предупреждение «его нет в карточке
  метода» и не падает (код выхода 0).
- Кто забрал сумку и когда — только детальная форма, `/state` этих полей не отдаёт.

## Цепочка №4: «отмени предание» (правильный порядок — сначала статус)
```
[REST] python scripts/waybill_state.py <externalId>      ← обязательный первый шаг
   ↓ bank_status
  ├ CREATED / ACCEPTED / IN_PROCESS → отмена ещё возможна
  │    [ЧЕЛОВЕК] сводка (externalId, номер сумки, дата, объект, причина отмены) → «да»
  │    [БЛОКНЕР]/[ЧЕЛОВЕК] POST /fintech/api/v1/encashments/waybill/cancel
  │      (digestSignatures по дайджесту cancelPerson/comment/externalId)
  │    [REST] python scripts/waybill_state.py <externalId> — финальный REJECTED_BY_CLIENT
  ├ RECEIVED_BY_COLLECTOR / RECEIVED_BY_CC → «отменить нельзя: сумку уже принял
  │    инкассатор» — обращения в Банк/отделение, повторных попыток отмены нет
  └ COMPLETED / UNCOMPLETED / REJECTED_BY_CLIENT → «отменять нечего», финальный статус
```
- Правило метода дословно: «Отмена ЭлППВ доступна только до достижения статуса
  `RECEIVED_BY_COLLECTOR`. После присвоения ЭлППВ статуса `RECEIVED_BY_COLLECTOR` отмена
  становится невозможной». Поэтому статус-чек стоит **перед** решением, а не после.
- Отмена — пишущая операция с ЭП: из скрипта не делается (правило 10 коллекции).
- `REJECTED_BY_CLIENT` считаем статусом банка, а не фактом отправки запроса на отмену.

## Статусы — «как сказать»
Полная таблица (enum + группа по документации + формулировка + можно ли отменить) —
`methods.md`, раздел «Таблица статусов ЭлППВ». Здесь достаточно помнить:
`CREATED`/`ACCEPTED`/`IN_PROCESS` — документ живёт, сумка ещё не у инкассатора, отмена
доступна; `RECEIVED_BY_COLLECTOR`/`RECEIVED_BY_CC` — отмены нет;
`COMPLETED`/`UNCOMPLETED`/`REJECTED_BY_CLIENT` — финал, опрос прекращаем.

## Печатной формы нет
Ни MCP-сервер, ни REST-методы домена не отдают файл, PDF, ссылку или QR на ЭлППВ —
печатных/файловых методов в домене не существует (в отличие от выписок и счетов).
«Распечатай ведомость» → так и сказать: «файла ведомости API не отдаёт»; что можно —
таблица статуса + детальной формы, либо человек печатает документ в СберБизнесе.
Выписку по факту инкассации (зачисление наличной выручки) ищут в домене выписок, не здесь.

## Лимиты, TTL и что решает только прогон
- ≤5 запросов/с и на MCP-тулы, и на REST-поллинг; дельта статуса по умолчанию 3 с;
  финальный статус — остановка, зацикливания нет.
- Артефактов с TTL в домене нет (нечать и не скачиваем) — единственный «сгорающий» смысл —
  окно отмены до `RECEIVED_BY_COLLECTOR`.
- `amount`/`sum` в описях — number; `nominal` в примерах docs с 2 знаками (`5000.00`);
  сверять суммы должен человек, скрипт арифметику над деньгами не решает.

### Статус прогона на стенде (заполняется первым прогоном, evals/encashment.md)
- [ ] `encashment.get_contracts_list(page=1)` отдал договоры; фактические ключи ответа: …
- [ ] `encashment.get_objects_list_by_contract`: принимает ли живой сервер `contractId`
      (в опубликованной схеме его нет) — фактический `inputSchema` из `tools/list`: …
- [ ] тип `page` в `tools/list` (`string` с `minimum: 1` в docs) — что принимает сервер: …
- [ ] `GET /v1/encashments/contracts?page=1` и `.../contracts/{id}/objects?page=1` прошли
      (scope `ENCASHMENTS_REQUEST` есть/нет): …
- [ ] `GET /v1/encashments/object?ino=3325355` (фикстура: 1 счёт) и `3325356`
      (несколько счетов) отдали `availableAccounts[]`: …
- [ ] `GET .../waybill/{externalId}/state` на фикстурах: `d6177171…` → `CREATED`,
      `a2e6818e…` → `REJECTED_BY_CLIENT`, `09fa985c…` → `COMPLETED`,
      `336ff88e…` → `UNAVAILABLE_RESOURCE_EXCEPTION`, другое → `DATA_NOT_FOUND_EXCEPTION`
      (записать HTTP-коды, которые песочница даёт для каждого cause): …
- [ ] есть ли на стенде ведомость в статусе до `RECEIVED_BY_COLLECTOR` для проверки
      отмены; если нет — фиксируем `BLOCKED` (не провал скилла): …
- [ ] крипто-контур (дайджест/ЭП) для `POST .../waybill` подключён/нет: …
