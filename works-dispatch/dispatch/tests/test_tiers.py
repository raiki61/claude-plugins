"""--check が要るツールの段の点検（tiers プラグイン）を呼ぶ形と、その口 tierx の試験。tiers そのものは起動しない。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import tempfile
import typing
import unittest

from .portstubs import swap
from . import DISPATCH  # noqa: F401
from .dispatch_cases import FakePorts, make_cfg, run_main
import config
import tierx
import wiring
from .typed import given, noted

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import Any
    from smalltypes import TierResult


def result(*bad: str) -> Any:
    """tiers --json の出力の形（TierResult に無い missing・manual も持つ JSON）。"""
    checks = [{"tier": 1, "name": n, "ok": False, "problem": f"{n} が無い", "fix": [f"{n} を入れる"], "manual": True} for n in bad]
    return {"schema": 1, "tier": 2, "ok": not bad, "missing": len(bad), "checks": checks}


def entry_line(case: unittest.TestCase, line: str) -> None:
    """足りないツールの並びの後に付く案内の行。言い回しは人が読むだけなので見ず、人が打つ入口（/tiers:check）と、会話が Bash のツールで
    打てる入口（tiers --tier 2。部署の回が要る段）を名指すことと、ツールの行（「- 」の頭）でないことを見る。"""
    case.assertFalse(line.startswith("-"), line)
    case.assertIn("/tiers:check", line)
    case.assertIn("tiers --tier 2", line)


class TiersPorts(FakePorts):
    """段の点検だけ answer を返す口。点検に渡された物と、始める前の確かめを回したかを控える。"""

    def __init__(self, answer: TierResult | Exception) -> None:
        super().__init__([])
        self.answer = answer
        self.asked: list[Iterable[str]] = []
        self.preflighted = False

    def tiers(self, launchers: Iterable[str]) -> TierResult:
        self.asked.append(launchers)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def preflight(self, cfg: config.Config, task: bool = False) -> tuple[list[str], list[str]]:
        self.preflighted = True
        return super().preflight(cfg, task)


class CheckCallsTiers(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg, self.root = make_cfg()

    def ports(self, answer: TierResult | Exception) -> TiersPorts:
        return TiersPorts(answer)

    def test_missing_tools_stop_with_how_to_install_before_the_rest(self) -> None:
        ports = self.ports(result("gh"))
        rc, out = run_main(["--config", self.cfg, "--check"], ports)
        self.assertEqual(rc, 2)
        self.assertIn("- 段 1 gh: gh が無い（入れ方（手で）: gh を入れる）", out)
        self.assertFalse(ports.preflighted)
        self.assertIn("/tiers:check", out)

    def test_guide_lines_of_tiers_are_shown_under_each_missing_tool(self) -> None:
        got = result("herdr", "gh")
        got["checks"][0]["guide"] = ["herdr を入れる前に読む", "入ったかは herdr --version で確かめる"]
        got["checks"][1]["guide"] = []
        rc, out = run_main(["--config", self.cfg, "--check"], self.ports(got))
        self.assertEqual(rc, 2)
        lines = out.splitlines()
        at = lines.index("- 段 1 herdr: herdr が無い（入れ方（手で）: herdr を入れる）")
        self.assertEqual(lines[at + 1:at + 4], ["  - herdr を入れる前に読む", "  - 入ったかは herdr --version で確かめる",
                                                "- 段 1 gh: gh が無い（入れ方（手で）: gh を入れる）"])
        # 足りないツールの並びの直ぐ後に、案内の行が続く
        entry_line(self, lines[at + 4])

    def test_launch_commands_of_the_accounts_are_passed(self) -> None:
        ports = self.ports(result())
        rc, out = run_main(["--config", self.cfg, "--check"], ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(ports.asked, [["claude-a1"]])
        self.assertTrue(ports.preflighted)

    def test_tiers_sees_the_config_dir_of_the_pane_shell_not_of_this_session(self) -> None:
        # 起動コマンド claude のログインと設定のフォルダ（feedbackDrafts の点検）は、ペインで起きるシェルの CLAUDE_CONFIG_DIR で決まる
        seen: list[Mapping[str, str] | None] = []
        patcher = swap(tierx, "check", tierx.check)(lambda launchers, env=None, *rest: noted(seen, env, result()))
        patcher.start()
        self.addCleanup(patcher.stop)
        ports = wiring.Ports(env={"PATH": "/bin", "CLAUDE_CONFIG_DIR": "/h/.claude-session"}, login_config_dir=lambda: None)
        ports.tiers(["claude"])
        self.assertNotIn("CLAUDE_CONFIG_DIR", given(seen[0]))
        ports = wiring.Ports(env={"PATH": "/bin", "CLAUDE_CONFIG_DIR": "/h/.claude-session"}, login_config_dir=lambda: "/h/.claude-pane")
        ports.tiers(["claude"])
        self.assertEqual(given(seen[1])["CLAUDE_CONFIG_DIR"], "/h/.claude-pane")

    def test_without_the_part_it_stops_instead_of_saying_nothing_is_missing(self) -> None:
        # 段の点検を回せないまま「足りない物は無い」と言うと、herdr が動いていなくても通ってしまう
        ports = self.ports(tierx.TierError("段の点検の部品が見つからない"))
        rc, out = run_main(["--config", self.cfg, "--check"], ports)
        self.assertEqual(rc, 2, out)
        self.assertIn("段の点検の部品が見つからない", out)
        self.assertNotIn("足りない物は無い", out)


class Locate(unittest.TestCase):
    def test_path_entry_wins_and_has_no_extension(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            entry = pathlib.Path(d) / "tiers"
            entry.write_text("", encoding="utf-8")
            self.assertEqual(tierx.locate({"PATH": os.pathsep.join(["", d])}, here=__file__), str(entry))

    def test_falls_back_to_the_sibling_plugin_in_the_checkout(self) -> None:
        here = pathlib.Path(tierx.__file__)
        got = tierx.locate({"PATH": ""}, here=str(here))
        self.assertEqual(pathlib.Path(given(got)), here.resolve().parent.parent.parent / "tiers" / "bin" / "tiers")

    def put_installed(self, d: str) -> tuple[pathlib.Path, pathlib.Path]:
        # プラグインの置き場は <設定のフォルダ>/plugins/cache/<マーケットプレイス>/<名前>/<版>/。版の字は commit の SHA（docs/adr/0078）
        cache = pathlib.Path(d).resolve() / "plugins" / "cache"
        for v, when in (("0123456789ab", 300), ("ffffffffffff", 100), ("aaaaaaaaaaaa", 200)):
            entry = cache / "m" / "tiers" / v / "bin" / "tiers"
            entry.parent.mkdir(parents=True)
            entry.write_text("", encoding="utf-8")
            os.utime(entry.parent.parent, (when, when))
        return cache, cache / "m" / "works-dispatch" / "0.19.0" / "dispatch" / "tierx.py"

    def test_falls_back_to_the_tiers_the_install_record_points_to(self) -> None:
        # Claude Code の会話の外（PATH に依存の bin/ が無い）から --check を打つとき。入れた物の控えが指す置き場を選ぶ
        with tempfile.TemporaryDirectory() as d:
            cache, here = self.put_installed(d)
            (cache.parent / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {"tiers@m": [
                {"scope": "project", "installPath": str(cache / "m" / "tiers" / "0123456789ab")},
                {"scope": "user", "installPath": str(cache / "m" / "tiers" / "aaaaaaaaaaaa")}]}}), encoding="utf-8")
            got = tierx.locate({"PATH": ""}, here=str(here))
            self.assertEqual(pathlib.Path(given(got)), cache / "m" / "tiers" / "aaaaaaaaaaaa" / "bin" / "tiers")

    def test_falls_back_to_the_newest_folder_when_the_record_is_missing(self) -> None:
        # 控えが無ければ、版の字（SHA）に順が無いので、置き場のフォルダの時刻がいちばん新しい物
        with tempfile.TemporaryDirectory() as d:
            cache, here = self.put_installed(d)
            got = tierx.locate({"PATH": ""}, here=str(here))
            self.assertEqual(pathlib.Path(given(got)), cache / "m" / "tiers" / "0123456789ab" / "bin" / "tiers")

    def test_none_when_nowhere(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(tierx.locate({"PATH": d}, here=str(pathlib.Path(d) / "a" / "b.py")))


class Check(unittest.TestCase):
    def runner(self, stdout: str, code: int = 0) -> tuple[Callable[..., subprocess.CompletedProcess[str]], list[list[str]]]:
        seen: list[list[str]] = []

        def run(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
            seen.append(argv)
            return subprocess.CompletedProcess(argv, code, stdout, "")
        return run, seen

    def test_asks_for_tier_2_in_json_with_each_launcher(self) -> None:
        run, seen = self.runner(json.dumps(result()))
        got = tierx.check(["claude-x", "claude-y"], env={"PATH": ""}, runner=run)
        self.assertTrue(got["ok"])
        self.assertEqual(seen[0][2:], ["--tier", "2", "--json", "--launcher", "claude-x", "--launcher", "claude-y"])

    def test_missing_tools_are_a_result_not_an_error(self) -> None:
        run, _ = self.runner(json.dumps(result("herdr")), code=1)
        got = tierx.check([], env={"PATH": ""}, runner=run)
        self.assertEqual(tierx.problems(got), ["段 1 herdr: herdr が無い（入れ方（手で）: herdr を入れる）"])
        # guide の無い前の版の tiers（0.1.1 まで）でも、案内の行を出さずに読める
        report = tierx.report(got)
        self.assertEqual(report[:-1], ["- 段 1 herdr: herdr が無い（入れ方（手で）: herdr を入れる）"])
        entry_line(self, report[-1])
        self.assertEqual(tierx.report(result()), [])

    def test_not_json_or_other_shape_is_an_error(self) -> None:
        for out in ("Traceback ...", json.dumps({"schema": 2, "checks": []})):
            run, _ = self.runner(out, code=1)
            with self.assertRaises(tierx.TierError):
                tierx.check([], env={"PATH": ""}, runner=run)

    def test_no_entry_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(tierx.TierError):
                tierx.check([], env={"PATH": d}, here=str(pathlib.Path(d) / "a" / "b.py"))

    def plugin(self, d: str, deps: Sequence[object]) -> pathlib.Path:
        """d/wd に依存を書いた plugin.json を置き、その中の dispatch/tierx.py の場所を返す。"""
        root = pathlib.Path(d) / "wd"
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "wd", "dependencies": deps}), encoding="utf-8")
        return root / "dispatch" / "tierx.py"

    def test_no_entry_names_the_install_command_with_the_declared_marketplace(self) -> None:
        # 依存は claude plugin update では入らない（install・/reload-plugins などでだけ入る）ので、入れるコマンドをそのまま出す
        with tempfile.TemporaryDirectory() as d:
            here = self.plugin(d, [{"name": "tiers", "marketplace": "lab"}])
            with self.assertRaises(tierx.TierError) as e:
                tierx.check([], env={"PATH": d}, here=str(here))
        self.assertIn("claude plugin install tiers@lab", str(e.exception))
        self.assertIn("/reload-plugins", str(e.exception))

    def test_no_entry_without_a_declared_marketplace_names_the_command_with_a_blank(self) -> None:
        for deps in (["tiers"], [{"name": "tiers"}], []):
            with tempfile.TemporaryDirectory() as d:
                here = self.plugin(d, deps)
                with self.assertRaises(tierx.TierError) as e:
                    tierx.check([], env={"PATH": d}, here=str(here))
            self.assertIn("claude plugin install tiers@<works-dispatch を入れたマーケットプレイス>", str(e.exception), deps)


if __name__ == "__main__":
    unittest.main()
