"""変更の枠を描く。今のコードの姿に、変わった所だけをコメント行の帯で囲んだ行の列にする（下のコメントに作りの理由）。

git は呼ばない。diff の本文（changemap.frame_diff か gh pr diff）を受け取り、path ごとの枠・飛び先・上限の断りを返す。
/catchup の地図と指摘のスレッド・/what-am-i-doing の変更の中身が共用する。枠の数値（帯の幅・畳む行数・上限）の正本は
attention/docs/catchup-spec.md のセクション 7 で、ここの定数と同じ値を持つ。"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Iterable, Sequence

import filelang  # 同じ lib/ にある。呼び手が lib/ を sys.path に足してから読む
from kit import eawidth, gitdiff


# 読む人が判断に使うのは diff ではなく「今のコードの中で、どこが変わったか」。unified diff は patch の
# 形式で、@@ の行は人に意味がなく、行頭の +/- は構文の色を消す（端末の highlight は diff か言語かの
# どちらか）。そこで今の姿（言語の色が付く）をそのまま出し、変わった所だけをコメント行の帯で囲む——
# IntelliJ の gutter（構文色は残し、変更は脇の帯で示す）の端末版。
#   実線の枠 ┏ … ┗ ＝ ここが変わった（追加・変更・削除）。中で行頭が `#│`（コメント記号＋│）の薄い行は
#   前、色の行は今。前の行の印は専用にする——コメント記号だけだと、今足したコメント行（コメントアウト・
#   設計コメント）と同じ字面になり、読み方が 2 つになる（実測）
#   点線 ┅ ＝ 行がない（長い関数で変わっていない区間を畳んだ。前の行が多すぎて省いた）
# 帯はその言語のコメント記法で入れるので、枠は有効なコードのまま。帯の幅は東アジア幅で揃える
# （揃わないと罫線でなく雑音に見える——実測）。近い変更（間 3 行以内）は 1 つの枠にまとめ、挟まった
# 変わっていない行の数を帯に書く（1 行ごとに枠 2 行を払うと枠の山になる——実測）。行番号・変更の断片は
# 入れない（実測: 要らない、ごちゃつく）。
# 単位は関数まるごと（git diff -W）。削るのは関数の数で、行ではない——関数の途中を省くと読む人は
# そこで判断を止める（実測）。長い関数だけ、変わっていない区間を点線で畳む。散文・設定（md・json 等）は
# 関数がなく -W だと文脈が file 全体に広がるので、そこだけ行数の文脈（PROSE_CONTEXT）で取る——枠は出す（file の種類で
# 地図の中身を出し分けない。出し分けると md が主のリポジトリでは木しか出ず、飛び先も消える。実測）。
FRAME_WIDTH = 78   # 帯の全幅（字下げ込み。東アジア幅で数える）
FRAME_GAP = 3      # 変わっていない行がこの数以内で隣り合う変更は 1 つの枠
FRAME_WHOLE = 200  # hunk（-W なら関数まるごと）がこの行数以内なら畳まず全部出す（前後は長めに。仕様の原則 4）
FOLD_KEEP = 30     # 畳むとき、変更の前後に残す行数
PROSE_CONTEXT = 10  # 散文・設定（関数の境目がない file）の文脈の行数。-W が使えないので行数で広げる
OLD_CAP = 15       # 枠の中に残す前の行の上限。超えたら先頭 3 行と行数
FRAME_FILE_CAP = 300  # 1 file の枠の行数の目安。超えたら関数の切れ目で止めて、残りは --frame で
FRAME_TOTAL_CAP = 800  # 変更の中身の合計の目安。超えた file は名前だけ（大きい変更で報告が材料に埋もれない）
FRAME_NOTE = ("今の姿に機械が帯を入れた。実線の枠 ┏…┗ が変わった所で、中の行頭が `#│`（コメント記号＋│）の"
              "行は前・色の行は今。間 3 行以内の変更は 1 枠で、挟まった変わっていない行の数は帯に書いてある。"
              "点線 ┅ は畳んだ区間。`| ` の後ろをそのまま、見出しの（言語名 X）を付けたコードブロックに貼る")


def band(marks: tuple[str, str], indent: str, glyph: str, label: str, fill: str) -> str:
    """帯 1 本。全幅 FRAME_WIDTH に東アジア幅で揃える。字下げの tab は空白 4 つに（帯は機械の行なので
    変えてよい。tab のままだと端末で 7 桁はみ出す）。"""
    pre, suf = marks
    head = indent.expandtabs(4) + pre + " " + glyph + fill * 2 + (f" {label} " if label else "")
    return head + fill * max(FRAME_WIDTH - eawidth.width(head) - eawidth.width(suf), 2) + suf


def old_line(marks: tuple[str, str], text: str) -> str:
    """前の行を `#│ ` の印で薄く見せる。先頭の空白を印の長さまで置き換えて、今の行と桁を揃える
    （字下げが印より浅い行は最大 1 桁ずれる）。"""
    pre, suf = marks
    lead = pre + "│ "
    strip = min(len(lead), len(text) - len(text.lstrip(" ")))
    return lead + text[strip:] + suf


def _indent_of(text: str) -> str:
    return text[:len(text) - len(text.lstrip())]


def common_indent(texts: Iterable[str]) -> str:
    """空でない行に共通の字下げ（先頭の空白の共通接頭辞）。枠に写す前に落とす分——深い入れ子の関数は字下げだけで
    1 行 60 桁の予算を食い、当の行が `…` で切れる（実測: 28 桁の字下げの行 `"thread_id": str(run.thread_id),` が
    61 桁で、AI が 60 桁に切ると確かめたい `id),` が落ちた）。落とした桁数は呼び手が見出しに書く。"""
    indents = [_indent_of(t) for t in texts if t.strip()]
    return os.path.commonprefix(indents) if indents else ""


def dedent(texts: Iterable[str], prefix: str) -> list[str]:
    """共通の字下げ prefix を落とす。prefix で始まらない行（空行）はそのまま。"""
    return [t[len(prefix):] if prefix and t.startswith(prefix) else t for t in texts]


# 複数行の文字列リテラル（SQL・テンプレート）の中身は枠の行数を食うが、読む人が判断に使わない（実測: 候補 repository
# の save() 70 行のうち 45 行が INSERT の列名の 2 度書き）。代入や引数の後ろで始まるもの（`query = """`・`(f"""`）
# だけ畳み、行頭（字下げの直後）から始まるもの（docstring・裸の文字列）は作者の言葉なので畳まない
LITERAL_FOLD_MIN = 8    # 中の行数（両端を除く）がこれを超えたら畳む
LITERAL_KEEP_HEAD = 3   # 畳むとき、中の先頭に残す行数
LITERAL_KEEP_TAIL = 1   # 畳むとき、中の末尾に残す行数
LITERAL_DELIMS_BY_EXT: dict[tuple[str, ...], set[str]] = {
    ('"""', "'''"): {"py", "pyi"},
    ('"""',): {"kt", "kts", "scala", "java", "groovy"},
    ("`",): {"ts", "tsx", "js", "jsx", "mjs", "go"},
}


