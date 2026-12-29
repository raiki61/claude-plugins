"""リポジトリのコードの全体を走査する検査: 試験の件数の定数・名前表の並べ直し・子の出力の encoding・入口が読むモジュールの数の線。

本物の木を見る検査は、走査が黙って空回りしても緑になりうるので、違反を 1 つ足した小さな木でも赤になることを確かめる。
"""
import ast
import pathlib
import re
import subprocess
from collections.abc import Iterator

import pytest
from case_scripts import Row, check
from coverage_proof import sibling_modules
from gate_hook import REPO

# ---- 試験の置き場の整数の定数 ----
# 試験の件数の定数（EXPECTED_CHECKS など）は 2026-11-18 にやめた（持ち主の決め。docs/reform/ledger.md）。下限の突合は上げ忘れも下げ忘れも
# 黙って通し、等値の突合は試験を足すたびに数を直させる。残す定数は、件数の突合でない訳をここに書く
NOT_RATCHET = {
    "MIN": "名前表の並べ直しと見なす語数の閾値",
    "NUM": "catchup の分岐表の期待値（switch-case の網羅で、件数のラチェットではない）",
    "NOW": "works-dispatch の試験が固定する今の時刻（Unix 時刻）",
    "T0": "works-dispatch の試験が固定する会話の処理が起きた時刻（Unix 時刻）",
    "CHUNK": "works-dispatch の dispatch/tests/parallel.py が 1 つのプロセスで回す試験の数の上限（速さの寸法）",
    "ME": "works-dispatch の試験の中の、この会話の処理の番号（pid）",
    "SKILL_MAX": "tests/skill-descriptions-case.py の SKILL.md の description の字数の上限（Agent Skills の仕様の 1,024 字）",
    "LISTING_MAX": "tests/skill-descriptions-case.py の description と when_to_use の合わせた字数の上限（Claude Code の一覧の 1,536 字）",
    "BODY_LINES_LIMIT": "tests/skill-body-case.py の本文の行数の上限（スキルの書き方の標準の決まり 1）",
    "TOC_OVER": "tests/skill-body-case.py が別ファイルに目次を求める行数（スキルの書き方の標準の決まり 5）",
    "TOC_HEAD": "tests/skill-body-case.py が目次を探す頭の行数（スキルの書き方の標準の決まり 5）",
    "RUNS": "tests/gh_runs.py が workflow ごとに読む run の数（この中に緑が無ければ最後の緑を別に引く）",
    "NEW_SHOWN": "tests/gh_runs.py が知らせの文に並べる落ちた試験の名前の上限",
    "OFTEN": "tests/ci-watch.py が ADR 0077 の見直す条件に使う、週の赤の回数の閾値（週に 2 回より多ければ持ち主に問う）",
    "BLAMED": "tests/ci-wait.py が、赤の原因が今の push だと決まったときに返す終わりの値（works-dispatch の --land が見て commit を戻す）",
    "RUN_DONE": "tests/run.sh の頭の done-guard の印（最後の行まで来た回だけ 1 を立てる）",
    "DEADLINE": "works-dispatch の dispatch/tests/test_toolplace.py が、起きるはずの事を待つ秒の上限",
    "GIB": "works-dispatch の dispatch/tests/test_disk.py がディスクの空きの寸法に使う 1 GiB のバイト数",
}


def test_the_tests_hold_no_count_of_tests() -> None:
    """検査の置き場の整数の定数は、どれも理由つきで、試験の件数の定数が無い"""
    declared: dict[str, list[str]] = {}
    for path in [*REPO.rglob("*.py"), *REPO.rglob("*.sh")]:
        parts = path.relative_to(REPO).parts
        if "tests" in parts and not {".git", "node_modules"} & set(parts):
            for name in re.findall(r"^([A-Z][A-Z0-9_]*)\s*=\s*[0-9]+", path.read_text(encoding="utf-8", errors="replace"), re.M):
                declared.setdefault(name, []).append("/".join(parts))
    assert {name: where for name, where in declared.items() if name not in NOT_RATCHET} == {}, "件数の定数なら置かず、違うなら訳を書く"
    assert set(NOT_RATCHET) - set(declared) == set(), "宣言が消えた名前は、表からも消す"


