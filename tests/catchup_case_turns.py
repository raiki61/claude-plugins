"""catchup の試験の本体の部品: 誰のターンか（私の最後の発言・依頼・待ち・CI・保留・スレッドのターン・push・名指し・担当者）。"""
from catchup_case_fixtures import (
    case, check_run, checks, comment, commit, cross_ref, issue, ME, pr, render, review_requested, T1, T2, T3, T4, thread, verdict,
)
from gh_answers import bot, conn, user, requests
import catchup_events
import catchup_judge
import catchup_node
import catchup_page
from stance import stance


@case("mine")
def _mine() -> str:
    """自分が最後に発言していれば、そこが「私が最後にしたこと」になり、その後の依頼が別枠で出る。"""
    mine = "レビュー結果です。block が 1 件あります"
    out = render(pr(comments=conn([
        comment(T1, ME, mine),
        comment(T2, "other", "@me 直しました。再確認をお願いします"),
    ])))
    # run.sh は私の発言の本文を grep する。本文は「その後に起きたこと」などほかのセクションにも出うるので、
    # 「私が最後にしたこと」の見出しの下に無ければ本文を伏せて NG を返し、grep を赤にする
    _, _, rest = out.partition("## 自分が最後にしたこと\n")
    section = rest.split("\n## ", 1)[0]
    if mine not in section:
        return "MINE_NG 「自分が最後にしたこと」に自分の発言が無い\n" + out.replace(mine, "（自分の発言の本文。伏せた）")
    return out


@case("ask-before-handover")
def _ask_before_handover() -> str:
    """依頼の本文が「渡された時点」より前でも拾う（基準で切ると丸ごと消えた）。"""
    return render(pr(
        comments=conn([comment(T1, "other", "@me 人にしか判断できない 3 点を見てください")]),
        requestEvents=conn([review_requested(T2, "other", ME)]),
        reviewRequests=requests(user(ME)),
    ))


@case("ask-prefers-text")
def _ask_prefers_text() -> str:
    """本文の依頼を、中身の無いレビュー依頼ボタンより優先する。"""
    return render(pr(
        comments=conn([comment(T1, "other", "@me この一文だけ見てください")]),
        requestEvents=conn([review_requested(T2, "other", ME)]),
    ))


@case("waiting")
def _waiting() -> str:
    """依頼も担当も無ければ「私の番」ではない。誰待ちかを出す。"""
    return render(pr(reviewRequests=requests(user("someone"))))


@case("ci-unknown-conclusion")
def _ci_unknown() -> str:
    """知らない conclusion は赤に倒す。作者が自分なら「私の番」の理由になる。"""
    return render(pr(author=user(ME), head=checks(
        check_run("lint", "SUCCESS"), check_run("deploy", "ACTION_REQUIRED"))))


@case("ci-red-url")
def _ci_red_url() -> str:
    """赤いチェックには行き先の URL を添える。理由への道が無いと読む人が探しに行く。"""
    return render(pr(author=user(ME), head=checks(
        check_run("lint", "FAILURE", url="https://example.invalid/runs/1"))))


@case("ci-running")
def _ci_running() -> str:
    """走っている最中は赤でも緑でもない。"""
    return render(pr(head=checks(check_run("build", None, status="IN_PROGRESS"))))


@case("pending-review")
def _pending() -> str:
    """未送信のレビューは相手に届いていない。時系列に混ぜず、自分の宿題として出す。"""
    return render(pr(reviews=conn([
        {"submittedAt": None, "state": "PENDING", "body": "書きかけの本文",
         "author": user(ME)}])))


@case("thread-turn")
def _thread_turn() -> str:
    """自分が入っている未解決スレッドに相手が返していれば、それが依頼にあたる。"""
    return render(pr(reviewThreads=conn([thread(
        "app/main.py", False,
        comment(T1, ME, "ここは握り潰しになっていませんか"),
        comment(T2, "other", "意図的です。理由は次のとおりで…"))])))


