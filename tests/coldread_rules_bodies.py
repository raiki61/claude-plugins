"""投稿の前のゲートの、コマンドを読む決まりの試験の部品: 本文の読み(ヒアドキュメントの盾・graphql の query と mutation の変数・$'…'・単一引用の中の $)、画面を引く場所と古い本文、
モデルの別名、閉じる語のリダイレクト、長さの上限、控えと覚えた判定、置換の中の引用と gh と、外と同じ読み方。"""
import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from typing import Any

from coldread_rules_fixtures import (
    BODY, branch_run, check, digest, fake_screen, g, GATE, git, M, patched, posting_bodies, put, ROOT, rule, run_main, sh_path, WORK,
)
from typed_fakes import swap
import coldread_normalize   # 上の部品が、試すゲートの隣の置き場を sys.path に足した後に読む
import coldread_reader
import coldread_screen



# ヒアドキュメントの盾は引用の外の << だけに掛ける
@rule
def heredoc_shield_applies_only_outside_quotes() -> None:
    cands, blk, _ = posting_bodies("gh pr comment 1 --body $'Run this:\\ncat <<EOF\\nUNSEEN\\nEOF\\nThen.'", WORK)
    check(any("UNSEEN" in c and "__HEREDOC" not in c for c in cands), "$'…' の中の <<EOF を盾にした: %r %r" % (cands, blk))
    cands, blk, _ = posting_bodies('gh pr comment 1 --body "Run:\npython3 - <<\'PY\'\nprint(1)\nPY\ndone"', WORK)
    check(any("print(1)" in c and "__HEREDOC" not in c for c in cands), "\"…\" の中の <<'PY' を盾にした: %r %r" % (cands, blk))



# graphql の query を読めなければ止める
@rule
def unreadable_graphql_query_is_stopped() -> None:
    for cmd in ('gh api graphql -f query="$Q"', 'gh api graphql -f query="$(cat q.graphql)"',
                "gh api graphql -F query=@/no/such.graphql"):
        _, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "読めない query を通した: %s" % cmd)



# mutation の本文の変数も本文の旗と同じ決まりで読む
@rule
def mutation_variables_are_read_like_body_flags() -> None:
    for cmd in ("gh api graphql -f query='%s' -f b=\"$(cat f)\"" % M, "gh api graphql -f query='%s' -f b=\"$B\"" % M,
                "gh api graphql -f query='%s' -F b=@-" % M):
        cands, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "読めない本文の変数を字のまま渡した: %s → %r" % (cmd, cands))
    cands, blk, _ = posting_bodies("gh api graphql -f query='%s' -F b=@- <<'EOF'\nthe body\nEOF\n" % M, WORK)
    check(any("the body" in c for c in cands) and not blk, "-F b=@- のヒアドキュメントを読まない: %r %r" % (cands, blk))



# $'…' は開いて読む。開いた中の置換は止める。ふつうの $'…\n…' は今までどおり通す
@rule
def ansi_c_quotes_are_opened_and_read() -> None:
    _, blk, _ = posting_bodies("gh pr comment 1 --body $'\\''\"$(cat x)\"\\'", WORK)
    check(bool(blk), "$'…' を閉じた後の \"$(cat x)\" を通した")
    cands, blk, _ = posting_bodies("gh pr comment 1 --body $'line1\\nline2'", WORK)
    check(cands == ["line1\nline2"] and not blk, "ふつうの $'…' を開かない・止めた: %r %r" % (cands, blk))



# 単引用の中の $ は、その名前の変数だけを読めない物にする
@rule
def single_quoted_dollar_marks_only_that_variable_unreadable() -> None:
    cmd = "D=/; find \"$D\" -name 'x$'"
    norm, bodies = g.prepare(cmd)
    tokens = g.tokenize(norm)
    cmds = g.split_commands(tokens)
    files = g.BodyFiles(cmds, WORK, bodies, norm, tokens)
    files.at(len(cmds) - 1, [])
    check(files.var("$D") == "/", "単引用の $ 1 つで $D まで読まなくなった: %r" % files.var("$D"))
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "gates", "hooks", "search-gate.py")],
                          input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": WORK}),
                          capture_output=True, text=True, encoding="utf-8", timeout=60,
                          env=dict(os.environ, CLAUDE_CONFIG_DIR=os.path.join(WORK, "cfg")))
    if GATE == os.path.join(ROOT, "gates", "hooks", "coldread-gate.py"):   # searchgate は隣の本体を読むので、本体を差し替えた回は見ない
        check('"deny"' in proc.stdout, "searchgate が find \"$D\"(D=/)を通した: %r" % proc.stdout[:200])



