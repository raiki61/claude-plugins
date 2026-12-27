#!/usr/bin/env python3
"""判定表に載っているべき項目が実際に効いているかを確かめる。tests/py/test_gate_cases.py が起動する。

**期待値は判定表から読まず、ここに直接書く。** 表を走査して表と突き合わせる形は、
表からメンバーが落ちても反復回数が減るだけで赤くならない(実測で確認した恒真)。
下の一覧は gh 2.96.0 の `gh <group> <sub> --help` を走査して作った実測値で、
gh の側が変わったときはここを直す。

**リテラルで持つだけでは網羅は保証されない。** 手で選んだ標本は実装の表より小さくなり、
表からメンバーを消しても緑のままになる(5 巡目に実測。`-F` は 14 組中 7 組が未検査だった)。
そこで、ここのリテラルから作った鍵集合が実装の表の鍵集合と**一致する**ことを検査する
(片側だけ編集すると赤い)。倒れ先(deny の理由)も同じ形で、実装の文言集合と突合する。
"""
import ast
import glob
import io
import os
import pathlib
import sys
from collections.abc import Set as AbstractSet
import tempfile
import subprocess

import module_file

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

gate_path = os.path.join(os.path.dirname(__file__), "..", "gates", "hooks", "coldread-gate.py")
gate = module_file.load(gate_path, "coldread_gate")


def posting_bodies(command: str) -> tuple[list[str], list[str], bool]:
    """コマンド文字列から (本文候補, 検査できない本文の説明, 解析成否) を返す(ゲートのコマンドの解析 analyze の結果の 3 つ)。"""
    a = gate.analyze(command, None)
    return a.candidates, a.blocked, a.parsed

BODY = "これは検査対象の本文です。" * 20
PAD = "x" * 420
HEREDOC = "- <<'EOF'\n%s\n%s\nEOF" % (BODY, PAD)
TEXT = "'%s %s'" % (BODY, PAD)

# 本文を運ぶ旗 1 メンバー = ここ 1 行。鍵は (旗, サブコマンド) で、長い旗は綴りだけで
# 本文と見なすのでサブコマンドを None にする。下でこの鍵集合を実装の表と突き合わせる。
FLAG_CASES = [
    (("--body", None), "gh issue comment 1 --body %s" % TEXT),
    (("--notes", None), "gh release create v1 --notes %s" % TEXT),
    (("--comment", None), "gh issue close 1 --comment %s" % TEXT),
    (("--readme", None), "gh project edit 1 --readme %s" % TEXT),
    (("--body-file", None), "gh issue comment 1 --body-file %s" % HEREDOC),
    (("--notes-file", None), "gh release create v1 --notes-file %s" % HEREDOC),
    (("-b", ("issue", "comment")), "gh issue comment 1 -b %s" % TEXT),
    (("-b", ("issue", "create")), "gh issue create -b %s" % TEXT),
    (("-b", ("issue", "edit")), "gh issue edit 1 -b %s" % TEXT),
    (("-b", ("pr", "comment")), "gh pr comment 1 -b %s" % TEXT),
    (("-b", ("pr", "create")), "gh pr create -b %s" % TEXT),
    (("-b", ("pr", "edit")), "gh pr edit 1 -b %s" % TEXT),
    (("-b", ("pr", "merge")), "gh pr merge 1 -b %s" % TEXT),
    (("-b", ("pr", "revert")), "gh pr revert 1 -b %s" % TEXT),
    (("-b", ("pr", "review")), "gh pr review 1 -b %s" % TEXT),
    (("-b", ("discussion", "comment")), "gh discussion comment 1 -b %s" % TEXT),
    (("-b", ("discussion", "create")), "gh discussion create -b %s" % TEXT),
    (("-b", ("discussion", "edit")), "gh discussion edit 1 -b %s" % TEXT),
    (("-c", ("issue", "close")), "gh issue close 1 -c %s" % TEXT),
    (("-c", ("issue", "reopen")), "gh issue reopen 1 -c %s" % TEXT),
    (("-c", ("pr", "close")), "gh pr close 1 -c %s" % TEXT),
    (("-c", ("pr", "reopen")), "gh pr reopen 1 -c %s" % TEXT),
    (("-n", ("release", "create")), "gh release create v1 -n %s" % TEXT),
    (("-n", ("release", "edit")), "gh release edit v1 -n %s" % TEXT),
    (("-F", ("issue", "comment")), "gh issue comment 1 -F %s" % HEREDOC),
    (("-F", ("issue", "create")), "gh issue create -F %s" % HEREDOC),
    (("-F", ("issue", "edit")), "gh issue edit 1 -F %s" % HEREDOC),
    (("-F", ("pr", "comment")), "gh pr comment 1 -F %s" % HEREDOC),
    (("-F", ("pr", "create")), "gh pr create -F %s" % HEREDOC),
    (("-F", ("pr", "edit")), "gh pr edit 1 -F %s" % HEREDOC),
    (("-F", ("pr", "merge")), "gh pr merge 1 -F %s" % HEREDOC),
    (("-F", ("pr", "revert")), "gh pr revert 1 -F %s" % HEREDOC),
    (("-F", ("pr", "review")), "gh pr review 1 -F %s" % HEREDOC),
    (("-F", ("discussion", "comment")), "gh discussion comment 1 -F %s" % HEREDOC),
    (("-F", ("discussion", "create")), "gh discussion create -F %s" % HEREDOC),
    (("-F", ("discussion", "edit")), "gh discussion edit 1 -F %s" % HEREDOC),
    (("-F", ("release", "create")), "gh release create v1 -F %s" % HEREDOC),
    (("-F", ("release", "edit")), "gh release edit v1 -F %s" % HEREDOC),
]

