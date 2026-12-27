"""catchup の試験の本体の部品: ブランチ・CI・積んだ PR・提案と、PR の形式の状態（_formal_state）。"""
from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Optional

from catchup_case_fixtures import (
    assoc, base_pr, BOT_REVIEWER, case, check_run, checks, comment, event_window, issue, ME, opinion, pr, PrAnswer, render, report_of, review, review_requested,
    Suggestion, T1, T2, thread, verdict,
)
from gh_answers import Actor, bot, conn, Event, mannequin, requests, team, user
import catchup_fetch
import catchup_judge
import catchup_node
import catchup_switch
import catchup_text
import catchup_threads
from ghnode import Repo
from kit.localgit import Branch
import people
import turn

if TYPE_CHECKING:
    from typing_extensions import Unpack


@case("branch-number")
def _branch_number() -> str:
    """ブランチ名の番号は区切りに挟まれた数字だけ。版の数字を番号にせず、1 桁は通す。"""
    got = {b: catchup_fetch.branch_number(b) for b in (
        "chore/1513-fold-remainders", "fix/7-typo", "issue-9", "chore/python3.12",
        "renovate/node-20.x", "feat/#1487-standing", "main", "")}
    want = {"chore/1513-fold-remainders": 1513, "fix/7-typo": 7, "issue-9": 9,
            "chore/python3.12": None, "renovate/node-20.x": None, "feat/#1487-standing": 1487,
            "main": None, "": None}
    return "BRANCH_OK" if got == want else f"BRANCH_NG {got}"


@case("branch-line")
def _branch_line() -> str:
    """--switch の結果の行は見出しの URL の直下（コマンドの本文が「URL は見出しの下の行から写す」で位置に依存する）。
    無ければ何も足さない。"""
    def draw(branch_lines: Iterable[str] = ()) -> list[str]:
        return catchup_text.render(report_of(pr()), branch_lines).splitlines()
    with_line = draw(branch_lines=["ブランチ feat/1: main から切り替えた", "    note"])
    without = draw()
    i = with_line.index("  https://example.invalid/pull/1")
    want = {"after_url": with_line[i + 1] == "  ブランチ feat/1: main から切り替えた",
            "note_indented": with_line[i + 2] == "      note",
            "absent": without[without.index("  https://example.invalid/pull/1") + 1] == ""}
    bad = [k for k, v in want.items() if not v]
    return "LINE_OK" if not bad else f"LINE_NG {','.join(bad)}\n" + "\n".join(with_line[:8])


@case("issue-branch")
def _issue_branch() -> str:
    """issue の移る先（純関数）。名前に番号を持つローカルのブランチが 1 本のときだけ。0 本・2 本以上は理由に候補名。
    版の数字（python3.12）は候補外。PR は head の名前の有無だけなので純関数を持たない。"""
    local = [Branch(b) for b in ("feat/12-a", "fix/12-b", "chore/python3.12", "chore/1513-x", "main")]
    one, two, zero = (catchup_switch.issue_branch(n, local) for n in (1513, 12, 99))
    want = {
        "one": one == "chore/1513-x",
        "two": isinstance(two, catchup_switch.Refused) and "feat/12-a, fix/12-b" in two.why,
        "zero": isinstance(zero, catchup_switch.Refused) and "#99" in zero.why,
        "version_not_number": isinstance(catchup_switch.issue_branch(12, [Branch("chore/python3.12")]), catchup_switch.Refused),
    }
    bad = [k for k, v in want.items() if not v]
    return "ISSUE_OK" if not bad else f"ISSUE_NG {','.join(bad)} {(one, two, zero)}"


