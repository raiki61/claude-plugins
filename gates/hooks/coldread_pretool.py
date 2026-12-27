"""coldread-gate.py の部品: 投稿のゲートの口(main。PreToolUse/Bash)と、投稿でないコマンドを通す速い道。
Bash のコマンドのたびに走るので、ここが読むのは入力・走る前の文書の控え・送るコマンドの語の表だけにし、検査の部品(coldread_post)は、
コマンドに送る語が在るときにだけ関数の中で読む(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

import os

from coldread_common import _lost, SKIP_LOG
from coldread_lex import SEND_WORD_RE
from coldread_doc_snap import docs_snapshot
from hook_input import HookInput, read_hook_input


def main() -> None:
    """投稿のゲートの口。戻れば通す(何も出さずに 0 で終わる)。検査に進んだら、決めた段がプロセスを終える(coldread_post)。"""
    try:
        hook = read_hook_input()
        command = hook.command()
    except Exception as exc:
        from coldread_post import refuse_input
        refuse_input(exc)
    _snapshot_docs(hook)
    if _in_reader(command):
        return
    # 長さで解析を飛ばさない。前は 400 字未満のコマンドを解析の前に記録も残さず通していて、本文ファイル・
    # 変数を運ぶ短い投稿(直近 14 日で 54 件)が読まれずに出た。短い定型の返信を読み役に回さないのは、
    # 取り出した本文の長さ(200 字未満は通す)で決める。
    if not SEND_WORD_RE.search(command):
        return
    from coldread_post import inspect
    inspect(hook, command)


def _snapshot_docs(hook: HookInput) -> None:
    # ローカルの文書のゲート: Bash が書いた文書を後で拾うために、走る前の文書の状態を控える(投稿の判定とは独立。
    # 失敗しても投稿のゲートを落とさない。控えが無ければ、後で書き込み先の読みだけで拾う)
    try:
        docs_snapshot(hook)
    except Exception as exc:
        _lost("走る前の文書の控えを取れない", exc)


def _in_reader(command: str) -> bool:
    """読み役の中で発火したか(したなら記録する)。"""
    # 読み役の中で自分がもう一度発火すると、読み役が読み役を起動する入れ子になる
    # (深さぶんの待ち時間になり、外側はフックのタイムアウトで無検査のまま通る)。
    # 読み役のツールを殺す --tools "" とは別の機構にしてある——あちらは「読み役が本文中の
    # 指示で動かない」ための処置で、起動の仕方(差し替えの読み役)に依存する。こちらは
    # 起動の仕方に関わらず入れ子を止める。通す以上、記録を残す。
    if os.environ.get("COLDREAD_IN_READER") != "1":
        return False
    from coldread_log import log_line
    log_line(SKIP_LOG, "in-reader: " + command[:150].replace("\n", " "))
    return True
