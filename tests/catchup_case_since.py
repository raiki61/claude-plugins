"""catchup の試験の本体の部品: 前回から後の取得・飛び先・範囲・commit と、入口の配線。"""
import sys

from catchup_case_fixtures import (
    anchored, case, catchup, comment, commit, conn, ME, pr, render, T1, T2, T3, T4, thread, user, verdict,
)


_LEGACY_MISSING = {"errors": [{"message": "Field 'assignedActors' doesn't exist on type 'PullRequest'", "extensions": {
    "code": "undefinedField", "typeName": "PullRequest", "fieldName": "assignedActors"}}]}
_LEGACY_NODE = {"__typename": "PullRequest", "number": 1}
_LEGACY_PAGE = {"data": {"repository": {"issueOrPullRequest": _LEGACY_NODE}}}


def _gh_runs(calls, *responses):
    """gh の呼び出しの代わりに、決めた応答（終了コード・本文・stderr）を順に返す関数を作って返す（差し替えは _gh_go がする）。"""
    import json
    import subprocess
    it = iter(responses)

    def run(argv, **_kw):
        calls.append(argv)
        code, body, err = next(it)
        return subprocess.CompletedProcess(argv, code, body if isinstance(body, str) else json.dumps(body), err)
    return run


def _gh_go(ghcli, calls, *responses):
    """差し替えた gh で fetch を 1 回呼び、結果と gh に渡した query の並びを返す。"""
    calls.clear()
    ghcli.subprocess.run = _gh_runs(calls, *responses)
    try:
        got = catchup.catchup_fetch.fetch("o", "n", 1)
    except SystemExit as e:
        got = f"EXIT {e}"
    return got, [next(a for a in argv if a.startswith("query=")) for argv in calls]


