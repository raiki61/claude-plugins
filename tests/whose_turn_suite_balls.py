"""whose-turn の試験の部品: PR のボールが誰に在るか（PrBalls）と、ほかの人を待っている件（WaitingOnOthers）。"""
from __future__ import annotations

import unittest
from typing import Optional, TYPE_CHECKING

from gh_answers import Actor, bot, Comment, Conn, mannequin, Opinion, requests, Review, team, user
from whose_turn_suite_fixtures import (
    assigned, checks, comment, conn, event, opinions_of, pr, PrAnswer, requested, review, rollup, runs, T0, T1, T2, T3, thread, tiers,
)
import turn
import whose_turn_facts
import whose_turn_open
import whose_turn_signals
import whose_turn_tiers

if TYPE_CHECKING:
    from typing_extensions import Unpack


class PrBalls(unittest.TestCase):
    def test_draft_is_author_since_converted(self) -> None:
        p = pr(isDraft=True, timelineItems=conn(event("ConvertToDraftEvent", T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T2)])

    def test_draft_from_the_start_counts_its_requests(self) -> None:
        # 最初から draft で依頼を付けた PR は、依頼された人のターン（実測 example-org/example-app #2233）。作者は draft のまま
        p = pr(isDraft=True, reviewRequests=requests(user("bob")), timelineItems=conn(requested(user("bob"), T1)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T0), ("bob", "review", T1)])
        self.assertEqual(tiers(p), {"alice": 2, "bob": 0})
        # 依頼の日時が履歴に無くても、draft へ戻した記録が無ければ数える（待ちは作成日から）
        p = pr(isDraft=True, reviewRequests=requests(user("bob")))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T0), ("bob", "review", T0)])

    def test_requests_before_going_back_to_draft_are_not_counted(self) -> None:
        # ready → 依頼 → draft へ戻す: 「直すから待って」。GitHub は依頼を消さないが、作者のターン（draft のまま）
        p = pr(isDraft=True, reviewRequests=requests(user("bob")),
               timelineItems=conn(event("ReadyForReviewEvent", T0), requested(user("bob"), T1),
                                  event("ConvertToDraftEvent", T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T2)])
        self.assertEqual(tiers(p), {"alice": 2})
        self.assertIsNone(whose_turn_signals.review_since(p, "bob"))
        # 日時が履歴に無い依頼は、戻す前の物と見分けられないので数えない
        p = pr(isDraft=True, reviewRequests=requests(user("bob")), timelineItems=conn(event("ConvertToDraftEvent", T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T2)])

    def test_requests_after_going_back_to_draft_are_counted(self) -> None:
        # ready → draft へ戻す → 依頼: 戻した後に頼んだのは「今見てほしい」
        p = pr(isDraft=True, reviewRequests=requests(user("bob"), user("carol")),
               timelineItems=conn(requested(user("carol"), T0), event("ReadyForReviewEvent", T0),
                                  event("ConvertToDraftEvent", T1), requested(user("bob"), T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "draft", T1), ("bob", "review", T2)])
        self.assertEqual(whose_turn_signals.review_since(p, "bob"), T2)

    def test_ci_red_on_every_non_green_value(self) -> None:
        for v in (
            "FAILURE",
            "ERROR",
            "TIMED_OUT",
            "ACTION_REQUIRED",
            "STARTUP_FAILURE",
            "NEW_VALUE",
            ("state", "ERROR"),
        ):
            with self.subTest(v=v):
                p = pr(commits=rollup(checks("SUCCESS", v)))
                self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "ci_red", T2)])

    def test_green_values_are_not_red(self) -> None:
        for v in (
            "SUCCESS",
            "NEUTRAL",
            "SKIPPED",
            "CANCELLED",
            "STALE",
            None,
            "",
            ("state", "PENDING"),
            ("state", "EXPECTED"),
        ):
            with self.subTest(v=v):
                p = pr(commits=rollup(checks(v)))
                self.assertNotIn("ci_red", [r[1] for r in whose_turn_tiers.pr_balls(p)])

    def test_ci_red_keeps_pending_reviewers(self) -> None:
        p = pr(commits=rollup(checks("FAILURE")), reviewRequests=requests(user("bob")))
        self.assertEqual(
            whose_turn_tiers.pr_balls(p), [("alice", "ci_red", T2), ("bob", "review", T0)]
        )

    def test_ci_red_wins_over_changes_requested(self) -> None:
        p = pr(commits=rollup(checks("FAILURE")), reviewDecision="CHANGES_REQUESTED")
        self.assertEqual([r[1] for r in whose_turn_tiers.pr_balls(p)], ["ci_red"])

    def test_changes_requested_plus_pending_reviewer(self) -> None:
        p = pr(
            reviewDecision="CHANGES_REQUESTED",
            reviews=conn(
                review(user("bob"), "CHANGES_REQUESTED", T1),
                review(user("bob"), "COMMENTED", T2),
            ),
            reviewRequests=requests(user("carol")),
            timelineItems=conn(requested(user("carol"), T3)),
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(p), [("alice", "changes_requested", T1), ("carol", "review", T3)]
        )

    def test_changes_requested_then_rerequested_from_everyone_is_the_reviewers_turn(self) -> None:
        """変更要求を出した人全員に依頼し直していれば、ターンはレビュアーにある。依頼より前に誰が最後に喋っても同じ（#1843）"""
        for last in ("alice", "bob"):
            with self.subTest(last=last):
                p = pr(
                    reviewDecision="CHANGES_REQUESTED",
                    reviews=conn(review(user("bob"), "CHANGES_REQUESTED", T0, "ここを直してください")),
                    reviewRequests=requests(user("bob")),
                    timelineItems=conn(requested(user("bob"), T2)),
                    comments=conn(comment(user(last), T1, "見ました" if last == "bob" else "直しました")),
                )
                self.assertFalse(turn.owes_change_requests(p))
                self.assertEqual(
                    whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p)),
                    {"alice": (["awaiting_review"], T2), "bob": (["review"], T2)},
                )
                self.assertEqual(tiers(p), {"alice": 3, "bob": 0})

    def test_a_reply_before_the_rerequest_is_not_counted(self) -> None:
        """変更要求 → 本人がスレッドで「確認しました」（未解決 0） → 作者が再依頼。人ごとの最新の意見は変更要求のまま"""
        p = pr(
            reviewDecision="CHANGES_REQUESTED",
            reviews=conn(
                review(user("bob"), "CHANGES_REQUESTED", T0, "直してください"),
                review(user("bob"), "COMMENTED", T1),
            ),
            reviewThreads=conn(thread(comment(user("bob"), T1, "確認しました"), resolved=True)),
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T2)),
        )
        self.assertEqual(p.opinions.nodes[0].state, "CHANGES_REQUESTED")
        self.assertEqual(tiers(p), {"alice": 3, "bob": 0})

    def test_a_request_resets_the_reviewers_last_word(self) -> None:
        """変更要求に限らない: 依頼より前の本人の発言は数えず、依頼より後に本人が問うたなら相手待ち。
        依頼の日時が履歴に無ければ、全部の発言で見る"""
        asked_before = conn(review(user("bob"), "COMMENTED", T1, "質問です"))
        before = pr(
            reviews=asked_before,
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T2)),
        )
        self.assertEqual(tiers(before)["bob"], 0)
        after = pr(
            reviews=conn(review(user("bob"), "COMMENTED", T3, "質問です")),
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T2)),
        )
        self.assertEqual(tiers(after)["bob"], 3)
        unseen = pr(reviews=asked_before, reviewRequests=requests(user("bob")))
        self.assertEqual(tiers(unseen)["bob"], 3)

    def test_a_reviewers_ack_in_a_resolved_thread_after_the_rerequest_keeps_their_turn(self) -> None:
        """変更要求 → 作者の再依頼 → 本人が解決済みスレッドで相槌（本文の無い COMMENTED つき）の順。
        依頼の後の本人の相槌は何も待たないのでターンはレビュアーにあり、その行に作者の無言の催促も出さない"""
        p = pr(
            reviewDecision="CHANGES_REQUESTED",
            comments=conn(comment(user("alice"), T0, "お願いします")),
            reviews=conn(
                review(user("bob"), "CHANGES_REQUESTED", "2026-08-01T12:00:00Z", "直してください"),
                review(user("bob"), "COMMENTED", T2),
            ),
            reviewThreads=conn(thread(comment(user("bob"), T2, "確認しました"), resolved=True)),
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T1)),
        )
        self.assertEqual(p.opinions.nodes[0].state, "CHANGES_REQUESTED")
        self.assertEqual(tiers(p), {"alice": 3, "bob": 0})
        self.assertEqual([f for f in whose_turn_facts.pr_facts(p, "bob") if "発言なし" in f], [])

    def test_a_rerequested_reviewer_is_shown_the_authors_silence_only_after_speaking_again(self) -> None:
        """依頼より前の本人の発言（変更要求の本文）を起点に作者の無言を催促しない。依頼の後に本人が話していれば出す"""
        def p(*after: Comment) -> whose_turn_open.OpenPr:
            return pr(
                comments=conn(comment(user("alice"), T0, "お願いします"), *after),
                reviews=conn(review(user("bob"), "CHANGES_REQUESTED", "2026-08-01T12:00:00Z", "直してください")),
                reviewDecision="CHANGES_REQUESTED",
                reviewRequests=requests(user("bob")),
                timelineItems=conn(requested(user("bob"), T1)),
            )

        self.assertEqual([f for f in whose_turn_facts.pr_facts(p(), "bob") if "発言なし" in f], [])
        self.assertIn(
            "alice は 08-01 00:00 以降 発言なし",
            whose_turn_facts.pr_facts(p(comment(user("bob"), T3, "まだですか")), "bob"),
        )

    def test_a_question_left_before_the_rerequest_does_not_hold_the_reviewer_back(self) -> None:
        """未解決スレッドで本人が出した問いに作者が答えないまま再依頼したら、作者は答えるターン、本人も依頼を受けたターン。
        依頼より前に返事を待ち始めたスレッドでは相手の番に下げない（持ち主 2026-11-02 の決め。前は相手の番に下げ、
        依頼をし直された PR が誰の自分の番にも出なかった。実測 example-org/example-app #1962）"""
        p = pr(
            reviewThreads=conn(thread(comment(user("bob"), T0, "ここはなぜですか"))),
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T1)),
        )
        self.assertEqual(tiers(p), {"alice": 0, "bob": 0})

    def test_the_authors_answer_in_a_resolved_thread_after_the_rerequest_counts(self) -> None:
        """解決済みスレッドで数えないのは依頼された本人の発言だけ。依頼の後に本人が問い、作者が解決済みスレッドで
        答えたなら作者が最後で、本人のターン"""
        p = pr(
            comments=conn(comment(user("bob"), T2, "質問です")),
            reviewThreads=conn(thread(comment(user("alice"), T3, "答えです"), resolved=True)),
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T1)),
        )
        self.assertEqual(tiers(p)["bob"], 0)

    def test_changes_requested_stays_with_the_author_unless_every_requester_is_asked_again(self) -> None:
        def cr(*said: Review, asked: tuple[Actor, ...] = (), opinions: Optional[Conn[Opinion]] = None) -> whose_turn_open.OpenPr:
            reviews = conn(*said)
            return pr(
                reviewDecision="CHANGES_REQUESTED",
                reviews=reviews,
                latestOpinionatedReviews=opinions or opinions_of(reviews),
                reviewRequests=requests(*asked),
                timelineItems=conn(*(requested(a, T3) for a in asked)),
            )

        bob_cr, carol_cr = review(user("bob"), "CHANGES_REQUESTED", T1), review(user("carol"), "CHANGES_REQUESTED", T1)
        for name, p, owes in (
            ("片方だけに再依頼", cr(bob_cr, carol_cr, asked=(user("bob"),)), True),
            ("両方に再依頼", cr(bob_cr, carol_cr, asked=(user("bob"), user("carol"))), False),
            ("Team 宛は本人への再依頼に数えない", cr(bob_cr, asked=(team(),)), True),
            ("再依頼の後に同じ人がまた変更要求", cr(bob_cr, review(user("bob"), "CHANGES_REQUESTED", T3)), True),
            ("承認に変えた人は数えない", cr(bob_cr, carol_cr, review(user("carol"), "APPROVED", T2), asked=(user("bob"),)), False),
            ("退会済みの変更要求", cr(review(None, "CHANGES_REQUESTED", T1), asked=(user("bob"),)), True),
            ("意見が切れている", cr(bob_cr, asked=(user("bob"),), opinions=conn(
                {"state": "CHANGES_REQUESTED", "author": user("bob")}, total=31)), True),
            ("login を持つ Team 宛でも", cr(bob_cr, asked=({**team(), "login": "bob"},)), True),
            ("集約値が変更要求でない", pr(reviewRequests=requests(user("bob"))), False),
            ("集約値は変更要求だが意見に変更要求が無い", cr(review(user("bob"), "APPROVED", T1), asked=(user("bob"),)), True),
        ):
            with self.subTest(name):
                self.assertEqual(turn.owes_change_requests(p), owes)
                self.assertEqual("changes_requested" in [k for _, k, _ in whose_turn_tiers.pr_balls(p)], owes)

    def test_the_queries_read_each_reviewers_latest_opinion(self) -> None:
        for q in (whose_turn_open.PR_QUERY, whose_turn_open.LEGACY_PR_QUERY):
            self.assertIn(turn.OPINIONS, q)

    def test_review_since_is_that_reviewers_latest_request(self) -> None:
        p = pr(
            reviewRequests=requests(user("bob"), user("carol")),
            timelineItems=conn(
                requested(user("bob"), T1),
                requested(user("bob"), T2),
                requested(user("carol"), T3),
            ),
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(p),
            [
                ("bob", "review", T2),
                ("carol", "review", T3),
                ("alice", "awaiting_review", T3),
            ],
        )

    def test_bot_request_does_not_count(self) -> None:
        p = pr(
            reviewRequests=requests(bot()), reviews=conn(review(bot(), "COMMENTED", T1))
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1)])

    def test_team_request_shows_slug(self) -> None:
        p = pr(reviewRequests=requests(team()))
        self.assertEqual(
            whose_turn_tiers.pr_balls(p),
            [("org/team", "review", T0), ("alice", "awaiting_review", T0)],
        )

    def test_approved_is_authors_merge(self) -> None:
        p = pr(
            reviewDecision="APPROVED", reviews=conn(review(user("bob"), "APPROVED", T2))
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "merge", T2)])

    def test_approved_with_pending_request_waits_on_reviewer(self) -> None:
        p = pr(reviewDecision="APPROVED", reviewRequests=requests(user("carol")))
        self.assertEqual(
            whose_turn_tiers.pr_balls(p),
            [("carol", "review", T0), ("alice", "awaiting_review", T0)],
        )

    def test_pending_request_keeps_the_author_visible(self) -> None:
        # 依頼を出した瞬間に作者の一覧から PR が消えると、依頼を出したこと自体が見えなくなる
        p = pr(
            reviewRequests=requests(user("bob")),
            timelineItems=conn(requested(user("bob"), T2)),
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(p),
            [("bob", "review", T2), ("alice", "awaiting_review", T2)],
        )

    def test_pending_request_does_not_add_a_second_author_row(self) -> None:
        # 作者に行があるときに足すと merge_rows が since を min() で倒し、日数が依頼日まで戻る
        red = pr(
            commits=rollup(checks("FAILURE")), reviewRequests=requests(user("bob"))
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(red), [("alice", "ci_red", T2), ("bob", "review", T0)]
        )
        talking = pr(
            reviewRequests=requests(user("bob")),
            reviewThreads=conn(
                thread(comment(user("bob"), T3, "直してください")),
            ),
        )
        self.assertNotIn("awaiting_review", [k for _, k, _ in whose_turn_tiers.pr_balls(talking)])

    def test_pending_request_is_last_even_before_anyone_speaks(self) -> None:
        # waiting は「最後に発言したのが本人」で立つ。誰も喋っていない PR でも相手待ちに落とす
        self.assertEqual(whose_turn_tiers.tier(pr(), "alice", ["awaiting_review"], 1, False), 3)
        self.assertEqual(whose_turn_tiers.tier(pr(), "alice", ["awaiting_review"], 1, True), 3)

    def test_human_comment_without_request_is_rerequest(self) -> None:
        p = pr(
            reviews=conn(
                review(bot(), "COMMENTED", T1), review(user("bob"), "COMMENTED", T2)
            )
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "rerequest", T2)])

    def test_authors_own_reply_review_is_not_a_human_review(self) -> None:
        p = pr(
            reviews=conn(
                review(bot(), "COMMENTED", T1), review(user("alice"), "COMMENTED", T2)
            )
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1)])

    def test_never_requested_counts_from_ready_for_review(self) -> None:
        p = pr(
            timelineItems=conn(
                event("ConvertToDraftEvent", T1), event("ReadyForReviewEvent", T3)
            )
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T3)])

    def test_never_asked_counts_from_the_last_commit(self) -> None:
        # 作成から寝かせた期間は「待ち」ではない。最後に push した日から数える
        p = pr(commits=rollup(None, at=T3))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T3)])

    def test_asking_a_human_once_is_not_never_asked(self) -> None:
        # 人に頼んだ履歴があれば、依頼が消えていても「未依頼」ではない
        p = pr(timelineItems=conn(requested(user("bob"), T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "review_requested", T2)])

    def test_team_request_counts_as_asking(self) -> None:
        p = pr(timelineItems=conn(requested(team(), T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "review_requested", T2)])

    def test_bot_only_request_history_is_still_never_asked(self) -> None:
        # Copilot だけに頼んだ PR は、人から見れば誰にも渡っていない
        p = pr(timelineItems=conn(requested(bot(), T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1)])

    def test_unknown_decision_is_visible(self) -> None:
        p = pr(reviewDecision="SOMETHING_NEW")
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unclassified", T0)])

    def test_pr_without_any_review_yet_is_never_asked(self) -> None:
        """レビューが 1 件も無い間 reviewDecision は null。分類なしに落とすと最上段に出る"""
        self.assertEqual(
            whose_turn_tiers.pr_balls(pr(reviewDecision=None)), [("alice", "unrequested", T1)]
        )

    def test_deleted_author_does_not_crash(self) -> None:
        p = pr(author=None)
        self.assertEqual(whose_turn_tiers.pr_balls(p)[0][0], None)

    # ---- 会話の状態（未解決スレッド・assignee）

    def test_threads_answered_by_author_go_back_to_opener(self) -> None:
        p = pr(
            reviews=conn(review(user("bob"), "COMMENTED", T1)),
            reviewThreads=conn(
                thread(comment(user("bob"), T1), comment(user("alice"), T2)),
                thread(comment(user("bob"), T1), comment(user("alice"), T3)),
            ),
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(p), [("alice", "rerequest", T1), ("bob", "recheck", T2)]
        )

    def test_threads_waiting_on_author_add_author_row(self) -> None:
        p = pr(
            reviews=conn(review(user("bob"), "COMMENTED", T1)),
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T1),
                    comment(user("alice"), T2),
                    comment(user("bob"), T3),
                )
            ),
        )
        # 1 つのスレッドは 2 人に載る——返す作者と、返事を待っている指摘した側
        self.assertEqual(
            whose_turn_tiers.pr_balls(p),
            [
                ("alice", "rerequest", T1),
                ("alice", "thread_reply", T3),
                ("bob", "awaiting_reply", T3),
            ],
        )

    def test_resolved_bot_only_and_author_only_threads_make_no_rows(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T1), comment(user("alice"), T2), resolved=True
                ),
                thread(comment(bot(), T1)),
                thread(comment(bot(), T1), comment(user("alice"), T2)),
            )
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1)])

    def test_assignee_other_than_author_gets_row_since_assigned(self) -> None:
        p = pr(
            assignees=conn(user("alice"), user("bob")),
            timelineItems=conn(assigned("bob", T2)),
        )
        self.assertEqual(
            whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1), ("bob", "assigned", T2)]
        )

    # ---- 持ち主（返答できる assignee に作者がいなければその全員）

    def test_owners_are_the_assignees_only_when_the_author_is_not_one(self) -> None:
        self.assertEqual(turn.owners(pr()), ["alice"])
        self.assertEqual(turn.owners(pr(assignees=conn(user("alice"), user("bob")))), ["alice"])
        self.assertEqual(turn.owners(pr(assignees=conn(user("bob"), user("carol")))), ["bob", "carol"])
        # Bot の起票（dependabot 等）も退会済みの作者も、assignee に入りようがない
        for author in (bot("dependabot"), None):
            with self.subTest(author=author):
                p = pr(author=author, assignees=conn(user("bob")))
                self.assertEqual(turn.owners(p), ["bob"])
                self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "unrequested", T1)])

    def test_only_other_assignees_take_over_every_author_row(self) -> None:
        p = pr(
            commits=rollup(checks("FAILURE")),
            assignees=conn(user("bob"), user("carol")),
            timelineItems=conn(assigned("bob", T1), assigned("carol", T3)),
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "ci_red", T2), ("carol", "ci_red", T3)])

    def test_draft_moves_to_the_assignee_too(self) -> None:
        p = pr(isDraft=True, assignees=conn(user("bob")), timelineItems=conn(assigned("bob", T2)))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "draft", T2)])

    def test_review_wait_moves_to_the_assignee_and_is_not_doubled(self) -> None:
        asked = pr(reviewRequests=requests(user("carol")), assignees=conn(user("bob")))
        self.assertEqual(whose_turn_tiers.pr_balls(asked), [("carol", "review", T0), ("bob", "awaiting_review", T0)])
        red = pr(commits=rollup(checks("FAILURE")), reviewRequests=requests(user("carol")), assignees=conn(user("bob")))
        self.assertEqual(whose_turn_tiers.pr_balls(red), [("bob", "ci_red", T2), ("carol", "review", T0)])

    def test_review_wait_is_judged_per_owner(self) -> None:
        p = pr(
            reviewRequests=requests(user("dave")),
            assignees=conn(user("bob"), user("carol")),
            reviewThreads=conn(thread(comment(user("bob"), T1, "ここ要りますか"), comment(user("carol"), T2))),
        )
        rows = whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))
        self.assertEqual(rows["bob"][0], ["recheck"])
        self.assertEqual(rows["carol"][0], ["awaiting_review"])

    def test_authors_other_roles_stay_with_the_author(self) -> None:
        p = pr(assignees=conn(user("bob")), pending=whose_turn_open.Pending("alice", 1, T2))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "unrequested", T1), ("alice", "pending_review", T2)])

    def test_the_owner_sides_own_reply_is_not_a_human_review(self) -> None:
        for replier in ("alice", "bob"):
            with self.subTest(replier=replier):
                p = pr(assignees=conn(user("bob")), reviews=conn(review(user(replier), "COMMENTED", T2)))
                self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "unrequested", T1)])

    def test_the_holders_own_question_keeps_the_review_wait(self) -> None:
        p = pr(
            reviewRequests=requests(user("carol")),
            assignees=conn(user("bob")),
            reviewThreads=conn(thread(comment(user("bob"), T1, "この仕様で合っていますか"))),
        )
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["bob"][0], ["awaiting_review"])
        self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"][0], 3)

    def test_a_reviewers_own_question_still_decides_their_tier(self) -> None:
        p = pr(reviewThreads=conn(thread(comment(user("carol"), T1, "これは？"))), pending=whose_turn_open.Pending("carol", 1, T2))
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["carol"][0], ["pending_review", "awaiting_reply"])
        self.assertEqual(whose_turn_tiers.pr_tiers(p)["carol"][0], 3)

    def test_the_owners_unsent_draft_is_their_row_while_a_review_is_requested(self) -> None:
        p = pr(reviewRequests=requests(user("carol")), timelineItems=conn(requested(user("carol"), T0)),
               pending=whose_turn_open.Pending("alice", 1, T2))
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["alice"], (["pending_review"], T2))
        self.assertEqual(whose_turn_tiers.pr_tiers(p)["alice"][0], 2)

    def test_received_threads_do_not_pull_the_wait_back_before_the_handover(self) -> None:
        p = pr(
            assignees=conn(user("bob")),
            timelineItems=conn(assigned("bob", T3)),
            reviewThreads=conn(
                thread(comment(user("carol"), T0, "これは？")),
                thread(comment(user("bob"), T0, "この仕様で合っていますか")),
            ),
            pending=whose_turn_open.Pending("bob", 1, T0),
        )
        rows = whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))
        self.assertEqual(rows["bob"][1], T3)
        self.assertEqual(rows["carol"], (["awaiting_reply"], T0))
        self.assertEqual(rows["alice"], (["thread_reply"], T0))

    def test_the_author_who_assigned_themselves_keeps_the_wait(self) -> None:
        p = pr(
            commits=rollup(checks("FAILURE")),
            assignees=conn(user("alice"), user("bob")),
            timelineItems=conn(assigned("alice", T3), assigned("bob", T2)),
        )
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "ci_red", T2), ("bob", "assigned", T2)])

    def test_two_owners_share_every_formal_row(self) -> None:
        dave = user("dave")
        shared: dict[str, PrAnswer] = {
            "ci_red": PrAnswer(commits=rollup(checks("FAILURE"))),
            "changes_requested": PrAnswer(reviewDecision="CHANGES_REQUESTED", reviews=conn(review(dave, "CHANGES_REQUESTED", T1))),
            "merge": PrAnswer(reviewDecision="APPROVED", reviews=conn(review(dave, "APPROVED", T1))),
            "rerequest": PrAnswer(reviews=conn(review(dave, "COMMENTED", T1))),
            "review_requested": PrAnswer(timelineItems=conn(requested(dave, T1))),
            "unclassified": PrAnswer(reviewDecision="NEW_VALUE"),
        }
        for kind, kw in shared.items():
            with self.subTest(kind=kind):
                both: PrAnswer = {**kw, "assignees": conn(user("bob"), user("carol"))}
                two = pr(**both)
                alone: PrAnswer = {**kw, "assignees": conn(user("bob"))}
                self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(two))["bob"][0], [kind])
                self.assertEqual(tiers(two), {"bob": 1, "carol": 1})
                self.assertEqual(whose_turn_tiers.pr_tiers(pr(**alone))["bob"][0], 0)

    def test_two_owners_keep_their_own_rows_to_themselves(self) -> None:
        two = conn(user("bob"), user("carol"))
        rechecks = pr(
            assignees=two,
            reviewThreads=conn(thread(comment(user("bob"), T1, "ここは？"), comment(user("alice"), T2, "意図どおり"))),
        )
        self.assertEqual(tiers(rechecks), {"bob": 0, "carol": 2})
        asked = pr(assignees=two, reviewRequests=requests(user("bob")))
        self.assertEqual(tiers(asked), {"bob": 0, "carol": 3})
        red_draft = pr(assignees=two, isDraft=True, commits=rollup(checks("FAILURE")))
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(red_draft)), {"bob": (["draft"], T0), "carol": (["draft"], T0)})
        self.assertEqual(tiers(red_draft), {"bob": 2, "carol": 2})

    def test_an_assignees_open_question_to_the_other_side(self) -> None:
        p = pr(
            assignees=conn(user("bob"), user("carol")),
            reviewThreads=conn(thread(comment(user("bob"), T1, "この仕様で合っていますか"))),
        )
        self.assertEqual(
            whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p)),
            {
                "bob": (["unrequested"], T1),
                "carol": (["unrequested", "thread_reply"], T1),
                "alice": (["thread_reply"], T1),
            },
        )
        self.assertEqual(tiers(p), {"bob": 2, "carol": 1, "alice": 1})

    def test_unanswerable_assignees_are_not_handed_the_pr(self) -> None:
        for nobody in (bot("Copilot"), None, mannequin("old-bob")):
            with self.subTest(assignee=nobody):
                p = pr(assignees=conn(nobody), comments=conn(comment(user("alice"), T3, "お願いします")))
                self.assertEqual(turn.owners(p), ["alice"])
                self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "unrequested", T1)])
                self.assertEqual(whose_turn_tiers.pr_tiers(p), {"alice": (2, T1)})

    def test_handed_over_only_when_the_author_left_themselves_out(self) -> None:
        for assignees, legacy, want in (
            ((user("alice"),), False, False),
            ((user("alice"), user("bob")), False, False),
            ((user("bob"),), False, True),
            ((bot("Copilot"),), False, False),
            ((bot("Copilot"),), True, True),
            ((user("alice"), user("bob")), True, False),
            ((), False, False),
        ):
            with self.subTest(assignees=assignees, legacy=legacy):
                p = pr(assignees=conn(*assignees), kinds_unknown=legacy)
                self.assertEqual(turn.handed_to_others(p), want)
                self.assertEqual(turn.author_holds_handed(p), want and legacy)
                self.assertEqual(turn.owners(p) != ["alice"], want and not legacy)

    def test_mixed_assignees_hand_the_pr_to_the_people_only(self) -> None:
        p = pr(assignees=conn(user("bob"), bot("Copilot")), commits=rollup(checks("FAILURE")))
        self.assertEqual(turn.owners(p), ["bob"])
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "ci_red", T2)])
        self.assertIn("assignee: bob, Copilot", whose_turn_facts.pr_facts(p, "dave"))
        alice = whose_turn_facts.pr_facts(p, "alice")
        self.assertIn("担当に渡した PR（担当は bob）", alice)
        self.assertIn("assignee: Copilot", alice)
        kept = pr(assignees=conn(user("alice"), bot("Copilot")))
        self.assertEqual(whose_turn_tiers.pr_balls(kept), [("alice", "unrequested", T1)])

    def test_two_human_reviewers_each_see_someone_else_can_move_it(self) -> None:
        self.assertEqual(tiers(pr(reviewRequests=requests(user("bob"), user("carol")))), {"bob": 1, "carol": 1, "alice": 3})
        self.assertEqual(tiers(pr(reviewRequests=requests(user("bob"), bot()))), {"bob": 0, "alice": 3})

    def test_tier_shared_review_second_and_waiting_last(self) -> None:
        def t(kinds: list[whose_turn_signals.Signal], reviewers: int, waiting: bool, shared: bool = False, who: str = "bob", **kw: Unpack[PrAnswer]) -> int:
            return whose_turn_tiers.tier(pr(**kw), who, kinds, reviewers, waiting, shared)

        self.assertEqual(t(["review"], 2, False), 1)
        self.assertEqual(t(["review"], 1, False), 0)
        self.assertEqual(t(["review_requested"], 3, False), 0)
        self.assertEqual(t(["recheck"], 3, False), 0)
        self.assertEqual(t(["ci_red", "review"], 3, False), 0)
        # 相手の返事待ちは、依頼先が何人でも最後
        self.assertEqual(t(["review"], 1, True), 3)
        self.assertEqual(t(["review"], 2, True), 3)
        self.assertEqual(t(["rerequest"], 1, True), 3)
        # 相手にも返すターンが残っているなら、その人が全部片づけても PR は終わらない
        self.assertEqual(t(["recheck"], 1, False, True), 1)
        self.assertEqual(t(["thread_reply"], 1, False, True), 1)
        # 渡していない PR は誰も待っていないが、動かせるのは本人だけ。相手待ちより上
        self.assertEqual(t(["unrequested"], 0, False, who="alice"), 2)
        self.assertEqual(t(["draft"], 0, False, who="alice"), 2)

    def test_tier_drops_follow_up_when_only_the_author_can_clear_the_blocker(self) -> None:
        def t(who: str, **kw: Unpack[PrAnswer]) -> int:
            return whose_turn_tiers.tier(pr(**kw), who, ["recheck"], 1, False)

        self.assertEqual(t("bob"), 0)
        # main 未追従・衝突・CI 赤はブランチを持つ作者しか外せない。残りが再確認だけなら最後
        self.assertEqual(t("bob", mergeStateStatus="BEHIND"), 3)
        self.assertEqual(t("bob", mergeStateStatus="DIRTY"), 3)
        self.assertEqual(t("bob", commits=rollup(checks("FAILURE"))), 3)
        # 作者自身は外せる側なので降ろさない
        self.assertEqual(t("alice", mergeStateStatus="BEHIND"), 0)

    def test_tier_keeps_follow_up_up_when_real_work_remains(self) -> None:
        # 同じ PR に未消化のレビュー依頼があるなら、作者が詰まっていてもその人しかできない仕事が残る
        self.assertEqual(
            whose_turn_tiers.tier(
                pr(mergeStateStatus="BEHIND"),
                "bob",
                ["review", "recheck"],
                1,
                False,
            ),
            0,
        )
        # 相手の返事待ちは shared より強い
        self.assertEqual(whose_turn_tiers.tier(pr(), "bob", ["review"], 1, True, True), 3)

    def test_owes_thread_covers_both_directions_of_unresolved_threads(self) -> None:
        self.assertTrue(whose_turn_signals.owes_thread(["recheck"]))
        self.assertTrue(whose_turn_signals.owes_thread(["merge", "thread_reply"]))
        self.assertFalse(whose_turn_signals.owes_thread(["rerequest", "review"]))

    def test_shared_balls_needs_two_people_with_thread_turns(self) -> None:
        both: whose_turn_signals.Merged = {
            "alice": (["merge", "thread_reply"], T1),
            "bob": (["recheck"], T2),
            "carol": (["review"], T3),
        }
        self.assertEqual(whose_turn_tiers.shared_balls(both), {"alice", "bob"})
        one_side: whose_turn_signals.Merged = {
            "alice": (["rerequest", "thread_reply"], T1),
            "bob": (["review"], T2),
        }
        self.assertEqual(whose_turn_tiers.shared_balls(one_side), set())
        two_openers: whose_turn_signals.Merged = {"bob": (["recheck"], T1), "carol": (["recheck"], T2)}
        self.assertEqual(whose_turn_tiers.shared_balls(two_openers), {"bob", "carol"})
        self.assertEqual(whose_turn_tiers.shared_balls({}), set())

    def test_same_name_rerun_uses_the_last_run(self) -> None:
        p = pr(commits=rollup(runs(("chk", "FAILURE", T1), ("chk", "SUCCESS", T2))))
        self.assertNotIn("ci_red", [r[1] for r in whose_turn_tiers.pr_balls(p)])

    def test_same_name_rerun_that_fails_last_is_red(self) -> None:
        p = pr(commits=rollup(runs(("chk", "SUCCESS", T1), ("chk", "FAILURE", T2))))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "ci_red", T2)])

    def test_running_rerun_outranks_the_old_failure(self) -> None:
        p = pr(commits=rollup(runs(("chk", "FAILURE", T2), ("chk", None, None))))
        self.assertNotIn("ci_red", [r[1] for r in whose_turn_tiers.pr_balls(p)])

    def test_different_names_are_not_collapsed(self) -> None:
        p = pr(commits=rollup(runs(("a", "SUCCESS", T2), ("b", "FAILURE", T1))))
        self.assertEqual(whose_turn_tiers.pr_balls(p), [("alice", "ci_red", T1)])

    def test_merge_rows_joins_kinds_and_keeps_oldest(self) -> None:
        rows: list[whose_turn_signals.Row] = [
            ("a", "rerequest", T2),
            ("a", "thread_reply", T1),
            ("b", "recheck", T3),
        ]
        self.assertEqual(
            whose_turn_signals.merge_rows(rows),
            {"a": (["rerequest", "thread_reply"], T1), "b": (["recheck"], T3)},
        )


