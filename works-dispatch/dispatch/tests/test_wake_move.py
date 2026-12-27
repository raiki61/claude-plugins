"""wake_move: 待ち受けがほかのアカウントへ移すかを決める部品（タスク 1abaa4）。1 つのアカウントで使う人には何もしないことと、移す費用の安い時の見分け。"""

from __future__ import annotations

import json
import os
import pathlib
import typing
import unittest

from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import DISPATCH  # noqa: F401
import config
import wake_move
import wakenames
from . import scratch
from .typed import wake_plan
from .wake_cases import accounts_config

if typing.TYPE_CHECKING:
    from porttypes import Payload


class Movable(unittest.TestCase):
    """移せる先が設定に無ければ、控えも読まず、ログにも属性にも書かない（1 つのアカウントで使う人の画面とログに、この仕組みの行を出さない）。"""

    HOT = {"five_hour": {"used_percentage": 99, "resets_at": 10 ** 10}, "seven_day": {"used_percentage": 99, "resets_at": 10 ** 10}}

    def test_nothing_is_read_or_written_without_another_account_to_move_to(self) -> None:
        d = scratch()
        got = wake_plan(os.path.join(d, "無い場所"), InboxDir(os.path.join(d, "無い受信箱")), root=d)   # 書けば落ちる
        table = {  # 場合: 設定（今のアカウントは a1）
            "アカウントが 1 つ": accounts_config({"a1": self.HOT}),
            "ほかは名指しのときだけ使うアカウント": accounts_config({"a1": self.HOT, "nim": self.HOT}, named_only=("nim",)),
        }
        for case, path in table.items():
            with self.subTest(case):
                attrs = {"config": path, "account": "a1"}
                self.assertIsNone(wake_move.judge(got, Attrs.of(attrs), False, env={}))
                self.assertFalse(wake_move.movable(config.load(attrs["config"], {}), Attrs.of(attrs)))
        # 設定のファイルが無い（既定のアカウント 1 つ）
        self.assertIsNone(wake_move.judge(got, Attrs.of({"config": os.path.join(d, "無い.toml"), "account": "default"}), False, env={}))
        self.assertFalse(os.path.exists(got["inbox"]))
        # ほかのアカウントへの予約が在れば、設定にほかのアカウントが無くても judge は読む（使えない予約を外すため）。今のアカウントのまま
        # 起動し直す印（follow_main が 1 つのアカウントでも書く）は数えない
        cfg = config.load(accounts_config({"a1": self.HOT}), {})
        self.assertTrue(wake_move.movable(cfg, Attrs.of({"account": "a1", wakenames.MOVE_TO: "a2"})))
        self.assertFalse(wake_move.movable(cfg, Attrs.of({"account": "a1", wakenames.MOVE_TO: "a1"})))


class Light(unittest.TestCase):
    """移す費用の安い時: タスクの区切りか、文脈が compact の床より短い。"""

    def transcript(self, tokens: int) -> Payload:
        path = os.path.join(scratch(), "t.jsonl")
        row = {"message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": tokens - 10, "cache_creation_input_tokens": 0}}}
        pathlib.Path(path).write_text(json.dumps(row) + "\n", encoding="utf-8")
        return {"transcript_path": path}

    def test_a_break_or_a_short_context_is_cheap(self) -> None:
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
                payload: Payload = self.transcript(tokens) if tokens else {}
                self.assertEqual(wake_move.light(payload, Attrs.of(attrs)), want)


if __name__ == "__main__":
    unittest.main()
