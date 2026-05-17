from __future__ import annotations

from pathlib import Path

import slugops.mcp_server as mcp_server
from slugops.config import Settings
from slugops.db import connect, init_db
from slugops.memory import MemoryStore


def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)
    return Settings(db_path=db_path)


def test_mcp_registers_full_slugops_tool_surface(tmp_path: Path, monkeypatch) -> None:
    registered = []

    class FakeMCP:
        def __init__(self, name: str, json_response: bool = False) -> None:
            self.name = name
            self.json_response = json_response

        def tool(self):
            def decorator(function):
                registered.append(function.__name__)
                return function

            return decorator

    monkeypatch.setattr(mcp_server, "_load_fastmcp", lambda: FakeMCP)

    server = mcp_server.create_server(settings(tmp_path))

    assert server.name == "slugops"
    assert server.json_response is True
    assert set(registered) == mcp_server.EXPECTED_TOOL_NAMES


def test_mcp_mutation_allow_flag_reads_environment(monkeypatch) -> None:
    monkeypatch.setenv("SLUGOPS_MCP_ALLOW_MUTATIONS", "true")

    assert Settings().mcp_allow_mutations is True


def test_mcp_plan_write_allow_flag_reads_environment(monkeypatch) -> None:
    monkeypatch.setenv("SLUGOPS_MCP_ALLOW_PLAN_WRITES", "true")

    assert Settings().mcp_allow_plan_writes is True


def test_mcp_preference_write_allow_flag_reads_environment(monkeypatch) -> None:
    monkeypatch.setenv("SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES", "true")

    assert Settings().mcp_allow_preference_writes is True


