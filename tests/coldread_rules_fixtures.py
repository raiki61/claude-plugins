"""投稿の前のゲート(gates/hooks/coldread-gate.py)の、コマンドを読む決まりの試験(tests/coldread-rules-case.py)の部品:
試すゲートの読み込みと作業場(WORK)、決まりを表に載せる rule・結果を控える check、ゲートの main を読み手の手前まで回す run_main など。

読むゲートは入口の引数(無ければ gates/hooks/coldread-gate.py)。作業場は 1 回の起動で 1 つを全部の決まりが使う。決まりの中には、前の決まりが
置いたファイルが在るか無いかに頼る物が在るので、入口は決まりを載せた順(部品の順・部品の中の書いた順)に回す。"""
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile

from collections.abc import Callable, Iterator, Mapping
from typing import Any, NoReturn

import module_file
from typed_fakes import swap

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
GATE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "gates", "hooks", "coldread-gate.py")
_WORK_DIR = tempfile.TemporaryDirectory(prefix="coldread-rules-", ignore_cleanup_errors=True)
WORK = _WORK_DIR.name
os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(WORK, "cfg")
os.environ.pop("COLDREAD_IN_READER", None)
g = module_file.load(GATE, "coldread_gate_rules")
# 部品は、入口が隣の置き場を sys.path の頭に足した後に読む(GATE と同じ版の物が返る)
import coldread_branch  # noqa: E402
import coldread_branchdocs  # noqa: E402
import coldread_branchmarks  # noqa: E402
import coldread_doc_excerpt  # noqa: E402
import coldread_doc_pick  # noqa: E402
import coldread_doc_state  # noqa: E402
import coldread_findings  # noqa: E402
import coldread_lib  # noqa: E402
import coldread_reader  # noqa: E402
import coldread_screen  # noqa: E402
import coldread_verdict  # noqa: E402
import hook_input  # noqa: E402

Rule = Callable[[], None]   # 決まりの試験 1 件


def posting_bodies(command: str, cwd: str | None = None) -> tuple[list[str], list[str], bool]:
    """コマンド文字列から (本文候補, 検査できない本文の説明, 解析成否) を返す(ゲートのコマンドの解析 analyze の結果の 3 つ)。"""
    a = g.analyze(command, cwd)
    return a.candidates, a.blocked, a.parsed


def sh_path(*parts: str) -> str:
    """コマンドの中に書く WORK の下のパス。Windows でも / で区切る(bash は \\ をエスケープと読み、パスが崩れる)。"""
    return pathlib.PurePath(WORK, *parts).as_posix()


BODY = "これは検査の対象の本文です。読み手に渡る字を確かめます。" * 10
FAILED: list[str] = []


def put(name: str, text: str) -> None:
    with open(os.path.join(WORK, name), "w", encoding="utf-8") as f:
        f.write(text)


RULES: list[Rule] = []       # 決まりの試験。部品が @rule で載せ、入口が載せた順に回す
CURRENT = [""]   # いま回している決まりの名前。check が落ちた行の頭に書く


def rule(fn: Rule) -> Rule:
    RULES.append(fn)
    return fn


def check(ok: object, why: str) -> None:
    if not ok:
        FAILED.append("%s: %s" % (CURRENT[0], why))


def guarded(fn: Rule) -> None:
    """1 件の確かめ。例外も赤として数える。"""
    CURRENT[0] = fn.__name__
    try:
        fn()
    except Exception as exc:
        FAILED.append("%s: 例外 %s: %s" % (fn.__name__, type(exc).__name__, str(exc)[:200]))


class Reached(Exception):
    """main が読み手への依頼文を組む所まで来た印(読み手は起動しない)。"""


