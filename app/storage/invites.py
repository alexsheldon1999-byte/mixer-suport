from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso


# Состояния кода, по которым фильтрует панель. Выражения одни и те же и для
# списка, и для выгрузки, и для сводки — иначе цифры на плитках разошлись бы с
# тем, что человек видит в списке.
STATUS_FILTERS = {
    "free": "i.is_active = 1 AND i.redeemed_at_utc IS NULL AND i.handed_out_at_utc IS NULL",
    "handed_out": "i.is_active = 1 AND i.redeemed_at_utc IS NULL AND i.handed_out_at_utc IS NOT NULL",
    "redeemed": "i.redeemed_at_utc IS NOT NULL",
    "disabled": "i.is_active = 0 AND i.redeemed_at_utc IS NULL",
}


class DuplicateInviteError(Exception):
    """Такой промокод уже занят — менеджер должен придумать другой."""


class InviteRepository:
    """Промокоды-приглашения: по ним игроки регистрируются в турнире.

    Один код — один менеджер и один игрок: сработавший инвайт гаснет. Так
    промокод остаётся именным приглашением, а не пропуском, который перешлют
    дальше по чату.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def find_active(self, code: str) -> dict[str, Any] | None:
        """Действующий промокод по тексту сообщения. Регистр не важен.

        Использованный не находится: он уже сделал свою работу.
        """
        code = (code or "").strip()
        if not code:
            return None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM invites WHERE code = ? AND is_active = 1 "
                "AND redeemed_at_utc IS NULL",
                (code,),
            ).fetchone()
            return dict(row) if row else None

    def redeem(self, invite_id: int) -> bool:
        """Погасить инвайт после успешной регистрации.

        Условие по `redeemed_at_utc` — защита от гонки: если два сообщения с
        одним кодом придут одновременно, второе получит False и регистрации не
        случится. Иначе один купон мог бы привести двоих.
        """
        with self.db.connect() as conn:
            cursor = conn.execute(
                "UPDATE invites SET redeemed_at_utc = ? "
                "WHERE id = ? AND redeemed_at_utc IS NULL",
                (utc_now_iso(), invite_id),
            )
            return cursor.rowcount > 0

    def take_next(self, manager_id: int) -> dict[str, Any] | None:
        """Взять следующий невыданный код и пометить его выданным.

        Пометку ставим здесь же, одним запросом: иначе два нажатия подряд
        отдали бы один и тот же код, и одно приглашение ушло бы двоим.
        """
        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE invites SET handed_out_at_utc = ?
                WHERE id = (
                    SELECT id FROM invites
                    WHERE manager_id = ? AND is_active = 1
                      AND redeemed_at_utc IS NULL AND handed_out_at_utc IS NULL
                    ORDER BY id LIMIT 1
                )
                RETURNING id
                """,
                (utc_now_iso(), manager_id),
            )
            row = cursor.fetchone()
        return self.get(row["id"]) if row else None

    def summary(self, manager_id: int | None = None) -> dict[str, int]:
        """Сводка по состояниям — то, ради чего маркетинг открывает панель.

        Заявки «на рассмотрении» считаем по промокодам, а не по всем подряд:
        через кодовое слово из настроек тоже приходят люди, но к работе
        маркетинга они отношения не имеют.
        """
        where = "WHERE manager_id = ?" if manager_id is not None else ""
        params: list = [manager_id] if manager_id is not None else []
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT
                  COUNT(*) AS total,
                  SUM(CASE WHEN redeemed_at_utc IS NOT NULL THEN 1 ELSE 0 END) AS redeemed,
                  SUM(CASE WHEN redeemed_at_utc IS NULL AND is_active = 1
                            AND handed_out_at_utc IS NULL THEN 1 ELSE 0 END) AS free,
                  SUM(CASE WHEN redeemed_at_utc IS NULL AND is_active = 1
                            AND handed_out_at_utc IS NOT NULL THEN 1 ELSE 0 END) AS handed_out,
                  SUM(CASE WHEN redeemed_at_utc IS NULL AND is_active = 0 THEN 1 ELSE 0 END) AS disabled
                FROM invites {where}
                """,
                params,
            ).fetchone()
            pending = conn.execute(
                f"""
                SELECT COUNT(*) AS n FROM registered_users r
                JOIN invites i ON i.id = r.invite_id
                {where.replace("manager_id", "i.manager_id")}
                {"AND" if where else "WHERE"} r.status = 'pending'
                """,
                params,
            ).fetchone()
        return {
            "total": row["total"] or 0,
            "redeemed": row["redeemed"] or 0,
            "free": row["free"] or 0,
            "handed_out": row["handed_out"] or 0,
            "disabled": row["disabled"] or 0,
            "pending": pending["n"] or 0,
        }

    def mark_handed_out(self, invite_id: int) -> None:
        """Пометить код выданным — когда он ушёл человеку не через «взять следующий»."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE invites SET handed_out_at_utc = ? WHERE id = ? AND handed_out_at_utc IS NULL",
                (utc_now_iso(), invite_id),
            )

    def attach_registration(self, invite_id: int, registration_id: int) -> None:
        """Связать погашенный инвайт с заявкой — уже после её создания."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE invites SET redeemed_by_registration_id = ? WHERE id = ?",
                (registration_id, invite_id),
            )

    def get(self, invite_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
            return dict(row) if row else None

    def create(self, code: str, manager_id: int, note: str | None, created_by: int) -> dict[str, Any]:
        import sqlite3

        code = code.strip()
        with self.db.connect() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO invites (code, manager_id, note, is_active, created_at_utc, created_by) "
                    "VALUES (?, ?, ?, 1, ?, ?)",
                    (code, manager_id, note, utc_now_iso(), created_by),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateInviteError(code) from exc
            invite_id = cursor.lastrowid
        return self.get(invite_id)  # type: ignore[return-value]

    def set_active(self, invite_id: int, is_active: bool) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE invites SET is_active = ? WHERE id = ?", (1 if is_active else 0, invite_id)
            )
        return self.get(invite_id)

    def codes(self, manager_id: int | None = None, status: str | None = None) -> list[str]:
        """Только коды, без ограничения по числу — для выгрузки в файл.

        Список в панели показывает три сотни последних; выгрузка обязана отдать
        всё, иначе половина пачки тихо потеряется.
        """
        where, params = self._where(manager_id, status)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT i.code FROM invites i {where} ORDER BY i.id", params
            ).fetchall()
            return [row["code"] for row in rows]

    @staticmethod
    def _where(manager_id: int | None, status: str | None) -> tuple[str, list]:
        conditions = []
        params: list = []
        if manager_id is not None:
            conditions.append("i.manager_id = ?")
            params.append(manager_id)
        if status and status in STATUS_FILTERS:
            conditions.append(STATUS_FILTERS[status])
        return ("WHERE " + " AND ".join(conditions) if conditions else ""), params

    def list_with_usage(self, manager_id: int | None = None,
                        status: str | None = None) -> list[dict[str, Any]]:
        """Промокоды вместе с тем, кто по ним пришёл.

        Одноразовому коду счётчик не нужен — важно, погашен он или ещё ждёт
        своего игрока, и чем закончилась заявка того, кто его применил.
        """
        where, params = self._where(manager_id, status)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT i.*, u.display_name AS manager_name, u.username AS manager_username,
                       (SELECT COUNT(*) FROM registered_users r WHERE r.invite_id = i.id) AS used,
                       (SELECT COUNT(*) FROM registered_users r
                         WHERE r.invite_id = i.id AND r.status = 'approved') AS approved,
                       (SELECT r.display_name FROM registered_users r
                         WHERE r.invite_id = i.id ORDER BY r.id DESC LIMIT 1) AS guest_name,
                       (SELECT r.external_username FROM registered_users r
                         WHERE r.invite_id = i.id ORDER BY r.id DESC LIMIT 1) AS guest_username,
                       (SELECT r.status FROM registered_users r
                         WHERE r.invite_id = i.id ORDER BY r.id DESC LIMIT 1) AS guest_status
                FROM invites i
                JOIN users u ON u.id = i.manager_id
                {where}
                ORDER BY (i.redeemed_at_utc IS NULL) DESC, i.is_active DESC, i.id DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def registrations(self, invite_id: int, limit: int = 200) -> list[dict[str, Any]]:
        """Кто пришёл по этому промокоду — за этим менеджер сюда и ходит."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, platform, external_username, display_name, status, registered_at_utc "
                "FROM registered_users WHERE invite_id = ? ORDER BY id DESC LIMIT ?",
                (invite_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]
