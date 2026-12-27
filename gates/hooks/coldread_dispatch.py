"""coldread-gate.py の部品: works-dispatch の結果報告(--deliver)の読み。送る要約のうち持ち主に向けた問いだけを取り出し
(owner_view)、送った本文を覚える鍵を作る(sent_digests)。シェルの字は読まない(それは coldread_shell)。"""
from __future__ import annotations

import hashlib
import typing

from coldread_lib import read_toml


DISPATCH_FRONT = "+++"   # works-dispatch の頭書きの 1 行目と閉じの行(works-dispatch/dispatch/nodes/deliver.py の FRONT)
# 未解決の質問の担当者のうち、受け手に別の字で見せる値(deliver.py の OWNER_KEYS)
DISPATCH_OWNERS = {"owner:choose": "持ち主（価値で選ぶ）", "owner:confirm": "持ち主（確認してからやる）"}


def sent_digests(body: str) -> list[str]:
    """送った本文を覚える鍵(_remember)。docs-check は改行を LF にそろえて読むので、そろえた中身も覚える。"""
    return sorted({hashlib.sha256(b.encode("utf-8")).hexdigest()
                   for b in (body, body.replace("\r\n", "\n").replace("\r", "\n"))})


class _Question(typing.NamedTuple):
    """頭書きの未解決の質問([[open]] の表)1 件。"""
    question: str
    holder: str


def _open_questions(front: str) -> list[_Question] | None:
    """頭書き front(TOML)の未解決の質問。読めない・知らないフィールドを持つ・open が並びでないなら []。TOML を読めない Python では None。"""
    try:
        data = read_toml(front)
    except ValueError:
        return []
    if data is None:
        return None
    questions = data.get("open")
    if set(data) - {"open"} or not isinstance(questions, list):
        return []
    return [_Question(" ".join(str(q.get("question") or "").split()), str(q.get("holder") or "").strip())
            for q in questions if isinstance(q, dict)]


def owner_view(body: str) -> str:
    """結果報告(--deliver)のうち、持ち主(人)に向けた問い → 読み手に渡す字。無ければ ""(読まずに通す)。

    works-dispatch のタスク(--ask)・足し(--note)・結果報告(--deliver)を受け取るのは AI の会話で、分からなければ聞き返せる。
    そこで読み手は走らせない(持ち主 2026-10-20「外部投稿ゲートも全部に出てるので、絞った方がいいかもな」、タスク d8829b)。
    文脈ゼロで読んでいた頃は、依頼元が自分で書いた語まで詰まりに出し、同じ日の --deliver は通した 253 回に対し止めた 832 回、
    1 本の結果報告が 5 回止まって部署が持ち主に手で送ってほしいと書いて止まった(タスク c64abc)。人が読むのは、頭書き(1 行目と
    閉じの行が +++ の TOML)の未解決の質問(open)のうち、担当者(holder)が持ち主の物だけで、持ち主は会話の文脈を持たずに読むので、
    それを文脈ゼロで読ませる。字は works-dispatch の deliver.py の render_open・holder_text に合わせる。頭書きが無い・読めない・
    知らないフィールドを持つときは "" を返す(持ち主への問いを書く所が無い。読めない頭書きは送るツールが送らずに返す)。
    tomllib の無い Python(3.10 以前)では、頭書きに持ち主の担当者が在れば頭書きをそのまま読ませる(厳しい側)。
    """
    lines = body.lstrip("\ufeff").splitlines(keepends=True)
    if not lines or lines[0].strip() != DISPATCH_FRONT:
        return ""
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == DISPATCH_FRONT), None)
    if end is None:
        return ""
    front = "".join(lines[1:end])
    questions = _open_questions(front)
    if questions is None:
        return front if any(k in front for k in DISPATCH_OWNERS) else ""
    items = ["- %s 担当者: %s" % (q.question, DISPATCH_OWNERS[q.holder]) for q in questions if q.holder in DISPATCH_OWNERS]
    return "## 持ち主への問い\n" + "\n".join(items) + "\n" if items else ""
