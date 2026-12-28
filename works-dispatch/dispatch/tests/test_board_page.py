"""持ち主の TODO のダッシュボードのページ（templates/board.html に templates/board/*.js を差し込んだ物。docs/specs/2026-12-06-board-look-design.md）を偽のブラウザー（tests/board_page.js。node）で動かす試験のうち、ページの形と画面の描き方（PageFile・Page）。"""

from __future__ import annotations

import datetime
import html
import pathlib
import re
import time
import typing
import unittest
from taskcore.ids import AskId
import board
import mdview
from taskcore import goal as G
from taskcore.views import DONE_LIMIT
from .board_cases import rid, goal, link, R1, R2, area, area_link, ask, delivered, gone, CHOOSE, asks_of, summary_text, NODE, TURN_HEAD, UNSORTED_HEAD, DONE_HEAD, MORE, STATE_LABELS, browse, html_writes, shown, last_render, projected
from .typed import given

if typing.TYPE_CHECKING:
    from taskcore import pagetypes
    from taskcore.viewtypes import LogRow


class PageFile(unittest.TestCase):
    """ページは 1 枚で完結し（外のファイル・CDN を読まない）、書き込むのは持ち主の質問に答える小窓の 2 つの道だけ。設計 6 と依頼の 5・6、
    タスク 4b1110（持ち主「ボードから返信打ったりもできるかな。」）。"""

    def setUp(self) -> None:
        self.text = board.page_template()

    def test_the_page_loads_nothing_from_outside(self) -> None:
        refs = re.findall(r"""\b(?:src|href)\s*=\s*["']?([^"'\s>]+)""", self.text, re.I)
        self.assertEqual([r for r in refs if not r.startswith(("#", "data:image/"))], [])   # script・link・img で外を読まない（絵の data URI はページの中）
        self.assertEqual(re.findall(r"@import|\burl\(\s*['\"]?(?!data:)[^)]", self.text), [])   # CSS でも読まない
        self.assertEqual(re.findall(r"\bimport\s*\(|\bimportScripts\s*\(", self.text), [])

    def test_every_element_a_part_looks_up_by_id_is_in_the_template(self) -> None:
        # 部品は $("<id>") の要素を必ず在る物として使う（型は templates/board/parts.d.ts の PageElements）。無ければページは描く途中で止まる
        markup, script = self.text.split("<script>", 1)
        used = set(re.findall(r"""\$\("([\w-]+)"\)""", script))
        self.assertTrue(used)
        self.assertEqual(used - set(re.findall(r'\bid="([\w-]+)"', markup)), set())

    def test_the_page_writes_only_answers_through_the_api_with_the_bearer_key(self) -> None:
        # GET でない fetch は 1 か所（post）だけで、行き先は質問を閉じる /api/v1/ の道だけ（答えは閉じる要求の answer で、結果報告を受けた
        # 会話へ届く。タスクへの足しの道は使わない: 問いの在るタスクはみな結果報告が済み、足しを断る）
        self.assertEqual([m for m in re.findall(r"""method\s*:\s*["'`]\s*(\w+)""", self.text, re.I) if m.upper() != "GET"], ["POST"])
        posts = re.findall(r"""\bpost\(\s*`([^`]*)`""", self.text)
        self.assertEqual(sorted(re.sub(r"\$\{[^}]*\}", "<id>", u) for u in posts), ["api/v1/questions/<id>/settle"])
        # 鍵は Authorization の Bearer で付ける。cookie を使わないので、ほかのサイトのページから要求を偽れない（CSRF）
        self.assertRegex(self.text, r"""["']Authorization["']\s*:\s*`Bearer \$\{KEY\}`""")
        self.assertEqual(re.findall(r"document\.cookie|credentials\s*:", self.text), [])
        self.assertEqual(re.findall(r"<form\b|\bsendBeacon\s*\(|\bXMLHttpRequest\b|\bWebSocket\b", self.text, re.I), [])

    def test_the_key_slot_is_empty_in_the_file_and_written_once(self) -> None:
        # 鍵は --board が起動ごとに埋める（board.page_with_key）。埋める前のページは空の鍵で、答える口を出さない
        self.assertEqual(self.text.count(board.KEY_SLOT.decode("ascii")), 1)

    def test_the_chip_base_rule_is_written_once(self) -> None:
        # 札（.chip）の土台の決まりは 1 つだけ。本文のパネルの担当者の札は .items の中に絞る。前は後に書いた .chip の決まりが
        # 行の札（領域・重大度・サブタスクの数）まで「回答待ち」と同じ紫にした（タスク a74425）
        self.assertEqual(len(re.findall(r"^\s*\.chip\s*\{", self.text, re.M)), 1)


