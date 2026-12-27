"""coldread-gate.py の部品: 前の版と比べて、書き換えた所を含むセクションと冒頭を抜き出す。字の比べだけで、
ファイルも git も見ない。抜き出しの印(【冒頭】など)と、その読み方を読み手に言う補足 DOC_FOCUS_NOTE もここに在る。"""
from __future__ import annotations

import bisect
import difflib
import os
import re
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import List, Tuple

from coldread_log import log_line
from coldread_doc_state import DOC_LOG


Range = Tuple[int, int]   # 行(か字)の範囲 [始め, 終わり)
Part = Tuple[int, int, int]   # 読ませる範囲(始め, 終わり, 種類)。種類は 0 が冒頭、1 がセクションの見出し、2 が書き換えた所
Lines = List[str]

DOC_CONTEXT = 5        # 見出しの無い文書で、変えた行の前後に添える行数(さらに段落の切れ目まで広げる)
DOC_LEAD_MAX = 30      # 何の文書かを知るために添える冒頭(題と最初の段落)の行数の上限
DOC_WHOLE_RATIO = 0.8  # 抜き出しが全体の行数のこの割合以上なら、抜き出さずに全体を読ませる
# 書き換えた所を含むセクション(またぐなら、どれか 1 つのセクション)がこの字数を超えるなら、セクションを丸ごとでなく、セクションの見出しと、書き換えた段落・箇条だけを読ませる。
# 長いセクションを丸ごと読ませていた頃は、約 1 万 4 千字のセクション(works-dispatch の SKILL.md の「頼む・納品する」)の 2〜3 か所を
# 直しただけで、ブランチのゲートが回すたびに同じセクションの書き換えていない箇条から新しい詰まりを 1〜2 件出し、6 回目でやっと通った
# (2026-10-17。読み手の haiku は回ごとに拾う所が替わる)。2000 字はこのリポジトリの文書のセクションの 9 割が収まる長さ
# (2026-10-17 の測り: 3956 個のセクションの中央値 380 字・9 割 2019 字)で、短いセクションは今までどおり丸ごと読ませる
DOC_SECTION_MAX = 2000
# 抜き出しを読ませるときに、依頼文の本文の印の手前に足す補足。観点(COLD_PROMPT)は変えず、読む範囲だけを言う。
# 省いたセクションで説明されている語まで詰まりに出すと、直していない所の前からの疑問が毎回返る形に戻るので、疑問に回させる
DOC_LEAD_LABEL = "【冒頭】"
DOC_HEAD_LABEL = "【セクションの見出し】"
DOC_PART_LABEL = "【書き換えた所】"
DOC_FOCUS_NOTE = ("補足: この本文は、長い文書のうち今回書き換えた所だけを抜き出したもの。「" + DOC_LEAD_LABEL
                  + "」の下は、何の文書かを知るために添えた文書の頭で、「" + DOC_HEAD_LABEL
                  + "」の下は、長いセクションから書き換えた段落・箇条だけを抜いたときに、どのセクションかを知るために添えた見出し。"
                  "どちらへの指摘も書かない。「" + DOC_PART_LABEL
                  + "」の下だけについて報告する。「(略)」は省いた所。省いた所で説明されているかもしれない語や参照が"
                  "分からないときは、詰まりではなく疑問にする。\n\n")


# ---- 書き換えた所の抜き出し ----
# セクションは見出しから次の見出しの手前まで(深さは見ない。いちばん内側のセクション)。見出しの書き方は拡張子で決める:
# md・mdx は ATX(# 〜 ######。コードの囲みと冒頭の frontmatter の中は見ない)、adoc は = 〜 ======、rst は下線
# (と上線)付きの行。txt と、見出しの無い文書は、変えた行の前後 DOC_CONTEXT 行を段落の切れ目まで広げる。
# DOC_SECTION_MAX 字を超えるセクションは、セクションの見出しと、変えた行を含む段落・箇条だけにする(_block)
_MD_HEAD = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_MD_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_ADOC_HEAD = re.compile(r"={1,6}[ \t]+\S")
_RST_RULE = re.compile(r"""([=\-~^"'`#*+:.])\1+[ \t]*$""")
_ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])[ \t]")   # 字下げの無い箇条の頭(字下げした箇条は、何の箇条かが分かるよう親の箇条に含める)


