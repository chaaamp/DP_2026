from __future__ import annotations

import json
import logging
import os
import re
from html import escape as html_esc
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import redis.asyncio as redis
from fastapi import Depends, FastAPI, Header, HTTPException
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import settings
from shared.currency_focus import PairFocus, detect_pair_focus, pair_title_ru
from shared.database import get_session, init_db
from shared.models import BankOffer
from shared.myfin_cities import DEFAULT_CITY_SLUG, detect_city_slug, label_for_slug
from shared.schemas import AssistantChatRequest, AssistantChatResponse
from shared.security import verify_user_token

from intent_classifier import IntentClassifier

logger = logging.getLogger(__name__)


def _safe(x: Any) -> str:
    return html_esc(str(x), quote=False)


def get_user_id(authorization: str | None = Header(None)) -> int:
    try:
        user_id, _ = verify_user_token(authorization)
        return user_id
    except JWTError as e:
        raise HTTPException(status_code=401, detail="Invalid or missing token") from e


def _wants_banks_and_offices(text: str) -> bool:
    t = text.lower()
    keys = (
        "банк",
        "лучш",
        "выгод",
        "отделен",
        "адрес",
        "обмен",
        "где купить",
        "купить доллар",
        "курс в банк",
        "банках",
        "отделени",
        "ближайш",
        "обменник",
    )
    return any(k in t for k in keys)


def _rank_bank_aliases(banks: list[dict], focus: PairFocus) -> list[str]:
    """Чем ниже «продаёт», тем выгоднее купить валюту у банка (для RUB — за 100 RUB)."""

    def sell_usd(b: dict) -> float:
        return float((b.get("usd") or {}).get("sell") or 1e9)

    def sell_eur(b: dict) -> float:
        return float((b.get("eur") or {}).get("sell") or 1e9)

    def sell_rub100(b: dict) -> float:
        return float((b.get("rub100") or {}).get("sell") or 1e9)

    key = {"USD": sell_usd, "EUR": sell_eur, "RUB": sell_rub100}[focus]
    sorted_b = sorted(banks, key=key)
    return [b["alias"] for b in sorted_b if b.get("alias")][:10]


def _format_currency_html(
    data: dict,
    city_label: str,
    detailed: bool,
    focus: PairFocus,
) -> str:
    lines: list[str] = [
        f"📍 <b>{_safe(city_label)}</b>",
        f"🔗 <a href=\"{_safe(data.get('page_url', ''))}\">myfin.by</a>",
        "",
        "<b>НБРБ</b> — официальный курс:",
    ]
    nbrb = data.get("nbrb") or {}
    for pair, rates in nbrb.items():
        if isinstance(rates, dict):
            b, s = rates.get("buy"), rates.get("sell")
            pair_esc = _safe(pair)
            lines.append(f"• <code>{pair_esc}</code>: покупка <code>{_safe(b)}</code>, продажа <code>{_safe(s)}</code>")
    banks = data.get("banks") or []
    if not banks:
        lines.append("")
        lines.append("⚠️ Таблица банков не распознана.")
        lines.append(f"<i>Обновлено: {_safe(data.get('fetched_at', '?'))}</i>")
        return "\n".join(lines)

    top_aliases = _rank_bank_aliases(banks, focus)
    by_alias = {b["alias"]: b for b in banks if "alias" in b}

    focus_hint = {
        "USD": "за 1 USD",
        "EUR": "за 1 EUR",
        "RUB": "за 100 RUB",
    }[focus]

    lines.append("")
    lines.append(f"<b>Топ банков по {_safe(pair_title_ru(focus))}</b>")
    lines.append(f"<i>Колонка «продаёт» — чем ниже BYN {focus_hint}, тем выгоднее купить валюту.</i>")

    for i, alias in enumerate(top_aliases[:5], 1):
        b = by_alias.get(alias)
        if not b:
            continue
        name = _safe(b.get("name", alias))
        u = b.get("usd") or {}
        e = b.get("eur") or {}
        r = b.get("rub100") or {}
        if detailed:
            lines.append(
                f"{i}. <b>{name}</b>\n"
                f"   USD {_safe(u.get('buy'))}/{_safe(u.get('sell'))} · "
                f"EUR {_safe(e.get('buy'))}/{_safe(e.get('sell'))} · "
                f"100₽ {_safe(r.get('buy'))}/{_safe(r.get('sell'))}"
            )
        else:
            if focus == "USD":
                line = f"{i}. <b>{name}</b> — USD: покупает <code>{_safe(u.get('buy'))}</code>, продаёт <code>{_safe(u.get('sell'))}</code>"
            elif focus == "EUR":
                line = f"{i}. <b>{name}</b> — EUR: покупает <code>{_safe(e.get('buy'))}</code>, продаёт <code>{_safe(e.get('sell'))}</code>"
            else:
                line = f"{i}. <b>{name}</b> — 100₽: покупает <code>{_safe(r.get('buy'))}</code>, продаёт <code>{_safe(r.get('sell'))}</code>"
            lines.append(line)

    if detailed:
        lines.append("")
        lines.append("<b>Отделения</b> <i>(фрагмент с myfin.by)</i>")
        shown = 0
        for alias in top_aliases[:4]:
            b = by_alias.get(alias)
            if not b:
                continue
            name = _safe(b.get("name", alias))
            for br in (b.get("branches") or [])[:5]:
                addr = _safe(br.get("address", ""))
                url = br.get("url") or ""
                if url:
                    lines.append(f"• <b>{name}</b>: <a href=\"{_safe(url)}\">{addr}</a>")
                else:
                    lines.append(f"• <b>{name}</b>: {addr}")
                shown += 1
                if shown >= 12:
                    break
            if shown >= 12:
                break
    else:
        lines.append("")
        lines.append("<i>Добавьте в запрос слова «банки», «адреса» или «отделения» — покажу отделения подробнее.</i>")

    lines.append("")
    lines.append(f"<i>Обновлено: {_safe(data.get('fetched_at', '?'))}</i>")
    return "\n".join(lines)


