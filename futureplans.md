# Future Plans

## Email Summarization and Drafting

Start with read-only Gmail support, then add confirmation-gated draft and send actions.

Planned tools:

- `email_threads(query, max_results)` for unread, important, sender, and date-filtered thread lookup.
- `email_thread_get(thread_id)` for full thread context.
- `email_summarize(thread_id | query)` for concise summaries, action items, deadlines, and attachments.
- `email_draft(thread_id, instructions)` for proposed replies.
- `email_draft_save(...)` for saving a draft after user confirmation.
- `email_send(..., confirmed=true)` only after explicit confirmation of recipient, subject, and body.

Guardrails:

- Keep email read-only first.
- Do not summarize private email into group chats.
- Never invent what an email says; summaries must be grounded in returned email text.
- Quote minimally and summarize mostly.
- Label partial, stale, or failed searches.
- External writes require explicit confirmation unless a very narrow automation rule is approved by the user.

## Bus Catch Messaging

Build on day planning and transit tools to send timely Telegram reminders when a schedule depends on a bus.

Current status:

- `scheduled_messages` exists and supports bus and custom reminder records.
- MCP/CLI tools exist for creating reminders, polling due reminders, and marking reminders sent.
- Host-side Telegram sender exists at `scripts/reminder_sender.py`; user timer units exist under `deployment/`.

Planned behavior:

- Detect bus-dependent schedule blocks from `day_context`, saved plans, `transit_trip`, or calendar events with transit needs.
- Generate messages in `Reminder: <message>` format, such as "Reminder: Leave in 10 minutes for scheduled Bus 20 at Hagar Dr."
- Store pending reminders in SQLite with `send_at`, `message_text`, source context, and `sent_at`.
- Use the host-side sender timer to send due Telegram DMs.
- Avoid duplicate sends.
- Cancel or update reminders when the plan changes.

Suggested table:

```text
scheduled_messages:
  id
  user_id
  channel
  send_at
  reason
  message_text
  source_context_json
  sent_at
  cancelled_at
```

Implementation order:

1. Add email read-only summarization.
2. Add email draft generation without sending.
3. Add GTFS-Realtime transit overlay.
4. Add bus reminder records from `day_context` and `transit_trip`. Done.
5. Add scheduled Telegram reminder sender. Done.
6. Add confirmation-gated email draft save and send.

Reminder delivery contract:

1. Call `reminders_due(channel="telegram")`.
2. Send each returned `message_text` as a Telegram DM.
3. Call `reminder_mark_sent(id)` only after Telegram send succeeds.
4. Leave failed sends unsent so they retry later.

Local smoke:

```bash
python scripts/reminder_delivery_smoke.py
```

Transit wording rule:

- Static GTFS should be described as "scheduled".
- GTFS-Realtime adjusted departures may be described as "realtime" only when the transit tool returns realtime-adjusted data.
