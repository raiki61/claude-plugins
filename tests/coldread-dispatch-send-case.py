"""coldread の検査の本体。tests/run.sh の expect_output "DISPATCH_SEND_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, shlex, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate, dest = root / "gates/hooks/coldread-gate.py", root / "gates/hooks/dest-gate.py"
cfg, calls = work / "cfg", work / "calls"
calls.mkdir(parents=True)
(cfg / "destgate").mkdir(parents=True)
(cfg / "destgate/allowlist").write_text("good/*\n", encoding="utf-8")

def hook(script, payload, reader=None, *args, job=None):
    # 会話の一時の置き場（CLAUDE_JOB_DIR）は継がない: WORK がその下に在ると、文書を一時の物として読まず、読み直さないことが空回りで緑になる。
    # 入口は sdk-cli にする（対話の会話〔cli〕の親の Stop は、待つ口の docs-check では読まない）
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_") and k != "CLAUDE_JOB_DIR"}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"), CLAUDE_CODE_ENTRYPOINT="sdk-cli")
    if reader:
        e["COLDREAD_READER_CMD"] = reader
    if job:
        e["CLAUDE_JOB_DIR"] = job
    r = subprocess.run([sys.executable, str(script), *args], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (script.name, args, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

def bash(command, reader, script=gate, job=None):
    out = hook(script, {"session_id": "d1", "cwd": str(work), "tool_name": "Bash", "tool_input": {"command": command}}, reader, job=job)
    return json.loads(out)["hookSpecificOutput"] if out else None

def stub(*findings):
    return ('n=$(ls "%s" | wc -l | tr -d " "); cat > "%s/$n.txt"; "$CR_PY" "$CR_REPLY_PY" %s'
            % (calls, calls, " ".join(shlex.quote(f) for f in findings)))
FIND, CLEAN = stub("stuck=『例の件』が何か分からない"), stub()
read = lambda: len(list(calls.iterdir()))
# 検査に通った投稿は許可（allow）を返さず、知らせ（additionalContext）だけを返す（利用者の権限の設定に任せる。タスク 76475f）
passed = lambda got: bool(got) and "permissionDecision" not in got and "検査を通過" in got.get("additionalContext", "")
D = "python3 %s" % (root / "works-dispatch/dispatch/dispatch.py").as_posix()
toml = sys.version_info >= (3, 11)   # tomllib の無い Python（3.10 以前）では頭書きを TOML として読まない
summary = work / "deliver.md"
summary.write_text("+++\nopen = []\n+++\n" + "例の件を直して main に入れた。" * 30, encoding="utf-8")

# 結果報告は AI の会話（依頼元）が読むので、持ち主に向けた問いが無ければ読み手を走らせずに通す（タスク d8829b・c64abc）
got = bash("%s --deliver %s" % (D, summary.as_posix()), FIND)
assert got is None and read() == 0, (got, read())
# 送った要約は、ターンの終わりのローカルの文書の読みが読み直さない（送った後に直せない指摘を出さない。タスク 5bb988）
hook(gate, {"session_id": "d1", "tool_input": {"file_path": str(summary)}}, None, "docs-record")
assert hook(gate, {"session_id": "d1", "hook_event_name": "Stop"}, FIND, "docs-check") == "" and read() == 0, \
    "送った要約をターンの終わりにまた読んだ（送った後に直せない指摘が出る）"
# 送っていない中身は今までどおり読む（上の読み直さないが、ターンの終わりの読みが止まっているせいでないことの確かめ）
summary.write_text(summary.read_text(encoding="utf-8") + "\n送る前に書き足した。", encoding="utf-8")
hook(gate, {"session_id": "d1", "tool_input": {"file_path": str(summary)}}, None, "docs-record")
assert hook(gate, {"session_id": "d1", "hook_event_name": "Stop"}, CLEAN, "docs-check") == "" and read() == 1, \
    "送っていない中身をターンの終わりに読まない"
# 頼み（--ask・--task）と足し（--note）の文は AI の会話どうしの文なので読まず、読めない形（変数）でも止めない
ask = "%s --ask claude-plugins/点検 --text '%s'" % (D, "gh の検査のタスクの文。" * 30)
assert bash(ask, FIND) is None and read() == 1, "タスクの文を読んだか止めた"
assert bash('%s --ask claude-plugins/点検 --brief %s' % (D, summary.as_posix()), FIND) is None and read() == 1
assert bash('%s --note 20261019-000000-abcdef --text "$BODY"' % D, FIND) is None and read() == 1, "足しを読めない形で止めた"
assert bash("%s --land 点検" % D, FIND) is None and read() == 1, "本文を運ばないコマンドを読んだ"
# 宛先の許可制（destgate）は GitHub の宛先を縛るもので、ローカルの会社の中で届くタスクを止めない（本文に gh の語が在っても）
assert bash(ask, None, dest) is None, "destgate が works-dispatch のタスクを宛先不明で止めた"
# 未解決の質問のうち担当者が持ち主（owner:choose・owner:confirm）の物は、持ち主が文脈を持たずに読むので、それだけを文脈ゼロで読む。
# 要約のほかの所と、ほかの担当者の疑問は読ませない。ファイルは替えない
front = ('+++\n[[open]]\nquestion = "次の版で何を直すかを決める"\nholder = "owner:choose"\n[[open]]\nquestion = "CI の赤を戻す"\n'
         'holder = "20261019-211527-dea487"\n+++\n')
opened = work / "opened.md"
opened.write_text(front + "残りの直しを分けて回した。" * 30, encoding="utf-8")
got = bash("%s --deliver %s" % (D, opened.as_posix()), FIND)
seen = (calls / ("%d.txt" % (read() - 1))).read_text(encoding="utf-8")
assert got and got["permissionDecision"] == "deny" and read() == 2 and "持ち主" in got["permissionDecisionReason"], got
assert "残りの直しを分けて回した" not in seen and "CI の赤を戻す" not in seen if toml else 'holder = "owner:choose"' in seen, seen[-400:]
assert not toml or "## 持ち主への問い\n- 次の版で何を直すかを決める 担当者: 持ち主（価値で選ぶ）\n" in seen, seen[-300:]
assert opened.read_text(encoding="utf-8").startswith(front), "要約のファイルの頭書きを替えた"
# 担当者が owner:confirm の問いも読む。形の違う頭書き（open が並びでない・holder が数字・dict でない要素）は落ちずに、読まずに通す
confirm = work / "confirm.md"
confirm.write_text('+++\n[[open]]\nquestion = "main に入れてよいか確かめる"\nholder = "owner:confirm"\n+++\n' + "直した。" * 80, encoding="utf-8")
got = bash("%s --deliver %s" % (D, confirm.as_posix()), CLEAN)
assert passed(got) and read() == 3, (got, read())
assert not toml or "main に入れてよいか確かめる 担当者: 持ち主（確認してからやる）" in (calls / "2.txt").read_text(encoding="utf-8")
for odd in ('open = "なし"', 'open = [1, 2]', '[[open]]\nquestion = 3\nholder = 4'):
    confirm.write_text("+++\n%s\n+++\n" % odd + "直した。" * 80, encoding="utf-8")
    assert bash("%s --deliver %s" % (D, confirm.as_posix()), FIND) is None and read() == 3, odd
# gh の投稿と結果報告が同じコマンドに並ぶときは、結果報告のほうが長くても gh の本文を読む（長い要約を添えて gh の本文を素通りさせない）
got = bash("gh release create v1 --notes '%s' && %s --deliver %s" % ("例の件を出した。" * 30, D, summary.as_posix()), FIND)
assert got and got["permissionDecision"] == "deny" and read() == 4 and "例の件を出した" in (calls / "3.txt").read_text(encoding="utf-8"), (got, read())
calls_before = read()
# 前の回から残った物だけで止める回（3 回目）に通しても、送った要約は覚える（持ち主への問いのほかは読んでいないので、全体を読んだかは問わない）
for n in (2, 3):
    opened.write_text(front.replace("決める", "決める（直し %d）" % n) + "残りの直しを分けて回した。" * 30, encoding="utf-8")
    got = bash("%s --deliver %s" % (D, opened.as_posix()), FIND)
assert passed(got) and read() == calls_before + 2, (got, read())
hook(gate, {"session_id": "d1", "tool_input": {"file_path": str(opened)}}, None, "docs-record")
assert hook(gate, {"session_id": "d1", "hook_event_name": "Stop"}, FIND, "docs-check") == "" and read() == calls_before + 2, \
    "持ち主への問いを読んで送った要約を、ターンの終わりにまた読んだ"
# dispatch.py を走らせる形と読めないコマンド（知らない起動の口）は通るが、取りこぼしの記録に旗と先頭の語を残す
assert bash("uv run /p/dispatch.py --deli %s" % summary.as_posix(), FIND) is None
rows = [l.split("\t")[1:] for l in (cfg / "coldread-gate/misses.log").read_text(encoding="utf-8").splitlines()]
assert ["--deliver", "uv"] in rows, rows
# 持ち主への問いは、要約が短くても読む(長さの足切りは要約の全体でなく、読む問いに掛けない)
short = work / "short.md"
short.write_text('+++\n[[open]]\nquestion = "出すかを決める"\nholder = "owner:choose"\n+++\n直した。', encoding="utf-8")
n = read()
got = bash("%s --deliver %s" % (D, short.as_posix()), FIND)
assert got and got["permissionDecision"] == "deny" and read() == n + 1, (got, read())
# gh の投稿と、持ち主への問いを持つ結果報告は 1 つのコマンドで送らせない(読み手を走らせず、分けて打つよう止める)
got = bash("gh release create v2 --notes '%s' && %s --deliver %s" % ("別の件を出した。" * 30, D, short.as_posix()), CLEAN)
assert got and got["permissionDecision"] == "deny" and "分けて" in got["permissionDecisionReason"] and read() == n + 1, got
# gh の本文を読んで通したときも、並んだ結果報告(持ち主への問いが無い・改行が CRLF)は送った物として覚える
crlf = work / "crlf.md"
crlf.write_bytes(("+++\r\nopen = []\r\n+++\r\n" + "例の件を片付けて返した。\r\n" * 30).encode("utf-8"))
got = bash("gh release create v3 --notes '%s' && %s --deliver %s" % ("三つ目の件を出した。" * 30, D, crlf.as_posix()), CLEAN)
assert passed(got) and read() == n + 2, (got, read())
hook(gate, {"session_id": "d1", "tool_input": {"file_path": str(crlf)}}, None, "docs-record")
assert hook(gate, {"session_id": "d1", "hook_event_name": "Stop"}, FIND, "docs-check") == "" and read() == n + 2, \
    "gh と並べて送った要約(CRLF)をターンの終わりにまた読んだ"
# 頭書きが TOML でない・知らないフィールドを持つ要約は、読む問いが無いので通す(送るかは works-dispatch が決める)
for odd in ("open = [", 'title = "x"\n[[open]]\nquestion = "出すかを決める"\nholder = "owner:choose"')[:2 if toml else 1]:
    short.write_text("+++\n%s\n+++\n" % odd + "直した。" * 80, encoding="utf-8")
    assert bash("%s --deliver %s" % (D, short.as_posix()), FIND) is None and read() == n + 2, odd
# 要約のファイルを解けない変数で渡す結果報告は、持ち主への問いが在るかを確かめられないので止める
got = bash('%s --deliver "$F"' % D, FIND)
assert got and got["permissionDecision"] == "deny" and "--deliver に渡すファイル" in got["permissionDecisionReason"] and read() == n + 2, got
# 知らせは、フックの環境に無い CLAUDE_JOB_DIR を渡せる形に挙げない(案内どおりに打ってまた止まらない)
assert "$CLAUDE_JOB_DIR" not in got["permissionDecisionReason"] and "~/" in got["permissionDecisionReason"], got
# 裏の会話の --deliver "$CLAUDE_JOB_DIR/tmp/…" は、フックの環境の値で解いて持ち主への問いを読む(タスク 8cac6e)。知らせも挙げる
job = work / "job"
(job / "tmp").mkdir(parents=True)
(job / "tmp/s.md").write_text('+++\n[[open]]\nquestion = "出すかを決める"\nholder = "owner:choose"\n+++\n直した。', encoding="utf-8")
got = bash('%s --deliver "$CLAUDE_JOB_DIR/tmp/s.md"' % D, FIND, job=str(job))
assert got and got["permissionDecision"] == "deny" and "持ち主" in got["permissionDecisionReason"] and read() == n + 3, (got, read())
got = bash('%s --deliver "$F"' % D, FIND, job=str(job))
assert got and "$CLAUDE_JOB_DIR" in got["permissionDecisionReason"] and read() == n + 3, got
# コマンドの中で入れ直しうる CLAUDE_JOB_DIR(リダイレクトの付いた代入・export の混ざった引数・declare -n)は解かずに止める
for pre in ("CLAUDE_JOB_DIR=/evil 2>/dev/null; ", "export FOO CLAUDE_JOB_DIR=/evil; ", "declare -n R=CLAUDE_JOB_DIR; R=/evil; "):
    got = bash('%s%s --deliver "$CLAUDE_JOB_DIR/tmp/s.md"' % (pre, D), FIND, job=str(job))
    assert got and "--deliver に渡すファイル" in got["permissionDecisionReason"] and read() == n + 3, (pre, got)
print("DISPATCH_SEND_OK")
