"""部署の会話と待ち受けの様子を見て、止まった会話を起動し直す部品。頼む（askflow.py）・知らせる（says.py）・催促する（nudges.py）・
結果報告する（delivers.py）・部署を移す（movelaunch.py・movehold.py）の流れが共に使う。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import typing

import deptattrs
import gitx
from kit import filex, timex
import roster
import rolelaunch
import deliver_target
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, launch, provision, sync, tree, wake
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, PaneId, SessionId
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Mapping, Sequence
    from companytypes import Department
    from gittypes import Git
    from movetypes import SeenDept
    from porttypes import AgentStatus, Session, Sessions
    from waketypes import WakeMark
    from wiring import Ports
    import config


def account_of(dept: Department, accounts_: Sequence[config.Account]) -> config.Account | None:
    """部署の属性のアカウント（company.account）の設定。無ければ、アカウントが 1 つだけならそれ、ほかは None。"""
    return next((x for x in accounts_ if x.name == dept["attrs"].account), accounts_[0] if len(accounts_) == 1 else None)


@dataclasses.dataclass(frozen=True)
class Talks:
    """部署の会話を見て、窓へ戻すのに要る物（会社を見渡した回〔roster.survey〕ごとに 1 組）。accounts はアカウントの並び、ports は外への口、
    sessions は読んだ会話の一覧（無ければ None）、source は部署の会社の代表の clone（閉じた作業場を開き直すのに使う。None なら開き直さない）。"""
    accounts: Sequence[config.Account]
    ports: Ports
    sessions: Sessions | None = None
    source: str | None = None


def talk_status(dept: Department, pane: PaneId, talks: Talks) -> AgentStatus | None:
    """部署か窓口の会話の居る窓 pane の状態（herdr の状態を、Claude Code 自身の一覧と突き合わせて読む。chat.talk_status）。窓を読めなければ
    term.Error。"""
    acc = account_of(dept, talks.accounts)
    return chat.talk_status(talks.ports.term.agent(pane).get("agent_status"),
                            lambda: talks.ports.list_sessions(acc.config_dir if acc else None), dept["attrs"].session)


@dataclasses.dataclass(frozen=True)
class _Return:
    """部署の会話を窓へ戻す 1 回（revive）が、段をまたいで使う物。dept は部署、full は戻す会話の長い id、found はその id を属性でなく
    会話の一覧から決めたか（戻ったら属性に書き戻す）、talks は会話を見る物。"""
    dept: Department
    full: SessionId
    found: bool
    talks: Talks

    @property
    def account(self) -> config.Account | None:
        return account_of(self.dept, self.talks.accounts)

    @property
    def command(self) -> str:
        """アカウントのコマンド（アカウントが分からなければ既定の物）。"""
        return self.account.command if self.account else chat.COMMAND


# 落ちた部署の会話を attach で戻した後、窓に会話が出るのを見る回数（1 回ごとに ports.pause）
REVIVE_LOOKS = 20


# attach の画面が終わったときに Claude Code がペインに出す行（「Session cb2d81c3 has exited.」。2.1.301 で見た）
EXITED = re.compile(r"Session \S+ has exited\.")


def inbox_company(inbox: InboxDir, settings: str | None, g: Git = gitx) -> str:
    """受信箱の在る会社の名前（宛先の「会社/名前」の会社。待ち受けと同じ読み方）。"""
    root = gitx.root_of(deliver.common_of_inbox(inbox))
    return tree.company_name(root, tree.read_info(root, settings, g))


def listener(inbox: InboxDir | None, company_name: str | None, name: str | None) -> tuple[str | None, WakeMark | None]:
    """宛先「会社/名前」の待ち受けの (宛先, 印)。名前が無いか、待ち受けが居なければ (宛先か None, None)。"""
    if not (inbox and company_name and name):
        return None, None
    to = wakenames.address(company_name, name)
    return to, wakemark.listening(inbox, to)


def resting_listener(inbox: InboxDir | None, company_name: str | None, entry: Session | None, ports: Ports) -> list[str]:
    """会話の一覧の 1 件 entry の依頼元の会話が、ターンの途中（status が busy か waiting。chat.MID_TURN）で待ち受けが止まっているだけなら、ターンの終わりに
    張り直す待ち受けが受ける宛先の並び（wake_hook.plan と同じ作り方）。ほかは []。見るのは、会話の作業フォルダに待ち受けの居た跡
    （wakestate.has_history）が在り、その場所の属性の会話がこの会話であること（plan は属性の会話でない会話には待ち受けを張らない。本社の
    窓口でないほかの会話のタスクを、窓口の待ち受けに宛てない）。跡の無い場所はフックの無い前の版の会話で、--deliver は asker_route の宛先にログの知らせを置く（窓には打たない）。"""
    cwd = entry.get("cwd") if entry else None
    if not (inbox and company_name and entry and cwd and entry.get("status") in chat.MID_TURN):
        return []
    place = ports.git.git_dir(cwd)
    if not (place and wakestate.has_history(inbox, place)):
        return []
    attrs = ports.attrs(cwd)
    if not attrs.role or attrs.session != entry.get("sessionId"):
        return []
    return wakenames.addresses(company_name, attrs, gitx.former_names(attrs))


def own_place(ports: Ports, cwd: str) -> tuple[str, str | None]:
    """場所に結び付く口（--deliver・--wait・--rest・--compact・--done と --ask の --forward）が読む部署の場所と、読み替えたときの
    注記（読み替えなければ None）の対。打った場所（cwd）の属性の会話（company.session）が打った会話でなく、同じリポジトリの作業場の
    うち 1 つだけの部署の属性の会話が打った会話なら、その場所に読み替える。部署の会話がシェルで本社（代表の clone）などへ移って打つと、
    そこの部署の属性（受けたタスク company.ask）を読み、別の部署のタスクを閉じようとした（2026-10-20、my_notes の社長室が本社で
    --deliver を打ち、段取りが回して閉じたタスク 1a800c で止まった。渡された問い 2a4396 を返せなかった。タスク番号 7d7f41）。打った会話が
    分からない・打った場所の会話と同じ・どの部署の会話でもない（/clear の直後で待ち受けがまだ書き直していないなど）なら、打った場所のまま。"""
    sid = chat.session_of(ports.env)
    try:
        attrs = ports.attrs(cwd)
        common = ports.git.common_dir(cwd)
        if not sid or attrs.session == sid or not common:
            return cwd, None
        here = ports.git.toplevel(cwd) or cwd
        others = [(e["path"], ports.attrs(e["path"])) for e in ports.git.listed_worktrees(gitx.root_of(common))
                  if os.path.normpath(e["path"]) != os.path.normpath(here)]
    except (gitx.GitError, OSError):
        return cwd, None
    found = [(path, x) for path, x in others if x.role and x.session == sid]
    if len(found) != 1:
        return cwd, None
    (path, mine), = found
    return path, (f"注記: 打った場所 {here} の部署（{attrs.name or '-'}）の会話はこの会話でないので、この会話の部署"
                  f"（{mine.name or '-'}）の場所 {path} で読む")


def live_window(dept: SeenDept, ports: Ports) -> PaneId | None:
    """部署の窓（会話の居るペイン）か None。herdr はペインの会話の印を、attach の画面が終わってシェルに戻った後も残すので、
    印だけでは落ちた会話を見分けられない（まっさらな環境での 6 回目の試しの 1）。前に居るのがシェルなら（macOS・Linux）、
    画面の終わりに「Session … has exited.」が出ていれば（Windows を含む。Windows は前のプロセスを見る口が当てにならない）、
    会話は居ないと見る。"""
    pane = deliver_target.window(dept)
    if pane is None:
        return None
    if dept.get("state") in chat.FALLEN:
        # 会話の一覧が止まったと言う。裏の処理が止まった後も、窓の attach が「Waking session …」のまま前に残る（Linux で見た。
        # まっさらな環境での 7 回目の試しの 2）ので、窓の前のプロセスだけでは見分けられない
        return None
    try:
        if os.name != "nt" and ports.term.shell_in_front(pane):
            return None
        tail = ports.term.read(pane, 6)
    except term.Error:
        return pane   # 確かめられないときは、居ると見て今までどおり（打ち込んで会話を乱さない側）
    lines = [x for x in (tail or "").splitlines() if x.strip()]
    if lines and EXITED.search("\n".join(lines[-3:])):
        return None
    return pane


def talk_away(dept: SeenDept, ports: Ports) -> bool:
    """部署の窓（herdr のペイン）は在るのに、そこに会話が居ない（live_window と同じ見分け）か。窓の無い部署と本社（窓口は手前の会話で、
    attach では戻らない）は偽。--tree の「窓 あり」と、引数なしの dispatch・--nudge の言葉に、会話が落ちたままなのを出すのに使う
    （2026-11-01 に example-app で、PC の再起動で窓がシェルだけになった結果報告済みの部署が「終わった … 窓 あり」と出続けた。タスク番号 29b389）。"""
    if dept.get("head_office") or not dept.get("panes"):
        return False
    try:
        return live_window(dept, ports) is None
    except term.Error:
        return False   # 窓を読めないときは、居ると見て今までどおりに出す


def revive(dept: Department, talks: Talks) -> tuple[PaneId | None, str]:
    """部署の窓に会話が居ない（PC やサーバーの再起動で attach の窓が落ちたなど）とき、部署の会話の id（属性の物、無ければ会話の一覧の
    部署の場所の裏の会話。roster.talk_id に会話の一覧だけを渡す）で、部署のペインに
    `<アカウントのコマンド> attach <id>` を打ち、窓に会話が戻るのを見る。裏の会話は落ちても記録が残り、attach で前の続きから
    戻る（まっさらな環境での 5 回目の試しの 1。Windows で確かめた）。(戻ったペインか None, 言葉)。
    attach が裏の会話を見つけない（VM や PC が落ちて、裏の会話の一覧から消えた）ときは、同じ会話を裏の会話として続けさせてから
    attach し直す（_resume_background）。手で `claude --resume` を打って窓の前の会話にすると、部署の扱い（--move・--retire）から外れる
    （2026-12-09 に arsenal の部署で、--move が 4 回移せなかった）。"""
    full, found = roster.talk_id(dept, sessions=talks.sessions)
    if not full:
        return None, "部署の属性に会話の id（company.session）が無く、会話の一覧にも部署の場所の裏の会話が無いので戻せない（部署を立て直す）"
    if found:
        # 属性に会話の id が無く、会話の一覧の部署の場所の裏の会話で決めた（roster.talk_id）: その会話で戻し、戻ったら属性に書き戻す
        dept = {**dept, "attrs": dept["attrs"].over(found)}
    acc = account_of(dept, talks.accounts)
    sid = job_id(dept, full, talks.sessions)
    command = chat.attach_command(acc.command if acc else None, sid)
    dept, pane, why = _shell_pane(dept, talks)
    if pane is None:
        return None, f"部署の会話を戻せなかった（{why}）。部署の作業場のペインで {command} を打って戻す"
    back = _Return(dept, full, bool(found), talks)
    got = launch.attach({"account": {"command": back.command}}, pane, sid, talks.ports.term)
    if got["status"] != "attached":
        return None, f"部署の会話を戻せなかった（{got['detail']}）。部署のペイン {pane} で {command} を打って戻す"
    return _seen_back(back, pane, command)


def _seen_back(back: _Return, pane: PaneId, command: str) -> tuple[PaneId | None, str]:
    """attach を打った後の窓を見て、revive が返す (戻ったペインか None, 言葉)。"""
    ports = back.talks.ports
    if _came_back(pane, ports):
        said = f"部署の窓に会話が居なかったので、ペイン {pane} で {command} を打って戻した"
        if back.found:
            said += _mark_back(back)
        return pane, said
    if _job_unknown(pane, ports):
        return _resume_background(back, pane)
    return None, _not_back(pane, command, ports)


def _job_unknown(pane: PaneId, ports: Ports) -> bool:
    """attach を打った窓に、裏の会話が見つからないという断り（chat.no_session）が出て、シェルに戻っているか。"""
    try:
        return chat.no_session(ports.term.read(pane, 6)) and (os.name == "nt" or ports.term.shell_in_front(pane))
    except term.Error:
        return False


def _running_elsewhere(acc: config.Account | None, full: SessionId, ports: Ports) -> str | None:
    """部署の会話 full（長い id）が、裏の会話の一覧に無いのにほかで動いているなら（手で別の窓に `claude --resume` で開いた形）、
    裏で続けさせない訳。会話の一覧に出ない会話は見分けられない。"""
    try:
        running = next((x for x in ports.list_sessions(acc.config_dir if acc else None)
                        if x.get("sessionId") == full and not chat.finished(x)), None)
    except chat.Error:
        return None
    if not running:
        return None
    return (f"部署の会話 {full} は裏の会話の一覧に無いが、ほかで動いている（処理 {running.get('pid') or running.get('id') or '-'}）ので、"
                        f"裏で続けさせない（2 つ目の写しを立てない）。その会話を {chat.EXIT} で閉じてから打ち直す")


def _launched_flags(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> rolelaunch.Flags:
    """部署を立てたときの model と effort（属性 company.launched）。effort の inherit は、立てたときと同じ解き方で、打った会話の effort
    〔chat.effort_of〕に解く。値は戻すコマンドを打った会話の物で、立てたときの依頼元の値とは違いうる。分からなければ None（旗を付けない）。"""
    try:
        got = json.loads(attrs.launched or "{}")
    except ValueError:
        got = {}
    launched = got if isinstance(got, dict) else {}
    effort = launched.get("effort")
    return rolelaunch.Flags(launched.get("model"), chat.effort_of(env) if effort == rolelaunch.INHERIT else effort)


def _resume_background(back: _Return, pane: PaneId) -> tuple[PaneId | None, str]:
    """裏の会話の一覧から消えた部署の会話を、`<アカウントのコマンド> --bg --resume <長い id>` で同じ id のまま裏で続けさせ
    （最初の文は付けない。会話は手の空いたまま居て、始まりの待ち受けが渡す）、attach で窓に出す。名前・設定（部署の作業場の .git の
    場所に書いた役の設定、無ければ部署の既定）・model・effort（_launched_flags）は、部署を立てたときと同じ。(戻ったペインか None, 言葉)。
    同じ id の会話がほかで動いていれば（_running_elsewhere）、--bg --resume は 2 つ目の写しを起動する（`claude --help` の --bg）ので打たない。
    裏の会話の一覧から消えても、会話の記録が残っていれば同じ短い id で戻る（2026-12-09 に 2.1.340 で、claude rm で一覧から外した
    会話で確かめた。attach は「No session matching」と断り、--bg --resume の後の attach で戻った）。"""
    dept, full, ports, command = back.dept, back.full, back.talks.ports, back.command
    a = dept["attrs"]
    busy = _running_elsewhere(back.account, full, ports)
    if busy:
        return None, busy
    model, effort = _launched_flags(a, ports.env)
    try:
        folder = ports.git.git_dir(dept["path"])
        assert folder is not None   # 属性（git の設定）を読めた部署の作業場
        own = os.path.join(folder, rolelaunch.SETTINGS_FILE)
    except (gitx.GitError, OSError):
        own = ""
    settings = own if own and os.path.isfile(own) else ports.department_settings()
    name = a.name or os.path.basename(dept["path"])
    talk = launch.Talk(name, settings, model=model, effort=effort, resume=full)
    got = launch.start_background({"account": {"command": command}}, pane, talk, ports.term, launch.Shell(pause=ports.pause))
    resumed = f"{command} --bg --resume {full}"
    if got["status"] != "sent" or got["detail"]:   # sent でも、打ち込んだ後のペインを読めなければ、前に何が居るか分からないので attach を打たない
        end = "起動したかを確かめられなかった" if got["status"] == "sent" else "起動できなかった"
        return None, f"部署の裏の会話が一覧に無く、ペイン {pane} で {resumed} を打ったが{end}（{got['detail'] or got['status']}）"
    sid = chat.attach_id(None, full)
    assert sid is not None   # full が在れば、その頭から作る
    shown = launch.attach({"account": {"command": command}}, pane, sid, ports.term)
    if shown["status"] != "attached" or not _came_back(pane, ports):
        return None, _not_back(pane, chat.attach_command(command, sid), ports)
    said = f"部署の裏の会話が一覧に無かったので、ペイン {pane} で {resumed} を打って裏で続けさせ、attach で戻した"
    return pane, said + (_mark_back(back) if back.found else "")


def job_id(dept: Department, full: SessionId, sessions_: Sessions | None) -> JobId:
    """部署の会話 full の裏の会話の短い id（attach と stop に渡す物）。"""
    entry = next((x for items in (sessions_ or {}).values() for x in items if x.get("sessionId") == full), None)
    # attach は短い id で打つ（部署を立てるときと同じ）。一覧に無ければ属性の短い id（company.job。/clear で会話の id が変わっても
    # 変わらない）
    job = dept["attrs"].job
    if job and not entry:
        return job
    sid = chat.attach_id(entry, full)
    assert sid is not None   # full が在れば、その頭から作る
    return sid


def _shell_pane(dept: Department, talks: Talks) -> tuple[Department, PaneId | None, str]:
    """attach を打つ、前にシェルが居る部署のペイン。(部署〔作業場を開き直したらペインを差し替えた物〕, ペインか None, 無いときの訳)。"""
    ports = talks.ports
    try:
        if not dept["panes"] and talks.source:
            # ペインを閉じると部署の作業場も閉じる。開き直し、新しいペインのシェルで attach を打つ
            dept = _reopen(dept, talks)
        pane = next((p["pane_id"] for p in dept["panes"] if ports.term.shell_in_front(p["pane_id"])), None)
        if pane is None:
            # 止まった attach が窓の前に残っていれば Ctrl+Z（2.1.302 からは続けて Esc）でシェルに戻し、シェルに戻るのを見る
            for p in dept["panes"]:
                if launch.to_shell(p["pane_id"], ports.term, ports.pause, REVIVE_LOOKS):
                    pane = p["pane_id"]
                    break
    except term.Error as e:
        return dept, None, str(e)
    why = f"部署の作業場が {term.NAME} に開いていない" if not dept["panes"] else "部署のペインの前にシェルが居ない"
    return dept, pane, why


def _reopen(dept: Department, talks: Talks) -> Department:
    """閉じた部署の作業場を開き直し、新しいペインに名前と札を付けて、シェルが前に出るのを待つ。開けば、ペインを差し替えた部署を返す。"""
    ports = talks.ports
    assert talks.source is not None   # 呼ぶ側（_shell_pane）が確かめた
    fresh, ws = provision.reopen(talks.source, dept["path"], dept["attrs"].name or os.path.basename(dept["path"]), ports.term)
    if fresh:
        dept = {**dept, "panes": [{"pane_id": fresh, "label": None, "agent": None, "agent_status": None, "agent_session": None}]}
        # 開き直したペインにも、部署の名前・表示名・札を --sync と同じに付ける。開き直した作業場は新しいので、印も付け直す
        sync.apply([sync.op(fresh, dept["attrs"], len(talks.accounts) > 1)], ports.term)
        if ws:
            sync.apply_workspaces([sync.kind_op(ws, dept.get("seat"))], ports.term)
        for _ in range(REVIVE_LOOKS):
            if ports.term.shell_in_front(fresh):
                break
            ports.pause()
    return dept


def _came_back(pane: PaneId, ports: Ports) -> bool:
    """attach を打った後、窓に会話が戻ったか（REVIVE_LOOKS 回まで、ports.pause ごとに見る）。"""
    for look in range(REVIVE_LOOKS):
        ports.pause()
        try:
            screen = ports.term.read(pane, 6)
            alive = ports.term.agent(pane).get("agent") and not EXITED.search(screen or "") \
                and not chat.no_session(screen) and (os.name == "nt" or not ports.term.shell_in_front(pane))
        except term.Error:
            alive = False
        if alive:
            return True
    return False


def _mark_back(back: _Return) -> str:
    """会話の一覧から選んで戻した会話を部署の属性に書き戻し、言葉に足す一言を返す。"""
    # 会話の一覧から選んだ会話が窓に戻ったのを見てから、属性に書き戻す（外れた会話を属性に残さない）
    dept, ports = back.dept, back.talks.ports
    try:
        source = back.talks.source
        if not source:
            common = ports.git.common_dir(dept["path"])
            assert common is not None   # 属性（git の設定）を読めた部署の作業場
            source = gitx.root_of(common)
        provision.mark(dept["path"], source,
                       {k: dept["attrs"].value(k) for k in ("session", "job", "account")}, ports.git)
        return "（属性に会話の id が無かったので、会話の一覧の部署の場所の会話で戻し、属性に書き戻した）"
    except (gitx.GitError, OSError) as e:
        return f"（会話の一覧の部署の場所の会話で戻したが、属性に書き戻せなかった: {e}）"


def _not_back(pane: PaneId, command: str, ports: Ports) -> str:
    """attach を打っても窓に会話が戻らなかったときの言葉（端末に貼り付けの印が残っていれば、その直し方）。"""
    try:
        screen = ports.term.read(pane, 6)
    except term.Error:
        screen = ""
    if "00~" in screen:
        # attach の画面を強く終わらせると、窓の端末に貼り付けの印（ESC[200~）が残り、打ったコマンドの前後に 00~ と 01~ が付いて
        # 届く（まっさらな環境での 7 回目の試しの 4。macOS で見た）。dispatch の打つ字も同じ道を通るので、ここでは直せない
        return (f"ペイン {pane} の端末に貼り付けの印が残っていて、{command} が崩れて届いた（画面に 00~ が出ている）。"
                f"部署の窓で reset を打って端末を戻してから、--ask を打ち直す")
    return f"ペイン {pane} で {command} を打ったが、窓に会話が戻らない（画面を見て、会話が戻ったら --ask を打ち直す）"


def dept_talk(dept: Department, items: Iterable[Session]) -> Session | None:
    """会話の一覧から部署の会話の 1 件。属性の会話の id（company.session）の物、無ければ部署の場所に居る裏の会話が 1 つだけならそれ。
    部署の会話で /clear を打つと会話の id が変わり、属性の id は古いまま残る（2026-10-16 の試しの部署で、属性と一覧の id が違った）。"""
    full = dept["attrs"].session
    mine = next((x for x in items if full and x.get("sessionId") == full), None)
    if mine:
        return mine
    here = [x for x in items if x.get("kind") == "background" and not chat.finished(x)
            and x.get("cwd") and filex.same(x["cwd"], dept["path"])]
    return here[0] if len(here) == 1 else None


class _BusyCheck:
    """部署の会話がターンの途中かを見る関数（busy_check が作る）。found は最後に見つけた会話の id、waiting は確かめの画面で人の答えを
    待っているか。"""

    def __init__(self, dept: Department, folder: str | None, ports: Ports) -> None:
        self._dept, self._folder, self._ports = dept, folder, ports
        self.found: str | None = None
        self.waiting = False

    def __call__(self) -> bool:
        self.waiting = False   # 一覧を読めない回に、前の回の印を残さない
        try:
            items = self._ports.list_sessions(self._folder)
        except chat.Error:
            return False
        talk = dept_talk(self._dept, items)
        if not talk:
            return False
        self.found = talk.get("sessionId")
        self.waiting = talk.get("status") == chat.WAITING
        return talk.get("status") in chat.MID_TURN


def busy_check(dept: Department, accounts_: Sequence[config.Account], ports: Ports) -> _BusyCheck:
    """部署の会話がターンの途中（会話の一覧の status が busy か waiting。chat.MID_TURN）かを見る関数。裏で起動し直す前に、ターンが始まっていないかの見直しに使う（restart_quiet）。
    見つけた会話の id を関数の found に、確かめの画面で人の答えを待っている（waiting）かを waiting に残す（属性の id が古ければ、
    タスクの属性と一緒に書き直す）。"""
    acc = account_of(dept, accounts_)
    return _BusyCheck(dept, acc.config_dir if acc else None, ports)


def nudge_line(held: str, boss: str | None, now: float | None = None, fell: bool = True) -> str:
    """戻した部署に、落ちる前のタスクの結果報告を促す 1 行。頭に時刻を入れて、前に送った促しと字を分ける（届いたかの確かめが、画面に
    残った前の促しを今の促しと見誤らないように）。fell が偽なら、落ちていない手の空いた会話への促し（nudge_idle）で、「落ちて戻った」と
    書かない。"""
    stamp = timex.local(now, "%H:%M:%S") if now else ""
    how = "落ちて戻った" if fell else "手が空いたまま"
    return (f"再開の知らせです{f'（{stamp}）' if stamp else ''}: この会話は{how}。タスク番号 {held}（{boss or '依頼元'} から）のタスクをまだ結果報告していない。"
            "完了していれば要約を結果報告のコマンド（--deliver）で返し、途中なら続けてから返す。")


def start_reading(spot: wakequeue.Spot, notes: list[str]) -> None:
    """ログに知らせを足す前に、その場所の待ち受けの読んだ所が無ければ今の終わりを書く（wakestate.start_at_end。初めての待ち受けが、
    足した知らせを取りこぼさない）。書けなければ notes に訳を足す。"""
    try:
        wakestate.start_at_end(spot.inbox, spot.place)
    except OSError as e:
        notes.append(f"作業場に待ち受けの読んだ所を書けなかった（{e}）。知らせはログに置くが、初めての待ち受けは渡さないことがある")


def nudge_notice(dept: Department, to: str | None, dest_inbox: InboxDir, ports: Ports, fell: bool = True) -> list[str]:
    """窓に会話が居ない部署を attach で戻す前に、結果報告していないタスクが在れば、結果報告を促す 1 行（nudge_line）をログの知らせ（kind say）で
    置く。戻った会話の始まりの待ち受けが渡し、会話を再開させる（前は戻した窓に直に打っていた。タスク番号 9dccfe・d70b23）。回答待ち（--wait）の
    タスクは促さない（待つと決めたタスクを急かす）。fell は nudge_line へ渡す（落ちていない会話への促しなら偽）。出す注記の並び。"""
    held = wake.pending(dept["attrs"])
    if not held or dept["attrs"].waiting == held:
        return []
    if not to:   # 部署の名前（company.name）が無い: 待ち受けの宛先が作れず、置いても誰も読まない
        return [f"部署の名前（company.name）が無いので、タスク番号 {held} の結果報告を促す 1 行をログに置けない（戻った会話で続きを頼む）"]
    notes: list[str] = []
    place = ports.git.git_dir(dept["path"])
    assert place is not None   # 属性（git の設定）を読めた部署の作業場
    start_reading(wakequeue.Spot(dest_inbox, place), notes)
    deliver.log(dest_inbox, wake.notice(to, wake.SAY, wake.Letter(held, None, nudge_line(held, dept["attrs"].boss, ports.now(), fell)), ports.now()))
    return notes + [f"タスク番号 {held} の結果報告を促す 1 行をログに置いた（戻った会話の始まりの待ち受けが渡す）"]
