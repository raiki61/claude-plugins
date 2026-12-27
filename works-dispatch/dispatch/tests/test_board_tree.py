"""持ち主の TODO のダッシュボード（docs/board.md・docs/specs/2026-12-05-goals-board-design.md の 5）のうち、目標・領域の木と結んだタスクの木、「要対応」「領域ごと」「完了」のセクションの射影（board.model）の試験。ログは一時のフォルダの本物。"""

from __future__ import annotations

import json
import typing
import unittest
from taskcore.ids import AskId
from taskcore.logs import InboxDir
from . import schemacheck
import boardview
from taskcore import ledger
from taskcore import goal as G
from taskcore.views import DONE_LIMIT, SCHEMA
from .board_cases import A, B, D1, D2, G1, G2, G3, G4, G5, NOW, rid, goal, link, R1, R2, area, area_link, GOALS, ask, delivered, gone, CHOOSE, run, ids, asks_of, goal_in, summary_text
from .typed import given

if typing.TYPE_CHECKING:
    from taskcore.pagetypes import AskEntry, Page
    from taskcore.viewtypes import LogRow


class Trees(unittest.TestCase):
    """目標に結んだタスク（goal_link の行）は、その目標の項目の下に、タスクの木（子と続き）付きで出る（設計 1 goal_link・5 の 2）。"""

    def test_linked_asks_hang_under_their_goal_with_their_tree(self) -> None:
        C, E = rid(3), rid(4)
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G3), {**ask(B, 6), "cause": A}, ask(C, 7), ask(E, 8),
                        link(2, 9, C, G4), delivered(rid(9), C, 10, [])]
        got = run(rows)
        self.assertEqual(ids(got["goals"]), [G1])   # 閉じた目標（G4）は「目標」のセクションに出さない
        g1 = got["goals"][0]
        self.assertEqual(g1["asks"], [])
        self.assertEqual(ids(g1["children"]), [G3, G2])   # 子の目標は全部の状態。並びは期限の在る物が先（G.sort_key）
        g3 = g1["children"][0]
        self.assertEqual(ids(g3["asks"]), [A])   # 子の目標に結んだタスクは、親でなくその子の目標の下
        self.assertEqual(ids(g3["asks"][0]["children"]), [B])
        self.assertEqual(g3["children"], [])   # 目標は 2 段まで
        self.assertEqual(ids(got["unsorted"]), [E])   # 結んでいないルートのタスクだけ
        done = {(i["type"], i["id"]) for i in got["done"]["items"]}
        self.assertTrue({("goal", G4), ("goal", G2), ("ask", C)} <= done, done)

    def test_a_child_linked_to_another_goal_goes_there(self) -> None:
        rows = GOALS + [goal(G5, 4.5, title="別の目標", source="owner", by="owner"), ask(A, 5), link(1, 5.5, A, G1),
                        {**ask(B, 6), "cause": A}, link(2, 6.5, B, G5)]
        got = run(rows)
        g1, g5 = goal_in(got["goals"], G1), goal_in(got["goals"], G5)
        self.assertEqual(ids(given(g1)["asks"]), [A])
        self.assertEqual(given(g1)["asks"][0]["children"], [])   # 子の自分の結びが、親のタスクからの木より先（2 度出さない）
        self.assertEqual(ids(given(g5)["asks"]), [B])

    def test_a_linked_child_on_the_same_goal_stays_under_its_parent(self) -> None:
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G1), {**ask(B, 6), "cause": A}, link(2, 6.5, B, G1)]
        g1 = goal_in(run(rows)["goals"], G1)
        self.assertEqual(ids(given(g1)["asks"]), [A])
        self.assertEqual(ids(given(g1)["asks"][0]["children"]), [B])

    def test_a_loop_through_follows_stops(self) -> None:
        # B は A の子で、B の結果報告の未解決の質問の担当者が A（B の続きが A）: 木が輪になっても、たどったタスクで止める
        back: LogRow = {"id": D1, "kind": "deliver", "ask": B, "at": 7, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": A, "ask": A}]}
        rows: list[LogRow] = GOALS + [ask(A, 5), link(1, 5.5, A, G1), {**ask(B, 6), "cause": A}, back]
        got = run(rows)
        a = given(goal_in(got["goals"], G1))["asks"][0]
        self.assertEqual(ids(a["children"]), [B])
        self.assertEqual(a["children"][0]["children"], [])
        json.dumps(got, ensure_ascii=False)


class Goals(unittest.TestCase):
    def test_owner_goals_are_ordered_and_carry_the_latest_update(self) -> None:
        X, Y, Z, W, P, Q, R = (f"g-{n:06x}" for n in range(0xa00001, 0xa00008))
        rows: list[LogRow] = [goal(W, 0.5, title="w", source="owner"),
                goal(X, 1, title="x", source="owner", order=2, momentum="at_risk", momentum_note="案が未決のまま 3 日"),
                goal(Y, 2, title="y", source="owner", order=1),
                goal(Z, 3, title="z", source="owner", due="2026-12-03"),
                goal(P, 4, title="p", source="owner", status="paused"),
                goal(Q, 5, title="q", source="owner", status="completed"),
                goal(R, 6, title="r", source="ai"),
                {"id": AskId(rid(201)), "kind": G.UPDATE, "goal": X, "at": 7, "summary": "一つ目", "by": "相談"},
                {"id": AskId(rid(202)), "kind": G.UPDATE, "goal": X, "at": 8, "summary": "二つ目", "by": "相談"}]
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        got = run(rows)
        self.assertEqual(ids(got["goals"]), [Y, X, Z, W, P])   # order → due → 立てた順。閉じた物と AI の物は出さない
        x = goal_in(got["goals"], X)
        self.assertEqual((given(x)["title"], given(x)["status"], given(x)["momentum"], given(x)["momentum_note"], given(x)["source"]),
                         ("x", "active", "at_risk", "案が未決のまま 3 日", "owner"))
        self.assertEqual(given(given(x)["latest_update"])["summary"], "二つ目")
        self.assertIsNone(given(goal_in(got["goals"], Y))["latest_update"])
        self.assertEqual((got["tracking"]["count"], ids(got["tracking"]["goals"])), (1, [R]))


class Turn(unittest.TestCase):
    """「要対応」（設計 5 の「欄」の 1）: 入力待ちのタスク・期限が 7 日以内か過ぎた開いている持ち主の目標・目標に上げる候補。"""

    def test_owner_goals_due_within_seven_days_or_overdue(self) -> None:
        T = [f"g-{n:06x}" for n in range(0xb00001, 0xb00008)]
        rows = [goal(T[0], 1, source="owner", due="2026-12-08"),                    # ちょうど 7 日後
                goal(T[1], 2, source="owner", due="2026-12-09"),                    # 8 日後
                goal(T[2], 3, source="owner", due="2026-11-20"),                    # 過ぎた
                goal(T[3], 4, source="owner", due="2026-12-02", status="completed"),
                goal(T[4], 5, source="owner"),                                      # 期限なし
                goal(T[5], 6, source="owner", parent=T[4], due="2026-12-04"),       # 子の目標も入る
                goal(T[6], 7, source="ai", due="2026-12-02")]                       # AI の物は入らない
        got = run(rows)
        self.assertEqual(sorted(ids(got["turn"]["goals"])), sorted([T[0], T[2], T[5]]))

    def test_input_required_asks_from_a_goal_or_none(self) -> None:
        C = rid(3)
        rows = GOALS + [ask(A, 5), link(1, 5.5, A, G1), {"id": A, "kind": "waiting", "at": 6, "why": "答え"},
                        ask(B, 7), {"id": B, "kind": "waiting", "at": 8, "why": "答え", "parked": True},
                        ask(C, 9), link(2, 9.5, C, G1), delivered(D1, C, 10, [])]
        got = run(rows)
        self.assertEqual(sorted(ids(got["turn"]["asks"])), sorted([A, B]))
        self.assertEqual(ids(given(goal_in(got["goals"], G1))["asks"]), [A, C])   # 目標の木にも出る
        self.assertEqual(ids(got["unsorted"]), [B])

    def test_promotion_candidates_are_ai_goals_with_three_asks_or_more(self) -> None:
        P1, P2, P3, O1 = "g-c00001", "g-c00002", "g-c00003", "g-c00004"
        rows = [goal(P1, 1, title="三件", source="ai"), goal(P2, 2, title="二件", source="ai"),
                goal(P3, 3, title="閉じた", source="ai", status="completed"), goal(O1, 4, title="持ち主", source="owner")]
        n = 10
        for gid, count in ((P1, 3), (P2, 2), (P3, 3), (O1, 3)):
            root = rid(n)
            rows += [ask(root, n), link(n // 10, n + 0.5, root, gid)]
            for k in range(1, count):
                rows.append({**ask(rid(n + k), n + k), "cause": root})
            n += 10
        got = run(rows)
        self.assertEqual([(p["id"], p["count"]) for p in got["turn"]["promote"]], [(P1, 3)])
        self.assertEqual((got["tracking"]["count"], sorted(ids(got["tracking"]["goals"]))), (2, sorted([P1, P2])))


class Heads(unittest.TestCase):
    """目標の木に出ないタスクの木の頭（領域の無いログでは、みな unsorted に出る。領域で束ねるのは Areas）。"""

    def test_unlinked_roots_that_are_not_completed_or_canceled_newest_first(self) -> None:
        E, F, H, I, K, L = (rid(n) for n in range(1, 7))
        R = rid(7)
        rows = GOALS + [ask(E, 8), *gone(F, 9), ask(H, 3), {"id": H, "kind": "withdrawn", "at": 4},
                        ask(I, 5), delivered(D1, I, 6, []), {**ask(K, 10), "cause": E}, ask(L, 11), link(1, 11.5, L, G1),
                        ask(R, 12, status="failed")]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [F, E])   # 失敗は残す。子（K）と結んだタスク（L）と、出したときに断られたタスク（R）は出さない
        self.assertEqual(ids(got["unsorted"][1]["children"]), [K])
        self.assertEqual(asks_of(got)[R]["state"], "canceled")   # 断られたタスクは取り消しで「完了」の側に出る（タスク 2816d3）
        self.assertIn(R, [i["id"] for i in got["done"]["items"]])

    def test_open_asks_under_a_closed_top_goal_move_to_the_heads(self) -> None:
        E, F, H = (rid(n) for n in range(1, 4))
        rows = GOALS + [ask(E, 8), link(1, 8.5, E, G4), ask(F, 9), link(2, 9.5, F, G2), ask(H, 10), link(3, 10.5, H, G4),
                        delivered(D1, H, 11, [])]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [E])   # 閉じた一番上（G4）のタスクは単発に出る。完了（H）は出さない
        self.assertNotIn(E, {a["id"] for g in got["goals"] for a in g["asks"]})
        self.assertIn(F, asks_of(got))   # 閉じた子の目標（G2）でも、一番上（G1）が開いていれば木に出る
        self.assertNotIn(F, ids(got["unsorted"]))

    def test_the_tree_of_an_ask_moved_to_the_heads_keeps_its_children(self) -> None:
        E, K, M, N = (rid(n) for n in range(1, 5))
        rows = GOALS + [ask(E, 8), link(1, 8.5, E, G4), {**ask(K, 9), "cause": E},
                        ask(M, 10), link(2, 10.5, M, G3), {**ask(N, 11), "cause": M}, link(3, 11.5, N, G4)]
        got = run(rows)
        self.assertEqual(ids(got["unsorted"]), [N, E])   # 開いた目標（G3）のタスクの子でも、閉じた目標（G4）に結んだ N は単発の頭に出る
        self.assertEqual(ids(got["unsorted"][1]["children"]), [K])   # 閉じた目標から移したタスクの子は、その木に付いて出る

    def test_a_finished_ask_with_a_moving_child_stays_the_head(self) -> None:
        E, K = rid(1), rid(2)
        got = run(GOALS + [ask(E, 8), delivered(D1, E, 9, []), {**ask(K, 10), "cause": E}])
        self.assertEqual(ids(got["unsorted"]), [E])   # 結果報告の来た E も、下の K が動いている間は木の頭に出し、K を木に付ける
        self.assertEqual(ids(got["unsorted"][0]["children"]), [K])
        self.assertEqual(got["unsorted"][0]["state"], "working")

    def test_a_moving_ask_under_a_finished_one_in_a_closed_goal_becomes_a_head(self) -> None:
        E, K = rid(1), rid(2)
        got = run(GOALS + [ask(E, 8), link(1, 8.5, E, G1), delivered(D1, E, 9, []), {**ask(K, 10), "cause": E}, link(2, 10.5, K, G4)])
        self.assertEqual(ids(got["unsorted"]), [K])   # 親が開いた目標の木に出て、K だけが閉じた目標に結ばれていれば、K を頭に出す
        self.assertEqual(given(goal_in(got["goals"], G1))["asks"][0]["state"], "working")   # 親の札は、目標をまたいでも下から繰り上げる

    def test_a_moving_ask_below_a_finished_one_under_a_moving_root_is_drawn_once(self) -> None:
        A_, B_, C_ = rid(1), rid(2), rid(3)
        got = run(GOALS + [ask(A_, 8), {**ask(B_, 9), "cause": A_}, delivered(D1, B_, 10, []), {**ask(C_, 11), "cause": B_}])
        self.assertEqual(ids(got["unsorted"]), [A_])   # C は A の木の中（完了した B の下）に 1 度だけ出て、頭には出ない
        self.assertEqual(ids(got["unsorted"][0]["children"][0]["children"]), [C_])


class Areas(unittest.TestCase):
    """目標の木に出ないタスクの木の頭を、領域（設計 10）ごとに束ねる。領域はタスクの木で子へ広がり、領域へ移した目標に結んだタスクは移した先に入る。"""

    def test_heads_are_grouped_by_area_in_order_and_the_rest_stay_unsorted(self) -> None:
        E, F, H, K = (rid(n) for n in range(1, 5))
        rows = GOALS + [area(R1, 1, title="仕組み", summary="ツール", status="active"), area(R2, 2, title="ノート", order=1, status="active"),
                        ask(E, 8), area_link(1, 8.5, E, R1), {**ask(K, 9), "cause": E},
                        ask(F, 10), area_link(2, 10.5, F, R2), ask(H, 11)]
        got = run(rows)
        self.assertEqual([x["id"] for x in got["areas"]], [R2, R1])   # order の有る方が上
        self.assertEqual((got["areas"][1]["title"], got["areas"][1]["summary"], got["areas"][1]["status"]), ("仕組み", "ツール", "active"))
        self.assertEqual([ids(x["asks"]) for x in got["areas"]], [[F], [E]])
        self.assertEqual(ids(got["areas"][1]["asks"][0]["children"]), [K])
        self.assertEqual(ids(got["unsorted"]), [H])
        found = asks_of(got)
        self.assertEqual((found[E]["area"], found[K]["area"], found[F]["area"], found[H]["area"]), ("仕組み", "仕組み", "ノート", None))

    def test_asks_of_a_goal_moved_to_an_area_go_to_that_area(self) -> None:
        E, F = rid(1), rid(2)
        rows = GOALS + [area(R1, 1, title="仕組み", status="active"), goal(G5, 2, title="仕組みの直し", source="ai", status="active"),
                        ask(E, 8), link(1, 8.5, E, G5), ask(F, 9), link(2, 9.5, F, G1), area_link(3, 9.6, F, R1),
                        goal(G5, 10, moved_to=R1)]
        got = run(rows)
        self.assertIsNone(goal_in(got["tracking"]["goals"], G5))   # 移した目標は目標の一覧から消える
        self.assertEqual(ids(got["areas"][0]["asks"]), [E])
        self.assertIn(F, ids(given(goal_in(got["goals"], G1))["asks"]))   # 目標に結んだタスクは目標の木に出る（領域の札だけ付く）
        self.assertEqual(asks_of(got)[F]["area"], "仕組み")
        self.assertEqual(got["unsorted"], [])

    def test_active_areas_stay_listed_without_moving_asks_and_carry_the_last_finished_one(self) -> None:
        E, F = rid(1), rid(2)   # 毎日のレビューのような続けてやる仕事: その日のタスクが済んでも、領域は一覧から消えない（タスク fc2a90）
        rows = GOALS + [area(R1, 1, title="毎日のレビュー", status="active"), area(R2, 2, title="畳んだ領域", status="archived"),
                        ask(E, 8, title="昨日のレビュー"), area_link(1, 8.5, E, R1), delivered(rid(5), E, 9, []),
                        ask(F, 10, title="今日のレビュー"), area_link(2, 10.5, F, R1), delivered(rid(6), F, 11, [])]
        got = run(rows)
        self.assertEqual([x["id"] for x in got["areas"]], [R1])   # 動いているタスクの無い archived の領域は出さない
        self.assertEqual(got["areas"][0]["asks"], [])
        self.assertEqual((given(got["areas"][0]["last_done"])["id"], given(got["areas"][0]["last_done"])["title"]), (F, "今日のレビュー"))   # 一番遅く閉じた物
        self.assertIsNone(run(GOALS + [area(R1, 1, title="空の領域", status="active")])["areas"][0]["last_done"])

    def test_ai_goals_carry_their_done_when(self) -> None:
        got = run(GOALS + [goal(G5, 2, title="領域を入れる", source="ai", status="active", done_when="main に入る")])
        self.assertEqual(given(goal_in(got["tracking"]["goals"], G5))["done_when"], "main に入る")


class Rollup(unittest.TestCase):
    """木の状態（設計 5「木の状態」。タスク c4776f）: 自分は完了・取り消しでも、木の下（子と続き。孫から先も）に完了・取り消しでないタスクが
    在れば、札（項目の state）は下の状態を入力待ち → 作業中 → 失敗 の順で繰り上げ、「完了」に入れない。自分の状態は own に残す。"""

    def setUp(self) -> None:
        self.P, self.C, self.K, self.F = rid(1), rid(2), rid(3), rid(4)

    def entry(self, got: Page, i: AskId) -> AskEntry:
        return asks_of(got)[i]

    def test_a_delivered_parent_with_a_working_child_is_working_and_not_done(self) -> None:
        P, C = self.P, self.C
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, delivered(D1, P, 3, [])])
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"], e["key"]), ("working", "completed", {"working": 1}, f"{P}:working"))
        self.assertNotIn(P, {i["id"] for i in got["done"]["items"]})
        self.assertEqual(ids(got["unsorted"]), [P])
        self.assertEqual(self.entry(got, C)["below"], {})   # 自分が完了でないタスクは繰り上げない

    def test_a_parent_whose_children_are_all_finished_is_done_at_the_last_close(self) -> None:
        P, C, K = self.P, self.C, self.K
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, {**ask(K, 3), "cause": P}, delivered(D1, P, 4, []),
                   delivered(D2, C, 5, []), {"id": K, "kind": "withdrawn", "at": 6}])
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"], e["key"]), ("completed", "completed", {}, f"{P}:completed"))
        self.assertEqual(got["unsorted"], [])
        at = {i["id"]: i["at"] for i in got["done"]["items"]}
        self.assertEqual((at[P], at[C]), (6, 5))   # 「完了」の並びの時刻は、木の中で一番遅く閉じた時刻（P は取り消しの K の 6）

    def test_a_child_waiting_for_the_owner_lifts_the_parent_but_only_the_child_is_the_owners_turn(self) -> None:
        P, C, K = self.P, self.C, self.K
        f = "/s/d.md"
        texts: dict[str | None, str] = {f: summary_text([{"question": "どちら", "holder": "owner:choose"}])}
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, {**ask(K, 3), "cause": P}, delivered(D1, P, 4, []),
                   delivered(D2, C, 5, [CHOOSE], f)], read=texts.get)
        e = self.entry(got, P)
        self.assertEqual((e["state"], e["own"], e["below"]), ("input_required", "completed", {"input_required": 1, "working": 1}))
        self.assertEqual(e["questions"], [])   # 問いは子の項目に付ける
        self.assertEqual(ids(got["turn"]["asks"]), [C])   # 「要対応」は自分が入力待ちの子だけ
        self.assertEqual([(q["kind"], q["text"]) for q in self.entry(got, C)["questions"]], [("choose", "どちら")])

    def test_two_levels_and_follows_lift_every_finished_ask_above_the_moving_one(self) -> None:
        P, C, K, F = self.P, self.C, self.K, self.F
        # P の子 C、C の子 K（作業中）。P の結果報告の未解決の質問の担当者にしたタスク F（続き）は失敗
        back: LogRow = {"id": D1, "kind": "deliver", "ask": P, "at": 6, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": F, "ask": F}]}
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, {**ask(K, 3), "cause": C}, *gone(F, 4),
                   delivered(D2, C, 5, []), back])
        p, c = self.entry(got, P), self.entry(got, C)
        self.assertEqual((p["state"], p["below"]), ("working", {"working": 1, "failed": 1}))   # 作業中が失敗より先
        self.assertEqual((c["state"], c["own"], c["below"]), ("working", "completed", {"working": 1}))
        self.assertEqual(ids(got["unsorted"]), [P])
        self.assertEqual(ids(got["unsorted"][0]["children"]), [C, F])
        self.assertEqual(ids(got["unsorted"][0]["children"][0]["children"]), [K])
        self.assertEqual(got["done"]["items"], [])

    def test_a_canceled_parent_or_only_failed_children_are_lifted_too(self) -> None:
        P, C, K, F = self.P, self.C, self.K, self.F
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, {"id": P, "kind": "withdrawn", "at": 3},
                   ask(K, 4), *gone(F, 5, cause=K), delivered(D1, K, 6, [])])
        self.assertEqual((self.entry(got, P)["state"], self.entry(got, P)["own"]), ("working", "canceled"))
        self.assertEqual((self.entry(got, K)["state"], self.entry(got, K)["below"]), ("failed", {"failed": 1}))
        self.assertEqual(got["done"]["items"], [])

    def test_a_loop_through_follows_ends(self) -> None:
        P, C = self.P, self.C
        back: LogRow = {"id": D2, "kind": "deliver", "ask": C, "at": 4, "from": {"name": "担当"}, "file": None,
                "holders": [{"holder": P, "ask": P}]}
        got = run([ask(P, 1), {**ask(C, 2), "cause": P}, delivered(D1, P, 3, []), back])
        self.assertEqual((self.entry(got, P)["state"], self.entry(got, C)["state"]), ("completed", "completed"))


