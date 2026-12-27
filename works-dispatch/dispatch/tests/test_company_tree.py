"""会社の形（会社の形の設計 4.2・4.4・9.1）のうち、会社の形を origin から読む Source（git は一時のフォルダの本物）・ツリー図（tree ノードと --tree。Build）・herdr の表示の付け直し（sync ノードと --sync。Sync）・順番待ちの流れ（FlowOrder）の試験。"""

from __future__ import annotations

import os
import pathlib
import typing
import unittest
from taskcore.ids import JobId, PaneId, SessionId
from deptattrs import Attrs
from . import schemacheck
from .gitworld import git, make_world
import roleload
import shapes
import gitx
import herdr as real_herdr
import treelines
from nodes import land, provision, role, sync, tree
from . import rmtree, scratch, write
from .company_cases import publish
from .portstubs import TermStub
from .typed import company as company_of, dept_pane, department, given, pane, place as place_of, skill, workspace as workspace_of

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    import companytypes
    from depttypes import WorkspaceMove
    from porttypes import Pane, Place, Session


class Source(unittest.TestCase):
    """会社の形を読む場所（read_info）: origin の既定のブランチに commit された物を、元の clone の作業ツリーより先に読む。"""

    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.settings = scratch(prefix="company-settings-")
        # 元の clone はほかの会話が古いブランチで使っている（会社の形を持たないか、古い物を持つ）
        git("-C", self.src, "checkout", "-q", "-b", "old")

    def test_default_branch_wins_over_a_clone_without_the_shape(self) -> None:
        publish(self.src, 'name = "メインブランチ"\n')
        write(tree.settings_info_path(self.settings, self.src), 'name = "ローカル"\n')
        got = tree.read_info(self.src, self.settings)
        self.assertEqual((got["source"], got["name"], got["path"]), ("origin", "メインブランチ", "origin/main:.claude/company.toml"))
        self.assertEqual(got["text"], 'name = "メインブランチ"')

    def test_default_branch_wins_over_an_old_shape_in_the_clone(self) -> None:
        publish(self.src, 'name = "新しい"\n')
        write(os.path.join(self.src, ".claude", "company.toml"), 'name = "古い"\n')
        self.assertEqual(tree.read_info(self.src, self.settings)["name"], "新しい")

    def test_a_department_reads_the_same_shape_as_the_head_office(self) -> None:
        publish(self.src, 'name = "メインブランチ"\n')
        place = os.path.join(self.root, "dept")
        git("-C", self.src, "worktree", "add", "-q", "-b", "dept/a", place, "origin/main")
        write(os.path.join(place, ".claude", "company.toml"), 'name = "部署が書き換えた"\n')
        root = gitx.root_of(given(gitx.common_dir(place)))
        self.assertEqual(tree.read_info(root, self.settings)["name"], "メインブランチ")

    def test_without_origin_head_the_clone_is_read(self) -> None:
        git("-C", self.src, "remote", "set-head", "origin", "--delete")
        write(os.path.join(self.src, ".claude", "company.toml"), 'name = "ローカルの clone"\n')
        got = tree.read_info(self.src, self.settings)
        self.assertEqual((got["source"], got["name"]), ("repo", "ローカルの clone"))
        # 既定のブランチを決められない訳と直し方を、止めずに知らせる（会社の形が無くても）
        self.assertEqual(len(got["notes"]), 1)
        self.assertIn(f"git -C {self.src} remote set-head origin --auto", got["notes"][0])
        os.remove(os.path.join(self.src, ".claude", "company.toml"))
        self.assertEqual(len(tree.read_info(self.src, self.settings)["notes"]), 1)

    def test_with_origin_head_or_without_origin_there_is_no_note(self) -> None:
        git("-C", self.src, "remote", "set-head", "origin", "main")
        self.assertEqual(tree.read_info(self.src, self.settings)["notes"], [])
        self.assertIsNone(tree.head_note(scratch(prefix="company-plain-")))   # git でない・origin が無い

    def test_default_branch_without_the_shape_falls_back_to_the_clone(self) -> None:
        git("-C", self.src, "remote", "set-head", "origin", "main")
        write(os.path.join(self.src, ".claude", "company.toml"), 'name = "ローカルの clone"\n')
        self.assertEqual(tree.read_info(self.src, self.settings)["source"], "repo")

    def test_broken_shape_on_the_default_branch_is_a_problem_and_does_not_fall_back(self) -> None:
        publish(self.src, "name = \n")
        write(os.path.join(self.src, ".claude", "company.toml"), 'name = "ローカル"\n')
        got = tree.read_info(self.src, self.settings)
        self.assertEqual((got["source"], got["name"]), ("origin", None))
        self.assertIn("origin/main:.claude/company.toml: TOML として読めない", got["problems"][0])

    def test_land_rules_are_read_from_the_default_branch(self) -> None:
        publish(self.src, '[land]\nmode = "pr"\n')
        info = tree.read_info(self.src, self.settings)
        self.assertEqual(land.read_rules(info["path"], None, info["text"])["mode"], "pr")


