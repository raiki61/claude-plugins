"""リマインダー（docs/ledger.md の「リマインダー」）: 立てる・見る時の判じ・--due の知らせ・--todo の表示・閉じる。ログは一時のフォルダの本物。"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import pathlib
import tempfile
import time
import typing
import unittest

from taskcore.ids import AskId, SessionId
from gitcore import GitDir
from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import schemacheck
import autoask
import gitx
import askflow
import asknew
import shaperole
import convos
import deliver_target
import deliver_find
import reminds
import roster
import todo
from nodes import deliver, wake
from ports import chat
from taskcore import blocked, ledger, remind, todoview
from .portstubs import BarePorts, GitStub, swap
from .typed import company as company_of, department, given, noted, skill

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from companytypes import Company, Department, Skill
    from rounds import Round
    from taskcore.viewtypes import LogRow, TaskView
    from wiring import Ports
    from taskcore.wordtypes import AskStatus, TaskState

A = AskId("20261019-000001-aaaaaa")


def ask(i: str, at: float, status: AskStatus = "sent") -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": status, "from": {"name": "段取り", "place": "/desk"},
            "to": {"company": "co", "name": "割り振り", "path": "/co/dept"}, "file": None, "cause": None}


def same_role(company: Company, name: str) -> str:
    """役の名前を今の名前に直す口の偽物（名前を替えていない会社）。"""
    return name


def task_view(state: TaskState, label: str, *, forwarded: bool = False) -> TaskView:
    """ledger.build のタスク 1 件のうち、state・label・forwarded だけを選んで作る。"""
    got: TaskView = {"id": A, "title": None, "state": state, "label": label, "from": None, "created": None, "updated": None, "parent": None,
                     "parent_by": None, "children": [], "follows": [], "reminders": [], "questions": [], "notes": 0,
                     "to": {"company": None, "name": None}, "why": None, "closed": None, "lease": None, "open": False,
                     "progress": "", "file": None}
    if forwarded:
        got["forwarded"] = True
    return got


def no_task(rnd: Round, /, *, extra_attrs: object = None, tail: object = None, refreshed: bool = False) -> int:
    raise AssertionError("部署を立てない")


class Node(unittest.TestCase):
    def test_parse_on_reads_a_date_or_a_date_and_time_in_local_time(self) -> None:
        self.assertEqual(remind.parse_on("2026-10-22"), time.mktime((2026, 10, 22, 0, 0, 0, 0, 0, -1)))
        self.assertEqual(remind.parse_on("2026-10-22T09:30"), time.mktime((2026, 10, 22, 9, 30, 0, 0, 0, -1)))
        self.assertIsNone(remind.parse_on("数日内"))

    def test_it_comes_on_the_day_or_when_an_ask_it_waits_for_closes_whichever_first(self) -> None:
        rows: list[LogRow] = [{"id": AskId("r"), "kind": "remind", "at": 1, "text": "見る", "holder": "co/段取り", "on": 100, "after": [A]}]
        rem = remind.project(rows)[AskId("r")]
        open_ = {A: task_view("working", "進行中")}
        self.assertIsNone(remind.came(rem, open_, 99))
        self.assertIn("見る日", given(remind.came(rem, open_, 100)))
        self.assertEqual(remind.came(rem, {A: task_view("done", "完了", forwarded=True)}, 50), f"タスク番号 {A} が閉じた（回した）")
        rows.append({"id": AskId("r"), "kind": "remind-done", "at": 2})
        self.assertIsNone(remind.came(remind.project(rows)[AskId("r")], open_, 100))   # 閉じた物は来ない

    def test_notice_rows_and_the_catalog(self) -> None:
        rows: list[LogRow] = [{"id": AskId("r"), "kind": "remind", "at": 1, "text": "見る", "holder": "co/段取り", "on": 1, "after": []},
                wake.notice("co/段取り", wake.NOTE, wake.Letter(AskId("r"), None, "知らせ"), 2)]
        self.assertEqual(list(remind.project(rows)), ["r"])
        self.assertEqual(remind.project(rows)[AskId("r")]["reminded"], 2)   # reminded の行の前に落ちても、知らせの行が印になる
        self.assertEqual(ledger.build(rows)["tasks"], {})   # リマインダーはタスクの木に入らない
        for kind in (remind.REMIND, remind.REMINDED, remind.REMIND_DONE):
            self.assertIn(kind, ledger.KINDS)

    def test_a_reminder_held_in_a_delivery_keeps_the_ask_open_until_it_closes(self) -> None:
        # 後でしか起きない事を追う疑問の担当者に、立てたリマインダーを書く（my_notes のタスク 20261020-195701-cbef3b）
        r = AskId("20261020-194429-5a8f86")
        rows: list[LogRow] = [ask(A, 1), {"id": r, "kind": "remind", "at": 2, "text": "測りを頼み直す", "holder": "co/段取り", "on": 9e9, "after": []},
                {"id": AskId("f1"), "kind": "deliver", "ask": A, "at": 3, "status": "sent", "holders": [{"holder": r, "ask": r}]}]
        view = ledger.build(rows, reminders=remind.project(rows))
        t = view["tasks"][A]
        self.assertEqual((t["state"], t["follows"], t["reminders"], t["open"]), ("done", [], [r], True))
        self.assertEqual(list(view["tasks"]), [A])   # タスクの木には入れない
        self.assertEqual(todoview.awaited(view, A), [r])
        (node,) = todoview.select(view)
        self.assertEqual([x["id"] for x in node["reminders"]], [r])
        self.assertIn(f"→ 続き（リマインダー）: {r}  測りを頼み直す", "\n".join(todoview.lines([node])))
        rows.append({"id": r, "kind": "remind-done", "at": 4})
        view = ledger.build(rows, reminders=remind.project(rows))
        self.assertEqual((view["tasks"][A]["open"], todoview.awaited(view, A), todoview.select(view)), (False, [], []))
        self.assertIn("リマインダー、閉じた", "\n".join(todoview.lines(todoview.select(view, everything=True))))


class Flow(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name, "co")
        self.inbox = self.root / ".git" / "company" / "inbox"
        self.box = InboxDir(str(self.inbox))
        self.inbox.mkdir(parents=True)
        self.now = 1000.0
        self.attrs = {"role": "段取り", "name": "段取り", "session": "s1"}
        common = str(self.root / ".git")
        git = GitStub()
        git.common_dir = lambda cwd: common if str(cwd).startswith(str(self.root)) else None
        git.git_dir = lambda cwd: GitDir(common)
        self.ports = BarePorts(git=git)
        self.ports.now = lambda: self.now
        self.ports.attrs = lambda path: Attrs.of(self.attrs)
        self.ports.same_process = lambda pid: False
        for patch in (swap(convos, "inbox_company", convos.inbox_company)(lambda inbox, settings, g=gitx: "co"),
                      swap(chat, "session_of", chat.session_of)(lambda env: SessionId("s1"))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def call(self, fn: Callable[[argparse.Namespace, Ports, str], int], **kw: object) -> tuple[int, str]:
        a = argparse.Namespace(**{"remind": None, "on": None, "after": None, "remind_done": None, "dry_run": False, **kw})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(a, self.ports, str(self.root))
        return rc, buf.getvalue()

    def rows(self) -> list[LogRow]:
        return deliver.records(self.box)

    def test_it_needs_a_day_or_an_ask_to_wait_for(self) -> None:
        rc, out = self.call(reminds.put, remind="次に X が起きたら Y を見る")
        self.assertEqual(rc, 2)
        self.assertIn("見直す日を --on に付ける", out)
        self.assertEqual(self.call(reminds.put, remind="見る", on="来週")[0], 2)
        self.assertEqual(self.rows(), [])

    def test_only_a_named_department_or_desk_holds_one(self) -> None:
        self.attrs = {}
        rc, out = self.call(reminds.put, remind="見る", on="2026-10-22")
        self.assertEqual(rc, 2, out)

    def test_after_takes_a_short_id_and_refuses_a_closed_ask(self) -> None:
        deliver.log(self.box, ask(A, 1))
        rc, out = self.call(reminds.put, remind="結果報告が来たら社長室へ返す", after=["aaaaaa"])
        self.assertEqual(rc, 0, out)
        row = [r for r in self.rows() if r["kind"] == "remind"][0]
        self.assertEqual((row["holder"], row["after"], row["on"]), ("co/段取り", [A], None))
        deliver.log(self.box, {"id": A, "kind": "withdrawn", "at": 2})
        rc, out = self.call(reminds.put, remind="もう一度", after=[A])
        self.assertEqual(rc, 2)
        self.assertIn("もう閉じている", out)

    def test_due_tells_the_holder_once_when_the_ask_closes(self) -> None:
        deliver.log(self.box, ask(A, 1))
        self.call(reminds.put, remind="結果報告が来たら社長室へ返す", after=[A], on="2099-01-01")
        self.assertEqual(reminds.notify(self.box, self.ports.git.common_dir, self.now), [])   # まだ開いている
        deliver.log(self.box, {"id": AskId("f1"), "kind": "deliver", "ask": A, "at": 5, "status": "sent"})
        self.assertEqual(len(reminds.notify(self.box, self.ports.git.common_dir, self.now, dry_run=True)), 1)
        self.assertFalse([r for r in self.rows() if isinstance(r.get("to"), str)])   # 試し打ちは書かない
        got = reminds.notify(self.box, self.ports.git.common_dir, self.now)
        self.assertEqual(len(got), 1, got)
        notices = [r for r in self.rows() if isinstance(r.get("to"), str)]
        self.assertEqual(len(notices), 1)
        self.assertTrue(wake.mine(notices[0], ["co/段取り"]))   # 担当者の待ち受けが拾う知らせ
        self.assertIn("--remind-done", given(notices[0]["text"]))
        self.assertEqual(reminds.notify(self.box, self.ports.git.common_dir, self.now), [])   # 2 度は知らせない
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": self.rows()}, schemacheck.schema("ledger")), [])

    def test_todo_shows_the_due_ones_and_done_closes_them(self) -> None:
        self.call(reminds.put, remind="gh で PR を見る", on="2026-01-01")
        self.call(reminds.put, remind="まだ先", on="2099-01-01")
        early, late = [given(r["id"]) for r in self.rows()]

        def listed(everything: bool, as_json: bool) -> str:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                todo.todo(argparse.Namespace(todo="", all=everything, json=as_json), self.ports, str(self.root))
            return buf.getvalue()

        self.assertNotIn(early, listed(False, False))   # self.now=1000 は 1970 年なので、どれもまだ来ていない
        self.now = time.time()
        text = listed(False, False)
        self.assertIn(early, text)
        self.assertNotIn(late, text)
        got = json.loads(listed(True, True))
        self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
        self.assertEqual([(r["id"], r["due"] is not None) for r in got["reminders"]], [(early, True), (late, False)])
        self.assertEqual([r["id"] for r in json.loads(listed(False, True))["reminders"]], [early])
        rc, out = self.call(reminds.close, remind_done=early[-6:])
        self.assertEqual(rc, 0, out)
        self.assertEqual(reminds.notify(self.box, self.ports.git.common_dir, self.now), [])   # 閉じた物は知らせない
        self.assertNotIn(early, listed(False, False))

    def test_todo_finds_a_reminder_by_its_id_and_a_delivery_may_hold_it_until_it_closes(self) -> None:
        self.call(reminds.put, remind="測りを頼み直す", on="2099-01-01")
        (r,) = [given(x["id"]) for x in self.rows()]
        deliver.log(self.box, ask(A, 1))
        deliver.log(self.box, {"id": AskId("f1"), "kind": "deliver", "ask": A, "at": 5, "status": "sent",
                                      "holders": [{"holder": r, "ask": r}]})

        def shown(i: str, as_json: bool = False, state: str | None = None) -> tuple[int, str]:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = todo.todo(argparse.Namespace(todo=i, all=False, json=as_json, state=state), self.ports, str(self.root))
            return rc, buf.getvalue()

        rc, out = shown(r[-6:])
        self.assertEqual(rc, 0, out)   # 前は「ログに無い」で止めた
        self.assertIn(f"[待ち] 測りを頼み直す  {r}", out)
        self.assertIn(A, out)   # 担当者に書いた結果報告のタスク
        got = json.loads(shown(r, True)[1])
        self.assertEqual(schemacheck.check(got, schemacheck.schema("todo")), [])
        self.assertEqual(([x["id"] for x in got["reminders"]], got["held_by"]), ([r], [A]))
        self.assertIn(r, deliver_find.ledger_asks(Attrs.of(self.attrs), self.ports, str(self.root)))   # 結果報告の担当者に書ける
        self.assertEqual(self.call(reminds.close, remind_done=r)[0], 0)
        self.assertNotIn(r, deliver_find.ledger_asks(Attrs.of(self.attrs), self.ports, str(self.root)))   # 閉じた物は今までどおり止める
        self.assertEqual(shown("ffffff")[0], 2)
        rc, out = shown(r, state="queued")
        self.assertEqual(rc, 2, out)   # 状態の絞り込みはタスクにだけ使える。黙って絞らずに出さない
        self.assertIn("リマインダーで", out)

    def company(self, departments: Iterable[Department] = (), skills: Iterable[Skill] = ()) -> Company:
        return company_of("co", str(self.root), *departments, info_source="origin", skills=skills)

    DUTY = skill("仕組み", role="担当", lifetime="until-idle")   # 頼まれたときに立つ受け持ち

    def desk(self) -> Department:
        return department(str(self.root), "main", attrs={"name": "窓口", "role": "窓口"}, head_office=True)

    def folded_company(self) -> Company:
        """窓口だけが居て、受け持ち DUTY の部署は畳まれている会社。"""
        return self.company([self.desk()], [self.DUTY])

    def held_by_the_duty(self, text: str) -> None:
        """受け持ち DUTY の部署が自分で立て、見直す日の来たリマインダー。"""
        self.attrs = {"role": "担当", "name": "仕組み", "session": "s1"}
        self.call(reminds.put, remind=text, on="2026-01-01")
        self.now = time.time()

    @contextlib.contextmanager
    def asker(self, company: Company, ask: Callable[[argparse.Namespace], asknew.Asked]) -> Iterator[reminds.Reach]:
        """立っていない担当者へ頼む口（reminds.asker）。頼む道（askflow.send）は ask に替える。"""
        with swap(shaperole, "current_role", shaperole.current_role)(lambda settings, g=gitx: same_role), \
                swap(askflow, "send", askflow.send)(lambda a, ports, cwd, task, goal=None: ask(a)):
            yield reminds.asker(company, roster.Survey(None, (), {}, [], [company], "", []),
                                autoask.AutoAsk(argparse.Namespace(dry_run=False, config=None), self.ports, no_task))

    def notified(self, dry_run: bool = False, reach: reminds.Reach | None = None) -> list[str]:
        return reminds.notify(self.box, self.ports.git.common_dir, self.now, dry_run=dry_run, reach=reach)

    # 担当者の部署が畳まれた（until-idle の受け持ちの畳む部署）後は、知らせを拾う待ち受けが無い（タスク d3a7a1）
    def test_a_reminder_is_routed_to_an_ask_only_when_its_holder_is_folded(self) -> None:
        standing = department("/co/w", "work/ask-1", attrs={"name": "仕組み", "role": "担当"})
        kept = department("/co/k", "work/k", attrs={"name": "点検", "role": "担当", "lifecycle": gitx.PERSISTENT})

        def route(holder: str, company: Company) -> tuple[str, str] | None:
            return reminds.route(holder, deliver_target.Book([company], str(self.root), same_role))
        self.assertIsNone(route("co/仕組み", self.company([self.desk(), standing], [self.DUTY])))
        self.assertEqual(given(route("co/仕組み", self.folded_company()))[0], "co/仕組み")
        self.assertEqual(given(route("co/作業：abc123", self.folded_company()))[0], "co")
        self.assertIsNone(route("co/窓口", self.folded_company()))
        self.assertIsNone(route("far/仕組み", self.folded_company()))   # 会社が開いていない
        self.assertEqual(given(route("co/担当", self.company([self.desk(), kept])))[0], "co/点検")   # 役の名前の担当者

    def test_a_reminder_of_a_folded_holder_is_not_asked_without_a_desk(self) -> None:
        # 窓口が無ければ頼まない（結果報告の返り先が無い）
        with self.asker(self.company([], [self.DUTY]), lambda *a: self.fail("頼んだ")) as reach:
            self.assertIsNone(reach(reminds.Call("リマインダー", AskId("x"), "co/仕組み", "", ""), True))

    def test_a_reminder_of_a_folded_holder_goes_once_by_an_ask(self) -> None:
        self.held_by_the_duty("効き目を測る")
        sent: list[argparse.Namespace] = []
        with self.asker(self.folded_company(), lambda ns: noted(sent, ns, asknew.Asked(0, ns.ask_id))) as reach:
            dry = self.notified(dry_run=True, reach=reach)
            self.assertEqual((len(dry), sent), (1, []))
            self.assertIn("頼む", dry[0])
            self.assertIn("頼んだ", self.notified(reach=reach)[0])
            self.assertEqual(self.notified(reach=reach), [])   # 2 度は頼まない
        (ns,) = sent
        self.assertEqual((ns.ask, ns.task, ns.from_boss["boss"], ns.from_boss["boss-inbox"]), ("co/仕組み", None, "窓口", self.box))
        self.assertIn("--remind-done", ns.text)
        self.assertFalse([r for r in self.rows() if isinstance(r.get("to"), str)])   # 知らせの行は書かない
        (row,) = [r for r in self.rows() if r["kind"] == remind.REMINDED]
        self.assertEqual(row["child"], ns.ask_id)
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": self.rows()}, schemacheck.schema("ledger")), [])

    def test_a_late_reply_is_told_once_to_the_asker_and_leaves_the_ask_as_it_was(self) -> None:
        asked: LogRow = {**ask(A, 1), "title": "測る", "file": str(self.inbox / "a.md")}
        deliver.log(self.box, asked)

        def late(inbox: InboxDir = self.box, dry_run: bool = False) -> list[str]:
            return reminds.notify_late(inbox, "co", self.ports.git.common_dir, self.now, dry_run=dry_run)
        self.assertEqual(late(), [])   # 期限の前
        self.now = blocked.REPLY_WITHIN + 1
        before = self.rows()
        self.assertEqual((len(late(dry_run=True)), self.rows()), (1, before))
        self.assertEqual(len(late()), 1)
        self.assertEqual(late(), [])   # 2 度は知らせない
        (notice,) = [r for r in self.rows() if isinstance(r.get("to"), str)]
        self.assertTrue(wake.mine(notice, ["co/段取り"]))   # 依頼元の待ち受けが拾う
        self.assertIn(A, given(notice["text"]))
        task = ledger.build(self.rows())["tasks"][A]
        self.assertEqual((task["state"], task["updated"], task["notes"]), ("working", 1, 0))   # 知らせは、タスクの動きに数えない
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": self.rows()}, schemacheck.schema("ledger")), [])

    def test_a_late_reply_is_told_only_from_the_company_of_its_asker(self) -> None:
        # 同じタスクの行は、受けた会社のログにも在る。頼み直した行では、打った側（from）は受けた会社に居て、依頼元（boss）は変わらない
        far = InboxDir(str(pathlib.Path(self.tmp.name, "far", ".git", "company", "inbox")))
        pathlib.Path(far).mkdir(parents=True)
        for box in (self.box, far):
            deliver.log(box, {**ask(A, 1), "boss": {"name": "段取り", "inbox": self.box}, "file": str(pathlib.Path(far, "a.md"))})
        self.now = blocked.REPLY_WITHIN + 1
        self.assertEqual(reminds.notify_late(far, "far", self.ports.git.common_dir, self.now), [])
        self.assertEqual(len(reminds.notify_late(self.box, "co", self.ports.git.common_dir, self.now)), 1)

    def test_a_late_reply_of_a_folded_asker_goes_to_the_default_holder(self) -> None:
        deliver.log(self.box, {**ask(A, 1), "from": {"name": "仕組み", "place": "/folded"}, "file": str(self.inbox / "a.md")})
        self.now = blocked.REPLY_WITHIN + 1
        sent: list[argparse.Namespace] = []
        with self.asker(self.folded_company(), lambda ns: noted(sent, ns, asknew.Asked(0, ns.ask_id))) as reach:
            for _ in range(2):
                reminds.notify_late(self.box, "co", self.ports.git.common_dir, self.now, reach=reach)
        (ns,) = sent   # 1 度だけ
        self.assertEqual((ns.ask, ns.from_boss["boss"]), ("co/仕組み", "窓口"))
        self.assertIn(A, ns.text)

    def test_a_refused_ask_is_asked_again_on_the_next_due(self) -> None:
        # タスクが通らなければ reminded を書かず、次の --due で頼み直す（知らせに落とすと、立っていない担当者宛てで誰にも届かない）
        self.held_by_the_duty("見る")
        calls: list[argparse.Namespace] = []

        def ask(ns: argparse.Namespace) -> asknew.Asked:
            calls.append(ns)
            return asknew.Asked(1, ns.ask_id if len(calls) == 2 else None)   # 2 度目: 部署に届いたが、立てる道が 0 以外を返した
        with self.asker(self.folded_company(), ask) as reach:
            self.assertIn("頼めなかった", self.notified(reach=reach)[0])
            self.assertFalse([r for r in self.rows() if r["kind"] == remind.REMINDED or isinstance(r.get("to"), str)])
            self.assertIn("頼んだ", self.notified(reach=reach)[0])
        self.assertEqual(len([r for r in self.rows() if r["kind"] == remind.REMINDED]), 1)

    def test_a_reminder_whose_holder_stands_goes_by_the_note(self) -> None:
        self.call(reminds.put, remind="見る", on="2026-01-01")
        self.now = time.time()
        got = reminds.notify(self.box, self.ports.git.common_dir, self.now, reach=lambda call, dry_run: None)
        self.assertIn("知らせた", got[0])
        self.assertEqual(len([r for r in self.rows() if isinstance(r.get("to"), str)]), 1)

if __name__ == "__main__":
    unittest.main()
