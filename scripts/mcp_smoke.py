#!/usr/bin/env python3
from __future__ import annotations

from slugops.config import get_settings
from slugops.mcp_server import EXPECTED_TOOL_NAMES, SlugOpsMCPTools, create_server


def main() -> None:
    settings = get_settings()
    create_server(settings)
    tools = SlugOpsMCPTools(settings)
    preferences = tools.preferences()
    print("SlugOps MCP smoke: ok")
    print(f"db={settings.db_path}")
    print(f"tool_count={len(EXPECTED_TOOL_NAMES)}")
    print("tools=" + ", ".join(sorted(EXPECTED_TOOL_NAMES)))
    print(f"memory_keys={len(preferences)}")


if __name__ == "__main__":
    main()
