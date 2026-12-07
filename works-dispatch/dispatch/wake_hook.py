#!/usr/bin/env python3
"""待ち受けのフック（タスク番号の設計 docs/specs/2026-10-17-reception-design.md の 3・4 章。仕組みは nodes/wake.py）。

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
  強制の線〔forced_line〕に着いたか wake.COMPACT_FLOOR 以上）は、印のコマンドが印を付ける前に判断する（mark_judge）。結果報告していないタスクが在っても compact する。
  区切りで空にできずに次を渡すときは、空にできなかった訳を渡す字の頭とログの handed の行（unrested）に添える。入力フィールドの薄字
  （Claude Code の次の文の候補）は打ちかけの字と数えない（claudex.typed）。待ち受けが前に打って送られずに残った /clear も打ちかけと
  数えず、Enter で送り直す（wake.own_clear）。
  起動したばかりの裏の会話（claude --bg。SessionStart の startup）は、会話の記録のファイルができる（最初の文を受ける）まで、ログを
  読まずに待つ（最初の文の前に Claude Code が会話の処理を殺して起動し直すと、それまでに渡した字は処理と一緒に消える。unready）。
  結果報告していないタスクを持つ会話の記録にそのタスク番号が無ければ（渡した字が届かなかった）、タスクを 1 度だけ渡し直す（unseen）。
  区切りのターンの終わりに、会社の形の起動の設定（model・effort・[roles.settings]）が起動したとき（属性 company.launched）と違えば、
  /clear の代わりに dispatch.py --move <部署か窓口> --if-changed で起動し直す（空にするのと失う物は同じ。持ち主の手で起動し直さない）。
  起動の設定が同じでも、今のアカウントの使用率が早めに移す目安に達したか、--move の名指し（company.move-to）が在れば同じく走らせ、
  上限に当たる前の区切りでほかのアカウントへ移す（early_due。名指しが今のアカウントなら、同じアカウントのまま起動し直す）。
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
  別の版と言っていれば、今の版の wake_hook.py に同じ引数とフックの入力で替わる（POSIX だけで exec。newer_self・hop。ログに hopped の行）。
  /reload-plugins は裏で待っている待ち受けを止めないので、替わらないと、プラグインを更新する前に立った待ち受けが前の版のまま何時間も後に渡す。
  仕事が終わらないままターンを終えた会話（受けたタスクがまだ閉じていないか、出したタスクと保留のタスクの返事を待つ。裏の処理の有無は
  問わない。work_of）で、役か受け持ちに rent_or_buy = false を書いていない部署と窓口は、知らせの無いまま keepalive の間が過ぎれば、keepalive の文で
  会話を起動してプロンプトキャッシュを切らさない（Warm・warm_for。タスク番号の設計の 3.4）。送る時刻と止め時は借りるか買うかの部品に聞き
  （keepalive_plan）、裏の処理の有無によらず送る時刻に先に compact を聞く（Warm._compact。会話に焦点を問い、答えはそのターンの終わりの
  compact_turn が読む。設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 6）。待ち受けが張った最初の周（ターンの終わり）は
  部品に聞かず、文脈が強制の線に着いたかだけを見る（Warm._turn_end。寿命より短い待ちが続く会話でも、強制の線では打つ。計画
  docs/specs/2026-10-25-compact-restart-plan.md の 4.3）。
  送らなかったとき（仕事が終わった・区切りの印が在る・keepalive が無いなど）は、訳をログに keepalive の skipped の行で残す（残すターンの終わりの
  決まりは warm_for）。Stop フックが、終わりの知らせが入力の待ち行列に残っているので差し戻さずにターンを終えさせたのに、その知らせで
  会話が再開しないまま LATE_WAIT が過ぎたら、Stop フックと同じ差し戻し（orders.stop_reason。数える控えも同じ）を 1 度だけ送る
  （Late・late_for）。毎回のターンの終わりに、裏の処理を残したかを控えに書く（wake.waiting_note。--tree が、同じタスクのまま長く動かない
  部署を出す）。
- UserPromptSubmit（`--resume`。裏で走らせない）: 人の文でターンが始まったら、部署の回答待ちの印（--wait）と区切りの印（--rest）と
  終わりの印（--done）を外す。待ち受けの送った keepalive の文か compact の焦点の問いで始まるターンでは外さない（pinged）。会話が文を読む前に済ませる（裏で走らせると、同じターンの中で会話が打った --wait より後に走って、付けたばかりの印を外しうる。
  そうなると止まる前のフックが回答待ちのタスクを「結果報告していない」と差し戻し続ける。社長室で 3 回続いた）。
- UserPromptSubmit（`--pause`。async）: 人の文でターンが始まったら、その場所の待ち受けを止める（待ち受けは印の token を書き替えるだけ）。
  窓に打ち込まれた知らせも人の文と同じに数える。席の空いた本社の待ち受け（下）も止める。

席の空いた本社（--desk が書いた窓口の会話の処理がもう動いていない）では、席に付いていない会話のターンの終わりと始まりに、渡さずに
知らせるだけの待ち受け（vacant_plan・watch_vacant）を張る。窓口宛てのタスクか知らせが届けば、席が空いていることと --desk で席に付く手で
会話を再開させる（タスク番号 cbc737）。

部署か窓口（その場所の git の設定に company.role と company.name が在る）でなければ、すぐ 0 で終わる。待つのは場所の属性
company.session の会話だけ（部署で属性に id が無ければ誰でも。窓口〔代表の clone〕は id が要る）。この会話の id と違うときは、
同じ処理の会話が /clear などで id を替えた（前の待ち受けの印の会話の id が属性の id で、印を書いた処理がこの待ち受けの親と同じか、
窓口で --desk が書いた会話の処理の番号 company.pid がこの待ち受けの親の処理に在る）ときだけ、属性の id を書き直して待つ。
会話を再開させる字の頭には、その会話に前に足した役の文と今の文が違えば、今の文を足す（role_hook.changed。会社の形を替えたことを、
会話を引き継いでいる部署と窓口に届ける）。確かめは印を書く前にする（待たない会話は、ほかの待ち受けの印に触らない）。

宛先の会社の名前は、--ask と --tree と同じ読み方（tree.read_info と tree.company_name）で決める。
"""

import contextlib
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from ports import chat, term  # noqa: E402
    import windows  # noqa: E402
    import config  # noqa: E402
    import gitx  # noqa: E402
    import role_hook  # noqa: E402
    import filex  # noqa: E402
    import installed  # noqa: E402
    import limits  # noqa: E402
    import rentx  # noqa: E402
    from nodes import accounts, batch, deliver, land, landqueue, provision, role, tree, wake  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # 待ち受けは裏で走るので、古い Python（tomllib の無い 3.10 以前）でも会話を止めない。知らせは止まる前のフック
    # （orders.py stop）が会話ごとに 1 回出す
    sys.exit(0)

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def _attrs(cwd):
    """場所の部署の属性。git の口はこのモジュールの gitx を呼ぶ時に引く（試験は gitx を偽物に替える。tests/fakegit.wire）。"""
    return gitx.worktree_attrs(cwd)


def plan(payload, env=os.environ, attrs_of=_attrs, parent=os.getppid, same=chat.in_process):
    """待つなら {cwd, root, inbox, place, names, session, owner, adopt, company, job, since}、待たないなら None。adopt は属性の会話の id を書き直すか。
    since は --handover で継いだ宛先の {宛先: ログの位置}（その位置より後の行だけを自分宛てと見る。wake.watch）。
    company は会社の名前（--retire に宛てる）。job は会話の裏の処理の短い id（環境変数 CLAUDE_JOB_DIR の名前。裏の会話でなければ None）。"""
    cwd = payload.get("cwd") or os.getcwd()
    sid = payload.get("session_id")
    attrs = attrs_of(cwd)
    if not attrs.get("role"):
        return plain_plan(cwd, sid, attrs, parent, env)
    if not attrs.get("name"):
        return None
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place:
        return None
    desk = provision.desk_seat(place, common, attrs)
    if desk and not attrs.get("session"):
        return None   # 窓口は --desk が書いた会話の id が要る（代表の clone のほかの会話に知らせを横取りさせない）
    inbox = deliver.inbox_of(common)
    root = gitx.root_of(common)
    adopt = False
    if attrs.get("session") and sid and attrs["session"] != sid:
        held = wake.read_mark(inbox, place)
        if not (held and held.get("session") == attrs["session"] and held.get("owner") == parent()
                or desk and same(attrs.get("pid"))):
            return None   # 窓口は、--desk が書いた会話の処理（company.pid）の会話なら、印が消えていても続きと見る
        adopt = True
    info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), env)), gitx)
    company = tree.company_name(root, info)
    names = wake.addresses(company, attrs, gitx.former_names(attrs))
    return {"cwd": cwd, "root": root, "inbox": inbox, "place": place, "names": names, "session": sid, "owner": parent(),
            "adopt": adopt, "company": company, "job": job_of(env), "since": gitx.inherited_since(attrs)}


job_of = chat.job_of


def plain_plan(cwd, sid, attrs, parent=os.getppid, env=os.environ):
    """役の無い会話（dispatch が --pr・--issue・一覧の回で開いた作業場。属性 company.opened）の待ち受けの plan か None。
    受けるのは場所の鍵の宛先（wake.place_address）への知らせ（--say）だけで、タスクの順番待ち・空にする・keepalive・compact は持たない
    （plain が真）。役の無い会話の窓に --say が 1 行を打っていたのをやめ、止まっている会話にも窓に打たずに届けるため（タスク番号 9dccfe）。
    dispatch が開いた作業場に限るのは、ほかの worktree（試しの一時の worktree・claude -p で回す工場の作業場など）に待ち受けを張らないため。"""
    if not attrs.get(wake.OPENED):
        return None
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place or os.path.realpath(common) == os.path.realpath(place):
        return None   # 本社（代表の clone）は窓口の席なので、役の無い会話に知らせを渡さない
    inbox = deliver.inbox_of(common)
    if not os.path.isdir(inbox):
        return None   # 受信箱が無い会社には、まだ誰も知らせていない（--say は受信箱のログに置く）
    return {"cwd": cwd, "root": gitx.root_of(common), "inbox": inbox, "place": place, "names": [wake.place_address(place)],
            "session": sid, "owner": parent(), "adopt": False, "company": None, "job": job_of(env), "since": {}, "plain": True}


def vacant_plan(payload, env=os.environ, attrs_of=_attrs, parent=os.getppid, running=chat.running, posix=os.name != "nt"):
    """席の空いた本社（代表の clone の窓口の席）で、席に付いていない会話の待ち受けの plan か None。plan が None を返した会話にだけ聞く。
    席が空いたと見るのは、--desk が書いた会話の処理（company.pid）がもう Claude Code として動いておらず、席の待ち受けの印の会話も
    生きていないとき。処理の番号の無い席（前の版の --desk が書いた物）は、席の会話が動いているかを確かめられないので見ない
    （--desk も番号の無い席は動いていると見ずに取らせるので、ここで空いたと見ると、動いている窓口の席を別の会話に取らせうる）。
    この待ち受けはタスクも知らせも渡さず、窓口宛ての物が届いたら、席が空いていることと --desk で席に付く手を会話に知らせる
    （watch_vacant）。窓口の会話を持ち主が /exit などで終え、同じ窓で別の会話を起動したまま --desk を打たないと、窓口の待ち受けが
    張られず、窓口宛てのタスクが順番待ちに積まれたまま誰にも知らされなかった（2026-11-28、guided-resolver の本社。タスク番号 cbc737）。
    Windows では張らない（None）。会話の処理が動いているかを見る口（chat.running）が Windows ではいつも偽を返し、席の待ち受けの印の
    生死（wake.alive）も印の更新の時刻でしか見ないので、動いている窓口の席を空いたと見てしまう（wake.vacant_watcher も Windows では None）。"""
    if not posix:
        return None
    cwd = payload.get("cwd") or os.getcwd()
    sid = payload.get("session_id")
    attrs = attrs_of(cwd)
    if not (sid and attrs.get("role") and attrs.get("name") and attrs.get("session") and attrs.get("pid")) or attrs["session"] == sid:
        return None
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place or os.path.realpath(common) != os.path.realpath(place):
        return None   # 本社（代表の clone）だけ。部署の場所のほかの会話は、部署の会話を戻せば済む（orders.seat_lost）
    inbox = deliver.inbox_of(common)
    if not os.path.isdir(inbox) or running(attrs["pid"]):
        return None
    held = wake.read_mark(inbox, place)
    if held and wake.alive(held):
        return None
    root = gitx.root_of(common)
    info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), env)), gitx)
    company = tree.company_name(root, info)
    return {"cwd": cwd, "root": root, "inbox": inbox, "place": place, "names": wake.addresses(company, attrs, gitx.former_names(attrs)),
            "session": sid, "owner": parent(), "company": company, "desk": attrs["name"], "seat": attrs["session"], "vacant": True}


# 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
# terms: english-begin
VACANT_NOTE = ("(works-dispatch: this conversation runs in the head office of company `{company}`, which is the seat of the front desk "
               "`{desk}`. The seated conversation `{seat}` has ended and this conversation has not taken the seat, so asks and notices "
               "for the front desk reach no one. New ones arrived: {ids} ({queued} ask(s) wait in the queue). If this conversation serves "
               "as the front desk (the owner opened it in the front desk's window and did not say otherwise), run `{run} --desk` now; the "
               "watcher at the end of this turn then hands the queue and the notices. If it must not take the seat, do not run it; tell "
               "the owner in one line that the seat is vacant and the asks wait (`{run} --tree` lists them; an asker can move one with "
               "`--take <id> --ask <company>/<role>`). You are told once per id.)")
# terms: english-end


def watch_vacant(got, err, h=term, me=lambda: chat.host()[0], attrs_of=_attrs, now=time.time, pause=time.sleep, parent=os.getppid):
    """席の空いた本社の、席に付いていない会話の待ち受け（vacant_plan）。終了の値（2 は会話に渡す字を err に出した）。
    この会話が herdr のペインの前に居る会話でなければ（talk_window。会話の中から起動した claude -p の試しなど）張らない。
    窓口宛ての順番待ちのタスクと、ログに足された窓口宛ての知らせ（wake.mine）のうち、この会話にまだ知らせていないタスク番号があれば、
    VACANT_NOTE で会話を再開させる（同じタスク番号は 1 度だけ。知らせたタスク番号とログを読んだ所は控え wake.vacant_path に会話ごとに残す）。
    タスクも知らせも渡さず、席の待ち受けの読んだ所（wake.pos_path）も進めない（席に付いた会話の待ち受けが、順番待ちとログから渡す）。
    抜けるのは、新しい待ち受けに替わった・人の文で止めた（pause_here）・会話の処理が落ちた・席に会話が付いた（属性の会話が替わった）とき。"""
    inbox, place = got["inbox"], got["place"]
    try:
        if talk_window(got["cwd"], h, [me()]) is None:
            return 0
    except term.Error:
        return 0
    log = os.path.join(inbox, wake.LOG)
    token = wake.new_token()
    kept = wake.read_vacant(inbox, place)
    mine_ = kept if kept.get("session") == got["session"] else {}
    # 初めての会話は、席の待ち受けが読んだ所から読む（席の会話が終わってからこの会話が張るまでに届いた知らせも知らせる）
    seat_pos = wake.read_pos(inbox, place)
    state = {"token": token, "session": got["session"], "owner": got["owner"], "pid": os.getpid(), "since": now(),
             "pos": mine_.get("pos", wake._size(log) if seat_pos is None else seat_pos), "told": list(mine_.get("told") or [])}
    try:
        wake.write_vacant(inbox, place, state)
    except OSError:
        return 0   # 控えを書けない（ディスクが一杯など）と、同じタスク番号を何度も知らせうるので張らない
    beat = now()
    while True:
        if (wake.read_vacant(inbox, place) or {}).get("token") != token or parent() != got["owner"]:
            return 0
        if now() - beat >= wake.BEAT:
            beat = now()
            try:
                if attrs_of(got["cwd"]).get("session") != got["seat"]:
                    return 0   # 席に会話が付いた（この会話か、ほかの会話）。付いた会話の待ち受けが渡す
            except (gitx.GitError, OSError):
                pass   # 属性を読めない回は席が替わったか分からないので、待ち受けを続ける（次の BEAT で読み直す）
        ids, pos = [q["id"] for q in wake.queued(inbox, place) if q.get("id")], state["pos"]
        if wake._size(log) > pos:
            records, state["pos"], _ = wake.read_new(log, pos)
            ids += [r["id"] for r in records if wake.mine(r, got["names"]) and r.get("id")]
        new = [i for i in dict.fromkeys(ids) if i not in state["told"]]
        if new:
            try:
                if attrs_of(got["cwd"]).get("session") != got["seat"]:
                    return 0   # ターンの途中に席に会話が付いた（BEAT より前）。付いた会話の待ち受けが渡す
            except (gitx.GitError, OSError):
                pass   # 属性を読めない回は席が替わったか分からないので、知らせる側に倒す
        state["told"] += new
        if new or state["pos"] != pos:
            try:
                wake.write_vacant(inbox, place, state)
            except OSError:
                return 0   # 知らせたタスク番号を残せないと、次の待ち受けが同じタスク番号をまた知らせるので、知らせずに抜ける
        if new:
            err.write(VACANT_NOTE.format(company=got["company"], desk=got["desk"], seat=got["seat"], ids=", ".join(new),
                                         queued=len(wake.queued(inbox, place)), run=RUN) + "\n")
            err.flush()
            return 2
        pause(wake.POLL)


