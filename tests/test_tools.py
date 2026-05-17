from __future__ import annotations

import stat
from pathlib import Path

from slugops.config import Settings
from slugops.db import connect, init_db
from slugops.providers.calendar_provider import (
    CALENDAR_EVENTS_SCOPE,
    TOKEN_REFRESH_SAVE_ERROR,
    GoogleCalendarProvider,
    MockCalendarProvider,
    get_calendar_provider,
)
from slugops.providers.dining_provider import DiningLocation
from slugops.tools.calendar import calculate_free_blocks, create_calendar_event, get_calendar_context, get_calendar_events, get_free_blocks
from slugops.tools import dining as dining_tools
from slugops.tools.dining import get_dininghall_menu, refresh_dining_menus
from slugops.tools.dining_rag import retrieve_dining_context, sync_dining_rag
from slugops.tools.morning import get_morning_insight
from slugops.tools.news import search_news
from slugops.tools.surf import get_surf_forecast
from slugops.tools.transit import estimate_travel_time, plan_bus_trip
from slugops.tools.weather import get_weather, get_weather_at_time


def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)
    return Settings(db_path=db_path, google_token_file=tmp_path / "missing-google-token.json")


def test_weather_mock_provider(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    weather = get_weather(settings=cfg)
    hourly = get_weather_at_time(datetime_text="2026-05-16T14:00:00", settings=cfg)

    assert weather["location"] == "UCSC"
    assert "summary" in weather
    assert weather["grounding"]["status"] == "mock"
    assert weather["ok"] is True
    assert hourly["datetime"] == "2026-05-16T14:00:00"


def test_calendar_mock_provider_fails_closed_without_fake_events(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)
    context = get_calendar_context(date_text="2026-05-16", settings=cfg)
    free_blocks = get_free_blocks(date_text="2026-05-16", settings=cfg)

    assert events == []
    assert context["events"] == []
    assert context["grounding"]["status"] == "unavailable"
    assert free_blocks == []


def test_calendar_provider_auto_prefers_google_when_token_exists(tmp_path: Path) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="auto", google_token_file=token_path)

    assert isinstance(get_calendar_provider(cfg), GoogleCalendarProvider)


def test_calendar_provider_auto_falls_back_to_mock_without_token(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="auto", google_token_file=tmp_path / "missing.json")
    provider = get_calendar_provider(cfg)

    assert isinstance(provider, MockCalendarProvider)
    assert "token file not found" in provider.reason


def test_google_calendar_missing_token_returns_unavailable_context(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "slugops.db",
        calendar_provider="google",
        google_token_file=tmp_path / "missing-token.json",
    )
    init_db(cfg.db_path)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)
    context = get_calendar_context(date_text="2026-05-16", settings=cfg)

    assert events == []
    assert context["grounding"]["status"] == "unavailable"
    assert context["grounding"]["reason"] == "Calendar unavailable: Google Calendar token file not found."
    assert str(tmp_path) not in context["grounding"]["reason"]

    with connect(cfg.db_path) as conn:
        row = conn.execute("SELECT success FROM tool_logs WHERE tool_name = ?", ("calendar.get_calendar_events",)).fetchone()
    assert row["success"] == 0


def test_google_calendar_missing_dependencies_returns_unavailable_context(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="google", google_token_file=token_path)
    init_db(cfg.db_path)

    def missing_modules(self):
        raise RuntimeError("Google Calendar dependencies missing.")

    monkeypatch.setattr(GoogleCalendarProvider, "_load_google_modules", missing_modules)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)
    context = get_calendar_context(date_text="2026-05-16", settings=cfg)

    assert events == []
    assert "dependencies missing" in context["grounding"]["reason"]


