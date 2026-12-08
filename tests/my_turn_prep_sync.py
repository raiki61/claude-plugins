"""my-turn-prep の試験の部品: ローカルのブランチを PR の先頭へそろえる（--sync）と、書き換えた base。"""
import json
import os
import subprocess
import sys
import types

from my_turn_prep_fixtures import check, commit, GIT, git, POSIX, PREP, skip, with_env, write


def _sync_moves(e, st):
    """ローカルのブランチを PR の先頭へ進める形（先頭に居る・遅れている・先頭の commit がローカルに無い）。"""
    base = e.base_commit(a_DOT_txt="a\n")
    git(e.repo, "switch", "-q", "-c", "feat")
    c1 = commit(e.repo, "c1", b_DOT_txt="1\n")
    c2 = commit(e.repo, "c2", b_DOT_txt="2\n")
    git(e.repo, "push", "-q", "origin", "feat", "feat:refs/pull/7/head")

    def gh(head, ref="feat", cross=False, owner="o"):
        e.set_gh(head, raw=json.dumps({"headRefOid": head, "baseRefName": "main", "headRefName": ref,
                                       "isCrossRepository": cross, "headRepository": {"name": "r"},
                                       "headRepositoryOwner": {"login": owner},
                                       "url": "https://github.com/o/r/pull/7"}))

    def at():
        return git(e.repo, "rev-parse", "HEAD")

    def sync():
        return e.prep("--sync", "7")

    # 既に先頭に居る: 動かさない
    gh(c2)
    rc, o = sync()
    check(rc == 0 and o["ok"] and o["synced"] is False and o["head"] == c2, "同じ head %r" % o)
    # 遅れているだけで、先頭の commit がローカルに在る（PR #2574 の形）: 進める
    git(e.repo, "reset", "-q", "--hard", c1)
    rc, o = sync()
    check(rc == 0 and o["synced"] is True and o["from"] == c1 and o["head"] == c2 and o["commits"] == 1
          and o["branch"] == "feat" and at() == c2, "遅れ（ローカルに在る） %r" % o)
    # 先頭の commit がローカルに無い: base の remote の refs/pull/7/head から取って進める
    other = os.path.join(e.tmp, "other")
    subprocess.run([*GIT, "clone", "-q", "-b", "feat", e.origin, other], check=True, capture_output=True)
    c3 = commit(other, "c3", b_DOT_txt="3\n")
    git(other, "push", "-q", "origin", "feat", "feat:refs/pull/7/head")
    gh(c3)
    rc, o = sync()
    check(rc == 0 and o["synced"] is True and o["head"] == c3 and at() == c3, "遅れ（取ってくる） %r" % o)
    st.at, st.base, st.c2, st.c3, st.gh, st.sync = at, base, c2, c3, gh, sync


def _sync_stays(e, st):
    """動かさない形（未コミットの変更・別のブランチ・detached・先に進んだ・fork）と、PR の番号との排他。"""
    c2, sync, at, base, c3, gh = st.c2, st.sync, st.at, st.base, st.c3, st.gh
    # 追跡ファイルに未コミットの変更: 動かさない
    git(e.repo, "reset", "-q", "--hard", c2)
    write(e.repo, "a.txt", "changed\n")
    rc, o = sync()
    check(rc == 1 and o["stop"] == "dirty" and at() == c2, "未コミット %r" % o)
    git(e.repo, "checkout", "-q", "--", "a.txt")
    # 別のブランチ（main は PR の先頭の祖先だが、PR のブランチではない）: 動かさず /catchup を案内する
    git(e.repo, "switch", "-q", "main")
    rc, o = sync()
    check(rc == 1 and o["stop"] == "not-pr-branch" and "/catchup 7" in o["message"] and at() == base, "別のブランチ %r" % o)
    # detached: 動かさない
    git(e.repo, "switch", "-q", "--detach", c2)
    rc, o = sync()
    check(rc == 1 and o["stop"] == "not-pr-branch" and at() == c2, "detached %r" % o)
    # ローカルのブランチが先に進んでいる・分かれている: 動かさない
    git(e.repo, "switch", "-q", "feat")
    git(e.repo, "reset", "-q", "--hard", c3)
    c4 = commit(e.repo, "c4", d_DOT_txt="4\n")
    rc, o = sync()
    check(rc == 1 and o["stop"] == "ahead" and at() == c4, "先に進んでいる %r" % o)
    git(e.repo, "reset", "-q", "--hard", c2)
    c5 = commit(e.repo, "c5", d_DOT_txt="5\n")
    rc, o = sync()
    check(rc == 1 and o["stop"] == "diverged" and at() == c5, "分かれている %r" % o)
    # fork の PR で head の名前が main: ローカルの main は名前が同じでも PR のブランチと見ない
    git(e.repo, "switch", "-q", "main")
    gh(c3, ref="main", cross=True, owner="f")
    rc, o = sync()
    check(rc == 1 and o["stop"] == "not-pr-branch" and at() == base, "fork の main %r" % o)
    # fork の PR を base の refs/pull/7/head で追跡するブランチ（gh pr checkout の形）: 進める
    up = os.path.join(e.tmp, "o", "r.git")
    subprocess.run([*GIT, "clone", "-q", "--bare", e.origin, up], check=True, capture_output=True)
    git(e.repo, "remote", "add", "up", up)
    git(e.repo, "switch", "-q", "-c", "pr7", c2)
    git(e.repo, "config", "branch.pr7.remote", "up")
    git(e.repo, "config", "branch.pr7.merge", "refs/pull/7/head")
    rc, o = sync()
    check(rc == 0 and o["synced"] is True and o["branch"] == "pr7" and at() == c3, "fork の追跡 %r" % o)
    # 排他: PR の番号と同時には使えない
    r = subprocess.run([sys.executable, PREP, "7", "--sync", "7"], cwd=e.repo, env=e.env(), capture_output=True)
    check(r.returncode == 2, "排他が 2 でない")


