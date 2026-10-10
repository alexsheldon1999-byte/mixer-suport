# План развития: платформа поддержки для комьюнити-менеджеров

> Статус: черновик к согласованию. Git не трогаем — работаем локально.
> База — существующий бот поддержки (`super-mixer`). Мы переиспользуем зрелое
> ядро тикетов и переупаковываем продукт вокруг веб-панели.

---

## 1. Продуктовое видение

Превращаем «бот + панель тикетов» в **полноценный веб-ресурс для команды
поддержки**, где:

- Пользователи обращаются в поддержку **через личку бота в Telegram** и
  **через тикет-канал в Discord**.
- Вся работа комьюнити-менеджеров (КМ) происходит **в веб-панели**, а не в
  Telegram-группе. Бот только принимает входящие и доставляет ответы.
- Есть две роли: **superuser** (контроль и управление) и **cm** (работа с
  тикетами).

### Ключевые решения (согласовано)

| Вопрос | Решение |
|---|---|
| Где работают КМ | **Только веб-панель.** Группа поддержки Telegram (топики, react/close-кнопки, reply) удаляется. |
| Вход через Discord | **Канал на сервере** (модель «тред-на-тикет»). |
| Назначение тикетов | **Общий пул + захват** (claim): кто первый ответил — тот и ведёт. |
| Метрика «время реакции» | **First response time**: от создания тикета до первого ответа КМ. |
| Хранилище | **SQLite (только он).** Postgres/Supabase выпиливаем. |
| Хостинг | **Собственный VPS** (не Render). |
| Приём Telegram | **Long polling (`getUpdates`)**, без webhook. |
| Приём Discord | **Gateway (исходящий WebSocket).** |

Обе точки входа бота — **чисто исходящие** подключения. Публичный вход нужен
только для веб-панели (см. §13).

### Открытые решения (нужно подтвердить, см. §11 / §13)

1. **Доступ к панели**: (A) публичный домен + HTTPS (Caddy) vs (B) без открытых
   портов (Tailscale/WireGuard или Cloudflare Tunnel).
2. Discord: «тред-на-тикет» vs плоский канал.
3. Реалтайм: SSE сразу vs polling на первом срезе.
4. Медиа: text-first MVP vs сразу вложения.
5. Google Sheets: выпиливаем окончательно?

---

## 2. Роли и их возможности

### Superuser
- Видит **все тикеты** всех КМ — **только для контроля, без взаимодействия**
  (не может отвечать, брать, закрывать).
- **Создаёт аккаунты КМ** из своей панели (логин, пароль, имя).
- Деактивирует КМ и сбрасывает им пароли.
- **Контроль за КМ** — главная функция:
  - клик по КМ → его **закрытые тикеты за день**;
  - **графики времени реакции** с переключателем **день / неделя / месяц**;
  - живой ростер: кто онлайн, сколько в работе, среднее время реакции.

### Community Manager (КМ)
- **Современный информативный дашборд** (не шаблонный): KPI, активность,
  мини-графики.
- **Все тикеты** (общий пул) с возможностью:
  - взять тикет в работу (claim);
  - **ответить пользователю в боте прямо из панели**;
  - закрыть тикет;
  - видеть полный диалог.

---

## 3. Архитектура

### 3.1 Слой адаптеров каналов

Сейчас логика тикетов сшита с Telegram. Вводим абстракцию, чтобы Telegram и
Discord были взаимозаменяемыми источниками.

```
Платформа (TG / Discord)
        │  входящее (исходящий poll / gateway)
        ▼
   ChannelAdapter ──parse_inbound──► InboundMessage
        ▲                                   │
        │ send(conversation_ref, ...)       ▼
        │                            Ядро: ingest → tickets
        │                                   │
        └───────── ответ КМ ◄───────────────┤
                                            ▼
                                       SQLite (app.db)
                                            │
                                          API
                                            │
                                      Веб-панель (React)
```

**Интерфейс `ChannelAdapter`:**

```python
class ChannelAdapter(Protocol):
    platform: str  # "telegram" | "discord"

    def parse_inbound(self, raw: dict) -> InboundMessage | None: ...
    def send(self, conversation_ref: dict, text: str,
             attachments: list | None = None) -> OutboundResult: ...
```

**`InboundMessage` (нормализованная модель):**

```
platform            "telegram" | "discord"
external_user_id    id пользователя на платформе
external_username   @username / discord tag
display_name        отображаемое имя
conversation_ref    JSON: куда слать ответ
                    TG:      {"chat_id": ...}
                    Discord: {"channel_id": ..., "thread_id": ...}
text                текст
attachments         список вложений (см. §10, медиа — по решению)
sent_at             время отправки пользователем (UTC, ISO-8601)
```

