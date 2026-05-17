from __future__ import annotations

import json
from pathlib import Path

import slugops.context_builder as context_builder
from slugops.agent import SlugOpsAgent
from slugops.config import Settings
from slugops.daily_plan import DailyPlanStore
from slugops.db import connect, init_db
from slugops.memory import MemoryStore


def test_memory_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)

    memory = MemoryStore(db_path)
    memory.save_preference("walking_buffer_minutes", 12)
    memory.save_preference("preferred_dining_halls", ["Cowell/Stevenson"])

    assert memory.get_preference("walking_buffer_minutes") == 12
    assert memory.get_preferences()["preferred_dining_halls"] == ["Cowell/Stevenson"]


def test_daily_plan_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)
    plans = DailyPlanStore(db_path)

    plans.save_daily_plan("2026-05-16", {"weather": {"rain": True}}, "Take the bus.", "test")
    saved = plans.get_daily_plan("2026-05-16")

    assert saved is not None
    assert saved["plan_text"] == "Take the bus."
    assert saved["context"]["weather"]["rain"] is True

    plans.update_daily_plan_notes("2026-05-16", "Lunch moved later.")
    assert plans.get_daily_plan("2026-05-16")["notes"] == "Lunch moved later."


def test_agent_saves_plan_and_logs_tools(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)

    agent = SlugOpsAgent(settings=settings)
    response = agent.run("Plan my day. I have class at 2 and want lunch before.")

    assert "SlugOps response" in response
    assert agent.daily_plans.get_daily_plan() is not None

    with connect(settings.db_path) as conn:
      rows = conn.execute("SELECT tool_name, success FROM tool_logs").fetchall()

    assert rows
    assert all(row["success"] == 1 or row["tool_name"] == "calendar.get_calendar_events" for row in rows)


def test_calendar_create_requires_confirmation(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    response = agent.run("Add a study block to my calendar at 4 PM")
    assert "Calendar" in response
    assert "propose the event details" in response

    with connect(settings.db_path) as conn:
        events = conn.execute(
            "SELECT output_summary FROM tool_logs WHERE tool_name = ?",
            ("calendar.create_event",),
        ).fetchall()

    assert not events


def test_context_shape_contains_required_sections(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    context = agent.build_context("Do I have time to surf before class?")

    required = {
        "user_request",
        "tool_plan",
        "preferences",
        "calendar",
        "surf",
        "constraints",
    }
    assert required.issubset(context.keys())
    json.dumps(context)


def test_agent_only_calls_tools_it_selected(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    request = "What should I eat before class?"
    tool_plan = agent.plan_tools(request)
    context = agent.build_context(request)

    for tool in ("calendar", "weather", "dining", "transit", "surf"):
        assert (tool in context) == (tool in tool_plan["tools"])


def test_food_only_request_does_not_call_calendar(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    agent.run("What should I eat for lunch?")

    with connect(settings.db_path) as conn:
        calendar_logs = conn.execute(
            "SELECT tool_name FROM tool_logs WHERE tool_name LIKE 'calendar.%'"
        ).fetchall()
        dining_logs = conn.execute(
            "SELECT tool_name FROM tool_logs WHERE tool_name LIKE 'dining.%'"
        ).fetchall()

    assert not calendar_logs
    assert dining_logs


def test_agent_dining_context_is_scoped_to_preferred_hall_and_requested_meal(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    calls = {}

    def fake_dining_menu(**kwargs):
        calls.update(kwargs)
        return {"hall": kwargs["hall"], "meal": kwargs["meal"], "items": []}

    monkeypatch.setattr(context_builder, "get_dininghall_menu", fake_dining_menu)

    agent = SlugOpsAgent(settings=settings)
    context = agent.build_context("What should I eat for lunch?")

    assert context["dining"] == {"hall": "Cowell/Stevenson", "meal": "lunch", "items": []}
    assert calls["settings"] == settings


def test_context_builder_honors_scalar_dining_preference_and_unavailable_grounding(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    MemoryStore(settings.db_path).save_preference("preferred_dining_halls", "cowell")
    calls = {}

    def fake_dining_menu(**kwargs):
        calls.update(kwargs)
        return {"date": "2026-05-16", "menus": [], "source": "ucsc", "unavailable": True, "message": "Dining unavailable."}

    monkeypatch.setattr(context_builder, "get_dininghall_menu", fake_dining_menu)

    agent = SlugOpsAgent(settings=settings)
    context = agent.context_builder.build(
        "What should I eat for lunch?",
        {"tools": ["memory", "dining"], "save_daily_plan": False},
    )

    assert calls["hall"] == "cowell"
    assert context["grounding"]["dining_status"]["unavailable"] is True


def test_agent_routes_morning_insight_request_to_morning_tool(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)

    monkeypatch.setattr(
        context_builder,
        "get_morning_insight",
        lambda **kwargs: {
            "title": "Morning Insight",
            "schedule": {"summary": "1 calendar event and 2 free blocks found."},
            "dining": {"hall": "Cowell", "recommendations": [{"name": "Tofu Bowl"}]},
            "weather": {"summary": "Clear."},
            "transit": {"enabled": True, "summary": "walking: 12 min"},
            "reminders": [],
            "unavailable": [],
        },
    )

    agent = SlugOpsAgent(settings=settings)
    plan = agent.plan_tools("Give me my morning insight.")
    response = agent.run("Give me my morning insight.")

    assert "morning_insight" in plan["tools"]
    assert "Morning Insight" in response
    assert "Tofu Bowl" in response


def test_agent_has_no_direct_calendar_write_shortcut() -> None:
    source = Path("src/slugops/agent.py").read_text(encoding="utf-8")

    assert "create_calendar_event" not in source
    assert "_looks_like_calendar_write" not in source
    assert "_should_save_plan" not in source
    assert "update_preference_from_text" not in source
    assert "Study block" not in source
    assert "McHenry" not in source


def test_save_daily_plan_is_agent_plan_output(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    meal_plan = agent.plan_tools("What should I eat for lunch?")
    day_plan = agent.plan_tools("Plan my day around class and lunch.")

    assert meal_plan["save_daily_plan"] is False
    assert day_plan["save_daily_plan"] is True


def test_read_only_schedule_request_does_not_save_daily_plan(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)

    tool_plan = agent.plan_tools("What is my schedule today?")
    agent.run("What is my schedule today?")

    assert tool_plan["save_daily_plan"] is False
    assert agent.daily_plans.get_daily_plan() is None


def test_explicit_surf_spot_overrides_preference(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    memory = MemoryStore(settings.db_path)
    memory.save_preference("preferred_surf_spots", ["Cowells / Main Beach"])
    agent = SlugOpsAgent(settings=settings)

    context = agent.build_context("Do I have time to surf at Pleasure Point today?")

    assert context["surf"]["location"] == "Pleasure Point"
    assert context["surf"]["latitude"] == 36.9560


def test_surf_uses_preferred_spot_when_request_has_no_place(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(settings.db_path)
    memory = MemoryStore(settings.db_path)
    memory.save_preference("preferred_surf_spots", ["Steamer Lane"])
    agent = SlugOpsAgent(settings=settings)

    context = agent.build_context("Do I have time to surf today?")

    assert context["surf"]["location"] == "Steamer Lane"


def test_default_preferred_surf_spot_is_cowells_main_beach(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)

    assert MemoryStore(db_path).get_preferences()["preferred_surf_spots"] == ["Cowells / Main Beach"]
