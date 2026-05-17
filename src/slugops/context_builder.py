from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import Settings
from .daily_plan import DailyPlanStore
from .memory import MemoryStore
from .surf_spots import default_surf_spot, resolve_surf_spot
from .tools.calendar import get_calendar_context, get_free_blocks
from .tools.dining import get_dininghall_menu
from .tools.morning import get_morning_insight
from .tools.surf import get_surf_forecast
from .tools.transit import estimate_travel_time, plan_bus_trip
from .tools.weather import get_weather
from .tools.grounding import normalize_tool_status


class ContextBuilder:
    def __init__(self, settings: Settings, memory: MemoryStore, daily_plans: DailyPlanStore) -> None:
        self.settings = settings
        self.memory = memory
        self.daily_plans = daily_plans

    def build(self, user_request: str, tool_plan: dict[str, Any]) -> dict[str, Any]:
        selected_tools = set(tool_plan.get("tools", []))
        preferences = self.memory.get_preferences() if "memory" in selected_tools else {}
        origin = preferences.get("default_origin") or self.settings.default_origin
        destination = self.settings.default_destination

        context: dict[str, Any] = {
            "user_request": user_request,
            "tool_plan": tool_plan,
            "constraints": [
                "Prefer low-stress schedules with realistic walking and bus buffers.",
                "Ask before creating calendar events.",
                "Ask before saving major new preferences.",
                "Use only facts returned by SlugOps tools; label unavailable, stale, or mock data.",
            ],
            "grounding": {},
        }

        if "daily_plan" in selected_tools:
            context["saved_daily_plan"] = self.daily_plans.get_daily_plan()
        if "memory" in selected_tools:
            context["preferences"] = preferences
        if "morning_insight" in selected_tools:
            context["morning_insight"] = get_morning_insight(settings=self.settings)
            context["grounding"]["morning_insight_status"] = {
                "ok": True,
                "unavailable": False,
                "status": "ok",
                "source": "slugops",
                "fetched_at": context["morning_insight"].get("generated_at"),
                "is_stale": False,
            }
        if "calendar" in selected_tools:
            calendar_context = get_calendar_context(settings=self.settings)
            events = calendar_context["events"]
            context["calendar"] = {
                "events": events,
                "free_blocks": [] if calendar_context["grounding"]["unavailable"] else get_free_blocks(settings=self.settings, events=events),
                "grounding": calendar_context["grounding"],
                "answer_constraints": calendar_context["answer_constraints"],
            }
            context["grounding"]["calendar_status"] = calendar_context["grounding"]
        if "weather" in selected_tools:
            context["weather"] = get_weather(settings=self.settings)
            context["grounding"]["weather_status"] = normalize_tool_status(context["weather"])
        if "dining" in selected_tools:
            context["dining"] = get_dininghall_menu(
                hall=self._preferred_dining_hall(preferences),
                meal=self._requested_or_current_meal(user_request),
                settings=self.settings,
            )
            context["grounding"]["dining_status"] = _dining_grounding(context["dining"])
        if "transit" in selected_tools:
            context["transit"] = {
                "estimate": estimate_travel_time(origin, destination, settings=self.settings),
                "trip": plan_bus_trip(origin, destination, settings=self.settings),
            }
            context["grounding"]["transit_status"] = normalize_tool_status(context["transit"]["trip"])
        if "surf" in selected_tools:
            surf_spot = self._resolve_requested_or_preferred_surf_spot(user_request, preferences)
            context["surf"] = get_surf_forecast(
                location=surf_spot.name,
                latitude=surf_spot.latitude,
                longitude=surf_spot.longitude,
                settings=self.settings,
            )
            context["grounding"]["surf_status"] = normalize_tool_status(context["surf"])
        return context

    def _resolve_requested_or_preferred_surf_spot(self, user_request: str, preferences: dict[str, Any]):
        requested = resolve_surf_spot(user_request)
        if requested is not None:
            return requested
        for preferred in _as_list(preferences.get("preferred_surf_spots", [])):
            resolved = resolve_surf_spot(preferred)
            if resolved is not None:
                return resolved
        return default_surf_spot()

    def _preferred_dining_hall(self, preferences: dict[str, Any]) -> str | None:
        halls = _as_list(preferences.get("preferred_dining_halls", []))
        return halls[0] if halls else None

    def _requested_or_current_meal(self, user_request: str) -> str:
        lowered = user_request.lower()
        for meal in ("breakfast", "brunch", "lunch", "dinner"):
            if meal in lowered:
                return meal
        hour = datetime.now().hour
        if hour < 10:
            return "breakfast"
        if hour < 15:
            return "lunch"
        return "dinner"


def _dining_grounding(dining: dict[str, Any]) -> dict[str, Any]:
    if dining.get("grounding"):
        return dining["grounding"]
    if dining.get("unavailable"):
        return normalize_tool_status(dining)
    menus = dining.get("menus")
    if menus:
        return normalize_tool_status(menus)
    return normalize_tool_status(dining)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        return [value]
    return []
