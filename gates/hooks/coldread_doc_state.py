"""coldread-gate.py の部品: ローカルの文書の初見読みの状態の置き場と帳面。
置き場のパス・1 回の終わりの読みの時間と数の上限・役の名前と待ちの一覧の場所・帳面(JSON の行)の読み書き・読んだ中身の一覧・詰まりを返した文の一覧・
指摘の全文の書き出しを持つ。ほかの coldread_doc_* の部品はここを読み、ここが読む文書の部品は、行の形の coldread_doc_rows だけ。"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, NewType, Protocol, TypeVar

from coldread_lib import drop_oldest, json_lines, locked, replace_text, safe_name, write_private
from coldread_common import _lost, STATE_DIR
from coldread_doc_rows import Role
from hook_input import AgentId, HookInput, SessionId


# 文書と見なす拡張子。記録の口はこれで終わるファイルだけを待ちの一覧に載せる
DOC_EXTS = (".md", ".mdx", ".adoc", ".asciidoc", ".rst", ".txt")
DOC_WORKERS = 4      # 1 回の終わりに読む文書を並べる数
# ローカルの文書の読み役 1 回の上限。裏で読む口も待って読む口(サブエージェントの終わり・claude -p の終わり・手の read・ブランチのゲート)も同じにする。
# 待って読む口だけ投稿の読み役と同じ 210 秒で切っていた頃は、xhigh の読みが 210 秒を超える文書をサブエージェントが何度書き直しても
# 時間切れで指摘が出なかった(2026-10-17 に my_notes の約 8 千字のメモで、待って読む口は 210 秒で 6 回続けて切れ、裏の口は
# 同じメモを 299 秒・333 秒で読み終えた。docs.log の時間切れ 95 件は全部 210 秒の上限で、読み終えた読みの最長は 412 秒)。
# hooks.json の Stop・SubagentStop の timeout(900s)に、DOC_WORKERS 本ずつ 2 巡で収める
DOC_READ_TIMEOUT = 420
DOC_STOP_TIMEOUT = 900   # hooks.json の Stop・SubagentStop の timeout。変えたら合わせる(tests/coldread-docs-claim-case.py が照合する)
# 1 回の終わりに読む文書の数の上限。超えた分は待ちの一覧に戻し、次の終わりに読む。上限が無かった頃は、多く書いた役の終わりの
# 読みが Stop の timeout を超えて切られ、切られた読みを次の終わりに全部読み直してまた切られる回りになりえた(タスク f18e0a の
# 見直しの指摘)。上限は、DOC_WORKERS 本ずつ並べた読みが、読みの外の手間の 60 秒を残して timeout に収まる巡の数
DOC_READ_MAX = DOC_WORKERS * ((DOC_STOP_TIMEOUT - 60) // DOC_READ_TIMEOUT)
DOC_SEEN_KEEP = 5000  # 読んだ中身のハッシュを覚える数
DOC_TOLD_KEEP = 5000  # 詰まりを返した文(文書と行の組)のハッシュを覚える数
DOC_FINDINGS_KEEP = 200  # 親に返す指摘を書き出したファイルを残す数(古いものから消す)
DOC_DIR = os.path.join(STATE_DIR, "docs")
DOC_LOG = os.path.join(STATE_DIR, "docs.log")
DOC_SEEN = os.path.join(DOC_DIR, "seen")
# 書き手に詰まりとして返した文(文書と行の組)のハッシュの一覧。coldread_docs の _drop_told が読む
DOC_TOLD = os.path.join(DOC_DIR, "told")
DOC_FINDINGS = os.path.join(DOC_DIR, "findings")
# 待ちの一覧に書き足す・一覧を取る・一覧に戻すときのロック(全部の役で 1 つ。役ごとに置くと、ロックのファイルが会話の数だけ残る)
DOC_PENDING_LOCK = os.path.join(DOC_DIR, "pending")
DOC_SNAP_KEEP = 24 * 3600   # 控えを残す秒数。投稿のゲートに止められた Bash は後のフックが走らないので、古い控えを消す
LEDGER_MAX = 1 << 20   # 帳面がこの大きさ(バイト)を超えたら、DOC_SNAP_KEEP より古い行を捨てて書き直す


def docs_off() -> bool:
    """ローカルの文書のゲートだけを切る(投稿のゲートは残す)。"""
    return os.environ.get("COLDREAD_DOCS_OFF") == "1"


PendingPath = NewType("PendingPath", str)   # 待ちの一覧の場所


def _pending(session: SessionId, agent: AgentId = AgentId("")) -> PendingPath:
    """書いた役ごとの待ちの一覧。親は <session>.pending、サブエージェントは <session>.<agent_id>.pending。

    区切りの「.」は safe_name が両方の名前から消すので、親の名前とサブエージェントの名前は重ならない。
    """
    name = safe_name(session or "nosession") + ("." + safe_name(agent) if agent else "")
    return PendingPath(os.path.join(DOC_DIR, "%s.pending" % name))


def _who(hook: HookInput) -> tuple[SessionId, AgentId]:
    """(session_id, agent_id)。agent_id はサブエージェントの中のフックにだけ付く(親では空)。"""
    return hook.session_id, hook.agent_id


def _role(session: SessionId, agent: AgentId) -> Role:
    """役の名前(待ちの一覧と同じ)。"""
    return Role(os.path.basename(_pending(session, agent))[:-len(".pending")])


class Row(Protocol):
    """帳面の 1 行(coldread_doc_rows の型)。"""

    def raw(self) -> dict[str, Any]:
        """帳面に書く JSON の形。"""

    @property
    def at(self) -> float:
        """古い行を捨てるときに見る時刻。"""


_R = TypeVar("_R", bound=Row)


def _ledger(path: str, of: Callable[[Mapping[str, Any]], _R]) -> list[_R]:
    """帳面の行(JSON)を読み、of(coldread_doc_rows の型の of)で直す。大きくなりすぎたら古い行を捨てる。帳面が無ければ []。

    読み書きは locked の中でする(並ぶ役のフックが足した行を、古い行を捨てる書き直しで消さない)。読めない行は
    _lost で知らせて飛ばす(帳面の行は見分けの材料で、欠けると見分けずに拾う側に倒れる)。"""
    with locked(path, _lost):
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line for line in f if line.strip()]
        except FileNotFoundError:
            return []
        except (OSError, UnicodeDecodeError) as exc:
            _lost("帳面を読めない(%s)" % path, exc)
            return []
        rows = _ledger_rows(path, lines)
        return _drop_old_rows(path, [of(row) for row in rows], len(lines) - len(rows))


def _ledger_rows(path: str, lines: Iterable[str]) -> list[dict[str, Any]]:
    """帳面の行 lines のうち、JSON の物(dict)として読めた物。読めない行は _lost で知らせて飛ばす。"""
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError as exc:
            _lost("帳面の行を読めない(%s)" % path, exc)
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            _lost("帳面の行が object でない(%s)" % path, line[:80])
    return rows


def _drop_old_rows(path: str, rows: list[_R], bad: int) -> list[_R]:
    """帳面が LEDGER_MAX を超えていたら、DOC_SNAP_KEEP より古い行を捨てて書き直す。残した行を返す。bad は読めなかった行の数。"""
    try:
        if os.path.getsize(path) > LEDGER_MAX:
            cut = time.time() - DOC_SNAP_KEEP
            rows = [r for r in rows if r.at >= cut]
            replace_text(path, json_lines(row.raw() for row in rows))
            if bad:   # 書き直しは読めた行だけを残す。読めなかった行も消えたことを、消えた後に分かるように残す
                _lost("帳面の古い行を捨てるときに、読めない行も捨てた(%s)" % path, "%d 行" % bad)
    except OSError as exc:
        _lost("帳面の古い行を捨てられない(%s)" % path, exc)
    return rows


def _note(path: str, rows: Iterable[Row]) -> None:
    """帳面に行を足す。"""
    try:
        os.makedirs(DOC_DIR, exist_ok=True)
        with locked(path, _lost), open(path, "a", encoding="utf-8") as f:
            f.write(json_lines(row.raw() for row in rows))
    except OSError as exc:
        _lost("帳面に書けない(%s)" % path, exc)   # 書けなければ見分けずに拾う側(前と同じ)に倒れる


def _seen() -> set[str]:
    return set(_digests(DOC_SEEN))


def _remember(digests: Collection[str]) -> None:
    if digests:
        _rewrite(DOC_SEEN, lambda old: [*old, *digests][-DOC_SEEN_KEEP:], "読んだ中身の一覧に書けない(同じ中身をまた読む)")


def _forget(digests: Collection[str]) -> None:
    """覚えた中身のハッシュから digests を外す(読む前に覚えたが、読めなかった物)。"""
    if digests:
        drop = set(digests)
        _rewrite(DOC_SEEN, lambda old: [d for d in old if d not in drop], "読んだ中身の一覧から外せない(読めなかった中身を次も読まない)")


def _told() -> set[str]:
    return set(_digests(DOC_TOLD))


def _tell(digests: Collection[str]) -> None:
    """詰まりとして返した文のハッシュ digests を覚える。"""
    if digests:
        # 前から覚えている物は末尾へ移す(重ねて持つと、枠を食って古い物が早く押し出される)
        fresh = set(digests)
        _rewrite(DOC_TOLD, lambda old: [*(d for d in old if d not in fresh), *digests][-DOC_TOLD_KEEP:],
                 "詰まりを返した文の一覧に書けない(同じ文への詰まりをまた返す)")


def _rewrite(path: str, new_lines: Callable[[list[str]], Sequence[str]], failed: str) -> None:
    """ハッシュの一覧 path を new_lines(今の一覧) に書き直す。書けなければ failed を残す。"""
    try:
        with locked(path, _lost):   # 並んだ読みどうしで、片方が覚えた分を書き直しで消さない
            lines = new_lines(_digests(path))
            replace_text(path, "\n".join(lines) + ("\n" if lines else ""))
    except OSError as exc:
        _lost(failed, exc)


def _digests(path: str) -> list[str]:
    """ハッシュの一覧 path の中身(古い順)。無ければ []。"""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().split()
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        _lost("ハッシュの一覧を読めない(%s。覚えていない物として扱う)" % path, exc)
        return []


def _write_findings(session: str, body: str) -> str:
    """親に返す指摘の全文をファイルに書き、その場所を返す。古いものは DOC_FINDINGS_KEEP 本を残して消す。"""
    os.makedirs(DOC_FINDINGS, exist_ok=True)
    path = os.path.join(DOC_FINDINGS, "%s-%s-%d.txt" % (time.strftime("%Y%m%d-%H%M%S"), safe_name(session)[:8], os.getpid()))
    # 指摘は本文を引くので本人だけが読める(回の記録 save_round と同じ)
    write_private(path, body + "\n")
    try:
        drop_oldest(DOC_FINDINGS, DOC_FINDINGS_KEEP)
    except OSError:  # noqa: S110
        pass   # 古い指摘のファイルを消せなければ次の回にまた消す(今の指摘は上で書けている)
    return path
