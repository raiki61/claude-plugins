"""文書が、機械の側（コード・CI・設定）と食い違わないか。スキルとコマンドの頭と本文が、黙って切れない形か。"""
import ast
import pathlib
import re

import pytest
from case_scripts import Row, check, rows
from gate_hook import REPO, load

ATTENTION = REPO / "attention"
LIB = ATTENTION / "scripts" / "lib"


# ---- 全部のプラグインを走査するケースの台本（見ることと出典は、それぞれの台本の頭） ----
SCANS = [
    *rows("tests/skill-descriptions-case.py",
          ("スキルの説明のチェック: 空白の後の # で切れる・引用符の後ろの注釈・値の中の ---・読めない YAML・1 行目でない頭・空の説明・SKILL.md の 1,025 字・スキルとコマンドの description と when_to_use の合わせて 1,537 字・置き場を変えたプラグイン・何も見つからないプラグインを落とし、引用符や畳む書き方の中の # と CRLF・BOM・フィールドと同じ深さの注釈の行・bin/ のコマンドだけのプラグインは通す",
           "arms", "SKILL_DESCRIPTION_ARMS_OK"),
          ("スキルの説明のチェック: 全部のプラグインのスキル・コマンド・役の説明が YAML で黙って切れず、公式の字数の上限（SKILL.md 1,024 字・一覧 1,536 字）に収まる",
           "tree", "SKILL_DESCRIPTIONS_OK")),
    *rows("tests/skill-body-case.py",
          ("スキルの本文のチェック: 500 行の本文・無いリンクの先・ルートの外を指すリンク・目次の無い 100 行超えの別ファイル・外す一覧に残った満たした物と無い物・置き場を変えたプラグイン・空の走査を落とし、頭の YAML・コードの中のリンクの形・URL と変数・スクリプトは見ない",
           "arms", "SKILL_BODY_ARMS_OK"),
          ("スキルの本文のチェック: 全部のプラグインのスキルとコマンドの本文が 500 行未満で、指したリンクの先がプラグインの中に在り、100 行を超える別ファイルに目次が有る（外す一覧の物を除く）",
           "tree", "SKILL_BODY_OK")),
    *rows("tests/python-launch-case.py",
          ("Python の起動の形のチェック: 素の python・python3・python3.N の起動と command -v・which・type -p で選ぶ形を落とし、run-python.sh を通す行・文の中の python・路の一部は通す。hooks.json・plugin.json に直に書いたフック・skills と commands の下の深い .md を見て、外した字の隣の起動・外す一覧の当たらなくなった字・置き場を変えたプラグイン・空の走査を落とす",
           "arms", "PYTHON_LAUNCH_ARMS_OK"),
          ("Python の起動の形のチェック: 全部のプラグインのフック（hooks/hooks.json）とスキル・コマンドの本文が、Python を素の名前か「在るか」で起動しない（外す一覧の物を除く）",
           "tree", "PYTHON_LAUNCH_OK")),
    *rows("scripts/doc-symbols.py", ("文書が名指しする機械の定数が実在する（改名で片方だけ動かない）", [str(REPO)], "DOC_SYMBOLS_OK")),
]


@pytest.mark.parametrize("row", SCANS)
def test_scans_of_every_plugin(row: Row) -> None:
    check(row)


# ---- /catchup・/what-am-i-doing の本文・README・仕様書が、機械の出力の語を同じ綴りで持つ（綴り違いは AI が探せない） ----
def skill(name: str) -> str:
    """スキルの本文と別ファイル（references/）を合わせた字（語はどちらに在ってもよい）"""
    folder = ATTENTION / "skills" / name
    return "\n".join(path.read_text(encoding="utf-8") for path in [folder / "SKILL.md", *sorted((folder / "references").glob("*.md"))])


def spoken(word: str, *paths: pathlib.Path) -> str:
    """word が、paths の機械の出力の元の字（docstring と注釈を除いた文字列）に在ることを確かめて返す。試験に語を写すだけだと、機械が語を
    変えても、文書と試験の両方が古いまま緑になる"""
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and word in node.value:
                return word
    raise AssertionError("機械の出力に「%s」が無い（機械が語を変えたなら、文書も直す）" % word)


def test_the_pages_of_catchup_use_the_words_of_the_machine() -> None:
    catchup = [ATTENTION / "scripts" / "catchup.py", *sorted(LIB.glob("catchup_*.py"))]
    [open_env] = re.findall(r'^OPEN_ENV = "([^"]+)"', (LIB / "vscode_view.py").read_text(encoding="utf-8"), re.M)
    words = [open_env, *(spoken(word, *catchup) for word in ("取り込み先", "上に積む", "依頼先の候補", "自分の痕跡以降に変わった file", "--render"))]
    pages = [skill("catchup"), *((ATTENTION / name).read_text(encoding="utf-8") for name in ("README.md", "docs/catchup-spec.md"))]
    assert [[word for word in words if word not in page] for page in pages] == [[], [], []]


def test_the_pages_with_frames_use_the_words_of_the_machine() -> None:
    """端末に変更の枠（飛び先・言語名）と絵を出すのは /what-am-i-doing だけ"""
    filelang = load(LIB / "filelang.py")
    heading = filelang.lang_tag("a.py").replace(filelang.fence_lang("a.py"), "X")   # 枠の見出しの（言語名 X）
    assert heading != filelang.lang_tag("a.py") and "X" in heading
    assert (ATTENTION / "scripts" / "figure-check.py").is_file()
    words = [spoken("ジャンプ先", LIB / "changeframe.py"), "figure-check.py", heading]
    pages = [skill("what-am-i-doing"), (ATTENTION / "README.md").read_text(encoding="utf-8")]
    assert [[word for word in words if word not in page] for page in pages] == [[], []]


def test_the_limits_of_the_spec_are_the_limits_of_the_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """仕様書のセクション 7 の上限の表が、機械の定数と同じ数値を持つ（数値の正本は仕様書。ずれたら片方が古い）"""
    monkeypatch.syspath_prepend(str(ATTENTION / "scripts"))
    monkeypatch.syspath_prepend(str(LIB))
    frame, catchup = load(LIB / "changeframe.py"), load(ATTENTION / "scripts" / "catchup.py")
    body, threads = catchup.catchup_body, catchup.catchup_threads
    limits = {
        "本文": f"{body.BODY_CAP} 行", "冒頭": f"{body.ISSUE_HEAD_LINES} 行", "件数": f"{body.ISSUE_CAP} 件",
        "スレッド": f"{threads.THREAD_BODY_CAP} 行", "指摘の件数": f"{threads.THREAD_CAP} 件", "指摘の前後": f"前後 {threads.THREAD_CONTEXT} 行",
        "依頼の出来事": f"{catchup.catchup_judge.REQUEST_WINDOW} 件", "1 file": f"{frame.FRAME_FILE_CAP} 行", "合計": f"{frame.FRAME_TOTAL_CAP} 行",
        "帯": f"{frame.FRAME_WIDTH} 桁", "畳む": f"{frame.FRAME_WHOLE} 行", "残す": f"{frame.FOLD_KEEP} 行",
        "散文": f"前後 {frame.PROSE_CONTEXT} 行", "まとめる間": f"{frame.FRAME_GAP} 行",
    }
    spec = (ATTENTION / "docs" / "catchup-spec.md").read_text(encoding="utf-8")
    table = spec[spec.index("## 7."):spec.index("## 8.")]
    assert {label: value for label, value in limits.items() if value not in table} == {}