def literal_delims(path: str) -> tuple[str, ...]:
    ext = filelang.ext_of(path)
    return next((d for d, exts in LITERAL_DELIMS_BY_EXT.items() if ext in exts), ())


def literal_ranges(texts: Sequence[str], path: str) -> list[tuple[int, int]]:
    """畳める文字列リテラルの位置 [(開く行の index, 閉じる行の index)]。中（両端を除く）が LITERAL_FOLD_MIN 行を
    超えるものだけ。開く行で区切り記号が奇数回出れば開き（同じ行で閉じるものは対象外）。行頭から始まるものは
    docstring とみて記録しないが、閉じる行を次の開きと読まないよう、中に居ることは追う。"""
    delims = literal_delims(path)
    out: list[tuple[int, int]] = []
    start = 0
    delim: str | None = None  # いま中に居るリテラルの区切り記号
    for i, t in enumerate(texts):
        if delim is None:
            start, delim = i, next((d for d in delims if t.count(d) % 2 == 1), None)
        elif delim in t:
            if i - start - 1 > LITERAL_FOLD_MIN and not texts[start].lstrip().startswith(delim):
                out.append((start, i))
            delim = None
    return out


def _fold_ranges(texts: Sequence[str], path: str, ranges: Iterable[tuple[int, int]]) -> list[tuple[int | None, str]]:
    """ranges の中を畳んで [(元の index か None, 行)]。None は点線（畳んだ印。帯と同じ形で、文字列の中と行数を書く）。"""
    marks = filelang.comment_marks(path)
    rows: list[tuple[int | None, str]] = []
    pos = 0
    for o, c in ranges:
        keep_to = o + 1 + LITERAL_KEEP_HEAD
        rows.extend((k, texts[k]) for k in range(pos, keep_to))
        rows.append((None, band(marks, _indent_of(texts[o + 1]), "┅",
                                f"文字列の中 {c - keep_to - LITERAL_KEEP_TAIL} 行省略", "┅")))
        pos = c - LITERAL_KEEP_TAIL
    rows.extend((k, texts[k]) for k in range(pos, len(texts)))
    return rows