@contextlib.contextmanager
def patched(**names: object) -> Iterator[None]:
    """ゲートの値と、型を見ずに替えてよい物を、with の間だけ替える。関数の偽物は、本体の型と比べる typed_fakes.swap で替える。"""
    old = {k: getattr(g, k) for k in names}
    for k, v in names.items():
        setattr(g, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(g, k, v)


def run_main(command: str, cwd: str | None = None) -> tuple[str | None, str]:
    """フックの main を 1 回回す。(読み手に渡した画面, 標準出力)。読み手の手前で止める。"""
    seen: dict[str, str | None] = {}

    def reader_prompt(screen: str | None, noun: str | None = None) -> NoReturn:
        seen["screen"] = screen
        raise Reached()
    payload: dict[str, object] = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": os.urandom(8).hex()}
    if cwd:
        payload["cwd"] = cwd
    out = io.StringIO()
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO(json.dumps(payload)), out
    try:
        with swap(g, coldread_verdict.reader_prompt)(reader_prompt):
            g.main()
    except (Reached, SystemExit):   # noqa: S110 読み手を呼ぶ所まで来たか、ゲートが答えを出して抜けた
        pass
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    return seen.get("screen"), out.getvalue()


def fake_screen(log: list[str | None], item_body: str | None = "OLD_BODY_MARK") -> type[coldread_screen.Screen]:
    """gh の代わりに画面の材料を返す Screen。作られた時の cwd を log に残す。item_body が None なら取れない。"""
    class FakeScreen(coldread_screen.Screen):
        def __init__(self, cwd: str | None) -> None:
            super().__init__(cwd)
            log.append(cwd)
            self.cwd = cwd

        def json(self, gh_argv: list[str]) -> Any:
            if item_body is None:
                raise RuntimeError("取れない")
            if gh_argv[:2] in (["issue", "view"], ["pr", "view"]):
                return {"number": 5, "title": "TITLE_MARK", "body": item_body, "comments": [],
                        "url": "https://github.com/o/r/issues/5", "state": "OPEN"}
            return {"title": "TITLE_MARK", "body": item_body, "state": "open"}

        def pages(self, path: str) -> list[Any]:
            return []
    return FakeScreen


M = 'mutation($b: String!) { addComment(input:{subjectId: "x", body: $b}) { x } }'


def git(root: str, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                          cwd=root, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


# branch_run が差し替える本体の関数の代役
def git_stub(args: list[str], cwd: str, stdin: bytes | None = None) -> bytes | None:
    return WORK.encode() if args[:2] == ["rev-parse", "--show-toplevel"] else None


def where(root: str, mb: str, env: Mapping[str, str] | None = None) -> coldread_branchdocs.Where:
    return coldread_branchdocs.Where(None, None, "b")


def no_excerpt(path: str, text: str, base: str | None, fixer: Callable[[str], str] | None = None) -> str | None:
    return None


def no_source(hook: hook_input.HookInput = hook_input.HookInput(), cwd: str | None = None, branch: str | None = None) -> coldread_reader.ReaderSource:
    return coldread_reader.ReaderSource()


def branch_run(fail_rel: str) -> tuple[list[str], list[str]]:
    """branch_check を、読み手の代わりの _branch_verdict で回す。(覚えた中身のハッシュ, _branch_verdict に渡った鍵)。"""
    docs: list[tuple[coldread_lib.RelPath, str]] = []
    for rel in ("a.md", "b.md"):
        full = os.path.join(WORK, rel)
        with open(full, "w", encoding="utf-8") as f:
            f.write("# %s\n\n%s\n" % (rel, BODY * 2))
        docs.append((coldread_lib.RelPath(rel), full))
    remembered: list[str] = []
    keys: list[str] = []

    def verdict(doc: coldread_branchmarks.BranchDoc) -> coldread_branchmarks.Verdict:
        keys.append(doc.key)
        if doc.rel == fail_rel:
            raise RuntimeError("読み手が落ちた")
        return coldread_branchmarks.Verdict(coldread_findings.Findings(), cached=False, old=set(), asked=True, quoted=())
    with swap(g, coldread_lib.git_bytes)(git_stub), \
         swap(g, coldread_branchdocs._branch_docs)(lambda root, base: (coldread_lib.Commit("0" * 40), docs)), \
         swap(g, coldread_branchdocs._branch_where)(where), \
         swap(g, coldread_doc_pick._generated)(lambda paths: set()), \
         swap(g, coldread_branchdocs._moved_lines)(lambda root, mb: set()), \
         swap(g, coldread_doc_excerpt.doc_excerpt)(no_excerpt), \
         swap(g, coldread_branchmarks._last_path)(lambda where, rel: None), \
         swap(g, coldread_branchmarks._branch_verdict)(verdict), \
         swap(g, coldread_doc_state._remember)(lambda digests: remembered.extend(digests)), \
         swap(g, coldread_doc_state._write_findings)(lambda session, body: ""), \
         swap(g, coldread_reader.reader_source)(no_source), \
         contextlib.redirect_stdout(io.StringIO()):
        coldread_branch.branch_check(["--base", "main"])
    return remembered, keys


def digest(rel: str) -> str:
    import hashlib
    return hashlib.sha256(("# %s\n\n%s\n" % (rel, BODY * 2)).encode("utf-8")).hexdigest()


# 注釈(#)とヒアドキュメントの読みの試験(coldread_rules_comments)の引き金。GH は本文にファイルの中身を渡す投稿で、読めれば
# 置換渡しで止まる。TAIL はヒアドキュメントで、盾が開始を読み落とすと、本文の中の ' が引用を開き、後ろの GH を引用の中に隠す
GH = 'gh pr comment 1 --body "$(cat secret)"'
TAIL = "<<EOF\nit's\nEOF\n" + GH + " #'"


def stops(cmd: str) -> None:
    _, blk, parsed = posting_bodies(cmd, WORK)
    check(bool(blk) or not parsed, "bash が走らせる gh を見落とした: %r" % cmd[:60])
