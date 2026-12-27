"""借りるか買うかの部品が効いたかの集計（rentfx.py の --rent-effect）と、会話の記録を出来事に読む claudex_talk.talk_files・talk_events と、
部品の prices・records・outcome への口（rentx）。"""

from __future__ import annotations

import json
import os
import pathlib
import time
import typing
import unittest
from unittest import mock

from taskcore.ids import SessionId
from deptattrs import Attrs
from kit import timex
from nodes import provision
import rentfx
import renttalk
import rentx
import rolelaunch
import wake_compact
import wakenames
import wakestate
from ports import chat, chat_talk
from . import scratch
from .typed import given, refusal, scratch_inbox, scratch_place, taken, wake_plan

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any
    from renttypes import OutcomeRow, Rates, RentRecord
    from talktypes import CompactEvent, SaidEvent

RATES: Rates = {"input": 4e-6, "write_5m": 5e-6, "write_1h": 8e-6, "read": 2e-7, "output": 2e-5}
T0 = 1793000000.0


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".000Z"


def req(t: float, rid: str, read: int = 0, w1: int = 0, w5: int = 0, out: int = 10, model: str = "claude-opus-5-5", inp: int = 1) -> dict[str, Any]:
    return {"type": "assistant", "timestamp": stamp(t), "requestId": rid,
            "message": {"id": rid, "model": model, "content": [{"type": "text", "text": "x"}],
                        "usage": {"input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": w1 + w5,
                                  "cache_creation": {"ephemeral_1h_input_tokens": w1, "ephemeral_5m_input_tokens": w5},
                                  "output_tokens": out}}}


def said(t: float, text: str) -> dict[str, Any]:
    return {"type": "user", "timestamp": stamp(t), "message": {"content": text}}


def hook(t: float, text: str, event: str = "Stop") -> dict[str, Any]:
    return said(t, f'<task-notification>\n<task-id>b1</task-id>\n<system-reminder>\n{event} hook blocking error from command '
                   f'"{event}": {text}\n</system-reminder>')


def compact(t: float, pre: int, post: int, trigger: str = "manual") -> dict[str, Any]:
    return {"type": "system", "subtype": "compact_boundary", "timestamp": stamp(t),
            "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": post}}


def write(rows: Iterable[Mapping[str, object]], path: str | None = None) -> str:
    path = path or os.path.join(scratch(), "s1.jsonl")
    pathlib.Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def prices() -> renttalk.Prices:
    return renttalk.Prices(ask=lambda model: {"rates": RATES})


class Marks(unittest.TestCase):
    def test_the_marks_are_in_the_texts_the_wake_hook_sends(self) -> None:
        # 印は、待ち受けが今送る文に含まれる（文を替えたら印も替える。昔の記録も読めるよう、印は文の一部だけにする）
        self.assertIn(renttalk.ASK_MARK, wake_compact.CONSULT_TEXT)
        self.assertTrue(rolelaunch.KEEPALIVE_TEXT.lstrip("（(").startswith(renttalk.PING_HEAD))
        self.assertNotIn(renttalk.ASK_MARK, rolelaunch.KEEPALIVE_TEXT)

    def test_the_text_after_a_compact_tells_the_reader_who_compacted(self) -> None:
        # compact の後の会話の始まりに待ち受けが送る続きの文（wake_compact.compact_turn）を、rentfx が記録から読んで、費用の判断で打った
        # compact（judged）か区切りで打った compact（cut）かを分けられること。ソースの字でなく、送る文そのものを読ませる
        for judged, how in ((True, "judged"), (False, "cut")):
            for focus in (None, "次は試験"):
                with self.subTest(judged=judged, focus=focus):
                    text = self.after_compact(judged, focus)
                    events: list[CompactEvent | SaidEvent] = [{"type": "compact", "at": T0, "trigger": "manual", "pre": 0, "post": 0},
                                                          {"type": "said", "by": "hook", "event": None, "text": text, "at": T0 + 1}]
                    [(kind, row)] = renttalk.turns(events)
                    self.assertEqual((kind, dict(row)["how"]), ("compact", how))
                    if focus:
                        self.assertIn(focus, text)   # 焦点も続きの文に届く

    def after_compact(self, judged: bool, focus: str | None) -> str:
        attrs = {wakenames.COMPACT: "s1", **({wakenames.COMPACT_FOCUS: focus} if focus else {})}
        inbox, place, cwd, root = scratch_inbox(), scratch_place(), scratch(), scratch()
        got = wake_plan(cwd, inbox, place, root=root)
        with mock.patch.object(wakestate, "compact_state", return_value=wakestate.CompactNote(judged=judged)), \
                mock.patch.object(wakestate, "compact_forget"), mock.patch.object(provision, "mark"):
            kind, text = given(wake_compact.compact_turn(wakestate.Turn(got, {"hook_event_name": chat.START, "source": "compact"}), Attrs.of(attrs)))
        self.assertEqual(kind, "wake")
        return given(text)


