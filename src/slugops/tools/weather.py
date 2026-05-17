from __future__ import annotations

from datetime import date
from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import json_dumps, log_tool
from slugops.providers.weather_provider import get_weather_provider
from slugops.tools.grounding import utc_timestamp, with_grounding


def get_weather(location: str = "UCSC", date_text: str = "today", settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = date.today().isoformat() if date_text == "today" else date_text
    try:
        result = get_weather_provider(cfg).daily(location, day)
        result.setdefault("fetched_at", utc_timestamp())
        with_grounding(result)
        log_tool("weather.get_weather", {"location": location, "date": day}, result.get("summary", ""), True, db_path=cfg.db_path)
        return result
    except Exception as exc:
        log_tool("weather.get_weather", {"location": location, "date": day}, "weather lookup failed", False, str(exc), cfg.db_path)
        return with_grounding({"location": location, "date": day, "summary": "Weather unavailable.", "source": "error", "error": str(exc), "fetched_at": utc_timestamp()})


def get_weather_at_time(
    location: str = "UCSC",
    datetime_text: str = "",
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        result = get_weather_provider(cfg).hourly(location, datetime_text)
        result.setdefault("fetched_at", utc_timestamp())
        with_grounding(result)
        log_tool("weather.get_weather_at_time", {"location": location, "datetime": datetime_text}, json_dumps(result), True, db_path=cfg.db_path)
        return result
    except Exception as exc:
        log_tool("weather.get_weather_at_time", {"location": location, "datetime": datetime_text}, "weather lookup failed", False, str(exc), cfg.db_path)
        return with_grounding({"location": location, "datetime": datetime_text, "summary": "Weather unavailable.", "source": "error", "error": str(exc), "fetched_at": utc_timestamp()})