def test_google_calendar_live_read_normalizes_events_and_refreshes_token(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="google", google_token_file=token_path)
    init_db(cfg.db_path)
    calls = {}

    class FakeCredentials:
        valid = False
        expired = True
        refresh_token = "refresh-token"

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            calls["token_path"] = path
            calls["scopes"] = scopes
            return cls()

        def refresh(self, request):
            self.valid = True
            calls["refreshed"] = True

        def to_json(self):
            return '{"refreshed": true}'

    class FakeRequest:
        pass

    class FakeEventsResource:
        def list(self, **kwargs):
            calls["list_kwargs"] = kwargs
            return self

        def execute(self):
            return {
                "items": [
                    {
                        "id": "abc123",
                        "summary": "Section",
                        "start": {"dateTime": "2026-05-16T09:00:00-07:00"},
                        "end": {"dateTime": "2026-05-16T10:00:00-07:00"},
                        "location": "Engineering 2",
                    },
                    {
                        "id": "all-day",
                        "summary": "Deadline",
                        "start": {"date": "2026-05-16"},
                        "end": {"date": "2026-05-17"},
                    },
                ]
            }

    class FakeService:
        def events(self):
            return FakeEventsResource()

    def fake_modules(self):
        return FakeCredentials, FakeRequest, lambda api, version, credentials: FakeService()

    monkeypatch.setattr(GoogleCalendarProvider, "_load_google_modules", fake_modules)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)

    assert {
        key: events[0][key]
        for key in ("external_id", "title", "start", "end", "location", "source")
    } == {
        "external_id": "abc123",
        "title": "Section",
        "start": "2026-05-16T09:00:00-07:00",
        "end": "2026-05-16T10:00:00-07:00",
        "location": "Engineering 2",
        "source": "google",
    }
    assert events[0]["grounding"]["status"] == "ok"
    assert events[1]["start"] == "2026-05-16"
    assert calls["scopes"] == [CALENDAR_EVENTS_SCOPE]
    assert calls["list_kwargs"]["calendarId"] == "primary"
    assert calls["list_kwargs"]["singleEvents"] is True
    assert calls["list_kwargs"]["timeZone"] == "America/Los_Angeles"
    assert calls["refreshed"] is True
    assert token_path.read_text(encoding="utf-8") == '{"refreshed": true}'
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


def test_google_calendar_refresh_save_permission_error_is_surfaced(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="google", google_token_file=token_path)
    init_db(cfg.db_path)
    calls = {"refreshes": 0}
    original_write_text = Path.write_text

    class FakeCredentials:
        valid = False
        expired = True
        refresh_token = "refresh-token"

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return cls()

        def refresh(self, request):
            calls["refreshes"] += 1
            self.valid = True

        def to_json(self):
            return '{"refreshed": true}'

    class FakeRequest:
        pass

    def fake_modules(self):
        return FakeCredentials, FakeRequest, lambda api, version, credentials: object()

    def deny_token_write(self, *args, **kwargs):
        if self == token_path:
            raise PermissionError("permission denied")
        return original_write_text(self, *args, **kwargs)

    monkeypatch.setattr(GoogleCalendarProvider, "_load_google_modules", fake_modules)
    monkeypatch.setattr(Path, "write_text", deny_token_write)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)
    result = create_calendar_event(
        "Study",
        "2026-05-16T16:00:00",
        "2026-05-16T17:00:00",
        confirmed=True,
        settings=cfg,
    )

    assert events == []
    assert result["created"] is False
    assert result["error"] == TOKEN_REFRESH_SAVE_ERROR
    assert "permission denied" not in result["error"]
    assert calls["refreshes"] == 2


def test_google_calendar_setup_saves_oauth_token_with_owner_only_permissions(tmp_path: Path, monkeypatch) -> None:
    import scripts.setup_google_calendar as setup_google_calendar

    client_secret_path = tmp_path / "client_secret.json"
    client_secret_path.write_text("{}", encoding="utf-8")
    token_path = tmp_path / "token.json"
    cfg = Settings(
        db_path=tmp_path / "slugops.db",
        google_client_secret_file=str(client_secret_path),
        google_token_file=token_path,
    )
    calls = {}

    class FakeCredentials:
        def to_json(self):
            return '{"token": true}'

    class FakeFlow:
        def run_local_server(self, **kwargs):
            calls["run_local_server"] = kwargs
            return FakeCredentials()

    class FakeInstalledAppFlow:
        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            calls["client_secret_path"] = path
            calls["scopes"] = scopes
            return FakeFlow()

    monkeypatch.setattr(setup_google_calendar, "get_settings", lambda: cfg)
    monkeypatch.setattr(setup_google_calendar, "_load_installed_app_flow", lambda: FakeInstalledAppFlow)

    result = setup_google_calendar.main(["--port", "8080", "--no-browser"])

    assert result == 0
    assert token_path.read_text(encoding="utf-8") == '{"token": true}'
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    assert calls["client_secret_path"] == str(client_secret_path)
    assert calls["scopes"] == [CALENDAR_EVENTS_SCOPE]
    assert calls["run_local_server"] == {"port": 8080, "open_browser": False}


