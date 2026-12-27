"""使用率の控え（limits.py）。控えの形は ~/.cache/claude-limits/<アカウント名>.json で、
{"five_hour": {used_percentage, resets_at, updated_at}, "seven_day": {...}, "updated_at", "source"?}。
アカウントの数と名前は dispatch の設定から読み、1 つでも 7 つでも同じに動く。API と Keychain は偽物にする。"""

from __future__ import annotations

import ast
import datetime
import json
import pathlib
import shlex
import subprocess
import sys
import tomllib
import typing
import unittest

from .portstubs import swap
from . import DISPATCH
import config
import limits
import limits_probe
import limits_store
import limits_tabbar
from . import scratch
from .typed import given, noted

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from vendor.multi_account_lib.usage import Snapshot, SnapshotWindow

NOW = 1_800_000_000


def win(p: float | None, reset: float | None, at: float = NOW) -> SnapshotWindow:
    return {"used_percentage": p, "resets_at": reset, "updated_at": at}


HEADERS = {"anthropic-ratelimit-unified-5h-utilization": "0.38", "anthropic-ratelimit-unified-5h-reset": "1800003840",
           "anthropic-ratelimit-unified-7d-utilization": "0.32", "Anthropic-Ratelimit-Unified-7d-Reset": "1800187200",
           "anthropic-ratelimit-unified-status": "allowed", "content-type": "application/json"}


class Headers(unittest.TestCase):
    def test_reads_both_windows_as_percent(self) -> None:
        snap = limits_probe.from_headers(HEADERS, NOW)
        self.assertEqual(given(snap)["five_hour"], win(38.0, 1800003840))
        self.assertEqual(given(snap)["seven_day"], win(32.0, 1800187200))
        self.assertEqual(given(snap)["source"], "probe")

    def test_rejected_window_without_its_own_header_is_full(self) -> None:
        snap = limits_probe.from_headers({"anthropic-ratelimit-unified-status": "rejected",
                                    "anthropic-ratelimit-unified-representative-claim": "five_hour",
                                    "anthropic-ratelimit-unified-reset": "1800000900"}, NOW)
        self.assertEqual(given(snap)["five_hour"], win(100, 1800000900))
        self.assertIsNone(given(snap)["seven_day"])

    def test_headers_without_the_five_hour_window_keep_the_week(self) -> None:
        # 2026-11-01 から、いちばん上のサブスクリプションは 5 時間の枠を持たず、応答ヘッダに 5h の値が無い
        week_only = {k: v for k, v in HEADERS.items() if "-5h-" not in k}
        snap = limits_probe.from_headers(week_only, NOW)
        self.assertIsNone(given(snap)["five_hour"])
        self.assertEqual(given(snap)["seven_day"], win(32.0, 1800187200))

    def test_no_ratelimit_headers_is_none(self) -> None:
        self.assertIsNone(limits_probe.from_headers({"content-type": "application/json"}, NOW))


class NeedProbe(unittest.TestCase):
    # 取り直しの決まり: 控えが無い・週の枠が欠けた・切り替わりが過ぎた・古い（5 時間の枠は 60 分、週の枠は 15 分より古い）なら取り直す。
    # 100% の枠がある間は値が動かないので取り直さない。5 時間の枠の無い（null の）控えは週の枠の古さだけで決める
    MIN = 60
    CASES: typing.ClassVar[list[tuple[str, Snapshot | None, bool]]] = [
        # (名前, 控え, 取り直すか)
        ("控えが無い", None, True),
        ("週の枠が欠けた", {"five_hour": win(1, NOW + 60), "seven_day": None}, True),
        ("5 時間の枠の切り替わりが過ぎた", {"five_hour": win(1, NOW - 1), "seven_day": win(1, NOW + 60)}, True),
        ("どちらも新しい", {"five_hour": win(1, NOW + 60), "seven_day": win(1, NOW + 60)}, False),
        ("どちらも 20 分前", {"five_hour": win(1, NOW + 9999, NOW - 20 * MIN), "seven_day": win(1, NOW + 9999, NOW - 20 * MIN)},
         True),
        ("5 時間の枠だけ 20 分前（週の枠より遅く取り直す）",
         {"five_hour": win(1, NOW + 9999, NOW - 20 * MIN), "seven_day": win(1, NOW + 9999)}, False),
        ("5 時間の枠がちょうど 60 分前", {"five_hour": win(1, NOW + 9999, NOW - 60 * MIN), "seven_day": win(1, NOW + 9999)}, False),
        ("5 時間の枠だけ 60 分より古い", {"five_hour": win(1, NOW + 9999, NOW - 60 * MIN - 1), "seven_day": win(1, NOW + 9999)},
         True),
        ("週の枠がちょうど 15 分前", {"five_hour": win(1, NOW + 9999), "seven_day": win(1, NOW + 9999, NOW - 15 * MIN)}, False),
        ("週の枠だけ 15 分より古い", {"five_hour": win(1, NOW + 9999), "seven_day": win(1, NOW + 9999, NOW - 15 * MIN - 1)}, True),
        ("5 時間の枠の無い控えで週の枠が 1 分前", {"five_hour": None, "seven_day": win(28, NOW + 9999, NOW - 60)}, False),
        ("5 時間の枠の無い控えで週の枠が 20 分前", {"five_hour": None, "seven_day": win(28, NOW + 9999, NOW - 20 * MIN)}, True),
        ("5 時間の枠の無い控えで週の切り替わりが過ぎた", {"five_hour": None, "seven_day": win(28, NOW - 1, NOW - 60)}, True),
        ("5 時間の枠の無い控えで週の枠が 100% のまま古い", {"five_hour": None, "seven_day": win(100, NOW + 600, NOW - 9999)}, False),
        ("5 時間の枠が 100% のまま古い", {"five_hour": win(100, NOW + 600, NOW - 9999), "seven_day": win(50, NOW + 9999, NOW - 9999)},
         False),
    ]

    def test_cases_from_the_table(self) -> None:
        for name, snap, want in self.CASES:
            with self.subTest(name):
                self.assertIs(limits_probe.need_probe(snap, NOW), want)


