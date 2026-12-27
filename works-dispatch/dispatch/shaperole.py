"""会社の形から、その会社の今の役を引く: 宛先の役の前の名前を今の名前に読み替える口（current_role）と、部署の役の中身（shape_role）と、
役のゲートの鍵（gate_keys）。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import typing

import gitx
import roleload
from nodes import role, tree

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from companytypes import Company, Role
    from gittypes import Git


def current_role(settings: str | None, g: Git = gitx) -> Callable[[Company, str], str]:
    """find_target に渡す (会社, 役の名前) → 今の役の名前（その会社の形の former_names）。会社ごとに 1 度だけ読む。"""
    shapes = {}

    def current(company: Company, name: str) -> str:
        if company["root"] not in shapes:
            info = tree.read_info(company["root"], settings, g)
            shapes[company["root"]] = roleload.load(info["path"], info["text"])
        return role.current(shapes[company["root"]], name)
    return current


def shape_role(root: str | None, settings: str | None, name: str, g: Git = gitx) -> tuple[Role | None, list[str]]:
    """会社の形（--task と同じ読み方。root が None なら無い）からその役の項目と、会社の形の注記（読み方の注記と形の誤り）。"""
    info = tree.read_info(root, settings, g) if root else tree.blank()
    shape = roleload.load(info["path"], info["text"])
    return shape["roles"].get(role.current(shape, name)), info["notes"] + shape["problems"]


def gate_keys(the_role: Role | None, what: str) -> str | None:
    """役の項目に知らない鍵か外した鍵（roleload.load の odd）が有れば、その役の --deliver・--ask を止める訳。無ければ None。
    その役の結果報告とタスクのゲート（deliver_check・holders・ask_check・ask_holders）の鍵を書き間違えたか、鍵が版で消えたかもしれず、
    黙って通すと検査を緩めるため（Kubernetes のフィールドの検査の Strict に当たる。ゲートを持たない表は注記だけ）。"""
    if not the_role or not (odd := the_role["odd"]):
        return None
    return (f"役「{the_role['name']}」の会社の形に、この版の読まない鍵 {'・'.join(odd)} があるので{what}（ゲートの鍵の書き間違いか、"
            f"版で消えた鍵なら、検査をせずに通してしまうため）。会社の形の役の鍵を直してメインブランチに入れるか、works-dispatch の版を"
            f"会社の形に合わせてから打ち直す")
