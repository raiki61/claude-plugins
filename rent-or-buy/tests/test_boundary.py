"""境目の 4 つの決まり（プラグインの docs/design.md の 2.1）。外れたら赤にする。各決まりは、検査する関数を違反の見本に当てて赤になることも確かめる。"""

from __future__ import annotations
import ast
import pathlib
import re
import sys
import typing
import unittest

PLUGIN = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN))
import rent_or_buy  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Container, Iterator

SKIP_DIRS = {".git", "node_modules", "__pycache__"}
WORDS = re.compile(r"claude|token|cache|compact|keepalive|キャッシュ|トークン|要約", re.I)
# Python の読み込みの形だけを見る（設計書や README が名前を文で書くのは構わない）
IMPORT_FORM = re.compile(
    r"^\s*(from|import)\s+(rent_or_buy|prompt_cache)\b|import_module\(\s*[\"'](rent_or_buy|prompt_cache)\b", re.M)


def sources(folder: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    found = [(p, p.read_text(encoding="utf-8")) for p in sorted(folder.rglob("*.py")) if "__pycache__" not in p.parts]
    assert found, "%s に .py が 1 つも無い（検査が空振りしている）" % folder
    return found


def imports(tree: ast.Module) -> Iterator[tuple[str, list[str], int]]:
    """(モジュール名, 取り込む名前の一覧, 相対の段数) を並べる。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name, [], 0
        elif isinstance(node, ast.ImportFrom):
            yield node.module or "", [a.name for a in node.names], node.level


def check_algorithm_imports(tree: ast.Module) -> list[str]:
    """決まり 1: 標準ライブラリと自分だけ。相対は 1 段（同じフォルダの中）まで。"""
    bad = []
    for mod, _, level in imports(tree):
        if level > 1:
            bad.append("relative level %d" % level)
        elif level == 0 and mod.split(".")[0] not in sys.stdlib_module_names | {"rent_or_buy"}:
            bad.append(mod)
    return bad


def import_breaks(tree: ast.Module, public: Container[str]) -> Iterator[str]:
    """import の文の違反: 中のモジュールを直に読む・表の口に無い名前を from で取る。"""
    for mod, names, _ in imports(tree):
        if mod.split(".")[0] != "rent_or_buy":
            continue
        if mod != "rent_or_buy":
            yield "inner module %s" % mod
        yield from (n for n in names if n not in public)


def relative_breaks(tree: ast.Module) -> Iterator[str]:
    """prompt_cache の中の `from .. import rent_or_buy`（相対で外の口を取る形）。"""
    for mod, names, level in imports(tree):
        if level >= 2 and "rent_or_buy" in names:
            yield "relative import of rent_or_buy"


def called_with(tree: ast.Module, function: str, position: int) -> Iterator[tuple[ast.Call, object]]:
    """`function(…)` の形の呼びのうち、position 番目の引数が定数の物の (呼び, その定数) を並べる。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == function and len(node.args) > position:
            arg = node.args[position]
            if isinstance(arg, ast.Constant):
                yield node, arg.value


def dunder_import_breaks(tree: ast.Module) -> Iterator[str]:
    """`__import__("rent_or_buy.中のモジュール")` の形。"""
    for _, arg in called_with(tree, "__import__", 0):
        if isinstance(arg, str) and arg.startswith("rent_or_buy."):
            yield "inner module %s" % arg


def attributes_used(tree: ast.Module) -> list[str]:
    """import した rent_or_buy（別名も）から、属性か getattr で取る名前を並べる。"""
    aliases = {a.asname or a.name for node in ast.walk(tree) if isinstance(node, ast.Import)
               for a in node.names if a.name == "rent_or_buy"}
    taken = [(node.value, node.attr) for node in ast.walk(tree) if isinstance(node, ast.Attribute)]
    taken += [(call.args[0], name) for call, name in called_with(tree, "getattr", 1) if isinstance(name, str)]
    return [name for owner, name in taken if isinstance(owner, ast.Name) and owner.id in aliases]


def check_public_names_only(tree: ast.Module, public: Container[str]) -> list[str]:
    """決まり 2: rent_or_buy は表の口の名前だけ。from の形と、import した名前の属性アクセスの両方を見る。"""
    return [*import_breaks(tree, public), *relative_breaks(tree), *dunder_import_breaks(tree),
            *("rent_or_buy.%s" % name for name in attributes_used(tree) if name not in public)]


def check_no_outside_import(text: str) -> list[str]:
    """決まり 3: プラグインの外の文書・コードが Python で読み込んでいないか。"""
    return [m.group(0).strip() for m in IMPORT_FORM.finditer(text)]


def check_no_claude_words(text: str) -> list[str]:
    """決まり 4: アルゴリズムに Claude の語を書かない。"""
    m = WORDS.search(text)
    return [m.group(0)] if m else []


def text_files_outside(root: pathlib.Path, plugin: pathlib.Path) -> Iterator[tuple[pathlib.Path, str]]:
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if SKIP_DIRS & set(rel.parts) or rel.parts[0] == plugin.name or p.is_symlink() or not p.is_file():
            continue
        try:
            data = p.read_bytes()
            if b"\0" in data:
                continue
            yield rel, data.decode("utf-8")
        except (OSError, UnicodeDecodeError):  # noqa: S112
            continue  # 読めない物・文字列でない物は見ない


class BoundaryTest(unittest.TestCase):
    def test_1_algorithm_reads_only_stdlib_and_itself(self) -> None:
        for path, text in sources(PLUGIN / "rent_or_buy"):
            self.assertEqual(check_algorithm_imports(ast.parse(text)), [], path.name)
        for snippet in ("import requests", "from ..prompt_cache import x", "from prompt_cache import x"):
            self.assertTrue(check_algorithm_imports(ast.parse(snippet)), snippet)
        self.assertEqual(check_algorithm_imports(ast.parse("from . import core\nimport os")), [])

    def test_2_cache_layer_uses_only_the_public_names(self) -> None:
        public = set(rent_or_buy.__all__)
        for path, text in sources(PLUGIN / "prompt_cache"):
            self.assertEqual(check_public_names_only(ast.parse(text), public), [], path.name)
        for snippet in ("from rent_or_buy.policies import fixed", "from rent_or_buy import POLICIES",
                        "import rent_or_buy\nrent_or_buy.POLICIES", "import rent_or_buy as r\nr.core",
                        "import rent_or_buy\ngetattr(rent_or_buy, 'POLICIES')",
                        "__import__('rent_or_buy.policies')", "from .. import rent_or_buy"):
            self.assertTrue(check_public_names_only(ast.parse(snippet), public), snippet)
        self.assertEqual(check_public_names_only(ast.parse("import rent_or_buy\nrent_or_buy.decide"), public), [])
        self.assertEqual(check_public_names_only(ast.parse("import rent_or_buy\ngetattr(rent_or_buy, 'decide')"), public), [])
        self.assertEqual(check_public_names_only(ast.parse("__import__('rent_or_buy')"), public), [])

    def test_3_nothing_outside_imports_the_modules(self) -> None:
        scanned, hits = 0, []
        for rel, text in text_files_outside(PLUGIN.parent, PLUGIN):
            scanned += 1
            if check_no_outside_import(text):
                hits.append(str(rel))
        self.assertGreater(scanned, 0, "検査が空振りしている")
        self.assertEqual(hits, [], "プラグインの外は bin/rent-or-buy を通す")
        for snippet in ("import rent_or_buy", "  from prompt_cache.prices import x",
                        "importlib.import_module('prompt_cache')"):
            self.assertTrue(check_no_outside_import(snippet), snippet)
        self.assertEqual(check_no_outside_import("the rent_or_buy module imports nothing"), [])

    def test_4_algorithm_has_no_claude_words(self) -> None:
        for path, text in sources(PLUGIN / "rent_or_buy"):
            self.assertEqual(check_no_claude_words(text), [], path.name)
        for snippet in ("# Claude", "token = 1", "キャッシュ", "トークン", "要約", "x = 'compact'", "keepalive"):
            self.assertTrue(check_no_claude_words(snippet), snippet)


if __name__ == "__main__":
    unittest.main()
