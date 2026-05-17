# SlugOps

SlugOps is a local-first UCSC campus-life agent. It is designed to run on a DGX Spark with local Nemotron through Ollama, using tools for weather, dining, transit, Google Calendar, surf forecasts, memory, and saved daily plans.

SlugOps is not a chatbot. In the primary hackathon flow, NemoClaw/OpenClaw decides what context it needs, calls deterministic SlugOps JSON tools, reasons over the returned JSON, and saves the resulting daily plan only when appropriate.

## Setup

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python scripts/init_db.py
```

Copy `.env.example` to `.env` and update values for your DGX Spark.

For the hackathon demo path, use the one-command setup:

```bash
./setup.sh
./run.sh
```

`./run.sh` starts a scripted autonomous terminal demo that shows intent routing,
memory lookup/write, tool calls, planner state, persistence, and final
recommendations. It is designed to keep working even when Ollama or internet
providers are unavailable by using local SQLite and deterministic fallback
providers.

By default, `./run.sh` uses the providers configured in `.env`. For the most
real demo, keep `.env` on Ollama plus live weather/surf/dining/transit providers:

```bash
./run.sh
```

Emergency offline fallback:

```bash
SLUGOPS_DEMO_SAFE=1 ./run.sh
```

## Hackathon Demo

Tagline: **SlugOps is a local-first campus life agent that remembers your day,
calls real tools, and adapts plans on a DGX Spark.**

Primary live command:

```bash
./run.sh
```

Single-prompt mode:

```bash
python3 scripts/demo_autonomous.py "Plan my day around class, lunch, weather, transit, and a possible surf window."
```

Exact demo prompts:

```text
Remember that I like vegetarian protein bowls and I usually surf at Cowells / Main Beach.
Plan my day around class, lunch, weather, transit, and a possible surf window.
Am I still on track today? Suggest one adaptive change.
```

Judge-visible moments:

- `MEMORY WRITE` shows persistent preferences being saved to SQLite.
- `PLANNING` shows semantic tool routing instead of calling every tool.
- `TOOL CALL` shows weather, dining, transit, calendar, surf, and memory activity.
- `PERSISTENCE` shows today's plan being saved and available on the next prompt.
- `FINAL RESPONSE` shows the local model response, or a deterministic local
  fallback when Ollama is cold or unavailable.

Fast fallback if the model or internet is not ready:

```bash
SLUGOPS_DEMO_SAFE=1 ./run.sh
```

Live-provider demo:

```bash
SLUGOPS_WEATHER_PROVIDER=open-meteo \
SLUGOPS_SURF_PROVIDER=open-meteo-marine \
SLUGOPS_CALENDAR_PROVIDER=auto \
./run.sh
```

Optional transit cache refresh:

```bash
SLUGOPS_TRANSIT_PROVIDER=gtfs python3 scripts/slugops_tool.py transit-refresh
```

Presentation scripts and fallback talk tracks live in
[`docs/demo_assets.md`](docs/demo_assets.md).

## DGX Spark / Ollama

Run Ollama locally on the Spark and make sure a Nemotron model is available:

```bash
ollama list
```

SlugOps defaults to:

```text
SLUGOPS_LLM_PROVIDER=ollama
SLUGOPS_OLLAMA_BASE_URL=http://127.0.0.1:11434
SLUGOPS_OLLAMA_MODEL=nemotron3:33b
```

If Ollama is unavailable, SlugOps falls back to a deterministic local mock response so the tool and persistence flow can still be tested.

## Manual Usage

```bash
python scripts/slugops_tool.py preferences
python scripts/slugops_tool.py dining-halls
python scripts/slugops_tool.py calendar-events
python scripts/slugops_tool.py dining-menu --meal lunch
python scripts/slugops_tool.py dining-refresh --hall cowell --meal lunch
python scripts/slugops_tool.py news-search "AI safety"
python scripts/slugops_tool.py morning-insight
python scripts/slugops_tool.py surf --location "Cowells / Main Beach"
```

## Agent Flow

```text
user request
-> NemoClaw/OpenClaw decides which SlugOps tools are needed
-> SlugOps MCP tools return structured JSON
-> NemoClaw/OpenClaw writes the final answer
-> daily-plan save/notes is called only when persistence is intended
```

The Python layer gathers, normalizes, and persists data. It does not hardcode day-planning decisions and does not eagerly call every tool for every request. `scripts/slugops_tool.py` remains available as a CLI smoke/debug fallback, and `scripts/run_agent.py` remains available as a local legacy demo fallback.

## NemoClaw MCP

Install MCP support on the Spark:

```bash
python -m pip install -e ".[google,mcp]"
```

Configure NemoClaw/OpenClaw to launch the local MCP server over stdio. The supported launch forms are the wrapper script, which loads `.env` and `.venv`, or the direct Python module form when the client supplies the environment.

Preferred wrapper form:

```text
command: /home/<user>/Slugops/scripts/run_mcp.sh
args: []
cwd: /home/<user>/Slugops
```

Direct module form:

```text
command: /home/<user>/Slugops/.venv/bin/python
args: ["-m", "slugops.mcp_server"]
cwd: /home/<user>/Slugops
```

Smoke test MCP locally:

```bash
.venv/bin/python scripts/mcp_smoke.py
```

Set the same environment variables NemoClaw should use for SlugOps:

```text
SLUGOPS_DB_PATH=data/slugops.db
SLUGOPS_CALENDAR_PROVIDER=google
SLUGOPS_NEWS_PROVIDER=google-news-rss
GOOGLE_CLIENT_SECRET_FILE=data/google_client_secret.json
GOOGLE_TOKEN_FILE=data/google_token.json
SLUGOPS_MCP_ALLOW_CALENDAR_WRITES=false
SLUGOPS_MCP_ALLOW_PLAN_WRITES=false
SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES=false
SLUGOPS_MCP_ALLOW_MUTATIONS=false
```

The MCP server exposes native tools named with underscores:

```text
morning_insight
day_context
preferences
preference_set
daily_plan_get
daily_plan_save
daily_plan_notes
dining_menu
dining_halls
dining_refresh
dining_rag_search
food_search
weather
weather_at_time
news_search
surf
transit_trip
transit_estimate
transit_refresh
next_buses
calendar_events
calendar_free_blocks
calendar_create
bus_notifications_plan
bus_notifications_due
bus_notifications_mark_sent
reminder_create
reminders_due
reminder_mark_sent
```

Use `morning_insight` for morning briefing requests. It returns schedule, free blocks, dining, nutrition goals, weather, transit, preferred-topic news, reminders, preferences used, unavailable data, and answer constraints in one grounded response. News is based on RSS title/snippet metadata and includes links; do not claim full article contents were read.

Use `preference_set` for explicit long-term preference changes such as preferred dining halls, liked/disliked foods, dietary preferences, nutrition goals, surf spots, default origin, and buffer minutes. Preference writes are disabled by default; set `SLUGOPS_MCP_ALLOW_PREFERENCE_WRITES=true` for trusted MCP clients. The tool rejects sensitive or unknown keys and requires `confirmed: true` after the user confirms the exact key/value.

CLI commands use hyphens, while MCP tool names use underscores. For example, CLI `morning-insight` maps to MCP `morning_insight`, and CLI `calendar-events` maps to MCP `calendar_events`.

Install the OpenClaw skill on the Spark:

```bash
python scripts/install_openclaw_skill.py
```

This copies `SKILL.md` to `/sandbox/.openclaw/skills/slugops/SKILL.md`. The skill gives NemoClaw the tool-use instructions; the project code remains in `~/Slugops`.

## Morning Timer

Install the systemd units on the DGX Spark:

```bash
sudo cp deployment/slugops-morning-plan.service /etc/systemd/system/
sudo cp deployment/slugops-morning-plan.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now slugops-morning-plan.timer
systemctl list-timers slugops-morning-plan.timer
```

Check status and logs:

```bash
systemctl status slugops-morning-plan.timer
systemctl status slugops-morning-plan.service
journalctl -u slugops-morning-plan.service
tail -f logs/morning_plan.log
```

The timer runs every morning at 7:00 AM while the Spark is running.

## Reminder Sender

SlugOps reminder records are delivered by a small host-side Telegram sender. It polls due reminders, sends each message, and marks it sent only after Telegram accepts the message.
Reminder text is normalized to `Reminder: <message>`.

Smoke test without sending:

```bash
python scripts/reminder_sender.py --once --dry-run
```

Send due reminders once:

```bash
python scripts/reminder_sender.py --once
```

By default, the sender reads the Telegram bot token and owner chat from `~/.openclaw/openclaw.json`. You can override that with:

```bash
export SLUGOPS_TELEGRAM_BOT_TOKEN=...
export SLUGOPS_TELEGRAM_CHAT_ID=...
```

Install the user timer:

```bash
mkdir -p ~/.config/systemd/user
cp deployment/slugops-reminder-sender.service ~/.config/systemd/user/
cp deployment/slugops-reminder-sender.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now slugops-reminder-sender.timer
systemctl --user list-timers slugops-reminder-sender.timer
```

Check logs:

```bash
journalctl --user -u slugops-reminder-sender.service -n 120 --no-pager
```

## Providers

Development and tests use mock providers by default. Final demo mode should use live providers or clearly report unavailable data.

- Weather: `SLUGOPS_WEATHER_PROVIDER=open-meteo`
- Dining: `SLUGOPS_DINING_PROVIDER=ucsc`
- Transit: `SLUGOPS_TRANSIT_PROVIDER=gtfs`
- Calendar: `SLUGOPS_CALENDAR_PROVIDER=auto` or `google`
- Surf: `SLUGOPS_SURF_PROVIDER=open-meteo-marine`

Google Calendar credentials are never committed. Set:

```text
GOOGLE_CLIENT_SECRET_FILE=/path/to/client_secret.json
GOOGLE_TOKEN_FILE=data/google_token.json
```

Run Google Calendar setup as the same user that runs SlugOps. The token file
must be writable so OAuth refreshes can be saved. If a token was created with
the wrong owner, repair it with:

```bash
sudo chown "$USER:$USER" data/google_token.json
```

or delete `data/google_token.json` and rerun setup.

Install the optional Google client dependencies, or install both Google and MCP support:

```bash
python -m pip install -e ".[google]"
python -m pip install -e ".[google,mcp]"
```

Create the OAuth token once:

```bash
python scripts/setup_google_calendar.py --no-browser --port 8080
```

For DGX Spark over SSH, forward the callback port from your laptop before running setup:

```bash
ssh -L 8080:127.0.0.1:8080 <spark-host>
```

Normal SlugOps runs use the saved token file and do not open a browser. With `SLUGOPS_CALENDAR_PROVIDER=auto`, SlugOps uses Google Calendar when `data/google_token.json` exists; otherwise calendar data is marked unavailable. Missing or invalid Google credentials fail closed and must never produce fake classes, meetings, or study blocks. If Google Calendar scopes change, delete `data/google_token.json` and run setup again so the token has the current `calendar.events` scope.

Keep the client-secret JSON and generated token separate:

```text
data/google_client_secret.json  # downloaded Desktop app OAuth client
data/google_token.json          # generated by setup_google_calendar.py
```

Calendar writes require explicit confirmation. MCP calendar writes are disabled by default; set `SLUGOPS_MCP_ALLOW_CALENDAR_WRITES=true` only if the NemoClaw client enforces a real user confirmation step. NemoClaw should first propose the exact event title, start, end, and location. Only after the user confirms those details should it call the `calendar_create` MCP tool with `confirmed: true`, or use the CLI fallback:

```bash
python scripts/slugops_tool.py calendar-create --title "<confirmed>" --start "<iso>" --end "<iso>" --confirmed
```

NemoClaw must not claim a calendar event was created unless the JSON tool response contains `"created": true`.
SlugOps checks the target day before writing and skips creation when a matching real calendar event with the same title and overlapping time already exists. If SlugOps cannot check the real calendar for duplicates, it does not create the event.
For recurring events, it must explicitly pass recurrence fields, for example `recurrence: "weekly"` with `recurrence_count` or `recurrence_until`; otherwise SlugOps creates a one-time event. NemoClaw must not claim an event is weekly unless the returned event includes a recurrence RRULE.

Dining menus use a cache-first SQLite flow. In live mode, SlugOps discovers UCSC FoodPro locations from `https://nutrition.sa.ucsc.edu/`, scrapes only the requested hall/meal when those arguments are provided, stores results in `dining_locations`, `dining_menus`, and `dining_items`, then serves later agent requests from the DB first. SlugOps also builds local SQLite FTS5 dining item documents in `dining_item_documents` / `dining_item_fts`; use `dining_rag_search` or `python scripts/slugops_tool.py dining-rag-search "vegetarian protein" --hall cowell --meal lunch` for ranked retrieval over item names, stations, dietary tags, and available nutrition facts. If FoodPro is down or returns malformed pages, SlugOps uses the latest cached menu as stale context instead of swapping in fake menu data.

