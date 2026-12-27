#!/usr/bin/env python3
"""comment-ratio.sh の中身: 差分の追加行に占める注釈（コメント・docstring）の行数と比率を数える。

引数・出力・終了の値の契約は comment-ratio.sh の頭が正本。comment-ratio.sh が run-python.sh を通して
`comment_ratio.py <BASE の SHA> <比較先の ref か空> <1 か 0（--json の有無）>` の形で起動する。手順書から直に打たない。
以前は comment-ratio.sh の中のヒアドキュメントに埋め込んでいた（2026-12-08 に分けた。理由は docs/structure.md）。
"""
import dataclasses
import io
import json
import pathlib
import re
import sys
import tokenize
import typing

# 検証器と同じく、自分の在り処から明示でパスに足して、隣の下回りを読む。出力を UTF-8 に固定するのは、Windows の既定コンソール
# 〔cp932 など〕で本文の記号を書いて落ち、その終了の値が、測れなかったことを示す 2 と混ざらないようにするため。
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cli_base import InputError, git_text, utf8_output  # noqa: E402

utf8_output()

Base = typing.NewType("Base", str)   # 差分の始まりの SHA
Ref = typing.NewType("Ref", str)   # 比較先の ref
RepoPath = typing.NewType("RepoPath", str)   # git が出す、リポジトリの中のパス

HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
# Python は tokenize、それ以外は C 系コメントとして数える。`#` 系の言語（Ruby・
# Shell 等）を足すな——注釈を 1 行も拾えないまま「注釈 0%」を自信ありげに出す。
EXTS = (".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt",
        ".cs", ".cpp", ".cc", ".c", ".h", ".hpp", ".swift", ".scala", ".php")


@dataclasses.dataclass(frozen=True)
class Comparison:
    """比べる 2 点（BASE と、比較先の ref。ref が None なら作業ツリー）と、その間の変更の読み方"""
    base: Base
    ref: Ref | None

    def changed_files(self) -> list[RepoPath]:
        """差分に載っている対象言語のファイル"""
        return _target_paths(git_text("diff", "--name-only", "-z", *self._points()))

    def untracked_files(self) -> list[RepoPath]:
        """差分に載っていない未追跡の対象言語ファイル。**列挙するだけで、止める判断は
        呼び出し側**（comment-ratio.sh の頭の「両者が原理的に区別できなくなる場合だけ止まる」を参照）。

        ref を指定した ref 間比較は作業ツリーを見ないので対象外。
        """
        if self.ref:
            return []
        return _target_paths(git_text("ls-files", "--others", "--exclude-standard", "-z"))

    def added_lines(self, path: RepoPath) -> set[int]:
        """差分で追加された行の、変更後ファイルにおける行番号。"""
        nums: set[int] = set()
        for line in git_text("diff", "-U0", *self._points(), "--", path).splitlines():
            m = HUNK.match(line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or 1)
                nums.update(range(start, start + count))
        return nums

    def post_image(self, path: RepoPath) -> str:
        """変更後のファイル全文。tokenize は構文的に完全なソースを要求するので、差分の
        断片でなくこちらを読む（断片を読ませると、多行文字列の閉じ引用符を docstring の
        開始と取り違えて以降を数え続ける）。"""
        if self.ref:
            return git_text("show", f"{self.ref}:{path}")
        # 非 UTF-8 のソース（Shift_JIS で保存された .java 等）でも読み切る。数えるのは行なので、
        # 化けた文字は行の数え方を変えない。**`surrogateescape` は使わない**——復号できても
        # 後段で encode し直すときに落ち、測れないのと同じになる。
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def _points(self) -> list[str]:
        """git diff に渡す比べる点（作業ツリーと比べるときは BASE だけ）"""
        return [self.base, self.ref] if self.ref else [self.base]


def _target_paths(out: str) -> list[RepoPath]:
    """`-z` 区切りの git 出力から対象言語のパスだけを取る。

    `-z` を使うのは、空白や非 ASCII を含むパスが git の既定の引用で壊れるため。
    """
    return [RepoPath(p) for p in out.split("\0") if p.endswith(EXTS)]


def annotation_lines(src: str, path: RepoPath) -> set[int]:
    """注釈（コメント・docstring）の行の行番号。数え方は拡張子で選ぶ"""
    return _python_annotation_lines(src, path) if path.endswith(".py") else _c_style_annotation_lines(src)


def _python_annotation_lines(src: str, path: RepoPath) -> set[int]:
    """コメント行と docstring 行の行番号。

    docstring の判定は「文の位置に単独で置かれた文字列」——直前の意味のあるトークンが
    NEWLINE / INDENT / DEDENT のもの。代入の右辺に来る多行文字列は数えない。
    NL（空行・コメント行の改行）で prev を上書きしないのは、それらが文の切れ目では
    ないため。
    """
    lines: set[int] = set()
    prev = tokenize.NEWLINE
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
            elif tok.type == tokenize.STRING and prev in (
                tokenize.NEWLINE,
                tokenize.INDENT,
                tokenize.DEDENT,
            ):
                lines.update(range(tok.start[0], tok.end[0] + 1))
            if tok.type not in (tokenize.NL, tokenize.COMMENT):
                prev = tok.type
    except (tokenize.TokenError, IndentationError, SyntaxError) as e:
        # 構文が壊れたファイルが 1 つでもあれば計測全体を中断する——部分的な数字は
        # ラウンド間の比較に使えず、0 を返すより「測れなかった」と表に出す方がよい。
        raise InputError(f"{path} を解析できない（構文エラー）") from e
    return lines


