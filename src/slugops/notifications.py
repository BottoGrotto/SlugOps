from __future__ import annotations

import json
import re
from hashlib import sha256
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import get_settings
from .daily_plan import DailyPlanStore, today_text
from .db import connect, json_dumps, log_tool, utc_now

LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")
BUS_REMINDER_REASON = "bus_departure"


@dataclass(frozen=True)
class BusCommitment:
    route: str
    boarding_stop: str
    departure: datetime
    leave_time: datetime
    confidence: str
    source_key: str
    source_context: dict[str, Any]


def plan_bus_notifications(
    date: str = "today",
    user_id: str = "default",
    channel: str = "telegram",
    now: str | None = None,
    cancel_stale: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    cfg = get_settings()
    path = Path(db_path or cfg.db_path)
    plan_date = today_text() if date == "today" else date
    current_time = _parse_datetime(now) if now else datetime.now()
    plan = DailyPlanStore(path).get_daily_plan(plan_date)
    if not plan:
        result = {"planned": False, "date": plan_date, "created_or_updated": 0, "reminders": [], "reason": "No saved daily plan."}
        log_tool("notifications.plan_bus_notifications", {"date": plan_date, "user_id": user_id, "channel": channel}, json_dumps(result), True, db_path=path)
        return result

    commitments = _extract_bus_commitments(plan, current_time)
    reminders = _build_reminders(commitments, user_id, channel, plan_date, current_time)
    source_keys = {reminder["source_key"] for reminder in reminders}
    with connect(path) as conn:
        if source_keys and cancel_stale:
            placeholders = ",".join("?" for _ in source_keys)
            conn.execute(
                f"""
                UPDATE scheduled_messages
                SET cancelled_at = ?, updated_at = ?
                WHERE user_id = ?
                  AND channel = ?
                  AND plan_date = ?
                  AND sent_at IS NULL
                  AND cancelled_at IS NULL
                  AND reason = 'bus_departure'
                  AND source_key NOT IN ({placeholders})
                """,
                (utc_now(), utc_now(), user_id, channel, plan_date, *source_keys),
            )
        elif cancel_stale:
            conn.execute(
                """
                UPDATE scheduled_messages
                SET cancelled_at = ?, updated_at = ?
                WHERE user_id = ?
                  AND channel = ?
                  AND plan_date = ?
                  AND sent_at IS NULL
                  AND cancelled_at IS NULL
                  AND reason = 'bus_departure'
                """,
                (utc_now(), utc_now(), user_id, channel, plan_date),
            )
        for reminder in reminders:
            _upsert_reminder(conn, reminder)

    result = {
        "planned": bool(reminders),
        "date": plan_date,
        "created_or_updated": len(reminders),
        "reminders": [_public_message(row) for row in reminders],
    }
    log_tool("notifications.plan_bus_notifications", {"date": plan_date, "user_id": user_id, "channel": channel, "cancel_stale": cancel_stale}, f"planned={result['planned']} reminders={result['created_or_updated']}", True, db_path=path)
    return result


def due_bus_notifications(
    now: str | None = None,
    channel: str = "telegram",
    user_id: str | None = None,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    return _due_notifications(now=now, channel=channel, user_id=user_id, reason=BUS_REMINDER_REASON, db_path=db_path)


def _due_notifications(
    now: str | None = None,
    channel: str = "telegram",
    user_id: str | None = None,
    reason: str | None = None,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    path = Path(db_path or get_settings().db_path)
    current_time = (_parse_datetime(now) if now else datetime.now()).isoformat(timespec="seconds")
    params: list[Any] = [channel, current_time]
    user_filter = ""
    if user_id:
        user_filter = "AND user_id = ?"
        params.append(user_id)
    reason_filter = ""
    if reason:
        reason_filter = "AND reason = ?"
        params.append(reason)
    with connect(path) as conn:
        rows = conn.execute(
            f"""
            SELECT *
            FROM scheduled_messages
            WHERE channel = ?
              AND send_at <= ?
              AND sent_at IS NULL
              AND cancelled_at IS NULL
              {user_filter}
              {reason_filter}
            ORDER BY send_at, id
            """,
            params,
        ).fetchall()
    return [_public_message(dict(row)) for row in rows]


def mark_bus_notification_sent(message_id: int, db_path: Path | None = None) -> dict[str, Any]:
    return _mark_notification_sent(message_id, reason=BUS_REMINDER_REASON, db_path=db_path)


def _mark_notification_sent(message_id: int, reason: str | None = None, db_path: Path | None = None) -> dict[str, Any]:
    path = Path(db_path or get_settings().db_path)
    sent_at = utc_now()
    reason_filter = ""
    params: list[Any] = [sent_at, sent_at, message_id]
    if reason:
        reason_filter = "AND reason = ?"
        params.append(reason)
    with connect(path) as conn:
        cursor = conn.execute(
            f"""
            UPDATE scheduled_messages
            SET sent_at = ?, updated_at = ?
            WHERE id = ? AND cancelled_at IS NULL AND sent_at IS NULL
              {reason_filter}
            """,
            params,
        )
    return {"marked_sent": cursor.rowcount > 0, "id": message_id, "sent_at": sent_at if cursor.rowcount else None}


def create_reminder(
    message_text: str,
    send_at: str,
    user_id: str = "default",
    channel: str = "telegram",
    reason: str = "custom_reminder",
    source_context: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    text = _format_reminder_message(message_text)
    if not text:
        raise ValueError("create_reminder requires non-empty message_text.")
    delivery_time = _parse_datetime(send_at).isoformat(timespec="seconds")
    source = {
        "kind": "custom_reminder",
        "requested_message": text,
        **(source_context or {}),
    }
    source_key = _custom_source_key(user_id, channel, delivery_time, text)
    row = {
        "user_id": user_id,
        "channel": channel,
        "source_key": source_key,
        "plan_date": delivery_time[:10],
        "send_at": delivery_time,
        "reason": reason,
        "message_text": text,
        "source_context_json": json_dumps(source),
    }
    path = Path(db_path or get_settings().db_path)
    with connect(path) as conn:
        _upsert_reminder(conn, row)
        saved = conn.execute(
            "SELECT * FROM scheduled_messages WHERE user_id = ? AND channel = ? AND source_key = ?",
            (user_id, channel, source_key),
        ).fetchone()
    result = {"created": True, "reminder": _public_message(dict(saved))}
    log_tool("notifications.create_reminder", {"send_at": send_at, "user_id": user_id, "channel": channel}, f"created reminder id={result['reminder'].get('id')}", True, db_path=path)
    return result


def due_reminders(
    now: str | None = None,
    channel: str = "telegram",
    user_id: str | None = None,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    return _due_notifications(now=now, channel=channel, user_id=user_id, db_path=db_path)


def mark_reminder_sent(message_id: int, db_path: Path | None = None) -> dict[str, Any]:
    return _mark_notification_sent(message_id, db_path=db_path)


def _extract_bus_commitments(plan: dict[str, Any], now: datetime) -> list[BusCommitment]:
    context = plan.get("context", {})
    commitments: list[BusCommitment] = []
    for payload in _walk_dicts(context):
        if isinstance(payload.get("options"), list) and payload["options"]:
            option = payload["options"][0]
            commitment = _commitment_from_trip_option(option, now)
            if commitment:
                commitments.append(commitment)
        if isinstance(payload.get("next_buses"), list) and payload["next_buses"]:
            resolved_stop = payload.get("resolved_stop", {})
            bus = payload["next_buses"][0]
            commitment = _commitment_from_next_bus(bus, resolved_stop, now)
            if commitment:
                commitments.append(commitment)
    if commitments:
        return _dedupe_commitments(commitments)
    return _dedupe_commitments(_commitments_from_plan_text(plan.get("plan_text") or "", now))


def _commitment_from_trip_option(option: dict[str, Any], now: datetime) -> BusCommitment | None:
    departure_text = option.get("departure")
    if not departure_text:
        return None
    departure = _parse_datetime(departure_text)
    walking_buffer = int(option.get("walking_buffer_minutes") or 8)
    route = str(option.get("route") or option.get("route_id") or "bus")
    boarding_stop = str(option.get("boarding_stop", {}).get("name") or "the stop")
    source_key = f"trip:{option.get('trip_id') or route}:{route}:{boarding_stop}:{departure.isoformat()}"
    return BusCommitment(
        route=route,
        boarding_stop=boarding_stop,
        departure=departure,
        leave_time=departure - timedelta(minutes=walking_buffer),
        confidence=str(option.get("confidence") or "scheduled"),
        source_key=source_key,
        source_context=option,
    )


def _commitment_from_next_bus(bus: dict[str, Any], resolved_stop: dict[str, Any], now: datetime) -> BusCommitment | None:
    departure_text = bus.get("departure")
    if not departure_text:
        return None
    departure = _parse_datetime(departure_text)
    route = str(bus.get("route") or bus.get("route_id") or "bus")
    boarding_stop = str(resolved_stop.get("name") or bus.get("stop") or "the stop")
    source_key = f"next:{bus.get('trip_id') or route}:{route}:{boarding_stop}:{departure.isoformat()}"
    return BusCommitment(
        route=route,
        boarding_stop=boarding_stop,
        departure=departure,
        leave_time=departure - timedelta(minutes=8),
        confidence=str(bus.get("confidence") or "scheduled"),
        source_key=source_key,
        source_context={"bus": bus, "resolved_stop": resolved_stop},
    )


def _commitments_from_plan_text(plan_text: str, now: datetime) -> list[BusCommitment]:
    commitments = []
    for line in plan_text.splitlines():
        lowered = line.lower()
        if "bus" not in lowered and "route" not in lowered:
            continue
        departure_match = re.search(r"\d{4}-\d{2}-\d{2}T\d{1,2}:\d{2}(?::\d{2})?", line)
        route_match = re.search(r"(?:bus|route)\s+([A-Za-z0-9]+)", line, re.IGNORECASE)
        stop_match = re.search(r"(?:from|at)\s+(.+?)(?:\s+(?:at|by|toward|to)\s+|$)", line, re.IGNORECASE)
        if not departure_match or not route_match or not stop_match:
            continue
        departure = _parse_datetime(departure_match.group(0))
        route = route_match.group(1)
        boarding_stop = stop_match.group(1).strip(" .")
        source_key = f"text:{route}:{boarding_stop}:{departure.isoformat()}"
        commitments.append(
            BusCommitment(
                route=route,
                boarding_stop=boarding_stop,
                departure=departure,
                leave_time=departure - timedelta(minutes=8),
                confidence="scheduled",
                source_key=source_key,
                source_context={"plan_text_line": line},
            )
        )
    return commitments


def _build_reminders(
    commitments: list[BusCommitment],
    user_id: str,
    channel: str,
    plan_date: str,
    now: datetime,
) -> list[dict[str, Any]]:
    reminders = []
    for commitment in commitments:
        if timedelta(0) <= commitment.departure - now <= timedelta(minutes=2):
            reminders.append(_reminder_row(commitment, user_id, channel, plan_date, now, "imminent"))
            continue
        for minutes_before in (15, 5):
            send_at = commitment.leave_time - timedelta(minutes=minutes_before)
            if send_at >= now:
                reminders.append(_reminder_row(commitment, user_id, channel, plan_date, send_at, f"leave-{minutes_before}"))
    return reminders


def _reminder_row(
    commitment: BusCommitment,
    user_id: str,
    channel: str,
    plan_date: str,
    send_at: datetime,
    reminder_type: str,
) -> dict[str, Any]:
    label = "realtime" if commitment.confidence == "realtime-adjusted" else "scheduled"
    if reminder_type == "imminent":
        message = f"Bus is imminent: go now for {label} Bus {commitment.route} at {commitment.boarding_stop}, or check the next bus."
    elif reminder_type == "leave-5":
        message = f"Leave now for {label} Bus {commitment.route} at {commitment.boarding_stop}."
    else:
        message = f"Heads up: leave soon for {label} Bus {commitment.route} at {commitment.boarding_stop}."
    source_context = {
        "route": commitment.route,
        "boarding_stop": commitment.boarding_stop,
        "departure": commitment.departure.isoformat(),
        "leave_time": commitment.leave_time.isoformat(),
        "confidence": commitment.confidence,
        "reminder_type": reminder_type,
        "source": commitment.source_context,
    }
    return {
        "user_id": user_id,
        "channel": channel,
        "source_key": f"{commitment.source_key}:{reminder_type}",
        "plan_date": plan_date,
        "send_at": send_at.isoformat(timespec="seconds"),
        "reason": BUS_REMINDER_REASON,
        "message_text": _format_reminder_message(message),
        "source_context_json": json_dumps(source_context),
    }


def _upsert_reminder(conn: Any, row: dict[str, Any]) -> None:
    timestamp = utc_now()
    conn.execute(
        """
        INSERT INTO scheduled_messages
          (user_id, channel, source_key, plan_date, send_at, reason, message_text, source_context_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, channel, source_key) DO UPDATE SET
          plan_date = excluded.plan_date,
          send_at = excluded.send_at,
          reason = excluded.reason,
          message_text = excluded.message_text,
          source_context_json = excluded.source_context_json,
          cancelled_at = NULL,
          updated_at = excluded.updated_at
        WHERE scheduled_messages.sent_at IS NULL
        """,
        (
            row["user_id"],
            row["channel"],
            row["source_key"],
            row["plan_date"],
            row["send_at"],
            row["reason"],
            row["message_text"],
            row["source_context_json"],
            timestamp,
            timestamp,
        ),
    )


def _custom_source_key(user_id: str, channel: str, send_at: str, message_text: str) -> str:
    digest = sha256(f"{user_id}|{channel}|{send_at}|{message_text}".encode("utf-8")).hexdigest()[:16]
    return f"custom:{digest}"


def _format_reminder_message(message_text: str) -> str:
    text = message_text.strip()
    if not text:
        return ""
    if text.lower().startswith("reminder:"):
        body = text.split(":", 1)[1].strip()
        return f"Reminder: {body}" if body else "Reminder:"
    return f"Reminder: {text}"


def _public_message(row: dict[str, Any]) -> dict[str, Any]:
    result = {
        "id": row.get("id"),
        "user_id": row["user_id"],
        "channel": row["channel"],
        "send_at": row["send_at"],
        "reason": row["reason"],
        "message_text": row["message_text"],
        "source_context": json.loads(row["source_context_json"]),
        "sent_at": row.get("sent_at"),
        "cancelled_at": row.get("cancelled_at"),
    }
    return {key: value for key, value in result.items() if value is not None}


def _walk_dicts(value: Any) -> list[dict[str, Any]]:
    found = []
    if isinstance(value, dict):
        found.append(value)
        for child in value.values():
            found.extend(_walk_dicts(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_walk_dicts(child))
    return found


def _dedupe_commitments(commitments: list[BusCommitment]) -> list[BusCommitment]:
    deduped = {}
    for commitment in commitments:
        deduped.setdefault(commitment.source_key, commitment)
    return list(deduped.values())


def _parse_datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
    return parsed
