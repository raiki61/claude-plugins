"""my-turn-prep の試験の部品: 止める形と、差分の本文。"""
import os
import subprocess
import sys
import types

from my_turn_prep_fixtures import check, commit, feature, GIT, git, POSIX, PREP, skip, with_env


def case_stops():
    def body(e):
        base = e.base_commit(a_DOT_txt="a\n")
        head = feature(e, b_DOT_txt="b\n")
        # head の不一致
        e.set_gh("0" * 40)
        rc, o = e.prep("7")
        check(rc == 1 and o["stop"] == "head-mismatch" and "--sync 7" in o["message"], "head-mismatch %r" % o)
        # gh の失敗・読めない答え
        e.set_gh(head, raw="not json")
        rc, o = e.prep("7")
        check(rc == 1 and o["stop"] == "gh-failed", "gh-failed(junk) %r" % o)
        rc, o = e.prep("7", env=e.env(FAKE_GH_RC="1"))
        check(rc == 1 and o["stop"] == "gh-failed", "gh-failed(rc) %r" % o)
        e.set_gh(head)
        # 空の範囲: base と同じ commit に居る
        git(e.repo, "switch", "-q", "main")
        e.set_gh(base)
        rc, o = e.prep("7")
        check(rc == 1 and o["stop"] == "empty-range", "empty-range %r" % o)
        # fetch の失敗: origin の向き先を無い所へ
        git(e.repo, "switch", "-q", "feat")
        e.set_gh(head)
        git(e.repo, "remote", "set-url", "origin", os.path.join(e.tmp, "nowhere.git"))
        rc, o = e.prep("7")
        check(rc == 1 and o["stop"] == "fetch-failed", "fetch-failed %r" % o)
        git(e.repo, "remote", "set-url", "origin", e.origin)
        # 共通の祖先なし: 履歴の別の孤児ブランチ
        git(e.repo, "switch", "-q", "--orphan", "lone")
        h2 = commit(e.repo, "lone", z_DOT_txt="z\n")
        e.set_gh(h2)
        rc, o = e.prep("7")
        check(rc == 1 and o["stop"] == "no-merge-base", "no-merge-base %r" % o)
        # 使い方の誤りは 2
        r = subprocess.run([sys.executable, PREP], cwd=e.repo, env=e.env(), capture_output=True)
        check(r.returncode == 2, "引数なしが 2 でない")
    if not POSIX:
        return skip("stops")
    with_env(body)


def _diff_body(e, st):
    """差分の本文・日本語の名のファイル。"""
    base = e.base_commit(a_DOT_txt="a\n", yarn_DOT_lock="lock0\n", sub__c_DOT_txt="c\n")
    git(e.repo, "switch", "-q", "-c", "feat")
    c1 = commit(e.repo, "first", a_DOT_txt="a\nA2\n", yarn_DOT_lock="lock1\nlock2\n")
    # 日本語の名のファイル: 差分のファイルの stat と本文の見出しも、変えたファイルの一覧と同じ綴りで載る
    head = commit(e.repo, "second", sub__d_DOT_txt="d\n", Cargo_DOT_lock="cargo\n", 設計_DOT_md="j\n")
    e.set_gh(head)
    rc, o = e.prep("7")
    check(rc == 0 and o["ok"], "ok でない %r" % o)
    check(o["pr"] == 7 and o["repo"] == "o/r" and o["baseRef"] == "main", "pr/repo/baseRef %r" % o)
    check(o["base"] == base and o["head"] == head, "base/head")
    check(o["base7"] == base[:7] and o["head7"] == head[:7], "7 桁")
    check(o["commits"] == [c1, head], "commits %r" % o["commits"])
    check(o["changed"] == sorted(["Cargo.lock", "a.txt", "sub/d.txt", "yarn.lock", "設計.md"]), "changed %r" % o["changed"])
    check(sorted(o["excluded"]) == ["Cargo.lock", "yarn.lock"], "excluded %r" % o["excluded"])
    check(o["stat"].strip().startswith("5 files changed"), "stat %r" % o["stat"])
    common = os.path.abspath(os.path.join(e.repo, git(e.repo, "rev-parse", "--git-common-dir")))
    want_dir = os.path.join(common, "attention", "my-turn")
    check(os.path.realpath(o["recordDir"]) == os.path.realpath(want_dir), "recordDir %r" % o["recordDir"])
    check(o["diff"] == os.path.join(o["recordDir"], "%s..%s.diff" % (base[:7], head[:7])), "diff 名")
    text = open(o["diff"], encoding="utf-8").read()
    i_c, i_s, i_d = text.index("# commits "), text.index("# stat\n"), text.index("# diff -U10 (lock files left out: ")
    check(i_c == 0 and i_c < i_s < i_d, "見出しの順")
    check(text.startswith("# commits %s..%s\n" % (base[:7], head[:7])), "commits 見出し")
    check("%s second" % head in text and "%s first" % c1 in text, "log の行")
    check(text.index("first") < text.index("second"), "log が古い順でない")
    check("left out: Cargo.lock, yarn.lock)" in text or "left out: yarn.lock, Cargo.lock)" in text, "除外の一覧")
    stat, body_ = text[i_s:i_d], text[i_d:]
    check("yarn.lock" in stat and "Cargo.lock" in stat, "lock が stat に無い")
    check("lock2" not in body_ and "cargo" not in body_, "lock の本文が残った")
    check("+A2" in body_ and "+d" in body_, "本文に通常の差分が無い")
    jp = "設計.md"  # 比べるのはファイルの名前（機械の値）で、人の文ではない
    check(jp in stat and "diff --git a/%s b/%s" % (jp, jp) in body_ and "\\350" not in text, "日本語の path が書き換わった")
    st.base, st.o, st.body = base, o, body_


