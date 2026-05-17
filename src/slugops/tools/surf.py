from __future__ import annotations

import json
from datetime import date
from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import connect, json_dumps, log_tool, utc_now
from slugops.providers.surf_provider import get_surf_provider
from slugops.tools.grounding import utc_timestamp, with_grounding


def get_surf_forecast(
    location: str = "Cowells / Main Beach",
    date_text: str = "today",
    latitude: float | None = None,
    longitude: float | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = date.today().isoformat() if date_text == "today" else date_text
    cached = _read_cached_forecast(location, day, cfg)
    if cached is not None:
        with_grounding(cached)
        log_tool("surf.get_surf_forecast", {"location": location, "date": day, "cache": True}, cached.get("quality", ""), True, db_path=cfg.db_path)
        return cached
    try:
        result = get_surf_provider(cfg).forecast(location, day, latitude=latitude, longitude=longitude)
    except Exception as exc:
        result = {
            "location": location,
            "date": day,
            "quality": "Surf forecast unavailable; do not infer surf quality without live data.",
            "source": "unavailable",
            "error": str(exc),
            "fetched_at": utc_timestamp(),
        }
        with_grounding(result)
        log_tool("surf.get_surf_forecast", {"location": location, "date": day, "cache": False}, result["quality"], False, str(exc), db_path=cfg.db_path)
        return result
    result.setdefault("fetched_at", utc_timestamp())
    with_grounding(result)
    _write_cached_forecast(location, day, result, cfg)
    log_tool("surf.get_surf_forecast", {"location": location, "date": day, "cache": False}, result.get("quality", ""), True, db_path=cfg.db_path)
    return result


def _read_cached_forecast(location: str, day: str, settings: Settings) -> dict[str, Any] | None:
    with connect(settings.db_path) as conn:
        row = conn.execute(
            "SELECT payload_json FROM surf_cache WHERE location = ? AND date = ?",
            (location, day),
        ).fetchone()
    return json.loads(row["payload_json"]) if row else None


def _write_cached_forecast(location: str, day: str, payload: dict[str, Any], settings: Settings) -> None:
    with connect(settings.db_path) as conn:
        conn.execute(
            """
            INSERT INTO surf_cache (location, date, payload_json, fetched_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(location, date) DO UPDATE SET
              payload_json = excluded.payload_json,
              fetched_at = excluded.fetched_at
            """,
            (location, day, json_dumps(payload), utc_now()),
        )
