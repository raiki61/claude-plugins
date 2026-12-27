"""順番待ち（wakequeue）を本物の一時のフォルダの上で動かす状態の機械（test_stateful.py が回す）。2 つの部署の順番待ちと、同じ件を
同時に扱う 3 人。どのコマンドも「件を見つける（look）」と「変える（take・hand_on・withdraw・first・note・move）」の 2 つの操作に分け、間にほかの人の操作が
挟まる列も作る。

処理が落ちる操作（die_…）も混ぜる。子の処理で同じ操作を動かし、ファイルの名前を替えるか消す書き込みの前か後のどれかで、後始末をさせずに
終わらせる（書いた直後・2 つの書き込みの間）。残った処理が次に順番待ちを読んだときに、件が消えず、2 か所に無いことを見る。

比べる相手（模型）は、タスクごとの「今どこに在るか」と、渡す順の言葉どおりの決まりだけを持つ: 先頭に回した物が新しい順に先、ほかは最初に
積んだ順。足し（--note）は打った数だけ付いている。ファイルの名前や鍵のことは知らない。"""

from __future__ import annotations

import os
import tempfile
import typing
from unittest import mock

from taskcore.ids import AskId
from gitcore import GitDir
from taskcore.logs import InboxDir
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import wakequeue
from . import rmtree
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

PLACES = st.sampled_from(["甲", "乙"])
ACTORS = st.sampled_from(["待ち受け", "回す会話", "引き継ぐ会話"])
PICK = st.integers(0, 999)   # 当たるタスクのうち何番目か（余りで選ぶ）
WRITES = st.integers(0, 2)   # 落ちるまでに済む書き込みの数（どの操作も、書き込みは 2 回まで）
WRITES_3 = st.integers(0, 3)   # 書き込みが 3 回の操作の物
CAN_DIE = hasattr(os, "fork")   # Windows には、途中で落ちる子の処理を今の状態から作る口が無い