@case("ci-material")
def _ci_material() -> str:
    """CI の材料: Actions の run だけログを取り、行頭の job・step・時刻を落として最後の ##[error] まで。
    それ以外の URL はログを取らずに指す。緑は出さない。"""
    node = pr(author=user(ME), head=checks(
        check_run("lint", "FAILURE", url="https://github.com/o/r/actions/runs/11/job/22"),
        check_run("ext", "FAILURE", url="https://ci.example.invalid/x"),
        check_run("ok", "SUCCESS")))
    seen = []

    def run_log(run: str, job: str) -> str:
        seen.append((run, job))
        rows = [f"lint\tstep\t2026-09-02T00:00:00.0Z L{i}" for i in range(1, 50)]
        rows[40] = "lint\tstep\t2026-09-02T00:00:00.0Z ##[error]Process completed with exit code 1."
        return "\n".join(rows)

    out = catchup_threads.render_ci(node, *catchup_threads.ci_failures(node, Repo("o", "r"), run_log=run_log))
    want = {
        "called": seen == [("11", "22")],
        "ends_at_error": out.rstrip().splitlines()[-1] != "  | L49"
        and "##[error]Process completed" in out and "L42" not in out,
        "prefix_dropped": "| L40" in out and "2026-09-02T" not in out,
        "tail": "L12" in out and "L11" not in out,
        "external": "=== ext  https://ci.example.invalid/x （言語名 plaintext）" in out and "run ではない" in out,
        "lang": "=== lint  https://github.com/o/r/actions/runs/11/job/22 （言語名 plaintext）" in out,
        "green_hidden": "=== ok" not in out,
    }
    return verdict("CI", want, out)


@case("stacked")
def _stacked() -> str:
    """取り込み先が既定ブランチでなければ、そのブランチとブランチの PR（同じリポジトリのものだけ。fork の同名のブランチは
    出さない）を出す。このブランチを base にする open PR（上に積む）は main() が取って渡す。4 件目があれば
    「他にもある」と言う（数は分からない）。"""
    node = pr(author=user(ME), baseRefName="feat/x",
              baseRef=assoc(base_pr(1590, cross=False), base_pr(1591, cross=True, author="forker")))
    out = render(node, stacked=[catchup_node.StackedPr(1601, "上の PR")])
    four = render(node, stacked=[catchup_node.StackedPr(n, f"PR {n}") for n in (1601, 1602, 1603, 1604)])
    gone = render(pr(baseRefName="feat/x", baseRef=None))
    none = render(pr(baseRefName="feat/x", baseRef=assoc()))
    # 同じブランチの PR が 4 件（古い→新しい）。新しい順に 3 件で、私のものは「作者 私」。総数 9 なら残りを断る
    many = render(pr(baseRefName="feat/x", baseRef=assoc(
        base_pr(1580, cross=False), base_pr(1585, cross=False, author=ME, state="MERGED", decision=None),
        base_pr(1590, cross=False), base_pr(1595, cross=False), total=9)))
    forks = render(pr(baseRefName="feat/x", baseRef=assoc(base_pr(1591, cross=True), total=748)))
    want = {
        "base": "  取り込み先: feat/x（既定 main ではない）" in out,
        "base_pr": "  そのブランチの PR: #1590 open・まだ承認されていない（REVIEW_REQUIRED）・作者 hanako" in out,
        "fork_hidden": "#1591" not in out,
        "stacked": "## つながっている先" in out and "  上に積む  #1601 上の PR" in out,
        "fourth": "#1603" in four and "#1604" not in four and "上に積む PR は他にもある" in four,
        "gone": "  取り込み先: feat/x（ブランチは消えている）" in gone and "そのブランチの PR" not in gone,
        "none": "  そのブランチの PR: ない" in none,
        "newest_first": many.index("#1595") < many.index("#1590") < many.index("#1585"),
        "cap": "#1580" not in many and "  （そのブランチの PR は他に 6 件。fork の分も含む。gh pr list --head feat/x --state all で見る）" in many,
        "mine": "  そのブランチの PR: #1585 merged・承認・要修正の判定なし（reviewDecision なし——まだ誰もレビューして"
                "いないか、承認の規則がない base。後者では承認しても付かない）・作者 自分" in many,
        "forks_only": "  そのブランチの PR: 新しい 1 件は fork の同名のブランチの分（全 748 件。gh pr list --head feat/x --state all で見る）" in forks,
        "no_section_without": "## つながっている先" not in render(node),
    }
    return verdict("STACKED", want, out)


@case("stacked-default")
def _stacked_default() -> str:
    """取り込み先が既定ブランチなら、取り込み先の行は出ない。"""
    out = render(pr(baseRefName="main", baseRef={**assoc(), "name": "main"}))
    return "STACKED_OK" if "取り込み先" not in out and "そのブランチの PR" not in out else "STACKED_NG\n" + out


