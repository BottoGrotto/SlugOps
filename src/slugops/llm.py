from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import Settings, get_settings


class LLMClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def generate(self, system_prompt: str, context: dict[str, Any], user_request: str) -> str:
        provider = self.settings.llm_provider.lower()
        if provider == "mock":
            return self._mock_generate(context, user_request)
        if provider == "ollama":
            try:
                response = self._ollama_generate(system_prompt, context, user_request)
                if response.strip():
                    return response
                retry = self._ollama_generate_direct(context, user_request)
                return retry if retry.strip() else "Local model returned an empty response after retry."
            except (OSError, urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                return f"Local model call failed: {exc}"
        return self._mock_generate(context, user_request, error=f"Unsupported LLM provider: {provider}")

    def select_tools(self, system_prompt: str, user_request: str, available_tools: list[str]) -> dict[str, Any]:
        provider = self.settings.llm_provider.lower()
        if provider == "mock":
            return self._mock_select_tools(user_request, available_tools)
        if provider == "ollama":
            try:
                raw = self._ollama_tool_plan(system_prompt, user_request, available_tools)
                plan = self._parse_tool_plan(raw, available_tools)
                violations = self._tool_plan_violations(user_request, plan)
                if violations:
                    repaired_raw = self._ollama_repair_tool_plan(system_prompt, user_request, available_tools, plan, violations)
                    plan = self._parse_tool_plan(repaired_raw, available_tools)
                return plan
            except (OSError, urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, ValueError) as exc:
                raise RuntimeError(f"Local model tool routing failed: {exc}") from exc
        return self._mock_select_tools(user_request, available_tools)

    def _ollama_generate(self, system_prompt: str, context: dict[str, Any], user_request: str) -> str:
        compact_context = self._compact_context(context)
        prompt = (
            f"{system_prompt}\n\n"
            f"Compact structured context JSON:\n{json.dumps(compact_context, ensure_ascii=False, indent=2)}\n\n"
            f"User request: {user_request}\n\n"
            "The tool calls have already happened. Do not emit JSON tool calls. "
            "Write the final user-facing response in concise plain English. "
            "If the user asks for a day plan, format the answer as a timed schedule with short rationale bullets. "
            "Any live factual claim about calendar, dining, weather, transit, surf, or memory must be present in the supplied context. "
            "If current tool data is unavailable, say 'I can't verify X from the current tool data' and then state only what the context verifies. "
            "Do not turn mock or stale provider data into a claim about the user's real world. "
            "Treat calendar events as hard commitments. Do not schedule optional activities during calendar events; if there is no safe window, say so. "
            "Use only the supplied context. If the user asks to create or modify a calendar event, "
            "propose the exact event details and ask for confirmation instead of claiming it was created."
        )
        payload = {
            "model": self.settings.ollama_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2, "num_predict": 1400},
        }
        request = urllib.request.Request(
            f"{self.settings.ollama_base_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data["message"]["content"].strip()

    def _ollama_generate_direct(self, context: dict[str, Any], user_request: str) -> str:
        compact_context = self._compact_context(context)
        prompt = (
            "You are SlugOps. The tools already ran. Do not call tools. Do not output JSON.\n"
            "Write the final answer only. If planning a day, format it as a timed schedule. "
            "Use only facts in the supplied context. Label unavailable, stale, or mock calendar, dining, weather, transit, and surf data. "
            "Treat calendar events as hard commitments and do not schedule optional activities during them.\n\n"
            f"User request: {user_request}\n\n"
            f"Context:\n{json.dumps(compact_context, ensure_ascii=False)}"
        )
        payload = {
            "model": self.settings.ollama_model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2, "num_predict": 1200},
        }
        request = urllib.request.Request(
            f"{self.settings.ollama_base_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data["message"]["content"].strip()

    def _ollama_tool_plan(self, system_prompt: str, user_request: str, available_tools: list[str]) -> str:
        prompt = (
            "Decide which SlugOps tools are needed before answering the user. "
            "Return only JSON with keys tools, save_daily_plan, and reason. "
            f"Available tools: {available_tools}. "
            "Use only tools that materially help answer the request. "
            "Hard requirements: "
            "Always include memory. "
            "Include daily_plan and set save_daily_plan true when the user asks to plan my day, make a day plan, generate a morning plan, or schedule today. "
            "Include calendar for class, schedule, event, free-time, on-track, or day-planning requests. "
            "Include weather when the user asks about a day plan, outdoor activity, transit comfort, rain, heat, wind, or surf. "
            "Include dining when the user asks about food, meals, lunch, dinner, breakfast, or a day plan with meals. "
            "Include transit when the user asks about bus, walking, travel, arrival, leaving, campus movement, or a day plan. "
            "Include bus_notifications when the user asks to remind, notify, alert, or make sure they catch a bus. "
            "Include reminders when the user asks for a non-bus reminder, notification, or alert. "
            "Include surf when the request contains the word surf, waves, beach, paddle, or surf window. "
            "Use morning_insight instead of separate context tools when the user asks for a morning insight or morning briefing. "
            "If the user asks whether they are on track, include daily_plan plus current context tools needed to compare changes: calendar, weather, dining, and transit. "
            f"User request: {user_request}"
        )
        payload = {
            "model": self.settings.ollama_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.0, "num_predict": 180},
        }
        request = urllib.request.Request(
            f"{self.settings.ollama_base_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data["message"]["content"].strip()

    def _ollama_repair_tool_plan(
        self,
        system_prompt: str,
        user_request: str,
        available_tools: list[str],
        previous_plan: dict[str, Any],
        violations: list[str],
    ) -> str:
        prompt = (
            "Your previous SlugOps tool plan violated explicit routing requirements. "
            "Return corrected JSON only with keys tools, save_daily_plan, and reason. "
            f"Available tools: {available_tools}. "
            f"User request: {user_request}. "
            f"Previous JSON: {json.dumps(previous_plan, ensure_ascii=False)}. "
            f"Violations to fix: {violations}."
        )
        payload = {
            "model": self.settings.ollama_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.0, "num_predict": 180},
        }
        request = urllib.request.Request(
            f"{self.settings.ollama_base_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data["message"]["content"].strip()

    def _compact_context(self, context: dict[str, Any]) -> dict[str, Any]:
        compact: dict[str, Any] = {
            "user_request": context.get("user_request"),
            "tool_plan": context.get("tool_plan"),
            "constraints": context.get("constraints", []),
            "grounding": context.get("grounding", {}),
        }
        if "preferences" in context:
            prefs = context["preferences"]
            compact["preferences"] = {
                "liked_foods": prefs.get("liked_foods", [])[:8],
                "disliked_foods": prefs.get("disliked_foods", [])[:8],
                "dietary_preferences": prefs.get("dietary_preferences", []),
                "preferred_dining_halls": prefs.get("preferred_dining_halls", []),
                "preferred_surf_spots": prefs.get("preferred_surf_spots", []),
                "default_origin": prefs.get("default_origin"),
            }
        if "saved_daily_plan" in context:
            plan = context["saved_daily_plan"] or {}
            compact["saved_daily_plan"] = {
                "date": plan.get("date"),
                "status": plan.get("status"),
                "notes": plan.get("notes"),
                "user_request": _truncate(plan.get("user_request"), 240),
                "calendar_truth_rule": "Saved daily-plan prose is not evidence of calendar events. Calendar facts must come from calendar.events.",
            } if plan else None
        if "calendar" in context:
            calendar = context["calendar"]
            compact["calendar"] = {
                "events": [
                    {
                        "title": event.get("title"),
                        "start": event.get("start"),
                        "end": event.get("end"),
                        "location": event.get("location"),
                        "source": event.get("source"),
                        "reason": event.get("reason"),
                        "grounding": event.get("grounding"),
                    }
                    for event in calendar.get("events", [])[:6]
                ],
                "free_blocks": calendar.get("free_blocks", [])[:6],
            }
        for key in ("weather", "transit", "surf"):
            if key in context:
                compact[key] = context[key]
        if "dining" in context:
            compact["dining"] = _compact_dining(context["dining"])
        if "morning_insight" in context:
            compact["morning_insight"] = context["morning_insight"]
        return compact

    def _parse_tool_plan(self, raw: str, available_tools: list[str]) -> dict[str, Any]:
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end < start:
            raise ValueError("Tool plan was not JSON.")
        parsed = json.loads(raw[start : end + 1])
        requested_tools = parsed.get("tools", [])
        if not isinstance(requested_tools, list):
            raise ValueError("Tool plan tools must be a list.")
        allowed = set(available_tools)
        tools = [tool for tool in requested_tools if tool in allowed]
        if "memory" not in tools:
            tools.insert(0, "memory")
        return {
            "tools": tools,
            "save_daily_plan": bool(parsed.get("save_daily_plan", False)),
            "reason": str(parsed.get("reason", "Agent-selected context.")),
        }

    def _tool_plan_violations(self, user_request: str, plan: dict[str, Any]) -> list[str]:
        lowered = user_request.lower()
        tools = set(plan.get("tools", []))
        violations = []
        if "surf" in lowered and "surf" not in tools:
            violations.append("Request contains 'surf'; include surf.")
        if any(term in lowered for term in ("morning insight", "morning briefing")) and "morning_insight" not in tools:
            violations.append("Morning insight request; include morning_insight.")
        if any(term in lowered for term in ("plan my day", "make a day plan", "morning plan", "schedule today")):
            if "daily_plan" not in tools:
                violations.append("Day planning request; include daily_plan.")
            if not plan.get("save_daily_plan"):
                violations.append("Day planning request; set save_daily_plan true.")
        if any(term in lowered for term in ("what's my schedule", "what is my schedule", "show my schedule", "view my schedule")):
            if plan.get("save_daily_plan"):
                violations.append("Read-only schedule request; do not save or replace the daily plan.")
        if "on track" in lowered:
            for tool in ("daily_plan", "calendar", "weather", "dining", "transit"):
                if tool not in tools:
                    violations.append(f"On-track request needs current context; include {tool}.")
            if plan.get("save_daily_plan") and not any(term in lowered for term in ("save", "update my plan", "replace my plan")):
                violations.append("On-track status check should not save or replace the daily plan unless the user explicitly asks.")
        if any(term in lowered for term in ("remind", "notify", "alert")) and "bus" in lowered:
            if "daily_plan" not in tools:
                violations.append("Bus reminder request needs the saved daily plan; include daily_plan.")
            if "bus_notifications" not in tools:
                violations.append("Bus reminder request; include bus_notifications.")
        if any(term in lowered for term in ("remind", "notify", "alert")) and "bus" not in lowered:
            if "reminders" not in tools:
                violations.append("Custom reminder request; include reminders.")
        return violations

    def _mock_select_tools(self, user_request: str, available_tools: list[str]) -> dict[str, Any]:
        lowered = user_request.lower()
        read_only_schedule = any(term in lowered for term in ("what's my schedule", "what is my schedule", "show my schedule", "view my schedule"))
        tools = ["memory"]
        if any(term in lowered for term in ("morning insight", "morning briefing")):
            tools.append("morning_insight")
        if any(term in lowered for term in ("plan my day", "morning plan", "schedule", "on track", "today", "free", "class")):
            tools.extend(["daily_plan", "calendar", "weather", "dining", "transit"])
        if any(term in lowered for term in ("eat", "food", "lunch", "dinner", "breakfast", "dining", "vegetarian", "protein")):
            tools.append("dining")
        if any(term in lowered for term in ("rain", "weather", "cold", "hot", "wind")):
            tools.append("weather")
        if any(term in lowered for term in ("bus", "walk", "transit", "leave", "arrive", "route")):
            tools.append("transit")
        if any(term in lowered for term in ("remind", "notify", "alert")) and "bus" in lowered:
            tools.extend(["daily_plan", "bus_notifications"])
        elif any(term in lowered for term in ("remind", "notify", "alert")):
            tools.append("reminders")
        if any(term in lowered for term in ("calendar", "class", "event", "free", "meeting")):
            tools.append("calendar")
        if "surf" in lowered:
            tools.append("surf")
        if any(term in lowered for term in ("what was my plan", "saved plan", "morning plan", "on track")):
            tools.append("daily_plan")
        selected = [tool for tool in dict.fromkeys(tools) if tool in available_tools]
        save_daily_plan = (
            any(term in lowered for term in ("plan my day", "make a day plan", "morning plan", "generate my morning plan", "schedule today"))
            and not read_only_schedule
        )
        return {
            "tools": selected,
            "save_daily_plan": save_daily_plan,
            "reason": "Local semantic router selected the minimum useful context for this request.",
        }

    def _mock_generate(self, context: dict[str, Any], user_request: str, error: str | None = None) -> str:
        calendar = context.get("calendar", {}).get("events", [])
        morning = context.get("morning_insight", {})
        weather = context.get("weather", {})
        dining = context.get("dining", {})
        transit = context.get("transit", {})
        surf = context.get("surf", {})
        hall = dining.get("hall") or (dining.get("menus", [{}])[0].get("hall") if dining.get("menus") else None)
        intro = "SlugOps response"
        if error:
            intro += f" (deterministic synthesis after local model issue: {error})"
        lines = [f"{intro}:"]
        lowered = user_request.lower()
        if morning:
            lines.append("Morning Insight:")
            schedule = morning.get("schedule", {})
            morning_dining = morning.get("dining", {})
            morning_weather = morning.get("weather", {})
            morning_transit = morning.get("transit", {})
            lines.append(f"- Schedule: {schedule.get('summary', 'Schedule unavailable.')}")
            if morning_dining.get("recommendations"):
                names = [item.get("name") for item in morning_dining["recommendations"][:3] if item.get("name")]
                lines.append(f"- Dining & Nutrition: {morning_dining.get('hall') or 'Dining'} options include {', '.join(names)}.")
            elif morning_dining.get("grounding", {}).get("unavailable"):
                lines.append("- Dining & Nutrition: dining data is unavailable.")
            if morning_weather:
                lines.append(f"- Weather: {morning_weather.get('summary', 'Weather unavailable.')}")
            if morning_transit.get("enabled"):
                lines.append(f"- Transit: {morning_transit.get('summary', 'Transit data unavailable.')}")
            if morning.get("reminders"):
                lines.append(f"- Reminders: {len(morning['reminders'])} due reminder(s).")
            if morning.get("unavailable"):
                sources = sorted({item.get("source", "unknown") for item in morning["unavailable"]})
                lines.append(f"- Unavailable: {', '.join(sources)}.")
            lines.append("Reasoning: this response is grounded only in the morning_insight tool result.")
            return "\n".join(lines)
        if any(term in lowered for term in ("plan my day", "morning plan", "schedule", "on track", "still on track")):
            lines.append("Schedule-style plan:")
            if calendar:
                real_events = [
                    event
                    for event in calendar
                    if not str(event.get("source", "")).endswith("unavailable") and event.get("source") != "mock"
                ]
                if real_events:
                    first = real_events[0]
                    lines.append(f"- {_time_label(first.get('start'))}: Calendar anchor: {first.get('title', 'your next event')} at {first.get('location') or 'calendar location'}")
                elif any(event.get("source") == "mock" for event in calendar):
                    lines.append("- 08:00: Calendar data is mock, so I can't verify your real commitments from the current tool data.")
                else:
                    lines.append("- 08:00: Calendar is unavailable, so verify commitments manually and keep conservative buffers.")
            if weather:
                prefix = "Mock weather note" if weather.get("source") == "mock" else "Weather check"
                lines.append(f"- 08:15: {prefix}: {weather.get('summary', 'weather unavailable')}")
            transit_trip = transit.get("trip", {})
            option = (transit_trip.get("options") or [{}])[0]
            if option:
                lines.append(
                    f"- {_time_label(option.get('departure'))}: Transit: use "
                    f"route {option.get('route')} from {option.get('boarding_stop', {}).get('name')} "
                    f"toward {option.get('alighting_stop', {}).get('name')}."
                )
            elif transit:
                recommendation = transit_trip.get("recommendation") or transit.get("estimate", {}).get("recommendation")
                if recommendation:
                    lines.append(f"- 09:00: Transit: {recommendation}")
            food_items = _dining_item_names(dining)
            if hall and food_items:
                lines.append(f"- 12:00: Lunch at {hall}; good candidates include {', '.join(food_items[:3])}.")
            elif hall:
                lines.append(f"- 12:00: Lunch at {hall}.")
            if surf and surf.get("enabled") is not False:
                lines.append(f"- 16:30: Surf option: {surf.get('quality', 'surf context unavailable')}")
            if "on track" in lowered or "adaptive" in lowered:
                lines.append("- Adaptive change: keep a 15 minute buffer before transit or class, then move surf later if the calendar tightens.")
        else:
            if hall:
                lines.append(f"Dining context: {hall} has menu data available for the agent to reason over.")
            if "calendar" in context:
                lines.append(f"Calendar: {len(calendar)} event(s) considered.")
            if "weather" in context:
                lines.append(f"Weather note: {weather.get('summary', 'Weather unavailable')}")
            if "transit" in context:
                recommendation = transit.get("trip", {}).get("recommendation") or transit.get("estimate", {}).get("source")
                lines.append(f"Transit context: {recommendation}")
            if surf and surf.get("enabled") is not False:
                lines.append(f"Surf note: {surf.get('quality', 'Surf context unavailable')}")
        if "calendar" in context and any(term in user_request.lower() for term in ("add", "create", "schedule")):
            lines.append("Calendar action: propose the event details and ask for confirmation before writing.")
        lines.append("Reasoning: this response is grounded only in retrieved memory and tool results.")
        return "\n".join(lines)


def _compact_dining(dining: dict[str, Any]) -> dict[str, Any]:
    if "menus" in dining:
        return {
            "date": dining.get("date"),
            "ok": dining.get("ok"),
            "unavailable": dining.get("unavailable"),
            "grounding": dining.get("grounding"),
            "menus": [_compact_dining(menu) for menu in dining.get("menus", [])[:3]],
        }
    items = dining.get("items", [])
    return {
        "hall": dining.get("hall"),
        "meal": dining.get("meal"),
        "date": dining.get("date"),
        "source": dining.get("source"),
        "fetched_at": dining.get("fetched_at"),
        "is_stale": dining.get("is_stale"),
        "unavailable": dining.get("unavailable"),
        "unavailable_reason": dining.get("unavailable_reason"),
        "grounding": dining.get("grounding"),
        "message": dining.get("message"),
        "items": [
            {
                "name": item.get("name"),
                "station": item.get("station"),
                "dietary_tags": item.get("dietary_tags", []),
            }
            for item in items[:20]
        ],
    }


def _dining_item_names(dining: dict[str, Any]) -> list[str]:
    if "menus" in dining:
        names: list[str] = []
        for menu in dining.get("menus", []):
            names.extend(_dining_item_names(menu))
        return names
    ignored = {"recipe description", "qty", "portion", "amount", "nutrition facts"}
    names = []
    for item in dining.get("items", []):
        name = item.get("name")
        if not name:
            continue
        normalized = str(name).strip().lower()
        if not normalized or normalized in ignored or normalized.endswith(" ea") or normalized.endswith(" oz"):
            continue
        names.append(str(name))
    return names


def _truncate(value: Any, limit: int) -> Any:
    if not isinstance(value, str):
        return value
    return value if len(value) <= limit else value[:limit] + "..."


def _time_label(value: Any) -> str:
    if not isinstance(value, str):
        return "TBD"
    if "T" in value:
        return value.split("T", 1)[1][:5]
    return value[:5] if len(value) >= 5 else value
