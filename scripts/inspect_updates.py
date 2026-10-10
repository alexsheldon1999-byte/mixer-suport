"""Diagnostic: dump the shape of a Telegram bot's incoming updates.

Used to design the multi-source classifier (channel comments vs channel Direct
Messages vs private bot chat). Reveals chat ids/types and the key flags that tell
the sources apart.

    TELEGRAM_INSPECT_TOKEN=123:abc python scripts/inspect_updates.py

Send a test message from each source, then run this to see how each appears.
Reads offset from nowhere and does NOT confirm updates by default, so re-running
shows the same batch — pass 'consume' as arg to advance past them.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"


def call(token: str, method: str, **params):
    url = API.format(token=token, method=method)
    data = json.dumps(params).encode() if params else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def summarize(update: dict) -> dict:
    """Pull out the fields that distinguish the sources."""
    kind = next((k for k in ("message", "channel_post", "edited_message", "business_message") if k in update), None)
    msg = update.get(kind or "", {}) if kind else {}
    chat = msg.get("chat", {})
    reply = msg.get("reply_to_message", {})
    out = {
        "update_id": update.get("update_id"),
        "update_kind": kind or list(update.keys()),
        "chat": {"id": chat.get("id"), "type": chat.get("type"), "title": chat.get("title")},
        "from": {"id": (msg.get("from") or {}).get("id"), "username": (msg.get("from") or {}).get("username")},
        "text": (msg.get("text") or msg.get("caption") or "")[:60],
    }
    # Flags that identify the source:
    for flag in ("is_automatic_forward", "message_thread_id", "is_topic_message"):
        if flag in msg:
            out[flag] = msg[flag]
    if msg.get("sender_chat"):
        out["sender_chat"] = {"id": msg["sender_chat"].get("id"), "type": msg["sender_chat"].get("type")}
    if reply:
        out["reply_to"] = {
            "from_chat": (reply.get("sender_chat") or {}).get("id"),
            "is_automatic_forward": reply.get("is_automatic_forward"),
        }
    # Channel Direct Messages markers (newer API) — surface anything that looks relevant.
    for key in msg:
        if "direct" in key.lower() or "boost" in key.lower():
            out[key] = msg[key]
    return out


def main() -> int:
    token = os.environ.get("TELEGRAM_INSPECT_TOKEN")
    if not token:
        print("set TELEGRAM_INSPECT_TOKEN")
        return 1
    consume = len(sys.argv) > 1 and sys.argv[1] == "consume"

    me = call(token, "getMe").get("result", {})
    print(f"bot: @{me.get('username')} (id {me.get('id')})")
    call(token, "deleteWebhook")  # ensure long polling is possible

    resp = call(token, "getUpdates", timeout=2)
    updates = resp.get("result", [])
    print(f"updates: {len(updates)}\n")
    for u in updates:
        print(json.dumps(summarize(u), ensure_ascii=False, indent=2))
        print("-" * 40)

    if consume and updates:
        last = updates[-1]["update_id"]
        call(token, "getUpdates", offset=last + 1, timeout=1)
        print(f"consumed through update_id {last}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
