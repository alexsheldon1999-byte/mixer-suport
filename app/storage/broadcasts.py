from __future__ import annotations

import json
from typing import Any

from app.storage.db import Database, utc_now_iso

# Подписи аудиторий для истории. Рассылка идёт по списку ников; остальные
# ключи остались от прежних рассылок и нужны, чтобы старые записи не
# превратились в «unknown».
AUDIENCES = {
    "usernames": "По списку ников",
    "registered": "Зарегистрированные игроки",
    "unregistered": "Писали, но не зарегистрированы",
    "everyone": "Все, кто писал в поддержку",
}

NOT_REACHABLE = "не писал в сообщения сообщества — писать некуда"


def normalize_username(value: str) -> str:
    """«@Player», « player » и «PLAYER» — один и тот же человек."""
    return value.strip().lstrip("@").strip().lower()


def parse_usernames(text: str) -> list[str]:
    """Разобрать список ников: с запятыми, с новых строк, вперемешку.

    Порядок сохраняем и повторы убираем: маркетинг вставляет список из таблицы,
    и дубли там — обычное дело.
    """
    seen: set[str] = set()
    result: list[str] = []
    # Разделители задаём кодом символа: перевод строки в исходнике этой
    # функции уже однажды превратился в настоящий разрыв и сломал разбор.
    newline = chr(10)
    for raw in text.replace(",", newline).replace(";", newline).split(newline):
        username = normalize_username(raw)
        if username and username not in seen:
            seen.add(username)
            result.append(username)
    return result


