from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import get_settings
from .db import connect, json_dumps, utc_now


DEFAULT_PREFERENCES: dict[str, Any] = {
    "walking_buffer_minutes": 10,
    "bus_buffer_minutes": 15,
    "prefers_arriving_early": True,
    "preferred_dining_halls": ["Cowell/Stevenson"],
    "liked_foods": ["protein bowls", "eggs", "rice", "vegetables"],
    "disliked_foods": [],
    "dietary_preferences": [],
    "preferred_study_times": ["late morning", "afternoon"],
    "avoids_mornings": False,
    "surf_enabled": True,
    "preferred_surf_spots": ["Cowells / Main Beach"],
    "preferred_news_topics": [],
    "default_origin": "Cowell College",
}


class MemoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or get_settings().db_path)

    def save_preference(self, key: str, value: Any) -> None:
        if not key or len(key) > 120:
            raise ValueError("Preference key must be 1-120 characters.")
        with connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_preferences (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                  value_json = excluded.value_json,
                  updated_at = excluded.updated_at
                """,
                (key, json_dumps(value), utc_now()),
            )

    def get_preference(self, key: str) -> Any:
        prefs = self.get_preferences()
        return prefs.get(key)

    def get_preferences(self) -> dict[str, Any]:
        preferences = dict(DEFAULT_PREFERENCES)
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT key, value_json FROM user_preferences").fetchall()
        for row in rows:
            preferences[row["key"]] = json.loads(row["value_json"])
        return preferences

    def update_preference_from_text(self, text: str) -> list[str]:
        lowered = text.lower()
        changed: list[str] = []
        if "i like" in lowered:
            liked = text.split("I like", 1)[-1].strip(" .") if "I like" in text else ""
            if liked:
                prefs = self.get_preferences()
                foods = [*prefs.get("liked_foods", []), liked]
                self.save_preference("liked_foods", sorted(set(foods)))
                changed.append("liked_foods")
        if "i don't eat" in lowered or "i do not eat" in lowered:
            marker = "I don't eat" if "I don't eat" in text else "I do not eat"
            disliked = text.split(marker, 1)[-1].strip(" .")
            if disliked:
                prefs = self.get_preferences()
                foods = [*prefs.get("disliked_foods", []), disliked]
                self.save_preference("disliked_foods", sorted(set(foods)))
                changed.append("disliked_foods")
        return changed