@case("thread-turn-rules")
def _thread_turn_rules() -> str:
    """スレッドの「私が返すターン」は、1 行目の理由（threads_awaiting）・依頼（find_ask）・指摘の材料（unresolved_threads）で
    同じ式。bot の発言は数えない（私の返事の後に bot が「Thanks!」と書いても相手のターン）。人の PR で私の入っていない
    他の人同士のスレッドは私のターンでない。自分の PR の新しい指摘は私のターン。待つスレッドが 2 つなら新しい返事の方を依頼にする。"""
    robot = comment(T3, "coderabbitai", "Thanks!")
    robot["author"] = bot("coderabbitai")
    after_bot = pr(reviewThreads=conn([thread("app/a.py", False, comment(T1, "rev", "nit"), comment(T2, ME, "fixed"), robot)]))
    others = pr(reviewThreads=conn([thread("app/b.py", False, comment(T1, "bob", "なぜ？"), comment(T2, "alice", "理由は…"))]))
    own_new = pr(author=user(ME), reviewThreads=conn([thread("app/c.py", False, comment(T1, "rev", "ここ直して"))]))
    two = pr(reviewThreads=conn([
        thread("app/old.py", False, comment(T1, ME, "q1"), comment(T2, "other", "古い返事")),
        thread("app/new.py", False, comment(T1, ME, "q2"), comment(T4, "other", "新しい返事"))]))

    def turns(node: catchup_node.PullRequest) -> list[bool]:
        return [th.my_turn for th in catchup_judge.unresolved_threads(node, ME)]
    ev, _, _ = catchup_events.collect_events(two, ME)
    ask = catchup_judge.find_ask(ev, two, ME, None, False)
    want = {
        "bot_last_not_mine": not catchup_judge.threads_awaiting(after_bot, ME) and turns(after_bot) == [False],
        "others_thread_not_mine": turns(others) == [False],
        "own_new_thread_mine": turns(own_new) == [True],
        "newest_ask": ask is not None and ask.said.text == "新しい返事",
    }
    return verdict("THREAD_RULES", want, str(want) + str(ask))


@case("no-checks")
def _no_checks() -> str:
    """チェックが 1 本も無い状態を「全 pass」と言わない。まだ何もしていない件はそう言う。"""
    return render(pr())


@case("cap")
def _cap() -> str:
    """取得上限に当たったら黙って切らず、何を見落としうるかまで申告する。"""
    return render(pr(comments=conn([comment(T1, "other", "本文")], total=140)))


@case("cap-checks")
def _cap_checks() -> str:
    """CI のチェックが取得の上限（100 件）を超えていれば、緑の 100 件だけで「全 pass」と言い切らず、残りを見ていないと
    申告する。前は totalCount を取っていて比べず、101 件目以降の赤を黙って落とした。"""
    head = checks(*[check_run(f"job{i}", "SUCCESS") for i in range(100)], total=120)
    out = render(pr(head=head))
    node = pr(head=head)
    status = {s["key"]: s for s in catchup_page.page_status(node, ME, [], 0, 100)}
    want = {"cap_line": "CI のチェックの残り 20 件（120 件中、100 件だけ取った）" in out,
            # いまの状態の CI の行も、取った分だけで「全 pass」と言い切らない。HTML の札は緑にしない
            "ci_line": "CI: 取った 100 件は全 pass（残り 20 件は見ていない）" in out,
            "badge_not_ok": status["ci"]["tone"] == "warn"}
    return verdict("CAP_CHECKS", want, out)


@case("quote-only")
def _quote_only() -> str:
    """引用だけの返信を自分の発言として扱わない（抜粋から引用行を落とす）。"""
    return render(pr(comments=conn([comment(T1, ME, "> 引用しかない本文")])))


_UNLINKED_PUSH = pr(
    author=user(ME),
    comments=conn([comment(T1, ME, "対応しました")]),
    allCommits=conn([commit(T2, "abc123456", "指摘を直した",
                            name="me-git", email="me@example.invalid")]),
)


@case("push-alias")
def _push_alias() -> str:
    """login に結び付いていない commit でも、ローカルの git config の user.email と一致すれば自分の push。"""
    return render(_UNLINKED_PUSH, my_email=catchup_node.Email("me@example.invalid"))


@case("push-stranger")
def _push_stranger() -> str:
    """メールが一致しなければ結び付いていない commit は名前のまま他人として出し、末尾で申告する。
    名前が一致しても照合しない（同名の他人の push を私にしてしまう）。"""
    return render(_UNLINKED_PUSH, my_email=catchup_node.Email("someone-else@example.invalid"))


