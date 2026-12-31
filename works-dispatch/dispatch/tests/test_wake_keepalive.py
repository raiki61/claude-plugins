"""keepalive（キャッシュの寿命が切れる前の文）と、遅れて送る止まる前の差し戻し（wake_warm.Warm・Late）。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, SessionId
from kit.outcome import Refused
from deptattrs import Attrs
import health
import inboxio
import stops
import placeattrs
import wake_vacant
import wake_warm
import wake_compact
import wake_window
from ports import chat_price, chat_talk
import wakemark
import wakenames
import wakestate
from nodes import deliver, wake
from .portstubs import swap
from . import scratch
from .wake_cases import dept_line
from .typed import answered, given, noted, refusal, scratch_inbox, scratch_place, taken, wake_plan, without

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from contextlib import AbstractContextManager
    from companytypes import Keepalive as KeepaliveConf
    from porttypes import Payload
    from renttypes import KeepPlan, RentAction, RentAnswer, RentHeard
    from taskcore.viewtypes import LogRow


class Keepalive(unittest.TestCase):
    """keepalive: 仕事が終わらないままターンを終えた会話に、キャッシュの寿命が切れる前に文を渡す（wake_warm.Warm・warm_for）。"""

    def setUp(self) -> None:
        self.inbox, self.place, self.cwd = scratch_inbox(), scratch_place(), scratch()
        self.log = os.path.join(self.cwd, "talk.jsonl")
        pathlib.Path(self.log).write_text("{}\n", encoding="utf-8")
        self.got = wake_plan(self.cwd, self.inbox, self.place)
        self.payload: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1"), "transcript_path": self.log,
                                 "background_tasks": [{"id": "b1", "type": "shell", "status": "running"},
                                                      {"id": "b0", "type": "subagent", "status": "completed"}]}
        self.conf: KeepaliveConf = {"every": 210, "text": "（keepalive）", "ttl": 300, "limit": 2}
        self.clock = [1000.0]
        self.attrs: dict[str, str] = {"ask": "a1"}   # 結果報告していないタスクを受けている部署
        quiet = swap(wake_compact, "RENT", wake_compact.RENT)(lambda scene, facts, transcript: Refused("試験では部品に聞かない"))   # 決まった数で動く
        quiet.start()
        self.addCleanup(quiet.stop)

    @staticmethod
    def part_says(heard: RentHeard) -> AbstractContextManager[object]:
        """借りるか買うかの部品が、いつも heard と答える間。"""
        return swap(wake_compact, "RENT", wake_compact.RENT)(lambda scene, facts, transcript: heard)

    def conf_of(self, cwd: str, attrs: Attrs, /, *, read: float) -> KeepaliveConf:
        return self.conf

    def warm(self, tasks: Sequence[str] = ("b1",)) -> wake_warm.Warm:
        return wake_warm.Warm(wakestate.Turn(self.got, self.payload), wake_warm.Wait(list(tasks)), wake_warm.Terms(self.conf),
                              placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))

    def skipped(self) -> list[str | None]:
        return [r["detail"] for r in inboxio.watch_records(self.inbox) if r.get("status") == "skipped"]

    def why(self, attrs: Mapping[str, str]) -> str | None:
        """送らない訳（ログの skipped の行の detail）。訳の文は人が読むだけなので、1 か所の定義（wake_warm.work_unwanted）から引き、
        試験は、どの属性でどの訳の行を残したか・訳どうしが分かれているかで見る。"""
        return wake_warm.work_unwanted(self.got, Attrs.of(attrs))

    def add(self, row: Mapping[str, object], end: str = "\n") -> None:
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + end)

    def test_it_says_the_text_once_the_interval_passes_and_stops_at_the_limit(self) -> None:
        warm = self.warm()
        self.clock[0] += 209
        self.assertIsNone(warm())
        self.clock[0] += 1
        self.assertEqual(warm(), "（keepalive）")
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["b1"]), wakestate.WarmNote(sent=1, stopped=False, spent=0))
        self.clock[0] += 210
        self.assertEqual(self.warm()(), None)   # 次の待ち受けの時計はその時から
        self.clock[0] += 210
        warm = self.warm()
        self.clock[0] += 210
        self.assertEqual(warm(), "（keepalive）")
        # 同じ会話が同じ物を待つ間は limit 本まで（それより長い待ちは、切れて書き直す 1 回の方が安い）
        warm = self.warm()
        self.clock[0] += 210
        self.assertIsNone(warm())
        self.assertIsNone(warm())
        # 送るたびと、上限で止めた時（1 度だけ）にログに残す
        rows = [(r["kind"], r["sent"], r.get("status"), r["ask"]) for r in inboxio.watch_records(self.inbox)]
        self.assertEqual(rows, [("keepalive", 1, None, "a1"), ("keepalive", 2, None, "a1"), ("keepalive", 2, "stopped", "a1")])
        # 次のターンの終わりの待ち受けも、控えの止めた印を見て送らず、止めた行を書き足さない
        warm = self.warm()
        self.clock[0] += 210
        self.assertIsNone(warm())
        self.assertEqual(len(inboxio.watch_records(self.inbox)), 3)
        # 待つ裏の処理か会話が替われば数え直す
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["b1", "b2"]).sent, 0)
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s2"), ["b1"]).sent, 0)

    def test_a_turn_row_added_to_the_transcript_stops_the_wait_and_other_rows_do_not(self) -> None:
        warm = self.warm()
        self.clock[0] += 100
        # 止まった会話にも足される行（ターンの終わりのフックの要約・手が空いた会話の要約）と、書きかけの行では止めない
        self.add({"type": "system", "subtype": "stop_hook_summary"})
        self.add({"type": "system", "subtype": "away_summary", "content": '{"type":"user"}'})
        self.add({"type": "assistant", "isSidechain": True, "message": {"content": "サブエージェント"}})
        self.add({"type": "user", "message": {"content": "x"}}, end="")
        self.assertIsNone(warm())
        self.assertEqual(self.skipped(), [])
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("\n")
        self.clock[0] += 110
        self.assertIsNone(warm())   # 書きかけの行が書き終わり、ターンの行と分かった
        self.clock[0] += 210
        self.assertIsNone(warm())   # この待ちでは、もう送らない
        self.assertEqual(inboxio.watch_records(self.inbox), [])   # 会話が動いたのは送らなくてよい形なので、ログに書かない
        warm = self.warm()
        self.add({"type": "system", "subtype": "away_summary"})
        self.clock[0] += 210
        self.assertEqual(warm(), "（keepalive）")   # ターンの行でない行だけなら送る

    def test_only_rows_that_can_move_a_turn_count_as_turn_rows(self) -> None:
        def user(content: object, **row: object) -> str:
            return json.dumps({"type": "user", "message": {"content": content}, **row})
        for text in ("<command-name>/reload-plugins</command-name>", "<local-command-caveat>…", "<local-command-stdout>…"):
            for content in (text, [{"type": "text", "text": text}]):
                with self.subTest(content=content):
                    self.assertFalse(chat_talk.turn_row(user(content)), "モデルに渡らないコマンドはターンを始めない")
        for line in (user("続けて"), user("Stop hook feedback: …", isMeta=True), user("<task-notification>…"), user("引用: <command-name>"),
                     user([{"type": "tool_result", "content": "x"}]), json.dumps({"type": "user"}),
                     json.dumps({"type": "assistant", "message": {"content": "<command-name>"}})):
            with self.subTest(line=line):
                self.assertTrue(chat_talk.turn_row(line))

    def test_a_reload_typed_after_the_turn_does_not_stop_the_keepalive(self) -> None:
        warm = self.warm()
        self.add({"type": "user", "isMeta": True, "message": {"content": "<local-command-caveat>…"}})
        self.add({"type": "user", "message": {"content": "<command-name>/reload-plugins</command-name>"}})
        self.clock[0] += 210
        self.assertEqual(warm(), "（keepalive）")

    def test_it_sends_while_the_window_shows_the_talk_working_on_its_background_work(self) -> None:
        # herdr は裏の処理が動く間、ターンを終えた会話も working と出す。窓の状態を見ていた版は 1 本も送らなかった（f55a1b）
        with mock.patch.object(wake_window, "talk_window", side_effect=AssertionError("窓は見ない")), \
                mock.patch.object(wake_vacant, "talk_window", side_effect=AssertionError("窓は見ない")):
            warm = self.warm()
            self.clock[0] += 210
            self.assertEqual(warm(), "（keepalive）")

    def test_it_is_set_at_the_end_of_a_turn_with_the_work_unfinished_and_a_keepalive_written(self) -> None:
        conf = self.conf_of
        warm = wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                  placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))
        self.assertEqual((type(warm), given(warm).tasks), (wake_warm.Warm, ["b1", "ask:a1"]))
        self.assertEqual(self.skipped(), [])
        # compact を聞ける（部品が答えるか強制の線が分かる）なら、ターンの終わりの判断も聞く。前の版の待ち受けから替わった時は聞かない
        line = lambda got, attrs: 150000
        self.assertTrue(given(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf, line_of=line),
                                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).ended)
        self.assertFalse(given(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf, line_of=line),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)), again=True)).ended)
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, self.payload),
                                             wake_warm.Shape(conf_of=lambda cwd, attrs, *, read: None),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs))))
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, {**self.payload, "hook_event_name": "SessionStart"}),
                                             wake_warm.Shape(conf_of=conf), placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs))))
        # 裏の処理が無くても、受けたタスクが閉じていなければ送る（持ち主 2026-10-24。my_notes のタスク 144229 の足し af82b2）
        idle: Payload = {**self.payload, "background_tasks": [{"id": "b0", "status": "completed"}]}
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).tasks, ["ask:a1"])
        # 一覧の無い版では裏の Bash の数を待つ物に入れる（数えられなくても送る）
        bare = without(self.payload, "background_tasks")
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, bare), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)), shells=lambda: 2)).tasks,
                         ["count:2", "ask:a1"])
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, bare), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)), shells=lambda: None)).tasks,
                         ["ask:a1"])
        no_log = without(self.payload, "transcript_path")
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, no_log), wake_warm.Shape(conf_of=conf),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs))))
        # 送らなかった訳をログに残す（ターンの終わりでない SessionStart は残さない）
        off, no_log_why = self.skipped()
        self.assertIn("rent_or_buy", given(off))   # 切る設定の鍵を名指す
        self.assertNotEqual(off, no_log_why)
        # rent-or-buy を切った部署の、裏の処理の無いターンの終わりと、タスクの無い部署の裏の処理はログに書かない
        wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=lambda cwd, attrs, *, read: None),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=lambda cwd, attrs, *, read: None),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({})))
        self.assertEqual(len(self.skipped()), 2)

    def test_a_department_done_with_its_ask_or_marked_to_rest_says_nothing(self) -> None:
        conf = self.conf_of
        every: tuple[dict[str, str], ...] = ({}, {"ask": "a1", "delivered": "a1"}, {"ask": "a1", "rest": "s1"}, {"ask": "a1", "compact": "s1"},
                 {"ask": "a1", "finished": "s1"}, {"ask": "a1", "restarting": "s1"})
        for attrs in every:
            self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                                 placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs))), attrs)
        expected = [self.why(a) for a in every]
        self.assertEqual(self.skipped(), expected)
        self.assertEqual(len(set(expected)), len(every))   # 訳は属性ごとに分かれる
        for flag, why in zip(("--rest", "--compact", "--done", "--move --if-changed"), expected[2:]):
            self.assertIn(flag, given(why))   # 印の訳は、印を付けたコマンドを名指す
        # 待つ間に結果報告した・区切りを打ったなら、時計が鳴っても送らない（送る前に属性を読み直す）。この待ちでは、もう送らない
        warm = self.warm()
        self.attrs = {"ask": "a1", "delivered": "a1"}
        self.clock[0] += 210
        self.assertIsNone(warm())
        self.attrs = {"ask": "a2"}
        self.assertIsNone(warm())
        self.assertEqual(self.skipped()[-1:], [self.why({"ask": "a1", "delivered": "a1"})])
        self.assertEqual(len(self.skipped()), 7)

    def asked(self, child: str, at: float = 1000.0, session: str = "s1") -> None:
        """この部署（名前「調べ」）が出したタスクの行をログに足す。"""
        deliver.log(self.inbox, {"kind": "ask", "id": AskId(child), "at": at, "status": "sent",
                                 "from": {"name": "調べ", "place": self.cwd, "session": SessionId(session)}})

    def test_it_sends_while_waiting_for_the_answers_to_asks_it_sent_without_background_work(self) -> None:
        # 司令塔のように、部署へタスクを出して結果報告を待ちながらターンを終えた会話（裏の処理は無い）にも送る（my_notes のタスク 144229）
        conf = self.conf_of
        idle: Payload = {**self.payload, "background_tasks": []}
        self.asked("c1")
        for attrs, tasks in (({"name": "調べ", "ask": "a1"}, ["ask:a1", "child:c1"]),
                             ({"name": "調べ", "ask": "a1", "delivered": "a1"}, ["child:c1"]), ({"name": "調べ"}, ["child:c1"])):
            warm = wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                      placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: self.clock[0]))
            self.assertEqual((type(warm), given(warm).tasks), (wake_warm.Warm, tasks), attrs)   # 窓口と、結果報告した部署も
        self.assertEqual(self.skipped(), [])
        self.attrs = {"name": "調べ"}
        warm = wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                  placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        self.clock[0] += 210
        self.assertEqual(given(warm)(), "（keepalive）")
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["child:c1"]), wakestate.WarmNote(sent=1, stopped=False, spent=0))
        # 保留のタスク（--wait --park）の答えも待つ物に入る。並びが替われば数え直す
        self.attrs = {"name": "調べ", "parked": json.dumps([{"id": "p1"}])}
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).tasks,
                         ["child:c1", "parked:p1"])
        # 鳴るまでにタスクが閉じたら送らず、訳を残す
        self.attrs = {"name": "調べ"}
        warm = wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                  placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        deliver.log(self.inbox, {"kind": "deliver", "ask": AskId("c1"), "at": 1100.0})
        self.clock[0] += 210
        self.assertIsNone(given(warm)())
        self.assertIsNotNone(self.why(self.attrs))
        self.assertEqual(self.skipped(), [self.why(self.attrs)])

    def test_marks_still_stop_it_and_background_work_and_asks_all_go_into_what_it_waits_for(self) -> None:
        conf = self.conf_of
        idle: Payload = {**self.payload, "background_tasks": []}
        self.asked("c1")
        # 区切り・終わりの印が在れば送らず、訳を残す
        attrs = {"name": "調べ", "ask": "a1", "delivered": "a1", "rest": "s1"}
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs))))
        self.assertEqual(self.skipped(), [wake_warm.warm_marked(Attrs.of(attrs))])
        self.assertIn("--rest", given(self.skipped()[0]))
        # 待つ物は、裏の処理・受けたタスク・出したタスクを並べる（どれかが替われば数え直す）
        attrs = {"name": "調べ", "ask": "a1"}
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs)))).tasks,
                         ["b1", "ask:a1", "child:c1"])
        # keepalive を書いていなければ送らず、ログにも書かない。前の会話が出した古いタスクは待たない
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=lambda cwd, a, *, read: None),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({"name": "調べ"}))))
        self.assertEqual(len(self.skipped()), 1)
        deliver.log(self.inbox, {"kind": "deliver", "ask": AskId("c1"), "at": 1100.0})
        self.asked("c0", at=10.0, session="s0")
        handed: LogRow = {"kind": "handed", "id": AskId("a1"), "at": 500.0, "place": self.cwd}
        deliver.log(self.inbox, handed)
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({"name": "調べ", "ask": "a1"})))).tasks,
                         ["ask:a1"])
        # タスクを受けない窓口は、前の会話が出して閉じていないタスクも待つ
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({"name": "調べ"})))).tasks, ["child:c0"])
        # 数しか分からない裏の処理も、タスクと並べる
        bare = without(self.payload, "background_tasks")
        self.assertEqual(given(wake_warm.warm_for(wakestate.Turn(self.got, bare), wake_warm.Shape(conf_of=conf),
                                            placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({"name": "調べ", "ask": "a2"})), shells=lambda: 2)).tasks, ["count:2", "ask:a2", "child:c0"])

    def test_a_department_done_with_its_work_writes_no_skipped_row_at_each_turn_end(self) -> None:
        # 結果報告した後に人と話すだけのターンの終わりは keepalive に関わらないので、ログを埋めない
        conf = self.conf_of
        idle: Payload = {**self.payload, "background_tasks": []}
        for attrs in ({"name": "調べ", "ask": "a1", "delivered": "a1"}, {"name": "調べ"}):
            self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                                 placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs))))
        self.assertEqual(self.skipped(), [])
        # 裏の処理を残したなら、送らなかった訳を残す
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of({"ask": "a1", "delivered": "a1"}))))
        self.assertEqual(self.skipped(), [self.why({"ask": "a1", "delivered": "a1"})])
        self.assertIsNotNone(self.skipped()[0])

    def test_the_model_that_answered_last_sets_the_price_of_a_read(self) -> None:
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "usage": {}}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": "x"}}) + "\n")
        self.assertEqual(chat_talk.last_model(self.payload), "claude-opus-5-5")
        # 値段は表（claudex_price.CACHE_READ_RATES）から引く。試験が守るのは、[1m] や日付の付いた名前でも引けることと、表に無い名前は、
        # 頭が表の名前と同じでも、ほかのモデルの値段を当てずに「分からない」と答えること
        opus = chat_price.CACHE_READ_RATES["claude-opus-5-5"]
        self.assertEqual(chat_price.read_rate(chat_talk.last_model(self.payload)), opus)
        for name, rate in chat_price.CACHE_READ_RATES.items():
            for told in (name, name + "[1m]", name + "-20261001", name + "-20261001[1m]"):
                self.assertEqual(chat_price.read_rate(told), rate, told)
            self.assertIsNone(chat_price.read_rate(name + "-99"))
        self.assertIsNone(chat_price.read_rate(None))
        self.assertIsNone(chat_talk.last_model({"transcript_path": os.path.join(self.cwd, "none.jsonl")}))
        seen = []
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=lambda cwd, attrs, *, read: seen.append(read)),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))
        self.assertEqual(seen, [opus])

    def test_a_model_without_a_known_price_is_named_in_the_log_and_in_the_notes(self) -> None:
        def send(model: str) -> tuple[float, str | None]:
            self.add({"type": "assistant", "message": {"model": model, "usage": {}}})
            seen: list[float] = []
            warm = wake_warm.warm_for(wakestate.Turn(self.got, self.payload),
                                      wake_warm.Shape(conf_of=lambda cwd, attrs, *, read: noted(seen, read, self.conf), line_of=lambda got, attrs: None),
                                      placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
            self.clock[0] += 210
            self.assertEqual(given(warm)(), "（keepalive）")
            return seen[0], inboxio.watch_records(self.inbox)[-1].get("unpriced")
        self.assertEqual(send("claude-opus-5-5"), (chat_price.CACHE_READ_RATES["claude-opus-5-5"], None))
        self.assertEqual(health.unpriced(self.inbox, self.clock[0]), [])
        # 知らないモデルは仮の倍率で計算し、名前をログと、--tree・--todo の注記に出す
        self.assertEqual(send("claude-next-9"), (chat_price.CACHE_READ_RATE, "claude-next-9"))
        note, = health.unpriced(self.inbox, self.clock[0])
        self.assertIn("claude-next-9", note)
        self.assertIn(note, health.inbox_notes(self.inbox, self.clock[0]))
        self.assertEqual(health.unpriced(self.inbox, self.clock[0] + health.RECENT_HOURS * 3600 + 1), [])   # 古い行は出し続けない
        with mock.patch.dict(chat_price.CACHE_READ_RATES, {"claude-next-9": 0.05}):
            self.assertEqual(health.unpriced(self.inbox, self.clock[0]), [])   # 表に足せば出ない

    def test_an_error_in_the_clock_stops_only_the_keepalive(self) -> None:
        warm = self.warm()
        self.clock[0] += 210
        err = io.StringIO()
        with mock.patch.object(wakestate, "warm_note", side_effect=OSError("書けない")), mock.patch.object(sys, "stderr", err):
            self.assertIsNone(warm())
        self.assertIn("書けない", err.getvalue())   # 誤りの中身を注記に出す
        [why] = self.skipped()
        self.assertIn("OSError", given(why))   # 誤りの種類をログに残す
        self.assertIsNone(warm())   # この待ちではもう送らない

    def test_a_department_left_waiting_on_its_background_work_long_shows_on_the_tree(self) -> None:
        attrs = {"ask": "a1", "session": "s1"}
        conf = lambda cwd, a, *, read: None   # keepalive を送らない部署（rent-or-buy を切った）でも控えは書く
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: 1000.0))
        long = wakestate.LONG_WAIT + 1000.0
        self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=long - 1))
        self.assertEqual(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=long), {"since": 1000.0, "tasks": 1})
        # 止まった会話にも足される行では、動いたと見ない
        self.add({"type": "system", "subtype": "away_summary"})
        self.assertIsNotNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=long))
        # 結果報告した・タスクか会話が替わったなら出さない
        for other in ({"ask": "a1", "session": "s1", "delivered": "a1"}, {"ask": "a2", "session": "s1"}, {"ask": "a1", "session": "s2"}):
            self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(other), now=long), other)
        # 会話が動いた（ターンの行が足された）なら出さない（長いターンの途中を待ちと見ない）
        self.add({"type": "user", "message": {"content": "x"}})
        self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=long))
        # 裏の処理を残さずに終えたターンは控えを消す
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: 2000.0))
        self.assertTrue(os.path.exists(wakestate.waiting_path(self.inbox, self.place)))
        idle: Payload = {**self.payload, "background_tasks": []}
        wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: 2000.0))
        self.assertFalse(os.path.exists(wakestate.waiting_path(self.inbox, self.place)))
        # 数だけ分かる裏の処理（count:N）は数を出す
        wakestate.waiting_note(self.inbox, self.place, wakestate.EndedTurn(SessionId("s1"), AskId("a1"), ["count:2"], 0.0, self.log))
        self.assertEqual(given(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=long))["tasks"], 2)
        # 時刻はローカルの時刻で 11-03 09:05 になる時点を置き、書式は試験の側の字で見る（対象と同じ strftime で期待値を作らない）
        since = time.mktime((2026, 11, 3, 9, 5, 0, 0, 0, -1))
        line = dept_line(long_wait={"since": since, "tasks": 2})
        self.assertNotIn("!", dept_line())
        for part in ("!", "（2 本）", "11-03 09:05"):   # 警告と、裏の処理の数と、待ち始めた時刻
            self.assertIn(part, line)
        self.assertNotIn("本）", dept_line(long_wait={"since": since, "tasks": None}))   # 数の分からない裏の処理は数を出さない

    def test_a_finished_department_left_unretired_behind_background_work_shows_on_the_tree(self) -> None:
        # 終わりの印（--done）の部署が裏の処理を残してターンを終え、猶予の倍を過ぎても畳まれていなければ出す（タスク番号 471732。
        # 前は結果報告した部署を long_wait が見ないので、約 1 日 --tree に出なかった）
        attrs = {"ask": "a1", "delivered": "a1", "session": "s1", wakenames.FINISHED: "s1"}
        conf = lambda cwd, a, *, read: None
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: 1000.0))
        late = 1000.0 + 2 * wakestate.STOP_GRACE
        self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=late + wakestate.LONG_WAIT))   # 結果報告した部署は見ない
        self.assertIsNone(wakestate.finish_stuck(self.inbox, self.place, Attrs.of(attrs), now=late - 1))
        self.assertEqual(wakestate.finish_stuck(self.inbox, self.place, Attrs.of(attrs), now=late), {"since": 1000.0, "tasks": 1})
        # 印が無い・印がほかの会話の物なら出さない
        for other in ({**attrs, wakenames.FINISHED: None}, {**attrs, wakenames.FINISHED: "s2"}):
            self.assertIsNone(wakestate.finish_stuck(self.inbox, self.place, Attrs.of(other), now=late), other)
        # その後に会話が動いた（知らせのターンが続いている）なら出さない
        self.add({"type": "user", "message": {"content": "<task-notification>"}})
        self.assertIsNone(wakestate.finish_stuck(self.inbox, self.place, Attrs.of(attrs), now=late))
        # 裏の処理を残さずに終えたターン（その場で畳む）は控えが消えて出さない
        wake_warm.warm_for(wakestate.Turn(self.got, {**self.payload, "background_tasks": []}), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: 2000.0))
        self.assertIsNone(wakestate.finish_stuck(self.inbox, self.place, Attrs.of(attrs), now=late + 2000))
        since = time.mktime((2026, 11, 3, 9, 5, 0, 0, 0, -1))   # ローカルの時刻で 11-03 09:05
        line = dept_line(state="working", finish_stuck={"since": since, "tasks": 1})
        self.assertNotIn("!", dept_line(state="working"))
        for part in ("!", "--done", "（1 本）", "11-03 09:05", "--retire 調べ"):   # 警告・印・裏の処理の数・時刻・畳む手
            self.assertIn(part, line)
        self.assertNotIn("--retire", dept_line(long_wait={"since": since, "tasks": 1}))   # 長く待つだけの部署には畳む手を出さない

    def test_a_keepalive_turn_does_not_set_the_long_wait_back(self) -> None:
        attrs = {"ask": "a1", "session": "s1"}
        self.attrs = attrs
        conf = lambda cwd, a, *, read: self.conf
        warm = wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                  placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: self.clock[0]))
        self.clock[0] += 210
        self.assertEqual(given(warm)(), "（keepalive）")
        # keepalive のターンが記録に行を足して終わり、同じ裏の処理を待つ
        self.add({"type": "user", "message": {"content": "（keepalive）"}})
        self.add({"type": "assistant", "message": {"content": "waiting"}})
        self.clock[0] += 5
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: self.clock[0]))
        later = 1000.0 + wakestate.LONG_WAIT
        self.assertEqual(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=later), {"since": 1000.0, "tasks": 1})
        # keepalive でないターン（印の無い控えの後）は時計を進める
        self.add({"type": "user", "message": {"content": "知らせ"}})
        self.clock[0] += 5
        wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                           placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(attrs), now=lambda: self.clock[0]))
        self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=later))
        # keepalive でないターンの後は、そのターンの終わりから測り直す
        self.assertEqual(given(wakestate.long_wait(self.inbox, self.place, Attrs.of(attrs), now=self.clock[0] + wakestate.LONG_WAIT))["since"], self.clock[0])

    def test_a_watcher_taking_over_from_an_older_version_writes_nothing_again(self) -> None:
        conf = lambda cwd, a, *, read: self.conf
        idle: Payload = {**self.payload, "background_tasks": []}
        done = {"ask": "a1", "delivered": "a1"}
        self.assertIsNone(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                             placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(done)), again=True))
        self.assertIsInstance(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                                 placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)), again=True),
                              wake_warm.Warm)
        self.assertEqual(inboxio.watch_records(self.inbox), [])
        self.assertFalse(os.path.exists(wakestate.waiting_path(self.inbox, self.place)))

    def test_turned_reads_only_whole_new_lines_and_takes_a_shorter_record_as_moved(self) -> None:
        size = os.path.getsize(self.log)
        self.assertEqual(wakestate.turned(self.log, size), (False, size))
        self.assertEqual(wakestate.turned(self.log, size + 10), (True, size))   # 記録が作り直された
        self.assertEqual(wakestate.turned(self.log, -1), (False, -1))   # 読めない位置
        self.assertEqual(wakestate.turned(os.path.join(self.cwd, "none.jsonl"), 0), (False, 0))
        wakestate.waiting_note(self.inbox, self.place, wakestate.EndedTurn(SessionId("s1"), AskId("a1"), ["b1"], 0.0, self.log))
        with open(wakestate.waiting_path(self.inbox, self.place), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "ask": "a1", "tasks": ["b1"], "at": 0.0, "transcript": self.log, "pos": -5}, f)
        self.assertIsNone(wakestate.long_wait(self.inbox, self.place, Attrs.of({"ask": "a1", "session": "s1"}), now=wakestate.LONG_WAIT + 1))

    def test_the_watch_hands_a_notice_before_it_asks_the_clock(self) -> None:
        inbox, place, clock = scratch_inbox(), scratch_place(), [0.0]

        def pause(sec: float) -> None:
            clock[0] += sec
            if clock[0] == 5:
                deliver.log(inbox, {"to": "co/調べ", "id": AskId("d1"), "kind": "deliver", "text": "結果報告が届いた", "at": 1})
            if clock[0] > 60:
                raise AssertionError("待ち受けが終わらない")
        err = io.StringIO()
        rc = wake.watch(wakemark.Seat(inbox, place, ["co/調べ"], SessionId("s1"), 7), "t1", err,
                        wake.Asks(idle=lambda: "（keepalive）" if clock[0] >= 5 else None),
                        wake.Clock(now=lambda: clock[0], pause=pause, parent=lambda: 7))
        self.assertEqual(rc, 2)
        self.assertIn("結果報告が届いた", err.getvalue())
        self.assertNotIn("（keepalive）", err.getvalue())

    def test_the_watch_wakes_with_what_idle_says_when_no_notice_came(self) -> None:
        inbox, place, clock, said = scratch_inbox(), scratch_place(), [0.0], []

        def pause(sec: float) -> None:
            clock[0] += sec
            if clock[0] > 60:
                raise AssertionError("待ち受けが終わらない")

        def idle() -> str | None:
            said.append(clock[0])
            return "（keepalive）" if clock[0] >= 30 else None
        err = io.StringIO()
        rc = wake.watch(wakemark.Seat(inbox, place, ["co/調べ"], SessionId("s1"), 7), "t1", err, wake.Asks(idle=idle),
                        wake.Clock(now=lambda: clock[0], pause=pause, parent=lambda: 7))
        self.assertEqual((rc, err.getvalue()), (2, "（keepalive）\n"))

    def planned(self, action: RentAction = "rent", *, due: float, rent: float = 0.01) -> KeepPlan:
        return {"action": action, "due": due, "rent": rent, "reason": "within_buy_cost" if action == "rent" else "reached_buy_cost",
                "why": "w"}

    def test_the_part_sets_when_to_send_and_when_to_stop(self) -> None:
        # 借りるか買うかの部品が答えれば、送る時刻は部品の next_at（due）、止めるのは action が buy のとき（設計書の 6）。
        # 送った分の費用は控えに足し、次の待ちの判断に spent で渡す
        warm = wake_warm.Warm(wakestate.Turn(self.got, self.payload), wake_warm.Wait(["b1"]),
                              wake_warm.Terms(self.conf, plan=self.planned(due=1100.0)),
                              placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        self.clock[0] = 1099.0
        self.assertIsNone(warm())
        self.clock[0] = 1100.0
        self.assertEqual(warm(), "（keepalive）")
        self.assertEqual(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["b1"]), wakestate.WarmNote(sent=1, stopped=False, spent=0.01))
        row = inboxio.watch_records(self.inbox)[-1]
        self.assertEqual((row["sent"], row["spent"], row["reason"]), (1, 0.01, "within_buy_cost"))
        warm = wake_warm.Warm(wakestate.Turn(self.got, self.payload), wake_warm.Wait(["b1"]),
                              wake_warm.Terms(self.conf, plan=self.planned("buy", due=1000.0)),
                              placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        self.assertIsNone(warm())
        row = inboxio.watch_records(self.inbox)[-1]
        self.assertEqual((row["status"], row["reason"], row["spent"]), ("stopped", "reached_buy_cost", 0.01))
        self.assertTrue(wakestate.warm_state(self.inbox, self.place, SessionId("s1"), ["b1"]).stopped)
        # 止めた後の待ちは、同じ物を待つ間は送らず、ログにも書き足さない
        warm = wake_warm.Warm(wakestate.Turn(self.got, self.payload), wake_warm.Wait(["b1"]),
                              wake_warm.Terms(self.conf, plan=self.planned(due=1000.0)),
                              placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        self.assertIsNone(warm())
        self.assertEqual(len(inboxio.watch_records(self.inbox)), 2)

    def test_keepalive_plan_reads_next_at(self) -> None:
        seen: list[tuple[str, dict[str, object], str | None]] = []

        def part(scene: str, facts: Mapping[str, object], transcript: str | None) -> RentHeard:
            seen.append((scene, dict(facts), transcript))
            answer: RentAnswer = {"action": "rent", "next_at": "2026-10-24T00:04:00Z", "rent": 0.02, "reason": "within_buy_cost", "why": "w"}
            return answer
        with swap(wake_compact, "RENT", wake_compact.RENT)(part):
            plan = taken(wake_compact.keepalive_plan(self.payload, self.conf, 0.05, now=lambda: 0))
            self.assertEqual(seen, [("keepalive", {"lifetime": 300, "spent": 0.05, "certain": True,
                                                   "turn_end_at": "1970-01-01T00:00:00Z"}, self.log)])
            self.assertEqual((plan["action"], plan["due"], plan["rent"]), ("rent", 1792800240.0, 0.02))
        # rent か next_at を読めない答えは、聞けなかったのと同じに扱う（費用が数えられないと止め時が来ない）
        for bad in ({"rent": None}, {"rent": -1}, {"next_at": "あした"}):
            heard = typing.cast("RentHeard", {"action": "rent", "next_at": "2026-10-24T00:04:00Z", "rent": 0.02, **bad})
            with self.part_says(heard):
                refused = wake_compact.keepalive_plan(self.payload, self.conf, 0, now=lambda: 0)
            self.assertIn("借りるか買うかの部品の答えの", refusal(refused))
        # 部品が答えなければ訳を返す（Warm は every と limit で動き、ログの行に訳を添える）
        self.assertEqual(wake_compact.keepalive_plan(self.payload, self.conf, 0), Refused("試験では部品に聞かない"))
        warm = wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=self.conf_of),
                                  placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs), now=lambda: self.clock[0]))
        self.clock[0] += 210
        self.assertEqual(given(warm)(), "（keepalive）")
        self.assertEqual(inboxio.watch_records(self.inbox)[-1]["fixed"], "試験では部品に聞かない")

    def test_compact_is_judged_with_or_without_background_work(self) -> None:
        # 裏の処理を残したターンの終わりの待ちでも compact を聞く（知らせは compact の後の会話に届く。my_notes のタスク 807aee）
        answer = answered(action="rent", next_at="2026-10-24T00:04:00Z", rent=0.01, reason="within_buy_cost", why="w")
        conf = self.conf_of
        with self.part_says(answer):
            self.assertTrue(given(wake_warm.warm_for(wakestate.Turn(self.got, self.payload), wake_warm.Shape(conf_of=conf),
                                               placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).compact)
            idle: Payload = {**self.payload, "background_tasks": []}
            self.assertTrue(given(wake_warm.warm_for(wakestate.Turn(self.got, idle), wake_warm.Shape(conf_of=conf),
                                               placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).compact)
        # 部品が答えなくても、強制の線が分かれば送る時刻に compact を聞く（線に着いていれば打つ。compact_judge）
        with self.part_says(Refused("部品が入っていない")):
            warm = wake_warm.warm_for(wakestate.Turn(self.got, idle),
                                      wake_warm.Shape(conf_of=conf, line_of=lambda got, attrs: 800000),
                                      placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))
            self.assertEqual((given(warm).compact, given(warm).line), (True, 800000))
            self.assertFalse(given(wake_warm.warm_for(wakestate.Turn(self.got, idle),
                                                wake_warm.Shape(conf_of=conf, line_of=lambda got, attrs: None),
                                                placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).compact)
            # 裏の処理が残る間も、線が分かれば聞く
            self.assertTrue(given(wake_warm.warm_for(wakestate.Turn(self.got, self.payload),
                                               wake_warm.Shape(conf_of=conf, line_of=lambda got, attrs: 800000),
                                               placeattrs.Sight(attrs_of=lambda cwd: Attrs.of(self.attrs)))).compact)


class Late(unittest.TestCase):
    """待ち行列に残った知らせで会話が再開しないときに、待ち受けが遅れて送る止まる前の差し戻し（wake_warm.Late・late_for）。"""

    def setUp(self) -> None:
        self.cwd = scratch()
        self.log = os.path.join(self.cwd, "talk.jsonl")
        self.add({"type": "assistant"}, {"type": "queue-operation", "operation": "enqueue", "content": "<task-notification>"})
        self.got = wake_plan(self.cwd, scratch_inbox(), scratch_place())
        self.payload: Payload = {"hook_event_name": "Stop", "session_id": SessionId("s1"), "cwd": self.cwd, "transcript_path": self.log, "background_tasks": []}
        self.attrs = {"role": "担当", "ask": "a1"}
        self.clock = [1000.0]
        self.asked: list[str | None] = []

    def add(self, *rows: Mapping[str, object]) -> None:
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))

    def late(self, nudge: str | None = "差し戻し") -> wake_warm.Late:
        return wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(lambda cwd: Attrs.of(self.attrs), lambda: self.clock[0]),
                              nudge=lambda payload, cwd, attrs: noted(self.asked, attrs.ask, nudge))

    def test_it_sends_the_hooks_nudge_once_when_the_turn_does_not_resume(self) -> None:
        late = self.late()
        self.clock[0] += wake_warm.LATE_WAIT - 1
        self.assertIsNone(late())
        self.clock[0] += 1
        self.assertEqual(late(), wake_warm.LATE_NOTE + "差し戻し")
        self.assertEqual(self.asked, ["a1"])
        self.clock[0] += 600
        self.assertIsNone(late(), "1 度だけ（次はそのターンの終わりの Stop フックが決める）")
        def broken(payload: Payload, cwd: str, attrs: Attrs) -> str | None:
            raise OSError("git が読めない")
        late = wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(lambda cwd: Attrs.of(self.attrs), lambda: self.clock[0]),
                              nudge=broken)
        self.clock[0] += wake_warm.LATE_WAIT
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(late(), "差し戻しを決められなくても待ち受けは止めない")
        self.assertIn("git が読めない", err.getvalue())
        def unreadable(cwd: str) -> Attrs:
            raise OSError("作業場の属性が読めない")
        late = wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(unreadable, lambda: self.clock[0]), nudge=broken)
        self.clock[0] += wake_warm.LATE_WAIT
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(late(), "属性を読めなくても待ち受けは止めない")
        self.assertIn("作業場の属性が読めない", err.getvalue())

    def test_a_turn_started_by_the_notice_or_a_closed_ask_sends_nothing(self) -> None:
        late = self.late()
        self.add({"type": "queue-operation", "operation": "dequeue"}, {"type": "user", "message": {"content": "<task-notification>"}})
        self.clock[0] += wake_warm.LATE_WAIT
        self.assertIsNone(late())
        late, self.attrs = self.late(), {"role": "担当"}
        self.clock[0] += wake_warm.LATE_WAIT
        self.assertIsNone(late())
        self.assertEqual(self.asked, [])
        late, self.attrs = self.late(nudge=None), {"role": "担当", "ask": "a1"}
        self.clock[0] += wake_warm.LATE_WAIT
        self.assertIsNone(late(), "差し戻しが要らない（使い切った・結果報告の後で残ってよい）なら送らない")

    def test_it_uses_the_stop_hooks_nudge_and_count(self) -> None:
        tmp = scratch()
        late = wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(lambda cwd: Attrs.of(self.attrs), lambda: self.clock[0]))
        self.clock[0] += wake_warm.LATE_WAIT
        with swap(tempfile, "gettempdir", tempfile.gettempdir)(lambda: tmp):
            text = late()
        self.assertIn("You have not delivered ask a1 yet", given(text))
        self.assertEqual(pathlib.Path(deliver.stop_count_path(tmp, SessionId("s1"), "a1")).read_text(encoding="utf-8"), "1", "Stop フックと同じ控えで数える")

    def test_at_the_limit_it_leaves_the_stopped_notice_instead(self) -> None:
        # Stop フックが差し戻しを使い切った後なら、送らずに依頼元へ止まった知らせを置く（Stop フックと同じ 1 度だけ）
        tmp = scratch()
        sent: list[str | None] = []
        count = pathlib.Path(deliver.stop_count_path(tmp, SessionId("s1"), "a1"))
        count.parent.mkdir(parents=True, exist_ok=True)
        count.write_text(str(deliver.STOP_LIMIT), encoding="utf-8")
        late = wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(lambda cwd: Attrs.of(self.attrs), lambda: self.clock[0]))
        self.clock[0] += wake_warm.LATE_WAIT
        with swap(tempfile, "gettempdir", tempfile.gettempdir)(lambda: tmp), \
                swap(stops, "stalled", stops.stalled)(lambda attrs, settings, *rest: noted(sent, attrs.ask, True)):
            self.assertIsNone(late())
        self.assertEqual(sent, ["a1"])
        self.assertEqual(count.read_text(encoding="utf-8"), str(deliver.STOP_LIMIT + 1), "2 度は知らせない")

    def test_after_delivery_it_uses_the_leftover_nudge_and_its_own_count(self) -> None:
        tmp, seen = scratch(), []
        self.attrs = {**self.attrs, "delivered": "a1"}
        late = wake_warm.Late(wakestate.Turn(self.got, self.payload), placeattrs.Sight(lambda cwd: Attrs.of(self.attrs), lambda: self.clock[0]))
        self.clock[0] += wake_warm.LATE_WAIT
        def after(payload: Payload, site: stops.Site, count: int, settings: str, rearm: Callable[[], object] | None = None) -> str:
            seen.append(count)
            return "main に入れていない"
        with swap(tempfile, "gettempdir", tempfile.gettempdir)(lambda: tmp), swap(stops, "stop_after", stops.stop_after)(after):
            self.assertEqual(late(), wake_warm.LATE_NOTE + "main に入れていない")
        self.assertEqual(seen, [0])
        self.assertEqual(pathlib.Path(deliver.stop_count_path(tmp, SessionId("s1"), "a1-after")).read_text(encoding="utf-8"), "1")
        self.assertFalse(os.path.exists(deliver.stop_count_path(tmp, SessionId("s1"), "a1")), "結果報告の前の控えは進めない")

    def test_it_is_set_only_when_the_hook_let_the_turn_end_for_a_queued_notice(self) -> None:
        def late_for(payload: Payload | None = None, attrs: Mapping[str, str] | None = None, shells: Callable[[], int | None] = lambda: 0,
                     again: bool = False) -> wake_warm.Late | None:
            return wake_warm.late_for(wakestate.Turn(self.got, payload or self.payload),
                                      placeattrs.Sight(lambda cwd: Attrs.of(attrs or self.attrs)), shells, again)
        self.assertIsInstance(late_for(), wake_warm.Late)
        self.assertIsNone(late_for(again=True), "今の版に替わった待ち受けは、ターンの終わりの時刻を知らないので送らない")
        self.assertIsInstance(late_for(without(self.payload, "background_tasks"), shells=lambda: None),
                              wake_warm.Late, "裏の処理の数が分からなくても、待ち行列で Stop フックが差し戻さなかったなら送る")
        self.assertIsNone(late_for({**self.payload, "background_tasks": [{"id": "b1", "status": "running"}]}),
                          "裏の処理が動いている間は、終わるまで何時間でも待つ")
        self.assertIsNone(late_for(attrs={"role": "担当"}))
        self.assertIsNone(late_for(attrs={"ask": "a1"}))
        self.assertIsNone(late_for({**self.payload, "hook_event_name": "SessionStart"}))
        self.add({"type": "queue-operation", "operation": "dequeue"})
        self.assertIsNone(late_for(), "待ち行列が空なら Stop フックが差し戻している")


if __name__ == "__main__":
    unittest.main()
