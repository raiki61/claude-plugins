"""受信箱のログに置いた知らせが、宛先の会話へどう渡るか。窓には打たず、待ち受けに渡させ、待ち受けが居なければ張られる形にする（handoff）。
依頼元の会話への宛て方（asker_route・post_to_asker）と、宛先の名前だけから届ける口（tell）も持つ。知らせる（says.py）・結果報告する
（deliver_reach.py）・催促する（nudges.py）・持ち主の答えを届ける（boardsettle.py）の流れが共に使う。知らせの文と、会社の足しのゲートは持たない。

says.py から分けた（渡し方の決めごとを 1 か所に隠す。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import dataclasses
import os
import typing

import convos
import deliver_target
import gitx
import roster
import shaperole
import unstick
import wakemark
import wakenames
import wakequeue
from nodes import deliver, wake
from ports import term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from taskcore.logs import InboxDir
    from taskcore.wordtypes import ToldStatus
    from collections.abc import Sequence
    from companytypes import Company, Department
    from porttypes import Session
    from waketypes import WakeMark
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Caller:
    """コマンドを打った場所。会社と部署を見渡して宛先を引く（roster.survey・find_place）のに要る物で、外への口 ports・打った作業
    フォルダ cwd・dispatch の設定のファイル config（None なら既定）。"""
    ports: Ports
    cwd: str
    config: str | None = None


@dataclasses.dataclass(frozen=True)
class Route:
    """知らせを置く部署。company と dept は会社と部署の 1 行（tree.build の物）、to は待ち受けの宛先（「会社/名前」）、spot は順番待ちの置き場。"""
    company: Company
    dept: Department
    to: str
    spot: wakequeue.Spot


def find(seen: roster.Survey, to: str, caller: Caller) -> tuple[Company, Department]:
    """見渡した会社と部署 seen（roster.survey の答え）から、打った場所 caller で宛てた to の (会社, 場所の 1 行)。引き方は roster.find_place。
    当たらなければ deliver_target.DeliverError。"""
    ports = caller.ports
    common = ports.git.common_dir(caller.cwd)
    book = deliver_target.Book(seen.companies, gitx.root_of(common) if common else None, shaperole.current_role(seen.settings, ports.git))
    return roster.find_place(book, to, seen.cfg, ports)


def handoff(dept: Department, heard: WakeMark | None, pane: PaneId | None, spot: wakequeue.Spot, talks: convos.Talks) -> str:
    """ログに置いた --say の知らせが、どう渡るか（ログの detail と画面に出す言葉）。窓には打たない。
    - 待ち受けが居れば、待ち受けが渡す。
    - 窓口（本社の手前の会話）は、ターンの終わりに張られる待ち受けが渡す（裏で起動し直せない）。席の会話がもう居なければ、そうは
      ならないので、vacant_desk の言葉（席に付いていない会話を再開させる待ち受けが居るか、窓に打たずに済ませる手）を返す。
    - 部署で窓に会話が居なければ、attach で戻し（revive）、戻った会話の始まりの待ち受けが渡す。
    - 部署の会話がターンの途中なら、ターンの終わりの待ち受けが渡す。手が空いていれば、裏の会話を止めて attach で起動し直し
      （restart_quiet）、戻った会話の始まりの待ち受けが渡す。起動し直せない訳が在れば、その訳と、次のターンの終わりに渡ることを返す。"""
    if heard:
        return "待ち受けが渡す"
    if dept.get("head_office"):
        vacant = unstick.vacant_desk(dept, pane, spot)
        return f"待ち受けが居ない。{vacant}" if vacant else \
            "待ち受けが居ない。窓口は手前の会話なので裏で起動し直さず、窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        back, said = convos.revive(dept, talks)
        return f"窓に会話が居なかった。{said}" + ("。戻った会話の始まりに待ち受けが渡す" if back else "。会話が戻れば、その始まりに待ち受けが渡す")
    try:
        status = convos.talk_status(dept, pane, talks)
    except term.Error:
        status = None
    if status in ("working", "blocked"):
        return "部署の会話がターンの途中なので、ターンの終わりの待ち受けが渡す"
    said, back = unstick.restart_quiet(dept, spot, talks)
    return said if back else f"{said}。知らせはログに置いたので、部署の会話の次のターンの終わりに待ち受けが渡す"


def asker_route(sid: SessionId | None, entry: Session | None, companies: Sequence[Company] | None, ports: Ports) -> Route | None:
    """待ち受けの居ない、生きた依頼元の会話（--deliver の依頼元）へ知らせを置く先（Route）か None。
    依頼元の会話は、部署の属性の会話（company.session）が sid の部署（本社の窓口を含む）か、会話の一覧の作業フォルダ（entry の cwd）の
    部署（本社は除く。本社には窓口のほかの会話も居る）で引く。宛先は「会社/名前」。役の無い場所・名前の無い部署・1 つに決まらないときは
    None（待ち受けが張られない）。"""
    hits = [(c, d) for c in companies or () for d in c["departments"] if sid and d["attrs"].session == sid]
    cwd = (entry or {}).get("cwd")
    if not hits and cwd:
        here = os.path.realpath(cwd)
        hits = [(c, d) for c in companies or () for d in c["departments"]
                if not d.get("head_office") and (here + os.sep).startswith(os.path.realpath(d["path"]) + os.sep)]   # 作業場の中のフォルダの会話も
    if len(hits) != 1:
        return None
    company, dept = hits[0]
    common, place = ports.git.common_dir(company["root"]), ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (common and place and attrs.role and attrs.name):
        return None
    return Route(company, dept, wakenames.address(company["name"], attrs.name), wakequeue.Spot(deliver.inbox_of(common), place))


def route_plan(route: Route, pane: PaneId | None) -> str:
    """asker_route の先へ置いた知らせが、どう渡るかの見立て（--deliver --dry-run の言葉。handoff と同じ分け方）。"""
    if route.dept.get("head_office"):
        return unstick.vacant_desk(route.dept, pane, route.spot) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居なければ attach で戻し、戻った会話の始まりの待ち受けが渡す"
    return "ターンの途中ならターンの終わりの待ち受けが渡し、手が空いていれば裏の会話を起動し直して、始まりの待ち受けが渡す"


def post_to_asker(route: Route, letter: wake.Letter, pane: PaneId | None, talks: convos.Talks, notes: list[str]) -> str:
    """待ち受けの居ない依頼元の会話（asker_route）へ、結果報告の知らせをログに置き、--say と同じに待ち受けに渡させる（handoff。
    窓には打たない。タスク番号 7714db）。ログの detail に書く言葉を返す。"""
    dept, spot, ports = route.dept, route.spot, talks.ports
    convos.start_reading(spot, notes)
    deliver.log(spot.inbox, wake.notice(route.to, "deliver", letter, ports.now()))
    heard = wakemark.listening(spot.inbox, route.to)   # 依頼元の名前（company.boss）と違う宛先の待ち受けが居れば、起動し直さない
    if not (heard or dept.get("head_office")):
        pane = convos.live_window(dept, ports)   # 依頼元の窓（boss_window）は印だけで選ぶので、落ちた会話を見分け直す
    return handoff(dept, heard, pane, spot, dataclasses.replace(talks, source=route.company["root"]))


def tell(to: str, inbox: InboxDir, letter: wake.Letter, caller: Caller, notes: list[str]) -> tuple[ToldStatus, str]:
    """宛先 to（「会社/名前」）の受信箱 inbox のログに知らせ letter（kind note）を置き、--say と同じに待ち受けに渡させる（handoff。窓には
    打たない）。宛先の会話を引けなければ、知らせをログに置くだけにする（その宛先の待ち受けが張られたら届く。--deliver の依頼元の会話が
    終わったときと同じ）。(ログの status〔noticed か posted〕, detail)。--settle --answer が、持ち主の答えを結果報告の受け手へ届けるのに使う。"""
    ports = caller.ports
    notice = wake.notice(to, wake.NOTE, letter, ports.now())
    if wakemark.listening(inbox, to):
        deliver.log(inbox, notice)
        return "noticed", "待ち受けが渡す"
    try:
        seen = roster.survey(caller.config, ports)
        company, dept = find(seen, to, caller)
    except (term.Error, deliver_target.DeliverError) as e:
        deliver.log(inbox, notice)
        return "posted", f"宛先の会話を引けない（{e}）。知らせをログに置いた（{to} の待ち受けが張られたら届く）"
    notes += seen.notes
    place_dir = ports.git.git_dir(dept["path"])
    if not place_dir:
        deliver.log(inbox, notice)
        return "posted", f"{to} の作業場の git の場所を引けない。知らせをログに置いた（{to} の待ち受けが張られたら届く）"
    spot = wakequeue.Spot(inbox, place_dir)
    convos.start_reading(spot, notes)
    deliver.log(inbox, notice)
    pane = convos.live_window(dept, ports)
    return "noticed", handoff(dept, None, pane, spot, convos.Talks(seen.accounts, ports, seen.sessions, company["root"]))


def how_handed(heard: WakeMark | None, dept: Department, pane: PaneId | None, spot: wakequeue.Spot) -> str:
    """--dry-run に出す、知らせがどう渡るかの言葉。"""
    if heard:
        return "待ち受けが渡す"
    if dept.get("head_office"):
        return unstick.vacant_desk(dept, pane, spot) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居ないので、attach で戻した会話の始まりに待ち受けが渡す"
    return "ターンの終わりの待ち受けが渡す（手が空いた部署の会話は裏で起動し直す）"
