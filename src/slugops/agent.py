from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .config import Settings, get_settings
from .context_builder import ContextBuilder
from .daily_plan import DailyPlanStore, today_text
from .db import init_db
from .llm import LLMClient
from .memory import MemoryStore
from .notifications import create_reminder, plan_bus_notifications


AVAILABLE_TOOLS = [
    "memory",
    "daily_plan",
    "calendar",
    "weather",
    "dining",
    "transit",
    "surf",
    "bus_notifications",
    "reminders",
    "morning_insight",
]


class SlugOpsAgent:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        init_db(self.settings.db_path)
        self.memory = MemoryStore(self.settings.db_path)
        self.daily_plans = DailyPlanStore(self.settings.db_path)
        self.context_builder = ContextBuilder(self.settings, self.memory, self.daily_plans)
        self.llm = LLMClient(self.settings)
        self.system_prompt = self._load_system_prompt()

    def _load_system_prompt(self) -> str:
        prompt_path = Path(__file__).parent / "prompts" / "system_prompt.md"
        return prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else "You are SlugOps, a UCSC campus-life planning agent."

    def build_context(self, user_request: str) -> dict[str, Any]:
        tool_plan = self.plan_tools(user_request)
        return self.context_builder.build(user_request, tool_plan)

    def plan_tools(self, user_request: str) -> dict[str, Any]:
        return self.llm.select_tools(self.system_prompt, user_request, AVAILABLE_TOOLS)

    def run(self, user_request: str) -> str:
        request = user_request.strip()
        if not request:
            return "Tell SlugOps what you want to plan."

        tool_plan = self.plan_tools(request)
        context = self.context_builder.build(request, tool_plan)
        response = self.llm.generate(self.system_prompt, context, request)

        reminder_result = None
        if tool_plan.get("save_daily_plan"):
            self.daily_plans.save_daily_plan(today_text(), context, response, request)
            reminder_result = self._plan_bus_notifications()
        elif "bus_notifications" in tool_plan.get("tools", []):
            reminder_result = self._plan_bus_notifications()
        if "bus_notifications" in tool_plan.get("tools", []) and reminder_result is not None:
            response += "\n" + _reminder_status_line(reminder_result)
            if not reminder_result.get("created_or_updated"):
                custom_result = _create_custom_reminder(request, self.settings.db_path)
                if custom_result.get("created"):
                    response += "\n" + _custom_reminder_status_line(custom_result)
        if "reminders" in tool_plan.get("tools", []):
            response += "\n" + _custom_reminder_status_line(_create_custom_reminder(request, self.settings.db_path))
        return response

    def _plan_bus_notifications(self) -> dict[str, Any]:
        try:
            return plan_bus_notifications(cancel_stale=False, db_path=self.settings.db_path)
        except Exception:
            return {"planned": False, "created_or_updated": 0, "reason": "Bus reminder planning failed."}


def _reminder_status_line(result: dict[str, Any]) -> str:
    count = result.get("created_or_updated", 0)
    if count:
        return f"Bus reminders: created or updated {count} pending Telegram reminder records."
    return f"Bus reminders: no pending reminders created ({result.get('reason', 'no bus commitment found')})."


def _custom_reminder_status_line(result: dict[str, Any]) -> str:
    if result.get("created"):
        reminder = result["reminder"]
        return f"Reminder: scheduled Telegram reminder for {reminder['send_at']}."
    return f"Reminder: {result['reason']}"


def _create_custom_reminder(request: str, db_path: Path) -> dict[str, Any]:
    parsed = _parse_custom_reminder_request(request)
    if not parsed:
        return {"created": False, "reason": "Please include an ISO date/time for now, for example 2026-05-16T16:00:00."}
    try:
        return create_reminder(message_text=parsed["message_text"], send_at=parsed["send_at"], db_path=db_path)
    except Exception as exc:
        return {"created": False, "reason": str(exc)}


def _parse_custom_reminder_request(request: str) -> dict[str, str] | None:
    time_match = re.search(r"\d{4}-\d{2}-\d{2}T\d{1,2}:\d{2}(?::\d{2})?", request)
    if not time_match:
        return None
    task_match = re.search(r"remind me to\s+(.+?)(?:\s+(?:at|on)\s+\d{4}-\d{2}-\d{2}T|$)", request, re.IGNORECASE)
    task = task_match.group(1).strip(" .") if task_match else request.strip()
    return {"message_text": f"Reminder: {task}", "send_at": time_match.group(0)}
