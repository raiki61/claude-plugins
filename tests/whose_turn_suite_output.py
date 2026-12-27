"""whose-turn の試験の部品: 出力の枠分け（Buckets）・リンク（Links）・bot だけの issue（BotOnlyIssue）・JSON の出力（Json）・catchup との一致（AgreesWithCatchup）・返事の形（ReplyForm）。"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import unittest
from collections.abc import Mapping, Sequence
from typing import Optional, TYPE_CHECKING

import catchup_case_fixtures
from gh_answers import Actor, bot, Conn, Event, mannequin, requests, Review, team, user
from whose_turn_suite_fixtures import (
    checks, comment, conn, event, full_history, issue, pr, PrAnswer, raw_pr, report, report_with, requested, review, rollup, ROOT, T0, T1, T2,
    T3, thread, tiers,
)
import catchup_judge
import catchup_node
import ghnode
import turn
import whose_turn_facts
import whose_turn_open
import whose_turn_posts
import whose_turn_report
import whose_turn_scan
import whose_turn_signals
import whose_turn_tiers
from typed_values import found

if TYPE_CHECKING:
    from typing_extensions import Unpack


class Buckets(unittest.TestCase):
    """報告は段を出さず「自分の番 / 相手の番」の 2 つのセクションに分ける。段は並びの鍵としてだけ残る。"""

    def render(self, *prs: whose_turn_open.OpenPr, who: str = "bob", args: Sequence[str] = ()) -> str:
        return report(*prs, who=who, args=args)

    def bucket(self, out: str, n: int = 1) -> str:
        head, _, tail = out.partition("## 相手の番")
        if re.search(rf"^  #{n}\b", head, re.M):
            return "自分の番"
        if re.search(rf"^  #{n}\b", tail, re.M):
            return "相手の番"
        return "無し"

    def test_both_sides_owing_threads_stay_in_my_ball(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(comment(user("bob"), T1), comment(user("alice"), T2)),
                thread(comment(user("bob"), T2)),
            )
        )
        # 相手にも返すターンがあっても、自分の分は今日できる。待ちには落とさない
        for who in ("bob", "alice"):
            self.assertEqual(self.bucket(self.render(p, who=who)), "自分の番", who)

    def test_one_sided_thread_turn_is_my_ball(self) -> None:
        p = pr(reviewThreads=conn(thread(comment(user("bob"), T2))))
        self.assertEqual(self.bucket(self.render(p, who="alice")), "自分の番")
        # 指摘した側は返事を待っている
        self.assertEqual(self.bucket(self.render(p, who="bob")), "相手の番")

    def test_assignee_counts_as_handing_the_pr_over(self) -> None:
        """レビュー依頼を押さずに assignee で渡す運用がある。作者以外の人だけが assignee なら、
        作者の一覧からは外れ、受けた人のまだ誰にも渡していないターンになる"""
        handed = pr(
            number=1,
            assignees=conn(user("bob")),
            comments=conn(comment(user("alice"), T3, "扱いはお任せします")),
        )
        self.assertEqual(self.bucket(self.render(handed, who="alice")), "無し")
        self.assertEqual(self.bucket(self.render(handed, who="bob")), "自分の番")

    def test_draft_stays_undelivered_when_the_author_is_also_assigned(self) -> None:
        """draft は作者が自分で「まだ出さない」と印を付けた状態"""
        out = self.render(
            pr(number=1, isDraft=True, assignees=conn(user("alice"), user("bob"))), who="alice"
        )
        self.assertEqual(self.bucket(out), "自分の番")

    def test_a_pr_given_only_to_bots_or_deleted_accounts_stays_with_the_author(self) -> None:
        for nobody in (bot("Copilot"), None, mannequin("old-bob")):
            with self.subTest(assignee=nobody):
                p = pr(number=1, assignees=conn(nobody), comments=conn(comment(user("alice"), T3, "Copilot に頼みました")))
                self.assertEqual(self.bucket(self.render(p, who="alice")), "自分の番")
        mixed = pr(number=1, assignees=conn(user("bob"), bot("Copilot")))
        self.assertEqual(self.bucket(self.render(mixed, who="alice")), "無し")
        self.assertEqual(self.bucket(self.render(mixed, who="bob")), "自分の番")
        self.assertNotIn("  Copilot — ", self.render(mixed, args=("--all",)))

    def test_a_github_without_assigned_actors_keeps_the_pr_with_the_author(self) -> None:
        def legacy(*assignees: Actor, kinds_unknown: bool = False) -> whose_turn_open.OpenPr:
            return pr(kinds_unknown=kinds_unknown, number=1, assignees=conn(*assignees), commits=rollup(checks("FAILURE")))

        self.assertNotIn("assignedActors", self.render(legacy(user("bob"))))
        answers: tuple[Actor, ...] = ({"login": "bob"}, user("bob"), {"login": "Copilot"})
        for assignee in answers:
            with self.subTest(assignee=assignee):
                other = assignee["login"]
                out = report(legacy(assignee), who="alice", legacy=True)
                self.assertIn(whose_turn_scan.KINDS_NOT_SEEN, out)
                self.assertEqual(self.bucket(out), "自分の番")
                self.assertNotIn("担当に渡した PR", out)
                p = legacy(assignee, kinds_unknown=True)
                self.assertEqual(turn.owners(p), ["alice"])
                self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p)), {"alice": (["ci_red"], T2), other: (["assigned"], T0)})
                self.assertIn("作者: alice", whose_turn_facts.pr_facts(p, other))
                # 渡した未依頼は、誰も発言していなくても作者の相手の番（/catchup の「担当 X 待ち」と同じ読み）
                unasked = pr(number=1, assignees=conn(assignee), kinds_unknown=True)
                self.assertEqual(tiers(unasked), {"alice": 3, other: 0})

    def test_a_handed_unrequested_pr_on_a_github_without_kinds_stays_mine_while_i_owe_a_thread(self) -> None:
        p = pr(
            assignees=conn({"login": "bob"}),
            kinds_unknown=True,
            reviewThreads=conn(thread(comment(user("carol"), T1, "これは？"))),
        )
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["alice"][0], ["unrequested", "thread_reply"])
        self.assertEqual(tiers(p)["alice"], 0)

    def test_received_draft_and_never_asked_stay_mine_whoever_spoke_last(self) -> None:
        """受けた人が「了解、積みます」と返した直後でも、受けた人の自分の番から落とさない——
        落とすと誰の一覧にも出ない（実測 #1928 は draft のまま渡していた）"""
        for draft in (True, False):
            with self.subTest(draft=draft):
                p = pr(
                    number=1,
                    isDraft=draft,
                    assignees=conn(user("bob")),
                    comments=conn(
                        comment(user("alice"), T2, "実装して Ready for review にしてください"),
                        comment(user("bob"), T3, "了解、積みます"),
                    ),
                )
                self.assertEqual(self.bucket(self.render(p, who="alice")), "無し")
                self.assertEqual(self.bucket(self.render(p, who="bob")), "自分の番")
                self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"][0], 2)

    def test_received_draft_and_never_asked_stay_mine_while_asking_the_author(self) -> None:
        for draft in (True, False):
            for last in ("alice", "bob"):
                with self.subTest(draft=draft, last=last):
                    p = pr(
                        number=1,
                        isDraft=draft,
                        assignees=conn(user("bob")),
                        reviewThreads=conn(thread(comment(user("bob"), T1, "この仕様で合っていますか"))),
                        comments=conn(comment(user(last), T3, "進めます")),
                    )
                    self.assertEqual(self.bucket(self.render(p, who="bob")), "自分の番")
                    self.assertEqual(self.bucket(self.render(p, who="alice")), "自分の番")
                    self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"][0], 2)

    def test_the_holders_own_question_does_not_sink_the_merge(self) -> None:
        p = pr(
            number=1,
            reviewDecision="APPROVED",
            assignees=conn(user("bob")),
            reviews=conn(review(user("carol"), "APPROVED", T1)),
            reviewThreads=conn(thread(comment(user("bob"), T2, "マージ前に、この仕様で合っていますか"))),
        )
        self.assertEqual(self.bucket(self.render(p, who="bob")), "自分の番")
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["bob"][0], ["merge"])
        self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"][0], 0)
        # 問いの後に本人が最後に発言したなら、作者が持つ PR と同じく相手の番
        waited = dataclasses.replace(p, comments=ghnode.conn(
            conn(comment(user("bob"), T3, "返事を待ってからマージします")), ghnode.comment))
        self.assertEqual(self.bucket(self.render(waited, who="bob")), "相手の番")

    def test_the_holders_own_question_does_not_pull_the_days_back(self) -> None:
        p = pr(
            reviewDecision="APPROVED",
            assignees=conn(user("bob")),
            reviews=conn(review(user("carol"), "APPROVED", T3)),
            reviewThreads=conn(thread(comment(user("bob"), T0, "この仕様で合っていますか"))),
        )
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["bob"], (["merge"], T3))
        self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"], (0, T3))
        # 持ち主でない人には返答待ちが立ち、段と日数を決める
        asked = pr(reviewThreads=conn(thread(comment(user("carol"), T0, "これは？"))), pending=whose_turn_open.Pending("carol", 1, T2))
        self.assertEqual(whose_turn_tiers.pr_tiers(asked)["carol"], (3, T0))

    def test_a_reply_in_the_holders_question_thread_counts_like_one_in_the_body(self) -> None:
        """持ち主の問いのスレッドで外すのは持ち主本人の発言だけ。相手がそこに書いた答えは本文の答えと同じく数える。
        側の外の人（dave）がスレッドに返したら、持ち主の問いでなく dave とのやり取りで、持ち主が重ねて聞けば dave の返事
        待ち（作者が持つ PR と同じ。タスク e07d56）"""
        for replier in ("alice", "dave"):
            reply = comment(user(replier), T2, "合っています")
            body = [comment(user("bob"), T0, "マージします")]
            question = [comment(user("bob"), T1, "この仕様で合っていますか"), comment(user("bob"), T3, "例外も？")]
            for where, in_thread, comments, threaded in (
                ("スレッド", True, body, [question[0], reply, question[1]]),
                ("本文", False, body + [reply], question),
            ):
                with self.subTest(replier=replier, where=where):
                    p = pr(
                        reviewDecision="APPROVED",
                        assignees=conn(user("bob")),
                        reviews=conn(review(user("carol"), "APPROVED", T0)),
                        comments=conn(*comments),
                        reviewThreads=conn(thread(*threaded)),
                    )
                    self.assertEqual(tiers(p)["bob"], 3 if replier == "dave" and in_thread else 0)

    def test_a_co_holders_reply_in_the_question_thread_does_not_sink_the_merge(self) -> None:
        p = pr(
            reviewDecision="APPROVED",
            assignees=conn(user("bob"), user("carol")),
            reviews=conn(review(user("dave"), "APPROVED", T0)),
            comments=conn(comment(user("bob"), T0, "マージします")),
            reviewThreads=conn(thread(
                comment(user("bob"), T1, "この仕様で合っていますか"),
                comment(user("carol"), T2, "合っています"),
                comment(user("bob"), T3, "例外も？"),
            )),
        )
        self.assertEqual(tiers(p)["bob"], 1)

    def test_two_assignees_both_keep_a_received_draft_and_see_who_else_can_move_it(self) -> None:
        p = pr(
            number=1,
            isDraft=True,
            assignees=conn(user("bob"), user("carol")),
            commits=rollup(checks("FAILURE")),
            reviewThreads=conn(thread(comment(user("dave"), T1, "これは？"))),
            comments=conn(comment(user("carol"), T3, "見ます")),
        )
        for who in ("bob", "carol"):
            self.assertEqual(self.bucket(self.render(p, who=who)), "自分の番", who)
        self.assertEqual(self.bucket(self.render(p, who="dave")), "相手の番")
        self.assertEqual(self.bucket(self.render(p, who="alice")), "無し")
        self.assertEqual(tiers(p), {"bob": 1, "carol": 1, "dave": 3})
        # draft だけなら持ち主が 2 人でも誰も待っていない段 2
        bare = pr(isDraft=True, assignees=conn(user("bob"), user("carol")))
        self.assertEqual(tiers(bare), {"bob": 2, "carol": 2})
        everyone = self.render(p, args=("--all",))
        self.assertIn("  bob — 1 件", everyone)
        self.assertIn("  carol — 1 件", everyone)

    def test_never_asked_with_the_author_also_assigned_stays_undelivered(self) -> None:
        """作者も assignee に残っていれば作者が持っていて、まだ誰にも渡していない（/catchup も依頼先を決めるのは私）。
        誰が最後に発言しても、種別が取れない GitHub でも同じ"""
        for legacy in (False, True):
            for last in (None, "alice", "bob"):
                with self.subTest(legacy=legacy, last=last):
                    p = pr(
                        number=1,
                        assignees=conn(user("alice"), user("bob")),
                        comments=conn(comment(user(last), T3, "扱いはお任せします")) if last else conn(),
                        kinds_unknown=legacy,
                    )
                    self.assertEqual(whose_turn_tiers.pr_tiers(p)["alice"][0], 2)
                    self.assertEqual(self.bucket(report(p, who="alice", legacy=legacy)), "自分の番")

    def test_received_pr_reads_as_the_implementers_own(self) -> None:
        """受けた人の行に `作者:` を出すと、読む側が役割をレビュアーと書く。本文と規模は付ける——
        受けた人はその本文を書いていない"""
        p = pr(
            number=1,
            body="入口の検査を足します。続き。",
            additions=3, deletions=1, changedFiles=2,
            assignees=conn(user("bob")),
        )
        out = self.render(p, who="bob")
        self.assertEqual(self.bucket(out), "自分の番")
        self.assertIn("担当として受けた PR（起票は alice）", out)
        self.assertNotIn("作者: alice", out)
        self.assertIn("本文: 入口の検査を足します。", out)
        self.assertIn("規模: 2 ファイル +3/-1", out)

    def test_undelivered_pr_outranks_waiting_on_the_other_side(self) -> None:
        """未依頼はあなたしか動かせない。相手待ちと同じ段に混ぜると本当のボールが沈む"""
        undelivered = pr(number=1)
        waiting = pr(
            number=2,
            reviews=conn(review(user("bob"), "COMMENTED", T1, "見た")),
            comments=conn(comment(user("alice"), T3, "全部返しました")),
        )
        out = self.render(undelivered, waiting, who="alice")
        self.assertEqual(self.bucket(out, 1), "自分の番")
        self.assertEqual(self.bucket(out, 2), "相手の番")

    def test_review_request_outranks_follow_up_the_author_is_blocking(self) -> None:
        """自分が作者でない PR で main 未追従なら、再確認だけの行は先頭に来ない"""
        to_review = pr(number=1, reviewRequests=requests(user("bob")))
        behind = pr(
            number=2,
            mergeStateStatus="BEHIND",
            reviewThreads=conn(
                thread(comment(user("bob"), T1), comment(user("alice"), T2))
            ),
        )
        out = self.render(to_review, behind, who="bob")
        self.assertEqual(self.bucket(out, 1), "自分の番")
        self.assertEqual(self.bucket(out, 2), "相手の番")

    def test_only_you_can_move_it_sorts_first_inside_my_ball(self) -> None:
        """段は印字しないが並びには残る。渡していない PR より、人を待たせている行が先"""
        undelivered = pr(number=1)
        to_review = pr(number=2, reviewRequests=requests(user("alice")))
        out = self.render(undelivered, to_review, who="alice")
        self.assertEqual(self.bucket(out, 1), "自分の番")
        self.assertEqual(self.bucket(out, 2), "自分の番")
        self.assertLess(out.index("  #2 "), out.index("  #1 "))

    def test_materials_carry_the_last_word_of_threads_you_must_re_check(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T1, "ここが壊れています"),
                    comment(user("alice"), T2, "`d151bbee` で直しました"),
                    path="a.py",
                    line=7,
                    outdated=True,
                ),
                thread(comment(user("bob"), T2, "まだ答えていない指摘")),
            )
        )
        out = self.render(p, who="bob", args=("--materials",))
        head, materials = out.split(whose_turn_report.MATERIALS_MARK)
        self.assertIn(
            "### PR #1 スレッド → bob  a.py:7  alice 2026-08-03・差分が動いた",
            materials,
        )
        self.assertIn("で直しました", materials)
        # 相手の番のスレッドは相手の材料。数は上に出ているので本文は重ねない
        self.assertNotIn("まだ答えていない指摘", materials)
        self.assertNotIn("で直しました", head)

    def test_intro_and_size_only_for_others_pr_in_my_ball(self) -> None:
        """人の PR が自分の番なら、作者の本文の 1 文と規模を添える。件名だけだと次の問いが
        「内容は？」になる（実測）。自分の PR には付けない（本文は自分が書いた）。"""
        p = pr(
            body="## 概要\n\nPR 段階の検証ゲートを追加します。1 つのジョブで 2 つを見ます。",
            additions=1541, deletions=12, changedFiles=14,
            reviewRequests=requests(user("bob")),
        )
        out = self.render(p, who="bob")
        self.assertEqual(self.bucket(out), "自分の番")
        self.assertIn("本文: PR 段階の検証ゲートを追加します。", out)
        self.assertIn("規模: 14 ファイル +1541/-12", out)
        own = self.render(p, who="alice")
        self.assertNotIn("本文:", own)
        self.assertNotIn("規模:", own)

    def test_intro_not_added_in_others_ball(self) -> None:
        """相手の番の行には付けない。読まない件で行が増えるだけ。"""
        # bob が指摘して作者の返事を待つ PR。bob の相手の番に載る（人の PR なので作者の除きには当たらない）
        p = pr(
            body="本文の 1 文。",
            additions=1, deletions=0, changedFiles=1,
            reviewThreads=conn(thread(comment(user("bob"), T2))),
        )
        out = self.render(p, who="bob")
        self.assertEqual(self.bucket(out), "相手の番")
        self.assertNotIn("本文の 1 文。", out)
        (me,) = json.loads(self.render(p, who="bob", args=("--json",)))["sections"]
        self.assertEqual([i["number"] for i in me["theirs"]], [1])
        self.assertNotIn("intro", me["theirs"][0])
        self.assertNotIn("size", me["theirs"][0])

    def test_intro_line_skips_headings_and_html(self) -> None:
        self.assertEqual(
            whose_turn_facts.intro_line("<!-- template -->\n# 題\n\n**太字**の説明です。続き。"),
            "太字の説明です。",
        )
        self.assertEqual(whose_turn_facts.intro_line(""), "")
        self.assertEqual(whose_turn_facts.intro_line("- 箇条書きだけ"), "- 箇条書きだけ")
        # コードブロックの中身は説明ではない。閉じていないコメントの残骸も拾わない
        self.assertEqual(whose_turn_facts.intro_line("# 概要\n```\nrm -rf /\n```\nこれは説明。続き。"), "これは説明。")
        self.assertEqual(whose_turn_facts.intro_line("```python\nfoo = 1\n```"), "")
        # 行の頭の ```npm test``` は行内のコードで、囲みの始まりではない（後ろを全部飛ばして空になった）
        self.assertEqual(whose_turn_facts.intro_line("```npm test``` が落ちるのを直す。ほか"), "npm test が落ちるのを直す。")
        self.assertEqual(whose_turn_facts.intro_line("<!-- template\nsecret line\nreal body"), "")
        # 略語のピリオドで切らない。v1.2 も切らない
        self.assertEqual(whose_turn_facts.intro_line("Fixes the bug, e.g. when foo is empty. Also refactors."),
                         "Fixes the bug, e.g. when foo is empty.")
        self.assertEqual(whose_turn_facts.intro_line("v1.2 を直す。ほか"), "v1.2 を直す。")