# ---- 名前表の並べ直し ----
# 検証器（convergence-loops/scripts/*-record.py）と、それが import する部品が正本の名前表を持つ。読む側がその要素を所属の判定
# （x in (…)）に手で並べると、表に値を足したときに、その値だけが黙って判定の外に落ちる
MIN = 2   # 1 語の一致は普通の参照


def members(node: ast.AST) -> set[str]:
    """式から取れる文字列の集合（タプル・リスト・集合・辞書の鍵。包む呼び出しの引数と、lambda と typing.Literal[…] の中も見る）。取れなければ空"""
    if isinstance(node, ast.Lambda):
        return members(node.body)
    if isinstance(node, ast.Subscript):
        return members(node.slice)
    if isinstance(node, ast.Call):
        return next(filter(None, map(members, node.args)), set())
    parts = {ast.Tuple: "elts", ast.List: "elts", ast.Set: "elts", ast.Dict: "keys"}.get(type(node))
    items = getattr(node, parts) if parts else []
    words = {item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)}
    return words if all(isinstance(item, ast.Constant) and item.value in words for item in items) else set()


def named_value(node: ast.stmt) -> tuple[str, ast.expr] | None:
    """名前表になりうる代入の (名前, 値)。大文字の名前への代入（型の注記の有る物も）と、語の閉じた型 `X = typing.Literal[…]`"""
    match node:
        case ast.Assign(targets=[ast.Name(id=name), *_], value=value) | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
            return (name, value) if name.isupper() or isinstance(value, ast.Subscript) else None
    return None


def name_tables(root: pathlib.Path) -> dict[tuple[pathlib.Path, str], set[str]]:
    """検証器とその部品の、モジュール直下の名前表。(ファイル, 名前) → 語の集合（同じ名前の表が検証器ごとに在る）"""
    validators = sorted((root / "convergence-loops" / "scripts").glob("*-record.py"))
    assert validators, "検証器を 1 本も拾えない（置き場が移ったのに glob が古い）"
    found = {}
    for path in sorted(set().union(*map(sibling_modules, validators))):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if (named := named_value(node)) and len(words := members(named[1])) >= MIN:
                key = path, named[0]
                assert key not in found, "同じ名前の表が 1 つのファイルに 2 つ在り、先の表が照合から落ちる: %s" % (key,)
                found[key] = words
    return found


