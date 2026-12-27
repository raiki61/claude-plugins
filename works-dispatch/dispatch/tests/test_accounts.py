"""accounts ノード: 使用率の控えから、選べるアカウントとその順を決める（設計書のセクション 2 の 3）。"""

from __future__ import annotations

import io
import json
import pathlib
import tempfile
import typing
import unittest
from contextlib import redirect_stderr, redirect_stdout

from . import DISPATCH  # noqa: F401
from . import schemacheck
import claudex
import config
from config import Account
from vendor.multi_account_lib import usage
from nodes import accounts
from . import scratch
from .portstubs import BarePorts
from .typed import given, odd_talk

if typing.TYPE_CHECKING:
    from collections.abc import Container, Iterable, Mapping, Sequence
    from accounttypes import MoveChoice, Probed
    from porttypes import Session
    from vendor.multi_account_lib.ranking import Row
    from vendor.multi_account_lib.usage import Snapshot, SnapshotWindow, WindowName

NOW = 1791963000
ACCTS = (Account("main", "claude"), Account("p1", "c1"), Account("p2", "c2"), Account("p3", "c3"))


def limits() -> dict[str, Snapshot]:
    # 2026-10-14 の持ち主の控えの値
    return {
        "main": {"seven_day": {"used_percentage": 86, "resets_at": 1792119600},
                 "five_hour": {"used_percentage": 1, "resets_at": 1791979200}},
        "p1": {"seven_day": {"used_percentage": 38, "resets_at": 1792155600},
               "five_hour": {"used_percentage": 1, "resets_at": 1791979200}},
        "p2": {"seven_day": {"used_percentage": 86, "resets_at": 1792119600},
               "five_hour": {"used_percentage": 0, "resets_at": 1791979200}},
        "p3": {"seven_day": {"used_percentage": 79, "resets_at": 1792382400},
               "five_hour": {"used_percentage": 24, "resets_at": 1791968400}},
    }


def names(rows: Iterable[Row]) -> list[str]:
    return [r["name"] for r in rows]


def by(rows: Iterable[Row], name: str) -> Row:
    return next(r for r in rows if r["name"] == name)


def hours(n: float) -> float:
    return n * 3600


def window(used: float, resets_at: float) -> SnapshotWindow:
    return {"used_percentage": used, "resets_at": resets_at}


def zone_hours(text: str) -> config.Hours | None:
    """設定の hours の字を読んだ時間帯。地域の時刻の表の無い機械で地域の時刻を読めば None（その試験は NO_TABLE で飛ばす）。"""
    got = config.parse_hours(text)
    return None if isinstance(got, str) else got


