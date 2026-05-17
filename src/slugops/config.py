from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    db_path: Path = field(default_factory=lambda: Path(os.getenv("SLUGOPS_DB_PATH", PROJECT_ROOT / "data" / "slugops.db")))
    log_dir: Path = field(default_factory=lambda: Path(os.getenv("SLUGOPS_LOG_DIR", PROJECT_ROOT / "logs")))
    llm_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_LLM_PROVIDER", "ollama"))
    ollama_base_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("SLUGOPS_OLLAMA_MODEL", "nemotron"))
    openai_base_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_LLM_BASE_URL", "http://127.0.0.1:8000/v1"))
    openai_model: str = field(default_factory=lambda: os.getenv("SLUGOPS_LLM_MODEL", "nemotron"))
    openai_api_key: str = field(default_factory=lambda: os.getenv("SLUGOPS_LLM_API_KEY", ""))
    google_client_secret_file: str = field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_SECRET_FILE", ""))
    google_token_file: Path = field(default_factory=lambda: Path(os.getenv("GOOGLE_TOKEN_FILE", PROJECT_ROOT / "data" / "google_token.json")))
    weather_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_WEATHER_PROVIDER", "mock"))
    news_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_NEWS_PROVIDER", "google-news-rss"))
    dining_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_DINING_PROVIDER", "mock"))
    dining_fetch_nutrition: bool = field(default_factory=lambda: _env_bool("SLUGOPS_DINING_FETCH_NUTRITION", False))
    transit_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_TRANSIT_PROVIDER", "mock"))
    gtfs_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_GTFS_URL", "https://developer.scmetro.org/gtfs.zip"))
    gtfs_zip_path: Path = field(default_factory=lambda: Path(os.getenv("SLUGOPS_GTFS_ZIP_PATH", PROJECT_ROOT / "data" / "gtfs.zip")))
    gtfs_realtime_enabled: bool = field(default_factory=lambda: _env_bool("SLUGOPS_GTFS_REALTIME", False))
    gtfs_rt_trip_updates_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_GTFS_RT_TRIP_UPDATES_URL", "https://rt.scmetro.org/gtfsrt/trips"))
    gtfs_rt_vehicle_positions_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_GTFS_RT_VEHICLE_POSITIONS_URL", "https://rt.scmetro.org/gtfsrt/vehicles"))
    gtfs_rt_alerts_url: str = field(default_factory=lambda: os.getenv("SLUGOPS_GTFS_RT_ALERTS_URL", "https://rt.scmetro.org/gtfsrt/alerts"))
    calendar_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_CALENDAR_PROVIDER", "auto"))
    surf_provider: str = field(default_factory=lambda: os.getenv("SLUGOPS_SURF_PROVIDER", "mock"))
    mcp_allow_mutations: bool = field(default_factory=lambda: _env_bool("SLUGOPS_MCP_ALLOW_MUTATIONS", False))
    mcp_allow_plan_writes: bool = field(default_factory=lambda: _env_bool("SLUGOPS_MCP_ALLOW_PLAN_WRITES", False))
    mcp_allow_preference_writes: bool = field(default_factory=lambda: _env_bool("SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES", False))
    mcp_allow_calendar_writes: bool = field(default_factory=lambda: _env_bool("SLUGOPS_MCP_ALLOW_CALENDAR_WRITES", False))
    ucsc_latitude: float = field(default_factory=lambda: float(os.getenv("SLUGOPS_UCSC_LATITUDE", "36.9914")))
    ucsc_longitude: float = field(default_factory=lambda: float(os.getenv("SLUGOPS_UCSC_LONGITUDE", "-122.0583")))
    surf_latitude: float = field(default_factory=lambda: float(os.getenv("SLUGOPS_SURF_LATITUDE", "36.9607")))
    surf_longitude: float = field(default_factory=lambda: float(os.getenv("SLUGOPS_SURF_LONGITUDE", "-122.0250")))
    default_origin: str = field(default_factory=lambda: os.getenv("SLUGOPS_DEFAULT_ORIGIN", "Cowell College"))
    default_destination: str = field(default_factory=lambda: os.getenv("SLUGOPS_DEFAULT_DESTINATION", "Engineering 2"))
    safe_mock_mode: bool = field(default_factory=lambda: _env_bool("SLUGOPS_SAFE_MOCK_MODE", True))


def get_settings() -> Settings:
    settings = Settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    return settings
