"""タスクを取る（claim）の芯（taskcore/claim.py）と、射影の lease（taskcore/ledger.build）の試験。決まりは設計
docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3 の「タスクを取る（claim）」と 7 の「古い取り手を弾く番号（fence）」。"""

from __future__ import annotations

import random
import typing
import unittest

from taskcore.ids import AskId
from . import schemacheck
from taskcore import claim, ledger
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing_extensions import Unpack
    from taskcore.viewtypes import Answer, Lease, LogRow
    from taskcore.wordtypes import AskStatus, ClaimOp

T = AskId("20261207-000001-aaaaaa")
A, B = "local/a", "local/b"


class Asked(typing.TypedDict, total=False):
    is_open: bool
    assignee: str | None
    ttl: int | None
    fence: int | None


def decide(op: ClaimOp, rows: Sequence[LogRow], who: str, now: float, is_open: bool = True, assignee: str | None = None, ttl: int | None = None, fence: int | None = None) -> Answer:
    return claim.decide(claim.Request(op, who, ttl, fence), claim.Target(is_open, assignee, rows), now)


def run(rows: list[LogRow], op: ClaimOp, who: str, now: float, **kw: Unpack[Asked]) -> Answer:
    """入口と同じに答えを聞き、行を足すなら id と from を付けて rows に足す。答えを返す。"""
    got = decide(op, rows, who, now, **kw)
    if got["row"] is not None:
        rows.append({**got["row"], "id": T, "from": {"name": "local"}})
    return got


class Check(unittest.TestCase):
    def test_the_400_cases(self) -> None:
        self.assertIsNone(claim.check("acquire", "a"))
        self.assertIsNone(claim.check("acquire", "a.b_c-9", ttl=60))
        self.assertIsNone(claim.check("renew", "a", ttl=3600, fence=1))
        self.assertIsNone(claim.check("release", "a", fence=2))
        self.assertIsNone(claim.check("release", "a", ttl=5, fence=2))   # release は ttl を読まない
        for args, kw in ((("take", "a"), {}), (("acquire", "A"), {}), (("acquire", "a/b"), {}), (("acquire", ""), {}),
                         (("acquire", "a" * 65), {}), (("acquire", None), {}), (("acquire", "a"), {"ttl": 59}),
                         (("acquire", "a"), {"ttl": 3601}), (("acquire", "a"), {"ttl": 300.0}), (("acquire", "a"), {"ttl": True}),
                         (("renew", "a"), {}), (("release", "a"), {}), (("renew", "a"), {"fence": 0}),
                         (("release", "a"), {"fence": "1"}), (("renew", "a"), {"fence": True})):
            with self.subTest(args=args, kw=kw):
                self.assertIsInstance(claim.check(*args, **kw), str)
        self.assertTrue(claim.NAME.fullmatch("a" * 64))


class Order(unittest.TestCase):
    def test_rows_sort_by_fence_then_op_then_at_then_name(self) -> None:
        rows: list[LogRow] = [{"op": "release", "fence": 1, "at": 5, "claimant": A}, {"op": "acquire", "fence": 2, "at": 1, "claimant": A},
                {"op": "renew", "fence": 1, "at": 9, "claimant": B}, {"op": "renew", "fence": 1, "at": 9, "claimant": A},
                {"op": "acquire", "fence": 1, "at": 5, "claimant": A}, {"op": "renew", "fence": 1, "claimant": A}]
        got = [(r["fence"], r["op"], r.get("at"), r["claimant"]) for r in sorted(rows, key=claim.sort_key)]
        self.assertEqual(got, [(1, "acquire", 5, A), (1, "renew", None, A), (1, "renew", 9, A), (1, "renew", 9, B),
                               (1, "release", 5, A), (2, "acquire", 1, A)])

    def test_a_release_and_an_acquire_at_the_same_time_read_in_fence_order(self) -> None:
        rows: list[LogRow] = []
        first = run(rows, "acquire", A, 100)
        run(rows, "release", A, 100, fence=given(first["lease"])["fence"])
        second = run(rows, "acquire", B, 100)
        self.assertEqual((second["code"], given(second["lease"])["fence"]), (200, 2))
        for order in (rows, list(reversed(rows))):
            self.assertEqual(claim.lease_of(order), second["lease"])