@case("suggested")
def _suggested() -> str:
    """依頼先の候補（GitHub の suggestedReviewers）は、持ち主の PR でレビュー依頼が今は誰にも出ておらず、人に依頼した
    ことが無いか、依頼が外れてレビューが付いていないときに出す。根拠（発言あり・commit 者）を添え、空なら「なし」。
    依頼が出ている・依頼した後にレビューが付いた、なら出さない。作者以外の人だけが担当の PR では、
    作者でなく担当の人に出す。"""
    sugg: list[Suggestion] = [{"isAuthor": False, "isCommenter": True, "reviewer": user("enj")},
                              {"isAuthor": True, "isCommenter": False, "reviewer": user("pmengelbert")},
                              {"isAuthor": True, "isCommenter": True, "reviewer": user("both")},
                              {"isAuthor": False, "isCommenter": False, "reviewer": user("plain")}]
    out = render(pr(author=user(ME), suggestedReviewers=sugg))
    empty = render(pr(author=user(ME)))
    asked = conn([review_requested(T1, ME, "rev")])
    changed: list[PrAnswer] = [
        {"reviewRequests": requests(user("someone"))},
        {"isDraft": True}, {"reviewDecision": "CHANGES_REQUESTED"}, {"reviewDecision": "APPROVED"},
        {"author": user("other")},
        # GitHub はレビューを送った人を依頼の一覧から外す（#1901）。依頼した記録があれば渡し済み
        {"latestReviews": conn([review(T1, "rev")]), "requestEvents": asked},
        {"latestReviews": conn([review(T1, "rev")]), "requestEvents": asked, "reviewDecision": None},
        {"assignees": conn([user("rev")])}]
    hidden = [_with({"author": user(ME), "suggestedReviewers": sugg}, over) for over in changed]
    received = render(pr(author=user("other"), assignees=conn([user(ME)]), suggestedReviewers=sugg))
    want = {
        "line": "  依頼先の候補（GitHub の提案。決めるのは自分）: enj（この PR に発言あり）、"
                "pmengelbert（変更 file の commit 者）、both（発言あり・commit 者）、plain" in out,
        "reason": "レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）" in out,
        "empty": "  依頼先の候補（GitHub の提案）: なし" in empty,
        # 依頼あり・下書き・要修正・承認済み・他人の PR・依頼後のレビュー・作者以外だけの担当では、理由の行も候補の行も出ない
        "hidden": all("依頼先の候補" not in h and "依頼先を決めるのは自分" not in h for h in hidden),
        "received": "  依頼先の候補（GitHub の提案。決めるのは自分）: enj" in received,
    }
    return verdict("SUGGESTED", want, out)


def _with(base: PrAnswer, over: PrAnswer) -> str:
    """base に over を重ねた PR の報告"""
    answer: PrAnswer = {**base, **over}
    return render(pr(**answer))


def _mine(**over: Unpack[PrAnswer]) -> str:
    return _with({"author": user(ME)}, over)


def _asked_for(reviewer: Optional[Actor], t: str) -> Event:
    """reviewer へのレビュー依頼の出来事（人でない依頼先と、消えた依頼先も）"""
    return {**review_requested(t, ME, "x"), "requestedReviewer": reviewer}


def _changes(asked: Sequence[str], *by: str) -> str:
    # 変更要求の全員に人として依頼し直していれば、ターンはレビュアー（#1843）
    return _mine(reviewDecision="CHANGES_REQUESTED",
                 latestOpinionatedReviews=conn([opinion(b, "CHANGES_REQUESTED") for b in by]),
                 reviewRequests=requests(*map(user, asked)))


def _received(**over: Unpack[PrAnswer]) -> str:
    return _with({"author": user("alice"), "assignees": conn([user(ME)])}, over)


def _legacy(node: catchup_node.Node) -> str:
    # assignedActors の無い GitHub で取り直した形。assignee は login しか持たない
    return render(dataclasses.replace(node, kinds_unknown=True))


