"""立てた部署に最初に送る文（Brief）。受け持つのは、タスクのファイルの読ませ方と、報告の返し方（結果報告のコマンド・SendMessage・--say・画面に書いて止まる）の
どれを部署に言うか。部署を立てる段の並び（deptstart.py）は持たない。deptstart.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import dataclasses
import shlex
import typing
from collections.abc import Callable

import installed

if typing.TYPE_CHECKING:
    from depttypes import TalkRef


def contact(caller: TalkRef, account: str, run: str = installed.RUN) -> str:
    """サブエージェントの最初の文の後ろに書き足す、連絡の道の 1 文。呼んだ会話と同じアカウントで、その名前が分かれば SendMessage。
    アカウントが違うと SendMessage が届かない（2026-10-16 に持ち主のローカルで、別のアカウントの会話どうしで両方向とも
    「No agent named … is reachable」になり、各会話の一覧にも同じアカウントの会話しか出なかった）ので、タスク番号を通す --say で
    呼んだ会話へ送らせる（前は画面に書いて止まらせ、呼んだ側が herdr でこの画面に打ち込んで読んでいた。タスク番号 23101c）。呼んだ会話の
    名前が分からなければ --say の宛先も決められないので、画面に書いて止まらせる。"""
    if caller["name"] and caller["account"] == account:
        return f"報告は区切りごとに SendMessage で「{caller['name']}」へ送る（呼んだ会話と同じアカウントなので届く）。"
    if caller["name"]:
        return (f"報告は区切りごとに {run} --say {shlex.quote(caller['name'])} --text <報告> で「{caller['name']}」へ送る"
                "（呼んだ会話とはアカウントが違い、SendMessage が届かない。--say が宛先を見つけられずに止めたら、画面に短く書いて止まる）。")
    why = "呼んだ会話が分からず" if not caller["account"] else "呼んだ会話の名前が分からず"
    return f"報告は区切りごとにこの画面に短く書いて止まる（{why}、SendMessage と --say の宛先を決められない）。"


@dataclasses.dataclass(frozen=True)
class Brief:
    """部署に最初に送る文の材料。path はタスクのファイル。None（PR の部署。prdept.open_pr）なら最初の文を付けずに起動し、/catchup は開く回が窓に
    打つ。tail は連絡の道の文の代わりを、起動する会話のアカウントの dispatch.py を起動する字から組む関数（--ask は結果報告のコマンドでの返し方。
    deliver.tail に要る項目を結んだ物）。None なら連絡の道の文（contact）。"""
    path: str | None = None
    tail: Callable[[str], str] | None = None

    def text(self, caller: TalkRef, account: str, run: str = installed.RUN) -> str | None:
        """送る文（1 行。path が None なら None）。caller は呼んだ会話、account は起動するアカウント。コマンドの字（run）は、立てる側でなく
        起動するアカウントの置き場で組む（立てる側の置き場のパスを、別のアカウントの部署に渡さない。タスク 0e4a5d）。
        「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。タスクの文がそれを打ち消さないように）。"""
        if self.path is None:
            return None
        return f"作業のタスクです。{self.path} を読んで進めてください。" + (self.tail(run) if self.tail else contact(caller, account, run))

    def route(self, caller: TalkRef, account: str) -> str:
        """連絡の道を人に見せる語（結末の行と --dry-run の出力）。"""
        if self.tail:
            return "結果報告のコマンドで依頼元の窓へ"
        if not caller["name"]:
            return "区切りで画面に書いて止まる"
        return f"SendMessage で「{caller['name']}」へ" if caller["account"] == account else f"--say で「{caller['name']}」へ"
