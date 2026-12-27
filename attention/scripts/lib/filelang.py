"""ファイルの種類（拡張子）ごとの書き方の表。コメントの記号・散文か設定か・枠に付ける言語名（highlight.js の名前）。

変更の枠（changeframe）・新しいファイルの骨組み（fileoutline）・木の周辺の選び（filetree）・枠のための diff の取り方
（changemap.frame_diff）が同じ表を読む。種類を足すときはここだけを直す。"""

from __future__ import annotations


def ext_of(path: str) -> str:
    """拡張子（小文字）。なければ ""。"""
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[-1].lower() if "." in base else ""


COMMENT_BY_EXT = {
    ("//", ""): {"ts", "tsx", "js", "jsx", "mjs", "go", "java", "kt", "kts", "c", "h", "cc", "cpp",
                 "hpp", "cs", "rs", "swift", "scala", "php", "hcl", "tf", "tfvars", "groovy", "dart",
                 "proto", "json", "jsonc", "scss", "less", "sass"},
    ("--", ""): {"sql", "lua", "hs", "elm"},
    ("/*", " */"): {"css"},
    ("<!--", " -->"): {"md", "html", "htm", "xml", "svg", "vue"},  # 散文・markup
}


# 関数の境目がない file。-W は「行頭が字下げなしの行」を関数の頭とみなすので、ここで -W を使うと
# yaml の 1 行の変更が top-level key から 60 行の枠になり、飛び先も 28 行ずれる（実測）
PROSE_EXT = {"md", "txt", "adoc", "rst", "html", "htm", "xml", "json", "jsonc", "csv", "lock",
             "yml", "yaml", "toml", "ini", "cfg"}


# 枠に付ける言語名（highlight.js の名前）。AI が ```<言語名> に写す。機械が決めるのは、AI に選ばせると
# スキルの文書の例にない .md を plaintext にして色が消えた（実走で実測）から。表にない種類は拡張子をそのまま出す——
# highlight.js が知らなければ色が付かないだけで害はなく、別の描画器なら付く。plaintext は拡張子がない file だけ
FENCE_BY_EXT = {
    "python": {"py", "pyi"}, "markdown": {"md", "markdown"}, "bash": {"sh", "bash", "zsh", "bats"},
    "yaml": {"yml", "yaml"}, "json": {"json", "jsonc"}, "typescript": {"ts", "tsx"},
    "javascript": {"js", "jsx", "mjs", "cjs"}, "go": {"go"}, "rust": {"rs"}, "java": {"java"},
    "kotlin": {"kt", "kts"}, "ruby": {"rb"}, "c": {"c", "h"}, "cpp": {"cc", "cpp", "cxx", "hh", "hpp"},
    "csharp": {"cs"}, "swift": {"swift"}, "scala": {"scala"}, "php": {"php"}, "sql": {"sql"},
    "lua": {"lua"}, "dart": {"dart"}, "groovy": {"groovy"}, "gradle": {"gradle"}, "protobuf": {"proto"},
    "html": {"html", "htm", "vue"}, "xml": {"xml", "svg", "plist"}, "css": {"css"}, "scss": {"scss"},
    "less": {"less"}, "toml": {"toml"}, "ini": {"ini", "cfg"}, "diff": {"diff", "patch"},
    "asciidoc": {"adoc"}, "makefile": {"mk"}, "powershell": {"ps1"}, "perl": {"pl", "pm"},
    "r": {"r"}, "haskell": {"hs"}, "elm": {"elm"}, "elixir": {"ex", "exs"}, "graphql": {"graphql", "gql"},
}


def fence_lang(path: str) -> str:
    """その file の枠に付ける言語名（highlight.js の名前）。表にない種類は拡張子そのまま、拡張子のない file は plaintext。"""
    base = path.rsplit("/", 1)[-1].lower()
    if base.startswith("dockerfile") or base.endswith(".dockerfile"):
        return "dockerfile"
    if base in ("makefile", "gnumakefile"):
        return "makefile"
    ext = ext_of(path)
    for lang, exts in FENCE_BY_EXT.items():
        if ext in exts:
            return lang
    return ext if ext and ext not in ("txt", "text") else "plaintext"


def lang_tag(path: str) -> str:
    """枠の見出しの末尾に置く（言語名 X）。AI はこれを ```X に写す。"""
    return f"（言語名 {fence_lang(path)}）"


def comment_marks(path: str) -> tuple[str, str]:
    """その file のコメントの (前, 後)。知らない種類は #。"""
    ext = ext_of(path)
    for marks, exts in COMMENT_BY_EXT.items():
        if ext in exts:
            return marks
    return "#", ""


def is_prose(path: str) -> bool:
    """散文・設定（md・txt・json など）。関数がなく git diff -W の文脈が file 全体に広がるので、diff は
    文脈 PROSE_CONTEXT 行で取る（frame_diff）。枠と飛び先はコードと同じに出す。"""
    return ext_of(path) in PROSE_EXT
