"""my-turn-prep の試験の部品: 環境の止め・止める形・差分の本文と指紋・決まりの文書・行・消した試験・作業場の名乗り・報告の照合。"""
import json
import os
import subprocess
import sys
import tempfile
import types

from my_turn_prep_fixtures import check, commit, feature, GIT, git, POSIX, PREP, skip, with_env, write


def case_env_stop():
    def body(e):
        e.base_commit(a_DOT_txt="a\n")
        head = feature(e, b_DOT_txt="b\n")
        env = e.env(CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL="haiku")
        rc, o = e.prep("7", env=env)
        check(rc == 1 and o["ok"] is False and o["stop"] == "subagent-model-env", "環境変数で止まらない %r" % o)
        check(o["message"], "message が空")
        rc, o = e.prep("7", "--headless", env=env)
        check(rc == 0 and o["ok"] and o["head"] == head, "--headless でも止まった %r" % o)
        # 空の値は止めない
        rc, o = e.prep("7", env=e.env(CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL=""))
        check(rc == 0, "空の値で止まった")
    if not POSIX:
        return skip("env-stop")
    with_env(body)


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


def _diff_body_and_fingerprints(e, st):
    """差分の本文・日本語の名のファイル・指紋。"""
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
    check(o["record"] == os.path.join(o["recordDir"], "7.json"), "record")
    check(o["diff"] == os.path.join(o["recordDir"], "%s..%s.diff" % (base[:7], head[:7])), "diff 名")
    check(o["priorDiff"] is None and o["priorHead"] is None and o["priorHeadMissing"] is False
          and o["unchanged"] is False, "prior 系の既定")
    check(o["patchId"] and len(o["patchId"]) == 40, "patchId")
    check(o["scriptPath"].replace("\\", "/").endswith("workflows/my-turn-dig.js")
          and os.path.isabs(o["scriptPath"]), "scriptPath")
    # 指紋は、変えたファイルと決まりの文書の、短い印（sha の組は args に写させない）
    check(set(o["fingerprints"]) == set(o["changed"]) | {r["path"] for r in o["rules"]}, "fingerprints の鍵 %r" % o["fingerprints"])
    check(o["fingerprints"]["a.txt"] == "moved", "指紋 a.txt（前の回が無いので moved）")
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
    st.base, st.o = base, o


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
    o = st.o
    # 使う人の git の設定（外の diff のツール・色）で差分の本文と patch-id が変わらない
    git(e.repo, "config", "diff.external", "false")
    git(e.repo, "config", "color.ui", "always")
    rc, o5 = e.prep("7")
    body5 = open(o5["diff"], encoding="utf-8").read() if rc == 0 else ""
    check(rc == 0 and o5["patchId"] == o["patchId"] and "+A2" in body5 and "\x1b[" not in body5,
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
        for step in (_diff_body_and_fingerprints, _diff_remotes, _diff_settings_and_renames):
            step(e, st)
    if not POSIX:
        return skip("diff")
    with_env(body)


def case_rules():
    def body(e):
        base = e.base_commit(CLAUDE_DOT_md="root rules\n", REVIEW_DOT_md="root review\n",
                             pkg__CLAUDE_DOT_md="pkg rules\n", pkg__x_DOT_py="x\n", other__y_DOT_py="y\n",
                             other__REVIEW_DOT_md="other review\n", pkg__AGENTS_DOT_md="pkg agents\n",
                             _DOT_claude__AGENTS_DOT_md="dot agents\n")
        feature(e, pkg__x_DOT_py="x2\n", newdir__CLAUDE_DOT_md="new rules\n", newdir__z_DOT_py="z\n")
        rc, o = e.prep("7")
        check(rc == 0, "ok でない %r" % o)
        paths = [r["path"] for r in o["rules"]]
        check(paths == ["CLAUDE.md", "REVIEW.md", ".claude/AGENTS.md", "pkg/AGENTS.md", "pkg/CLAUDE.md"],
              "rules %r" % paths)
        check(o["rules"][4]["show"] == "git show %s:pkg/CLAUDE.md" % base[:7], "show %r" % o["rules"][4])
        check(o["claudeMdChanged"] is True, "claudeMdChanged")
    if not POSIX:
        return skip("rules")
    with_env(body)


def case_lines():
    def body(e):
        e.base_commit(**{"README.md": "r\n", "src/a.py": "a\n"})
        feature(e, **{"src/a.py": "a\n1\n2\n3\n4\n", "src/new.py": "x\ny\n",
                      "tests/test_a.py": "def test_a():\n    pass\n", "docs/guide.md": "g\n",
                      ".github/workflows/ci.yml": "name: ci\n", "scripts/check-x.sh": "echo\nexit 0\n",
                      "pkg/config.toml": "a = 1\n", "package-lock.json": "{}\n", "web/app.spec.ts": "t\n"})
        rc, o = e.prep("7")
        check(rc == 0 and o["stage0Errors"] == [], "ok でない %r" % o)
        by = o["lines"]["byClass"]
        check(sorted(by) == sorted(["impl", "test", "check", "ci", "docs", "config", "generated"]), "区分の鍵 %r" % sorted(by))
        # 実装は src/a.py の 4 行と src/new.py の 2 行。試験は test_a.py の 2 行と app.spec.ts の 1 行
        want = {"impl": (6, 2), "test": (3, 2), "check": (2, 1), "ci": (1, 1), "docs": (1, 1), "config": (1, 1), "generated": (1, 1)}
        for c, (added, files) in want.items():
            check(by[c] == {"added": added, "deleted": 0, "files": files}, "区分 %s %r" % (c, by[c]))
        # 試験と検査の足した行 5 ÷ 実装の足した行 6
        check(o["lines"]["testToImpl"] == 0.83, "testToImpl %r" % o["lines"]["testToImpl"])
    if not POSIX:
        return skip("lines")
    with_env(body)

    # 実装の足した行が 0 なら null、バイナリは generated
    def body2(e):
        e.base_commit(a_DOT_txt="a\n")
        git(e.repo, "switch", "-q", "-c", "feat")
        with open(os.path.join(e.repo, "img.bin"), "wb") as f:
            f.write(b"\x00\x01\x02")
        head = commit(e.repo, "bin", **{"tests/test_a.py": "def test_a():\n    pass\n"})
        e.set_gh(head)
        rc, o = e.prep("7")
        check(o["lines"]["testToImpl"] is None, "impl が 0 のとき null %r" % o["lines"])
        check(o["lines"]["byClass"]["generated"]["files"] == 1 and o["lines"]["byClass"]["generated"]["added"] == 0,
              "バイナリ %r" % o["lines"]["byClass"]["generated"])
    with_env(body2)


def case_deleted_tests():
    def body(e):
        e.base_commit(**{
            "tests/test_a.py": "def test_one():\n    pass\n\ndef test_two():\n    pass\n\ndef test_dup():\n    pass\n\ndef test_dup():\n    pass\n",
            "web/a.test.js": "it('keeps', () => {})\nit(\"goes away\", () => {})\ntest(`tpl`, () => {})\n",
            "tests/old_test.go": "package x\nfunc TestGone(t *testing.T) {}\n",
            "tests/whole_test.py": "def test_whole():\n    pass\n",
            "tests/spec_test.rb": "it 'x' do\nend\n",
            "src/impl.py": "def test_not_a_test_file():\n    pass\n"})
        git(e.repo, "switch", "-q", "-c", "feat")
        git(e.repo, "rm", "-q", "tests/whole_test.py")
        write(e.repo, "tests/test_a.py", "def test_one():\n    pass\n\ndef test_dup():\n    pass\n")
        write(e.repo, "web/a.test.js", "it('keeps', () => {})\n")
        write(e.repo, "tests/old_test.go", "package x\n")
        write(e.repo, "tests/spec_test.rb", "it 'x' do\nend\n# touched\n")
        write(e.repo, "src/impl.py", "x = 1\n")
        head = commit(e.repo, "drop tests")
        e.set_gh(head)
        rc, o = e.prep("7")
        check(rc == 0 and o["stage0Errors"] == [], "ok でない %r" % o)
        d = o["deletedTests"]
        check(d["files"] == ["tests/whole_test.py"], "ファイルごと %r" % d["files"])
        got = sorted((n["path"], n["name"]) for n in d["names"])
        want = sorted([("tests/test_a.py", "test_two"), ("tests/test_a.py", "test_dup"), ("web/a.test.js", "goes away"),
                       ("web/a.test.js", "tpl"), ("tests/old_test.go", "TestGone"), ("tests/whole_test.py", "test_whole")])
        check(got == want, "消えた名前 %r" % got)
        check(d["uncounted"] == ["tests/spec_test.rb"], "数えられない %r" % d["uncounted"])
    if not POSIX:
        return skip("deleted-tests")
    with_env(body)


def case_rules_wide():
    def body(e):
        base = e.base_commit(**{
            "CONTRIBUTING.md": "c\n", "docs/adr/0001-x.md": "adr\n", "pkg/sub/ARCHITECTURE.md": "arch\n",
            "pkg/DECISIONS.md": "d\n", "pkg/sub/x.py": "x\n", "other/CONTRIBUTING.md": "other\n",
            "docs/ledger.md": "not a root or ancestor folder\n", "台帳.md": "l\n", "pkg/sub/notes.md": "n\n",
            "decisions/d1.md": "d1\n", "src/adr/z.md": "not an adr folder\n"})
        feature(e, **{"pkg/sub/x.py": "x2\n"})
        rc, o = e.prep("7")
        check(rc == 0 and o["stage0Errors"] == [] and o["rulesCut"] == 0, "ok でない %r" % o)
        paths = [r["path"] for r in o["rules"]]
        for p in ("CONTRIBUTING.md", "docs/adr/0001-x.md", "pkg/sub/ARCHITECTURE.md", "pkg/DECISIONS.md", "台帳.md", "decisions/d1.md"):
            check(p in paths, "%s が決まりに無い %r" % (p, paths))
        for p in ("other/CONTRIBUTING.md", "docs/ledger.md", "src/adr/z.md", "pkg/sub/notes.md"):
            check(p not in paths, "%s を拾った %r" % (p, paths))
        item = [r for r in o["rules"] if r["path"] == "docs/adr/0001-x.md"][0]
        check(item["show"] == "git show %s:docs/adr/0001-x.md" % base[:7], "show %r" % item)
    if not POSIX:
        return skip("rules-wide")
    with_env(body)

    # 足す物は 40 件で切り、外した数を rulesCut に出す
    def body2(e):
        e.base_commit(**{"docs/adr/%03d.md" % i: "a\n" for i in range(45)}, **{"a.txt": "a\n"})
        feature(e, **{"a.txt": "b\n"})
        rc, o = e.prep("7")
        check(len(o["rules"]) == 40 and o["rulesCut"] == 5, "上限 %d %r" % (len(o["rules"]), o["rulesCut"]))
    with_env(body2)


def case_identity():
    def body(e):
        e.base_commit(a_DOT_txt="a\n")
        feature(e, **{".github/workflows/ci.yml": "name: ci\non: push\npermissions:\n  id-token: write\njobs:\n  b:\n    steps:\n      - run: echo ${{ secrets.DEPLOY_KEY }}\n",
                      "src/app.py": "x = 1\nAPI_TOKEN = os.environ['MY_API_TOKEN']\n",
                      "infra/main.tf": 'resource "aws_iam_role" "r" {}\n', "k8s/r.yaml": "kind: ClusterRoleBinding\n",
                      "README.md": "plain text\n"})
        rc, o = e.prep("7")
        check(rc == 0 and o["stage0Errors"] == [] and o["identitySignalsCut"] == 0, "ok でない %r" % o)
        got = {(s["path"], s["line"]): s["text"] for s in o["identitySignals"]}
        wf = ".github/workflows/ci.yml"
        check(got.get((wf, 3)) == "permissions:", "permissions: %r" % got)
        check((wf, 4) in got and (wf, 8) in got, "id-token・secrets %r" % got)
        check(got.get(("src/app.py", 2), "").startswith("API_TOKEN"), "設定の名前 %r" % got)
        check(("infra/main.tf", 1) in got and ("k8s/r.yaml", 1) in got, "IAM・role %r" % got)
        check(not any(p == "README.md" or (p == "src/app.py" and n == 1) for p, n in got), "余計な行 %r" % got)
    if not POSIX:
        return skip("identity")
    with_env(body)

    # 上限 50 で切り、外した数を出す
    def body2(e):
        e.base_commit(a_DOT_txt="a\n")
        feature(e, **{"s.py": "".join("T%d_TOKEN = 1\n" % i for i in range(55))})
        rc, o = e.prep("7")
        check(len(o["identitySignals"]) == 50 and o["identitySignalsCut"] == 5, "上限 %r" % o["identitySignalsCut"])
    with_env(body2)


def run_prep(*args):
    """my-turn-prep.py を引数だけで打つ（cwd と環境はこの試験の物のまま）→ (終了の値, 標準出力, 標準エラー)。"""
    r = subprocess.run([sys.executable, PREP, *args], capture_output=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout, r.stderr


def case_check_report():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        def files(rec, report):
            rp, mp = os.path.join(tmp, "rec.json"), os.path.join(tmp, "report.md")
            with open(rp, "w", encoding="utf-8") as f:
                json.dump(rec, f)
            with open(mp, "w", encoding="utf-8") as f:
                f.write(report)
            return rp, mp
        ledger = [
            {"id": "L1", "route": "draft", "into": "", "locations": [{"path": "src/a.py", "line": 10, "quote": "q"},
                                                                    {"path": "src/b.py", "line": 7, "quote": "q"}]},
            {"id": "L2", "route": "report", "into": "", "locations": [{"path": "src/c.py", "line": 3, "quote": "q"}]},
            {"id": "L12", "route": "drop", "into": "", "locations": []},
        ]
        rec = {"version": 3, "ledger": ledger}
        # 全部在る（L2 の場所は下書きでないので要らない）
        rp, mp = files(rec, "L1: src/a.py:10 と src/b.py:7\nL2 は報告\nL12 は捨てた\n")
        rc, out, _ = run_prep("--check-report", rp, mp)
        o = json.loads(out)
        check(rc == 0 and o == {"ok": True, "items": 3, "missingIds": [], "missingLocations": []}, "全部在る %r" % o)
        # id が欠ける（L1 は L12 の頭の一致では数えない）。行が 100 なら 10 は当たらない
        rp, mp = files(rec, "L12 だけ。src/a.py:100 と src/b.py:7\nL2\n")
        rc, out, _ = run_prep("--check-report", rp, mp)
        o = json.loads(out)
        check(rc == 1 and o["ok"] is False and o["missingIds"] == ["L1"]
              and o["missingLocations"] == [{"id": "L1", "at": "src/a.py:10"}], "欠け %r" % o)
        # 下書きの場所が欠ける
        rp, mp = files(rec, "L1 L2 L12 src/a.py:10\n")
        rc, out, _ = run_prep("--check-report", rp, mp)
        o = json.loads(out)
        check(rc == 1 and o["missingIds"] == [] and o["missingLocations"] == [{"id": "L1", "at": "src/b.py:7"}], "場所の欠け %r" % o)
        # 版違い・台帳なし・台帳が一覧でない・報告が無い
        for bad in ({"version": 2, "ledger": ledger}, {"version": 3}, {"version": 3, "ledger": "x"}):
            rp, mp = files(bad, "L1\n")
            rc, out, err = run_prep("--check-report", rp, mp)
            check(rc == 2 and out == "" and err.strip(), "不正な記録 %r rc=%s err=%r" % (bad, rc, err))
        rp, mp = files(rec, "x")
        rc, out, err = run_prep("--check-report", rp, os.path.join(tmp, "none.md"))
        check(rc == 2 and err.strip(), "報告が無い rc=%s" % rc)
        # Workflow の出力の包みも読める
        rp, mp = files({"summary": "s", "result": rec}, "L1 L2 L12 src/a.py:10 src/b.py:7")
        rc, out, _ = run_prep("--check-report", rp, mp)
        check(rc == 0, "出力の包みを読めない rc=%s %r" % (rc, out))
        # 排他: PR の番号と同時には使えない
        rc, out, err = run_prep("7", "--check-report", rp, mp)
        check(rc == 2, "排他 rc=%s" % rc)
