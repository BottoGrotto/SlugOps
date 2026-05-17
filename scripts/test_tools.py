#!/usr/bin/env python3
from slugops.tools.calendar import summarize_calendar
from slugops.tools.dining import get_dininghall_menu
from slugops.tools.surf import get_surf_forecast
from slugops.tools.transit import estimate_travel_time
from slugops.tools.weather import get_weather


def main() -> None:
    print("Weather:", get_weather())
    print("Dining:", get_dininghall_menu(hall="cowell", meal="lunch"))
    print("Transit:", estimate_travel_time("Cowell College", "Engineering 2"))
    print("Calendar:", summarize_calendar())
    print("Surf:", get_surf_forecast())


if __name__ == "__main__":
    main()