@case("fetch-legacy")
def _fetch_legacy():
    """assignedActors の無い GitHub（undefinedField）では種別なしで取り直して印を付け、ほかの GraphQL エラーと gh の
    失敗では止まる。504 は本文に errors があってもやり直す。"""
    ghcli = sys.modules["ghcli"]  # catchup の gh は lib/ghcli.py の物
    calls = []
    missing, node, page = _LEGACY_MISSING, _LEGACY_NODE, _LEGACY_PAGE

    def go(*responses):
        return _gh_go(ghcli, calls, *responses)

    saved = (ghcli.shutil.which, ghcli.subprocess.run)
    ghcli.shutil.which = lambda _name: "gh"
    try:
        legacy, legacy_q = go((1, missing, "gh: Field 'assignedActors' doesn't exist on type 'PullRequest'"),
                              (0, page, ""))
        plain, plain_q = go((0, page, ""))
        other, _ = go((1, {"errors": [{"message": "Resource limits exceeded"}]}, "gh: Resource limits exceeded"))
        retried, retried_q = go((1, {"errors": [{"message": "Something went wrong"}]}, "gh: HTTP 504: Gateway Timeout"),
                                (0, page, ""))
        failed, _ = go((1, "", "gh: HTTP 401: Bad credentials"))
        twice, _ = go((1, "", "gh: HTTP 504: Gateway Timeout"), (1, "", "gh: HTTP 504: Gateway Timeout"))
    finally:
        ghcli.shutil.which, ghcli.subprocess.run = saved
    query, again = "query=" + catchup.catchup_fetch.QUERY, "query=" + catchup.catchup_fetch.LEGACY_QUERY
    want = {
        "legacy": legacy == dict(node, assigneeKindsUnknown=True) and legacy_q == [query, again],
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


def _since_capped():
    """上限: 1 commit の file が 300 件・作者側 21 本（新しい 20 本だけ取る）・file 21 件（20 行＋ほか 1）。"""
    many = pr(allCommits=conn([commit(T1, "aaa1111", "最初", login="other")]
                              + [commit(T3, f"c{i:07d}", f"c{i}", login="other") for i in range(21)]),
              reviews=conn([{"submittedAt": T2, "state": "COMMENTED", "body": "見た", "author": user(ME),
                             "commit": {"oid": "aaa1111"}}]))
    asked_many = []
    big = "\n".join(f"modified\tf{i}.py" for i in range(300))
    capped = anchored(many, get_gh=lambda sha: asked_many.append(sha) or big)
    return capped, asked_many, render(many, since=capped)


def _since_thread_and_push_nodes():
    """スレッドの最初の発言と自分の push は厳密（commit 付き）。返信は元の commit を継ぐので近似に落とす。"""
    threaded = pr(allCommits=_SINCE_COMMITS, reviewThreads=conn([thread(
        "app/main.py", False,
        dict(comment(T2, ME, "ここ"), originalCommit={"oid": "bbb2222"}),
        dict(comment(T3, "other", "直した"), originalCommit={"oid": "bbb2222"}),
        dict(comment(T4, ME, "確認した"), originalCommit={"oid": "bbb2222"}))]))
    pushed = pr(allCommits=conn([commit(T1, "aaa1111", "最初", login="other"),
                                 commit(T2, "bbb2222", "自分の push", login=ME),
                                 commit(T3, "ccc3333", "続き", login="other")]))
    return threaded, pushed


@case("since-review")
def _since_review():
    """基準がレビュー（commit 付き）なら厳密。その後の作者側の commit だけ file を取り、取り込みは数だけ。
    同じ path は最後の status。gh 経路は commit ごとの TSV を合成し、status を git の 1 文字に寄せる。"""
    node = pr(allCommits=_SINCE_COMMITS,
              reviews=conn([{"submittedAt": T2, "state": "COMMENTED", "body": "見た", "author": user(ME),
                             "commit": {"oid": "bbb2222"}}]))
    asked = []

    def get_gh(sha):
        asked.append(sha)
        return _SINCE_FILES.get(sha)

    since = anchored(node, get_gh=get_gh)
    out = render(node, since=since)
    base, approx = catchup.catchup_since.since_base({"oid": "bbb2222", "t": catchup.catchup_events.ts(T2)}, node)
    capped, asked_many, capped_out = _since_capped()
    threaded, pushed = _since_thread_and_push_nodes()
    want = {
        "base": (base, approx) == ("bbb2222", False),
        "commits": catchup.catchup_since.since_commits(node, "bbb2222") == (["ccc3333", "eee5555"], 1, False),
        "asked": asked == ["ccc3333", "eee5555"],
        "cap_commits": capped["skipped"] == 1 and len(asked_many) == 20 and "c0000000" not in asked_many
        and "  - 自分の痕跡以降の古い方の commit 1 本の file（上限 20 本）" in capped_out,
        "cap300": capped["cap300"] and "  - 1 commit の file が 300 件で切れている" in capped_out,
        "cap_files": "  …ほか 280 file" in capped_out and "  M  f20.py" not in capped_out
        and "  M  f109.py" in capped_out,
        "thread_reply_approx": anchored(threaded)["approx"] and anchored(threaded)["base"] == "eee5555",
        "thread_first_exact": catchup.catchup_since.since_base({"oid": "bbb2222", "t": catchup.catchup_events.ts(T2)}, threaded) == ("bbb2222", False),
        "push_exact": anchored(pushed)["base"] == "bbb2222" and not anchored(pushed)["approx"],
        "heading": "## 自分の痕跡以降に変わった file — 3 件（作者側の commit 2 本。取り込み 1 本の分は含めない）" in out
        and "近似" not in out,
        "files": "  M  app/main.py" in out and "  D  app/new.py" in out and "  R  app/util2.py" in out,
        "position": out.index("## その後に起きたこと") < out.index("## 自分の痕跡以降") < out.index("## いまの状態"),
        "git_path": anchored(node, get_git=lambda b, h: [("M", "x.py")])["files"] == [("M", "x.py")],
        "none": "  なし（取り込み 1 本だけ）" in render(node, since=dict(since, files=[], commits=0)),
        "failed": "  （commit 1 本の file は取れなかった。gh api が失敗した）"
        in render(node, since=anchored(node, get_gh=lambda sha: _SINCE_FILES.get(sha) if sha != "eee5555" else None)),
    }
    return verdict("SINCE", want, out)


@case("since-approx")
def _since_approx():
    """基準が本文コメント（commit 無し）なら、その時刻以前の最新の commit で置く（近似）。見出しと
    「見ていないもの」に近似の断り。発言が最初の commit より前なら基準を置けず、セクションは出ない。"""
    node = pr(allCommits=_SINCE_COMMITS, comments=conn([comment(T2, ME, "ここまで見た")]))
    since = anchored(node, get_gh=lambda sha: _SINCE_FILES.get(sha))
    out = render(node, since=since)
    early = pr(allCommits=_SINCE_COMMITS, comments=conn([comment("2026-09-01T00:30:00Z", ME, "先に一言")]))
    want = {
        "base": since["base"] == "bbb2222" and since["approx"],
        "heading": "取り込み 1 本の分は含めない）（基準は commit の日付で置いた近似）" in out,
        "unseen": "  - 変わった file の基準は commit の日付で置いた近似。rebase や merge で前後していれば数件ずれる" in out,
        "too_early": anchored(early) is None,
    }
    return verdict("SINCE", want, out)


@case("since-rewritten")
def _since_rewritten():
    """基準の commit が allCommits に無ければ（rebase / amend）、その 1 行だけ。file は取りに行かない。"""
    node = pr(allCommits=_SINCE_COMMITS, comments=conn([comment(T2, ME, "見た")]),
              reviews=conn([{"submittedAt": T3, "state": "COMMENTED", "body": "再度", "author": user(ME),
                             "commit": {"oid": "0ld0ld0ld"}}]))
    asked = []
    since = anchored(node, get_gh=lambda sha: asked.append(sha))
    out = render(node, since=since)
    sect = out.split("## 自分の痕跡以降に変わった file")[1].split("\n\n")[0]
    want = {
        "rewritten": since["rewritten"] and not asked,
        "line": sect.strip() == "基準の commit 0ld0ld0 は今の head の履歴にない（履歴が書き換えられた）。git range-diff で見る",
        "no_count": "件（作者側" not in out,
    }
    return verdict("SINCE", want, out)


@case("since-outside")
def _since_outside():
    """allCommits は新しい 100 本しか取らない。基準が窓に無いとき、窓が切れていれば「書き換え」と断定せず
    「取った分より前」と言う（切れていなければ書き換え）。本文コメントが窓の先頭より前でも同じ。"""
    window = conn([commit(T3, f"c{i:07d}", f"c{i}", login="other") for i in range(3)], total=150)
    node = pr(allCommits=window,
              reviews=conn([{"submittedAt": T2, "state": "COMMENTED", "body": "見た", "author": user(ME),
                             "commit": {"oid": "0ld0ld0ld"}}]))
    asked = []
    since = anchored(node, get_gh=lambda sha: asked.append(sha))
    out = render(node, since=since)
    early = anchored(pr(allCommits=window, comments=conn([comment(T2, ME, "先に一言")])))
    early_out = render(node, since=early)
    want = {
        "outside": since["outside"] and not since["rewritten"] and not asked,
        "line": "  基準（0ld0ld0）は取った新しい 3 本より前（commit 150 本中）。履歴の書き換えかどうかは分からず、"
                "古い方の commit は見ていない" in out,
        "no_rewrite_word": "書き換えられた" not in out,
        "early": early["outside"] and "  基準（自分の痕跡の時点）は取った新しい 3 本より前（commit 150 本中）" in early_out,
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
def _map_jumps():
    """地図の既存ファイルの変更: 各枠の前に「飛び先 path:行」、見出しの括弧に断り。散文（md）も枠で出て、
    新規は先頭の材料の頭に path:1。飛び先が無いのは file ごと削除された file だけ。
    gh とローカルの git は差し替えて呼ぶ。"""
    node = pr(number=7, files=conn([
        {"path": "src/a.py", "changeType": "MODIFIED", "additions": 1, "deletions": 0},
        {"path": "docs/guide.md", "changeType": "MODIFIED", "additions": 1, "deletions": 0},
        {"path": "src/n.py", "changeType": "ADDED", "additions": 2, "deletions": 0},
        {"path": "gone.py", "changeType": "DELETED", "additions": 0, "deletions": 2}]))
    saved = (catchup.catchup_map.pr_function_diff, catchup.catchup_map.sibling_dirs, catchup.catchup_map.merged_size_context)
    catchup.catchup_map.pr_function_diff = lambda owner, name, node, get_text: (_MAP_DIFF, "")
    catchup.catchup_map.sibling_dirs = lambda owner, name, paths: None
    catchup.catchup_map.merged_size_context = lambda owner, name: None
    try:
        out = catchup.catchup_map.render_map(node, "o", "r")
    finally:
        catchup.catchup_map.pr_function_diff, catchup.catchup_map.sibling_dirs, catchup.catchup_map.merged_size_context = saved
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


@case("no-target")
def _no_target():
    """PR も番号も無いブランチ（main 等）でも止まらず、ローカルのブランチだけを出す。GitHub には聞かない
    （gh を呼んだら落ちるスタブで確かめる）。--frame と焦点の語はその旨を書く。"""
    cm, lg = catchup.catchup_local.changemap, catchup.localgit
    saved = (catchup.catchup_fetch.current_pr_url, lg.current_branch, catchup.catchup_local.render_local, cm.working_tree,
             cm.frames_section, catchup.catchup_local.ahead_of_default)
    catchup.catchup_fetch.current_pr_url = lambda: ""            # 今のブランチに PR は無い（gh は通った）
    # 既定ブランチより先の差は実物の git で見るので、このリポジトリの push 状態で結果が変わる。
    # ローカルの main が origin より 1 commit 進んでいると frames_section が paths と rev で呼ばれ、
    # 下の未コミット用のスタブ（cwd, dirty, frame_cmd）が TypeError で落ちた（2026-09-06 実測）。
    # この検査が見るのは中身の出し方なので、先の差は固定の行にする（並びを見る）
    catchup.catchup_local.ahead_of_default = lambda cwd=None: ["", "## origin/main より先の commit 1 件の変更", "  AHEAD"]
    lg.current_branch = lambda cwd=None: "main"
    catchup.catchup_local.render_local = lambda **kw: "## ローカルのブランチ main（" + kw["why"] + "）\n  未コミット 1 件"
    cm.working_tree = lambda cwd=None: (["src/a.py"], [" work/", "~  src/a.py  +1"])
    seen = {}
    cm.frames_section = lambda cwd, dirty, frame_cmd="--frame": (
        seen.update(dirty=dirty, cmd=frame_cmd) or ["  変更の中身（…）:", "    === src/a.py",
                                                    "    ジャンプ先 src/a.py:1", "    | def f():"])
    try:
        target = catchup.catchup_fetch.resolve_target("this", None)
        out = catchup.catchup_local.render_no_target()
    finally:
        (catchup.catchup_fetch.current_pr_url, lg.current_branch, catchup.catchup_local.render_local, cm.working_tree,
         cm.frames_section, catchup.catchup_local.ahead_of_default) = saved
    want = {
        "resolved": target == (None, None, None, "none"),
        "head": out.startswith("# 今のブランチ main（PR も、名前の番号もない）"),
        "says_github_untouched": "GitHub 側は見ていない——この呼び方で出るのはローカルの git だけ" in out,
        "local": "## ローカルのブランチ main（this で呼んだので出す）" in out,
        "unseen": "番号か URL を渡せば出る" in out and "what-am-i-doing.py で出る" in out,
        "frames": "    ジャンプ先 src/a.py:1\n    | def f():" in out,   # 木だけでなく中身も出す
        "frame_cmd": seen == {"dirty": ["src/a.py"], "cmd": "what-am-i-doing.py --frame"},
        # 先の差のセクションは見ていないものの一覧の前（前は一覧の途中に割り込み、最後の 1 行が離れていた）
        "ahead_before_unseen": out.index("  AHEAD") < out.index("見ていないもの:")
        and out.endswith("  - 他のブランチ・他の worktree の状態\n  - このセッションで何をしたか（what-am-i-doing.py で出る）"),
    }
    return verdict("NO_TARGET", want, out)


@case("git-failed")
def _git_failed():
    """git が読めなかった（15 秒の timeout など）とき、「変更なし」「未コミットの変更なし」と断定せず、
    読めなかったと書く。commit_tree・working_tree は失敗を (None, None) で返す。"""
    cm, lg = catchup.catchup_local.changemap, catchup.localgit
    saved = (cm.commit_tree, cm.working_tree, lg.git, lg.default_branch_ref)
    cm.commit_tree = lambda rev, cwd=None: (None, None)
    cm.working_tree = lambda cwd=None: (None, None)
    lg.default_branch_ref = lambda cwd=None: "origin/main"
    lg.git = lambda *a, cwd=None: "3\n" if a[0] == "rev-list" else "mmmmmmm3\n" if a[0] == "merge-base" else ""
    try:
        rng = catchup.catchup_local.render_range("aaaaaaa1..bbbbbbb2")
        ahead = catchup.catchup_local.ahead_of_default()
        local = catchup.catchup_local.render_local(why="確かめ", wt=cm.working_tree())
    finally:
        cm.commit_tree, cm.working_tree, lg.git, lg.default_branch_ref = saved
    want = {
        "range": "分からない ファイル" in rng and "変更の地図: 出せない" in rng and "変更なし" not in rng,
        "ahead": "読めない（git diff が失敗した）" in "\n".join(ahead) and "変更なし" not in "\n".join(ahead),
        "local": "未コミットの変更: 読めなかった" in local and "未コミットの変更なし" not in local,
    }
    return verdict("GIT_FAILED", want, rng + "\n".join(ahead) + local)


@case("range-dotted")
def _range_dotted():
    """範囲の両端は . を含んでよい（v1.2.0..v1.3.0 のタグ・release/1.2...HEAD）。前は両端に . があると範囲と読まず、
    「タグ・ブランチ名は通る」と言いながら止まった。"""
    oids = {"v1.2.0": "a" * 40, "v1.3.0": "b" * 40, "release/1.2": "c" * 40, "HEAD": "d" * 40}
    saved = catchup.localgit.commit_oid, catchup.localgit.git
    catchup.localgit.commit_oid = lambda token, cwd=None: oids.get(token)
    catchup.localgit.git = lambda *a, cwd=None: "e" * 40 + "\n" if a[0] == "merge-base" else None
    try:
        got = {t: catchup.catchup_fetch.resolve_range(t) for t in ("v1.2.0..v1.3.0", "release/1.2...HEAD", "v1.2.0..nope")}
    finally:
        catchup.localgit.commit_oid, catchup.localgit.git = saved
    want = {
        "tags": got["v1.2.0..v1.3.0"] == f"{'a' * 40}..{'b' * 40}",
        "three_dots": got["release/1.2...HEAD"] == f"{'e' * 40}..{'d' * 40}",
        "unknown_end": got["v1.2.0..nope"] is None,
    }
    return verdict("RANGE_DOTTED", want, str(got))


def _patch_range():
    """範囲の試験のために gh・git・木・枠の部品を差し替え、元の部品の組と、枠の呼び出しの記録（seen）を返す。"""
    cm, lg, cf = catchup.catchup_local.changemap, catchup.localgit, catchup.changeframe
    saved = (catchup.catchup_fetch.gh_try, lg.commit_oid, cm.commit_tree, cm.frames_section, lg.git, cm.frame_diff,
             cf.framed_diff, cf.frame_lines, lg.branch_exists)
    catchup.catchup_fetch.gh_try = lambda *a, **k: (_ for _ in ()).throw(AssertionError("gh を呼んだ"))
    lg.branch_exists = lambda token, cwd=None: False
    oids = {"aaa": "aaaaaaa1", "bbb": "bbbbbbb2", "HEAD": "bbbbbbb2", "aaa^": "0000000a"}
    lg.commit_oid = lambda token, cwd=None: oids.get(token)
    cm.commit_tree = lambda rev, cwd=None: (["src/a.py", "docs/x.md"], [" work/", "~  src/a.py  +1", "~  docs/x.md  +2"])
    calls = []

    def git(*args, cwd=None):
        calls.append(args)
        if args[0] == "log":
            return "bbbbbbb\t2026-09-06\traiki61\t新しい方\naaaaaaa\t2026-09-05\traiki61\t古い方\n"
        if args[0] == "merge-base":
            return "mmmmmmm3\n"
        return ""
    lg.git = git
    seen = {}
    cm.frames_section = lambda cwd, paths, rev="HEAD", frame_cmd="--frame", new_from_file=True, jump_note="": (
        seen.update(rev=rev, cmd=frame_cmd, new_from_file=new_from_file, jump=jump_note)
        or ["  変更の中身（…）:", "    === src/a.py （言語名 python）", "    ジャンプ先 src/a.py:1", "    | def f():"])
    cm.frame_diff = lambda cwd=None, rev="HEAD", paths=(): "diff"
    cf.framed_diff = lambda text: {"src/a.py": {"new": False, "blocks": [["def f():"]], "gaps": [], "starts": [1]}}
    cf.frame_lines = lambda path, info, cap=None, **kw: ["    | def f():"]
    return saved, seen


@case("range")
def _range():
    """commit の範囲 A..B（A...B は merge-base から）を渡すと、1 commit と同じ形で範囲の差を出す——commit の
    一覧（古い順）・木・変更の中身（枠と飛び先は B の版）。--frame はその 1 file を上限なしで。"""
    cm, lg, cf = catchup.catchup_local.changemap, catchup.localgit, catchup.changeframe
    saved, seen = _patch_range()
    try:
        target = catchup.catchup_fetch.resolve_target("aaa..bbb", None)
        caret = catchup.catchup_fetch.resolve_target("aaa^..HEAD", None)
        three = catchup.catchup_fetch.resolve_target("aaa...bbb", None)
        try:
            catchup.catchup_fetch.resolve_target("aaa..nope", None)
            refused = ""
        except SystemExit as e:
            refused = str(e)
        out = catchup.catchup_local.render_range("aaaaaaa1..bbbbbbb2")
        one = catchup.catchup_local.render_range("aaaaaaa1..bbbbbbb2", frame="src/a.py")
    finally:
        (catchup.catchup_fetch.gh_try, lg.commit_oid, cm.commit_tree, cm.frames_section, lg.git, cm.frame_diff,
         cf.framed_diff, cf.frame_lines, lg.branch_exists) = saved
    want = {
        "resolved": target == (None, None, "aaaaaaa1..bbbbbbb2", "range"),
        "caret": caret == (None, None, "0000000a..bbbbbbb2", "range"),
        "merge_base": three == (None, None, "mmmmmmm3..bbbbbbb2", "range"),
        "refused": "両端がローカルの commit に解けない" in refused,
        "head": out.startswith("# aaaaaaa..bbbbbbb commit 2 件（aaaaaaa → bbbbbbb。aaaaaaa は範囲の外）\n  2 ファイル · 差は aaaaaaa の版と bbbbbbb の版の間"),
        "no_github": "GitHub 側は見ていない" in out,
        "commits_oldest_first": out.index("| aaaaaaa  2026-09-05  raiki61  古い方") < out.index("| bbbbbbb  2026-09-06  raiki61  新しい方"),
        "tree": "~  docs/x.md  +2" in out,
        "frames": "    ジャンプ先 src/a.py:1" in out,
        "range_and_cmd": seen == {"rev": "aaaaaaa1..bbbbbbb2", "cmd": "catchup.py aaaaaaa..bbbbbbb --frame",
                                  "new_from_file": False, "jump": seen.get("jump")}
        and "commit bbbbbbb の版の行番号（git show bbbbbbb:path で開く）" in seen.get("jump", ""),
        "frame_one": one.startswith("    === src/a.py （") and "| def f():" in one and "）（言語名 python）\n" in one
                     and "commit bbbbbbb の版" in one,
        "unseen": "範囲の外の commit（aaaaaaa より前と bbbbbbb より後）" in out,
    }
    return verdict("RANGE", want, out)


def _patch_commit():
    """commit の試験のために gh・git・木・枠の部品を差し替え、元の部品の組と、枠の呼び出しの記録（seen）を返す。"""
    cm, lg, cf = catchup.catchup_local.changemap, catchup.localgit, catchup.changeframe
    saved = (catchup.catchup_fetch.gh_try, lg.commit_oid, lg.commit_range, cm.commit_tree, cm.frames_section,
             lg.git, cm.frame_diff, cf.framed_diff, cf.frame_lines, lg.branch_exists)
    catchup.catchup_fetch.gh_try = lambda *a, **k: (_ for _ in ()).throw(AssertionError("gh を呼んだ"))
    lg.branch_exists = lambda token, cwd=None: token == "feat/x"
    lg.commit_oid = lambda token, cwd=None: "2971ea2f" if token in ("2971ea2", "HEAD~2", "1234567") else None
    lg.commit_range = lambda oid, cwd=None: f"parent..{oid}"
    cm.commit_tree = lambda rev, cwd=None: (["src/a.py"], [" work/", "~  src/a.py  +1"])
    seen = {}
    cm.frames_section = lambda cwd, paths, rev="HEAD", frame_cmd="--frame", new_from_file=True, jump_note="": (
        seen.update(rev=rev, cmd=frame_cmd, new_from_file=new_from_file, jump=jump_note)
        or ["  変更の中身（…）:", "    === src/a.py", "    ジャンプ先 src/a.py:1", "    | def f():"])
    lg.git = lambda *a, cwd=None: "2971ea2\nraiki61\n2026-09-06\nタイトルです\n本文 1 行目\n"
    cm.frame_diff = lambda cwd=None, rev="HEAD", paths=(): "diff"
    cf.framed_diff = lambda text: {"src/a.py": {"new": False, "blocks": [["def f():"]],
                                                "gaps": [], "starts": [1]}}
    cf.frame_lines = lambda path, info, cap=None, **kw: ["    | def f():"]
    return saved, seen


@case("commit")
def _commit():
    """commit（sha・HEAD~2・タグ・ブランチ名）を渡すと、GitHub に聞かずにその commit を出す——題と
    本文・変更ファイルの木・変更の中身（枠と飛び先）。--frame はその 1 file を上限なしで。"""
    cm, lg, cf = catchup.catchup_local.changemap, catchup.localgit, catchup.changeframe
    saved, seen = _patch_commit()
    try:
        target = catchup.catchup_fetch.resolve_target("2971ea2", None)
        digits = catchup.catchup_fetch.resolve_target("1234567", None)   # 数字だけでも 7 桁以上で commit に解ければ commit
        branch = catchup.catchup_fetch.resolve_target("feat/x", None)     # ブランチの名前は commit より先に「移る」対象
        out = catchup.catchup_local.render_commit("2971ea2f")
        one = catchup.catchup_local.render_commit("2971ea2f", frame="src/a.py")
    finally:
        (catchup.catchup_fetch.gh_try, lg.commit_oid, lg.commit_range, cm.commit_tree, cm.frames_section,
         lg.git, cm.frame_diff, cf.framed_diff, cf.frame_lines, lg.branch_exists) = saved
    want = {
        "resolved": target == (None, None, "2971ea2f", "commit"),
        "digits_sha": digits == (None, None, "2971ea2f", "commit"),
        "branch_name": branch == (None, None, "feat/x", "branchname"),
        "func_span": catchup.catchup_threads.func_span(["def f():"] + ["    x"] * 14 + ["def g():"], 5) == (1, 15, True)
        and catchup.catchup_threads.func_span(["    a", "    b", "    c"], 2) == (1, 3, False)     # 境目が無い
        and catchup.catchup_threads.func_span([f"k{i}: v" for i in range(30)], 15) == (10, 20, False)  # 平らな file は窓
        and catchup.catchup_threads.func_span(["x"] + ["    y"] * 300, 150)[2] is False,             # 長すぎる
        "head": out.startswith("# 2971ea2 タイトルです\n  raiki61 · 2026-09-06 · 1 ファイル"),
        "no_github": "GitHub 側は見ていない——ローカルの git の commit として出す" in out,
        "body": "  | 本文 1 行目" in out,
        "tree": "~  src/a.py  +1" in out,
        "frames": "    ジャンプ先 src/a.py:1" in out,
        "range_and_cmd": seen == {"rev": "parent..2971ea2f", "cmd": "catchup.py 2971ea2 --frame",
                                  "new_from_file": False, "jump": seen.get("jump")}
        and "commit 2971ea2 の版の行番号（git show 2971ea2:path で開く）" in seen.get("jump", ""),
        "frame_jump": "commit 2971ea2 の版の行番号" in one and "head（ローカル）" not in one,
        "unseen": "範囲は親との差 1 つだけ" in out,
        "frame_one": one.startswith("    === src/a.py （") and "| def f():" in one
                     and "変更の地図" not in one and "）（言語名 python）\n" in one,
    }
    return verdict("COMMIT", want, out)


def _wired_outputs(run, kind):
    """差し替えた main() を場面ごとに回した (終わりの値, 出力)。kind["local"] は番号の無いときの行き先（commit か none）。"""
    got = {"commit_focus": run(["HEAD", "指摘", "CI"]), "commit_map": run(["HEAD", "地図"]),
           "commit_switch": run(["HEAD", "--switch", "--full"])}
    kind["local"] = "none"
    return got | {"none_map": run(["this", "地図"]), "none_frame": run(["this", "--frame", "x.py"]),
                  "none_switch": run(["this", "--switch"])}


@case("main-wiring")
def _main_wiring():
    """main() の受け口の配線。commit・PR も番号も無いブランチ（none）で、焦点の断りは人の語（指摘・地図・CI）で
    出て内部 key（threads / map / ci）は出ない、commit の 地図 は出ているので断らない、none の --frame は
    PR か commit に案内して止まる、commit の --switch は移る先が無いと言う。描く関数は差し替えて、配線だけ見る。"""
    import contextlib
    import io
    saved = (catchup.catchup_fetch.resolve_target, catchup.catchup_local.render_commit, catchup.catchup_local.render_no_target)
    kind = {"local": "commit"}
    catchup.catchup_fetch.resolve_target = lambda token, repo: (None, None, "oid", kind["local"])
    catchup.catchup_local.render_commit = lambda oid, cwd=None, frame=None, full=False: f"COMMIT full={full} frame={frame}"
    catchup.catchup_local.render_no_target = lambda cwd=None: "NONE"

    def run(argv):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = catchup.main(argv)
        except SystemExit as e:
            return None, str(e)
        return rc, buf.getvalue()
    try:
        got = _wired_outputs(run, kind)
    finally:
        catchup.catchup_fetch.resolve_target, catchup.catchup_local.render_commit, catchup.catchup_local.render_no_target = saved
    rc = {name: code for name, (code, _) in got.items()}
    out = {name: text for name, (_, text) in got.items()}
    want = {
        "commit_note_in_ja": rc["commit_focus"] == 0 and "threads" not in out["commit_focus"] and "COMMIT" in out["commit_focus"]
                             and "（指摘・CI の入力データは PR / issue のもの。commit にはない）" in out["commit_focus"],
        "commit_map_no_note": rc["commit_map"] == 0 and "入力データは PR / issue のもの" not in out["commit_map"],
        "commit_switch_full": rc["commit_switch"] == 0 and "切り替える先がない" in out["commit_switch"]
                              and "full=True" in out["commit_switch"],
        "none_note_in_ja": rc["none_map"] == 0 and "map" not in out["none_map"] and "NONE" in out["none_map"]
                           and "（地図 の入力データは PR / issue のもの。今のブランチには PR がない）" in out["none_map"],
        "none_frame_stops": rc["none_frame"] is None and "PR か commit" in out["none_frame"]
                            and "what-am-i-doing.py --frame" in out["none_frame"],
        "none_switch_note": rc["none_switch"] == 0
                            and "ブランチ: this では切り替えない（今のブランチのまま）" in out["none_switch"],
    }
    return verdict("WIRING", want, out["commit_focus"] + out["none_map"] + (out["none_frame"] or ""))


def _patch_branch_wiring(state):
    """report() の配線の試験のために、取得・切り替え・描く関数を差し替え、元の関数の組を返す。"""
    names = (("catchup_fetch", "resolve_target"), ("catchup_switch", "switch_to_branch"), ("catchup_fetch", "gh_try"),
             ("catchup_local", "render_commit"), ("catchup_page", "page_commit"), ("catchup_local", "render_no_target"),
             ("catchup_local", "render_local"), ("catchup_fetch", "plain_diff"), ("catchup_fetch", "local_slug"))
    saved = {(m, n): getattr(getattr(catchup, m), n) for m, n in names}
    saved_oid, saved_branch = catchup.localgit.commit_oid, catchup.localgit.current_branch
    catchup.catchup_fetch.resolve_target = lambda token, repo: ((None, None, None, "none") if token == "this"
                                                  else (None, None, "feat-x", "branchname"))
    catchup.catchup_switch.switch_to_branch = lambda name, cwd=None: (
        (["ブランチ feat-x: main から切り替えた"], True) if state["moved"]
        else (["ブランチ feat-x: 未コミットの変更 1 件があるので切り替えない（ローカルは main のまま）"], False))
    catchup.catchup_fetch.gh_try = lambda *args, **kw: ""
    catchup.localgit.commit_oid = lambda token, cwd=None: state["oids"].get(token)
    catchup.localgit.current_branch = lambda cwd=None: "feat-x"
    catchup.catchup_local.render_commit = lambda oid, cwd=None, frame=None, full=False: f"COMMIT {oid}"
    catchup.catchup_page.page_commit = lambda oid, cwd=None: {"local": ""}
    catchup.catchup_local.render_no_target = lambda cwd=None: "NONE"
    catchup.catchup_local.render_local = lambda *args, **kw: "LOCAL"
    catchup.catchup_fetch.plain_diff = lambda *args, **kw: ""
    catchup.catchup_fetch.local_slug = lambda cwd=None: ("o/r", "o/r")
    return saved, saved_oid, saved_branch


def _run_report():
    """ブランチ名 feat-x を --switch 付きで report() に渡し、(終了コード, 出力, 受け渡しの辞書) を返す。"""
    import argparse
    import contextlib
    import io
    a = argparse.Namespace(words=["feat-x"], repo=None, switch=True, frame=None, full=False)
    sink, buf = {}, io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = catchup.report(a, sink)
    except SystemExit as e:
        return None, str(e), sink
    return rc, buf.getvalue(), sink


@case("branch-wiring")
def _branch_wiring():
    """ブランチ名で呼んだときの report() の配線。origin にだけ在って PR も無いブランチ（移らない回）は、短い名前で
    引けない tip を origin/<名前> から引いて commit として出す（前は oid が None のまま描いて TypeError で止まった）。
    両方に無ければ例外でなく理由を言って止まる。移れた先に PR も番号も無いときは、移った行を出し「移らない」とは言わず、
    HTML のローカルのセクションにも移った行を残す（前は「this では移らない」と出て、移った行が落ちていた）。"""
    state = {"moved": False, "oids": {"refs/remotes/origin/feat-x": "OID"}}
    saved, saved_oid, saved_branch = _patch_branch_wiring(state)
    try:
        rc1, out1, _ = _run_report()
        state["oids"] = {}
        rc2, out2, _ = _run_report()
        state["moved"] = True
        rc3, out3, sink3 = _run_report()
    finally:
        for (m, n), f in saved.items():
            setattr(getattr(catchup, m), n, f)
        catchup.localgit.commit_oid, catchup.localgit.current_branch = saved_oid, saved_branch
    local3 = (sink3.get("page") or {}).get("local", "")
    want = {
        "origin_only_tip": rc1 == 0 and "COMMIT OID" in out1,
        "no_tip_stops": rc2 is None and "tip の commit が引けない" in out2,
        "moved_line": rc3 == 0 and "ブランチ feat-x: main から切り替えた" in out3 and "切り替えない" not in out3
                      and "NONE" in out3,
        "moved_in_page": local3.startswith("ブランチ feat-x: main から切り替えた") and "LOCAL" in local3,
    }
    return verdict("BRANCH_WIRING", want, out1 + out2 + out3 + local3 + str(sink3.get("error")))
