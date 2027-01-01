"""tiers_statusline と、tiers_check の statusline の点検の試験。herdr は起動せず、一時のフォルダを HOME と設定のフォルダにする。"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import typing
import unittest
import unittest.mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
sys.path.insert(0, str(HERE))
import tiers_bg  # noqa: E402
import tiers_check  # noqa: E402
import tiers_statusline as sl  # noqa: E402
from test_tiers_check import FakeProbe  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import Any
    from tiers_check import Item

BASE = 'id = "claude"\nversion = "2026.10.11.1"\n\n[[rules]]\nid = "x"\nstate = "idle"\n'


def tool(cmd: str) -> str:
    """この機械に在るはずの外のコマンドのパス。"""
    path = shutil.which(cmd)
    assert path, f"{cmd} が PATH に無い"
    return path


def bash() -> str:
    """bash のパス。名前だけで起動すると、Windows では PATH より先に System32 の bash.exe（WSL）に当たる。"""
    return tool("bash")


def found(pattern: str, text: str, flags: int = 0) -> re.Match[str]:
    """台本 text から切り出す所。無ければ赤（切り出す形と台本がずれた）。"""
    hit = re.search(pattern, text, flags)
    assert hit, f"台本に当たる所が無い: {pattern}"
    return hit


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.home = pathlib.Path(tempfile.mkdtemp())
        self.env = {"HOME": str(self.home)}
        self.over, self.remote = sl.herdr_paths(self.env)
        self.ran: list[list[str]] = []

    def run_(self, argv: list[str], **kw: object) -> None:
        self.ran.append(argv)

    def put(self, path: pathlib.Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class Places(unittest.TestCase):
    def test_herdr_places_follow_the_order_herdr_reads(self) -> None:
        # 順は herdr 0.9.5 の src/config/io.rs。XDG はどの OS でも先
        over, remote = ("herdr", "agent-detection", "claude.toml"), ("herdr", "agent-detection", "remote", "claude.toml")
        full = {"HOME": "h", "USERPROFILE": "u", "APPDATA": "a", "LOCALAPPDATA": "l"}
        cases: tuple[tuple[dict[str, str], bool, tuple[str, ...], tuple[str, ...]], ...] = (
            (full, False, ("h", ".config"), ("h", ".local", "state")),
            (full, True, ("a",), ("l",)),
            ({"HOME": "h", "USERPROFILE": "u"}, True, ("u", "AppData", "Roaming"), ("u", "AppData", "Local")),
            ({"HOME": "h"}, True, ("h", ".config"), ("h", ".local", "state")),
            ({**full, "XDG_CONFIG_HOME": "c", "XDG_STATE_HOME": "s"}, True, ("c",), ("s",)),
            ({**full, "XDG_CONFIG_HOME": "c", "XDG_STATE_HOME": "s"}, False, ("c",), ("s",)))
        for env, windows, conf, state in cases:
            with self.subTest(env=env, windows=windows):
                self.assertEqual(sl.herdr_paths(env, windows), (pathlib.Path(*conf, *over), pathlib.Path(*state, *remote)))


class Compose(Base):
    def test_puts_the_rule_after_the_handed_out_rules_and_reads_as_toml(self) -> None:
        got = sl.compose(BASE, sl.RULE.read_text(encoding="utf-8"))
        self.assertTrue(got.startswith(sl.MARK))
        ids = [r["id"] for r in tomllib.loads(got)["rules"]]
        self.assertEqual(ids, ["x", sl.RULE_ID])
        self.assertEqual(tomllib.loads(got)["version"], "2026.10.11.1", "版は herdr が配った物のまま")

    def test_broken_toml_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            sl.compose(BASE + "[[rules]\n", sl.RULE.read_text(encoding="utf-8"))

    def test_the_mark_the_statusline_prints_is_what_the_rule_looks_for(self) -> None:
        # statusline.sh の printf の形と、claude-rule.toml の line_regex が食い違うと、印が出ても herdr は作業中と見分けない
        script = (sl.ROOT / "statusline" / "statusline.sh").read_text(encoding="utf-8")
        fmt = found(r"printf '(⧖ [^']*)\\n' \"\$bg_n\"", script)[1]
        rule = next(r for r in tomllib.loads(sl.RULE.read_text(encoding="utf-8"))["rules"] if r["id"] == sl.RULE_ID)
        (pattern,) = rule["line_regex"]
        self.assertRegex(fmt % 3, pattern)
        self.assertNotRegex(fmt % 0, pattern)

    def test_handed_out_rules_cut_short_are_refused(self) -> None:
        # herdr が書いている途中の配られたルールを読むと、TOML として読めたまま規則が欠けうる
        for base in ('id = "claude"\nversion = "1"\n', 'id = "codex"\n' + BASE.split("\n", 1)[1]):
            with self.assertRaises(ValueError):
                sl.compose(base, sl.RULE.read_text(encoding="utf-8"))


class Refresh(Base):
    def test_without_the_handed_out_rules_it_says_how_to_get_them(self) -> None:
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertFalse(ok)
        self.assertIn("update-agent-manifests", said)
        self.assertFalse(self.over.exists())

    def test_writes_the_override_and_asks_herdr_to_reload(self) -> None:
        self.put(self.remote, BASE)
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertTrue(ok, said)
        self.assertIn(sl.RULE_ID, self.over.read_text(encoding="utf-8"))
        self.assertEqual(self.ran, [["herdr", "server", "reload-agent-manifests"]])

    def test_the_same_override_is_only_touched(self) -> None:
        self.put(self.remote, BASE)
        sl.refresh(self.env, run=self.run_)
        os.utime(self.over, (1, 1))
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertTrue(ok)
        self.assertEqual(len(self.ran), 1, "同じなら herdr に読み直させない")
        self.assertGreater(self.over.stat().st_mtime, 1, "statusline.sh が起動し続けないよう、時刻だけ進める")

    def test_new_handed_out_rules_rebuild_our_override(self) -> None:
        self.put(self.remote, BASE)
        sl.refresh(self.env, run=self.run_)
        self.put(self.remote, BASE.replace("2026.10.11.1", "2026.11.01.1"))
        sl.refresh(self.env, run=self.run_)
        self.assertIn("2026.11.01.1", self.over.read_text(encoding="utf-8"))

    def test_a_failure_waits_for_the_next_handed_out_rules(self) -> None:
        self.put(self.remote, BASE)
        sl.refresh(self.env, run=self.run_)
        os.utime(self.over, (1, 1))
        self.put(self.remote, 'id = "claude"\n')
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertFalse(ok)
        self.assertIn("規則が無い", said)
        self.assertIn(sl.RULE_ID, self.over.read_text(encoding="utf-8"), "壊れた上書きは書かない")
        self.assertGreater(self.over.stat().st_mtime, 1, "statusline.sh が 30 秒ごとに同じ失敗を繰り返さない")

    def test_a_failure_is_not_stamped_when_the_handed_out_rules_changed_while_reading(self) -> None:
        # herdr が書いている途中を読んで compose が落ち、そのあと herdr が書き終えた。そのあとで印（時刻）を付けると、完成した
        # 配られたルールより新しい印になり、次に herdr が配り直すまで作り直しを待たされる。変わっていたら印を付けず、次の描画で取り直す
        self.put(self.remote, 'id = "claude"\n')
        os.utime(self.remote, (1, 1))
        real = sl.read_file

        def read_then_finish_writing(path: str | pathlib.Path) -> str | None:
            text = real(path)
            if pathlib.Path(path) == self.remote:
                self.put(self.remote, BASE)   # 読んだあとに書き終わる
            return text
        with unittest.mock.patch.object(sl, "read_file", read_then_finish_writing):
            ok, said = sl.refresh(self.env, run=self.run_)
        self.assertFalse(ok)
        self.assertFalse(self.over.with_name(self.over.name + ".tiers-failed").exists(), "読んでいる間に変わったなら印を残さない")

    @unittest.skipIf(os.name == "nt", "リンクを張る権限が Windows では要る")
    def test_a_linked_override_is_written_through_the_link(self) -> None:
        self.put(self.remote, BASE)
        real = self.home / "dotfiles" / "claude.toml"
        self.put(real, "# 手で書いた\n" + BASE)
        self.over.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(real, self.over)
        sl.refresh(self.env, force=True, run=self.run_)
        self.assertTrue(self.over.is_symlink())
        self.assertTrue(real.read_text(encoding="utf-8").startswith(sl.MARK))

    def test_someone_elses_override_is_kept_unless_forced(self) -> None:
        self.put(self.remote, BASE)
        self.put(self.over, "# 手で書いた\n" + BASE)
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertTrue(ok)
        self.assertIn("触らない", said)
        self.assertEqual(self.over.read_text(encoding="utf-8"), "# 手で書いた\n" + BASE)
        ok, said = sl.refresh(self.env, force=True, run=self.run_)
        self.assertTrue(ok)
        self.assertTrue(self.over.read_text(encoding="utf-8").startswith(sl.MARK))
        (saved,) = self.over.parent.glob("claude.toml.bak.*-tiers")
        self.assertEqual(saved.read_text(encoding="utf-8"), "# 手で書いた\n" + BASE)


class Setup(Base):
    def account(self, settings: Mapping[str, object] | None = None) -> tuple[str, pathlib.Path]:
        conf = self.home / ".claude x"   # 空白の在るパスでも（Windows の利用者の名前に多い）
        root = self.home / "cache" / "tiers" / "0.9.0"
        root.mkdir(parents=True)
        self.put(conf / "plugins" / "installed_plugins.json", json.dumps(
            {"version": 2, "plugins": {sl.PLUGIN_ID: [{"scope": "project", "installPath": "/nowhere"},
                                                      {"scope": "user", "installPath": str(root)}]}}))
        if settings is not None:
            self.put(conf / "settings.json", json.dumps(settings))
        return str(conf), root

    def test_points_status_line_at_the_link_and_keeps_the_rest(self) -> None:
        conf, root = self.account({"model": "opus", "statusLine": {"type": "command", "command": "~/.claude/statusline.sh", "padding": 1}})
        ok, said = sl.setup_one(conf)
        self.assertTrue(ok, said)
        self.assertEqual(os.path.realpath(sl.data_link(conf)), os.path.realpath(root))
        got = json.loads(pathlib.Path(conf, "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(got["model"], "opus")
        self.assertEqual(got["statusLine"], {"type": "command", "command": sl.command_for(conf), "padding": 1, "refreshInterval": 30})
        self.assertTrue(sl.uses_it(conf))
        (saved,) = pathlib.Path(conf).glob("settings.json.bak.*-tiers")
        self.assertIn("~/.claude/statusline.sh", saved.read_text(encoding="utf-8"))
        ok, said = sl.setup_one(conf)
        self.assertIn("前から", said)
        self.assertEqual(len(list(pathlib.Path(conf).glob("settings.json.bak.*"))), 1, "替えないときは残さない")

    def test_not_installed_says_how_to_install(self) -> None:
        conf = str(self.home / ".claude-y")
        ok, said = sl.setup_one(conf)
        self.assertFalse(ok)
        self.assertIn(f"claude plugin install {sl.PLUGIN_ID}", said)

    def test_main_setup_also_builds_the_override(self) -> None:
        conf, _ = self.account()
        self.put(self.remote, BASE)
        out = io.StringIO()
        with unittest.mock.patch.object(subprocess, "run", self.run_):
            rc = sl.main(["setup", "--config-dir", conf], stdout=out, env=self.env)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertTrue(self.over.read_text(encoding="utf-8").startswith(sl.MARK))
        self.assertEqual(self.ran, [["herdr", "server", "reload-agent-manifests"]], "本物の herdr は起動しない")

    def test_a_failed_refresh_ends_with_1_on_stderr(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(sl.main(["refresh"], stdout=out, env=self.env, stderr=err), 1)
        self.assertIn("できなかった", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_the_link_moves_to_the_new_version_even_when_the_old_one_is_gone(self) -> None:
        link, old, new = self.home / "data" / "current", self.home / "v1", self.home / "v 2"
        link.parent.mkdir()
        for d in (old, new):
            d.mkdir()
            (d / "name").write_text(d.name, encoding="utf-8")
        sl.point_link(link, str(old))
        self.assertTrue(sl.is_link(link))
        shutil.rmtree(old)   # Claude Code は古い版の置き場を後で消す
        self.assertEqual(sl.main(["link", str(link.parent), str(new)], stdout=io.StringIO(), env=self.env), 0)
        self.assertEqual((link / "name").read_text(encoding="utf-8"), "v 2")
        self.assertEqual([p.name for p in link.parent.iterdir()], ["current"], "張り替えの途中の物を残さない")

    def test_windows_without_jq_writes_nothing_and_says_how_to_get_it(self) -> None:
        conf, _ = self.account()
        err = io.StringIO()
        with unittest.mock.patch.object(shutil, "which", lambda name: None):
            self.assertEqual(sl.main(["setup", "--config-dir", conf], stdout=io.StringIO(), env=self.env, stderr=err, windows=True), 1)
        self.assertIn("winget install jqlang.jq", err.getvalue())
        self.assertFalse(pathlib.Path(conf, "settings.json").exists())

    def test_a_real_folder_at_the_link_is_not_replaced(self) -> None:
        conf, _ = self.account()
        sl.data_link(conf).mkdir(parents=True)
        ok, said = sl.setup_one(conf)
        self.assertFalse(ok)
        self.assertIn("リンクでない", said)
        self.assertTrue(sl.data_link(conf).is_dir() and not sl.is_link(sl.data_link(conf)))

    def test_unreadable_settings_are_not_overwritten(self) -> None:
        conf, _ = self.account()
        self.put(pathlib.Path(conf, "settings.json"), "{ 壊れた")
        ok, said = sl.setup_one(conf)
        self.assertFalse(ok)
        self.assertEqual(pathlib.Path(conf, "settings.json").read_text(encoding="utf-8"), "{ 壊れた")

    def test_wrong_usage_is_2(self) -> None:
        real, sys.stderr = sys.stderr, io.StringIO()
        try:
            self.assertEqual(sl.main(["nothing"], stdout=io.StringIO(), env=self.env), 2)
        finally:
            sys.stderr = real


class Shell(Base):
    """SessionStart のフックと、statusline.sh が refresh を起動する条件。"""

    def version(self, name: str) -> pathlib.Path:
        """入れた tiers の版 1 つ（フックが起動する物だけを写した置き場）。"""
        root = self.home / "the cache" / name
        for part in ("bin", "hooks", "lib"):
            shutil.copytree(sl.ROOT / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
        return root

    def hook(self, data: pathlib.Path, root: pathlib.Path) -> None:
        (command,) = [h["command"] for g in json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"]
                      for h in g["hooks"]]
        # Claude Code は、シェルに渡す前に置き場の名前を埋める。Windows でも / で区切る（plugins-reference の Environment variables）
        for name, path in (("CLAUDE_PLUGIN_DATA", data), ("CLAUDE_PLUGIN_ROOT", root)):
            command = command.replace("${%s}" % name, path.as_posix())
        got = subprocess.run([bash(), "-c", command], capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(got.stdout, "", "会話に字を出さない")

    def test_the_hook_moves_only_a_link_setup_made(self) -> None:
        data, old, new = self.home / "data", self.version("v1"), self.version("v2")
        data.mkdir()
        self.hook(data, new)
        self.assertFalse(os.path.lexists(data / "current"), "setup を打っていないアカウントには張らない")
        sl.point_link(data / "current", str(old))
        self.hook(data, new)
        self.assertTrue(os.path.samefile(data / "current", new))
        self.hook(data, new)
        self.assertTrue(os.path.samefile(data / "current", new))
        os.unlink(data / "current")
        (data / "current").mkdir()
        self.hook(data, new)
        self.assertEqual(list((data / "current").iterdir()), [], "リンクでない物の中にリンクを作らない")

    def test_the_hook_makes_the_link_the_statusline_points_to(self) -> None:
        # 写した settings.json で、statusLine がこのアカウントのリンクを指すのにリンクが無い（新しい設定のフォルダ）
        config, root = self.home / "config", self.version("v2")
        data = config / "plugins" / "data" / sl.DATA_NAME
        data.mkdir(parents=True)
        (config / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": sl.command_for(str(config))}}), encoding="utf-8")
        self.hook(data, root)
        self.assertTrue(os.path.samefile(data / "current", root))
        os.unlink(data / "current")
        (config / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "/elsewhere/statusline.sh"}}), encoding="utf-8")
        self.hook(data, root)
        self.assertFalse(os.path.lexists(data / "current"), "statusLine がほかを指すアカウントには張らない")

    def starter(self) -> tuple[pathlib.Path, Callable[[], bool]]:
        # statusline/ を写し、bin/tiers-statusline を、起動されたら印のファイルを書く偽物にする。(写した先, 起動したかを見る関数)
        top = self.home / "tiers"
        shutil.copytree(sl.ROOT / "statusline", top / "statusline")
        shutil.copytree(sl.ROOT / "lib", top / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(sl.ROOT / "bin" / "vendor", top / "bin" / "vendor")
        fake, called = top / "bin" / "tiers-statusline", self.home / "called"
        fake.write_text(f"#!/bin/sh\ntouch '{called.as_posix()}'\n", encoding="utf-8", newline="\n")
        fake.chmod(0o755)
        env = {**os.environ, "HERDR_ENV": "1", "HERDR_PANE_ID": "", "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
               "XDG_STATE_HOME": str(self.home / ".local" / "state"), "XDG_CACHE_HOME": str(self.home / "cache"), "TMPDIR": str(self.home)}

        self.sh_env = env

        def started() -> bool:
            if called.exists():
                called.unlink()
            subprocess.run([bash(), str(top / "statusline" / "statusline.sh")], input='{"model": {"display_name": "Opus"}}',
                           env=env, capture_output=True, text=True, encoding="utf-8", check=True)
            for _ in range(50):   # 裏で起動するので、少し待つ
                if called.exists():
                    return True
                time.sleep(0.1)
            return False
        return top, started

    def launcher_with_no_python_3_11(self) -> tuple[pathlib.Path, dict[str, str]]:
        # starter の偽物に代えて本物の bin/ を丸ごと写す（入口は同じ置き場の vendor/ を読むので、配る形と同じに並べる）。
        # PATH の先頭には、版の確かめ（3.11 以上か）に必ず落ちる Python を名前の数だけ置く。(写した先, statusline.sh に渡す環境)
        top, _ = self.starter()
        shutil.copytree(sl.ROOT / "bin", top / "bin", dirs_exist_ok=True)
        old = self.home / "oldpy"
        old.mkdir()
        for name in ["python3", "python", "py"] + [f"python3.{n}" for n in range(11, 21)]:
            (old / name).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            (old / name).chmod(0o755)
        return top, {**self.sh_env, "PATH": f"{old}{os.pathsep}{os.environ['PATH']}"}

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
    def test_the_statusline_starts_refresh_only_when_it_would_change_something(self) -> None:
        top, started = self.starter()
        self.assertFalse(started(), "配られたルールがまだ無い")
        self.put(self.remote, BASE)
        self.assertTrue(started(), "上書きが無い")
        self.put(self.over, sl.MARK + "\n" + BASE)
        os.utime(self.remote, (1, 1))
        os.utime(top / "statusline" / "claude-rule.toml", (1, 1))
        self.assertFalse(started(), "tiers の上書きの方が新しい")
        os.utime(self.over, (0, 0))
        self.assertTrue(started(), "配られたルールの方が新しい")
        self.put(self.over, "# 手で書いた\n" + BASE)
        os.utime(self.over, (0, 0))
        self.assertFalse(started(), "手で書いた上書きは起動しても変わらない")

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
    def test_a_failure_with_no_override_waits_for_new_rules(self) -> None:
        # 上書きが無いまま作れない（Python が 3.10 まで・配られたルールが壊れている）と、30 秒ごとにペインの数だけ失敗を繰り返し、
        # エラーの記録に書き足し続ける。失敗の印を残し、配られたルールか足す規則が新しくなるまで起動しない
        top, started = self.starter()
        self.put(self.remote, 'id = "claude"\n')
        os.utime(self.remote, (1, 1))
        os.utime(top / "statusline" / "claude-rule.toml", (1, 1))
        ok, said = sl.refresh(self.env, run=self.run_)
        self.assertFalse(ok)
        self.assertFalse(self.over.exists())
        stamp = self.over.with_name(self.over.name + ".tiers-failed")
        self.assertTrue(stamp.exists(), "失敗の印を残す")
        self.assertFalse(started(), "失敗の印の方が新しい")
        os.utime(top / "statusline" / "claude-rule.toml")
        self.assertTrue(started(), "足す規則が直れば作り直す")
        self.put(self.remote, BASE)
        self.assertTrue(sl.refresh(self.env, run=self.run_)[0])
        self.assertFalse(stamp.exists(), "作れたら失敗の印を消す")

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
    def test_a_launcher_that_finds_no_python_3_11_still_leaves_the_failed_stamp(self) -> None:
        # PATH の python3 が 3.10 までだと、入口（bin/tiers-statusline）は Python を読み込む前に非ゼロで終わるので、refresh の
        # 失敗の印の書き込みまで行かない。statusline.sh の側で印を書かないと、30 秒ごとに入口を起動し直す
        top, env = self.launcher_with_no_python_3_11()
        self.put(self.remote, BASE)
        stamp = self.over.with_name(self.over.name + ".tiers-failed")
        subprocess.run([bash(), str(top / "statusline" / "statusline.sh")], input='{"model": {"display_name": "Opus"}}',
                       env=env, capture_output=True, text=True, encoding="utf-8", check=True)
        for _ in range(50):   # 裏で起動するので、少し待つ
            if stamp.exists():
                break
            time.sleep(0.1)
        self.assertTrue(stamp.exists(), "入口が落ちたときも失敗の印を残す")
        self.assertFalse(self.over.exists())

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
    def test_a_launcher_that_finds_no_python_3_11_ages_our_override_instead_of_stamping(self) -> None:
        # tiers の作った上書きが配られたルールより古いまま入口が落ちると、Python の refresh の失敗と同じに上書きの時刻を進めないと、
        # 30 秒ごとに入口を起動し直してエラーの記録に書き足し続ける
        top, env = self.launcher_with_no_python_3_11()
        self.put(self.remote, BASE)
        os.utime(self.remote, (1000, 1000))
        os.utime(top / "statusline" / "claude-rule.toml", (1, 1))
        self.put(self.over, sl.MARK + "\n" + BASE)
        os.utime(self.over, (500, 500))
        subprocess.run([bash(), str(top / "statusline" / "statusline.sh")], input='{"model": {"display_name": "Opus"}}',
                       env=env, capture_output=True, text=True, encoding="utf-8", check=True)
        for _ in range(50):   # 裏で起動するので、少し待つ
            if self.over.stat().st_mtime > 1000:
                break
            time.sleep(0.1)
        self.assertGreater(self.over.stat().st_mtime, 1000, "上書きの時刻を進めて、次の描画で起動し直さない")
        self.assertFalse(self.over.with_name(self.over.name + ".tiers-failed").exists(), "上書きがあるときは印を書かない")

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
    def test_a_refresh_that_failed_in_python_is_left_to_python(self) -> None:
        # refresh が Python で失敗した（終わりの値 1）ときの手当ては refresh が済ませている。herdr が書いている途中を読んだときは
        # わざと印を付けないので、statusline.sh が代わりに印を書くと、書き終わったルールを次に配り直すまで取り直さない
        top, _ = self.starter()
        done = self.home / "refresh-done"
        (top / "bin" / "tiers-statusline").write_text(f"#!/bin/sh\n: > '{done.as_posix()}'\nexit 1\n", encoding="utf-8", newline="\n")
        (top / "bin" / "tiers-statusline").chmod(0o755)
        self.put(self.remote, BASE)
        subprocess.run([bash(), str(top / "statusline" / "statusline.sh")], input='{"model": {"display_name": "Opus"}}',
                       env=self.sh_env, capture_output=True, text=True, encoding="utf-8", check=True)
        for _ in range(50):   # 裏で起動するので、少し待つ
            if done.exists():
                break
            time.sleep(0.1)
        time.sleep(0.3)
        self.assertTrue(done.exists())
        self.assertFalse(self.over.with_name(self.over.name + ".tiers-failed").exists(), "Python の失敗には印を書き足さない")


@unittest.skipIf(os.name == "nt", "PATH を決めたコマンドだけに絞るリンクを張る権限が Windows では要る")
class BranchPrKey(unittest.TestCase):
    """statusline.sh の branch_pr_info が、作業場とブランチごとの PR の控えを読む所。"""

    def read(self, path: Iterable[str]) -> str:
        # 控えが新しいうちは gh を起動しないので、控えを置いて読むだけを見る。PATH は find と cat と（あれば）python3 だけ
        with tempfile.TemporaryDirectory() as d:
            tmp, bin_ = pathlib.Path(d, "tmp"), pathlib.Path(d, "bin")
            tmp.mkdir()
            bin_.mkdir()
            for cmd in path:
                (bin_ / cmd).symlink_to(tool(cmd) if cmd != "python3" else sys.executable)
            key = hashlib.sha1("/w/日本語|feat/x".encode()).hexdigest()[:16]
            (tmp / f"herdr-pr-{key}").write_text("12\t題", encoding="utf-8")
            (tmp / "herdr-pr-").write_text("99\tほかのブランチ", encoding="utf-8")
            script = (sl.ROOT / "statusline" / "statusline.sh").read_text(encoding="utf-8")
            func = found(r"^branch_pr_info\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
            return subprocess.run([tool("bash"), "-c", func + 'branch_pr_info /w/日本語 feat/x'],
                                  env={"PATH": str(bin_), "TMPDIR": str(tmp)}, capture_output=True, text=True, encoding="utf-8").stdout

    def test_key_is_the_sha1_head_of_the_workspace_and_branch(self) -> None:
        # 0.11.0 までの shasum の鍵と同じ値なので、上げても控えを取り直さない
        self.assertEqual(self.read(["find", "cat", "python3"]), "12\t題")

    def test_no_key_shows_no_pr_rather_than_another_branchs(self) -> None:
        self.assertEqual(self.read(["find", "cat"]), "")

    def refetch(self, gh_exit: int) -> str:
        # 古い控え（15 分より前）を置き、gh の偽物（出力無しで gh_exit で終わる）に取り直させて、控えに残った物を返す
        with tempfile.TemporaryDirectory() as d:
            tmp, bin_, work = pathlib.Path(d, "tmp"), pathlib.Path(d, "bin"), pathlib.Path(d, "work")
            for p in (tmp, bin_, work):
                p.mkdir()
            for cmd in ("find", "cat", "mv", "touch"):
                (bin_ / cmd).symlink_to(tool(cmd))
            (bin_ / "python3").symlink_to(sys.executable)
            (bin_ / "gh").write_text(f"#!/bin/sh\nexit {gh_exit}\n", encoding="utf-8")
            (bin_ / "gh").chmod(0o755)
            cache = tmp / f"herdr-pr-{hashlib.sha1(f'{work}|feat/x'.encode()).hexdigest()[:16]}"
            cache.write_text("12\t題", encoding="utf-8")
            os.utime(cache, (1, 1))
            script = (sl.ROOT / "statusline" / "statusline.sh").read_text(encoding="utf-8")
            func = found(r"^branch_pr_info\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
            subprocess.run([tool("bash"), "-c", func + f'branch_pr_info "{work}" feat/x >/dev/null; wait'],
                           env={"PATH": str(bin_), "TMPDIR": str(tmp)}, capture_output=True, check=True)
            self.assertGreater(cache.stat().st_mtime, 1, "失敗しても時刻は進め、30 秒ごとに gh を起動し直さない")
            return cache.read_text(encoding="utf-8")

    def test_a_failed_gh_keeps_the_cached_pr(self) -> None:
        # ネットワークの断・20 秒の打ち切り（124）・認証の誤りで、開いた PR を「PR 無し」で 15 分上書きしない
        for code in (1, 124):
            self.assertEqual(self.refetch(code), "12\t題", code)

    def test_no_open_pr_is_cached_as_none(self) -> None:
        self.assertEqual(self.refetch(0), "-")

    def fetch_with_gh_user(self, gh_user: str) -> str:
        # 作業場の git の属性 company.gh-user を偽の git で答え、偽の gh が受けた GH_TOKEN を PR のタイトルとして控えに書かせる
        with tempfile.TemporaryDirectory() as d:
            tmp, bin_, work = pathlib.Path(d, "tmp"), pathlib.Path(d, "bin"), pathlib.Path(d, "work")
            for p in (tmp, bin_, work):
                p.mkdir()
            for cmd in ("find", "cat", "mv", "touch"):
                (bin_ / cmd).symlink_to(tool(cmd))
            (bin_ / "python3").symlink_to(sys.executable)
            (bin_ / "git").write_text(f'#!/bin/sh\n[ -n "{gh_user}" ] && echo "{gh_user}"\n', encoding="utf-8")
            (bin_ / "gh").write_text(
                '#!/bin/sh\ncase "$1 $2" in\n'
                '  "auth token") [ "$4" = company ] && echo tok-company ;;\n'
                '  "pr list") printf "7\\t%s\\n" "${GH_TOKEN:-none}" ;;\nesac\n', encoding="utf-8")
            for cmd in ("git", "gh"):
                (bin_ / cmd).chmod(0o755)
            cache = tmp / f"herdr-pr-{hashlib.sha1(f'{work}|feat/x'.encode()).hexdigest()[:16]}"
            script = (sl.ROOT / "statusline" / "statusline.sh").read_text(encoding="utf-8")
            func = found(r"^branch_pr_info\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
            subprocess.run([tool("bash"), "-c", func + f'branch_pr_info "{work}" feat/x >/dev/null; wait'],
                           env={"PATH": str(bin_), "TMPDIR": str(tmp)}, capture_output=True, check=True)
            return cache.read_text(encoding="utf-8")

    def test_the_workspace_gh_user_reads_the_pr(self) -> None:
        # 会社のリポジトリは個人のアカウントで読めないので、作業場の company.gh-user の鍵で引く
        self.assertEqual(self.fetch_with_gh_user("company"), "7\ttok-company")

    def test_no_gh_user_keeps_the_current_account(self) -> None:
        self.assertEqual(self.fetch_with_gh_user(""), "7\tnone")


@unittest.skipIf(os.name == "nt", "Windows では ps でなく winproc で探す（libs/winproc/tests）")
class FindClaude(unittest.TestCase):
    """bg-count.sh の find_claude が、背景の Bash の親の Claude を探す所。ps と readlink は PATH の偽物で答える。"""

    def find(self, comm: str, exe: str) -> str:
        # 処理 50（背景の Bash）の親が 100（Claude）。100 の名前を comm、実行ファイルのパスを exe で答える
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d)
            (bin_ / "ps").write_text(
                '#!/bin/sh\ncase "$*" in\n'
                f'  "-o comm= -p 100") echo "{comm}" ;;\n  "-o comm= -p 50") echo bash ;;\n'
                '  "-o ppid= -p 50") echo " 100" ;;\n  "-o ppid= -p 100") echo " 1" ;;\nesac\n', encoding="utf-8")
            (bin_ / "readlink").write_text(f'#!/bin/sh\n[ "$1" = /proc/100/exe ] && echo "{exe}"\n', encoding="utf-8")
            for f in bin_.iterdir():
                f.chmod(0o755)
            script = (sl.ROOT / "statusline" / "bg-count.sh").read_text(encoding="utf-8")
            func = found(r"^find_claude\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
            return subprocess.run([bash(), "-c", func + "find_claude 50"], env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"},
                                  capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def test_linux_versions_binary_is_found_by_its_executable_path(self) -> None:
        # Linux の comm はパスを持たず版の数字だけになる（2026-10-26 に python:3.14-slim で見た）
        self.assertEqual(self.find("2.1.302", "/home/u/.local/share/claude/versions/2.1.302"), "100")

    def test_macos_versions_binary_is_found_by_its_name(self) -> None:
        self.assertEqual(self.find("/Users/u/.local/share/claude/versions/2.1.302", ""), "100")

    def test_other_processes_are_not_taken_for_claude(self) -> None:
        self.assertEqual(self.find("2.1.302", "/usr/bin/node"), "")


# macOS だけで走らせていたが、CI は tiers を ubuntu と windows でしか回さず、一度も走っていなかった（2026-11-28 の点検のタスク 900eef）。
# 起きた時刻は ps の経過時間（etime）で出すので Linux の ps でも読める。見送るのは ps で読まない Windows だけ（下の BgAgentsBornEtime と同じ）
@unittest.skipIf(os.name == "nt", "Windows では ps でなく winproc で読む（下の BgWindows）")
class BgAgentsBorn(unittest.TestCase):
    """bg-count.sh が、Claude のプロセスより前に最後の行を書いた背景のサブエージェントを数えない所。"""

    def test_a_subagent_from_before_the_process_is_not_counted_under_a_japanese_locale(self) -> None:
        # 起きた時刻が読めないと、知らせ無しに終わった下請けを 6 時間走っていると数える。LC_TIME が日本語だと date が
        # C の言葉の ps の lstart（"Fri Oct 30 …"）を読めない。今の bash を Claude と見なし、2020 年に止まった下請けを置く
        with tempfile.TemporaryDirectory() as d:
            t = pathlib.Path(d, "s.jsonl")
            t.write_text("", encoding="utf-8")
            sub = pathlib.Path(d, "s", "subagents")
            sub.mkdir(parents=True)
            (sub / "agent-a1.meta.json").write_text('{"requestShape": "background"}', encoding="utf-8")
            (sub / "agent-a1.jsonl").write_text(json.dumps({"type": "user", "timestamp": "2020-01-01T00:00:00.000Z",
                                                            "message": {"content": "x"}}) + "\n", encoding="utf-8")
            script = (sl.ROOT / "statusline" / "bg-count.sh").read_text(encoding="utf-8")
            born = found(r"^born=\"\"\n.*?(?=^echo )", script, re.M | re.S)[0]
            got = subprocess.run([bash(), "-c", "claude_pid=$$\n" + born + 'echo "$born"'],
                                 env={**os.environ, "LC_ALL": "ja_JP.UTF-8", "LANG": "ja_JP.UTF-8"},
                                 capture_output=True, text=True, encoding="utf-8").stdout.strip()
            self.assertEqual(tiers_bg.agents(str(t), None), 1, "時刻が読めなければ、走っていると数える記録")
            self.assertEqual(tiers_bg.agents(str(t), int(got)), 0)


class BgAgentsEnded(unittest.TestCase):
    """tiers_bg の agents が、終わりの知らせの無い背景のサブエージェントを、その記録の最後の会話の行で見分ける所。"""

    def count(self, last: Mapping[str, object]) -> int:
        # 親の記録に終わりの知らせは無い（下請けが立てた孫の下請けの知らせは、親の記録に来ない）
        with tempfile.TemporaryDirectory() as d:
            t = pathlib.Path(d, "s.jsonl")
            t.write_text("", encoding="utf-8")
            sub = pathlib.Path(d, "s", "subagents")
            sub.mkdir(parents=True)
            (sub / "agent-a1.meta.json").write_text('{"requestShape": "background", "parentAgentId": "a0"}', encoding="utf-8")
            (sub / "agent-a1.jsonl").write_text(json.dumps({"timestamp": "2026-12-23T11:14:27.143Z", **last}) + "\n", encoding="utf-8")
            return tiers_bg.agents(str(t), None)

    def test_only_a_subagent_whose_own_record_is_open_is_counted(self) -> None:
        def said(kind: str, *parts: Mapping[str, object]) -> dict[str, object]:
            return {"type": kind, "message": {"content": list(parts)}}
        use = {"type": "tool_use", "name": "Bash", "input": {}}
        cases: tuple[tuple[str, dict[str, object], int], ...] = (
            ("答えて終わった", said("assistant", {"type": "text", "text": "済んだ"}), 0),
            ("止められた", said("user", {"type": "text", "text": "[Request interrupted by user]"}), 0),
            ("ツールの途中で止められた", said("user", {"type": "text", "text": "[Request interrupted by user for tool use]"}), 0),
            ("ツールを呼んだ", said("assistant", {"type": "text", "text": "見る"}, use), 1),
            ("ツールの結果を受けた", said("user", {"type": "tool_result", "content": "ok"}), 1),
            ("頼みを受けた", said("user", {"type": "text", "text": "調べて"}), 1))
        for why, last, n in cases:
            with self.subTest(why):
                self.assertEqual(self.count(last), n)


@unittest.skipIf(os.name == "nt", "Windows では ps でなく winproc で読む（下の BgWindows）")
class BgAgentsBornEtime(unittest.TestCase):
    """bg-count.sh が、Claude のプロセスの起きた時刻を BSD の date に頼らず ps の経過時間で出す所。"""

    def born(self, etime: str) -> tuple[int, str]:
        # 偽の ps は経過時間 etime を答える。偽の date は GNU の物（-j を知らず、illegal option で落ちる）のふりをする
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d)
            (bin_ / "ps").write_text(f'#!/bin/sh\ncase "$*" in\n  "-o etime= -p 77") echo "  {etime}" ;;\nesac\n', encoding="utf-8")
            (bin_ / "date").write_text('#!/bin/sh\nfor a in "$@"; do [ "$a" = -j ] && { echo "date: illegal option -- j" >&2; exit 1; }; done\n'
                                       f'exec {shutil.which("date")} "$@"\n', encoding="utf-8")
            for f in bin_.iterdir():
                f.chmod(0o755)
            script = (sl.ROOT / "statusline" / "bg-count.sh").read_text(encoding="utf-8")
            born = found(r"^born=\"\"\n.*?(?=^echo )", script, re.M | re.S)[0]
            now = int(subprocess.run(["date", "+%s"], capture_output=True, text=True, encoding="utf-8").stdout)
            out = subprocess.run([bash(), "-c", "claude_pid=77\n" + born + 'echo "$born"'], env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"},
                                 capture_output=True, text=True, encoding="utf-8").stdout.strip()
            return now, out

    def test_the_born_time_comes_from_etime_in_every_format_even_with_a_gnu_date(self) -> None:
        # macOS で GNU coreutils の date が先に PATH に在る（Homebrew の gnubin）と、date -j は落ちて起きた時刻が空になり、
        # 知らせ無しに終わった下請けを 6 時間走っていると数える
        for etime, secs in (("05:09", 5 * 60 + 9), ("03:05:09", 3 * 3600 + 5 * 60 + 9), ("2-03:05:09", 2 * 86400 + 3 * 3600 + 5 * 60 + 9),
                            ("08:08", 8 * 60 + 8)):
            now, out = self.born(etime)
            self.assertTrue(out.isdigit(), (etime, out))
            self.assertAlmostEqual(int(out), now - secs, delta=5, msg=etime)


@unittest.skipIf(os.name == "nt", "Windows では ps でなく winproc で読む（下の BgWindows）")
class BgPidsNarrowPane(unittest.TestCase):
    """bg-count.sh の bg_pids が、幅の狭いペイン（Claude Code が statusline に渡す COLUMNS が小さい）でも裏のシェルを数える所。"""

    def test_a_long_command_line_is_not_cut_by_columns(self) -> None:
        # ps はコマンド行を COLUMNS の幅で切る。幅 86 のペインでは目印の shell-snapshots/snapshot- が切れて 0 本と数えた（タスク 7518c4）。
        # 本物の ps に、長いコマンド行の子を数えさせる（子の bash は、最後の : があるので sleep に置き換わらず、コマンド行が残る）
        script = (sl.ROOT / "statusline" / "bg-count.sh").read_text(encoding="utf-8")
        func = found(r"^bg_pids\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
        long = "/home/u/" + "x" * 120 + "/shell-snapshots/snapshot-bash-1-a.sh"
        got = subprocess.run([bash(), "-c", func + f'bash -c ": {long}; sleep 5; :" &\nkid=$!\nsleep 0.5\nbg_pids $$ | wc -l\nkill $kid'],
                             env={**os.environ, "COLUMNS": "40"}, capture_output=True, text=True, encoding="utf-8").stdout.strip()
        self.assertEqual(got, "1")


class BgWindows(unittest.TestCase):
    """tiers_bg が、Windows で会話の直下のシェルを数える所。"""

    def test_the_shells_of_both_tools_count_and_the_marked_watcher_does_not(self) -> None:
        bash_tool = '"C:\\Program Files\\Git\\bin\\bash.exe" -c "source /c/Users/u/.claude/shell-snapshots/snapshot-bash-a.sh && eval \'%s\'"'
        commands = [bash_tool % "sleep 60", bash_tool % "while :; do sleep 9; done # herdr:ignore",
                    'cmd.exe /d /s /c "pwsh.exe -Command $s = $env:CLAUDE_CODE_SHELL_LAUNCHER_SCRIPT"',
                    "claude.exe rg", '"C:\\Program Files\\Git\\bin\\bash.exe" -c "bash hooks/run-python.sh"', None]
        self.assertEqual(tiers_bg.shells(commands), 2)

    def test_only_what_hangs_under_the_talk_is_counted(self) -> None:
        # 会話 20 の直下は 30・31（裏のシェル）と 32（この処理を起動した statusline）。40 は 30 の子で、21 はほかの会話の物。33 は、20 の番号を
        # 前に持っていた別の会話が残したシェル（親を名乗る 20 より先に起きている）
        from vendor import winproc
        procs = {pid: winproc.Proc(parent, "bash.exe") for pid, parent in ((20, 1), (30, 20), (31, 20), (32, 20), (33, 20), (40, 30), (21, 10))}
        with unittest.mock.patch.multiple(winproc, table=lambda: procs, claude_chain=lambda: ([99, 32, 20], 20),
                                          started=lambda pid: 50.0 if pid == 33 else 100.0,
                                          command=lambda pid: "source /x/shell-snapshots/snapshot-bash-a.sh"):
            self.assertEqual(tiers_bg.windows(""), 2)

    def test_a_talk_that_is_not_found_leaves_a_reason(self) -> None:
        from vendor import winproc
        err = io.StringIO()
        with unittest.mock.patch.multiple(winproc, table=lambda: {9: winproc.Proc(1, "node.exe")}, claude_chain=lambda: ([9], None)), \
                contextlib.redirect_stderr(err):
            self.assertEqual(tiers_bg.windows(""), 0)
        self.assertIn("会話の Claude が見つからない（親の名前: node.exe）", err.getvalue())


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
class Sends(Base):
    """statusline.sh を丸ごと走らせ、画面に出す行と、herdr と使用率の控えへ送る物を見る。herdr は PATH の偽物で、受けた引数を書き残す。"""

    def talk(self) -> str:
        """走っている背景のサブエージェントが 1 本在る会話の記録。この試験を Claude の下で走らせても数えるよう、時刻は先の物にする。"""
        self.put(self.home / "talk.jsonl", "")
        self.put(self.home / "talk" / "subagents" / "agent-a1.meta.json", '{"requestShape": "background"}')
        self.put(self.home / "talk" / "subagents" / "agent-a1.jsonl", '{"type": "user", "timestamp": "2999-01-01T00:00:00Z", "message": {}}\n')
        return str(self.home / "talk.jsonl")

    def test_a_background_talk_reaches_the_pane_that_shows_it(self) -> None:
        bin_, got = self.home / "bin", self.home / "got"
        bin_.mkdir()
        panes = {"result": {"panes": [{"pane_id": "w2:p1", "workspace_id": "w2", "agent": "claude", "cwd": "/w/b"}]}}
        front = {"result": {"process_info": {"foreground_processes": [{"argv": ["claude", "attach", "job1"]}]}}}
        self.put(self.home / "panes.json", json.dumps(panes))
        self.put(self.home / "front.json", json.dumps(front))
        home = self.home.as_posix()
        (bin_ / "herdr").write_text(
            f'#!/bin/sh\ncase "$1 $2" in\n  "pane list") cat "{home}/panes.json" ;;\n  "pane process-info") cat "{home}/front.json" ;;\n'
            f'  "pane report-metadata") printf \'%s\\n\' "$@" > "{home}/got.part"; mv "{home}/got.part" "{home}/got" ;;\nesac\n',
            encoding="utf-8", newline="\n")
        (bin_ / "herdr").chmod(0o755)
        asked = {"transcript_path": self.talk(), "model": {"display_name": "Opus 5.6"}, "effort": {"level": "high"}, "cwd": str(self.home), "context_window": {
            "current_usage": {"input_tokens": 1000}, "used_percentage": 9, "context_window_size": 200000},
            "rate_limits": {"five_hour": {"used_percentage": 10, "resets_at": 9999999999}, "seven_day": {"used_percentage": 20, "resets_at": 9999999999}}}
        env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p1", "HERDR_WORKSPACE_ID": "w1",
               "CLAUDE_JOB_DIR": str(self.home / "jobs" / "job1"), "CLAUDE_CONFIG_DIR": str(self.home / ".claude-x"), "HOME": str(self.home),
               "XDG_CONFIG_HOME": str(self.home / "conf"), "XDG_STATE_HOME": str(self.home / "state"), "XDG_CACHE_HOME": str(self.home / "cache"),
               "TMPDIR": str(self.home)}
        out = subprocess.run([bash(), str(sl.ROOT / "statusline" / "statusline.sh")], input=json.dumps(asked), env=env,
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertIn("Opus 5.6/high", out)
        self.assertRegex(out, r"(?m)^⧖ バックグラウンド作業中 [1-9]\d* 本$")
        for _ in range(200):   # Windows では送るのは裏の回なので、少し待つ
            if got.exists():
                break
            time.sleep(0.1)
        sent = got.read_text(encoding="utf-8").split("\n")
        self.assertEqual(sent[2], "w2:p1", "環境変数のペインでなく、attach の居るペイン")
        self.assertIn("lim=ctx 9%    5h 10%   7d 20%", sent)
        self.assertIn("mdl=O56/hi", sent)
        limits = json.loads((self.home / "cache" / "claude-limits" / "x.json").read_text(encoding="utf-8"))
        self.assertEqual((limits["five_hour"]["used_percentage"], limits["seven_day"]["used_percentage"]), (10, 20))


@unittest.skipIf(os.name == "nt", "関数だけを切り出すと、Windows の jq の改行をそろえる包みが外れる（丸ごとの動きは上の Sends）")
@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "jq と bash が要る")
class BgPane(unittest.TestCase):
    """statusline.sh の bg_pane が、裏の会話（claude --bg）の送る先を、環境変数でなく `claude attach <job の id>` の居るペインで決める所。
    herdr は PATH の偽物で答える。"""

    def pane(self, fronts: Mapping[str, list[str]], cwd: str = "/w/a") -> tuple[str, str | None]:
        # fronts: ペインの id → 窓の前のプロセスの argv。ペインの場所は w1 だけ会話と同じ /w/a、ほかは /w/b。(答え, 控え)
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d, "bin")
            bin_.mkdir()
            panes = [{"pane_id": k, "workspace_id": k.split(":")[0], "agent": "claude", "cwd": "/w/a" if k.startswith("w1:") else "/w/b"}
                     for k in fronts]
            pathlib.Path(d, "list.json").write_text(json.dumps({"result": {"panes": panes}}), encoding="utf-8")
            for k, argv in fronts.items():
                pathlib.Path(d, k.replace(":", "_") + ".json").write_text(json.dumps(
                    {"result": {"process_info": {"foreground_processes": [{"argv": argv}]}}}), encoding="utf-8")
            (bin_ / "herdr").write_text(
                f'#!/bin/sh\ncase "$1 $2" in\n  "pane list") cat "{d}/list.json" ;;\n'
                f'  "pane process-info") f="{d}/$(echo "$4" | tr : _).json"; [ -f "$f" ] && cat "$f" ;;\nesac\n', encoding="utf-8")
            (bin_ / "herdr").chmod(0o755)
            script = (sl.ROOT / "statusline" / "statusline.sh").read_text(encoding="utf-8")
            funcs = "".join(found(rf"^{n}\(\) \{{\n.*?^\}}\n", script, re.M | re.S)[0] for n in ("shows_job", "bg_pane"))
            env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "TMPDIR": d}
            out = subprocess.run([bash(), "-c", funcs + 'bg_pane "$1" "$2"', "_", "job1", cwd],
                                 env=env, capture_output=True, text=True, encoding="utf-8").stdout.strip()
            cache = pathlib.Path(d, "tiers-bg-pane-job1")
            return out, cache.read_text(encoding="utf-8").strip() if cache.exists() else None

    def test_the_pane_holding_the_attach_is_taken_even_in_another_place(self) -> None:
        out, cache = self.pane({"w1:p1": ["claude", "attach", "job2"], "w2:p1": ["claude", "attach", "job1"]})
        self.assertEqual(out, "w2:p1 w2")
        self.assertEqual(cache, "w2:p1 w2")

    def test_no_attached_window_sends_nowhere_and_remembers_it(self) -> None:
        out, cache = self.pane({"w1:p1": ["claude", "attach", "job2"], "w2:p1": ["bash"]})
        self.assertEqual(out, "")
        self.assertEqual(cache, "-")


class Check(Base):
    def probe(self, uses: bool = True, link: bool = True, over: str | None = None) -> tuple[FakeProbe, str]:
        p = FakeProbe()
        p.env = self.env
        conf = "/c"
        if uses:
            p.files[os.path.join(conf, "settings.json")] = json.dumps({"statusLine": {"type": "command", "command": sl.command_for(conf)}})
        if link:
            p.dirs.add(str(sl.data_link(conf)))
        p.files[str(self.remote)] = BASE
        if over is not None:
            p.files[str(self.over)] = over
        return p, conf

    def one(self, p: FakeProbe, conf: str) -> Item:
        (item,) = tiers_check.check_statusline(p, [conf])
        return item

    def test_not_used_is_ok_and_says_how_to_start(self) -> None:
        item = self.one(*self.probe(uses=False))
        self.assertTrue(item["ok"])
        self.assertIn("tiers-statusline setup", item["found"] or "")

    def test_missing_link_or_override_points_to_setup(self) -> None:
        for kw in ({"link": False}, {"over": None}, {"over": "# 手で書いた\n" + BASE}):
            item = self.one(*self.probe(**kw))
            self.assertFalse(item["ok"], kw)
            self.assertIn("tiers-statusline setup --config-dir /c", item["fix"], kw)

    def test_rules_that_cannot_be_composed_point_to_refresh(self) -> None:
        p, conf = self.probe(over=sl.MARK + "\n")
        p.files[str(self.remote)] = 'id = "claude"\n'
        item = self.one(p, conf)
        self.assertFalse(item["ok"])
        self.assertIn("作れない", item["problem"] or "")

    def test_an_old_override_points_to_refresh_and_a_fresh_one_is_ok(self) -> None:
        want = sl.compose(BASE, sl.RULE.read_text(encoding="utf-8"))
        item = self.one(*self.probe(over=want.replace("2026.10.11.1", "2026.09.11.1")))
        self.assertEqual(item["fix"], ["tiers-statusline refresh"])
        self.assertTrue(self.one(*self.probe(over=want))["ok"])


if __name__ == "__main__":
    # 試験の失敗の訳が日本語なので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