Dining hall keys are exposed through `dining_halls` / `python scripts/slugops_tool.py dining-halls` so NemoClaw can choose the right preference value without asking the user for an internal key. Common shorthands include `cs`, `cm`, `pk`, `jrl`, and `rco`.

Fast live dining is the default. SlugOps parses menu items and keeps FoodPro nutrition-label URLs, but it does not fetch every nutrition-label page unless explicitly requested with `--include-nutrition` or `SLUGOPS_DINING_FETCH_NUTRITION=true`. Normal agent requests read from the SQLite cache first. Missing nutrition labels stay empty; SlugOps does not estimate macros from item names.

Surf forecasts use Open-Meteo Marine in live mode. SlugOps caches each surf forecast by location and date in SQLite, so repeated daily-plan and follow-up requests reuse the same payload instead of spending another API request.

Weather uses Open-Meteo in live mode. Daily weather returns condition, high/low, rain probability, precipitation, and wind; `weather-at-time` returns a true hourly forecast for the requested local hour.

Transit uses Santa Cruz METRO GTFS in live-cache mode. Run the host refresh before a NemoClaw session:

```bash
SLUGOPS_TRANSIT_PROVIDER=gtfs python scripts/slugops_tool.py transit-refresh
```

Then `transit-trip`, `transit-estimate`, and `next-buses` read `data/gtfs.zip` without network. `transit-trip` returns scheduled route candidates for NemoClaw to choose from; it does not make the final route decision. Each result includes `realtime.status`; static-only results report `not-configured`, so scheduled data is never mistaken for live vehicle-position data.

