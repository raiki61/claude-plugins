"""頭書きの無い古いタスクと結果報告を読む部品（題の拾い方と、古い要約の未解決の質問の担当者）。ログに今ある物のためで、新しく受けた物には
使わない。頭書きの読みは deliver_front.py。ノードや流れは読まない共有の部品。
"""

from __future__ import annotations

import pathlib
import re
import typing

import deliver_front
from taskcore.ids import AskId
from taskcore.questions import OWNER_KEYS, SEVERITY_DEFAULT

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from taskcore.viewtypes import HolderRow

# ---- 頭書きの無い古いタスクと結果報告を読む（ログに今ある物のため。新しく受けたタスクと結果報告には使わない）----

# タスクの本文の頭によく置く決まり文句（題にしない）
BOILERPLATE = ("前提が違う", "段取りからの添え書き", "---")
# 誰からの何かだけを言う頭の文（「社長室からの頼みです（穴の直し）」「知らせです（返事は要りません）」「段取りから社長室へ」など。題にしない）
COVER_RE = re.compile(r"^(?:\S{0,12}?(?:タスク|頼み|差し戻し|返し|問い|知らせ)です(?:[（(].*[)）])?|[^\x00-\x7f\s]{1,8}から[^\x00-\x7f\s]{1,8}へ)$")
# タスクの書き方の項目名を行の頭に置いた形（「困っていること: …」「タスク: …」。項目名は外して題にする）
LABEL_RE = re.compile(r"^(?:困りごと|困っていること|タスク|頼み|目的|制約)(?:[（(][^）)]*[)）])?\s*[:：]\s*")
# 題の頭の箇条の印（ITEM_RE と同じ印。ただし - * + は後ろに空白があるときだけ、番号は後ろに数字が続かないときだけ。「--todo の…」の - や
# 「0.66.2 の…」の 0. を印に取らない）
TITLE_ITEM_RE = re.compile(r"^(?:[-*+]\s+|(?:[・•]|\d+[.)．）](?!\d)|[(（]\d+[)）]|[①-⑳])\s*)")
# 持ち主の言葉の「」の閉じのすぐ後ろに来てよい字（無いか、次の言葉の「・括弧の補足・読点・句点。「「困りごと」が題になる」のように
# ほかの字が続けば「」は言葉の一部なので外さない）
QUOTE_END = ("", "「", "（", "(", "、", "。", ",")
# 持ち主の言葉のセクション（「## 持ち主の言葉」）か、見出しにしない書き方の行（「持ち主の言葉（そのまま）:」。同じ行に言葉が続くこともある）
OWNER_WORDS_HEAD = re.compile(r"^(?:#+\s*持ち主の言葉.*|持ち主の言葉(?:[（(][^）)]*[)）])?\s*[:：]\s*(.*))$")


def sentences(line: str) -> list[str]:
    """行を文に分ける（括弧〔（）「」『』〕の外の「。」で切り、「。」は外す。空の文は捨てる）。"""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        if ch in "（「『(":
            depth += 1
        elif ch in "）」』)" and depth:
            depth -= 1
        elif ch == "。" and not depth:
            out.append(line[start:i])
            start = i + 1
    out.append(line[start:])
    return [x.strip() for x in out if x.strip()]


def _read(path: str | None) -> str | None:
    """本文のファイルの字。パスが無いか読めなければ None。"""
    try:
        return pathlib.Path(path).read_text(encoding="utf-8") if path is not None else None
    except (OSError, UnicodeDecodeError, TypeError):
        return None


def _lines(path: str | None) -> list[str] | None:
    text = _read(path)
    return None if text is None else [x.strip() for x in text.splitlines()]


def ask_title(path: str | None, width: int = 60) -> str | None:
    """タスクの本文のファイルの題。頭書きが在れば、その title。無ければ、回した側の添え書き（「…が回した:」と区切りの ---）の後の、
    見出し（# の行）・決まり文句の行と、誰からの何かだけを言う文を飛ばした、最初の文（文の頭の項目名「困っていること:」などは外す）。
    見出しは「困りごと」「タスク」のように中身を言わないので題にしない（飛ばした後に何も残らなければ、最初の行の頭の # を外す）。
    読めなければ None。"""
    read = _read(path)
    if read is None:
        return None
    data, text, _ = deliver_front.front(read)
    title = data.get("title")
    if isinstance(title, str) and title.strip():
        return deliver_front.cut(title.strip(), width)
    lines = [x.strip() for x in text.splitlines()]
    if "---" in lines and any("回した" in x for x in lines[:lines.index("---")]):
        lines = lines[lines.index("---") + 1:]
    lines = [x for x in lines if x and not x.startswith(BOILERPLATE)]
    said = (y for line in lines if not line.startswith("#") for x in sentences(TITLE_ITEM_RE.sub("", line, count=1))
            if not COVER_RE.match(x) for y in [LABEL_RE.sub("", x, count=1)] if y)
    head = next(said, None) or next((x.lstrip("# ") for x in lines), None)
    return None if head is None else deliver_front.cut(head, width)


