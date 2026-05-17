from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


UNAVAILABLE_SOURCES = ("unavailable", "error")


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_tool_status(result: Any, *, source: str | None = None, fetched_at: str | None = None) -> dict[str, Any]:
    """Return a compact grounding status for SlugOps live-data tool results."""
    if isinstance(result, list):
        if not result:
            return _status(source=source, fetched_at=fetched_at, ok=True, status="empty")
        child_statuses = [normalize_tool_status(item) for item in result]
        if all(item["unavailable"] for item in child_statuses):
            first = child_statuses[0]
            return _status(
                source=source or first.get("source"),
                fetched_at=fetched_at or first.get("fetched_at"),
                ok=False,
                status="unavailable",
                is_stale=any(bool(item.get("is_stale")) for item in child_statuses),
                reason=first.get("reason"),
            )
        sources = sorted({str(item.get("source")) for item in child_statuses if item.get("source")})
        status = "mock" if sources and all(item == "mock" for item in sources) else "ok"
        return _status(
            source=source or (",".join(sources) if sources else None),
            fetched_at=fetched_at,
            ok=True,
            status=status,
            is_stale=any(bool(item.get("is_stale")) for item in child_statuses),
        )

    if not isinstance(result, dict):
        return _status(source=source, fetched_at=fetched_at, ok=True, status="ok")

    result_source = source or _string_or_none(result.get("source"))
    result_fetched_at = fetched_at or _string_or_none(result.get("fetched_at"))
    is_stale = bool(result.get("is_stale"))
    unavailable = bool(result.get("unavailable")) or _source_is_unavailable(result_source)
    reason = (
        result.get("reason")
        or result.get("unavailable_reason")
        or result.get("error")
        or result.get("message")
    )
    if unavailable:
        return _status(
            source=result_source,
            fetched_at=result_fetched_at,
            ok=False,
            status="unavailable",
            is_stale=is_stale,
            reason=_string_or_none(reason),
        )
    if result_source == "mock":
        status = "mock"
    elif is_stale:
        status = "stale"
    else:
        status = "ok"
    return _status(
        source=result_source,
        fetched_at=result_fetched_at,
        ok=True,
        status=status,
        is_stale=is_stale,
        reason=_string_or_none(reason) if is_stale else None,
    )


def with_grounding(result: dict[str, Any], *, source: str | None = None, fetched_at: str | None = None) -> dict[str, Any]:
    grounding = normalize_tool_status(result, source=source, fetched_at=fetched_at)
    result.setdefault("ok", grounding["ok"])
    result.setdefault("unavailable", grounding["unavailable"])
    if grounding.get("source") is not None:
        result.setdefault("source", grounding["source"])
    if grounding.get("fetched_at") is not None:
        result.setdefault("fetched_at", grounding["fetched_at"])
    result["grounding"] = grounding
    return result


def _status(
    *,
    source: str | None,
    fetched_at: str | None,
    ok: bool,
    status: str,
    is_stale: bool = False,
    reason: str | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "ok": ok,
        "unavailable": not ok,
        "status": status,
        "source": source,
        "fetched_at": fetched_at,
        "is_stale": is_stale,
    }
    if reason:
        data["reason"] = reason
    return data


def _source_is_unavailable(source: str | None) -> bool:
    if not source:
        return False
    return any(source == marker or source.endswith(f"-{marker}") for marker in UNAVAILABLE_SOURCES)


def _string_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
