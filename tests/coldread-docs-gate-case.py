"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_GATE_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import importlib.util, json, os, pathlib, re, shlex, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls = work / "cfg", work / "calls"
calls.mkdir()
# 代役の答えには modelUsage が無い。親のモデル読み替えと設定フォルダを継がず、試験の設定で読む。
for k in [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "COLDREAD_"))]:
    del os.environ[k]
os.environ["CLAUDE_CONFIG_DIR"] = str(cfg)
spec = importlib.util.spec_from_file_location("gate_docs", gate)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

def run(mode, payload, reader=None, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    # 文書は一時フォルダの下(WORK)に置くので、一時の置き場のルートを別の所に向けて、git の外の文書として読ませる
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"), **env)
    if reader:
        e["COLDREAD_READER_CMD"] = reader
    r = subprocess.run([sys.executable, str(gate), mode], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

# 読み手の差し替え: 呼ばれるたびに受けた依頼文を calls/ に 1 本ずつ残し、決まった答え(tests/coldread-reply.py の引数)を返す
def stub(*findings):
    return ('n=$(ls "%s" | wc -l | tr -d " "); cat > "%s/$n.txt"; "$CR_PY" "$CR_REPLY_PY" %s'
            % (calls, calls, " ".join(shlex.quote(f) for f in findings)))
FIND = stub("stuck=『例の方針』が何か分からない", "guess=方針は決まっていると読んだ")
CLEAN = stub()

def doc(name, text):
    f = work / name
    f.write_text(text, encoding="utf-8")
    return str(f)

long_text = "# 手順\n\n" + "例の方針どおりに進める。" * 40
a = doc("a.md", long_text)
b = doc("b.txt", "短い")
c = doc("c.md", "coldwrite:skip\n" + "あ" * 400)
d = doc("d.rst", "coldread:skip\n" + "あ" * 400)
code = doc("e.py", "x = 1\n" * 200)
for f in (a, b, c, d, code):
    run("docs-record", {"session_id": "s1", "tool_input": {"file_path": f}})
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": a}})   # 同じ文書を 2 度書いても読むのは 1 回
pending = (cfg / "coldread-gate/docs/s1.pending").read_text(encoding="utf-8").split()
assert code not in pending and a in pending, f"記録が文書の拡張子だけを拾っていない: {pending}"

out = json.loads(run("docs-check", {"session_id": "s1", "hook_event_name": "Stop"}, FIND))
ctx = out["hookSpecificOutput"]
assert ctx["hookEventName"] == "Stop" and "decision" not in out, f"止めずに続けさせる形でない: {out}"
# 親の会話には指摘の全文を積まない: 全文はファイルに書き、知らせは本数・件数・場所・サブエージェントに渡す指示だけ
note = ctx["additionalContext"]
assert "例の方針" not in note and "1 本" in note and "詰まり 1 件" in note and "推測で埋めた箇所 1 件" in note, note
assert "サブエージェント" in note and "意図と違う" in note, f"サブエージェントに渡して直させ、推測で埋めた箇所だけ親が見る、の指示が無い: {note}"
# 直させるサブエージェントのモデルと effort は使う側の指示ファイルの決まりに従わせる(gates にはモデルの名前を書かない)
assert g.DOC_FIXER in note and "sonnet" not in g.DOC_FIXER.lower(), f"直させるサブエージェントのモデルと effort の指示が無い: {note}"
written = list((cfg / "coldread-gate/docs/findings").iterdir())
assert len(written) == 1 and str(written[0]) in note, (written, note)
full = written[0].read_text(encoding="utf-8")
assert "例の方針" in full and a in full and "方針は決まっていると読んだ" in full, f"書き出したファイルに指摘の全文が無い: {full}"
got = sorted(calls.iterdir())
assert len(got) == 1, f"読んだのは a.md の 1 本だけのはず（300 字未満・2 つの印・同じ文書の 2 度目は読まない）: {len(got)} 回"
prompt = got[0].read_text(encoding="utf-8")
assert prompt == g.COLD_PROMPT + long_text, "投稿と同じ依頼文（COLD_PROMPT）に本文を足した物が読み手に渡っていない"
assert not (cfg / "coldread-gate/docs/s1.pending").exists(), "読んだ後に待ちの一覧が残る（次のターンにまた読む）"

# 同じ中身は読み直さない。変えたら読む
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": a}})
assert run("docs-check", {"session_id": "s1"}, FIND) == "" and len(list(calls.iterdir())) == 1, "同じ中身を読み直した"
pathlib.Path(a).write_text(long_text + "\n直した。", encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": a}})
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 2, "直した文書を読まないか、CLEAN で何かを返した"

# 読み手が起きなくても作業は止めない（終了コード 0）。読めなかった文書を名指す
pathlib.Path(a).write_text(long_text + "\n2 度目。", encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": a}})
down = json.loads(run("docs-check", {"session_id": "s1"}, "cat >/dev/null; exit 3"))
assert "読めなかった" in down["hookSpecificOutput"]["additionalContext"], down
# 報告の形でない出力（認証切れ）を CLEAN と読まない
pathlib.Path(a).write_text(long_text + "\n3 度目。", encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": a}})
odd = json.loads(run("docs-check", {"session_id": "s1"}, "cat >/dev/null; echo 'Failed to authenticate'"))
assert "読めなかった" in odd["hookSpecificOutput"]["additionalContext"], odd
# 読めなかった訳が書き手に分かる(時間切れなら上限の秒、ほかは起動できなかった訳)
assert "読み手を起動できなかった" in down["hookSpecificOutput"]["additionalContext"], down
assert "420 秒で時間切れ" in g._down_reason(subprocess.TimeoutExpired(["claude"], 420)), g._down_reason(subprocess.TimeoutExpired(["claude"], 420))

# 切る口と、読み手の中での入れ子
run("docs-record", {"session_id": "s2", "tool_input": {"file_path": a}}, COLDREAD_DOCS_OFF="1")
run("docs-record", {"session_id": "s3", "tool_input": {"file_path": a}}, COLDREAD_IN_READER="1")
assert not any((cfg / "coldread-gate/docs").glob("s[23].pending")), "COLDREAD_DOCS_OFF か読み手の中で記録した"

# docs.log に読みにかかった秒が残る(読めた・読めなかったの両方)
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
assert re.search(r"^\S+ \S+\tfinding\t\d+\t\d+s\te=%s\tsid=" % g.DOC_EFFORT, log, re.M) and re.search(r"^\S+ \S+\tclean\t\d+\t\d+s\te=", log, re.M), log
assert re.search(r"^\S+ \S+\treader-down\t.*\t\d+s\te=%s\tsid=" % g.DOC_EFFORT, log, re.M), log

# ターンの終わりを塞がない: 対話の会話(入口 cli)の親の Stop は、待つ口(docs-check)は読まずに、裏の口(docs-check-async)が
# 読み、指摘を標準エラーに書いて 2 で終わる(asyncRewake が会話を呼び起こす)。画面の無い会話(sdk-cli)と入口の分からない会話は
# 待つ口が読み、裏の口は読まない。サブエージェントの終わりは裏の口では読まない
def raw(mode, payload, reader, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"), COLDREAD_READER_CMD=reader, **env)
    return subprocess.run([sys.executable, str(gate), mode], input=json.dumps(payload).encode("utf-8"),
                          capture_output=True, env=e, timeout=60)
def touch(session, n, agent=None):
    pathlib.Path(a).write_text(long_text + "\n%s の %d 度目。" % (session, n), encoding="utf-8")
    run("docs-record", {"session_id": session, "tool_input": {"file_path": a}, **({"agent_id": agent} if agent else {})})
before = len(list(calls.iterdir()))
touch("s5", 1)
quiet = raw("docs-check", {"session_id": "s5", "hook_event_name": "Stop"}, FIND, CLAUDE_CODE_ENTRYPOINT="cli")
assert quiet.returncode == 0 and quiet.stdout == b"" and (cfg / "coldread-gate/docs/s5.pending").exists(), "対話の会話で待つ口が読んだ"
woke = raw("docs-check-async", {"session_id": "s5", "hook_event_name": "Stop"}, FIND, CLAUDE_CODE_ENTRYPOINT="cli")
told = woke.stderr.decode("utf-8")
assert woke.returncode == 2 and woke.stdout == b"" and "直前のターン" in told and "詰まり 1 件" in told, (woke.returncode, told)
assert len(list(calls.iterdir())) == before + 1 and not (cfg / "coldread-gate/docs/s5.pending").exists()
touch("s5", 2)
calm = raw("docs-check-async", {"session_id": "s5", "hook_event_name": "Stop"}, CLEAN, CLAUDE_CODE_ENTRYPOINT="cli")
assert calm.returncode == 0 and calm.stderr == b"" and len(list(calls.iterdir())) == before + 2, "裏の口が CLEAN で会話を呼び起こした"
# /clear で終わった会話の分の知らせは、前の会話の id と、意図を確かめられない推測の扱いを書く(終わり方が clear でなければ今までどおり)
run("docs-session-end", {"session_id": "s5", "hook_event_name": "SessionEnd", "reason": "other"})
assert not (cfg / "coldread-gate/docs/cleared").exists(), "/clear でない終わりを覚えた"
run("docs-session-end", {"session_id": "s5", "hook_event_name": "SessionEnd", "reason": "clear"})
touch("s5", 9)
gone = raw("docs-check-async", {"session_id": "s5", "hook_event_name": "Stop"}, FIND, CLAUDE_CODE_ENTRYPOINT="cli").stderr.decode("utf-8")
assert "/clear で終わった前の会話(id s5)" in gone and "確かめられないものは直さずに残す" in gone and "この会話で見て" not in gone and g.DOC_FIXER in gone, gone
assert "この会話で見て" in told and "/clear" not in told, "/clear の前でない会話の知らせが変わった"
for entry in ("sdk-cli", None):
    touch("s6", 3 if entry else 4)
    env = {"CLAUDE_CODE_ENTRYPOINT": entry} if entry else {}
    idle = raw("docs-check-async", {"session_id": "s6", "hook_event_name": "Stop"}, FIND, **env)
    assert idle.returncode == 0 and (cfg / "coldread-gate/docs/s6.pending").exists(), f"画面の無い会話({entry})で裏の口が読んだ"
    waited = raw("docs-check", {"session_id": "s6", "hook_event_name": "Stop"}, FIND, **env)
    assert waited.returncode == 0 and "詰まり 1 件" in json.loads(waited.stdout)["hookSpecificOutput"]["additionalContext"], entry
touch("s7", 5, agent="agent-q")
sub_bg = raw("docs-check-async", {"session_id": "s7", "agent_id": "agent-q", "hook_event_name": "SubagentStop"}, FIND, CLAUDE_CODE_ENTRYPOINT="cli")
assert sub_bg.returncode == 0 and (cfg / "coldread-gate/docs/s7.agent-q.pending").exists(), "裏の口がサブエージェントの終わりに読んだ"
sub = raw("docs-check", {"session_id": "s7", "agent_id": "agent-q", "hook_event_name": "SubagentStop"}, FIND, CLAUDE_CODE_ENTRYPOINT="cli")
assert "例の方針" in json.loads(sub.stdout)["hookSpecificOutput"]["additionalContext"], "対話の会話でサブエージェントの終わりに待って読まない"

# 推測で埋めた箇所と疑問だけなら、書いた役を呼び起こさない(親の待つ口・裏の口・サブエージェントの終わりのどれも)。docs.log に件数は残す
GUESS = stub("guess=方針は決まっていると読んだ", "question=期限はいつか")
touch("s6", 6)
assert raw("docs-check", {"session_id": "s6", "hook_event_name": "Stop"}, GUESS, CLAUDE_CODE_ENTRYPOINT="sdk-cli").stdout == b"", "推測だけで親を呼び起こした"
touch("s5", 7)
lull = raw("docs-check-async", {"session_id": "s5", "hook_event_name": "Stop"}, GUESS, CLAUDE_CODE_ENTRYPOINT="cli")
assert lull.returncode == 0 and lull.stderr == b"", "推測だけで裏の口が会話を呼び起こした"
touch("s7", 8, agent="agent-q")
assert raw("docs-check", {"session_id": "s7", "agent_id": "agent-q", "hook_event_name": "SubagentStop"}, GUESS).stdout == b"", "推測だけでサブエージェントを続けさせた"
assert len(re.findall(r"^\S+ \S+\tguess=1\t", (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8"), re.M)) == 3

# 読み手のモデルと effort: ローカルの文書は既定 haiku・high、投稿は既定 sonnet・medium のまま。既定は環境変数を外した子で見る
def loaded(**env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    r = subprocess.run([sys.executable, "-c", "import importlib.util as u, sys; s = u.spec_from_file_location('g', sys.argv[1]); m = u.module_from_spec(s); "
                        "s.loader.exec_module(m); a = m.reader_argv('claude', {}); print(m.DOC_MODEL, m.DOC_EFFORT, a[a.index('--model') + 1], a[a.index('--effort') + 1])", str(gate)],
                       capture_output=True, text=True, encoding="utf-8", env=dict(e, CLAUDE_CONFIG_DIR=str(cfg), **env))
    return r.stdout.split()
assert loaded() == ["haiku", "high", "sonnet", "medium"], loaded()
assert loaded(COLDREAD_DOC_EFFORT="low")[1] == "low", "COLDREAD_DOC_EFFORT でローカルの文書の effort を替えられない"
# 実際に読み手へ渡る引数も見る(read_doc が effort を渡し忘れても、上の値の検査だけでは通る)。起動と認証は差し替える
pick = lambda a, flag: a[a.index(flag) + 1]
seen_argv, seen_timeout, saved = [], [], (g.subprocess.run, g.claude_auth.auth_env, os.environ.pop("COLDREAD_READER_CMD", None))
g.claude_auth.auth_env = lambda env, **kw: (dict(env), "none")
g.subprocess.run = lambda argv, **kw: (seen_argv.append(argv), seen_timeout.append(kw.get("timeout")), subprocess.CompletedProcess(argv, 0, json.dumps(
    {"type": "result", "is_error": False, "structured_output": {"findings": []}}).encode("utf-8"), b""))[2]
try:
    g.read_doc("本文")
finally:
    g.subprocess.run, g.claude_auth.auth_env = saved[:2]
assert seen_argv and (pick(seen_argv[0], "--model"), pick(seen_argv[0], "--effort")) == (g.DOC_MODEL, g.DOC_EFFORT), seen_argv
# ローカルの文書の読み役は、待って読む口でも投稿の読み役の上限(READER_TIMEOUT)より長く待つ。read_doc の既定の値(__defaults__)を覗かず、
# timeout を渡さずに呼んだ read_doc が起動に渡した上限で見る(2026-11-28 の点検の台帳)
assert g.DOC_READ_TIMEOUT > g.READER_TIMEOUT and seen_timeout and set(seen_timeout) == {g.DOC_READ_TIMEOUT}, seen_timeout

# フックの宣言: 書いた後は記録だけ、ターンの終わりに読む
hooks = json.loads((root / "gates/hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
post = [h for grp in hooks.get("PostToolUse", []) if grp.get("matcher") == "Write|Edit|MultiEdit" for h in grp["hooks"]]
stop = [h for grp in hooks.get("Stop", []) for h in grp["hooks"]]
assert any(h["command"].endswith("coldread-gate.py\" docs-record") for h in post), post
# 待つ口・裏の口・サブエージェントの終わりの口の timeout は、どれも読み役の 2 巡(DOC_WORKERS 本ずつ、1 回 DOC_READ_TIMEOUT)より長い。
# 裏の口は asyncRewake(指摘が在れば 2 で会話を呼び起こす)
assert any(h["command"].endswith("coldread-gate.py\" docs-check") and h.get("timeout", 0) > 2 * g.DOC_READ_TIMEOUT for h in stop), stop
assert any(h["command"].endswith("coldread-gate.py\" docs-check-async") and h.get("asyncRewake") is True
           and h.get("timeout", 0) > 2 * g.DOC_READ_TIMEOUT for h in stop), stop
sub = [h for grp in hooks.get("SubagentStop", []) if not grp.get("matcher") for h in grp["hooks"]]
assert any(h["command"].endswith("coldread-gate.py\" docs-check") and h.get("timeout", 0) > 2 * g.DOC_READ_TIMEOUT for h in sub), f"サブエージェントの終わりに読む口が無いか、timeout が読み役の 2 巡に足りない（matcher 無しで全部のサブエージェントに効かせる）: {sub}"
# 待ちの一覧を読む口(_read_pending)の既定の上限は、ターンの終わりの口が timeout を渡さずに呼ぶ所で効く。子のプロセスの中で外から
# 見えないので、ここだけ既定の値で見る(read_doc の側は上で起動に渡った上限で見る)
assert g._read_pending.__defaults__[-1] == g.DOC_READ_TIMEOUT
ends = [h for e in hooks["SessionEnd"] if e.get("matcher") == "clear" for h in e["hooks"]]
assert any(h["command"].endswith("coldread-gate.py\" docs-session-end") for h in ends), f"/clear で終わる会話を覚える口が無い: {ends}"

# 初見で読む観点の正本は 1 か所。skill の手順は依頼文を写して持たない
skill = (root / "gates/skills/coldread/SKILL.md").read_text(encoding="utf-8")
views = [ln.split(")", 1)[1].strip() for ln in g.COLD_PROMPT.splitlines() if ln[:1] == "(" and ")" in ln]
assert len(views) == 5, f"COLD_PROMPT の観点の行を拾えない（チェックが空回り）: {views}"
copied = [v for v in views if v in skill]
assert not copied, f"skill『coldread』が依頼文の観点を写して持っている: {copied}"
assert "coldread-gate.py\" read" in skill, "skill『coldread』の手で検査する手順が、ゲートの read の口を呼んでいない"
r = subprocess.run([sys.executable, str(gate), "prompt"], capture_output=True)
assert r.stdout.decode("utf-8") == g.COLD_PROMPT, "prompt の口が COLD_PROMPT をそのまま出していない"
print("DOCS_GATE_OK")
