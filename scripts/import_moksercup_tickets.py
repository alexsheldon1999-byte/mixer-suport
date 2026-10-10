from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SOURCE = "moksercup-bot"
IN_TYPES = {"support", "continuation", "user", "user_reply", "incoming", "message"}
OUT_TYPES = {"answer_delivered", "answer", "out", "cm_reply", "reply"}


def connect(path: str, *, readonly: bool = False) -> sqlite3.Connection:
    uri = f"file:{path}?mode=ro" if readonly else path
    con = sqlite3.connect(uri, uri=readonly, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def backup_db(src: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30) as source:
        with sqlite3.connect(dst) as target:
            source.backup(target)


def table_counts(con: sqlite3.Connection, table: str, field: str | None = None) -> list[tuple[Any, ...]]:
    if field:
        return [tuple(r) for r in con.execute(f"SELECT {field}, COUNT(1) FROM {table} GROUP BY {field} ORDER BY {field}")]
    return [tuple(con.execute(f"SELECT COUNT(1) FROM {table}").fetchone())]


def candidate_tickets(old: sqlite3.Connection, *, include_preview: bool) -> list[sqlite3.Row]:
    where = "" if include_preview else "WHERE status <> 'preview'"
    return old.execute(
        f"""
        SELECT id, ticket_code, status, source_type, user_id, username, first_name,
               user_chat_id, user_message_id, user_message_thread_id,
               user_message_date_utc, user_message_text, created_at_utc,
               answered_at_utc, closed_at_utc
        FROM tickets
        {where}
        ORDER BY id
        """
    ).fetchall()


def new_status(old_status: str) -> str:
    if old_status in {"answered", "reacted"}:
        return "in_progress"
    if old_status == "closed":
        return "closed"
    return "open"


def new_source(row: sqlite3.Row) -> str:
    return "channel_comment" if row["source_type"] == "comment" else "channel_direct"


def conversation_ref(row: sqlite3.Row) -> dict[str, Any]:
    ref: dict[str, Any] = {"legacy_source": SOURCE, "old_ticket_id": row["id"]}
    if row["user_chat_id"] is not None:
        ref["chat_id"] = int(row["user_chat_id"])
    if new_source(row) == "channel_comment":
        if row["user_message_id"] is not None:
            ref["reply_to_message_id"] = int(row["user_message_id"])
        if row["user_message_thread_id"] is not None:
            ref["message_thread_id"] = int(row["user_message_thread_id"])
    else:
        topic_id = row["user_message_thread_id"] or row["user_id"]
        if topic_id is not None:
            ref["direct_messages_topic_id"] = int(topic_id)
    if row["user_message_id"] is not None:
        ref["legacy_user_message_id"] = int(row["user_message_id"])
    return ref


def display_name(row: sqlite3.Row) -> str:
    return row["first_name"] or row["username"] or str(row["user_id"])


def last_activity(row: sqlite3.Row, messages: list[sqlite3.Row]) -> str:
    values = [
        row["closed_at_utc"], row["answered_at_utc"], row["user_message_date_utc"], row["created_at_utc"],
        *[m["created_at_utc"] for m in messages],
    ]
    present = [v for v in values if v]
    return max(present) if present else datetime.now(timezone.utc).isoformat()


def message_side(msg_type: str) -> tuple[str, str]:
    if msg_type in OUT_TYPES:
        return "out", "cm"
    return "in", "user"


def ensure_mapping_table(new: sqlite3.Connection) -> None:
    new.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_ticket_imports (
            source          TEXT NOT NULL,
            old_ticket_id   INTEGER NOT NULL,
            new_ticket_id   INTEGER NOT NULL,
            imported_at_utc TEXT NOT NULL,
            PRIMARY KEY (source, old_ticket_id)
        )
        """
    )


def imported_ids(new: sqlite3.Connection) -> set[int]:
    exists = new.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'legacy_ticket_imports'"
    ).fetchone()
    if not exists:
        return set()
    return {
        int(r["old_ticket_id"])
        for r in new.execute("SELECT old_ticket_id FROM legacy_ticket_imports WHERE source = ?", (SOURCE,))
    }


def import_ticket(old: sqlite3.Connection, new: sqlite3.Connection, row: sqlite3.Row, now: str) -> bool:
    if new.execute(
        "SELECT 1 FROM legacy_ticket_imports WHERE source = ? AND old_ticket_id = ?",
        (SOURCE, row["id"]),
    ).fetchone():
        return False

    messages = old.execute(
        "SELECT id, msg_type, support_group_message_id, created_at_utc, text FROM ticket_messages WHERE ticket_id = ? ORDER BY id",
        (row["id"],),
    ).fetchall()
    created = row["user_message_date_utc"] or row["created_at_utc"] or now
    status = new_status(row["status"])
    cur = new.execute(
        """
        INSERT INTO tickets (
            platform, external_user_id, external_username, display_name,
            conversation_ref, first_text, status, created_at_utc,
            first_response_at_utc, closed_at_utc, last_user_msg_at_utc,
            last_activity_at_utc, ticket_code, tournament, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "telegram", str(row["user_id"]), row["username"], display_name(row),
            json.dumps(conversation_ref(row), ensure_ascii=False), row["user_message_text"],
            status, created, row["answered_at_utc"], row["closed_at_utc"],
            row["user_message_date_utc"] or created, last_activity(row, messages),
            row["ticket_code"], "mixer_cup", new_source(row),
        ),
    )
    new_ticket_id = int(cur.lastrowid)
    for msg in messages:
        direction, author_type = message_side(msg["msg_type"] or "")
        new.execute(
            """
            INSERT OR IGNORE INTO ticket_messages (
                ticket_id, direction, author_type, text, attachments_json,
                external_message_id, dedup_key, created_at_utc
            ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                new_ticket_id, direction, author_type, msg["text"],
                str(msg["support_group_message_id"]) if msg["support_group_message_id"] is not None else None,
                f"{SOURCE}:message:{msg['id']}", msg["created_at_utc"] or created,
            ),
        )
    new.execute(
        "INSERT INTO legacy_ticket_imports (source, old_ticket_id, new_ticket_id, imported_at_utc) VALUES (?, ?, ?, ?)",
        (SOURCE, row["id"], new_ticket_id, now),
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old-db", required=True)
    parser.add_argument("--new-db", required=True)
    parser.add_argument("--include-preview", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    old = connect(args.old_db, readonly=True)
    new = connect(args.new_db)
    tickets = candidate_tickets(old, include_preview=args.include_preview)
    existing = imported_ids(new)
    pending = [t for t in tickets if int(t["id"]) not in existing]

    print("old tickets by status:", table_counts(old, "tickets", "status"))
    print("old messages by type:", table_counts(old, "ticket_messages", "msg_type"))
    print("new tickets by tournament/source/status:", [
        tuple(r) for r in new.execute(
            "SELECT tournament, source, status, COUNT(1) FROM tickets GROUP BY tournament, source, status ORDER BY 1,2,3"
        )
    ])
    print(f"candidates={len(tickets)} already_imported={len(existing)} pending={len(pending)} include_preview={args.include_preview}")

    if not args.apply:
        return 0

    now = datetime.now(timezone.utc).isoformat()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup_dir = Path(args.new_db).resolve().parent / "backups"
    backup_db(args.new_db, backup_dir / f"app-before-{SOURCE}-import-{stamp}.db")
    backup_db(args.old_db, backup_dir / f"{SOURCE}-snapshot-{stamp}.db")

    with new:
        ensure_mapping_table(new)
        imported = sum(1 for row in pending if import_ticket(old, new, row, now))

    print(f"imported={imported}")
    print("new mixer_cup after import:", [
        tuple(r) for r in new.execute(
            "SELECT source, status, COUNT(1) FROM tickets WHERE tournament = 'mixer_cup' GROUP BY source, status ORDER BY 1,2"
        )
    ])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
