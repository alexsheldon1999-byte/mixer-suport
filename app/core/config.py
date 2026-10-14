from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.services.tournaments import DEFAULT_TOURNAMENT, is_valid_tournament


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "community-support"
    environment: str = "local"
    log_level: str = "INFO"

    sqlite_path: Path = Path("data/app.db")
    media_dir: Path = Path("data/media")

    # Super Mixer bot (the default/primary tournament).
    telegram_bot_token: str = Field(..., min_length=10)
    # Mixer Cup bot (optional second tournament). Each tournament has its own bot.
    mixer_cup_telegram_bot_token: str | None = None
    # Pari Super Mixer bot. Канал пока не заведён — без токена контур просто не
    # опрашивается, а панель его показывает: боевой и тестовый запуск разнесены.
    pari_super_mixer_telegram_bot_token: str | None = None
    telegram_poll_timeout_seconds: int = 50
    # Optional app-level egress proxy for Telegram Bot API. Unlike OS routes,
    # this affects only this service's Telegram client.
    telegram_socks_proxy: str = ""
    # Выключается на второй копии приложения: опрос Telegram эксклюзивен, и две
    # копии на одном токене поделят сообщения между собой случайным образом.
    telegram_polling_enabled: bool = True

    def telegram_tokens(self) -> dict[str, str]:
        """tournament id → bot token, for the configured tournaments."""
        tokens = {"super_mixer": self.telegram_bot_token}
        if self.mixer_cup_telegram_bot_token:
            tokens["mixer_cup"] = self.mixer_cup_telegram_bot_token
        if self.pari_super_mixer_telegram_bot_token:
            tokens["pari_super_mixer"] = self.pari_super_mixer_telegram_bot_token
        return tokens

    # Access gate: users must send this code word once before they can open tickets.
    bot_access_code: str = "биба"

    # Local timezone for day/week/month reporting boundaries (UTC+3 = Moscow).
    report_timezone_offset_hours: int = 3

    # Retention windows (see docs/ARCHITECTURE.md §6):
    #  - media files are the disk hog, so they live only media_retention_days, then
    #    the attachment is replaced by a lightweight text placeholder in-place;
    #  - the (now text-only) tickets/messages live ticket_retention_days;
    #  - the daily reaction aggregate (for week/month charts) lives stats_retention_days.
    media_retention_days: int = 2
    ticket_retention_days: int = 180  # half a year of searchable closed-ticket history
    stats_retention_days: int = 30
    retention_interval_seconds: int = 3600

    # Ticket code shift boundaries (local hours): [day_start, night_start) → "D", else "N".
    ticket_day_start_hour: int = 8
    ticket_night_start_hour: int = 20

    # Временная заглушка для директа сообщества: перечисленные здесь контуры
    # не заводят тикет по таким сообщениям, а получают автоответ. Пусто —
    # обычное поведение. Снимается удалением строки из .env и перезапуском.
    direct_autoreply_tournaments: str = ""
    direct_autoreply_text: str = ""

    def direct_autoreply_for(self, tournament: str) -> str | None:
        """Текст автоответа для контура или None, если заглушка не включена."""
        contours = {t.strip() for t in self.direct_autoreply_tournaments.split(",") if t.strip()}
        return self.direct_autoreply_text if tournament in contours and self.direct_autoreply_text else None

    # Закрытая личка бота: перечисленные контуры не заводят тикет по личным
    # сообщениям и не регистрируют по ним. Регистрация и поддержка живут в
    # сообщениях сообщества. Текст пустой — бот просто молчит.
    closed_dm_tournaments: str = ""
    closed_dm_text: str = ""

    def closed_dm_for(self, tournament: str) -> str | None:
        """Ответ для закрытой лички: None — личка работает как обычно.

        Пустая строка — это НЕ «личка работает»: контур закрыт, но отвечать
        нечем. Поэтому вызывающий обязан сравнивать с None, а не по истинности.
        """
        contours = {t.strip() for t in self.closed_dm_tournaments.split(",") if t.strip()}
        return self.closed_dm_text if tournament in contours else None

    # Сроки напоминаний. Вынесены в настройки, чтобы на демонстрации их можно
    # было сжать до минут, не трогая код и не увозя демо-значения на прод.
    waiting_cm_minutes: int = 15          # игрок ждёт ответа менеджера
    waiting_user_minutes: int = 60        # менеджер ждёт ответа игрока
    engagement_min_minutes: int = 60      # проверка вовлечённости: не чаще
    engagement_max_minutes: int = 180     # и не реже

    # Google Sheets ticket log (permanent archive; tickets themselves are purged).
    google_sheets_enabled: bool = False
    google_spreadsheet_id: str | None = None
    google_sheet_name: str = "Tickets"
    google_credentials_json: str | None = None   # service account JSON (inline)
    google_credentials_path: Path | None = None  # or path to the JSON file

    # Discord (optional second channel; gateway worker runs as a separate process).
    discord_bot_token: str | None = None
    discord_ticket_channel_id: int | None = None
    # К какому турниру относить обращения из Discord. Бот один, а серверов у
    # турниров два — без этого всё падало бы в контур по умолчанию.
    discord_tournament: str = DEFAULT_TOURNAMENT
    # Второй контур Discord: свой сервер — свой бот, как и у Telegram. Шлюз для
    # него — отдельный процесс, который перекрывает тройку выше своими
    # значениями (см. docs/DISCORD.md). А вот веб-процессу нужны токены обоих
    # сразу: ответы менеджеров уходят из него, и каждый должен уйти тем ботом,
    # который состоит в нужном сервере.
    super_mixer_discord_bot_token: str | None = None
    super_mixer_discord_ticket_channel_id: int | None = None
    # Третий контур — Pari Super Mixer. Сервер ещё не заведён; без токена шлюз
    # для него просто не поднимается, а панель контур уже показывает.
    pari_super_mixer_discord_bot_token: str | None = None
    pari_super_mixer_discord_ticket_channel_id: int | None = None
    # Обход блокировки Discord у провайдера: локальный SOCKS5, через который
    # ходят и шлюз, и ответы менеджеров, и загрузка вложений. Пусто — напрямую.
    discord_socks_proxy: str = ""

    def discord_tokens(self) -> dict[str, str]:
        """контур → токен бота Discord, для ответов из панели."""
        tokens: dict[str, str] = {}
        if self.discord_bot_token:
            tokens[self.discord_tournament] = self.discord_bot_token
        if self.super_mixer_discord_bot_token:
            # Явная настройка сильнее общей: если DISCORD_TOURNAMENT тоже
            # указывает на super_mixer, побеждает названный по имени контур.
            tokens["super_mixer"] = self.super_mixer_discord_bot_token
        if self.pari_super_mixer_discord_bot_token:
            tokens["pari_super_mixer"] = self.pari_super_mixer_discord_bot_token
        return tokens

    # Публикация судейских вопросов в служебную Telegram-группу.
    #   off  — ничего не отправляется (по умолчанию; задания копятся в очереди);
    #   mock — «отправка» в память процесса, для локальной проверки без сети;
    #   live — настоящий бот турнира. Включается только явно, на сервере.
    # Это отдельный от флага в панели предохранитель: без live в окружении ни
    # одно служебное сообщение не уйдёт в Telegram, что бы ни включили в панели.
    judge_telegram_mode: str = "off"
    # Адрес панели для ссылки «открыть вопрос» в служебной группе. Пусто —
    # ссылки нет (локально не подставляем выдуманный боевой домен).
    panel_public_url: str = ""

    # Каналы поддержки игроков: live — настоящие боты; mock — локальный
    # демо-режим без сети (app/channels/mock.py). mock стартует только в
    # заведомо безопасном окружении (app/core/demo.py), иначе приложение
    # не поднимется.
    support_channel_mode: str = "live"

    @field_validator("support_channel_mode")
    @classmethod
    def check_support_mode(cls, value: str) -> str:
        if value not in ("live", "mock"):
            raise ValueError("support_channel_mode must be live or mock")
        return value

    @field_validator("judge_telegram_mode")
    @classmethod
    def check_judge_mode(cls, value: str) -> str:
        if value not in ("off", "mock", "live"):
            raise ValueError("judge_telegram_mode must be off, mock or live")
        return value

    # Web Push: уведомления на заблокированный экран телефона. Без ключей
    # отправка просто не включается — остальная система работает как прежде.
    vapid_public_key: str | None = None
    vapid_private_key: str | None = None
    vapid_subject: str = "mailto:support@mixer-cup.gg"

    def push_ready(self) -> bool:
        return bool(self.vapid_public_key and self.vapid_private_key)

    # AI (see docs/AI.md). Disabled by default: with ai_enabled=false the system
    # behaves exactly as before and never calls a model.
    ai_enabled: bool = False
    ai_base_url: str = "https://api.openai.com/v1"  # any OpenAI-compatible endpoint
    ai_api_key: str | None = None
    ai_model: str = "gpt-5-mini"
    ai_timeout_seconds: float = 15.0
    # Optional app-level egress proxy for AI providers. Useful when the provider
    # is reachable only through the overseas SOCKS tunnel.
    ai_socks_proxy: str = ""
    ai_min_confidence: float = 0.7  # ниже — передаём человеку
    # Рассуждающие модели (deepseek-v4-flash, o-серия) тратят сотни токенов на
    # размышление перед ответом — это прямые секунды ожидания черновика. Наша
    # задача рассуждения не требует: нужный фрагмент уже найден поиском.
    # false — просить провайдера не рассуждать (OpenRouter: reasoning.enabled).
    ai_reasoning_enabled: bool = True
    # Разброс ответа. Ноль — детерминированно: на один промпт один ответ.
    # Задача «выбери подходящий фрагмент и оформи JSON» творчества не требует,
    # а разброс проявлялся как «через раз сдаётся вместо ответа».
    ai_temperature: float = 0.0
    ai_embeddings_enabled: bool = False
    ai_embedding_base_url: str = ""
    ai_embedding_api_key: str | None = None
    ai_embedding_model: str = "text-embedding-3-small"
    # Мультиязычные модели (E5, BGE) обучены асимметрично и требуют пометить,
    # где вопрос, а где документ. У OpenAI префиксов нет — оставить пустыми.
    ai_embedding_query_prefix: str = ""
    ai_embedding_passage_prefix: str = ""
    # Обрезать вектор до N измерений (Matryoshka). 0 — как отдаёт модель.
    # Косинус считается перебором на Python, поэтому размерность — это прямые
    # миллисекунды на каждом поиске и мегабайты в SQLite.
    ai_embedding_dimensions: int = 0
    # Порог косинуса, ниже которого фрагмент считается ненайденным. Зависит
    # от модели — при смене перекалибровать прогоном eval с негативными кейсами.
    ai_embedding_min_similarity: float = 0.5
    # Prices of the chosen model, $ per 1M tokens — used to log what each call cost.
    ai_price_input_per_mtok: float = 0.25
    ai_price_output_per_mtok: float = 2.00

    def ai_ready(self) -> bool:
        return bool(self.ai_enabled and self.ai_api_key)

    def ai_embeddings_ready(self) -> bool:
        return bool(self.ai_embeddings_enabled and (self.ai_embedding_api_key or self.ai_api_key))

    # Сверка игрока с его верификацией (роль аналитика, см. docs/KYC.md).
    # Без ключей раздел просто не включается — как и ИИ, это отключаемый слой.
    sumsub_base_url: str = "https://api.sumsub.com"
    sumsub_app_token: str | None = None
    sumsub_secret_key: str | None = None
    # Секрет вебхука Sumsub: им подписаны уведомления об изменении статуса
    # проверки, из которых наполняется индекс связок.
    sumsub_webhook_secret: str | None = None

    # Didit — платформа на замену Sumsub (docs/KYC.md §8). Живут параллельно,
    # пока через новую не пройдёт первый живой человек.
    #
    # Ключевое отличие: свой идентификатор игрока уходит в `vendor_data` при
    # создании сессии, и по нему же работает поиск. Значит SteamID64 больше не
    # надо выуживать из анкеты, а локальный индекс связок перестаёт быть
    # единственным способом что-то найти.
    didit_base_url: str = "https://verification.didit.me"
    didit_api_key: str | None = None
    # Состав проверки (документ, живость, сравнение лиц) задаётся потоком в
    # консоли, а не кодом. Здесь только его идентификатор.
    didit_workflow_id: str | None = None
    didit_webhook_secret: str | None = None
    # Выход к Didit через зарубежный туннель — тот же, что у Telegram и ИИ.
    # Напрямую провайдер замораживает соединение после ~16 КБ: короткие ответы
    # проходят, а решение по проверке (до 30 КБ) обрывается на середине и
    # висит до таймаута. Карточка показывала «Заявка не найдена», выгрузка
    # теряла людей. tpws тут не помогает — он прячет имя сайта, а режут объём.
    didit_socks_proxy: str = ""

    # Архив прежней платформы: выгрузка Sumsub на дату переезда. Временная
    # опора — перенести проверки в Didit нельзя, а показывать 399 проверенных
    # человек непроверенными неправильно. Лежит вне каталога приложения: там
    # паспортные данные и сканы, в обычные бэкапы панели им не место.
    sumsub_archive_path: Path | None = None

    # Игровая платформа: ник → SteamID64. Свой адрес на контур — у каждого
    # контура отдельный хост, и это единственный надёжный признак
    # принадлежности: WINLINE Super Mixer живёт на хосте со словом «mixer-cup»
    # ровно как и Pari Mixer, по имени их не различить.
    mixer_api_base_url: str = "https://api.mixer-cup.gg"          # контур mixer_cup
    mixer_api_key: str | None = None
    # Winline Super Mixer. Ключ общий с mixer_cup, если не задан свой: у боевых
    # сред платформы ключ один на обе.
    super_mixer_api_base_url: str = ""
    super_mixer_api_key: str | None = None
    # Pari Super Mixer. Боевого хоста ещё нет — адрес задаётся окружением,
    # чтобы контур можно было поднять на тестовом и переключить одной строкой.
    pari_super_mixer_api_base_url: str = ""
    pari_super_mixer_api_key: str | None = None

    def mixer_endpoints(self) -> dict[str, tuple[str, str]]:
        """контур → (базовый адрес, ключ). Контур без адреса просто выключен."""
        endpoints: dict[str, tuple[str, str]] = {}
        if self.mixer_api_base_url and self.mixer_api_key:
            endpoints["mixer_cup"] = (self.mixer_api_base_url, self.mixer_api_key)
        super_key = self.super_mixer_api_key or self.mixer_api_key
        if self.super_mixer_api_base_url and super_key:
            endpoints["super_mixer"] = (self.super_mixer_api_base_url, super_key)
        pari_key = self.pari_super_mixer_api_key or self.mixer_api_key
        if self.pari_super_mixer_api_base_url and pari_key:
            endpoints["pari_super_mixer"] = (self.pari_super_mixer_api_base_url, pari_key)
        return endpoints
    # Составы турниров держатся в памяти процесса: у API есть лимит запросов,
    # а аналитик ищет часто.
    mixer_roster_ttl_seconds: int = 300
    def kyc_ready(self) -> bool:
        """Обе половины моста настроены. Без любой из них искать нечем.

        Половины теперь такие: Didit (кто проверен) и MIXER (кто есть в
        турнире). Ключи Sumsub больше ни на что не влияют — платформа
        отключена, а её выгрузка живёт отдельным архивом.
        """
        return bool(self.didit_ready and self.mixer_endpoints())

    @property
    def didit_ready(self) -> bool:
        """Можно создавать сессии. Секрет вебхука сюда не входит: приём
        уведомлений — отдельная способность, и без публичного адреса его
        может не быть, а сверка списком работает и без него."""
        return bool(self.didit_api_key and self.didit_workflow_id)

    # Panel auth
    admin_jwt_secret: str = "change-me-in-production"
    admin_cookie_secure: bool = False
    session_ttl_hours: int = 8

    # Seeded on first boot if no superuser exists yet.
    superuser_username: str = "admin"
    superuser_password: str | None = None

    @field_validator("discord_ticket_channel_id", "google_spreadsheet_id",
                     "google_credentials_json", "google_credentials_path",
                     "ai_api_key", "superuser_password", "mixer_cup_telegram_bot_token",
                     "pari_super_mixer_telegram_bot_token", "pari_super_mixer_api_key",
                     "pari_super_mixer_discord_bot_token",
                     "vapid_public_key", "vapid_private_key",
                     "sumsub_app_token", "sumsub_secret_key", "sumsub_webhook_secret",
                     "didit_api_key", "didit_workflow_id", "didit_webhook_secret",
                     "mixer_api_key", "super_mixer_api_key",
                     "discord_bot_token", "super_mixer_discord_bot_token",
                     "super_mixer_discord_ticket_channel_id",
                     "pari_super_mixer_discord_ticket_channel_id", mode="before")
    @classmethod
    def empty_means_unset(cls, value):
        """Пустая строка в .env — это «не задано», а не значение.

        Иначе закомментировать настройку можно, а оставить пустой — уже нет:
        приложение падает при старте на разборе числа из "". Для файла, который
        правят руками, это слишком острый угол.
        """
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def check_discord_tournament(self) -> "Settings":
        # Опечатка здесь тихо увела бы весь Discord в несуществующий контур.
        if not is_valid_tournament(self.discord_tournament):
            raise ValueError(f"discord_tournament must be a known tournament, got {self.discord_tournament!r}")
        return self

    @model_validator(mode="after")
    def require_strong_secrets_in_production(self) -> "Settings":
        if self.environment.lower() in {"local", "test"}:
            return self
        weak = []
        if self.admin_jwt_secret == "change-me-in-production" or len(self.admin_jwt_secret) < 32:
            weak.append("ADMIN_JWT_SECRET")
        if not self.superuser_password or len(self.superuser_password) < 12:
            weak.append("SUPERUSER_PASSWORD")
        if weak:
            raise ValueError(f"production requires strong secrets: {', '.join(weak)}")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
