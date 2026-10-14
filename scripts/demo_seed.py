"""Демо-данные для локального стенда судейских вопросов.

    python scripts/demo_seed.py               # пользователи, настройки, один тикет
    python scripts/demo_seed.py --new-ticket  # ещё один тикет от нового игрока

Работает только в демо-режиме (SUPPORT_CHANNEL_MODE=mock) и только в
безопасном окружении — те же проверки, что и при старте приложения
(app/core/demo.py). На боевой базе не запустится. Повторный запуск ничего
не дублирует: существующих пользователей и открытый тикет не трогает.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.channels.mock import MockChannelLog, build_mock_adapters  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.core.demo import assert_demo_safe  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import InboundMessage  # noqa: E402
from app.services.tickets import TicketService  # noqa: E402
from app.services.tournaments import TOURNAMENTS  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.registrations import RegistrationRepository  # noqa: E402
from app.storage.settings import SettingsRepository  # noqa: E402
from app.storage.tickets import TicketRepository  # noqa: E402
from app.storage.users import UserRepository  # noqa: E402

DEMO_PASSWORD = "demo-password-1"
DEMO_USERS = (
    ("demo_cm", "cm", "Артём (демо КМ)"),
    ("demo_cm2", "cm", "Ольга (демо КМ, следующая смена)"),
    ("demo_judge", "judge", "Михаил (демо судья)"),
    ("demo_judge2", "judge", "Ирина (демо судья)"),
)
# Фиктивные служебные группы: в демо они нигде не существуют, «отправка»
# идёт в память процесса (JUDGE_TELEGRAM_MODE=mock).
DEMO_CHATS = {t: {"chat_id": f"-100900000000{i}", "thread_id": None} for i, t in enumerate(TOURNAMENTS, 1)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--new-ticket", action="store_true", help="создать ещё один тикет от нового игрока")
    args = parser.parse_args(argv)

    settings = Settings()
    if settings.support_channel_mode != "mock":
        print("Отказ: демо-данные создаются только при SUPPORT_CHANNEL_MODE=mock.", file=sys.stderr)
        return 2
    try:
        assert_demo_safe(settings)
    except RuntimeError as exc:
        print(f"Отказ: {exc}", file=sys.stderr)
        return 2

    db = Database(settings.sqlite_path)
    db.initialize()
    users = UserRepository(db)

    superuser = users.get_by_username(settings.superuser_username)
    if superuser is None:
        if not settings.superuser_password:
            print("Задайте SUPERUSER_PASSWORD — супервайзер создаётся из него.", file=sys.stderr)
            return 2
        superuser = users.create(username=settings.superuser_username,
                                 password_hash=hash_password(settings.superuser_password),
                                 role="superuser", display_name="Супервайзер (демо)", max_sessions=0)
    for username, role, name in DEMO_USERS:
        if users.get_by_username(username) is None:
            users.create(username=username, password_hash=hash_password(DEMO_PASSWORD), role=role,
                         display_name=name, max_sessions=0)

    repo = SettingsRepository(db)
    repo.set("judge_requests_enabled", True, superuser.id)
    repo.set("judge_telegram_enabled", True, superuser.id)
    repo.set("judge_telegram_chats", DEMO_CHATS, superuser.id)

    tickets = TicketRepository(db)
    registrations = RegistrationRepository(db)
    service = TicketService(tickets, build_mock_adapters(TOURNAMENTS, MockChannelLog()),
                            registrations=registrations)
    with db.connect() as conn:
        players = conn.execute(
            "SELECT COUNT(DISTINCT external_user_id) FROM tickets WHERE external_user_id LIKE 'demo-player-%'"
        ).fetchone()[0]
    number = players + 1 if args.new_ticket or players == 0 else players
    player = f"demo-player-{number}"
    existing = tickets.get_open_for_user("telegram", player, "super_mixer")
    if existing is None:
        registrations.create_request("telegram", player, f"demo_player_{number}", f"Игрок {number}",
                                     tournament="super_mixer")
        record = registrations.get("telegram", player)
        if record and record["status"] != "approved":
            registrations.set_status(record["id"], "approved", superuser.id)
        existing = service.ingest_inbound(InboundMessage(
            platform="telegram", external_user_id=player, external_username=f"demo_player_{number}",
            display_name=f"Игрок {number}", conversation_ref={"chat_id": 700000 + number},
            text="Нам засчитали техническое поражение, хотя мы были на сервере. Почему?",
            external_message_id=f"demo-{number}-{int(datetime.now(timezone.utc).timestamp())}",
            tournament="super_mixer", source="bot_dm", sent_at=datetime.now(timezone.utc),
        ))
        print(f"Создан тикет {existing.ticket_code} (игрок {player}).")
    else:
        print(f"Открытый тикет уже есть: {existing.ticket_code} (игрок {player}).")

    print(
        "\nДемо готово. База: {db}\n"
        "  супервайзер: {su} / пароль из SUPERUSER_PASSWORD\n"
        "  КМ:          demo_cm, demo_cm2 / {pw}\n"
        "  судьи:       demo_judge, demo_judge2 / {pw}\n"
        "Вопросы судьям и журнал в (mock) Telegram-группе включены.".format(
            db=settings.sqlite_path, su=settings.superuser_username, pw=DEMO_PASSWORD)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