class Links(unittest.TestCase):
    """各行の 2 行目は URL。読む側（AI）が番号をリンクにする材料で、番号から組み立てさせない
    ——GHES では host が違い、issue と PR で path も違う（/issues と /pull）。"""

    def render(self, prs: Sequence[whose_turn_open.OpenPr] = (), issues: Sequence[whose_turn_open.OpenIssue] = (), who: str = "bob",
               args: Sequence[str] = ()) -> list[str]:
        return report(*prs, issues=issues, who=who, args=args).splitlines()

    def line_after(self, lines: Sequence[str], head: str) -> str:
        i = next(i for i, line in enumerate(lines) if line.startswith(head))
        return lines[i + 1]

    def test_pr_rows_carry_the_url_right_under_the_number(self) -> None:
        mine = pr(number=1, reviewRequests=requests(user("bob")))
        theirs = pr(number=2, reviewThreads=conn(thread(comment(user("bob"), T2))))
        # bob には #1 が自分の番、#2 が相手の番。どちらのセクションでも番号の次の行が URL
        lines = self.render(prs=[mine, theirs], who="bob")
        self.assertEqual(
            self.line_after(lines, "  #1 "), "    https://example.invalid/pull/1"
        )
        self.assertEqual(
            self.line_after(lines, "  #2 "), "    https://example.invalid/pull/2"
        )

    def test_mention_and_assigned_issue_rows_carry_the_url(self) -> None:
        called = issue(number=3, comments=[(user("alice"), T1, "@bob 見て")])
        assigned = issue(number=4, assignees=["bob"])
        lines = self.render(issues=[called, assigned], who="bob")
        self.assertEqual(
            self.line_after(lines, "  #3 "), "    https://example.invalid/issues/3"
        )
        self.assertEqual(
            self.line_after(lines, "  #4 "), "    https://example.invalid/issues/4"
        )

    def test_pr_mentions_carry_the_role_under_the_url(self) -> None:
        """呼びかけの番号は、読む側が自分の番へ移すことがある。役割を引き直させない"""
        called = pr(number=1, comments=conn(comment(user("alice"), T1, "@bob 見て")))
        lines = self.render(prs=[called], who="bob")
        i = lines.index("    https://example.invalid/pull/1")
        self.assertTrue(lines[i - 1].startswith("  #1 "))
        self.assertEqual(lines[i + 1], "    作者: alice")
        received = pr(number=2, assignees=conn(user("bob")), comments=conn(comment(user("alice"), T1, "@bob 見て")))
        lines = self.render(prs=[received], who="bob")
        heads = [n for n, line in enumerate(lines) if line.startswith("  #2 ") and "から" in line]
        self.assertEqual(lines[heads[0] + 2], "    担当として受けた PR（起票は alice）")
        # issue に PR の役割は無い。URL の次はすぐ呼びかけの抜粋
        asked = issue(number=3, comments=[(user("alice"), T1, "@bob 見て")])
        lines = self.render(issues=[asked], who="bob")
        self.assertTrue(self.line_after(lines, "    https://example.invalid/issues/3").startswith("         alice: 「"))

    def test_all_mode_keeps_the_url_under_each_row(self) -> None:
        lines = self.render(prs=[pr(number=1, reviewRequests=requests(user("bob")))],
                            args=("--all",))
        self.assertEqual(
            self.line_after(lines, "    #1 "), "      https://example.invalid/pull/1"
        )