# herdr が会話の手が空いたと見る状態（done はターンを終えたまま見られていない物）
IDLE = ("idle", "done")


def talk_window(cwd, h=term, pids=(), jobs=()):
    """会話を消す打ち込み（/clear）の打ち先（windows.talk_window。tomllib の無い Python でも読めるよう windows に置く）。"""
    return windows.talk_window(cwd, h, pids, jobs)


NOT_CLEARED_BACKGROUND = "裏の処理が残っている"   # clear_now が空にしない訳のうち、checker が前の会話のまま次を渡す物


def clear_now(got, payload, attrs, h=term, pause=lambda: time.sleep(1), marks=None, me=lambda: chat.host()[0], why=None):
    """止まった会話を、自分の窓に /clear を打って空にする。空になった（空にした後の会話の始まりの待ち受けが印を書いた）のを見たら
    True（属性に marks を書く。省けば、結果報告し終えた fresh の部署の company.cleared）。裏の処理が残る・会話がまだ動いている・窓の
    入力フィールドに字が在る・自分の会話の居る窓だと確かめられない（talk_window。me はこのフックを起動した Claude Code の処理の番号を返す）・
    herdr が受け付けない・打ったが空になったのを見られないときは False（印も書かない）。入力フィールドの字が、前に打って送られずに
    残った /clear（wake.own_clear。打つ直前に属性 company.clear-typed を書く）なら、打ちかけと見ずに Enter で送り直す。見られないまま True を返すと、この待ち受けは
    終わるのに次の待ち受けが張られず、順番待ちを渡す者が居なくなる（2026-10-17 に my_notes のノートの手入れで、別の窓に /clear を
    打った後に約 70 分止まった）。why に並びを渡せば、空にしなかった訳を 1 つ足す。"""
    def no(reason):
        if why is not None:
            why.append(reason)
        return False
    if payload.get("background_tasks"):
        return no(NOT_CLEARED_BACKGROUND)
    try:
        jobs = (attrs.get("job"), got.get("job"), chat.attach_id(None, payload.get("session_id")))
        pane = talk_window(got["cwd"], h, [me()], jobs)
        if pane is None:
            return no("この会話の居る窓を 1 つに確かめられない（部署の窓で attach を開けば続く）")
        if (h.agent(pane) or {}).get("agent_status") not in IDLE:
            return no("会話がまだ動いている")   # ほかの止まる前のフックがターンを続けさせたなど
        box = chat.typed(h.read(pane, 40, ansi=True))
        if box is None:
            return no("窓の入力フィールドが見えない")
        left = bool(box) and wake.own_clear(box, attrs, got["session"])   # 前に打って送られずに残った /clear は送り直す
        if box and not left:
            return no(f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」。薄字の候補は数えない）")
    except h.Error as e:
        return no(f"{term.NAME} を読めない（{e}）")

    def cleared():   # /clear の後の会話の始まりで張った待ち受けが、新しい会話の id で印を書く
        held = wake.read_mark(got["inbox"], got["place"]) or {}
        return bool(held.get("session")) and held.get("session") != got["session"]
    if not left:
        # 打った /clear が送られずに残ったとき（打った直後に会話がまた動き出したなど）、次の試しと --move・--nudge が人の字と見分ける
        provision.mark(got["cwd"], got["root"], {wake.CLEAR_TYPED: got["session"]}, gitx)
    status, detail = deliver.clear_talk(pane, h, pause, cleared, left)
    if status == "failed":
        return no(f"{chat.CLEAR} を打てない（{detail}）")
    if status != "cleared":
        return no(f"{chat.CLEAR} を打ったが、会話が空になったのを見られない")   # この待ち受けが続く（次の待ち受けが張られたかが分からない）
    provision.mark(got["cwd"], got["root"], {**(marks or {"cleared": attrs["ask"]}), wake.CLEAR_TYPED: None}, gitx)
    return True


COMPACT_LOOKS = 120   # /compact を打ってから、完了した（compact の後の会話の始まりの待ち受けが印を外した）のを見る回数（5 秒ごと。10 分）
IDLE_LOOKS = 6   # ターンの終わりの直後に会話がまだ動いていると見えたとき、手が空くのを見直す回数（5 秒ごと。--rest は次の拍で見直す）
MOVED = "会話が動いた（会話の記録にターンの行が足された）"   # compact_now が still で打たなかった訳


def still_since(path):
    """今の会話の記録の終わりから、ターンの行が足されていなければ真を返す口（compact_now の still。wake.turned）。記録の場所が
    分からなければ None（会話が動いたかを見られない）。"""
    if not path:
        return None
    try:
        start = os.path.getsize(path)
    except OSError:
        start = 0   # 記録がまだ無い・読めない（読めるようになった後の行は、全部を足された行と見る）
    return lambda: not wake.turned(path, start)[0]


def context_of(path, tail=2_000_000):
    """会話の記録（transcript_path）の最後の応答が読んだ文脈のトークン（input + cache_read + cache_creation）。読めなければ None。
    数が全部 0 の行（Claude Code が書く <synthetic> の応答。エラーや割り込みの行）は飛ばす。"""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - tail))
            lines = f.read().splitlines()
    except (OSError, TypeError):
        return None
    for line in reversed(lines):
        if b'"usage"' not in line:
            continue
        try:
            usage = (json.loads(line).get("message") or {}).get("usage") or {}
        except ValueError:  # 書きかけの行は飛ばし、前の応答の数を使う
            continue
        size = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if size:
            return size
    return None


def compact_now(got, payload, attrs, h=term, pause=lambda: time.sleep(5), me=lambda: chat.host()[0], looks=None, still=None):
    """止まった会話の窓に /compact <焦点> を打ち、完了した（compact の後の会話の始まりの待ち受けが印 company.compact を外した）のを見たら
    None。打たなかった・完了したのを見られなかった訳を返す（印は外さない）。窓の確かめは clear_now と同じ（自分の会話の居る窓・手が空いて
    いる・入力フィールドが空）。裏の処理（background_tasks）が残る会話は、herdr がターンを終えていても working と出すので、窓の会話の
    状態の代わりに still（呼ぶ側が見始めた所から、会話の記録にターンの行が足されていなければ真。still_since）で手が空いたと見る。
    still が無ければ打たない。裏の処理が残ったまま打ってよいのは、compact の後も裏の処理が動き続け、終わりの知らせが縮めた後の
    会話に届くため（2026-10-25 に手元の全アカウントの会話の記録で、裏の処理の起動と終わりの間に compact が挟まった 325 件は、どれも知らせが
    compact の後に届いた。compact の後の会話には Claude Code が動いている処理を task_status の行で添える。my_notes のタスク 807aee）。"""
    busy = payload.get("background_tasks")
    if busy and still is None:
        return NOT_CLEARED_BACKGROUND
    try:
        jobs = (attrs.get("job"), got.get("job"), chat.attach_id(None, payload.get("session_id")))
        pane = talk_window(got["cwd"], h, [me()], jobs)
        if pane is None:
            return "この会話の居る窓を 1 つに確かめられない"
        if busy:
            pause()   # Stop の直後は、窓に入力フィールドがまだ戻っていないことがある
            if not still():
                return MOVED
        for n in range(0 if busy else IDLE_LOOKS):   # Stop の直後は、herdr の会話の状態がまだ動いているのままのことがある
            if (h.agent(pane) or {}).get("agent_status") in IDLE:
                break
            if n == IDLE_LOOKS - 1:
                return "会話がまだ動いている"
            pause()
        box = chat.typed(h.read(pane, 40, ansi=True))
        if box is None:
            return "窓の入力フィールドが見えない"
        if box:
            return f"窓の入力フィールドに打ちかけの字が在る（「{box[:20]}」）"
    except h.Error as e:
        return f"{term.NAME} を読めない（{e}）"
    focus = attrs.get(wake.COMPACT_FOCUS)
    why = deliver.compact_talk(pane, h, pause, lambda: not gitx.worktree_attrs(got["cwd"]).get(wake.COMPACT),
                               f"{chat.COMPACT} {focus}" if focus else chat.COMPACT, COMPACT_LOOKS if looks is None else looks)
    return why and f"{chat.COMPACT} を{why}"


RENT = rentx.ask   # 借りるか買うかの部品（rent-or-buy）に聞く口（rentx.ask。試験が差し替える）
# keepalive の時刻の compact で、会話の skip（今は困る）を受けて延ばす回数の上限。越えたら聞かずに焦点なしで打つ（設計書
# docs/specs/2026-10-24-rent-or-buy-design.md の 6 の compact の指針 3）。延ばすたびに最悪の費用の倍率が悪くなる（同じ設計書の 2.3）ので、
# 区切りの悪い時を 2 回まで避けるだけにする。記録（受信箱のログの keepalive の行の compact）で skip の数を見てから詰める
DEFER_LIMIT = 2
# compact の焦点を問う文（keepalive の文の代わりに送る。設計書の 6 の compact の指針 2。英語なのは keepalive の文と同じく書く分を減らすため）。
# 仕事の終わり際の会話は skip: end と答え、延期の数に数えずにその待ちでは問い直さない（計画 works-dispatch/docs/specs/
# 2026-10-25-compact-restart-plan.md の 4.2。数えると、終わり際だと答えた会話を延期の上限で縮める）
CONSULT_TEXT = ("keepalive ping, and a good time to compact. Use no tools. Reply with one line naming what the summary must keep, "
                "or with skip: and the reason if compacting now would hurt. If your work is about to end, reply skip: end.")
END_SKIP = "end"   # 終わり際の skip の訳（CONSULT_TEXT の skip: end）
# 問いで増える出力のトークン（計画の 4.2 の Q_k ≈ (300 − 5)·p_o。300 は問いの答え、5 は差し替わる keepalive の答え。どちらも 2.1 で
# 測った数）。額にするのは部品で、単価は写さない（consult_output_tokens）
CONSULT_OUTPUT_TOKENS = 300 - 5
# 問いで焦点が返らない割合（計画の 4.2 の w_k。ログの consult の行で役ごとに数えるまでは 0 と置く）
CONSULT_MISS = 0
FOCUS_CHARS = 300   # 会話の答えから焦点に採る字の上限（窓に打つ 1 行）


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _epoch(text):
    """部品の時刻（ISO 8601。Z か時差付き）の秒。読めなければ None。"""
    try:
        return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def decision_key(payload):
    """部品の判断の記録に残す鍵（{"key": "<会話の id>/<8 桁の hex>"}。会話の id が無ければ空の表）。後で --rent-effect（rentfx）が、
    判断の時刻を含む待ちの実際の費用を、この鍵に結果の行として足す（docs/rent-effect.md）。"""
    sid = payload.get("session_id")
    return {"key": f"{sid}/{os.urandom(4).hex()}"} if isinstance(sid, str) and sid and len(sid) <= 180 else {}


def forced_line(got, attrs, window_of=role_hook.auto_compact_of):
    """その場所の会話の強制の線（role.forced_line。Claude Code の自動の compact の線の手前）。(トークン, None) か、無ければ (None, 訳)。"""
    window, why = window_of(got["cwd"], attrs)
    return (role.forced_line(window), None) if window else (None, why)


def forced_buy(payload, line):
    """会話の文脈が強制の線 line（forced_line。無ければ None）に着いていれば、部品に聞かずに打つ答え（reason は forced）。着いていない・
    文脈を読めないなら None。"""
    size = context_of(chat.transcript(payload)) if line else None
    if size is None or size < line:
        return None
    return {"action": "buy", "reason": "forced", "consult": False, "prep": None,
            "why": f"文脈が {size} トークンで、強制の線 {line} トークンに着いた", "context": size}


def compact_judge(payload, ttl, ask, deferred=0, answer=None, line=None):
    """compact を打つかを部品に聞く（rent-or-buy compact。文脈の大きさ・モデル・前の compact からの余分な読みの累計は部品が会話の記録から
    読む）。(部品の答え, None) か、聞けなければ (None, 訳)。ask は打つ前に会話に焦点を問うか、answer は問いへの会話の答え（2 回目）。
    line は強制の線（forced_line。無ければ None）で、会話の文脈がそこに着いていれば forced を真にして渡す（部品は聞かずに buy と答える。
    設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 2.3）。部品が答えない・buy でない（forced を知らない古い版）ときも、着いて
    いれば buy（reason は forced）を返す（部品が無い会社でも、自動の compact の線を上げた後に会話が伸び続けない）。
    問う前の判断（ask が真で answer が無い）には、問いで増える費用（CONSULT_OUTPUT_TOKENS と CONSULT_MISS）を足す（計画の 6 の足す 4）。
    その入力を知らない古い部品が断ったら（訳にその鍵の名が出る）、足さずに聞き直す。"""
    forced = forced_buy(payload, line)
    if ttl:
        facts = {"lifetime": ttl, "ask": ask, "deferred": deferred, "defer_limit": DEFER_LIMIT if ask else 0,
                 "forced": forced is not None, **decision_key(payload)}
        if answer is not None:
            facts["answer"] = answer
        consult = {"consult_output_tokens": CONSULT_OUTPUT_TOKENS, "consult_miss": CONSULT_MISS} if ask and answer is None else {}
        found, why = RENT("compact", {**facts, **consult}, chat.transcript(payload))
        if found is None and consult and "consult_" in (why or ""):   # 古い部品は知らない鍵の名を添えて断る（unknown keys）
            found, why = RENT("compact", facts, chat.transcript(payload))
    else:
        found, why = None, "キャッシュの寿命が分からない"
    if forced and (found is None or found.get("action") != "buy"):
        heard = f"部品に聞けない: {why}" if found is None else f"部品の答えは {found.get('action')!r}"
        return {**forced, "why": f"{forced['why']}（{heard}）"}, None
    return found, why


def reply_answer(reply):
    """焦点の問い（CONSULT_TEXT）への会話の答えを部品の answer の形にする。最初の空でない行が skip: で始まれば延ばす（訳はその後ろ。
    skip の後ろに : の無い字〔Skip list…〕は焦点と読む）、ほかの字なら進めて、その行を焦点にする。答えが無ければ延ばす。"""
    line = next((x.strip() for x in (reply or "").splitlines() if x.strip()), "")
    if not line:
        return {"go": False, "why": "no reply"}
    flat = unicodedata.normalize("NFKC", line)   # 全角のコロンも : と読む
    if flat[:4].lower() == "skip" and flat[4:].lstrip(" ").startswith(":"):
        return {"go": False, "why": flat[4:].lstrip(" :").strip() or "skip"}
    return {"go": True, "prep": {"focus": line[:FOCUS_CHARS]}}


def ending(answer):
    """問いへの答え（reply_answer）が終わり際の skip（skip: end。訳の頭の語が end で、その後が行末か記号）か。"""
    why = "" if answer.get("go") else str(answer.get("why") or "")
    return re.match(rf"{END_SKIP}\s*(?:$|[^\w\s])", why.strip().lower()) is not None   # end の後が語なら（end user ...）当てない


def reply_kind(answer):
    """ログの consult の行に書く答えの種類（focus・end・skip・none。読めない答えは consult_answer が unreadable と書く）。"""
    if answer.get("go"):
        return "focus"
    return "end" if ending(answer) else "none" if answer.get("why") == "no reply" else "skip"


def compact_log(got, attrs, now=time.time, **extra):
    """受信箱のログに compact の行を残す（印のコマンドの判断と、compact を打った口。計画の 6 の足す 7 と 8 の測り。to が無いので知らせ
    としては読まれない）。書けなくても止めない。"""
    row = {"kind": "compact", "at": now(), "place": got["cwd"], "session": got["session"], "ask": attrs.get("ask"), **extra}
    try:
        deliver.log(got["inbox"], row)
    except OSError as e:
        filex.warn(f"注記: compact の行をログに書けない（{e}）")