GTFS-Realtime trip updates are opt-in:

```bash
python -m pip install -e ".[realtime]"
SLUGOPS_GTFS_REALTIME=true SLUGOPS_TRANSIT_PROVIDER=gtfs python scripts/slugops_tool.py next-buses --stop "Cowell College" --route 18
```

When realtime is enabled and the Trip Updates feed is available, matching departures include `scheduled_departure`, adjusted `departure`, `confidence: realtime-adjusted`, and per-result realtime status. If realtime fetch or parsing fails, SlugOps keeps the scheduled GTFS answer and labels realtime as unavailable.

Surf spot selection is agent-contextual: if the user names a known spot, SlugOps uses that spot's coordinates; otherwise it uses `preferred_surf_spots` from memory. The default favorite is Cowells / Main Beach in Santa Cruz.

## Example Prompts

- `Plan my day`
- `Should I bus or walk to Engineering 2?`
- `What should I eat before class?`
- `Do I have time to surf before class?`
- `What was my morning plan?`
- `Am I still on track today?`
- `Add a study block to my calendar at 4 PM`

## Future TODOs

- Replace placeholder UCSC dining scraper with robust live parsing.
- Add GTFS-Realtime trip update overlays for Santa Cruz Metro.
- Tune Open-Meteo Marine surf-quality heuristics for Cowells and Steamer Lane.
- Add a continuous terminal chat loop for SSH sessions.
