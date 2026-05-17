from __future__ import annotations

import argparse
from pathlib import Path

import slugops.context_builder as context_builder
from slugops.agent import SlugOpsAgent
from slugops.config import Settings
from slugops.daily_plan import DailyPlanStore
from slugops.db import connect, init_db
from slugops.notifications import (
    create_reminder,
    due_bus_notifications,
    due_reminders,
    mark_bus_notification_sent,
    mark_reminder_sent,
    plan_bus_notifications,
)


def settings(tmp_path: Path) -> Settings:
    cfg = Settings(db_path=tmp_path / "slugops.db", llm_provider="mock", google_token_file=tmp_path / "missing-google-token.json")
    init_db(cfg.db_path)
    return cfg


def transit_context(departure: str = "2026-05-16T13:05:00") -> dict:
    return {
        "trip": {
            "options": [
                {
                    "route": "18",
                    "route_id": "18",
                    "trip_id": "t1",
                    "boarding_stop": {"stop_id": "1118", "name": "Heller Dr & McLaughlin Dr"},
                    "alighting_stop": {"stop_id": "front", "name": "Front & Laurel"},
                    "departure": departure,
                    "arrival": "2026-05-16T13:35:00",
                    "walking_buffer_minutes": 8,
                    "confidence": "scheduled",
                }
            ]
        }
    }


def save_plan_with_bus(cfg: Settings, departure: str = "2026-05-16T13:05:00") -> None:
    DailyPlanStore(cfg.db_path).save_daily_plan(
        "2026-05-16",
        {"transit": transit_context(departure=departure)},
        "- 12:57: Transit: use route 18 from Heller Dr & McLaughlin Dr.",
        "Plan my day",
    )


def test_scheduled_messages_table_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"

    init_db(db_path)
    init_db(db_path)

    with connect(db_path) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(scheduled_messages)").fetchall()}
    assert {"send_at", "message_text", "source_context_json", "sent_at", "cancelled_at"}.issubset(columns)


def test_init_db_adds_unique_index_to_existing_scheduled_messages_table(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"
    with connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE scheduled_messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id TEXT NOT NULL,
              channel TEXT NOT NULL,
              source_key TEXT NOT NULL,
              plan_date TEXT,
              send_at TEXT NOT NULL,
              reason TEXT NOT NULL,
              message_text TEXT NOT NULL,
              source_context_json TEXT NOT NULL,
              sent_at TEXT,
              cancelled_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )

    init_db(db_path)

    with connect(db_path) as conn:
        indexes = [row["name"] for row in conn.execute("PRAGMA index_list(scheduled_messages)").fetchall()]
    assert "idx_scheduled_messages_source_key" in indexes


def test_plan_bus_notifications_from_structured_saved_transit_context(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)

    result = plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)

    assert result["planned"] is True
    assert result["created_or_updated"] == 2
    assert [reminder["send_at"] for reminder in result["reminders"]] == [
        "2026-05-16T12:42:00",
        "2026-05-16T12:52:00",
    ]
    assert all("scheduled Bus 18" in reminder["message_text"] for reminder in result["reminders"])


def test_plan_bus_notifications_dedupes_on_rerun(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)

    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)
    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)

    with connect(cfg.db_path) as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM scheduled_messages").fetchone()["count"]
    assert count == 2


def test_due_and_mark_sent_bus_notifications(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)
    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)

    due = due_bus_notifications(now="2026-05-16T12:43:00", db_path=cfg.db_path)
    assert len(due) == 1

    marked = mark_bus_notification_sent(due[0]["id"], db_path=cfg.db_path)

    assert marked["marked_sent"] is True
    assert due_bus_notifications(now="2026-05-16T12:43:00", db_path=cfg.db_path) == []


def test_mark_sent_is_idempotent_without_overwriting_sent_at(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)
    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)
    message_id = due_bus_notifications(now="2026-05-16T12:43:00", db_path=cfg.db_path)[0]["id"]

    first = mark_bus_notification_sent(message_id, db_path=cfg.db_path)
    second = mark_bus_notification_sent(message_id, db_path=cfg.db_path)

    assert first["marked_sent"] is True
    assert second == {"marked_sent": False, "id": message_id, "sent_at": None}


def test_plan_bus_notifications_uses_conservative_plan_text_fallback(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    DailyPlanStore(cfg.db_path).save_daily_plan(
        "2026-05-16",
        {},
        "- Transit: take Bus 18 from Heller Dr & McLaughlin Dr at 2026-05-16T13:05:00.",
        "Plan my day",
    )

    result = plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)

    assert result["created_or_updated"] == 2
    assert result["reminders"][0]["source_context"]["route"] == "18"


def test_agent_auto_creates_bus_notifications_after_saved_day_plan(tmp_path: Path, monkeypatch) -> None:
    cfg = settings(tmp_path)

    monkeypatch.setattr(context_builder, "plan_bus_trip", lambda *args, **kwargs: transit_context(departure="2026-05-16T23:05:00")["trip"])
    agent = SlugOpsAgent(settings=cfg)

    agent.run("Plan my day around class and the bus.")

    with connect(cfg.db_path) as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM scheduled_messages").fetchone()["count"]
    assert count == 2


