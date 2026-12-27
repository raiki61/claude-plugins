"""coldread-gate.py の部品: 書いた役の終わりの口(docs-check)。待つ口と裏の口のどちらが読むかを決め、読む物も知らせる物も
無ければここで終える。Stop のフックはターンの終わりごとに 2 つ走り、ほとんどは読む物が無いので、読ませて知らせる部品(coldread_docs)は、
要るときだけ関数の中で読む(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

import os
import time
from collections.abc import Iterable

from coldread_common import READER_NOTICES
from coldread_log import _expiry_lines
from coldread_doc_state import DOC_DIR, _forget, _ledger, _note, _pending, _role, _who
from coldread_doc_rows import LeftTold
from coldread_doc_snap import _drop_snaps
from coldread_doc_queue import _claim_parts, DOC_READING, _waiting
from hook_input import HookInput


# これより古い待ちの一覧・読みかけは、書いた役が終わったまま読まれずに残った物(サブエージェントが切られた・会話を閉じた)。
# 1 度だけ親の会話の終わりに知らせる(2026-10-18 に、ある会話の待ちの一覧に 38 本が読まれずに残っていた)
DOC_LEFT_AGE = 24 * 3600
DOC_LEFT_TOLD = os.path.join(DOC_DIR, "left-told")   # 知らせた残り物の帳面


def _left_old(entries: Iterable[os.DirEntry[str]], now: float) -> list[tuple[float, str]]:
    """フォルダの項目 entries のうち、DOC_LEFT_AGE より古い待ちの一覧・読みかけの (更新時刻, パス) の列。"""
    old = []
    for e in entries:
        if e.name.endswith(".pending") or e.name.endswith(DOC_READING):
            try:
                mtime = e.stat().st_mtime
            except OSError:  # noqa: S112
                continue   # 見ている間に消えた(ほかの口が読み終えた): 残った物に数えない
            if now - mtime > DOC_LEFT_AGE:
                old.append((mtime, e.path))
    return old


def _forget_left(new: Iterable[tuple[float, str]]) -> None:
    """知らせる残り物 new((更新時刻, パス) の列)のうち読みかけの物が、読む前に覚えた中身を忘れる。"""
    for _, p in new:   # 切られた読みかけが読む前に覚えた中身は、読まれていないので忘れる(書き直さなくても、ほかの口がまた読める)
        if p.endswith(DOC_READING):
            try:
                with open(p, encoding="utf-8") as f:
                    _forget(_claim_parts(f.read().splitlines())[1])
            except OSError:  # noqa: S112
                continue   # 消えたか読めない: 忘れる中身が分からない(覚えは残る)


def _left_behind() -> str:
    """書いた役が終わったまま読まれずに残った待ちの一覧・読みかけのうち、まだ知らせていない物の知らせの文。無ければ ""。"""
    try:
        entries = list(os.scandir(DOC_DIR))
    except OSError:
        return ""
    now = time.time()
    old = _left_old(entries, now)
    if not old:
        return ""
    told = {(row.path, row.mtime) for row in _ledger(DOC_LEFT_TOLD, LeftTold.of)}
    new = sorted((m, p) for m, p in old if (p, m) not in told)
    if not new:
        return ""
    from coldread_doc_read import read_cmd   # 知らせる物が在るときだけ読む(読み手の起動の部品を連れて来る)
    _note(DOC_LEFT_TOLD, [LeftTold(p, m, now) for m, p in new])
    _forget_left(new)
    shown = [p for _, p in new[:5]]
    return ("初見読みの待ちの一覧 %d 本が、書いた会話が終わったまま読まれずに残っている(一番古い物は %d 日前。ほかの会話か、"
            "切られたサブエージェントの物)。一覧の各行(# で始まる行を除く)が読まれていない文書のパス。読むなら %s <文書のパス>、要らなければ"
            "一覧のファイルを消す。持ち主に 1 行で伝え、この会話の作業では読まない: %s%s"
            % (len(new), (now - new[0][0]) // 86400, read_cmd(), "、".join(shown),
               "(ほか %d 本)" % (len(new) - len(shown)) if len(new) > len(shown) else ""))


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
    left = "" if agent else _left_behind()
    if not (read and read.tells()) and not left and not READER_NOTICES and not _expiry_lines():   # 期限の注記は今日の 1 度きりなので落とさない
        return
    from coldread_docs import DocsRead, tell
    tell(hook, read or DocsRead(), left, background)
