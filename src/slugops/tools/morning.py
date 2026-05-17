from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from slugops.config import Settings, get_settings
from slugops.daily_plan import DailyPlanStore
from slugops.memory import MemoryStore
from slugops.notifications import due_reminders
from slugops.tools.calendar import get_calendar_context, get_free_blocks
from slugops.tools.dining import get_dininghall_menu
from slugops.tools.grounding import normalize_tool_status, utc_timestamp
from slugops.tools.news import get_news_for_topics
from slugops.tools.surf import get_surf_forecast
from slugops.tools.transit import estimate_travel_time
from slugops.tools.weather import get_weather


LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")
SENSITIVE_KEY_MARKERS = ("secret", "token", "password", "credential", "api_key", "apikey", "client_secret")


def get_morning_insight(
    date_text: str = "today",
    include_transit: bool = True,
    include_surf: bool = False,
    include_news: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = _resolve_day(date_text)
    preferences = _safe_preferences(MemoryStore(cfg.db_path).get_preferences())
    unavailable: list[dict[str, Any]] = []

    calendar_context = get_calendar_context(date_text=day, settings=cfg)
    events = calendar_context["events"]
    calendar_grounding = calendar_context["grounding"]
    free_blocks = [] if calendar_grounding["unavailable"] else get_free_blocks(date_text=day, settings=cfg, events=events)
    if calendar_grounding["unavailable"]:
        unavailable.append(_unavailable("calendar", calendar_grounding.get("reason", "Calendar data is unavailable.")))

    dining = get_dininghall_menu(
        hall=_first(preferences.get("preferred_dining_halls")),
        meal=_current_meal(),
        date_text=day,
        settings=cfg,
    )
    dining_grounding = _dining_grounding(dining)
    if dining_grounding["unavailable"]:
        unavailable.append(_unavailable("dining", dining_grounding.get("reason", "Dining menu data is unavailable.")))

    nutrition_goals = _nutrition_goals(preferences)
    dining_section, nutrition_section = _dining_and_nutrition(dining, preferences, nutrition_goals)
    unavailable.extend(nutrition_section.get("unavailable", []))

    weather = get_weather(date_text=day, settings=cfg)
    weather_grounding = normalize_tool_status(weather)
    if weather_grounding["unavailable"]:
        unavailable.append(_unavailable("weather", weather_grounding.get("reason", "Weather data is unavailable.")))

    transit_section: dict[str, Any] = {
        "enabled": include_transit,
        "summary": "Transit was not requested for this morning insight.",
        "options": [],
        "answer_constraints": {},
        "grounding": {},
    }
    if include_transit:
        origin = preferences.get("default_origin") or cfg.default_origin
        destination = cfg.default_destination
        estimate = estimate_travel_time(origin, destination, settings=cfg)
        transit_section = {
            "enabled": True,
            "origin": origin,
            "destination": destination,
            "summary": _transit_summary(estimate),
            "estimate": estimate,
            "options": estimate.get("options", []),
            "answer_constraints": estimate.get("answer_constraints", {}),
            "grounding": estimate.get("grounding", normalize_tool_status(estimate)),
        }
        if transit_section["grounding"].get("unavailable"):
            unavailable.append(_unavailable("transit", transit_section["grounding"].get("reason", "Transit data is unavailable.")))

    surf_section = None
    if include_surf:
        spot = _first(preferences.get("preferred_surf_spots")) or "Cowells / Main Beach"
        surf = get_surf_forecast(location=spot, date_text=day, settings=cfg)
        surf_section = surf
        surf_grounding = normalize_tool_status(surf)
        if surf_grounding["unavailable"]:
            unavailable.append(_unavailable("surf", surf_grounding.get("reason", "Surf data is unavailable.")))

    news_section = {
        "enabled": False,
        "topics": [],
        "articles": [],
        "summary": "News was not requested for this morning insight.",
        "grounding": {},
    }
    if include_news:
        news_section = get_news_for_topics(_as_list(preferences.get("preferred_news_topics")), settings=cfg)
        if news_section.get("grounding", {}).get("unavailable"):
            unavailable.append(_unavailable("news", news_section["grounding"].get("reason", "News search is unavailable.")))

    saved_plan = DailyPlanStore(cfg.db_path).get_daily_plan(day)
    result: dict[str, Any] = {
        "date": day,
        "generated_at": utc_timestamp(),
        "title": "Morning Insight",
        "schedule": {
            "events": _compact_events(events),
            "free_blocks": free_blocks[:6],
            "summary": _schedule_summary(events, free_blocks, calendar_grounding),
            "grounding": calendar_grounding,
        },
        "dining": dining_section,
        "nutrition_goals": nutrition_section,
        "weather": {
            "summary": weather.get("summary", ""),
            "forecast": weather,
            "grounding": weather.get("grounding", weather_grounding),
        },
        "transit": transit_section,
        "news": news_section,
        "reminders": due_reminders(channel="telegram", user_id=None, db_path=cfg.db_path),
        "saved_daily_plan": _compact_saved_plan(saved_plan),
        "preferences_used": _preferences_used(preferences),
        "unavailable": _dedupe_unavailable(unavailable),
        "answer_constraints": {
            "grounding_rule": "Only use facts present in this JSON.",
            "do_not_claim": [
                "Do not invent calendar events, dining items, nutrition facts, transit routes, weather details, or reminders.",
                "Do not invent news articles, article summaries, sources, publish times, or links.",
                "For news, do not claim full article contents were read; use only returned RSS metadata.",
                "Do not estimate calories, protein, fiber, allergens, or dietary tags from item names.",
                "Do not call scheduled transit realtime unless a returned transit row says confidence=realtime-adjusted.",
                "Label unavailable, stale, mock, or scheduled-only sources when their grounding says so.",
            ],
        },
    }
    if surf_section is not None:
        result["surf"] = surf_section
    return result


def _dining_and_nutrition(
    dining: dict[str, Any],
    preferences: dict[str, Any],
    goals: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    menus = _menus(dining)
    recommendations = _rank_items(menus, preferences, goals)[:5]
    nutrition_unavailable = []
    if goals and not any(_has_nutrition(item["item"]) for item in recommendations):
        nutrition_unavailable.append(
            _unavailable("nutrition", "Nutrition goals cannot be evaluated because returned dining items do not include nutrition facts.")
        )
    for recommendation in recommendations:
        if not _has_nutrition(recommendation["item"]):
            nutrition_unavailable.append(
                _unavailable(
                    "nutrition",
                    f"Nutrition facts are unavailable for {recommendation['item'].get('name')}.",
                    item=recommendation["item"].get("name"),
                )
            )

    dining_section = {
        "meal": _first_value(menus, "meal"),
        "hall": _first_value(menus, "hall"),
        "recommendations": [_public_recommendation(row) for row in recommendations],
        "nutrition_notes": _nutrition_notes(recommendations),
        "grounding": dining.get("grounding", _dining_grounding(dining)),
        "source": dining.get("source") or _first_value(menus, "source"),
        "raw": _compact_dining(dining),
    }
    nutrition_section = {
        "goals": goals,
        "progress": _goal_progress(recommendations, goals),
        "recommendations": [_nutrition_recommendation(row, goals) for row in recommendations if _has_nutrition(row["item"])],
        "unavailable": _dedupe_unavailable(nutrition_unavailable),
    }
    return dining_section, nutrition_section


def _rank_items(menus: list[dict[str, Any]], preferences: dict[str, Any], goals: dict[str, Any]) -> list[dict[str, Any]]:
    liked = _lower_terms(preferences.get("liked_foods"))
    disliked = _lower_terms(preferences.get("disliked_foods"))
    diets = _lower_terms(preferences.get("dietary_preferences")) | {str(goals.get("diet", "")).lower()}
    avoid_allergens = _lower_terms(goals.get("avoid_allergens") or preferences.get("avoid_allergens"))
    ranked = []
    for menu in menus:
        for item in menu.get("items", []):
            name = str(item.get("name") or "")
            lowered = name.lower()
            nutrition = item.get("nutrition") or {}
            tags = {str(tag).lower() for tag in item.get("dietary_tags", [])}
            allergens = {str(allergen).lower() for allergen in nutrition.get("allergens", [])}
            score = 0.0
            reasons = []
            if any(term in lowered for term in liked):
                score += 3
                reasons.append("matches liked foods")
            if any(term in lowered for term in disliked):
                score -= 5
                reasons.append("matches disliked foods")
            if diets and any(diet and (diet in tags or diet in lowered) for diet in diets):
                score += 2
                reasons.append("matches dietary preference")
            if avoid_allergens and any(allergen in " ".join(allergens | tags) for allergen in avoid_allergens):
                score -= 8
                reasons.append("contains avoided allergen")
            if nutrition:
                score += 1
                reasons.append("has nutrition facts")
                score += _goal_score(nutrition, goals)
            ranked.append({"menu": menu, "item": item, "score": score, "reasons": reasons or ["returned dining item"]})
    return sorted(ranked, key=lambda row: row["score"], reverse=True)


def _goal_score(nutrition: dict[str, Any], goals: dict[str, Any]) -> float:
    score = 0.0
    protein_goal = _number(goals.get("protein_g"))
    fiber_goal = _number(goals.get("fiber_g"))
    calorie_goal = _number(goals.get("calories"))
    if protein_goal and _number(nutrition.get("protein_g")):
        score += min(float(nutrition["protein_g"]) / protein_goal, 1.0) * 3
    if fiber_goal and _number(nutrition.get("fiber_g")):
        score += min(float(nutrition["fiber_g"]) / fiber_goal, 1.0) * 2
    if calorie_goal and _number(nutrition.get("calories")):
        score += 1
    return score


def _goal_progress(recommendations: list[dict[str, Any]], goals: dict[str, Any]) -> list[dict[str, Any]]:
    progress = []
    best_items = [row["item"] for row in recommendations if _has_nutrition(row["item"])]
    for goal_key, nutrition_key, unit in (
        ("protein_g", "protein_g", "g"),
        ("fiber_g", "fiber_g", "g"),
        ("calories", "calories", "calories"),
    ):
        target = _number(goals.get(goal_key))
        values = [
            _number((item.get("nutrition") or {}).get(nutrition_key))
            for item in best_items
            if _number((item.get("nutrition") or {}).get(nutrition_key)) is not None
        ]
        if target is None or not values:
            continue
        best_value = max(values)
        progress.append(
            {
                "goal": goal_key,
                "target": target,
                "unit": unit,
                "best_returned_item_value": best_value,
                "percent_of_goal": round((best_value / target) * 100, 1) if target else None,
            }
        )
    return progress


def _nutrition_goals(preferences: dict[str, Any]) -> dict[str, Any]:
    raw = preferences.get("nutrition_goals") if isinstance(preferences.get("nutrition_goals"), dict) else {}
    goals = {
        "protein_g": raw.get("protein_g") or preferences.get("daily_protein_goal_g"),
        "calories": raw.get("calories") or preferences.get("daily_calorie_goal"),
        "fiber_g": raw.get("fiber_g") or preferences.get("daily_fiber_goal_g"),
        "diet": raw.get("diet") or _first(preferences.get("dietary_preferences")),
        "avoid_allergens": raw.get("avoid_allergens") or preferences.get("avoid_allergens"),
    }
    return {key: value for key, value in goals.items() if value not in (None, [], {})}


def _public_recommendation(row: dict[str, Any]) -> dict[str, Any]:
    item = row["item"]
    nutrition = item.get("nutrition") or {}
    data = {
        "name": item.get("name"),
        "station": item.get("station"),
        "hall": row["menu"].get("hall"),
        "meal": row["menu"].get("meal"),
        "dietary_tags": item.get("dietary_tags", []),
        "score": round(row["score"], 2),
        "reasons": row["reasons"],
        "nutrition_available": bool(nutrition),
    }
    if nutrition:
        data["nutrition"] = {
            key: nutrition.get(key)
            for key in ("calories", "protein_g", "fiber_g", "allergens")
            if nutrition.get(key) not in (None, [], {})
        }
    return data


def _nutrition_recommendation(row: dict[str, Any], goals: dict[str, Any]) -> dict[str, Any]:
    item = row["item"]
    nutrition = item.get("nutrition") or {}
    return {
        "item": item.get("name"),
        "supports_goals": [
            goal
            for goal, key in (("protein_g", "protein_g"), ("fiber_g", "fiber_g"), ("calories", "calories"))
            if goals.get(goal) is not None and nutrition.get(key) is not None
        ],
        "nutrition": {
            key: nutrition.get(key)
            for key in ("calories", "protein_g", "fiber_g", "allergens")
            if nutrition.get(key) not in (None, [], {})
        },
    }


def _nutrition_notes(recommendations: list[dict[str, Any]]) -> list[str]:
    notes = []
    for row in recommendations:
        item = row["item"]
        nutrition = item.get("nutrition") or {}
        if nutrition:
            parts = []
            if nutrition.get("calories") is not None:
                parts.append(f"{nutrition['calories']} calories")
            if nutrition.get("protein_g") is not None:
                parts.append(f"{nutrition['protein_g']}g protein")
            if nutrition.get("fiber_g") is not None:
                parts.append(f"{nutrition['fiber_g']}g fiber")
            if parts:
                notes.append(f"{item.get('name')}: {', '.join(parts)}")
        else:
            notes.append(f"{item.get('name')}: nutrition facts unavailable")
    return notes


def _menus(dining: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(dining.get("menus"), list):
        return dining["menus"]
    if dining.get("items") is not None:
        return [dining]
    return []


def _compact_dining(dining: dict[str, Any]) -> dict[str, Any]:
    menus = _menus(dining)
    if menus:
        return {
            "date": dining.get("date") or _first_value(menus, "date"),
            "menus": [
                {
                    "hall": menu.get("hall"),
                    "meal": menu.get("meal"),
                    "date": menu.get("date"),
                    "source": menu.get("source"),
                    "is_stale": menu.get("is_stale"),
                    "items_count": len(menu.get("items", [])),
                }
                for menu in menus[:5]
            ],
        }
    return {key: dining.get(key) for key in ("date", "source", "unavailable", "message", "grounding") if key in dining}


def _dining_grounding(dining: dict[str, Any]) -> dict[str, Any]:
    if dining.get("unavailable"):
        return normalize_tool_status(dining)
    menus = dining.get("menus")
    if isinstance(menus, list) and menus:
        return normalize_tool_status(menus)
    return normalize_tool_status(dining)


def _compact_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if normalize_tool_status(events)["unavailable"]:
        return []
    return [
        {
            "title": event.get("title"),
            "start": event.get("start"),
            "end": event.get("end"),
            "location": event.get("location"),
            "source": event.get("source"),
            "provider_reason": event.get("provider_reason"),
            "grounding": event.get("grounding"),
        }
        for event in events[:10]
    ]


def _schedule_summary(events: list[dict[str, Any]], free_blocks: list[dict[str, Any]], grounding: dict[str, Any]) -> str:
    if grounding["unavailable"]:
        return "Calendar is unavailable, so SlugOps cannot verify today's schedule."
    return f"{len(events)} calendar event(s) and {len(free_blocks)} free block(s) found."


def _compact_saved_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    if not plan:
        return None
    return {
        "date": plan.get("date"),
        "status": plan.get("status"),
        "notes": plan.get("notes"),
        "user_request": _truncate(plan.get("user_request"), 240),
        "calendar_truth_rule": "Saved daily-plan prose is not evidence of calendar events. Calendar facts must come from schedule.events.",
    }


def _preferences_used(preferences: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "preferred_dining_halls",
        "dietary_preferences",
        "liked_foods",
        "disliked_foods",
        "nutrition_goals",
        "daily_calorie_goal",
        "daily_protein_goal_g",
        "daily_fiber_goal_g",
        "avoid_allergens",
        "default_origin",
        "preferred_surf_spots",
        "preferred_news_topics",
    )
    return {key: preferences.get(key) for key in keys if preferences.get(key) not in (None, [], {})}


def _safe_preferences(preferences: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in preferences.items() if not _looks_sensitive_key(key)}


def _looks_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(marker in normalized for marker in SENSITIVE_KEY_MARKERS)


def _resolve_day(date_text: str) -> str:
    return datetime.now(LOCAL_TIMEZONE).date().isoformat() if date_text == "today" else date_text


def _current_meal() -> str:
    hour = datetime.now(LOCAL_TIMEZONE).hour
    if hour < 10:
        return "breakfast"
    if hour < 15:
        return "lunch"
    return "dinner"


def _first(values: Any) -> Any:
    if isinstance(values, str):
        return values or None
    return values[0] if isinstance(values, list) and values else None


def _as_list(values: Any) -> list[Any]:
    if values is None:
        return []
    return values if isinstance(values, list) else [values]


def _transit_summary(estimate: dict[str, Any]) -> str:
    explicit_summary = estimate.get("recommendation") or estimate.get("summary")
    if explicit_summary:
        return str(explicit_summary)
    duration_labels = (
        ("walking_minutes", "walking"),
        ("bus_minutes", "bus"),
        ("ride_minutes", "ride"),
        ("recommended_buffer_minutes", "recommended buffer"),
        ("minutes", "travel"),
    )
    parts = []
    for key, label in duration_labels:
        value = estimate.get(key)
        if value is not None:
            parts.append(f"{label}: {value} min")
    return "; ".join(parts)


def _first_value(items: list[dict[str, Any]], key: str) -> Any:
    for item in items:
        value = item.get(key)
        if value is not None:
            return value
    return None


def _has_nutrition(item: dict[str, Any]) -> bool:
    return bool(item.get("nutrition"))


def _lower_terms(values: Any) -> set[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return set()
    return {str(value).lower() for value in values if str(value).strip()}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _unavailable(source: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {"source": source, "reason": reason, **extra}


def _dedupe_unavailable(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    deduped = []
    for item in items:
        key = tuple(sorted(item.items()))
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped


def _truncate(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "..."