class _Formal:
    """形式の状態の試験の材料と、それを描いた文面。段の順に足す（後ろの段は前の段の材料を使う）。"""

    def __init__(self) -> None:
        self._requests_and_reviews()
        self._team_and_window()
        self._changes_and_owners()
        self._third_party_and_received()
        self._legacy_and_query()

    def _requests_and_reviews(self) -> None:
        self.reason = "レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）"
        self.rereq = "作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は自分）"
        self.norec = "作者以外の人のレビューが付いた。人宛のレビュー依頼を出した記録はない（依頼先を決めるか指摘対応は自分）"
        self.merge = "承認済みで依頼も残っていない（マージは自分）"
        self.person_ev = review_requested(T1, ME, "rev")
        self.asked = conn([self.person_ev])
        self.rev = conn([review(T1, "rev")])
        self.team = team("o/core")
        self.bot_req = requests(BOT_REVIEWER)
        self.bot_ev = _asked_for(BOT_REVIEWER, T2)
        self.bot_event = conn([self.bot_ev])
        # 実物の形は 依頼 → レビュー → 依頼が外れる。古いレビューの窓（reviews）が空でも人ごとの最新から読む
        self.reviewed = [_mine(latestReviews=self.rev, requestEvents=self.asked),
                         _mine(latestReviews=self.rev, requestEvents=self.asked, reviewDecision=None)]
        # 人宛の依頼の出来事が無いので、再依頼のターンでも候補は出る
        self.passerby = [_mine(latestReviews=self.rev), _mine(latestReviews=self.rev, reviewDecision=None),
                         _mine(latestReviews=self.rev, requestEvents=self.bot_event)]
        self.team_event = _mine(requestEvents=conn([_asked_for(self.team, T1)]),
                                assignees=conn([user("rev")]))
        # 担当に渡した PR は、渡す前のレビューや依頼の記録があっても、依頼先を決めるのは担当（/whose-turn と同じ。
        # 受けた担当のレビューは数えない）
        self.handed_before = [_mine(latestReviews=self.rev, requestEvents=self.asked, assignees=conn([user("rev")])),
                              _mine(latestReviews=self.rev, assignees=conn([user("rev")])),
                              _mine(requestEvents=self.asked, assignees=conn([user("rev")])),
                              _mine(latestReviews=conn([review(T1, "carol")]), assignees=conn([user("rev")])),
                              self.team_event]
        self.bot_event_only = _mine(requestEvents=self.bot_event)
        # 依頼先が削除済みのアカウントだと requestedReviewer は null で返る
        self.null_reviewer = _mine(reviewRequests=requests(None),
                                   requestEvents=conn([_asked_for(None, T1)]))
        self.kept = [_mine(requestEvents=self.asked),
                     _mine(latestReviews=conn([review(T1, ME)])),
                     _mine(latestReviews=conn([review(T1, "copilot", bot=True)])),
                     _mine(reviewRequests=self.bot_req),
                     self.bot_event_only,
                     self.null_reviewer,
                     _mine(assignees=conn([user(ME), user("rev")]))]
        self.assigned = [_mine(assignees=conn([user("rev")])),
                         _mine(assignees=conn([user("rev")]), reviewRequests=self.bot_req),
                         _mine(assignees=conn([user("rev")]), requestEvents=self.bot_event)]

    def _team_and_window(self) -> None:
        self.team_req = _mine(reviewRequests=requests(self.team))
        # 担当に渡しても、私が入ったスレッドで相手が返していれば、返すターンは私に残る
        self.thread_turn = _mine(assignees=conn([user("rev")]), reviewThreads=conn([thread(
               "a.py", False, comment(T1, ME, "ここはどうしますか"), comment(T2, "rev", "直します"))]))
        # 承認の規則が無い base では承認しても null のまま。/whose-turn と同じく REVIEW_REQUIRED と同じに扱う
        self.approved_on_null = _mine(reviewDecision=None, latestReviews=conn([review(T1, "rev", "APPROVED")]),
                                      requestEvents=self.asked)
        self.bot_left = _mine(reviewDecision="APPROVED", reviewRequests=self.bot_req)
        # 人宛の依頼が Bot 宛の前でも後でも、依頼したと読む
        self.orders = ([self.person_ev, self.bot_ev], [self.bot_ev, self.person_ev])
        self.mixed_reviewed = [_mine(latestReviews=self.rev, requestEvents=conn(o)) for o in self.orders]
        self.mixed_assigned = [_mine(assignees=conn([user("rev")]), requestEvents=conn(o)) for o in self.orders]
        self.window = catchup_judge.REQUEST_WINDOW
        self.bots = [self.bot_ev] * self.window
        self.full_window = _mine(requestEvents=conn([self.person_ev] * self.window))
        self.cut = [_mine(requestEvents=event_window(self.bots, True)), _mine(requestEvents=event_window(self.bots, None))]
        self.not_cut = [_mine(requestEvents=event_window(self.bots, False)), _mine(requestEvents=event_window(self.bots[1:], True))]
        self.cut_rereq = _mine(latestReviews=self.rev, requestEvents=event_window(self.bots, True))
        self.cut_assigned = _mine(assignees=conn([user("rev")]), requestEvents=event_window(self.bots, True))
        self.cut_asked = _mine(latestReviews=self.rev, requestEvents=event_window([self.person_ev] + self.bots[1:], True))
        self.cut_others = render(pr(latestReviews=self.rev, requestEvents=event_window(self.bots, True)))
        self.cap_line = f"  - レビュー依頼の出来事の古い方（新しい {self.window} 件で窓が埋まり、それより前が有りうる。"
        self.note = "前に人へ依頼していれば"
        self.cand = "  依頼先の候補（GitHub の提案"

    def _changes_and_owners(self) -> None:
        self.fix = "要修正が付いている（指摘対応は自分）"
        self.rerequested = _changes(["rev"], "rev")
        self.partly = [_changes(["rev"], "rev", "rev2"), _changes([], "rev"),
                       _mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=requests(self.team),
                             latestOpinionatedReviews=conn([opinion("rev", "CHANGES_REQUESTED")])),
                       _mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=requests(user("rev")),
                             latestOpinionatedReviews=conn([opinion("rev", "CHANGES_REQUESTED")], total=31))]
        # 持ち主は /whose-turn と同じ turn.owners。持ち主しか外せないターンは渡した担当の人へ
        self.red = checks(check_run("lint", "FAILURE"))
        self.copilot = bot("copilot-swe-agent")
        self.not_people = [_mine(assignees=conn([self.copilot])),
                           _mine(assignees=conn([mannequin("old-user")]))]
        self.handed_red = _mine(assignees=conn([user("rev"), self.copilot]), head=self.red)
        self.received_red = render(pr(author=user("alice"), assignees=conn([user(ME)]), head=self.red))
        self.third = render(pr(author=user("alice"), assignees=conn([user("rev")])))

    def _third_party_and_received(self) -> None:
        self.before: list[PrAnswer] = [{"requestEvents": conn([review_requested(T1, "alice", "carol")])},
                                       {"latestReviews": conn([review(T1, "carol")])}]
        handed: PrAnswer = {"author": user("alice"), "assignees": conn([user("rev")])}
        self.third_before = [_with(handed, over) for over in self.before]
        self.third_before_red = _with({**handed, "head": self.red}, self.before[0])
        self.third_deleted_before = _with({**handed, "author": None}, self.before[1])
        # 依頼の記録がある渡した PR も、依頼先を決めるのと CI 赤は担当の人が持つ
        self.before_red = _mine(requestEvents=self.asked, assignees=conn([user("rev")]), head=self.red)
        self.received_asking = _received(reviewRequests=requests(user("carol")))
        self.received_unasked = _received()
        self.cut_received = _received(requestEvents=event_window(self.bots, True))
        # 受けた担当の私のレビューは数えない。渡す前の依頼は、外れたままなら依頼先を決め直すのは私
        self.received_before = [_received(latestReviews=conn([review(T1, ME)])),
                                _received(requestEvents=conn([review_requested(T1, "alice", "carol")]))]
        # タスク e199f8 の例: 作者 alice・担当の私・依頼は無し・carol のコメントのレビューが 1 件
        self.received_reviewed = _received(latestReviews=conn([review(T1, "carol")]))
        self.received_draft_conflict = _received(isDraft=True, mergeable="CONFLICTING")
        self.handed_draft_conflict = _mine(assignees=conn([user("rev")]), isDraft=True, mergeable="CONFLICTING")
        self.received_changes = _received(reviewDecision="CHANGES_REQUESTED",
                                          latestOpinionatedReviews=conn([opinion("carol", "CHANGES_REQUESTED")]))
        self.received_merge = _received(reviewDecision="APPROVED")
        self.two = conn([user("bob"), user("carol")])
        self.two_assignees = [render(pr(author=user("alice"), assignees=self.two)),
                              render(pr(author=user("alice"), assignees=self.two, head=self.red))]
        self.two_with_me = [render(pr(author=user("alice"), assignees=conn([user(ME), user("carol")]))),
                            render(pr(author=user("alice"), assignees=conn([user("carol"), user(ME)]), head=self.red))]
        self.deleted_author = [render(pr(author=None)), render(pr(author=None, isDraft=True)),
                               render(pr(author=None, head=self.red))]
        self.deleted_handed = render(pr(author=None, assignees=conn([user(ME)]),
                                        latestReviews=conn([{**review(T1, "x"), "author": None}])))
        self.deleted_reviewed = render(pr(author=None, assignees=conn([user(ME)]), latestReviews=conn([review(T1, "carol")])))
        self.co_assignee = render(pr(author=user("alice"), assignees=conn([user("alice"), user(ME)])))
        # issue は担当がいれば担当を待つ（タスク e07d56）。Bot だけが担当なら起票者、担当も起票者も私でなければ起票者
        self.issue_waits = [render(issue(author=user("alice"), assignees=conn([user("bob")]))),
                            render(issue(author=user(ME), assignees=conn([user("bob")]))),
                            render(issue(author=user("alice"), assignees=conn([bot("copilot")]))),
                            render(issue(author=user("alice"))),
                            render(issue(author=user(ME)))]

    def _legacy_and_query(self) -> None:
        self.legacy_handed = _legacy(pr(author=user(ME), assignees=conn([{"login": "copilot"}])))
        self.legacy_red = _legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), head=self.red))
        self.legacy_issue = _legacy(issue(assignees=conn([{"login": ME}])))
        self.legacy_third = _legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}])))
        self.legacy_third_red = _legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}]), head=self.red))
        self.legacy_unassigned = [_legacy(pr(author=user(ME))), _legacy(pr(author=user(ME), assignees=conn([{"login": ME}])))]
        self.legacy_cut = _legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), requestEvents=event_window(self.bots, True)))
        self.kinds_line = "  - assignee が人か Bot か（この GitHub は assignedActors を返さない。"
        self.opinions_line = "  - 人ごとの意見の残り 30 件（31 件中、1 件だけ取った）。変更要求の全員に依頼し直したかを見ずに"
        self.query = catchup_fetch.QUERY


