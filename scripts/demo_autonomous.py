#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from slugops.agent import SlugOpsAgent
from slugops.config import get_settings
from slugops.daily_plan import today_text
from slugops.db import connect, init_db


DEMO_PROMPTS = [
    "Remember that I like vegetarian protein bowls and I usually surf at Cowells / Main Beach.",
    "Plan my day around class, lunch, weather, transit, and a possible surf window.",
    "Am I still on track today? Suggest one adaptive change.",
]


class DemoConsole:
    def __init__(self, no_color: bool = False) -> None:
        self.no_color = no_color

    def stage(self, label: str, message: str) -> None:
        print(f"{self._accent(label.ljust(14))} {message}", flush=True)
        time.sleep(0.18)

    def detail(self, message: str) -> None:
        print(f"  {message}", flush=True)

    def final(self, message: str) -> None:
        print("\n" + self._strong("FINAL RESPONSE"))
        print(message.strip())

    def _accent(self, text: str) -> str:
        return text if self.no_color else f"\033[96m{text}\033[0m"

    def _strong(self, text: str) -> str:
        return text if self.no_color else f"\033[1m{text}\033[0m"


def main() -> None:
    parser = argparse.ArgumentParser(description="Judge-facing autonomous SlugOps demo.")
    parser.add_argument("prompt", nargs="*", help="One prompt to run. Omit with --scripted.")
    parser.add_argument("--scripted", action="store_true", help="Run the three-prompt hackathon demo sequence.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors for recording or logs.")
    parser.add_argument("--show-context", action="store_true", help="Print compact context keys after tool execution.")
    args = parser.parse_args()

    load_dotenv(Path(".env"))
    settings = get_settings()
    init_db(settings.db_path)
    agent = SlugOpsAgent(settings=settings)
    console = DemoConsole(no_color=args.no_color)

    prompts = DEMO_PROMPTS if args.scripted else [" ".join(args.prompt).strip()]
    if not prompts or not prompts[0]:
        prompts = [input("SlugOps prompt> ").strip()]

    print("SlugOps Autonomous Campus Agent")
    print(f"runtime=local-first db={settings.db_path} llm={settings.llm_provider}:{settings.ollama_model}")
    print(f"providers weather={settings.weather_provider} dining={settings.dining_provider} transit={settings.transit_provider} surf={settings.surf_provider}")

    for index, prompt in enumerate(prompts, start=1):
        print("\n" + "=" * 78)
        print(f"PROMPT {index}: {prompt}")
        run_observed(agent, prompt, console, show_context=args.show_context)


def run_observed(agent: SlugOpsAgent, prompt: str, console: DemoConsole, show_context: bool = False) -> None:
    before_log_id = latest_tool_log_id(agent.settings.db_path)

    console.stage("THINKING", "Understanding intent and checking whether memory should change.")
    memory_changes = apply_memory_hints(agent, prompt)
    if memory_changes:
        console.stage("MEMORY WRITE", ", ".join(memory_changes))

    console.stage("PLANNING", "Selecting the minimum useful tools for this request.")
    tool_plan = agent.plan_tools(prompt)
    console.detail(f"tools={tool_plan.get('tools', [])} save_daily_plan={tool_plan.get('save_daily_plan')}")
    console.detail(f"reason={tool_plan.get('reason')}")

    console.stage("MEMORY LOOKUP", "Loading persistent preferences from SQLite.")
    preferences = agent.memory.get_preferences()
    console.detail(memory_summary(preferences))

    console.stage("TOOL CALL", "Executing selected local tools and cached/live providers.")
    context = agent.context_builder.build(prompt, tool_plan)
    print_tool_events(agent.settings.db_path, before_log_id, console)
    if show_context:
        console.detail(f"context_keys={sorted(context.keys())}")

    console.stage("REASONING", "Combining memory, tools, constraints, and prior plan state.")
    response = agent.llm.generate(agent.system_prompt, context, prompt)

    if tool_plan.get("save_daily_plan"):
        console.stage("PERSISTENCE", f"Saving today's plan to SQLite ({today_text()}).")
        agent.daily_plans.save_daily_plan(today_text(), context, response, prompt)

    saved_plan = agent.daily_plans.get_daily_plan()
    if saved_plan:
        console.stage("STATE", f"saved_plan_date={saved_plan['date']} updated_at={saved_plan['updated_at']}")

    console.final(response)


def apply_memory_hints(agent: SlugOpsAgent, prompt: str) -> list[str]:
    lowered = prompt.lower()
    if "remember" not in lowered and "i like" not in lowered and "i don't eat" not in lowered and "i do not eat" not in lowered:
        return []

    changes: list[str] = []
    preferences = agent.memory.get_preferences()

    liked = extract_after(prompt, r"(?:remember that )?i like ([^.]+)")
    if liked:
        foods = sorted(set([*preferences.get("liked_foods", []), liked]))
        agent.memory.save_preference("liked_foods", foods)
        changes.append("liked_foods")

    disliked = extract_after(prompt, r"i (?:don't|do not) eat ([^.]+)")
    if disliked:
        foods = sorted(set([*preferences.get("disliked_foods", []), disliked]))
        agent.memory.save_preference("disliked_foods", foods)
        changes.append("disliked_foods")

    if "vegetarian" in lowered:
        dietary = sorted(set([*preferences.get("dietary_preferences", []), "vegetarian"]))
        agent.memory.save_preference("dietary_preferences", dietary)
        changes.append("dietary_preferences")

    surf_spot = extract_after(prompt, r"(?:surf at|usually surf at|preferred surf spot is) ([^.]+)")
    if surf_spot:
        agent.memory.save_preference("preferred_surf_spots", [surf_spot])
        changes.append("preferred_surf_spots")

    return sorted(set(changes))


def extract_after(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip(" .")
    value = re.sub(r"\s+and\s+i\s+usually\s+surf\s+at\s+.+$", "", value, flags=re.IGNORECASE)
    return value[:120] or None


def latest_tool_log_id(db_path: Path) -> int:
    try:
        with connect(db_path) as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM tool_logs").fetchone()
        return int(row["max_id"])
    except sqlite3.Error:
        return 0


def print_tool_events(db_path: Path, after_id: int, console: DemoConsole) -> None:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, tool_name, output_summary, success
            FROM tool_logs
            WHERE id > ?
            ORDER BY id
            """,
            (after_id,),
        ).fetchall()
    if not rows:
        console.detail("no tool calls were needed")
        return
    for row in rows:
        status = "ok" if row["success"] else "fallback"
        console.detail(f"{status} {row['tool_name']}: {row['output_summary']}")


def memory_summary(preferences: dict[str, Any]) -> str:
    return (
        f"likes={preferences.get('liked_foods', [])[:4]} "
        f"diet={preferences.get('dietary_preferences', [])} "
        f"surf={preferences.get('preferred_surf_spots', [])} "
        f"origin={preferences.get('default_origin')}"
    )


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
