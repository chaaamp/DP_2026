"""Статическое соответствие подстрок запроса и slug города myfin.by/currency/{slug}."""

from __future__ import annotations

import re


_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify_ru(name: str) -> str:
    t = name.strip().lower().replace("ё", "е")
    t = re.sub(r"[^а-яa-z0-9\- ]+", "", t)
    t = t.replace(" ", "-")
    out = "".join(_TRANSLIT.get(ch, ch) for ch in t)
    out = re.sub(r"-{2,}", "-", out).strip("-")
    return out


def _locative(name: str) -> str:
    t = name.strip().lower().replace("ё", "е")
    if t.endswith("ск"):
        return t + "е"
    if t.endswith("сков"):
        return t + "е"
    if t.endswith("ь"):
        return t[:-1] + "и"
    if t.endswith("а"):
        return t[:-1] + "е"
    if t.endswith("я"):
        return t[:-1] + "е"
    return t


_CITY_NAMES = [
    "Минск", "Березино", "Борисов", "Вилейка", "Воложин", "Дзержинск", "Жодино", "Заславль", "Ивенец",
    "Клецк", "Копыль", "Крупки", "Логойск", "Любань", "Марьина Горка", "Мачулищи", "Молодечно", "Мядель",
    "Нарочь", "Несвиж", "Плещеницы", "Радошковичи", "Слуцк", "Смиловичи", "Смолевичи", "Солигорск",
    "Старобин", "Старые Дороги", "Столбцы", "Узда", "Фаниполь", "Червень",
    "Брест", "Барановичи", "Белоозерск", "Береза", "Высокое", "Ганцевичи", "Давид-Городок", "Дрогичин",
    "Жабинка", "Иваново", "Ивацевичи", "Каменец", "Кобрин", "Лунинец", "Ляховичи", "Малорита",
    "Микашевичи", "Пинск", "Пружаны", "Столин",
    "Витебск", "Барань", "Бешенковичи", "Боровуха", "Браслав", "Верхнедвинск", "Глубокое", "Городок",
    "Докшицы", "Дубровно", "Лепель", "Лиозно", "Миоры", "Новолукомль", "Новополоцк", "Орша", "Полоцк",
    "Поставы", "Россоны", "Руба", "Сенно", "Толочин", "Ушачи", "Чашники", "Шарковщина", "Шумилино",
    "Гомель", "Брагин", "Буда-Кошелево", "Ветка", "Добруш", "Ельск", "Житковичи", "Жлобин", "Калинковичи",
    "Корма", "Костюковка", "Лельчицы", "Лоев", "Лясковичи", "Мозырь", "Наровля", "Октябрьский", "Петриков",
    "Речица", "Рогачев", "Светлогорск", "Туров", "Хойники", "Чечерск",
    "Гродно", "Березовка", "Большая Берестовица", "Боровики", "Волковыск", "Вороново", "Дятлово", "Зельва",
    "Ивье", "Кореличи", "Красносельский", "Лида", "Минчики", "Мир", "Мосты", "Новогрудок", "Островец",
    "Ошмяны", "Россь", "Свислочь", "Скидель", "Слоним", "Сморгонь", "Щучин",
    "Могилев", "Белыничи", "Бобруйск", "Быхов", "Глуск", "Горки", "Кировск", "Климовичи", "Кличев",
    "Костюковичи", "Краснополье", "Кричев", "Круглое", "Мстиславль", "Осиповичи", "Славгород", "Хотимск",
    "Чаусы", "Чериков", "Шклов",
]


# Точечные исправления slug там, где транслит может отличаться от myfin.
_SLUG_OVERRIDES = {
    "белоозерск": "beloozersk",
    "могилев": "mogilev",
    "рогачев": "rogachev",
    "шклов": "shklov",
    "буда-кошелево": "buda-koshelevo",
    "давид-городок": "david-gorodok",
    "марьина горка": "marina-gorka",
}


CITY_SLUG_LABEL_RU: dict[str, str] = {}
MYFIN_CITY_SLUG_BY_PHRASE: dict[str, str] = {}

for city in _CITY_NAMES:
    norm = city.lower().replace("ё", "е")
    slug = _SLUG_OVERRIDES.get(norm, _slugify_ru(city))
    CITY_SLUG_LABEL_RU.setdefault(slug, city)
    MYFIN_CITY_SLUG_BY_PHRASE[norm] = slug
    MYFIN_CITY_SLUG_BY_PHRASE[_locative(city)] = slug

# Доп. частые варианты/опечатки
MYFIN_CITY_SLUG_BY_PHRASE["бобруйске"] = _SLUG_OVERRIDES.get("бобруйск", "bobruisk")
MYFIN_CITY_SLUG_BY_PHRASE["шкл"] = "shklov"
MYFIN_CITY_SLUG_BY_PHRASE["могилеве"] = "mogilev"
MYFIN_CITY_SLUG_BY_PHRASE["могилёве"] = "mogilev"

DEFAULT_CITY_SLUG = "minsk"


def detect_city_slug(text: str) -> str | None:
    t = text.lower().replace("ё", "е")
    for phrase, slug in sorted(MYFIN_CITY_SLUG_BY_PHRASE.items(), key=lambda x: -len(x[0])):
        if phrase in t:
            return slug
    return None


def label_for_slug(slug: str) -> str:
    return CITY_SLUG_LABEL_RU.get(slug, slug)


def in_city_phrase_for_slug(slug: str) -> str:
    return _locative(label_for_slug(slug))


def default_currency_user_message(slug: str) -> str:
    return f"актуальные курсы доллара евро и рубля НБРБ и банков в {in_city_phrase_for_slug(slug)}"


def myfin_city_list() -> list[str]:
    return sorted(set(CITY_SLUG_LABEL_RU.keys()))