class TalkEvents(unittest.TestCase):
    def test_it_reads_requests_turn_starts_and_compacts_of_the_main_talk(self) -> None:
        rows = [said(T0, "直して"),
                req(T0 + 1, "r1", read=100, w1=50, out=5),
                req(T0 + 2, "r1", read=100, w1=50, out=40),   # 同じ要求の続きの行は、最後の行の使用量を採る
                {"type": "user", "timestamp": stamp(T0 + 3), "message": {"content": [{"type": "tool_result", "content": "r"}]}},
                {**req(T0 + 4, "r9", read=9), "isSidechain": True},
                {**req(T0 + 4, "r8"), "message": {**req(T0, "r8")["message"], "model": "<synthetic>"}},
                hook(T0 + 10, rolelaunch.KEEPALIVE_TEXT),
                said(T0 + 20, "<command-name>/clear</command-name>\n<command-message>clear</command-message>"),
                said(T0 + 21, "<local-command-stdout></local-command-stdout>"),
                said(T0 + 22, "Stop hook feedback:\n古い形の文"),
                said(T0 + 23, "あ" * 500 + "前に見た「Stop hook blocking error from command \"Stop\": x」を引く"),   # 人の文の引用
                compact(T0 + 30, 1000, 100, "auto"),
                {"type": "user", chat_talk.COMPACT_SUMMARY: True, "timestamp": stamp(T0 + 31), "message": {"content": "要約"}}]
        got = chat_talk.talk_events(write(rows))
        self.assertEqual([(e["type"], e.get("by"), e.get("event")) for e in given(got)],
                         [("said", "person", None), ("request", None, None), ("said", "hook", "Stop"),
                          ("said", "command", None), ("said", "hook", "Stop"), ("said", "person", None), ("compact", None, None)])
        r = dict(given(got)[1])
        self.assertEqual((r["at"], r["read"], r["write_1h"], r["write_5m"], r["output"]), (T0 + 1, 100, 50, 0, 40))
        self.assertEqual((dict(given(got)[2])["text"], dict(given(got)[3])["text"], dict(given(got)[4])["text"]), (rolelaunch.KEEPALIVE_TEXT, "/clear", "古い形の文"))
        self.assertEqual((dict(given(got)[6])["trigger"], dict(given(got)[6])["pre"], dict(given(got)[6])["post"]), ("auto", 1000, 100))
        # 印のどれも無い記録は読まない（集計で関わりの無い会話を飛ばす）
        self.assertIsNone(chat_talk.talk_events(write(rows[:2]), ("keepalive",)))
        self.assertIsNone(chat_talk.talk_events("/none/s.jsonl"))

    def test_talk_files_picks_the_biggest_copy_of_each_talk_and_skips_old_ones(self) -> None:
        home = scratch()
        for folder, size in ((".claude", 10), (".claude-p1", 30)):
            (pathlib.Path(home) / folder / "plugins").mkdir(parents=True)
            (pathlib.Path(home) / folder / "plugins" / chat_talk.PLUGINS_FILE).write_text("{}")
            place = pathlib.Path(home) / folder / "projects" / "-w"
            place.mkdir(parents=True)
            (place / "s1.jsonl").write_text("x" * size)
        old = pathlib.Path(home) / ".claude" / "projects" / "-w" / "s0.jsonl"
        old.write_text("x")
        os.utime(old, (T0, T0))
        got = chat_talk.talk_files(home, since=T0 + 1)
        self.assertEqual(got, {"s1": os.path.join(home, ".claude-p1", "projects", "-w", "s1.jsonl")})
        self.assertIn("s0", chat_talk.talk_files(home))


