from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup, Tag

from shared.myfin_cities import myfin_city_list

logger = logging.getLogger(__name__)

MYFIN_BASE = "https://myfin.by"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9",
}


@dataclass
class BranchInfo:
    address: str
    url: str
    usd_buy: float | None = None
    usd_sell: float | None = None


@dataclass
class BankRates:
    bank_name: str
    bank_alias: str
    usd_buy: float
    usd_sell: float
    eur_buy: float
    eur_sell: float
    rub100_buy: float
    rub100_sell: float
    branches: list[BranchInfo] = field(default_factory=list)


def city_url(slug: str) -> str:
    return f"{MYFIN_BASE}/currency/{slug}"


def _city_phrases(label: str) -> list[str]:
    base = re.sub(r"\s+", " ", label.strip().lower())
    if not base:
        return []
    out = {base}
    if base.endswith("ск"):
        out.add(base + "е")
    if base.endswith("ль"):
        out.add(base[:-1] + "е")
    if base.endswith("ь"):
        out.add(base[:-1] + "и")
    return sorted(out)


async def fetch_text(url: str, timeout_sec: float = 35.0) -> str:
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    async with aiohttp.ClientSession(headers=DEFAULT_HEADERS, timeout=timeout) as session:
        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                return await resp.text(encoding="utf-8", errors="replace")
        except asyncio.TimeoutError:
            raise RuntimeError("Request timeout") from None
        except aiohttp.ClientError as e:
            raise RuntimeError(f"Network error: {e}") from None


