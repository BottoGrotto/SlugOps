from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from slugops.config import Settings


class SurfProvider:
    def forecast(self, location: str, day: str, latitude: float | None = None, longitude: float | None = None) -> dict[str, Any]:
        raise NotImplementedError


class MockSurfProvider(SurfProvider):
    def forecast(self, location: str, day: str, latitude: float | None = None, longitude: float | None = None) -> dict[str, Any]:
        return {
            "location": location,
            "date": day,
            "latitude": latitude,
            "longitude": longitude,
            "wave_height_ft": "2-3",
            "tide": "mid rising",
            "wind": "light onshore after lunch",
            "quality": "fair early, weaker after 2 PM",
            "best_window": "8:00 AM - 10:30 AM",
            "source": "mock",
        }


class OpenMeteoMarineSurfProvider(SurfProvider):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def forecast(self, location: str, day: str, latitude: float | None = None, longitude: float | None = None) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {
                "latitude": latitude if latitude is not None else self.settings.surf_latitude,
                "longitude": longitude if longitude is not None else self.settings.surf_longitude,
                "hourly": ",".join(
                    [
                        "wave_height",
                        "wave_direction",
                        "wave_period",
                        "wind_wave_height",
                        "wind_wave_period",
                        "swell_wave_height",
                        "swell_wave_direction",
                        "swell_wave_period",
                    ]
                ),
                "length_unit": "imperial",
                "timezone": "America/Los_Angeles",
                "start_date": day,
                "end_date": day,
            }
        )
        with urllib.request.urlopen(f"https://marine-api.open-meteo.com/v1/marine?{query}", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        hourly = payload.get("hourly", {})
        best_index = self._best_hour_index(hourly)
        wave_height = self._value(hourly, "wave_height", best_index)
        wave_period = self._value(hourly, "wave_period", best_index)
        swell_height = self._value(hourly, "swell_wave_height", best_index)
        swell_period = self._value(hourly, "swell_wave_period", best_index)
        best_time = self._value(hourly, "time", best_index)
        return {
            "location": location,
            "date": day,
            "latitude": latitude if latitude is not None else self.settings.surf_latitude,
            "longitude": longitude if longitude is not None else self.settings.surf_longitude,
            "wave_height_ft": wave_height,
            "wave_period_seconds": wave_period,
            "swell_height_ft": swell_height,
            "swell_period_seconds": swell_period,
            "wave_direction_degrees": self._value(hourly, "wave_direction", best_index),
            "swell_direction_degrees": self._value(hourly, "swell_wave_direction", best_index),
            "best_window": best_time,
            "quality": self._quality(wave_height, wave_period, swell_height, swell_period),
            "source": "open-meteo-marine",
        }

    def _best_hour_index(self, hourly: dict[str, Any]) -> int:
        periods = hourly.get("swell_wave_period") or hourly.get("wave_period") or []
        heights = hourly.get("swell_wave_height") or hourly.get("wave_height") or []
        if not periods or not heights:
            return 0
        scores = []
        for index, period in enumerate(periods):
            height = heights[index] if index < len(heights) else 0
            scores.append((float(period or 0) * 0.7) + (float(height or 0) * 0.3))
        return max(range(len(scores)), key=lambda index: scores[index])

    def _value(self, hourly: dict[str, Any], key: str, index: int) -> Any:
        values = hourly.get(key) or []
        if not values:
            return None
        safe_index = min(index, len(values) - 1)
        return values[safe_index]

    def _quality(
        self,
        wave_height: float | None,
        wave_period: float | None,
        swell_height: float | None,
        swell_period: float | None,
    ) -> str:
        height = float(swell_height or wave_height or 0)
        period = float(swell_period or wave_period or 0)
        if height >= 2 and period >= 10:
            return "promising surf window; confirm wind and tide locally before going."
        if height >= 1.5 and period >= 8:
            return "small but workable Santa Cruz surf window."
        return "likely weak surf; treat it as optional unless you mainly want a paddle."


def get_surf_provider(settings: Settings) -> SurfProvider:
    if settings.surf_provider in {"open-meteo-marine", "openmeteo", "live"}:
        return OpenMeteoMarineSurfProvider(settings)
    return MockSurfProvider()
