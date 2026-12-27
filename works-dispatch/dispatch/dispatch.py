#!/usr/bin/env python3
"""自分の番の PR ごとに、そのブランチの作業場（元の clone の git worktree と herdr の作業場）を用意し、選んだアカウントの Claude Code で起動し、
1 ターン目に `/catchup <番号>`、2 ターン目に設定の文を送る。AI は使わない（設計書 works-dispatch/docs/specs/2026-10-14-catchup-dispatch-design.md）。

流れ（どのノードの次に何を呼ぶか）を持つのは入口の層（このファイルと、このファイルから役目で分けたファイル。終わりの一覧）だけ。
ノードは流れを知らない（D3）。
1. 始める前の確かめ。足りない物があれば全部並べて、何も起動せずに終了の値 2 で止まる
2. prs → sessions → （一覧で回すときは fresh）→ accounts → assign（ここまで外には書かない。--dry-run はここで、作業場を作るか使い直すかを
   報告して終える）
3. provision・信頼の印（元の clone を信頼済みのアカウントなら worktree にも付ける）・launch を 1 件ずつ順に全部先に済ませ、turn を 1 件ずつ
   並べて走らせる（1 件の /catchup が長くても、ほかが遅れない）
4. report
止まっている（blocked）・会話が開いている（already_open）などは誤りではないので、終了の値は 0。

一覧で回すとき（--pr・--issue 無し）は、2 の fresh で、会話の開いている PR を送り直すか決める。自分の PR でレビュアーの付いていない物は、
名指し（--pr）でも一覧でも、開くが 1 ターン目だけを送る。
会話の開いていない PR も、前に送った控えが有って、その後に自分以外の動きも head の変化も無ければ開かない（no_news）。
送り直す PR は、provision の前に部署の古い会話を止めて（movestop.stop_talk）ペインの作業場を畳み（clean.release）、同じ場所に立て直す。
前からある場所で 2 ターン目まで送る PR は、新しい会話を起動する前に、その場所で前に開いた会話の報告を残し（catchup_open.earlier_report）、
2 ターン目の後ろの一言でその場所を渡す（turn.keep_report・with_carry）。
最後に、自分の番でなくなった PR の部署の窓を閉じ（catchup_stepback.step_back。会話と worktree は残す。whose-turn の limited に
入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない）、閉じた PR の場所を片付け（PR の部署は catchup_fold.fold_pr_departments で畳む。catchup_tidy.tidy。--dry-run は並べるだけ）。

片付け（--clean）は、元の clone の linked worktree のうち消してよいものを並べるだけで、--apply を付けた時だけ消す（nodes/clean.py）。

--pr N は自分の番の一覧（whose-turn）を使わず、指した PR だけを開く。止めている実装や、見に行くだけの PR に使う。会話がその PR の
場所で既に開いていても、手すきでローカルの作業が無ければ、相手の新しい返事が無くても一覧の回の送り直しと同じに立て直して /catchup を打つ
（タスク 2d6839）。作業中・ローカルの作業が有る・会話が 2 つ以上・部署の作業場なら触らない。
どの回も、/catchup が届かなかった PR を、報告の終わりに 1 本 1 行で訳と一緒に出す（report.skipped）。
--issue N は、issue に結んだブランチの場所を開き（ブランチが無ければ GitHub に作って issue に結ぶ）、1 ターン目の /catchup N まで送って止める。
--no-second は 2 ターン目の文を送らず、/catchup だけで止める。
--open-only は --pr か --issue と一緒に使い、作業場と会話を開くだけで、/catchup も 2 ターン目の文も送らない（持ち主が会話で手で打つ。
タスク 4f95ed）。PR なら部署の属性 company.sent-via に印 open_only を書き、印が残る間は、会話が開いていれば一覧の回が送り直さない。
--open-only で名指した PR の会話が既に開いていれば、立て直さずにそのまま残す（already_open）。
--then <コマンド>（重ねて複数）は --pr と一緒に使い、その PR の会話にスラッシュコマンドを、前のターンが終わってから 1 本ずつ順に打つ
（catchup_open.type_then・turn.in_order。タスク 96bf89）。会話が開いて手すきなら、立て直さずにその会話へ --then のコマンドだけを打つ（前のレビューの
報告が会話に残る）。開いていなければ開いて、/catchup の後に打つ。どちらも 2 ターン目の文は送らない。どの 1 本も、打つ直前に会話が手すきで
入力フィールドに打ちかけの字が無いことを確かめ、そうでなければそこで止める（busy・typing）。何本目まで打ったかを報告の頭の行と
控え dispatch-then.json に書く。

--task 名前 は、部署を 1 つ立てる（deptstart._task）。ブランチの場所を PR と同じ決まりで開き（herdr の、元の clone の子の作業場）、使用率でアカウントを
1 つ選び（会社の形の役か受け持ちが account で名指したアカウントは、使えれば先に選ぶ）、その作業場で Claude Code の裏の会話（claude --bg）を、名前とタスクのファイルを読ませる最初の文を付けて起動し、同じペインで
attach して画面を出す（会社の形の設計 9.1）。最初の文の後ろに、呼んだ会話への連絡の道（同じアカウントなら SendMessage、違えば
--say）を書き足す。作業の終わりは待たない。作業場の git の設定 company.<名前> に、部署の属性（役・アカウント・会話の名前と
id・依頼元〔呼んだ会話〕）を書く（会社の形の設計 4.2）。--clean は、会話が終わりブランチがメインブランチに入った部署を、claude rm と一緒に片付ける。

--tree は、herdr に開いている会社（リポジトリ）ごとに、会社の情報（名前と受ける仕事）と部署（ブランチ・役・アカウント・依頼元・herdr の
状態）を出す（shapes._company。--json で JSON）。--sync は、部署の属性から herdr のペインの名前・表示名・札を付け直す（何度打っても同じ。会社の形が替わったときは、ターンの終わりの
フック shape_hook.py が、その会社の分を同じ中身で付け直す）。
どちらも dispatch の設定が無くても動く（有れば、会話のアカウントと、設定の置き場の会社の情報を見る）。

使い方: python3 dispatch.py [--config <パス>] [--repo OWNER/NAME] [--pr N ... | --issue N] [--no-second | --open-only] [--dry-run | --clean [--apply]]
        python3 dispatch.py --pr N ... --then <コマンド> [--then <コマンド> ...] [--dry-run]
        python3 dispatch.py --task <名前> --branch <ブランチ> --brief <タスクのファイル> [--repo OWNER/NAME か代表の clone] [--base <ブランチ>]
                            [--from-name <呼んだ会話の名前>] [--from-account <アカウントの名>] [--role <役>] [--model <モデル>] [--effort <effort>] [--dry-run]
        python3 dispatch.py --tree [--json] | --sync [--dry-run]
        python3 dispatch.py --ask <会社/役 か部署の名前か会社の名前> (--text <文> | --brief <ファイル>) [--task <名前> --branch <ブランチ>] [--model <モデル>] [--effort <effort>]
                            [--area <領域>] [--under <目標> | --single] [--dry-run]（ログに領域の在る会社のルートのタスクは --area が要る。
                            領域の無い会社でログに目標の在る物は --under か --single が要る）
        python3 dispatch.py --ask <宛先> (--text <文> | --brief <ファイル>) --via cli --from-name <名前> [--area <領域>] [--under <目標> | --single]
                            （Claude Code の会話の外のエージェントから。依頼元は「cli:<名前>」。結果は --todo <タスク番号> --json の reports）
        python3 dispatch.py --say <部署の名前か会社の名前かブランチか #PR の番号> (--text <文> | --brief <ファイル>) [--dry-run]
        python3 dispatch.py --deliver <要約のファイル> [--for <タスク番号> | --again] [--dry-run]
        python3 dispatch.py --goal <題> [--goal-source owner|ai] [--by-owner] [--under <目標>] [--text <要約>] [--on YYYY-MM-DD] [--order <数>]
                            [--done-when <終わりの条件の 1 行>] [--dry-run]（AI の目標は --done-when が要る）
        python3 dispatch.py --goal-set <目標> [--title <題>] [--text <要約>|-] [--under <目標>|-] [--on <日付>|-] [--order <数>|-]
                            [--goal-status active|paused|retired|completed] [--goal-source owner|ai] [--momentum on_track|at_risk|behind|-]
                            [--momentum-note <文>|-] [--done-when <文>|-] [--by-owner] [--dry-run]
        python3 dispatch.py --goal-update <目標> --text <一言> [--about <タスク番号>] [--dry-run] | --goal-link <タスク番号> (--under <目標> | --single) [--dry-run]
        python3 dispatch.py --goals [--all]
        python3 dispatch.py --area-add <題> [--text <要約>] [--order <数>] [--dry-run] | --areas [--all]
        python3 dispatch.py --area-set <領域> [--title <題>] [--text <要約>|-] [--order <数>|-] [--area-status active|archived] [--dry-run]
        python3 dispatch.py --area-link <タスク番号> --area <領域>|- [--dry-run] | --goal-move <目標> --area <領域> [--by-owner] [--dry-run]
        python3 dispatch.py --board [--port <番号>] [--detach] [--restart]
        python3 dispatch.py --mcp      # MCP の stdio のサーバー（Claude Code・Codex の設定から起動する。docs/api.md の「MCP の stdio」）
        python3 dispatch.py --rest（部署か窓口の場所から。今は会話を空にしてよい区切りと印す）
        python3 dispatch.py --compact [焦点]（部署か窓口の場所から。同じ仕事の前の部分が完了したので、ここで compact してよい区切りと印す）
        python3 dispatch.py --done（畳む部署の場所から。結果報告してメインブランチに入れ終えたので、ターンの終わりに会話を止めて部屋を片付けてよいと印す）
        python3 dispatch.py --retire <部署> [--dry-run]（畳む部署の会話を止めてから、--clean と同じ決まりで片付ける）
        python3 dispatch.py --land <部署> [--repo OWNER/NAME か代表の clone] [--dry-run]
        python3 dispatch.py [--repo 代表の clone] --queue-run -- <コマンド> [<引数> ...]（外のツールが --land と同じ列に並んで走る。queuerun.py）
        python3 dispatch.py --reorg [--name <新しい名前>] [--role <役>] [--persistent | --ephemeral] [--boss <依頼元> [--boss-account <名>]] [--seat] [--dry-run]
        python3 dispatch.py --desk [<名前>] [--role <役>] [--dry-run]
        python3 dispatch.py --handover <前の名前> [--dry-run]（後継の部署の場所から、そのターンの中で）
        python3 dispatch.py --init --repo OWNER/NAME --source <代表の clone> | --init-company [--local] [--repo <代表の clone>]

部署の回（--task・--ask・--land・--tree）は、設定の [[repos]] が無くても、代表の clone の場所（--repo のパスか打った場所）から
会社を決める（shapes._department_repo）。[[repos]] は PR を開く回と、gh_user・copy_files を会社の形と別に決めたいときだけ要る。

PR と issue を開く回（--pr・--issue と引数なしの一覧）の流れは catchups.py が持つ。
--task（部署を立てる）は deptstart.py、--tree・--sync・--check は shapes.py、--init・--init-company は inits.py、--clean は cleans.py が持つ。
--ask（依頼。会社の形の設計 4.5）の流れは askflow.py、--take・--withdraw・--first の流れは queuecmds.py、--deliver（結果報告）は delivers.py が持つ。
--say・--note は says.py、--nudge は nudges.py、--wait・--rest・--done は endings.py、--compact は compacts.py が持つ。
--reorg（部署の属性の付け替え）の流れは reorg.py、--desk（本社の窓口の席）は desks.py が持つ。
--handover（部署か窓口の受け持ちを同じ会社のほかの部署へ移す）の流れは handover.py が持つ。
--retire（畳む部署の会話を止めて片付ける）の流れは retire.py が持つ。
引数の定義と、どの引数の組み合わせを止めるかは、口ごとのファイル（*cmds.py）が一緒に持つ。このファイルは、それを --help に並べる順（OPTIONS）と、
止める・回す順（STAGES）と、main と --queue-run を持つ。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wiring import Ports  # noqa: E402,F401  口の束は wiring が組み立てる（試験は dispatch.Ports で取る）
import apicmds  # noqa: E402
import askcmds  # noqa: E402
import companycmds  # noqa: E402
import goalcmds  # noqa: E402
import installed  # noqa: E402
import movecmds  # noqa: E402
import placecmds  # noqa: E402
import repocmds  # noqa: E402
import routing  # noqa: E402
import startcmds  # noqa: E402
import viewcmds  # noqa: E402
from kit.outcome import CommandMissing  # noqa: E402

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

# Windows の既定の標準入出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def _split_queue_run(argv: list[str]) -> tuple[list[str], list[str] | None]:
    """--queue-run の後ろ（-- から先）は走らせるコマンドなので、argparse に渡す前に切り出す。(dispatch の引数, コマンドか None)。"""
    if "--queue-run" not in argv:
        return argv, None
    i = argv.index("--queue-run")
    rest = argv[i + 1:]
    return argv[:i + 1], rest[1:] if rest[:1] == ["--"] else []


def _queue_run_others(argv: Sequence[str]) -> list[str]:
    """--queue-run の前に書いた、--repo と --config のほかの引数（--queue-run はほかの入口と混ぜると、先に読む入口に黙って飲まれるので止める）。"""
    head, out, i = argv[:-1], [], 0
    while i < len(head):
        if head[i] in ("--repo", "--config"):
            i += 2
            continue
        if not head[i].startswith(("--repo=", "--config=")):
            out.append(head[i])
        i += 1
    return out


def _option_queue_run(ap: argparse.ArgumentParser) -> None:
    """引数の定義: 外のツールが --land と同じ列に並ぶ口。"""
    ap.add_argument("--queue-run", action="store_true",
                    help="-- の後ろのコマンドを、メインブランチへ入れる列（会社の形の [land] の queue）の先頭を取ってから走らせ、"
                         "終わったら次に渡す（works-dispatch の外のツールが --land と同じ列に並ぶ口。ほかの引数は --queue-run の前に書く。"
                         "終了の値はコマンドの物で、列に入れなければ 125。docs/land.md の「外のツールが列に並ぶ」）")


# 引数の定義。並びは --help に並ぶ順（変えると --help の出力が変わる）。どの口がどの引数を持つかは、各々のモジュールの options* が持つ
OPTIONS = (
    repocmds.options_open, companycmds.options_init, repocmds.options_upkeep, repocmds.options_task,
    companycmds.options_tree, viewcmds.options_todo, companycmds.options_sync,
    askcmds.options_ask, movecmds.options, askcmds.options_queue, startcmds.options, viewcmds.options_board,
    goalcmds.options_goals, goalcmds.options_areas, viewcmds.options_settle, placecmds.options, companycmds.options_retire,
    repocmds.options_land, _option_queue_run, viewcmds.options_rent, repocmds.options_keep_removal, companycmds.options_reorg,
    askcmds.options_assignee, apicmds.options, askcmds.options_outside)

# 段の並び（routing.py の約束）。上から順に、一緒に使えない引数を止めるか、受け持つ入口を回す。幾つも打ち間違えたときに出る訳も、この順で決まる
STAGES = (
    movecmds.own_flags, viewcmds.rent_commands, companycmds.init, startcmds.stray_input, viewcmds.gone_md,
    goalcmds.commands, startcmds.commands, movecmds.commands, askcmds.stray_forward, placecmds.handover_commands,
    viewcmds.todo_commands, apicmds.commands, askcmds.marks, apicmds.mcp, viewcmds.board_commands, askcmds.commands, placecmds.commands,
    companycmds.retire_commands, askcmds.stray_text, companycmds.reorg_commands, repocmds.stray_keep_removal, companycmds.shape_commands,
    repocmds.commands)


def _parser() -> argparse.ArgumentParser:
    """dispatch.py の引数の定義（main が読む）。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--repo")
    ap.add_argument("--dry-run", action="store_true", help="することの案までを決めて報告し、何も起動しない（--land では決まりと見立てだけを出し、push しない）")
    for options in OPTIONS:
        options(ap)
    return ap