class Keepalive(unittest.TestCase):
    def test_a_warmed_wait_past_the_lifetime_counts_the_rewrite_it_avoided(self) -> None:
        rows = [said(T0, "直して"), req(T0, "a", read=90000, w1=10000),
                hook(T0 + 3000, rolelaunch.KEEPALIVE_TEXT), req(T0 + 3000, "p", read=100000, w1=50, out=3),
                said(T0 + 5000, "続き"), req(T0 + 5000, "b", read=100000, w1=100),
                # 温めずに寿命を超え、書き直した待ち（下の端に掛ける割合 1/1）
                said(T0 + 9000, "次"), req(T0 + 9000, "c", w1=100000)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        row = got["keepalive"]["rows"]["1〜12時間・keepalive"]
        self.assertEqual((row["waits"], row["sent"]), (1, 1))
        self.assertAlmostEqual(row["sent_cost"], 1 * 4e-6 + 50 * 8e-6 + 100000 * 2e-7 + 3 * 2e-5)
        self.assertAlmostEqual(row["avoided"], 100000 * (8e-6 - 2e-7))
        self.assertEqual(got["keepalive"]["expired_without_warming"], {"rewrote": 1, "waits": 1, "share": 1.0})
        self.assertAlmostEqual(row["avoided_low"], row["avoided"])

    def test_a_warmed_wait_that_still_rewrote_counts_as_paying_both(self) -> None:
        rows = [said(T0, "直して"), req(T0, "a", w5=10000),
                hook(T0 + 200, rolelaunch.KEEPALIVE_TEXT), req(T0 + 200, "p", read=10000, w5=10),
                said(T0 + 900, "続き"), req(T0 + 900, "b", w5=10100)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        row = got["keepalive"]["rows"]["5分〜1時間・keepalive"]
        self.assertEqual((row["failed"], row["avoided"]), (1, 0))
        self.assertAlmostEqual(row["failed_sent_cost"], row["sent_cost"])
        self.assertEqual(got["keepalive"]["expired_without_warming"]["share"], None)

    def test_a_wait_cut_by_a_compact_is_not_compared_with_the_lifetime(self) -> None:
        """待ちの間に compact が在れば、次の要求は作り直した文脈を書くので、送ったのに書き直した（両方払った）とは数えない。"""
        rows = [said(T0, "直して"), req(T0, "a", w5=10000),
                hook(T0 + 200, rolelaunch.KEEPALIVE_TEXT), req(T0 + 200, "p", read=10000, w5=10),
                said(T0 + 400, "<command-name>/compact</command-name>"), compact(T0 + 401, 10010, 2000),
                said(T0 + 900, "続き"), req(T0 + 900, "b", w5=2100)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        row = got["keepalive"]["rows"]["5分〜1時間・keepalive"]
        self.assertEqual((row["waits"], row["sent"], row["failed"], row["avoided"]), (1, 1, 0, 0))


class Compact(unittest.TestCase):
    def test_a_judged_compact_saves_reads_until_the_base_world_reaches_its_auto_line(self) -> None:
        rows = [said(T0, "直して"), req(T0, "a", read=150000, w1=1000),
                hook(T0 + 600, wake_compact.CONSULT_TEXT), req(T0 + 600, "q", read=151000, w1=20),
                said(T0 + 610, "<command-name>/compact</command-name>"), compact(T0 + 611, 151000, 10000),
                hook(T0 + 612, "（待ちの間に、" + renttalk.JUDGED_MARK + "。焦点: x）", "SessionStart:compact"),
                req(T0 + 613, "f", w1=12000),
                said(T0 + 700, "続き"), req(T0 + 700, "b", read=12000, w1=100)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        for name in ("low", "high"):
            c = got["compact"][name]
            self.assertEqual(c["count"], {"judged": 1, "cut": 0, "auto": 0})
            self.assertAlmostEqual(c["summary"], 151000 * 2e-7 + 10000 * 2e-5)
            # 縮めた後の最初の要求（入力の側）: 基準は前の文脈 151000 を読み、ターンの分（ターンの最初の要求の新しい部分 1001 と
            # 101 の中央値 1001）を書く
            self.assertAlmostEqual(c["first"], (151000 * 2e-7 + 1001 * 8e-6) - (1 * 4e-6 + 12000 * 8e-6))
        # 自動の compact が記録に無いので、線の下の端は BASE_AUTO_LINE と最大の文脈の大きい方、上の端は既定の線。どちらも着かない
        # 基準は実際より 151000 + 1001 − 12001 = 140000 大きい
        self.assertAlmostEqual(got["compact"]["high"]["kept"], 140000 * 2e-7)
        self.assertEqual((got["compact"]["turn_new"], got["compact"]["rebuild"]), (1001, 11000))
        self.assertEqual(got["compact"]["low"]["base_auto"], 0)
        self.assertEqual(got["asks"]["turns"], 1)

    def test_the_first_request_after_a_compact_rewrites_more_than_the_summary(self) -> None:
        # Claude Code は compact の後に指示ファイルや読んでいたファイルを足し直すので、最初の要求は要約 10000 より大きい 40001 を書く。
        # 基準との差は前の文脈とターンの分から、その 40001 を引いた物で、要約の大きさからは出さない
        rows = [said(T0, "直して"), req(T0, "a", read=150000, w1=1000),
                said(T0 + 610, "<command-name>/compact</command-name>"), compact(T0 + 611, 151000, 10000),
                hook(T0 + 612, "（待ちの間に、" + renttalk.JUDGED_MARK + "。焦点: x）", "SessionStart:compact"),
                req(T0 + 613, "f", w1=40000),
                said(T0 + 700, "続き"), req(T0 + 700, "b", read=40000, w1=100)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        c = got["compact"]["high"]
        self.assertAlmostEqual(c["first"], (151000 * 2e-7 + 1001 * 8e-6) - (1 * 4e-6 + 40000 * 8e-6))
        self.assertAlmostEqual(c["kept"], (151000 + 1001 - 40001) * 2e-7)
        self.assertEqual(got["compact"]["rebuild_over_summary"], 40001 - 1001 - 10000)

    def test_a_second_compact_before_any_real_request_keeps_the_base_world_of_the_first(self) -> None:
        # 1 回目は寿命 1 時間を過ぎた後なので、要約の要求は前の文脈を書き直す（cold）。間の keepalive は基準の世界に無いので、
        # 2 回目の後の基準の寿命は、1 回目の前の要求 a から測る
        judged = hook(T0 + 4201, "（待ちの間に、" + renttalk.JUDGED_MARK + "。）", "SessionStart:compact")
        rows = [said(T0, "直して"), req(T0, "a", read=150000, w1=1000),
                compact(T0 + 4000, 151000, 10000),
                hook(T0 + 4001, "（待ちの間に、" + renttalk.JUDGED_MARK + "。）", "SessionStart:compact"),
                hook(T0 + 4100, rolelaunch.KEEPALIVE_TEXT), req(T0 + 4100, "p", read=30000, w1=10),
                compact(T0 + 4200, 30000, 8000), judged,
                req(T0 + 4300, "f", w1=20000),
                said(T0 + 4400, "続き"), req(T0 + 4400, "b", read=20000, w1=100)]
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        c = got["compact"]["high"]
        self.assertEqual((c["count"]["judged"], c["cold"]), (2, 1))
        self.assertAlmostEqual(c["summary"], 151000 * 5e-6 + 10000 * 2e-5 + 30000 * 2e-7 + 8000 * 2e-5)
        # 基準の前の文脈は 1 回目の 151000 のまま。a から 4300 秒で寿命の外なので、書き直してターンの分 1001 を書く
        self.assertAlmostEqual(c["first"], (151000 + 1001) * 8e-6 - (1 * 4e-6 + 20000 * 8e-6))
        # 2 回目が区切りなら、基準でも打つかは基準の文脈 151000（COMPACT_FLOOR 以上）で決める
        rows[rows.index(judged)] = hook(T0 + 4201, "（区切り〔--compact〕で会話を compact した。…）", "SessionStart:compact")
        got, _ = rentfx.measure(T0, T0 + 86400, prices=prices(), files={SessionId("s1"): write(rows)})
        c = got["compact"]["high"]
        self.assertEqual((c["count"], c["shared"]), ({"judged": 1, "cut": 0, "auto": 0}, 1))

    def test_the_base_world_compacts_by_itself_at_its_auto_line_and_then_runs_smaller(self) -> None:
        rows = [said(T0, "直して"), req(T0, "a", read=160000, w1=1000),
                compact(T0 + 10, 161000, 10000),
                hook(T0 + 11, "（区切り〔--compact〕で会話を compact した。…）", "SessionStart:compact"),
                req(T0 + 12, "f", w1=12000),
                said(T0 + 20, "続き"), req(T0 + 20, "b", read=12000, w1=8000),   # 部品の判断の compact なら、基準は 20001 + 150000 で線 168000 に着く
                said(T0 + 30, "続き"), req(T0 + 30, "c", read=20000, w1=100)]
        sess = renttalk.Session(SessionId("s1"), renttalk.turns(given(chat_talk.talk_events(write(rows)))), prices(), T0, T0 + 86400)
        out = rentfx._comp_blank()
        sess.compacts(out, renttalk.Baseline(168000, 5000, 1001, 5000))
        # 区切りの compact は、基準の文脈 161000 が COMPACT_FLOOR 以上なので基準でも打つ（差に数えない）
        self.assertEqual((out["shared"], out["count"]["cut"], out["base_auto"]), (1, 0, 0))
        rows[3] = hook(T0 + 11, "（待ちの間に、" + renttalk.JUDGED_MARK + "。）", "SessionStart:compact")
        sess = renttalk.Session(SessionId("s1"), renttalk.turns(given(chat_talk.talk_events(write(rows)))), prices(), T0, T0 + 86400)
        out = rentfx._comp_blank()
        sess.compacts(out, renttalk.Baseline(168000, 5000, 1001, 5000))
        self.assertEqual((out["count"]["judged"], out["base_auto"]), (1, 1))
        # 縮めた後の最初の要求で、基準は 161000 + ターンの分 1001 = 162001。次の要求で 20001 + 150000 が線 168000 に着く
        self.assertAlmostEqual(out["base_summary"], (20001 + 150000) * 2e-7 + 5000 * 2e-5)
        # 基準は書き直す大きさ 5000 + 新しい 8001 を全部書く。その後は基準が 20001 − 13001 = 7000 小さい（実際が読みに払う）
        self.assertAlmostEqual(out["base_first"], 13001 * 8e-6 - (1 * 4e-6 + 8000 * 8e-6 + 12000 * 2e-7))
        self.assertAlmostEqual(out["kept"], -7000 * 2e-7)


class Outcomes(unittest.TestCase):
    def test_a_keyed_keepalive_decision_gets_what_it_paid_and_what_the_other_hand_would_have_cost(self) -> None:
        rows = [said(T0, "直して"), req(T0, "a", read=90000, w1=10000),
                hook(T0 + 3000, rolelaunch.KEEPALIVE_TEXT), req(T0 + 3000, "p", read=100000, w1=50, out=3),
                said(T0 + 5000, "続き"), req(T0 + 5000, "b", read=100000, w1=100)]
        p = prices()
        _, sessions = rentfx.measure(T0, T0 + 86400, prices=p, files={SessionId("s1"): write(rows)})
        records: list[RentRecord] = [{"scene": "keepalive", "ts": timex.utc(T0 + 2990), "input": {"key": "s1/0000abcd"}, "output": {"action": "rent"}},
                   {"scene": "keepalive", "ts": timex.utc(T0 + 2990), "input": {}, "output": {"action": "rent"}},
                   {"scene": "decide", "ts": timex.utc(T0), "input": {"key": "s1/x"}, "output": {}}]
        got, keyless = rentfx.outcomes(sessions, records, p)
        self.assertEqual(keyless, 1)
        self.assertEqual([g["key"] for g in got], ["s1/0000abcd"])
        self.assertAlmostEqual(got[0]["paid"], 1 * 4e-6 + 50 * 8e-6 + 100000 * 2e-7 + 3 * 2e-5)
        self.assertAlmostEqual(given(got[0]["alternative"]), 100000 * (8e-6 - 2e-7))


class PartCommands(unittest.TestCase):
    def test_the_real_part_keeps_outcomes_once_and_reads_them_back(self) -> None:
        # リポジトリの隣の部品を本当に起動する。記録は一時のファイルに書かせる
        env = dict(os.environ, RENT_OR_BUY_RECORD=os.path.join(scratch(), "d.jsonl"))
        got = rentx.prices("claude-opus-5-5", launch=rentx.Launch(env=env))
        self.assertEqual(set(taken(got)["rates"]), set(RATES))
        item: OutcomeRow = {"key": "s1/0000abcd", "paid": 0.1, "alternative": None, "detail": {"action": None, "gap": None}}
        self.assertEqual(rentx.outcome([item], launch=rentx.Launch(env=env)), {"recorded": 1, "duplicates": 0})
        self.assertEqual(rentx.outcome([item], launch=rentx.Launch(env=env)), {"recorded": 0, "duplicates": 1})
        rows = rentx.records(since="2000-01-01T00:00:00Z", launch=rentx.Launch(env=env))
        self.assertEqual([r["scene"] for r in taken(rows)], ["outcome"])
        done = rentx.outcome([typing.cast("OutcomeRow", {"key": "", "paid": 0})], launch=rentx.Launch(env=env))
        self.assertIn("終了コード 2", refusal(done))


class Command(unittest.TestCase):
    def test_since_and_until_go_only_with_rent_effect(self) -> None:
        import dispatch
        self.assertEqual(dispatch.main(["--since", "2026-10-24T00:00:00Z"]), 2)
        self.assertEqual(rentfx.main("あした", None), 2)


if __name__ == "__main__":
    unittest.main()
