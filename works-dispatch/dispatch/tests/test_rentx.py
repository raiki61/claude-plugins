"""借りるか買うかの部品（rent-or-buy）への口 rentx.py と、会話の記録の最後の答えを読む claudex_talk.last_reply。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import time
import typing
import unittest

from . import DISPATCH
import rentx
from ports import chat_price, chat_talk
from . import scratch
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable


class Locate(unittest.TestCase):
    def test_the_checkout_next_door_comes_first(self) -> None:
        found = rentx.locate()
        self.assertEqual(pathlib.Path(given(found)), DISPATCH.parent.parent / "rent-or-buy" / "bin" / "rent-or-buy")

    def test_an_installed_copy_is_found_from_the_record_of_the_same_marketplace(self) -> None:
        d = pathlib.Path(scratch())
        here = d / "plugins" / "cache" / "m1" / "works-dispatch" / "1.0.0" / "dispatch" / "rentx.py"
        here.parent.mkdir(parents=True)
        here.write_text("")
        part = d / "plugins" / "cache" / "m1" / "rent-or-buy" / "0.1.0"
        (part / "bin").mkdir(parents=True)
        (part / "bin" / "rent-or-buy").write_text("")
        other = d / "elsewhere"
        record = {"plugins": {"rent-or-buy@m1": [{"scope": "project", "installPath": str(other)},
                                                  {"scope": "user", "installPath": str(part)}],
                              "rent-or-buy@m2": [{"scope": "user", "installPath": str(other)}]}}
        (d / "plugins" / chat_talk.PLUGINS_FILE).write_text(json.dumps(record))
        self.assertEqual(rentx.locate(here), str(part / "bin" / "rent-or-buy"))
        (d / "plugins" / chat_talk.PLUGINS_FILE).write_text("{")
        self.assertIsNone(rentx.locate(here))   # 控えが読めなければ無いと見る（呼ぶ側は決まった数で動く）

    def test_outside_the_cache_and_without_a_checkout_it_is_missing(self) -> None:
        here = pathlib.Path(scratch()) / "works-dispatch" / "dispatch" / "rentx.py"
        self.assertIsNone(rentx.locate(here))
        self.assertEqual(rentx.ask("keepalive", {}, launch=rentx.Launch(here=here)), (None, "借りるか買うかの部品（rent-or-buy）が入っていない"))

    def test_check_notes_a_missing_part_with_the_install_command(self) -> None:
        # 見つからないまま黙って決まった数で動かない（--check に注記を出す）。見つかれば出さない
        self.assertIsNone(rentx.missing_note())
        d = pathlib.Path(scratch())
        here = d / "plugins" / "cache" / "m1" / "works-dispatch" / "1.0.0" / "dispatch" / "rentx.py"
        note = rentx.missing_note(here)
        self.assertIn("決まった数で動く", given(note))
        self.assertIn("claude plugin install rent-or-buy@m1", given(note))


class Prices(unittest.TestCase):
    def test_the_read_rates_agree_with_the_parts_price_table(self) -> None:
        # 倍率の表（claudex_price）と部品の値段表の写しは、同じ公式の値段を別に持つ。写しを取り直して新しいモデルが入ったら、表にも足す
        table = json.loads((DISPATCH.parent.parent / "rent-or-buy" / "prompt_cache" / "snapshot.json").read_text(encoding="utf-8"))
        for name, entry in table["models"].items():
            with self.subTest(name):
                self.assertIsNotNone(chat_price.read_rate(name), f"{name} が claudex_price.CACHE_READ_RATES に無い")
                self.assertAlmostEqual(entry["cache_read_input_token_cost"] / entry["input_cost_per_token"], chat_price.read_rate(name))


class Ask(unittest.TestCase):
    def run_with(self, stdout: str, code: int = 0) -> tuple[list[tuple[list[str], str]], Callable[..., subprocess.CompletedProcess[str]]]:
        seen: list[tuple[list[str], str]] = []

        def runner(argv: list[str], *, input: str, **kw: object) -> subprocess.CompletedProcess[str]:
            seen.append((argv, input))
            return subprocess.CompletedProcess(argv, code, stdout, "")
        return seen, runner

    def test_it_returns_the_answer_or_a_reason(self) -> None:
        seen, runner = self.run_with(json.dumps({"action": "rent", "next_at": "2026-10-24T00:04:00Z"}))
        got, why = rentx.ask("keepalive", {"spent": 0}, transcript="/t.jsonl", launch=rentx.Launch(runner=runner))
        self.assertEqual((given(got)["action"], why), ("rent", None))
        self.assertEqual(seen[0][0][2:], ["keepalive", "--transcript", "/t.jsonl"])
        self.assertEqual(json.loads(seen[0][1]), {"spent": 0})
        for out, code, head in (("x", 0, "出力が JSON でない"), ("[]", 0, "出力が表でない"),
                                (json.dumps({"error": "bad_input", "why": "w"}), 2, "答えなかった（終了コード 2"),
                                (json.dumps({"action": "wait"}), 0, "action が rent・buy のどちらでもない")):
            got, why = rentx.ask("compact", {}, launch=rentx.Launch(runner=self.run_with(out, code)[1]))
            self.assertIsNone(got)
            self.assertIn(head, given(why))

    def test_the_real_part_answers_a_keepalive_with_its_next_time(self) -> None:
        # リポジトリの隣の部品を本当に起動する（試験は記録を書かせず、値段を取りに行かせない。tests/__init__.py）
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(0))
        got, why = rentx.ask("keepalive", {"model": "claude-opus-5-5", "lifetime": 300, "context_tokens": 100000, "spent": 0,
                                           "certain": True, "last_request_at": at})
        self.assertIsNone(why)
        self.assertEqual((given(got)["action"], given(got)["next_at"]), ("rent", "1970-01-01T00:04:00Z"))
        got, why = rentx.ask("keepalive", {"lifetime": 300})
        self.assertIsNone(got)
        self.assertIn("終了コード 2", given(why))


class LastReply(unittest.TestCase):
    def test_it_reads_the_last_answer_and_the_text_that_started_the_turn(self) -> None:
        path = os.path.join(scratch(), "t.jsonl")
        rows = [{"type": "user", "message": {"content": "前の文"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "前の答え"}]}},
                {"type": "user", "message": {"content": "問い"}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "x"}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "content": "r"}]}},
                {"type": "assistant", "isSidechain": True, "message": {"content": [{"type": "text", "text": "下請け"}]}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "答え"}]}},
                {"type": "system", "subtype": "stop_hook_summary"}]
        pathlib.Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.assertEqual(chat_talk.last_reply({"transcript_path": path}), ("答え", "問い"))
        # compact の要約の行で始まったターンは、要約の中に引いた文（焦点の問いなど）で当たらないよう、始めた文を空にする
        summary = {"type": "user", chat_talk.COMPACT_SUMMARY: True, "message": {"content": "This session is being continued … 問い"}}
        rows[-3:] = [summary, rows[-2], rows[-1]]
        pathlib.Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.assertEqual(chat_talk.last_reply({"transcript_path": path}), ("答え", ""))
        self.assertIsNone(chat_talk.last_reply({"transcript_path": "/none/t.jsonl"}))
        self.assertIsNone(chat_talk.last_reply({}))


if __name__ == "__main__":
    unittest.main()
