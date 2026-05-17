from __future__ import annotations

import json
import re
from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import connect, log_tool, utc_now
from slugops.providers.dining_provider import canonical_hall
from slugops.tools.grounding import with_grounding


_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def sync_dining_rag(
    date_text: str = "today",
    settings: Settings | None = None,
    hall: str | None = None,
    meal: str | None = None,
) -> dict[str, Any]:
    from slugops.tools.dining import _today

    cfg = settings or get_settings()
    day = _today(date_text)
    selected_hall = canonical_hall(hall)
    selected_meal = meal.lower() if meal else None
    with connect(cfg.db_path) as conn:
        menu_filters = ["m.date = ?"]
        params: list[Any] = [day]
        if selected_hall:
            menu_filters.append("m.hall = ?")
            params.append(selected_hall)
        if selected_meal:
            menu_filters.append("m.meal = ?")
            params.append(selected_meal)
        where = " AND ".join(menu_filters)
        menu_rows = conn.execute(f"SELECT m.id FROM dining_menus m WHERE {where}", params).fetchall()
        menu_ids = [row["id"] for row in menu_rows]
        if not menu_ids:
            _delete_orphan_documents(conn)
            return {"synced": 0, "menus": 0, "date": day, "hall": selected_hall, "meal": selected_meal}
        placeholders = ",".join("?" for _ in menu_ids)
        existing_docs = conn.execute(
            f"""
            SELECT d.id
            FROM dining_item_documents d
            JOIN dining_items i ON i.id = d.item_id
            WHERE i.menu_id IN ({placeholders})
            """,
            menu_ids,
        ).fetchall()
        _delete_documents(conn, [row["id"] for row in existing_docs])
        item_rows = conn.execute(
            f"""
            SELECT
              i.id AS item_id,
              i.name,
              i.station,
              i.dietary_tags_json,
              i.nutrition_url,
              i.nutrition_ref_json,
              i.nutrition_json,
              m.hall,
              m.meal,
              m.date,
              m.source,
              m.fetched_at,
              m.is_stale,
              m.unavailable_reason
            FROM dining_items i
            JOIN dining_menus m ON m.id = i.menu_id
            WHERE i.menu_id IN ({placeholders})
            """,
            menu_ids,
        ).fetchall()
        synced = 0
        now = utc_now()
        for row in item_rows:
            metadata = _metadata(row)
            document = _document_text(row, metadata)
            conn.execute(
                """
                INSERT INTO dining_item_documents
                  (item_id, hall, meal, date, title, document, metadata_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                  hall = excluded.hall,
                  meal = excluded.meal,
                  date = excluded.date,
                  title = excluded.title,
                  document = excluded.document,
                  metadata_json = excluded.metadata_json,
                  updated_at = excluded.updated_at
                """,
                (
                    row["item_id"],
                    row["hall"],
                    row["meal"],
                    row["date"],
                    row["name"],
                    document,
                    json.dumps(metadata, sort_keys=True),
                    now,
                ),
            )
            synced += 1
        _delete_orphan_documents(conn)
        conn.execute("INSERT INTO dining_item_fts(dining_item_fts) VALUES('rebuild')")
    return {"synced": synced, "menus": len(menu_ids), "date": day, "hall": selected_hall, "meal": selected_meal}


def retrieve_dining_context(
    query: str,
    date_text: str = "today",
    settings: Settings | None = None,
    hall: str | None = None,
    meal: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    from slugops.tools.dining import _has_menu_rows_for_day, _today, refresh_dining_menus

    cfg = settings or get_settings()
    day = _today(date_text)
    selected_hall = canonical_hall(hall)
    selected_meal = meal.lower() if meal else None
    if not _has_menu_rows_for_day(cfg, day):
        refresh_dining_menus(day, cfg, hall=selected_hall, meal=selected_meal, include_nutrition=False)
    sync = sync_dining_rag(day, cfg, hall=selected_hall, meal=selected_meal)
    query_text = query.strip()
    if not query_text:
        raise ValueError("retrieve_dining_context requires a non-empty query.")
    fts_query = _fts_query(query_text)
    excluded_terms = _excluded_terms(query_text)
    with connect(cfg.db_path) as conn:
        rows = _search_fts(conn, fts_query, day, selected_hall, selected_meal, max(1, min(limit, 25))) if fts_query else []
        if not rows:
            rows = _search_like(conn, query_text, day, selected_hall, selected_meal, max(1, min(limit, 25)))
    if excluded_terms:
        rows = [row for row in rows if not _contains_excluded(row, excluded_terms)]
    results = [_result_from_row(row) for row in rows]
    result: dict[str, Any] = {
        "query": query_text,
        "date": day,
        "hall": selected_hall,
        "meal": selected_meal,
        "retrieval": "sqlite_fts5",
        "synced": sync,
        "results": results,
        "count": len(results),
        "answer_constraints": [
            "Use only returned results for dining item, nutrition, allergen, and dietary-tag claims.",
            "Do not infer nutrition facts when a result has empty nutrition.",
            "Label stale dining results when is_stale is true.",
        ],
    }
    with_grounding(result)
    log_tool(
        "dining.retrieve_dining_context",
        {"query": query_text, "date": day, "hall": selected_hall, "meal": selected_meal, "limit": limit},
        f"Returned {len(results)} dining retrieval results",
        bool(results),
        db_path=cfg.db_path,
    )
    return result


def _search_fts(conn, fts_query: str, day: str, hall: str | None, meal: str | None, limit: int):
    filters = ["d.date = ?"]
    params: list[Any] = [fts_query, day]
    if hall:
        filters.append("d.hall = ?")
        params.append(hall)
    if meal:
        filters.append("d.meal = ?")
        params.append(meal)
    params.append(limit)
    return conn.execute(
        f"""
        SELECT d.*, bm25(dining_item_fts) AS rank
        FROM dining_item_fts
        JOIN dining_item_documents d ON d.id = dining_item_fts.rowid
        WHERE dining_item_fts MATCH ? AND {' AND '.join(filters)}
        ORDER BY rank ASC
        LIMIT ?
        """,
        params,
    ).fetchall()


def _search_like(conn, query: str, day: str, hall: str | None, meal: str | None, limit: int):
    terms = _tokens(query)
    if not terms:
        return []
    filters = ["date = ?"]
    params: list[Any] = [day]
    for term in terms:
        filters.append("lower(document || ' ' || title) LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(term.lower())}%")
    if hall:
        filters.append("hall = ?")
        params.append(hall)
    if meal:
        filters.append("meal = ?")
        params.append(meal)
    params.append(limit)
    return conn.execute(
        f"""
        SELECT *, 0.0 AS rank
        FROM dining_item_documents
        WHERE {' AND '.join(filters)}
        ORDER BY title ASC
        LIMIT ?
        """,
        params,
    ).fetchall()


def _metadata(row) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "hall": row["hall"],
        "meal": row["meal"],
        "date": row["date"],
        "name": row["name"],
        "station": row["station"],
        "dietary_tags": _loads(row["dietary_tags_json"], []),
        "nutrition_url": row["nutrition_url"],
        "nutrition_ref": _loads(row["nutrition_ref_json"], {}),
        "nutrition": _loads(row["nutrition_json"], {}),
        "source": row["source"],
        "fetched_at": row["fetched_at"],
        "is_stale": bool(row["is_stale"]),
        "unavailable_reason": row["unavailable_reason"],
    }