def _front_end(lines: Lines) -> int:
    """冒頭の frontmatter(--- で挟んだ行)の次の行。無ければ 0。"""
    if lines and lines[0].strip() == "---":
        for k in range(1, len(lines)):
            if lines[k].strip() in ("---", "..."):
                return k + 1
    return 0


def _md_heads(lines: Lines, starts: list[int], marks: set[int]) -> None:
    """Markdown の見出し(コードブロックの中を除く)を starts と marks に足す。"""
    fence = None
    for k in range(_front_end(lines), len(lines)):
        m = _MD_FENCE.match(lines[k])
        if m:
            mark = m.group(1)[0]
            fence = mark if fence is None else (None if fence == mark else fence)
        elif fence is None and _MD_HEAD.match(lines[k]):
            starts.append(k)
            marks.add(k)


def _rst_heads(lines: Lines, starts: list[int], marks: set[int]) -> None:
    """reStructuredText の見出し(題の行と下線、在れば上線)を starts と marks に足す。"""
    for k in range(len(lines) - 1):
        title, rule = lines[k], lines[k + 1]
        if (title.strip() and not _RST_RULE.match(title) and _RST_RULE.match(rule)
                and len(rule.rstrip()) >= len(title.rstrip())):
            over = k > 0 and _RST_RULE.match(lines[k - 1]) and lines[k - 1].strip()[:1] == rule.strip()[:1]
            start = k - 1 if over else k
            if not starts or starts[-1] < start:
                starts.append(start)
                marks.update((start, k, k + 1))


def _sections(lines: Lines, ext: str) -> tuple[list[int], set[int]]:
    """(セクションの始まりの行の並び, 見出しを成す行の集まり)。"""
    starts: list[int] = []
    marks: set[int] = set()
    if ext in (".md", ".mdx"):
        _md_heads(lines, starts, marks)
    elif ext in (".adoc", ".asciidoc"):
        for k, line in enumerate(lines):
            if _ADOC_HEAD.match(line):
                starts.append(k)
                marks.add(k)
    elif ext == ".rst":
        _rst_heads(lines, starts, marks)
    return starts, marks


WORD_SWAP_MAX = 12   # 語の置き換えだけの行と見る、手で選んだ語の 1 か所の字数の上限(「fast-forward」が 12 字)
# 手で選んだ語に使える字(片仮名・英数字・ハイフン・空白)。漢字と仮名を許すと「ブランチ以外」「ではなく」のように意味を足せる
WORD_SWAP_CHARS = re.compile(r"[\u30a1-\u30faー\uff66-\uff9fA-Za-z0-9\- ]+")


def _script(ch: str) -> int:
    """字の種類(漢字は 1、片仮名は 2、ほかは 0)。"""
    return 1 if "\u3400" <= ch <= "\u9fff" else 2 if "\u30a1" <= ch <= "\u30ff" else 0


def _word_span(text: str, a: int, b: int) -> Range:
    """置き換えが変えた字の範囲 [a, b) を、両端と同じ種類(漢字・片仮名)の字の続く所まで広げた範囲。字の単位の比べは前後の版に
    共通の字を残す(「旧語」→「新語」は「旧」だけが変わる)ので、語の単位にそろえる。"""
    if a < b:
        while a > 0 and _script(text[a]) and _script(text[a - 1]) == _script(text[a]):
            a -= 1
        while b < len(text) and _script(text[b - 1]) and _script(text[b]) == _script(text[b - 1]):
            b += 1
    return a, b


