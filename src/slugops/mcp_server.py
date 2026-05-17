from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from slugops.config import Settings, get_settings
from slugops.daily_plan import DailyPlanStore, today_text
from slugops.db import init_db, log_tool
from slugops.memory import MemoryStore
from slugops.notifications import (
    create_reminder,
    due_bus_notifications,
    due_reminders,
    mark_bus_notification_sent,
    mark_reminder_sent,
    plan_bus_notifications,
)
from slugops.tools.calendar import create_calendar_event, get_calendar_context, get_calendar_events, get_free_blocks
from slugops.tools.dining import find_food_item, get_dining_hall_keys, get_dininghall_menu, refresh_dining_menus
from slugops.tools.dining_rag import retrieve_dining_context
from slugops.tools.surf import get_surf_forecast
from slugops.tools.transit import estimate_travel_time, get_next_buses, plan_bus_trip, refresh_transit_data
from slugops.tools.weather import get_weather, get_weather_at_time
from slugops.tools.grounding import normalize_tool_status
from slugops.tools.morning import get_morning_insight
from slugops.tools.news import search_news


EXPECTED_TOOL_NAMES = {
    "preferences",
    "preference_set",
    "daily_plan_get",
    "daily_plan_save",
    "daily_plan_notes",
    "dining_menu",
    "dining_halls",
    "dining_refresh",
    "dining_rag_search",
    "food_search",
    "weather",
    "weather_at_time",
    "news_search",
    "surf",
    "transit_trip",
    "transit_estimate",
    "transit_refresh",
    "next_buses",
    "calendar_events",
    "calendar_free_blocks",
    "calendar_create",
    "bus_notifications_plan",
    "bus_notifications_due",
    "bus_notifications_mark_sent",
    "reminder_create",
    "reminders_due",
    "reminder_mark_sent",
    "day_context",
    "morning_insight",
}
SENSITIVE_KEY_MARKERS = ("secret", "token", "password", "credential", "api_key", "apikey", "client_secret")
ALLOWED_PREFERENCE_KEYS = {
    "avoid_allergens",
    "avoids_mornings",
    "bus_buffer_minutes",
    "daily_calorie_goal",
    "daily_fiber_goal_g",
    "daily_protein_goal_g",
    "default_origin",
    "dietary_preferences",
    "disliked_foods",
    "liked_foods",
    "nutrition_goals",
    "preferred_dining_halls",
    "preferred_news_topics",
    "preferred_study_times",
    "preferred_surf_spots",
    "prefers_arriving_early",
    "surf_enabled",
    "walking_buffer_minutes",
}
LIST_PREFERENCE_KEYS = {
    "avoid_allergens",
    "dietary_preferences",
    "disliked_foods",
    "liked_foods",
    "preferred_dining_halls",
    "preferred_news_topics",
    "preferred_study_times",
    "preferred_surf_spots",
}
BOOL_PREFERENCE_KEYS = {"avoids_mornings", "prefers_arriving_early", "surf_enabled"}
INTEGER_PREFERENCE_LIMITS = {
    "bus_buffer_minutes": (0, 180),
    "daily_calorie_goal": (0, 10000),
    "daily_fiber_goal_g": (0, 200),
    "daily_protein_goal_g": (0, 400),
    "walking_buffer_minutes": (0, 180),
}
STRING_PREFERENCE_KEYS = {"default_origin"}