def fold_literals(texts: Sequence[str], path: str) -> list[tuple[int | None, str]]:
    """行の列の、畳める文字列リテラルの中を畳む。戻りは [(元の index か None, 行)]——呼び手が行番号を付け直せる。"""
    return _fold_ranges(texts, path, literal_ranges(texts, path))


def fold_literal_items(items: list[tuple[str, str]], path: str) -> list[tuple[str, str]]:
    """frame_hunk の items [(印, 行)] で、変わっていない行だけの文字列リテラルの中を畳む。変更を含むリテラルは
    畳まない（変わった行を隠す）。点線は印 " "（変わっていない行）として後段に流す。"""
    texts = [t for _, t in items]
    ranges = [(o, c) for o, c in literal_ranges(texts, path) if all(m == " " for m, _ in items[o + 1:c])]
    if not ranges:
        return items
    return [(items[k][0], t) if k is not None else (" ", t) for k, t in _fold_ranges(texts, path, ranges)]


def _fold(run: list[str], marks: tuple[str, str], fold: bool) -> list[str]:
    """変わっていない行の列。畳むなら前後 FOLD_KEEP 行を残して点線。"""
    if not fold or len(run) <= FOLD_KEEP * 2 + 1:
        return list(run)
    dropped = len(run) - FOLD_KEEP * 2
    return [*run[:FOLD_KEEP], band(marks, _indent_of(run[FOLD_KEEP]), "┅", f"{dropped} 行省略", "┅"),
            *run[-FOLD_KEEP:]]


def _segment(items: list[tuple[str, str]], marks: tuple[str, str]) -> list[str]:
    """変わった区間 1 つを枠にする。中は、前の行（コメント）→ 今の行。間の変わっていない行はそのまま。"""
    kinds = {m for m, _ in items if m != " "}
    label = "追加" if kinds == {"+"} else "削除" if kinds == {"-"} else "変更"
    same = sum(1 for m, _ in items if m == " ")
    if same:
        label += f"（変わっていない {same} 行を挟む）"  # 近い変更を 1 枠にまとめた印。枠の中の行数と照合できる
    # 帯の字下げは区間の中で一番浅い行に合わせる（深い行に合わせると、浅い行を囲む帯が中に食い込む）
    indent = min((_indent_of(t) for _, t in items if t.strip()), key=len, default="")
    out = [band(marks, indent, "┏", label, "━")]
    olds: list[str] = []

    def flush() -> None:
        if len(olds) > OLD_CAP:
            out.extend(old_line(marks, t) for t in olds[:3])
            out.append(band(marks, indent, "┅", f"前の行 {len(olds) - 3} 行省略", "┅"))
        else:
            out.extend(old_line(marks, t) for t in olds)
        olds.clear()

    for m, t in items:
        if m == "-":
            olds.append(t)
        else:
            flush()
            out.append(t)
    flush()
    out.append(band(marks, indent, "┗", "", "━"))
    return out


def frame_hunk(path: str, lines: Iterable[str]) -> list[str]:
    """1 つの hunk（-W で取れば関数まるごと）を「今の姿＋帯」にする。lines は '+'/'-'/' ' で始まる行
    （@@ の行は無視）。返すのは貼れる行の列。今の行は 1 文字も変えない。"""
    marks = filelang.comment_marks(path)
    # 空行は文脈（diff は空の文脈行を " " で出すが、"" で来ても変更に数えない）
    items = [((ln[:1] or " "), ln[1:]) for ln in lines if (ln[:1] or " ") in "+- "]
    items = fold_literal_items(items, path)
    changed = [i for i, (m, _) in enumerate(items) if m != " "]
    if not changed:
        return [t for _, t in items]
    segs, start, prev = [], changed[0], changed[0]
    for i in changed[1:]:
        if i - prev - 1 > FRAME_GAP:
            segs.append((start, prev))
            start = i
        prev = i
    segs.append((start, prev))
    fold = len(items) > FRAME_WHOLE
    out: list[str] = []
    pos = 0
    for s, e in segs:
        out.extend(_fold([t for _, t in items[pos:s]], marks, fold))
        out.extend(_segment(items[s:e + 1], marks))
        pos = e + 1
    out.extend(_fold([t for _, t in items[pos:]], marks, fold))
    return out


@dataclasses.dataclass(frozen=True)
class Framed:
    """1 file の枠。blocks・gaps・starts の意味は framed_diff の説明。"""

    new: bool                 # 全行が + の file
    blocks: list[list[str]]   # hunk ごとの枠の行
    gaps: list[int]           # hunk の間の行数
    starts: list[int | None]  # hunk の新側の開始行。None は飛び先を置かない


