#!/usr/bin/env python3
"""リポジトリのファイルを読むだけで破れが分かる決まりの一覧（RULES）と、それを木に当てる入口。

回すのは 2 か所: 軽い検査（scripts/light-check.sh。--land のゲートと main への push の前のフック）と、main に入った後の CI
（tests/py/test_repo_code.py が、RULES の全部を本物の木に当て、わざと破った小さな木で赤になることも見る）。
試験は置かない: 本体を import も起動もせず、ファイルの字を照合するだけにする（試験を回すのは CI だけ。docs/adr/0077-tests-run-only-in-ci.md）。

足した訳: 同じ照合が pytest の中にだけ在った頃は、定数の訳の書き忘れのような、ファイルを読めば分かる破れが、main に入ってから CI で見つかった
（run 51268854722・run 52480091073。タスク 2e3b09）。新しい決まりは試験に直に書かず、ここに関数で足して RULES に載せれば、2 か所の両方が回す。
書くのは標準ライブラリだけ（軽い検査は、パッケージを入れていない機械でも回る）。YAML を読む CI の設定の照合は、PyYAML が要るので
tests/py/test_workflows.py に在る。
既製品を使わない訳（2026-12-29 に調べた）: 照合するのがこのリポジトリの表（定数の訳・検証器の名前表・仕様書の表）で、別のファイルの中身どうしを突き合わせる。
Semgrep の無料の版は 1 つのファイルの中だけを見る（https://docs.semgrep.dev/semgrep-pro-vs-oss ）。

使い方: python3 tests/repo_rules.py。終わりの値: 0 は緑（REPO_RULES_OK の行）、1 は赤（破れを 1 行ずつ出す）。
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys
import typing
from collections.abc import Callable, Iterator, Mapping

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "scripts")]
from repofiles import listed  # noqa: E402
from sibling_modules import sibling_modules  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


class Hollow(Exception):
    """走査が空回りして、何も照合できていない（破れが 0 件でも緑にしない）"""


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


def number_constants(root: pathlib.Path, reasons: Mapping[str, str] = NOT_RATCHET) -> list[str]:
    """検査の置き場の整数の定数は、どれも理由つきで、試験の件数の定数が無い"""
    declared: dict[str, list[str]] = {}
    for file in listed(root, (".py", ".sh"), untracked=True):
        path = root / file
        if "tests" in path.relative_to(root).parts and path.is_file():   # 消してまだ add していない物は、一覧に在っても木に無い
            for name in re.findall(r"^([A-Z][A-Z0-9_]*)\s*=\s*[0-9]+", path.read_text(encoding="utf-8", errors="replace"), re.M):
                declared.setdefault(name, []).append(file)
    return ["%s: 整数の定数 %s に訳が無い（試験の件数の定数なら置かず、違うなら tests/repo_rules.py の NOT_RATCHET に訳を書く）" % (file, name)
            for name, files in sorted(declared.items()) if name not in reasons for file in files] + [
        "tests/repo_rules.py: NOT_RATCHET の %s は、宣言が消えた（表からも消す）" % name for name in sorted(set(reasons) - set(declared))]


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
    if not validators:
        raise Hollow("検証器を 1 本も拾えない（置き場が移ったのに glob が古い）")
    found = {}
    for path in sorted(set().union(*map(sibling_modules, validators))):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if (named := named_value(node)) and len(words := members(named[1])) >= MIN:
                key = path, named[0]
                if key in found:
                    raise Hollow("同じ名前の表が 1 つのファイルに 2 つ在り、先の表が照合から落ちる: %s" % (key,))
                found[key] = words
    return found


def membership_tests(root: pathlib.Path) -> Iterator[tuple[pathlib.Path, set[str]]]:
    """読む側の所属の判定（in・not in）の (ファイル, 語の集合)"""
    for path in sorted(path for folder in ("convergence-loops/scripts", "scripts", "tests") for path in (root / folder).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
                yield from ((path, members(right)) for right in node.comparators)


def table_copies(root: pathlib.Path) -> list[str]:
    """名前表の要素を、読む側が文字列で並べ直していない（並べた側だけ狭くなる形）"""
    tables, tests = name_tables(root), list(membership_tests(root))
    if not (tables and tests):
        raise Hollow("走査が空回りしている（名前表 %d・所属の判定 %d）" % (len(tables), len(tests)))
    return ["%s: 名前表 %s の語を文字列で並べ直している（表を import して使う）" % (path.name, name)
            for path, words in tests for (owner, name), table in tables.items()
            if len(words) >= MIN and words <= table and path.resolve() != owner]


# ---- /catchup の本文・README・仕様書と、機械の側（attention/scripts） ----
def spoken(root: pathlib.Path, pattern: str) -> set[str]:
    """attention/scripts の下の、pattern に当たるファイルが持つ文字列（docstring と注釈を除く）"""
    words: set[str] = set()
    for path in sorted((root / "attention" / "scripts").glob(pattern)):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        words |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs}
    return words


def constant(root: pathlib.Path, file: str, name: str) -> object:
    """attention/scripts/lib の file が、モジュールの直下で name に入れる定数"""
    path = root / "attention" / "scripts" / "lib" / file
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] == [name] and isinstance(node.value, ast.Constant):
            return node.value.value
    raise Hollow("%s に定数 %s が無い（名前か置き場を変えたなら、tests/repo_rules.py も直す）" % (file, name))


def catchup_words(root: pathlib.Path) -> list[str]:
    """/catchup の本文・README・仕様書が、機械の出力の語を同じ綴りで持つ（綴り違いは AI が探せない）"""
    said = spoken(root, "catchup.py") | spoken(root, "lib/catchup_*.py")
    words = ["取り込み先", "上に積む", "依頼先の候補", "自分の痕跡以降に変わった file", "--render"]
    # 語をここに写すだけだと、機械が語を変えても、文書とこの表の両方が古いまま緑になる
    lost = ["機械の出力に「%s」が無い（機械が語を変えたなら、文書と tests/repo_rules.py も直す）" % word for word in words if not any(word in text for text in said)]
    skill = root / "attention" / "skills" / "catchup"
    pages = {"skills/catchup": [skill / "SKILL.md", *sorted((skill / "references").glob("*.md"))],   # 語は本文と別ファイルのどちらに在ってもよい
             "README.md": [root / "attention" / "README.md"], "docs/catchup-spec.md": [root / "attention" / "docs" / "catchup-spec.md"]}
    texts = {name: "\n".join(path.read_text(encoding="utf-8") for path in paths) for name, paths in pages.items()}
    return lost + ["attention/%s: 機械の出力の語「%s」が無い" % (name, word)
                   for name, text in texts.items() for word in [str(constant(root, "vscode_view.py", "OPEN_ENV")), *words] if word not in text]


LIMITS = [   # 仕様書のセクション 7 の表の行の名前・表の書き方・定数の在るファイルと名前
    ("本文", "%s 行", "catchup_body.py", "BODY_CAP"), ("冒頭", "%s 行", "catchup_body.py", "ISSUE_HEAD_LINES"),
    ("件数", "%s 件", "catchup_body.py", "ISSUE_CAP"), ("スレッド", "%s 行", "catchup_threads.py", "THREAD_BODY_CAP"),
    ("指摘の件数", "%s 件", "catchup_threads.py", "THREAD_CAP"), ("指摘の前後", "前後 %s 行", "catchup_threads.py", "THREAD_CONTEXT"),
    ("依頼の出来事", "%s 件", "catchup_judge.py", "REQUEST_WINDOW"), ("1 file", "%s 行", "changeframe.py", "FRAME_FILE_CAP"),
    ("合計", "%s 行", "changeframe.py", "FRAME_TOTAL_CAP"), ("帯", "%s 桁", "changeframe.py", "FRAME_WIDTH"),
    ("畳む", "%s 行", "changeframe.py", "FRAME_WHOLE"), ("残す", "%s 行", "changeframe.py", "FOLD_KEEP"),
    ("散文", "前後 %s 行", "changeframe.py", "PROSE_CONTEXT"), ("まとめる間", "%s 行", "changeframe.py", "FRAME_GAP"),
]


def catchup_limits(root: pathlib.Path) -> list[str]:
    """仕様書のセクション 7 の上限の表が、機械の定数と同じ数値を持つ（数値の正本は仕様書。ずれたら片方が古い）"""
    spec = (root / "attention" / "docs" / "catchup-spec.md").read_text(encoding="utf-8")
    table = spec[spec.index("## 7."):spec.index("## 8.")]
    values = [(label, form % constant(root, file, name), file, name) for label, form, file, name in LIMITS]
    return ["attention/docs/catchup-spec.md のセクション 7: %s の「%s」が無い（%s の %s と食い違う）" % row for row in values if row[1] not in table]


# ---- 一覧と入口 ----
Rule = Callable[[pathlib.Path], typing.List[str]]   # 木のルートを受け、破れを 1 件 1 行で返す。docstring の 1 行目が決まりの文
RULES: tuple[Rule, ...] = (number_constants, table_copies, catchup_words, catchup_limits)


def main() -> int:
    red = 0
    for rule in RULES:
        try:
            broken = rule(ROOT)
        except Hollow as exc:
            broken = [str(exc)]
        if broken:
            red += 1
            print("破れた決まり: %s" % (rule.__doc__ or "").strip().split("\n")[0], *("  " + line for line in broken), sep="\n")
    if not red:
        print("REPO_RULES_OK 決まり %d 個" % len(RULES))
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
