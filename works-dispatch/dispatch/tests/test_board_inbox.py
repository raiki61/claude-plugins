"""持ち主の TODO のダッシュボード（docs/board.md）のうち、お知らせの一覧を作る処理（_inbox）・版・files_of・担当者の読み・スナップショットの字の試験。ログは一時のフォルダの本物。"""

from __future__ import annotations

import json
import pathlib
import tempfile
import typing
import unittest
from taskcore.ids import AskId
from taskcore.logs import InboxDir
import boardsnap
import boardview
import installed
from nodes import deliver
from taskcore import ledger
from taskcore.views import files_of
from .board_cases import A, B, D1, D2, G1, G2, NOW, rid, goal, link, R1, area, area_link, ask, delivered, CHOOSE, run, summary_text
from .typed import given

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow


class Inbox(unittest.TestCase):
    """お知らせ（射影の inbox。docs/specs/2026-12-06-board-look-design.md の 10。タスク 390056）: 回答待ち（自分の状態）と完了（木の全部）の
    出来事を、7 日より新しい物だけ新しい順に。束ねは目標の一番上の題か領域の題。完了には結果報告の結論の 1 行、回答待ちには問いの字。"""

    F = "/c/.git/company/inbox/"   # 本文と要約は受信箱の中のファイル（files_of が出す物だけ）

    def test_waits_and_completions_of_the_last_week_come_newest_first_with_group_and_note(self) -> None:
        H, day, f = 3600, 86400, self.F
        x = {k: rid(n) for n, k in enumerate(["old", "done", "wait", "work", "drop", "goal"], 900)}
        rows: list[LogRow] = [area(R1, NOW - 9 * day, title="工場", status="active"),
                goal(G1, NOW - 9 * day, title="書類を出す", status="active", source="owner", by="owner"),
                goal(G2, NOW - 9 * day, title="用紙を取る", parent=G1, status="active", source="owner"),
                ask(x["old"], NOW - 9 * day, title="古い完了"), delivered(rid(990), x["old"], NOW - 8 * day, []),
                ask(x["done"], NOW - 5 * H, title="新しい完了", file=f + "a.md"), area_link(1, NOW - 5 * H, x["done"], R1),
                delivered(rid(991), x["done"], NOW - 4 * H, [], file=f + "d.md"),
                ask(x["wait"], NOW - 3 * H, title="待ち"), delivered(rid(992), x["wait"], NOW - 2 * H, [CHOOSE], file=f + "q.md"),
                ask(x["work"], NOW - 3 * H, title="作業中"),
                ask(x["drop"], NOW - 3 * H, title="取り消し"), {"id": AskId(x["drop"]), "kind": "withdrawn", "at": NOW - 2 * H},
                ask(x["goal"], NOW - 3 * H, title="目標の下"), link(1, NOW - 3 * H, x["goal"], G2),
                delivered(rid(993), x["goal"], NOW - H, [])]
        texts: dict[str | None, str] = {f + "d.md": '+++\ntitle = "x"\n+++\n## 結論\n\n- お知らせの受信箱を作った。\n- 2 行目\n\n## 決め手\nhttps://example.com/\n',
                 f + "q.md": summary_text([{"question": "A と B のどちらを採るか", "holder": "owner:choose"}])}
        got = run(rows, read=texts.get)["inbox"]
        # 8 日前の完了・作業中・取り消しは入らない。新しい順
        self.assertEqual([(i["id"], i["kind"]) for i in got],
                         [(x["goal"], "completed"), (x["wait"], "input_required"), (x["done"], "completed")])
        by = {i["id"]: i for i in got}
        self.assertEqual((by[x["done"]]["note"], by[x["done"]]["group"]), ("お知らせの受信箱を作った。", "工場"))   # 結論の頭の 1 行と領域
        self.assertEqual((by[x["goal"]]["note"], by[x["goal"]]["group"]), (None, "書類を出す"))   # 子の目標のタスクは一番上の目標で束ねる
        self.assertEqual(by[x["wait"]]["note"], "A と B のどちらを採るか")
        self.assertEqual(by[x["done"]]["key"], f"{x['done']}:completed")
        self.assertTrue(by[x["wait"]]["key"].startswith(f"{x['wait']}:input_required:"), by[x["wait"]]["key"])
        self.assertEqual((by[x["wait"]]["title"], by[x["wait"]]["at"]), ("待ち", NOW - 2 * H))

    def test_a_new_question_on_the_same_ask_is_a_new_notice(self) -> None:
        f = self.F
        rows = [ask(A, NOW - 300, title="問いの在るタスク"), delivered(D1, A, NOW - 200, [CHOOSE], file=f + "1.md")]
        texts: dict[str | None, str] = {f + "1.md": summary_text([{"question": "前の問い", "holder": "owner:choose"}]),
                 f + "2.md": summary_text([{"question": "後の問い", "holder": "owner:choose"}])}
        first = run(rows, read=texts.get)["inbox"]
        later = run(rows + [delivered(D2, A, NOW - 100, [CHOOSE], file=f + "2.md")], read=texts.get)["inbox"]
        self.assertEqual((len(first), len(later)), (1, 1))
        self.assertNotEqual(first[0]["key"], later[0]["key"])   # ページは別のお知らせとして未読に出す
        self.assertEqual(later[0]["note"], "後の問い")

    def test_a_long_question_is_cut_to_one_line(self) -> None:
        # 問いは千字を超える物も在る。お知らせの行に添えるのは、空白を詰めて 120 字まで（タスク 6fb9fb。前は全文を出し、1 件で画面が埋まった）
        long = "長い問い。" * 60 + "\n\n次の段落"
        rows = [ask(A, NOW - 300, title="長い問いのタスク"), delivered(D1, A, NOW - 200, [CHOOSE], file=self.F + "1.md")]
        texts: dict[str | None, str] = {self.F + "1.md": summary_text([{"question": long, "holder": "owner:choose"}])}
        note = run(rows, read=texts.get)["inbox"][0]["note"]
        self.assertEqual(len(given(note)), 120)
        self.assertRegex(given(note), r"^長い問い。長い問い。.*…$")
        self.assertNotIn("\n", given(note))

    def test_the_gist_is_the_first_line_of_the_conclusion(self) -> None:
        self.assertEqual(boardview.gist_of("## 結論\n\n1. 直した。\n2. 次\n## 決め手\nx\n"), "直した。")
        self.assertEqual(boardview.gist_of("結論: 行の頭の札で書いた\n\n## 決め手\nx\n"), "行の頭の札で書いた")
        self.assertIsNone(boardview.gist_of("## 決め手\nx\n"))   # 結論が無い
        self.assertIsNone(boardview.gist_of('+++\ntitle = \n+++\n## 結論\nx\n'))   # 頭書きが読めない


