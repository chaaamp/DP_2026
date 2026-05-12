from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Iterable

import aiohttp
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9",
}


@dataclass
class ParsedOffer:
    bank_name: str
    title: str
    description: str | None
    url: str
    source: str = "bank_site"


BANK_PROMO_SOURCES: list[tuple[str, str]] = [
    ("Zepter Bank", "https://zepterbank.by/bank/newsroom/stock/"),
    ("Priorbank", "https://www.priorbank.by/promotions"),
    ("Альфа-Банк", "https://www.alfabank.by/stock/"),
    ("Белгазпромбанк", "https://belgazprombank.by/personal_banking/actions/"),
    ("МТБанк", "https://www.mtbank.by/promotions_live/"),
]


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _detect_card_tags(text: str) -> str:
    t = text.lower()
    tags: list[str] = []
    if "visa" in t:
        tags.append("visa")
    if "mastercard" in t:
        tags.append("mastercard")
    if "белкарт" in t or "belkart" in t:
        tags.append("belkart")
    if "unionpay" in t:
        tags.append("unionpay")
    if "cashalot" in t:
        tags.append("cashalot")
    if not tags:
        return ""
    return " [card_tags: " + ", ".join(sorted(set(tags))) + "]"


def _title_candidates(soup: BeautifulSoup) -> Iterable[Tag]:
    selectors = [
        "h2",
        "h3",
        "h4",
        ".news-item__title",
        ".promo-card__title",
        ".stock-item__title",
        ".actions__item-title",
        ".article-title",
    ]
    for sel in selectors:
        for node in soup.select(sel):
            if isinstance(node, Tag):
                yield node


def _is_valid_title(title: str) -> bool:
    low = title.lower()
    if len(title) < 8:
        return False
    blacklist = (
        "акции",
        "действующие",
        "завершенные",
        "подробнее",
        "для жизни",
        "бизнесу",
        "отделения",
        "контакты",
        "о банке",
        "курсы валют",
    )
    return not any(x == low or low.startswith(x + " ") for x in blacklist)


def _extract_title_from_container_text(raw: str) -> str | None:
    txt = _normalize(raw)
    if not txt:
        return None
    # В большинстве карточек первая фраза до "Подробнее" — это заголовок акции.
    txt = re.split(r"\bПодробнее\b", txt, maxsplit=1)[0]
    txt = txt.strip(" -:|")
    if not txt:
        return None
    # Иногда в контейнере много текста — берем первые 120 символов.
    if len(txt) > 120:
        txt = txt[:120].rstrip()
    if not _is_valid_title(txt):
        return None
    return txt


def _offers_from_more_links(bank_name: str, page_url: str, soup: BeautifulSoup, seen: set[str]) -> list[ParsedOffer]:
    out: list[ParsedOffer] = []
    # Альфа/МТ/Приор часто имеют карточки с кнопкой "Подробнее".
    for a in soup.find_all("a"):
        if not isinstance(a, Tag):
            continue
        a_text = _normalize(a.get_text(" ", strip=True)).lower()
        if "подробнее" not in a_text:
            continue
        parent = a.parent if isinstance(a.parent, Tag) else None
        if not parent:
            continue
        container = parent
        # Поднимаемся на 2 уровня вверх — часто карточка акции выше кнопки.
        for _ in range(2):
            p = container.parent
            if isinstance(p, Tag):
                container = p
        raw = container.get_text(" ", strip=True)
        title = _extract_title_from_container_text(raw)
        if not title or title in seen:
            continue
        seen.add(title)
        desc = _normalize(raw)
        desc = desc.replace(title, "", 1).strip()
        if "подробнее" in desc.lower():
            desc = re.sub(r"\bПодробнее\b.*$", "", desc, flags=re.IGNORECASE).strip()
        if len(desc) < 20:
            desc = None
        full_text = f"{title} {desc or ''}"
        desc_with_tags = (desc or "") + _detect_card_tags(full_text)
        out.append(
            ParsedOffer(
                bank_name=bank_name,
                title=title[:512],
                description=desc_with_tags[:1200] if desc_with_tags else None,
                url=page_url,
            )
        )
        if len(out) >= 40:
            break
    return out


def _extract_desc_near(node: Tag) -> str | None:
    parent = node.parent if isinstance(node.parent, Tag) else None
    if not parent:
        return None
    for sel in ("p", ".description", ".promo-card__text", ".news-item__text"):
        x = parent.select_one(sel)
        if isinstance(x, Tag):
            txt = _normalize(x.get_text(" ", strip=True))
            if len(txt) >= 20:
                return txt[:500]
    txt = _normalize(parent.get_text(" ", strip=True))
    txt = txt.replace(_normalize(node.get_text(" ", strip=True)), "").strip()
    if len(txt) >= 20:
        return txt[:500]
    return None


def parse_promotions_html(bank_name: str, page_url: str, html: str) -> list[ParsedOffer]:
    soup = BeautifulSoup(html, "lxml")
    out: list[ParsedOffer] = []
    seen: set[str] = set()
    for node in _title_candidates(soup):
        title = _normalize(node.get_text(" ", strip=True))
        if not _is_valid_title(title):
            continue
        if title in seen:
            continue
        seen.add(title)
        desc = _extract_desc_near(node)
        full_text = f"{title} {desc or ''}"
        desc_with_tags = (desc or "") + _detect_card_tags(full_text)
        out.append(
            ParsedOffer(
                bank_name=bank_name,
                title=title[:512],
                description=desc_with_tags[:1200] if desc_with_tags else None,
                url=page_url,
            )
        )
        if len(out) >= 40:
            break
    # Fallback-режим под сайты с карточками и кнопкой "Подробнее"
    if len(out) < 5:
        out.extend(_offers_from_more_links(bank_name, page_url, soup, seen))
    return out


async def _fetch_html(url: str, timeout_sec: float = 35.0) -> str:
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    async with aiohttp.ClientSession(timeout=timeout, headers=DEFAULT_HEADERS) as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            return await resp.text(encoding="utf-8", errors="replace")


async def fetch_and_parse_promotions() -> list[ParsedOffer]:
    offers: list[ParsedOffer] = []
    for bank_name, url in BANK_PROMO_SOURCES:
        try:
            html = await _fetch_html(url)
            parsed = parse_promotions_html(bank_name, url, html)
            # Fallback для Priorbank: часть блоков может быть на /offers.
            if bank_name == "Priorbank" and len(parsed) < 3:
                try:
                    html2 = await _fetch_html("https://www.priorbank.by/offers")
                    parsed2 = parse_promotions_html(bank_name, "https://www.priorbank.by/offers", html2)
                    parsed.extend(parsed2)
                except Exception as e:
                    logger.warning("Priorbank fallback parse failed: %s", e)
            # Небольшая дедупликация
            dedup: dict[str, ParsedOffer] = {}
            for p in parsed:
                dedup[f"{p.bank_name}|{p.title.lower()}"] = p
            parsed = list(dedup.values())
            offers.extend(parsed)
            logger.info("Promotions parsed: %s -> %s offers", bank_name, len(parsed))
        except asyncio.TimeoutError:
            logger.warning("Promotions timeout: %s (%s)", bank_name, url)
        except Exception as e:
            logger.warning("Promotions parse failed: %s (%s): %s", bank_name, url, e)
    return offers