def consult_answer(got, payload, attrs, ttl_of=role_hook.cache_ttl_of, line_of=forced_line):
    """keepalive の時刻に compact の焦点を問うた（Warm が CONSULT_TEXT を送った）ターンの終わり（Stop）に、
    会話の最後の答えを読んで部品に 2 回目の判断を聞く。打つなら compact の印（company.compact・company.compact-focus）を付けて、
    印を足した属性を返す。打たないなら延ばした回数を 1 足し、attrs をそのまま返す。問うていない・そのターンが問いで始まっていない（間に人の文などが入った）なら何もしない。
    終わり際の skip（skip: end。ending）は延ばした回数に数えず、控えの ending を立てて、その待ちでは問い直さない（Warm._compact。
    次の、待ち受けの送った文で始まっていないターンの終わりに warm_for が下ろす）。ログの keepalive の行の reply に、答えの種類
    （reply_kind か unreadable・interrupted）を書く（計画の 6 の足す 7）。"""
    inbox, place, session = got["inbox"], got["place"], got["session"]
    mine = wake.compact_state(inbox, place, session)
    if not mine["asked"]:
        return attrs
    kept = {"deferred": mine["deferred"], "ending": mine["ending"]}
    got_reply = chat.last_reply(payload)
    if got_reply is None or CONSULT_TEXT not in got_reply[1]:
        wake.compact_note(inbox, place, session, **kept)   # 延ばした回数は足さない（次の keepalive の時刻にまた問う）
        warm_log(got, attrs, [], status="skipped", reply="unreadable" if got_reply is None else "interrupted",
                 detail="会話の記録を読めず、焦点の問いへの答えを読めない" if got_reply is None
                 else "そのターンが焦点の問いで始まっていない（間に人の文か知らせが入った）ので、答えを読まない")
        return attrs
    reply = got_reply[0]
    answer = reply_answer(reply)
    found, why = compact_judge(payload, ttl_of(got["cwd"], attrs), True, kept["deferred"], answer, line_of(got, attrs)[0])
    row = {"status": "answered", "answer": answer, "reply": reply_kind(answer)}
    if found and found["action"] == "buy":
        prep = found.get("prep") if isinstance(found.get("prep"), dict) else answer.get("prep")   # 強制の buy は prep を返さない
        focus = (prep or {}).get("focus")
        marks = {wake.COMPACT: session, wake.COMPACT_FOCUS: " ".join(str(focus).split()) if focus else None}
        provision.mark(got["cwd"], got["root"], marks, gitx)
        wake.compact_note(inbox, place, session, **kept, judged=True, forced=found.get("reason") == "forced")
        warm_log(got, attrs, [], **row, compact=found.get("reason"))
        return {**attrs, **marks}
    if ending(answer):
        wake.compact_note(inbox, place, session, deferred=kept["deferred"], ending=True)
    else:
        wake.compact_note(inbox, place, session, **{**kept, "deferred": kept["deferred"] + (1 if found else 0)})
    warm_log(got, attrs, [], **row, compact=found.get("reason") if found else why)
    return attrs


def mark_judge(cwd, attrs, transcript, ttl_of=role_hook.cache_ttl_of, line_of=forced_line):
    """--compact の印を打った時に、compact の費用の元が取れるか（計画の 4.2。compacts.compact_here が呼ぶ）。transcript はその会話の
    記録（無ければ None）。{worth, why, context, reason, spent, compact_cost} を返す。worth は、取れるなら真、取れないなら偽、記録を
    読めず決められないなら None（呼ぶ側は印を書く）。部品が答えれば、その action で決める（問いの費用は入れない。印のコマンドの要求は
    判断より前に払い終わっている）。答えなければ、文脈が強制の線に着いたか wake.COMPACT_FLOOR 以上かで決める。"""
    size = context_of(transcript) if transcript else None
    if size is None:   # 部品も同じ記録から読むので、聞かない
        return {"worth": None, "context": None, "reason": None, "spent": None, "compact_cost": None,
                "why": "会話の記録が見つからない" if not transcript else "会話の記録から文脈の大きさを読めない"}
    payload = chat.payload_of(attrs.get("session"), transcript)
    found, heard = compact_judge(payload, ttl_of(cwd, attrs), False, line=line_of({"cwd": cwd}, attrs)[0])
    row = {"context": size, "reason": None, "spent": None, "compact_cost": None}
    if found:
        row.update(reason=found.get("reason"), spent=found.get("spent"), compact_cost=found.get("compact_cost"))
        if found["action"] == "buy":
            return {**row, "worth": True, "why": found.get("why")}
        return {**row, "worth": False, "why": f"借りるか買うかの部品が、まだ compact の費用の元が取れないと答えた（{found.get('why')}）"}
    if size < wake.COMPACT_FLOOR:
        return {**row, "worth": False, "reason": "floor",
                "why": f"文脈が {size} トークンで、{wake.COMPACT_FLOOR} トークンより小さく、compact の費用の元が取れない（{heard}）"}
    return {**row, "worth": True, "reason": "floor", "why": f"文脈が {size} トークンで、{wake.COMPACT_FLOOR} トークン以上（{heard}）"}


def compact_turn(got, payload, attrs, h=term, me=lambda: chat.host()[0], pause=None, looks=None, ttl_of=role_hook.cache_ttl_of,
                 line_of=forced_line):
    """会話が compact の区切りと印した（--compact）か、keepalive の時刻の判断で印を付けた（consult_answer）ターンの終わり（Stop）か、
    compact の後の会話の始まり（SessionStart の compact）に、check が返す物。印がこの会話の物でなければ None。費用の判断は
    印を付けた時に完了している（--compact は compacts.compact_here が mark_judge で、keepalive の時刻は consult_answer で。印からターンの
    終わりまでに、前の compact から余分に読んだ額は減らない）ので、ここでは判断し直さずに打つ。判断で付けた印
    （wake.compact_state の judged）は、打てなければ会話を起動せずに印を外す（会話は待ちを続ける）。打てたら、ログの compact の行に
    打った口（mark か keepalive。keepalive の時刻の判断が強制の線で付けた印なら forced）を書く。"""
    if chat.event(payload) == "Stop" and not attrs.get(wake.REST) and not attrs.get(wake.FINISHED):
        attrs = consult_answer(got, payload, attrs, ttl_of, line_of)
    if not attrs.get(wake.COMPACT) or attrs.get(wake.COMPACT) != got["session"]:
        return None
    clear = {wake.COMPACT: None, wake.COMPACT_FOCUS: None}
    judged = wake.compact_state(got["inbox"], got["place"], got["session"])
    mouth = "forced" if judged["forced"] else "keepalive" if judged["judged"] else "mark"
    judged = judged["judged"]
    focus = attrs.get(wake.COMPACT_FOCUS)
    if chat.event(payload) == chat.START and payload.get("source") == "compact":
        provision.mark(got["cwd"], got["root"], clear, gitx)
        wake.compact_forget(got["inbox"], got["place"])
        said = f"。焦点: {focus}" if focus else ""
        if judged:
            return "wake", (f"（待ちの間に、費用の判断で会話を compact した{said}。compact の前に受けていたタスクと待っていた物を要約から読む。"
                            "待つ物がまだ届いていなければ、そのままターンを終える。裏の処理の終わりの知らせは compact の後にも届く）")
        return "wake", (f"（区切り〔--compact〕で会話を compact した{said}。compact の前に受けていたタスクと"
                        "次の手を要約から読み、続ける。続きが回答待ちなどで今は無ければ、そのままターンを終える。裏の処理の終わりの知らせは"
                        " compact の後にも届く）")
    if chat.event(payload) != "Stop" or attrs.get(wake.REST) or attrs.get(wake.FINISHED):
        return None
    still = still_since(chat.transcript(payload))   # 裏の処理が残るときに、窓の会話の状態の代わりに見る（compact_now）
    why = compact_now(got, payload, attrs, h, me=me, looks=looks, still=still, **({"pause": pause} if pause else {}))
    if why is None:
        compact_log(got, attrs, status="compacted", mouth=mouth, focus=bool(focus))
        return "end", None   # compact の後の会話の始まりの待ち受けが、続きをさせる
    if why == MOVED and not judged:
        return None   # 会話は裏の処理の知らせで動いている。起動せずに印を残し、そのターンの終わりにまた試す
    provision.mark(got["cwd"], got["root"], clear, gitx)
    if judged:
        mine = wake.compact_state(got["inbox"], got["place"], got["session"])
        wake.compact_note(got["inbox"], got["place"], got["session"], deferred=mine["deferred"], ending=mine["ending"])
        warm_log(got, attrs, [], status="compact-failed", detail=why)
        return None   # 判断で付けた印は会話が頼んだ物でないので、起動せずに待ちを続ける（次の keepalive の時刻にまた判断する）
    return "wake", (f"（区切り〔--compact〕で compact できなかった: {why}。この会話のまま続ける。続きが今は無ければ、そのままターンを"
                    "終える）")


DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")
RUN = " ".join(shlex.quote(pathlib.Path(x).as_posix()) for x in (sys.executable, DISPATCH_PY))   # roster.RUN と同じ字
RETIRES = "retires"   # 受信箱の下の、--retire を走らせた出力の置き場
MOVES = "moves"   # 受信箱の下の、--move を走らせた出力の置き場（limit_hook.py と同じ）


def _run_logged(argv, folder, label, cwd, spawn, now, detach):
    """argv を会話から切り離して走らせ、出力を folder/<label の英数字>-<秒>.log に残す（detach が既定の None なら、POSIX で本物の Popen のとき
    detached の殻で走らせ、終わりの値を .done に書く）。(出力のファイル, 終わりを見る口〔殻なら _DoneFile、そうでなければ spawn の返り値〕)。
    走らせられなければ OSError。"""
    out = os.path.join(folder, f"{''.join(c for c in label if c.isalnum())}-{int(now())}.log")
    detach = os.name != "nt" and spawn is subprocess.Popen if detach is None else detach
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if detach:
        done = out[:-len(".log")] + ".done"
        spawn(wake.detached(argv, out, done), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True).wait()
        return out, _DoneFile(done)
    with open(out, "w", encoding="utf-8") as f:
        return out, spawn(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)


def retire_later(got, attrs, spawn=subprocess.Popen, now=time.time, detach=None):
    """終わりと印した畳む部署（--done）の印を外し、dispatch.py --retire <会社/部署> を会話から切り離して裏で走らせる。走らせたら True。
    走らせられなければ、残った訳を属性に書いて False（印は外したまま。打ち直しはしない）。detach（既定は POSIX で本物の Popen のとき）
    なら detached の殻で走らせ、終わりの値を .done に書く（0 でなければ --tree と --todo が出す。health.py）。"""
    name = attrs["name"]
    argv = ([sys.executable, "-u", DISPATCH_PY, "--retire", f"{got['company']}/{name}"]
            + (["--config", attrs["config"]] if attrs.get("config") else []))
    provision.mark(got["cwd"], got["root"], {wake.FINISHED: None}, gitx)
    try:
        _run_logged(argv, os.path.join(got["inbox"], RETIRES), name, got["root"], spawn, now, detach)
    except OSError as e:
        provision.mark(got["cwd"], got["root"], {wake.RETIRE_KEPT: f"--retire を走らせられなかった（{e}）"}, gitx)
        return False
    return True


# 会話の始まり（SessionStart）のうち、会話が空で始まった物（source）。ほかの始まり（resume・compact）は前の会話を持っている
EMPTY_STARTS = ("startup", "clear")


def unready(payload, job, read=None):
    """裏の会話（job が在る。claude --bg）がまだ最初の文を受けていないか: 起動したばかり（SessionStart の startup）で、会話の記録の
    ファイル（transcript_path）がまだ無いか、人の文の行（"type":"user"）がまだ無い。記録のファイルは最初の文を受けたときにでき、
    頭に会話の名前などの行を書いてから文の行を書く（文の行の前に待ち明けると、unseen がタスク番号を見つけられずに渡し直す）。
    裏の会話の処理は、最初の文を受ける前に Claude Code（daemon）が殺して同じ id で起動し直すことがあり、それまでに渡した字は処理と
    一緒に消える。--move で起動し直した部署の待ち受けが起動して 3 秒後に順番待ちのタスクを渡し、9 秒後に daemon がその処理を殺して
    起動し直し（Claude Code の daemon.log の「bg settled 8e817daa (killed)」「claimed-spare 8e817daa (respawn)」）、起動し直した会話は
    渡されたのを知らないまま「受けているタスクは無い」と結果報告した（2026-10-18、my_notes のタスク 4bae53。Claude Code 2.1.302）。
    殺されなければ、最初の文の前に渡した字も届く（2026-10-18 の試し。最初の文の 7 秒前に渡した字が、最初のターンの後に届いた）。
    人が端末で起動した会話は daemon が起動し直さず、最初の文を打つまで知らせを止めないよう待たない。記録の場所を知らせない
    Claude Code でも待たない。"""
    if not job or chat.event(payload) != chat.START or payload.get("source") != "startup":
        return False
    path = chat.transcript(payload)
    if not path:
        return False
    try:
        seen = read(path) if read else pathlib.Path(path).read_bytes()
    except OSError:
        return True
    return b'"type":"user"' not in seen


def unseen(got, payload, attrs, git_dir=None):
    """この会話が持つ結果報告していないタスク（company.ask）の字が、会話に届いていないか: 会話の記録（transcript_path）にタスク番号が無く、
    --move の最初の文（move-brief.md を読ませる）で渡した物でもない。渡した字は会話の処理が殺されると消え（unready の 4bae53）、
    ログの handed の行だけが残る。最初の文の後に処理が殺されたときも、起動し直した会話の待ち受けがここで見つける。
    確かめられないとき（記録の場所が無い・読めない・タスクの会話がこの会話でない）は届いたと見る（同じタスクを重ねて渡さない）。"""
    ask, path = attrs.get("ask"), chat.transcript(payload)
    if not ask or not path or attrs.get("session") != got["session"]:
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
            brief = pathlib.Path((git_dir or gitx.git_dir)(got["cwd"]) or "", "move-brief.md").read_text(encoding="utf-8")
        except (OSError, ValueError):
            return False
        return ask not in brief
    return True


def again_text(attrs, run):
    """届かなかったタスクを渡し直す字。タスクの本文は依頼元の受信箱の <タスク番号>-ask.md に在る。"""
    ask, boss = attrs["ask"], attrs.get("boss") or "依頼元"
    file = os.path.join(attrs.get("boss-inbox") or "", f"{ask}-ask.md")
    where = f"{file} を読んで進めてください" if attrs.get("boss-inbox") and os.path.isfile(file) else f"本文は {boss} に問い合わせる"
    return (f"（前に渡したタスクの字がこの会話に届いていなかった〔会話の記録にタスク番号が無い〕ので、渡し直す）タスクです（タスク番号 {ask}、"
            f"{boss} から）: {where}。終わったら、要約をファイルに書いて {deliver.deliver_command(run)} で"
            f"{boss} へ返す（足りない項目はコマンドが教える）。")


def open_children(got, attrs, records=None, read=None):
    """この部署が出して、まだ閉じていないタスク番号の並び。数えるのは、タスクの行の from が部署（今の名前か前の名前で、場所が部署の
    作業場の中）で、今の会話が出した物（前の会話が残した古い行で順番待ちを止めない）。今の会話が出した物とは、会話の id（got の
    session か、属性 company.session）が同じ物と、今の会話が始まった後に出した物。始まりは、今のタスク（company.ask）を渡した時から、
    空にしないまま渡した（handed の kept）タスクを前へたどった、最初のタスクを渡した時（子の返事を待つ間も次のタスクを前の会話のまま渡すので、
    次のタスクの結果報告で空にすると、子の返事を受ける会話が黙って居なくなる。compact・resume で会話の id が替わっても、時刻で数え落とさない。
    会話の id の無い古い版の行も時刻で数える）。閉じたとみるのは、待ち受けが読み終えた所（read。省けばログの全部）までに、
    その番号への結果報告・中止・回して閉じる、の行が在る物（返事の知らせを会話が受ける前に空にしない）。"""
    root = _root_of(got["cwd"])
    names = {attrs.get("name"), *gitx.former_names(attrs)} - {None}
    talk = got.get("session") or attrs.get("session")
    rows = deliver.records(got["inbox"]) if records is None else records
    seen = rows if read is None else read
    # 渡し直し（again）は受けた時を動かさない（unseen）
    handed = [r for r in rows if r.get("kind") == "handed" and not r.get("again")
              and filex.inside(r.get("place") or "", root)]
    first = max((i for i, r in enumerate(handed) if r.get("id") == attrs.get("ask")), default=None)
    while first and handed[first].get("kept"):
        first -= 1
    since = 0 if first is None else handed[first].get("at") or 0

    def ours(sender, at):
        said = sender.get("session")
        return bool(said and said == talk) or at >= since
    mine = {r["id"] for r in rows if r.get("kind") == "ask" and r.get("id")
            and (r.get("from") or {}).get("name") in names and ours(r.get("from") or {}, r.get("at") or 0)
            and filex.inside((r.get("from") or {}).get("place") or "", root)}
    return sorted(mine - deliver.closed_ids(seen))


