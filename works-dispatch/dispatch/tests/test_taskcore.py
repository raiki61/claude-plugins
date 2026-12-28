"""タスク管理の芯（taskcore）の性質の試験（docs/specs/2026-12-06-task-core-design.md の 6）。標準ライブラリの random に種（seed）を渡して、
行の種類の小さな文法（タスクを出す・順番待ちから出し直す・出し直しを断られる・渡す・部署が順番待ちから取る・待つ・再開する・回す・
結果報告する・質問を書く・持ち主の問いを閉じる・中止する・部署を畳む・足し・結果報告の知らせ）から行の並びを作り、種ごとに不変の条件を確かめる。崩れたら種を出す（World(種) で同じ並びを
作り直せる）。条件の 6〜8（質問の写し・セクション・領域）は、タスク 327e3d・fcc86a の手順で足す。10（行の種類の一覧）は test_ledger.py の
Catalog が見て、ここでは作った行が一覧とログのスキーマに載ることだけを見る。"""

from __future__ import annotations

import json
import random
import typing
import unittest

from . import schemacheck
from .typed import given
from taskcore import ledger, questions, states
from taskcore import views as V
from taskcore.ids import AskId, SessionId

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from taskcore.viewtypes import HolderRow, LedgerView, LogRow, TaskView
    from taskcore.wordtypes import AskStatus, BoardState

SEEDS = range(300)
OWNER = sorted(questions.OWNER_KEYS.values())   # ログの holders に書く持ち主の担当者の字


def tid(n: int) -> str:
    """タスク番号の形の id（末尾の 6 文字は n の 16 進）。"""
    return f"20261201-{n:06d}-{n:06x}"


