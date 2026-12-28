#!/usr/bin/env python3
"""立っている部署か窓口の会話を、入れ替えるために終える所と、終えた会話へ戻る手。--move（movelaunch）と、PR の部署の送り直し（catchups）が使う。
窓の前に何が居るときに何を打ち、裏の会話をどう止めるかは、ここだけが知る。新しい会話を起動する所は movelaunch が持つ。

- 部署（DeptTalk。裏の会話。claude --bg）: 窓の attach の画面をシェルに戻し（launch.to_shell）、会話を claude stop で止め、残った裏の Bash を
  止める。窓の前で部署自身の会話が裏でなく動いていれば（`claude --resume <id>` で開き直した形）、窓口と同じく /exit で終えてから止める。
  ほかの物が前に居て戻せなければ、前に居る物と窓で閉じる手を訳に出す（launch.front_note）。前で動く会話が部署の会話（属性
  company.session）でなければ、ターンの途中かを見る前に断り、予約させない（機械は閉じず、待ち受けも拾わない）。
- 本社の窓口（DeskTalk。持ち主の前で動く会話。--desk で名付けた物）: 窓の前の会話なら /exit、裏の会話を映す attach の画面なら部署と同じく
  画面を閉じて claude stop。会話がターンの途中（herdr の状態が working か blocked。下の 2 つの working を除く）か、窓の入力フィールドに字が在るときは /exit を打たない
  （ターンの途中に打った /exit はターンの終わりまで待ちの列に回り、起動し直さずに止まった後で効いて、窓口が消えたままになりうる。窓口が
  自分の番の中で打った --move）。

裏の処理（run_in_background の Bash・裏のサブエージェントなど）を残してターンを終えた部署の会話は、herdr が working と出してもターンの途中と
見ない（受信箱の控え wakestate.idle_wait）。裏の処理を残していなくても、画面の見立ての working がターンの後も出続けることがあるので、
Claude Code 自身の一覧がターンは終わったと言う会話（chat.turn_over）も、ターンの途中と見ない。裏の処理は新しい会話へ引き継げず、会話と一緒に止めるので、ターンの終わりから猶予
（wakestate.STOP_GRACE）の間は止めず（予約になり、待ち受け〔wake_check の _move〕が猶予まで待ってから移す）、過ぎれば裏の処理ごと止め、
止めた数を最初の文とログに書く（2026-12-11、my_notes の部署 1 つが 2026-12-09 から動く裏のサブエージェント 5 本を残し、予約のまま移らなかった）。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
import deptattrs  # noqa: E402
import gitx  # noqa: E402
import deliver_target  # noqa: E402
import movetext  # noqa: E402
import wakenames  # noqa: E402
import wakestate  # noqa: E402
import windows  # noqa: E402
from nodes import deliver, keys, launch, provision  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId, SessionId
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Mapping

    import config
    from talktypes import StoppedShells
    from companytypes import Department, DeptPane
    from movetypes import MovedCompany, StoppedPlace
    from porttypes import Place
    from waketypes import IdleWait
    from wiring import Ports

    Refusal = tuple[int, str]   # 終えられないときの (終了の値, 訳)


# 裏の会話が止まったのを会話の一覧で見る回数（1 回ごとに ports.pause）
STOP_LOOKS = 20
NO_SHELLS: StoppedShells = {}   # 裏の会話を止めていないときの、裏の Bash を止めた結果
BUSY = ("working", "blocked")   # herdr が会話がターンの途中（動いている・確かめの画面で待つ）と見る状態。/exit を打たない


@dataclasses.dataclass(frozen=True)
class Target:
    """会話を入れ替える部署か窓口。company は会社（name・root）、dept はその会社の部署の 1 行（tree.build の形。path・branch・attrs・
    panes・head_office）。部署の印はどれも、会社の代表の clone と部署の場所の組で書く。"""
    company: MovedCompany
    dept: Department

    @property
    def attrs(self) -> deptattrs.Attrs:
        return self.dept["attrs"]

    @property
    def root(self) -> str:
        """会社の代表の clone。"""
        return self.company["root"]

    @property
    def head(self) -> bool:
        """本社の窓口か（部署なら偽）。"""
        return bool(self.dept.get("head_office"))

    @property
    def kind(self) -> str:
        """人に見せる呼び名（窓口か部署）。"""
        return "窓口" if self.head else "部署"

    @property
    def where(self) -> str:
        """宛先の形の名前「会社/名前」（名前が無ければブランチ）。"""
        return f"{self.company['name']}/{self.attrs.name or self.dept['branch']}"

    @property
    def old(self) -> str | None:
        """今の会話のアカウントの名前（分からなければ None）。"""
        return self.attrs.account

    def inbox(self, ports: Ports) -> InboxDir:
        """会社の受信箱。"""
        common = ports.git.common_dir(self.root)
        assert common is not None   # root は会社の代表の clone なので、git の場所が在る
        return deliver.inbox_of(common)

    def mark(self, values: Mapping[str, str | None], ports: Ports) -> None:
        """部署の属性 company.* を書く（None は外す。provision.mark）。"""
        provision.mark(self.dept["path"], self.root, values, ports.git)


@dataclasses.dataclass(frozen=True)
class Ended:
    """会話を終えた結果。refused は終えられなかったときの (終了の値, 訳)（終えたら None）、exited は窓の前の会話を /exit で終えたか（戻し方が
    変わる。Talk.way_back）、shells は残った裏の Bash を止めた結果（ports.stop_shells。止めていなければ {}）。"""
    refused: Refusal | None
    exited: bool = False
    shells: StoppedShells | None = dataclasses.field(default_factory=lambda: NO_SHELLS)


@dataclasses.dataclass(frozen=True)
class _Talk:
    """終える会話 1 つ: 誰の会話か（target）、その会話のアカウント（config.Account。分からなければ None。どの置き場で止めるか）と、触る口。
    会話の居るペイン（pane）と裏の会話の id（job）の探し方は、部署（DeptTalk）と窓口（DeskTalk）で違う。"""
    target: Target
    account: config.Account | None
    ports: Ports

    if typing.TYPE_CHECKING:   # 実行時にも置くと、DeskTalk の同じ名前のフィールドの既定の値になる
        @property
        def pane(self) -> PaneId | None: ...

        @property
        def job(self) -> JobId | None: ...

    @property
    def _command(self) -> str | None:
        return self.account.command if self.account else None

    def way_back(self, exited: bool, sid: SessionId | None, fallback: str = chat.COMMAND) -> str:
        """終えた会話へ戻るコマンド。/exit で終えた会話（exited）は --resume <sid>、止めた裏の会話は attach（裏の会話は止めても記録が残り、
        前の続きから戻る）。fallback は、前のアカウントが分からないときに --resume を付けるコマンド。"""
        if exited:
            return f"{self._command or fallback} --resume {sid}"
        assert self.job is not None   # /exit で終えていない会話は、止めたか attach で映している裏の会話なので、id が在る
        return chat.attach_command(self._command, self.job)

    def _type_exit(self) -> str | None:
        """窓の前の会話に /exit を打つ（打つ字の控えを属性に残してから）。終えたら None、ほかは訳。"""
        sid = self.target.attrs.session
        assert self.pane is not None   # 窓の前の会話を見つけてから呼ぶ
        return keys.exit_talk(self.pane, self.ports.term, self.ports.pause,
                              lambda text: self.target.mark({wakenames.TYPED: wakenames.typed_mark(sid, text)}, self.ports))

    def _stop_job(self) -> tuple[str | None, StoppedShells | None]:
        """裏の会話 job（短い id）を止め、止まるのを待ち、残った裏の Bash を止める。(止められない訳か None, 裏の Bash を止めた結果
        〔ports.stop_shells〕)。部署と、裏の会話を attach で映している窓口が使う。"""
        ports, job = self.ports, self.job
        assert job is not None   # 裏の会話の id が在るときだけ呼ぶ
        folder = self.account.config_dir if self.account else None
        ok, said = ports.stop_session(folder, job)
        if not ok:
            return f"前の会話 {job} を止められない（{said}）", NO_SHELLS
        for _ in range(STOP_LOOKS):
            try:
                items = ports.list_sessions(folder)
            except chat.Error:
                break
            if not any(chat.same_talk(s, (self.target.attrs.session, job)) and not chat.finished(s)
                       for s in items):
                break
            ports.pause()
        # 会話を止めた後に止める（先に止めると、終わった知らせで前の会話のターンが始まる）
        return None, ports.stop_shells(job)

    def exit_held(self, idle: IdleWait | None = None) -> Refusal | None:
        """窓の前の会話に /exit を打つ前の見直し。打ってよければ None、ほかは (終了の値, 訳)。今は打たない（_held。ターンの途中か人の打ちかけの字）
        なら NOT_NOW、窓を読めなければ 1。機械が打って入力フィールドに残ったコマンド（wakenames.own_typed）は Ctrl+U で消してから見直す
        （後ろに /exit を続けて打たない）。idle は部署の会話が裏の処理を残してターンを終えた控え（_held。窓口は渡さない）。"""
        pane, ports, kind = self.pane, self.ports, self.target.kind
        assert pane is not None   # 窓の前の会話を見つけてから呼ぶ
        try:
            held = self._held(pane, f"{chat.EXIT} を打たない", idle)
            box = None if held else chat.typed(ports.term.read(pane, 40, ansi=True))
            if wakenames.own_typed(box, self.target.attrs):
                box = keys.wipe_box(pane, ports.term, ports.pause)
            if box:   # 読み直す間に人が打ち足したか、消えなかった
                held = f"{kind}の窓 {pane} の入力フィールドに字（「{box[:20]}」）が在るので{chat.EXIT} を打たない（持ち主が打ちかけの字を消さない）"
        except term.Error as e:
            return 1, f"{kind}の窓 {pane} を読めない（{e}）"
        return (wakenames.NOT_NOW, held) if held else None

    def _turn_over(self) -> bool:
        """この会話がターンを終えて裏の処理も残していないと、Claude Code 自身の一覧が言うか（chat.turn_over）。"""
        folder = self.account.config_dir if self.account else None
        return chat.turn_over(lambda: self.ports.list_sessions(folder), self.target.attrs.session)

    def _held(self, pane: PaneId, act: str, idle: IdleWait | None) -> str | None:
        """窓の会話がターンの途中（herdr の状態が working か blocked）か、入力フィールドに人の打ちかけの字（薄字の候補と、機械が打って
        送られずに残ったコマンド〔wakenames.own_typed〕は数えない）が在れば、今は止めない訳（act は、しない事の字）。ほかは None。
        窓を読めなければ term.Error。idle は、会話が裏の処理を残してターンを終えた控え（wakestate.idle_wait）。herdr は裏の処理が動く間、
        ターンを終えた会話も working と出すので、控えが在れば working をターンの途中と見ない（2026-12-11 の my_notes の部署 1 つは、2026-12-09 から動く
        裏のサブエージェント 5 本を残してターンを終えたまま working と出て、--move の予約がいつまでも移らなかった）。控えが無くても、
        Claude Code 自身の一覧がターンは終わったと言えば（chat.turn_over）、working をターンの途中と見ない。"""
        ports, kind = self.ports, self.target.kind
        status = ports.term.agent(pane).get("agent_status")
        if status in BUSY and not (status == "working" and (idle or self._turn_over())):
            return f"{kind}の会話がターンの途中（{status}）なので{act}"
        box = chat.typed(ports.term.read(pane, 40, ansi=True))
        if box and not wakenames.own_typed(box, self.target.attrs):
            return f"{kind}の窓 {pane} の入力フィールドに字（「{box[:20]}」）が在るので{act}（持ち主が打ちかけの字を消さない）"
        return None


@dataclasses.dataclass(frozen=True)
class DeptTalk(_Talk):
    """部署の裏の会話。pane は部署の窓（作業場の初めのペイン。無ければ None）。"""

    @property
    def pane(self) -> PaneId | None:
        return next((p["pane_id"] for p in self.target.dept["panes"]), None)

    @property
    def job(self) -> JobId | None:
        attrs = self.target.attrs
        if attrs.job or not attrs.session:
            return attrs.job
        try:
            items = self.ports.list_sessions(self.account.config_dir if self.account else None, include_done=True)   # 止めた後も同じ id を返す
        except chat.Error:   # 一覧を読めなければ、会話の id の頭から作る
            items = []
        return chat.attach_id(next((x for x in items if x.get("sessionId") == attrs.session), None), attrs.session)

    def idle(self) -> IdleWait | None:
        """部署の会話が裏の処理を残してターンを終えた控え（wakestate.idle_wait）か None。読めなければ None（herdr の状態だけで見る）。"""
        target, ports = self.target, self.ports
        try:
            common, place = ports.git.common_dir(target.root), ports.git.git_dir(target.dept["path"])
            return wakestate.idle_wait(deliver.inbox_of(common), place, target.attrs.session) if common and place else None
        except (gitx.GitError, OSError, TypeError):
            return None

    def stop(self, limited: bool = False, idle: IdleWait | None = None) -> Ended:
        """部署の裏の会話を止める（窓をシェルに戻し〔_clear_window〕、会話を止め、止まるのを待ち、残った裏の Bash を止める）。Ended。
        limited は使用上限で止まった会話か（待っても動かないので、ターンの途中かを見ない）、idle は会話が裏の処理を残してターンを終えた
        控え（idle の返り値）。"""
        if idle and not limited and self.ports.now() - idle["at"] < wakestate.STOP_GRACE:
            # 裏の処理は新しい会話へ引き継げないので、会話と一緒に止める。ターンの終わりから猶予の間は止めず
            # （予約になり、待ち受けが猶予の後に移す。wake_check の _move）、過ぎたら裏の処理ごと止める（終わらない裏の処理で移せなくならない）
            return Ended((wakenames.NOT_NOW, f"部署の会話は裏の処理を残してターンを終えているので、裏の処理が終わるか、ターンの終わりから "
                                             f"{wakestate.STOP_GRACE // 60} 分たつまで止めない"))
        kept = self._not_now(limited, idle)
        if kept:
            return Ended(kept)
        cleared, exited = self._clear_window(idle) if self.pane else (None, False)
        if cleared:
            return Ended(cleared, exited)
        stuck, shells = self._stop_job() if self.job else (None, NO_SHELLS)
        return Ended((1, stuck) if stuck else None, exited, shells)

    def _not_now(self, limited: bool, idle: IdleWait | None) -> Refusal | None:
        """部署の窓の前を閉じる前の見直し。閉じてよければ None、ほかは (終了の値, 訳)。前の会話が部署の会話でなければ 1（_foreign_front）、
        ターンの途中か打ちかけの字が在れば NOT_NOW（予約になる）。"""
        # 窓の前の会話が部署の会話でなければ、ターンの途中かを見る前に断る（予約しない）。機械はその会話を閉じず、その会話の待ち受けも
        # 予約を拾わないので、予約すると「ターンの終わりに移す」が嘘になる（2026-12-21、my_notes の部署 ABCD で持ち主が 2 度待った）
        foreign = self._foreign_front() if self.pane else None
        if foreign:
            return 1, foreign
        window = deliver_target.window(self.target.dept)
        if not window or limited:
            return None   # 使用上限で止まった会話は、待っても動かないので移す
        # 部署の窓で持ち主と話す会話（社長室など）を、ターンの途中や打ちかけの字の上から止めない（窓口の /exit と同じ守り）
        try:
            held = self._held(window, "止めない", idle)
        except term.Error as e:
            return 1, f"部署の窓 {window} を読めない（{e}）"
        return (wakenames.NOT_NOW, held) if held else None

    def _clear_window(self, idle: IdleWait | None) -> tuple[Refusal | None, bool]:
        """部署の窓の前をシェルに戻す。(戻せなければ (終了の値, 言葉)・戻したら None, 前の会話を /exit で終えたか)。前が裏の会話を開いた
        attach なら閉じ（launch.to_shell）、前で部署自身の会話が裏でなく動いていれば（_own_talk）、窓口と同じく /exit を打って終える。
        後の claude stop は、裏の会話が無ければ
        止まったとみなす（chat.stop_session）。2026-12-09 に arsenal で、VM が落ちて裏の処理が消えた部署を、ほかの会話が窓に
        `claude --resume <id>` で手で開き直した後、--move が attach の画面だけを閉じに行き、4 回続けて移せなかった。idle は会話が裏の処理を
        残してターンを終えた控え（idle の返り値。_held が working をターンの途中と見ない）。"""
        pane, h = self.pane, self.ports.term
        assert pane is not None   # 部署の窓が在るときだけ呼ぶ
        try:
            kind, commands = launch.front_kind(pane, h)
        except term.Error as e:
            return (1, f"部署の窓 {pane} を読めない（{e}）"), False
        if kind == launch.TALK and _own_talk(self.target.dept, pane, commands):
            held = self.exit_held(idle)
            if held:
                return held, False
            stuck = self._type_exit()
            return ((1, f"部署の窓 {pane} の前の会話を終えられない（{stuck}）") if stuck else None), True
        if not launch.to_shell(pane, h, self.ports.pause):
            return (1, f"部署の窓 {pane} をシェルに戻せない（{launch.front_note(pane, h)}）"), False
        return None, False

    def _foreign_front(self) -> str | None:
        """部署の窓の前で、部署の会話でない会話（_own_talk が偽）が動いていれば、移せない訳と窓で閉じる手（launch.front_note）。ほかは None。
        窓を読めなければ、読めない訳（_clear_window と同じく止める）。"""
        pane, h = self.pane, self.ports.term
        assert pane is not None   # 部署の窓が在るときだけ呼ぶ
        try:
            kind, commands = launch.front_kind(pane, h)
        except term.Error as e:
            return f"部署の窓 {pane} を読めない（{e}）"
        if kind != launch.TALK or _own_talk(self.target.dept, pane, commands):
            return None
        return (f"部署の窓 {pane} の前で動く会話は、部署の会話（属性 company.session の {self.target.attrs.session or '-'}）でないので、"
                f"機械は閉じない（{launch.front_note(pane, h)}）")

    def bring_back(self, exited: bool, attrs: deptattrs.Attrs) -> str | None:
        """止めた会話を、部署の窓に戻す（/exit で終えた裏でない会話は、裏の会話が無いので attach では戻らず、窓口と同じく --resume で戻す）。
        attrs は止めた後に読み直した属性。戻れば None、ほかは訳。"""
        sid = attrs.session
        if self.pane and exited and sid:
            return launch.bring_back(self.pane, self.way_back(True, sid), self.ports.term)
        if self.pane and self.job:
            return launch.bring_back(self.pane, self.way_back(False, sid), self.ports.term)
        return "戻す窓か会話の id が無い"


def _own_talk(dept: Department, pane: PaneId, commands: Iterable[str]) -> bool:
    """窓の前で動く会話が、部署自身の会話か（herdr がそのペインに見る会話の id か、前で動くコマンドの語〔`--resume=<id>` の形は = の後〕が、
    属性の会話の id か短い id と同じ）。字の一部が重なるだけでは見なさない。ほかの会話（持ち主が窓で開いた別の会話など）は終えない。"""
    ids = {x for x in (dept["attrs"].session, dept["attrs"].job) if x}
    seen = next((p.get("agent_session") for p in dept["panes"] if p.get("pane_id") == pane), None)
    words = {w.split("=")[-1] for c in commands for w in c.split()}
    return bool(ids) and (seen in ids or bool(words & ids))


@dataclasses.dataclass(frozen=True)
class DeskTalk(_Talk):
    """本社の窓口の会話。job は裏の会話（attach の画面で窓に映す）ならその短い id（手前の会話か、一覧に見えなければ None）、pane は会話の居る
    ペイン（分からなければ None）。find_desk が探して作り、target の属性の会話の id（company.session）は、空なら一覧から補ってある。"""
    job: JobId | None
    pane: PaneId | None

    def cannot_end(self) -> str | None:
        """窓口の会話を終えに行けない訳（居るペインか、終えた後に戻る会話の id が分からない）。行けるなら None。"""
        if self.pane is None:
            return self._no_pane()
        if not self.target.attrs.session:
            return ("窓口の会話の id が分からないので終えない（新しい会話が起動しなかったときに、前の会話へ戻せない。属性 company.session が空で、"
                    "会話の処理 company.pid から会話の一覧でも引けない。窓口の会話の中で --desk を打ち直してから打ち直す）")
        return None

    def _no_pane(self) -> str:
        """窓口の会話の居るペインが分からないときの言葉。"""
        if self.job:
            return (f"窓口の会話の居るペインが分からない（窓口は裏の会話 {self.job} で、それを開いた attach の画面がどのペインにも無い。"
                    f"本社の窓で `{self.way_back(False, None)}` を打って開いてから打ち直す）")
        return ("窓口の会話の居るペインが分からない（--desk が書いた会話の処理 company.pid が前に居るペインも、会話の印が属性の会話 "
                "company.session のペインも無い。窓口の会話の中で --desk を打ち直してから打ち直す）")

    def end(self) -> Ended:
        """窓口の会話を終えて、窓をシェルに戻す。Ended。窓が裏の会話 job を開いた attach の画面なら、部署と同じく画面を閉じて会話を止める
        （/exit は attach だけを閉じ、会話が残る）。ほかは /exit を打つ。"""
        pane, ports = self.pane, self.ports
        assert pane is not None   # cannot_end が、居るペインの分からない会話を先に断る
        try:
            attached = bool(self.job and windows.holds_talk(ports.term.front_processes(pane), (), {self.job}))
        except term.Error as e:
            return self._ended(f"窓 {pane} を読めない（{e}）")
        if not attached:
            return self._ended(self._type_exit(), exited=True)
        if not launch.to_shell(pane, ports.term, ports.pause):
            return self._ended(f"窓 {pane} をシェルに戻せない（{launch.front_note(pane, ports.term)}）")
        stuck, shells = self._stop_job()
        if stuck:
            launch.bring_back(pane, self.way_back(False, None), ports.term)   # 会話は生きているので、閉じた画面だけを戻す
        return self._ended(stuck, shells=shells)

    @staticmethod
    def _ended(stuck: str | None, exited: bool = False, shells: StoppedShells | None = NO_SHELLS) -> Ended:
        return Ended((1, f"窓口の会話を終えられない（{stuck}）") if stuck else None, exited, shells)


def find_desk(target: Target, account: config.Account | None, ports: Ports) -> DeskTalk:
    """窓口の会話（DeskTalk）を探す。account は窓口の今の会話のアカウント（分からなければ None）。"""
    session, job = _desk_ids(target.attrs, account, ports)
    known = dataclasses.replace(target, dept={**target.dept, "attrs": target.attrs.over({"session": session})})
    return DeskTalk(known, account, ports, job, _desk_pane(known.dept, ports, job))


def _desk_ids(attrs: deptattrs.Attrs, account: config.Account | None, ports: Ports) -> tuple[SessionId | None, JobId | None]:
    """窓口の会話の (会話の id, 裏の会話ならその短い id)。分からない物は None。会話の id は属性 company.session で、空なら、--desk が書いた会話の
    処理（company.pid）の会話を一覧から引く。属性 company.job は、手前で開き直した後も前の値のまま残りうるので見ない。"""
    try:
        items = ports.list_sessions(account.config_dir if account else None)
    except chat.Error:
        items = []
    session = attrs.session or next((s.get("sessionId") for s in items if attrs.pid and str(s.get("pid")) == attrs.pid), None)
    return session, next((chat.attach_id(s) for s in items if s.get("kind") == "background" and chat.same_talk(s, (session,))), None)


def _desk_pane(dept: Department, ports: Ports, job: JobId | None) -> PaneId | None:
    """窓口の会話の居るペイン。--desk が書いた会話の処理（company.pid）か、その裏の会話 job を開いた attach（窓の前に居るのは attach の処理で、
    company.pid の処理は裏に居る）が前に居るペイン（windows.holds_talk）を先に見て、無ければ herdr の
    会話の印（agent_session）が属性の会話の id（company.session）のペイン。印は、そのペインで前に動いた会話の id のまま残ることがある
    （2026-12-09 に my_notes の窓口で、VM が落ちた後に素の claude で起動して中で前の会話を戻した窓の印が、落ちる前の会話の id のまま
    残り、--move が窓を見つけられなかった）ので、窓口が裏の会話なら印では探さない（印の残る窓で動くほかの会話に /exit を打たない）。
    前のプロセスを読めないペインは飛ばす。"""
    pid = str(dept["attrs"].pid or "")
    if pid.isdigit() or job:
        for p in dept["panes"]:
            try:
                if windows.holds_talk(ports.term.front_processes(p["pane_id"]), {int(pid)} if pid.isdigit() else (), {job} if job else ()):
                    return p["pane_id"]
            except term.Error:  # noqa: S112 前のプロセスを読めないペインは飛ばし、ほかのペインと会話の印で探す
                continue
    sid = None if job else dept["attrs"].session
    return next((p["pane_id"] for p in dept["panes"] if sid and p.get("agent_session") == sid), None)


def stop_talk(cfg: config.Config, root: str, place: Place | StoppedPlace, ports: Ports) -> str | None:
    """代表の clone root の、PR の部署（place。provision の場所の 1 件）の裏の会話を、--move と同じ手（DeptTalk.stop）で止め、属性の会話の id を消す。
    送り直し（catchups._end_old）が、新しい会話を立てる前に呼ぶ。止めたら None、止められなければ訳。前は窓に /exit を打って終えて
    いたが、attach の窓では打てず（/exit は attach だけを閉じる）、送り直しが止まった（タスク 957fdb）。"""
    attrs = ports.attrs(place["path"])
    account = next((x for x in cfg.accounts if x.name == attrs.account), None)
    try:
        panes: list[DeptPane] = [x for x in ports.term.panes() if place.get("workspace") and x.get("workspace_id") == place["workspace"]]
    except term.Error as e:
        return f"部署の窓を読めない（{e}）"
    # 会社の木を読まずに、止めるのに要る物だけを引いたので、会社の名前はフォルダの名前で、会話の一覧から決まる物（state など）は空のまま
    target = Target({"root": root, "name": os.path.basename(os.path.normpath(root))},
                    {"path": place["path"], "branch": place.get("branch"), "head_office": False, "workspace": place.get("workspace"),
                     "state": "no_session", "session": None, "sessions": 0, "talk_gone": False, "panes": panes, "attrs": attrs,
                     "role": attrs.role, "seat": None, "account": attrs.account, "name": attrs.name, "boss": attrs.boss})
    ended = DeptTalk(target, account, ports).stop()
    if ended.refused:
        return ended.refused[1]
    said = movetext.shells_said(ended.shells).strip()
    if (ended.shells or {}).get("left"):
        # 新しい会話を同じ作業場に立てない。シェルが終わって子だけが残ると、打ち直しは目印で見つけられないので、人が確かめる
        return said + "終わったのを確かめてから打ち直す"
    if said:
        print(f"注記: {place.get('branch') or place['path']}: {said}")
    try:
        target.mark({"session": None, "job": None}, ports)
    except (gitx.GitError, OSError) as e:
        return f"止めた会話の id を属性から消せない（{e}）"
    return None
