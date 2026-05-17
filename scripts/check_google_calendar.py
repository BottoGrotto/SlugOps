#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from slugops.config import get_settings
from slugops.providers.calendar_provider import CALENDAR_EVENTS_SCOPE, TOKEN_REFRESH_SAVE_ERROR


SENSITIVE_KEYS = {"token", "refresh_token", "client_secret", "id_token"}
LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")


def main() -> int:
    _load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    parser = argparse.ArgumentParser(description="Diagnose SlugOps Google Calendar access without printing secrets.")
    parser.add_argument("--date", default="today")
    parser.add_argument("--api-check", action="store_true", help="Run a minimal Google Calendar events.list call.")
    args = parser.parse_args()

    settings = get_settings()
    token_path = Path(settings.google_token_file).expanduser()
    report: dict[str, Any] = {
        "calendar_provider": settings.calendar_provider,
        "token_path": str(token_path),
        "token_exists": token_path.exists(),
        "required_scope": CALENDAR_EVENTS_SCOPE,
    }

    if token_path.exists():
        try:
            payload = json.loads(token_path.read_text(encoding="utf-8"))
        except Exception as exc:
            report["token_json_valid"] = False
            report["token_error"] = f"{type(exc).__name__}: {exc}"
        else:
            report["token_json_valid"] = True
            report["token_keys"] = sorted(payload.keys())
            report["has_refresh_token"] = bool(payload.get("refresh_token"))
            report["expiry"] = payload.get("expiry")
            scopes = payload.get("scopes") or payload.get("scope")
            report["scopes"] = scopes
            report["has_required_scope"] = _has_required_scope(scopes)
            report["looks_like_client_secret_file"] = "installed" in payload or "web" in payload

    if args.api_check:
        try:
            events = _list_events(settings, _resolve_date(args.date))
            report["api_check"] = {
                "ok": True,
                "event_count": len(events),
                "first_event_keys": sorted(events[0].keys()) if events else [],
            }
        except Exception as exc:
            report["api_check"] = _safe_exception(exc)

    print(json.dumps(_redact(report), indent=2, sort_keys=True))
    return 0 if report.get("token_exists") else 2


def _has_required_scope(scopes: Any) -> bool:
    if isinstance(scopes, str):
        return CALENDAR_EVENTS_SCOPE in scopes.split()
    if isinstance(scopes, list):
        return CALENDAR_EVENTS_SCOPE in scopes
    return False


def _resolve_date(value: str) -> str:
    if value == "today":
        from datetime import date

        return date.today().isoformat()
    return value


def _list_events(settings, day: str) -> list[dict[str, Any]]:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    token_path = Path(settings.google_token_file).expanduser()
    credentials = Credentials.from_authorized_user_file(str(token_path), [CALENDAR_EVENTS_SCOPE])
    if not credentials.valid and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        try:
            token_path.write_text(credentials.to_json(), encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(TOKEN_REFRESH_SAVE_ERROR) from exc
    start = datetime.combine(date.fromisoformat(day), time.min, tzinfo=LOCAL_TIMEZONE)
    end = start + timedelta(days=1)
    service = build("calendar", "v3", credentials=credentials)
    payload = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=10,
            timeZone="America/Los_Angeles",
        )
        .execute()
    )
    return payload.get("items", [])


def _safe_exception(exc: Exception) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}
    status_code = getattr(getattr(exc, "resp", None), "status", None)
    if status_code is not None:
        result["status_code"] = status_code
    content = getattr(exc, "content", None)
    if content:
        try:
            payload = json.loads(content.decode("utf-8") if isinstance(content, bytes) else content)
        except Exception:
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error", {})
            result["google_error"] = {
                "code": error.get("code"),
                "status": error.get("status"),
                "message": error.get("message"),
                "reason": (error.get("errors") or [{}])[0].get("reason") if isinstance(error.get("errors"), list) else None,
            }
    return _redact(result)


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: ("<redacted>" if key in SENSITIVE_KEYS else _redact(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


if __name__ == "__main__":
    raise SystemExit(main())