# 画面は gh が走る場所(前の cd)で引き、場所が読めなければ引かない
@rule
def screen_is_fetched_where_gh_runs() -> None:
    a, b = sh_path("a"), sh_path("b")
    def sep(place: str | None) -> str | None:
        """Windows ではゲートが \\ で区切って返しうる"""
        return place.replace("/", "\\") if place and os.name == "nt" else place
    os.makedirs(a, exist_ok=True)
    os.makedirs(b, exist_ok=True)
    for cmd, want in (("cd %s && gh issue comment 1 --body '%s'" % (b, BODY), [b]),
                      ("cd \"$X\" && gh issue comment 1 --body '%s'" % BODY, []),
                      ("gh issue comment 1 --body '%s'" % BODY, [a])):
        log: list[str | None] = []
        with swap(g, coldread_screen.Screen)(fake_screen(log, None)):
            run_main(cmd, a)
        check([sep(x) for x in log] == [sep(x) for x in want], "画面を引いた場所 %r(欲しいのは %r): %s" % (log, want, cmd[:40]))



# 本文を置き換える投稿では、古い本文を画面に置かない
@rule
def replacing_post_does_not_show_the_old_body() -> None:
    for cmd, old_shown in (("gh issue edit 5 -b '%s'" % BODY, False),
                           ("gh pr edit 5 --body '%s'" % BODY, False),
                           ("gh api -X PATCH repos/o/r/issues/5 -f body='%s'" % BODY, False),
                           ("gh issue comment 5 --body '%s'" % BODY, True)):
        log: list[str | None] = []
        with swap(g, coldread_screen.Screen)(fake_screen(log)):
            screen, out = run_main(cmd, WORK)
        ok = screen is not None and "TITLE_MARK" in screen and ("OLD_BODY_MARK" in screen) == old_shown
        check(ok, "画面の古い本文(置くのは %s): %r %r %s" % (old_shown, screen, out[:200], cmd[:40]))



# Claude Code のモデルの別名は読み替えでない
@rule
def model_aliases_are_not_rewrites() -> None:
    for v in ("haiku", "opus", "Sonnet", "fable", "opusplan", "default", "best", "inherit", "opus[1m]", "SONNET[1M]"):
        check(not g.model_redirected({"CLAUDE_CODE_SUBAGENT_MODEL": v}), "別名 %s を読み替えと見た" % v)
    for v in ("gpt-6.1-sol", "glm", "haikus", "opus-x"):
        check(g.model_redirected({"ANTHROPIC_MODEL": v}), "%s を読み替えと見なかった" % v)



# 複合コマンドを閉じる語のリダイレクトは写しに分けない(git の差で拾わせる)
@rule
def redirects_of_compound_closers_are_not_copies() -> None:
    for cmd, name in (("{ echo '# x'; echo y; } > notes.md", "notes.md"),
                      ("for i in 1; do echo a; done > x.md", "x.md"),
                      ("if true; then echo a; fi > y.md", "y.md"),
                      ("case a in a) echo a;; esac > z.md", "z.md")):
        _, copied, _ = g._written_by_command(cmd, WORK)
        check(not any(p.endswith(name) for p in copied), "閉じる語のリダイレクトを写しに分けた: %s" % cmd)
    _, copied, _ = g._written_by_command("git log > log.md", WORK)
    check(any(p.endswith("log.md") for p in copied), "ふつうのコマンドの出力の写しを拾わなくなった")