def discover_city_entries(html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a in soup.select("a[href]"):
        href = (a.get("href") or "").strip()
        m = re.match(r"^/currency/([a-z][a-z0-9-]{1,50})/?$", href)
        if not m:
            continue
        slug = m.group(1).lower()
        if slug in {"converter", "archive"}:
            continue
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if len(text) < 2:
            continue
        if slug in seen:
            continue
        seen.add(slug)
        out.append((slug, text))
    return out


async def discover_city_slugs_and_phrases() -> tuple[list[str], dict[str, str]]:
    urls = [f"{MYFIN_BASE}/currency", city_url("minsk")]
    entries: dict[str, str] = {}
    for url in urls:
        try:
            html = await fetch_text(url)
            for slug, label in discover_city_entries(html):
                entries.setdefault(slug, label)
        except Exception as e:
            logger.warning("City discovery failed on %s: %s", url, e)
    if not entries:
        slugs = default_city_slugs()
        phrases: dict[str, str] = {}
        return slugs, phrases
    slugs = sorted(entries.keys())
    phrase_map: dict[str, str] = {}
    for slug, label in entries.items():
        for phrase in _city_phrases(label):
            phrase_map.setdefault(phrase, slug)
    return slugs, phrase_map


def _float_from_cell(td: Tag | None) -> float | None:
    if td is None:
        return None
    span = td.find("span")
    if not span:
        return None
    txt = span.get_text(strip=True)
    m = re.search(r"(\d+[.,]\d+|\d+)", txt.replace(",", "."))
    if not m:
        return None
    return float(m.group(1).replace(",", "."))


def _parse_nbrb_from_text(html: str) -> dict[str, dict[str, float]]:
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text("\n", strip=True)
    low = text.lower()
    if "капч" in low:
        raise RuntimeError("Captcha suspected")

    # Таблица НБРБ на странице: заголовок «НБРБ», затем «Сегодня», затем три курса
    m = re.search(r"НБРБ\s+Сегодня", text)
    if not m:
        m = re.search(r"НБРБ[\s\n]+Сегодня", text)
    if not m:
        raise ValueError("NBRB block header not found")
    idx = m.start()
    chunk = text[idx : idx + 1200]
    numbers: list[float] = []
    for rx in re.finditer(r"\d+[.,]\d+", chunk):
        try:
            v = float(rx.group(0).replace(",", "."))
        except ValueError:
            continue
        if 2.0 < v < 6.0:
            numbers.append(v)
    if len(numbers) < 3:
        raise ValueError("Not enough NBRB rates after header")
    return {
        "USD/BYN": {"buy": numbers[0], "sell": numbers[0]},
        "EUR/BYN": {"buy": numbers[1], "sell": numbers[1]},
        "RUB/BYN": {"buy": numbers[2], "sell": numbers[2]},
    }


def _parse_branches_table(additional_tr: Tag) -> list[BranchInfo]:
    out: list[BranchInfo] = []
    inner = additional_tr.select_one("table.currencies-courses--branches tbody")
    if not inner:
        return out
    for br in inner.select("tr"):
        a = br.select_one("a.currencies-courses__branch-name")
        if not a or not isinstance(a, Tag):
            continue
        href = a.get("href") or ""
        full_url = urljoin(MYFIN_BASE, href) if href else ""
        addr = a.get_text(" ", strip=True)
        cells = br.select("td.currencies-courses__currency-cell")
        ub = _float_from_cell(cells[0] if len(cells) > 0 else None)
        us = _float_from_cell(cells[1] if len(cells) > 1 else None)
        out.append(BranchInfo(address=addr, url=full_url, usd_buy=ub, usd_sell=us))
    return out


def parse_currency_page(html: str, city_slug: str) -> dict[str, Any]:
    """
    Парсит страницу myfin /currency/{city}: НБРБ, коммерческие банки, отделения.
    """
    soup = BeautifulSoup(html, "lxml")
    nbrb = _parse_nbrb_from_text(html)

    banks: list[BankRates] = []
    mains = soup.select('tr.currencies-courses__row-main[data-row-type="default"]')
    for tr in mains:
        if not isinstance(tr, Tag):
            continue
        alias = (tr.get("data-bank-sef-alias") or "").strip()
        if not alias:
            continue
        tds = tr.find_all("td", class_=lambda c: c and "currencies-courses__currency-cell" in c)
        if len(tds) < 6:
            continue
        rates = [_float_from_cell(td) for td in tds[:6]]
        if any(x is None for x in rates):
            continue
        first_td = tr.find("td")
        bank_name = ""
        if first_td:
            bank_name = first_td.get_text(" ", strip=True)
            bank_name = re.sub(r"\s+", " ", bank_name)
        banks.append(
            BankRates(
                bank_name=bank_name or alias,
                bank_alias=alias,
                usd_buy=rates[0] or 0,
                usd_sell=rates[1] or 0,
                eur_buy=rates[2] or 0,
                eur_sell=rates[3] or 0,
                rub100_buy=rates[4] or 0,
                rub100_sell=rates[5] or 0,
            )
        )

        nxt = tr.find_next_sibling("tr")
        if nxt and isinstance(nxt, Tag) and "currencies-courses__row-additional" in (nxt.get("class") or []):
            branches = _parse_branches_table(nxt)
            if branches:
                banks[-1].branches = branches[:40]

    # Топ банков: выгоднее купить USD у банка — ниже колонка «Продаёт» (usd_sell)
    sorted_buy_usd = sorted(banks, key=lambda b: b.usd_sell)[:10]

    return {
        "source": "myfin.by",
        "city_slug": city_slug,
        "page_url": city_url(city_slug),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "nbrb": nbrb,
        "banks": [
            {
                "name": b.bank_name,
                "alias": b.bank_alias,
                "usd": {"buy": b.usd_buy, "sell": b.usd_sell},
                "eur": {"buy": b.eur_buy, "sell": b.eur_sell},
                "rub100": {"buy": b.rub100_buy, "sell": b.rub100_sell},
                "branches": [
                    {"address": br.address, "url": br.url, "usd_buy": br.usd_buy, "usd_sell": br.usd_sell}
                    for br in b.branches
                ],
            }
            for b in banks
        ],
        "top_buy_usd": [b.bank_alias for b in sorted_buy_usd[:5]],
        "meta": {
            "banks_count": len(banks),
            "note": "Курсы коммерческих банков и отделений — с myfin.by; НБРБ — блок на той же странице.",
        },
    }


async def build_city_payload(city_slug: str) -> dict[str, Any]:
    url = city_url(city_slug)
    html = await fetch_text(url)
    return parse_currency_page(html, city_slug)


def rates_to_db_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Сохраняем в БД только сводные курсы НБРБ по городу."""
    rows: list[dict[str, Any]] = []
    src = "myfin"
    city = payload.get("city_slug", "minsk")
    nbrb = payload.get("nbrb") or {}
    for pair, bs in nbrb.items():
        rows.append(
            {
                "source": src,
                "city": city,
                "pair": pair,
                "rate_buy": Decimal(str(bs["buy"])),
                "rate_sell": Decimal(str(bs["sell"])),
            }
        )
    return rows


def default_city_slugs() -> list[str]:
    return myfin_city_list()
