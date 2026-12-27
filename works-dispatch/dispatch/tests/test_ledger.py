"""ログの射影（docs/ledger.md）: ledger ノードのタスクの木と状態、ログの行の種類の一覧、--todo の入口。ログは一時のフォルダの本物。"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import os
import pathlib
import re
import tempfile
import typing
import unittest
from unittest import mock

from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import DISPATCH, schemacheck
from kit import filex, timex
import inboxio
import todo
import deliver_legacy
from nodes import deliver, wake
from taskcore import ledger, todoview
from taskcore.ids import AskId, SessionId
from .portstubs import BarePorts, GitStub

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Unpack
    from taskcore.viewtypes import HolderRow, LogRow, RowParty, TaskView
    from taskcore.wordtypes import AskStatus, RowKind

A, B, C, D = (AskId(f"20261018-0000{n:02d}-{h}") for n, h in ((1, "aaaaaa"), (2, "bbbbbb"), (3, "cccccc"), (4, "dddddd")))


class Extra(typing.TypedDict, total=False):
    """ask の行に足すフィールド。"""

    cause: AskId | None
    causes: list[AskId]


def ask(i: str, at: float, status: AskStatus = "sent", frm: RowParty | None = None, to: RowParty | None = None, **extra: Unpack[Extra]) -> LogRow:
    row: LogRow = {"id": AskId(i), "kind": "ask", "at": at, "status": status, "from": frm or {"name": "desk", "place": "/desk"},
                   "to": to or {"company": "co", "name": "調べ", "path": "/co/dept"}, "file": None}
    if "cause" in extra:
        row["cause"] = extra["cause"]
    if "causes" in extra:
        row["causes"] = extra["causes"]
    return row


def build(rows: list[LogRow], questions_of: Callable[[LogRow], object] | None = None) -> dict[AskId, TaskView]:
    return ledger.build(ledger.merge(rows), questions_of=questions_of)["tasks"]


class Projection(unittest.TestCase):
    def test_received_at_is_the_last_place_that_took_the_ask(self) -> None:
        rows: list[LogRow] = [ask(A, 1, "queued", to={"name": "調べ", "path": "/co/dept"}), {"id": A, "kind": "handed", "at": 2, "place": "/co/dept/sub"},
                ask(B, 3, "failed", to={"name": "調べ", "path": "/co/gone"})]
        self.assertEqual(ledger.received_at(rows, A), "/co/dept/sub")
        self.assertIsNone(ledger.received_at(rows, B))   # 届かなかったタスクは、どこも受けていない
        self.assertIsNone(ledger.received_at(rows, C))

    def test_an_ask_taken_here_is_working_but_one_taken_to_another_place_waits_for_its_ask_row(self) -> None:
        rows: list[LogRow] = [ask(A, 1, "queued"), {"id": A, "kind": "taken", "at": 2, "to": {"name": "調べ", "role": "担当"},
                                      "by": {"session": SessionId("s"), "place": "/co/dept"}},
                ask(B, 1, "queued"), {"id": B, "kind": "taken", "at": 2, "to": {"ask": "作業"}, "by": {"session": SessionId("s"), "place": "/desk"}}]
        tasks = build(rows)
        self.assertEqual((tasks[A]["state"], tasks[B]["state"]), ("working", "queued"))
        self.assertEqual((ledger.received_at(rows, A), ledger.received_at(rows, B)), ("/co/dept", "/co/dept"))

    def test_state_is_the_last_state_row_and_finished_states_stay(self) -> None:
        rows: list[LogRow] = [ask(A, 1, "queued"), {"id": A, "kind": "handed", "at": 2, "place": "/co/dept"},
                {"id": A, "kind": "waiting", "at": 3, "why": "持ち主の答え"}]
        self.assertEqual(build(rows)[A]["state"], "waiting")
        self.assertEqual(build(rows)[A]["why"], "持ち主の答え")
        rows.append({"id": A, "kind": "resumed", "at": 4})
        self.assertEqual(build(rows)[A]["state"], "working")
        rows += [{"id": AskId("f1"), "kind": "deliver", "ask": A, "at": 5, "status": "sent"},
                 {"id": AskId("n1"), "kind": "note", "ask": A, "at": 6, "status": "noticed"}]
        got = build(rows)[A]
        self.assertEqual((got["state"], got["label"], got["progress"], got["open"], got["notes"]), ("done", "完了", "completed", False, 1))
        # 中止・届かず・届かなかった結果報告（failed）・回した元への返し（for）
        self.assertEqual(build([ask(A, 1, "queued"), {"id": A, "kind": "withdrawn", "at": 2}])[A]["progress"], "cancelled")
        self.assertEqual(build([ask(A, 1, "failed")])[A]["open"], False)
        self.assertEqual(build([ask(A, 1), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 2, "status": "failed"}])[A]["state"], "working")
        self.assertEqual(build([ask(A, 1), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 2, "status": "sent", "for": B}])[A]["state"],
                         "working")
        # 依頼元の待ち受けへの知らせ（to が字の行）は、id がタスク
        self.assertEqual(build([ask(A, 1), {"id": A, "kind": "deliver", "at": 2, "to": "co/desk", "file": "/f.md"}])[A]["state"], "done")

    def test_a_refused_resend_leaves_a_queued_task_queued(self) -> None:
        # 順番待ちのタスクを --take で頼み直して断られた（同じ番号の ask failed）: 順番待ちに戻るので、状態は queued のまま開いている。
        # 待ち受け（open_asks）も前の queued の行で開いたと見るので、答えがそろう。最初の ask が failed なら failed（閉じている）
        elsewhere: RowParty = {"company": "co", "name": "作業", "path": "/co/work"}
        refused: list[LogRow] = [ask(A, 1, "queued"), ask(A, 2, "failed", to=elsewhere)]
        self.assertEqual((build(refused)[A]["state"], build(refused)[A]["open"]), ("queued", True))
        self.assertEqual([r["id"] for r in ledger.open_asks(ledger.merge(refused))], [A])
        # 宛先も、積まれている部署のまま。届いた頼み直しでは、頼み直した先に替わる
        self.assertEqual(build(refused)[A]["to"], {"company": "co", "name": "調べ"})
        again = build(refused + [ask(A, 3, to=elsewhere)])[A]
        self.assertEqual((again["state"], again["to"]["name"]), ("working", "作業"))
        self.assertEqual(build([ask(A, 1, "failed")])[A]["state"], "failed")
        # 最初の ask の行より前にほかの行（handed）が在っても、最初の ask の failed は失敗にする（状態の有無でなく、ask の行の順で見る）
        self.assertEqual(build([{"id": A, "kind": "handed", "at": 1, "place": "/p"}, ask(A, 2, "failed")])[A]["state"], "failed")

    def test_the_rows_of_one_ask_in_two_ledgers_are_one_task(self) -> None:
        sent = ask(A, 1, "queued")
        got = ledger.build(ledger.merge([sent, {"id": A, "kind": "queued", "at": 1, "to": "co/調べ"}],
                                        [sent, {"id": A, "kind": "handed", "at": 2, "place": "/co/dept"}]))
        self.assertEqual((list(got["tasks"]), got["tasks"][A]["state"], got["roots"]), ([A], "working", [A]))

    def test_parents_come_from_forwarded_rows_then_cause_then_the_place_for_old_rows(self) -> None:
        dept: RowParty = {"name": "調べ", "place": "/co/dept/sub"}
        rows: list[LogRow] = [ask(A, 1), ask(B, 2, frm=dept, cause=A, to={"name": "作業", "path": "/co/work"}),
                ask(C, 3, frm=dept),   # C は cause の無い古い行
                {"id": C, "kind": "forwarded", "at": 4, "child": D}, ask(D, 4, frm={"name": "窓口", "place": "/elsewhere"})]
        got = build(rows)
        self.assertEqual([(i, got[i]["parent"], got[i]["parent_by"]) for i in (A, B, C, D)],
                         [(A, None, None), (B, A, "cause"), (C, A, "inferred"), (D, C, "forwarded")])
        self.assertEqual(got[C]["state"], "done")
        self.assertTrue(got[C]["forwarded"])
        # cause のフィールドが在って空（受けていたタスクが無い場所から打った）なら、古い行の見分けをしない
        self.assertIsNone(build([ask(A, 1), ask(B, 2, frm=dept, cause=None)])[B]["parent"])
        # 古い行の見分けは、その場所がその時まだ閉じていないタスクにだけ結ぶ（返し終えた前のタスクの子にしない）
        rows = [ask(A, 1), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 2, "status": "sent"}, ask(B, 3, frm=dept)]
        self.assertIsNone(build(rows)[B]["parent"])

    def test_extra_causes_link_the_ask_under_each_listed_parent_without_moving_its_tree_parent(self) -> None:
        # 束の合図が回したタスク（束の設計 9）: 親は cause の 1 つのまま、causes に並べたタスクの子にも並べる（自分・親・自分の下・無いタスクは飛ばす）
        dept: RowParty = {"name": "調べ", "place": "/co/dept"}
        rows: list[LogRow] = [ask(A, 1), ask(B, 2), ask(C, 3, frm=dept, cause=A, causes=[B, A, C, AskId("missing")]), ask(D, 4, frm=dept, cause=C, causes=[C])]
        got = build(rows)
        self.assertEqual((got[C]["parent"], got[C]["parent_by"]), (A, "cause"))
        self.assertEqual((got[A]["children"], got[B]["children"], got[C]["children"]), ([C], [C], [D]))

    def test_a_forwarded_ask_missing_from_the_ledgers_read_still_leads_to_its_child(self) -> None:
        rows: list[LogRow] = [{"id": AskId("a0"), "kind": "forwarded", "at": 1, "child": A, "boss": {"name": "社長室"}, "from": {"name": "desk"}},
                ask(A, 2, "queued")]
        view = ledger.build(ledger.merge(rows))
        self.assertEqual((view["tasks"][AskId("a0")]["children"], view["tasks"][AskId("a0")]["from"]), ([A], "社長室"))
        self.assertEqual(todoview.forwarded_open(view, AskId("a0")), [A])

    def test_open_holders_link_the_next_asks_and_keep_the_others_as_questions(self) -> None:
        rows: list[LogRow] = [ask(A, 1), ask(B, 2, frm={"name": "x", "place": "/x"}),
                {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 3, "status": "sent",
                 "holders": [{"holder": f"割り振り（タスク番号 {B}）", "ask": B}, {"holder": "持ち主（価値で選ぶ）", "ask": None}]}]
        got = build(rows)
        self.assertEqual((got[A]["state"], got[A]["follows"], got[A]["open"]), ("done", [B], True))   # 続きが開いているので開いている
        self.assertEqual([q["holder"] for q in got[A]["questions"]], [f"割り振り（タスク番号 {B}）", "持ち主（価値で選ぶ）"])
        rows.append({"id": AskId("g"), "kind": "deliver", "ask": B, "at": 4, "status": "sent"})
        # 持ち主の問いが閉じていない間は開いている（--board の入力待ちと同じ答え。taskcore の設計 6 の 5）
        self.assertTrue(build(rows)[A]["open"])
        rows.append({"id": AskId("s"), "kind": "settled", "at": 5, "deliver": "f"})
        self.assertFalse(build(rows)[A]["open"])   # 持ち主の問いは --settle で閉じる。部署の担当者は閉じる行が無いので開いている物に数えない
        # holders のフィールドの無い古い結果報告の行は questions_of で読み、6 桁の短いタスク番号も 1 つに当たれば結ぶ
        old: list[LogRow] = [ask(A, 1), ask(B, 2, frm={"name": "x", "place": "/x"}), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 3, "status": "sent"}]
        got = build(old, questions_of=lambda r: [{"holder": "段取り（タスク番号 bbbbbb）", "ask": None}])
        self.assertEqual(got[A]["follows"], [B])
        # holders のフィールドの担当者（頭書きの holder）からは、古い行なら拾える字でも 6 桁を拾わない（名前の中の 16 進の字をタスク番号と取り違えない。タスク番号 0715c5）
        old[-1]["holders"] = [{"holder": "段取り（タスク番号 bbbbbb）", "ask": None}]
        self.assertEqual(build(old)[A]["follows"], [])

    def test_follows_in_a_loop_do_not_hang(self) -> None:
        rows: list[LogRow] = [ask(A, 1), ask(B, 2, frm={"name": "x", "place": "/x"}),
                {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 3, "status": "sent", "holders": [{"holder": B, "ask": B}]},
                {"id": AskId("g"), "kind": "deliver", "ask": B, "at": 4, "status": "sent", "holders": [{"holder": A, "ask": A}]}]
        got = build(rows)
        self.assertEqual((got[A]["open"], got[B]["open"]), (False, False))

    def test_select_drops_finished_branches_unless_asked(self) -> None:
        dept: RowParty = {"name": "調べ", "place": "/co/dept"}
        rows: list[LogRow] = [ask(A, 1), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 5, "status": "sent"},
                ask(B, 2, frm=dept, cause=A), ask(C, 3, frm=dept, cause=A), {"id": AskId("g"), "kind": "deliver", "ask": C, "at": 4, "status": "sent"},
                ask(D, 6), {"id": AskId("h"), "kind": "deliver", "ask": D, "at": 7, "status": "sent"}]
        view = ledger.build(ledger.merge(rows))
        (root,) = todoview.select(view)
        self.assertEqual((root["task"]["id"], [k["task"]["id"] for k in root["kids"]]), (A, [B]))
        self.assertEqual([n["task"]["id"] for n in todoview.select(view, everything=True)], [D, A])   # 新しく動いた順
        self.assertEqual([k["task"]["id"] for k in todoview.select(view, top=A, everything=True)[0]["kids"]], [B, C])
        self.assertEqual(todoview.lines(todoview.select(view)), [f"- [完了] （題なし）  {A}", f"  - [進行中] （題なし）  {B}"])

    def test_forwarded_open_follows_only_the_forwarded_links(self) -> None:
        dept: RowParty = {"name": "調べ", "place": "/co/dept"}
        rows: list[LogRow] = [ask(A, 1), {"id": A, "kind": "forwarded", "at": 2, "child": B}, ask(B, 2, "queued"),
                {"id": B, "kind": "forwarded", "at": 3, "child": C}, ask(C, 3), ask(D, 4, frm=dept, cause=C),
                {"id": AskId("f"), "kind": "deliver", "ask": C, "at": 5, "status": "sent"}]
        view = ledger.build(ledger.merge(rows))
        self.assertEqual(todoview.forwarded_open(view, A), [])    # C は済み。C が出した D へは回していないのでたどらない
        self.assertEqual(todoview.forwarded_open(view, D), [D])

    def test_awaited_follows_forwarded_links_and_holders_but_not_children(self) -> None:
        # 2026-10-19 の my_notes: 部署が段取りに入れるのをタスク（A）、段取りは持ち主への問い（B。社長室が受けた）を担当者に書いて返した。
        # 社長室は B を受けたまま別件（D）を出し続けたので、子までたどる open は B が閉じた後も閉じなかった（タスク番号 2a2001）
        desk: RowParty = {"name": "社長室", "place": "/co/desk"}
        rows: list[LogRow] = [ask(A, 1), ask(B, 2, frm={"name": "段取り", "place": "/co"}),
                {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 3, "status": "sent", "holders": [{"holder": B, "ask": B}]},
                ask(D, 4, frm=desk, cause=B)]
        view = ledger.build(ledger.merge(rows))
        self.assertEqual(todoview.awaited(view, A), [B])
        rows.append({"id": AskId("g"), "kind": "deliver", "ask": B, "at": 5, "status": "sent"})
        view = ledger.build(ledger.merge(rows))
        self.assertEqual(todoview.awaited(view, A), [])
        self.assertTrue(view["tasks"][A]["open"])   # --todo は B の子の D まで開いていると出す
        # 回して閉じたタスクは回した先をたどる。知らないタスク番号は空
        rows = [ask(A, 1), {"id": A, "kind": "forwarded", "at": 2, "child": B}, ask(B, 2)]
        self.assertEqual(todoview.awaited(ledger.build(ledger.merge(rows)), A), [B])
        self.assertEqual(todoview.awaited(ledger.build(ledger.merge(rows)), AskId("x")), [])

    def test_the_page_is_one_file_with_its_own_style_and_script(self) -> None:
        rows: list[LogRow] = [ask(A, 1), {"id": AskId("f"), "kind": "deliver", "ask": A, "at": 2, "status": "sent", "holders": [{"holder": B, "ask": B}]},
                ask(B, 3, frm={"name": "x", "place": "/x"})]
        view = ledger.build(ledger.merge(rows), title_of=lambda f: "<題>")
        view["tasks"][A]["file"] = "/a.md"
        page = todoview.page(todoview.select(view, everything=True), view, todoview.PageLook("10-18 12:00"))
        self.assertNotRegex(page, r"<script[^>]+src|<link|@import|https?://")
        self.assertIn(f'id="t-{B}"', page)
        self.assertIn(f'href="#t-{B}"', page)
        self.assertIn('<body class="hide">', page)
        self.assertIn("完了した物も出す", page)


class Log(unittest.TestCase):
    """受信箱のログの足しと読み（inboxio）: 待ち受けの動きの行（ledger.WATCH_KINDS）はログと別のファイルに在り、ログを読む側に出ない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.inbox = InboxDir(tmp.name)

    def test_watcher_rows_go_to_their_own_file_and_the_others_to_the_log(self) -> None:
        for kind in ledger.KINDS:
            inboxio.log(self.inbox, {"kind": kind, "at": 1})
        self.assertEqual({r["kind"] for r in inboxio.watch_records(self.inbox)}, ledger.WATCH_KINDS)
        self.assertEqual({r["kind"] for r in inboxio.records(self.inbox)}, set(ledger.KINDS) - ledger.WATCH_KINDS)

    def test_watcher_rows_an_older_version_left_in_the_log_are_not_read(self) -> None:
        # 字で飛ばすので、本文に同じ字を持つほかの行を巻き込まない
        rows = [{"kind": "keepalive", "at": 1}, {"id": "a", "kind": "note", "at": 2, "text": '{"kind": "keepalive"}'}, {"kind": "hopped", "at": 3}]
        for r in rows:
            filex.append_line(os.path.join(self.inbox, ledger.LOG), json.dumps(r, ensure_ascii=False, sort_keys=True))
        self.assertEqual(inboxio.records(self.inbox), [rows[1]])

    def test_only_the_asked_kinds_are_read(self) -> None:
        rows: tuple[LogRow, ...] = ({"kind": "deliver", "at": 1}, {"kind": "settled", "at": 2}, {"kind": "note", "at": 3, "for": "deliver"}, {"kind": "ask", "at": 4})
        for r in rows:
            inboxio.log(self.inbox, r)
        self.assertEqual([r["at"] for r in inboxio.records(self.inbox, kinds=("deliver", "settled"))], [1, 2])

    def test_the_watcher_file_is_set_aside_at_its_limit_and_keeps_one_older_generation(self) -> None:
        with mock.patch.object(inboxio, "WATCH_LIMIT", 60):   # 1 行 30 バイト余りなので 2 行で超える
            for n in range(7):
                inboxio.log(self.inbox, {"kind": "keepalive", "at": n})
        older = filex.read_jsonl(os.path.join(self.inbox, ledger.WATCH_LOG + ".1")).rows
        self.assertEqual(([r["at"] for r in older], [r["at"] for r in inboxio.watch_records(self.inbox)]), ([4, 5], [6]))

    def test_merge_drops_only_rows_that_are_the_same_as_a_whole(self) -> None:
        # 同じ行が 2 つの会社のログに在れば 1 つにする。時刻・種類・番号だけが同じ別の行（宛先ごとの行など）は残す
        a: LogRow = {"id": AskId("x"), "kind": "note", "at": 2, "to": "co/a"}
        b: LogRow = {"id": AskId("x"), "kind": "note", "at": 2, "to": "co/b"}
        first: LogRow = {"kind": "told", "at": 1, "ids": ["x"]}
        self.assertEqual(ledger.merge([a, b], [{**a}, first]), [first, a, b])