class Render(unittest.TestCase):
    def test_one_line_per_account(self) -> None:
        snap: Snapshot = {"five_hour": win(38.2, NOW + 3840), "seven_day": win(32, NOW + 187200)}
        self.assertEqual(limits.render("p1", snap, NOW), "p1 5h 38% 1h4m  7d 32% 2d4h")

    def test_high_usage_is_marked_and_passed_reset_reads_zero(self) -> None:
        snap: Snapshot = {"five_hour": win(85, NOW - 5), "seven_day": win(91, NOW + 120)}
        self.assertEqual(limits.render("a", snap, NOW), "a 5h 0%  7d 91%! 2m")

    def test_week_only_snapshot_shows_the_week_alone(self) -> None:
        snap: Snapshot = {"five_hour": None, "seven_day": win(28, NOW + 187200), "source": "probe"}
        self.assertEqual(limits.render("p2", snap, NOW), "p2 7d 28% 2d4h")
        self.assertFalse(limits.stale(snap, NOW))
        old: Snapshot = {"five_hour": None, "seven_day": win(28, NOW + 187200, NOW - (limits.TRUST_HOURS + 1) * 3600)}
        self.assertTrue(limits.stale(old, NOW))
        self.assertEqual(limits.render("p2", old, NOW), "p2 7d 28% 2d4h  古い")

    def test_an_account_without_values_is_still_named(self) -> None:
        # 空を出すと、herdr がその行を消し、アカウントが黙って抜けて見える
        snaps: tuple[Snapshot | None, ...] = (None, {}, {"five_hour": None, "seven_day": None}, {"seven_day": {"used_percentage": None, "updated_at": NOW}})
        for snap in snaps:
            with self.subTest(snap=snap):
                self.assertEqual(limits.render("a", snap, NOW), "a 値なし")
        old: Snapshot = {"seven_day": {"used_percentage": None, "updated_at": NOW - (limits.TRUST_HOURS + 1) * 3600}}
        self.assertEqual(limits.render("a", old, NOW, {"at": NOW, "reason": "x"}), "a 値なし  古い  取り直し失敗")


class Record(unittest.TestCase):
    def test_five_hour_takes_the_newer_or_higher_value(self) -> None:
        old: Snapshot = {"five_hour": win(10, NOW + 100, NOW - 50), "seven_day": win(30, NOW + 999, NOW - 50)}
        got = limits.merge_statusline(old, {"five_hour": {"used_percentage": 12, "resets_at": NOW + 100}}, NOW)
        self.assertEqual(given(got)["five_hour"], win(12, NOW + 100))
        self.assertEqual(given(got)["seven_day"], old["seven_day"])

    def test_a_window_without_a_measured_percentage_never_replaces_a_measured_one(self) -> None:
        # 使用率の無い枠は測った値が無い: 切り替わりの時刻が同じでも先でも、控えに在る値を消さず、落ちない。使用率が数で無いときも同じ
        old: Snapshot = {"five_hour": win(10, NOW + 100, NOW - 50), "seven_day": win(30, NOW + 999, NOW - 50)}
        for used in (None, "12"):
            for later in (0, 5000):
                with self.subTest(used=used, later=later):
                    new = {k: {"used_percentage": used, "resets_at": at + later} for k, at in (("five_hour", NOW + 100), ("seven_day", NOW + 999))}
                    self.assertIsNone(limits.merge_statusline(old, typing.cast("Snapshot", new), NOW))

    def test_a_measured_five_hour_window_replaces_a_kept_one_without_a_percentage(self) -> None:
        old: Snapshot = {"five_hour": win(None, NOW + 100, NOW - 50), "seven_day": win(30, NOW + 999, NOW - 50)}
        got = limits.merge_statusline(old, {"five_hour": {"used_percentage": 0, "resets_at": NOW + 100}}, NOW)
        self.assertEqual(given(got)["five_hour"], win(0, NOW + 100))
        self.assertIsNone(limits.merge_statusline(old, {"five_hour": {"used_percentage": None, "resets_at": NOW + 100}}, NOW))

    def test_a_measured_seven_day_window_replaces_a_kept_one_without_a_percentage(self) -> None:
        old: Snapshot = {"five_hour": None, "seven_day": win(None, NOW + 999, NOW - 50)}
        got = limits.merge_statusline(old, {"seven_day": {"used_percentage": 5, "resets_at": NOW + 999}}, NOW)
        self.assertEqual(given(got)["seven_day"], win(5, NOW + 999))

    def test_seven_day_is_written_only_when_its_window_moves_or_is_missing(self) -> None:
        old: Snapshot = {"five_hour": None, "seven_day": win(30, NOW + 999, NOW - 50)}
        same = limits.merge_statusline(old, {"seven_day": {"used_percentage": 62, "resets_at": NOW + 999}}, NOW)
        self.assertIsNone(same)  # 7d を大きさで採らない（放置ペインの古い高い値が今の値を潰すため）。変わらなければ書かない
        moved = limits.merge_statusline(old, {"seven_day": {"used_percentage": 2, "resets_at": NOW + 5000}}, NOW)
        self.assertEqual(given(moved)["seven_day"], win(2, NOW + 5000))
        first = limits.merge_statusline(None, {"seven_day": {"used_percentage": 5, "resets_at": NOW + 5000}}, NOW)
        self.assertEqual(given(first)["seven_day"], win(5, NOW + 5000))

    def test_statusline_without_the_five_hour_window_keeps_it_null(self) -> None:
        old: Snapshot = {"five_hour": None, "seven_day": win(30, NOW + 999, NOW - 50), "source": "probe"}
        moved = limits.merge_statusline(old, {"five_hour": None, "seven_day": {"used_percentage": 2, "resets_at": NOW + 5000}}, NOW)
        self.assertIsNone(given(moved)["five_hour"])
        self.assertEqual(given(moved)["seven_day"], win(2, NOW + 5000))

    def test_name_follows_the_account_whose_folder_runs_the_statusline(self) -> None:
        accts = (config.Account("main", "claude", None), config.Account("w7", "claude-w7", "/h/.claude-w7"))
        self.assertEqual(limits.account_for(accts, {"CLAUDE_CONFIG_DIR": "/h/.claude-w7", "HOME": "/h"}), "w7")
        self.assertEqual(limits.account_for(accts, {"HOME": "/h"}), "main")
        self.assertIsNone(limits.account_for(accts, {"CLAUDE_CONFIG_DIR": "/h/.claude-x", "HOME": "/h"}))


