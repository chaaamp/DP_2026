from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from shared.myfin_cities import detect_city_slug


TRAINING_DATA: list[tuple[str, str]] = [
    ("какой курс доллара в минске", "currency_rate"),
    ("сколько стоит евро сегодня", "currency_rate"),
    ("курс рубля к белорусскому рублю", "currency_rate"),
    ("покажи курс usd byn", "currency_rate"),
    ("конвертация доллара в бр", "currency_rate"),
    ("в каких банках лучший курс доллара в минске", "currency_rate"),
    ("где выгоднее купить доллары адрес отделения", "currency_rate"),
    ("подскажи банки с хорошим курсом евро в гродно", "currency_rate"),
    ("курс доллара в могилеве", "currency_rate"),
    ("актуальные курсы в бресте", "currency_rate"),
    ("сколько сегодня евро в витебске", "currency_rate"),
    ("доллар в гомеле нбрб", "currency_rate"),
    ("курс рубля пинск", "currency_rate"),
    ("какие акции растут", "stocks"),
    ("курс акций приорбанка", "stocks"),
    ("индекс биржи сегодня", "stocks"),
    ("дивиденды по акциям", "stocks"),
    ("стоимость бумаг на бирже", "stocks"),
    ("спецпредложения банков беларуси", "special_offers"),
    ("какие программы лояльности у банков", "special_offers"),
    ("выгодный вклад в каком банке", "special_offers"),
    ("акции банков на кредит", "special_offers"),
    ("промо и бонусы от банка", "special_offers"),
    ("скидки в магазинах минска", "discounts"),
    ("промокоды skidka online", "discounts"),
    ("где дешевле продукты со скидкой", "discounts"),
    ("кэшбэк и скидки по картам", "discounts"),
    ("распродажа на slivki", "discounts"),
    ("покажи историю переписки", "chat_history"),
    ("что я тебе писал раньше", "chat_history"),
    ("напомни прошлые сообщения", "chat_history"),
    ("история чата", "chat_history"),
    ("последние вопросы в диалоге", "chat_history"),
    ("очисти историю чата", "clear_history"),
    ("удали всю переписку", "clear_history"),
    ("сбрось диалог", "clear_history"),
    ("забудь что я писал", "clear_history"),
    ("clear my chat history", "clear_history"),
]


@dataclass
class IntentResult:
    intent: str
    confidence: float
    entities: dict[str, Any] = field(default_factory=dict)


class EntityExtractor:
    # Порядок: сначала евро/рубль, потом доллар — чтобы «курс евро и доллара» не ловил только USD
    _CURRENCY_RULES: tuple[tuple[str, str], ...] = (
        ("евро", "EUR"),
        ("eur", "EUR"),
        ("рубл", "RUB"),
        ("руб.", "RUB"),
        ("100 руб", "RUB"),
        ("rub", "RUB"),
        ("российск", "RUB"),
        ("доллар", "USD"),
        ("доллара", "USD"),
        ("usd", "USD"),
        ("$", "USD"),
    )

    def extract(self, text: str) -> dict[str, Any]:
        t = text.lower()
        out: dict[str, Any] = {}
        for needle, code in self._CURRENCY_RULES:
            if needle in t:
                out["currency"] = code
                break
        slug = detect_city_slug(text)
        if slug:
            out["city_slug"] = slug
        if "сегодня" in t:
            out["date_ref"] = "today"
        elif "завтра" in t:
            out["date_ref"] = "tomorrow"
        m = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{2,4})\b", t)
        if m:
            out["date"] = m.group(0).replace("/", ".")
        return out


class IntentClassifier:
    def __init__(self) -> None:
        self._pipeline: Pipeline | None = None
        self._entities = EntityExtractor()

    def fit(self, labeled: list[tuple[str, str]] | None = None) -> None:
        data = labeled or TRAINING_DATA
        texts, labels = zip(*data)
        self._pipeline = Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(
                        ngram_range=(1, 2),
                        min_df=1,
                        sublinear_tf=True,
                    ),
                ),
                (
                    "clf",
                    LogisticRegression(max_iter=500, class_weight="balanced"),
                ),
            ]
        )
        self._pipeline.fit(texts, labels)

    def predict(self, text: str) -> IntentResult:
        if self._pipeline is None:
            raise RuntimeError("Call fit() or load() first")
        proba = self._pipeline.predict_proba([text])[0]
        best_i = int(np.argmax(proba))
        intent = str(self._pipeline.named_steps["clf"].classes_[best_i])
        conf = float(proba[best_i])
        return IntentResult(
            intent=intent,
            confidence=conf,
            entities=self._entities.extract(text),
        )

    def save(self, path: str | Path) -> None:
        if self._pipeline is None:
            raise RuntimeError("Nothing to save")
        joblib.dump({"pipeline": self._pipeline}, path)

    def load(self, path: str | Path) -> None:
        payload = joblib.load(path)
        self._pipeline = payload["pipeline"]


if __name__ == "__main__":
    clf = IntentClassifier()
    clf.fit()
    r = clf.predict("какой курс доллара в минске на 10.04.2026?")
    print(json.dumps({"intent": r.intent, "confidence": r.confidence, "entities": r.entities}, ensure_ascii=False, indent=2))
