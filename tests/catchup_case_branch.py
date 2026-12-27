"""catchup の試験の本体の部品: ブランチ・CI・積んだ PR・提案と、PR の形式の状態（_formal_state）。"""
from types import SimpleNamespace

from catchup_case_fixtures import (
    assoc, base_pr, BOT_REVIEWER, case, catchup, check_run, checks, comment, conn, issue, ME, pr, render, review,
    review_requested, T1, T2, thread, user, verdict,
)


@case("branch-number")
def _branch_number():
    """ブランチ名の番号は区切りに挟まれた数字だけ。版の数字を番号にせず、1 桁は通す。"""
    got = {b: catchup.catchup_fetch.branch_number(b) for b in (
        "chore/1513-fold-remainders", "fix/7-typo", "issue-9", "chore/python3.12",
        "renovate/node-20.x", "feat/#1487-standing", "main", "")}
    want = {"chore/1513-fold-remainders": 1513, "fix/7-typo": 7, "issue-9": 9,
            "chore/python3.12": None, "renovate/node-20.x": None, "feat/#1487-standing": 1487,
            "main": None, "": None}
    return "BRANCH_OK" if got == want else f"BRANCH_NG {got}"


@case("branch-line")
def _branch_line():
    """--switch の結果の行は見出しの URL の直下（コマンドの本文が「URL は見出しの下の行から写す」で位置に依存する）。
    無ければ何も足さない。"""
    def draw(**flags):
        node = pr()
        ev, refs, unlinked = catchup.catchup_events.collect_events(node, ME, "")
        anchor, kind = catchup.catchup_events.find_anchor(ev, node, ME)
        return catchup.catchup_text.render(node, ME, ev, refs, unlinked, anchor, kind, False, 12,
                              catchup.collect_caps(node), **flags).splitlines()
    with_line = draw(branch_lines=["ブランチ feat/1: main から切り替えた", "    note"])
    without = draw()
    i = with_line.index("  https://example.invalid/pull/1")
    want = {"after_url": with_line[i + 1] == "  ブランチ feat/1: main から切り替えた",
            "note_indented": with_line[i + 2] == "      note",
            "absent": without[without.index("  https://example.invalid/pull/1") + 1] == ""}
    bad = [k for k, v in want.items() if not v]
    return "LINE_OK" if not bad else f"LINE_NG {','.join(bad)}\n" + "\n".join(with_line[:8])


@case("issue-branch")
def _issue_branch():
    """issue の移る先（純関数）。名前に番号を持つローカルのブランチが 1 本のときだけ。0 本・2 本以上は理由に候補名。
    版の数字（python3.12）は候補外。PR は head の名前の有無だけなので純関数を持たない。"""
    local = {"feat/12-a": "", "fix/12-b": "", "chore/python3.12": "", "chore/1513-x": "", "main": ""}
    one, two, zero = (catchup.catchup_switch.issue_branch(n, local) for n in (1513, 12, 99))
    want = {
        "one": one == ("chore/1513-x", ""),
        "two": two[0] is None and "feat/12-a, fix/12-b" in two[1],
        "zero": zero[0] is None and "#99" in zero[1],
        "version_not_number": catchup.catchup_switch.issue_branch(12, {"chore/python3.12": ""})[0] is None,
    }
    bad = [k for k, v in want.items() if not v]
    return "ISSUE_OK" if not bad else f"ISSUE_NG {','.join(bad)} {(one, two, zero)}"


