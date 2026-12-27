"""結果報告（--deliver）が依頼元にどう届くか: 依頼元の会話・待ち受け・窓を探して届け方を 1 つに決め（find）、その届け方で知らせる
（Reach.tell）。届け方の種類と選ぶ順はこのファイルだけが知り、段を並べる delivers.py は、届け方を選り分けずに Reach を使う。
"""

from __future__ import annotations

import dataclasses
import typing

import config
import convos
import deliver_close
import deliver_target
import deptattrs
import inboxio
import posts
import roster
import wakemark
import wakenames
from nodes import deliver, wake
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, PaneId, SessionId
    from taskcore.logs import InboxDir
    from porttypes import Sessions
    from wiring import Ports
    from taskcore.wordtypes import DeliverStatus


# 届け方（Reach.way）
_HEARD = "heard"     # 依頼元の待ち受けが居る（かターンの終わりに張り直す）: ログの知らせを待ち受けが渡す
_LEFT = "left"       # 依頼元の会話が終わったか、待ち受けの張られない会話: 依頼元の名前に宛てた知らせをログに置いておく
_ROUTED = "routed"   # 依頼元の会話は生きているが待ち受けが居ない: --say と同じ道（posts.asker_route）で渡す
_OUTSIDE = "outside"   # 会話を持たない外の依頼元: 知らせを置かない
_LOST = "lost"       # 依頼元の名前が無く、知らせの宛先を作れない


@dataclasses.dataclass(frozen=True)
class Reach:
    """依頼元への届け方: 要約を置く受信箱 inbox、届け方の種類 way、知らせの宛先 to、依頼元の会話の id sid と窓 pane、届け方の説明 how。
    route・accounts・sessions は way が _ROUTED のときに会話を再開させるのに使う（asker_route の答えと、読んだアカウントと会話の一覧）。"""
    inbox: InboxDir
    way: str = _LOST
    to: str | None = None
    sid: SessionId | None = None
    pane: PaneId | None = None
    how: str | None = None
    route: posts.Route | None = None
    accounts: tuple[config.Account, ...] = ()
    sessions: Sessions | None = None

    @property
    def wake(self) -> str | None:
        """知らせを渡す待ち受けの宛先。知らせを置かない届け方なら None。"""
        return self.to if self.way in (_HEARD, _LEFT, _ROUTED) else None

    def plan(self) -> str | None:
        """--dry-run に出す、届け方の見立て。"""
        if self.way in (_HEARD, _OUTSIDE):
            return self.how
        if self.way == _ROUTED:
            assert self.route is not None   # _live が、道の先と一緒に選ぶ
            return f"{self.to} への知らせをログに置く（窓には打たない。待ち受けが居ないので、{posts.route_plan(self.route, self.pane)}）"
        return f"窓なし（{self.how}）" + (f"。{self.to} への知らせをログに置く" if self.way == _LEFT else "")

    def tell(self, ask_id: AskId | None, path: str, line: str, ports: Ports, notes: list[str]) -> tuple[DeliverStatus, str | None]:
        """受信箱に置いた要約 path を、会話に渡す 1 行 line で依頼元に知らせる。(ログの status, detail)。"""
        if self.way == _OUTSIDE:
            return deliver_close.OUTSIDE, self.how
        if self.way == _ROUTED:
            assert self.route is not None   # _live が、道の先と一緒に選ぶ
            return "sent", posts.post_to_asker(self.route, wake.Letter(ask_id, path, line), self.pane,
                                               convos.Talks(self.accounts, ports, self.sessions), notes)
        if self.way == _LOST:
            return "failed", self.how
        assert self.to is not None   # _HEARD と _LEFT は、宛先が決まったときだけ選ぶ
        deliver.log(self.inbox, wake.notice(self.to, "deliver", wake.Letter(ask_id, path, line), ports.now()))
        if self.way == _HEARD:
            return "sent", self.how
        return deliver_close.POSTED, f"{self.how}。{self.to} への知らせをログに置いた（依頼元の待ち受けが張られたら届く）"


def find(config_path: str | None, ports: Ports, attrs: deptattrs.Attrs, inbox: InboxDir | None, notes: list[str]) -> Reach | None:
    """依頼元（attrs の boss 一式。受信箱は inbox）への届け方 Reach を決める: 依頼元の待ち受けが居れば待ち受けに、居なければ会話の一覧と
    窓から決める（_survey）。決められなければ訳を出して None。一覧を読んで分かった注記は notes に足す。"""
    boss = attrs.boss
    if inboxio.is_outside(boss):   # 会話も待ち受けも探さず、知らせも置かない。依頼元が台帳を読みに来る（設計 docs/specs/2026-12-16-outside-requester-design.md の 4）
        if not inbox:
            print("\n".join(notes + ["止めた: 依頼元の受信箱が分からない（属性 company.boss-inbox が無い）"]))
            return None
        return Reach(inbox, _OUTSIDE, how=f"依頼元 {boss} は {chat.NAME} の会話を持たない外の依頼元なので、知らせを置かず、台帳の結果報告の行で返す"
                                          f"（依頼元は --todo {attrs.ask or '<タスク番号>'} --json か API で読む）")
    to, heard = convos.listener(inbox, inbox and convos.inbox_company(inbox, config.folder_of(config_path), ports.git), boss)
    if not heard and inbox and attrs.boss_session:
        # 依頼元の名前で待ち受けが引けない（前の版は会話の一覧の名前を依頼元に書いた。place_name）: 頼んだ会話の id で引く
        heard = wakemark.listening_session(inbox, attrs.boss_session)
        to = heard["names"][0] if heard else to
    if heard and inbox:
        # 依頼元の待ち受けが居る: herdr の窓を探さない（知らせはログの 1 行で届く）
        return Reach(inbox, _HEARD, to, attrs.boss_session, how=f"{to} の待ち受けが会話を再開させる")
    return _survey(config_path, ports, attrs, (inbox, to), notes)


