"""窓口（持ち主と話す会話）が持ち主と話している間かの見分け talking と、話が途切れたら、話の間に届いて待たせた物が在ることを 1 度知らせる口
Pause（pause_for が作る。待ち受けが wake.watch の idle に渡す）。

窓口は、話している間に届いたタスクと結果報告を、話の一区切りまで待たせてよい。その間、Stop フック（stops.stop_reason）は差し戻しも
止まった知らせも出さない。持ち主が黙って離れるとターンを始める物が無いので、最後の発言から PAUSE 秒で、待ち受けが窓口のターンを始める。
知らせたターンの終わりは話の外なので、残した物が在れば Stop フックがふだんどおり差し戻す。

話の間かは、会話の記録の、人が打った文の時刻だけで決め、1 つの話に 1 度だけなのも、最後の人の文より後に知らせの行が在るかで決める。印も控えも
書かない（書くと、印を外し忘れた会話が差し戻されなくなる）。origin を
書かない版の Claude Code の記録では、いつも話の外と見る（差し戻しはふだんどおり）。タスク 3ec479。
"""

from __future__ import annotations

import dataclasses
import os
import time
import typing

import deptattrs
import gitx
import placeattrs
import wakenames
from kit import filex
from ports import chat_talk

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from porttypes import Payload
    from taskcore.viewtypes import LogRow
    from wakestate import Turn
    from waketypes import WakePlan

PAUSE = 30 * 60.0   # 持ち主の最後の発言から、話が途切れたと見るまでの秒（my_notes の役「相談」の本文の「30 minutes or more」と同じ）
SETTLE = 30.0       # 話の途切れより後に終わったターンで、Stop フックの差し戻しが会話を再開させるのを待つ秒（wake_warm.LATE_WAIT と同じ）
SHOWN = 10          # 知らせの文に並べる、話の間に渡した知らせの数の上限（残りは件数とログの場所だけを書く）


@dataclasses.dataclass(frozen=True)
class Talk:
    """持ち主との一続きの話: 初めの発言の時刻 since・最後の発言の時刻 last・その話の途切れをもう知らせたか told。"""

    since: float
    last: float
    told: bool = False

    @property
    def end(self) -> float:
        """話が途切れたと見る時刻。"""
        return self.last + PAUSE

    def on(self, now: float) -> bool:
        """時刻 now に、まだ話の間か。"""
        return now < self.end


def talk_of(times: list[float], told: bool = False) -> Talk | None:
    """人の文の時刻の並び（古い順）の、最後の一続きの話（間が PAUSE より短い発言の並び）。並びが空なら None。told は Talk の told。"""
    if not times:
        return None
    since = times[-1]
    for at in reversed(times):
        if since - at >= PAUSE:
            break
        since = at
    return Talk(since, times[-1], told)


def desk_talk(payload: Payload, cwd: str, attrs: deptattrs.Attrs) -> Talk | None:
    """場所 cwd の会話が窓口なら、持ち主との最後の話。窓口でない（部署）・会話の記録に人の文が無いなら None。"""
    from nodes import provision
    path = chat_talk.transcript(payload)
    if not path or not attrs.role or not provision.desk_seat(gitx.git_dir(cwd), gitx.common_dir(cwd), attrs):
        return None
    return talk_of(*chat_talk.human_times(path, wakenames.PAUSED))


def talking(payload: Payload, cwd: str, attrs: deptattrs.Attrs, now: Callable[[], float] = time.time) -> bool:
    """窓口が持ち主と話している間か（最後の発言から PAUSE 秒たっていない）。部署ではいつも偽。"""
    talk = desk_talk(payload, cwd, attrs)
    return talk is not None and talk.on(now())


def _arrived(got: WakePlan, rows: list[LogRow], talk: Talk) -> list[LogRow]:
    """待ち受けがこの会話に、話 talk の間（初めの発言から、途切れたと見る時刻まで）に渡した知らせ（結果報告・足し・--say）の行の並び
    （渡した印 wake.TOLD の行から引く）。"""
    from nodes import wake
    names = set(got["names"])
    told = {i for r in rows if r.get("kind") == wake.TOLD and talk.since <= (r.get("at") or 0) < talk.end and names & set(r.get("names") or [])
            for i in r.get("ids") or []}
    last = {(r.get("kind"), r.get("id")): r for r in rows if r.get("id") in told and wake.mine(r, names) and r.get("kind") != wake.QUEUED}
    return list(last.values())   # 送り直した結果報告（--again）は同じ番号なので、最後の 1 通だけ


