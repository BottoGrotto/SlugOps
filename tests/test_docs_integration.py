from __future__ import annotations

import ast
import re
from pathlib import Path

import slugops.mcp_server as mcp_server


ROOT = Path(__file__).resolve().parents[1]


def test_skill_documents_current_mcp_tool_surface() -> None:
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")

    assert _fenced_block_after(skill, "Available MCP tools:") == mcp_server.EXPECTED_TOOL_NAMES
    assert "Morning briefing facts require `morning_insight`" in skill
    assert "calendar_events`, `day_context`, or `morning_insight`" in skill
    assert "dining_menu`, `dining_rag_search`, `food_search`, `day_context`, or `morning_insight`" in skill
    assert "weather`, `weather_at_time`, `day_context`, or `morning_insight`" in skill
    assert "transit_trip`, `transit_estimate`, `next_buses`, `day_context`, or `morning_insight`" in skill
    assert "surf`, `day_context`, or `morning_insight`" in skill


def test_readme_documents_current_mcp_tool_surface_and_launch_forms() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert _fenced_block_after(readme, "The MCP server exposes native tools named with underscores:") == mcp_server.EXPECTED_TOOL_NAMES
    assert "command: /home/<user>/Slugops/scripts/run_mcp.sh" in readme
    assert 'args: ["-m", "slugops.mcp_server"]' in readme
    assert "Use `morning_insight` for morning briefing requests." in readme


def test_cli_docs_include_real_morning_insight_command() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    cli_commands = _cli_parser_commands(ROOT / "scripts" / "slugops_tool.py")

    assert "morning-insight" in cli_commands
    assert "python scripts/slugops_tool.py morning-insight" in readme
    assert "python scripts/slugops_tool.py morning-insight" in skill
    assert "CLI `morning-insight` maps to MCP `morning_insight`" in readme
    assert "CLI `morning-insight` maps to MCP `morning_insight`" in skill


def _fenced_block_after(text: str, marker: str) -> set[str]:
    pattern = re.escape(marker) + r"\s*```text\n(?P<body>.*?)\n```"
    match = re.search(pattern, text, re.DOTALL)
    assert match is not None, f"Missing fenced text block after {marker!r}"
    return {line.strip() for line in match.group("body").splitlines() if line.strip()}


def _cli_parser_commands(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    commands: set[str] = set()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_parser":
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            commands.add(node.args[0].value)

    return commands
