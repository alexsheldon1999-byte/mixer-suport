from __future__ import annotations

import json
from typing import Any

from app.storage.db import Database, utc_now_iso, scope_sql


class RegistrationRepository:
    """Registration requests: pending → approved | rejected (moderated by a CM)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, platform: str, external_user_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM registered_users WHERE platform = ? AND external_user_id = ?",
                (platform, external_user_id),
            ).fetchone()
            return dict(row) if row else None

    def get_by_id(self, request_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM registered_users WHERE id = ?", (request_id,)).fetchone()
            return dict(row) if row else None

    def create_request(
        self, platform: str, external_user_id: str,
        external_username: str | None, display_name: str | None,
        tournament: str = "super_mixer",
        invite: dict | None = None,
        conversation_ref: dict | None = None,
    ) -> str:
        """Returns 'created' (new/re-opened), or the existing status ('pending'|'approved').
        Registration identity is global per (platform, user); the request is tagged
        with the tournament it first came from (for the moderation queue)."""
        existing = self.get(platform, external_user_id)
        if existing and existing["status"] in ("pending", "approved"):
            return existing["status"]
        # Промокод сохраняем и номером, и текстом: инвайт могут удалить, а
        # знать, чем человек регистрировался, нужно и после этого.
        invite_id = invite["id"] if invite else None
        invite_code = invite["code"] if invite else None
        # Куда писать человеку, когда заявку одобрят. Приходит вместе с
        # промокодом и больше ниоткуда: половина зарегистрированных в поддержку
        # не писала, и взять адрес из обращений для них не выйдет.
        ref = json.dumps(conversation_ref, ensure_ascii=False) if conversation_ref else None
        with self.db.connect() as conn:
            if existing:  # previously rejected → re-open
                conn.execute(
                    "UPDATE registered_users SET status = 'pending', registered_at_utc = ?, "
                    "external_username = ?, display_name = ?, tournament = ?, "
                    "invite_id = ?, invite_code = ?, conversation_ref = COALESCE(?, conversation_ref), "
                    "decided_at_utc = NULL, decided_by_cm_id = NULL WHERE id = ?",
                    (utc_now_iso(), external_username, display_name, tournament,
                     invite_id, invite_code, ref, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO registered_users "
                    "(platform, external_user_id, external_username, display_name, registered_at_utc, "
                    " status, tournament, invite_id, invite_code, conversation_ref) "
                    "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                    (platform, external_user_id, external_username, display_name, utc_now_iso(),
                     tournament, invite_id, invite_code, ref),
                )
        return "created"

    def list_by_status(self, status: str, tournament: str | None = None) -> list[dict[str, Any]]:
        where = ["status = ?"]
        params: list = [status]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM registered_users WHERE {' AND '.join(where)} ORDER BY registered_at_utc DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def set_status(self, request_id: int, status: str, cm_id: int) -> bool:
        """Atomic compare-and-swap: only decides a request that is still pending, so
        when two CMs react at once the first one wins. Returns True if this call
        actually made the decision (False → someone already decided it)."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE registered_users SET status = ?, decided_at_utc = ?, decided_by_cm_id = ? "
                "WHERE id = ? AND status = 'pending'",
                (status, utc_now_iso(), cm_id, request_id),
            )
            return cur.rowcount > 0

    def approved_keys(self) -> set[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT platform, external_user_id FROM registered_users WHERE status = 'approved'"
            ).fetchall()
            return {f"{r['platform']}:{r['external_user_id']}" for r in rows}
