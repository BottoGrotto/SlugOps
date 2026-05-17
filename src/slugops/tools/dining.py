from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import connect, log_tool, utc_now
from slugops.providers.dining_provider import canonical_hall, dining_hall_keys, get_dining_provider
from slugops.tools.grounding import normalize_tool_status, with_grounding


def _today(date_text: str) -> str:
    return date.today().isoformat() if date_text == "today" else date_text


def refresh_dining_menus(
    date_text: str = "today",
    settings: Settings | None = None,
    hall: str | None = None,
    meal: str | None = None,
    include_nutrition: bool | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = _today(date_text)
    selected_hall = canonical_hall(hall)
    selected_meal = meal.lower() if meal else None
    fetch_nutrition = cfg.dining_fetch_nutrition if include_nutrition is None else include_nutrition
    provider = get_dining_provider(cfg)
    failures: list[str] = []
    returned_keys: set[tuple[str, str, str]] = set()
    rag_scopes: set[tuple[str, str]] = set()
    locations = []
    menus = []
    try:
        locations = provider.discover_locations()
    except Exception as exc:
        failures.append(str(exc))
    if locations:
        try:
            menus = provider.fetch_menus(
                day,
                hall=selected_hall,
                meal=selected_meal,
                include_nutrition=fetch_nutrition,
            )
            failures.extend(getattr(provider, "last_errors", []))
        except Exception as exc:
            failures.append(str(exc))
    elif not failures:
        failures.append("No dining locations discovered.")
    with connect(cfg.db_path) as conn:
        for location in locations:
            conn.execute(
                """
                INSERT INTO dining_locations (name, location_num, source_url, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                  location_num = excluded.location_num,
                  source_url = excluded.source_url,
                  enabled = excluded.enabled,
                  updated_at = excluded.updated_at
                """,
                (location.name, location.location_num, location.source_url, int(location.enabled), utc_now()),
            )
        for menu in menus:
            returned_keys.add((menu["hall"], menu["meal"], menu["date"]))
            conn.execute(
                """
                INSERT INTO dining_menus
                  (hall, meal, date, source, fetched_at, summary, source_url, is_stale, unavailable_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL)
                ON CONFLICT(hall, meal, date) DO UPDATE SET
                  source = excluded.source,
                  fetched_at = excluded.fetched_at,
                  summary = excluded.summary,
                  source_url = excluded.source_url,
                  is_stale = 0,
                  unavailable_reason = NULL
                """,
                (
                    menu["hall"],
                    menu["meal"],
                    menu["date"],
                    menu["source"],
                    utc_now(),
                    menu.get("summary"),
                    menu.get("source_url"),
                ),
            )
            menu_id = conn.execute(
                "SELECT id FROM dining_menus WHERE hall = ? AND meal = ? AND date = ?",
                (menu["hall"], menu["meal"], menu["date"]),
            ).fetchone()["id"]
            rag_scopes.add((menu["hall"], menu["meal"]))
            conn.execute("DELETE FROM dining_items WHERE menu_id = ?", (menu_id,))
            conn.executemany(
                """
                INSERT INTO dining_items
                  (menu_id, name, station, dietary_tags_json, nutrition_url, nutrition_ref_json, nutrition_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        menu_id,
                        item["name"],
                        item.get("station"),
                        json.dumps(item.get("dietary_tags", [])),
                        item.get("nutrition_url"),
                        json.dumps(item.get("nutrition_ref") or {}),
                        json.dumps(item.get("nutrition") or {}),
                    )
                    for item in menu["items"]
                ],
            )
        if returned_keys:
            stale_reason = "; ".join(failures) if failures else "Menu was omitted from the latest UCSC refresh."
            existing_query = "SELECT hall, meal, date FROM dining_menus WHERE date = ?"
            existing_params: list[Any] = [day]
            if selected_hall:
                existing_query += " AND hall = ?"
                existing_params.append(selected_hall)
            if selected_meal:
                existing_query += " AND meal = ?"
                existing_params.append(selected_meal)
            existing_rows = conn.execute(existing_query, existing_params).fetchall()
            for row in existing_rows:
                key = (row["hall"], row["meal"], row["date"])
                if key not in returned_keys:
                    conn.execute(
                        """
                        UPDATE dining_menus
                        SET is_stale = 1, unavailable_reason = ?
                        WHERE hall = ? AND meal = ? AND date = ?
                        """,
                        (stale_reason, row["hall"], row["meal"], row["date"]),
                    )
    if rag_scopes:
        from slugops.tools.dining_rag import sync_dining_rag

        for rag_hall, rag_meal in rag_scopes:
            sync_dining_rag(day, cfg, hall=rag_hall, meal=rag_meal)
    success = bool(menus) or not failures
    summary = f"Cached {len(menus)} menus from {len(locations)} locations"
    if failures:
        summary += f"; failures: {'; '.join(failures)[:500]}"
    log_tool(
        "dining.refresh_dining_menus",
        {"date": day, "hall": selected_hall, "meal": selected_meal, "include_nutrition": fetch_nutrition},
        summary,
        success,
        "; ".join(failures) or None,
        db_path=cfg.db_path,
    )
    return {
        "date": day,
        "count": len(menus),
        "locations": len(locations),
        "source": cfg.dining_provider,
        "fetched_at": utc_now(),
        "ok": success,
        "unavailable": not success,
        "include_nutrition": fetch_nutrition,
        "errors": failures,
        "grounding": normalize_tool_status(
            {
                "source": cfg.dining_provider,
                "fetched_at": utc_now(),
                "unavailable": not success,
                "error": "; ".join(failures) if failures else None,
            }
        ),
    }


def get_dininghall_menu(
    hall: str | None = None,
    meal: str | None = None,
    date_text: str = "today",
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    day = _today(date_text)
    selected_hall = canonical_hall(hall)
    selected_meal = meal.lower() if meal else None
    rows = _query_menu_rows(cfg, day, selected_hall, selected_meal)
    if not rows:
        refresh_result = refresh_dining_menus(day, cfg, hall=selected_hall, meal=selected_meal)
        rows = _query_menu_rows(cfg, day, selected_hall, selected_meal)
        if not rows and refresh_result.get("errors"):
            rows = _query_latest_cached_rows(cfg, selected_hall, selected_meal)
    menus = _rows_to_menus(cfg, rows, requested_date=day)
    if not menus:
        result = {
            "date": day,
            "menus": [],
            "source": cfg.dining_provider,
            "is_stale": False,
            "unavailable": True,
            "message": "Dining menu cache is empty and live UCSC dining data is unavailable.",
        }
        with_grounding(result)
        log_tool("dining.get_dininghall_menu", {"hall": hall, "meal": meal, "date": day}, "No dining menus available", False, db_path=cfg.db_path)
        return result
    result = menus[0] if len(menus) == 1 else {"date": day, "menus": menus}
    if "menus" in result:
        result["grounding"] = normalize_tool_status(result["menus"])
        result["ok"] = result["grounding"]["ok"]
        result["unavailable"] = result["grounding"]["unavailable"]
    else:
        with_grounding(result)
    log_tool("dining.get_dininghall_menu", {"hall": hall, "meal": meal, "date": day}, f"Returned {len(menus)} menus", True, db_path=cfg.db_path)
    return result


def get_dining_hall_keys() -> dict[str, Any]:
    return {
        "preference_key": "preferred_dining_halls",
        "usage": "Use any key or accepted value as a dining_menu hall argument or preferred_dining_halls value.",
        "halls": dining_hall_keys(),
    }


def _query_menu_rows(cfg: Settings, day: str, hall: str | None, meal: str | None):
    query = "SELECT * FROM dining_menus WHERE date = ?"
    params: list[Any] = [day]
    if hall:
        query += " AND hall = ?"
        params.append(hall)
    if meal:
        query += " AND meal = ?"
        params.append(meal)
    with connect(cfg.db_path) as conn:
        return conn.execute(query, params).fetchall()


def _query_latest_cached_rows(cfg: Settings, hall: str | None, meal: str | None):
    filters = []
    params: list[Any] = []
    if hall:
        filters.append("hall = ?")
        params.append(hall)
    if meal:
        filters.append("meal = ?")
        params.append(meal)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    query = f"""
        SELECT * FROM dining_menus
        WHERE date = (SELECT max(date) FROM dining_menus {where})
    """
    if hall:
        query += " AND hall = ?"
        params.append(hall)
    if meal:
        query += " AND meal = ?"
        params.append(meal)
    with connect(cfg.db_path) as conn:
        return conn.execute(query, params).fetchall()


def _rows_to_menus(cfg: Settings, rows, requested_date: str) -> list[dict[str, Any]]:
    menus: list[dict[str, Any]] = []
    with connect(cfg.db_path) as conn:
        for row in rows:
            items = conn.execute(
                """
                SELECT name, station, dietary_tags_json, nutrition_url, nutrition_ref_json, nutrition_json
                FROM dining_items
                WHERE menu_id = ?
                """,
                (row["id"],),
            ).fetchall()
            is_stale = bool(row["is_stale"]) or row["date"] != requested_date
            menu = {
                    "hall": row["hall"],
                    "meal": row["meal"],
                    "date": row["date"],
                    "requested_date": requested_date,
                    "source": row["source"],
                    "source_url": row["source_url"],
                    "fetched_at": row["fetched_at"],
                    "is_stale": is_stale,
                    "unavailable_reason": row["unavailable_reason"],
                    "summary": row["summary"],
                    "items": [
                        {
                            "name": item["name"],
                            "station": item["station"],
                            "dietary_tags": json.loads(item["dietary_tags_json"]),
                            "nutrition_url": item["nutrition_url"],
                            "nutrition_ref": json.loads(item["nutrition_ref_json"]),
                            "nutrition": json.loads(item["nutrition_json"]),
                        }
                        for item in items
                    ],
                }
            with_grounding(menu)
            menus.append(menu)
    return menus


def find_food_item(
    item: str,
    date_text: str = "today",
    settings: Settings | None = None,
    hall: str | None = None,
    meal: str | None = None,
) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    day = _today(date_text)
    selected_hall = canonical_hall(hall)
    selected_meal = meal.lower() if meal else None
    pattern = f"%{_escape_like(item.lower())}%"
    with connect(cfg.db_path) as conn:
        rows = _query_food_rows(conn, day, pattern, selected_hall, selected_meal)
    if not rows:
        if selected_hall or selected_meal:
            refresh_dining_menus(day, cfg, hall=selected_hall, meal=selected_meal, include_nutrition=False)
            with connect(cfg.db_path) as conn:
                rows = _query_food_rows(conn, day, pattern, selected_hall, selected_meal)
    results = []
    for row in rows:
        result = dict(row) | {
            "dietary_tags": json.loads(row["dietary_tags_json"]),
            "nutrition_ref": json.loads(row["nutrition_ref_json"]),
            "nutrition": json.loads(row["nutrition_json"]),
        }
        with_grounding(result)
        results.append(result)
    return results


def _query_food_rows(conn, day: str, pattern: str, hall: str | None, meal: str | None):
    query = """
        SELECT
          m.hall,
          m.meal,
          i.name,
          i.station,
          i.dietary_tags_json,
          i.nutrition_url,
          i.nutrition_ref_json,
          i.nutrition_json,
          m.is_stale,
          m.source,
          m.fetched_at,
          m.unavailable_reason
        FROM dining_items i
        JOIN dining_menus m ON m.id = i.menu_id
        WHERE m.date = ? AND lower(i.name) LIKE ? ESCAPE '\\'
    """
    params: list[Any] = [day, pattern]
    if hall:
        query += " AND m.hall = ?"
        params.append(hall)
    if meal:
        query += " AND m.meal = ?"
        params.append(meal)
    return conn.execute(query, params).fetchall()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _has_menu_rows_for_day(cfg: Settings, day: str) -> bool:
    with connect(cfg.db_path) as conn:
        row = conn.execute("SELECT 1 FROM dining_menus WHERE date = ? LIMIT 1", (day,)).fetchone()
    return row is not None


def get_open_dining_halls(time: str = "now", settings: Settings | None = None) -> list[str]:
    hour = datetime.now().hour if time == "now" else int(time.split(":", 1)[0])
    if 7 <= hour <= 20:
        return ["Cowell/Stevenson", "Crown/Merrill", "Porter/Kresge"]
    return []


def summarize_menu(hall: str, meal: str, date_text: str = "today", settings: Settings | None = None) -> str:
    menu = get_dininghall_menu(hall, meal, date_text, settings)
    items = ", ".join(item["name"] for item in menu.get("items", [])[:5])
    return f"{menu.get('hall', hall)} {meal}: {items}"


def search_food_items(query: str, settings: Settings | None = None) -> list[dict[str, Any]]:
    return find_food_item(query, settings=settings)


def rank_dining_halls(context: dict[str, Any]) -> list[dict[str, Any]]:
    preferences = context.get("preferences", {})
    preferred = set(preferences.get("preferred_dining_halls", []))
    menus = context.get("dining", {}).get("menus", [])
    rankings = []
    for menu in menus:
        score = 2 if menu["hall"] in preferred else 1
        score += len(menu.get("items", [])) / 10
        rankings.append({"hall": menu["hall"], "meal": menu["meal"], "score": score})
    return sorted(rankings, key=lambda item: item["score"], reverse=True)


def recommend_meal(context: dict[str, Any]) -> dict[str, Any]:
    rankings = rank_dining_halls(context)
    if not rankings:
        return {"recommendation": "Eat before a tight travel block if you can; dining data is unavailable."}
    top = rankings[0]
    return {
        "recommendation": f"{top['hall']} is the best current dining fit for {top['meal']}.",
        "reason": "It matches saved preferences and has enough options for a practical meal.",
    }
