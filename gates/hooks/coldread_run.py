"""coldread-gate.py の部品: 口の振り分け(run)。引数の 1 つ目が選んだ口の部品だけを、その口に入ってから読む——フックは Bash のコマンドのたびに
走り、要らない部品を読む時間がそのまま待ち時間になる(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

import os
import sys
from typing import Literal

import coldread_common
from hook_input import read_hook_input

USAGE = ("使い方: coldread-gate.py [docs-record | docs-check | docs-check-async | branch-check [--base <ref>] [--fixer <Python のファイル>]"
         " | read <パス> | prompt](引数なしは投稿のゲート)")
DocMode = Literal["docs-record", "docs-check", "docs-check-async", "docs-session-end"]
DOC_MODES: tuple[DocMode, ...] = ("docs-record", "docs-check", "docs-check-async", "docs-session-end")


def run(argv: list[str]) -> None:
    """引数の並び argv の口を走らせる。終わりの値を持つ口は sys.exit で終える。"""
    mode = argv[0] if argv else ""
    coldread_common.MODE = mode   # 読み役の記録が口ごとに数える(coldread_reader の run_reader)
    if not mode:
        from coldread_pretool import main
        main()
    elif mode in DOC_MODES:
        hook_main(mode)
    elif mode == "branch-check":
        from coldread_branch import branch_check
        sys.exit(branch_check(argv[1:]))
    elif mode == "read" and len(argv) == 2:
        sys.exit(read_now(argv[1]))
    elif mode == "prompt":
        from coldread_verdict import COLD_PROMPT
        # 初見で読む観点の正本はこの 1 か所(COLD_PROMPT)。手で読み手を立てるときも、これを依頼文にする。
        # バイトで出す(Windows の文字の出力は改行を \r\n に替え、正本と同じバイトにならない)
        sys.stdout.flush()
        sys.stdout.buffer.write(COLD_PROMPT.encode("utf-8"))
    else:
        sys.exit(USAGE)


def hook_main(mode: DocMode) -> None:
    """ローカルの文書の口。フックの入力は JSON の stdin。失敗しても書き手の作業を止めない(ローカルの文書は書いた後でも直せる)。"""
    from coldread_doc_state import docs_off
    if docs_off() or os.environ.get("COLDREAD_IN_READER") == "1":
        return
    try:
        hook = read_hook_input()
    except Exception as exc:
        # 書いた後の口なので止める物が無い(書き込みは済んでいる)。黙らずに、読めなかったことを出す(決まり 4)
        coldread_common._lost("フックの入力(JSON)を読めない(%s の口。この回の文書は記録・読みをしない)" % mode, exc)
        return
    if mode == "docs-record":
        from coldread_doc_record import docs_record
        docs_record(hook)
    elif mode == "docs-session-end":
        from coldread_doc_clear import docs_session_end
        docs_session_end(hook)
    elif mode == "docs-check" or mode == "docs-check-async":
        from coldread_doc_end import docs_check
        docs_check(hook, background=mode == "docs-check-async")
    else:
        coldread_common.assert_never(mode)


def read_now(path: str) -> int:
    """手で 1 本を読ませる(記録もハッシュも見ない)。指摘を出し、詰まりが在れば 1 で終わる。"""
    from coldread_log import _expiry_lines
    from coldread_findings import finding_lines
    from coldread_verdict import section
    from coldread_reader import mark_source
    from coldread_doc_read import _down_reason, doc_feedback, read_doc, skill_premise
    mark_source()
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        found = read_doc(text, premise=skill_premise(path))
    except Exception as exc:
        print("\n".join(["読めなかった: %s" % _down_reason(exc), *_expiry_lines(), *sorted(coldread_common.READER_NOTICES)]))
        return 1
    body = doc_feedback(path, found)
    print(body or "CLEAN(詰まりも補完も無い)" + ("\n" + section("残った疑問:", finding_lines(found, "question"))
                                                 if found.question else ""))
    for note in _expiry_lines():
        print(note)
    return 1 if found.stuck else 0
