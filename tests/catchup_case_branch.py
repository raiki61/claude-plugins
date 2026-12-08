"""catchup の試験の本体の部品: ブランチ・CI・積んだ PR・提案と、PR の形式の状態（_formal_state）。"""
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
    """issue の移る先（純関数）。名前に番号を持つ手元のブランチが 1 本のときだけ。0 本・2 本以上は理由に候補名。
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
                "いないか、承認の規則がない base。後者では承認しても付かない）・作者 私" in many,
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
        "line": "  依頼先の候補（GitHub の提案。決めるのは私）: enj（この PR に発言あり）、"
                "pmengelbert（変更 file の commit 者）、both（発言あり・commit 者）、plain" in out,
        "reason": "レビュー依頼が誰にも出ていない（依頼先を決めるのは私）" in out,
        "empty": "  依頼先の候補（GitHub の提案）: なし" in empty,
        # 依頼あり・下書き・要修正・承認済み・他人の PR・依頼後のレビュー・作者以外だけの担当では、理由の行も候補の行も出ない
        "hidden": all("依頼先の候補" not in h and "依頼先を決めるのは私" not in h for h in hidden),
        "received": "  依頼先の候補（GitHub の提案。決めるのは私）: enj" in received,
    }
    return verdict("SUGGESTED", want, out)


@case("formal-state")
def _formal_state():
    """依頼の一覧が空な自分の PR の分け方（rerequest・review_requested・assigned・unrequested）と、reviewDecision が null
    でも意見から導かないこと。再依頼の理由を人宛の依頼の記録の有無で言い分けること、Bot 宛と人宛が混ざった依頼の
    出来事。判定が頼る QUERY の選択と、依頼の出来事の窓が切れたか（件数と hasPreviousPage の両方）の申告と、その
    PR の分け方に添える読み違い（#1901）。"""
    def mine(**over):
        return render(pr(**{"author": user(ME), **over}))

    def events(nodes, prev):
        # prev が None なら pageInfo を持たない材料（無ければ件数だけで切れたと見る）
        return dict(conn(nodes), **({} if prev is None else {"pageInfo": {"hasPreviousPage": prev}}))

    reason = "レビュー依頼が誰にも出ていない（依頼先を決めるのは私）"
    rereq = "作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は私）"
    norec = "作者以外の人のレビューが付いた。人宛のレビュー依頼を出した記録はない（依頼先を決めるか指摘対応は私）"
    merge = "承認済みで依頼も残っていない（マージは私）"
    person_ev = review_requested(T1, ME, "rev")
    asked = conn([person_ev])
    rev = conn([review(T1, "rev")])
    team = {"__typename": "Team", "combinedSlug": "o/core"}
    bot_req = conn([{"requestedReviewer": BOT_REVIEWER}])
    bot_ev = dict(review_requested(T2, ME, "x"), requestedReviewer=BOT_REVIEWER)
    bot_event = conn([bot_ev])
    # 実物の形は 依頼 → レビュー → 依頼が外れる。古いレビューの窓（reviews）が空でも人ごとの最新から読む
    reviewed = [mine(latestReviews=rev, requestEvents=asked),
                mine(latestReviews=rev, requestEvents=asked, reviewDecision=None)]
    # 人宛の依頼の出来事が無いので、再依頼のターンでも候補は出る
    passerby = [mine(latestReviews=rev), mine(latestReviews=rev, reviewDecision=None),
                mine(latestReviews=rev, requestEvents=bot_event)]
    team_event = mine(requestEvents=conn([dict(review_requested(T1, ME, "x"), requestedReviewer=team)]),
                      assignees=conn([user("rev")]))
    # 担当に渡した PR は、渡す前のレビューや依頼の記録があっても、依頼先を決めるのは担当（/whose-turn と同じ。
    # 受けた担当のレビューは数えない）
    handed_before = [mine(latestReviews=rev, requestEvents=asked, assignees=conn([user("rev")])),
                     mine(latestReviews=rev, assignees=conn([user("rev")])),
                     mine(requestEvents=asked, assignees=conn([user("rev")])),
                     mine(latestReviews=conn([review(T1, "carol")]), assignees=conn([user("rev")])),
                     team_event]
    bot_event_only = mine(requestEvents=bot_event)
    # 依頼先が削除済みのアカウントだと requestedReviewer は null で返る
    null_reviewer = mine(reviewRequests=conn([{"requestedReviewer": None}]),
                         requestEvents=conn([dict(review_requested(T1, ME, "x"), requestedReviewer=None)]))
    kept = [mine(requestEvents=asked),
            mine(latestReviews=conn([review(T1, ME)])),
            mine(latestReviews=conn([review(T1, "copilot", bot=True)])),
            mine(reviewRequests=bot_req),
            bot_event_only,
            null_reviewer,
            mine(assignees=conn([user(ME), user("rev")]))]
    assigned = [mine(assignees=conn([user("rev")])),
                mine(assignees=conn([user("rev")]), reviewRequests=bot_req),
                mine(assignees=conn([user("rev")]), requestEvents=bot_event)]
    team_req = mine(reviewRequests=conn([{"requestedReviewer": team}]))
    # 担当に渡しても、私が入ったスレッドで相手が返していれば、返すターンは私に残る
    thread_turn = mine(assignees=conn([user("rev")]), reviewThreads=conn([thread(
        "a.py", False, comment(T1, ME, "ここはどうしますか"), comment(T2, "rev", "直します"))]))
    # 承認の規則が無い base では承認しても null のまま。/whose-turn と同じく REVIEW_REQUIRED と同じに扱う
    approved_on_null = mine(reviewDecision=None, latestReviews=conn([review(T1, "rev", "APPROVED")]),
                            requestEvents=asked)
    bot_left = mine(reviewDecision="APPROVED", reviewRequests=bot_req)
    # 人宛の依頼が Bot 宛の前でも後でも、依頼したと読む
    orders = ([person_ev, bot_ev], [bot_ev, person_ev])
    mixed_reviewed = [mine(latestReviews=rev, requestEvents=conn(o)) for o in orders]
    mixed_assigned = [mine(assignees=conn([user("rev")]), requestEvents=conn(o)) for o in orders]
    window = catchup.catchup_judge.REQUEST_WINDOW
    bots = [bot_ev] * window
    full_window = mine(requestEvents=conn([person_ev] * window))
    cut = [mine(requestEvents=events(bots, True)), mine(requestEvents=events(bots, None))]
    not_cut = [mine(requestEvents=events(bots, False)), mine(requestEvents=events(bots[1:], True))]
    cut_rereq = mine(latestReviews=rev, requestEvents=events(bots, True))
    cut_assigned = mine(assignees=conn([user("rev")]), requestEvents=events(bots, True))
    cut_asked = mine(latestReviews=rev, requestEvents=events([person_ev] + bots[1:], True))
    cut_others = render(pr(latestReviews=rev, requestEvents=events(bots, True)))
    cap_line = f"  - レビュー依頼の出来事の古い方（新しい {window} 件で窓が埋まり、それより前が有りうる。"
    note = "前に人へ依頼していれば"
    cand = "  依頼先の候補（GitHub の提案"
    fix = "要修正が付いている（指摘対応は私）"

    # 変更要求の全員に人として依頼し直していれば、ターンはレビュアー（#1843）
    def changes(asked, *by):
        return mine(reviewDecision="CHANGES_REQUESTED",
                    latestOpinionatedReviews=conn([review(T1, b, "CHANGES_REQUESTED") for b in by]),
                    reviewRequests=conn([{"requestedReviewer": user(a)} for a in asked]))
    rerequested = changes(["rev"], "rev")
    partly = [changes(["rev"], "rev", "rev2"), changes([], "rev"),
              mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=conn([{"requestedReviewer": team}]),
                   latestOpinionatedReviews=conn([review(T1, "rev", "CHANGES_REQUESTED")])),
              mine(reviewDecision="CHANGES_REQUESTED", reviewRequests=conn([{"requestedReviewer": user("rev")}]),
                   latestOpinionatedReviews=conn([review(T1, "rev", "CHANGES_REQUESTED")], total=31))]
    # 持ち主は /whose-turn と同じ turn.owners。持ち主しか外せないターンは渡した担当の人へ
    red = checks(check_run("lint", "FAILURE"))
    copilot = user("copilot-swe-agent", bot=True)
    not_people = [mine(assignees=conn([copilot])),
                  mine(assignees=conn([{"__typename": "Mannequin", "login": "old-user"}]))]
    handed_red = mine(assignees=conn([user("rev"), copilot]), head=red)
    received_red = render(pr(author=user("alice"), assignees=conn([user(ME)]), head=red))
    third = render(pr(author=user("alice"), assignees=conn([user("rev")])))
    before = [dict(requestEvents=conn([review_requested(T1, "alice", "carol")])),
              dict(latestReviews=conn([review(T1, "carol")]))]
    third_before = [render(pr(author=user("alice"), assignees=conn([user("rev")]), **kw)) for kw in before]
    third_before_red = render(pr(author=user("alice"), assignees=conn([user("rev")]), head=red, **before[0]))
    third_deleted_before = render(pr(author=None, assignees=conn([user("rev")]), **before[1]))
    # 依頼の記録がある渡した PR も、依頼先を決めるのと CI 赤は担当の人が持つ
    before_red = mine(requestEvents=asked, assignees=conn([user("rev")]), head=red)

    def received(**over):
        return render(pr(**{"author": user("alice"), "assignees": conn([user(ME)]), **over}))
    received_asking = received(reviewRequests=conn([{"requestedReviewer": user("carol")}]))
    received_unasked = received()
    cut_received = received(requestEvents=events(bots, True))
    # 受けた担当の私のレビューは数えない。渡す前の依頼は、外れたままなら依頼先を決め直すのは私
    received_before = [received(latestReviews=conn([review(T1, ME)])),
                       received(requestEvents=conn([review_requested(T1, "alice", "carol")]))]
    # タスク e199f8 の例: 作者 alice・担当の私・依頼は無し・carol のコメントのレビューが 1 件
    received_reviewed = received(latestReviews=conn([review(T1, "carol")]))
    received_draft_conflict = received(isDraft=True, mergeable="CONFLICTING")
    handed_draft_conflict = mine(assignees=conn([user("rev")]), isDraft=True, mergeable="CONFLICTING")
    received_changes = received(reviewDecision="CHANGES_REQUESTED",
                                latestOpinionatedReviews=conn([review(T1, "carol", "CHANGES_REQUESTED")]))
    received_merge = received(reviewDecision="APPROVED")
    two = conn([user("bob"), user("carol")])
    two_assignees = [render(pr(author=user("alice"), assignees=two)),
                     render(pr(author=user("alice"), assignees=two, head=red))]
    two_with_me = [render(pr(author=user("alice"), assignees=conn([user(ME), user("carol")]))),
                   render(pr(author=user("alice"), assignees=conn([user("carol"), user(ME)]), head=red))]
    deleted_author = [render(pr(author=None)), render(pr(author=None, isDraft=True)),
                      render(pr(author=None, head=red))]
    deleted_handed = render(pr(author=None, assignees=conn([user(ME)]),
                               latestReviews=conn([dict(review(T1, "x"), author=None)])))
    deleted_reviewed = render(pr(author=None, assignees=conn([user(ME)]), latestReviews=conn([review(T1, "carol")])))
    co_assignee = render(pr(author=user("alice"), assignees=conn([user("alice"), user(ME)])))
    # issue は担当がいれば担当を待つ（タスク e07d56）。Bot だけが担当なら起票者、担当も起票者も私でなければ起票者
    issue_waits = [render(issue(author=user("alice"), assignees=conn([user("bob")]))),
                   render(issue(author=user(ME), assignees=conn([user("bob")]))),
                   render(issue(author=user("alice"), assignees=conn([user("copilot", bot=True)]))),
                   render(issue(author=user("alice"))),
                   render(issue(author=user(ME)))]

    def legacy(node):
        # assignedActors の無い GitHub で取り直した形。assignee は login しか持たない
        return render(dict(node, assigneeKindsUnknown=True))
    legacy_handed = legacy(pr(author=user(ME), assignees=conn([{"login": "copilot"}])))
    legacy_red = legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), head=red))
    legacy_issue = legacy(issue(assignees=conn([{"login": ME}])))
    legacy_third = legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}])))
    legacy_third_red = legacy(pr(author=user("alice"), assignees=conn([{"login": "bob"}]), head=red))
    legacy_unassigned = [legacy(pr(author=user(ME))), legacy(pr(author=user(ME), assignees=conn([{"login": ME}])))]
    legacy_cut = legacy(pr(author=user(ME), assignees=conn([{"login": "rev"}]), requestEvents=events(bots, True)))
    kinds_line = "  - assignee が人か Bot か（この GitHub は assignedActors を返さない。"
    opinions_line = "  - 人ごとの意見の残り 30 件（31 件中、1 件だけ取った）。変更要求の全員に依頼し直したかを見ずに"
    query = catchup.catchup_fetch.QUERY
    want = {
        "rereq": all(rereq in h and "● 自分の番" in h and reason not in h and norec not in h
                     and "依頼先の候補" not in h for h in reviewed),
        "passerby": all(norec in h and rereq not in h and reason not in h and "依頼先の候補" in h
                        for h in passerby),
        "mixed_events": all(rereq in h and norec not in h and "依頼先の候補" not in h for h in mixed_reviewed)
        and all("○ 待ち — 担当 rev 待ち" in h and "依頼先の候補" not in h for h in mixed_assigned),
        "null_is_rereq": rereq in approved_on_null and merge not in approved_on_null
        and "要修正が付いている（指摘対応は私）" not in approved_on_null
        and "  承認: 承認・要修正の判定なし" in approved_on_null,
        "bot_left_merge": merge in bot_left,
        # 材料は手組みなので、判定が読むフィールドを QUERY が取っているかは字面で確かめる
        "query_fields": all(f in query for f in (
            "reviewRequests(first:20){nodes{requestedReviewer " + catchup.catchup_fetch.people.REVIEWER,
            f"requestEvents: timelineItems(last:{window}, itemTypes:[REVIEW_REQUESTED_EVENT]){{\n"
            "          pageInfo{hasPreviousPage} nodes{__typename",
            "requestedReviewer " + catchup.catchup_fetch.people.REVIEWER + "}}}",
            "latestReviews(first:100){nodes{author{__typename login}}}", catchup.catchup_fetch.turn.OPINIONS))
        and query.count(catchup.catchup_fetch.turn.ASSIGNEES) == 2,
        "legacy_query": catchup.catchup_fetch.LEGACY_QUERY.count(catchup.catchup_fetch.turn.LEGACY_ASSIGNEES) == 2
        and catchup.catchup_fetch.turn.KINDS_FIELD not in catchup.catchup_fetch.LEGACY_QUERY
        and catchup.catchup_fetch.turn.OPINIONS in catchup.catchup_fetch.LEGACY_QUERY,
        "rerequested": fix not in rerequested and "○ 待ち — レビュー待ち: rev" in rerequested
        and all(fix in h for h in partly) and opinions_line in partly[-1]
        and all("人ごとの意見の残り" not in h for h in partly[:-1] + [rerequested]),
        "not_people": all(reason in h and cand in h and "○ 待ち" not in h for h in not_people),
        "handed_red": "○ 待ち — 担当 rev 待ち" in handed_red and "CI 赤は" not in handed_red,
        "received_red": "CI 赤は担当（私）しか外せない" in received_red and "私が担当（assignee）" not in received_red,
        "received_asking": "○ 待ち — レビュー待ち: carol" in received_asking
        and "私が担当（assignee）" not in received_asking,
        "received_unasked": f"● 自分の番 — {reason}" in received_unasked and cand in received_unasked
        and "私が担当（assignee）" not in received_unasked,
        "received_before": all(f"● 自分の番 — {reason}" in h and cand in h and "私が担当（assignee）" not in h
                               for h in received_before)
        and f"● 自分の番 — {norec}" in received_reviewed and cand in received_reviewed,
        "handed_before": all("○ 待ち — 担当 rev 待ち" in h and "● 自分の番" not in h and cand not in h
                             for h in handed_before),
        "received_draft_conflict": all(r in received_draft_conflict
                                       for r in ("● 自分の番", "下書きのまま（渡すのは私）", "衝突の解消は担当（私）"))
        and "○ 待ち — 担当 rev 待ち" in handed_draft_conflict
        and all(r not in handed_draft_conflict for r in ("下書きのまま（渡すのは私）", "衝突の解消は")),
        "received_changes": f"● 自分の番 — {fix}" in received_changes,
        "received_merge": f"● 自分の番 — {merge}" in received_merge,
        "two_assignees": all("○ 待ち — 担当 bob, carol 待ち" in h for h in two_assignees)
        and f"● 自分の番 — {reason}" in two_with_me[0] and cand in two_with_me[0]
        and "CI 赤は担当（私）しか外せない" in two_with_me[1],
        "deleted_author": all("○ 待ち — 作者 （不明） 待ち" in h for h in deleted_author)
        and f"● 自分の番 — {reason}" in deleted_handed and f"● 自分の番 — {norec}" in deleted_reviewed,
        "co_assignee": "● 自分の番 — 私が担当（assignee）" in co_assignee,
        "issue_waits": "○ 待ち — 担当 bob 待ち" in issue_waits[0] and "○ 待ち — 担当 bob 待ち" in issue_waits[1]
        and "○ 待ち — 起票者 alice 待ち" in issue_waits[2] and "○ 待ち — 起票者 alice 待ち" in issue_waits[3]
        and "○ 待ち — 待っている相手は記録にない" in issue_waits[4],
        "third_party": "○ 待ち — 担当 rev 待ち" in third and "○ 待ち — 作者 other 待ち" in render(pr()),
        "third_before": all("○ 待ち — 担当 rev 待ち" in h for h in third_before + [third_before_red, third_deleted_before]),
        "before_red": "○ 待ち — 担当 rev 待ち" in before_red and all(
            r not in before_red for r in (reason, cand, "CI 赤は")),
        "legacy": "○ 待ち — 担当 copilot 待ち" in legacy_handed and cand not in legacy_handed
        and "CI 赤は作者（私）しか外せない" in legacy_red
        and "○ 待ち — 担当 bob 待ち" in legacy_third and "○ 待ち — 作者 alice 待ち" in legacy_third_red
        and all(kinds_line in h for h in (legacy_handed, legacy_red, legacy_third))
        and all(kinds_line not in h for h in [legacy_issue, handed_red] + legacy_unassigned),
        "query_one_type": query.count("REVIEW_REQUESTED_EVENT") == 1
        and query.count("requestedReviewer " + catchup.catchup_fetch.people.REVIEWER) == 2,
        "kept": all(reason in h and "依頼先の候補" in h and rereq not in h for h in kept),
        "assigned": all("○ 待ち — 担当 rev 待ち" in h and "依頼先の候補" not in h for h in assigned),
        "team_requested": "○ 待ち — レビュー待ち: o/core" in team_req and reason not in team_req,
        "team_event_text": "→ o/core" in team_event and "（依頼に数えない）" not in team_event,
        "bot_event_text": "→ Bot（依頼に数えない）" in bot_event_only and "（不明）" not in bot_event_only,
        "null_reviewer": "レビュー待ち" not in null_reviewer,
        "request_cap": cap_line in full_window and all(cap_line not in h for h in reviewed + kept),
        # 窓いっぱいでも前が無いと GitHub が言えば出さない。pageInfo が無ければ件数だけで出す
        "window_cut": all(cap_line in h and note not in h for h in cut)
        and all(cap_line not in h for h in not_cut),
        "cap_note": cap_line in cut_rereq and f"{note}再依頼のターンで、出している依頼先の候補は要らない" in cut_rereq
        and norec in cut_rereq and "依頼先の候補" in cut_rereq
        and cap_line in legacy_cut and f"{note}、担当に渡したと分けたのは誤り" in legacy_cut
        and cand in cut_received
        and all(cap_line in h and note not in h for h in (cut_assigned, cut_received))
        and all(cap_line in h and note not in h for h in (cut_asked, cut_others, full_window))
        and rereq in cut_asked,
        "thread_turn": "未解決スレッド 1 件で相手が返している（私が返すターン）" in thread_turn,
    }
    bad = [k for k, v in want.items() if not v]
    return "FORMAL_OK" if not bad else "FORMAL_NG " + ",".join(bad) + "\n" + "\n".join(
        reviewed + passerby + kept + assigned + mixed_reviewed + mixed_assigned + cut + not_cut
        + [team_req, thread_turn, approved_on_null, bot_left, full_window, cut_rereq, cut_assigned, cut_asked,
           cut_others, rerequested] + partly + not_people
        + [handed_red, received_red, third] + third_before + [third_before_red, third_deleted_before]
        + [before_red, received_asking, received_unasked, cut_received, received_reviewed, legacy_cut]
        + received_before + handed_before
        + [received_draft_conflict, handed_draft_conflict, received_changes, received_merge]
        + two_assignees + two_with_me + deleted_author + [deleted_handed, deleted_reviewed, co_assignee] + issue_waits
        + [legacy_handed, legacy_red, legacy_issue, legacy_third, legacy_third_red] + legacy_unassigned)
