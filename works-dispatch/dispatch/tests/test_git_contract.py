"""git の偽物（fakegit.FakeGit）が、本物の git（gitx）と同じ答えを返すことを、同じ操作を両方に打って比べる試験（contract test。
https://martinfowler.com/bliki/ContractTest.html ）。

ほかの試験の大半は、git を偽物に替えて --land や部署の流れの判断を確かめる。偽物が本物とずれると、その試験は緑のまま、本物で壊れる。
ここの各試験は、偽物の世界と本物の世界（git_sides.Side）に同じ操作を打ち、答えと、操作の後の世界の形（ブランチ・origin・worktree）が同じかを見る。
両方が同じに間違えても赤になるよう、答えに決まりの在る操作は仕様の値とも比べ、断られるのは断ると書いた所（refuse）だけで許す。FakeGit に git の口の手を足したら、その手をここで打つ（打っていない手が在れば赤になる）。
"""

from __future__ import annotations

import ast
import os
import pathlib
import types
import typing
import unittest

import gittypes
import gitx

from . import fakegit, scratch
from .git_sides import FakeSide, Plain, RealSide, Side
from .land_cases import isolated_git

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    Op = Callable[[Side], object]
    Read = Callable[[Side, str], object]

MAIN = "refs/remotes/origin/main"
NOWHERE = "a" * 40   # どこにも無い commit の id
REFUSED = "断った"   # git が断った（GitError）答え

# FakeGit が持つが比べない手と、その訳
UNCOMPARED = {
    "add_path": "ぶつかりを解いてリベースを続ける流れは、偽物が持たない（本物の git だけで試す）",
    "rebase_continue": "同じ",
    "untracked": "偽物の書きかけは印だけで、git に足していないファイルの名前を持たない",
}

# 場所 1 つを受けて読むだけの手
READS: tuple[Read, ...] = (
    lambda s, cwd: s.git.common_dir(cwd),
    lambda s, cwd: s.git.git_dir(cwd),
    lambda s, cwd: s.git.toplevel(cwd),
    lambda s, cwd: s.git.worktree_id(cwd),
    lambda s, cwd: s.git.is_main_worktree(cwd),
    lambda s, cwd: s.git.branch(cwd),
    lambda s, cwd: s.git.head_sha(cwd),
    lambda s, cwd: s.git.is_clean(cwd),
    lambda s, cwd: s.git.origin_url(cwd),
    lambda s, cwd: s.git.origin_repo(cwd),
    lambda s, cwd: s.git.origin_head(cwd),
    lambda s, cwd: s.git.default_branch(cwd),
    lambda s, cwd: s.git.worktree_attrs(cwd),
    lambda s, cwd: s.git.stashed(cwd, "main"),
    lambda s, cwd: s.git.unpushed(cwd),
    lambda s, cwd: s.git.visited_branches(cwd),
    lambda s, cwd: s.git.ignored_files(cwd),
    lambda s, cwd: s.git.is_merged(cwd, MAIN),
    lambda s, cwd: s.git.tree_bytes(cwd),
    lambda s, cwd: s.git.rev(cwd, MAIN),
    lambda s, cwd: s.git.local_branches(cwd),
    lambda s, cwd: s.git.branch_names(cwd),
    lambda s, cwd: s.git.remote_heads(cwd),
    lambda s, cwd: s.git.listed_worktrees(cwd),
)


