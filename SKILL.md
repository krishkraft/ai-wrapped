---
name: ai-wrapped
description: Build a Spotify-Wrapped-style yearly recap of the user's AI coding-agent usage (OpenCode, GitHub Copilot in VS Code, Claude Code, Codex CLI, Devin, Gemini CLI, Antigravity, Cursor, plus ChatGPT/Claude.ai exports) as one self-contained, shareable HTML story deck. Use when the user asks for "AI Wrapped", "run ai-wrapped", a year in review of their AI/agent usage, coding-agent stats, or a shareable recap of hours, tokens, models, streaks and prompting habits.
---

# AI Wrapped

Turns local agent logs into `wrapped-output/ai-wrapped-<year>.html`: an animated 9:16 story deck with a full-report view, a PNG poster export, and no network requests. Python 3.9+ standard library only. Works the same from any agent, or with no agent at all.

All paths below are relative to **this skill's folder** (the folder that contains this `SKILL.md`). Run commands from there.

## Steps

1. **Collect and render** (one command; prints the HTML path on its last line):

   ```bash
   python scripts/wrapped.py
   ```

   On Windows use `python` or `py -3`; on macOS/Linux `python3` if `python` is missing. It takes 10 s to a few minutes depending on log volume. Useful flags: `--year 2025`, `--year last365`, `--exports <ChatGPT or Claude.ai export .zip/.json>`, `--demo` (sample data). If nothing is found it writes demo data and the deck shows a DEMO banner — tell the user.

2. **Write the narrative.** Read `wrapped-output/stats.json` (aggregates only, a few KB). Then write `wrapped-output/narrative.json` following `references/narrative.md`. Ground every sentence in numbers from `stats.json`.

   - Never open the raw logs, databases, or transcripts, and never put prompt text, file paths, repo names or session titles in the narrative unless `stats.privacy.repos == "names"` / `stats.privacy.titles == true`.
   - If you cannot write files, skip this step: the deck already has a fixed-rule persona.

3. **Re-render with your narrative:**

   ```bash
   python scripts/wrapped.py --render-only
   ```

4. **Report back**: the HTML path, the per-source session counts the collector printed, the persona you chose, and that opening the file needs no server (double-click it). Mention the **Import** button for ChatGPT/Claude.ai exports and **Save PNG** for the poster.

## Privacy defaults

Output holds counts, durations, model names and token totals. Repos appear as codenames (`Project Aurora`) unless the user passes `--include-repos`; session titles are omitted unless `--include-titles`. Everything goes to `wrapped-output/`, which is gitignored. Only enable the opt-ins if the user asks.

## When something goes wrong

- `needs Python 3.9 or newer`: ask the user to install a newer Python; do not try to work around it.
- A source shows `not found`: that agent isn't installed or keeps logs elsewhere; see `references/sources.md` for every path checked.
- A source prints `! ... unreadable`: usually a locked database while the app is running. Re-run, or close that app.
- Run the tests: `python -m unittest discover -s tests -p "test_*.py"`.