class SlugOpsMCPTools:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        init_db(self.settings.db_path)

    def preferences(self, key: str | None = None) -> Any:
        """Return SlugOps memory preferences, or one preference when key is provided."""
        memory = MemoryStore(self.settings.db_path)
        if key:
            return None if _looks_sensitive_key(key) else memory.get_preference(key)
        return {name: value for name, value in memory.get_preferences().items() if not _looks_sensitive_key(name)}

    def preference_set(self, key: str, value: Any, confirmed: bool = False) -> dict[str, Any]:
        """Safely save one long-term SlugOps preference after explicit user confirmation."""
        if disabled := self._preference_write_disabled("preference_set"):
            return disabled
        validation = _validate_preference_write(key, value)
        if not validation["ok"]:
            return validation
        normalized_key = validation["key"]
        normalized_value = validation["value"]
        if not confirmed:
            return {
                "saved": False,
                "needs_confirmation": True,
                "key": normalized_key,
                "value": normalized_value,
                "message": "Preference writes require explicit confirmation. Confirm the exact key and value, then call preference_set with confirmed=true.",
            }
        MemoryStore(self.settings.db_path).save_preference(normalized_key, normalized_value)
        log_tool(
            "memory.preference_set",
            {"key": normalized_key, "value": normalized_value},
            f"Saved preference {normalized_key}",
            True,
            db_path=self.settings.db_path,
        )
        return {"saved": True, "key": normalized_key, "value": normalized_value}

    def daily_plan_get(self, date: str = "today") -> dict[str, Any] | None:
        """Return the saved daily plan for a date."""
        plan = DailyPlanStore(self.settings.db_path).get_daily_plan(_resolve_daily_plan_date(date))
        if plan is not None:
            plan["calendar_truth_rule"] = (
                "Saved daily-plan prose is not evidence of calendar events. "
                "Fixed commitments must come from calendar_events, day_context.calendar.events, or morning_insight.schedule.events."
            )
        return plan

    def daily_plan_save(
        self,
        plan_text: str,
        date: str = "today",
        request: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Save a NemoClaw-authored daily plan."""
        if disabled := self._plan_write_disabled("daily_plan_save"):
            return disabled
        if not plan_text.strip():
            raise ValueError("daily_plan_save requires non-empty plan_text.")
        plan_date = _resolve_daily_plan_date(date)
        DailyPlanStore(self.settings.db_path).save_daily_plan(
            plan_date,
            context or {},
            plan_text,
            user_request=request,
        )
        return {"saved": True, "date": plan_date}

    def daily_plan_notes(self, notes: str, date: str = "today") -> dict[str, Any]:
        """Update notes on a saved daily plan."""
        if disabled := self._plan_write_disabled("daily_plan_notes"):
            return disabled
        plan_date = _resolve_daily_plan_date(date)
        DailyPlanStore(self.settings.db_path).update_daily_plan_notes(plan_date, notes)
        return {"updated": True, "date": plan_date}

    def dining_menu(self, hall: str | None = None, meal: str | None = None, date: str = "today") -> dict[str, Any]:
        """Return UCSC dining menu context. Do not name menu items unless they appear in this result; label stale or unavailable data from grounding."""
        return get_dininghall_menu(hall=hall, meal=meal, date_text=date, settings=self.settings)

    def dining_halls(self) -> dict[str, Any]:
        """Return accepted dining hall keys, shorthands, aliases, and canonical hall names."""
        return get_dining_hall_keys()

    def dining_refresh(
        self,
        date: str = "today",
        hall: str | None = None,
        meal: str | None = None,
        include_nutrition: bool = False,
    ) -> dict[str, Any]:
        """Refresh UCSC dining menus into the local cache."""
        if disabled := self._mutation_disabled("dining_refresh"):
            return disabled
        return refresh_dining_menus(
            date_text=date,
            settings=self.settings,
            hall=hall,
            meal=meal,
            include_nutrition=include_nutrition,
        )

    def dining_rag_search(
        self,
        query: str,
        date: str = "today",
        hall: str | None = None,
        meal: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Retrieve ranked dining item chunks from the local SQLite FTS index. Use returned results only for dining/nutrition claims."""
        return retrieve_dining_context(query=query, date_text=date, settings=self.settings, hall=hall, meal=meal, limit=limit)

    def food_search(
        self,
        query: str,
        date: str = "today",
        hall: str | None = None,
        meal: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search cached dining menus for a food item. Treat returned rows as the only supported dining facts."""
        return find_food_item(query, date_text=date, settings=self.settings, hall=hall, meal=meal)

    def weather(self, location: str = "UCSC", date: str = "today") -> dict[str, Any]:
        """Return daily weather context. Weather claims must come from this result and respect its date, location, and grounding."""
        return get_weather(location=location, date_text=date, settings=self.settings)

    def weather_at_time(self, datetime: str, location: str = "UCSC") -> dict[str, Any]:
        """Return hourly weather context for an ISO datetime. Do not extrapolate outside the returned hour."""
        return get_weather_at_time(location=location, datetime_text=datetime, settings=self.settings)

    def news_search(self, query: str, limit: int = 5) -> dict[str, Any]:
        """Search current news via the configured internet news provider. Use returned article metadata and links only."""
        return search_news(query=query, settings=self.settings, limit=limit)

    def surf(self, location: str = "Cowells / Main Beach", date: str = "today") -> dict[str, Any]:
        """Return surf forecast context. Surf claims must come from this result; if unavailable, say surf data is unavailable."""
        return get_surf_forecast(location=location, date_text=date, settings=self.settings)

    def transit_trip(
        self,
        origin: str,
        destination: str,
        arrive_by: str | None = None,
        depart_at: str | None = None,
    ) -> dict[str, Any]:
        """Plan a campus transit trip. Use only returned JSON facts and obey answer_constraints; do not invent stops, headways, realtime status, apps, or total trip times."""
        return plan_bus_trip(origin, destination, arrive_by=arrive_by, depart_at=depart_at, settings=self.settings)

    def transit_estimate(self, origin: str, destination: str) -> dict[str, Any]:
        """Estimate campus travel time. Use only returned JSON facts and obey answer_constraints; route/bus specifics require transit_trip or next_buses output."""
        return estimate_travel_time(origin, destination, settings=self.settings)

    def transit_refresh(self) -> dict[str, Any]:
        """Refresh the cached static GTFS transit feed."""
        if disabled := self._mutation_disabled("transit_refresh"):
            return disabled
        return refresh_transit_data(settings=self.settings)

    def next_buses(self, stop: str, route: str | None = None) -> dict[str, Any]:
        """Return next buses for a stop. Only cite returned departures/routes and obey answer_constraints; do not turn this into an unverified route plan."""
        return get_next_buses(stop, route=route, settings=self.settings)

    def calendar_events(self, date: str = "today") -> list[dict[str, Any]]:
        """Return calendar events for a date. Calendar facts/classes require this tool or day_context; do not invent events if unavailable or mock."""
        return get_calendar_events(date_text=date, settings=self.settings)

    def day_context(
        self,
        date: str = "today",
        mode: str = "fast",
        include_dining: bool = True,
        include_transit: bool = True,
        include_surf: bool = False,
    ) -> dict[str, Any]:
        """Return compact SlugOps context for fast model-authored day planning, including grounding statuses for live-data providers."""
        day = _resolve_daily_plan_date(date)
        mode_name = "deep" if mode == "deep" else "fast"
        memory = MemoryStore(self.settings.db_path)
        preferences = memory.get_preferences()
        calendar_context = get_calendar_context(date_text=day, settings=self.settings)
        events = calendar_context["events"]
        weather = get_weather(date_text=day, settings=self.settings)
        context: dict[str, Any] = {
            "date": day,
            "mode": mode_name,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "campus_default": "UCSC / Santa Cruz",
            "preferences": _compact_preferences(preferences),
            "saved_daily_plan": _compact_saved_plan(DailyPlanStore(self.settings.db_path).get_daily_plan(day)),
            "calendar": {
                "events": _compact_events(events),
                "free_blocks": [] if calendar_context["grounding"]["unavailable"] else get_free_blocks(date_text=day, settings=self.settings, events=events)[:6],
                "grounding": calendar_context["grounding"],
                "answer_constraints": calendar_context["answer_constraints"],
            },
            "weather": weather,
            "grounding": {
                "calendar_status": calendar_context["grounding"],
                "weather_status": normalize_tool_status(weather),
            },
            "constraints": [
                "Treat calendar events as fixed.",
                "Prefer realistic walking and bus buffers.",
                "Ask before creating calendar events.",
                "Use only facts returned by SlugOps tools; label unavailable, stale, or mock data.",
            ],
        }
        if include_dining:
            dining = get_dininghall_menu(
                hall=_first(preferences.get("preferred_dining_halls")),
                meal=_current_meal(),
                date_text=day,
                settings=self.settings,
            )
            context["dining"] = _compact_dining(dining)
            context["grounding"]["dining_status"] = _dining_grounding(dining)
        if include_transit:
            origin = preferences.get("default_origin") or self.settings.default_origin
            estimate = estimate_travel_time(origin, self.settings.default_destination, settings=self.settings)
            context["transit"] = {
                "origin": origin,
                "destination": self.settings.default_destination,
                "estimate": estimate,
            }
            context["grounding"]["transit_status"] = normalize_tool_status(estimate)
        if include_surf:
            spot_name = _first(preferences.get("preferred_surf_spots")) or "Cowells / Main Beach"
            surf = get_surf_forecast(location=spot_name, date_text=day, settings=self.settings)
            context["surf"] = surf
            context["grounding"]["surf_status"] = normalize_tool_status(surf)
        return context

    def morning_insight(
        self,
        date: str = "today",
        include_transit: bool = True,
        include_surf: bool = False,
        include_news: bool = True,
    ) -> dict[str, Any]:
        """Return a grounded morning briefing. Use only returned JSON facts and obey answer_constraints."""
        return get_morning_insight(
            date_text=date,
            include_transit=include_transit,
            include_surf=include_surf,
            include_news=include_news,
            settings=self.settings,
        )

    def calendar_free_blocks(self, date: str = "today") -> list[dict[str, Any]]:
        """Return free blocks inferred from calendar events."""
        return get_free_blocks(date_text=date, settings=self.settings)

    def calendar_create(
        self,
        title: str,
        start: str,
        end: str,
        location: str | None = None,
        confirmed: bool = False,
        recurrence: str | None = None,
        recurrence_count: int | None = None,
        recurrence_until: str | None = None,
    ) -> dict[str, Any]:
        """Create a calendar event only after explicit user confirmation. Skips matching existing events; recurrence may be daily, weekly, monthly, yearly, or an RRULE."""
        if not self.settings.mcp_allow_calendar_writes:
            return {
                "created": False,
                "needs_confirmation": True,
                "message": "MCP calendar writes are disabled. Set SLUGOPS_MCP_ALLOW_CALENDAR_WRITES=true only when the client enforces explicit user confirmation.",
            }
        return create_calendar_event(
            title=title,
            start_time=start,
            end_time=end,
            location=location,
            confirmed=confirmed,
            recurrence=recurrence,
            recurrence_count=recurrence_count,
            recurrence_until=recurrence_until,
            settings=self.settings,
        )

    def bus_notifications_plan(
        self,
        date: str = "today",
        user_id: str = "default",
        channel: str = "telegram",
        now: str | None = None,
        cancel_stale: bool = True,
    ) -> dict[str, Any]:
        """Create or update pending Telegram bus reminder records from the saved daily plan."""
        if disabled := self._mutation_disabled("bus_notifications_plan"):
            return disabled
        return plan_bus_notifications(
            date=date,
            user_id=user_id,
            channel=channel,
            now=now,
            cancel_stale=cancel_stale,
            db_path=self.settings.db_path,
        )

    def bus_notifications_due(
        self,
        now: str | None = None,
        channel: str = "telegram",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return due unsent bus reminder records for an external Telegram sender."""
        return due_bus_notifications(now=now, channel=channel, user_id=user_id, db_path=self.settings.db_path)

    def bus_notifications_mark_sent(self, id: int) -> dict[str, Any]:
        """Mark a bus reminder sent after Telegram delivery succeeds."""
        if disabled := self._mutation_disabled("bus_notifications_mark_sent"):
            return disabled
        return mark_bus_notification_sent(id, db_path=self.settings.db_path)

    def reminder_create(
        self,
        message_text: str,
        send_at: str,
        user_id: str = "default",
        channel: str = "telegram",
        reason: str = "custom_reminder",
    ) -> dict[str, Any]:
        """Create a custom pending Telegram reminder record. send_at must be an ISO datetime."""
        if disabled := self._mutation_disabled("reminder_create"):
            return disabled
        return create_reminder(
            message_text=message_text,
            send_at=send_at,
            user_id=user_id,
            channel=channel,
            reason=reason,
            db_path=self.settings.db_path,
        )

    def reminders_due(
        self,
        now: str | None = None,
        channel: str = "telegram",
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return all due unsent reminder records, including bus and custom reminders."""
        return due_reminders(now=now, channel=channel, user_id=user_id, db_path=self.settings.db_path)

    def reminder_mark_sent(self, id: int) -> dict[str, Any]:
        """Mark any reminder record sent after Telegram delivery succeeds."""
        if disabled := self._mutation_disabled("reminder_mark_sent"):
            return disabled
        return mark_reminder_sent(id, db_path=self.settings.db_path)

    def _plan_write_disabled(self, tool_name: str) -> dict[str, Any] | None:
        if self.settings.mcp_allow_plan_writes or self.settings.mcp_allow_mutations:
            return None
        return {
            "ok": False,
            "mutation_allowed": False,
            "tool": tool_name,
            "message": "MCP daily-plan write tools are disabled. Set SLUGOPS_MCP_ALLOW_PLAN_WRITES=true for trusted clients that may save plans.",
        }

    def _preference_write_disabled(self, tool_name: str) -> dict[str, Any] | None:
        if self.settings.mcp_allow_preference_writes or self.settings.mcp_allow_mutations:
            return None
        return {
            "ok": False,
            "mutation_allowed": False,
            "tool": tool_name,
            "message": "MCP preference write tools are disabled. Set SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES=true for trusted clients that may save preferences.",
        }

    def _mutation_disabled(self, tool_name: str) -> dict[str, Any] | None:
        if self.settings.mcp_allow_mutations:
            return None
        return {
            "ok": False,
            "mutation_allowed": False,
            "tool": tool_name,
            "message": "MCP mutation tools are disabled. Set SLUGOPS_MCP_ALLOW_MUTATIONS=true only for trusted clients.",
        }


def create_server(settings: Settings | None = None) -> Any:
    FastMCP = _load_fastmcp()
    mcp = FastMCP("slugops", json_response=True)
    tools = SlugOpsMCPTools(settings)
    _register_tools(mcp, tools)
    return mcp


def main() -> None:
    create_server().run(transport="stdio")


def _register_tools(mcp: Any, tools: SlugOpsMCPTools) -> None:
    _tool(mcp, tools.preferences)
    _tool(mcp, tools.preference_set)
    _tool(mcp, tools.daily_plan_get)
    _tool(mcp, tools.daily_plan_save)
    _tool(mcp, tools.daily_plan_notes)
    _tool(mcp, tools.dining_menu)
    _tool(mcp, tools.dining_halls)
    _tool(mcp, tools.dining_refresh)
    _tool(mcp, tools.dining_rag_search)
    _tool(mcp, tools.food_search)
    _tool(mcp, tools.weather)
    _tool(mcp, tools.weather_at_time)
    _tool(mcp, tools.news_search)
    _tool(mcp, tools.surf)
    _tool(mcp, tools.transit_trip)
    _tool(mcp, tools.transit_estimate)
    _tool(mcp, tools.transit_refresh)
    _tool(mcp, tools.next_buses)
    _tool(mcp, tools.calendar_events)
    _tool(mcp, tools.calendar_free_blocks)
    _tool(mcp, tools.calendar_create)
    _tool(mcp, tools.bus_notifications_plan)
    _tool(mcp, tools.bus_notifications_due)
    _tool(mcp, tools.bus_notifications_mark_sent)
    _tool(mcp, tools.reminder_create)
    _tool(mcp, tools.reminders_due)
    _tool(mcp, tools.reminder_mark_sent)
    _tool(mcp, tools.day_context)
    _tool(mcp, tools.morning_insight)


def _tool(mcp: Any, function: Callable[..., Any]) -> None:
    mcp.tool()(function)


def _load_fastmcp() -> Any:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise RuntimeError('MCP dependencies missing. Install with: pip install -e ".[mcp]"') from exc
    return FastMCP


def _resolve_daily_plan_date(date: str) -> str:
    return today_text() if date == "today" else date


def _looks_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(marker in normalized for marker in SENSITIVE_KEY_MARKERS)


def _validate_preference_write(key: str, value: Any) -> dict[str, Any]:
    normalized_key = key.strip() if isinstance(key, str) else ""
    if not normalized_key or len(normalized_key) > 120:
        return {"ok": False, "saved": False, "message": "Preference key must be 1-120 characters."}
    if _looks_sensitive_key(normalized_key):
        return {"ok": False, "saved": False, "message": "Sensitive preference keys cannot be written through MCP."}
    if normalized_key not in ALLOWED_PREFERENCE_KEYS:
        return {
            "ok": False,
            "saved": False,
            "key": normalized_key,
            "allowed_keys": sorted(ALLOWED_PREFERENCE_KEYS),
            "message": "Preference key is not in the MCP allowlist.",
        }
    try:
        normalized_value = _normalize_preference_value(normalized_key, value)
    except ValueError as exc:
        return {"ok": False, "saved": False, "key": normalized_key, "message": str(exc)}
    return {"ok": True, "key": normalized_key, "value": normalized_value}


def _normalize_preference_value(key: str, value: Any) -> Any:
    if key in LIST_PREFERENCE_KEYS:
        values = value if isinstance(value, list) else [value]
        normalized = [_clean_preference_string(item) for item in values]
        normalized = [item for item in normalized if item]
        if len(normalized) > 25:
            raise ValueError("Preference list values are limited to 25 items.")
        return sorted(dict.fromkeys(normalized))
    if key in BOOL_PREFERENCE_KEYS:
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean.")
        return value
    if key in INTEGER_PREFERENCE_LIMITS:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{key} must be an integer.")
        lower, upper = INTEGER_PREFERENCE_LIMITS[key]
        if value < lower or value > upper:
            raise ValueError(f"{key} must be between {lower} and {upper}.")
        return value
    if key in STRING_PREFERENCE_KEYS:
        normalized = _clean_preference_string(value)
        if not normalized:
            raise ValueError(f"{key} must be a non-empty string.")
        return normalized
    if key == "nutrition_goals":
        if not isinstance(value, dict):
            raise ValueError("nutrition_goals must be an object.")
        allowed = {"avoid_allergens", "calories", "diet", "fiber_g", "protein_g"}
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"nutrition_goals contains unsupported keys: {', '.join(unknown)}.")
        goals: dict[str, Any] = {}
        for numeric_key, upper in (("calories", 10000), ("fiber_g", 200), ("protein_g", 400)):
            if numeric_key in value and value[numeric_key] is not None:
                numeric = value[numeric_key]
                if not isinstance(numeric, (int, float)) or isinstance(numeric, bool) or numeric < 0 or numeric > upper:
                    raise ValueError(f"nutrition_goals.{numeric_key} must be a number between 0 and {upper}.")
                goals[numeric_key] = numeric
        if value.get("diet") is not None:
            goals["diet"] = _clean_preference_string(value["diet"])
        if value.get("avoid_allergens") is not None:
            allergens = value["avoid_allergens"] if isinstance(value["avoid_allergens"], list) else [value["avoid_allergens"]]
            goals["avoid_allergens"] = [_clean_preference_string(item) for item in allergens if _clean_preference_string(item)]
        return goals
    raise ValueError("Unsupported preference key.")


def _clean_preference_string(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Preference values must use strings for this key.")
    normalized = " ".join(value.strip().split())
    if len(normalized) > 160:
        raise ValueError("Preference string values are limited to 160 characters.")
    if _looks_sensitive_key(normalized):
        raise ValueError("Preference values cannot include sensitive-key markers.")
    return normalized


def _compact_preferences(preferences: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in {
            "liked_foods": preferences.get("liked_foods", [])[:8],
            "disliked_foods": preferences.get("disliked_foods", [])[:8],
            "dietary_preferences": preferences.get("dietary_preferences", []),
            "preferred_dining_halls": preferences.get("preferred_dining_halls", []),
            "preferred_surf_spots": preferences.get("preferred_surf_spots", []),
            "default_origin": preferences.get("default_origin"),
            "walking_buffer_minutes": preferences.get("walking_buffer_minutes"),
            "bus_buffer_minutes": preferences.get("bus_buffer_minutes"),
        }.items()
        if value not in (None, [], {})
    }


def _compact_saved_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    if not plan:
        return None
    return {
        "date": plan.get("date"),
        "status": plan.get("status"),
        "notes": plan.get("notes"),
        "user_request": _truncate(plan.get("user_request"), 240),
        "calendar_truth_rule": "Saved daily-plan prose is not evidence of calendar events. Calendar facts must come from calendar.events.",
    }


def _compact_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "title": event.get("title"),
            "start": event.get("start"),
            "end": event.get("end"),
            "location": event.get("location"),
            "source": event.get("source"),
            "reason": event.get("reason"),
            "grounding": event.get("grounding"),
        }
        for event in events[:8]
    ]


def _compact_dining(dining: dict[str, Any]) -> dict[str, Any]:
    if "menus" in dining:
        menus = dining.get("menus", [])[:3]
        return {
            "date": dining.get("date"),
            "ok": dining.get("ok"),
            "unavailable": dining.get("unavailable"),
            "grounding": dining.get("grounding"),
            "menus": [_compact_single_menu(menu) for menu in menus],
        }
    return _compact_single_menu(dining)


def _dining_grounding(dining: dict[str, Any]) -> dict[str, Any]:
    if dining.get("unavailable"):
        return normalize_tool_status(dining)
    menus = dining.get("menus")
    if isinstance(menus, list) and menus:
        return normalize_tool_status(menus)
    return normalize_tool_status(dining)


def _compact_single_menu(menu: dict[str, Any]) -> dict[str, Any]:
    items = menu.get("items", [])[:12]
    return {
        "hall": menu.get("hall"),
        "meal": menu.get("meal"),
        "date": menu.get("date"),
        "source": menu.get("source"),
        "fetched_at": menu.get("fetched_at"),
        "is_stale": menu.get("is_stale"),
        "unavailable": menu.get("unavailable"),
        "unavailable_reason": menu.get("unavailable_reason"),
        "grounding": menu.get("grounding"),
        "summary": menu.get("summary"),
        "items": [
            {
                "name": item.get("name"),
                "station": item.get("station"),
                "dietary_tags": item.get("dietary_tags", []),
            }
            for item in items
        ],
    }


def _current_meal() -> str:
    hour = datetime.now().hour
    if hour < 10:
        return "breakfast"
    if hour < 15:
        return "lunch"
    return "dinner"


def _first(values: Any) -> Any:
    if isinstance(values, str):
        return values or None
    return values[0] if isinstance(values, list) and values else None


def _truncate(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


if __name__ == "__main__":
    main()
