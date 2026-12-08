"""作業場が先に消えた部署（retirelost.py）を、--retire が名前で畳み、--clean が一覧に出す。git（tests/fakegit.py）・gh・herdr・claude は偽物。

場の形: 部署「調べ」の PR を本社から gh pr merge --delete-branch で入れると、gh は PR のブランチを持つ linked worktree を
git worktree remove で消す（部署の属性も一緒に消える）。端末の作業場・ペイン・会話は残る（2026-12-09、arsenal の部署 3 つ。タスク番号 c8c864）。
"""

import os
import unittest

from .retire_cases import RetireWorld
import retirelost


class RetireLost(RetireWorld, unittest.TestCase):
    def setUp(self):
        super().setUp()
        h = self.ports.term
        self.ws = h._wt[os.path.realpath(self.place)]
        self.g.remove_worktree(self.place, force=True)
        listed = h.workspaces

        def workspaces():
            # 端末は、消えた場所を checkout に持つ作業場を、元の clone と名札ごと覚えている（herdr の workspace list の worktree の形）。
            # 作業場を閉じれば並びから消える
            got = [w for w in listed() if w["workspace_id"] != self.ws]
            if any(p["workspace_id"] == self.ws for p in h.panes()):
                got.append({"workspace_id": self.ws, "label": "調べ", "repo_root": self.src, "path": self.place, "linked": True,
                            "tokens": {}})
            return got
        h.workspaces = workspaces

    def test_retire_folds_what_is_left_of_a_department_whose_place_is_gone(self):
        rc, out = self.main(self.src, "--retire", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"部署 調べ（作業場 {self.place} は先に消えていた）を畳んだ", out)
        self.assertEqual((self.stopped, self.removed), (["d"], ["d"]))   # 止めてから消す
        self.assertIn(("close_workspace", self.ws), self.ports.term.writes)
        got = self.retired()
        self.assertEqual([(r["name"], r["path"], r["lost"], r["status"]) for r in got], [("調べ", self.place, True, "done")])

    def test_retire_finds_it_by_the_conversation_id_when_the_terminal_workspace_is_gone_too(self):
        self.ports.term.close_workspace(self.ws)
        self.ports.term.writes.clear()
        rc, out = self.main(self.src, "--retire", "d")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.removed, ["d"])
        self.assertNotIn(("close_workspace", self.ws), self.ports.term.writes)

    def test_retire_still_refuses_a_name_nothing_has(self):
        rc, out = self.main(self.src, "--retire", "ほかの部署")
        self.assertEqual(rc, 2, out)
        self.assertIn("「ほかの部署」という部署が無い", out)
        self.assertEqual((self.stopped, self.removed, self.retired()), ([], [], []))

    def test_clean_lists_it_and_leaves_it_to_retire(self):
        row = self.clean_row()
        self.assertIn(f"作業場 {self.place} が先に消えた（会話 d）", row)
        self.assertIn("--retire 調べ", row)
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertEqual((self.stopped, self.removed), ([], []), out)   # 会話を止めるのは --retire だけ

    def test_find_ties_the_leftovers_by_the_lost_place(self):
        panes = [{"pane_id": "P1", "workspace_id": "W1", "agent_session": None},
                 {"pane_id": "P2", "workspace_id": "W9", "agent_session": "s-2"},
                 {"pane_id": "P3", "workspace_id": "W8", "agent_session": None}]
        workspaces = [{"workspace_id": "W1", "label": "一", "repo_root": "/r", "path": "/gone/a", "linked": True},
                      {"workspace_id": "W8", "label": "在る", "repo_root": "/r", "path": "/here/b", "linked": True},
                      {"workspace_id": "W0", "label": "本社", "repo_root": "/r", "path": "/gone/r", "linked": False}]
        sessions = {"a1": [{"id": "s1", "sessionId": "s-1", "name": "一", "cwd": "/gone/a"},
                           {"id": "s2", "sessionId": "s-2", "name": "二", "cwd": "/gone/c"},
                           {"id": "s3", "sessionId": "s-3", "name": "在る", "cwd": "/here/b"}]}
        got = retirelost.find(workspaces, panes, sessions, {"a1": "/cfg"}, exists=lambda p: p.startswith("/here"))
        by = {e["path"]: e for e in got}
        self.assertEqual(sorted(by), ["/gone/a", "/gone/c"])   # 本社（linked でない）と、在る場所は数えない
        self.assertEqual((by["/gone/a"]["root"], by["/gone/a"]["workspace"], [p["pane_id"] for p in by["/gone/a"]["panes"]]),
                         ("/r", "W1", ["P1"]))
        self.assertEqual([s["config_dir"] for s in by["/gone/a"]["sessions"]], ["/cfg"])
        self.assertEqual((by["/gone/c"]["root"], [p["pane_id"] for p in by["/gone/c"]["panes"]]), (None, ["P2"]))
        self.assertEqual(retirelost.names(by["/gone/c"]), {"二", "s2", "s-2"})
        self.assertEqual(retirelost.of_root(got, "/r"), [by["/gone/a"]])


if __name__ == "__main__":
    unittest.main()
