"""会社の形（会社の形の設計 4.2・4.4・9.1）のうち、未解決の質問の読み（OpenAsks）・部署の属性（gitx。Attrs）・herdr の口（HerdrPorts）・部署の情報（Info）の試験。Attrs だけ git は一時のフォルダの本物で、ほかは git（tests/fakegit.py）・herdr・claude を偽物で回す。"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import typing
import unittest
import urllib.parse
from taskcore.ids import AskId, PaneId
from .gitworld import git, make_world
import gitx
import herdr as real_herdr
import herdr_call
import treeasks
import treelines
from nodes import provision, role, tree
from . import scratch, write
from .company_cases import FakeRunner
from .typed import company as company_of, department, given, scratch_inbox, scratch_place, shape

if typing.TYPE_CHECKING:
    from typing import Any
    from _typeshed import ReadableBuffer
    from taskcore.viewtypes import LogRow, RowParty
    from taskcore.wordtypes import AskStatus


class OpenAsks(unittest.TestCase):
    """--tree がログから出す、まだ閉じていないタスク（deliver.open_asks・treeasks.asks_of）と、ほかの会社が兼ねる窓口（会社の形の desk）。"""

    def test_an_ask_closes_by_its_delivery_its_notice_a_forward_or_a_withdrawal(self) -> None:
        import deliver_legacy
        from nodes import deliver
        def ask(i: str) -> LogRow:
            return {"kind": "ask", "id": AskId(i), "status": "queued", "to": {"company": "co", "name": "調べ"}}
        records: list[LogRow] = [ask("a1"), ask("a2"), ask("a3"), ask("a4"), ask("a5"), ask("a6"), {"kind": "ask", "id": AskId("a7"), "status": "failed"},
                   {"kind": "deliver", "id": AskId("d1"), "ask": AskId("a1"), "status": "sent"},
                   {"kind": "deliver", "id": AskId("a2"), "to": "co/段取り"},   # 依頼元の待ち受けへの知らせ
                   {"kind": "forwarded", "id": AskId("a3")}, {"kind": "withdrawn", "id": AskId("a4")},
                   {"kind": "deliver", "id": AskId("d5"), "ask": AskId("a5"), "status": "failed"},   # 知らせられなかった結果報告は閉じない
                   {"kind": "deliver", "id": AskId("d6"), "ask": AskId("a6"), "status": "sent", "for": "x"}]   # --for の返しは今のタスクを閉じない
        self.assertEqual([r["id"] for r in deliver.open_asks(records)], ["a5", "a6"])
        f = pathlib.Path(scratch(), "q-ask.md")
        f.write_text("段取りが回した: 割り振りが止まっている\n\n---\n\n前提が違う、と思ったら返して。\n\n## 困りごと\n本文\n", encoding="utf-8")
        self.assertEqual(deliver_legacy.ask_title(str(f)), "本文")
        self.assertIsNone(deliver_legacy.ask_title("/無い"))

    def test_the_desk_of_another_company_written_in_the_shape_is_the_desk(self) -> None:
        d = scratch()
        info = pathlib.Path(d, "company.toml")
        info.write_text('name = "co"\ndesk = "my_notes/段取り"\n', encoding="utf-8")
        got = tree.read_info(d, None, committed=lambda root: (str(info), info.read_text(encoding="utf-8")))
        self.assertEqual((got["desk"], got["problems"]), ("my_notes/段取り", []))
        company = company_of("co", d, desk_of=got["desk"])
        tree.contacts(company, shape())
        self.assertEqual(company["desk"], {"name": "my_notes/段取り", "role": None, "ask": "--ask my_notes/段取り"})
        bad = tree.read_info(d, None, committed=lambda root: (str(info), 'desk = "段取り"\n'))
        self.assertIn("desk は「会社/名前」", bad["problems"][0])

    def test_open_asks_go_to_the_company_that_holds_the_department(self) -> None:
        import calls
        from nodes import deliver
        inbox = scratch_inbox()
        place = scratch_place()
        deliver.log(inbox, {"kind": "ask", "id": AskId("a1"), "status": "sent", "at": 1, "from": {"name": "段取り"},
                            "to": {"company": "co", "name": "調べ", "path": place}, "file": "/無い"})
        first = company_of("co", "/co")
        first["inbox"] = None
        second = company_of("co", "/co", department(place))
        second["inbox"] = inbox
        treeasks.asks_of([first, second])
        self.assertEqual(first["asks"], [])
        (got,) = second["asks"]
        self.assertEqual((got["id"], got["from"], got["to"], got["state"]), ("a1", "段取り", "調べ", "渡った"))
        shown = company_of("co", "/co")
        shown["asks"] = second["asks"]
        line = "\n".join(treelines.lines([shown]))
        self.assertIn("動いているタスク（ログでまだ閉じていない物。1 件）:", line)
        self.assertIn("    a1  ", line)

    def test_an_ask_moved_by_a_handover_shows_the_successor(self) -> None:
        from nodes import deliver, handover
        inbox, heir = scratch_inbox(), scratch()
        deliver.log(inbox, {"kind": "ask", "id": AskId("a1"), "status": "queued", "at": 1, "from": {"name": "段取り"},
                            "to": {"company": "co", "name": "調べ", "path": "/畳んだ"}, "file": "/無い"})
        deliver.log(inbox, handover.inherited(AskId("a1"), {"company": "co", "name": "作業", "path": heir}, "h1", 2))
        company = company_of("co", "/co", department(heir))
        company["inbox"] = inbox
        treeasks.asks_of([company])
        self.assertEqual([(x["to"], x["state"]) for x in company["asks"]], [("作業", "渡った")])

    def test_an_ask_whose_resend_was_refused_stays_with_the_department_that_holds_it(self) -> None:
        # 調べに積まれた a1 をほかの会社の作業へ頼み直して断られ、その後に調べが受けた（company.ask が a1）
        from nodes import deliver
        inbox, place = scratch_inbox(), scratch_place()
        tries: tuple[tuple[int, AskStatus, RowParty], ...] = ((1, "queued", {"company": "co", "name": "調べ", "path": place}),
                                                       (2, "failed", {"company": "co2", "name": "作業", "path": None}))
        for at, status, to in tries:
            deliver.log(inbox, {"kind": "ask", "id": AskId("a1"), "status": status, "at": at, "from": {"name": "段取り"}, "to": to, "file": "/無い"})
        self.assertEqual([r["at"] for r in deliver.open_asks(deliver.records(inbox), held={AskId("a1")})], [1])
        self.assertEqual([r["at"] for r in deliver.open_asks(deliver.records(inbox)[1:], held={AskId("a1")})], [2])   # 最初の頼みの failed は、受けていれば数える


class Attrs(unittest.TestCase):
    """部署の属性（git の worktree ごとの設定 company.*）と、.git/info/exclude。"""

    def setUp(self) -> None:
        self.src, self.root = make_world()
        self.place = str(pathlib.Path(self.root) / "dept")
        git("-C", self.src, "worktree", "add", "-q", "-b", "dept/a", self.place, "origin/main")

    def test_the_extension_turns_rerere_on_unless_the_owner_set_it(self) -> None:
        git("-C", self.src, "config", "rerere.autoUpdate", "false")   # 持ち主の値は替えない
        self.assertEqual(gitx.enable_worktree_config(self.src), "enabled")
        self.assertEqual(git("-C", self.src, "config", "--get", "rerere.enabled").strip(), "true")
        self.assertEqual(git("-C", self.src, "config", "--get", "rerere.autoUpdate").strip(), "false")

    def test_attrs_are_empty_before_the_extension_and_stay_in_their_own_worktree(self) -> None:
        self.assertEqual(gitx.worktree_attrs(self.place), {})
        self.assertEqual(gitx.enable_worktree_config(self.src), "enabled")
        self.assertEqual(gitx.enable_worktree_config(self.src), "already")
        provision.mark(self.place, self.src, {"role": "調べ役", "boss-account": "p1", "boss": None}, gitx)
        provision.mark(self.place, self.src, {"role": "調べ役"}, gitx)   # 同じ値をもう一度書いても同じ
        self.assertEqual(gitx.worktree_attrs(self.place), {"role": "調べ役", "boss-account": "p1"})
        self.assertEqual(gitx.worktree_attrs(self.src), {})
        # 値は元の clone の .git/worktrees/<部署>/config.worktree に入り、共有の設定には入らない
        self.assertNotIn("company", git("-C", self.src, "config", "--local", "--list"))

    def test_unshared_settings_move_to_the_clone_own_config_whenever_a_department_is_marked(self) -> None:
        # git help worktree の CONFIGURATION FILE: 拡張の下では core.worktree と core.bare = true を共通の設定に置かない。入れる前に
        # 在っても、入れた後に書き足されても（GIT_DIR を継いだ git init など）、部署を立てるたびに元の clone の config.worktree へ移り、部署の作業場は bare に見えない
        own = pathlib.Path(self.src) / ".git" / "config.worktree"
        git("-C", self.src, "config", "--local", "core.worktree", self.src)
        self.assertEqual(gitx.enable_worktree_config(self.src), "enabled")
        # ファイルの字でなく git に読ませる（Windows のパスの区切りは、設定のファイルの中では 2 つ重ねて書かれる）
        self.assertEqual(git("config", "--file", str(own), "--get", "core.worktree").strip(), self.src)
        self.assertEqual(git("-C", self.src, "config", "--get", "core.worktree").strip(), self.src)   # 元の clone から見た値は同じ
        for value, kept in (("yes", "true"), ("false", None)):   # 真の書き方はどれでも移す。false は共通に置いてよい
            git("-C", self.src, "config", "--local", "core.bare", value)
            provision.mark(self.place, self.src, {"role": "調べ役"}, gitx)
            self.assertEqual(git("-C", self.place, "rev-parse", "--is-inside-work-tree").strip(), "true")
            shared = git("-C", self.src, "config", "--local", "--list")
            self.assertNotIn("core.worktree=", shared)
            self.assertEqual("core.bare=false" in shared, kept is None)
            self.assertEqual(f"bare = {kept}" in own.read_text(encoding="utf-8"), kept is not None)
        self.assertEqual(gitx.worktree_attrs(self.place), {"role": "調べ役"})

    def test_exclude_adds_the_line_once(self) -> None:
        path = pathlib.Path(self.src) / ".git" / "info" / "exclude"
        path.write_text("# mine", encoding="utf-8")
        self.assertEqual(provision.hide_claude_dir(self.place, gitx), ["added", "added"])   # worktree から打っても共有の exclude
        self.assertEqual(provision.hide_claude_dir(self.src, gitx), ["already", "already"])
        self.assertEqual(path.read_text(encoding="utf-8"), "# mine\n.claude/settings.local.json\n__pycache__/\n")

    def test_common_dir_and_root_of_a_linked_worktree_are_the_source(self) -> None:
        self.assertEqual(os.path.realpath(gitx.root_of(given(gitx.common_dir(self.place)))), os.path.realpath(self.src))
        self.assertIsNone(gitx.common_dir(scratch()))
        self.assertEqual(gitx.root_of(os.path.join("x", "bare.git")), os.path.join("x", "bare.git"))

    def test_is_merged_reads_the_target(self) -> None:
        self.assertTrue(gitx.is_merged(self.place, "refs/remotes/origin/main"))
        git("-C", self.place, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "--allow-empty", "-m", "x")
        self.assertFalse(gitx.is_merged(self.place, "refs/remotes/origin/main"))


class HerdrPorts(unittest.TestCase):
    def test_workspaces_take_the_repo_root_or_none(self) -> None:
        run = FakeRunner(json.dumps({"result": {"workspaces": [
            {"workspace_id": "w1", "label": "r", "worktree": {"repo_root": "/s/r", "checkout_path": "/s/r"}},
            {"workspace_id": "w3", "label": "d", "worktree": {"repo_root": "/s/r", "checkout_path": "/w/d", "is_linked_worktree": True}},
            {"workspace_id": "w2", "label": "notes", "tokens": {"kind": "tmp"}}]}}))
        self.assertEqual(real_herdr.workspaces(runner=run), [
            {"workspace_id": "w1", "label": "r", "repo_root": os.path.normpath("/s/r"), "path": os.path.normpath("/s/r"),
             "linked": False, "tokens": {}},
            {"workspace_id": "w3", "label": "d", "repo_root": os.path.normpath("/s/r"), "path": os.path.normpath("/w/d"),
             "linked": True, "tokens": {}},
            {"workspace_id": "w2", "label": "notes", "repo_root": None, "path": None, "linked": False, "tokens": {"kind": "tmp"}}])

    def test_move_workspace_sends_one_json_line_to_the_socket_and_reads_the_answer(self) -> None:
        # herdr 0.9.3 の CLI に作業場を並べ替えるコマンドが無いので、ソケットの API に 1 行の JSON で頼む
        sent: list[dict[str, Any]] = []

        class Sock(socket.socket):
            def __init__(self, answer: bytes) -> None:
                super().__init__()   # つながない。送る・受けるは下の 2 つが代わる
                self.answer = answer

            def sendall(self, data: ReadableBuffer, flags: int = 0, /) -> None:
                sent.append(json.loads(bytes(data).decode("utf-8")))

            def recv(self, bufsize: int, flags: int = 0, /) -> bytes:
                out, self.answer = self.answer, b""
                return out
        env = {"HERDR_SOCKET_PATH": "/s/herdr.sock"}
        ok = lambda path: Sock(b'{"id":"works-dispatch","result":{"type":"workspace_list"}}\n')   # noqa: E731
        real_herdr.move_workspace("w3", 1, request=lambda m, p: herdr_call.request(m, p, env=env, connect=ok))
        self.assertEqual((sent[0]["method"], sent[0]["params"]), ("workspace.move", {"workspace_id": "w3", "insert_index": 1}))
        bad = lambda path: Sock(b'{"id":"works-dispatch","error":{"code":"workspace_not_found","message":"x"}}\n')   # noqa: E731
        with self.assertRaises(real_herdr.Error) as got:
            herdr_call.request("workspace.move", {}, env=env, connect=bad)
        self.assertEqual(got.exception.detail, "workspace_not_found")
        run = FakeRunner(json.dumps({"status": "running", "running": True, "socket": "/c/herdr.sock"}))
        self.assertEqual(herdr_call.socket_path({}, run), "/c/herdr.sock")   # herdr の外からは herdr status server --json で引く
        self.assertEqual(run.calls, [["herdr", "status", "server", "--json"]])
        with self.assertRaises(real_herdr.Error):
            herdr_call.socket_path({}, FakeRunner("server:\n  socket: /c/herdr.sock\n"))   # 人向けの文は読まない

    def test_rename_workspace_passes_the_label_as_one_argument(self) -> None:
        run = FakeRunner(json.dumps({"result": {"type": "workspace_info"}}))
        real_herdr.rename_workspace("wX", "初見 読み", runner=run)
        self.assertEqual(run.calls, [["herdr", "workspace", "rename", "wX", "初見 読み"]])

    def test_metadata_sets_and_clears_in_one_call(self) -> None:
        run = FakeRunner("")
        real_herdr.report_pane_metadata(PaneId("p"), "company", real_herdr.PaneFace("調べ役", None, {"role": "調べ役"}, ["boss"]), runner=run)
        self.assertEqual(run.calls, [["herdr", "pane", "report-metadata", "p", "--source", "company", "--display-agent", "調べ役",
                                      "--clear-title", "--token", "role=調べ役", "--clear-token", "boss"]])

    def test_workspace_metadata_sets_and_clears_in_one_call(self) -> None:
        run = FakeRunner("")
        real_herdr.report_workspace_metadata("wX", "company", {"kind": "always · new"}, ["old"], runner=run)
        self.assertEqual(run.calls, [["herdr", "workspace", "report-metadata", "wX", "--source", "company",
                                      "--token", "kind=always · new", "--clear-token", "old"]])

    def test_read_returns_the_screen_text(self) -> None:
        self.assertEqual(real_herdr.read(PaneId("p"), 3, runner=FakeRunner("a\nb\n")), "a\nb\n")
        with self.assertRaises(real_herdr.Error):
            real_herdr.read(PaneId("p"), 3, runner=FakeRunner("", rc=1))


class Info(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch(prefix="company-")
        self.settings = scratch(prefix="company-settings-")

    def test_none_without_a_file(self) -> None:
        got = tree.read_info(self.root, self.settings)
        self.assertEqual((got["source"], got["skills"], got["problems"]), (None, [], []))

    def test_settings_file_is_read_when_the_repo_has_none(self) -> None:
        local = write(tree.settings_info_path(self.settings, self.root), 'name = "ノート"\n[[skills]]\nid = "r"\nname = "調べもの"\n')
        self.assertEqual(os.path.basename(local), urllib.parse.quote(os.path.realpath(self.root), safe="") + ".toml")
        got = tree.read_info(self.root, self.settings)
        self.assertEqual((got["source"], got["name"]), ("settings", "ノート"))
        self.assertEqual(got["skills"], [{"id": "r", "name": "調べもの", "description": None, "role": None, "model": None, "effort": None, "settings": None, "account": None, "start": None,
                                          "lifetime": "per-ask", "rent_or_buy": None, "paths": None}])

    def test_lifetime_is_read_and_falls_back_to_the_role(self) -> None:
        # lifetime（部署の寿命）: 受け持ちに書けばそれ、無ければ受け持ちの役の lifetime、役も無ければ per-ask。形が違えば外して役の値
        write(os.path.join(self.root, ".claude", "company.toml"),
              '[[roles]]\nname = "担当"\nlifetime = "always"\n'
              '[[skills]]\nname = "a"\nlifetime = "until-idle"\n[[skills]]\nname = "b"\nlifetime = "per-ask"\nrole = "担当"\n'
              '[[skills]]\nname = "c"\nrole = "担当"\n[[skills]]\nname = "d"\n'
              '[[skills]]\nname = "e"\nlifetime = "keep"\nrole = "担当"\n[[skills]]\nname = "f"\nrent_or_buy = "no"\n'
              '[[skills]]\nname = "g"\nlifetime = "on-demand"\nrole = "担当"\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual([s["lifetime"] for s in got["skills"]],
                         ["until-idle", "per-ask", "always", "per-ask", "always", "per-ask", "always"])
        # 外した値 on-demand（2026-11-01 に until-idle に名前を替えた）は読まず、今の値を添えて注記に出す。役の値で扱う
        self.assertEqual(got["problems"], [
            f"{got['path']}: skills[4]（e）: lifetime は {'・'.join(role.LIFETIMES)} のどれか。外す",
            f"{got['path']}: skills[5]（f）の rent_or_buy は true か false。外して、役の値で扱う",
            f"{got['path']}: skills[6]（g）: 外した値 lifetime = \"on-demand\" は読まない（until-idle に名前を替えた。lifetime = \"until-idle\" と書く）"])

    def test_paths_are_read_and_bad_ones_are_dropped(self) -> None:
        # paths（受け持ちが預かるファイル。--land が受け持ちの外の変更を知らせる）: 空でない文字列の並びだけ読み、形が違えば外して照合しない
        write(os.path.join(self.root, ".claude", "company.toml"),
              '[[skills]]\nname = "a"\npaths = [" a/ ", "*.md"]\n[[skills]]\nname = "b"\npaths = "b/"\n'
              '[[skills]]\nname = "c"\npaths = ["c/", ""]\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual([s["paths"] for s in got["skills"]], [["a/", "*.md"], None, None])
        self.assertEqual(got["problems"], [
            f"{got['path']}: skills[1]（b）の paths は空でないパスの並び。外して、受け持ちの外の照合をしない",
            f"{got['path']}: skills[2]（c）の paths は空でないパスの並び。外して、受け持ちの外の照合をしない"])

    def test_repo_file_wins_and_unknown_fields_are_skipped(self) -> None:
        write(tree.settings_info_path(self.settings, self.root), 'name = "ローカル"\n')
        write(os.path.join(self.root, ".claude", "company.toml"),
              'name = "会社"\ndescription = "説明"\nversion = "1"\n'
              '[[skills]]\nid = "r"\nname = "調べもの"\ndescription = "結論と原典の一句"\nrole = "調べ役"\ntags = ["x"]\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual((got["source"], got["name"], got["description"]), ("repo", "会社", "説明"))
        self.assertEqual(got["skills"][0]["role"], "調べ役")

    def test_duty_model_and_effort_are_read_and_bad_ones_are_dropped_alone(self) -> None:
        # 部署ごとのモデルと effort は受け持ちに書く。形の違うフィールドはそのフィールドだけ外し、受け持ち（部署の説明）は残す
        write(os.path.join(self.root, ".claude", "company.toml"),
              '[[skills]]\nname = "割り振り"\nrole = "担当"\nmodel = "sonnet"\neffort = "low"\n'
              '[[skills]]\nname = "点検"\nrole = "担当"\nmodel = "inherit"\neffort = "hihg"\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual([(s["name"], s["model"], s["effort"]) for s in got["skills"]], [("割り振り", "sonnet", "low"), ("点検", None, None)])
        self.assertEqual(len(got["problems"]), 2)
        self.assertIn("inherit は作っていない", got["problems"][0])
        # 書ける値の並びは role の 1 か所の定義（EFFORTS と inherit）から引く。値を足しても読みの振る舞いの照合は替わらない
        self.assertIn(f"effort は {'・'.join(role.EFFORTS + (role.INHERIT,))} のどれか。外して、役の effort で起動する", got["problems"][1])

    def test_duty_settings_are_read_and_a_non_table_is_dropped(self) -> None:
        write(os.path.join(self.root, ".claude", "company.toml"),
              '[[skills]]\nname = "調べもの"\nsettings = { promptCacheTtl = "5m" }\n'
              '[[skills]]\nname = "点検"\nsettings = "5m"\n[[skills]]\nname = "手入れ"\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual([s["settings"] for s in got["skills"]], [{"promptCacheTtl": "5m"}, None, None])
        self.assertEqual(len(got["problems"]), 1)
        self.assertIn("skills[1]（点検）の settings は表。外して", got["problems"][0])
        self.assertEqual(got["notes"], [])   # 知らない鍵の注記が出ない

    def test_broken_file_is_a_problem_and_does_not_fall_back(self) -> None:
        write(os.path.join(self.root, ".claude", "company.toml"), "name = \n")
        write(tree.settings_info_path(self.settings, self.root), 'name = "ローカル"\n')
        got = tree.read_info(self.root, self.settings)
        self.assertEqual(got["source"], "repo")
        self.assertIsNone(got["name"])
        self.assertIn("TOML として読めない", got["problems"][0])

    def test_wrong_shapes_are_named(self) -> None:
        # どちらの形の誤りも、どこが違うか（name の型と、name の無い skills の何番目か）を名指す。片方の検査が壊れて別の注記に替われば赤
        write(os.path.join(self.root, ".claude", "company.toml"), 'name = 3\nskills = [{ id = "x" }]\n')
        got = tree.read_info(self.root, None)
        self.assertEqual(got["problems"], [f"{got['path']}: name が文字列で無い", f"{got['path']}: skills[0] に name が無い"])
        self.assertIsNone(got["name"])
        self.assertEqual(got["skills"], [])


if __name__ == "__main__":
    unittest.main()
