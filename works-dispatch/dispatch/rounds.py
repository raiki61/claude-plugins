"""入口の 1 回（Round）: 打った引数・設定・会社・外への口。会社を 1 つ決めてから回す入口（--task と、PR と issue を開く回）の、どの段も同じ 4 つを
見るので 1 つに持つ。会社（repo）と設定（cfg）の決め方は持たない（repocmds.py・shapes._department_repo）。"""

from __future__ import annotations

import argparse
import dataclasses
import typing

import config
from nodes import provision

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from porttypes import Session
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Round:
    """入口の 1 回で変わらない物。a は打った引数（argparse の Namespace）、cfg は dispatch の設定、repo は回す会社、ports は外への口の束。"""
    a: argparse.Namespace
    cfg: config.Config
    repo: config.Repo
    ports: Ports

    def typed(self, **given: object) -> Round:
        """打った引数の一部を given に替えた、同じ会社の 1 回（中から別の入口を打つときに渡す）。"""
        return dataclasses.replace(self, a=argparse.Namespace(**{**vars(self.a), **given}))

    def talks(self) -> list[Session]:
        """全アカウントの開いている会話の並び。読めなければ chat.Error。"""
        return [s for acc in self.cfg.accounts for s in self.ports.list_sessions(acc.config_dir)]

    def mark(self, path: str, marks: Mapping[str, str | None]) -> None:
        """部署の場所 path の属性に marks を書く（値が None の物は消す。provision.mark）。"""
        provision.mark(path, self.repo.source, marks, self.ports.git)
