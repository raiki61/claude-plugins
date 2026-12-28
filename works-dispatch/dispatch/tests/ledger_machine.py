"""ログの行を 1 行ずつ足しながら、タスクの射影（ledger.build）を確かめる LedgerMachine と、1 つのタスクを 2 人の取り手が取り合う ClaimMachine
（test_stateful.py が回す）。

LedgerMachine の行は、コマンドと待ち受けが書く順と形で足し、頼んだ会社と受けた会社の 2 つのログのどちらか、または両方に書く（片方だけは、2 つの
ログに書く間に処理が落ちたときの形でもある）。2 行を続けて書くコマンドは、1 行目で落ちた形（cut）も作る。模型は、タスクごとの状態・今受けている
部署・親と続きだけを持つ。ClaimMachine の模型は、生きている lease の持ち主だけを持つ。"""

from __future__ import annotations

import typing

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from taskcore import claim, ledger, states
from taskcore.ids import AskId, SessionId

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Lease, LogRow, RowParty, TaskView
    from taskcore.wordtypes import AskStatus, ClaimOp, DeliverStatus, RowKind

DEPTS = st.sampled_from(["調べ", "作業", "点検"])
LOGS = st.sampled_from([(0,), (1,), (0, 1)])   # 行を書くログ
PICK = st.integers(0, 999)   # 当たるタスクのうち何番目か（余りで選ぶ）
WHO, TTL = st.sampled_from(["local/甲", "local/乙"]), st.sampled_from([60, 300])
Logs = tuple[int, ...]   # 行を書くログの番号
Held = tuple[str, int, float]   # 生きている lease（取り手, fence, 期限）
OPEN = ("queued", "working", "waiting")
CLOSED = ("done", "dropped", "failed")


def party(name: str, key: str = "place") -> RowParty:
    place = f"/会社/{name}"
    return {"company": "会社", "name": name, "path": place} if key == "path" else {"company": "会社", "name": name, "place": place}


def receiver(row: LogRow) -> str | None:
    """行の宛先の部署の名前。"""
    to = row.get("to")
    assert isinstance(to, dict), "宛先が部署でない"
    return to.get("name")


class LedgerMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.logs: tuple[list[LogRow], list[LogRow]] = ([], [])
        self.written = self.clock = self.n = 0
        self.state: dict[AskId, str] = {}    # タスク → 状態
        self.holder: dict[AskId, str] = {}   # タスク → 受けている（順番待ちなら、受ける）部署
        self.parent: dict[AskId, tuple[AskId | None, str | None]] = {}   # タスク → (親, 結びの元)。親が無ければ (None, None)
        self.follows: dict[AskId, list[AskId]] = {}  # タスク → 結果報告の未解決の質問の担当者にしたタスク
        self.closed: dict[AskId, str] = {}   # 射影が閉じたと出したタスク → そのときの状態

    # ---- 行と模型 ----

    def add(self, logs: Logs, row: LogRow) -> None:
        self.clock += 1
        self.written += 1
        for k in logs:
            self.logs[k].append({"at": self.clock, **row})

    def number(self) -> AskId:
        self.n += 1
        return AskId(f"20261201-{self.n:06d}-{self.n:06x}")

    def rows(self) -> list[LogRow]:
        return ledger.merge(*self.logs)

    def among(self, *wanted: str) -> list[AskId]:
        return [i for i, s in self.state.items() if s in wanted]

    def pick(self, pick: int, *wanted: str) -> AskId:
        got = self.among(*wanted)
        return got[pick % len(got)]

    def ask_row(self, i: AskId, dept: str, status: AskStatus, sender: str = "窓口") -> LogRow:
        return {"id": i, "kind": "ask", "status": status, "from": party(sender), "to": party(dept, "path"), "title": f"題 {i}", "file": None}

    def begin(self, logs: Logs, i: AskId, dept: str, status: AskStatus) -> None:
        """新しい部署を立てて渡すときの、立てる前の行。順番待ちに積むだけなら書かない。"""
        if status != "queued":
            self.add(logs, {"id": i, "kind": "starting", "to": party(dept, "path")})

    def new_task(self, logs: Logs, dept: str, status: AskStatus, sender: str = "窓口", cause: AskId | None = None) -> AskId:
        i = self.number()
        self.begin(logs, i, dept, status)
        self.add(logs, {**self.ask_row(i, dept, status, sender), "cause": cause})
        self.state[i] = {"sent": "working", "queued": "queued", "failed": "failed"}[status]
        self.holder[i], self.parent[i], self.follows[i] = dept, (cause, cause and "cause"), []
        return i

    # ---- 操作 ----

    @rule(logs=LOGS, dept=DEPTS, status=st.sampled_from(["sent", "queued", "queued", "failed"]))
    def ask(self, logs: Logs, dept: str, status: AskStatus) -> None:
        self.new_task(logs, dept, status)

    @precondition(lambda self: self.among("working"))
    @rule(logs=LOGS, pick=PICK, dept=DEPTS, status=st.sampled_from(["sent", "queued"]))
    def ask_from_a_task(self, logs: Logs, pick: int, dept: str, status: AskStatus) -> None:
        """部署が、受けているタスクの途中で別のタスクを出した。"""
        parent = self.pick(pick, "working")
        self.new_task(logs, dept, status, self.holder[parent], parent)

    @precondition(lambda self: self.among("queued"))
    @rule(logs=LOGS, pick=PICK, how=st.sampled_from(["handed", "taken"]))
    def receive(self, logs: Logs, pick: int, how: str) -> None:
        """順番待ちのタスクを、待ち受けが渡した（handed）か、部署がその場で受けた（taken）。"""
        i = self.pick(pick, "queued")
        here = party(self.holder[i])
        self.add(logs, {"id": i, "kind": "handed", "place": here["place"]} if how == "handed"
                 else {"id": i, "kind": "taken", "to": {"name": here["name"], "role": "担当"}, "by": {"session": SessionId("s"), "place": here["place"]}})
        self.state[i] = "working"

    @precondition(lambda self: self.among("queued"))
    @rule(logs=LOGS, pick=PICK, dept=DEPTS, status=st.sampled_from(["sent", "queued", "failed"]), cut=st.booleans())
    def ask_again(self, logs: Logs, pick: int, dept: str, status: AskStatus, cut: bool) -> None:
        """--take --ask: 順番待ちのタスクを、同じ番号のままほかの部署に頼み直す。断られたら元の順番待ちに戻る。頼み直しの行だけを書いて
        落ちても、受ける部署は頼み直した先の 1 つ。"""
        i = self.pick(pick, "queued")
        self.begin(logs, i, dept, status)
        self.add(logs, self.ask_row(i, dept, status))
        if status == "failed":
            return
        if not cut:
            self.add(logs, {"id": i, "kind": "taken", "to": {"ask": dept}, "by": {"session": SessionId("s"), "place": "/会社"}})
        self.state[i], self.holder[i] = "working" if status == "sent" else "queued", dept

    @precondition(lambda self: self.among("queued", "waiting"))
    @rule(logs=LOGS, pick=PICK, dept=DEPTS)
    def hand_over(self, logs: Logs, pick: int, dept: str) -> None:
        """--handover: 順番待ちか保留（回答待ち）のタスクが、状態はそのままで後継の部署へ移る。"""
        i = self.pick(pick, "queued", "waiting")
        self.add(logs, {"id": i, "kind": "inherited", "to": party(dept, "path"), "handover": "h"})
        self.holder[i] = dept

    @precondition(lambda self: self.among("working"))
    @rule(logs=LOGS, pick=PICK)
    def wait(self, logs: Logs, pick: int) -> None:
        i = self.pick(pick, "working")
        self.add(logs, {"id": i, "kind": "waiting", "why": "持ち主の答え"})
        self.state[i] = "waiting"

    @precondition(lambda self: self.among("waiting"))
    @rule(logs=LOGS, pick=PICK)
    def resume(self, logs: Logs, pick: int) -> None:
        i = self.pick(pick, "waiting")
        self.add(logs, {"id": i, "kind": "resumed"})
        self.state[i] = "working"

    @precondition(lambda self: self.among("working", "waiting"))
    @rule(logs=LOGS, pick=PICK, status=st.sampled_from(["sent", "posted", "failed"]), notice=st.booleans(), next_one=PICK)
    def deliver(self, logs: Logs, pick: int, status: DeliverStatus, notice: bool, next_one: int) -> None:
        """結果報告。未解決の質問の担当者に、どれかのタスクを書く。届かなかった物（failed）は閉じず、続きにも結ばない。依頼元の待ち受けへの知らせの行（to が字）が続くことがある。"""
        i, follow = self.pick(pick, "working", "waiting"), self.pick(next_one, *OPEN, *CLOSED)
        self.add(logs, {"id": AskId(self.number()), "kind": "deliver", "ask": i, "status": status, "from": party(self.holder[i]), "to": party("窓口"),
                        "holders": [{"holder": "作業", "ask": follow}]})
        if status == "failed":
            return
        self.state[i], self.follows[i] = "done", [follow] if follow != i else []
        if notice:
            self.add(logs, {"id": i, "kind": "deliver", "to": "会社/窓口", "file": None})

    @precondition(lambda self: self.among("working"))
    @rule(logs=LOGS, pick=PICK, dept=DEPTS, status=st.sampled_from(["sent", "queued"]), cut=st.booleans())
    def forward(self, logs: Logs, pick: int, dept: str, status: AskStatus, cut: bool) -> None:
        """受けたタスクをほかの部署へ回して閉じる。回した先に頼んだ所で落ちれば、受けたタスクは開いたまま。"""
        i = self.pick(pick, "working")
        child = self.new_task(logs, dept, status, self.holder[i], i)
        if cut:
            return
        self.add(logs, {"id": i, "kind": "forwarded", "child": child, "from": party(self.holder[i]), "boss": party("窓口")})
        self.state[i], self.parent[child] = "done", (i, "forwarded")

    @precondition(lambda self: self.among(*OPEN))
    @rule(logs=LOGS, pick=PICK)
    def withdraw(self, logs: Logs, pick: int) -> None:
        i = self.pick(pick, *OPEN)
        self.add(logs, {"id": i, "kind": "withdrawn"})
        self.state[i] = "dropped"

    @precondition(lambda self: self.among("done", "dropped"))
    @rule(logs=LOGS, pick=PICK, kind=st.sampled_from(["waiting", "resumed", "handed", "inherited", "note", "ask", "starting", "withdrawn", "deliver"]))
    def late_row(self, logs: Logs, pick: int, kind: RowKind) -> None:
        """閉じたタスクに遅れて届いた行。状態は戻らない。"""
        i = self.pick(pick, "done", "dropped")
        rows: dict[RowKind, LogRow] = {"note": {"id": AskId(self.number()), "kind": "note", "ask": i}, "ask": self.ask_row(i, "調べ", "sent"),
                                   "deliver": {"id": AskId(self.number()), "kind": "deliver", "ask": i, "status": "sent"}}
        self.add(logs, rows.get(kind, {"id": i, "kind": kind, "place": "/会社/調べ"}))

    # ---- いつも成り立つ条件 ----

    @invariant()
    def the_projection_says_what_happened(self) -> None:
        """どのタスクも消えず、状態は最後に起きた事と同じで、受けている部署は 1 つ。"""
        rows = self.rows()
        assert len(rows) == self.written, "2 つのログに書いた同じ行を 2 度数えたか、行が消えた"
        tasks = ledger.build(rows)["tasks"]
        assert {i: t["state"] for i, t in tasks.items()} == self.state
        assert {r["id"]: receiver(r) for r in ledger.open_asks(rows)} == {i: self.holder[i] for i in self.among(*OPEN)}
        for i in self.among(*OPEN):
            assert ledger.received_at(rows, i) == f"/会社/{self.holder[i]}"
            assert tasks[i]["to"]["name"] == self.holder[i]

    @invariant()
    def one_task_read_alone_is_in_the_same_state(self) -> None:
        """1 つのタスクだけを読む口（写しを作り直す側が使う）も、全部を組む射影と同じ状態を言う。"""
        rows = self.rows()
        for i, state in self.state.items():
            now = ledger.standing(rows, i)
            assert now is not None and now.state == state

    @invariant()
    def a_closed_task_stays_closed(self) -> None:
        for i, t in ledger.build(self.rows())["tasks"].items():
            assert self.closed.get(i, t["state"]) == t["state"], f"閉じたタスク {i} が {t['state']} に戻った"
            if not states.is_open(t["state"]):
                self.closed[i] = t["state"]

    @invariant()
    def the_tree_holds_every_task_once(self) -> None:
        view = ledger.build(self.rows())
        tasks = view["tasks"]
        assert {i: (t["parent"], t["parent_by"]) for i, t in tasks.items()} == self.parent
        assert {i: t["follows"] for i, t in tasks.items()} == self.follows
        assert sorted(view["roots"] + [c for t in tasks.values() for c in t["children"]]) == sorted(self.state)
        for i, t in tasks.items():
            assert t["open"] == any(self.state[j] in OPEN for j in self.below(tasks, i)), f"{i} の木の下に開いている物が在るかが違う"

    def below(self, tasks: dict[AskId, TaskView], top: AskId) -> set[AskId]:
        """top と、子と続きをたどって届く全部のタスク。"""
        seen: set[AskId] = set()
        stack = [top]
        while stack:
            j = stack.pop()
            if j not in seen:
                seen.add(j)
                stack += tasks[j]["children"] + tasks[j]["follows"]
        return seen


