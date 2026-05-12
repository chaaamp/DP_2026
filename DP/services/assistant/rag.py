
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Literal

from shared.currency_focus import PairFocus

IntentSide = Literal["buy", "sell", "neutral"]

__all__ = ["BankRAG", "IntentSide", "RagCandidate", "detect_user_side"]


def _as_float(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return math.nan


def detect_user_side(message: str) -> IntentSide:
    t = message.lower()
    buy_markers = (
        "купить",
        "покупка",
        "покупаю",
        "нужен доллар",
        "где взять",
        "где купить",
    )
    sell_markers = (
        "продать",
        "продаю",
        "сдать",
        "сдаю",
        "обменять",
        "меняю",
        "выгоднее сдать",
        "куда сдать",
        "где сдать",
    )
    if any(m in t for m in buy_markers):
        return "buy"
    if any(m in t for m in sell_markers):
        return "sell"
    return "neutral"


@dataclass
class RagCandidate:
    bank: dict[str, Any]
    score: float
    reason: str


class BankRAG:
    """Лёгкий RAG поверх курсов банков в Redis-пейлоаде myfin."""

    def _build_doc(self, bank: dict[str, Any]) -> str:
        name = str(bank.get("name", ""))
        alias = str(bank.get("alias", ""))
        usd = bank.get("usd") or {}
        eur = bank.get("eur") or {}
        rub = bank.get("rub100") or {}
        parts = [
            name,
            alias,
            f"usd покупка {usd.get('buy')} продажа {usd.get('sell')}",
            f"eur покупка {eur.get('buy')} продажа {eur.get('sell')}",
            f"rub100 покупка {rub.get('buy')} продажа {rub.get('sell')}",
        ]
        for br in (bank.get("branches") or [])[:8]:
            addr = str(br.get("address", ""))
            if addr:
                parts.append(addr)
        return " ".join(parts).lower()

    def _price_score(self, bank: dict[str, Any], focus: PairFocus, side: IntentSide) -> tuple[float, str]:
        if focus == "USD":
            pair = bank.get("usd") or {}
            buy_v = _as_float(pair.get("buy"))
            sell_v = _as_float(pair.get("sell"))
        elif focus == "EUR":
            pair = bank.get("eur") or {}
            buy_v = _as_float(pair.get("buy"))
            sell_v = _as_float(pair.get("sell"))
        else:
            pair = bank.get("rub100") or {}
            buy_v = _as_float(pair.get("buy"))
            sell_v = _as_float(pair.get("sell"))

        if math.isnan(buy_v) and math.isnan(sell_v):
            return 0.0, "нет данных по курсу"

        # Пользователь покупает валюту -> смотрим sell (чем ниже, тем лучше).
        if side == "buy":
            if math.isnan(sell_v):
                return 0.0, "нет цены продажи"
            return -sell_v, "ниже цена продажи"

        # Пользователь продаёт валюту -> смотрим buy (чем выше, тем лучше для клиента).
        if side == "sell":
            if math.isnan(buy_v):
                return 0.0, "нет цены покупки"
            return buy_v, "выше цена покупки"

        # Нейтрально: как сценарий «купить валюту» — выгоднее ниже «продаёт».
        if not math.isnan(sell_v):
            return -sell_v, "ниже цена продажи"
        if not math.isnan(buy_v):
            return buy_v, "есть только покупка"
        return 0.0, "нет цен"

    def rank(self, user_query: str, banks: list[dict[str, Any]], focus: PairFocus, top_k: int = 5) -> list[RagCandidate]:
        if not banks:
            return []

        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        docs = [self._build_doc(b) for b in banks]
        query = re.sub(r"\s+", " ", user_query.strip().lower())
        tfidf = TfidfVectorizer(ngram_range=(1, 2), min_df=1)
        x = tfidf.fit_transform(docs + [query])
        sims = cosine_similarity(x[-1], x[:-1]).ravel()

        side = detect_user_side(user_query)
        raw_scores: list[tuple[int, float, float, str]] = []
        for i, bank in enumerate(banks):
            semantic = float(sims[i])
            price_signal, reason = self._price_score(bank, focus, side)
            raw_scores.append((i, semantic, price_signal, reason))

        # Нормируем ценовой сигнал по выборке [0..1]: лучший курс всегда 1, худший 0,
        # чтобы сравнение «выше покупает / ниже продаёт» не перебивалось масштабом чисел курса.
        prices = [t[2] for t in raw_scores]
        lo, hi = min(prices), max(prices)
        span = hi - lo + 1e-12
        items: list[RagCandidate] = []
        for i, semantic, price_signal, reason in raw_scores:
            price_norm = (price_signal - lo) / span if span > 1e-11 else 0.5
            combined = (semantic * 0.65) + (price_norm * 0.35)
            items.append(RagCandidate(bank=banks[i], score=combined, reason=reason))

        items.sort(key=lambda c: c.score, reverse=True)
        return items[:top_k]
