"""whose-turn の試験の部品: 前回の判定の思い出し（Recall）・PR の事実（PrFacts）・保留（Pending）・参照（References）・確かめていない返事（UnverifiedReplies）。"""
from __future__ import annotations

import unittest

from gh_answers import bot, requests, Review, user
from whose_turn_suite_fixtures import (
    assigned, checks, comment, conn, full_history, Head, issue, pr, PrAnswer, requested, review, rollup, T0, T1, T2, T3, thread, tiers,
)
import ghnode
import whose_turn_facts
import whose_turn_open
import whose_turn_posts
import whose_turn_signals
import whose_turn_tiers
from typed_values import given


class Recall(unittest.TestCase):
    """呼び戻し（recall）と、依頼か呼び戻しより前の待ちのスレッド（before_turn）。実測は example-org/example-app の 2026-10-30"""

    @staticmethod
    def pushed(at: str) -> Head:
        return {"nodes": [{"commit": {"committedDate": at, "statusCheckRollup": None}}]}

    def test_push_and_a_mention_after_the_reviewers_last_word_calls_the_reviewer_back(self) -> None:
        # #2131 の形: bob がレビューを出した後、作者が push し、コメントで @bob と呼んだ（依頼のボタンは使っていない）
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T0, "見た")),
               commits=self.pushed(T1),
               comments=conn(comment(user("alice"), T2, "@bob 直したので承認をお願いします")))
        self.assertEqual(whose_turn_signals.recall_since(p, "bob"), T2)
        self.assertIn(("bob", "recall", T2), whose_turn_tiers.pr_balls(p))
        self.assertEqual(tiers(p)["bob"], 0)
        self.assertIn("bob の最後の発言の後に push と @ のメンション", " ".join(whose_turn_facts.pr_facts(p, "bob")))
        # 呼びかけが push より前でも、どちらも最後の発言の後なら立ち、始まりは遅い方
        early = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T2),
                   comments=conn(comment(user("alice"), T1, "@bob 直します。済んだら見てください")))
        self.assertEqual(whose_turn_signals.recall_since(early, "bob"), T2)

    def test_no_push_after_the_reviewers_last_word_is_not_a_recall(self) -> None:
        # #2181 の形: push は bob の最後の発言より前で、その後の呼びかけは「先にお知らせ」
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T1, "見た")),
               commits=self.pushed(T0),
               comments=conn(comment(user("alice"), T2, "@bob 先にお知らせです。これから直します")))
        self.assertIsNone(whose_turn_signals.recall_since(p, "bob"))
        self.assertNotIn("bob", tiers(p))

    def test_a_push_without_a_mention_is_not_a_recall(self) -> None:
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T1),
               comments=conn(comment(user("alice"), T2, "直しました")))
        self.assertIsNone(whose_turn_signals.recall_since(p, "bob"))
        # 呼んだのが持ち主でない人なら数えない
        other = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T1),
                   comments=conn(comment(user("carol"), T2, "@bob これ見ました？")))
        self.assertIsNone(whose_turn_signals.recall_since(other, "bob"))

    def test_the_reviewers_word_after_the_call_ends_the_recall(self) -> None:
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T1),
               comments=conn(comment(user("alice"), T2, "@bob お願いします"), comment(user("bob"), T3, "見ます")))
        self.assertIsNone(whose_turn_signals.recall_since(p, "bob"))

    def test_a_reviewer_still_requested_or_an_owner_is_not_recalled(self) -> None:
        # 依頼が残っていれば review の行が立つので、呼び戻しは重ねない。持ち主は呼び戻しの相手にならない
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T1),
               reviewRequests=requests(user("bob")),
               timelineItems=conn(requested(user("bob"), T2)),
               comments=conn(comment(user("alice"), T3, "@bob お願いします")))
        self.assertIsNone(whose_turn_signals.recall_since(p, "bob"))
        self.assertIsNone(whose_turn_signals.recall_since(p, "alice"))

    def test_a_reviewer_of_a_handed_pr_is_recalled_by_the_one_who_took_it(self) -> None:
        # #1928 の形: 作者が carol に渡した PR で、作者 alice はレビュアーの側。受けた carol が push して @alice と呼んだ
        p = pr(assignees=conn(user("carol")),
               reviews=conn(review(user("alice"), "COMMENTED", T0, "見た")),
               commits=self.pushed(T2),
               comments=conn(comment(user("carol"), T1, "@alice 直しました。見てください")))
        self.assertEqual(whose_turn_signals.recall_since(p, "alice"), T2)
        self.assertEqual(tiers(p)["alice"], 0)

    def test_threads_waiting_from_before_the_recall_do_not_make_it_the_others_turn(self) -> None:
        # 呼び戻しより前に bob が待ち始めたスレッドでも、相手の番に下げない
        old = thread(comment(user("bob"), T0, "ここはなぜですか"))
        p = pr(reviews=conn(review(user("bob"), "COMMENTED", T0)), commits=self.pushed(T1), reviewThreads=conn(old),
               comments=conn(comment(user("alice"), T2, "@bob 直したので見てください")))
        self.assertTrue(whose_turn_signals.before_turn(p, "bob", p.threads.nodes[0]))
        self.assertEqual(tiers(p)["bob"], 0)
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["bob"], (["recall"], T2))

    def test_threads_waiting_from_before_the_request_do_not_make_it_the_others_turn(self) -> None:
        # #1962 の形: bob が待ちのスレッドを立てた後、作者が bob にレビューを依頼し直した。依頼より前の待ちでは相手の番にしない
        old = thread(comment(user("bob"), T0, "ここはなぜですか"))
        p = pr(reviewRequests=requests(user("bob")), timelineItems=conn(requested(user("bob"), T1)),
               reviewThreads=conn(old))
        self.assertTrue(whose_turn_signals.before_turn(p, "bob", p.threads.nodes[0]))
        self.assertEqual(tiers(p)["bob"], 0)
        # 日数は依頼の日から数える（古い待ちのスレッドの日へ引き戻さない）
        self.assertEqual(whose_turn_signals.merge_rows(whose_turn_tiers.pr_balls(p))["bob"], (["review"], T1))
        # 依頼の後に書いた待ちのスレッドは、これまでどおり相手の番
        new = thread(comment(user("bob"), T2, "ここはなぜですか"))
        q = pr(reviewRequests=requests(user("bob")), timelineItems=conn(requested(user("bob"), T1)),
               reviewThreads=conn(new))
        self.assertFalse(whose_turn_signals.before_turn(q, "bob", q.threads.nodes[0]))
        self.assertEqual(tiers(q)["bob"], 3)


