# SlugOps Demo Assets

## Tagline

SlugOps is a local-first UCSC campus-life agent that turns live campus context into a realistic daily plan.

## Short Pitch

SlugOps helps a UCSC student answer "what should I do next?" using the context that actually matters: calendar, dining, weather, transit, surf, saved preferences, and memory. NemoClaw/OpenClaw decides what it needs, SlugOps returns structured JSON from deterministic tools, and the final plan can be saved for later follow-up.

## Opening Hook

"Most student planners ignore the messy parts of campus life: dining hours, bus timing, weather, surf, and what is already on your calendar. SlugOps pulls those into one local-first planning loop."

## Closing Line

"SlugOps is not trying to be another chatbot. It is the campus context layer that lets a local agent make useful, grounded decisions."

## Exact Prompts

Use these in order if time allows:

1. `Plan my day around classes, food, transit, and surf.`
2. `Should I bus or walk to Engineering 2 if I need to arrive by 2 PM?`
3. `What should I eat before class near Cowell?`
4. `Do I have time to surf before class?`
5. `Save this as my morning plan.`
6. `Am I still on track today?`
7. `Add a study block to my calendar at 4 PM at McHenry Library.`

Calendar write prompt note: only run the final calendar-add flow if you can show the confirmation step. Say: "SlugOps will not create calendar events unless the user confirms the exact title, time, and location."

## 2 Minute Demo Script

Goal: prove the product in one clean path.

1. Say the opening hook.
2. Prompt: `Plan my day around classes, food, transit, and surf.`
3. Point out the tool calls or JSON context: calendar, weather, dining, transit, surf.
4. Say: "The agent is choosing what context to request. SlugOps is not hardcoding a generic schedule."
5. Show the final plan and one specific grounded detail, such as weather timing, a dining choice, or a bus route.
6. Prompt: `Save this as my morning plan.`
7. Closing line.

If nervous, skip surf and calendar writes. A grounded plan plus save is enough.

## 3 Minute Demo Script

Goal: show planning, follow-up, and persistence.

1. Say the opening hook.
2. Prompt: `Plan my day around classes, food, transit, and surf.`
3. Mention: "SlugOps returns structured campus facts; NemoClaw/OpenClaw reasons over them."
4. Point to one live or cached result from dining, transit, weather, or surf.
5. Prompt: `Should I bus or walk to Engineering 2 if I need to arrive by 2 PM?`
6. Show that the answer changes from generic advice to a route/time decision.
7. Prompt: `Save this as my morning plan.`
8. Prompt: `Am I still on track today?`
9. Closing line.

If a tool is slow, narrate the architecture while it runs: "The important part is the boundary: deterministic JSON tools in, agent reasoning out."

## 5 Minute Demo Script

Goal: show the full loop: context, decision, memory, and safe action.

1. Say the opening hook.
2. Prompt: `Plan my day around classes, food, transit, and surf.`
3. Show context gathering: calendar/free blocks, weather, dining, transit, surf, preferences.
4. Say: "This is local-first on the DGX Spark path. When live services are unavailable, cached or mock providers keep the demo explainable instead of pretending data is real."
5. Prompt: `What should I eat before class near Cowell?`
6. Point out that dining is cache-first and campus-specific.
7. Prompt: `Should I bus or walk to Engineering 2 if I need to arrive by 2 PM?`
8. Point out that transit returns candidates; the agent makes the final recommendation.
9. Prompt: `Save this as my morning plan.`
10. Prompt: `Am I still on track today?`
11. Optional safe-action moment: `Add a study block to my calendar at 4 PM at McHenry Library.`
12. Before confirming, say: "Calendar writes are confirmation-gated. SlugOps must not claim success unless the JSON says created true."
13. Closing line.

## Fallback Flow

If internet fails:

1. Say: "SlugOps is designed for this. Dining, surf, and transit are cache-first where possible."
2. Use cached/local commands:
   - `python scripts/slugops_tool.py preferences`
   - `python scripts/slugops_tool.py daily-plan get`
   - `python scripts/slugops_tool.py dining-menu --hall "Cowell" --meal lunch`
   - `python scripts/slugops_tool.py surf --location "Cowells / Main Beach"`
   - `python scripts/slugops_tool.py transit-trip --origin "John R. Lewis College" --destination "Engineering 2" --arrive-by "14:00"`
3. Continue the demo as a structured JSON tool demo.
4. Say clearly when data is cached or mock. Do not present fallback data as live.

If Ollama or the local model fails:

1. Say: "The planner model is replaceable; the SlugOps tool layer still works."
2. Run CLI JSON smoke tests:
   - `python scripts/slugops_tool.py weather`
   - `python scripts/slugops_tool.py dining-menu --meal lunch`
   - `python scripts/slugops_tool.py calendar-events`
   - `python scripts/slugops_tool.py daily-plan get`
3. Explain the intended loop: "NemoClaw/OpenClaw would select these tools, read the JSON, and write the plan."
4. If needed, show `scripts/run_agent.py` only as a legacy local fallback, not the primary architecture.

If Google Calendar fails:

1. Switch to `SLUGOPS_CALENDAR_PROVIDER=auto`.
2. Say: "Calendar falls back to mock data and labels it with provider_reason."
3. Do not demo calendar creation unless Google auth is confirmed working.

## Judge Wow Moments

- Local-first architecture: campus planning can run on DGX Spark with local Nemotron through Ollama.
- Agent/tool split: NemoClaw/OpenClaw chooses context; SlugOps tools return deterministic JSON.
- Real campus grounding: UCSC dining, Santa Cruz METRO GTFS, Open-Meteo weather, Open-Meteo Marine surf, Google Calendar.
- Cache-first resilience: dining, surf, and transit can keep working from saved data when live services are flaky.
- Persistence: plans, notes, memories, cached provider data, and calendar actions are not just chat text.
- Safety: calendar writes require explicit confirmation and success is only claimed when the tool returns `created: true`.

## Presenter Reminders

- Keep saying "structured JSON tools" and "agent reasons over context."
- Show one specific grounded detail instead of every feature.
- If anything fails, name the fallback path calmly and keep moving.
- Never claim data is live unless it is live.
- End with the closing line.