class BotOnlyIssue(unittest.TestCase):
    """issue の担当者も PR と同じ断片（people.py の ASSIGNEES。assignedActors で種別を取る）で取る（タスク 48676c）。Copilot だけに
    振った issue は「担当未設定」には数えず（Copilot が進める issue）、返答
    できる人が居ないので「Bot だけが担当」に別に数える。どちらも誰の一覧にも出ない。"""

    def test_issue_query_reads_the_kind_of_assignee(self) -> None:
        self.assertIn(turn.ASSIGNEES, whose_turn_open.ISSUE_QUERY)
        self.assertIn(turn.LEGACY_ASSIGNEES, whose_turn_open.LEGACY_ISSUE_QUERY)
        self.assertNotIn(turn.KINDS_FIELD, whose_turn_open.LEGACY_ISSUE_QUERY)

    def test_bot_only_issue_is_counted_apart_from_unassigned(self) -> None:
        issues = [issue(number=1), issue(number=2, assignees=[bot("Copilot")]),
                  issue(number=3, assignees=[bot("Copilot"), "bob"])]
        out = json.loads(report(issues=issues, who="bob", args=("--json",)))
        self.assertEqual(out["scope"]["unassigned_issues"], 1)
        self.assertEqual(out["scope"]["bot_only_issues"], 1)
        self.assertEqual([i["number"] for i in out["assigned_issues"]], [3])
        text = report(issues=issues, who="bob")
        self.assertIn("（issue の担当未設定 1 件と Bot だけが担当の 1 件は誰の一覧にも出ない）", text)
        self.assertNotIn(whose_turn_scan.ISSUE_KINDS_NOT_SEEN, text)
        # Bot だけの issue が無ければ、前と同じ言い方
        self.assertIn("（issue の担当未設定 1 件は誰の一覧にも出ない）", report(issues=issues[:1], who="bob"))

    def test_a_github_without_assigned_actors_cannot_count_bot_only_issues(self) -> None:
        issues = [issue(number=2, assignees=[{"login": "Copilot"}]), issue(number=3, assignees=[{"login": "bob"}])]
        out = json.loads(report(issues=issues, who="bob", args=("--json",), legacy=True))
        self.assertIsNone(out["scope"]["bot_only_issues"])
        self.assertEqual([i["number"] for i in out["assigned_issues"]], [3])
        text = report(issues=issues, who="bob", legacy=True)
        self.assertIn(whose_turn_scan.ISSUE_KINDS_NOT_SEEN, text)
        self.assertIn("（issue の担当未設定 0 件は誰の一覧にも出ない）", text)


