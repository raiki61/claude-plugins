"""catchup の HTML のページの試験（tests/catchup-html-suite.py）の部品: 試す catchup_html.py と catchup.py の読み込みと、材料（差分の本文・ページのフィールド・PR の答えの形）を作る関数。"""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "attention" / "scripts"
sys.path.insert(0, str(SCRIPTS / "lib"))
sys.path.append(str(ROOT / "tests"))
# 下の 3 つは、部品が from catchup_html_fixtures import で引く
import page_js  # noqa: E402, F401  雛形の DOM に触らない計算（<script id="calc">）を node で呼ぶ
from kit import gitdiff  # noqa: E402, F401  diff の本文の読み（ページの差分の解析と path の読み方が同じかを比べる）
import vscode_opener  # noqa: E402, F401  フォーカスを取らずに開く拡張との受け渡し（偽の返事を置く）


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ch = load("catchup_html", SCRIPTS / "lib" / "catchup_html.py")
cu = load("catchup", SCRIPTS / "catchup.py")

DIFF = """diff --git a/app/retry.py b/app/retry.py
--- a/app/retry.py
+++ b/app/retry.py
@@ -10,3 +10,4 @@ def exit_code(err):
     doc
-    old = 1
+    new = 1
+    more = 2
     tail
diff --git a/docs/x.md b/docs/x.md
--- a/docs/x.md
+++ b/docs/x.md
@@ -1,1 +1,1 @@
-a
+b
"""


def fields(**over):
    base = {"headline": "#1 は自分の番。", "where": "昨日指摘した。", "turn": "止めているのは自分の返事。",
            "next": ["差分を読む", "返信する"], "unseen": [], "explain": ["背景", "変更", "使う側"]}
    base.update(over)
    return base


# ---- catchup.py の HTML の材料 ----

ME = "me"


def user(login):
    return {"__typename": "User", "login": login}


def conn(nodes):
    return {"totalCount": len(nodes), "nodes": nodes}


def pr_node(**over):
    """読み終えた PR"""
    return cu.catchup_node.read_item(raw_pr(**over))


def raw_pr(**over):
    """PR 1 件の GitHub の答え"""
    node = {
        "__typename": "PullRequest", "number": 7, "title": "直し", "url": "https://github.com/o/r/pull/7",
        "state": "OPEN", "isDraft": False, "createdAt": "2026-09-01T00:00:00Z", "body": "",
        "additions": 3, "deletions": 1, "changedFiles": 1, "mergeable": "CONFLICTING",
        "reviewDecision": "REVIEW_REQUIRED", "author": user("hanako"),
        "baseRepository": {"defaultBranchRef": {"name": "main"}}, "baseRefName": "main", "baseRef": None,
        "headRefName": "topic", "headRepository": {"nameWithOwner": "o/r"}, "maintainerCanModify": False,
        "baseRefOid": "0" * 40, "headRefOid": "b" * 40, "files": conn([]),
        "suggestedReviewers": [], "assignees": conn([]),
        "reviewRequests": conn([{"requestedReviewer": user(ME)}]), "closingIssuesReferences": conn([]),
        "comments": conn([]), "reviews": conn([]), "latestReviews": conn([]), "latestOpinionatedReviews": conn([]), "requestEvents": conn([]),
        "reviewThreads": conn([{"isResolved": False, "isOutdated": False, "path": "app/retry.py", "line": 12,
                                "comments": conn([
                                    {"createdAt": "2026-09-01T01:00:00Z", "body": "包まれた例外も見て", "url": "u1",
                                     "author": user(ME), "originalCommit": {"oid": "a" * 40}},
                                    {"createdAt": "2026-09-01T02:00:00Z", "body": "> 引用\n直しました", "url": "u2",
                                     "author": user("hanako"), "originalCommit": None}])}]),
        "allCommits": conn([]),
        "head": {"nodes": [{"commit": {"oid": "b" * 40, "statusCheckRollup": {"contexts": conn([
            {"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/1/job/2"}])}}}]},
        "timelineItems": conn([]),
    }
    node.update(over)
    return node


def event(who, cat, key="comment", to=None, text="", t="2026-08-01T00:00:00Z"):
    return cu.catchup_events.Moment(cu.catchup_events.ts(t), who, "", text, cat, key, to=to)
