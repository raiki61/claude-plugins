"""部署の止まり方と終わり方（入口の dispatch.py --wait・--rest・--done と、引数なしの dispatch.py が畳めるかを決める材料）。
結果報告の後に部署が残る訳（leftover）と、そのときの Stop フックの差し戻しの文（stop_after）もここが持つ。
Stop フックの入口は orders.py stop のまま。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

import json
import os
import shlex

from kit import filex, timex
import ghx
import gitx
import queues
import relays
import roster
import todo
import wakenames
import wakequeue
import wakestate
from nodes import deliver, land, provision, tree
from taskcore import ledger, remind, states, todoview


# 人の回答待ちの印（部署の属性）。値はタスク番号と訳。A2A の input-required（人の入力が要って止まっているタスク）に当たる
WAITING, WAITING_WHY = deliver.WAITING, deliver.WAITING_WHY


PARKED, parked_of = deliver.PARKED, deliver.parked_of   # 保留にしたタスク（--wait <訳> --park）


def wait_for_input(a, ports, cwd):
    """--wait <訳>。部署が今のタスクを、人の答えが要って止まっている（回答待ち）と印す。その間、止まる前のフックは結果報告を促さない。
    人がその会話に打つと、文を受けたフック（wake_hook.py --pause）が印を外す。印は結果報告でも外れる。打った場所の会社と依頼元の
    受信箱のログに kind waiting で残す。終了の値を返す。"""
    attrs = ports.attrs(cwd)
    why = (a.wait or "").strip()
    refused = _wait_refused(attrs, why, cwd)
    if refused:
        print(refused)
        return 2
    return (_park if getattr(a, "park", False) else _wait)(attrs, why, ports, cwd)


def _wait_refused(attrs, why, cwd):
    """--wait を断る文。断らなければ None。"""
    if not attrs.get("role"):
        return f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。回答待ちは頼まれた部署の場所で印す"
    if not attrs.get("ask") or attrs.get("delivered") == attrs["ask"]:
        return "止めた: 結果報告していないタスクが無い（回答待ちにするタスクが無い）"
    return None if why else "止めた: 何の答えを誰から待つのかを --wait に書く"


def _wait(attrs, why, ports, cwd):
    """今のタスクに回答待ちの印を付け、ログにも残す。終了の値を返す。"""
    ask = attrs["ask"]
    if not _write_marks(cwd, {WAITING: ask, WAITING_WHY: why}, ports, "回答待ちの印"):
        return 1
    _log_waiting(attrs, {"id": ask, "kind": "waiting", "at": ports.now(), "why": why,
                         "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd}}, ports, cwd)
    print(f"タスク番号 {ask} を回答待ちにした（{why}）。止まる前のフックは結果報告を促さない。人がこの会話に打つと印が外れる。"
          "答えが出たら --deliver で返す（答えを待つ間にこの部署の順番待ちにタスクが来たら、待ち受けがこのタスクを --park と同じに保留にして"
          f"次を渡す。保留の答えは --deliver <要約> --for {ask} で返す）")
    return 0


def _park(attrs, why, ports, cwd):
    """--wait --park（保留）。受けたタスクと依頼元を company.parked に移し、今のタスクを空ける（次のタスクを受けられる）。結果報告済みの印は
    書かない（タスクはログで回答待ちのまま閉じず、--todo にも残る）。答えは --deliver --for <タスク番号> で返す。終了の値を返す。"""
    ask = attrs["ask"]
    try:
        marks, entry = deliver.park_marks(attrs, why, ports.now())
    except gitx.AttrError as e:
        print(f"止めた: {e}")
        return 2
    if not _write_marks(cwd, marks, ports, "回答待ちの印"):
        return 1
    _log_waiting(attrs, deliver.park_record(attrs, cwd, why, ports.now()), ports, cwd)
    print(f"タスク番号 {ask} を回答待ちのまま保留にした（{why}）。今のタスクは空いたので、順番待ちの次のタスクをターンの終わりに待ち受けが渡す。"
          f"タスク番号 {ask} はログで回答待ちのまま閉じない。答えが出たら --deliver <要約> --for {ask} で依頼元 {entry['boss'] or '-'} へ返す")
    return 0


def _write_marks(cwd, marks, ports, what):
    """部署の場所 cwd の属性に印 marks を書き、書けたかを返す。書けなければ、印の呼び名 what で止めた行を出す。"""
    try:
        provision.mark(cwd, gitx.root_of(ports.git.common_dir(cwd)), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: {what}を書けなかった（{e}）")
        return False
    return True


def _log_waiting(attrs, row, ports, cwd):
    """回答待ちの行 row を、打った場所の会社と依頼元のログに残す（タスクの状態をログから読めるように。印は git の属性で、ログの射影からは
    見えない。docs/ledger.md）。"""
    queues.log_each([deliver.inbox_of(ports.git.common_dir(cwd)), attrs.get("boss-inbox")], row)


def rest_here(a, ports, cwd):
    """--rest。部署か窓口の会話が、今は会話を空にしてよい区切りだと印す（属性 company.rest に場所の会話の id。待ち受けが会話の
    始まりに今の会話の id へ書き直す属性なので、打った会話の id になる。待ち受けは、この印が自分の会話の id のときだけ区切りと見る）。このターンの終わりに
    待ち受け（wake_hook.py）が、窓の入力フィールドが空なら窓に /clear を打って空にし、印を外す。区切りかどうかは会話が役の本文の決まりで
    判断する（ここでは決めない）。人がその会話に打つと印が外れる（人と話している途中の会話を空にしない）。終了の値を返す。"""
    attrs = ports.attrs(cwd)
    if not attrs.get("role") or not attrs.get("name"):
        print(f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role と company.name が無い）。区切りは部署か窓口の場所で印す")
        return 2
    ask = attrs.get("ask")
    pending = ask and attrs.get("delivered") != ask
    moving = attrs.get(wakenames.MOVE_TO) and attrs[wakenames.MOVE_TO] != attrs.get("account")
    if pending and not moving:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。区切りは、受けたタスクを結果報告で閉じてから印す（--move がほかのアカウントへ"
              f"移す印 company.{wakenames.MOVE_TO} を付けた会話だけは、結果報告の前でも印せる）")
        return 2
    if not _write_marks(cwd, {wakenames.REST: attrs.get("session") or "1"}, ports, "区切りの印"):
        return 1
    if pending:
        # --move が移す印を付けたが、会話がターンの途中で移せなかった。区切りの印が結果報告の後にしか打てないと、タスクが長いと移す時が
        # 来ない（2026-10-19、p3 の週の枠が尽きる前に移そうとした部署。タスク番号 20261019-004101-f39d00 の困りごと）
        print(f"区切りと印した。このターンの終わりに、待ち受けがこの会話をアカウント {attrs[wakenames.MOVE_TO]} へ移して起動し直し、"
              f"新しい会話にタスク番号 {ask} を渡す（会話は空にしない。移せなければ区切りの印 company.{wakenames.REST} を外し、この会話のまま続ける。"
              f"移す先の印 company.{wakenames.MOVE_TO} は残るので、次の --rest でまた試す）。新しい会話は前の会話の記憶を持たないので、"
              f"このターンを終える前に、作業場の git ディレクトリの {wakenames.HANDOFF}（{os.path.join(ports.git.git_dir(cwd), wakenames.HANDOFF)}）に"
              "引継ぎ（完了したこと・次の手）を書く。新しい会話への最初の文がそのファイルを指す")
        return 0
    print("区切りと印した。このターンの終わりに、窓の入力フィールドが空なら、機械がこの会話の窓に /clear を打って空にする"
          "（空にした後の会話の始まりに役の本文が足される。会社の形の起動の設定が起動したときと違えば、/clear の代わりに"
          "その設定で起動し直す）。人がこの会話に打つと印が外れる")
    return 0


def _never_folds(attrs, common, place, cwd):
    """--done で畳む部署でない場所（部署でない・窓口・always）なら断る文。畳む部署なら None。"""
    if not attrs.get("role") or not attrs.get("name"):
        return f"止めた: {cwd} は部署でない（git の設定 company.role と company.name が無い）。終わりは畳む部署の場所で印す"
    if not common or not place or filex.same(place, common):
        return "止めた: 窓口は畳まない。会話を空にしてよい区切りなら --rest で印す"
    if attrs.get("lifecycle") == gitx.PERSISTENT:
        return "止めた: always の部署は畳まない。会話を空にしてよい区切りなら --rest で印す"
    return None


def _done_talk_id(attrs, ports):
    """部署の会話の id。属性に無く、打った会話が部署の裏の会話とも確かめられなければ、止めた行を出して None。決め方は roster.talk_id に
    打った会話の環境変数だけを渡す（属性の id、無ければ打った会話の短い id が属性の company.job と同じときのその会話の id）。属性は
    --done の印と一緒に書く（finish_here）。"""
    talk, _ = roster.talk_id({"attrs": attrs}, env=ports.env)
    if not talk:
        print("止めた: 部署の属性に会話の id（company.session）が無く、打ったこの会話が部署の裏の会話（短い id が company.job と同じ）とも"
              "確かめられないので、機械が会話を止めて畳めない。部署の会話の中から打ち直す")
    return talk


def _done_refuse_open_work(attrs, common, place, cwd, ports):
    """結果報告していないタスク・順番待ち・頼んで返事の来ていないタスク・未コミットの変更が在れば、止めた行を出して 2。無ければ None。"""
    ask = attrs.get("ask")
    if ask and attrs.get("delivered") != ask:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。終わりは、受けたタスクを結果報告で閉じてから印す")
        return 2
    if wakequeue.queued(deliver.inbox_of(common), place):
        print("止めた: 順番待ちにタスクが在る。待ち受けが渡す次のタスクを済ませてから印す")
        return 2
    waiting = asked_open(deliver.inbox_of(common), attrs, ports.git.toplevel(cwd) or cwd)
    if waiting:
        # この部署が頼んで、まだ返事（結果報告）の来ていないタスク。畳むと、返事が届いても受ける会話が居ない（業務改革が社長室の答えを待つ間など）。
        # この部署の結果報告の未解決の質問の担当者に書いたタスク番号は数えない（handed_over）
        print(f"止めた: この部署が頼んで返事の来ていないタスクが在る（タスク番号 {'・'.join(waiting)}）。返事を受けて済ませてから印す"
              "（返事をこの部署で受けなくてよいなら、その番号を結果報告の未解決の質問の担当者〔holder〕に書いて --deliver --again で"
              "返し直してから印す。--todo がその番号で追う）")
        return 2
    owed = relays.relays_owed(deliver.inbox_of(common), attrs, ports.git.toplevel(cwd) or cwd)
    if owed:
        # 回した先の結果報告はこの部署に届き、依頼元へ返すのはこの部署だけ。畳むと、依頼元は返事を受けられない
        print("止めた: --forward で回したタスクの結果報告が届いたのに、依頼元へ返していない。--deliver <要約> --for <回した元のタスク番号> で"
              "返してから印す\n" + "\n".join(f"- タスク {r['id']}（依頼元 {(r.get('boss') or {}).get('name') or '-'}）: 回した先 {r['child']} の"
                                         f"結果報告が届いた。--for {r['id']} で返す" for r in owed))
        return 2
    if not ports.is_clean(cwd):
        print("止めた: 未コミットの変更か、git に足していないファイルが在る（片付けると消える）。commit するか消してから印す")
        return 2
    return None


def _done_refuse_unlanded(cwd, main, attrs, ports):
    """ローカルにしか無い commit か、メインブランチに入っていないブランチが在れば、止めた行を出して 2。無ければ None。"""
    merged = landed(cwd, main, attrs, ports.git, ports.gh)
    if ports.unpushed(cwd, landed=lambda: merged):
        print("止めた: ローカルにしか無い commit か stash が在る（片付けると消える）。メインブランチに入れてから印す")
        return 2
    if not merged:
        # 読むだけの部署がほかのブランチを detached で開いたまま打つと、そのブランチの commit で断られる。手を添える（2026-10-19 の
        # works-factory の会社で、部署が自分で手を考えた）
        here = ports.git.branch(cwd)
        print(f"止めた: ブランチがメインブランチ（origin/{main} のローカルの控え）に入っておらず、先頭の commit を含む PR も {main} に"
              "マージされていない。--land で入れるか、PR で入れる会社なら PR がマージされてから印す"
              "（ほかの会話が入れたなら、git fetch してから打ち直す）"
              + ("。今はブランチに乗っていない（detached）。読むためにほかのブランチを開いたなら、自分のブランチ（部署を立てたときのブランチ）を"
                 "checkout し直してから打ち直す" if not here else
                 "。自分の commit が無くても、ほかのブランチの上に切ったブランチ（--task の --base）は、そのブランチがメインブランチに入るまで"
                 "入っていないと見る（入れるのが人の会社なら、--done を打たずに止まり、入った後に窓口が --retire で畳む）。"
                 "タスクを中止されて入れないなら、--done を打たずに、ブランチを origin に push して止まる（ブランチは origin に残り、"
                 "依頼元が --retire で畳む）"))
        return 2
    return None


def finish_here(a, ports, cwd):
    """--done。畳む部署の会話が、結果報告してメインブランチに入れ終えたので片付けてよいと印す（属性 company.finished に場所の会話の id）。このターンの
    終わりに待ち受け（wake_hook.py）が --retire を会話から切り離して走らせ、会話を止めて部屋を --clean と同じ決まりで片付ける。
    断るのは、部署でない・窓口・always・会話の id が属性に無く、打った会話が部署の裏の会話とも確かめられない・結果報告していないタスクか順番待ちのタスクが在る・未コミットの変更かローカルにしか無い
    commit が在る・ブランチがメインブランチに入っていない（landed。マージ済みの PR に入った物も入ったとみなす）時（commit の無い部署は入っているとみなす）。前の --retire が
    残した訳（company.retire-kept）は消す。人がその会話に打つと印が外れる。終了の値を返す。
    この部署が頼んで返事の来ていないタスクが在る時も断る（結果報告の未解決の質問の担当者に書いたタスクは数えない。asked_open）。
    --forward で回した先の結果報告が届いたのに、依頼元へ --for で返していない時も断る（relays.relays_owed）。"""
    attrs = ports.attrs(cwd)
    common, place = ports.git.common_dir(cwd), ports.git.git_dir(cwd)
    refused = _never_folds(attrs, common, place, cwd)
    if refused:
        print(refused)
        return 2
    talk = _done_talk_id(attrs, ports)
    if not talk:
        return 2
    rc = _done_refuse_open_work(attrs, common, place, cwd, ports)
    if rc:
        return rc
    try:
        main = ports.git.default_branch(gitx.root_of(common))
    except gitx.GitError as e:
        print(f"止めた: ブランチがメインブランチに入っているかを読めない（{e}）")
        return 1
    rc = _done_refuse_unlanded(cwd, main, attrs, ports)
    if rc:
        return rc
    if not _write_marks(cwd, {"session": talk, wakenames.FINISHED: talk, wakenames.RETIRE_KEPT: None}, ports, "終わりの印"):
        return 1
    print("終わりと印した。このターンの終わりに、機械がこの会話を止め、部屋（作業場・worktree・会話・ローカルのブランチ）を --clean と同じ決まりで"
          "片付ける。片付けられなければ部屋を残し、訳は --clean の一覧に出る。人がこの会話に打つと印が外れる。"
          "裏の処理（run_in_background の Bash・裏のサブエージェントなど）が残っていれば、要らない物は止めてからターンを終える"
          f"（残したままなら、終わるか {wakestate.STOP_GRACE // 60} 分たつまで待ち、会話ごと止めて畳む）")
    return 0


def asked_open(inbox, attrs, cwd):
    """この部署（名前と場所）が頼んで、まだ返事（結果報告）の来ていないタスク番号の並び。タスクの行は頼んだ側の会社の受信箱に残る。
    この部署の結果報告で、未解決の質問の担当者に書いたタスク番号（handed_over）は除く。"""
    handed = handed_over(inbox, attrs, cwd)
    return [r["id"] for r in deliver.open_asks(deliver.records(inbox)) if asked_here(r, attrs, cwd) and r["id"] not in handed]


def asked_here(row, attrs, top):
    """ログのタスクの行 row を、この部署（名前と作業場 top）が出したか。行の場所は頼んだ会話の部署の場所で、作業場の下のフォルダのことも在る（前の版の行は --ask を打った所）ので、下のフォルダも当てる。"""
    sender = row.get("from") or {}
    if sender.get("name") != attrs.get("name") or not sender.get("place"):
        return False
    return filex.inside(sender["place"], top)


def received_inboxes(rows, top):
    """この部署（作業場 top）が受けたタスクの依頼元の受信箱の並び。rows はローカルの会社の受信箱のログの行。受けたタスクは、待ち受けが渡した行
    （kind が handed。場所は渡した部署の作業場）と、部署を立てたタスクの行（宛先の場所 to.path）で当て、そのタスク番号の行が指す受信箱
    （本文のファイルの置き場と依頼元の受信箱。ledger.inboxes_in）を返す。ほかの会社から受けたタスクの結果報告の行は、その会社の受信箱に在る。"""
    got = {r.get("id") for r in rows if r.get("id") and (
        (r.get("kind") == "handed" and isinstance(r.get("place"), str) and r["place"] and filex.inside(r["place"], top))
        or (isinstance(r.get("to"), dict) and isinstance(r["to"].get("path"), str) and r["to"]["path"] and filex.inside(r["to"]["path"], top)))}
    return ledger.inboxes_in([r for r in rows if r.get("id") in got])


def handed_over(inbox, attrs, top=None):
    """この部署（名前）が結果報告の未解決の質問の担当者（結果報告の行の holders の ask）に書いたタスク番号の集まり。今のタスクの結果報告に限らず、順番待ちから
    受けた前のタスクの結果報告・--again で返し直した結果報告・--for で返した結果報告の分も足す（--todo のログ〔ledger.build〕も --for の行の担当者を追う）。
    届かなかった結果報告（status が failed）は数えない。結果報告の行は依頼元の受信箱（attrs の boss-inbox）に在るので、inbox と両方を見る。
    結果報告の行の場所は打った所（作業場の下のフォルダのこともある）なので、名前で当てる（タスクの側は asked_open が場所でも当てる）。
    担当者に書いたタスクの返事は、部署が畳まれても受信箱に届き、--todo がその番号で追うので、この部署が残って受けなくてよい（2026-10-20 に
    my_notes の作業の部署が、役の本文どおり業務改革への測りのタスクを担当者に書いて結果報告したのに、--done に断られて畳めなかった。
    タスク番号 20261020-054702-182900）。
    前に受けたタスクの依頼元がほかの会社なら、その結果報告の行はその会社の受信箱にだけ在り、今の依頼元の受信箱（boss-inbox）とも違うので、
    作業場 top を渡されたときは、この部署が受けたタスクの依頼元の受信箱（received_inboxes）も見る（2026-12-06 に claude-plugins の
    部署「仕組み」が、my_notes から受けたタスク 3d08a5 の結果報告で担当者に書いたタスク 5e268b を数えてもらえず、点検から受けた次の
    タスクの後の --done に断られた。タスク番号 20261206-051921-10c396）。"""
    local = deliver.records(inbox) if inbox and os.path.isdir(inbox) else []
    more = received_inboxes(local, top) if top else []
    rows = ledger.merge(*[deliver.records(x) for x in dict.fromkeys([inbox, *deliver.place_inboxes(None, attrs), *more]) if x and os.path.isdir(x)])
    return {q["ask"] for r in rows
            if r.get("kind") == "deliver" and r.get("status") != "failed" and (r.get("from") or {}).get("name") == attrs.get("name")
            for q in r.get("holders") or [] if isinstance(q, dict) and q.get("ask")}


def _asked_since(rows, attrs, cwd):
    """行の並び rows のうち、この部署が今のタスク（attrs の ask）を受けてから出したタスクの番号の並び。cause が今のタスクの物（結果報告の前に
    出した物）と、cause が無く、今のタスクを結果報告した後に出した物（--ask は結果報告の後には cause を書かない。cause_of）。"""
    ask = attrs.get("ask")
    # 今のタスクを結果報告した時（結果報告の行は依頼元の受信箱に在る）。cause の無いタスクは、この時より後に出した物だけ数える
    after = min((r.get("at") or 0 for r in rows if states.is_report(r) and r["ask"] == ask), default=None)

    def of_this(r):
        return r.get("cause") == ask or "cause" in r and r["cause"] is None and after is not None and (r.get("at") or 0) >= after
    return [r["id"] for r in rows if r.get("kind") == "ask" and r.get("id") and not isinstance(r.get("to"), str)
            and of_this(r) and asked_here(r, attrs, cwd)]


def handed_open(common, attrs, cwd, g=gitx):
    """この部署が今のタスク（attrs の ask）を受けてから出したタスク（_asked_since）のうち、ログの射影（taskcore/ledger）で答えがまだ出ていない物（todoview.awaited）の
    タスク番号の並び。返事（結果報告）が来ても、返事の未解決の質問の担当者のタスクが終わっていなければ答えは出ていない（--todo にも開いているタスクとして出る）。
    入れられない訳を別のタスクに預けた部署（--land を窓口や段取りに依頼し、その返事が「持ち主の回答待ち」の番号を担当者に書いて返った形）を、
    預けた先の答えが出るまで差し戻さないのに使う（2026-10-19 に my_notes の写しの部署が、段取りに預けた後も 3 回差し戻された。
    タスク番号 2a2001）。前のタスクを受けていた間に出した物と、ほかの部署のタスクは数えない。
    会社をまたいでログをたどるので、ブランチが入っていないときだけ呼び、ローカルの受信箱に出したタスクが無ければたどらない。"""
    # ローカルと依頼元の受信箱だけで出したタスクが無ければ、会社をまたいでたどらない
    starts = [x for x in deliver.place_inboxes(common, attrs) if os.path.isdir(x)]
    if not _asked_since(ledger.merge(*[deliver.records(x) for x in starts]), attrs, cwd):
        return []
    _, rows = todo.inboxes_from(starts, g.common_dir)
    view = ledger.build(rows, questions_of=todo.questions, reminders=remind.project(rows))
    return [i for i in dict.fromkeys(_asked_since(rows, attrs, cwd)) if todoview.awaited(view, i)]


def landed(cwd, main, attrs, g=gitx, gh=ghx):
    """部署のブランチの先頭がメインブランチ main に入ったか。origin/<main> のローカルの控えの祖先なら入った。祖先でなくても、先頭の commit を
    含む PR が GitHub で main にマージ済みなら入ったとみなす（squash でのマージと、束ねた別の PR で入れた形。どちらも先頭は祖先にならない。
    2026-10-19 に works-factory の #776・#789・#790 で、マージ済みの部署が --done・--retire・--clean で止まった）。gh に問う鍵は部署の
    属性 company.gh-user（無ければこの処理の環境のまま）。origin が GitHub でない・gh で読めないときは入っていないとみなす（消さない側に倒す）。"""
    if g.is_merged(cwd, f"refs/remotes/origin/{main}"):
        return True
    repo, sha = g.origin_repo(cwd), g.head_sha(cwd)
    if not repo or not sha:
        return False
    try:
        env = gh.env_for(attrs["gh-user"], dict(os.environ)) if attrs.get("gh-user") else None
        return gh.merged_pr_of(repo, sha, main, env=env) is not None
    except (gh.GhError, OSError):
        return False


def merged_into(cwd, attrs, g=gitx, gh=ghx):
    """部署のブランチの先頭の commit を含み、GitHub でマージ済みの PR の (番号, マージ先のブランチ) の並び。メインブランチ以外へのマージ
    （ほかの部署のブランチへ積み重ねた PR）も含む。squash で入ると先頭はどのブランチの祖先にもならず、マージの後に head のブランチも
    消えるので、成果の在りかはここでしか分からない（2026-11-01、example-app の #2280。タスク番号 bc8c0b）。gh に問う鍵は landed と同じ。
    origin が GitHub でない・gh で読めないときは空（消さない側に倒す）。"""
    repo, sha = g.origin_repo(cwd), g.head_sha(cwd)
    if not repo or not sha or gh is None:
        return []
    try:
        env = gh.env_for(attrs["gh-user"], dict(os.environ)) if attrs.get("gh-user") else None
        return gh.merged_prs_of(repo, sha, env=env)
    except (gh.GhError, OSError):
        return []


def leftover(cwd, attrs, g=gitx, gh=ghx):
    """受けたタスクを結果報告し終えた部署が、ターンを終えて残る訳。(種類, 中身) か None。種類は waiting（この部署が頼んだ返事を待つ。中身は
    タスク番号の並び）・handed（ブランチがメインブランチに入っていないが、この部署が今のタスクを受けてから出したタスクの答えがまだ出ていない
    〔handed_open〕。中身はタスク番号の並び）・unlanded（ブランチの先頭がメインブランチに入っていない〔landed〕。中身はメインブランチの名前）・
    finish（tmp の
    部署で、ブランチもメインブランチに入っているのに終わりの印〔--done〕が無い）。部署でない・窓口・結果報告していないタスクが在る・終わりの印が在る・
    順番待ちにタスクが在る（待ち受けが次を渡す）・メインブランチを読めない・always の部署でブランチが入っている、ときは None。
    --clean の一覧（入れ損ねた部署と、返事を待つだけの部署を分けて出す）と Stop フック（stop_after）が使う。2026-10-17 に my_notes で、
    --land が止まって入れ損ねた部署が、未解決の質問に「担当者: 段取り」と書いただけで段取りに頼まず、1 日残った。--clean はこれを、
    返事を待つだけの部署と同じ一行で出していた。"""
    ask = attrs.get("ask")
    if not attrs.get("role") or not ask or attrs.get("delivered") != ask or attrs.get(wakenames.FINISHED):
        return None
    common, place = g.common_dir(cwd), g.git_dir(cwd)
    if not common or not place or filex.same(place, common):
        return None
    inbox = deliver.inbox_of(common)
    if wakequeue.queued(inbox, place):
        return None
    root = g.toplevel(cwd) or cwd
    waiting = asked_open(inbox, attrs, root)
    if waiting:
        return "waiting", waiting
    try:
        main = g.default_branch(gitx.root_of(common))
    except g.GitError:
        return None
    if not landed(root, main, attrs, g, gh):
        handed = handed_open(common, attrs, root, g)
        return ("handed", handed) if handed else ("unlanded", main)
    return None if attrs.get("lifecycle") == gitx.PERSISTENT else ("finish", main)


def stop_after(payload, cwd, attrs, count, settings, g=gitx, rearm=None, gh=ghx):
    """結果報告し終えた部署のターンの終わりに差し戻す訳（leftover が unlanded か finish のとき）。差し戻さないなら None。count はこの会話・
    このタスクで差し戻した回数（deliver.STOP_LIMIT まで）。unlanded は --land を使う会社（会社の形の [land] の取り込み方が
    ff-after-ci）だけ（PR で入れる会社は、ブランチがメインブランチに入るのを人の見直しが待つ）。未解決の質問に担当者を書いただけでは、その担当者が
    タスクを受けていなければ誰も追わない。leftover が waiting（頼んだ返事を待つ）か handed（入れる手を別のタスクに預けた）なら、rearm() で
    差し戻した回数を 0 に戻す（預ける前に上限まで差し戻した部署にも、返事や預けた先の答えが出て入っていなければ、また差し戻す）。"""
    sid = payload.get("session_id")
    if attrs.get("session") and sid and attrs["session"] != sid:
        return None
    got = leftover(cwd, attrs, g, gh)
    if got is not None and got[0] in ("waiting", "handed") and rearm:
        rearm()
    if count >= deliver.STOP_LIMIT or got is None or got[0] in ("waiting", "handed"):
        return None
    kind, main = got
    name = attrs.get("name") or attrs.get("branch") or "<department>"
    # 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    # terms: english-begin
    limit = f" (this send-back fires up to {deliver.STOP_LIMIT} times; this is #{count + 1})."
    if kind == "finish":
        return (f"Ask {attrs['ask']} is delivered and the branch is in the main branch. This is a tmp department, so end the turn "
                f"with {roster.RUN} --done (the machine stops the conversation and cleans up the room). If you are in the middle of a talk "
                f"with the owner, you may end the turn without running --done{limit}")
    # terms: english-end
    root = gitx.root_of(g.common_dir(cwd))
    info = tree.read_info(root, settings, g)
    if land.read_rules(info.get("path"), attrs.get("role"), info.get("text"))["mode"] != "ff-after-ci":
        return None
    # terms: english-begin
    return (f"Ask {attrs['ask']} is delivered, but the branch is not in the main branch (the local copy of origin/{main}). Before "
            f"you stop, land it with {roster.RUN} --land {shlex.quote(name)} (if another conversation landed it, run git fetch origin and "
            f"then stop). If auto mode's permission check blocked --land, do not retry; ask the front desk (「窓口」) to land it with "
            f"{roster.RUN} --ask {shlex.quote(tree.company_name(root, info))} (this send-back stays off until that ask is answered; even "
            "after a reply, it counts as unanswered until the asks of the reply's open-question holders close; both show in "
            "--todo). Writing a holder in the open questions alone does not deliver an ask to that holder. If the ask was "
            "withdrawn and you will not land, push the branch to origin and end the turn (the asker cleans up with --retire). "
            f"If you are in the middle of a talk with the owner, you may end the turn without landing{limit}")
    # terms: english-end


def delivered_at(inboxes, ask, place):
    """部署（作業場 place）がタスク ask を最初に結果報告した時刻（ログの kind deliver の行の at。--again の分より前の物）。見つからなければ None。
    結果報告の行は依頼元の受信箱に書くので、呼ぶ側が部署の作業場の行を引く起点（deliver.place_inboxes）を渡す。"""
    times = [r["at"] for inbox in inboxes if inbox and os.path.isdir(inbox) for r in deliver.records(inbox)
             if r.get("kind") == "deliver" and r.get("ask") == ask and isinstance(r.get("at"), (int, float))
             and (r.get("from") or {}).get("place") and filex.inside((r.get("from") or {})["place"], place)]
    return min(times) if times else None


_UNREADABLE = object()   # 会話の記録の行が JSON として読めない
_PARTIAL = object()   # 改行の無い最後の行（書きかけ）。決めるのに使わない


def _parse_row(line, last):
    """会話の記録の 1 行を読む。読めなければ _UNREADABLE。改行の無い最後の行は書きかけ（Claude Code が書いている途中）なので _PARTIAL。"""
    try:
        return json.loads(line)
    except ValueError:
        return _PARTIAL if last and not line.endswith("\n") else _UNREADABLE


def _origin_kind(row):
    """人かコマンドか知らせかを、origin の kind で返す。origin を書かない行・ユーザーの行でない行・書きかけの行は None。"""
    if row is _PARTIAL or not isinstance(row, dict) or row.get("type") != "user" or row.get("isSidechain"):
        return None
    origin = row.get("origin")
    return origin.get("kind") or "" if isinstance(origin, dict) else None


def talked_since(transcript, since):
    """会話の記録（transcript。Claude Code の <会話の id>.jsonl）に、時刻 since より後の人の文が在るか。True（在る）・False（無い）・
    None（記録を読めない・人の文の印を書かない Claude Code で見分けられない）。人の文は、Claude Code が行に書く origin の kind が human の
    文（入力フィールドに打った文。窓に打ち込まれたタスクもここに入る）。待ち受けが渡した知らせ（origin の kind が task-notification）と、
    /clear・/compact・/exit などのコマンドの行（origin を書かない）は人の文と数えない。引数なしの dispatch が、結果報告した後に人がその会話へ
    打ったか（人と話している途中か）を、会話を再開させずに見分けるのに使う（--done の印が人の文で外れるのと同じ守り）。"""
    try:
        with open(transcript, encoding="utf-8") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError):
        return None
    marked = False   # origin を書く Claude Code か（一度も見なければ、人の文を見分けられない）
    rows = (_parse_row(line, i == len(lines) - 1) for i, line in enumerate(lines) if line.strip())
    for row in rows:
        if row is _UNREADABLE:
            return None   # 読めない行が人の文かもしれない。見分けられないとして、畳まずに合図の側へ倒す
        kind = _origin_kind(row)
        marked = marked or kind is not None
        if kind == "human":
            at = timex.epoch(row.get("timestamp"))
            if at is None or at > since:
                return None if at is None else True
    return False if marked else None


# 部署の属性 company.fold-told: 引数なしの dispatch が、畳んでよいかの合図（fold_line）を送ったタスク番号。同じタスクには 2 度送らない
# （合図 1 本ごとに、手の空いた会話を再開させて文脈を読み直す費用がかかる）
FOLD_TOLD = "fold-told"


# 部署の属性 company.fold-tried: 引数なしの dispatch が会話を再開させずに畳もうとして、--retire の手が断ったタスク番号。同じタスクでは
# 試し直さない（回ごとにログへ同じ retired の行を足さない。断った訳は --retire が company.retire-kept とログに残す）
FOLD_TRIED = "fold-tried"


def fold_line(ask):
    """main に入ったのに終わりの印の無い部署へ、引数なしの dispatch が送る合図の本文（--say の知らせの本文。部署だけが読むので英語）。
    読み直す物を増やさないよう、短い決まった 1 行にする。"""
    # terms: english-begin
    return f"Ask {ask} is delivered and its branch is in main. Run --done unless you are in a talk with the owner."
    # terms: english-end
