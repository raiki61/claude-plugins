"""coldread-gate.py の部品: 書いた役ごとの待ちの一覧の取り方。読む口は一覧を読みかけ(.reading)に替えて取り、
切られた口が残した読みかけを取り戻す。一覧に書き足すのは記録の口(coldread_doc_record の docs_record)。"""
from __future__ import annotations

import os
import time
import typing
from collections.abc import Iterable

from coldread_lib import locked, remove_file, replace_text
from coldread_common import _lost
from coldread_log import log_line
from coldread_doc_state import DOC_DIR, DOC_LOG, DOC_PENDING_LOCK, DOC_STOP_TIMEOUT, _forget, PendingPath


ClaimPath = typing.NewType("ClaimPath", str)   # 読みかけの場所
# 読みかけ。読む口は、待ちの一覧を読む前に <一覧>.<pid>-<時刻>.reading へ替えて取り、読み終えてから消す。一覧を読む前に消し、読む前に
# 中身を読んだ物として覚えていた頃は、読みの途中で口が切られる(Stop の timeout・会話を閉じたときに切られる裏の口)と、一覧も
# 読み直す手がかりも消え、その文書は読まれないままになった(タスク f18e0a。標準 docs/standards/breakage-detection.md の決まり 2)。
# 読む前に覚えた中身のハッシュは、読みかけに DOC_SEEN_MARK の行で書き足す。切られて残った読みかけは、同じ役の次の終わりに取り戻し、
# 覚えた中身を忘れてから読み直す
DOC_READING = ".reading"
DOC_READING_STALE = DOC_STOP_TIMEOUT + 60   # これより古い読みかけは、取った口が切られた物
DOC_LEFT_AGE = 24 * 3600   # これより古い読みかけは、書いた役が終わったまま取り戻されない物とみて、_forget_left が覚えた中身を忘れる
DOC_SEEN_MARK = "#seen "       # 読みかけの、覚えた中身のハッシュの行の頭(パスの行は絶対パスなので重ならない)
# 読みかけの、読み終えて返す指摘の無かった中身のハッシュの行の頭。切られた読みを取り戻すとき、この中身は覚えたままにする
# (読み直さない)。詰まりを返す中身は印を付けない(切られると指摘が届かないので、読み直して返す)
DOC_DONE_MARK = "#done "


def _claim_name(pending: PendingPath) -> ClaimPath:
    """この口の読みかけの名前。pid に時刻を添える(同じ pid が後で使い回されても、前の読みかけと重ならない)。"""
    return ClaimPath("%s.%d-%d%s" % (pending, os.getpid(), time.time_ns(), DOC_READING))


def _claim_parts(lines: Iterable[str]) -> tuple[list[str], list[str]]:
    """読みかけの行を (パスの並び, 覚えた中身のハッシュのうち読み終えていない物) に分ける。"""
    paths, seen, done = [], [], set()
    for line in lines:
        if line.startswith(DOC_SEEN_MARK):
            seen.append(line[len(DOC_SEEN_MARK):].strip())
        elif line.startswith(DOC_DONE_MARK):
            done.add(line[len(DOC_DONE_MARK):].strip())
        elif line.strip():
            paths.append(line.strip())
    return paths, [d for d in seen if d not in done]


class _Left(typing.NamedTuple):
    """取り戻した、切られた口の読みかけ。"""
    took: ClaimPath    # この口が替えた名前
    old: ClaimPath     # 元の名前
    lines: list[str]   # 中身の行


def _waiting(pending: PendingPath) -> bool:
    """取る物(待ちの一覧 pending か、同じ役の口の読みかけ)が在りうるか。無ければ _take_pending は何も取らない。"""
    return os.path.exists(pending) or bool(_left_claims(pending, None))


def _take_pending(pending: PendingPath) -> tuple[ClaimPath, list[str]] | None:
    """待ちの一覧を、この口の読みかけに替えて取る。同じ役の前の口が切られて残した読みかけ(DOC_READING_STALE より古い物)も
    取り戻して足し、その口が覚えた中身のうち読み終えていない物を忘れる(もう一度読む)。(読みかけの場所, パスの並び)。
    取る物が無ければ None。"""
    claim = _claim_name(pending)
    lines = _swap_in(pending, claim)
    if lines is None:
        return None
    left = _stale_claims(pending, claim)
    if left and not _absorb(claim, lines, left):
        return None
    paths = _claim_parts(lines)[0]
    if not paths:
        _drop_claim(claim)
        return None
    return claim, paths


