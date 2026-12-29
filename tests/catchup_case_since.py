"""catchup の試験の本体の部品: 前回から後の取得・飛び先・範囲・commit と、入口の配線。"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from typing import Optional, Union
from unittest import mock

from catchup_case_fixtures import (
    anchored, case, comment, commit, ME, pr, raw_pr, render, since_mine, T1, T2, T3, T4, thread, verdict,
)
from gh_answers import conn, Review, user
import catchup
import catchup_events
import catchup_fetch
import catchup_local
import catchup_map
import catchup_node
import catchup_since
import catchup_threads
import changeframe
import changemap
from ghnode import Repo
from kit import extcmd, localgit
from kit.localgit import Branch, Oid
from typed_fakes import swap


_LEGACY_MISSING = {"errors": [{"message": "Field 'assignedActors' doesn't exist on type 'PullRequest'", "extensions": {
    "code": "undefinedField", "typeName": "PullRequest", "fieldName": "assignedActors"}}]}
_LEGACY_NODE = raw_pr()
_LEGACY_PAGE = {"data": {"repository": {"issueOrPullRequest": _LEGACY_NODE}}}


Body = Union[str, Mapping[str, object]]
Response = tuple[int, Body, str]  # gh の終了コード・本文・stderr


def _gh_runs(calls: list[Sequence[str]], *responses: Response) -> Callable[..., subprocess.CompletedProcess[str]]:
    """gh の呼び出しの代わりに、決めた応答を順に返す関数を作って返す（差し替えは _gh_go がする）。"""
    it = iter(responses)

    def run(argv: Sequence[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        code, body, err = next(it)
        return subprocess.CompletedProcess(argv, code, body if isinstance(body, str) else json.dumps(body), err)
    return run


def _gh_go(*responses: Response) -> tuple[Union[catchup_node.Node, str], list[str]]:
    """差し替えた gh で fetch を 1 回呼び、取れた物（止まれば EXIT と訳）と、gh に渡した query の並びを返す。"""
    calls: list[Sequence[str]] = []
    got: Union[catchup_node.Node, str]
    with (mock.patch.object(shutil, "which", return_value="gh"),
          mock.patch.object(subprocess, "run", _gh_runs(calls, *responses))):
        try:
            got = catchup_fetch.fetch(Repo("o", "n"), 1)
        except SystemExit as e:
            got = f"EXIT {e}"
    return got, [next(a for a in argv if a.startswith("query=")) for argv in calls]


@case("fetch-legacy")
def _fetch_legacy() -> str:
    """assignedActors の無い GitHub（undefinedField）では種別なしで取り直して印を付け、ほかの GraphQL エラーと gh の
    失敗では止まる。504 は本文に errors があってもやり直す。"""
    missing, node, page = _LEGACY_MISSING, pr(), _LEGACY_PAGE
    legacy, legacy_q = _gh_go((1, missing, "gh: Field 'assignedActors' doesn't exist on type 'PullRequest'"), (0, page, ""))
    plain, plain_q = _gh_go((0, page, ""))
    other, _ = _gh_go((1, {"errors": [{"message": "Resource limits exceeded"}]}, "gh: Resource limits exceeded"))
    retried, retried_q = _gh_go((1, {"errors": [{"message": "Something went wrong"}]}, "gh: HTTP 504: Gateway Timeout"),
                                (0, page, ""))
    failed, _ = _gh_go((1, "", "gh: HTTP 401: Bad credentials"))
    twice, _ = _gh_go((1, "", "gh: HTTP 504: Gateway Timeout"), (1, "", "gh: HTTP 504: Gateway Timeout"))
    query, again = "query=" + catchup_fetch.QUERY, "query=" + catchup_fetch.LEGACY_QUERY
    want = {
        "legacy": legacy == pr(kinds_unknown=True) and legacy_q == [query, again],
        "plain": plain == node and plain_q == [query],
        "other_stops": str(other).startswith("EXIT GraphQL エラー"),
        "retry_504": retried == node and retried_q == [query, query],
        "plain_failure_stops": str(failed).startswith("EXIT gh api graphql が失敗"),
        "second_504_stops": str(twice).startswith("EXIT gh api graphql が失敗"),
    }
    return verdict("FETCH", want, repr((legacy, plain, other, retried, failed)))


_SINCE_COMMITS = conn([
    commit(T1, "aaa1111", "最初", login="other"),
    commit(T2, "bbb2222", "レビュー時点", login="other"),
    commit(T3, "ccc3333", "指摘を直した", login="other"),
    commit(T3, "ddd4444", "main を取り込み", login="other", parents=2),
    commit(T4, "eee5555", "もう 1 つ", login="other"),
])
_SINCE_FILES = {
    "ccc3333": "modified\t3\t1\tapp/main.py\nadded\t9\t0\tapp/new.py",
    "eee5555": "removed\t0\t5\tapp/new.py\nrenamed\t0\t0\tapp/util2.py",
}


def _reviewed(oid: str, t: str = T2, body: str = "見た") -> Review:
    """自分が commit oid の時点で出したレビュー"""
    return {"submittedAt": t, "state": "COMMENTED", "body": body, "author": user(ME), "commit": {"oid": oid}}


class _FilesOf:
    """gh の経路の偽物。聞かれた commit を asked に残し、決めた答えを返す。"""

    def __init__(self, answers: Mapping[str, str], other: Optional[str] = None) -> None:
        self.asked: list[str] = []
        self._answers = answers
        self._other = other

    def __call__(self, sha: str) -> Optional[str]:
        self.asked.append(sha)
        return self._answers.get(sha, self._other)


def _since_capped() -> tuple[catchup_since.Since, list[str], str]:
    """上限: 1 commit の file が 300 件・作者側 21 本（新しい 20 本だけ取る）・file 21 件（20 行＋ほか 1）。"""
    many = pr(allCommits=conn([commit(T1, "aaa1111", "最初", login="other")]
                              + [commit(T3, f"c{i:07d}", f"c{i}", login="other") for i in range(21)]),
              reviews=conn([_reviewed("aaa1111")]))
    files = _FilesOf({}, other="\n".join(f"modified\tf{i}.py" for i in range(300)))
    capped = anchored(many, get_gh=files)
    return capped, files.asked, render(many, since=capped)


def _since_thread_and_push_nodes() -> tuple[catchup_node.PullRequest, catchup_node.PullRequest]:
    """スレッドの最初の発言と自分の push は厳密（commit 付き）。返信は元の commit を継ぐので近似に落とす。"""
    threaded = pr(allCommits=_SINCE_COMMITS, reviewThreads=conn([thread(
        "app/main.py", False,
        {**comment(T2, ME, "ここ"), "originalCommit": {"oid": "bbb2222"}},
        {**comment(T3, "other", "直した"), "originalCommit": {"oid": "bbb2222"}},
        {**comment(T4, ME, "確認した"), "originalCommit": {"oid": "bbb2222"}})]))
    pushed = pr(allCommits=conn([commit(T1, "aaa1111", "最初", login="other"),
                                 commit(T2, "bbb2222", "自分の push", login=ME),
                                 commit(T3, "ccc3333", "続き", login="other")]))
    return threaded, pushed


@case("since-review")
def _since_review() -> str:
    """基準がレビュー（commit 付き）なら厳密。その後の作者側の commit だけ file を取り、取り込みは数だけ。
    同じ path は最後の status。gh 経路は commit ごとの TSV を合成し、status を git の 1 文字に寄せる。"""
    node = pr(allCommits=_SINCE_COMMITS,
              reviews=conn([_reviewed("bbb2222")]))
    files = _FilesOf(_SINCE_FILES)
    since = anchored(node, get_gh=files)
    out = render(node, since=since)
    capped, asked_many, capped_out = _since_capped()
    threaded, pushed = _since_thread_and_push_nodes()
    want = {
        "base": catchup_since.since_base(Oid("bbb2222"), catchup_events.ts(T2), node.commits.nodes) == ("bbb2222", False),
        "commits": catchup_since.since_commits(node.commits.nodes, Oid("bbb2222"))
        == catchup_since.After([Oid("ccc3333"), Oid("eee5555")], 1),
        "asked": files.asked == ["ccc3333", "eee5555"],
        "cap_commits": capped.skipped == 1 and len(asked_many) == 20 and "c0000000" not in asked_many
        and "  - 自分の痕跡以降の古い方の commit 1 本の file（上限 20 本）" in capped_out,
        "cap300": capped.cap300 and "  - 1 commit の file が 300 件で切れている" in capped_out,
        "cap_files": "  …ほか 280 file" in capped_out and "  M  f20.py" not in capped_out
        and "  M  f109.py" in capped_out,
        "thread_reply_approx": anchored(threaded).approx and anchored(threaded).base == "eee5555",
        "thread_first_exact": catchup_since.since_base(Oid("bbb2222"), catchup_events.ts(T2), threaded.commits.nodes) == ("bbb2222", False),
        "push_exact": anchored(pushed).base == "bbb2222" and not anchored(pushed).approx,
        "heading": "## 自分の痕跡以降に変わった file — 3 件（作者側の commit 2 本。取り込み 1 本の分は含めない）" in out
        and "近似" not in out,
        "files": "  M  app/main.py" in out and "  D  app/new.py" in out and "  R  app/util2.py" in out,
        "position": out.index("## その後に起きたこと") < out.index("## 自分の痕跡以降") < out.index("## いまの状態"),
        "git_path": anchored(node, get_git=lambda b, h: [("M", "x.py")]).files == [("M", "x.py")],
        "none": "  なし（取り込み 1 本だけ）" in render(node, since=dataclasses.replace(since, files=[], authored=[])),
        "failed": "  （commit 1 本の file は取れなかった。gh api が失敗した）"
        in render(node, since=anchored(node, get_gh=lambda sha: _SINCE_FILES.get(sha) if sha != "eee5555" else None)),
    }
    return verdict("SINCE", want, out)


@case("since-approx")
def _since_approx() -> str:
    """基準が本文コメント（commit 無し）なら、その時刻以前の最新の commit で置く（近似）。見出しと
    「見ていないもの」に近似の断り。発言が最初の commit より前なら基準を置けず、セクションは出ない。"""
    node = pr(allCommits=_SINCE_COMMITS, comments=conn([comment(T2, ME, "ここまで見た")]))
    since = anchored(node, get_gh=lambda sha: _SINCE_FILES.get(sha))
    out = render(node, since=since)
    early = pr(allCommits=_SINCE_COMMITS, comments=conn([comment("2026-09-01T00:30:00Z", ME, "先に一言")]))
    want = {
        "base": since.base == "bbb2222" and since.approx,
        "heading": "取り込み 1 本の分は含めない）（基準は commit の日付で置いた近似）" in out,
        "unseen": "  - 変わった file の基準は commit の日付で置いた近似。rebase や merge で前後していれば数件ずれる" in out,
        "too_early": since_mine(early) is None,
    }
    return verdict("SINCE", want, out)


@case("since-rewritten")
def _since_rewritten() -> str:
    """基準の commit が allCommits に無ければ（rebase / amend）、その 1 行だけ。file は取りに行かない。"""
    node = pr(allCommits=_SINCE_COMMITS, comments=conn([comment(T2, ME, "見た")]),
              reviews=conn([_reviewed("0ld0ld0ld", T3, "再度")]))
    files = _FilesOf({})
    since = anchored(node, get_gh=files)
    out = render(node, since=since)
    sect = out.split("## 自分の痕跡以降に変わった file")[1].split("\n\n")[0]
    want = {
        "rewritten": since.unplaced == "rewritten" and not files.asked,
        "line": sect.strip() == "基準の commit 0ld0ld0 は今の head の履歴にない（履歴が書き換えられた）。git range-diff で見る",
        "no_count": "件（作者側" not in out,
    }
    return verdict("SINCE", want, out)


@case("since-outside")
def _since_outside() -> str:
    """allCommits は新しい 100 本しか取らない。基準が窓に無いとき、窓が切れていれば「書き換え」と断定せず
    「取った分より前」と言う（切れていなければ書き換え）。本文コメントが窓の先頭より前でも同じ。"""
    window = conn([commit(T3, f"c{i:07d}", f"c{i}", login="other") for i in range(3)], total=150)
    node = pr(allCommits=window,
              reviews=conn([_reviewed("0ld0ld0ld")]))
    files = _FilesOf({})
    since = anchored(node, get_gh=files)
    out = render(node, since=since)
    early = anchored(pr(allCommits=window, comments=conn([comment(T2, ME, "先に一言")])))
    early_out = render(node, since=early)
    want = {
        "outside": since.unplaced == "outside" and not files.asked,
        "line": "  基準（0ld0ld0）は取った新しい 3 本より前（commit 150 本中）。履歴の書き換えかどうかは分からず、"
                "古い方の commit は見ていない" in out,
        "no_rewrite_word": "書き換えられた" not in out,
        "early": early.unplaced == "outside" and "  基準（自分の痕跡の時点）は取った新しい 3 本より前（commit 150 本中）" in early_out,
        "unseen_silent": "近似" not in out,
    }
    return verdict("SINCE", want, out)


_MAP_DIFF = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1,3 +1,4 @@
 def f():
+    y = 2
     return 1
diff --git a/docs/guide.md b/docs/guide.md
--- a/docs/guide.md
+++ b/docs/guide.md
@@ -8,3 +8,4 @@
 # 手順
+足した行
 本文
diff --git a/src/n.py b/src/n.py
new file mode 100644
--- /dev/null
+++ b/src/n.py
@@ -0,0 +1,2 @@
+\"\"\"new one\"\"\"
+def g():
diff --git a/gone.py b/gone.py
deleted file mode 100644
--- a/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-x = 1
-y = 2
"""


