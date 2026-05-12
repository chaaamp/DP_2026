# PlantUML-диаграммы последовательности

Файлы в стиле примера: **autonumber**, участники, **caption** внизу (подставьте номер рисунка в тексте для ВКР).

| Файл | Содержание |
|------|------------|
| `sequence-currency-chat.puml` | Запрос курса: бот → Gateway → Auth (опц.) → Assistant → PG/RD → ответ → Banking → сохранение истории |
| `sequence-register-first-rates.puml` | /start или кнопка города: регистрация, запрос ассистента, кэш Redis, сохранение чата |
| `sequence-parser-myfin.puml` | Parser: промо в PG, цикл городов, myfin → Redis + CurrencyRate |

## Как получить PNG / SVG

1. **Расширение в IDE** (PlantUML integration + Graphviz при необходимости).
2. **Онлайн:** [plantuml.com/plantuml](https://www.plantuml.com/plantuml) — вставить содержимое `.puml`.
3. **CLI (Java):** скачать `plantuml.jar`, затем  
   `java -jar plantuml.jar docs/plantuml/sequence-currency-chat.puml`

Официальная документация: https://plantuml.com/sequence-diagram

## Папка `diploma/` — набор для ВКР

Набор **sequence**-диаграмм основных сценариев и общий `include-skinparams.puml`: см. `docs/plantuml/diploma/README.md`.
