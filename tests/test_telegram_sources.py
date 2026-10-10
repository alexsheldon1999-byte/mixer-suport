"""Source classifier — built from real updates captured off the test bot
(scripts/inspect_updates.py)."""
from app.channels.telegram import parse_update
from app.services.sources import BOT_DM, CHANNEL_COMMENT, CHANNEL_DIRECT


def _upd(message):
    return {"update_id": 1, "message": message}


def test_channel_comment_from_discussion_group():
    msg = parse_update(
        _upd({
            "message_id": 10, "date": 1690000000,
            "chat": {"id": -1004343238514, "type": "supergroup", "title": "тест супер канал Chat"},
            "from": {"id": 1014683786, "username": "Alexsheldon", "first_name": "Alex", "is_bot": False},
            "text": "коммент-тест",
        }),
        tournament="mixer_cup",
    )
    assert msg.source == CHANNEL_COMMENT
    assert msg.tournament == "mixer_cup"
    assert msg.external_user_id == "1014683786"
    # reply goes back as a reply into the same comment thread
    assert msg.conversation_ref == {"chat_id": -1004343238514, "reply_to_message_id": 10}


def test_channel_direct_uses_topic_thread():
    msg = parse_update(_upd({
        "message_id": 11, "date": 1690000000,
        "chat": {"id": -2074475605639, "type": "supergroup", "title": "тест супер канал"},
        "from": {"id": 5589058446, "username": "EstriperZac", "first_name": "EstriperZac", "is_bot": False},
        "text": "директ-тест",
        "direct_messages_topic": {"topic_id": 5589058446, "user": {"id": 5589058446, "is_bot": False}},
    }))
    assert msg.source == CHANNEL_DIRECT
    assert msg.external_user_id == "5589058446"
    # reply goes into the user's Direct Messages topic (verified live: the send
    # param is direct_messages_topic_id, not message_thread_id)
    assert msg.conversation_ref == {"chat_id": -2074475605639, "direct_messages_topic_id": 5589058446}


def test_private_chat_is_bot_dm():
    msg = parse_update(_upd({
        "message_id": 12, "date": 1690000000,
        "chat": {"id": 777, "type": "private"},
        "from": {"id": 777, "username": "u", "first_name": "U", "is_bot": False},
        "text": "личка-тест",
    }))
    assert msg.source == BOT_DM
    assert msg.conversation_ref == {"chat_id": 777}


def test_service_message_ignored():
    # the anonymous service message captured in the Direct Messages chat
    assert parse_update(_upd({
        "message_id": 13, "date": 1690000000,
        "chat": {"id": -2074475605639, "type": "supergroup", "title": "тест супер канал"},
        "from": {"id": 1087968824, "username": "GroupAnonymousBot", "is_bot": True},
        "sender_chat": {"id": -2074475605639, "type": "supergroup", "is_direct_messages": True},
        "supergroup_chat_created": True,
    })) is None


def test_channel_autoforward_is_not_a_comment():
    # the channel's own post auto-forwarded into the discussion group
    assert parse_update(_upd({
        "message_id": 14, "date": 1690000000,
        "chat": {"id": -1004343238514, "type": "supergroup"},
        "from": {"id": 111, "first_name": "X", "is_bot": False},
        "is_automatic_forward": True,
        "sender_chat": {"id": -1009999, "type": "channel"},
        "text": "post body",
    })) is None