class Json(unittest.TestCase):
    """--json は「自分の番」のセクションと同じ集合・同じ順を、機械が読む形で出す（works の dispatch が読む）"""

    def test_json_lists_my_turn_prs_with_head_and_role(self) -> None:
        mine = pr(number=7, title="直す", headRefName="feat/7", author=user("bob"), isDraft=True)
        theirs = pr(number=8, headRefName="feat/8", author=user("bob"),
                    reviewRequests=requests(user("alice")))
        out = json.loads(report(mine, theirs, who="bob", args=("--json",)))
        self.assertEqual(out["schema"], 1)
        self.assertEqual(out["repo"], "o/n")
        self.assertEqual(out["login"], "bob")
        self.assertEqual([p["number"] for p in out["prs"]], [7])
        got = out["prs"][0]
        self.assertEqual(got["head"], "feat/7")
        self.assertEqual(got["role"], "implementer")
        self.assertEqual(got["title"], "直す")
        self.assertEqual(got["url"], "https://example.invalid/pull/7")
        self.assertIsInstance(got["days"], int)

    def test_json_counts_the_human_threads_i_owe(self) -> None:
        """owed_threads は自分に返すターンがある人の未解決スレッドの数。Bot だけのスレッドと、再確認だけのスレッドは数えない"""
        p = pr(number=7, author=user("bob"), reviewRequests=requests(user("carol")),
               reviewThreads=conn(
                   thread(comment(user("carol"), T1, "ここが変")),
                   thread(comment(user("carol"), T1, "これは？"), comment(user("bob"), T2, "直した"), comment(user("carol"), T3, "まだ")),
                   thread(comment(bot(), T1, "[block] fail-open です")),
                   thread(comment(user("carol"), T1, "ここは？"), comment(user("bob"), T2, "直した")),
               ))
        out = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual([(x["number"], x["owed_threads"]) for x in out["prs"]], [(7, 2)])
        # レビュアーの側で、自分の指摘に作者が返したスレッドは再確認だけなので数えない
        recheck = pr(number=9, author=user("alice"),
                     reviewThreads=conn(thread(comment(user("bob"), T1, "ここが変"), comment(user("alice"), T2, "直した"))))
        out = json.loads(report(recheck, who="bob", args=("--json",)))
        self.assertEqual([(x["number"], x["owed_threads"]) for x in out["prs"]], [(9, 0)])
        quiet = pr(number=8, author=user("bob"), isDraft=True)
        out = json.loads(report(quiet, who="bob", args=("--json",)))
        self.assertEqual([x["owed_threads"] for x in out["prs"]], [0])

    def test_json_role_is_reviewer_for_others_pr(self) -> None:
        p = pr(number=9, author=user("alice"), reviewRequests=requests(user("bob")))
        out = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual([(x["number"], x["role"]) for x in out["prs"]], [(9, "reviewer")])

    def test_json_role_follows_who_holds_the_pr(self) -> None:
        """担当として受けた人は直す側（implementer）、担当に渡した作者は直す側ではない"""
        p = pr(number=9, assignees=conn(user("bob")), reviewThreads=conn(thread(comment(user("bob"), T1, "これで合っていますか"))))
        bob = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual([x["role"] for x in bob["prs"]], ["implementer"])
        self.assertEqual([x["role"] for x in bob["sections"][0]["mine"]], ["implementer"])
        alice = json.loads(report(p, who="alice", args=("--json",)))
        self.assertEqual([(x["number"], x["role"]) for x in alice["prs"]], [(9, "reviewer")])

    def test_json_lists_limited_prs_even_outside_my_turn(self) -> None:
        # 上限に当たった PR は、自分の番かの判定が取りこぼしの上に立っている。prs に無くても番号で引けるように出す
        cut = pr(number=11, author=user("alice"), reviews=conn(total=70))
        whole = pr(number=12, author=user("bob"), isDraft=True)
        out = json.loads(report(cut, whole, who="bob", args=("--json",)))
        self.assertEqual(out["schema"], 1)
        self.assertEqual(out["limited"], [11])
        self.assertEqual([p["number"] for p in out["prs"]], [12])

    def test_json_limited_counts_a_full_timeline_as_cut(self) -> None:
        # 履歴は last: 100 で取る。100 件ちょうどなら古い方（レビュー依頼など）が切れている恐れがある
        full = pr(number=13, author=user("alice"),
                  timelineItems=conn(*([event("ConvertToDraftEvent", T0)] * whose_turn_posts.TIMELINE_LAST)))
        short = pr(number=14, author=user("alice"),
                   timelineItems=conn(*([event("ConvertToDraftEvent", T0)] * (whose_turn_posts.TIMELINE_LAST - 1))))
        out = json.loads(report(full, short, who="bob", args=("--json",)))
        self.assertEqual(out["limited"], [13])

    def test_json_limited_ignores_reaction_limits(self) -> None:
        # リアクションは呼びかけの一覧にだけ効き、ターンの判定には効かないので、取り切れなくても入れない
        ask = comment(user("alice"), T1, body="@bob 見てほしい")
        p = pr(number=15, author=user("alice"), comments=conn(ask))
        cut = [{"id": ask["id"], "reactions": {"totalCount": 60, "nodes": []}}]
        out = report_with(["bob", "--repo", "o/n", "--json"], [p], reactions=cut)
        self.assertEqual(json.loads(out)["limited"], [])
        text = report(p, who="bob")  # 報告の「走査の上限」には今までどおり出る（偽の gh が空を返す回は出ない）
        self.assertIn("走査の上限に当たったもの", text)

    def test_json_limited_is_empty_when_nothing_was_cut(self) -> None:
        out = json.loads(report(pr(number=7, author=user("bob"), isDraft=True), who="bob", args=("--json",)))
        self.assertEqual(out["limited"], [])

    def test_json_sections_match_the_text_report(self) -> None:
        # スキルは文の報告ではなく --json の鍵で読む。人ごとのセクションの集合と並びは文の報告と同じ
        prs = [pr(number=n, author=user("bob"), isDraft=True, createdAt=t)
               for n, t in ((3, T2), (4, T0), (5, T1))]
        theirs = pr(number=6, author=user("alice"), reviewThreads=conn(thread(comment(user("bob"), T2))))
        text = report(*prs, theirs, who="bob")
        mine_text, _, rest = text.partition("## 相手の番")
        out = json.loads(report(*prs, theirs, who="bob", args=("--json",)))
        (me,) = out["sections"]
        self.assertEqual(me["who"], "bob")
        self.assertEqual([x["number"] for x in me["mine"]], [int(m) for m in re.findall(r"^  #(\d+)", mine_text, re.M)])
        self.assertEqual([x["number"] for x in me["theirs"]], [6])
        self.assertEqual([x["number"] for x in out["prs"]], [x["number"] for x in me["mine"]])
        self.assertEqual(me["theirs"][0]["url"], "https://example.invalid/pull/6")
        self.assertEqual((me["theirs"][0]["author"], me["theirs"][0]["role"]), ("alice", "reviewer"))
        self.assertEqual(out["scope"], {"open_prs": 4, "open_issues": 0, "unassigned_issues": 0, "bot_only_issues": 0})

    def test_json_carries_intro_and_size_only_for_others_pr_in_my_turn(self) -> None:
        p = pr(number=9, author=user("alice"), reviewRequests=requests(user("bob")),
               body="直す。続き。", changedFiles=3, additions=10, deletions=2)
        (me,) = json.loads(report(p, who="bob", args=("--json",)))["sections"]
        self.assertEqual(me["mine"][0]["intro"], "直す。")
        self.assertEqual(me["mine"][0]["size"], {"files": 3, "additions": 10, "deletions": 2})
        own = pr(number=10, author=user("bob"), isDraft=True)
        (me,) = json.loads(report(own, who="bob", args=("--json",)))["sections"]
        self.assertNotIn("intro", me["mine"][0])

    def test_json_waits_issues_and_blind_spots(self) -> None:
        called = issue(number=3, comments=[(user("alice"), T1, "@bob 見て")])
        assigned = issue(number=4, assignees=["bob"])
        out = json.loads(report(issues=[called, assigned], who="bob", args=("--json",)))
        (w,) = out["waits"]
        self.assertEqual((w["who"], w["kind"], w["number"], w["by"]), ("bob", "issue", 3, "alice"))
        self.assertEqual(w["url"], "https://example.invalid/issues/3")
        self.assertNotIn("text", w)  # 全文は --materials のときだけ
        self.assertEqual([i["number"] for i in out["assigned_issues"]], [4])
        self.assertEqual(out["blind_spots"], {"team_review_requests": 0, "unverified_replies": []})
        self.assertIn("見ていないもの:", out["not_seen"])
        self.assertEqual(out["limits"], [])

    def test_json_waits_carry_the_role_of_a_pr(self) -> None:
        called = issue(number=3, comments=[(user("alice"), T1, "@bob 見て")])
        mine = pr(number=5, assignees=conn(user("bob")), comments=conn(comment(user("alice"), T1, "@bob 見て")))
        theirs = pr(number=6, comments=conn(comment(user("alice"), T1, "@bob 見て")))
        out = json.loads(report(mine, theirs, issues=[called], who="bob", args=("--json",)))
        self.assertEqual({w["number"]: w["role"] for w in out["waits"]}, {3: None, 5: "implementer", 6: "reviewer"})

    def test_json_a_draft_mention_without_a_request_stays_a_wait(self) -> None:
        # draft・依頼なしで呼ばれただけの人は、機械のセクションには出ない（中身がレビューの頼みかは AI が決め、
        # reply.md の「呼びかけから」の行で自分の番に立てる）。呼びかけには残り、draft へ戻す前かを添える
        ask = comment(user("alice"), T2, "@bob 設計書のレビューをお願いします")
        fresh = pr(number=5, isDraft=True, comments=conn(ask))
        stale = pr(number=6, isDraft=True, comments=conn(comment(user("alice"), T1, "@bob 見て")),
                   timelineItems=conn(event("ConvertToDraftEvent", T2)))
        out = json.loads(report(fresh, stale, who="bob", args=("--json",)))
        (me,) = out["sections"]
        self.assertEqual((me["mine"], me["theirs"]), ([], []))
        self.assertEqual({w["number"]: w["before_draft"] for w in out["waits"]}, {5: False, 6: True})
        self.assertIn("draft へ戻す前", report(fresh, stale, who="bob"))

    def test_json_a_mention_typed_in_other_case_is_a_wait_for_that_person(self) -> None:
        # @Bob は bob の呼びかけ。出力の login は GitHub の綴り（bob）で、打たれた綴り（Bob）にしない
        called = pr(number=5, comments=conn(comment(user("alice"), T1, "@Bob 見て"), comment(user("bob"), T0, "先に")))
        out = json.loads(report(called, who="bob", args=("--json",)))
        self.assertEqual([(w["number"], w["who"]) for w in out["waits"]], [(5, "bob")])

    def test_json_a_mention_after_going_back_to_draft_keeps_one_spelling(self) -> None:
        # bob は戻す前に発言し、戻した後に @Bob と呼ばれた。戻した後の発言だけを見る回でも bob の 1 人にする
        back = event("ConvertToDraftEvent", T1)
        p = pr(number=5, isDraft=True, timelineItems=conn(back),
               comments=conn(comment(user("bob"), T0, "先に"),
                             comment(user("alice"), T2, "@Bob 設計書のレビューをお願いします")))
        out = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual([(w["number"], w["who"]) for w in out["waits"]], [(5, "bob")])

    def test_a_mention_after_going_back_to_draft_keeps_the_reply_to_own_flag(self) -> None:
        # bob の指摘 → draft へ戻す → alice が @bob と返す。直前は bob の発言なので reply_to_own は真のまま
        back = event("ConvertToDraftEvent", T1)
        p = pr(number=5, isDraft=True, timelineItems=conn(back),
               comments=conn(comment(user("bob"), T0, "ここを直して"),
                             comment(user("alice"), T2, "@bob 直しました。もう一度見て")))
        self.assertTrue(whose_turn_posts.pr_unanswered(p)["bob"].reply_to_own)

    def test_json_a_mention_of_the_silent_author_uses_the_authors_spelling(self) -> None:
        # 作者 carol は発言していない。@Carol は作者への呼びかけで、別の人（レビュアー）にしない
        p = pr(number=5, author=user("carol"), comments=conn(comment(user("alice"), T1, "@Carol これは準備できた？")))
        out = json.loads(report(p, who="carol", args=("--json", "--all")))
        self.assertEqual([(w["number"], w["who"]) for w in out["waits"]], [(5, "carol")])

    def test_json_a_mention_after_going_back_to_draft_is_not_set_aside(self) -> None:
        # ready → draft へ戻す → 呼びかけ: 戻した後の頼み。戻す前の呼びかけが残っていても、後の頼みを材料にする
        back = event("ConvertToDraftEvent", T1)
        later = pr(number=5, isDraft=True, timelineItems=conn(back),
                   comments=conn(comment(user("alice"), T2, "@bob 設計書のレビューをお願いします")))
        both = pr(number=6, isDraft=True, timelineItems=conn(back),
                  comments=conn(comment(user("alice"), T0, "@bob 見て"),
                                comment(user("alice"), T3, "@bob 設計書のレビューをお願いします")))
        out = json.loads(report(later, both, who="bob", args=("--json", "--materials")))
        self.assertEqual({w["number"]: (w["before_draft"], w["since"]) for w in out["waits"]},
                         {5: (False, T2), 6: (False, T3)})
        self.assertIn("設計書", [w for w in out["waits"] if w["number"] == 6][0]["text"])

    def test_json_a_draft_request_is_the_reviewers_turn(self) -> None:
        # 実測 #2233 の形: 最初から draft で Team と持ち主へ依頼。依頼された人の自分の番で、Team は死角の確認へ渡す
        p = pr(number=7, isDraft=True, reviewRequests=requests(team("o/t"), user("bob")),
               timelineItems=conn(requested(team("o/t"), T1), requested(user("bob"), T2)))
        out = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual([x["number"] for x in out["prs"]], [7])
        self.assertEqual(out["prs"][0]["role"], "reviewer")
        self.assertEqual(out["blind_spots"]["team_review_requests"], 1)
        self.assertIn("レビュー依頼: bob, o/t", out["sections"][0]["mine"][0]["facts"])

    def test_json_requests_before_going_back_to_draft_are_set_aside(self) -> None:
        p = pr(number=8, isDraft=True, reviewRequests=requests(team("o/t"), user("bob")),
               timelineItems=conn(requested(team("o/t"), T1), requested(user("bob"), T1),
                                  event("ConvertToDraftEvent", T2)))
        out = json.loads(report(p, who="bob", args=("--json",)))
        self.assertEqual(out["prs"], [])
        self.assertEqual(out["sections"][0]["theirs"], [])
        self.assertEqual(out["blind_spots"]["team_review_requests"], 0)
        facts = whose_turn_facts.pr_facts(p)
        self.assertIn("draft へ戻す前のレビュー依頼（作者が ready にするまで数えない）: bob, o/t", facts)
        self.assertEqual(sum("bob" in f for f in facts), 1)  # 数える依頼の行には出ない

    def test_a_cut_timeline_of_a_draft_is_named_in_limits(self) -> None:
        # draft では戻した時で依頼を数えるかが変わる。履歴が切れていれば文の上限の行にも出す（draft でなければ limited だけ）
        draft = pr(number=9, isDraft=True, timelineItems=full_history())
        ready = pr(number=10, timelineItems=full_history())
        out = json.loads(report(draft, ready, who="bob", args=("--json",)))
        self.assertEqual(out["limited"], [9, 10])
        (line,) = out["limits"]
        self.assertTrue(line.startswith("#9:"), line)

    def test_json_with_materials_carries_full_texts(self) -> None:
        called = issue(number=3, comments=[(user("alice"), T1, "@bob 見て。全文")])
        p = pr(reviewThreads=conn(thread(comment(user("bob"), T1, "ここ"), comment(user("alice"), T2, "直しました"),
                                         path="a.py", line=7)))
        out = json.loads(report(p, issues=[called], who="bob", args=("--json", "--materials")))
        self.assertIn("全文", out["waits"][0]["text"])
        (t,) = out["threads"]
        self.assertEqual((t["who"], t["number"], t["path"], t["line"], t["author"]), ("bob", 1, "a.py", 7, "alice"))
        self.assertIn("直しました", t["text"])
        self.assertNotIn(whose_turn_report.MATERIALS_MARK, json.dumps(out, ensure_ascii=False))

    def test_json_all_lists_everyone(self) -> None:
        p = pr(number=1, author=user("alice"), reviewRequests=requests(user("bob")))
        out = json.loads(report(p, who="bob", args=("--json", "--all")))
        self.assertTrue(out["all"])
        self.assertEqual(sorted(x["who"] for x in out["sections"]), ["alice", "bob"])

    def test_json_goes_to_a_file_with_out(self) -> None:
        path = found(r"報告は (\S+) に書いた", report(pr(number=1), args=("--json", "--out"))).group(1)
        try:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["schema"], 1)
        finally:
            os.unlink(path)