class Rank(unittest.TestCase):
    def test_the_earlier_weekly_reset_comes_first(self) -> None:
        # 点数 = 5 時間の上限までの残りの割合 ÷ 週の切り替わりまでの時間。週の残りの量は入れない（タスク 8467bf）。
        # p2 1/43.5 時間 ≒ 0.0230・main 94/95 ÷ 43.5 ≒ 0.0227・p1 94/95 ÷ 53.5 ≒ 0.0185・p3 71/95 ÷ 116.5 ≒ 0.0064
        got = accounts.rank(ACCTS, limits(), accounts.Rules(95), NOW)
        self.assertEqual(names(got), ["p2", "main", "p1", "p3"])
        self.assertAlmostEqual(given(by(got, "p1")["score"]), 94 / 95 / 53.5, places=6)
        self.assertFalse(any(r["held"] for r in got))

    def test_the_order_follows_the_weekly_reset_time_when_the_five_hour_window_is_unknown_or_roomy(self) -> None:
        # 入力（使用率の控え・動いている会話の数）→ 期待する順の表。5 時間の枠が無い（null）アカウントは、週の残りの量でなく切り替わりの早さで
        # 決め、早く切り替わる物から上限の手前まで使い、残りの多い物は動いている会話がどれだけ寄っていても後に取っておく。週が切り替わって
        # 間もない物は、使用率が同じでも最後
        no_window: dict[str, Snapshot] = {"main": {"seven_day": window(86, NOW + hours(87.6)), "five_hour": None},
                     "p1": {"seven_day": window(88, NOW + hours(97.6)), "five_hour": None},
                     "p2": {"seven_day": window(87, NOW + hours(72.6)), "five_hour": None},
                     "p3": {"seven_day": window(30, NOW + hours(160.6)), "five_hour": None}}
        just_reset: dict[str, Snapshot] = {"main": {"seven_day": window(89, NOW + hours(28.7)), "five_hour": window(5, NOW + hours(4))},
                      "p1": {"seven_day": window(44, NOW + hours(38.7)), "five_hour": window(1, NOW + hours(2))},
                      "p2": {"seven_day": window(74, NOW + hours(13.7)), "five_hour": window(23, NOW + hours(1))},
                      "p3": {"seven_day": window(44, NOW + hours(101.7)), "five_hour": window(1, NOW + hours(1))}}
        table: dict[str, tuple[dict[str, Snapshot], dict[str, int] | None, list[str]]] = {"5 時間の枠がどのアカウントにも無く、残りの多い p3 に会話が 18 寄っている": (no_window, {"p3": 18}, ["p2", "main", "p1", "p3"]),
                 "週が切り替わって間もない p3 は最後で、ほかは切り替わりの早い順": (just_reset, None, ["p2", "main", "p1", "p3"])}
        for case, (lim, running, want) in table.items():
            with self.subTest(case):
                self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW, running)), want)

    def test_an_account_past_the_early_mark_waits_behind_the_others(self) -> None:
        # 区切りで早めに移す目安（既定 93%）に達し、1 時間より先まで戻らないアカウントは、立ててもすぐ early がほかへ移すので後ろへ
        lim: dict[str, Snapshot] = {"main": {"seven_day": window(86, NOW + hours(87.6)), "five_hour": None},
               "p1": {"seven_day": window(88, NOW + hours(97.6)), "five_hour": None},
               "p2": {"seven_day": window(94, NOW + hours(72.6)), "five_hour": None},
               "p3": {"seven_day": window(30, NOW + hours(160.6)), "five_hour": None}}
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual(names(got), ["main", "p1", "p3", "p2"])
        self.assertEqual((by(got, "p2")["held"], by(got, "p2")["eligible"]), (True, True))
        self.assertEqual(given(accounts.early(got, "p2", accounts.Line(93, 1, NOW)))["to"], "main")   # 早めに移す先も同じ順の頭
        # 目安を設定で上げれば後ろへ回さない
        self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95, early_percent=95), NOW))[0], "p2")
        # 達した枠が 1 時間以内に戻るなら後ろへ回さない（early も移さない）。切り替わりが最も早いので頭
        lim["p2"]["seven_day"] = window(94, NOW + hours(0.5))
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual((names(got)[0], by(got, "p2")["held"]), ("p2", False))
        # 5 時間の枠で達したときも同じ
        lim["p2"] = {"seven_day": window(50, NOW + hours(20)), "five_hour": window(94, NOW + hours(3))}
        self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW))[-1], "p2")
        # 全部が目安に達していれば、その中で切り替わりの早い順。why がそれを言う
        lim = {k: {"seven_day": window(94, NOW + hours(h)), "five_hour": None}
               for k, h in (("main", 50), ("p1", 30), ("p2", 70), ("p3", 90))}
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual(names(got), ["p1", "main", "p2", "p3"])
        self.assertIn("早めに移す目安に達している", accounts.why(got[0], NOW))

    def test_a_stale_snapshot_is_treated_as_unknown_and_goes_last(self) -> None:
        # 取り直しが何時間も止まった控えは、使い切っていても低く見える。古い値で選ばない
        lim = limits()
        given(lim["p1"]["five_hour"])["updated_at"] = NOW - hours(4)
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual(names(got)[-1], "p1")
        self.assertTrue(by(got, "p1")["stale"])
        self.assertFalse(by(got, "p1")["known"])
        self.assertIsNone(by(got, "p1")["score"])
        self.assertFalse(by(got, "p1")["stale_over"])   # 最後の値は上限の下（--move --if-limited は移さない）
        given(lim["p1"]["five_hour"])["used_percentage"] = 99
        self.assertTrue(by(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p1")["stale_over"])

    def test_five_hour_use_lowers_the_score_smoothly(self) -> None:
        # 5 時間の枠を使うほど点数は下がり、上限の手前で 0 に近づく（切り替わりの早いアカウントの 5 時間の枠を先に食い潰さない）。
        # 入力（5 時間の使用率・アカウントの組）→ 期待する順（頭から、書いた数だけ見る）と peak の表。p2 は 5 時間 40% で 55/95 ÷ 43.5 ≒ 0.0133 まで下がり、p1（0.0185）の後へ。
        # 週の切り替わりが十数時間早いだけで 5 時間の枠が 74% の p2 より、5 時間 2%・週 1% の main を先に使う
        lim = limits()
        given(lim["p2"]["five_hour"])["used_percentage"] = 40
        two: dict[str, Snapshot] = {"main": {"seven_day": window(1, NOW + 7 * hours(24)), "five_hour": window(2, NOW + hours(3))},
               "p2": {"seven_day": window(35, NOW + 6 * hours(24)), "five_hour": window(74, NOW + hours(1))}}
        full_week = limits()
        given(full_week["p2"]["five_hour"])["used_percentage"] = 0
        table = {"5 時間 40%": (ACCTS, lim, ["main", "p1", "p2", "p3"], {"p2": 86}),
                 "5 時間 0%": (ACCTS, full_week, ["p2"], {}),
                 "5 時間 74% の p2 と週の切り替わりが少し遅い main": ((ACCTS[0], ACCTS[2]), two, ["main", "p2"], {"p2": 74})}
        for case, (accts, rows, want, peaks) in table.items():
            with self.subTest(case):
                got = accounts.rank(accts, rows, accounts.Rules(95), NOW)
                self.assertEqual(names(got)[:len(want)], want)
                for name, peak in peaks.items():
                    self.assertEqual(by(got, name)["peak"], peak)

    def test_peak_uses_the_known_window_when_the_other_is_missing(self) -> None:
        lim = limits()
        lim["p1"]["five_hour"] = None
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual(by(got, "p1")["peak"], 38)
        self.assertAlmostEqual(given(by(got, "p1")["score"]), 1 / 53.5, places=6)   # 分からない 5 時間の枠は 0% とみなす

    def test_a_nearer_weekly_reset_raises_the_score_without_a_cliff(self) -> None:
        # 同じ使用率なら切り替わりの近い方が先。24 時間などの線は無く、時間に応じて滑らかに変わる
        lim = limits()
        scores = []
        for h in (20, 24, 25, 60, 100):
            lim["p2"]["seven_day"] = window(38, NOW + hours(h))
            given(lim["p2"]["five_hour"])["used_percentage"] = 1
            scores.append(given(by(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p2")["score"]))
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertAlmostEqual(scores[1] / scores[2], 25 / 24, places=6)   # 24 時間と 25 時間の差は 1 時間分だけ
        lim["p2"]["seven_day"] = window(38, NOW + hours(20))
        self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW))[0], "p2")

    def test_a_reset_within_the_last_hour_counts_as_one_hour(self) -> None:
        lim = limits()
        lim["p2"]["seven_day"] = window(90, NOW + 60)
        self.assertAlmostEqual(given(by(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p2")["score"]), 1.0, places=6)

    def test_an_unknown_weekly_reset_counts_as_a_full_week(self) -> None:
        lim = limits()
        lim["p2"]["seven_day"] = {"used_percentage": 0}
        given(lim["p2"]["five_hour"])["used_percentage"] = 0
        self.assertAlmostEqual(given(by(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p2")["score"]), 1 / 168, places=6)

    def test_a_freshly_reset_week_does_not_take_everything(self) -> None:
        # 週が切り替わったばかり（0%・168 時間）なら、残りが多くても、先に切り替わるアカウントを使い切った後に取っておく
        lim = limits()
        lim["p3"]["seven_day"] = window(0, NOW + hours(168))
        given(lim["p3"]["five_hour"])["used_percentage"] = 0
        self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW))[-1], "p3")

    def test_fewer_running_conversations_win_a_tie(self) -> None:
        # main と p2 は週 86%・同じ切り替わり・5 時間 0% で点数が同じ。動いている会話の少ない p2 が先
        lim = limits()
        given(lim["main"]["five_hour"])["used_percentage"] = 0
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW, {"main": 3, "p2": 1})
        self.assertEqual(names(got)[0:2], ["p2", "main"])
        self.assertEqual(by(got, "main")["running"], 3)
        self.assertEqual(by(got, "p1")["running"], 0)

    def test_same_running_count_falls_back_to_config_order(self) -> None:
        lim = limits()
        given(lim["main"]["five_hour"])["used_percentage"] = 0
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW, {"main": 2, "p2": 2})
        self.assertEqual(names(got)[0:2], ["main", "p2"])

    def test_running_does_not_beat_a_higher_score(self) -> None:
        self.assertEqual(names(accounts.rank(ACCTS, limits(), accounts.Rules(95), NOW, {"p2": 9}))[0], "p2")

    def test_an_account_at_or_over_the_limit_is_excluded_from_the_table(self) -> None:
        # 使用率は 1% 刻みの整数で届くので、95 は 95.0〜95.9% のどれか。上限ちょうども外す。週の切り替わりが近くても同じ
        windows: tuple[WindowName, ...] = ("seven_day", "five_hour")
        for window_name in windows:
            for used in (94, 95, 96):
                for reset in ("far", "near"):
                    with self.subTest(window=window_name, used=used, reset=reset):
                        lim = limits()
                        given(lim["p2"][window_name])["used_percentage"] = used
                        if reset == "near":
                            given(lim["p2"]["seven_day"])["resets_at"] = NOW + hours(2)
                        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
                        row = by(got, "p2")
                        if used < 95:
                            self.assertTrue(row["eligible"])
                            self.assertIsNone(row["reason"])
                        else:
                            self.assertFalse(row["eligible"])
                            self.assertIn(window_name, given(row["reason"]))   # どの枠で外したかと値が訳に届く
                            self.assertIn(f"{used}%", given(row["reason"]))
                            self.assertEqual(names(got)[-1], "p2")   # 選べない物は最後
                            self.assertEqual(names(got)[0], "main")

    def test_past_reset_counts_as_zero(self) -> None:
        lim = limits()
        lim["p3"]["seven_day"] = {"used_percentage": 99, "resets_at": NOW - 10}
        row = by(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p3")
        self.assertTrue(row["eligible"])
        self.assertEqual(row["seven_day"]["used"], 0)

    def test_missing_or_broken_limits_go_last_but_eligible(self) -> None:
        lim: dict[str, Snapshot | None] = {**limits(), "p1": None}
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertEqual(names(got)[-1], "p1")
        self.assertTrue(by(got, "p1")["eligible"])
        self.assertFalse(by(got, "p1")["known"])

    def test_account_without_usage_window_is_eligible_after_measured_ones(self) -> None:
        # 使用率の枠の無いアカウント（Ollama・Foundry など）は控えを読まない。古い控えが残っていても使用率で外さない
        accts = ACCTS[:2] + (Account("local", "claude-ollama", None, None, False), Account("p9", "c9"))
        lim = limits()
        lim["local"] = {"seven_day": {"used_percentage": 99, "resets_at": NOW + 60}, "five_hour": None}
        got = accounts.rank(accts, lim, accounts.Rules(95), NOW)
        self.assertEqual(names(got), ["main", "p1", "local", "p9"])
        self.assertTrue(by(got, "local")["eligible"])
        self.assertIsNone(by(got, "local")["seven_day"]["used"])

    def test_missing_limits_go_last_even_with_no_running_conversation(self) -> None:
        lim: dict[str, Snapshot | None] = {**limits(), "p1": None}
        self.assertEqual(names(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW, {"p3": 5, "main": 5, "p2": 5}))[-1], "p1")

class NoFiveHourWindow(unittest.TestCase):
    """5 時間の枠の無いアカウント（2026-11-01 から、いちばん上のサブスクリプション）。控えの five_hour が null で、週の枠だけが在る。"""

    def lim(self, **five: SnapshotWindow) -> dict[str, Snapshot]:
        out: dict[str, Snapshot] = {}
        for name, row in limits().items():
            out[name] = {"seven_day": row["seven_day"], "five_hour": five.get(name)}
        return out

    def test_week_alone_decides_the_order_and_the_limit(self) -> None:
        lim = self.lim()
        lim["p1"]["seven_day"] = {"used_percentage": 95, "resets_at": 1792155600}
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        p2 = by(got, "p2")
        self.assertTrue(p2["known"])
        self.assertEqual(p2["absent"], ["five_hour"])
        self.assertEqual(p2["five_hour"], {"used": None, "resets_at": None})
        self.assertAlmostEqual(given(p2["score"]), 1 / 43.5, places=6)   # 5 時間の項は掛けない（1）
        self.assertFalse(by(got, "p1")["eligible"])
        self.assertIn("seven_day が 95%", given(by(got, "p1")["reason"]))
        self.assertEqual(names(got), ["main", "p2", "p3", "p1"])   # main と p2 は同じ点数で、設定の順
        self.assertEqual(schemacheck.check({"schema": 1, "accounts": got}, schemacheck.schema("accounts")), [])

    def test_mixed_plans_keep_the_five_hour_window_where_it_exists(self) -> None:
        lim = self.lim(p3={"used_percentage": 96, "resets_at": 1791968400})
        got = accounts.rank(ACCTS, lim, accounts.Rules(95), NOW)
        self.assertFalse(by(got, "p3")["eligible"])
        self.assertIn("five_hour が 96%", given(by(got, "p3")["reason"]))
        self.assertEqual(by(got, "p3")["absent"], [])

    def test_the_reason_says_there_is_no_five_hour_window_instead_of_unknown(self) -> None:
        row = by(accounts.rank(ACCTS, self.lim(), accounts.Rules(95), NOW), "p1")
        line = accounts.why(row, NOW)
        self.assertIn("5 時間の枠なし・週 38%", line)
        self.assertNotIn(accounts._pct(None), line)   # 「不明」は出さない

    def test_unknown_stays_for_a_missing_or_stale_snapshot(self) -> None:
        self.assertEqual(by(accounts.rank(ACCTS, {"p1": None}, accounts.Rules(95), NOW), "p1")["absent"], [])
        old: Snapshot = {"five_hour": None, "seven_day": {"used_percentage": 38, "resets_at": 1792155600, "updated_at": NOW - hours(4)}}
        row = by(accounts.rank(ACCTS, {"p1": old}, accounts.Rules(95), NOW), "p1")
        self.assertEqual(row["absent"], [])
        self.assertEqual((row["known"], row["stale"]), (False, True))   # 古い控えは分からない物として扱う

    def test_a_snapshot_with_no_window_at_all_is_not_called_week_only(self) -> None:
        row = by(accounts.rank(ACCTS, {"p1": {"five_hour": None, "seven_day": None}}, accounts.Rules(95), NOW), "p1")
        self.assertEqual(row["absent"], [])
        self.assertIn(accounts._pct(None), accounts.why(row, NOW))

    def test_moving_early_looks_at_the_week_alone(self) -> None:
        lim = self.lim()
        lim["p2"]["seven_day"] = {"used_percentage": 92, "resets_at": 1792119600}
        got = accounts.early(accounts.rank(ACCTS, lim, accounts.Rules(95), NOW), "p2", accounts.Line(90, 1, NOW))
        self.assertEqual(given(got)["to"], "main")   # 目安に届かないアカウントのうち、週の切り替わりの早い main
        self.assertIn("週の枠 92%", given(got)["why"])
        self.assertNotIn("5 時間", given(got)["why"])

    def test_read_limits_keeps_a_null_five_hour_window(self) -> None:
        d = pathlib.Path(scratch())
        (d / "p2.json").write_text(json.dumps({"five_hour": None, "seven_day": {"used_percentage": 28, "resets_at": 1}}),
                                   encoding="utf-8")
        self.assertIsNone(given(usage.read_usage(d, ["p2"])["p2"])["five_hour"])


class Running(unittest.TestCase):
    def test_background_by_state_and_interactive_by_status(self) -> None:
        # 2026-10-16 にローカルの 2.1.x で見た形: 背景の会話は state（status も付くことがある）、対話の会話は status だけ
        items: list[Session] = [
            {"kind": "background", "state": "working", "status": "busy"},
            {"kind": "background", "state": "blocked"},
            odd_talk({"kind": "background", "state": "idle", "status": "busy"}),
            {"kind": "interactive", "status": "busy"},
            {"kind": "interactive", "status": "idle"},
            {"kind": "interactive"},
            typing.cast("Session", {"kind": "interactive", "status": "waiting", "waitingFor": "permission prompt"}),   # 本体の読まないフィールドも付く
        ]
        self.assertEqual([accounts.is_running(i) for i in items], [True, True, False, True, False, False, True])
        self.assertEqual(accounts.count_running({"a": items, "b": []}), {"a": 4, "b": 0})

    def test_unreadable_account_counts_as_zero_with_a_note(self) -> None:
        def list_sessions(cdir: str | None) -> list[Session]:
            if cdir == "bad":
                raise claudex.Error("claude agents --json（bad）: 読めない")
            if cdir == "gone":
                raise FileNotFoundError("claude")
            return [{"status": "busy"}]
        accts = (Account("acct-ok", "ca", "ok"), Account("acct-bad", "cb", "bad"), Account("acct-gone", "cc", "gone"))
        counts, notes = accounts.gather_running(accts, list_sessions)
        self.assertEqual(counts, {"acct-ok": 1, "acct-bad": 0, "acct-gone": 0})
        self.assertEqual(len(notes), 2)
        # 注記は読めなかったアカウントの名前と、読めなかった訳（例外の字）を持つ
        self.assertIn("acct-bad", notes[0])
        self.assertIn("claude agents --json（bad）: 読めない", notes[0])
        self.assertIn("acct-gone", notes[1])


class FakePorts(BarePorts):
    def __init__(self, lim: Mapping[str, Snapshot | None], listed: Mapping[str | None, list[Session] | Exception], now: float = NOW, probe: dict[str, Probed] | None = None) -> None:
        super().__init__(now=now)
        self.lim, self.listed, self.probe = lim, listed, probe
        self.probed: list[tuple[tuple[str, ...], bool]] = []

    def refresh_limits(self, cfg: config.Config, names: Container[str], force: bool = True, budget: float | None = None) -> dict[str, Probed]:
        self.probed.append((tuple(a.name for a in cfg.accounts if a.name in names), force))
        self.budget = budget
        return self.probe or {}

    def read_limits(self, limits_dir: str, names: Iterable[str]) -> dict[str, Snapshot | None]:
        return {n: self.lim.get(n) for n in names}

    def list_sessions(self, config_dir: str | None, include_done: bool = False) -> list[Session]:
        got = self.listed[config_dir]
        if isinstance(got, Exception):
            raise got
        return got


class Pick(unittest.TestCase):
    def setUp(self) -> None:
        d = pathlib.Path(scratch())
        (d / "second.md").write_text("二手目", encoding="utf-8")
        (d / "c.toml").write_text(f"""
limits_dir = '{(d / "limits").as_posix()}'
accounts = [
  {{ name = "main", command = "claude" }},
  {{ name = "p1", command = "c1", config_dir = "d1" }},
  {{ name = "p2", command = "c2", config_dir = "d2" }},
  {{ name = "p3", command = "c3", config_dir = "d3" }},
]
[[repos]]
repo = "o/r"
second_prompt_file = '{(d / "second.md").as_posix()}'
source = "s"
""", encoding="utf-8")
        self.cfg = str(d / "c.toml")

    def run_main(self, args: Iterable[str], ports: FakePorts) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = accounts.main(["--config", self.cfg, *args], env={}, ports=ports)
        return code, out.getvalue(), err.getvalue()

    def test_human_line_names_the_account_its_command_and_why(self) -> None:
        ports = FakePorts(limits(), {None: [], "d1": [], "d2": [{"status": "busy"}], "d3": []})
        code, out, err = self.run_main(["--pick"], ports)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("\n"), 1)
        self.assertTrue(out.startswith("p2: c2 — "))
        self.assertIn("5 時間 0%・週 86%", out)
        self.assertIn("動いている会話 1 件", out)
        self.assertEqual(err, "")
        # 古い控えだけ取り直す（dispatch の始める前の取り直しと違い、新しい控えには問い合わせない）
        self.assertEqual(ports.probed, [(("main", "p1", "p2", "p3"), False)])

    def test_near_weekly_reset_is_explained(self) -> None:
        lim = limits()
        given(lim["p3"]["seven_day"])["resets_at"] = NOW + hours(5) + 30 * 60
        ports = FakePorts(lim, {None: [], "d1": [], "d2": [], "d3": []})
        _, out, _ = self.run_main(["--pick", "--no-probe"], ports)
        # 点数は 71/95 ÷ 5.5 時間 ≒ 0.136 で、p2（0.023）より高い
        self.assertTrue(out.startswith("p3: c3 — "), out)
        for word in ("24%", "79%", "5 時間 30 分", "0.136"):   # 使用率・切り替わりまでの時間・点数が訳に届く
            self.assertIn(word, out)
        _, out, _ = self.run_main(["--pick", "--json", "--no-probe"], ports)
        got = json.loads(out)
        self.assertEqual(got["pick"]["name"], "p3")
        self.assertAlmostEqual(given(by(got["accounts"], "p3")["score"]), 71 / 95 / 5.5, places=6)

    def test_json_has_the_pick_every_row_and_notes(self) -> None:
        ports = FakePorts(limits(), {None: [], "d1": [], "d2": claudex.Error("x"), "d3": []})
        code, out, _ = self.run_main(["--pick", "--json", "--no-probe"], ports)
        got = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(ports.probed, [])
        self.assertEqual({k: got["pick"][k] for k in ("name", "command", "config_dir")},
                         {"name": "p2", "command": "c2", "config_dir": "d2"})
        self.assertEqual(names(got["accounts"]), ["p2", "main", "p1", "p3"])
        self.assertEqual(len(got["notes"]), 1)
        self.assertEqual(schemacheck.check(got, schemacheck.schema("accounts")), [])

    def test_accounts_the_probe_could_not_check_are_named_in_json_and_notes(self) -> None:
        # 取り直しの通信が返らなくても、上限の秒で切って前の控えで選び、確かめていないことを呼び手に知らせる（タスク 27f431）
        lim = limits()
        given(lim["p1"]["seven_day"])["updated_at"] = NOW - 1800
        given(lim["p1"]["five_hour"])["updated_at"] = NOW - 1200
        probe: dict[str, Probed] = {"main": {"result": "fresh", "reason": None},
                 "p1": {"result": "failed", "reason": "通信に失敗（プロキシの設定か通信断）: OSError('10 秒待っても応答が無い')"},
                 "p2": {"result": "over_budget", "reason": "取り直しの時間の上限 30 秒を使い切ったので問い合わせていない"},
                 "p3": {"result": "ok", "reason": None}}
        ports = FakePorts(lim, {None: [], "d1": [], "d2": [], "d3": []}, probe=probe)
        code, out, _ = self.run_main(["--pick", "--json"], ports)
        got = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(ports.budget, accounts.PICK_PROBE_BUDGET)
        self.assertEqual(got["probe"], probe)
        self.assertEqual([(x["name"], x["since"]) for x in got["unchecked"]], [("p1", NOW - 1800), ("p2", None)])
        # 注記は確かめられなかったアカウントごとに 1 つで、訳を添える（文の言い回しは表示の物なので、ここでは比べない）
        self.assertEqual(got["notes"], [accounts.unchecked_note(x, NOW) for x in got["unchecked"]])
        self.assertTrue(probe["p1"]["reason"] in got["notes"][0] and probe["p2"]["reason"] in got["notes"][1], got["notes"])
        self.assertEqual(schemacheck.check(got, schemacheck.schema("accounts")), [])
        # 人が読む形では、注記を標準エラーに出す
        _, _, err = self.run_main(["--pick"], ports)
        self.assertTrue(all(n in err for n in got["notes"]), err)

    def test_no_probe_reports_no_probe_result(self) -> None:
        ports = FakePorts(limits(), {None: [], "d1": [], "d2": [], "d3": []})
        _, out, _ = self.run_main(["--pick", "--json", "--no-probe"], ports)
        got = json.loads(out)
        self.assertIsNone(got["probe"])
        self.assertEqual(got["unchecked"], [])

    def test_unreadable_count_is_noted_on_stderr(self) -> None:
        ports = FakePorts(limits(), {None: [], "d1": OSError("no claude"), "d2": [], "d3": []})
        code, out, err = self.run_main(["--pick", "--no-probe"], ports)
        self.assertEqual(code, 0)
        # 数えられなかったアカウントと訳が標準エラーの注記に届く
        self.assertIn("p1", err)
        self.assertIn("no claude", err)

    def test_nothing_eligible_exits_1_with_the_reasons(self) -> None:
        lim: dict[str, Snapshot] = {n: {"seven_day": window(99, NOW + hours(1)), "five_hour": window(1, NOW + hours(1))} for n in ("main", "p1", "p2", "p3")}
        ports = FakePorts(lim, {None: [], "d1": [], "d2": [], "d3": []})
        code, out, err = self.run_main(["--pick", "--no-probe"], ports)
        self.assertEqual((code, out), (1, ""))
        # 選べなかった訳を、アカウントごとに名前・枠・使用率を添えて出す
        for n in ("main", "p1", "p2", "p3"):
            self.assertIn(n, err)
        self.assertIn("seven_day", err)
        self.assertIn("99%", err)
        code, out, _ = self.run_main(["--pick", "--json", "--no-probe"], ports)
        self.assertEqual(code, 1)
        self.assertIsNone(json.loads(out)["pick"])

    def test_without_pick_every_row_is_listed_and_nothing_is_probed(self) -> None:
        ports = FakePorts(limits(), {None: [{"state": "working"}], "d1": [], "d2": [], "d3": []})
        code, out, _ = self.run_main([], ports)
        got = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(ports.probed, [])
        self.assertEqual(by(got["accounts"], "main")["running"], 1)
        self.assertNotIn("pick", got)


class ReadLimits(unittest.TestCase):
    def test_reads_files_and_marks_missing_or_broken_as_none(self) -> None:
        d = pathlib.Path(scratch())
        (d / "main.json").write_text(json.dumps(limits()["main"]), encoding="utf-8")
        (d / "p2.json").write_text("{broken", encoding="utf-8")
        (d / "p3.json").write_text(json.dumps({"seven_day": "x"}), encoding="utf-8")
        got = usage.read_usage(str(d), ["main", "p1", "p2", "p3"])
        self.assertEqual(given(given(got["main"])["seven_day"])["used_percentage"], 86)
        self.assertIsNone(got["p1"])
        self.assertIsNone(got["p2"])
        self.assertIsNone(got["p3"])

    def test_a_null_window_keeps_the_other_and_the_account_is_over_the_limit(self) -> None:
        # 5 時間の枠が 429 で断られ、7 日の枠の見出しが無い控え（limits_probe.from_headers が seven_day を null で書く）。全体を捨てると、
        # 断られているアカウントを使用率の分からない物として選んでいた
        d = pathlib.Path(scratch())
        (d / "p1.json").write_text(json.dumps({"five_hour": {"used_percentage": 100, "resets_at": 2000}, "seven_day": None}), encoding="utf-8")
        got = usage.read_usage(str(d), ["p1"])
        self.assertEqual(given(given(got["p1"])["five_hour"])["used_percentage"], 100)
        (row,) = accounts.rank([config.Account(name="p1", command="claude")], got, accounts.Rules(95), 1000)
        self.assertFalse(row["eligible"])


if __name__ == "__main__":
    unittest.main()

# 下の 2 つは日本時間（Asia/Tokyo）の枠で見る。地域の表（tzdata）の無い機械〔Windows の CI など〕では読めないので見送る
# （表の無いときの読みは test_config の test_a_region_needs_the_table、枠の決まりは表の有る機械で見る）
NO_TABLE = "地域の表（tzdata）が無く、Asia/Tokyo を読めない"


@unittest.skipUnless(config.zone_of("Asia/Tokyo"), NO_TABLE)
class Hours(unittest.TestCase):
    """使える時間帯（設定の hours）。CheapestInference の Europe 枠（UTC 08:00〜16:00、日本時間 17:00〜翌 1:00）。タスク番号 c66192。"""

    # 日本時間の 2026-10-19 20:23（枠の中）・10-20 00:40（終わりの 20 分前）・01:00（終わり）・09:00（枠の外）
    inside, closing, end, outside = 1792408980, 1792424400, 1792425600, 1792454400
    cheap = Account("cheap", "claude-cheapest", limits=False, hours=zone_hours("17:00-25:00 Asia/Tokyo"))

    def test_the_window_opens_and_closes_across_midnight(self) -> None:
        utc = given(zone_hours("08:00-16:00 UTC"))
        for at in (self.inside, self.closing):
            self.assertEqual(accounts.opening(given(self.cheap.hours), at), {"open": True, "closes_at": self.end, "opens_at": None})
            self.assertEqual(accounts.opening(utc, at), accounts.opening(given(self.cheap.hours), at))   # 同じ枠を日本時間と UTC で書いた
        self.assertEqual(accounts.opening(given(self.cheap.hours), self.end), {"open": False, "closes_at": None, "opens_at": self.end + 16 * 3600})
        self.assertFalse(accounts.opening(utc, self.outside)["open"])
        self.assertIsNone(accounts.shut(given(zone_hours("00:00-24:00 UTC")), 1792454400 - 600, 30))   # 一日中は日の境目の手前でも選ぶ

    def test_rank_skips_the_account_outside_or_near_the_end_of_its_hours(self) -> None:
        accts = (Account("p1", "c1"), self.cheap)
        lim: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 99, "resets_at": self.inside + 86400 * 3}, "five_hour": {"used_percentage": 1}}}
        rows = accounts.rank(accts, lim, accounts.Rules(95), self.inside)
        self.assertEqual(names(rows), ["cheap", "p1"])   # 使用率の分からないアカウントでも、時間帯の中なら上限のアカウントより前
        self.assertTrue(by(rows, "cheap")["eligible"])
        self.assertEqual((by(rows, "cheap")["hours"], by(rows, "cheap")["shut"]), ("17:00-25:00 Asia/Tokyo", False))
        # 訳には、終わる手前なら残りの時間、外なら次に始まる時刻が届く
        for at, word in ((self.closing, "20 分"), (self.outside, "17:00 Asia/Tokyo")):
            row = by(accounts.rank(accts, lim, accounts.Rules(95), at), "cheap")
            self.assertEqual((row["eligible"], row["shut"]), (False, True))
            self.assertIn(word, given(row["reason"]))
        self.assertTrue(by(accounts.rank(accts, lim, accounts.Rules(95, hours_margin_minutes=10), self.closing), "cheap")["eligible"])
        self.assertEqual(schemacheck.check({"schema": 1, "accounts": rows}, schemacheck.schema("accounts")), [])

    def test_eligible_at_and_the_next_look_of_a_waiting_move(self) -> None:
        # --move --if-limited が移る先も無く待つとき、選べないアカウントがまた選べるようになる時刻まで待つ（タスク番号 e33748）
        accts = (Account("p1", "c1"), self.cheap)
        week = self.inside + 86400 * 3
        lim: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 99, "resets_at": week}, "five_hour": {"used_percentage": 1}}}
        opens = self.end + 16 * 3600   # 次の日の 17:00 Asia/Tokyo
        for at in (self.closing, self.outside):
            rows = accounts.rank(accts, lim, accounts.Rules(95), at)
            self.assertEqual((by(rows, "p1")["eligible_at"], by(rows, "cheap")["eligible_at"]), (week, opens))
            self.assertEqual(accounts.next_look(rows, at, 600), opens)   # 早く空く方
        rows = accounts.rank(accts, lim, accounts.Rules(95), self.inside)
        self.assertIsNone(by(rows, "cheap")["eligible_at"])   # 選べる
        self.assertEqual(accounts.next_look(rows, self.inside, 600), self.inside + 600)   # 選べるアカウントが在れば最短の間
        unknown: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 99}, "five_hour": {"used_percentage": 1}}}
        rows = accounts.rank(accts, unknown, accounts.Rules(95), self.outside)
        self.assertIsNone(by(rows, "p1")["eligible_at"])   # 切り替わりの時刻が分からない
        self.assertEqual(accounts.next_look(rows, self.outside, 600), opens)
        self.assertEqual(accounts.next_look(accounts.rank(accts[:1], unknown, accounts.Rules(95), self.outside), self.outside, 600), self.outside + 600)
        self.assertEqual(schemacheck.check({"schema": 1, "accounts": rows}, schemacheck.schema("accounts")), [])

    def test_early_moves_off_the_account_before_its_hours_end(self) -> None:
        accts = (Account("p1", "c1"), self.cheap)
        lim: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 50}, "five_hour": {"used_percentage": 1}}}
        self.assertIsNone(accounts.early(accounts.rank(accts, lim, accounts.Rules(95), self.inside), "cheap", accounts.Line(90, 1, self.inside)))
        got = accounts.early(accounts.rank(accts, lim, accounts.Rules(95), self.closing), "cheap", accounts.Line(90, 1, self.closing))
        self.assertEqual((given(got)["to"], given(got)["kind"]), ("p1", "hours"))
        self.assertIn("20 分", given(got)["why"])   # 終わりまでの残りが訳に届く
        full: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 99}, "five_hour": {"used_percentage": 1}}}
        got = accounts.early(accounts.rank(accts, full, accounts.Rules(95), self.closing), "cheap", accounts.Line(90, 1, self.closing))
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "hours_none"))
        got = accounts.early(accounts.rank(accts, lim, accounts.Rules(95), self.outside), "p1", accounts.Line(90, 1, self.outside), wish="cheap")
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "bad"))   # 名指しの先が時間帯の外
        self.assertIn("cheap", given(got)["why"])
        got = accounts.early(accounts.rank(accts, lim, accounts.Rules(95), self.closing), "cheap", accounts.Line(90, 1, self.closing), wish="p9")
        self.assertEqual((given(got)["to"], given(got)["kind"]), ("p1", "hours"))   # 名指しが使えなくても、終わる手前ならほかへ移す