def _read_part(got):
    """ログのうち、この場所の待ち受けが読み終えた所（wake の pos）までの行。読めなければ None（全部を読んだと見る）。"""
    pos = wake.read_pos(got["inbox"], got["place"])
    if pos is None:
        return None
    path = os.path.join(got["inbox"], wake.LOG)
    try:
        read = filex.read_jsonl(path, end=pos)
    except OSError:
        return None
    if read.bad:
        filex.warn("注記: " + filex.bad_text(path, read.bad) + "（その行を飛ばして読んだ）")
    return read.rows


TAKES = "takes"   # 受信箱の下の、輪をほどく --take を走らせた出力の置き場
RESUMED = "resumed"   # ログの種類: 人の文で回答待ちの印が外れた（id は回答待ちだったタスク）
KNOT = "knot"     # ログの種類: 回答待ちの輪を見つけ、輪のタスクを --take で回した（chain に輪の部署の名前、edges に輪のタスク）


UNTIE_TRIES = 3   # 1 つの待ち受けが同じ輪のタスクを回す回数の上限（最初の回を含む。--take が 0 以外で終わったときだけ回し直す）


def _root_of(path):
    return os.path.realpath(gitx.toplevel(path) or path)


def blocked(attrs, inbox, place):
    """部署がターンを終えて（待ち受けが動いている）、順番待ちを渡さずに止まっているか: 受けたタスクを結果報告していない。結果報告し終えた
    fresh の部署は、子のタスクの返事を待って空にしない間も、順番待ちを前の会話のまま渡すので、止まっていると見ない。"""
    return bool(wake.pending(attrs)) and wake.watching(inbox, place)


def queued_children(children, records):
    """子のタスクのうち、宛先の部署の順番待ちに積まれたまま（まだ渡っていない）物の並び [(子の番号, 宛先の部署の場所)]。宛先はログの
    その番号の最後のタスクの行の to.path（--take で回し直されたら、回した先）。"""
    out = []
    for c in children:
        dest = next(((r.get("to") or {}).get("path") for r in reversed(records)
                     if r.get("kind") == "ask" and r.get("id") == c and isinstance(r.get("to"), dict)), None)
        common, place = (gitx.common_dir(dest), gitx.git_dir(dest)) if dest and os.path.isdir(dest) else (None, None)
        if not common or not place:
            continue
        inbox = deliver.inbox_of(common)
        item = wake.find(inbox, c)
        if item and os.path.dirname(item["path"]) == wake.queue_dir(inbox, place):
            out.append((c, _root_of(dest)))
    return out


def knot(got, attrs, children, records=None):
    """この部署が渡さずに止まっている間に、回答待ちが輪になっているか。輪なら、ほどく 1 つの輪のタスクの並び [(タスク番号, 頼んだ部署の名前,
    積まれた部署の名前, 積まれた部署の場所)]（先頭がほどくタスク）、輪でなければ None。
    たどるのは「止まっている部署（blocked）が出して返事の来ていないタスクが、ほかの部署の順番待ちに積まれたまま」の線だけ。会社を
    またぐタスクも、タスクの行の宛先の場所からその会社の受信箱を読んでたどる。children はこの部署の子のタスク（open_children）。
    ほどくタスクは、この部署からたどれて、この部署へ戻れる部署どうしの線（輪に載る線）のうちタスク番号の一番小さい物（一番古く出された
    物）。輪がいくつ重なっていても、その輪のどの部署から見ても同じ線の集まりなので、どの待ち受けが見つけても同じタスクを選ぶ。"""
    here = _root_of(got["cwd"])
    rows = deliver.records(got["inbox"]) if records is None else records
    names, todo = {here: attrs.get("name") or here}, [here]
    out_of = {here: queued_children(children, rows)}
    while todo:
        node = todo.pop(0)
        for _, dest in out_of[node]:
            if dest in names:
                continue
            a = gitx.worktree_attrs(dest)
            common, place = gitx.common_dir(dest), gitx.git_dir(dest)
            if not common or not place or not a.get("role"):
                continue
            inbox = deliver.inbox_of(common)
            if not blocked(a, inbox, place):
                continue
            names[dest] = a.get("name") or dest
            out_of[dest] = queued_children(open_children({"cwd": dest, "inbox": inbox}, a), deliver.records(inbox))
            todo.append(dest)
    lines = [(c, node, dest) for node, outs in out_of.items() for c, dest in outs if dest in out_of]
    back, grew = {here}, True   # この部署へ戻れる部署（たどった部署はどれもこの部署から行ける）
    while grew:
        grew = False
        for _, node, dest in lines:
            if dest in back and node not in back:
                back.add(node)
                grew = True
    ring = [x for x in lines if x[1] in back and x[2] in back]
    if not ring:
        return None
    first = min(ring)
    came, todo = {first[2]: None}, [first[2]]   # ほどく線の先から元へ戻る道（輪の残り）
    while todo and first[1] not in came:
        node = todo.pop(0)
        for x in ring:
            if x[1] == node and x[2] not in came:
                came[x[2]] = x
                todo.append(x[2])
    path, cur = [], first[1]
    while came.get(cur):
        path.append(came[cur])
        cur = came[cur][1]
    return [(c, names[node], names[dest], dest) for c, node, dest in [first] + path[::-1]]


class UntieError(Exception):
    """untie が回す先（会社と既定の役）を決められない。訳は待ち受けがログに残す（loose）。"""


def untie(got, edges, spawn=subprocess.Popen, now=time.time, detach=None, env=os.environ):
    """回答待ちの輪（knot の返り）をほどく: 先頭のタスクを、積まれた部署の会社に、積まれた部署の受け持ちの名前を付けた作業の部署を
    立てて、dispatch.py --take <タスク番号> --ask <会社>/<既定の役> --task <受け持ち>：<タスク番号の末尾> --branch work/ask-<タスク番号の末尾> で回す
    （ブランチ名は、在るブランチとぶつかれば gitx.ask_branch の次の候補）
    （段取りが手で打っていた物。タスク番号と依頼元はそのまま）。会社と既定の役は、積まれた部署の会社の会社の形から読み、--take は
    その会社の代表の clone で打つ（回すタスクの本文の写しをその会社の受信箱に置く）。会話から切り離して走らせ、終わりを待たない
    （--take は herdr を読んで部署を立てる。取り合いは --take が順番待ちのファイルを消す所で 1 つに決まる）。出力は輪を見つけた部署の
    受信箱の takes/ に残し、ログに kind knot の行を足す。走らせたら (回したタスク番号, 終わりを見る口〔poll で終わりの値。まだなら None〕)、
    走らせられなければ None。
    会社の形を読めない・既定の役が会社の形に無いときは、回さずに UntieError を投げる。"""
    ask_id, _, owner, where = edges[0]
    attrs = gitx.worktree_attrs(got["cwd"])
    common = gitx.common_dir(where)
    root = gitx.root_of(common) if common else got["root"]
    try:
        info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), env)), gitx)
        if info.get("problems"):
            raise ValueError("; ".join(info["problems"]))
        company = tree.company_name(root, info)
        crew, why = role.default(role.load(info["path"], info["text"]), role.DEFAULT)
    except Exception as e:
        # 前は場所の名前の会社と既定の役（作業）に倒して回し、役の名前を英語で書いた会社では役の無い部署を立てえた
        raise UntieError(f"{root} の会社の形を読めない（{type(e).__name__}: {e}）") from e
    if why:
        raise UntieError(why)
    chain = [edges[0][1]] + [e[2] for e in edges]
    note = (f"（待ち受けが回したタスク: 部署どうしが互いに出したタスクの返事を待ち、順番待ちが渡らない輪になっていた（{' → '.join(chain)}。"
            f"矢印は、左の部署が出したタスクが右の部署の順番待ちに積まれたまま）。止まらないよう、このタスクを {owner} の順番待ちから"
            f"取り出し、タスク番号と依頼元はそのままに{crew}の部署で受ける。受け持ちは {owner}。）")
    tail = ask_id[-6:]
    # ブランチ名はタスクの部署の既定と同じ選び方（在るブランチとぶつかれば次の候補。my_notes のタスク e77306）
    argv = ([sys.executable, "-u", DISPATCH_PY, "--take", ask_id, "--ask", f"{company}/{crew}", "--task", f"{owner}：{tail}",
             "--branch", gitx.ask_branch(tail, gitx.branch_names(root)), "--text", note] + (["--config", attrs["config"]] if attrs.get("config") else []))
    try:   # 会話の処理が止まっても --take を止めない（restart_first と同じ殻）
        out, waiter = _run_logged(argv, os.path.join(got["inbox"], TAKES), ask_id, root, spawn, now, detach)
    except OSError:
        return None
    deliver.log(got["inbox"], {"id": ask_id, "kind": KNOT, "at": now(), "place": got["cwd"], "session": got["session"],
                               "chain": chain, "edges": [e[0] for e in edges], "out": out,
                               "detail": f"回答待ちの輪（{' → '.join(chain)}）をほどくため、タスク番号 {ask_id} を {owner} の順番待ちから"
                                         f"{company} の{crew}の部署へ回す"})
    return ask_id, waiter


def must_clear(payload, attrs):
    """タスクごとに空の会話で受ける部署（fresh）が、次のタスクを受ける前に会話を空にしなければならないか。結果報告し終えていて
    （company.delivered が company.ask）、まだ空にしていない（company.cleared が違う）とき。ただし会話が空で始まった時と、保留のタスク
    （company.parked。--wait --park）が在る間を除く（空にすると、保留の答えを返す会話の中身が消える）。"""
    ask = attrs.get("ask")
    if attrs.get(deliver.PARKED):
        return False
    if not (ask and attrs.get("fresh") == role.FRESH and attrs.get("delivered") == ask and attrs.get("cleared") != ask):
        return False
    return not (chat.event(payload) == chat.START and payload.get("source") in EMPTY_STARTS)


def early_due(got, attrs, env=os.environ, now=time.time):
    """区切りで早めにほかのアカウントへ移すか（accounts.early。使用率の目安のほか、今のアカウントが使える時間帯の外か終わる手前のときも移す）。使用率の控えは取り直さずに読む（取り直すのは --move --if-changed）。
    移る先が在るか、--move の名指し（company.move-to）が在れば真（名指しの先が上限に達していても --if-changed に渡し、訳をログに
    残して印を外させる。名指しが今のアカウントなら、--if-changed が同じアカウントのまま起動し直す）。目安に達したのに移さない（移る先が無い・達した枠がすぐ戻る）ときは偽で、訳をログに kind moved・
    status skipped で残す（使える時間帯の終わる手前で移る先の無いときも同じ。同じアカウントの同じ種類の訳は、属性 company.move-skipped で 1 度だけ）。設定や控えを読めなければ偽（タスクは渡す）。"""
    try:
        cfg = config.load(attrs.get("config"), env, missing_ok=True)
        metered = [x.name for x in cfg.accounts if x.limits]
        at = now()
        rows = accounts.rank(cfg.accounts, limits.read_limits(cfg.limits_dir, metered), cfg.limit_percent, at, None,
                             margin_minutes=cfg.hours_margin_minutes, early_percent=cfg.early_percent,
                             early_reset_hours=cfg.early_reset_hours)
        got_ = accounts.early(rows, attrs.get("account"), cfg.early_percent, cfg.early_reset_hours, at, attrs.get(wake.MOVE_TO),
                              attrs.get(wake.MOVE_KEPT))
        if got_ and not got_["to"] and not attrs.get(wake.MOVE_TO):
            seen = f"{attrs.get('account')}/{got_['kind']}"
            if attrs.get(wake.MOVE_SKIPPED) != seen:
                deliver.log(got["inbox"], {"kind": "moved", "at": at, "name": attrs.get("name"), "path": got["cwd"],
                                           "from": attrs.get("account"), "to": None, "why": wake.EARLY, "status": "skipped", "detail": got_["why"]})
                provision.mark(got["cwd"], got["root"], {wake.MOVE_SKIPPED: seen}, gitx)
        elif got_ is None and attrs.get(wake.MOVE_SKIPPED):
            provision.mark(got["cwd"], got["root"], {wake.MOVE_SKIPPED: None}, gitx)   # 目安を下回った。次に達したらまた残す
    except Exception:  # 設定を読めなくても、タスクは渡す
        return False
    return bool(attrs.get(wake.MOVE_TO) or got_ and got_["to"])


def follow_main(got, attrs, catch_up=None, adopt=None):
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
    if attrs.get("lifecycle") != gitx.PERSISTENT or provision.desk_seat(got["place"], gitx.common_dir(got["cwd"]), attrs):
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
            if took:
                r, lead = catch_up(got["cwd"]), took + "。"
        except Exception as e:  # 受け取れなくても、タスクは渡す
            return f"束で入った中身を受け取れなかったので、この作業場のまま渡す（{type(e).__name__}: {e}）"
    if r["status"] == "local_only":
        return lead + (f"作業場のブランチに {main} に無い commit が {r['ahead']} 個在るので、{main} の先頭（足りない commit {r['behind']} 個）へ"
                       f"進めていない（書き換えない）。このタスクはこのブランチのまま受ける。前のタスクの書きかけなら、その依頼元に確かめてから --land で入れ、"
                       "違うなら扱いを依頼元に問う")
    if r["status"] != "updated":
        return lead[:-1] or None
    said = lead + f"作業場のブランチを {main} の先頭へ進めた（{r['behind']} 個の commit を取り込んだ）"
    # 会社の形（tree.INFO_FILE）は起動の設定（role.launch_key）と役の文（role_hook.changed）が別に見るので、起動し直す訳にしない
    if r["startup"] is None:   # 替わったかが分からなければ、起動し直す側に倒す（起動し直しても失う物は空にするのと同じ）
        said += "。会話が起動するときにしか読まないファイルが替わったかを比べられなかった"
    else:
        startup = [x for x in r["startup"] if x != "/".join(tree.INFO_FILE)]
        if not startup:
            return said
        files = "・".join(startup[:3]) + (f" ほか {len(startup) - 3} 件" if len(startup) > 3 else "")
        said += f"。会話が起動するときにしか読まないファイル（{files}）が替わった"
    account = attrs.get("account")
    if not account:
        return said + "が、部署のアカウントが分からないので起動し直さない"
    if not attrs.get(wake.MOVE_TO):
        try:
            provision.mark(got["cwd"], got["root"], {wake.MOVE_TO: account}, gitx)
        except Exception as e:  # 印を書けなくても、タスクは渡す
            return said + f"が、起動し直す印を書けないので前の起動のまま受ける（{type(e).__name__}: {e}）"
    if attrs.get("fresh") == role.FRESH:
        return said + "ので、同じアカウントのまま起動し直してから渡す（この文が見えていれば起動し直せなかったので、前の起動のまま受ける）"
    return said + "ので、次の区切り（タスクを結果報告した後に --rest を打ったターンの終わり）で、同じアカウントのまま起動し直す"


def adopt_batch(got, attrs, main):
    """always の部署の作業場のブランチが、前の束でメインブランチ main に写しが入った物のままなら（HEAD が束に重ねる前の先頭と同じ）、写しに
    替える（--land の受け取りと同じ手。batch.adoptable と land.adopt）。受け取ったら添える文、受け取る物が無ければ None。
    束の後に commit を足した作業場（受け取りの手が onto）は替えない（足した commit は書きかけで、部署の次の --land が受け取って入れる）。"""
    root, cwd = got["root"], got["cwd"]
    info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), os.environ)), gitx)
    rules = land.read_rules(info.get("path"), attrs.get("role"), info.get("text"))
    branch = gitx.branch(cwd)
    if rules["problems"] or rules["batch"] < 2 or not rules["queue"] or not branch:
        return None
    queue = os.path.join(gitx.common_dir(root), rules["queue"])
    base, head = gitx.rev(cwd, f"refs/remotes/origin/{main}"), gitx.rev(cwd, "HEAD")
    hit = batch.adoptable(landqueue.batches(queue), branch, base, head, gitx.is_clean(cwd), cwd, gitx) if base and head else None
    if not hit or hit[0] != "reset":
        return None
    _, record, row = hit
    new, notes = land.adopt(cwd, branch, row, "reset", gitx)
    provision.mark(cwd, root, {"base": record["candidate"]}, gitx)
    return "；".join([f"束（束ね役 {record.get('leader') or '-'}）でメインブランチに入った中身を受け取った（ブランチ {branch} を写し "
                     f"{new[:7]} に替えた）", *notes])


