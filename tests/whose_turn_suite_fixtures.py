"""whose-turn の試験（tests/whose-turn-suite.py）の部品: 試す whose-turn.py の読み込みと、GitHub の答えの形の材料を作る関数。
期待値は UTC の文字列で書いてあるので、読み込むときに whose-turn の時刻の表示を UTC に固定する。"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import pathlib

from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "whose-turn", ROOT / "attention" / "scripts" / "whose-turn.py")
flow = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(flow)
# 判定と報告の部品は、flow が sys.path に足した scripts/lib/ から読む（入口が読み込んだ物と同じモジュール）。試験の部品はここから引く
import ghtext  # noqa: E402, F401
import whose_turn_facts  # noqa: E402, F401
import whose_turn_posts  # noqa: E402
import whose_turn_report  # noqa: E402, F401
import whose_turn_signals  # noqa: E402, F401
import whose_turn_tiers  # noqa: E402

# 期待値は UTC の文字列で書いてある。走らせる機械のタイムゾーンに依らないよう固定する
whose_turn_posts.LOCAL_TZ = dt.timezone.utc

T0, T1, T2, T3 = (f"2026-08-0{n}T00:00:00Z" for n in (1, 2, 3, 4))


def user(login):
    return {"__typename": "User", "login": login}


def bot(login="copilot-pull-request-reviewer"):
    return {"__typename": "Bot", "login": login}


def team(slug="org/team"):
    return {"__typename": "Team", "combinedSlug": slug}


def conn(*nodes, total=None):
    return {"totalCount": len(nodes) if total is None else total, "nodes": list(nodes)}


def review(actor, state, at, body=""):
    # PENDING は未送信なので GraphQL が submittedAt を null で返す
    return {
        "id": f"R{at}{actor and actor.get('login')}",
        "state": state,
        "createdAt": at,
        "submittedAt": None if state == "PENDING" else at,
        "body": body,
        "author": actor,
    }


def comment(actor, at, body="", state="SUBMITTED"):
    return {
        "id": f"C{at}{(actor or {}).get('login')}",
        "state": state,
        "createdAt": at,
        "body": body,
        "author": actor,
    }


def thread(*comments, resolved=False, outdated=False, path="f.py", line=1):
    return {
        "isResolved": resolved,
        "isOutdated": outdated,
        "path": path,
        "line": line,
        "comments": conn(*comments),
    }


def requested(actor, at):
    return {
        "__typename": "ReviewRequestedEvent",
        "createdAt": at,
        "requestedReviewer": actor,
    }


def assigned(login, at):
    return {
        "__typename": "AssignedEvent",
        "createdAt": at,
        "assignee": {"login": login},
    }


def event(kind, at):
    return {"__typename": kind, "createdAt": at}


def checks(*results):
    """conclusion 文字列、または ("state", 値) で StatusContext。名前は位置で振る——
    同じ名前は「同じ job の再実行」を意味するようになったので、別物には別の名前が要る。"""
    nodes = []
    for i, r in enumerate(results):
        if isinstance(r, tuple):
            nodes.append({"context": f"ctx{i}", "state": r[1], "createdAt": T2})
        else:
            nodes.append({"name": f"chk{i}", "conclusion": r, "completedAt": T2})
    return {"contexts": conn(*nodes)}


def runs(*specs):
    """(名前, conclusion, completedAt) の CheckRun を並べる。同じ名前の再実行を作るため。"""
    nodes = [{"name": n, "conclusion": c, "completedAt": at} for n, c, at in specs]
    return {"contexts": conn(*nodes)}


def rollup(r):
    return {"nodes": [{"commit": {"committedDate": T1, "statusCheckRollup": r}}]}


def pr(**kw):
    p = {
        "number": 1,
        "title": "t",
        "headRefName": "b",
        "isDraft": False,
        "reviewDecision": "REVIEW_REQUIRED",
        "mergeStateStatus": "CLEAN",
        "createdAt": T0,
        "author": user("alice"),
        "assignees": conn(),
        "reviewRequests": conn(),
        "reviews": conn(),
        "comments": conn(),
        "reviewThreads": conn(),
        "timelineItems": conn(),
        "commits": rollup(None),
    }
    p.update(kw)
    p.setdefault("url", f"https://example.invalid/pull/{p['number']}")
    p.setdefault("latestOpinionatedReviews", opinions_of(p["reviews"]))
    return p


def opinions_of(reviews):
    """GitHub が reviews から出す人ごとの最新の意見（latestOpinionatedReviews）。材料の reviews と食い違わせない"""
    latest = {}
    for r in sorted(reviews["nodes"], key=lambda r: r["submittedAt"] or ""):
        if r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[(r["author"] or {}).get("login")] = r
    return conn(*({"state": r["state"], "author": r["author"]} for r in latest.values()))


def requests(*actors):
    return conn(*({"requestedReviewer": a} for a in actors))


def tiers(p):
    return {w: t for w, (t, _) in whose_turn_tiers.pr_tiers(p).items()}


def mannequin(login):
    return {"__typename": "Mannequin", "login": login}


def full_history(*events):
    """履歴の接続を last: 100 の窓いっぱいにする（古い方が切れている恐れがある形）。埋め草は判定が見ない種類"""
    pad = [{"__typename": "UnlabeledEvent", "createdAt": T0}] * (whose_turn_posts.TIMELINE_LAST - len(events))
    return conn(*events, *pad)


def issue(
    body="",
    author=user("alice"),
    comments=(),
    assignees=(),
    timeline=(),
    number=1,
    created=T0,
    updated=T0,
):
    return {
        "id": "I1",
        "number": number,
        "title": "t",
        "url": f"https://example.invalid/issues/{number}",
        "createdAt": created,
        "updatedAt": updated,
        "body": body,
        "author": author,
        # 字は User の login。Bot などは dict で渡す（ISSUE_QUERY は assignedActors で種別を取る）
        "assignees": conn(*(user(a) if isinstance(a, str) else a for a in assignees)),
        "comments": conn(*(comment(a, at, b) for a, at, b in comments)),
        "timelineItems": conn(*timeline),
    }


def report(*prs, issues=(), who="bob", args=(), legacy=False):
    """固定の材料で main を回し、報告の全文を返す。GitHub には触らない。
    legacy は assignedActors の無い GitHub（フィールドが無いと返す）"""

    def fetch_all(query, _owner, _name, field, optional=()):
        if legacy and "assignedActors" in query:
            assert "assignedActors" in optional
            raise flow.MissingField()
        return list(prs) if field == "pullRequests" else list(issues)

    def gh(*_args, **_kw):  # 呼びかけがあるとき fill_reactions が引くリアクション。空で返す
        return json.dumps({"data": {"nodes": []}})

    buf = io.StringIO()
    with (
        mock.patch.object(flow, "fetch_all", fetch_all),
        mock.patch.object(flow, "gh", gh),
        contextlib.redirect_stdout(buf),
    ):
        flow.main([who, "--repo", "o/n", *args])
    return buf.getvalue()