class World:
    """1 つの種から作る行の並び。時刻は行ごとに 1 ずつ進める（merge は時刻の順に並べるので、同じ時刻の行を作らず、並べ替えの条件を時刻の
    重なりで崩さない）。出したときに断られたタスク（status failed）には、その後の行を足さない（本物でも部署に届いていないので、渡す・待つ・
    結果報告の行は来ない。足しと、ほかのタスクの親・続きにはなる）。"""

    def __init__(self, seed: int) -> None:
        self.rnd = random.Random(seed)
        self.rows: list[LogRow] = []
        self.at, self.n = 0, 0
        self.tasks: list[str] = []
        self.status: dict[str, AskStatus] = {}
        self.reports: list[tuple[str, str, int]] = []   # タスク番号の並び・最初の ask の status・持ち主の問いを持つ結果報告 (番号, タスク, 問いの数)
        for _ in range(self.rnd.randint(3, 40)):
            self.step()

    def add(self, row: LogRow) -> None:
        self.at += 1
        row["at"] = float(self.at)
        self.rows.append(row)

    def rid(self, head: str) -> AskId:
        self.n += 1
        return AskId(f"{head}-{self.n:06d}-{self.n:06x}")

    def live(self) -> list[str]:
        return [i for i in self.tasks if self.status[i] != "failed"]

    def step(self) -> None:
        rnd = self.rnd
        live = self.live()
        act = rnd.choice(["ask"] * 4 + ["handed", "taken", "waiting", "resumed", "report", "report", "notice", "forwarded",
                                         "withdrawn", "note", "settled", "retired", "resend", "refused"])
        if act == "ask" or not live:
            return self.act_ask()
        getattr(self, f"act_{act}")(rnd.choice(live))

    def ask_row(self, i: str, status: AskStatus) -> LogRow:
        return {"id": AskId(i), "kind": "ask", "status": status, "title": f"題 {i[-6:]}", "from": {"name": "窓口", "place": "/desk"},
                "to": {"company": "co", "name": "担当", "path": f"/co/d-{i[-6:]}"}, "file": None}

    def act_ask(self) -> None:
        i = tid(len(self.tasks) + 1)
        choices: tuple[AskStatus, ...] = ("sent", "sent", "sent", "queued", "failed")
        status = self.rnd.choice(choices)
        row = self.ask_row(i, status)
        if self.tasks and self.rnd.random() < 0.4:
            row["cause"] = AskId(self.rnd.choice(self.tasks))
        self.tasks.append(i)
        self.status[i] = status
        self.add(row)

    def act_resend(self, i: AskId) -> None:   # 順番待ちに積んだタスクを、部署が空いて出し直した（同じタスク番号の ask の行が 2 つ）
        if self.status[i] == "queued":
            self.add(self.ask_row(i, "sent"))

    def act_refused(self, i: AskId) -> None:   # 順番待ちのタスクを --take で頼み直して断られた（同じタスク番号の ask failed。タスクは順番待ちに戻る）
        if self.status[i] == "queued":
            self.add(self.ask_row(i, "failed"))

    def act_handed(self, i: AskId) -> None:
        self.add({"id": i, "kind": "handed", "place": f"/co/d-{i[-6:]}"})

    def act_taken(self, i: AskId) -> None:   # 部署が順番待ちのタスクを自分で取った（--take。queued のときだけ作業中になる）
        self.add({"id": i, "kind": "taken", "to": {"name": "担当"}, "by": {"session": SessionId("s"), "place": f"/co/d-{i[-6:]}"}})

    def act_waiting(self, i: AskId) -> None:
        self.add({"id": i, "kind": "waiting", "why": "持ち主の答え"})

    def act_resumed(self, i: AskId) -> None:
        self.add({"id": i, "kind": "resumed"})

    def act_report(self, i: AskId) -> None:
        rnd = self.rnd
        holders: list[HolderRow] = []
        for _ in range(rnd.randint(0, 3)):
            pick = rnd.random()
            if pick < 0.45:
                holders.append({"holder": rnd.choice(OWNER), "ask": None})
            elif pick < 0.8:
                j = rnd.choice(self.tasks)
                holders.append({"holder": j, "ask": AskId(j)})
            else:
                holders.append({"holder": "段取り", "ask": None})
        d = self.rid("20261202")
        self.add({"id": d, "kind": "deliver", "ask": i, "status": "sent", "from": {"name": "担当"}, "file": None, "holders": holders})
        owners = sum(1 for h in holders if h["holder"] in OWNER)
        if owners:
            self.reports.append((d, i, owners))

    def act_notice(self, i: AskId) -> None:   # 依頼元の待ち受けへの結果報告の知らせ（to が字。id がタスク番号）。引き継ぎで写し直した行（copied）は閉じない
        row: LogRow = {"id": i, "kind": "deliver", "to": "相談", "status": "sent"}
        if self.rnd.random() < 0.3:
            row["copied"] = [self.rid("copy")]
        self.add(row)

    def act_forwarded(self, i: AskId) -> None:
        child = self.rnd.choice(self.tasks)
        if child != i:
            self.add({"id": i, "kind": "forwarded", "child": AskId(child), "boss": {"name": "窓口"}, "from": {"name": "担当"}})

    def act_withdrawn(self, i: AskId) -> None:
        self.add({"id": i, "kind": "withdrawn"})

    def act_note(self, i: AskId) -> None:
        self.add({"id": AskId(self.rid("20261203")), "kind": "note", "ask": AskId(self.rnd.choice(self.tasks)), "status": "noticed"})

    def act_settled(self, i: AskId) -> None:
        if not self.reports:
            return
        d, ask, count = self.rnd.choice(self.reports)
        row: LogRow = {"id": AskId(self.rid("20261204")), "kind": questions.SETTLED, "deliver": d, "ask": AskId(ask)}
        if self.rnd.random() < 0.5:
            row["n"] = [self.rnd.randint(1, count)]
        self.add(row)

    def act_retired(self, i: AskId) -> None:
        self.add({"kind": "retired", "name": "担当", "path": f"/co/d-{i[-6:]}", "status": "done"})


def project(rows: list[LogRow]) -> tuple[LedgerView, dict[AskId, BoardState], dict[AskId, BoardState]]:
    """行（merge した物）から --todo の射影（ledger.build）と、--board の自分の状態（views.states）と木の状態（views.rollup）。"""
    view = ledger.build(rows)
    own = V.states(rows, view)
    return view, own, {i: x[0] for i, x in V.rollup(view["tasks"], own).items()}