def test_agent_explicit_bus_reminder_request_uses_saved_plan(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg, departure="2026-05-16T23:05:00")
    agent = SlugOpsAgent(settings=cfg)

    response = agent.run("Remind me to catch the bus.")

    assert "Bus reminders: created or updated 2 pending Telegram reminder records." in response


def test_bus_notifications_cli_plan_due_and_mark_sent(tmp_path: Path) -> None:
    import scripts.slugops_tool as slugops_tool

    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)

    planned = slugops_tool._run_command(
        argparse.Namespace(
            command="bus-notifications-plan",
            date="2026-05-16",
            user_id="default",
            channel="telegram",
            now="2026-05-16T12:30:00",
            keep_stale=False,
        ),
        cfg,
    )
    due = slugops_tool._run_command(
        argparse.Namespace(command="bus-notifications-due", now="2026-05-16T12:43:00", channel="telegram", user_id=None),
        cfg,
    )
    marked = slugops_tool._run_command(argparse.Namespace(command="bus-notifications-mark-sent", id=due[0]["id"]), cfg)

    assert planned["created_or_updated"] == 2
    assert len(due) == 1
    assert marked["marked_sent"] is True


def test_custom_reminder_uses_same_due_and_mark_sent_pipeline(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    created = create_reminder(
        message_text="Reminder: start laundry",
        send_at="2026-05-16T16:00:00",
        db_path=cfg.db_path,
    )
    due = due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)
    marked = mark_reminder_sent(due[0]["id"], db_path=cfg.db_path)

    assert created["created"] is True
    assert due[0]["reason"] == "custom_reminder"
    assert due[0]["message_text"] == "Reminder: start laundry"
    assert marked["marked_sent"] is True
    assert due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path) == []


def test_custom_reminder_message_is_prefixed_once(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    unprefixed = create_reminder(
        message_text="drink water",
        send_at="2026-05-16T16:00:00",
        db_path=cfg.db_path,
    )
    prefixed = create_reminder(
        message_text="Reminder: stretch",
        send_at="2026-05-16T16:05:00",
        db_path=cfg.db_path,
    )

    assert unprefixed["reminder"]["message_text"] == "Reminder: drink water"
    assert prefixed["reminder"]["message_text"] == "Reminder: stretch"


def test_bus_reminder_message_is_prefixed(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)

    result = plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)

    assert all(reminder["message_text"].startswith("Reminder: ") for reminder in result["reminders"])


def test_bus_due_excludes_custom_reminders(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    create_reminder(
        message_text="Reminder: start laundry",
        send_at="2026-05-16T16:00:00",
        db_path=cfg.db_path,
    )

    assert due_bus_notifications(now="2026-05-16T16:01:00", db_path=cfg.db_path) == []
    assert len(due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)) == 1


def test_bus_mark_sent_does_not_mark_custom_reminder(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    created = create_reminder(
        message_text="Reminder: start laundry",
        send_at="2026-05-16T16:00:00",
        db_path=cfg.db_path,
    )

    result = mark_bus_notification_sent(created["reminder"]["id"], db_path=cfg.db_path)

    assert result == {"marked_sent": False, "id": created["reminder"]["id"], "sent_at": None}
    assert len(due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)) == 1


def test_aware_reminder_times_are_converted_to_pacific_local_time(tmp_path: Path) -> None:
    cfg = settings(tmp_path)

    create_reminder(
        message_text="Reminder: stretch",
        send_at="2026-05-16T23:00:00Z",
        db_path=cfg.db_path,
    )

    due = due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)

    assert due[0]["send_at"] == "2026-05-16T16:00:00"


def test_agent_creates_custom_reminder_when_request_has_iso_time(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    agent = SlugOpsAgent(settings=cfg)

    response = agent.run("Remind me to start laundry at 2026-05-16T16:00:00.")

    assert "Reminder: scheduled Telegram reminder for 2026-05-16T16:00:00." in response
    assert due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)[0]["message_text"] == "Reminder: start laundry"


def test_custom_reminder_cli_create_due_and_mark_sent(tmp_path: Path) -> None:
    import scripts.slugops_tool as slugops_tool

    cfg = settings(tmp_path)

    created = slugops_tool._run_command(
        argparse.Namespace(
            command="reminder-create",
            message="Reminder: start laundry",
            send_at="2026-05-16T16:00:00",
            user_id="default",
            channel="telegram",
            reason="custom_reminder",
        ),
        cfg,
    )
    due = slugops_tool._run_command(
        argparse.Namespace(command="reminders-due", now="2026-05-16T16:01:00", channel="telegram", user_id=None),
        cfg,
    )
    marked = slugops_tool._run_command(argparse.Namespace(command="reminder-mark-sent", id=due[0]["id"]), cfg)

    assert created["created"] is True
    assert len(due) == 1
    assert marked["marked_sent"] is True


