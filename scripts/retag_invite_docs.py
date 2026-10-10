"""Развести инвайт-механику по контурам и починить в ней ссылку на канал.

Зачем. В платформе два контура с разными способами попасть на турнир:

    Mixer Cup   — открытый, участие через редукцион (взнос за слот);
    Super Mixer — по приглашению, через купон с промокодом в директ сообщества.

Все четыре документа про инвайт были помечены `mixer_cup`, и это било в обе
стороны. Замер до правки (гибридный поиск, канал channel_direct):

    [mixer_cup]   «как принять участие»    → «Инвайт в публичных сообщениях» 0.597,
                                              «Редукцион» лишь третьим 0.514
    [super_mixer] «как получить приглашение» → ни одного инвайт-документа:
                                              они заперты в чужом контуре

Второе опаснее: именно в этих документах лежит правило «инвайт-код существует
только в личной переписке, в публичном канале про него не пиши вообще». В
контуре, который на инвайтах и работает, бот его не видел.

Что делает скрипт:

  1. Три документа «Инвайт в <канал>» → вид `policy` (раздел «Инструкции ИИ»).
     Это не факты, а указания боту: «не публикуй инвайт-код», «ответь так-то».
     Как инструкции они попадают в системный промпт на каждый вызов в любом
     контуре — запрет действует везде, — но не участвуют в поиске и потому не
     перехватывают чужие вопросы.

     Пометить их просто `all` (первое, что напрашивается) — хуже, и это видно
     на замере: внутри лежит не только универсальный запрет, но и предписанный
     ответ «участие в турнире возможно по приглашению», а для Mixer Cup он
     неверен. Оставаясь в поиске, документ выходил первым на «как принять
     участие» и оттеснял «Редукцион»:

         all     → mixer_cup «как принять участие»: [Инвайт…, Замены…, Редукцион]
         policy  → mixer_cup «как принять участие»: [Замены…, Редукцион, …]

     Вернуть прежнее поведение: --rules-as all
  2. «Бесплатный вход по инвайт-коду» → `super_mixer` — сама механика.
  3. Меняет @mixercup на @supermixercup в текстах про инвайт. Канал взят не с
     потолка: QR-код купона-приглашения ведёт на t.me/supermixercup
     (`app/services/coupon.py`, COMMUNITY_URL).

По умолчанию только показывает, что изменится. Правка — с `--apply`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository

CHANNEL_RULES = (
    "Инвайт в Discord",
    "Инвайт в комментариях канала",
    "Инвайт в публичных сообщениях канала",
)
MECHANIC = "Бесплатный вход по инвайт-коду"

OLD_CHANNEL, NEW_CHANNEL = "@mixercup", "@supermixercup"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Выполнить правку (без флага — только показать).")
    parser.add_argument("--keep-channel", action="store_true",
                        help="Не трогать @mixercup в текстах, поменять только разметку.")
    parser.add_argument("--rules-as", choices=("policy", "all"), default="policy",
                        help="Чем сделать три правила канала: инструкцией ИИ (по умолчанию) или общим документом.")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()

    # (заголовок, новый вид, новый контур)
    targets = [(title, "policy" if args.rules_as == "policy" else "regulation",
                "all" if args.rules_as == "all" else None) for title in CHANNEL_RULES]
    targets.append((MECHANIC, "regulation", "super_mixer"))

    plan = []  # id, title, было(kind, tournament), стало(kind, tournament), менять ли канал
    with db.connect() as conn:
        for title, kind, tournament in targets:
            row = conn.execute(
                "SELECT id, title, kind, tournament, content FROM scripts WHERE title = ?", (title,)
            ).fetchone()
            if row is None:
                print(f"  — нет в базе: {title}")
                continue
            touch_channel = not args.keep_channel and OLD_CHANNEL in (row["content"] or "")
            # tournament=None означает «не трогать»: у инструкции контур не важен,
            # она и так уходит в промпт целиком.
            target_tournament = tournament or row["tournament"]
            plan.append((row["id"], row["title"], (row["kind"], row["tournament"]),
                         (kind, target_tournament), touch_channel))

    for _id, title, was, target, touch_channel in plan:
        mark = "=" if was == target else "→"
        channel = f"  + {OLD_CHANNEL} → {NEW_CHANNEL}" if touch_channel else ""
        print(f"  {mark} {was[0]}/{was[1]} -> {target[0]}/{target[1]}: {title}{channel}")

    changes = [row for row in plan if row[2] != row[3] or row[4]]
    if not changes:
        print("\nМенять нечего.")
        return
    if not args.apply:
        print(f"\nЭто показ. Применить к {len(changes)} документ(ам): --apply")
        return

    with db.connect() as conn:
        for _id, _title, _was, (kind, tournament), touch_channel in changes:
            conn.execute("UPDATE scripts SET kind = ?, tournament = ? WHERE id = ?", (kind, tournament, _id))
            if touch_channel:
                conn.execute(
                    "UPDATE scripts SET content = REPLACE(content, ?, ?) WHERE id = ?",
                    (OLD_CHANNEL, NEW_CHANNEL, _id),
                )
    chunks = KnowledgeRepository(db).rebuild_from_scripts(
        ScriptRepository(db), build_embedding_provider(settings)
    )
    print(f"\nИзменено: {len(changes)}. Индекс пересобран: {chunks} чанков.")
    print("Дальше: python scripts/seed_rag_eval_cases.py --run")


if __name__ == "__main__":
    main()
