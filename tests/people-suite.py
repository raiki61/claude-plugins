#!/usr/bin/env python3
"""attention/scripts/lib/people.py（その件に関わっている人の事実）を pin する回帰テスト。GitHub には触らない。

/whose-turn・/catchup は、担当者・レビューの依頼先の事実を people.py から読み、その上に自分の規則（誰のターンか）を組む。事実ごとに、持ち主の言葉か実測を添えて止める。
もう 1 つ、ほかのスクリプトが同じ事実を自分で読み直していないことを字で見る（Readback）。読み直すと、片方だけ直って
食い違う（持ち主 2026-11-04「それぞれ担保してるロジックはmyturnと共有してるだろうが、それを綺麗に担保していかないと
修正で崩れるのは怖いね。例えばさっきいれたPRが入ってれば実質担当だみたいなのとか」）。
"""
from __future__ import annotations

import pathlib
import re
import sys
import unittest
from typing import Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "attention" / "scripts"
sys.path.insert(0, str(SCRIPTS / "lib"))
import catchup_events  # noqa: E402
import catchup_fetch  # noqa: E402
import catchup_judge  # noqa: E402
import catchup_node  # noqa: E402
import people  # noqa: E402
import turn  # noqa: E402
import whose_turn_open  # noqa: E402
import whose_turn_scan  # noqa: E402
from catchup_case_fixtures import comment, issue, pr, thread  # noqa: E402
from ghnode import Actor, actor  # noqa: E402
from gh_answers import Actor as ActorAnswer, bot, Comment, conn, mannequin, team, user  # noqa: E402

USER, COPILOT, OLD, TEAM = map(actor, (user("a"), bot("Copilot"), mannequin("old"), team("o/core")))


def assigned(*actors: ActorAnswer, unknown: bool = False) -> catchup_node.Issue:
    """actors（GitHub の答えの形）が担当の件"""
    return issue(assignees=conn(list(actors)), kinds_unknown=unknown)


class Login(unittest.TestCase):
    def test_deleted_account_is_none(self) -> None:
        # 実測: 退会済みのアカウントは author・actor が null で返る（GitHub の「ghost」）
        self.assertIsNone(people.login(None))
        self.assertEqual(people.login(USER), "a")
        self.assertEqual(people.login(COPILOT), "Copilot")


class Answerable(unittest.TestCase):
    """返答できる人は User だけ（attention の決まり「人に数えるのは返答できるアカウント（User）だけで、Copilot
    などの Bot・Mannequin（他のサービスから移した履歴の、実在しない名義）・退会済みは数えない」）。"""

    def test_user_only(self) -> None:
        self.assertEqual(people.answerable(USER), "a")
        for nobody in (COPILOT, OLD, Actor("Organization", "o"), None):
            self.assertIsNone(people.answerable(nobody), nobody)
        # login の有無で見分けない（クエリに Bot { login } を足した途端 Bot が人になる）
        self.assertIsNone(people.answerable(actor({"login": "x"})))

    def test_assigned_people(self) -> None:
        self.assertEqual(people.assigned_people(assigned(user("a"), bot("Copilot"), mannequin("m"))), ["a"])
        # 種別を返さない GitHub（GHES など、assignedActors が無い）では、人か Bot か分からないので login の取れた全員
        self.assertEqual(people.assigned_people(assigned({"login": "a"}, {"login": "Copilot"}, {}, unknown=True)),
                         ["a", "Copilot"])


class Logins(unittest.TestCase):
    def test_bots_stay_in_github_order(self) -> None:
        # 担当者の表示と「担当未設定」の数には Bot も入れる。Copilot を Assignees に入れると Copilot が進めて PR を出す
        # （https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github
        # 「You can ask Copilot to start working on an issue by assigning the issue to Copilot.」）
        self.assertEqual(people.logins(assigned(bot("Copilot"), user("a"))), ["Copilot", "a"])
        self.assertEqual(people.logins(assigned()), [])


class BotAssignee(unittest.TestCase):
    """Copilot だけに振った issue は、担当者の表示では Copilot が担当の物、ターンの規則では誰にも渡っていない物。
    問いが違う（担当は誰か・返答できる人か）ので揃えない、を 1 か所で止める。"""

    def test_display_counts_it_turn_does_not(self) -> None:
        node = assigned(bot("Copilot"))
        self.assertEqual(people.logins(node), ["Copilot"])
        self.assertEqual(people.assigned_people(node), [])
        self.assertIs(turn.assigned_people, people.assigned_people)