# 旗の表に載っていない捕捉形(gh 呼び出しそのものの見つけ方)。表と 1 対 1 でないので
# 鍵集合の突合はせず、形ごとに 1 件ずつ置く。
POSTING = [
    ("gh gist create %s" % HEREDOC, "gist create -"),
    # 前置ラッパー越し
    ("env gh issue comment 1 --body %s" % TEXT, "env 前置"),
    ("command gh issue comment 1 --body %s" % TEXT, "command 前置"),
    ("exec gh issue comment 1 --body %s" % TEXT, "exec 前置"),
    ("nohup gh issue comment 1 --body %s" % TEXT, "nohup 前置"),
    ("/usr/local/bin/gh issue comment 1 --body %s" % TEXT, "絶対パス起動"),
    ("x1=1 gh issue comment 1 --body %s" % TEXT, "環境変数前置"),
    # 値を取る global 旗(空白・= ・密着の 3 形)
    ("gh -R o/r issue comment 1 -b %s" % TEXT, "-R 空白"),
    ("gh --repo o/r issue comment 1 -b %s" % TEXT, "--repo 空白"),
    ("gh --repo=o/r issue comment 1 -b %s" % TEXT, "--repo= 融合"),
    ("gh -Ro/r issue comment 1 -b %s" % TEXT, "-R 密着"),
    ("gh -X POST api repos/o/r/issues/1/comments -f body=%s" % TEXT, "-X 空白"),
    ("gh --method=POST api repos/o/r/issues/1/comments -f body=%s" % TEXT, "--method= 融合"),
    ("gh -H X-F:b api repos/o/r/issues/1/comments -f body=%s" % TEXT, "-H 空白"),
    ("gh --header X-F:b api repos/o/r/issues/1/comments -f body=%s" % TEXT, "--header 空白"),
    ("gh -HX-F:b api repos/o/r/issues/1/comments -f body=%s" % TEXT, "-H 密着"),
    # リダイレクトを挟んでも本文を見失わない
    ("gh issue comment 1 --body %s > /dev/null" % TEXT, "> 後置"),
    ("gh issue comment 1 --body %s >> /tmp/log" % TEXT, ">> 後置"),
    ("gh issue comment 1 --body %s 2>&1" % TEXT, "2>&1 後置"),
    ("gh issue comment 1 --body >&2 %s" % TEXT, ">& 挟み"),
    ("gh issue comment 1 --body <&3 %s" % TEXT, "<& 挟み"),
    ("gh issue comment 1 --body &> /dev/null %s" % TEXT, "&> 挟み"),
    ("gh issue comment 1 --body >| /tmp/f %s" % TEXT, ">| 挟み"),
    ("gh issue comment 1 --body < /tmp/in %s" % TEXT, "< 挟み"),
]

