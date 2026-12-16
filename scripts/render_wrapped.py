#!/usr/bin/env python3
"""Render stats.json (+ optional narrative.json) into one self-contained wrapped.html.

    python scripts/render_wrapped.py --stats wrapped-output/stats.json
    python scripts/render_wrapped.py --stats s.json --narrative n.json --out wrapped.html

With no narrative.json the deck still renders: a fixed-rule persona and plain callouts are
derived from stats.json alone, so this works with no agent at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "assets" / "wrapped_template.html"

# Anything that looks like a filesystem path, URL, e-mail or secret is dropped from narrative text.
UNSAFE = re.compile(
    r"([A-Za-z]:[\\/]|\\\\|(?:^|\s)/(?:Users|home|root|var|etc|opt|tmp|mnt)/|~[\\/]|file://|https?://|"
    r"[\w.+-]+@[\w-]+\.[\w.]+|\b(?:sk|ghp|gho|xox[bp]|AKIA|AIza)[A-Za-z0-9_\-]{10,})"
)
LIMITS = {
    "headline": 90,
    "subheadline": 160,
    "title": 48,
    "badge": 28,
    "summary": 260,
    "trait": 32,
    "callout": 220,
    "beat": 160,
}


def fallback_narrative(st: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic persona: same stats in, same words out."""
    t, r, p = st.get("totals", {}), st.get("rhythm", {}), st.get("prompt_style", {})
    agents, tools = st.get("agents", []), st.get("tools", {})
    total_tools = max(1, tools.get("total", 0))
    shell, edit, read = (
        tools.get(k, 0) / total_tools for k in ("shell", "edit", "read")
    )
    sub = t.get("subagent_sessions", 0) / max(1, t.get("sessions", 1))
    night, avg_words = r.get("night_pct", 0), p.get("median_words", 0)
    streak = (t.get("longest_streak") or {}).get("days", 0)

    # First matching rule wins. Order = most distinctive signal first.
    rules = [
        (
            sub >= 0.2,
            "The Orchestrator",
            "AGENT WRANGLER",
            "You don't pair with one agent, you run a team. Sub-agents fanned out while you kept the plan.",
        ),
        (
            night >= 28,
            "The Midnight Architect",
            "AFTER HOURS",
            "Your best work happens when the building is empty and the build is green.",
        ),
        (
            shell >= 0.3,
            "The Terminal Whisperer",
            "SHELL FIRST",
            "You let your agents drive the terminal, and they ran a lot of commands for you.",
        ),
        (
            edit >= 0.25,
            "The Refactor Machine",
            "SHIP IT",
            "Edits everywhere. You asked for changes, not explanations.",
        ),
        (
            read >= 0.35,
            "The Archaeologist",
            "CODE READER",
            "You and your agents read a lot of code before touching any. Context first.",
        ),
        (
            len(agents) >= 4,
            "The Polyglot Pilot",
            "MULTI-AGENT",
            "You switched agents like you switch tabs: the right tool for each job.",
        ),
        (
            avg_words and avg_words <= 8,
            "The Minimalist",
            "FEW WORDS",
            "Short prompts, clear intent. Your agents learned to keep up.",
        ),
        (
            streak >= 14,
            "The Streak Keeper",
            "EVERY DAY",
            "You showed up day after day, and it compounded.",
        ),
    ]
    title, badge, summary = next(
        ((a, b, c) for ok, a, b, c in rules if ok),
        (
            "The Steady Builder",
            "BUILDER",
            "Consistent, curious, and always shipping something.",
        ),
    )

    traits: List[str] = [r.get("chronotype", "")]
    if len(agents) >= 3:
        traits.append(f"{len(agents)} agents in rotation")
    if p.get("politeness_pct", 0) >= 15:
        traits.append("Polite to machines")
    elif p.get("question_pct", 0) >= 30:
        traits.append("Asks why")
    else:
        traits.append("Straight to the point")
    if streak >= 7:
        traits.append(f"{streak}-day streak")

    hours = t.get("hours", 0)
    return {
        "headline": f"{int(round(hours)):,} hours with your AI pair."
        if hours
        else "Your year with AI agents.",
        "subheadline": f"{t.get('sessions', 0):,} sessions, {len(agents)} agents, {t.get('active_days', 0)} active days.",
        "persona": {
            "title": title,
            "badge": badge,
            "summary": summary,
            "traits": [x for x in traits if x][:4],
        },
        "callouts": {},
        "bug_story": {},
    }