def _formal_want_requests(s: _Formal) -> dict[str, bool]:
    return {
        "rereq": all(s.rereq in h and "● 自分の番" in h and s.reason not in h and s.norec not in h
                     and "依頼先の候補" not in h for h in s.reviewed),
        "passerby": all(s.norec in h and s.rereq not in h and s.reason not in h and "依頼先の候補" in h
                        for h in s.passerby),
        "mixed_events": all(s.rereq in h and s.norec not in h and "依頼先の候補" not in h for h in s.mixed_reviewed)
        and all("○ 待ち — 担当 rev 待ち" in h and "依頼先の候補" not in h for h in s.mixed_assigned),
        "null_is_rereq": s.rereq in s.approved_on_null and s.merge not in s.approved_on_null
        and "要修正が付いている（指摘対応は自分）" not in s.approved_on_null
        and "  承認: 承認・要修正の判定なし" in s.approved_on_null,
        "bot_left_merge": s.merge in s.bot_left,
        # 材料は手組みなので、判定が読むフィールドを QUERY が取っているかは字面で確かめる
        "query_fields": all(f in s.query for f in (
            "reviewRequests(first:20){nodes{requestedReviewer " + people.REVIEWER,
            f"requestEvents: timelineItems(last:{s.window}, itemTypes:[REVIEW_REQUESTED_EVENT]){{\n"
            "          pageInfo{hasPreviousPage} nodes{__typename",
            "requestedReviewer " + people.REVIEWER + "}}}",
            "latestReviews(first:100){nodes{author{__typename login}}}", turn.OPINIONS))
        and s.query.count(turn.ASSIGNEES) == 2,
        "legacy_query": catchup_fetch.LEGACY_QUERY.count(turn.LEGACY_ASSIGNEES) == 2
        and turn.KINDS_FIELD not in catchup_fetch.LEGACY_QUERY
        and turn.OPINIONS in catchup_fetch.LEGACY_QUERY,
        "rerequested": s.fix not in s.rerequested and "○ 待ち — レビュー待ち: rev" in s.rerequested
        and all(s.fix in h for h in s.partly) and s.opinions_line in s.partly[-1]
        and all("人ごとの意見の残り" not in h for h in s.partly[:-1] + [s.rerequested]),
        "not_people": all(s.reason in h and s.cand in h and "○ 待ち" not in h for h in s.not_people),
        "handed_red": "○ 待ち — 担当 rev 待ち" in s.handed_red and "CI 赤は" not in s.handed_red,
        "received_red": "CI 赤は担当（自分）しか外せない" in s.received_red and "自分が担当（assignee）" not in s.received_red,
        "received_asking": "○ 待ち — レビュー待ち: carol" in s.received_asking
        and "自分が担当（assignee）" not in s.received_asking,
        "received_unasked": f"● 自分の番 — {s.reason}" in s.received_unasked and s.cand in s.received_unasked
        and "自分が担当（assignee）" not in s.received_unasked,
        "received_before": all(f"● 自分の番 — {s.reason}" in h and s.cand in h and "自分が担当（assignee）" not in h
                               for h in s.received_before)
        and f"● 自分の番 — {s.norec}" in s.received_reviewed and s.cand in s.received_reviewed,
        "handed_before": all("○ 待ち — 担当 rev 待ち" in h and "● 自分の番" not in h and s.cand not in h
                             for h in s.handed_before),
    }


