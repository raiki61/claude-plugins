"""--deliver の送り・待ちと休みの印・--ask の断りを入口から。"""

from __future__ import annotations

import io
import json
import os
import pathlib
import sys
import typing
import unittest
from unittest import mock

from taskcore.ids import AskId, JobId, SessionId
from deptattrs import Attrs
from .portstubs import swap, swap_start
from .worlds import FlowWorld
import askedwork
import claudex_talk
import prcheck
import rolelaunch
import stops
import endings
import wake_hook
import wake_compact
import deliver_front
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision
from taskcore import ledger
from . import fakegit, scratch
from .deliver_cases import GOOD
from .typed import given, party

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from rounds import Round
    from delivertypes import CompactJudged


class FlowReport(FlowWorld):
    """--deliver の送り方と、待ち・休みの印、--ask の断り方。場の作りは tests/worlds.py の FlowWorld。"""

    def test_deliver_sends_the_summary_to_the_asker_and_marks_it_delivered(self) -> None:
        # 依頼元（窓口の席の会話）に待ち受けが居なくても窓には打たず、依頼元の宛先へログの知らせを置く。窓口は手前の会話なので、
        # 次のターンの終わりに張られる待ち受けが渡す（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 7714db）
        provision.mark(self.src, self.src, {"role": "窓口", "name": "desk", "session": "s-desk"}, self.g)
        summary = self.ask_then_summary(GOOD)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}   # 打つのは部署の会話
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "desk"))
        self.assertIn("結果報告です（タスク番号 ", given(n["text"]))
        self.assertIn("調べ・ブランチ dept/a から）: 【結論】直した。 / 試験は緑。 【決め手】", given(n["text"]))
        self.assertIn("【ブランチ】dept/a", given(n["text"]))   # ブランチは機械が足す
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])
        recs = [r for r in deliver.records(self.inbox) if r["kind"] in ("ask", "deliver") and "status" in r]
        self.assertEqual([r["kind"] for r in recs], ["ask", "deliver"])
        self.assertEqual(recs[1]["status"], "sent")
        self.assertIn("次のターンの終わり", given(recs[1]["detail"]))
        self.assertIn("## 結論\n直した。", pathlib.Path(given(recs[1]["file"])).read_text(encoding="utf-8"))
        # 結果報告の後は Stop フックが差し戻さない
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s-dept")}, Attrs.of(attrs), 0, "/d.py"))

    def test_a_brief_or_summary_not_in_utf8_stops_with_a_reason(self) -> None:
        # Shift_JIS などで書いたファイルは、traceback でなく訳を出して止める
        sjis = pathlib.Path(self.root).parent / "sjis.md"
        sjis.write_bytes("タスク".encode("shift_jis"))
        rc, out = self.main(self.src, "--ask", "調べ", "--brief", str(sjis))
        self.assertEqual(rc, 2, out)
        self.assertIn("止めた: タスクのファイルを読めない", out)
        self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", str(sjis))
        self.assertEqual(rc, 2, out)
        self.assertIn("止めた: 要約のファイルを読めない", out)

    def test_a_second_deliver_to_the_delivered_ask_stops_until_again(self) -> None:
        # 結果報告したタスクへ、--again も --for も無い 2 通目は送らない。前は、ほかのタスクの要約が完了したタスクの結果報告として届いた（タスク番号 b54685）
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        ask = self.g.worktree_attrs(self.place)["ask"]
        (first,) = [r["file"] for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.ports.term.writes.clear()
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"今のタスク（タスク番号 {ask}）はもう結果報告した", out)
        self.assertIn(f"- 送った要約: {first}", out)
        self.assertIn(f"- タスクの本文: {os.path.join(self.inbox, ask + '-ask.md')}", out)
        self.assertEqual(len(self.deliver_notices()), 1)
        rc, out = self.main(self.place, "--deliver", summary, "--again")   # 同じタスクの続き
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.deliver_notices()), 2)
        rc, out = self.main(self.place, "--again")
        self.assertEqual(rc, 2, out)
        self.assertIn("--again は --deliver と一緒にだけ使う", out)
        rc, out = self.main(self.place, "--deliver", summary, "--again", "--for", ask)
        self.assertEqual(rc, 2, out)
        self.assertIn("--again と --for は一緒に使わない", out)

    def test_for_a_delivered_ask_that_another_department_sent_as_a_child_returns_its_continuation(self) -> None:
        # ほかの部署が cause 付きの --ask で回した子のタスクを受けて結果報告し、次のタスクを受けた後でも、--for <その番号> は
        # その結果報告の続きとして同じ依頼元へ返す（子の行はほかの部署が回した物で、この部署の返し先でない。タスク 29c190）
        # 頼む側が受けていて、まだ結果報告していないタスク（子の cause になり、その依頼元が子の行の cause_boss に残る）
        provision.mark(self.src, self.src, {"ask": "p0", "boss": "社長室", "boss-session": "s-boss"}, self.g)
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        first = self.g.worktree_attrs(self.place)["ask"]
        (child,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "ask" and r.get("id") == first]
        self.assertEqual((child["cause"], child["cause_boss"]["name"]), ("p0", "社長室"))   # --for first は、ほかの部署が回した子の行に当たる
        sent = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "別の件")[0], 0)
        second = self.take_queued()["id"]

        rc, out = self.main(self.place, "--deliver", summary, "--for", first)
        self.assertEqual(rc, 0, out)
        row = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r][-1]
        self.assertEqual((row["ask"], party(row["to"])["name"], row.get("for")), (first, party(sent[-1]["to"])["name"], None))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["delivered"]), (second, first))   # 今のタスクは閉じない

    def test_after_a_newer_ask_the_reply_goes_to_the_ask_it_names_not_the_latest_one(self) -> None:
        # 結果報告した後に次のタスクを同じ会話で受けたら、--again はどのタスクの続きか決まらないので送らない。前のタスクの続きは --for <番号> で、
        # その結果報告と同じ依頼元へ返し、今のタスクは閉じない。今のタスクへは --again 無しで返す（前は --again が今のタスクへ黙って送り、
        # 前のタスクの続きが後のタスクを閉じた。2026-12-10 のタスク 957fdb と d245a9。タスク 8d766c）
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        first = self.g.worktree_attrs(self.place)["ask"]
        self.assertEqual(self.main(self.src, "--ask", "調べ", "--text", "別の件")[0], 0)
        self.take_queued()
        provision.mark(self.place, self.src, {"boss": "後の依頼元"}, self.g)   # 属性の依頼元は後のタスクの物に書き替わる
        second = self.g.worktree_attrs(self.place)["ask"]
        self.assertNotEqual(first, second)

        rc, out = self.main(self.place, "--deliver", summary, "--again")
        self.assertEqual(rc, 2, out)
        self.assertIn(f"今受けているタスク（タスク番号 {second}）はまだ結果報告していない", out)
        self.assertIn(f"--for {first}", out)
        self.assertEqual(len(self.reports()), 1)

        rc, out = self.main(self.place, "--deliver", summary, "--for", first)
        self.assertEqual(rc, 0, out)
        row = self.reports()[-1]
        self.assertEqual((row["ask"], party(row["to"])["name"], row.get("for")), (first, "desk", None))
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["ask"], attrs["delivered"]), (second, first))   # 今のタスクは閉じない

        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.reports()[-1]["ask"], second)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], second)

    def head_office_that_delivered(self) -> None:
        """本社に、タスク x-1 を結果報告し終えた部署「段取り」が居る形（ここの --wait は、待つタスクが無いので断られる）。"""
        provision.mark(self.src, self.src, {"role": "段取り", "name": "段取り", "session": "s-desk", "ask": "x-1", "delivered": "x-1"},
                       self.g)

    def test_place_bound_commands_read_the_callers_own_department_from_another_place(self) -> None:
        # 部署の会話がシェルで本社へ移って打っても、本社の部署（段取り）の属性でなく、打った会話の部署のタスクを読む。前は本社の
        # 段取りが回して閉じたタスクを読んで止まり、渡された問いを返せなかった（2026-10-20、my_notes の社長室。タスク番号 7d7f41）
        summary = self.ask_then_summary(GOOD)
        ask = self.g.worktree_attrs(self.place)["ask"]
        self.head_office_that_delivered()
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        out = self.expect(0, self.src, "--wait", "持ち主の答え")
        self.assertIn(f"この会話の部署（調べ）の場所 {self.place} で読む", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["waiting"], ask)
        self.assertNotIn("waiting", self.g.worktree_attrs(self.src))
        self.expect(0, self.src, "--deliver", summary)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], ask)
        self.assertEqual(self.g.worktree_attrs(self.src)["delivered"], "x-1")
        self.assertEqual([r["ask"] for r in self.reports()], [ask])
        self.expect(0, self.src, "--rest")
        self.assertEqual((self.g.worktree_attrs(self.place)[wakenames.REST], self.g.worktree_attrs(self.src).get(wakenames.REST)), ("s-dept", None))

    def test_place_bound_commands_stay_at_the_typed_place_unless_the_caller_has_exactly_one_department(self) -> None:
        self.head_office_that_delivered()
        twin = str(pathlib.Path(self.root) / "twin")
        self.g.add_worktree(twin, "dept/b", "origin/main")
        provision.mark(twin, self.src, {"role": "調べ役", "name": "調べ2", "session": "s-dept"}, self.g)
        for session, why in (("s-dept", "候補の部署が 2 つ在る"), ("s-none", "どの部署の会話でもない")):
            with self.subTest(why=why):
                self.ports.env = {"CLAUDE_CODE_SESSION_ID": session}
                self.assertNotIn("注記: 打った場所", self.expect(2, self.src, "--wait", "持ち主の答え"))

    def test_deliver_brings_the_main_clone_up_to_a_push_that_skipped_land(self) -> None:
        # 部署が --land を通さずに手で push した成果も、結果報告の後に代表の clone のメインブランチへ届く（2026-10-17 の my_notes。部署が
        # git push origin HEAD:master で入れ、代表の clone の master が黙って遅れた。タスク番号 d3f166）
        summary = self.ask_then_summary(GOOD)
        before = self.g.rev(self.src, "refs/heads/main")
        head = self.push_from_the_department({".claude/company.toml": '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n'})
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), before)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), head)
        self.assertIn(f"代表の clone の main をメインブランチ {head[:7]} へ進めた", out)

    def delivered_with_pr_landing(self, more: str = "") -> str:
        """取り込み方 pr の会社の部署が、メインブランチより先の commit を持って結果報告した要約の本文。"""
        self.shape('[land]\nmode = "pr"\n' + more)
        summary = self.ask_then_summary(GOOD)
        fakegit.materialize(self.place, {"a.txt": "a\n"})
        self.g.commit(self.place, {"a.txt": "a\n"}, "部署の作業")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        last = [r for r in deliver.records(self.inbox) if r["kind"] == "deliver" and "status" in r][-1]
        return pathlib.Path(given(last["file"])).read_text(encoding="utf-8")

    def said_by_the_check(self, code: int) -> str:
        """会社の形の pr_check が、渡された先頭とマージ先を出して code で終わる会社の、結果報告の要約の本文。"""
        script = pathlib.Path(scratch()) / "check.py"
        script.write_text("import os, sys\nprint('見た先頭', os.environ['WORKS_PR_HEAD'], 'マージ先', os.environ['WORKS_PR_BASE'])\n"
                          f"sys.exit({code})\n", encoding="utf-8")
        command = " ".join(f'"{pathlib.Path(x).as_posix()}"' for x in (sys.executable, script))
        return self.delivered_with_pr_landing(f"pr_check = {json.dumps(command)}\n")

    def test_a_company_landing_by_pr_gets_what_its_check_said_in_the_summary(self) -> None:
        # 部署の書いた字でなく、機械が会社の形の pr_check を走らせた結果を書く
        said = self.said_by_the_check(0)
        self.assertIn(f"## {prcheck.ITEM}\n通った", said)
        self.assertIn(f"見た先頭 {self.g.rev(self.place, 'HEAD')} マージ先 origin/main", said)

    def test_a_check_that_fails_is_written_and_does_not_stop_the_delivery(self) -> None:
        said = self.said_by_the_check(3)
        self.assertIn(f"## {prcheck.ITEM}\n通らなかった（終わりの値 3）", said)

    def test_rules_it_cannot_read_are_told_apart_from_no_check(self) -> None:
        self.assertIn(f"## {prcheck.ITEM}\n確かめていない", self.delivered_with_pr_landing('pr_chek = "見る"\n'))

    def test_a_company_without_a_check_gets_no_item(self) -> None:
        self.assertNotIn(f"## {prcheck.ITEM}", self.delivered_with_pr_landing())

    def test_deliver_leaves_the_main_clone_of_a_company_without_land_alone(self) -> None:
        summary = self.ask_then_summary(GOOD)
        before = self.g.rev(self.src, "refs/heads/main")
        self.push_from_the_department({"a.txt": "a\n"})
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.rev(self.src, "refs/heads/main"), before)   # --land を使わない会社の代表の clone は動かさない
        self.assertNotIn("代表の clone", out)

    def test_wait_marks_the_ask_until_a_prompt_or_the_delivery(self) -> None:
        # 人の答えを待つ部署（持ち主が答えるのは数時間後もありうる）が、ターンの終わりごとに結果報告を促されない
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--wait", "")[0], 2)   # 何を待つかが要る
        rc, out = self.main(self.place, "--wait", "持ち主の答え（どちらの案にするか）")
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["waiting"], attrs["waiting-why"]), (attrs["ask"], "持ち主の答え（どちらの案にするか）"))
        self.assertIsNone(deliver.stop_verdict({"session_id": SessionId("s-dept")}, Attrs.of(attrs), 0, "/d.py"))
        # 人が打つと外れ、また促す（ほかの会話の文では外さない）
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s-other")})
        self.assertIn("waiting", self.g.worktree_attrs(self.place))
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s-dept")})
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn("waiting", attrs)
        # 回答待ちと外れたことはログにも残り、ログの射影がそのタスクを回答待ち→動いているに読む（同じ受信箱には 1 行ずつ）
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") in ("waiting", "resumed")]
        self.assertEqual([(r["kind"], r["id"]) for r in rows], [("waiting", attrs["ask"]), ("resumed", attrs["ask"])])
        self.assertEqual(rows[0]["why"], "持ち主の答え（どちらの案にするか）")
        self.assertEqual(ledger.build(ledger.merge(deliver.records(self.inbox)))["tasks"][AskId(attrs["ask"])]["state"], "working")
        self.assertIn("ask ", given(deliver.stop_verdict({"session_id": SessionId("s-dept")}, Attrs.of(attrs), 0, "/d.py")))
        # 結果報告でも外れる
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 0)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        self.assertNotIn("waiting", self.g.worktree_attrs(self.place))
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 2)   # 結果報告した後は待つタスクが無い
        self.assertEqual(self.main(self.src, "--wait", "持ち主の答え")[0], 2)     # 部署でない所

    def test_a_keepalive_turn_keeps_the_wait_mark(self) -> None:
        # 待ちの間の keepalive（Stop フックの asyncRewake）で始まるターンも UserPromptSubmit を通る。その文は人の答えでないので、
        # 回答待ちの印を外さず、ログに resumed も足さない（my_notes の ABCD で、keepalive に waiting と返すたびに印が外れ、
        # 止まる前のフックが結果報告を促した。タスク 5e3da4）
        self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--wait", "持ち主の答え")[0], 0)
        wrapped = ("<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\n"
                   "Stop hook blocking error from command \"Stop\": ")
        for text in (rolelaunch.KEEPALIVE_TEXT, wake_compact.CONSULT_TEXT):
            for prompt in (text, wrapped + text + "\n</system-reminder>"):
                wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s-dept"), "prompt": prompt})
                self.assertIn("waiting", self.g.worktree_attrs(self.place), prompt)
        self.assertNotIn("resumed", [r.get("kind") for r in deliver.records(self.inbox)])
        # 人の文では今までどおり外れる
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": SessionId("s-dept"), "prompt": "A にします"})
        self.assertNotIn("waiting", self.g.worktree_attrs(self.place))

    def test_rest_marks_a_break_only_after_the_ask_is_delivered(self) -> None:
        # 会話を引き継ぐ部署と窓口が、空にしてよい区切りを自分で印す（空にするのはターンの終わりの待ち受け）
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 2, out)   # 結果報告していないタスクが在る
        self.assertIn("結果報告していないタスク", out)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s-dept")
        self.assertEqual(self.main(self.src, "--rest")[0], 2)   # 部署でも窓口でもない所

    def test_rest_marks_a_break_before_delivery_when_a_move_waits_for_one(self) -> None:
        # --move がほかのアカウントへ移す印（company.move-to）を付けた会話は、結果報告の前でも区切りを印せる（タスク番号 f39d00）
        self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"account": "a1", wakenames.MOVE_TO: "a1"}, self.g)
        self.assertEqual(self.main(self.place, "--rest")[0], 2)   # 今のアカウントを名指した印は移さない
        provision.mark(self.place, self.src, {wakenames.MOVE_TO: "a2"}, self.g)
        rc, out = self.main(self.place, "--rest")
        self.assertEqual(rc, 0, out)
        self.assertIn("アカウント a2 へ移して起動し直し", out)
        self.assertIn(os.path.join(self.g.admin_dir(self.place), wakenames.HANDOFF), out)
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.REST], "s-dept")

    def test_compact_marks_a_break_even_before_delivery_and_the_stop_hook_lets_the_turn_end(self) -> None:
        # タスクの途中でも、同じ仕事の前の部分が完了した区切りで compact を印せる（compact するのはターンの終わりの待ち受け）
        self.ask_then_summary(GOOD)
        inbox, place = deliver.inbox_of(given(self.g.common_dir(self.src))), self.g.admin_dir(self.place)
        wakestate.compact_note(inbox, place, SessionId("s-dept"), wakestate.CompactNote(deferred=1, judged=True))   # 待ち受けが費用の判断で付けた印の控え
        self.ports.env = {**self.ports.env, "HOME": scratch()}   # 会話の記録は見つからない（決められないので印を書く）
        rc, out = self.main(self.place, "--compact", "次は  直しを書く")
        self.assertEqual(rc, 0, out)
        self.assertIn("決められなかった（会話の記録が見つからない）", out)
        row = deliver.records(inbox)[-1]
        self.assertEqual((row["kind"], row["status"], row["worth"], row["session"]), ("compact", "marked", None, "s-dept"))
        self.assertFalse(os.path.exists(wakestate.compact_path(inbox, place)))   # 会話が付けた印として扱わせる
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs[wakenames.COMPACT], attrs[wakenames.COMPACT_FOCUS]), ("s-dept", "次は 直しを書く"))
        self.assertIn("/compact 次は 直しを書く", out)
        self.assertEqual(self.main(self.src, "--compact")[0], 2)   # 部署でも窓口でもない所
        # 印したターンの終わりは、結果報告していなくても差し戻さない
        stdout = io.StringIO()
        payload = json.dumps({"session_id": "s-dept", "cwd": self.place})
        self.assertEqual(stops.stop_hook(io.StringIO(payload), stdout, stops.Reads(lambda cwd: Attrs.of(dict(attrs)), lambda: None), scratch()), 0)
        self.assertEqual(stdout.getvalue(), "")
        for other in (None, "s-other", "1"):   # 印が無いか、ほかの会話の物なら差し戻す
            stdout = io.StringIO()
            stops.stop_hook(io.StringIO(payload), stdout, stops.Reads(lambda cwd: Attrs.of({**attrs, wakenames.COMPACT: other}), lambda: None),
                            scratch())
            self.assertEqual(json.loads(stdout.getvalue())["decision"], "block")

    def compact_judged_by(self, judge: Callable[[str | None], CompactJudged], *focus: str) -> str:
        """費用の判断（mark_judge）を judge に替えて、部署で --compact を打つ。出力。"""
        self.ports.env = {**self.ports.env, "HOME": "/h"}
        with swap(wake_compact, "mark_judge", wake_compact.mark_judge)(lambda cwd, attrs, transcript, *rest: judge(transcript)):
            return self.expect(0, self.place, "--compact", *focus)

    def test_compact_does_not_mark_when_it_does_not_pay_yet(self) -> None:
        # 印のコマンドが打った時に費用を判断し、元が取れないなら印を書かずに続けさせる（計画の 4.2。ターンを 1 本足さない）
        self.ask_then_summary(GOOD)
        seen: list[str | None] = []

        def judge(transcript: str | None) -> CompactJudged:
            seen.append(transcript)
            return {"worth": False, "why": "まだ安い", "context": 5000, "reason": "within_buy_cost", "spent": 0.01, "compact_cost": 0.4}
        with swap(claudex_talk, "talk_of", claudex_talk.talk_of)(lambda session, home=None: f"{home}/{session}.jsonl"):
            out = self.compact_judged_by(judge, "次")
        self.assertEqual(seen, ["/h/s-dept.jsonl"])
        self.assertIn("まだ安い", out)   # 判断の訳が届く
        self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        row = deliver.records(self.inbox)[-1]
        self.assertEqual({k: row.get(k) for k in ("kind", "status", "worth", "context", "spent", "compact_cost", "reason")},
                         {"kind": "compact", "status": "declined", "worth": False, "context": 5000, "spent": 0.01,
                          "compact_cost": 0.4, "reason": "within_buy_cost"})

    def test_compact_marks_when_it_pays_and_when_the_judgment_breaks(self) -> None:
        # 判断が落ちても（会社の形が壊れているなど）、決められないときと同じく印を書き、落ちた訳を出す
        self.ask_then_summary(GOOD)
        for judge, said in ((mock.Mock(return_value={"worth": True, "why": "w"}), ""),
                            (mock.Mock(side_effect=ValueError("company.toml が壊れている")), "company.toml が壊れている")):
            with self.subTest(said=said):
                provision.mark(self.place, self.src, {wakenames.COMPACT: None}, self.g)
                self.assertIn(said, self.compact_judged_by(judge))
                self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.COMPACT], "s-dept")
                self.assertEqual(deliver.records(self.inbox)[-1]["status"], "marked")

    def test_deliver_with_a_wrong_front_matter_sends_nothing_and_ends_with_the_redo_line(self) -> None:
        summary = self.ask_then_summary("+++\nopen = []\nnope = 1\n+++\n## 結論\n直した\n## 決め手\nhttps://example.com\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("送らなかった: 要約の頭書き（機械が読むフィールド）か見出しの形が違う", out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])

    def test_deliver_with_missing_items_sends_nothing_and_names_them(self) -> None:
        summary = self.ask_then_summary("結論: 直した\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        for missing in ("決め手", "未解決の質問", "open = []"):   # 足りない項目の名前と、頭書きに書く鍵
            self.assertIn(missing, out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)   # 直しと打ち直しを分けさせる（初見の読み手のゲートが止めない形。タスク番号 8cac6e）
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.deliver_notices(), [])
        attrs = self.g.worktree_attrs(self.place)
        self.assertNotIn("delivered", attrs)
        self.assertIn("ask ", given(deliver.stop_verdict({"session_id": SessionId("s-dept")}, Attrs.of(attrs), 0, "/d.py")))

    def test_a_new_department_on_the_askers_own_branch_stops_and_says_to_go_on_here(self) -> None:
        # 部署はブランチの作業場で起動するので、頼んだ会話の居るブランチには立たない。前はログに訳の無い failed を残した（3d3ccc）
        self.shape('[[roles]]\nname = "作業"\n')
        rc, out = self.main(self.place, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "dept/a")
        self.assertEqual(rc, 2, out)
        self.assertIn("部署を立てずにこの会話で進める", out)
        self.assertEqual(deliver.records(self.inbox), [])

    def test_a_new_department_that_does_not_start_leaves_why_in_the_ledger(self) -> None:
        self.shape('[[roles]]\nname = "作業"\n')

        def not_started(rnd: Round, **kw: object) -> int:
            a = rnd.a
            print(f"部署 {a.task}  {a.branch}  -  no_account（使用率が上限に届かないアカウントが無い）")
            return 0
        with swap_start(not_started):
            rc, out = self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        self.assertEqual(rc, 1, out)
        (rec,) = deliver.records(self.inbox)
        self.assertEqual((rec["status"], rec["detail"]), ("failed", "部署 直し  b/x  -  no_account（使用率が上限に届かないアカウントが無い）"))

    def test_an_ask_typed_from_the_head_office_by_a_department_records_the_departments_place(self) -> None:
        # 部署の会話がシェルで本社へ移って頼んでも、依頼元の場所は部署の場所。前は打った場所を書き、--done がこのタスクを見なかった
        self.shape('[[roles]]\nname = "作業"\n')
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        with swap_start(lambda *a, **kw: 0):
            self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        (rec,) = deliver.records(self.inbox)
        self.assertEqual(party(rec["from"])["place"], self.place)
        self.assertTrue(askedwork.asked_here(rec, Attrs.of(self.g.worktree_attrs(self.place)), self.place))

    def test_model_and_effort_go_to_a_new_department_and_stop_an_ask_to_a_standing_one(self) -> None:
        # 部署だけのモデルと effort（my_notes のタスク bd043e）。新しく立てる部署へは --task の道に渡す。立っている部署へのタスクに付けても
        # 効かないので、黙って捨てずに止め、--move で替える道を言う（順番待ちにもログにも積まない）
        self.shape('[[roles]]\nname = "作業"\n')
        seen = []

        def started(rnd: Round, **kw: object) -> int:
            a = rnd.a
            seen.append((a.task, a.model, a.effort))
            return 0
        with swap_start(started):
            self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x", "--model", "opus",
                      "--effort", "medium")
        self.assertEqual(seen, [("直し", "opus", "medium")])
        before = deliver.records(self.inbox)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--model", "opus")
        self.assertEqual(rc, 2, out)
        self.assertIn("--move 調べ --model opus", out)
        self.assertEqual(deliver.records(self.inbox), before)
        self.assertEqual(wakequeue.queued(self.inbox, self.g.admin_dir(self.place)), [])

    def test_a_department_that_failed_to_launch_keeps_the_reason_from_before_the_summary(self) -> None:
        # launch_failed の訳は要約の行より前の行に在る。要約の行だけを残すと、状態の語しか残らない
        self.shape('[[roles]]\nname = "作業"\n')

        def failed(rnd: Round, **kw: object) -> int:
            a = rnd.a
            print(f"claude が起動しなかった（exit 1）\n部署 {a.task}  {a.branch}  p1  launch_failed\n- ペイン 1（x）")
            return 1
        with swap_start(failed):
            rc, out = self.main(self.src, "--ask", "作業", "--text", "直して", "--task", "直し", "--branch", "b/x")
        self.assertEqual(rc, 1, out)
        (rec,) = deliver.records(self.inbox)
        self.assertEqual(rec["detail"], "claude が起動しなかった（exit 1）；部署 直し  b/x  p1  launch_failed")

    def fresh_world(self, busy_before: bool = False) -> Callable[[], list[str]]:
        """タスクごとに空にする役（fresh）の部署。/clear を打つと会話の id が変わり、タスクを打つと動き出す。"""
        self.shape('[[roles]]\nname = "調べ役"\nlifetime = "always"\ncontext = "new"\n')
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)

        def sent() -> list[str]:
            return [w[2] for w in self.prompts() if w[1] != self.desk]
        self.ports.list_sessions = lambda config_dir, include_done=False: [
            {"sessionId": SessionId("s-desk"), "name": "desk", "cwd": self.src, "kind": "interactive", "status": "idle"},
            {"id": JobId("s"), "sessionId": SessionId("s-new" if "/clear" in sent() else "s-dept"), "name": "調べ", "cwd": self.place,
             "kind": "background", "state": "working",
             "status": "busy" if busy_before or any(x != "/clear" for x in sent()) else "idle"}]
        return sent

    def test_fresh_role_leaves_the_clear_to_the_listener_and_queues_the_ask(self) -> None:
        # タスクごとに空の会話で受ける役（fresh）でも、--ask は窓に /clear もタスクも打たずに順番待ちに積む。空にするのは、渡す前の
        # 部署の待ち受け（wake_handoff.must_clear。順番待ちの件の印 fresh を渡すときに属性へ書く）（タスク番号 9dccfe・d70b23）
        sent = self.fresh_world()
        provision.mark(self.place, self.src, {"ask": "20261016-000000-aaaaaa", "delivered": "20261016-000000-aaaaaa"}, self.g)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sent(), [])
        item = self.take_queued()
        self.assertEqual(item["marks"]["fresh"], "true")
        self.assertEqual(self.g.worktree_attrs(self.place)["fresh"], "true")


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
