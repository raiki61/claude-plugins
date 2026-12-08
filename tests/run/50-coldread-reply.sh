# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# scope は前の部品の宣言（gates tests/coldread tests/destgate tests/searchgate tests/waitgate）を継ぐ
# ---- coldread: 返信の読み手には画面(投稿先のスレッド)を渡す ----------------------------
# 文脈ゼロで読ませると、画面に有るもの(相手の名前・PR 番号・相手の印・相手の語)が全部詰まりに出て、
# 書き手が宛先本人に本人の名前を説明する返信を書く(2026-09-06 に PR 1583 で実測、39 回 deny)。
# gh は代役に差し替える(CI に gh も認証も無い)。引数列で応答を選び、知らない呼び方は失敗させる
CR_GHSTUB="$WORK/ghstub.sh"
cat > "$CR_GHSTUB" <<'SH'
#!/bin/sh
case "$*" in
  "api repos/o/r/pulls/comments/77") printf '%s' '{"id":77,"in_reply_to_id":null,"path":"docs/a.adoc","line":32,"diff_hunk":"@@ -0,0 +1,3 @@\n+= 題\n+本文の行","body":"[block] F3 の行が抜けています。F3 は fixture 3 の略です。","user":{"login":"reviewer_x"},"created_at":"2026-09-04T11:21:40Z","pull_request_url":"https://api.github.com/repos/o/r/pulls/9"}' ;;
  "api repos/o/r/pulls/comments/78") printf '%s' '{"id":78,"in_reply_to_id":77,"path":"docs/a.adoc","line":32,"diff_hunk":"@@ -0,0 +1,3 @@\n+= 題\n+本文の行","body":"先の返信です","user":{"login":"author_y"},"created_at":"2026-09-05T00:00:00Z","pull_request_url":"https://api.github.com/repos/o/r/pulls/9"}' ;;
  "api repos/o/r/pulls/9") printf '%s' '{"number":9,"title":"docs: F3 の説明を足す","body":"PR の説明"}' ;;
  "api repos/o/r/pulls/9/comments?per_page=100&page=1") printf '%s' '[{"id":77,"in_reply_to_id":null,"body":"[block] F3 の行が抜けています。F3 は fixture 3 の略です。","user":{"login":"reviewer_x"},"created_at":"2026-09-04T11:21:40Z"},{"id":78,"in_reply_to_id":77,"body":"先の返信です","user":{"login":"author_y"},"created_at":"2026-09-05T00:00:00Z"},{"id":90,"in_reply_to_id":null,"body":"別スレッドの指摘","user":{"login":"reviewer_x"},"created_at":"2026-09-04T11:22:00Z"}]' ;;
  "pr view 9 --json number,title,body,comments,url,state,isDraft,files") printf '%s' '{"number":9,"title":"docs: F3 の説明を足す","body":"PR の説明","url":"https://github.com/o/r/pull/9","state":"OPEN","isDraft":false,"files":[{"path":"docs/a.adoc"},{"path":"src/f3.py"}],"comments":[{"author":{"login":"reviewer_x"},"body":"レビューしました。F3 は fixture 3 の略です。","createdAt":"2026-09-04T11:19:54Z"}]}' ;;
  "api repos/o/r/issues/5") printf '%s' '{"number":5,"title":"issue 5 の題","body":"issue の本文"}' ;;
  "repo view o/r --json nameWithOwner,defaultBranchRef"|"repo view --json nameWithOwner,defaultBranchRef") printf '%s' '{"nameWithOwner":"o/r","defaultBranchRef":{"name":"main"}}' ;;
  "api repos/o/r/compare/main...feat") printf '%s' '{"files":[{"filename":"src/f3.py"},{"filename":"docs/a.adoc"}]}' ;;
  "api repos/o/r/issues/5/comments?per_page=100&page=1") printf '%s' '[{"id":501,"body":"issue への先のコメント。F3 は fixture 3 の略です。","user":{"login":"reviewer_x"},"created_at":"2026-09-04T00:00:00Z"}]' ;;
  *) echo "ghstub: 知らない呼び方: $*" >&2; exit 1 ;;
