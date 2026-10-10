from app.channels.telegram import parse_update


def _private_message(**over):
    message = {
        "message_id": 100,
        "date": 1_700_000_000,
        "chat": {"id": 555, "type": "private"},
        "from": {"id": 42, "is_bot": False, "first_name": "Ann", "username": "ann"},
        "text": "hello",
    }
    message.update(over)
    return {"update_id": 1, "message": message}


def test_parses_private_user_message():
    msg = parse_update(_private_message())
    assert msg is not None
    assert msg.platform == "telegram"
    assert msg.source == "bot_dm"
    assert msg.external_user_id == "42"
    assert msg.external_username == "ann"
    assert msg.display_name == "Ann"
    assert msg.conversation_ref == {"chat_id": 555}
    assert msg.text == "hello"
    assert msg.external_message_id == "100"
    assert msg.dedup_key == "telegram:42:100"


def test_supergroup_message_is_a_channel_comment():
    # non-private chats are now ingested as channel comments (see test_telegram_sources)
    upd = _private_message()
    upd["message"]["chat"]["type"] = "supergroup"
    msg = parse_update(upd)
    assert msg is not None and msg.source == "channel_comment"
    assert msg.conversation_ref == {"chat_id": 555, "reply_to_message_id": 100}


def test_ignores_bot_sender():
    upd = _private_message()
    upd["message"]["from"]["is_bot"] = True
    assert parse_update(upd) is None


def test_ignores_edited_message():
    upd = _private_message()
    upd["edited_message"] = upd.pop("message")
    assert parse_update(upd) is None


def test_ignores_empty_message():
    upd = _private_message()
    del upd["message"]["text"]
    assert parse_update(upd) is None


def test_accepts_media_only_message():
    upd = _private_message()
    del upd["message"]["text"]
    upd["message"]["photo"] = [{"file_id": "x", "file_unique_id": "ux"}]
    msg = parse_update(upd)
    assert msg is not None
    assert msg.text is None
    assert msg.attachments[0]["type"] == "photo"
    assert msg.attachments[0]["file_id"] == "x"
