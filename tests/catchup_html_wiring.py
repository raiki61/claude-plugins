"""catchup の HTML のページの試験の部品: catchup.py の材料からページへの受け渡し（PageItemTest・OutWiringTest・RenderCliTest・HandoverTest・TreeBlockerTest）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from typing import NoReturn, Optional, TYPE_CHECKING

from catchup_case_fixtures import blank_page, event_window, ME, PrAnswer, review, review_requested, SCRIPTS, T1
from catchup_html_fixtures import event, fields, pr_node, THREAD
from gh_answers import conn, requests, user
import catchup
import catchup_events
import catchup_fetch
import catchup_html
import catchup_judge
import catchup_local
import catchup_node
import catchup_page
import catchup_pagetypes
import catchup_switch
import catchup_text
import catchup_threads
import page_js
from typed_fakes import swap
from typed_values import given

if TYPE_CHECKING:
    from typing_extensions import Unpack


class PageItemTest(unittest.TestCase):
    def build(self, node: catchup_node.PullRequest, with_threads: bool = True,
              failures: Sequence[catchup_threads.Failure] = ()) -> catchup_pagetypes.Page:
        text = catchup_text
        ev, refs, unlinked = catchup_events.collect_events(node, ME)
        anchor, kind = catchup_events.find_anchor(ev, ME)
        report = text.Report(node, ME, ev, refs, unlinked, anchor, kind, caps=text.collect_caps(node),
                             tails=text.Tails(threads=with_threads))
        return catchup_page.page_item(report, "o", "r", failures=failures, local_text="ブランチ: 切り替えた",
                                         read_lines=lambda p: [f"l{i}" for i in range(1, 30)])

    def test_turn_status_threads_and_unseen(self) -> None:
        page = self.build(pr_node(), failures=[catchup_threads.Failure("test", "x", ["##[error]boom"])])
        self.assertEqual(page["page"], "o-r/7")
        self.assertEqual(page["head"]["turn"]["kind"], "mine")
        self.assertEqual(page["head"]["role"], "レビュアー")
        self.assertEqual(page["anchor_label"], "前回から")
        tones = {s["key"]: s["tone"] for s in page["status"]}
        self.assertEqual(tones, {"threads": "mine", "ci": "bad", "approval": "warn", "merge": "bad"})
        th = page["threads"][0]
        self.assertEqual((th["who"], th["quote"], th["href"], given(th["mine"])["quote"]), ("hanako", "直しました", "u2", "包まれた例外も見て"))
        self.assertIn("@@ -7,10 +7,10 @@", given(th["excerpt"]))  # 差分が無いので head の前後の行
        self.assertIsNone(th["changed"])  # 私の痕跡の基準が無ければ「変わったか」は分からない
        self.assertEqual(page["ci"][0]["name"], "test")
        self.assertEqual(page["local"], "ブランチ: 切り替えた")
        self.assertIn("GitHub の外（チャット・口頭・メール）でのやり取り", page["unseen"])
        self.assertEqual([e["who"] for e in page["events"]], ["hanako"])
        json.dumps(page)  # JSON に書ける（datetime を持ち込まない）

    def test_thread_on_a_deleted_line_is_marked_by_the_base_line_number(self) -> None:
        # 削除された行への指摘（diffSide が LEFT）は、line が base の版の番号。ページが head の番号（.line-num2）で
        # 指摘の行を探すと、別の（+ の）行に印が付くか、どこにも付かない。見出しも head の行のように見えた
        page = self.build(pr_node(reviewThreads=conn([{**THREAD, "diffSide": "LEFT"}, THREAD])))
        self.assertEqual([t["left"] for t in page["threads"]], [True, False])

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_thread_where_a_teammate_replied_last_keeps_my_comment_first(self) -> None:
        # 持ち主の側の人（担当）が最後に返したスレッドは私のターンでないが、私が最後に発言したのでもない。
        # 発言を「相手が先・私が後」に並べると、担当の返事が私より前に見えた。端末と同じ言い方も出す
        tpl = catchup_html.page_template()
        threads = [{"side_last": "taro", "mine": {"quote": "q"}},
                   # 私でない人が返すターン（人の最後の発言が私でない）も私が先。端末と同じ言い方を出す（タスク e07d56）
                   {"owes": ["hanako", "jiro"], "mine": {"quote": "q"}},
                   # 端末と同じく、私が最後に発言したのか、私が入っていないのかを分ける（どちらも「相手のターン」だけだった）
                   {"mine": {"quote": "q"}}, {},
                   {"my_turn": True, "mine": {"quote": "q"}}]
        got = page_js.calc(tpl, f"{json.dumps(threads)}.map(t => [CALC.threadOrder(t), CALC.threadTurnLabel(t)])")
        self.assertEqual([(order, label["text"], label["severe"]) for order, label in got], [
            ("mine-first", "持ち主の側の taro が最後に返している（相手のターン）", False),
            ("mine-first", "hanako, jiro が返すターン（相手のターン）", False),
            ("theirs-first", "自分が最後に発言している（相手のターン）", False),
            ("theirs-first", "自分は入っていない（他の人同士の会話）", False),
            ("mine-first", "自分が返すターン", True)])

    def test_own_pr_reviewed_after_request_hides_candidates(self) -> None:
        # GitHub はレビューを送った人を依頼の一覧から外す（#1901）。依頼の記録とレビューがあれば候補の札は出さない
        rev = conn([review(T1, "rev")])
        asked = review_requested(T1, ME, "rev")

        def mine(**over: Unpack[PrAnswer]) -> catchup_pagetypes.Page:
            answer: PrAnswer = {"author": user(ME), "reviewRequests": requests(), "reviewThreads": conn([]), "head": {"nodes": []},
                                "mergeable": "MERGEABLE", **over}
            return self.build(pr_node(**answer))

        def keys(page: catchup_pagetypes.Page) -> list[str]:
            return [s["key"] for s in page["status"]]

        reviewed = mine(latestReviews=rev, requestEvents=conn([asked]))
        self.assertEqual(reviewed["head"]["turn"]["kind"], "mine")
        self.assertIn("作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は自分）", reviewed["head"]["turn"]["reasons"])
        self.assertNotIn("suggested", keys(reviewed))
        self.assertIn("suggested", keys(mine()))
        handed = mine(assignees=conn([user("rev")]))
        self.assertEqual((handed["head"]["turn"]["detail"], "suggested" in keys(handed)), ("担当 rev 待ち", False))
        # 依頼の出来事の窓が埋まり前が有りうれば、端末の報告と同じく「見ていないもの」に出す
        cut = mine(requestEvents=event_window([asked] * catchup_judge.REQUEST_WINDOW, more=True))
        self.assertTrue(any(u.startswith("レビュー依頼の出来事の古い方") for u in cut["unseen"]))

    def test_closed_item_is_done_and_wait_names_whom(self) -> None:
        self.assertEqual(self.build(pr_node(state="MERGED"))["head"]["turn"]["label"], "済み")
        quiet = pr_node(reviewRequests=requests(), reviewThreads=conn([]))
        turn = self.build(quiet)["head"]["turn"]
        self.assertEqual((turn["kind"], turn["detail"]), ("wait", "作者 hanako 待ち"))


class OutWiringTest(unittest.TestCase):
    """--out は文字の材料と一緒に描く材料を書く。描く材料を組めなくても、文字の材料は落とさない。"""

    def run_main(self, page_commit: Callable[..., catchup_pagetypes.Page]) -> tuple[int, str]:
        buf = io.StringIO()
        # 差し替える 3 つは、入口から分けた置き場のモジュール（lib/catchup_*.py）の物。入口はそこの名前で呼ぶ
        with (swap(catchup_fetch, catchup_fetch.resolve_target)(lambda token, repo_opt: catchup_fetch.LocalRef("commit", "oid")),
              swap(catchup_local, catchup_local.render_commit)(lambda oid, cwd=None, frame=None, full=False: "COMMIT"),
              swap(catchup_page, catchup_page.page_commit)(page_commit), contextlib.redirect_stdout(buf)):
            rc = catchup.main(["HEAD", "--out"])
        return rc, buf.getvalue()

    def paths(self, out: str) -> list[str]:
        return re.findall(r"(\S+\.(?:txt|json)) に書いた", out)

    def test_material_json_is_written_next_to_the_report(self) -> None:
        rc, out = self.run_main(lambda oid, cwd=None: {**blank_page(), "page": "x/commit-1"})
        files = self.paths(out)
        try:
            self.assertEqual(rc, 0)
            self.assertEqual(len(files), 2, out)
            self.assertEqual(json.loads(pathlib.Path(files[1]).read_text(encoding="utf-8"))["page"], "x/commit-1")
            self.assertEqual(pathlib.Path(files[0]).parent, pathlib.Path(files[1]).parent)
            self.assertIn("--render", out)
        finally:
            for f in files:
                os.unlink(f)

    def test_failure_to_build_keeps_the_report(self) -> None:
        def boom(oid: str, cwd: Optional[str] = None) -> NoReturn:
            raise RuntimeError("壊れた")
        rc, out = self.run_main(boom)
        files = self.paths(out)
        try:
            self.assertEqual(rc, 0)
            self.assertEqual(len(files), 1, out)
            self.assertIn("COMMIT", pathlib.Path(files[0]).read_text(encoding="utf-8"))
            self.assertIn("描く入力データを組めなかった（RuntimeError: 壊れた）", out)
        finally:
            for f in files:
                os.unlink(f)


class RenderCliTest(unittest.TestCase):
    def run_cli(self, *args: str, home: pathlib.Path) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), ATTENTION_CATCHUP_OPEN="0",
                   PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(SCRIPTS / "catchup.py"), *args], env=env,
                              capture_output=True, encoding="utf-8", errors="replace")

    def test_render_prints_path_and_one_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            data, flds = home / "d.json", home / "f.json"
            d = json.loads(json.dumps(catchup_html.SAMPLE_DATA))
            d["page"] = "o-r/1"
            data.write_text(json.dumps(d), encoding="utf-8")
            flds.write_text(json.dumps(fields()), encoding="utf-8")
            r = self.run_cli("--render", str(data), str(flds), home=home)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = r.stdout.splitlines()
            page = home / ".cache" / "attention" / "catchup" / "o-r" / "1.html"
            self.assertEqual(out, [str(page), "#1 見本: 包まれた切断も終了コード 4 にする — 自分の番。次: 差分を読む"])
            self.assertTrue((page.parent.parent / "index.html").exists())
            self.assertIn("ATTENTION_CATCHUP_OPEN=0", r.stderr)

    def test_bad_fields_exit_2_with_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            flds = home / "f.json"
            flds.write_text(json.dumps({"headline": "x"}), encoding="utf-8")
            r = self.run_cli("--render", "-", str(flds), home=home)
            self.assertEqual(r.returncode, 2)
            self.assertIn("直す所が", r.stderr)
            self.assertIn("title がない", r.stderr)
            self.assertFalse((home / ".cache").exists())

    def test_wrong_material_version_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            data, flds = home / "d.json", home / "f.json"
            data.write_text(json.dumps({"schema": 0}), encoding="utf-8")
            flds.write_text(json.dumps(fields()), encoding="utf-8")
            r = self.run_cli("--render", str(data), str(flds), home=home)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("形が違う", r.stderr)


class HandoverTest(unittest.TestCase):
    """自分に渡された件は、宛先の login と種類のキーで決める（表示の文字の末尾一致で決めない）"""

    def test_review_request_to_a_longer_login_is_not_mine(self) -> None:
        ev = [event("alice", catchup_events.EVENT, key="review_request", to="jimbob")]
        self.assertEqual(catchup_events.find_anchor(ev, "bob"), (None, "created"))
        self.assertIsNone(catchup_judge.find_ask(ev, pr_node(), "bob", None, False))

    def test_review_request_to_me_is_a_handover(self) -> None:
        ev = [event("alice", catchup_events.EVENT, key="review_request", to="bob")]
        self.assertEqual(catchup_events.find_anchor(ev, "bob")[1], "handover")
        self.assertIsNotNone(catchup_judge.find_ask(ev, pr_node(), "bob", None, False))

    def test_mention_of_a_hyphenated_login_is_not_mine(self) -> None:
        ev = [event("alice", catchup_events.SPOKEN, text="@bob-smith 見てください")]
        self.assertEqual(catchup_events.find_anchor(ev, "bob"), (None, "created"))
        self.assertIsNone(catchup_judge.find_ask(ev, pr_node(), "bob", None, False))


class TreeBlockerTest(unittest.TestCase):
    """git status --porcelain -z の 1 件を数える。名前の変更は元の名前のフィールドを 1 件に数えない"""

    def test_rename_record_counts_as_one_tracked_change(self) -> None:
        text = "R  new name.txt\0old name.txt\0?? a b.txt\0"
        why, untracked = catchup_switch.tree_blocker(text, "git switch x")
        self.assertIn("未コミットの変更 1 件", given(why))
        self.assertEqual(untracked, 1)

    def test_only_untracked_does_not_block(self) -> None:
        self.assertEqual(catchup_switch.tree_blocker("?? a.txt\0", "x"), (None, 1))

    def test_unreadable_status_blocks(self) -> None:
        self.assertEqual(catchup_switch.tree_blocker(None, "x")[1], 0)
        self.assertIsNotNone(catchup_switch.tree_blocker(None, "x")[0])
