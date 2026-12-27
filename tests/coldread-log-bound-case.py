"""coldread の検査の本体。tests/py/test_gate_cases.py が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその表の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import contextlib, os, pathlib, sys, typing
from collections.abc import Iterator
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
import module_file  # noqa: E402
from typed_fakes import swap  # noqa: E402
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
work.mkdir(parents=True)
os.environ["CLAUDE_CONFIG_DIR"] = str(work / "cfg")
g = module_file.load(root / "gates/hooks/coldread-gate.py", "g")
import coldread_lib, coldread_log  # noqa: E401, E402  入口が置き場を sys.path に足した後に読む
if typing.TYPE_CHECKING:
    from coldread_lib import Warn
log = str(work / "x.log")
coldread_log.LOG_MAX = 1000
locked: list[str] = []
real = coldread_lib.locked
@contextlib.contextmanager
def spy(path: str, warn: "Warn") -> Iterator[None]:
    locked.append(path)
    with real(path, warn):
        yield
with swap(g, coldread_lib.locked)(spy):
    for i in range(100):
        g.log_line(log, "line %03d %s" % (i, "x" * 20))
assert os.path.getsize(log) <= 1000 + 60 and os.path.exists(log + ".1"), (os.path.getsize(log), os.path.exists(log + ".1"))
assert open(log, encoding="utf-8").read().splitlines()[-1].endswith("line 099 " + "x" * 20)
assert locked and set(locked) == {log}, f"回すかをロックの中で決めない: {locked}"
with open(log, "w", encoding="utf-8", newline="\n") as f:   # 行末を \n にそろえる(Windows の字の書き込みは \r\n にし、1 行が 10 バイトになって 4000 バイトで 399 行になる。\r\n は下で別に見る)
    f.write("".join("row %04d\n" % i for i in range(5000)))
got = g.tail_lines(log, 400, chunk=4000)
assert len(got) == 400 and got[-1] == "row 4999" and all(len(x) == 8 for x in got), got[:2]
assert g.tail_lines(log, 10, chunk=10 ** 9) == ["row %04d" % i for i in range(4990, 5000)]
# Windows で書いた記録(行末 \r\n)の \r を残さない(残すと最後の列の値が \r 付きになり、同じ書き手の行を数えない)
with open(log, "w", encoding="utf-8", newline="\r\n") as f:
    f.write("".join("row %04d\tsid=s\n" % i for i in range(5000)))
assert g.tail_lines(log, 3, chunk=4001) == ["row %04d\tsid=s" % i for i in range(4997, 5000)], g.tail_lines(log, 3, chunk=4001)
with open(log, "w", encoding="utf-8") as f:   # 改ページ(\x0c)などは行の切れ目にしない
    f.write("a\tb\x0cc\nd\te\n")
assert g.tail_lines(log, 5) == ["a\tb\x0cc", "d\te"], g.tail_lines(log, 5)
# 続けて止まった数は、記録の末尾だけを読む
read: list[tuple[str, int]] = []
def no_lines(path: str, n: int, chunk: int = 0) -> list[str]:
    read.append((path, n))
    return []
with swap(g, coldread_lib.tail_lines)(no_lines):
    g.deny_streak("s", "t")
assert read == [(g.DENY_LOG, 400)], f"deny_streak が末尾だけを読まない: {read}"
print("LOG_BOUND_OK")
