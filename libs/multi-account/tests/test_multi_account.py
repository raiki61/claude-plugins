"""複数アカウントの部品（コマンド multi_account.py とライブラリ multi_account_lib/）の約束: 設定の読み方・選ぶ順・gh の鍵を子の環境にだけ渡すこと・境目（docs/design.md の 3）。"""

from __future__ import annotations
import ast
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import typing
import unittest
from unittest import mock

PART = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PART))
import multi_account as ma  # noqa: E402
from multi_account_lib import gh, ranking, settings, usage  # noqa: E402

if typing.TYPE_CHECKING:
    from multi_account_lib.usage import Snapshot, SnapshotWindow

NOW = 1_800_000_000
SECRET = "gho_not-a-real-token-0123"


Reading = tuple["float | None", "float | None"]   # 控えの枠 1 つの (使用率, 切り替わりの時刻)。使用率が None なら枠が null


def hours(text: str) -> settings.Hours:
    """読めるはずの、使える時間帯の字。"""
    got = settings.parse_hours(text)
    assert isinstance(got, settings.Hours), got
    return got


def snap(five: Reading | None = None, seven: Reading | None = None, at: float = NOW) -> Snapshot:
    def w(used: float | None, resets: float | None) -> SnapshotWindow | None:
        return None if used is None else {"used_percentage": used, "resets_at": resets, "updated_at": at}
    return {"five_hour": w(*five) if five else None, "seven_day": w(*seven) if seven else None}


class Settings(unittest.TestCase):
    def test_defaults_and_expansion(self) -> None:
        s, problems = settings.parse_settings({"accounts": [{"name": "a", "command": "claude", "config_dir": "~/a"}]})
        self.assertEqual(problems, [])
        self.assertEqual(s.limit_percent, settings.DEFAULT_LIMIT)
        self.assertEqual(s.limits_dir, os.path.expanduser(settings.DEFAULT_LIMITS_DIR))
        self.assertEqual(s.accounts, (settings.Account("a", "claude", os.path.expanduser("~/a")),))

    def test_problems_are_collected(self) -> None:
        _, problems = settings.parse_settings({"limit_percent": "x", "accounts": [
            {"name": "a", "command": "c"}, {"name": "a", "command": "c"}, "bad", {"name": "b", "command": "c", "hours": "9-17"}]})
        self.assertEqual(problems[0], "limit_percent が整数で無い")
        self.assertIn("accounts[1]: name の a が accounts[0] と重なる", problems)
        self.assertIn("accounts[2] が表で無い", problems)
        self.assertTrue(any(p.startswith("accounts[3]: hours が") for p in problems), problems)

    def test_problem_texts(self) -> None:
        # 問題の文は設定を直す人が読み、works-dispatch の設定の誤りの文にもそのまま載る
        _, problems = settings.parse_settings({
            "limit_percent": True, "limits_dir": 1, "move_early_percent": 1.5, "move_early_reset_hours": -1,
            "hours_margin_minutes": "x", "accounts": [{"name": "", "command": 1, "config_dir": 1, "limits": "no", "named_only": 1}]})
        self.assertEqual(problems, [
            "limit_percent が整数で無い", "limits_dir が文字列で無い", "move_early_percent が整数で無い",
            "move_early_reset_hours が 0 以上の数で無い", "hours_margin_minutes が 0 以上の数で無い",
            "accounts[0]: name が文字列で無い", "accounts[0]: command が文字列で無い", "accounts[0]: config_dir が文字列で無い",
            "accounts[0]: limits が true か false で無い", "accounts[0]: named_only が true か false で無い"])

    def test_a_value_that_is_not_an_array_of_tables_is_one_problem(self) -> None:
        # 数・字・表 1 つ（[accounts] と書いた形）・真偽。字や表を 1 字・1 鍵ずつの要素として読まない
        for bad in (1, 0, "abc", "", {"name": "a", "command": "c"}, True):
            with self.subTest(bad=bad):
                s, problems = settings.parse_settings({"accounts": bad})
                self.assertEqual((s.accounts, problems), ((), ["accounts が表の並び（[[accounts]]）で無い"]))

    def test_tables_keep_their_place_and_line_up_with_the_accounts(self) -> None:
        # 使う側は同じ並びから自分の鍵も読む（works-dispatch の max_open など）。飛ばした要素が在っても組がずれない
        raw = {"accounts": [{"name": "a", "command": "c"}, "bad", {"name": "b", "command": "c"}]}
        tables, problems = settings.tables_of(raw, "accounts")
        self.assertEqual([where for where, _ in tables], ["accounts[0]", "accounts[2]"])
        self.assertEqual(problems, ["accounts[1] が表で無い"])
        self.assertEqual([t["name"] for _, t in tables], [a.name for a in settings.parse_settings(raw)[0].accounts])
        self.assertEqual(settings.tables_of({}, "accounts"), ([], []))

    def test_other_keys_are_ignored(self) -> None:
        # 使う側の鍵（表の外も、アカウントの表の中も）は見ない。アカウントの表の中の鍵は、使う側が自分で読む
        s, problems = settings.parse_settings({"repos": [{"repo": "x/y"}], "anything": 1,
                                         "accounts": [{"name": "a", "command": "c", "max_open": 0, "plan": 20}]})
        self.assertEqual(problems, [])
        self.assertEqual(s.accounts, (settings.Account("a", "c"),))

    def test_hours(self) -> None:
        self.assertEqual(settings.parse_hours("08:00-16:00 UTC"), settings.Hours(480, 480, "UTC", "08:00-16:00 UTC"))
        self.assertEqual(hours("22:00-02:00 UTC").length, 240)
        self.assertIsInstance(settings.parse_hours("08:00-16:00 JST"), str)
        self.assertIsInstance(settings.parse_hours("08:00-16:00"), str)

    def test_config_env_only_sets_when_given(self) -> None:
        base = {"CLAUDE_CONFIG_DIR": "/parent", "X": "1"}
        self.assertEqual(ma.config_env(base, "/acct")["CLAUDE_CONFIG_DIR"], "/acct")
        self.assertEqual(ma.config_env(base, None), base)
        self.assertEqual(base["CLAUDE_CONFIG_DIR"], "/parent")   # 元の環境は変えない


