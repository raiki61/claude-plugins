"""--retire が、origin に残ったブランチや別のブランチに入った先頭の部署を畳む手（RetireFold）と、一覧から畳める部署を見つけて畳む手（FoldFromListing）。
git（tests/fakegit.py）・gh・herdr・claude は偽物で回す。"""

from __future__ import annotations

from taskcore.ids import AskId, JobId, SessionId
from .portstubs import swap
from .retire_cases import RetireWorld
import json
import os
import typing

from unittest import mock

import claudex_talk
import cleans
import deliver_target
import leftovers
import says
import retire
import wakenames
from nodes import deliver, provision
from . import rmtree, scratch
from .typed import given

if typing.TYPE_CHECKING:
    from typing import Any
    from asktypes import Target
    from porttypes import Session
    from taskcore.viewtypes import LogRow
    from collections.abc import Callable, Collection, Iterable, Mapping
    import config
    from wiring import Ports
    from porttypes import Place
    from cleantypes import DeptRow


R = typing.TypeVar("R")


class RetireFold(RetireWorld):
    def detach(self, sha: str) -> None:
        """部署の場所をブランチから外して sha に置く（git checkout --detach の形）。"""
        self.g.heads[os.path.realpath(self.place)] = None
        self.g.detached[os.path.realpath(self.place)] = sha

    def test_retire_folds_a_withdrawn_department_whose_branch_is_on_origin(self) -> None:
        # 2026-10-20 に、タスクを中止されて入れずにブランチを origin に push した部署が、--retire に「メインブランチに入っていない」で
        # 残された（タスク番号 d28a74）。origin に同じ先頭が在れば畳み、ブランチは origin に残す
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        self.g.push(self.place, self.g.commit(self.place, {}, "x"), "dept/a")
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "other")
        del self.g.origin["other"]   # 先頭を持つ origin のブランチは消え、ローカルの origin/other の控えにだけ残る
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        for got in (out, self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT]):   # どの先頭が origin に無いかと、残す手（push）を出す
            self.assertIn(head[:9], got)
            self.assertIn("git push origin dept/a", got)
        self.assertEqual((self.stopped, self.removed), ([], []))
        rc, out = self.main(self.place, "--done")   # 部署が自分で畳むのは、入れてからだけ
        self.assertEqual(rc, 2, out)
        self.assertIn("origin/main", out)
        self.assertNotIn(wakenames.FINISHED, self.g.worktree_attrs(self.place))
        self.g.push(self.place, head, "dept/a")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("dept/a", out)
        self.assertIn("dept/a", given(self.retired()[-1]["detail"]))   # origin に残したブランチ
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.g.origin["dept/a"], head)
        self.assertNotIn("dept/a", self.g.local)   # ローカルのブランチは消す
        self.assertEqual([r["status"] for r in self.retired()], ["kept", "done"])

    def test_retire_folds_a_department_whose_head_is_in_another_branch_on_origin(self) -> None:
        # 積み重ねた PR: 部署の PR が main でなくほかの部署のブランチに入り、GitHub が head のブランチを消した。先頭がそのブランチから
        # 辿れれば成果は origin に残るので、push を求めずに畳み、どのブランチに残ったかを出す（2026-10-29、example-app の #2240。タスク番号 5f175e）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        self.g.push(self.place, head, "feat/x")
        self.g.origin["feat/x"] = self.g._new(head, {}, "z")   # 入れ先のブランチは先へ進み、その先頭はまだローカルに無い
        del self.g.origin["dept/a"]   # head のブランチは消えた
        self.assertEqual(self.kind(), "unlanded")
        row = self.clean_row()   # 先頭を持つ origin のブランチと、畳む手を出す（入れ先は部署のブランチでないので --land は勧めない）
        self.assertIn(cleans.DEPT_REASONS["running"], row)
        self.assertIn("feat/x", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("--land 調べ", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("feat/x", out)
        self.assertIn("feat/x", given(self.retired()[-1]["detail"]))
        self.assertEqual(self.stopped, ["d"])
        self.assertFalse(os.path.exists(self.place))

    def test_retire_folds_a_department_squashed_into_another_branch(self) -> None:
        head = self.squash_into_another_branch()
        merged_into = self.ports.gh.merged_into.pop(head)
        rc, out = self.main(self.src, "--retire", "調べ")   # GitHub がマージを知らなければ、前と同じくローカルの作業として残す
        self.assertEqual(rc, 2, out)
        self.assertEqual((self.stopped, self.retired()[-1]["status"]), ([], "kept"))
        self.assertIn(cleans.DEPT_REASONS["unpushed"], self.g.worktree_attrs(self.place)[wakenames.RETIRE_KEPT])
        self.ports.gh.merged_into[head] = merged_into
        provision.mark(self.place, self.src, {wakenames.RETIRE_KEPT: None}, self.g)   # 残した訳が --clean の行に先に出る
        row = self.clean_row()
        self.assertIn("feat/x", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("--land 調べ", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("feat/x", out)
        self.assertIn("feat/x", given(self.retired()[-1]["detail"]))
        self.assertFalse(os.path.exists(self.place))

    def test_retire_of_a_department_another_run_already_folded_ends_quietly(self) -> None:
        """いつ作業場が消えても静かに終わる: --retire が部署を探した後で作業場が消えた（同じ部署を畳むほかの回が先に畳んだ）なら、消えたのが
        どの確かめの直後でも、何も畳まず、残したともせずに、「もう無い」と出して 0 で終える（ログの retired の行は先の回が書く）。"""
        find, rows = deliver_target.find_target, cleans._department_rows
        # (消える時, check・stop のどの分かれ道に着くか)。読みの n 回目は、1 回目が止める前の見立て・2 回目が止めた後の見立て（どちらも check）・
        # 3 回目が会話を止めた後の読み戻し（stop）
        moments = (("find", "check: 部署の行が読めない（r も before も None）"),
                   (1, "check: 止める前の見立てだけ読めて、止めた後の見立てが None"),
                   (2, "check: 両方読めた後の順番待ちを読むとき（queued が None）"),
                   (3, "stop: 会話を止めた後の順番待ちを読むとき（queued が None）"))
        for when, _ in moments:
            with self.subTest(when):
                self.setUp()
                reads: list[int] = []

                def vanish(got: R) -> R:
                    self.g.drop_worktree(self.place)
                    return got

                def then_found(book: deliver_target.Book, target: str, task: str | None = None, ask: bool = False) -> Target:
                    return vanish(find(book, target, task, ask))   # 畳む部署を見つけた直後に、先の回が作業場を消す

                def then_read(cfg: config.Config, repo: config.Repo, ports: Ports, found: Iterable[Place],
                              assume_stopped: Collection[str] = ()) -> tuple[list[DeptRow], list[str]]:
                    got = rows(cfg, repo, ports, found, assume_stopped)   # n 回目の読みの直後に、先の回が作業場を消す
                    reads.append(1)
                    return vanish(got) if len(reads) == when else got
                with swap(deliver_target, "find_target", find)(then_found if when == "find" else find), \
                        swap(cleans, "_department_rows", rows)(rows if when == "find" else then_read):
                    rc, out = self.main(self.src, "--retire", "調べ")
                self.assertEqual(rc, 0, out)
                self.assertIn("部署 src/調べ はもう無い（作業場", out)
                self.assertEqual(self.retired(), [])   # 先の回がログに書く。後の回は書かない

    def test_retire_names_main_last_when_the_local_copy_of_main_is_stale(self) -> None:
        # ローカルの origin/main の控えが古いと、main に入った部署も入れ損ねに見える。ほかのブランチに在ればそれを出し、main にだけ在れば
        # 「控えが古い」と出す（main へはまだ、と事実と違う文を出さない）
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "work/b")
        stale = self.g.tracking["main"]
        self.g.origin["main"] = self.g._new(head, {}, "z")   # origin の main には入ったが、ローカルの控えはまだ古い
        row = self.clean_row()   # ほかのブランチに在ればそれを出し、控えを揃える手は出さない
        self.assertIn("work/b", row)
        self.assertNotIn("git fetch origin", row)
        del self.g.origin["work/b"]
        self.g.tracking["main"] = stale   # --clean はローカルに無い先頭を取るので、控えを古いまま戻す
        row = self.clean_row()   # main にだけ在れば、控えを揃える手（git fetch origin）を出す
        self.assertNotIn("work/b", row)
        self.assertIn("origin/main", row)
        self.assertIn("git fetch origin", row)
        self.assertIn("--retire 調べ", row)
        self.g.tracking["main"] = stale
        self.g.origin["main"] = self.g._new(self.g.origin["main"], {}, "w")   # 先頭がまたローカルに無い
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        # 確かめるときに取った先頭で控えが揃い、止めた後の見立てでは main に入っている（入れずに origin に残した、とは出さない）
        self.assertEqual(self.retired()[-1]["status"], "done", out)
        self.assertFalse(os.path.exists(self.place))

    def test_retire_keeps_a_department_whose_head_was_squashed_into_another_branch(self) -> None:
        # squash で入った形（先頭が origin のどこからも辿れない）は、今までどおり push を求める
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        head = self.g.commit(self.place, {}, "y")
        self.g.push(self.place, head, "dept/a")
        del self.g.origin["dept/a"]   # head のブランチは消え、ローカルの origin/dept/a の控えにだけ残る
        self.g.origin["feat/x"] = self.g._new(self.g.origin["main"], {}, "squashed")
        self.assertEqual(self.kind(), "unlanded")
        row = self.clean_row()   # 先頭を持つ origin のブランチが無いので、入れる手と畳む手を両方出し、ほかのブランチの名前は出さない
        self.assertIn("origin/main", row)
        self.assertIn("--land 調べ", row)
        self.assertIn("--retire 調べ", row)
        self.assertNotIn("feat/x", row)
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn(head[:9], out)
        self.assertIn("git push origin dept/a", out)
        self.assertEqual((self.stopped, self.removed), ([], []))

    def test_retire_folds_a_detached_department_whose_head_is_in_main(self) -> None:
        # 2026-10-19 に claude-plugins の見渡しが、読むために main の commit を開いたまま（ブランチに乗らずに）残り、--retire が
        # 「ブランチに乗っていない」で残した。先頭がメインブランチに入っていれば失う物は無い
        self.detach(self.g.tracking["main"])
        self.g.local["wip/1"] = self.g._new(self.g.origin["main"], {}, "まだ入れていない")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(self.place))
        # 畳んだ後の片付けは、どこも開いていないブランチのうちメインブランチに入った物だけを消す（clean.stale_branches。タスク番号 9536d9）
        self.assertNotIn("dept/a", self.g.local)
        self.assertIn("wip/1", self.g.local)

    def test_retire_keeps_a_detached_department_with_its_own_commit(self) -> None:
        here = self.g.head_sha(self.place)
        self.detach(self.g._new(here, self.g.files(given(here)), "x"))   # git checkout --detach して commit した形
        self.g.push(self.place, "HEAD", "elsewhere")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("ブランチに乗っていない", out)
        self.assertTrue(os.path.exists(self.place))


class FoldFromListing(RetireWorld):
    """引数なしの dispatch（一覧の回）が、結果報告し終えてブランチが main に入ったのに終わりの印の無い部署を、会話を再開させずに畳むか、
    合図を 1 行送る（catchup_fold.fold_departments。タスク番号 0d6927）。場は Retire の物（部署「調べ」。commit の無いブランチは main に入っている）。"""

    def setUp(self) -> None:
        super().setUp()
        self.state = "working"   # 起動したまま、status は idle で手が空いている（samples/claude-agents.json に在る組）
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"id": JobId("d"), "sessionId": SessionId("s-dept"), "name": "調べ", "cwd": self.place, "kind": "background", "status": "idle",
             "state": self.state}]
        self.ports.term.screen = "─" * 20 + "\n❯\n" + "─" * 20   # 部署の窓の attach の画面の、空の入力フィールド
        provision.mark(self.place, self.src, {"ask": "q1", "delivered": "q1"}, self.g)
        deliver.log(self.inbox, {"kind": "deliver", "id": AskId("d1"), "ask": AskId("q1"), "status": "sent", "at": 1000,
                                 "from": {"name": "調べ", "place": os.path.join(self.place, "sub")}})
        self.talks = scratch()
        self.addCleanup(rmtree, self.talks)
        patcher = swap(claudex_talk, "talk_dir", claudex_talk.talk_dir)(lambda config_dir, cwd, env=None: self.talks)
        patcher.start()
        self.addCleanup(patcher.stop)

    def transcript(self, *rows: object) -> None:
        with open(os.path.join(self.talks, "s-dept.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def said(self) -> list[LogRow]:
        """部署に渡す知らせの行（宛先が字の kind say。--say は記録の行も同じログに足す）。"""
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "say" and isinstance(r.get("to"), str)]

    def line(self, out: str) -> str:
        """一覧の回の出力のうち、部署「調べ」の番号 q1 の行（無ければ空の字）。"""
        return next((x for x in out.splitlines() if self.DEPT in x and "q1" in x), "")

    @staticmethod
    def user(kind: str, at: str) -> dict[str, object]:
        return {"type": "user", "timestamp": at, "origin": {"kind": kind}, "message": {"role": "user", "content": "x"}}

    def test_a_department_nobody_typed_to_after_delivering_is_folded_without_waking_it(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"),            # 結果報告（at 1000）より前に人が打った
                        self.user("task-notification", "1970-01-01T00:30:00Z"))  # 結果報告の後は待ち受けの知らせだけ
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)   # 部署の名前とタスク番号の行を出す
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.retired()[-1]["status"], "done")   # --retire と同じ手で畳んだ
        self.assertEqual(self.said(), [])
        self.assertEqual([w for w in self.ports.term.writes if w[0] == "prompt"], [])   # 会話に字を送らない

    def test_a_department_whose_window_fell_to_the_shell_is_still_folded(self) -> None:
        # PC の再起動で窓がシェルだけになり、裏の会話も一覧で done のまま（2026-11-01、example-app。タスク番号 29b389）: 入力フィールドを
        # 見る窓が無いだけなので、会話を戻さずに畳む（戻してから畳まなくてよい）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        self.state = "done"
        h = self.ports.term
        h.front[self.window] = ["-bash"]
        h.talking.discard(self.window)
        h.screen = "$ "
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        self.assertEqual([w for w in h.writes if w[0] in ("run", "prompt")], [])   # attach を打たない

    def test_dry_run_names_the_fold_and_touches_nothing(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        rc, out = self.main(self.src, "--dry-run")
        self.assertIn("会話を再開させずに畳む（--retire と同じ手）", out)
        self.assertTrue(os.path.exists(self.place))

    def test_a_department_the_owner_typed_to_after_delivering_gets_one_short_signal_once(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.line(out), out)
        self.assertTrue(os.path.exists(self.place))
        said = self.said()
        self.assertEqual(len(said), 1)
        self.assertIn(f": {leftovers.fold_line(AskId('q1'))} ", given(said[0]["text"]))   # 本文を指すファイルでなく、1 行に本文ごと載る
        self.assertEqual(self.g.worktree_attrs(self.place)[leftovers.FOLD_TOLD], "q1")
        rc, out = self.main(self.src)   # 次の回は 2 度送らない。畳む手を示す
        self.assertIn("--retire '調べ'", self.line(out))
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(len(self.said()), 1)

    def test_a_transcript_without_origin_or_missing_is_signaled_not_folded(self) -> None:
        for case in ("no_origin", "missing"):
            with self.subTest(case):
                self.setUp()
                if case == "no_origin":
                    self.transcript({"type": "user", "timestamp": "1970-01-01T00:30:00Z", "message": {"role": "user", "content": "x"}})
                rc, out = self.main(self.src)
                self.assertEqual(rc, 0, out)
                self.assertTrue(self.line(out), out)
                self.assertTrue(os.path.exists(self.place))   # 畳まずに、合図を 1 行送って印す
                self.assertEqual(len(self.said()), 1, out)
                self.assertEqual(self.g.worktree_attrs(self.place)[leftovers.FOLD_TOLD], "q1")

    def _talks(self, *talks: Session) -> None:
        """部署の場所に居る会話の一覧を talks だけにする。"""
        self.ports.list_sessions = lambda config_dir, include_done=False: [{**talk, "cwd": self.place} for talk in talks]

    def _screen(self, text: str) -> None:
        self.ports.term.screen = text

    def test_departments_with_work_left_are_neither_folded_nor_signaled(self) -> None:
        dept: Session = {"id": JobId("d"), "sessionId": SessionId("s-dept"), "kind": "background"}
        cases: tuple[tuple[str, Callable[[], object], str], ...] = (   # leave は、畳まない訳になる残り物を作る
                ("busy", lambda: self._talks({**dept, "status": "busy"}), "会話が作業中か回答待ち"),
                ("dirty", lambda: self.g.dirty.add(self.place), "未コミットの変更が有る"),
                ("typing", lambda: self._screen("─" * 20 + "\n❯ 打ちかけ\n" + "─" * 20), "の入力フィールドに打ちかけの字が在る"),
                # 確かめの画面などで入力フィールドが出ていない。打ちかけが無いと言い切れない
                ("no_box", lambda: self._screen("Do you want to proceed?\n❯ 1. Yes"), "の入力フィールドが見えない"),
                ("other_talk", lambda: self._talks({**dept, "status": "idle"}, {"sessionId": SessionId("s-mine"), "kind": "interactive", "status": "idle"}),
                 "同じ場所に部署の会話のほかの会話（s-mine）が開いている"))
        for case, leave, why in cases:
            with self.subTest(case):
                self.setUp()
                self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
                leave()
                out = self.main(self.src)[1]
                self.assertTrue(os.path.exists(self.place), out)
                self.assertEqual(self.said(), [])
                self.assertIn("部署「調べ」（タスク番号 q1）: 結果報告済みで main に入ったが、", out)
                self.assertIn(f"{why}ので今回は畳まない", out)

    def test_a_department_that_marked_its_own_end_is_not_named_by_the_listing(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        provision.mark(self.place, self.src, {wakenames.FINISHED: "s-dept"}, self.g)
        out = self.main(self.src)[1]
        self.assertTrue(os.path.exists(self.place), out)
        self.assertEqual(self.said(), [])
        self.assertNotIn("部署「調べ」（タスク番号 q1）", out)

    def test_a_squash_merged_department_whose_branch_is_gone_from_origin_is_still_folded(self) -> None:
        # マージの後に head のブランチが消え、ローカルの commit が remote のどのブランチにも無い形（--done と同じくローカルの作業と数えない）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        self.g.commit(self.place, {"note.txt": "x"}, "note")
        self.assertTrue(self.g.unpushed(self.place))

        def merged_pr_of(repo: str, sha: str, base: str, *, env: Mapping[str, str] | None = None) -> int | None:
            return 7
        self.ports.gh.merged_pr_of = merged_pr_of
        rc, out = self.main(self.src)
        self.assertIn("会話を再開させずに畳んだ", out)

    def test_a_department_squashed_into_another_branch_is_folded(self) -> None:
        # 積み重ねた PR がほかの部署のブランチへ squash で入った部署（main には入らない。タスク番号 bc8c0b）
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        head = self.squash_into_another_branch()
        rc, out = self.main(self.src)
        got = self.line(out)   # マージした PR の番号とマージ先を出す
        self.assertIn("#2280", got)
        self.assertIn("feat/x", got)
        self.assertFalse(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        del head

    def test_a_squashed_department_the_owner_talked_to_is_named_not_signaled(self) -> None:
        # 部署の --done は main に入っていないブランチを断るので、合図は送らずに --retire を示す
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        self.squash_into_another_branch()
        rc, out = self.main(self.src)
        got = self.line(out)
        self.assertIn("#2280", got)
        self.assertIn("feat/x", got)
        self.assertIn("--retire '調べ'", got)
        self.assertTrue(os.path.exists(self.place))
        self.assertEqual(self.said(), [])
        self.assertNotIn(leftovers.FOLD_TOLD, self.g.worktree_attrs(self.place))

    def test_an_unlanded_department_without_a_merged_pr_says_nothing(self) -> None:
        # PR のレビューか --land を待つ部署（PR で入れる会社のふつうの形）。回ごとに行を出さない
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        head = self.squash_into_another_branch()
        del self.ports.gh.merged_into[head]
        rc, out = self.main(self.src)
        self.assertNotIn("部署「調べ」", out)
        self.assertTrue(os.path.exists(self.place))

    def test_already_signaled_department_is_folded_once_the_transcript_says_nobody_typed(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        provision.mark(self.place, self.src, {leftovers.FOLD_TOLD: "q1"}, self.g)
        rc, out = self.main(self.src)
        self.assertIn("会話を再開させずに畳んだ", out)

    def test_a_refused_retire_is_tried_once_per_ask(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:10:00Z"))
        calls: list[tuple[object, ...]] = []

        def refuse(*args: object) -> int:
            calls.append(args)
            print("部署 co/調べ は残した（訳）")
            return 2
        with swap(retire, "retire", retire.retire)(lambda *a: refuse(*a)):
            rc, out = self.main(self.src)
            self.assertIn("部署 co/調べ は残した（訳）", self.line(out))   # --retire の手の最後の行をそのまま添える
            self.assertTrue(os.path.exists(self.place))
            self.assertEqual(self.g.worktree_attrs(self.place)[leftovers.FOLD_TRIED], "q1")
            rc, out = self.main(self.src)
            got = self.line(out)
            self.assertIn("--retire '調べ'", got)
            self.assertNotIn("部署 co/調べ は残した（訳）", got)
        self.assertEqual(len(calls), 1)

    def test_a_failed_signal_is_not_marked_and_errors_do_not_stop_the_listing(self) -> None:
        self.transcript(self.user("human", "1970-01-01T00:30:00Z"))
        with swap(says, "say", says.say)(lambda *args: print("止めた: 訳") or 1):
            rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertIn("止めた: 訳", self.line(out))   # --say の手の最後の行をそのまま添える
        self.assertTrue(os.path.exists(self.place))
        self.assertNotIn(leftovers.FOLD_TOLD, self.g.worktree_attrs(self.place))

        why = "書けない"

        def broken(*args: object) -> typing.NoReturn:
            raise OSError(why)
        with swap(says, "say", says.say)(lambda *a: broken(*a)):
            rc, out = self.main(self.src)
        self.assertEqual(rc, 0, out)
        self.assertTrue(any(self.DEPT in x and why in x for x in out.splitlines()), out)   # 部署の名前と、止めた訳を 1 行に出す
        self.assertTrue(os.path.exists(self.place))
        self.assertNotIn(leftovers.FOLD_TOLD, self.g.worktree_attrs(self.place))
