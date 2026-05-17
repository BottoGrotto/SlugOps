#!/usr/bin/env python3
import argparse

from slugops.config import get_settings
from slugops.db import init_db
from slugops.tools.dining import refresh_dining_menus


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh UCSC FoodPro dining cache.")
    parser.add_argument("--date", default="today")
    parser.add_argument("--hall")
    parser.add_argument("--meal")
    parser.add_argument("--include-nutrition", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    init_db(settings.db_path)
    result = refresh_dining_menus(
        date_text=args.date,
        settings=settings,
        hall=args.hall,
        meal=args.meal,
        include_nutrition=args.include_nutrition,
    )
    scope = "all halls/meals"
    if args.hall or args.meal:
        scope = f"hall={args.hall or '*'} meal={args.meal or '*'}"
    print(
        f"Refreshed {result['count']} dining menus from {result.get('locations', 0)} locations "
        f"for {result['date']} ({scope}, include_nutrition={result.get('include_nutrition')})"
    )
    if result.get("errors"):
        print("Refresh completed with errors:")
        for error in result["errors"]:
            print(f"- {error}")


if __name__ == "__main__":
    main()