Kinds = Mapping[Optional[str], str]   # 人ごとの、ターンの種別


class AgreesWithCatchup(unittest.TestCase):
    """依頼が残っていない PR で、依頼先を決めるターンの持ち主と種別を、/catchup と同じに出す（タスク e199f8）。
    同じ材料を両方の形に直して当てる。/catchup は人ごとの最新のレビュー（latestReviews）と依頼の出来事だけの窓
    （requestEvents）を読み、/whose-turn は reviews と timelineItems を読む"""

    KINDS = ("rerequest", "review_requested", "unrequested")

    def as_catchup(self, kinds_unknown: bool, p: PrAnswer) -> catchup_node.PullRequest:
        latest: dict[Optional[str], Review] = {}
        for r in sorted(p["reviews"]["nodes"], key=lambda r: r["submittedAt"] or ""):
            latest[(r["author"] or {}).get("login")] = r
        asked: Conn[Event] = conn(*(e for e in p["timelineItems"]["nodes"] if e["__typename"] == "ReviewRequestedEvent"))
        return catchup_case_fixtures.pr(
            kinds_unknown=kinds_unknown, author=p["author"], assignees=p["assignees"], reviewRequests=p["reviewRequests"], reviews=p["reviews"],
            reviewDecision=p["reviewDecision"], isDraft=p["isDraft"], latestOpinionatedReviews=p["latestOpinionatedReviews"],
            latestReviews=conn(*latest.values()), requestEvents=asked)

    def both(self, kinds_unknown: bool, **kw: Unpack[PrAnswer]) -> tuple[Kinds, Kinds, set[Optional[str]]]:
        p = pr(kinds_unknown=kinds_unknown, **kw)
        whose = {who: kind for who, kind, _ in whose_turn_tiers.pr_balls(p) if kind in self.KINDS}
        node = self.as_catchup(kinds_unknown, raw_pr(**kw))
        kinds, _ = catchup_judge.formal_state(node)
        held = {who: kind for who, kind in kinds.items() if kind in self.KINDS}
        # 理由の表で、担当の印でない理由（ターンの根拠）を持つ人も同じ
        table = catchup_judge.reason_table(node, ())
        owes = {who for who, rs in table.items() if any(r != catchup_judge.ASSIGNED for r in rs)}
        return whose, held, owes

    def test_the_owner_is_the_same_on_both(self) -> None:
        carol_review = conn(review(user("carol"), "COMMENTED", T2))
        asked_carol = conn(requested(user("carol"), T1))
        cases: tuple[tuple[str, PrAnswer, Kinds], ...] = (
            # タスク e199f8 の例: 作者 alice・担当 bob・依頼は無し・carol のコメントのレビューが 1 件
            ("handed_reviewed", PrAnswer(assignees=conn(user("bob")), reviews=carol_review), {"bob": "rerequest"}),
            ("handed_asked", PrAnswer(assignees=conn(user("bob")), timelineItems=asked_carol),
             {"bob": "review_requested"}),
            ("handed_both", PrAnswer(assignees=conn(user("bob")), reviews=carol_review, timelineItems=asked_carol),
             {"bob": "rerequest"}),
            ("handed_own_review", PrAnswer(assignees=conn(user("bob")), reviews=conn(review(user("bob"), "COMMENTED", T2))),
             {"bob": "unrequested"}),
            ("handed_two", PrAnswer(assignees=conn(user("bob"), user("dave")), reviews=carol_review),
             {"bob": "rerequest", "dave": "rerequest"}),
            ("kept", PrAnswer(reviews=carol_review), {"alice": "rerequest"}),
            ("co_assigned", PrAnswer(assignees=conn(user("alice"), user("bob")), timelineItems=asked_carol),
             {"alice": "review_requested"}),
            ("bot_assigned", PrAnswer(assignees=conn(bot("Copilot")), reviews=carol_review), {"alice": "rerequest"}),
            ("bot_review", PrAnswer(assignees=conn(user("bob")), reviews=conn(review(bot(), "COMMENTED", T2))),
             {"bob": "unrequested"}),
            ("legacy", PrAnswer(assignees=conn({"login": "bob"}), reviews=carol_review),
             {"alice": "rerequest"}),
        )
        for name, kw, want in cases:
            with self.subTest(name):
                whose, held, owes = self.both(name == "legacy", **kw)
                self.assertEqual(whose, want)
                self.assertEqual(held, want)
                self.assertEqual(owes, set(want))


