"""役の結果報告の検査と、依頼元の無い --deliver を入口から。"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import unittest
from unittest import mock

from taskcore.ids import AskId
from taskcore.logs import InboxDir
from .role_cases import SHAPE
from .worlds import FlowWorld, summary_file
import deliver_close
import inboxio
import installed
import deliver_front
import wakenames
from nodes import deliver, provision
from .deliver_cases import GOOD, ONE_OPEN
from .typed import given, party


class FlowCheck(FlowWorld):
    """役の結果報告の検査（項目・検査の script・未解決の質問の担当者）と、依頼元がいない場合の --deliver。場の作りは tests/worlds.py の FlowWorld。"""

    def test_deliver_items_follow_the_role_in_the_company_shape(self) -> None:
        # 役の起動方法のフィールド（instructions・model・settings）と結果報告の項目（deliver）を同じ [[roles]] の項目に書く
        self.shape(SHAPE)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.assertIn("結論・差分・試験 の項目で", deliver.queued_text(self.take_queued(), installed.RUN, lambda items: ""))
        self.ports.term.writes.clear()
        summary = pathlib.Path(self.root).parent / "summary.md"
        summary.write_text("結論: 直した\n差分: 1 行\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))
        self.assertEqual(rc, 2, out)
        self.assertIn("送らなかった: 要約に足りない項目がある: 試験（無いか空）", out)
        self.assertNotIn("決め手", out.splitlines()[0])
        summary.write_text("結論: 直した\n差分: 1 行\n試験: 緑\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))
        self.assertEqual(rc, 0, out)
        self.assertIn("【試験】緑", given(self.deliver_notices()[0]["text"]))

    def gate(self) -> pathlib.Path:
        """要約が reference/ を挙げていなければ 1 で終わる検査の台本を、役の結果報告の検査（deliver_check）に置く。台本が受け取った入力と
        走った場所（cwd）を書き残すファイル。何を確かめるかは会社の側の台本の仕事で、dispatch は走らせて終わりの値を見るだけ。"""
        script, got = (pathlib.Path(self.root).parent / name for name in ("gate.py", "gate.json"))
        script.write_text("import json, os, sys\n"
                          "p = json.load(sys.stdin)\n"
                          f"open({str(got)!r}, 'w', encoding='utf-8').write(json.dumps({{**p, 'cwd': os.getcwd()}}))\n"
                          "if 'reference/' not in p['summary']:\n"
                          "    print('reference/ に無い URL: https://example.com/spec')\n"
                          "    sys.exit(1)\n", encoding="utf-8")
        command = " ".join(f'"{pathlib.Path(x).as_posix()}"' for x in (sys.executable, script))
        self.shape(f'[[roles]]\nname = "調べ役"\ndeliver_check = {json.dumps(command)}\n')
        return got

    def test_deliver_check_of_the_role_stops_the_delivery_until_it_passes(self) -> None:
        self.gate()
        summary = self.ask_then_summary(GOOD)
        self.expect(2, self.place, "--deliver", summary, "--dry-run")   # --dry-run でも検査する（送る前に通るかを見られる）
        out = self.expect(2, self.place, "--deliver", summary)
        self.assertIn("送らなかった: 結果報告の検査が通らなかった（終了の値 1）", out)
        self.assertIn("  reference/ に無い URL: https://example.com/spec", out)
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))
        summary_file(self.root, GOOD.replace("open = []", '[[open]]\nquestion = "写しは reference/spec.md"'))
        out = self.expect(0, self.place, "--deliver", summary)
        self.assertIn("結果報告の検査が通った", out)
        self.assertEqual(len(self.deliver_notices()), 1)

    def test_deliver_check_of_the_role_reads_the_summary_and_its_facts_at_the_department_place(self) -> None:
        got = self.gate()
        self.main(self.place, "--deliver", self.ask_then_summary(GOOD))
        payload = json.loads(got.read_text(encoding="utf-8"))
        self.assertEqual((payload["role"], payload["ask"], payload["branch"]),
                         ("調べ役", self.g.worktree_attrs(self.place)["ask"], "dept/a"))
        self.assertEqual(os.path.realpath(payload["cwd"]), os.path.realpath(self.place))   # 部署の作業場のルートで走る
        self.assertEqual(payload["place"], payload["cwd"])
        self.assertIn("決め手", payload["items"])
        self.assertTrue(payload["summary"].startswith("## 結論\n直した。"))
        # 会社の側の台本は版を表示に使う（3c9a61）。版の番号は無く、置き場の外（この試験）では None（docs/adr/0078）
        self.assertEqual(payload["version"], installed.plugin_version())

    def test_a_role_that_lists_the_review_item_needs_the_review_in_the_front_matter(self) -> None:
        # 役の deliver に「見直し」を書いた会社だけ、main に入れる前の見直しを結果報告で確かめる（タスク 5c841f）
        self.shape('[[roles]]\nname = "調べ役"\ndeliver = ["結論", "決め手", "見直し", "未解決の質問", "ブランチ"]\n')
        summary = self.ask_then_summary(GOOD)
        out = self.expect(2, self.place, "--deliver", summary)
        self.assertIn("見直し（頭書きの [review] が無い", out)
        self.assertIn("[review]", out)   # 書き方の例
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        # 本文の見出しで書いた物は送らない（頭書きに移させる）
        summary_file(self.root, GOOD + "\n## 見直し\ninspector が見た\n")
        self.assertIn(deliver_front.REVIEW_IN_BODY, self.expect(2, self.place, "--deliver", summary))
        summary_file(self.root, GOOD.replace("open = []", 'open = []\n[review]\nby = "none"'))
        self.assertIn("why が無いか空", self.expect(2, self.place, "--deliver", summary))
        self.assertEqual(self.deliver_notices(), [])
        summary_file(self.root, GOOD.replace("open = []", 'open = []\n[review]\nby = "inspector"\nverdict = "pass"'))
        self.expect(0, self.place, "--deliver", summary)
        (row,) = self.reports()
        self.assertEqual(row["review"], {"by": "inspector", "verdict": "pass"})   # ログの行にも構造で残す（後で数えられる）
        text = pathlib.Path(given(row["file"])).read_text(encoding="utf-8")
        self.assertIn("## 見直し\nconvergence-loops の inspector: 通った（pass）", text)

    def test_a_role_without_the_review_item_keeps_a_review_heading_as_a_free_section(self) -> None:
        # 「見直し」を求めない役（既定の項目）は、見出しの「見直し」を決まった項目の外のセクションとしてそのまま送る
        self.shape('[[roles]]\nname = "調べ役"\n')
        summary = self.ask_then_summary(GOOD + "\n## 見直し\n読み返した\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and "status" in r]
        self.assertIsNone(row["review"])
        self.assertIn("## 見直し\n読み返した", pathlib.Path(given(row["file"])).read_text(encoding="utf-8"))

    def test_an_unknown_key_of_the_role_stops_deliver_and_ask(self) -> None:
        # 見本は my_notes の今の会社の形の骨組み。役「担当」の deliver_check を書き間違えると、ゲートが黙って外れる代わりに止まる（de978e）
        good = (pathlib.Path(__file__).parent / "samples" / "company-my_notes.toml").read_text(encoding="utf-8")
        self.shape(good)
        provision.mark(self.place, self.src, {"role": "担当"}, self.g)
        summary = self.ask_then_summary(GOOD)
        self.shape(good.replace("deliver_check =", "deliver_chek =", 1))
        # 見本の会社の形には desk_role が在るので、上の --ask で本社の会話が窓口に名付く（autodesk.auto_desk）。結果報告は部署の会話から打つ
        # （窓口の会話が打つと、own_place が窓口の場所で読む）
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("roles[0]（担当）", out)   # どの役の項目か
        self.assertIn("deliver_chek", out)       # 読まない鍵の名前
        self.assertEqual(out.rstrip().splitlines()[-1], deliver_front.REDO)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.deliver_notices(), [])
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-desk"}
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "もう 1 つ", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("deliver_chek", out)
        self.shape(good)
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept"}
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("deliver_chek", out)
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual(attrs["delivered"], attrs["ask"])

    def test_a_check_script_missing_in_the_workplace_says_to_rebase(self) -> None:
        # 会社の形はメインブランチから読むが、検査は作業場で走る。台本の入る前のメインブランチから切ったブランチでは台本が無いので、リベースするよう言う
        self.shape(f'[[roles]]\nname = "調べ役"\ndeliver_check = {json.dumps(f'"{pathlib.Path(sys.executable).as_posix()}" tools/check.py')}\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("検査の台本 tools/check.py がこの作業場に無い", out)
        self.assertIn("git rebase origin/main", out)
        self.assertEqual(self.prompts(), [])

    def test_roles_written_by_name_are_not_read_and_say_to_move_them(self) -> None:
        self.shape('[roles."調べ役"]\ndeliver = ["結論", "差分", "試験"]\n')
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)   # 既定の項目で確かめる（黙って無視せず、注記を出す）
        self.assertIn('[roles."役"] の形で書いている（調べ役）', out)
        self.assertIn("[[roles]] の項目", out)

    def test_deliver_with_holders_stops_an_open_item_without_a_holder(self) -> None:
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        summary = self.ask_then_summary(GOOD.replace("+++\nopen = []\n+++", ONE_OPEN))
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn("担当者（holder）が無い: 測り直す", out)
        self.assertIn("[[open]]", out)   # 書き方の例を返す
        self.assertEqual(self.prompts(), [])
        with_holder = GOOD.replace("open = []", '[[open]]\nquestion = "測り直す"\nholder = "割り振り"')
        pathlib.Path(summary).write_text(with_holder, encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # 部署の名前は --todo が追えない（タスク番号 b6778d）
        self.assertIn("「割り振り」は タスク番号・owner:choose・owner:confirm", out)
        pathlib.Path(summary).write_text(with_holder.replace("割り振り", "20261018-120448-b6778d"), encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # タスク番号の形でも、ログに無いタスクは --todo が追えない
        self.assertIn("担当者の番号 20261018-120448-b6778d は、たどった受信箱のログのどれにも無いか", out)
        self.assertEqual(self.prompts(), [])
        (asked,) = [given(r["id"]) for r in deliver.records(self.inbox) if r.get("kind") == "ask"]
        pathlib.Path(summary).write_text(with_holder.replace("割り振り", asked), encoding="utf-8")
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)

    def test_deliver_with_holders_finds_an_ask_in_another_companys_ledger(self) -> None:
        # ログの行が指すほかの会社の受信箱も --todo と同じくたどる（ほかの会社の中で回されたタスクも担当者に書ける）
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        other = pathlib.Path(self.root) / "other"
        self.other_clone(str(other))
        theirs = InboxDir(os.path.join(str(other), ".git", "company", "inbox"))
        os.makedirs(theirs)
        deliver.log(theirs, {"id": AskId("20261018-224301-4e6a26"), "kind": "ask", "at": 2, "status": "sent", "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": AskId("20261018-224300-aaaaaa"), "kind": "ask", "at": 1, "status": "sent",
                                 "to": {"name": "x", "path": str(other)}})
        summary = self.ask_then_summary(GOOD.replace("open = []", '[[open]]\nquestion = "測り直す"\nholder = "20261018-224301-4e6a26"'))
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)

    def test_deliver_with_holders_stops_an_ask_in_an_unreached_ledger_or_that_failed(self) -> None:
        # 行が指さない会社のログはたどらない。届かなかったタスク（failed）は --todo が閉じた物と見て追わない
        self.shape('[[roles]]\nname = "調べ役"\nholders = true\n')
        other = pathlib.Path(self.root) / "other"
        self.other_clone(str(other))
        theirs = InboxDir(os.path.join(str(other), ".git", "company", "inbox"))
        os.makedirs(theirs)
        deliver.log(theirs, {"id": AskId("20261018-224301-4e6a26"), "kind": "ask", "at": 2, "status": "sent", "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": AskId("20261018-224300-bbbbbb"), "kind": "ask", "at": 1, "status": "failed", "to": {"name": "x"}})
        for holder in ("20261018-224301-4e6a26", "20261018-224300-bbbbbb"):
            summary = self.ask_then_summary(GOOD.replace("open = []", f'[[open]]\nquestion = "測り直す"\nholder = "{holder}"'))
            rc, out = self.main(self.place, "--deliver", summary)
            self.assertEqual(rc, 2, out)
            self.assertIn(f"担当者の番号 {holder} は", out)
            self.assertEqual(self.prompts(), [])

    def test_a_childs_open_owner_question_must_be_pointed_at_or_settled_before_delivering(self) -> None:
        # 下のタスクの持ち主の問いを指さずに写して上へ返すと、写しを閉じても元が回答待ちに残った（example-app の窓口の結果報告 93beed。タスク 327e3d）
        summary = self.ask_then_summary(GOOD)
        mine = self.g.worktree_attrs(self.place)["ask"]
        child, theirs = AskId("20261205-221356-039cdf"), AskId("20261205-221630-738b1a")
        deliver.log(self.inbox, {"id": child, "kind": "ask", "at": 1, "status": "sent", "cause": AskId(mine), "to": {"name": "x"}})
        deliver.log(self.inbox, {"id": theirs, "kind": "deliver", "ask": child, "at": 2, "from": {"name": "x"}, "file": None,
                                 "holders": [{"holder": deliver.OWNER_KEYS["owner:choose"], "ask": None}]})
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"結果報告 {theirs} の持ち主の問い #1 が閉じていない", out)
        self.assertIn(f'of = "{theirs}#1"', out)
        self.assertEqual(self.prompts(), [])
        pathlib.Path(summary).write_text(GOOD.replace("open = []", '[[open]]\nquestion = "A か B か"\nholder = "owner:choose"\nof = "738b1a#2"'),
                                         encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 2, out)   # 元に無い番号は引けない
        self.assertIn("#2 が無い", out)
        pathlib.Path(summary).write_text(GOOD.replace("open = []", '[[open]]\nquestion = "A か B か"\nholder = "owner:choose"\nof = "738b1a"'),
                                         encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        (row,) = [r for r in deliver.records(self.inbox) if r.get("kind") == "deliver" and r.get("ask") == mine]
        self.assertEqual(row["holders"], [{"holder": deliver.OWNER_KEYS["owner:choose"], "ask": None, "of": f"{theirs}#1", "severity": "P2"}])
        self.assertIn(f"（元の問い: {theirs}#1）", pathlib.Path(given(row["file"])).read_text(encoding="utf-8"))

    def test_deliver_stops_free_text_open_questions_and_text_before_the_first_heading(self) -> None:
        for text, said in ((GOOD + "\n## 未解決の質問\nなし\n", "頭書きの [[open]] に 1 件ずつ書く"),
                           (GOOD.replace("+++\n## 結論", "+++\n前置き\n## 結論"), "最初の見出しの前に字がある"),
                           (GOOD.replace("open = []", "open = []\nnote = 1"), "知らないフィールド「note」"),
                           (GOOD.replace("+++\nopen = []\n+++\n", ""), "未解決の質問（頭書きの open が無い")):
            summary = self.ask_then_summary(text)
            rc, out = self.main(self.place, "--deliver", summary)
            self.assertEqual(rc, 2, out)
            self.assertIn(said, out)
            self.assertEqual(self.prompts(), [])

    def test_sections_outside_the_required_items_are_delivered(self) -> None:
        # 決まった項目の外の見出しを、知らせずに落として送っていた（タスク番号 6a65a9）
        summary = self.ask_then_summary(GOOD + "\n## 参考になりうる点\n- 1 つ目\n")
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        got = pathlib.Path(out.split("- 要約: ")[1].strip()).read_text(encoding="utf-8")
        self.assertIn("## 参考になりうる点\n- 1 つ目", got)
        self.assertIn("## 未解決の質問\nなし", got)

    def test_an_ask_to_a_role_with_ask_holders_is_checked_when_it_has_open_items(self) -> None:
        self.shape('[[roles]]\nname = "調べ役"\nask_holders = true\n')
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n[[open]]\nquestion = "担当者の無い疑問"\n+++\n問いです',
                            "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の ask_holders の検査", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n+++\n## 未解決の質問\n- 文で書いた疑問', "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("頭書きの [[open]] に 1 件ずつ書く", out)
        # 題の無い 2 行以上のタスクは止まり、書き方が返る（題を本文の行から拾わない。タスク番号 c705d1）
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "## 困りごと\n本文", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("title = ", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "未解決の質問のセクションの無いタスク", "--dry-run")
        self.assertEqual(rc, 0, out)

    def test_a_refused_ask_repeats_the_reason_after_the_format(self) -> None:
        # 断りの理由が書き方の例の前にしか無く、出力を tail で切ると理由が落ち、本文を「x」に縮めて送られた（タスク番号 20261126-083236-dbc8b7）
        self.shape('[[roles]]\nname = "調べ役"\nask_holders = true\n')
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "## 困りごと\n本文", "--dry-run")
        self.assertEqual(rc, 2, out)
        last = out.strip().splitlines()[-1]
        self.assertIn("止めた理由（上の再掲）: タスクの本文の頭書き", last)
        self.assertIn("題が無い", last)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "問い"\n[[open]]\nquestion = "担当者の無い疑問"\n+++\n問いです',
                            "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("役の ask_holders の検査", out.strip().splitlines()[-1])

    def test_an_ask_runs_the_check_of_the_receiving_role_at_the_receiving_company(self) -> None:
        # 受ける会社の決まりで、ほかの会社から届くタスクも止める（242baa）。ゲートは受ける会社の代表の clone で走り、本文を JSON で受ける
        script = pathlib.Path(self.src, "gate.py")
        # 問いだけを受ける役のゲートは、文の語でなく頭書きの type（JSON の type。省けば task）で見分けられる（タスク番号 5e6029）
        script.write_text("import json,sys,os\nd=json.load(sys.stdin)\nopen('seen.txt','w').write(os.getcwd())\n"
                          "sys.exit(1 if d['type'] != 'question' or 'version' not in d else 0)\n", encoding="utf-8")
        self.shape(f'[[roles]]\nname = "調べ役"\nask_check = {json.dumps(pathlib.Path(sys.executable).as_posix() + " gate.py")}\n')
        self.g.push(self.src, self.g.commit(self.src, {"gate.py": script.read_text(encoding="utf-8")}, "gate"), "main")
        self.g.fetch(self.src, "main")
        script.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")   # 作業ツリーの物でなく、origin の既定のブランチの物が走る
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "Question: which one?", "--dry-run")
        self.assertEqual(rc, 2, out)
        self.assertIn("のゲート（役「調べ役」の ask_check", out)
        rc, out = self.main(self.src, "--ask", "調べ", "--text", '+++\ntitle = "Which one?"\ntype = "question"\n+++\nA or B', "--dry-run")
        self.assertEqual(rc, 0, out)

    def test_deliver_outside_a_department_stops(self) -> None:
        summary = pathlib.Path(self.root).parent / "s.md"
        summary.write_text(GOOD, encoding="utf-8")
        rc, out = self.main(self.src, "--deliver", str(summary))
        self.assertEqual(rc, 2, out)
        self.assertIn("部署でない", out)

    def test_deliver_without_the_asker_window_posts_a_notice_and_closes_the_ask(self) -> None:
        # 依頼元の会話が終わって窓が無い: 待っても窓は開かず、部署の順番待ちが止まる（2026-10-17 の点検）。依頼元の名前に宛てた
        # 知らせをログに置いて結果報告済みにする（依頼元の名前の待ち受けが後で張られれば、その知らせで起きる）
        summary = self.ask_then_summary(GOOD)
        self.ports.term._panes = [p for p in self.ports.term._panes if p["pane_id"] != self.desk]
        listed = self.ports.list_sessions
        self.ports.list_sessions = lambda config_dir, include_done=False: [s for s in listed(config_dir, include_done) if s.get("sessionId") != "s-desk"]
        before = len(self.prompts())
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertIn("見つからない", out)
        notice, record = deliver.records(self.inbox)[-2:]   # 打ち直しの分
        self.assertEqual((record["status"], record["kind"]), (deliver_close.POSTED, "deliver"))
        self.assertTrue(pathlib.Path(given(record["file"])).is_file())
        self.assertEqual((notice["kind"], notice["to"], notice["file"]), ("deliver", wakenames.address("src", "desk"), record["file"]))
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])
        self.assertEqual(len(self.prompts()), before)   # 窓には打たない

    def test_deliver_to_a_living_asker_with_no_listener_ever_posts_and_never_types(self) -> None:
        # 依頼元が生きていて窓も在るが、待ち受けの張られない会話（役の無い本社の会話）: 前は予備の道として窓に打った。今は窓に打たず、
        # 依頼元の名前に宛てた知らせをログに置いて結果報告済みにする（タスク番号 7714db）
        summary = self.ask_then_summary(GOOD)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.assertIn("待ち受けが張られない", out)
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "desk"))
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], deliver_close.POSTED)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])

    def test_deliver_with_no_asker_name_fails_and_does_not_close_the_ask(self) -> None:
        # 待ち受けが居らず、依頼元の名前（company.boss）も無い: 知らせの宛先を作れないので、結果報告済みにしない（窓にも打たない）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"boss": None}, self.g)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], "failed")
        self.assertNotIn("delivered", self.g.worktree_attrs(self.place))

    def test_deliver_to_a_tool_boss_with_no_talk_posts_and_closes_the_ask(self) -> None:
        # 機械のツールが回したタスク（依頼元はツールの役の名前だけで、会話の id が無い）: 依頼元の名前に宛てた知らせをログに置き、
        # 結果報告済みにする（タスク番号 20261105-043534-61c373。タスク 70d941）
        summary = self.ask_then_summary(GOOD)
        provision.mark(self.place, self.src, {"boss": "工場の版の見張り", "boss-session": None, "boss-account": None, "boss-pane": None},
                       self.g)
        rc, out = self.main(self.place, "--deliver", summary)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.assertIn("依頼元は会話でなく名前だけ", out)
        (n,) = self.deliver_notices()
        self.assertEqual(n["to"], wakenames.address("src", "工場の版の見張り"))
        self.assertEqual(deliver.records(self.inbox)[-1]["status"], deliver_close.POSTED)
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], self.g.worktree_attrs(self.place)["ask"])

    def type_outside(self, *argv: str) -> str:
        """Claude Code の会話の外の CLI から、外の依頼元 muse として本社で打つ。出力。"""
        outside = {k: v for k, v in self.ports.env.items() if k != "CLAUDE_CODE_SESSION_ID"}
        with mock.patch.object(self.ports, "env", outside):
            return self.expect(0, self.src, *argv, "--via", "cli", "--from-name", "muse")

    def asked_by_an_outsider(self) -> dict[str, str]:
        """外の依頼元 muse が頼み、部署が受けたところ。部署の属性。"""
        self.type_outside("--ask", "調べ", "--text", "調べて")
        self.take_queued()
        self.ports.term.writes.clear()
        return self.g.worktree_attrs(self.place)

    # Claude Code の会話を持たない依頼元（Muse など）が、会話の外から CLI で頼んだタスク（--via cli --from-name）。設計は
    # docs/specs/2026-12-16-outside-requester-design.md の 3・4
    def test_a_task_and_its_notes_from_an_outside_requester_carry_the_outside_name(self) -> None:
        attrs = self.asked_by_an_outsider()
        self.assertEqual((attrs["boss"], attrs.get("boss-session")), ("cli:muse", None))
        asked = next(r for r in self.logged("ask") if r.get("id") == attrs["ask"])
        self.assertEqual((party(asked["from"])["name"], asked["via"], asked.get("cause")), ("cli:muse", "cli", None))
        # 同じ依頼元の足しの行も、同じ外の依頼元の名前で書く（inboxio.requester_name）
        self.type_outside("--note", attrs["ask"], "--text", "足し")
        noted = [r for r in self.logged("note") if r.get("ask") == attrs["ask"] and r.get("via")]
        self.assertEqual({party(r["from"])["name"] for r in noted}, {"cli:muse"})
        # まだ渡っていない足しは、外の依頼元の物でも、結果報告より先に会話へ渡して止まる
        summary = summary_file(self.root, GOOD)
        self.assertIn("足し", self.expect(2, self.place, "--deliver", summary))
        self.expect(0, self.place, "--deliver", summary)

    def test_a_task_from_an_outside_requester_comes_back_by_the_ledger_without_a_notice(self) -> None:
        # 結果報告は待ち受けも会話も探さず、知らせを置かず、台帳の結果報告の行だけで返して結果報告済みにする。依頼元は
        # --todo <タスク番号> --json の reports で要約のファイルを引く
        attrs = self.asked_by_an_outsider()
        before = len(deliver.records(self.inbox))
        self.expect(0, self.place, "--deliver", summary_file(self.root, GOOD))
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.deliver_notices(), [])
        (record,) = [r for r in deliver.records(self.inbox)[before:] if r.get("kind") == "deliver"]
        self.assertEqual((record["status"], party(record["to"])["name"], party(record["to"])["wake"]), (deliver_close.OUTSIDE, "cli:muse", None))
        self.assertEqual(self.g.worktree_attrs(self.place)["delivered"], attrs["ask"])
        out = self.expect(0, self.src, "--todo", attrs["ask"], "--json", "--all")
        self.assertEqual([x["path"] for x in json.loads(out)["reports"][attrs["ask"]]], [record["file"]])

    def test_outside_requester_names_never_take_the_name_of_a_department(self) -> None:
        # 外の依頼元の名前は「<口>:<名前>」の形だけで、部署と窓口の名前はこの形を取れない（結果報告と知らせが、同じ名前の部署の会話を再開させない）
        for via in inboxio.VIA:
            self.assertTrue(inboxio.is_outside(inboxio.outside_name(via, "muse")))
        self.assertFalse(inboxio.is_outside("調べ"))
        with self.assertRaises(ValueError):
            inboxio.outside_name("cli", "Muse/1")
        self.addCleanup(setattr, self.ports, "env", self.ports.env)
        self.ports.env = {k: v for k, v in self.ports.env.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for extra in ([], ["--from-name", "Muse/1"]):
            rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--via", "cli", *extra)
            self.assertEqual(rc, 2, out)
            self.assertIn("--from-name", out)
        for argv in (["--task", "cli:muse", "--branch", "b", "--brief", "f.md"], ["--reorg", "--name", "cli:muse"], ["--desk", "cli:muse"]):
            rc, out = self.main(self.place if "--reorg" in argv else self.src, *argv)
            self.assertEqual(rc, 2, out)
            self.assertIn("部署と窓口の名前に使えない", out)

    def test_each_delivery_gets_its_own_file(self) -> None:
        summary = self.ask_then_summary(GOOD)
        self.assertEqual(self.main(self.place, "--deliver", summary)[0], 0)
        self.ports.now = lambda: 1
        self.assertEqual(self.main(self.place, "--deliver", summary, "--again")[0], 0)   # 同じタスクの続き
        files = [r["file"] for r in deliver.records(self.inbox) if r["kind"] == "deliver"]
        self.assertEqual(len(set(files)), 2)
        self.assertTrue(all(pathlib.Path(given(f)).is_file() for f in files))


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    unittest.main()