class Twins(unittest.TestCase):
    """偽物と本物の世界を 1 つずつ持つ場（自分の試験を持たない）。"""

    def setUp(self) -> None:
        env = isolated_git(scratch(prefix="dispatch-contract-"))
        env.start()
        self.addCleanup(env.stop)
        self.sides = [Plain(FakeSide()), Plain(RealSide())]
        self.do(lambda s: None)   # 始まりの形も同じ

    def _answer(self, plain: Plain, op: Op) -> object:
        try:
            return plain.of(op(plain.side))
        except gitx.GitError:
            return REFUSED

    def _same(self, fake: object, real: object, what: str) -> None:
        self.assertEqual(fake, real, f"{what}が違う（- が偽物の git、+ が本物の git）")

    def look(self, op: Op) -> object:
        """読むだけの操作を両方に打ち、答えが同じかを見る。その答え。"""
        fake, real = (self._answer(plain, op) for plain in self.sides)
        self._same(fake, real, "答え")
        return real

    def do(self, op: Op) -> object:
        """世界を変える操作を両方に打ち、通ることと、答えと、操作の後の世界の形が同じかを見る。その答え。"""
        answer = self._changed(op)
        self.assertNotEqual(answer, REFUSED, "通るはずの操作を git が断った")
        return answer

    def refuse(self, op: Op) -> None:
        """両方が断る操作を打ち、断られた後の世界の形も同じかを見る。"""
        self.assertEqual(self._changed(op), REFUSED)

    def _changed(self, op: Op) -> object:
        answer = self.look(op)
        fake, real = (plain.state() for plain in self.sides)
        self._same(fake, real, "操作の後の形")
        return answer

    def look_everywhere(self, places: Sequence[Callable[[Side], str]]) -> None:
        for n, place in enumerate(places):
            for m, read in enumerate(READS):
                with self.subTest(place=n, read=m):
                    self.look(lambda s: read(s, place(s)))

    def dept(self, *commits: tuple[fakegit.Changes, str]) -> None:
        """部署の場所 a（ブランチ work/a。origin の main から）を開き、commits（変更と件名の組）を積む。始まりを base、終わりを head で取っておく。"""
        self.do(lambda s: s.open("a", "work/a", "origin/main"))
        self.look(lambda s: s.keep("base", s.git.head_sha(s.at("a"))))
        for changes, subject in commits:
            self.do(lambda s: s.commit("a", changes, subject))
        self.look(lambda s: s.keep("head", s.git.head_sha(s.at("a"))))

    def main_moves(self, changes: fakegit.Changes, subject: str = "ほかの部署") -> None:
        """ほかの clone が origin の main を 1 つ進め、ローカルが取る。"""
        self.do(lambda s: s.keep("theirs", s.others_push("main", changes, subject)))
        self.do(lambda s: s.git.fetch(s.source, "main"))