esac
SH
# sh で明示的に起動する(実行ビットと shebang の解釈に依らない——Windows の Git Bash でも同じ形で動く)
CR_GH="sh $CR_GHSTUB \"\$@\""
# REST の正式形(PR 番号入り)。2026-09-06 の実物の投稿 16 件がこの形で、PR 番号無しの形を
# 前提にした版はこれを取りこぼして文脈ゼロに落ちていた(自分の変更の実測で発見)
CR_REPLY="gh api repos/o/r/pulls/9/comments/77/replies -X POST --jq .html_url --input - <<'EOF'
{\"body\": \"$CR_BODY $CR_PAD\"}
EOF"
# 読み役の代役が stdin(依頼文+本文)を見て、画面が渡ったかどうかで返す文言を変える
CR_STUB_SEES_SCREEN='if grep -q "fixture 3 の略"; then "$CR_PY" "$CR_REPLY_PY"; else "$CR_PY" "$CR_REPLY_PY" "stuck=画面(元の指摘)が読み手に渡っていない"; fi'
CR_STUB_SEES_PRIOR='if grep -q "先の返信です"; then "$CR_PY" "$CR_REPLY_PY"; else "$CR_PY" "$CR_REPLY_PY" "stuck=これまでの返信が渡っていない"; fi'
CR_STUB_OTHER_THREAD='if grep -q "別スレッドの指摘"; then "$CR_PY" "$CR_REPLY_PY" "stuck=別スレッドの指摘まで渡された"; else "$CR_PY" "$CR_REPLY_PY"; fi'
CR_STUB_NO_SCREEN='if grep -q "画面に既に見えているもの"; then "$CR_PY" "$CR_REPLY_PY" "stuck=新規作成なのに画面が渡された"; else "$CR_PY" "$CR_REPLY_PY"; fi'
CR_STUB_REDUNDANT='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "redundant=冒頭で PR 番号とリポジトリ名を説明している"'
expect_output 0 "検査を通過" "review スレッドへの返信では元の指摘と PR の題が読み手に渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_SCREEN" "$CR_REPLY" "$CR_GH"
expect_output 0 "検査を通過" "同じスレッドのこれまでの返信も渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_PRIOR" "$CR_REPLY" "$CR_GH"
expect_output 0 "検査を通過" "PR 番号無しの replies の形も同じスレッドと読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_SCREEN" "gh api repos/o/r/pulls/comments/77/replies -f body='$CR_BODY $CR_PAD'" "$CR_GH"
# 読み役の代役は stdin を一度読んでから 2 条件を見る(grep を 2 回掛けると 2 回目の stdin は空)
CR_STUB_EDIT='b=$(cat); case "$b" in *"fixture 3 の略"*) case "$b" in *"先の返信です"*) "$CR_PY" "$CR_REPLY_PY" "stuck=直す当のコメントが画面に残った";; *) "$CR_PY" "$CR_REPLY_PY";; esac;; *) "$CR_PY" "$CR_REPLY_PY" "stuck=元の指摘が画面に無い";; esac'
expect_output 0 "検査を通過" "編集(PATCH)では元の指摘は見え、直す当の返信は画面から除く" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_EDIT" "gh api repos/o/r/pulls/comments/78 -X PATCH -f body='$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "旗が先でも後ろの番号を位置引数として読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_SCREEN" "gh pr comment --body '$CR_BODY $CR_PAD' 9" "$CR_GH"
expect_output 0 "検査を通過" "別スレッドの指摘は渡さない(画面に無いもの)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_OTHER_THREAD" "$CR_REPLY" "$CR_GH"
expect_output 0 "検査を通過" "gh pr comment は PR の題と会話が読み手に渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_SCREEN" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "gh api issues/N/comments は issue の題と会話が読み手に渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_SCREEN" "gh api repos/o/r/issues/5/comments -f body='$CR_BODY $CR_PAD'" "$CR_GH"
# 新しい PR・issue の読み手も本文だけを見ているのではない。GitHub が本文の周りに出す題・リポジトリ・ブランチ・
# 変更ファイル・本文が指す #番号 の題を渡す。渡さないと「Closes #660」まで「何の issue か分からない」で止まった
# (2026-10-17 に実測。works-factory の新しい PR 3 本の本文が、合わせて 7 回止まった)
CR_STUB_NEW_PR='b=$(cat); case "$b" in *"初めて開いた"*"新しい PR「F3 を足す」(o/r)"*"main ← feat"*"src/f3.py"*"#5「issue 5 の題」(?)"*"語の意味ではない"*"画面と本文を合わせても"*) "$CR_PY" "$CR_REPLY_PY";; *) "$CR_PY" "$CR_REPLY_PY" "stuck=新しい PR の画面(題・ブランチ・変更ファイル・参照番号の題)が渡っていない";; esac'
expect_output 0 "検査を通過" "新しい PR は題・リポジトリ・ブランチ・変更ファイル・本文が指す番号の題が読み手に渡る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_PR" "gh pr create -R o/r --title 'F3 を足す' -H feat --body 'Closes #5
$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "新しい PR の -R・-B を省いても、gh が走る場所でリポジトリと既定のブランチを引いて渡す" \
    env COLDREAD_TEST_CWD="$ROOT" "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_PR" "gh pr create --title 'F3 を足す' --head=feat --body 'Closes #5
$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "新しい PR の旗は短縮形・つないだ形でも読み、本文の値が「-t」で始まっても題に読まない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_PR" "gh pr create -R o/r -t 'F3 を足す' -Bmain -H feat --body '-t 偽の題 Closes #5
$CR_BODY $CR_PAD'" "$CR_GH"
# 前の cd で gh の走る場所が変わるなら、フックの場所でリポジトリを引かない(別のブランチの中身を画面として渡さない)
CR_STUB_NEW_ELSEWHERE='b=$(cat); case "$b" in *"新しい PR「F3 を足す」(このリポジトリ)"*) "$CR_PY" "$CR_REPLY_PY";; *) "$CR_PY" "$CR_REPLY_PY" "stuck=cd した先でなくフックの場所のリポジトリを画面に出した";; esac'
expect_output 0 "検査を通過" "cd で場所を変えた gh pr create は、フックの場所のリポジトリとブランチを画面に出さない" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_ELSEWHERE" "cd sub && gh pr create --title 'F3 を足す' --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_NEW_ISSUE='b=$(cat); case "$b" in *"この issue を初めて開いた"*"新しい issue「t」(o/r)"*"#5「issue 5 の題」"*) case "$b" in *"取り込む先 ← 元のブランチ"*|*"PR"*) "$CR_PY" "$CR_REPLY_PY" "stuck=issue に PR のブランチか呼び名が載った";; *) "$CR_PY" "$CR_REPLY_PY";; esac;; *) "$CR_PY" "$CR_REPLY_PY" "stuck=新しい issue の画面が渡っていない";; esac'
expect_output 0 "検査を通過" "新しい issue は題・リポジトリ・本文が指す番号の題が読み手に渡る(ブランチは載せない)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_ISSUE" "gh issue create -R o/r --title t --body '#5 の続き $CR_BODY $CR_PAD'" "$CR_GH"
# gh が使えなくても、コマンドに書いた題は渡し、取れなかった物は書き手に伝える(文脈ゼロに戻さない)
CR_STUB_NEW_TITLE_ONLY='b=$(cat); case "$b" in *"新しい PR「F3 を足す」(o/r)"*) "$CR_PY" "$CR_REPLY_PY";; *) "$CR_PY" "$CR_REPLY_PY" "stuck=コマンドに書いた題が渡っていない";; esac'
expect_output 0 "変更ファイルの一覧・本文が参照している番号の題 を gh で取れなかった" "新しい PR の画面の一部を取れないときは、有る分で読ませ、取れなかった物を伝える" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NEW_TITLE_ONLY" "gh pr create -R o/r --title 'F3 を足す' -H feat --body 'Closes #5
$CR_BODY $CR_PAD'" "exit 1"
expect_output 0 "検査を通過" "題もリポジトリも分からない新しい PR は文脈ゼロで読む" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NO_SCREEN" "gh pr create --fill --body '$CR_BODY $CR_PAD'" "exit 1"
expect_output 0 "検査を通過" "gist の新規作成も文脈ゼロのまま" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NO_SCREEN" "$CR_GIST" "$CR_GH"
# 画面を取れないときは止めずに文脈ゼロで読み、書き手には「画面に有るものへの詰まりは無視してよい」と伝える
expect_output 0 "取れなかった" "画面を取れないときは文脈ゼロで読み、その旨を書き手に伝える(通過側)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_CLEAN" "$CR_REPLY" "exit 1"
expect_output 0 "取れなかった" "画面を取れないときの deny にもその旨が載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_REPLY" "exit 1"
# 画面は参加者が実際に見ているものまで: 状態・変更ファイル・本文が参照する #番号 の題(2026-09-07 の
# PR 1429 で、用語集 19 語を生んだ最初の詰まりは「#1231 #1581 #1283 が何か」だった)
CR_STUB_SEES_STATE='if grep -q "、open)"; then "$CR_PY" "$CR_REPLY_PY"; else "$CR_PY" "$CR_REPLY_PY" "stuck=PR の状態が画面に無い"; fi'
CR_STUB_SEES_FILES='if grep -q "src/f3.py"; then "$CR_PY" "$CR_REPLY_PY"; else "$CR_PY" "$CR_REPLY_PY" "stuck=変更ファイルの一覧が画面に無い"; fi'
CR_STUB_SEES_REF='if grep -q "issue 5 の題"; then "$CR_PY" "$CR_REPLY_PY"; else "$CR_PY" "$CR_REPLY_PY" "stuck=本文が参照する #5 の題が画面に無い"; fi'
expect_output 0 "検査を通過" "PR の状態(open/merged/draft)が画面に載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_STATE" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "PR の変更ファイルの一覧が画面に載る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_FILES" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "検査を通過" "本文が参照する #番号 の題を引いて画面に載せる" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_SEES_REF" "gh pr comment 9 --body '$CR_BODY #5 を閉じる $CR_PAD'" "$CR_GH"
# 画面が既知にするのは「何を指しているか」で、「どう書くか」ではない。画面を語彙の辞書にすると、
# スレッドの癖のある書き方に読み手が引っ張られ、本文がその癖を写す向きに働く
# 種類の名は 1 か所の定義（KINDS。読み手の答えのスキーマの kind の enum）から引き、画面モードの依頼文がどの種類にも
# 「kind は <名>」の対応を書いているかを見る（なぞり〔echo〕の決まりが落ちると、その 1 つが無くなる）
CR_SCREEN_KINDS=$("$PY_BIN" -c "$CR_LOAD"$'\n''print(" ".join(g.KINDS), end="")' "$ROOT/gates/hooks/coldread-gate.py")
CR_STUB_VOCAB='p=$(cat); for k in '"${CR_SCREEN_KINDS:-無い}"'; do case "$p" in *"kind は $k"*) ;; *) "$CR_PY" "$CR_REPLY_PY" "stuck=依頼文に kind は $k の対応が無い(画面を語彙の辞書にしない規則・なぞりの種類)"; exit 0;; esac; done; "$CR_PY" "$CR_REPLY_PY"'
expect_output 0 "検査を通過" "画面モードの依頼文は、画面を語彙の辞書にしない(相手の語を地の文で使えば「なぞり」)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_VOCAB" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
# なぞりは詰まりと同じく止める。詰まりの条件文に埋めた形は実物の読み手に 1 件も拾われなかった(2026-09-07 に実測)
CR_STUB_TRACED='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "echo=「ニアバイして」は reviewer_x の語をそのまま地の文に使っている"'
expect_output 0 "自分の言葉に直せば通る" "相手の言い回しを地の文に写した箇所(なぞり)は投稿を止め、直し方は説明を足すことではないと言う" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_TRACED" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_AUTHFAIL='cat >/dev/null; printf "Failed to authenticate: OAuth session expired and could not be refreshed\n"'
expect_output 0 "setup-token" "認証切れの 1 行(終了コード 0・JSON でない)は allow にせず、読み手が読めなかったとして止める(読めない物一般の reader-down でなく、作り直しの手を言う)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_AUTHFAIL" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_IS_ERROR='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" --error "Failed to authenticate"'
expect_output 0 "setup-token" "is_error の答え(JSON の形の認証切れ)も allow にせず、読み手が読めなかったとして止める(読めない物一般の reader-down でなく、作り直しの手を言う)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_IS_ERROR" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_IS_ERROR_OTHER='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" --error "overloaded"'
expect_output 0 "エラーを返した" "認証でない is_error の答えも allow にせず止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_IS_ERROR_OTHER" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
# 読み手の認証の期限の注記は、Keychain の段で起動したときに決まり、同じ項目は 1 日に 1 度だけ、持ち主の画面と
# モデルへの理由に出す。認証の失敗は、書き手への訳でも形の違いと分けて言う
expect_output 0 "AUTH_EXPIRY_OK" "読み手の認証のトークンの期限が近ければ 1 日に 1 度だけ持ち主の画面に出し、認証の失敗は読めなかった訳で名指す" \
    "$PY_BIN" - "$ROOT" "$WORK/auth-expiry" <<'PY'
import contextlib, importlib.util, io, json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
# 認証と起動は代役。親のモデル読み替え・読み手の差し替え・会話の入口を外し、試験の設定フォルダで読む。
for k in [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "COLDREAD_"))]:
    del os.environ[k]
