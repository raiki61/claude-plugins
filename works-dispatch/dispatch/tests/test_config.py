"""設定の読み（config.load）と JSON の入出力（jsonio）。"""

import io
import json
import os
import pathlib
import unittest
import zoneinfo
from contextlib import redirect_stdout
from unittest import mock

from . import DISPATCH  # noqa: F401 — import の道を整える
import config
import jsonio
from . import schemacheck
from . import scratch


def write(dirpath: str | pathlib.Path, name: str, body: str) -> str:
    p = pathlib.Path(dirpath) / name
    p.write_text(body, encoding="utf-8")
    return str(p)


FULL = """
limit_percent = 95
limits_dir = '{d}/limits'
accounts = [
  {{ name = "main", command = "claude",   config_dir = '{d}/c0' }},
  {{ name = "a1",   command = "claude-a", config_dir = '{d}/c1' }},
]

[[repos]]
repo = "o/r"
second_prompt_file = '{d}/second.md'
source = '{d}/src'
copy_files = ["frontend/.env.local", "deploy/local/secrets.local.yaml"]
copy_from = '{d}/keep'
gh_user = "me-at-work"
"""


class Load(unittest.TestCase):
    def setUp(self) -> None:
        self.d = scratch()
        write(self.d, "second.md", "1. 深掘りして\n2. 世の中の解と照合して\n")

    def test_full_config(self) -> None:
        cfg = config.load(write(self.d, "c.toml", FULL.format(d=self.d)), env={})
        self.assertEqual(cfg.limit_percent, 95)
        self.assertEqual(cfg.limits_dir, f"{self.d}/limits")
        self.assertEqual(cfg.accounts, (
            config.Account("main", "claude", f"{self.d}/c0"),
            config.Account("a1", "claude-a", f"{self.d}/c1"),
        ))
        repo = cfg.repos[0]
        self.assertEqual(repo.repo, "o/r")
        self.assertEqual(repo.second_prompt, "1. 深掘りして\n2. 世の中の解と照合して\n")
        self.assertEqual(repo.source, f"{self.d}/src")
        self.assertEqual(repo.copy_files, ("frontend/.env.local", "deploy/local/secrets.local.yaml"))
        self.assertEqual(repo.copy_from, f"{self.d}/keep")
        self.assertEqual(repo.gh_user, "me-at-work")
        self.assertEqual(cfg.notes, ())
        self.assertEqual(config.copy_root(repo), f"{self.d}/keep")

    def test_task_cwd_is_ignored_with_a_note(self) -> None:
        # サブエージェントは自分の作業場で起動する（会社の形の設計 4.1）。書かれていても止めず、注記を出して無視する（形が違っても止めない）
        for value in ("'~/notes'", "3"):
            with self.subTest(value=value):
                cfg = config.load(write(self.d, "c.toml", FULL.format(d=self.d) + f"task_cwd = {value}\n"), env={})
                self.assertFalse(hasattr(cfg.repos[0], "task_cwd"))
                [note] = cfg.notes
                self.assertIn("repos[0]（o/r）: 外した鍵 task_cwd は読まない（0.5.0 で外した", note)

    def test_pick_repo_by_name_or_by_the_source_clone_path(self) -> None:
        cfg = config.load(write(self.d, "c.toml", FULL.format(d=self.d)), env={})
        self.assertEqual(config.pick_repo(cfg, "o/r").repo, "o/r")
        os.makedirs(f"{self.d}/src", exist_ok=True)
        self.assertEqual(config.pick_repo(cfg, f"{self.d}/src/").repo, "o/r")
        with self.assertRaises(config.ConfigError):
            config.pick_repo(cfg, f"{self.d}/elsewhere")

    def test_defaults_without_accounts_or_limits(self) -> None:
        body = f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n'
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertEqual(cfg.accounts, (config.Account("default", "claude", None),))
        self.assertEqual(cfg.repos[0].copy_files, ())
        # copy_from を書かなければ、元の clone から写す
        self.assertIsNone(cfg.repos[0].copy_from)
        # gh_user を書かなければ、gh はその人の今の設定（有効なアカウントか GH_TOKEN）で動く
        self.assertIsNone(cfg.repos[0].gh_user)
        self.assertEqual(config.copy_root(cfg.repos[0]), cfg.repos[0].source)
        self.assertEqual(cfg.limit_percent, 95)
        self.assertEqual(cfg.limits_dir, os.path.expanduser("~/.cache/claude-limits"))

    def test_retired_reset_soon_hours_still_loads_with_a_note(self) -> None:
        # 古い版の設定に残った reset_soon_hours は、止めずに読み飛ばし、外した訳を注記に出す
        body = f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n'
        cfg = config.load(write(self.d, "c.toml", "reset_soon_hours = 6.5\n" + body), env={})
        self.assertFalse(hasattr(cfg, "reset_soon_hours"))
        self.assertTrue(any("reset_soon_hours" in n for n in cfg.notes), cfg.notes)

    # 設定の鍵の読みの表。1 行 = 鍵の名・値を入れる本文の頭（{v} に値が入る。[[repos]] の前に置く）・良い値・読んだ値の取り出し・期待・
    # 既定（鍵を書かない本文の読み。None は見ない）・悪い値と、断り（ConfigError）の文に出るべき字の組の並び。鍵を足したら行を足す
    KEYS = (
        # NIM（弱いモデルへ読み替わる中継）を名指しのときだけ使う。タスク番号 20261021-031828-b45260
        ("named_only",
         'accounts = [{{ name = "p1", command = "c1" }}, {{ name = "nim", command = "claude-nim", config_dir = "~/.claude-nim", limits = false{v} }}]\n',
         ", named_only = true", lambda c: [a.named_only for a in c.accounts], [False, True], [False, False],
         ((', named_only = "yes"', "accounts[1]: named_only が true か false で無い"),)),
        # 名指しで部署を立てるとき、そのアカウントに開いていてよい会話の数。既定 1。my_notes のタスク 20261021-063439-aee108
        ("max_open",
         'accounts = [{{ name = "p1", command = "c1" }}, {{ name = "f", command = "cf", limits = false{v} }}]\n',
         ", max_open = 4", lambda c: [a.max_open for a in c.accounts], [1, 4], [1, 1],
         tuple((f", max_open = {bad}", "accounts[1]: max_open が 1 以上の整数で無い") for bad in ("0", "true", '"4"', "1.5"))),
        ("keychain_service",
         'accounts = [{{ name = "p1", command = "claude-p1"{v} }}]\n',
         ', keychain_service = "my-item"', lambda c: c.accounts[0].keychain_service, "my-item", None,
         ((", keychain_service = 1", "accounts[0]: keychain_service が文字列で無い"),)),
        ("token_file",
         'accounts = [{{ name = "p1", command = "claude-p1"{v} }}]\n',
         ', token_file = "~/.config/claude-tokens/p1"', lambda c: c.accounts[0].token_file, os.path.expanduser("~/.config/claude-tokens/p1"), None,
         tuple((f", token_file = {bad}", "accounts[0]: token_file が空でない文字列で無い") for bad in ("1", '""'))),
        # ログインの記録からプランが読めないアカウント（setup-token の鍵だけで動く物）に、持ち主が教えたプランを書く
        ("plan",
         'accounts = [{{ name = "p2", command = "claude-p2"{v} }}]\n',
         ', plan = "default_claude_max_20x"', lambda c: c.accounts[0].plan, "default_claude_max_20x", None,
         ((', plan = ""', "accounts[0]: plan"), (", plan = 20", "accounts[0]: plan"), (', plan = "Max 20x"', "default_claude_max_20x"),
          (', plan = "x", limits = false', "limits = false"))),
        ("move_early_percent", "{v}\n", "move_early_percent = 80", lambda c: c.early_percent, 80, 93,
         (('move_early_percent = "90"', "move_early_percent"), ("move_early_percent = true", "move_early_percent"))),
        ("move_early_reset_hours", "{v}\n", "move_early_reset_hours = 2", lambda c: c.early_reset_hours, 2, 1.0,
         (("move_early_reset_hours = -1", "move_early_reset_hours"),)),
    )

    def test_keys_are_read_and_bad_values_are_named(self) -> None:
        repos = f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n'
        for key, head, good, read, want, default, bads in self.KEYS:
            with self.subTest(key=key):
                cfg = config.load(write(self.d, "c.toml", head.format(v=good) + repos), env={})
                self.assertEqual(read(cfg), want)
                self.assertEqual(cfg.notes, ())   # 知っている鍵なので、知らない鍵の注記を出さない
                if default is not None:
                    self.assertEqual(read(config.load(write(self.d, "c.toml", head.format(v="") + repos), env={})), default)
            for bad, word in bads:
                with self.subTest(key=key, bad=bad):
                    with self.assertRaises(config.ConfigError) as e:
                        config.load(write(self.d, "c.toml", head.format(v=bad) + repos), env={})
                    self.assertIn(word, str(e.exception))

    def test_account_kinds(self) -> None:
        # アカウントの持ち方は人で違う。claude そのまま／設定のフォルダ＋自分で作った Keychain の項目／使用率の枠の無いもの（Ollama・Foundry など）
        body = (f'accounts = [\n'
                f'  {{ name = "main", command = "claude" }},\n'
                f'  {{ name = "w", command = "claude-w", config_dir = \'{self.d}/w\', keychain_service = "my-item" }},\n'
                f'  {{ name = "local", command = "claude-ollama", limits = false }},\n'
                f']\n[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n')
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertEqual(cfg.accounts, (
            config.Account("main", "claude"),
            config.Account("w", "claude-w", f"{self.d}/w", "my-item"),
            config.Account("local", "claude-ollama", None, None, False),
        ))
        self.assertTrue(cfg.accounts[0].limits)

    def test_hours_need_the_time_base_and_may_cross_midnight(self) -> None:
        # CheapestInference の Europe 枠（UTC 08:00〜16:00、日本時間 17:00〜翌 1:00）。タスク番号 c66192
        self.assertEqual(config.parse_hours("08:00-16:00 UTC"), config.Hours(480, 480, "UTC", "08:00-16:00 UTC"))
        if zoneinfo.available_timezones():   # 地域の表（tzdata）の無い機械〔Windows の CI など〕では、下の test_a_region_needs_the_table で見る
            self.assertEqual(config.parse_hours("17:00-25:00 Asia/Tokyo")[:3], (1020, 480, "Asia/Tokyo"))
            self.assertEqual(config.parse_hours("17:00-01:00 Asia/Tokyo")[:3], (1020, 480, "Asia/Tokyo"))
        self.assertEqual(config.parse_hours("00:00-24:00 UTC")[:2], (0, 1440))
        for bad, word in (("08:00-16:00", "時刻の基準"), ("8-16 UTC", "時刻の基準"), ("08:00-16:00 JST", "JST"), ("08:00-16:00 EST", "EST"),
                          ("08:00-16:00 Japan", "Japan"), ("08:00-16:00 asia/tokyo", "asia/tokyo"),
                          ("24:00-02:00 UTC", "範囲"), ("08:00-08:00 UTC", "長さ"), ("08:00-33:00 UTC", "長さ"), (8, "時刻の基準")):
            got = config.parse_hours(bad)
            self.assertIsInstance(got, str, bad)
            self.assertIn(word, got, bad)

    def test_a_region_needs_the_table(self) -> None:
        # 地域の表（tzdata）の無い機械では、地域の名前を読まずに UTC で書けと言い、UTC は表を引かずに読む
        with mock.patch.object(zoneinfo, "available_timezones", return_value=set()):
            got = config.parse_hours("17:00-25:00 Asia/Tokyo")
            self.assertIsInstance(got, str)
            self.assertIn("tzdata", got)
            self.assertEqual(config.parse_hours("08:00-16:00 UTC")[:3], (480, 480, "UTC"))

    def test_hours_and_the_margin_are_read_and_checked(self) -> None:
        repos = f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n'
        body = 'accounts = [{ name = "cheap", command = "claude-cheapest", limits = false, hours = "08:00-16:00 UTC" }]\n' + repos
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertEqual(cfg.accounts[0].hours, config.Hours(480, 480, "UTC", "08:00-16:00 UTC"))
        self.assertEqual(cfg.hours_margin_minutes, 30)
        self.assertEqual(config.load(write(self.d, "c.toml", "hours_margin_minutes = 10\n" + body), env={}).hours_margin_minutes, 10)
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", body.replace(" UTC", "")), env={})
        self.assertIn("accounts[0]: hours", str(e.exception))
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", "hours_margin_minutes = -1\n" + body), env={})
        self.assertIn("hours_margin_minutes", str(e.exception))
        with self.assertRaises(config.ConfigError) as e:   # 余裕が時間帯の長さ以上だと、一度も選ばれない
            config.load(write(self.d, "c.toml", "hours_margin_minutes = 480\n" + body), env={})
        self.assertIn("一度も選ばれない", str(e.exception))

    def test_account_field_types_are_checked(self) -> None:
        body = ('accounts = [{ name = "a", command = "c", keychain_service = 1, limits = "no" }]\n'
                f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n')
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", body), env={})
        self.assertIn("keychain_service", str(e.exception))
        self.assertIn("limits", str(e.exception))

    def test_repos_that_are_not_tables_are_listed_as_problems(self) -> None:
        # repos = ["o/r"] で AttributeError の traceback になり、ほかの問題も並ばなかった（タスク cce9a3）
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", 'limit_percent = "x"\nrepos = ["o/r"]\n'), env={})
        self.assertIn("repos[0] が表で無い", str(e.exception))
        self.assertIn("limit_percent", str(e.exception))

    def test_accounts_and_repos_that_are_not_arrays_are_one_problem_each(self) -> None:
        # 数や字で書いても、落ちたり 1 字ごとの訳を並べたりせず、鍵ごとに 1 つの訳で止まる。ほかの問題も一緒に出す
        for value in ("1", '"abc"', "{ repo = 1 }"):
            with self.subTest(value=value):
                with self.assertRaises(config.ConfigError) as e:
                    config.load(write(self.d, "c.toml", f'limit_percent = "x"\naccounts = {value}\nrepos = {value}\n'), env={})
                said = str(e.exception)
                self.assertEqual([said.count(f"{k} が表の並び（[[{k}]]）で無い") for k in ("accounts", "repos")], [1, 1], said)
                self.assertEqual(said.count("／"), 2, said)
                self.assertIn("limit_percent", said)

    def test_two_accounts_with_the_same_name_stop(self) -> None:
        # 名前で引く表（使用率の控えのファイル・会話の居る場所）で、後の 1 つが前の 1 つを隠す（タスク cce9a3）
        body = ('accounts = [{ name = "a", command = "c" }, { name = "a", command = "c2" }]\n'
                f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\nsource = "s"\n')
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", body), env={})
        self.assertIn("accounts[1]: name の a が accounts[0] と重なる", str(e.exception))

    def test_tilde_is_expanded(self) -> None:
        body = ('[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'%s/second.md\'\n'
                'source = "~/x"\ncopy_from = "~/y"\n') % self.d
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertEqual((cfg.repos[0].source, cfg.repos[0].copy_from),
                         (os.path.expanduser("~/x"), os.path.expanduser("~/y")))

    def test_clone_root_left_from_the_previous_version_is_ignored(self) -> None:
        # 前の版は PR ごとの clone を <clone_root>/<名前>-pr-<番号> に作った。今は herdr の worktree の置き場に任せるので読まない。
        # 外した鍵として、知らない鍵と分けた注記を出して読み飛ばす（止めない）
        body = (f'[[repos]]\nrepo = "o/r"\nsecond_prompt_file = \'{self.d}/second.md\'\n'
                'source = "s"\nclone_root = "~/src"\n')
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertFalse(hasattr(cfg.repos[0], "clone_root"))
        [note] = cfg.notes
        self.assertIn("repos[0]（o/r）: 外した鍵 clone_root は読まない（0.3.0 で外した", note)
        self.assertNotIn("知らない鍵", note)

    def test_unknown_keys_are_noted_without_stopping(self) -> None:
        # 書き間違えた鍵（limit_percnt・comand・gh_usr）は読み飛ばす前に注記に出す。止めはしない（ゲートを持たない設定なので）
        body = FULL.format(d=self.d).replace("limit_percent = 95", "limit_percnt = 95").replace(
            'name = "a1",   command', 'name = "a1", comand = "x", command') + 'gh_usr = "me"\n'
        cfg = config.load(write(self.d, "c.toml", body), env={})
        self.assertEqual(cfg.limit_percent, config.DEFAULT_LIMIT)
        self.assertEqual(len(cfg.notes), 3, cfg.notes)
        self.assertIn(": 知らない鍵 limit_percnt（読まない", cfg.notes[0])
        self.assertIn("accounts[1]: 知らない鍵 comand（読まない", cfg.notes[1])
        self.assertIn("repos[0]（o/r）: 知らない鍵 gh_usr（読まない", cfg.notes[2])

    def test_missing_second_prompt_file_names_the_path(self) -> None:
        body = '[[repos]]\nrepo = "o/r"\nsecond_prompt_file = "/nope/second.md"\nsource = "s"\n'
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", body), env={})
        self.assertIn("/nope/second.md", str(e.exception))

    def test_every_problem_is_listed_at_once(self) -> None:
        body = '[[repos]]\ncopy_files = "x"\n'
        with self.assertRaises(config.ConfigError) as e:
            config.load(write(self.d, "c.toml", body), env={})
        msg = str(e.exception)
        for word in ("repo", "source", "copy_files"):
            self.assertIn(word, msg)

    def test_env_var_is_used_without_argument(self) -> None:
        path = write(self.d, "c.toml", FULL.format(d=self.d))
        cfg = config.load(env={"WORKS_DISPATCH_CONFIG": path})
        self.assertEqual(cfg.repos[0].repo, "o/r")

    def test_missing_file_is_a_config_error(self) -> None:
        with self.assertRaises(config.ConfigError) as e:
            config.load(f"{self.d}/none.toml", env={})
        self.assertIn("none.toml", str(e.exception))


class EffectiveConfigDir(unittest.TestCase):
    def test_named_dir_wins(self) -> None:
        self.assertEqual(config.effective_config_dir(config.Account("a", "c", "/d"), {"CLAUDE_CONFIG_DIR": "/x"}), "/d")

    def test_unset_follows_the_repository_common_rule(self) -> None:
        # 決め方の正本はリポジトリの libs/claude-auth/claude_auth.py の config_dir（写しは vendor/claude_auth.py）
        from vendor import claude_auth
        acct = config.Account("default", "claude", None)
        for env in ({"CLAUDE_CONFIG_DIR": "/x"}, {}):
            with self.subTest(env=env):
                self.assertEqual(config.effective_config_dir(acct, env), claude_auth.config_dir(env))


class PickRepo(unittest.TestCase):
    def test_first_repo_by_default_and_named_repo(self) -> None:
        d = scratch()
        write(d, "second.md", "x")
        body = "".join(f'[[repos]]\nrepo = "{r}"\nsecond_prompt_file = \'{d}/second.md\'\nsource = "s"\n'
                       for r in ("o/a", "o/b"))
        cfg = config.load(write(d, "c.toml", body), env={})
        self.assertEqual(config.pick_repo(cfg, None).repo, "o/a")
        self.assertEqual(config.pick_repo(cfg, "o/b").repo, "o/b")
        with self.assertRaises(config.ConfigError):
            config.pick_repo(cfg, "o/z")


class JsonIO(unittest.TestCase):
    def test_dump_adds_schema_and_load_reads_it(self) -> None:
        d = scratch()
        out = f"{d}/x.json"
        jsonio.dump({"items": []}, out)
        self.assertEqual(jsonio.load(out), {"schema": 1, "items": []})

    def test_dump_to_stdout(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            jsonio.dump({"a": "日本"}, None)
        self.assertEqual(json.loads(buf.getvalue()), {"schema": 1, "a": "日本"})

    def test_unknown_schema_version_stops(self) -> None:
        d = scratch()
        write(d, "x.json", json.dumps({"schema": 2}))
        with self.assertRaises(jsonio.SchemaVersionError):
            jsonio.load(f"{d}/x.json")


class SchemaCheck(unittest.TestCase):
    S = {"type": "object", "required": ["schema", "items"], "properties": {
        "schema": {"type": "integer"},
        "items": {"type": "array", "items": {"type": "object", "required": ["k"],
                                             "properties": {"k": {"type": "string", "enum": ["a", "b"]}}}}}}

    def test_ok(self) -> None:
        self.assertEqual(schemacheck.check({"schema": 1, "items": [{"k": "a"}]}, self.S), [])

    def test_finds_missing_wrong_type_and_enum(self) -> None:
        errs = schemacheck.check({"schema": "1", "items": [{"k": "c"}, {}]}, self.S)
        self.assertEqual(len(errs), 3, errs)


if __name__ == "__main__":
    unittest.main()
