#!/usr/bin/env python3
"""組み直しの流れ（入口の dispatch.py --reorg）。部署の属性（正本）を付け替え、herdr の表示をその部署の分だけ付け直す。

dispatch.py の流れの続きで、ノード（nodes/provision.py の mark・nodes/sync.py）を呼ぶ順をここが持つ。ほかの部署と dispatch.py を
同時に直すので、ぶつかりを減らすために別のファイルにした（askflow.py・landing.py と同じ）。

--reorg（reorg）: 今いる部署（属性 company.role の在る worktree）の名前・役・always か tmp か・依頼元を付け替える。
本社の窓口の名付け（--desk）は desks が持ち、属性を書いて表示を付け直し、報告する所（write）を共に使う。

どちらも、名前を替えたら前の名前を属性 company.former-names（JSON の並び）に足す。--land・--ask は前の名前でも部署を引く
（gitx.former_names）。属性を書いた後に、その場所の分だけ --sync と同じ物（ペインの名前・表示名・題名・札と作業場の名前）を付け直す。
会話の名前（Claude Code の /rename）は外から替える口が無いので替えず、会話の中で打つ /rename を出す。
"""

from __future__ import annotations

import dataclasses
import json
import os
import typing

from kit import filex
from kit.outcome import Refused
import config
import deptattrs
import gitx
from ports import chat, term
import roleload
import roleseat
import roster
from nodes import provision, role, sync, tree

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Mapping
    from companytypes import Company, Role, Shape
    from gittypes import Git
    from wiring import Ports


def renamed(attrs: deptattrs.Attrs, new_name: str | None, also: Iterable[str | None] = ()) -> str | None:
    """名前を替えるときに書く former-names の値（JSON の並び。前の名前と also の名前を足し、新しい名前は外す）。足す物が無ければ None。
    今の値が読めなければ gitx.AttrError（読めないまま空として上書きすると、前の名前で宛てたタスクが届かなくなる）。"""
    old = attrs.name
    if (not new_name or new_name == old) and not any(also):
        return None   # 足す物が無いときは前の名前を読まない（読めない値でも、名前を替えない --desk・--reorg を止めない）
    held = gitx.former_names(attrs, strict=True)
    extra = [n for n in also if n and n not in (new_name, old) and n not in held]
    if (not new_name or new_name == old) and not extra:
        return None
    names = [n for n in held + ([old] if old else []) + extra if n != new_name]
    return json.dumps(list(dict.fromkeys(names)), ensure_ascii=False)


def name_clash(companies: Iterable[Company], place: str, name: str, g: Git) -> str | None:
    """同じ会社のほかの場所が同じ名前（今の名前か、--handover で継いだ名前）を持っていれば、その場所の字。宛先が 1 つに決まらなくなるので
    止める（継いだ名前を本社の --desk が名乗ると、前の名前で宛てたタスクと結果報告の返し先が、継いだ部署でなく本社に当たる）。ほかの会社の
    同じ名前は「会社/名前」で分けられるので止めない（--task と同じ。0.48.0）。"""
    here = os.path.realpath(g.common_dir(place) or place)
    for c in companies:
        if os.path.realpath(g.common_dir(c["root"]) or c["root"]) != here:
            continue
        for d in c["departments"]:
            if not filex.same(d["path"], place) and (d["attrs"].name == name or name in gitx.inherited_names(d["attrs"])):
                return f"{c['name']}/{d['branch'] or d['path']}"
    return None


def _resync(a: argparse.Namespace, ports: Ports, place: str, notes: list[str]) -> list[str]:
    """その場所の分だけ、herdr の表示を属性から付け直す（--sync と同じ部品）。出す行の並び。"""
    try:
        _, accounts_, _, _, companies, _, more = roster.survey(a.config, ports)
        workspaces_ = ports.term.workspaces()
    except term.Error as e:
        return [f"{term.NAME} を読めないので表示を付け直せなかった（{e}）。{term.NAME} が戻ったら --sync を打つ"]
    notes += more
    mine: list[Company] = [{**c, "departments": [d for d in c["departments"] if filex.same(d["path"], place)]} for c in companies]
    ops, why = sync.plan(mine, len(accounts_) > 1)
    ws_ops = sync.workspace_ops(mine, workspaces_)
    done = sync.apply_workspaces(ws_ops, ports.term) + sync.apply(ops, ports.term)
    lines = [sync.workspace_line(o) for o in ws_ops] + [f"ペイン {o['pane']}: 名前 {o['label'] or 'そのまま'}" for o in ops]
    out = why + [f"- {line}  {r['status']}" + (f"（{r['detail']}）" if r["detail"] else "") for line, r in zip(lines, done)]
    return out or [f"{term.NAME} の表示は付け直す物が無かった"]