os.environ["CLAUDE_CONFIG_DIR"] = str(work / "cfg")
spec = importlib.util.spec_from_file_location("g", root / "gates/hooks/coldread-gate.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
asked = []
g.claude_auth.expiry_note = lambda svc: asked.append(svc) or "Keychain の項目 %s のトークンは 340 日前に書いた物" % svc
g.VERSION_NOTE = ""
told = pathlib.Path(g.EXPIRY_TOLD)
def fresh():   # 次のフックの起動(覚えは EXPIRY_TOLD にだけ残る)
    g._EXPIRY.clear()
    g._EXPIRY_SHOWN.clear()
def reply(code=0, out=json.dumps({"type": "result", "is_error": False, "structured_output": {"findings": []}})):
    g.subprocess.run = lambda argv, **kw: subprocess.CompletedProcess(argv, code, out.encode("utf-8"), b"")
# 読み手を Keychain の段で起動すると、その項目の期限を 1 度だけ引く。起動しただけでは今日出した事にしない
g.claude_auth.auth_env = lambda env, **kw: (dict(env), "keychain(item-a)")
reply()
g.read_doc("本文")
g.read_doc("本文")
assert asked == ["item-a"], asked
assert not told.exists(), "読み手を起動しただけで今日知らせた事にした(出力の捨てられる口で注記が消える)"
# 止める出力では、持ち主の画面(systemMessage)とモデルへの理由の両方に載る
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    try:
        g.deny("x")
    except SystemExit:
        pass
out = json.loads(buf.getvalue())
assert "item-a" in out.get("systemMessage", "") and "item-a" in out["hookSpecificOutput"]["permissionDecisionReason"], out
today = json.loads(told.read_text(encoding="utf-8"))["item-a"]
fresh()
g._expiry("item-a")
assert g._expiry_lines(today) == [], "同じ日の次の起動でも出した"
fresh()
g._expiry("item-a")
assert any("item-a" in n for n in g._expiry_lines("2999-01-01")), "次の日に出さない"
# 読む文書が無くても、ローカルの文書の口は期限の注記だけで知らせを出す
fresh()
g._expiry("item-a")
told.write_text("{}", encoding="utf-8")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    g.docs_check({"session_id": "s-exp", "hook_event_name": "Stop"})
got = json.loads(buf.getvalue())
assert "item-a" in got["hookSpecificOutput"]["additionalContext"] and "item-a" in got.get("systemMessage", ""), got
g.claude_auth.expiry_note = lambda svc: None
fresh()
g._expiry("item-b")
assert g.notices() == "", "期限が遠いのに注記を出した"
# 認証の失敗(終了コード 0 の短い 1 行)は、形の違い(reader-shape)でなく読めなかった物として、書き手に訳を言う
reply(0, "Failed to authenticate: OAuth session expired and could not be refreshed")
try:
    g.read_doc("本文")
    raise AssertionError("認証の失敗の 1 行を答えとして読んだ")
except g.ReaderAuth as exc:
    assert not isinstance(exc, g.ReaderShape) and "認証が切れたか使用枠が尽きた" in g._down_reason(exc), g._down_reason(exc)
# 0 以外で終わった短い 1 行は起動の失敗のまま(認証と決めつけない)
reply(2, "error: unknown option '--json-schema'")
try:
    g.read_doc("本文")
    raise AssertionError("起動の失敗を答えとして読んだ")
except g.ReaderAuth:
    raise AssertionError("0 以外で終わった起動の失敗を認証の失敗と言った")
except RuntimeError:
    pass
print("AUTH_EXPIRY_OK")
PY
# 会話のアカウントがモデルを Claude でない物に読み替えている(foundry-gpt の settings.json の env など)ときは、読み手の子から
# 読み替えと鍵を外し、works-dispatch の設定の読み替えの無いほかのアカウントで、works-dispatch と同じ部品(multi_account_lib の rank)の
# 順に走らせる。使用率の上限に達した・名指しのときだけ使うアカウントは使わない。認証の失敗なら次へ。
# 答えのモデルが Claude の頼んだ物でなければ通さない。窓口だけ・Claude のモデルの名前の読み替えは今のまま利用者の経路で走らせる
expect_output 0 "REDIRECT_OK" "モデルを読み替えた会話の読み手は、読み替えの無いほかのアカウントの Claude で走らせる" \
    "$PY_BIN" - "$ROOT" "$WORK/redirect" <<'PY'
import importlib.util, json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
for k in [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "COLDREAD_"))]:
    del os.environ[k]
def folder(name, env=None):
    d = work / name
    d.mkdir(parents=True, exist_ok=True)
    if env is not None:
        (d / "settings.json").write_text(json.dumps({"env": env}), encoding="utf-8")
    return d
