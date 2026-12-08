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

一覧で回すとき（--pr・--issue 無し）は、2 の fresh で、自分が作者でレビュアーの付いていない PR を外し、会話の開いている PR を送り直すか決める。
会話の開いていない PR も、前に送った控えが有って、その後に自分以外の動きも head の変化も無ければ開かない（no_news）。
送り直す PR は、provision の前に古い会話を終えて（turn.close_session）ペインの作業場を畳み（clean.release）、同じ場所に立て直す。
前からある場所で 2 ターン目まで送る PR は、新しい会話を起動する前に、その場所で前に開いた会話の報告を残し（catchup_open.earlier_report）、
2 ターン目の後ろの一言でその場所を渡す（turn.keep_report・with_carry）。
最後に、自分の番でなくなった PR の、dispatch が開いた会話を終えて作業場を閉じ（catchup_tidy.step_back。worktree は残す。whose-turn の limited に
入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない）、閉じた PR の場所を片付ける（catchup_tidy.tidy。--dry-run は並べるだけ）。

片付け（--clean）は、元の clone の linked worktree のうち消してよいものを並べるだけで、--apply を付けた時だけ消す（nodes/clean.py）。

--pr N は自分の番の一覧（whose-turn）を使わず、指した PR だけを開く。止めている実装や、見に行くだけの PR に使う。会話がその PR の
場所で既に開いていても、手すきで手元の作業が無ければ、相手の新しい返事が無くても一覧の回の送り直しと同じに立て直して /catchup を打つ
（タスク 2d6839）。作業中・手元の作業が有る・会話が 2 つ以上・部署の作業場なら触らない。
どの回も、/catchup が届かなかった PR を、報告の終わりに 1 本 1 行で訳と一緒に出す（report.skipped）。
--issue N は、issue に結んだブランチの場所を開き（ブランチが無ければ GitHub に作って issue に結ぶ）、1 ターン目の /catchup N まで送って止める。
--no-second は 2 ターン目の文を送らず、/catchup だけで止める。
--open-only は --pr か --issue と一緒に使い、作業場と会話を開くだけで、/catchup も 2 ターン目の文も送らない（持ち主が会話で手で打つ。
タスク 4f95ed）。PR なら控え（dispatch-sent.json）に印 via: open_only を書き、印が残る間は、会話が開いていれば一覧の回が送り直さない。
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
        python3 dispatch.py --say <部署の名前か会社の名前かブランチか #PR の番号> (--text <文> | --brief <ファイル>) [--dry-run]
        python3 dispatch.py --deliver <要約のファイル> [--for <タスク番号> | --again] [--dry-run]
        python3 dispatch.py --goal <題> [--goal-source owner|ai] [--by-owner] [--under <目標>] [--text <要約>] [--on YYYY-MM-DD] [--order <数>]
                            [--done-when <終わりの条件の 1 行>] [--dry-run]（AI の目標は --done-when が要る）
        python3 dispatch.py --goal-set <目標> [--title <題>] [--text <要約>|-] [--under <目標>|-] [--on <日付>|-] [--order <数>|-]
                            [--goal-status active|paused|retired|completed] [--goal-source owner|ai] [--momentum on_track|at_risk|behind|-]
                            [--momentum-note <文>|-] [--done-when <文>|-] [--by-owner] [--dry-run]
        python3 dispatch.py --goal-update <目標> --text <一言> [--about <タスク番号>] [--dry-run] | --goal-link <タスク番号> (--under <目標> | --single) [--dry-run]
        python3 dispatch.py --goals [--all] | --goal-import <md> [--dry-run]（Markdown Kanban の md を持ち主の目標としてログへ移す）
        python3 dispatch.py --area-add <題> [--text <要約>] [--order <数>] [--dry-run] | --areas [--all]
        python3 dispatch.py --area-set <領域> [--title <題>] [--text <要約>|-] [--order <数>|-] [--area-status active|archived] [--dry-run]
        python3 dispatch.py --area-link <タスク番号> --area <領域>|- [--dry-run] | --goal-move <目標> --area <領域> [--by-owner] [--dry-run]
        python3 dispatch.py --board [--port <番号>] [--detach] [--restart]
        python3 dispatch.py --mcp      # MCP の stdio のサーバー（Claude Code・Codex の設定から起動する。docs/api.md の「MCP の stdio」）
        python3 dispatch.py --rest（部署か窓口の場所から。今は会話を空にしてよい区切りと印す）
        python3 dispatch.py --compact [焦点]（部署か窓口の場所から。同じ仕事の前の部分が完了したので、ここで compact してよい区切りと印す）
        python3 dispatch.py --done（畳む部署の場所から。結果報告してメインブランチに入れ終えたので、ターンの終わりに会話を止めて部屋を片付けてよいと印す）
        python3 dispatch.py --retire <部署>（畳む部署の会話を止めてから、--clean と同じ決まりで片付ける）
        python3 dispatch.py --land <部署> [--repo OWNER/NAME か代表の clone] [--dry-run]
        python3 dispatch.py [--repo 代表の clone] --queue-run -- <コマンド> [<引数> ...]（外のツールが --land と同じ列に並んで走る。queuerun.py）
        python3 dispatch.py --reorg [--name <新しい名前>] [--role <役>] [--persistent | --ephemeral] [--boss <依頼元> [--boss-account <名>]] [--dry-run]
        python3 dispatch.py --desk [<名前>] [--role <役>] [--dry-run]
        python3 dispatch.py --handover <前の名前> [--dry-run]（後継の部署の場所から、そのターンの中で）
        python3 dispatch.py --init --repo OWNER/NAME --source <代表の clone> | --init-company [--local] [--repo <代表の clone>]

部署の回（--task・--ask・--land・--tree）は、設定の [[repos]] が無くても、代表の clone の場所（--repo のパスか打った場所）から
会社を決める（shapes._department_repo）。[[repos]] は PR を開く回と、gh_user・copy_files を会社の形と別に決めたいときだけ要る。