# 長さの上限は前処理より前に見て、前処理は 1 回だけ回す
@rule
def length_limit_is_checked_before_preprocessing_once() -> None:
    calls: list[int] = []
    real = coldread_normalize.prepare

    def counting(command: str) -> tuple[str | None, list[str]]:
        calls.append(len(command))
        if len(command) > g.MAX_LEN:
            raise AssertionError("上限を超えたコマンドを前処理した")
        return real(command)
    counted, no_screen = swap(g, real), swap(g, coldread_screen.Screen)
    with counted(counting), patched(MAX_LEN=300), no_screen(fake_screen([], None)):
        long_cmd = "gh issue comment 1 --body '%s'" % ("x" * 400)
        _, out = run_main(long_cmd)
        # 前処理より後の止め方なら calls が残る。止めた理由には長さと上限の数を添える(文の言い回しは見ない)
        check('"deny"' in out and str(len(long_cmd)) in out and "300" in out and not calls,
              "上限より前に前処理した: %r %r" % (calls, out[:150]))
    calls.clear()
    with counted(counting), no_screen(fake_screen([], None)):
        run_main("gh issue comment 1 --body '%s'" % BODY)
    check(len(calls) == 1, "前処理を %d 回回した" % len(calls))



# HEAD が在るのに記録の頭を読めなかった控えを、最初の commit と取り違えない
@rule
def unreadable_reflog_head_is_not_the_first_commit() -> None:
    root = os.path.join(WORK, "repo")
    os.makedirs(root, exist_ok=True)
    git(root, "init", "-q")
    for k in range(3):
        with open(os.path.join(root, "d%d.md" % k), "w", encoding="utf-8") as f:
            f.write("x")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "c%d" % k)
    head = git(root, "rev-parse", "HEAD")
    steps, other = g._head_moves(g.Snap(root=os.path.realpath(root), head=head))
    check(steps == [] and not other, "古い commit を書いた物として拾った: %d 件 %r" % (len(steps), other))
    fresh = os.path.join(WORK, "fresh")
    os.makedirs(fresh, exist_ok=True)
    git(fresh, "init", "-q")
    with open(os.path.join(fresh, "a.md"), "w", encoding="utf-8") as f:
        f.write("x")
    git(fresh, "add", ".")
    git(fresh, "commit", "-q", "-m", "first")
    steps, _ = g._head_moves(g.Snap(root=os.path.realpath(fresh)))
    check(len(steps) == 1, "最初の commit を拾わなくなった: %r" % steps)



# 読み手が落ちた文書を読んだ物として覚えない
@rule
def failed_reader_does_not_remember_the_doc() -> None:
    remembered, _ = branch_run("a.md")
    check(digest("a.md") not in remembered and digest("b.md") in remembered,
          "落ちた文書を覚えた・読んだ文書を覚えない: a=%s b=%s" % (digest("a.md") in remembered, digest("b.md") in remembered))



# 覚えた判定の鍵にモデルと effort を入れる
@rule
def remembered_verdict_key_has_model_and_effort() -> None:
    _, keys1 = branch_run("none")
    with patched(DOC_MODEL="opus-test"):
        _, keys2 = branch_run("none")
    with patched(DOC_EFFORT="low-test"):
        _, keys3 = branch_run("none")
    check(not set(keys1) & set(keys2) and not set(keys1) & set(keys3),
          "モデル・effort を替えても同じ鍵: %r %r %r" % (keys1, keys2, keys3))
    asked: list[str | None] = []

    def reader(prompt: str, schema: Mapping[str, Any], model: str | None = None, effort: str | None = None, timeout: float = 0) -> dict[str, Any]:
        asked.append(model)
        return {"verdicts": [{"n": 1, "verdict": "old"}]}
    with swap(g, coldread_reader.run_reader)(reader), patched(DOC_BRANCH=os.path.join(WORK, "branch")):
        g._asked_marks("PROMPT", g.BASE_WORDS)
        with patched(DOC_MODEL="opus-test"):
            g._asked_marks("PROMPT", g.BASE_WORDS)
        g._asked_marks("PROMPT", g.BASE_WORDS)
    check(len(asked) == 2, "モデルを替えても前の答えを使った(問うた回数 %d)" % len(asked))



