from __future__ import annotations

from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from slugops.config import Settings, get_settings
from slugops.db import log_tool
from slugops.providers.calendar_provider import get_calendar_provider
from slugops.tools.grounding import normalize_tool_status, utc_timestamp

LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")
REAL_CALENDAR_SOURCES = {"google"}
ALLOWED_RECURRENCE_FREQUENCIES = {"daily", "weekly", "monthly", "yearly"}


def get_calendar_events(date_text: str = "today", settings: Settings | None = None) -> list[dict[str, Any]]:
    return get_calendar_context(date_text, settings)["events"]


def get_calendar_context(date_text: str = "today", settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = _resolve_day(date_text)
    fetched_at = utc_timestamp()
    try:
        provider = get_calendar_provider(cfg)
        raw_events = provider.events(day)
    except Exception as exc:
        error = _safe_tool_error(exc, "Calendar lookup failed.")
        log_tool("calendar.get_calendar_events", {"date": day}, "calendar lookup failed", False, error, db_path=cfg.db_path)
        return _calendar_context(day, [], _unavailable_status(error, fetched_at))
    events = [event for event in raw_events if event.get("source") in REAL_CALENDAR_SOURCES]
    for event in events:
        event.setdefault("fetched_at", fetched_at)
        event["grounding"] = normalize_tool_status(event)
        event.setdefault("ok", event["grounding"]["ok"])
        event.setdefault("unavailable", event["grounding"]["unavailable"])
    if raw_events and not events:
        reason = _calendar_summary(raw_events)
        log_tool("calendar.get_calendar_events", {"date": day}, reason, False, reason, db_path=cfg.db_path)
        return _calendar_context(day, [], _unavailable_status(reason, fetched_at))
    grounding = normalize_tool_status(events, source="google", fetched_at=fetched_at)
    summary = _calendar_summary(events)
    log_tool("calendar.get_calendar_events", {"date": day}, summary, True, db_path=cfg.db_path)
    return _calendar_context(day, events, grounding)


def get_free_blocks(
    date_text: str = "today",
    settings: Settings | None = None,
    events: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    day = _resolve_day(date_text)
    if events is None:
        context = get_calendar_context(day, settings)
        if context["grounding"]["unavailable"]:
            return []
        calendar_events = context["events"]
    else:
        calendar_events = events
    return calculate_free_blocks(calendar_events, day)


def calculate_free_blocks(
    events: list[dict[str, Any]],
    day: str,
    start_time: str = "08:00",
    end_time: str = "22:00",
) -> list[dict[str, Any]]:
    if _calendar_unavailable(events):
        return []
    window_start = _combine_day_time(day, start_time)
    window_end = _combine_day_time(day, end_time)
    busy = sorted(
        (
            (max(start, window_start), min(end, window_end))
            for start, end in (_event_bounds(event) for event in events)
            if start is not None and end is not None and end > window_start and start < window_end
        ),
        key=lambda block: block[0],
    )

    free_blocks: list[dict[str, Any]] = []
    cursor = window_start
    for start, end in busy:
        if start > cursor:
            free_blocks.append(_free_block(cursor, start))
        if end > cursor:
            cursor = end
    if cursor < window_end:
        free_blocks.append(_free_block(cursor, window_end))
    return free_blocks


def summarize_calendar(date_text: str = "today", settings: Settings | None = None) -> str:
    events = get_calendar_events(date_text, settings)
    if not events:
        return "No calendar events found."
    return "; ".join(f"{event['title']} at {event['start']}" for event in events)


def create_calendar_event(
    title: str,
    start_time: str,
    end_time: str,
    location: str | None = None,
    confirmed: bool = False,
    recurrence: str | None = None,
    recurrence_count: int | None = None,
    recurrence_until: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    if not confirmed:
        return {"created": False, "needs_confirmation": True, "message": "Calendar writes require explicit confirmation."}
    validation_error = _validate_calendar_event_input(title, start_time, end_time)
    if validation_error:
        return {
            "created": False,
            "needs_confirmation": False,
            "message": "Calendar event was not created.",
            "error": validation_error,
        }
    try:
        recurrence_rule = _build_recurrence_rule(recurrence, recurrence_count, recurrence_until)
    except ValueError as exc:
        return {
            "created": False,
            "needs_confirmation": False,
            "message": "Calendar event was not created.",
            "error": str(exc),
        }
    cfg = settings or get_settings()
    provider = get_calendar_provider(cfg)
    duplicate_check = _find_duplicate_calendar_event(
        provider,
        title=title,
        start_time=start_time,
        end_time=end_time,
    )
    if duplicate_check["unavailable"]:
        error = duplicate_check["reason"]
        log_tool(
            "calendar.create_event",
            {"title": title, "start": start_time, "end": end_time, "location": location, "recurrence": recurrence_rule},
            "Calendar event was not created.",
            False,
            error,
            db_path=cfg.db_path,
        )
        return {
            "created": False,
            "needs_confirmation": False,
            "message": "Calendar event was not created because SlugOps could not check for duplicate calendar events.",
            "error": error,
        }
    if duplicate_check["event"] is not None:
        event = duplicate_check["event"]
        log_tool(
            "calendar.create_event",
            {"title": title, "start": start_time, "end": end_time, "location": location, "recurrence": recurrence_rule},
            "Skipped duplicate calendar event",
            True,
            db_path=cfg.db_path,
        )
        return {
            "created": False,
            "duplicate": True,
            "needs_confirmation": False,
            "message": "Calendar event was not created because a matching event already exists.",
            "existing_event": event,
        }
    try:
        event = provider.create_event(title, start_time, end_time, location, recurrence_rule=recurrence_rule)
    except Exception as exc:
        message = "Calendar event was not created."
        error = _safe_tool_error(exc, "Calendar event creation failed.")
        log_tool(
            "calendar.create_event",
            {"title": title, "start": start_time, "end": end_time, "location": location, "recurrence": recurrence_rule},
            message,
            False,
            error,
            db_path=cfg.db_path,
        )
        return {"created": False, "needs_confirmation": False, "message": message, "error": error}
    log_tool(
        "calendar.create_event",
        {"title": title, "start": start_time, "end": end_time, "location": location, "recurrence": recurrence_rule},
        "Created calendar event",
        True,
        db_path=cfg.db_path,
    )
    return {"created": True, "event": event}


def _find_duplicate_calendar_event(
    provider: Any,
    title: str,
    start_time: str,
    end_time: str,
) -> dict[str, Any]:
    start = _parse_timed_event_value(start_time)
    end = _parse_timed_event_value(end_time)
    if start is None or end is None:
        return {"event": None, "unavailable": False, "reason": None}
    try:
        raw_events = provider.events(start.date().isoformat())
    except Exception as exc:
        return {"event": None, "unavailable": True, "reason": _safe_tool_error(exc, "Calendar duplicate check failed.")}
    events = [event for event in raw_events if event.get("source") in REAL_CALENDAR_SOURCES]
    if raw_events and not events:
        return {"event": None, "unavailable": True, "reason": _calendar_unavailable_reason(raw_events)}
    normalized_title = _normalize_match_text(title)
    for event in events:
        event_start, event_end = _event_bounds(event)
        if event_start is None or event_end is None:
            continue
        if _normalize_match_text(event.get("title")) != normalized_title:
            continue
        if event_start < end and event_end > start:
            return {"event": event, "unavailable": False, "reason": None}
    return {"event": None, "unavailable": False, "reason": None}


def _validate_calendar_event_input(title: str, start_time: str, end_time: str) -> str | None:
    if not title.strip():
        return "Calendar event title is required."
    start = _parse_timed_event_value(start_time)
    end = _parse_timed_event_value(end_time)
    if start is None or end is None:
        return "Calendar event start and end must be ISO datetime values."
    if end <= start:
        return "Calendar event end must be after start."
    return None


def _build_recurrence_rule(recurrence: str | None, count: int | None, until: str | None) -> str | None:
    if recurrence is None:
        if count is not None or until is not None:
            raise ValueError("recurrence_count and recurrence_until require a recurrence frequency or RRULE.")
        return None
    value = recurrence.strip()
    if not value:
        return None
    if value.upper().startswith("RRULE:"):
        rule = value.upper()
    else:
        frequency = value.lower()
        if frequency not in ALLOWED_RECURRENCE_FREQUENCIES:
            raise ValueError("recurrence must be daily, weekly, monthly, yearly, or an RRULE.")
        rule = f"RRULE:FREQ={frequency.upper()}"
    if count is not None:
        if not isinstance(count, int) or isinstance(count, bool) or count < 1 or count > 520:
            raise ValueError("recurrence_count must be an integer between 1 and 520.")
        rule += f";COUNT={count}"
    if until is not None:
        if count is not None:
            raise ValueError("Use either recurrence_count or recurrence_until, not both.")
        parsed_until = date.fromisoformat(until)
        rule += f";UNTIL={parsed_until.strftime('%Y%m%d')}T235959Z"
    return rule


def _calendar_summary(events: list[dict[str, Any]]) -> str:
    if not events:
        return "Returned 0 events"
    unavailable_reasons = [event.get("reason") for event in events if str(event.get("source", "")).endswith("unavailable")]
    if unavailable_reasons:
        return f"Calendar unavailable: {unavailable_reasons[0]}"
    return f"Returned {len(events)} events"


def _calendar_unavailable_reason(events: list[dict[str, Any]]) -> str:
    for event in events:
        if str(event.get("source", "")).endswith("unavailable") and event.get("reason"):
            return str(event["reason"])
    return _calendar_summary(events)


def _calendar_context(day: str, events: list[dict[str, Any]], grounding: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": day,
        "events": events,
        "grounding": grounding,
        "source": grounding.get("source"),
        "unavailable": grounding.get("unavailable", False),
        "ok": grounding.get("ok", True),
        "answer_constraints": [
            "calendar.events contains only real Google Calendar events.",
            "If calendar grounding is unavailable, do not infer events or free blocks.",
            "Saved daily-plan prose is not calendar truth.",
        ],
    }


def _unavailable_status(reason: str, fetched_at: str) -> dict[str, Any]:
    return normalize_tool_status({"source": "unavailable", "reason": reason, "fetched_at": fetched_at})


def _safe_tool_error(exc: Exception, fallback: str) -> str:
    message = str(exc)
    allowed_prefixes = (
        "Google Calendar writes are not implemented",
        "Google Calendar token file not found.",
        "Google Calendar token is invalid",
        "Google Calendar token refreshed",
        "Google Calendar dependencies missing.",
    )
    if any(message.startswith(prefix) for prefix in allowed_prefixes):
        return message
    return fallback


def _resolve_day(date_text: str) -> str:
    return datetime.now(LOCAL_TIMEZONE).date().isoformat() if date_text == "today" else date_text


def _calendar_unavailable(events: list[dict[str, Any]]) -> bool:
    return bool(events) and all(str(event.get("source", "")).endswith("unavailable") for event in events)


def _normalize_match_text(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _combine_day_time(day: str, time_text: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time.fromisoformat(time_text))


def _event_bounds(event: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start = _parse_timed_event_value(event.get("start"))
    end = _parse_timed_event_value(event.get("end"))
    if start is None or end is None or end <= start:
        return None, None
    return start, end


def _parse_timed_event_value(value: Any) -> datetime | None:
    if not isinstance(value, str) or "T" not in value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        return parsed.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
    return parsed.replace(tzinfo=None)


def _free_block(start: datetime, end: datetime) -> dict[str, Any]:
    return {
        "start": start.strftime("%H:%M"),
        "end": end.strftime("%H:%M"),
        "label": "open block",
    }
