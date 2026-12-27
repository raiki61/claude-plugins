"""順番待ち（wakequeue）を本物の一時のフォルダの上で動かす状態の機械（test_stateful.py が回す）。2 つの部署の順番待ちと、2 人の取り手。

比べる相手（模型）は、タスクごとの「今どこに在るか」と、渡す順の言葉どおりの決まりだけを持つ: 先頭に回した物が新しい順に先、ほかは最初に
積んだ順。ファイルの名前や鍵のことは知らない。"""

import os
import tempfile

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import wakequeue
from . import rmtree

PLACES = st.sampled_from(["甲", "乙"])
TAKERS = st.sampled_from(["甲の待ち受け", "回す会話"])
PICK = st.integers(0, 999)   # 当たるタスクのうち何番目か（余りで選ぶ）


class QueueMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.root = tempfile.mkdtemp(prefix="dispatch-queue-")
        self.inbox = os.path.join(self.root, "inbox")
        self.clock = 0
        self.asked = []    # 積んだ順のタスク番号
        self.lines = {"甲": set(), "乙": set()}   # 部署の順番待ちに在るはずのタスク
        self.front = {}    # タスク → 先頭に回した時刻
        self.hands = {}    # タスク → (取り手, 取った部署, 取った件)
        self.seen = {}     # 取り手 → find で見つけて、まだ取っていない件 (部署, 件)
        self.gone = set()  # 部署に渡し終えたタスク

    def teardown(self):
        rmtree(self.root)

    # ---- 模型 ----

    def place(self, name):
        return os.path.join(self.root, name, ".git")

    def expected(self, name):
        """渡す順: 先頭に回した物が新しい順に先、ほかは積んだ順。"""
        first = sorted((i for i in self.lines[name] if i in self.front), key=lambda i: -self.front[i])
        return first + [i for i in self.asked if i in self.lines[name] and i not in self.front]

    def waiting(self):
        return [(name, i) for name in self.lines for i in self.expected(name)]

    def give(self, taker, name, item):
        """取り手が取った。ほかの取り手が同じタスクを持っていないこと。"""
        assert item["id"] not in self.hands, f"{item['id']} を 2 人が持った"
        self.lines[name].remove(item["id"])
        self.hands[item["id"]] = (taker, name, item)

    def set_front(self, item):
        """書き戻した件の、先頭に回した時刻（件に書いてある物。書いていなければ積んだ順に戻る）。"""
        self.front.pop(item["id"], None)
        if "front" in item:
            self.front[item["id"]] = item["front"]

    # ---- 操作 ----

    @rule(name=PLACES)
    def enqueue(self, name):
        n = len(self.asked) + 1
        i = f"20261201-{n:06d}-{n:06x}"
        wakequeue.enqueue(self.inbox, self.place(name), {"id": i, "to": f"会社/{name}", "知らないフィールド": [n]})
        self.asked.append(i)
        self.lines[name].add(i)

    @rule(taker=TAKERS, name=PLACES)
    def take(self, taker, name):
        got, line = wakequeue.take(self.inbox, self.place(name)), self.expected(name)
        assert (got and got["id"]) == (line[0] if line else None), "先頭でない物を取った"
        if got:
            assert "path" not in got
            self.give(taker, name, got)

    @precondition(lambda self: self.waiting())
    @rule(taker=TAKERS, pick=PICK)
    def look(self, taker, pick):
        """--take・--withdraw の前半: 番号で見つける。取るまでの間に、ほかの取り手が先に取ることがある。"""
        name, i = self.waiting()[pick % len(self.waiting())]
        self.seen[taker] = name, wakequeue.find(self.inbox, i)

    @precondition(lambda self: self.seen)
    @rule(pick=PICK)
    def pull(self, pick):
        """--take・--withdraw の後半: 見つけた件を取る。取れるのは、まだその順番待ちに在るときだけ。"""
        taker = sorted(self.seen)[pick % len(self.seen)]
        name, item = self.seen.pop(taker)
        there = item["id"] in self.lines[name]
        assert wakequeue.pull(item) == there
        if there:
            self.give(taker, name, item)

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def give_back(self, pick):
        """渡せなかった件を戻す。find と pull で取った件（path を持つ）は put_back、take で取った件は同じ置き場に積み直す。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        _, name, item = self.hands.pop(i)
        if "path" in item:
            wakequeue.put_back(item)
        else:
            wakequeue.enqueue(self.inbox, self.place(name), item)
        self.lines[name].add(i)
        self.set_front(item)

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def hand_over(self, pick):
        """取った件を部署に渡し終えた。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        del self.hands[i]
        self.gone.add(i)

    @precondition(lambda self: self.waiting())
    @rule(pick=PICK)
    def first(self, pick):
        """--first: 1 件を取り、先頭に回した時刻を付けて戻す。"""
        name, i = self.waiting()[pick % len(self.waiting())]
        item = wakequeue.find(self.inbox, i)
        assert wakequeue.pull(item)
        self.clock += 1
        wakequeue.put_back({**item, "front": self.clock})
        self.front[i] = self.clock
        assert self.expected(name)[0] == i

    @precondition(lambda self: self.waiting())
    @rule(pick=PICK, to=PLACES)
    def move(self, pick, to):
        """--handover: 今の並びから読んだ 1 件を、宛先を書き直して移す。"""
        name, i = self.waiting()[pick % len(self.waiting())]
        item = next(q for q in wakequeue.queued(self.inbox, self.place(name)) if q["id"] == i)
        wakequeue.move(item, self.inbox, self.place(to), {**{k: v for k, v in item.items() if k != "path"}, "to": f"会社/{to}"})
        self.lines[name].remove(i)
        self.lines[to].add(i)

    # ---- いつも成り立つ条件 ----

    @invariant()
    def every_queue_is_in_order(self):
        for name in self.lines:
            assert [q["id"] for q in wakequeue.queued(self.inbox, self.place(name))] == self.expected(name)

    @invariant()
    def every_task_is_in_exactly_one_place(self):
        there = [q["id"] for name in self.lines for q in wakequeue.queued(self.inbox, self.place(name))] + list(self.hands) + list(self.gone)
        assert sorted(there) == self.asked

    @invariant()
    def find_agrees_with_the_queues_and_keeps_every_field(self):
        queued = {i: name for name, i in self.waiting()}
        for n, i in enumerate(self.asked, 1):
            got = wakequeue.find(self.inbox, i)
            assert (got is not None) == (i in queued)
            if got:
                assert (got["to"], got["知らないフィールド"]) == (f"会社/{queued[i]}", [n])
                assert os.path.dirname(got["path"]) == wakequeue.queue_dir(self.inbox, self.place(queued[i]))