# 長い旗でも本文でない例外 1 メンバー = ここ 1 行(鍵集合を実装と突合する)
NOT_BODY_CASES = [
    (("--comment", ("pr", "review")), "gh pr review 1 --comment %s" % TEXT),
]
# 投稿でないサブコマンド 1 メンバー = ここ 1 行(同上)
NON_POSTING_CASES = [
    (("secret", "set"), "gh secret set K --body %s" % TEXT),
    (("variable", "set"), "gh variable set V --body %s" % TEXT),
]
# 前置ラッパー 1 メンバー = ここ 1 行(同上。本文の検出は POSTING 側で見る)
WRAPPER_CASES = [
    ("env", "env gh issue comment 1 --body %s" % TEXT),
    ("command", "command gh issue comment 1 --body %s" % TEXT),
    ("exec", "exec gh issue comment 1 --body %s" % TEXT),
    ("nohup", "nohup gh issue comment 1 --body %s" % TEXT),
    ("time", "time gh issue comment 1 --body %s" % TEXT),
    # timeout は時間の値(位置引数 1 つ)と -s・-k の値を読み飛ばす(読み飛ばさないと gh が見えず素通しだった)
    ("timeout", "timeout -s KILL -k 5 180 gh issue comment 1 --body %s" % TEXT),
    ("gtimeout", "gtimeout --signal=TERM 2m gh issue comment 1 --body %s" % TEXT),
    # nice・sudo などは値を取る旗の値ごと読み飛ばす(前置に入れていなかった頃は gh が見えず素通しだった)
    ("nice", "nice -n 19 gh issue comment 1 --body %s" % TEXT),
    ("sudo", "sudo -u $USER gh issue comment 1 --body %s" % TEXT),
    ("doas", "doas -u root gh issue comment 1 --body %s" % TEXT),
    ("stdbuf", "stdbuf -o L gh issue comment 1 --body %s" % TEXT),
    ("caffeinate", "caffeinate -t 60 gh issue comment 1 --body %s" % TEXT),
    ("ionice", "ionice -c 3 gh issue comment 1 --body %s" % TEXT),
    ("arch", "arch -arch arm64 gh issue comment 1 --body %s" % TEXT),
    ("chronic", "chronic gh issue comment 1 --body %s" % TEXT),
    ("unbuffer", "unbuffer -p gh issue comment 1 --body %s" % TEXT),
    ("builtin", "builtin command gh issue comment 1 --body %s" % TEXT),
    ("coproc", "coproc C { gh issue comment 1 --body %s; }" % TEXT),
]
# シェルの予約語 1 メンバー = ここ 1 行。( gh … ) は元からゲートに掛かるのに { gh …; } は抜ける、
# という「書き方だけで片方が抜ける」状態だったので、全メンバーを実際に発火させて突合する
RESERVED_CASES = [
    ("{", "{ gh issue comment 1 --body %s; }" % TEXT),
    ("!", "! gh issue comment 1 --body %s" % TEXT),
    ("then", "if true; then gh issue comment 1 --body %s; fi" % TEXT),
    ("else", "if false; then true; else gh issue comment 1 --body %s; fi" % TEXT),
    ("elif", "if false; then true; elif gh issue comment 1 --body %s; then :; fi" % TEXT),
    ("do", "while true; do gh issue comment 1 --body %s; break; done" % TEXT),
    ("if", "if gh issue comment 1 --body %s; then :; fi" % TEXT),
    ("while", "while gh issue comment 1 --body %s; do break; done" % TEXT),
    ("until", "until gh issue comment 1 --body %s; do :; done" % TEXT),
]
# 値を取る global 旗 1 メンバー = ここ 1 行(同上)
GLOBAL_FLAG_CASES = [
    ("-R", "gh -R o/r issue comment 1 -b %s" % TEXT),
    ("--repo", "gh --repo o/r issue comment 1 -b %s" % TEXT),
    ("-H", "gh -H X-F:b api repos/o/r/issues/1/comments -f body=%s" % TEXT),
    ("--header", "gh --header X-F:b api repos/o/r/issues/1/comments -f body=%s" % TEXT),
    ("-X", "gh -X POST api repos/o/r/issues/1/comments -f body=%s" % TEXT),
    ("--method", "gh --method POST api repos/o/r/issues/1/comments -f body=%s" % TEXT),
]