**Реализации:**
- `TelegramAdapter` — **long polling** (`getUpdates`), приватный чат с ботом
  (`chat.type == "private"`). Переиспользует существующий `TelegramSender` для
  исходящих ответов.
- `DiscordAdapter` — **gateway** (persistent WebSocket), слушает тикет-треды,
  отвечает через REST (см. §8).

### 3.2 Процессы (на VPS)

```
telegram-poller  → getUpdates (исходящее) → ingest → tickets
discord-worker   → gateway WS (исходящее) → ingest → tickets
web (FastAPI)    → панель + API + отправка ответов (исходящее)
                        ↘ app.db (SQLite, WAL) ↙
```

- **`telegram-poller`** — ровно один процесс на токен бота (иначе апдейты
  расщепляются между потребителями). Только приём.
- **`discord-worker`** — отдельный процесс, gateway-подключение.
- **`web`** — uvicorn с **одним воркером** (single-instance), отдаёт панель + API,
  выполняет отправку ответов (это исходящий HTTPS, доступен любому процессу).
- Все три делят **один файл `app.db`** на локальном диске VPS (WAL +
  `busy_timeout`). На одной машине это штатно.

> Приём и отправка независимы: `getUpdates` держит только один поллер, а
> `sendMessage`/Discord REST может дёргать веб-процесс при ответе КМ.

### 3.3 Поток обработки

**Входящее сообщение:**
1. Адаптер нормализует → `InboundMessage`.
2. Ядро ищет открытый тикет пользователя на этой платформе.
   - Есть → добавляет сообщение (`ticket_messages`, `direction='in'`).
   - Нет → создаёт тикет (`status='open'`), логирует первое сообщение.
3. Событие уходит в панель (SSE/поллинг).

**Ответ КМ из панели:**
1. `POST /api/tickets/{id}/reply { text }`.
2. Если тикет ничей — авто-claim на текущего КМ.
3. Если это первый ответ — проставляется `first_response_at_utc` и
   `first_response_by_cm_id` (основа метрики реакции).
4. Адаптер платформы отправляет текст пользователю по `conversation_ref`.
5. Логируется out-сообщение (`ticket_messages`, `direction='out'`).

---

## 4. Модель данных (SQLite)

Особенности SQLite: JSON хранится как `TEXT`, время — ISO-8601 UTC в `TEXT`
(как уже принято в коде через `utc_now_iso()`), booleans — `INTEGER` 0/1,
внешние ключи включены (`PRAGMA foreign_keys=ON`).

### `users` — аккаунты панели
Заменяет захардкоженные пароли ролей.

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER pk | |
| username | TEXT unique | логин |
| password_hash | TEXT | bcrypt/argon2 |
| role | TEXT | `superuser` \| `cm` |
| display_name | TEXT | имя в интерфейсе |
| is_active | INTEGER | 1/0, деактивация вместо удаления |
| created_at_utc | TEXT | ISO-8601 |
| created_by | INTEGER fk users | кто создал (superuser) |

Первый superuser сидируется из env при старте (`SUPERUSER_USERNAME` /
`SUPERUSER_PASSWORD`), если таблица пуста.

### `tickets` — переработка

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER pk | |
| platform | TEXT | `telegram` \| `discord` |
| external_user_id | TEXT | id на платформе |
| external_username | TEXT | |
| display_name | TEXT | |
| conversation_ref | TEXT(JSON) | куда слать ответ |
| first_text | TEXT | первое сообщение |
| status | TEXT | `open` \| `in_progress` \| `answered` \| `closed` |
| assigned_cm_id | INTEGER fk users | null пока не взят |
| claimed_at_utc | TEXT | момент захвата |
| created_at_utc | TEXT | открытие тикета (первое сообщение) |
| first_response_at_utc | TEXT | первый ответ КМ |
| first_response_by_cm_id | INTEGER fk users | автор первого ответа |
| closed_at_utc | TEXT | |
| closed_by_cm_id | INTEGER fk users | |
| last_user_msg_at | TEXT | |
| last_activity_at | TEXT | для сортировки |

### `ticket_messages` — полный лог диалога

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER pk | |
| ticket_id | INTEGER fk tickets | |
| direction | TEXT | `in` \| `out` |
| author_type | TEXT | `user` \| `cm` \| `system` |
| author_cm_id | INTEGER fk users | для `out`/`cm` |
| text | TEXT | |
| attachments_json | TEXT(JSON) | |
| external_message_id | TEXT | id сообщения на платформе |
| created_at_utc | TEXT | |

### Удаляем из старой схемы
`discussion_thread_mappings`, preview/comment-машинерию, поля `sheets_*`,
warnings-топик, D/N-схему кодов (или упрощаем до опционального номера), **весь
Postgres-слой** (`postgres.py`, `postgres_tickets.py`, `supabase/`).

---

