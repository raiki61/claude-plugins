"""タスクを取る（claim）の芯（taskcore/claim.py）と、射影の lease（taskcore/ledger.build）の試験。決まりは
taskcore/claim の頭に在る。"""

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
    fence: int | None


def decide(op: ClaimOp, rows: Sequence[LogRow], who: str, now: float, is_open: bool = True, fence: int | None = None) -> Answer:
    return claim.decide(claim.Request(op, who, fence), claim.Target(is_open, rows), now)


def run(rows: list[LogRow], op: ClaimOp, who: str, now: float, **kw: Unpack[Asked]) -> Answer:
    """入口と同じに答えを聞き、行を足すなら id と from を付けて rows に足す。答えを返す。"""
    got = decide(op, rows, who, now, **kw)
    if got["row"] is not None:
        rows.append({**got["row"], "id": T, "from": {"name": "local"}})
    return got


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
        self.assertEqual((second["reason"], given(second["lease"])["fence"]), (None, 2))
        for order in (rows, list(reversed(rows))):
            self.assertEqual(claim.lease_of(order), second["lease"])


class Acquire(unittest.TestCase):
    def test_nobody_holds_writes_a_row_with_fence_1(self) -> None:
        rows: list[LogRow] = []
        got = run(rows, "acquire", A, 100)
        self.assertIsNone(got["reason"])
        self.assertEqual(got["lease"], {"claimant": A, "lease_expires_at": 100 + claim.TTL, "ttl_seconds": claim.TTL, "fence": 1})
        self.assertEqual(got["row"], {"kind": "claim", "op": "acquire", "claimant": A, "at": 100, "fence": 1,
                                      "lease_expires_at": 100 + claim.TTL, "ttl_seconds": claim.TTL})
        self.assertEqual(claim.lease_of(rows), got["lease"])

    def test_a_closed_task_is_refused(self) -> None:
        self.assertEqual(decide("acquire", [], A, 100, is_open=False), {"reason": "closed", "lease": None, "row": None})

    def test_held_by_another_is_refused_with_the_holder(self) -> None:
        rows: list[LogRow] = []
        mine = run(rows, "acquire", A, 100)
        self.assertEqual(decide("acquire", rows, B, 99 + claim.TTL), {"reason": "held", "row": None, "lease": mine["lease"]})

    def test_a_resent_acquire_returns_the_same_lease_without_a_row(self) -> None:
        rows: list[LogRow] = []
        first = run(rows, "acquire", A, 100)
        self.assertEqual(run(rows, "acquire", A, 150), {"reason": None, "row": None, "lease": first["lease"]})
        self.assertEqual(len(rows), 1)

    def test_an_expired_lease_is_taken_with_the_next_fence(self) -> None:
        rows: list[LogRow] = []
        run(rows, "acquire", A, 100)
        got = run(rows, "acquire", B, 100 + claim.TTL)   # 期限の時刻ちょうどで切れている
        self.assertEqual((got["reason"], given(got["lease"])["claimant"], given(got["lease"])["fence"]), (None, B, 2))
        self.assertEqual(claim.lease_of(rows), got["lease"])
        again = run(rows, "acquire", A, 1000 + 2 * claim.TTL)   # B の lease も切れた後に A が取り直す
        self.assertEqual(given(again["lease"])["fence"], 3)


class Renew(unittest.TestCase):
    def setUp(self) -> None:
        self.rows: list[LogRow] = []
        self.lease = run(self.rows, "acquire", A, 100)["lease"]

    def test_a_closed_task_is_refused(self) -> None:
        got = decide("renew", self.rows, A, 110, is_open=False, fence=1)
        self.assertEqual((got["reason"], got["row"]), ("closed", None))

    def test_a_wrong_fence_is_stale(self) -> None:
        self.assertEqual(decide("renew", self.rows, A, 110, fence=7), {"reason": "stale", "row": None, "lease": self.lease})

    def test_renew_moves_the_expiry(self) -> None:
        got = run(self.rows, "renew", A, 200, fence=1)
        self.assertIsNone(got["reason"])
        self.assertEqual((given(got["row"])["op"], given(got["lease"])["lease_expires_at"]), ("renew", 200 + claim.TTL))
        self.assertEqual(claim.lease_of(self.rows), got["lease"])

    def test_not_the_holder_is_refused(self) -> None:
        self.assertEqual(decide("renew", self.rows, B, 110, fence=1), {"reason": "not_holder", "row": None, "lease": self.lease})
        # 自分の lease も切れた後は持っていない
        self.assertEqual(decide("renew", self.rows, A, 100 + claim.TTL, fence=1), {"reason": "not_holder", "row": None, "lease": None})

    def test_an_old_fence_after_taking_again_is_stale(self) -> None:
        now = 500 + claim.TTL
        again = run(self.rows, "acquire", A, now)   # 切れた後に同じ名前で取り直した
        self.assertEqual(given(again["lease"])["fence"], 2)
        self.assertEqual(decide("renew", self.rows, A, now + 10, fence=1)["reason"], "stale")
        self.assertEqual(decide("release", self.rows, A, now + 10, fence=1)["reason"], "stale")


