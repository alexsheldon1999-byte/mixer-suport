from __future__ import annotations

import re
from pathlib import Path

# file_unique_id is base64url — restrict to that so it is a safe file/URL segment.
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_SAFE_EXT = re.compile(r"^\.[A-Za-z0-9]{1,10}$")


class MediaStore:
    """Stores downloaded attachment bytes on the local disk, keyed by media id."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def safe_ext(ext: str) -> str:
        return ext.lower() if _SAFE_EXT.match(ext) else ""

    def save(self, media_id: str, ext: str, data: bytes) -> None:
        if not _SAFE_ID.match(media_id):
            raise ValueError(f"unsafe media id: {media_id!r}")
        (self.dir / f"{media_id}{self.safe_ext(ext)}").write_bytes(data)

    def find(self, media_id: str) -> Path | None:
        if not _SAFE_ID.match(media_id):
            return None
        for path in self.dir.glob(f"{media_id}.*"):
            if path.is_file():
                return path
        direct = self.dir / media_id
        return direct if direct.is_file() else None

    def delete(self, media_id: str) -> None:
        path = self.find(media_id)
        if path is not None:
            path.unlink(missing_ok=True)
