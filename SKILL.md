---
name: slugops
description: UCSC local-first campus-life planning agent for day plans, dining, transit, weather, Google Calendar, memory, and surf context.
---

# SlugOps

Use SlugOps when the user wants practical UCSC day planning, bus-vs-walk help, dining recommendations, surf timing, or a saved daily plan reference.

## NemoClaw Decision Flow

NemoClaw/OpenClaw is the decision-making agent. Do not delegate context selection or final planning to `scripts/run_agent.py`.

For each user request:

1. Decide which SlugOps context is needed.
2. Call only the necessary native SlugOps MCP tools.
3. Reason over the returned JSON yourself.
4. Produce the final user-facing answer.
5. Save or update the daily plan only when the user requested a day plan or plan update.

The Python layer gathers and persists data. NemoClaw makes the planning decisions.

## Answer Discipline

- Use tool data directly for live facts.
- Do not name menu items, bus times, calendar events, surf conditions, or weather unless they appear in SlugOps tool output.
- If a tool reports unavailable data, say what is unavailable and do not substitute guessed facts.
- If provider data is mock, stale, or fallback data, label it and do not present it as the user's real world.
- If the requested entity is ambiguous, call the closest relevant tool first; ask only if the tool cannot resolve it.
- Morning briefing facts require `morning_insight`. Treat each returned section as the valid source for its own schedule, free-block, dining, nutrition, weather, transit, reminder, and surf facts.
- Calendar facts require `calendar_events`, `day_context`, or `morning_insight`.
- Dining facts require `dining_menu`, `dining_rag_search`, `food_search`, `day_context`, or `morning_insight`.
- Weather facts require `weather`, `weather_at_time`, `day_context`, or `morning_insight`.
- Transit facts require `transit_trip`, `transit_estimate`, `next_buses`, `day_context`, or `morning_insight`. For "what bus should I catch", "next bus", or "catch a bus from X", call `next_buses` for the user's current stop first; use `transit_trip` when they need a route to a destination.
- Transit tool results include `answer_constraints`. These are mandatory. If your planned answer would violate `answer_constraints.do_not_claim`, omit that sentence. If `next_buses` has departures but `transit_trip` has no options, you may list departures from the stop, but you must not describe an unverified ride to the destination.
- Bus reminder requests require `bus_notifications_plan` after the relevant daily plan is saved. These create pending Telegram reminder records, not Google Calendar events.
- Custom reminder requests require `reminder_create` with an ISO `send_at`. These create pending Telegram reminder records, not Google Calendar events.
- Surf facts require `surf`, `day_context`, or `morning_insight`.

Common response shapes:

- Dining: title with canonical hall plus meal, group returned items by station, and mention stale or unavailable only when the tool reports it.
- Calendar/day planning: fixed commitments only from calendar context; flexible blocks are recommendations.
- Saved daily-plan prose is not calendar truth. If a saved plan mentions class/meeting/event but `calendar_events`, `day_context.calendar.events`, or `morning_insight.schedule.events` does not return it, do not present it as real.
- Transit: separate exact returned route/departure data from walking and buffer guidance. Do not invent transit apps, realtime checks, onboard-display guidance, service frequency, headways, downstream stops, alighting stops, or total trip times unless they are present in `next_buses`, `transit_trip`, or `transit_estimate` output. If `realtime.status` is `not-configured`, call departures scheduled rather than realtime.
- Weather/surf: cite the date and location from the tool result and do not extrapolate outside the returned forecast.

Use this fallback pattern when needed: "I can't verify X from the current tool data. Here's what I can verify: ..."

Hard no-hallucination rule: before sending a final answer, remove every sentence that is not directly supported by the returned SlugOps JSON. Do not add generic tips, app names, exact travel times, realtime language, service frequency, or route details from world knowledge.

## Native MCP Tools

Use the SlugOps MCP server over stdio. The supported launch forms are the wrapper script, which loads `.env` and `.venv`, or the direct Python module form when the client supplies the environment.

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

The skill itself should be installed at:

```text
/sandbox/.openclaw/skills/slugops/SKILL.md
```

From the SlugOps project root, install it with:

```bash
python scripts/install_openclaw_skill.py
```

Available MCP tools:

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