def lag_note(got, attrs, count=None):
    """会話の裏の処理が動いていて follow_main で作業場を進めないとき、渡す字の頭とログ（kind followed の行と、handed の行の
    followed）に添える文。always の部署の作業場がメインブランチより遅れていれば、進めていないことと足りない commit の数を書く（遅れて
    いない・always の部署でなければ None）。黙って進めずに渡すと、会話はメインブランチに入った直しの無い作業場でタスクを受け、それを
    知らない（2026-10-21 に my_notes の調べものが、裏の処理が残ったまま次のタスクを受け、followed の行も無かった。my_notes のタスク 35aa1b）。
    count は遅れを数える口（provision.lag。取り直すのは参照だけで、作業場のファイルは替えない）。何が起きてもタスクは渡す。"""
    if attrs.get("lifecycle") != gitx.PERSISTENT or provision.desk_seat(got["place"], gitx.common_dir(got["cwd"]), attrs):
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


def restart_due(got, payload, attrs, key_of=role_hook.launch_key, at_rest=False, early_of=early_due):
    """new の部署が次のタスクを受ける前に（at_rest なら、会話を引き継ぐ部署か窓口が区切り〔--rest〕のターンの終わりに）、起動し直すか。
    起動し直すなら会社の形の今の値（role.launch_key の字）、ほかは None。/clear は起動したときの --model・--effort・--settings を
    残すので、会社の形の起動の設定を替えたら、空にするのでなく起動し直す（6bdc72）。値が同じでも、使用上限に当たる前の区切りで
    ほかのアカウントへ早めに移すとき（early_of。early_due）は起動し直す（上限に当たってから移ると、ターンの途中で切られて作業が消える）。
    裏の処理が残る・（at_rest でなければ）順番待ちが空・今の値が起動したとき（company.launched）か、前に起動し直さなかった値（company.restart-kept）と
    同じ・会社の形を読めない・この会話の起動し直しがもう走っている（company.restarting がこの会話の id。人が打って待ち受けが
    替わった後など。2 本走らせると同じ部署の会話が 2 つ立ちうる）・部署の作業場がブランチに居ない（detached HEAD。--move が移さない）・保留のタスクが在る（company.parked。起動し直すと、保留の答えを返す
    会話の中身が消える）ときは起動し直さない。"""
    if (attrs.get(deliver.PARKED) or not at_rest and (attrs.get("fresh") != role.FRESH or not wake.queued(got["inbox"], got["place"]))
            or payload.get("background_tasks") or not (attrs.get("job") or attrs.get("session"))
            or attrs.get(wake.RESTARTING) == got["session"]):
        return None
    if not provision.desk_seat(got["place"], gitx.common_dir(got["cwd"]), attrs) and gitx.branch(got["cwd"]) is None:
        return None   # ブランチの決まらない部署は起動し直せない（move._unbranched）。--move を走らせて断られるのをタスクのたびに繰り返さない
    try:
        key = key_of(got["cwd"], attrs)
    except Exception:  # 会社の形を読めなくても、タスクは渡す
        return None
    if key is None:
        return None
    if key not in (attrs.get(wake.LAUNCHED) or role.NO_FLAGS, attrs.get(wake.RESTART_KEPT)):
        return key
    return key if early_of(got, attrs) else None


def restart_first(got, key, spawn=subprocess.Popen, now=time.time, pause=time.sleep, parent=os.getppid, detach=None):
    """dispatch.py --move <会社/部署> --if-changed を会話から切り離して走らせ、終わるまで待つ。--move がこの会話を止めて起動し直したら
    True（新しい会話の待ち受けがタスクを渡す）。止めずに終わったら（起動し直さない・起動できない）、印を外して今の値を
    company.restart-kept に残し、False（この会話にタスクを渡す。前の model・effort のまま受ける）。--move が今は起動し直さない
    （wake.NOT_NOW。ターンの途中・打ちかけの字）で終わったときは今の値を残さない（次の区切りでまた試す）。待つ間も印の更新の時刻を進め、
    会話の処理が替わる（止められた）か待ち受けが替わったら True。detach（既定は POSIX で本物の Popen のとき）なら detached の殻で
    走らせ、殻の書く終わりの値のファイルで終わりを見る（--move は前の会話を止めても走り続け、起動し直すか、起動できなければ訳をログに書く）。"""
    attrs = gitx.worktree_attrs(got["cwd"])
    name = attrs["name"]
    argv = ([sys.executable, "-u", DISPATCH_PY, "--move", f"{got['company']}/{name}", "--if-changed"]
            + (["--config", attrs["config"]] if attrs.get("config") else []))   # -u: 途中で止まっても、そこまでの出力を残す
    provision.mark(got["cwd"], got["root"], {wake.RESTARTING: got["session"]}, gitx)
    token = (wake.read_mark(got["inbox"], got["place"]) or {}).get("token")
    try:
        _, proc = _run_logged(argv, os.path.join(got["inbox"], MOVES), name, got["cwd"], spawn, now, detach)
    except OSError:
        proc = None
    while proc is not None and proc.poll() is None:
        if parent() != got["owner"] or (wake.read_mark(got["inbox"], got["place"]) or {}).get("token") != token:
            return True
        wake.touch_mark(got["inbox"], got["place"])
        pause(wake.POLL)
    if not gitx.worktree_attrs(got["cwd"]).get(wake.RESTARTING):
        return True   # --move が前の会話を止めた
    # 今は起動し直さない（ターンの途中・打ちかけの字）で終わったなら、今の値を残さない（次の区切りで試し直す）
    later = proc is not None and proc.poll() == wake.NOT_NOW
    provision.mark(got["cwd"], got["root"], {wake.RESTARTING: None, **({} if later else {wake.RESTART_KEPT: key})}, gitx)
    return False


class _DoneFile:
    """切り離して走らせたコマンドの終わりを、殻が書く終わりの値のファイルで見る（Popen の poll と同じ形。数でない値は 1）。"""

    def __init__(self, path):
        self.path = path

    def poll(self):
        try:
            text = pathlib.Path(self.path).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not text:
            return None   # 殻が書いている途中
        return int(text) if text.isdigit() else 1


# 待ち受けが回答待ちのタスクを保留にした訳（ログの waiting の行の auto）
AUTO_PARK = "回答待ちの間に順番待ちに次のタスクが来た"


def park_waiting(got, attrs, now, trouble):
    """回答待ち（--wait）のタスクを持つ部署の順番待ちに次のタスクが在るとき、そのタスクを --park と同じに保留にして今のタスクを空ける
    （deliver.park_marks）。保留の件を返す。保留にできなければ、訳を順番待ちの先頭のタスクの held の行でログに残し（trouble）、None
    （check は HOLD を返し、待ち受けが間を置いて試し直す。一度しくじったまま渡さずに黙って待ち続けない）。
    回答待ちのまま次を渡さないと、タスクの本文で日付まで待つと決めたタスクの後ろに、ほかのタスクが何日も積まれた（2026-10-31 から 4 日、
    my_notes の業務改革。タスク番号 481ed4）。保留のタスクが在る間、待ち受けは会話を空にも起動し直しもしないので（must_clear・restart_due）、
    答えを返す会話の中身は残る。回答待ちのタスクは A2A の input-required に当たり、ほかのタスクを止めない。"""
    why = attrs.get(deliver.WAITING_WHY) or "回答待ち"
    try:
        marks, entry = deliver.park_marks(attrs, why, now())
        provision.mark(got["cwd"], got["root"], marks, gitx)
    except (gitx.AttrError, gitx.GitError, OSError) as e:
        trouble(f"回答待ちのタスク {attrs.get('ask')} を保留にできないので渡さずに待つ", e)
        return None
    record = deliver.park_record(attrs, got["cwd"], why, now(), auto=AUTO_PARK)
    for inbox in dict.fromkeys(x for x in (got["inbox"], attrs.get("boss-inbox")) if x):
        try:
            deliver.log(inbox, record)
        except OSError as e:
            filex.warn(f"注記: タスク番号 {entry['id']} を保留にしたことを {inbox} のログに書けない（{e}）")
    return entry


# ほかの部署が取っていて渡さなかったタスクを取り直す間（秒）。取るたびに受信箱のログを読み直すので、待ち受けの見直し（wake.BEAT）ごとには取らない
CLAIM_RETRY = 60


def claim_item(got, item):
    """順番待ちから取った件 item のタスクを、この部署（clone とブランチ）が取る（taskclaim.take。同じタスクに会話を 2 本立てない。
    my_notes のタスク f0e56a）。(答え〔taskclaim の TAKEN・HELD・SKIP の字〕, 属性 company.claim に書く値, 訳の文)。取りの仕組みが
    動かなければ、取らずに渡す答え。"""
    try:
        import taskclaim   # 待ち受けが渡すときだけ要る。フックが読み込む物を増やさないため、ここで読む
        return taskclaim.take(item.get("id"), got["root"], gitx.branch(got["cwd"]), [got["inbox"], (item.get("marks") or {}).get("boss-inbox")],
                              gitx)
    except Exception as e:   # noqa: BLE001（取りの仕組みの外れで、タスクを渡すのを止めない）
        return "skip", None, f"タスクを取れなかった（{e}）。取らずに渡す"


