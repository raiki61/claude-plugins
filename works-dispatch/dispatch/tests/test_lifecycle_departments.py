"""部署の場所・窓の扱い（立て直さない・片付けない・ブランチを離れた部署・自分の番でなくなった PR の部署の窓）を入口から。"""

from __future__ import annotations

import contextlib
import itertools
import pathlib
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from .dispatch_cases import FakePorts, pr
from .portstubs import swap
import catchup_ask
import askflow
from nodes import clean
from ports import term
from .lifecycle_cases import LifecycleWorld, run_main, line
from .worlds import show_agent
from .typed import acted, branch_pr, given

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator
    from typing_extensions import Unpack
    from asktypes import StartDept
    from porttypes import Pane, Session
    from wiring import Ports
    import porttypes
    from cleantypes import Released


class LifecycleDepartments(LifecycleWorld):

    def test_departments_place_is_never_refreshed_closed_or_tidied_by_the_listing(self) -> None:
        # 部署の作業場（属性 company.role を持つ worktree）の会話は、一覧の回のどの道でも /exit しない（2026-10-29、example-app）。
        # PR の部署かは役だけで決まり、前の版が PR を開いた場所に残した印（company.opened）を持つ作業の部署も同じ（2026-12-11、
        # example-app で印の残る作業の部署を PR の部署として開き直した。タスク 18d4d2）
        for case, leftover in itertools.product(("refresh", "off_turn", "merged"), ({}, {"opened": "pr"})):
            with self.subTest(case, leftover=leftover):
                self.setUp()
                path = self.place(3)
                for k, v in leftover.items():
                    self.g.set_worktree_attr(path, k, v)
                ports = FakePorts([pr(3)] if case == "refresh" else [], git=self.g)
                self.talking_in(ports, path)
                ports.acts = {3: acted(500.0)}
                if case == "off_turn":
                    ports.branch_prs = {"feat/3": branch_pr(3, "OPEN", self.g.head_sha(path))}
                if case == "merged":
                    self.merged(ports, 3, path)
                self.department(path)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                self.assertEqual(ports.term.writes, [], out)
                self.assertTrue(pathlib.Path(path).exists())
                if case == "refresh":
                    self.assertIn("#3: 部署「部署の作業」の作業場のブランチなので開かない（レビューの返しは --ask '部署の作業' --text <タスク> で部署へ回す）", out)

    def test_a_departments_pr_with_threads_i_owe_is_asked_of_the_department(self) -> None:
        # 持ち主 2026-11-02 の決め: 返していない人のスレッドが残る部署の PR は、「開かない」の 1 行で済ませずに部署に頼む
        path, ports = self.owed_department()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある → 部署に頼む（試し打ちなので頼んでいない）", out)
        self.assertNotIn("作業場のブランチなので開かない", out)
        self.assertEqual(ports.term.writes, [])
        # 部署が前のタスクをまだ結果報告していなければ、重ねて頼まない
        self.g.set_worktree_attr(path, "ask", "q9")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある。タスク番号 q9 をまだ結果報告していないので、重ねて頼まない", out)
        # 窓に会話が居なければ、--nudge で戻す案内も同じ行に添える
        for x in ports.term._panes:
            x["agent"] = None
        ports.term.talking.clear()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("重ねて頼まない。部署の窓に会話が居ない。タスク番号 q9 を結果報告していないので、--nudge '部署の作業' で戻して結果報告を促す", out)

    @contextlib.contextmanager
    def asks_taken(self) -> Iterator[list[argparse.Namespace]]:
        """部署に頼む口（askflow.ask）を、積んだと答える偽物に替える。頼まれた引数の並び。"""
        asked = []

        def ask(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int:
            asked.append(a)
            print(f"タスク番号 {a.ask_id} を部署「{a.ask}」に積んだ")
            return 0
        with swap(askflow, "ask", askflow.ask)(ask):
            yield asked

    def test_asking_a_department_names_the_pr_and_writes_the_record(self) -> None:
        path, ports = self.owed_department()
        with self.asks_taken() as asked:
            rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual([(ns.ask, ns.dry_run) for ns in asked], [("部署の作業", False)])
        # タスクの文は 1 行で、PR の番号・URL・返していないスレッドの本数（外から渡した値）が届く
        self.assertNotIn("\n", asked[0].text)
        self.assertIn("PR #3（u3）に、返事を待たれている人のレビューのスレッドが 2 本ある", asked[0].text)
        self.assertIn(f"→ 部署に頼んだ（タスク番号 {asked[0].ask_id}）", out)
        # 頼んだ控えは部署の属性に書く（dispatch-sent.json は 2026-12-10 に消した）
        self.assertEqual(given(catchup_ask.review_of(Attrs.of(self.g.worktree_attrs(path))))["ask"], asked[0].ask_id)

    def test_a_department_that_answered_is_asked_again_only_after_new_words(self) -> None:
        path, ports = self.owed_department()
        with self.asks_taken() as asked:
            run_main(self.cfg, ports)
            rec = catchup_ask.review_of(Attrs.of(self.g.worktree_attrs(path)))
            # 部署が結果報告した後も、頼んだ後に自分のほかの人の動きが無ければ頼み直さない。head が替わっても（部署の push）数えない
            self.g.set_worktree_attr(path, "ask", given(given(rec)["ask"]))
            self.g.set_worktree_attr(path, "delivered", given(given(rec)["ask"]))
            ports.acts = {3: acted(given(rec)["at"], "b" * 40)}
            rc, out = run_main(self.cfg, ports)
            self.assertIn(f"前に頼んだ（タスク番号 {given(rec)['ask']}）後に自分のほかの人の動きが無いので、頼み直さない", out)
            self.assertEqual(len(asked), 1)
            # 頼んだ後に人が動いたら、もう一度頼む
            ports.acts = {3: acted(given(rec)["at"] + 1)}
            rc, out = run_main(self.cfg, ports)
            self.assertEqual(len(asked), 2, out)

    def test_a_department_that_fails_to_take_the_ask_leaves_no_record(self) -> None:
        path, ports = self.owed_department()
        with swap(askflow, "ask", askflow.ask)(lambda a, ports, cwd, task: (print("止めた: 名前が無い"), 1)[1]):
            rc, out = run_main(self.cfg, ports)
        self.assertIn("部署に頼めなかった（終了の値 1。次の回で頼み直す）。--ask の出力:\n  止めた: 名前が無い", out)
        self.assertIsNone(catchup_ask.review_of(Attrs.of(self.g.worktree_attrs(path))))

    # PC の再起動で部署の窓がシェルだけになった（2026-11-01、example-app の部署「1911の詳しさの列」。タスク番号 29b389）。
    # 開かない訳の行に、窓に会話が居ないことを添える。窓には何も打たない
    def talking_department(self) -> tuple[str, FakePorts, Pane]:
        """自分の番の PR #3 の部署が窓で話している形。(場所, 口, 窓のペイン)。"""
        path = self.place(3)
        ports = FakePorts([pr(3)], git=self.g)
        pane = self.talking_in(ports, path)
        ports.acts = {3: acted(500.0)}
        self.department(path)
        return path, ports, pane

    def listed_line(self, ports: FakePorts) -> str:
        """一覧を回して出る、部署の PR #3 を開かない訳の行。"""
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertEqual(ports.term.writes, [], out)
        return self.dept_line(out)

    def test_listing_says_when_a_departments_window_has_no_talk(self) -> None:
        path, ports, pane = self.talking_department()
        talking = self.listed_line(ports)   # 窓に会話が居る形の行（添える言葉が無い）
        self.assertNotIn("--nudge", talking)
        ports.term.talking.discard(pane["pane_id"])
        show_agent(ports.term, pane["pane_id"], None)
        # 会話が居なければ、同じ行の括弧の中に言葉を添える。受けたタスクを結果報告し終えていれば、戻す手（--nudge）は出さない
        away = self.listed_line(ports)
        self.assertTrue(away.startswith(talking[:-1]) and away != talking, (talking, away))
        self.assertNotIn("--nudge", away)
        self.g.set_worktree_attr(path, "ask", "q9")   # 結果報告していないタスクを持つなら、--nudge で戻す手を出す（--ask は戻しても新しいタスクを送らない）
        held = self.listed_line(ports)
        self.assertTrue(held.startswith(talking[:-1]) and held not in (talking, away), (talking, away, held))
        self.assertIn("q9", held)
        self.assertIn("--nudge '部署の作業'", held)

    def test_listing_adds_no_words_when_herdr_does_not_answer_about_the_window(self) -> None:
        # 窓に会話が居ない（受けたタスクも持つ）部署でも、herdr が窓を答えなければ、言葉を添えないだけで、行は会話が居る形と同じ
        path, ports, pane = self.talking_department()
        talking = self.listed_line(ports)
        ports.term.talking.discard(pane["pane_id"])
        show_agent(ports.term, pane["pane_id"], None)
        self.g.set_worktree_attr(path, "ask", "q9")
        with mock.patch.object(ports.term, "panes", side_effect=term.Error(["herdr"], "答えない")):
            self.assertEqual(self.listed_line(ports), talking)

    def test_a_branch_the_department_left_is_still_the_departments(self) -> None:
        # 2026-11-02 に example-app の部署「設計書の書き直し」が PR ごとに同じ作業場でブランチを替え、前の PR を自分の番の作業場として
        # 開いた（#2365）か、作業場の置き場の名前がぶつかって止まった（#2362）
        path, ports = self.switched_department()
        before = set(self.g.heads)
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」が前に作業場で開いていたブランチなので開かない（レビューの返しは --ask '部署の作業' --text <タスク> で部署へ回す）", out)
        self.assertEqual(set(self.g.heads), before, out)   # 新しい worktree を作らない
        self.assertEqual(ports.term.writes, [], out)

    def test_a_left_branch_open_in_another_worktree_is_that_places(self) -> None:
        # 部署が離れたブランチを、今ほかの worktree が開いていれば、その場所の物として今までどおりに扱う
        path, ports = self.switched_department()
        self.g.add_worktree(str(pathlib.Path(self.root, "mine-3")), "feat/3")
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 3).endswith("reuse"), out)   # その場所を使い直す見込みの行になり、新しい worktree は作らない
        self.assertNotIn("部署「部署の作業」", out)   # 部署の物として名指さない
        self.assertEqual(ports.term.writes, [], out)

    def test_threads_i_owe_on_a_left_branch_are_asked_of_the_department(self) -> None:
        path, ports = self.switched_department(owed=2)
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#3: 部署「部署の作業」の PR に、返していない人のスレッドが 2 本ある → 部署に頼む（試し打ちなので頼んでいない）", out)
        self.g.set_worktree_attr(path, "ask", "q9")   # 部署の属性は、部署の今の場所から読む
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("タスク番号 q9 をまだ結果報告していないので、重ねて頼まない", out)

    def test_the_department_that_left_last_owns_the_branch(self) -> None:
        path, ports = self.switched_department()
        other = self.g.add_worktree(str(pathlib.Path(self.root, "dept-b")), "feat/8", "origin/main")
        self.department(other, name="部署B")
        self.g.checkout(other, "feat/3", 200)
        self.g.checkout(other, "feat/7", 300, start="origin/main")
        rc, out = run_main(self.cfg, ports)
        self.assertIn("#3: 部署「部署B」が前に作業場で開いていたブランチなので開かない", out)

    def test_a_pr_place_beside_a_department_is_still_refreshed(self) -> None:
        # 部署の作業場を外しても、同じ回の部署でない PR の作業場は今までどおり送り直す（絞りすぎない）
        dept, path = self.place(3), self.place(1)
        ports = FakePorts([pr(1), pr(3)], git=self.g)
        self.talking_in(ports, dept)
        old = self.pr_department(ports, path, 1)
        ports.acts = {n: acted(500.0) for n in (1, 3)}
        self.department(dept)
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertTrue(line(out, 1).endswith("refreshed"), out)
        self.assertEqual(ports.stopped, ["s-pr1"])   # PR の部署の会話だけを止めた（部署の会話は止めない）
        self.assertIn(("close_workspace", old["workspace_id"]), ports.term.writes)

    def test_off_turn_departments_window_is_closed_and_its_conversation_and_worktree_kept(self) -> None:
        # 持ち主「部署も同じ扱いにして」（2026-10-29、example-app）: 窓だけ閉じ、裏の会話は /exit も stop もしない
        path, ports, pane = self.off_turn_department()
        rc, out = run_main(self.cfg, ports)
        self.assertEqual(rc, 0, out)
        self.assertIn("#3 部署「部署の作業」: 自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。返しは --ask '部署の作業' で回す）", out)
        self.assertEqual(ports.term.writes, [("send_keys", pane["pane_id"], "ctrl+z"), ("close_workspace", pane["workspace_id"])])
        self.assertTrue(pathlib.Path(path).exists())
        self.assertIn("feat/3", self.g.local)

    def test_a_department_with_a_left_branch_pr_in_my_turn_keeps_its_window(self) -> None:
        # 今のブランチ feat/3 の PR は自分の番でないが、前に開いていた feat/5 の PR #5 が自分の番に居る（タスク 759276。inspector の指摘）
        path, ports, pane = self.off_turn_department()
        self.g.local["feat/5"] = self.g.local["feat/3"]
        self.g.visits[path] = {"feat/5": 50, "feat/3": 50}
        ports._prs = [pr(5)]
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("#5: 部署「部署の作業」が前に作業場で開いていたブランチなので開かない", out)
        self.assertNotIn("部署の窓を閉じる", out)

    def test_dry_run_names_the_off_turn_departments_window_and_closes_nothing(self) -> None:
        path, ports, _ = self.off_turn_department()
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("#3 部署「部署の作業」: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）", out)
        self.assertEqual(ports.term.writes, [])

    def _write_a_draft(self, path: str) -> None:
        pathlib.Path(path, "draft.py").write_text("x\n")
        self.g.dirty.add(path)

    def test_off_turn_departments_window_with_work_left_is_kept_and_named(self) -> None:
        def talk(ports: FakePorts, **state: Unpack[Session]) -> None:
            ports.agents = [{**x, **state} for x in ports.agents]
        for case, leave, why in (   # leave は (部署の場所, 口, 窓のペイン) に、残っている仕事を作る
                ("busy", lambda path, ports, pane: talk(ports, status="busy"), "会話が作業中か回答待ち"),
                ("blocked", lambda path, ports, pane: talk(ports, state="blocked"), "会話が作業中か回答待ち"),
                ("ask", lambda path, ports, pane: self.g.set_worktree_attr(path, "ask", "a1b2c3"),
                 "結果報告していないタスク（タスク番号 a1b2c3）が在る"),
                ("commit", lambda path, ports, pane: self.g.commit(path, {}, "x"), "ローカルにしか無い commit か stash が有る"),
                ("file", lambda path, ports, pane: self._write_a_draft(path), "未コミットの変更が有る"),
                ("editor", lambda path, ports, pane: setattr(ports.term, "front", {pane["pane_id"]: ["vim"]}), "attach の画面でない物が動いている"),
                ("limited", lambda path, ports, pane: setattr(ports, "_limited", {3}), "whose-turn が材料を取り切れなかった")):
            with self.subTest(case):
                self.setUp()
                path, ports, pane = self.off_turn_department()
                leave(path, ports, pane)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(rc, 0, out)
                got = next((x for x in out.splitlines() if x.startswith("#3 ")), "")
                self.assertIn(why, got, out)
                self.assertIn("残した", got)
                self.assertEqual(ports.term.writes, [])

    def test_dry_run_keeps_the_departments_window_with_an_editor_in_front(self) -> None:
        path, ports, pane = self.off_turn_department()
        ports.term.front = {pane["pane_id"]: ["vim"]}
        rc, out = run_main(self.cfg, ports, "--dry-run")
        self.assertIn("attach の画面でない物が動いているので残した", out)
        self.assertNotIn("部署の窓を閉じる", out)

    def test_departments_window_that_cannot_be_closed_or_is_already_gone_is_named(self) -> None:
        cases: tuple[tuple[typing.Literal["close_failed", "none"], str], ...] = (("close_failed", "部署の窓を閉じられなかった（boom）"), ("none", "部署の窓は herdr にもう開いていなかった"))
        for status, said in cases:
            with self.subTest(status):
                self.setUp()
                path, ports, pane = self.off_turn_department()
                real_release = clean.release

                def release(source: str, path: str, h: porttypes.Term = term, status: typing.Literal["close_failed", "none"] = status) -> Released:
                    return {"status": status, "workspace": None, "detail": "boom"}
                clean.release = release
                self.addCleanup(setattr, clean, "release", real_release)
                rc, out = run_main(self.cfg, ports)
                self.assertIn(said, out)
                self.assertNotIn(("close_workspace", pane["workspace_id"]), ports.term.writes)
                self.assertTrue(pathlib.Path(path).exists())

    def test_delivered_departments_window_is_closed(self) -> None:
        path, ports, pane = self.off_turn_department()
        self.g.set_worktree_attr(path, "ask", "a1b2c3")
        self.g.set_worktree_attr(path, "delivered", "a1b2c3")
        rc, out = run_main(self.cfg, ports)
        self.assertIn(("close_workspace", pane["workspace_id"]), ports.term.writes)

    def test_on_turn_or_merged_departments_window_is_left_open(self) -> None:
        for case in ("on_turn", "merged"):
            with self.subTest(case):
                self.setUp()
                path, ports, _ = self.off_turn_department()
                if case == "on_turn":
                    ports._prs = [pr(3)]
                else:
                    self.merged(ports, 3, path)
                rc, out = run_main(self.cfg, ports)
                self.assertEqual(ports.term.writes, [], out)
                self.assertNotIn("部署の窓", out)


if __name__ == "__main__":
    import sys
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