class PrFacts(unittest.TestCase):
    def test_red_check_names(self) -> None:
        p = pr(commits=rollup(checks("FAILURE", ("state", "ERROR"), "SUCCESS")))
        self.assertIn("CI 赤: chk0, ctx1", whose_turn_facts.pr_facts(p))

    def test_behind_only_matters_when_approved(self) -> None:
        self.assertEqual(
            [f for f in whose_turn_facts.pr_facts(pr(mergeStateStatus="BEHIND")) if "BEHIND" in f],
            [],
        )
        facts = whose_turn_facts.pr_facts(pr(mergeStateStatus="BEHIND", reviewDecision="APPROVED"))
        self.assertTrue(any("BEHIND" in f for f in facts))

    def test_thread_breakdown_and_last_speaker(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(comment(user("bob"), T1), comment(user("alice"), T2)),
                thread(comment(user("bob"), T1)),
                thread(comment(bot(), T1), comment(user("alice"), T2)),
                thread(comment(bot(), T1)),
            ),
            comments=conn(comment(user("carol"), T3, "x")),
        )
        facts = whose_turn_facts.pr_facts(p)
        self.assertIn(
            "未解決 4 スレッド（bob が再確認 1・alice が返答 1・人は alice だけ 1・Bot だけ 1）",
            facts,
        )
        self.assertIn("最後の発言: carol（08-04 00:00）", facts)

    def test_outdated_threads_are_counted_but_do_not_change_whose_turn(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(comment(user("bob"), T1), outdated=True),
                thread(comment(user("bob"), T1)),
            )
        )
        self.assertIn(
            "未解決 2 スレッド（alice が返答 2（1 は差分が動いた））", whose_turn_facts.pr_facts(p)
        )
        self.assertEqual(
            [r for r in whose_turn_tiers.pr_balls(p) if r[1] == "thread_reply"],
            [("alice", "thread_reply", T1)],
        )

    def test_a_deleted_writer_is_not_counted_under_a_living_authors_name(self) -> None:
        note = thread(comment(user("alice"), T1, "自分メモ"), comment(None, T2, "同感"))
        self.assertIn("未解決 1 スレッド（人は alice, 退会済み だけ 1）", whose_turn_facts.pr_facts(pr(reviewThreads=conn(note))))

    def test_deleted_author_falls_back_to_the_role_word(self) -> None:
        p = pr(
            author=None,
            reviewThreads=conn(thread(comment(user("bob"), T1))),
        )
        self.assertIn("未解決 1 スレッド（作者 が返答 1）", whose_turn_facts.pr_facts(p))

    def test_assignee_fact(self) -> None:
        self.assertIn(
            "assignee: bob", whose_turn_facts.pr_facts(pr(assignees=conn(user("bob"))))
        )

    def test_author_is_named_only_when_the_reader_is_not_the_author(self) -> None:
        self.assertIn("作者: alice", whose_turn_facts.pr_facts(pr(), "bob"))
        self.assertNotIn("作者: alice", whose_turn_facts.pr_facts(pr(), "alice"))
        self.assertIn("作者: 退会済み", whose_turn_facts.pr_facts(pr(author=None), "bob"))

    def test_each_side_reads_its_role_once_handed_over(self) -> None:
        p = pr(body="入口の検査を足します。", additions=3, deletions=1, changedFiles=2,
               assignees=conn(user("bob"), user("carol")))
        alice = whose_turn_facts.pr_facts(p, "alice", intro=True)
        self.assertIn("担当に渡した PR（担当は bob, carol）", alice)
        self.assertEqual([f for f in alice if f.startswith(("作者:", "担当として", "本文:", "規模:"))], [])
        self.assertIn("担当として受けた PR（起票は alice）", whose_turn_facts.pr_facts(p, "bob"))
        dave = whose_turn_facts.pr_facts(p, "dave")
        self.assertIn("作者: alice", dave)
        self.assertEqual([f for f in dave if f.startswith("担当")], [])
        kept = pr(assignees=conn(user("alice"), user("bob")))
        self.assertEqual([f for f in whose_turn_facts.pr_facts(kept, "alice") if f.startswith("担当")], [])

    def test_assignee_line_does_not_repeat_the_role_line(self) -> None:
        def line(p: whose_turn_open.OpenPr, who: str) -> list[str]:
            return [f for f in whose_turn_facts.pr_facts(p, who) if f.startswith("assignee:")]

        two = pr(assignees=conn(user("bob"), user("carol")))
        self.assertEqual(line(two, "alice"), [])
        self.assertEqual(line(two, "bob"), ["assignee: carol"])
        self.assertEqual(line(two, "dave"), ["assignee: bob, carol"])
        kept = pr(assignees=conn(user("alice"), user("bob")))
        self.assertEqual(line(kept, "alice"), ["assignee: bob"])
        self.assertEqual(line(kept, "bob"), ["assignee: bob"])

    def test_author_only_blockers_name_who_can_clear_them(self) -> None:
        red = pr(commits=rollup(checks("FAILURE")))
        self.assertIn(
            "CI 赤: chk0。外せるのは作者の alice だけ", whose_turn_facts.pr_facts(red, "bob")
        )
        self.assertIn("CI 赤: chk0", whose_turn_facts.pr_facts(red, "alice"))
        behind = pr(mergeStateStatus="BEHIND", reviewDecision="APPROVED")
        self.assertIn(
            "main 未追従（BEHIND）。マージ前に取り込みが要る。外せるのは作者の alice だけ",
            whose_turn_facts.pr_facts(behind, "bob"),
        )

    def test_blockers_name_the_assignees_once_handed_over(self) -> None:
        red = pr(commits=rollup(checks("FAILURE")), assignees=conn(user("bob"), user("carol")))
        for reader in ("alice", "dave"):
            self.assertIn("CI 赤: chk0。外せるのは担当の bob, carol だけ", whose_turn_facts.pr_facts(red, reader))
        self.assertIn("CI 赤: chk0", whose_turn_facts.pr_facts(red, "bob"))
        self.assertTrue(whose_turn_tiers.blocked_by_others(red, "alice", ["recheck"]))
        self.assertFalse(whose_turn_tiers.blocked_by_others(red, "bob", ["recheck"]))

    def test_own_review_state_is_shown(self) -> None:
        p = pr(
            reviews=conn(
                review(user("bob"), "APPROVED", T1),
                review(user("bob"), "COMMENTED", T3),
                review(user("carol"), "CHANGES_REQUESTED", T2),
            )
        )
        # COMMENTED は「読んだ」以上を言わないので数えない。最後の判定だけを出す
        self.assertIn(
            "bob のレビュー: APPROVED（08-02 00:00）", whose_turn_facts.pr_facts(p, "bob")
        )
        self.assertIn(
            "carol のレビュー: CHANGES_REQUESTED（08-03 00:00）",
            whose_turn_facts.pr_facts(p, "carol"),
        )
        self.assertEqual(
            [f for f in whose_turn_facts.pr_facts(pr(), "bob") if "レビュー:" in f], []
        )

    def test_counterpart_silence_is_measured_when_you_spoke_last(self) -> None:
        p = pr(
            comments=conn(
                comment(user("alice"), T1, "直しました"),
                comment(user("bob"), T3, "ここも見てください"),
            )
        )
        facts = whose_turn_facts.pr_facts(p, "bob")
        self.assertIn("最後の発言: bob（08-04 00:00）", facts)
        self.assertIn("alice は 08-02 00:00 以降 発言なし", facts)
        # 相手が最後なら誰が待っているかは自明なので足さない
        self.assertEqual([f for f in whose_turn_facts.pr_facts(p, "alice") if "発言なし" in f], [])

    def test_silence_names_who_owes_a_turn_not_who_spoke_last(self) -> None:
        """通りすがりに発言した人を催促の宛先にすると、実際に止めている相手が隠れる"""
        p = pr(
            # alice が返すターンのスレッド。alice の最後の発言は T1 で、その後に carol が通りすがる
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T0),
                    comment(user("alice"), T1),
                    comment(user("bob"), T2),
                )
            ),
            reviews=conn(review(user("carol"), "APPROVED", T2, "私は良いと思います")),
            comments=conn(comment(user("bob"), T3, "ここも見てください")),
        )
        facts = whose_turn_facts.pr_facts(p, "bob")
        self.assertIn("alice は 08-02 00:00 以降 発言なし", facts)
        self.assertEqual([f for f in facts if "carol" in f], [])

    def test_silence_names_the_assignee_who_owes_once_handed_over(self) -> None:
        p = pr(
            assignees=conn(user("bob")),
            reviewThreads=conn(thread(comment(user("carol"), T0, "これは？"))),
            comments=conn(
                comment(user("alice"), T0, "bob さんに渡します"),
                comment(user("bob"), T1, "見ます"),
                comment(user("carol"), T2, "どうでしょう"),
            ),
        )
        facts = whose_turn_facts.pr_facts(p, "carol")
        self.assertIn("bob は 08-02 00:00 以降 発言なし", facts)
        self.assertEqual([f for f in facts if f.startswith("alice は")], [])

    def test_silence_names_an_owner_who_never_spoke(self) -> None:
        question = conn(thread(comment(user("carol"), T2, "これは？")))
        received = pr(assignees=conn(user("bob")), timelineItems=conn(assigned("bob", T1)), reviewThreads=question)
        self.assertIn("bob は 08-02 00:00 以降 発言なし（この PR で発言がない）", whose_turn_facts.pr_facts(received, "carol"))
        unknown = pr(assignees=conn(user("bob")), reviewThreads=question)
        self.assertIn("bob は 08-01 00:00 以降 発言なし（この PR で発言がない）", whose_turn_facts.pr_facts(unknown, "carol"))
        held = pr(assignees=conn(user("alice")), timelineItems=conn(assigned("alice", T1)), reviewThreads=question)
        # 作者は作成日に本文を書いている
        self.assertIn("alice は 08-01 00:00 以降 発言なし", whose_turn_facts.pr_facts(held, "carol"))
        by_bot = pr(author=bot("dependabot"), reviewThreads=question)
        self.assertEqual([f for f in whose_turn_facts.pr_facts(by_bot, "carol") if "発言なし" in f], [])

    def test_silence_past_a_cut_off_window_says_only_what_was_seen(self) -> None:
        question = conn(thread(comment(user("carol"), T2, "これは？")))
        cuts: tuple[PrAnswer, ...] = ({"comments": conn(comment(user("dave"), T1), total=180)}, {"reviews": conn(total=130)})
        for cut_off in cuts:
            for owner, received in (("bob", conn(user("bob"))), ("alice", conn())):
                with self.subTest(cut_off=list(cut_off), owner=owner):
                    answer: PrAnswer = {**cut_off, "assignees": received, "reviewThreads": question}
                    p = pr(**answer)
                    self.assertIn(f"{owner} は 08-01 00:00 以降 発言なし（見た範囲で発言がない）", whose_turn_facts.pr_facts(p, "carol"))

    def test_silence_past_a_cut_history_says_only_what_was_seen(self) -> None:
        question = conn(thread(comment(user("carol"), T2, "これは？")))
        lost = pr(assignees=conn(user("bob")), timelineItems=full_history(), reviewThreads=question)
        self.assertIn("bob は 08-01 00:00 以降 発言なし（見た範囲で発言がない）", whose_turn_facts.pr_facts(lost, "carol"))
        kept = pr(assignees=conn(user("bob")), timelineItems=full_history(assigned("bob", T1)), reviewThreads=question)
        self.assertIn("bob は 08-02 00:00 以降 発言なし（この PR で発言がない）", whose_turn_facts.pr_facts(kept, "carol"))

    def test_a_review_without_a_body_counts_as_having_spoken(self) -> None:
        p = pr(
            assignees=conn(user("bob")),
            reviews=conn(review(user("bob"), "APPROVED", T1)),
            reviewThreads=conn(thread(comment(user("carol"), T2, "これは？"))),
        )
        facts = whose_turn_facts.pr_facts(p, "carol")
        self.assertIn("bob は 08-02 00:00 以降 発言なし", facts)
        self.assertEqual([f for f in facts if "この PR で発言がない" in f], [])

    def test_the_reader_who_owes_and_spoke_last_is_not_named_silent(self) -> None:
        question = conn(thread(comment(user("carol"), T1, "これは？")))
        for reader, received in (("bob", conn(user("bob"))), ("alice", conn())):
            with self.subTest(reader=reader):
                p = pr(assignees=received, reviewThreads=question, comments=conn(comment(user(reader), T3, "別件です")))
                self.assertIn(reader, {o for o, _, _ in whose_turn_signals.answered_threads(p)[1]})
                self.assertEqual([f for f in whose_turn_facts.pr_facts(p, reader) if "発言なし" in f], [])

    def test_silence_falls_back_to_the_last_other_speaker_when_nobody_owes(self) -> None:
        p = pr(
            comments=conn(
                comment(user("carol"), T0),
                comment(user("alice"), T1),
                comment(user("carol"), T2),  # 先に喋った人が最新とは限らない
                comment(user("bob"), T3),
            )
        )
        facts = whose_turn_facts.pr_facts(p, "bob")
        self.assertIn("carol は 08-03 00:00 以降 発言なし", facts)
        self.assertEqual([f for f in facts if "alice は" in f], [])

    def test_stale_referenced_issue_is_flagged(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(comment(user("bob"), T2, "別 PR として #7 を立てました")),
                thread(comment(user("bob"), T2, "#8 で追います")),
                thread(comment(user("bob"), T2, "#9 に寄せます"), resolved=True),
            )
        )
        issues = {
            7: issue(number=7, created=T1, updated=T1),  # 参照より前で止まっている
            8: issue(number=8, created=T1, updated=T3),  # 参照後に動いた
            9: issue(number=9, created=T1, updated=T1),  # 解決済みスレッドなので見ない
        }
        self.assertIn(
            "スレッドが切り出し先で、参照後に動いていないもの: #7",
            whose_turn_facts.pr_facts(p, "bob", issues),
        )
        # PR より前からある issue は元からの追跡先。参照しただけで動く義務は無い
        old = {7: issue(number=7, created=T0, updated=T0)}
        self.assertEqual(
            [f for f in whose_turn_facts.pr_facts(p, "bob", old) if "動いていない" in f], []
        )
        # 参照先の一覧が無ければ何も言わない（close 済みか未取得かの区別が付かない）
        self.assertEqual(
            [f for f in whose_turn_facts.pr_facts(p, "bob") if "動いていない" in f], []
        )

    def test_stale_referenced_pull_request_is_flagged_too(self) -> None:
        """逃がし先は issue とは限らない。PR に委ねた指摘も、行き先が止まれば一緒に止まる"""
        p = pr(
            reviewThreads=conn(
                thread(comment(user("bob"), T2, "この 9 ジョブは #7 に委ねました"))
            )
        )
        dest = pr(number=7, createdAt=T1, updatedAt=T1)
        self.assertIn(
            "スレッドが切り出し先で、参照後に動いていないもの: PR #7",
            whose_turn_facts.pr_facts(p, "bob", {7: dest}),
        )
        dest = pr(number=7, createdAt=T1, updatedAt=T3)  # 参照後に動いた行き先は言わない
        self.assertEqual(
            [f for f in whose_turn_facts.pr_facts(p, "bob", {7: dest}) if "動いていない" in f], []
        )

    def test_self_reference_is_not_a_stale_destination(self) -> None:
        """自分の番号を書いただけで自分が止まっている扱いになると、全 PR に付いて読めなくなる"""
        p = pr(
            number=7,
            createdAt=T1,
            updatedAt=T1,
            reviewThreads=conn(thread(comment(user("bob"), T2, "#7 の話"))),
        )
        # 行き先は、番号が自分と同じでなければ「参照後に動いていない」に当たる形にする（参照より後に作られ、参照より前から動いていない）。
        # 自分を行き先に渡すと作られた時刻の条件で外れ、番号の除外を消しても緑のままになる
        dest = pr(number=7, createdAt=T3, updatedAt=T1)
        other = pr(
            number=8,
            createdAt=T1,
            updatedAt=T1,
            reviewThreads=conn(thread(comment(user("bob"), T2, "#7 の話"))),
        )
        self.assertNotEqual(whose_turn_facts.stale_reference_facts(other, {7: dest}, None), [])  # 別の PR からなら数える
        self.assertEqual(whose_turn_facts.stale_reference_facts(p, {7: dest}, None), [])
        # 自分の番号が行き先の一覧に在っても、事実の行は行き先を渡さないときと同じ
        self.assertEqual(whose_turn_facts.pr_facts(p, "bob", {7: dest}), whose_turn_facts.pr_facts(p, "bob"))

    def test_dead_bot_thread_carries_the_moved_marker(self) -> None:
        p = pr(
            reviewThreads=conn(
                thread(comment(bot(), T1), outdated=True),
                thread(comment(bot(), T1)),
            )
        )
        self.assertIn(
            "未解決 2 スレッド（Bot だけ 2（1 は差分が動いた））", whose_turn_facts.pr_facts(p)
        )