def held_text(turn: Turn, attrs: deptattrs.Attrs, talk: Talk, late: bool = False) -> str | None:
    """話 talk の間に届いて待たせた物を並べた、窓口に知らせる文。待たせた物が無ければ None。並べるのは、結果報告していないタスク・回した先から
    戻って依頼元へ返していない結果と、話の間に渡した知らせ。知らせは、窓口がもう済ませたかをログから見分けられないので、済んだ物は飛ばすよう
    書く。late は、ターンが終わったのが話の途切れより後か。そのときは初めの 2 つを並べない（そのターンの終わりに Stop フックが差し戻している）。"""
    import installed
    import relays
    from nodes import deliver, wake
    got = turn.got
    owed = relays.relays_owed(got["inbox"], attrs, gitx.toplevel(got["cwd"]) or got["cwd"])
    back = {r.get("child") for r in owed}
    arrived = [r for r in _arrived(got, deliver.records(got["inbox"]), talk) if r.get("id") not in back]
    # 窓口だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    # terms: english-begin
    lines = []
    if not late and deliver.stop_verdict(turn.payload, attrs, 0, installed.RUN):
        lines.append(f"- ask {attrs.ask} is not delivered yet (its text: {os.path.join(attrs.boss_inbox or got['inbox'], f'{attrs.ask}-ask.md')})")
    lines += [] if late else relays.relay_lines(owed, installed.RUN)
    lines += [f"- {r.get('kind')} {r.get('id')}: {r.get('file') or ' '.join(str(r.get('text') or '').split())[:200]}" for r in arrived[-SHOWN:]]
    if len(arrived) > SHOWN:
        lines.append(f"- and {len(arrived) - SHOWN} earlier notices (rows of kind {wake.TOLD} in {os.path.join(got['inbox'], wakenames.LOG)})")
    if not lines:
        return None
    return (f"{wakenames.PAUSED} (more than {int(PAUSE // 60)} minutes since their last message). These arrived during the talk. Handle now what "
            "you held back, as your role text says for a pause, and skip what you already handled:\n" + "\n".join(lines))
    # terms: english-end


class Pause:
    """話が途切れたら、窓口の会話に待たせた物（held_text）を 1 度だけ知らせる口（wake.watch の idle）。知らせるのは、話が途切れたと見る時刻
    （ターンの終わりがそれより後なら、SETTLE 秒後）の周。張った時から会話が再開していれば（wakestate.turned）何もしない（そのターンの
    終わりの待ち受けが決め直す。持ち主が話を続けていれば、その発言から数え直す）。待たせた物が無ければ知らせない。"""

    def __init__(self, turn: Turn, talk: Talk, path: str, sight: placeattrs.Sight = placeattrs.Sight()) -> None:
        self.turn, self.talk, self.path, self.sight = turn, talk, path, sight
        now = sight.now()
        self.late, self.done = not talk.on(now), False
        self.due = now + SETTLE if self.late else talk.end
        self.pos = os.path.getsize(path)

    def __call__(self) -> str | None:
        if self.done or self.sight.now() < self.due:
            return None
        self.done = True
        import wakestate   # 待ち受けだけが使う（Stop フックが読む物を増やさない）
        try:
            if wakestate.turned(self.path, self.pos)[0]:
                return None
            return held_text(self.turn, self.sight.attrs_of(self.turn.got["cwd"]), self.talk, self.late)
        except Exception as e:  # 知らせを作れなくても待ち受けは止めない（止めると順番待ちを渡す者が居なくなる）。訳は待ち受けの出力に残す
            filex.warn(f"注記: 持ち主との話が途切れたことを窓口に知らせられない（{type(e).__name__}: {e}）")
            return None


def pause_for(turn: Turn, sight: placeattrs.Sight = placeattrs.Sight()) -> Pause | None:
    """この待ち受けが話の途切れを知らせるなら Pause。窓口でないか、最後の話の途切れをもう知らせていれば None。話の途切れより後に終わったターン
    （30 分をまたいだターン）でも作る。フックの出来事は見ない（話の間に compact や起動し直しで始まった会話でも、続きの話として数える）。"""
    got, path = turn.got, chat_talk.transcript(turn.payload)
    talk = desk_talk(turn.payload, got["cwd"], sight.attrs_of(got["cwd"]))
    return Pause(turn, talk, path, sight) if path and talk is not None and not talk.told else None
