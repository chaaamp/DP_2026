# Архитектура системы

Ниже — схема в формате [Mermaid](https://mermaid.js.org/). Просмотр: VS Code (расширение Mermaid), GitHub при пуше, или [mermaid.live](https://mermaid.live) (вставьте код из блока — можно экспортировать PNG/SVG для ВКР).

## Логическая архитектура и потоки данных

```mermaid
%%{
  init: {
    "theme": "base",
    "themeVariables": {
      "background": "#ffffff",
      "primaryColor": "#ffffff",
      "primaryTextColor": "#000000",
      "primaryBorderColor": "#000000",
      "secondaryColor": "#ffffff",
      "secondaryTextColor": "#000000",
      "secondaryBorderColor": "#000000",
      "tertiaryColor": "#ffffff",
      "tertiaryTextColor": "#000000",
      "tertiaryBorderColor": "#000000",
      "lineColor": "#000000",
      "arrowheadColor": "#000000",
      "clusterBkg": "#ffffff",
      "clusterBorder": "#000000",
      "titleColor": "#000000",
      "edgeLabelBackground": "#ffffff",
      "edgeLabelColor": "#000000",
      "nodeTextColor": "#000000",
      "actorBkg": "#ffffff",
      "actorBorder": "#000000",
      "actorTextColor": "#000000",
      "actorLineColor": "#000000",
      "labelTextColor": "#000000",
      "loopTextColor": "#000000",
      "noteBkgColor": "#ffffff",
      "noteTextColor": "#000000",
      "noteBorderColor": "#000000"
    },
    "themeCSS": ".cluster .cluster-label span,.cluster .cluster-label div{color:#000!important}.cluster rect{fill:#fff!important;stroke:#000!important}.node rect,.node circle,.node ellipse,.node polygon,.node path{fill:#fff!important;stroke:#000!important;color:#000!important}.node .label,.nodeLabel{color:#000!important}.edgePath .path{stroke:#000!important}.flowchart-link{stroke:#000!important}.marker,.flowchart-arrowhead path{fill:#000!important;stroke:#000!important}.edgeLabel,.edgeLabel p,.edgeLabel span{background-color:#fff!important;color:#000!important}.edgeLabel rect{fill:#fff!important;stroke:#000!important}"
  }
}%%
flowchart TB
    subgraph clients["Клиентский уровень"]
        U[("Пользователь")]
        TG["Telegram-бот\n(services/telegram_bot)"]
    end

    subgraph gateway_layer["Шлюз"]
        GW["API Gateway :8000\n(services/gateway)"]
    end

    subgraph services["Микросервисы"]
        AUTH["Auth Service :8001\nJWT, регистрация по telegram_id"]
        BANK["Banking Service :8002\nкарты, история чата"]
        ASST["Assistant Service :8003\nNLP, курсы, ответы"]
        PARS["Parser Service :8004\nmyfin, акции банков"]
    end

    subgraph data["Данные"]
        PG[("PostgreSQL 16\nbank_assistant")]
        RD[("Redis 7\nкэш курсов, профиль контекста")]
    end

    subgraph external["Внешние источники"]
        MYFIN["myfin.by\nкурсы по городам"]
        PROMO["Сайты банков\nпромо / акции"]
    end

    U --> TG
    TG -->|"HTTPS + JWT"| GW
    GW --> AUTH
    GW --> BANK
    GW --> ASST

    AUTH --> PG
    BANK --> PG
    ASST --> PG
    ASST --> RD
    PARS --> MYFIN
    PARS --> PROMO
    PARS --> RD
    PARS --> PG

    ASST -.->|"чтение курсов"| RD
    PARS -.->|"запись курсов\nmyfin:city:{slug}"| RD
```

## Развёртывание (Docker Compose)

```mermaid
%%{
  init: {
    "theme": "base",
    "themeVariables": {
      "background": "#ffffff",
      "primaryColor": "#ffffff",
      "primaryTextColor": "#000000",
      "primaryBorderColor": "#000000",
      "secondaryColor": "#ffffff",
      "secondaryTextColor": "#000000",
      "secondaryBorderColor": "#000000",
      "tertiaryColor": "#ffffff",
      "tertiaryTextColor": "#000000",
      "tertiaryBorderColor": "#000000",
      "lineColor": "#000000",
      "arrowheadColor": "#000000",
      "clusterBkg": "#ffffff",
      "clusterBorder": "#000000",
      "titleColor": "#000000",
      "edgeLabelBackground": "#ffffff",
      "edgeLabelColor": "#000000",
      "nodeTextColor": "#000000",
      "actorBkg": "#ffffff",
      "actorBorder": "#000000",
      "actorTextColor": "#000000",
      "actorLineColor": "#000000",
      "labelTextColor": "#000000",
      "loopTextColor": "#000000",
      "noteBkgColor": "#ffffff",
      "noteTextColor": "#000000",
      "noteBorderColor": "#000000"
    },
    "themeCSS": ".cluster .cluster-label span,.cluster .cluster-label div{color:#000!important}.cluster rect{fill:#fff!important;stroke:#000!important}.node rect,.node circle,.node ellipse,.node polygon,.node path{fill:#fff!important;stroke:#000!important;color:#000!important}.node .label,.nodeLabel{color:#000!important}.edgePath .path{stroke:#000!important}.flowchart-link{stroke:#000!important}.marker,.flowchart-arrowhead path{fill:#000!important;stroke:#000!important}.edgeLabel,.edgeLabel p,.edgeLabel span{background-color:#fff!important;color:#000!important}.edgeLabel rect{fill:#fff!important;stroke:#000!important}"
  }
}%%
flowchart LR
    subgraph compose["docker-compose"]
        direction TB
        TG2[telegram_bot]
        GW2[gateway]
        A2[auth_service]
        B2[banking_service]
        S2[assistant_service]
        P2[parser_service]
        PG2[(postgres)]
        R2[(redis)]
    end

    TG2 --> GW2
    GW2 --> A2
    GW2 --> B2
    GW2 --> S2
    A2 --> PG2
    B2 --> PG2
    S2 --> PG2
    S2 --> R2
    P2 --> PG2
    P2 --> R2
    S2 -. depends_on .-> P2
```

## Краткое пояснение к связям

| Компонент | Назначение |
|-----------|------------|
| **Telegram-бот** | Диалог, кнопки, команды; ходит только в **Gateway**. |
| **Gateway** | Единая точка входа, прокси к Auth / Banking / Assistant с заголовком `Authorization`. |
| **Auth** | Регистрация пользователя, выдача JWT. |
| **Banking** | Карты пользователя, история чата с ассистентом. |
| **Assistant** | Классификатор намерений, RAG по курсам из Redis, ответы HTML/текст; читает историю из БД. |
| **Parser** | Периодический парсинг myfin и промо; пишет **Redis** (курсы) и **PostgreSQL** (предложения). |
| **PostgreSQL** | Общая БД для всех сервисов (модели в `shared`). |
| **Redis** | Кэш `myfin:city:…`, счётчики профиля для контекста диалога. |
