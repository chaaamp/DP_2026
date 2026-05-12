from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, timedelta
from html import escape as html_esc
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import redis.asyncio as redis
from fastapi import Depends, FastAPI, Header, HTTPException
from jose import JWTError
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import settings
from shared.currency_focus import PairFocus, detect_pair_focus, pair_title_ru
from shared.database import get_session, init_db
from shared.models import BankOffer, ChatHistory, UserCard
from shared.myfin_cities import (
    DEFAULT_CITY_SLUG,
    MYFIN_CITY_SLUG_BY_PHRASE,
    detect_city_slug,
    label_for_slug,
)
from shared.schemas import AssistantChatRequest, AssistantChatResponse
from shared.security import verify_user_token

from intent_classifier import IntentClassifier, EntityExtractor
from rag import BankRAG, IntentSide, detect_user_side

logger = logging.getLogger(__name__)


def _safe(x: Any) -> str:
    return html_esc(str(x), quote=False)


_CUR_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bбелорус(?:ский|ских|ских|ские)?\s+руб"), "BYN"),
    (re.compile(r"\bбел[ао]рус(?:кий|ских|ские)?\s+руб"), "BYN"),
    (re.compile(r"\bbyn\b"), "BYN"),
    (re.compile(r"\bбyn\b"), "BYN"),
    (re.compile(r"\bдоллар(?:а|ов)?\b"), "USD"),
    (re.compile(r"\busd\b"), "USD"),
    (re.compile(r"\bевро\b"), "EUR"),
    (re.compile(r"\beur\b"), "EUR"),
    (re.compile(r"\bроссий(?:ский|ских|ские)?\s+руб"), "RUB"),
    (re.compile(r"\bрубл(?:ь|я|ей)?\b"), "RUB"),
    (re.compile(r"\brub\b"), "RUB"),
]


def _extract_currencies_ordered(text: str) -> list[str]:
    t = text.lower()
    found: list[tuple[int, str]] = []
    for pat, code in _CUR_PATTERNS:
        for m in pat.finditer(t):
            found.append((m.start(), code))
    found.sort(key=lambda x: x[0])
    out: list[str] = []
    for _, code in found:
        if not out or out[-1] != code:
            out.append(code)
    return out


def _parse_amount_conversion_request(text: str) -> dict[str, Any] | None:
    t = text.lower()
    if not re.search(r"\d", t):
        return None

    if not any(k in t for k in ("сколько будет", "в", "переведи", "конверт", "эквивалент")):
        return None

    m_amount = re.search(r"(\d+(?:[.,]\d+)?)", t)
    if not m_amount:
        return None
    amount = float(m_amount.group(1).replace(",", "."))
    cur_list = _extract_currencies_ordered(t)
    if len(cur_list) < 2:
        return None

    all_targets = bool(re.search(r"(все\s+валют|ко\s+всем\s+валют|во\s+все\s+валют)", t))
    source = cur_list[0]
    target = cur_list[1]
    return {
        "amount": amount,
        "source": source,
        "target": target,
        "all_targets": all_targets,
    }


def _nbrb_rate_per_unit(nbrb: dict[str, Any], cur: str) -> float | None:
    if cur == "BYN":
        return 1.0
    if cur == "USD":
        v = (nbrb.get("USD/BYN") or {}).get("sell")
        return float(v) if v is not None else None
    if cur == "EUR":
        v = (nbrb.get("EUR/BYN") or {}).get("sell")
        return float(v) if v is not None else None
    if cur == "RUB":
        v = (nbrb.get("RUB/BYN") or {}).get("sell")
        return (float(v) / 100.0) if v is not None else None
    return None


def _format_money(v: float) -> str:
    if abs(v) >= 100:
        return f"{v:,.2f}".replace(",", " ")
    if abs(v) >= 1:
        return f"{v:,.4f}".replace(",", " ")
    return f"{v:,.6f}".replace(",", " ")


