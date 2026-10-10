"""Сверка с Didit: добрать то, что не донёс вебхук.

Это не роскошь, а несущая конструкция. У Didit всего две попытки доставки —
примерно через минуту и через четыре, дальше уведомление отбрасывается. А
публичный адрес панели сейчас временный: сменится имя туннеля — и вебхук
замолчит, ровно как молчал у Sumsub с 18 сентября, чего никто не замечал десять
дней.

Сверка ходит **исходящими** запросами, поэтому от публичного адреса не зависит
вовсе и работает даже когда уведомления не доходят.

Окно намеренно шире суток: пересечение дешевле пропуска, а запись идемпотентна.

Второе назначение — восстановить связку с игроком. `vendor_data` проставляется
только при создании сессии, и у проверок, заведённых мимо панели, он пуст. Но
SteamID64 игрок вписывает в анкету потока, как вписывал в Sumsub, — оттуда его
и достаём. Так связка держится сама, без разовых скриптов.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.services.didit import (
    DiditClient, DiditError, steam_id_from_decision, wallet_from_decision,
)
from app.storage.didit_sessions import DiditSessionRepository

logger = logging.getLogger(__name__)

# ponytail: сутки назад с запасом. Обход всё равно платный — страница за
# страницей, — поэтому ходим по окну, а не по всему аккаунту. Упрёмся в
# объёмы: сужать окно и учащать запуск, а не наоборот.
WINDOW = timedelta(days=2)



# Анкету заполняют не на всех стадиях: у «Not Started» её ещё нет, и ходить за
# решением незачем — это лишний запрос к API, который и без того подвисает.
_FILLED_STATUSES = {"Approved", "Declined", "In Review", "Resubmitted", "In Progress"}


def _link_from_questionnaire(didit: DiditClient, sessions: DiditSessionRepository,
                             session_id: str, status: str | None) -> int:
    """Достать SteamID64 из анкеты для проверки без `vendor_data`.

    Возвращает 1, если связка нашлась. Молчит при любой неудаче: сверка не
    должна падать из-за одной нечитаемой анкеты, а неполная связка лучше
    прерванного обхода.
    """
    if status not in _FILLED_STATUSES:
        return 0
    known = sessions.get(session_id) or {}
    if (known.get("vendor_data") or "").strip():
        return 0            # уже связана — второй раз не ходим
    try:
        decision = didit.decision(session_id)
    except DiditError:
        return 0
    steam64 = steam_id_from_decision(decision) if decision else None
    wallet = wallet_from_decision(decision) if decision else None
    if not steam64 and not wallet:
        return 0
    # Кошелёк сохраняем и без связки: по нему ищут не реже, чем по Steam ID,
    # а второй раз за решением мы уже не пойдём.
    sessions.upsert(session_id, vendor_data=steam64, status=status,
                    wallet=wallet, source="questionnaire")
    return 1 if steam64 else 0


def reconcile(didit: DiditClient, sessions: DiditSessionRepository,
              *, window: timedelta = WINDOW) -> dict[str, int]:
    """Пройти по свежим сессиям и обновить свой след.

    Возвращает счётчики: сколько увидели, сколько из них были новыми. Новые при
    работающем вебхуке должны быть около нуля — если их много, уведомления не
    доходят, и это повод посмотреть на доставку в консоли.
    """
    since = (datetime.now(timezone.utc) - window).date().isoformat()
    known = sessions.known_ids()
    seen = added = linked = 0
    try:
        for row in didit.sessions(date_from=since):
            sid = row.get("session_id")
            if not sid:
                continue
            seen += 1
            if sid not in known:
                added += 1
            sessions.upsert(
                str(sid),
                vendor_data=row.get("vendor_data"),
                status=row.get("status"),
                workflow_id=row.get("workflow_id"),
                created_at_utc=row.get("created_at"),
                source="reconcile",
            )
            if not (row.get("vendor_data") or "").strip():
                linked += _link_from_questionnaire(didit, sessions, str(sid), row.get("status"))
    except DiditError as exc:
        # Половина окна лучше, чем ничего: что успели — записали, остальное
        # доберётся на следующем запуске.
        logger.warning("didit reconcile interrupted",
                       extra={"_seen": seen, "_added": added, "_error": str(exc)})
        return {"seen": seen, "added": added, "linked": linked, "failed": 1}

    if added:
        logger.info("didit reconcile found unseen sessions",
                    extra={"_seen": seen, "_added": added,
                           "_hint": "вебхук мог не дойти"})
    else:
        logger.info("didit reconcile clean", extra={"_seen": seen})
    return {"seen": seen, "added": added, "linked": linked, "failed": 0}
