"""作業場が先に消えた部署（retirelost.py）を、--retire が名前で畳み、--clean が一覧に出す。git（tests/fakegit.py）・gh・herdr・claude は偽物。

場の形: 部署「調べ」の PR を本社から gh pr merge --delete-branch で入れると、gh は PR のブランチを持つ linked worktree を
git worktree remove で消す（部署の属性も一緒に消える）。端末の作業場・ペイン・会話は残る（2026-12-09、arsenal の部署 3 つ。タスク番号 c8c864）。
"""

from __future__ import annotations

import os
import typing
import unittest

from taskcore.ids import JobId, SessionId
from .retire_cases import RetireWorld
import retirelost
from .typed import pane, workspace

if typing.TYPE_CHECKING:
    from porttypes import Session, Workspace


class RetireLost(RetireWorld):
    def setUp(self) -> None:
        super().setUp()
        h = self.ports.term
        self.ws = h._wt[os.path.realpath(self.place)]
        self.branch = self.g.heads[os.path.realpath(self.place)]   # 作業場が消えても、ローカルのブランチは残る
        self.g.drop_worktree(self.place, force=True)
        listed = h.workspaces

        def workspaces() -> list[Workspace]:
            # 端末は、消えた場所を checkout に持つ作業場を、元の clone と名札ごと覚えている（herdr の workspace list の worktree の形）。
            # 作業場を閉じれば並びから消える
            got = [w for w in listed() if w["workspace_id"] != self.ws]
            if any(p["workspace_id"] == self.ws for p in h.panes()):
                got.append({"workspace_id": self.ws, "label": "調べ", "repo_root": self.src, "path": self.place, "linked": True,
                            "tokens": {}})
            return got
        h.workspaces = workspaces

    def test_retire_folds_what_is_left_of_a_department_whose_place_is_gone(self) -> None:
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"部署 調べ（作業場 {self.place} は先に消えていた）を畳んだ", out)
        self.assertEqual((self.stopped, self.removed), (["d"], ["d"]))   # 止めてから消す
        self.assertIn(("close_workspace", self.ws), self.ports.term.writes)
        got = self.retired()
        self.assertEqual([(r["name"], r["path"], r["lost"], r["status"]) for r in got], [("調べ", self.place, True, "done")])
        # 部署のブランチは、どの worktree も開いていない、メインブランチに入ったブランチになったので一緒に消す（タスク番号 9536d9）
        self.assertNotIn(self.branch, self.g.local)
        self.assertIn(f"メインブランチに入ったローカルのブランチ {self.branch} を消した", out)

    def test_retire_dry_run_says_what_it_would_fold_and_touches_nothing(self) -> None:
        rc, out = self.main(self.src, "--retire", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("を畳む見立て", out)
        self.assertEqual((self.stopped, self.removed, self.retired()), ([], [], []))
        self.assertNotIn(("close_workspace", self.ws), self.ports.term.writes)

    def test_retire_finds_it_by_the_conversation_id_when_the_terminal_workspace_is_gone_too(self) -> None:
        self.ports.term.close_workspace(self.ws)
        self.ports.term.writes.clear()
        rc, out = self.main(self.src, "--retire", "d")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.removed, ["d"])
        self.assertNotIn(("close_workspace", self.ws), self.ports.term.writes)

    def test_retire_still_refuses_a_name_nothing_has(self) -> None:
        rc, out = self.main(self.src, "--retire", "ほかの部署")
        self.assertEqual(rc, 2, out)
        self.assertIn("「ほかの部署」という部署が無い", out)
        self.assertEqual((self.stopped, self.removed, self.retired()), ([], [], []))

    def test_retire_leaves_what_it_could_not_stop_and_a_second_run_goes_on(self) -> None:
        stop = self.ports.stop_session
        self.ports.stop_session = lambda config_dir, job: (False, "busy")
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 1, out)
        self.assertIn("は残した（会話 d を止められない（busy））", out)
        self.assertEqual(self.removed, [])   # 止まらない会話は消さない
        self.assertNotIn(("close_workspace", self.ws), self.ports.term.writes)
        self.assertEqual([r["status"] for r in self.retired()], ["kept"])
        self.ports.stop_session = stop
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual((rc, self.removed), (0, ["d"]), out)
        self.assertEqual([r["status"] for r in self.retired()], ["kept", "done"])

    def test_retire_removes_an_ended_conversation_without_stopping_it(self) -> None:
        self.state, self.pid = "stopped", None
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual((rc, self.stopped, self.removed), (0, [], ["d"]), out)

    def test_retire_refuses_a_name_two_leftovers_have_and_takes_the_conversation_id(self) -> None:
        sessions = self.ports.list_sessions
        other = os.path.join(self.root, "gone-too")
        self.ports.list_sessions = lambda config_dir, include_done=False: sessions(config_dir, include_done) + [
            {"id": JobId("e"), "sessionId": SessionId("s-e"), "name": "調べ", "cwd": other, "kind": "background", "state": "stopped"}]
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("「調べ」に当たる物が 2 つ以上ある", out)
        self.assertEqual((self.stopped, self.removed), ([], []))
        rc, out = self.main(self.src, "--retire", "e")
        self.assertEqual((rc, self.stopped, self.removed), (0, [], ["e"]), out)

    def test_retire_with_a_company_looks_only_at_that_company(self) -> None:
        rc, out = self.main(self.src, "--retire", "ほかの会社/調べ")
        self.assertEqual(rc, 2, out)
        self.assertEqual((self.stopped, self.removed), ([], []))
        rc, out = self.main(self.src, "--retire", f"{os.path.basename(self.src)}/調べ")
        self.assertEqual((rc, self.removed), (0, ["d"]), out)

    def test_clean_lists_it_and_leaves_it_to_retire(self) -> None:
        row = self.clean_row()
        self.assertIn(f"作業場 {self.place} が先に消えた（会話 d）", row)
        self.assertIn("--retire 調べ", row)
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertEqual((self.stopped, self.removed), ([], []), out)   # 会話を止めるのは --retire だけ

    def test_find_ties_the_leftovers_by_the_lost_place(self) -> None:
        panes = [pane("P1", workspace_id="W1"), pane("P2", workspace_id="W9", agent_session="s-2"), pane("P3", workspace_id="W8")]
        workspaces = [workspace("W1", label="一", repo_root="/r", path="/gone/a", linked=True),
                      workspace("W8", label="在る", repo_root="/r", path="/here/b", linked=True),
                      workspace("W0", label="本社", repo_root="/r", path="/gone/r", linked=False)]
        sessions: dict[str, list[Session]] = {"a1": [{"id": JobId("s1"), "sessionId": SessionId("s-1"), "name": "一", "cwd": "/gone/a"},
                           {"id": JobId("s2"), "sessionId": SessionId("s-2"), "name": "二", "cwd": "/gone/c"},
                           {"id": JobId("s3"), "sessionId": SessionId("s-3"), "name": "在る", "cwd": "/here/b"},
                           {"id": JobId("s4"), "sessionId": SessionId("s-4"), "name": "一", "cwd": "/gone/a/sub"},
                           typing.cast("Session", {"sessionId": None, "name": "無名", "cwd": "/gone/d"})]}
        got = retirelost.find(workspaces, panes, sessions, {"a1": "/cfg"}, exists=lambda p: p.startswith("/here"))
        by = {e["path"]: e for e in got}
        self.assertEqual(sorted(by), ["/gone/a", "/gone/c", "/gone/d"])   # 本社（linked でない）と、在る場所は数えない
        self.assertEqual((by["/gone/a"]["root"], by["/gone/a"]["workspace"], [p["pane_id"] for p in by["/gone/a"]["panes"]]),
                         ("/r", "W1", ["P1"]))
        # 作業場の下のフォルダで動いていた会話も、その作業場の 1 件に入る
        self.assertEqual(retirelost.jobs(by["/gone/a"]), ["s1", "s4"])
        self.assertEqual([s["config_dir"] for s in by["/gone/a"]["sessions"]], ["/cfg", "/cfg"])
        self.assertEqual(retirelost.jobs(by["/gone/d"]), [])
        self.assertEqual((by["/gone/c"]["root"], [p["pane_id"] for p in by["/gone/c"]["panes"]]), (None, ["P2"]))
        self.assertEqual(retirelost.names(by["/gone/c"]), {"二", "s2", "s-2"})
        self.assertEqual(retirelost.of_root(got, "/r"), [by["/gone/a"]])


if __name__ == "__main__":
    unittest.main()