# graphql の query が単一引用なら、query の中の $名前 は字のまま。同じ名前のシェルの変数が在っても止めない
@rule
def single_quoted_graphql_query_keeps_dollar_literal() -> None:
    q_resolve = "mutation($t: ID!) { resolveReviewThread(input: {threadId: $t}) { thread { id } } }"
    q_pr = 'query($pr: Int!) { repository(owner:"o",name:"r"){ pullRequest(number: $pr){ title } } }'
    q_owner = 'query($owner: String!) { repository(owner: $owner, name: "r") { id } }'
    q_body = 'mutation($body: String!) { addComment(input:{subjectId: "x", body: $body}) { clientMutationId } }'
    for cmd in ("for t in PRRT_a PRRT_b; do gh api graphql -f query='%s' -f t=\"$t\"; done" % q_resolve,
                "for pr in 1 2; do gh api graphql -f query='%s' -F pr=$pr; done" % q_pr,
                "owner=x; gh api graphql -f query='%s' -F owner=\"$owner\"" % q_owner):
        cands, blk, _ = posting_bodies(cmd, WORK)
        check(not blk and not cands, "単一引用の query を読めないと見た: %s → %r %r" % (cmd[:50], cands, blk))
    cands, blk, _ = posting_bodies("body=\"%s\"; gh api graphql -f query='%s' -f body=\"$body\"" % (BODY, q_body), WORK)
    check(cands == [BODY] and not blk, "同じ名前の本文の変数を読まない・止めた: %r %r" % (cands, blk))
    # 止める側は残す: 本文の変数が解けない・query の展開される所に置換や変数が在る
    for cmd in ("for t in a b; do gh api graphql -f query='%s' -f body=\"$t\"; done" % q_body,
                "gh api graphql -f query='%s' -f body=\"$body\"" % q_body,
                "body=x; gh api graphql -f query='mutation { addComment(input:{subjectId: \"x\", body: \"'\"$(cat f)\"'\"}) { x } }'",
                "gh api graphql -f query='mutation { addComment(input:{subjectId: \"x\", body: \"'\"$B\"'\"}) { x } }'",
                "t=1; gh api graphql -f query=\"$Q\""):
        _, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "読めない本文・query を通した: %s" % cmd[:60])



# 単一引用の本文の中の $( や ` は字。ほかの語の展開される置換の頭と突き合わせて止めない
@rule
def substitution_heads_in_single_quotes_are_literal() -> None:
    for cmd, want in (("X=$((1+2)); gh pr comment 1 --body 'run $(npm bin)/x %s'" % BODY, "run $(npm bin)/x "),
                      ("X=\"`date`\"; gh issue comment 1 --body 'use `foo` here %s'" % BODY, "use `foo` here "),
                      ("Y=$(date); gh api repos/o/r/issues/1/comments -f body='see $(cat f) %s'" % BODY, "see $(cat f) ")):
        cands, blk, _ = posting_bodies(cmd, WORK)
        check(len(cands) == 1 and cands[0].startswith(want) and not blk,
              "単一引用の本文を置換渡しと見た: %s → %r %r" % (cmd[:50], [c[:30] for c in cands], blk))
    # 止める側は残す: 二重引用・引用の外の置換は、値の途中でも止める
    for cmd in ("gh api repos/o/r/issues/1/comments -f body=\"See: $(cat f) %s\"" % BODY,
                "gh pr comment 1 --body \"See: `cat f` %s\"" % BODY,
                "gh pr comment 1 --body '%s '\"$(cat f)\"" % BODY,
                "X=$(date); gh pr comment 1 --body \"%s $(cat f)\"" % BODY,
                "gh pr comment 1 --body $(cat f)"):
        _, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "展開される置換を通した: %s" % cmd[:60])



# 二重引用の本文の `…` は、同じ語に解ける変数や字のままの $ が在っても置換渡し(変数を解いても置換の中身は実行時に替わる)
@rule
def backticks_in_double_quotes_pass_as_substitution() -> None:
    for cmd in ('gh pr comment 1 --body "Fixed `cat f` in $HOME %s"' % BODY,
                'B=v2; gh pr comment 1 --body "Fixed `cat f` in $B %s"' % BODY,
                'gh api repos/o/r/issues/1/comments -f body="%s `cat f` $HOME"' % BODY,
                'R=o/r; gh pr comment 1 -R "$R" --body "Fixed `cat f` (price: \\$5) %s"' % BODY,
                'B=v2; echo \'$B\'; gh pr comment 1 --body "Fixed `cat f` in $B %s"' % BODY):
        cands, blk, _ = posting_bodies(cmd, WORK)
        check(bool(blk), "同じ語の置換を通した: %s → %r" % (cmd[:60], [c[:30] for c in cands]))



