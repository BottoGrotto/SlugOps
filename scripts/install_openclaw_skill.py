#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SKILLS_DIR = Path("/sandbox/.openclaw/skills")
SKILL_NAME = "slugops"


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the SlugOps OpenClaw skill.")
    parser.add_argument("--skills-dir", type=Path, default=DEFAULT_SKILLS_DIR)
    args = parser.parse_args()

    source = PROJECT_ROOT / "SKILL.md"
    target_dir = args.skills_dir / SKILL_NAME
    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target_dir / "SKILL.md")
    print(f"Installed SlugOps skill at {target_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
