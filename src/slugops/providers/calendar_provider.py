from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from slugops.config import Settings

CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
LOCAL_TIMEZONE = ZoneInfo("America/Los_Angeles")
TOKEN_REFRESH_SAVE_ERROR = (
    "Google Calendar token refreshed, but SlugOps could not save the refreshed token. "
    "Fix GOOGLE_TOKEN_FILE permissions or rerun setup as the SlugOps user."
)


class CalendarProvider:
    def events(self, day: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def create_event(
        self,
        title: str,
        start_time: str,
        end_time: str,
        location: str | None = None,
        recurrence_rule: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError


class MockCalendarProvider(CalendarProvider):
    def __init__(self, reason: str = "SLUGOPS_CALENDAR_PROVIDER is not set to google.") -> None:
        self.reason = reason

    def events(self, day: str) -> list[dict[str, Any]]:
        return [
            {
                "title": "Calendar unavailable",
                "start": f"{day}T00:00:00",
                "end": f"{day}T00:00:00",
                "location": None,
                "source": "mock-unavailable",
                "provider": "mock",
                "provider_reason": self.reason,
                "reason": self.reason,
            },
        ]

    def create_event(
        self,
        title: str,
        start_time: str,
        end_time: str,
        location: str | None = None,
        recurrence_rule: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": "mock-event",
            "title": title,
            "start": start_time,
            "end": end_time,
            "location": location,
            "recurrence": [recurrence_rule] if recurrence_rule else [],
            "source": "mock",
        }


class GoogleCalendarProvider(MockCalendarProvider):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def events(self, day: str) -> list[dict[str, Any]]:
        try:
            service = self._calendar_service()
            start, end = self._day_bounds(day)
            payload = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=start.isoformat(),
                    timeMax=end.isoformat(),
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=2500,
                    timeZone="America/Los_Angeles",
                )
                .execute()
            )
            return [self._normalize_event(event) for event in payload.get("items", [])]
        except Exception as exc:
            return [self._unavailable_event(day, self._safe_reason(exc))]

    def create_event(
        self,
        title: str,
        start_time: str,
        end_time: str,
        location: str | None = None,
        recurrence_rule: str | None = None,
    ) -> dict[str, Any]:
        service = self._calendar_service()
        body = {
            "summary": title,
            "start": {"dateTime": start_time, "timeZone": "America/Los_Angeles"},
            "end": {"dateTime": end_time, "timeZone": "America/Los_Angeles"},
        }
        if location:
            body["location"] = location
        if recurrence_rule:
            body["recurrence"] = [recurrence_rule]
        event = service.events().insert(calendarId="primary", body=body).execute()
        return self._normalize_event(event)

    def _calendar_service(self) -> Any:
        token_path = Path(self.settings.google_token_file)
        if not token_path.exists():
            raise RuntimeError("Google Calendar token file not found.")

        Credentials, Request, build = self._load_google_modules()
        credentials = Credentials.from_authorized_user_file(str(token_path), [CALENDAR_EVENTS_SCOPE])
        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
                try:
                    write_oauth_token_file(token_path, credentials.to_json())
                except OSError as exc:
                    raise RuntimeError(TOKEN_REFRESH_SAVE_ERROR) from exc
            else:
                raise RuntimeError("Google Calendar token is invalid and cannot be refreshed.")
        return build("calendar", "v3", credentials=credentials)

    def _load_google_modules(self) -> tuple[Any, Any, Any]:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError('Google Calendar dependencies missing. Install with: pip install -e ".[google]"') from exc
        return Credentials, Request, build

    def _day_bounds(self, day: str) -> tuple[datetime, datetime]:
        parsed_day = date.fromisoformat(day)
        start = datetime.combine(parsed_day, time.min, tzinfo=LOCAL_TIMEZONE)
        return start, start + timedelta(days=1)

    def _normalize_event(self, event: dict[str, Any]) -> dict[str, Any]:
        return {
            "external_id": event.get("id"),
            "title": event.get("summary") or "Untitled event",
            "start": self._event_time(event.get("start", {})),
            "end": self._event_time(event.get("end", {})),
            "location": event.get("location"),
            "recurrence": event.get("recurrence", []),
            "source": "google",
        }

    def _event_time(self, value: dict[str, Any]) -> str | None:
        return value.get("dateTime") or value.get("date")

    def _unavailable_event(self, day: str, reason: str) -> dict[str, Any]:
        return {
            "title": "Google Calendar unavailable",
            "start": f"{day}T00:00:00",
            "end": f"{day}T00:00:00",
            "location": None,
            "source": "google-unavailable",
            "reason": reason,
        }

    def _safe_reason(self, exc: Exception) -> str:
        message = str(exc)
        allowed_messages = (
            "Google Calendar token file not found.",
            "Google Calendar token is invalid and cannot be refreshed.",
            TOKEN_REFRESH_SAVE_ERROR,
            'Google Calendar dependencies missing. Install with: pip install -e ".[google]"',
        )
        if message in allowed_messages:
            return message
        if message.startswith("Google Calendar dependencies missing."):
            return 'Google Calendar dependencies missing. Install with: pip install -e ".[google]"'
        return "Google Calendar API read failed."


def get_calendar_provider(settings: Settings) -> CalendarProvider:
    provider = settings.calendar_provider.strip().lower()
    if provider == "mock":
        return MockCalendarProvider("SLUGOPS_CALENDAR_PROVIDER='mock'; using mock calendar data.")
    if provider == "google":
        return GoogleCalendarProvider(settings)
    if provider == "auto" and Path(settings.google_token_file).exists():
        return GoogleCalendarProvider(settings)
    return MockCalendarProvider(
        f"Google Calendar token file not found at {settings.google_token_file}; calendar data is unavailable. "
        "Set up Google Calendar OAuth before relying on calendar facts."
    )


def write_oauth_token_file(token_path: Path, token_json: str) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token_json, encoding="utf-8")
    token_path.chmod(0o600)
