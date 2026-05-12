from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

import redis.asyncio as redis
from fastapi import FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import settings
from shared.database import AsyncSessionLocal, init_db
from shared.models import BankOffer, CurrencyRate
from shared.myfin_cities import label_for_slug

from myfin_parser import build_city_payload, default_city_slugs, rates_to_db_rows
from promotions_parser import fetch_and_parse_promotions

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def redis_key_city(slug: str) -> str:
    return f"myfin:city:{slug}"


def _cities_to_parse() -> list[str]:
    raw = os.getenv("MYFIN_CITIES", "").strip()
    if raw:
        return [s.strip().lower() for s in raw.split(",") if s.strip()]
    return default_city_slugs()


async def _seed_demo_offers(session: AsyncSession) -> None:
    result = await session.execute(select(func.count()).select_from(BankOffer))
    n = result.scalar_one()
    if n and n > 0:
        return
    session.add_all(
        [
            BankOffer(
                bank_name="Демо Банк",
                title="Кэшбэк 5% на продукты",
                description="Пример записи для проверки assistant / RAG",
                url="https://example.by/promo",
                source="seed",
            ),
            BankOffer(
                bank_name="Примербанк",
                title="Вклад «Стабильный» до 8% годовых",
                description="Иллюстрация спецпредложения",
                source="seed",
            ),
        ]
    )
    logger.info("Seeded demo bank_offers")


async def parse_and_store() -> None:
    cities = _cities_to_parse()
    r = redis.from_url(settings.redis_url, decode_responses=True)
    try:
        promo_items = await fetch_and_parse_promotions()
        async with AsyncSessionLocal() as session:
            try:
                await session.execute(delete(BankOffer).where(BankOffer.source == "bank_site"))
                for p in promo_items:
                    session.add(
                        BankOffer(
                            bank_name=p.bank_name,
                            title=p.title,
                            description=p.description,
                            url=p.url,
                            source=p.source,
                        )
                    )
                await session.commit()
                logger.info("Promotions saved: %s offers", len(promo_items))
            except Exception:
                await session.rollback()
                raise

        for slug in cities:
            try:
                payload = await build_city_payload(slug)
                key = redis_key_city(slug)
                await r.setex(key, 3600, json.dumps(payload, ensure_ascii=False))
                logger.info(
                    "Myfin %s (%s): %s банков, ключ Redis %s",
                    slug,
                    label_for_slug(slug),
                    payload.get("meta", {}).get("banks_count", "?"),
                    key,
                )
                rows = rates_to_db_rows(payload)
                async with AsyncSessionLocal() as session:
                    try:
                        for row in rows:
                            session.add(
                                CurrencyRate(
                                    source=row["source"],
                                    city=row["city"],
                                    pair=row["pair"],
                                    rate_buy=row["rate_buy"],
                                    rate_sell=row["rate_sell"],
                                )
                            )
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
            except Exception as e:
                logger.exception("Ошибка парсинга города %s: %s", slug, e)
    finally:
        await r.aclose()


async def parser_loop(stop: asyncio.Event) -> None:
    interval = int(os.getenv("PARSER_INTERVAL_SEC", "3600"))
    while not stop.is_set():
        try:
            await parse_and_store()
            logger.info("Цикл парсинга myfin.by завершён")
        except Exception:
            logger.exception("Сбой цикла парсера")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with AsyncSessionLocal() as session:
        try:
            await _seed_demo_offers(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise
    stop = asyncio.Event()
    app.state.parser_stop = stop
    app.state.parser_task = asyncio.create_task(parser_loop(stop))
    yield
    stop.set()
    await app.state.parser_task


app = FastAPI(title="Parser Service", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "parser", "cities": _cities_to_parse()}


@app.post("/parse/trigger")
async def trigger_parse():
    """Ручной запуск парсинга (для отладки; в проде — защитить или убрать)."""
    await parse_and_store()
    return {"ok": True, "cities": _cities_to_parse()}