def checker(got, payload, h=term, attrs_of=_attrs, now=time.time, me=lambda: chat.host()[0],
            spawn=subprocess.Popen, restart=restart_first, key_of=role_hook.launch_key, unknot=untie, follow=follow_main, lag=lag_note,
            claim=claim_item):
    """wake.watch に渡す check（タスク番号の設計 4.2 の順）。me は clear_now に渡す（この会話の処理の番号）。spawn は --retire を起動する口。
    restart は起動し直す口（restart_first）、key_of は会社の形の今の model・effort を読む口（role_hook.launch_key）。
    unknot は回答待ちの輪をほどく口（untie。(got, 輪のタスクの並び) を受ける）。follow は always の部署の作業場をメインブランチの先頭へ
    進める口（follow_main。(got, 属性) を受け、渡す字に添える文か None を返す）。lag は会話の裏の処理が動いていて進めないときに
    代わりに呼ぶ口（lag_note。同じ形）。claim は渡す前にタスクを取る口（claim_item。ほかの部署が生きた lease を持てば渡さずに待つ）。"""
    # fresh の部署をすぐ替わる訳で空にできないときは、前の会話のまま次のタスクを渡さず wake.HOLD を返す（watch が間を置いて見直す）。
    # 順番待ちに次が在れば、渡さない訳を順番待ちの受信箱のログに 1 度だけ残す（段取りがログで見て、--nudge で動かせる）
    told, untied, follows = set(), {}, {}   # follows: 順番待ちの先頭のタスク → 作業場を進めて添える文（follow）
    claim_waits = {}   # ほかの部署が取っていて渡さなかったタスク → 次に取り直す時刻
    finishing = []   # [終わりの印を見た時刻, その時の会話の記録の大きさ]（裏の処理が残って畳むのを待つ間の猶予と、会話が動いたかを測る）。
                     # 待つのをやめたか --retire を走らせたら [None]

    def trouble(what, e):
        why = str(e) if isinstance(e, UntieError) else f"{type(e).__name__}: {e}"
        try:
            waiting = wake.queued(got["inbox"], got["place"])
            if waiting and (waiting[0].get("id"), what, why) not in told:
                told.add((waiting[0].get("id"), what, why))
                deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": now(), "place": got["cwd"],
                                           "session": got["session"], "detail": f"{what}（{why}）"})
        except Exception as e2:  # ログに書けなくても待ち受けは止めない。訳は待ち受けの出力に残す
            filex.warn(f"注記: {what}（{why}）。ログにも書けない（{type(e2).__name__}: {e2}）")

    def loose(attrs):
        # 結果報告していないタスクを持ったまま止まっている間に、回答待ちが部署をまたいで輪になっていれば（knot）、輪のタスクを 1 つ作業の
        # 部署へ回す（untie）。輪の部署はどれも、今のタスクを結果報告するまで順番待ちを渡さないので、誰も動かない（2026-10-18 に claude-plugins
        # の割り振り・点検・見直しと、my_notes の調べもの・ノートの手入れで、段取りが --take でほどくまで 2〜6 時間止まった）。同じタスクを回すのは、
        # 前に回した --take が 0 以外で終わった（ほかの待ち受けと取り合って負けた・頼み直せずに順番待ちへ戻した）ときだけ、
        # 最初の回を含めて UNTIE_TRIES 回まで。輪を読めないなど何が起きても、待ち受けは止めない（止めると渡す待ち受けが居なく
        # なる）。ただし黙らず、訳を順番待ちの先頭のタスクの held の行でログに 1 度だけ残す（段取りが --tree とログで見る）
        try:
            if not wake.queued(got["inbox"], got["place"]):
                return
            children = open_children(got, attrs, read=_read_part(got))
            if not children:
                return
            edges = knot(got, attrs, children)
            if not edges:
                return
            tries = untied.get(edges[0][0], [])
            # 終わりは _run_logged の口で見る（殻の .done は POSIX でだけ書かれる。Windows は Popen の poll）
            if tries and (len(tries) >= UNTIE_TRIES or tries[-1] and tries[-1].poll() in (None, 0)):
                return
        except Exception as e:
            return trouble("回答待ちの輪を確かめられない", e)
        try:
            ran = unknot(got, edges)
        except Exception as e:
            trouble(f"回答待ちの輪（タスク番号 {edges[0][0]}）をほどけない", e)
            ran = None
        untied[edges[0][0]] = tries + [ran and ran[1]]   # 走らせられなかった回・落ちた回（None）も数え、次の確かめで回し直す

    def check():
        attrs = attrs_of(got["cwd"])
        verdict = compact_turn(got, payload, attrs, h, me=me)
        if verdict:
            return verdict
        ask = attrs.get("ask")
        parked = None   # この回に回答待ちのまま保留にしたタスク（渡す字の頭に添える）
        if ask and attrs.get("delivered") != ask and attrs.get(deliver.WAITING) == ask and wake.queued(got["inbox"], got["place"]):
            with wake.ask_lock(got["inbox"], got["place"]):
                # 錠の中で読み直す（読んだ後に結果報告していれば、結果報告済みのタスクを保留に移さない）
                attrs = attrs_of(got["cwd"])
                ask = attrs.get("ask")
                if ask and attrs.get("delivered") != ask and attrs.get(deliver.WAITING) == ask:
                    parked = park_waiting(got, attrs, now, trouble)
                    if parked is None:
                        return wake.HOLD   # 保留にできなかった。訳はログの held の行に残し、間を置いて試し直す
                    attrs = attrs_of(got["cwd"])
                    ask = attrs.get("ask")
        if ask and attrs.get("delivered") != ask:
            if unseen(got, payload, attrs) and not any(r.get("kind") == "handed" and r.get("again") and r.get("id") == ask
                                                        and r.get("session") == got["session"] for r in deliver.records(got["inbox"])):
                # 同じ会話へ渡し直すのは 1 度まで（記録を読み違えても、ターンごとに同じタスクを重ねない）
                deliver.log(got["inbox"], {"id": ask, "kind": "handed", "at": now(), "place": got["cwd"], "session": got["session"],
                                           "again": "会話の記録にタスク番号が無い（渡した字が届かなかった）"})
                return "wake", again_text(attrs, RUN)
            if (chat.event(payload) == "Stop" and attrs.get(wake.MOVE_TO) not in (None, "", attrs.get("account"))
                    and attrs.get(wake.REST) in (got["session"], "1")):
                # --move がほかのアカウントへ移す印を付け、会話が結果報告の前に区切りと印した（--rest）。移して起動し直し、新しい会話が
                # タスクを続ける（--move の最初の文がタスクを渡す）。タスクの途中の会話は空にしない。移せなければ印を外し、この会話のまま続ける
                key = restart_due(got, payload, attrs, key_of, at_rest=True)
                if key and restart(got, key):
                    return "end", None
                if not payload.get("background_tasks"):   # 裏の処理が残る間は、終わった後のターンの終わりでまた試す
                    provision.mark(got["cwd"], got["root"], {wake.REST: None}, gitx)
            if not payload.get("background_tasks"):
                # 結果報告の前に子の返事を待ってターンを終えた部署（always の担当なども）も、輪の途中に入りうる
                loose(attrs)
            return None   # 未結果報告のタスクを持っている
        if finishing and (finishing[0] is None or not attrs.get(wake.FINISHED)):
            return None   # 畳むのを待つ間に印が外れた（人の文が始めたターンなど）。畳まず、空にもせず、次のターンの終わりに任せる
        if chat.event(payload) == "Stop" and attrs.get(wake.FINISHED) and not wake.queued(got["inbox"], got["place"]):
            # 畳む部署が終わりと印した（--done）。fresh の /clear より先に見る（空にすると印の会話が居なくなる）。
            # 裏の処理が残っていれば、終わりの知らせで始まる次のターンの終わりに畳む。ただし終わらない裏の処理（入力を待ったまま
            # 止まったコマンドなど）では次のターンが来ないので、wake.RETIRE_GRACE 秒を過ぎたら会話ごと止めて畳む（--done が結果報告・
            # メインブランチへ入ったこと・回答待ちの無いことを確かめた後の処理で、タスクに要らない。2026-11-11 に my_notes の調べものが、
            # 読む物の無い cat が入力を待つ裏の処理を残し、約 1 日畳まれなかった。タスク番号 471732）
            # 待つ間に会話が動いた（裏の処理の終わりの知らせで次のターンが始まった）なら、そのターンの終わりの待ち受けに任せる
            # （このターンの終わりの裏の処理の一覧は古く、動いている会話を止めない）。会話の記録の場所が分からなければ待てないので、
            # 前と同じく次のターンの終わりに任せる
            left = payload.get("background_tasks")
            path = chat.transcript(payload)
            if left and not path:
                return None
            if left and finishing and wake.turned(path, finishing[1])[0]:
                finishing[:] = [None]
                return None
            if not finishing:
                finishing.extend([now(), os.path.getsize(path) if left and os.path.exists(path) else 0])
                if left:
                    deliver.log(got["inbox"], {"kind": "retiring", "status": "waiting", "at": finishing[0], "place": got["cwd"],
                                               "session": got["session"], "tasks": chat.running_ids(payload) or len(left),
                                               "detail": f"裏の処理が残るので、終わるか {wake.RETIRE_GRACE // 60} 分たつまで畳むのを待つ"})
            late = bool(left) and now() - finishing[0] >= wake.RETIRE_GRACE
            if left and not late:
                return wake.HOLD   # 間を置いて見直す（裏の処理が終われば、知らせで始まるターンの終わりの待ち受けに替わる）
            if late:
                deliver.log(got["inbox"], {"kind": "retiring", "status": "late", "at": now(), "place": got["cwd"],
                                           "session": got["session"], "tasks": chat.running_ids(payload) or len(left),
                                           "detail": f"裏の処理が {wake.RETIRE_GRACE // 60} 分たっても終わらないので、会話ごと止めて畳む"})
            finishing[:] = [None]   # 走らせるのは 1 度（走らせられなければ印を外して訳を残す。retire_later）
            if retire_later(got, attrs, spawn, now):
                return "end", None
        # 空にする・区切りの判定より先に進める（起動するときに読むファイルが替われば、名指しの印で区切りの起動し直しに間に合わせる）。
        # 裏の処理が動いている間は、その足元のファイルを替えず、進めていないことと遅れを添える（lag。空にできずに待つなら、
        # 次のターンの終わりの待ち受けがまた試す。前の会話のまま渡すなら、会話は遅れを知って受ける）
        # 進めるのは順番待ちの先頭のタスクごとに 1 度（渡さずに待つ間は 5 秒ごとに見直すので、取り直しとログの行を重ねない）
        waiting = wake.queued(got["inbox"], got["place"])
        first = waiting[0].get("id") if waiting else None
        if waiting and first not in follows:
            follows[first] = (lag if payload.get("background_tasks") else follow)(got, attrs)
            if follows[first]:
                # 空にした・起動し直した会話の待ち受けが渡すときは、もう先頭を含むので handed の行に添わない。ここで残す
                deliver.log(got["inbox"], {"kind": "followed", "next": first, "at": now(), "place": got["cwd"], "session": got["session"],
                                           "detail": follows[first]})
                attrs = attrs_of(got["cwd"])   # 起動し直す名指し（company.move-to）を印したかもしれない
                if attrs.get(wake.MOVE_TO) == attrs.get("account") and not open_children(got, attrs, read=_read_part(got)):
                    # 起動し直すなら、先に空にしない（空にした後の会話の待ち受けが起動し直すので、/clear が無駄に 1 度挟まる）
                    key = restart_due(got, payload, attrs, key_of)
                    if key and restart(got, key):
                        return "end", None   # 起動し直した会話の待ち受けが、次を渡す
        followed = follows.get(first) if waiting else None
        kept = []   # 空にしないまま前の会話で次を渡す訳（渡す字の頭とログに添える。黙って前の会話のまま渡さない）
        if must_clear(payload, attrs):
            children = open_children(got, attrs, read=_read_part(got))
            if children:
                # 子のタスク（この会話が出して返事の来ていないタスク）が在る間は空にしない（持ち主の承認 dc0aa2: 受けたタスクも子のタスクも
                # 全部閉じたターンの終わりに空にする）。子の結果報告で起きたターンの終わりに、閉じていれば空にする（起動するときに印を外す。woken）。
                # 順番待ちの次のタスクは、空にしないまま前の会話で渡す（子の返事はこの会話で受ける）。前は渡さずに待ったので、子のタスクが
                # 止まった部署の順番待ちに積まれると、待ちが部署から部署へつながって半日止まった（2026-10-18、claude-plugins の割り振り）
                if not wake.queued(got["inbox"], got["place"]):
                    return None
                kept.append(f"この会話が出した子のタスク（タスク番号 {'・'.join(children)}）の返事を、この会話で受けるため")
            else:
                why = []
                if clear_now(got, payload, attrs, h, me=me, why=why):
                    return "end", None   # 空にした後の会話の始まりの待ち受けが、次を渡す
                waiting = wake.queued(got["inbox"], got["place"])
                if not waiting:
                    return wake.HOLD
                if why[0] != NOT_CLEARED_BACKGROUND:
                    # すぐ替わる訳（会話が動いている・入力フィールドに字が在るなど）は、間を置いて空にするのを試し直す
                    if (waiting[0].get("id"), why[0]) not in told:
                        told.add((waiting[0].get("id"), why[0]))
                        deliver.log(got["inbox"], {"id": waiting[0].get("id"), "kind": "held", "at": now(), "place": got["cwd"],
                                                   "session": got["session"], "detail": f"前の会話を空にできないので渡さずに待つ（{why[0]}）"})
                    return wake.HOLD
                # 裏の処理は終わるまで何時間もかかりうる（2026-10-18 に見直しで、自分の行に当たり続ける pgrep の待ちが終わらなかった）。
                # この待ち受けが持つ payload の裏の処理は、ターンの終わりの時の物で、待つ間に読み直せない
                kept.append(why[0])
        unrested = []   # 区切りで空にできなかった訳（次を渡すときに会話とログに添える。黙って前の会話のまま渡さない）
        if not kept and chat.event(payload) == "Stop" and attrs.get(wake.REST) and attrs[wake.REST] in (got["session"], "1"):
            # 区切りの印はこの会話が打った物だけ見る（前の会話の印が残っていても、持ち主と話している今の会話を起動し直さない）
            key = restart_due(got, payload, attrs, key_of, at_rest=True)
            if key and restart(got, key):
                return "end", None   # 区切りで、会社の形の起動の設定が替わっていたので起動し直した。起動し直した会話の待ち受けが、次を渡す
            if clear_now(got, payload, attrs, h, marks={wake.REST: None}, me=me, why=unrested):
                return "end", None   # 会話が自分で区切りと印した（--rest）。空にした後の待ち受けが、次を渡す
        key = None if kept else restart_due(got, payload, attrs, key_of)   # 起動し直すと、子の返事を受ける会話が居なくなる
        if key and restart(got, key):
            return "end", None   # 会社の形の起動の設定が替わったので起動し直した。起動し直した会話の待ち受けが、次を渡す
        with wake.ask_lock(got["inbox"], got["place"]):
            # 錠の中で読み直す（上で読んだ後に、--ask が窓にタスクを打っているかもしれない）
            if wake.pending(attrs_of(got["cwd"])):
                return None
            item = wake.take(got["inbox"], got["place"])
            if item is None:
                return None
            # 同じタスクをほかの部署が生きた lease で取っていれば渡さず、順番待ちの同じ場所に戻して待つ（期限が切れるか、そのタスクが
            # 閉じれば渡す）。訳はタスクごとに 1 度だけログに残す
            if now() < claim_waits.get(item.get("id"), 0):   # 取れなかった件は CLAIM_RETRY 秒ごとにだけ取り直す（ログを読み直す費用）
                wake.enqueue(got["inbox"], got["place"], item)   # take は path を外して返すので、同じ置き場・同じ名前に積み直す（積んだ順も同じ）
                return wake.HOLD
            answer, stamp, why = claim(got, item)
            if answer == "held":
                claim_waits[item.get("id")] = now() + CLAIM_RETRY
                wake.enqueue(got["inbox"], got["place"], item)
                if (item.get("id"), "claim") not in told:
                    told.add((item.get("id"), "claim"))
                    deliver.log(got["inbox"], {"id": item.get("id"), "kind": "held", "at": now(), "place": got["cwd"],
                                               "session": got["session"], "detail": f"渡さずに待つ（{why}）"})
                return wake.HOLD
            # 次のタスクを受けたら、前の終わりの印は外す（終わりは、受けたタスクを済ませてから --done で印し直す）。取りの印は取れたときだけ
            # 書き、取らなかったときは前のタスクの物を消す
            provision.mark(got["cwd"], got["root"], {**(item.get("marks") or {}), wake.FINISHED: None,
                                                     "claim": stamp if answer == "taken" else None}, gitx)
        deliver.log(got["inbox"], {"id": item.get("id"), "kind": "handed", "at": now(), "place": got["cwd"],
                                   "session": got["session"], **({"unrested": unrested[0]} if unrested else {}),
                                   **({"kept": kept[0]} if kept else {}), **({"followed": followed} if followed else {})})
        text = item.get("line") or wake.wake_text([item])
        if parked:
            text = (f"（タスク番号 {parked['id']} は回答待ち〔{parked['why']}〕のまま、この部署の順番待ちに次のタスクが来たので、待ち受けが --park と"
                    f"同じに保留にした。答えが出たら --deliver <要約> --for {parked['id']} で依頼元 {parked.get('boss') or '-'} へ返す）\n" + text)
        if kept:
            text = (f"（前のタスクを結果報告した会話を空にしないまま渡す: {kept[0]}。前のタスクで出した子のタスクの返事や裏の処理の知らせが"
                    "届いたら、この会話で受ける。どれも閉じたターンの終わりに空にする）\n" + text)
        if followed:
            text = f"（{followed}）\n" + text
        if unrested:
            # 2026-10-18 に my_notes の段取りが、空にできない訳を知らないまま 1 時間に 12 回、前の会話のまま受けた
            text = (f"（区切り〔--rest〕で会話を空にできなかったので、前の会話のまま渡す: {unrested[0]}。区切りの印は残してあり、"
                    "次のターンの終わりにまた空にするのを試す）\n" + text)
        return "wake", text
    return check


def pinged(text):
    """文が、待ち受けの送る keepalive の文か compact の焦点の問いを含むか（asyncRewake の文は「Stop hook blocking error from
    command ...: 」などで包まれて届くので、含むかで見る）。"""
    return any(t in (text or "") for t in (role.KEEPALIVE_TEXT, CONSULT_TEXT))


def resume_from_wait(payload, attrs_of=_attrs, now=time.time):
    """人の文でターンが始まった: 部署の会話が --wait で印した回答待ちを外す（答えを受けたので、止まる前のフックがまた結果報告を促す）。
    --rest の区切りの印と --done の終わりの印と --compact の区切りの印も外す（人と話している途中の会話を空にも畳みも compact もしない）。印を外すのは、場所の属性の会話（company.session）が文を
    受けたときだけ（同じ場所のほかの会話の文では外さない）。回答待ちを外したら、場所の会社と依頼元の受信箱のログに kind resumed を
    足す（タスクの状態をログから読めるように。docs/ledger.md）。
    待ち受けの送った keepalive の文か compact の焦点の問い（Stop フックの asyncRewake。UserPromptSubmit も通る）で始まるターンでは
    どの印も外さない（人の答えでない。外すと keepalive に waiting と返したターンの終わりに、止まる前のフックが回答待ちのタスクの
    結果報告を促す。my_notes の ABCD で 3 回。タスク 5e3da4）。"""
    cwd = payload.get("cwd") or os.getcwd()
    if pinged(payload.get("prompt")):
        return
    attrs = attrs_of(cwd)
    # 待ち受けが打った /compact で始まるターンでは、compact の区切りの印を外さない（外すと compact の後に続きをさせる者が居ない）
    compact = not (payload.get("prompt") or "").startswith(chat.COMPACT) and attrs.get(wake.COMPACT)
    if not (attrs.get("waiting") or attrs.get(wake.REST) or attrs.get(wake.FINISHED) or compact) \
            or attrs.get("session") and attrs["session"] != payload.get("session_id"):
        return
    common = gitx.common_dir(cwd)
    if common:
        provision.mark(cwd, gitx.root_of(common), {"waiting": None, "waiting-why": None, wake.REST: None, wake.FINISHED: None,
                                                   **({wake.COMPACT: None, wake.COMPACT_FOCUS: None} if compact else {})}, gitx)
        if attrs.get("waiting"):
            record = {"id": attrs["waiting"], "kind": RESUMED, "at": now(), "place": cwd, "session": payload.get("session_id")}
            for inbox in dict.fromkeys(x for x in (deliver.inbox_of(common), attrs.get("boss-inbox")) if x and os.path.isdir(x)):
                deliver.log(inbox, record)


def ended_well(payload, attrs_of=_attrs):
    """ターンが誤りなく終わった（Stop。誤りで終わったターンでは Stop の代わりに StopFailure が走る）: 使用上限か時間帯で止まった会話を
    --move --if-limited が待っている印（company.limit-hold）を外す。会話はもう続いて区切れたので、待っている処理は続きの知らせを置かずに
    やめる。人の文で外さないのは、その文のターンがまた断られることがあるため（断られたら印を残し、待っている処理が続けさせる。
    フックは同じ場所で 10 分の間に 2 度は走らないので、そのターンで新しく待ち始める処理は無い）。外すのは、場所の属性の会話がこの会話のときだけ。"""
    if chat.event(payload) != "Stop":
        return
    cwd = payload.get("cwd") or os.getcwd()
    attrs = attrs_of(cwd)
    if not attrs.get(wake.LIMIT_HOLD) or attrs.get("session") and attrs["session"] != payload.get("session_id"):
        return
    common = gitx.common_dir(cwd)
    if common:
        provision.mark(cwd, gitx.root_of(common), {wake.LIMIT_HOLD: None}, gitx)


def resume_here(payload):
    """人の文でターンが始まった（--resume。会話が文を読む前に走る）: 回答待ちと区切りの印を外す（resume_from_wait）。"""
    try:
        resume_from_wait(payload)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 回答待ちの印を外せなかった（{e}）", file=sys.stderr)
    return 0


def pause_here(payload):
    """人の文でターンが始まった（--pause。裏で走る）: その場所の待ち受けを止める（印の token を書き替える。印は消さない）。"""
    got = plan(payload)
    if not got:
        vacant = vacant_plan(payload)
        kept = wake.read_vacant(vacant["inbox"], vacant["place"]) if vacant else {}
        if kept.get("session") == payload.get("session_id") and kept.get("token") != "paused":
            try:
                wake.write_vacant(vacant["inbox"], vacant["place"], {**kept, "token": "paused"})
            except OSError as e:
                print(f"works-dispatch: 席の空いた本社の待ち受けを止められなかった（{e}）", file=sys.stderr)
        return 0
    held = wake.read_mark(got["inbox"], got["place"])
    if held and held.get("session") == got["session"]:
        wake.claim(got["inbox"], got["place"], held.get("names") or got["names"], got["session"], got["owner"], "paused",
                   held.get("since") or time.time())
    return 0


def keep_job(got, attrs_of=_attrs):
    """部署の属性 company.job（落ちた部署を attach で戻すときと、/clear を打つ窓を確かめるときの短い id）を、この会話の裏の処理の
    短い id に合わせる。裏の会話を起動し直すと短い id が替わり、古い id のままだと窓を自分の物と確かめられずに順番待ちを渡さなかった
    （2026-10-17 の割り振り。属性は a5b0bc07、窓は 8c4a1102 に attach していた）。書けなくても待ち受けは続ける。"""
    try:
        if got.get("job") and attrs_of(got["cwd"]).get("job") != got["job"]:
            provision.mark(got["cwd"], got["root"], {"job": got["job"]}, gitx)
    except (gitx.GitError, OSError):
        pass


def woken(got, attrs_of=_attrs):
    """待ち受けが会話を再開させる（結果報告・足しの知らせか、順番待ちのタスクを渡す）ときに、new の部署（役が fresh）なら、空にした印
    （company.cleared）を外す。起動されたターンの文脈が会話に残るので、そのターンの終わりに待ち受けがまた空にする（must_clear）。今までは、
    タスクを受けていないターン（社長室の結果報告で起動された業務改革など）の後も印が残り、次のタスクが前のターンの文脈のまま渡った
    （my_notes のタスク f4ca34 で見つかった。6a9337）。人が窓に打ったターンでは外さない（持ち主と話している途中の会話を空にしない）。"""
    attrs = attrs_of(got["cwd"])
    if attrs.get("fresh") == role.FRESH and attrs.get("cleared"):
        provision.mark(got["cwd"], got["root"], {"cleared": None}, gitx)


