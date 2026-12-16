# AI Wrapped

A Spotify-Wrapped-style year in review for your AI coding agents and web chats. It reads local logs or web exports and produces one self-contained HTML file: an animated story deck with interactive charts, a full-report view, and a `1080×1920` poster you can share or save as PNG.

| Story deck | Rhythm & interactive charts | Shareable PNG poster |
|---|---|---|
| ![AI Wrapped cover slide](docs/preview-cover.png) | ![AI Wrapped rhythm heatmap and hourly chart](docs/preview-rhythm.png) | ![AI Wrapped Obsidian poster](docs/preview-poster.png) |

- **Works with** OpenCode, GitHub Copilot (VS Code), Claude Code, Codex CLI, Devin, Gemini CLI, Antigravity, Cursor, and Windsurf — plus ChatGPT, Claude.ai, and Gemini Takeout exports.
- **Zero dependencies**: Python 3.9+ standard library only. No install step, no build step, no network requests.
- **Private by default**: the HTML holds counts and totals only. No prompt text, no file paths; repos show up as codenames. Output goes to `wrapped-output/`, which is gitignored.

## Try it in your browser (no install)

Only use ChatGPT, Claude.ai, or Gemini on the web (or want to preview before cloning)?

1. Open the hosted static page at **[krishkraft.github.io/ai-wrapped](https://krishkraft.github.io/ai-wrapped/)** (or open [`docs/index.html`](docs/index.html) locally).
2. Click **Import ChatGPT / Claude export →** (or **Import** in the top bar) and drop your `conversations.json`, `MyActivity.json`, or export `.zip`.
3. Everything is parsed locally in your browser tab — nothing is uploaded, and demo data is replaced automatically with your real stats (auto-detecting the export's calendar year if needed).

## Quick start (local coding agents)

Requires Python 3.9 or newer (`python --version`, or `python3 --version` on macOS/Linux). Install from [python.org](https://www.python.org/downloads/), `winget install Python.Python.3.12` (Windows), or `brew install python` (macOS).

```bash
git clone https://github.com/krishkraft/ai-wrapped.git
cd ai-wrapped
python scripts/wrapped.py --open
```

The last line printed is the path to `wrapped-output/ai-wrapped-<year>.html`. Double-click it any time; it needs no server. If no supported agent logs are found on the machine, the deck shows sample data with a `DEMO DATA` banner.

| Flag | What it does |
|---|---|
| `--year 2025` / `--year last365` / `--year all` | Pick the window (default: this calendar year) |
| `--exports ~/Downloads/chatgpt.zip` | Add a ChatGPT, Claude.ai, or Gemini export (repeatable) |
| `--demo` | Sample data, to preview the deck |
| `--include-repos` | Show real repo folder names instead of codenames |
| `--include-titles` | Include session titles on the marathon/bug slide |
| `--render-only` | Re-render from the existing `stats.json` (after editing `narrative.json`) |
| `--open` | Open the result in your browser |

Without an agent, the persona and captions come from fixed rules. With an agent, it writes `wrapped-output/narrative.json` (a persona and captions grounded in your stats) and the deck uses that instead.

Every run produces the same deck design from `assets/wrapped_template.html`. An agent supplies only short text (headline, persona, captions). That text is length-capped and stripped of anything that looks like a path, URL, e-mail, secret, or private repo name before it is rendered, so no agent can change the layout or leak details into it.

## Use it from your agent

The repo root **is** the skill folder (`SKILL.md` + `scripts/` + `assets/` + `references/`). Clone or copy it into the folder your agent reads skills from, then ask: **"run ai-wrapped"**.

| Agent | Put the folder here | If your version doesn't load skills from there |
|---|---|---|
| Claude Code | `~/.claude/skills/ai-wrapped` (or `<project>/.claude/skills/ai-wrapped`) | — |
| Codex CLI | `~/.codex/skills/ai-wrapped` | Add to `~/.codex/AGENTS.md`: `For "AI Wrapped" requests, follow ~/ai-wrapped/SKILL.md.` |
| GitHub Copilot (VS Code agent mode) | `<project>/.github/skills/ai-wrapped` or `~/.copilot/skills/ai-wrapped` (turn on `chat.useAgentSkills` if your VS Code has it) | Add the same one-line pointer to `.github/copilot-instructions.md` |
| OpenCode | `~/.config/opencode/skills/ai-wrapped` or `~/.agents/skills/ai-wrapped` | — |
| Cursor | `~/.cursor/skills/ai-wrapped` | Add the pointer as a rule in `.cursor/rules/` |
| Gemini CLI / Antigravity | `~/.gemini/skills/ai-wrapped` | Add the pointer to `~/.gemini/GEMINI.md` |
| Devin | `~/.agents/skills/ai-wrapped` or `<project>/.agents/skills/ai-wrapped` | Add the pointer to the repo's `AGENTS.md` |

Skill folder locations change between releases; if the agent doesn't pick it up, the pointer line always works, because `SKILL.md` is plain instructions plus `python scripts/...` commands that any agent with a shell can run.

Examples:

```bash
# macOS / Linux
git clone https://github.com/krishkraft/ai-wrapped.git ~/.claude/skills/ai-wrapped

# Windows (PowerShell)
git clone https://github.com/krishkraft/ai-wrapped.git "$HOME\.claude\skills\ai-wrapped"
```

## Sharing your Wrapped

Send the HTML file, hit **Share** on mobile/supported browsers, or download the `1080×1920` PNG poster (available in **Obsidian**, **Aurora**, and **Emerald** themes). Before sharing, scroll the **Full report** view once: everything in it is what the recipient sees. Repo codenames are stable within one report but are not reversible to real names.

Optional automated check: scans the deck for your username, home folder, real repo names, prompt fragments and session titles, and prints `PASS` or `FAIL`:

```bash
python tests/privacy_check.py wrapped-output/ai-wrapped-<year>.html
```

To add web chats after the fact, open the HTML, press **Import**, and drop your ChatGPT, Claude.ai, or Gemini export. It is parsed in the browser tab; nothing is uploaded.

## Controls

Tap right/left, swipe, or use ← →. Hold (or press Space) to pause. **R** toggles the full report. Hover or tap cells/bars on the Rhythm and Monthly charts for exact day/hour/month counts. The deck respects *Reduce motion*, *Reduce transparency*, and *Increase contrast* system settings.

## Troubleshooting

- **"needs Python 3.9 or newer"**: install a current Python (`winget install Python.Python.3.12`, `brew install python`, or python.org), or use the browser importer in `docs/index.html`.
- **A source says `not found`**: see `references/sources.md` for every path that is checked, or run `python scripts/collect_sessions.py --list-sources`.
- **Counts look low for Copilot**: VS Code only keeps chat history for workspaces you have opened; deleted workspaces take their history with them.
- **Cost looks high**: costs are list-price equivalents. If you use a subscription, you did not pay that.

## Development

```bash
python -m unittest discover -s tests -p "test_*.py" -v   # parsers, privacy, renderer, JS checks
python scripts/build_web.py                              # rebuild docs/index.html for GitHub Pages
python tests/visual_check.py wrapped-output/ai-wrapped-<year>.html shots/ real   # needs: pip install playwright
```

Layout: `scripts/collect_sessions.py` (logs → `stats.json`), `scripts/render_wrapped.py` (stats + narrative → HTML), `scripts/wrapped.py` (both), `scripts/build_web.py` (demo → `docs/index.html`), `assets/wrapped_template.html` (the deck), `references/` (formats and narrative schema).

Motion is hand-rolled rather than a vendored animation library: analytic damped-spring curves (Apple's damping-ratio/response model) are compiled to CSS `linear()` easings and run through the Web Animations API. That keeps the file small and dependency-free, runs animations on the compositor, and lets every transition be interrupted from its on-screen value.