def load_denylist(stats_path: Path, stats: Dict[str, Any]) -> Optional[Set[str]]:
    """Load hashed private repo names when repo codenames are active."""
    if (stats.get("privacy") or {}).get("repos") == "names":
        return None
    p = stats_path.with_name("private-denylist.json")
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        hashes = data.get("sha256_lower")
        return set(hashes) if isinstance(hashes, list) else None
    except (OSError, ValueError):
        return None


def clean(value: Any, limit: int, denylist: Optional[Set[str]] = None) -> str:
    if not isinstance(value, str):
        return ""
    v = " ".join(value.split())
    if UNSAFE.search(v):
        return ""
    if denylist:
        for tok in re.findall(r"[A-Za-z0-9_.-]{4,}", v):
            if hashlib.sha256(tok.lower().encode()).hexdigest() in denylist:
                return ""
    return v[:limit]


def sanitize(
    n: Dict[str, Any], fb: Dict[str, Any], denylist: Optional[Set[str]] = None
) -> Dict[str, Any]:
    """Keep only known fields, cap lengths, drop anything path- or secret-like; fill gaps from fallback."""
    per = n.get("persona") if isinstance(n.get("persona"), dict) else {}
    fper = fb["persona"]
    traits = (
        [clean(x, LIMITS["trait"], denylist) for x in (per.get("traits") or [])][:4]
        if isinstance(per.get("traits"), list)
        else []
    )
    callouts = n.get("callouts") if isinstance(n.get("callouts"), dict) else {}
    bug = n.get("bug_story") if isinstance(n.get("bug_story"), dict) else {}
    beats = bug.get("beats") if isinstance(bug.get("beats"), list) else []
    return {
        "headline": clean(n.get("headline"), LIMITS["headline"], denylist)
        or fb["headline"],
        "subheadline": clean(n.get("subheadline"), LIMITS["subheadline"], denylist)
        or fb["subheadline"],
        "persona": {
            "title": clean(per.get("title"), LIMITS["title"], denylist)
            or fper["title"],
            "badge": (
                clean(per.get("badge"), LIMITS["badge"], denylist) or fper["badge"]
            ).upper(),
            "summary": clean(per.get("summary"), LIMITS["summary"], denylist)
            or fper["summary"],
            "traits": [x for x in traits if x] or fper["traits"],
        },
        "callouts": {
            k: c
            for k in (
                "hours",
                "agents",
                "models",
                "repos",
                "rhythm",
                "monthly",
                "prompts",
                "biggest",
            )
            if (c := clean(callouts.get(k), LIMITS["callout"], denylist))
        },
        "bug_story": {
            "title": clean(bug.get("title"), 60, denylist),
            "beats": [
                b for b in (clean(x, LIMITS["beat"], denylist) for x in beats[:3]) if b
            ],
        },
    }


def render(stats: Dict[str, Any], narrative: Dict[str, Any]) -> str:
    html = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(
        {"stats": stats, "narrative": narrative},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # Inside <script type="application/json">: neutralize anything that could close the tag.
    payload = (
        payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    )
    title = f"AI Wrapped {stats.get('year', '')}".strip()
    return html.replace("__WRAPPED_TITLE__", title).replace("__WRAPPED_DATA__", payload)


def main() -> int:
    ap = argparse.ArgumentParser(description="Render AI Wrapped HTML")
    ap.add_argument("--stats", required=True)
    ap.add_argument(
        "--narrative",
        default=None,
        help="optional; a fixed-rule persona is used without it",
    )
    ap.add_argument(
        "--out",
        default=None,
        help="default: next to stats.json, ai-wrapped-<year>.html",
    )
    a = ap.parse_args()
    stats_path = Path(a.stats)
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    fb = fallback_narrative(stats)
    source = "fixed rules (no narrative.json)"
    narrative = fb
    if a.narrative and Path(a.narrative).exists():
        denylist = load_denylist(stats_path, stats)
        narrative = sanitize(
            json.loads(Path(a.narrative).read_text(encoding="utf-8")),
            fb,
            denylist,
        )
        source = a.narrative
    out = (
        Path(a.out)
        if a.out
        else stats_path.with_name(
            f"ai-wrapped-{str(stats.get('year', 'year')).lower().replace(' ', '-')}.html"
        )
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(stats, narrative), encoding="utf-8")
    print(f"Narrative: {source}")
    print(f"Rendered {out.resolve()} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
