#!/usr/bin/env python3
"""待ち受けのフック（タスク番号の設計 docs/specs/2026-10-17-reception-design.md の 3・4 章。仕組みは nodes/wake.py）。
窓に /clear と /compact を打つ部品は wake_window.py、compact と keepalive の判断と compact の区切りの回は wake_compact.py、
子のタスクの返事待ちと回答待ちの輪を読む部品は wake_knot.py、dispatch.py を切り離して走らせる回は wake_spawn.py、
席の空いた本社の待ち受けは wake_vacant.py、次のタスクを渡す前の確かめと準備は wake_handoff.py、ターンの終わりの段（checker）は wake_check.py、
keepalive の時計と遅れた差し戻し（Warm・Late）は wake_warm.py、待つと決めた会話で待つ段（_Waiter と、今入っている版への乗り換え）は wake_wait.py、一時の置き場の大きさの知らせ（Room）は wake_room.py に分けた（分けた形は docs/internals.md の「待ち受けのモジュール」）。

- Stop と SessionStart（asyncRewake）: 部署と窓口の会話で、タスクと結果報告の知らせを待ち、来たら会話を再開させる。順番待ちの次の 1 件を
  渡し（属性にタスクを書いてから起動する）、役が fresh の部署は結果報告して止まった時点で自分の窓に /clear を打って会話を空にする。
  fresh の部署を空にできない間（入力フィールドに字が在る・窓を確かめられないなど）は、前の会話のまま次を渡さず、
  間を置いて空にするのを試し直す（会話が前の会話の中身で次のタスクを書き直さない）。ただし、空にしない訳が、この会話が出した子のタスクの
  返事を待っている・裏の処理が残っている、のどちらかなら、順番待ちを止めずに前の会話のまま次を渡す（訳は渡す字の頭とログの handed の
  行〔kept〕に添える）。この 2 つの訳は、ほかの部署の順番待ちや会話の中の処理しだいで何時間も替わらないことがある（2026-10-18 に
  claude-plugins の割り振りが半日渡さなかった）。子のタスクは、この会話（属性 company.session）が出した物を、受けたタスクが替わっても数える。
  会話を引き継ぐ部署と窓口も、会話が自分で区切りと印した（--rest。属性 company.rest）ターンの終わりに、同じく窓に /clear を打つ。
  区切りかどうかは会話が役の本文の決まりで判断し、ここでは決めない。結果報告していないタスクが在る間は空にしない。
  会話が自分で compact の区切りと印した（--compact。属性 company.compact）ターンの終わりには、窓に /compact <焦点> を打ち、compact の後の
  会話の始まり（SessionStart の compact）の待ち受けが印を外して続きをさせる 1 行を渡す（compact_turn。打てないときは compact せずに訳を
  添えて起動する）。compact の費用の元が取れるか（借りるか買うかの判断の部品 rentx が buy と答える。部品が無い・答えないときは、文脈が
  強制の線〔forced_line〕に着いたか wakenames.COMPACT_FLOOR 以上）は、印のコマンドが印を付ける前に判断する（mark_judge）。結果報告していないタスクが在っても compact する。
  区切りで空にできずに次を渡すときは、空にできなかった訳を渡す字の頭とログの handed の行（unrested）に添える。入力フィールドの薄字
  （Claude Code の次の文の候補）は打ちかけの字と数えない（claudex.typed）。機械が前に打って送られずに残ったコマンドも打ちかけと
  数えず、/clear なら Enter で送り直し、ほかは Ctrl+U で消す（wakenames.own_typed・wake_window._clear_pane）。
  起動したばかりの裏の会話（claude --bg。SessionStart の startup）は、会話の記録のファイルができる（最初の文を受ける）まで、ログを
  読まずに待つ（最初の文の前に Claude Code が会話の処理を殺して起動し直すと、それまでに渡した字は処理と一緒に消える。unready）。
  結果報告していないタスクを持つ会話の記録にそのタスク番号が無ければ（渡した字が届かなかった）、タスクを 1 度だけ渡し直す（unseen）。
  区切りのターンの終わりに、会社の形の起動の設定（model・effort・[roles.settings]）が起動したとき（属性 company.launched）と違えば、
  /clear の代わりに dispatch.py --move <部署か窓口> --if-changed で起動し直す（空にするのと失う物は同じ。持ち主の手で起動し直さない）。
  起動の設定が同じでも、今のアカウントの使用率が早めに移す目安に達したか、--move の名指し（company.move-to）が在れば同じく走らせ、
  上限に当たる前の区切りでほかのアカウントへ移す（early_due。名指しが今のアカウントなら、同じアカウントのまま起動し直す。ターンの終わりごとにも見る: wake_move.py）。
  畳む部署が終わりと印した（--done。属性 company.finished）ターンの終わりには、印を外して dispatch.py --retire <部署> を会話から
  切り離して裏で走らせる（会話を止めて部屋を片付ける。--retire はこの会話を止めるので、この会話の子として待たない）。出力は受信箱の
  retires/ に残す。印は 1 度で外す（片付けられなかった部屋は --retire が訳を書いて残し、--clean の一覧で段取りが見る）。
  順番待ちにタスクが在れば畳まずに渡し、印を外す（済ませてから印し直す）。
  渡さずに待つ部署（結果報告していないタスクが在る）が、子のタスクの宛先をたどって、宛先も同じく止まり、子のタスクが宛先の
  順番待ちに積まれたままこの部署へ戻る輪を見つけたら、輪の一番古いタスクを、それが積まれた部署の会社で dispatch.py --take で既定の役の
  部署へ回す（knot・untie。タスク番号の設計の 4.3。出力は受信箱の takes/、ログに knot の行）。
  always の部署は、次のタスクを渡す前に、作業場のブランチを origin のメインブランチの先頭まで fast-forward する（follow_main。書きかけの
  commit が在れば動かさない。会話の裏の処理が動いている間は進めず、遅れていればそれを添える。lag_note）。会話が起動するときにしか読まないファイルが替われば、今のアカウントの名指し（company.move-to）を印して起動し直させる。
  new の部署は、次のタスクを渡す前に、会社の形の model・effort が起動したとき（属性 company.launched）と違えば、
  dispatch.py --move <部署> --if-changed で起動し直す（/clear は起動したときの --model・--effort を残すため。restart_due）。
  タスクを渡す・空にするなどの確かめ（checker）の前に毎回、Claude Code の入れた物の控え（installed_plugins.json）がこのプラグインの今の置き場を
  別の版と言っていれば、今の版の wake_hook.py に同じ引数とフックの入力で替わる（POSIX だけで exec。newer_self・hop。受信箱の watch.jsonl に hopped の行）。
  /reload-plugins は裏で待っている待ち受けを止めないので、替わらないと、プラグインを更新する前に立った待ち受けが前の版のまま何時間も後に渡す。
  仕事が終わらないままターンを終えた会話（受けたタスクがまだ閉じていないか、出したタスクと保留のタスクの返事を待つ。裏の処理の有無は
  問わない。work_of）で、役か受け持ちに rent_or_buy = false を書いていない部署と窓口は、知らせの無いまま keepalive の間が過ぎれば、keepalive の文で
  会話を起動してプロンプトキャッシュを切らさない（Warm・warm_for。タスク番号の設計の 3.4）。送る時刻と止め時は借りるか買うかの部品に聞き
  （keepalive_plan）、裏の処理の有無によらず送る時刻に先に compact を聞く（Warm._compact。会話に焦点を問い、答えはそのターンの終わりの
  compact_turn が読む。設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 6）。待ち受けが張った最初の周（ターンの終わり）は
  部品に聞かず、文脈が強制の線に着いたかだけを見る（Warm._turn_end。寿命より短い待ちが続く会話でも、強制の線では打つ。計画
  docs/specs/2026-10-25-compact-restart-plan.md の 4.3）。
  送らなかったとき（仕事が終わった・区切りの印が在る・keepalive が無いなど）は、訳を watch.jsonl に keepalive の skipped の行で残す（残すターンの終わりの
  決まりは warm_for）。Stop フックが、終わりの知らせが入力の待ち行列に残っているので差し戻さずにターンを終えさせたのに、その知らせで
  会話が再開しないまま LATE_WAIT が過ぎたら、Stop フックと同じ差し戻し（stops.stop_reason。数える控えも同じ）を 1 度だけ送る
  （Late・late_for）。毎回のターンの終わりに、裏の処理を残したかを控えに書く（wakestate.waiting_note。--tree が、同じタスクのまま長く動かない
  部署を出す）。
- UserPromptSubmit（`--resume`。裏で走らせない）: 人の文でターンが始まったら、部署の回答待ちの印（--wait）と区切りの印（--rest）と
  終わりの印（--done）を外す。待ち受けの送った文（keepalive・compact の焦点の問い・一時の置き場の大きさの知らせ・予約した移しができなかった知らせ）で始まるターンでは外さない（wake_compact.sent）。会話が文を読む前に済ませる（裏で走らせると、同じターンの中で会話が打った --wait より後に走って、付けたばかりの印を外しうる。
  そうなると止まる前のフックが回答待ちのタスクを「結果報告していない」と差し戻し続ける。社長室で 3 回続いた）。
- UserPromptSubmit（`--pause`。async）: 人の文でターンが始まったら、その場所の待ち受けを止める（待ち受けは印の token を書き替えるだけ）。
  窓に打ち込まれた知らせも人の文と同じに数える。席の空いた本社の待ち受け（下）も止める。

席の空いた本社（--desk が書いた窓口の会話の処理がもう動いていない）では、席に付いていない会話のターンの終わりと始まりに、渡さずに
知らせるだけの待ち受け（vacant_plan・watch_vacant）を張る。窓口宛てのタスクか知らせが届けば、席が空いていることと --desk で席に付く手で
会話を再開させる（タスク番号 cbc737）。

部署か窓口（その場所の git の設定に company.role と company.name が在る）でなければ、すぐ 0 で終わる。待つのは場所の属性
company.session の会話だけ（部署で属性に id が無ければ誰でも。窓口〔代表の clone〕は id が要る）。この会話の id と違うときは、
/clear・resume の始まりか、止まった会話の後に新しく起動した始まりで、役の本文のフックと同じ決まり（roleseat.renews。どちらのフックが先に属性を読んでも同じ答え。タスク 267afc）が真か、窓口で --desk が書いた会話の処理（company.pid）の中の会話のときだけ、属性の id を書き直して待つ。
会話を再開させる字の頭には、その会話に前に足した役の文と今の文が違えば、今の文を足す（role_hook.changed。会社の形を替えたことを、
会話を引き継いでいる部署と窓口に届ける）。確かめは印を書く前にする（待たない会話は、ほかの待ち受けの印に触らない）。

宛先の会社の名前は、--ask と --tree と同じ読み方（tree.read_info と tree.company_name）で決める。
"""

