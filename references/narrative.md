# narrative.json

The agent writes this file from `wrapped-output/stats.json` only. Every field is optional: anything missing, too long, or containing a path, URL, e-mail or token is dropped by `render_wrapped.py` and replaced with the built-in fixed-rule copy.

The example below is fictional and only shows the shape. Do not reuse its persona, numbers or wording; derive everything from the user's own `stats.json`.

```json
{
  "headline": "212 hours, three agents, one very long October.",
  "subheadline": "640 sessions across 158 days. Here's how it went.",
  "persona": {
    "title": "The Midnight Architect",
    "badge": "AFTER HOURS",
    "summary": "Nearly a third of your prompts landed after 9 PM. The building was empty; the build was green.",
    "traits": ["Night Owl", "3 agents in rotation", "9-day streak"]
  },
  "callouts": {
    "hours": "That's 5.3 forty-hour weeks of pair programming.",
    "agents": "Claude Code took most of your sessions; Copilot handled the quick ones.",
    "models": "1.2B tokens, 81% of them cache reads.",
    "repos": "Project Aurora got 38 hours.",
    "rhythm": "Peak at 11 PM, and Sundays are for side projects.",
    "monthly": "October tripled your quietest month.",
    "prompts": "Fourteen words is your sweet spot.",
    "biggest": "Six hours on October 3. You earned that coffee."
  },
  "bug_story": {
    "title": "The auth bug",
    "beats": [
      "Tuesday, October 7, a little before 1 AM.",
      "Nine prompts about errors, four that said some version of “still”.",
      "212 tool calls later, it ended with a thank-you."
    ]
  }
}
```

## Limits (characters)

| Field | Max |
|---|---|
| headline | 90 |
| subheadline | 160 |
| persona.title | 48 |
| persona.badge | 28 (rendered upper-case) |
| persona.summary | 260 |
| persona.traits[] | 4 items × 32 |
| callouts.* | 220 |
| bug_story.title | 60 |
| bug_story.beats[] | 3 items × 160 |

## Writing rules

- **Numbers come from stats.json.** Do not invent counts, dates, or names. Round as the deck does (hours to whole numbers, tokens compact: `5.4B`).
- **Persona**: pick the single most distinctive signal. Good signals: `totals.subagent_sessions / totals.sessions` (orchestration), `rhythm.night_pct` (≥ 28 → night owl), `tools.shell/edit/read` shares, number of agents, `prompt_style.median_words`, `totals.longest_streak.days`. Title is "The <Noun>"; badge is 1–3 words. You may invent a fresh title that fits the user better than the fixed-rule ones (Orchestrator, Midnight Architect, Terminal Whisperer, Refactor Machine, Archaeologist, Polyglot Pilot, Minimalist, Streak Keeper, Steady Builder).
- **bug_story** uses `stats.bug_story` (`category`, `bug_prompts`, `frustration_markers`, `ended_happy`, `tool_calls`, `minutes`, `weekday`, `date`, `start_hour`). Tell it in three short beats: when, the struggle, how it ended. If `bug_story` is null, omit the key.
- Repo names: use the codenames in `stats.repos[].name` as-is. Never guess real names.
- Tone: warm, a little wry, second person, no emoji, no exclamation marks in every line. Short sentences read better on a phone.