# 投稿でない形(値を読み役へ送らない・止めない)
QUIET = [
    ("gh pr checkout 1 -b feature/%s" % ("x" * 300), "pr checkout -b はブランチ名"),
    ("gh repo sync -b main # %s" % PAD, "repo sync -b はブランチ名"),
    ("gh issue develop 5 -n branch/%s" % ("x" * 300), "issue develop -n はブランチ名"),
    ("gh issue view 12 -c # %s %s" % (PAD, BODY), "issue view -c は --comments"),
    ("gh pr status -c # %s %s" % (PAD, BODY), "pr status -c は --conflict-status"),
    ("gh run download 5 -n name/%s" % ("x" * 300), "run download -n は --name"),
    ("gh workflow run w.yml -F key=%s" % TEXT, "workflow run -F は field"),
    ("gh pr view 12 --json state # %s" % PAD, "読み取り"),
    ("gh api graphql -f query='query { repository { name } }' # %s" % PAD, "graphql の読み取り"),
    # works-dispatch(部署に頼みを配るプラグイン)の、送らないコマンドと、dispatch.py の名前を書くだけのコマンド
    ("python3 /p/dispatch/dispatch.py --deliver /no/such.md --help", "dispatch.py の --help"),
    ("python3 /p/dispatch/dispatch.py --land 点検 # %s" % PAD, "dispatch.py の本文を運ばない旗"),
    ("git add works-dispatch/dispatch/dispatch.py --text # %s" % PAD, "dispatch.py を走らせないコマンド"),
    ("python3 /p/dispatch/dispatch.py --ask x -- --text %s" % TEXT, "dispatch.py の -- より後"),
    ("python3 /p/dispatch/dispatch.py --deliver /no/such.md --dry", "dispatch.py の --dry-run(頭だけの綴り)"),
    # タスク・足しの文は AI の会話どうしの文なので読まず、読めない形でも止めない(タスク d8829b)
    ("bash /p/hooks/run-python.sh /p/dispatch/dispatch.py --ask claude-plugins/点検 --text %s" % TEXT, "dispatch.py の --text"),
    ("python3 /p/dispatch/dispatch.py --task t --branch b --bri /tmp/brief.md # %s" % PAD, "dispatch.py の --brief"),
    ("python3 /p/dispatch/dispatch.py --ask x --brief rel/brief.md # %s" % PAD, "dispatch.py の --brief の決まらないパス"),
    ('python3 /p/dispatch/dispatch.py --ask x --text "$BODY" # %s' % PAD, "dispatch.py の --text の変数"),
]

# 本文ファイルの倒れ先を発火させる実物のファイル(一時フォルダに置き、終わりに消す)。コマンドに埋めるパスは / で区切る——
# Windows の Bash のツールは Git Bash なので、C:\Users\… の \ は引用しないとシェルに落とされる(C:/Users/… は Git Bash でも読める)
_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
OK_FILE = pathlib.Path(_tmp.name, "ok.md").as_posix()
BIG = pathlib.Path(_tmp.name, "big.md").as_posix()
LATIN = pathlib.Path(_tmp.name, "latin.md").as_posix()
with open(OK_FILE, "w", encoding="utf-8") as f:
    f.write(BODY + PAD)
with open(BIG, "w", encoding="utf-8") as f:
    f.write("x" * (gate.MAX_LEN + 1))
pathlib.Path(LATIN).write_bytes(b"\xff\xfe not utf-8 " + PAD.encode())

# works-dispatch の dispatch.py の本文を運ぶ旗 1 つ = ここ 1 行(鍵は旗の綴り)。実装の DISPATCH_BODY_FLAGS と突き合わせる。
# 走らせ方は python3 で直に書く形と、スキルが書く run-python.sh を挟む形の両方
DISPATCH = "python3 /p/works-dispatch/dispatch/dispatch.py"
DISPATCH_CASES = [
    ("--deliver", "%s --deliver %s" % (DISPATCH, OK_FILE)),
]
# 旗の頭だけの綴り・= で値を付ける形・標準入力(argparse はどれも受ける)・走らせる語と dispatch.py の間に旗が在る形・
# dispatch.py か run-python.sh を直に打つ形
DISPATCH_FORMS = [
    "python3 -X utf8 /p/dispatch/dispatch.py --deliver %s" % OK_FILE,
    "bash /p/hooks/run-python.sh --min 3.11 /p/dispatch/dispatch.py --deliver %s" % OK_FILE,
    "./run-python.sh /p/dispatch/dispatch.py --deliver %s" % OK_FILE,
    "/p/dispatch/dispatch.py --deliver %s" % OK_FILE,
    "%s --deli=%s --again" % (DISPATCH, OK_FILE),
    "%s --deliver %s" % (DISPATCH, HEREDOC),
]

