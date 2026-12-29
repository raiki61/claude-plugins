"""ダッシュボードの「答える」の口がページに返す答えの形。作るのは boardanswer.py と boardhttp.py。

実行時は普通の dict で、ここは型だけを持つ。ボードのページの JS が読む答えの型 templates/board/api-answer.d.ts は、ApiAnswer から
scripts/js-types.sh が作る（直し方と、型の部品を TYPE_CHECKING の下に置かない訳は taskcore/pagetypes の頭と同じ）。
"""

from __future__ import annotations

import typing

from taskcore.wordtypes import ToldStatus


class ApiAnswer(typing.TypedDict, total=False):
    """問いを閉じる口の答え。reason は通らなかった訳の種類、said はその文。"""

    reason: str
    said: str | None
    question: str
    already: bool
    closed: int
    answer_to: str | None
    answer_status: ToldStatus | None