def membership_tests(root: pathlib.Path) -> Iterator[tuple[pathlib.Path, set[str]]]:
    """読む側の所属の判定（in・not in）の (ファイル, 語の集合)"""
    for path in sorted(path for folder in ("convergence-loops/scripts", "scripts", "tests") for path in (root / folder).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
                yield from ((path, members(right)) for right in node.comparators)


def table_copies(root: pathlib.Path) -> list[tuple[str, str]]:
    """名前表の 2 語以上を並べ直している所属の判定の (ファイルの名前, 表の名前)"""
    tables, tests = name_tables(root), list(membership_tests(root))
    assert tables and tests, "走査が空回りしている（名前表 %d・所属の判定 %d）" % (len(tables), len(tests))
    return [(path.name, name) for path, words in tests for (owner, name), table in tables.items()
            if len(words) >= MIN and words <= table and path.resolve() != owner]


def test_no_reader_copies_a_name_table() -> None:
    """名前表の要素を読む側が文字列で並べ直していない（並べた側だけ狭くなる形）"""
    assert table_copies(REPO) == []


FIRST, SECOND = "convergence-loops/scripts/e-record.py", "convergence-loops/scripts/x-record.py"
READER = "tests/t.py"
TREE = {   # 検証器 2 本と、直に import する部品と、部品の先の共有の部品。読む側は、表と 1 語だけ重なる
    FIRST: 'import record_common\nKINDS = ("alpha", "beta", "gamma")\n',
    SECOND: 'from review_t import PART\nFIELDS = ["one", "two"]\n',
    "convergence-loops/scripts/record_common.py": 'COMMON = {"p": 1, "q": 2}\n',
    "convergence-loops/scripts/review_t.py": 'from record_common import COMMON\nPART = ("m", "n")\n',
    READER: 'def f(k):\n    return k in ("alpha", "delta")\n',
}


def written(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("test, change, copied", [
    ('k in ("alpha", "delta")', {}, []),
    ('k in ("alpha", "beta")', {}, ["KINDS"]),
    ('k in ("alpha", "beta")', {FIRST: 'KINDS = tables("k", lambda: {"alpha": 1, "beta": 2})\n'}, ["KINDS"]),
    ('k in ("alpha", "beta")', {FIRST: 'KINDS: dict[Kind, int] = {"alpha": 1, "beta": 2}\n'}, ["KINDS"]),
    ('k in ("alpha", "beta")', {FIRST: 'Kind = typing.Literal["alpha", "beta", "gamma"]\n'}, ["Kind"]),
    ('k not in ["p", "q"]', {}, ["COMMON"]),
    ('k in ("m", "n")', {}, ["PART"]),
    ('k not in ["p", "q"]', {FIRST: 'KINDS = ("alpha", "beta", "gamma")\n'}, ["COMMON"]),
    ('k in ("m", "n")', {SECOND: 'FIELDS = ["one", "two"]\n'}, []),
], ids=["one-word", "two-words", "wrapped-table", "annotated-table", "closed-type", "shared-part", "direct-part", "part-of-a-part", "not-imported"])
def test_a_copied_table_is_found(tmp_path: pathlib.Path, test: str, change: dict[str, str], copied: list[str]) -> None:
    root = written(tmp_path, {**TREE, **change, READER: "def f(k):\n    return %s\n" % test})
    assert table_copies(root) == [("t.py", name) for name in copied]


def test_a_tree_without_validators_is_not_green(tmp_path: pathlib.Path) -> None:
    written(tmp_path, {name: text for name, text in TREE.items() if name not in (FIRST, SECOND)})
    with pytest.raises(AssertionError, match="検証器を 1 本も拾えない"):
        table_copies(tmp_path)


# ---- 子の出力の encoding と、日本語を出す入口の標準出力（scripts/sub-encoding.py。訳と母数の取り方はその頭） ----
RECONFIGURE = 'for _s in (sys.stdout,):\n    _s.reconfigure(encoding="utf-8")\n'
SHELL = "cat > \"$WORK/a.py\" <<'A'\nimport sys\n" + RECONFIGURE + "A\n\"$PY_BIN\" - x <<'B'\nimport sys\n" + RECONFIGURE + "B\n"
IN_FILE = '    _s.reconfigure(encoding="utf-8")\nA\n'   # ファイルに書く形の埋め込みの、直す行
MAIN = 'if __name__ == "__main__":\n'
HELPER = {"helper.py": 'import sys\ndef fix():\n    sys.stdout.reconfigure(encoding="utf-8")\n'}
GOOD = {"tests/run.sh": SHELL, "good.py": 'import subprocess, sys\nsys.stdout.reconfigure(encoding="utf-8")\n'
        'subprocess.run(["x"], text=True, encoding="utf-8")\n' + MAIN + '    print("x")\n'}
ENCODING = [
    ("見本どおりなら緑", {}, 0, "SUB_ENCODING_OK"),
    ("別名の import で text=True だけの呼びは赤", {"bad.py": 'import subprocess as sp\nsp.run(["x"], text=True)\n'}, 1,
     "bad.py:2: 子の出力を文字で読むのに encoding が無い"),
    ("埋め込みの script が reconfigure を語のコメントだけで持つと赤",
     {"tests/run.sh": SHELL.replace(IN_FILE, "    pass  # _s.reconfigure(encoding=\nA\n")}, 1, "tests/run.sh の a.py: 標準出力の encoding を直す呼びが無い"),
    ("部品（tests/run/）の埋め込みの script も見る", {"tests/run/10-x.sh": SHELL.replace(IN_FILE, "    pass\nA\n")}, 1,
     "tests/run/10-x.sh の a.py: 標準出力の encoding を直す呼びが無い"),
    ("起動の口が直さずに print すると赤", {"entry.py": MAIN + '    print("x")\n'}, 1, "entry.py: 起動の口を持ち標準出力に書くのに"),
    ("__main__ の形を持たずに頂で print する台本も、直さなければ赤", {"top.py": 'import sys\nprint("x")\n'}, 1, "top.py: 起動の口を持ち標準出力に書くのに"),
    ("関数の中でだけ書く部品は起動の口に数えない", {"lib.py": 'import sys\ndef f():\n    print("x")\n'}, 0, "起動の口 1 本"),
    ("同じ置き場の関数で直す起動の口は緑", {**HELPER, "main2.py": "from helper import fix\n" + MAIN + '    fix()\n    print("x")\n'}, 0,
     "同じ置き場の関数で直す 1 本"),
    ("その関数を import しただけで呼ばない起動の口は赤", {**HELPER, "main2.py": "from helper import fix\n" + MAIN + '    print("x")\n'}, 1,
     "main2.py: 起動の口を持ち標準出力に書くのに"),
]


def test_every_child_is_read_with_an_encoding() -> None:
    """子の出力を文字で読む呼びは encoding を明示している（Windows の既定コーデックに依らない）"""
    check(Row("本物の木", "scripts/sub-encoding.py", (str(REPO),), "SUB_ENCODING_OK"))


@pytest.mark.parametrize("change, code, want", [row[1:] for row in ENCODING], ids=[row[0] for row in ENCODING])
def test_a_missing_encoding_is_found(tmp_path: pathlib.Path, change: dict[str, str], code: int, want: str) -> None:
    check(Row("違反を足した木", "scripts/sub-encoding.py", (str(written(tmp_path, {**GOOD, **change})),), want, code))


# ---- 毎回走る入口が読む自前のモジュールの数の線（scripts/import-lines.py。訳はその頭） ----
# 入口 run.py は、いつも own と json を読み、標準入力が more のときだけ own_more も読む
LINED = {"plugin/run.py": "import json\nimport sys\nimport own\nif sys.stdin.read() == 'more':\n    import own_more\n",
         "plugin/own.py": "", "plugin/own_more.py": ""}
LINES = [
    ("書いた数のとおりなら緑。標準ライブラリは数えない", "modules = 1", {}, 0, "1 つのうち 0 つが赤"),
    ("線を超えれば赤", "modules = 0", {}, 1, "自前のモジュールを 1 本読んだ"),
    ("if の中の import も、その起動で通れば数える", 'stdin = "more"\nmodules = 1', {}, 1, "自前のモジュールを 2 本読んだ"),
    ("0 でない値で終わった物は緑にしない", "modules = 1", {"plugin/own.py": "raise SystemExit(2)"}, 1, "数えられない"),
    ("途中で落ちて 0 で終わり、少なく数えた物も緑にしない", "modules = 2", {"plugin/run.py": "import sys\nimport own\nsys.exit(0)\nimport own_more\n"}, 1,
     "自前のモジュールを 1 本読んだ"),
    ("自前のモジュールを 1 本も数えなかった物も緑にしない", "modules = 1", {"plugin/run.py": ""}, 1, "自前のモジュールを 0 本読んだ"),
]


def lined(root: pathlib.Path, files: dict[str, str]) -> str:
    """git の作業ツリーにした小さな木のパス（検査は git に一覧を訊く）"""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return str(written(root, files))


def test_every_hook_reads_only_what_it_needs() -> None:
    """毎回走る入口は、書いた数の自前のモジュールだけを読む"""
    check(Row("本物の木", "scripts/import-lines.py", (str(REPO),), "のうち 0 つが赤"))


@pytest.mark.parametrize("line, change, code, want", [row[1:] for row in LINES], ids=[row[0] for row in LINES])
def test_an_entry_over_its_line_is_found(tmp_path: pathlib.Path, line: str, change: dict[str, str], code: int, want: str) -> None:
    toml = '[[entry]]\nname = "x"\nrun = ["run.py"]\n%s\n' % line
    root = lined(tmp_path, {**LINED, **change, "plugin/import-lines.toml": toml})
    check(Row("線を置いた木", "scripts/import-lines.py", (root,), want, code))


@pytest.mark.parametrize("files, want", [({}, "入口 0 つ"), ({"plugin/import-lines.toml": ""}, "[[entry]] が 1 つも無い")],
                         ids=["線のファイルが無い", "線のファイルが空"])
def test_a_tree_without_lines_is_not_green(tmp_path: pathlib.Path, files: dict[str, str], want: str) -> None:
    """線が消えたら赤（走査が空回りしたまま緑にしない）"""
    check(Row("線の無い木", "scripts/import-lines.py", (lined(tmp_path, {**LINED, **files}),), want, 1))