@dataclasses.dataclass(frozen=True)
class Rewrite:
    """付け替え 1 件: どの場所（place。元の clone は root）の属性を、今の値（before）から何に書き替えるか（changes。None は消す）。"""
    place: str
    root: str
    before: deptattrs.Attrs
    changes: Mapping[str, str | None]

    def lines(self) -> list[str]:
        """今の値と違う属性の行の並び。"""
        return [f"- company.{k}: {self.before.value(k) or '-'} → {v or '（消す）'}" for k, v in self.changes.items() if self.before.value(k) != v]


@dataclasses.dataclass(frozen=True)
class Report:
    """付け替えの報告の、書いた結果のほかの字: 見出し（head）・前に出す注記（notes）・最後に足す行（after）・打った会話の名前（talk_name。
    もうその名前なら /rename を勧めない）。"""
    head: str
    notes: list[str]
    after: list[str]
    talk_name: str | None = None

    def show(self, lines: list[str]) -> None:
        print("\n".join(self.notes + lines + self.after))


def write(a: argparse.Namespace, ports: Ports, rewrite: Rewrite, report: Report) -> int:
    """属性を書き、表示を付け直して報告する。終了の値。"""
    shown, head = rewrite.lines(), report.head
    if not shown:
        report.show([f"{head}: 付け替える物は無い（今の属性と同じ）"])
        return 0
    if a.dry_run:
        report.show([f"{head}（空打ち。何も書かない）:"] + shown)
        return 0
    try:
        provision.mark(rewrite.place, rewrite.root, rewrite.changes, ports.git)
    except (gitx.GitError, OSError) as e:
        print("\n".join(report.notes + [f"止めた: 属性を書けなかった（{e}）"]))
        return 1
    out = [f"{head}:"] + shown + _resync(a, ports, rewrite.place, report.notes)
    name, old = deptattrs.Attrs.of(rewrite.changes).name, rewrite.before.name
    if name and name != old and old:
        out.append(f"前の名前 {old} でも --land・--ask で引ける（ブランチの名前でも引ける）")
    if name and name != report.talk_name:   # 会話の名前がもうその名前なら勧めない（claude --name 窓口 で起動した窓口など）
        out.append(f"会話の名前は dispatch からは替えられない（{chat.NAME} に外から会話の名前を替える口が無い）。"
                   f"揃えるなら、その会話で /rename {name} を打つ")
    report.show(out)
    return 0


def shape_of(source: str, a: argparse.Namespace, g: Git) -> tuple[Shape, list[str]]:
    info = tree.read_info(source, config.folder_of(a.config, os.environ), g)
    return roleload.load(info["path"], info["text"]), info["notes"]


def _reorg_misused(a: argparse.Namespace) -> str | None:
    """--reorg の引数の組み合わせの誤り。無ければ None。"""
    if a.persistent and a.ephemeral:
        return "--persistent と --ephemeral は一緒に使えない"
    if not any([a.name, a.role, a.persistent, a.ephemeral, a.boss, a.seat]):
        return "--reorg には、替える物（--name・--role・--persistent か --ephemeral・--boss・--seat）を 1 つ以上渡す"
    return None