def accounts(n: int) -> tuple[config.Account, ...]:
    return tuple(config.Account(f"a{i}", f"claude-a{i}", f"/h/.claude-a{i}") for i in range(n))


class ProbeAll(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = pathlib.Path(scratch())

    def run_probe(self, accts: Iterable[config.Account], fetch: Callable[[str], Mapping[str, str]] | None = None,
                  token: limits_probe.FindToken | None = None) -> list[str]:
        asked: list[str] = []

        def fake_fetch(tok: str) -> Mapping[str, str]:
            asked.append(tok)
            return HEADERS if fetch is None else fetch(tok)
        limits_probe.probe_all(accts, str(self.dir), NOW,
                               limits_probe.Asker({"HOME": "/h"}, token=token or (lambda user_config, explicit: (f"tok-{explicit or user_config}", "keychain")), ask=fake_fetch))
        return asked

    def test_every_account_is_probed_and_written_for_one_or_seven(self) -> None:
        for n in (1, 7):
            with self.subTest(accounts=n):
                self.dir = pathlib.Path(scratch())
                asked = self.run_probe(accounts(n))
                self.assertEqual(len(asked), n)
                for i in range(n):
                    snap = json.loads((self.dir / f"a{i}.json").read_text())
                    self.assertEqual(snap["five_hour"]["used_percentage"], 38.0)

    def test_keychain_service_comes_from_the_config_or_the_shared_rule(self) -> None:
        accts = (config.Account("a", "c", "/h/.claude-a", "my-item"), config.Account("b", "c", "/h/.claude-b"))
        asked = self.run_probe(accts)
        # 鍵を探す口（libs/claude-auth/claude_auth.py の account_token）には、設定のフォルダと項目の名前の上書きをそのまま渡す
        self.assertEqual(asked, ["tok-my-item", "tok-/h/.claude-b"])

    def test_token_file_is_read_first_and_falls_back_to_the_shared_rule(self) -> None:
        # WSL では setup-token の鍵をファイルに置き、シェルの関数が CLAUDE_CODE_OAUTH_TOKEN に入れて起動する（Keychain が無い）。
        # 設定の token_file を最初に読み、無い・形の違うときだけ共通の決まり（account_token）で探す（タスク番号 3c1edc）
        good, bad = self.dir / "tok-a", self.dir / "tok-b"
        good.write_text("sk-ant-oat01-file\n", encoding="utf-8")
        bad.write_text("not-a-token", encoding="utf-8")
        accts = (config.Account("a", "c", "/h/.claude-a", token_file=str(good)),
                 config.Account("b", "c", "/h/.claude-b", token_file=str(bad)),
                 config.Account("c", "c", "/h/.claude-c", token_file=str(self.dir / "none")))
        self.assertEqual(self.run_probe(accts), ["sk-ant-oat01-file", "tok-/h/.claude-b", "tok-/h/.claude-c"])

    def test_token_file_misses_are_named_in_the_failure_without_the_value(self) -> None:
        bad = self.dir / "tok-b"
        bad.write_text("sk-ant-wrong-secret", encoding="utf-8")
        accts = (config.Account("b", "c", "/h/.claude-b", token_file=str(bad)),
                 config.Account("c", "c", "/h/.claude-c", token_file=str(self.dir / "none")))
        self.assertEqual(self.run_probe(accts, token=lambda user_config, explicit: (None, "見つからない: x")), [])
        log = (self.dir / "probe.log").read_text(encoding="utf-8")
        self.assertIn(f"{bad}:token-file-malformed、見つからない: x", log)
        self.assertIn(f"{self.dir / 'none'}:token-file-miss、見つからない: x", log)
        self.assertNotIn("wrong-secret", log)

    def test_account_without_usage_window_is_not_probed(self) -> None:
        accts = accounts(1) + (config.Account("local", "claude-ollama", None, None, False),)
        self.assertEqual(len(self.run_probe(accts)), 1)
        self.assertFalse((self.dir / "local.json").exists())

    def test_force_asks_even_for_fresh_accounts(self) -> None:
        # dispatch が始める前と /catchup の後に、今の値を取るために使う。古さと、試み直しの待ちを見ない
        fresh = {"five_hour": win(5, NOW + 3600), "seven_day": win(40, NOW + 86400)}
        (self.dir / "a0.json").write_text(json.dumps(fresh), encoding="utf-8")
        (self.dir / ".probe-a0").write_text(str(NOW), encoding="utf-8")
        asked: list[str] = []
        limits_probe.probe_all(accounts(1), self.dir, NOW,
                               limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: noted(asked, tok, HEADERS)),
                               limits_probe.Scope(force=True))
        self.assertEqual(asked, ["tok"])

    def test_network_failure_is_logged(self) -> None:
        def down(tok: str) -> typing.NoReturn:
            raise OSError("接続できない")
        self.assertEqual(len(self.run_probe(accounts(1), fetch=down)), 1)
        self.assertIn("接続できない", (self.dir / "probe.log").read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "a0.json").exists())

    def test_results_say_what_happened_to_each_account(self) -> None:
        # accounts.py --pick が、取り直しを通っていない答えを呼び手に知らせるのに使う（タスク 27f431）
        (self.dir / "a0.json").write_text(json.dumps({"five_hour": win(1, NOW + 60), "seven_day": win(1, NOW + 60)}))

        def down(tok: str) -> typing.NoReturn:
            raise OSError("10 秒待っても応答が無い")
        got = limits_probe.probe_all(accounts(2) + (config.Account("local", "c", None, None, False),), self.dir, NOW,
                                     limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=down))
        self.assertEqual(got["a0"], {"result": "fresh", "reason": None})
        self.assertEqual(got["a1"]["result"], "failed")
        self.assertIn("10 秒待っても応答が無い", given(got["a1"]["reason"]))
        self.assertNotIn("local", got)   # 使用率の枠の無いアカウントは載せない
        # 待ちの間に投げ直さなかったアカウントも、前の失敗の訳を添えて failed にする（黙って古い控えで選ばせない）
        again = limits_probe.probe_all(accounts(2), self.dir, NOW + 60,
                                       limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: HEADERS))
        self.assertEqual(again["a1"]["result"], "failed")
        self.assertIn("投げ直さない", given(again["a1"]["reason"]))
        self.assertIn("10 秒待っても応答が無い", given(again["a1"]["reason"]))
        ok = limits_probe.probe_all(accounts(2), self.dir, NOW + limits_probe.PROBE_RETRY_MIN * 60 + 1,
                                    limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: HEADERS))
        self.assertEqual(ok["a1"], {"result": "ok", "reason": None})

    def test_budget_stops_asking_the_rest_without_recording_a_failure(self) -> None:
        ticks = iter([0, 0, 31, 31])
        asked: list[str] = []
        got = limits_probe.probe_all(accounts(3), self.dir, NOW,
                                     limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: noted(asked, tok, HEADERS)),
                                     limits_probe.Scope(budget=30, clock=lambda: next(ticks)))
        self.assertEqual(len(asked), 1)
        self.assertEqual(got["a0"]["result"], "ok")
        self.assertEqual([got[n]["result"] for n in ("a1", "a2")], ["over_budget", "over_budget"])
        self.assertIsNone(limits_store.failure(self.dir, "a1"))   # 投げていないので、失敗の待ちに入れない

    def test_fetch_gives_up_after_the_wait_even_if_the_request_hangs(self) -> None:
        # urlopen の待ちの上限が効かない所（名前の引きなど）で止まっても、wait 秒で OSError にする（タスク 27f431）
        import threading
        gate = threading.Event()

        def hanging(tok: str, wait: float) -> dict[str, str]:
            gate.wait(5)
            return {}
        with swap(limits_probe, "_fetch", limits_probe._fetch)(hanging):
            with self.assertRaises(OSError) as e:
                limits_probe.fetch("tok", wait=0.05)
        gate.set()
        self.assertIn("応答が無い", str(e.exception))
        with swap(limits_probe, "_fetch", limits_probe._fetch)(lambda tok, wait: {"a": "b"}):
            self.assertEqual(limits_probe.fetch("tok", wait=1), {"a": "b"})

    def test_shared_keychain_override_does_not_apply_to_every_account(self) -> None:
        # CLAUDE_KEYCHAIN_SERVICE はシェル全体に効く上書きで、残すと全アカウントが同じ鍵（同じ使用率）になる。
        # 既定の鍵の探し方（probe_all が account_token に渡す環境）からは外す。アカウントごとの名前は keychain_service で書く
        env = limits_probe.probe_env({"HOME": "/h", "CLAUDE_KEYCHAIN_SERVICE": "one-item"})
        self.assertEqual(env, {"HOME": "/h"})

    def test_http_level_failure_is_logged_and_the_next_account_still_probed(self) -> None:
        import http.client
        asked: list[str] = []

        def flaky(tok: str) -> Mapping[str, str]:
            asked.append(tok)
            if len(asked) == 1:
                raise http.client.IncompleteRead(b"")
            return HEADERS
        self.run_probe(accounts(2), fetch=flaky)
        self.assertEqual(len(asked), 2)
        self.assertIn("a0", (self.dir / "probe.log").read_text(encoding="utf-8"))
        self.assertTrue((self.dir / "a1.json").is_file())

    def test_fresh_account_is_skipped_and_failure_is_logged_and_waits(self) -> None:
        (self.dir / "a0.json").write_text(json.dumps({"five_hour": win(1, NOW + 60), "seven_day": win(1, NOW + 60)}))
        asked = self.run_probe(accounts(2), token=lambda user_config, explicit: (None, "keychain-miss"))
        self.assertEqual(asked, [])
        self.assertIn("a1", (self.dir / "probe.log").read_text(encoding="utf-8"))
        self.assertIn("keychain-miss", (self.dir / "probe.log").read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "a1.json").exists())
        # 失敗の後は、待ちの間は投げ直さない
        again = self.run_probe(accounts(2))
        self.assertEqual(again, [])