class Acquire(unittest.TestCase):
    def test_nobody_holds_writes_a_row_with_the_default_ttl_and_fence_1(self) -> None:
        rows: list[LogRow] = []
        got = run(rows, "acquire", A, 100)
        self.assertEqual((got["code"], got["reason"], got["ttl_seconds"]), (200, None, claim.TTL_DEFAULT))
        self.assertEqual(got["lease"], {"claimant": A, "lease_expires_at": 100 + claim.TTL_DEFAULT, "ttl_seconds": claim.TTL_DEFAULT, "fence": 1})
        self.assertEqual(got["row"], {"kind": "claim", "op": "acquire", "claimant": A, "at": 100, "fence": 1,
                                      "lease_expires_at": 400, "ttl_seconds": 300})
        self.assertEqual(claim.lease_of(rows), got["lease"])

    def test_closed_is_409_before_anything_else(self) -> None:
        got = decide("acquire", [], A, 100, is_open=False, assignee=B)
        self.assertEqual((got["code"], got["reason"], got["row"]), (409, "closed", None))

    def test_assigned_to_another_is_403(self) -> None:
        got = decide("acquire", [], A, 100, assignee=B)
        self.assertEqual((got["code"], got["reason"], got["row"], got["lease"]), (403, "assigned", None, None))
        self.assertEqual(decide("acquire", [], B, 100, assignee=B)["code"], 200)

    def test_held_by_another_is_409_with_the_holder(self) -> None:
        rows: list[LogRow] = []
        mine = run(rows, "acquire", A, 100, ttl=60)
        got = decide("acquire", rows, B, 159)
        self.assertEqual((got["code"], got["reason"], got["row"], got["lease"]), (409, "held", None, mine["lease"]))

    def test_a_resent_acquire_returns_the_same_lease_without_a_row(self) -> None:
        rows: list[LogRow] = []
        first = run(rows, "acquire", A, 100, ttl=60)
        again = run(rows, "acquire", A, 150, ttl=600)
        self.assertEqual((again["code"], again["row"], again["lease"]), (200, None, first["lease"]))
        self.assertEqual(len(rows), 1)

    def test_an_expired_lease_is_taken_with_the_next_fence(self) -> None:
        rows: list[LogRow] = []
        run(rows, "acquire", A, 100, ttl=60)
        got = run(rows, "acquire", B, 160)   # 160 >= 期限の 160 なので切れている
        self.assertEqual((got["code"], given(got["lease"])["claimant"], given(got["lease"])["fence"]), (200, B, 2))
        self.assertEqual(claim.lease_of(rows), got["lease"])
        again = run(rows, "acquire", A, 1000)   # B の lease も切れた後に A が取り直す
        self.assertEqual(given(again["lease"])["fence"], 3)