Block = tuple[int, list[tuple[int, str]]]   # ``` の枠 1 つの、始まりの行と、中の行（行の番号, 字）


class ReplyForm(unittest.TestCase):
    """返答の見本（references/reply.md の ``` の枠）が、リンクに対応しない端末でも崩れない形か。
    Claude Code は TERM_PROGRAM が対応の一覧に無い端末（herdr の中など）で `[#N](URL)` を
    `#N (URL)` に展開し、行が端末の幅を越えて折り返す。字下げした段落の折り返しは左端へ戻って
    件の境目と 2 行目の列が消え、箇条書きの項目の折り返しは項目の字下げに揃う（タスク acb05f）。
    空行の後の 4 桁以上の字下げと、枠の入れ子はコードブロックになり、リンクが生の字のまま出る。"""

    FENCE = re.compile(r"^( *)```")
    # 続きの行の頭に置くと、次の項目・引用・見出し・表・HTML・枠になって 1 件が割れる印。
    # `---`・`===` だけの行は、直前の行を見出しにするか区切り線になる
    BREAKS = re.compile(r"^(?:[-*+>](?: |$)|#{1,6}(?: |$)|\d{1,9}[.)](?: |$)|[|<]|```|~~~"
                        r"|(?:-{3,}|={3,}|\*{3,}|_{3,}) *$)")

    def blocks(self) -> list[Block]:
        lines = (ROOT / "attention" / "skills" / "whose-turn" / "references" / "reply.md").read_text(
            encoding="utf-8").splitlines()
        out: list[Block] = []
        inside: Optional[Block] = None
        indent = ""
        for n, line in enumerate(lines, 1):
            m = self.FENCE.match(line)
            if inside is None:
                if m:
                    inside, indent = (n, []), m.group(1)
                continue
            if m and m.group(1) == indent:
                out.append(inside)
                inside = None
                continue
            body = line[len(indent):] if line.startswith(indent) else line
            inside[1].append((n, body))
        self.assertIsNone(inside, "閉じの無い ``` の枠がある")
        return out

    def test_examples_are_bullet_items_with_two_space_continuations(self) -> None:
        blocks = self.blocks()
        # 見本が消えたら素通りになるので、枠の数も縛る（セクション 1 と 40 件以上の端の場合）
        self.assertGreaterEqual(len(blocks), 2)
        for start, body in blocks:
            with self.subTest(line=start):
                self.assertTrue(any(text.strip() for _, text in body), "空の枠")
                self.assertTrue(body[0][1].startswith("- "), "枠の 1 行目が項目でない")
                for n, text in body:
                    self.assertTrue(text.strip(), f"{n} 行目: 項目の中・間に空行がある")
                    self.assertNotIn("```", text, f"{n} 行目: 枠の入れ子")
                    lead = len(text) - len(text.lstrip(" "))
                    self.assertIn(lead, (0, 2), f"{n} 行目: 字下げは 0 か 2 桁だけ")
                    if lead == 0:
                        self.assertTrue(text.startswith("- "), f"{n} 行目: 字下げ 0 の行は `- ` で始める")
                    else:
                        self.assertIsNone(self.BREAKS.match(text[2:]), f"{n} 行目: 続きの行の頭に項目の印")
