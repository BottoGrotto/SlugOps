#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from slugops.config import get_settings
from slugops.daily_plan import DailyPlanStore, today_text
from slugops.db import init_db
from slugops.memory import MemoryStore
from slugops.notifications import (
    create_reminder,
    due_bus_notifications,
    due_reminders,
    mark_bus_notification_sent,
    mark_reminder_sent,
    plan_bus_notifications,
)
from slugops.tools.calendar import create_calendar_event, get_calendar_events, get_free_blocks
from slugops.tools.dining import find_food_item, get_dining_hall_keys, get_dininghall_menu, refresh_dining_menus
from slugops.tools.dining_rag import retrieve_dining_context
from slugops.tools.morning import get_morning_insight
from slugops.tools.news import search_news
from slugops.tools.surf import get_surf_forecast
from slugops.tools.transit import estimate_travel_time, get_next_buses, plan_bus_trip, refresh_transit_data
from slugops.tools.weather import get_weather, get_weather_at_time

SENSITIVE_KEY_MARKERS = ("secret", "token", "password", "credential", "api_key", "apikey", "client_secret")


def main() -> None:
    _load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    parser = argparse.ArgumentParser(description="SlugOps deterministic JSON tool runner for NemoClaw/OpenClaw.")
    subcommands = parser.add_subparsers(dest="command", required=True)

    dining_menu = subcommands.add_parser("dining-menu")
    dining_menu.add_argument("--hall")
    dining_menu.add_argument("--meal")
    dining_menu.add_argument("--date", default="today")

    subcommands.add_parser("dining-halls")

    dining_refresh = subcommands.add_parser("dining-refresh")
    dining_refresh.add_argument("--date", default="today")
    dining_refresh.add_argument("--hall")
    dining_refresh.add_argument("--meal")
    dining_refresh.add_argument("--include-nutrition", action="store_true")

    food_search = subcommands.add_parser("food-search")
    food_search.add_argument("query")
    food_search.add_argument("--date", default="today")
    food_search.add_argument("--hall")
    food_search.add_argument("--meal")

    dining_rag = subcommands.add_parser("dining-rag-search")
    dining_rag.add_argument("query", nargs="?")
    dining_rag.add_argument("--date", default="today")
    dining_rag.add_argument("--hall")
    dining_rag.add_argument("--meal")
    dining_rag.add_argument("--limit", type=int, default=8)

    weather = subcommands.add_parser("weather")
    weather.add_argument("--location", default="UCSC")
    weather.add_argument("--date", default="today")

    weather_time = subcommands.add_parser("weather-at-time")
    weather_time.add_argument("--location", default="UCSC")
    weather_time.add_argument("--datetime", required=True)

    news_search = subcommands.add_parser("news-search")
    news_search.add_argument("query")
    news_search.add_argument("--limit", type=int, default=5)

    surf = subcommands.add_parser("surf")
    surf.add_argument("--location", default="Cowells / Main Beach")
    surf.add_argument("--date", default="today")

    transit_trip = subcommands.add_parser("transit-trip")
    transit_trip.add_argument("--origin", required=True)
    transit_trip.add_argument("--destination", required=True)
    transit_trip.add_argument("--arrive-by")
    transit_trip.add_argument("--depart-at")

    transit_estimate = subcommands.add_parser("transit-estimate")
    transit_estimate.add_argument("--origin", required=True)
    transit_estimate.add_argument("--destination", required=True)

    subcommands.add_parser("transit-refresh")

    next_buses = subcommands.add_parser("next-buses")
    next_buses.add_argument("--stop", required=True)
    next_buses.add_argument("--route")

    calendar_events = subcommands.add_parser("calendar-events")
    calendar_events.add_argument("--date", default="today")

    free_blocks = subcommands.add_parser("calendar-free-blocks")
    free_blocks.add_argument("--date", default="today")

    calendar_create = subcommands.add_parser("calendar-create")
    calendar_create.add_argument("--title", required=True)
    calendar_create.add_argument("--start", required=True)
    calendar_create.add_argument("--end", required=True)
    calendar_create.add_argument("--location")
    calendar_create.add_argument("--recurrence")
    calendar_create.add_argument("--recurrence-count", type=int)
    calendar_create.add_argument("--recurrence-until")
    calendar_create.add_argument("--confirmed", action="store_true")

    preferences = subcommands.add_parser("preferences")
    preferences.add_argument("--key")

    daily_plan = subcommands.add_parser("daily-plan")
    daily_plan.add_argument("action", choices=["get", "save", "notes"])
    daily_plan.add_argument("--date", default="today")
    daily_plan.add_argument("--request")
    daily_plan.add_argument("--context-json", default="{}")
    daily_plan.add_argument("--plan-text")
    daily_plan.add_argument("--notes")

    bus_plan = subcommands.add_parser("bus-notifications-plan")
    bus_plan.add_argument("--date", default="today")
    bus_plan.add_argument("--user-id", default="default")
    bus_plan.add_argument("--channel", default="telegram")
    bus_plan.add_argument("--now")
    bus_plan.add_argument("--keep-stale", action="store_true")

    bus_due = subcommands.add_parser("bus-notifications-due")
    bus_due.add_argument("--now")
    bus_due.add_argument("--channel", default="telegram")
    bus_due.add_argument("--user-id")

    bus_sent = subcommands.add_parser("bus-notifications-mark-sent")
    bus_sent.add_argument("--id", type=int, required=True)

    reminder_create = subcommands.add_parser("reminder-create")
    reminder_create.add_argument("--message", required=True)
    reminder_create.add_argument("--send-at", required=True)
    reminder_create.add_argument("--user-id", default="default")
    reminder_create.add_argument("--channel", default="telegram")
    reminder_create.add_argument("--reason", default="custom_reminder")

    reminders_due = subcommands.add_parser("reminders-due")
    reminders_due.add_argument("--now")
    reminders_due.add_argument("--channel", default="telegram")
    reminders_due.add_argument("--user-id")

    reminder_sent = subcommands.add_parser("reminder-mark-sent")
    reminder_sent.add_argument("--id", type=int, required=True)

    morning_insight = subcommands.add_parser("morning-insight")
    morning_insight.add_argument("--date", default="today")
    morning_insight.add_argument("--no-transit", action="store_true")
    morning_insight.add_argument("--include-surf", action="store_true")
    morning_insight.add_argument("--no-news", action="store_true")

    args = parser.parse_args()
    settings = get_settings()
    init_db(settings.db_path)

    try:
        result = _run_command(args, settings)
    except Exception as exc:
        _emit({"ok": False, "error": str(exc)})
        raise SystemExit(1) from exc
    _emit({"ok": True, "command": args.command, "result": result})


