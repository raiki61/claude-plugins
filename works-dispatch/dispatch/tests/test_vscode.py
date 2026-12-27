"""vscode.py（送り終えた PR の /catchup のページを、attention の拡張に頼んでフォーカスを取らずに VS Code の窓に開く口）の試験。
拡張は偽物（~/.cache/attention/opener/ の下のファイルを、拡張の代わりに試験が読み書きする）。"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import typing
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import vscode  # noqa: E402
from . import scratch  # noqa: E402
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any
    from _typeshed import StrPath
    from smalltypes import OpenerAck


class Clock:
    """時計と sleep の偽物。sleep のたびに on_sleep（拡張の代わり）を呼んで時を進める。"""
    def __init__(self, on_sleep: Callable[[], object] | None = None) -> None:
        self.now = 10_000.0
        self.on_sleep = on_sleep or (lambda: None)

    def __call__(self) -> float:
        return self.now

    def sleep(self, sec: float) -> None:
        self.now += sec
        self.on_sleep()


if typing.TYPE_CHECKING:
    _Answered = tuple[int, dict[str, list[OpenerAck]]]


class Opener(unittest.TestCase):
    def setUp(self) -> None:
        self.home = pathlib.Path(scratch())
        self.base = vscode.opener_dir(self.home)

    def beat(self, pid: str, age: float, clock: Clock, mark: str = '{"proto": 2}') -> None:
        p = self.base / "alive" / f"{pid}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(mark)
        os.utime(p, (clock.now - age, clock.now - age))

    def requests(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text()) for p in sorted((self.base / "requests").glob("*.json"))]

    def answer(self, pids: list[str], ok: bool = True, error: str = "") -> None:
        """動いている窓（pids）の拡張が、まだ答えていない頼みのすべてに答える。"""
        for req in self.requests():
            for pid in pids:
                ack = self.base / "acks" / f"{req['id']}.{pid}.json"
                if not ack.exists():
                    ack.parent.mkdir(parents=True, exist_ok=True)
                    ack.write_text(json.dumps({"ok": ok, "error": error, "window": "w"}))

    def test_page_path_follows_the_catchup_layout(self) -> None:
        self.assertEqual(vscode.page_path("o/r", 12, home=self.home),
                         self.home / ".cache" / "attention" / "catchup" / "o-r" / "12.html")

    def test_no_live_window_writes_nothing(self) -> None:
        clock = Clock()
        self.beat("1", vscode.BEAT_STALE_SEC + 1, clock)   # 古い印は死んだ窓
        self.assertIsNone(vscode.request_all(["/p/1.html"], self.home, clock, clock.sleep))
        self.assertFalse((self.base / "requests").exists())

    def test_only_windows_that_read_preview_are_asked_and_waited_for(self) -> None:
        # 印に proto が無い・2 より小さい・読めない窓は preview を読み捨てる前の版なので、数えずに待たない
        clock = Clock()
        for pid, mark in (("1", "{}"), ("2", '{"proto": 1}'), ("3", "{")):
            self.beat(pid, 0, clock, mark)
        self.assertIsNone(vscode.request_all(["/p/1.html"], self.home, clock, clock.sleep))
        self.beat("4", 0, clock)
        clock.on_sleep = lambda: self.answer(["1", "4"])   # 前の版の窓も同じ頼みを読んで答えるが、数えない
        start = clock.now
        waited, answers = given(vscode.request_all(["/p/1.html"], self.home, clock, clock.sleep))
        self.assertEqual((waited, len(answers["/p/1.html"])), (1, 1))
        self.assertLess(clock.now - start, 1)   # 頼んだ窓が答えたら待たない
        self.assertEqual(list((self.base / "acks").glob("*.json")), [])

    def test_every_page_is_asked_once_and_answers_are_gathered_then_cleaned(self) -> None:
        seen: list[dict[str, Any]] = []
        names: list[str] = []

        def extension() -> None:
            seen.extend(self.requests())
            names.extend(os.listdir(self.base / "requests"))
            self.answer(["1", "2"])
        clock = Clock(extension)
        self.beat("1", 0, clock)
        self.beat("2", 5, clock)
        start = clock.now
        waited, answers = given(vscode.request_all(["/p/1.html", "/p/2.html"], self.home, clock, clock.sleep))
        self.assertEqual(waited, 2)
        # 頼みは全件を先に書く（返事を待ってから次を書かない）。プレビューのタブで置き換わらないよう preview は偽
        self.assertEqual(sorted(r["path"] for r in seen), ["/p/1.html", "/p/2.html"])
        # 拡張が要る形: <id>.json の名前・文字列の id と path・数の at（欠けると拡張は黙って捨てる）。書きかけの .tmp は残さない
        self.assertTrue(all(r["view_type"] == vscode.VIEW_TYPE and r["preview"] is False and isinstance(r["id"], str)
                            and r["at"] == start for r in seen))
        self.assertEqual(sorted(names), sorted(f"{r['id']}.json" for r in seen))
        self.assertEqual({p: len(a) for p, a in answers.items()}, {"/p/1.html": 2, "/p/2.html": 2})
        self.assertEqual(self.requests(), [])
        self.assertEqual(list((self.base / "acks").glob("*.json")), [])

    def test_waiting_stops_when_answers_stop_coming(self) -> None:
        clock = Clock()
        self.beat("1", 0, clock)
        start = clock.now
        waited, answers = given(vscode.request_all(["/p/1.html"], self.home, clock, clock.sleep))
        self.assertEqual((waited, answers), (1, {"/p/1.html": []}))
        self.assertLess(clock.now - start, vscode.ACK_WAIT_SEC + 1)

    def test_waiting_goes_on_while_answers_keep_coming(self) -> None:
        # 返事が 1 件来るたびに待ちは延び、来なくなってから ACK_WAIT_SEC で返す（窓 2 個のうち 1 個だけが答える）
        clock = Clock()
        steps = iter([(vscode.ACK_WAIT_SEC - 1, None), (0.1, "1")])

        def extension() -> None:
            step = next(steps, None)
            if step:
                clock.now += step[0]
                if step[1]:
                    self.answer([step[1]])
        clock.on_sleep = extension
        self.beat("1", 0, clock)
        self.beat("2", 0, clock)
        start = clock.now
        waited, answers = given(vscode.request_all(["/p/1.html"], self.home, clock, clock.sleep))
        self.assertEqual((waited, len(answers["/p/1.html"])), (2, 1))
        self.assertGreater(clock.now - start, vscode.ACK_WAIT_SEC + vscode.ACK_WAIT_SEC - 1)


class OpenPages(unittest.TestCase):
    def fake(self, result: _Answered | Callable[[list[str]], _Answered] | None) -> tuple[list[list[str]], vscode.Request]:
        calls: list[list[str]] = []

        def request(paths: list[str], home: StrPath | None) -> _Answered | None:
            calls.append(paths)
            return result(paths) if callable(result) else result
        return calls, request

    def test_unset_flag_opens_like_attention(self) -> None:
        calls, request = self.fake(lambda ps: (2, {p: [{"ok": True}, {"ok": True}] for p in ps}))
        line = vscode.open_pages(["/p/1.html", "/p/2.html"], env={}, request=request)
        self.assertEqual(calls, [["/p/1.html", "/p/2.html"]])
        self.assertEqual(line, "/catchup のページ 2 件を、VS Code の窓 2 個でフォーカスを取らずに開いた")

    def test_flag_zero_does_not_ask(self) -> None:
        calls, request = self.fake(None)
        line = vscode.open_pages(["/p/1.html"], env={"ATTENTION_CATCHUP_OPEN": "0"}, request=request)
        self.assertEqual(calls, [])
        self.assertIn("ATTENTION_CATCHUP_OPEN=0", given(line))
        self.assertIn("/p/1.html", given(line))

    def test_no_window_shows_paths_and_the_setup(self) -> None:
        _, request = self.fake(None)
        line = vscode.open_pages(["/p/1.html", "/p/2.html"], env={"ATTENTION_CATCHUP_OPEN": "1"}, request=request)
        self.assertIn("/catchup setup", given(line))
        self.assertIn("/p/1.html、/p/2.html", given(line))

    def test_pages_left_unopened_are_named_with_the_reason(self) -> None:
        _, request = self.fake((1, {"/p/1.html": [{"ok": True}], "/p/2.html": [{"ok": False, "error": "置き場の外"}]}))
        line = vscode.open_pages(["/p/1.html", "/p/2.html"], env={}, request=request)
        self.assertIn("1 件を開き、1 件は開いていない", given(line))
        self.assertIn("置き場の外", given(line))
        self.assertTrue(given(line).endswith(": /p/2.html"))
        _, request = self.fake((1, {"/p/1.html": []}))
        self.assertIn("応えなかった", given(vscode.open_pages(["/p/1.html"], env={}, request=request)))

    def test_nothing_to_open_and_failure_inside(self) -> None:
        _, request = self.fake(None)
        self.assertIsNone(vscode.open_pages([], env={}, request=request))

        def boom(paths: list[str], home: StrPath | None) -> typing.NoReturn:
            raise RuntimeError("x")
        self.assertIn("RuntimeError", given(vscode.open_pages(["/p/1.html"], env={}, request=boom)))


if __name__ == "__main__":
    unittest.main()
