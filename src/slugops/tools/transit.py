from __future__ import annotations

from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import json_dumps, log_tool
from slugops.providers.transit_provider import get_transit_provider, refresh_gtfs
from slugops.tools.grounding import utc_timestamp, with_grounding


def plan_bus_trip(
    origin: str,
    destination: str,
    arrive_by: str | None = None,
    depart_at: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    result = get_transit_provider(cfg).plan_bus_trip(origin, destination, arrive_by, depart_at)
    result.setdefault("fetched_at", utc_timestamp())
    if "error" in result:
        result.setdefault("unavailable", True)
    with_grounding(result)
    _add_transit_answer_constraints(result, tool="transit_trip")
    success = "error" not in result
    log_tool("transit.plan_bus_trip", {"origin": origin, "destination": destination, "arrive_by": arrive_by, "depart_at": depart_at}, result["recommendation"], success, result.get("error"), db_path=cfg.db_path)
    return result


def get_next_buses(stop: str, route: str | None = None, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    result = get_transit_provider(cfg).get_next_buses(stop, route)
    result.setdefault("fetched_at", utc_timestamp())
    with_grounding(result)
    _add_transit_answer_constraints(result, tool="next_buses")
    log_tool("transit.get_next_buses", {"stop": stop, "route": route}, json_dumps(result), True, db_path=cfg.db_path)
    return result


def estimate_travel_time(origin: str, destination: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    result = get_transit_provider(cfg).estimate_travel_time(origin, destination)
    result.setdefault("fetched_at", utc_timestamp())
    with_grounding(result)
    _add_transit_answer_constraints(result, tool="transit_estimate")
    log_tool("transit.estimate_travel_time", {"origin": origin, "destination": destination}, json_dumps(result), True, db_path=cfg.db_path)
    return result


def refresh_transit_data(settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        result = refresh_gtfs(cfg)
    except Exception as exc:
        result = {"refreshed": False, "source": "gtfs-static", "error": str(exc), "unavailable": True, "fetched_at": utc_timestamp()}
        with_grounding(result)
        log_tool("transit.refresh_transit_data", {"url": cfg.gtfs_url}, "transit refresh failed", False, str(exc), db_path=cfg.db_path)
        return result
    result.setdefault("fetched_at", utc_timestamp())
    with_grounding(result)
    log_tool("transit.refresh_transit_data", {"url": cfg.gtfs_url}, f"Cached GTFS feed with {result['stops']} stops", True, db_path=cfg.db_path)
    return result


def _add_transit_answer_constraints(result: dict[str, Any], *, tool: str) -> None:
    realtime_status = (result.get("realtime") or {}).get("status")
    source = str(result.get("source") or "")
    has_trip_options = bool(result.get("options"))
    has_next_buses = bool(result.get("next_buses"))
    constraints = {
        "tool": tool,
        "grounding_rule": "Only state transit facts that appear in this JSON result.",
        "time_claim_rule": _time_claim_rule(realtime_status),
        "do_not_claim": [
            "Do not name or recommend any transit app unless this JSON explicitly names it.",
            "Do not say real-time, live, delayed, early, or on-time unless realtime.status is ok and the specific returned row is realtime-adjusted.",
            "Do not infer service frequency or headways from a small list of returned departures.",
            "Do not invent intermediate stops, downstream stops, alighting stops, route direction, or walking directions.",
            "Do not invent total trip time unless this JSON includes ride_minutes, walking_minutes, or another explicit duration.",
            "Do not add generic safety/travel tips as if they came from SlugOps.",
        ],
    }
    if realtime_status == "ok":
        constraints["schedule_label"] = "realtime-adjusted only where confidence says realtime-adjusted"
        constraints["realtime_available"] = True
    elif source == "gtfs-static" or realtime_status == "not-configured":
        constraints["schedule_label"] = "scheduled"
        constraints["realtime_available"] = False
    else:
        constraints["schedule_label"] = "scheduled unless a row says realtime-adjusted"
        constraints["realtime_available"] = False
    if tool == "next_buses" and has_next_buses:
        constraints["allowed_summary"] = "You may summarize returned upcoming departures for the resolved stop. Do not turn them into a route plan unless transit_trip also returned matching options."
    if tool == "transit_trip" and not has_trip_options:
        constraints["allowed_summary"] = "No scheduled route option was returned. Say that SlugOps could not verify a trip instead of describing a bus ride."
    if tool == "transit_trip" and has_trip_options:
        constraints["allowed_summary"] = "You may describe only the returned options, including their returned boarding_stop, alighting_stop, departure, arrival, and ride_minutes."
    result["answer_constraints"] = constraints


def _time_claim_rule(realtime_status: Any) -> str:
    if realtime_status == "ok":
        return "Use scheduled times unless a returned row has confidence=realtime-adjusted; only those rows may be called realtime-adjusted."
    return "Use scheduled times only. Realtime is not available from this result."