@case("map-jumps")
def _map_jumps() -> str:
    """地図の既存ファイルの変更: 各枠の前に「飛び先 path:行」、見出しの括弧に断り。散文（md）も枠で出て、
    新規は先頭の材料の頭に path:1。飛び先が無いのは file ごと削除された file だけ。
    gh とローカルの git は差し替えて呼ぶ。"""
    node = pr(number=7, files=conn([
        {"path": "src/a.py", "changeType": "MODIFIED", "additions": 1, "deletions": 0},
        {"path": "docs/guide.md", "changeType": "MODIFIED", "additions": 1, "deletions": 0},
        {"path": "src/n.py", "changeType": "ADDED", "additions": 2, "deletions": 0},
        {"path": "gone.py", "changeType": "DELETED", "additions": 0, "deletions": 2}]))
    with (swap(catchup_map, catchup_map.pr_function_diff)(
            lambda repo, node: catchup_map.PrDiff(_MAP_DIFF, "", lambda path: f"show {path}")),
          swap(catchup_map, catchup_map.sibling_dirs)(lambda repo, paths: None),
          swap(catchup_map, catchup_map.merged_size_context)(lambda repo: None)):
        out = catchup_map.render_map(node, Repo("o", "r"))
    want = {
        "jump": "    ジャンプ先 src/a.py:1\n    | def f():" in out,
        "note": "各コードブロックの前の『ジャンプ先 path:行』は head（ローカル）の行番号" in out,
        "prose_framed": "    ジャンプ先 docs/guide.md:8\n" in out and "    | 足した行" in out
                        and "コードブロックは出さない" not in out,
        "new_jump": "    ジャンプ先 src/n.py:1\n" in out,
        "deleted_no_jump": "ジャンプ先 gone.py" not in out and "削除" in out,
        "lang": "=== src/a.py  (MODIFIED +1/-0) （言語名 python）" in out
                and "=== docs/guide.md  (MODIFIED +1/-0) （言語名 markdown）" in out
                and "=== src/n.py  (" in out and "行) （言語名 python）" in out,
    }
    return verdict("MAP_JUMPS", want, out)


