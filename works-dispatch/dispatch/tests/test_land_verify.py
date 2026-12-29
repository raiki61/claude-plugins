"""--land の、入れた後の検証（会社の形の [land] の verify。landverify.py）と、落ちたときに入れた commit を戻す道の試験。戻す commit は本物の
git で作る（World・Ports）。検証とゲートのコマンドは、終わりの値を試験が決める偽物。"""

from __future__ import annotations

import typing
import unittest

from . import DISPATCH  # noqa: F401
import gitx
import landgate
import landverify

from .land_cases import LandCase, Ports, World, git

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from landtypes import Checker

RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "gate"\nverify = "verify"\nqueue = "land-queue"\n'


class Verify(LandCase):
    def setUp(self) -> None:
        super().setUp()
        self.w = World(self.tmp, {".claude/company.toml": RULES, "README.md": "r\n"})
        self.ports = Ports(self.w, attrs={"name": "a"})
        self.before = self.w.origin("main")
        self.ran: list[str] = []

    def checker(self, *verdicts: int, during: Callable[[], object] = lambda: None, gates: tuple[int, ...] = ()) -> Checker:
        """ゲートは gates を、検証は verdicts を順に返す（尽きたら 0）。during は 1 回目の検証の間に起きること。"""
        left, gate = list(verdicts), list(gates)

        def run(command: str, cwd: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
            self.ran.append(command)
            if command == "gate":
                return (gate.pop(0) if gate else 0), "ゲートの出力"
            self.assertEqual((env or {}).get(landgate.WORKS_LAND_TIP), self.w.origin("main"))   # 入れ終えた先頭を渡す
            if self.ran.count("verify") == 1:
                during()
            return (left.pop(0) if left else 0), "赤の run 77\n落ちた試験: alpha\n"
        return run

    def tree(self, rev: str) -> str:
        git("-C", self.w.source, "fetch", "-q", "origin")
        return git("-C", self.w.source, "rev-parse", f"{rev}^{{tree}}")

    def test_a_blamed_landing_is_undone_through_the_same_gate_and_told_to_the_department(self) -> None:
        self.w.work("a.txt", "1\n")
        landed = self.w.work("a.txt", "2\n")
        code, out = self.land(self.w, self.ports, checker=self.checker(landverify.BLAMED))
        self.assertEqual((code, self.ran), (1, ["gate", "verify", "gate", "verify"]), out)
        self.assertEqual(self.tree("origin/main"), self.tree(self.before))   # 2 commit とも戻った
        message = git("-C", self.w.source, "log", "-1", "--format=%B", "origin/main")
        self.assertIn("赤の run 77", message)   # CI の見張りが、直し済みと見分ける番号
        self.assertEqual(git("-C", self.w.source, "rev-parse", "origin/main~1"), landed)
        ((name, text),) = self.told
        self.assertEqual(name, "a")
        self.assertIn(f"git revert {self.w.origin('main')}", text)   # 入れ直すときの手

    def test_an_undo_that_is_red_too_is_not_undone_again(self) -> None:
        self.w.work()
        code, out = self.land(self.w, self.ports, checker=self.checker(landverify.BLAMED, landverify.BLAMED))
        self.assertEqual((code, self.ran.count("verify")), (1, 2), out)
        self.assertEqual(self.tree("origin/main"), self.tree(self.before))
        self.assertIn("入れた commit を戻したが、戻した後の検証は緑にならなかった", self.told[-1][1])   # 戻す commit は入っている

    def test_an_undo_that_the_gate_refuses_is_told_as_not_landed(self) -> None:
        landed = self.w.work()
        code, out = self.land(self.w, self.ports, checker=self.checker(landverify.BLAMED, gates=(0, 1)))
        self.assertEqual((code, self.w.origin("main")), (1, landed), out)
        self.assertIn("入れられなかった", self.told[-1][1])

    def test_commits_that_cancel_each_other_out_leave_nothing_to_undo(self) -> None:
        self.w.work("a.txt", "1\n")
        git("-C", self.w.dept, "revert", "--no-edit", "HEAD")
        code, out = self.land(self.w, self.ports, checker=self.checker(landverify.BLAMED))
        self.assertEqual((code, self.ran.count("verify")), (1, 1), out)
        self.assertTrue(gitx.is_clean(self.w.dept))   # 途中の打ち消しを残さない
        self.assertIn("自動では戻さなかった", self.told[-1][1])

    def test_a_green_landing_or_a_failure_without_a_culprit_keeps_the_commit(self) -> None:
        for verdict, want in ((0, 0), (1, 1), (127, 1)):   # 1 と 127 は、コマンド自身の失敗でも返る値
            with self.subTest(verdict=verdict):
                head = self.w.work(f"v{verdict}.txt")
                self.told.clear()
                code, out = self.land(self.w, self.ports, checker=self.checker(verdict))
                self.assertEqual((code, self.w.origin("main")), (want, head), out)
                self.assertEqual(bool(self.told), bool(want))   # 落ちたら部署に頼む

    def test_an_undo_that_cannot_be_made_keeps_the_commits_and_a_clean_place(self) -> None:
        def more_work() -> None:
            self.w.work("later.txt")

        def clash() -> None:   # 後から入った変更が、入れた行を書き換えた
            other = f"{self.tmp}/other"
            git("clone", "-q", self.w.remote, other)
            with open(f"{other}/a.txt", "w", encoding="utf-8") as f:
                f.write("ほかの部署\n")
            git("-C", other, "commit", "-qam", "ほかの部署")
            git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        for name, during in (("部署が次の commit を積んだ", more_work), ("ぶつかる", clash)):
            with self.subTest(name):
                self.ran.clear()
                self.w.work("a.txt", f"{name}\n")
                code, out = self.land(self.w, self.ports, checker=self.checker(landverify.BLAMED, during=during))
                self.assertEqual((code, self.ran.count("verify")), (1, 1), out)   # 戻す commit を入れに行かない
                self.assertTrue(gitx.is_clean(self.w.dept))
                self.assertIn("自動では戻さなかった", self.told[-1][1])


if __name__ == "__main__":
    unittest.main()