from __future__ import annotations

import os
import pathlib
import sys
import time
import typing
import deptattrs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import py311  # noqa: E402,F401 読むだけで版を確かめる
    # 部署でない場所の会話でもターンごとに走るので、頭で読むのは部署かを見分ける部品だけ。ほかは、部署と分かった後に使う関数の中で読む
    # （docs/internals.md の「起動で読む物」）
    from ports import chat, chat_proc  # noqa: E402
    import gitx  # noqa: E402
    import placeattrs  # noqa: E402
    from kit import filex  # noqa: E402
    import wakenames  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # 待ち受けは裏で走るので、古い Python（tomllib の無い 3.10 以前）でも会話を止めない。知らせは止まる前のフック
    # （orders.py stop）が会話ごとに 1 回出す
    sys.exit(0)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, MutableMapping, Sequence
    from porttypes import Payload
    from taskcore.viewtypes import LogRow
    from waketypes import WakePlan
    from wake_wait import Hopper

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def plan(payload: Payload, env: Mapping[str, str] = os.environ, attrs_of: deptattrs.Reader = placeattrs.read, parent: Callable[[], int] = chat_proc.hook_parent, same: Callable[[str | None], bool] = chat_proc.in_process) -> WakePlan | None:
    """待つなら {cwd, root, inbox, place, names, session, owner, adopt, company, job, bare, since}、待たないなら None。adopt は属性の会話の id を書き直すか。
    since は --handover で継いだ宛先の {宛先: ログの位置}（その位置より後の行だけを自分宛てと見る。wake.watch）。
    company は会社の名前（--retire に宛てる）。job は会話の裏の処理の短い id（環境変数 CLAUDE_JOB_DIR の名前。裏の会話でなければ None）。
    bare は、部署が裏の会話を最初の文を付けずに起動するか（属性 company.bare-start。wake_handoff.unready）。"""
    cwd = payload.get("cwd") or os.getcwd()
    sid = payload.get("session_id")
    attrs = attrs_of(cwd)
    if not attrs.role or not attrs.name:
        return None
    import config
    import roleseat
    from nodes import provision, tree
    from taskcore import logs
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place:
        return None
    desk = provision.desk_seat(place, common, attrs)
    if desk and not attrs.session:
        return None   # 窓口は --desk が書いた会話の id が要る（代表の clone のほかの会話に知らせを横取りさせない）
    inbox = logs.inbox_of(common)
    root = gitx.root_of(common)
    adopt = False
    if attrs.session and sid and attrs.session != sid:
        # 前の待ち受けの印の親では見分けない（フックは /bin/sh -c の子で走り、親はフックごとに違うシェル。タスク 267afc）
        if not (roleseat.renews(payload, cwd, attrs, env, lambda a: same(a.pid)) or (desk and same(attrs.pid))):
            return None   # 窓口は、--desk が書いた会話の処理（company.pid）の会話なら、ターンの終わりでも続きと見る
        adopt = True
    info = tree.read_info(root, config.folder_of(attrs.config, env), gitx)
    company = tree.company_name(root, info)
    names = wakenames.addresses(company, attrs, gitx.former_names(attrs))
    return {"cwd": cwd, "root": root, "inbox": inbox, "place": place, "names": names, "session": sid, "owner": parent(),
            "adopt": adopt, "company": company, "job": chat.job_of(env), "bare": bool(attrs.bare_start),
            "since": gitx.inherited_since(attrs)}