def dump(view: LedgerView, own: dict[AskId, BoardState]) -> str:
    return json.dumps([view, own], ensure_ascii=False, sort_keys=True, default=str)


def below(tasks: Mapping[AskId, TaskView], i: AskId) -> set[AskId]:
    """i から子と続きでたどって届くタスクの集まり（i 自身は、輪で戻ってこなければ入らない）。"""
    seen, stack = set[AskId](), list(tasks[i]["children"] + tasks[i]["follows"])
    while stack:
        j = stack.pop()
        if j in seen or j not in tasks:
            continue
        seen.add(j)
        stack += tasks[j]["children"] + tasks[j]["follows"]
    return seen


class Invariants(unittest.TestCase):
    def each(self, check: Callable[[World, list[LogRow]], None]) -> None:
        for seed in SEEDS:
            w = World(seed)
            with self.subTest(seed=seed):
                check(w, ledger.merge(w.rows))

    def test_0_the_rows_made_are_in_the_catalog_and_the_schema(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            self.assertEqual({r["kind"] for r in rows} - set(ledger.KINDS), set())
            self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.each(check)

    def test_1_the_projection_depends_only_on_the_set_of_rows(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            want = dump(*project(rows)[:2])
            twice = ledger.merge(w.rows, list(reversed(w.rows)))   # 2 つの受信箱に同じ行が在る
            shuffled = list(w.rows)
            random.Random(len(rows)).shuffle(shuffled)
            self.assertEqual(dump(*project(twice)[:2]), want)
            self.assertEqual(dump(*project(ledger.merge(shuffled))[:2]), want)
        self.each(check)

    def test_2_a_closed_task_stays_closed(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            final = ledger.build(rows)["tasks"]
            for cut in sorted({w.rnd.randint(1, len(rows)) for _ in range(3)}):
                early = ledger.build(rows[:cut])["tasks"]
                for i, t in early.items():
                    if t["state"] in states.FINAL:
                        self.assertEqual(final[i]["state"], t["state"], (i, cut))
                        self.assertEqual(final[i]["closed"], t["closed"], (i, cut))
        self.each(check)

    def test_3_parents_make_a_forest(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            view = ledger.build(rows)
            tasks = view["tasks"]
            self.assertEqual(sorted(view["roots"]), sorted(i for i, t in tasks.items() if not t["parent"]))
            for i, t in tasks.items():
                path, j = [i], t["parent"]
                while j:
                    self.assertNotIn(j, path, f"親が輪になる: {path}")
                    self.assertIn(j, tasks)
                    self.assertIn(path[-1], tasks[j]["children"])
                    path.append(j)
                    j = tasks[j]["parent"]
                self.assertIn(path[-1], view["roots"])
        self.each(check)

    def test_4_a_task_with_something_open_below_is_not_finished(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            view, own, roll = project(rows)
            tasks, asked = view["tasks"], questions.asking(rows)
            for i in tasks:
                if i in asked:   # 閉じていない持ち主の問いは入力待ち
                    self.assertEqual(own[i], V.INPUT_REQUIRED, i)
                if any(own[j] not in V.CLOSED for j in below(tasks, i)):
                    self.assertNotIn(roll[i], V.CLOSED, i)
        self.each(check)

    def test_5_todo_board_and_the_watcher_give_one_answer(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            view, own, roll = project(rows)
            tasks = view["tasks"]
            for i, t in tasks.items():
                self.assertEqual(t["open"], roll[i] not in V.CLOSED, (i, t["state"], own[i], roll[i]))
            self.assertEqual(ledger.closed_ids(rows) & set(tasks), {i for i, t in tasks.items() if t["state"] in states.FINAL})
            self.assertEqual({r["id"] for r in ledger.open_asks(rows)}, {i for i, t in tasks.items() if states.is_open(t["state"])})
        self.each(check)

    def test_9_a_task_refused_when_sent_is_not_failed(self) -> None:
        def check(w: World, rows: list[LogRow]) -> None:
            view, own, _ = project(rows)
            for i, t in view["tasks"].items():
                if w.status[i] == "failed":
                    self.assertEqual((t["state"], own[i]), ("failed", V.CANCELED), i)
                if own[i] == V.FAILED:   # 「失敗」は、受けた部署が結果報告せずに畳まれた物だけ（自分の状態は開いたまま）
                    self.assertTrue(states.is_open(t["state"]), i)
        self.each(check)

    def test_11_a_refused_resend_does_not_change_the_state(self) -> None:
        """同じタスク番号の 2 つ目からの ask の行が status failed（順番待ちのタスクを --take で頼み直して断られ、順番待ちに戻った）でも、
        そのタスクの状態は行の前と後で変わらない。開いたまま一覧（--todo）と待ち受け（open_asks）の答えがそろう（test_5 も同じ並びを見る）。"""
        def check(w: World, rows: list[LogRow]) -> None:
            seen = set()
            for k, r in enumerate(rows):
                if r["kind"] != "ask":
                    continue
                if r["status"] == "failed" and r["id"] in seen:
                    before, after = ledger.build(rows[:k])["tasks"], ledger.build(rows[:k + 1])["tasks"]
                    self.assertEqual(after[given(r["id"])]["state"], before[given(r["id"])]["state"], (r["id"], k))
                seen.add(r["id"])
        self.each(check)


class Held(unittest.TestCase):
    """閉じていないリマインダーを持つ完了のタスクは、--todo で開いていて、--board で作業中（設計 6 の 4・5）。リマインダーを閉じると両方とも閉じる。"""

    def test_an_open_reminder_keeps_a_done_task_open_on_both(self) -> None:
        a, d = AskId(tid(1)), AskId("20261202-000001-000001")
        rows = ledger.merge([{"id": a, "kind": "ask", "at": 1.0, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
                              "to": {"company": "co", "name": "担当", "path": "/co/d"}, "file": None},
                             {"id": d, "kind": "deliver", "ask": a, "at": 2.0, "status": "sent", "holders": [{"holder": "r1", "ask": AskId("r1")}]}])
        for closed, want in ((None, (True, V.WORKING)), (3.0, (False, V.COMPLETED))):
            view = ledger.build(rows, reminders={AskId("r1"): {"id": AskId("r1"), "text": "見る", "holder": None, "on": None, "after": [], "created": None,
                                                  "reminded": None, "closed": closed}})
            own = V.states(rows, view)
            self.assertEqual((view["tasks"][a]["state"], view["tasks"][a]["open"], own[a]), ("done", *want))
            self.assertEqual(V.rollup(view["tasks"], own)[a][0], want[1])

    def test_severity_reads_old_or_odd_values_as_p2_and_a_bundle_takes_the_heaviest(self) -> None:
        self.assertEqual([questions.severity_value(x) for x in ("P0", "P1", "P2", None, "P9", ["P0"])], ["P0", "P1", "P2", "P2", "P2", "P2"])
        self.assertEqual(questions.heaviest(["P2", "P1", "P2"]), "P1")
        self.assertEqual(questions.heaviest(["P1", "P0", "P2"]), "P0")
        self.assertEqual(questions.heaviest([]), "P2")
        a, d = AskId(tid(1)), AskId("20261202-000001-000001")
        rows = ledger.merge([{"id": a, "kind": "ask", "at": 1.0, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
                              "to": {"company": "co", "name": "担当", "path": "/co/d"}, "file": None},
                             {"id": d, "kind": "deliver", "ask": a, "at": 2.0, "status": "sent",
                              "holders": [{"holder": OWNER[0], "ask": None, "severity": "P0"}, {"holder": OWNER[1], "ask": None}]}])
        self.assertEqual([m["severity"] for g in questions.groups(rows) for m in g["members"]], ["P0", "P2"])
        qs = questions.questions(rows, ledger.build(rows), lambda _: None)
        self.assertEqual(sorted(q["severity"] for q in qs), ["P0", "P2"])


if __name__ == "__main__":
    unittest.main()
