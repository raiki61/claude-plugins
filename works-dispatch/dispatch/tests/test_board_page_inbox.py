"""持ち主の TODO のダッシュボードのページ（templates/board.html に templates/board/*.js を差し込んだ物）を偽のブラウザー（tests/board_page.js。node）で動かす試験のうち、知らせ（通知・覚えた値。PageNotices）とお知らせ（受信箱。PageInbox）。"""

from __future__ import annotations

import json
import re
import time
import typing
import unittest
from .board_cases import rid, R1, area, area_link, ask, delivered, gone, NODE, BANNER, INBOX_EMPTY, INBOX_STATE, VIEW_STATE, browse, html_writes, shown, projected, inbox_part, plain

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow
    from .browsertypes import Browsed


@unittest.skipUnless(NODE, "node が無い")
class PageNotices(unittest.TestCase):
    """知らせ（設計 5「知らせ」）: タスクが新しく入力待ちか完了になった時に 1 度だけ。最初に開いた時に既にその状態の物は知らせない。
    知らせた鍵は localStorage に覚え、開き直しても 2 度知らせない。通知が許されていなければ Notification を作らない。"""

    def setUp(self) -> None:
        self.x = {k: rid(n) for n, k in enumerate(["wait0", "done0", "work", "later", "wait1", "new", "fail"], 800)}
        x = self.x
        self.before: list[LogRow] = [ask(x["wait0"], 1, title="前から入力待ち"), {"id": x["wait0"], "kind": "waiting", "at": 2, "why": "答え"},
                       ask(x["done0"], 3, title="前から完了"), delivered(rid(890), x["done0"], 4, []),
                       ask(x["work"], 5, title="ずっと作業中"), ask(x["later"], 6, title="あとで完了になるタスク"),
                       ask(x["wait1"], 7, title="あとで入力待ちになるタスク")]
        self.after = self.before + [delivered(rid(891), x["later"], 8, []),
                                    {"id": x["wait1"], "kind": "waiting", "at": 9, "why": "答え"},
                                    ask(x["new"], 10, title="新しい作業中"), *gone(x["fail"], 11, title="新しい失敗")]
        self.d0, self.d1 = projected(self.before), projected(self.after)

    def notified_titles(self, got: Browsed) -> list[str]:
        texts = [n["title"] + "\n" + n["body"] for n in got["notifications"]]
        return sorted(t for t in ("前から入力待ち", "前から完了", "ずっと作業中", "あとで完了になるタスク", "あとで入力待ちになるタスク",
                                  "新しい作業中", "新しい失敗") if any(t in s for s in texts))

    def test_the_first_load_notifies_nothing_and_later_changes_once(self) -> None:
        got = browse(self.d0, [self.d1, self.d1, self.d0, self.d1])
        self.assertEqual(got["errors"], [])
        after = got["notificationsAfter"]   # [読み込んだ後, つないだ直後の update, d1, d1, d0, d1]
        self.assertEqual(after[:2], [0, 0])   # 最初に開いた時に既に入力待ち・完了の物は知らせない
        self.assertEqual(after[2], 2)         # 新しく完了・入力待ちになった 2 件だけ（作業中・失敗は知らせない）
        self.assertEqual(after[3:], [2, 2, 2])   # 描き直し・戻って再び同じ状態でも 2 度知らせない
        self.assertEqual(self.notified_titles(got), sorted(["あとで完了になるタスク", "あとで入力待ちになるタスク"]))

    def test_notified_keys_survive_reopening_the_page(self) -> None:
        first = browse(self.d0, [self.d1])
        self.assertEqual(first["notificationsAfter"][-1], 2)
        stored = "\n".join(first["storage"].values())
        for key in (f"{self.x['later']}:completed", f"{self.x['wait1']}:input_required"):
            self.assertIn(key, stored)   # 知らせた鍵（タスク番号と状態）を localStorage に覚える
        again = browse(self.d0, [self.d1], storage=first["storage"])   # 別のタブ・開き直しで、古い JSON から始まっても
        self.assertEqual(again["notificationsAfter"][-1], 0)

    def test_a_lifted_state_is_told_by_the_subtask_and_completion_waits_for_the_whole_tree(self) -> None:
        P, C = rid(880), rid(881)
        rows: list[LogRow] = [ask(P, 1, title="親のタスク"), {**ask(C, 2, title="子のタスク"), "cause": P}, delivered(rid(882), P, 3, [])]
        wait = rows + [{"id": C, "kind": "waiting", "at": 4, "why": "答え"}]
        end = wait + [delivered(rid(883), C, 5, [])]
        got = browse(projected(rows), [projected(wait), projected(end)])
        self.assertEqual(got["errors"], [])
        # [読み込んだ後, つないだ直後の update, 子が回答待ち, 子が完了]。親の報告が届いても知らせず、子が回答待ちになったら子だけを
        # 知らせ（親の札も回答待ちに繰り上がるが、親では知らせない）、子が完了して木の全部が終わったら親と子の完了を知らせる
        self.assertEqual(got["notificationsAfter"], [0, 0, 1, 3])
        self.assertIn("子のタスク", got["notifications"][0]["body"])

    def test_without_permission_no_browser_notification_is_made(self) -> None:
        for permission in ("denied", "default"):
            got = browse(self.d0, [self.d1], permission=permission)
            self.assertEqual(got["errors"], [], permission)
            self.assertEqual(got["notifications"], [], permission)   # 許されていなければページの中の帯で知らせる
            self.assertIn(BANNER + " 2 件", shown(got), permission)   # 帯は件数の 1 行（並べると作業の多い日に伸びる。タスク 390056）

    def test_turned_off_it_tells_nothing_and_does_not_burst_when_turned_on(self) -> None:
        # 通知をオフにしたページ（localStorage の works-dispatch-board:notice が off）は、ブラウザーの通知も帯も出さない
        off = {"works-dispatch-board:notice": "off"}
        for permission in ("granted", "denied", "default"):
            got = browse(self.d0, [self.d1], permission=permission, storage=off)
            self.assertEqual(got["errors"], [], permission)
            self.assertEqual(got["notifications"], [], permission)
            self.assertNotIn(BANNER, shown(got), permission)
        # オフの間に変わった物も知らせた物として覚え、オンに戻して開き直しても、まとめて知らせない
        stored = "\n".join(got["storage"].values())
        for key in (f"{self.x['later']}:completed", f"{self.x['wait1']}:input_required"):
            self.assertIn(key, stored)
        again = browse(self.d0, [self.d1], storage=got["storage"] | {"works-dispatch-board:notice": "on"})
        self.assertEqual(again["notificationsAfter"][-1], 0)
        # オンに戻した後に変わった物は知らせる。覚えた値が壊れていればオン（前の振る舞い）
        later = projected(self.after + [delivered(rid(892), self.x["work"], 12, [])])
        for value in ("on", "nope"):
            got = browse(self.d1, [later], storage={"works-dispatch-board:notice": value})
            self.assertEqual(got["notificationsAfter"][-1], 1, value)