class Places(Twins):
    def test_a_clone_a_worktree_a_folder_in_it_and_a_folder_outside_git_read_alike(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))

        def folder(s: Side) -> str:
            os.makedirs(os.path.join(s.at("a"), "sub"), exist_ok=True)
            return os.path.join(s.at("a"), "sub")
        self.look_everywhere([lambda s: s.source, lambda s: s.at("a"), folder, lambda s: s.outside()])

    def test_the_default_branch_is_asked_of_origin_when_the_local_origin_head_is_gone(self) -> None:
        self.do(lambda s: s.forget_origin_head())
        self.assertIsNone(self.look(lambda s: s.git.origin_head(s.source)))
        self.assertEqual(self.look(lambda s: s.git.default_branch(s.source)), "main")

    def test_opening_a_worktree_makes_its_branch_and_refuses_what_git_refuses(self) -> None:
        self.dept()
        self.do(lambda s: s.open("two", "feat/2", "refs/remotes/origin/feat/2"))
        self.do(lambda s: s.open("full", "work/full", MAIN))
        self.do(lambda s: s.open("bare", "work/bare", "HEAD"))
        self.do(lambda s: s.open("three", "feat/3"))   # ローカルに無い名前だけを渡すと、同じ名前の origin のブランチから作る
        refused: tuple[Op, ...] = (
            lambda s: s.open("again", "work/a"),   # ほかの worktree が開いているブランチ
            lambda s: s.open("a", "work/z", "origin/main"),   # 在る場所
            lambda s: s.open("clash", "work", "origin/main"),   # work/a と ref の名前でぶつかる
            lambda s: s.open("lost", "work/lost", "origin/nowhere"),
            lambda s: s.open("lost", "work/lost"))   # origin にも無い名前
        for n, op in enumerate(refused):
            with self.subTest(refused=n):
                self.refuse(op)
        self.assertIsNotNone(self.look(lambda s: s.git.rev(s.source, "refs/heads/work/z")))   # 場所が在って断られても、ブランチは出来ている
        # origin の別の名前のブランチから作ったブランチだけが、外すべき upstream を持つ
        names = ("work/a", "feat/2", "feat/3", "work/full", "work/bare", "nowhere", None)
        self.assertEqual(self.do(lambda s: s.git.drop_stray_upstreams(s.source, names)),
                         [["work/a", "refs/heads/main"], ["work/full", "refs/heads/main"]])
        self.assertEqual(self.do(lambda s: s.git.drop_stray_upstreams(s.source, names)), [])

    def test_moving_a_worktree_between_branches(self) -> None:
        self.dept()
        self.do(lambda s: s.checkout("a", "work/b", "origin/feat/1"))
        self.refuse(lambda s: s.checkout("a", "main"))   # 元の clone が開いている
        self.assertEqual(self.look(lambda s: sorted(s.git.visited_branches(s.at("a")))), ["work/a", "work/b"])
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), s.kept["base"]))
        self.do(lambda s: s.checkout("stage", "work/a"))   # ブランチに居ない場所から、在るブランチへ
        self.do(lambda s: s.commit("stage", {"a.txt": "a\n"}, "移った先の作業"))

    def test_a_branch_is_deleted_only_at_the_expected_commit_and_when_no_worktree_uses_it(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.refuse(lambda s: s.git.delete_branch(s.source, "work/a", s.kept["head"]))
        self.do(lambda s: s.git.remove_worktree(s.source, s.at("a")))
        self.assertEqual(self.do(lambda s: s.git.delete_branch(s.source, "work/a", s.kept["base"])), "moved")
        self.assertEqual(self.do(lambda s: s.git.delete_branch(s.source, "work/a", s.kept["head"])), "deleted")
        self.assertEqual(self.do(lambda s: s.git.delete_branch(s.source, "work/a", s.kept["head"])), "absent")
        self.do(lambda s: s.open("a", "work/a", "HEAD"))   # 同じ名前で作り直しても、前のブランチの upstream は残っていない
        self.assertEqual(self.do(lambda s: s.git.drop_stray_upstreams(s.source, ["work/a"])), [])

    def test_a_worktree_with_a_draft_or_a_lock_is_not_removed(self) -> None:
        self.dept()
        self.do(lambda s: s.scribble("a"))
        self.refuse(lambda s: s.git.remove_worktree(s.source, s.at("a")))
        self.do(lambda s: s.undo("a"))
        self.do(lambda s: s.git.remove_worktree(s.source, s.at("a")))
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), s.kept["base"], lock="使っている"))
        self.refuse(lambda s: s.git.remove_worktree(s.source, s.at("stage")))
        self.refuse(lambda s: s.git.remove_worktree(s.source, s.source))

    def test_a_stage_off_any_branch_is_made_with_its_files_and_removed_with_its_lock(self) -> None:
        self.dept(({"top.txt": "t\n", "d/in.txt": "i\n", "e/out.txt": "o\n"}, "部署の作業"))
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), s.kept["head"], lock="束を重ねている"))
        self.look(lambda s: s.on_disk("stage"))
        self.refuse(lambda s: s.git.add_detached(s.source, s.at("stage"), s.kept["head"]))
        self.refuse(lambda s: s.git.add_detached(s.source, s.at("lost"), NOWHERE))
        self.do(lambda s: s.git.add_detached(s.source, s.at("part"), s.kept["head"], lock="", paths=["d"]))
        self.assertEqual(self.look(lambda s: s.on_disk("part")), [".gitignore", "d/in.txt", "top.txt"])
        self.do(lambda s: s.commit("a", {"d/deep/x.txt": "x\n", "d/other/y.txt": "y\n"}, "深いフォルダ"))
        self.do(lambda s: s.git.add_detached(s.source, s.at("deep"), "work/a", paths=["d/deep"]))
        self.assertEqual(self.look(lambda s: s.on_disk("deep")), [".gitignore", "d/deep/x.txt", "d/in.txt", "top.txt"])   # 途中のフォルダの直下も出る
        self.do(lambda s: s.git.remove_detached(s.source, s.at("stage")))
        self.refuse(lambda s: s.git.remove_detached(s.source, s.at("stage")))
        self.refuse(lambda s: s.git.remove_detached(s.source, s.source))

    def test_a_pattern_is_excluded_once(self) -> None:
        self.assertEqual(self.do(lambda s: s.git.exclude(s.source, "tmp/")), "added")
        self.assertEqual(self.do(lambda s: s.git.exclude(s.source, "tmp/")), "already")
        self.refuse(lambda s: s.git.exclude(s.outside(), "tmp/"))


