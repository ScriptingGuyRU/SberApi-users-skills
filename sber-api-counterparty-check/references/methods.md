# Методы домена «проверка контрагента» (карточки)

Пересказ своими словами; дословно — только пути, поля/типы, enum, имена scope, коды
ответов и sandbox-фикстуры (публичная раздача). В шапке каждой карточки — официальный
`.md`-источник: он отдаёт полные схемы (обычная HTML-страница сворачивает «Адрес запроса»).

Домен **REST-only**: ни один из шести MCP-серверов МСП инструментов по проверке
контрагента не отдаёт (`assets/sources/mcp-servers.json`), поэтому «светодиоды» и
PDF-отчёт читаются только REST-цепочкой. Артефакт домена — **файл PDF**; сами
показатели — данные.

> **Дисклеймер (правило 8 онбординга).** Ответы `traffic-lights` и PDF-отчёт — это
> показатели Банка из продукта «Безопасный бизнес». Они **не являются юридической,
> налоговой, кредитной или инвестиционной оценкой** контрагента и не заменяют проверку
> контрагента. Скилл показывает `levelSystemName`/`levelDescription`/`hintText`
> дословно и **не выносит вердиктов** «надёжный / ненадёжный», «можно платить / нельзя».
> Решение о сделке принимает человек.

Цепочка (реализована в `scripts/risk_report.py`, ровно три вызова, без повторов):

```
POST /fintech/api/v1/sberrating/traffic-lights   -> показатели (данные)
POST /fintech/api/v1/sberrating/report/link      -> externalLink (абсолютная ссылка)
GET  /fintech/api/v1/sberbusinessapi/sberrating/files/download-file/{random}/{fileId}
                                                   -> 200 бинарный PDF | 204 файла нет
```

Поля-связки: `inn` (+ опционный `kpp`) шага 1 и 2 — одни и те же реквизиты;
`externalLink` шага 2 распаковывается в path-параметры `{random}` и `{fileId}` шага 3.

---

## REST: показатели по контрагентам («светодиоды»)
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/traffic-lights/traffic-lights-post.md
- `POST /fintech/api/v1/sberrating/traffic-lights`
  (песок `https://fintech-test.sberbank.ru:9443`, пром `https://fintech.sberbank.ru:9443`)
- Scope: `SBERRATING_TRAFFIC_LIGHT`. `403 ACTION_ACCESS_EXCEPTION` = сервиса нет в `scope`
  ссылки авторизации → повторная авторизация с расширенным набором, а не «банка нет».
- Заголовок: `Authorization` (string, обязателен) — токен организации.
- Тело (`ExternalTrafficLightRq`): `organizations` — массив (`ExternalOrganizationKey`),
  в элементе `inn` (string) и `kpp` (string). **`required` в схеме не объявлен ни для
  одного поля тела**, оба поля помечены `nullable: true`, а сам элемент массива —
  `nullable: true`; обязательным схема объявляет только само тело запроса.
  В скрипте ИНН требуем мы (следующий метод его требует явно) и просим 10 или 12 цифр
  как **предупреждение формата**, а не как отказ — паттерна в контракте нет.
- Ответ `200` (`ExternalTrafficLightRs` = `ExternalBaseResponse` + `ExternalTrafficLightMessage`):
  - `warning` — string ≤4000, `nullable` («Предупреждение, если что-то пошло не так»);
  - `message` — объект (`nullable: true`), в нём:
    - `description` — string ≤4000 («Описание продукта»);
    - `organizations[]` (`ExternalOrganizationRating`) — `inn`, `kpp` (оба `nullable: true`)
      и `indicators[]` (`ExternalIndicatorEntry`):
      | Поле | Тип | Дословное описание из контракта |
      |---|---|---|
      | `indicatorSystemName` | string ≤100 | Системное имя показателя |
      | `indicatorName` | string ≤100 | Отображаемое имя показателя |
      | `levelSystemName` | string ≤100 | Цвет показателя |
      | `levelDescription` | string ≤100 | Текст цвета показателя |
      | `hintText` | string ≤4000 | Текст раздела показателя |
  - **Организации лежат в `message.organizations`, а не на верхнем уровне** (расхождение
    с постановкой задачи зафиксировано в отчёте по задаче; скрипт читает и вложенный
    блок, и `organizations` верхнего уровня как фолбэк, а наружу отдаёт тело ответа
    целиком, без переупаковки).
- Значений `levelSystemName` и `levelDescription` в контракте **не перечислены** (enum
  не опубликован, объявлен только `string ≤100`): показываем пришедшее слово как есть,
  «красный = плохо» не утверждаем. Расшифровки цвета, если человек спрашивает, — из его
  же `levelDescription` и `hintText`.
- Ошибки по контракту: `400`/`500`/`503` — модель `ExternalBaseResponse` (только `warning`).
  **`401`/`403` в перечне кодов этого метода не опубликованы**: они приходят по общему
  контрактному описанию платформы (`Notice` = `cause`, `message`, `referenceId` —
  `sber-api-common/references/oshibki.md`), и разбор `403` по имени scope — наша
  расшифровка этого общего описания, а не строка из карточки метода.
- Лимит: ≤5 запросов/с (правило 1 коллекции). Массив `organizations` допускает несколько
  контрагентов за запрос; в скрипте — один (чтобы сводка и PDF относились к одному лицу).
- Sandbox: **любая корректная пара ИНН/КПП** даёт ответ «как будто организация реально
  существует в базе»; при нескольких организациях в запросе **порядок в ответе
  произвольный** — не сопоставлять элементы по индексу, только по `inn`/`kpp`.