def die_after(writes: int, work: Callable[[], object]) -> None:
    """work を子の処理で動かし、名前を替えるか消す書き込みを writes 回した後、次の書き込みの手前で終わらせる（OS が錠を外すほかは、何の
    後始末もしない）。書き込みが足りなければ最後まで動く。work の例外は、この処理の誤りにする。"""
    pid = os.fork()
    if pid == 0:
        left = [writes]

        def counted(real: Callable[..., None]) -> Callable[..., None]:
            def write(*args: object, **kw: object) -> None:
                if left[0] == 0:
                    os._exit(0)
                left[0] -= 1
                real(*args, **kw)
            return write
        code = 1
        try:
            with mock.patch.object(os, "replace", counted(os.replace)), mock.patch.object(os, "unlink", counted(os.unlink)):
                work()
            code = 0
        finally:
            os._exit(code)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0, "落とす操作が、落ちる前に例外で終わった"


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
        self.to: dict[str, str] = {}   # タスク → 件に書いてある宛先の部署
        self.hands: dict[str, tuple[str, wakequeue.Held, AbstractContextManager[object]]] = {}    # 手元のタスク → (取った部署, 取った件, 手元に持つ間の文脈)
        self.seen: dict[str, tuple[str, wakequeue.Found]] = {}     # 人 → 見つけて、まだ変えていない件 (部署, 件)
        self.gone: set[str] = set()  # 部署に渡し終えたか、中止したタスク

    def teardown(self) -> None:
        for _, _, holding in self.hands.values():
            holding.__exit__(None, None, None)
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
        self.to[i] = name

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
    def take(self, pick: int) -> None:
        """待ち受け・--take: 見つけた件を、渡す間だけ手元に取る。取った件は、見つけた時でなく取った時の中身。"""
        name, item, there = self.looked(pick)
        holding = wakequeue.hold(item)
        got = holding.__enter__()
        assert (got is not None) == there
        if got is None:
            holding.__exit__(None, None, None)
            return
        i = got.item["id"]
        assert i not in self.hands, f"{i} を 2 人が持った"
        self.check_body(got.item)
        self.lines[name].remove(i)
        self.hands[i] = name, got, holding

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def give_back(self, pick: int) -> None:
        """部署に渡せなかった件を戻す（--take --ask で頼み直せなかった・属性を書けなかった）。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        name, _, holding = self.hands.pop(i)
        holding.__exit__(None, None, None)
        self.lines[name].add(i)

    @precondition(lambda self: self.hands)
    @rule(pick=PICK)
    def hand_over(self, pick: int) -> None:
        """手元の件を部署に渡し終えた。もう順番待ちには戻らない。"""
        i = sorted(self.hands)[pick % len(self.hands)]
        _, held, holding = self.hands.pop(i)
        held.handed()
        holding.__exit__(None, None, None)
        self.gone.add(i)

    def requeue(self, item: wakequeue.Found, to: str, told: bool = True) -> None:
        """--take --ask: 件を手元に取り、部署 to の順番待ちに積む。told が偽なら、積んだ直後に例外で抜けた形（積んだことを知らせない）。"""
        with wakequeue.hold(item) as held:
            if held:
                now = typing.cast("wakequeue.Item", {k: v for k, v in held.item.items() if k != "path"})
                wakequeue.enqueue(self.inbox, self.place(to), {**now, "to": f"会社/{to}"})
                if told:
                    held.requeued()

    def requeued(self, name: str, i: AskId, to: str) -> None:
        self.lines[name].remove(i)
        self.lines[to].add(i)
        self.to[i] = to

    @precondition(lambda self: self.seen)
    @rule(pick=PICK, to=PLACES, told=st.booleans())
    def hand_on(self, pick: int, to: str, told: bool) -> None:
        """--take --ask: 見つけた件を、ほかの部署の順番待ちへ頼み直す。積んだ後に例外で抜けても、件は積んだ先にだけ在る。"""
        name, item, there = self.looked(pick)
        self.requeue(item, to, told)
        if there:
            self.requeued(name, item["id"], to)

    @precondition(lambda self: CAN_DIE and self.seen)
    @rule(pick=PICK, to=PLACES, writes=WRITES_3)
    def die_handing_on(self, pick: int, to: str, writes: int) -> None:
        """--take --ask が落ちる。積む前に落ちれば元の場所に、積んだ後に落ちれば積んだ先にだけ在る。"""
        name, item, there = self.looked(pick)
        die_after(writes, lambda: self.requeue(item, to))
        if there and writes >= 2:
            self.requeued(name, item["id"], to)

    @precondition(lambda self: self.seen)
    @rule(pick=PICK)
    def withdraw(self, pick: int) -> None:
        """--withdraw: 見つけた件を中止する。"""
        name, item, there = self.looked(pick)
        assert (wakequeue.pull(item) is not None) == there
        if there:
            self.lines[name].remove(item["id"])
            self.gone.add(item["id"])

    @precondition(lambda self: CAN_DIE and self.seen)
    @rule(pick=PICK, writes=WRITES)
    def die_handing(self, pick: int, writes: int) -> None:
        """部署に渡す処理が落ちる。手元から消すところまで済んでいなければ、件は元の場所に戻る。"""
        name, item, there = self.looked(pick)

        def hand() -> None:
            with wakequeue.hold(item) as held:
                if held:
                    held.handed()
        die_after(writes, hand)
        if there and writes == 2:
            self.lines[name].remove(item["id"])
            self.gone.add(item["id"])

    @precondition(lambda self: CAN_DIE and self.seen)
    @rule(pick=PICK, writes=WRITES)
    def die_giving_back(self, pick: int, writes: int) -> None:
        """渡せなかった件を戻す処理が落ちる。どこで落ちても、件は元の場所に在る。"""
        _, item, _ = self.looked(pick)

        def give_back() -> None:
            with wakequeue.hold(item):
                pass
        die_after(writes, give_back)

    @precondition(lambda self: CAN_DIE and self.seen)
    @rule(pick=PICK, to=PLACES, writes=WRITES)
    def die_moving(self, pick: int, to: str, writes: int) -> None:
        """--handover が落ちる。宛先を書き直した所で落ちれば件は前の部署に残り、打ち直した --handover が移す。"""
        name, item, there = self.looked(pick)
        die_after(writes, lambda: wakequeue.move(item, self.inbox, self.place(to), lambda now: {**now, "to": f"会社/{to}"}))
        if there and writes >= 1:
            self.to[item["id"]] = to
        if there and writes == 2:
            self.lines[name].remove(item["id"])
            self.lines[to].add(item["id"])

    @precondition(lambda self: CAN_DIE and self.seen)
    @rule(pick=PICK, writes=WRITES)
    def die_noting(self, pick: int, writes: int) -> None:
        """--note が落ちる。足しは、付いたか付いていないかのどちらか。"""
        _, item, there = self.looked(pick)
        self.clock += 1
        die_after(writes, lambda: wakequeue.edit(item, lambda now: {**now, "added": [*(now.get("added") or []), f"足し {self.clock}"]}))
        if there and writes >= 1:
            self.added.setdefault(item["id"], []).append(f"足し {self.clock}")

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
            self.to[item["id"]] = to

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
                assert got["to"] == f"会社/{self.to[i]}"
                assert os.path.dirname(got["path"]) == wakequeue.queue_dir(self.inbox, self.place(queued[i]))