class History(Twins):
    def test_commits_files_and_refs_are_read_alike(self) -> None:
        self.dept(({"a.txt": "  a\n\n", "empty": ""}, "字を足す"), ({"d/b.txt": "b\n", ".gitignore": None}, "フォルダを足して 1 つ消す"))
        self.main_moves({"m.txt": "m\n"})
        for ref in ("HEAD", "work/a", "refs/heads/work/a", "origin/main", MAIN, "nowhere", "refs/heads/nowhere", NOWHERE):
            with self.subTest(ref=ref):
                self.look(lambda s: s.git.rev(s.at("a"), ref))
                self.look(lambda s: s.git.is_ancestor(s.at("a"), ref, "HEAD"))
                self.look(lambda s: s.git.is_ancestor(s.at("a"), "HEAD", ref))
                self.look(lambda s: s.git.subjects(s.at("a"), ref, "HEAD"))
                self.look(lambda s: s.git.subjects(s.at("a"), "HEAD", ref))
                self.look(lambda s: s.git.forked_paths(s.at("a"), ref, "work/a"))
                self.look(lambda s: s.git.file_at(s.at("a"), ref, "a.txt"))
                self.look(lambda s: s.git.tree_bytes(s.at("a"), ref, paths=["d", "a.txt"]))
        self.assertEqual(self.look(lambda s: s.git.file_at(s.at("a"), "HEAD", "a.txt")), "a")
        self.assertEqual(self.look(lambda s: s.git.file_at(s.at("a"), "HEAD", "empty")), "")
        self.assertIsNone(self.look(lambda s: s.git.file_at(s.at("a"), "HEAD", "nowhere")))
        self.assertEqual(self.look(lambda s: s.git.forked_paths(s.at("a"), MAIN, "work/a")), [".gitignore", "a.txt", "d/b.txt", "empty"])
        for path in (".", "d", "a.txt", "nowhere"):
            with self.subTest(path=path):
                self.look(lambda s: s.git.changed_paths(s.at("a"), s.kept["base"], path))

    def test_a_commit_only_on_origin_is_not_known_until_it_is_fetched(self) -> None:
        self.dept()
        self.do(lambda s: s.keep("theirs", s.others_push("main", {"m.txt": "m\n"}, "ほかの部署")))
        self.look(lambda s: s.git.remote_rev(s.source, "main"))
        self.assertIsNone(self.look(lambda s: s.git.remote_rev(s.source, "nowhere")))
        self.assertIsNone(self.look(lambda s: s.git.rev(s.source, s.kept["theirs"])))
        self.assertIs(self.look(lambda s: s.git.is_ancestor(s.source, "HEAD", s.kept["theirs"])), False)
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "main", s.kept["theirs"])), "local_only")
        self.refuse(lambda s: s.git.push(s.source, s.kept["theirs"], "release/a"))
        self.do(lambda s: s.git.fetch(s.source, "main"))
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "main", s.kept["theirs"])), "updated")
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "main", s.kept["theirs"])), "current")
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "main", s.kept["base"])), "local_only")
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "nowhere", s.kept["base"])), "absent")
        self.assertEqual(self.do(lambda s: s.git.advance_branch(s.source, "work/a", s.kept["theirs"])), "updated")   # 部署の場所が開いているブランチ

    def test_fetching_several_branches_takes_all_or_none(self) -> None:
        for branch in ("feat/1", "feat/2"):
            self.do(lambda s: s.others_push(branch, {f"{branch}.txt": "x\n"}, f"{branch} の作業"))
        self.refuse(lambda s: s.git.fetch(s.source, "nowhere"))
        self.refuse(lambda s: s.git.fetch_heads(s.source, ["feat/1", "nowhere"]))
        self.do(lambda s: s.git.fetch_heads(s.source, ["feat/1", "feat/2"]))

    def test_a_commit_left_by_every_branch_is_still_read_by_its_id(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.main_moves({"m.txt": "m\n"})
        self.do(lambda s: s.git.rebase(s.at("a"), MAIN))
        self.assertIsNotNone(self.look(lambda s: s.git.rev(s.source, s.kept["head"])))
        self.assertIs(self.look(lambda s: s.git.on_some_ref(s.source, s.kept["head"])), False)
        self.do(lambda s: s.git.keep_commit(s.source, "refs/company/kept", s.kept["head"]))
        self.assertIs(self.look(lambda s: s.git.on_some_ref(s.source, s.kept["head"])), True)
        self.assertIs(self.look(lambda s: s.git.on_some_ref(s.source, s.kept["head"], ("refs/heads", "refs/remotes"))), False)
        self.refuse(lambda s: s.git.keep_commit(s.source, "refs/company/lost", NOWHERE))
        self.assertEqual(self.look(lambda s: s.git.holding_branches(s.source, s.kept["base"], own="main")), ["work/a"])
        self.assertEqual(self.look(lambda s: s.git.holding_branches(s.source, s.kept["theirs"])), ["work/a"])

    def test_work_that_is_only_local_is_told_from_work_that_is_on_origin(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.assertIs(self.look(lambda s: s.git.unpushed(s.at("a"))), True)
        self.assertIs(self.look(lambda s: s.git.unpushed(s.at("a"), landed=lambda: True)), False)
        self.assertIs(self.look(lambda s: s.git.applied_in(s.source, "work/a", MAIN)), False)
        self.main_moves({"a.txt": "a\n"}, "同じ差分を別の commit で入れた")
        self.assertIs(self.look(lambda s: s.git.applied_in(s.source, "work/a", MAIN)), True)
        self.assertIs(self.look(lambda s: s.git.is_merged(s.at("a"), MAIN)), False)
        self.assertIs(self.look(lambda s: s.git.applied_in(s.source, "nowhere", MAIN)), False)
        self.do(lambda s: s.commit("a", {}, "何も変えない"))   # 何も変えない commit は、入ったと言い切れない
        self.assertIs(self.look(lambda s: s.git.applied_in(s.source, "work/a", MAIN)), False)
        self.do(lambda s: s.git.push(s.at("a"), "HEAD", "work/a"))
        self.assertIs(self.look(lambda s: s.git.unpushed(s.at("a"))), False)
        self.do(lambda s: s.scribble("a"))
        self.do(lambda s: s.stash("a"))
        self.assertIs(self.look(lambda s: s.git.unpushed(s.at("a"))), True)
        self.assertIs(self.look(lambda s: s.git.stashed(s.at("a"), "work/a")), True)
        self.assertIs(self.look(lambda s: s.git.stashed(s.source, "main")), False)


class Origin(Twins):
    def test_a_push_goes_forward_only_unless_forced(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.assertIsNone(self.do(lambda s: s.git.push(s.at("a"), s.kept["head"], "release/a")))
        self.assertIsNone(self.do(lambda s: s.git.push(s.at("a"), s.kept["head"], "release/a")))   # もう在る物を出しても断らない
        self.refuse(lambda s: s.git.push(s.at("a"), s.kept["base"], "release/a"))
        self.assertIsNone(self.do(lambda s: s.git.push(s.at("a"), s.kept["base"], "release/a", force=True)))
        self.refuse(lambda s: s.git.push(s.at("a"), s.kept["head"], "release"))   # release/a と ref の名前でぶつかる
        self.refuse(lambda s: s.git.push(s.at("a"), NOWHERE, "release/b"))

    def test_a_rebased_branch_replaces_only_the_commit_it_expects(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.refuse(lambda s: s.git.push_rebased(s.at("a"), "work/a", s.kept["base"], s.kept["head"]))   # origin に無い
        self.assertIsNone(self.do(lambda s: s.git.push_rebased(s.at("a"), "work/a", "", s.kept["head"])))
        self.refuse(lambda s: s.git.push_rebased(s.at("a"), "work/a", "", s.kept["base"]))
        self.refuse(lambda s: s.git.push_rebased(s.at("a"), "work/a", s.kept["base"], s.kept["base"]))
        self.assertIsNone(self.do(lambda s: s.git.push_rebased(s.at("a"), "work/a", s.kept["base"], s.kept["head"])))   # もう head に在る
        self.assertIsNone(self.do(lambda s: s.git.push_rebased(s.at("a"), "work/a", s.kept["head"], s.kept["base"])))

    def test_a_branch_on_origin_is_dropped_only_at_the_expected_commit(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.do(lambda s: s.git.push(s.at("a"), s.kept["head"], "release/a"))
        self.refuse(lambda s: s.git.drop_remote(s.at("a"), "release/a", s.kept["base"]))
        self.assertEqual(self.do(lambda s: s.git.drop_remote(s.at("a"), "release/a", s.kept["head"])), "deleted")
        self.assertEqual(self.do(lambda s: s.git.drop_remote(s.at("a"), "release/a", s.kept["head"])), "absent")
        self.do(lambda s: s.git.push(s.at("a"), s.kept["head"], "release/b"))
        self.assertEqual(self.do(lambda s: s.git.drop_remote(s.at("a"), "release/b")), "deleted")
        self.do(lambda s: s.git.push(s.at("a"), s.kept["head"], "team/release/a"))   # 名前の終わりだけが同じブランチは、別の物
        self.assertEqual(self.do(lambda s: s.git.drop_remote(s.at("a"), "release/a")), "absent")

    def test_a_place_follows_origin_without_losing_its_own_commits(self) -> None:
        self.do(lambda s: s.open("one", "feat/1", "origin/feat/1"))
        self.assertEqual(self.do(lambda s: s.git.fast_forward(s.at("one"), "feat/1")), "current")
        self.do(lambda s: s.others_push("feat/1", {"o.txt": "1\n"}, "作者の作業 1"))
        self.do(lambda s: s.git.fetch(s.source, "feat/1"))
        self.assertEqual(self.do(lambda s: s.git.fast_forward(s.at("one"), "feat/1")), "updated")
        self.do(lambda s: s.commit("one", {"mine.txt": "m\n"}, "自分の作業"))
        self.assertEqual(self.do(lambda s: s.git.fast_forward(s.at("one"), "feat/1")), "local_only")
        self.assertEqual(self.do(lambda s: s.git.fast_forward(s.at("one"), "nowhere")), "local_only")
        self.assertEqual(self.do(lambda s: s.git.fast_forward_to(s.at("one"), "refs/remotes/origin/feat/1")), "current")
        self.main_moves({"m.txt": "m\n"})
        self.assertEqual(self.do(lambda s: s.git.fast_forward_to(s.at("one"), MAIN)), "local_only")
        self.refuse(lambda s: s.git.fast_forward_to(s.at("one"), "refs/remotes/origin/nowhere"))
        self.refuse(lambda s: s.git.reset_keep(s.at("one"), "nowhere"))
        self.do(lambda s: s.git.reset_keep(s.at("one"), "feat/1"))
        self.assertEqual(self.do(lambda s: s.git.fast_forward_to(s.source, MAIN)), "updated")

    def test_a_place_off_any_branch_moves_its_own_head_only(self) -> None:
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), MAIN))
        self.main_moves({"m.txt": "m\n"})
        self.assertEqual(self.do(lambda s: s.git.fast_forward_to(s.at("stage"), MAIN)), "updated")
        self.do(lambda s: s.commit("stage", {"a.txt": "a\n"}, "ブランチに居ない作業"))
        self.main_moves({"n.txt": "n\n"}, "ほかの部署 2")
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("stage"), MAIN)), [True, []])