class Version(unittest.TestCase):
    """版の番号の無いボードの版は、置き場（cache/<マーケット>/<プラグイン>/<版>）のフォルダの名前（installed.plugin_version の読み方）。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def put(self, *parts: str) -> str:
        root = pathlib.Path(self.tmp.name).joinpath(*parts)
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text('{"name": "works-dispatch"}', encoding="utf-8")
        return str(root)

    def test_in_the_cache_the_version_is_the_folder_name(self) -> None:
        self.assertEqual(installed.plugin_version(self.put("cache", "raiki61", "works-dispatch", "0123456789ab")), "0123456789ab")

    def test_outside_the_cache_there_is_no_version(self) -> None:
        self.assertIsNone(installed.plugin_version(self.put("src", "claude-plugins", "works-dispatch")))
        self.assertIsNone(installed.plugin_version(self.put("cache", "works-dispatch", "0123456789ab")))   # 1 段浅い所は置き場でない


class Files(unittest.TestCase):
    """/text が出してよいファイル（ログの行の file だけ。設計 6・8）。"""

    def test_files_of_takes_the_brief_and_the_summaries_from_ledger_rows(self) -> None:
        i = "/c/.git/company/inbox/"
        rows = ledger.merge([ask(A, 1, file=i + "a.md"), delivered(D1, A, 2, [], file=i + "d1.md"),
                             {**delivered(D2, A, 3, [], file=i + "d2.md"), "status": "failed"},
                             {"id": A, "kind": "deliver", "ask": A, "to": "窓口", "at": 4, "file": i + "notice.md"},
                             typing.cast("LogRow", {**ask(A, 1, file=i + "a.md"), "copy": True}), ask(B, 5)])
        got = files_of(rows)
        self.assertEqual([(f["kind"], f["id"], f["path"]) for f in got[A]], [("ask", A, i + "a.md"), ("deliver", D1, i + "d1.md")])
        self.assertFalse(got.get(B))
        # パネルの頭に出す「依頼元 → 宛先」。名前の無い形（宛先の無い結果報告）は None
        self.assertEqual([(f["from"], f["to"]) for f in got[A]], [("窓口", "担当"), ("担当", None)])

    def test_files_outside_a_company_inbox_are_not_served(self) -> None:
        rows = ledger.merge([ask(A, 1, file="/home/me/.ssh/id_ed25519"), delivered(D1, A, 2, [], file="/c/.git/company/inbox/d1.md")])
        self.assertEqual([f["id"] for f in files_of(rows)[A]], [D1])   # 崩れた行の file でも受信箱の外は出さない
        rows = ledger.merge([ask(A, 1, file="/x/company/inbox/../../etc/passwd")])
        self.assertFalse(files_of(rows).get(A))   # .. で受信箱の外へ抜ける物も出さない


class HolderAt(unittest.TestCase):
    """boardview.holder_at: 結果報告の未解決の質問の箇条の末尾の「担当者: 名前」を、deliver_legacy.HOLDER_RE で読む（本文のパネルの担当者の札）。"""

    def test_reads_the_last_holder_at_the_end_of_the_line(self) -> None:
        line = "- 担当者: の字を含む問い 担当者: owner:choose"
        self.assertEqual(boardview.holder_at(line), (line.rindex("担当者"), "owner:choose"))
        self.assertEqual(boardview.holder_at("- 問い 担当者：相談 "), (5, "相談"))

    def test_text_after_the_name_or_no_holder_is_none(self) -> None:
        for line in ("- 担当者: 相談。続きの文", "- 担当者の無い項目", "- 問い 担当者: "):
            self.assertIsNone(boardview.holder_at(line), line)


class SnapshotText(unittest.TestCase):
    """Snapshot.text: タスク番号の本文と結果報告を、ログの行の file から読む。ログが変われば同じ Snapshot が新しい中身を返す。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inbox = pathlib.Path(self.tmp.name, "co", ".git", "company", "inbox")
        self.box = InboxDir(str(self.inbox))
        self.inbox.mkdir(parents=True)
        self.secret = pathlib.Path(self.tmp.name, "secret.md")
        self.secret.write_text("ログに無いファイル", encoding="utf-8")
        a, d1 = self.inbox / "a.md", self.inbox / "d1.md"
        a.write_text("タスクの本文", encoding="utf-8")
        d1.write_text("結果報告", encoding="utf-8")
        for r in (ask(A, 1, file=str(a)), delivered(D1, A, 2, [], file=str(d1)), ask(B, 3, file=str(self.inbox / "missing.md"))):
            deliver.log(self.box, r)
        self.snap = boardsnap.Snapshot([self.box], lambda cwd: None, now=lambda: NOW)
        self.snap.build()

    def test_text_returns_the_ledger_files_of_the_receipt(self) -> None:
        got = json.loads(given(self.snap.text(A)))
        self.assertEqual(got["id"], A)
        self.assertEqual([(t["kind"], t["id"], t["text"]) for t in got["texts"]], [("ask", A, "タスクの本文"), ("deliver", D1, "結果報告")])
        # プレビューの HTML（mdview.render）も一緒に返す。字はそのままの text に残す
        self.assertEqual([t["html"] for t in got["texts"]], ['<div class="md"><p>タスクの本文</p></div>', '<div class="md"><p>結果報告</p></div>'])
        # セクションに分けた形（mdview.outline）も返す。パネルの頭の結論・未解決の質問の札はこれで描く
        self.assertEqual([t["outline"]["sections"][0]["html"] for t in got["texts"]], ["<p>タスクの本文</p>", "<p>結果報告</p>"])

    def test_unknown_receipts_paths_and_unreadable_files_are_none(self) -> None:
        for key in (B, "ffffff", "", "../secret.md", str(self.secret), "a.md"):
            self.assertIsNone(self.snap.text(AskId(key)), key)

    def test_a_new_delivery_is_served_by_the_same_snapshot(self) -> None:
        d2 = self.inbox / "d2.md"
        d2.write_text("二つ目の要約", encoding="utf-8")
        deliver.log(self.box, delivered(D2, A, 4, [], file=str(d2)))
        got = json.loads(given(self.snap.text(A)))
        self.assertEqual([t["id"] for t in got["texts"]], [A, D1, D2])


if __name__ == "__main__":
    unittest.main()
