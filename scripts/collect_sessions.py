#!/usr/bin/env python3
"""AI Wrapped collector: read local coding-agent logs and write a privacy-safe stats.json.

Python 3.9+ standard library only. Every log store is opened read-only; nothing is
modified. The output holds aggregates only: no prompt text, no file paths, and no
repo names or session titles unless you opt in with --include-repos / --include-titles.

Usage:
    python scripts/collect_sessions.py                      # current year, all sources
    python scripts/collect_sessions.py --year 2026 --out stats.json
    python scripts/collect_sessions.py --exports ~/Downloads/chatgpt-export.zip
    python scripts/collect_sessions.py --demo               # sample data
    python scripts/collect_sessions.py --list-sources       # where it looks, what it found
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 9):
    sys.exit(
        "ai-wrapped needs Python 3.9 or newer; this is Python %d.%d."
        % sys.version_info[:2]
    )

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import statistics
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from cli_validation import validate_sources, validate_year

SCHEMA_VERSION = 2

# --------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------


@dataclass
class Session:
    source: str
    sid: str
    cwd: str = ""
    title: str = ""
    is_child: bool = False
    # (timestamp, word_count, text) for real human prompts. Text never leaves this process.
    prompts: List[Tuple[dt.datetime, str]] = field(default_factory=list)
    activity: List[dt.datetime] = field(default_factory=list)  # every timestamped event
    assistant_msgs: int = 0
    models: collections.Counter = field(default_factory=collections.Counter)
    tools: collections.Counter = field(default_factory=collections.Counter)
    tok_in: int = 0
    tok_out: int = 0
    tok_cache_read: int = 0
    tok_cache_write: int = 0
    tok_reasoning: int = 0
    tokens_recorded: bool = False
    est_chars: int = 0  # text volume used to estimate tokens when none were recorded
    cost_recorded: Optional[float] = None
    acus: float = 0.0
    minutes_hint: Optional[float] = None  # for sources without per-turn timestamps

    def add_model(self, raw: Any, n: int = 1) -> None:
        m = normalize_model(raw)
        if m:
            self.models[m] += n

    def add_tool(self, raw: Any) -> None:
        self.tools[categorize_tool(raw)] += 1


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------

HOME = Path.home()


def set_home(p: Optional[str]) -> None:
    global HOME
    if p:
        HOME = Path(p).expanduser()


def env_path(name: str) -> Optional[Path]:
    v = os.environ.get(name)
    return Path(v) if v else None


def appdata_roots() -> List[Path]:
    """Per-OS application-data roots (VS Code style editors live under these)."""
    roots: List[Path] = []
    if sys.platform.startswith("win"):
        ad = env_path("APPDATA") if HOME == Path.home() else None
        roots.append(ad or HOME / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        roots.append(HOME / "Library" / "Application Support")
    roots.append(
        env_path("XDG_CONFIG_HOME")
        if (env_path("XDG_CONFIG_HOME") and HOME == Path.home())
        else HOME / ".config"
    )
    return roots


def ts(val: Any) -> Optional[dt.datetime]:
    """Parse epoch seconds/ms or ISO strings into an aware local datetime."""
    if val is None or val == "":
        return None
    try:
        if isinstance(val, (int, float)) or (
            isinstance(val, str) and val.strip().isdigit()
        ):
            f = float(val)
            if f > 1e14:
                f /= 1e6
            elif f > 1e11:
                f /= 1000.0
            if not 946684800 <= f <= 4102444800:
                return None
            return dt.datetime.fromtimestamp(f, tz=dt.timezone.utc).astimezone()
        if isinstance(val, str):
            s = val.strip().replace("Z", "+00:00")
            s = re.sub(r"(\.\d{6})\d+", r"\1", s)  # trim nanoseconds
            d = dt.datetime.fromisoformat(s)
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return d.astimezone()
    except (ValueError, OverflowError, OSError):
        return None
    return None


def ro_connect(path: Path) -> sqlite3.Connection:
    uri = "file:" + path.resolve().as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    conn.execute("PRAGMA query_only = ON")
    return conn


def table_names(conn: sqlite3.Connection) -> set:
    return {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def jload(s: Any) -> Any:
    if isinstance(s, (dict, list)):
        return s
    try:
        return json.loads(s) if s else None
    except (TypeError, ValueError):
        return None


def text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for it in content:
            if isinstance(it, str):
                out.append(it)
            elif isinstance(it, dict) and it.get("type") in (
                None,
                "text",
                "input_text",
                "output_text",
            ):
                t = it.get("text") or it.get("value")
                if isinstance(t, str):
                    out.append(t)
        return "\n".join(out)
    if isinstance(content, dict):
        for k in ("text", "value", "content", "parts"):
            if k in content:
                return text_of(content[k])
    return ""


def is_real_prompt(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    # Injected context blocks (environment/system reminders, command wrappers) are not prompts.
    if t.startswith("<") and re.match(r"<[a-z_\-]+[ >]", t):
        return False
    return True


MODEL_SUFFIX = re.compile(
    r"[-_](xhigh|high|medium|low|minimal|thinking|latest|preview|exp|default|\d{8}|\d{4}-\d{2}-\d{2})$"
)


def normalize_model(raw: Any) -> Optional[str]:
    if isinstance(raw, dict):
        raw = raw.get("id") or raw.get("modelID") or raw.get("name")
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().lower().split("/")[-1].split(":")[-1]
    s = re.sub(r"\s+", "-", re.sub(r"\s*\(.*?\)", "", s)).strip("-")
    if s in ("", "auto", "default", "unknown", "<synthetic>"):
        return None
    prev = None
    while prev != s:
        prev, s = s, MODEL_SUFFIX.sub("", s)
    m = re.match(
        r"claude-(?:(\d+)(?:[-.](\d))?-)?(opus|sonnet|haiku)(?:-(\d+)(?:[-.](\d))?)?", s
    )
    if m:
        fam = m.group(3).title()
        major, minor = (
            (m.group(4), m.group(5)) if m.group(4) else (m.group(1), m.group(2))
        )
        ver = f" {major}.{minor}" if major and minor else (f" {major}" if major else "")
        return f"Claude {fam}{ver}"
    m = re.match(
        r"gpt-?(\d+(?:\.\d+)?)(o)?(?:-(mini|nano|codex|pro|luna|terra|sol|turbo))?", s
    )
    if m:
        tail = f" {m.group(3).title()}" if m.group(3) else ""
        return f"GPT-{m.group(1)}{m.group(2) or ''}{tail}"
    m = re.match(r"gemini-(\d+(?:\.\d+)?)-(pro|flash|flash-lite|ultra)", s)
    if m:
        return f"Gemini {m.group(1)} {m.group(2).replace('-', ' ').title()}"
    m = re.match(r"(o\d)(?:-(mini|pro))?$", s)
    if m:
        return m.group(1) + (f"-{m.group(2)}" if m.group(2) else "")
    words = re.split(r"[-_]", s)
    # Unknown IDs may be private deployment names: show the family only, never the raw ID.
    if not re.match(
        r"(claude|gpt|gemini|gemma|o\d|codex|copilot|llama|mistral|mixtral|codestral|qwen|deepseek|grok|phi|kimi|glm|swe)",
        s,
    ):
        return "Other model"
    return " ".join(
        w.upper() if len(w) <= 3 and not w.isdigit() else w.title() for w in words
    )[:28]


TOOL_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("plan", ("todo", "plan", "think")),
    ("agent", ("task", "subagent", "agent", "delegate")),
    (
        "edit",
        (
            "edit",
            "write",
            "patch",
            "replace",
            "create_file",
            "insert",
            "multiedit",
            "notebook",
            "rename",
            "delete",
            "move",
        ),
    ),
    (
        "shell",
        ("bash", "shell", "powershell", "terminal", "exec", "command", "run", "kill"),
    ),
    (
        "search",
        (
            "grep",
            "glob",
            "search",
            "find",
            "list",
            "ls",
            "codebase",
            "symbol",
            "usages",
            "explore",
        ),
    ),
    ("read", ("read", "view", "cat", "open", "file", "get_", "fetch_file")),
    ("web", ("web", "fetch", "browser", "http", "url")),
]


def categorize_tool(raw: Any) -> str:
    name = str(raw or "").lower()
    if not name:
        return "other"
    # MCP-style names: server_tool / mcp__server__tool. Keep MCP distinct unless it obviously edits/reads.
    is_mcp = (
        name.startswith("mcp")
        or name.count("_") >= 2
        and not name.startswith(("str_", "create_", "read_", "run_", "apply_"))
    )
    for cat, keys in TOOL_RULES:
        if any(k in name for k in keys):
            if is_mcp and cat in ("read", "search", "web", "plan"):
                return "mcp"
            return cat
    return "mcp" if is_mcp else "other"


def repo_name(cwd: str) -> str:
    if not cwd:
        return ""
    s = cwd.strip().replace("\\", "/").rstrip("/")
    if s.startswith("file://"):
        from urllib.parse import unquote, urlparse

        s = (
            unquote(urlparse(s).path).lstrip("/")
            if re.match(r"file:///[a-zA-Z]:", s)
            else unquote(urlparse(s).path)
        )
        s = s.rstrip("/")
    home = HOME.as_posix().rstrip("/").lower()
    low = s.lower().lstrip("/")
    if (
        not s
        or low in (home.lstrip("/"), "")
        or re.fullmatch(r"[a-z]:", low)
        or low in ("users", "home", "root", "tmp")
    ):
        return ""
    name = s.split("/")[-1]
    if name.lower() in (
        "",
        "~",
        ".",
        "desktop",
        "downloads",
        "documents",
        "src",
        "temp",
        "tmp",
    ):
        return ""
    return name[:40]


# --------------------------------------------------------------------------------------
# Sources. Each returns (sessions, location_hint). Hints use ~ and never absolute paths.
# --------------------------------------------------------------------------------------


def _hint(p: Path) -> str:
    try:
        return "~/" + p.relative_to(HOME).as_posix()
    except ValueError:
        return p.name


def collect_opencode() -> Tuple[List[Session], List[str]]:
    cands: List[Path] = []
    xdg = env_path("XDG_DATA_HOME") if HOME == Path.home() else None
    for base in filter(
        None, [xdg, HOME / ".local" / "share", HOME / "Library" / "Application Support"]
    ):
        cands.append(base / "opencode")
    out: List[Session] = []
    hints: List[str] = []
    seen_db = False
    for root in cands:
        db = root / "opencode.db"
        if db.exists() and not seen_db:
            seen_db = True
            try:
                out.extend(_opencode_sqlite(db))
                hints.append(_hint(db))
            except sqlite3.Error as e:
                print(
                    f"  ! OpenCode database unreadable ({e}); skipped", file=sys.stderr
                )
        legacy = root / "storage" / "message"
        if legacy.exists() and not seen_db:
            out.extend(_opencode_legacy(root / "storage"))
            hints.append(_hint(root / "storage"))
    return out, hints


def _opencode_sqlite(db: Path) -> List[Session]:
    conn = ro_connect(db)
    tabs = table_names(conn)
    sessions: Dict[str, Session] = {}
    v2 = "session_v2" in tabs and "session_message" in tabs
    stab = "session_v2" if v2 else "session"
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({stab})")}
    want = [
        c
        for c in (
            "id",
            "parent_id",
            "directory",
            "title",
            "time_created",
            "cost",
            "tokens_input",
            "tokens_output",
            "tokens_reasoning",
            "tokens_cache_read",
            "tokens_cache_write",
            "model",
        )
        if c in cols
    ]
    for row in conn.execute(f"SELECT {','.join(want)} FROM {stab}"):
        r = dict(zip(want, row))
        s = Session(
            "OpenCode",
            r["id"],
            cwd=r.get("directory") or "",
            title=r.get("title") or "",
            is_child=bool(r.get("parent_id")),
        )
        t0 = ts(r.get("time_created"))
        if t0:
            s.activity.append(t0)
        if r.get("tokens_input") is not None:
            s.tok_in = int(r.get("tokens_input") or 0)
            s.tok_out = int(r.get("tokens_output") or 0)
            s.tok_reasoning = int(r.get("tokens_reasoning") or 0)
            s.tok_cache_read = int(r.get("tokens_cache_read") or 0)
            s.tok_cache_write = int(r.get("tokens_cache_write") or 0)
            s.tokens_recorded = (s.tok_in + s.tok_out) > 0
        if r.get("cost"):
            s.cost_recorded = float(r["cost"])
        sessions[s.sid] = s

    msg_tok = collections.defaultdict(
        lambda: [0, 0, 0, 0, 0, 0.0]
    )  # per-session sums from messages
    if v2:
        q = "SELECT session_id, type, time_created, data FROM session_message WHERE type IN ('user','assistant')"
        for sid, typ, tc, data in conn.execute(q):
            s = sessions.get(sid)
            if not s:
                continue
            d = jload(data) or {}
            t = ts(tc)
            if t:
                s.activity.append(t)
            if typ == "user":
                txt = d.get("text") or text_of(d.get("content"))
                if is_real_prompt(txt) and t:
                    s.prompts.append((t, txt))
            else:
                s.assistant_msgs += 1
                s.add_model(d.get("model"))
                done = ts(((d.get("time") or {}).get("completed")))
                if done:
                    s.activity.append(done)
                for it in d.get("content") or []:
                    if isinstance(it, dict) and it.get("type") == "tool":
                        s.add_tool(it.get("name") or it.get("tool"))
                _acc_opencode_tokens(msg_tok[sid], d)
    else:
        for mid, sid, tc, data in conn.execute(
            "SELECT id, session_id, time_created, data FROM message"
        ):
            s = sessions.get(sid)
            if not s:
                continue
            d = jload(data) or {}
            t = ts(tc)
            if t:
                s.activity.append(t)
            if d.get("role") == "assistant":
                s.assistant_msgs += 1
                s.add_model(d.get("modelID"))
                _acc_opencode_tokens(msg_tok[sid], d)
        user_ids = set()
        for mid, sid, data in conn.execute("SELECT id, session_id, data FROM message"):
            if (jload(data) or {}).get("role") == "user":
                user_ids.add(mid)
        for mid, sid, tc, data in conn.execute(
            "SELECT message_id, session_id, time_created, data FROM part"
        ):
            s = sessions.get(sid)
            if not s:
                continue
            d = jload(data) or {}
            if d.get("type") == "tool":
                s.add_tool(d.get("tool"))
            elif d.get("type") == "text" and mid in user_ids and not d.get("synthetic"):
                t = ts(tc)
                if t and is_real_prompt(d.get("text", "")):
                    s.prompts.append((t, d.get("text", "")))
    conn.close()
    for sid, (i, o, r, cr, cw, cost) in msg_tok.items():
        s = sessions[sid]
        if not s.tokens_recorded and (i + o) > 0:
            (
                s.tok_in,
                s.tok_out,
                s.tok_reasoning,
                s.tok_cache_read,
                s.tok_cache_write,
            ) = i, o, r, cr, cw
            s.tokens_recorded = True
        if not s.cost_recorded and cost > 0:
            s.cost_recorded = cost
    return list(sessions.values())


def _acc_opencode_tokens(acc: list, d: dict) -> None:
    tk = d.get("tokens") or {}
    cache = tk.get("cache") or {}
    acc[0] += int(tk.get("input") or 0)
    acc[1] += int(tk.get("output") or 0)
    acc[2] += int(tk.get("reasoning") or 0)
    acc[3] += int(cache.get("read") or 0)
    acc[4] += int(cache.get("write") or 0)
    acc[5] += float(d.get("cost") or 0)


def _opencode_legacy(storage: Path) -> List[Session]:
    sessions: Dict[str, Session] = {}
    for f in (
        (storage / "session").rglob("*.json") if (storage / "session").exists() else []
    ):
        d = jload(f.read_text(encoding="utf-8", errors="ignore")) or {}
        if d.get("id"):
            sessions[d["id"]] = Session(
                "OpenCode",
                d["id"],
                cwd=d.get("directory", ""),
                title=d.get("title", ""),
                is_child=bool(d.get("parentID")),
            )
    for f in (storage / "message").rglob("*.json"):
        d = jload(f.read_text(encoding="utf-8", errors="ignore")) or {}
        sid = d.get("sessionID") or f.parent.name
        s = sessions.setdefault(sid, Session("OpenCode", sid))
        t = ts((d.get("time") or {}).get("created"))
        if t:
            s.activity.append(t)
        if d.get("role") == "assistant":
            s.assistant_msgs += 1
            s.add_model(d.get("modelID"))
            acc = [0, 0, 0, 0, 0, 0.0]
            _acc_opencode_tokens(acc, d)
            s.tok_in += acc[0]
            s.tok_out += acc[1]
            s.tok_reasoning += acc[2]
            s.tok_cache_read += acc[3]
            s.tok_cache_write += acc[4]
            s.tokens_recorded = s.tokens_recorded or (acc[0] + acc[1]) > 0
            if acc[5]:
                s.cost_recorded = (s.cost_recorded or 0) + acc[5]
    part_root = storage / "part"
    if part_root.exists():
        for f in part_root.rglob("*.json"):
            d = jload(f.read_text(encoding="utf-8", errors="ignore")) or {}
            s = sessions.get(d.get("sessionID", ""))
            if s and d.get("type") == "tool":
                s.add_tool(d.get("tool"))
    return list(sessions.values())


def collect_claude_code() -> Tuple[List[Session], List[str]]:
    roots = [
        p
        for p in [
            env_path("CLAUDE_CONFIG_DIR") if HOME == Path.home() else None,
            HOME / ".claude",
            HOME / ".config" / "claude",
        ]
        if p
    ]
    out: List[Session] = []
    hints = []
    for root in roots:
        base = root / "projects"
        if not base.exists():
            continue
        hints.append(_hint(base))
        for f in base.rglob("*.jsonl"):
            out.extend(_claude_file(f))
    return out, hints


def _claude_file(f: Path) -> List[Session]:
    main = Session("Claude Code", f.stem)
    side = Session("Claude Code", f.stem + ":sidechain", is_child=True)
    seen_usage = set()
    try:
        fh = f.open("r", encoding="utf-8", errors="ignore")
    except OSError:
        return []
    with fh:
        for line in fh:
            o = jload(line.strip())
            if not isinstance(o, dict):
                continue
            s = side if o.get("isSidechain") or "/subagents/" in f.as_posix() else main
            if o.get("cwd") and not s.cwd:
                s.cwd = o["cwd"]
            if o.get("type") == "summary" and o.get("summary") and not main.title:
                main.title = o["summary"]
            t = ts(o.get("timestamp"))
            msg = o.get("message") or {}
            typ = o.get("type")
            if typ not in ("user", "assistant") or not isinstance(msg, dict):
                continue
            if t:
                s.activity.append(t)
            if typ == "user":
                c = msg.get("content")
                if o.get("isMeta") or (
                    isinstance(c, list)
                    and any(
                        isinstance(x, dict) and x.get("type") == "tool_result"
                        for x in c
                    )
                ):
                    continue
                txt = text_of(c)
                if is_real_prompt(txt) and t:
                    s.prompts.append((t, txt))
            else:
                mid = msg.get("id") or o.get("uuid")
                first = mid not in seen_usage
                seen_usage.add(mid)
                if first:
                    s.assistant_msgs += 1
                    s.add_model(msg.get("model"))
                    u = msg.get("usage") or {}
                    if u:
                        s.tok_in += int(u.get("input_tokens") or 0)
                        s.tok_out += int(u.get("output_tokens") or 0)
                        s.tok_cache_read += int(u.get("cache_read_input_tokens") or 0)
                        s.tok_cache_write += int(
                            u.get("cache_creation_input_tokens") or 0
                        )
                        s.tokens_recorded = True
                    if o.get("costUSD"):
                        s.cost_recorded = (s.cost_recorded or 0) + float(o["costUSD"])
                for it in msg.get("content") or []:
                    if isinstance(it, dict) and it.get("type") == "tool_use":
                        s.add_tool(it.get("name"))
    side.cwd = side.cwd or main.cwd
    return [x for x in (main, side) if x.activity]


def collect_codex() -> Tuple[List[Session], List[str]]:
    root = (env_path("CODEX_HOME") if HOME == Path.home() else None) or HOME / ".codex"
    out, hints = [], []
    for sub in ("sessions", "archived_sessions"):
        base = root / sub
        if not base.exists():
            continue
        hints.append(_hint(base))
        for f in base.rglob("*.jsonl"):
            s = _codex_file(f)
            if s and s.activity:
                out.append(s)
    return out, hints


def _codex_file(f: Path) -> Optional[Session]:
    s = Session("Codex CLI", f.stem)
    model = None
    event_prompts: List[Tuple[dt.datetime, str]] = []
    item_prompts: List[Tuple[dt.datetime, str]] = []
    last_usage: Dict[str, Any] = {}
    try:
        lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    for line in lines:
        o = jload(line.strip())
        if not isinstance(o, dict):
            continue
        p = o.get("payload") if isinstance(o.get("payload"), dict) else o
        t = ts(o.get("timestamp") or p.get("timestamp"))
        if t:
            s.activity.append(t)
        typ, ptype = o.get("type"), p.get("type")
        if p.get("cwd") and not s.cwd:
            s.cwd = p["cwd"]
        if p.get("model"):
            model = p["model"]
        if typ == "event_msg" and ptype == "user_message" and t:
            if is_real_prompt(p.get("message", "")):
                event_prompts.append((t, p.get("message", "")))
        elif typ == "event_msg" and ptype == "token_count":
            info = p.get("info") or {}
            last_usage = info.get("total_token_usage") or last_usage
        elif ptype == "message" or (typ is None and p.get("role")):
            role = p.get("role")
            if role == "user" and t:
                txt = text_of(p.get("content"))
                if is_real_prompt(txt):
                    item_prompts.append((t, txt))
            elif role == "assistant":
                s.assistant_msgs += 1
                if model:
                    s.add_model(model)
                s.est_chars += len(text_of(p.get("content")))
        elif ptype in ("function_call", "local_shell_call", "custom_tool_call"):
            s.add_tool(
                p.get("name") or ("shell" if ptype == "local_shell_call" else ptype)
            )
    s.prompts = event_prompts or item_prompts
    s.est_chars += sum(len(x[1]) for x in s.prompts)
    if last_usage:
        cached = int(last_usage.get("cached_input_tokens") or 0)
        s.tok_in = max(0, int(last_usage.get("input_tokens") or 0) - cached)
        s.tok_cache_read = cached
        s.tok_out = int(last_usage.get("output_tokens") or 0)
        s.tok_reasoning = int(last_usage.get("reasoning_output_tokens") or 0)
        s.tokens_recorded = True
    if not s.models and model:
        s.add_model(model)
    return s


def collect_gemini_cli() -> Tuple[List[Session], List[str]]:
    base = HOME / ".gemini" / "tmp"
    out: List[Session] = []
    if not base.exists():
        return out, []
    for proj in base.iterdir():
        if not proj.is_dir():
            continue
        chats = (
            list((proj / "chats").glob("session-*.json"))
            if (proj / "chats").exists()
            else []
        )
        for f in chats:
            d = jload(f.read_text(encoding="utf-8", errors="ignore"))
            if not isinstance(d, dict):
                continue
            s = Session(
                "Gemini CLI",
                d.get("sessionId") or f.stem,
                cwd=d.get("projectPath") or "",
            )
            for m in d.get("messages") or []:
                if not isinstance(m, dict):
                    continue
                t = ts(m.get("timestamp"))
                if t:
                    s.activity.append(t)
                typ = (m.get("type") or m.get("role") or "").lower()
                if typ == "user":
                    txt = text_of(m.get("content"))
                    if t and is_real_prompt(txt):
                        s.prompts.append((t, txt))
                elif typ in ("gemini", "model", "assistant"):
                    s.assistant_msgs += 1
                    s.add_model(m.get("model") or "gemini")
                    tk = m.get("tokens") or {}
                    if tk:
                        cached = int(tk.get("cached") or 0)
                        s.tok_in += max(0, int(tk.get("input") or 0) - cached)
                        s.tok_cache_read += cached
                        s.tok_out += int(tk.get("output") or 0)
                        s.tok_reasoning += int(tk.get("thoughts") or 0)
                        s.tokens_recorded = True
                    else:
                        s.est_chars += len(text_of(m.get("content")))
                    for tc in m.get("toolCalls") or []:
                        if isinstance(tc, dict):
                            s.add_tool(tc.get("name"))
            if s.activity:
                out.append(s)
        if not chats and (proj / "logs.json").exists():
            d = jload((proj / "logs.json").read_text(encoding="utf-8", errors="ignore"))
            by_sid: Dict[str, Session] = {}
            for m in d if isinstance(d, list) else []:
                if not isinstance(m, dict) or m.get("type") != "user":
                    continue
                s = by_sid.setdefault(
                    str(m.get("sessionId")),
                    Session("Gemini CLI", str(m.get("sessionId"))),
                )
                t = ts(m.get("timestamp"))
                if t:
                    s.activity.append(t)
                    if is_real_prompt(m.get("message", "")):
                        s.prompts.append((t, m.get("message", "")))
                s.est_chars += len(m.get("message", "")) * 4
            out.extend(by_sid.values())
    return out, [_hint(base)]


def collect_devin() -> Tuple[List[Session], List[str]]:
    cands = [r / "Devin" / "cli" / "sessions.db" for r in appdata_roots()]
    cands += [
        HOME / ".devin" / "cli" / "sessions.db",
        HOME / ".local" / "share" / "devin" / "cli" / "sessions.db",
        HOME / ".config" / "devin" / "cli" / "sessions.db",
    ]
    for db in cands:
        if db.exists():
            try:
                return _devin_db(db), [_hint(db)]
            except sqlite3.Error as e:
                print(f"  ! Devin database unreadable ({e}); skipped", file=sys.stderr)
    return [], []


def _devin_db(db: Path) -> List[Session]:
    conn = ro_connect(db)
    sessions: Dict[str, Session] = {}
    for sid, wd, model, created, last, title in conn.execute(
        "SELECT id, working_directory, model, created_at, last_activity_at, title FROM sessions"
    ):
        s = Session("Devin", sid, cwd=wd or "", title=title or "")
        for v in (created, last):
            t = ts(v)
            if t:
                s.activity.append(t)
        if model:
            s.add_model(model, 0)
        s.models_default = model  # type: ignore[attr-defined]
        sessions[sid] = s
    seen = set()
    for sid, msg, created in conn.execute(
        "SELECT session_id, chat_message, created_at FROM message_nodes"
    ):
        s = sessions.get(sid)
        d = jload(msg)
        if not s or not isinstance(d, dict):
            continue
        mid = d.get("message_id")
        if mid in seen:
            continue
        seen.add(mid)
        md = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
        t = ts(md.get("created_at")) or ts(created)
        if t:
            s.activity.append(t)
        role = d.get("role")
        if role == "user" and md.get("is_user_input"):
            txt = text_of(d.get("content"))
            if t and is_real_prompt(txt):
                s.prompts.append((t, txt))
        elif role == "assistant":
            s.assistant_msgs += 1
            mt = md.get("metrics") or {}
            if mt:
                s.tok_in += int(mt.get("input_tokens") or 0)
                s.tok_out += int(mt.get("output_tokens") or 0)
                s.tok_cache_read += int(mt.get("cache_read_tokens") or 0)
                s.tok_cache_write += int(mt.get("cache_creation_tokens") or 0)
                s.tokens_recorded = True
            s.acus += float(md.get("committed_acu_cost") or 0)
            mdl = None
            for dim in md.get("response_dimensions") or []:
                if isinstance(dim, dict) and dim.get("uid") == "model":
                    k = dim.get("kind") or {}
                    mdl = (
                        ((k.get("Metric") or {}).get("value"))
                        if isinstance(k, dict)
                        else None
                    )
            s.add_model(
                mdl if isinstance(mdl, str) else getattr(s, "models_default", None)
            )
    if "tool_call_state" in table_names(conn):
        for sid, tj in conn.execute(
            "SELECT session_id, tool_call_json FROM tool_call_state"
        ):
            s = sessions.get(sid)
            d = jload(tj) or {}
            if s:
                kind = d.get("kind") or ""
                meta = d.get("_meta") or {}
                name = meta.get("cognition.ai/inferenceToolName") or kind
                s.tools[
                    {"execute": "shell", "fetch": "web", "think": "plan"}.get(kind)
                    or categorize_tool(name)
                ] += 1
    conn.close()
    return [
        s for s in sessions.values() if s.activity and (s.prompts or s.assistant_msgs)
    ]


def collect_antigravity() -> Tuple[List[Session], List[str]]:
    out: List[Session] = []
    hints: List[str] = []
    db = HOME / ".gemini" / "antigravity" / "conversation_summaries.db"
    if db.exists():
        try:
            out.extend(_antigravity_db(db))
            hints.append(_hint(db))
        except sqlite3.Error as e:
            print(
                f"  ! Antigravity database unreadable ({e}); skipped", file=sys.stderr
            )
    vs, vh = collect_vscode_family("Antigravity", ["Antigravity"])
    return out + vs, hints + vh


def _antigravity_db(db: Path) -> List[Session]:
    conn = ro_connect(db)
    sessions: Dict[str, Session] = {}
    for cid, title, steps, lmt, ws, lui, parent in conn.execute(
        "SELECT conversation_id, title, step_count, last_modified_time, workspace_uris, last_user_input_time, "
        "parent_conversation_id FROM conversation_summaries"
    ):
        wsl = jload(ws) or []
        s = Session(
            "Antigravity",
            cid,
            cwd=wsl[0] if wsl else "",
            title=title or "",
            is_child=bool(parent),
        )
        for v in (lmt, lui):
            t = ts(v)
            if t:
                s.activity.append(t)
        s.assistant_msgs = int(steps or 0)
        s.minutes_hint = min(150.0, max(2.0, (steps or 0) * 0.8))
        s.add_model("gemini", 0)
        sessions[cid] = s
    try:
        rows = conn.execute(
            "SELECT conversation_id, user_step_byte_offsets, user_body, agent_body, last_modified_time "
            "FROM conversations_fts"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    for cid, offs, body, abody, lmt in rows:
        s = sessions.get(cid)
        if not s or not body:
            continue
        b = body.encode("utf-8")
        o = jload(offs.decode() if isinstance(offs, bytes) else offs) or []
        cuts = [int(x[1]) for x in o if isinstance(x, list) and len(x) == 2] + [len(b)]
        t = ts(lmt) or (max(s.activity) if s.activity else None)
        for a, z in zip(cuts, cuts[1:]):
            txt = b[a:z].decode("utf-8", errors="ignore")
            if t and is_real_prompt(txt):
                s.prompts.append((t, txt))
        s.est_chars += len(body) + len(abody or "")
    conn.close()
    return [s for s in sessions.values() if s.activity]


def collect_vscode_family(
    label: str, app_dirs: List[str]
) -> Tuple[List[Session], List[str]]:
    out: List[Session] = []
    hints: List[str] = []
    for root in appdata_roots():
        for app in app_dirs:
            user = root / app / "User"
            if not user.exists():
                continue
            found = False
            ws_root = user / "workspaceStorage"
            dirs: List[Tuple[Path, str]] = []
            if ws_root.exists():
                for ws in ws_root.iterdir():
                    if (ws / "chatSessions").exists():
                        folder = ""
                        wj = (
                            jload(
                                (ws / "workspace.json").read_text(
                                    encoding="utf-8", errors="ignore"
                                )
                            )
                            if (ws / "workspace.json").exists()
                            else None
                        )
                        if isinstance(wj, dict):
                            folder = wj.get("folder") or wj.get("workspace") or ""
                        dirs.append((ws / "chatSessions", folder))
            ew = user / "globalStorage" / "emptyWindowChatSessions"
            if ew.exists():
                dirs.append((ew, ""))
            for d, folder in dirs:
                for f in list(d.glob("*.json")) + list(d.glob("*.jsonl")):
                    data = _load_vscode_chat(f)
                    s = _vscode_session(data, label, folder, f.stem) if data else None
                    if s:
                        out.append(s)
                        found = True
            if found:
                hints.append(_hint(user))
    return out, hints


def _load_vscode_chat(f: Path) -> Optional[dict]:
    try:
        raw = f.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    if f.suffix == ".json":
        d = jload(raw)
        return d if isinstance(d, dict) else None
    # .jsonl is an operation log: kind 0 = snapshot, 1 = set at path, 2 = append/splice at path.
    state: Any = None
    for line in raw.splitlines():
        o = jload(line)
        if not isinstance(o, dict):
            continue
        kind, path, val = o.get("kind"), o.get("k") or [], o.get("v")
        if kind == 0:
            state = val
            continue
        if state is None or not path:
            continue
        try:
            tgt = state
            for k in path[:-1]:
                tgt = tgt[k]
            last = path[-1]
            if kind == 1:
                tgt[last] = val
            elif kind == 2:
                arr = tgt.get(last) if isinstance(tgt, dict) else tgt[last]
                if arr is None:
                    arr = []
                    tgt[last] = arr
                i = o.get("i")
                if isinstance(i, int):
                    del arr[i:]
                arr.extend(val if isinstance(val, list) else [val])
            elif kind == 3 and isinstance(tgt, dict):
                tgt.pop(last, None)
        except (KeyError, IndexError, TypeError):
            continue
    return state if isinstance(state, dict) else None


def _vscode_session(
    d: dict, label: str, folder: str, fallback: str
) -> Optional[Session]:
    reqs = d.get("requests")
    if not isinstance(reqs, list) or not reqs:
        return None
    s = Session(
        label,
        str(d.get("sessionId") or fallback),
        cwd=folder,
        title=d.get("customTitle") or "",
    )
    base = ts(d.get("creationDate"))
    for i, r in enumerate(reqs):
        if not isinstance(r, dict):
            continue
        t = ts(r.get("timestamp")) or (
            base + dt.timedelta(minutes=2 * i) if base else None
        )
        txt = text_of(r.get("message"))
        if t:
            s.activity.append(t)
            if is_real_prompt(txt):
                s.prompts.append((t, txt))
        res = r.get("result") or {}
        el = (
            ((res.get("timings") or {}).get("totalElapsed"))
            if isinstance(res, dict)
            else None
        )
        if t and isinstance(el, (int, float)) and 0 < el < 6 * 3600 * 1000:
            s.activity.append(t + dt.timedelta(milliseconds=el))
        s.assistant_msgs += 1
        s.add_model(r.get("modelId") or "copilot")
        resp_chars = 0
        for it in r.get("response") or []:
            if not isinstance(it, dict):
                continue
            if it.get("kind") == "toolInvocationSerialized":
                s.add_tool(
                    it.get("toolId") or (it.get("toolSpecificData") or {}).get("kind")
                )
            elif it.get("kind") in (None, "markdownContent"):
                resp_chars += len(text_of(it.get("value") or it.get("content")))
        md = res.get("metadata") if isinstance(res, dict) else None
        if isinstance(md, dict) and (md.get("promptTokens") or md.get("outputTokens")):
            s.tok_in += int(md.get("promptTokens") or 0)
            s.tok_out += int(md.get("outputTokens") or 0)
            s.tokens_recorded = True
        else:
            s.est_chars += len(txt) + resp_chars
    return s if s.activity else None


def collect_copilot() -> Tuple[List[Session], List[str]]:
    return collect_vscode_family(
        "GitHub Copilot", ["Code", "Code - Insiders", "VSCodium"]
    )


def collect_cursor() -> Tuple[List[Session], List[str]]:
    return collect_vscode_family("Cursor", ["Cursor"])


def collect_windsurf() -> Tuple[List[Session], List[str]]:
    return collect_vscode_family("Windsurf", ["Windsurf"])


# --------------------------------------------------------------------------------------
# Web exports (ChatGPT / Claude.ai / Gemini Takeout / VS Code chat export)
# --------------------------------------------------------------------------------------


def _parse_export(data: Any, name: str) -> List[Session]:
    out: List[Session] = []
    if isinstance(data, dict) and isinstance(data.get("requests"), list):
        s = _vscode_session(data, "GitHub Copilot", "", Path(name).stem)
        return [s] if s else []
    if not isinstance(data, list):
        return out
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("mapping"), dict):
            s = Session(
                "ChatGPT",
                str(item.get("id") or f"chatgpt-{i}"),
                title=item.get("title") or "",
            )
            for node in item["mapping"].values():
                m = (node or {}).get("message")
                if not isinstance(m, dict):
                    continue
                role = (m.get("author") or {}).get("role")
                t = ts(m.get("create_time"))
                txt = text_of(m.get("content"))
                if t:
                    s.activity.append(t)
                if role == "user" and t and is_real_prompt(txt):
                    s.prompts.append((t, txt))
                    s.est_chars += len(txt)
                elif role == "assistant":
                    s.assistant_msgs += 1
                    s.est_chars += len(txt)
                    s.add_model((m.get("metadata") or {}).get("model_slug") or "gpt-4o")
            if s.activity:
                out.append(s)
        elif isinstance(item.get("chat_messages"), list):
            s = Session(
                "Claude.ai",
                str(item.get("uuid") or f"claude-{i}"),
                title=item.get("name") or "",
            )
            for m in item["chat_messages"]:
                if not isinstance(m, dict):
                    continue
                t = ts(m.get("created_at"))
                txt = text_of(m.get("text") or m.get("content"))
                if t:
                    s.activity.append(t)
                if m.get("sender") == "human" and t and is_real_prompt(txt):
                    s.prompts.append((t, txt))
                elif m.get("sender") == "assistant":
                    s.assistant_msgs += 1
                    s.add_model("claude")
                s.est_chars += len(txt)
            if s.activity:
                out.append(s)
        elif item.get("header") == "Gemini Apps" or "Gemini Apps" in (
            item.get("products") or []
        ):
            t = ts(item.get("time"))
            txt = re.sub(r"^Prompted\s+", "", str(item.get("title") or ""))
            if t and txt:
                s = Session(
                    "Gemini (web)", f"gemini-{i}", activity=[t], prompts=[(t, txt)]
                )
                s.add_model("gemini")
                s.est_chars += len(txt) * 6
                out.append(s)
    return out


def collect_exports(paths: List[str]) -> Tuple[List[Session], List[str]]:
    out: List[Session] = []
    for p in paths:
        root = Path(p).expanduser()
        files = (
            [root]
            if root.is_file()
            else (list(root.rglob("*")) if root.exists() else [])
        )
        for f in files:
            suf = f.suffix.lower()
            try:
                if suf == ".json":
                    out.extend(
                        _parse_export(
                            jload(f.read_text(encoding="utf-8", errors="ignore")),
                            f.name,
                        )
                    )
                elif suf == ".zip":
                    with zipfile.ZipFile(f) as z:
                        for n in z.namelist():
                            if n.lower().endswith(".json") and re.search(
                                r"conversations|myactivity|chat", n.lower()
                            ):
                                out.extend(
                                    _parse_export(
                                        jload(
                                            z.read(n).decode("utf-8", errors="ignore")
                                        ),
                                        n,
                                    )
                                )
            except (OSError, zipfile.BadZipFile):
                continue
    return out, [f"{len(paths)} export path(s)"] if paths else []


SOURCES: Dict[str, Tuple[str, Callable[[], Tuple[List[Session], List[str]]]]] = {
    "opencode": ("OpenCode", collect_opencode),
    "copilot": ("GitHub Copilot", collect_copilot),
    "devin": ("Devin", collect_devin),
    "claude": ("Claude Code", collect_claude_code),
    "codex": ("Codex CLI", collect_codex),
    "antigravity": ("Antigravity", collect_antigravity),
    "gemini": ("Gemini CLI", collect_gemini_cli),
    "cursor": ("Cursor", collect_cursor),
    "windsurf": ("Windsurf", collect_windsurf),
}

# --------------------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------------------

# USD per 1M tokens: (input, output, cache read). Public list prices, rounded. Used only
# when a tool did not record cost itself; such totals are labelled "est." in the deck.
PRICES = [
    ("claude opus 4", (15.0, 75.0, 1.5)),  # Opus 4 / 4.1
    ("claude opus", (5.0, 25.0, 0.5)),
    ("claude sonnet", (3.0, 15.0, 0.3)),
    ("claude haiku", (1.0, 5.0, 0.1)),
    ("claude", (3.0, 15.0, 0.3)),
    ("gpt-5", (1.25, 10.0, 0.125)),
    ("gpt-4.1", (2.0, 8.0, 0.5)),
    ("gpt-4o", (2.5, 10.0, 1.25)),
    ("o3", (2.0, 8.0, 0.5)),
    ("o4", (1.1, 4.4, 0.275)),
    ("gemini", (1.25, 10.0, 0.31)),
]
FLASH_PRICE = (0.3, 2.5, 0.075)
DEFAULT_PRICE = (2.0, 10.0, 0.2)


def price_for(model: str) -> Tuple[float, float, float]:
    m = (model or "").lower()
    if "flash" in m:
        return FLASH_PRICE
    if re.match(r"claude opus 4(\.1)?$", m):
        return PRICES[0][1]
    for k, p in PRICES[1:]:
        if k in m:
            return p
    return DEFAULT_PRICE


BUG_WORDS = re.compile(
    r"\b(error|errors|bug|bugs|fail(?:s|ed|ing)?|broken|crash(?:es|ed)?|exception|traceback|stack ?trace|"
    r"not working|doesn'?t work|isn'?t working|wrong|regression|undefined|null|500|404|timeout)\b",
    re.I,
)
FRUSTRATION = re.compile(
    r"\b(still|again|same (?:error|issue|problem)|nope|didn'?t work|not fixed|why is|why does|ugh|wtf)\b",
    re.I,
)
RESOLVED = re.compile(
    r"\b(works|working now|fixed|that did it|perfect|nice|great|thanks|thank you|ship it|lgtm)\b",
    re.I,
)
BUG_CATEGORIES = {
    "tests": ("test", "pytest", "jest", "spec", "assert"),
    "build": ("build", "compile", "webpack", "vite", "gradle", "maven"),
    "auth": ("auth", "token", "oauth", "login", "401", "403", "credential"),
    "deploy": ("deploy", "pipeline", "workflow", "ci", "helm"),
    "CSS / layout": ("css", "layout", "flex", "grid", "style", "responsive"),
    "imports": ("import", "module", "dependency", "package"),
    "types": ("type", "typescript", "mypy", "typing"),
    "timeouts": ("timeout", "slow", "latency", "hang"),
    "data / SQL": ("sql", "query", "database", "schema", "migration"),
    "async": ("async", "await", "promise", "race", "thread"),
    "encoding": ("encoding", "utf", "unicode", "charset"),
    "paths": ("path", "windows", "slash", "directory"),
    "caching": ("cache", "stale"),
    "API calls": ("api", "endpoint", "request", "response", "http"),
    "containers": ("docker", "container", "kubernetes", "pod"),
    "git": ("git", "merge", "rebase", "branch", "conflict"),
}
OPENER_ALLOW = {
    "can",
    "could",
    "please",
    "fix",
    "why",
    "how",
    "what",
    "add",
    "make",
    "create",
    "write",
    "update",
    "check",
    "help",
    "is",
    "does",
    "do",
    "let's",
    "lets",
    "now",
    "ok",
    "okay",
    "yes",
    "no",
    "explain",
    "show",
    "find",
    "run",
    "build",
    "refactor",
    "review",
    "implement",
    "change",
    "remove",
    "delete",
    "use",
    "try",
    "give",
    "list",
    "where",
    "when",
    "i",
    "we",
    "hey",
    "hi",
    "thanks",
    "continue",
    "go",
    "test",
    "debug",
    "investigate",
    "look",
    "read",
    "summarize",
    "generate",
    "convert",
    "should",
    "would",
    "will",
    "are",
    "so",
    "also",
    "and",
    "but",
    "great",
    "perfect",
    "nice",
    "still",
    "again",
    "commit",
    "push",
    "deploy",
    "install",
    "open",
    "draft",
    "plan",
    "compare",
    "analyze",
    "verify",
}
POLITE = re.compile(
    r"\b(please|pls|thanks|thank you|thx|appreciate|kindly|sorry)\b", re.I
)
WORD = re.compile(r"[A-Za-z0-9_'+#.-]+")
CODENAMES = [
    "Aurora",
    "Basalt",
    "Cobalt",
    "Driftwood",
    "Ember",
    "Fjord",
    "Granite",
    "Halcyon",
    "Indigo",
    "Juniper",
    "Kestrel",
    "Lumen",
    "Meridian",
    "Nimbus",
    "Obsidian",
    "Pinecone",
    "Quartz",
    "Ridgeline",
    "Sable",
    "Tundra",
]


def session_minutes(s: Session) -> float:
    if s.minutes_hint is not None and len(set(s.activity)) < 3:
        return s.minutes_hint
    pts = sorted(set(s.activity))
    if len(pts) < 2:
        return 2.0
    total = 0.0
    for a, b in zip(pts, pts[1:]):
        gap = (b - a).total_seconds() / 60.0
        total += gap if gap <= 15 else 2.0
    return max(2.0, min(total, 16 * 60))


def clip_to_window(s: Session, start: dt.date, end: dt.date) -> Optional[Session]:
    act = [t for t in s.activity if start <= t.date() <= end]
    if not act:
        return None
    if len(act) == len(s.activity):
        return s
    frac = len(act) / max(1, len(s.activity))
    c = Session(**{**s.__dict__})
    c.activity = act
    c.prompts = [p for p in s.prompts if start <= p[0].date() <= end]
    for k in (
        "tok_in",
        "tok_out",
        "tok_cache_read",
        "tok_cache_write",
        "tok_reasoning",
        "est_chars",
        "assistant_msgs",
    ):
        setattr(c, k, int(getattr(s, k) * frac))
    c.cost_recorded = s.cost_recorded * frac if s.cost_recorded else s.cost_recorded
    c.tools = collections.Counter(
        {k: max(0, round(v * frac)) for k, v in s.tools.items()}
    )
    c.acus = s.acus * frac
    return c


def compute_stats(
    all_sessions: List[Session],
    year: Optional[int],
    include_repos: bool,
    include_titles: bool,
    source_counts: Dict[str, int],
) -> Dict[str, Any]:
    today = dt.date.today()
    if year:
        start, end = dt.date(year, 1, 1), dt.date(year, 12, 31)
    else:
        end = today
        start = end - dt.timedelta(days=364)
    sessions = [c for c in (clip_to_window(s, start, end) for s in all_sessions) if c]
    top = [s for s in sessions if not s.is_child]
    n_days = (end - start).days + 1

    daily = [0.0] * n_days
    daily_sessions = [0] * n_days
    hourly, weekday = [0] * 24, [0] * 7
    monthly_h, monthly_s = [0.0] * 12, [0] * 12
    agents: Dict[str, Dict[str, Any]] = collections.defaultdict(
        lambda: {
            "sessions": 0,
            "minutes": 0.0,
            "models": collections.Counter(),
            "tokens": 0,
        }
    )
    models: Dict[str, Dict[str, float]] = collections.defaultdict(
        lambda: {"messages": 0, "tokens": 0, "cost": 0.0}
    )
    repos: Dict[str, Dict[str, Any]] = collections.defaultdict(
        lambda: {"sessions": 0, "minutes": 0.0, "agents": collections.Counter()}
    )
    tools: collections.Counter = collections.Counter()
    tok = collections.Counter()
    tok_est = 0
    cost_rec, cost_est = 0.0, 0.0
    acus = 0.0
    total_minutes = 0.0
    active_days = set()

    for s in sessions:
        mins = session_minutes(s)
        # token totals (all sessions, including sub-agents: they cost real tokens)
        if s.tokens_recorded:
            tk = {
                "input": s.tok_in,
                "output": s.tok_out,
                "cache_read": s.tok_cache_read,
                "cache_write": s.tok_cache_write,
                "reasoning": s.tok_reasoning,
            }
        else:
            est = s.est_chars // 4
            tk = {
                "input": int(est * 0.7),
                "output": int(est * 0.3),
                "cache_read": 0,
                "cache_write": 0,
                "reasoning": 0,
            }
            tok_est += sum(tk.values())
        tok.update(tk)
        stoks = sum(tk.values())
        mtotal = sum(s.models.values()) or 1
        main_model = s.models.most_common(1)[0][0] if s.models else ""
        for m, n in s.models.items():
            share = n / mtotal
            models[m]["messages"] += n
            models[m]["tokens"] += int(stoks * share)
        if s.cost_recorded:
            cost_rec += s.cost_recorded
            if main_model:
                models[main_model]["cost"] += s.cost_recorded
        else:
            for m, n in s.models.items() if s.models else [("", 1)]:
                pi, po, pc = price_for(m)
                share = n / mtotal
                c = (
                    (
                        tk["input"] * pi
                        + (tk["output"] + tk["reasoning"]) * po
                        + tk["cache_read"] * pc
                        + tk["cache_write"] * pi * 1.25
                    )
                    / 1e6
                    * share
                )
                cost_est += c
                if m:
                    models[m]["cost"] += c
        acus += s.acus
        tools.update(s.tools)
        agents[s.source]["tokens"] += stoks
        agents[s.source]["models"].update(s.models)
        if s.is_child:
            continue
        total_minutes += mins
        first = min(s.activity)
        idx = (first.date() - start).days
        daily[idx] += mins
        daily_sessions[idx] += 1
        monthly_h[first.month - 1] += mins / 60
        monthly_s[first.month - 1] += 1
        for t in s.activity:
            active_days.add(t.date())
        for t in (p[0] for p in s.prompts) if s.prompts else s.activity:
            hourly[t.hour] += 1
            weekday[t.weekday()] += 1
        a = agents[s.source]
        a["sessions"] += 1
        a["minutes"] += mins
        rn = repo_name(s.cwd)
        if rn:
            r = repos[rn]
            r["sessions"] += 1
            r["minutes"] += mins
            r["agents"][s.source] += 1

    # streaks
    days_sorted = sorted(active_days)
    best, best_s, best_e, cur, cur_s = 0, None, None, 0, None
    prev = None
    for d in days_sorted:
        cur = cur + 1 if prev and (d - prev).days == 1 else 1
        cur_s = cur_s if cur > 1 else d
        if cur > best:
            best, best_s, best_e = cur, cur_s, d
        prev = d
    current = 0
    if days_sorted and (end - days_sorted[-1]).days <= 1:
        d = days_sorted[-1]
        sset = set(days_sorted)
        while d in sset:
            current += 1
            d -= dt.timedelta(days=1)

    # prompt style (top-level sessions only: sub-agent prompts are written by agents)
    prompts = [p for s in top for p in s.prompts]
    wcounts = [len(WORD.findall(p[1])) for p in prompts]
    openers = collections.Counter()
    polite = question = exclaim = 0
    for _, txt in prompts:
        words = WORD.findall(txt.lower())
        if words and words[0].strip(".,!?") in OPENER_ALLOW:
            openers[words[0].strip(".,!?")] += 1
        polite += bool(POLITE.search(txt))
        question += "?" in txt
        exclaim += "!" in txt
    np_ = max(1, len(prompts))

    # biggest session + "that one bug"
    # Codenames are unique per report: biggest repo claims its hashed name first, collisions probe onward.
    codenames: Dict[str, str] = {}
    for name in sorted(repos, key=lambda k: -repos[k]["minutes"]):
        h = int(hashlib.sha256(name.encode()).hexdigest(), 16)
        for k in range(len(CODENAMES)):
            cand = CODENAMES[(h + k) % len(CODENAMES)]
            if cand not in codenames.values():
                break
        else:
            cand = f"{CODENAMES[h % len(CODENAMES)]} {len(codenames) + 1}"
        codenames[name] = cand

    def alias(name: str) -> str:
        if not name:
            return ""
        return name if include_repos else f"Project {codenames.get(name, 'Unknown')}"

    big = max(top, key=session_minutes, default=None)
    biggest = None
    if big:
        biggest = {
            "date": min(big.activity).date().isoformat(),
            "minutes": round(session_minutes(big)),
            "agent": big.source,
            "model": big.models.most_common(1)[0][0] if big.models else "",
            "prompts": len(big.prompts),
            "tool_calls": sum(big.tools.values()),
            "tokens": (
                big.tok_in + big.tok_out + big.tok_cache_read + big.tok_cache_write
            )
            if big.tokens_recorded
            else big.est_chars // 4,
            "repo": alias(repo_name(big.cwd)),
            "title": big.title[:80] if include_titles else "",
            "start_hour": min(big.activity).hour,
        }
    bug = None
    best_score = 0.0
    # Prefer a different session from the marathon: the biggest one only wins if nothing else qualifies.
    for s in sorted(top, key=lambda x: x is big):
        if len(s.prompts) < 3:
            continue
        bp = sum(1 for _, t in s.prompts if BUG_WORDS.search(t))
        fr = sum(1 for _, t in s.prompts if FRUSTRATION.search(t))
        if bp < 2:
            continue
        score = bp * 3 + fr * 2 + session_minutes(s) / 30
        if s is big and bug is not None:
            continue
        if score > best_score:
            best_score = score
            cat = collections.Counter()
            for _, t in s.prompts:
                low = t.lower()
                for name, keys in BUG_CATEGORIES.items():
                    cat[name] += sum(
                        1 for k in keys if re.search(r"\b" + re.escape(k), low)
                    )
            ordered = sorted(s.prompts)
            bug = {
                "date": ordered[0][0].date().isoformat(),
                "weekday": ordered[0][0].strftime("%A"),
                "start_hour": ordered[0][0].hour,
                "minutes": round(session_minutes(s)),
                "agent": s.source,
                "model": s.models.most_common(1)[0][0] if s.models else "",
                "prompts": len(s.prompts),
                "bug_prompts": bp,
                "frustration_markers": fr,
                "tool_calls": sum(s.tools.values()),
                "edits": s.tools.get("edit", 0),
                "shell_runs": s.tools.get("shell", 0),
                "category": cat.most_common(1)[0][0]
                if cat and cat.most_common(1)[0][1]
                else "mystery",
                "ended_happy": bool(RESOLVED.search(ordered[-1][1])),
                "repo": alias(repo_name(s.cwd)),
                "title": s.title[:80] if include_titles else "",
            }

    total_tokens = sum(tok.values())
    peak_hour = max(range(24), key=lambda h: hourly[h]) if any(hourly) else 14
    night = sum(hourly[21:]) + sum(hourly[:5])
    morning = sum(hourly[5:11])
    th = sum(hourly) or 1
    chronotype = (
        "Night Owl"
        if night / th >= 0.28
        else "Early Bird"
        if morning / th >= 0.35
        else "Afternoon Sprinter"
        if sum(hourly[12:18]) / th >= 0.5
        else "All-Day Builder"
    )
    dnames = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]
    busiest = max(range(n_days), key=lambda i: daily[i]) if any(daily) else None

    agent_list = sorted(
        (
            {
                "name": k,
                "sessions": v["sessions"],
                "hours": round(v["minutes"] / 60, 1),
                "share_pct": round(100 * v["sessions"] / max(1, len(top)), 1),
                "top_model": v["models"].most_common(1)[0][0] if v["models"] else "",
                "tokens": v["tokens"],
            }
            for k, v in agents.items()
            if v["sessions"] or v["tokens"]
        ),
        key=lambda a: (-a["sessions"], -a["tokens"]),
    )
    mt = sum(v["messages"] for v in models.values()) or 1
    model_list = sorted(
        (
            {
                "name": k,
                "messages": int(v["messages"]),
                "tokens": int(v["tokens"]),
                "share_pct": round(100 * v["messages"] / mt, 1),
                "cost_usd": round(v["cost"], 2),
            }
            for k, v in models.items()
            if v["messages"]
        ),
        key=lambda m: -m["messages"],
    )[:8]
    repo_list = sorted(
        (
            {
                "name": alias(k),
                "sessions": v["sessions"],
                "hours": round(v["minutes"] / 60, 1),
                "top_agent": v["agents"].most_common(1)[0][0],
            }
            for k, v in repos.items()
        ),
        key=lambda r: -r["hours"],
    )[:6]
    tool_total = sum(tools.values())
    cost_total = cost_rec + cost_est
    cost_label = (
        "recorded"
        if cost_est < 0.05 * max(cost_total, 1e-9)
        else ("est." if cost_rec < 0.05 * max(cost_total, 1e-9) else "partly est.")
    )

    return {
        "schema": SCHEMA_VERSION,
        "year": year or "Last 365 days",
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "is_demo": False,
        "privacy": {
            "repos": "names" if include_repos else "codenames",
            "titles": include_titles,
        },
        "sources": [
            {"name": k, "sessions": v}
            for k, v in collections.Counter(s.source for s in top).most_common()
        ],
        "totals": {
            "sessions": len(top),
            "subagent_sessions": len(sessions) - len(top),
            "hours": round(total_minutes / 60, 1),
            "active_days": len(active_days),
            "longest_streak": {
                "days": best,
                "start": best_s.isoformat() if best_s else "",
                "end": best_e.isoformat() if best_e else "",
            },
            "current_streak": current,
            "prompts": len(prompts),
            "assistant_messages": sum(s.assistant_msgs for s in sessions),
            "tool_calls": tool_total,
            "tokens": {
                **{
                    k: int(tok[k])
                    for k in (
                        "input",
                        "output",
                        "cache_read",
                        "cache_write",
                        "reasoning",
                    )
                },
                "total": int(total_tokens),
                "estimated_pct": round(100 * tok_est / max(1, total_tokens), 1),
            },
            "cost": {
                "usd": round(cost_total, 2),
                "recorded_usd": round(cost_rec, 2),
                "estimated_usd": round(cost_est, 2),
                "label": cost_label,
            },
            "devin_acus": round(acus, 1),
            "busiest_day": {
                "date": (start + dt.timedelta(days=busiest)).isoformat(),
                "hours": round(daily[busiest] / 60, 1),
                "sessions": daily_sessions[busiest],
            }
            if busiest is not None
            else None,
        },
        "agents": agent_list,
        "models": model_list,
        "tools": {
            **{
                k: tools.get(k, 0)
                for k in (
                    "edit",
                    "shell",
                    "read",
                    "search",
                    "web",
                    "agent",
                    "plan",
                    "mcp",
                    "other",
                )
            },
            "total": tool_total,
        },
        "repos": repo_list,
        "rhythm": {
            "hourly": hourly,
            "weekday": weekday,
            "monthly_hours": [round(h, 1) for h in monthly_h],
            "monthly_sessions": monthly_s,
            "daily_minutes": [round(x) for x in daily],
            "peak_hour": peak_hour,
            "peak_day": dnames[max(range(7), key=lambda d: weekday[d])]
            if any(weekday)
            else "",
            "peak_month": max(range(12), key=lambda m: monthly_h[m])
            if any(monthly_h)
            else 0,
            "chronotype": chronotype,
            "night_pct": round(100 * night / th, 1),
            "weekend_pct": round(100 * sum(weekday[5:]) / max(1, sum(weekday)), 1),
        },
        "prompt_style": {
            "prompts": len(prompts),
            "avg_words": round(statistics.mean(wcounts), 1) if wcounts else 0,
            "median_words": statistics.median(wcounts) if wcounts else 0,
            "longest_words": max(wcounts) if wcounts else 0,
            "one_word_pct": round(100 * sum(1 for w in wcounts if w <= 2) / np_, 1),
            "politeness_pct": round(100 * polite / np_, 1),
            "question_pct": round(100 * question / np_, 1),
            "exclaim_pct": round(100 * exclaim / np_, 1),
            "top_openers": [{"word": w, "count": c} for w, c in openers.most_common(6)],
        },
        "biggest_session": biggest,
        "bug_story": bug,
    }


def build_demo(year: int) -> Dict[str, Any]:
    """Deterministic, plausible sample data so the deck can be previewed with no logs."""
    import random

    rnd = random.Random(42)
    start = dt.date(year, 1, 1)
    n = (dt.date(year, 12, 31) - start).days + 1
    daily = []
    for i in range(n):
        d = start + dt.timedelta(days=i)
        base = (
            0
            if d.weekday() >= 5 and rnd.random() < 0.6
            else rnd.choice([0, 0, 25, 40, 60, 90, 120, 180])
        )
        season = 1 + 0.6 * (i / n)
        daily.append(round(base * season))
    monthly = [0.0] * 12
    for i, m in enumerate(daily):
        monthly[(start + dt.timedelta(days=i)).month - 1] += m / 60
    hourly = [
        6,
        3,
        1,
        0,
        0,
        1,
        4,
        14,
        38,
        66,
        88,
        80,
        52,
        70,
        92,
        104,
        96,
        70,
        44,
        52,
        74,
        96,
        82,
        30,
    ]
    hours = round(sum(daily) / 60, 1)
    return {
        "schema": SCHEMA_VERSION,
        "year": year,
        "window": {"start": start.isoformat(), "end": f"{year}-12-31"},
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "is_demo": True,
        "privacy": {"repos": "codenames", "titles": False},
        "sources": [
            {"name": "OpenCode", "sessions": 412},
            {"name": "GitHub Copilot", "sessions": 268},
            {"name": "Claude Code", "sessions": 131},
            {"name": "Devin", "sessions": 64},
            {"name": "Codex CLI", "sessions": 29},
        ],
        "totals": {
            "sessions": 904,
            "subagent_sessions": 211,
            "hours": hours,
            "active_days": sum(1 for x in daily if x),
            "longest_streak": {
                "days": 23,
                "start": f"{year}-09-08",
                "end": f"{year}-09-30",
            },
            "current_streak": 6,
            "prompts": 6120,
            "assistant_messages": 31890,
            "tool_calls": 48210,
            "tokens": {
                "input": 41_200_000,
                "output": 18_900_000,
                "cache_read": 2_610_000_000,
                "cache_write": 96_000_000,
                "reasoning": 2_100_000,
                "total": 2_768_200_000,
                "estimated_pct": 11.0,
            },
            "cost": {
                "usd": 2184.4,
                "recorded_usd": 1890.1,
                "estimated_usd": 294.3,
                "label": "partly est.",
            },
            "devin_acus": 142.5,
            "busiest_day": {"date": f"{year}-10-14", "hours": 9.2, "sessions": 17},
        },
        "agents": [
            {
                "name": "OpenCode",
                "sessions": 412,
                "hours": 388.0,
                "share_pct": 45.6,
                "top_model": "Claude Opus 4.8",
                "tokens": 1_600_000_000,
            },
            {
                "name": "GitHub Copilot",
                "sessions": 268,
                "hours": 141.2,
                "share_pct": 29.6,
                "top_model": "Claude Sonnet 4.6",
                "tokens": 410_000_000,
            },
            {
                "name": "Claude Code",
                "sessions": 131,
                "hours": 96.4,
                "share_pct": 14.5,
                "top_model": "Claude Sonnet 4.6",
                "tokens": 520_000_000,
            },
            {
                "name": "Devin",
                "sessions": 64,
                "hours": 58.0,
                "share_pct": 7.1,
                "top_model": "Claude Opus 5",
                "tokens": 190_000_000,
            },
            {
                "name": "Codex CLI",
                "sessions": 29,
                "hours": 17.3,
                "share_pct": 3.2,
                "top_model": "GPT-5.6",
                "tokens": 48_200_000,
            },
        ],
        "models": [
            {
                "name": "Claude Opus 4.8",
                "messages": 12900,
                "tokens": 1_200_000_000,
                "share_pct": 40.4,
                "cost_usd": 980.2,
            },
            {
                "name": "Claude Sonnet 4.6",
                "messages": 9100,
                "tokens": 820_000_000,
                "share_pct": 28.5,
                "cost_usd": 512.0,
            },
            {
                "name": "GPT-5.6",
                "messages": 4200,
                "tokens": 310_000_000,
                "share_pct": 13.2,
                "cost_usd": 240.6,
            },
            {
                "name": "Claude Opus 5",
                "messages": 3600,
                "tokens": 300_000_000,
                "share_pct": 11.3,
                "cost_usd": 390.1,
            },
            {
                "name": "Gemini 3 Pro",
                "messages": 2090,
                "tokens": 138_200_000,
                "share_pct": 6.6,
                "cost_usd": 61.5,
            },
        ],
        "tools": {
            "edit": 11240,
            "shell": 14980,
            "read": 12110,
            "search": 6020,
            "web": 1210,
            "agent": 980,
            "plan": 1270,
            "mcp": 380,
            "other": 0,
            "total": 48210,
        },
        "repos": [
            {
                "name": "Project Aurora",
                "sessions": 188,
                "hours": 162.4,
                "top_agent": "OpenCode",
            },
            {
                "name": "Project Cobalt",
                "sessions": 141,
                "hours": 118.0,
                "top_agent": "GitHub Copilot",
            },
            {
                "name": "Project Meridian",
                "sessions": 97,
                "hours": 84.9,
                "top_agent": "OpenCode",
            },
            {
                "name": "Project Quartz",
                "sessions": 66,
                "hours": 51.2,
                "top_agent": "Claude Code",
            },
            {
                "name": "Project Ember",
                "sessions": 40,
                "hours": 29.8,
                "top_agent": "Devin",
            },
        ],
        "rhythm": {
            "hourly": hourly,
            "weekday": [980, 1120, 1210, 1080, 860, 410, 460],
            "monthly_hours": [round(x, 1) for x in monthly],
            "monthly_sessions": [52, 58, 64, 61, 70, 72, 66, 80, 91, 104, 98, 88],
            "daily_minutes": daily,
            "peak_hour": 15,
            "peak_day": "Wednesday",
            "peak_month": max(range(12), key=lambda m: monthly[m]),
            "chronotype": "Night Owl",
            "night_pct": 29.4,
            "weekend_pct": 14.2,
        },
        "prompt_style": {
            "prompts": 6120,
            "avg_words": 38.4,
            "median_words": 19,
            "longest_words": 1840,
            "one_word_pct": 8.2,
            "politeness_pct": 23.6,
            "question_pct": 31.8,
            "exclaim_pct": 4.1,
            "top_openers": [
                {"word": "can", "count": 610},
                {"word": "fix", "count": 402},
                {"word": "why", "count": 288},
                {"word": "add", "count": 251},
                {"word": "now", "count": 190},
                {"word": "please", "count": 144},
            ],
        },
        "biggest_session": {
            "date": f"{year}-10-14",
            "minutes": 412,
            "agent": "OpenCode",
            "model": "Claude Opus 4.8",
            "prompts": 58,
            "tool_calls": 1204,
            "tokens": 48_000_000,
            "repo": "Project Aurora",
            "title": "",
            "start_hour": 9,
        },
        "bug_story": {
            "date": f"{year}-08-21",
            "weekday": "Thursday",
            "start_hour": 22,
            "minutes": 168,
            "agent": "Claude Code",
            "model": "Claude Sonnet 4.6",
            "prompts": 31,
            "bug_prompts": 17,
            "frustration_markers": 9,
            "tool_calls": 214,
            "edits": 46,
            "shell_runs": 88,
            "category": "async",
            "ended_happy": True,
            "repo": "Project Cobalt",
            "title": "",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Collect AI coding-agent usage into a privacy-safe stats.json"
    )
    ap.add_argument(
        "--year",
        default=str(dt.date.today().year),
        type=validate_year,
        help="YYYY, 'last365', '365', or 'all'",
    )
    ap.add_argument("--out", default="stats.json")
    ap.add_argument(
        "--sources",
        default="all",
        type=validate_sources,
        help="comma list: " + ",".join(SOURCES) + " (default all)",
    )
    ap.add_argument(
        "--exports",
        action="append",
        default=[],
        help="ChatGPT/Claude.ai/Gemini export file, zip, or folder (repeatable)",
    )
    ap.add_argument(
        "--include-repos",
        action="store_true",
        help="show real repo folder names instead of codenames",
    )
    ap.add_argument(
        "--include-titles",
        action="store_true",
        help="include session titles for the biggest-session / bug slides",
    )
    ap.add_argument(
        "--demo", action="store_true", help="write sample data instead of reading logs"
    )
    ap.add_argument(
        "--home", default=None, help="scan this directory as the home folder (testing)"
    )
    ap.add_argument(
        "--list-sources",
        action="store_true",
        help="print where each source was found and exit",
    )
    a = ap.parse_args()
    set_home(a.home)
    year = None if a.year.lower() in ("last365", "all", "365") else int(a.year)

    if a.demo:
        stats = build_demo(year or dt.date.today().year)
    else:
        wanted = set(SOURCES) if a.sources == ["all"] else set(a.sources)
        everything: List[Session] = []
        counts: Dict[str, int] = {}
        print("Scanning (read-only):", file=sys.stderr)
        for key, (label, fn) in SOURCES.items():
            if key not in wanted:
                continue
            t_start = dt.datetime.now()
            try:
                found, hints = fn()
            except Exception as e:  # one broken source must not sink the run
                print(f"  ! {label}: {type(e).__name__}: {e}", file=sys.stderr)
                continue
            secs = (dt.datetime.now() - t_start).total_seconds()
            counts[label] = counts.get(label, 0) + sum(
                1 for s in found if not s.is_child
            )
            everything.extend(found)
            where = ", ".join(hints) if hints else "not found"
            print(
                f"  {label:<15} {sum(1 for s in found if not s.is_child):>6} sessions"
                f" (+{sum(1 for s in found if s.is_child)} sub-agent)  {secs:5.1f}s  {where}",
                file=sys.stderr,
            )
        if a.exports:
            found, _ = collect_exports(a.exports)
            for s in found:
                counts[s.source] = counts.get(s.source, 0) + 1
            everything.extend(found)
            print(f"  {'Exports':<15} {len(found):>6} conversations", file=sys.stderr)
        if a.list_sources:
            return 0
        stats = compute_stats(
            everything, year, a.include_repos, a.include_titles, counts
        )
        # Hashed real repo names, kept next to stats.json (gitignored, never rendered). The renderer
        # drops any agent-written narrative line that names one, unless repos are opted in.
        if not a.include_repos:
            deny = sorted(
                {
                    hashlib.sha256(r.lower().encode()).hexdigest()
                    for r in (repo_name(s.cwd) for s in everything)
                    if len(r) >= 4
                }
            )
            Path(a.out).with_name("private-denylist.json").write_text(
                json.dumps({"sha256_lower": deny}), encoding="utf-8"
            )
        if stats["totals"]["sessions"] == 0:
            print(
                "No sessions found in the window; writing demo data instead (the deck will show a DEMO banner).",
                file=sys.stderr,
            )
            stats = build_demo(year or dt.date.today().year)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(stats, indent=1), encoding="utf-8")
    t = stats["totals"]
    print(
        f"Wrote {out}: {t['sessions']} sessions, {t['hours']} h, {t['active_days']} active days"
        f"{' (DEMO)' if stats.get('is_demo') else ''}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