class ClaimMachine(RuleBasedStateMachine):
    """1 つのタスクを取る・延ばす・外す・期限が過ぎる・閉じるを、でたらめな順に行う。"""

    TASK = AskId("20261201-000001-000001")

    def __init__(self) -> None:
        super().__init__()
        self.clock, self.open, self.top = 1000, True, 0
        self.lease: Held | None = None   # lease は (取り手, fence, 期限)。top は今までの一番大きい fence
        self.rows: list[LogRow] = [{"id": self.TASK, "kind": "ask", "at": self.clock, "status": "sent", "from": party("窓口"),
                      "to": party("調べ", "path")}]

    def ask(self, op: ClaimOp, who: str, ttl: int | None = None, fence: int | None = None) -> tuple[int, Lease | None, LogRow | None]:
        """入口（api_core）と同じに答えを聞き、行が在れば足す。答えの番号と lease と、足した行を返す。時計は呼ぶ側が先に進めておく（同じ時刻の行の
        順は claim.sort_key が期限の早い順に決めるので、打った順と違うことがある）。"""
        mine = [r for r in self.rows if r["kind"] == claim.KIND]
        got = claim.decide(claim.Request(op, who, ttl, fence), claim.Target(self.open, None, mine), self.clock)
        if got["row"]:
            self.rows.append({**got["row"], "id": self.TASK})
        return got["code"], got["lease"], got["row"]

    def live(self) -> Held | None:
        """今の時刻に生きている lease。"""
        return self.lease if self.open and self.lease and self.clock < self.lease[2] else None

    @rule(who=WHO, ttl=TTL)
    def acquire(self, who: str, ttl: int) -> None:
        self.clock += 1
        held = self.live()
        code, lease, row = self.ask("acquire", who, ttl)
        assert (code == 200) == (self.open and (held is None or held[0] == who)), "取れるのは、開いていて、ほかの人が持っていないときだけ"
        if row:
            assert lease is not None, "取れたのに取り手が居ない"
            assert lease["fence"] > self.top, "前の取り手と同じ番号を渡した"
            self.lease, self.top = (who, lease["fence"], self.clock + ttl), lease["fence"]

    @precondition(lambda self: self.top)
    @rule(who=WHO, ttl=TTL, stale=st.booleans())
    def renew(self, who: str, ttl: int, stale: bool) -> None:
        self.clock += 1
        fence, held = max(1, self.top - stale), self.live()
        code, _, _ = self.ask("renew", who, ttl, fence)
        assert (code == 200) == (held is not None and held[:2] == (who, fence)), "延ばせるのは、生きている lease の持ち主が今の番号で頼んだときだけ"
        if code == 200:
            self.lease = who, fence, self.clock + ttl

    @precondition(lambda self: self.top)
    @rule(who=WHO, stale=st.booleans())
    def release(self, who: str, stale: bool) -> None:
        self.clock += 1
        fence, held = max(1, self.top - stale), self.live()
        _, _, row = self.ask("release", who, fence=fence)
        assert bool(row) == (held is not None and held[:2] == (who, fence)), "外せるのは、生きている lease の持ち主が今の番号で頼んだときだけ"
        if row:
            self.lease = None

    @rule(seconds=st.sampled_from([59, 60, 299, 300]))
    def pass_time(self, seconds: int) -> None:
        self.clock += seconds

    @precondition(lambda self: self.open and self.top > 1)
    @rule()
    def close(self) -> None:
        self.rows.append({"id": self.TASK, "kind": "withdrawn", "at": self.clock})
        self.open = False

    @invariant()
    def the_projection_shows_the_one_owner(self) -> None:
        lease, held = ledger.build(self.rows)["tasks"][self.TASK]["lease"], self.live()
        if held:
            assert lease is not None, "生きている取り手が射影に無い"
            assert (lease["claimant"], lease["fence"], lease["lease_expires_at"]) == held
        else:
            assert not claim.alive(lease, self.clock)
        assert self.open or lease is None
