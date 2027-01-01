"""部署の会話が自分で打つ、止まり方と終わり方（入口の dispatch.py --wait・--rest・--done）: 印を書く条件と、断る訳。
頼んだタスクの答えが出たかは askedwork.py、結果報告の後に部署が残る訳は leftovers.py が持つ。
Stop フックの入口は orders.py stop のまま。

orders.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import os
import typing

from kit import filex
import askedwork
import deptattrs
import gitx
import leftovers
import relays
import roster
import taskmarks
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from gitcore import GitDir
    import argparse
    from collections.abc import Mapping
    from taskcore.viewtypes import LogRow
    from wiring import Ports


def wait_for_input(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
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


def _wait_refused(attrs: deptattrs.Attrs, why: str, cwd: str) -> str | None:
    """--wait を断る文。断らなければ None。"""
    if not attrs.role:
        return f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。回答待ちは頼まれた部署の場所で印す"
    if not attrs.ask or attrs.delivered == attrs.ask:
        return "止めた: 結果報告していないタスクが無い（回答待ちにするタスクが無い）"
    return None if why else "止めた: 何の答えを誰から待つのかを --wait に書く"


def _wait(attrs: deptattrs.Attrs, why: str, ports: Ports, cwd: str) -> int:
    """今のタスクに回答待ちの印を付け、ログにも残す。終了の値を返す。"""
    ask = attrs.ask
    if not _record_waiting(attrs, {"id": ask, "kind": "waiting", "at": ports.now(), "why": why,
                                   "from": {"name": attrs.name, "session": attrs.session, "place": cwd}}, ports, cwd):
        return 1
    print(f"タスク番号 {ask} を回答待ちにした（{why}）。止まる前のフックは結果報告を促さない。人がこの会話に打つと印が外れる。"
          "答えが出たら --deliver で返す（答えを待つ間にこの部署の順番待ちにタスクが来たら、待ち受けがこのタスクを --park と同じに保留にして"
          f"次を渡す。保留の答えは --deliver <要約> --for {ask} で返す）")
    return 0


def _park(attrs: deptattrs.Attrs, why: str, ports: Ports, cwd: str) -> int:
    """--wait --park（保留）。受けたタスクと依頼元を company.parked に移し、今のタスクを空ける（次のタスクを受けられる）。結果報告済みの印は
    書かない（タスクはログで回答待ちのまま閉じず、--todo にも残る）。答えは --deliver --for <タスク番号> で返す。終了の値を返す。"""
    ask = attrs.ask
    try:
        deliver.parked_of(attrs, strict=True)
    except gitx.AttrError as e:
        print(f"止めた: {e}")
        return 2
    if not _record_waiting(attrs, deliver.park_record(attrs, cwd, why, ports.now()), ports, cwd):
        return 1
    print(f"タスク番号 {ask} を回答待ちのまま保留にした（{why}）。今のタスクは空いたので、順番待ちの次のタスクをターンの終わりに待ち受けが渡す。"
          f"タスク番号 {ask} はログで回答待ちのまま閉じない。答えが出たら --deliver <要約> --for {ask} で依頼元 {attrs.boss or '-'} へ返す")
    return 0


def _write_marks(cwd: str, marks: Mapping[str, str | None], ports: Ports, what: str) -> bool:
    """部署の場所 cwd の属性に印 marks を書き、書けたかを返す。書けなければ、印の呼び名 what で止めた行を出す。"""
    common = ports.git.common_dir(cwd)
    assert common is not None   # 部署の属性が在る場所は git の作業場
    try:
        provision.mark(cwd, gitx.root_of(common), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: {what}を書けなかった（{e}）")
        return False
    return True


def _record_waiting(attrs: deptattrs.Attrs, row: LogRow, ports: Ports, cwd: str) -> bool:
    """回答待ちの行 row を、打った場所の会社と依頼元のログに書き、部署の印をログに合わせる。印まで書けたかを返す。書けなければ、その行を出す。"""
    here = taskmarks.Receiver.at(cwd, ports.git)
    assert here is not None   # 部署の属性が在る場所は git の作業場
    try:
        with here.lock():
            here.record(row, [attrs.boss_inbox])
    except taskmarks.MarksBehind as e:
        print(f"タスク番号 {attrs.ask} を回答待ちとログに書いたが、部署の印を書けなかった（{e}）。{taskmarks.LATER}")
        return False
    except (gitx.GitError, OSError) as e:
        print(f"止めた: タスク番号 {attrs.ask} を回答待ちとログに書けなかった（{e}）。訳を片付けてから打ち直す")
        return False
    return True


def rest_here(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--rest。部署か窓口の会話が、今は会話を空にしてよい区切りだと印す（属性 company.rest に場所の会話の id。待ち受けが会話の
    始まりに今の会話の id へ書き直す属性なので、打った会話の id になる。待ち受けは、この印が自分の会話の id のときだけ区切りと見る）。このターンの終わりに
    待ち受け（wake_hook.py）が、窓の入力フィールドが空なら窓に /clear を打って空にし、印を外す。区切りかどうかは会話が役の本文の決まりで
    判断する（ここでは決めない）。人がその会話に打つと印が外れる（人と話している途中の会話を空にしない）。終了の値を返す。"""
    attrs = ports.attrs(cwd)
    if not attrs.role or not attrs.name:
        print(f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role と company.name が無い）。区切りは部署か窓口の場所で印す")
        return 2
    ask = attrs.ask
    pending = ask and attrs.delivered != ask
    moving = attrs.move_to and attrs.move_to != attrs.account
    if pending and not moving:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。区切りは、受けたタスクを結果報告で閉じてから印す（--move がほかのアカウントへ"
              f"移す印 company.{wakenames.MOVE_TO} を付けた会話だけは、結果報告の前でも印せる）")
        return 2
    if not _write_marks(cwd, {wakenames.REST: attrs.session or "1"}, ports, "区切りの印"):
        return 1
    if pending:
        # --move が移す印を付けたが、会話がターンの途中で移せなかった。区切りの印が結果報告の後にしか打てないと、タスクが長いと移す時が
        # 来ない（2026-10-19、p3 の週の枠が尽きる前に移そうとした部署。タスク番号 20261019-004101-f39d00 の困りごと）
        place = ports.git.git_dir(cwd)
        assert place is not None   # 部署の属性が在る場所は git の作業場
        print(f"区切りと印した。このターンの終わりに、待ち受けがこの会話をアカウント {attrs.move_to} へ移して起動し直し、"
              f"新しい会話にタスク番号 {ask} を渡す（会話は空にしない。移せなければ区切りの印 company.{wakenames.REST} を外し、この会話のまま続ける。"
              f"移す先の印 company.{wakenames.MOVE_TO} は残るので、次の --rest でまた試す）。新しい会話は前の会話の記憶を持たないので、"
              f"このターンを終える前に、作業場の git ディレクトリの {wakenames.HANDOFF}（{os.path.join(place, wakenames.HANDOFF)}）に"
              "引継ぎ（完了したこと・次の手）を書く。新しい会話への最初の文がそのファイルを指す")
        return 0
    print("区切りと印した。このターンの終わりに、窓の入力フィールドが空なら、機械がこの会話の窓に /clear を打って空にする"
          "（空にした後の会話の始まりに役の本文が足される。会社の形の起動の設定が起動したときと違えば、/clear の代わりに"
          "その設定で起動し直す）。人がこの会話に打つと印が外れる")
    return 0


