"""coldread-gate.py の部品: 書いた役の終わりの口(docs-check)。待つ口と裏の口のどちらが読むかを決め、読む物も書く注記も
無ければここで終える。Stop のフックはターンの終わりごとに 2 つ走り、ほとんどは読む物が無いので、読ませて知らせる部品(coldread_docs)は、
要るときだけ関数の中で読む(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

import os

from coldread_common import READER_NOTICES
from coldread_log import _expiry_lines
from coldread_doc_state import _pending, _role, _who
from coldread_doc_snap import _drop_snaps
from coldread_doc_queue import _forget_left, _waiting
from hook_input import HookInput


# ---- ターンの終わりを塞がない ----
# 親の Stop で読み終えるまで待たせていた頃は、ターンの終わりごとに持ち主と部署が読み役 1 回ぶん(xhigh で数十秒〜210 秒)
# 待った(持ち主 2026-10-16「coldreadがながいな」)。対話の会話では、Stop のフックを asyncRewake(公式の hooks の文書
# 「runs in the background and wakes Claude on exit code 2. The hook's stderr … is shown to Claude as a system reminder」)
# で裏で走らせ、ターンは待たずに終える。指摘が在れば終了コード 2 と標準エラーで会話を呼び起こして返す。2026-10-16 に
# claude 2.1.301 で実測: Stop の asyncRewake のフックが 8 秒後に 2 で終わると、終えたターンの後に会話が起きて標準エラーの
# 文に答えた。
# 画面の無い会話(claude -p)では、裏のフックは終わりに切られる(同じ文書「kills any async hook still running at
# teardown」)ので、今までどおり待って読む。見分けは Claude Code がフックに渡す環境の CLAUDE_CODE_ENTRYPOINT(実測:
# 対話と agent view の会話は cli、-p は sdk-cli)。無いか sdk で始まるときは待って読む側に倒す(読み落とすより待つ)。
# hooks.json の Stop には同じ読みを 2 つの口(待つ docs-check と裏の docs-check-async)で置き、この見分けでどちらか
# 片方だけが読む。サブエージェントの終わり(SubagentStop)は、指摘をその役に返して直させるので待って読む


def rewakes() -> bool:
    """この会話の親の Stop を裏で読むか(対話の会話)。"""
    entry = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    return bool(entry) and not entry.startswith("sdk")


def docs_check(hook: HookInput, background: bool = False) -> None:
    """Stop・SubagentStop: 終わろうとしている役が書いた文書を 1 本 1 回だけ読ませ、指摘が在れば止めずに返して直させる。

    サブエージェント(agent_id が有る)には指摘の全文を返す。親には全文をファイルに書き、短い知らせだけを返す。
    background は Stop の裏の口(asyncRewake)。知らせは標準エラーに書いて 2 で終わり、終えたターンの後に会話を呼び起こす。
    """
    session, agent = _who(hook)
    _drop_snaps(_role(session, agent))
    if not agent and background != rewakes():
        return   # 親の Stop はもう片方の口が読む
    if agent and background:
        return
    read = None
    if _waiting(_pending(session, agent)):
        from coldread_docs import read_docs
        read = read_docs(hook, background)
    if not agent:
        _forget_left()
    if not (read and read.tells()) and not READER_NOTICES and not _expiry_lines():   # 期限の注記は今日の 1 度きりなので落とさない
        return
    from coldread_docs import DocsRead, tell
    tell(hook, read or DocsRead(), background)