def test_bus_replan_does_not_cancel_custom_reminders_for_same_day(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)
    create_reminder(
        message_text="Reminder: start laundry",
        send_at="2026-05-16T16:00:00",
        db_path=cfg.db_path,
    )

    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)
    DailyPlanStore(cfg.db_path).save_daily_plan("2026-05-16", {}, "No bus today.", "Plan update")
    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:35:00", db_path=cfg.db_path)

    due = due_reminders(now="2026-05-16T16:01:00", db_path=cfg.db_path)

    assert [reminder["message_text"] for reminder in due] == ["Reminder: start laundry"]


def test_agent_auto_bus_notification_planning_preserves_existing_bus_reminders_on_non_bus_plan(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    save_plan_with_bus(cfg)
    plan_bus_notifications(date="2026-05-16", now="2026-05-16T12:30:00", db_path=cfg.db_path)
    agent = SlugOpsAgent(settings=cfg)

    agent.run("Plan my day around lunch.")

    assert len(due_bus_notifications(now="2026-05-16T12:53:00", db_path=cfg.db_path)) == 2


def test_reminder_delivery_smoke_contract(tmp_path: Path, capsys) -> None:
    import scripts.reminder_delivery_smoke as smoke

    exit_code = smoke.main(["--db-path", str(tmp_path / "slugops.db"), "--message", "Reminder: smoke"])

    captured = capsys.readouterr()
    payload = __import__("json").loads(captured.out)
    assert exit_code == 0
    assert payload["ok"] is True
    assert payload["simulated_send"]["message_text"] == "Reminder: smoke"


def test_reminder_delivery_smoke_fails_when_due_lookup_misses_created_reminder(tmp_path: Path, monkeypatch, capsys) -> None:
    import scripts.reminder_delivery_smoke as smoke

    monkeypatch.setattr(smoke, "due_reminders", lambda **kwargs: [])

    exit_code = smoke.main(["--db-path", str(tmp_path / "slugops.db")])

    captured = capsys.readouterr()
    payload = __import__("json").loads(captured.out)
    assert exit_code == 1
    assert payload["ok"] is False
    assert "not returned" in payload["error"]


def test_reminder_sender_sends_due_reminder_and_marks_sent(tmp_path: Path, monkeypatch, capsys) -> None:
    import scripts.reminder_sender as sender

    cfg = settings(tmp_path)
    create_reminder(
        message_text="Reminder: drink water",
        send_at="2026-05-16T12:00:00",
        db_path=cfg.db_path,
    )
    calls = {}
    monkeypatch.setenv("SLUGOPS_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("SLUGOPS_TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(sender, "_send_telegram_message", lambda **kwargs: calls.setdefault("send", kwargs) or {"message_id": 42})

    exit_code = sender.main(["--once", "--db-path", str(cfg.db_path)])

    captured = capsys.readouterr()
    payload = __import__("json").loads(captured.out)
    assert exit_code == 0
    assert payload["sent"] == 1
    assert calls["send"]["text"] == "Reminder: drink water"
    assert due_reminders(now="2026-05-16T12:01:00", db_path=cfg.db_path) == []


def test_reminder_sender_leaves_reminder_due_when_send_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    import scripts.reminder_sender as sender

    cfg = settings(tmp_path)
    create_reminder(
        message_text="Reminder: drink water",
        send_at="2026-05-16T12:00:00",
        db_path=cfg.db_path,
    )
    monkeypatch.setenv("SLUGOPS_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("SLUGOPS_TELEGRAM_CHAT_ID", "123")

    def fail_send(**kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(sender, "_send_telegram_message", fail_send)

    exit_code = sender.main(["--once", "--db-path", str(cfg.db_path)])

    captured = capsys.readouterr()
    payload = __import__("json").loads(captured.out)
    assert exit_code == 0
    assert payload["sent"] == 0
    assert len(due_reminders(now="2026-05-16T12:01:00", db_path=cfg.db_path)) == 1


def test_reminder_sender_dry_run_does_not_mark_sent(tmp_path: Path, monkeypatch, capsys) -> None:
    import scripts.reminder_sender as sender

    cfg = settings(tmp_path)
    create_reminder(
        message_text="Reminder: drink water",
        send_at="2026-05-16T12:00:00",
        db_path=cfg.db_path,
    )
    monkeypatch.setenv("SLUGOPS_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("SLUGOPS_TELEGRAM_CHAT_ID", "123")

    exit_code = sender.main(["--once", "--dry-run", "--db-path", str(cfg.db_path)])

    captured = capsys.readouterr()
    payload = __import__("json").loads(captured.out)
    assert exit_code == 0
    assert payload["dry_run"] is True
    assert payload["sent"] == 0
    assert len(due_reminders(now="2026-05-16T12:01:00", db_path=cfg.db_path)) == 1
