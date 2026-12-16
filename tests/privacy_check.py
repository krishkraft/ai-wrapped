"""Privacy check against REAL local data: no prompt text, paths, repo names or user name in the HTML.

    python tests/privacy_check.py wrapped-output/ai-wrapped-2026.html
Exit code 0 = clean. Prints only counts, never the sensitive strings themselves.
"""

import getpass
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_sessions as cs  # noqa: E402

if len(sys.argv) < 2:
    sys.exit("usage: python tests/privacy_check.py <ai-wrapped-YYYY.html> [year]")
html = Path(sys.argv[1]).read_text(encoding="utf-8")
year = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
fails = []

# 1. Structural patterns
patterns = {
    "windows path": r"(?<![A-Za-z])[A-Za-z]:[\\/]{1,2}[A-Za-z]",
    "unix home path": r"/(?:Users|home)/[A-Za-z]",
    "file url": r"file://",
    "http url": r"https?://(?!www\.w3\.org/2000/svg)",
    "email": r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
}
for name, pat in patterns.items():
    hits = re.findall(pat, html)
    print(f"{name:<16} {len(hits)} hit(s)")
    if hits:
        fails.append(name)

# 2. Identity
for label, val in {
    "username": getpass.getuser(),
    "home folder": Path.home().name,
}.items():
    n = html.lower().count(val.lower())
    print(f"{label:<16} {n} hit(s)")
    if n:
        fails.append(label)

# 3. Real repo names and prompt text from this machine's logs
sessions = []
for key, (label, fn) in cs.SOURCES.items():
    try:
        sessions += fn()[0]
    except Exception:
        pass
repos = {cs.repo_name(s.cwd) for s in sessions} - {""}
template = (
    (ROOT / "assets" / "wrapped_template.html").read_text(encoding="utf-8").lower()
)
# Repo folders named like ordinary words that the template itself uses (e.g. "agents") cannot leak anything.
repos = {r for r in repos if len(r) >= 5 and r.lower() not in template}
leaked = [
    r
    for r in repos
    if re.search(r"(?<![A-Za-z0-9])" + re.escape(r) + r"(?![A-Za-z0-9])", html, re.I)
]
print(f"repo names       {len(leaked)} of {len(repos)} real repo names found")
if leaked:
    fails.append("repo names")

prompts = [p[1] for s in sessions for p in s.prompts if len(p[1].split()) >= 8]
random.seed(7)
sample = random.sample(prompts, min(400, len(prompts)))
grams, hit = 0, 0
for p in sample:
    words = p.split()
    for i in range(0, len(words) - 5, 7):
        g = " ".join(words[i : i + 5])
        if len(g) < 20:
            continue
        grams += 1
        hit += g in html
print(
    f"prompt text      {hit} of {grams} five-word prompt fragments (from {len(sample)} real prompts) found"
)
if hit:
    fails.append("prompt text")

titles = [s.title for s in sessions if len(s.title) >= 20]
th = sum(1 for t in titles if t in html)
print(f"session titles   {th} of {len(titles)} found")
if th:
    fails.append("titles")

print("PASS" if not fails else f"FAIL: {', '.join(fails)}")
sys.exit(1 if fails else 0)
