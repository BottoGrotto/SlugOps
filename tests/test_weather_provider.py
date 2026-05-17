from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from slugops.config import Settings
from slugops.db import init_db
from slugops.providers.weather_provider import OpenMeteoWeatherProvider
from slugops.tools.weather import get_weather_at_time


def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "slugops.db"
    init_db(db_path)
    return Settings(db_path=db_path, weather_provider="open-meteo")


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def test_open_meteo_daily_uses_live_daily_fields(tmp_path: Path, monkeypatch) -> None:
    calls = {}

    def fake_urlopen(url, timeout):
        query = parse_qs(urlparse(url).query)
        calls["query"] = query
        return FakeResponse(
            {
                "daily": {
                    "time": ["2026-05-16"],
                    "weather_code": [61],
                    "temperature_2m_max": [64.4],
                    "temperature_2m_min": [51.2],
                    "precipitation_probability_max": [70],
                    "precipitation_sum": [0.18],
                    "wind_speed_10m_max": [13.5],
                }
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = OpenMeteoWeatherProvider(settings(tmp_path)).daily("UCSC", "2026-05-16")

    assert result == {
        "location": "UCSC",
        "date": "2026-05-16",
        "summary": "Rain showers with a high near 64.4°F, low near 51.2°F, rain chance 70%, and wind up to 13.5 mph.",
        "condition": "Rain showers",
        "weather_code": 61,
        "rain_probability": 70,
        "precipitation_inches": 0.18,
        "high_f": 64.4,
        "low_f": 51.2,
        "wind_mph": 13.5,
        "source": "open-meteo",
    }
    assert calls["query"]["daily"] == [
        "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,wind_speed_10m_max"
    ]
    assert calls["query"]["start_date"] == ["2026-05-16"]
    assert calls["query"]["end_date"] == ["2026-05-16"]
    assert calls["query"]["temperature_unit"] == ["fahrenheit"]
    assert calls["query"]["wind_speed_unit"] == ["mph"]
    assert calls["query"]["precipitation_unit"] == ["inch"]


def test_open_meteo_hourly_returns_matching_hour(tmp_path: Path, monkeypatch) -> None:
    calls = {}

    def fake_urlopen(url, timeout):
        query = parse_qs(urlparse(url).query)
        calls["query"] = query
        return FakeResponse(
            {
                "hourly": {
                    "time": ["2026-05-16T13:00", "2026-05-16T14:00", "2026-05-16T15:00"],
                    "temperature_2m": [58.0, 60.5, 59.3],
                    "apparent_temperature": [56.0, 58.8, 57.1],
                    "precipitation_probability": [20, 65, 70],
                    "precipitation": [0.0, 0.04, 0.08],
                    "wind_speed_10m": [8.1, 12.2, 11.5],
                    "weather_code": [3, 61, 61],
                }
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = OpenMeteoWeatherProvider(settings(tmp_path)).hourly("UCSC", "2026-05-16T14:37:00-07:00")

    assert result == {
        "location": "UCSC",
        "datetime": "2026-05-16T14:00:00",
        "requested_datetime": "2026-05-16T14:37:00-07:00",
        "summary": "Rain showers around 2 PM: 60.5°F, feels like 58.8°F, rain chance 65%, and wind 12.2 mph.",
        "condition": "Rain showers",
        "weather_code": 61,
        "temperature_f": 60.5,
        "apparent_temperature_f": 58.8,
        "rain_probability": 65,
        "precipitation_inches": 0.04,
        "wind_mph": 12.2,
        "source": "open-meteo",
    }
    assert calls["query"]["hourly"] == [
        "temperature_2m,apparent_temperature,precipitation_probability,precipitation,wind_speed_10m,weather_code"
    ]
    assert calls["query"]["start_date"] == ["2026-05-16"]
    assert calls["query"]["end_date"] == ["2026-05-16"]


def test_open_meteo_hourly_converts_utc_request_to_local_hour(tmp_path: Path, monkeypatch) -> None:
    def fake_urlopen(url, timeout):
        return FakeResponse(
            {
                "hourly": {
                    "time": ["2026-05-16T06:00", "2026-05-16T07:00"],
                    "temperature_2m": [55.0, 56.0],
                    "apparent_temperature": [53.0, 54.0],
                    "precipitation_probability": [10, 15],
                    "precipitation": [0.0, 0.0],
                    "wind_speed_10m": [4.0, 5.0],
                    "weather_code": [0, 1],
                }
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = OpenMeteoWeatherProvider(settings(tmp_path)).hourly("UCSC", "2026-05-16T14:00:00Z")

    assert result["datetime"] == "2026-05-16T07:00:00"
    assert result["condition"] == "Mainly clear"


def test_weather_at_time_reports_invalid_datetime_safely(tmp_path: Path) -> None:
    result = get_weather_at_time(datetime_text="not-a-date", settings=settings(tmp_path))

    assert result["source"] == "error"
    assert result["summary"] == "Weather unavailable."
