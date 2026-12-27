"""compact の区切りの印（入口の dispatch.py --compact）。費用の元が取れるかの判断は待ち受け（wake_hook.py）と同じ口（wake_compact.py）を使う。

orders.py から分けた（orders.py と wake_hook.py が互いを import する循環を解くため。タスク 431aaa）。
"""

from __future__ import annotations

import contextlib
import typing

import deptattrs
import gitx
import wakenames
import wakestate
from nodes import deliver, provision
from ports import chat, chat_talk

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    import argparse
    from collections.abc import Callable
    from delivertypes import CompactJudged
    from waketypes import CompactExtra, WakeTalk
    from wiring import Ports
    from taskcore.wordtypes import CompactStatus

    Judge = Callable[[str, deptattrs.Attrs, str | None], CompactJudged]   # wake_compact.mark_judge
    FindTalk = Callable[[SessionId | None, str | None], str | None]             # chat_talk.talk_of


def compact_here(a: argparse.Namespace, ports: Ports, cwd: str, judge: Judge | None = None, find: FindTalk | None = None) -> int:
    """--compact [焦点]。部署か窓口の会話が、同じ仕事の前の部分が済み、続きは要約で足りるので、ここで compact してよい区切りだと印す（属性
    company.compact に場所の会話の id、company.compact-focus に焦点）。印す前に、compact の費用の元が取れるかをその場で判断する（計画
    docs/specs/2026-10-25-compact-restart-plan.md の 4.2。wake_compact.mark_judge。会話の記録は属性の会話の id から全アカウントの記録を引く
    〔chat_talk.talk_of〕。借りるか買うかの部品の判断で、部品が無ければ文脈が COMPACT_FLOOR トークン以上か）。取れないと見たら印を書かず、
    このまま続けて次の区切りで改めて打ってよいと返す。取れると見たか、記録を読めずに決められないときは印を書き、このターンの終わりに
    待ち受け（wake_hook.py）が、窓の入力フィールドが空なら、窓に /compact <焦点> を打ち、compact の後の会話の始まりの待ち受けが印を外して、
    会話に続きをさせる 1 行を渡す。判断は受信箱のログに compact の行で残す（計画の 6 の足す 7）。--rest と違い、結果報告していないタスクが在っても
    印せる（タスクの途中の区切りのための口）。区切りかどうかとどの役が打つかは、会社の形の役の本文の決まりで判断する（ここでは決めない）。
    人がその会話に打つと印が外れる。終了の値を返す。judge・find は試験が差し替える口（mark_judge・chat_talk.talk_of。find は会話の id とホームのフォルダを受ける）。"""
    attrs = ports.attrs(cwd)
    refused = _mark_refused(attrs, cwd)
    if refused:
        print(refused)
        return 2
    focus = " ".join((a.compact or "").split())
    common = ports.git.common_dir(cwd)
    assert common is not None   # 部署の属性が在る場所は git の作業場
    inbox = deliver.inbox_of(common)
    import wake_compact   # 判断の口は待ち受けと同じ物を使う。読むのは --compact のときだけ（ほかのコマンドの起動を重くしない）
    judged = _judge_or_unknown(cwd, attrs, ports, judge or wake_compact.mark_judge, find or chat_talk.talk_of)
    got: WakeTalk = {"cwd": cwd, "session": attrs.session, "inbox": inbox}
    if judged["worth"] is False:   # 待ち受けが keepalive の時刻の判断で付けた印と控えは残す（それはそれで次のターンの終わりに打つ）
        wake_compact.compact_log(got, attrs, **_row(judged, "declined"))
        print(f"まだ compact の費用の元が取れない（{judged['why']}）。印を付けなかったので、このまま続けて、次の区切りで改めて打ってよい")
        return 0
    try:
        provision.mark(cwd, gitx.root_of(common), {wakenames.COMPACT: attrs.session, wakenames.COMPACT_FOCUS: focus or None},
                       ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: compact の区切りの印を書けなかった（{e}）")
        return 1
    with contextlib.suppress(OSError):   # 待ち受けが費用の判断で付けた印の控えを消す（この印は会話が付けた物として扱わせる）
        place = ports.git.git_dir(cwd)
        assert place is not None   # common が引けた場所なので、作業場の git の置き場も在る
        wakestate.compact_forget(inbox, place)
    wake_compact.compact_log(got, attrs, **_row(judged, "marked"))
    print(_marked_said(judged, focus))
    return 0


def _row(judged: CompactJudged, status: CompactStatus) -> CompactExtra:
    """判断と、印を付けたか（status）を、受信箱のログの compact の行に足すフィールドにした物。"""
    return {"status": status, "worth": judged.get("worth"), "context": judged.get("context"), "spent": judged.get("spent"),
            "compact_cost": judged.get("compact_cost"), "reason": judged.get("reason"), "why": judged.get("why")}


def _mark_refused(attrs: deptattrs.Attrs, cwd: str) -> str | None:
    """--compact を断る文。断らなければ None。"""
    if not attrs.role or not attrs.name:
        return f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role と company.name が無い）。compact の区切りは部署か窓口の場所で印す"
    if not attrs.session:
        return f"止めた: {cwd} の属性に会話の id（company.session）が無く、印がこの会話の物かを待ち受けが見分けられない"
    return None


def _judge_or_unknown(cwd: str, attrs: deptattrs.Attrs, ports: Ports, judge: Judge, find: FindTalk) -> CompactJudged:
    """compact の費用の元が取れるかの判断（wake_compact.mark_judge の返す表）。判断できなければ worth が None の表。"""
    try:
        return judge(cwd, attrs, find(attrs.session, ports.env.get("HOME")))
    except Exception as e:   # 会社の形や記録が読めないなどで判断が落ちても、決められないときと同じく印を書く（計画の 4.2）
        return {"worth": None, "context": None, "spent": None, "compact_cost": None, "reason": None, "why": f"判断できない（{e}）"}


def _marked_said(judged: CompactJudged, focus: str) -> str:
    """区切りと印した後に、打った会話へ返す文。"""
    seen = ("compact の費用の元が取れると見たので" if judged["worth"]
            else f"compact の費用の元が取れるかを決められなかった（{judged['why']}）。決められないときは印を付けるので")
    return (f"{seen}、compact の区切りと印した。このターンの終わりに、窓の入力フィールドが空なら、機械がこの会話の窓に "
            f"{chat.COMPACT}{' ' + focus if focus else ''} を打ち、完了したら続きをさせる 1 行をこの会話に渡す（打てなかったときは、"
            "compact せずに訳を添えた 1 行を渡す）。ここでターンを終える。止まる前のフックは、このターンの終わりに結果報告を促さない。続きに要ることで、"
            "焦点に書けない長いものは、このターンを終える前にファイルに書いておく。人がこの会話に打つと印が外れる")
