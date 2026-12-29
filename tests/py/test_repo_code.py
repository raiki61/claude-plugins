"""リポジトリの全体を走査する検査: 木を読むだけで破れが分かる決まり（tests/repo_rules.py）・子の出力の encoding・入口が読むモジュールの数の線。

本物の木を見る検査は、走査が黙って空回りしても緑になりうるので、違反を 1 つ足した小さな木でも赤になることを確かめる。
"""
import pathlib
import subprocess

import pytest
import repo_rules
from case_scripts import Row, check
from gate_hook import REPO


# ---- 木を読むだけで破れが分かる決まり（tests/repo_rules.py の RULES。軽い検査も同じ物を回す） ----
@pytest.mark.parametrize("rule", repo_rules.RULES, ids=[rule.__name__ for rule in repo_rules.RULES])
def test_the_tree_keeps_every_rule(rule: repo_rules.Rule) -> None:
    """検査の置き場の整数の定数は、どれも理由つきで、試験の件数の定数が無い
    名前表の要素を読む側が文字列で並べ直していない（並べた側だけ狭くなる形）
    /catchup の本文・README・仕様書が機械の出力の語を同じ綴りで持ち、仕様書のセクション 7 の上限の表が機械の定数と同じ数値を持つ"""
    assert rule(REPO) == []


@pytest.mark.parametrize("files, broken", [
    ({}, []),
    ({"tests/b.py": "COUNT = 3\n"}, ["tests/b.py: 整数の定数 COUNT に訳が無い"]),
    ({"plugin/tests/run.sh": "COUNT=3\n"}, ["plugin/tests/run.sh: 整数の定数 COUNT に訳が無い"]),
    ({"plugin/main.py": "COUNT = 3\n", "tests/b.py": 'NAME = "x"\n    INNER = 3\n'}, []),
    ({"tests/a.py": "x = 1\n"}, ["tests/repo_rules.py: NOT_RATCHET の KNOWN は、宣言が消えた"]),
], ids=["with-a-reason", "python", "shell", "not-a-constant-of-tests", "gone"])
def test_a_number_without_a_reason_is_found(tmp_path: pathlib.Path, files: dict[str, str], broken: list[str]) -> None:
    root = pathlib.Path(tree(tmp_path, {"tests/a.py": "KNOWN = 1\n", **files}))
    found = repo_rules.number_constants(root, {"KNOWN": "訳"})
    assert len(found) == len(broken) and all(line.startswith(want) for line, want in zip(found, broken)), found


# /catchup の文書と機械の小さな木。文書の語か数値の片方だけを変えると赤
PAGE = "ATTENTION_X 取り込み先 上に積む 依頼先の候補 自分の痕跡以降に変わった file --render\n"
SPEC = PAGE + "## 7. 上限\n" + "".join("| %s | %s |\n" % (label, form % 7) for label, form, _, _ in repo_rules.LIMITS) + "## 8. 次\n"
CATCHUP = {
    "attention/skills/catchup/SKILL.md": PAGE, "attention/README.md": PAGE, "attention/docs/catchup-spec.md": SPEC,
    "attention/scripts/catchup.py": "WORDS = %r\n" % PAGE, "attention/scripts/lib/vscode_view.py": 'OPEN_ENV = "ATTENTION_X"\n',
    **{"attention/scripts/lib/" + file: "".join("%s = 7\n" % name for _, _, home, name in repo_rules.LIMITS if home == file)
       for file in {file for _, _, file, _ in repo_rules.LIMITS}},
}


@pytest.mark.parametrize("rule, file, old, new, broken", [
    (repo_rules.catchup_words, "attention/README.md", "", "", []),
    (repo_rules.catchup_words, "attention/README.md", "上に積む", "上に積み", ["attention/README.md: 機械の出力の語「上に積む」が無い"]),
    (repo_rules.catchup_words, "attention/scripts/catchup.py", "上に積む", "上に積み", ["機械の出力に「上に積む」が無い"]),
    (repo_rules.catchup_limits, "attention/README.md", "", "", []),
    (repo_rules.catchup_limits, "attention/scripts/lib/changeframe.py", "FRAME_WIDTH = 7", "FRAME_WIDTH = 8",
     ["attention/docs/catchup-spec.md のセクション 7: 帯 の「8 桁」が無い"]),
], ids=["same-words", "page-changed", "machine-changed", "same-limits", "limit-changed"])
def test_a_page_apart_from_the_machine_is_found(tmp_path: pathlib.Path, rule: repo_rules.Rule, file: str, old: str, new: str, broken: list[str]) -> None:
    found = rule(written(tmp_path, {**CATCHUP, file: CATCHUP[file].replace(old, new)}))
    assert len(found) == len(broken) and all(line.startswith(want) for line, want in zip(found, broken)), found


def test_a_lost_limit_is_not_green(tmp_path: pathlib.Path) -> None:
    file = "attention/scripts/lib/changeframe.py"
    with pytest.raises(repo_rules.Hollow, match="FRAME_WIDTH"):
        repo_rules.catchup_limits(written(tmp_path, {**CATCHUP, file: CATCHUP[file].replace("FRAME_WIDTH", "WIDTH")}))


# 名前表の並べ直し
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


def tree(root: pathlib.Path, files: dict[str, str]) -> str:
    """git の作業ツリーにした小さな木のパス（検査は git に一覧を訊く）"""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return str(written(root, files))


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
    assert [line.split(" の語を")[0] for line in repo_rules.table_copies(root)] == ["t.py: 名前表 " + name for name in copied]


def test_a_tree_without_validators_is_not_green(tmp_path: pathlib.Path) -> None:
    written(tmp_path, {name: text for name, text in TREE.items() if name not in (FIRST, SECOND)})
    with pytest.raises(repo_rules.Hollow, match="検証器を 1 本も拾えない"):
        repo_rules.table_copies(tmp_path)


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


def test_every_hook_reads_only_what_it_needs() -> None:
    """毎回走る入口は、書いた数の自前のモジュールだけを読む"""
    check(Row("本物の木", "scripts/import-lines.py", (str(REPO),), "のうち 0 つが赤"))


@pytest.mark.parametrize("line, change, code, want", [row[1:] for row in LINES], ids=[row[0] for row in LINES])
def test_an_entry_over_its_line_is_found(tmp_path: pathlib.Path, line: str, change: dict[str, str], code: int, want: str) -> None:
    toml = '[[entry]]\nname = "x"\nrun = ["run.py"]\n%s\n' % line
    root = tree(tmp_path, {**LINED, **change, "plugin/import-lines.toml": toml})
    check(Row("線を置いた木", "scripts/import-lines.py", (root,), want, code))


@pytest.mark.parametrize("files, want", [({}, "入口 0 つ"), ({"plugin/import-lines.toml": ""}, "[[entry]] が 1 つも無い")],
                         ids=["線のファイルが無い", "線のファイルが空"])
def test_a_tree_without_lines_is_not_green(tmp_path: pathlib.Path, files: dict[str, str], want: str) -> None:
    """線が消えたら赤（走査が空回りしたまま緑にしない）"""
    check(Row("線の無い木", "scripts/import-lines.py", (tree(tmp_path, {**LINED, **files}),), want, 1))