## 5. Аутентификация и роли

- **Хэш паролей:** `passlib[bcrypt]` (или argon2). Никаких plain-паролей в БД.
- **Сессия:** JWT-в-cookie (переиспользуем текущий механизм), внутри
  `user_id + role` вместо общего пароля роли.
- **Логин:** `username + password` → сверка с `users` (constant-time).
- **Гарды:** `require_user`, `require_cm`, `require_superuser`.
- **Создание КМ:** только superuser; self-signup нет.

---

## 6. API веб-панели

### Auth
```
POST /api/auth/login      { username, password }  → { role, display_name }
POST /api/auth/logout
GET  /api/auth/me                                 → { user_id, role, display_name }
```

### CM (`require_cm`)
```
GET  /api/tickets?scope=pool|mine&status=...      список
GET  /api/tickets/{id}                            тикет + весь тред
POST /api/tickets/{id}/claim                      взять в работу
POST /api/tickets/{id}/reply    { text }          ответ пользователю (через адаптер)
POST /api/tickets/{id}/close
GET  /api/stream                                  SSE: новые тикеты/сообщения
```
`reply`: авто-claim, если тикет ничей; выставляет `first_response_at` при первом
ответе; отправляет текст пользователю; логирует out-сообщение.

### Superuser (`require_superuser`)
```
GET  /api/tickets                                 все тикеты (read-only)
GET  /api/cms                                      список КМ + живая статистика
POST /api/cms                { username, password, display_name }
PATCH /api/cms/{id}          { is_active?, new_password? }
GET  /api/cms/{id}/tickets?date=today             закрытые тикеты КМ за день
GET  /api/cms/{id}/stats?range=day|week|month     ряд времени реакции
```

---

## 7. Аналитика и метрики

**Время реакции** = `first_response_at − created_at`, атрибутируется КМ, давшему
первый ответ (`first_response_by_cm_id`).

**Агрегации — на лету, SQL-запросами** (без предрасчёта):
- «Закрыто за день»: `count` тикетов с `closed_at` в дне и `closed_by = cm`.
- Ряд для графика: среднее (и опц. `p50`/`p90`) first-response по бакетам:
  - `day` → бакеты по часу;
  - `week` → по дню;
  - `month` → по дню.

> `ponytail:` агрегация на лету, потолок — тысячи тикетов; апгрейд — отдельная
> таблица метрик, если объём вырастет. В SQLite перцентили считаем подзапросом
> или в Python; для старта хватает `avg`.

**Ответ `GET /api/cms/{id}/stats`:**
```json
{
  "range": "week",
  "closed_count": 42,
  "avg_reaction_seconds": 315,
  "series": [
    { "bucket": "2026-07-14", "avg_reaction_seconds": 280, "count": 6 },
    { "bucket": "2026-07-15", "avg_reaction_seconds": 350, "count": 8 }
  ]
}
```

---

## 8. Discord-адаптер

Модель «канал на сервере» реализуем как **тред-на-тикет** (стандартный паттерн
support-ботов):

1. В целевом канале висит сообщение с кнопкой **«Создать тикет»**.
2. Клик (interaction) → бот открывает приватный **тред** для пользователя.
3. Сообщения в треде = сообщения тикета.
4. Ответы из панели бот постит в этот тред.

**Технические требования:**
- **Message Content Intent** (привилегированный) — иначе бот не читает текст
  сообщений в треде.
- **Gateway-соединение** (persistent WebSocket, **исходящее**) — входящий трафик
  не требуется.
- На VPS запускается **отдельным процессом** (`discord-worker`), разделяющим
  файл `app.db` с web-процессом (общая файловая система VPS — это штатно).
- Библиотека: `discord.py`.

---

## 9. Фронтенд

Стек оставляем: **Vite + React + TS + Tailwind**. Добавляем **Recharts**
(графики) и, вероятно, **React Query** (живые списки, кэш, поллинг/инвалидация).

### CM
- **Дашборд** (современный, не шаблонный): KPI-плитки (открытые, мои в работе,
  закрыто сегодня, среднее время реакции сегодня), лента активности, мини-график.
- **Тикеты**: пул + мои, фильтры/статусы.
- **Карточка тикета**: диалог (in/out) + композер ответа + claim/close.

### Superuser
- **Обзор**: глобальные KPI, все тикеты (read-only), ростер КМ с живым статусом.
- **Управление аккаунтами**: форма создания КМ, список, деактивация/сброс пароля.
- **Детальная страница КМ**: закрытые тикеты за день + графики времени реакции
  с переключателем день/неделя/месяц.

### Общее
- Ролевой роутинг и layout.
- Дизайн-система (цвета, типографика, состояния загрузки/пустоты/ошибок).
- Для графиков — навык `dataviz` (единый визуальный язык, доступность,
  светлая/тёмная темы).