def _document_text(row, metadata: dict[str, Any]) -> str:
    parts = [
        metadata["name"],
        f"hall {metadata['hall']}",
        f"meal {metadata['meal']}",
        f"station {metadata.get('station') or 'unknown'}",
    ]
    tags = metadata.get("dietary_tags") or []
    if tags:
        parts.append("dietary tags " + " ".join(str(tag) for tag in tags))
    nutrition = metadata.get("nutrition") or {}
    if nutrition:
        parts.append("nutrition " + _nutrition_text(nutrition))
    nutrition_ref = metadata.get("nutrition_ref") or {}
    if nutrition_ref:
        parts.append("nutrition reference " + " ".join(str(value) for value in nutrition_ref.values() if value))
    return ". ".join(part for part in parts if part)


def _nutrition_text(nutrition: dict[str, Any]) -> str:
    parts = []
    for key, value in nutrition.items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, list):
            parts.append(f"{key} {' '.join(str(item) for item in value)}")
        else:
            parts.append(f"{key} {value}")
    return " ".join(parts)


def _result_from_row(row) -> dict[str, Any]:
    metadata = json.loads(row["metadata_json"])
    result = {
        "score": row["rank"],
        "item_id": metadata["item_id"],
        "name": metadata["name"],
        "hall": metadata["hall"],
        "meal": metadata["meal"],
        "date": metadata["date"],
        "station": metadata.get("station"),
        "dietary_tags": metadata.get("dietary_tags", []),
        "nutrition": metadata.get("nutrition", {}),
        "nutrition_ref": metadata.get("nutrition_ref", {}),
        "nutrition_url": metadata.get("nutrition_url"),
        "source": metadata.get("source"),
        "fetched_at": metadata.get("fetched_at"),
        "is_stale": metadata.get("is_stale", False),
        "unavailable_reason": metadata.get("unavailable_reason"),
        "document": row["document"],
    }
    with_grounding(result)
    return result


def _delete_documents(conn, document_ids: list[int]) -> None:
    if not document_ids:
        return
    placeholders = ",".join("?" for _ in document_ids)
    conn.execute(f"DELETE FROM dining_item_documents WHERE id IN ({placeholders})", document_ids)


def _delete_orphan_documents(conn) -> None:
    rows = conn.execute(
        """
        SELECT d.id
        FROM dining_item_documents d
        LEFT JOIN dining_items i ON i.id = d.item_id
        WHERE i.id IS NULL
        """
    ).fetchall()
    _delete_documents(conn, [row["id"] for row in rows])


def _fts_query(query: str) -> str:
    terms = _tokens(query)
    if not terms:
        return ""
    return " OR ".join(f"{term}*" for term in terms)


def _tokens(query: str) -> list[str]:
    ignored = {"and", "or", "the", "for", "with", "at", "a", "an", "food", "foods", "option", "options", "free", "without", "no"}
    excluded = set(_excluded_terms(query))
    return [match.group(0).lower() for match in _TOKEN_RE.finditer(query) if match.group(0).lower() not in ignored | excluded]


def _excluded_terms(query: str) -> list[str]:
    lowered = query.lower()
    terms = []
    patterns = (
        r"\b([a-z0-9_]+)\s*-\s*free\b",
        r"\b([a-z0-9_]+)\s+free\b",
        r"\bwithout\s+([a-z0-9_]+)\b",
        r"\bno\s+([a-z0-9_]+)\b",
    )
    for pattern in patterns:
        terms.extend(match.group(1) for match in re.finditer(pattern, lowered))
    return sorted(set(terms))


def _contains_excluded(row, excluded_terms: list[str]) -> bool:
    text = f"{row['title']} {row['document']}".lower()
    return any(re.search(rf"\b{re.escape(term)}\b", text) for term in excluded_terms)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default