class Renew(unittest.TestCase):
    def setUp(self) -> None:
        self.rows: list[LogRow] = []
        self.lease = run(self.rows, "acquire", A, 100, ttl=120)["lease"]

    def test_closed_is_409(self) -> None:
        got = decide("renew", self.rows, A, 110, is_open=False, fence=1)
        self.assertEqual((got["code"], got["reason"], got["row"]), (409, "closed", None))

    def test_a_wrong_fence_is_stale(self) -> None:
        got = decide("renew", self.rows, A, 110, fence=7)
        self.assertEqual((got["code"], got["reason"], got["row"], got["lease"]), (409, "stale", None, self.lease))

    def test_renew_inherits_the_ttl_and_moves_the_expiry(self) -> None:
        got = run(self.rows, "renew", A, 200, fence=1)
        self.assertEqual((got["code"], got["ttl_seconds"], given(got["row"])["lease_expires_at"], given(got["row"])["op"]), (200, 120, 320, "renew"))
        self.assertEqual(claim.lease_of(self.rows), got["lease"])
        longer = run(self.rows, "renew", A, 300, ttl=900, fence=1)
        self.assertEqual((given(longer["lease"])["lease_expires_at"], given(longer["lease"])["ttl_seconds"]), (1200, 900))
        self.assertEqual(run(self.rows, "renew", A, 400, fence=1)["ttl_seconds"], 900)   # 最後に効いた行の値を引き継ぐ

    def test_not_the_holder_is_409(self) -> None:
        got = decide("renew", self.rows, B, 110, fence=1)
        self.assertEqual((got["code"], got["reason"], got["lease"]), (409, "not_holder", self.lease))
        late = decide("renew", self.rows, A, 220, fence=1)   # 自分の lease も切れた後は持っていない
        self.assertEqual((late["code"], late["reason"], late["lease"]), (409, "not_holder", None))

    def test_an_old_fence_after_taking_again_is_stale(self) -> None:
        again = run(self.rows, "acquire", A, 500)   # 切れた後に同じ名前で取り直した
        self.assertEqual(given(again["lease"])["fence"], 2)
        self.assertEqual(decide("renew", self.rows, A, 510, fence=1)["reason"], "stale")
        self.assertEqual(decide("release", self.rows, A, 510, fence=1)["reason"], "stale")


class Release(unittest.TestCase):
    def setUp(self) -> None:
        self.rows: list[LogRow] = []
        self.lease = run(self.rows, "acquire", A, 100)["lease"]

    def test_closed_is_200_without_a_row(self) -> None:
        got = decide("release", self.rows, A, 110, is_open=False, fence=1)
        self.assertEqual((got["code"], got["row"], got["lease"]), (200, None, None))

    def test_held_by_another_is_409(self) -> None:
        got = decide("release", self.rows, B, 110, fence=1)
        self.assertEqual((got["code"], got["reason"], got["lease"]), (409, "held", self.lease))

    def test_a_wrong_fence_is_stale(self) -> None:
        self.assertEqual(decide("release", self.rows, A, 110, fence=2)["reason"], "stale")

    def test_the_holder_releases_and_a_resend_is_200_without_a_row(self) -> None:
        got = run(self.rows, "release", A, 110, fence=1)
        self.assertEqual((got["code"], got["lease"], given(got["row"])["op"], given(got["row"])["fence"]), (200, None, "release", 1))
        self.assertNotIn("lease_expires_at", given(got["row"]))
        self.assertIsNone(claim.lease_of(self.rows))
        again = run(self.rows, "release", A, 120, fence=1)
        self.assertEqual((again["code"], again["row"]), (200, None))


class Clock(unittest.TestCase):
    def test_at_is_never_before_the_last_claim_row(self) -> None:
        rows: list[LogRow] = []
        run(rows, "acquire", A, 1000, ttl=60)
        got = run(rows, "renew", A, 900, fence=1)   # 時計が戻った
        self.assertEqual((given(got["row"])["at"], given(got["row"])["lease_expires_at"]), (1000, 1060))
        self.assertEqual(claim.lease_of(rows), got["lease"])


