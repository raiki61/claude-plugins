"""ダッシュボード（--board）の「答える」の受け口: ページから来た要求の本文を確かめ、--settle を別の処理で打って、ページに返す答えを作る。
要求を受ける HTTP の道と鍵の照合は boardhttp、答えを届けて問いを閉じる流れは boardsettle が持つ。決めた事は docs/board.md の
「持ち主の問いにボードから答える」。

--settle を別の処理で打つのは、止める条件を CLI と同じ 1 か所に置き、--board の糸の中で print を拾い合わないため。期限は足さない（CLI の
--settle を手で打つのと同じに、終わるまで待つ）。会話の id（chat.SESSION_ENV）は渡さない: --board を会話の中から立てても、ページから来た
答えの打ち手はその会話ではない。
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import typing

from ports import chat

if typing.TYPE_CHECKING:
    from boardtypes import SettleOut
    from apitypes import ApiAnswer
    from collections.abc import Callable, Mapping

SENDER = "board"   # 打ち手の名前（閉じた印の行の from と、届けた答えの送り手に残る）
QUESTION_RE = re.compile(r"(?:\d{8}-\d{6}-)?[0-9a-f]{6}(?:#\d+)?\Z")   # 問いの番号（<結果報告の番号>#<n>）
DISPATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch.py")


def _refused(qid: str, why: object, answer: object) -> str | None:
    """要求の形の誤りの訳か None。"""
    if not QUESTION_RE.match(qid):
        return "問いの番号は <結果報告かタスクの番号>#<n> の形"
    if not all(x is None or isinstance(x, str) for x in (why, answer)):
        return "why と answer は字"
    if why is not None and answer is not None:
        return "why と answer はどちらか 1 つ（答えは閉じた訳にも書く）"
    return "answer が空" if isinstance(answer, str) and not answer.strip() else None


@dataclasses.dataclass(frozen=True)
class Settler:
    """--settle を cwd（--board を立てた場所）で打つ口。env は渡す環境、runner は起動の口。"""

    cwd: str
    env: Mapping[str, str]
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run

    def answer(self, qid: str, body: Mapping[str, object]) -> tuple[int, ApiAnswer]:
        """問い qid を閉じる。本文の answer（持ち主の答え）は、問いを載せた結果報告を受けた会話へ届けてから閉じ（--settle --answer）、why は
        閉じるだけで訳に残す。返すのは (状態の番号, 答え): もう閉じた問いは 200 に already: true（届けない）、断られれば 422。"""
        why, answer = body.get("why"), body.get("answer")
        bad = _refused(qid, why, answer)
        if bad:
            return 400, {"reason": "bad_request", "said": bad}
        # 値は「--名前=値」の 1 つの要素で渡す（- で始まる字を、argparse がオプションと読まない）
        told = ["--answer", f"--text={answer}"] if answer else [f"--text={why}"] if why else []
        rc, said, out = self._settle([qid, f"--from-name={SENDER}", *told])
        if rc:
            return (422 if rc == 2 else 500), {"reason": "refused", "said": said}
        return 200, {"question": qid, "already": out.get("already", False), "closed": out.get("closed", 0),
                     "answer_to": out.get("answer_to"), "answer_status": out.get("answer_status")}

    def _settle(self, args: list[str]) -> tuple[int, str, SettleOut]:
        """--settle を打つ。(終了の値, 出した字, --result に書かれた値。書かれなければ空)。"""
        env = {k: v for k, v in self.env.items() if k != chat.SESSION_ENV}
        with tempfile.TemporaryDirectory() as tmp:
            result = pathlib.Path(tmp, "result.json")
            p = self.runner([sys.executable, DISPATCH, "--settle", *args, "--result", str(result)], cwd=self.cwd, env=env,
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
            try:
                out: SettleOut = json.loads(result.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out = {}
        return p.returncode, (p.stdout + p.stderr).strip(), out