class Build(unittest.TestCase):
    PLACES = {"/s/r": [place_of("/s/r", "main", linked=False, workspace="w1"),
                       place_of("/wt/r/a", "dept/a", workspace="w2"),
                       place_of("/wt/r/b", "dept/b"),
                       place_of("/wt/r/gone", "x", prunable=True)]}
    ATTRS: dict[str, dict[str, str]] = {"/wt/r/a": {"role": "調べ役", "lifecycle": "persistent", "account": "p2", "name": "調べ", "session": "s-a",
                         "boss": "窓口"}}

    def build(self, panes: Iterable[Pane] = (), sessions: dict[str, list[Session]] | None = None) -> list[companytypes.Company]:
        return tree.build(["/s/r"], self.PLACES, tree.Seen(list(panes), sessions), lambda p: Attrs.of(self.ATTRS.get(p, {})),
                          lambda root: tree.blank())

    def test_departments_carry_attrs_session_state_and_window(self) -> None:
        sessions: dict[str, list[Session]] = {"p2": [{"id": JobId("a1"), "sessionId": SessionId("s-a"), "name": "調べ", "cwd": "/elsewhere", "kind": "background",
                            "state": "blocked", "startedAt": 2}],
                    "p1": [{"sessionId": SessionId("s-h"), "name": "窓口", "cwd": "/s/r/sub", "kind": "interactive", "status": "busy"},
                           {"id": JobId("b1"), "sessionId": SessionId("s-b"), "name": "古い", "cwd": "/wt/r/b", "kind": "background",
                            "state": "done", "startedAt": 1}]}
        panes = [pane("w2:p1", workspace_id="w2", cwd="/wt/r/a", agent="claude", label="調べ p2")]
        [c] = self.build(panes, sessions)
        self.assertEqual(c["name"], "r")
        head, a, b = c["departments"]
        self.assertTrue(head["head_office"])
        self.assertEqual((head["state"], head["account"], head["panes"]), ("working", "p1", []))
        # 部署の会話は属性の会話の id で結ぶ（会話の作業フォルダが部署の外でも）
        self.assertEqual((a["state"], a["role"], a["account"], a["boss"], given(a["session"])["id"]), ("blocked", "調べ役", "p2", "窓口", "a1"))
        self.assertEqual([p["pane_id"] for p in a["panes"]], ["w2:p1"])
        # 属性の無い部署は、会話の作業フォルダの場所で結び、アカウントと名前は会話から
        self.assertEqual((b["state"], b["account"], b["name"], b["role"]), ("done", "p1", "古い", None))
        self.assertEqual(len(c["departments"]), 3)   # prunable は並べない
        out = {"schema": 1, "companies": tree.as_json([c]), "notes": []}
        self.assertEqual(schemacheck.check(out, schemacheck.schema("tree")), [])

    def company_at(self, src: str) -> tuple[companytypes.Company, list[Place]]:
        """本物の git の clone src を会社として読んだ、(会社の行, その場所の並び)。"""
        places = [place_of(os.path.realpath(e["path"]), e["branch"], linked=os.path.realpath(e["path"]) != src)
                  for e in gitx.listed_worktrees(src)]
        [c] = tree.build([src], {src: places}, tree.Seen([]), lambda cwd: Attrs.of(gitx.worktree_attrs(cwd)),
                         lambda root: tree.blank())
        return c, places

    def test_a_worktree_carrying_a_copy_of_the_head_office_attrs_is_not_a_department(self) -> None:
        # git の worktree add は本社の config.worktree を写す。ツールの一時の場所は、中身を出し終えて属性を消すまで本社と同じ名前の部署に
        # 見え、--ask 段取り が「2 つ以上ある」で止まった（2026-10-18。タスク番号 596ed5）。属性を消す前の、写したままの形で確かめる
        import deliver_target
        src, _ = make_world()
        gitx.enable_worktree_config(str(src))
        for k, v in (("name", "段取り"), ("role", "段取り"), ("session", "s-h"), ("reloaded", "1 1")):
            gitx.set_worktree_attr(str(src), k, v)
        place = os.path.join(os.path.realpath(scratch(prefix="works-dispatch-tool-")), "tree")
        self.addCleanup(rmtree, os.path.dirname(place))
        git("-C", str(src), "worktree", "add", "-q", "--detach", place, "HEAD")
        # 写した後に本社の属性が書き換わっても（窓口が会話を替えて会話の id が変わっても）写しと見る
        gitx.set_worktree_attr(str(src), "reloaded", "2 2")
        gitx.set_worktree_attr(str(src), "session", "s-h2")
        self.assertEqual(gitx.worktree_attrs(place)["name"], "段取り")   # git が写した
        c, _ = self.company_at(src)
        dept = deliver_target.find_target(deliver_target.Book([c], str(src)), "段取り")["department"]
        self.assertTrue(given(dept)["head_office"])
        self.assertFalse(next(d for d in c["departments"] if d["path"] == place)["attrs"])

    def dept_with_a_copy(self) -> tuple[str, str, str]:
        """部署「説明書」と、その作業場から git worktree add で切った一時の場所（部署の属性が写る）。(元の clone, 部署の場所, 写しの場所)。"""
        src, root = make_world()
        place = str(pathlib.Path(root) / "dept")
        git("-C", src, "worktree", "add", "-q", "-b", "dept/a", place, "origin/main")
        provision.mark(place, src, {"name": "説明書", "role": "担当", "base": "abc", "session": "s-a"}, gitx)
        provision.mark(src, src, {"name": "段取り", "role": "段取り"}, gitx)
        copy = os.path.join(os.path.realpath(scratch(prefix="vrwt-")), "vrwt")
        self.addCleanup(rmtree, os.path.dirname(copy))
        return src, place, self.cut_from(place, copy)

    def cut_from(self, place: str, path: str) -> str:
        """場所 place から path に一時の worktree を切る。path。"""
        self.addCleanup(rmtree, path)
        git("-C", place, "worktree", "add", "-q", "--detach", path, "HEAD")
        return path

    def own_id(self, place: str) -> str:
        """場所の属性に書いてある、属性を書いた worktree の id。"""
        return git("-C", place, "config", "--worktree", "company." + gitx.OWN_ID).strip()

    def test_a_worktree_a_department_cut_from_its_own_place_is_not_a_department(self) -> None:
        # 部署が自分の作業場から git worktree add で試しの一時の worktree を切ると、部署の属性（base も）が全部写り、--move・--ask・--land が
        # 「2 つ以上ある」で止まった（2026-10-19、説明書の value-rules を回す一時の worktree。タスク番号 7d0ac0）。属性を書いた worktree の id で見分ける
        import deliver_target
        from landplace import find
        src, place, copy = self.dept_with_a_copy()
        self.assertEqual((self.own_id(src), self.own_id(place)), (gitx.MAIN_ID, "dept"))
        nested = self.cut_from(copy, copy + "-2")   # 写しからもう一度切っても
        for there in (copy, nested):
            self.assertEqual(gitx.worktree_attrs(there, copies=True)["name"], "説明書")   # git が写した
            self.assertEqual(gitx.worktree_attrs(there), {})
        self.assertEqual(gitx.worktree_attrs(place)["name"], "説明書")
        c, places = self.company_at(src)
        self.assertEqual(given(deliver_target.find_target(deliver_target.Book([c], src), "説明書")["department"])["path"], os.path.realpath(place))
        self.assertEqual([p["path"] for p, _ in find(places, "説明書", lambda cwd: Attrs.of(gitx.worktree_attrs(cwd)))], [os.path.realpath(place)])

    def test_a_folder_inside_the_head_office_reads_the_head_office_attrs(self) -> None:
        # 本社の中のフォルダから読んでも、本社の属性（写しと見ない）
        src, _ = make_world()
        provision.mark(src, src, {"name": "段取り", "role": "段取り"}, gitx)
        inner = os.path.join(src, "sub")
        os.makedirs(inner, exist_ok=True)
        self.assertEqual(gitx.worktree_attrs(inner), {"name": "段取り", "role": "段取り"})

    def test_a_department_set_up_on_a_copy_keeps_only_what_was_written_for_it(self) -> None:
        # 写しの場所に部署を立てる（属性を書く）と、写しの残りを先に消し、書いた物だけが残る
        src, _, copy = self.dept_with_a_copy()
        provision.mark(copy, src, {"name": "試し", "role": "作業"}, gitx)
        self.assertEqual(gitx.worktree_attrs(copy), {"name": "試し", "role": "作業"})
        self.assertEqual(self.own_id(copy), "vrwt")

    def test_attrs_written_before_the_id_existed_are_read_as_they_are(self) -> None:
        # id を書く前の版の属性（id が無い）は、写った物でもそのまま読む
        _, place, copy = self.dept_with_a_copy()
        git("-C", place, "config", "--worktree", "--unset", "company." + gitx.OWN_ID)
        former = self.cut_from(place, copy + "-3")
        self.assertEqual(gitx.worktree_attrs(former)["name"], "説明書")

    def test_a_department_set_up_by_provision_is_not_a_copy(self) -> None:
        office = Attrs.of({"name": "段取り", "role": "段取り", "session": "s-h"})
        self.assertTrue(tree.copied_from(office, Attrs.of({"name": "段取り", "role": "段取り", "session": "s-old"})))
        # 部署の立て方がメインブランチを知った位置（base）を書いた部署は、本社と同じ名前でも隠さない（「2 つ以上ある」で止まる）
        self.assertFalse(tree.copied_from(office, Attrs.of({"name": "段取り", "role": "段取り", "base": "abc"})))
        self.assertFalse(tree.copied_from(office, Attrs.of({"name": "段取り", "role": "調べ役"})))
        self.assertFalse(tree.copied_from(Attrs.of({}), Attrs.of({"name": "調べ"})))

    def test_lines_show_the_tree(self) -> None:
        sessions: dict[str, list[Session]] = {"p2": [{"id": JobId("a1"), "sessionId": SessionId("s-a"), "cwd": "/wt/r/a", "kind": "background", "state": "working"}]}
        text = "\n".join(treelines.lines(self.build((), sessions)))
        self.assertIn("r  /s/r  （会社の情報なし）", text)
        self.assertIn("  本社 main  会話なし", text)
        self.assertIn("  ├ dept/a  作業中  会話 調べ  役 調べ役（always · carry）  アカウント p2  依頼元 窓口  窓 なし", text)
        self.assertIn("  └ dept/b  会話なし  役 -  アカウント -  依頼元 -  窓 なし", text)

    def test_contacts_show_who_to_ask_and_the_desk(self) -> None:
        # 受ける仕事ごとの宛て方（always の受け持ちは部署の名前、まだ立っていなければ役と --task、until-idle・per-ask の受け持ちは受け持ちの名前）と窓口を出す。
        # 依頼元（company.boss）は結果報告の返し先なので、宛て方にも窓口にも使わない
        shape = roleload.load("t", '[[roles]]\nname = "担当"\nlifetime = "always"\n[[roles]]\nname = "作業"\n'
                               '[[roles]]\nname = "配布"\nmachine = true\n')
        company = company_of("c", "/s/c",
                             department(head_office=True, attrs=Attrs.of({"name": "段取り", "role": "段取り", "boss": "社長室"})),
                             department(attrs=Attrs.of({"name": "調べ", "role": "担当", "boss": "段取り"})),
                             skills=[skill("調べ", role="担当", lifetime="always"), skill("点検", role="担当", lifetime="always"),
                                     skill("直し", role="作業", lifetime="per-ask"), skill("配る", role="配布", lifetime="per-ask"),
                                     skill("無役", lifetime="per-ask")])
        tree.contacts(company, shape)
        self.assertEqual([s["ask"] for s in company["skills"]],
                         ["--ask c/調べ", "--ask c/担当 --task 点検 --branch <ブランチ>", "--ask c/直し",
                          None, None])
        self.assertEqual(company["desk"], {"name": "段取り", "role": "段取り", "ask": "--ask c/段取り", "model": None, "effort": None})
        company.update({"root": "/s/c", "info_source": "origin", "description": None, "problems": []})
        text = "\n".join(treelines.lines([company | {"departments": []}]))
        self.assertIn("  受ける仕事: 調べ → 担当  always  宛て方 --ask c/調べ", text)
        per_ask: companytypes.Company = company | {"departments": [], "skills": [
            {**skill("見渡し", role="担当", lifetime="per-ask", rent_or_buy=False), "ask": "--ask c/見渡し"}]}
        self.assertIn("  受ける仕事: 見渡し → 担当  per-ask  rent-or-buy off  宛て方 --ask c/見渡し", "\n".join(treelines.lines([per_ask])))
        self.assertIn("  窓口: 段取り（受ける仕事に当たらない件・部署をまたぐ件）  model 既定  effort 既定  宛て方 --ask c/段取り", text)
        # ほかの会社が兼ねる窓口（会社の形の desk）は、その会社の形を読まないので model・effort を出さない
        other: companytypes.Company = company | {"departments": [], "desk": None, "desk_of": "n/段取り"}
        tree.contacts(other, shape)
        self.assertIn("  窓口: n/段取り（受ける仕事に当たらない件・部署をまたぐ件）  宛て方 --ask n/段取り", "\n".join(treelines.lines([other])))
        # 本社を名付けていなければ、名付けていないと出す
        unnamed: companytypes.Company = company | {"departments": [], "desk": None}
        self.assertIn("  窓口: 名付けていない", "\n".join(treelines.lines([unnamed])))

    def test_skill_rows_show_the_account_named_by_the_duty_or_its_role(self) -> None:
        problems: list[str] = []
        skills = tree._skills([{"name": "写し", "role": "写しの後始末"}, {"name": "割り振り", "role": "担当", "account": "p2"},
                               {"name": "直し", "role": "担当", "account": 3}], "t", problems)
        self.assertEqual([s["account"] for s in skills], [None, "p2", None])
        self.assertIn("skills[2]（直し）の account は空でないアカウントの名前", problems[0])
        shape = roleload.load("t", '[[roles]]\nname = "写しの後始末"\naccount = "cheapest"\n[[roles]]\nname = "担当"\n')
        company = tree.contacts(company_of("c", "/s/c", info_source="origin", skills=skills), shape)
        text = "\n".join(treelines.lines([company]))
        self.assertIn("受ける仕事: 写し → 写しの後始末  先に使うアカウント cheapest", text)
        self.assertIn("受ける仕事: 割り振り → 担当  先に使うアカウント p2", text)
        self.assertNotIn("直し → 担当  先に使う", text)

    def test_desk_shows_the_model_and_effort_it_starts_with(self) -> None:
        # 窓口の会話が起きるときに効く値: 役のフィールド（--move が旗で渡す）が [roles.settings] の model・effortLevel より先。
        # effort の inherit は窓口に引き継ぐ会話が無いので旗を付けず、設定の値が効く。役の前の名前（former_names）でも引く
        def desk(text: str) -> companytypes.Desk:
            company = company_of("c", "/s/c", department(head_office=True, attrs=Attrs.of({"name": "段取り", "role": "窓口"})))
            return given(tree.contacts(company, roleload.load("t", text))["desk"])
        head = '[[roles]]\nname = "段取り"\nformer_names = ["窓口"]\n'
        got = desk(head + '[roles.settings]\nmodel = "opus"\neffortLevel = "low"\n')
        self.assertEqual((got["model"], got["effort"]), ("opus", "low"))
        got = desk(head + 'model = "sonnet"\neffort = "inherit"\n[roles.settings]\nmodel = "opus"\neffortLevel = "low"\n')
        self.assertEqual((got["model"], got["effort"]), ("sonnet", "low"))
        got = desk(head + 'effort = "high"\n[roles.settings]\neffortLevel = "low"\n')
        self.assertEqual((got["model"], got["effort"]), (None, "high"))
        company = company_of("c", "/s/c", info_source="origin")
        company["desk"] = got
        self.assertIn("  窓口: 段取り（受ける仕事に当たらない件・部署をまたぐ件）  model 既定  effort high  宛て方 --ask c/段取り",
                      "\n".join(treelines.lines([company])))

    def test_roots_come_from_herdr_then_from_conversations(self) -> None:
        common = {"/notes": "/notes", "/wt/n/x": "/notes", "/r2/sub": "/r2"}
        got = tree.roots([workspace_of("w1", repo_root="/s/r"), workspace_of("w9"), workspace_of("w8")],
                         [pane("w9:p1", workspace_id="w9", cwd="/notes")], common.get, ["/wt/n/x", "/r2/sub", "/nowhere"])
        self.assertEqual(got, ["/s/r", "/notes", "/r2"])