class Plan(unittest.TestCase):
    def setUp(self) -> None:
        self.home = pathlib.Path(scratch())

    def record(self, rel: str, data: object) -> None:
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_tier_comes_from_the_login_record_of_each_folder(self) -> None:
        # フォルダを書かないアカウントは ~/.claude.json、書くアカウントは <フォルダ>/.claude.json を読む。
        # 会話の CLAUDE_CONFIG_DIR（ほかのアカウントのフォルダ）は、フォルダを書かないアカウントの記録の場所に使わない
        self.record(".claude.json", {"oauthAccount": {"organizationRateLimitTier": "default_claude_max_20x",
                                                      "organizationType": "claude_max", "profileFetchedAt": NOW * 1000}})
        self.record(".claude-w7/.claude.json", {"oauthAccount": {"organizationRateLimitTier": "default_claude_max_5x"}})
        env = {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.home / ".claude-w7")}
        main = limits.plan_of(config.Account("main", "claude", None), env)
        self.assertEqual((main["tier"], main["type"]), ("default_claude_max_20x", "claude_max"))
        when = datetime.datetime.fromtimestamp(NOW).astimezone().isoformat(timespec="seconds")
        self.assertEqual(main["fetched_at"], when)
        self.assertEqual(limits.render_plan(main), f"main default_claude_max_20x（claude_max） {when} 時点")
        w7 = limits.plan_of(config.Account("w7", "claude-w7", str(self.home / ".claude-w7")), env)
        self.assertEqual((w7["tier"], w7["type"], w7["fetched_at"]), ("default_claude_max_5x", None, None))
        self.assertEqual(limits.render_plan(w7), "w7 default_claude_max_5x")

    def test_broken_records_say_unknown_instead_of_failing(self) -> None:
        acct = config.Account("w7", "claude-w7", str(self.home / ".claude-w7"))
        for broken in ('{"oauthAccount": "x"}', "[1]", "{", '{"oauthAccount": {"organizationRateLimitTier": ""}}',
                       '{"oauthAccount": {"organizationRateLimitTier": 5}}'):
            with self.subTest(record=broken):
                (self.home / ".claude-w7").mkdir(exist_ok=True)
                (self.home / ".claude-w7/.claude.json").write_text(broken, encoding="utf-8")
                got = limits.plan_of(acct, {"HOME": str(self.home)})
                self.assertIsNone(got["tier"])
                self.assertTrue(got["reason"])
        for at in (10 ** 30, "x", True):
            with self.subTest(fetched=at):
                self.record(".claude-w7/.claude.json", {"oauthAccount": {"organizationRateLimitTier": "t", "profileFetchedAt": at}})
                got = limits.plan_of(acct, {"HOME": str(self.home)})
                self.assertEqual((got["tier"], got["fetched_at"]), ("t", None))

    def test_account_without_login_record_says_why_and_how(self) -> None:
        # setup-token だけで入るアカウントは oauthAccount を持たない。分からないと出し、ログインの手を添える
        self.record(".claude-p2/.claude.json", {"projects": {}})
        p2 = limits.plan_of(config.Account("p2", "claude-p2", str(self.home / ".claude-p2")), {"HOME": str(self.home)})
        self.assertIsNone(p2["tier"])
        line = limits.render_plan(p2)
        self.assertTrue(line.startswith("p2 分からない: "))
        self.assertIn("setup-token", line)
        self.assertIn(f"CLAUDE_CONFIG_DIR={self.home / '.claude-p2'} claude auth login", line)
        missing = limits.plan_of(config.Account("p9", "claude-p9", str(self.home / ".claude-p9")), {"HOME": str(self.home)})
        self.assertIsNone(missing["tier"])
        self.assertTrue(missing["reason"])

    def test_told_plan_fills_in_only_when_the_record_has_none(self) -> None:
        # 持ち主が教えたプラン（設定の plan）は、記録が読めないときだけ使い、記録から引いた値と分けて出す
        p2 = config.Account("p2", "claude-p2", str(self.home / ".claude-p2"), plan="default_claude_max_20x")
        self.record(".claude-p2/.claude.json", {"projects": {}})
        got = limits.plan_of(p2, {"HOME": str(self.home)})
        self.assertEqual((got["tier"], got["source"], got["told"], got["reason"]),
                         ("default_claude_max_20x", "told", "default_claude_max_20x", None))
        self.assertIn("設定の plan に書いた値", limits.render_plan(got))
        # 後でログインして記録が書かれたら、記録の値を採る。食い違えば添える
        self.record(".claude-p2/.claude.json", {"oauthAccount": {"organizationRateLimitTier": "default_claude_max_5x"}})
        got = limits.plan_of(p2, {"HOME": str(self.home)})
        self.assertEqual((got["tier"], got["source"]), ("default_claude_max_5x", "record"))
        self.assertIn("設定の plan の default_claude_max_20x と違う", limits.render_plan(got))
        self.record(".claude-p2/.claude.json", {"oauthAccount": {"organizationRateLimitTier": "default_claude_max_20x"}})
        self.assertEqual(limits.render_plan(limits.plan_of(p2, {"HOME": str(self.home)})), "p2 default_claude_max_20x")

    def test_account_without_usage_window_has_no_tier(self) -> None:
        p = limits.plan_of(config.Account("ollama", "claude-ollama", None, None, False), {"HOME": str(self.home)})
        self.assertIsNone(p["tier"])
        self.assertIn("limits = false", given(p["reason"]))

    def test_plan_lists_every_account_and_json_is_machine_readable(self) -> None:
        self.record(".claude-a0/.claude.json", {"oauthAccount": {"organizationRateLimitTier": "default_claude_max_20x"}})
        snapshot = self.home / "accounts.json"
        limits_store.write_snapshot(snapshot, tuple(config.Account(f"a{i}", f"claude-a{i}", str(self.home / f".claude-a{i}"))
                                              for i in range(2)) + (config.Account("a2", "claude-a2", None, plan="told_tier"),),
                              str(self.home))
        def run(*extra: str) -> str:
            out = subprocess.run([sys.executable, str(DISPATCH / "limits.py"), "--accounts", str(snapshot), "plan", *extra],
                                 capture_output=True, text=True, encoding="utf-8", env={"HOME": str(self.home)})
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout
        got = json.loads(run("--json"))
        self.assertEqual([(p["name"], p["tier"], p["source"]) for p in got],
                         [("a0", "default_claude_max_20x", "record"), ("a1", None, None), ("a2", "told_tier", "told")])
        lines = run().splitlines()
        self.assertEqual(lines[0], "a0 default_claude_max_20x")
        self.assertTrue(lines[1].startswith("a1 分からない: "))
        self.assertIn("設定の plan に書いた値", lines[2])


