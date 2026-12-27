"""--land の上書きのゲート・知らせ・ほかの mode・--dry-run（test_land.py の続き。共通の物は land_cases.py）。"""

from __future__ import annotations

import itertools
import os
import pathlib
import sys
import typing
import unittest
from unittest import mock

from .portstubs import swap
from . import DISPATCH  # noqa: F401
import config
import dispatch
import shapes
import gitx
import landgate
import landing
from nodes import clean, land, landcheck

from . import scratch, write
from .land_cases import git, commit, World, FakeGh, Ports, FakeWorld, FakePorts, LandCase, CI_RULES, CI_FILES
from .typed import given, noted, skill

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cleantypes import DeptRow
    from porttypes import BranchPr


class OverwriteGate(LandCase):
    """書き換えの取り合いのゲート: 部署がメインブランチを知った後にほかの部署がメインブランチへ入れた行を、部署のブランチが消していれば止める。"""

    RULES = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\n'

    def world(self) -> World:
        w = World(self.tmp, {".claude/company.toml": self.RULES, "calc.py": "def add():\n    pass\n"})
        self.base = w.origin("main")   # この部署がメインブランチを知った位置
        other = os.path.join(self.tmp, "other")   # 作業の部署が div をメインブランチに入れる
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "calc.py"), "def add():\n    pass\ndef div():\n    pass\n")
        self.div = commit(other, "div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")   # 担当がメインブランチの先頭からブランチを切った
        return w

    def ports(self, w: World, base: bool = True) -> Ports:
        attrs = {"name": "a", "session": "s1", "role": "worker", **({"base": self.base} if base else {})}
        return Ports(w, attrs=attrs)

    def test_removing_lines_another_department_added_stops_and_says_which(self) -> None:
        w = self.world()
        before = w.origin("main")
        w.work("calc.py", "def add():\n    pass\ndef sub():\n    pass\n")   # 前に読んだ中身で書き直し、div を消した
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("calc.py:3「def div():」", text)
        self.assertIn(self.div[:7], text)
        self.assertIn("div を足す", text)
        self.assertIn("--keep-removal", text)

    def test_keep_removal_lands_on_purpose(self) -> None:
        w = self.world()
        head = w.work("calc.py", "def add():\n    pass\n")
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""), keep_removal=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("--keep-removal で通す", out)

    def test_keeping_the_lines_passes_and_moves_the_known_position(self) -> None:
        w = self.world()
        head = w.work("calc.py", "def add():\n    pass\ndef div():\n    pass\ndef sub():\n    pass\n")
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertIn("書き換えの取り合いのゲート: 通った", out)
        self.assertEqual(gitx.worktree_attrs(w.dept).get("base"), head, "入れた後のメインブランチを、次のゲートの位置にする")

    def test_department_without_the_known_position_is_noted_and_not_checked(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": self.RULES, "calc.py": "def add():\n    pass\n"})
        w.move_main("calc.py", "def add():\n    pass\ndef div():\n    pass\n")
        w.g.fetch(w.dept, "main")
        w.g.local["feat/a"] = given(w.g.rev(w.dept, "origin/main"))   # 担当がメインブランチの先頭からブランチを切った
        head = w.work("calc.py", "def add():\n    pass\n")
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)
        self.assertIn("メインブランチを知った位置（company.base）の記録が無い", out)

    def test_dry_run_reports_the_stop_without_typing(self) -> None:
        w = self.world()
        w.work("calc.py", "def add():\n    pass\n")
        ports = self.ports(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 1, out)
        self.assertIn("止まる見立て", out)
        self.assertEqual(self.told, [])