@case("ci-material")
def _ci_material():
    """CI の材料: Actions の run だけログを取り、行頭の job・step・時刻を落として最後の ##[error] まで。
    それ以外の URL はログを取らずに指す。緑は出さない。"""
    node = pr(author=user(ME), head=checks(
        check_run("lint", "FAILURE", url="https://github.com/o/r/actions/runs/11/job/22"),
        check_run("ext", "FAILURE", url="https://ci.example.invalid/x"),
        check_run("ok", "SUCCESS")))
    seen = []

    def run_log(run, job):
        seen.append((run, job))
        rows = [f"lint\tstep\t2026-09-02T00:00:00.0Z L{i}" for i in range(1, 50)]
        rows[40] = "lint\tstep\t2026-09-02T00:00:00.0Z ##[error]Process completed with exit code 1."
        return "\n".join(rows)

    out = catchup.catchup_threads.render_ci(node, "o", "r", run_log=run_log)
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
def _stacked():
    """取り込み先が既定ブランチでなければ、そのブランチとブランチの PR（同じリポジトリのものだけ。fork の同名のブランチは
    出さない）を出す。このブランチを base にする open PR（上に積む）は main() が取って渡す。4 件目があれば
    「他にもある」と言う（数は分からない）。"""
    node = pr(author=user(ME), baseRefName="feat/x",
              baseRef=assoc(base_pr(1590, cross=False), base_pr(1591, cross=True, author="forker")))
    out = render(node, stacked=[{"number": 1601, "title": "上の PR"}])
    four = render(node, stacked=[{"number": n, "title": f"PR {n}"} for n in (1601, 1602, 1603, 1604)])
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
def _stacked_default():
    """取り込み先が既定ブランチなら、取り込み先の行は出ない。"""
    out = render(pr(baseRefName="main", baseRef=dict(assoc(), name="main")))
    return "STACKED_OK" if "取り込み先" not in out and "そのブランチの PR" not in out else "STACKED_NG\n" + out


@case("suggested")
def _suggested():
    """依頼先の候補（GitHub の suggestedReviewers）は、持ち主の PR でレビュー依頼が今は誰にも出ておらず、人に依頼した
    ことが無いか、依頼が外れてレビューが付いていないときに出す。根拠（発言あり・commit 者）を添え、空なら「なし」。
    依頼が出ている・依頼した後にレビューが付いた、なら出さない。作者以外の人だけが担当の PR では、
    作者でなく担当の人に出す。"""
    sugg = [{"isAuthor": False, "isCommenter": True, "reviewer": user("enj")},
            {"isAuthor": True, "isCommenter": False, "reviewer": user("pmengelbert")},
            {"isAuthor": True, "isCommenter": True, "reviewer": user("both")},
            {"isAuthor": False, "isCommenter": False, "reviewer": user("plain")}]
    out = render(pr(author=user(ME), suggestedReviewers=sugg))
    empty = render(pr(author=user(ME)))
    asked = conn([review_requested(T1, ME, "rev")])
    hidden = [render(pr(**{"author": user(ME), "suggestedReviewers": sugg, **over})) for over in (
        {"reviewRequests": conn([{"requestedReviewer": user("someone")}])},
        {"isDraft": True}, {"reviewDecision": "CHANGES_REQUESTED"}, {"reviewDecision": "APPROVED"},
        {"author": user("other")},
        # GitHub はレビューを送った人を依頼の一覧から外す（#1901）。依頼した記録があれば渡し済み
        {"latestReviews": conn([review(T1, "rev")]), "requestEvents": asked},
        {"latestReviews": conn([review(T1, "rev")]), "requestEvents": asked, "reviewDecision": None},
        {"assignees": conn([user("rev")])})]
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


def _mine(**over):
    return render(pr(**{"author": user(ME), **over}))


def _events(nodes, prev):
    # prev が None なら pageInfo を持たない材料（無ければ件数だけで切れたと見る）
    return dict(conn(nodes), **({} if prev is None else {"pageInfo": {"hasPreviousPage": prev}}))


def _changes(asked, *by):
    # 変更要求の全員に人として依頼し直していれば、ターンはレビュアー（#1843）
    return _mine(reviewDecision="CHANGES_REQUESTED",
                 latestOpinionatedReviews=conn([review(T1, b, "CHANGES_REQUESTED") for b in by]),
                 reviewRequests=conn([{"requestedReviewer": user(a)} for a in asked]))


def _received(**over):
    return render(pr(**{"author": user("alice"), "assignees": conn([user(ME)]), **over}))


def _legacy(node):
    # assignedActors の無い GitHub で取り直した形。assignee は login しか持たない
    return render(dict(node, assigneeKindsUnknown=True))


