# Sequence-диаграммы микросервисов

Файлы описывают **внутреннюю работу** сервисов `banking`, `parser`, `assistant` (взаимодействие с БД, Redis, модулями). Стили: `!include ../diploma/include-skinparams.puml` — рендерите из каталога `docs/plantuml` или задайте include path.

| Файл | Сервис |
|------|--------|
| `sequence-banking-service.puml` | JWT, история чата, CRUD карт, expiring-soon, mark-expiry-notified |
| `sequence-parser-service.puml` | lifespan, `parser_loop`, `parse_and_store`, промо, myfin по городам, Redis, `CurrencyRate` |
| `sequence-assistant-service.puml` | POST `/chat`: классификатор, эвристики, история, профиль Redis, ветки intent, обновление профиля |

Подпись к рисунку: директива `caption` в конце каждого файла (при необходимости замените номер для ВКР).
