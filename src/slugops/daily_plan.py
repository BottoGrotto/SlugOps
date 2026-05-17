from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from .config import get_settings
from .db import connect, json_dumps, utc_now


def today_text() -> str:
    return date.today().isoformat()


class DailyPlanStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or get_settings().db_path)

    def save_daily_plan(
        self,
        plan_date: str,
        context: dict[str, Any],
        plan_text: str,
        user_request: str | None = None,
        status: str = "active",
    ) -> None:
        with connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO daily_plans
                  (date, generated_at, user_request, context_json, plan_text, status, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                ON CONFLICT(date) DO UPDATE SET
                  user_request = excluded.user_request,
                  context_json = excluded.context_json,
                  plan_text = excluded.plan_text,
                  status = excluded.status,
                  updated_at = excluded.updated_at
                """,
                (plan_date, utc_now(), user_request, json_dumps(context), plan_text, status, utc_now()),
            )

    def get_daily_plan(self, plan_date: str | None = None) -> dict[str, Any] | None:
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM daily_plans WHERE date = ?",
                (plan_date or today_text(),),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["context"] = json.loads(result.pop("context_json"))
        return result

    def update_daily_plan_notes(self, plan_date: str, notes: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute(
                "UPDATE daily_plans SET notes = ?, updated_at = ? WHERE date = ?",
                (notes, utc_now(), plan_date),
            )

    def compare_daily_plan_to_current_context(
        self,
        current_context: dict[str, Any],
        plan_date: str | None = None,
    ) -> dict[str, Any]:
        plan = self.get_daily_plan(plan_date)
        if plan is None:
            return {"has_plan": False, "changes": ["No saved plan for today."]}
        previous = plan["context"]
        changes: list[str] = []
        for key in ("calendar", "weather", "dining", "transit", "surf"):
            if previous.get(key) != current_context.get(key):
                changes.append(f"{key} context changed")
        return {"has_plan": True, "changes": changes, "status": plan["status"]}


def generate_daily_plan(agent: Any, plan_date: str | None = None) -> str:
    return agent.run(f"Generate my morning plan for {plan_date or today_text()}.")
