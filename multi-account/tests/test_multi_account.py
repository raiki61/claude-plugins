"""複数アカウントの部品（multi_account.py）の約束: 設定の読み方・選ぶ順・gh の鍵を子の環境にだけ渡すこと・境目（docs/design.md の 3）。"""
import ast
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PART = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PART))
import multi_account as ma  # noqa: E402

NOW = 1_800_000_000
SECRET = "gho_not-a-real-token-0123"


def snap(five=None, seven=None, at=NOW):
    def w(used, resets):
        return None if used is None else {"used_percentage": used, "resets_at": resets, "updated_at": at}
    return {"five_hour": w(*five) if five else None, "seven_day": w(*seven) if seven else None}


class Settings(unittest.TestCase):
    def test_defaults_and_expansion(self):
        s, problems = ma.parse_settings({"accounts": [{"name": "a", "command": "claude", "config_dir": "~/a"}]})
        self.assertEqual(problems, [])
        self.assertEqual(s.limit_percent, ma.DEFAULT_LIMIT)
        self.assertEqual(s.limits_dir, os.path.expanduser(ma.DEFAULT_LIMITS_DIR))
        self.assertEqual(s.accounts, (ma.Account("a", "claude", os.path.expanduser("~/a")),))

    def test_problems_are_collected(self):
        _, problems = ma.parse_settings({"limit_percent": "x", "accounts": [
            {"name": "a", "command": "c"}, {"name": "a", "command": "c"}, "bad", {"name": "b", "command": "c", "hours": "9-17"}]})
        self.assertEqual(problems[0], "limit_percent が整数で無い")
        self.assertIn("accounts[1]: name の a が accounts[0] と重なる", problems)
        self.assertIn("accounts[2] が表で無い", problems)
        self.assertTrue(any(p.startswith("accounts[3]: hours が") for p in problems), problems)

    def test_problem_texts(self):
        # 問題の文は設定を直す人が読み、works-dispatch の設定の誤りの文にもそのまま載る
        _, problems = ma.parse_settings({
            "limit_percent": True, "limits_dir": 1, "move_early_percent": 1.5, "move_early_reset_hours": -1,
            "hours_margin_minutes": "x", "accounts": [{"name": "", "command": 1, "config_dir": 1, "keychain_service": 1,
                                                      "token_file": "", "limits": "no", "named_only": 1, "max_open": 0}]})
        self.assertEqual(problems, [
            "limit_percent が整数で無い", "limits_dir が文字列で無い", "move_early_percent が整数で無い",
            "move_early_reset_hours が 0 以上の数で無い", "hours_margin_minutes が 0 以上の数で無い",
            "accounts[0]: name が文字列で無い", "accounts[0]: command が文字列で無い", "accounts[0]: config_dir が文字列で無い",
            "accounts[0]: keychain_service が文字列で無い", "accounts[0]: token_file が空でない文字列で無い",
            "accounts[0]: limits が true か false で無い", "accounts[0]: named_only が true か false で無い",
            "accounts[0]: max_open が 1 以上の整数で無い"])

    def test_other_keys_are_ignored(self):
        _, problems = ma.parse_settings({"repos": [{"repo": "x/y"}], "anything": 1})
        self.assertEqual(problems, [])

    def test_hours(self):
        self.assertEqual(ma.parse_hours("08:00-16:00 UTC"), ma.Hours(480, 480, "UTC", "08:00-16:00 UTC"))
        self.assertEqual(ma.parse_hours("22:00-02:00 UTC").length, 240)
        self.assertIsInstance(ma.parse_hours("08:00-16:00 JST"), str)
        self.assertIsInstance(ma.parse_hours("08:00-16:00"), str)

    def test_config_env_only_sets_when_given(self):
        base = {"CLAUDE_CONFIG_DIR": "/parent", "X": "1"}
        self.assertEqual(ma.config_env(base, "/acct")["CLAUDE_CONFIG_DIR"], "/acct")
        self.assertEqual(ma.config_env(base, None), base)
        self.assertEqual(base["CLAUDE_CONFIG_DIR"], "/parent")   # 元の環境は変えない