def _formal_requests_and_reviews(s):
    s.reason = "レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）"
    s.rereq = "作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は自分）"
    s.norec = "作者以外の人のレビューが付いた。人宛のレビュー依頼を出した記録はない（依頼先を決めるか指摘対応は自分）"
    s.merge = "承認済みで依頼も残っていない（マージは自分）"
    s.person_ev = review_requested(T1, ME, "rev")
    s.asked = conn([s.person_ev])
    s.rev = conn([review(T1, "rev")])
    s.team = {"__typename": "Team", "combinedSlug": "o/core"}
    s.bot_req = conn([{"requestedReviewer": BOT_REVIEWER}])
    s.bot_ev = dict(review_requested(T2, ME, "x"), requestedReviewer=BOT_REVIEWER)
    s.bot_event = conn([s.bot_ev])
    # 実物の形は 依頼 → レビュー → 依頼が外れる。古いレビューの窓（reviews）が空でも人ごとの最新から読む
    s.reviewed = [_mine(latestReviews=s.rev, requestEvents=s.asked),
                _mine(latestReviews=s.rev, requestEvents=s.asked, reviewDecision=None)]
    # 人宛の依頼の出来事が無いので、再依頼のターンでも候補は出る
    s.passerby = [_mine(latestReviews=s.rev), _mine(latestReviews=s.rev, reviewDecision=None),
                _mine(latestReviews=s.rev, requestEvents=s.bot_event)]
    s.team_event = _mine(requestEvents=conn([dict(review_requested(T1, ME, "x"), requestedReviewer=s.team)]),
                      assignees=conn([user("rev")]))
    # 担当に渡した PR は、渡す前のレビューや依頼の記録があっても、依頼先を決めるのは担当（/whose-turn と同じ。
    # 受けた担当のレビューは数えない）
    s.handed_before = [_mine(latestReviews=s.rev, requestEvents=s.asked, assignees=conn([user("rev")])),
                     _mine(latestReviews=s.rev, assignees=conn([user("rev")])),
                     _mine(requestEvents=s.asked, assignees=conn([user("rev")])),
                     _mine(latestReviews=conn([review(T1, "carol")]), assignees=conn([user("rev")])),
                     s.team_event]
    s.bot_event_only = _mine(requestEvents=s.bot_event)
    # 依頼先が削除済みのアカウントだと requestedReviewer は null で返る
    s.null_reviewer = _mine(reviewRequests=conn([{"requestedReviewer": None}]),
                         requestEvents=conn([dict(review_requested(T1, ME, "x"), requestedReviewer=None)]))
    s.kept = [_mine(requestEvents=s.asked),
            _mine(latestReviews=conn([review(T1, ME)])),
            _mine(latestReviews=conn([review(T1, "copilot", bot=True)])),
            _mine(reviewRequests=s.bot_req),
            s.bot_event_only,
            s.null_reviewer,
            _mine(assignees=conn([user(ME), user("rev")]))]
    s.assigned = [_mine(assignees=conn([user("rev")])),
                _mine(assignees=conn([user("rev")]), reviewRequests=s.bot_req),
                _mine(assignees=conn([user("rev")]), requestEvents=s.bot_event)]


def _formal_team_and_window(s):
    s.team_req = _mine(reviewRequests=conn([{"requestedReviewer": s.team}]))
    # 担当に渡しても、私が入ったスレッドで相手が返していれば、返すターンは私に残る
    s.thread_turn = _mine(assignees=conn([user("rev")]), reviewThreads=conn([thread(
        "a.py", False, comment(T1, ME, "ここはどうしますか"), comment(T2, "rev", "直します"))]))
    # 承認の規則が無い base では承認しても null のまま。/whose-turn と同じく REVIEW_REQUIRED と同じに扱う
    s.approved_on_null = _mine(reviewDecision=None, latestReviews=conn([review(T1, "rev", "APPROVED")]),
                            requestEvents=s.asked)
    s.bot_left = _mine(reviewDecision="APPROVED", reviewRequests=s.bot_req)
    # 人宛の依頼が Bot 宛の前でも後でも、依頼したと読む
    s.orders = ([s.person_ev, s.bot_ev], [s.bot_ev, s.person_ev])
    s.mixed_reviewed = [_mine(latestReviews=s.rev, requestEvents=conn(o)) for o in s.orders]
    s.mixed_assigned = [_mine(assignees=conn([user("rev")]), requestEvents=conn(o)) for o in s.orders]
    s.window = catchup.catchup_judge.REQUEST_WINDOW
    s.bots = [s.bot_ev] * s.window
    s.full_window = _mine(requestEvents=conn([s.person_ev] * s.window))
    s.cut = [_mine(requestEvents=_events(s.bots, True)), _mine(requestEvents=_events(s.bots, None))]
    s.not_cut = [_mine(requestEvents=_events(s.bots, False)), _mine(requestEvents=_events(s.bots[1:], True))]
    s.cut_rereq = _mine(latestReviews=s.rev, requestEvents=_events(s.bots, True))
    s.cut_assigned = _mine(assignees=conn([user("rev")]), requestEvents=_events(s.bots, True))
    s.cut_asked = _mine(latestReviews=s.rev, requestEvents=_events([s.person_ev] + s.bots[1:], True))
    s.cut_others = render(pr(latestReviews=s.rev, requestEvents=_events(s.bots, True)))
    s.cap_line = f"  - レビュー依頼の出来事の古い方（新しい {s.window} 件で窓が埋まり、それより前が有りうる。"
    s.note = "前に人へ依頼していれば"
    s.cand = "  依頼先の候補（GitHub の提案"


