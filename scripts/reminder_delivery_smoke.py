#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from slugops.config import get_settings
from slugops.db import init_db
from slugops.notifications import create_reminder, due_reminders, mark_reminder_sent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke test SlugOps reminder delivery contract without sending Telegram.")
    parser.add_argument("--message", default="Reminder delivery smoke test")
    parser.add_argument("--user-id", default="default")
    parser.add_argument("--channel", default="telegram")
    parser.add_argument("--db-path")
    args = parser.parse_args(argv)

    settings = get_settings()
    db_path = Path(args.db_path) if args.db_path else settings.db_path
    init_db(db_path)

    send_at = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    created = create_reminder(
        message_text=args.message,
        send_at=send_at,
        user_id=args.user_id,
        channel=args.channel,
        reason="delivery_smoke",
        source_context={"smoke": True},
        db_path=db_path,
    )
    due_before = due_reminders(channel=args.channel, user_id=args.user_id, db_path=db_path)
    reminder_id = created["reminder"]["id"]
    matching = [reminder for reminder in due_before if reminder["id"] == reminder_id]
    if not matching:
        _emit({"ok": False, "error": "Created reminder was not returned by reminders_due.", "created": created, "due": due_before})
        return 1

    marked = mark_reminder_sent(reminder_id, db_path=db_path)
    due_after = due_reminders(channel=args.channel, user_id=args.user_id, db_path=db_path)
    if not marked["marked_sent"]:
        _emit({"ok": False, "error": "reminder_mark_sent did not mark the reminder.", "created": created, "marked": marked})
        return 1
    if any(reminder["id"] == reminder_id for reminder in due_after):
        _emit({"ok": False, "error": "Marked reminder is still due.", "created": created, "marked": marked, "due_after": due_after})
        return 1

    _emit(
        {
            "ok": True,
            "contract": "create_reminder -> reminders_due -> external send succeeds -> reminder_mark_sent",
            "created_id": reminder_id,
            "due_before_count": len(due_before),
            "due_after_count": len(due_after),
            "simulated_send": {"channel": args.channel, "message_text": matching[0]["message_text"]},
            "marked": marked,
        }
    )
    return 0


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