@unittest.skipUnless(NODE, "node が無い")
class Page(unittest.TestCase):
    """ページのスクリプトを、boardview.model の JSON で偽のブラウザーの中で動かす（設計 5「欄」「知らせ」・6 の見本・依頼の 1〜5）。
    描き方は HTML の文字列でも createElement でもよいが、畳んだセクションの中身も描いておく（details などで畳む）前提で見る。"""

    def setUp(self) -> None:
        today = datetime.date.today()
        self.due = {k: (today + datetime.timedelta(days=d)).isoformat() for k, d in (("far", 30), ("soon", 3), ("over", -3))}
        self.ids = {k: rid(n) for n, k in enumerate(["work", "wait", "done", "drop", "fail", "kid", "solo", "aiask"], 300)}
        x, f = self.ids, "/s/d.md"
        self.G = {k: f"g-{n:06x}" for n, k in enumerate(["far", "soon", "over", "child", "ai"], 0xd00001)}
        g = self.G
        self.rows: list[LogRow] = [
            goal(g["far"], 1, title="遠い期限の目標", source="owner", order=1, due=self.due["far"], momentum="at_risk",
                 momentum_note="案が未決のまま 3 日"),
            goal(g["soon"], 2, title="近い期限の目標", source="owner", order=2, due=self.due["soon"]),
            goal(g["over"], 3, title="過ぎた期限の目標", source="owner", order=3, due=self.due["over"]),
            goal(g["child"], 4, title="子の目標の題", source="owner", parent=g["far"]),
            goal(g["ai"], 5, title="AI の目標の題", source="ai"),
            {"id": AskId(rid(390)), "kind": G.UPDATE, "goal": g["far"], "at": 6, "summary": "手土産の案を 2 つに絞った", "by": "相談"},
            ask(x["work"], 10, company="co-work", title="作業中のタスク"), link(1, 10.5, x["work"], g["far"]),
            {**ask(x["kid"], 11, company="co-kid", title="子のタスク"), "cause": AskId(x["work"])},
            ask(x["wait"], 12, company="co-wait", title="入力待ちのタスク"), delivered(rid(391), x["wait"], 13, [CHOOSE], f),
            link(2, 12.5, x["wait"], g["far"]),
            ask(x["done"], 14, company="co-done", title="完了のタスク"), delivered(rid(392), x["done"], 15, []),
            ask(x["drop"], 16, company="co-drop", title="取り消しのタスク"), {"id": x[AskId("drop")], "kind": "withdrawn", "at": 17},
            *gone(x["fail"], 18, company="co-fail", title="失敗のタスク"),
            ask(x["solo"], 19, company="co-solo", title="単発の作業中"),
            ask(x["aiask"], 20, company="co-ai", title="AI の目標のタスク"), link(3, 20.5, x["aiask"], g["ai"]),
        ]
        texts: dict[str | None, str] = {f: summary_text([{"question": "A と B のどちらを採るか", "holder": "owner:choose"}])}
        self.read = texts.get
        self.data = projected(self.rows, now=time.time(), read=self.read)

    def test_the_page_runs_on_the_projection_without_errors_and_listens_to_events(self) -> None:
        got = browse(self.data)
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["navigations"], [])   # 別のページへ移らない
        self.assertGreaterEqual(got["eventSources"], 1)   # 自動の描き直しは EventSource で受ける
        self.assertEqual({r["method"] for r in got["requests"]} - {"GET"}, set())

    def test_the_fake_browser_returns_the_whole_record_however_large(self) -> None:
        # 記録はパイプで受ける。パイプに一度に入る量（Linux の既定は 64 KiB）より大きくても、最後まで届く
        stored = "x" * 1_000_000
        self.assertEqual(browse(self.data, storage={"large": stored})["storage"]["large"], stored)

    def test_sections_come_in_the_design_order_with_counts(self) -> None:
        _, text = last_render(browse(self.data))
        tn = len(self.data["turn"]["asks"]) + len(self.data["turn"]["goals"]) + len(self.data["turn"]["promote"])
        self.assertEqual((tn, self.data["tracking"]["count"], len(self.data["unsorted"]), self.data["areas"]), (3, 1, 2, []))   # 下の件数の前提
        pos: dict[str, int] = {}
        for head in (TURN_HEAD, UNSORTED_HEAD, DONE_HEAD):
            m = re.search(re.escape(head) + r"\D{0,20}?(\d+)", text[pos.get(UNSORTED_HEAD, 0):] if head == DONE_HEAD else text)
            self.assertIsNotNone(m, head)
            pos[head] = given(m).start() + (pos[UNSORTED_HEAD] if head == DONE_HEAD else 0)
            want = {TURN_HEAD: tn, UNSORTED_HEAD: 2, DONE_HEAD: self.data["done"]["total"]}[head]
            self.assertEqual(int(given(m).group(1)), want, head)   # 見出しに件数（「完了」は「領域未設定」より後の、完了の表示の見出し）
        # 「目標」の表示: あなたの目標・AI の目標を同じ並びに置き、その後の「領域」の表示の最後に「領域未設定」（目標は「要対応」にも出るので最後の所）
        goals_at = text.rfind(given(self.data["goals"][0]["title"]))
        ai_at = text.rfind(given(self.data["tracking"]["goals"][0]["title"]))
        self.assertLess(pos[TURN_HEAD], goals_at)
        self.assertLess(goals_at, ai_at)
        self.assertLess(ai_at, pos[UNSORTED_HEAD])
        self.assertLess(pos[UNSORTED_HEAD], pos[DONE_HEAD])

    def test_area_groups_come_in_the_areas_view_after_the_ai_goals_and_before_unsorted(self) -> None:
        rows = self.rows + [area(R1, 30, title="領域の題", summary="領域の要約", status="active"),
                            area_link(4, 30.5, self.ids["solo"], R1)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual((len(data["areas"]), len(data["unsorted"])), (1, 1))   # 下の並びの前提
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        area_at = text.rfind("領域の題")
        self.assertLess(text.rfind(given(data["tracking"]["goals"][0]["title"])), area_at)
        self.assertLess(area_at, text.rfind(UNSORTED_HEAD))
        self.assertIn("領域の要約", text)
        self.assertEqual(re.findall(r'data-tab="(\w+)"', html_writes(got, last_render(got)[0]))[-4:], ["turn", "goals", "areas", "done"])   # 上の帯に「領域」の表示
        self.assertLess(text.rfind("領域の題"), text.rfind(given(data["done"]["items"][0]["title"])))   # 「領域」の表示は「完了」の表示の前

    def test_an_area_without_moving_asks_shows_that_and_the_last_finished_ask(self) -> None:
        rows = self.rows + [area(R1, 30, title="毎日のレビュー", status="active"), area_link(4, 30.5, self.ids["done"], R1)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual((data["areas"][0]["asks"], given(data["areas"][0]["last_done"])["id"]), ([], self.ids["done"]))   # 下の前提
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        at = text.find("毎日のレビュー")   # 「領域」の表示の見出し（「完了」の表示の行にも領域の札で出るので、最初の所）
        self.assertLess(at, text.find("動いているタスクは無い", at))
        self.assertLess(text.find("動いているタスクは無い", at), text.find("完了のタスク", at))   # 最後に済んだタスクを領域の下に添える

    def test_ask_lines_show_state_title_company_and_the_short_receipt(self) -> None:
        got = browse(self.data)
        _, text = last_render(got)
        for key, state in (("work", "working"), ("wait", "input_required"), ("done", "completed"), ("drop", "canceled"),
                           ("fail", "failed")):
            e = asks_of(self.data)[self.ids[key]]
            self.assertEqual(e["state"], state)   # ログの前提
            self.assertIn(e["title"], text)
            self.assertIn(e["company"], text)
            self.assertIn(self.ids[key][-6:], text)
            self.assertIn(STATE_LABELS[state], text)
        self.assertIn("A と B のどちらを採るか", text)   # 入力待ちの問い
        tags = {}
        for state, label in STATE_LABELS.items():
            found = re.findall(r"(<[^/>]*class=\"[^\"]*badge[^\"]*\"[^>]*>)\s*" + re.escape(label) + r"\s*<", html_writes(got))
            self.assertTrue(found, label)
            tags[state] = found[-1]
        self.assertEqual(len(set(tags.values())), len(STATE_LABELS), tags)   # 状態ごとに別の札（色を分ける class などが違う）

    def test_a_finished_task_with_moving_subtasks_shows_the_lifted_state_and_why(self) -> None:
        P, C = rid(350), rid(351)
        data = projected([ask(P, 1, title="親のタスク"), {**ask(C, 2, title="子のタスク"), "cause": P}, delivered(rid(352), P, 3, [])],
                         now=time.time())
        got = browse(data)
        self.assertEqual(got["errors"], [])
        _, text = last_render(got)
        self.assertIn("サブタスク 進行中 1", text)   # 親の札は進行中に繰り上げ、終わっていないサブタスクの数を札の横に出す
        self.assertIn("このタスク自体は完了", html_writes(got))   # 繰り上げた訳は、乗せると出る字
        self.assertEqual(data["done"]["total"], 0)   # 「完了」の表示には入れない

    def test_the_first_view_is_the_inbox_when_something_waits_and_the_chosen_view_is_kept(self) -> None:
        self.assertEqual(browse(self.data)["body"]["view"], "turn")   # 要対応に物が在れば「要対応」から
        quiet: pagetypes.Page = {**self.data, "turn": {"asks": [], "goals": [], "promote": []}}
        self.assertEqual(browse(quiet)["body"]["view"], "goals")   # 無ければ「目標」から
        got = browse(self.data, storage={"works-dispatch-board:view": "done", "works-dispatch-board:owner": "ai"})
        self.assertEqual((got["body"]["view"], got["body"]["owner"]), ("done", "ai"))   # 覚えた表示と絞り込みで開く
        got = browse(self.data, storage={"works-dispatch-board:view": "nope"})
        self.assertEqual((got["body"]["view"], got["body"]["owner"]), ("turn", "all"))   # 知らない値は捨てる

    def test_goal_rows_show_status_momentum_due_and_the_latest_update_and_the_tree(self) -> None:
        _, text = last_render(browse(self.data))
        for word in ("遠い期限の目標", "要注意", "案が未決のまま 3 日", "手土産の案を 2 つに絞った",
                     "子の目標の題", "作業中のタスク", "子のタスク", "入力待ちのタスク"):
            self.assertIn(word, text)
        self.assertLess(text.rfind("遠い期限の目標"), text.rfind("子の目標の題"))   # 木: 目標の下に子の目標
        self.assertLess(text.rfind("作業中のタスク"), text.rfind("子のタスク"))         # タスクの木: タスクの下に子のタスク

    def test_goals_start_folded_and_the_tree_inside_starts_open(self) -> None:
        # 「目標」の表示は目標を畳んだ 1 行で並べ、押した目標だけ開く。開いた中の子の目標とタスクの木は開いて出す（設計 2026-12-06 の 9.4。
        # タスク efe122）。子の目標を畳みの在る形（details）で描かせるため、子の目標にもタスクを 1 件結ぶ
        rows = self.rows + [ask(rid(398), 21, company="co-child", title="子の目標のタスク"), link(4, 21.5, rid(398), self.G["child"])]
        got = browse(projected(rows, now=time.time(), read=self.read))
        step, _ = last_render(got)
        h = html_writes(got, step)
        def tag(key: str) -> str:
            m = re.search(r"<details\b[^>]*data-key=\"" + re.escape(key) + r"\"[^>]*>", h)
            self.assertIsNotNone(m, key)
            return given(m).group(0)
        for k in ("far", "ai"):
            self.assertNotRegex(tag(f"all:g:{self.G[k]}"), r"\sopen\b")
        for key in (f"all:g:{self.G['child']}", f"all:a:{self.ids['work']}"):
            self.assertRegex(tag(key), r"\sopen\b")

    def test_areas_start_folded_like_goals_and_the_tree_inside_starts_open(self) -> None:
        # 「領域」の表示も、目標と同じ畳みの種類（FOLDS の group）で領域を畳んだ 1 行で並べ、押した領域だけ開く。開いた中のタスクの木は
        # 開いて出す。「領域未設定」も同じ。畳んだ行に、最後に済んだのは何日前かを出す（タスク 76933f）
        top, sub = rid(396), rid(397)
        rows = self.rows + [area(R1, 30, title="動いている領域", status="active"), area(R2, 31, title="毎日のレビュー", status="active"),
                            ask(top, 32, title="領域の親のタスク"), {**ask(sub, 33, title="領域の子のタスク"), "cause": top},
                            area_link(4, 34, top, R1), area_link(5, 35, self.ids["done"], R2)]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertEqual([len(x["asks"]) for x in data["areas"]], [1, 0])   # 下の前提: R1 に木が 1 本、R2 は動いているタスクが無い
        self.assertTrue(data["unsorted"])
        got = browse(data)
        self.assertEqual(got["errors"], [])
        step, text = last_render(got)
        h = html_writes(got, step)
        def tag(key: str) -> str:
            m = re.search(r"<details\b[^>]*data-key=\"" + re.escape(key) + r"\"[^>]*>", h)
            self.assertIsNotNone(m, key)
            return given(m).group(0)
        for key in (f"areas:area:{R1}", f"areas:area:{R2}", "areas:area:none"):
            self.assertNotRegex(tag(key), r"\sopen\b")
        self.assertRegex(tag(f"all:a:{top}"), r"\sopen\b")
        self.assertIn("領域の子のタスク", text)   # 畳んでも中身は描いておく
        self.assertRegex(text, r"毎日のレビュー\s+0\s+済み \d+ 日前")   # 畳んだ行（題・木の数）に最後に済んだ時期

    def test_due_dates_are_coloured_when_overdue_or_within_seven_days(self) -> None:
        got = browse(self.data)
        step, _ = last_render(got)
        h = html_writes(got, step)
        titles = ["遠い期限の目標", "近い期限の目標", "過ぎた期限の目標"]   # order の順に「目標」の表示に並ぶ（その後に AI の目標）
        starts = [h.rfind(t) for t in titles]
        self.assertTrue(all(s >= 0 for s in starts), starts)
        ends = starts[1:] + [h.find("AI の目標の題", starts[-1])]
        classes = [set(re.findall(r"""class\s*=\s*["']([^"']*)""", h[s:e])) for s, e in zip(starts, ends)]
        tokens = [{c for v in cs for c in v.split()} for cs in classes]
        soon, over = tokens[1] - tokens[0], tokens[2] - tokens[0]
        self.assertTrue(soon, tokens)   # 7 日以内の期限には、遠い期限に無い印（amber）
        self.assertTrue(over, tokens)   # 過ぎた期限には、遠い期限に無い印（赤）
        self.assertNotEqual(soon, over)

    def test_tracking_and_done_sections_render_their_contents_and_more_when_the_projection_has_more(self) -> None:
        rows = list(self.rows)
        for k in range(DONE_LIMIT + 5):
            i = rid(500 + k)
            rows += [ask(i, 100 + 2 * k, title=f"完了したタスク{k:02d}"), delivered(rid(700 + k), i, 101 + 2 * k, [])]
        data = projected(rows, now=time.time(), read=self.read)
        self.assertGreater(data["done"]["total"], len(data["done"]["items"]))
        _, text = last_render(browse(data))
        self.assertIn("AI の目標の題", text)   # 畳んでも中身は 2 と同じ形で描く
        self.assertIn("AI の目標のタスク", text)
        self.assertIn(MORE, text)
        newest, older = f"完了したタスク{DONE_LIMIT + 4:02d}", f"完了したタスク{DONE_LIMIT + 3:02d}"
        self.assertLess(text.find(newest), text.find(older))   # 新しい順
        _, few = last_render(browse(self.data))
        self.assertNotIn(MORE, few)   # 全部出せていれば出さない

    def test_projected_text_is_escaped(self) -> None:
        bad = "<img src=x onerror=alert(1)>"
        rows = self.rows + [ask(rid(600), 30, company="<b>co</b>", title=bad),
                            {"id": rid(600), "kind": "waiting", "at": 31, "why": "<i>why</i>"},
                            {"id": rid(601), "kind": G.UPDATE, "goal": self.G["far"], "at": 32, "summary": "<u>sum</u>", "by": "相談"}]
        data = projected(rows, now=time.time(), read=self.read)
        got = browse(data)
        h = html_writes(got)
        for raw in (bad, "<b>co</b>", "<i>why</i>", "<u>sum</u>"):
            self.assertNotIn(raw, h)        # HTML として入れない
            self.assertIn(raw, shown(got))  # 字としては出す
        self.assertEqual(got["errors"], [])

    def test_an_update_event_redraws_with_the_new_projection(self) -> None:
        new = rid(610)
        later = projected(self.rows + [ask(new, 40, title="あとから来たタスク")], now=time.time(), read=self.read)
        got = browse(self.data, [later])
        self.assertNotIn("あとから来たタスク", shown(got, 0))
        self.assertIn("あとから来たタスク", shown(got, 1))

    def test_clicking_a_receipt_opens_its_texts_in_the_page(self) -> None:
        r = self.ids["done"]
        texts = {r: {"id": r, "texts": [{"kind": "ask", "id": r, "at": 14, "path": "/i/a.md", "text": "タスクの本文 <script>x()</script>"},
                                        {"kind": "deliver", "id": rid(392), "at": 15, "path": "/i/d.md", "text": "結果報告の全文"}]}}
        got = browse(self.data, texts=texts, click=r)
        step = len([self.data])   # クリックは update の後の回
        self.assertIn(("GET", f"text?id={r}"), {(q["method"], q["url"].split("/")[-1]) for q in got["requests"]})
        after = shown(got, step)
        self.assertIn("タスクの本文 <script>x()</script>", after)   # 字のまま出す
        self.assertIn("結果報告の全文", after)
        self.assertNotIn("<script>x()</script>", html_writes(got, step))
        self.assertEqual(got["navigations"], [])   # ページを移らない
        self.assertEqual(got["errors"], [])

    def test_answer_buttons_appear_on_owner_questions_only_with_the_page_key(self) -> None:
        wait = next(a for a in self.data["turn"]["asks"] if a["id"] == self.ids["wait"])
        qid = wait["questions"][0]["id"]
        without = browse(self.data)
        self.assertNotIn("data-answer=", html_writes(without))
        got = browse(self.data, key="k" * 43)
        self.assertEqual(got["errors"], [])
        self.assertIn(f'data-answer="{html.escape(qid)}" data-ask="{self.ids["wait"]}"', html_writes(got))
        self.assertEqual({r["method"] for r in got["requests"]} - {"GET"}, set())   # 押すまでは書き込まない

    def test_the_panel_shows_the_preview_and_keeps_the_source(self) -> None:
        r = self.ids["done"]
        source = "## 結論\n- 箇条 <b>x</b>"
        preview = mdview.render(source)
        texts = {r: {"id": r, "texts": [{"kind": "ask", "id": r, "at": 14, "path": "/i/a.md", "text": source, "html": preview}]}}
        got = browse(self.data, texts=texts, click=r)
        h = html_writes(got, len([self.data]))
        self.assertIn(preview, h)   # board.py が作ったプレビューをそのまま入れる
        self.assertIn('<pre class="raw">## 結論\n- 箇条 &lt;b&gt;x&lt;/b&gt;</pre>', h)   # ソースは切り替え用に字のまま持つ
        self.assertEqual(got["errors"], [])
        self.assertIn('data-text-view="md"', board.page_template())   # 「プレビュー｜ソース」の切り替え


if __name__ == "__main__":
    unittest.main()