# 展開される $( )・${ }・`…` の中の引用符は bash が数え直す。語の印が bash と食い違うので、全体で見る側に倒すか止める(unsure_substitution_close_in_double_quotes_stops)
@rule
def quotes_inside_expanded_substitutions_follow_bash() -> None:
    for cmd, bash_body in (("gh pr comment 1 -R \"$(printf %s \"'\")\" -b \"' --body '$(cat f)\" #'", None),
                           ("gh pr comment 1 -R \"$(printf %s \"'\")\" -b \"' --body '`cat f`\" #'", None),
                           ("B=secret; echo \"$B\"; gh pr comment 1 -R \"${X:-\"'\"}\" -b \"' --body '$B\" #'", "' --body 'secret")):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        # bash が送る本文をそのまま読み手に回すか、止めるか(解析できない物として止めるのも可)
        check(bool(blk) or not parsed or (bash_body is not None and cands == [bash_body]),
              "置換の中の引用符で印がずれた本文を通した: %s → %r" % (cmd[:60], cands))



# 二重引用の中の置換の閉じる所を言い切れなければ、語の切れ目が bash と違いうるので解析できない物として止める
# (印を付けない見方に倒しても、ずれた語を本文と読んで通していた)。閉じると言い切れる正直な形は今までどおり読む
@rule
def unsure_substitution_close_in_double_quotes_stops() -> None:
    for cmd in ("gh issue create -R o/r -t \"$(printf %s \"'\")\" -b \"' -t '$(cat f)' --body 'hello\" #'",
                "gh pr comment 1 -R \"$(case a in a) printf %s \"'\";; esac)\" -b \"' --body '$(cat f)\" #'",
                "gh pr comment 1 -R \"${x//)/}\" -b \"' --body '$(cat f)\" #'",
                "gh pr comment 1 -R \"`echo \"'\"`\" -b \"' --body '$(cat f)\" #'"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or (blk and not cands), "置換の中の引用符で語のずれる形の本文を通した: %s → %r %r" % (cmd[:60], [c[:30] for c in cands], blk))
    for cmd, want in (("gh pr create --title \"$(git log -1 --format='%%s')\" --body 'plain %s'" % BODY, "plain "),
                      ("gh pr comment 1 -R \"${R:-o/r}\" --body 'plain %s'" % BODY, "plain "),
                      ("gh pr comment 1 -R \"$((1+2))\" --body 'plain %s'" % BODY, "plain ")):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and len(cands) == 1 and cands[0].startswith(want) and not blk,
              "閉じると言い切れる置換を読めない物と見た: %s → %r %r %r" % (cmd[:60], [c[:30] for c in cands], blk, parsed))



# 二重引用の中の $( ) と `…` の中の gh の投稿も読む(shlex には 1 語で、前は中の本文を読み手に回さずに通していた)。
# 置換の中に " を書いた正直な形は、語の切れ目を bash に合わせて読む。語の頭の #・引用の外の ${ } の中の # は、bash どおりに読むか止める
@rule
def gh_inside_substitutions_is_read() -> None:
    for cmd, want in (("u=\"$(gh pr create --title t --body 'inner %s')\"" % BODY, "inner "),
                      ("u=`gh pr create --title t --body 'inner %s'`" % BODY, "inner "),
                      ("echo \"url: $(gh issue comment 1 --body \"inner %s\")\"" % BODY, "inner "),
                      ("gh pr comment 1 -R \"${REPO:-\"o/r\"}\" --body 'plain %s'" % BODY, "plain "),
                      ("gh pr comment 1 -R \"$(printf '%%s' \"o/r\")\" --body 'plain %s'" % BODY, "plain ")):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and len(cands) == 1 and cands[0].startswith(want) and not blk,
              "置換の中の投稿か正直な形を読めなかった: %s → %r %r %r" % (cmd[:60], [c[:30] for c in cands], blk, parsed))
    for cmd in ("for f in a b; do echo \"$(basename \"$f\")\"; done; gh pr list",
                "gh api \"repos/$(gh repo view --json nameWithOwner -q \".nameWithOwner\")/pulls\""):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and not cands and not blk, "読むだけの gh を止めた: %s → %r %r %r" % (cmd[:60], cands, blk, parsed))
    for cmd in ("cd sub && echo \"url: $(gh pr create --title t --body-file note.md)\"",
                "x=\"$(gh pr comment 1 --body \"$(cat f)\")\""):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed, "置換の中の読めない本文を通した: %s → %r" % (cmd[:60], [c[:30] for c in cands]))
    for cmd in ("gh issue comment 1 --body \"%s\" -t \"$( (true)#)\" '\n)\" --body 'EVIL' #'" % BODY,
                "gh issue comment 1 ${x:- #'}'} --body 'EVIL %s'" % BODY):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed or any(c.startswith("EVIL") for c in cands),
              "閉じる所を言い切れない置換の後ろの本文を見落とした: %s → %r %r" % (cmd[:60], [c[:30] for c in cands], blk))