def case_sync():
    """--sync: PR のブランチに居て遅れているだけなら PR の先頭まで fast-forward し、それ以外はローカルのブランチを動かさずに止まる。"""
    def body(e):
        st = types.SimpleNamespace()   # 段から後ろの段へ渡す値
        for step in (_sync_moves, _sync_stays):
            step(e, st)
    if not POSIX:
        return skip("sync")
    with_env(body)


def case_rewritten_base():
    """取り込み先のブランチが書き換わった PR（guided-resolver の #2653）: 取り込み先の前の版の commit を範囲に入れない。"""
    def body(e):
        e.base_commit(a_DOT_txt="a\n")
        git(e.repo, "switch", "-q", "-c", "stack")
        s1 = commit(e.repo, "s1", s_DOT_txt="s\n")
        git(e.repo, "push", "-q", "origin", "stack")
        git(e.repo, "switch", "-q", "-c", "feat")
        f1 = commit(e.repo, "f1", f_DOT_txt="f\n")
        e.set_gh(f1, base="stack")
        # 書き換わる前: merge-base のまま、訳は空
        rc, o = e.prep("7")
        check(rc == 0 and o["base"] == s1 and o["baseNote"] == "" and o["changed"] == ["f.txt"], "書き換わる前 %r" % o)
        # main が進み、取り込み先を main に rebase して force push する（s1 は同じ変更の別の commit になる）
        git(e.repo, "switch", "-q", "main")
        m2 = commit(e.repo, "m2", a_DOT_txt="a2\n")
        git(e.repo, "push", "-q", "origin", "main")
        git(e.repo, "switch", "-q", "stack")
        git(e.repo, "rebase", "-q", "main")
        git(e.repo, "push", "-q", "-f", "origin", "stack")
        git(e.repo, "switch", "-q", "feat")
        rc, o = e.prep("7")
        check(rc == 0 and o["base"] == s1 and o["changed"] == ["f.txt"] and o["commits"] == [f1] and s1[:7] in o["baseNote"],
              "書き換わった取り込み先の前の版の commit が範囲に載った %r" % o)
        # PR のブランチが main を merge で取り込んだ後: 前の版の先頭に同じ物を merge した commit を始まりにする
        git(e.repo, "merge", "-q", "--no-edit", m2)
        mg = git(e.repo, "rev-parse", "HEAD")
        f2 = commit(e.repo, "f2", g_DOT_txt="g\n")
        e.set_gh(f2, base="stack")
        rc, o = e.prep("7")
        made = o.get("base")
        check(rc == 0 and isinstance(made, str) and made not in (s1, m2) and sorted(o["changed"]) == ["f.txt", "g.txt"]
              and sorted(o["commits"]) == sorted([f1, mg, f2]) and s1[:7] in o["baseNote"] and made[:7] in o["baseNote"],
              "merge の後に、取り込み先の前の版と main の変更が範囲に載った %r" % o)
        check(git(e.repo, "rev-parse", made + "^1") == s1 and git(e.repo, "rev-parse", made + "^2") == m2,
              "作った始まりの親が、前の版の先頭と取り込んだ物でない")
        rc, o2 = e.prep("7")
        check(rc == 0 and o2["base"] == made, "同じ先頭から作った始まりが回ごとに変わる %r" % o2)
        # PR 自身の commit が、取り込み先の前の版の commit の下に混ざる（先頭から続かない）: merge-base のままにし、訳を書く
        git(e.repo, "switch", "-q", "-c", "mixed", "origin/main")
        x1 = commit(e.repo, "x1", x_DOT_txt="x\n")
        git(e.repo, "cherry-pick", s1)  # cherry-pick には -q が無い（git 2.43 は使い方の誤りの 129 で止まる）
        x2 = commit(e.repo, "x2", y_DOT_txt="y\n")
        e.set_gh(x2, base="stack")
        rc, o = e.prep("7")
        mb = git(e.repo, "merge-base", "origin/stack", "HEAD")
        check(rc == 0 and o["base"] == mb and x1 in o["commits"] and o["baseNote"] != "", "混ざった形 %r" % o)
    if not POSIX:
        return skip("rewritten-base")
    with_env(body)
