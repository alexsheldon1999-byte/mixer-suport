from __future__ import annotations

from app.storage.db import Database, utc_now_iso

# Роли, которым второй фактор обязателен. Аналитик видит паспортные данные —
# для него пароль в одиночку недостаточное основание пускать.
#
# Судьи здесь нет намеренно: он видит только признак «проверен» и те
# идентификаторы, с которыми пришёл. Утечка такой учётки не раскрывает ничего,
# чего нет в турнирной сетке, а судей много и они меняются от турнира к
# турниру — требование привязать аутентификатор кончилось бы не проверкой
# личности, а общей учёткой на всех.
TOTP_REQUIRED_ROLES = frozenset({"analyst"})


def totp_required_for(role: str) -> bool:
    return role in TOTP_REQUIRED_ROLES


class TotpRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, user_id: int) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM user_totp WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def is_confirmed(self, user_id: int) -> bool:
        record = self.get(user_id)
        return bool(record and record["confirmed_at_utc"])

    def pending_secret(self, user_id: int, new_secret: str) -> str:
        """Секрет незавершённой привязки; возвращает тот, что показан человеку.

        Если привязка уже начата — отдаём **прежний** секрет, а не заводим новый.
        Иначе перезагрузка страницы молча меняет ключ на сервере, тогда как в
        приложении у человека остаётся отсканированный ранее, и коды перестают
        сходиться: «код неверен» при совершенно верном коде.

        Незавершённая привязка ничего не открывает — она бесполезна, пока не
        подтверждена кодом, — поэтому держать её до подтверждения безопасно.
        """
        existing = self.get(user_id)
        if existing and not existing["confirmed_at_utc"]:
            return existing["secret"]

        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_totp (user_id, secret, confirmed_at_utc, last_counter, created_at_utc)
                VALUES (?, ?, NULL, NULL, ?)
                ON CONFLICT(user_id) DO UPDATE
                    SET secret = excluded.secret, created_at_utc = excluded.created_at_utc
                    WHERE user_totp.confirmed_at_utc IS NULL
                """,
                (user_id, new_secret, utc_now_iso()),
            )
        return new_secret

    def confirm(self, user_id: int, counter: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE user_totp SET confirmed_at_utc = ?, last_counter = ? WHERE user_id = ?",
                (utc_now_iso(), counter, user_id),
            )

    def mark_used(self, user_id: int, counter: int) -> None:
        """Запомнить счётчик принятого кода — второй раз он не пройдёт."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE user_totp SET last_counter = ? WHERE user_id = ?", (counter, user_id)
            )

    def reset(self, user_id: int) -> None:
        """Сбросить привязку. Только супервайзер: следующий вход заведёт новую."""
        with self.db.connect() as conn:
            conn.execute("DELETE FROM user_totp WHERE user_id = ?", (user_id,))