class Sync(unittest.TestCase):
    def company(self, *depts: companytypes.Department) -> list[companytypes.Company]:
        return [company_of("r", "/r", *depts)]

    def dept(self, attrs: dict[str, str], panes: list[companytypes.DeptPane], branch: str = "dept/a") -> companytypes.Department:
        own = Attrs.of(attrs)
        return department("/wt", branch, attrs=own, panes=panes, seat=role.seat(own))

    def test_plan_names_and_tags_the_conversation_pane_only_where_attrs_exist(self) -> None:
        attrs = {"role": "調べ役", "account": "p2", "name": "調べ", "boss": "窓口"}
        ops, notes = sync.plan(self.company(
            self.dept(attrs, [dept_pane("a"), dept_pane("b", agent="claude", label="x")]),
            self.dept({}, [dept_pane("c", agent="claude")])), many_accounts=True)
        self.assertEqual(ops, [{"pane": "b", "label": "調べ p2", "display_agent": "調べ役", "title": "調べ",
                                "tokens": {"role": "調べ役", "account": "p2", "boss": "窓口"}, "clear_tokens": []}])
        self.assertEqual(notes, [])

    def test_same_label_is_not_renamed_and_missing_values_are_cleared(self) -> None:
        op = sync.op(PaneId("p"), Attrs.of({"name": "調べ", "account": "p2"}), many_accounts=False, current_label="調べ")
        self.assertEqual((op["label"], op["display_agent"], op["clear_tokens"]), (None, None, ["role", "boss"]))

    def test_single_quiet_pane_is_used_and_none_is_noted(self) -> None:
        ops, notes = sync.plan(self.company(self.dept({"name": "a"}, [dept_pane("p")]),
                                            self.dept({"name": "b"}, [], branch="dept/b")), many_accounts=False)
        self.assertEqual([o["pane"] for o in ops], ["p"])
        self.assertIn("dept/b: 付ける先のペインが無い（作業場が開いていない）", notes[0])

    def test_workspace_takes_the_name_of_the_place_including_the_head_office(self) -> None:
        # herdr のサイドバーの 1 行目は作業場の名前。部署は属性の name、本社（元の clone）は属性が有れば会社の名前で付ける
        # 作業場には席の見え方を印 kind で付ける（会話の行でなく作業場の行に出す）
        office: companytypes.Department = {**self.dept({"name": "窓口", "account": "a1", "role": "窓口", "lifecycle": "persistent"}, []), "head_office": True,
                  "workspace": "wX"}
        same: companytypes.Department = {**self.dept({"name": "調べ", "role": "作業", "lifecycle": "ephemeral"}, [], branch="dept/b"), "workspace": "wB"}
        kinded: companytypes.Department = {**self.dept({"name": "割り振り", "role": "担当", "lifecycle": "persistent", "fresh": "true"}, [], branch="dept/k"),
                  "workspace": "wK"}
        shared: list[companytypes.Department] = [{**self.dept({"name": n, "role": "作業"}, [], branch=f"dept/{n}"), "workspace": "wS"} for n in ("c", "d")]
        bare: companytypes.Department = {**self.dept({}, [], branch="dept/e"), "workspace": "wE"}
        got = sync.workspace_ops(self.company(office, same, kinded, *shared, bare), [
            workspace_of("wX", label="mynotes"), workspace_of("wB", label="調べ", tokens={"kind": "前の言い方", "seat": "per-ask"}),
            workspace_of("wK", label="割り振り", tokens={"kind": "always · new"}),
            workspace_of("wS", label="x"), workspace_of("wE", label="y")])
        # 本社の作業場は herdr の木の親なので会社の名前。名前と印が今と同じなら付け直さず、属性を持つ場所が 2 つ居る作業場と属性の
        # 無い場所の作業場は触らない。印は見せる語（kind）でなく席の種類のキー（seat）で比べ、seat の無い前の版の作業場には付け直す（タスク番号 0715c5）
        self.assertEqual(got, [{"workspace": "wX", "label": "r", "seat": "always.carry"},
                               {"workspace": "wK", "label": None, "seat": "always.new"}])

    def test_apply_keeps_going_after_a_failure(self) -> None:
        class H(TermStub):
            calls: list[tuple[str, str, str]] = []

            def rename_pane(self, pane: str, label: str) -> None:
                if pane == "bad":
                    raise real_herdr.Error(["herdr"], "pane_not_found")
                self.calls.append(("rename", pane, label))

            def report_pane_metadata(self, pane: str, source: str, face: real_herdr.PaneFace) -> None:
                self.calls.append(("meta", pane, source))

        ops = [sync.op(PaneId("bad"), Attrs.of({"name": "x"}), False), sync.op(PaneId("ok"), Attrs.of({"name": "y"}), False)]
        got = sync.apply(ops, H())
        self.assertEqual([g["status"] for g in got], ["failed", "done"])
        self.assertEqual(H.calls, [("rename", "ok", "y"), ("meta", "ok", "company")])


