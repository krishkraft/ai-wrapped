#!/usr/bin/env python3
"""AI Wrapped: one command. Collect local agent logs, then render the HTML deck.

    python scripts/wrapped.py                 # this year, every source found on this machine
    python scripts/wrapped.py --demo          # sample data
    python scripts/wrapped.py --render-only   # re-render after writing wrapped-output/narrative.json

Output lands in wrapped-output/ at the repo root (gitignored). The last line printed is the
absolute path of the HTML file.
"""

import sys

if sys.version_info < (3, 9):
    sys.stderr.write(
        "ai-wrapped needs Python 3.9 or newer; this is Python %d.%d.\n"
        "Install a newer Python (python.org, winget install Python.Python.3.12, or brew install python) "
        "and run again.\n" % sys.version_info[:2]
    )
    sys.exit(2)

import argparse  # noqa: E402
import subprocess  # noqa: E402
import webbrowser  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
from cli_validation import validate_sources, validate_year  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Collect + render AI Wrapped in one step")
    ap.add_argument(
        "--year",
        default=None,
        type=validate_year,
        help="YYYY (default: this year), last365, 365, or all",
    )
    ap.add_argument(
        "--out-dir",
        default=str(ROOT / "wrapped-output"),
        help="default: <repo>/wrapped-output (gitignored)",
    )
    ap.add_argument("--demo", action="store_true", help="sample data, no logs read")
    ap.add_argument(
        "--exports",
        action="append",
        default=[],
        help="ChatGPT / Claude.ai export file, zip or folder",
    )
    ap.add_argument("--sources", default="all", type=validate_sources)
    ap.add_argument(
        "--include-repos",
        action="store_true",
        help="show real repo names (default: codenames)",
    )
    ap.add_argument(
        "--include-titles",
        action="store_true",
        help="include session titles (default: off)",
    )
    ap.add_argument(
        "--narrative",
        default=None,
        help="narrative.json (default: <out-dir>/narrative.json if it exists)",
    )
    ap.add_argument(
        "--no-narrative",
        action="store_true",
        help="ignore narrative.json; use the fixed-rule persona",
    )
    ap.add_argument(
        "--render-only",
        action="store_true",
        help="skip collection; reuse <out-dir>/stats.json",
    )
    ap.add_argument(
        "--open", action="store_true", help="open the result in the default browser"
    )
    a = ap.parse_args()

    out_dir = Path(a.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stats = out_dir / "stats.json"

    if not a.render_only:
        cmd = [
            sys.executable,
            str(SCRIPTS / "collect_sessions.py"),
            "--out",
            str(stats),
            "--sources",
            ",".join(a.sources),
        ]
        if a.year:
            cmd += ["--year", a.year]
        if a.demo:
            cmd.append("--demo")
        for e in a.exports:
            cmd += ["--exports", e]
        if a.include_repos:
            cmd.append("--include-repos")
        if a.include_titles:
            cmd.append("--include-titles")
        if subprocess.call(cmd) != 0:
            return 1
    elif not stats.exists():
        sys.stderr.write("No %s yet. Run without --render-only first.\n" % stats)
        return 1

    narrative = (
        None
        if a.no_narrative
        else (Path(a.narrative) if a.narrative else out_dir / "narrative.json")
    )
    cmd = [sys.executable, str(SCRIPTS / "render_wrapped.py"), "--stats", str(stats)]
    if narrative and narrative.exists():
        cmd += ["--narrative", str(narrative)]
    year = (
        __import__("json").loads(stats.read_text(encoding="utf-8")).get("year", "year")
    )
    html = out_dir / ("ai-wrapped-%s.html" % str(year).lower().replace(" ", "-"))
    cmd += ["--out", str(html)]
    if subprocess.call(cmd) != 0:
        return 1
    if a.open:
        try:
            opened = webbrowser.open(html.as_uri())
        except OSError:
            opened = False
        if not opened:
            print(
                "Could not open a browser. No server is required; double-click the HTML file:"
            )
    print(str(html))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