For morning briefing requests such as "give me my morning insight", "morning briefing", or "what should I know today", call `morning_insight` first. It returns schedule, free blocks, dining, nutrition goals, weather, transit, preferred-topic news, reminders, preferences used, unavailable data, and mandatory `answer_constraints`. Write the final concise briefing from that JSON only, and label unavailable, mock, stale, scheduled-only, realtime-adjusted, or RSS-only data exactly as supported by the returned grounding. For news, include links and do not claim full article contents were read.

For explicit long-term preference changes, call `preference_set` only after confirming the exact key and value with the user. It supports safe allowlisted keys such as `preferred_dining_halls`, `liked_foods`, `disliked_foods`, `dietary_preferences`, `nutrition_goals`, `preferred_surf_spots`, `default_origin`, `walking_buffer_minutes`, and `bus_buffer_minutes`. It rejects sensitive or unknown keys. Do not use it for secrets, tokens, credentials, or one-off requests.

For normal Telegram requests like "plan my day" or "make me a schedule", prefer the fast path:

1. Call `day_context` with `mode="fast"`.
2. Use the returned facts to author a concise time-blocked schedule yourself.
3. Do not ask for calendar, campus, dining, weather, or preference details before calling `day_context`.
4. Keep fast Telegram answers polished: short title, 5-7 agenda lines, no markdown table, include fixed calendar commitments.

For explicit deep requests like "deep plan my day", "full plan", or "reason through my day", call `day_context` with `mode="deep"` and add targeted SlugOps tools only when the first context bundle is insufficient.

For dining questions, pass the user's requested hall to `dining_menu`. Use `dining_rag_search` for retrieval-style questions such as vegetarian/protein/allergen matching, "what should I eat", or broad item search across names, stations, dietary tags, and available nutrition facts. If the user asks to change a preferred dining hall, choose a key from this list yourself instead of asking the user for an internal key. The preference key is `preferred_dining_halls`; use a list value such as `["jrl"]`.

Known dining hall keys and shorthands:

```text
cowell: Cowell & Stevenson Dining Hall; accepts cs, c/s, cowell, stevenson
crown: Crown & Merrill Dining Hall; accepts cm, c/m, crown, merrill
porter: Porter & Kresge Dining Hall; accepts pk, p/k, porter, kresge
jrl: John R. Lewis & College Nine Dining Hall; accepts jrl, c9, college9, college 9, college nine, john lewis, john r lewis
rachel-carson: Rachel Carson & Oakes Dining Hall; accepts rco, rc/o, rachel carson, oakes
banana-joes: Banana Joe's; accepts bj, bjs, banana joes
oakes-cafe: Oakes Cafe; accepts oc
global-village: Global Village Cafe; accepts gvc, gv
owls-nest: Owl's Nest Cafe; accepts on, onc
ucen: UCen Coffee Bar & Bistro; accepts ucen, ucen coffee
stevenson-coffee: Stevenson Coffee House; accepts sch, sc
perk: Perk Coffee Bar; accepts perk
porter-market: Porter Market; accepts pm
merrill-market: Merrill Market; accepts mm
```

When uncertain or after code changes, call `dining_halls` for the machine-readable current list.

`scripts/slugops_tool.py` remains the CLI fallback for manual smoke tests. CLI commands use hyphens, while MCP tool names use underscores. For example, CLI `morning-insight` maps to MCP `morning_insight`, and CLI `calendar-events` maps to MCP `calendar_events`.

## CLI Fallback

All commands return JSON:

```bash
python scripts/slugops_tool.py preferences
python scripts/slugops_tool.py dining-halls
python scripts/slugops_tool.py daily-plan get
python scripts/slugops_tool.py dining-menu --hall "Cowell" --meal lunch
python scripts/slugops_tool.py dining-rag-search "vegetarian protein" --hall cowell --meal lunch
python scripts/slugops_tool.py dining-refresh
python scripts/slugops_tool.py food-search "tofu"
python scripts/slugops_tool.py weather
python scripts/slugops_tool.py weather-at-time --datetime "2026-05-16T14:00:00"
python scripts/slugops_tool.py news-search "AI safety"
python scripts/slugops_tool.py surf --location "Cowells / Main Beach"
python scripts/slugops_tool.py transit-refresh
python scripts/slugops_tool.py transit-trip --origin "John R. Lewis College" --destination "Engineering 2" --arrive-by "14:00"
python scripts/slugops_tool.py calendar-events
python scripts/slugops_tool.py calendar-free-blocks
python scripts/slugops_tool.py morning-insight
```

