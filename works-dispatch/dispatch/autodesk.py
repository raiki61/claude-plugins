"""--ask の依頼元の名付け（auto_desk）。本社のまだ窓口でない会話が初めて頼むときに、--desk（desks.desk）と同じ属性を本社に書いて
窓口に名付ける。名付けてよいかの見分けはここが持ち、本社に書く属性の組み立ては desks.py、名前のぶつかりの確かめは reorg.py の物を使う。
"""

from __future__ import annotations

import typing

import deptattrs
import gitx
from ports import chat, term
import desks
import reorg
import roster
from nodes import provision

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    import argparse
    from porttypes import Sessions
    from wiring import Ports


def auto_desk(a: argparse.Namespace, ports: Ports, here: str | None, sid: SessionId | None, survey: roster.Survey) -> tuple[str | None, list[str]]:
    """--ask の依頼元の名付け。会社の形に desk_role が在る会社の本社で、まだ窓口でない会話（roster.place_name が None）が頼んだとき、
    --desk と同じ属性を本社に書いて窓口に名付ける（持ち主が新しい PC の本社で --desk を打ち忘れ、依頼元が会話の一覧の名前 my-notes-7b で
    書かれ、PC ごとに窓口の名前がずれた。タスク ee7368）。(名付けた窓口の名前か None, 注記の並び)。

    ほかの会話を窓口に取り違えないよう、次のどれかなら名付けない（注記を返し、依頼元は今までどおり会話の一覧の名前）:
    この会話が会話の一覧に見えない・持ち主と話す会話（kind interactive）でない（試しの claude -p や裏の処理）・前の窓口の会話
    （company.pid）がまだ動いている（--desk と同じ席の決まり）・本社にほかの持ち主の会話も居て、どれが窓口か見分けられない。
    名付く前に会話の一覧の名前で頼んだ行がログに在れば、その名前を前の名前に足す（_asked_as）。空打ちでは書かない。
    here は頼んだ会話の作業フォルダ、sid はその会話の id、survey は roster.survey の答え。
    名付けた後に --ask がほかの訳（担当者の検査など）で止まっても、名付けは残す（見分けを通った会話なので、窓口として正しい）。
    git や会社の形を読めなければ名付けず、注記にして --ask は続ける。"""
    if not sid or not here:
        return None, []
    try:
        return _auto_desk(a, ports, here, sid, survey)
    except (gitx.GitError, OSError) as e:
        return None, [f"注記: 本社のこの会話を窓口に名付けなかった（読めなかった: {e}）"]


def _unnamed(why: object, more: str = "") -> tuple[None, list[str]]:
    """窓口に名付けなかったときの (名前, 注記の並び)。"""
    return None, [f"注記: 本社のこの会話を窓口に名付けなかった（{why}）{more}"]


def _desk_refusal(ports: Ports, office: desks.Office, name: str, caller: desks.Caller, survey: roster.Survey) -> tuple[str | None, bool]:
    """この会話 caller を窓口 name に名付けない訳と、持ち主の会話が 2 つ以上居て機械が窓口を選べないか（pick）。名付けてよければ (空, False)。"""
    entry = next((s for items in survey.sessions.values() for s in items if s.get("sessionId") == caller.session), None)
    held = office.attrs.pid
    if not caller.account or not entry:
        return "この会話が会話の一覧に見えない", False
    if entry.get("kind") != "interactive":
        return f"この会話は持ち主と話す会話でない（会話の一覧の kind が {entry.get('kind') or '-'}）", False
    if held and held != str(caller.pid) and ports.running_chat(held):
        return f"窓口 {name} の会話（処理 {held}）が動いている", False
    common = ports.git.common_dir(office.root)
    assert common is not None   # 本社の場所は、_auto_desk が git の共通の場所から引いた物
    others = _other_owner_talks(ports, survey.sessions, caller.session, common)
    if others:
        return f"本社にほかの会話（{', '.join(others)}）も居て、どれが窓口か見分けられない", True
    clash = reorg.name_clash(survey.companies, office.root, name, ports.git)
    return clash and f"「{name}」という名前の部署がもう在る（{clash}）", False


def _other_owner_talks(ports: Ports, sessions_: Sessions, sid: SessionId | None, common: str) -> list[str]:
    """本社で動いている、持ち主と話す会話（会話 sid のほか）の名前の並び。"""
    return sorted({s.get("name") or s.get("sessionId") or "-" for items in sessions_.values() for s in items
                   if s.get("sessionId") != sid and s.get("kind") == "interactive" and not chat.fallen(s)
                   and desks.at_office(ports, s.get("cwd"), common)})


def _auto_desk(a: argparse.Namespace, ports: Ports, here: str, sid: SessionId, survey: roster.Survey) -> tuple[str | None, list[str]]:
    """auto_desk の本体。git か会社の形を読めなければ gitx.GitError か OSError。"""
    common = ports.git.common_dir(here)
    if not common or not desks.at_office(ports, here, common):
        return None, []
    source = gitx.root_of(common)
    shape, _ = reorg.shape_of(source, a, ports.git)
    if not shape.get("desk_role"):
        return None, []   # 会社の形に desk_role の無い会社は今までどおり（--desk を手で打つ）
    attrs = ports.attrs(source)
    account, talk_name = ports.caller(survey.sessions)
    caller = desks.Caller(account, talk_name, sid, ports.caller_pid(survey.sessions))
    the_role = desks.desk_role(shape, attrs, None)
    name = attrs.name or the_role
    office = desks.Office(source, source, attrs, shape)
    why, pick = _desk_refusal(ports, office, name, caller, survey)
    if why:
        # --desk を勧めるのは、持ち主の会話が 2 つ居て機械が選べないときだけ（試しの会話が読んで席を取らない。role_hook の DESK_HINT と同じ）
        return _unnamed(why, f"。依頼元は会話の一覧の名前 {talk_name or '-'} で書く" + ("（この会話が窓口なら --desk を打つ）" if pick else ""))
    try:
        changes, _ = desks.seat_changes(office, desks.Post(the_role, name), caller, survey.cfg, ports)
    except gitx.AttrError as e:
        return _unnamed(e)
    added = talk_name in gitx.former_names(deptattrs.Attrs.of(changes))
    said = (f"本社のこの会話を窓口 {name}（役 {the_role}。会社の形の desk_role）に名付け" + ("る（空打ちなので書かない）" if a.dry_run else "た")
            + "。--desk を手で打たなくてよい" + (f"。前に会話の一覧の名前 {talk_name} で頼んだ物の結果報告もこの窓口に届く" if added else ""))
    if a.dry_run:
        return name, [said]
    try:
        provision.mark(source, source, changes, ports.git)
    except (gitx.GitError, OSError) as e:
        return _unnamed(f"属性を書けなかった: {e}")
    return name, [said + f"（{term.NAME} のペインの名前は --sync で付け直す）"]
