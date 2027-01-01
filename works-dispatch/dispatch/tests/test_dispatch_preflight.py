"""入口（dispatch.py）の設定と元の clone の読み方を見る組（RealPorts・Preflight・Init・Check）。git は一時のフォルダの本物。
test_dispatch.py の続き。共通の物は dispatch_cases.py。"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import typing
import unittest

from . import DISPATCH
from .gitworld import git, make_world
import claudex
import claudex_trust
import config
import wiring
import ghx
import gitx
import herdr as real_herdr
import limits_tabbar
import termsettings
from . import scratch

from .dispatch_cases import make_cfg, quiet_ports, FakePorts, gitx_source, run_main
from .typed import given, noted

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from accounttypes import AccountPlace


def tab_account(name: str, limits: bool = True) -> config.Account:
    """タブバーに使用率を並べるアカウント（limits が偽なら、使用率の枠が無い）。"""
    return config.Account(name, f"claude-{name}", None, None, limits)


class RealPorts(unittest.TestCase):
    def test_real_trust_writes_in_the_accounts_config_file(self) -> None:
        d = pathlib.Path(scratch())
        (d / ".claude.json").write_text(json.dumps({"projects": {"/s": {"hasTrustDialogAccepted": True}}}))
        ports = wiring.Ports(env={"HOME": "/nowhere"})
        account: AccountPlace = {"config_dir": str(d)}
        self.assertEqual(ports.trust(account, "/s", "/s-pr-1"), "inherited")
        # 鍵は記号のリンクを解いた形を、元の鍵（/s）の区切りに揃えた物（Windows では解くとドライブ名が付き D:/s-pr-1 になる）
        key = os.path.realpath("/s-pr-1").replace(os.sep, "/")
        self.assertTrue(json.loads((d / ".claude.json").read_text())["projects"][key]["hasTrustDialogAccepted"])

    def test_real_trust_carries_the_source_mark_over_from_another_account(self) -> None:
        mine, other = pathlib.Path(scratch()), pathlib.Path(scratch())
        (mine / ".claude.json").write_text(json.dumps({"projects": {}}))
        (other / ".claude.json").write_text(json.dumps({"projects": {"/s": {"hasTrustDialogAccepted": True}}}))
        ports = wiring.Ports(env={"HOME": "/nowhere"})
        others = [config.Account("p1", "claude-p1", str(other)), config.Account("p2", "claude-p2", str(mine))]
        account: AccountPlace = {"config_dir": str(mine)}
        self.assertEqual(ports.trust(account, "/s", "/s-pr-1", others), "inherited")
        self.assertTrue(claudex_trust.is_trusted(str(mine / ".claude.json"), "/s"))
        self.assertTrue(claudex_trust.is_trusted(str(mine / ".claude.json"), "/s-pr-1"))

    def test_account_without_config_dir_follows_a_fresh_login_shell_not_this_session(self) -> None:
        # dispatch はふつう、別のアカウントの Claude Code の会話の中から走る。その会話の CLAUDE_CONFIG_DIR は、
        # 作業場のペインで起動する config_dir 無しのアカウントのフォルダではない。ペインの新しいログインのシェルが持つ値を使う
        session = {"HOME": "/h", "CLAUDE_CONFIG_DIR": "/h/.claude-p2"}
        ports = quiet_ports(env=session, login_config_dir=lambda: None)
        self.assertEqual(claudex_trust.trust_file(None, ports.account_env), os.path.join("/h", ".claude.json"))
        self.assertEqual(config.effective_config_dir(config.Account("main", "claude"), ports.account_env),
                         str(pathlib.Path("/h", ".claude")))
        ports = quiet_ports(env=session, login_config_dir=lambda: "/h/.claude-mine")
        self.assertEqual(config.effective_config_dir(config.Account("main", "claude"), ports.account_env), "/h/.claude-mine")
        self.assertEqual(session["CLAUDE_CONFIG_DIR"], "/h/.claude-p2")  # 渡した環境は壊さない

    def test_login_config_dir_reads_only_the_marked_value(self) -> None:
        # ログインのシェルは、起動のときに挨拶などを出すことがある。印で挟んだ所だけを読む。今の会話の値は渡さない
        seen: list[Mapping[str, str]] = []

        def run(argv: list[str], *, env: Mapping[str, str], **kw: object) -> subprocess.CompletedProcess[str]:
            seen.append(env)
            return subprocess.CompletedProcess(argv, 0, "welcome!\n@@CLAUDE_CONFIG_DIR=/h/.claude-x@@\n", "")
        argv: list[list[str]] = []

        def run2(a: list[str], *, env: Mapping[str, str], **kw: object) -> subprocess.CompletedProcess[str]:
            argv.append(a)
            return run(a, env=env, **kw)
        self.assertEqual(wiring._login_config_dir({"SHELL": "/bin/zsh", "CLAUDE_CONFIG_DIR": "/h/.claude-p2"}, run2, platform="linux"),
                         "/h/.claude-x")
        self.assertNotIn("CLAUDE_CONFIG_DIR", seen[0])
        # ペインのシェルと同じく、ログインのシェルの設定（.zprofile・.bash_profile）も、対話のシェルの設定も読ませる
        self.assertEqual(argv[0][:2], ["/bin/zsh", "-lic"])

        def empty(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 0, "@@CLAUDE_CONFIG_DIR=@@\n", "")
        self.assertIsNone(wiring._login_config_dir({}, empty, platform="linux"))

    def test_without_a_posix_shell_the_pane_uses_the_default_folder(self) -> None:
        def boom(*a: object, **kw: object) -> typing.NoReturn:
            raise AssertionError("シェルを起動した")
        self.assertIsNone(wiring._login_config_dir({"CLAUDE_CONFIG_DIR": "/h/.claude-p2"}, boom, platform="win32"))

    def test_gone_plugin_paths_with_backslashes_are_found(self) -> None:
        gone = r"C:\Users\me\.claude\plugins\cache\m\works-dispatch\0.1.0\dispatch\limits.py"
        self.assertEqual(termsettings.gone_plugin_paths([f'command = "py {gone} --accounts x show a"']), [(gone, "もう無い")])

    def test_gone_plugin_paths_inside_escaped_json_and_toml_strings_are_read_unescaped(self) -> None:
        # settings.json と herdr の TOML は、文字列の中の \ を \\ と書く。書かれた形のままでは、パスが別物になる
        gone = r"C:\Users\me\.claude\plugins\cache\m\works-dispatch\0.1.0\dispatch\activity.py"
        d = pathlib.Path(scratch())
        (d / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"command": f"py {gone}"}]}]}}), encoding="utf-8")
        (d / "config.toml").write_text('[ui]\ntab_bar_right = [{ command = "py %s" }]\n' % gone.replace("\\", "\\\\"), encoding="utf-8")
        for f in ("settings.json", "config.toml"):
            with self.subTest(f=f):
                self.assertEqual(termsettings.gone_plugin_paths(termsettings.setting_strings(d / f)), [(gone, "もう無い")])
        (d / "broken.toml").write_text(f'{{ command = "py {gone}" }},\n', encoding="utf-8")
        self.assertEqual(termsettings.gone_plugin_paths(termsettings.setting_strings(d / "broken.toml")), [(gone, "もう無い")])  # 読めない形はそのまま
        self.assertEqual(termsettings.setting_strings(d / "missing.json"), [])

    def test_plugin_notes_name_install_records_pointing_at_gone_folders(self) -> None:
        # 2026-10-18、~/.claude-p2 の控えに、消えた置き場（gates 0.7.0・attention 0.10.1）を指す project の範囲の項目が残っていた
        cfg = pathlib.Path(scratch())
        here = cfg / "plugins" / "cache" / "m" / "gates" / "0.8.0"
        here.mkdir(parents=True)
        (cfg / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {
            "gates@m": [{"scope": "user", "installPath": str(here)},
                        {"scope": "project", "projectPath": "/r/x", "installPath": str(cfg / "plugins" / "cache" / "m" / "gates" / "0.7.0")}]}}),
            encoding="utf-8")
        notes = termsettings.plugin_notes(cfg / "none.toml", [str(cfg)])
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("gates@m（project）", notes[0])

    def test_plugin_notes_name_a_tab_bar_entry_that_was_removed(self) -> None:
        # ~/.cache が掃除されて写した入口が消えると、タブバーの表示と使用率の取り直しが黙って止まる
        d = pathlib.Path(scratch())
        (d / "run-python.sh").write_text("")
        toml = d / "config.toml"
        toml.write_text(f'command = "sh {d / "run-python.sh"} {d / "limits-entry.py"} show a"\n', encoding="utf-8")
        notes = termsettings.plugin_notes(toml, [])
        self.assertEqual(len(notes), 1, notes)
        self.assertIn(f"入口 {d / 'limits-entry.py'} が無い", notes[0])

    def tab_bar_notes(self, entries: Iterable[str], accounts: Sequence[config.Account]) -> list[str]:
        """herdr の設定の tab_bar_right に entries を貼った形で、使用率の並びについて出る注記。"""
        toml = pathlib.Path(scratch()) / "config.toml"
        toml.write_text("[ui]\ntab_bar_right = [\n" + "\n".join(entries) + "\n]\n", encoding="utf-8")
        return termsettings.tab_bar_notes(toml, accounts)

    def test_tab_bar_notes_name_accounts_that_are_not_shown(self) -> None:
        known = tab_account("main"), tab_account("p1")
        lines = limits_tabbar.herdr_entries(known, "/l/limits-entry.py", "/l/accounts.json")
        self.assertEqual(self.tab_bar_notes(lines, (*known, tab_account("nim", False))), [])   # 使用率の枠の無いアカウントは、並ばないのが正しい
        got = self.tab_bar_notes(lines, (*known, tab_account("p2")))   # 行を貼った後に足したアカウント
        self.assertEqual(len(got), 1, got)
        self.assertIn(" p2 ", got[0])
        many = tuple(tab_account(f"a{i}") for i in range(limits_tabbar.HERDR_MAX_ENTRIES + 1))
        self.assertEqual(len(self.tab_bar_notes(lines, many)), 1)   # herdr に並べられる数を超えても落ちない
        self.assertEqual(self.tab_bar_notes(lines, ()), [])   # 設定を読めないときは、比べる物が無い
        self.assertEqual(self.tab_bar_notes(['{ type = "hostname" },'], known), [])   # 使用率の行を貼っていない
        self.assertEqual(termsettings.tab_bar_notes(pathlib.Path(scratch()) / "missing.toml", known), [])

    def test_tab_bar_notes_name_accounts_whose_line_gives_up_too_soon(self) -> None:
        known = tab_account("main"), tab_account("p1")
        lines = limits_tabbar.herdr_entries(known, "/l/limits-entry.py", "/l/accounts.json")
        for p1, said in ((re.sub(r"timeout_seconds = \d+", "timeout_seconds = 5", lines[1]), "5"),   # 前の版の行を貼ったまま
                         (re.sub(r", timeout_seconds = \d+", "", lines[1]), "なし")):   # 書いていなければ herdr の既定で、雛形の長さは効かない
            with self.subTest(said=said):
                got = self.tab_bar_notes([lines[0], p1, lines[2]], known)
                self.assertEqual(len(got), 1, got)
                self.assertIn(f"p1 は timeout_seconds = {said}（", got[0])
                self.assertNotIn("main", got[0])
        longer = [re.sub(r"timeout_seconds = \d+", "timeout_seconds = 600", x).replace("interval_seconds = 30", "interval_seconds = 60") for x in lines]
        self.assertEqual(self.tab_bar_notes(longer, known), [])   # 長い打ち切りと別の間隔は、行が消えないので言わない

    def test_gone_plugin_paths_finds_orphaned_and_not_installed_versions(self) -> None:
        # 2026-10-18、herdr のタブバーが .orphaned_at の付いた 0.1.3 を呼び続けていた。在るうちは「もう無い」で見つからない
        cache = pathlib.Path(scratch()) / "plugins" / "cache" / "m" / "works-dispatch"
        for v in ("0.1.3", "0.2.0", "0.3.0"):
            (cache / v / "dispatch").mkdir(parents=True)
            (cache / v / "dispatch" / "limits.py").write_text("")
        (cache / "0.1.3" / ".orphaned_at").write_text("1")
        texts = [f"py {cache / v / 'dispatch' / 'limits.py'}" for v in ("0.1.3", "0.2.0", "0.3.0")]
        got = dict(termsettings.gone_plugin_paths(texts, installed=[str(cache / "0.3.0")]))
        self.assertIn("前の版", got[str(cache / "0.1.3" / "dispatch" / "limits.py")])
        self.assertEqual(got[str(cache / "0.2.0" / "dispatch" / "limits.py")], "今入っていない版")
        self.assertNotIn(str(cache / "0.3.0" / "dispatch" / "limits.py"), got)
        self.assertEqual([p for p, _ in termsettings.gone_plugin_paths(texts)], [str(cache / "0.1.3" / "dispatch" / "limits.py")])  # 入っている場所が分からなければ版では比べない

    def test_real_ports_carry_the_herdr_and_git_modules(self) -> None:
        # 偽物の Ports は herdr と git を自分で持つので、本物から消えても Main の試験は通ってしまう
        ports = wiring.Ports()
        self.assertIs(ports.term, real_herdr)
        self.assertIs(ports.git, gitx)


class Preflight(unittest.TestCase):
    def test_reports_missing_herdr_methods_command_attention_source_and_notes_limits(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        ports = quiet_ports(herdr_methods=lambda: {"pane.list"}, shell_has=lambda cmd: False, gh_ok=lambda repo, env=None: True)
        problems, notes = ports.preflight(cfg)
        text = "\n".join(problems)
        self.assertIn("agent.prompt", text)
        self.assertIn("claude-a1", text)
        self.assertIn("アカウント a1", text)
        self.assertIn("catchup", text)
        self.assertNotIn("元の clone", text)  # 元の clone は o/r の clone なので通る
        self.assertIn("a1", "\n".join(notes))  # 控えが無いのは止めずに 1 行

    def test_task_needs_pane_names_and_background_flags_but_not_catchup(self) -> None:
        # 部署の回は /catchup と 2 ターン目の文を見ず、ペインの名前と札（pane.rename・pane.report_metadata）と、裏の会話を起動する
        # claude の旗（--name・--bg・--settings）を見る。ほかの回では、それらは注記にとどめる（PR を開くのには要らない）
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        cfg = cfg._replace(repos=tuple(r._replace(second_prompt="") for r in cfg.repos))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                            gh_ok=lambda repo, env=None: True, task_flags=lambda: ["--bg"])
        problems, notes = ports.preflight(cfg, task=True)
        text = "\n".join(problems)
        for word in ("pane.rename", "pane.report_metadata", "--bg"):
            self.assertIn(word, text)
        self.assertNotIn("catchup", text)
        # 2 ターン目の文の空は、部署の回では問わず、ほかの回では repo を名指して止める（文の言い回しでなく、repo の頭の行の有無で見る）
        self.assertFalse([p for p in problems if p.startswith("o/r: ")], problems)
        problems, notes = ports.preflight(cfg)
        self.assertEqual(len([p for p in problems if p.startswith("o/r: ")]), 1, problems)
        self.assertNotIn("--bg", "\n".join(problems))
        self.assertIn("--bg", "\n".join(notes))
        self.assertIn("pane.rename", "\n".join(notes))
        self.assertIn("catchup", "\n".join(problems))

    def test_spaces_rows_without_kind_stop_the_department_run_with_the_rows_to_add(self) -> None:
        # 部署の作業場の行に always か tmp かの印（$kind）を出すのは herdr の設定の前提。無ければ部署の回は止め、足す行を出す。
        # ほかの回（PR を開く）では注記にとどめる
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        home = pathlib.Path(root).parent / "home"
        herdr_cfg = home / ".config" / "herdr" / "config.toml"
        herdr_cfg.parent.mkdir(parents=True)
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS | wiring.TASK_HERDR_METHODS, shell_has=lambda c: True,
                            gh_ok=lambda repo, env=None: True, env={"HOME": str(home)})
        for text in ("", '[ui.sidebar.spaces]\nrows = [["state_icon", "workspace"]]\n'):
            herdr_cfg.write_text(text, encoding="utf-8")
            problems, notes = ports.preflight(cfg, task=True)
            self.assertIn(termsettings.SPACES_ROWS, "\n".join(problems))
            problems, notes = ports.preflight(cfg)
            self.assertNotIn("$kind", "\n".join(problems))
            self.assertIn("$kind", "\n".join(notes))
        for row in ('"$kind"', '{ token = "$kind", fg = "#a6e3a1" }'):
            herdr_cfg.write_text(f'[ui.sidebar.spaces]\nrows = [["state_icon", "workspace", {row}], ["branch"]]\n', encoding="utf-8")
            problems, notes = ports.preflight(cfg, task=True)
            self.assertNotIn("$kind", "\n".join(problems + notes))
        # 足す行は、そのまま足せば前提を満たす
        herdr_cfg.write_text(termsettings.SPACES_ROWS + "\n", encoding="utf-8")
        self.assertTrue(termsettings.spaces_show_kind(herdr_cfg))
        self.assertFalse(termsettings.spaces_show_kind(home / "missing.toml"))

    def test_the_herdr_config_is_looked_for_where_herdr_reads_it(self) -> None:
        # herdr 0.9.5 の src/config/io.rs と同じ順。先に効く物から 1 つずつ外して見る
        env = {"HERDR_CONFIG_PATH": "/o/my.toml", "XDG_CONFIG_HOME": "/x", "APPDATA": "/u/roam", "USERPROFILE": "/u", "HOME": "/h"}
        tail = ("herdr", "config.toml")
        wants = {"HERDR_CONFIG_PATH": pathlib.Path("/o/my.toml"), "XDG_CONFIG_HOME": pathlib.Path("/x", *tail),
                 "APPDATA": pathlib.Path("/u/roam", *tail), "USERPROFILE": pathlib.Path("/u/AppData/Roaming", *tail),
                 "HOME": pathlib.Path("/h/.config", *tail)}
        for name, want in wants.items():
            self.assertEqual(termsettings.herdr_config_path(env, windows=True), want)
            posix = want if name in ("HERDR_CONFIG_PATH", "XDG_CONFIG_HOME") else wants["HOME"]   # ほかの OS は Windows の変数を見ない
            self.assertEqual(termsettings.herdr_config_path(env, windows=False), posix)
            del env[name]

    def test_account_without_usage_window_gets_no_missing_limits_note(self) -> None:
        # 同じ設定・同じ口で、使用率の枠を持つ回と持たない回を比べる。枠を持たない回は、持つ回の注記から a1 の使用率の注記
        # （控えが無い・古い）だけが抜けた物になる。注記の言い回しに依らず、無い側の照合が常に緑にならない
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        ports = quiet_ports(herdr_methods=lambda: {"pane.list"}, shell_has=lambda cmd: False, gh_ok=lambda repo, env=None: True)
        _, with_window = ports.preflight(cfg)
        cfg = cfg._replace(accounts=tuple(a._replace(limits=False) for a in cfg.accounts))
        _, without = ports.preflight(cfg)
        dropped = [n for n in with_window if n not in without]
        self.assertTrue(dropped, with_window)
        self.assertTrue(all("アカウント a1 " in n for n in dropped), dropped)
        self.assertEqual([n for n in with_window if n in without], without)

    def test_missing_herdr_integration_is_a_note_with_the_install_command(self) -> None:
        # Claude Code の作業中の判定は herdr が画面から読むので、連携のフックが無くても動く。フックは会話の識別子を herdr に渡し、
        # herdr を立ち上げ直したときの会話の再開に使われる。止めずに、入れるコマンドを 1 行出す
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        cfg = cfg._replace(accounts=cfg.accounts + (config.Account("a2", "claude-a2", f"{root}/c2"),))
        ports = quiet_ports(herdr_methods=lambda: {"pane.list"}, shell_has=lambda cmd: True, gh_ok=lambda repo, env=None: True,
                               herdr_integration=lambda cdir, env: "current (v10)" if cdir.endswith("c2") else "not installed")
        problems, notes = ports.preflight(cfg)
        text = "\n".join(notes)
        cdir = config.effective_config_dir(cfg.accounts[0], {})
        self.assertIn(wiring.env_command("CLAUDE_CONFIG_DIR", cdir, "herdr integration install claude"), text)
        self.assertNotIn("integration", "\n".join(problems))
        self.assertEqual(text.count("integration install"), 1)

    def test_herdr_and_hook_settings_pointing_at_a_gone_plugin_folder_are_noted(self) -> None:
        # タブバーの行とサイドバーのフックは、プラグインの入った場所（版ごとのフォルダ）を指す。更新で消えると、
        # herdr はフィールドを黙って消し、フックは黙って何もしなくなるので、始める前の確かめで見つける
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        home = pathlib.Path(root).parent / "home"
        live = pathlib.Path(root) / "plugin" / "1.1.0" / "dispatch"
        live.mkdir(parents=True)
        (live / "limits.py").write_text("")
        gone = pathlib.Path(root) / "plugin" / "1.0.0" / "dispatch"
        herdr_cfg = home / ".config" / "herdr" / "config.toml"
        herdr_cfg.parent.mkdir(parents=True)
        herdr_cfg.write_text(f'{{ command = "python3 {live}/limits.py --config x show a" }},\n'
                             f'{{ command = "python3 {gone}/limits.py --config x probe" }},\n')
        settings = pathlib.Path(given(cfg.accounts[0].config_dir)) / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"command": f"python3 {gone}/activity.py"}]}]}}))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                            gh_ok=lambda repo, env=None: True, env={"HOME": str(home)})
        problems, notes = ports.preflight(cfg)
        text = "\n".join(notes)
        self.assertIn(f"{gone}/limits.py", text)
        self.assertIn(f"{gone}/activity.py", text)
        self.assertNotIn(f"{live}/limits.py", text)

    def test_single_account_user_is_checked_in_the_default_folder(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        home = pathlib.Path(root).parent / "home"
        plugin = home / ".claude" / "plugins" / "cache" / "attention" / "1.0.0"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "attention"}))
        (plugin / "skills" / "catchup").mkdir(parents=True)
        (plugin / "skills" / "catchup" / "SKILL.md").write_text("")
        (home / ".claude" / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"attention@x": [{"scope": "user", "installPath": str(plugin)}]}}))
        cfg = cfg._replace(accounts=(config.Account("default", "claude", None),))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True, gh_ok=lambda repo, env=None: True,
                               env={"HOME": str(home)})
        problems, notes = ports.preflight(cfg)
        self.assertNotIn("catchup", "\n".join(problems))
        self.assertNotIn("catchup", "\n".join(notes))

    def test_repo_that_gh_cannot_read_is_a_problem(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        asked: list[str] = []
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                               gh_ok=lambda repo, env=None: noted(asked, repo, False))
        problems, _ = ports.preflight(cfg)
        self.assertEqual(asked, ["o/r"])
        self.assertIn("gh が o/r を読めない", "\n".join(problems))

    def test_gh_check_uses_the_repos_gh_user_token(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        cfg = cfg._replace(repos=(cfg.repos[0]._replace(gh_user="me-at-work"),))
        seen: list[dict[str, str] | None] = []
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                               gh_ok=lambda repo, env=None: noted(seen, env, True),
                               gh_env=lambda repo: {"GH_TOKEN": f"token-of-{repo.gh_user}"})
        problems, _ = ports.preflight(cfg)
        self.assertEqual(seen, [{"GH_TOKEN": "token-of-me-at-work"}])
        # 一時のフォルダの名前に gh の 2 文字が混ざることがあるので、gh の問題の文の形で見る
        self.assertEqual([p for p in problems if p.startswith("gh ") or "gh が" in p or "gh のアカウント" in p], [])

    def test_gh_user_without_a_token_is_a_problem(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})

        def no_token(repo: config.Repo) -> typing.NoReturn:
            raise ghx.GhError("gh のアカウント me-at-work の鍵を取り出せない")
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                               gh_ok=lambda repo, env=None: True, gh_env=no_token)
        problems, _ = ports.preflight(cfg)
        self.assertIn("gh のアカウント me-at-work の鍵を取り出せない", "\n".join(problems))

    def test_source_trusted_by_no_account_is_noted(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        cfg = cfg._replace(accounts=cfg.accounts + (config.Account("a2", "claude-a2", f"{root}/c2"),))
        cdirs = [pathlib.Path(given(a.config_dir)) for a in cfg.accounts]
        for cdir in cdirs:
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / ".claude.json").write_text(json.dumps({"projects": {}}))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                               gh_ok=lambda repo, env=None: True)
        _, notes = ports.preflight(cfg)
        self.assertIn(f"どのアカウントも {cfg.repos[0].source} を信頼していない", "\n".join(notes))
        # 画面で起動できない会話にも手を示す: 手で書く信頼の印の置き場と鍵（Claude Code の文書の形。works-factory の会社のタスク 6ea42d）。
        # 置き場は設定の字に足した形のまま出す（Windows では / と \ が混じる）
        self.assertIn(f'{os.path.join(given(cfg.accounts[0].config_dir), ".claude.json")} の projects["{os.path.realpath(cfg.repos[0].source)}"].hasTrustDialogAccepted を true にする',
                      "\n".join(notes))
        # どれか 1 つのアカウントが信頼していれば、ほかのアカウントには作業場を作るときに広げるので知らせない
        (cdirs[-1] / ".claude.json").write_text(json.dumps({"projects": {cfg.repos[0].source: {"hasTrustDialogAccepted": True}}}))
        _, notes = ports.preflight(cfg)
        self.assertNotIn("信頼していない", "\n".join(notes))

    def test_copy_files_are_looked_for_in_copy_from(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        empty = pathlib.Path(root).parent / "keep"
        empty.mkdir()
        cfg = cfg._replace(repos=(cfg.repos[0]._replace(copy_from=str(empty)),))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True, gh_ok=lambda repo, env=None: True)
        _, notes = ports.preflight(cfg)
        self.assertIn(f"写すファイルが {empty} に無い: frontend/.env.local", "\n".join(notes))

    def test_herdr_that_cannot_list_the_sources_worktrees_is_a_problem(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})

        def broken(source: str) -> typing.NoReturn:
            raise real_herdr.Error(["herdr", "worktree", "list"], "not_a_git_repository")
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True,
                            gh_ok=lambda repo, env=None: True, worktrees=broken)
        problems, _ = ports.preflight(cfg)
        self.assertIn("worktree を並べられない（herdr worktree list: not_a_git_repository）", "\n".join(problems))

    def test_source_that_is_a_linked_worktree_is_a_problem(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        linked = str(pathlib.Path(root, "feat-1"))
        subprocess.run(["git", "-C", cfg.repos[0].source, "worktree", "add", "-q", "-b", "feat/1", linked, "origin/feat/1"],
                       check=True, capture_output=True)
        cfg = cfg._replace(repos=(cfg.repos[0]._replace(source=linked),))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True, gh_ok=lambda repo, env=None: True)
        problems, _ = ports.preflight(cfg)
        self.assertIn("linked worktree で、本体の checkout でない", "\n".join(problems))

    def test_source_of_another_repo_is_a_problem(self) -> None:
        cfg_path, root = make_cfg()
        cfg = config.load(cfg_path, env={})
        cfg = cfg._replace(repos=(cfg.repos[0]._replace(repo="o/other"),))
        ports = quiet_ports(herdr_methods=lambda: wiring.HERDR_METHODS, shell_has=lambda c: True, gh_ok=lambda repo, env=None: True)
        problems, _ = ports.preflight(cfg)
        self.assertIn("元の clone", "\n".join(problems))



class Init(unittest.TestCase):
    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.cfg = str(pathlib.Path(self.root).parent / "conf" / "dispatch.toml")

    def test_writes_a_config_that_loads_with_the_sources_local_files(self) -> None:
        rc, out = run_main(["--config", self.cfg, "--init", "--repo", "o/r", "--source", self.src], FakePorts([]))
        self.assertEqual(rc, 0, out)
        cfg = config.load(self.cfg, env={})
        repo = cfg.repos[0]
        self.assertEqual((repo.repo, repo.source), ("o/r", self.src))
        self.assertNotIn("clone_root", pathlib.Path(self.cfg).read_text(encoding="utf-8"))  # 置き場は herdr の既定に任せる
        self.assertEqual(repo.copy_files, ("frontend/.env.local",))
        self.assertTrue(pathlib.Path(self.cfg).with_name("dispatch-second-prompt.md").is_file())
        self.assertIn("--check", out)
        text = pathlib.Path(self.cfg).read_text(encoding="utf-8")
        self.assertIn("skills/dispatch/references/setup.md", text.splitlines()[1])   # フィールドの書き方はスキルの別ファイルに在る（README でない）
        # 下書きの頭が指す文書（プラグインのフォルダからのパス）は、どれも在る（消す・移すと下書きが古い場所を指す）
        pointed = re.findall(r"[\w./-]+\.md", text.splitlines()[1])
        self.assertTrue(pointed)
        for rel in pointed:
            self.assertTrue((DISPATCH.parent / rel).is_file(), rel)

    def test_repo_that_is_not_the_origin_of_the_source_stops_before_writing(self) -> None:
        rc, out = run_main(["--config", self.cfg, "--init", "--repo", "o/other", "--source", self.src], FakePorts([]))
        self.assertEqual(rc, 2)
        self.assertIn("origin が o/r の clone で、--repo の o/other と合わない", out)
        self.assertFalse(pathlib.Path(self.cfg).exists())

    def test_never_overwrites_an_existing_config(self) -> None:
        run_main(["--config", self.cfg, "--init", "--repo", "o/r", "--source", self.src], FakePorts([]))
        before = pathlib.Path(self.cfg).read_text(encoding="utf-8")
        rc, out = run_main(["--config", self.cfg, "--init", "--repo", "o/x", "--source", self.src], FakePorts([]))
        self.assertEqual(rc, 1)
        self.assertIn("上書きしない", out)
        self.assertEqual(pathlib.Path(self.cfg).read_text(encoding="utf-8"), before)

    def test_needs_repo_and_source(self) -> None:
        rc, out = run_main(["--config", self.cfg, "--init"], FakePorts([]))
        self.assertEqual(rc, 2)
        self.assertIn("--repo", out)


class Check(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg, self.root = make_cfg()

    def test_without_config_checks_the_department_needs_and_points_to_init(self) -> None:
        missing = str(pathlib.Path(self.root).parent / "none.toml")
        ports = FakePorts([])
        rc, out = run_main(["--config", missing, "--check"], ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(ports.preflight_task)
        self.assertIn("--init", out)

    def test_all_good_says_so_and_writes_nothing(self) -> None:
        ports = FakePorts([])
        rc, out = run_main(["--config", self.cfg, "--check"], ports)
        self.assertEqual(rc, 0)
        self.assertIn("足りない物は無い", out)
        self.assertEqual(ports.term.writes, [])

    def test_clone_not_in_the_settings_checks_the_department_needs_instead_of_stopping(self) -> None:
        # 2026-10-19 の works-factory の会社で「設定の repos に無い」で止まり、要らない [[repos]] を手で書いた
        other = str(pathlib.Path(self.root).parent / "other")
        git("clone", "-q", str(pathlib.Path(self.root).parent / "o" / "r.git"), other)
        ports = FakePorts([])
        rc, out = run_main(["--config", self.cfg, "--check", "--repo", other], ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(ports.preflight_task)
        self.assertIn(f"{other} は設定の [[repos]] に無いので、部署の回（--task・--ask・--land）の前提だけを確かめた", out)
        # [[repos]] に有る clone の中のフォルダは、その clone として今まで通りに確かめる（無いとは言わない）
        sub = pathlib.Path(gitx_source(self.cfg), "sub")
        sub.mkdir()
        ports = FakePorts([])
        rc, out = run_main(["--config", self.cfg, "--check", "--repo", str(sub)], ports)
        self.assertEqual(rc, 0, out)
        self.assertFalse(ports.preflight_task)
        self.assertNotIn("[[repos]] に無いので", out)
        # 名前の打ち間違い（在るフォルダでない）は今まで通り止める
        rc, out = run_main(["--config", self.cfg, "--check", "--repo", "o/nope"], FakePorts([]))
        self.assertEqual(rc, 2, out)

    def test_clone_without_origin_head_is_a_note_with_the_fix(self) -> None:
        src = gitx_source(self.cfg)
        git("-C", src, "remote", "set-head", "origin", "--delete")
        rc, out = run_main(["--config", self.cfg, "--check"], FakePorts([]))
        self.assertEqual(rc, 0, out)   # 止めない（会社の形を使わない会社もある）
        self.assertIn(f"git -C {src} remote set-head origin --auto", out)

    def test_problems_and_notes_are_listed(self) -> None:
        rc, out = run_main(["--config", self.cfg, "--check"], FakePorts([], problems=["herdr に届かない"]))
        self.assertEqual(rc, 2)
        self.assertIn("- herdr に届かない", out)

    def test_claude_agents_failure_is_a_problem(self) -> None:
        ports = FakePorts([])

        def broken(config_dir: str | None, include_done: bool = False) -> typing.NoReturn:
            raise claudex.Error("claude agents --json（x）: unknown command")
        ports.list_sessions = broken
        rc, out = run_main(["--config", self.cfg, "--check"], ports)
        self.assertEqual(rc, 2)
        self.assertIn("claude agents --json", out)

if __name__ == "__main__":
    unittest.main()