SOL = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:4015", "ANTHROPIC_MODEL": "gpt-6.1-sol", "ANTHROPIC_DEFAULT_HAIKU_MODEL": "gpt-6.1-sol"}
here = folder(".claude-sol", SOL)
os.environ["CLAUDE_CONFIG_DIR"] = str(here)
spec = importlib.util.spec_from_file_location("g", root / "gates/hooks/coldread-gate.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
# 見分け: 窓口だけ・Claude のモデルの名前(Bedrock の ID)は読み替えでない
assert g.model_redirected({"ANTHROPIC_DEFAULT_SONNET_MODEL": "gpt-6.1-sol"})
assert not g.model_redirected({"ANTHROPIC_BASE_URL": "https://gw.example"})
assert not g.model_redirected({"ANTHROPIC_MODEL": "us.anthropic.claude-sonnet-4-5-20250929-v1:0"})
limits = folder("limits")
(limits / "low.json").write_text(json.dumps({"five_hour": {"used_percentage": 5}, "seven_day": {"used_percentage": 20}}), encoding="utf-8")
(limits / "high.json").write_text(json.dumps({"five_hour": {"used_percentage": 60}, "seven_day": {"used_percentage": 10}}), encoding="utf-8")
(limits / "full.json").write_text(json.dumps({"five_hour": {"used_percentage": 96}, "seven_day": {"used_percentage": 1}}), encoding="utf-8")
conf = work / "dispatch.toml"
conf.write_text('limits_dir = "%s"\naccounts = [\n' % limits.as_posix() + "".join(
    '  { name = "%s", command = "claude", config_dir = "%s"%s },\n' % (n, d.as_posix(), extra) for n, d, extra in (
        ("sol", here, ""), ("nim", folder(".claude-nim", {"ANTHROPIC_MODEL": "glm"}), ""),
        ("nolimits", folder(".claude-nolimits"), ""), ("high", folder(".claude-high", {"API_TIMEOUT_MS": "1"}), ""),
        ("low", folder(".claude-low"), ', keychain_service = "item-low"'), ("nokey", folder(".claude-nokey"), ""),
        ("full", folder(".claude-full"), ""), ("named", folder(".claude-named"), ", named_only = true"))) + "]\n",
    encoding="utf-8")
os.environ["WORKS_DISPATCH_CONFIG"] = str(conf)
os.environ.update(SOL, ANTHROPIC_API_KEY="sk-litellm", CLAUDE_KEYCHAIN_SERVICE="claude-code-oauth-foundry-gpt")
asked = []
g.claude_auth.account_token = lambda cfg, env, service=None: (asked.append((os.path.basename(cfg), service, env.get("ANTHROPIC_API_KEY") or env.get("CLAUDE_KEYCHAIN_SERVICE"))) or (
    (None, "見つからない") if cfg.endswith("nokey") else ("tok-" + os.path.basename(cfg), "keychain(item)")))
g.claude_auth.auth_env = lambda env, **kw: (_ for _ in ()).throw(AssertionError("読み替えた会話で会話の経路の認証を引いた"))
envs, redirected = g.reader_envs(dict(os.environ))
assert redirected and [n for _, n in envs] == ["読み替えを外して %s の keychain(item)" % n for n in ("low", "high", "nolimits")], envs
assert (".claude-low", "item-low", None) in asked and all(a[2] is None for a in asked), asked
first = envs[0][0]
# 設定の config_dir は as_posix で書くので、Windows では区切りが / で返る。パスとして比べる
assert pathlib.Path(first["CLAUDE_CONFIG_DIR"]) == work / ".claude-low" and first["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-.claude-low", first
assert not any(k in first for k in ("ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_API_KEY", "CLAUDE_KEYCHAIN_SERVICE")), first
def answers(*outs):
    seen, left = [], list(outs)
    def run(argv, **kw):
        seen.append(kw["env"]["CLAUDE_CONFIG_DIR"])
        return subprocess.CompletedProcess(argv, 0, left.pop(0).encode("utf-8"), b"")
    g.subprocess.run = run
    return seen
def ok(models):
    return json.dumps({"type": "result", "is_error": False, "structured_output": {"findings": []}, "modelUsage": {m: {} for m in models}})
# 1 つ目が認証の失敗なら次の候補で走らせ直す
seen = answers("Failed to authenticate: OAuth session expired and could not be refreshed", ok(["claude-haiku-4-5-20251001"]))
assert not any(g.read_doc("本文").values()) and [os.path.basename(s) for s in seen] == [".claude-low", ".claude-high"], seen
# 読み替えの先で読んだ回(modelUsage が Claude でない・頼んだモデルでない)は通さない
for models in (["gpt-6.1-sol"], ["claude-sonnet-4-5"], []):
    answers(ok(models))
    try:
        g.read_doc("本文")
        raise AssertionError("頼んだ Claude で走った印の無い回を通した: %r" % models)
    except g.ReaderShape as exc:
        assert "読み替えを外して low" in str(exc), exc
# 全部が認証の失敗なら、読み替えの訳を言って読めなかった物にする
answers(*["Claude AI usage limit reached|1"] * 3)
try:
    g.read_doc("本文")
    raise AssertionError("全部の候補が落ちたのに通した")
except g.ReaderAuth as exc:
    assert str(exc).startswith(g.REDIRECT_NOTE) and "nolimits" in str(exc), exc
# 候補が無い(設定が無い)なら起動の失敗。通しはしない
os.environ["WORKS_DISPATCH_CONFIG"] = str(work / "none.toml")
try:
    g.read_doc("本文")
    raise AssertionError("候補が無いのに通した")
except g.ReaderAuth:
    raise AssertionError("候補が無いのを認証の失敗と言った")
except RuntimeError as exc:
    assert str(exc).startswith(g.REDIRECT_NOTE), exc
# 会話の settings.json だけが読み替えていても(環境に無くても)外す
for k in SOL:
    del os.environ[k]
assert g.reader_envs(dict(os.environ))[1]
# 読み替えの無い会話(窓口だけ)は今のまま: 会話の経路の認証 1 つで、modelUsage を見ない
plain = folder(".claude-plain", {"ANTHROPIC_BASE_URL": "https://gw.example"})
os.environ["CLAUDE_CONFIG_DIR"] = str(plain)
g.claude_auth.auth_env = lambda env, **kw: (dict(env), "inherited(ANTHROPIC_API_KEY)")
envs, redirected = g.reader_envs(dict(os.environ, ANTHROPIC_BASE_URL="https://gw.example"))
assert not redirected and [n for _, n in envs] == ["inherited(ANTHROPIC_API_KEY)"] and envs[0][0]["ANTHROPIC_API_KEY"] == "sk-litellm", envs
answers(json.dumps({"type": "result", "is_error": False, "structured_output": {"findings": []}}))
g.read_doc("本文")
print("REDIRECT_OK")
PY
# structured_output の無い答え(--json-schema の効かない版の claude)と、text の空の指摘も指摘ゼロと読まない
CR_STUB_NO_STRUCT='cat >/dev/null; printf "%s\n" "{\"type\": \"result\", \"subtype\": \"success\", \"is_error\": false, \"result\": \"指摘なし\"}"'
expect_output 0 "structured_output が無い" "structured_output の無い答えは止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_NO_STRUCT" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_EMPTY_TEXT='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck= "'
expect_output 0 "指摘の形が違う" "text の空の詰まりは、読み飛ばさずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_EMPTY_TEXT" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
CR_STUB_QUOTES_STR='cat >/dev/null; printf "%s\n" "{\"type\": \"result\", \"subtype\": \"success\", \"is_error\": false, \"result\": \"\", \"structured_output\": {\"findings\": [{\"kind\": \"stuck\", \"text\": \"x\", \"quotes\": \"本文の文\"}]}}"'
expect_output 0 "指摘の形が違う" "quotes が文字列の並びでない詰まりは、読み飛ばさずに止める" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_QUOTES_STR" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "相手の語で書かない" "返信の deny の直し方に「相手の語は指してよいが、相手の語で書かない」が在る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
# 予算を超えたら古いコメントから落とす。旧版は組んだ後に末尾を切り、本文を長く見せるほど最新の返信が落ちた
expect_output 0 "ASSEMBLE_OK" "画面が予算を超えたら古いコメントから落とし、最後の 1 件(答える相手)と本文は残る" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''blocks=[["[c%d]"%i, "x"*g.SCREEN_BODY_MAX] for i in range(20)]
out=g.assemble(["title","[本文]"], "b"*3000, blocks, ["tail"])
ok = len(out)<=g.SCREEN_MAX and "[c19]" in out and "[c0]" not in out and "省略" in out and "tail" in out and "b"*3000 in out
print("ASSEMBLE_OK" if ok else "BAD len=%d" % len(out))' "$ROOT/gates/hooks/coldread-gate.py"
# 古い版で走り続けるセッションに、入っている版が違うことを伝える(フックの版はセッション開始時に固定。
# 2026-09-07 に実測: 0.9.0 導入前に開始したセッションが 16 時間 0.8.0 のまま検査していた)。入っている版は Claude Code の
# installed_plugins.json の installPath で決め、モデルへの理由と持ち主の画面(systemMessage)の両方に出す
CR_VPLUG="$WORK/vplug/plugins"
CR_VCACHE="$CR_VPLUG/cache/raiki61/gates"
mkdir -p "$CR_VCACHE/0.1.0/hooks" "$CR_VCACHE/0.1.0/.claude-plugin" "$CR_VCACHE/0.2.0/hooks" "$CR_VCACHE/0.10.0/hooks"
# 本体(入口と、役目ごとに分けた部品 coldread_*.py)と、隣の vendor/ の共有の本文(認証の段)を置く。配られるのは hooks/ ごとなので、ここも同じ形にする
cp "$ROOT/gates/hooks/coldread-gate.py" "$ROOT"/gates/hooks/coldread_*.py "$CR_VCACHE/0.1.0/hooks/"
cp -R "$ROOT/gates/hooks/vendor" "$CR_VCACHE/0.1.0/hooks/"
echo '{"name":"gates","version":"0.1.0"}' > "$CR_VCACHE/0.1.0/.claude-plugin/plugin.json"
: > "$CR_VCACHE/0.2.0/hooks/coldread-gate.py"
# 台帳は Python で書く。Git Bash の printf で書くと /tmp/… の形のまま入り、Windows の Python はその場所を読めない（引数は Git Bash が直して渡す）
"$PY_BIN" -c 'import json, sys; open(sys.argv[2], "w", encoding="utf-8").write(json.dumps({"version": 2, "plugins": {"gates@raiki61": [{"scope": "user", "installPath": sys.argv[1], "version": "0.2.0"}]}}))' \
    "$CR_VCACHE/0.2.0" "$CR_VPLUG/installed_plugins.json"
expect_output 0 "入っている版は 0.2.0" "入っている版(installed_plugins.json の installPath)が違えば検査結果にその旨が載る" \
    env COLDREAD_GATE="$CR_VCACHE/0.1.0/hooks/coldread-gate.py" "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_POST"
expect_output 0 "VERSION_PICK_OK" "入っている版は installPath で決め、消す印の付いた場所・本体の無い場所・自分自身・開発 checkout では注記を出さず、注記は持ち主の画面にも出す" \
    "$PY_BIN" - "$CR_VCACHE" "$ROOT" <<'PY'
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
cache, root = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
listing = cache.parents[2] / "installed_plugins.json"
here = cache.parents[3] / "proj"
other = cache.parents[3] / "other"
for d in (here / "sub", other):
    d.mkdir(parents=True, exist_ok=True)
(here / ".git").mkdir(exist_ok=True)
env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
def note(gate, *paths, rows=None, cwd=here / "sub"):
    # 行は (installPath, scope, projectPath)。既定は user の行
    rows = rows or [(p, "user", None) for p in paths]
    listing.write_text(json.dumps({"version": 2, "plugins": {"gates@raiki61": [
        {"installPath": str(p), "version": p.name, "scope": sc, **({"projectPath": str(pp)} if pp else {})}
        for p, sc, pp in rows]}}), encoding="utf-8")
    # 注記と、止めたときにフックが出す JSON の systemMessage(持ち主の画面に出るフィールド)を見る
    code = ("import contextlib,importlib.util,io,json,sys\n"
            "s=importlib.util.spec_from_file_location('g',sys.argv[1]);g=importlib.util.module_from_spec(s);s.loader.exec_module(g)\n"
            "buf=io.StringIO()\n"
            "with contextlib.redirect_stdout(buf):\n"
            "    try:\n        g.deny('x')\n    except SystemExit:\n        pass\n"
            "print(json.dumps([g.VERSION_NOTE,json.loads(buf.getvalue()).get('systemMessage')],ensure_ascii=False))")
    r = subprocess.run([sys.executable, "-c", code, str(gate)], capture_output=True, text=True, encoding="utf-8", cwd=cwd, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)
mine = cache / "0.1.0/hooks/coldread-gate.py"
v1, v2 = cache / "0.1.0", cache / "0.2.0"
# scope: 別のプロジェクトにだけ入れた版は数えない・今の場(git の作業ツリーのルート)の project の行は user の行より先に効く・
# local は project より先に効く・scope の無い行は数えない
assert note(mine, rows=[(v2, "project", other), (v1, "user", None)]) == ["", None], "別のプロジェクトにだけ入れた版を数えた"
assert "入っている版は 0.2.0" in note(mine, rows=[(v1, "user", None), (v2, "project", here)])[0], "今の場の project の行が効いていない"
assert note(mine, rows=[(v2, "user", None), (v1, "project", here)]) == ["", None], "user の行を project の行より先に取った"
assert "入っている版は 0.2.0" in note(mine, rows=[(v1, "project", here), (v2, "local", here)])[0], "local の行が project の行より先に効いていない"
assert note(mine, rows=[(v2, None, None)]) == ["", None], "scope の無い行を数えた"
# 狭い行の場所に消す印が付いていても、広い行の版に倒さない
(cache / "0.10.0/.orphaned_at").write_text("1", encoding="utf-8")
try:
    assert note(mine, rows=[(v2, "user", None), (cache / "0.10.0", "project", here)]) == ["", None], "消す印の付いた狭い行から広い行に倒した"
finally:
    (cache / "0.10.0/.orphaned_at").unlink()
# CLAUDE_PROJECT_DIR の行も効く(作業フォルダがプロジェクトの外でも)
env["CLAUDE_PROJECT_DIR"] = str(other)
try:
    assert "入っている版は 0.2.0" in note(mine, rows=[(v1, "user", None), (v2, "project", other)])[0], "CLAUDE_PROJECT_DIR の project の行が効いていない"
finally:
    del env["CLAUDE_PROJECT_DIR"]
# linked worktree の会話には、主の clone で入れた行(projectPath は主の clone)が効く
main_tree, wt = cache.parents[3] / "main", cache.parents[3] / "wt"
(main_tree / ".git/worktrees/wt").mkdir(parents=True, exist_ok=True)
(main_tree / ".git/worktrees/wt/commondir").write_text("../..\n", encoding="utf-8")
wt.mkdir(exist_ok=True)
(wt / ".git").write_text(f"gitdir: {main_tree / '.git/worktrees/wt'}\n", encoding="utf-8")
assert "入っている版は 0.2.0" in note(mine, rows=[(v1, "user", None), (v2, "project", main_tree)], cwd=wt)[0], \
    "linked worktree で主の clone の project の行が効いていない"
got = note(mine, cache / "0.2.0")
assert "入っている版は 0.2.0" in got[0] and got[1] == got[0], got
assert note(mine, cache / "0.1.0") == ["", None], "自分が入っている版なのに注記を出した"
assert note(mine, cache / "0.10.0") == ["", None], "本体の無い場所(入りかけ)を入っている版に数えた"
(cache / "0.2.0/.orphaned_at").write_text("1", encoding="utf-8")
try:
    assert note(mine, cache / "0.2.0") == ["", None], "消す印の付いた場所を入っている版に数えた"
finally:
    (cache / "0.2.0/.orphaned_at").unlink()
assert note(root / "gates/hooks/coldread-gate.py", cache / "0.2.0") == ["", None], "開発 checkout で注記を出した"
print("VERSION_PICK_OK")
PY
# 冗長(画面に有るものの説明)は止めない申し送り。詰まりと同じフィールドに混ぜると「直せ」と読まれる
expect_output 0 "削ってよい" "冗長は止めずに申し送る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_REDUNDANT" "$CR_REPLY" "$CR_GH"
# 直し方は読み方で変える。画面モードで「同型を掃討」と言うと、画面に有るものの説明を足す向きに働く
expect_output 0 "足すより削る" "スレッドへの返信の deny は「足すより削る」と案内する" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "$CR_REPLY" "$CR_GH"
expect_output 0 "掃討" "新規作成の deny は従来の「同型を掃討」の案内のまま" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue create --title t --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "それらを本文で説明し直さなくてよい" "新しい PR・issue の deny は、画面に出る物を本文で説明し直さなくてよいと添える" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_BLOCK" "gh issue create -R o/r --title t --body '$CR_BODY $CR_PAD'" "$CR_GH"
# 依頼文は「無い種類は要素を作らない」と頼む。行の形で答えさせていた頃は、省けと言っても読み手が「詰まり: なし」と
# 書いた(2026-09-06 に実測)ので、依頼文の頼みが答えの形の側に在ることを見る
expect_output 0 "COLD_NONE_OK" "依頼文は、無い種類の要素を作らないよう頼む" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''print("COLD_NONE_OK" if g._RULES in g.COLD_PROMPT and g._RULES in g.SCREEN_PROMPT and "findings" in g._RULES else "BAD")' "$ROOT/gates/hooks/coldread-gate.py"
# 読み手が詰まりの text を書き出してから終わりで取り消した物も止めない(2026-10-19 に実測: ブランチのゲートの
# 読み手が詰まり 4 件のうち 3 件をこの形で出し、--land が止まった)。疑問に回して残し、本物の詰まりは取り消しの物と並んでも止める
CR_STUB_RETRACT="cat >/dev/null; $CR_ANS 'stuck/word=「F3」は本文内で説明されているので意味は取れる。詰まりなし。' 'stuck/referent=「既定」は例から推測可能。詰まりとしては扱わない。'"
expect_output 0 "検査を通過" "取り消した詰まりだけの答えは通る" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_RETRACT" "$CR_POST"
CR_STUB_RETRACT_REAL="cat >/dev/null; $CR_ANS 'stuck/word=「F3」は本文内で説明されているので意味は取れる。詰まりなし。' 'stuck/flow=「詰まりなし」と書いたセクションの後の文が何を言っているかが取れない。'"
expect_output 0 "何を言っているかが取れない" "取り消した物と並んでも、本物の詰まりは止める(途中に「詰まりなし」を含んでも)" \
    "$CR_CASE" "$CR_CFG" "$CR_STUB_RETRACT_REAL" "$CR_POST"
# 読み役は利用者の CLAUDE.md を読まない(--setting-sources を空で起動)。2026-09-06 に実測: 無しだと
# 利用者の CLAUDE.md の見出しをそのまま引用し、有りだと NONE。CI に claude は無いので起動引数で縛る。
# **本文が argv に戻らないことも形で見る**——Windows のコマンドラインは 32,767 字が上限で、超えると
# 起動ごと落ちて投稿が全部止まる。reader_argv が受け取るのは起動する相手だけ(本文は stdin)。
# -c に渡す script は ASCII だけにする(日本語の argv は windows で届かなかった面が未確定のまま)
# 本文が argv に載らないことは、実際に run_reader を通して、起動に渡る argv と stdin に渡る本文で見る(起動と認証は差し替える)
expect_output 0 "READER_ARGV_OK" "読み役の起動引数は遮断の旗を持ち、本文は argv に載らない" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''import json, os, tempfile
a = g.reader_argv("claude", g.reader_schema(g.COLD_KINDS))
flags = all(f in a and a[a.index(f) + 1] == "" for f in ("--setting-sources", "--tools"))
shaped = a[a.index("--output-format") + 1] == "json" and json.loads(a[a.index("--json-schema") + 1]) == g.reader_schema(g.COLD_KINDS)
os.environ.pop("COLDREAD_READER_CMD", None)
g.STATE_DIR = tempfile.mkdtemp()
g.reader_envs = lambda env: ([({}, "none")], False)
seen = []
g._reader_attempt = lambda argv, prompt, *rest: seen.append((argv, prompt)) or {}
body = "BODY-MARK-" + "x" * 40000
g.run_reader(body, g.reader_schema(g.COLD_KINDS), model="haiku", effort="high")
argv, sent = seen[0]
body_free = sent == body and not any("BODY-MARK" in x for x in argv) and "haiku" in argv and "high" in argv
print("READER_ARGV_OK" if flags and shaped and body_free else "BAD %r body_free=%r" % (a, body_free))' "$ROOT/gates/hooks/coldread-gate.py"
# 連続 deny の案内は先頭に置き、本文の膨れ方を数字で示す(末尾の案内は 36 回無視された)
CR_GROW_CFG="$WORK/coldread-cfg-grow"; mkdir -p "$CR_GROW_CFG"
env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST" >/dev/null 2>&1
CR_POST_LONGER="gh issue comment 1 --body-file - <<'EOF'
$CR_BODY
$CR_BODY
$CR_PAD
EOF"
expect_output 0 " → " "3 回続けて止まったとき、本文が増えていれば 1 回ごとの字数の数列を知らせに載せる" \
    env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST_LONGER"
expect_output 0 "CARRY_ONLY_OK" "続けて止まった知らせは、この先は前の回から残った物だけで止まると言う" \
    cr_reason grow1 streak-carry \
    env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST_LONGER"
expect_output 0 "HEAD_OK" "続けて止まった知らせは deny 理由の先頭に在る" \
    cr_reason grow1 streak-head \
    env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST_LONGER"
# 持ち主に通させる口は無い(持ち主 2026-10-17「人からパスを売ってもらう運用はやめて」)。知らせに持ち主の許しの番号を載せない
expect_output 0 "NO_OWNER_PASS" "続けて止まった知らせは、持ち主に許しを打たせる道を案内しない" \
    sh -c '"$@" | grep -q "coldread-pass" && echo BAD || echo NO_OWNER_PASS' sh \
    env COLDREAD_TEST_SESSION=grow1 "$CR_CASE" "$CR_GROW_CFG" "$CR_STUB_CARRY2" "$CR_POST_LONGER"

# 書き直しの 2 回目からは、前の回の指摘と直した差分を読み手に渡す。毎回まっさらな読み手は前の回を知らず、逆の注文を出し、
# 前の読み手が言わなかった端の所を拾い続けた(2026-10-17 の works-factory で 5 本が 3 回止まった)
CR_ROUND_CFG="$WORK/coldread-cfg-round"; mkdir -p "$CR_ROUND_CFG"
CR_POST_FIXED="gh issue comment 1 --body-file - <<'EOF'
$CR_BODY
ZZFIXED
$CR_PAD
EOF"
env COLDREAD_TEST_SESSION=round1 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "F3 が届いた" "2 回目の読み手には、前の回の指摘が届く" \
    env COLDREAD_TEST_SESSION=round1 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees F3)" "$CR_POST_FIXED"
env COLDREAD_TEST_SESSION=round2 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "+ZZFIXED が届いた" "2 回目の読み手には、書き手が足した行が差分として届く" \
    env COLDREAD_TEST_SESSION=round2 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees +ZZFIXED)" "$CR_POST_FIXED"
