import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Sequence

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def scope_sql(column: str, scope: str | Sequence[str]) -> tuple[str, list[str]]:
    """Условие «контур входит в набор» и его параметры.

    Контур перестал быть одним значением, когда над турнирами появились
    кампании: выбрать PARI — значит выбрать два турнира сразу. Один турнир
    по-прежнему сравнивается на равенство, чтобы планы запросов не менялись.

    Одиночная строка принимается наравне с набором: половина вызовов приходит
    из сервисов, которые знают ровно один контур. Без этой ветки строка прошла
    бы как последовательность символов и развернулась в одиннадцать параметров.
    """
    ids = [scope] if isinstance(scope, str) else list(scope)
    if len(ids) == 1:
        return f"{column} = ?", ids
    return f"{column} IN ({','.join('?' * len(ids))})", ids


def _pylower(value):
    # SQLite's built-in lower()/LIKE only fold ASCII case; register a Unicode-aware
    # lower so history search is case-insensitive for Cyrillic too.
    return value.lower() if isinstance(value, str) else value


class Database:
    """Single SQLite file shared by web + poller processes (WAL, busy_timeout)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
                try:
                    conn.executescript(migration.read_text(encoding="utf-8"))
                except sqlite3.OperationalError as exc:
                    # Idempotent re-run: ADD COLUMN migrations raise once applied.
                    if "duplicate column name" not in str(exc).lower():
                        raise

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.create_function("pylower", 1, _pylower, deterministic=True)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
