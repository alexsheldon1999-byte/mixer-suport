from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.models import Ticket
from app.storage.tickets import TicketRepository
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)

HEADER = ["КМ", "Код заявки", "Telegram", "Discord", "Время обращения", "Реакция", "Время закрытия", "Сообщение", "Категория"]


def build_sheets_service(db, users: UserRepository, settings) -> "SheetsService | None":
    """Shared factory: used by both the web process and the Discord worker so a
    ticket is logged no matter which process created it."""
    if not (settings.google_sheets_enabled and settings.google_spreadsheet_id):
        return None
    try:
        from app.sheets.client import GoogleSheetsClient

        client = GoogleSheetsClient(
            settings.google_spreadsheet_id,
            settings.google_sheet_name,
            credentials_json=settings.google_credentials_json,
            credentials_path=settings.google_credentials_path,
        )
        client.ensure_header(HEADER)
        logger.info("google sheets ticket log enabled")
        return SheetsService(client, TicketRepository(db), users, settings.report_timezone_offset_hours)
    except Exception as exc:
        logger.warning("google sheets disabled — init failed", extra={"_error": str(exc)}, exc_info=True)
        return None


def _hhmm(iso: str | None, tz_offset: int) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=tz_offset))).strftime("%H:%M")
    except ValueError:
        return ""


class SheetsService:
    """Mirrors each ticket into a Google Sheet row, updating it over its lifecycle."""

    def __init__(self, client, tickets: TicketRepository, users: UserRepository, tz_offset: int = 3) -> None:
        self.client = client
        self.tickets = tickets
        self.users = users
        self.tz_offset = tz_offset

    def build_row(self, ticket: Ticket) -> list:
        return [
            self._cm_name(ticket),
            ticket.ticket_code or "",
            1 if ticket.platform == "telegram" else 0,
            1 if ticket.platform == "discord" else 0,
            _hhmm(ticket.created_at_utc, self.tz_offset),
            _hhmm(ticket.first_response_at_utc, self.tz_offset),
            _hhmm(ticket.closed_at_utc, self.tz_offset),
            (ticket.first_text or "")[:500],
            ticket.category or "",
        ]

    def sync(self, ticket: Ticket) -> None:
        try:
            values = self.build_row(ticket)
            if ticket.sheets_row:
                self.client.update_row(ticket.sheets_row, values)
            else:
                row = self.client.append_row(values)
                if row:
                    self.tickets.set_sheets_row(ticket.id, row)
                    self.client.color_source(row, ticket.platform)
        except Exception as exc:  # best-effort: never break ticket flow on a sheet error
            logger.warning("sheets sync failed", extra={"_ticket_id": ticket.id, "_error": str(exc)}, exc_info=True)

    def _cm_name(self, ticket: Ticket) -> str:
        cm_id = ticket.first_response_by_cm_id or ticket.assigned_cm_id or ticket.closed_by_cm_id
        if not cm_id:
            return ""
        user = self.users.get_by_id(cm_id)
        return (user.display_name or user.username) if user else ""
