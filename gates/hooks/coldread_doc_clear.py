"""coldread-gate.py の部品: /clear で終わった会話の帳面。SessionEnd の口(docs-session-end)が書き、終わりの読みの知らせ(coldread_docs)が見る。"""
from __future__ import annotations

import os
import time

from coldread_doc_state import DOC_DIR, _ledger, _note
from coldread_doc_rows import Cleared
from hook_input import HookInput, SessionId


# 裏の読みの間に /clear が打たれると、読み終えた知らせは /clear の後の空の会話を呼び起こす(公式の hooks の文書の asyncRewake は
# 窓の会話を呼び起こす)。受けた会話は書いたときの意図を持たないのに、自分が書いた物かが分からず、意図と照合できない推測の扱いに迷う
# (2026-10-17 10:35 ごろに my_notes の本社で、前の会話が書いた 2 本の指摘を受けた会話が、意図を確かめずにサブエージェントへ任せた)。
# /clear で終わる会話は SessionEnd のフック(reason が clear)で覚え、その会話の分の知らせには、前の会話の id と、意図を
# 確かめられない推測の扱いを書く
DOC_CLEARED = os.path.join(DOC_DIR, "cleared")   # /clear で終わった会話の帳面


def docs_session_end(hook: HookInput) -> None:
    """SessionEnd: /clear で終わった会話の id を覚える。"""
    if hook.reason == "clear" and hook.session_id:
        _note(DOC_CLEARED, [Cleared(hook.session_id, time.time())])


def _cleared(session: SessionId) -> bool:
    """この会話が /clear で終わっているか。"""
    return any(row.session == session for row in _ledger(DOC_CLEARED, Cleared.of))