def _survey(config_path: str | None, ports: Ports, attrs: deptattrs.Attrs, known: tuple[InboxDir | None, str | None], notes: list[str]) -> Reach | None:
    """依頼元の待ち受けが居ないとき（known は、分かっている依頼元の受信箱と宛先）: 会話の一覧と窓を読み、依頼元の会話・受信箱・窓を引いて、届け方を決める。決められなければ None。"""
    try:
        seen = roster.survey(config_path, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return None
    notes += seen.notes
    sid, entry = deliver_target.boss_session(attrs, seen.sessions)
    inbox, to = known
    if not inbox and entry and entry.get("cwd"):
        inbox = deliver.inbox_at(entry["cwd"], ports.git)
    if not inbox:
        print("\n".join(notes + ["止めた: 依頼元の受信箱が分からない（属性 company.boss-inbox が無く、依頼元の会話も一覧に見えない）"]))
        return None
    pane, how = deliver_target.boss_window(attrs, sid, entry, seen.panes, seen.companies)
    reach = Reach(inbox, to=to, sid=sid, pane=pane, how=how, accounts=seen.accounts, sessions=seen.sessions)
    living = any(s.get("sessionId") == sid and not chat.fallen(s) for items in seen.sessions.values() for s in items)
    company = convos.inbox_company(inbox, seen.settings, ports.git)
    names = convos.resting_listener(inbox, company, entry if living else None, ports)
    if names:
        # 依頼元の会話はターンの途中で、その場所に待ち受けの居た跡が在る: 人の文で始まったターンの途中で待ち受けが止まっているだけ。
        # 窓に打ち込まず（持ち主の入力に割り込む）、ログに置いてターンの終わりに張り直した待ち受けに渡させる（--ask・--note と
        # 同じ見分け。2026-10-20 に works-factory-co の工場窓口で、結果報告が持ち主の入力として窓に打ち込まれた）
        to = reach.to if reach.to in names else names[0]
        return dataclasses.replace(reach, way=_HEARD, to=to, pane=None, how=f"{to} の待ち受けがターンの終わりに渡す")
    if pane is None and attrs.boss and sid and not living:
        # 依頼元の会話が終わった（窓が無く、会話の一覧にも居ないか止まっている）: 依頼元の名前に宛てた知らせをログに置き、結果報告済みにする。
        # 会話が生きているときは _live（窓に打たず、依頼元の宛先へ知らせを置く）。待ち続けても終わった会話の窓は開かず、部署は次のタスクを受けられないまま止まる（2026-10-17 の点検。依頼元 my-notes-ad が終わり、
        # 順番待ちが 5 時間渡らなかった）。依頼元の名前の待ち受けが後で張られれば、ログの知らせで起きる
        return dataclasses.replace(reach, way=_LEFT, to=wakenames.address(company, attrs.boss))
    return _live(reach, posts.asker_route(sid, entry, seen.companies, ports))


def _live(reach: Reach, route: posts.Route | None) -> Reach:
    """依頼元の会話は生きているが、待ち受けが居ないときの届け方。route は、--say と同じ道の先（posts.asker_route の答え。無ければ None）。"""
    # 窓に打たず（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送って
    # ほしい」。タスク番号 9dccfe・d70b23・7714db）、--say と同じに依頼元の宛先へログの知らせを置き、待ち受けに渡させる（posts.handoff）
    # 知らせを置けば結果報告済みにする（--say と同じく、置いた知らせは後で張られる待ち受けが渡すので、渡し方〔戻す・起動し直す〕が
    # 今できなくても打ち直しは要らない。渡し方はログの detail に残る）。依頼元の名前も無いときだけ結果報告済みにしない
    if route:
        return dataclasses.replace(reach, way=_ROUTED, to=route.to, how=None, route=route)
    if reach.to:
        # 待ち受けの張られない会話（役の無い本社の会話・部署の一覧に見えない会話）: 依頼元の名前に宛てて置き、結果報告済みにする
        return dataclasses.replace(
            reach, way=_LEFT, how=f"依頼元の会話には待ち受けが張られない（役の無い本社の会話か、{term.NAME} の部署の一覧に見えない会話）" if reach.sid
            else "依頼元は会話でなく名前だけ（機械のツールの役か、開いていない窓口）なので、待ち受けが張られない")
    return dataclasses.replace(reach, how=f"{reach.how}。依頼元の名前（company.boss）も無いので、知らせの宛先を作れない")