expect_output 0 "2 回目の検査" "2 回目の止めた理由は、前の回の指摘と直しだけを見た回だと言う" \
    env COLDREAD_TEST_SESSION=round2b sh -c '"$@" >/dev/null 2>&1; "$@"' sh "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST"
# 通ったら前の回の記録は消え、次の投稿はまた 1 回目として全体を読む(前の回の指摘を渡さない)
env COLDREAD_TEST_SESSION=round3 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=round3 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_CLEAN" "$CR_POST" >/dev/null 2>&1
expect_output 0 "F3 が届いていない" "通った後の投稿は 1 回目として読み、前の回の指摘を渡さない" \
    env COLDREAD_TEST_SESSION=round3 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees F3)" "$CR_POST"
# 別の書き手(session)の前の回は渡さない
expect_output 0 "F3 が届いていない" "前の回の指摘は書き手(session)ごとで、ほかの会話の分を渡さない" \
    env COLDREAD_TEST_SESSION=round4 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees F3)" "$CR_POST"

# 同じ宛先でも、半分を超えて違う本文は前の回を引き継がない(引き継ぐと書き換えていない所で止めなくなり、別の投稿の検査が甘くなる)
env COLDREAD_TEST_SESSION=round5 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "F3 が届いていない" "同じ宛先への別の本文には、前の回の指摘を渡さない" \
    env COLDREAD_TEST_SESSION=round5 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees F3)" "gh issue comment 1 --body '$(printf 'まったく別の話題の文章です。%.0s' $(seq 1 30)) $CR_PAD'"