@dataclasses.dataclass(frozen=True)
class _FramesAsked:
    """変更の中身のセクション（changemap.frames_section）を呼んだときの引数。"""

    paths: list[str]
    rev: str
    rest: str  # src/a.py の続きを出すコマンド


class _Frames:
    """changemap.frames_section の偽物。引数を asked に残し、決めた行を返す。"""

    def __init__(self, *lines: str) -> None:
        self._lines = list(lines)
        self.asked: list[_FramesAsked] = []

    def __call__(self, cwd: extcmd.Where, paths: Sequence[str], rest: changeframe.Rest, rev: str = "HEAD",
                 new_from_file: bool = True, jump_note: str = changeframe.JUMP_NOTE) -> list[str]:
        self.asked.append(_FramesAsked(list(paths), rev, rest("src/a.py")))
        return self._lines


def _local_section(tree: Optional[changemap.ChangeTree], why: str, derived: Optional[int] = None, pr_head: Optional[Oid] = None,
                   cwd: extcmd.Where = None, derived_kind: str = "issue") -> str:
    return f"## ローカルのブランチ main（{why}）\n  未コミット 1 件"


@case("no-target")
def _no_target() -> str:
    """PR も番号も無いブランチ（main 等）でも止まらず、ローカルのブランチだけを出す。GitHub には聞かない
    （gh を呼んだら落ちるスタブで確かめる）。続きは git diff で出す。"""
    frames = _Frames("  変更の中身（…）:", "    === src/a.py", "    ジャンプ先 src/a.py:1", "    | def f():")
    # 既定ブランチより先の差は実物の git で見るので、このリポジトリの push 状態で結果が変わる。
    # この検査が見るのは中身の出し方なので、先の差は固定の行にする（並びを見る）
    ahead = ["", "## origin/main より先の commit 1 件の変更", "  AHEAD"]
    with (swap(catchup_fetch, catchup_fetch.current_pr_url)(lambda: ""),            # 今のブランチに PR は無い（gh は通った）
          swap(catchup_local, catchup_local.ahead_of_default)(lambda cwd=None: ahead),
          swap(localgit, localgit.current_branch)(lambda cwd=None: Branch("main")),
          swap(catchup_local, catchup_local.render_local)(_local_section),
          swap(changemap, changemap.working_tree)(
              lambda cwd=None: changemap.ChangeTree(["src/a.py"], [" work/", "~  src/a.py  +1"])),
          swap(changemap, changemap.frames_section)(frames)):
        target = catchup_fetch.resolve_target("this")
        out = catchup_local.render_no_target()
    want = {
        "resolved": target == catchup_fetch.NoTarget(),
        "head": out.startswith("# 今のブランチ main（PR も、名前の番号もない）"),
        "says_github_untouched": "GitHub 側は見ていない——この呼び方で出るのはローカルの git だけ" in out,
        "local": "## ローカルのブランチ main（this で呼んだので出す）" in out,
        "unseen": "番号か URL を渡せば出る" in out,
        "frames": "    ジャンプ先 src/a.py:1\n    | def f():" in out,   # 木だけでなく中身も出す
        "rest": [(a.paths, a.rev, a.rest) for a in frames.asked] == [(["src/a.py"], "HEAD", "git diff -W HEAD -- ':/src/a.py'")],
        # 先の差のセクションは見ていないものの一覧の前（前は一覧の途中に割り込み、最後の 1 行が離れていた）
        "ahead_before_unseen": out.index("  AHEAD") < out.index("見ていないもの:")
        and out.endswith("  - 他のブランチ・他の worktree の状態"),
    }
    return verdict("NO_TARGET", want, out)


