"""coldread の検査の本体。tests/py/test_gate_cases.py が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその表の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, pathlib, subprocess, sys, time
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
from coldread_docs_bench import Bench, NO_READER, Payload  # noqa: E402
bench = Bench(*sys.argv[1:3], drop=("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_JOB_DIR"))
work, cfg, calls = bench.work, bench.cfg, bench.calls
docs = work / "docs"
calls.mkdir()
docs.mkdir()

def hook(mode: str, payload: Payload, reader: str = NO_READER, wait: bool = True) -> subprocess.Popen[bytes]:
    p = subprocess.Popen([sys.executable, str(bench.gate), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=bench.env(reader))
    assert p.stdin
    p.stdin.write(json.dumps(payload).encode("utf-8"))
    p.stdin.close()
    if wait:
        p.wait(timeout=60)
        assert p.returncode == 0, (mode, p.returncode, error_of(p))
    return p

def error_of(p: subprocess.Popen[bytes]) -> str:
    assert p.stderr
    return p.stderr.read().decode("utf-8", "replace")

def record(sid: str, path: pathlib.Path) -> None:
    hook("docs-record", {"session_id": sid, "tool_name": "Write", "tool_input": {"file_path": str(path)},
                         "tool_response": {"type": "create", "filePath": str(path), "originalFile": None}})

def stop(sid: str, reader: str, wait: bool = True) -> subprocess.Popen[bytes]:
    return hook("docs-check", {"session_id": sid, "hook_event_name": "Stop"}, reader, wait)

READER = bench.keeping()
started = work / "started"
SLOW = "touch %s; sleep 3; " % started.as_posix() + READER   # 動き出した印を置いてから、読み終えるまで 3 秒かかる読み手
def n_calls() -> int:
    return len(list(calls.iterdir()))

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
assert first.returncode == 0, error_of(first)
assert n_calls() == 1, f"同じ中身を 2 回読んだ: {n_calls()} 回"
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
assert "同じ中身を前に読んだ" in log, log

# 2) 読めなかった中身は覚えから外れ、次の終わりにまた読む
b = docs / "b.md"
b.write_text("# 題\n\n" + "読み手が落ちた文書の本文。" * 40 + "\n", encoding="utf-8")
record("s2", b)
stop("s2", NO_READER)
assert "reader-down" in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
record("s2", b)
stop("s2", READER)
assert n_calls() == 2, f"読めなかった中身を次の終わりに読み直していない: {n_calls()} 回"
print("DOCS_RACE_OK")
