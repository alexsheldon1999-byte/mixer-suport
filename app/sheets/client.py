from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
_ROW_RE = re.compile(r"![A-Z]+(\d+)")

_GREEN = {"red": 0.29, "green": 0.73, "blue": 0.40}   # actual source cell
_RED = {"red": 0.86, "green": 0.30, "blue": 0.26}     # other source cell
_TELEGRAM_COL = 2  # 0-based: КМ, Код, [Telegram], Discord, ...
_DISCORD_COL = 3


def _row_from_range(a1_range: str) -> int | None:
    """'Tickets!A5:H5' -> 5."""
    match = _ROW_RE.search(a1_range or "")
    return int(match.group(1)) if match else None


class GoogleSheetsClient:
    """Minimal Google Sheets wrapper: ensure header, append a row, update a row."""

    def __init__(
        self,
        spreadsheet_id: str,
        sheet_name: str,
        credentials_json: str | None = None,
        credentials_path: Path | None = None,
    ) -> None:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build

        if credentials_json:
            creds = Credentials.from_service_account_info(json.loads(credentials_json), scopes=_SCOPES)
        elif credentials_path:
            creds = Credentials.from_service_account_file(str(credentials_path), scopes=_SCOPES)
        else:
            raise ValueError("google credentials (json or path) are required")

        self.spreadsheet_id = spreadsheet_id
        self.sheet = sheet_name
        self._sheets = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()
        self._values = self._sheets.values()
        self._sheet_id = self._resolve_sheet_id(sheet_name)

    def _resolve_sheet_id(self, sheet_name: str) -> int:
        meta = self._sheets.get(
            spreadsheetId=self.spreadsheet_id, fields="sheets.properties(sheetId,title)"
        ).execute()
        for sheet in meta.get("sheets", []):
            props = sheet.get("properties", {})
            if props.get("title") == sheet_name:
                return int(props.get("sheetId", 0))
        return 0

    def ensure_header(self, header: list[str]) -> None:
        # Rewrite the header when it is missing OR differs (e.g. a new column was
        # added in a release) so existing sheets pick up schema changes.
        resp = self._values.get(spreadsheetId=self.spreadsheet_id, range=f"{self.sheet}!1:1").execute()
        current = (resp.get("values") or [[]])[0]
        if current[: len(header)] != header:
            self._values.update(
                spreadsheetId=self.spreadsheet_id,
                range=f"{self.sheet}!A1",
                valueInputOption="RAW",
                body={"values": [header]},
            ).execute()

    def append_row(self, values: list[Any]) -> int | None:
        resp = self._values.append(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet}!A:A",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [values]},
        ).execute()
        return _row_from_range((resp.get("updates") or {}).get("updatedRange", ""))

    def update_row(self, row: int, values: list[Any]) -> None:
        self._values.update(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet}!A{row}",
            valueInputOption="USER_ENTERED",
            body={"values": [values]},
        ).execute()

    def color_source(self, row: int, platform: str) -> None:
        """Green cell for the ticket's source, red for the other source."""
        telegram_green = platform == "telegram"

        def _cell(col: int, green: bool) -> dict:
            return {
                "repeatCell": {
                    "range": {
                        "sheetId": self._sheet_id,
                        "startRowIndex": row - 1, "endRowIndex": row,
                        "startColumnIndex": col, "endColumnIndex": col + 1,
                    },
                    "cell": {"userEnteredFormat": {"backgroundColor": _GREEN if green else _RED}},
                    "fields": "userEnteredFormat.backgroundColor",
                }
            }

        self._sheets.batchUpdate(
            spreadsheetId=self.spreadsheet_id,
            body={"requests": [_cell(_TELEGRAM_COL, telegram_green), _cell(_DISCORD_COL, not telegram_green)]},
        ).execute()
