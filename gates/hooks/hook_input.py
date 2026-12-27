"""フックの入力(標準入力の JSON)の形。4 本の入口(coldread-gate・dest-gate・search-gate・wait-gate)が、読んだ JSON をここで 1 度だけ
HookInput に直し、中のコードはフィールドで読む(鍵の打ち間違いと形の違いが、使う所でなく入口で分かる)。

形の違う入力は HookInputError にする。読めないときの倒し方(止める・記録だけして通す)は口ごとに違うので、ここでは決めず、呼ぶ側が捕まえる。
フィールドの名前と意味は https://code.claude.com/docs/en/hooks に在る（イベントごとの input）。"""
from __future__ import annotations

import dataclasses
import json
import sys
from typing import Any, Dict, Mapping, NewType, Optional


SessionId = NewType("SessionId", str)   # 会話の id(全体)
ShortSid = NewType("ShortSid", str)     # 記録に書く、会話の id の先頭の 8 字(short_id)。同じ会話かを比べるのはこの字どうしでだけ
AgentId = NewType("AgentId", str)       # サブエージェントの id。親なら ""


def short_id(session: SessionId) -> ShortSid:
    """記録に書く形の会話の id。"""
    return ShortSid(session[:8])


class HookInputError(ValueError):
    """フックの入力が、決めた形をしていない。"""


def _text(raw: Mapping[str, Any], key: str) -> str:
    """識別子の字。無い・null・空は ""。"""
    return str(raw.get(key) or "")


def _object(raw: Mapping[str, Any], key: str) -> Dict[str, Any]:
    """JSON の object のフィールド。無ければ空。"""
    got = raw.get(key, {})
    if not isinstance(got, dict):
        raise HookInputError("%s が object でない" % key)
    return got


@dataclasses.dataclass(frozen=True)
class HookInput:
    """フック 1 回の入力。口ごとに在るフィールドが違い、無い物は "" か空。"""

    session_id: SessionId = SessionId("")
    agent_id: AgentId = AgentId("")   # サブエージェントの中のフックにだけ付く
    cwd: str = ""
    event: str = ""            # hook_event_name
    reason: str = ""           # SessionEnd の終わった訳
    tool_name: str = ""
    tool_use_id: str = ""
    tool_input: Mapping[str, Any] = dataclasses.field(default_factory=dict)   # 形はツールごと(MCP のツールは決まらない)
    original_file: Optional[str] = None   # 書くツールの答え(tool_response)の、書く前の中身
    created: bool = False                 # 書くツールの答えが、新しく作ったと言う(type が create)

    @classmethod
    def of(cls, raw: object) -> HookInput:
        """JSON を読んだ値から。object でないか、tool_input が object でなければ HookInputError。"""
        if not isinstance(raw, dict):
            raise HookInputError("object でない")
        response = raw.get("tool_response")   # ツールごとに形が違い、object とは限らない
        response = response if isinstance(response, dict) else {}
        original = response.get("originalFile")
        return cls(
            session_id=SessionId(_text(raw, "session_id")), agent_id=AgentId(_text(raw, "agent_id")), cwd=_text(raw, "cwd"),
            event=_text(raw, "hook_event_name"), reason=_text(raw, "reason"), tool_name=_text(raw, "tool_name"),
            tool_use_id=_text(raw, "tool_use_id"), tool_input=_object(raw, "tool_input"),
            original_file=original if isinstance(original, str) else None, created=response.get("type") == "create")

    def command(self) -> str:
        """Bash のツールのコマンド。無ければ ""、文字列でなければ HookInputError。"""
        got = self.tool_input.get("command", "")
        if not isinstance(got, str):
            raise HookInputError("tool_input.command が文字列でない")
        return got

    def text(self, key: str) -> str:
        """ツールの入力 key の文字列。無い・null・空は ""、文字列でなければ HookInputError。"""
        got = self.tool_input.get(key) or ""
        if not isinstance(got, str):
            raise HookInputError("tool_input.%s が文字列でない" % key)
        return got

    def texts(self, *keys: str) -> list[str]:
        """ツールの入力 keys の値のうち、空でない文字列の並び。"""
        return [v for v in (self.tool_input.get(k) for k in keys) if isinstance(v, str) and v]


def read_hook_input() -> HookInput:
    """標準入力の JSON から。JSON でなければ json の例外、形が違えば HookInputError(どちらも ValueError)。"""
    return HookInput.of(json.load(sys.stdin))