class Done(unittest.TestCase):
    def test_done_is_newest_first_capped_and_counts_all(self) -> None:
        n = DONE_LIMIT + 1
        rows = []
        for k in range(n):
            i = rid(k + 1)
            rows += [ask(i, 100 + 2 * k), delivered(rid(1000 + k), i, 101 + 2 * k, [])]
        Q, R = "g-d00001", "g-d00002"
        drop = rid(999)
        rows += [goal(Q, 1, title="q", source="owner"), goal(Q, 1000, status="completed"),
                 goal(R, 1, title="r", source="ai"), goal(R, 50, status="retired"),
                 ask(drop, 1500), {"id": drop, "kind": "withdrawn", "at": 2000}]
        got = run(rows)
        items = got["done"]["items"]
        self.assertEqual(got["done"]["total"], n + 3)   # 切る前の全件
        self.assertEqual(len(items), DONE_LIMIT)
        self.assertEqual([(i["type"], i["id"]) for i in items[:3]], [("ask", drop), ("goal", Q), ("ask", rid(n))])
        self.assertEqual(dict(items[0])["key"], f"{drop}:canceled")
        self.assertEqual(dict(items[2])["key"], f"{rid(n)}:completed")
        self.assertNotIn(("goal", R), {(i["type"], i["id"]) for i in items})   # 一番古い物（retired の R）から切る