def _formal_changes_and_owners(s):
    s.fix = "要修正が付いている（指摘対応は自分）"
    s.rerequested = _changes(["rev"], "rev")
    s.partly = [_changes(["rev"], "rev", "rev2"), _changes([], "rev"),
              _mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=conn([{"requestedReviewer": s.team}]),
                   latestOpinionatedReviews=conn([review(T1, "rev", "CHANGES_REQUESTED")])),
              _mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=conn([{"requestedReviewer": user("rev")}]),
                   latestOpinionatedReviews=conn([review(T1, "rev", "CHANGES_REQUESTED")], total=31))]
    # 持ち主は /whose-turn と同じ turn.owners。持ち主しか外せないターンは渡した担当の人へ
    s.red = checks(check_run("lint", "FAILURE"))
    s.copilot = user("copilot-swe-agent", bot=True)
    s.not_people = [_mine(assignees=conn([s.copilot])),
                  _mine(assignees=conn([{"__typename": "Mannequin", "login": "old-user"}]))]
    s.handed_red = _mine(assignees=conn([user("rev"), s.copilot]), head=s.red)
    s.received_red = render(pr(author=user("alice"), assignees=conn([user(ME)]), head=s.red))
    s.third = render(pr(author=user("alice"), assignees=conn([user("rev")])))


def _formal_third_party_and_received(s):
    s.before = [dict(requestEvents=conn([review_requested(T1, "alice", "carol")])),
              dict(latestReviews=conn([review(T1, "carol")]))]
    s.third_before = [render(pr(author=user("alice"), assignees=conn([user("rev")]), **kw)) for kw in s.before]
    s.third_before_red = render(pr(author=user("alice"), assignees=conn([user("rev")]), head=s.red, **s.before[0]))
    s.third_deleted_before = render(pr(author=None, assignees=conn([user("rev")]), **s.before[1]))
    # 依頼の記録がある渡した PR も、依頼先を決めるのと CI 赤は担当の人が持つ
    s.before_red = _mine(requestEvents=s.asked, assignees=conn([user("rev")]), head=s.red)
    s.received_asking = _received(reviewRequests=conn([{"requestedReviewer": user("carol")}]))
    s.received_unasked = _received()
    s.cut_received = _received(requestEvents=_events(s.bots, True))
    # 受けた担当の私のレビューは数えない。渡す前の依頼は、外れたままなら依頼先を決め直すのは私
    s.received_before = [_received(latestReviews=conn([review(T1, ME)])),
                       _received(requestEvents=conn([review_requested(T1, "alice", "carol")]))]
    # タスク e199f8 の例: 作者 alice・担当の私・依頼は無し・carol のコメントのレビューが 1 件
    s.received_reviewed = _received(latestReviews=conn([review(T1, "carol")]))
    s.received_draft_conflict = _received(isDraft=True, mergeable="CONFLICTING")
    s.handed_draft_conflict = _mine(assignees=conn([user("rev")]), isDraft=True, mergeable="CONFLICTING")
    s.received_changes = _received(reviewDecision="CHANGES_REQUESTED",
                                latestOpinionatedReviews=conn([review(T1, "carol", "CHANGES_REQUESTED")]))
    s.received_merge = _received(reviewDecision="APPROVED")
    s.two = conn([user("bob"), user("carol")])
    s.two_assignees = [render(pr(author=user("alice"), assignees=s.two)),
                     render(pr(author=user("alice"), assignees=s.two, head=s.red))]
    s.two_with_me = [render(pr(author=user("alice"), assignees=conn([user(ME), user("carol")]))),
                   render(pr(author=user("alice"), assignees=conn([user("carol"), user(ME)]), head=s.red))]
    s.deleted_author = [render(pr(author=None)), render(pr(author=None, isDraft=True)),
                      render(pr(author=None, head=s.red))]
    s.deleted_handed = render(pr(author=None, assignees=conn([user(ME)]),
                               latestReviews=conn([dict(review(T1, "x"), author=None)])))
    s.deleted_reviewed = render(pr(author=None, assignees=conn([user(ME)]), latestReviews=conn([review(T1, "carol")])))
    s.co_assignee = render(pr(author=user("alice"), assignees=conn([user("alice"), user(ME)])))
    # issue は担当がいれば担当を待つ（タスク e07d56）。Bot だけが担当なら起票者、担当も起票者も私でなければ起票者
    s.issue_waits = [render(issue(author=user("alice"), assignees=conn([user("bob")]))),
                   render(issue(author=user(ME), assignees=conn([user("bob")]))),
                   render(issue(author=user("alice"), assignees=conn([user("copilot", bot=True)]))),
                   render(issue(author=user("alice"))),
                   render(issue(author=user(ME)))]
    s.legacy_handed = _legacy(pr(author=user(ME), assignees=conn([{"login": "copilot"}])))
    s.legacy_red = _legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), head=s.red))
    s.legacy_issue = _legacy(issue(assignees=conn([{"login": ME}])))