@case("ask-on-my-item-empty")
def _ask_on_my_item_empty() -> str:
    """自分の件でも、本文なしの承認と解決済みスレッドの発言は「求められていること」に拾わない。"""
    return render(pr(
        author=user(ME),
        comments=conn([comment(T1, ME, "対応しました")]),
        reviews=conn([{"submittedAt": T2, "state": "APPROVED", "body": "", "author": user("other")}]),
        reviewThreads=conn([thread("app/main.py", True,
                                   comment(T1, "other", "ここ直して"),
                                   comment(T3, "other", "直りましたね"))]),
        reviewRequests=requests(user("someone")),
    ))


@case("own-pr-unrequested")
def _own_pr_unrequested() -> str:
    """自分の PR でレビュー依頼が誰にも出ていなければ、渡すのは私（待ちに落とさない）。"""
    return render(pr(author=user(ME)))


@case("mentioned-outsider")
def _mentioned_outsider() -> str:
    """作者でもレビュアーでも担当でもなく、発言もしていない人が名指しで呼ばれた件。立場は「未参加」。"""
    return render(pr(comments=conn([comment(T1, "other", "@me ここだけ見てほしい")])))


@case("push-not-cutoff")
def _push_not_cutoff() -> str:
    """push は返事ではない。最後の痕跡が push でも、依頼は最後の発言より後から探す。"""
    return render(pr(
        comments=conn([comment(T1, ME, "レビュー結果です"),
                       comment(T2, "other", "@me 再確認をお願いします")]),
        allCommits=conn([commit(T3, "def123456", "直した", login=ME)]),
    ))


@case("ask-on-my-item")
def _ask_on_my_item() -> str:
    """自分の件では、名指しの無い発言も最後の 1 件を拾い、名指しが無いことを断る。"""
    return render(pr(
        author=user(ME),
        comments=conn([comment(T1, ME, "対応しました"),
                       comment(T2, "other", "main を取り込むと lint が赤になります。合わせてください")]),
    ))


@case("refs-not-events")
def _refs_not_events() -> str:
    """参照（他の PR がこの番号を書いた）は出来事に数えず、つながっている先にだけ置く。"""
    return render(pr(
        comments=conn([comment(T1, ME, "レビュー結果です")]),
        timelineItems=conn([cross_ref(T2, 99, "別の PR")]),
    ))


@case("assignee-own-pr")
def _assignee_own_pr() -> str:
    """自分の PR で assignee にもなっているのは普通の運用で、それだけでは「私の番」にならない
    （レビュー依頼を出していれば相手待ち）。"""
    return render(pr(author=user(ME), assignees=conn([user(ME)]),
                     reviewRequests=requests(user("someone"))))


@case("issue-assignee")
def _issue_assignee() -> str:
    """issue では担当がターンの根拠。立場も「担当」。"""
    return render(issue(assignees=conn([user(ME)])))


@case("issue-not-seen")
def _issue_not_seen() -> str:
    """issue の「見ていないもの」に diff を書かない。本文は末尾の材料に出るので、上限で切れた分だけ申告する。"""
    tail = render(issue(assignees=conn([user(ME)]))).split("見ていないもの:")[1]
    long = render(issue(body="\n".join(f"行 {i}" for i in range(1, 100))))
    want = {
        "no_diff": "diff" not in tail and "gh pr" not in tail,
        "no_body_line": "本文" not in tail,
        "cut": "本文の残り 39 行（--full か gh issue view で見る）" in long,
    }
    return verdict("ISSUE_UNSEEN", want, tail)


@case("stance")
def _stance() -> str:
    """立場の判定。レビューを送った後は GitHub が依頼から外すので、送ったレビューも数える。「どちらでもない」とは言わない。"""
    got = [stance("me", "me"), stance("me", "me", is_pr=False), stance("me", "x", requested=["me"]), stance("me", "x", reviewed=True),
           stance("me", "x", assignees=["me"]), stance("me", "x", spoke=True), stance("me", "x")]
    want = ["実装者（作者）", "起票者", "レビュアー", "レビュアー", "担当", "参加者", "未参加"]
    return "STANCE_OK" if got == want else f"STANCE_NG {got}"