---

## 10. Медиа и вложения

MVP-решение (на подтверждение, §1): **text-first**. Картинки/файлы —
следующим этапом. Схема (`attachments_json`) закладывается сразу, чтобы не
переделывать модель.

---

## 11. План реализации по фазам

Каждая фаза оставляет рабочий чек / тесты (принцип «lazy, но проверяемо»).

**Статус:** Фазы 0–4 выполнены (49 тестов зелёные, фронтенд собирается). Осталась
Фаза 5 (полировка).

### Фаза 0 — Фундамент ✅
- Абстракция `ChannelAdapter` + `InboundMessage`.
- **Telegram → long polling** (`getUpdates`); удаление webhook-роутов и
  установки webhook. Приём — модель «личка боту» (`chat.type == "private"`).
- Вырезание: support-группа, comment/preview-логика, **весь Postgres-слой**
  (переход на SQLite-only).
- Новая схема `tickets` + `ticket_messages`, миграции.
- **Чек:** тест нормализации Telegram-payload → `InboundMessage`; создание тикета
  из лички; поллер получает апдейт и пишет тикет.

### Фаза 1 — Аккаунты и auth ✅
- Таблица `users`, хэш паролей (scrypt, stdlib), сид superuser из env.
- Вход по пользователю, гарды ролей, CRUD КМ (только superuser).
- **Чек:** тесты — вход, ролевые гарды, создание КМ только superuser.

### Фаза 2 — Рабочее место КМ ✅
- Пул/claim/reply/close из панели, вид диалога, реалтайм (polling 8с).
- Фронтенд на **shadcn/ui** (тёмная+светлая тема, React Query).
- Telegram end-to-end: пользователь пишет боту → тикет в панели → КМ отвечает →
  пользователь получает ответ.
- **Чек:** тест жизненного цикла (create → claim → reply выставляет
  `first_response` → close).

### Фаза 3 — Superuser + аналитика ✅
- Все тикеты read-only, ростер КМ, детальная страница КМ.
- Метрика first-response, графики день/неделя/месяц, «закрыто сегодня».
- **Чек:** тест корректности SQL-агрегации на фикстурах по времени.

### Фаза 4 — Discord ✅
- Gateway-воркер (`app.workers.discord_gateway`), тред-на-тикет, приём сообщений.
- Отправка ответов — REST (`DiscordClient`) из web-процесса; discord.py нужен
  только воркеру (ленивый импорт).
- **Чек:** тесты нормализации Discord-payload → `InboundMessage`, отправки через
  адаптер и жизненного цикла discord-тикета (create → reply → answered).

### Фаза 5 — Полировка дашбордов
- Современный CM-дашборд, обзор superuser, дизайн-система, состояния загрузки/
  пустоты, адаптив.

---

## 12. Стратегия тестирования

- Нормализация payload'ов (Telegram + Discord → `InboundMessage`).
- Жизненный цикл тикета: create → claim → reply (выставляет `first_response`) →
  close.
- Корректность SQL-метрики на фикстурах по времени (разные бакеты).
- Auth: ролевые гарды, хэш паролей, создание КМ только superuser.
- Интеграционные — через FastAPI `TestClient`.

---

## 13. Инфраструктура (VPS)

### Процессы
- **`web`** — uvicorn + FastAPI (панель + API + отправка ответов), один воркер.
- **`telegram-poller`** — long polling, один процесс на токен.
- **`discord-worker`** — gateway (Фаза 4).
- Оркестрация — `docker-compose` (в репо уже есть) с общим volume под `app.db`,
  либо `systemd`-юниты. `render.yaml` больше не нужен.

### Хранилище
- **SQLite** (`app.db`) на локальном диске VPS, WAL + `busy_timeout`.
- **Бэкапы обязательны** (файл = вся база):
  - **Litestream** — непрерывная репликация в S3/R2 (рекомендуется), либо
  - `cron` + `VACUUM INTO` дамп → выгрузка offsite, плюс снапшоты VPS.

### Сеть
- Боту входящий трафик **не нужен** (обе платформы — исходящие подключения).
- Публичный вход нужен **только для панели**. Варианты (открытое решение §1.1):
  - **(A)** публичный домен + **Caddy** (авто-HTTPS через Let's Encrypt);
  - **(B)** без открытых портов — **Tailscale/WireGuard** (VPN для КМ) или
    **Cloudflare Tunnel** (исходящее подключение, ноль открытых портов).

### Env-переменные
Новые: `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_TICKET_CHANNEL_ID`,
`SUPERUSER_USERNAME`, `SUPERUSER_PASSWORD`.
Убираются: `SUPABASE_DATABASE_URL`, `STORAGE_BACKEND`, webhook-секрет для приёма
(если polling), всё, что связано с broadcast и support-группой.