# 倒れ先 1 つ = ここ 1 行。実装の blocked.append の文言集合と一致することを下で検査する。
# 「本文旗の値を判定できない」は表に知らない種別が入ったときの唯一の倒れ先なので、
# 検査用の旗を一時的に表へ挿して発火させる(下の PATCH_FLAG)。
PATCH_FLAG = "--zz-test-unknown-kind"
BLOCKED_CASES = [
    ("サブコマンドを特定できない", "gh --unknown-flag=x issue comment 1 -b %s" % TEXT),
    ("別プロセスからの stdin 渡し", "cat /tmp/b.md | gh issue comment 1 --body-file - # %s" % PAD),
    # --input - は別分岐。理由まで見ないと、末尾のガード(本文旗の値を判定できない)が
    # 肩代わりして deny になるので、分岐を消しても気付けない(5 巡目に変異で実測)
    ("別プロセスからの stdin 渡し",
     "cat /tmp/p.json | gh api repos/o/r/issues/1/comments --input - # %s" % PAD),
    # 本文ファイルを読む口(ctx)の無い呼び手だけが倒れる先。コマンドの解析(analyze)は口を必ず渡すので、classify を直に呼ぶ
    ("実ファイル指定", None),
    ("本文ファイルを読めない", "gh issue comment 1 --body-file /no/such/dir/real.md # %s" % PAD),
    ("本文ファイルが通常のファイルでない", "gh issue comment 1 --body-file / # %s" % PAD),
    ("本文ファイルが上限より大きい", "gh issue comment 1 --body-file %s # %s" % (BIG, PAD)),
    ("本文ファイルが UTF-8 でない", "gh issue comment 1 --body-file %s # %s" % (LATIN, PAD)),
    ("本文ファイルのパスが決まらない", "gh issue comment 1 --body-file rel/body.md # %s" % PAD),
    ("区切りを引用しないヒアドキュメントの展開",
     "gh issue comment 1 --body-file - <<EOF\n$HOME %s\nEOF" % PAD),
    ("本文ファイルを同じコマンドの中で書き換えうる",
     "cp /tmp/a %s && gh issue comment 1 --body-file %s # %s" % (OK_FILE, OK_FILE, PAD)),
    ("変数・コマンド置換渡し", 'gh issue comment 1 --body "$BODY" # %s' % PAD),
    ("JSON として読めない --input",
     "gh api repos/o/r/issues/1/comments --input - <<'EOF'\n{\"body\": ここは JSON でない %s\nEOF" % PAD),
    ("JSON の本文の位置を特定できない",
     "gh api -X PUT /repos/o/r/actions/secrets/K --input - <<'EOF'\n{\"encrypted_value\": \"%s\"}\nEOF" % PAD),
    ("graphql mutation の本文を取り出せない",
     "gh api graphql -f query='mutation($b: String!) { addComment(input:{body: $b}) { x } }' # %s" % PAD),
    # query も本文の旗と同じ決まりで読み、読めなければ mutation かも分からないので止める
    ("graphql の query を読めない", 'gh api graphql -f query="$Q" # %s' % PAD),
    ("本文旗の値を判定できない", "gh issue comment 1 %s %s" % (PATCH_FLAG, TEXT)),
    # $'…' の中の \c(制御の字)は開かずに止める(shield_heredocs の _ansi_c)
    ("$'…' の引用を読めない", "gh issue comment 1 --body $'%s\\cA' # %s" % (BODY, PAD)),
    # xargs・find -exec が足す語は本文の旗にもなりうる(gh_calls の FED_MARK・FED_WORD)。本文の旗の後ろの {} は、--body を
    # 重ねると後ろが勝つので止める(fed_word_risk)
    ("xargs・find -exec などが足す引数", "printf '%%s\\n' 12 | xargs -I{} gh issue comment 12 --body %s {}" % TEXT),
    # works-dispatch の送るコマンドも、gh と同じ口(coldread_values の BodySink)で倒れる
    ("別プロセスからの stdin 渡し", "cat /tmp/b.md | %s --deliver - # %s" % (DISPATCH, PAD)),
    ("本文ファイルのパスが決まらない", "%s --deliver rel/summary.md # %s" % (DISPATCH, PAD)),
]