def asking(attrs):
    """受けたタスクがまだ閉じていない（company.ask が在り、company.delivered でない）か。--done・--rest の印は warm_marked が見る。"""
    return bool(attrs.get("ask")) and attrs.get("delivered") != attrs.get("ask")


def warm_marked(attrs):
    """区切り・終わり・起動し直しの印が在れば、その訳。無ければ None。"""
    marks = {wake.REST: "区切りの印（--rest）", wake.COMPACT: "区切りの印（--compact）", wake.FINISHED: "終わりの印（--done）",
             wake.RESTARTING: "起動し直しの印（--move --if-changed）"}
    return next((f"{v}が在る" for k, v in marks.items() if attrs.get(k)), None)


def awaited(got, attrs, records=None):
    """この会話が返事か答えを待つタスクの並び（keepalive の控えの鍵の一部）。出したタスクのうち閉じていない物（open_children）を
    "child:<タスク番号>" で、回答待ちのまま保留にしたタスク（--wait --park）を "parked:<タスク番号>" で並べる。どちらも、返事の結果報告の知らせか
    答えでこの会話のターンが始まる（保留の間は、会話が --rest を打たない限り空にしない。references/rest.md）。"""
    return ([f"child:{c}" for c in open_children(got, attrs, records)]
            + sorted(f"parked:{p['id']}" for p in deliver.parked_of(attrs)))


def work_of(got, attrs):
    """keepalive の控えの鍵にする、この会話の終わっていない仕事のうちタスクの分の並び（受けたタスクが閉じていなければ "ask:<タスク番号>" と、
    awaited）。空なら、仕事は終わっている。"""
    return ([f"ask:{attrs['ask']}"] if asking(attrs) else []) + awaited(got, attrs)


def work_unwanted(got, attrs):
    """keepalive を送らない場所の属性なら、その訳（ログの keepalive の skipped の行の detail）。送ってよければ None。送るのは、
    区切り（--rest・--compact）・終わり（--done）・起動し直し（--move --if-changed）の印が無く、仕事が終わっていない（work_of が
    空でない）ときだけ（タスク番号の設計の 3.4）。"""
    why = warm_marked(attrs)
    if why or work_of(got, attrs):
        return why
    head = "今のタスクを結果報告し" if attrs.get("ask") else "タスクを受けておらず"
    return f"{head}、閉じていない出したタスクも保留のタスクも無い"


def warm_log(got, attrs, tasks, now=time.time, **extra):
    """受信箱のログに keepalive の行を残す（送った・上限で止めた・送らなかった。to が無いので知らせとしては読まれない）。"""
    row = {"kind": "keepalive", "at": now(), "place": got["cwd"], "session": got["session"], "ask": attrs.get("ask"),
           "tasks": tasks, **extra}
    try:
        deliver.log(got["inbox"], row)
    except OSError as e:
        filex.warn(f"注記: keepalive をログに書けない（{e}）")   # 書けなくても送る・止める（控えの本数で上限は効く）


class Warm:
    """keepalive の時計（タスク番号の設計の 3.4）。仕事が終わらないままターンを終えた会話に、プロンプトキャッシュの寿命が切れる
    前に、会社の形の keepalive の文を渡す（wake.watch の idle）。会話の記録（transcript_path）にターンの行（人の文か答え。type が user か assistant）が
    足されたら、会話が動いた（裏の処理の知らせや人の文でターンが始まった）ので、この待ちでは送らない（そのターンの終わりに張り直した
    待ち受けが、その時の属性とログで決める。会話が動いたのは送らなくてよい形なので、ログには書かない）。ターンの行でない行（手が空いた
    会話の要約 away_summary など）では止めない（wake.turned）。
    端末（ports.term）の窓の会話の状態は見ない（裏の処理が動いている間は、ターンを終えていても working と出るので、見ると 1 本も送らない。
    2026-10-23 に my_notes の調べものが約 11 時間止まった間、keepalive は 0 本だった。my_notes のタスク f55a1b）。送る前に場所の属性を
    読み直し、work_unwanted が訳を返せば送らない。同じ会話が同じ仕事（tasks。裏の処理の id と work_of の並び）の間に続けて送るのは
    plan（keepalive_plan。借りるか買うかの部品の答え）が在れば、送る時刻は plan の due（無ければターンの終わりから conf の every 秒）、
    止めるのは plan の action が buy のとき。plan が無い（部品が無い・答えない）ときは conf の limit 本まで（wake.warm_state）。
    compact が真（部品が答えるか強制の線 line が分かる）なら、送る時刻に先に compact の判断を聞き（設計書
    docs/specs/2026-10-24-rent-or-buy-design.md の 6 の compact の指針。_compact）、打つなら keepalive は送らない。ended が真で強制の線が
    分かるなら、最初の周（ターンの終わり）に、文脈が強制の線に着いたかだけを 1 度見る（_turn_end。ターンの終わりには問わない）。送るたびと、止めた時と、鳴った時に work_unwanted の訳が出てやめた時と、
    時計が誤りで止まった時に、ログに keepalive の行を残す。送ったら控えに印を付ける（wake.waiting_kept。keepalive のターンで --tree の
    長い待ちの時計を戻さない）。"""

    def __init__(self, got, payload, conf, tasks, now=time.time, attrs_of=_attrs, plan=None, compact=False, fixed=None,
                 compact_with=None, line=None, ended=False, running=None):
        self.got, self.payload, self.conf, self.tasks, self.now, self.attrs_of = got, payload, conf, tasks, now, attrs_of
        self.running = running   # ターンの終わりに裏で動いていた処理の数（chat.running_tasks。分からなければ None）
        self.plan, self.compact, self.fixed = plan, compact, fixed   # fixed は plan が無い訳（ログの行に添える）
        self.ended = ended and line is not None   # ターンの終わりの強制の線の判断（_turn_end）をまだしていない
        self.line = line   # 強制の線（トークン。forced_line。分からなければ None）
        self.compact_note = None   # compact を打たなかった訳（部品の reason か聞けなかった訳。ログの keepalive の行に添える）
        self.failed = False   # この待ちで compact を打てなかった（ターンの終わりに打てなかったら、同じ周の送る時刻に打ち直さない）
        self.compact_with = compact_with or compact_now
        self.path = chat.transcript(payload)
        since, self.pos, self.off = now(), self._size(), False
        self.due = (plan or {}).get("due") or since + conf["every"]

    def _size(self):
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0   # 記録がまだ無い・読めない（読めるようになった後の行は、全部を足された行と見る）

    def _moved(self):
        """前に見た所から、会話の記録にターンの行が足されたか（wake.turned）。"""
        moved, self.pos = wake.turned(self.path, self.pos)
        return moved

    def _log(self, attrs, **extra):
        warm_log(self.got, attrs, self.tasks, self.now, **extra)

    def _skip(self, attrs, detail):
        self.off = True   # この待ちでは、もう控えも記録も見ない
        self._log(attrs, status="skipped", detail=detail)

    def __call__(self):
        if self.off:
            return None
        try:
            return self._tick()
        except Exception as e:  # keepalive の誤りで待ち受けを落とさない（落ちると知らせと順番待ちが次のターンの終わりまで止まる）
            self.off = True
            filex.warn(f"注記: keepalive の時計が誤りで止まった。この待ちでは送らない（{type(e).__name__}: {e}）")
            with contextlib.suppress(Exception):
                self._log({}, status="skipped", detail=f"時計が誤りで止まった（{type(e).__name__}）")
            return None

    def _tick(self):
        if self._moved():
            self.off = True   # 会話が動いた。送らなくてよいのでログにも書かない（そのターンの終わりの待ち受けが改めて決める）
            return None
        if self.ended:
            self.ended = False
            said = self._turn_end()
            if said is not None:
                return said[0]
        if self.now() < self.due:
            return None
        attrs = self.attrs_of(self.got["cwd"])
        why = work_unwanted(self.got, attrs)
        if why:
            self._skip(attrs, why)
            return None
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        state = wake.warm_state(inbox, place, session, self.tasks)
        if state["stopped"]:
            self.off = True
            return None
        said = self._compact(attrs, state) if self.compact and not self.failed else None
        if said is not None:
            return said[0]
        if self.plan and self.plan["action"] == "buy" or not self.plan and state["sent"] >= self.conf["limit"]:
            self.off = True
            wake.warm_note(inbox, place, session, self.tasks, state["sent"], stopped=True, spent=state["spent"])
            if self.plan:
                self._log(attrs, sent=state["sent"], spent=state["spent"], status="stopped", reason=self.plan["reason"],
                          detail=f"借りるか買うかの部品が止めると答えた（{self.plan['why']}）")
            else:
                self._log(attrs, sent=state["sent"], limit=self.conf["limit"], status="stopped", detail="送る本数の上限に着いた")
            return None
        return self._send(attrs, state, self.conf["text"], **({"compact": self.compact_note} if self.compact_note else {}))

    def _send(self, attrs, state, text, **extra):
        """text を送る（keepalive の文か compact の焦点の問い）。送った本数と費用の累計を控えに足し、ログに行を残す。"""
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        spent = state["spent"] + (self.plan["rent"] if self.plan else 0)
        wake.warm_note(inbox, place, session, self.tasks, state["sent"] + 1, spent=spent)
        wake.waiting_kept(inbox, place)
        if self.plan:
            extra.update(spent=spent, reason=self.plan["reason"])
        else:
            extra.update(limit=self.conf["limit"], fixed=self.fixed)
        self._log(attrs, sent=state["sent"] + 1, **extra)
        return text

    def _turn_end(self):
        """ターンの終わりの強制の線の判断。待ち受けが張った最初の周に 1 度だけ、文脈が強制の線に着いていれば問わずに打つ（_compact の
        forced_only）。打てば _compact と同じ組、ほかは None（送る時刻を待つ）。ターンの終わりには問わない（計画の 4.3。単独の要求が
        1 本増え、多くが空振りだった。区切りは会話が --compact で印す）。ログには打った時だけ書く（毎回のターンの終わりに書くとログが
        埋まる）。順番待ちにタスクが在れば見ない（check が HOLD を返して渡すのを待っているタスクより先に打たない）。"""
        attrs = self.attrs_of(self.got["cwd"])
        if work_unwanted(self.got, attrs):
            return None   # 送る時刻に _tick が訳をログに残す
        if wake.queued(self.got["inbox"], self.got["place"]):
            return None
        if not self.running and deliver.stop_verdict(self.payload, attrs, 0, RUN):
            # 結果報告していないタスクが在り、裏の処理も無い: orders の Stop フックがこのターンの終わりを差し戻している（ターンは終わっていない）か、
            # 入力の待ち行列に残った知らせで会話がすぐ再開する（再開しなければ Late が差し戻しを送る）。打たない
            # （2026-10-26 の見渡し。タスク番号 3ddd8e）
            return None
        state = wake.warm_state(self.got["inbox"], self.got["place"], self.got["session"], self.tasks)
        if state["stopped"]:
            return None
        return self._compact(attrs, state, forced_only=True)

    def _compact(self, attrs, state, forced_only=False):
        """送る時刻か、ターンの終わり（forced_only）の compact の判断（設計書 6 の compact の指針 1〜3）。打つか問うなら、Warm が返す物を
        1 つだけ入れた組（問いの文か、打ったなら None）。打たないなら None（keepalive の判断に進む。部品の訳は self.compact_note に置き、
        keepalive の行に添える）。ターンの終わりと、会話が終わり際と答えた（控えの ending。consult_answer）待ちでは、部品に聞かずに
        強制の線だけを見る（問わない。延期の上限を超えて問わずに打つこともしない）。"""
        inbox, place, session = self.got["inbox"], self.got["place"], self.got["session"]
        mine = wake.compact_state(inbox, place, session)
        kept = {"deferred": mine["deferred"], "ending": mine["ending"]}
        if forced_only or mine["ending"]:
            found = forced_buy(self.payload, self.line)
            why = None if forced_only else "会話が仕事の終わり際と答えた（skip: end）待ちなので、強制の線のほかは compact しない"
        else:
            found, why = compact_judge(self.payload, self.conf["ttl"], True, kept["deferred"], line=self.line)
        if not found or found["action"] != "buy":
            if found or why:
                self.compact_note = found.get("reason") if found else why
            return None
        turn = {"when": "turn-end"} if forced_only else {}   # ログの行で、ターンの終わりの判断を送る時刻の判断と分ける
        if found.get("consult"):
            wake.compact_note(inbox, place, session, asked=True, **kept)
            return (self._send(attrs, state, CONSULT_TEXT, status="asked", compact=found.get("reason")),)
        marks = {wake.COMPACT: session, wake.COMPACT_FOCUS: None}
        provision.mark(self.got["cwd"], self.got["root"], marks, gitx)
        wake.compact_note(inbox, place, session, **kept, judged=True, forced=found.get("reason") == "forced")
        try:   # 裏の処理が残る会話は、窓の会話の状態の代わりに、この待ちで会話が動いていないかを見る（compact_now の still）
            failed = self.compact_with(self.got, self.payload, {**attrs, **marks}, still=lambda: not self._moved())
        except Exception as e:  # 印を残すと keepalive が止まるので、打てなかったのと同じに扱って印を外す
            failed = f"{type(e).__name__}: {e}"
        if failed is None:
            self.off = True
            self._log(attrs, status="compacted", compact=found.get("reason"), **turn)
            compact_log(self.got, attrs, self.now, status="compacted", mouth="forced" if found.get("reason") == "forced" else "keepalive",
                        focus=False, **turn)
            return (None,)   # compact の後の会話の始まりの待ち受けが、会話を起動する
        provision.mark(self.got["cwd"], self.got["root"], {wake.COMPACT: None, wake.COMPACT_FOCUS: None}, gitx)
        wake.compact_note(inbox, place, session, **kept)
        if failed == MOVED:
            self.off = True   # 会話が動いた。送らなくてよいのでログにも書かない（_tick と同じ）
            return (None,)
        self.compact_note, self.failed = f"compact を打てなかった（{failed}）", True
        return None


LATE_WAIT = 30.0   # 待ち行列に残った知らせで会話が再開するのを待つ秒（ふつうはターンの終わりの直後に渡る。Late）
# 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
# terms: english-begin
LATE_NOTE = ("(A notice left in the input queue at the end of the turn did not resume the conversation, so the send-back that "
             "would have fired at the stop is sent here.)\n")
# terms: english-end


class Late:
    """止まる前の差し戻しを、待ち受けが遅れて送る口（wake.watch の idle）。Stop フック（orders.stop_hook）は、入力の待ち行列に
    積まれた知らせが残る間は差し戻さない（知らせが会話を再開させる。chat.queued_inputs）。ただ、積まれたまま渡らない知らせもある
    （会話の記録で、Monitor の知らせや、取り出しの行を書かずに消えた知らせを見た）。そのときは差し戻しも止まった知らせも出ないまま
    部署が止まるので、ターンの終わりから LATE_WAIT 秒たっても会話の記録にターンの行が足されていなければ（still_since）、
    Stop フックと同じ差し戻し（orders.stop_reason。回数も止まった知らせも同じ控えで数える）を 1 度だけ送る。足されていれば、そのターンの
    終わりの Stop フックと待ち受けが決め直すので、この待ちでは送らない。"""

    def __init__(self, got, payload, attrs_of=_attrs, now=time.time, nudge=None):
        self.got, self.payload, self.attrs_of, self.now, self.nudge = got, payload, attrs_of, now, nudge
        self.since, self.still, self.done = now(), still_since(chat.transcript(payload)), False

    def __call__(self):
        if self.done or self.now() - self.since < LATE_WAIT:
            return None
        self.done = True
        try:
            attrs = self.attrs_of(self.got["cwd"])
            if not self.still() or not attrs.get("ask"):
                return None
            if self.nudge is None:
                import orders   # 差し戻しの文と数え方は Stop フックと同じ物を使う。読むのはここに来たときだけ（待ち受けの起動を重くしない）
                self.nudge = orders.stop_reason
            reason = self.nudge(self.payload, self.got["cwd"], attrs)
        except Exception as e:  # 差し戻しを決められなくても待ち受けは止めない（止めると順番待ちを渡す者が居なくなる）。訳は待ち受けの出力に残す
            filex.warn(f"注記: 待ち行列に残った知らせで会話が再開しないので差し戻そうとしたが、決められない（{type(e).__name__}: {e}）")
            return None
        return LATE_NOTE + reason if reason else None