@case("git-failed")
def _git_failed() -> str:
    """git が読めなかった（15 秒の timeout など）とき、「変更なし」「未コミットの変更なし」と断定せず、
    読めなかったと書く。commit_tree・working_tree は失敗を None で返す。"""
    def git(*args: str, cwd: extcmd.Where = None) -> str:
        return {"rev-list": "3\n", "merge-base": "mmmmmmm3\n"}.get(args[0], "")

    with (swap(changemap, changemap.commit_tree)(lambda rev, cwd=None: None),
          swap(changemap, changemap.working_tree)(lambda cwd=None: None),
          swap(localgit, localgit.default_branch_ref)(lambda cwd=None: "origin/main"),
          swap(localgit, localgit.git)(git)):
        ahead = catchup_local.ahead_of_default()
        local = catchup_local.render_local(changemap.working_tree(), "確かめ")
    want = {
        "ahead": "読めない（git diff が失敗した）" in "\n".join(ahead) and "変更なし" not in "\n".join(ahead),
        "local": "未コミットの変更: 読めなかった" in local and "未コミットの変更なし" not in local,
    }
    return verdict("GIT_FAILED", want, "\n".join(ahead) + local)


@case("diff-rest")
def _diff_rest() -> str:
    """上限で切れた続きを出すコマンド。ローカルに commit が在れば git diff をその file だけに、なければ gh pr diff（file で絞れない）を案内する。"""
    node = pr(number=7)
    repo = Repo("o", "r")
    got = []
    for has in (True, False):
        top = localgit.Top("/x")
        with (swap(catchup_fetch, catchup_fetch.local_checkout)(lambda repo: top),
              swap(catchup_fetch, catchup_fetch.local_range)(lambda repo, *oids, has=has: top if has else None),
              swap(catchup_fetch, catchup_fetch.gh_pr_diff)(lambda repo, num: "narrow"),
              swap(changemap, changemap.frame_diff)(lambda cwd=None, rev="HEAD": "wide")):
            diff = catchup_map.pr_function_diff(repo, node)
        got.append((diff.text, diff.rest("a b.py"), bool(diff.note)) if diff else None)
    want = {
        "local": got[0] == ("wide", f"git diff -W {node.ends.base}...{node.ends.head} -- ':/a b.py'", False),
        "gh": got[1] == ("narrow", "gh pr diff 7 -R o/r", True),
    }
    return verdict("DIFF_REST", want, str(got))


