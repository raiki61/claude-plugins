"""catchup の HTML のページの試験（tests/catchup-html-suite.py）の部品: 材料（差分の本文・ページのフィールド・PR の答えの形）を作る関数。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import catchup_case_fixtures  # attention/scripts/ を sys.path に足す。PR の答えの形も同じ物を使う
from catchup_case_fixtures import blank_page, check_run, checks, ME, PrAnswer
from gh_answers import conn, requests, Thread, user
import catchup_events
import catchup_node
import catchup_pagetypes

if TYPE_CHECKING:
    from typing_extensions import Unpack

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


def fields(**over: object) -> dict[str, object]:
    """AI が書くフィールドの JSON。形の間違いを検査に見せる試験も使うので、値の型は決めない"""
    base: dict[str, object] = {
        "headline": "#1 は自分の番。", "where": "昨日指摘した。", "turn": "止めているのは自分の返事。",
        "next": ["差分を読む", "返信する"], "unseen": [], "explain": ["背景", "変更", "使う側"]}
    base.update(over)
    return base


# ---- catchup.py の HTML の材料 ----

THREAD: Thread = {
    "isResolved": False, "isOutdated": False, "path": "app/retry.py", "line": 12,
    "comments": conn([
        {"createdAt": "2026-09-01T01:00:00Z", "body": "包まれた例外も見て", "url": "u1",
         "author": user(ME), "originalCommit": {"oid": "a" * 40}},
        {"createdAt": "2026-09-01T02:00:00Z", "body": "> 引用\n直しました", "url": "u2",
         "author": user("hanako"), "originalCommit": None}])}


def pr_node(**over: Unpack[PrAnswer]) -> catchup_node.PullRequest:
    """読み終えた PR。私にレビューの依頼が来ていて、CI が赤く、コンフリクトが有り、私のスレッドに相手が返している"""
    answer: PrAnswer = {
        "number": 7, "title": "直し", "url": "https://github.com/o/r/pull/7",
        "additions": 3, "deletions": 1, "changedFiles": 1, "mergeable": "CONFLICTING", "author": user("hanako"),
        "headRefOid": "b" * 40, "reviewRequests": requests(user(ME)), "reviewThreads": conn([THREAD]),
        "head": checks(check_run("test", "FAILURE", url="https://github.com/o/r/actions/runs/1/job/2")),
        **over}
    return catchup_case_fixtures.pr(**answer)


def page_of(diff: str) -> catchup_pagetypes.Page:
    """差分 diff だけを持つページの入力データ"""
    return {**blank_page(), "views": [{"id": "all", "name": "", "text": diff, "url": "", "note": "", "files": []}]}


def event(who: str, cat: catchup_pagetypes.Cat, key: catchup_events.EventKey = "comment", to: Optional[str] = None, text: str = "",
          t: str = "2026-08-01T00:00:00Z") -> catchup_events.Moment:
    return catchup_events.Moment(catchup_events.ts(t), who, "", text, cat, key, to=to)