def _c_style_annotation_lines(src: str) -> set[int]:
    """行全体がコメントである行だけを数える。

    完全な字句解析はしない。**文字列やテンプレートリテラルの中に `/*` が
    あると、そこから `*/` までの全行をコメントとして数える**（1 個で末尾まで汚染
    されうる）。行末コメントは数えない（過小側）。
    """
    lines: set[int] = set()
    block = False
    for i, line in enumerate(src.splitlines(), 1):
        s = line.strip()
        if block:
            lines.add(i)
            if "*/" in s:
                block = False
        elif s.startswith("//"):
            lines.add(i)
        elif s.startswith("/*"):
            lines.add(i)
            block = "*/" not in s
    return lines


@dataclasses.dataclass(frozen=True)
class Measurement:
    """測った行数と、数えられていない（未追跡の）対象言語ファイル"""
    added: int
    annotated: int
    unmeasured: list[RepoPath]

    def ratio_pct(self) -> int | None:
        """追加行に占める注釈の比率（%）。追加行が無ければ無い"""
        return self.annotated * 100 // self.added if self.added else None

    def scalars(self) -> dict[str, int]:
        """規模の数値の名前と値。**名前もここが決める。** 名前を出さなかった頃は、写す側が周ごとにその場で名付け、同じ量が
        3 回改名されて周の間の推移が作れなかった（実走の申し送り）。写す側はこの名前と値をそのまま使う"""
        out = {"added_lines": self.added, "comment_lines": self.annotated}
        ratio = self.ratio_pct()
        if ratio is not None:
            out["comment_ratio_pct"] = ratio
        return out


def measure(comparison: Comparison) -> Measurement:
    """差分の追加行と、そのうちの注釈の行を数える。計測漏れと区別できない 0 は InputError"""
    unmeasured = comparison.untracked_files()
    total = annotated = 0
    for path in comparison.changed_files():
        added = comparison.added_lines(path)
        if not added:
            continue
        total += len(added)
        annotated += len(added & annotation_lines(comparison.post_image(path), path))
    if total == 0 and unmeasured:
        # ここだけが両者を区別できない状態（条件と理由は comment-ratio.sh の頭）。
        raise InputError(
            "追加行が無いが未追跡の対象言語ファイルが在り、計測漏れと区別できない"
            "（`git add -N` で載せてから測れ）: " + " ".join(unmeasured)
        )
    return Measurement(total, annotated, unmeasured)


def print_text(m: Measurement) -> None:
    """人と手順書の writer が読む形"""
    if m.added == 0:
        print(f"対象言語（{' '.join(EXTS)}）のファイルに追加行なし")
    else:
        print(f"追加行 {m.added} / 注釈 {m.annotated} ({m.ratio_pct()}%)")
    print("scalars: " + " ".join(f"{k}={v}" for k, v in m.scalars().items()))
    if m.unmeasured:
        # 数えられているので止めない。ただし黙るな——この列挙が無いと、漏れのある数字と
        # 完全な数字が同じ出力になる（ラウンド間で比べる値なので差が意味を持つ）。
        print("未計測（未追跡・差分に載っていない）: " + " ".join(m.unmeasured))


def main(base: Base, ref: Ref | None, as_json: bool) -> None:
    try:
        m = measure(Comparison(base, ref))
    except InputError as e:
        fail(e)
    if as_json:
        print(json.dumps({"scalars": m.scalars(), "unmeasured": m.unmeasured}, ensure_ascii=False))
    else:
        print_text(m)


def fail(msg: object) -> typing.NoReturn:
    """計測不成立で止まる。名前を `record_common.py` の `fail()`（review-record.py も使う）と揃えてあるのは、同じ契約の
    実装名が 2 つあると片方を読んだ者がもう片方を grep で見つけられないため。
    **`raise SystemExit("...")` は exit 1 になるので使うな**（終了の値の契約は comment-ratio.sh の頭が正本）。"""
    print(f"comment-ratio: {msg}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    base, target, as_json = Base(sys.argv[1]), Ref(sys.argv[2]) if sys.argv[2] else None, sys.argv[3] == "1"
    # **終了コードの契約を担保するのはここ 1 箇所**（`record_common.run` と同じ構造。理由は
    # comment-ratio.sh の頭の終了コードのセクション）。
    try:
        main(base, target, as_json)
    except Exception as e:
        fail(f"想定外の例外（{type(e).__name__}）: {e}")