def framed_diff(text: str) -> dict[str, Framed]:
    """git diff（frame_diff 推奨）の全文を、path → Framed（new: 新規か, blocks: hunk ごとの枠の行,
    gaps: hunk の間の行数, starts: hunk の新側の開始行。None は飛び先を置かない）にする。全行が
    + の file（新規）は帯を入れず 1 枠で、starts は [1]——印は何も伝えないが、開く場所は要る。飛び先が
    ないのは file ごと削除（新側が 0 行）だけ——head にその file がもうないので開けない。blocks と
    starts は同じ hunk から同時に足すので長さが揃う。

    starts は AI が箇所の見出し（path:行）と枠の上の注釈に写す飛び先。-W なら関数の先頭、文脈 3 行の
    diff（gh pr diff）なら変更の 3 行前で、def の行とは限らない——それでも端末で開けば変更はすぐ下にある。"""
    files, _ = gitdiff.split_diff(text)
    return {path: _framed_file(path, lines) for path, lines in files.items() if any((ln[:1] or " ") in "+- " for ln in lines)}


def _framed_file(path: str, lines: list[str]) -> Framed:
    """1 file の hunk の行（@@ の行を含む）から、framed_diff の値の 1 つを作る。"""
    body = [ln for ln in lines if (ln[:1] or " ") in "+- "]
    if all(ln.startswith("+") for ln in body):
        return Framed(new=True, blocks=[[ln[1:] for ln in body]], gaps=[], starts=[1])
    hunks = gitdiff.split_hunks(lines)
    return Framed(new=False,
                  blocks=[frame_hunk(path, rows) for _, _, rows in hunks if rows],
                  gaps=[max(start - (prev + n), 0) for (prev, n, _), (start, _, _) in zip(hunks, hunks[1:])],
                  # 新側が 0 行（file ごと削除）なら開く行がない——飛び先は置かない
                  starts=[start if n else None for start, n, rows in hunks if rows])


def cap_note(frame_cmd: str = "--frame") -> str:
    """1 file の上限の断り。frame_cmd は続きを出す呼び手のコマンド（呼び手ごとに違う）。"""
    return f"。1 file {FRAME_FILE_CAP} 行を超えたら関数の切れ目で止めて、続きは {frame_cmd} path で"


FRAME_CAP_NOTE = cap_note()


# 飛び先の断り。/catchup の地図と /what-am-i-doing の変更の中身が、見出しの括弧に同じ文で入れる
JUMP_NOTE = ("各コードブロックの前の『ジャンプ先 path:行』は head（ローカル）の行番号。AI は箇所の見出しとコードブロックの上の注釈に写す。"
             "path の前後は半角スペースで離す（端末のクリックが隣の文字を巻き込む）")


def frame_lines(path: str, info: Framed, cap: int | None = FRAME_FILE_CAP, indent: str = "    ",
                frame_cmd: str = "--frame") -> list[str]:
    """join_frames の列を、出力に貼る形（字下げ＋prefix＋行）にした文字列の列。"""
    return [indent + prefix + ln for prefix, ln in join_frames(path, info, cap, frame_cmd)]


def join_frames(path: str, info: Framed, cap: int | None = FRAME_FILE_CAP,
                frame_cmd: str = "--frame") -> list[tuple[str, str]]:
    """1 file の枠を、hunk の間に点線を挟んで 1 列にする。cap を超えるなら関数の切れ目で止め、残りを
    申告する（関数の途中では切らない）。返すのは (prefix, text) の列。"| " は貼る行、"" は機械の説明。

    各枠の前に「飛び先 path:行」を機械の説明として 1 行置く（枠の行には触らない）。行は framed_diff の
    starts＝hunk の新側の開始行で、AI が箇所の見出しと枠の上の注釈に写す。head に行がない枠（file ごと
    削除）にだけ置かない。"""
    marks = filelang.comment_marks(path)
    out: list[tuple[str, str]] = []
    total = 0
    for i, block in enumerate(info.blocks):
        # 先頭の枠も上限に掛ける——掛けないと、file 全体が 1 つの hunk になる書き換え（散文でよく起きる）が
        # 上限ゼロで全部出る（実測: 1000 行の枠が 300 行の上限を素通りした）
        if cap and total + len(block) > cap:
            rest = info.blocks[i:]
            out.append(("", f"（残り {len(rest)} コードブロック {sum(len(b) for b in rest)} 行は"
                            f" {frame_cmd} {path} で全部出る）"))
            break
        if i:
            gap = info.gaps[i - 1] if i - 1 < len(info.gaps) else 0
            out.append(("| ", band(marks, "", "┅", f"{gap} 行省略" if gap else "別の関数", "┅")))
        if info.starts[i] is not None:
            out.append(("", f"ジャンプ先 {path}:{info.starts[i]}"))
        out.extend(("| ", ln) for ln in block)
        total += len(block)
    return out
