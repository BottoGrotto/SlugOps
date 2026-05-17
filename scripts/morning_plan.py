#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

from slugops.config import get_settings
from slugops.db import init_db, utc_now
from slugops.tools.morning import get_morning_insight


def main() -> None:
    settings = get_settings()
    init_db(settings.db_path)
    response = json.dumps(
        {
            "ok": True,
            "command": "morning-insight",
            "result": get_morning_insight(settings=settings),
        },
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    )
    log_file = Path(settings.log_dir) / "morning_plan.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(f"\n[{utc_now()}]\n{response}\n")
    print(response)


if __name__ == "__main__":
    main()