def _formal_want_received_and_legacy(s: _Formal) -> dict[str, bool]:
    return {
        "received_draft_conflict": all(r in s.received_draft_conflict
                                       for r in ("● 自分の番", "下書きのまま（渡すのは自分）", "コンフリクトの解消は担当（自分）"))
        and "○ 待ち — 担当 rev 待ち" in s.handed_draft_conflict
        and all(r not in s.handed_draft_conflict for r in ("下書きのまま（渡すのは自分）", "コンフリクトの解消は")),
        "received_changes": f"● 自分の番 — {s.fix}" in s.received_changes,
        "received_merge": f"● 自分の番 — {s.merge}" in s.received_merge,
        "two_assignees": all("○ 待ち — 担当 bob, carol 待ち" in h for h in s.two_assignees)
        and f"● 自分の番 — {s.reason}" in s.two_with_me[0] and s.cand in s.two_with_me[0]
        and "CI 赤は担当（自分）しか外せない" in s.two_with_me[1],
        "deleted_author": all("○ 待ち — 作者 （不明） 待ち" in h for h in s.deleted_author)
        and f"● 自分の番 — {s.reason}" in s.deleted_handed and f"● 自分の番 — {s.norec}" in s.deleted_reviewed,
        "co_assignee": "● 自分の番 — 自分が担当（assignee）" in s.co_assignee,
        "issue_waits": "○ 待ち — 担当 bob 待ち" in s.issue_waits[0] and "○ 待ち — 担当 bob 待ち" in s.issue_waits[1]
        and "○ 待ち — 起票者 alice 待ち" in s.issue_waits[2] and "○ 待ち — 起票者 alice 待ち" in s.issue_waits[3]
        and "○ 待ち — 待っている相手は記録にない" in s.issue_waits[4],
        "third_party": "○ 待ち — 担当 rev 待ち" in s.third and "○ 待ち — 作者 other 待ち" in render(pr()),
        "third_before": all("○ 待ち — 担当 rev 待ち" in h for h in s.third_before + [s.third_before_red, s.third_deleted_before]),
        "before_red": "○ 待ち — 担当 rev 待ち" in s.before_red and all(
            r not in s.before_red for r in (s.reason, s.cand, "CI 赤は")),
        "legacy": "○ 待ち — 担当 copilot 待ち" in s.legacy_handed and s.cand not in s.legacy_handed
        and "CI 赤は作者（自分）しか外せない" in s.legacy_red
        and "○ 待ち — 担当 bob 待ち" in s.legacy_third and "○ 待ち — 作者 alice 待ち" in s.legacy_third_red
        and all(s.kinds_line in h for h in (s.legacy_handed, s.legacy_red, s.legacy_third))
        and all(s.kinds_line not in h for h in [s.legacy_issue, s.handed_red] + s.legacy_unassigned),
        "query_one_type": s.query.count("REVIEW_REQUESTED_EVENT") == 1
        and s.query.count("requestedReviewer " + people.REVIEWER) == 2,
        "kept": all(s.reason in h and "依頼先の候補" in h and s.rereq not in h for h in s.kept),
        "assigned": all("○ 待ち — 担当 rev 待ち" in h and "依頼先の候補" not in h for h in s.assigned),
        "team_requested": "○ 待ち — レビュー待ち: o/core" in s.team_req and s.reason not in s.team_req,
        "team_event_text": "→ o/core" in s.team_event and "（依頼に数えない）" not in s.team_event,
        "bot_event_text": "→ Bot（依頼に数えない）" in s.bot_event_only and "（不明）" not in s.bot_event_only,
        "null_reviewer": "レビュー待ち" not in s.null_reviewer,
        "request_cap": s.cap_line in s.full_window and all(s.cap_line not in h for h in s.reviewed + s.kept),
        # 窓いっぱいでも前が無いと GitHub が言えば出さない。pageInfo が無ければ件数だけで出す
        "window_cut": all(s.cap_line in h and s.note not in h for h in s.cut)
        and all(s.cap_line not in h for h in s.not_cut),
    }