@unittest.skipUnless(config.zone_of("Asia/Tokyo"), NO_TABLE)
class Prefer(unittest.TestCase):
    """会社の形の役か受け持ちが名指したアカウント（accounts.prefer）。my_notes のタスク 20261020-084411-d23053 の、写しの後始末を
    cheapest の使える時間帯の中は cheapest で回す形。"""

    cheap = Hours.cheap
    accts = (Account("p1", "c1"), cheap)
    lim: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 10, "resets_at": Hours.inside + 86400 * 3}, "five_hour": {"used_percentage": 1}}}

    def rows(self, at: float = Hours.inside) -> list[Row]:
        return accounts.rank(self.accts, self.lim, accounts.Rules(95), at)

    def test_a_usable_wish_goes_first_even_without_limits(self) -> None:
        self.assertEqual(names(self.rows()), ["p1", "cheap"])   # 名指しが無ければ、控えの無い cheap は後
        got, note = accounts.prefer(self.rows(), accounts.Wish("cheap", 0, "役 写しの後始末"))
        self.assertEqual((names(got), note), (["cheap", "p1"], None))
        self.assertEqual(accounts.prefer(self.rows(), accounts.Wish(None, 0, None)), (self.rows(), None))

    def test_an_unusable_wish_keeps_the_usage_order_and_says_why(self) -> None:
        for at, opened in ((Hours.outside, 0), (Hours.closing, 0), (Hours.inside, 1)):
            with self.subTest(at=at, opened=opened):
                got, note = accounts.prefer(self.rows(at), accounts.Wish("cheap", opened, "役 写しの後始末"))
                self.assertEqual(names(got), ["p1", "cheap"])   # 名指しを使わず、使用率の順のまま
                self.assertIn("役 写しの後始末", given(note))   # 名指した所と名指したアカウントが注記に届く
                self.assertIn("cheap", given(note))
                reason = by(self.rows(at), "cheap")["reason"]
                if reason:   # 時間帯で外れたときは、rank の訳がそのまま注記に届く
                    self.assertIn(reason, given(note))
        got, note = accounts.prefer(self.rows(), accounts.Wish("p9", 0, "受け持ち 写し"))
        self.assertEqual(names(got), ["p1", "cheap"])
        self.assertIn("p9", given(note))

    def test_max_open_allows_that_many_open_conversations(self) -> None:
        got, note = accounts.prefer(self.rows(), accounts.Wish("cheap", 2, "役 写しの後始末", max_open=3))
        self.assertEqual((names(got)[0], note), ("cheap", None))
        got, note = accounts.prefer(self.rows(), accounts.Wish("cheap", 3, "役 写しの後始末", max_open=3))
        self.assertEqual(names(got)[0], "p1")
        self.assertIn("cheap", given(note))
        self.assertIn("3", given(note))   # 開いている数と上限が注記に届く

    def test_an_account_over_its_limit_is_not_used_even_when_named(self) -> None:
        lim: dict[str, Snapshot] = {"p1": {"seven_day": {"used_percentage": 99, "resets_at": Hours.inside + 86400}, "five_hour": {"used_percentage": 1}}}
        got, note = accounts.prefer(accounts.rank(self.accts, lim, accounts.Rules(95), Hours.inside), accounts.Wish("p1", 0, "役 作業"))
        self.assertEqual(names(got)[0], "cheap")
        self.assertIn("p1", given(note))   # 外した枠と使用率が注記に届く
        self.assertIn("seven_day", given(note))
        self.assertIn("99%", given(note))

    def test_open_conversations_count_idle_background_ones(self) -> None:
        items: list[Session] = [odd_talk({"state": "idle"}), {"state": "done"}, {"state": "stopped"}, {"state": "failed"},
                 {"status": "idle"}, {"status": "busy"}, {"state": "working"}]
        self.assertEqual(accounts.count_open(items), 3)   # 待機中の裏の会話・動いている対話の会話・作業中の裏の会話
        self.assertEqual(accounts.count_open([]), 0)


