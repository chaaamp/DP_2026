# Sequence-диаграммы для диплома (PlantUML)

Все файлы в этой папке — **диаграммы последовательности** (`@startuml` … `@enduml`), общие стили в `include-skinparams.puml` (белый фон, чёрные границы).

Подключение в каждом файле: первая строка после `@startuml` — `!include include-skinparams.puml`  
При рендере PlantUML должен находить `include-skinparams.puml` **в той же папке**, что и `.puml` (или задайте `PLANTUML_INCLUDE_PATH`).

## Список диаграмм

| Файл | Содержание |
|------|------------|
| `sequence-01-chat-currency-history.puml` | Полный сценарий: бот → Gateway → Auth (опц.) → Assistant → PostgreSQL / Redis → ответ → Banking → история |
| `sequence-02-currency-answer-branches.puml` | Внутри Assistant: Redis GET и ветки ответа (ошибка кэша / банк / НБРБ / таблица+RAG) |
| `sequence-03-parser-myfin-promo.puml` | Parser: промо в PostgreSQL, цикл городов, myfin → Redis + CurrencyRate |
| `sequence-04-auth-register-jwt.puml` | Регистрация по `telegram_id`, запись User, выдача JWT |
| `sequence-05-gateway-jwt-proxy.puml` | Gateway: OPTIONS, публичные пути, проверка JWT, прокси на микросервис |
| `sequence-06-telegram-text-routing.puml` | Бот: мастер карты, локальные ответы, Banking, пайплайн чата |
| `sequence-07-special-offers-intent.puml` | Упрощённо: эвристика intent + выборка предложений и HTML (детали см. код `_format_offers`) |

Подпись к рисунку — директива **`caption`** перед `@enduml`; при вставке в ВКР замените «Рисунок —» на номер по ГОСТ.

## Рендер

- Плагин PlantUML в IDE, или
- `java -jar plantuml.jar docs/plantuml/diploma/*.puml`, или
- сервер / расширение VS Code.

Ранее созданные диаграммы в `docs/plantuml/` (`sequence-currency-chat.puml` и др.) можно оставить как черновики или удалить дубликаты по смыслу.
