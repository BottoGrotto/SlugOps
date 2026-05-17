from __future__ import annotations

from slugops.agent import SlugOpsAgent


def generate_morning_plan() -> str:
    agent = SlugOpsAgent()
    return agent.run("Generate my morning plan.")
