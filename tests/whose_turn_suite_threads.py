"""whose-turn の試験の部品: スレッドのターン（TurnThreads）・名指し（Mentions）・取得（Fetch）・切り詰め（Truncation）・時刻の表示（LocalTime・Display）。"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import shutil
import subprocess
import unittest
from collections.abc import Callable, Sequence
from typing import Union
from unittest import mock

from gh_answers import bot, Event, mannequin, user
from whose_turn_suite_fixtures import (
    assigned, comment, conn, issue, pr, PrAnswer, raw_pr, review, T0, T1, T2, T3, thread,
)
import ghcli
import ghnode
import ghpage
import ghtext
import turn
import whose_turn_cli
import whose_turn_facts
import whose_turn_open
import whose_turn_posts
import whose_turn_scan
import whose_turn_signals
import whose_turn_tiers
from typed_fakes import swap


class TurnThreads(unittest.TestCase):
    def test_turn_follows_the_last_speaker(self) -> None:
        answered = thread(
            comment(user("bob"), T1, "ここが壊れています"),
            comment(user("alice"), T2, "d151bbee で直しました"),
            path="a.py",
            line=3,
        )
        unanswered_t = thread(comment(user("bob"), T2, "これはどうなりますか"))
        own = thread(comment(user("alice"), T1, "自分メモ"))
        done = thread(
            comment(user("bob"), T1), comment(user("alice"), T2), resolved=True
        )
        p = pr(reviewThreads=conn(answered, unanswered_t, own, done))
        # 相手が答えたスレッドは立てた人が再確認するターン、答えていないスレッドは作者のターン
        self.assertEqual(
            [(t.path, c.body) for t, c in whose_turn_signals.turn_threads(p, "bob")],
            [("a.py", "d151bbee で直しました")],
        )
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "alice")],
            ["これはどうなりますか"],
        )

    def test_a_reviewer_reply_in_the_authors_own_note_is_the_authors_turn(self) -> None:
        # 作者の自注に bob が問いを返した: 作者が答えるターンで、bob は返事待ち（/catchup と同じ判定）
        p = pr(reviewThreads=conn(thread(comment(user("alice"), T1, "メモ"), comment(user("bob"), T2, "Y ではだめ？"))))
        self.assertEqual([c.body for _, c in whose_turn_signals.turn_threads(p, "alice")], ["Y ではだめ？"])
        self.assertEqual(whose_turn_signals.turn_threads(p, "bob"), [])
        # 側の外の人が返していない自注は、これまでどおり誰のターンにもしない
        quiet = pr(reviewThreads=conn(thread(comment(user("alice"), T1, "メモ"), comment(user("alice"), T2, "追記"))))
        self.assertEqual(whose_turn_signals.turn_threads(quiet, "alice"), [])
        # 返答できない作者（Mannequin）の自注に carol が返しても、返す人がいない。作者にターンを立てず、carol の返事待ちも残さない
        mute = pr(author=mannequin("mq"),
                  reviewThreads=conn(thread(comment(mannequin("mq"), T1, "メモ"), comment(user("carol"), T2, "これは？"))))
        self.assertEqual(turn.thread_turns(mute), [])

    def test_bot_only_thread_belongs_to_nobody(self) -> None:
        p = pr(reviewThreads=conn(thread(comment(bot(), T1, "[block] fail-open です"))))
        self.assertEqual(whose_turn_signals.turn_threads(p, "alice"), [])
        self.assertEqual(whose_turn_signals.turn_threads(p, "bob"), [])

    def test_a_second_reviewer_adds_a_turn_instead_of_taking_one(self) -> None:
        """レビュアーが 2 人入るとターンは 2 人に載る。1 人に潰すと、潰した側の指摘が黙って落ちる"""
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T0, "ここが壊れています"),
                    comment(user("alice"), T1, "d151bbee で直しました"),
                    comment(user("carol"), T2, "別ケースだと戻りませんか"),
                )
            )
        )
        # bob は作者の修正を再確認するターン。carol の発言では消えない
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "bob")],
            ["d151bbee で直しました"],
        )
        # 作者は carol に答えるターン。渡る材料は bob の指摘ではなく carol の発言
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "alice")],
            ["別ケースだと戻りませんか"],
        )
        self.assertEqual(whose_turn_signals.turn_threads(p, "carol"), [])
        self.assertEqual(whose_turn_signals.answered_threads(p), ([("bob", T1, False)], [("alice", T2, False)]))
        self.assertEqual(
            whose_turn_signals.conversation_balls(p),
            [
                ("bob", "recheck", T1),
                ("alice", "thread_reply", T2),
                ("carol", "awaiting_reply", T2),
            ],
        )
        # 再確認するターンの bob は今日動ける。答えを待っている carol は作者待ち
        self.assertFalse(whose_turn_tiers.waiting_on_others(p, "bob", ["recheck"]))
        self.assertTrue(whose_turn_tiers.waiting_on_others(p, "carol", ["awaiting_reply"]))

    def test_a_third_party_does_not_take_over_the_original_turn(self) -> None:
        """相槌でもターンは増えるだけ。立てた人の再確認が消えて材料が相槌に化けてはいけない"""
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T0, "ここが壊れています"),
                    comment(user("alice"), T1, "d151bbee で直しました"),
                    comment(user("carol"), T2, "同意です"),
                )
            )
        )
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "bob")],
            ["d151bbee で直しました"],
        )
        self.assertIn(
            "未解決 1 スレッド（bob が再確認 1・alice が返答 1）",
            whose_turn_facts.pr_facts(p, "bob"),
        )

    def test_three_reviewers_each_keep_their_own_turn(self) -> None:
        """作者が答えていないスレッドでは、後から入った人だけでなく全員が待ちに載る"""
        p = pr(
            reviewThreads=conn(
                thread(
                    comment(user("bob"), T0, "ここが壊れています"),
                    comment(user("carol"), T1, "こちらも見てください"),
                    comment(user("dave"), T2, "同じ型が別の行にもあります"),
                )
            )
        )
        self.assertEqual(
            [c.body for _, c in whose_turn_signals.turn_threads(p, "alice")],
            ["同じ型が別の行にもあります"],
        )
        self.assertEqual(
            whose_turn_signals.conversation_balls(p),
            [
                ("alice", "thread_reply", T2),
                ("bob", "awaiting_reply", T2),
                ("carol", "awaiting_reply", T2),
                ("dave", "awaiting_reply", T2),
            ],
        )
        for who in ("bob", "carol", "dave"):
            self.assertTrue(whose_turn_tiers.waiting_on_others(p, who, ["awaiting_reply"]), who)


    # ---- 作者以外の人だけが assignee の PR: 答える側は作者と受けた人

    def test_the_assignees_reply_answers_a_third_partys_thread(self) -> None:
        by_bob = thread(comment(user("carol"), T0, "ここが変"), comment(user("bob"), T1, "直しました"))
        by_alice = thread(comment(user("carol"), T0, "これは？"), comment(user("alice"), T1, "意図どおり"))
        p = pr(assignees=conn(user("bob")), reviewThreads=conn(by_bob, by_alice))
        self.assertEqual(whose_turn_signals.conversation_balls(p), [("carol", "recheck", T1)])

    def test_a_third_partys_open_question_is_the_assignees_turn(self) -> None:
        p = pr(
            assignees=conn(user("bob"), user("carol")),
            reviewThreads=conn(thread(comment(user("dave"), T1, "これは？"))),
        )
        self.assertEqual(
            whose_turn_signals.conversation_balls(p),
            [("bob", "thread_reply", T1), ("carol", "thread_reply", T1), ("dave", "awaiting_reply", T1)],
        )
        self.assertIn("未解決 1 スレッド（bob が返答 1・carol が返答 1）", whose_turn_facts.pr_facts(p))

    def test_each_owner_counts_only_their_own_moved_threads(self) -> None:
        p = pr(
            assignees=conn(user("bob"), user("carol")),
            reviewThreads=conn(
                thread(comment(user("dave"), T1, "これは？"), outdated=True),
                thread(comment(user("dave"), T1, "こちらは？")),
            ),
        )
        self.assertIn(
            "未解決 2 スレッド（bob が返答 2（1 は差分が動いた）・carol が返答 2（1 は差分が動いた））", whose_turn_facts.pr_facts(p)
        )

    def test_the_author_and_the_assignee_ask_each_other(self) -> None:
        """渡した作者は受けた人の実装をスレッドでレビューする（作者はレビュー依頼も承認も受けられない）"""
        alice_asks = thread(comment(user("alice"), T1, "ここは別の関数に？"))
        bob_asks = thread(comment(user("bob"), T1, "この仕様で合っていますか"))
        p = pr(assignees=conn(user("bob")), reviewThreads=conn(alice_asks, bob_asks))
        self.assertEqual(
            whose_turn_signals.conversation_balls(p),
            [("alice", "thread_reply", T1), ("bob", "thread_reply", T1), ("alice", "awaiting_reply", T1)],
        )
        answered = pr(
            assignees=conn(user("bob")),
            reviewThreads=conn(
                thread(comment(user("alice"), T1, "ここは別の関数に？"), comment(user("bob"), T2, "分けました")),
                thread(comment(user("bob"), T1, "この仕様で合っていますか"), comment(user("alice"), T2, "合っています")),
            ),
        )
        self.assertEqual(whose_turn_signals.conversation_balls(answered), [("alice", "recheck", T2), ("bob", "recheck", T2)])

    def test_a_third_party_joining_the_authors_question_also_waits_on_the_assignee(self) -> None:
        p = pr(
            assignees=conn(user("bob")),
            reviewThreads=conn(thread(comment(user("alice"), T0, "ここは？"), comment(user("dave"), T1, "同じ疑問です"))),
        )
        self.assertEqual(
            whose_turn_signals.conversation_balls(p),
            [("bob", "thread_reply", T1), ("alice", "awaiting_reply", T1), ("dave", "awaiting_reply", T1)],
        )

    def test_a_reviewer_replying_to_the_assignees_note_is_the_assignees_turn(self) -> None:
        """渡した PR で担当のメモにレビュアーが返したら、渡し終えた作者でなく担当のターン（タスク e07d56）。担当が返せば
        レビュアーの再確認で、作者には何も立たない"""
        note = [comment(user("bob"), T0, "後で直すメモ"), comment(user("carol"), T1, "今直してほしい")]
        p = pr(assignees=conn(user("bob")), reviewThreads=conn(thread(*note)))
        self.assertEqual(whose_turn_signals.conversation_balls(p), [("bob", "thread_reply", T1), ("carol", "awaiting_reply", T1)])
        answered = pr(assignees=conn(user("bob")),
                      reviewThreads=conn(thread(*note, comment(user("bob"), T2, "直しました"))))
        self.assertEqual(whose_turn_signals.conversation_balls(answered), [("carol", "recheck", T2)])

    def test_a_deleted_or_bot_author_cannot_be_asked(self) -> None:
        for author, named in ((None, "退会済み"), (bot("dependabot"), "dependabot"), (mannequin("old-alice"), "old-alice")):
            with self.subTest(author=author):
                p = pr(
                    author=author,
                    isDraft=True,
                    assignees=conn(user("bob")),
                    reviewThreads=conn(thread(comment(user("bob"), T1, "この仕様で合っていますか"))),
                )
                self.assertEqual(whose_turn_tiers.pr_balls(p), [("bob", "draft", T0)])
                facts = whose_turn_facts.pr_facts(p, "bob")
                self.assertIn(f"担当として受けた PR（起票は {named}）", facts)
                self.assertIn("未解決 1 スレッド（人は bob だけ 1）", facts)
                self.assertEqual(whose_turn_tiers.pr_tiers(p)["bob"][0], 2)
                # 側の外の人が返したら、担当が立てたスレッドでもその人への返事で、担当のターン（タスク e07d56）
                joined = pr(
                    author=author,
                    isDraft=True,
                    assignees=conn(user("bob")),
                    reviewThreads=conn(thread(comment(user("bob"), T1, "ここも？"), comment(user("carol"), T2, "同じ疑問です"))),
                )
                self.assertEqual(
                    whose_turn_tiers.pr_balls(joined),
                    [("bob", "draft", T0), ("bob", "thread_reply", T2), ("carol", "awaiting_reply", T2)],
                )
                third = pr(
                    author=author,
                    assignees=conn(user("bob")),
                    reviewThreads=conn(thread(comment(user("carol"), T1, "これは？"))),
                )
                self.assertEqual(
                    whose_turn_signals.conversation_balls(third), [("bob", "thread_reply", T1), ("carol", "awaiting_reply", T1)]
                )

    def test_two_assignees_ask_each_other_too(self) -> None:
        p = pr(
            assignees=conn(user("bob"), user("carol")),
            reviewThreads=conn(thread(comment(user("bob"), T1, "ここは任せます"), comment(user("carol"), T2, "引き取りました"))),
        )
        self.assertEqual(whose_turn_signals.conversation_balls(p), [("bob", "recheck", T2)])

    def test_the_authors_own_note_is_skipped_only_while_the_author_holds_it(self) -> None:
        note = thread(comment(user("alice"), T1, "自分メモ"))
        self.assertEqual(whose_turn_signals.conversation_balls(pr(reviewThreads=conn(note))), [])
        self.assertIn("未解決 1 スレッド（人は alice だけ 1）", whose_turn_facts.pr_facts(pr(reviewThreads=conn(note))))
        handed = pr(assignees=conn(user("bob")), reviewThreads=conn(note))
        self.assertIn(("bob", "thread_reply", T1), whose_turn_signals.conversation_balls(handed))
        self.assertIn("未解決 1 スレッド（bob が返答 1）", whose_turn_facts.pr_facts(handed))


class Mentions(unittest.TestCase):
    def test_regex_boundaries(self) -> None:
        self.assertEqual(
            ghtext.mentions("@alice、@bob. と @12345_example:"),
            {"alice", "bob", "12345_example"},
        )
        self.assertEqual(ghtext.mentions("mail a@b.com @@x @-y"), set())
        self.assertEqual(ghtext.mentions("@Example-Org/team に依頼"), set())
        self.assertEqual(ghtext.mentions("担当は@alice"), {"alice"})

    def test_code_quotes_are_ignored_and_links_are_flattened(self) -> None:
        text = "```\n@fence\n```\n`@inline` と\n> @quoted\n@real"
        self.assertEqual(ghtext.mentions(text), {"real"})
        self.assertEqual(
            ghtext.mentions("[山田 (@alice)](https://github.com/alice) 様"), {"alice"}
        )
        self.assertEqual(
            whose_turn_posts.excerpt(
                "[山田 (@alice)](https://github.com/alice) 様 確認ください", "alice"
            ),
            "@alice) 様 確認ください",
        )

    def test_tilde_fences_are_ignored_too(self) -> None:
        """GFM のコードブロックは ~~~ でも囲める。中の @name と #12 は数えない。囲みは開いた文字と同じ文字で閉じる"""
        self.assertEqual(ghtext.mentions("~~~\n@pytest.fixture\n~~~\n@real"), {"real"})
        self.assertEqual(ghtext.mentions("```\n~~~\n@fence\n```\n@real"), {"real"})
        self.assertEqual(ghtext.repo_refs("~~~\n#123\n~~~\n#7", ghnode.Repo("o", "r")), {7})

    def test_fences_follow_gfm(self) -> None:
        # 行の頭の ```npm test``` は行内のコードで囲みではない。リストの中の字下げした囲みと、閉じの無い囲みは消す
        self.assertEqual(ghtext.mentions("```npm test``` は失敗\n@bob 見て\n```\nlog\n```"), {"bob"})
        self.assertEqual(ghtext.mentions("1. a\n   - b:\n     ```python\n     @pytest.fixture\n     ```\n@ann"), {"ann"})
        self.assertEqual(ghtext.mentions("log:\n```\n@dave\n"), set())
        self.assertEqual(ghtext.mentions("ありがとう~~~ @gina ~~~"), {"gina"})
        # GitHub の画面で書いた本文は改行が \r\n。閉じの行の \r で閉じを見失い、囲みの後ろを全部消した（3 巡目の直しの戻り）
        self.assertEqual(ghtext.mentions("Repro:\r\n```\r\nnpm test\r\n```\r\n@bob can you check?"), {"bob"})
        self.assertEqual(ghtext.repo_refs("```\r\n#3\r\n```\r\n#12", ghnode.Repo("o", "r")), {12})
        # 閉じは開きと同じ字で開き以上の長さ。別の字や後ろに字の付いた行は閉じでない
        self.assertEqual(ghtext.mentions("````\ncode\n`````\n@hana"), {"hana"})
        self.assertEqual(ghtext.mentions("~~~\nx\n~~~~\n@hana"), {"hana"})
        self.assertEqual(ghtext.mentions("```\n@a\n```~\n@hana"), set())

    def test_unanswered_until_mentioned_person_comments(self) -> None:
        posts = whose_turn_posts.posts_of_issue(issue(comments=[(user("alice"), T1, "@bob 見て")]))
        self.assertEqual(whose_turn_posts.unanswered(posts)["bob"].since, T1)
        posts = whose_turn_posts.posts_of_issue(
            issue(
                comments=[(user("alice"), T1, "@bob 見て"), (user("bob"), T2, "見た")]
            )
        )
        self.assertEqual(whose_turn_posts.unanswered(posts), {})

    def test_mention_matches_login_case_insensitively(self) -> None:
        """@Bob は bob を呼んでいる。返した判定も自己言及の判定も大文字小文字を区別しない"""
        posts = whose_turn_posts.posts_of_issue(
            issue(
                comments=[
                    (user("bob"), T1, "質問です"),
                    (user("alice"), T2, "@Bob 見て"),
                    (user("carol"), T3, "@Alice @BOB"),
                ]
            )
        )
        out = whose_turn_posts.unanswered(posts)
        # キーは発言者の綴り（bob）。打たれたまま（Bob）では出ない
        self.assertEqual(sorted(out), ["alice", "bob"])
        self.assertEqual(out["bob"].since, T2)
        self.assertTrue(out["bob"].reply_to_own)
        self.assertEqual(out["bob"].excerpt, "@Bob 見て")
        # 本人のコメントが後にあれば、打たれた綴りが違っても返したことになる
        replied = whose_turn_posts.posts_of_issue(
            issue(comments=[(user("alice"), T1, "@BOB 見て"), (user("bob"), T2, "見た")])
        )
        self.assertEqual(whose_turn_posts.unanswered(replied), {})
        # 自己言及も同じ
        own = whose_turn_posts.posts_of_issue(issue(body="@ALICE @bob", author=user("alice")))
        self.assertEqual(list(whose_turn_posts.unanswered(own)), ["bob"])
        # 発言のない人は打たれた綴りのまま。呼ぶ側が知っている login（known）があればその綴り
        quiet = whose_turn_posts.posts_of_issue(issue(comments=[(user("alice"), T1, "@Dave 見て")]))
        self.assertEqual(list(whose_turn_posts.unanswered(quiet)), ["Dave"])
        self.assertEqual(list(whose_turn_posts.unanswered(quiet, ["dave"])), ["dave"])

    def test_unknown_logins_typed_in_two_cases_are_one_person(self) -> None:
        """発言の無い人を @Dave と @dave で呼んでも 1 人。綴りは最初に打たれた物"""
        posts = whose_turn_posts.posts_of_issue(
            issue(comments=[(user("alice"), T1, "@Dave 見て"), (user("carol"), T2, "@dave ping")])
        )
        out = whose_turn_posts.unanswered(posts)
        self.assertEqual(list(out), ["Dave"])
        self.assertEqual(out["Dave"].since, T1)

    def test_fences_open_only_at_line_start(self) -> None:
        """文の中の ~~~（ありがとう~~~）はコードブロックの囲みではない。間の @name を消さない"""
        self.assertEqual(ghtext.mentions("ありがとう~~~ @bob レビューお願いします~~~"), {"bob"})
        self.assertEqual(ghtext.mentions("  ```\n@fixture\n  ```\n@real"), {"real"})
        self.assertEqual(ghtext.mentions("````\n```\n@inner\n```\n````\n@real"), {"real"})

    def test_mention_after_reply_reopens(self) -> None:
        posts = whose_turn_posts.posts_of_issue(
            issue(
                comments=[
                    (user("alice"), T1, "@bob"),
                    (user("bob"), T2, "ok"),
                    (user("alice"), T3, "@bob もう一度"),
                ]
            )
        )
        self.assertEqual(whose_turn_posts.unanswered(posts)["bob"].since, T3)

    def test_body_mention_counts_and_self_mention_does_not(self) -> None:
        posts = whose_turn_posts.posts_of_issue(issue(body="@bob @alice", author=user("alice")))
        self.assertEqual(list(whose_turn_posts.unanswered(posts)), ["bob"])

    def test_bot_mention_is_ignored(self) -> None:
        posts = whose_turn_posts.posts_of_issue(
            issue(comments=[(bot("github-actions"), T1, "@bob 期限です")])
        )
        self.assertEqual(whose_turn_posts.unanswered(posts), {})

    def test_deleted_commenter_does_not_crash(self) -> None:
        posts = whose_turn_posts.posts_of_issue(issue(comments=[(None, T1, "@bob")]))
        self.assertEqual(whose_turn_posts.unanswered(posts)["bob"].by, None)

    def test_materials_excerpt_and_reply_to_own(self) -> None:
        posts = whose_turn_posts.posts_of_issue(
            issue(
                comments=[
                    (user("bob"), T1, "質問です"),
                    (user("alice"), T2, "@bob 回答です。ありがとう"),
                ]
            )
        )
        info = whose_turn_posts.unanswered(posts)["bob"]
        self.assertEqual(info.excerpt, "@bob 回答です。ありがとう")
        self.assertEqual(info.text, "@bob 回答です。ありがとう")
        self.assertTrue(info.reply_to_own)
        self.assertFalse(info.reacted)
        self.assertEqual(info.post_id, f"C{T2}alice")

    def test_pr_posts_include_reviews_and_threads_in_time_order(self) -> None:
        p = pr(
            comments=conn(comment(user("bob"), T3, "@alice c")),
            reviews=conn(review(user("carol"), "COMMENTED", T1, body="@alice r")),
            reviewThreads=conn(thread(comment(user("dave"), T2, "@alice t"))),
        )
        posts = whose_turn_posts.posts_of_pr(p)
        self.assertEqual([x.at for x in posts], [T1, T2, T3])
        self.assertEqual(whose_turn_posts.unanswered(posts)["alice"].since, T1)

    def test_open_prs_referencing_dedups_and_skips_closed(self) -> None:
        tl: list[Event] = [
            {
                "__typename": "CrossReferencedEvent",
                "source": {"__typename": "PullRequest", "number": 9, "state": "OPEN"},
            },
            {
                "__typename": "CrossReferencedEvent",
                "source": {"__typename": "PullRequest", "number": 9, "state": "OPEN"},
            },
            {
                "__typename": "CrossReferencedEvent",
                "source": {"__typename": "PullRequest", "number": 8, "state": "MERGED"},
            },
            {
                "__typename": "CrossReferencedEvent",
                "source": {"__typename": "Issue", "number": 7},
            },
        ]
        self.assertEqual(whose_turn_posts.open_prs_referencing(issue(timeline=tl)), [9])

    def test_open_prs_by_branch_or_title_token(self) -> None:
        prs = [
            pr(number=20, headRefName="feature/1-tacit", title="x"),
            pr(number=21, headRefName="fix/11-other", title="Feature/1 design"),
            pr(number=22, headRefName="fix/11-other", title="no match 10"),
        ]
        self.assertEqual(whose_turn_posts.open_prs_referencing(issue(), prs), [20, 21])

    def test_assigned_at_uses_latest_event_for_that_person(self) -> None:
        i = issue(
            timeline=[assigned("bob", T1), assigned("bob", T2), assigned("alice", T3)]
        )
        self.assertEqual(whose_turn_posts.assigned_at(i, "bob"), T2)
        self.assertIsNone(whose_turn_posts.assigned_at(i, "carol"))

    def test_fill_reactions_marks_reacted_and_limits(self) -> None:
        waits = [wait("bob", "C1"), wait("carol", "C2")]
        payload = {
            "data": {
                "nodes": [
                    {
                        "id": "C1",
                        "reactions": {
                            "totalCount": 1,
                            "nodes": [{"user": {"login": "bob"}}],
                        },
                    },
                    {
                        "id": "C2",
                        "reactions": {
                            "totalCount": 60,
                            "nodes": [{"user": {"login": "x"}}] * 50,
                        },
                    },
                ]
            }
        }
        with swap(whose_turn_cli, ghcli.gh)(lambda *args, graphql_errors=False: json.dumps(payload)):
            filled, limits = whose_turn_cli.fill_reactions(waits)
        self.assertEqual([(w.who, w.info.reacted) for w in filled], [("bob", True), ("carol", False)])
        self.assertEqual(limits, ["C2: リアクション 60 件のうち 50 件しか見ていない"])

    def test_fill_reactions_matches_login_case_insensitively(self) -> None:
        waits = [wait("Bob", "C1")]
        payload = {"data": {"nodes": [{"id": "C1", "reactions": {"totalCount": 1, "nodes": [{"user": {"login": "bob"}}]}}]}}
        with swap(whose_turn_cli, ghcli.gh)(lambda *args, graphql_errors=False: json.dumps(payload)):
            ((_, info, _),), _limits = whose_turn_cli.fill_reactions(waits)
        self.assertTrue(info.reacted)

    def test_fill_reactions_skips_not_found_but_stops_on_other_errors(self) -> None:
        """取得の間に発言が消えると nodes の該当が null で NOT_FOUND が付く。それで report 全体を落とさない"""
        waits = [wait("bob", "C1")]
        errors: list[dict[str, object]] = [{"type": "NOT_FOUND", "path": ["nodes", 0]}]
        seen: list[bool] = []

        def fake(*args: str, graphql_errors: bool = False) -> str:
            seen.append(graphql_errors)
            return json.dumps({"data": {"nodes": [None]}, "errors": errors})

        with swap(whose_turn_cli, ghcli.gh)(fake):
            self.assertEqual(whose_turn_cli.fill_reactions(waits), (waits, []))  # 誰もリアクションしていないまま、上限の行も無し
            self.assertEqual(seen, [True])
            errors.append({"type": "FORBIDDEN"})
            with self.assertRaises(SystemExit):
                whose_turn_cli.fill_reactions(waits)


