# Цепочки домена «выписка» (поля-связки)

Каждая цепочка помечена маркерами шагов. Источники шагов — карточки `methods.md`;
в чате счёт показываем замаскированным (последние 4 цифры), артефакт отдаём файлом.

## Цепочка №1: выписка файлом (печатная форма) — `print_statement.py`

```
[REST] GET /fintech/api/v1/statement/print
       query: accountNumber, statementDate, format[]=PDF|RTF|EXCEL|DOCX,
              needSign?, singleFile?, withAttachments?
       scope GET_STATEMENT_ACCOUNT
   ↓ тело ответа 200 = int64 taskId (не объект! пример 112346493269132)
[REST] GET /fintech/api/v1/files/tasks-for-download/{taskId}   scope FILES
       поллинг: state PROCESSING → ждём ≥1 с (дельта по умолчанию 3 с, ≤5 TPS)
   ↓ state=EXECUTED: {id, filename, url}
[REST] GET {api_base_files}/MultiaccountStatements/v1/statement/download/{fileId}
       fileId = id задачи; octet-stream → сохранить как filename
       (при исполненных операциях за день это .zip: сводный файл + доп. документы)
[ЧЕЛОВЕК] открыть файл; сказать, в каком формате он запрошен (формат известен только
          из шага 1)
```

Поля-связки: `taskId` (тело шага 1) → path-параметр шага 2 → `id`/`filename`/`url`
шага 2 → `fileId` и имя файла шага 3. Формат артефакта известен только из шага 1 —
запоминать его с самого начала (в ответе задачи расширения может не быть).

Ветки отказа:
- `state=EXPIRED` (или `url` старше 24 ч) → «задача просрочена, пересоздай», поллинг
  не повторяет старую задачу.
- `state=ERROR` → показать `message` дословно (через mask), предложить пересоздать.
- 404 на `/v1/files/tasks-for-download/…` → в docs есть второй путь,
  `/v1/statement/tasks-for-download/{taskId}` (оба задокументированы; **рабочий
  уточняется прогоном** и фиксируется здесь ниже).
- Скачивание не прошло (хост `apifiles` недоступен / сертификат не проходит) →
  откат на цепочку №2 (печатная форма одной операции, base64 в теле) либо отдать
  человеку `url` из шага 2 («ссылка живёт 24 ч, качай сразу с mTLS-клиента»).

### Статус прогона на стенде (заполняется первым прогоном, evals/statement.md)
- [ ] `/v1/files/tasks-for-download` vs `/v1/statement/tasks-for-download` — рабочий путь: …
- [ ] `apifiles` (`SBERAPI_APIFILES_BASE`) с ифт-стенда: проходит / недоступен (тогда
      основной путь для стенда — `url` задачи или откат №2): …
- [ ] архив при исполненных операциях получен: …

## Цепочка №1-экспорт: выписка для 1С/банковского клиента

Шаг 1 заменяется: `GET /fintech/api/v1/statement/files?accountNumber&format=1C|MT940|camt053&statementDate&encoding=DOS|WINDOWS|UTF8`
(параметры — в порядке модели запроса). Дальше taskId-цикл цепочки №1.
Экспорт — текстовые файлы; `encoding` влияет на кириллицу в 1C/MT940.

## Цепочка №2: печатная форма одной операции — `decode_transaction_print.py`

```
[MCP] statement.get_rur_transactions(accountNumber, statementDate, page=1)
      → найти операцию (сумма/контрагент), взять её id
[REST] GET /fintech/api/v2/statement/transactionId  (id, accountNumber, operationDate)
       scope GET_STATEMENT_ACCOUNT + GET_STATEMENT_TRANSACTION — полные реквизиты
[REST] GET /fintech/api/v2/statement/transactionId/print
       (id, accountNumber, operationDate, format=PDF|EXCEL|DOCX|RTF)
   ↓ 200 {"file": base64}
[REST] распаковать base64 → файл operation-<id>.<ext>   (отдельный хост не нужен)
```

## Цепочка №3: быстрые ответы без файлов (только MCP)

- «Итоги дня/остаток» → `statement.get_summary(accountNumber, statementDate)`.
- «Операции за дату» → `statement.get_rur_transactions(…, page)`; страницу не
  назвали — передаём `1`; следующая — только по `links.next`.
- «Что изменилось с утра» → `statement.get_rur_increment(lastModifyDate, …)`;
  после ответа сохранить время запроса для следующего инкремента.

## Лимиты и TTL (для всех цепочек)

- Группа методов выписки — 5 TPS; поллинг ≥1 с, дельта 3 с; 429 — снизить частоту.
- `url` задачи живёт 24 ч — качать сразу.
- История: 5 лет + текущий год; будущая дата — `WORKFLOW_FAULT`.
