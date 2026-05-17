from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from slugops.config import Settings

LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DAILY_FIELDS = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,wind_speed_10m_max"
HOURLY_FIELDS = "temperature_2m,apparent_temperature,precipitation_probability,precipitation,wind_speed_10m,weather_code"

WEATHER_CODE_DESCRIPTIONS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Dense drizzle",
    56: "Freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Rain showers",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Rain showers",
    82: "Violent rain showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with heavy hail",
}


class WeatherProvider:
    def daily(self, location: str, day: str) -> dict[str, Any]:
        raise NotImplementedError

    def hourly(self, location: str, datetime_text: str) -> dict[str, Any]:
        raise NotImplementedError


class MockWeatherProvider(WeatherProvider):
    def daily(self, location: str, day: str) -> dict[str, Any]:
        return {
            "location": location,
            "date": day,
            "summary": "Cool coastal weather with a chance of light rain in the afternoon.",
            "rain_probability": 45,
            "high_f": 62,
            "low_f": 51,
            "wind_mph": 9,
            "source": "mock",
        }

    def hourly(self, location: str, datetime_text: str) -> dict[str, Any]:
        return {
            "location": location,
            "datetime": datetime_text,
            "temperature_f": 58,
            "rain_probability": 50,
            "wind_mph": 10,
            "summary": "Possible drizzle; bus is a reasonable low-stress choice.",
            "source": "mock",
        }


class OpenMeteoWeatherProvider(WeatherProvider):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def daily(self, location: str, day: str) -> dict[str, Any]:
        payload = self._forecast(
            {
                "daily": DAILY_FIELDS,
                "start_date": day,
                "end_date": day,
            }
        )
        daily = payload.get("daily", {})
        index = _index_for_time(daily, day)
        weather_code = _value(daily, "weather_code", index)
        condition = _condition(weather_code)
        high_f = _value(daily, "temperature_2m_max", index)
        low_f = _value(daily, "temperature_2m_min", index)
        rain_probability = _value(daily, "precipitation_probability_max", index)
        precipitation_inches = _value(daily, "precipitation_sum", index)
        wind_mph = _value(daily, "wind_speed_10m_max", index)
        return {
            "location": location,
            "date": _value(daily, "time", index) or day,
            "summary": _daily_summary(condition, high_f, low_f, rain_probability, wind_mph),
            "condition": condition,
            "weather_code": weather_code,
            "rain_probability": rain_probability,
            "precipitation_inches": precipitation_inches,
            "high_f": high_f,
            "low_f": low_f,
            "wind_mph": wind_mph,
            "source": "open-meteo",
        }

    def hourly(self, location: str, datetime_text: str) -> dict[str, Any]:
        target = _target_hour(datetime_text)
        day = target.date().isoformat()
        payload = self._forecast(
            {
                "hourly": HOURLY_FIELDS,
                "start_date": day,
                "end_date": day,
            }
        )
        hourly = payload.get("hourly", {})
        target_key = target.strftime("%Y-%m-%dT%H:%M")
        index = _index_for_time(hourly, target_key)
        weather_code = _value(hourly, "weather_code", index)
        condition = _condition(weather_code)
        temperature_f = _value(hourly, "temperature_2m", index)
        apparent_temperature_f = _value(hourly, "apparent_temperature", index)
        rain_probability = _value(hourly, "precipitation_probability", index)
        precipitation_inches = _value(hourly, "precipitation", index)
        wind_mph = _value(hourly, "wind_speed_10m", index)
        return {
            "location": location,
            "datetime": target.isoformat(),
            "requested_datetime": datetime_text,
            "summary": _hourly_summary(target, condition, temperature_f, apparent_temperature_f, rain_probability, wind_mph),
            "condition": condition,
            "weather_code": weather_code,
            "temperature_f": temperature_f,
            "apparent_temperature_f": apparent_temperature_f,
            "rain_probability": rain_probability,
            "precipitation_inches": precipitation_inches,
            "wind_mph": wind_mph,
            "source": "open-meteo",
        }

    def _forecast(self, params: dict[str, Any]) -> dict[str, Any]:
        query = {
            "latitude": self.settings.ucsc_latitude,
            "longitude": self.settings.ucsc_longitude,
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "America/Los_Angeles",
            **params,
        }
        with urllib.request.urlopen(f"{FORECAST_URL}?{urllib.parse.urlencode(query)}", timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))


def get_weather_provider(settings: Settings) -> WeatherProvider:
    if settings.weather_provider == "open-meteo":
        return OpenMeteoWeatherProvider(settings)
    return MockWeatherProvider()


def _target_hour(datetime_text: str) -> datetime:
    if not datetime_text:
        raise ValueError("weather-at-time requires an ISO datetime.")
    parsed = datetime.fromisoformat(datetime_text.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
    return parsed.replace(minute=0, second=0, microsecond=0)


def _index_for_time(section: dict[str, Any], time_value: str) -> int:
    times = section.get("time")
    if not isinstance(times, list) or time_value not in times:
        raise ValueError(f"Open-Meteo forecast did not include {time_value}.")
    return times.index(time_value)


def _value(section: dict[str, Any], field: str, index: int) -> Any:
    values = section.get(field)
    if not isinstance(values, list) or index >= len(values):
        return None
    return values[index]


def _condition(weather_code: Any) -> str:
    return WEATHER_CODE_DESCRIPTIONS.get(weather_code, "Weather conditions unavailable")


def _daily_summary(condition: str, high_f: Any, low_f: Any, rain_probability: Any, wind_mph: Any) -> str:
    parts = [condition]
    if high_f is not None:
        parts.append(f"high near {high_f}°F")
    if low_f is not None:
        parts.append(f"low near {low_f}°F")
    if rain_probability is not None:
        parts.append(f"rain chance {rain_probability}%")
    if wind_mph is not None:
        parts.append(f"wind up to {wind_mph} mph")
    return _sentence(parts)


def _hourly_summary(target: datetime, condition: str, temperature_f: Any, apparent_temperature_f: Any, rain_probability: Any, wind_mph: Any) -> str:
    hour = target.strftime("%-I %p") if hasattr(target, "strftime") else target.isoformat()
    details = []
    if temperature_f is not None:
        details.append(f"{temperature_f}°F")
    if apparent_temperature_f is not None:
        details.append(f"feels like {apparent_temperature_f}°F")
    if rain_probability is not None:
        details.append(f"rain chance {rain_probability}%")
    if wind_mph is not None:
        details.append(f"wind {wind_mph} mph")
    return f"{condition} around {hour}: {_join_details(details)}." if details else f"{condition} around {hour}."


def _sentence(parts: list[str]) -> str:
    if len(parts) == 1:
        return f"{parts[0]}."
    if len(parts) == 2:
        return f"{parts[0]} with a {parts[1]}."
    return f"{parts[0]} with a {', '.join(parts[1:-1])}, and {parts[-1]}."


def _join_details(details: list[str]) -> str:
    if len(details) <= 2:
        return " and ".join(details)
    return f"{', '.join(details[:-1])}, and {details[-1]}"
