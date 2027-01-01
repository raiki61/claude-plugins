"""Claude Code のフックの入出力の形: フックが標準入力に渡す JSON のフィールドの名前と、会話に字を足す・ツールを止める答えの JSON
（https://code.claude.com/docs/en/hooks ）。フックの形を知るのはこのファイルだけ。claudex.py が名前を出し直す。
"""

from __future__ import annotations

import json
import sys
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from porttypes import Payload


HookEvent = typing.Literal["SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop",
                           "StopFailure", "SubagentStop", "Notification"]   # このプラグインが見るフックの出来事
StartSource = typing.Literal["startup", "resume", "clear", "compact"]   # 会話の始まり方（SessionStart の source）
# フックの入力の、会話の始まり・人の文の出来事の名前（hook_event_name）
START: typing.Final = "SessionStart"
PROMPT: typing.Final = "UserPromptSubmit"
# フックが会話に足す文（additionalContext）の上限の字数と、超えたときに会話に入る頭の字数（https://code.claude.com/docs/en/hooks
# 「capped at 10,000 characters」「a preview of up to the first 2,000 characters」。上限を上げる設定は無い）
CONTEXT_LIMIT, CONTEXT_PREVIEW = 10000, 2000
PID_ENV = "CLAUDE_PID"   # フックと Bash のツールの子に渡る、その会話の処理（Claude Code）の番号（v2.1.214 から。https://code.claude.com/docs/en/env-vars ）


def event(payload: Payload) -> HookEvent | None:
    """フックの出来事の名前（START・PROMPT・Stop など）。"""
    return payload.get("hook_event_name")


def in_subagent(payload: Payload) -> bool:
    """フックがサブエージェントの中で動いたか（agent_id が在る）。サブエージェントが compact すると、その中で SessionStart の compact が
    会話の id と場所を本体と同じにして動く（2026-10-24、my_notes のタスク 5ccb69 の部署の記録で、サブエージェントの compact の 1〜2 秒後に
    待ち受けが立ち直っていた）。"""
    return bool(payload.get("agent_id"))


PRE_TOOL = "PreToolUse"   # ツールを使う前のフック（部署が PR を人に渡す gh のコマンドの前に確かめる prcheck_hook.py）


def tool_command(payload: Payload) -> str:
    """ツールを使う前のフックの入力のうち、Bash のツールが打つコマンドの字（無ければ空）。"""
    got = payload.get("tool_input")
    return (got.get("command") or "") if isinstance(got, dict) else ""


def pre_tool_hook(verdict: Callable[[Payload], str | None], what: str, stdin: typing.IO[str]) -> int:
    """使う前のフックの芯: stdin の JSON を verdict（止める訳か None）に渡し、訳を答えに出す。誤りは会話を止めず stderr に出す。"""
    try:
        got = json.loads(stdin.read() or "{}")
        payload: Payload = {}
        if isinstance(got, dict):
            payload = typing.cast("Payload", got)
        why = verdict(payload)
        if why:
            print(denied(PRE_TOOL, why))
    except Exception as e:  # フックの誤りで会話を止めない
        print(f"works-dispatch: {what}が誤りで止まった（{e}）。このコマンドは止めていない", file=sys.stderr)
    return 0


def denied(event_name: str, text: str) -> str:
    """ツールを使わせないフックの答え（標準出力に 1 行で出す JSON。text は会話に見せる訳。
    https://code.claude.com/docs/en/hooks の PreToolUse の permissionDecision）。"""
    return json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "permissionDecision": "deny",
                                              "permissionDecisionReason": text}}, ensure_ascii=False)


def added_context(event_name: str, text: str) -> str:
    """会話に text を足すフックの答え（標準出力に 1 行で出す JSON）。"""
    return json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": text}}, ensure_ascii=False)
