"""部署の成果をメインブランチに入れる（入口の --land。landing.py とそこから分けた landgate.py・landplace.py・landbatch.py・landafter.py・landtidy.py、nodes/land.py）。

判断の筋（ゲートの結果・push の断り・メインブランチが先に進んだ・部署に頼む文など）は、git の偽物（fakegit.FakeGit を ports.git に渡す。
FakeWorld・FakePorts）で試す。本物の git は、git との境目を確かめる試験（World・Ports）だけで使う: リベースとぶつかりの解き方・
代表の clone の書きかけとフック・属性の書き読み・片付け・束の一時の worktree・diff と blame の字の読み方。境目の試験は、一時の
フォルダに、GitHub に見立てた裸のリポジトリと、それを origin にした元の clone と、部署の worktree を作る。
本物の GitHub と本物の main には触らない。herdr と gh は偽物にする（gh の偽物は、ゲートの CI の結果を試験が決める）。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import subprocess
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from .portstubs import swap
from . import DISPATCH  # noqa: F401
import gitx
import landafter
import landgate
import landing
from config import Repo
from nodes import land, landrebase, provision
from ports import chat, term

from . import scratch, write
from .land_cases import git, commit, World, FakeGh, Ports, FakeWorld, FakePorts, no_fold, LandCase, CI_RULES, CI_FILES, StuckLocalMain
from .typed import info as info_of, noted, place

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cleantypes import DeptRow, KeepReason
    from companytypes import AfterCall
    from porttypes import BranchPr, RemovedPlace


def dept_row(path: str, branch: str, removable: bool, reason: KeepReason | None = None, *, name: str | None = None, pr_head: str | None = None) -> DeptRow:
    """部署の行 1 つ（clean.departments の 1 件）。"""
    return {"path": path, "branch": branch, "name": name, "account": None, "session": None, "config_dir": None, "state": "none", "pid": None,
            "pr_head": pr_head, "removable": removable, "reason": reason, "waiting": [], "former": []}


class Decide(unittest.TestCase):
    """landing.decide は、決まりと読んだ先頭だけから、することを決める（空打ちと本当の流れが同じ答えを使う）。"""

    def plan(self, extra: str = "", **tips: bool) -> landing.Plan:
        rules = land.read_rules("/c.toml", None, CI_RULES + extra)
        self.assertEqual(rules["problems"], [])
        return landing.decide(rules, landing.Tips("h", "b", **tips))

    def test_the_step_follows_from_where_the_two_tips_stand(self) -> None:
        self.assertEqual(self.plan().step, "gate")
        self.assertEqual(self.plan(behind=True).step, "rebase")
        self.assertEqual(self.plan(landed=True).step, "landed")
        pr = land.read_rules("/c.toml", None, '[land]\nmode = "pr"\n')
        self.assertEqual(landing.decide(pr, landing.Tips("h")).step, "offer-pr")

    def test_the_plan_carries_the_queue_the_batch_limit_and_the_signals(self) -> None:
        plain = self.plan()
        self.assertEqual((plain.queue, plain.batch, plain.after), (None, 1, []))
        full = self.plan('queue = "q"\nbatch = 3\n[[land.after]]\nrole = "r"\ntool = "t"\n')
        self.assertEqual((full.queue, full.batch, full.after), ("q", 3, [{"role": "r", "tool": "t", "input": {}}]))


class FastForwardAfterCi(LandCase):
    def test_green_and_main_is_ancestor_fast_forwards_main_and_drops_the_gate_branch(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        gh = FakeGh()
        ports = FakePorts(w, gh)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertEqual(gh.seen, ("release/a", head))
        self.assertFalse(w.has("release/a"), "入れた後もゲートのブランチが origin に残っている")
        self.assertEqual(w.g.local["main"], head, "ローカルのメインブランチが fast-forward されていない")
        self.assertEqual(self.told, [])
        self.assertEqual(w.g.attrs[w.dept]["base"], head, "入れた後のメインブランチを、次の書き換えのゲートの位置にする")

    def test_landed_department_branch_is_dropped_from_origin(self) -> None:
        # --land は PR をマージせずにメインブランチを進めるので、GitHub は部署のブランチを消さない。入れた後に --land が消す（タスク番号 9536d9）
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertFalse(w.has("feat/a"))
        self.assertIn("origin の feat/a を消した", out)

    def test_department_branch_stays_on_origin_with_an_open_pr_or_commits_not_landed(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        gh = FakeGh(open_pr={"number": 5, "state": "OPEN", "head_sha": head, "base": "main", "url": "https://pr/5"})
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("このブランチから開いた PR #5 が在るので残した", out)

        # 積み重ねた PR のマージ先: 消すと GitHub がその PR を閉じる
        w = FakeWorld(scratch(dir=self.tmp), CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        gh = FakeGh(pulls=[{"number": 7, "state": "OPEN", "head_sha": "0" * 40, "base": "feat/a", "url": "https://pr/7"}])
        gh.pr_for_branch = lambda repo, branch, *, env=None, base=None: None   # feat/a から開いた PR は無い
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("このブランチをマージ先にした開いた PR #7 が在る", out)

        w = FakeWorld(scratch(dir=self.tmp), CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        more = w.g.push_origin("feat/a", {"c.txt": "c\n"}, "ほかの clone の作業")   # 入れる物に含まれない commit が origin に在る
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0, out)
        self.assertEqual((w.origin("main"), w.origin("feat/a")), (head, more))
        self.assertIn("メインブランチに入っていないので残した", out)

    def test_waits_until_the_run_appears(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        gh = FakeGh(appear=3)
        code, out = self.land(w, FakePorts(w, gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.asked, 5)   # 現れるまでの 4 回と、待ち終えた後に遅れて載る run が無いかを見る 1 回

    def test_gate_without_ci_for_its_branch_stops_before_pushing(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": CI_RULES})
        before = w.origin("main")
        w.work()
        gh = FakeGh()
        code, out = self.land(w, FakePorts(w, gh))
        self.assertEqual(code, 1)
        self.assertIn("CI が起きない", out)
        self.assertFalse(w.has("release/a"))
        self.assertEqual(w.origin("main"), before)
        self.assertEqual(gh.asked, 0)

    def test_gate_branch_that_names_the_department_branch_stops(self) -> None:
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "feat/*"\n'})
        head = w.work()
        w.g.push(w.dept, head, "feat/a")
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 1)
        self.assertIn("部署のブランチと同じ名前", out)
        self.assertEqual(w.origin("feat/a"), head)

    def test_refused_push_without_main_moving_stops_without_asking(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        before = w.origin("main")
        w.work()
        ports = FakePorts(w)
        real = w.g.push

        def push(cwd: str, sha: str, ref: str, force: bool = False) -> None:
            if ref == "main":
                raise gitx.GitError("protected branch")
            real(cwd, sha, ref, force)
        with swap(w.g, "push", w.g.push)(push):
            code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertIn("push が断られた", out)
        self.assertEqual(self.told, [])
        self.assertEqual(w.origin("main"), before)

    def test_refused_push_because_main_moved_rebases_and_runs_the_gate_again(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w)
        real = w.g.push
        refused: list[int] = []

        def push(cwd: str, sha: str, ref: str, force: bool = False) -> None:
            if ref == "main" and not refused:
                refused.append(1)
                w.move_main()   # ほかの処理が先に push した
                raise gitx.GitError("rejected (fetch first)")
            real(cwd, sha, ref, force)
        with swap(w.g, "push", w.g.push)(push):
            code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("リベースしたブランチで、ゲートから回し直す", out)
        self.assertEqual(w.log(2), ["部署の作業", "ほかの部署"])
        self.assertEqual(self.told, [])

    def test_the_after_signal_is_called_once_after_the_push_with_the_department_attrs(self) -> None:
        rules = CI_RULES + '[[land.after]]\nrole = "r"\ntool = "t"\n'
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": rules})
        head = w.work()
        calls: list[tuple[Sequence[AfterCall], str, str | None, str, dict[str, object]]] = []

        def after(rules: Sequence[AfterCall], source: str, attrs: Attrs, members: Sequence[Attrs] | None = None, **kw: object) -> list[str]:
            calls.append((rules, source, attrs.name, w.origin("main"), kw if members is None else {**kw, "members": members}))
            return ["合図の行"]
        repo = Repo("o/r", "", w.source, (), None, None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = landing.main(landing.Request(repo, "a", no_fold(), self.config),
                                landgate.Outer(FakePorts(w), pause=lambda: None, after=after))
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(calls, [([{"role": "r", "tool": "t", "input": {}}], w.source, "a", head, {})])
        self.assertIn("合図の行", out.getvalue())

    def test_failure_after_the_push_still_finishes_the_landing(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        seen: list[int] = []

        def broken(*a: object, **k: object) -> typing.NoReturn:
            raise gitx.GitError("lock")
        with swap(w.g, "advance_branch", w.g.advance_branch)(broken):
            code, out = self.land(w, FakePorts(w), rows=lambda *a: noted(seen, 1, []))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("そろえられなかった", out)
        self.assertFalse(w.has("release/a"))
        self.assertEqual(seen, [1])

    def test_main_moved_before_the_gate_is_rebased_by_git_and_lands(self) -> None:
        # メインブランチが先に進んでも、git が機械でリベースできれば --land が自分でリベースしてゲートに出す（部署の会話に頼まない）
        w = World(self.tmp, CI_FILES)
        w.work()
        w.move_main()
        ports = Ports(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("git でメインブランチの上にリベースした", out)
        self.assertEqual(self.told, [])
        self.assertEqual(git("--git-dir", w.remote, "log", "-2", "--format=%s", "main").splitlines(), ["部署の作業", "ほかの部署"])
        self.assertFalse(w.has("feat/a"))   # リベースして origin に出した部署のブランチも、入れた後に消す（中身はメインブランチに在る）

    def test_main_moved_with_a_conflict_git_cannot_solve_asks_the_department_and_restores_the_branch(self) -> None:
        # 本物の git のぶつかりとやめ方は GitRebase（境目の試験）が確かめる
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work(rel="b.txt", text="部署の b\n")   # ほかの部署も b.txt を書く
        w.move_main()
        moved = w.origin("main")
        ports = FakePorts(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), moved)
        self.assertFalse(w.has("release/a"), "リベースが要るのにゲートに出した")
        self.assertEqual(w.g.rev(w.dept, "HEAD"), head, "リベースを元に戻していない")
        self.assertFalse(w.g.rebasing(w.dept), "リベースを途中のまま残した")
        self.assertEqual(len(self.told), 1)
        self.assertIn("リベースし", self.told[0][1])
        self.assertIn("push し直して", self.told[0][1])
        self.assertIn("ぶつかるファイル: b.txt", self.told[0][1])

    def test_a_changelog_conflict_at_the_top_of_unreleased_is_solved_with_the_department_lines_first(self) -> None:
        log = "# 記録\n\n## [Unreleased]\n\n## [0.1.0] - 2026-10-01\n\n- 初め\n"
        w = World(self.tmp, {**CI_FILES, "CHANGELOG.md": log})
        w.work(rel="CHANGELOG.md", text=log.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- 部署の直し\n"))
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "CHANGELOG.md"), log.replace("## [Unreleased]\n", "## [Unreleased]\n\n## [0.1.1] - 2026-10-02\n\n- ほかの直し\n"))
        commit(other, "ほかの部署")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        ports = Ports(w)
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        got = git("--git-dir", w.remote, "show", "main:CHANGELOG.md")
        self.assertNotIn("<<<<<<<", got)
        self.assertLess(got.index("- 部署の直し"), got.index("## [0.1.1]"))   # 部署の書き足しは Unreleased のすぐ下に
        self.assertLess(got.index("## [Unreleased]"), got.index("- 部署の直し"))
        self.assertIn("- ほかの直し", got)

    def test_main_moved_while_the_gate_ran_is_rebased_and_the_gate_runs_again(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        moved: list[int] = []

        def once() -> None:
            if not moved:
                moved.append(1)
                w.move_main()
        ports = FakePorts(w, FakeGh(on_run=once))
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("リベースしたブランチで、ゲートから回し直す", out)
        self.assertEqual(w.log(2), ["部署の作業", "ほかの部署"])
        self.assertFalse(w.has("feat/a"))   # リベースして origin に出した部署のブランチも、入れた後に消す（中身はメインブランチに在る）
        self.assertEqual(self.told, [])

    def test_resolve_changelog_leaves_other_conflicts_alone(self) -> None:
        d = scratch()
        path = os.path.join(d, "CHANGELOG.md")
        write(path, "# 記録\n\n## [0.1.0]\n<<<<<<< HEAD\nあ\n=======\nい\n>>>>>>> c\n")
        self.assertFalse(landrebase.resolve_changelog(path))   # Unreleased の頭でないぶつかり
        other = os.path.join(d, "README.md")
        write(other, "## [Unreleased]\n<<<<<<< HEAD\nあ\n=======\nい\n>>>>>>> c\n")
        self.assertFalse(landrebase.resolve_changelog(other))   # 変更の記録でないファイル

    def test_the_main_clone_with_unrelated_drafts_is_fast_forwarded_and_old_pre_push_checks_there_do_not_run(self) -> None:
        # 代表の clone の書きかけ（持ち主の日記）がメインブランチの変更に触れなければ、fast-forward で進める。push は部署の作業場から打つので、代表の
        # clone の古い push 前のゲート（.githooks）は走らない（2026-10-17 の my_notes。5d75df）
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "diary.md"), "書きかけ\n")   # 追跡していないファイル
        git("-C", w.source, "config", "core.hooksPath", ".githooks")
        write(os.path.join(w.source, ".githooks", "pre-push"), "#!/bin/sh\nexit 1\n")   # 代表の clone の作業ツリーにだけ在る古いゲート
        os.chmod(os.path.join(w.source, ".githooks", "pre-push"), 0o755)
        head = w.work()
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("ローカルの main: updated", out)
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), head)
        self.assertEqual(pathlib.Path(w.source, "diary.md").read_text(encoding="utf-8"), "書きかけ\n")

    def test_the_main_clone_whose_draft_touches_the_landed_file_is_left_and_the_desk_is_told(self) -> None:
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "a.txt"), "持ち主の書きかけ\n")   # 部署が足すのと同じファイル
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        w.work()
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 0, out)
        self.assertIn("ローカルの main: dirty", out)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", out)
        unnamed = info_of()
        again = landafter.tell_desk(w.source, unnamed, "main", landafter.Followed(w.origin("main"), "dirty"), gitx)
        self.assertIn("同じ形は前に窓口へ知らせたので、知らせ直さない", again)   # 進められない間、--land のたびに窓口を起動しない
        self.assertEqual(pathlib.Path(w.source, "a.txt").read_text(encoding="utf-8"), "持ち主の書きかけ\n")   # 書きかけは触らない
        inbox = os.path.join(w.source, ".git", "company", "inbox", "log.jsonl")
        self.assertIn("進められなかった", pathlib.Path(inbox).read_text(encoding="utf-8"))

    def test_the_notice_goes_to_the_current_name_of_the_desk_written_in_the_shape(self) -> None:
        # 会社の形の desk は --ask の宛先と同じ引き方で今の窓口に当て、待ち受けの読む今の名前宛てに置く。引けなければ、知らせたと言わず、
        # 知らせた印も残さない（次の --land でまた知らせようとする）
        w = World(self.tmp, CI_FILES)
        provision.mark(w.dept, w.source, {"name": "相談", "role": "相談", "lifecycle": "persistent", "former-names": '["前の名前"]'}, gitx)
        log = pathlib.Path(w.source, ".git", "company", "inbox", "log.jsonl")
        places = [place(w.source, "main", linked=False), place(w.dept, "feat/a")]
        followed = landafter.Followed(w.origin("main"), "dirty")
        with swap(landafter, "_company_roots", landafter._company_roots)(lambda: [w.source]), swap(term, "worktrees", term.worktrees)(lambda source, *rest: places):
            for _ in range(2):
                self.assertIn("窓口に知らせられなかった", landafter.tell_desk(w.source, info_of(desk="src/居ない名"), "main", followed, gitx))
            self.assertFalse(log.exists())
            said = landafter.tell_desk(w.source, info_of(desk="src/前の名前"), "main", followed, gitx)
        self.assertIn("窓口 src/相談 にログの知らせで渡した", said)
        (row,) = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(row["to"], "src/相談")

    def test_the_desk_is_told_when_git_fails_to_follow(self) -> None:
        # 代表の clone をそろえる git が誤りを返しても、黙らずに窓口に知らせる（今までは「そろえられなかった」を出すだけだった）
        w = World(self.tmp, CI_FILES)
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        w.work()
        ports = Ports(w)
        ports.git = StuckLocalMain()   # 本物の git のうち、代表の clone のメインブランチを進める所だけが誤りを返す
        code, out = self.land(w, ports)
        self.assertEqual(code, 0, out)
        self.assertIn("ローカルの main: そろえられなかった: 進められない", out)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", out)

    def test_land_follows_the_pushed_commit_even_when_fetch_fails_after_the_push(self) -> None:
        # push の後の取り直しが一時に落ちても、push した commit はローカルに在るので、窓口を起動せずに代表の clone を進める
        # 偽物の git に「origin のメインブランチへ push した後の取り直し（fetch）は落ちる」を持たせる（取り直しを呼ぶ回数に頼らない）
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        real_push, real_fetch = w.g.push, w.g.fetch
        pushed: list[str] = []

        def push(cwd: str, sha: str, ref: str, force: bool = False) -> None:
            real_push(cwd, sha, ref, force=force)
            if ref == "main":
                pushed.append(sha)

        def fetch(cwd: str, branch: str) -> None:
            if pushed:
                raise gitx.GitError("ネットワークが無い")
            real_fetch(cwd, branch)
        w.g.push, w.g.fetch = push, fetch
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)   # push は通った
        self.assertTrue(pushed)
        self.assertIn("ネットワークが無い", out)   # 取り直せなかった訳を添える
        self.assertIn("ローカルの main: updated", out)
        self.assertEqual(w.g.local["main"], head)

    def test_catch_up_brings_the_main_clone_up_to_a_push_that_skipped_land(self) -> None:
        # 部署が --land を通さずに手で push した形（push がローカルの origin/main も書き換える）。--deliver の後のそろえ（タスク番号 d3f166）
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "diary.md"), "書きかけ\n")
        head = w.work()
        git("-C", w.dept, "push", "-q", "origin", "HEAD:refs/heads/main")
        out = landafter.catch_up(w.source, info_of(), "main", gitx)
        self.assertEqual(out, [f"代表の clone の main をメインブランチ {head[:7]} へ進めた"])
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), head)
        self.assertEqual(pathlib.Path(w.source, "diary.md").read_text(encoding="utf-8"), "書きかけ\n")
        self.assertEqual(landafter.catch_up(w.source, info_of(), "main", gitx), [])   # そろっていれば何も出さない

    def test_catch_up_tells_the_desk_when_the_main_clone_cannot_follow(self) -> None:
        w = World(self.tmp, CI_FILES)
        write(os.path.join(w.source, "a.txt"), "持ち主の書きかけ\n")   # 部署が足すのと同じファイル
        git("-C", w.source, "config", "--local", "extensions.worktreeConfig", "true")
        git("-C", w.source, "config", "--worktree", "company.name", "窓口")
        before = git("-C", w.source, "rev-parse", "main")
        w.work()
        git("-C", w.dept, "push", "-q", "origin", "HEAD:refs/heads/main")
        (line,) = landafter.catch_up(w.source, info_of(), "main", gitx)
        self.assertIn("窓口 src/窓口 にログの知らせで渡した", line)
        self.assertEqual(git("-C", w.source, "rev-parse", "main"), before)
        self.assertEqual(pathlib.Path(w.source, "a.txt").read_text(encoding="utf-8"), "持ち主の書きかけ\n")

    def test_catch_up_without_the_network_follows_the_local_origin_ref(self) -> None:
        # 取り直せなくても、部署の push が書き換えたローカルの origin/main まではそろえる
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "main")
        with mock.patch.object(land, "refresh", side_effect=gitx.GitError("ネットワークが無い")):
            out = landafter.catch_up(w.source, info_of(), "main", w.g)
        self.assertIn("ネットワークが無い", out[0])
        self.assertEqual(out[1], f"代表の clone の main をメインブランチ {head[:7]} へ進めた")

    def test_red_hands_the_failure_to_the_department(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        before = w.origin("main")
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), before)
        self.assertEqual(self.told[0][0], "a")
        self.assertIn("AssertionError: 版が据え置き", self.told[0][1])
        self.assertNotIn("\n", self.told[0][1])

    def test_a_notice_that_cannot_be_put_prints_the_request_for_the_caller(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        self.tell_code = 1
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertIn("部署 a に知らせを置けなかった（置けない）", out)
        self.assertIn("次の文を部署に渡す", out)
        self.assertEqual(ports.term.prompts, [])   # 窓には打たない

    def test_the_department_itself_reads_the_request_without_a_notice(self) -> None:
        # --land を打ったのが部署の会話そのもの（属性 company.session と同じ会話）なら、知らせを置かず文を出すだけ
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        ports.env = {chat.SESSION_ENV: "s1"}
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual((self.told, ports.term.prompts), ([], []))
        self.assertIn("この部署の会話が直す: ゲート", out)

    def test_the_request_goes_as_a_notice_not_typed_into_the_pane(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        ports = FakePorts(w, FakeGh(conclusion="failure"))
        code, out = self.land(w, ports)
        self.assertEqual(code, 1)
        self.assertEqual(ports.term.prompts, [])
        self.assertIn("部署 a に知らせを置いた（窓には打たない）", out)

    def test_already_landed_goes_straight_to_tidy(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        seen: list[int] = []
        code, out = self.land(w, FakePorts(w), rows=lambda *a: noted(seen, 1, []))
        self.assertEqual(code, 0, out)
        self.assertIn("もうメインブランチ", out)
        self.assertEqual(seen, [1])

    def test_dirty_department_stops(self) -> None:
        # 書きかけを git が見分けるかは GitBoundary（境目の試験）が確かめる
        w = FakeWorld(self.tmp, CI_FILES)
        w.g.dirty.add(w.dept)
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 1)
        self.assertIn("未コミット", out)


class GitBoundary(LandCase):
    """偽物の git（fakegit.FakeGit）が前提にする、本物の git の振る舞い（gitx の口の返し）。偽物と本物を
    同じ操作で比べるのは test_git_contract。"""

    def test_forked_paths_lists_only_what_the_branch_changed_since_it_forked(self) -> None:
        w = World(self.tmp)
        w.work("a.txt")
        w.move_main()   # 分かれた後（b.txt）にメインブランチが変えたファイルは数えない
        subprocess.run(["git", "-C", w.source, "fetch", "-q", "origin"], check=True)
        self.assertEqual(gitx.forked_paths(w.source, "origin/main", "feat/a"), ["a.txt"])

    def test_a_file_not_added_makes_the_place_unclean(self) -> None:
        w = World(self.tmp)
        self.assertTrue(gitx.is_clean(w.dept))
        write(os.path.join(w.dept, "x.txt"), "x")
        self.assertFalse(gitx.is_clean(w.dept))

    def test_a_conflicting_rebase_stops_midway_and_abort_restores_the_branch(self) -> None:
        w = World(self.tmp)
        head = w.work(rel="b.txt", text="部署の b\n")
        w.move_main()
        gitx.fetch(w.dept, "main")
        self.assertEqual(gitx.rebase(w.dept, "refs/remotes/origin/main"), (False, ["b.txt"]))
        self.assertTrue(gitx.rebasing(w.dept))
        gitx.rebase_abort(w.dept)
        self.assertFalse(gitx.rebasing(w.dept))
        self.assertEqual(gitx.rev(w.dept, "HEAD"), head)
        self.assertEqual(git("-C", w.dept, "status", "--porcelain"), "")

    def test_push_lease_drop_and_advance(self) -> None:
        w = World(self.tmp)
        base = w.origin("main")
        head = w.work()
        gitx.push(w.dept, head, "release/a")
        self.assertEqual(gitx.rev(w.source, "refs/remotes/origin/release/a"), head, "push がローカルの origin/<ブランチ> を書き換えない")
        with self.assertRaises(gitx.GitError):
            gitx.push(w.dept, base, "release/a")   # 戻す push は fast-forward でないので断る
        gitx.push(w.dept, base, "release/a", force=True)
        with self.assertRaises(gitx.GitError):
            gitx.push_rebased(w.dept, "release/a", head, head)   # origin は base なので、head を前提にした上書きは断る
        self.assertEqual(gitx.drop_remote(w.dept, "release/a"), "deleted")
        self.assertEqual(gitx.drop_remote(w.dept, "release/a"), "absent")
        self.assertEqual(gitx.advance_branch(w.source, "nope", head), "absent")
        self.assertEqual(gitx.advance_branch(w.source, "main", base), "current")
        self.assertEqual(gitx.advance_branch(w.source, "main", head), "updated")
        self.assertEqual(gitx.rev(w.source, "refs/heads/main"), head)
        self.assertEqual(gitx.advance_branch(w.source, "main", base), "local_only")


class Tidy(LandCase):
    def test_landed_department_is_kept_when_rows_say_so(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        row = dept_row(w.dept, "feat/a", False, "persistent")
        code, out = self.land(w, FakePorts(w), rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        self.assertIn("always の部署は畳まない", out)

    def test_resident_department_gets_no_mark(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        row = dept_row(w.dept, "feat/a", False, "persistent", name="a", pr_head=head)
        code, out = self.land(w, FakePorts(w), rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        attrs = w.g.worktree_attrs(w.dept)
        self.assertNotIn("landed", attrs)
        self.assertNotIn("次の --land", out)
        # always の部署は作業場を残す。開いているブランチは消さず、部署が次のブランチに移った後の --land か --clean --apply が消す
        self.assertEqual(w.g.local.get("feat/a"), head)
        self.assertIn("入れたブランチは、部署が次のブランチに移った後", out)

    def test_landed_department_is_retired_with_the_clean_parts(self) -> None:
        w = World(self.tmp, CI_FILES)
        head = w.work()
        ports = Ports(w)
        removed: list[str] = []

        def remove_worktree(source: str, path: str, label: str) -> RemovedPlace:
            removed.append(path)
            git("-C", source, "worktree", "remove", path)
            return {"path": path, "workspace_id": None}
        ports.term.remove_worktree = remove_worktree
        row = dept_row(w.dept, "feat/a", True, pr_head=head)
        code, out = self.land(w, ports, rows=lambda *a: [row])
        self.assertEqual(code, 0, out)
        self.assertIn("部署を片付けた", out)
        self.assertEqual(removed, [w.dept])
        self.assertEqual(git("-C", w.source, "branch", "--list", "feat/a"), "")


class Leftover(LandCase):
    """入れたが会話がまだ動いていて残した部署は、入れた印を書いて残し、次の --land（ほかの部署）が片付ける。"""

    def setUp(self) -> None:
        super().setUp()
        self.w = World(self.tmp, CI_FILES)
        self.b = os.path.join(self.tmp, "wt", "b")
        self.ports = Ports(self.w)
        self.removed: list[str] = []
        removed = self.removed

        def remove_worktree(source: str, path: str, label: str) -> RemovedPlace:
            removed.append(path)
            git("-C", source, "worktree", "remove", path)
            return {"path": path, "workspace_id": None}
        self.ports.term.remove_worktree = remove_worktree
        # 部署 a の属性は試験の表に、入れた印だけ本物の git から足す。部署 b は名前と会話だけ
        self.ports.attrs = lambda path: Attrs.of(
            {**self.ports._attrs, **{k: v for k, v in gitx.worktree_attrs(path).items() if k == "landed"}}
            if os.path.realpath(path) == os.path.realpath(self.w.dept) else
            {"name": "b", "session": "s2", "role": "worker"} if os.path.realpath(path) == os.path.realpath(self.b) else {})

    def row(self, path: str, branch: str, removable: bool, reason: KeepReason | None = None) -> DeptRow:
        return dept_row(path, branch, removable, reason, name=os.path.basename(path), pr_head=git("-C", path, "rev-parse", "HEAD"))

    def test_left_department_is_marked_and_the_next_land_retires_it(self) -> None:
        head = self.w.work()
        code, out = self.land(self.w, self.ports, rows=lambda *a: [self.row(self.w.dept, "feat/a", False, "running")])
        self.assertEqual(code, 0, out)
        self.assertIn("部署は残した（会話がまだ動いている）。片付けられる形になれば（会話が止まった後など）、次の --land", out)
        self.assertEqual(gitx.worktree_attrs(self.w.dept).get("landed"), head)
        self.assertEqual(self.removed, [])
        # 会話が止まった後に、ほかの部署 b を入れる
        git("-C", self.w.source, "fetch", "-q", "origin")
        git("-C", self.w.source, "worktree", "add", "-q", "-b", "feat/b", self.b, "origin/main")
        write(os.path.join(self.b, "b.txt"), "b\n")
        commit(self.b, "部署 b の作業")
        code, out = self.land(self.w, self.ports, name="b", rows=lambda *a: [self.row(self.w.dept, "feat/a", True),
                                                                             self.row(self.b, "feat/b", True)])
        self.assertEqual(code, 0, out)
        self.assertIn("部署を片付けた", out)
        self.assertIn("前の --land で残した部署 a を片付けた", out)
        self.assertEqual(sorted(self.removed), sorted([self.b, self.w.dept]))

    def test_other_departments_without_the_mark_are_not_touched(self) -> None:
        self.w.work()
        git("-C", self.w.source, "worktree", "add", "-q", "-b", "feat/b", self.b, "origin/main")
        code, out = self.land(self.w, self.ports, rows=lambda *a: [self.row(self.w.dept, "feat/a", True),
                                                                   self.row(self.b, "feat/b", True)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.removed, [self.w.dept])
        self.assertNotIn("前の --land", out)