@case("func-span")
def _func_span() -> str:
    """指摘の行を含む関数の範囲。境目が無い file と平らな file は前後の窓、長すぎる関数は境目として扱わない。"""
    want = {
        "function": catchup_threads.func_span(["def f():"] + ["    x"] * 14 + ["def g():"], 5) == (1, 15, True),
        "no_boundary": catchup_threads.func_span(["    a", "    b", "    c"], 2) == (1, 3, False),
        "flat": catchup_threads.func_span([f"k{i}: v" for i in range(30)], 15) == (10, 20, False),
        "too_long": catchup_threads.func_span(["x"] + ["    y"] * 300, 150)[2] is False,
    }
    return verdict("FUNC_SPAN", want, "")


Ran = tuple[Optional[int], str]  # 終わりの値（訳を言って止まれば None）と、出力か訳


def _run_main(target: catchup_fetch.Target, *argv: str) -> Ran:
    """番号の無いときの行き先を target に固定し、描く関数を印の字に替えて、main() を 1 回回す。"""
    buf = io.StringIO()
    with (swap(catchup_fetch, catchup_fetch.resolve_target)(lambda token: target),
          swap(catchup_local, catchup_local.render_no_target)(lambda cwd=None: "NONE"),
          contextlib.redirect_stdout(buf)):
        try:
            return catchup.main(argv), buf.getvalue()
        except SystemExit as e:
            return None, str(e)


@case("main-wiring")
def _main_wiring() -> str:
    """main() の受け口の配線。PR も番号も無いブランチ（NoTarget）で、焦点の断りは人の語（指摘・地図・CI）で出て内部 key
    （threads / map / ci）は出ない、--switch は「this では切り替えない」と言う。描く関数は差し替えて、配線だけ見る。"""
    none = catchup_fetch.NoTarget()
    got = {"map": _run_main(none, "this", "地図"), "switch": _run_main(none, "this", "--switch")}
    want = {
        "note_in_ja": got["map"][0] == 0 and "map" not in got["map"][1] and "NONE" in got["map"][1]
                      and "（地図 の入力データは PR / issue のもの。今のブランチには PR がない）" in got["map"][1],
        "switch_note": got["switch"][0] == 0 and "ブランチ: this では切り替えない（今のブランチのまま）" in got["switch"][1],
    }
    return verdict("WIRING", want, str(got))