PR と issue を開く回（--pr・--issue と引数なしの一覧）の流れは catchups.py が持つ。
--task（部署を立てる）は deptstart.py、--tree・--sync・--check は shapes.py、--init・--init-company は inits.py、--clean は cleans.py が持つ。
--ask（依頼。会社の形の設計 4.5）の流れは orders.py、--take・--withdraw・--first の流れは queuecmds.py、--deliver（結果報告）は delivers.py が持つ。
--say・--note は says.py、--nudge は nudges.py、--wait・--rest・--done は endings.py、--compact は compacts.py が持つ。
--reorg と --desk（部署と窓口の属性の付け替え）の流れは reorg.py が持つ。
--handover（部署か窓口の受け持ちを同じ会社のほかの部署へ移す）の流れは handover.py が持つ。
--retire（畳む部署の会話を止めて片付ける）の流れは retire.py が持つ。
"""

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
from wiring import Ports  # noqa: E402,F401  口の束は wiring が組み立てる（試験は dispatch.Ports で取る）
import config  # noqa: E402
import installed  # noqa: E402
import calls  # noqa: E402
import landing  # noqa: E402
import landorder  # noqa: E402
import queuerun  # noqa: E402
import move  # noqa: E402
import retire  # noqa: E402
import handover  # noqa: E402
import reorg  # noqa: E402
import rentfx  # noqa: E402
import rolelaunch  # noqa: E402
from nodes import role  # noqa: E402
import orders  # noqa: E402
import queuecmds  # noqa: E402
import nudges  # noqa: E402
import says  # noqa: E402
import endings  # noqa: E402
import convos  # noqa: E402
import compacts  # noqa: E402
import delivers  # noqa: E402
import starts  # noqa: E402
import todo  # noqa: E402
import reminds  # noqa: E402
import board  # noqa: E402
import api_core  # noqa: E402
import mcp_stdio  # noqa: E402
import goals  # noqa: E402
import areas  # noqa: E402
import cleans  # noqa: E402
import shapes  # noqa: E402
import deptstart  # noqa: E402
import inits  # noqa: E402
import catchups  # noqa: E402
import catchup_depts  # noqa: E402

# Windows の既定の標準入出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def _split_queue_run(argv):
    """--queue-run の後ろ（-- から先）は走らせるコマンドなので、argparse に渡す前に切り出す。(dispatch の引数, コマンドか None)。"""
    if "--queue-run" not in argv:
        return argv, None
    i = argv.index("--queue-run")
    rest = argv[i + 1:]
    return argv[:i + 1], rest[1:] if rest[:1] == ["--"] else []


def _queue_run_others(argv):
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


def _parser():
    """dispatch.py の引数の定義（main が読む）。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--repo")
    ap.add_argument("--dry-run", action="store_true", help="することの案までを決めて報告し、何も起動しない（--land では決まりと見立てだけを出し、push しない）")
    ap.add_argument("--pr", type=int, action="append", metavar="N",
                    help="自分の番の一覧を使わず、この番号の PR だけを開く（繰り返して複数）")
    ap.add_argument("--issue", type=int, metavar="N",
                    help="この issue に結んだブランチの場所を開き（無ければブランチを作って結ぶ）、/catchup N まで送って止める")
    ap.add_argument("--no-second", action="store_true", help="2 ターン目の文を送らず、/catchup だけで止める")
    ap.add_argument("--open-only", action="store_true",
                    help="--pr か --issue と一緒に: 作業場と会話を開くだけで、/catchup も 2 ターン目の文も送らない（会話で手で打つ）")
    ap.add_argument("--then", action="append", metavar="コマンド",
                    help="--pr と一緒に: その PR の会話に、このスラッシュコマンドを前のターンが終わってから 1 本ずつ順に打つ（繰り返して複数。"
                         "会話が開いて手すきなら立て直さずにその会話に、開いていなければ開いて /catchup の後に。2 ターン目の文は送らない）")
    ap.add_argument("--init", action="store_true", help="設定の下書きを書く（--repo と --source が要る。有れば上書きしない）")
    ap.add_argument("--source", help="--init と一緒に: そのリポジトリの代表の clone")
    ap.add_argument("--init-company", action="store_true",
                    help="会社の形（.claude/company.toml）の下書きを書く（--repo に代表の clone のパス。省けば今いる場所。有れば上書きしない）")
    ap.add_argument("--local", action="store_true",
                    help="--init-company と一緒に: リポジトリの中でなく、設定の置き場の companies/ に書く（commit しない側）")
    ap.add_argument("--check", action="store_true", help="始める前の確かめだけを走らせ、足りない物と直し方を出す")
    ap.add_argument("--clean", action="store_true", help="元の clone の worktree のうち消してよいものを並べる")
    ap.add_argument("--apply", action="store_true", help="--clean と一緒に: 並べたものを本当に消す")
    ap.add_argument("--task", metavar="名前", help="部署を 1 つ起動する。名前は会話・ペイン・作業場の名前になる（--branch と --brief が要る）")
    ap.add_argument("--branch", help="--task と一緒に: 部署のブランチ（在れば開き、無ければ作る）")
    ap.add_argument("--brief", help="--task と一緒に: 部署に最初に読ませるタスクのファイル")
    ap.add_argument("--base", help="--task と一緒に: ブランチを新しく作るときの元にする origin のブランチ（省けば既定のブランチ）")
    ap.add_argument("--from-name", help=f"--task か --ask と一緒に: 呼んだ会話の名前（{chat.NAME} の中から走らせれば自分で探す）")
    ap.add_argument("--from-account", help="--task か --ask と一緒に: 呼んだ会話のアカウントの名（同上）")
    ap.add_argument("--role", help=f"--task と一緒に: 部署の役（省けば会社の形の default_role、無ければ {deptstart.DEFAULT_ROLE}）")
    ap.add_argument("--persistent", action="store_true",
                    help="--task と一緒に: always の部署にする（--clean で畳まず、次のタスクを同じ部署で受ける。省けば畳む部署）")
    ap.add_argument("--tree", action="store_true", help=f"{term.NAME} に開いている会社ごとに、会社の情報と部署の様子を出す")
    ap.add_argument("--json", action="store_true", help="--tree か --todo か --rent-effect と一緒に: JSON で出す")
    ap.add_argument("--todo", metavar="タスク番号", nargs="?", const="",
                    help="受信箱のログからタスクの木（タスク → 回した先・出したタスク、と未解決の質問の続き）を作って出す。完了したブランチは出さない"
                         "（タスク番号を渡せばそのタスクから下を全部。誰のターンかは出さない。作った物は保存せず、開くたびに作り直す）")
    ap.add_argument("--all", action="store_true", help="--todo と一緒に: 完了したブランチも出す")
    ap.add_argument("--state", metavar="状態", help="--todo と一緒に: その状態のタスクだけを、木にせず更新の古い順に出す（カンマで区切って幾つでも。"
                    "queued・working・waiting・done・dropped・failed か、順番待ち・進行中・回答待ち・完了・中止・失敗）")
    ap.add_argument("--to", metavar="宛先", help="--todo と一緒に: 宛先がその部署の名前・会社の名前・「会社/名前」のタスクだけを、木にせず"
                    "更新の古い順に出す（--state を省けば開いている物だけ、--all で全部の状態）")
    ap.add_argument("--html", metavar="ファイル", help="--todo と一緒に: 1 枚の HTML のページに書く（--all もタスク番号も無ければ完了したブランチを初めは隠し、ページの中で出せる）")
    ap.add_argument("--sync", action="store_true", help=f"部署の属性から、{term.NAME} のペインの名前・表示名・札を付け直す")
    ap.add_argument("--ask", metavar="宛先", help="「会社/役」か部署の名前の部署か、会社の名前だけならその会社の窓口に頼む（--text か --brief。部署が無ければ --task と --branch で立てる）")
    ap.add_argument("--text", help="--ask・--note・--say・--settle と一緒に: タスク・足し・知らせ・問いを閉じた訳の文（長い物は --brief のファイルで渡す）")
    ap.add_argument("--forward", action="store_true", help="--ask と一緒に: 部署か窓口の場所から、受けているタスクをこのタスクで回したとして"
                    "閉じる（回した先はログにだけ書き、依頼元の会話は起動しない。結果と問いは今までどおり --deliver で返す）")
    ap.add_argument("--take", metavar="タスク番号", help="順番待ちの 1 件を、積んだ順を飛ばして取り出す。部署の場所から打てばその部署が今受け、"
                    "--ask <宛先>（と --task・--branch）を添えれば、タスク番号と依頼元をそのままにほかの部署へ頼み直す（--text は元の本文の前に置く添え書き）")
    ap.add_argument("--move", metavar="部署か窓口", help="立っている部署か本社の窓口の会話を、ほかのアカウントで起動し直す"
                    "（前の会話を止めてから。--account で名指さなければ、使用率の順で空いている物）")
    ap.add_argument("--account", help="--move と一緒に: 移る先のアカウントの名（今のアカウントを名指せば、同じアカウントのまま"
                    "会社の形の今の起動の設定で起動し直す）")
    ap.add_argument("--model", help="--task か --ask（部署を新しく立てるとき）か --move と一緒に: その部署だけのモデル（opus・sonnet など）。"
                    "会社の形の受け持ち・役の model より先に効き、部署の属性 company.model に残る（起動し直しても戻さない）。"
                    f"--move では、立っている部署の値を替えて起動し直す（{rolelaunch.OWN_CLEAR} なら外して会社の形の値に戻す）")
    ap.add_argument("--effort", help="--model と同じく、その部署だけの effort（" + "・".join(role.EFFORTS) + "）。属性 company.effort に残る")
    ap.add_argument("--if-limited", action="store_true",
                    help="--move と一緒に: 今のアカウントの使用率が上限に達しているときだけ移す（上限で止まったときのフックが付ける）")
    ap.add_argument("--if-changed", action="store_true",
                    help="--move と一緒に: new の部署を、会社の形の model・effort が起動したときと違うときだけ起動し直す"
                    "（今のアカウントに空きがあれば同じアカウントで。タスクを渡す前の待ち受けが付ける）")
    ap.add_argument("--withdraw", metavar="タスク番号", help="順番待ちの 1 件を、渡さずに中止する（ログに残す）。順番待ちに無いタスク番号なら、ログで開いていると出るタスクを、"
                    "中止の行を足して閉じる（受けた部署がまだ受けていれば止まる）")
    ap.add_argument("--nudge", metavar="部署", help="順番待ちが渡らずに止まった部署を動かす（会話が落ちていれば attach で戻し、"
                    "待ち受けが居ないか渡さずに待っていれば、窓に字を打たずに、手の空いた裏の会話を止めて attach で起動し直す。"
                    "受けたタスクを結果報告しないまま手の空いた部署には、順番待ちが空でも結果報告を促す 1 行をログに置く。ログに残す）")
    ap.add_argument("--first", metavar="タスク番号", help="順番待ちの 1 件を、その順番待ちの先頭に回す（急ぐ物を先にする。ログに残す）")
    ap.add_argument("--note", metavar="タスク番号", help="タスク番号のタスクに、変更・足し・中止を届ける（--text か --brief。部署がターンの途中でも、"
                    "ログの知らせでターンの終わりに待ち受けが渡す。順番待ちのタスクなら、渡すときの 1 行に添える）")
    ap.add_argument("--say", metavar="宛先", help="タスクに結び付かない、返事の要らない知らせを届ける（--text か --brief。宛先は部署の名前・"
                    "「会社/名前」・会社の名前〔窓口〕・作業場のブランチの名前・PR の「#番号」か「会社/#番号」。窓には打たず、いつもログに"
                    "知らせを置き、待ち受けが裏で渡す〔居なければ、ターンの終わりか会話の始まりに張られる待ち受けが渡す。手の空いた部署の"
                    "会話は裏で起動し直す〕。端末のペインに直に打つ代わり）")
    ap.add_argument("--call", nargs=2, metavar=("会社/役", "ツール"),
                    help="役の機械窓口のツールを呼ぶ（会社の形の [[roles.tools]]。片づかなければ同じ役か回す役の AI の部署に回す）")
    ap.add_argument("--input", help="--call と一緒に: ツールへの入力（JSON の字か @ファイル。省けば {}）")
    ap.add_argument("--after-task", metavar="部署の場所", help="部署を立てた後の合図: その部署の会社の形の [[task.after]] のツールを順に呼ぶ"
                    "（部署を新しく立てるたびに裏で打つ。手で打ってもよい）")
    ap.add_argument("--start", metavar="受け持ち", help="会社の形の起動方法（[skills.start]）の有る受け持ちを今起動する（名前か「会社/名前」。"
                    "結果報告は起動方法の report_to に返る）")
    ap.add_argument("--due", action="store_true", help=f"{term.NAME} に開いている会社の、周期（[skills.start] の every）の来た受け持ちを全部起動し、"
                    "見る時の来たリマインダーを担当者に知らせる（--ask と --deliver が通るたびに裏で打つ。手で打ってもよい）")
    ap.add_argument("--remind", metavar="何を見るか", help="部署か窓口の場所から、後で見ることをログにリマインダーとして残す（--on か --after を"
                    "付ける。見る時が来たら --due がこの会話に知らせ、--todo にも出る）")
    ap.add_argument("--on", metavar="日時", help="--remind と一緒に: 見る日（手元の時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）。"
                    "条件を文でしか書けない待ちは、見直す日をここに付ける")
    ap.add_argument("--after", metavar="タスク番号", action="append", help="--remind と一緒に: このタスクが閉じたら見る（何度でも付けられ、"
                    "--on と合わせて先に来た方で知らせる）")
    ap.add_argument("--remind-done", metavar="タスク番号", help="見たリマインダーを閉じる")
    ap.add_argument("--board", action="store_true", help="ログだけから、「要対応」（入力待ちのタスク・期限の近い目標・目標に上げる候補）・目標の木・AI が追っている物・"
                    "領域ごとのタスク・完了の 5 つのセクションのページを出す（127.0.0.1 だけで待ち受け、ログが変われば開き直さずに描き直す。docs/board.md）")
    ap.add_argument("--port", type=int, metavar="番号", help=f"--board と一緒に: 待ち受けるポート（省けば {board.PORT}）")
    ap.add_argument("--md", metavar="ファイル", action="append", help=argparse.SUPPRESS)   # 前の版の --board --md。打たれたら --goal-import を案内して止める
    ap.add_argument("--goal", metavar="題", help="目標をログに立てる（--goal-source・--by-owner・--under・--text・--on・--order を付けられる。"
                    "docs/ledger.md の「目標」）")
    ap.add_argument("--goal-set", metavar="目標", help="目標を直す（g- 付きの id か 6 文字。書いたフィールドだけ直し、値を - にすると消す。持ち主の目標の親・"
                    "completed・retired・owner への上げには --by-owner が要る）")
    ap.add_argument("--goal-update", metavar="目標", help="目標の進みの一言を書く（--text に一言、--about にタスク番号）")
    ap.add_argument("--goal-link", metavar="タスク番号", help="タスクを目標に結ぶ・結び直す（--under <目標>）か外す（--single）")
    ap.add_argument("--goals", action="store_true", help="開いている目標の木と、結んだタスクの数と状態を出す（--all で completed・retired も）")
    ap.add_argument("--goal-import", metavar="md", help="Markdown Kanban の md（~/todo/todo.md など）のカードを持ち主の目標に、書いたタスク番号を"
                    "結ぶタスクにしてログへ移す（同じ題の持ち主の目標が在るカードは移さない。--dry-run で見るだけ）")
    ap.add_argument("--goal-source", metavar="owner|ai", help="--goal・--goal-set と一緒に: 持ち主の目標（owner）か AI が追っている物（ai。--goal の既定）")
    ap.add_argument("--goal-status", metavar="状態", help="--goal-set と一緒に: active・paused・retired・completed")
    ap.add_argument("--by-owner", action="store_true", help="--goal・--goal-set・--goal-update・--goal-link と一緒に: 持ち主の言葉で書く"
                    "（行の by が owner になる。持ち主の目標を立てる・親を変える・閉じる・上げる時に要る）")
    ap.add_argument("--order", metavar="数", help="--goal・--goal-set と一緒に: 並び（小さいほど上。- で消す）")
    ap.add_argument("--momentum", metavar="勢い", help="--goal-set と一緒に: on_track・at_risk・behind（- で消す）")
    ap.add_argument("--momentum-note", metavar="文", help="--goal-set と一緒に: 勢いの一言（- で消す）")
    ap.add_argument("--about", metavar="タスク番号", help="--goal-update と一緒に: どのタスクについての記録か")
    ap.add_argument("--under", metavar="目標", help="--goal・--goal-set と一緒に: 親の目標（- で外す）。--ask・--goal-link と一緒に: "
                    "タスクをその目標に結ぶ")
    ap.add_argument("--single", action="store_true", help="--ask と一緒に: どの目標にも結ばない（ログに領域の在る会社では要らない）。--goal-link と一緒に: 結びを外す")
    ap.add_argument("--title", dest="goal_title", metavar="題", help="--goal-set・--area-set と一緒に: 目標・領域の題を替える")
    ap.add_argument("--done-when", metavar="1 行", help="--goal・--goal-set と一緒に: 目標の終わりの条件（何をしたら終わるか。AI の目標を立てる時に要る。"
                    "- で消す）")
    ap.add_argument("--area-add", metavar="題", help="領域（終わりの無い分類。docs/ledger.md の「領域」）をログに立てる（--text・--order を付けられる）")
    ap.add_argument("--area-set", metavar="領域", help="領域を直す（a- 付きの id か 6 文字か題。--title・--text・--order・--area-status。値を - にすると消す）")
    ap.add_argument("--area-link", metavar="タスク番号", help="タスクを領域に結ぶ・結び直す（--area <領域>）か外す（--area -）")
    ap.add_argument("--areas", action="store_true", help="領域の並びと、領域ごとの終わっていないタスクの数を出す（--all で archived も）")
    ap.add_argument("--goal-move", metavar="目標", help="終わりの無い分類だった目標を領域へ移す（--area に移す先。結んだタスクも移る。"
                    "持ち主の目標は --by-owner が要る）")
    ap.add_argument("--area", metavar="領域", help="--ask と一緒に: タスクをその領域に結ぶ（ログに領域の在る会社のルートのタスクは要る）。"
                    "--area-link・--goal-move と一緒に: 結ぶ・移す先の領域")
    ap.add_argument("--area-status", metavar="状態", help="--area-set と一緒に: active・archived")
    ap.add_argument("--detach", action="store_true", help="--board と一緒に: 裏で起動して終わる（記録は ~/.cache/works-dispatch/board.log）")
    ap.add_argument("--restart", action="store_true", help="--board と一緒に: 同じポートで動いている --board を止めてから起動し直す（プラグインを更新した後など）")
    ap.add_argument("--settle", metavar="タスク番号[#番号]", nargs="*", help="持ち主が担当者の未解決の質問を閉じた印をログに残す（結果報告かタスク番号。"
                    "#番号でその結果報告の何番目の問いだけ。--text に訳。--board から消える）")
    ap.add_argument("--before", metavar="日付", help="--settle と一緒に: この日時（手元の時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）より前に"
                    "結果報告された持ち主の問いを全部閉じる（溜まった物の片づけ。--dry-run で数だけ見る）")
    ap.add_argument("--copies", action="store_true", help="--settle と一緒に: 上へ写して返した問いの写しの側だけ閉じて、元の側（下のタスクの"
                    "結果報告）が開いたまま残った物を拾って閉じる（of の無かった頃の写しの片づけ。--dry-run で先に見る）")
    ap.add_argument("--deliver", metavar="要約のファイル", help="部署の場所から、要約を依頼元へ返す（項目が足りなければ送らない。- は標準入力）")
    ap.add_argument("--for", dest="for_ask", metavar="タスク番号", help="--deliver と一緒に: --ask … --forward で回して閉じたタスク（回した元か"
                    "回した先の番号）か、cause 付きの --ask で回した子のタスク（子かその元の番号）の、元の依頼元へ返す。--wait --park で保留にした"
                    "タスク番号なら、そのタスクを依頼元へ返して閉じる（どれも今受けているタスクは閉じない）")
    ap.add_argument("--again", action="store_true", help="--deliver と一緒に: 今受けているタスクを結果報告した後に、同じタスクの続き（結果報告の後に"
                    "出た、判断の要ること・直し）をもう一度返す（無ければ、結果報告済みのタスクへの --deliver は止まる）")
    ap.add_argument("--wait", metavar="訳", help="部署の場所から、今のタスクを人の回答待ちと印す（止まる前のフックが結果報告を促さない。"
                    "人がその会話に打つか、結果報告すると外れる）")
    ap.add_argument("--park", action="store_true", help="--wait と一緒に: 回答待ちのタスクを保留にして今のタスクを空ける（順番待ちの次のタスクを"
                    "受けられる。保留のタスクはログで回答待ちのまま閉じず、答えは --deliver --for <タスク番号> で返す）")
    ap.add_argument("--handover", metavar="前の名前", help="後継の部署の場所から、そのターンの中で: 同じ会社の部署か窓口（前の名前）の宛先・"
                    "未読の知らせ・順番待ち・保留のタスクをこの部署へ移し、前の場所の属性を消す（タスク番号と依頼元は替えない。--dry-run で移す物を出す）")
    ap.add_argument("--rest", action="store_true", help="部署か窓口の場所から、今は会話を空にしてよい区切りと印す（このターンの終わりに、"
                    "入力フィールドが空なら機械が窓に /clear を打つ。人がその会話に打つと外れる）")
    ap.add_argument("--compact", nargs="?", const="", metavar="焦点", help="部署か窓口の場所から、同じ仕事の前の部分が完了したので、ここで"
                    "compact してよい区切りと印す（このターンの終わりに、文脈が大きく入力フィールドが空なら、機械が窓に /compact <焦点> を打ち、"
                    "完了したら続きをさせる 1 行を会話に渡す。結果報告の前でも印せる。人がその会話に打つと外れる）")
    ap.add_argument("--done", action="store_true", help="畳む部署の場所から、結果報告してメインブランチに入れ終えたので片付けてよいと印す（このターンの"
                    "終わりに、機械が会話を止めて部屋を --clean と同じ決まりで片付ける。人がその会話に打つと外れる）")
    ap.add_argument("--retire", metavar="部署", help="畳む部署の会話を止めてから、部屋を --clean と同じ決まりで片付ける（--done の"
                    "ターンの終わりに機械が打つ。段取りが残った部屋を止めると決めたときも打つ）")
    ap.add_argument("--land", metavar="部署", help="部署の成果を、会社の形の [land] の決まりでメインブランチに入れる（ゲートを待ち、緑なら fast-forward）")
    ap.add_argument("--land-order", nargs="*", metavar="部署",
                    help="メインブランチへ入れる列（会社の形の [land] の queue）を出す。部署の名前かブランチを並べれば、その順に先に入れる"
                         "（判断役が決める。- だけなら指定を消して申し出た順に戻す。決め手は docs/land.md の「入れる順を決める」）")
    ap.add_argument("--queue-run", action="store_true",
                    help="-- の後ろのコマンドを、メインブランチへ入れる列（会社の形の [land] の queue）の先頭を取ってから走らせ、"
                         "終わったら次に渡す（works-dispatch の外のツールが --land と同じ列に並ぶ口。ほかの引数は --queue-run の前に書く。"
                         "終了の値はコマンドの物で、列に入れなければ 125。docs/land.md の「外のツールが列に並ぶ」）")
    ap.add_argument("--rent-effect", action="store_true",
                    help="借りるか買うかの部品（rent-or-buy）が効いたかの集計の点を出す（--since・--until の期間の会話の記録で、部品の"
                         "無かった世界との差を keepalive・compact の得失に分けて出し、閉じた待ちの結果を部品の判断の記録に足す。定義は docs/rent-effect.md）")
    ap.add_argument("--since", metavar="T", help="--rent-effect と一緒に: 期間の始まり（YYYY-MM-DDTHH:MM:SSZ。省けば 7 日前）")
    ap.add_argument("--until", metavar="T", help="--rent-effect と一緒に: 期間の終わり（含まない。省けば今）")
    ap.add_argument("--keep-removal", action="store_true",
                    help="--land と一緒に: 部署がメインブランチを知った後にほかの部署が入れた行を、このブランチが消していても入れる（わざと消すとき）")
    ap.add_argument("--reorg", action="store_true",
                    help=f"今いる部署の名前・役・always かどうか・依頼元を付け替え、{term.NAME} の表示を付け直す（--name・--role・--persistent か --ephemeral・--boss）")
    ap.add_argument("--name", help="--reorg と一緒に: 部署の新しい名前（前の名前は覚え、--land・--ask は前の名前でも引く）")
    ap.add_argument("--ephemeral", action="store_true",
                    help="--reorg と一緒に: 畳む部署にする（always をやめる）")
    ap.add_argument("--boss", help="--reorg と一緒に: 新しい依頼元（結果報告を返す会話）の名前")
    ap.add_argument("--boss-account", help="--reorg と一緒に: 新しい依頼元のアカウントの名（省けば名前だけで引く）")
    ap.add_argument("--desk", metavar="名前", nargs="?", const="",
                    help="本社で持ち主と話す今の会話を窓口として名付ける（役は --role、会社の形の desk_role、今の役、窓口 の順。"
                         f"名前を省けば今の名前か役の名前）。{term.NAME} の表示も付け直す")
    # タスクを外から操作する API と取る操作（設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）
    ap.add_argument("--assignee", metavar="取り手", help="--ask と一緒に: その取り手（<トークンの名前か local>/<名前>）だけがタスクを取れる"
                    "（--claim。省けば誰でも取れる）")
    ap.add_argument("--claim", metavar="タスク番号", help="タスクを期限つきで取る（--claimant が要る。--ttl で期限の秒。答えに fence の番号が出る）")
    ap.add_argument("--heartbeat", metavar="タスク番号", help="取ったタスクの期限を延ばす（--claimant と --fence が要る。--ttl で期限の秒）")
    ap.add_argument("--release", metavar="タスク番号", help="取ったタスクを外す（--claimant と --fence が要る）")
    ap.add_argument("--claimant", metavar="名前", help="--claim・--heartbeat・--release と一緒に: 取り手の名前（[a-z0-9._-] の 1〜64 字。"
                    "ログには local/<名前> で残る。既定は無い）")
    ap.add_argument("--ttl", type=int, metavar="秒", help=f"--claim・--heartbeat と一緒に: 期限の長さ（{api_core.C.TTL_MIN}〜{api_core.C.TTL_MAX}。"
                    f"省けば --claim は {api_core.C.TTL_DEFAULT}、--heartbeat は今の期限の長さ）")
    ap.add_argument("--fence", type=int, metavar="番号", help="--heartbeat・--release と一緒に: --claim が出した fence の番号")
    ap.add_argument("--token", nargs="+", metavar=("new|revoke", "名前"), help="API のトークンを作る（new <名前> --scope <範囲>。値は 1 度だけ出す）"
                    "か消す（revoke <名前>）。置き場は ~/.config/works-dispatch/tokens.toml")
    ap.add_argument("--scope", choices=api_core.SCOPES, help="--token new と一緒に: read・ask・owner（owner は持ち主の問いを閉じられる。"
                    "対話の端末からだけ作れる）")
    ap.add_argument("--mcp", action="store_true", help=f"MCP の stdio のサーバーとして動く（{chat.NAME}・Codex の設定から起動する。範囲は環境変数 "
                    "WORKS_DISPATCH_SCOPE の read か ask。docs/api.md の「MCP の stdio」）")
    # API の値を返す入口（_api_entries）が、CLI と同じ入口を打つときに渡す。人は打たない
    ap.add_argument("--id", dest="given_id", help=argparse.SUPPRESS)
    ap.add_argument("--via", choices=api_core.VIA, help=argparse.SUPPRESS)
    ap.add_argument("--result", help=argparse.SUPPRESS)
    return ap