class Reviewer(unittest.TestCase):
    """レビューの依頼先の名前。Team は org/slug（combinedSlug）。GitHub の画面の依頼先と @ の呼びかけの字で、/whose-turn と
    /catchup で同じ Team が別の字（org/slug と name）で出ていた（タスク 48676c）。"""

    def test_user_team_and_others(self) -> None:
        self.assertEqual(people.reviewer(USER), "a")
        self.assertEqual(people.reviewer(TEAM), "o/core")
        self.assertEqual(people.team_slug(TEAM), "o/core")
        for nobody in (COPILOT, Actor("Bot"), None):
            self.assertIsNone(people.reviewer(nobody), nobody)
        self.assertIn("... on Team { combinedSlug }", people.REVIEWER)

    def test_whose_turn_and_catchup_show_the_same_name(self) -> None:
        self.assertIs(catchup_judge.reviewer_name, people.reviewer)
        self.assertIs(vars(whose_turn_scan)["people"], people)
        self.assertEqual(catchup_fetch.QUERY.count("requestedReviewer " + people.REVIEWER), 2)
        self.assertIn("requestedReviewer " + people.REVIEWER, whose_turn_open.PR_QUERY)


class DeletedAuthor(unittest.TestCase):
    """退会済みの名義は、比べるときはどのコマンドも people.login の None で比べ、名前を出す所でだけ「（不明）」にする
    （タスク 48676c）。/catchup が「（不明）」の字で比べていた間は、退会済みの作者が持ち主の側（turn.owner_side。退会済みの
    作者は None で入る）の外の人に数えられ、/whose-turn のスレッドのターン（turn.thread_turns）と言い方が割れた。"""

    def handed(self, *authors: Optional[ActorAnswer]) -> catchup_node.PullRequest:
        """作者が退会済みで、私（me）に渡された PR。スレッドは authors の順"""
        said: list[Comment] = [{**comment(f"2026-11-0{i + 1}T00:00:00Z", "", "b"), "author": a} for i, a in enumerate(authors)]
        return pr(author=None, assignees=conn([user("me")]), reviewThreads=conn([thread("a.py", False, *said)]))

    def test_side_of_a_deleted_author_matches_thread_turns(self) -> None:
        # bob が指摘し、退会済みの作者（持ち主の側）が返した。/whose-turn では bob が再確認するターンで、私のターンではない
        node = self.handed(user("bob"), None)
        self.assertEqual([(w, ps) for _, w, _, ps in turn.thread_turns(node)], [("bob", set())])
        (th,) = catchup_judge.unresolved_threads(node, "me")
        self.assertFalse(th.my_turn)
        # 前は「（不明）」が側の外に数えられ、「私は入っていない（他の人同士の会話）」と出ていた
        self.assertEqual(th.side_last, "（不明）")

    def test_names_are_filled_only_for_display(self) -> None:
        self.assertEqual(catchup_events.name_of(None), "（不明）")
        self.assertEqual(catchup_events.name_of(USER), "a")


class IssueAssignee(unittest.TestCase):
    """issue を持つのは返答できる担当（turn の assigned_people）。Copilot などの Bot だけに振った issue は起票者が持ち、
    /catchup の理由の表（reason_table）にも Bot の行を立てない（タスク 48676c。PR の側の turn.owners と同じ）。"""

    def test_catchup_reason_table_skips_bots(self) -> None:
        self.assertEqual(catchup_judge.reason_table(assigned(bot("Copilot")), ()), {})
        self.assertEqual(catchup_judge.reason_table(assigned(bot("Copilot"), user("me")), ()), {"me": [catchup_judge.ASSIGNED]})

    def test_issue_and_pr_take_assignees_with_the_same_fragment(self) -> None:
        self.assertEqual(whose_turn_open.ISSUE_QUERY.count(people.ASSIGNEES), 1)
        self.assertEqual(whose_turn_open.LEGACY_ISSUE_QUERY.count(people.LEGACY_ASSIGNEES), 1)
        self.assertEqual(whose_turn_open.PR_QUERY.count(people.ASSIGNEES), 1)
        self.assertEqual(catchup_fetch.QUERY.count(people.ASSIGNEES), 2)


class RequestedPerson(unittest.TestCase):
    def test_user_or_team(self) -> None:
        # attention の決まり「Copilot などの Bot だけへの依頼は依頼に数えない（`/whose-turn` と同じ）」
        self.assertTrue(people.requested_person(USER))
        self.assertTrue(people.requested_person(TEAM))
        for nobody in (COPILOT, OLD, actor({"login": "x"}), None):
            self.assertFalse(people.requested_person(nobody), nobody)