@unittest.skipUnless(NODE, "node が無い")
class PageInbox(unittest.TestCase):
    """お知らせ（受信箱。docs/specs/2026-12-06-board-look-design.md の 10。タスク 390056）: 初めて開いたときに在った物は出さず、後に届いた物を
    貯める。完了は目標か領域ごとに 1 行に束ねる。既読（前に開いたときに見た物）は点を外して区切りの下へ寄せ、済みは出さない。上の帯の数は未読の数。
    印を進める（離れたとき）・「全部済みにする」は、偽のブラウザーがタブを隠せず、そのボタンも押せないので、実物のブラウザーで確かめた。"""

    def setUp(self) -> None:
        now = time.time()
        self.x = x = {k: rid(n) for n, k in enumerate(["a", "b", "c", "w"], 700)}
        self.base = [area(R1, now - 900, title="工場", status="active"),
                     ask(x["a"], now - 800, title="一つ目の完了"), area_link(1, now - 800, x["a"], R1),
                     ask(x["b"], now - 700, title="二つ目の完了"), area_link(2, now - 700, x["b"], R1),
                     ask(x["c"], now - 600, title="別の完了"), ask(x["w"], now - 500, title="答えを待つタスク")]
        self.after = self.base + [delivered(rid(791), x["a"], now - 400, []), delivered(rid(792), x["b"], now - 300, []),
                                  delivered(rid(793), x["c"], now - 200, []), {"id": x["w"], "kind": "waiting", "at": now - 100, "why": "どちらにするか"}]
        # 前の JSON は出来事より前に作った物（ページは、初めて開いたときに受けた JSON の時刻より後の出来事を貯める）
        self.d0, self.d1 = projected(self.base, now=now - 450), projected(self.after, now=now)
        self.assertEqual(len(self.d1["inbox"]), 4)   # 下の前提

    def test_what_was_there_at_the_first_open_is_not_shown(self) -> None:
        got = browse(self.d1)
        self.assertEqual(got["errors"], [])
        self.assertIn(INBOX_EMPTY, plain(inbox_part(got)))
        self.assertIsInstance(json.loads(got["storage"][INBOX_STATE])["since"], (int, float))   # 初めて開いた時刻を覚える

    def test_later_notices_pile_up_and_completions_are_grouped(self) -> None:
        got = browse(self.d0, [self.d1], storage={VIEW_STATE: "inbox"})
        self.assertEqual(got["errors"], [])
        text = plain(inbox_part(got))
        self.assertIn("工場: 2 件完了", text)   # 同じ領域の完了は 1 行に束ねる
        self.assertIn("領域未設定: 1 件完了", text)
        self.assertIn("答えを待つタスク", text)   # 回答待ちは 1 件ずつ、待っている理由を添えて
        self.assertIn("どちらにするか", text)
        self.assertNotIn(INBOX_EMPTY, text)
        nav = re.findall(r'<button data-tab="inbox"[^>]*>[^<]*<span class="n">(\d+)</span>', html_writes(got))
        self.assertEqual(nav[-1], "4")   # 上の帯の「お知らせ」は未読の数
        self.assertIn('data-tab="inbox" aria-pressed="true" class="hot"', html_writes(got))

    def test_seen_notices_sit_below_and_cleared_ones_are_gone(self) -> None:
        x = self.x
        marks = {f"{x['a']}:completed": 1, f"{x['c']}:completed": 2}   # 1 は既読、2 は済み
        got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        text = plain(part)
        self.assertNotIn("別の完了", text)   # 済みは出さない（「完了」の表示には残る）
        self.assertNotIn("領域未設定", text)
        self.assertIn("工場: 2 件完了", text)
        self.assertIn("新着 1", text)   # 束の中の、前に見ていない物の数
        self.assertLess(text.index("二つ目の完了"), text.rindex("一つ目の完了"))   # 束の中も未読が上
        self.assertRegex(part, r'<div class="leaf seen">(?:(?!<div class="leaf).)*一つ目の完了')   # 既読の行は点の無い seen の行
        nav = re.findall(r'<button data-tab="inbox"[^>]*>[^<]*<span class="n">(\d+)</span>', html_writes(got))
        self.assertEqual(nav[-1], "2")   # 未読は二つ目の完了と回答待ち

    def test_unread_has_a_dot_and_seen_ones_sit_under_a_divider(self) -> None:
        # 未読は左の点（読み上げには「未読」の字）、既読は点が無く「前に開いたときに見た物」の区切りの下（タスク 6fb9fb。前は透かして薄くした
        # だけで、未読の印が無かった）。行に状態の札は出さない（種類はカードの見出しで分かる）
        x = self.x
        marks = {f"{x['a']}:completed": 1, f"{x['c']}:completed": 1}
        got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        self.assertRegex(part, r'<div class="leaf"><span class="row"><span class="lead"><span class="dot"[^>]*></span><span class="sr">未読</span>'
                               r'(?:(?!<div class="leaf).)*二つ目の完了')
        self.assertRegex(part, r'<div class="leaf seen"><span class="row"><span class="lead"></span>(?:(?!<div class="leaf).)*一つ目の完了')
        self.assertNotIn('class="badge', part)
        done = part[part.index("完了したタスク"):]
        self.assertLess(done.index("工場"), done.index("前に開いたときに見た物"))   # 未読の在る束が上、全部既読の束は区切りの下
        self.assertLess(done.index("前に開いたときに見た物"), done.index("領域未設定"))

    def test_the_inbox_tab_is_purple_only_when_an_unread_wait_is_in_it(self) -> None:
        x = self.x
        cases = {"hot": {}, "fresh": {f"{x['w']}:input_required:wait": 1}}   # 未読に回答待ちが在れば紫、完了だけなら色の無い地
        for cls, marks in cases.items():
            got = browse(self.d1, storage={INBOX_STATE: json.dumps({"since": 0, "marks": marks})})
            self.assertEqual(got["errors"], [], cls)
            last = re.findall(r'<button data-tab="inbox"[^>]*>', html_writes(got))[-1]
            self.assertIn(f'class="{cls}"', last)

    def test_an_open_group_shows_five_first_and_the_rest_by_more(self) -> None:
        now = time.time()
        many = [rid(n) for n in range(720, 727)]
        rows = [area(R1, now - 900, title="工場", status="active")]
        for n, i in enumerate(many):
            rows += [ask(i, now - 800 + n, title=f"完了 {n}"), area_link(10 + n, now - 800 + n, i, R1)]
        after = rows + [delivered(rid(800 + n), i, now - 400 + n, []) for n, i in enumerate(many)]
        got = browse(projected(rows, now=now - 450), [projected(after, now=now)], storage={VIEW_STATE: "inbox"})
        self.assertEqual(got["errors"], [])
        part = inbox_part(got)
        self.assertIn("工場: 7 件完了", plain(part))
        self.assertEqual(part.count("さらに表示（残り 2 件）"), 1)
        self.assertEqual(part.count('<span class="title" title="完了 '), 5)   # 開いた中の行は 5 行

    def test_the_empty_inbox_points_to_where_the_tasks_are(self) -> None:
        got = browse(self.d1)
        part = inbox_part(got)
        self.assertIn('<button data-tab="turn">要対応</button>に 1 件', part)   # 回答待ちのタスクが 1 件（上の帯の「要対応」と同じ数）
        self.assertIn('<button data-tab="done">完了</button>に残る', part)

    def test_broken_stored_marks_start_over(self) -> None:
        for value in ("{", "[]", '{"since": "x", "marks": []}'):
            got = browse(self.d1, storage={INBOX_STATE: value})
            self.assertEqual(got["errors"], [], value)
            self.assertIn(INBOX_EMPTY, plain(inbox_part(got)), value)   # 初めて開いたときと同じ


if __name__ == "__main__":
    unittest.main()
