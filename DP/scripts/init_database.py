"""Создать таблицы в PostgreSQL по моделям SQLAlchemy (create_all).

Запуск из корня проекта:
  python scripts/init_database.py

Нужен: запущенный Postgres и DATABASE_URL (или значения по умолчанию из shared.config).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def main() -> None:
    from shared.database import engine, init_db

    await init_db()
    await engine.dispose()
    print("Готово: таблицы созданы или уже существовали.")
    print("  users, accounts, transactions, chat_history, bank_offers, currency_rates")


if __name__ == "__main__":
    asyncio.run(main())
