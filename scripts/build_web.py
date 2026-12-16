#!/usr/bin/env python3
"""Build the zero-install static web page at docs/index.html from demo data."""

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_sessions as cs  # noqa: E402
import render_wrapped as rw  # noqa: E402


def main() -> int:
    stats = cs.build_demo(dt.date.today().year)
    stats["repo_url"] = "https://github.com/krishkraft/ai-wrapped"
    narrative = rw.fallback_narrative(stats)
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rw.render(stats, narrative), encoding="utf-8")
    print(f"Built {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