class Pending(unittest.TestCase):
    """未送信（PENDING）のレビューは書いた本人にしか見えない。判定に混ぜると相手の番に化ける"""

    def draft(self, *others: Review, decision: str = "REVIEW_REQUIRED", draft: bool = False) -> whose_turn_open.OpenPr:
        """下書きを混ぜて取った PR から、未送信の分を外した物"""
        return whose_turn_signals.drop_pending(pr(
            reviews=conn(review(user("bob"), "PENDING", T2, "まとめ"), *others),
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T2, "下書きの指摘", state="PENDING"),
                    path="only-draft.py",
                ),
                thread(
                    comment(user("carol"), T0, "送信済みの指摘"),
                    comment(user("bob"), T2, "下書きの相乗り", state="PENDING"),
                    path="mixed.py",
                ),
            ),
            reviewDecision=decision,
            isDraft=draft,
        ))

    def test_pending_review_and_comments_leave_the_judgement(self) -> None:
        p = self.draft()
        self.assertEqual(p.pending, whose_turn_open.Pending(by="bob", comments=2, since=T2))
        self.assertEqual(p.reviews.nodes, ())
        # 下書きだけのスレッドは相手に存在しないので消える。相乗りは元の指摘だけ残る
        self.assertEqual(
            [(t.path, [c.body for c in t.comments.nodes]) for t in p.threads.nodes],
            [("mixed.py", ["送信済みの指摘"])],
        )

    def test_dropping_keeps_the_truncation_check_honest(self) -> None:
        p = self.draft()
        self.assertEqual(whose_turn_posts.limits_of_pr(p), [])

    def test_pending_does_not_hand_the_ball_to_the_other_side(self) -> None:
        p = self.draft()
        # 下書きは carol の指摘を隠さない。作者が答えるターンのままで、bob には移らない
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "alice")], ["送信済みの指摘"]
        )
        self.assertEqual(whose_turn_signals.turn_threads(p, "bob"), [])

    def test_unsent_review_is_its_own_ball_and_is_not_waiting_on_anyone(self) -> None:
        p = self.draft()
        self.assertIn(("bob", "pending_review", T2), whose_turn_tiers.pr_balls(p))
        self.assertIn(
            "未送信のレビュー 2 件。書いただけで相手には届いていない",
            whose_turn_facts.pr_facts(p, "bob"),
        )
        # 書いた本人にしか見えないので、他の人の行には出さない
        self.assertNotIn(
            "未送信のレビュー 2 件。書いただけで相手には届いていない",
            whose_turn_facts.pr_facts(p, "carol"),
        )
        # まだ誰にも渡していない段（2）。相手待ち（3）に沈めると送り忘れが埋もれる
        self.assertEqual(whose_turn_tiers.tier(p, "bob", ["pending_review"], 0, False), 2)

    def test_unsent_review_does_not_hide_the_authors_own_ball(self) -> None:
        """未送信は別人の行。作者の形式上の行（マージ・未依頼）を押しのけてはいけない"""
        p = self.draft(review(user("carol"), "APPROVED", T1), decision="APPROVED")
        rows = whose_turn_tiers.pr_balls(p)
        self.assertIn(("alice", "merge", T1), rows)
        self.assertIn(("bob", "pending_review", T2), rows)

    def test_unsent_review_survives_draft(self) -> None:
        p = self.draft(draft=True)
        self.assertIn(("bob", "pending_review", T2), whose_turn_tiers.pr_balls(p))

    def test_unsent_review_does_not_break_sorting_posts(self) -> None:
        """PENDING の submittedAt は null。落とさないと発言を時刻で並べる所で全体が落ちる"""
        p = self.draft()
        # 落とした後は並べられ、下書き（bob の T2）は最後の発言に出ない
        self.assertEqual(
            given(whose_turn_posts.latest_human_post(whose_turn_posts.posts_of_pr(p))).body, "送信済みの指摘"
        )