def _swap_in(pending: PendingPath, claim: ClaimPath) -> list[str] | None:
    """待ちの一覧を読みかけ claim に替えて、その行を返す。一覧が無ければ []、替えられなければ None。"""
    lines: list[str] = []
    try:
        # 書き足す口(docs_record)と同じロックで替える。開いてから書くまでの間に替えると、書いた行が読み終えた読みかけに落ちる
        with locked(DOC_PENDING_LOCK, _lost):
            os.replace(pending, claim)
        os.utime(claim)
        with open(claim, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:  # noqa: S110
        pass   # 待ちの一覧が無い(ほかの口が先に受けた): 読む物は無い
    except OSError as exc:
        _lost("待ちの一覧を取れない(%s)" % pending, exc)
        return None
    return lines


def _stale_claims(pending: PendingPath, claim: ClaimPath) -> list[_Left]:
    """同じ役の前の口が切られて残した読みかけを、この口の名前に替えて取る。"""
    left = []
    for old in _left_claims(pending, claim):
        took = _retake(pending, old)
        if took is None:
            continue
        try:
            with open(took, encoding="utf-8") as f:
                left.append(_Left(took, old, f.read().splitlines()))
        except OSError as exc:
            _lost("残った読みかけを読めない(%s)" % took, exc)
    return left


def _left_claims(pending: PendingPath, claim: ClaimPath | None) -> list[ClaimPath]:
    """待ちの一覧 pending の読みかけのパスのうち、この口の物(claim)でない物。取った口がまだ読んでいる物も入る。"""
    head, tail = os.path.split(pending)
    try:
        names = os.listdir(head)
    except OSError:
        names = []
    paths = [ClaimPath(os.path.join(head, n)) for n in names if n.startswith(tail + ".") and n.endswith(DOC_READING)]
    return [p for p in paths if p != claim]


def _retake(pending: PendingPath, old: ClaimPath) -> ClaimPath | None:
    """切られた口の読みかけ old をこの口の名前に替え、替えた名前を返す。まだ読んでいる口の物・ほかの口が先に取った物・替えられない物は
    None。"""
    try:
        if time.time() - os.path.getmtime(old) < DOC_READING_STALE:
            return None   # 取った口がまだ読んでいる
        took = _claim_name(pending)   # 先に名前を替えた口だけが取る(並ぶ口が同じ読みかけを 2 度取り戻さない)
        os.replace(old, took)
    except FileNotFoundError:
        return None   # ほかの口が先に取った
    except OSError as exc:
        _lost("残った読みかけを取れない(%s)" % old, exc)
        return None
    return took


def _absorb(claim: ClaimPath, lines: list[str], left: Iterable[_Left]) -> bool:
    """取り戻した読みかけ left のパスを lines(この口の読みかけの行。その場で足す)と claim に足し、覚えた中身のうち読み終えて
    いない物を忘れ、取り戻した読みかけを消す。claim に書けなければ False。"""
    for back in left:   # 読み終えた中身は覚えたままなので、パスを足しても読み直さない
        lines += _claim_parts(back.lines)[0]
    try:
        replace_text(claim, "".join(line + "\n" for line in lines))
    except OSError as exc:
        _lost("残った読みかけを取り戻せない(%s)" % claim, exc)
        return False
    for back in left:
        _forget(_claim_parts(back.lines)[1])
        try:
            os.remove(back.took)
        except OSError:  # noqa: S110
            pass   # 取り戻した中身は claim に在る。消せなかった物は次にまた足すが、同じパスは 1 回だけ読む
        log_line(DOC_LOG, "reclaim\t%s" % os.path.basename(back.old))
    return True


def _drop_claim(claim: ClaimPath) -> None:
    remove_file(claim, _lost, "読みかけを消せない(%s。次の終わりにもう一度読む)" % claim)


def _forget_left() -> None:
    """取り戻されないまま DOC_LEFT_AGE を過ぎた読みかけ(どの役の物も)が、読む前に覚えた中身のうち読み終えていない物を忘れる。
    忘れないと、同じ中身をほかの役が書いても、読んだ物として読まれない。読みかけはパスの行だけに書き直し、2 度は忘れない
    (後でほかの役が読んで覚えた分を消さない)。パスは、書いた役が再開したときに取り戻せるように残す。"""
    try:
        names = [n for n in os.listdir(DOC_DIR) if n.endswith(DOC_READING)]
    except OSError:
        return   # 置き場がまだ無い: 忘れる物は無い
    for path in (os.path.join(DOC_DIR, n) for n in names):
        try:
            mtime = os.path.getmtime(path)
            if time.time() - mtime <= DOC_LEFT_AGE:
                continue
            with open(path, encoding="utf-8") as f:
                paths, unread = _claim_parts(f.read().splitlines())
        except (OSError, UnicodeDecodeError):  # noqa: S112
            continue   # 消えたか読めない: 忘れる中身が分からない(覚えは残る)
        if not unread:
            continue
        _forget(unread)
        try:
            replace_text(path, "".join(p + "\n" for p in paths))
            os.utime(path, (mtime, mtime))   # 新しい時刻のままだと、再開した役が、まだ読んでいる物とみて取り戻さない
        except OSError as exc:
            _lost("忘れた読みかけを書き直せない(%s。中身をまた忘れるか、再開した役の取り戻しが遅れる)" % path, exc)
