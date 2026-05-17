#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from slugops.config import get_settings
from slugops.db import init_db
from slugops.notifications import due_reminders, mark_reminder_sent


DEFAULT_OPENCLAW_CONFIG = Path.home() / ".openclaw" / "openclaw.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send due SlugOps reminders through Telegram.")
    parser.add_argument("--once", action="store_true", help="Poll once and exit. This is the normal systemd timer mode.")
    parser.add_argument("--dry-run", action="store_true", help="Do not send or mark reminders; print what would be sent.")
    parser.add_argument("--channel", default="telegram")
    parser.add_argument("--user-id")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--db-path")
    parser.add_argument("--openclaw-config", default=str(DEFAULT_OPENCLAW_CONFIG))
    args = parser.parse_args(argv)

    settings = get_settings()
    db_path = Path(args.db_path) if args.db_path else settings.db_path
    init_db(db_path)

    try:
        telegram = _telegram_config(Path(args.openclaw_config))
    except Exception as exc:
        _emit({"ok": False, "sent": 0, "error": str(exc)})
        return 2

    reminders = due_reminders(channel=args.channel, user_id=args.user_id, db_path=db_path)[: args.limit]
    results = []
    sent = 0
    for reminder in reminders:
        item: dict[str, Any] = {
            "id": reminder["id"],
            "channel": reminder["channel"],
            "send_at": reminder["send_at"],
            "message_text": reminder["message_text"],
        }
        if args.dry_run:
            item["dry_run"] = True
            item["would_send"] = True
            results.append(item)
            continue
        try:
            send_result = _send_telegram_message(
                bot_token=telegram["bot_token"],
                chat_id=telegram["chat_id"],
                text=reminder["message_text"],
            )
        except Exception as exc:
            item["sent"] = False
            item["error"] = _safe_error(exc)
            results.append(item)
            continue
        marked = mark_reminder_sent(reminder["id"], db_path=db_path)
        item["sent"] = True
        item["telegram_message_id"] = send_result.get("message_id")
        item["marked"] = marked
        results.append(item)
        sent += 1

    _emit({"ok": True, "due": len(reminders), "sent": sent, "dry_run": args.dry_run, "results": results})
    return 0


def _telegram_config(config_path: Path) -> dict[str, str]:
    bot_token = os.getenv("SLUGOPS_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("SLUGOPS_TELEGRAM_CHAT_ID", "").strip()
    if bot_token and chat_id:
        return {"bot_token": bot_token, "chat_id": chat_id}
    config = _read_openclaw_config(config_path)
    if not bot_token:
        bot_token = str(config.get("channels", {}).get("telegram", {}).get("botToken") or "").strip()
    if not chat_id:
        chat_id = _first_telegram_owner(config)
    missing = []
    if not bot_token:
        missing.append("SLUGOPS_TELEGRAM_BOT_TOKEN or channels.telegram.botToken")
    if not chat_id:
        missing.append("SLUGOPS_TELEGRAM_CHAT_ID or commands.ownerAllowFrom telegram entry")
    if missing:
        raise RuntimeError("Missing Telegram delivery config: " + ", ".join(missing))
    return {"bot_token": bot_token, "chat_id": chat_id}


def _read_openclaw_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _first_telegram_owner(config: dict[str, Any]) -> str:
    for entry in config.get("commands", {}).get("ownerAllowFrom", []):
        if isinstance(entry, str) and entry.startswith("telegram:"):
            return entry.split(":", 1)[1].strip()
    return ""


def _send_telegram_message(bot_token: str, chat_id: str, text: str) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError("Telegram sendMessage returned ok=false.")
    result = data.get("result") or {}
    return {"message_id": result.get("message_id")}


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"Telegram HTTP error {exc.code}."
    if isinstance(exc, urllib.error.URLError):
        return "Telegram network error."
    text = str(exc)
    return text if "bot" not in text.lower() and len(text) < 160 else exc.__class__.__name__


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