class Early(unittest.TestCase):
    """区切りで早めに移すか（accounts.early）。タスク番号 215886 の 2026-10-19 09:05 の控え（p3 は 5 時間 77%・週 98%、週の枠は 3 時間 56 分で戻る）。"""

    now = 1792368333

    def rows(self, **more: Snapshot) -> list[Row]:
        lim: dict[str, Snapshot] = {"main": {"five_hour": {"used_percentage": 7, "resets_at": 1792375200}, "seven_day": {"used_percentage": 81, "resets_at": 1792724400}},
               "p1": {"five_hour": {"used_percentage": 9, "resets_at": 1792384200}, "seven_day": {"used_percentage": 85, "resets_at": 1792760400}},
               "p2": {"five_hour": {"used_percentage": 0, "resets_at": 1792383600}, "seven_day": {"used_percentage": 98, "resets_at": 1792670400}},
               "p3": {"five_hour": {"used_percentage": 77, "resets_at": 1792373400}, "seven_day": {"used_percentage": 98, "resets_at": 1792382400}},
               **more}
        return accounts.rank(ACCTS, lim, accounts.Rules(95), self.now)

    def test_the_hot_account_moves_to_the_head_of_the_order_below_the_mark(self) -> None:
        got = accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now))
        self.assertEqual(given(got)["to"], "main")   # p2 は上限、main（81%）と p1（85%）のうち使用率の順の頭
        self.assertIn("週の枠 98%", given(got)["why"])

    def test_no_move_under_the_mark_or_when_the_hot_window_resets_soon_or_without_a_roomy_account(self) -> None:
        self.assertIsNone(accounts.early(self.rows(), "p1", accounts.Line(90, 1, self.now)))   # 目安に届かない
        self.assertIsNone(accounts.early(self.rows(), "p9", accounts.Line(90, 1, self.now)))   # 控えの無いアカウント
        got = accounts.early(self.rows(), "p3", accounts.Line(90, 4, self.now))   # 週の枠は 3 時間 56 分で戻る
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "soon"))
        got = accounts.early(self.rows(), "p3", accounts.Line(80, 1, self.now))   # main 81%・p1 85% も目安に達する
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "none"))

    def test_every_account_that_failed_to_start_is_avoided(self) -> None:
        # 起動できなかった先を 1 つだけ覚えると、2 つの先を交互に選び直す。覚えた先は全部避ける
        self.assertEqual(given(accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), avoid="main"))["to"], "p1")
        got = accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), avoid=accounts.kept_with("main", "p1"))
        self.assertIsNone(given(got)["to"])
        self.assertEqual(accounts.kept_with("p1", "main"), "main,p1")
        self.assertEqual(accounts.kept_with(None, "p1"), "p1")
        self.assertEqual(accounts.kept_without("main,p1", "p1"), "main")   # 名指し直した先だけを外す
        self.assertIsNone(accounts.kept_without("p1", "p1"))   # 残りが無ければ属性を消す

    def test_a_named_reservation_on_a_remembered_account_says_how_to_try_again(self) -> None:
        got = accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), wish="p1", avoid="p1")
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "bad"))
        self.assertIn("--move で名指し直す", given(got)["why"])

    def test_the_named_account_is_taken_unless_it_is_over_its_limit(self) -> None:
        self.assertEqual(given(accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), wish="p1"))["to"], "p1")
        self.assertEqual(given(accounts.early(self.rows(), "main", accounts.Line(90, 1, self.now), wish="p1"))["to"], "p1")   # 目安を待たない
        self.assertIsNone(given(accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), wish="p2"))["to"])   # 上限に達した
        self.assertIsNone(given(accounts.early(self.rows(), "p3", accounts.Line(90, 1, self.now), wish="p9"))["to"])