def _result(a, **value):
    """--result <ファイル>: 終わりの値（番号・閉じた数など）を JSON で書く（API の値を返す入口が読む）。"""
    if a.result:
        pathlib.Path(a.result).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _api_entries(cwd, env=None, run=subprocess.run, mcp=False):
    """受け口の層（api_core.Core）に渡す値を返す入口の 3 つ（設計の 3 の「値を返す入口」と 8）。どれも CLI の --ask・--note・--settle を、
    この dispatch.py を別の処理として打って通す（止める条件が CLI とずれない。--board の糸の中で print を拾い合わない。部署を立てる途中で
    落ちても --board を巻き込まない）。期限は足さない（D5。CLI の --ask を手で打つのと同じに、終わるまで待つ）。会話の id（chat.SESSION_ENV）は渡さない: --board を会話の中から立てても、API から来たタスクの
    依頼元はトークンの名前で、その会話ではない。
    mcp が真（MCP の stdio。設計の 5）なら逆に、環境をそのまま渡し、--from-name を付けない: stdio のサーバーは MCP のクライアントの会話の
    中で動くので、依頼元は CLI の --ask を打ったときと同じに、打った会話から決める。"""
    env = dict(os.environ if env is None else env)
    if not mcp:
        env.pop(chat.SESSION_ENV, None)

    def boss(req):
        return [] if mcp else [f"--from-name={req['boss']}"]

    def call(args):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "result.json")
            p = run([sys.executable, os.path.abspath(__file__), *args, "--result", out], cwd=cwd, env=env,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
            try:
                value = json.loads(pathlib.Path(out).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                value = {}
        return {**value, "rc": p.returncode, "said": (p.stdout + p.stderr).strip()}

    def ask(req, check):
        head = "+++\ntitle = " + json.dumps(req["title"], ensure_ascii=False) + "\n+++\n"
        # 値は「--名前=値」の 1 つの要素で渡す（- で始まる本文や名前を、argparse がオプションと読まない）
        args = [f"--ask={req['to']}", "--text=" + head + (req.get("text") or ""), *boss(req), f"--via={req['via']}", f"--id={req['id']}"]
        args += [f"--{k}={req[k]}" for k in ("under", "area", "assignee") if req.get(k)]
        args += ["--single"] if req.get("single") else []
        return call(args + (["--dry-run"] if check else []))

    def note(req):
        return call([f"--note={req['task']}", f"--text={req['text']}", *boss(req), f"--via={req['via']}", f"--id={req['id']}"])

    def settle(req):
        return call(["--settle", req["question"], *boss(req), f"--via={req['via']}"]
                    + ([f"--text={req['why']}"] if req.get("why") else []))

    return ask, note, settle


def _claim(a, ports, op, tid):
    """--claim・--heartbeat・--release（設計の 3 の「タスクを取る（claim）」）。取り手は local/<--claimant>。"""
    if not a.claimant:
        print("止めた: --claimant <名前> が要る（既定は置かない。書き忘れた 2 本が同じ名前で取り合いに勝たないため）")
        return 2
    common = ports.git.common_dir(os.getcwd())
    if not common:
        print("止めた: 打った場所が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    core = api_core.Core(None, None, None, board.inbox_for([board.deliver.inbox_of(common)], ports.git.common_dir), env=ports.env)
    code, got = core.claim(op, tid, api_core.LOCAL, a.claimant, a.ttl, a.fence, via=None)
    lease = got.get("lease")
    if code == 200:
        print(f"{tid}: " + (f"取り手 {lease['claimant']}・fence {lease['fence']}・期限 "
                            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(lease['lease_expires_at']))}" if lease else "誰も取っていない"))
        return 0
    print(f"止めた: {tid}（{code} {got.get('reason')}）" + (f" {got.get('said')}" if got.get("said") else "")
          + (f" 今の取り手 {lease['claimant']}・fence {lease['fence']}" if lease else "")
          + (f" 状態 {got['state']}" if got.get("state") else ""))
    return 2 if code in (400, 404) else 1


def _token(a):
    """--token new <名前> --scope <範囲> / --token revoke <名前>（設計の 3 の「認証」）。"""
    path = api_core.tokens_path()
    verb, rest = a.token[0], a.token[1:]
    if verb not in ("new", "revoke") or len(rest) != 1:
        print("止めた: --token new <名前> --scope <範囲> か --token revoke <名前> の形で打つ")
        return 2
    if verb == "revoke":
        if not api_core.revoke_token(path, rest[0]):
            print(f"止めた: 名前 {rest[0]} のトークンは無い（{path}）")
            return 2
        print(f"消した: トークン {rest[0]}（動いている --board にも次の要求から効く）")
        return 0
    if not a.scope:
        print("止めた: --scope <read・ask・owner> が要る")
        return 2
    if a.scope == "owner" and not sys.stdin.isatty():
        print("止めた: 範囲 owner のトークンは、対話の端末（標準入力が端末）からだけ作る（AI が自分で持ち主の範囲を持たないため）")
        return 2
    try:
        value = api_core.new_token(path, rest[0], a.scope)
    except (ValueError, OSError) as e:
        print(f"止めた: {e}")
        return 2
    print(f"作った: トークン {rest[0]}（範囲 {a.scope}。{path} には SHA-256 の値だけを置いた）")
    print(f"値（この 1 度だけ出す。Authorization: Bearer <値> で送る）: {value}")
    return 0


def _goal(a, ports, which):
    """目標の口（goals.py）へ渡す。一緒に使えないオプションを先に止める。"""
    allowed = {"--goal": ("goal-source", "by-owner", "under", "text", "on", "order", "done-when"),
               "--goal-set": ("title", "text", "under", "on", "order", "goal-status", "goal-source", "momentum", "momentum-note", "by-owner",
                              "done-when"),
               "--goal-update": ("text", "about", "by-owner"), "--goal-link": ("under", "single", "by-owner"), "--goals": ("all",),
               "--goal-import": (), "--area-add": ("text", "order"), "--area-set": ("title", "text", "order", "area-status"),
               "--area-link": ("area",), "--areas": ("all",), "--goal-move": ("area", "by-owner")}[which]
    flags = {"goal-source": a.goal_source, "goal-status": a.goal_status, "by-owner": a.by_owner, "under": a.under, "text": a.text, "on": a.on,
             "order": a.order, "momentum": a.momentum, "momentum-note": a.momentum_note, "about": a.about, "single": a.single,
             "title": a.goal_title, "state": a.state, "all": a.all, "after": a.after, "ask": a.ask, "board": a.board, "todo": a.todo,
             "remind": a.remind, "done-when": a.done_when, "area": a.area, "area-status": a.area_status}
    extra = [f"--{k}" for k, v in flags.items() if v not in (None, False, []) and k not in allowed]
    if extra:
        print(f"止めた: {'・'.join(extra)} は {which} と一緒に使えない")
        return 2
    cwd = os.getcwd()
    return {"--goal": goals.add, "--goal-set": goals.change, "--goal-update": goals.note, "--goal-link": goals.link,
            "--goals": goals.show, "--goal-import": goals.migrate, "--area-add": areas.add, "--area-set": areas.change,
            "--area-link": areas.link, "--areas": areas.show, "--goal-move": areas.move}[which](a, ports, cwd)


# 段が返す「この段の入口ではないので、次の段へ」の印。入口の関数は None も返しうる（そのまま終了の値 0 になる）ので、None と分ける
_NEXT = object()


def main(argv=None, ports=None):
    """引数を読み、入口を 1 つ選んで回す。段は上から順に、一緒に使えない引数を止める（終了の値 2）か、受け持つ入口を回して
    その終了の値を返す。どの段も受け持たなければ、設定を読んでから回す入口（_repo_commands）へ進む。"""
    argv, command = _split_queue_run(sys.argv[1:] if argv is None else list(argv))
    ap = _parser()
    a = ap.parse_args(argv)
    ports = ports or Ports()
    if a.handover is not None and _handover_mixed(a, ap):
        return 2
    if a.queue_run:
        return _queue_run(a, argv, command, ports)
    for stage in (_model_effort_checks, _first_commands, _goal_commands, _remind_call_start_move, _handover_and_flags,
                  _todo_claim_token, _api_and_orders, _own_place_commands, _company_commands):
        rc = stage(a, ports)
        if rc is not _NEXT:
            return rc
    return _repo_commands(a, ports)


def _handover_mixed(a, ap):
    """--handover にほかの引数を足したか（足したなら、止めた訳を出して真）。"""
    flag = {x.dest: x.option_strings[0] for x in ap._actions if x.option_strings}
    with_ = [flag.get(k, k) for k, v in vars(a).items() if k not in ("handover", "dry_run", "config") and v != ap.get_default(k)]
    if with_:
        print(f"止めた: --handover は {'・'.join(with_)} と一緒に使えない（引き継ぎだけを打ち、完了してからほかのコマンドを打つ）")
        return True
    return False


def _model_effort_checks(a, ports):
    """--model・--effort を、受ける入口と一緒に、正しい値で渡したかを確かめる。"""
    if a.model is None and a.effort is None:
        return _NEXT
    # 部署だけのモデルと effort（rolelaunch.OWN_MODEL）。部署を立てる口（--task・--ask）と、立っている部署の値を替える --move だけが受ける
    if (a.task is None and a.ask is None and a.move is None or a.take is not None or a.start is not None or a.due
            or a.call is not None or a.after_task is not None):
        print("止めた: --model・--effort は --task か --ask（部署を新しく立てるとき）か --move と一緒にだけ使う")
        return 2
    if a.move is not None and (a.if_limited or a.if_changed):
        print("止めた: --model・--effort は --if-limited・--if-changed と一緒に使わない（--move <部署> --model … で値を替える）")
        return 2
    why = rolelaunch.own_problem(a.model, a.effort, clear=a.move is not None)
    if why:
        print(f"止めた: {why}")
        return 2
    return _NEXT


def _first_commands(a, ports):
    """--rent-effect・--init と、それらの前に止める引数（--since・--until・--input・もう無い --md）。"""
    if (a.since or a.until) and not a.rent_effect:
        print("止めた: --since と --until は --rent-effect と一緒にだけ使う")
        return 2
    if a.rent_effect:
        return rentfx.main(a.since, a.until, a.json)
    if a.init:
        return inits._init(a, ports)
    if a.input is not None and a.call is None:
        print("止めた: --input は --call と一緒にだけ使う")
        return 2
    if a.md:
        print("止めた: --md はもう無い。--board はログだけを読む。md のカードは --goal-import <md> でログへ移す（docs/board.md）")
        return 2
    return _NEXT


def _goal_commands(a, ports):
    """目標・領域のコマンド（_goal）と、それらとだけ一緒に使う引数の確かめ。"""
    goal_cmds = [n for n, v in (("--goal", a.goal), ("--goal-set", a.goal_set), ("--goal-update", a.goal_update),
                                ("--goal-link", a.goal_link), ("--goals", a.goals), ("--goal-import", a.goal_import), ("--area-add", a.area_add),
                                ("--area-set", a.area_set), ("--area-link", a.area_link), ("--areas", a.areas), ("--goal-move", a.goal_move))
                 if v is not None and v is not False]
    if len(goal_cmds) > 1:
        print(f"止めた: {'・'.join(goal_cmds)} は一緒に使えない（1 つずつ打つ）")
        return 2
    if goal_cmds:
        return _goal(a, ports, goal_cmds[0])
    if (a.under is not None or a.single) and a.ask is None:
        print("止めた: --under・--single は --ask と、目標のコマンド（--goal・--goal-set・--goal-link）と一緒にだけ使う")
        return 2
    if a.area is not None and a.ask is None:
        print("止めた: --area は --ask と、--area-link・--goal-move と一緒にだけ使う")
        return 2
    goal_only = [f for f, v in (("--goal-source", a.goal_source), ("--goal-status", a.goal_status), ("--by-owner", a.by_owner),
                                ("--order", a.order), ("--momentum", a.momentum), ("--momentum-note", a.momentum_note), ("--about", a.about),
                                ("--title", a.goal_title), ("--done-when", a.done_when), ("--area-status", a.area_status))
                 if v is not None and v is not False]
    if goal_only:
        print(f"止めた: {'・'.join(goal_only)} は目標・領域のコマンド（--goal・--goal-set・--goal-update・--goal-link・--area-add・--area-set など）"
              "と一緒にだけ使う")
        return 2
    if (a.on is not None or a.after) and a.remind is None:
        print("止めた: --on と --after は --remind・--goal・--goal-set と一緒にだけ使う")
        return 2
    return _NEXT


def _remind_call_start_move(a, ports):
    """--remind・--remind-done・--call・--after-task・--start・--due・--move。"""
    if a.remind is not None:
        return reminds.put(a, ports, os.getcwd())
    if a.remind_done is not None:
        return reminds.close(a, ports, os.getcwd())
    if a.call is not None:
        return calls.call(a, ports, os.getcwd(), deptstart._task)
    if a.after_task is not None:
        return calls.after_task(a, ports, deptstart._task)
    if a.start is not None or a.due:
        if a.start is not None and a.due:
            print("止めた: --start と --due は一緒に使えない（--start は 1 つを今、--due は周期の来た物を全部）")
            return 2
        return starts.start_now(a, ports, os.getcwd(), deptstart._task) if a.start is not None else starts.due_all(a, ports, deptstart._task, fold=lambda root: catchup_depts.fold_company(a, ports, root))
    if a.move is not None:
        return move.move(a, ports, os.getcwd(), deptstart._task)
    return _NEXT


def _handover_and_flags(a, ports):
    """--handover と、その前後に止める引数（--move・--ask・--wait・--deliver とだけ一緒に使う物）。"""
    if (a.account or a.if_limited or a.if_changed) and a.move is None:
        print("止めた: --account・--if-limited・--if-changed は --move と一緒にだけ使う")
        return 2
    if a.forward and (a.ask is None or a.take is not None):
        print("止めた: --forward は --ask と一緒にだけ使う（--take --ask はタスク番号と依頼元をそのまま回すので要らない）")
        return 2
    if a.park and a.wait is None:
        print("止めた: --park は --wait と一緒にだけ使う")
        return 2
    if a.handover is not None:
        return handover.handover(a, ports, ports.cwd())
    if a.for_ask is not None and a.deliver is None:
        print("止めた: --for は --deliver と一緒にだけ使う")
        return 2
    if a.again and a.deliver is None:
        print("止めた: --again は --deliver と一緒にだけ使う")
        return 2
    if a.again and a.for_ask is not None:
        print("止めた: --again と --for は一緒に使わない（--for の返しは今のタスクを閉じないので、--again は要らない）")
        return 2
    return _NEXT


def _todo_claim_token(a, ports):
    """--todo・--claim・--heartbeat・--release・--token と、--board・--settle・--ask・--note とだけ一緒に使う引数の確かめ。"""
    if (a.all or a.html or a.state or a.to) and a.todo is None:
        print("止めた: --all・--html・--state・--to は --todo と一緒にだけ使う")
        return 2
    if a.todo is not None:
        return todo.todo(a, ports, os.getcwd())
    if (a.port is not None or a.detach or a.restart) and not a.board:
        print("止めた: --port・--detach・--restart は --board と一緒にだけ使う")
        return 2
    if (a.before is not None or a.copies) and a.settle is None:
        print("止めた: --before と --copies は --settle と一緒にだけ使う")
        return 2
    claims = [(op, v) for op, v in (("acquire", a.claim), ("renew", a.heartbeat), ("release", a.release)) if v is not None]
    if len(claims) > 1:
        print("止めた: --claim・--heartbeat・--release は 1 つずつ打つ")
        return 2
    if (a.claimant is not None or a.ttl is not None or a.fence is not None) and not claims:
        print("止めた: --claimant・--ttl・--fence は --claim・--heartbeat・--release と一緒にだけ使う")
        return 2
    if claims:
        return _claim(a, ports, *claims[0])
    if a.scope is not None and a.token is None:
        print("止めた: --scope は --token new と一緒にだけ使う")
        return 2
    if a.token is not None:
        return _token(a)
    if a.assignee is not None and (a.ask is None or not api_core.FULL_NAME_RE.match(a.assignee)):
        print("止めた: --assignee は --ask と一緒に、<トークンの名前か local>/<名前>（[a-z0-9._-] の 1〜64 字）の形で渡す")
        return 2
    if a.given_id is not None and (a.ask is None and a.note is None or not api_core.ID_RE.match(a.given_id)):
        print("止めた: --id は --ask か --note と一緒に、YYYYMMDD-HHMMSS-<16 進の 6 字> の形で渡す")
        return 2
    return _NEXT


def _api_and_orders(a, ports):
    """--mcp・--board・--settle と、タスクのやりとり（--take・--withdraw・--first・--nudge・--note・--say・--ask）。"""
    if a.mcp:
        where = mcp_stdio.place(ports.env, os.getcwd())
        return mcp_stdio.serve(ports, where, lambda inbox_for: api_core.Core(*_api_entries(where, env=ports.env, mcp=True), inbox_for,
                                                                              env=ports.env, spawn=mcp_stdio.spawn))
    if a.board:
        return board.serve(a, ports, os.getcwd(), api=lambda inbox_for: api_core.Core(*_api_entries(os.getcwd()), inbox_for, env=ports.env))
    if a.settle is not None:
        out = {}
        rc = board.settle(a, ports, os.getcwd(), out)
        _result(a, **out)
        return rc
    if a.take is not None:
        return queuecmds.take(a, ports, os.getcwd(), deptstart._task)
    if a.withdraw is not None:
        return queuecmds.withdraw(a, ports, os.getcwd())
    if a.first is not None:
        return queuecmds.first(a, ports, os.getcwd())
    if a.nudge is not None:
        return nudges.nudge(a, ports, os.getcwd())
    if a.note is not None:
        out = {}
        rc = says.note(a, ports, os.getcwd(), out)
        _result(a, **out)
        return rc
    if a.say is not None:
        return says.say(a, ports, os.getcwd())
    if a.ask is not None:
        return _ask(a, ports)
    return _NEXT


def _ask(a, ports):
    """--ask（orders.ask）。目標の結び忘れを先に止め、送れたら --due を裏で打つ（starts.due_later）。"""
    cwd = os.getcwd()
    if a.under is not None and a.single:
        print("止めた: --under（目標に結ぶ）と --single（どの目標にも結ばない）は一緒に使わない")
        return 2
    rule, why = goals.for_ask(a, ports, cwd)   # 結び忘れの規則（判じるのは orders._ask。cause を決めた後）
    if why:
        print(why)
        return 2
    sent = {}
    rc = orders.ask(a, ports, cwd, deptstart._task, sent=sent, goal=rule)
    _result(a, id=sent.get("id"), to=sent.get("to"))
    if rc == 0 and not a.dry_run:
        starts.due_later(a, ports, cwd, "タスク")
    return rc


def _own_place_commands(a, ports):
    """打った会話の部署の場所で読む口（--deliver・--wait・--rest・--compact・--done）。"""
    if not (a.deliver is not None or a.wait is not None or a.rest or a.compact is not None or a.done):
        return _NEXT
    # 場所に結び付く口は、打った会話の部署の場所で読む（会話がシェルでほかの部署の場所へ移って打っても。convos.own_place）
    cwd, moved = convos.own_place(ports, os.getcwd())
    if moved:
        print(moved)
    if a.deliver is not None:
        rc = delivers.deliver_summary(a, ports, cwd)
        if rc == 0 and not a.dry_run:
            starts.due_later(a, ports, cwd, "結果報告")
        return rc
    if a.wait is not None:
        return endings.wait_for_input(a, ports, cwd)
    if a.rest:
        return endings.rest_here(a, ports, cwd)
    if a.compact is not None:
        return compacts.compact_here(a, ports, cwd)
    return endings.finish_here(a, ports, cwd)   # 残るのは --done


def _company_commands(a, ports):
    """部署と会社の形の口（--retire・--reorg・--desk・--tree・--sync・--init-company）と、その前に止める引数。"""
    if a.retire is not None:
        return retire.retire(a, ports, os.getcwd(), cleans._department_rows, cleans.DEPT_REASONS, deptstart._task)
    if a.text is not None:
        print("止めた: --text は --ask と一緒にだけ使う")
        return 2
    if a.reorg or a.desk is not None:
        if a.reorg and a.desk is not None:
            print("止めた: --reorg と --desk は一緒に使えない（部署は --reorg、本社の窓口は --desk）")
            return 2
        return reorg.reorg(a, ports, ports.cwd()) if a.reorg else reorg.desk(a, ports, ports.cwd())
    if a.keep_removal and a.land is None:
        print("止めた: --keep-removal は --land と一緒にだけ使う")
        return 2
    reorg_args = [n for n, v in (("--name", a.name), ("--ephemeral", a.ephemeral), ("--boss", a.boss),
                                 ("--boss-account", a.boss_account)) if v]
    if reorg_args:
        print(f"止めた: {', '.join(reorg_args)} は --reorg と一緒にだけ使う")
        return 2
    if a.tree or a.sync or a.json:
        return shapes._company(a, ports)

    if a.local and not a.init_company:
        print("止めた: --local は --init-company と一緒にだけ使う")
        return 2
    if a.init_company:
        return inits._init_company(a, ports, ports.cwd())
    return _NEXT


def _repo_commands(a, ports):
    """設定と会社（repo）を読んでから回す入口（--land-order・--land・--task・--clean・--check と、PR と issue を開く回）。"""
    # 部署の回（--task・--land）は、[[repos]] が無くても、代表の clone の場所から会社を決める（_department_repo）
    # --check は、[[repos]] が無ければ部署の回の前提だけを確かめる（_check）
    # --clean も部署の回と同じに決める（設定が無くても、--repo のパスか今いる場所の代表の clone の部署を片付ける）
    department = a.task is not None or a.land is not None or a.land_order is not None or a.clean
    try:
        cfg = config.load(a.config, os.environ, missing_ok=department or a.check)
        clone = shapes._clone_of(cfg, a.repo, ports) if a.check and cfg.repos else None
        repo = (shapes._department_repo(cfg, a.repo, ports, ports.cwd()) if department else
                None if a.check and (not cfg.repos or clone) else config.pick_repo(cfg, a.repo))
    except config.ConfigError as e:
        print(f"止めた: {e}")
        return 2
    rc = _open_flag_checks(a)
    if rc is not _NEXT:
        return rc
    return _repo_entry(a, ports, cfg, repo, clone)


def _open_flag_checks(a):
    """PR と issue を開く回・--task の引数の組み合わせを確かめる（--then は前後の空白を落として a に書き戻す）。"""
    if a.apply and not a.clean:
        print("止めた: --apply は --clean と一緒にだけ使う")
        return 2
    if a.issue is not None and a.pr:
        print("止めた: --issue と --pr は一緒に使えない（1 回に 1 つの入口）")
        return 2
    if a.open_only and not (a.pr or a.issue is not None):
        print("止めた: --open-only は --pr か --issue と一緒にだけ使う（一覧の回は、開いてと名指していない PR に /catchup を打たずに開かない）")
        return 2
    if a.open_only and a.no_second:
        print("止めた: --open-only と --no-second は一緒に使えない（--open-only は /catchup も送らない。/catchup だけ送るなら --no-second だけ）")
        return 2
    if a.then:
        if not a.pr or a.open_only or a.no_second:
            print("止めた: --then は --pr と一緒にだけ使い、--open-only・--no-second とは一緒に使えない"
                  "（--then は 2 ターン目の文の代わりにコマンドを打つ）")
            return 2
        bad = [c for c in a.then if not c.strip().startswith("/") or "\n" in c or "\r" in c]
        if bad:
            print(f"止めた: --then に渡せるのは 1 行のスラッシュコマンドだけ（/ で始まり、改行を含まない）: {bad[0]!r}")
            return 2
        a.then = [c.strip() for c in a.then]
    task_args = [n for n, v in (("--branch", a.branch), ("--brief", a.brief), ("--base", a.base), ("--from-name", a.from_name),
                                ("--from-account", a.from_account), ("--role", a.role), ("--persistent", a.persistent)) if v]
    if a.task is None and task_args:
        print(f"止めた: {', '.join(task_args)} は --task と一緒にだけ使う")
        return 2
    return _NEXT


def _repo_entry(a, ports, cfg, repo, clone):
    """読んだ設定と会社で、入口を 1 つ回す（どれも名指さなければ PR と issue を開く回）。"""
    if a.land_order is not None:
        if a.land is not None or a.task is not None or a.pr or a.issue is not None or a.clean or a.check:
            print("止めた: --land-order はほかの入口（--land・--task・--pr・--issue・--clean・--check）と一緒に使えない")
            return 2
        return landorder.main(repo, a.land_order, ports, a.config)
    if a.land is not None:
        if a.task is not None or a.pr or a.issue is not None or a.clean or a.check or a.no_second:
            print("止めた: --land はほかの入口（--task・--pr・--issue・--clean・--check・--no-second）と一緒に使えない")
            return 2
        return landing.main(cfg, repo, a.land, ports, cleans._department_rows, cleans.DEPT_REASONS, a.config, dry_run=a.dry_run,
                            keep_removal=a.keep_removal,
                            after=lambda rules, source, attrs, members=(): calls.fire(rules, source, ports, a, deptstart._task, attrs, members))
    if a.task is not None:
        if a.pr or a.issue is not None or a.clean or a.check or a.no_second:
            print("止めた: --task は --pr・--issue・--clean・--check・--no-second と一緒に使えない（1 回に 1 つの入口）")
            return 2
        if not (a.task.strip() and a.branch and a.brief):
            print("止めた: --task には、名前と --branch <ブランチ> と --brief <タスクのファイル> が要る")
            return 2
        return deptstart._task(cfg, repo, a, ports)
    if a.clean:
        return cleans._clean(cfg, repo, a.apply, ports)
    if a.check:
        if clone and clone not in cfg.repos:
            # 設定の [[repos]] に無い代表の clone のパス。部署の回は [[repos]] 無しで立つので、その clone の部署の前提を確かめる
            # （2026-10-19 に works-factory の会社で「設定の repos に無い」で止まり、要らない [[repos]] を手で書いた）
            return shapes._check(cfg._replace(repos=(clone,)), ports, task=True,
                          lead=f"{clone.source} は設定の [[repos]] に無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                               "（部署の回は [[repos]] が無くても立つ。PR を開く回も使うなら [[repos]] に足す）")
        return shapes._check(cfg, ports)
    return catchups._listing(a, cfg, repo, ports)


def _queue_run(a, argv, command, ports):
    """--queue-run。会社は部署の回と同じに、--repo か打った場所の代表の clone から決める（_department_repo）。"""
    others = _queue_run_others(argv)
    if others:
        print(f"止めた: --queue-run と一緒に使えるのは --repo と --config だけ（{' '.join(others)} は外す）", file=sys.stderr)
        return 2
    try:
        repo = shapes._department_repo(config.load(a.config, os.environ, missing_ok=True), a.repo, ports, ports.cwd())
    except config.ConfigError as e:
        print(f"止めた: メインブランチへ入れる列に入れない: {e}。コマンドは走らせていない", file=sys.stderr)
        return queuerun.QUEUE_FAILED
    return queuerun.main(repo, command, ports, a.config)


if __name__ == "__main__":
    # 前の版の置き場のパスで打たれたら、今入っている版で打ち直す（installed.py）
    hopped = installed.hop(__file__, sys.argv[1:])
    sys.exit(main() if hopped is None else hopped)