def _rate_to_float(v: Any) -> float | None:
    """Курс из myfin может прийти строкой с запятой — безопасно в float."""
    if v is None:
        return None
    s = str(v).strip().replace(" ", "").replace(",", ".")
    if not s or s in ("-", "—"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _has_explicit_location_phrase(text: str) -> bool:
    """«В городе» только если после «в» идёт известный myfin-город, а не «в рублях» / «в приорбанке»."""
    t = text.lower().replace("ё", "е")
    for phrase in sorted(MYFIN_CITY_SLUG_BY_PHRASE.keys(), key=len, reverse=True):
        if len(phrase) < 2:
            continue
        if re.search(rf"\bв\s+{re.escape(phrase)}\b", t):
            return True
    return False


def _normalize_bank_name_for_match(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower()).strip()


def _find_bank_in_message(text: str, banks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Находит банк из кэша myfin по тексту запроса (фрагмент названия или известный алиас)."""
    t = _normalize_bank_name_for_match(text)
    aliases: list[tuple[str, str]] = [
        ("приорбанк", "prior"),
        ("приор", "prior"),
        ("priorbank", "prior"),
        ("беларусбанк", "belarusbank"),
        ("альфа", "alfa"),
        ("альфабанк", "alfa"),
        ("сбер", "sber"),
        ("мтбанк", "mtbank"),
        ("mt bank", "mtbank"),
        ("тк банк", "tk"),
        ("бнб", "bnb"),
        ("банк решение", "solution"),
        ("решение", "solution"),
        ("нео банк", "neo"),
        ("паритетбанк", "paritet"),
        ("паритет", "paritet"),
    ]
    for label, needle in aliases:
        if label in t:
            for b in banks:
                name = str(b.get("name", ""))
                alias = str(b.get("alias", ""))
                hay = f"{_normalize_bank_name_for_match(name)} {_normalize_bank_name_for_match(alias)}"
                if needle in hay:
                    return b
    # Поиск по вхождению имени банка в запрос
    for b in banks:
        name = _normalize_bank_name_for_match(str(b.get("name", "")))
        if len(name) >= 4 and name in t:
            return b
    return None


def _parse_bank_currency_conversion_request(
    text: str, banks: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Запрос вида: сколько 250 долларов в рублях в Приорбанке / в бел. рублях в Альфа-банке."""
    if not banks or not re.search(r"\d", text):
        return None
    t_lc = text.lower()
    if not any(
        k in t_lc
        for k in (
            "сколько",
            "сколько будет",
            "получ",
            "эквивалент",
            "переведи",
            "в бел",
            "бел. руб",
            "белорус",
            " в byn",
            "в руб",
            "стоить",
            "стоит",
            "купить",
        )
    ):
        return None
    bank = _find_bank_in_message(text, banks)
    if not bank:
        return None
    m_amount = re.search(r"(\d+(?:[.,]\d+)?)", t_lc)
    if not m_amount:
        return None
    amount = float(m_amount.group(1).replace(",", "."))
    # Исходная валюта (что конвертируем)
    source: str | None = None
    if re.search(r"\b(доллар|\$|usd)\b", t_lc):
        source = "USD"
    elif re.search(r"\b(евро|eur)\b", t_lc):
        source = "EUR"
    elif re.search(r"\b(100\s*руб|100₽|рубл|rub|российск)\b", t_lc):
        source = "RUB"
    if not source:
        return None
    # Цель — BYN («белорусских» и т.п. — префикс \bбелорус…, без жёсткого \b после короткого корня).
    target: str | None = None
    if (
        re.search(r"\b(byn|бел\.?\s*руб|бел\s*руб|беларуск)\b", t_lc)
        or re.search(r"\bбелорус", t_lc)
        or re.search(r"\bбеларус", t_lc)
    ):
        target = "BYN"
    elif re.search(r"\bв\s+руб", t_lc) and "россий" not in t_lc and "rub" not in t_lc:
        target = "BYN"
    if not target:
        return None
    return {"amount": amount, "source": source, "target": target, "bank": bank}


def _format_bank_conversion_html(
    amount: float,
    source: str,
    target: str,
    bank: dict[str, Any],
    intent: IntentSide,
) -> str:
    pair_key = {"USD": "usd", "EUR": "eur", "RUB": "rub100"}.get(source)
    if not pair_key:
        return "Неподдерживаемая валюта для расчёта."
    rates = bank.get(pair_key) or {}
    buy_f = _rate_to_float(rates.get("buy"))
    sell_f = _rate_to_float(rates.get("sell"))
    name = _safe(bank.get("name", bank.get("alias", "банк")))
    # Пользователь продаёт валюту банку → колонка «покупает»; покупает у банка → «продаёт».
    user_sells_foreign = intent == "sell"

    if source == "RUB" and target == "BYN":
        # курс в таблице за 100 RUB
        if user_sells_foreign:
            if buy_f is None:
                return f"У {name} нет курса «покупает» для расчёта."
            total = amount / 100.0 * buy_f
            col = "покупает"
            rate_txt = _safe(rates.get("buy"))
        else:
            if sell_f is None:
                return f"У {name} нет курса «продаёт» для расчёта."
            total = amount / 100.0 * sell_f
            col = "продаёт"
            rate_txt = _safe(rates.get("sell"))
        act = "продаёте банку" if user_sells_foreign else "покупаете у банка"
        return (
            f"<b>Расчёт по курсу {_safe(bank.get('name', ''))}</b> ({_safe(act)})\n"
            f"Пара <code>100 RUB / BYN</code>: банк <b>«{col}»</b> <code>{rate_txt}</code> BYN за 100 RUB\n\n"
            f"<code>{_safe(_format_money(amount))}</code> RUB ≈ <code>{_safe(_format_money(total))}</code> BYN\n"
            f"<i>Фактическая сумма в отделении может отличаться; уточните у банка.</i>"
        )

    # USD/EUR к BYN: за 1 единицу
    if user_sells_foreign:
        if buy_f is None:
            return f"У {name} нет курса «покупает» для расчёта."
        total = amount * buy_f
        col = "покупает"
        rate_txt = _safe(rates.get("buy"))
        act = "банк у вас покупает валюту"
    else:
        if sell_f is None:
            return f"У {name} нет курса «продаёт» для расчёта."
        total = amount * sell_f
        col = "продаёт"
        rate_txt = _safe(rates.get("sell"))
        act = "вы покупаете валюту у банка"

    unit = "1 USD" if source == "USD" else "1 EUR"
    return (
        f"<b>Расчёт по курсу {_safe(bank.get('name', ''))}</b> ({_safe(act)})\n"
        f"<code>{unit}</code>: банк <b>«{col}»</b> <code>{rate_txt}</code> BYN\n\n"
        f"<code>{_safe(_format_money(amount))}</code> {_safe(source)} ≈ <code>{_safe(_format_money(total))}</code> BYN\n"
        f"<i>Если вы <b>продаёте</b> валюту банку — добавьте «продать» в запрос. "
        f"Если <b>покупаете</b> — «купить» или без уточнения (по умолчанию считаем покупку валюты у банка).</i>"
    )


def _format_conversion_html(
    amount: float,
    source: str,
    target: str,
    nbrb: dict[str, Any],
    all_targets: bool = False,
) -> str:
    src_rate = _nbrb_rate_per_unit(nbrb, source)
    if src_rate is None:
        return "Не удалось получить курс исходной валюты."
    amount_byn = amount * src_rate

    if all_targets:
        targets = [c for c in ("BYN", "USD", "EUR", "RUB") if c != source]
        lines = [f"<b>Конвертация { _safe(amount) } { _safe(source) }</b>", "<i>По курсу НБРБ из кэша</i>", ""]
        for cur in targets:
            rate = _nbrb_rate_per_unit(nbrb, cur)
            if rate is None or rate == 0:
                continue
            val = amount_byn / rate
            lines.append(f"• <code>{_safe(_format_money(val))}</code> {_safe(cur)}")
        return "\n".join(lines)

    trg_rate = _nbrb_rate_per_unit(nbrb, target)
    if trg_rate is None or trg_rate == 0:
        return "Не удалось получить курс целевой валюты."
    result = amount_byn / trg_rate
    return (
        f"<b>Конвертация по НБРБ</b>\n"
        f"<code>{_safe(_format_money(amount))}</code> {_safe(source)} = "
        f"<code>{_safe(_format_money(result))}</code> {_safe(target)}"
    )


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


def _rank_bank_aliases(
    banks: list[dict], focus: PairFocus, side: IntentSide = "neutral"
) -> list[str]:
    """Покупка валюты: ниже «продаёт» — лучше. Продажа банку: выше «покупает» — лучше."""

    def sell_usd(b: dict) -> float:
        return float((b.get("usd") or {}).get("sell") or 1e9)

    def sell_eur(b: dict) -> float:
        return float((b.get("eur") or {}).get("sell") or 1e9)

    def sell_rub100(b: dict) -> float:
        return float((b.get("rub100") or {}).get("sell") or 1e9)

    def buy_usd(b: dict) -> float:
        v = (b.get("usd") or {}).get("buy")
        try:
            return float(v)
        except (TypeError, ValueError):
            return float("-inf")

    def buy_eur(b: dict) -> float:
        v = (b.get("eur") or {}).get("buy")
        try:
            return float(v)
        except (TypeError, ValueError):
            return float("-inf")

    def buy_rub100(b: dict) -> float:
        v = (b.get("rub100") or {}).get("buy")
        try:
            return float(v)
        except (TypeError, ValueError):
            return float("-inf")

    if side == "sell":
        key = {"USD": buy_usd, "EUR": buy_eur, "RUB": buy_rub100}[focus]
        sorted_b = sorted(banks, key=key, reverse=True)
    else:
        key = {"USD": sell_usd, "EUR": sell_eur, "RUB": sell_rub100}[focus]
        sorted_b = sorted(banks, key=key)
    return [b["alias"] for b in sorted_b if b.get("alias")][:10]


def _format_currency_html(
    data: dict,
    city_label: str,
    detailed: bool,
    focus: PairFocus,
    user_message: str,
    rag: BankRAG,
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
    lines.append("")
    lines.append(
        "<b>Как читать курсы банков</b>\n"
        "<i>«Покупает» — сколько BYN банк отдаёт за 1 USD/EUR (или за 100 RUB), когда вы <b>продаёте</b> ему валюту. "
        "«Продаёт» — сколько BYN вы платите за 1 USD/EUR (или за 100 RUB), когда вы <b>покупаете</b> валюту у банка.</i>"
    )
    banks = data.get("banks") or []
    if not banks:
        lines.append("")
        lines.append("⚠️ Таблица банков не распознана.")
        lines.append(f"<i>Обновлено: {_safe(data.get('fetched_at', '?'))}</i>")
        return "\n".join(lines)

    side_hint = detect_user_side(user_message)
    rag_candidates = rag.rank(user_message, banks, focus, top_k=10)
    top_aliases = [c.bank.get("alias") for c in rag_candidates if c.bank.get("alias")]
    if not top_aliases:
        top_aliases = _rank_bank_aliases(banks, focus, side_hint)
    by_alias = {b["alias"]: b for b in banks if "alias" in b}
    by_alias_reason = {
        c.bank.get("alias"): c.reason
        for c in rag_candidates
        if c.bank.get("alias")
    }

    focus_hint = {
        "USD": "за 1 USD",
        "EUR": "за 1 EUR",
        "RUB": "за 100 RUB",
    }[focus]
    if side_hint == "sell":
        rag_line = (
            f"<i>RAG-подбор с учётом запроса. Для продажи валюты банку смотрите «покупает»: "
            f"чем <b>выше</b> BYN {focus_hint}, тем выгоднее сдать валюту.</i>"
        )
    elif side_hint == "buy":
        rag_line = (
            f"<i>RAG-подбор с учётом запроса. Для покупки валюты смотрите «продаёт»: "
            f"чем <b>ниже</b> BYN {focus_hint}, тем дешевле купить.</i>"
        )
    else:
        rag_line = (
            f"<i>RAG-подбор с учётом запроса. Покупка: ориентир — «продаёт» (ниже BYN {focus_hint} — дешевле). "
            f"Продажа банку — «покупает» (выше — лучше).</i>"
        )

    lines.append("")
    lines.append(f"<b>Топ банков по {_safe(pair_title_ru(focus))}</b>")
    lines.append(rag_line)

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
            reason = by_alias_reason.get(alias)
            if reason:
                line += f" <i>({ _safe(reason) })</i>"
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
            u = b.get("usd") or {}
            e = b.get("eur") or {}
            rub = b.get("rub100") or {}
            for br in (b.get("branches") or [])[:5]:
                addr = _safe(br.get("address", ""))
                url = br.get("url") or ""
                if focus == "USD":
                    rate_note = f"USD <code>{_safe(u.get('buy'))}</code>/<code>{_safe(u.get('sell'))}</code>"
                elif focus == "EUR":
                    rate_note = f"EUR <code>{_safe(e.get('buy'))}</code>/<code>{_safe(e.get('sell'))}</code>"
                else:
                    rate_note = f"100₽ <code>{_safe(rub.get('buy'))}</code>/<code>{_safe(rub.get('sell'))}</code>"
                if url:
                    lines.append(f"• <b>{name}</b>: <a href=\"{_safe(url)}\">{addr}</a> · {rate_note}")
                else:
                    lines.append(f"• <b>{name}</b>: {addr} · {rate_note}")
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


def _resolve_city_slug(user_message: str, entities: dict[str, Any]) -> str | None:
    slug = entities.get("city_slug")
    if isinstance(slug, str) and slug:
        return slug
    slug = detect_city_slug(user_message)
    if slug:
        return slug
    m = re.search(r"/currency/([a-z]+)", user_message.lower())
    if m:
        return m.group(1)
    if _has_explicit_location_phrase(user_message):
        return None
    return DEFAULT_CITY_SLUG


def _merge_entities_with_history(
    current_message: str,
    entities: dict[str, Any],
    history_messages: list[str],
    profile_context: dict[str, str] | None = None,
) -> tuple[dict[str, Any], str]:
    merged = dict(entities)
    profile = profile_context or {}
    explicit_location = _has_explicit_location_phrase(current_message)
    if not history_messages:
        if not explicit_location and not merged.get("city_slug") and profile.get("city_slug"):
            merged["city_slug"] = profile["city_slug"]
        if not merged.get("currency") and profile.get("currency"):
            merged["currency"] = profile["currency"]
        additions: list[str] = []
        if profile.get("city_slug"):
            additions.append(f"город {profile['city_slug']}")
        if profile.get("currency"):
            additions.append(f"валюта {profile['currency']}")
        if profile.get("side"):
            additions.append("покупка валюты" if profile["side"] == "buy" else "продажа валюты")
        if additions:
            return merged, f"{current_message} | контекст: {'; '.join(additions)}"
        return merged, current_message

    extractor = EntityExtractor()
    city_votes: dict[str, int] = {}
    cur_votes: dict[str, int] = {}
    side_votes: dict[str, int] = {}
    # Самое свежее сообщение в истории (без текущего) — главный источник валюты/города для «отделения», «да» и т.п.
    last_cur: str | None = None
    last_city: str | None = None

    for msg in history_messages:
        ent = extractor.extract(msg)
        city = ent.get("city_slug")
        cur = ent.get("currency")
        side = detect_user_side(msg)
        if isinstance(city, str) and city:
            city_votes[city] = city_votes.get(city, 0) + 1
        if isinstance(cur, str) and cur:
            cur_votes[cur] = cur_votes.get(cur, 0) + 1
        if side != "neutral":
            side_votes[side] = side_votes.get(side, 0) + 1
        if last_cur is None and isinstance(cur, str) and cur:
            last_cur = cur
        if last_city is None and isinstance(city, str) and city:
            last_city = city

    preferred_city = last_city or (max(city_votes, key=city_votes.get) if city_votes else profile.get("city_slug"))
    preferred_cur = last_cur or (max(cur_votes, key=cur_votes.get) if cur_votes else profile.get("currency"))
    preferred_side = max(side_votes, key=side_votes.get) if side_votes else profile.get("side")

    if not explicit_location and not merged.get("city_slug") and preferred_city:
        merged["city_slug"] = preferred_city
    if not merged.get("currency") and preferred_cur:
        merged["currency"] = preferred_cur

    additions: list[str] = []
    if preferred_city:
        additions.append(f"город {preferred_city}")
    if preferred_cur:
        additions.append(f"валюта {preferred_cur}")
    if preferred_side:
        additions.append("покупка валюты" if preferred_side == "buy" else "продажа валюты")

    contextual_query = current_message
    if additions:
        contextual_query = f"{current_message} | контекст: {'; '.join(additions)}"
    return merged, contextual_query


async def _load_recent_user_messages(
    session: AsyncSession,
    user_id: int,
    limit: int = 12,
) -> list[str]:
    q = (
        select(ChatHistory.content)
        .where(ChatHistory.user_id == user_id, ChatHistory.role == "user")
        .order_by(ChatHistory.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(q)
    rows = result.scalars().all()
    return [str(r) for r in rows if isinstance(r, str)]


def _profile_key(user_id: int) -> str:
    return f"assistant:user_profile:{user_id}"


async def _load_user_profile_context(r: redis.Redis, user_id: int) -> dict[str, str]:
    try:
        raw = await r.hgetall(_profile_key(user_id))
    except RedisError:
        logger.exception("Redis unavailable while loading user profile context")
        return {}
    if not raw:
        return {}

    city_counts: dict[str, int] = {}
    cur_counts: dict[str, int] = {}
    side_counts: dict[str, int] = {}
    for k, v in raw.items():
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n <= 0:
            continue
        if k.startswith("city::"):
            city_counts[k.removeprefix("city::")] = n
        elif k.startswith("cur::"):
            cur_counts[k.removeprefix("cur::")] = n
        elif k.startswith("side::"):
            side_counts[k.removeprefix("side::")] = n

    out: dict[str, str] = {}
    if city_counts:
        out["city_slug"] = max(city_counts, key=city_counts.get)
    if cur_counts:
        out["currency"] = max(cur_counts, key=cur_counts.get)
    if side_counts:
        out["side"] = max(side_counts, key=side_counts.get)
    return out


async def _update_user_profile_context(
    r: redis.Redis,
    user_id: int,
    message: str,
    entities: dict[str, Any],
) -> None:
    extractor = EntityExtractor()
    ext = extractor.extract(message)
    city = entities.get("city_slug") or ext.get("city_slug")
    cur = entities.get("currency") or ext.get("currency")
    side = detect_user_side(message)
    key = _profile_key(user_id)
    try:
        if isinstance(city, str) and city:
            await r.hincrby(key, f"city::{city}", 1)
        if isinstance(cur, str) and cur:
            await r.hincrby(key, f"cur::{cur}", 1)
        if side != "neutral":
            await r.hincrby(key, f"side::{side}", 1)
        await r.expire(key, 60 * 60 * 24 * 90)
    except RedisError:
        logger.exception("Redis unavailable while updating user profile context")


async def _format_currency_answer(
    r: redis.Redis,
    user_message: str,
    entities: dict[str, Any],
    rag: BankRAG,
) -> tuple[str, str]:
    slug = _resolve_city_slug(user_message, entities)
    if not slug:
        return (
            "Не нашёл такой город в источнике курсов. Проверьте написание или укажите ближайший крупный город.",
            "plain",
        )
    focus = detect_pair_focus(user_message, entities)
    key = f"myfin:city:{slug}"
    try:
        raw = await r.get(key)
    except RedisError:
        logger.exception("Redis unavailable while loading currency cache")
        return (
            "Сервис кэша курсов временно недоступен. Попробуйте позже или проверьте REDIS_URL.",
            "plain",
        )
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

    banks_list = data.get("banks") or []
    bank_conv = _parse_bank_currency_conversion_request(user_message, banks_list)
    if bank_conv:
        intent = detect_user_side(user_message)
        html = _format_bank_conversion_html(
            amount=float(bank_conv["amount"]),
            source=str(bank_conv["source"]),
            target=str(bank_conv["target"]),
            bank=bank_conv["bank"],
            intent=intent,
        )
        return html, "html"

    conv = _parse_amount_conversion_request(user_message)
    if conv:
        html = _format_conversion_html(
            amount=float(conv["amount"]),
            source=str(conv["source"]),
            target=str(conv["target"]),
            nbrb=data.get("nbrb") or {},
            all_targets=bool(conv.get("all_targets")),
        )
        return html, "html"

    city_label = label_for_slug(slug)
    detailed = _wants_banks_and_offices(user_message)
    html = _format_currency_html(data, city_label, detailed, focus, user_message, rag)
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
    app.state.bank_rag = BankRAG()
    yield
    await app.state.redis.aclose()


app = FastAPI(title="Assistant Service", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "assistant"}


def _normalize_token_text(x: str) -> str:
    return re.sub(r"\s+", " ", x.lower()).strip()


def _extract_bank_filter(query_text: str, bank_names: list[str]) -> str | None:
    q = _normalize_token_text(query_text)
    known_aliases: dict[str, str] = {
        "приорбанк": "Priorbank",
        "priorbank": "Priorbank",
        "альфа": "Альфа-Банк",
        "альфа-банк": "Альфа-Банк",
        "alfabank": "Альфа-Банк",
        "белгазпромбанк": "Белгазпромбанк",
        "mtbank": "МТБанк",
        "мтбанк": "МТБанк",
        "zepter": "Zepter Bank",
        "zepter bank": "Zepter Bank",
        "цептер": "Zepter Bank",
    }
    for alias, canonical in known_aliases.items():
        if alias in q:
            return canonical
    for b in bank_names:
        if _normalize_token_text(b) in q:
            return b
    return None


async def _format_offers(session: AsyncSession, user_id: int, query_text: str) -> str:
    q = select(BankOffer).order_by(BankOffer.created_at.desc()).limit(300)
    result = await session.execute(q)
    offers = result.scalars().all()
    cards_result = await session.execute(
        select(UserCard).where(UserCard.user_id == user_id).order_by(UserCard.created_at.desc())
    )
    cards = cards_result.scalars().all()

    soon_threshold = date.today() + timedelta(days=62)
    expiring = [c for c in cards if c.expires_at and c.expires_at <= soon_threshold and c.expires_at >= date.today()]

    if not offers:
        return (
            "Спецпредложения\n\n"
            "В базе пока нет записей.\n"
            f"Запрос: {query_text[:200]}\n"
        )
    bank_filter = _extract_bank_filter(query_text, [str(o.bank_name) for o in offers])
    if bank_filter:
        offers = [o for o in offers if _normalize_token_text(o.bank_name) == _normalize_token_text(bank_filter)]
        if not offers:
            return f"По банку «{bank_filter}» пока нет сохранённых акций."

    query_l = _normalize_token_text(query_text)
    lines = ["Подборка спецпредложений", ""]
    personal_mode = "моим карт" in query_l or "по моим карт" in query_l or "моей карте" in query_l
    if cards:
        lines.append(f"<i>Учитываю ваши карты: {len(cards)} шт.</i>")
    else:
        lines.append("<i>Добавьте карты в профиль, чтобы рекомендации стали персональными.</i>")
    lines.append("")

    if personal_mode and not cards:
        return (
            "Чтобы показать акции именно по вашим картам, сначала добавьте карту командой /add_card.\n"
            "Либо спросите без персонализации, например: «какие акции у Приорбанка?»"
        )

    card_hints = []
    user_bank_names: set[str] = set()
    for c in cards:
        bname = _normalize_token_text(c.bank_name)
        user_bank_names.add(bname)
        card_hints.append(bname)
        card_hints.append(_normalize_token_text(c.card_network))
        if c.card_type:
            card_hints.append(_normalize_token_text(c.card_type))

    scored: list[tuple[float, BankOffer]] = []
    semantic_scores: list[float] = [0.0 for _ in offers]
    if offers:
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity

            offer_docs = [
                _normalize_token_text(f"{o.bank_name} {o.title} {o.description or ''}")
                for o in offers
            ]
            profile_doc = " ".join(card_hints).strip()
            query_doc = _normalize_token_text(f"{query_text} {profile_doc}")
            vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1)
            x = vec.fit_transform(offer_docs + [query_doc])
            sem = cosine_similarity(x[-1], x[:-1]).ravel()
            semantic_scores = [float(v) for v in sem]
        except Exception:
            logger.exception("Offer semantic rerank failed; using rules only")

    matching_offers: list[tuple[float, BankOffer]] = []
    for idx, o in enumerate(offers):
        hay = _normalize_token_text(f"{o.bank_name} {o.title} {o.description or ''}")
        score = 0.0
        bank_norm = _normalize_token_text(o.bank_name)
        bank_hit = bank_norm in user_bank_names
        if bank_hit:
            score += 2.5
        network_hit = False
        for hint in card_hints:
            if hint and hint in hay:
                score += 1.0
                network_hit = True
        if query_l and query_l in hay:
            score += 0.5
        score += semantic_scores[idx] * 2.0
        if personal_mode:
            # В режиме "по моим картам" показываем только реально подходящие офферы.
            if not bank_hit:
                continue
            if cards and any(c.card_network for c in cards):
                if not network_hit and "card_tags" in hay:
                    continue
        matching_offers.append((score, o))

    scored = matching_offers
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        if personal_mode:
            return "Не нашёл активных акций, которые подходят под ваши текущие карты."
        if bank_filter:
            return f"По банку «{bank_filter}» сейчас не найдено подходящих акций."
        return "Пока не нашёл подходящих акций. Попробуйте уточнить банк или тип карты."
    if personal_mode and len(user_bank_names) > 1:
        # Покрываем все банки пользователя, а не только один банк в топе.
        grouped: dict[str, list[tuple[float, BankOffer]]] = {}
        for item in scored:
            bk = _normalize_token_text(item[1].bank_name)
            grouped.setdefault(bk, []).append(item)
        added = 0
        for bank in sorted(user_bank_names):
            items = grouped.get(bank) or []
            for _, o in items[:3]:
                lines.append(f"• {o.bank_name}: {o.title}")
                if o.url:
                    lines.append(f"  {o.url}")
                added += 1
        if added == 0:
            return "Не нашёл активных акций, которые подходят под ваши текущие карты."
    else:
        for _, o in scored[:8]:
            lines.append(f"• {o.bank_name}: {o.title}")
            if o.url:
                lines.append(f"  {o.url}")

    if expiring:
        lines.append("")
        lines.append("<b>Скоро истекают карты (до 2 месяцев)</b>")
        for c in expiring[:5]:
            ctype = f" {c.card_type}" if c.card_type else ""
            lines.append(
                f"• {c.bank_name} · {c.card_network}{ctype} — до <code>{_safe(c.expires_at)}</code>"
            )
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


def _looks_like_offers_question(text: str) -> bool:
    t = text.lower()
    offer_keys = (
        "акц",
        "промо",
        "скид",
        "кэшб",
        "кэшбек",
        "cashback",
        "бонус",
        "лояльн",
        "по моим карт",
        "по моей карте",
    )
    card_keys = ("карта", "картам", "visa", "mastercard", "белкарт", "unionpay")
    bank_keys = ("приорбанк", "priorbank", "альфа", "alfabank", "белгазпромбанк", "мтбанк", "mtbank", "zepter")
    return any(k in t for k in offer_keys) and (any(k in t for k in card_keys) or any(k in t for k in bank_keys))


@app.post("/chat", response_model=AssistantChatResponse)
async def chat(
    body: AssistantChatRequest,
    user_id: int = Depends(get_user_id),
    session: AsyncSession = Depends(get_session),
):
    clf: IntentClassifier = app.state.classifier
    r = clf.predict(body.message)
    rdis: redis.Redis = app.state.redis
    rag: BankRAG = app.state.bank_rag

    intent = r.intent
    if intent != "currency_rate" and _looks_like_currency_question(body.message):
        intent = "currency_rate"
    if intent in {"stocks", "other", "special_offers"} and _looks_like_offers_question(body.message):
        intent = "special_offers"

    history_user_messages = await _load_recent_user_messages(session, user_id)
    profile_context = await _load_user_profile_context(rdis, user_id)
    merged_entities, contextual_message = _merge_entities_with_history(
        body.message,
        r.entities,
        history_user_messages,
        profile_context,
    )

    reply_fmt = "plain"
    if intent == "currency_rate":
        reply, reply_fmt = await _format_currency_answer(rdis, contextual_message, merged_entities, rag)
    elif intent == "special_offers":
        reply = await _format_offers(session, user_id, body.message)
        reply_fmt = "html"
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

    await _update_user_profile_context(rdis, user_id, body.message, r.entities)

    return AssistantChatResponse(
        reply_markdown=reply,
        intent=intent,
        confidence=r.confidence,
        reply_format=reply_fmt,
    )