def _same_words(old: str, fixed: str, new: str) -> bool:
    """今の行 new が、前の行 old のうち置き換え(old を置き換えた fixed)が変えた語の所だけを、別の語にした行か。置き換えの結果と違う
    語を手で選んだ行(グラフの「節」を、置き換えの「セクション」でなく「ノード」にした)も、語の所の外を変えず、選んだ語が片仮名・英数字
    だけ(WORD_SWAP_CHARS)なら同じと見る。語を消しただけの所と、漢字・仮名を足した所は書き換えに数える。"""
    if fixed == new:
        return True
    spans = [_word_span(old, i1, i2) for tag, i1, i2, _j1, _j2
             in difflib.SequenceMatcher(None, old, fixed, autojunk=False).get_opcodes() if tag != "equal"]
    if not spans:
        return False
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        word = new[j1:j2]
        if tag != "equal" and (len(word) > WORD_SWAP_MAX or not WORD_SWAP_CHARS.fullmatch(word)
                               or not any(a <= i1 and i2 <= b for a, b in spans)):
            return False
    return True


def _changed(base_lines: Lines, lines: Lines, fixed: Lines | None = None) -> list[Range]:
    """今の版で書き換えた行の範囲 [(始め, 終わり)]。消しただけの所は、その前後の行。fixed は base_lines を語の置き換え
    (branch-check の --fixer)に通した行の並び(base_lines と同じ数)で、語の置き換えだけの行(_same_words)は書き換えに数えない。"""
    found = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base_lines, lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if fixed is None or tag != "replace":
            found.append((j1, j2))
        else:
            found += [(j1 + a, j1 + b) for a, b in _reworded(base_lines[i1:i2], fixed[i1:i2], lines[j1:j2])]
    spans = [(a, b) if b > a else (max(0, a - 1), min(len(lines), a + 1)) for a, b in found]   # 幅の無い所は、消しただけの所
    return [(a, b) for a, b in spans if b > a]


def _reworded(old: Lines, fixed: Lines, new: Lines) -> list[Range]:
    """書き換えた所(前の行 old → 今の行 new)のうち、語の置き換えだけでない行の範囲 [(始め, 終わり)](new の中の番号)。
    置き換えた前の行 fixed ともう一度比べ、行の数がそろう所は 1 行ずつ、語の置き換えだけの行かを見る。"""
    found = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, fixed, new, autojunk=False).get_opcodes():
        if tag == "replace" and a2 - a1 == b2 - b1:
            found += [(b, b + 1) for a, b in zip(range(a1, a2), range(b1, b2)) if not _same_words(old[a], fixed[a], new[b])]
        elif tag != "equal":
            found.append((b1, b2))
    return found


def _paragraph(lines: Lines, a: int, b: int) -> Range:
    """[a, b) を前後 DOC_CONTEXT 行広げ、さらに段落の切れ目(空行)まで広げる(広げるのは片側 20 行まで)。"""
    n = len(lines)
    a, b = max(0, a - DOC_CONTEXT), min(n, b + DOC_CONTEXT)
    for _ in range(20):
        if a > 0 and lines[a - 1].strip():
            a -= 1
    for _ in range(20):
        if b < n and lines[b].strip():
            b += 1
    return a, b


def _block(lines: Lines, marks: Collection[int], a: int, b: int, sa: int, sb: int) -> Range:
    """セクション [sa, sb) の中で、書き換えた行 [a, b) を含む段落・箇条の範囲。見出し・字下げの無い箇条の頭と、空行の後の
    字下げの無い行で切る(空行の後でも字下げした行は、前の箇条の続き)。コードの囲みの中では切らない。"""
    starts: list[int] = []
    fence, cut = None, True
    for k in range(sa, sb):
        line = lines[k]
        m = _MD_FENCE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence:
                fence = None
            continue
        if not line.strip():
            cut = True
            continue
        if (cut and not line[:1].isspace()) or k in marks or _ITEM.match(line):
            starts.append(k)
        cut = k in marks
        if m:
            fence = m.group(1)[0]
    i, j = bisect.bisect_right(starts, a) - 1, bisect.bisect_right(starts, b - 1)
    return starts[i] if i >= 0 else sa, starts[j] if j < len(starts) else sb


def _lead(lines: Lines, marks: Collection[int]) -> Range:
    """何の文書かを知るために添える冒頭(frontmatter の後の、題と最初の段落)。"""
    start = j = _front_end(lines)
    n = len(lines)
    while j < n and (not lines[j].strip() or j in marks):
        j += 1
    while j < n and lines[j].strip() and j not in marks:
        j += 1
    return start, min(j, start + DOC_LEAD_MAX)