class ConstantNames:
    """コードに出る名前を、そのモジュールの文字の定数の値まで引く。trees は {ファイルのパス: 構文木}。"""

    def __init__(self, trees: dict[pathlib.Path, ast.Module]) -> None:
        # 型を書いた代入（KIND: typing.Final = "handover"）も定数
        self.consts: dict[tuple[str, str], object] = {(p.stem, t.id): n.value.value for p, tree in trees.items() for n in tree.body
                       if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
                       for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        self.modules = {p.stem for p in trees}
        froms = {p: [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] for p, tree in trees.items()}
        self.aliases = {p: {a.asname: a.name for n in found for a in n.names if a.asname} for p, found in froms.items()}
        # from で引いた定数（boardsettle.py の from taskcore.questions import SETTLED）は、引いた元のファイルの定数で引く
        # （CI の run 47600938709 で、引けずに名前の字 SETTLED のまま残り、KINDS に無いと赤になった）
        self.imported = {p: {a.asname or a.name: (n.module.rsplit(".", 1)[-1], a.name) for n in found if n.module for a in n.names}
                         for p, found in froms.items()}

    def value(self, p: pathlib.Path, node: ast.expr) -> object:
        """ファイル p の式 node の値（引けない名前は名前の字のまま、名前でも定数でもない式は None）。"""
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.consts.get((p.stem, node.id), self.consts.get(self.imported[p].get(node.id, ("", "")), node.id))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):   # import の別名（from nodes import handover as ho）も引く
            mod = self.aliases[p].get(node.value.id, node.value.id)
            return self.consts.get((mod, node.attr), ast.unparse(node)) if mod in self.modules else None   # 値の属性（e.kind）は定数でない
        return None


