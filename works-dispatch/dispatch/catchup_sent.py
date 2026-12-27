"""PR の部署に /catchup を送った控え（部署の属性）。受け持つのは、控えをどの属性にどの形で書くか（sent_marks・sent_of）と、控えの head を使った
ローカルの作業の見分け（local_work）。送り直すか・閉じるか・畳むかは決めない（catchup_judge.py・catchup_stepback.py・catchup_fold.py）。
catchup_depts.py と catchup_tidy.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import typing

import deptattrs

if typing.TYPE_CHECKING:
    from smalltypes import SentRecord
    from wiring import Ports


# PR の部署に /catchup を送った控え（部署の属性 company.<名前>。部署と一緒に消える）。送った時刻（エポック秒）・その時の作業場の head・
# 送った回（LISTING か OPEN_ONLY。--pr・--issue で送った物は書かない）。2026-12-10 に dispatch-sent.json から移した（控えを部署の属性
# 1 つに寄せる。タスク 1ff462 の足し 2b4d94）
SENT_AT, SENT_HEAD, SENT_VIA = "sent-at", "sent-head", "sent-via"
LISTING = "listing"   # 一覧の回で送った
OPEN_ONLY: typing.Final = "open_only"   # --open-only で開いただけで、/catchup を送っていない（持ち主が手で打つ）


def sent_of(attrs: deptattrs.Attrs) -> SentRecord:
    """PR の部署の属性から、送った控え {at, head, listed, open_only}。送っていなければ at が None。listed は一覧の回で送った印、
    open_only は --open-only で開いた印（at と head は開いた時の物）。"""
    try:
        at = float(attrs.sent_at) if attrs.sent_at else None
    except ValueError:
        at = None
    via = attrs.sent_via
    return {"at": at, "head": attrs.sent_head or None, "listed": via == LISTING, "open_only": via == OPEN_ONLY}


def sent_marks(at: float, head: str | None, via: str | None = None) -> dict[str, str | None]:
    """送った控えとして部署の属性に書く物（provision.mark に渡す）。via が None なら送った回の印を消す。"""
    return {SENT_AT: repr(float(at)), SENT_HEAD: head, SENT_VIA: via}


def local_work(ports: Ports, path: str, branch: str, rec: SentRecord) -> bool:
    """ローカルにしか無い作業が有るか。HEAD が前に送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物
    （ローカルで積んだ物でない）。"""
    return ports.stashed(path, branch) if rec["head"] and ports.head_sha(path) == rec["head"] else ports.unpushed(path)