class HerdrConfig(unittest.TestCase):
    def test_one_entry_per_account_plus_one_probe(self) -> None:
        for n in (1, 7):
            with self.subTest(accounts=n):
                lines = limits_tabbar.herdr_entries(accounts(n), "/p/limits.py", "/l/accounts.json")
                self.assertEqual(len(lines), n + 1)
                self.assertIn("show a0", lines[0])
                self.assertIn("--accounts /l/accounts.json", lines[0])
                self.assertIn("probe", lines[-1])

    def test_a_slow_machine_does_not_drop_a_line(self) -> None:
        # herdr は打ち切った行を消し、走っている間は前の値を出し続ける。打ち切りが短いと、重いときにアカウントが消える（2026-12-23）
        for line in limits_tabbar.herdr_entries(accounts(2), "/p/limits.py", "/l/accounts.json"):
            got = tomllib.loads("x = [" + line + "]")["x"][0]
            self.assertGreaterEqual(got["timeout_seconds"], 2 * 30)   # 測った遅れ（5 秒を超える）より十分に長い

    def test_account_without_usage_window_gets_no_entry(self) -> None:
        accts = accounts(2) + (config.Account("local", "claude-ollama", None, None, False),)
        lines = limits_tabbar.herdr_entries(accts, "/p/limits.py", "/l/accounts.json")
        self.assertEqual(len(lines), 3)
        self.assertNotIn("local", "\n".join(lines))

    def test_lines_pick_python_like_the_hooks_and_do_not_read_the_toml(self) -> None:
        # herdr がタブバーのコマンドに渡す PATH は、ログインのシェルの PATH と違う（macOS では OS に付いてくる 3.9 が先に来た）。
        # Python はフックと同じ hooks/run-python.sh で選ぶ（Windows の Store へ誘う代わりの物を飛ばす）。タブバーから呼ぶ道は
        # TOML（tomllib は 3.11 から）を読まず、herdr-config が書いた JSON の写しを読むので、下限は 3.9
        for line in limits_tabbar.herdr_entries(accounts(2), "/p/limits.py", "/l/accounts.json"):
            self.assertIn(f"bash {limits_tabbar.PICKER.as_posix()} --min 3.9 /p/limits.py", line)   # Windows でも / 区切り
            self.assertNotIn("command -v python3", line)
            self.assertIn("--accounts /l/accounts.json", line)
            self.assertNotIn("--config", line)

    def test_lines_stay_valid_toml_when_paths_have_backslashes(self) -> None:
        # Windows のパスは \ を含む。TOML の "…" の中では \ がエスケープの始まりなので、そのまま埋めると herdr が設定を読めない
        script, snap = r"D:\a\p\limits.py", r"C:\Users\me\lim\accounts.json"
        for line in limits_tabbar.herdr_entries(accounts(1), script, snap):
            command = tomllib.loads("x = [" + line + "]")["x"][0]["command"]
            # Windows ではパスを / 区切りに直して書く（\ が残るのは、\ を区切りと読まない OS で走らせたときだけ）
            posix = [shlex.quote(pathlib.PurePath(x).as_posix()) for x in (script, snap)]
            self.assertIn(f"{posix[0]} --accounts {posix[1]}", command)

    def test_snapshot_round_trips_what_show_probe_and_record_need(self) -> None:
        accts = (config.Account("main", "claude"),
                 config.Account("p1", "claude-p1", "~/.claude-p1", "kc-p1"),
                 config.Account("local", "claude-ollama", None, None, False),
                 config.Account("wsl", "claude-wsl", token_file="/h/.config/claude-tokens/wsl"))
        d = pathlib.Path(scratch())
        path = d / "accounts.json"
        limits_store.write_snapshot(path, accts, "/l")
        got, limits_dir = limits_store.read_snapshot(path)
        self.assertEqual(limits_dir, "/l")
        self.assertEqual([(a.name, a.config_dir, a.keychain_service, a.limits) for a in got],
                         [("main", None, None, True), ("p1", "~/.claude-p1", "kc-p1", True), ("local", None, None, False),
                          ("wsl", None, None, True)])
        self.assertEqual([a.token_file for a in got], [None, None, None, "/h/.config/claude-tokens/wsl"])

    def test_herdr_config_writes_the_snapshot_next_to_the_records(self) -> None:
        d = pathlib.Path(scratch())
        toml = d / "dispatch.toml"
        toml.write_text(f'limits_dir = \'{d / "lim"}\'\naccounts = [{{ name = "p1", command = "claude-p1", config_dir = "/h/.claude-p1" }}]\n'
                        f'[[repos]]\nrepo = "o/r"\nsource = \'{d}\'\nsecond_prompt_file = \'{toml}\'\n', encoding="utf-8")
        out = subprocess.run([sys.executable, str(DISPATCH / "limits.py"), "--config", str(toml), "herdr-config"],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = d / "lim" / "accounts.json"
        self.assertEqual([a.name for a in limits_store.read_snapshot(snap)[0]], ["p1"])
        command = tomllib.loads(out.stdout)["tab_bar_right"][0]["command"]
        self.assertIn(f"--accounts {shlex.quote(snap.as_posix())}", command)   # bash が読むので / 区切り

    def test_show_and_probe_run_where_tomllib_is_missing(self) -> None:
        d = pathlib.Path(scratch())
        limits_store.write_snapshot(d / "accounts.json", accounts(1), str(d))
        fresh = {"five_hour": win(5, NOW + 3600, NOW), "seven_day": win(40, NOW + 86400, NOW)}
        (d / "a0.json").write_text(json.dumps(fresh), encoding="utf-8")
        code = ("import sys, time; sys.modules['tomllib'] = None; time.time = lambda: %d\n"
                "sys.path.insert(0, %r); import limits\n"
                "assert limits.main(['--accounts', %r, 'show', 'a0']) == 0\n"
                "assert limits.main(['--accounts', %r, 'probe']) == 0\n"
                "assert 'config' not in sys.modules") % (NOW, str(DISPATCH), str(d / "accounts.json"), str(d / "accounts.json"))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("a0 5h 5%"), out.stdout)

    def test_tab_bar_path_reads_as_python_3_9(self) -> None:
        # macOS に付いてくる python3 は 3.9。タブバーから呼ぶファイルは、その文法で読めること
        lib = sorted(str(p.relative_to(DISPATCH)) for p in (DISPATCH / "vendor" / "multi_account_lib").glob("*.py"))
        self.assertTrue(lib, "vendor/multi_account_lib/ の .py が 1 つも無い（検査が空振りしている）")
        for rel in ("limits.py", "limits_entry.py", "limits_probe.py", "limits_store.py", "limits_tabbar.py", "vendor/claude_auth.py", *lib):
            with self.subTest(file=rel):
                ast.parse((DISPATCH / rel).read_text(encoding="utf-8"), feature_version=(3, 9))

    def test_more_than_herdr_allows_is_refused(self) -> None:
        # herdr の tab_bar_right は 16 個まで。アカウントの表示と取り直しの 1 個で 15 アカウントまで
        self.assertEqual(len(limits_tabbar.herdr_entries(accounts(15), "/p/limits.py", "/l/accounts.json")), 16)
        with self.assertRaises(ValueError):
            limits_tabbar.herdr_entries(accounts(16), "/p/limits.py", "/l/accounts.json")