failures = []


def bodies_of(command: str) -> tuple[list[str], list[str], bool]:
    candidates, blocked, parsed = posting_bodies(command)
    return [c for c in candidates if len(c.strip()) >= 200], blocked, parsed


def compare_keys(what: str, expected: AbstractSet[object], actual: AbstractSet[object]) -> None:
    missing = sorted(map(str, expected - actual))
    extra = sorted(map(str, actual - expected))
    if missing:
        failures.append("%s: この検査に在って実装に無い — %s" % (what, missing))
    if extra:
        failures.append("%s: 実装に在ってこの検査に無い(未検査のメンバー) — %s" % (what, extra))


# 鍵集合の突合。片側だけ編集すると赤くなるので、表を増やしたら検査も増える。
impl_flag_keys = {(flag, None) for flag in gate.LONG_TEXT_FLAGS}
for flag, (_kind, subs) in gate.SHORT_TEXT_FLAGS.items():
    impl_flag_keys |= {(flag, sub) for sub in subs}
compare_keys("本文を運ぶ旗", {key for key, _ in FLAG_CASES}, impl_flag_keys)
compare_keys("長い旗の本文でない例外", {key for key, _ in NOT_BODY_CASES}, set(gate.LONG_FLAG_NOT_BODY))
compare_keys("投稿でないサブコマンド", {key for key, _ in NON_POSTING_CASES}, set(gate.NON_POSTING))
compare_keys("前置ラッパー", {key for key, _ in WRAPPER_CASES}, set(gate.WRAPPERS))
compare_keys("シェルの予約語", {key for key, _ in RESERVED_CASES}, set(gate.RESERVED))
compare_keys("値を取る global 旗", {key for key, _ in GLOBAL_FLAG_CASES}, set(gate.GLOBAL_VALUE_FLAGS))
compare_keys("works-dispatch の本文を運ぶ旗", {key for key, _ in DISPATCH_CASES}, set(gate.DISPATCH_BODY_FLAGS))

# 取りこぼし計器(misses.log)の綴りは権威表から導出しているが、導出を手書きに戻されたら
# 気付けるよう、表の全メンバーを計器に当てて突合する。計器が旗を知らないまま増えると、
# 最も新しい=最も取りこぼしやすい旗のところで押し出しの量だけが黙って数えられなくなる
for _flag in set(gate.LONG_TEXT_FLAGS) | gate.API_BODY_FLAGS:
    if not gate.BODY_FLAG_RE.search("gh x %s v" % _flag):
        failures.append("miss 計器: 本文旗 %s を知らない(権威表とずれた)" % _flag)

# 倒れ先の文言も同じ形で突合する。実装から機械で読むので、理由を足したら検査も足すまで赤い。
# 入口と、隣の役目ごとに分けた部品(coldread_*.py)の全部を読む(止めた理由は coldread_values・coldread_classify・coldread_body などに在る)
gate_dir = os.path.dirname(os.path.abspath(gate_path))
trees = [ast.parse(io.open(p, encoding="utf-8").read())
         for p in [gate_path, *sorted(glob.glob(os.path.join(gate_dir, "coldread_*.py")))]]
impl_reasons = {
    node.args[0].value
    for tree in trees
    for node in ast.walk(tree)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    and node.func.attr == "append" and isinstance(node.func.value, ast.Name)
    and node.func.value.id == "blocked" and node.args
    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
} | set(gate.FILE_FAILED.values())   # 本文ファイルを読まなかった理由は、字でなく表から積む
compare_keys("止めた理由", {reason for reason, _ in BLOCKED_CASES}, impl_reasons)

# 本文を拾えるべき形
for _key, command in FLAG_CASES:
    bodies, blocked, parsed = bodies_of(command)
    if not bodies:
        failures.append("%s: 本文を拾えていない (blocked=%s parsed=%s)" % (_key, blocked, parsed))