def _run_command(args: argparse.Namespace, settings: Any) -> Any:
    if args.command == "dining-menu":
        return get_dininghall_menu(hall=args.hall, meal=args.meal, date_text=args.date, settings=settings)
    if args.command == "dining-halls":
        return get_dining_hall_keys()
    if args.command == "dining-refresh":
        return refresh_dining_menus(
            date_text=args.date,
            settings=settings,
            hall=args.hall,
            meal=args.meal,
            include_nutrition=args.include_nutrition,
        )
    if args.command == "food-search":
        return find_food_item(args.query, date_text=args.date, settings=settings, hall=args.hall, meal=args.meal)
    if args.command == "dining-rag-search":
        query = args.query or "menu item nutrition dietary vegetarian vegan protein allergen"
        return retrieve_dining_context(
            query,
            date_text=args.date,
            settings=settings,
            hall=args.hall,
            meal=args.meal,
            limit=args.limit,
        )
    if args.command == "weather":
        return get_weather(location=args.location, date_text=args.date, settings=settings)
    if args.command == "weather-at-time":
        return get_weather_at_time(location=args.location, datetime_text=args.datetime, settings=settings)
    if args.command == "news-search":
        return search_news(query=args.query, settings=settings, limit=args.limit)
    if args.command == "surf":
        return get_surf_forecast(location=args.location, date_text=args.date, settings=settings)
    if args.command == "transit-trip":
        return plan_bus_trip(args.origin, args.destination, arrive_by=args.arrive_by, depart_at=args.depart_at, settings=settings)
    if args.command == "transit-estimate":
        return estimate_travel_time(args.origin, args.destination, settings=settings)
    if args.command == "transit-refresh":
        return refresh_transit_data(settings=settings)
    if args.command == "next-buses":
        return get_next_buses(args.stop, route=args.route, settings=settings)
    if args.command == "calendar-events":
        return get_calendar_events(date_text=args.date, settings=settings)
    if args.command == "calendar-free-blocks":
        return get_free_blocks(date_text=args.date, settings=settings)
    if args.command == "calendar-create":
        return create_calendar_event(
            title=args.title,
            start_time=args.start,
            end_time=args.end,
            location=args.location,
            confirmed=args.confirmed,
            recurrence=getattr(args, "recurrence", None),
            recurrence_count=getattr(args, "recurrence_count", None),
            recurrence_until=getattr(args, "recurrence_until", None),
            settings=settings,
        )
    if args.command == "preferences":
        memory = MemoryStore(settings.db_path)
        if args.key:
            return None if _looks_sensitive_key(args.key) else memory.get_preference(args.key)
        return {name: value for name, value in memory.get_preferences().items() if not _looks_sensitive_key(name)}
    if args.command == "daily-plan":
        return _daily_plan(args, settings)
    if args.command == "bus-notifications-plan":
        return plan_bus_notifications(
            date=args.date,
            user_id=args.user_id,
            channel=args.channel,
            now=args.now,
            cancel_stale=not args.keep_stale,
            db_path=settings.db_path,
        )
    if args.command == "bus-notifications-due":
        return due_bus_notifications(now=args.now, channel=args.channel, user_id=args.user_id, db_path=settings.db_path)
    if args.command == "bus-notifications-mark-sent":
        return mark_bus_notification_sent(args.id, db_path=settings.db_path)
    if args.command == "reminder-create":
        return create_reminder(
            message_text=args.message,
            send_at=args.send_at,
            user_id=args.user_id,
            channel=args.channel,
            reason=args.reason,
            db_path=settings.db_path,
        )
    if args.command == "reminders-due":
        return due_reminders(now=args.now, channel=args.channel, user_id=args.user_id, db_path=settings.db_path)
    if args.command == "reminder-mark-sent":
        return mark_reminder_sent(args.id, db_path=settings.db_path)
    if args.command == "morning-insight":
        return get_morning_insight(
            date_text=args.date,
            include_transit=not args.no_transit,
            include_surf=args.include_surf,
            include_news=not args.no_news,
            settings=settings,
        )
    raise ValueError(f"Unsupported command: {args.command}")


def _daily_plan(args: argparse.Namespace, settings: Any) -> Any:
    store = DailyPlanStore(settings.db_path)
    plan_date = today_text() if args.date == "today" else args.date
    if args.action == "get":
        return store.get_daily_plan(plan_date)
    if args.action == "save":
        plan_text = args.plan_text if args.plan_text is not None else sys.stdin.read()
        if not plan_text.strip():
            raise ValueError("daily-plan save requires --plan-text or stdin.")
        store.save_daily_plan(
            plan_date,
            json.loads(args.context_json),
            plan_text,
            user_request=args.request,
        )
        return {"saved": True, "date": plan_date}
    if args.action == "notes":
        notes = args.notes if args.notes is not None else sys.stdin.read()
        store.update_daily_plan_notes(plan_date, notes)
        return {"updated": True, "date": plan_date}
    raise ValueError(f"Unsupported daily-plan action: {args.action}")


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _looks_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(marker in normalized for marker in SENSITIVE_KEY_MARKERS)


if __name__ == "__main__":
    main()
