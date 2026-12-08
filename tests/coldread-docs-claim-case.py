"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_CLAIM_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import importlib.util, json, os, pathlib, shlex, subprocess, sys, time
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls = work / "cfg", work / "calls"
calls.mkdir()
docs = cfg / "coldread-gate/docs"

def run(mode, payload, reader):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_") and k != "CLAUDE_CODE_ENTRYPOINT"}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"), COLDREAD_READER_CMD=reader)
    r = subprocess.run([sys.executable, str(gate), mode], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

snaps = work / "snaps"
snaps.mkdir()
def stub(*findings):
    # 読み手が呼ばれたときの読みかけを写す(読む前に一覧を消さず、覚えた中身を書いてから読ませるかを見る)
    return ('cat "%s"/s1.pending.*.reading > "$(mktemp "%s/s.XXXXXX")" 2>/dev/null; cat > "$(mktemp "%s/c.XXXXXX")"; "$CR_PY" "$CR_REPLY_PY" %s'
            % (docs, snaps, calls, " ".join(shlex.quote(f) for f in findings)))
CLEAN = stub()
a = work / "a.md"
a.write_text("# 手順\n\n" + "例の方針どおりに進める。" * 40, encoding="utf-8")
def old(path, days):
    t = time.time() - days * 86400
    os.utime(path, (t, t))

os.environ.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"))   # run() の子と同じ置き場
spec = importlib.util.spec_from_file_location("g", gate)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
hooks = json.loads((root / "gates/hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
assert {h["timeout"] for k in ("Stop", "SubagentStop") for e in hooks[k] for h in e["hooks"]} == {g.DOC_STOP_TIMEOUT}, "hooks.json の timeout と DOC_STOP_TIMEOUT が違う"
assert g.DOC_READ_MAX >= g.DOC_WORKERS and g.DOC_READ_MAX // g.DOC_WORKERS * g.DOC_READ_TIMEOUT < g.DOC_STOP_TIMEOUT

# 読み終えたら待ちの一覧も読みかけも残らない。読み手が呼ばれたときは、読みかけに文書のパスと覚えた中身が在る
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": str(a)}}, CLEAN)
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 1
assert not list(docs.glob("s1.pending*")), list(docs.iterdir())
digest = (docs / "seen").read_text(encoding="utf-8").split()[-1]
snap = next(snaps.iterdir()).read_text(encoding="utf-8")
assert str(a) in snap.splitlines() and "#seen " + digest in snap.splitlines(), f"読む間の読みかけに、パスか覚えた中身が無い: {snap!r}"

# 前の口が読む前に覚えて切られた読みかけ(古い物)は取り戻して読み直し、まだ読んでいる新しい読みかけには触らない
fresh = docs / "s1.pending.99998.reading"
fresh.write_text(str(a) + "\n" + "#seen " + digest + "\n", encoding="utf-8")
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 1 and fresh.exists(), "まだ読んでいる読みかけを取った"
left = docs / "s1.pending.99999.reading"
fresh.rename(left)
old(left, 1 / 24)
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 2, "切られた読みを読み直さない(覚えた中身を忘れていない)"
assert not list(docs.glob("s1.pending*")), "取り戻した読みかけが残る"
assert "\treclaim\ts1.pending.99999.reading" in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")

# 切られた読みかけのうち、読み終えた印(#done)の文書は読み直さず、覚えた中身も忘れない。印の無い文書だけ読み直す
b = work / "b.md"
b.write_text("# 別の手順\n\n" + "前の手順を受けて進める。" * 40, encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": str(b)}}, CLEAN)
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 3
dig_b = (docs / "seen").read_text(encoding="utf-8").split()[-1]
cut = docs / "s1.pending.99997.reading"
cut.write_text("%s\n%s\n#seen %s\n#seen %s\n#done %s\n" % (a, b, digest, dig_b, digest), encoding="utf-8")
old(cut, 1 / 24)
assert run("docs-check", {"session_id": "s1"}, CLEAN) == "" and len(list(calls.iterdir())) == 4, "読み終えた印の無い文書だけを読み直さない"
assert b.read_text(encoding="utf-8")[:20] in sorted(calls.iterdir(), key=os.path.getmtime)[-1].read_text(encoding="utf-8"), "印の無い文書を読み直さない"
assert digest in (docs / "seen").read_text(encoding="utf-8").split(), "読み終えた中身を忘れた"

# 1 回の終わりに読むのは DOC_READ_MAX 本まで。残りは待ちの一覧に戻して知らせ、次の終わりに読む
many = []
for i in range(g.DOC_READ_MAX + 2):
    m = work / ("m%02d.md" % i)
    m.write_text("# 手順 %d\n\n" % i + ("%d つ目の方針どおりに進める。" % i) * 40, encoding="utf-8")
    many.append(m)
sub3 = {"session_id": "s3", "agent_id": "ag3"}
before = len(list(calls.iterdir()))
for m in many:
    run("docs-record", dict(sub3, tool_input={"file_path": str(m)}), CLEAN)
out = json.loads(run("docs-check", dict(sub3, hook_event_name="SubagentStop"), CLEAN))
assert len(list(calls.iterdir())) - before == g.DOC_READ_MAX, "上限を超えて読んだ"
assert "残りの 2 本は次の終わりに読む" in out["hookSpecificOutput"]["additionalContext"], out
assert len((docs / "s3.ag3.pending").read_text(encoding="utf-8").split()) == 2, "読みきれない文書を待ちの一覧に戻さない"
assert run("docs-check", dict(sub3, hook_event_name="SubagentStop"), CLEAN) == "" and len(list(calls.iterdir())) - before == g.DOC_READ_MAX + 2
# 待って読む親の Stop(claude -p)は、知らせで次の終わりが来ないので、上限を掛けずに全部読む
for m in many:
    m.write_text(m.read_text(encoding="utf-8") + "\n\n追記。" + "書き足した。" * 60, encoding="utf-8")
    run("docs-record", {"session_id": "s5", "tool_input": {"file_path": str(m)}}, CLEAN)
before = len(list(calls.iterdir()))
assert run("docs-check", {"session_id": "s5", "hook_event_name": "Stop"}, CLEAN) == "" and len(list(calls.iterdir())) - before == len(many), "待って読む親の Stop に上限を掛けた"
# 返す指摘の無かった中身は、読み終えたら読みかけに印(#done)を付ける(切られても読み直さない)
kept = []
g.read_doc = lambda *a, **k: {kind: [] for kind in g.KINDS}
g._drop_claim = lambda claim: kept.append(pathlib.Path(claim).read_text(encoding="utf-8"))
c = work / "c.md"
c.write_text("# 3 つ目の手順\n\n" + "読みかけに印を付けて進める。" * 40, encoding="utf-8")
g.docs_record({"session_id": "s4", "tool_input": {"file_path": str(c)}})
g._read_pending("s4", "")
assert len(kept) == 1 and any(x.startswith("#done ") for x in kept[0].splitlines()), f"読み終えた印を付けない: {kept}"

# 読まれずに残った古い一覧は、親の会話の終わりに 1 度だけ知らせる(サブエージェントの終わりには出さない)
stale = docs / "gone.agent-z.pending"
stale.write_text(str(a) + "\n", encoding="utf-8")
old(stale, 2)
assert run("docs-check", {"session_id": "s2", "agent_id": "agent-y", "hook_event_name": "SubagentStop"}, CLEAN) == "", "サブエージェントに残り物を知らせた"
out = json.loads(run("docs-check", {"session_id": "s2", "hook_event_name": "Stop"}, CLEAN))
ctx = out["hookSpecificOutput"]["additionalContext"]
assert "1 本が、書いた会話が終わったまま読まれずに残っている" in ctx and "2 日前" in ctx and str(stale) in ctx, ctx
assert "# で始まる行を除く" in ctx, ctx
assert "読まれずに残っている" in out.get("systemMessage", ""), f"持ち主の画面に出さない: {out}"
assert run("docs-check", {"session_id": "s2", "hook_event_name": "Stop"}, CLEAN) == "", "同じ残り物を 2 度知らせた"
stale.write_text(str(a) + "\n" + str(a) + "\n", encoding="utf-8")
old(stale, 3)
assert "読まれずに残っている" in run("docs-check", {"session_id": "s2", "hook_event_name": "Stop"}, CLEAN), "足された残り物を知らせない"
# 知らせた古い読みかけが読む前に覚えた中身は忘れる(読まれていない)
gone = docs / "gone.pending.1-1.reading"
gone.write_text("%s\n#seen %s\n" % (a, digest), encoding="utf-8")
old(gone, 2)
assert digest in (docs / "seen").read_text(encoding="utf-8").split()
assert "読まれずに残っている" in run("docs-check", {"session_id": "s2", "hook_event_name": "Stop"}, CLEAN)
assert digest not in (docs / "seen").read_text(encoding="utf-8").split(), "知らせた読みかけが覚えた中身を忘れない"
print("DOCS_CLAIM_OK")
