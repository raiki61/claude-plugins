"""タスクの自分の状態の決まり: どの行がタスクを閉じるか（closing）、本物の結果報告の行か（is_report）、開いているか（is_open）。
--todo（ledger.build）・待ち受けとフック（closed_ids・open_asks）・コマンドの止める確かめ（askflow.py）が、この 1 か所を読む。
前は同じ条件が 3〜6 か所に写されて少しずつ違った（設計 docs/specs/2026-12-06-task-core-design.md の 1）。"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.viewtypes import LogRow
    from taskcore.wordtypes import Closing, RowKind, TaskState

FINAL: typing.Final[tuple[TaskState, ...]] = ("done", "dropped")
ENDED: typing.Final[tuple[TaskState, ...]] = FINAL + ("failed",)   # 自分の状態が開いていない物（failed は最初に出したときに断られたタスク。打った会話がその場で知って打ち直す。タスク 2816d3。出し直しで断られても failed にしない。設計の 5）


def is_open(state: TaskState | None) -> bool:
    """自分の状態が開いているか（順番待ち・進行中・回答待ちと、まだ決まらない None）。"""
    return state not in ENDED


def is_report(row: LogRow) -> bool:
    """本物の結果報告の行か: 種類 deliver で、知らせ（to が字）でなく、タスク番号（ask）を持ち、届かなかった物（status failed）でも、
    回した先の答えを返す --for の返しでもない物。"""
    return (row.get("kind") == "deliver" and not isinstance(row.get("to"), str) and bool(row.get("ask"))
            and row.get("status") != "failed" and not row.get("for"))


_ENDS: dict[RowKind, Closing] = {"forwarded": "forwarded", "withdrawn": "dropped"}   # 行の id のタスクを閉じる種類 → 閉じた後の状態


def closing(row: LogRow) -> tuple[AskId, Closing] | None:
    """行がタスクを閉じるなら (タスク番号, 閉じた後の状態)、閉じないなら None。閉じるのは、本物の結果報告（done）・依頼元の待ち受けへの
    結果報告の知らせ（to が字の deliver。id がタスク番号。done）・回した（forwarded。回した印。射影の最後に done へ直す）・中止した（withdrawn。dropped）。
    引き継ぎで写し直した行（copied）は、元の行で数えるので閉じない。"""
    if row.get("copied"):
        return None
    kind, i, ask = row.get("kind"), row.get("id"), row.get("ask")
    if kind == "deliver" and isinstance(row.get("to"), str):
        return (i, "done") if i else None
    if ask and is_report(row):
        return (ask, "done")
    end = _ENDS.get(kind) if kind else None
    return (i, end) if i and end else None
