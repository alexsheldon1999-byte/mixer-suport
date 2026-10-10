"""The tournament axis, in two levels.

A campaign is the company a tournament runs under; it is switched by the logo in
the header. Inside a campaign the individual tournament is switched by the header
toggle — a campaign with a single tournament shows no toggle at all. Every ticket,
registration and stat row is tagged with the tournament it belongs to; the campaign
is derived from it and never stored.

Mirrored on the frontend in `frontend/src/lib/tournaments.ts` — keep in sync.
"""
from __future__ import annotations

# Campaign id → display name. Order defines the order of the logo switcher.
CAMPAIGNS: dict[str, str] = {
    "pari": "PARI",
    "winline": "Winline",
}

# Campaign → its tournaments. Order defines the toggle order inside the campaign.
CAMPAIGN_TOURNAMENTS: dict[str, tuple[str, ...]] = {
    "pari": ("mixer_cup", "pari_super_mixer"),
    "winline": ("super_mixer",),
}

# id → display name, brand included. Two tournaments are called "Super Mixer" and
# only the campaign tells them apart, so a bare name is useless in a notification.
# The id `super_mixer` is Winline's for historical reasons: it is stamped on every
# existing row, and renaming it would buy a nicer name at the price of a migration.
TOURNAMENTS: dict[str, str] = {
    "mixer_cup": "PARI Mixer Cup",
    "pari_super_mixer": "PARI Super Mixer",
    "super_mixer": "Winline Super Mixer",
}

# Existing data (single-tournament era) belongs here; also the ingest default.
DEFAULT_TOURNAMENT = "super_mixer"

# Tournaments that offer code-word registration in the channel. Mixer Cup has no
# such mechanism, so its code word is treated as an ordinary message (a ticket).
# ponytail: a set literal for now; move to per-tournament config if it grows.
REGISTRATION_TOURNAMENTS: frozenset[str] = frozenset({"super_mixer"})


def registration_enabled(tournament: str) -> bool:
    return tournament in REGISTRATION_TOURNAMENTS

# Superuser can look at every campaign at once.
ALL_TOURNAMENTS = "all"


def tournament_label(tournament: str | None) -> str:
    """Человеческое название контура — для уведомлений и писем."""
    return TOURNAMENTS.get(tournament or "", tournament or "")


def is_valid_tournament(value: str | None) -> bool:
    return value in TOURNAMENTS


def campaign_of(tournament: str | None) -> str | None:
    """Кампания, под эгидой которой идёт турнир. Хранить её отдельно незачем —
    турнир принадлежит ровно одной кампании, и связь задана здесь."""
    return next(
        (c for c, ids in CAMPAIGN_TOURNAMENTS.items() if tournament in ids), None
    )


def normalize_scope(value: str | None, *, allow_all: bool) -> tuple[str, ...] | None:
    """Turn a request's ?tournament= param into a repository filter.

    Accepts a tournament id, a whole campaign ('pari'), or 'all'. Returns the set
    of tournament ids to filter by, or None meaning 'no filter' — every campaign
    at once, which is supervision and not ordinary work. Raises ValueError on an
    unknown value.
    """
    if value in (None, ""):
        return None
    if value == ALL_TOURNAMENTS:
        if not allow_all:
            raise ValueError("combined view is superuser-only")
        return None
    if value in CAMPAIGN_TOURNAMENTS:
        return CAMPAIGN_TOURNAMENTS[value]
    if is_valid_tournament(value):
        return (value,)
    raise ValueError(f"unknown tournament: {value}")