class WaitingOnOthers(unittest.TestCase):
    def test_author_who_answered_every_thread_and_spoke_last_is_waiting(self) -> None:
        p = pr(
            reviews=conn(review(user("bob"), "COMMENTED", T1, "見た")),
            reviewThreads=conn(
                thread(comment(user("bob"), T1), comment(user("alice"), T2))
            ),
            comments=conn(comment(user("alice"), T3, "全部返しました")),
        )
        rows = whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))
        self.assertEqual(rows["alice"][0], ["rerequest"])
        self.assertTrue(whose_turn_tiers.waiting_on_others(p, "alice", rows["alice"][0]))
        # 同じ PR でも、確認するターンのスレッドを持つ側は待っていない
        self.assertFalse(whose_turn_tiers.waiting_on_others(p, "bob", rows["bob"][0]))

    def test_reviewer_who_asked_a_question_is_waiting(self) -> None:
        p = pr(
            reviewRequests=requests(user("bob")),
            comments=conn(comment(user("bob"), T2, "これは顧客テナントですか")),
        )
        rows = whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))
        self.assertEqual(rows["bob"][0], ["review"])
        self.assertTrue(whose_turn_tiers.waiting_on_others(p, "bob", rows["bob"][0]))

    def test_author_who_still_owes_thread_replies_is_not_waiting(self) -> None:
        p = pr(
            reviews=conn(review(user("bob"), "COMMENTED", T1, "見た")),
            reviewThreads=conn(thread(comment(user("bob"), T1))),
            comments=conn(comment(user("alice"), T3, "main を取り込みました")),
        )
        kinds = whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["alice"][0]
        self.assertIn("thread_reply", kinds)
        self.assertFalse(whose_turn_tiers.waiting_on_others(p, "alice", kinds))

    def test_authors_unrelated_comment_does_not_take_back_the_ball(self) -> None:
        """自分が立てたスレッドに作者が未返信なら、作者が別件で喋っても作者のターン"""
        p = pr(
            reviewThreads=conn(thread(comment(user("bob"), T1, "ここが変"))),
            comments=conn(comment(user("alice"), T3, "別件のメモです")),
        )
        self.assertTrue(whose_turn_tiers.waiting_on_others(p, "bob", ["review"]))
        # 作者の側は逆で、返すターンがあるので相手待ちではない
        self.assertFalse(whose_turn_tiers.waiting_on_others(p, "alice", ["thread_reply"]))

    def test_reviewer_who_has_not_spoken_is_not_waiting(self) -> None:
        p = pr(
            reviewRequests=requests(user("bob")),
            comments=conn(comment(user("alice"), T2, "レビューをお願いします")),
        )
        self.assertFalse(whose_turn_tiers.waiting_on_others(p, "bob", ["review"]))

    def test_no_post_at_all_is_not_waiting(self) -> None:
        self.assertFalse(whose_turn_tiers.waiting_on_others(pr(), "alice", ["unrequested"]))

    def test_bot_post_does_not_end_the_conversation(self) -> None:
        p = pr(
            comments=conn(comment(user("alice"), T1, "扱いはお任せします")),
            reviews=conn(review(bot(), "COMMENTED", T3, "自動レビュー")),
        )
        self.assertTrue(whose_turn_tiers.waiting_on_others(p, "alice", ["unrequested"]))
