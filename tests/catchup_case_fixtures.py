"""catchup の試験の本体（tests/catchup-case.py）の部品: 試す catchup.py の読み込みと、GitHub の答えの形の材料を作る関数、
ケースの表 CASES と、ケースを表に載せる case・結果の 1 行を作る verdict。"""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "catchup", ROOT / "attention" / "scripts" / "catchup.py")
catchup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catchup)

ME = "me"
T1, T2, T3, T4 = (f"2026-09-01T0{n}:00:00Z" for n in (1, 2, 3, 4))


def user(login, bot=False):
    return {"__typename": "Bot" if bot else "User", "login": login}


def comment(t, login, body):
    return {"createdAt": t, "body": body, "author": user(login)}


def conn(nodes, total=None):
    return {"totalCount": len(nodes) if total is None else total, "nodes": nodes}


def pr(**over):
    node = {
        "__typename": "PullRequest",
        "number": 1, "title": "テスト用の PR", "url": "https://example.invalid/pull/1",
        "state": "OPEN", "isDraft": False, "createdAt": "2026-09-01T00:00:00Z",
        "body": "", "additions": 10, "deletions": 2, "changedFiles": 3,
        "mergeable": "MERGEABLE", "reviewDecision": "REVIEW_REQUIRED",
        "author": user("other"),
        "baseRepository": {"defaultBranchRef": {"name": "main"}},
        "baseRefName": "main", "isCrossRepository": False, "baseRef": None,
        "suggestedReviewers": [],
        "assignees": conn([]),
        "reviewRequests": conn([]),
        "closingIssuesReferences": conn([]),
        "comments": conn([]),
        "reviews": conn([]),
        "latestReviews": conn([]),
        "latestOpinionatedReviews": conn([]),
        "reviewThreads": conn([]),
        "allCommits": conn([]),
        "head": {"nodes": []},
        "requestEvents": conn([]),
        "timelineItems": conn([]),
    }
    node.update(over)
    return node


def issue(**over):
    node = {
        "__typename": "Issue",
        "number": 2, "title": "テスト用の issue", "url": "https://example.invalid/issues/2",
        "state": "OPEN", "createdAt": "2026-09-01T00:00:00Z", "body": "",
        "author": user("other"),
        "assignees": conn([]),
        "labels": conn([]),
        "comments": conn([]),
        "timelineItems": conn([]),
    }
    node.update(over)
    return node


def checks(*contexts):
    return {"nodes": [{"commit": {"statusCheckRollup": {
        "contexts": conn(list(contexts))}}}]}


def check_run(name, conclusion, status="COMPLETED", url=""):
    return {"__typename": "CheckRun", "name": name,
            "conclusion": conclusion, "status": status, "detailsUrl": url}


def thread(path, resolved, *comments):
    return {"isResolved": resolved, "path": path, "line": 10,
            "comments": conn(list(comments))}


def review_requested(t, actor, to):
    return {"__typename": "ReviewRequestedEvent", "createdAt": t,
            "actor": {"login": actor},
            "requestedReviewer": {"__typename": "User", "login": to}}


# QUERY の requestedReviewer は User の login と Team の combinedSlug しか取らない（people.REVIEWER）ので、Bot 宛は login を持たない
BOT_REVIEWER = {"__typename": "Bot"}


def review(t, login, state="COMMENTED", bot=False):
    return {"submittedAt": None if state == "PENDING" else t, "state": state, "body": "見ました",
            "author": user(login, bot), "commit": {"oid": "abc1234"}}


def cross_ref(t, number, title):
    return {"__typename": "CrossReferencedEvent", "createdAt": t,
            "source": {"__typename": "PullRequest", "number": number,
                       "title": title, "state": "OPEN", "url": ""}}


def commit(t, oid, msg, login=None, name="", email="", parents=1):
    # GitHub に結び付いていないメールで commit すると user が null になり、名前とメールだけ残る。
    # parents が 2 以上なら取り込み（merge）
    return {"commit": {"oid": oid, "committedDate": t, "messageHeadline": msg,
                       "additions": 1, "deletions": 0, "parents": {"totalCount": parents},
                       "author": {"user": {"login": login} if login else None,
                                  "name": name, "email": email}}}


def render(node, full=False, my_email="", tails=False, stacked=(), since=None):
    """tails=True なら main() と同じ経路（焦点なし）で末尾の材料の有無を決めて渡す。既定の False は
    材料を 1 つも付けない呼び方で、焦点で外したときの文言を見る。stacked / since は main() が取る材料を
    そのまま渡す口。"""
    ev, refs, unlinked = catchup.catchup_events.collect_events(node, ME, my_email)
    anchor, kind = catchup.catchup_events.find_anchor(ev, node, ME)
    flags = {}
    if tails:
        is_pr = node["__typename"] == "PullRequest"
        m, t, c = catchup.pick_tails(is_pr, set(), bool(catchup.catchup_judge.unresolved_threads(node, ME)),
                                     bool(catchup.catchup_judge.check_state(node)[0]) if is_pr else False)
        flags = {"with_map": m, "with_threads": t, "with_ci": c}
    return catchup.catchup_text.render(node, ME, ev, refs, unlinked, anchor, kind, full, 12,
                          catchup.collect_caps(node), stacked=stacked, since=since, **flags)


def base_pr(number, cross, author="hanako", state="OPEN", decision="REVIEW_REQUIRED"):
    return {"number": number, "title": "下の PR", "state": state, "reviewDecision": decision,
            "isCrossRepository": cross, "author": user(author)}


def assoc(*prs, total=None):
    """baseRef.associatedPullRequests。GraphQL は古い順で、新しい 5 件を取る（last:5）。"""
    return {"name": "feat/x", "associatedPullRequests": conn(list(prs), total=total)}


def anchored(node, get_git=lambda base, head: None, get_gh=lambda sha: None):
    """私の痕跡（find_anchor の mine）を基準に collect_since を回す。経路は差し替え可能。"""
    ev, _, _ = catchup.catchup_events.collect_events(node, ME, "")
    anchor, kind = catchup.catchup_events.find_anchor(ev, node, ME)
    assert kind == "mine", kind
    return catchup.catchup_since.collect_since(node, anchor, get_git, get_gh)


CASES = {}


def verdict(tag, want, detail):
    """want の値がどれも真なら「<tag>_OK」、偽が在れば「<tag>_NG <偽の名前,…>」の行に detail を続ける。"""
    bad = [k for k, v in want.items() if not v]
    return tag + "_OK" if not bad else tag + "_NG " + ",".join(bad) + "\n" + detail


def case(name):
    def deco(fn):
        CASES[name] = fn
        return fn
    return deco