RESUMED: typing.Final = "resumed"   # ログの種類: 人の文で回答待ちの印が外れた（id は回答待ちだったタスク）


def resume_from_wait(payload: Payload, attrs_of: deptattrs.Reader = placeattrs.read, now: Callable[[], float] = time.time) -> None:
    """人の文でターンが始まった: 部署の会話が --wait で印した回答待ちを外す（答えを受けたので、止まる前のフックがまた結果報告を促す）。
    --rest の区切りの印と --done の終わりの印と --compact の区切りの印も外す（人と話している途中の会話を空にも畳みも compact もしない）。印を外すのは、場所の属性の会話（company.session）が文を
    受けたときだけ（同じ場所のほかの会話の文では外さない）。回答待ちを外したら、場所の会社と依頼元の受信箱のログに kind resumed を
    足す（タスクの状態をログから読めるように。docs/ledger.md）。
    待ち受けの送った keepalive の文か compact の焦点の問いか一時の置き場の大きさの知らせか予約した移しができなかった知らせ（Stop フックの asyncRewake。UserPromptSubmit も通る）で始まるターンでは
    どの印も外さない（人の答えでない。外すと keepalive に waiting と返したターンの終わりに、止まる前のフックが回答待ちのタスクの
    結果報告を促す。my_notes の ABCD で 3 回。タスク 5e3da4）。"""
    cwd = payload.get("cwd") or os.getcwd()
    attrs = attrs_of(cwd)
    # 待ち受けが打った /compact で始まるターンでは、compact の区切りの印を外さない（外すと compact の後に続きをさせる者が居ない）
    compact = not (payload.get("prompt") or "").startswith(chat.COMPACT) and attrs.value(wakenames.COMPACT)
    if not (attrs.waiting or attrs.rest or attrs.finished or compact) \
            or not placeattrs.own_talk(attrs, payload):
        return
    import wake_compact
    from nodes import deliver, provision
    if wake_compact.sent(payload.get("prompt")):
        return
    common = gitx.common_dir(cwd)
    if common:
        if attrs.waiting:   # 行を先に書く（行の後に落ちれば、待ち受けがログから印を外す。印を先に外して落ちると、ログでは回答待ちのまま残る）
            record: LogRow = {"id": attrs.waiting, "kind": RESUMED, "at": now(), "place": cwd, "session": payload.get("session_id")}
            deliver.log_each([deliver.inbox_of(common), attrs.boss_inbox], record)
        provision.mark(cwd, gitx.root_of(common), {"waiting": None, "waiting-why": None, wakenames.REST: None, wakenames.FINISHED: None,
                                                   **({wakenames.COMPACT: None, wakenames.COMPACT_FOCUS: None} if compact else {})}, gitx)


