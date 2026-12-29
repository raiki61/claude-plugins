"""順番待ちのタスクを、新しく立てる部署へ頼み直す（--take --ask）状態の機械（test_stateful.py が回す）。部署を立てる道（deptstart）は本物で、
端末と会話の起動・一覧と git が偽物。起動の結末（始まる・窓につなげない・始まらない・属性を書けない・会話の一覧を読めない）を、でたらめな順で動かす。

比べる相手（模型）は、タスクごとの「どの部署が持つか（無ければ元の順番待ち）」だけを持つ。どの操作の後も、タスクを進める所は 1 つだけ:
順番待ちに在るか、そのタスクを最初の文で受けた会話が 1 つ在るかのどちらか。作業場の属性とログも同じ答えを出す。"""

from __future__ import annotations

import time
import typing

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import claudex
import gitx
import herdr
import wakequeue
from nodes import deliver
from taskcore import ledger
from taskcore.ids import AskId
from .typed import given
from .worlds import FlowWorld

if typing.TYPE_CHECKING:
    from porttypes import Session

STARTS, UNSEEN, DIES, UNMARKED, UNLISTED = "始まる", "窓につなげない", "始まらない", "属性を書けない", "始まるが、会話の一覧を読めない"
ENDS = st.sampled_from([STARTS, UNSEEN, DIES, UNMARKED, UNLISTED])
REACHED = (STARTS, UNSEEN, UNLISTED)   # 会話が始まり、タスクが部署に届く結末
PICK = st.integers(0, 999)   # 当たる物のうち何番目か（余りで選ぶ）


class Scene(FlowWorld):
    """順番待ちを持つ部署「調べ」と、起動の結末を選べる場。"""

    end = STARTS   # 次の起動の結末
    begun = False   # その起動のコマンドを走らせたか

    def runTest(self) -> None:
        """試験は持たない（unittest.TestCase を、名前を渡さずに作るため）。"""

    def setUp(self) -> None:
        super().setUp()
        self.shape('[[roles]]\nname = "調べ役"\n[[roles]]\nname = "作業"\n')
        self.ports.now = time.time   # ログの行を、書いた順の時刻にする
        self.launched: dict[str, tuple[str, str]] = {}   # 作業場 → (起動の結末, 走らせたコマンド)
        self.running, self.typing_in, self.talks = self.ports.run_account, self.ports.term.run, self.ports.list_sessions
        self.marking = self.g.set_worktree_attr
        self.ports.run_account, self.ports.term.run = self.begin, self.type_in
        self.ports.list_sessions = self.listed
        self.g.set_worktree_attr = self.mark

    def mark(self, cwd: str, name: str, value: str) -> None:
        if self.end == UNMARKED and name == "ask":
            raise gitx.GitError("could not lock config file")
        self.marking(cwd, name, value)

    def begin(self, line: str, cwd: str) -> tuple[bool, str]:
        """起動のコマンドを走らせる。始まらない結末なら、claude が断る。"""
        self.launched[cwd], self.begun = (self.end, line), True
        return (False, "Workspace not trusted.") if self.end == DIES else self.running(line, cwd)

    def type_in(self, pane: str, command: str) -> None:
        if self.end == UNSEEN and " attach " in command:
            raise herdr.Error(["herdr", "pane", "run"], "pane_not_found")
        self.typing_in(pane, command)

    def listed(self, config_dir: str | None, include_done: bool = False) -> list[Session]:
        if self.end == UNLISTED and self.begun:
            raise claudex.Error("一覧が時間切れ")
        return self.talks(config_dir, include_done) + self.ports.background(config_dir)


class StartMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.scene = Scene()
        self.scene.setUp()
        self.holder: dict[AskId, str | None] = {}   # タスク → 持つ部署のブランチ。元の順番待ちに在れば None
        self.tried = 0   # 頼み直した回数（部署の名前とブランチを、回ごとに替える）

    def teardown(self) -> None:
        self.scene.doCleanups()

    def queued(self) -> list[AskId]:
        return [q["id"] for q in wakequeue.queued(self.scene.inbox, self.scene.g.admin_dir(self.scene.place))]

    def hand_on(self, task: AskId, end: str) -> tuple[int | None, str]:
        """--take <タスク> --ask 作業 で、結末 end の新しい部署へ頼み直す。(終了の値, 部署のブランチ)。"""
        self.tried += 1
        branch = f"b/{self.tried}"
        self.scene.end, self.scene.begun = end, False
        try:
            rc, _ = self.scene.main(self.scene.src, "--take", task, "--ask", "作業", "--task", f"作業{self.tried}", "--branch", branch)
        finally:
            self.scene.end = STARTS
        return rc, branch

    # ---- 操作 ----

    @precondition(lambda self: len(self.holder) < 3)
    @rule()
    def ask(self) -> None:
        """立っている部署「調べ」の順番待ちに、タスクを 1 つ積む。"""
        self.scene.expect(0, self.scene.src, "--ask", "調べ", "--text", f"{len(self.holder) + 1} つ目のタスク")
        [new] = [i for i in self.queued() if i not in self.holder]
        self.holder[new] = None

    @precondition(lambda self: None in self.holder.values())
    @rule(pick=PICK, end=ENDS)
    def start_a_department(self, pick: int, end: str) -> None:
        """順番待ちのタスクを、新しい部署へ頼み直す。届かない結末なら、元の順番待ちに残る。"""
        waiting = [i for i, held in self.holder.items() if held is None]
        task = waiting[pick % len(waiting)]
        rc, branch = self.hand_on(task, end)
        assert (rc == 0) == (end in (STARTS, UNLISTED))   # 一覧を読めなくても、claude が出した id で始まったと分かり、窓に開ける
        if end in REACHED:
            self.holder[task] = branch

    @precondition(lambda self: any(self.holder.values()))
    @rule(pick=PICK)
    def start_another_for_a_task_a_department_holds(self, pick: int) -> None:
        """部署が持つタスクは、もう 1 度頼み直せない。"""
        held = [i for i, branch in self.holder.items() if branch]
        before = len(self.scene.launched)
        rc, _ = self.hand_on(held[pick % len(held)], STARTS)
        assert (rc, len(self.scene.launched)) == (2, before)

    # ---- いつも成り立つ条件 ----

    @invariant()
    def every_task_is_worked_on_in_exactly_one_place(self) -> None:
        texts = [command for end, command in self.scene.launched.values() if end in REACHED]
        for i, branch in self.holder.items():
            assert self.queued().count(i) == (branch is None)
            assert sum(i in text for text in texts) == (branch is not None), "2 つの会話が同じタスクを受けたか、誰も受けていない"

    @invariant()
    def the_places_and_the_ledger_name_the_same_holder(self) -> None:
        tasks = ledger.build(deliver.records(self.scene.inbox))["tasks"]
        marked = {w["branch"]: self.scene.ports.attrs(w["path"]).ask for w in self.scene.g.listed_worktrees(self.scene.src)}
        assert {branch: i for branch, i in marked.items() if i} == {branch: i for i, branch in self.holder.items() if branch}
        for i, branch in self.holder.items():
            assert tasks[i]["state"] == ("working" if branch else "queued")
            if branch:
                assert given(tasks[i]["to"])["name"] == f"作業{branch.removeprefix('b/')}"