class Model(unittest.TestCase):
    def test_the_sections_are_json_and_todo_md_is_not_read(self) -> None:
        rows = GOALS + [ask(A, 1), delivered(D1, A, 2, [CHOOSE])]
        got = run(rows, inboxes=[InboxDir("/x/co/.git/company/inbox")], notes=["注記"])
        self.assertEqual(schemacheck.check({"schema": ledger.SCHEMA, "rows": rows}, schemacheck.schema("ledger")), [])
        self.assertTrue({"schema", "made", "turn", "goals", "tracking", "areas", "unsorted", "done", "inbox", "inboxes", "notes"} <= set(got), set(got))
        self.assertNotIn("single", got)   # 「目標なし」の箱はやめた（設計 10）
        self.assertEqual(got["schema"], SCHEMA)
        self.assertEqual(got["made"], NOW)
        self.assertEqual(set(got["turn"]), {"asks", "goals", "promote"})
        self.assertEqual(got["inboxes"], [{"path": "/x/co/.git/company/inbox", "company": "co"}])
        self.assertEqual(got["notes"], ["注記"])
        self.assertNotIn("items", got)   # 古いカードと列の形は返さない
        json.dumps(got, ensure_ascii=False)   # そのままページへ流せる

    def test_the_old_card_projection_is_gone(self) -> None:
        for name in ("cards_of", "card_asks", "waits", "done_events"):
            self.assertFalse(hasattr(boardview, name), name)   # 置き換えた古い射影は残さない


if __name__ == "__main__":
    unittest.main()