def main(argv: Sequence[str] | None = None, ports: Ports | None = None) -> int | None:
    """引数を読み、入口を 1 つ選んで回す。段は上から順に、一緒に使えない引数を止める（終了の値 2）か、受け持つ入口を回して
    その終了の値を返す（STAGES）。最後の段（repocmds.commands）は必ず受け持つ。外のコマンド（claude・git など）が無くて段が進めなければ、
    どれが無いかと直し方を 1 行で出して 1 を返す。"""
    argv, command = _split_queue_run(sys.argv[1:] if argv is None else list(argv))
    ap = _parser()
    a = ap.parse_args(argv)
    ports = ports or Ports()
    if a.handover is not None and placecmds.handover_mixed(a, ap):
        return 2
    if a.queue_run:
        return _queue_run(a, argv, command, ports)
    try:
        rc = routing.first_taken(STAGES, a, ports)
    except CommandMissing as e:
        print(f"止めた: {e}", file=sys.stderr)
        return 1
    assert rc is None or isinstance(rc, int)   # 最後の段が必ず受け持つので、routing.NEXT は残らない
    return rc


def _queue_run(a: argparse.Namespace, argv: Sequence[str], command: list[str] | None, ports: Ports) -> int:
    """--queue-run。会社は部署の回と同じに、--repo か打った場所の代表の clone から決める（_department_repo）。"""
    others = _queue_run_others(argv)
    if others:
        print(f"止めた: --queue-run と一緒に使えるのは --repo と --config だけ（{' '.join(others)} は外す）", file=sys.stderr)
        return 2
    import config
    try:
        import shapes
        repo = shapes._department_repo(config.load(a.config, os.environ, missing_ok=True), a.repo, ports, ports.cwd())
    except (config.ConfigError, CommandMissing) as e:
        print(f"止めた: メインブランチへ入れる列に入れない: {e}。コマンドは走らせていない", file=sys.stderr)
        import queuerun
        return queuerun.QUEUE_FAILED
    import queuerun
    return queuerun.main(repo, command or [], ports, a.config)


if __name__ == "__main__":
    # 前の版の置き場のパスで打たれたら、今入っている版で打ち直す（installed.py）
    hopped = installed.hop(__file__, sys.argv[1:])
    sys.exit(main() if hopped is None else hopped)
