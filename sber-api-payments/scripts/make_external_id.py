# -*- coding: utf-8 -*-
"""`make_external_id` — внешний идентификатор РПП (UUID v4) без сети.

Правило коллекции: один UUID = один платёж. `externalId` для
`rur_payment.create_invoice` / `POST /fintech/api/v1/payments` генерируется
здесь (или `uuid.uuid4()` в среде агента), а не «на глаз» и не переиспользуется.
После таймаута создающего запроса повтор с этим же id запрещён без сверки —
сначала статус по `externalId` (get_state), см. SKILL.md «Запреты».

CLI (вывод — один UUID в stdout; переменные SBERAPI_* не читаются, запросов нет):

    python scripts/make_external_id.py
"""

import sys
import uuid


def make_external_id() -> str:
    """Новый UUID v4 в каноническом тексте (str(uuid4())). Без сети и окружения."""
    return str(uuid.uuid4())


def main(argv=None) -> int:
    # argv не разбираем намеренно: аргументов у генератора нет,
    # лишнее молча игнорируем (uuid.UUID(...) и так валиден).
    print(make_external_id())
    return 0


if __name__ == "__main__":
    sys.exit(main())