class FlowOrder(unittest.TestCase):
    """部署の作業場を仕事の流れの順に並べる（sync.flow_order。持ち主 2026-10-17 の案 A）。"""

    WS: list[tuple[str, str | None, str | None, bool]] = [("d", "/r/notes", "/r/notes", False), ("x", None, None, False), ("a", "/r/notes", "/w/a", True),
          ("b", "/r/notes", "/w/b", True), ("p", "/r/notes", "/w/p", True), ("c", "/r/plugins", "/w/c", True),
          ("t1", "/r/notes", "/w/t1", True), ("h", "/r/notes", "/w/h", True), ("t2", "/r/notes", "/w/t2", True)]
    ATTRS = {"/w/a": {"role": "担当", "name": "調べもの", "lifecycle": "persistent", "fresh": "true"},
             "/w/b": {"role": "担当", "name": "ノートの手入れ", "lifecycle": "persistent", "fresh": "true"},
             "/w/p": {"role": "相談", "name": "社長室", "lifecycle": "persistent"},
             "/w/c": {"role": "担当", "name": "割り振り", "lifecycle": "persistent", "fresh": "true"},
             "/w/t1": {"role": "作業", "name": "作業：1", "lifecycle": "ephemeral"},
             "/w/t2": {"role": "作業", "name": "作業：2", "lifecycle": "ephemeral"}}

    @staticmethod
    def play(ids: list[str], moves: Iterable[WorkspaceMove]) -> list[str]:
        """herdr の workspace.move と同じに当てる（動かす前の並びの位置の前に入る）。"""
        now = list(ids)
        for o in moves:
            j, i = now.index(o["workspace"]), o["index"]
            now.insert(i if i < j else i - 1, now.pop(j))
        return now

    def order(self, ws: list[tuple[str, str | None, str | None, bool]]) -> list[WorkspaceMove]:
        listed = [workspace_of(w, label=w, repo_root=root, path=path, linked=linked) for w, root, path, linked in ws]
        skills: dict[str, list[companytypes.Skill]] = {"/r/notes": [skill("ノートの手入れ"), skill("調べもの")], "/r/plugins": []}
        seat_of = lambda path: (role.seat(Attrs.of(self.ATTRS.get(path, {}))), self.ATTRS.get(path, {}).get("name"))
        return sync.flow_order(listed, seat_of, lambda root: skills[root])

    def test_departments_line_up_carry_over_then_standing_in_the_shape_order_then_per_task_then_the_rest(self) -> None:
        moves = self.order(self.WS)
        got = self.play([w[0] for w in self.WS], moves)
        # 本社 d とまとまりの無い x、ほかの会社の c の位置はそのまま。my_notes の部署は 社長室・受け持ちの書き順の担当・作業（今の順）・手で開いた場所
        self.assertEqual(got, ["d", "x", "p", "b", "a", "c", "t1", "t2", "h"])
        self.assertEqual(self.order([next(w for w in self.WS if w[0] == i) for i in got]), [])   # 並んだら動かさない

    def test_sync_orders_only_the_companies_it_read(self) -> None:
        # --sync の会社の並び（tree.build）の部署の属性で並べ、読んでいない会社の作業場は動かさない
        companies = [company_of("notes", "/r/notes", *(department(path, attrs=Attrs.of(attrs), seat=role.seat(Attrs.of(attrs)))
                                                        for path, attrs in self.ATTRS.items() if path != "/w/c"),
                                skills=[skill("ノートの手入れ"), skill("調べもの")])]
        listed = [workspace_of(w, label=w, repo_root=root, path=path, linked=linked) for w, root, path, linked in self.WS]
        listed.insert(6, workspace_of("c2", label="c2", repo_root="/r/plugins", path="/w/c2", linked=True))
        moves = sync.flow_order(*shapes._flow_inputs(companies, listed))
        self.assertEqual(self.play([w["workspace_id"] for w in listed], moves), ["d", "x", "p", "b", "a", "c", "c2", "t1", "t2", "h"])

    def test_apply_order_stops_after_the_first_failure(self) -> None:
        class H(TermStub):
            seen: list[str] = []

            def move_workspace(self, workspace_id: str, insert_index: int) -> None:
                self.seen.append(workspace_id)
                raise real_herdr.Error(["herdr", "api", "workspace.move"], "workspace_not_found")
        got = sync.apply_order([{"workspace": "p", "index": 2, "label": None}, {"workspace": "b", "index": 3, "label": None}], H())
        self.assertEqual([r["status"] for r in got], ["failed", "skipped"])
        self.assertEqual(H.seen, ["p"])


if __name__ == "__main__":
    unittest.main()
