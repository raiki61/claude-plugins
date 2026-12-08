"""wake_move: 待ち受けがほかのアカウントへ移すかを決める部品（タスク 1abaa4）。1 つのアカウントで使う人には何もしないことと、移す費用の安い時の見分け。"""

import json
import os
import pathlib
import unittest

from . import DISPATCH  # noqa: F401
import config
import wake_move
import wakenames
from . import scratch


class Movable(unittest.TestCase):
    """移せる先が設定に無ければ、控えも読まず、ログにも属性にも書かない（1 つのアカウントで使う人の画面とログに、この仕組みの行を出さない）。"""

    def config(self, d, accounts):
        path = os.path.join(d, "c.toml")
        rows = ", ".join(f'{{ name = "{n}", command = "c-{n}"{", named_only = true" if only else ""} }}' for n, only in accounts)
        pathlib.Path(path).write_text(f"limits_dir = '{d}'\naccounts = [{rows}]\n", encoding="utf-8")
        hot = {"five_hour": {"used_percentage": 99, "resets_at": 10 ** 10}, "seven_day": {"used_percentage": 99, "resets_at": 10 ** 10}}
        for n, _ in accounts:
            pathlib.Path(d, f"{n}.json").write_text(json.dumps(hot), encoding="utf-8")
        return path

    def test_nothing_is_read_or_written_without_another_account_to_move_to(self):
        d = scratch()
        got = {"inbox": os.path.join(d, "無い受信箱"), "cwd": os.path.join(d, "無い場所"), "root": d}   # 書けば落ちる
        table = {  # 場合: (アカウントの並び〔名, 名指しのときだけか〕, 今のアカウント)
            "アカウントが 1 つ": ([("a1", False)], "a1"),
            "ほかは名指しのときだけ使うアカウント": ([("a1", False), ("nim", True)], "a1"),
        }
        for case, (accts, mine) in table.items():
            with self.subTest(case):
                attrs = {"config": self.config(scratch(), accts), "account": mine}
                self.assertIsNone(wake_move.judge(got, attrs, False, env={}))
                self.assertFalse(wake_move.movable(config.load(attrs["config"], {}), attrs))
        # 設定のファイルが無い（既定のアカウント 1 つ）
        self.assertIsNone(wake_move.judge(got, {"config": os.path.join(d, "無い.toml"), "account": "default"}, False, env={}))
        self.assertFalse(os.path.exists(got["inbox"]))
        # ほかのアカウントへの予約が在れば、設定にほかのアカウントが無くても judge は読む（使えない予約を外すため）。今のアカウントのまま
        # 起動し直す印（follow_main が 1 つのアカウントでも書く）は数えない
        cfg = config.load(self.config(scratch(), [("a1", False)]), {})
        self.assertTrue(wake_move.movable(cfg, {"account": "a1", wakenames.MOVE_TO: "a2"}))
        self.assertFalse(wake_move.movable(cfg, {"account": "a1", wakenames.MOVE_TO: "a1"}))


class Light(unittest.TestCase):
    """移す費用の安い時: タスクの区切りか、文脈が compact の床より短い。"""

    def transcript(self, tokens):
        path = os.path.join(scratch(), "t.jsonl")
        row = {"message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": tokens - 10, "cache_creation_input_tokens": 0}}}
        pathlib.Path(path).write_text(json.dumps(row) + "\n", encoding="utf-8")
        return {"transcript_path": path}

    def test_a_break_or_a_short_context_is_cheap(self):
        floor = wakenames.COMPACT_FLOOR
        table = {  # 場合: (属性, 文脈のトークン〔None は記録が無い〕, 安いか)
            "タスクが無い": ({}, floor * 3, True),
            "結果報告し終えた": ({"ask": "q1", "delivered": "q1"}, floor * 3, True),
            "タスクの途中で文脈が床より短い（compact の後など）": ({"ask": "q1"}, floor - 1, True),
            "タスクの途中で文脈が床に届いた": ({"ask": "q1"}, floor, False),
            "タスクの途中で文脈を読めない": ({"ask": "q1"}, None, False),
        }
        for case, (attrs, tokens, want) in table.items():
            with self.subTest(case):
                payload = self.transcript(tokens) if tokens else {}
                self.assertEqual(wake_move.light(payload, attrs), want)


if __name__ == "__main__":
    unittest.main()