for command, why in POSTING + [(c, str(k)) for k, c in WRAPPER_CASES + RESERVED_CASES + DISPATCH_CASES] + [
        (c, "works-dispatch の形") for c in DISPATCH_FORMS]:
    bodies, blocked, parsed = bodies_of(command)
    if not bodies:
        failures.append("%s: 本文を拾えていない (blocked=%s parsed=%s)" % (why, blocked, parsed))

# 逃げ道 COLDREAD_SKIP=1 はエージェントに使わせない(持ち主の判断 2026-10-16)。どの前置の形で書かれても、
# 本文は今までどおり拾われる(書いた事実の記録に使う wants_skip も同じ前置を読む)
for why, command in WRAPPER_CASES + RESERVED_CASES:
    skipped = command.replace("gh ", "COLDREAD_SKIP=1 gh ", 1)
    if not bodies_of(skipped)[0]:
        failures.append("%s: 逃げ道を前置すると本文を拾えない" % why)
    if not gate.wants_skip(skipped):
        failures.append("%s: 逃げ道を書いた事実を読めない" % why)

# 素通しであるべき形
for command, why in QUIET + [(c, str(k)) for k, c in NOT_BODY_CASES + NON_POSTING_CASES]:
    bodies, blocked, parsed = bodies_of(command)
    if bodies or blocked:
        failures.append("%s: 素通しのはずが反応した (bodies=%s blocked=%s)"
                        % (why, [len(b) for b in bodies], blocked))

# graphql の mutation からは body: のフィールドの値だけを取り出す。丸ごと取り出すと body 以外のフィールドに
# 書かれた値(ID・トークン・設定値)まで読み役へ渡る。deny になるかどうかでは検出できないので、候補の中身を見る
SECRET = "DB_PASSWORD=hunter2"
MUTATION = ("gh api graphql -f query='mutation { u(input:{subjectId: \"\"\"%s%s\"\"\", "
            "body: \"\"\"%s\"\"\"}) }'" % (SECRET, PAD, BODY))
mutation_candidates = posting_bodies(MUTATION)[0]
if any(SECRET in c for c in mutation_candidates) or not any(BODY in c for c in mutation_candidates):
    failures.append("graphql mutation から body: のフィールドだけを取り出していない(非 body の値が読み役へ渡るか、本文を落とす) — %s"
                    % [c[:40] for c in mutation_candidates])

# 倒れ先: 理由ごとに、その理由で実際に止まることを確かめる
gate.LONG_TEXT_FLAGS[PATCH_FLAG] = "zz-unknown-kind"
try:
    for reason, blocked_command in BLOCKED_CASES:
        if blocked_command is None:
            blocked, parsed = gate.classify(["gist", "create", "/tmp/real.md"], [])[1], True
        else:
            _bodies, blocked, parsed = bodies_of(blocked_command)
        if reason not in blocked:
            failures.append("倒れ先 %r で止まらない (blocked=%s parsed=%s)" % (reason, blocked, parsed))
finally:
    del gate.LONG_TEXT_FLAGS[PATCH_FLAG]
    _tmp.cleanup()

# 読み手の記録と依頼元の結合も、このゲートの既存の試験入口から回す。失敗した出力と終了コードを落とさない。
usage = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "coldread-usage-case.py")], capture_output=True)
if usage.returncode:
    sys.stdout.write(usage.stdout.decode("utf-8", "replace"))
    sys.stderr.write(usage.stderr.decode("utf-8", "replace"))
    failures.append("読み手の使用量記録の試験が失敗した")

# コマンドを読む決まりの試験(本文・書き手・前置の後ろの gh・走る場所)も同じ入口から回す(前の版の本体を引数に渡すと、その版が守らない決まりが赤になる)
rules = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "coldread-rules-case.py")], capture_output=True)
if rules.returncode:
    sys.stdout.write(rules.stdout.decode("utf-8", "replace"))
    sys.stderr.write(rules.stderr.decode("utf-8", "replace"))
    failures.append("コマンドを読む決まりの試験が失敗した")

if failures:
    for failure in failures:
        print("表の検査で漏れ: " + failure)
    sys.exit(1)
print("TABLE_OK")