class BroadcastRepository:
    """Рассылки и их получатели.

    Список получателей фиксируется в момент запуска: пока рассылка идёт, кто-то
    успевает зарегистрироваться, и без снимка отчёт «отправлено N из M» ничего
    бы не значил.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------ по никам
    def by_usernames(self, usernames: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
        """Найти, куда писать каждому нику. Возвращает найденных и ненайденных.

        Ищем только среди сообщений сообщества: адрес такой переписки — это
        канал плюс тема внутри него, и узнать тему можно, лишь когда человек
        сам написал. Личку бота сюда не берём — она закрыта.

        Контур запоминаем у получателя: люди писали в разные каналы, и отвечать
        им нужно тем же ботом, что вёл ту переписку.
        """
        wanted = [normalize_username(u) for u in usernames if normalize_username(u)]
        if not wanted:
            return [], []

        placeholders = ",".join("?" * len(wanted))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.platform, t.external_user_id, t.external_username, t.tournament,
                       COALESCE(t.display_name, t.external_username) AS display_name,
                       t.conversation_ref
                FROM tickets t
                JOIN (SELECT LOWER(external_username) AS uname, MAX(id) AS last_id
                        FROM tickets
                       WHERE source = 'channel_direct' AND external_username IS NOT NULL
                         AND LOWER(external_username) IN ({placeholders})
                       GROUP BY LOWER(external_username)) last
                  ON last.last_id = t.id
                """,
                wanted,
            ).fetchall()

        found_by_name = {}
        for row in rows:
            item = dict(row)
            item["conversation_ref"] = json.loads(item["conversation_ref"])
            found_by_name[normalize_username(item["external_username"] or "")] = item

        found = [found_by_name[name] for name in wanted if name in found_by_name]
        missing = [name for name in wanted if name not in found_by_name]
        return found, missing

    # --------------------------------------------------------------- аудитория
    def audience(self, audience: str, tournament: str) -> list[dict[str, Any]]:
        """Кому пойдёт рассылка.

        Адрес переписки берём из последнего обращения человека: для личных
        сообщений боту он совпадает с его идентификатором, а вот для директа
        сообщества это ещё и тема — угадать её нельзя, только запомнить.
        """
        if audience == "unregistered":
            # Кому и нужны приглашения: человек уже знает бота, но в турнире
            # ещё не участвует. Отклонённые заявки сюда входят — им как раз
            # можно дать второй заход по новому промокоду.
            sql = """
                SELECT t.platform, t.external_user_id,
                       COALESCE(t.display_name, t.external_username) AS display_name,
                       t.external_username,
                       t.conversation_ref
                FROM tickets t
                JOIN (SELECT platform, external_user_id, MAX(id) AS last_id
                        FROM tickets WHERE tournament = ? GROUP BY platform, external_user_id) last
                  ON last.last_id = t.id
                WHERE NOT EXISTS (
                    SELECT 1 FROM registered_users r
                     WHERE r.platform = t.platform
                       AND r.external_user_id = t.external_user_id
                       AND r.status = 'approved'
                )
            """
        elif audience == "registered":
            sql = """
                SELECT r.platform, r.external_user_id,
                       COALESCE(r.display_name, r.external_username) AS display_name,
                       r.external_username,
                       (SELECT t.conversation_ref FROM tickets t
                         WHERE t.platform = r.platform
                           AND t.external_user_id = r.external_user_id
                         ORDER BY t.id DESC LIMIT 1) AS conversation_ref
                FROM registered_users r
                WHERE r.status = 'approved' AND r.tournament = ?
            """
        else:
            sql = """
                SELECT t.platform, t.external_user_id,
                       COALESCE(t.display_name, t.external_username) AS display_name,
                       t.external_username,
                       t.conversation_ref
                FROM tickets t
                JOIN (SELECT platform, external_user_id, MAX(id) AS last_id
                        FROM tickets WHERE tournament = ? GROUP BY platform, external_user_id) last
                  ON last.last_id = t.id
            """
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, (tournament,)).fetchall()]

        recipients = []
        for row in rows:
            ref = row.get("conversation_ref")
            if ref:
                row["conversation_ref"] = json.loads(ref) if isinstance(ref, str) else ref
            elif row["platform"] == "telegram" and str(row["external_user_id"]).lstrip("-").isdigit():
                # Человек зарегистрировался, но ни разу не обращался в поддержку.
                # В личной переписке Telegram адрес чата равен его номеру.
                row["conversation_ref"] = {"chat_id": int(row["external_user_id"])}
            else:
                continue  # писать некуда — молча пропускаем
            recipients.append(row)
        return recipients

    # ---------------------------------------------------------------- рассылка
    def create(self, author_id: int, text: str, audience: str, tournament: str,
               recipients: list[dict], kind: str = "text",
               missing: list[str] | None = None) -> int:
        """Создать рассылку. `missing` — ники, которым писать некуда.

        Их записываем сразу неудачными: иначе «отправлено 12 из 12» скрывало
        бы, что список был на двадцать человек.
        """
        with self.db.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO broadcasts (author_id, text, audience, tournament, kind, status, total, created_at_utc) "
                "VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)",
                (author_id, text, audience, tournament, kind, len(recipients), utc_now_iso()),
            )
            broadcast_id = cursor.lastrowid
            conn.executemany(
                "INSERT INTO broadcast_recipients "
                "(broadcast_id, platform, external_user_id, display_name, external_username, "
                " conversation_ref, tournament) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (broadcast_id, r["platform"], str(r["external_user_id"]), r.get("display_name"),
                     r.get("external_username"), json.dumps(r["conversation_ref"], ensure_ascii=False),
                     r.get("tournament") or tournament)
                    for r in recipients
                ],
            )
            for username in missing or []:
                conn.execute(
                    "INSERT INTO broadcast_recipients "
                    "(broadcast_id, platform, external_user_id, display_name, external_username, "
                    " conversation_ref, tournament, status, error) "
                    "VALUES (?, 'telegram', '', ?, ?, '{}', ?, 'failed', ?)",
                    (broadcast_id, username, username, tournament, NOT_REACHABLE),
                )
            total = len(recipients) + len(missing or [])
            conn.execute(
                "UPDATE broadcasts SET total = ?, failed = ? WHERE id = ?",
                (total, len(missing or []), broadcast_id),
            )
        return broadcast_id

    def get(self, broadcast_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
            return dict(row) if row else None

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT b.*, u.display_name AS author_name FROM broadcasts b "
                "JOIN users u ON u.id = b.author_id ORDER BY b.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def pending_recipients(self, broadcast_id: int) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM broadcast_recipients WHERE broadcast_id = ? AND status = 'pending' ORDER BY id",
                (broadcast_id,),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["conversation_ref"] = json.loads(item["conversation_ref"])
            out.append(item)
        return out

    def recipients(self, broadcast_id: int, status: str | None = None,
                   limit: int = 500) -> list[dict[str, Any]]:
        where = "WHERE broadcast_id = ?"
        params: list = [broadcast_id]
        if status:
            where += " AND status = ?"
            params.append(status)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT id, platform, external_user_id, display_name, external_username, "
                f"status, error, invite_code, sent_at_utc FROM broadcast_recipients {where} "
                f"ORDER BY id LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_started(self, broadcast_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE broadcasts SET status = 'sending', started_at_utc = ? WHERE id = ?",
                (utc_now_iso(), broadcast_id),
            )

    def mark_finished(self, broadcast_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE broadcasts SET status = 'done', finished_at_utc = ? WHERE id = ?",
                (utc_now_iso(), broadcast_id),
            )

    def record(self, recipient_id: int, broadcast_id: int, *, ok: bool,
               message_id: str | None = None, error: str | None = None,
               invite_code: str | None = None) -> None:
        """Отметить одного получателя и подвинуть счётчик рассылки.

        Счётчик двигаем тем же действием: панель опрашивает рассылку во время
        отправки, и расхождение между строками и цифрой сверху выглядело бы
        как потеря сообщений.
        """
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE broadcast_recipients SET status = ?, error = ?, external_message_id = ?, "
                "invite_code = ?, sent_at_utc = ? WHERE id = ?",
                ("sent" if ok else "failed", error, message_id, invite_code,
                 utc_now_iso(), recipient_id),
            )
            column = "sent" if ok else "failed"
            conn.execute(
                f"UPDATE broadcasts SET {column} = {column} + 1 WHERE id = ?", (broadcast_id,)
            )