class Rebase(Twins):
    def test_own_commits_are_carried_onto_main_once(self) -> None:
        self.dept(({"a.txt": "a\n"}, "作業 1"), ({".gitignore": None, "d/b.txt": "b\n"}, "作業 2"), ({}, "何も変えない"))
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [True, []])   # もう上に在るので、commit を作り直さない
        self.main_moves({"m.txt": "m\n"})
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [True, []])
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [True, []])
        self.assertEqual(self.look(lambda s: [x.partition(" ")[2] for x in s.git.subjects(s.at("a"), MAIN, "HEAD")]),
                         ["何も変えない", "作業 2", "作業 1"])

    def test_commits_whose_change_is_already_in_main_are_dropped(self) -> None:
        self.dept(({"same.txt": "s\n"}, "同じ差分"), ({"part.txt": "p\n"}, "main の commit の一部"), ({"mine.txt": "m\n"}, "自分だけの物"))
        self.main_moves({"same.txt": "s\n"}, "ほかの部署が入れた同じ差分")
        self.main_moves({"part.txt": "p\n", "more.txt": "m\n"}, "ほかの部署が入れたもっと大きい物")
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [True, []])
        self.assertEqual(self.look(lambda s: [x.partition(" ")[2] for x in s.git.subjects(s.at("a"), MAIN, "HEAD")]), ["自分だけの物"])

    def test_a_branch_behind_main_just_moves_up(self) -> None:
        self.dept()
        self.main_moves({"m.txt": "m\n"})
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [True, []])

    def test_a_rebase_that_cannot_start_changes_nothing(self) -> None:
        self.dept(({"a.txt": "a\n"}, "部署の作業"))
        self.main_moves({"m.txt": "m\n"})
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), "refs/remotes/origin/nowhere")), [False, []])
        self.do(lambda s: s.scribble("a"))
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [False, []])
        self.refuse(lambda s: s.git.rebase_abort(s.at("a")))   # 途中のリベースは無い

    def test_a_conflict_stops_midway_holding_the_branch_and_abort_restores_it(self) -> None:
        self.dept(({"a.txt": "a\n"}, "ぶつからない"), ({"b.txt": "部署\n", "c.txt": "部署\n"}, "ぶつかる"), ({"z.txt": "z\n"}, "後の作業"))
        self.main_moves({"b.txt": "ほかの部署\n", "c.txt": "ほかの部署\n"})
        self.assertIs(self.look(lambda s: s.git.rebasing(s.at("a"))), False)
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [False, ["b.txt", "c.txt"]])
        self.assertIs(self.look(lambda s: s.git.rebasing(s.at("a"))), True)
        self.assertIsNone(self.look(lambda s: s.git.branch(s.at("a"))))   # 途中の HEAD はブランチを離れている
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("a"), MAIN)), [False, ["b.txt", "c.txt"]])
        refused: tuple[Op, ...] = (
            lambda s: s.git.remove_worktree(s.source, s.at("a")),
            lambda s: s.git.delete_branch(s.source, "work/a", s.kept["head"]),   # 離れていても、リベースしているブランチは使っている
            lambda s: s.open("again", "work/a"))
        for n, op in enumerate(refused):
            with self.subTest(refused=n):
                self.refuse(op)
        self.do(lambda s: s.git.rebase_abort(s.at("a")))
        self.assertIs(self.look(lambda s: s.git.head_sha(s.at("a")) == s.kept["head"]), True)
        self.assertEqual(self.look(lambda s: s.git.branch(s.at("a"))), "work/a")

    def test_a_conflict_off_any_branch_goes_back_to_the_commit_it_stood_on(self) -> None:
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), MAIN))
        self.do(lambda s: s.keep("mine", s.commit("stage", {"b.txt": "部署\n"}, "ブランチに居ない作業")))
        self.main_moves({"b.txt": "ほかの部署\n"})
        self.assertEqual(self.do(lambda s: s.git.rebase(s.at("stage"), MAIN)), [False, ["b.txt"]])
        self.do(lambda s: s.git.rebase_abort(s.at("stage")))
        self.assertIs(self.look(lambda s: s.git.head_sha(s.at("stage")) == s.kept["mine"]), True)


