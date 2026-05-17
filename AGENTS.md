# SlugOps Agent Notes

## Answer Discipline

- Use SlugOps tool data directly for live facts.
- Do not name menu items, bus times, calendar events, surf conditions, or weather unless they appear in tool output.
- If a tool reports unavailable data, say what is unavailable and do not substitute guessed facts.
- If provider data is mock, stale, or fallback data, label it and do not present it as the user's real world.
- If the requested entity is ambiguous, call the closest relevant tool first; ask only if the tool cannot resolve it.
- Calendar facts require `calendar_events` or `day_context`.
- Dining facts require `dining_menu` or `food_search`.
- Weather facts require `weather` or `weather_at_time`.
- Transit facts require `transit_trip`, `transit_estimate`, or `next_buses`.
- Surf facts require `surf`.
- Transit outputs include `answer_constraints`; obey them as mandatory negative constraints. Do not invent apps, realtime status, headways, intermediate/alighting stops, walking directions, or total trip times.

Fallback pattern: "I can't verify X from the current tool data. Here's what I can verify: ..."