class Notices(LandCase):
    """--land の止めない知らせ（タスク 3d08a5）: 検査の基準のファイル（[land] の baselines）を緩める書き換えと、部署の受け持ち（[[skills]] の
    paths）の外のファイルの変更を、出力に必ず出す。どちらもゲートを止めない。"""

    SHAPE = ('[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\nbaselines = ["base.json"]\n\n'
             '[[skills]]\nname = "a"\npaths = ["a/"]\n\n[[skills]]\nname = "b"\npaths = ["b/", "b/c/"]\n')

    def world(self, shape: str | None = None) -> FakeWorld:
        return FakeWorld(self.tmp, {".claude/company.toml": shape or self.SHAPE, "base.json": '{"x.py": 1}\n', "README.md": "r\n"})

    def test_loosened_baseline_and_files_outside_the_duty_are_noted_and_still_land(self) -> None:
        w = self.world()
        head = w.g.commit(w.dept, {"a/1.txt": "1\n", "b/2.txt": "2\n", "c.txt": "c\n", "base.json": '{"x.py": 2, "y.py": 1}\n'}, "作業")
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head, "知らせだけで止めない")
        self.assertIn("検査の基準を緩める書き換え", out)
        self.assertIn("base.json で 2 件緩めた（x.py 1→2、y.py 新規→1）", out)
        self.assertIn("受け持ち「a」の paths の外", out)
        self.assertIn("- b: b/2.txt", out)
        self.assertIn("- 受け持ちの無いファイル（作業）: c.txt\n", out)
        self.assertNotIn("a/1.txt", out)
        self.assertNotIn("- 受け持ちの無いファイル（作業）: base.json", out, "基準のファイルは受け持ちの外の照合に入れない")

    def test_inside_the_duty_and_tightened_baseline_say_nothing(self) -> None:
        w = self.world()
        w.g.commit(w.dept, {"a/1.txt": "1\n", "base.json": '{"x.py": 0}\n'}, "作業")
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertNotIn("検査の基準を緩める", out)
        self.assertNotIn("paths の外", out)

    def test_duty_without_paths_is_not_checked(self) -> None:
        w = self.world(self.SHAPE.replace('name = "a"\npaths = ["a/"]\n', 'name = "a"\n'))
        w.g.commit(w.dept, {"b/2.txt": "2\n"}, "作業")
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertNotIn("paths の外", out)

    def test_dry_run_shows_the_notices_too(self) -> None:
        w = self.world()
        w.g.commit(w.dept, {"c.txt": "c\n"}, "作業")
        code, out = self.land(w, FakePorts(w), dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("- 受け持ちの無いファイル（作業）: c.txt\n", out)


class NoticeParts(unittest.TestCase):
    """受け持ちの外と基準の緩みを見る部品（landcheck.owners・outside・loosened・read_rules の baselines）。"""

    SKILLS = [skill("docs", paths=["docs/"]), skill("std", paths=["docs/standards/"]),
              skill("top", paths=["*.md"]), skill("any")]

    def test_longest_pattern_owns_the_file(self) -> None:
        self.assertEqual(landcheck.owners(self.SKILLS, "docs/standards/a.md"), ["std"])
        self.assertEqual(landcheck.owners(self.SKILLS, "docs/a.md"), ["docs"])
        self.assertEqual(landcheck.owners(self.SKILLS, "README.md"), ["top"])
        self.assertEqual(landcheck.owners(self.SKILLS, "x/y.py"), [])

    def test_same_length_shares_the_file(self) -> None:
        skills = [skill("p", paths=["x/"]), skill("q", paths=["x/"])]
        self.assertEqual(landcheck.owners(skills, "x/1"), ["p", "q"])
        self.assertEqual(landcheck.outside(skills, skills[1], ["x/1"]), {})

    def test_outside_groups_by_owner_and_skips_duties_without_paths(self) -> None:
        got = landcheck.outside(self.SKILLS, self.SKILLS[0], ["docs/a.md", "docs/standards/b.md", "z.py"])
        self.assertEqual(got, {"std": ["docs/standards/b.md"], "": ["z.py"]})
        self.assertIsNone(landcheck.outside(self.SKILLS, self.SKILLS[3], ["z.py"]))
        self.assertIsNone(landcheck.outside(self.SKILLS, None, ["z.py"]))

    def test_outside_text_caps_the_list(self) -> None:
        text = landcheck.outside_text("docs", {"": [f"f{i}" for i in range(landcheck.SHOWN + 2)]})
        self.assertIn("ほか 2 件", text)

    def test_loosened(self) -> None:
        self.assertIsNone(landcheck.loosened("b.json", '{"a": 1}', '{"a": 1}'))
        self.assertIsNone(landcheck.loosened("b.json", '{"a": 2}', '{"a": 1}'))
        self.assertEqual(landcheck.loosened("b.json", '{"f": {"r": 1}}', '{"f": {"r": 3}}'), "b.json で 1 件緩めた（f の r 1→3）")
        self.assertEqual(landcheck.loosened("b.json", None, '{"a": 0}'), "b.json で 1 件緩めた（a 新規→0）")
        self.assertEqual(landcheck.loosened("b.json", '{"a": 1}', None), "b.json を消した")
        self.assertIn("JSON として読めない", given(landcheck.loosened("b.json", '{"a": 1}', "{")))

    def test_baselines_rule(self) -> None:
        d = scratch(prefix="dispatch-rules-")
        path = os.path.join(d, "company.toml")
        write(path, '[land]\nmode = "none"\nbaselines = ["a.json"]\n')
        self.assertEqual(land.read_rules(path)["baselines"], ["a.json"])
        write(path, '[land]\nmode = "none"\nbaselines = "a.json"\n')
        got = land.read_rules(path)
        self.assertEqual(got["baselines"], [])
        self.assertTrue(any("land.baselines" in p for p in got["problems"]), got["problems"])


class OverwriteGateRenames(LandCase):
    """書き換えの取り合いのゲートと、ファイルの名前の付け替え: 名前を替えて新しい名前へ運んだ行は消したと数えず、本当に消した行では止める。"""

    RULES = OverwriteGate.RULES
    BODY = "".join(f"def f{i}():\n    return {i}\n" for i in range(10))   # 名前の付け替えと見なされるだけの、変えない行

    def world(self) -> World:
        w = World(self.tmp, {".claude/company.toml": self.RULES, "calc.py": self.BODY})
        self.base = w.origin("main")   # この部署がメインブランチを知った位置
        return w

    def add_div_on_main(self, w: World) -> None:
        """作業の部署が、古い名前の calc.py へ div をメインブランチに入れる。"""
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", w.remote, other)
        write(os.path.join(other, "calc.py"), self.BODY + "def div():\n    pass\n")
        self.div = commit(other, "div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")

    def ports(self, w: World) -> Ports:
        return Ports(w, attrs={"name": "a", "session": "s1", "role": "worker", "base": self.base})

    def test_renamed_branch_carries_lines_main_added_to_the_old_name(self) -> None:
        w = self.world()
        git("-C", w.dept, "mv", "calc.py", "math.py")   # 部署がブランチで名前を替えた
        commit(w.dept, "calc.py を math.py にする")
        self.add_div_on_main(w)   # その間に、ほかの部署が古い名前へ行を入れた
        code, out = self.land(w, self.ports(w), checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 0, out)
        self.assertIn("書き換えの取り合いのゲート: 通った", out)
        landed = git("--git-dir", w.remote, "show", "refs/heads/main:math.py")
        self.assertIn("def div():", landed, "リベースで新しい名前へ運んだ行を残して入れる")

    def test_renaming_and_really_removing_the_lines_stops(self) -> None:
        w = self.world()
        self.add_div_on_main(w)
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")   # 担当がメインブランチの先頭からブランチを切った
        git("-C", w.dept, "mv", "calc.py", "math.py")
        before = w.origin("main")
        w.work("math.py", self.BODY)   # 名前を替え、前に読んだ中身で書き直して div を消した
        self.assertIn("rename from calc.py", gitx.diff_zero(w.dept, before, "HEAD"), "名前の付け替えとして読む形で試す")
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("calc.py:21「def div():」", text)   # main での古い名前と行番号で示す
        self.assertIn(self.div[:7], text)
        self.assertIn("div を足す", text)

    def test_removing_lines_main_added_while_renaming_stops(self) -> None:
        w = self.world()
        other = os.path.join(self.tmp, "other")   # 作業の部署が、名前を math.py に替えて div を足し、メインブランチに入れた
        git("clone", "-q", w.remote, other)
        git("-C", other, "mv", "calc.py", "math.py")
        write(os.path.join(other, "math.py"), self.BODY + "def div():\n    pass\n")
        self.div = commit(other, "math.py にして div を足す")
        git("-C", other, "push", "-q", "origin", "HEAD:refs/heads/main")
        git("-C", w.dept, "fetch", "-q", "origin")
        git("-C", w.dept, "reset", "-q", "--hard", "origin/main")
        before = w.origin("main")
        w.work("math.py", self.BODY.replace("def f0():", "def g0():"))   # f0 を書き換え、前に読んだ中身で div を消した
        ports = self.ports(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (0, ""))
        self.assertEqual(code, 1, out)
        self.assertEqual(w.origin("main"), before, "止めたのにメインブランチを進めた")
        [(_, text)] = self.told
        self.assertIn("math.py:21「def div():」", text)
        self.assertNotIn("math.py:1「", text, "名前の付け替えで運んだだけの行は、ほかの部署が入れた行と数えない")

    def test_lines_that_look_like_headers_inside_a_hunk_are_contents(self) -> None:
        text = ("diff --git a/q.sql b/q.sql\nindex 1..2 100644\n--- a/q.sql\n+++ b/q.sql\n"
                "@@ -2,1 +1,0 @@\n--- a/x\n@@ -5,0 +5,1 @@\n+++ b/y\n")
        self.assertEqual(landcheck.hunks(text, side="old"), {"q.sql": [(2, 1, 1, 0, ["--- a/x"]), (5, 0, 5, 1, ["+++ b/y"])]})
        self.assertEqual(list(landcheck.hunks(text)), ["q.sql"])


class OtherModes(LandCase):
    def test_no_rules_does_nothing(self) -> None:
        w = FakeWorld(self.tmp)
        before = w.origin("main")
        w.work()
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 0)
        self.assertIn("何もしない", out)
        self.assertEqual(w.origin("main"), before)

    def test_pr_mode_pushes_the_branch_and_opens_a_pr(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        gh = FakeGh()
        code, out = self.land(w, FakePorts(w, gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [("feat/a", "main")])
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("https://pr/1", out)

    PR_CHECK = '[land]\nmode = "pr"\npr_check = "見る"\n'

    def test_pr_mode_runs_the_company_check_on_the_head_and_goes_on_when_it_passes(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": self.PR_CHECK})
        head = w.work()
        asked: list[tuple[str, str, Mapping[str, str] | None]] = []

        def checker(command: str, place: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
            asked.append((command, place, env))
            return 0, "記録 r1\n"

        gh = FakeGh()
        code, out = self.land(w, FakePorts(w, gh), checker=checker)
        self.assertEqual(code, 0, out)
        self.assertEqual(asked, [("見る", w.dept, {"WORKS_PR_HEAD": head, "WORKS_PR_BASE": "origin/main"})])
        self.assertEqual(gh.prs, [("feat/a", "main")])
        self.assertIn("記録 r1", out)

    def test_pr_mode_neither_pushes_nor_opens_a_pr_when_the_company_check_fails(self) -> None:
        opened: BranchPr = {"number": 5, "state": "OPEN", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"}
        for dry_run, open_pr in itertools.product((False, True), (None, opened)):
            with self.subTest(dry_run=dry_run, open_pr=bool(open_pr)):
                w = FakeWorld(scratch(dir=self.tmp), {".claude/company.toml": self.PR_CHECK})
                w.work()
                gh = FakeGh(open_pr=open_pr) if open_pr else FakeGh()
                code, out = self.land(w, FakePorts(w, gh=gh), dry_run=dry_run, checker=lambda *a: (3, "直し方: 見直しをかける\n"))
                self.assertEqual(code, 1, out)
                self.assertEqual(gh.prs, [])
                self.assertFalse(w.has("feat/a"), "止めたのにブランチを push した")
                self.assertIn("直し方: 見直しをかける", out)

    def test_pr_mode_asks_for_nothing_when_the_company_writes_no_check(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        w.work()
        gh = FakeGh()
        asked: list[tuple[object, ...]] = []
        code, out = self.land(w, FakePorts(w, gh), checker=lambda *a: noted(asked, a, (1, "")))
        self.assertEqual((code, asked), (0, []), out)
        self.assertEqual(gh.prs, [("feat/a", "main")])

    def test_pr_mode_second_land_pushes_and_reuses_the_open_pr(self) -> None:
        # 2 回目の --land: 開いた PR が在れば gh pr create を呼ばず（already exists で断られる）、push だけして成功で返す
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        gh = FakeGh(open_pr={"number": 5, "state": "OPEN", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"})
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [])
        self.assertEqual(gh.asked_bases, ["main"])   # ほかのマージ先の開いた PR を拾わないよう、マージ先で絞って問う
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("push しただけ: https://pr/5", out)

    def test_pr_mode_opens_a_new_pr_when_the_old_ones_are_closed(self) -> None:
        olds: tuple[BranchPr, ...] = ({"number": 5, "state": "MERGED", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"},
                                      {"number": 6, "state": "CLOSED", "head_sha": "0" * 40, "base": "release/1", "url": "https://pr/6"})
        for old in olds:
            with self.subTest(old=old["number"]):
                w = FakeWorld(scratch(dir=self.tmp), {".claude/company.toml": '[land]\nmode = "pr"\n'})
                w.work()
                gh = FakeGh(open_pr=old)
                code, out = self.land(w, FakePorts(w, gh=gh))
                self.assertEqual(code, 0, out)
                self.assertEqual(gh.prs, [("feat/a", "main")])
                self.assertIn("PR を出した: https://pr/1", out)

    def test_pr_mode_stops_without_a_new_pr_when_the_open_pr_is_stacked_on_another_branch(self) -> None:
        # 2026-11-28、example-app: ブランチの開いた PR #3098 のマージ先が #3096 のブランチだったのに、--land が main への #3112 を
        # 新しく立てた（タスク a82db6）。push だけして PR は出さず、止めて、待つかマージ先を替えるかを示す
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        head = w.work()
        gh = FakeGh(pulls=[{"number": 3112, "state": "CLOSED", "head_sha": "0" * 40, "base": "main", "url": "https://pr/3112"},
                           {"number": 3098, "state": "OPEN", "head_sha": "0" * 40, "base": "fix/parent", "url": "https://pr/3098"}])
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 1, out)
        self.assertEqual(gh.prs, [])
        self.assertEqual(w.origin("feat/a"), head)
        self.assertIn("止めた", out)
        self.assertIn("https://pr/3098", out)
        self.assertIn("fix/parent", out)
        self.assertIn("gh pr edit https://pr/3098 --base main", out)

    def test_pr_mode_reuses_the_open_pr_to_main_even_beside_a_stacked_one(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        w.work()
        gh = FakeGh(pulls=[{"number": 6, "state": "OPEN", "head_sha": "0" * 40, "base": "release/1", "url": "https://pr/6"},
                           {"number": 5, "state": "OPEN", "head_sha": "0" * 40, "base": "main", "url": "https://pr/5"}])
        code, out = self.land(w, FakePorts(w, gh=gh))
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [])
        self.assertIn("push しただけ: https://pr/5", out)

    def test_role_override(self) -> None:
        w = FakeWorld(self.tmp, {**CI_FILES, ".claude/company.toml": CI_RULES + '[land.roles.research]\nmode = "none"\n'})
        w.work()
        code, out = self.land(w, FakePorts(w, attrs={"name": "a", "role": "research"}))
        self.assertEqual(code, 0)
        self.assertIn("何もしない", out)

    def test_local_check_gate(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        head = w.work()
        ran: list[tuple[str, str, Mapping[str, str] | None]] = []
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: noted(ran, (cmd, cwd, env), (0, "ok")))
        self.assertEqual(code, 0, out)
        self.assertEqual(ran, [("tools/check", w.dept, landgate.land_env(head, "feat/a", "feat/a"))])
        self.assertEqual(w.origin("main"), head)

    def test_run_check_adds_the_given_variables_to_the_environment(self) -> None:
        command = f'"{sys.executable}" -c "import os; print(os.environ[\'WORKS_LAND_KEY\'], os.environ[\'PYTHONIOENCODING\'], end=\'\')"'
        self.assertEqual(landgate.run_check(command, self.tmp, {"WORKS_LAND_KEY": "k"}), (0, "k utf-8"))

    def test_local_check_red(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        before = w.origin("main")
        w.work()
        ports = FakePorts(w)
        code, out = self.land(w, ports, checker=lambda cmd, cwd, env=None: (1, "line1\n壊れた\n"))
        self.assertEqual(code, 1)
        self.assertEqual(w.origin("main"), before)
        self.assertIn("壊れた", self.told[0][1])

    def test_local_check_red_shows_the_error_before_a_pile_of_warnings(self) -> None:
        # 警告の行が上限の字数を超え、エラーの行が後ろ（終わりの行の外の前も）に在っても、要点にエラーの行が出る（タスク e7c495）
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        w.work()
        warns = [f"WARN  reference/{'x' * 120}-{i}.md: 古い" for i in range(40)]
        said = "\n".join(["ERROR 先の誤り", *warns, "ERROR 後ろの誤り", "check: all / 2 errors / 40 warnings"])
        self.assertGreater(len("".join(warns)), landcheck.ASK_CHARS)
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: (1, said))
        self.assertEqual(code, 1)
        told = self.told[0][1]
        self.assertIn("失敗の要点: ERROR 先の誤り / ERROR 後ろの誤り / check: all / 2 errors / 40 warnings / 警告の行 40 本は省いた", told)
        self.assertNotIn("WARN", told)

    def test_red_text_keeps_the_warnings_when_no_line_is_an_error(self) -> None:
        # 警告を誤りとして止めるゲートでは、警告の行が赤の訳なので残す
        self.assertIn("失敗の要点: WARN a / WARN b", landcheck.red_text("b", "w", ["WARN a", "WARN b"]))

    def test_red_text_reads_a_warning_that_names_an_error_as_a_warning(self) -> None:
        text = landcheck.red_text("b", "w", ["WARN link error in x", "壊れた", "FAILED test_a", "AssertionError: 版が据え置き"])
        self.assertIn("失敗の要点: FAILED test_a / AssertionError: 版が据え置き / 警告の行 1 本は省いた / 壊れた", text)

    def test_python_cache_the_department_made_does_not_stop_the_landing(self) -> None:
        # .gitignore の無いリポジトリで、部署が試しに import して作った __pycache__ は、ローカルだけの無視の決まりで数えない
        w = World(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "c"\n'})
        head = w.work()
        cache = pathlib.Path(w.dept, "src", "__pycache__")
        cache.mkdir(parents=True)
        (cache / "calc.cpython-314.pyc").write_bytes(b"x")
        code, out = self.land(w, Ports(w), checker=lambda cmd, cwd, env=None: (0, "ok"))
        self.assertEqual(code, 0, out)
        self.assertEqual(w.origin("main"), head)

    def test_bad_rules_stop(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\n'})
        w.work()
        code, out = self.land(w, FakePorts(w))
        self.assertEqual(code, 2)
        self.assertIn("land.gate", out)


class DryRun(LandCase):
    """--land --dry-run は決まりと見立てを出すだけで、origin・ローカルの ref・部署の窓・ゲートのどれにも書かない。"""

    def snapshot(self, w: World) -> tuple[str, str, str]:
        return (git("--git-dir", w.remote, "for-each-ref"), git("-C", w.source, "for-each-ref"),
                git("-C", w.source, "worktree", "list", "--porcelain"))

    def test_ci_gate_reports_the_plan_and_writes_nothing(self) -> None:
        w = World(self.tmp, {**CI_FILES, "x.py": "1\n"})
        head = w.work(rel="x.py", text="2\n")
        before = self.snapshot(w)
        gh = FakeGh()
        ports = Ports(w, gh)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("取り込み方 ff-after-ci、ゲート release/*", out)
        self.assertNotIn("版上げ", out)
        self.assertIn(f"- {head[:7]} ", out)
        self.assertIn("release/a", out)
        self.assertEqual(self.snapshot(w), before, "空打ちなのに ref か worktree を書いた")
        self.assertEqual(git("-C", w.dept, "status", "--porcelain"), "", "空打ちなのに部署の場所のファイルを書き換えた")
        self.assertEqual((gh.asked, gh.prs, self.told, ports.term.prompts), (0, [], [], []))

    def test_main_moved_reports_the_rebase_without_fetching_or_asking(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        w.work()
        w.move_main()
        before = w.g.snapshot()
        ports = FakePorts(w)
        code, out = self.land(w, ports, dry_run=True)
        self.assertEqual(code, 1, out)
        self.assertIn("リベースし", out)
        self.assertEqual(w.g.snapshot(), before, "空打ちなのにメインブランチを取り直した")
        self.assertEqual(self.told, [])

    def test_local_check_is_not_run(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "tools/check"\n'})
        w.work()
        before = w.g.snapshot()
        ran: list[str] = []
        code, out = self.land(w, FakePorts(w), checker=lambda cmd, cwd, env=None: noted(ran, cmd, (0, "")), dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(ran, [])
        self.assertIn("ローカルの検証 tools/check", out)
        self.assertEqual(w.g.snapshot(), before)

    def test_pr_mode_neither_pushes_nor_opens_a_pr(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": '[land]\nmode = "pr"\n'})
        w.work()
        gh = FakeGh()
        code, out = self.land(w, FakePorts(w, gh), dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.prs, [])
        self.assertFalse(w.has("feat/a"))

    def test_already_landed_reports_the_tidy_without_retiring(self) -> None:
        w = FakeWorld(self.tmp, CI_FILES)
        head = w.work()
        w.g.push(w.dept, head, "main")
        row: DeptRow = {"path": w.dept, "removable": True, "branch": "feat/a", "reason": None, "name": None, "account": None, "session": None,
                        "config_dir": None, "state": "none", "pid": None, "pr_head": None, "waiting": [], "former": []}
        rows: Callable[[object, object, object, object], list[DeptRow]] = lambda cfg, repo, ports, found: [row]  # noqa: E731
        with mock.patch.object(clean, "retire") as retire:
            code, out = self.land(w, FakePorts(w), rows=rows, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("もうメインブランチ main に入っている", out)
        self.assertIn("部署を片付ける", out)
        retire.assert_not_called()

    def test_the_entry_passes_dry_run_to_land(self) -> None:
        got: dict[str, object] = {}
        with mock.patch.object(config, "load", return_value=None), \
                mock.patch.object(shapes, "_department_repo", return_value="repo"), \
                swap(landing, "main", landing.main)(lambda *a, **k: got.update(k) or 0):
            self.assertEqual(dispatch.main(["--land", "a", "--dry-run"], ports=type("P", (), {"cwd": lambda self: "/"})()), 0)
        self.assertTrue(got.get("dry_run"))
