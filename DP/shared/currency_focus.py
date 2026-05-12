"""Определение, по какой валютной паре (USD/EUR/RUB) ранжировать банки в ответе."""

from __future__ import annotations

import re
from typing import Any, Literal

PairFocus = Literal["USD", "EUR", "RUB"]


def detect_pair_focus(message: str, entities: dict[str, Any] | None = None) -> PairFocus:
    """
    Выбор пары для топа банков. НБРБ в ответе всегда показываем по всем трём.
    Приоритет: явная сущность классификатора → ключевые слова (евро/рубль до доллара).
    """
    ent = entities or {}
    cur = ent.get("currency")
    if cur == "EUR":
        return "EUR"
    if cur == "RUB":
        return "RUB"
    if cur == "USD":
        return "USD"

    t = message.lower()
    # Контекст из merge: «… | контекст: … валюта EUR»
    m_ctx = re.search(r"\bвалюта\s+(usd|eur|rub)\b", t)
    if m_ctx:
        return str(m_ctx.group(1)).upper()  # type: ignore[return-value]

    if re.search(r"евро|\beur\b", t):
        return "EUR"
    if re.search(r"рубл|руб\.|руб\b|\brub\b|100\s*руб|российск", t):
        return "RUB"
    if re.search(r"доллар|\busd\b|\$", t):
        return "USD"

    return "USD"


def pair_title_ru(focus: PairFocus) -> str:
    return {
        "USD": "доллару USD",
        "EUR": "евро EUR",
        "RUB": "100 российских рублей",
    }[focus]


def nbrb_highlight_pair(focus: PairFocus) -> str | None:
    return {"USD": "USD/BYN", "EUR": "EUR/BYN", "RUB": "RUB/BYN"}.get(focus)