def task_title(path: str | None, width: int = 60) -> str | None:
    """タスクの木（--todo）と --html に出す題（頭書きの title が無い古いタスクのため。新しいタスクはログの行の title を使う）。本文に持ち主の
    言葉（「## 持ち主の言葉」のセクションか「持ち主の言葉（そのまま）:」の行）が在れば、その最初の言葉（箇条の印を外す。頭が「で、閉じの
    後ろに文が続かなければ、その「」の中）。無ければ ask_title。窓口が回すタスクの頭の行は「持ち主のタスクです（社長室から）。」のような
    定型で、題にならないため。読めなければ None。"""
    lines = _lines(path)
    if lines is None:
        return None
    at = next(((i, m) for i, x in enumerate(lines) if (m := OWNER_WORDS_HEAD.match(x))), None)
    head = None
    if at is not None:
        i, m = at
        head = (m.group(1) or "").strip() or next((x for x in lines[i + 1:] if x and not x.startswith("#")), None)
    if not head:
        return ask_title(path, width)
    return deliver_front.cut(_quoted_words(TITLE_ITEM_RE.sub("", head, count=1).strip()), width)


def _quoted_words(head: str) -> str:
    """題にする字。head が「で始まり、閉じの後ろに文が続かなければその「」の中、閉じが無ければ頭の「を外した字。ほかは head のまま。"""
    if not head.startswith("「"):
        return head
    depth = 0
    for i, ch in enumerate(head):
        depth += {"「": 1, "」": -1}.get(ch, 0)
        if not depth:
            return head[1:i] if head[i + 1:i + 2] in QUOTE_END else head
    return head[1:]   # 閉じの無い「


# 古い要約の担当者の札（前の名前「持ち手」も読む）
HOLDER_WORDS = ("担当者", "持ち手")
HOLDER_RE = re.compile(rf"(?:{'|'.join(HOLDER_WORDS)})[:：]\s*([^。、\n]+)")
# 箇条の頭（- * ・ • + と、1. 1) 1． 1） (1) ① の番号）。字下げした子の項目は親に続ける
ITEM_RE = re.compile(r"^\s{0,1}(?:[-*・•+]|\d+[.)．）]|[(（]\d+[)）]|[①-⑳])\s*")
NONE_RE = re.compile(r"(?:特に)?(?:無し|なし|無い|ない|ありません)(?:です|でした)?(?:$|[。．.、，,（()）「」『』【】：:；;！!→—/\s])")
# 問いの印を探す前に消す URL（\S+ だと URL のすぐ後ろの全角の「？」まで消える）
ASCII_URL = re.compile(r"https?://[\x21-\x7e]+")


def open_items(text: str | None) -> list[str]:
    """古い要約の未解決の質問を 1 件ずつに割る。箇条書きが無ければ全体で 1 件。箇条でない段落は、箇条を導く札（「次の 2 件：」など）だけを
    件に数えず、ほかは 1 件に数える。"""
    blocks: list[str | list[str]] = []   # 箇条の 1 件は字、段落は行の並び
    gap = True
    for line in (text or "").splitlines():
        if not line.strip():
            gap = True
            continue
        if ITEM_RE.match(line):
            blocks.append(line.strip())
        elif blocks and not (gap and (isinstance(blocks[-1], list) or not line[:1].isspace())):
            last = blocks[-1]
            if isinstance(last, list):
                last.append(line.strip())
            else:
                blocks[-1] = f"{last} {line.strip()}"
        else:
            blocks.append([line.strip()])
        gap = False
    if not any(isinstance(b, str) for b in blocks):
        return [" ".join(" ".join(b) for b in blocks)] if blocks else []
    return [b if isinstance(b, str) else " ".join(b) for i, b in enumerate(blocks)
            if isinstance(b, str) or not (_intro(b) and i + 1 < len(blocks) and isinstance(blocks[i + 1], str))]


def _intro(lines: Sequence[str]) -> bool:
    """箇条でない段落（行の並び）が、箇条を導くだけの札か（最後の行が「：」で終わり、ほかの行が文の終わりで終わらない）。"""
    return lines[-1].endswith((":", "：")) and not any(x.endswith(("。", "？", "?")) for x in lines[:-1])


def _none(text: str) -> bool:
    """古い要約で、疑問が無いと書いた物か（「なし」「無い。<理由>」など。問いの印の在る物は数えない）。"""
    body = ITEM_RE.sub("", text.strip(), count=1).strip()
    return bool(NONE_RE.match(body)) and not any(w in body for w in HOLDER_WORDS) and not any(q in ASCII_URL.sub("", body) for q in "？?")


def open_holders(text: str | None) -> list[HolderRow]:
    """古い要約の未解決の質問（text）の 1 件ごとの担当者の並び（holders_of と同じ形。render_open が書いた元の問いの札は of に戻す）。holders のフィールドの無い古い結果報告の行を
    --todo が読むときだけ使う。担当者の無い件と「無し」は数えない。"""
    text = (text or "").strip()
    out: list[HolderRow] = []
    for item in open_items(text) if text else []:
        found = HOLDER_RE.search(item)
        if found and not _none(item):
            holder = found.group(1).strip()
            got = deliver_front.ASK_ID_RE.search(holder)
            level = deliver_front.SEVERITY_TAIL_RE.search(item[:found.start()])   # 持ち主の問いの行の重大度の札（render_open）。無ければ P2
            of = deliver_front.OF_TAIL_RE.search(item[:found.start()])   # 上へ写して返した問いの元の問いの札（render_open）。holders_of の of に戻す
            row: HolderRow = {"holder": holder, "ask": AskId(got.group(0)) if got else None}
            if of:
                row["of"] = of.group(1)
            if holder in OWNER_KEYS.values():
                row["severity"] = level.group(1) if level else SEVERITY_DEFAULT
            out.append(row)
    return out