class Rank(unittest.TestCase):
    def test_over_limit_is_not_eligible(self):
        accts = [ma.Account("a", "c"), ma.Account("b", "c")]
        rows = ma.rank(accts, {"a": snap((96, NOW + 3600), (10, NOW + 86400)), "b": snap((10, NOW + 3600), (10, NOW + 86400))}, 95, NOW)
        self.assertEqual([r["name"] for r in rows], ["b", "a"])
        self.assertFalse(rows[1]["eligible"])
        self.assertEqual(rows[1]["eligible_at"], NOW + 3600)

    def test_earlier_week_reset_comes_first(self):
        accts = [ma.Account("late", "c"), ma.Account("soon", "c")]
        rows = ma.rank(accts, {"late": snap((0, None), (10, NOW + 6 * 86400)), "soon": snap((0, None), (80, NOW + 86400))}, 95, NOW)
        self.assertEqual(rows[0]["name"], "soon")

    def test_unknown_goes_last_and_stale_is_unknown(self):
        accts = [ma.Account("old", "c"), ma.Account("none", "c"), ma.Account("ok", "c")]
        old = snap((10, NOW + 3600), (10, NOW + 86400), at=NOW - (ma.TRUST_HOURS + 1) * 3600)
        rows = ma.rank(accts, {"old": old, "ok": snap((10, NOW + 3600), (10, NOW + 86400))}, 95, NOW)
        self.assertEqual(rows[0]["name"], "ok")
        self.assertTrue(next(r for r in rows if r["name"] == "old")["stale"])
        self.assertFalse(any(r["known"] for r in rows if r["name"] != "ok"))

    def test_named_only_and_hours(self):
        closed = ma.parse_hours("00:00-00:01 UTC")
        accts = [ma.Account("n", "c", named_only=True), ma.Account("h", "c", hours=closed)]
        rows = ma.rank(accts, {}, 95, NOW + 3600)
        self.assertFalse(any(r["eligible"] for r in rows))
        self.assertTrue(ma.named(rows, "n")[0]["eligible"])
        self.assertTrue(next(r for r in rows if r["name"] == "h")["shut"])

    def test_why_reads(self):
        rows = ma.rank([ma.Account("a", "c")], {"a": snap((20, NOW + 3600), (30, NOW + 86400))}, 95, NOW)
        self.assertIn("5 時間 20%・週 30%", ma.why(rows[0], NOW))

    def test_read_usage(self):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "a.json").write_text(json.dumps(snap((1, None), (2, None))), encoding="utf-8")
            pathlib.Path(d, "b.json").write_text("not json", encoding="utf-8")
            got = ma.read_usage(d, ["a", "b", "c"])
        self.assertEqual(got["a"]["five_hour"]["used_percentage"], 1)
        self.assertIsNone(got["b"])
        self.assertIsNone(got["c"])