def row_kinds(tree: ast.Module) -> Iterator[ast.expr]:
    """ログの行の辞書（種類 kind と時刻 at を持つ物）の、種類の式。"""
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            keys = [k.value if isinstance(k, ast.Constant) else None for k in n.keys]
            if "kind" in keys and "at" in keys:
                yield n.values[keys.index("kind")]


def notice_kinds(tree: ast.Module) -> list[ast.expr]:
    """知らせの行を組む wake.notice の呼びの、種類の引数の式。"""
    return [n.args[1] for n in ast.walk(tree)
            if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("wake.notice") and len(n.args) >= 2]


class Catalog(unittest.TestCase):
    """ログに行を書くコードの種類（kind）が、みな ledger.KINDS と行の形（schemas/ledger.schema.json）に載っている。"""

    def written_kinds(self) -> dict[object, str]:
        """ログに行を書くコードの種類（kind）→ 書いた所。"""
        files = sorted(DISPATCH.glob("*.py")) + sorted(DISPATCH.glob("nodes/*.py")) + sorted(DISPATCH.glob("taskcore/*.py"))   # taskcore は芯（目標を結ぶ行を作る）
        trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in files}
        names = ConstantNames(trees)
        found: dict[object, str] = {}
        for p, tree in trees.items():
            for node in row_kinds(tree):
                got = names.value(p, node)
                if got is not None:
                    found.setdefault(got, f"{p.name}:{node.lineno}")
            for node in notice_kinds(tree):
                found.setdefault(names.value(p, node), f"{p.name}:{node.lineno}")
        found.pop("kind", None)   # wake.notice の中の辞書（種類は呼ぶ側の引数）
        return found

    def test_every_kind_written_is_in_the_catalog(self) -> None:
        found = self.written_kinds()
        self.assertGreaterEqual(len(found), 15, found)
        self.assertEqual({k: at for k, at in found.items() if k not in ledger.KINDS}, {})

    def test_the_catalog_and_the_schemas_agree(self) -> None:
        self.assertEqual(set(schemacheck.schema("ledger")["properties"]["rows"]["items"]["properties"]["kind"]["enum"]), set(ledger.KINDS))
        task = schemacheck.schema("todo")["properties"]["forest"]["items"]["properties"]["task"]["properties"]
        self.assertEqual(set(task["state"]["enum"]), set(ledger.STATES))
        self.assertEqual(set(task["progress"]["enum"]), {p for _, p in ledger.STATES.values()})


