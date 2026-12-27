#!/usr/bin/env python3
"""本社の窓口の席（入口の dispatch.py --desk）。窓口に付ける役・名前と、本社に書く属性と、席に付いてよい会話の決まりを持つ。--ask の依頼元の
名付け（autodesk）も、属性の組み立て（seat_changes）と名前のぶつかりの見方をここと reorg から使う。属性を書いて表示を付け直し、報告する所は
reorg の write。

--desk [名前]（desk）: 本社（代表の clone）で持ち主と話す会話を窓口として名付ける。役（desk_role）・always・名前・アカウントと会話の id と
会話の処理の番号を本社の git の設定に書く（手で書いていた company.role・company.name の正式な口）。役は --role、会社の形の頭の
desk_role、本社が今持つ役、role.DESK の順に決め、名前を省けば本社が今持つ名前、無ければ役の名前。会話の処理の番号（company.pid）は、
その会話を /clear・compact・resume して会話の id が変わったときに、フックが本社の属性の id を書き直すための見分け（同じ処理の会話だけ）。

--desk は、窓口の役に起動の設定（会社の形の [roles.settings]）が有れば、代表の clone の .git の場所に書き、その設定で窓口の会話を
起動するコマンド（`<アカウントのコマンド> --name <窓口の名前> --settings <ファイル>`）を出す。持ち主が手で起動する窓口に設定を届ける口。
--desk を打った会話が --move の起動した会話（company.launching）なら、--move が書いた起動した値（company.launched）を残し、ほかの
新しい会話なら消す（起動した値を知らないので旗なしで起動したと見て、会社の形と違えば区切り〔--rest〕のターンの終わりに待ち受けが
起動し直す）。
"""

from __future__ import annotations

import dataclasses
import os
import typing

from kit import filex
from kit.outcome import Refused
import config
import deptattrs
import gitx
from ports import chat, term
import reorg
import rolelaunch
import roleseat
import roster
import wakenames
from nodes import deliver, launch, role

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    import argparse
    from companytypes import Company, Shape
    from porttypes import Sessions
    from wiring import Ports

def desk_role(shape: Shape, attrs: deptattrs.Attrs, given: str | None) -> str:
    """--desk で書く役の名前。--role、会社の形の desk_role、本社が今持つ役（前の名前 former_names なら今の名前）、role.DESK の順。"""
    return role.current(shape, given or shape.get("desk_role") or attrs.role or role.DESK)


def at_office(ports: Ports, cwd: str | None, common: str) -> bool:
    """その会話の作業フォルダ cwd が本社（代表の clone。git の場所が共通の場所と同じ）か。読めなければ偽。"""
    try:
        place = cwd and ports.git.git_dir(cwd)
    except (gitx.GitError, OSError):
        return False
    return filex.same(place, common) if place else False


def _asked_as(ports: Ports, common: str, talk_name: str | None) -> list[str]:
    """本社の会話が名付く前に、会話の一覧の名前 talk_name で依頼元を書いたタスクが受信箱のログに在れば [talk_name]、無ければ []。
    名付けるときにその名前を前の名前（company.former-names）に足し、そのタスクの結果報告も窓口の待ち受けに届ける（my_notes の本社が
    名付かないまま my-notes-7b で 2 つタスク、司令塔が手で前の名前を足した。タスク番号 20261111-024844-09198b・20261111-024957-027a84）。
    見るのは本社（git の場所が共通の場所と同じ。at_office）から頼んだ行だけで、本社の下に置いた部署の作業場の行は見ない。"""
    if not talk_name:
        return []
    for r in deliver.records(deliver.inbox_of(common)):
        got = r.get("from") if r.get("kind") == "ask" else None
        place = isinstance(got, dict) and got.get("name") == talk_name and got.get("place")
        if isinstance(place, str) and at_office(ports, place, common):
            return [talk_name]
    return []