def _never_folds(attrs: deptattrs.Attrs, common: str | None, place: GitDir | None, cwd: str) -> str | None:
    """--done で畳む部署でない場所（部署でない・窓口・always）なら断る文。畳む部署なら None。"""
    if not attrs.role or not attrs.name:
        return f"止めた: {cwd} は部署でない（git の設定 company.role と company.name が無い）。終わりは畳む部署の場所で印す"
    if not common or not place or filex.same(place, common):
        return "止めた: 窓口は畳まない。会話を空にしてよい区切りなら --rest で印す"
    if attrs.lifecycle == gitx.PERSISTENT:
        return "止めた: always の部署は畳まない。会話を空にしてよい区切りなら --rest で印す"
    return None


def _done_talk_id(attrs: deptattrs.Attrs, ports: Ports) -> SessionId | None:
    """部署の会話の id。属性に無く、打った会話が部署の裏の会話とも確かめられなければ、止めた行を出して None。決め方は roster.attrs_talk に
    打った会話の環境変数だけを渡す（属性の id、無ければ打った会話の短い id が属性の company.job と同じときのその会話の id）。属性は
    --done の印と一緒に書く（finish_here）。"""
    talk, _ = roster.attrs_talk(attrs, env=ports.env)
    if not talk:
        print("止めた: 部署の属性に会話の id（company.session）が無く、打ったこの会話が部署の裏の会話（短い id が company.job と同じ）とも"
              "確かめられないので、機械が会話を止めて畳めない。部署の会話の中から打ち直す")
    return talk


def _done_refuse_open_work(attrs: deptattrs.Attrs, common: str, place: GitDir, cwd: str, ports: Ports) -> int | None:
    """結果報告していないタスク・順番待ち・頼んで返事の来ていないタスク・未コミットの変更が在れば、止めた行を出して 2。無ければ None。"""
    ask = attrs.ask
    if ask and attrs.delivered != ask:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。終わりは、受けたタスクを結果報告で閉じてから印す")
        return 2
    if wakequeue.queued(deliver.inbox_of(common), place):
        print("止めた: 順番待ちにタスクが在る。待ち受けが渡す次のタスクを済ませてから印す")
        return 2
    waiting = askedwork.asked_open(deliver.inbox_of(common), attrs, ports.git.toplevel(cwd) or cwd)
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


def _done_refuse_unlanded(cwd: str, main: str, attrs: deptattrs.Attrs, ports: Ports) -> int | None:
    """ローカルにしか無い commit か、メインブランチに入っていないブランチが在れば、止めた行を出して 2。無ければ None。"""
    merged = leftovers.landed(cwd, main, attrs, ports.git, ports.gh)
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


def finish_here(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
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
    assert common is not None and place is not None   # _never_folds が、git の外の場所を断る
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
