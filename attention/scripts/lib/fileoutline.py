"""新しいファイルの材料。先頭のコメントか docstring（作者の自己紹介）と、骨組み（step 名・def・上位の key）。

全行が新しいファイルは変更の枠が何も伝えないので、枠の代わりにこれを出す（/catchup の地図・/what-am-i-doing・
/catchup の commit の新規）。行は 1 文字も変えずに返し、要約はしない。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

import filelang  # 同じ lib/ にある。呼び手が lib/ を sys.path に足してから読む


HEAD_LINES = 8       # 新規ファイルの先頭コメント / docstring を出す行数
OUTLINE_CAP = 40     # 骨組みの行数の上限（1 ファイルあたり）


def file_head(path: str, lines: Sequence[str], cap: int = HEAD_LINES) -> tuple[list[str], bool]:
    """先頭のコメントか docstring。作者の自己紹介にあたる部分だけ取る。
    返すのは (行, 切れたか)。切れたことは出力に書く——黙って切ると、途中で終わった文が
    作者の言葉として写される（実測）。"""
    i = 1 if lines and lines[0].startswith("#!") else 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if path.endswith(".py"):
        return _py_head(lines, i, cap)
    # コメント塊は name:（workflow）や shebang の後ろに置かれることが多い。先頭 6 行以内に
    # 現れる最初の塊を取り、コードで止める
    while i < len(lines) and i < 6 and not lines[i].startswith(("#", "//")):
        i += 1
    out: list[str] = []
    for ln in lines[i:]:
        if not ln.startswith(("#", "//")):
            break
        out.append(ln)
    return out[:cap], len(out) > cap


def _py_head(lines: Sequence[str], i: int, cap: int) -> tuple[list[str], bool]:
    """Python の先頭。coding 行や著作権のコメントが docstring の前にあることがあるので、# 塊を先に取り、
    その直後に docstring があれば続けて取る。"""
    out: list[str] = []
    j = i
    while j < len(lines) and lines[j].startswith("#"):
        out.append(lines[j])
        j += 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    m = re.match(r"\s*[rRuUbB]{0,2}(\"\"\"|''')", lines[j]) if j < len(lines) else None
    if m and not _take_docstring(lines, j, m.group(1), out, cap):
        return out[:cap], True
    return out[:cap], len(out) > cap


def _take_docstring(lines: Sequence[str], j: int, q: str, out: list[str], cap: int) -> bool:
    """j 行目から始まる docstring（引用符 q）を out に足す。閉じるところまで取れたか（cap で切れたら偽）を返す。"""
    out.append(lines[j])
    closed = lines[j].count(q) >= 2
    k = j + 1
    while not closed and k < len(lines) and len(out) < cap:
        out.append(lines[k])
        closed = q in lines[k]
        k += 1
    return closed


OUTLINE_PATTERNS = {
    "yml": r"^(?:[A-Za-z_][\w.-]*:|  [A-Za-z_][\w.-]*:\s*$|\s+- (?:name|id|uses): |\s+uses: )",
    "py": r"^(?:(?:async )?def |class |    (?:async )?def )",
    "sh": r"^(?:function [\w-]+|[\w-]+\s*\(\)\s*\{?\s*$)",
    "bats": r"^@test ",
    "hcl": r'^(?:target|group|variable|function) "',
    "tf": r'^(?:resource|module|variable|output|data) "',
    "ts": r"^(?:export |function |class |const \w+ = )",
    "go": r"^(?:func |type )",
    "adoc": r"^=+ ",
    "md": r"^#+ ",
}
OUTLINE_PATTERNS["yaml"] = OUTLINE_PATTERNS["yml"]
OUTLINE_PATTERNS["bash"] = OUTLINE_PATTERNS["sh"]
OUTLINE_PATTERNS["js"] = OUTLINE_PATTERNS["ts"]


def outline(path: str, lines: Iterable[str]) -> list[str]:
    """骨組みの行。種類ごとに「読む人が構造として見る行」だけ拾う。知らない種類は空。"""
    base = path.rsplit("/", 1)[-1]
    pat = OUTLINE_PATTERNS.get(filelang.ext_of(path))
    if pat is None and base.lower().startswith("dockerfile"):
        pat = r"^(?:FROM|ENTRYPOINT|CMD|EXPOSE)\b"
    if pat is None:
        return []
    return [ln for ln in lines if re.match(pat, ln)]


def head_and_outline(path: str, lines: Sequence[str], more: str = "") -> list[tuple[str, str]]:
    """新規 file の材料——先頭コメント / docstring（作者の自己紹介）と骨組み。全行が新しいので枠は何も
    伝えない。返すのは join_frames と同じ (prefix, text) の列（"| " は貼る行、"" は機械の説明）。more は
    先頭が切れたときに添える、続きを読む場所。飛び先は先頭行（新規は 1 行目から読む）。"""
    out = [("", f"ジャンプ先 {path}:1")]
    head, cut = file_head(path, lines)
    out.extend(("| ", ln) for ln in head)
    if not head:
        out.append(("", "（先頭にコメントも docstring もない）"))
    elif cut:
        out.append(("", f"（先頭は {HEAD_LINES} 行で切った{more}）"))
    ol = outline(path, lines)
    if ol:
        out.append(("", "骨組み:"))
        out.extend(("| ", ln) for ln in ol[:OUTLINE_CAP])
        if len(ol) > OUTLINE_CAP:
            out.append(("", f"（骨組みは他に {len(ol) - OUTLINE_CAP} 行）"))
    return out