@dataclasses.dataclass(frozen=True)
class Office:
    """名付ける本社: 会話の居る場所（place）・代表の clone（root）・その場所の今の属性（attrs）・会社の形（shape。roleload.load の返り）。"""
    place: str
    root: str
    attrs: deptattrs.Attrs
    shape: Shape


@dataclasses.dataclass(frozen=True)
class Post:
    """窓口に付ける役（role）と名前（name）。"""
    role: str
    name: str


@dataclasses.dataclass(frozen=True)
class Caller:
    """窓口の席に付ける、打った会話: アカウント（会話の一覧に見えなければ None）・会話の一覧の名前（talk_name）・会話の id（session）・
    会話の処理の番号（pid）。"""
    account: str | None
    talk_name: str | None
    session: SessionId | None
    pid: int | None


def seat_changes(office: Office, post: Post, caller: Caller, cfg: config.Config | None, ports: Ports) -> tuple[dict[str, str | None], str | None]:
    """本社の属性に窓口として書く物（--desk と、--ask の名付け auto_desk で同じ）と、書く gh のアカウントか None の対。打った会話が
    会話の一覧に見えなければ、アカウントと会話の id は今の値のまま。前の名前が読めなければ gitx.AttrError。"""
    attrs = office.attrs
    changes: dict[str, str | None] = {"role": post.role, "lifecycle": gitx.PERSISTENT, "name": post.name}
    # 本社の会話の gh のアカウント（role_hook.put_env が GH_TOKEN に入れる）。--task と同じ決め方（設定の [[repos]] の gh_user を先に、
    # 無ければ会社の形の gh_user）。無ければ今の値のまま（手で書いた物を消さない）。タスク 4a8deb
    gh_user = role.gh_user(config.repo_at(cfg, office.root, ports.origin).gh_user if cfg else None, office.shape)
    if gh_user:
        changes.update({"gh-user": gh_user})
    if caller.account:
        changes.update({"account": caller.account, "session": caller.session, "pid": str(caller.pid) if caller.pid else None})
        if caller.session != attrs.session:
            changes.update({wakenames.LAUNCHING: None, **({} if attrs.launching else roleseat.unknown_launch())})
    common = ports.git.common_dir(office.root)
    former = reorg.renamed(attrs, post.name, _asked_as(ports, common, caller.talk_name) if common and caller.talk_name != post.name else ())
    if former:
        changes.update({"former-names": former})
    return changes, gh_user


def _launch_line(a: argparse.Namespace, ports: Ports, office: Office, post: Post, command: str) -> list[str]:
    """窓口の役に起動の設定が有れば、それを代表の clone の .git の場所に書き（空打ちでは書かない）、その設定で窓口を起動するコマンドの行。"""
    got = office.shape["roles"].get(post.role)
    if not (got and got.get("settings")):
        return []
    posix = os.name != "nt"
    try:
        folder = ports.git.git_dir(office.root)
        if folder is None:
            raise OSError(f"{office.root} の git ディレクトリを読めない")
        path = os.path.join(folder, rolelaunch.SETTINGS_FILE)
        if not a.dry_run:
            rolelaunch.write_desk_settings(folder, got)
    except (gitx.GitError, OSError, TypeError) as e:
        return [f"窓口の役 {post.role} の起動の設定（[roles.settings]）を書けなかった（{e}）。窓口の会話は役の設定なしで起きる"]
    return [f"窓口の役 {post.role} に起動の設定（会社の形の [roles.settings]）が有る"
            + ("（空打ちなので書いていない）" if a.dry_run else f"ので {path} に書いた")
            + "。窓口の会話を手で起動するときは、次のコマンドで起動する（--move はこの設定で起動する）: "
            f"{command} --name {launch._quote(post.name, posix)} "
            + "".join(f"--{k} {launch._quote(v, posix)} " for k, v in zip(("model", "effort"), rolelaunch.desk_flags(got)) if v)
            + f"--settings {launch._quote(path, posix)}",
            "この会話を --move が起動したのでなければ、起動した設定を機械は知らないので、この会話が区切り（--rest）を印したターンの"
            "終わりに、待ち受けがこの設定で起動し直す（持ち主の手は要らない。会社の形の設定を替えたときも同じ）"]