class TurnEnd(unittest.TestCase):
    """ターンの終わりに移す腕（accounts.early の limit・move・heavy と予約の ANY）と、移る先が立てる時の rank と同じ線で決まること（タスク 1abaa4）。
    線は持ち主の設定の値（limit_percent 97・move_early_percent 95）。main と p3 は空いていて、p1 は目安を越えて 1 時間より先まで戻らない（held）。"""

    def rows(self, p2: SnapshotWindow, main: int = 50, p3: int = 20) -> list[Row]:
        lim: dict[str, Snapshot] = {"main": {"seven_day": window(main, NOW + hours(100)), "five_hour": window(10, NOW + hours(3))},
               "p1": {"seven_day": window(96, NOW + hours(60)), "five_hour": window(5, NOW + hours(3))},
               "p2": {"seven_day": p2, "five_hour": window(1, NOW + hours(3))},
               "p3": {"seven_day": window(p3, NOW + hours(150)), "five_hour": window(1, NOW + hours(3))}}
        return accounts.rank(ACCTS, lim, accounts.Rules(97, early_percent=95), NOW)

    def early(self, rows: Sequence[Row], light: bool = True, **kw: str) -> MoveChoice | None:
        return accounts.early(rows, "p2", accounts.Line(95, 1, NOW, limit_percent=97, light=light), **kw)

    def test_each_arm_moves_or_waits_by_the_line_the_reset_and_the_cost_of_the_moment(self) -> None:
        table = {  # 場合: (p2 の週の枠, 移す費用の安い時か, 移る先, 種類)
            "選ばない線に達したら、安い時でなくても、すぐ戻るとしても移す": (window(97, NOW + hours(0.5)), False, "main", "limit"),
            "目安に達して戻らなければ、安い時に移す": (window(96, NOW + hours(100)), True, "main", "move"),
            "目安に達しても、安い時でなければ待つ": (window(96, NOW + hours(100)), False, None, "heavy"),
            "目安に達しても、1 時間以内に戻るなら移さない": (window(96, NOW + hours(0.5)), True, None, "soon"),
        }
        for case, (p2, light, to, kind) in table.items():
            with self.subTest(case):
                got = self.early(self.rows(p2), light)
                self.assertEqual((given(got)["to"], given(got)["kind"]), (to, kind), given(got)["why"])
        self.assertIsNone(self.early(self.rows(window(94, NOW + hours(100))), False))   # 目安の手前は移す訳が無い

    def test_the_target_is_the_head_of_the_launch_order_without_held_accounts(self) -> None:
        # 移る先は、立てる時の rank の順から held（目安を越えて戻らない）を除いた頭。ほかが全部目安を越えていれば、選ばない線でも移さない
        for main, p3 in ((50, 20), (96, 20), (96, 96), (10, 10)):
            with self.subTest(main=main, p3=p3):
                rows = self.rows(window(97, NOW + hours(100)), main, p3)
                head = next((r["name"] for r in rows if r["name"] != "p2" and r["eligible"] and r["known"] and not r["held"]), None)
                got = self.early(rows, False)
                self.assertEqual(given(got)["to"], head)
                self.assertEqual(given(got)["kind"], "limit" if head else "none")
                self.assertEqual(accounts.spare(rows, "p2", roomy=accounts.Line(95, 1, NOW)), head)
        self.assertEqual(by(self.rows(window(10, NOW + hours(100))), "p1")["held"], True)   # 立てる時も p1 は後ろ

    def test_a_reservation_without_a_name_takes_the_head_of_the_order_at_the_turn_end(self) -> None:
        rows = self.rows(window(10, NOW + hours(100)))
        self.assertEqual(given(self.early(rows, False, wish=accounts.ANY))["to"], "main")   # 使用率の目安を待たない
        self.assertEqual(given(self.early(rows, False, wish=accounts.ANY, avoid="main"))["to"], "p3")
        self.assertEqual(given(self.early(rows, False, wish=accounts.ANY, avoid="main,p3"))["to"], "p1")   # 目安を越えた先も、ほかが無ければ選ぶ
        got = self.early(rows, False, wish=accounts.ANY, avoid="main,p1,p3")
        self.assertEqual((given(got)["to"], given(got)["kind"]), (None, "bad"))
        self.assertEqual(accounts.spare(rows, "p2"), "main")   # --move の名指さない先（move._spare）も同じ関数