def _touched_spans(lines: Lines, marks: Collection[int], starts: Sequence[int], touched: Iterable[Range]) -> list[Part]:
    """書き換えた行の範囲(touched)ごとに、読ませる範囲の列。starts はセクションの始めの行、marks は見出しの行。"""
    spans: list[Part] = []
    for a, b in touched:
        if starts:   # 範囲の頭の行が入るセクションの始めから、尻の行が入るセクションの終わりまで
            i, j = bisect.bisect_right(starts, a) - 1, bisect.bisect_right(starts, b - 1) - 1
            sa, sb = starts[i] if i >= 0 else 0, starts[j + 1] if j + 1 < len(starts) else len(lines)
            bounds = [sa] + [s for s in starts if sa < s < sb] + [sb]
            if max(len("\n".join(lines[x:y])) for x, y in zip(bounds, bounds[1:])) <= DOC_SECTION_MAX:
                spans.append((sa, sb, 2))
                continue
            # 長いセクションは、書き換えた段落・箇条と、どのセクションかを知るための見出しだけ(上の DOC_SECTION_MAX)
            spans.append((*_block(lines, marks, a, b, sa, sb), 2))
            hb = sa
            while hb < sb and hb in marks:
                hb += 1
            if hb > sa:
                spans.append((sa, hb, 1))
        else:
            spans.append((*_paragraph(lines, a, b), 2))
    return spans


def _merged(spans: Iterable[Part]) -> list[Part]:
    """重なるか接する範囲を合わせた列。合わせた範囲の種類は、書き換えた所・セクションの見出し・冒頭の順に強い物。"""
    parts: list[Part] = []
    for a, b, kind in sorted(spans):
        if parts and a <= parts[-1][1]:
            parts[-1] = (parts[-1][0], max(parts[-1][1], b), max(parts[-1][2], kind))
        else:
            parts.append((a, b, kind))
    return parts


def _render(lines: Lines, parts: Iterable[Part]) -> str:
    """合わせた範囲を、種類の見出しを付けて並べた本文。範囲の間の飛ばした行は (略: N 行) と書く。"""
    n = len(lines)
    out, pos = [], 0
    for a, b, kind in parts:
        if a > pos and any(line.strip() for line in lines[pos:a]):
            out.append("(略: %d 行)" % (a - pos))
        out.append((DOC_LEAD_LABEL, DOC_HEAD_LABEL, DOC_PART_LABEL)[kind] + "\n" + "\n".join(lines[a:b]).strip("\n"))
        pos = max(pos, b)
    if pos < n and any(line.strip() for line in lines[pos:]):
        out.append("(略: %d 行)" % (n - pos))
    return "\n\n".join(out) + "\n"


def doc_excerpt(path: str, text: str, base: str | None, fixer: Callable[[str], str] | None = None) -> str | None:
    """前の版 base から書き換えた所を含むセクション(長いセクションはセクションの見出しと書き換えた段落・箇条)と冒頭を抜き出した本文。全体を読ませるなら None、書き換えが無ければ ""。
    fixer は語の置き換え(本文を受けて置き換えた本文を返す。branch-check の --fixer)で、前の行を置き換えた結果と同じ行は書き換えに数えない。"""
    if not base:
        return None
    base = base.replace("\r\n", "\n")
    lines, base_lines = text.split("\n"), base.split("\n")
    fixed = fixer(base).split("\n") if fixer else None
    if fixed is not None and len(fixed) != len(base_lines):
        log_line(DOC_LOG, "fixer-lines\t%d → %d 行で、置き換えを当てない\t%s" % (len(base_lines), len(fixed), path))
        fixed = None
    touched = _changed(base_lines, lines, fixed)
    if not touched:
        return ""
    n = len(lines)
    starts, marks = _sections(lines, os.path.splitext(path)[1].lower())
    spans = _touched_spans(lines, marks, starts, touched)
    la, lb = _lead(lines, marks)
    if lb > la:
        spans.append((la, lb, 0))
    parts = _merged(spans)
    if sum(b - a for a, b, _ in parts) >= DOC_WHOLE_RATIO * n:
        return None
    return _render(lines, parts)