class References(unittest.TestCase):
    REPO = ghnode.Repo("example-org", "example-app")

    def test_bare_number_and_own_url_are_picked_up(self) -> None:
        self.assertEqual(whose_turn_posts.issue_refs("#1466 を立てました", self.REPO), {1466})
        self.assertEqual(
            whose_turn_posts.issue_refs(
                f"https://github.com/{self.REPO.slug}/issues/1466 を参照", self.REPO
            ),
            {1466},
        )
        self.assertEqual(
            whose_turn_posts.issue_refs(f"https://github.com/{self.REPO.slug}/pull/12", self.REPO), {12}
        )

    def test_another_repositorys_url_is_not_ours(self) -> None:
        """番号空間が重なるので、他所の URL を拾うと自分の別物を指す"""
        self.assertEqual(
            whose_turn_posts.issue_refs(
                "https://github.com/argoproj/argo-cd/issues/7673", self.REPO
            ),
            set(),
        )

    def test_code_and_quotes_do_not_count(self) -> None:
        self.assertEqual(whose_turn_posts.issue_refs("`#1466`", self.REPO), set())
        self.assertEqual(whose_turn_posts.issue_refs("> #1466 と言われた", self.REPO), set())

    def test_pr_prefix_and_japanese_before_the_number_count(self) -> None:
        """PR#12・issue#12 は人がよく書く形。日本語の直後（対応は#12）も番号として読む"""
        self.assertEqual(whose_turn_posts.issue_refs("PR#12 で直した", self.REPO), {12})
        self.assertEqual(whose_turn_posts.issue_refs("issue#7 の続き", self.REPO), {7})
        self.assertEqual(whose_turn_posts.issue_refs("対応は#12", self.REPO), {12})

    def test_url_fragment_and_char_reference_are_not_numbers(self) -> None:
        """x.html#12 は URL の fragment、&#123; は文字参照で、どちらも issue の番号ではない"""
        self.assertEqual(whose_turn_posts.issue_refs("x.html#12 を見て", self.REPO), set())
        self.assertEqual(whose_turn_posts.issue_refs("&#123; を書く", self.REPO), set())
        self.assertEqual(whose_turn_posts.issue_refs("word#12", self.REPO), set())


