# Sources

Every store is opened read-only (SQLite with `mode=ro`, files read as text). `~` is the user's home folder; `%APPDATA%` is `~/AppData/Roaming` on Windows. "Verified" means the format was checked against real logs; "fixture" means it is covered by `tests/test_wrapped.py` from the documented format but no real logs were available.

| Source | Where it looks (Windows / macOS / Linux) | What is read | Status |
|---|---|---|---|
| OpenCode | `~/.local/share/opencode/opencode.db` on all OSes (`$XDG_DATA_HOME/opencode` if set; also `~/Library/Application Support/opencode`). Older versions: `storage/{session,message,part}/**/*.json` | `session_v2` + `session_message` (or v1 `session`/`message`/`part`): timestamps, user text, model, tool parts, recorded tokens and cost. Child sessions (`parent_id`) count as sub-agents | Verified (v2 schema) |
| GitHub Copilot (VS Code) | `%APPDATA%/Code/User`, `~/Library/Application Support/Code/User`, `~/.config/Code/User` (+ `Code - Insiders`, `VSCodium`): `workspaceStorage/*/chatSessions/*.json[l]` and `globalStorage/emptyWindowChatSessions` | Request timestamps, `result.timings.totalElapsed`, `modelId`, `toolInvocationSerialized`, `result.metadata.promptTokens/outputTokens` when present. `.jsonl` files are an operation log (kind 0 snapshot, 1 set, 2 append) and are replayed | Verified (.json v3 and .jsonl) |
| Devin (CLI + IDE) | `%APPDATA%/Devin/cli/sessions.db`, `~/Library/Application Support/Devin/cli/sessions.db`, `~/.config/Devin/cli/sessions.db` | `sessions`, `message_nodes` (deduped by `message_id`; `metadata.metrics` tokens, `committed_acu_cost`), `tool_call_state.kind`. IDE `acp-messages/*.db` mirror the same sessions and are skipped | Verified |
| Antigravity | `~/.gemini/antigravity/conversation_summaries.db`; IDE `workspaceStorage/*/chatSessions` under `Antigravity/User` | Title, step count, last-modified/last-input times, workspace URI, user prompts from the FTS table (split by stored byte offsets). No per-turn timestamps, so minutes are estimated from steps (0.8 min/step, capped 150) | Verified |
| Claude Code | `~/.claude/projects/*/*.jsonl` (`$CLAUDE_CONFIG_DIR/projects` if set) | `user`/`assistant` lines; `message.usage` (deduped by message id), `message.model`, `tool_use` names, `isSidechain` → sub-agent; `tool_result` and `isMeta` lines are not prompts | Fixture |
| Codex CLI | `~/.codex/sessions/**/*.jsonl` and `archived_sessions` (`$CODEX_HOME` if set) | `event_msg/user_message`, `response_item` messages and `function_call`s, last `token_count.total_token_usage`, `turn_context.model`, `session_meta.cwd` | Fixture |
| Gemini CLI | `~/.gemini/tmp/<project-hash>/chats/session-*.json`; falls back to `logs.json` (user prompts only) | `messages[]` with `type` user/gemini, `tokens`, `toolCalls`, `model` | Fixture |
| Cursor, Windsurf | Same VS Code layout under `Cursor/User` and `Windsurf/User` | Only the VS Code-style `chatSessions`; Cursor's own `state.vscdb` composer store is not parsed | Best effort |
| ChatGPT export | `--exports <zip or conversations.json>` or the in-page **Import** button | `mapping` messages, `create_time`, `metadata.model_slug` | Fixture |
| Claude.ai export | Same | `chat_messages`, `sender`, `created_at` | Fixture |
| Gemini web (Takeout) | `--exports MyActivity.json` | "Gemini Apps" activity entries | Best effort |

## How numbers are derived

- **Session**: one conversation. Sub-agent sessions are counted separately (`totals.subagent_sessions`); their tokens, cost and tool calls are included in totals, their time is not (it overlaps the parent).
- **Hours**: sum of gaps between consecutive events in a session, where gaps over 15 minutes count as 2 minutes (you walked away). Minimum 2 minutes per session.
- **Active days / streaks**: days with any event, local time zone.
- **Tokens**: recorded where the tool logs them (OpenCode, Claude Code, Codex, Gemini CLI, Devin, some Copilot); otherwise characters ÷ 4, reported in `totals.tokens.estimated_pct`.
- **Cost**: recorded cost where the tool logs it (OpenCode, Claude Code `costUSD`); otherwise list-price estimates from `PRICES` in `collect_sessions.py`. The deck labels the total `recorded`, `est.` or `partly est.`. Subscription users (e.g. Copilot) did not pay these amounts; they are list-price equivalents.
- **Tool mix**: tool names bucketed into edit / shell / read / search / web / sub-agent / planning / MCP / other by keyword (`categorize_tool`).
- **Prompt style**: only human prompts in top-level sessions. Openers are the first word, kept only if it is in a fixed list of common words (`OPENER_ALLOW`), so no free text leaks.
- **That one bug**: the session (other than the marathon, when possible) with the most prompts mentioning errors plus "still/again"-style follow-ups. Only counts and a category from a fixed vocabulary leave the collector.

## Adding a source

Write `collect_<name>() -> (sessions, location_hints)` in `scripts/collect_sessions.py`, fill `Session` objects (timestamps in `activity`, human prompts in `prompts`, models, tools, tokens), register it in `SOURCES`, and add a fixture test.