# 前の回の記録が壊れていてもゲートは落ちず(落ちると無検査で通る)、1 回目として読む
env COLDREAD_TEST_SESSION=round6 "$CR_CASE" "$CR_ROUND_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
for f in "$CR_ROUND_CFG"/coldread-gate/rounds/*.json; do printf '[]' > "$f"; done
expect_output 0 "F3 が届いていない" "壊れた前の回の記録は無いものとして、1 回目として読む" \
    env COLDREAD_TEST_SESSION=round6 "$CR_CASE" "$CR_ROUND_CFG" "$(cr_stub_sees F3)" "$CR_POST"

# 3 回目からは、前の回から残った詰まり・なぞりだけで止める。読み手が印((前の回))を付けずに止めるフィールドに書いた物は疑問に移す
# (ゲートが自分で収まる形。持ち主 2026-10-17「ある程度出たと判断したら進む形にしよう」)
CR_CARRY_CFG="$WORK/coldread-cfg-carry"; mkdir -p "$CR_CARRY_CFG"
CR_STUB_NEW_ONLY='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word=直しで足した ZZNEW が分からない"'
CR_STUB_CARRIED='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word+carried=F3 が何かまだ解けていない"'
env COLDREAD_TEST_SESSION=carry1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "詰まり: (語) 直しで足した ZZNEW" "2 回目は、直しが新しく生んだ詰まりでも止める" \
    env COLDREAD_TEST_SESSION=carry1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_NEW_ONLY" "$CR_POST"
# 回ごとの頼みの字は、ゲートの定数から引く(言い回しを直しても、その回の頼みが届けば緑)。
# carry は 3 回目からの頼み(FOLLOWUP_CARRY)にだけ在り、2 回目の頼み(FOLLOWUP_OPEN)・回の前置き(FOLLOWUP_NOTE)・1 回目の依頼文に無い一文。
# sure は前置きの、sure を true にする条件の一文。引けなければ、どの依頼文にも無い NO_ROUND_WORD を探して赤になる
CR_ROUND_WORD='import re
sys.stdout.reconfigure(encoding="utf-8")
seg = lambda t: [s.strip() for s in re.split("[\u3001\u3002\n]", t) if s.strip() and not re.search(r"[\"$`\\%]", s)]
other = g.COLD_PROMPT + g.NEW_PROMPT + g.SCREEN_PROMPT
pick = {"carry": [s for s in seg(g.FOLLOWUP_CARRY) if s not in g.FOLLOWUP_OPEN + g.FOLLOWUP_NOTE + other],
        "sure": [s for s in seg(g.FOLLOWUP_NOTE) if "sure" in s and "true" in s and s not in other]}[sys.argv[2]]
print(pick[0], end="")'
CR_CARRY_WORD=$("$PY_BIN" -c "$CR_LOAD"$'\n'"$CR_ROUND_WORD" "$ROOT/gates/hooks/coldread-gate.py" carry)
CR_SURE_WORD=$("$PY_BIN" -c "$CR_LOAD"$'\n'"$CR_ROUND_WORD" "$ROOT/gates/hooks/coldread-gate.py" sure)
expect_output 0 "${CR_CARRY_WORD:-NO_ROUND_WORD} が届いた" "3 回目の読み手には、前の回から残った物だけを止めよと頼む" \
    env COLDREAD_TEST_SESSION=carry1 "$CR_CASE" "$CR_CARRY_CFG" "$(cr_stub_sees "${CR_CARRY_WORD:-NO_ROUND_WORD}")" "$CR_POST"
env COLDREAD_TEST_SESSION=carry3 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=carry3 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "検査を通過" "3 回目からは、前の回の印の無い詰まりでは止めない" \
    env COLDREAD_TEST_SESSION=carry3 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_NEW_ONLY" "$CR_POST"
env COLDREAD_TEST_SESSION=carry3b "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=carry3b "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "疑問: (止めない) 詰まり: (語) 直しで足した ZZNEW" "印の無い詰まりは、疑問として書き手に返す" \
    env COLDREAD_TEST_SESSION=carry3b "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_NEW_ONLY" "$CR_POST"
# 印は carried のフィールドで見る。新しい指摘が text に「前の回」と書いても止める側に残さない
CR_STUB_LOOSE='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word=前の回の直しで足した ZZLOOSE が分からない"'
env COLDREAD_TEST_SESSION=carry4 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=carry4 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "検査を通過" "印が text に在るだけの詰まりでは止めない" \
    env COLDREAD_TEST_SESSION=carry4 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_LOOSE" "$CR_POST"
# 止める数は、本文を直すたびに前の回の止めた数より減る。前の回が 1 件なら、直した本文の 3 回目は印付きでも止めない
env COLDREAD_TEST_SESSION=carry5 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=carry5 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "検査を通過" "直した本文では、止める数が前の回の止めた数より減る(1 件なら 0 になって通る)" \
    env COLDREAD_TEST_SESSION=carry5 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_CARRIED" "$CR_POST_FIXED"
env COLDREAD_TEST_SESSION=carry2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
env COLDREAD_TEST_SESSION=carry2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "投稿を止めている詰まり" "3 回目からも、前の回から残った詰まりでは止める" \
    env COLDREAD_TEST_SESSION=carry2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_CARRIED" "$CR_POST"
# 2 回目からは、読み手が解けないと言い切った(sure)詰まりだけで止める。言い切っていない物は疑問として返す
# (gates/docs/coldread-stop-cost-2026-10-29.md の型 A。持ち主 2026-10-31 に採った)
CR_STUB_UNSURE='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/flow+unsure=ZZUNSURE の言い回しが引っかかる"'
env COLDREAD_TEST_SESSION=sure1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_BLOCK" "$CR_POST" >/dev/null 2>&1
expect_output 0 "疑問: (止めない。読み手が解けないと言い切っていない) 詰まり: (筋) ZZUNSURE" \
    "2 回目は、読み手が言い切っていない詰まりでは止めず、疑問として返す" \
    env COLDREAD_TEST_SESSION=sure1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_UNSURE" "$CR_POST"
expect_output 0 "投稿を止めている詰まり" "1 回目は、言い切っていない詰まりでも止める" \
    env COLDREAD_TEST_SESSION=sure2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_UNSURE" "$CR_POST"
expect_output 0 "${CR_SURE_WORD:-NO_ROUND_WORD} が届いた" "2 回目の読み手には、言い切れる物にだけ sure を付けよと頼む" \
    env COLDREAD_TEST_SESSION=sure2 "$CR_CASE" "$CR_CARRY_CFG" "$(cr_stub_sees "${CR_SURE_WORD:-NO_ROUND_WORD}")" "$CR_POST"
# 読み手が詰まりの根拠に引いた字(quotes)が本文に無い指摘は、1 回目から止めない(型 D)。引いた字が本文に在れば止める。
# 空白・頭と終わりの括弧・途中を省いた「…」は外して比べる
CR_STUB_MISQUOTE='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word=ZZMISQUOTE が分からない::本文に無い言い換えの文"'
expect_output 0 "疑問: (止めない。読み手が引いた字が本文に無い) 詰まり: (語) ZZMISQUOTE" \
    "読み手が引いた字が本文に無い詰まりでは止めず、疑問として返す" \
    env COLDREAD_TEST_SESSION=quote1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_MISQUOTE" "$CR_POST"
CR_STUB_QUOTED='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word=ZZQUOTED が分からない::「これは検査対象の…本文です。」"'
expect_output 0 "投稿を止めている詰まり" "引いた字が本文に在る詰まりでは止める(括弧と途中の「…」は外して比べる)" \
    env COLDREAD_TEST_SESSION=quote2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_QUOTED" "$CR_POST"
# 求めること・急ぐかの詰まり(cause の ask)は、文書の検査では止めず、投稿の前の検査では止める(型 B)
CR_STUB_ASK='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/ask=ZZASK 何を求めているか言えない" "stuck/word=ZZWORD が分からない"'
expect_output 0 "詰まり: (求めること・急ぐか) ZZASK" "投稿の前の検査は、求めること・急ぐかの詰まりで止める" \
    env COLDREAD_TEST_SESSION=ask1 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_ASK" "$CR_POST"
# 求めること・急ぐかの詰まりは本文に無い事への詰まりで写す字が無いので、引いた字が本文に無くても止める
CR_STUB_ASK_Q='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/ask=ZZASKQ 何を求めているか言えない::本文に無い言い換えの文"'
expect_output 0 "詰まり: (求めること・急ぐか) ZZASKQ" "求めること・急ぐかの詰まりは、引いた字が本文に無くても止める" \
    env COLDREAD_TEST_SESSION=ask2 "$CR_CASE" "$CR_CARRY_CFG" "$CR_STUB_ASK_Q" "$CR_POST"
# 画面を添えて読んだ返信では、画面(元の指摘など)の字を引いた詰まりも在る物として止める
CR_STUB_SCREEN_Q='cat >/dev/null; "$CR_PY" "$CR_REPLY_PY" "stuck/word=ZZSCREENQ が分からない::fixture 3 の略"'
expect_output 0 "投稿を止めている詰まり" "画面を添えて読んだ返信は、画面の字を引いた詰まりで止める" \
    env COLDREAD_TEST_SESSION=screenq "$CR_CASE" "$CR_CFG" "$CR_STUB_SCREEN_Q" "gh pr comment 9 --body '$CR_BODY $CR_PAD'" "$CR_GH"
expect_output 0 "DOC_ASK_OK" "文書の検査は、求めること・急ぐかの詰まりを止めない側(疑問)に移し、ほかの詰まりは止める" \
    env CLAUDE_CONFIG_DIR="$CR_CARRY_CFG" COLDREAD_READER_CMD="$CR_STUB_ASK" "$PY_BIN" -c "$CR_LOAD"$'\n''found = g.read_doc("本文")
stuck = [i["text"] for i in found["stuck"]]
moved = [i["text"] for i in found["question"]]
ok = stuck == ["ZZWORD が分からない"] and moved == ["(止めない。文書の検査は求めること・急ぐかで止めない) 詰まり: (求めること・急ぐか) ZZASK 何を求めているか言えない"]
print("DOC_ASK_OK" if ok else "BAD %s" % ascii((stuck, moved)))' "$ROOT/gates/hooks/coldread-gate.py"
# GitHub の画面で読む読み手には、#番号の参照と「本文」の指す先を解けた物として読ませる(型 C)
expect_output 0 "NUMBER_NOTE_OK" "スレッドと新しい PR・issue の読み手に #番号の読み方を、スレッドの読み手に「本文」の指す先を渡す" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''ok = g._NUMBER_NOTE in g.SCREEN_PROMPT and g._NUMBER_NOTE in g.NEW_PROMPT and g._NUMBER_NOTE not in g.COLD_PROMPT and g._BODY_REF_NOTE in g.SCREEN_PROMPT
print("NUMBER_NOTE_OK" if ok else "BAD")' "$ROOT/gates/hooks/coldread-gate.py"
# 持ち主の許しの口は外した。入力欄で撃たれるフックは無い
expect_output 0 "NO_PASS_MODE" "持ち主の許しの口はゲートにもフックの設定にも無い" \
    "$PY_BIN" -c "$CR_LOAD"$'\n''import os
h = open(os.path.join(os.path.dirname(sys.argv[1]), "hooks.json"), encoding="utf-8").read()
print("NO_PASS_MODE" if not hasattr(g, "owner_pass_main") and "UserPromptSubmit" not in h else "BAD")' "$ROOT/gates/hooks/coldread-gate.py"