class UnverifiedReplies(unittest.TestCase):
    """本文コメントは返信が紐づかない。返したことにしている分を数えて在り処を出す"""

    def test_a_call_followed_by_your_post_counts_as_unverified(self) -> None:
        p = pr(
            comments=conn(
                comment(user("bob"), T1, "@alice ここどうしますか"),
                comment(user("alice"), T2, "別件ですが CI を直しました"),
            )
        )
        self.assertEqual(
            [x.body for x in whose_turn_posts.unverified_replies(p, "alice")],
            ["@alice ここどうしますか"],
        )

    def test_login_case_does_not_matter(self) -> None:
        p = pr(
            comments=conn(
                comment(user("bob"), T1, "@Alice ここどうしますか"),
                comment(user("alice"), T2, "別件ですが CI を直しました"),
            )
        )
        self.assertEqual(len(whose_turn_posts.unverified_replies(p, "alice")), 1)

    def test_a_call_with_no_reply_is_not_counted(self) -> None:
        """それは呼びかけのセクションが拾う。ここは『返したことになっている』分だけ"""
        p = pr(comments=conn(comment(user("bob"), T1, "@alice ここどうしますか")))
        self.assertEqual(whose_turn_posts.unverified_replies(p, "alice"), [])

    def test_thread_comments_are_not_counted(self) -> None:
        """スレッドは返信が紐づくので機械が誰のターンか決められる"""
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T1, "@alice ここどうしますか"),
                    comment(user("alice"), T2, "直しました"),
                )
            )
        )
        self.assertEqual(whose_turn_posts.unverified_replies(p, "alice"), [])