class Gh(unittest.TestCase):
    def test_owner_of(self):
        self.assertEqual(ma.owner_of("octo/repo"), "octo")
        self.assertEqual(ma.owner_of("https://github.com/octo/repo.git"), "octo")
        self.assertEqual(ma.owner_of("git@github.com:octo/repo.git"), "octo")
        self.assertIsNone(ma.owner_of("nope"))

    def test_owners_table(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "owners")
            p.write_text("# owner account\nOcto  alice  # note\n\nother bob\n", encoding="utf-8")
            table = ma.read_owners(str(p))
            self.assertEqual(ma.user_for("octo", table), "alice")
            self.assertIsNone(ma.user_for("nobody", table))
            self.assertEqual(ma.read_owners(str(pathlib.Path(d, "missing"))), {})

    def test_gh_env_puts_token_in_copy_only(self):
        base = {"A": "1"}
        got = ma.gh_env("alice", base, lambda argv, env=None: subprocess.CompletedProcess(argv, 0, SECRET + "\n", ""))
        self.assertEqual(got["GH_TOKEN"], SECRET)
        self.assertNotIn("GH_TOKEN", base)

    def test_gh_env_failure_has_no_token(self):
        with self.assertRaises(ma.TokenError) as e:
            ma.gh_env("alice", {}, lambda argv, env=None: subprocess.CompletedProcess(argv, 1, "", "not logged in"))
        self.assertIn("alice", str(e.exception))

    def test_gh_exec_passes_token_to_child_and_never_prints_it(self):
        fake = lambda argv, env=None: subprocess.CompletedProcess(argv, 0, SECRET + "\n", "")  # noqa: E731
        probe = ("import os, sys; sys.exit(0 if os.environ.get('GH_TOKEN') == %r and 'GITHUB_TOKEN' not in os.environ else 3)"
                 % SECRET)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ma, "_run", fake), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ma.main(["gh-exec", "--user", "alice", "--", sys.executable, "-c", probe], env={**os.environ, "GITHUB_TOKEN": "old"})
        self.assertEqual(rc, 0)
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())

    def test_gh_exec_stops_when_owners_file_is_missing(self):
        # 対応表のパスの書き違いで、黙って gh の今のアカウントのまま走らせない
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(err):
            rc = ma.main(["gh-exec", "--owner", "acme", "--owners", os.path.join(d, "no-such-file"),
                          "--", sys.executable, "-c", "pass"], env=dict(os.environ))
        self.assertEqual(rc, 2)
        self.assertIn("no-such-file", err.getvalue())


class Cli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = pathlib.Path(self.dir.name)
        (d / "limits").mkdir()
        (d / "limits" / "full.json").write_text(json.dumps(snap((99, NOW + 3600), (10, NOW + 86400))), encoding="utf-8")
        self.cfg = d / "accounts.toml"
        self.cfg.write_text(
            'limits_dir = "%s"\n[[accounts]]\nname = "full"\ncommand = "claude"\nconfig_dir = "%s"\n'
            '[[accounts]]\nname = "free"\ncommand = "claude"\nconfig_dir = "%s"\n'
            % tuple(str(x).replace("\\", "/") for x in (d / "limits", d / "full", d / "free")), encoding="utf-8")
        self.d = d

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ma.main(["--config", str(self.cfg), *argv], env=dict(os.environ))
        return rc, out.getvalue(), err.getvalue()

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_pick_skips_full_account(self):
        rc, out, _ = self.run_main("pick", "--json", "--now", str(NOW))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["pick"]["name"], "free")

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_exec_sets_config_dir(self):
        want = str(self.d / "free").replace("\\", "/")
        probe = "import os, sys; sys.exit(0 if os.environ['CLAUDE_CONFIG_DIR'].replace(chr(92), '/') == %r else 3)" % want
        rc, _, _ = self.run_main("exec", "--now", str(NOW), "--", sys.executable, "-c", probe)
        self.assertEqual(rc, 0)

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_exec_unknown_account(self):
        rc, _, err = self.run_main("exec", "--account", "nope", "--", sys.executable, "-c", "pass")
        self.assertEqual(rc, 2)
        self.assertIn("nope", err)


class Boundary(unittest.TestCase):
    """境目（docs/design.md の 3）: 標準ライブラリだけ・3.9 で読める・使う側の言葉と手元の値を持たない。"""

    def setUp(self):
        self.text = (PART / "multi_account.py").read_text(encoding="utf-8")

    def test_reads_on_python_3_9(self):
        ast.parse(self.text, feature_version=(3, 9))

    def test_stdlib_only(self):
        mods = set()
        for n in ast.walk(ast.parse(self.text)):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add((n.module or "").split(".")[0])
        self.assertTrue(mods, "import が 1 つも拾えない（検査が空振りしている）")
        if hasattr(sys, "stdlib_module_names"):
            self.assertEqual(mods - set(sys.stdlib_module_names), set())

    def test_no_user_side_words(self):
        for word in ("works-dispatch", "dispatch", "herdr", "部署", "会社の形", "arsenal", "/home/", "/Users/"):
            self.assertNotIn(word, self.text, word)


if __name__ == "__main__":
    unittest.main()