class Rank(unittest.TestCase):
    def test_over_limit_is_not_eligible(self) -> None:
        accts = [settings.Account("a", "c"), settings.Account("b", "c")]
        rows = ranking.rank(accts, {"a": snap((96, NOW + 3600), (10, NOW + 86400)), "b": snap((10, NOW + 3600), (10, NOW + 86400))}, ranking.Rules(95), NOW)
        self.assertEqual([r["name"] for r in rows], ["b", "a"])
        self.assertFalse(rows[1]["eligible"])
        self.assertEqual(rows[1]["eligible_at"], NOW + 3600)

    def test_earlier_week_reset_comes_first(self) -> None:
        accts = [settings.Account("late", "c"), settings.Account("soon", "c")]
        rows = ranking.rank(accts, {"late": snap((0, None), (10, NOW + 6 * 86400)), "soon": snap((0, None), (80, NOW + 86400))}, ranking.Rules(95), NOW)
        self.assertEqual(rows[0]["name"], "soon")

    def test_unknown_goes_last_and_stale_is_unknown(self) -> None:
        accts = [settings.Account("old", "c"), settings.Account("none", "c"), settings.Account("ok", "c")]
        old = snap((10, NOW + 3600), (10, NOW + 86400), at=NOW - (usage.TRUST_HOURS + 1) * 3600)
        rows = ranking.rank(accts, {"old": old, "ok": snap((10, NOW + 3600), (10, NOW + 86400))}, ranking.Rules(95), NOW)
        self.assertEqual(rows[0]["name"], "ok")
        self.assertTrue(next(r for r in rows if r["name"] == "old")["stale"])
        self.assertFalse(any(r["known"] for r in rows if r["name"] != "ok"))

    def test_named_only_and_hours(self) -> None:
        closed = hours("00:00-00:01 UTC")
        accts = [settings.Account("n", "c", named_only=True), settings.Account("h", "c", hours=closed)]
        rows = ranking.rank(accts, {}, ranking.Rules(95), NOW + 3600)
        self.assertFalse(any(r["eligible"] for r in rows))
        self.assertTrue(ranking.named(rows, "n")[0]["eligible"])
        self.assertTrue(next(r for r in rows if r["name"] == "h")["shut"])

    def test_why_reads(self) -> None:
        rows = ranking.rank([settings.Account("a", "c")], {"a": snap((20, NOW + 3600), (30, NOW + 86400))}, ranking.Rules(95), NOW)
        self.assertIn("5 時間 20%・週 30%", ranking.why(rows[0], NOW))

    def test_read_usage(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "a.json").write_text(json.dumps(snap((1, None), (2, None))), encoding="utf-8")
            pathlib.Path(d, "b.json").write_text("not json", encoding="utf-8")
            got = usage.read_usage(d, ["a", "b", "c"])
        self.assertEqual(got["a"], snap((1, None), (2, None)))
        self.assertIsNone(got["b"])
        self.assertIsNone(got["c"])


