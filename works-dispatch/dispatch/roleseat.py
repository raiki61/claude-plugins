"""会話の始まりの、部署の会話の席の取り合い。やり直しで変わった会話の id を書き直してよいかの決まり（renews。待ち受けのフックも使う）と
書き直し（refresh_session・seat_marks）と、手で起動した会話が席を取るときの値（hand_seat・unknown_launch・account_of。--reorg --seat と
--desk も使う）・確認で止まった起動の後に始まった会話が席を取る（take_seat）・2 本目の裏の会話を止める（stand_down・stood_down）・役の本文を足してよい会話かの判定（seated）と、
属性の会話が別の処理で動いているかの判定（elsewhere。renews と seated が使う）を持つ。
役の本文を組む処理と、そのほかのフックの処理は role_hook.py に在る。role_hook.py から分けた。
"""

from __future__ import annotations

import json
import os
import sys
import typing

from kit import filex
import deptattrs
import gitx
import placeattrs
import wakenames
from nodes import provision
from ports import chat, chat_proc

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId, SessionId
    from collections.abc import Callable, Iterable, Mapping
    import config
    from delivertypes import BlockedStart
    from porttypes import Payload, Session


# 会話の id が変わるやり直し（SessionStart の source）
RENEWED: tuple[chat.StartSource, ...] = ("clear", "compact", "resume")
START = "startup"   # 新しく起動した会話の始まり（SessionStart の source）


def renews(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ, same: Callable[[deptattrs.Attrs], bool] = lambda attrs: chat_proc.in_process(attrs.pid)) -> bool:
    """この会話が、部署か本社の窓口の会話の席を取ってよいか（属性 company.session と違う id の会話で、真なら属性の会話の id をこの会話の
    id に書き直してよい）。取ってよいのは 2 つ。
    - やり直し（/clear・compact・resume）で会話の id が変わった物。属性の会話がほかの処理でまだ動いている会話（elsewhere。部署の会話が
      起動した入れ子の claude -p を、takt などが段ごとに resume で続けた物）は偽。
    - 部署の作業場で新しく起動した会話（startup）で、属性の会話がもう動いていないと会話の一覧で分かった物（vacated）。役の本文のフックは
      この会話に部署の役の本文を足す（seated）ので、席も同じ会話に渡す。渡さないと、部署を名乗って動く会話に待ち受けが張られず、
      --move の予約も知らせも拾われず、窓の前の会話を部署の会話と見ずに閉じられなかった（2026-12-21、my_notes の部署 ABCD。前の裏の会話が
      止まった後に窓で claude を起動し直した会話）。一覧が読めなければ取らない（動いている部署の会話から席を奪わない。このときは seated が役の本文だけを足し、席と食い違う）。
    2 本目と見て止めた会話（stood_down）と、窓口の席（本社か、本社の属性が写った作業場）の窓口でない会話（same が偽）・新しく起動した会話は偽。
    役の本文のフック（refresh_session）と待ち受けのフック（wake_hook.plan）は、この 1 つの決まりで決める。2 つのフックは同じ会話の始まりに
    並んで走るので、決まりが違うと、どちらが先に属性を読んだかで /clear の後の会話に待ち受けが張られたり張られなかったりした
    （2026-12-08 の claude-plugins の点検・見渡しで、待ち受けが空になったのを見られずに /clear を十数秒ごとに打ち直し、--nudge まで 1 時間あまり
    止まった。タスク 267afc）。"""
    sid, source = payload.get("session_id"), payload.get("source")
    if not (attrs.role and sid and attrs.session != sid and (source in RENEWED or source == START and attrs.session)):
        return False   # 属性に id の無い部署で新しく起動した会話は、どの会話も部署の会話と見る（wake_hook.plan）ので、ここでは書かない
    if stood_down(env):
        return False   # 2 本目と見て止めた会話の /clear・compact・resume は、部署の会話の席を奪わない
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if not here or not common:
        return False
    if provision.desk_seat(here, common, attrs) and (source == START or not same(attrs)):
        return False   # 窓口の席は --desk が書いた会話の処理の中だけ（新しく起動した会話は --desk で席を取る）
    if source == START:
        return vacated(attrs, env)
    return not elsewhere(payload, attrs, env)