class NamedOnly(unittest.TestCase):
    """名指しのときだけ使うアカウント（設定の named_only）。my_notes のタスク 20261021-031828-b45260 の、NIM（弱いモデルへ読み替わる中継）を
    Anthropic の口が全部上限のときにも自動で選ばない形。"""

    nim = Account("nim", "claude-nim", limits=False, named_only=True)
    accts = (Account("p1", "c1"), Account("cheap", "claude-cheapest", limits=False), nim)

    def rows(self, used: int = 10) -> list[Row]:
        lim: dict[str, Snapshot] = {"p1": {"seven_day": window(used, NOW + 86400 * 3), "five_hour": window(1, NOW + 3600)}}
        return accounts.rank(self.accts, lim, accounts.Rules(95), NOW)

    def test_it_is_never_picked_automatically_even_when_every_other_account_is_over(self) -> None:
        got = self.rows()
        self.assertEqual(names(got), ["p1", "cheap", "nim"])
        self.assertEqual((by(got, "nim")["eligible"], by(got, "nim")["named_ok"]), (False, True))
        self.assertEqual(by(got, "nim")["reason"], accounts.NAMED_ONLY)
        self.assertIsNone(by(got, "nim")["eligible_at"])
        self.assertEqual((by(got, "cheap")["named_only"], by(got, "cheap")["named_ok"]), (False, False))
        # Anthropic の口（p1）が上限で、使用率の枠の無い cheap も無い: nim は選ばれない
        only = accounts.rank(self.accts[:1] + (self.nim,), {"p1": {"seven_day": window(99, NOW + 86400), "five_hour": window(1, NOW + 3600)}}, accounts.Rules(95), NOW)
        self.assertFalse(any(r["eligible"] for r in only))
        self.assertIsNone(given(accounts.early(only, "p1", accounts.Line(90, 1, NOW)))["to"])
        self.assertEqual(accounts.next_look(only, NOW, 600), NOW + 86400)   # nim を待たず、p1 の週の枠の切り替わりまで待つ

    def test_naming_it_from_the_company_shape_or_move_uses_it(self) -> None:
        got, note = accounts.prefer(self.rows(), accounts.Wish("nim", 0, "役 下書き"))
        self.assertEqual((names(got)[0], got[0]["eligible"], note), ("nim", True, None))
        self.assertEqual(names(accounts.named(self.rows(), "nim"))[0], "nim")
        self.assertTrue(accounts.named(self.rows(), "nim")[0]["eligible"])
        self.assertEqual(accounts.named(self.rows(), "cheap")[0], by(self.rows(), "cheap"))   # ふつうのアカウントの行は替えない
        self.assertEqual(given(accounts.early(self.rows(), "p1", accounts.Line(90, 1, NOW), wish="nim"))["to"], "nim")

    def test_named_but_closed_or_busy_it_is_still_not_used(self) -> None:
        shut = Account("nim", "claude-nim", limits=False, named_only=True, hours=given(zone_hours("08:00-09:00 UTC")))
        rows = accounts.rank(self.accts[:2] + (shut,), {}, accounts.Rules(95), NOW)   # NOW は UTC 07:30
        self.assertFalse(by(rows, "nim")["named_ok"])
        self.assertTrue(by(rows, "nim")["shut"])
        self.assertIn("08:00-09:00 UTC", given(by(rows, "nim")["reason"]))   # 時間帯が訳に届く
        got, note = accounts.prefer(rows, accounts.Wish("nim", 0, "役 下書き"))
        self.assertNotEqual(names(got)[0], "nim")
        self.assertIn("08:00-09:00 UTC", given(note))
        got, note = accounts.prefer(self.rows(), accounts.Wish("nim", 1, "役 下書き"))
        self.assertEqual(names(got)[0], "p1")
        self.assertIn("nim", given(note))
        # strict（名指しのときだけ使うアカウントの名指し）なら、ほかのアカウントへ回さず空の並び
        got, note = accounts.prefer(self.rows(), accounts.Wish("nim", 1, "役 下書き", strict=True))
        self.assertEqual(got, [])
        self.assertIn("nim", given(note))
        got, note = accounts.prefer(rows, accounts.Wish("nim", 0, "役 下書き", strict=True))
        self.assertEqual(got, [])
        self.assertIn("08:00-09:00 UTC", given(note))
        got, note = accounts.prefer(self.rows(), accounts.Wish("nim", 1, "役 下書き", max_open=2, strict=True))
        self.assertEqual((names(got)[0], note), ("nim", None))
        self.assertIsNone(given(accounts.early(rows, "p1", accounts.Line(90, 1, NOW), wish="nim"))["to"])

    def test_output_matches_schema(self) -> None:
        self.assertEqual(schemacheck.check({"schema": 1, "accounts": self.rows(), "notes": []}, schemacheck.schema("accounts")), [])