def reorg(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--reorg。今いる部署の属性を付け替える。終了の値（2 は使い方の誤りか部署でない）。"""
    why = _reorg_misused(a)
    if why:
        print(f"止めた: {why}")
        return 2
    cwd = ports.git.toplevel(cwd) or cwd   # 作業場の下のフォルダから打っても、部署の行（作業場のルート）と比べる
    attrs = ports.attrs(cwd)
    common = ports.git.common_dir(cwd)
    if not attrs.role or not common:
        print(f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。部署の場所から打つ"
              f"（本社の会話を窓口として名付けるなら --desk）")
        return 2
    source = gitx.root_of(common)
    shape, notes = shape_of(source, a, ports.git)
    notes += shape["problems"]
    picked = _picked_role(a, shape, attrs)
    if isinstance(picked, Refused):
        print(f"止めた: {picked.why}")
        return 2
    the_role, got = picked
    changes, talk_name = _role_changes(a, the_role, got), None
    if a.name:
        ok, talk_name = _name_change(a, ports, attrs, cwd, changes)
        if not ok:
            return 2
    why, seat = _seat_change(a, ports, attrs, notes)
    if why:
        print("\n".join(notes + [f"止めた: {why}"]))
        return 2
    return write(a, ports, Rewrite(cwd, source, attrs, {**changes, **_boss_change(a), **seat}),
                  Report(f"部署 {attrs.name or cwd}（役 {the_role}）を組み直す", notes, [SEATED] if seat else [], talk_name))


def _picked_role(a: argparse.Namespace, shape: Shape, attrs: deptattrs.Attrs) -> tuple[str, Role | None] | Refused:
    """組み直した後の役。--role が無ければ今の役。(役の名前, 会社の形の役の項目)。選べなければ止める訳。"""
    if a.role:
        got = role.pick(shape, a.role, True)
        return got if isinstance(got, Refused) else (role.current(shape, a.role), got)
    assert attrs.role is not None   # 役の無い場所は reorg が先に断る
    the_role = role.current(shape, attrs.role)
    return the_role, shape["roles"].get(the_role)


# --seat で席に付いた会話への注記
SEATED = ("この会話が部署の会話の席に付く。起動した設定（model・effort・--settings）を機械は知らないので、会社の形の起動の設定と"
          "違えば、待ち受けが次の区切りでその設定で起動し直す（タスクごとに会話を空にする部署は、次のタスクを渡す前）")


def _boss_change(a: argparse.Namespace) -> dict[str, str | None]:
    """--boss で替える属性。"""
    # 依頼元を替えたら、前の依頼元の会話の id とペインは消す（結果報告は新しい依頼元を名前で引く）。受信箱は残す
    return {"boss": a.boss, "boss-account": a.boss_account, "boss-session": None, "boss-pane": None} if a.boss else {}


def _seat_change(a: argparse.Namespace, ports: Ports, attrs: deptattrs.Attrs, notes: list[str]) -> tuple[str | None, dict[str, str | None]]:
    """--seat で替える属性。打った会話を部署の会話の席に付ける（手で起動した会話が席を取る決まり roleseat.hand_seat。
    会話の始まりのフックが前の会話の止まったのを見て取る物と同じ値）。席は 1 つなので、属性の会話がほかの処理で動いているか、それを
    確かめられなければ止める（--desk の席の決まりと同じ）。(止める訳か None, 替える属性。--seat が無いか、もう席に居れば空)。"""
    if not a.seat:
        return None, {}
    try:
        survey = roster.survey(a.config, ports)
    except term.Error as e:
        return f"{term.NAME} を読めないので、打った会話と部署の会話を確かめられない（{e}）", {}
    notes += survey.notes
    session = chat.session_of(ports.env)
    account = ports.caller(survey.sessions).account if session else None
    if not account:
        return "このコマンドを打った会話が会話の一覧に見えないので、席に付けられない（部署の作業場で動く会話の中から打つ）", {}
    if attrs.session == session:
        return None, {}   # もう席に居る（付け替える物は無い）
    why = _seat_held(attrs, survey, ports)
    return (why, {}) if why else (None, roleseat.hand_seat(session, chat.job_of(ports.env), account))


def _seat_held(attrs: deptattrs.Attrs, survey: roster.Survey, ports: Ports) -> str | None:
    """部署の会話の席に、ほかの動いている会話が居るか、居ないと確かめられなければ、席に付けない訳。空いていれば None。"""
    held, sessions_ = attrs.session, survey.sessions
    if held and attrs.account and attrs.account not in sessions_:
        return f"部署の会話のアカウント {attrs.account} の会話の一覧を読めないので、前の会話（{held}）が動いているかを確かめられない"
    pid = ports.caller_pid(sessions_)
    alive = next(((acc, x) for acc, items in sessions_.items() for x in items if held and x.get("sessionId") == held
                  and x.get("state") not in roleseat.ENDED and x.get("pid") != pid), None)
    if not alive:
        return None
    acc, entry = alive
    command = next((x.command for x in survey.accounts if x.name == acc), chat.COMMAND)
    how = f"{command} stop {chat.attach_id(entry)}" if entry.get("kind") == "background" else "その窓で /exit"
    return f"部署の会話（会話 {held}）がまだ動いている。席は 1 つなので、その会話を終えてから（{how}）打ち直す"


def _role_changes(a: argparse.Namespace, the_role: str, got: Role | None) -> dict[str, str | None]:
    """--role・--persistent・--ephemeral で替える属性（役・always か tmp か・役の context）。"""
    changes: dict[str, str | None] = {}
    if a.role:
        changes["role"] = the_role
    if a.persistent or a.ephemeral:
        changes["lifecycle"] = gitx.PERSISTENT if a.persistent else gitx.EPHEMERAL
    elif a.role and got and got["lifetime"] == role.ALWAYS:
        changes["lifecycle"] = gitx.PERSISTENT   # 役の lifetime = "always" は --persistent と同じ（--task と揃える）
    if a.role and got:
        changes["fresh"] = role.FRESH if got["context"] == role.NEW else None   # 役の context を写す（--task と揃える）
    return changes


def _name_change(a: argparse.Namespace, ports: Ports, attrs: deptattrs.Attrs, cwd: str, changes: dict[str, str | None]) -> tuple[bool, str | None]:
    """--name で替える属性（名前と前の名前）を changes に足す。(足せたか, 会話の名前)。"""
    try:
        _, _, sessions_, _, companies, _, _ = roster.survey(a.config, ports)
    except term.Error:
        sessions_, companies = {}, []   # 名前のぶつかりを確かめられないだけ（属性は書ける）
    talk_name = ports.caller(sessions_).name
    clash = name_clash(companies, cwd, a.name, ports.git)
    if clash:
        print(f"止めた: 「{a.name}」という名前の部署がもう在る（{clash}）。宛先が 1 つに決まらないので、別の名前にする")
        return False, talk_name
    changes["name"] = a.name
    try:
        former = renamed(attrs, a.name)
    except gitx.AttrError as e:
        print(f"止めた: {e}")
        return False, talk_name
    if former:
        changes["former-names"] = former
    return True, talk_name