## REST: ссылка на PDF-отчёт
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/pdf-printform/post-report-link.md
- `POST /fintech/api/v1/sberrating/report/link`
- Scope: `SBERRATING_REPORT_LINK`.
- Тело (`ExternalReportLinkRq`): **`required: ["inn"]`**; `inn` — string, `nullable: false`;
  `kpp` — string, `nullable: true` (то есть поле может быть передано как `null`).
- Ответ `200` (`ExternalReportLinkRs`): `externalLink` — string, `nullable: false`,
  «Абсолютная ссылка на скачивание файла PDF-отчета».
- **`TTL` ссылки в контракте не опубликован** (ни `lifeTime`, ни `lifeTimeUnit`, ни
  `expireDate` в ответе нет): значит ссылку нельзя ни откладывать, ни пересказывать
  человеку «она потом заработает» — скачиваем сразу тем же прогоном. Если между шагами
  прошёл час — считать, что ссылки может не быть, и переспрашивать, а не утверждать.
- Ошибки: `400`/`500`/`503` (`ExternalBaseResponse` = `warning`), плюс `401`/`403` Notice.
- Sandbox: та же фикстура — любая корректная пара ИНН/КПП отвечает успешно.
- Это **не** пишущая операция продукта (отчёт формируется по запросу), но повтор
  после обрыва сети всё равно делает заново всю цепочку: `externalLink` прошлого ответа
  восстановить нечем.

## REST: файл PDF-отчёта
- Источник: https://developers.sber.ru/docs/ru/sber-api/specifications/pdf-printform/get-report-file.md
- `GET /fintech/api/v1/sberbusinessapi/sberrating/files/download-file/{random}/{fileId}`
- Scope: `SBERRATING_REPORT_FILE`.
- Path-параметры, оба `required: true`, `nullable: false`, string:
  - `random` — «Закодированные данные»;
  - `fileId` — «ID запроса в ответ на который была сгенерирована абсолютная ссылка».
  Оба **извлекаются из `externalLink` предыдущего шага** (в контракте нет отдельного
  метода, который бы их вернул): `scripts/risk_report.py` берёт два сегмента после
  маркера `download-file` в пути ссылки, отбрасывая query и fragment, URL-декодирует и
  проверяет по алфавиту; несовпадение формы — деградация (файла нет, показатели есть),
  а не подстановка мусора в путь.
- Тела запроса нет (`RequestSchema body = undefined`).
- Ответ `200`: `application/octet-stream`, `type: string, format: byte` — «Тело ответа:
  бинарные данные PDF-отчета». Сохраняем как есть, в `out_dir`, имя — `otchet-<ИНН>-<fileId>.pdf`.
- Ответ `204`: «**Не удалось получить титульные данные организации**» — файла нет.
  Это ответ метода, а не сбой: в сводке так и говорим, показатели остаются на руках.
- Ошибки: `400` («Ошибка в запросе или его жизненном цикле» — в том числе просроченная
  или испорченная ссылка), `500`, `503` — `ExternalBaseResponse` (`warning`).
- Хост — API-хост (`fintech*`), **не** `apifiles`: домен выписки здесь ни при чём,
  блокнера на отдельный хост скачивания нет.
- Sandbox: «при использовании корректной (валидной) ссылки на скачивание приходит
  PDF-файл» (200, `application/octet-stream`, бинарный PDF). Про пару ИНН/КПП здесь
  ничего не сказано — это фикстура других методов цепочки.
- **Примера `externalLink` в карточке нет.** Косвенная подсказка формы — такой же
  сегмент пути в контракте `claims/get-claim-links-to-download` (там в примере
  `https://api.sberbank.ru/digitalapi/v1/sberbusinessapi/acquiring/files/download-file/<uuid>/<uuid>`,
  то есть ссылка может вести на другой хост и не обязана содержать путь `…/sberbusinessapi/…`
  от API-хоста): поэтому скрипт ищет маркер `download-file`, а не весь префикс, и
  делает фолбэк на два последних сегмента. Реальную форму фиксирует прогон 02.

---

## Ошибки домена (все три карточки)
- `401 UNAUTHORIZED` — банк печатает токен в `message` (`accessToken not found by value =…`):
  только через `mask`, а `referenceId` сохраняем целиком (его спрашивает поддержка).
- `403 ACTION_ACCESS_EXCEPTION` / `ACCESS_EXCEPTION` — в `scope` нет нужного сервиса
  (`SBERRATING_TRAFFIC_LIGHT`, `SBERRATING_REPORT_LINK`, `SBERRATING_REPORT_FILE`);
  называем именно имя сервиса и просим повторную авторизацию. Три сервиса — три
  разных отказа: отчёт может быть закрыт при открытых показателях.
- `400` — у этого домена тело описано моделью `ExternalBaseResponse`: читаем `warning`
  дословно (Notice-`checks[]` здесь не обещан).
- `429` — превышен лимит ≤5 rps; `500`/`503` — один повтор, дальше `referenceId` +
  `internalErrorCode` в поддержку (`sber-api-common/references/oshibki.md`).
- Пустой ответ/HTML вместо JSON — разбор падает в `ChainError` с фрагментом тела
  (через `mask`), а не в «данных нет».

## Что фиксирует первый прогон на стенде (ещё не проверялось)
- Реальная форма `externalLink` (хост, есть ли сегмент `download-file`, есть ли query)
  и рабочий ли путь `download-file` на ифт-стенде.
- Живые значения `levelSystemName`/`levelDescription` (enum не опубликован).
- Возвращает ли песок `204` или всегда PDF (sandbox-подсказка обещает PDF по валидной ссылке).
- Фактическое поведение при `inn` без `kpp` в `traffic-lights` (схема поля не требует).