def wait(who: str, post_id: str) -> whose_turn_scan.Wait:
    """who がまだ返していない呼びかけ 1 件（投稿の id だけを見る試験の材料）"""
    info = whose_turn_posts.Mention(post_id=post_id, since=T1, by="alice", excerpt="", text="", reply_to_own=False)
    return whose_turn_scan.Wait(who, info, issue())


Answer = Union[tuple[int, object], tuple[int, object, str]]   # (終了コード, 本文[, stderr])


def gh_runs(calls: list[Sequence[str]], *responses: Answer) -> Callable[..., subprocess.CompletedProcess[str]]:
    """subprocess.run の偽。responses を順に返す。本文は文字列ならそのまま、ほかは JSON。
    stderr を省くと、本物の gh の GraphQL のエラーと同じく gh: <message>（成功なら空）"""
    results = iter(responses)

    def run(argv: Sequence[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        code, body, *err = next(results)
        out = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, code, out, err[0] if err else ("gh: error" if code else ""))

    return run


def missing(field: str) -> dict[str, object]:
    return {"errors": [{
        "message": f"Field '{field}' doesn't exist on type 'PullRequest'",
        "extensions": {"code": "undefinedField", "typeName": "PullRequest", "fieldName": field},
    }]}


def page(*nodes: PrAnswer) -> dict[str, object]:
    return {"data": {"repository": {"pullRequests": {
        "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": list(nodes)}}}}


def one(node: PrAnswer) -> dict[str, object]:
    """番号で指した PR 1 件の答え"""
    return {"data": {"repository": {"pullRequest": node}}}


class Fetch(unittest.TestCase):
    def fetch(self, *responses: Answer) -> tuple[list[whose_turn_open.OpenPr], list[str]]:
        calls: list[Sequence[str]] = []
        with (
            mock.patch.object(shutil, "which", return_value="gh"),
            mock.patch.object(subprocess, "run", gh_runs(calls, *responses)),
        ):
            got = whose_turn_cli.fetch_prs(ghnode.Repo("o", "n"))
        return got, [next(a for a in argv if a.startswith("query=")) for argv in calls]

    def test_the_query_reads_the_kind_of_assignee_and_author(self) -> None:
        q = " ".join(whose_turn_open.PR_QUERY.split())
        self.assertIn(
            "assignees: assignedActors(first: 10) { totalCount nodes { __typename ... on Actor { login } } }", q
        )
        self.assertIn("author { login __typename }", q)

    def test_a_github_without_assigned_actors_is_read_again_without_kinds(self) -> None:
        got, queries = self.fetch((1, missing("assignedActors")), (0, page(raw_pr())))
        self.assertEqual(got, [pr(kinds_unknown=True)])
        self.assertEqual(queries, ["query=" + whose_turn_open.PR_QUERY, "query=" + whose_turn_open.LEGACY_PR_QUERY])
        self.assertEqual(self.fetch((0, page(raw_pr())))[0], [pr()])
        # UserConnection の __typename はいつも User で、取ると Bot も人に数える
        self.assertIn("assignees(first: 10) { totalCount nodes { login } }", " ".join(whose_turn_open.LEGACY_PR_QUERY.split()))

    def roles(self, who: str, *responses: Answer) -> tuple[dict[str, object], list[Sequence[str]]]:
        """--role 1 --role 9 の出力の JSON と、gh の起動"""
        calls: list[Sequence[str]] = []
        out = io.StringIO()
        with (
            mock.patch.object(shutil, "which", return_value="gh"),
            mock.patch.object(subprocess, "run", gh_runs(calls, *responses)),
            contextlib.redirect_stdout(out),
        ):
            whose_turn_cli.main("", [who, "--repo", "o/n", "--role", "1", "--role", "9"])
        return json.loads(out.getvalue()), calls

    def test_role_reads_only_the_named_prs_and_follows_who_holds_them(self) -> None:
        """番号で指した PR の role は --json の role と同じ決め方: 作者か、担当として受けた人が implementer"""
        mine, handed = one(raw_pr(number=1)), one(raw_pr(number=9, assignees=conn(user("bob"))))
        got, calls = self.roles("alice", (0, mine), (0, handed))
        self.assertEqual(got, {"schema": 1, "repo": "o/n", "login": "alice",
                               "roles": [{"number": 1, "role": "implementer"}, {"number": 9, "role": "reviewer"}]})
        self.assertEqual([argv[-2:] for argv in calls], [["-F", "number=1"], ["-F", "number=9"]])
        self.assertEqual(self.roles("bob", (0, mine), (0, handed))[0]["roles"],
                         [{"number": 1, "role": "reviewer"}, {"number": 9, "role": "implementer"}])

    def test_role_reads_a_closed_pr_that_has_no_commits(self) -> None:
        emptied, handed = one(raw_pr(number=1, commits={"nodes": []})), one(raw_pr(number=9, assignees=conn(user("bob"))))
        self.assertEqual(self.roles("alice", (0, emptied), (0, handed))[0]["roles"],
                         [{"number": 1, "role": "implementer"}, {"number": 9, "role": "reviewer"}])

    def test_role_on_a_github_without_assigned_actors_stays_with_the_author(self) -> None:
        handed = one(raw_pr(number=9, assignees=conn({"login": "bob"})))
        got, _ = self.roles("alice", (1, missing("assignedActors")), (0, one(raw_pr(number=1))), (0, handed))
        self.assertEqual(got["roles"], [{"number": 1, "role": "implementer"}, {"number": 9, "role": "implementer"}])

    def test_role_does_not_go_with_the_options_of_the_full_report(self) -> None:
        for flag in ("--all", "--materials"):
            with self.subTest(flag), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                whose_turn_cli.main("", ["bob", "--repo", "o/n", "--role", "1", flag])

    def test_a_504_is_retried_with_or_without_an_errors_body(self) -> None:
        for body in ("", {"errors": [{"message": "Something went wrong"}]}):
            with self.subTest(body=body):
                calls: list[Sequence[str]] = []
                timeout = (1, body, "gh: HTTP 504: Gateway Timeout")
                with (
                    mock.patch.object(shutil, "which", return_value="gh"),
                    mock.patch.object(subprocess, "run", gh_runs(calls, timeout, (0, {}))),
                ):
                    self.assertEqual(ghcli.gh("api", "graphql", graphql_errors=True), "{}")
                self.assertEqual(len(calls), 2)

    def test_other_graphql_errors_still_stop(self) -> None:
        for body in (missing("isDraft"), {"errors": [{"message": "Resource limits exceeded"}]}):
            with self.subTest(body=body), self.assertRaises(SystemExit):
                self.fetch((1, body))

    def test_errors_stop_in_gh_unless_the_caller_reads_them(self) -> None:
        """ほかの呼び手（/catchup など）は今までどおり gh の失敗で止まる"""
        with (
            mock.patch.object(shutil, "which", return_value="gh"),
            mock.patch.object(subprocess, "run", gh_runs([], (1, missing("assignedActors")))),
            self.assertRaises(SystemExit),
        ):
            ghcli.gh("api", "graphql")


class Truncation(unittest.TestCase):
    def test_pr_limits_cover_each_reviewers_latest_opinion(self) -> None:
        """切れていると指摘対応を集約値どおり残す（turn.owes_change_requests）ので、そのことを見ていないものに出す"""
        p = pr(latestOpinionatedReviews=conn({"state": "CHANGES_REQUESTED", "author": user("bob")}, total=31))
        self.assertIn("#1: 人ごとの意見 31 件のうち 1 件しか見ていない", whose_turn_posts.limits_of_pr(p))

    def test_reports_when_total_exceeds_fetched(self) -> None:
        c = ghnode.Conn((None,) * 100, 130)
        self.assertEqual(
            ghpage.truncated(c, "コメント", "#9"),
            "#9: コメント 130 件のうち 100 件しか見ていない",
        )
        self.assertIsNone(ghpage.truncated(ghnode.Conn((None,) * 100, 100), "コメント", "#9"))

    def test_pr_limits_cover_reviews_and_thread_comments(self) -> None:
        p = pr(
            reviews=conn(total=70),
            timelineItems=conn(
                total=51
            ),  # 履歴は検査しない（totalCount が itemTypes で絞る前の総数のため）
            reviewThreads=conn(
                thread(comment(user("bob"), T1), total=40)
            ),
        )
        self.assertEqual(
            whose_turn_posts.limits_of_pr(p),
            [
                "#1: レビュー 70 件のうち 0 件しか見ていない",
                "#1: スレッド内コメント 40 件のうち 1 件しか見ていない",
            ],
        )


class LocalTime(unittest.TestCase):
    """時刻は全部ローカルで出す。見出しだけローカルで行が UTC だと同じ報告の中で 9 時間ずれる"""

    def test_rows_follow_local_tz(self) -> None:
        jst = dt.timezone(dt.timedelta(hours=9))
        with mock.patch.object(whose_turn_posts, "LOCAL_TZ", jst):
            self.assertEqual(whose_turn_posts.local_time("2026-08-01T23:30:00Z"), "08-02 08:30")
            self.assertEqual(
                whose_turn_posts.local_time("2026-08-01T23:30:00Z", "%Y-%m-%d"), "2026-08-02"
            )
            p = pr(reviews=conn(review(user("bob"), "APPROVED", "2026-08-01T23:30:00Z")))
            self.assertEqual(
                whose_turn_facts.review_state_fact(p, "bob"),
                ["bob のレビュー: APPROVED（08-02 08:30）"],
            )


class Display(unittest.TestCase):
    def test_cut_by_display_width(self) -> None:
        self.assertEqual(whose_turn_posts.cut("日本語abc", 7), "日本語a…")
        self.assertEqual(whose_turn_posts.cut("short", 10), "short")
