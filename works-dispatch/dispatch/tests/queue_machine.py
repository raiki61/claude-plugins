"""順番待ち（wakequeue）を本物の一時のフォルダの上で動かす状態の機械（test_stateful.py が回す）。2 つの部署の順番待ちと、同じ件を
同時に扱う 3 人。どのコマンドも「件を見つける（look）」と「変える（pull・first・note・move）」の 2 つの操作に分け、間にほかの人の操作が
挟まる列も作る。

比べる相手（模型）は、タスクごとの「今どこに在るか」と、渡す順の言葉どおりの決まりだけを持つ: 先頭に回した物が新しい順に先、ほかは最初に
積んだ順。足し（--note）は打った数だけ付いている。ファイルの名前や鍵のことは知らない。"""

import os
import tempfile
import typing

from taskcore.ids import AskId
from gitcore import GitDir
from taskcore.logs import InboxDir
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import wakequeue
from . import rmtree
from .typed import given

PLACES = st.sampled_from(["甲", "乙"])
ACTORS = st.sampled_from(["待ち受け", "回す会話", "引き継ぐ会話"])
PICK = st.integers(0, 999)   # 当たるタスクのうち何番目か（余りで選ぶ）


class QueueMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.root = tempfile.mkdtemp(prefix="dispatch-queue-")
        self.inbox = InboxDir(os.path.join(self.root, "inbox"))
        self.clock = 0
        self.asked: list[str] = []    # 積んだ順のタスク番号
        self.lines: dict[str, set[str]] = {"甲": set(), "乙": set()}   # 部署の順番待ちに在るはずのタスク
        self.front: dict[str, int] = {}    # タスク → 先頭に回した時刻
        self.added: dict[str, list[str]] = {}    # タスク → 付いているはずの足し
        self.hands: dict[str, tuple[str, wakequeue.Found]] = {}    # 取ったタスク → (取った部署, 取った件)
        self.seen: dict[str, tuple[str, wakequeue.Found]] = {}     # 人 → 見つけて、まだ変えていない件 (部署, 件)
        self.gone: set[str] = set()  # 部署に渡し終えたか、中止したタスク

    def teardown(self) -> None:
        rmtree(self.root)

    # ---- 模型 ----

    def place(self, name: str) -> GitDir:
        return GitDir(os.path.join(self.root, name, ".git"))

    def expected(self, name: str) -> list[str]:
        """渡す順: 先頭に回した物が新しい順に先、ほかは積んだ順。"""
        first = sorted((i for i in self.lines[name] if i in self.front), key=lambda i: -self.front[i])
        return first + [i for i in self.asked if i in self.lines[name] and i not in self.front]

    def waiting(self) -> list[tuple[str, str]]:
        return [(name, i) for name in self.lines for i in self.expected(name)]

    def check_body(self, item: wakequeue.Item) -> None:
        """件の中身が、それまでに打った書き換えを全部持つ。"""
        i = item["id"]
        assert (item.get("front"), item.get("added", [])) == (self.front.get(i), self.added.get(i, [])), "書き換えが消えた"
        assert dict(item)["知らないフィールド"] == [self.asked.index(i) + 1]

    # ---- 操作 ----

    @rule(name=PLACES)
    def enqueue(self, name: str) -> None:
        n = len(self.asked) + 1
        i = AskId(f"20261201-{n:06d}-{n:06x}")
        # 前の版か先の版の書いたフィールドの在る件。形（Item）に無いので、形を名指して渡す
        wakequeue.enqueue(self.inbox, self.place(name), typing.cast("wakequeue.Item", {"id": i, "to": f"会社/{name}", "知らないフィールド": [n]}))
        self.asked.append(i)
        self.lines[name].add(i)

    @precondition(lambda self: self.waiting())
    @rule(who=ACTORS, pick=PICK)
    def look(self, who: str, pick: int) -> None:
        """どのコマンドも、まず件を見つける。変えるまでの間に、ほかの人の操作が何度でも挟まる。"""
        name, i = self.waiting()[pick % len(self.waiting())]
        self.seen[who] = name, given(wakequeue.find(self.inbox, AskId(i)))

    def looked(self, pick: int) -> tuple[str, wakequeue.Found, bool]:
        """見つけておいた件のうち 1 つ: (見つけた部署, 件, まだその順番待ちに在るか)。"""
        who = sorted(self.seen)[pick % len(self.seen)]
        name, item = self.seen.pop(who)
        return name, item, item["id"] in self.lines[name]

    @precondition(lambda self: self.seen)
    @rule(pick=PICK)
    def pull(self, pick: int) -> None:
        """待ち受け・--take・--withdraw: 見つけた件を取る。取った件は、見つけた時でなく取った時の中身。"""
        name, item, there = self.looked(pick)
        got = wakequeue.pull(item)
        assert (got is not None) == there
        if got:
            i = got["id"]
            assert i not in self.hands, f"{i} を 2 人が持った"
            self.check_body(got)
            self.lines[name].remove(i)
            self.hands[i] = name, got

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def give_back(self, pick: int) -> None:
        """--take --ask で頼み直せなかった件を戻す。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        name, item = self.hands.pop(i)
        wakequeue.put_back(item)
        self.lines[name].add(i)

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def settle(self, pick: int) -> None:
        """取った件を部署に渡し終えたか、中止した。もう順番待ちには戻らない。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        del self.hands[i]
        self.gone.add(i)

    @precondition(lambda self: self.seen)
    @rule(pick=PICK)
    def first(self, pick: int) -> None:
        """--first: 見つけた件に、先頭に回した時刻を付ける。"""
        name, item, there = self.looked(pick)
        self.clock += 1
        assert bool(wakequeue.edit(item, lambda now: {**now, "front": self.clock})) == there
        if there:
            self.front[item["id"]] = self.clock
            assert self.expected(name)[0] == item["id"]

    @precondition(lambda self: self.seen)
    @rule(pick=PICK)
    def note(self, pick: int) -> None:
        """--note: 見つけた件に足しを 1 つ添える。"""
        _, item, there = self.looked(pick)
        self.clock += 1
        assert bool(wakequeue.edit(item, lambda now: {**now, "added": [*(now.get("added") or []), f"足し {self.clock}"]})) == there
        if there:
            self.added.setdefault(item["id"], []).append(f"足し {self.clock}")

    @precondition(lambda self: self.seen)
    @rule(pick=PICK, to=PLACES)
    def move(self, pick: int, to: str) -> None:
        """--handover: 見つけた件を、宛先を書き直して移す。"""
        name, item, there = self.looked(pick)
        assert bool(wakequeue.move(item, self.inbox, self.place(to), lambda now: {**now, "to": f"会社/{to}"})) == there
        if there:
            self.lines[name].remove(item["id"])
            self.lines[to].add(item["id"])

    # ---- いつも成り立つ条件 ----

    @invariant()
    def every_queue_is_in_order(self) -> None:
        for name in self.lines:
            assert [q["id"] for q in wakequeue.queued(self.inbox, self.place(name))] == self.expected(name)

    @invariant()
    def every_task_is_in_exactly_one_place(self) -> None:
        there = [q["id"] for name in self.lines for q in wakequeue.queued(self.inbox, self.place(name))] + list(self.hands) + list(self.gone)
        assert sorted(there) == self.asked

    @invariant()
    def find_agrees_with_the_queues_and_no_change_is_lost(self) -> None:
        queued = {i: name for name, i in self.waiting()}
        for i in self.asked:
            got = wakequeue.find(self.inbox, AskId(i))
            assert (got is not None) == (i in queued)
            if got:
                self.check_body(got)
                assert got["to"] == f"会社/{queued[i]}"
                assert os.path.dirname(got["path"]) == wakequeue.queue_dir(self.inbox, self.place(queued[i]))