class Holders(unittest.TestCase):
    def test_open_holders_reads_each_question(self) -> None:
        text = (f"- A を決める。担当者: 持ち主（価値で選ぶ）\n- B を直す。担当者: 割り振り（タスク番号 {B}）\n- 担当者の無い件")
        self.assertEqual(deliver_legacy.open_holders(text), [{"holder": "持ち主（価値で選ぶ）", "ask": None, "severity": "P2"},
                                                      {"holder": f"割り振り（タスク番号 {B}）", "ask": B}])
        self.assertEqual(deliver_legacy.open_holders("なし"), [])
        self.assertEqual(deliver_legacy.open_holders(None), [])

    def test_task_title_is_not_the_name_of_a_heading(self) -> None:
        """段取りのタスクは「## 困りごと」の見出しから始まる。見出し・誰からの何かだけを言う文・項目名を題にせず、中身の最初の文を題にする。"""
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "a.md")
            for text in ("## 困りごと\n--todo の題が見出しの名前になる。持ち主が聞いた。\n\n## 目的\n分かる\n",
                         "## 困っていること（今壊れている）\n- --todo の題が見出しの名前になる。\n",
                         "社長室からのタスクです（穴の直し。急ぎ）。\n\n## 困りごと\n--todo の題が見出しの名前になる\n",
                         "段取りからのタスクです。困っていること: --todo の題が見出しの名前になる。続き\n",
                         "知らせです（返事は要りません）。--todo の題が見出しの名前になる。\n",
                         "社長室からのタスクです。\n困っていること:\n--todo の題が見出しの名前になる。\n"):
                p.write_text(text, encoding="utf-8")
                self.assertEqual(deliver_legacy.task_title(str(p)), "--todo の題が見出しの名前になる", text)
            p.write_text("## 困りごと\n0.66.2 の題を直す\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "0.66.2 の題を直す")
            p.write_text("## 困りごと\n1. 題を直す\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "題を直す")
            p.write_text("## 困りごと\np1からp3へ\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "p1からp3へ")
            p.write_text("## 困りごと\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "困りごと")
            p.write_text("## 困りごと\n" + "あ" * 70 + "。\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "あ" * 60 + "…")

    def test_task_title_takes_the_first_owner_words(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "a.md")
            p.write_text("持ち主のタスクです（社長室から）。\n\n## 持ち主の言葉\n- 「ログから木を作って」\n- 「次」\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "ログから木を作って")
            p.write_text("タスク: ブランチを直す\n\n本文\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "ブランチを直す")
            p.write_text("持ち主のタスクです（社長室から）。\n\n持ち主の言葉（そのまま）:「p3 に張り替えて。」\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "p3 に張り替えて。")
            p.write_text("持ち主のタスクです（社長室から）。\n\n持ち主の言葉（そのまま）:\n「都度が何個かあるけど「動いて」ないね」（補足）\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "都度が何個かあるけど「動いて」ないね")
            p.write_text("## 持ち主の言葉\n「困りごと」が題になる\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "「困りごと」が題になる")
            p.write_text("## 持ち主の言葉\n「閉じの無い言葉\n", encoding="utf-8")
            self.assertEqual(deliver_legacy.task_title(str(p)), "閉じの無い言葉")
            self.assertIsNone(deliver_legacy.task_title(os.path.join(d, "nope.md")))


class CommonDirs(GitStub):
    """common_dir だけを答える git の偽物。"""

    def __init__(self, answer: Callable[[str], str | None]) -> None:
        self.answer = answer

    def common_dir(self, cwd: str) -> str | None:
        return self.answer(cwd)


class TodoPorts(BarePorts):
    """--todo の口。作業場の属性は own を返す。"""

    own = Attrs()

    def attrs(self, cwd: str) -> Attrs:
        return self.own


class Todo(unittest.TestCase):
    """--todo: 打った場所の会社のログから、行が指すほかの会社のログまでたどって木を出す。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        mine, theirs = (root / name / ".git" / "company" / "inbox" for name in ("mine", "theirs"))
        self.mine, self.theirs = InboxDir(str(mine)), InboxDir(str(theirs))
        for inbox in (mine, theirs):
            inbox.mkdir(parents=True)
        (root / "theirs" / "dept").mkdir()
        (mine / f"{A}-ask.md").write_text("## 持ち主の言葉\n- 「木を作る」\n", encoding="utf-8")
        (theirs / f"{B}-ask.md").write_text("タスク: ブランチを直す\n", encoding="utf-8")
        summary = mine / "f-summary.md"
        summary.write_text(f"## 結論\n完了した\n\n## 未解決の質問\n- C を決める。担当者: 段取り（タスク番号 {C}）\n", encoding="utf-8")
        # 古い形の行（cause と holders のフィールドが無い）。mine の窓口が theirs の調べに A を依頼し、調べが A を受けたまま B を出し、B の結果報告の
        # 未解決の質問が C を指す。mine のログの行は theirs の受信箱のファイルを指さないので、theirs は A の宛先の場所から引く
        self.write(self.mine, [ask(A, 1, frm={"name": "desk", "place": str(root / "mine")},
                                   to={"company": "theirs", "name": "調べ", "path": str(root / "theirs" / "dept")})
                               | {"file": str(mine / f"{A}-ask.md")},
                               {"id": AskId("g"), "kind": "deliver", "ask": A, "at": 5, "status": "sent", "file": str(mine / "g.md")}])
        self.write(self.theirs, [ask(B, 2, frm={"name": "調べ", "place": str(root / "theirs" / "dept")},
                                     to={"company": "theirs", "name": "作業", "path": "/w"}) | {"file": str(theirs / f"{B}-ask.md")},
                                 {"id": AskId("f"), "kind": "deliver", "ask": B, "at": 3, "status": "sent", "file": str(summary)},
                                 ask(C, 4, "queued", frm={"name": "x", "place": "/x"})])
        self.queued_c = theirs / "queue" / "k" / f"{C}.json"   # C は本当に順番待ちに在る
        self.queued_c.parent.mkdir(parents=True)
        self.queued_c.write_text(json.dumps({"id": C}), encoding="utf-8")
        self.root = root
        def common_dir(cwd: str) -> str | None:
            for name in ("mine", "theirs"):
                if cwd == str(root / name) or cwd.startswith(str(root / name) + os.sep):
                    return str(root / name / ".git")
            return None
        self.ports = TodoPorts(git=CommonDirs(common_dir))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, inbox: InboxDir, rows: list[LogRow]) -> None:
        for r in rows:
            deliver.log(inbox, r)

    def run_todo(self, **kw: str | bool | None) -> tuple[int, str]:
        a = argparse.Namespace(**{"todo": "", "all": False, "json": False, "html": None, "state": None, "to": None, **kw})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = todo.todo(a, self.ports, str(pathlib.Path(self.tmp.name, "mine")))
        return rc, buf.getvalue()

    def test_reads_the_other_company_ledger_through_the_rows(self) -> None:
        found, rows = todo.inboxes_from([self.mine], self.ports.git.common_dir)
        self.assertEqual(found, [self.mine, self.theirs])
        self.assertEqual(len([r for r in rows if r.get("kind") == "ask"]), 3)

    def test_prints_the_open_tree_and_json(self) -> None:
        rc, out = self.run_todo()
        self.assertEqual(rc, 0, out)
        lines = [re.sub(r"  \d{8}-\d{6}-[0-9a-f]{6}  .*$", "", x) for x in out.splitlines()[2:]]
        self.assertEqual(lines, ["- [完了] 木を作る", "  - [完了] ブランチを直す", "    → 続き: " + C, "- [順番待ち] （題なし）"])
        rc, out = self.run_todo(json=True)
        got = json.loads(out)
        self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
        self.assertEqual([n["task"]["id"] for n in got["forest"]], [A, C])
        rc, out = self.run_todo(todo="bbbbbb")
        self.assertTrue(out.splitlines()[2].startswith(f"- [完了] ブランチを直す  {B}"), out)
        self.assertEqual(self.run_todo(todo="zzzzzz")[0], 2)

    def test_counts_states_done_ratio_and_the_stalest_open_ask(self) -> None:
        self.ports.time = 4 + 3 * 86400
        rc, out = self.run_todo()
        self.assertEqual(out.splitlines()[0], "件数: 順番待ち 1・進行中 0・回答待ち 0・完了 2・中止 0・失敗 0（全 3 件、完了の割合 67%）"
                                              f"。開いているタスクでいちばん動きの無い物: {C}（3 日前に更新）")
        got = json.loads(self.run_todo(json=True)[1])
        self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
        self.assertEqual((got["summary"]["total"], got["summary"]["done_ratio"], got["summary"]["oldest_open"]["id"], got["summary"]["filter"]),
                         (3, 0.667, C, None))
        # タスク番号を渡せば、そのタスクと子だけを数える（続きは数えない）
        got = json.loads(self.run_todo(todo="bbbbbb", json=True)[1])["summary"]
        self.assertEqual((got["total"], got["counts"]["done"], got["done_ratio"]), (1, 1, 1.0))

    def test_json_lists_the_open_owner_questions_with_their_copies_whatever_the_filter(self) -> None:
        # 外のツールが、作業場の問いが閉じているかを見る口。閉じた問いは出さず、写し（of）は元と同じ group で出す
        owner: HolderRow = {"holder": "持ち主（価値で選ぶ）", "ask": None}
        self.write(self.theirs, [{"id": AskId("q"), "kind": "deliver", "ask": B, "at": 6, "status": "sent", "file": "/q.md",
                                  "from": {"name": "作業", "place": "/w"}, "holders": [owner, owner]},
                                 {"id": AskId("s"), "kind": "settled", "deliver": "q", "n": [1], "at": 8}])
        self.write(self.mine, [{"id": AskId("up"), "kind": "deliver", "ask": A, "at": 7, "status": "sent", "file": "/up.md",
                                "from": {"name": "調べ", "place": "/v"}, "holders": [{**owner, "of": "q#2"}]}])
        want = [{"id": "q#2", "group": "q#2", "ask": B, "at": 6, "place": "/w", "path": "/q.md"},
                {"id": "up#1", "group": "q#2", "ask": A, "at": 7, "place": "/v", "path": "/up.md"}]
        for kw in ({}, {"all": True}, {"to": "nobody"}, {"todo": "bbbbbb"}):
            with self.subTest(**kw):
                got = json.loads(self.run_todo(json=True, **kw)[1])
                self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
                self.assertEqual(got["owner_questions"], want)
        self.write(self.mine, [{"id": AskId("t"), "kind": "settled", "deliver": "up", "n": [1], "at": 9}])   # 写しを閉じれば元も閉じる
        self.assertEqual(json.loads(self.run_todo(json=True)[1])["owner_questions"], [])

    def test_questions_delivered_to_an_inbox_no_row_points_to_are_read_from_the_place(self) -> None:
        # 結果報告の行は依頼元の受信箱にだけ在り、作業場の会社のログにはそこを指す行が無いことがある（属性 company.delivered-to が控える）
        far = self.root / "far" / ".git" / "company" / "inbox"
        far.mkdir(parents=True)
        self.write(InboxDir(str(far)), [{"id": AskId("z"), "kind": "deliver", "ask": None, "at": 9, "status": "sent", "file": "/z.md",
                          "from": {"name": "調べ", "place": "/v"}, "holders": [{"holder": "持ち主（価値で選ぶ）", "ask": None}]}])
        self.assertEqual(json.loads(self.run_todo(json=True)[1])["owner_questions"], [])
        self.ports.own = Attrs.of({deliver.DELIVERED_TO: json.dumps([str(far)])})
        self.assertEqual([q["id"] for q in json.loads(self.run_todo(json=True)[1])["owner_questions"]], ["z#1"])

    def listed_ids(self, **kw: str | bool | None) -> list[str]:
        """絞り込んだ --todo の平らな一覧に並ぶタスク番号。"""
        rc, out = self.run_todo(**kw)
        self.assertEqual(rc, 0, out)
        return re.findall(r"^- \[[^]]+\] .*?  (\d{8}-\d{6}-[0-9a-f]{6})  ", out, re.M)

    def test_filters_by_state_and_destination_into_a_flat_list(self) -> None:
        self.ports.time = 5 + 3600
        self.assertEqual(self.listed_ids(to="調べ"), [C])                    # --state を省けば開いている物だけ
        self.assertEqual(self.listed_ids(to="調べ", all=True), [C, A])       # 更新の古い順
        self.assertEqual(self.listed_ids(to="theirs/作業", all=True), [B])
        self.assertEqual(self.listed_ids(state="完了"), [B, A])
        self.assertEqual(self.listed_ids(state="done,queued"), [B, C, A])
        self.assertEqual(self.listed_ids(to="nobody"), [])
        out = self.run_todo(to="調べ", all=True)[1]
        self.assertIn("件数: 順番待ち 1・進行中 0・回答待ち 0・完了 1・", out)   # 数えは宛先で絞った範囲
        self.assertIn(f"{C}  {timex.when(4)}  宛先 co/調べ  1 時間前", out)
        rc, out = self.run_todo(state="完了,bogus")
        self.assertEqual(rc, 2)
        self.assertIn("知らない状態", out)

    def test_a_filtered_list_in_json_carries_its_filter(self) -> None:
        got = json.loads(self.run_todo(state="queued", to="調べ", json=True)[1])
        self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
        self.assertEqual(([n["task"]["id"] for n in got["forest"]], got["summary"]["filter"]), ([C], {"states": ["queued"], "to": "調べ"}))

    def test_a_filtered_page_shows_each_task_by_its_own_state(self) -> None:
        page = pathlib.Path(self.tmp.name, "f.html")
        self.assertEqual(self.run_todo(state="完了", html=str(page))[0], 0)
        text = page.read_text(encoding="utf-8")
        self.assertIn("絞り込む前の範囲の件数: 順番待ち 1", text)
        self.assertIn(f'class="task s-done closed" id="t-{A}"', text)   # 平らな一覧では、続きが開いていても自分の状態で完了と出す
        self.assertNotIn(f'href="#t-{C}"', text)                         # 一覧に無い続きへは飛ばない
        self.assertIn("ブランチを直す", text)
        self.assertNotIn('class="hide"', text)

    def test_notes_open_asks_with_nothing_behind_them(self) -> None:
        # ログでは開いているのに、順番待ちの件が手で動かされた物（my_notes の 5b3433 など 6 件）と、受けた作業場が結果報告せずに
        # 消えた物（my_notes の 75aeee）。木には今までどおり出し、頭の注記で --withdraw を指す
        gone = str(self.root / "theirs" / "gone")
        self.write(self.mine, [ask(D, 6, to={"company": "theirs", "name": "点検", "path": gone})])
        rc, out = self.run_todo()
        self.assertEqual([x for x in out.splitlines() if x.startswith("!")],
                         [f"! タスク番号 {D} は進行中と出るが、受けた作業場 {gone} がもう無い（--withdraw {D} で閉じる）"])
        self.queued_c.unlink()
        rc, out = self.run_todo()
        self.assertIn(f"! タスク番号 {C} は順番待ちと出るが、どの順番待ちの置き場にも無い（--withdraw {C} で閉じる）", out)

    def test_writes_one_html_page(self) -> None:
        page = pathlib.Path(self.tmp.name, "todo.html")
        rc, out = self.run_todo(html=str(page))
        self.assertEqual(rc, 0, out)
        text = page.read_text(encoding="utf-8")
        self.assertIn("木を作る", text)
        self.assertNotRegex(text, r"<script[^>]+src|<link")

    def test_the_rows_of_this_setup_and_the_notices_the_code_builds_fit_the_row_schema(self) -> None:
        # setUp の行は試験が組んだ物で、ほかの試験の入力が本物のログと同じ形であることを守る。知らせの行（順番待ち・足し・知らせ）は
        # コードの wake.notice が組み、deliver.log が書いた物を読み戻して照合する（--ask・--deliver が書く行は test_deliver の流れが見る）
        notices: tuple[tuple[RowKind, str | None], ...] = ((wake.QUEUED, None), (wake.NOTE, "足し"), (wake.SAY, "知らせ"))
        for kind, text in notices:
            deliver.log(self.theirs, wake.notice("theirs/調べ", kind, wake.Letter(C, str(self.queued_c), text), 7))
        for inbox in (self.mine, self.theirs):
            rows = deliver.records(inbox)
            self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.assertEqual([r["kind"] for r in deliver.records(self.theirs)][-3:], [wake.QUEUED, wake.NOTE, wake.SAY])


if __name__ == "__main__":
    unittest.main()
