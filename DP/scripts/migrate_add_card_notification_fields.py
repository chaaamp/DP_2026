from __future__ import annotations

import asyncio

from sqlalchemy import text

from shared.database import engine


async def main() -> None:
    stmts = [
        """
        ALTER TABLE user_cards
        ADD COLUMN IF NOT EXISTS expiry_notified_for DATE
        """,
        """
        ALTER TABLE user_cards
        ADD COLUMN IF NOT EXISTS expiry_notified_at TIMESTAMPTZ
        """,
    ]
    async with engine.begin() as conn:
        for sql in stmts:
            await conn.execute(text(sql))
    print("Migration done: user_cards notification fields added.")


if __name__ == "__main__":
    asyncio.run(main())