if __name__ == "__main__":
    unittest.main()


class Breakage(unittest.TestCase):
    """壊れても知らせが来ない所（docs/standards/breakage-detection.md）: 古い控え・取り直しの失敗・応答の形の変わり・入口のずれ。"""

    def setUp(self) -> None:
        self.dir = pathlib.Path(scratch())

    def test_statusline_merge_keeps_the_unknown_values_seen_by_probe(self) -> None:
        old = typing.cast("Snapshot", {"five_hour": {"used_percentage": 1, "resets_at": NOW + 100}, "unknown": {"5h-status=x": 1}})
        got = limits.merge_statusline(old, {"five_hour": {"used_percentage": 12, "resets_at": NOW + 100}}, NOW)
        self.assertEqual(given(got)["unknown"], {"5h-status=x": 1})

    def test_the_real_response_headers_still_read_as_both_windows(self) -> None:
        # 2026-10-19 に 1 つのアカウントで 1 回だけ問い合わせて採った本物のヘッダ（tests/samples）。形が変われば、ここで落ちる
        sample = json.loads((pathlib.Path(__file__).parent / "samples" / "ratelimit-headers.json").read_text(encoding="utf-8"))
        snap = limits_probe.from_headers(sample, NOW)
        self.assertEqual(given(snap)["five_hour"], win(49.0, 1792373400))
        self.assertEqual(given(snap)["seven_day"], win(91.0, 1792382400))
        self.assertNotIn("unknown", given(snap))   # 本物に出る状態の値は全部 KNOWN_STATUS にある

    def test_unknown_status_values_are_counted_and_shown(self) -> None:
        snap = limits_probe.from_headers({**HEADERS, "anthropic-ratelimit-unified-7d-status": "throttled"}, NOW)
        self.assertEqual(given(snap)["unknown"], ["7d-status=throttled"])
        (self.dir / "a0.json").write_text(json.dumps(snap), encoding="utf-8")
        self.assertTrue(any("throttled" in n for n in limits.problems(accounts(1), self.dir, NOW)))

    def test_old_snapshots_are_stale_unless_a_window_is_full(self) -> None:
        old = NOW - (limits.TRUST_HOURS * 3600 + 1)
        self.assertTrue(limits.stale({"five_hour": win(5, NOW + 60, old), "seven_day": win(5, NOW + 60)}, NOW))
        self.assertFalse(limits.stale({"five_hour": win(5, NOW + 60), "seven_day": win(5, NOW + 60)}, NOW))
        # 100% の間は取り直さないので、古くても当てになる
        self.assertFalse(limits.stale({"five_hour": win(100, NOW + 60, old), "seven_day": win(5, NOW + 60, old)}, NOW))
        self.assertFalse(limits.stale(None, NOW))

    def test_expiry_notes_look_at_the_item_the_probe_reads_first(self) -> None:
        seen: list[str] = []

        def note(service: str) -> str | None:
            seen.append(service)
            return "切れる見込み" if service == "mine" else None
        accts = accounts(2) + (config.Account("ollama", "claude-o", "/h/.claude-o", limits=False),
                               config.Account("own", "claude", None, keychain_service="mine"),
                               config.Account("home", "claude", None))
        env = {"HOME": "/h", "CLAUDE_KEYCHAIN_SERVICE": "shared"}
        self.assertEqual(limits.expiry_notes(accts, env, "darwin", note), ["アカウント own: 切れる見込み"])
        # シェル全体の上書きは外し（全アカウントが同じ項目になる）、使用率の枠の無いアカウントは見ない
        self.assertEqual(seen, ["claude-code-oauth-a0", "claude-code-oauth-a1", "mine", "claude-code-oauth-default"])
        self.assertEqual(limits.expiry_notes(accts, env, "linux", note), [])

    def test_failed_probe_leaves_a_record_that_tree_and_the_tab_bar_show_until_it_works(self) -> None:
        down = {"content-type": "application/json", limits_probe.STATUS: "404", limits_probe.ERROR: "model not found"}
        limits_probe.probe_all(accounts(1), self.dir, NOW, limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: down))
        fail = limits_store.failure(self.dir, "a0")
        self.assertIn("HTTP 404", given(fail)["reason"])
        self.assertIn("model not found", given(fail)["reason"])
        self.assertFalse((self.dir / ".probe-a0").exists())   # 取れたようには見せない
        self.assertTrue(any("失敗" in n for n in limits.problems(accounts(1), self.dir, NOW)))
        self.assertIn("取り直し失敗", limits.render("a0", None, NOW, fail))
        # 待ちの間は投げ直さず、待ちの後に取れたら失敗の控えを消す
        asked: list[str] = []
        limits_probe.probe_all(accounts(1), self.dir, NOW + 60,
                               limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: noted(asked, tok, HEADERS)))
        self.assertEqual(asked, [])
        later = NOW + limits_probe.PROBE_RETRY_MIN * 60 + 1
        limits_probe.probe_all(accounts(1), self.dir, later,
                               limits_probe.Asker({}, token=lambda c, e: ("tok", "x"), ask=lambda tok: HEADERS))
        self.assertIsNone(limits_store.failure(self.dir, "a0"))
        self.assertTrue((self.dir / ".probe-a0").exists())

    def test_copied_entry_is_found_when_it_drifts_from_this_version(self) -> None:
        self.assertEqual(limits_tabbar.entry_drift(self.dir), [])   # 写していなければ言わない
        entry, picker = limits_tabbar.copy_entry(self.dir)
        self.assertEqual((entry.name, picker.name), ("limits-entry.py", "run-python.sh"))
        self.assertEqual(limits_tabbar.entry_drift(self.dir), [])
        entry.write_text("# 前の版\n", encoding="utf-8")
        self.assertEqual(limits_tabbar.entry_drift(self.dir), ["limits-entry.py"])
        entry.unlink()
        entry.mkdir()   # 読めない写しは、違うと言わずに黙らない
        self.assertEqual(len(limits_tabbar.entry_drift(self.dir)), 1)
        self.assertIn("limits-entry.py（読めない", limits_tabbar.entry_drift(self.dir)[0])

    def test_a_part_added_to_the_entry_set_later_is_copied_with_the_rest(self) -> None:
        # 前の版は limits-entry.py と run-python.sh だけを写した。今の run-python.sh は vendor/pick-python.sh を読むので、組ごと揃える
        entry, picker = limits_tabbar.copy_entry(self.dir)
        (self.dir / "vendor" / "pick-python.sh").unlink()
        picker.write_text("# 前の版の run-python.sh\n", encoding="utf-8")
        self.assertEqual(limits_tabbar.entry_drift(self.dir), ["vendor/pick-python.sh", "run-python.sh"])
        self.assertEqual(limits_tabbar.sync_entry(self.dir), [])
        for name, src in limits_tabbar.ENTRY_COPIES.items():
            self.assertEqual((self.dir / name).read_text(encoding="utf-8"), src.read_text(encoding="utf-8"), name)

    def test_drifted_entry_is_copied_again_from_the_version_the_entry_runs(self) -> None:
        self.assertEqual(limits_tabbar.sync_entry(self.dir), [])
        self.assertFalse((self.dir / "limits-entry.py").exists())   # 写していなければ写さない
        entry, picker = limits_tabbar.copy_entry(self.dir)
        entry.write_text("# 前の版\n", encoding="utf-8")
        self.assertEqual(limits_tabbar.sync_entry(self.dir), [])   # 入口の起動する版が見つからなければ、この版から写し直す
        self.assertEqual(entry.read_text(encoding="utf-8"), limits_tabbar.ENTRY_COPIES["limits-entry.py"].read_text(encoding="utf-8"))
        # 入口が起動する版（入れた物の控えの置き場）が在れば、打った版でなくその版に揃える。版の違う dispatch どうしで写し合わない
        root, conf = self.dir / "plugin", self.dir / "conf"
        for rel, text in (("dispatch/limits.py", ""), ("dispatch/limits_entry.py", "# 起動する版\n"), ("hooks/run-python.sh", "# sh\n")):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        (conf / "plugins").mkdir(parents=True)
        (conf / "plugins" / "installed_plugins.json").write_text(json.dumps(
            {"plugins": {"works-dispatch@m": [{"scope": "user", "installPath": str(root)}]}}), encoding="utf-8")
        (self.dir / limits_store.SNAPSHOT_NAME).write_text(json.dumps({"accounts": [{"name": "a", "config_dir": str(conf)}]}), encoding="utf-8")
        self.assertEqual(limits_tabbar.entry_drift(self.dir), ["limits-entry.py", "run-python.sh"])
        self.assertEqual(limits_tabbar.sync_entry(self.dir), [])
        self.assertEqual(entry.read_text(encoding="utf-8"), "# 起動する版\n")
        self.assertEqual(picker.read_text(encoding="utf-8"), "# sh\n")
        entry.unlink()
        entry.mkdir()   # 写し直せない物は、違うと言い続ける
        self.assertIn("limits-entry.py（読めない", limits_tabbar.sync_entry(self.dir)[0])
