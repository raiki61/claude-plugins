"""待ち受け（wake_hook.py）が、順番待ちの次のタスクを渡す前と会話を空にする前にする確かめと準備: 起動したばかりの裏の会話を待つ（unready）・
渡した字が届いたかを見て渡し直す（unseen・again_text）・空にするか（must_clear）・起動し直すか（restart_due・early_due）・
ターンの終わりにほかのアカウントへ移すか（move_due。判断は wake_move）・
always の部署の作業場を進める（follow_main・adopt_batch・lag_note）・回答待ちのタスクを保留にする（park_waiting）・タスクを取る（claim_item）。
段を回す checker（wake_check.py）と、keepalive の時計（wake_warm.py）は持たない。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import time
import typing

import config
from kit import filex
from kit.outcome import Refused
import deptattrs
import gitx
import roleshape
from ports import chat, chat_talk
import rolelaunch
import taskmarks
import wakenames
import wakequeue
import wakestate
import wake_move
from nodes import batch, deliver, land, landqueue, landrebase, provision, role, tree

if typing.TYPE_CHECKING:
    from taskcore.ids import JobId
    import types
    from collections.abc import Callable, Mapping

    import taskclaim
    from accounttypes import MoveChoice
    from delivertypes import Parked
    from depttypes import MainFollowed, MainLag
    from porttypes import Payload, Place
    from taskcore.viewtypes import LogRow
    from wakequeue import Found
    from wakestate import Turn
    from waketypes import WakePlan

    CatchUp = Callable[[str], MainFollowed]                                  # 作業場をメインブランチの先頭へ進める口（provision.follow_main）
    Adopt = Callable[[WakePlan, deptattrs.Attrs, str], str | None]           # 束で入った中身を受け取る口（adopt_batch）
    KeyOf = Callable[[str, deptattrs.Attrs], str | None]                     # 会社の形の今の起動の設定を読む口（roleshape.launch_key）
    JudgeOf = Callable[[WakePlan, deptattrs.Attrs, bool], MoveChoice | None]   # 移すかを決める口（wake_move.judge）
    LightOf = Callable[[Payload, deptattrs.Attrs], bool]                     # 移す費用の安い時かを見る口（wake_move.light）
    Say = Callable[[WakePlan, deptattrs.Attrs], str | None]                  # 作業場を整えて、渡す字に添える文を返す口（follow_main・lag_note）


# 会話の始まり（SessionStart）のうち、会話が空で始まった物（source）。ほかの始まり（resume・compact）は前の会話を持っている
EMPTY_STARTS = ("startup", "clear")


def unready(payload: Payload, job: JobId | None, read: Callable[[str], bytes] | None = None, bare: bool = False) -> bool:
    """裏の会話（job が在る。claude --bg）がまだ最初の文を受けていないか: 起動したばかり（SessionStart の startup）で、会話の記録の
    ファイル（transcript_path）がまだ無いか、人の文の行（"type":"user"）がまだ無い。記録のファイルは最初の文を受けたときにでき、
    頭に会話の名前などの行を書いてから文の行を書く（文の行の前に待ち明けると、unseen がタスク番号を見つけられずに渡し直す）。
    裏の会話の処理は、最初の文を受ける前に Claude Code（daemon）が殺して同じ id で起動し直すことがあり、それまでに渡した字は処理と
    一緒に消える。--move で起動し直した部署の待ち受けが起動して 3 秒後に順番待ちのタスクを渡し、9 秒後に daemon がその処理を殺して
    起動し直し（Claude Code の daemon.log の「bg settled 8e817daa (killed)」「claimed-spare 8e817daa (respawn)」）、起動し直した会話は
    渡されたのを知らないまま「受けているタスクは無い」と結果報告した（2026-10-18、my_notes のタスク 4bae53。Claude Code 2.1.302）。
    殺されなければ、最初の文の前に渡した字も届く（2026-10-18 の試し。最初の文の 7 秒前に渡した字が、最初のターンの後に届いた）。
    人が端末で起動した会話は daemon が起動し直さず、最初の文を打つまで知らせを止めないよう待たない。記録の場所を知らせない
    Claude Code でも待たない。最初の文を付けずに起動する部署（bare。属性 company.bare-start。PR の部署）も待たない。最初の文は
    開く回が窓に打つ物で、打てなければ来ない。待つと、その会話には --say も渡らない（2026-12-16 に example-app の #3033 で、
    /catchup を窓に打てなかった部署に --say が 1 日近く渡らなかった。タスク 472c7a）。そのかわり、この部署では最初の文の前に渡した
    知らせが、上の 4bae53 と同じく処理と一緒に消えうる（ログの told の行は残る）。"""
    if not job or bare or chat.event(payload) != chat.START or payload.get("source") != "startup":
        return False
    path = chat_talk.transcript(payload)
    if not path:
        return False
    try:
        seen = read(path) if read else pathlib.Path(path).read_bytes()
    except OSError:
        return True
    return b'"type":"user"' not in seen


def unseen(turn: Turn, attrs: deptattrs.Attrs, git_dir: Callable[[str], str | None] | None = None) -> bool:
    """この会話が持つ結果報告していないタスク（company.ask）の字が、会話に届いていないか: 会話の記録（transcript_path）にタスク番号が無く、
    --move の最初の文（move-brief.md を読ませる）で渡した物でもない。渡した字は会話の処理が殺されると消え（unready の 4bae53）、
    ログの handed の行だけが残る。最初の文の後に処理が殺されたときも、起動し直した会話の待ち受けがここで見つける。
    確かめられないとき（記録の場所が無い・読めない・タスクの会話がこの会話でない）は届いたと見る（同じタスクを重ねて渡さない）。"""
    ask, path = attrs.ask, chat_talk.transcript(turn.payload)
    if not ask or not path or attrs.session != turn.got["session"]:
        return False
    try:
        with open(path, "rb") as f:
            seen = f.read()
    except OSError:
        return False
    if ask.encode() in seen:
        return False
    if b"move-brief.md" in seen:
        try:
            brief = pathlib.Path((git_dir or gitx.git_dir)(turn.got["cwd"]) or "", "move-brief.md").read_text(encoding="utf-8")
        except (OSError, ValueError):
            return False
        return ask not in brief
    return True


def again_text(attrs: deptattrs.Attrs, run: str) -> str:
    """届かなかったタスクを渡し直す字。タスクの本文は依頼元の受信箱の <タスク番号>-ask.md に在る。"""
    ask, boss = attrs.ask, attrs.boss or "依頼元"
    file = os.path.join(attrs.boss_inbox or "", f"{ask}-ask.md")
    where = f"{file} を読んで進めてください" if attrs.boss_inbox and os.path.isfile(file) else f"本文は {boss} に問い合わせる"
    return (f"（前に渡したタスクの字がこの会話に届いていなかった〔会話の記録にタスク番号が無い〕ので、渡し直す）タスクです（タスク番号 {ask}、"
            f"{boss} から）: {where}。終わったら、要約をファイルに書いて {deliver.deliver_command(run)} で"
            f"{boss} へ返す（足りない項目はコマンドが教える）。")


def read_part(got: WakePlan) -> list[LogRow] | None:
    """ログのうち、この場所の待ち受けが読み終えた所（wake の pos）までの行。読めなければ None（全部を読んだと見る）。"""
    pos = wakestate.read_pos(got["inbox"], got["place"])
    if pos is None:
        return None
    path = os.path.join(got["inbox"], wakenames.LOG)
    try:
        return typing.cast("list[LogRow]", filex.read_rows(path, end=pos))   # 中身は読む側が確かめる（LogRow）
    except OSError:
        return None


def must_clear(payload: Payload, attrs: deptattrs.Attrs) -> bool:
    """タスクごとに空の会話で受ける部署（fresh）が、次のタスクを受ける前に会話を空にしなければならないか。結果報告し終えていて
    （company.delivered が company.ask）、まだ空にしていない（company.cleared が違う）とき。ただし会話が空で始まった時と、保留のタスク
    （company.parked。--wait --park）が在る間を除く（空にすると、保留の答えを返す会話の中身が消える）。"""
    ask = attrs.ask
    if attrs.parked:
        return False
    if not (ask and attrs.fresh == role.FRESH and attrs.delivered == ask and attrs.cleared != ask):
        return False
    return not (chat.event(payload) == chat.START and payload.get("source") in EMPTY_STARTS)


def early_due(got: WakePlan, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ, now: Callable[[], float] = time.time) -> bool:
    """区切りで（new の部署が次のタスクを受ける前と、--rest のターンの終わりに）ほかのアカウントへ移すか（wake_move.judge。区切りは移す
    費用の安い時なので、使用率の目安の腕も効く）。移る先が在るか、--move が今のアカウントを名指した（company.move-to が今のアカウント。
    --if-changed が同じアカウントのまま起動し直す）とき真。移さないときの訳と、使えない予約を外すのは judge。設定や控えを読めなければ偽
    （タスクは渡す）。"""
    try:
        got_ = wake_move.judge(got, attrs, True, env, now)
    except Exception:  # 設定を読めなくても、タスクは渡す
        return False
    return bool(got_ and got_["to"] or attrs.move_to and attrs.move_to == attrs.account)


def follow_main(got: WakePlan, attrs: deptattrs.Attrs, catch_up: CatchUp | None = None, adopt: Adopt | None = None) -> str | None:
    """always の部署（属性 company.lifecycle が persistent）が順番待ちの次のタスクを受ける前に、作業場のブランチを origin のメインブランチの
    先頭まで fast-forward する（provision.follow_main）。always の部署の作業場はタスクのたびに作り直さないので、進めないとメインブランチに
    入れた組織の直しが効かない（2026-10-20 に my_notes の調べものが 20 commit 遅れ、費用を下げる役の定義の直しが効かなかった。タスク番号 72f7e4）。
    進めて、会話が起動するときにしか読まないファイル（.claude/ の役の定義・設定など。provision.read_at_start）が替わっていれば、
    今のアカウントの名指し（company.move-to）を印し、区切りの --move --if-changed に同じアカウントのまま起動し直させる（restart_due）。
    ほかのアカウントへ移す名指しが在れば、そのまま（移す時に起動し直す）。ブランチにメインブランチに無い commit が在れば（書きかけの作業）
    動かさない。渡す字の頭とログ（kind followed の行と、handed の行の followed）に添える文を返す（添える事が無ければ None）。何が起きてもタスクは渡す。
    同じアカウントのまま起動し直すのは --move の名指し（タスク番号 c149fa）と同じ道で、子のタスクの返事を待って会話を空にしない間は起動し直さない。
    メインブランチに無い commit が、束（[land] batch が 2 以上の会社で 1 回のゲートでまとめて入れた組）で写しがメインブランチに入った物なら、
    先に受け取って（adopt_batch）から進める（束の設計 8.2 の 5）。"""
    if attrs.lifecycle != gitx.PERSISTENT or provision.desk_seat(got["place"], gitx.common_dir(got["cwd"]), attrs):
        return None
    catch_up = catch_up or (lambda cwd: provision.follow_main(cwd, gitx))
    try:
        r = catch_up(got["cwd"])
    except Exception as e:  # 取れない・未コミットの変更と重なるなどでも、タスクは渡す
        return f"作業場のブランチをメインブランチの先頭へ進められなかったので、この作業場のまま渡す（{type(e).__name__}: {e}）"
    main, lead = r["main"], ""
    if r["status"] == "local_only":
        try:
            took = (adopt or adopt_batch)(got, attrs, main)
            r, lead = (catch_up(got["cwd"]), took + "。") if took else (r, "")
        except Exception as e:  # 受け取れなくても、タスクは渡す
            return f"束で入った中身を受け取れなかったので、この作業場のまま渡す（{type(e).__name__}: {e}）"
    if r["status"] == "local_only":
        return _local_only_note(r, main, lead)
    if r["status"] != "updated":
        return lead[:-1] or None
    return _restart_note(got, attrs, r, lead + f"作業場のブランチを {main} の先頭へ進めた（{r['behind']} 個の commit を取り込んだ）")


def _local_only_note(r: MainFollowed, main: str, lead: str) -> str:
    """メインブランチに無い commit の在るブランチは動かさない、と渡す字に添える文。"""
    return lead + (f"作業場のブランチに {main} に無い commit が {r['ahead']} 個在るので、{main} の先頭（足りない commit {r['behind']} 個）へ"
                   f"進めていない（書き換えない）。このタスクはこのブランチのまま受ける。前のタスクの書きかけなら、その依頼元に確かめてから --land で入れ、"
                   "違うなら扱いを依頼元に問う")


def _restart_note(got: WakePlan, attrs: deptattrs.Attrs, r: MainFollowed, said: str) -> str:
    """進めた後、起動するときにしか読まないファイルが替わっていれば、起動し直す印を書いて添える文を返す。said は進めたと言う頭の文。"""
    # 会社の形（tree.INFO_FILE）は起動の設定（rolelaunch.launch_key）と役の文（role_hook.changed）が別に見るので、起動し直す訳にしない
    if r["startup"] is None:   # 替わったかが分からなければ、起動し直す側に倒す（起動し直しても失う物は空にするのと同じ）
        said += "。会話が起動するときにしか読まないファイルが替わったかを比べられなかった"
    else:
        startup = [x for x in r["startup"] if x != "/".join(tree.INFO_FILE)]
        if not startup:
            return said
        files = "・".join(startup[:3]) + (f" ほか {len(startup) - 3} 件" if len(startup) > 3 else "")
        said += f"。会話が起動するときにしか読まないファイル（{files}）が替わった"
    account = attrs.account
    if not account:
        return said + "が、部署のアカウントが分からないので起動し直さない"
    if not attrs.move_to:
        try:
            provision.mark(got["cwd"], got["root"], {wakenames.MOVE_TO: account}, gitx)
        except Exception as e:  # 印を書けなくても、タスクは渡す
            return said + f"が、起動し直す印を書けないので前の起動のまま受ける（{type(e).__name__}: {e}）"
    if attrs.fresh == role.FRESH:
        return said + "ので、同じアカウントのまま起動し直してから渡す（この文が見えていれば起動し直せなかったので、前の起動のまま受ける）"
    return said + "ので、次の区切り（タスクを結果報告した後に --rest を打ったターンの終わり）で、同じアカウントのまま起動し直す"


def adopt_batch(got: WakePlan, attrs: deptattrs.Attrs, main: str) -> str | None:
    """always の部署の作業場のブランチが、前の束でメインブランチ main に写しが入った物のままなら（HEAD が束に重ねる前の先頭と同じ）、写しに
    替える（--land の受け取りと同じ手。batch.adoptable と landrebase.adopt）。受け取ったら添える文、受け取る物が無ければ None。
    束の後に commit を足した作業場（受け取りの手が onto）は替えない（足した commit は書きかけで、部署の次の --land が受け取って入れる）。"""
    root, cwd = got["root"], got["cwd"]
    info = tree.read_info(root, config.folder_of(attrs.config, os.environ), gitx)
    rules = land.read_rules(info.get("path"), attrs.role, info.get("text"))
    branch = gitx.branch(cwd)
    if rules["problems"] or rules["batch"] < 2 or not rules["queue"] or not branch:
        return None
    common = gitx.common_dir(root)
    assert common is not None   # 待ち受けを張った会社の代表の clone
    queue = os.path.join(common, rules["queue"])
    base, head = gitx.rev(cwd, f"refs/remotes/origin/{main}"), gitx.rev(cwd, "HEAD")
    hit = batch.adoptable(landqueue.batches(queue), batch.Tip(cwd, branch, head, gitx.is_clean(cwd)), base, gitx) if base and head else None
    if not hit or hit[0] != "reset":
        return None
    _, record, row = hit
    new, notes = landrebase.adopt(cwd, branch, row, "reset", gitx)
    assert new is not None   # 写しに替える手（reset）は、替えた後の HEAD を必ず返す
    provision.mark(cwd, root, {"base": record["candidate"]}, gitx)
    return "；".join([f"束（束ね役 {record.get('leader') or '-'}）でメインブランチに入った中身を受け取った（ブランチ {branch} を写し "
                     f"{new[:7]} に替えた）", *notes])


def lag_note(got: WakePlan, attrs: deptattrs.Attrs, count: Callable[[str], MainLag] | None = None) -> str | None:
    """会話の裏の処理が動いていて follow_main で作業場を進めないとき、渡す字の頭とログ（kind followed の行と、handed の行の
    followed）に添える文。always の部署の作業場がメインブランチより遅れていれば、進めていないことと足りない commit の数を書く（遅れて
    いない・always の部署でなければ None）。黙って進めずに渡すと、会話はメインブランチに入った直しの無い作業場でタスクを受け、それを
    知らない（2026-10-21 に my_notes の調べものが、裏の処理が残ったまま次のタスクを受け、followed の行も無かった。my_notes のタスク 35aa1b）。
    count は遅れを数える口（provision.lag。取り直すのは参照だけで、作業場のファイルは替えない）。何が起きてもタスクは渡す。"""
    if attrs.lifecycle != gitx.PERSISTENT or provision.desk_seat(got["place"], gitx.common_dir(got["cwd"]), attrs):
        return None
    held = "会話の裏の処理が動いているので、その足元のファイルを替えないよう、作業場のブランチをメインブランチの先頭へ進めていない"
    try:
        r = (count or (lambda cwd: provision.lag(cwd, gitx)))(got["cwd"])
    except Exception as e:  # 取れなくても、タスクは渡す
        return held + f"（遅れているかを確かめられなかった: {type(e).__name__}: {e}）"
    if not r["behind"]:
        return None
    main = r["main"]
    said = (held.replace("メインブランチ", main) + f"（{main} に有って作業場のブランチに無い commit が {r['behind']} 個）。"
            "このタスクはこのブランチのまま受ける（待ち受けがこのタスクのために後から進めることは無い）。")
    if r["ahead"]:   # follow_main の local_only と同じ扱い（書き換えない）
        return said + (f"作業場のブランチに {main} に無い commit が {r['ahead']} 個在るので、fast-forward では進められない。"
                       "前のタスクの書きかけなら、その依頼元に確かめてから --land で入れ、違うなら扱いを依頼元に問う")
    return said + f"{main} に入った直しが要るなら、裏の処理が終わってから、この会話で git merge --ff-only origin/{main} を打って進める"


def held_back(turn: Turn, attrs: deptattrs.Attrs, urgent: bool = False, at_rest: bool = False) -> str | None:
    """起動し直さない訳か None（restart_due と move_due の共通の確かめ）。どの起動し直しも止めるのは、会話の id も裏の会話の id も無い・この会話の
    起動し直しがもう走っている（company.restarting がこの会話の id。人が打って待ち受けが替わった後など。2 本走らせると同じ部署の会話が
    2 つ立ちうる）・部署の作業場がブランチに居ないか、元の clone がそのブランチを開いている（provision.task_blockers。--move が移さない）、の 3 つ。
    会話の中身と裏の処理を守るために止めるのは次の 2 つで、守れる時だけ効く。
    - 保留のタスクが在る（company.parked。起動し直すと、保留の答えを返す会話の中身が消える）: 急ぐ移し（urgent。人の予約・時間帯・選ばない線）は
      止めない。人が頼んだ移しか、待っても上限か時間帯で止まって --move --if-limited が移すので、止めても中身は残らない。区切り（at_rest。会話が
      --rest を打ったターンの終わり）も止めない。止めても /clear で空にする。新しい会話は、保留のタスクの一覧と返し方を始まりに受ける（roleparked.parked_text）。
    - 裏の処理が残る: 急ぐ移しは止めない（猶予を wake_check の _move が測る）。"""
    got = turn.got
    if attrs.parked and not (urgent or at_rest):
        return "回答待ちのまま保留にしたタスクが在る"
    if turn.payload.get("background_tasks") and not urgent:
        return "裏の処理が残っている"
    if not (attrs.job or attrs.session):
        return "会話の id が分からない（属性 company.session と company.job が空）"
    if attrs.restarting == got["session"]:
        return "この会話の起動し直しがもう走っている"
    # --task と同じ道で起動し直せない部署（ブランチの決まらない部署・元の clone がそのブランチを開いている）は、--move を走らせて断られる
    # のをターンの終わりのたびに繰り返さない。窓口は起動し直せない訳を持たないので git を読まない。元の clone のブランチは herdr を
    # 読まずに git で見る（--move の前の確かめは herdr の worktree の並びで同じ形を見る）
    common = gitx.common_dir(got["cwd"])
    if provision.desk_seat(got["place"], common, attrs):
        return None
    root = gitx.root_of(common) if common else None
    source: list[Place] = [{"path": root, "linked": False, "branch": gitx.branch(root), "workspace": None, "prunable": False}] if root else []
    return provision.task_blockers(gitx.branch(got["cwd"]), source)


EASY: typing.Final = "move"   # accounts.early の腕のうち、移す費用の安い時だけ移す急がない物（使用率の目安）。ほかの移す腕（wish・hours・limit）は急ぐ


def move_due(turn: Turn, attrs: deptattrs.Attrs, key_of: KeyOf = roleshape.launch_key, judge_of: JudgeOf | None = None, light_of: LightOf | None = None) -> tuple[str, bool, str] | Refused | None:
    """ターンの終わり（Stop）に、区切りを待たずにほかのアカウントへ移すか（wake_check の移す段）。移すなら (会社の形の今の値
    〔rolelaunch.launch_key の字〕, 移す費用の安い時か, accounts.early の腕の種類)、予約（wake_move.reserved）が在るのに移す前に止めたらその訳（Refused。
    _move がログと会話に出す）、ほかは None。腕と移る先は wake_move.judge（accounts.early）が決める:
    予約（company.move-to が今と違うアカウント）・使える時間帯の終わる手前・選ばない線（limit_percent）はいつでも、使用率の目安
    （move_early_percent）は移す費用の安い時（wake_move.light）だけ移す。文脈の長さを読むのは、目安の腕が移すと答え、タスクの区切り
    （wake_move.boundary）でもないときだけ。ほかの腕では区切りかだけを返し、--if-changed は区切りでなければ --mid-task で決め直す
    （控えを取り直して目安の腕だけが残ったとき、タスクの途中の会話を移さない）。終わりの印（company.finished。--retire が畳む）が在るとき・この会話の起動し直しがもう走っているとき（結末はその回が出す）・起動し直さない訳（held_back）が在るときは移さない。
    裏の処理か保留のタスクが在っても、予約・時間帯・選ばない線の腕（急ぐ移し）は移す答えを返す（裏の処理の猶予を待つのは wake_check の _move）。
    急がない目安の腕（EASY）は、裏の処理を止めてまでも、保留の答えを返す会話の中身を消してまでも移さない。
    今のアカウントのまま起動し直す名指し（company.move-to が今のアカウント）は、ここでは扱わない（区切りまで待つ。restart_due）。"""
    got, payload = turn.got, turn.payload
    judge_of = judge_of or wake_move.judge
    light_of = light_of or wake_move.light
    if chat.event(payload) != "Stop" or attrs.finished or attrs.restarting == got["session"]:
        return None
    try:
        got_, cheap = judge_of(got, attrs, True), wake_move.boundary(attrs)
        if got_ and got_["kind"] == EASY and not cheap:
            cheap = light_of(payload, attrs)
            if not cheap:
                got_ = judge_of(got, attrs, False)
        if not (got_ and got_["to"] and got_["to"] != attrs.account):
            return None   # 移す訳か移る先が無い（使えない予約の訳は judge がログに残す）
        # 起動し直さない訳（git を読む）は、移す先が決まってから見る（1 つのアカウントで使う人には、ターンの終わりごとに git も読まない）
        why = held_back(turn, attrs, urgent=got_["kind"] != EASY)
        key = None if why else key_of(got["cwd"], attrs)
    except Exception as e:  # 設定・控え・会社の形を読めなければ移さない（タスクと知らせは今の会話で受ける）
        return Refused(f"移すかを決められない（{type(e).__name__}: {e}）") if wake_move.reserved(attrs) else None
    if key:
        return key, cheap, got_["kind"]
    return Refused(why or "会社の形を読めない（役が無いか、読めない所がある）") if wake_move.reserved(attrs) else None


def restart_due(turn: Turn, attrs: deptattrs.Attrs, key_of: KeyOf = roleshape.launch_key, at_rest: bool = False, early_of: Callable[[WakePlan, deptattrs.Attrs], bool] = early_due) -> str | None:
    """new の部署が次のタスクを受ける前に（at_rest なら、会話を引き継ぐ部署か窓口が区切り〔--rest〕のターンの終わりに）、起動し直すか。
    起動し直すなら会社の形の今の値（rolelaunch.launch_key の字）、ほかは None。/clear は起動したときの --model・--effort・--settings を
    残すので、会社の形の起動の設定を替えたら、空にするのでなく起動し直す（6bdc72）。値が同じでも、使用上限に当たる前の区切りで
    ほかのアカウントへ早めに移すとき（early_of。early_due）は起動し直す（上限に当たってから移ると、ターンの途中で切られて作業が消える）。
    （at_rest でなければ）順番待ちが空・今の値が起動したとき（company.launched）か、前に起動し直さなかった値（company.restart-kept）と
    同じ・会社の形を読めない・裏の処理が残る・この会話の起動し直しがもう走っている（company.restarting がこの会話の id。人が打って待ち受けが
    替わった後など）・会話の id が無い・（at_rest でなければ）保留のタスクが在る・部署の作業場から --task の道で起動し直せない（この 5 つは held_back）ときは起動し直さない。"""
    got = turn.got
    if not at_rest and (attrs.fresh != role.FRESH or not wakequeue.queued(got["inbox"], got["place"])):
        return None
    if held_back(turn, attrs, at_rest=at_rest):
        return None
    try:
        key = key_of(got["cwd"], attrs)
    except Exception:  # 会社の形を読めなくても、タスクは渡す
        return None
    if key is None:
        return None
    if key not in (attrs.launched or rolelaunch.NO_FLAGS, attrs.restart_kept):
        return key
    return key if early_of(got, attrs) else None


# 待ち受けが回答待ちのタスクを保留にした訳（ログの waiting の行の auto）
AUTO_PARK = "回答待ちの間に順番待ちに次のタスクが来た"


def park_waiting(got: WakePlan, attrs: deptattrs.Attrs, now: Callable[[], float], trouble: Callable[[str, Exception], None]) -> Parked | None:
    """回答待ち（--wait）のタスクを持つ部署の順番待ちに次のタスクが在るとき、そのタスクを --park と同じに保留にして今のタスクを空ける
    （deliver.park_marks）。保留の件を返す。保留にできなければ、訳を順番待ちの先頭のタスクの held の行でログに残し（trouble）、None。ログではもう
    回答待ちでなければ、印だけを合わせて None
    （check は HOLD を返し、待ち受けが間を置いて試し直す。一度しくじったまま渡さずに黙って待ち続けない）。
    回答待ちのまま次を渡さないと、タスクの本文で日付まで待つと決めたタスクの後ろに、ほかのタスクが何日も積まれた（2026-10-31 から 4 日、
    my_notes の業務改革。タスク番号 481ed4）。保留のタスクが在る間、待ち受けは次のタスクのために会話を空にも起動し直しもしないので（must_clear・held_back）、
    答えを返す会話の中身は残る。回答待ちのタスクは A2A の input-required に当たり、ほかのタスクを止めない。"""
    why = attrs.waiting_why or "回答待ち"
    here = receiver(got)
    try:
        deliver.parked_of(attrs, strict=True)   # 保留の並びを読めなければ、行も書かない
        here.rebuild()   # 前の回が、行を書いた後に属性を書けなかったなら、ここで保留になる（同じ行を重ねない）
        if here.attrs().waiting == attrs.ask:
            here.record(deliver.park_record(attrs, got["cwd"], why, now(), auto=AUTO_PARK), [attrs.boss_inbox])
        return next((p for p in deliver.parked_of(here.attrs()) if p["id"] == attrs.ask), None)
    except (gitx.AttrError, gitx.GitError, OSError) as e:
        trouble(f"回答待ちのタスク {attrs.ask} を保留にできないので渡さずに待つ", e)
        return None


def receiver(got: WakePlan) -> taskmarks.Receiver:
    """待ち受けの席 got の、タスクを受ける場所。"""
    return taskmarks.Receiver(got["cwd"], got["root"], got["inbox"], gitx)


# ほかの部署が取っていて渡さなかったタスクを取り直す間（秒）。取るたびに受信箱のログを読み直すので、待ち受けの見直し（wake.BEAT）ごとには取らない
CLAIM_RETRY = 60


def claim_item(got: WakePlan, item: Found) -> str | Refused | None:
    """順番待ちの先頭の件 item のタスクを、この部署（clone とブランチ）が取る（taskclaim.take。同じタスクに会話を 2 本立てない。
    my_notes のタスク f0e56a）。取れば属性 company.claim に書く値、
    ほかの部署が生きた lease で持てば渡さずに待つ訳、取らずに渡すなら None（取りの仕組みが動かないときも）。"""
    try:
        import taskclaim   # 待ち受けが渡すときだけ要る。フックが読み込む物を増やさないため、ここで読む
        claimed = taskclaim.take(item.get("id"), got["root"], gitx.branch(got["cwd"]), _claim_book(taskclaim, got, item))
    except Exception:   # noqa: BLE001（取りの仕組みの外れで、タスクを渡すのを止めない）
        return None
    match claimed:
        case taskclaim.Taken(stamp):
            return stamp
        case taskclaim.Held(why):
            return Refused(why)
        case taskclaim.Skipped():
            return None
        case never:
            typing.assert_never(never)


def release_item(got: WakePlan, item: Found, stamp: str) -> str | None:
    """claim_item が取った（属性に書く値 stamp）のに、件 item をほかに取られて渡せなかったとき、取りを外す（taskclaim.release。外せなければ訳の文）。"""
    import taskclaim   # claim_item と同じ
    return taskclaim.release(stamp, _claim_book(taskclaim, got, item))


def _claim_book(claims: types.ModuleType, got: WakePlan, item: Found) -> taskclaim.Book:
    """件 item のタスクの取りを読み書きする台帳（受けた会社と頼んだ会社の受信箱）。"""
    book: taskclaim.Book = claims.Book([got["inbox"], deptattrs.Attrs.of(item.get("marks") or {}).boss_inbox], gitx)
    return book


@dataclasses.dataclass(frozen=True)
class Handoff:
    """次のタスクを渡す前に、この部署を整える口（wake_check の段が呼ぶ）。key_of は会社の形の今の model・effort を読む口（起動し直すかを
    restart_due と move_due が決める）、follow は always の部署の作業場をメインブランチの先頭へ進める口（follow_main。(席, 属性) を受け、渡す字に添える
    文か None を返す）、lag は会話の裏の処理が動いていて進めないときに代わりに呼ぶ口（lag_note。同じ形）、claim は渡す前にタスクを取る口
    （claim_item。ほかの部署が生きた lease を持てば渡さずに待つ）、release は取った後に渡せなかったときに外す口（release_item）。"""

    key_of: KeyOf = roleshape.launch_key
    follow: Say = follow_main
    lag: Say = lag_note
    claim: Callable[[WakePlan, Found], str | Refused | None] = claim_item
    release: Callable[[WakePlan, Found, str], str | None] = release_item
