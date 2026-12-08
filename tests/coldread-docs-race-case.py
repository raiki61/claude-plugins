"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_RACE_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys, time
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls, docs = work / "cfg", work / "calls", work / "docs"
calls.mkdir()
docs.mkdir()

def env(reader):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("COLDREAD_", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_JOB_DIR"))}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD=reader, COLDREAD_TMP_DIRS=str(work / "tmp-root"))
    return e

def hook(mode, payload, reader="cat >/dev/null; exit 1", wait=True):
    p = subprocess.Popen([sys.executable, str(gate), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env(reader))
    p.stdin.write(json.dumps(payload).encode("utf-8"))
    p.stdin.close()
    if not wait:
        return p
    p.wait(timeout=60)
    assert p.returncode == 0, (mode, p.returncode, p.stderr.read().decode("utf-8", "replace"))

def record(sid, path):
    hook("docs-record", {"session_id": sid, "tool_name": "Write", "tool_input": {"file_path": str(path)},
                         "tool_response": {"type": "create", "filePath": str(path), "originalFile": None}})

def stop(sid, reader, wait=True):
    return hook("docs-check", {"session_id": sid, "hook_event_name": "Stop"}, reader, wait)

READER = 'f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; "$CR_PY" "$CR_REPLY_PY"' % calls.as_posix()
started = work / "started"
SLOW = "touch %s; sleep 3; " % started.as_posix() + READER   # 動き出した印を置いてから、読み終えるまで 3 秒かかる読み手
n_calls = lambda: len(list(calls.iterdir()))

# 1) 読みの最中に同じ中身が記録し直されても、次の終わりは読み直さない
a = docs / "a.md"
a.write_text("# 題\n\n" + "読みの最中に記録し直される文書の本文。" * 40 + "\n", encoding="utf-8")
record("s1", a)
first = stop("s1", SLOW, wait=False)
deadline = time.time() + 20
while not started.exists() and time.time() < deadline:
    time.sleep(0.1)   # 1 つ目の読みが読み手を起動するまで待つ
assert first.poll() is None, "1 つ目の読みが、試験の前提より早く終わった(読み手の sleep が効いていない)"
record("s1", a)   # 同じ中身を commit で記録し直した形
stop("s1", READER)
first.wait(timeout=60)
assert first.returncode == 0, first.stderr.read().decode("utf-8", "replace")
assert n_calls() == 1, f"同じ中身を 2 回読んだ: {n_calls()} 回"
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
assert "同じ中身を前に読んだ" in log, log

# 2) 読めなかった中身は覚えから外れ、次の終わりにまた読む
b = docs / "b.md"
b.write_text("# 題\n\n" + "読み手が落ちた文書の本文。" * 40 + "\n", encoding="utf-8")
record("s2", b)
stop("s2", "cat >/dev/null; exit 1")
assert "reader-down" in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
record("s2", b)
stop("s2", READER)
assert n_calls() == 2, f"読めなかった中身を次の終わりに読み直していない: {n_calls()} 回"
print("DOCS_RACE_OK")