def seat_marks(payload: Payload, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> dict[str, str | None]:
    """席を取った会話（renews が真）が属性に書く値。やり直しは会話の id だけを替える（provision.renew_session。裏の会話の短い id は
    /clear の後も変わらない）。新しく起動した会話は、手で起動して席を取った会話（hand_seat）として書く。"""
    sid = payload.get("session_id")
    if payload.get("source") == START:
        return hand_seat(sid, chat.job_of(env), account_of(attrs, env))
    return provision.renew_session(attrs, sid)


def unknown_launch() -> dict[str, str | None]:
    """起動した設定を機械が知らない会話が席を取ったときに、属性から消す値（部署の席の取り直し〔hand_seat〕と、窓口の --desk が使う）。
    起動した値（company.launched）を消して旗なしで起動したと見る（rolelaunch.NO_FLAGS）ので、会社の形の起動の設定（model・effort・
    [roles.settings]）と違えば、待ち受けが区切りでその設定で起動し直す（wake_handoff.restart_due）。前の会話で起動し直さずに残した値
    （company.restart-kept）も消す（前の会話についての控えで、残すと今の会話を起動し直さない）。"""
    return {wakenames.LAUNCHED: None, wakenames.RESTART_KEPT: None}


def hand_seat(sid: SessionId | None, job: JobId | None, account: str | None = None) -> dict[str, str | None]:
    """手で起動した会話が部署の席を取るときに属性へ書く物。会話の始まりの取り直し（seat_marks）と --reorg --seat が使う、席の決まりの 1 か所。
    機械が部署の会話を起動するとき（--task の道。--move も同じ道）は、起動の前に属性の会話の id を消し、起動した会話の id は起動した側が
    書く（deptstart の mark_place と attach）。だから前の会話の id が残ったまま席を取る会話は、機械が起動した物でなく、どのコマンド・旗で
    起動したかを機械は知らない（unknown_launch）。
    - 会話の id と裏の会話の短い id（裏でなければ無し）をこの会話の物に替える（前の会話の id を残すと、--move と落ちた部署の戻しが止まった
      前の会話を指す）。
    - アカウントは、この会話のアカウントが分かれば替える（どのアカウントのコマンドで起動してもよい。替えないと、会話の一覧を前の
      アカウントで読み、席を持つ会話を見失う）。
    - 部署だけの値（company.model・company.effort・移す先の予約 company.move-to）は残す。どれも起動し直すときに使う値で、待ち受けが
      区切りで起動し直すときに効く。"""
    return {"session": sid, "job": job, **unknown_launch(), **({"account": account} if account else {})}


def _own_account(accounts_: Iterable[config.Account], env: Mapping[str, str]) -> config.Account | None:
    """アカウントの並びのうち、この会話のアカウント（設定のフォルダが CLAUDE_CONFIG_DIR の物）。無ければ None。"""
    mine = chat.config_folder(None, env)
    return next((x for x in accounts_ if chat.config_folder(x.config_dir, {}) == mine), None)


def account_of(attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> str | None:
    """この会話のアカウント（dispatch の設定のアカウントのうち、設定のフォルダが CLAUDE_CONFIG_DIR の物）の名前。分からなければ None。"""
    own = _own_account(_accounts(attrs, env), env)
    return own.name if own else None


def elsewhere(payload: Payload, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> bool:
    """属性の会話（company.session）がこの会話と別の会話で、この会話の処理（Claude Code）と別の処理でまだ動いているか。真なら、この会話は
    部署の会話ではなく、同じ作業場のほかの会話（部署の会話が Bash から起動した入れ子の claude -p・人が開いたほかの会話）。
    属性の id を書き直すのは /clear・compact で id だけが変わった同じ処理か、前の会話の処理が終わった後の resume で、どちらも偽になる。
    この会話の処理は、Claude Code がフックに渡す CLAUDE_PID（v2.1.214 から。https://code.claude.com/docs/en/env-vars ）、属性の会話の
    処理は会話の一覧の pid で見る。CLAUDE_PID が無いか一覧が読めなければ偽（見分けられないときは前からの扱いに倒す）。
    2026-12-17 に example-app の PR の部署で、takt の子の claude -p が段ごとの resume で属性の id を自分の id に書き直し、--note と
    --say が部署の会話でなく子へ渡った（タスク 94f04f）。"""
    sid, mine = payload.get("session_id"), env.get(chat.PID_ENV)
    if not attrs.session or attrs.session == sid or not mine:
        return False
    held = _held_alive(attrs, env)
    return held is not None and str(held.get("pid")) != str(mine)


def refresh_session(payload: Payload, cwd: str, attrs: deptattrs.Attrs, same: Callable[[deptattrs.Attrs], bool] = lambda attrs: chat_proc.in_process(attrs.pid), env: Mapping[str, str] = os.environ) -> str | None:
    """部署か本社の窓口の会話の席をこの会話が取ってよければ（renews。やり直しで id が変わったか、止まった会話の後に新しく起動した）、
    属性 company.session を書き直す（seat_marks）。書いたら新しい id、書かなければ None。"""
    if not renews(payload, cwd, attrs, env, same):
        return None
    common = gitx.common_dir(cwd)
    assert common is not None   # renews が、git の外の場所を偽にする
    provision.mark(cwd, gitx.root_of(common), seat_marks(payload, attrs, env), gitx)
    return payload.get("session_id")


# 2 本目の会話の印（裏の会話の置き場 CLAUDE_JOB_DIR の下のファイル）。会話の始まり（take_seat）が書き、UserPromptSubmit（prompt）が
# 見て、この会話への発言を止める。置き場は会話を消すと一緒に消える
STANDDOWN = "works-dispatch-standdown"


def _listed(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> list[Session] | None:
    """属性のアカウント（company.account）の会話の一覧。dispatch の設定に無ければ、この会話のフォルダで読む。読めなければ None。"""
    folder = next((x.config_dir for x in _accounts(attrs, env) if x.name == attrs.account), None)
    try:
        return chat.sessions(folder)
    except (chat.Error, OSError):
        return None


def _held_in(attrs: deptattrs.Attrs, listed: Iterable[Session] | None) -> Session | None:
    """会話の一覧 listed の中で動いている、属性の会話（company.session）の 1 件。居なければ None。"""
    return next((x for x in listed or () if x.get("sessionId") == attrs.session and not chat.finished(x)), None)


def _held_alive(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> Session | None:
    """属性の会話（company.session）が会話の一覧で動いているなら、その 1 件。読めなければ None（止めない側に倒す）。"""
    return _held_in(attrs, _listed(attrs, env))


def vacated(attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> bool:
    """属性の会話（company.session）がもう動いていないと、会話の一覧で分かったか。一覧が読めなければ偽（分からない）。一覧は対話の会話も
    処理の番号と一緒に載せる（2026-12-21 に Claude Code 2.1.353 の claude agents --json で、窓の前の会話が kind interactive で載るのを見た）。"""
    items = _listed(attrs, env)
    return items is not None and _held_in(attrs, items) is None


def _attach_later(blocked: str, job: JobId, cwd: str) -> str | None:
    """確認の画面で止まった起動の印（provision.BLOCKED_START の JSON）のペインに、シェルが前に戻るのを待って attach を打つ
    （打つのは launch ノード。D4）。打てなければ訳。"""
    from nodes import launch
    from ports import term
    try:
        mark: BlockedStart = json.loads(blocked)
        pane, command = mark["pane"], mark.get("command")
    except (ValueError, TypeError, KeyError) as e:
        return f"確認で止まった起動の印を読めない（{e}）"
    try:
        # 印のペインがほかの場所に使い直されていたら打たない（印は確認に答えずに置かれた間だけ残る。残っている間に、ペインが
        # 別の作業場に移っていることがある）
        info = next((p for p in term.panes() if p.get("pane_id") == pane), None)
        top = gitx.toplevel(cwd) or cwd
        here = info.get("cwd") if info else None
        if not here or not filex.inside(here, top):
            return f"ペイン {pane} がこの作業場に無いので attach を打たなかった（窓で {chat.attach_command(command, job)} を打つ）"
        if launch.run_when_shell(pane, chat.attach_command(command, job), term):
            return None
    except term.Error as e:
        return f"ペイン {pane} に attach を打てなかった（{e}）"
    return f"ペイン {pane} の前にシェルが戻らないので attach を打たなかった（窓で {chat.attach_command(command, job)} を打つ）"


def take_seat(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> tuple[deptattrs.Attrs, Session | None, list[str]]:
    """新しく起動した裏の会話（SessionStart の source が startup で、CLAUDE_JOB_DIR の在る会話）が、部署の会話の席を取る。
    返すのは (今の属性, 2 本目の会話なら席に座る会話の 1 件、ほかは None, 注記の並び)。
    - 確認の画面で止まった起動の印（provision.BLOCKED_START）が在り、属性の会話が動いていなければ、この会話を部署の会話として属性に書き、
      印を消し、印のペインに attach を打つ（確認に答えた後に始まった会話を、誰も属性に書かず窓にもつながなかった）。
    - 属性の会話が別に動いていれば、この会話は同じ作業場の 2 本目。属性は書き換えず、座る会話を返す（呼ぶ側が役の本文の代わりに
      引く文を足し、発言を止める）。2 本目は、ペインへの貼り付けで起動のコマンドがもう一度打たれて起きた（2026-12-06、my_notes の
      タスク 265241。窓口の作業場の会話 b1504c13 の 10 秒後に cd5e5154 が同じ作業場で始まった）。
    取り合いは作業場の git の場所のロック（provision.START_LOCK）の中で属性を読み直して決める（先に書いた会話が席を取る。
    https://en.wikipedia.org/wiki/Compare-and-swap と同じ形）。窓口の席・部署でない場所・裏でない会話には何もしない。"""
    sid, job = payload.get("session_id"), chat.job_of(env)
    if payload.get("source") != "startup" or not (sid and job and attrs.role):
        return attrs, None, []
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if not here or not common or provision.desk_seat(here, common, attrs):
        return attrs, None, []
    if not attrs.blocked_start and not (attrs.session and attrs.session != sid and attrs.job != job):
        return attrs, None, []   # ふつうの起動（--task がこの後に会話の id を書く）か、属性の会話そのもの
    notes: list[str] = []
    with filex.lock(os.path.join(here, provision.START_LOCK)):
        attrs = placeattrs.read(cwd)   # 同じ時に始まった会話が先に書いたかを、ロックの中で読み直す
        held = _held_alive(attrs, env) if attrs.session and attrs.session != sid else None
        if held and held.get("id") != job:
            return attrs, held, notes
        blocked = attrs.blocked_start
        if not blocked:
            return attrs, None, notes
        provision.mark(cwd, gitx.root_of(common), {"session": sid, "job": job, provision.BLOCKED_START: None}, gitx)
        attrs = placeattrs.read(cwd)
    why = _attach_later(blocked, job, cwd)
    notes.append(f"確認の画面で止まっていた起動の後に始まったこの会話を、部署の会話として属性に書いた（会話 {job}）"
                 + (f"。{why}" if why else "。窓に attach を打った"))
    return attrs, None, notes


# terms: english-begin
STANDDOWN_TEXT = ("This conversation is a second background conversation in a department workspace that already has a live one "
                  "(the department conversation is job {held}). It most likely started from a launch command pasted into the window. "
                  "Do not work in this workspace and do not run any works-dispatch command. End the turn now. "
                  "The machine blocks every prompt to this conversation; remove it with `{remove}`.")
STANDDOWN_AGAIN = ("This conversation was stopped as a second background conversation in a department workspace. "
                   "Do not work here and do not run any works-dispatch command. End the turn now.")
# terms: english-end
STANDDOWN_REASON = ("works-dispatch: この会話は、部署の会話（{held}）が動いている作業場で始まった 2 本目の裏の会話なので、発言を止めた。"
                    "要らないので `{remove}` で消す（部署の会話は `{attach}` で窓に開く）")


def _accounts(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[config.Account, ...]:
    """dispatch の設定のアカウントの並び。読めなければ空（会話の始まりを止めない）。"""
    import config
    try:
        return config.load(attrs.config, env, missing_ok=True).accounts
    except Exception:   # noqa: BLE001（設定が読めなくても会話の始まりを止めない）
        return ()


def standdown_words(held: Session, job: JobId | None, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[str, str]:
    """2 本目の会話に出す (会話に足す英語の文, 持ち主に見せる止めの訳)。消すコマンドはこの会話のアカウント（CLAUDE_CONFIG_DIR）の物、
    開くコマンドは部署の会話のアカウント（company.account）の物。"""
    accounts_ = _accounts(attrs, env)
    own = _own_account(accounts_, env)
    theirs = next((x.command for x in accounts_ if x.name == attrs.account), None)
    remove = f"{own.command if own else chat.COMMAND} rm {job}"
    shown = held.get("id") or attrs.job or chat.short_id(held["sessionId"])
    return (STANDDOWN_TEXT.format(held=shown, remove=remove),
            STANDDOWN_REASON.format(held=shown, remove=remove, attach=chat.attach_command(theirs, shown)))


def seated(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> bool:
    """この会話に、その場所の役の本文を足してよいか。部署の worktree なら、属性の会話がほかの処理で動いていない（elsewhere が偽）とき足す
    （部署の会話が起動した入れ子の claude -p に、部署の役を名乗らせない）。窓口の席（本社〔代表の clone〕か、本社の属性が写って
    残った作業場。provision.desk_seat）では、窓口の席に座る会話だけ:
    属性の会話（company.session）か、--desk を打った会話と同じ処理（company.pid。/clear の後）か、窓口の会話が動いていない
    ときに窓口の名前（company.name か前の名前）を付けて起動した会話（claude --name）。代表の clone で起きた試しや裏の 1 回きりの処理
    （claude -p。名前が無い）と、窓口が動いている間に起きたほかの会話には足さない（それらが窓口として振る舞い、--desk で席を
    取った。53d5d1・6be241）。"""
    if not provision.desk_seat(gitx.git_dir(cwd), gitx.common_dir(cwd), attrs):
        return not elsewhere(payload, attrs, env)
    sid = payload.get("session_id")
    if sid and sid == attrs.session or chat_proc.in_process(attrs.pid):
        return True
    if chat_proc.running(attrs.pid):
        return False
    title = payload.get("session_title")
    return bool(title) and title in [attrs.name, *gitx.former_names(attrs)]


def stand_down(held: Session, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> int:
    """2 本目の会話の始まり: 役の本文の代わりに引く文を足し、裏の会話の置き場に印（STANDDOWN）を書く（以後の発言は prompt が止める）。"""
    job = chat.job_of(env)
    text, reason = standdown_words(held, job, attrs, env)
    try:
        with open(os.path.join(env[chat.JOB_ENV], STANDDOWN), "w", encoding="utf-8") as f:
            f.write(reason)
    except OSError as e:
        print(f"works-dispatch: 2 本目の会話の印を書けなかった（{e}）。発言は止まらない", file=sys.stderr)
    print(reason, file=sys.stderr)
    print(chat.added_context(chat.START, text))
    return 0


def stood_down(env: Mapping[str, str]) -> str | None:
    """この会話が 2 本目の会話の印（STANDDOWN）を持てば、止めの訳。無ければ None。"""
    folder = env.get(chat.JOB_ENV)
    if not folder:
        return None
    try:
        with open(os.path.join(folder, STANDDOWN), encoding="utf-8") as f:
            return f.read().strip() or "works-dispatch: 同じ作業場の 2 本目の会話なので、発言を止めた"
    except OSError:
        return None