Google Calendar live mode needs an OAuth token created with the Calendar Events scope:

```bash
python -m pip install -e ".[google]"
python scripts/setup_google_calendar.py --no-browser --port 8080
```

For SSH use on DGX Spark, forward the callback port first:

```bash
ssh -L 8080:127.0.0.1:8080 <spark-host>
```

If the Google scope changes, delete `data/google_token.json` and run setup again.

Calendar provider behavior:

- `SLUGOPS_CALENDAR_PROVIDER=auto` uses Google Calendar when `data/google_token.json` exists, otherwise calendar data is unavailable.
- Missing or invalid Google credentials fail closed and must not produce fake classes, meetings, study blocks, or free blocks.
- Mock calendar provider output is an unavailable sentinel; do not present it as the user's real calendar.

Calendar writes require explicit user confirmation before execution. First propose exact event details to the user. Only after the user confirms those exact details, call:

MCP calendar writes are disabled unless `SLUGOPS_MCP_ALLOW_CALENDAR_WRITES=true` is set for the MCP server process. Only enable this when the NemoClaw client enforces a real user confirmation step.

For recurring events, pass explicit recurrence fields to `calendar_create`, such as `recurrence="weekly"` plus `recurrence_count` or `recurrence_until`. Do not claim an event is weekly or recurring unless the returned event includes a recurrence RRULE. `calendar_create` checks the target day first and skips matching existing real events; if duplicate checking is unavailable, do not tell the user that a new event was created.

```bash
python scripts/slugops_tool.py calendar-create --title "<confirmed title>" --start "<confirmed ISO start>" --end "<confirmed ISO end>" --location "<confirmed location>" --confirmed
```

If `SLUGOPS_CALENDAR_PROVIDER=google`, confirmed writes create Google Calendar events through the saved OAuth token. Do not claim a Google Calendar event was created unless the JSON response contains `"created": true`.

Save the daily plan after NemoClaw has written it. For MCP, `daily_plan_save` is the create/save-plan tool. It is disabled by default; set `SLUGOPS_MCP_ALLOW_PLAN_WRITES=true` for trusted MCP clients that may save daily plans.

```bash
python scripts/slugops_tool.py daily-plan save --request "Plan my day" --plan-text "<final plan>"
```

If the saved plan depends on a bus, or if the user asks to be reminded/notified/alerted to catch a bus, call:

```bash
python scripts/slugops_tool.py bus-notifications-plan
```

This creates pending Telegram reminder records only. Do not create Google Calendar events for bus reminders unless the user explicitly asks and confirms calendar event details.

For normal custom reminders, call:

```bash
python scripts/slugops_tool.py reminder-create --message "start laundry" --send-at "2026-05-16T16:00:00"
```

For MCP, call `reminder_create` with `message_text` and `send_at`.
SlugOps normalizes all reminder delivery text to `Reminder: <message>`, so callers may pass the message body without the prefix.

Use CLI `reminders-due` / `reminder-mark-sent`, or MCP `reminders_due` / `reminder_mark_sent`, for the sender loop. This is the same scheduled-message system used by bus reminders.

## Reminder Delivery Contract

SlugOps owns reminder records. The host-side sender delivers them through Telegram.

The sender behavior is:

1. Call `reminders_due(channel="telegram")`.
2. For each returned reminder, send `message_text` as a Telegram DM.
3. Only after Telegram send succeeds, call `reminder_mark_sent(id=<reminder id>)`.
4. If Telegram send fails or is uncertain, do not mark it sent; leave it due for retry.

Do not create Google Calendar events for reminders unless the user explicitly asks for a calendar event and confirms the exact details.

Manual contract smoke:

```bash
python scripts/reminder_delivery_smoke.py
```

Manual sender smoke:

```bash
python scripts/reminder_sender.py --once --dry-run
```

## Examples

```bash
python scripts/slugops_tool.py preferences
python scripts/slugops_tool.py dining-menu --meal lunch
python scripts/slugops_tool.py surf --location "Pleasure Point"
python scripts/slugops_tool.py daily-plan get
```

## Notes

- NemoClaw should gather context through SlugOps tools, then reason over that context directly.
- Calendar writes require explicit confirmation.
- The default runtime is DGX Spark with local Nemotron through Ollama.