def _formal_legacy_and_query(s):
    s.legacy_third = _legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}])))
    s.legacy_third_red = _legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}]), head=s.red))
    s.legacy_unassigned = [_legacy(pr(author=user(ME))), _legacy(pr(author=user(ME), assignees=conn([{"login": ME}])))]
    s.legacy_cut = _legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), requestEvents=_events(s.bots, True)))
    s.kinds_line = "  - assignee が人か Bot か（この GitHub は assignedActors を返さない。"
    s.opinions_line = "  - 人ごとの意見の残り 30 件（31 件中、1 件だけ取った）。変更要求の全員に依頼し直したかを見ずに"
    s.query = catchup.catchup_fetch.QUERY


def _formal_want_requests(s):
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
            "reviewRequests(first:20){nodes{requestedReviewer " + catchup.catchup_fetch.people.REVIEWER,
            f"requestEvents: timelineItems(last:{s.window}, itemTypes:[REVIEW_REQUESTED_EVENT]){{\n"
            "          pageInfo{hasPreviousPage} nodes{__typename",
            "requestedReviewer " + catchup.catchup_fetch.people.REVIEWER + "}}}",
            "latestReviews(first:100){nodes{author{__typename login}}}", catchup.catchup_fetch.turn.OPINIONS))
        and s.query.count(catchup.catchup_fetch.turn.ASSIGNEES) == 2,
        "legacy_query": catchup.catchup_fetch.LEGACY_QUERY.count(catchup.catchup_fetch.turn.LEGACY_ASSIGNEES) == 2
        and catchup.catchup_fetch.turn.KINDS_FIELD not in catchup.catchup_fetch.LEGACY_QUERY
        and catchup.catchup_fetch.turn.OPINIONS in catchup.catchup_fetch.LEGACY_QUERY,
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


def _formal_want_received_and_legacy(s):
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
        and s.query.count("requestedReviewer " + catchup.catchup_fetch.people.REVIEWER) == 2,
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


def _formal_want_window_cut(s):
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


def _formal_detail(s):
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


_FORMAL_STEPS = (_formal_requests_and_reviews, _formal_team_and_window, _formal_changes_and_owners,
                 _formal_third_party_and_received, _formal_legacy_and_query)
_FORMAL_WANT_PARTS = (_formal_want_requests, _formal_want_received_and_legacy, _formal_want_window_cut)


@case("formal-state")
def _formal_state():
    """依頼の一覧が空な自分の PR の分け方（rerequest・review_requested・assigned・unrequested）と、reviewDecision が null
    でも意見から導かないこと。再依頼の理由を人宛の依頼の記録の有無で言い分けること、Bot 宛と人宛が混ざった依頼の
    出来事。判定が頼る QUERY の選択と、依頼の出来事の窓が切れたか（件数と hasPreviousPage の両方）の申告と、その
    PR の分け方に添える読み違い（#1901）。"""
    s = SimpleNamespace()
    for step in _FORMAL_STEPS:
        step(s)
    want = {}
    for part in _FORMAL_WANT_PARTS:
        want.update(part(s))
    bad = [k for k, v in want.items() if not v]
    return "FORMAL_OK" if not bad else "FORMAL_NG " + ",".join(bad) + "\n" + "\n".join(_formal_detail(s))
