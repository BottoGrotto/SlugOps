#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from slugops.config import get_settings
from slugops.providers.calendar_provider import CALENDAR_EVENTS_SCOPE, write_oauth_token_file


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Set up SlugOps Google Calendar OAuth token.")
    parser.add_argument("--port", type=int, default=0, help="Local OAuth callback port. Use 8080 for SSH forwarding.")
    parser.add_argument("--no-browser", action="store_true", help="Print the auth URL instead of opening a browser.")
    args = parser.parse_args(argv)

    settings = get_settings()
    client_secret_file = settings.google_client_secret_file.strip()
    if not client_secret_file:
        print("GOOGLE_CLIENT_SECRET_FILE is required.", file=sys.stderr)
        return 2

    client_secret_path = Path(client_secret_file).expanduser()
    if not client_secret_path.exists():
        print(f"Google OAuth client secret file was not found: {client_secret_path}", file=sys.stderr)
        return 2

    try:
        InstalledAppFlow = _load_installed_app_flow()
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_path), scopes=[CALENDAR_EVENTS_SCOPE])
        credentials = flow.run_local_server(port=args.port, open_browser=not args.no_browser)
    except Exception as exc:
        print(f"Google Calendar OAuth setup failed: {_safe_setup_error(exc)}", file=sys.stderr)
        return 1

    token_path = Path(settings.google_token_file).expanduser()
    try:
        write_oauth_token_file(token_path, credentials.to_json())
    except OSError as exc:
        print(f"Google Calendar OAuth token save failed: {_safe_setup_error(exc)}", file=sys.stderr)
        return 1
    print(f"Google Calendar OAuth token saved to: {token_path}")
    print("Setup complete. SlugOps can now read and create confirmed Google Calendar events.")
    return 0


def _load_installed_app_flow():
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise RuntimeError('Google Calendar dependencies missing. Install with: pip install -e ".[google]"') from exc
    return InstalledAppFlow


def _safe_setup_error(exc: Exception) -> str:
    message = str(exc)
    if message.startswith("Google Calendar dependencies missing."):
        return 'Google Calendar dependencies missing. Install with: pip install -e ".[google]"'
    return message or "unknown error"


if __name__ == "__main__":
    raise SystemExit(main())
