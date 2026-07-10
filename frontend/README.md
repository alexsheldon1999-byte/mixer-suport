# MIXERCUP Admin — React frontend

Новая админка на Vite + React + TypeScript + Tailwind. Бэкенд (FastAPI)
не меняется — фронт ходит в существующие эндпоинты `/admin/token` и
`/admin/api/*`.

## Запуск локально

```bash
# 1. Поднять бэкенд (FastAPI) на :8000
cd ..
uvicorn app.main:app --reload            # или как обычно запускаете

# 2. В другом терминале — фронт
cd frontend
npm install        # первый раз
npm run dev        # http://localhost:5173
```

Vite проксирует `/admin/token` и `/admin/api/*` на `http://127.0.0.1:8000`.
Если бэкенд на другом адресе:

```bash
API_TARGET=http://127.0.0.1:9000 npm run dev
```

## Логины (как в текущей панели)

- `support` — страница тикетов
- `broadcast` — страница рассылки

## Структура

```
src/
  lib/        auth (HttpOnly cookie session), api-клиент, форматтеры
  components/  Layout, Badges, TicketModal, Logo, RequireRole
  pages/       Login, Tickets, Broadcast
```

## Прод

`npm run build` → статика в `dist/`. Dockerfile собирает этот frontend
отдельным Node stage и копирует `dist/` в backend image. В production FastAPI
отдает SPA на `/login`, `/tickets`, `/broadcast`; `/admin/*` остается для auth/API.
```
