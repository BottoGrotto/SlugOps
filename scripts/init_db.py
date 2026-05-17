#!/usr/bin/env python3
from slugops.config import get_settings
from slugops.db import init_db


def main() -> None:
    settings = get_settings()
    init_db(settings.db_path)
    print(f"Initialized SlugOps database at {settings.db_path}")


if __name__ == "__main__":
    main()
