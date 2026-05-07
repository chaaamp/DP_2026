"""Локальное обучение классификатора и сохранение в models/intent_model.joblib"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "assistant"))

from intent_classifier import IntentClassifier  # noqa: E402


def main() -> None:
    out = ROOT / "models" / "intent_model.joblib"
    out.parent.mkdir(parents=True, exist_ok=True)
    clf = IntentClassifier()
    clf.fit()
    clf.save(out)
    print(f"Saved to {out}")


if __name__ == "__main__":
    main()
