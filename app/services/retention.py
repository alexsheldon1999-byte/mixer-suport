from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta

from app.services.analytics import _parse, _tz
from app.storage.daily_stats import DailyStatsRepository
from app.storage.media import MediaStore
from app.storage.tickets import TicketRepository

logger = logging.getLogger(__name__)

# Kept on the placeholder so the panel can still label the message; everything
# else (file_id, media_id, size, mime, thumb) is dropped when the file is deleted.
_KEEP_FIELDS = ("type", "duration", "file_name")


def _strip_attachment(att: dict) -> dict:
    """Turn a downloaded attachment into a lightweight text placeholder."""
    placeholder = {k: att[k] for k in _KEEP_FIELDS if att.get(k) is not None}
    placeholder["type"] = att.get("type") or "document"
    placeholder["stripped"] = True
    return placeholder


class RetentionService:
    """Three time windows, oldest-first:
      1. rollup   — reaction time into a durable daily aggregate (feeds week/month);
      2. strip    — after media_days, delete the media file and replace the
                    attachment with a text placeholder (media is the disk hog);
      3. purge    — after ticket_days, delete the (now text-only) tickets/messages,
                    and drop aggregate rows older than stats_days.
    """

    def __init__(
        self,
        tickets: TicketRepository,
        daily_stats: DailyStatsRepository,
        media_store: MediaStore | None,
        tz_offset: int = 3,
        media_days: int = 2,
        ticket_days: int = 90,
        stats_days: int = 30,
    ) -> None:
        self.tickets = tickets
        self.daily_stats = daily_stats
        self.media_store = media_store
        self.tz_offset = tz_offset
        self.media_days = media_days
        self.ticket_days = ticket_days
        self.stats_days = stats_days

    def run(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(_tz(0))
        self.rollup(now)
        stripped = self.strip_media(now)
        result = self.purge(now)
        result["media_stripped"] = stripped
        return result

    def rollup(self, now: datetime) -> None:
        """Recompute the daily reaction aggregate for the last stats_days local days
        from live tickets. Tickets outlive the aggregate, so this window is always
        fully backed by live data — no need to rescan the whole retention window."""
        tz = _tz(self.tz_offset)
        start_local = (now.astimezone(tz) - timedelta(days=self.stats_days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        since = start_local.astimezone(_tz(0)).isoformat()
        until = (now + timedelta(seconds=1)).isoformat()

        buckets: dict[tuple[int, str, str], list[float]] = defaultdict(list)
        for row in self.tickets.reaction_rows(since, until):
            reacted = _parse(row["first_response_at_utc"])
            secs = (reacted - _parse(row["created_at_utc"])).total_seconds()
            if secs < 0:
                continue
            day = reacted.astimezone(tz).date().isoformat()
            buckets[(int(row["cm_id"]), row["tournament"], day)].append(secs)

        for (cm_id, tournament, day), values in buckets.items():
            self.daily_stats.upsert(cm_id, tournament, day, round(sum(values) / len(values)), len(values))

    def strip_media(self, now: datetime) -> int:
        """Delete media files older than media_days and replace each attachment
        with a text placeholder so the conversation keeps a labelled trace."""
        cutoff = (now - timedelta(days=self.media_days)).isoformat()
        stripped = 0
        for msg in self.tickets.media_messages_before(cutoff):
            try:
                attachments = json.loads(msg["attachments_json"]) or []
            except (ValueError, TypeError):
                continue
            new_attachments = []
            media_ids: list[str] = []
            changed = False
            for att in attachments:
                mid = att.get("media_id") if isinstance(att, dict) else None
                if mid:
                    media_ids.append(mid)
                    new_attachments.append(_strip_attachment(att))
                    changed = True
                else:
                    new_attachments.append(att)
            if not changed:
                continue
            self.tickets.set_message_attachments(
                msg["id"], json.dumps(new_attachments, ensure_ascii=False)
            )
            if self.media_store is not None:
                for mid in media_ids:
                    self.media_store.delete(mid)
            stripped += len(media_ids)

        if stripped:
            logger.info("retention media strip", extra={"_files": stripped})
        return stripped

    def purge(self, now: datetime) -> dict:
        cutoff = (now - timedelta(days=self.ticket_days)).isoformat()
        ids = self.tickets.stale_ticket_ids(cutoff)
        media_ids = self.tickets.media_ids_for(ids)  # normally empty — already stripped
        deleted = self.tickets.delete_tickets(ids)
        if self.media_store is not None:
            for media_id in media_ids:
                self.media_store.delete(media_id)

        day_cutoff = (now.astimezone(_tz(self.tz_offset)).date() - timedelta(days=self.stats_days)).isoformat()
        stats_purged = self.daily_stats.purge_before(day_cutoff)

        if deleted or stats_purged:
            logger.info(
                "retention purge",
                extra={"_tickets": deleted, "_media": len(media_ids), "_stats_rows": stats_purged},
            )
        return {"tickets_deleted": deleted, "media_deleted": len(media_ids), "stats_purged": stats_purged}