def ended_well(payload: Payload, attrs_of: deptattrs.Reader = placeattrs.read) -> None:
    """ターンが誤りなく終わった（Stop。誤りで終わったターンでは Stop の代わりに StopFailure が走る）: 使用上限か時間帯で止まった会話を
    --move --if-limited が待っている印（company.limit-hold）を外す。会話はもう続いて区切れたので、待っている処理は続きの知らせを置かずに
    やめる。人の文で外さないのは、その文のターンがまた断られることがあるため（断られたら印を残し、待っている処理が続けさせる。
    フックは同じ場所で 10 分の間に 2 度は走らないので、そのターンで新しく待ち始める処理は無い）。外すのは、場所の属性の会話がこの会話のときだけ。"""
    if chat.event(payload) != "Stop":
        return
    cwd = payload.get("cwd") or os.getcwd()
    attrs = attrs_of(cwd)
    if not attrs.limit_hold or not placeattrs.own_talk(attrs, payload):
        return
    from nodes import provision
    common = gitx.common_dir(cwd)
    if common:
        provision.mark(cwd, gitx.root_of(common), {wakenames.LIMIT_HOLD: None}, gitx)


def resume_here(payload: Payload) -> int:
    """人の文でターンが始まった（--resume。会話が文を読む前に走る）: 回答待ちと区切りの印を外す（resume_from_wait）。"""
    try:
        resume_from_wait(payload)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 回答待ちの印を外せなかった（{e}）", file=sys.stderr)
    return 0


