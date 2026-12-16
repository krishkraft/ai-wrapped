"""Stdlib tests: parsers for each log format (synthetic fixtures), privacy, and rendering.

python -m unittest discover -s tests -v
"""

import json
import argparse
import datetime as dt
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_sessions as cs  # noqa: E402
import cli_validation as cv  # noqa: E402
import render_wrapped as rw  # noqa: E402

SECRET_PROMPT = "please fix the auth error in C:\\Users\\alice\\secret-repo\\app.py, token sk-THISISSECRET1234567"
PROMPT_MARKERS = [
    "secret-repo",
    "alice",
    "sk-THISISSECRET",
    "app.py",
    "fix the auth error",
]


class CliValidationTests(unittest.TestCase):
    def test_year_accepts_supported_formats(self):
        self.assertEqual(cv.validate_year("2026"), "2026")
        self.assertEqual(cv.validate_year("last365"), "last365")
        self.assertEqual(cv.validate_year("365"), "365")
        self.assertEqual(cv.validate_year("all"), "all")

    def test_year_rejects_invalid_values(self):
        for value in ("nonsense", "1969", "10000", "0000"):
            with self.assertRaises(argparse.ArgumentTypeError):
                cv.validate_year(value)

    def test_year_accepts_supported_boundaries(self):
        self.assertEqual(cv.validate_year("1970"), "1970")
        current_year = str(dt.date.today().year)
        self.assertEqual(cv.validate_year(current_year), current_year)

    def test_sources_accept_valid_keys(self):
        self.assertEqual(
            cv.validate_sources(" copilot,opencode,copilot "), ["copilot", "opencode"]
        )

    def test_sources_reject_invalid_keys(self):
        with self.assertRaises(argparse.ArgumentTypeError) as error:
            cv.validate_sources("copilot,unknown,other")
        self.assertIn("unknown, other", str(error.exception))

    def test_duplicate_invalid_sources_keep_first_input_order(self):
        with self.assertRaises(argparse.ArgumentTypeError) as error:
            cv.validate_sources("second,first,second,third,first")
        self.assertIn("second, first, third", str(error.exception))

    def test_all_source_must_be_lowercase(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            cv.validate_sources("ALL")

    def test_cli_rejects_invalid_year_without_traceback(self):
        scripts = ROOT / "scripts"
        with tempfile.TemporaryDirectory() as directory:
            for script, output_option, output_path in (
                ("wrapped.py", "--out-dir", directory),
                ("collect_sessions.py", "--out", str(Path(directory) / "stats.json")),
            ):
                with self.subTest(script=script):
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(scripts / script),
                            "--year",
                            "not-a-year",
                            output_option,
                            output_path,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("year must be YYYY", result.stderr)
                    self.assertIn(f"1970 through {dt.date.today().year}", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_cli_rejects_mixed_invalid_sources_before_writing_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            stats = Path(directory) / "stats.json"
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "collect_sessions.py"),
                    "--sources",
                    "copilot,invalid",
                    "--out",
                    str(stats),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("invalid source(s)", result.stderr)
            self.assertFalse(stats.exists())


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def make_home(tmp: Path) -> Path:
    home = tmp / "home"
    # Claude Code
    write_jsonl(
        home / ".claude/projects/-Users-alice-secret-repo/abc.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2026-03-02T10:00:00Z",
                "cwd": "/Users/alice/secret-repo",
                "message": {"role": "user", "content": SECRET_PROMPT},
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-02T10:01:00Z",
                "message": {
                    "id": "m1",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6-20260101",
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 50,
                        "cache_read_input_tokens": 1000,
                    },
                    "content": [{"type": "tool_use", "name": "Edit"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-02T10:01:01Z",
                "message": {
                    "id": "m1",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6-20260101",
                    "usage": {"input_tokens": 100, "output_tokens": 50},
                    "content": [{"type": "tool_use", "name": "Bash"}],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-03-02T10:02:00Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "ok"}],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-03-02T10:05:00Z",
                "message": {"role": "user", "content": "still failing, same error"},
            },
            {
                "type": "user",
                "timestamp": "2026-03-02T10:09:00Z",
                "message": {"role": "user", "content": "the build error is back again"},
            },
            {
                "type": "user",
                "timestamp": "2026-03-02T10:12:00Z",
                "message": {"role": "user", "content": "works now, thanks"},
            },
        ],
    )
    # Codex CLI
    write_jsonl(
        home / ".codex/sessions/2026/04/01/rollout-x.jsonl",
        [
            {
                "timestamp": "2026-04-01T09:00:00Z",
                "type": "session_meta",
                "payload": {"cwd": "/home/alice/codex-proj"},
            },
            {
                "timestamp": "2026-04-01T09:00:01Z",
                "type": "turn_context",
                "payload": {"model": "gpt-5.6-codex"},
            },
            {
                "timestamp": "2026-04-01T09:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<environment_context>x</environment_context>",
                        }
                    ],
                },
            },
            {
                "timestamp": "2026-04-01T09:00:03Z",
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": "Why is this test flaky?",
                },
            },
            {
                "timestamp": "2026-04-01T09:00:09Z",
                "type": "response_item",
                "payload": {"type": "function_call", "name": "shell"},
            },
            {
                "timestamp": "2026-04-01T09:00:10Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Because."}],
                },
            },
            {
                "timestamp": "2026-04-01T09:00:11Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 900,
                            "cached_input_tokens": 600,
                            "output_tokens": 40,
                        }
                    },
                },
            },
        ],
    )
    # Gemini CLI
    chat = home / ".gemini/tmp/abcd/chats/session-2026-05-01.json"
    chat.parent.mkdir(parents=True, exist_ok=True)
    chat.write_text(
        json.dumps(
            {
                "sessionId": "g1",
                "projectPath": "/home/alice/gem",
                "messages": [
                    {
                        "type": "user",
                        "timestamp": "2026-05-01T20:00:00Z",
                        "content": "add a dark mode",
                    },
                    {
                        "type": "gemini",
                        "timestamp": "2026-05-01T20:00:30Z",
                        "model": "gemini-3-pro-preview",
                        "content": "ok",
                        "tokens": {
                            "input": 500,
                            "output": 80,
                            "cached": 100,
                            "thoughts": 20,
                        },
                        "toolCalls": [{"name": "replace"}, {"name": "read_file"}],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return home


class CollectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.home = make_home(cls.tmp)
        cs.set_home(str(cls.home))

    def test_claude_code(self):
        ss, _ = cs.collect_claude_code()
        self.assertEqual(len(ss), 1)
        s = ss[0]
        self.assertEqual(len(s.prompts), 4)  # tool_result is not a prompt
        self.assertEqual(s.tok_in, 100)  # duplicate message id counted once
        self.assertEqual(s.models.most_common(1)[0][0], "Claude Sonnet 4.6")
        self.assertEqual(s.tools["edit"], 1)
        self.assertEqual(s.tools["shell"], 1)

    def test_codex(self):
        ss, _ = cs.collect_codex()
        self.assertEqual(len(ss), 1)
        s = ss[0]
        self.assertEqual([p[1] for p in s.prompts], ["Why is this test flaky?"])
        self.assertEqual((s.tok_in, s.tok_cache_read, s.tok_out), (300, 600, 40))
        self.assertEqual(s.tools["shell"], 1)
        self.assertTrue(s.models)

    def test_gemini(self):
        ss, _ = cs.collect_gemini_cli()
        self.assertEqual(len(ss), 1)
        s = ss[0]
        self.assertEqual(s.models.most_common(1)[0][0], "Gemini 3 Pro")
        self.assertEqual(s.tools["edit"], 1)
        self.assertEqual(s.tok_out, 80)

    def test_models(self):
        for raw, want in [
            ("claude-opus-5-xhigh", "Claude Opus 5"),
            ("Claude Opus 5 (xhigh)", "Claude Opus 5"),
            ("copilot/claude-sonnet-4.6", "Claude Sonnet 4.6"),
            ("claude-3-5-sonnet-20241022", "Claude Sonnet 3.5"),
            ("gpt-5.6-luna-medium", "GPT-5.6 Luna"),
            ("gemini-2.5-flash", "Gemini 2.5 Flash"),
        ]:
            self.assertEqual(cs.normalize_model(raw), want, raw)

    def test_stats_are_aggregates_only(self):
        sessions = []
        for fn in (cs.collect_claude_code, cs.collect_codex, cs.collect_gemini_cli):
            sessions += fn()[0]
        st = cs.compute_stats(sessions, 2026, False, False, {})
        blob = json.dumps(st)
        for m in PROMPT_MARKERS + ["codex-proj", "/home/", "Users"]:
            self.assertNotIn(m, blob, m)
        self.assertEqual(st["totals"]["sessions"], 3)
        self.assertTrue(all(r["name"].startswith("Project ") for r in st["repos"]))
        self.assertIsNotNone(st["bug_story"])

    def test_include_repos_opt_in(self):
        st = cs.compute_stats(cs.collect_claude_code()[0], 2026, True, False, {})
        self.assertIn("secret-repo", [r["name"] for r in st["repos"]])


class RenderTests(unittest.TestCase):
    def test_fallback_and_sanitize(self):
        st = cs.build_demo(2026)
        fb = rw.fallback_narrative(st)
        self.assertTrue(fb["persona"]["title"])
        n = rw.sanitize(
            {
                "headline": "Look at C:\\Users\\bob\\x",
                "persona": {"title": "Ok </script><b>", "traits": ["a", 3]},
                "callouts": {"hours": "see https://evil.example"},
            },
            fb,
        )
        self.assertEqual(n["headline"], fb["headline"])
        self.assertNotIn("hours", n["callouts"])
        html = rw.render(st, n)
        self.assertNotIn("</script><b>", html)
        self.assertNotIn("__WRAPPED_", html)

    def test_denylist_drops_private_repo_names(self):
        import hashlib

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            st = cs.build_demo(2026)
            stats_path = dp / "stats.json"
            stats_path.write_text(json.dumps(st), encoding="utf-8")
            deny = [hashlib.sha256(b"secret-repo").hexdigest()]
            (dp / "private-denylist.json").write_text(
                json.dumps({"sha256_lower": deny}), encoding="utf-8"
            )
            denylist = rw.load_denylist(stats_path, st)
            fb = rw.fallback_narrative(st)
            n = rw.sanitize(
                {
                    "headline": "Worked mostly on Secret-Repo this year",
                    "callouts": {"repos": "Secret-Repo had 40 hours"},
                },
                fb,
                denylist,
            )
            self.assertEqual(n["headline"], fb["headline"])
            self.assertNotIn("repos", n["callouts"])

    def test_template_script_syntax_and_demo_import_reset(self):
        import re
        import shutil

        tpl = (ROOT / "assets" / "wrapped_template.html").read_text(encoding="utf-8")
        self.assertIn("default-src 'none'", tpl)
        self.assertIn("blankStatsFrom", tpl)
        self.assertIn("POSTER_THEMES", tpl)
        self.assertIn("sharePoster", tpl)
        scripts = re.findall(r"<script>([\s\S]*?)</script>", tpl)
        self.assertTrue(scripts)
        node = shutil.which("node")
        if node:
            with tempfile.TemporaryDirectory() as d:
                js_path = Path(d) / "deck.js"
                js_path.write_text(scripts[-1], encoding="utf-8")
                res = subprocess.run(
                    [node, "--check", str(js_path)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_browser_demo_import_resets_stats_and_computes_metrics(self):
        import re
        import shutil

        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        tpl = (ROOT / "assets" / "wrapped_template.html").read_text(encoding="utf-8")
        script = re.findall(r"<script>([\s\S]*?)</script>", tpl)[-1]
        start = script.index("function parseExport(")
        end = script.index("async function handleFiles(")
        fn_code = script[start:end]
        demo_json = json.dumps(cs.build_demo(2026))
        probe = f"""
const vm = require('vm');
const fs = require('fs');
const fnCode = fs.readFileSync(process.argv[2], 'utf8');
const runner = `
let S = {demo_json};
` + fnCode + `
const chatgpt = [{{
  mapping: {{
    n1: {{ message: {{ create_time: Date.parse('2025-06-15T14:00:00Z')/1000, author: {{ role: 'user' }}, content: {{ parts: ['please explain how async works?'] }} }} }},
    n2: {{ message: {{ create_time: Date.parse('2025-06-15T14:12:00Z')/1000, author: {{ role: 'assistant' }}, metadata: {{ model_slug: 'gpt-4o' }}, content: {{ parts: ['Here is how it works.'] }} }} }}
  }}
}}];
const gemini = [{{ header: 'Gemini Apps', time: '2025-06-16T22:30:00Z', title: 'Prompted fix my bug' }}];
const parsed = [...parseExport(chatgpt), ...parseExport(gemini)];
S = blankStatsFrom(S, 2025);
const added = mergeSessions(parsed);
JSON.stringify({{
  added,
  is_demo: S.is_demo,
  year: S.year,
  sessions: S.totals.sessions,
  median_words: S.prompt_style.median_words,
  openers: S.prompt_style.top_openers.map(o => o.word),
  biggest: S.biggest_session && S.biggest_session.minutes,
  busiest: S.totals.busiest_day && S.totals.busiest_day.date,
}});
`;
console.log(vm.runInNewContext(runner));
"""
        with tempfile.TemporaryDirectory() as d:
            js_file = Path(d) / "fn.js"
            test_file = Path(d) / "probe.js"
            js_file.write_text(fn_code, encoding="utf-8")
            test_file.write_text(probe, encoding="utf-8")
            res = subprocess.run(
                [node, str(test_file), str(js_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["added"], 2)
            self.assertFalse(data["is_demo"])
            self.assertEqual(data["year"], 2025)
            self.assertEqual(data["sessions"], 2)
            self.assertGreater(data["median_words"], 0)
            self.assertIn("please", data["openers"])
            self.assertEqual(data["biggest"], 12)
            self.assertEqual(data["busiest"], "2025-06-15")

    def test_docs_web_page_exists_and_uses_demo(self):
        web = ROOT / "docs" / "index.html"
        self.assertTrue(web.exists())
        text = web.read_text(encoding="utf-8")
        self.assertIn('"is_demo":true', text)
        self.assertIn("https://github.com/krishkraft/ai-wrapped", text)
        self.assertIn('id="ghLink"', text)
        self.assertNotIn("__WRAPPED_", text)

    def test_cli_no_agent_no_narrative(self):
        with tempfile.TemporaryDirectory() as d:
            out = (
                subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "scripts/wrapped.py"),
                        "--demo",
                        "--out-dir",
                        d,
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                .stdout.strip()
                .splitlines()
            )
            html = Path(out[-1])
            self.assertTrue(html.exists())
            self.assertIn("fixed rules", "\n".join(out))


if __name__ == "__main__":
    unittest.main()
