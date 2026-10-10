import pytest

from app.channels.telegram import _extract_attachments, parse_update
from app.storage.media import MediaStore


def _private(**over):
    message = {
        "message_id": 1,
        "date": 1_700_000_000,
        "chat": {"id": 555, "type": "private"},
        "from": {"id": 42, "is_bot": False, "first_name": "Ann"},
    }
    message.update(over)
    return {"update_id": 1, "message": message}


def test_extract_photo_takes_largest_size():
    msg = {"photo": [{"file_id": "small", "file_unique_id": "us", "width": 90},
                     {"file_id": "big", "file_unique_id": "ub", "width": 1280}]}
    atts = _extract_attachments(msg)
    assert atts == [{"type": "photo", "file_id": "big", "file_unique_id": "ub",
                     "width": 1280, "height": None, "file_size": None}]


def test_extract_voice_with_metadata():
    atts = _extract_attachments({"voice": {"file_id": "v1", "file_unique_id": "u1", "duration": 5, "mime_type": "audio/ogg"}})
    assert atts[0]["type"] == "voice"
    assert atts[0]["file_id"] == "v1"
    assert atts[0]["duration"] == 5
    assert atts[0]["mime_type"] == "audio/ogg"


def test_gif_prefers_animation_over_document():
    atts = _extract_attachments({
        "animation": {"file_id": "a", "file_unique_id": "ua"},
        "document": {"file_id": "d", "file_unique_id": "ud"},
    })
    assert [a["type"] for a in atts] == ["animation"]


def test_parse_update_attaches_photo():
    msg = parse_update(_private(photo=[{"file_id": "p", "file_unique_id": "up", "width": 100}]))
    assert msg is not None
    assert msg.text is None
    assert msg.attachments[0]["type"] == "photo"
    assert msg.attachments[0]["file_id"] == "p"


def test_media_store_save_and_find(tmp_path):
    store = MediaStore(tmp_path / "m")
    store.save("abc123", ".jpg", b"bytes")
    found = store.find("abc123")
    assert found is not None and found.read_bytes() == b"bytes"


def test_media_store_rejects_unsafe_id(tmp_path):
    store = MediaStore(tmp_path / "m")
    with pytest.raises(ValueError):
        store.save("../evil", ".jpg", b"x")
    assert store.find("../../etc/passwd") is None


def test_media_store_sanitizes_extension(tmp_path):
    store = MediaStore(tmp_path / "m")
    store.save("id1", ".jpg/../x", b"data")  # bad ext dropped
    found = store.find("id1")
    assert found is not None and found.name == "id1"