class Gh(unittest.TestCase):
    def test_owner_of(self) -> None:
        self.assertEqual(gh.owner_of("octo/repo"), "octo")
        self.assertEqual(gh.owner_of("https://github.com/octo/repo.git"), "octo")
        self.assertEqual(gh.owner_of("git@github.com:octo/repo.git"), "octo")
        self.assertIsNone(gh.owner_of("nope"))

    def test_owners_table(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "owners")
            p.write_text("# owner account\nOcto  alice  # note\n\nother bob\n", encoding="utf-8")
            table = gh.read_owners(str(p))
            self.assertEqual(gh.user_for("octo", table), "alice")
            self.assertIsNone(gh.user_for("nobody", table))
            self.assertEqual(gh.read_owners(str(pathlib.Path(d, "missing"))), {})

    def test_gh_env_puts_token_in_copy_only(self) -> None:
        base = {"A": "1"}
        got = gh.gh_env("alice", base, lambda argv, env=None: subprocess.CompletedProcess(argv, 0, SECRET + "\n", ""))
        self.assertEqual(got["GH_TOKEN"], SECRET)
        self.assertNotIn("GH_TOKEN", base)

    def test_gh_env_failure_has_no_token(self) -> None:
        with self.assertRaises(gh.TokenError) as e:
            gh.gh_env("alice", {}, lambda argv, env=None: subprocess.CompletedProcess(argv, 1, "", "not logged in"))
        self.assertIn("alice", str(e.exception))

    def test_gh_exec_passes_token_to_child_and_never_prints_it(self) -> None:
        fake = lambda argv, env=None: subprocess.CompletedProcess(argv, 0, SECRET + "\n", "")  # noqa: E731
        probe = ("import os, sys; sys.exit(0 if os.environ.get('GH_TOKEN') == %r and 'GITHUB_TOKEN' not in os.environ else 3)"
                 % SECRET)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(gh, "_run", fake), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ma.main(["gh-exec", "--user", "alice", "--", sys.executable, "-c", probe], env={**os.environ, "GITHUB_TOKEN": "old"})
        self.assertEqual(rc, 0)
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())

    def test_gh_exec_stops_when_owners_file_is_missing(self) -> None:
        # 対応表のパスの書き違いで、黙って gh の今のアカウントのまま走らせない
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(err):
            rc = ma.main(["gh-exec", "--owner", "acme", "--owners", os.path.join(d, "no-such-file"),
                          "--", sys.executable, "-c", "pass"], env=dict(os.environ))
        self.assertEqual(rc, 2)
        self.assertIn("no-such-file", err.getvalue())


class Cli(unittest.TestCase):
    def setUp(self) -> None:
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

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ma.main(["--config", str(self.cfg), *argv], env=dict(os.environ))
        return rc, out.getvalue(), err.getvalue()

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_pick_skips_full_account(self) -> None:
        rc, out, _ = self.run_main("pick", "--json", "--now", str(NOW))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["pick"]["name"], "free")

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_exec_sets_config_dir(self) -> None:
        want = str(self.d / "free").replace("\\", "/")
        probe = "import os, sys; sys.exit(0 if os.environ['CLAUDE_CONFIG_DIR'].replace(chr(92), '/') == %r else 3)" % want
        rc, _, _ = self.run_main("exec", "--now", str(NOW), "--", sys.executable, "-c", probe)
        self.assertEqual(rc, 0)

    @unittest.skipIf(sys.version_info < (3, 11), "TOML を読む CLI は tomllib の在る 3.11 から")
    def test_exec_unknown_account(self) -> None:
        rc, _, err = self.run_main("exec", "--account", "nope", "--", sys.executable, "-c", "pass")
        self.assertEqual(rc, 2)
        self.assertIn("nope", err)


def absolute_imports(tree: ast.Module) -> set[str]:
    """絶対の import が読むモジュールの、先頭の名前の集合。"""
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 0]
    return {name.split(".")[0] for name in names}


def relative_imports(tree: ast.Module) -> list[ast.ImportFrom]:
    """相対の import の文（from . import x など）。"""
    return [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level > 0]


class Boundary(unittest.TestCase):
    """境目（docs/design.md の 3）: 標準ライブラリだけ・3.9 で読める・使う側の言葉と手元の値を持たない。コマンドとライブラリの全部の .py を見る。
    ライブラリの中は相対の import だけで読み合う（写した先の置き場の名前に縛られない）。"""

    def setUp(self) -> None:
        self.files = {p: p.read_text(encoding="utf-8") for p in [PART / "multi_account.py", *sorted((PART / "multi_account_lib").glob("*.py"))]}
        self.assertGreater(len(self.files), 2, "ライブラリの .py が拾えない（検査が空振りしている）")

    def test_reads_on_python_3_9(self) -> None:
        for p, text in self.files.items():
            with self.subTest(file=p.name):
                ast.parse(text, feature_version=(3, 9))

    def test_stdlib_only(self) -> None:
        seen = set()
        for p, text in self.files.items():
            mods = absolute_imports(ast.parse(text))
            if p.name == "multi_account.py":
                mods.discard("multi_account_lib")   # コマンドだけが隣のライブラリを名前で読む
            seen |= mods
            if hasattr(sys, "stdlib_module_names"):
                with self.subTest(file=p.name):
                    self.assertEqual(mods - set(sys.stdlib_module_names), set())
        self.assertTrue(seen, "import が 1 つも拾えない（検査が空振りしている）")

    def test_relative_imports_name_only_the_sibling_modules(self) -> None:
        lib = {p.stem for p in self.files if p.parent.name == "multi_account_lib"}
        for p, text in self.files.items():
            for n in relative_imports(ast.parse(text)):
                with self.subTest(file=p.name, relative=n.module):
                    self.assertEqual(n.level, 1)
                    self.assertIn(n.module, lib)

    def test_no_user_side_words(self) -> None:
        for p, text in self.files.items():
            for word in ("works-dispatch", "dispatch", "herdr", "部署", "会社の形", "arsenal", "/home/", "/Users/"):
                with self.subTest(file=p.name, word=word):
                    self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
