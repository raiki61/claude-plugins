"""catchup の HTML のページの試験の部品: catchup.py の材料からページへの受け渡し（PageItemTest・OutWiringTest・RenderCliTest・HandoverTest・TreeBlockerTest）。"""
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

from unittest import mock
from catchup_html_fixtures import ch, conn, cu, event, fields, ME, page_js, pr_node, ROOT, SCRIPTS, user


class PageItemTest(unittest.TestCase):
    def build(self, node, with_threads=True, ci=None):
        ev, refs, unlinked = cu.catchup_events.collect_events(node, ME)
        anchor, kind = cu.catchup_events.find_anchor(ev, node, ME)
        return cu.catchup_page.page_item(node, "o", "r", ME, ev, refs, unlinked, anchor, kind, cu.collect_caps(node), full=False,
                            stacked=(), since=None, with_map=False, with_threads=with_threads, ci=ci,
                            read_lines=lambda p: [f"l{i}" for i in range(1, 30)], local_text="ブランチ: 切り替えた")

    def test_turn_status_threads_and_unseen(self):
        page = self.build(pr_node(), ci=([{"name": "test", "url": "x", "log": ["##[error]boom"], "note": ""}], 0))
        self.assertEqual(page["page"], "o-r/7")
        self.assertEqual(page["head"]["turn"]["kind"], "mine")
        self.assertEqual(page["head"]["role"], "レビュアー")
        self.assertEqual(page["anchor_label"], "前回から")
        tones = {s["key"]: s["tone"] for s in page["status"]}
        self.assertEqual(tones, {"threads": "mine", "ci": "bad", "approval": "warn", "merge": "bad"})
        th = page["threads"][0]
        self.assertEqual((th["who"], th["quote"], th["href"], th["mine"]["quote"]), ("hanako", "直しました", "u2", "包まれた例外も見て"))
        self.assertIn("@@ -7,10 +7,10 @@", th["excerpt"])  # 差分が無いので head の前後の行
        self.assertIsNone(th["changed"])  # 私の痕跡の基準が無ければ「変わったか」は分からない
        self.assertEqual(page["ci"][0]["name"], "test")
        self.assertEqual(page["local"], "ブランチ: 切り替えた")
        self.assertIn("GitHub の外（チャット・口頭・メール）でのやり取り", page["unseen"])
        self.assertEqual([e["who"] for e in page["events"]], ["hanako"])
        json.dumps(page)  # JSON に書ける（datetime を持ち込まない）

    def test_thread_on_a_deleted_line_is_marked_by_the_base_line_number(self):
        # 削除された行への指摘（diffSide が LEFT）は、line が base の版の番号。ページが head の番号（.line-num2）で
        # 指摘の行を探すと、別の（+ の）行に印が付くか、どこにも付かない。見出しも head の行のように見えた
        th = pr_node()["reviewThreads"]["nodes"][0]
        page = self.build(pr_node(reviewThreads=conn([dict(th, diffSide="LEFT"), th])))
        self.assertEqual([t["left"] for t in page["threads"]], [True, False])
        tpl = (ROOT / "attention" / "templates" / "catchup.html").read_text(encoding="utf-8")
        body = tpl.split("\nfunction thread(", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn('th.left ? ".line-num1" : ".line-num2"', body)
        self.assertIn("（削除された側。base の版の行）", body)  # 端末の thread_where と同じ言葉

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_thread_where_a_teammate_replied_last_keeps_my_comment_first(self):
        # 持ち主の側の人（担当）が最後に返したスレッドは私のターンでないが、私が最後に発言したのでもない。
        # 発言を「相手が先・私が後」に並べると、担当の返事が私より前に見えた。端末と同じ言い方も出す
        tpl = ROOT / "attention" / "templates" / "catchup.html"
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
        # スレッドを描く関数がこの 2 つを使う（配線）
        th = page_js.body(tpl, "thread")
        for want in ("CALC.threadOrder(th)", "CALC.threadTurnLabel(th)"):
            self.assertIn(want, th)

    def test_own_pr_reviewed_after_request_hides_candidates(self):
        # GitHub はレビューを送った人を依頼の一覧から外す（#1901）。依頼の記録とレビューがあれば候補の札は出さない
        rev = conn([{"author": user("rev")}])
        asked = conn([{"__typename": "ReviewRequestedEvent", "createdAt": "2026-09-01T01:00:00Z", "actor": user(ME),
                       "requestedReviewer": user("rev")}])
        mine = dict(author=user(ME), reviewRequests=conn([]), reviewThreads=conn([]), head={"nodes": []}, mergeable="MERGEABLE")
        keys = lambda page: [s["key"] for s in page["status"]]  # noqa: E731
        reviewed = self.build(pr_node(latestReviews=rev, requestEvents=asked, **mine))
        self.assertEqual(reviewed["head"]["turn"]["kind"], "mine")
        self.assertIn("作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は自分）", reviewed["head"]["turn"]["reasons"])
        self.assertNotIn("suggested", keys(reviewed))
        self.assertIn("suggested", keys(self.build(pr_node(**mine))))
        handed = self.build(pr_node(assignees=conn([user("rev")]), **mine))
        self.assertEqual((handed["head"]["turn"]["detail"], "suggested" in keys(handed)), ("担当 rev 待ち", False))
        # 依頼の出来事の窓が埋まり前が有りうれば、端末の報告と同じく「見ていないもの」に出す
        cut = self.build(pr_node(requestEvents=dict(asked, nodes=asked["nodes"] * cu.catchup_judge.REQUEST_WINDOW,
                                                    pageInfo={"hasPreviousPage": True}), **mine))
        self.assertTrue(any(u.startswith("レビュー依頼の出来事の古い方") for u in cut["unseen"]))

    def test_closed_item_is_done_and_wait_names_whom(self):
        self.assertEqual(self.build(pr_node(state="MERGED"))["head"]["turn"]["label"], "済み")
        quiet = pr_node(reviewRequests=conn([]), reviewThreads=conn([]))
        turn = self.build(quiet)["head"]["turn"]
        self.assertEqual((turn["kind"], turn["detail"]), ("wait", "作者 hanako 待ち"))


class OutWiringTest(unittest.TestCase):
    """--out は文字の材料と一緒に描く材料を書く。描く材料を組めなくても、文字の材料は落とさない。"""

    def run_main(self, page_commit):
        buf = io.StringIO()
        # 差し替える 3 つは、入口から分けた置き場のモジュール（lib/catchup_*.py）の物。入口はそこの名前で呼ぶ
        with mock.patch.object(cu.catchup_fetch, "resolve_target", lambda token, repo: (None, None, "oid", "commit")), \
                mock.patch.object(cu.catchup_local, "render_commit",
                                  lambda oid, cwd=None, frame=None, full=False: "COMMIT"), \
                mock.patch.object(cu.catchup_page, "page_commit", page_commit), contextlib.redirect_stdout(buf):
            rc = cu.main(["HEAD", "--out"])
        return rc, buf.getvalue()

    def paths(self, out):
        return [m for m in re.findall(r"(\S+\.(?:txt|json)) に書いた", out)]

    def test_material_json_is_written_next_to_the_report(self):
        rc, out = self.run_main(lambda oid, cwd=None: {"schema": ch.SCHEMA, "page": "x/commit-1"})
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

    def test_failure_to_build_keeps_the_report(self):
        def boom(oid, cwd=None):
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
    def run_cli(self, *args, home):
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), ATTENTION_CATCHUP_OPEN="0",
                   PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(SCRIPTS / "catchup.py"), *args], env=env,
                              capture_output=True, encoding="utf-8", errors="replace")

    def test_render_prints_path_and_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            data, flds = home / "d.json", home / "f.json"
            d = json.loads(json.dumps(ch.SAMPLE_DATA))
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

    def test_bad_fields_exit_2_with_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            flds = home / "f.json"
            flds.write_text(json.dumps({"headline": "x"}), encoding="utf-8")
            r = self.run_cli("--render", "-", str(flds), home=home)
            self.assertEqual(r.returncode, 2)
            self.assertIn("直す所が", r.stderr)
            self.assertIn("title がない", r.stderr)
            self.assertFalse((home / ".cache").exists())

    def test_wrong_material_version_stops(self):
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

    def test_review_request_to_a_longer_login_is_not_mine(self):
        ev = [event("alice", cu.catchup_events.EVENT, key="review_request", to="jimbob")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob"), (None, "created"))
        self.assertIsNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))

    def test_review_request_to_me_is_a_handover(self):
        ev = [event("alice", cu.catchup_events.EVENT, key="review_request", to="bob")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob")[1], "handover")
        self.assertIsNotNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))

    def test_mention_of_a_hyphenated_login_is_not_mine(self):
        ev = [event("alice", cu.catchup_events.SPOKEN, text="@bob-smith 見てください")]
        self.assertEqual(cu.catchup_events.find_anchor(ev, {}, "bob"), (None, "created"))
        self.assertIsNone(cu.catchup_judge.find_ask(ev, {}, "bob", None, False))


class TreeBlockerTest(unittest.TestCase):
    """git status --porcelain -z の 1 件を数える。名前の変更は元の名前のフィールドを 1 件に数えない"""

    def test_rename_record_counts_as_one_tracked_change(self):
        text = "R  new name.txt\0old name.txt\0?? a b.txt\0"
        why, untracked = cu.catchup_switch.tree_blocker(text, "git switch x")
        self.assertIn("未コミットの変更 1 件", why)
        self.assertEqual(untracked, 1)

    def test_only_untracked_does_not_block(self):
        self.assertEqual(cu.catchup_switch.tree_blocker("?? a.txt\0", "x"), (None, 1))

    def test_unreadable_status_blocks(self):
        self.assertEqual(cu.catchup_switch.tree_blocker(None, "x")[1], 0)
        self.assertIsNotNone(cu.catchup_switch.tree_blocker(None, "x")[0])
