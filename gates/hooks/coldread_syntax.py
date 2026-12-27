"""coldread-gate.py の部品: 探しのゲート(search-gate)に貸す、シェルの字の読みの名前。探しのゲートは引数 cr でこのモジュールを受ける。
探す語の在るコマンドのたびに読まれるので、投稿の判定・画面・読み手の起動の部品を足さない(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

from coldread_lex import Expands, heredoc_delimiter, REDIRECT_OPS, RESERVED
from coldread_subst import SUB_FILL, substitution_spans
from coldread_normalize import prepare
from coldread_shell import _OP_RE, expanded_text, head_break, Operator, ops_only, procsub_split, split_commands, tokenize
from coldread_heads import command_start, ENV_PREFIX_RE, find_left_open, shell_separator, WRAPPERS
from coldread_values import own_heredocs
from coldread_bodyenv import CD_WORDS, native_path
from coldread_bodyfiles import BodyFiles

__all__ = [
    "_OP_RE", "BodyFiles", "CD_WORDS", "command_start", "ENV_PREFIX_RE", "expanded_text", "Expands", "find_left_open",
    "head_break", "heredoc_delimiter", "native_path", "Operator", "ops_only", "own_heredocs", "prepare", "procsub_split",
    "REDIRECT_OPS", "RESERVED", "shell_separator", "split_commands", "SUB_FILL", "substitution_spans", "tokenize", "WRAPPERS",
]