class Reading(unittest.TestCase):
    def row(self, op: ClaimOp, who: str, at: float, fence: int, ttl: int = 60) -> LogRow:
        r: LogRow = {"kind": "claim", "id": T, "op": op, "claimant": who, "at": at, "fence": fence}
        if op != "release":
            r["lease_expires_at"], r["ttl_seconds"] = at + ttl, ttl
        return r

    def test_an_expired_lease_stays_in_the_projection(self) -> None:
        self.assertEqual(claim.lease_of([self.row("acquire", A, 1, 1)]), {"claimant": A, "lease_expires_at": 61, "ttl_seconds": 60, "fence": 1})

    def test_rows_the_lock_would_refuse_read_as_absent(self) -> None:
        live = self.row("acquire", A, 1, 1)
        want = claim.lease_of([live])
        self.assertEqual(claim.lease_of([live, self.row("acquire", B, 10, 2)]), want)   # 生きた lease の上の acquire
        self.assertEqual(claim.lease_of([live, self.row("acquire", A, 10, 2)]), want)   # 自分の物も延ばさない
        self.assertEqual(claim.lease_of([live, self.row("renew", B, 10, 1)]), want)      # ほかの者の renew
        self.assertEqual(claim.lease_of([live, self.row("renew", A, 100, 1)]), want)     # 切れた後の renew
        self.assertEqual(claim.lease_of([live, self.row("release", A, 10, 2)]), want)    # 番号の違う release
        self.assertIsNone(claim.lease_of([self.row("acquire", B, 1, 1)], assignee=A))   # 割り当てがほかの者
        self.assertEqual(claim.lease_of([{"kind": "claim", "op": "acquire", "claimant": A, "at": 1, "fence": 1}]), None)   # 期限の無い行

    def test_alive_uses_one_definition(self) -> None:
        lease: Lease = {"claimant": A, "lease_expires_at": 10, "ttl_seconds": 60, "fence": 1}
        self.assertEqual((claim.alive(lease, 9.9), claim.alive(lease, 10), claim.alive(None, 0)), (True, False, False))

    def test_leases_groups_by_task_and_reads_its_assignee(self) -> None:
        other = AskId("20261207-000002-bbbbbb")
        rows: list[LogRow] = [self.row("acquire", A, 1, 1), {**self.row("acquire", B, 1, 1), "id": other}, {"kind": "note", "id": T, "at": 2}]
        got = claim.leases(rows, {T: None, other: A})
        self.assertEqual((given(got[T])["claimant"], got[other]), (A, None))


class EntryAndProjectionAgree(unittest.TestCase):
    """入口が答えた lease（403 のほか）と、足した行から射影が読む lease のうちその時刻に生きている物が同じで、射影は行の並びに依らない。
    1 つ目は時刻をいつも進める。時計が戻る回（入口が at を前の行にそろえ、同じ at の行ができる）は、Clock と、並びに依らないかを見る 2 つ目で見る
    （同じ取り手が同じ at で期限の短い renew を後に書くと、射影は期限の長い方を読む。sort_key の 5 つ目）。"""

    def walk(self, seed: int, back: bool) -> Iterator[tuple[random.Random, list[LogRow], str | None, Answer, float]]:
        rnd, now = random.Random(seed), 0
        rows: list[LogRow] = []
        fences: dict[str, int] = {}
        assignee = rnd.choice([None, A])
        for _ in range(rnd.randint(1, 30)):
            now = max(0, now + rnd.randint(-30 if back else 1, 120))
            op, who = rnd.choice(claim.OPS), rnd.choice([A, B])
            fence = None if op == "acquire" else rnd.choice([fences.get(who, 1), 1, 2, 3])
            got = run(rows, op, who, now, assignee=assignee, ttl=rnd.choice([None, 60, 90]), fence=fence)
            if got["code"] == 200 and got["lease"]:
                fences[who] = got["lease"]["fence"]
            yield rnd, rows, assignee, got, max([now] + [r["at"] for r in rows])

    def test_the_entry_answer_is_what_the_projection_reads(self) -> None:
        for seed in range(200):
            for _, rows, assignee, got, at in self.walk(seed, back=False):
                if got["code"] == 403:
                    continue
                projected = claim.lease_of(rows, assignee)
                with self.subTest(seed=seed, rows=len(rows)):
                    self.assertEqual(projected if claim.alive(projected, at) else None, got["lease"])

    def test_the_projection_does_not_depend_on_the_order_of_rows(self) -> None:
        for seed in range(200):
            for rnd, rows, assignee, _, _ in self.walk(seed, back=True):
                shuffled = list(rows)
                rnd.shuffle(shuffled)
                with self.subTest(seed=seed, rows=len(rows)):
                    self.assertEqual(claim.lease_of(shuffled, assignee), claim.lease_of(rows, assignee))