def _formal_want_window_cut(s: _Formal) -> dict[str, bool]:
    return {
        "cap_note": s.cap_line in s.cut_rereq and f"{s.note}再依頼のターンで、出している依頼先の候補は要らない" in s.cut_rereq
        and s.norec in s.cut_rereq and "依頼先の候補" in s.cut_rereq
        and s.cap_line in s.legacy_cut and f"{s.note}、担当に渡したと分けたのは誤り" in s.legacy_cut
        and s.cand in s.cut_received
        and all(s.cap_line in h and s.note not in h for h in (s.cut_assigned, s.cut_received))
        and all(s.cap_line in h and s.note not in h for h in (s.cut_asked, s.cut_others, s.full_window))
        and s.rereq in s.cut_asked,
        "thread_turn": "未解決スレッド 1 件で相手が返している（自分が返すターン）" in s.thread_turn,
    }


def _formal_detail(s: _Formal) -> list[str]:
    """失敗したときに添える、各材料の描いた文面の並び。"""
    return (s.reviewed + s.passerby + s.kept + s.assigned + s.mixed_reviewed + s.mixed_assigned + s.cut + s.not_cut
        + [s.team_req, s.thread_turn, s.approved_on_null, s.bot_left, s.full_window, s.cut_rereq, s.cut_assigned, s.cut_asked,
           s.cut_others, s.rerequested] + s.partly + s.not_people
        + [s.handed_red, s.received_red, s.third] + s.third_before + [s.third_before_red, s.third_deleted_before]
        + [s.before_red, s.received_asking, s.received_unasked, s.cut_received, s.received_reviewed, s.legacy_cut]
        + s.received_before + s.handed_before
        + [s.received_draft_conflict, s.handed_draft_conflict, s.received_changes, s.received_merge]
        + s.two_assignees + s.two_with_me + s.deleted_author + [s.deleted_handed, s.deleted_reviewed, s.co_assignee] + s.issue_waits
        + [s.legacy_handed, s.legacy_red, s.legacy_issue, s.legacy_third, s.legacy_third_red] + s.legacy_unassigned)


_FORMAL_WANT_PARTS = (_formal_want_requests, _formal_want_received_and_legacy, _formal_want_window_cut)


@case("formal-state")
def _formal_state() -> str:
    """依頼の一覧が空な自分の PR の分け方（rerequest・review_requested・assigned・unrequested）と、reviewDecision が null
    でも意見から導かないこと。再依頼の理由を人宛の依頼の記録の有無で言い分けること、Bot 宛と人宛が混ざった依頼の
    出来事。判定が頼る QUERY の選択と、依頼の出来事の窓が切れたか（件数と hasPreviousPage の両方）の申告と、その
    PR の分け方に添える読み違い（#1901）。"""
    s = _Formal()
    want: dict[str, bool] = {}
    for part in _FORMAL_WANT_PARTS:
        want.update(part(s))
    bad = [k for k, v in want.items() if not v]
    return "FORMAL_OK" if not bad else "FORMAL_NG " + ",".join(bad) + "\n" + "\n".join(_formal_detail(s))
