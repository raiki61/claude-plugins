"""待ち受け（wake_hook.py）が、部署の出したタスク（子のタスク）の返事待ちと、返事待ちが部署どうしで輪になったか（回答待ちの輪）を
読む部品。読むだけで、ファイルも git の属性も書かない。輪をほどく --take を走らせるのは wake_spawn.untie。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import os
import typing

from kit import filex
import deptattrs
import gitx
import placeattrs
import wakemark
import wakequeue
from nodes import deliver, wake
from taskcore import ledger, logrow

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Sequence
    from taskcore.viewtypes import LogRow
    from waketypes import WakeEdge, WakeTalk

    Out = tuple[AskId, str]         # 部署から出ている線: (子のタスク番号, 積まれた部署の場所)
    Line = tuple[AskId, str, str]   # 輪を探す線: (子のタスク番号, 頼んだ部署の場所, 積まれた部署の場所)


def open_children(got: WakeTalk, attrs: deptattrs.Attrs, records: list[LogRow] | None = None, read: Iterable[LogRow] | None = None) -> list[AskId]:
    """この部署が出して、まだ閉じていないタスク番号の並び。数えるのは、タスクの行の from が部署（今の名前か前の名前で、場所が部署の
    作業場の中）で、今の会話が出した物（前の会話が残した古い行で順番待ちを止めない）。今の会話が出した物とは、会話の id（got の
    session か、属性 company.session）が同じ物と、今の会話が始まった後に出した物。始まりは、今のタスク（company.ask）を渡した時から、
    空にしないまま渡した（handed の kept）タスクを前へたどった、最初のタスクを渡した時（子の返事を待つ間も次のタスクを前の会話のまま渡すので、
    次のタスクの結果報告で空にすると、子の返事を受ける会話が黙って居なくなる。compact・resume で会話の id が替わっても、時刻で数え落とさない。
    会話の id の無い古い版の行も時刻で数える）。閉じたとみるのは、待ち受けが読み終えた所（read。省けばログの全部）までに、
    その番号への結果報告・中止・回して閉じる、の行が在る物（返事の知らせを会話が受ける前に空にしない）。"""
    root = _root_of(got["cwd"])
    names = {attrs.name, *gitx.former_names(attrs)} - {None}
    talk = got.get("session") or attrs.session
    rows = deliver.records(got["inbox"]) if records is None else records
    seen = rows if read is None else read
    # 渡し直し（again）は受けた時を動かさない（unseen）
    handed = [r for r in rows if r.get("kind") == "handed" and not r.get("again")
              and filex.inside(r.get("place") or "", root)]
    first = max((i for i, r in enumerate(handed) if r.get("id") == attrs.ask), default=None)
    while first and handed[first].get("kept"):
        first -= 1
    since = 0 if first is None else handed[first].get("at") or 0

    def ours(r: LogRow) -> bool:
        sender = logrow.party_of(r.get("from"))
        said = sender.get("session")
        return (sender.get("name") in names and (bool(said and said == talk) or (r.get("at") or 0) >= since)
                and filex.inside(sender.get("place") or "", root))
    mine = {i for r in rows if r.get("kind") == "ask" and (i := r.get("id")) and ours(r)}
    return sorted(mine - deliver.closed_ids(seen))


def _root_of(path: str) -> str:
    return os.path.realpath(gitx.toplevel(path) or path)


def blocked(attrs: deptattrs.Attrs, inbox: InboxDir, place: GitDir) -> bool:
    """部署がターンを終えて（待ち受けが動いている）、順番待ちを渡さずに止まっているか: 受けたタスクを結果報告していない。結果報告し終えた
    fresh の部署は、子のタスクの返事を待って空にしない間も、順番待ちを前の会話のまま渡すので、止まっていると見ない。"""
    return bool(wake.pending(attrs)) and wakemark.watching(inbox, place)


def queued_children(children: Iterable[AskId], records: Iterable[LogRow]) -> list[Out]:
    """子のタスクのうち、宛先の部署の順番待ちに積まれたまま（まだ渡っていない）物の並び [(子の番号, 宛先の部署の場所)]。宛先は
    ledger.received_at の場所（--take で頼み直されたら、頼み直した先。--handover で移ったら、後継。断られた頼み直しは数えない）。"""
    out = []
    for c in children:
        dest = ledger.received_at(records, c)
        if not dest or not os.path.isdir(dest):
            continue
        common, place = gitx.common_dir(dest), gitx.git_dir(dest)
        if not common or not place:
            continue
        inbox = deliver.inbox_of(common)
        item = wakequeue.find(inbox, c)
        if item and os.path.dirname(item["path"]) == wakequeue.queue_dir(inbox, place):
            out.append((c, _root_of(dest)))
    return out


def _blocked_next(dest: str) -> tuple[str, list[Out]] | None:
    """積まれた先 dest が、止まっている部署ならその (名前, 子の線)。止まっていなければ None。"""
    a = placeattrs.read(dest)
    common, place = gitx.common_dir(dest), gitx.git_dir(dest)
    if not common or not place or not a.role:
        return None
    inbox = deliver.inbox_of(common)
    if not blocked(a, inbox, place):
        return None
    return a.name or dest, queued_children(open_children({"cwd": dest, "inbox": inbox, "session": None}, a), deliver.records(inbox))


def _blocked_graph(here: str, attrs: deptattrs.Attrs, first_outs: list[Out]) -> tuple[dict[str, str], dict[str, list[Out]]]:
    """この部署からたどれる、止まっている部署の (名前の表, 部署ごとの出ている線の表)。"""
    names, todo = {here: attrs.name or here}, [here]
    out_of = {here: first_outs}
    while todo:
        node = todo.pop(0)
        for _, dest in out_of[node]:
            if dest in names:
                continue
            found = _blocked_next(dest)
            if found is None:
                continue
            names[dest], out_of[dest] = found
            todo.append(dest)
    return names, out_of


def _can_return(here: str, lines: Iterable[Line]) -> set[str]:
    """この部署へ戻れる部署の集まり（たどった部署はどれもこの部署から行ける）。"""
    back, grew = {here}, True
    while grew:
        grew = False
        for _, node, dest in lines:
            if dest in back and node not in back:
                back.add(node)
                grew = True
    return back


def _way_back(first: Line, ring: Sequence[Line]) -> list[Line]:
    """ほどく線 first の先から元へ戻る道（輪の残りの線の並び）。"""
    came: dict[str, Line | None] = {first[2]: None}
    todo = [first[2]]
    while todo and first[1] not in came:
        node = todo.pop(0)
        for x in ring:
            if x[1] == node and x[2] not in came:
                came[x[2]] = x
                todo.append(x[2])
    path: list[Line] = []
    cur = first[1]
    while step := came.get(cur):
        path.append(step)
        cur = step[1]
    return path


def knot(got: WakeTalk, attrs: deptattrs.Attrs, children: Iterable[AskId], records: list[LogRow] | None = None) -> list[WakeEdge] | None:
    """この部署が渡さずに止まっている間に、回答待ちが輪になっているか。輪なら、ほどく 1 つの輪のタスクの並び [(タスク番号, 頼んだ部署の名前,
    積まれた部署の名前, 積まれた部署の場所)]（先頭がほどくタスク）、輪でなければ None。
    たどるのは「止まっている部署（blocked）が出して返事の来ていないタスクが、ほかの部署の順番待ちに積まれたまま」の線だけ。会社を
    またぐタスクも、タスクの行の宛先の場所からその会社の受信箱を読んでたどる。children はこの部署の子のタスク（open_children）。
    ほどくタスクは、この部署からたどれて、この部署へ戻れる部署どうしの線（輪に載る線）のうちタスク番号の一番小さい物（一番古く出された
    物）。輪がいくつ重なっていても、その輪のどの部署から見ても同じ線の集まりなので、どの待ち受けが見つけても同じタスクを選ぶ。"""
    here = _root_of(got["cwd"])
    rows = deliver.records(got["inbox"]) if records is None else records
    names, out_of = _blocked_graph(here, attrs, queued_children(children, rows))
    lines = [(c, node, dest) for node, outs in out_of.items() for c, dest in outs if dest in out_of]
    back = _can_return(here, lines)
    ring = [x for x in lines if x[1] in back and x[2] in back]
    if not ring:
        return None
    first = min(ring)
    path = _way_back(first, ring)
    return [(c, names[node], names[dest], dest) for c, node, dest in [first] + path[::-1]]