def test_calendar_free_blocks_ignore_all_day_events() -> None:
    events = [
        {"title": "Class", "start": "2026-05-16T09:00:00", "end": "2026-05-16T10:00:00"},
        {"title": "Lunch", "start": "2026-05-16T12:30:00", "end": "2026-05-16T13:15:00"},
        {"title": "All day reminder", "start": "2026-05-16", "end": "2026-05-17"},
    ]

    assert calculate_free_blocks(events, "2026-05-16") == [
        {"start": "08:00", "end": "09:00", "label": "open block"},
        {"start": "10:00", "end": "12:30", "label": "open block"},
        {"start": "13:15", "end": "22:00", "label": "open block"},
    ]


def test_calendar_free_blocks_convert_aware_times_to_local() -> None:
    events = [
        {"title": "Remote call", "start": "2026-05-16T16:00:00Z", "end": "2026-05-16T17:00:00Z"},
    ]

    assert calculate_free_blocks(events, "2026-05-16") == [
        {"start": "08:00", "end": "09:00", "label": "open block"},
        {"start": "10:00", "end": "22:00", "label": "open block"},
    ]


def test_unavailable_calendar_does_not_create_free_blocks(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "slugops.db",
        calendar_provider="google",
        google_token_file=tmp_path / "missing-token.json",
    )
    init_db(cfg.db_path)

    events = get_calendar_events(date_text="2026-05-16", settings=cfg)

    assert events == []
    assert get_free_blocks(date_text="2026-05-16", settings=cfg) == []


def test_calendar_create_requires_confirmation_without_logging(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    result = create_calendar_event("Study", "2026-05-16T16:00:00", "2026-05-16T17:00:00", confirmed=False, settings=cfg)

    assert result["created"] is False
    assert result["needs_confirmation"] is True
    with connect(cfg.db_path) as conn:
        rows = conn.execute("SELECT tool_name FROM tool_logs WHERE tool_name = ?", ("calendar.create_event",)).fetchall()
    assert rows == []


def test_calendar_create_rejects_invalid_confirmed_event_without_logging(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    result = create_calendar_event("Study", "2026-05-16T17:00:00", "2026-05-16T16:00:00", confirmed=True, settings=cfg)

    assert result["created"] is False
    assert "end must be after start" in result["error"]
    with connect(cfg.db_path) as conn:
        rows = conn.execute("SELECT tool_name FROM tool_logs WHERE tool_name = ?", ("calendar.create_event",)).fetchall()
    assert rows == []


def test_google_calendar_confirmed_create_builds_body_and_normalizes_response(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="google", google_token_file=token_path)
    init_db(cfg.db_path)
    calls = {}

    class FakeCredentials:
        valid = True
        expired = False
        refresh_token = None

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            calls["scopes"] = scopes
            return cls()

    class FakeRequest:
        pass

    class FakeEventsResource:
        mode = "list"

        def list(self, **kwargs):
            calls["list_kwargs"] = kwargs
            self.mode = "list"
            return self

        def insert(self, **kwargs):
            calls["insert_kwargs"] = kwargs
            self.mode = "insert"
            return self

        def execute(self):
            if self.mode == "list":
                return {"items": []}
            return {
                "id": "google-created-id",
                "summary": "Study",
                "start": {"dateTime": "2026-05-16T16:00:00"},
                "end": {"dateTime": "2026-05-16T17:00:00"},
                "location": "McHenry Library",
                "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=4"],
            }

    class FakeService:
        def events(self):
            return FakeEventsResource()

    def fake_modules(self):
        return FakeCredentials, FakeRequest, lambda api, version, credentials: FakeService()

    monkeypatch.setattr(GoogleCalendarProvider, "_load_google_modules", fake_modules)

    result = create_calendar_event(
        "Study",
        "2026-05-16T16:00:00",
        "2026-05-16T17:00:00",
        location="McHenry Library",
        confirmed=True,
        recurrence="weekly",
        recurrence_count=4,
        settings=cfg,
    )

    assert result == {
        "created": True,
        "event": {
            "external_id": "google-created-id",
            "title": "Study",
            "start": "2026-05-16T16:00:00",
            "end": "2026-05-16T17:00:00",
            "location": "McHenry Library",
            "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=4"],
            "source": "google",
        },
    }
    assert calls["scopes"] == [CALENDAR_EVENTS_SCOPE]
    assert calls["list_kwargs"]["calendarId"] == "primary"
    assert calls["list_kwargs"]["singleEvents"] is True
    assert calls["insert_kwargs"] == {
        "calendarId": "primary",
        "body": {
            "summary": "Study",
            "location": "McHenry Library",
            "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=4"],
            "start": {"dateTime": "2026-05-16T16:00:00", "timeZone": "America/Los_Angeles"},
            "end": {"dateTime": "2026-05-16T17:00:00", "timeZone": "America/Los_Angeles"},
        },
    }
    with connect(cfg.db_path) as conn:
        row = conn.execute("SELECT success FROM tool_logs WHERE tool_name = ?", ("calendar.create_event",)).fetchone()
    assert row["success"] == 1