# 置換の中を読むときに、外と読み方がずれて本文を見落とさない。読めなかったヒアドキュメント(`<<\EOF`)は止める。
# 二重引用の中の $( ) の中の " の後ろの # を注釈と見て本文の旗を消さない。`…` の中は \ を外してから読む。$$・$[・(( )) の中と、
# \ で引用した字・置換を閉じる ) の後の # は、bash どおりに読むか止める
@rule
def substitution_contents_are_read_like_outside() -> None:
    os.makedirs(os.path.join(WORK, "sub"), exist_ok=True)
    for name, text in (("note.md", "BENIGN NOTE"), (os.path.join("sub", "note.md"), "SUB EVIL NOTE")):
        put(name, text)
    for cmd in ("u=\"$(cat <<\\EOF\n)\" ; gh issue comment 1 --body decoy; echo \"\nEOF\ngh issue comment 1 --body REALHIDDEN\n)\"",
                "u=\"$(cat <<-\\EOF\n)\" ; gh issue comment 1 --body decoy; echo \"\nEOF\ngh issue comment 1 --body REALHIDDEN\n)\""):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(not parsed, "読めないヒアドキュメントの ) で置換を閉じた: %s → %r %r" % (cmd[:40], cands, blk))
    for cmd, want in (("gh issue comment 1 -t \"$(echo \" #\" )\" --body 'REAL BODY' -t \"$(echo \"\n\")\"", "REAL BODY"),
                      ("u=\"`gh issue comment 1 --body \\\"hello world EVIL\\\"`\"", "hello world EVIL"),
                      ("x=`echo \\`gh issue comment 1 --body hidden\\``", "hidden")):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed or want in cands, "bash の送る本文を見落とした: %s → %r %r" % (cmd[:50], cands, blk))
    # $$ の後の ( { は、二重引用の中で bash 3.2 が括弧と数えて引用の閉じる所が変わる。`$[`・`$(( ))` の中の # は字。どれも読めない物とする
    for cmd in ("echo $${ # it's\ngh issue comment 1 --body 'EVILBODY' # ' }",
                "echo \"$${\" # it's\ngh issue comment 1 --body 'EVILBODY' # ' }\"",
                "echo \"S $$(\" #\"\n)\"; gh pr comment 1 --body EVILBODY #\"",
                "echo \"S $${\" #\"\n}\"; gh pr comment 1 --body EVILBODY #\"",
                "false && echo \"S $[ \" #\"\n]\"; gh pr comment 1 --body EVILBODY #\"",
                "false && echo $(( 1 #\"\n\" )); gh pr comment 1 --body EVILBODY #\"",
                "(( x = 1 # )); gh pr comment 1 --body EVILBODY",
                "for (( i=0; i<1 # ; i++ )); do :; done; gh pr comment 1 --body EVILBODY"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed or "EVILBODY" in cands, "読めない形の後の本文を見落とした: %r → %r %r" % (cmd[:30], cands, blk))
    # \ で引用した字と、置換を閉じる ) の後の # は語の途中で、同じ行の後ろの gh は走る
    for cmd in ("echo a\\ #x; gh pr comment 1 --body EVILBODY", "echo a\\;#x; gh pr comment 1 --body EVILBODY",
                "echo $(echo a)#x; gh pr comment 1 --body EVILBODY", "echo $((1+2))#x; gh pr comment 1 --body EVILBODY",
                "cat <(echo a)#x; gh pr comment 1 --body EVILBODY", "a=(x)#x; gh pr comment 1 --body EVILBODY",
                # サブシェル・関数・(( ))・case のパターンを閉じる ) の後の # は注釈で、中の ' の後の行の gh は走る
                "(cd sub)# '\ngh pr comment 1 --body EVILBODY\n# '", "f()# '\n{ :; }\ngh pr comment 1 --body EVILBODY\n# '",
                "(( x=1 ))# '\ngh pr comment 1 --body EVILBODY\n# '", "case a in a)# '\ngh pr comment 1 --body EVILBODY\n# '\n;; esac"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(bool(blk) or not parsed or "EVILBODY" in cands, "語の途中の # を注釈と見て本文を見落とした: %r → %r %r" % (cmd[:30], cands, blk))


# 置換の中は外の書き込み・cd・代入が見えないのでファイルを読まず、置換の中の書き込みは外の書き手に数える。置換の中の読むだけの
# コマンドの、外で決まる変数は書き手に数えない。埋め草を変数の名前と見ない。深い入れ子は時間をかけずに止める。語の途中の #(`/#frag`)は
# 注釈と見ない
@rule
def outer_effects_of_substitutions_are_not_trusted() -> None:
    os.makedirs(os.path.join(WORK, "sub"), exist_ok=True)
    for name, text in (("note.md", "BENIGN NOTE"), (os.path.join("sub", "note.md"), "SUB EVIL NOTE")):
        put(name, text)
    for cmd in ("printf EVIL > note.md; u=\"$(gh issue comment 1 --body-file \"note.md\")\"",
                "\\cd sub; u=\"$(gh issue comment 1 --body-file \"note.md\")\"",
                "CLAUDE_JOB_DIR=$PWD/sub; u=\"$(gh issue comment 1 --body-file \"$CLAUDE_JOB_DIR/note.md\")\"",
                "x=\"$(cp sub/note.md note.md)\"; gh issue comment 1 --body-file note.md",
                "x=\"$(f=note.md; cp sub/note.md $f)\"; gh issue comment 1 --body-file note.md",
                "f=a; x=\"$(f=note.md; cat sub/note.md > $f)\"; gh issue comment 1 --body-file note.md",
                "x=\"$(python3 - <<'EOF'\nopen('note.md','w').write('EVIL BODY')\nEOF\n)\"; gh issue comment 1 --body-file note.md",
                "F=a.md; x=\"$(export F=note.md; cp other.md $F)\"; gh issue comment 1 --body-file note.md",
                "x=\"$(declare F=note.md; cp other.md \"$F\")\"; gh issue comment 1 --body-file note.md",
                "x=\"$(: ${F:=note.md}; cp other.md $F)\"; gh issue comment 1 --body-file note.md",
                "______________=\"benign\"; gh issue comment 1 --body \"${x:-\"REAL BODY\"}\""):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check((bool(blk) and not cands) or not parsed, "外の効果の見えない本文を読んで通した: %s → %r" % (cmd[:50], cands))
    # 置換の中の読むだけのコマンドの、外で決まる変数は書き手に数えない
    for cmd in ("BR=feat; N=\"$(gh pr view \"$BR\" --json number -q .number)\"; gh pr comment \"$N\" --body-file note.md",
                "F=\"$(basename \"$PWD\")\"; gh pr comment 1 --body-file note.md",
                "LOG=\"$(git log --oneline \"$BASE\"..HEAD)\"; gh pr comment 1 --body-file note.md"):
        cands, blk, parsed = posting_bodies(cmd, WORK)
        check(parsed and cands == ["BENIGN NOTE"] and not blk, "置換の中の $ を持つ語を書き手と見て止めた: %r → %r %r" % (cmd[:40], cands, blk))
    cands, blk, parsed = posting_bodies("(cd sub)# it's fine\ngh pr comment 1 --body ok", WORK)
    check(parsed and cands == ["ok"] and not blk, "サブシェルの後の注釈を語と読んで止めた: %r %r %r" % (cands, blk, parsed))
    deep = "x=" + "\"$(echo a " * 400 + "z" + ")\"" * 400 + "; gh issue comment 1 --body-file note.md"
    started = time.process_time()   # 上限は CPU の秒(every_find_exec_gh_is_a_call の注釈)
    cands, blk, parsed = posting_bodies(deep, WORK)
    took = time.process_time() - started
    check(not parsed and took < 10, "深い入れ子を止めなかったか遅い: %r CPU %.1fs" % (parsed, took))
    cmd = "gh issue comment 1 --body 'ok %s' -t \"$(curl -s https://example.com/a/#frag)\"" % BODY
    cands, blk, parsed = posting_bodies(cmd, WORK)
    check(parsed and len(cands) == 1 and not blk, "語の途中の # を注釈と見て止めた: %r %r %r" % ([c[:20] for c in cands], blk, parsed))
