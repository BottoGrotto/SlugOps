from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_settings


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or get_settings().db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS user_preferences (
              key TEXT PRIMARY KEY,
              value_json TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_plans (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              date TEXT NOT NULL UNIQUE,
              generated_at TEXT NOT NULL,
              user_request TEXT,
              context_json TEXT NOT NULL,
              plan_text TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'active',
              notes TEXT,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dining_menus (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              hall TEXT NOT NULL,
              meal TEXT NOT NULL,
              date TEXT NOT NULL,
              source TEXT NOT NULL,
              fetched_at TEXT NOT NULL,
              summary TEXT,
              source_url TEXT,
              is_stale INTEGER NOT NULL DEFAULT 0,
              unavailable_reason TEXT,
              UNIQUE(hall, meal, date)
            );

            CREATE TABLE IF NOT EXISTS dining_items (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              menu_id INTEGER NOT NULL REFERENCES dining_menus(id) ON DELETE CASCADE,
              name TEXT NOT NULL,
              station TEXT,
              dietary_tags_json TEXT NOT NULL DEFAULT '[]',
              nutrition_url TEXT,
              nutrition_ref_json TEXT NOT NULL DEFAULT '{}',
              nutrition_json TEXT NOT NULL DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS dining_item_documents (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              item_id INTEGER NOT NULL UNIQUE REFERENCES dining_items(id) ON DELETE CASCADE,
              hall TEXT NOT NULL,
              meal TEXT NOT NULL,
              date TEXT NOT NULL,
              title TEXT NOT NULL,
              document TEXT NOT NULL,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              updated_at TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS dining_item_fts USING fts5(
              title,
              document,
              hall,
              meal,
              date,
              content='dining_item_documents',
              content_rowid='id'
            );

            CREATE TABLE IF NOT EXISTS dining_locations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL UNIQUE,
              location_num TEXT,
              source_url TEXT NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 1,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cached_weather (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              location TEXT NOT NULL,
              date TEXT NOT NULL,
              payload_json TEXT NOT NULL,
              fetched_at TEXT NOT NULL,
              UNIQUE(location, date)
            );

            CREATE TABLE IF NOT EXISTS transit_cache (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              cache_key TEXT NOT NULL UNIQUE,
              payload_json TEXT NOT NULL,
              fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS surf_cache (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              location TEXT NOT NULL,
              date TEXT NOT NULL,
              payload_json TEXT NOT NULL,
              fetched_at TEXT NOT NULL,
              UNIQUE(location, date)
            );

            CREATE TABLE IF NOT EXISTS calendar_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              external_id TEXT,
              title TEXT NOT NULL,
              start_time TEXT NOT NULL,
              end_time TEXT NOT NULL,
              location TEXT,
              source TEXT NOT NULL,
              created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tool_logs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              tool_name TEXT NOT NULL,
              input_json TEXT NOT NULL,
              output_summary TEXT NOT NULL,
              success INTEGER NOT NULL,
              error TEXT,
              timestamp TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scheduled_messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id TEXT NOT NULL,
              channel TEXT NOT NULL,
              source_key TEXT NOT NULL,
              plan_date TEXT,
              send_at TEXT NOT NULL,
              reason TEXT NOT NULL,
              message_text TEXT NOT NULL,
              source_context_json TEXT NOT NULL,
              sent_at TEXT,
              cancelled_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(user_id, channel, source_key)
            );
            """
        )
        _ensure_column(conn, "dining_menus", "source_url", "TEXT")
        _ensure_column(conn, "dining_menus", "is_stale", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "dining_menus", "unavailable_reason", "TEXT")
        _ensure_column(conn, "dining_items", "nutrition_url", "TEXT")
        _ensure_column(conn, "dining_items", "nutrition_ref_json", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "dining_items", "nutrition_json", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_dining_item_fts(conn)
        _ensure_column(conn, "scheduled_messages", "source_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "scheduled_messages", "plan_date", "TEXT")
        _ensure_scheduled_messages_unique_index(conn)


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _ensure_scheduled_messages_unique_index(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_scheduled_messages_source_key
        ON scheduled_messages(user_id, channel, source_key)
        """
    )


def _ensure_dining_item_fts(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS dining_item_fts USING fts5(
          title,
          document,
          hall,
          meal,
          date,
          content='dining_item_documents',
          content_rowid='id'
        )
        """
    )


def json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def log_tool(
    tool_name: str,
    input_data: dict[str, Any],
    output_summary: str,
    success: bool = True,
    error: str | None = None,
    db_path: Path | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO tool_logs (tool_name, input_json, output_summary, success, error, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (tool_name, json_dumps(input_data), output_summary[:1000], int(success), error, utc_now()),
        )
