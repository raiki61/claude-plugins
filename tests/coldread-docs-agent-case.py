"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_AGENT_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls = work / "cfg", work / "calls"
calls.mkdir()

def run(mode, payload, reader=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_TMP_DIRS=str(work / "tmp-root"))   # WORK の下の文書を読ませる
    if reader:
        e["COLDREAD_READER_CMD"] = reader
    r = subprocess.run([sys.executable, str(gate), mode], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

# 読み手の差し替え: 受けた依頼文を calls/ に 1 本ずつ残し、本文に在る印をそのまま指摘に写す（どの文書を読んだかを指摘から引く）
FIND = ('n=$(ls "%s" | wc -l | tr -d " "); cat > "%s/$n.txt"; '
        '"$CR_PY" "$CR_REPLY_PY" "stuck=『$(grep -o "印[A-Z]" "%s/$n.txt" | head -1)』が何か分からない"' % (calls, calls, calls))

def doc(name):
    f = work / name
    f.write_text("# 手順\n\n" + ("印%s の方針どおりに進める。" % name[0].upper()) * 30, encoding="utf-8")
    return str(f)

m, x, y = doc("m.md"), doc("x.md"), doc("y.md")
run("docs-record", {"session_id": "s1", "tool_input": {"file_path": m}})
run("docs-record", {"session_id": "s1", "agent_id": "agent-x", "agent_type": "general-purpose", "tool_input": {"file_path": x}})
run("docs-record", {"session_id": "s1", "agent_id": "agent-y", "agent_type": "general-purpose", "tool_input": {"file_path": y}})
pend = cfg / "coldread-gate/docs"
assert sorted(p.name for p in pend.glob("*.pending")) == ["s1.agent-x.pending", "s1.agent-y.pending", "s1.pending"], list(pend.iterdir())
assert (pend / "s1.agent-x.pending").read_text(encoding="utf-8").split() == [x], "サブエージェントの記録にほかの役の文書が混ざる"

# サブエージェント x の終わり: x の分だけを読み、指摘の全文を x に返す（SubagentStop の additionalContext はその役を続けさせる）
out = json.loads(run("docs-check", {"session_id": "s1", "agent_id": "agent-x", "hook_event_name": "SubagentStop",
                                    "stop_hook_active": False}, FIND))
ctx = out["hookSpecificOutput"]
assert ctx["hookEventName"] == "SubagentStop" and "decision" not in out, out
assert "印X" in ctx["additionalContext"] and x in ctx["additionalContext"], ctx
assert "印Y" not in ctx["additionalContext"] and "印M" not in ctx["additionalContext"], f"ほかの役の文書を読んだ: {ctx}"
assert len(list(calls.iterdir())) == 1 and not (pend / "s1.agent-x.pending").exists(), list(calls.iterdir())
assert not (pend / "findings").exists(), "サブエージェントの指摘をファイルに書き出した（その役に全文を返せば足りる）"

# 親の終わり: 親の分だけを読む。サブエージェント y の記録はまだ終わっていないので触らない
note = json.loads(run("docs-check", {"session_id": "s1", "hook_event_name": "Stop"}, FIND))["hookSpecificOutput"]["additionalContext"]
assert "印M" not in note and len(list(calls.iterdir())) == 2, f"親の分が 1 本だけ読まれていない: {note}"
written = list((pend / "findings").iterdir())
assert len(written) == 1 and "印M" in written[0].read_text(encoding="utf-8") and "印Y" not in written[0].read_text(encoding="utf-8"), written
assert (pend / "s1.agent-y.pending").exists(), "親の Stop がサブエージェントの記録を読んだか消した"

# 直さずに終えた x がもう一度終わっても、同じ中身は読み直さない（終わりが来る）
run("docs-record", {"session_id": "s1", "agent_id": "agent-x", "tool_input": {"file_path": x}})
assert run("docs-check", {"session_id": "s1", "agent_id": "agent-x", "hook_event_name": "SubagentStop", "stop_hook_active": True}, FIND) == ""
assert len(list(calls.iterdir())) == 2, "同じ中身を読み直した"
# 書いた記録の無い役の終わり（Claude Code の内部の役も SubagentStop を撃つ）は何もしない
assert run("docs-check", {"session_id": "s1", "agent_id": "agent-z", "hook_event_name": "SubagentStop"}, FIND) == ""
# y の終わりで y を読む
y_ctx = json.loads(run("docs-check", {"session_id": "s1", "agent_id": "agent-y", "hook_event_name": "SubagentStop"}, FIND))
assert "印Y" in y_ctx["hookSpecificOutput"]["additionalContext"], y_ctx
print("DOCS_AGENT_OK")
