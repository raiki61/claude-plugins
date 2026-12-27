"""catchup --switch を、本物の git の一時のリポジトリの上で、でたらめな順の操作で動かす状態の機械（catchup-switch-case.py の any-order が回す）。

fork の PR 1 件のブランチへの切り替えに、途中で落ちる切り替え・設定を書けない切り替え・人の編集と commit・main に戻る・手で付けた追跡先・
ブランチの削除を混ぜる。比べる相手（模型）は、今のブランチ・ブランチごとの先端・未コミットの編集・追跡先の決まりだけを持つ。

守る事: 切り替えは、人の commit と未コミットの編集を失わず、編集が在れば移らない。切り替えに成功したブランチは追跡先が揃い、在る
追跡先（merge）は替わらない。操作の列は Hypothesis（https://hypothesis.readthedocs.io/en/latest/stateful.html ）が作り、崩れたら短く縮めた列を出す。"""
from __future__ import annotations

import os
import tempfile

import hypothesis
from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule, RuleBasedStateMachine, run_state_machine_as_test

from catchup_switch_fixtures import call, call_dying, current, git, head_at, instead_of_write, make_origin, make_repo, new_commit, node, NUM, read, tracking, write

BRANCH = "fork-feat"
PULL = f"refs/pull/{NUM}/head"


class SwitchMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.place = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.repo = make_repo(self.place.name)
        make_origin(self.place.name, self.repo)
        git(self.repo, "branch", "-q", "-D", *(b for b in self.tips() if b != "main"))
        self.head = new_commit(self.repo, "main", "on-fork")
        git(self.repo, "push", "-q", "origin", f"{self.head}:{PULL}")
        self.pr = node(self.repo, headRefName=BRANCH, headRepository={"nameWithOwner": "other/r"}, head=head_at(self.head))
        # ---- 模型 ----
        self.on = "main"
        self.want = self.tips()          # ブランチ → 先端の commit
        self.edited = False              # 追跡ファイル a.txt に未コミットの編集が在るか
        self.text = ""                   # その編集の中身
        self.merge = ""                  # 追跡先の merge。まだ揃っていなければ ""
        self.count = 0                   # 編集の中身と、手で付ける追跡先の名前を毎回変える数

    def teardown(self) -> None:
        self.place.cleanup()

    def tips(self) -> dict[str, str]:
        rows = git(self.repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/").splitlines()
        return {name: oid for name, oid in (row.split() for row in rows)}

    def move(self) -> bool:
        """切り替えの後の模型。PR のブランチに居るか（編集が在れば移らない）。"""
        if self.on != BRANCH and self.edited:
            return False
        self.on = BRANCH
        self.want.setdefault(BRANCH, self.head)
        return True

    # ---- 操作 ----

    @rule()
    def switch(self) -> None:
        out, on = call(self.repo, self.pr)
        moved = self.move()
        assert on == (BRANCH if moved else None), out
        if moved:
            self.merge = self.merge or PULL

    @rule(writes=st.integers(0, 2))
    def switch_dies(self, writes: int) -> None:
        """追跡先を書いている途中で落ちる。書く物が在る回だけ落ちる。"""
        died = call_dying(self.repo, self.pr, writes)
        assert died == (self.move() and not self.merge)

    @rule()
    def switch_while_another_writes_the_config(self) -> None:
        lock = write(self.repo, os.path.join(".git", "config.lock"), "")
        try:
            out, _ = call(self.repo, self.pr)
        finally:
            os.remove(lock)
        assert (f"branch.{BRANCH}.remote" in out) == (self.move() and not self.merge), out

    @rule(nth=st.integers(0, 2))
    def switch_with_one_failed_write(self, nth: int) -> None:
        """追跡先の書き込みの 1 個だけが失敗する（ほかの処理が設定の錠を持っていたのが、その間だけだった）。"""
        with instead_of_write(nth, lambda: None):
            out, _ = call(self.repo, self.pr)
        assert (f"branch.{BRANCH}." in out) == (self.move() and not self.merge), out

    @rule()
    def edit(self) -> None:
        self.count += 1
        self.text = f"編集 {self.count}\n"
        write(self.repo, "a.txt", self.text)
        self.edited = True

    @precondition(lambda self: self.edited)
    @rule(keep=st.booleans())
    def settle(self, keep: bool) -> None:
        """未コミットの編集を commit するか捨てる。"""
        git(self.repo, *(("commit", "-q", "-am", "mine") if keep else ("checkout", "-q", "--", "a.txt")))
        self.edited = False
        if keep:
            self.want[self.on] = git(self.repo, "rev-parse", "HEAD")

    @precondition(lambda self: self.on == BRANCH and not self.edited)
    @rule()
    def go_home(self) -> None:
        git(self.repo, "switch", "-q", "main")
        self.on = "main"

    @precondition(lambda self: BRANCH in self.want)
    @rule()
    def track_by_hand(self) -> None:
        self.count += 1
        self.merge = f"refs/heads/mine-{self.count}"
        git(self.repo, "config", f"branch.{BRANCH}.merge", self.merge)

    @precondition(lambda self: self.on == "main" and BRANCH in self.want)
    @rule()
    def delete(self) -> None:
        git(self.repo, "branch", "-q", "-D", BRANCH)
        del self.want[BRANCH]
        self.merge = ""

    # ---- いつも成り立つ事 ----

    @invariant()
    def nothing_of_mine_is_lost(self) -> None:
        assert (current(self.repo), self.tips()) == (self.on, self.want)
        assert git(self.repo, "status", "--porcelain") == ("M a.txt" if self.edited else "")
        if self.edited:
            assert read(self.repo, "a.txt") == self.text

    @invariant()
    def the_tracking_is_whole_or_not_yet_there(self) -> None:
        remote, push, merge = tracking(self.repo, BRANCH)
        assert merge == self.merge
        assert merge != PULL or (remote, push) == ("origin", "origin")


def run() -> None:
    """いつも同じ列（derandomize）で回す。1 手ごとに git を十数回起動するので、回数は少なめにする。時間の線は見ない（CI の遅い回で赤くしない）。"""
    run_state_machine_as_test(SwitchMachine, settings=hypothesis.settings(
        max_examples=15, stateful_step_count=15, derandomize=True, deadline=None, database=None,
        suppress_health_check=[hypothesis.HealthCheck.too_slow]))
