"""Соответствие подстрок в запросе пользователя и slug города на myfin.by/currency/{slug}."""

from __future__ import annotations

# Ключ — подстрока в нижнем регистре (для поиска in text)
MYFIN_CITY_SLUG_BY_PHRASE: dict[str, str] = {
    "минск": "minsk",
    "минске": "minsk",
    "брест": "brest",
    "бресте": "brest",
    "витебск": "vitebsk",
    "витебске": "vitebsk",
    "гомель": "gomel",
    "гомеле": "gomel",
    "гродно": "grodno",
    "гродне": "grodno",
    "могилев": "mogilev",
    "могилёв": "mogilev",
    "могилеве": "mogilev",
    "пинск": "pinsk",
    "пинске": "pinsk",
}


def detect_city_slug(text: str) -> str | None:
    t = text.lower()
    # Длинные фразы раньше коротких не нужны — уникальные ключи
    for phrase, slug in sorted(MYFIN_CITY_SLUG_BY_PHRASE.items(), key=lambda x: -len(x[0])):
        if phrase in t:
            return slug
    return None


DEFAULT_CITY_SLUG = "minsk"

CITY_SLUG_LABEL_RU: dict[str, str] = {
    "minsk": "Минск",
    "brest": "Брест",
    "vitebsk": "Витебск",
    "gomel": "Гомель",
    "grodno": "Гродно",
    "mogilev": "Могилёв",
    "pinsk": "Пинск",
}


def label_for_slug(slug: str) -> str:
    return CITY_SLUG_LABEL_RU.get(slug, slug)


def in_city_phrase_for_slug(slug: str) -> str:
    """Фраза «в …» для запроса к парсеру/классификатору (падеж «где»)."""
    m = {
        "minsk": "минске",
        "brest": "бресте",
        "vitebsk": "витебске",
        "gomel": "гомеле",
        "grodno": "гродне",
        "mogilev": "могилеве",
        "pinsk": "пинске",
    }
    return m.get(slug, label_for_slug(slug))


def default_currency_user_message(slug: str) -> str:
    return (
        f"актуальные курсы доллара евро и рубля НБРБ и банков "
        f"в {in_city_phrase_for_slug(slug)}"
    )


def myfin_city_list() -> list[str]:
    return list(dict.fromkeys(MYFIN_CITY_SLUG_BY_PHRASE.values()))