class Attributes(Twins):
    def attrs(self, *names: str) -> object:
        """元の clone と、名前の場所の属性（写しを除いた物と、写しも含めた物）。"""
        return self.look(lambda s: [[s.git.worktree_attrs(p), s.git.worktree_attrs(p, copies=True)] for p in (s.source, *map(s.at, names))])

    def test_attributes_are_written_only_after_the_worktree_config_is_enabled(self) -> None:
        self.dept()
        self.refuse(lambda s: s.git.set_worktree_attr(s.at("a"), "role", "担当"))
        self.refuse(lambda s: s.git.unset_worktree_attr(s.at("a"), "role"))
        self.assertIs(self.do(lambda s: s.git.drop_copied_attrs(s.at("a"))), False)
        self.assertEqual(self.do(lambda s: s.git.enable_worktree_config(s.source)), "enabled")
        self.assertEqual(self.do(lambda s: s.git.enable_worktree_config(s.source)), "already")
        self.do(lambda s: s.git.set_worktree_attr(s.at("a"), "Ask-Title", "2 行の\n題"))   # 名前は git が小文字に揃える
        self.do(lambda s: s.git.set_worktree_attr(s.source, "role", "窓口"))
        self.assertEqual(self.attrs("a"), [[{"role": "窓口"}] * 2, [{"ask-title": "2 行の\n題"}] * 2])
        for _ in range(2):   # 無い属性を消しても断らない
            self.assertIsNone(self.do(lambda s: s.git.unset_worktree_attr(s.at("a"), "ask-title")))
        self.refuse(lambda s: s.git.set_worktree_attr(s.outside(), "role", "担当"))

    def test_attributes_git_copies_to_a_new_worktree_read_as_empty_and_can_be_dropped(self) -> None:
        self.do(lambda s: s.git.enable_worktree_config(s.source))
        for name, value in (("role", "窓口"), ("name", "窓口")):
            self.do(lambda s: s.git.set_worktree_attr(s.source, name, value))
        self.do(lambda s: s.git.set_worktree_attr(s.source, gitx.OWN_ID, s.git.worktree_id(s.source) or ""))
        self.dept()
        desk = {"role": "窓口", "name": "窓口"}
        self.assertEqual(self.attrs("a"), [[desk, desk], [{}, desk]])
        self.do(lambda s: s.git.add_detached(s.source, s.at("stage"), s.kept["base"]))   # 一時の場所は、写しを持たずに出来る
        self.assertEqual(self.attrs("stage"), [[desk, desk], [{}, {}]])
        self.assertIs(self.do(lambda s: s.git.drop_copied_attrs(s.at("a"))), True)
        self.assertIs(self.do(lambda s: s.git.drop_copied_attrs(s.at("a"))), False)
        self.assertIs(self.do(lambda s: s.git.drop_copied_attrs(s.source)), False)
        self.assertEqual(self.attrs("a"), [[desk, desk], [{}, {}]])


class Compared(unittest.TestCase):
    def test_every_answer_the_fake_gives_is_compared_here(self) -> None:
        answers = {name for name, held in vars(fakegit.FakeGit).items()
                   if isinstance(held, types.FunctionType) and name in vars(gittypes.Git) and not name.startswith("_")}
        tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
        asked = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute) and n.value.attr == "git"}
        self.assertEqual(answers - asked, set(UNCOMPARED), "FakeGit の手のうち、本物の git と比べていない物が、訳を書いた物（UNCOMPARED）と違う")


if __name__ == "__main__":
    unittest.main()
