"""coldread-gate.py の部品: 宛先のゲート(dest-gate)に貸す、gh の呼び出しの読みの名前。宛先のゲートはこのモジュールを cr の名前で引く。
読み手の起動と文書の部品は足さない(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

from coldread_lex import LONG_TEXT_FLAGS
from coldread_normalize import prepare
from coldread_shell import split_commands, tokenize
from coldread_heads import command_start, FED_MARK, FED_WORD, GH_WORD_RE, rejoined
from coldread_ghargs import AGENT_TASK_CREATE, agent_task_parts, api_endpoint_path, api_is_gist, api_is_graphql, before_ddash, global_flag_width, LONG_FLAG_NOT_BODY, SHORT_TEXT_FLAGS, subcommand
from coldread_classify import DISPATCH_SUB
from coldread_ghview import RepoInfo
from coldread_screen import CREATE_VALUE_FLAGS, flag_value, NEW_ITEM_SUBS, Screen
from coldread_body import analyze
from coldread_log import log_line

__all__ = [
    "AGENT_TASK_CREATE", "agent_task_parts", "analyze", "api_endpoint_path", "api_is_gist", "api_is_graphql", "before_ddash",
    "command_start", "CREATE_VALUE_FLAGS", "DISPATCH_SUB", "FED_MARK", "FED_WORD", "flag_value", "GH_WORD_RE",
    "global_flag_width", "log_line", "LONG_FLAG_NOT_BODY", "LONG_TEXT_FLAGS", "NEW_ITEM_SUBS", "prepare", "rejoined", "RepoInfo",
    "Screen", "SHORT_TEXT_FLAGS", "split_commands", "subcommand", "tokenize",
]