def test_mcp_calendar_create_preserves_confirmation_gate(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_calendar_writes=True)
    init_db(cfg.db_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    result = tools.calendar_create(
        title="Study",
        start="2026-05-16T16:00:00",
        end="2026-05-16T17:00:00",
        confirmed=False,
    )

    assert result["created"] is False
    assert result["needs_confirmation"] is True
    with connect(tools.settings.db_path) as conn:
        rows = conn.execute("SELECT tool_name FROM tool_logs WHERE tool_name = ?", ("calendar.create_event",)).fetchall()
    assert rows == []


def test_mcp_calendar_create_requires_server_write_opt_in(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db")
    init_db(cfg.db_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    result = tools.calendar_create(
        title="Study",
        start="2026-05-16T16:00:00",
        end="2026-05-16T17:00:00",
        confirmed=True,
    )

    assert result["created"] is False
    assert "MCP calendar writes are disabled" in result["message"]
    with connect(tools.settings.db_path) as conn:
        rows = conn.execute("SELECT tool_name FROM tool_logs WHERE tool_name = ?", ("calendar.create_event",)).fetchall()
    assert rows == []


def test_mcp_calendar_create_forwards_when_server_writes_are_enabled(tmp_path: Path, monkeypatch) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_calendar_writes=True)
    init_db(cfg.db_path)
    calls = {}

    def fake_create_calendar_event(**kwargs):
        calls.update(kwargs)
        return {"created": True, "event": {"external_id": "abc"}}

    monkeypatch.setattr(mcp_server, "create_calendar_event", fake_create_calendar_event)

    result = mcp_server.SlugOpsMCPTools(cfg).calendar_create(
        title="Study",
        start="2026-05-16T16:00:00",
        end="2026-05-16T17:00:00",
        recurrence="weekly",
        recurrence_count=4,
        confirmed=True,
    )

    assert result["created"] is True
    assert calls["confirmed"] is True
    assert calls["recurrence"] == "weekly"
    assert calls["recurrence_count"] == 4
    assert calls["settings"] == cfg


def test_mcp_daily_plan_save_and_get_round_trip(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_plan_writes=True)
    init_db(cfg.db_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    saved = tools.daily_plan_save(
        plan_text="Lunch before section.",
        date="2026-05-16",
        request="Plan my day",
        context={"calendar": [{"title": "Section"}]},
    )
    plan = tools.daily_plan_get(date="2026-05-16")

    assert saved == {"saved": True, "date": "2026-05-16"}
    assert plan is not None
    assert plan["plan_text"] == "Lunch before section."
    assert plan["context"]["calendar"][0]["title"] == "Section"


def test_mcp_preferences_redacts_sensitive_keys(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    memory = MemoryStore(cfg.db_path)
    memory.save_preference("google_token", "do-not-return")
    memory.save_preference("lunch_preference", "tofu")
    tools = mcp_server.SlugOpsMCPTools(cfg)

    preferences = tools.preferences()

    assert preferences["lunch_preference"] == "tofu"
    assert "google_token" not in preferences
    assert tools.preferences("google_token") is None


def test_mcp_preference_set_requires_write_opt_in(tmp_path: Path) -> None:
    tools = mcp_server.SlugOpsMCPTools(settings(tmp_path))

    result = tools.preference_set("liked_foods", ["tofu"], confirmed=True)

    assert result["mutation_allowed"] is False
    assert result["tool"] == "preference_set"
    assert "SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES=true" in result["message"]


def test_mcp_preference_set_preserves_confirmation_gate(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_preference_writes=True)
    init_db(cfg.db_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    result = tools.preference_set("preferred_dining_halls", "jrl", confirmed=False)

    assert result["saved"] is False
    assert result["needs_confirmation"] is True
    assert result["key"] == "preferred_dining_halls"
    assert result["value"] == ["jrl"]
    assert MemoryStore(cfg.db_path).get_preference("preferred_dining_halls") == ["Cowell/Stevenson"]


def test_mcp_preference_set_saves_allowed_confirmed_preference(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_preference_writes=True)
    init_db(cfg.db_path)

    result = mcp_server.SlugOpsMCPTools(cfg).preference_set(
        "nutrition_goals",
        {"protein_g": 120, "calories": 2400, "diet": "vegetarian", "avoid_allergens": ["peanut"]},
        confirmed=True,
    )

    assert result == {
        "saved": True,
        "key": "nutrition_goals",
        "value": {"protein_g": 120, "calories": 2400, "diet": "vegetarian", "avoid_allergens": ["peanut"]},
    }
    assert MemoryStore(cfg.db_path).get_preference("nutrition_goals")["protein_g"] == 120


def test_mcp_preference_set_blocks_sensitive_and_unknown_keys(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_preference_writes=True)
    init_db(cfg.db_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    sensitive = tools.preference_set("google_token", "secret", confirmed=True)
    unknown = tools.preference_set("random_new_key", "value", confirmed=True)

    assert sensitive["saved"] is False
    assert "Sensitive preference keys" in sensitive["message"]
    assert unknown["saved"] is False
    assert "allowlist" in unknown["message"]


def test_mcp_dining_halls_exposes_keys_and_shorthands(tmp_path: Path) -> None:
    tools = mcp_server.SlugOpsMCPTools(settings(tmp_path))

    result = tools.dining_halls()
    jrl = next(hall for hall in result["halls"] if hall["key"] == "jrl")

    assert result["preference_key"] == "preferred_dining_halls"
    assert jrl["canonical_hall"] == "John R. Lewis & College Nine Dining Hall"
    assert "jrl" in jrl["accepted_values"]
    assert "c9" in jrl["accepted_values"]


def test_mcp_tool_wrappers_pass_settings_to_underlying_tools(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    calls = {}

    def fake_weather(**kwargs):
        calls["weather"] = kwargs
        return {"ok": True}

    monkeypatch.setattr(mcp_server, "get_weather", fake_weather)

    result = mcp_server.SlugOpsMCPTools(cfg).weather(location="UCSC", date="2026-05-16")

    assert result == {"ok": True}
    assert calls["weather"] == {"location": "UCSC", "date_text": "2026-05-16", "settings": cfg}


def test_mcp_dining_refresh_accepts_fast_scoped_refresh_options(tmp_path: Path, monkeypatch) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_mutations=True)
    init_db(cfg.db_path)
    calls = {}

    def fake_refresh(**kwargs):
        calls.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(mcp_server, "refresh_dining_menus", fake_refresh)

    result = mcp_server.SlugOpsMCPTools(cfg).dining_refresh(
        date="2026-05-16",
        hall="cowell",
        meal="lunch",
        include_nutrition=False,
    )

    assert result == {"ok": True}
    assert calls == {
        "date_text": "2026-05-16",
        "settings": cfg,
        "hall": "cowell",
        "meal": "lunch",
        "include_nutrition": False,
    }


def test_mcp_dining_rag_search_passes_scope_to_retriever(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    calls = {}

    def fake_retrieve(**kwargs):
        calls.update(kwargs)
        return {"results": [{"name": "Tofu Bowl"}]}

    monkeypatch.setattr(mcp_server, "retrieve_dining_context", fake_retrieve)

    result = mcp_server.SlugOpsMCPTools(cfg).dining_rag_search(
        query="vegetarian protein",
        date="2026-05-16",
        hall="cowell",
        meal="lunch",
        limit=4,
    )

    assert result["results"][0]["name"] == "Tofu Bowl"
    assert calls == {
        "query": "vegetarian protein",
        "date_text": "2026-05-16",
        "settings": cfg,
        "hall": "cowell",
        "meal": "lunch",
        "limit": 4,
    }


def test_mcp_news_search_passes_query_to_tool(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    calls = {}

    def fake_news(**kwargs):
        calls.update(kwargs)
        return {"articles": [{"title": "AI update"}]}

    monkeypatch.setattr(mcp_server, "search_news", fake_news)

    result = mcp_server.SlugOpsMCPTools(cfg).news_search(query="AI safety", limit=2)

    assert result["articles"][0]["title"] == "AI update"
    assert calls == {"query": "AI safety", "settings": cfg, "limit": 2}


def test_mcp_reminder_wrappers_pass_expected_arguments(tmp_path: Path, monkeypatch) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", mcp_allow_mutations=True)
    init_db(cfg.db_path)
    calls = {}

    def fake_plan_bus_notifications(**kwargs):
        calls["bus"] = kwargs
        return {"planned": True}

    def fake_create_reminder(**kwargs):
        calls["custom"] = kwargs
        return {"created": True}

    monkeypatch.setattr(mcp_server, "plan_bus_notifications", fake_plan_bus_notifications)
    monkeypatch.setattr(mcp_server, "create_reminder", fake_create_reminder)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    bus = tools.bus_notifications_plan(date="2026-05-16", now="2026-05-16T12:30:00", cancel_stale=False)
    custom = tools.reminder_create(message_text="Reminder: stretch", send_at="2026-05-16T16:00:00")

    assert bus == {"planned": True}
    assert custom == {"created": True}
    assert calls["bus"] == {
        "date": "2026-05-16",
        "user_id": "default",
        "channel": "telegram",
        "now": "2026-05-16T12:30:00",
        "cancel_stale": False,
        "db_path": cfg.db_path,
    }
    assert calls["custom"] == {
        "message_text": "Reminder: stretch",
        "send_at": "2026-05-16T16:00:00",
        "user_id": "default",
        "channel": "telegram",
        "reason": "custom_reminder",
        "db_path": cfg.db_path,
    }


def test_mcp_mutation_tools_are_disabled_by_default(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    calls = []

    monkeypatch.setattr(mcp_server, "refresh_dining_menus", lambda **kwargs: calls.append("dining_refresh"))
    monkeypatch.setattr(mcp_server, "refresh_transit_data", lambda **kwargs: calls.append("transit_refresh"))
    monkeypatch.setattr(mcp_server, "plan_bus_notifications", lambda **kwargs: calls.append("bus_notifications_plan"))
    monkeypatch.setattr(mcp_server, "create_reminder", lambda **kwargs: calls.append("reminder_create"))
    tools = mcp_server.SlugOpsMCPTools(cfg)

    results = [
        tools.dining_refresh(date="2026-05-16"),
        tools.transit_refresh(),
        tools.bus_notifications_plan(date="2026-05-16"),
        tools.bus_notifications_mark_sent(1),
        tools.reminder_create(message_text="Stretch", send_at="2026-05-16T16:00:00"),
        tools.reminder_mark_sent(1),
    ]

    assert calls == []
    assert all(result["mutation_allowed"] is False for result in results)
    assert {result["tool"] for result in results} == {
        "dining_refresh",
        "transit_refresh",
        "bus_notifications_plan",
        "bus_notifications_mark_sent",
        "reminder_create",
        "reminder_mark_sent",
    }


def test_mcp_plan_write_tools_are_disabled_by_default(tmp_path: Path) -> None:
    tools = mcp_server.SlugOpsMCPTools(settings(tmp_path))

    results = [
        tools.daily_plan_save(plan_text="Plan", date="2026-05-16"),
        tools.daily_plan_notes(notes="Note", date="2026-05-16"),
    ]

    assert all(result["mutation_allowed"] is False for result in results)
    assert {result["tool"] for result in results} == {"daily_plan_save", "daily_plan_notes"}
    assert all("SLUGOPS_MCP_ALLOW_PLAN_WRITES=true" in result["message"] for result in results)


def test_mcp_morning_insight_wrapper_passes_settings(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    calls = {}

    def fake_morning_insight(**kwargs):
        calls.update(kwargs)
        return {"title": "Morning Insight"}

    monkeypatch.setattr(mcp_server, "get_morning_insight", fake_morning_insight)

    result = mcp_server.SlugOpsMCPTools(cfg).morning_insight(
        date="2026-05-16",
        include_transit=False,
        include_surf=True,
        include_news=False,
    )

    assert result == {"title": "Morning Insight"}
    assert calls == {
        "date_text": "2026-05-16",
        "include_transit": False,
        "include_surf": True,
        "include_news": False,
        "settings": cfg,
    }


def test_mcp_day_context_aggregates_compact_fast_context(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    MemoryStore(cfg.db_path).save_preference("default_origin", "Cowell College")
    tools = mcp_server.SlugOpsMCPTools(cfg)

    monkeypatch.setattr(
        mcp_server,
        "get_calendar_context",
        lambda **kwargs: {
            "events": [{"title": "Class", "start": "2026-05-16T08:30:00", "end": "2026-05-16T09:45:00"}],
            "grounding": {"ok": True, "unavailable": False, "status": "ok", "source": "google", "fetched_at": None, "is_stale": False},
            "answer_constraints": [],
        },
    )
    monkeypatch.setattr(mcp_server, "get_free_blocks", lambda **kwargs: [{"start": "10:00", "end": "12:00"}])
    monkeypatch.setattr(mcp_server, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})
    monkeypatch.setattr(
        mcp_server,
        "get_dininghall_menu",
        lambda **kwargs: {"hall": "Cowell/Stevenson", "meal": "lunch", "items": [{"name": "Tofu Bowl", "station": "Global"}]},
    )
    monkeypatch.setattr(
        mcp_server,
        "estimate_travel_time",
        lambda *args, **kwargs: {"mode": "walk", "minutes": 22},
    )

    context = tools.day_context(date="2026-05-16")

    assert context["mode"] == "fast"
    assert context["calendar"]["events"][0]["title"] == "Class"
    assert context["weather"]["summary"] == "Clear"
    assert context["dining"]["items"][0]["name"] == "Tofu Bowl"
    assert context["transit"]["estimate"]["minutes"] == 22


def test_mcp_day_context_marks_empty_unavailable_dining_as_unavailable(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    tools = mcp_server.SlugOpsMCPTools(cfg)

    monkeypatch.setattr(
        mcp_server,
        "get_calendar_context",
        lambda **kwargs: {"events": [], "grounding": {"ok": True, "unavailable": False, "status": "empty", "source": "google", "fetched_at": None, "is_stale": False}, "answer_constraints": []},
    )
    monkeypatch.setattr(mcp_server, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(mcp_server, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})
    monkeypatch.setattr(
        mcp_server,
        "get_dininghall_menu",
        lambda **kwargs: {
            "date": "2026-05-16",
            "menus": [],
            "source": "ucsc",
            "unavailable": True,
            "message": "Dining menu cache is empty and live UCSC dining data is unavailable.",
        },
    )

    context = tools.day_context(date="2026-05-16", include_transit=False)

    assert context["dining"]["unavailable"] is True
    assert context["grounding"]["dining_status"]["status"] == "unavailable"


def test_mcp_day_context_honors_scalar_dining_and_surf_preferences(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    memory = MemoryStore(cfg.db_path)
    memory.save_preference("preferred_dining_halls", "cowell")
    memory.save_preference("preferred_surf_spots", "Cowells / Main Beach")
    tools = mcp_server.SlugOpsMCPTools(cfg)
    calls = {}

    monkeypatch.setattr(
        mcp_server,
        "get_calendar_context",
        lambda **kwargs: {"events": [], "grounding": {"ok": True, "unavailable": False, "status": "empty", "source": "google", "fetched_at": None, "is_stale": False}, "answer_constraints": []},
    )
    monkeypatch.setattr(mcp_server, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(mcp_server, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})

    def fake_dining(**kwargs):
        calls["dining"] = kwargs
        return {"hall": "Cowell/Stevenson", "meal": "lunch", "items": []}

    def fake_surf(**kwargs):
        calls["surf"] = kwargs
        return {"location": kwargs["location"], "source": "mock"}

    monkeypatch.setattr(mcp_server, "get_dininghall_menu", fake_dining)
    monkeypatch.setattr(mcp_server, "estimate_travel_time", lambda *args, **kwargs: {"minutes": 22})
    monkeypatch.setattr(mcp_server, "get_surf_forecast", fake_surf)

    tools.day_context(date="2026-05-16", include_surf=True)

    assert calls["dining"]["hall"] == "cowell"
    assert calls["surf"]["location"] == "Cowells / Main Beach"
