"""人の代わりに台本が --ask を打つ口。片づかなかったツールの仕事（calls.py）・受け持ちの起動（starts.py）・担当者の部署が立っていない
リマインダー（reminds.py）が、同じ道（askflow.ask）でタスクにする。流れから呼ばれる部品。
"""

from __future__ import annotations

import argparse
import dataclasses
import typing

import askflow

if typing.TYPE_CHECKING:
    from asktypes import StartDept
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class AutoAsk:
    """台本が --ask を打つときに要る物。args は台本を走らせたコマンドの引数（設定の置き場などを継ぐ）、ports は外への口、task は部署を立てる道
    （deptstart._task）。askflow.ask がいつも 3 つとも要るので一緒に持つ。"""
    args: argparse.Namespace
    ports: Ports
    task: StartDept

    def send(self, cwd: str, to: str, **fields: object) -> tuple[int, argparse.Namespace]:
        """場所 cwd から宛先 to に頼む。(askflow.ask の終了の値, 渡した引数)。fields は --ask の引数。走らせたコマンドの引数のうち、頼む中身を
        決める物（text・brief・task・branch・role・persistent）は継がずに空から始める。"""
        ns = argparse.Namespace(**{**vars(self.args), "ask": to, "text": None, "brief": None, "task": None, "branch": None, "role": None,
                                   "persistent": False, **fields})
        return askflow.ask(ns, self.ports, cwd, self.task), ns
