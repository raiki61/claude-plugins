"""coldread のローカルの文書の読みが、前に書き手へ返した詰まりを、引いた文が変わっていない限り返し直さないかの検査。
tests/py/test_gate_cases.py が、リポジトリのルートと作業の置き場を引数に渡して起動する。
ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, re, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
from coldread_docs_bench import Bench  # noqa: E402
bench = Bench(*sys.argv[1:3])
work, cfg, calls, run, stub = bench.work, bench.cfg, bench.calls, bench.run, bench.replying
calls.mkdir()
for k in [k for k in os.environ if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "COLDREAD_"))]:
    del os.environ[k]


def check(path: str, text: str, reader: str) -> tuple[str, bool]:
    """文書を書いて記録し、親の Stop(待つ口)で読ませる。(返した知らせ, 読み手が呼ばれたか)。"""
    before = len(list(calls.iterdir()))
    pathlib.Path(path).write_text(text, encoding="utf-8")
    run("docs-record", {"session_id": "s1", "tool_input": {"file_path": path}})
    out = run("docs-check", {"session_id": "s1", "hook_event_name": "Stop"}, reader)
    return (json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""), len(list(calls.iterdir())) > before


def woke(told: str, path: str) -> bool:
    """書き手を呼び起こしたか: 知らせが在り、docs.log のその文書の最後の行の種類が finding(詰まりを返した)。"""
    rows = [r.split("\t") for r in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8").splitlines()]
    kinds = [r[1] for r in rows if len(r) > 2 and r[-1] == path]
    return bool(told) and kinds[-1:] == ["finding"]


filler = "".join("%d 行目は前置きの文で、手順の背景を書く。\n" % n for n in range(1, 21))
line = "例の方針どおりに進める。"
a = str(work / "a.md")
first = "# 手順\n\n" + filler + "\n" + line + "\n"

# 1 回目: 引いた字の在る詰まりは書き手に返す
told, read = check(a, first, stub("stuck/referent=方針が何か分からない::" + line))
assert read and woke(told, a), told

# ほかの所だけを書き換えた: 同じ文への詰まりは、言い回し・訳を替え、引いた字が一部でも、書き手を呼び起こさない
second = first + "\n足した段落。\n"
told, read = check(a, second, stub("stuck/word=言い回しを替えた::「例の方針」"))
assert read and told == "", "変わっていない文への同じ詰まりで書き手を呼び起こした: %r" % told
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
assert re.search(r"^\S+ \S+\ttold-before\t1\tsid=s1\t%s$" % re.escape(a), log, re.M), "返し直さなかった数が docs.log に残っていない: %s" % log

# 前に返した文と新しい文の両方への詰まり: 新しい詰まりで呼び起こし、前に返した文の詰まりは止めない側(疑問)に移して添える
third = second + "\n新しい規約に合わせる。\n"
findings = cfg / "coldread-gate/docs/findings"
earlier = set(findings.iterdir())
told, read = check(a, third, stub("stuck/referent=ZZTOLD の方針が何か分からない::" + line, "stuck/word=ZZRULE の規約が何か分からない::新しい規約"))
assert read and woke(told, a), told
new_files = set(findings.iterdir()) - earlier
assert len(new_files) == 1, new_files
written = new_files.pop().read_text(encoding="utf-8")
# 前に返した文の詰まり(ZZTOLD)は、新しい詰まり(ZZRULE)の後ろの疑問の所に在る
assert "ZZRULE" in written and "ZZTOLD" in written and written.index("ZZRULE") < written.index("ZZTOLD"), written

# 引いた字の無い詰まりと、引いた字が本文の行に無い詰まりは、今までどおり返す
for n, reader in enumerate((stub("stuck/flow=筋が取れない"), stub("stuck/flow=筋が取れない::本文に無い言い換えの文"))):
    told, read = check(a, third + "\n%d 度目の足し。\n" % n, reader)
    assert read and woke(told, a), (n, told)

# 引いた文そのものを書き換えたら、同じ字を引いた詰まりでもまた返す
fourth = third.replace(line, "例の方針(手順書の 3 章)どおりに進める。")
told, read = check(a, fourth, stub("stuck/referent=方針が何か分からない::例の方針"))
assert read and woke(told, a), "書き換えた文への詰まりを返さなかった: %r" % told

# 覚えるのは文書ごと: 別の文書の同じ文への詰まりは返す
b = str(work / "b.md")
told, read = check(b, first + "\n別の文書。\n", stub("stuck/referent=方針が何か分からない::" + line))
assert read and woke(told, b), "別の文書の同じ文への詰まりを返さなかった: %r" % told
print("DOCS_TOLD_OK")