def _diff_remotes(e, st):
    """下位のディレクトリで打つ形と、PR のリポジトリを指す remote の選び方。"""
    o, base = st.o, st.base
    # 下位のディレクトリで打っても、本文はリポジトリ全体の差分で、lock も外れる
    rc, o2 = e.prep("7", cwd=os.path.join(e.repo, "sub"))
    body2 = open(o2["diff"], encoding="utf-8").read().split("# diff -U10 ", 1)[1]
    check(rc == 0 and "+A2" in body2 and "+d" in body2 and "lock2" not in body2, "下位のディレクトリで本文が欠けた")
    # PR のリポジトリ（o/r）を指す remote が無ければ origin で、見つからなかったと返す
    check(o["remote"] == "origin" and o["remoteMatched"] is False, "remote の既定 %r" % o.get("remote"))
    # push の URL だけが o/r を指す remote は選ばない（base は fetch の側から取る）
    git(e.repo, "remote", "set-url", "--push", "origin", "https://example.com/o/r.git")
    rc, o_push = e.prep("7")
    check(rc == 0 and o_push["remoteMatched"] is False, "push の URL で選んだ %r" % o_push.get("remoteMatched"))
    # fork の作業場: origin は別で、upstream が o/r を指す → upstream の base で範囲を取る
    up = os.path.join(e.tmp, "o", "r.git")
    subprocess.run([*GIT, "clone", "-q", "--bare", e.origin, up], check=True)
    git(e.repo, "remote", "add", "upstream", up)
    rc, o3 = e.prep("7")
    check(rc == 0 and o3["remote"] == "upstream" and o3["remoteMatched"] is True and o3["base"] == base,
          "upstream の remote %r" % {k: o3.get(k) for k in ("remote", "remoteMatched", "base")})
    # 狭い fetch の設定（upstream/main を追わない）でも、refspec を明示するので upstream/main が取れる
    git(e.repo, "config", "remote.upstream.fetch", "+refs/heads/none:refs/remotes/upstream/none")
    git(e.repo, "update-ref", "-d", "refs/remotes/upstream/main")
    rc, o4 = e.prep("7")
    check(rc == 0 and o4["ok"] and o4["base"] == base, "狭い fetch の設定 %r" % o4)


def _diff_settings_and_renames(e, st):
    """使う人の git の設定・lock file の名前の変更・改行の字だけの直し。"""
    # 使う人の git の設定（外の diff のツール・色）で差分の本文が変わらない
    git(e.repo, "config", "diff.external", "false")
    git(e.repo, "config", "color.ui", "always")
    rc, o5 = e.prep("7")
    body5 = open(o5["diff"], encoding="utf-8").read() if rc == 0 else ""
    check(rc == 0 and body5.split("# diff -U10 ", 1)[1] == st.body.split("# diff -U10 ", 1)[1] and "\x1b[" not in body5,
          "git の設定で差分が変わった %r" % o5)
    # lock file の名前を変えた（中身は base と同じ）: 古い path の削除も本文から外れる
    os.remove(os.path.join(e.repo, "yarn.lock"))
    moved = commit(e.repo, "move lock", app__yarn_DOT_lock="lock0\n")
    e.set_gh(moved)
    rc, o6 = e.prep("7")
    body6 = open(o6["diff"], encoding="utf-8").read().split("# diff -U10 ", 1)[1] if rc == 0 else ""
    check(rc == 0 and sorted(o6["excluded"]) == ["Cargo.lock", "app/yarn.lock", "yarn.lock"] and "lock0" not in body6,
          "名前を変えた lock file %r" % o6.get("excluded"))
    # 改行の字だけの直し（LF→CRLF）も本文に載る（テキストの読みは \r\n を \n に変え、- と + が同じ行に見える）
    crlf = commit(e.repo, "crlf", sub__d_DOT_txt="d\r\n")
    e.set_gh(crlf)
    rc, o7 = e.prep("7")
    with open(o7["diff"], encoding="utf-8", newline="") as f:
        body7 = f.read().split("# diff -U10 ", 1)[1] if rc == 0 else ""
    check(rc == 0 and "+d\r\n" in body7, "CRLF の直しが本文から消えた %r" % body7[-200:])


def case_diff():
    def body(e):
        st = types.SimpleNamespace()   # 段から後ろの段へ渡す値
        for step in (_diff_body, _diff_remotes, _diff_settings_and_renames):
            step(e, st)
    if not POSIX:
        return skip("diff")
    with_env(body)