def test_calendar_create_skips_duplicate_google_event(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    cfg = Settings(db_path=tmp_path / "slugops.db", calendar_provider="google", google_token_file=token_path)
    init_db(cfg.db_path)
    calls = {"insert": 0}

    class FakeCredentials:
        valid = True
        expired = False
        refresh_token = None

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return cls()

    class FakeRequest:
        pass

    class FakeEventsResource:
        def list(self, **kwargs):
            return self

        def insert(self, **kwargs):
            calls["insert"] += 1
            return self

        def execute(self):
            return {
                "items": [
                    {
                        "id": "existing-id",
                        "summary": "  study ",
                        "start": {"dateTime": "2026-05-16T16:00:00"},
                        "end": {"dateTime": "2026-05-16T17:30:00"},
                        "location": "McHenry Library",
                    }
                ]
            }

    class FakeService:
        def events(self):
            return FakeEventsResource()

    def fake_modules(self):
        return FakeCredentials, FakeRequest, lambda api, version, credentials: FakeService()

    monkeypatch.setattr(GoogleCalendarProvider, "_load_google_modules", fake_modules)

    result = create_calendar_event(
        "Study",
        "2026-05-16T16:30:00",
        "2026-05-16T17:00:00",
        confirmed=True,
        settings=cfg,
    )

    assert result["created"] is False
    assert result["duplicate"] is True
    assert result["existing_event"]["external_id"] == "existing-id"
    assert calls["insert"] == 0


def test_calendar_create_blocks_when_duplicate_check_unavailable(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "slugops.db",
        calendar_provider="google",
        google_token_file=tmp_path / "missing-token.json",
    )
    init_db(cfg.db_path)

    result = create_calendar_event(
        "Study",
        "2026-05-16T16:00:00",
        "2026-05-16T17:00:00",
        confirmed=True,
        settings=cfg,
    )

    assert result["created"] is False
    assert result["needs_confirmation"] is False
    assert "could not check for duplicate" in result["message"]
    assert "Google Calendar token file not found" in result["error"]


def test_calendar_create_cli_returns_created_only_from_tool_success(tmp_path: Path, monkeypatch) -> None:
    import argparse
    import scripts.slugops_tool as slugops_tool

    cfg = settings(tmp_path)
    calls = {}

    def fake_create_calendar_event(**kwargs):
        calls.update(kwargs)
        return {"created": True, "event": {"external_id": "abc", "source": "google"}}

    monkeypatch.setattr(slugops_tool, "create_calendar_event", fake_create_calendar_event)
    args = argparse.Namespace(
        command="calendar-create",
        title="Study",
        start="2026-05-16T16:00:00",
        end="2026-05-16T17:00:00",
        location=None,
        confirmed=True,
    )

    result = slugops_tool._run_command(args, cfg)

    assert result["created"] is True
    assert calls["confirmed"] is True
    assert calls["settings"] == cfg


def test_preferences_cli_redacts_sensitive_keys(tmp_path: Path) -> None:
    import argparse
    import scripts.slugops_tool as slugops_tool
    from slugops.memory import MemoryStore

    cfg = settings(tmp_path)
    memory = MemoryStore(cfg.db_path)
    memory.save_preference("google_token", "do-not-return")
    memory.save_preference("lunch_preference", "tofu")

    all_preferences = slugops_tool._run_command(argparse.Namespace(command="preferences", key=None), cfg)
    token = slugops_tool._run_command(argparse.Namespace(command="preferences", key="google_token"), cfg)

    assert all_preferences["lunch_preference"] == "tofu"
    assert "google_token" not in all_preferences
    assert token is None


def test_dining_rag_cli_allows_omitted_query(tmp_path: Path, monkeypatch) -> None:
    import argparse
    import scripts.slugops_tool as slugops_tool

    cfg = settings(tmp_path)
    calls = {}

    def fake_retrieve(query, **kwargs):
        calls["query"] = query
        calls.update(kwargs)
        return {"results": [{"name": "Tofu Bowl"}]}

    monkeypatch.setattr(slugops_tool, "retrieve_dining_context", fake_retrieve)

    result = slugops_tool._run_command(
        argparse.Namespace(command="dining-rag-search", query=None, date="today", hall=None, meal="Lunch", limit=8),
        cfg,
    )

    assert result["results"][0]["name"] == "Tofu Bowl"
    assert calls["query"] == "menu item nutrition dietary vegetarian vegan protein allergen"
    assert calls["meal"] == "Lunch"
    assert calls["settings"] == cfg


def test_news_search_mock_provider_returns_grounded_articles(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", news_provider="mock")
    init_db(cfg.db_path)

    result = search_news("AI safety", settings=cfg, limit=3)

    assert result["query"] == "AI safety"
    assert result["articles"][0]["link"] == "https://example.com/mock-news"
    assert result["grounding"]["status"] == "mock"


def test_google_calendar_setup_missing_client_secret_returns_clear_error(monkeypatch, capsys) -> None:
    import scripts.setup_google_calendar as setup_google_calendar

    monkeypatch.delenv("GOOGLE_CLIENT_SECRET_FILE", raising=False)

    exit_code = setup_google_calendar.main([])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "GOOGLE_CLIENT_SECRET_FILE is required" in captured.err
    assert "token" not in captured.out.lower()


def test_dining_cache_and_lookup(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    refreshed = refresh_dining_menus(settings=cfg)
    menu = get_dininghall_menu(hall="cowell", meal="lunch", settings=cfg)

    assert refreshed["count"] > 0
    assert menu["hall"] == "Cowell & Stevenson Dining Hall"
    assert menu["items"]
    assert menu["ok"] is True
    assert menu["unavailable"] is False
    assert menu["grounding"]["source"] == "mock"
    assert menu["grounding"]["status"] == "mock"


def test_dining_rag_retrieves_grounded_menu_chunks(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    refresh_dining_menus(settings=cfg, hall="cowell", meal="lunch")

    result = retrieve_dining_context("vegetarian tofu protein", settings=cfg, hall="cowell", meal="lunch")

    assert result["retrieval"] == "sqlite_fts5"
    assert result["count"] >= 1
    assert result["results"][0]["name"] == "tofu rice bowl"
    assert result["results"][0]["hall"] == "Cowell & Stevenson Dining Hall"
    assert "vegetarian" in result["results"][0]["dietary_tags"]
    assert "Do not infer nutrition facts" in result["answer_constraints"][1]


def test_dining_rag_sync_removes_replaced_menu_items(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)
    refresh_dining_menus(settings=cfg, hall="cowell", meal="lunch")
    first = retrieve_dining_context("tomato", settings=cfg, hall="cowell", meal="lunch")
    assert [item["name"] for item in first["results"]] == ["tomato soup"]

    class ReplacementProvider:
        last_errors: list[str] = []

        def discover_locations(self):
            return [DiningLocation("Cowell & Stevenson Dining Hall", "05", "mock://cowell")]

        def fetch_menus(self, day: str, hall=None, meal=None, include_nutrition=True):
            return [
                {
                    "hall": "Cowell & Stevenson Dining Hall",
                    "meal": "lunch",
                    "date": day,
                    "source": "mock",
                    "source_url": "mock://replacement",
                    "summary": "Replacement menu",
                    "items": [
                        {
                            "name": "lentil protein bowl",
                            "station": "main",
                            "dietary_tags": ["vegan"],
                            "nutrition_url": None,
                            "nutrition_ref": {},
                            "nutrition": {"protein_g": 18},
                        }
                    ],
                }
            ]

    monkeypatch.setattr(dining_tools, "get_dining_provider", lambda cfg: ReplacementProvider())
    refresh_dining_menus(settings=cfg, hall="cowell", meal="lunch")
    sync_dining_rag(settings=cfg, hall="cowell", meal="lunch")

    replaced = retrieve_dining_context("tomato", settings=cfg, hall="cowell", meal="lunch")
    protein = retrieve_dining_context("protein vegan", settings=cfg, hall="cowell", meal="lunch")

    assert replaced["results"] == []
    assert [item["name"] for item in protein["results"]] == ["lentil protein bowl"]


def test_transit_and_surf_mock_shapes(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    trip = plan_bus_trip("Cowell College", "Engineering 2", arrive_by="14:00", settings=cfg)
    estimate = estimate_travel_time("Cowell College", "Engineering 2", settings=cfg)
    surf = get_surf_forecast(settings=cfg)

    assert trip["recommendation"]
    assert estimate["walking_minutes"] > 0
    assert surf["location"] == "Cowells / Main Beach"


def test_surf_forecast_is_cached_by_location_and_date(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    first = get_surf_forecast(location="Cowells", date_text="2026-05-16", settings=cfg)
    second = get_surf_forecast(location="Cowells", date_text="2026-05-16", settings=cfg)

    assert first == second


def test_live_surf_failure_returns_unavailable_context(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", surf_provider="open-meteo-marine")
    init_db(cfg.db_path)

    result = get_surf_forecast(location="Invalid", date_text="not-a-date", settings=cfg)

    assert result["source"] == "unavailable"
    assert result["ok"] is False
    assert result["grounding"]["status"] == "unavailable"
    assert "do not infer" in result["quality"]


def test_unavailable_weather_exposes_normalized_status(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)

    class BrokenWeatherProvider:
        def daily(self, location: str, day: str):
            raise RuntimeError("network down")

    monkeypatch.setattr("slugops.tools.weather.get_weather_provider", lambda settings: BrokenWeatherProvider())

    weather = get_weather(settings=cfg)

    assert weather["ok"] is False
    assert weather["unavailable"] is True
    assert weather["grounding"]["status"] == "unavailable"
    assert weather["grounding"]["source"] == "error"


def test_unavailable_dining_exposes_normalized_status(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)

    monkeypatch.setattr(
        dining_tools,
        "refresh_dining_menus",
        lambda *args, **kwargs: {"errors": ["FoodPro down"], "count": 0},
    )

    menu = dining_tools.get_dininghall_menu(hall="nowhere", meal="lunch", date_text="2026-05-16", settings=cfg)

    assert menu["ok"] is False
    assert menu["unavailable"] is True
    assert menu["grounding"]["status"] == "unavailable"


def test_morning_insight_returns_grounded_sections_and_nutrition_goals(tmp_path: Path, monkeypatch) -> None:
    from slugops.memory import MemoryStore
    from slugops.tools import morning as morning_tools

    cfg = settings(tmp_path)
    memory = MemoryStore(cfg.db_path)
    memory.save_preference("nutrition_goals", {"protein_g": 100, "calories": 2200, "fiber_g": 25, "diet": "vegan"})
    memory.save_preference("liked_foods", ["tofu"])
    memory.save_preference("preferred_dining_halls", ["cowell"])
    memory.save_preference("preferred_news_topics", ["AI safety"])

    monkeypatch.setattr(
        morning_tools,
        "get_calendar_context",
        lambda **kwargs: {
            "events": [{"title": "Class", "start": "2026-05-16T09:00:00", "end": "2026-05-16T10:00:00", "source": "google"}],
            "grounding": {"ok": True, "unavailable": False, "status": "ok", "source": "google", "fetched_at": None, "is_stale": False},
        },
    )
    monkeypatch.setattr(morning_tools, "get_free_blocks", lambda **kwargs: [{"start": "10:00", "end": "12:00", "label": "open block"}])
    monkeypatch.setattr(morning_tools, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock", "fetched_at": "2026-05-16T15:00:00Z"})
    monkeypatch.setattr(
        morning_tools,
        "get_dininghall_menu",
        lambda **kwargs: {
            "hall": "Cowell & Stevenson Dining Hall",
            "meal": "lunch",
            "date": "2026-05-16",
            "source": "ucsc",
            "items": [
                {
                    "name": "Tofu Rice Bowl",
                    "station": "Entrees",
                    "dietary_tags": ["vegan"],
                    "nutrition": {"calories": 420, "protein_g": 24.5, "fiber_g": 8.0, "allergens": ["soy"]},
                },
                {"name": "Mystery Soup", "station": "Soup", "dietary_tags": [], "nutrition": {}},
            ],
        },
    )
    monkeypatch.setattr(
        morning_tools,
        "estimate_travel_time",
        lambda *args, **kwargs: {
            "recommendation": "Walk if you can.",
            "walking_minutes": 18,
            "source": "mock",
            "answer_constraints": {"grounding_rule": "Only state transit facts that appear in this JSON result."},
            "grounding": {"ok": True, "unavailable": False, "status": "mock", "source": "mock", "fetched_at": None, "is_stale": False},
        },
    )
    monkeypatch.setattr(
        morning_tools,
        "get_news_for_topics",
        lambda topics, **kwargs: {
            "enabled": True,
            "topics": topics,
            "articles": [{"title": "AI safety update", "link": "https://example.com/ai", "snippet": "Brief update."}],
            "summary": "Found 1 article.",
            "source": "mock",
            "grounding": {"ok": True, "unavailable": False, "status": "mock", "source": "mock", "fetched_at": None, "is_stale": False},
        },
    )

    insight = get_morning_insight(date_text="2026-05-16", settings=cfg)

    assert insight["title"] == "Morning Insight"
    assert insight["schedule"]["events"][0]["title"] == "Class"
    assert insight["weather"]["summary"] == "Clear"
    assert insight["dining"]["recommendations"][0]["name"] == "Tofu Rice Bowl"
    assert insight["dining"]["recommendations"][0]["nutrition"]["protein_g"] == 24.5
    assert insight["nutrition_goals"]["goals"]["protein_g"] == 100
    assert insight["nutrition_goals"]["progress"][0]["goal"] == "protein_g"
    assert insight["news"]["articles"][0]["link"] == "https://example.com/ai"
    assert insight["preferences_used"]["preferred_news_topics"] == ["AI safety"]
    assert insight["transit"]["answer_constraints"]["grounding_rule"]
    assert insight["answer_constraints"]["grounding_rule"] == "Only use facts present in this JSON."


def test_morning_insight_labels_missing_nutrition_without_guessing(tmp_path: Path, monkeypatch) -> None:
    from slugops.memory import MemoryStore
    from slugops.tools import morning as morning_tools

    cfg = settings(tmp_path)
    MemoryStore(cfg.db_path).save_preference("daily_protein_goal_g", 120)
    monkeypatch.setattr(
        morning_tools,
        "get_calendar_context",
        lambda **kwargs: {"events": [], "grounding": {"ok": True, "unavailable": False, "status": "empty", "source": "google", "fetched_at": None, "is_stale": False}},
    )
    monkeypatch.setattr(morning_tools, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(morning_tools, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})
    monkeypatch.setattr(
        morning_tools,
        "get_dininghall_menu",
        lambda **kwargs: {
            "hall": "Cowell & Stevenson Dining Hall",
            "meal": "lunch",
            "source": "ucsc",
            "items": [{"name": "Protein Bowl", "station": "Entrees", "dietary_tags": [], "nutrition": {}}],
        },
    )

    insight = get_morning_insight(date_text="2026-05-16", include_transit=False, settings=cfg)

    assert insight["nutrition_goals"]["progress"] == []
    assert any(item["source"] == "nutrition" for item in insight["nutrition_goals"]["unavailable"])
    assert "protein" not in insight["dining"]["recommendations"][0].get("nutrition", {})


def test_morning_insight_does_not_surface_unavailable_calendar_as_event(tmp_path: Path, monkeypatch) -> None:
    from slugops.tools import morning as morning_tools

    cfg = settings(tmp_path)
    monkeypatch.setattr(
        morning_tools,
        "get_calendar_context",
        lambda **kwargs: {
            "events": [],
            "grounding": {
                "ok": False,
                "unavailable": True,
                "status": "unavailable",
                "source": "unavailable",
                "fetched_at": None,
                "is_stale": False,
                "reason": "Google Calendar token file not found.",
            },
        },
    )
    monkeypatch.setattr(morning_tools, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(morning_tools, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})
    monkeypatch.setattr(morning_tools, "get_dininghall_menu", lambda **kwargs: {"date": "2026-05-16", "menus": [], "source": "ucsc", "unavailable": True, "message": "Dining unavailable."})

    insight = get_morning_insight(date_text="2026-05-16", include_transit=False, settings=cfg)

    assert insight["schedule"]["events"] == []
    assert insight["schedule"]["free_blocks"] == []
    assert any(item["source"] == "calendar" for item in insight["unavailable"])


def test_morning_insight_marks_empty_unavailable_dining_as_unavailable(tmp_path: Path, monkeypatch) -> None:
    from slugops.tools import morning as morning_tools

    cfg = settings(tmp_path)
    monkeypatch.setattr(
        morning_tools,
        "get_calendar_context",
        lambda **kwargs: {"events": [], "grounding": {"ok": True, "unavailable": False, "status": "empty", "source": "google", "fetched_at": None, "is_stale": False}},
    )
    monkeypatch.setattr(morning_tools, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(morning_tools, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})
    monkeypatch.setattr(
        morning_tools,
        "get_dininghall_menu",
        lambda **kwargs: {
            "date": "2026-05-16",
            "menus": [],
            "source": "ucsc",
            "unavailable": True,
            "message": "Dining menu cache is empty and live UCSC dining data is unavailable.",
        },
    )

    insight = get_morning_insight(date_text="2026-05-16", include_transit=False, settings=cfg)

    assert insight["dining"]["grounding"]["status"] == "unavailable"
    assert any(item["source"] == "dining" for item in insight["unavailable"])


def test_morning_insight_honors_scalar_preferences_and_transit_duration_summary(tmp_path: Path, monkeypatch) -> None:
    from slugops.memory import MemoryStore
    from slugops.tools import morning as morning_tools

    cfg = settings(tmp_path)
    memory = MemoryStore(cfg.db_path)
    memory.save_preference("preferred_dining_halls", "cowell")
    memory.save_preference("preferred_surf_spots", "Cowells / Main Beach")
    calls = {}

    monkeypatch.setattr(
        morning_tools,
        "get_calendar_context",
        lambda **kwargs: {"events": [], "grounding": {"ok": True, "unavailable": False, "status": "empty", "source": "google", "fetched_at": None, "is_stale": False}},
    )
    monkeypatch.setattr(morning_tools, "get_free_blocks", lambda **kwargs: [])
    monkeypatch.setattr(morning_tools, "get_weather", lambda **kwargs: {"summary": "Clear", "source": "mock"})

    def fake_dining(**kwargs):
        calls["dining"] = kwargs
        return {"hall": "Cowell/Stevenson", "meal": "lunch", "items": []}

    def fake_surf(**kwargs):
        calls["surf"] = kwargs
        return {"location": kwargs["location"], "source": "mock"}

    monkeypatch.setattr(morning_tools, "get_dininghall_menu", fake_dining)
    monkeypatch.setattr(morning_tools, "get_surf_forecast", fake_surf)
    monkeypatch.setattr(
        morning_tools,
        "estimate_travel_time",
        lambda *args, **kwargs: {"walking_minutes": 18, "bus_minutes": 12, "recommended_buffer_minutes": 15},
    )

    insight = get_morning_insight(date_text="2026-05-16", include_surf=True, settings=cfg)

    assert calls["dining"]["hall"] == "cowell"
    assert calls["surf"]["location"] == "Cowells / Main Beach"
    assert insight["transit"]["summary"] == "walking: 18 min; bus: 12 min; recommended buffer: 15 min"


def test_morning_insight_cli_dispatches(tmp_path: Path, monkeypatch) -> None:
    import argparse
    import scripts.slugops_tool as slugops_tool

    cfg = settings(tmp_path)
    calls = {}

    def fake_morning(**kwargs):
        calls.update(kwargs)
        return {"title": "Morning Insight"}

    monkeypatch.setattr(slugops_tool, "get_morning_insight", fake_morning)

    result = slugops_tool._run_command(
        argparse.Namespace(command="morning-insight", date="2026-05-16", no_transit=True, include_surf=True, no_news=True),
        cfg,
    )

    assert result == {"title": "Morning Insight"}
    assert calls == {"date_text": "2026-05-16", "include_transit": False, "include_surf": True, "include_news": False, "settings": cfg}