def _resolve_city_slug(user_message: str, entities: dict[str, Any]) -> str:
    slug = entities.get("city_slug")
    if isinstance(slug, str) and slug:
        return slug
    slug = detect_city_slug(user_message)
    if slug:
        return slug
    m = re.search(r"/currency/([a-z]+)", user_message.lower())
    if m:
        return m.group(1)
    return DEFAULT_CITY_SLUG


async def _format_currency_answer(
    r: redis.Redis,
    user_message: str,
    entities: dict[str, Any],
) -> tuple[str, str]:
    slug = _resolve_city_slug(user_message, entities)
    focus = detect_pair_focus(user_message, entities)
    key = f"myfin:city:{slug}"
    raw = await r.get(key)
    if not raw:
        plain = (
            f"Нет данных по «{label_for_slug(slug)}» в кэше.\n"
            "Запустите parser-service или выполните POST /parse/trigger на порту 8004."
        )
        return plain, "plain"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.exception("Redis JSON corrupt for %s", key)
        return "Кэш повреждён. Запустите парсер заново.", "plain"

    city_label = label_for_slug(slug)
    detailed = _wants_banks_and_offices(user_message)
    html = _format_currency_html(data, city_label, detailed, focus)
    return html, "html"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    model_path = Path(os.getenv("INTENT_MODEL_PATH", "/models/intent_model.joblib"))
    clf = IntentClassifier()
    if model_path.exists():
        clf.load(model_path)
    else:
        clf.fit()
        model_path.parent.mkdir(parents=True, exist_ok=True)
        clf.save(model_path)
    app.state.classifier = clf
    app.state.redis = redis.from_url(settings.redis_url, decode_responses=True)
    yield
    await app.state.redis.aclose()


app = FastAPI(title="Assistant Service", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "assistant"}


async def _format_offers(session: AsyncSession, query_text: str) -> str:
    q = select(BankOffer).order_by(BankOffer.created_at.desc()).limit(20)
    result = await session.execute(q)
    offers = result.scalars().all()
    if not offers:
        return (
            "Спецпредложения\n\n"
            "В базе пока нет записей.\n"
            f"Запрос: {query_text[:200]}\n"
        )
    lines = ["Подборка спецпредложений", ""]
    for o in offers[:8]:
        lines.append(f"• {o.bank_name}: {o.title}")
        if o.url:
            lines.append(f"  {o.url}")
    return "\n".join(lines)


def _format_stocks() -> str:
    return "Акции и биржа в этой версии не подключены.\n"


def _format_discounts() -> str:
    return "Скидки и промо — отдельные парсеры (SkidkaOnline, Slivki).\n"


def _format_chat_history_hint() -> str:
    return "История: используйте /clear_history для очистки в БД.\n"


def _format_clear_hint() -> str:
    return "Очистка: команда /clear_history\n"


def _looks_like_currency_question(text: str) -> bool:
    t = text.lower()
    if detect_city_slug(text):
        return True
    keys = ("курс", "доллар", "евро", "рубл", "usd", "eur", "rub", "нбрб", "валют", "конверт")
    return any(k in t for k in keys)


@app.post("/chat", response_model=AssistantChatResponse)
async def chat(
    body: AssistantChatRequest,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    _ = user_id
    clf: IntentClassifier = app.state.classifier
    r = clf.predict(body.message)
    rdis: redis.Redis = app.state.redis

    intent = r.intent
    if intent != "currency_rate" and _looks_like_currency_question(body.message):
        intent = "currency_rate"

    reply_fmt = "plain"
    if intent == "currency_rate":
        reply, reply_fmt = await _format_currency_answer(rdis, body.message, r.entities)
    elif intent == "special_offers":
        reply = await _format_offers(session, body.message)
    elif intent == "stocks":
        reply = _format_stocks()
    elif intent == "discounts":
        reply = _format_discounts()
    elif intent == "chat_history":
        reply = _format_chat_history_hint()
    elif intent == "clear_history":
        reply = _format_clear_hint()
    else:
        reply = "Напишите про курсы (например: «курс евро в Витебске») или нажмите кнопки в боте."

    return AssistantChatResponse(
        reply_markdown=reply,
        intent=intent,
        confidence=r.confidence,
        reply_format=reply_fmt,
    )
