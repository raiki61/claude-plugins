"""投稿の前のゲート(gates/hooks/coldread-gate.py)の、コマンドを読む決まりの試験(tests/coldread-rules-case.py)の部品:
試すゲートの読み込みと作業場(WORK)、決まりを表に載せる rule・結果を控える check、ゲートの main を読み手の手前まで回す run_main など。

読むゲートは入口の引数(無ければ gates/hooks/coldread-gate.py)。作業場は 1 回の起動で 1 つを全部の決まりが使う。決まりの中には、前の決まりが
置いたファイルが在るか無いかに頼る物が在るので、入口は決まりを載せた順(部品の順・部品の中の書いた順)に回す。"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
GATE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "gates", "hooks", "coldread-gate.py")
_WORK_DIR = tempfile.TemporaryDirectory(prefix="coldread-rules-", ignore_cleanup_errors=True)
WORK = _WORK_DIR.name
os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(WORK, "cfg")
os.environ.pop("COLDREAD_IN_READER", None)
spec = importlib.util.spec_from_file_location("coldread_gate_rules", GATE)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def posting_bodies(command, cwd=None):
    """コマンド文字列から (本文候補, 検査できない本文の説明, 解析成否) を返す(ゲートのコマンドの解析 analyze の結果の 3 つ)。"""
    a = g.analyze(command, cwd)
    return a.candidates, a.blocked, a.parsed


def sh_path(*parts):
    """コマンドの中に書く WORK の下のパス。Windows でも / で区切る(bash は \\ をエスケープと読み、パスが崩れる)。"""
    return pathlib.PurePath(WORK, *parts).as_posix()


BODY = "これは検査の対象の本文です。読み手に渡る字を確かめます。" * 10
FAILED = []


def put(name, text):
    with open(os.path.join(WORK, name), "w", encoding="utf-8") as f:
        f.write(text)


RULES = []       # 決まりの試験。部品が @rule で載せ、入口が載せた順に回す
CURRENT = [""]   # いま回している決まりの名前。check が落ちた行の頭に書く


def rule(fn):
    RULES.append(fn)
    return fn


def check(ok, why):
    if not ok:
        FAILED.append("%s: %s" % (CURRENT[0], why))


def guarded(fn):
    """1 件の確かめ。例外も赤として数える。"""
    CURRENT[0] = fn.__name__
    try:
        fn()
    except Exception as exc:
        FAILED.append("%s: 例外 %s: %s" % (fn.__name__, type(exc).__name__, str(exc)[:200]))


class Reached(Exception):
    """main が読み手への依頼文を組む所まで来た印(読み手は起動しない)。"""


@contextlib.contextmanager
def patched(**names):
    old = {k: getattr(g, k) for k in names}
    for k, v in names.items():
        setattr(g, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(g, k, v)


def run_main(command, cwd=None):
    """フックの main を 1 回回す。(読み手に渡した画面, 標準出力)。読み手の手前で止める。"""
    seen = {}

    def reader_prompt(screen, noun):
        seen["screen"] = screen
        raise Reached()
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": os.urandom(8).hex()}
    if cwd:
        payload["cwd"] = cwd
    out = io.StringIO()
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO(json.dumps(payload)), out
    try:
        with patched(reader_prompt=reader_prompt):
            g.main()
    except (Reached, SystemExit):   # noqa: S110 読み手を呼ぶ所まで来たか、ゲートが答えを出して抜けた
        pass
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    return seen.get("screen"), out.getvalue()


def fake_screen(log, item_body="OLD_BODY_MARK"):
    """gh の代わりに画面の材料を返す Screen。作られた時の cwd を log に残す。item_body が None なら取れない。"""
    class FakeScreen:
        def __init__(self, cwd):
            log.append(cwd)
            self.cwd, self.refs_got, self.deadline = cwd, 0, 0

        def json(self, argv):
            if item_body is None:
                raise RuntimeError("取れない")
            if argv[:2] in (["issue", "view"], ["pr", "view"]):
                return {"number": 5, "title": "TITLE_MARK", "body": item_body, "comments": [],
                        "url": "https://github.com/o/r/issues/5", "state": "OPEN"}
            return {"title": "TITLE_MARK", "body": item_body, "state": "open"}

        def pages(self, path):
            return []

        def cut_lines(self):
            return []
    return FakeScreen


M = 'mutation($b: String!) { addComment(input:{subjectId: "x", body: $b}) { x } }'


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                          cwd=root, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def branch_run(fail_rel):
    """branch_check を、読み手の代わりの _branch_verdict で回す。(覚えた中身のハッシュ, _branch_verdict に渡った鍵)。"""
    docs = []
    for rel in ("a.md", "b.md"):
        full = os.path.join(WORK, rel)
        with open(full, "w", encoding="utf-8") as f:
            f.write("# %s\n\n%s\n" % (rel, BODY * 2))
        docs.append((rel, full))
    remembered, keys = [], []

    def verdict(key, body, *rest, **kw):
        keys.append(key)
        if body.startswith("# " + fail_rel) or ("# %s\n" % fail_rel) in body:
            raise RuntimeError("読み手が落ちた")
        return {k: [] for k in g.COLD_KINDS}, False, set(), True, []

    def git_stub(args, cwd=None, *rest, **kw):
        return WORK.encode() if args[:2] == ["rev-parse", "--show-toplevel"] else None
    with patched(git_bytes=git_stub, _branch_docs=lambda root, base: ("0" * 40, docs),
                 _branch_where=lambda root, mb, *a, **k: (None, None, "b"), _generated=lambda paths: set(),
                 _moved_lines=lambda root, mb: set(), doc_excerpt=lambda *a, **k: None, _last_path=lambda *a, **k: None,
                 _branch_verdict=verdict, _remember=lambda d: remembered.extend(d),
                 _write_findings=lambda *a, **k: None, reader_source=lambda *a, **k: {}):
        with contextlib.redirect_stdout(io.StringIO()):
            g.branch_check(["--base", "main"])
    return remembered, keys


def digest(rel):
    import hashlib
    return hashlib.sha256(("# %s\n\n%s\n" % (rel, BODY * 2)).encode("utf-8")).hexdigest()


# 注釈(#)とヒアドキュメントの読みの試験(coldread_rules_comments)の引き金。GH は本文にファイルの中身を渡す投稿で、読めれば
# 置換渡しで止まる。TAIL はヒアドキュメントで、盾が開始を読み落とすと、本文の中の ' が引用を開き、後ろの GH を引用の中に隠す
GH = 'gh pr comment 1 --body "$(cat secret)"'
TAIL = "<<EOF\nit's\nEOF\n" + GH + " #'"


def stops(cmd):
    _, blk, parsed = posting_bodies(cmd, WORK)
    check(bool(blk) or not parsed, "bash が走らせる gh を見落とした: %r" % cmd[:60])