def late_for(got, payload, attrs_of=_attrs, shells=chat.background_shells, again=False):
    """この待ち受けが差し戻しを遅れて送る（Late）なら Late、送らないなら None。送るのは、ターンの終わり（Stop）に、部署が結果報告の前か後の
    タスクを持ち、裏で動いている処理が無く（数が分からないときも）、入力の待ち行列に積まれた物が在って、Stop フックが差し戻さなかった
    ときだけ（chat.resumers が待ち行列の数を返した形）。会話の記録の場所が分からなければ、会話が動いたかを見られないので送らない。
    again（待っている間に今の版の待ち受けに替わった。warm_for と同じ）なら送らない（ターンの終わりの時刻と記録の位置は前の版の
    待ち受けしか知らず、替わった時から測ると、もう動いている会話のターンの途中に差し戻しを入れうる）。"""
    if again or chat.event(payload) != "Stop" or not chat.transcript(payload):
        return None
    attrs = attrs_of(got["cwd"])
    if not attrs.get("role") or not attrs.get("ask") or chat.running_tasks(payload, shells) or not chat.queued_inputs(payload):
        return None
    return Late(got, payload, attrs_of)


def warm_for(got, payload, conf_of=role_hook.keepalive_of, attrs_of=_attrs, shells=chat.background_shells, now=time.time, again=False,
             line_of=forced_line):
    """この待ち受けが keepalive を送るなら Warm、送らないなら None。送るのは、その場所の役か受け持ちが rent-or-buy を切っておらず（rent_or_buy = false を書いていない）、会話の記録の
    場所が分かり、ターンの終わり（Stop）に、区切り・終わり・起動し直しの印が無く、仕事が終わっていない（受けたタスクがまだ閉じていないか、
    出したタスクか保留のタスクの返事を待つ。work_of）ときだけ。裏の処理が動いているかでは決めない（持ち主 2026-10-24「その裏作業が
    あればじゃなくて。ずっとのほうがいいんじゃないの」。my_notes のタスク 144229 と足し af82b2。司令塔は部署へタスクを出して結果報告を待ちながら
    ターンを終えるので、裏の処理はたいてい無い）。タスクを受けていない窓口も、出したタスクの返事を待つ間は送る。待つ物（tasks。控えの鍵）は、
    動いている裏の処理の id（数しか分からなければ "count:<数>"）と work_of の並びで、替われば送った本数を数え直す。
    送らないときは、訳をログに keepalive の skipped の行で 1 行残す。残すのは次のターンの終わりだけ
    （ほかは keepalive に関わらない。全部に書くとログが埋まる）:
    - rent-or-buy の効く場所で、裏の処理か、閉じていない受けたタスク・出したタスク・保留のタスクが在る（印か会話の記録の場所で送らない）か、
      裏の処理が在って仕事が終わった
    - rent-or-buy を切った部署か、寿命の値が読めない部署で、結果報告していないタスクを受けて裏の処理を待つ
    ターンの終わりに裏の処理を残したかは、--tree が長く動かない部署を出すために、毎回控えに書く（wake.waiting_note）。again は前の版の
    待ち受けから、待っている間に替わった（hop）印で（起動の直後に替わった時は真にならない。main）、そのフックの入力は前の版が控えとログに書いた物なので、どちらも書き直さない。"""
    if chat.event(payload) != "Stop":
        return None
    count = chat.running_tasks(payload, shells)
    ids = chat.running_ids(payload) if count else None
    tasks = (ids if ids is not None else [f"count:{count}"]) if count else []
    attrs = attrs_of(got["cwd"])
    try:
        if not again:
            wake.waiting_note(got["inbox"], got["place"], got["session"], attrs.get("ask"), tasks, now(), chat.transcript(payload))
    except OSError as e:
        filex.warn(f"注記: 裏の処理を残したターンの控えを書けない（{e}）")   # --tree に長い待ちが出ないだけ
    conf = conf_of(got["cwd"], attrs, read=chat.read_rate(chat.last_model(payload)))   # 上限は会話のモデルの読みの値段で決める
    work = work_of(got, attrs) if conf else []   # ログを読む（awaited）のは keepalive を送りうる場所だけ
    why = work_unwanted(got, attrs) if conf else "rent-or-buy を切っている（役か受け持ちの rent_or_buy = false）か、会社の形か寿命の値が読めない"
    if not why and not chat.transcript(payload):
        why = "会話の記録の場所が分からず、会話が動いたかを見られない"
    if why:
        if not again and (conf and (count or work) or count and asking(attrs)):
            warm_log(got, attrs, tasks + work, now, status="skipped", detail=why)
        return None
    state = wake.warm_state(got["inbox"], got["place"], got["session"], tasks + work)
    plan, fixed = keepalive_plan(payload, conf, state["spent"], now)
    line = line_of(got, attrs)[0]   # 部品が無くても、強制の線に着いた会話は送る時刻に compact する（compact_judge）
    ended = not again and not ours(payload, conf)
    if ended:   # 待ち受けの送った文で始まっていないターンが終わった: 新しい待ちなので、終わり際の skip（ending）を下ろす
        mine = wake.compact_state(got["inbox"], got["place"], got["session"])
        if mine["ending"]:
            wake.compact_note(got["inbox"], got["place"], got["session"], asked=mine["asked"], deferred=mine["deferred"],
                              judged=mine["judged"])
    return Warm(got, payload, conf, tasks + work, now=now, attrs_of=attrs_of, plan=plan,
                compact=bool(plan) or line is not None, fixed=fixed, line=line, ended=ended, running=count)


def ours(payload, conf):
    """終えたターンが、待ち受けの送った keepalive の文か compact の焦点の問いで始まったか（そのターンの終わりには、ターンの終わりの
    compact の判断を聞かない。keepalive は送る直前に聞き、問いの答えは consult_answer が読むので、聞くと同じ判断を重ねるか問いが続く）。
    会話の記録を読めなければ真（聞かない）。"""
    got = chat.last_reply(payload)
    return got is None or any(t and t in got[1] for t in (conf["text"], CONSULT_TEXT))


def keepalive_plan(payload, conf, spent, now=time.time):
    """この待ちで keepalive を送るか（action が rent なら送る、buy なら止める）と送る時刻（due。秒）を、借りるか買うかの部品に聞く
    （rent-or-buy keepalive。設計書 docs/specs/2026-10-24-rent-or-buy-design.md の 6）。spent はこの待ちで送った分の費用の累計（ドル。
    wake.warm_state）。({action, due, rent, reason, why}, None) か、聞けなければ (None, 訳)（Warm は conf の every と limit で動く）。
    due は部品の next_at（会話の記録の最後の要求の始まり + 寿命 − 部品の余裕 margin_s）。rent か next_at が読めない答えは、聞けなかったのと同じに扱う。"""
    got, why = RENT("keepalive", {"lifetime": conf["ttl"], "spent": spent, "certain": True, "turn_end_at": _iso(now()),
                                  **decision_key(payload)}, chat.transcript(payload))
    if why:
        return None, why
    rent = got.get("rent")
    if isinstance(rent, bool) or not isinstance(rent, (int, float)) or not rent >= 0:
        return None, f"借りるか買うかの部品の答えの rent が 0 以上の数でない（{rent!r}）"   # 費用が数えられないと止め時が来ない
    due = _epoch(got.get("next_at"))
    if due is None:
        return None, f"借りるか買うかの部品の答えの next_at を読めない（{got.get('next_at')!r}）"
    return {"action": got["action"], "due": due, "rent": rent, "reason": got.get("reason"), "why": got.get("why")}, None


HANDED_OVER = "WORKS_DISPATCH_WAKE_FROM"   # 前の版の待ち受けから替わった印（値は前の待ち受けの印の token）


def newer_self(script=__file__, look=installed.look, posix=os.name != "nt"):
    """今入っている版の wake_hook.py が、この待ち受けの版と別の置き場に在れば、そのパス（無い・この版なら None）。
    /reload-plugins は裏で待っている待ち受けを止めないので（nodes/refresh.py）、プラグインを更新する前に立った待ち受けは、何時間も前の版のまま
    タスクを渡しうる（2026-10-21 に my_notes の調べものへ、0.103.1 で足した作業場を進める直しの無い前の版が、入ってから 9 時間半後に渡した。
    my_notes のタスク 35aa1b）。環境の乗り換えた先の印（installed.HOPPED）は見ない（dispatch.py の乗り換えた先が起動した会話にも継がれている）。
    Windows では替わらない（os.execv が呼んだ側に先に戻るので子として起動するしかなく、子の親が会話の処理でなくなり、会話が終わっても
    子が残って生きた待ち受けに見え続ける）。"""
    if not posix:
        return None
    there, why = look(script, {})
    if why:
        filex.warn(f"注記: 今入っている版の待ち受けを探せないので、この版のまま待つ（{why}）")
    return there


def hop(there, argv, payload, token, execv=os.execve):
    """今入っている版の待ち受け there に、同じ引数とフックの入力で替わる（POSIX だけ。newer_self）。exec で同じ処理のまま替わるので、
    処理の番号・親の会話の処理・Claude Code が読む標準エラーと終了の値がそのまま続く。フックの入力は読み終えているので、書いた一時の
    ファイルを標準入力に付け直す。token（この待ち受けの印）を環境の HANDED_OVER で渡し、替わった先は印がまだそれなら続ける（替わる間に
    人の文で止められていれば〔--pause〕終わる。main）。token が None なら（起動の直後に替わる。main）印を渡さず、替わった先は
    フックの入力を自分の物として初めから扱う。exec できなければ OSError を投げる（呼んだ側がこの版のまま待ち直す）。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        os.lseek(f.fileno(), 0, os.SEEK_SET)
        os.dup2(f.fileno(), 0)
    sys.stdout.flush()
    sys.stderr.flush()
    env = {k: v for k, v in os.environ.items() if k != HANDED_OVER}
    return execv(sys.executable, [sys.executable, there, *argv], {**env, HANDED_OVER: token} if token else env)


class WithRole:
    """会話を再開させる字（err に書く物）の頭に、その会話の役の文が替わっていれば今の文を足す（role_hook.changed）。"""

    def __init__(self, err, payload, changed=role_hook.changed, woke=lambda: None):
        self.err, self.payload, self.changed, self.done, self.woke = err, payload, changed, False, woke

    def write(self, text):
        if not self.done:
            self.done = True
            try:
                self.woke()
            except Exception:  # 印を外せなくても、知らせは届ける
                pass
            try:
                note = self.changed(self.payload)
            except Exception:  # 役の文を読めなくても、知らせは届ける
                note = None
            text = f"{note}\n\n{text}" if note else text
        self.err.write(text)

    def flush(self):
        self.err.flush()


def _release_on_signal(got, token):
    """TERM・HUP・INT を受けたら、待ち受けの印（token）を消して終わる。会話が終わる（claude stop）・フックの持ち時間が尽きると
    Claude Code が TERM を送る。印を消して、送る側をすぐ予備へ回す。"""
    def stop(*_):
        wake.release(got["inbox"], got["place"], token)
        sys.exit(0)
    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)


def watch_plain(got, err, watch=wake.watch):
    """役の無い会話の待ち受け（plain_plan）。知らせが来れば、その字で会話を再開させる。今の版への替わり（hop）はしない（知らせを
    渡すだけで、版で替わる振る舞いを持たない）。"""
    token = wake.new_token()
    _release_on_signal(got, token)
    return watch(got["inbox"], got["place"], got["names"], got["session"], got["owner"], token, err)


def main(argv=None, stdin=sys.stdin, err=sys.stderr, newer=newer_self, jump=hop, now=time.time, env=os.environ):
    argv = sys.argv[1:] if argv is None else argv
    try:
        payload = json.loads(stdin.read() or "{}") or {}
    except ValueError:
        return 0
    if chat.in_subagent(payload):
        # サブエージェントの compact の SessionStart。待ち受けは本体の会話に 1 本だけ。立てると本体の待ち受けを替え、keepalive の時計を
        # 落とし（Stop でないので持たない。タスク番号 5ccb69 の部署では 21 分間に 9 回替わり、1 本も送られなかった）、知らせをサブエージェントへ渡しうる
        return 0
    if argv[:1] == ["--resume"]:
        return resume_here(payload)
    if argv[:1] == ["--pause"]:
        return pause_here(payload)
    # 前の版の待ち受けから替わった（hop）。フックの入力は何時間も前の物なので、ターンの終わりの後始末（ended_well）はもう完了していて、
    # 繰り返さない。印は外す（ここから起動する --retire などの子に継がせない）
    handed = env.pop(HANDED_OVER, None)
    if not handed:
        try:
            ended_well(payload)
        except (gitx.GitError, OSError) as e:
            print(f"works-dispatch: 使用上限で止まった会話を待つ印を外せなかった（{e}）", file=err)
    got = plan(payload)
    if not got:
        vacant = vacant_plan(payload)
        return watch_vacant(vacant, err) if vacant else 0
    if got.get("plain"):
        return watch_plain(got, err)
    if handed and (wake.read_mark(got["inbox"], got["place"]) or {}).get("token") != handed:
        return 0   # 替わる間に、人の文で止められた（--pause）か、新しい待ち受けに替わった
    if got["adopt"]:
        try:
            attrs = gitx.worktree_attrs(got["cwd"])
            provision.mark(got["cwd"], got["root"], provision.renew_session(attrs, got["session"]), gitx)
        except (gitx.GitError, OSError):
            return 0
    keep_job(got)
    inner, there = checker(got, payload), []

    def look():
        try:
            return newer()
        except (OSError, ValueError, TypeError, AttributeError) as e:   # 控えの形が思っていたのと違う。この版のまま待つ
            filex.warn(f"注記: 今入っている版の待ち受けを探せないので、この版のまま待つ（{type(e).__name__}: {e}）", err)
            return None

    def jump_to(to, token):
        # 替わる。替われなければ、この版のまま待ち直す（待ち受けが居なくなると、次のターンの終わりまで順番待ちを渡す者が居ない）
        row = {"kind": "hopped", "at": now(), "place": got["cwd"], "session": got["session"],
               "from": str(pathlib.Path(__file__).resolve().parent.parent), "to": str(pathlib.Path(to).parent.parent)}
        try:
            deliver.log(got["inbox"], row)   # exec の後には書けないので先に書く
        except OSError as e:  # ログに書けなくても替わる
            filex.warn(f"注記: 待ち受けを今の版に替えたことをログに書けない（{e}）", err)
        try:
            return jump(to, argv, payload, token)
        except OSError as e:
            filex.warn(f"注記: 今入っている版の待ち受け {to} に替われないので、この版のまま待つ（{e}）", err)
            there.append(None)
            try:
                deliver.log(got["inbox"], {**row, "at": now(), "status": "failed", "detail": str(e)})
            except OSError as e2:
                filex.warn(f"注記: 替われなかったことをログに書けない（{e2}）", err)
            return None
    # 前の版で立った待ち受けは、keepalive と compact を聞く前に今の版へ替わる。替わった先はフックの入力を初めから扱う（印を渡さない）。
    # 聞いてから替わると、替わった先が keepalive を聞き直し（2026-10-24 の判断の記録で、10 秒以内の同じ聞き直し 98 組の全部が替わった
    # 行と重なった。my_notes のタスク b527a1）、ターンの終わりの compact の判断は前の版の Warm ごと捨てられていた
    early = [] if handed else [True]   # 起動の直後に今の版を見た（読み始めの check では見直さない）
    if early:
        to = look()
        if to:
            code = jump_to(to, None)
            if code is not None:
                return code
    try:
        warm = warm_for(got, payload, again=bool(handed))
    except Exception as e:  # keepalive を決められなくても、タスクと結果報告の知らせは待つ
        filex.warn(f"注記: keepalive を送るかを決められないので送らない（{type(e).__name__}: {e}）", err)
        warm = None
    try:
        late = late_for(got, payload, again=bool(handed))
    except Exception as e:  # 遅れた差し戻しを決められなくても、タスクと結果報告の知らせは待つ
        filex.warn(f"注記: 待ち行列に残った知らせで会話が再開しないときの差し戻しを決められない（{type(e).__name__}: {e}）", err)
        late = None
    idle = (lambda: late() or (warm() if warm else None)) if late else warm

    def check():
        # タスクを渡すか空にする前に、今入っている版に替わる（替わった先の待ち受けが、同じ順番待ちとログの読んだ所から続ける）
        found = there == [] and not (early and early.pop()) and look()
        if found:
            there.append(found)
            return "end", None
        return inner()
    while True:
        token = wake.new_token()
        _release_on_signal(got, token)
        code = wake.watch(got["inbox"], got["place"], got["names"], got["session"], got["owner"], token,
                          WithRole(err, payload, woke=lambda: woken(got)), check=check, ready=lambda: not unready(payload, got["job"]),
                          since=got.get("since"), idle=idle)
        if code or not there or there[-1] is None:   # 替わる先が無いか、前に替われなかった
            return code
        if (wake.read_mark(got["inbox"], got["place"]) or {}).get("token") != token:
            return 0   # check の後に、人の文で止められた（--pause）か、新しい待ち受けに替わった
        code = jump_to(there[0], token)
        if code is not None:
            return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 待ち受けの誤りで会話を再開させない（終了の値 2 だけが会話を再開させる。1 は訳を残して終わる）
        print(f"works-dispatch の待ち受けが動かなかった: {e}", file=sys.stderr)
        sys.exit(1)