class Release(unittest.TestCase):
    def setUp(self) -> None:
        self.rows: list[LogRow] = []
        self.lease = run(self.rows, "acquire", A, 100)["lease"]

    def test_a_closed_task_passes_without_a_row(self) -> None:
        self.assertEqual(decide("release", self.rows, A, 110, is_open=False, fence=1), {"reason": None, "row": None, "lease": None})

    def test_held_by_another_is_refused(self) -> None:
        self.assertEqual(decide("release", self.rows, B, 110, fence=1), {"reason": "held", "row": None, "lease": self.lease})

    def test_a_wrong_fence_is_stale(self) -> None:
        self.assertEqual(decide("release", self.rows, A, 110, fence=2)["reason"], "stale")

    def test_the_holder_releases_and_a_resend_passes_without_a_row(self) -> None:
        got = run(self.rows, "release", A, 110, fence=1)
        self.assertEqual((got["reason"], got["lease"], given(got["row"])["op"], given(got["row"])["fence"]), (None, None, "release", 1))
        self.assertNotIn("lease_expires_at", given(got["row"]))
        self.assertIsNone(claim.lease_of(self.rows))
        self.assertEqual(run(self.rows, "release", A, 120, fence=1), {"reason": None, "row": None, "lease": None})


class Clock(unittest.TestCase):
    def test_at_is_never_before_the_last_claim_row(self) -> None:
        rows: list[LogRow] = []
        run(rows, "acquire", A, 1000)
        got = run(rows, "renew", A, 900, fence=1)   # 時計が戻った
        self.assertEqual((given(got["row"])["at"], given(got["row"])["lease_expires_at"]), (1000, 1000 + claim.TTL))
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
        self.assertEqual(claim.lease_of([{"kind": "claim", "op": "acquire", "claimant": A, "at": 1, "fence": 1}]), None)   # 期限の無い行

    def test_alive_uses_one_definition(self) -> None:
        lease: Lease = {"claimant": A, "lease_expires_at": 10, "ttl_seconds": 60, "fence": 1}
        self.assertEqual((claim.alive(lease, 9.9), claim.alive(lease, 10), claim.alive(None, 0)), (True, False, False))

    def test_leases_groups_by_task(self) -> None:
        other = AskId("20261207-000002-bbbbbb")
        rows: list[LogRow] = [self.row("acquire", A, 1, 1), {**self.row("acquire", B, 1, 1), "id": other}, {"kind": "note", "id": T, "at": 2}]
        got = claim.leases(rows)
        self.assertEqual((given(got[T])["claimant"], given(got[other])["claimant"]), (A, B))


class EntryAndProjectionAgree(unittest.TestCase):
    """答えの lease と、足した行から射影が読む lease のうちその時刻に生きている物が同じで、射影は行の並びに依らない。
    1 つ目は時刻をいつも進める。時計が戻る回（答えが at を前の行にそろえ、同じ at の行ができる）は、Clock と、並びに依らないかを見る 2 つ目で見る
    （同じ取り手が同じ at で期限の短い renew を後に書くと、射影は期限の長い方を読む。sort_key の 5 つ目）。"""

    def walk(self, seed: int, back: bool) -> Iterator[tuple[random.Random, list[LogRow], Answer, float]]:
        rnd, now = random.Random(seed), 0
        rows: list[LogRow] = []
        fences: dict[str, int] = {}
        for _ in range(rnd.randint(1, 30)):
            now = max(0, now + rnd.choice([1, 60, claim.TTL - 1, claim.TTL]) - (30 if back else 0))
            op, who = rnd.choice(claim.OPS), rnd.choice([A, B])
            fence = None if op == "acquire" else rnd.choice([fences.get(who, 1), 1, 2, 3])
            got = run(rows, op, who, now, fence=fence)
            if got["reason"] is None and got["lease"]:
                fences[who] = got["lease"]["fence"]
            yield rnd, rows, got, max([now] + [r["at"] for r in rows])

    def test_the_entry_answer_is_what_the_projection_reads(self) -> None:
        for seed in range(200):
            for _, rows, got, at in self.walk(seed, back=False):
                projected = claim.lease_of(rows)
                with self.subTest(seed=seed, rows=len(rows)):
                    self.assertEqual(projected if claim.alive(projected, at) else None, got["lease"])

    def test_the_projection_does_not_depend_on_the_order_of_rows(self) -> None:
        for seed in range(200):
            for rnd, rows, _, _ in self.walk(seed, back=True):
                shuffled = list(rows)
                rnd.shuffle(shuffled)
                with self.subTest(seed=seed, rows=len(rows)):
                    self.assertEqual(claim.lease_of(shuffled), claim.lease_of(rows))


def ask(i: str, at: float, status: AskStatus = "sent", /, **extra: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": status, "from": {"name": "desk", "place": "/desk"},
            "to": {"company": "co", "name": "調べ", "path": "/co/dept"}, "file": None, **extra}


def claim_row(i: AskId, op: ClaimOp, who: str, at: float, fence: int, ttl: int = 60) -> LogRow:
    r: LogRow = {"kind": "claim", "id": i, "op": op, "claimant": who, "at": at, "fence": fence, "from": {"name": "local"}}
    if op != "release":
        r["lease_expires_at"], r["ttl_seconds"] = at + ttl, ttl
    return r


class Projection(unittest.TestCase):
    def test_every_task_has_a_lease(self) -> None:
        tasks = ledger.build(ledger.merge([ask(T, 1)]))["tasks"]
        self.assertEqual(tasks[T]["lease"], None)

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

    def test_claim_rows_and_the_new_fields_fit_the_row_schema(self) -> None:
        rows = [ask(T, 1), claim_row(T, "acquire", A, 5, 1), claim_row(T, "release", A, 6, 1),
                {"id": "s1", "kind": "settled", "at": 7, "deliver": "d1", "ask": T, "n": None, "from": {"session": None, "place": None, "name": "board"}}]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        bad = [{**claim_row(T, "acquire", A, 5, 1), "op": "take", "fence": "1"}]
        self.assertEqual(len(schemacheck.check({"schema": ledger.SCHEMA, "rows": bad}, schemacheck.schema("ledger"))), 2)


if __name__ == "__main__":
    unittest.main()