class Overview(unittest.TestCase):
    """--tree と --check に出すアカウントの一覧（accounts.overview）。読み替え先は settings.json の env から読む。"""

    def test_aliases_come_from_the_settings_of_each_account(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            nim, plain = pathlib.Path(d, "nim"), pathlib.Path(d, "plain")
            nim.mkdir()
            plain.mkdir()
            (nim / "settings.json").write_text(json.dumps({"env": {
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.3-flash", "ANTHROPIC_DEFAULT_SONNET_MODEL": "glm-5.3-flash",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": "nemotron-3.5-super-vl", "ANTHROPIC_BASE_URL": "http://127.0.0.1:4011"}}))
            (plain / "settings.json").write_text(json.dumps({"model": "opus"}))
            accts = (Account("p1", "c1", str(plain)), Account("nim", "claude-nim", str(nim), limits=False, named_only=True, max_open=3),
                     Account("gone", "c9", str(pathlib.Path(d, "gone"))))
            got = accounts.overview(accts, {"HOME": d})
            self.assertEqual([x["models"] for x in got],
                             [{"default": "opus"}, {"opus": "glm-5.3-flash", "sonnet": "glm-5.3-flash", "haiku": "nemotron-3.5-super-vl"}, {}])
            lines = accounts.overview_lines(got)
            # 一覧はアカウントごとに 1 行で、名前と読み替え先・同時の数が届く（言い回しは人が読む物なので比べない）
            self.assertEqual(len(lines), 4)
            self.assertEqual([line.split()[0] for line in lines[1:]], ["p1", "nim", "gone"])
            self.assertIn("opus", lines[1])
            for word in ("3", "glm-5.3-flash", "nemotron-3.5-super-vl"):
                self.assertIn(word, lines[2])
            self.assertNotIn("glm-5.3-flash", lines[3])
            self.assertEqual(schemacheck.check({"schema": 1, "companies": [], "accounts": got, "notes": []}, schemacheck.schema("tree")), [])

    def test_unreadable_settings_give_no_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "settings.json").write_text("{not json")
            self.assertEqual(claudex.model_aliases(d, {}), {})
            pathlib.Path(d, "settings.json").write_text(json.dumps({"env": {"ANTHROPIC_MODEL": "", "CLAUDE_CODE_SUBAGENT_MODEL": "x"}}))
            self.assertEqual(claudex.model_aliases(d, {}), {"subagent": "x"})