# 人の事実をほかのスクリプトが読み直している字。people.py と ghtext.py（is_bot）の外で当たれば赤
Q = "[\"']"
READBACK = {
    "人の種別を __typename の字で比べている":
        rf"(?:__typename{Q}\)?\]?|\.kind)\s*(?:==|!=|in)\s*\(?[^)\n]*{Q}(?:User|Bot|Mannequin|Organization|Team){Q}",
    "担当者を自分で読んでいる": rf"assignees{Q}\]\s*\[\s*{Q}nodes|get\({Q}assignees{Q}\s*,\s*\{{\}}\)\s*\.get\({Q}nodes"
                                r"|\.assignees\.nodes",
    # 取り方（GraphQL の断片）も people.py の定数を使う（タスク 48676c）
    "担当者の断片を自分で書いている": r"\bassignees(?::\s*\{?\w+\}?)?\s*\(\s*first",
    "レビューの依頼先の断片を自分で書いている": r"\bon\s+Team\s*\{",
    # 比べる値は people.login の None のまま。表示の字を埋めると、比べた所で退会済みが誰かに数えられる
    # 空の字（""）を既定にするのは比べる側の都合なので当たらない。空でない字を埋めると当たる
    "login に表示の字を埋めている":
        rf"(?:login{Q}[\])]|\.login\b|\blogin\([^()\n]*\))\s*or\s*{Q}(?!{Q})|get\({Q}login{Q}\s*,\s*{Q}(?!{Q})",
}
FACTS = {SCRIPTS / "lib" / "people.py", SCRIPTS / "lib" / "ghtext.py"}


def readbacks(text: str) -> list[str]:
    return [why for why, pat in READBACK.items() if re.search(pat, text)]


class Readback(unittest.TestCase):
    def test_scripts_read_facts_from_people(self) -> None:
        hits: list[str] = []
        scanned = [p for p in sorted(SCRIPTS.rglob("*.py")) if p not in FACTS]
        # 走査の空振りを防ぐ（場所を変えて 1 本も読まなくなっても緑にならない）
        self.assertTrue({"catchup.py", "whose-turn.py", "turn.py"} <= {p.name for p in scanned})
        for path in scanned:
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                hits += [f"{path.relative_to(ROOT)}:{n}: {why}" for why in readbacks(line)]
        self.assertEqual(hits, [], "人の事実は attention/scripts/lib/people.py から読む")

    def test_patterns_catch_the_old_forms(self) -> None:
        # 検査の空振りを防ぐ。people.py へ移す前の、各スクリプトに在った字と、同じことを型のフィールドで書いた字
        for old in ('return (reviewer or {}).get("__typename") in ("User", "Team")',
                    'return actor["login"] if (actor or {}).get("__typename") == "User" else None',
                    'who = [a["login"] for a in i["assignees"]["nodes"]]',
                    'for a in (a["login"] for a in node["assignees"]["nodes"]):',
                    'any(a["login"] != author for a in node["assignees"]["nodes"])',
                    'any(a["login"] == me for a in node.get("assignees", {}).get("nodes", []))',
                    "others = [n for n in map(login, pr['assignees']['nodes']) if n]",
                    'return node["combinedSlug"] if (node or {}).get("__typename") == "Team" else None',
                    # タスク 48676c の前に各スクリプトに在った断片と、表示の字で比べていた login
                    "assignees(first: {WHO_FIRST}) {{ totalCount nodes {{ login }} }}",
                    "assignees(first: 20) {{ totalCount nodes {{ login }} }}",
                    'ASSIGNEES = f"assignees: {KINDS_FIELD}(first: 10) {{ totalCount',
                    "          ... on User{login} ... on Team{name}}}}",
                    'return (actor or {}).get("login") or "（不明）"',
                    'who = people.login(c["author"]) or "（不明）"',
                    'who = actor.get("login", "（不明）")',
                    'who = actor["login"] or "?"',
                    'if actor and actor.kind == "User":',
                    "for a in item.assignees.nodes:",
                    'who = actor.login or "?"'):
            self.assertTrue(readbacks(old), old)
        # 出来事の種類（kind）の比べは当たらない
        self.assertEqual(readbacks('if e.kind == "AssignedEvent":'), [])
        # 種別でない __typename の比べ（PR か issue か）は当たらない
        self.assertEqual(readbacks('is_pr = node["__typename"] == "PullRequest"'), [])
        # AssignedEvent の 1 人（assignee）は当たらない
        self.assertEqual(readbacks("... on AssignedEvent{createdAt actor{login} assignee{... on User{login}}}"), [])
        # 比べる側で空の字を既定にするのと、名前の定数（UNKNOWN）で表示の字を足すのは当たらない
        self.assertEqual(readbacks('author = (pr.get("author") or {}).get("login", "")'), [])
        self.assertEqual(readbacks("return people.login(actor) or UNKNOWN"), [])

    def test_commands_share_the_same_functions(self) -> None:
        # turn.py は people.py の事実を名前ごと引き継ぐだけで、同じ名前を自分で定義し直さない
        for name in ("ASSIGNEES", "KINDS_FIELD", "LEGACY_ASSIGNEES", "answerable", "assigned_people", "login"):
            self.assertIs(getattr(turn, name), getattr(people, name), name)


if __name__ == "__main__":
    unittest.main()