def desk(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--desk [名前]。本社で持ち主と話す会話を窓口として名付ける。終了の値。"""
    cwd = ports.git.toplevel(cwd) or cwd   # 本社の下のフォルダから打っても、本社の行（代表の clone のルート）と比べる
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でない（窓口は会社の代表の clone で開く）")
        return 2
    source = gitx.root_of(common)
    attrs = ports.attrs(cwd)
    shape, notes = reorg.shape_of(source, a, ports.git)
    notes += shape["problems"]
    office = Office(cwd, source, attrs, shape)
    if _desk_misplaced(a, ports, office):
        return 2
    the_role = desk_role(shape, attrs, a.role)
    post = Post(the_role, (a.desk or "").strip() or attrs.name or the_role)
    if not _desk_check_role(a, shape, the_role, notes):
        return 2
    return _take_seat(a, ports, office, post, notes)


def _take_seat(a: argparse.Namespace, ports: Ports, office: Office, post: Post, notes: list[str]) -> int:
    """打った会話を窓口の席に付ける。名前のぶつかりと、席にほかの会話が居ないかを確かめてから、本社の属性に窓口を書き、起動のコマンドと gh の
    行を添えて報告する。終了の値。"""
    cfg, sessions_, companies = _desk_survey(a, ports, notes)
    clash = reorg.name_clash(companies, office.place, post.name, ports.git)
    if clash:
        print("\n".join(notes + [f"止めた: 「{post.name}」という名前の部署がもう在る（{clash}）。別の名前にする"]))
        return 2
    caller = _desk_caller(ports, sessions_, notes)
    if caller.account and _desk_seat_taken(ports, office.attrs, notes, caller):
        return 2
    try:
        changes, gh_user = seat_changes(office, post, caller, cfg, ports)
    except gitx.AttrError as e:
        print(f"止めた: {e}")
        return 2
    command = _account_command(cfg, caller.account or office.attrs.account)
    after = _launch_line(a, ports, office, post, command) + _gh_user_line(gh_user, office.attrs)
    return reorg.write(a, ports, reorg.Rewrite(office.place, office.root, office.attrs, changes),
                       reorg.Report(f"窓口 {post.name}（{office.root}）を名付ける", notes, after, caller.talk_name))


def _desk_caller(ports: Ports, sessions_: Sessions, notes: list[str]) -> Caller:
    """窓口の席に付ける、打った会話（Caller）。会話の一覧に見えなければ、アカウントの無い Caller で、注記を足す。"""
    account, talk_name = ports.caller(sessions_)
    if not account:
        notes.append("このコマンドを打った会話が会話の一覧に見えないので、アカウントと会話の id は今の値のまま"
                     "（窓口の会話の中から打てば書く）")
    return Caller(account, talk_name, chat.session_of(ports.env), ports.caller_pid(sessions_) if account else None)


def _gh_user_line(gh_user: str | None, attrs: deptattrs.Attrs) -> list[str]:
    """窓口に付ける gh のアカウントが今と違えば、いつから効くかの行。フックが GH_TOKEN を入れるのは会話の始まり（SessionStart）だけなので、
    打った会話には次の始まりから効く。"""
    if not gh_user or attrs.gh_user == gh_user:
        return []
    return [f"gh のアカウント {gh_user} は、この本社で次に始めた会話から効く（今の会話に効かせるなら /clear か、開き直す）"]


def _desk_survey(a: argparse.Namespace, ports: Ports, notes: list[str]) -> tuple[config.Config | None, Sessions, list[Company]]:
    """窓口の名付けに要る (dispatch の設定, 会話の一覧, 会社の並び)。端末を読めなければ空で、訳を notes に足す（属性は書ける）。"""
    try:
        cfg, _, sessions_, _, companies, _, more = roster.survey(a.config, ports)
    except term.Error as e:
        cfg, sessions_, companies, more = None, {}, [], [f"{term.NAME} を読めないので、名前のぶつかりと会話のアカウントを確かめられない（{e}）"]
    notes += more
    return cfg, sessions_, companies


def _account_command(cfg: config.Config | None, account: str | None) -> str:
    """アカウントの名前 account の起動のコマンド。設定に無ければ既定のコマンド。"""
    return next((x.command for x in (cfg.accounts if cfg else []) if x.name == account), chat.COMMAND)


def _desk_misplaced(a: argparse.Namespace, ports: Ports, office: Office) -> bool:
    """--desk を打った場所が窓口の席でないとき、止める訳を出して True。"""
    attrs, shape = office.attrs, office.shape
    linked = ports.git.is_main_worktree(office.place) is False   # 部署か PR の作業場（ブランチの worktree）
    if linked and attrs.role and role.current(shape, attrs.role) != desk_role(shape, deptattrs.NONE, a.role):
        print(f"止めた: {office.place} は部署（役 {attrs.role}）。部署の名前と役は --reorg で付け替える")
        return True
    if linked:
        # 窓口がブランチの作業場に座ると、そのブランチへ部署を立てられず（部署はブランチの作業場で起動する）、タスクが届かずに終わる（3d3ccc）
        print(f"止めた: 窓口は本社（代表の clone {office.root}）で開く。{office.place} はブランチの作業場で、その会話はそのブランチの仕事をする"
              "（タスクを配るなら本社で会話を開いて --desk を打つ）")
        return True
    return False


def _desk_check_role(a: argparse.Namespace, shape: Shape, the_role: str, notes: list[str]) -> bool:
    """--role の確かめ。名指しの役が選べなければ訳を出して False。役が会社の形に無ければ notes に足す。"""
    if a.role:
        picked = role.pick(shape, a.role, True)
        if isinstance(picked, Refused):
            print(f"止めた: {picked.why}")
            return False
    elif shape["roles"] and the_role not in shape["roles"]:
        notes.append(f"会社の形に役 {the_role} が無いので、窓口の会話に足す役の本文は無い（要るなら会社の形の頭に "
                     f"desk_role = \"<役>\" を書くか、--role で名指す。在る役: {', '.join(shape['roles'])}）")
    return True


def _desk_seat_taken(ports: Ports, attrs: deptattrs.Attrs, notes: list[str], caller: Caller) -> bool:
    """窓口の席にほかの動いている会話が居れば、止める訳を出して True。"""
    held = attrs.pid
    if held and held != str(caller.pid) and caller.session != attrs.session and ports.running_chat(held):
        # 窓口の席は 1 つ。窓口の会話が動いている間に、ほかの会話（試しの claude -p など）が席を取ると、結果報告がそちらに届き、
        # 同じ役の会話が 2 つ動く（53d5d1・6be241）。一時停止の会話は /exit を受けないので、戻し方を添える（タスク番号 d46e09）
        who = f"窓口 {attrs.name or '-'} の会話（処理 {held}、会話 {attrs.session or '-'}）"
        tty = ports.paused_chat(held)
        print("\n".join(notes + ([f"止めた: {who}が一時停止のまま残っている（ps の状態 T。端末の Ctrl+Z などで止まった物）。"
                                  f"止まった会話は /exit を受けないので、端末 {tty} で fg を打って会話を戻し、/exit で終えてから --desk を打ち直す"
                                  f"（端末を閉じて fg で戻せないなら、ps -p {held} -o command= で {chat.NAME} と確かめてから kill {held}; "
                                  f"kill -CONT {held} で終える。止まった処理は SIGCONT で再開するまで終わらない）"] if tty else
                                 [f"止めた: {who}がまだ動いている。席を移すなら、先にその会話を終える（/exit）"])))
        return True
    return False