def _pause_vacant(payload: Payload, attrs_of: deptattrs.Reader) -> None:
    """席の空いた本社の待ち受け（wake_vacant）がこの会話の物なら止める。"""
    import wake_vacant
    import wakestate
    vacant = wake_vacant.vacant_plan(payload, attrs_of=attrs_of)
    kept = wakestate.read_vacant(vacant["inbox"], vacant["place"]) if vacant else {}
    if kept.get("session") != payload.get("session_id") or kept.get("token") == "paused":
        return
    assert vacant is not None   # フックの入力には会話の id が在るので、空の控えはここに来ない
    try:
        wakestate.write_vacant(vacant["inbox"], vacant["place"], {**kept, "token": "paused"})
    except OSError as e:
        print(f"works-dispatch: 席の空いた本社の待ち受けを止められなかった（{e}）", file=sys.stderr)


def pause_here(payload: Payload) -> int:
    """人の文でターンが始まった（--pause。裏で走る）: その場所の待ち受けを止める（印の token を書き替える。印は消さない）。"""
    attrs = placeattrs.read(payload.get("cwd") or os.getcwd())
    if not attrs.role:
        return 0   # 部署でない場所（plan も vacant_plan も None）
    got = plan(payload, attrs_of=lambda _cwd: attrs)
    if not got:
        _pause_vacant(payload, lambda _cwd: attrs)
        return 0
    import wakemark
    held = wakemark.read_mark(got["inbox"], got["place"])
    if held and held.get("session") == got["session"]:
        seat = wakemark.Seat(got["inbox"], got["place"], held.get("names") or got["names"], got["session"], got["owner"])
        wakemark.claim(seat, "paused", held.get("since") or time.time())
    return 0


def _settle_ended(payload: Payload, handed: str | None, err: typing.TextIO, attrs_of: deptattrs.Reader) -> None:
    """前の版の待ち受けから替わった（wake_wait.hop）のでなければ、ターンの終わりの後始末（ended_well）を 1 回する。"""
    if handed:
        return
    try:
        ended_well(payload, attrs_of)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 使用上限で止まった会話を待つ印を外せなかった（{e}）", file=err)


def main(argv: Sequence[str] | None = None, stdin: typing.TextIO = sys.stdin, err: typing.TextIO = sys.stderr, hopper: Hopper | None = None, env: MutableMapping[str, str] = os.environ) -> int:
    argv = sys.argv[1:] if argv is None else argv
    payload = typing.cast("Payload | None", filex.stream_dict(stdin))   # JSON の物なのは filex が確かめた。フィールドは読む側が .get で読む
    if payload is None or chat.in_subagent(payload):
        # サブエージェントの compact の SessionStart。待ち受けは本体の会話に 1 本だけ。立てると本体の待ち受けを替え、keepalive の時計を
        # 落とし（Stop でないので持たない。タスク番号 5ccb69 の部署では 21 分間に 9 回替わり、1 本も送られなかった）、知らせをサブエージェントへ渡しうる
        return 0
    if argv[:1] == ["--resume"]:
        return resume_here(payload)
    if argv[:1] == ["--pause"]:
        return pause_here(payload)
    # 前の版の待ち受けから替わった（wake_wait.hop）。フックの入力は何時間も前の物なので、ターンの終わりの後始末（ended_well）はもう
    # 完了していて、繰り返さない。印は外す（ここから起動する --retire などの子に継がせない）
    handed = env.pop(wakenames.HANDED_OVER, None)
    attrs = placeattrs.read(payload.get("cwd") or os.getcwd())
    if not attrs.role:
        return 0   # 部署でない場所（plan も vacant_plan も None）
    _settle_ended(payload, handed, err, lambda _cwd: attrs)
    got = plan(payload, attrs_of=lambda _cwd: attrs)
    if not got:
        import wake_vacant
        vacant = wake_vacant.vacant_plan(payload, attrs_of=lambda _cwd: attrs)
        return wake_vacant.watch_vacant(vacant, err) if vacant else 0
    import wake_wait
    return wake_wait.wait(got, payload, argv, err, hopper or wake_wait.Hopper(), env, handed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 待ち受けの誤りで会話を再開させない（終了の値 2 だけが会話を再開させる。1 は訳を残して終わる）
        print(f"works-dispatch の待ち受けが動かなかった: {e}", file=sys.stderr)
        sys.exit(1)