def ask(i: str, at: float, status: AskStatus = "sent", /, **extra: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": status, "from": {"name": "desk", "place": "/desk"},
            "to": {"company": "co", "name": "調べ", "path": "/co/dept"}, "file": None, **extra}


def claim_row(i: AskId, op: ClaimOp, who: str, at: float, fence: int, ttl: int = 60) -> LogRow:
    r: LogRow = {"kind": "claim", "id": i, "op": op, "claimant": who, "at": at, "fence": fence, "from": {"name": "local"}}
    if op != "release":
        r["lease_expires_at"], r["ttl_seconds"] = at + ttl, ttl
    return r


class Projection(unittest.TestCase):
    def test_every_task_has_a_lease_and_an_assignee(self) -> None:
        tasks = ledger.build(ledger.merge([ask(T, 1)]))["tasks"]
        self.assertEqual((tasks[T]["lease"], tasks[T]["assignee"]), (None, None))

    def test_the_lease_is_kept_when_expired_and_claim_rows_do_not_move_updated(self) -> None:
        rows = ledger.merge([ask(T, 1), claim_row(T, "acquire", A, 5, 1), claim_row(T, "renew", A, 30, 1)])
        t = ledger.build(rows)["tasks"][T]
        self.assertEqual(t["lease"], {"claimant": A, "lease_expires_at": 90, "ttl_seconds": 60, "fence": 1})
        self.assertEqual((t["updated"], t["state"]), (1, "working"))

    def test_a_closed_task_has_no_lease(self) -> None:
        ends: tuple[LogRow, ...] = ({"id": AskId("d1"), "kind": "deliver", "ask": T, "at": 9, "status": "sent"}, {"id": T, "kind": "withdrawn", "at": 9},
                    {"id": T, "kind": "forwarded", "at": 9, "child": AskId("x"), "boss": {"name": "desk"}, "from": {"name": "調べ"}})
        for end in ends:
            with self.subTest(kind=end["kind"]):
                t = ledger.build(ledger.merge([ask(T, 1), claim_row(T, "acquire", A, 5, 1), end]))["tasks"][T]
                self.assertEqual((t["state"], t["lease"]), ("done" if end["kind"] != "withdrawn" else "dropped", None))
        failed = ledger.build(ledger.merge([ask(T, 1, "failed"), claim_row(T, "acquire", A, 5, 1)]))["tasks"][T]
        self.assertEqual((failed["state"], failed["lease"]), ("failed", None))

    def test_only_the_first_ask_row_sets_the_assignee(self) -> None:
        rows = ledger.merge([ask(T, 1, "queued", assignee=A), ask(T, 2, "sent", assignee=B), claim_row(T, "acquire", B, 5, 1),
                             claim_row(T, "acquire", A, 6, 2)])
        t = ledger.build(rows)["tasks"][T]
        self.assertEqual((t["assignee"], given(t["lease"])["claimant"], given(t["lease"])["fence"]), (A, A, 2))

    def test_claim_rows_and_the_new_fields_fit_the_row_schema(self) -> None:
        rows = [ask(T, 1, assignee=A, via="api"), claim_row(T, "acquire", A, 5, 1), {**claim_row(T, "release", A, 6, 1), "via": "mcp"},
                {"id": "s1", "kind": "settled", "at": 7, "deliver": "d1", "ask": T, "n": None, "from": {"session": None, "place": None, "name": "memoria"},
                 "via": "api"}]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        bad = [{**claim_row(T, "acquire", A, 5, 1), "op": "take", "via": "web"}]
        self.assertEqual(len(schemacheck.check({"schema": ledger.SCHEMA, "rows": bad}, schemacheck.schema("ledger"))), 2)


if __name__ == "__main__":
    unittest.main()
