#!/usr/bin/env python3
"""自分の番の PR ごとに、そのブランチの作業場（元の clone の git worktree と herdr の作業場）を用意し、選んだアカウントの Claude Code で起動し、
1 ターン目に `/catchup <番号>`、2 ターン目に設定の文を送る。AI は使わない（設計書 works-dispatch/docs/specs/2026-10-14-catchup-dispatch-design.md）。

流れ（どのノードの次に何を呼ぶか）を持つのはこのファイルだけ。ノードは流れを知らない（D3）。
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
前からある場所で 2 ターン目まで送る PR は、新しい会話を起動する前に、その場所で前に開いた会話の報告を残し（_earlier_report）、
2 ターン目の後ろの一言でその場所を渡す（turn.keep_report・with_carry）。
最後に、自分の番でなくなった PR の、dispatch が開いた会話を終えて作業場を閉じ（_step_back。worktree は残す。whose-turn の limited に
入った PR は、自分の番でないという判定が取りこぼしの上に立つので閉じない）、閉じた PR の場所を片付ける（_tidy。--dry-run は並べるだけ）。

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
（_type_then・turn.in_order。タスク 96bf89）。会話が開いて手すきなら、立て直さずにその会話へ --then のコマンドだけを打つ（前のレビューの
報告が会話に残る）。開いていなければ開いて、/catchup の後に打つ。どちらも 2 ターン目の文は送らない。どの 1 本も、打つ直前に会話が手すきで
入力フィールドに打ちかけの字が無いことを確かめ、そうでなければそこで止める（busy・typing）。何本目まで打ったかを報告の頭の行と
控え dispatch-then.json に書く。

--task 名前 は、部署を 1 つ立てる（_task）。ブランチの場所を PR と同じ決まりで開き（herdr の、元の clone の子の作業場）、使用率でアカウントを
1 つ選び（会社の形の役か受け持ちが account で名指したアカウントは、使えれば先に選ぶ）、その作業場で Claude Code の裏の会話（claude --bg）を、名前とタスクのファイルを読ませる最初の文を付けて起動し、同じペインで
attach して画面を出す（会社の形の設計 9.1）。最初の文の後ろに、呼んだ会話への連絡の道（同じアカウントなら SendMessage、違えば
--say）を書き足す。作業の終わりは待たない。作業場の git の設定 company.<名前> に、部署の属性（役・アカウント・会話の名前と
id・依頼元〔呼んだ会話〕）を書く（会社の形の設計 4.2）。--clean は、会話が終わりブランチがメインブランチに入った部署を、claude rm と一緒に片付ける。

--tree は、herdr に開いている会社（リポジトリ）ごとに、会社の情報（名前と受ける仕事）と部署（ブランチ・役・アカウント・依頼元・herdr の
状態）を出す（_company。--json で JSON）。--sync は、部署の属性から herdr のペインの名前・表示名・札を付け直す（何度打っても同じ。会社の形が替わったときは、ターンの終わりの
フック shape_hook.py が、その会社の分を同じ中身で付け直す）。
どちらも dispatch の設定が無くても動く（有れば、会話のアカウントと、設定の置き場の会社の情報を見る）。

使い方: python3 dispatch.py [--config <パス>] [--repo OWNER/NAME] [--pr N ... | --issue N] [--no-second | --open-only] [--dry-run | --clean [--apply]]
        python3 dispatch.py --pr N ... --then <コマンド> [--then <コマンド> ...] [--dry-run]
        python3 dispatch.py --task <名前> --branch <ブランチ> --brief <タスクのファイル> [--repo OWNER/NAME か代表の clone] [--base <ブランチ>]
                            [--from-name <呼んだ会話の名前>] [--from-account <アカウントの名>] [--role <役>] [--model <モデル>] [--effort <effort>] [--dry-run]
        python3 dispatch.py --tree [--json] | --sync [--dry-run]
        python3 dispatch.py --ask <会社/役 か部署の名前か会社の名前> (--text <文> | --brief <ファイル>) [--task <名前> --branch <ブランチ>] [--model <モデル>] [--effort <effort>]
                            [--under <目標> | --single] [--dry-run]（ログに目標の在る会社のルートのタスクは --under か --single が要る）
        python3 dispatch.py --say <部署の名前か会社の名前かブランチか #PR の番号> (--text <文> | --brief <ファイル>) [--dry-run]
        python3 dispatch.py --deliver <要約のファイル> [--for <タスク番号> | --again] [--dry-run]
        python3 dispatch.py --goal <題> [--goal-source owner|ai] [--by-owner] [--under <目標>] [--text <要約>] [--on YYYY-MM-DD] [--order <数>] [--dry-run]
        python3 dispatch.py --goal-set <目標> [--title <題>] [--text <要約>|-] [--under <目標>|-] [--on <日付>|-] [--order <数>|-]
                            [--goal-status active|paused|retired|completed] [--goal-source owner|ai] [--momentum on_track|at_risk|behind|-]
                            [--momentum-note <文>|-] [--by-owner] [--dry-run]
        python3 dispatch.py --goal-update <目標> --text <一言> [--about <タスク番号>] [--dry-run] | --goal-link <タスク番号> (--under <目標> | --single) [--dry-run]
        python3 dispatch.py --goals [--all] | --goal-import <md> [--dry-run]（Markdown Kanban の md を持ち主の目標としてログへ移す）
        python3 dispatch.py --board [--port <番号>] [--detach] [--restart]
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
会社を決める（_department_repo）。[[repos]] は PR を開く回と、gh_user・copy_files を会社の形と別に決めたいときだけ要る。

--ask と --deliver（依頼と結果報告。会社の形の設計 4.5）の流れは orders.py が持つ。
--reorg と --desk（部署と窓口の属性の付け替え）の流れは reorg.py が持つ。
--handover（部署か窓口の受け持ちを同じ会社のほかの部署へ移す）の流れは handover.py が持つ。
--retire（畳む部署の会話を止めて片付ける）の流れは retire.py が持つ。
"""

import argparse
import collections
import concurrent.futures
import contextlib
import io
import json
import os
import pathlib
import re
import shlex
import sys
import time
import tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
import wiring  # noqa: E402
from wiring import Ports  # noqa: E402,F401  口の束は wiring が組み立てる（試験と shape_hook は dispatch.Ports で取る）
import config  # noqa: E402
import filex  # noqa: E402
import ghx  # noqa: E402
import gitx  # noqa: E402
import installed  # noqa: E402
import jsonio  # noqa: E402
import calls  # noqa: E402
import landing  # noqa: E402
import landorder  # noqa: E402
import queuerun  # noqa: E402
import move  # noqa: E402
import retire  # noqa: E402
import handover  # noqa: E402
import reorg  # noqa: E402
import limits  # noqa: E402
import rentx  # noqa: E402
import rentfx  # noqa: E402
import tierx  # noqa: E402
from nodes import accounts, assign, clean, cost, deliver, fresh, launch, provision, prs, report, role, sessions, sync, tools, tree, turn, wake  # noqa: E402
import orders  # noqa: E402
import compacts  # noqa: E402
import delivers  # noqa: E402
import roster  # noqa: E402
import starts  # noqa: E402
import todo  # noqa: E402
import reminds  # noqa: E402
import board  # noqa: E402
import goals  # noqa: E402

# Windows の既定の標準入出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

DEFAULT_ROLE = role.DEFAULT   # --role を渡さず、会社の形に default_role も無いときの役


def _key(repo, number):
    return f"{repo.repo}#{number}"


THEN_IN = "type_in"   # --dry-run の結末の語: --then のコマンドを、開いている会話に立て直さずに打つ見込み
OPEN_ONLY = "open_only"   # 控えの via: --open-only で開いただけで、/catchup を送っていない（持ち主が手で打つ）


def _sent_record(v):
    """dispatch-sent.json の 1 件を {at, head, listed, open_only} にする。前の版は時刻だけを書いた。listed は一覧の回で送った印（via が listing）。
    印の無い控え（--pr・--issue で送った物と、印を書く前の版の物）は、出どころを言い切れないので listed を偽にする。
    open_only は --open-only で開いた印（via が open_only）。at と head は開いた時の物。"""
    if isinstance(v, (int, float)):
        return {"at": v, "head": None, "listed": False, "open_only": False}
    via = (v or {}).get("via")
    return {"at": (v or {}).get("at"), "head": (v or {}).get("head"), "listed": via == "listing", "open_only": via == OPEN_ONLY}


def _pane_at(h, path):
    """作業フォルダがちょうど path で、herdr が Claude Code の会話を見ているペインの ID（無ければ None）。読めなければ HerdrError。"""
    return next((p["pane_id"] for p in h.panes()
                 if p.get("agent") == chat.AGENT and os.path.realpath(p.get("cwd") or "") == os.path.realpath(path)), None)


def _end_conversation(ports, path):
    """その場所の会話を終える（turn.close_session）。(closed か close_failed, 訳)。herdr に会話のペインが無ければ
    （会話が herdr の外の端末に居るなど）終えない。"""
    try:
        pane = _pane_at(ports.term, path)
    except term.Error as e:
        return "close_failed", f"{term.NAME} のペインを読めない（{e}）"
    if not pane:
        return "close_failed", f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話は終えない）"
    got = turn.close_session(pane, ports.term)
    if got == turn.ATTACHED:
        return "close_failed", (f"ペイン {pane} は裏の会話を開いた attach の窓なので /exit を打たない"
                                "（/exit は attach だけを閉じ、窓に会話の一覧の画面が残る。部署の会話なら --retire で畳む）")
    return got, None if got == "closed" else f"ペイン {pane} の会話が /exit で終わらなかった"


def _earlier_report(cfg, ports, r, notes):
    """その PR の場所で前に開いた会話（全アカウントの、その場所の会話の記録。送り直しで終えた会話も、持ち主が閉じた会話も）のうち、
    報告の在るいちばん新しい物（/catchup だけで終えた会話は飛ばす）の報告を、場所の git の置き場（git が追わず、作業ツリーを汚さない。
    worktree を消せば一緒に消える）の works-dispatch/reports に残し（turn.keep_report）、そのパスを返す。前の会話が無いか、どの会話にも
    報告が無ければ None。"""
    talks = sorted(((at, os.path.join(chat.talk_dir(acc.config_dir, r["path"], ports.account_env), name), acc.config_dir)
                    for acc in cfg.accounts for at, name in chat.talks(acc.config_dir, r["path"], ports.account_env) or ()),
                   reverse=True)
    if not talks:
        return None
    try:
        place = ports.git.git_dir(r["path"])
        if not place:
            raise OSError("場所の git の置き場が読めない")
        for _, talk, config_dir in talks:
            kept = turn.keep_report(talk, os.path.join(place, "works-dispatch", "reports"),
                                    ports.catchup_command(config_dir) or ports.catchup_command(r["account"].get("config_dir")))
            if kept:
                return kept
        return None
    except (OSError, gitx.GitError) as e:
        notes.append(f"{_name(r)}: 前に開いた会話の報告を残せなかった（{e}）。新しい会話には渡さない")
        return None


def _at(items, path):
    """会話の並びのうち、その場所かその下を作業フォルダにする物。"""
    return [s for s in items if s.get("cwd") and filex.inside(s["cwd"], path)]


def _local_work(ports, path, branch, rec):
    """手元にしか無い作業が有るか。HEAD が前に送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物
    （手元で積んだ物でない）。"""
    return ports.stashed(path, branch) if rec["head"] and ports.head_sha(path) == rec["head"] else ports.unpushed(path)


def _trust_note(ports, account, source, path, accounts_):
    """元の clone の信頼の印を作業場に付ける。付けば None、付かなければ注記の文。"""
    try:
        trusted = ports.trust(account, source, path, accounts_)
    except OSError as e:
        trusted = f"書けない（{e}）"
    if trusted in ("inherited", "already"):
        return None
    return (f"どのアカウントも元の clone を信頼していないので、{chat.NAME} がフォルダの信頼の確認を出す" if trusted == "source_untrusted"
            else f"信頼の印を付けられない（{trusted}）。{chat.NAME} がフォルダの信頼の確認を出す")


def _candidates(repo, ports, found, cwds, changed):
    """閉じた PR の場所の片付けの候補（clean.candidates）。"""
    return clean.candidates(found, lambda b: ports.pr_for_branch(repo, b), cwds, ports.is_clean, ports.stashed, ports.head_sha,
                            source=repo.source, changed=changed, is_ancestor=ports.is_ancestor)


def _overview(accounts_, ports):
    """アカウントごとの選び方（自動か名指しだけか・名指しで同時に立てる数）とモデルの別名の読み替え先。アカウントが 1 つで、named_only も
    max_open も読み替え先も無ければ空。"""
    shown = accounts.overview(accounts_, ports.account_env)
    return shown if len(shown) > 1 or any(x["named_only"] or x["max_open"] != 1 or x["models"] for x in shown) else []


def _cost_note(est, limit_percent):
    if est is None:
        return ("1 件あたりの使用率をまだ測っていないので、選べるアカウントに 1 件ずつ順に配った"
                "（今回の /catchup の前後で測って覚え、次からはアカウントの残りに合わせて入れる）")
    parts = [f"{label} {round(est[w], 2)}%" for w, label in (("seven_day", "週"), ("five_hour", "5 時間")) if w in est]
    return (f"1 件あたりの使用率の見積もり（{est['runs']} 回の測りの中央値）: {'・'.join(parts)}。"
            f"各アカウントに、使用率が {limit_percent}% に届かない件数まで入れた")


def _branch_places(places):
    """worktree の並びから {ブランチ: 場所のパス}（linked worktree だけ）。"""
    return {p["branch"]: p["path"] for p in places if p.get("linked") and p.get("branch") and not p.get("prunable")}


def _department_worktrees(places, ports, source):
    """worktree の並びのうち、部署の作業場（属性 company.role を持つ linked worktree。元の clone は除く）の (場所, 部署の名前) の並び。
    ブランチに居ない作業場は、消えかけ（prunable。フォルダが無い）でない物だけ（前に開いていたブランチを reflog から読むため）。"""
    out = []
    for p in places:
        if (not p.get("linked") or os.path.realpath(p["path"]) == os.path.realpath(source)
                or not p.get("branch") and p.get("prunable")):
            continue
        attrs = ports.attrs(p["path"])
        if attrs.get("role"):
            out.append((p, attrs.get("name") or p.get("branch") or p["path"]))
    return out


def _department_past(rows, places, ports):
    """部署の作業場が前に開いていたブランチ（HEAD の reflog。gitx.visited_branches）→ (部署の名前, 部署の場所)。今どれかの worktree が
    開いているブランチは除く（部署が今開いている物はその部署の今のブランチの側、ほかの worktree の物はその場所の物）。2 つ以上の部署が
    開いたブランチは、最後に居た部署の物。部署は 1 本のタスクの中で PR を出すたびに同じ作業場でブランチを替えることがあり、今のブランチ
    だけで見分けると、前に出した PR を部署の物でない PR として開き、部署がそのブランチに戻れなくなった（git は 1 つのブランチを 2 つの
    worktree で開かせない。2026-11-02 に guided-resolver の部署「設計書の書き直し」の #2362・#2365。タスク 759276）。
    rows は _department_worktrees の値、places は worktree の並び。"""
    taken = {p.get("branch") for p in places}
    best = {}
    for p, name in rows:
        if p.get("prunable"):   # フォルダの無い作業場は reflog も読めない
            continue
        for b, at in ports.visited(p["path"]).items():
            if b not in taken and (b not in best or at > best[b][0]):
                best[b] = (at, name, p)
    return {b: (name, p) for b, (_, name, p) in best.items()}


def _talk_away_places(ports, places, listed):
    """部署の場所の並びのうち、herdr の窓は開いているのに会話が居ない（orders.talk_away）物の、ブランチ → (結果報告していないタスク番号
    〔wake.pending〕, そのタスクが回答待ち〔--wait〕か)（結果報告し終えていれば None）。listed は アカウントの名 → 会話の一覧。会話は --tree と同じに、作業フォルダが部署の場所の
    物のうち属性の id（company.session）の物、無ければ起きた時刻の新しい物で見る（/clear で属性の id が古くなっても見落とさない）。
    窓を読めなければ空（言葉を添えないだけで、ほかは今までどおり）。"""
    if not places:
        return {}
    try:
        panes = ports.term.panes()
    except term.Error:
        return {}
    out = {}
    for p in places:
        mine = [x for x in panes if p.get("workspace") and x.get("workspace_id") == p["workspace"]]
        attrs = ports.attrs(p["path"])
        here = sorted((s for items in listed.values() for s in items
                       if s.get("cwd") and os.path.realpath(s["cwd"]) == os.path.realpath(p["path"])),
                      key=lambda s: -(s.get("startedAt") or 0))
        talk = next((s for s in here if attrs.get("session") and s.get("sessionId") == attrs["session"]), None) or next(iter(here), None)
        if orders.talk_away({"panes": mine, "state": tree.session_state(talk)}, ports):
            held = wake.pending(attrs)
            # 回答待ち（--wait）のタスクは結果報告を促さない（--nudge も促さない。orders.nudge_away）
            out[p["branch"]] = (held, attrs.get("waiting") == held) if held else None
    return out


def _issue_item(repo, number, ports, notes):
    """--issue の 1 件を、prs の 1 件と同じ形（kind が issue）にする。ブランチは issue に結んだブランチ（2 本以上なら最初の 1 本）。
    結んだブランチが見えなければ、issue を閉じる開いた PR のブランチ（ブランチから PR を作ると、GitHub はブランチの結びつきを PR に置き換える）。
    どちらも無ければ head は None で、provision の前に GitHub にブランチを作って結ぶ。"""
    info = ports.issue_info(repo, number)
    if info.get("state") not in (None, "OPEN"):
        return {"number": number, "kind": "issue", "title": info["title"], "head": None, "url": info.get("url"), "closed": True}
    branches = ports.issue_branches(repo, number)
    head = branches[0] if branches else None
    if branches[1:]:
        notes.append(f"issue #{number}: 結んだブランチがほかにも有る（使ったのは {head}）: {', '.join(branches[1:])}")
    for n in ([] if head else info["prs"]):
        pr = ports.pr_info(repo, n)
        if pr.get("state") == "OPEN" and not pr.get("fork"):
            head = pr["head"]
            notes.append(f"issue #{number}: 結んだブランチは見えないので、issue を閉じる PR #{n} のブランチ {head} を使う")
            break
    return {"number": number, "kind": "issue", "title": info["title"], "head": head, "url": info.get("url")}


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
    ap.add_argument("--role", help=f"--task と一緒に: 部署の役（省けば会社の形の default_role、無ければ {DEFAULT_ROLE}）")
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
                    f"--move では、立っている部署の値を替えて起動し直す（{role.OWN_CLEAR} なら外して会社の形の値に戻す）")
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
                    "目標なしのタスク・完了の 5 つのセクションのページを出す（127.0.0.1 だけで待ち受け、ログが変われば開き直さずに描き直す。docs/board.md）")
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
    ap.add_argument("--single", action="store_true", help="--ask と一緒に: どの目標にも結ばない目標なしのタスクにする。--goal-link と一緒に: 結びを外す")
    ap.add_argument("--title", dest="goal_title", metavar="題", help="--goal-set と一緒に: 目標の題を替える")
    ap.add_argument("--detach", action="store_true", help="--board と一緒に: 裏で起動して終わる（記録は ~/.cache/works-dispatch/board.log）")
    ap.add_argument("--restart", action="store_true", help="--board と一緒に: 同じポートで動いている --board を止めてから起動し直す（版を上げた後など）")
    ap.add_argument("--settle", metavar="タスク番号[#番号]", nargs="*", help="持ち主が担当者の未解決の質問を閉じた印をログに残す（結果報告かタスク番号。"
                    "#番号でその結果報告の何番目の問いだけ。--text に訳。--board から消える）")
    ap.add_argument("--before", metavar="日付", help="--settle と一緒に: この日時（手元の時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）より前に"
                    "結果報告された持ち主の問いを全部閉じる（溜まった物の片づけ。--dry-run で数だけ見る）")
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
    return ap


def _goal(a, ports, which):
    """目標の口（goals.py）へ渡す。一緒に使えないオプションを先に止める。"""
    allowed = {"--goal": ("goal-source", "by-owner", "under", "text", "on", "order"),
               "--goal-set": ("title", "text", "under", "on", "order", "goal-status", "goal-source", "momentum", "momentum-note", "by-owner"),
               "--goal-update": ("text", "about", "by-owner"), "--goal-link": ("under", "single", "by-owner"), "--goals": ("all",),
               "--goal-import": ()}[which]
    flags = {"goal-source": a.goal_source, "goal-status": a.goal_status, "by-owner": a.by_owner, "under": a.under, "text": a.text, "on": a.on,
             "order": a.order, "momentum": a.momentum, "momentum-note": a.momentum_note, "about": a.about, "single": a.single,
             "title": a.goal_title, "state": a.state, "all": a.all, "after": a.after, "ask": a.ask, "board": a.board, "todo": a.todo,
             "remind": a.remind}
    extra = [f"--{k}" for k, v in flags.items() if v not in (None, False, []) and k not in allowed]
    if extra:
        print(f"止めた: {'・'.join(extra)} は {which} と一緒に使えない")
        return 2
    cwd = os.getcwd()
    return {"--goal": goals.add, "--goal-set": goals.change, "--goal-update": goals.note, "--goal-link": goals.link,
            "--goals": goals.show, "--goal-import": goals.migrate}[which](a, ports, cwd)


def main(argv=None, ports=None):
    argv, command = _split_queue_run(sys.argv[1:] if argv is None else list(argv))
    ap = _parser()
    a = ap.parse_args(argv)
    ports = ports or Ports()
    if a.handover is not None:
        flag = {x.dest: x.option_strings[0] for x in ap._actions if x.option_strings}
        with_ = [flag.get(k, k) for k, v in vars(a).items() if k not in ("handover", "dry_run", "config") and v != ap.get_default(k)]
        if with_:
            print(f"止めた: --handover は {'・'.join(with_)} と一緒に使えない（引き継ぎだけを打ち、完了してからほかのコマンドを打つ）")
            return 2
    if a.queue_run:
        return _queue_run(a, argv, command, ports)
    if a.model is not None or a.effort is not None:
        # 部署だけのモデルと effort（role.OWN_MODEL）。部署を立てる口（--task・--ask）と、立っている部署の値を替える --move だけが受ける
        if (a.task is None and a.ask is None and a.move is None or a.take is not None or a.start is not None or a.due
                or a.call is not None or a.after_task is not None):
            print("止めた: --model・--effort は --task か --ask（部署を新しく立てるとき）か --move と一緒にだけ使う")
            return 2
        if a.move is not None and (a.if_limited or a.if_changed):
            print("止めた: --model・--effort は --if-limited・--if-changed と一緒に使わない（--move <部署> --model … で値を替える）")
            return 2
        why = role.own_problem(a.model, a.effort, clear=a.move is not None)
        if why:
            print(f"止めた: {why}")
            return 2
    if (a.since or a.until) and not a.rent_effect:
        print("止めた: --since と --until は --rent-effect と一緒にだけ使う")
        return 2
    if a.rent_effect:
        return rentfx.main(a.since, a.until, a.json)
    if a.init:
        return _init(a, ports)
    if a.input is not None and a.call is None:
        print("止めた: --input は --call と一緒にだけ使う")
        return 2
    if a.md:
        print("止めた: --md はもう無い。--board はログだけを読む。md のカードは --goal-import <md> でログへ移す（docs/board.md）")
        return 2
    goal_cmds = [n for n, v in (("--goal", a.goal), ("--goal-set", a.goal_set), ("--goal-update", a.goal_update),
                                ("--goal-link", a.goal_link), ("--goals", a.goals), ("--goal-import", a.goal_import)) if v is not None and v is not False]
    if len(goal_cmds) > 1:
        print(f"止めた: {'・'.join(goal_cmds)} は一緒に使えない（1 つずつ打つ）")
        return 2
    if goal_cmds:
        return _goal(a, ports, goal_cmds[0])
    if (a.under is not None or a.single) and a.ask is None:
        print("止めた: --under・--single は --ask と、目標のコマンド（--goal・--goal-set・--goal-link）と一緒にだけ使う")
        return 2
    goal_only = [f for f, v in (("--goal-source", a.goal_source), ("--goal-status", a.goal_status), ("--by-owner", a.by_owner),
                                ("--order", a.order), ("--momentum", a.momentum), ("--momentum-note", a.momentum_note), ("--about", a.about),
                                ("--title", a.goal_title)) if v is not None and v is not False]
    if goal_only:
        print(f"止めた: {'・'.join(goal_only)} は目標のコマンド（--goal・--goal-set・--goal-update・--goal-link）と一緒にだけ使う")
        return 2
    if (a.on is not None or a.after) and a.remind is None:
        print("止めた: --on と --after は --remind・--goal・--goal-set と一緒にだけ使う")
        return 2
    if a.remind is not None:
        return reminds.put(a, ports, os.getcwd())
    if a.remind_done is not None:
        return reminds.close(a, ports, os.getcwd())
    if a.call is not None:
        return calls.call(a, ports, os.getcwd(), _task)
    if a.after_task is not None:
        return calls.after_task(a, ports, _task)
    if a.start is not None or a.due:
        if a.start is not None and a.due:
            print("止めた: --start と --due は一緒に使えない（--start は 1 つを今、--due は周期の来た物を全部）")
            return 2
        return starts.start_now(a, ports, os.getcwd(), _task) if a.start is not None else starts.due_all(a, ports, _task, fold=lambda root: _fold_company(a, ports, root))
    if a.move is not None:
        return move.move(a, ports, os.getcwd(), _task)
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
    if (a.all or a.html or a.state or a.to) and a.todo is None:
        print("止めた: --all・--html・--state・--to は --todo と一緒にだけ使う")
        return 2
    if a.todo is not None:
        return todo.todo(a, ports, os.getcwd())
    if (a.port is not None or a.detach or a.restart) and not a.board:
        print("止めた: --port・--detach・--restart は --board と一緒にだけ使う")
        return 2
    if a.before is not None and a.settle is None:
        print("止めた: --before は --settle と一緒にだけ使う")
        return 2
    if a.board:
        return board.serve(a, ports, os.getcwd())
    if a.settle is not None:
        return board.settle(a, ports, os.getcwd())
    if a.take is not None:
        return orders.take(a, ports, os.getcwd(), _task)
    if a.withdraw is not None:
        return orders.withdraw(a, ports, os.getcwd())
    if a.first is not None:
        return orders.first(a, ports, os.getcwd())
    if a.nudge is not None:
        return orders.nudge(a, ports, os.getcwd())
    if a.note is not None:
        return orders.note(a, ports, os.getcwd())
    if a.say is not None:
        return orders.say(a, ports, os.getcwd())
    if a.ask is not None:
        cwd = os.getcwd()
        if a.under is not None and a.single:
            print("止めた: --under（目標に結ぶ）と --single（目標なしのタスク）は一緒に使わない")
            return 2
        rule, why = goals.for_ask(a, ports, cwd)   # 結び忘れの規則（判じるのは orders._ask。cause を決めた後）
        if why:
            print(why)
            return 2
        rc = orders.ask(a, ports, cwd, _task, goal=rule)
        if rc == 0 and not a.dry_run:
            starts.due_later(a, ports, cwd, "タスク")
        return rc
    # 場所に結び付く口は、打った会話の部署の場所で読む（会話がシェルでほかの部署の場所へ移って打っても。orders.own_place）
    if a.deliver is not None or a.wait is not None or a.rest or a.compact is not None or a.done:
        cwd, moved = orders.own_place(ports, os.getcwd())
        if moved:
            print(moved)
    if a.deliver is not None:
        rc = delivers.deliver_summary(a, ports, cwd)
        if rc == 0 and not a.dry_run:
            starts.due_later(a, ports, cwd, "結果報告")
        return rc
    if a.wait is not None:
        return orders.wait_for_input(a, ports, cwd)
    if a.rest:
        return orders.rest_here(a, ports, cwd)
    if a.compact is not None:
        return compacts.compact_here(a, ports, cwd)
    if a.done:
        return orders.finish_here(a, ports, cwd)
    if a.retire is not None:
        return retire.retire(a, ports, os.getcwd(), _department_rows, DEPT_REASONS, _task)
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
        return _company(a, ports)

    if a.local and not a.init_company:
        print("止めた: --local は --init-company と一緒にだけ使う")
        return 2
    if a.init_company:
        return _init_company(a, ports, ports.cwd())
    # 部署の回（--task・--land）は、[[repos]] が無くても、代表の clone の場所から会社を決める（_department_repo）
    # --check は、[[repos]] が無ければ部署の回の前提だけを確かめる（_check）
    # --clean も部署の回と同じに決める（設定が無くても、--repo のパスか今いる場所の代表の clone の部署を片付ける）
    department = a.task is not None or a.land is not None or a.land_order is not None or a.clean
    try:
        cfg = config.load(a.config, os.environ, missing_ok=department or a.check)
        clone = _clone_of(cfg, a.repo, ports) if a.check and cfg.repos else None
        repo = (_department_repo(cfg, a.repo, ports, ports.cwd()) if department else
                None if a.check and (not cfg.repos or clone) else config.pick_repo(cfg, a.repo))
    except config.ConfigError as e:
        print(f"止めた: {e}")
        return 2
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
    if a.land_order is not None:
        if a.land is not None or a.task is not None or a.pr or a.issue is not None or a.clean or a.check:
            print("止めた: --land-order はほかの入口（--land・--task・--pr・--issue・--clean・--check）と一緒に使えない")
            return 2
        return landorder.main(repo, a.land_order, ports, a.config)
    if a.land is not None:
        if a.task is not None or a.pr or a.issue is not None or a.clean or a.check or a.no_second:
            print("止めた: --land はほかの入口（--task・--pr・--issue・--clean・--check・--no-second）と一緒に使えない")
            return 2
        return landing.main(cfg, repo, a.land, ports, _department_rows, DEPT_REASONS, a.config, dry_run=a.dry_run,
                            keep_removal=a.keep_removal,
                            after=lambda rules, source, attrs, members=(): calls.fire(rules, source, ports, a, _task, attrs, members))
    if a.task is not None:
        if a.pr or a.issue is not None or a.clean or a.check or a.no_second:
            print("止めた: --task は --pr・--issue・--clean・--check・--no-second と一緒に使えない（1 回に 1 つの入口）")
            return 2
        if not (a.task.strip() and a.branch and a.brief):
            print("止めた: --task には、名前と --branch <ブランチ> と --brief <タスクのファイル> が要る")
            return 2
        return _task(cfg, repo, a, ports)
    if a.clean:
        return _clean(cfg, repo, a.apply, ports)
    if a.check:
        if clone and clone not in cfg.repos:
            # 設定の [[repos]] に無い代表の clone のパス。部署の回は [[repos]] 無しで立つので、その clone の部署の前提を確かめる
            # （2026-10-19 に works-factory の会社で「設定の repos に無い」で止まり、要らない [[repos]] を手で書いた）
            return _check(cfg._replace(repos=(clone,)), ports, task=True,
                          lead=f"{clone.source} は設定の [[repos]] に無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                               "（部署の回は [[repos]] が無くても立つ。PR を開く回も使うなら [[repos]] に足す）")
        return _check(cfg, ports)
    return _listing(a, cfg, repo, ports)


def _listing(a, cfg, repo, ports):
    """PR と issue を開く回（--tree・--check・--land・--task などの早く返す回の後）。一覧で回すときは、送り直しと片付けもする。"""
    problems, notes = ports.preflight(cfg)
    notes = list(cfg.notes) + notes
    if problems:
        print("止めた（始める前の確かめで足りない物）:")
        print("\n".join(f"- {p}" for p in problems))
        return 2

    listing = a.issue is None and not a.pr   # 一覧で回す（送り直しと片付けもする）
    limited = set()   # 走査の上限に当たった PR（whose-turn の limited。一覧で回すときだけ読む）
    owed_depts = []   # 返していない人のスレッドが残る部署の PR と部署の名前（一覧で回すときだけ）
    try:
        if a.issue is not None:
            my_prs = [_issue_item(repo, a.issue, ports, notes)]
        elif a.pr:
            my_prs = [ports.pr_info(repo, n) for n in a.pr]
        else:
            my_prs, limited = ports.fetch_prs(repo)
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
        found = ports.places(repo)
    except (prs.PrsError, chat.Error, ghx.GhError, term.Error) as e:
        print(f"止めた: {e}")
        return 1
    if my_prs and my_prs[0].get("closed"):
        # 閉じた issue にはブランチを作らない（作る前に止める）
        print("\n".join(report.lines([_held_row(my_prs[0], "issue_closed", {}, kind="issue")], {}, notes)))
        return 0
    if listing:
        # 部署の作業場（--task が立てた worktree。属性 company.role を持つ）は部署の会話の物なので、一覧の回の送り直し・自分の番でない会話を
        # 閉じる・閉じた PR の片付けのどれにも使わない（2026-10-29 に guided-resolver で、部署の出した PR が自分の番の一覧に入り、送り直しの
        # /exit が部署の会話の窓を attach から外した）。部署は --clean・--retire が畳む。自分の番でなくなった部署の PR は、会話を残して
        # 窓だけを閉じる（_step_back_departments）
        rows = _department_worktrees(found, ports, repo.source)
        depts = {x["branch"]: name for x, name in rows if x.get("branch")}   # 部署が今開いているブランチ → 部署の名前
        dept_places = [p for p in found if p.get("branch") in depts]
        dept_turn = {p["number"] for p in my_prs if p["head"] in depts}   # 自分の番に居る部署の PR（その窓は閉じない）
        heads = {p["head"] for p in my_prs}
        # 部署が前に開いていたブランチの PR も部署の物（_department_past）。その部署の場所を、そのブランチの名前で並べる（窓に会話が居るかと
        # 部署の属性を読む口が、ブランチから場所を引く）
        past = {b: v for b, v in _department_past(rows, found, ports).items() if b in heads}
        past_places = [{**x, "branch": b} for b, (_, x) in past.items()]
        away = _talk_away_places(ports, [x for x in dept_places if x["branch"] in heads] + past_places, listed)
        for p in [p for p in my_prs if p["head"] in depts or p["head"] in past]:
            name = depts[p["head"]] if p["head"] in depts else past[p["head"]][0]
            held, waits = away.get(p["head"]) or (None, False)
            gone = ("" if p["head"] not in away else
                    f"。部署の窓に会話が居ない。タスク番号 {held} は回答待ちなので、順番待ちが在るときだけ --nudge '{name}' で戻す" if waits else
                    f"。部署の窓に会話が居ない。タスク番号 {held} を結果報告していないので、--nudge '{name}' で戻して結果報告を促す" if held else
                    "。部署の窓に会話は居ないが、受けたタスクは結果報告済みなので attach で戻さなくてよい（次の --ask が戻してから頼む）")
            if p.get("owed_threads"):
                # 返していない人のスレッドが残る部署の PR は、送った控えを読んだ後で部署に頼む（_ask_departments）。窓に会話が居なければ
                # その案内も同じ行に添える（重ねて頼まない行だけでは、落ちた部署が見えない）
                owed_depts.append((p, name, gone))
                continue
            whose = "の作業場のブランチ" if p["head"] in depts else "が前に作業場で開いていたブランチ"
            notes.append(f"#{p['number']}: 部署「{name}」{whose}なので開かない（レビューの返しは --ask '{name}' --text <タスク> で部署へ回す{gone}）")
        my_prs = [p for p in my_prs if p["head"] not in depts and p["head"] not in past]
        found = [p for p in found if p.get("branch") not in depts]
    places = _branch_places(found)
    turn_numbers = {p["number"] for p in my_prs}   # 自分の番の PR（片付けで、自分の番でない PR の会話を見分ける）
    sess = sessions.collect(listed, ports.branch, ports.origin)
    # 自分が作者でレビュアーの付いていない PR は、開くが /catchup だけ送る（2 ターン目の文はレビューの進め方なので送らない）
    held, acts, catchup_only = [], {}, set()
    for p in my_prs:
        if p.get("role") == "implementer" and p.get("kind", "pr") == "pr":
            try:
                acts[p["number"]] = ports.activity(repo, p["number"])
            except ghx.GhError as e:
                notes.append(f"#{p['number']}: {e}（レビュアーの有無が分からないので 2 ターン目まで送る）")
            if p["number"] in acts and fresh.own_unreviewed(p, acts[p["number"]]):
                catchup_only.add(p["number"])
    # ブランチの場所の中で会話が開いている PR: 自分以外の動きが前に送った時より後に有れば、会話とペインを畳んで新しく立て直す
    try:
        sent, sent_ok = ports.load_sent(cfg.limits_dir), True
    except ValueError as e:
        sent, sent_ok = {}, False
        notes.append(f"{e}。前に送った時刻が無いものとして読み、控えは書き直さない（直すか消すと、次の回から使う）")
    refresh, verdicts = {}, {}
    quiet, in_dept = set(), set()
    direct = {}   # --then で、開いている手すきの会話に立て直さずに打つ PR → (ペイン, sessions の行)
    keys = sessions.open_keys(sess)
    named = bool(a.pr)   # --pr で名指した PR は、会話が開いていても手すきで手元の作業が無ければ立て直して /catchup を打つ（タスク 2d6839）
    for p in (my_prs if a.issue is None else []):
        path = places.get(p["head"])
        inside = _at(sess, path) if path else []
        if named and path and ports.attrs(path).get("role"):
            # 部署の作業場（一覧の回は前で外す）。会話が居ても居なくても、部署の場所で PR の会話を立てず、部署の会話も終えない
            # （部署は --clean・--retire が畳む）
            in_dept.add(p["number"])
            continue
        if not inside:
            # 会話が開いていない PR: 前に送った後に動きが無ければ、開き直さない（回答待ちの PR を、持ち主が会話を閉じただけで
            # もう一度レビューしない。持ち主 2026-10-15）。--pr で名指したときは開く
            if named:
                continue
            sent_rec = sent.get(_key(repo, p["number"]))
            if sent_rec is None or (repo.repo, p["head"]) in keys:
                continue
            if p.get("owed_threads"):
                # 返していない人のスレッドが残る PR は、相手が動いていなくても開く（持ち主 2026-11-02。返さずに閉じると次の回でまた開く）
                notes.append(f"#{p['number']}: 返していない人のスレッドが {p['owed_threads']} 本あるので、前に送った後に相手の動きが無くても開く")
                continue
            try:
                act = acts.get(p["number"]) or ports.activity(repo, p["number"])
            except ghx.GhError as e:
                notes.append(f"#{p['number']}: {e}（前に送った後の動きが分からないので開く）")
                continue
            if fresh.quiet_since_sent(_sent_record(sent_rec), act):
                quiet.add(p["number"])
            continue
        if a.open_only:
            # 開くだけの回は、開いている会話を終えて立て直さない（下の割り振りが already_open にする）
            notes.append(f"#{p['number']}: 会話がもう開いているので、--open-only は会話に触らずに残した")
            continue
        if len(inside) > 1:
            verdicts[p["number"]] = "many_open"   # どの会話を終えてよいか決められないので、どれにも触らない
            continue
        if a.then:
            # --then は、開いている会話を立て直さずにその会話へ打つ（前のレビューの報告が会話に残る。タスク 96bf89）。手元の作業が有っても
            # 会話を終えないので止めない。手すきかと入力フィールドの打ちかけの字は、1 本ずつ打つ直前にも見る（turn.in_order）
            if inside[0].get("status") != "idle":
                verdicts[p["number"]] = "busy"
                continue
            try:
                pane = _pane_at(ports.term, path)
                why = f"その場所に {term.NAME} の会話のペインが無い（{term.NAME} の外の会話には打たない）"
            except term.Error as e:
                pane, why = None, f"{term.NAME} のペインを読めない（{e}）"
            if not pane:
                verdicts[p["number"]] = "send_failed"
                notes.append(f"#{p['number']}: --then のコマンドを打たなかった（{why}）")
                continue
            direct[p["number"]] = (pane, inside[0])
            continue
        rec = _sent_record(sent.get(_key(repo, p["number"])))
        if rec["open_only"] and not named:
            # --open-only で開いた会話（持ち主が手で打つ前提）。印が残る間は、相手の新しい返事が有っても /catchup を送り直さない
            # （相手の動きは読まない。読めなくても送らないことは同じ）
            verdicts[p["number"]] = OPEN_ONLY
            continue
        try:
            # 名指しの PR は相手の動きを見ずに決める（fresh.decide の named）ので読まない
            act = {} if named else acts.get(p["number"]) or ports.activity(repo, p["number"])
        except ghx.GhError as e:
            notes.append(f"#{p['number']}: {e}（送り直さない）")
            verdicts[p["number"]] = "unread_news"
            continue
        local = _local_work(ports, path, p["head"], rec)
        v = fresh.decide(inside[0], act, rec["at"], ports.is_clean(path), local, sent_head=rec["head"], named=named)
        if v == "refresh":
            refresh[p["number"]] = inside[0]
        else:
            verdicts[p["number"]] = v
    held += [_held_row(p, "no_news", places) for p in my_prs if p["number"] in quiet]
    held += [_held_row(p, "department", places) for p in my_prs if p["number"] in in_dept]
    notes += _ask_departments(a, cfg, repo, ports, owed_depts, dept_places + past_places if listing else [], sent, sent_ok)
    my_prs = [p for p in my_prs if p["number"] not in quiet | in_dept]
    staying = [x for x in sess if not any(x is r for r in refresh.values())]
    metered = [x.name for x in cfg.accounts if x.limits]
    if not a.dry_run:
        ports.refresh_limits(cfg, metered)
    before = ports.read_limits(cfg.limits_dir, metered)
    ranked = accounts.rank(cfg.accounts, before, cfg.limit_percent, ports.now(), accounts.count_running(listed),
                           margin_minutes=cfg.hours_margin_minutes, early_percent=cfg.early_percent,
                           early_reset_hours=cfg.early_reset_hours)
    try:
        est = cost.estimate(ports.load_cost(cfg.limits_dir))
    except cost.CostError as e:
        est = None
        notes.append(f"{e}（まだ測っていないものとして割り振る）")
    the_plan = assign.plan(repo, my_prs, sessions.open_keys(staying), {s["cwd"] for s in staying if s["cwd"]}, ranked,
                           cfg.limit_percent, est, places)
    if any(r["outcome"] in ("assigned", "no_account") for r in the_plan):
        notes.append(_cost_note(est, cfg.limit_percent))

    results = dict(verdicts)
    assigned = [r for r in the_plan if r["outcome"] == "assigned" and r["number"] not in direct]
    # fork の PR（head が別のリポジトリ）は作業場を作らない。whose-turn の一覧は fork かを持たないので、開く PR だけ問う
    for r in assigned:
        if r["kind"] == "pr":
            r["sent_head"] = _sent_record(sent.get(_key(repo, r["number"])))["head"]
        if r["kind"] == "pr" and not a.pr:
            try:
                r["fork"] = bool(ports.pr_info(repo, r["number"]).get("fork"))
            except ghx.GhError as e:
                notes.append(f"#{r['number']}: fork の PR かを読めない（{e}）")
    if a.open_only and assigned:
        notes.append("--open-only なので、開いた会話に /catchup も 2 ターン目の文も送らない（会話で手で打つ）")
    if a.dry_run:
        results.update({n: THEN_IN for n in direct})
        for r in assigned:
            results[r["number"]] = "refresh" if r["number"] in refresh else provision.would(r, found)
            if r["kind"] == "issue" and not r["head"]:
                notes.append(f"issue #{r['number']}: 結んだブランチが無いので、既定のブランチからブランチを作って issue に結ぶ（gh issue develop）")
    else:
        ready = []
        try:
            gh_user = place_gh_user(repo, a.config, ports.git) if assigned else None
        except (gitx.GitError, OSError) as e:
            gh_user = None   # 会話の gh のアカウントを書けないだけで、PR を開くのは止めない
            notes.append(f"会社の形を読めないので、作業場に gh のアカウントを書かない（{e}）")
        for r in assigned:
            if r["number"] in refresh:
                # 古い会話を終え、その場所の作業場を畳む（checkout は残し、下の provision が同じ場所を開き直す）
                closed, why = _end_conversation(ports, r["path"])
                if closed != "closed":
                    results[r["number"]] = "close_failed"
                    notes.append(f"#{r['number']}: 送り直す前に古い会話を終えられなかった（{why}）")
                    continue
                rel = clean.release(repo.source, r["path"], ports.term)
                if rel["status"] == "close_failed":
                    results[r["number"]] = "close_failed"
                    notes.append(f"#{r['number']}: 古い作業場を閉じられなかった（{rel['detail']}）")
                    continue
            if r["kind"] == "issue" and not r["head"]:
                try:
                    linked = provision.link_branch(repo, r["number"], ports.default_branch(repo), ports.gh, ports.gh_env(repo))
                except (ghx.GhError, gitx.GitError) as e:
                    linked, why = [], str(e)
                else:
                    why = "結んだ後の読み戻しで、issue に結んだブランチが見えない"
                if not linked:
                    results[r["number"]] = "provision_failed"
                    notes.append(f"issue #{r['number']}: ブランチを結べなかった（{why}）")
                    continue
                r["head"] = linked[0]
            prov = provision.prepare(r, repo, ports.term, ports.git)
            name = _name(r)
            if prov["detail"]:
                notes.append(f"{name}: {prov['detail']}")
            if prov["status"] != "ready":
                results[r["number"]] = prov["status"]
                continue
            r["path"] = prov["path"]
            if prov["created"]:
                # 作ったばかりの PR の作業場に本社から写った属性を消す（残ると、そこで起動した PR の会話が窓口の役の本文を受ける）。本社が
                # worktree の id を書いた属性なら、読む側は写しを空と読むので、写しを丸ごと消す（drop_copies）。id の無い前の版の属性は、本社と同じ値の物を消す
                try:
                    gone = provision.copied(ports.attrs(repo.source), ports.attrs(prov["path"]))
                    if gone:
                        provision.mark(prov["path"], repo.source, gone, ports.git)
                    else:
                        provision.drop_copies(prov["path"], ports.git)
                except (gitx.GitError, OSError) as e:
                    notes.append(f"{name}: 本社から写った属性を消せなかった（{e}）。この作業場の会話が本社の役の本文を受ける")
            try:
                # dispatch が開いた役の無い会話の作業場の印。その会話のターンの終わりに、--say の知らせだけを受ける待ち受けが張られる（wake_hook.plain_plan）
                if not ports.attrs(prov["path"]).get(wake.OPENED):
                    provision.mark(prov["path"], repo.source, {wake.OPENED: r["kind"]}, ports.git)
            except (gitx.GitError, OSError) as e:
                notes.append(f"{name}: 作業場に開いた印を書けなかった（{e}）。この会話には --say の知らせが届かない")
            try:
                # 会話の gh のアカウント（role_hook.put_env が GH_TOKEN に入れる）。書かないと、会話の gh がその人の今のアカウントで動き、
                # 読めないリポジトリで /catchup が止まる（2026-11-05、guided-resolver の PR の作業場 9 つ。タスク 4a8deb）
                if gh_user and ports.attrs(prov["path"]).get("gh-user") != gh_user:
                    provision.mark(prov["path"], repo.source, {"gh-user": gh_user}, ports.git)
            except (gitx.GitError, OSError) as e:
                notes.append(f"{name}: 作業場に gh のアカウント {gh_user} を書けなかった（{e}）。この会話の gh はその人の今のアカウントで動く")
            untrusted = _trust_note(ports, r["account"], repo.source, prov["path"], cfg.accounts)
            if untrusted:
                notes.append(f"{name}: {untrusted}")
            if (r["kind"] == "pr" and not prov["created"] and not (a.no_second or a.open_only or a.then)
                    and r["number"] not in catchup_only):
                r["earlier"] = _earlier_report(cfg, ports, r, notes)   # 新しい会話を起動する前に（起動すると、それがいちばん新しい記録になる）
            got = launch.start(r, prov["pane"], ports.term)
            if got["status"] == "ready":
                ready.append((r, prov["pane"]))
            else:
                results[r["number"]] = got["status"]
                notes.append(f"{name}: {got['detail']}")
        if a.open_only:
            # 開くだけ。PR は控えに開いた印を書き、印が残る間は一覧の回が会話を送り直さない（at と head は開いた時の物。会話を閉じた後は、
            # 開いた後に相手の動きが有れば一覧の回が新しい会話を開いて /catchup を送り、控えをふつうの物に書き換える）
            for r, _ in ready:
                results[r["number"]] = "opened"
                if r["kind"] == "pr":
                    sent[_key(repo, r["number"])] = {"at": ports.now(), "head": ports.head_sha(r["path"]), "via": OPEN_ONLY}
            if ready and sent_ok:
                ports.save_sent(cfg.limits_dir, sent)
            elif any(r["kind"] == "pr" for r, _ in ready):
                notes.append("控えを読めなかったので、--open-only で開いた印を書いていない。会話を開いたままにすると、相手の新しい返事が"
                             "付いた後の一覧の回が、その会話に /catchup を送り直す")
            ready = []
        # issue から始めたものは 1 ターン目の /catchup まで（2 ターン目の文は PR のレビューの文なので送らない）
        second = {r["number"]: None if (a.no_second or r["kind"] == "issue" or r["number"] in catchup_only)
                  else repo.second_prompt for r, _ in ready}
        notes.extend(f"#{r['number']}: 自分が作者でレビュアーの付いていない PR なので、/catchup だけ送った"
                     for r, _ in ready if r["number"] in catchup_only and not (a.no_second or a.then))
        if a.then:
            # 開いた会話には /catchup の後に --then のコマンドを、開いていた会話には --then のコマンドだけを、1 本ずつ順に打つ
            # （2 ターン目の文は送らない）。ready から外し、下の 2 ターン目までの道に乗せない
            told, caught = _type_then(cfg, repo, ports, a.then, ready, direct, results, sent)
            notes += told
            if sent_ok:
                ports.save_sent(cfg.limits_dir, sent)
            opened = ports.open_pages(repo, caught) if caught else None
            if opened:
                notes.append(opened)
            ready = []
        # 送った時刻は 1 ターン目を送る直前（その後の動きを「新しい返事」と見る）、head はその時の場所の head（force-push の見分け）
        # 自分の番でなくなった PR の会話を閉じる（_step_back）のは、一覧の回で送った物だけなので、その印を付けておく
        stamp = {r["number"]: {"at": ports.now(), "head": ports.head_sha(r["path"]), **({"via": "listing"} if listing else {})}
                 for r, _ in ready}
        if ready:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(ready)) as pool:
                futures = {r["number"]: pool.submit(turn.catchup_then_second, r["number"], pane, second[r["number"]], ports.term,
                                                    catchup=ports.catchup_command(r["account"].get("config_dir")),
                                                    state=(lambda r=r: ports.state(r["account"].get("config_dir"), r["path"])),
                                                    earlier=r.get("earlier"))
                           for r, pane in ready}
                results.update({n: f.result() for n, f in futures.items()})
            for r, _ in ready:
                if results.get(r["number"]) == "sent" and r["kind"] == "pr":
                    sent[_key(repo, r["number"])] = stamp[r["number"]]
                    if r["number"] in refresh:
                        results[r["number"]] = "refreshed"
            if sent_ok:
                ports.save_sent(cfg.limits_dir, sent)
        if ready:
            # 1 件あたりの使用率は、/catchup の終わりまで待った件だけで測る（待たずに送った件は、測る時にまだ使っていない）
            counts = collections.Counter(r["account"]["name"] for r, _ in ready if second[r["number"]] is not None)
            measured = [n for n in counts if n in metered]
            if measured:
                ports.refresh_limits(cfg, measured)
                try:
                    ports.save_cost(cfg.limits_dir, cost.samples(before, ports.read_limits(cfg.limits_dir, measured), counts))
                except cost.CostError as e:
                    notes.append(f"{e}（この回の測った値は書かなかった）")
            # 起動した会話には /catchup のページを開かせていない（launch の ATTENTION_CATCHUP_OPEN=0）。送り終えた件だけ、ここで 1 回扱う（旗が 1 なら開き、既定は path を報告に出す）
            opened = ports.open_pages(repo, [r["number"] for r, _ in ready
                                             if r["kind"] == "pr" and results.get(r["number"]) in ("sent", "refreshed")])
            if opened:
                notes.append(opened)

    if listing:
        notes += _tidy(cfg, repo, ports, a.dry_run, found, turn_numbers, sent, limited)
        # 前に開いていたブランチの PR が自分の番に居る部署は、今のブランチの PR が自分の番から外れても窓を閉じない
        waiting = {x["path"] for x in past_places}
        notes += _step_back_departments(cfg, repo, ports, a.dry_run, [x for x in dept_places if x["path"] not in waiting],
                                        depts, dept_turn, limited)
        notes += _fold_departments(a, cfg, repo, ports, dept_places, depts)
    print("\n".join(report.lines(the_plan + held, results, notes)))
    return 0


def _type_then(cfg, repo, ports, then, ready, direct, results, sent):
    """--then のコマンドを、PR ごとに 1 本ずつ前のターンの終わりを待って順に打つ（turn.in_order。PR どうしは並べて走らせる）。
    ready は起動したばかりの会話（/catchup <番号> を頭に足して打つ）、direct は開いていた手すきの会話（PR の番号 → (ペイン, sessions の行)。
    --then のコマンドだけを打つ）。結末の語を results に、/catchup の終わった開いたばかりの PR の送った印を sent に書き、何本目まで
    打ったかを PR ごとに控え（wiring.THEN_FILE）に書く。(報告の頭に足す行, /catchup の終わった PR の番号) を返す。"""
    dirs = {x.name: x.config_dir for x in cfg.accounts}
    jobs = {}   # PR の番号 → (ペイン, 打つコマンドの並び, その会話の場所, アカウントの設定の置き場, 開いたばかりか)
    for r, pane in ready:
        jobs[r["number"]] = (pane, [f"{ports.catchup_command(r['account'].get('config_dir'))} {r['number']}", *then], r["path"],
                             r["account"].get("config_dir"), True)
    for n, (pane, s) in direct.items():
        jobs[n] = (pane, list(then), s["cwd"], dirs.get(s["account"]), False)
    if not jobs:
        return [], []
    stamp = {r["number"]: {"at": ports.now(), "head": ports.head_sha(r["path"])} for r, _ in ready}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {n: pool.submit(turn.in_order, pane, cmds, ports.term,
                                  state=(lambda d=d, at=at: ports.state(d, at)))
                   for n, (pane, cmds, at, d, _) in jobs.items()}
        got = {n: f.result() for n, f in futures.items()}
    notes, caught = [], []
    for n, (word, typed) in sorted(got.items()):
        _, cmds, _, _, new = jobs[n]
        results[n] = word
        if new and (typed >= 2 or typed == 1 and word in ("busy", turn.TYPING)):
            # /catchup のターンは終わった（2 本目を打てた・打つ前に止めた）。ふつうの --pr と同じ控えを書く
            sent[_key(repo, n)] = stamp[n]
            caught.append(n)
        rest = cmds[typed:]
        notes.append(f"#{n}: " + ("開いた会話に /catchup と --then の計 " if new else "開いていた会話に --then の ") + f"{len(cmds)} 本のうち {typed} 本を打った"
                     + (f"（打っていない: {', '.join(rest)}。訳は {word}）" if rest else ""))
        try:
            ports.save_then(cfg.limits_dir, _key(repo, n), {"at": ports.now(), "commands": cmds, "typed": typed, "outcome": word,
                                                             "conversation": "opened" if new else "open"})
        except OSError as e:
            notes.append(f"#{n}: --then の控え {wiring.THEN_FILE} を書けなかった（{e}）。打った本数は上の行だけに残る")
    return notes, caught


def _queue_run(a, argv, command, ports):
    """--queue-run。会社は部署の回と同じに、--repo か打った場所の代表の clone から決める（_department_repo）。"""
    others = _queue_run_others(argv)
    if others:
        print(f"止めた: --queue-run と一緒に使えるのは --repo と --config だけ（{' '.join(others)} は外す）", file=sys.stderr)
        return 2
    try:
        repo = _department_repo(config.load(a.config, os.environ, missing_ok=True), a.repo, ports, ports.cwd())
    except config.ConfigError as e:
        print(f"止めた: メインブランチへ入れる列に入れない: {e}。コマンドは走らせていない", file=sys.stderr)
        return queuerun.QUEUE_FAILED
    return queuerun.main(repo, command, ports, a.config)


def place_gh_user(repo, config_path, g):
    """その repo の作業場（部署・PR の作業場・本社）に書く gh のアカウント（属性 company.gh-user）。--task と同じ決め方
    （role.gh_user: dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user）。無ければ None。"""
    info = tree.read_info(repo.source, os.path.dirname(config.path_of(config_path, os.environ)), g)
    return role.gh_user(repo.gh_user, role.load(info["path"], info["text"]))[0]


def _department_repo(cfg, name, ports, cwd):
    """部署の回（--task・--land）の repo。--repo が設定の [[repos]] の名前か source ならそれ。--repo がフォルダなら、その場所の
    git の共通の .git から代表の clone を決める（config.repo_at。[[repos]] に無ければ最小の repo）。--repo が無ければ今いる場所から
    同じに決め、今いる場所が git でなければ設定の最初の repo。決められなければ config.ConfigError。"""
    if name is not None:
        try:
            return config.pick_repo(cfg, name)
        except config.ConfigError:
            pass
        place = os.path.expanduser(name)
        if not os.path.isdir(place):
            raise config.ConfigError(f"--repo の {name} が、設定の [[repos]] の名前でも、在るフォルダでもない"
                                     "（代表の clone のパスを渡すか、その clone の中から打つ）")
    else:
        place = cwd
    root = ports.common_of(place)
    if root:
        return config.repo_at(cfg, root, ports.origin)
    if name is None and cfg.repos:
        return cfg.repos[0]
    raise config.ConfigError(f"{place} が git のリポジトリでないので、会社（代表の clone）を決められない"
                             "（--repo に代表の clone のパスを渡すか、その clone の中から打つ）")


def _name(row):
    return f"{'issue ' if row.get('kind') == 'issue' else ''}#{row['number']}"


def _held_row(p, outcome, places, kind="pr"):
    return {"number": p["number"], "kind": kind, "title": p["title"], "head": p["head"], "url": p.get("url"), "fork": False,
            "outcome": outcome, "account": None, "path": places.get(p["head"])}


def _where(r):
    return f"#{r['number']} {r['branch']}" if r["number"] is not None else f"- {r['branch'] or '（ブランチ無し）'}"


def _changed(repo):
    return lambda path: clean.changed_copies(path, config.copy_root(repo), repo.copy_files)


def _tidy(cfg, repo, ports, dry_run, found, turn_numbers=None, sent=None, limited=frozenset()):
    """閉じた PR（MERGED・CLOSED）のブランチの場所を片付ける（一覧で回すときだけ）。元の clone の linked worktree だけを見る（clean.candidates）。
    会話が 1 つだけ開いていて、手すきで手元の作業も無ければ、会話を終え、会話の一覧を取り直して居ないことを確かめてから消す。
    作業中・会話が 2 つ以上・手元の作業の有る場所は残して名指す。返すのは報告の頭に置く行。読めない・終えられない物は、その場所の
    行にして続ける。
    開いている PR で自分の番（turn_numbers。whose-turn の一覧。読めなければ main がその前に止まる）でない物は、_step_back で会話を終えて
    作業場を閉じる（worktree は残す）。limited（whose-turn の limited）に入った PR は閉じずに名指す。"""
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
    except chat.Error as e:
        return [f"片付けを飛ばした（開いている会話を読めない: {e}）"]
    sess = sessions.collect(listed, ports.branch, ports.origin)
    changed = _changed(repo)
    rows = _candidates(repo, ports, found, {x["cwd"] for x in sess if x["cwd"]}, changed)
    out = []
    for r in rows:
        if r["reason"] == "pr_open" and turn_numbers is not None and r["number"] not in turn_numbers:
            out += _step_back(repo, ports, dry_run, r, sess, sent or {}, r["number"] in limited)
            continue
        finished = r["state"] in clean.FINISHED
        if r["reason"] == "session" and finished:
            mine = _at(sess, r["path"])
            files = changed(r["path"])
            head = clean.in_pr(r["path"], r["pr_head"], ports.head_sha, ports.is_ancestor)
            local = (not ports.is_clean(r["path"]) or ports.stashed(r["path"], r["branch"]) or not head or files)
            if len(mine) > 1:
                out.append(f"{_where(r)}: 閉じた PR だが、会話が {len(mine)} つ開いているので残した")
                continue
            if any(x["status"] != "idle" for x in mine) or local:
                out.append(f"{_where(r)}: 閉じた PR だが、会話が作業中か手元の作業が有るので残した")
                continue
            if dry_run:
                out.append(f"{_where(r)}: 閉じた PR なので、会話を終えて片付ける")
                continue
            closed, why = _end_conversation(ports, r["path"])
            if closed != "closed":
                out.append(f"{_where(r)}: 閉じた PR の会話を終えられなかったので残した（{why}）")
                continue
            try:
                left = _at([s for acc in cfg.accounts for s in ports.list_sessions(acc.config_dir)], r["path"])
            except chat.Error as e:
                out.append(f"{_where(r)}: 会話を終えた後の一覧を読めないので残した（{e}）")
                continue
            if left:
                out.append(f"{_where(r)}: 会話を終えた後も、その場所に会話が見えるので残した")
                continue
            r = {**r, "head": head, "removable": True, "reason": None}
        if finished and r["reason"] in ("dirty", "unpushed"):
            out.append(f"{_where(r)}: 閉じた PR だが、手元の作業が有るので残した")
            continue
        if finished and r["reason"] == "local_files":
            out.append(f"{_where(r)}: 閉じた PR だが、写したファイルが写し元と違うので残した: {', '.join(r['files'])}")
            continue
        if not r["removable"]:
            continue
        if dry_run:
            out.append(f"{_where(r)}: 閉じた PR なので片付ける")
            continue
        got = clean.remove(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git)
        out.append(f"{_where(r)}: " + ("片付けた" if got["removed"] and got["branch_deleted"] else
                                       f"片付けた（{got['detail']}）" if got["removed"] else f"片付けられなかった（{got['detail']}）"))
    return out


def _step_back(repo, ports, dry_run, r, sess, sent, limited=False):
    """自分の番でなくなった開いている PR の場所で、dispatch が開いた会話を終えて herdr の作業場を閉じる（worktree は残す。自分の番に戻れば、
    一覧の回が同じ場所に新しい会話を立てる）。送り直し（fresh.decide の refresh）と同じく、会話が 1 つだけで手すき・未コミットの変更も
    手元にしか無い commit も無いときだけ。加えて、dispatch が一覧の回で送った会話（控えに一覧の回の印が有り、会話の起動が送った時より前）
    だけを閉じる。持ち主が自分で開いた会話と、--pr・--issue で開いた会話と、印を書く前の版の控えの会話には触らず、触らない訳を報告の
    行に書く（_not_listed_why）。limited（whose-turn がその PR の材料を取り切れなかった）なら、自分の番でないという判定が取りこぼしの上に立つので閉じない。返すのは報告の行。"""
    rec = _sent_record(sent.get(_key(repo, r["number"])))
    mine = _at(sess, r["path"])
    if not mine:
        return []
    why = _not_listed_why(rec, mine)
    if why:
        return [f"{_where(r)}: 自分の番でない PR だが、dispatch が一覧の回で開いた会話と言い切れないので残した（{why}）"]
    if limited:
        return [f"{_where(r)}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので会話を残した"]
    path = r["path"]
    local = _local_work(ports, path, r["branch"], rec)
    if mine[0]["status"] != "idle" or not ports.is_clean(path) or local:
        return [f"{_where(r)}: 自分の番でない PR だが、会話が作業中か手元の作業が有るので会話を残した"]
    if dry_run:
        return [f"{_where(r)}: 自分の番でない PR なので、会話を終えて作業場を閉じる（worktree は残す）"]
    closed, why = _end_conversation(ports, path)
    if closed != "closed":
        return [f"{_where(r)}: 自分の番でない PR の会話を終えられなかったので残した（{why}）"]
    rel = clean.release(repo.source, path, ports.term)
    if rel["status"] == "close_failed":
        return [f"{_where(r)}: 自分の番でない PR の会話を終えたが、作業場を閉じられなかった（{rel['detail']}）"]
    if rel["status"] == "none":
        return [f"{_where(r)}: 自分の番でない PR なので会話を終えた（{term.NAME} の作業場は開いていなかった）"]
    return [f"{_where(r)}: 自分の番でない PR なので、会話を終えて作業場を閉じた（worktree は残した）"]


def _step_back_departments(cfg, repo, ports, dry_run, places, names, turn_numbers, limited):
    """自分の番でなくなった開いている PR の部署の作業場（herdr の窓）を閉じる（一覧の回だけ）。places は部署の場所（_department_worktrees のうちブランチを
    開いている物）、names は {ブランチ: 部署の名前}、turn_numbers は自分の番に居る部署の PR の番号。部署の裏の会話・worktree・ブランチは
    残す（--retire しない。レビューの指摘を、事情を知った同じ会話へ --ask で回すため。次の --ask が作業場を開き直す: orders.revive）。
    閉じるのは、窓が開いていて、部署の場所の会話がどれも手すきか止まっていて、受けたタスクを結果報告し終え、順番待ちにタスクが無く、未コミットの
    変更も手元にしか無い commit・stash も無いときだけ（2026-10-29 に guided-resolver で、相手の番の PR の部署の窓が 8 つ開いたまま残った。
    持ち主「部署も同じ扱いにして」）。窓の前の attach の画面は Ctrl+Z でシェルに戻してから閉じる（launch.to_shell。裏の会話は止まらない）。
    limited（whose-turn がその PR の材料を取り切れなかった）なら閉じない。返すのは報告の行。"""
    places = [p for p in places if p.get("workspace")]
    if not places:
        return []
    try:
        listed = [s for acc in cfg.accounts for s in ports.list_sessions(acc.config_dir)]
    except chat.Error as e:
        return [f"部署の窓を閉じるのを飛ばした（開いている会話を読めない: {e}）"]
    out = []
    for p in sorted(places, key=lambda p: p["path"]):
        path, where = p["path"], f"部署「{names[p['branch']]}」"
        try:
            got = ports.pr_for_branch(repo, p["branch"])
        except clean.Unknown as e:
            out.append(f"{where}: ブランチの PR を読めないので窓を残した（{e}）")
            continue
        if not got or got.get("state") != "OPEN" or got["number"] in turn_numbers:
            continue
        where = f"#{got['number']} {where}"
        if got["number"] in limited:
            out.append(f"{where}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので窓を残した")
            continue
        why = _department_busy(ports, path, _at(listed, path))
        if why:
            out.append(f"{where}: 自分の番でない PR だが、{why}ので窓を残した")
            continue
        try:
            panes = [x["pane_id"] for x in ports.term.panes() if x.get("workspace_id") == p["workspace"]]
            other = [x for x in panes if not ports.term.shell_in_front(x)
                     and not any(" attach " in f" {c} " for c in ports.term.foreground(x))]
        except term.Error as e:
            out.append(f"{where}: 自分の番でない PR だが、窓のペインを読めないので残した（{e}）")
            continue
        if other:
            out.append(f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(other)} の前で attach の画面でない物が動いているので残した")
            continue
        if dry_run:
            out.append(f"{where}: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）")
            continue
        stuck = [x for x in panes if not launch.to_shell(x, ports.term, ports.pause)]
        if stuck:
            out.append(f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(stuck)} の attach の画面をシェルに戻せないので残した")
            continue
        rel = clean.release(repo.source, path, ports.term)
        out.append(f"{where}: " + (f"自分の番でない PR だが、部署の窓を閉じられなかった（{rel['detail']}）" if rel["status"] == "close_failed" else
                                   f"自分の番でない PR だが、部署の窓は {term.NAME} にもう開いていなかった" if rel["status"] == "none" else
                                   f"自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。返しは --ask '{names[p['branch']]}' で回す）"))
    return out


def _dept_key(repo, number):
    """部署の PR に dispatch が頼んだ控えの鍵（dispatch-sent.json）。PR の会話を送った控え（_key）と分ける。"""
    return f"{_key(repo, number)}/department"


def _dept_review(p, name, attrs, rec, act):
    """返していない人のスレッドが残る部署の PR を、部署に頼むか。(頼むか, 出す行)。持ち主 2026-11-02 の決め: 部署が前のタスクを
    まだ結果報告していなければ重ねて頼まない（wake.pending）。前に頼んだ控え rec が有れば、頼んだ後に自分のほかの人の動き（ghx.activity の
    last_other。発言と、自分が著者に入っていない commit）が有ったときだけ頼み直す。head が替わったかは見ない——部署の PR の push の
    多くは部署が自分の名義で直した物で、それを動きに数えると、持ち主が下書きの返信を投稿する前の回ごとに同じタスクを積み直す。act は ghx.activity の値（rec が無ければ None でよい。読めなければ GhError の文）。"""
    n, owed = p["number"], p["owed_threads"]
    head = f"#{n}: 部署「{name}」の PR に、返していない人のスレッドが {owed} 本ある"
    held = wake.pending(attrs)
    if held:
        return False, f"{head}。タスク番号 {held} をまだ結果報告していないので、重ねて頼まない"
    if rec:
        if isinstance(act, str):
            return False, f"{head}。前に頼んだ後の動きが分からないので、頼み直さない（{act}）"
        last = (act or {}).get("last_other")
        if last is None or last <= rec.get("at", 0):
            return False, f"{head}。前に頼んだ（タスク番号 {rec.get('ask') or '-'}）後に自分のほかの人の動きが無いので、頼み直さない"
    return True, head


def _review_text(p):
    """部署の PR の返していないスレッドを、部署に頼む文（1 行）。"""
    return (f"PR #{p['number']}（{p.get('url') or p['head']}）に、返事を待たれている人のレビューのスレッドが {p['owed_threads']} 本ある。"
            "各スレッドの指摘を確かめ、要る直しをして push し、スレッドごとの返信の下書きを結果報告で返す（返信は投稿しない）")


def _ask_department(a, ports, repo, name, p):
    """部署 name に、PR p の返していないスレッドを頼む（orders.ask。--ask を打ったのと同じ道）。依頼元は頼む側の会社の窓口
    （orders.lent_boss。結果報告は窓口の待ち受けに届き、窓口が持ち主へ渡す）。(終了の値, タスク番号, --ask の出す行)。"""
    ask_id = deliver.new_id(ports.now())
    ns = argparse.Namespace(**{**vars(a), "ask": name, "text": _review_text(p), "brief": None, "task": None, "branch": None,
                               "role": None, "persistent": False, "ask_id": ask_id, "forward": False, "dry_run": False,
                               "title": f"PR #{p['number']} の返していないスレッド", "from_boss": {"boss": None}})
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        rc = orders.ask(ns, ports, repo.source, _task)
    return rc, ask_id, [x for x in said.getvalue().splitlines() if x.strip()]


def _ask_departments(a, cfg, repo, ports, owed, places, sent, sent_ok):
    """返していない人のスレッドが残る部署の PR（owed。(PR, 部署の名前) の並び）を、_dept_review が頼むとした物だけ部署に頼む。
    頼んだら送った控えに頼んだ時刻とタスク番号を書く。試し打ち（--dry-run）なら頼まずに、頼む物を言う。返すのは報告の頭に置く行。"""
    if not owed:
        return []
    paths = {x["branch"]: x["path"] for x in places}
    out, wrote = [], False
    for p, name, gone in owed:
        rec = sent.get(_dept_key(repo, p["number"]))
        act = None
        if rec:
            try:
                act = ports.activity(repo, p["number"])
            except ghx.GhError as e:
                act = str(e)
        try:
            attrs = ports.attrs(paths[p["head"]]) if p["head"] in paths else {}
        except (gitx.GitError, OSError) as e:
            out.append(f"#{p['number']}: 部署「{name}」の属性を読めないので頼まない（{e}）")
            continue
        go, line = _dept_review(p, name, attrs, rec, act)
        if not go:
            out.append(line + gone)
            continue
        if a.dry_run:
            out.append(f"{line} → 部署に頼む（試し打ちなので頼んでいない）{gone}")
            continue
        # 頼んだ時刻は頼む前に取る（頼む間に着いた発言を、次の回で頼んだ後の発言に数える。送った控えの時刻と同じ取り方）
        at = ports.now()
        rc, ask_id, told = _ask_department(a, ports, repo, name, p)
        if rc != 0:
            out += [f"{line}が、部署に頼めなかった（終了の値 {rc}。次の回で頼み直す）。--ask の出力:"] + [f"  {x}" for x in told]
            continue
        out += [f"{line} → 部署に頼んだ（タスク番号 {ask_id}）"] + [f"  {x}" for x in told]
        sent[_dept_key(repo, p["number"])] = {"at": at, "ask": ask_id, "via": "department"}
        wrote = True
    if wrote and sent_ok:
        ports.save_sent(cfg.limits_dir, sent)
    elif wrote:
        out.append("部署に頼んだ控えを書かなかった（送った控えが読めなかったため）。部署が結果報告した後の回で、同じタスクをもう一度積む")
    return out


def _fold_departments(a, cfg, repo, ports, places, names):
    """結果報告し終えてブランチが main に入ったのに、終わりの印（--done）の無い畳む部署（orders.leftover が finish）を片付ける（一覧の回だけ）。
    PR で入れる会社では、部署は結果報告して PR のマージを待ちながらターンを終えるので、持ち主がマージしても部署にターンが来ず、--done を
    打つきっかけが無い（2026-11-01 に guided-resolver で残った。持ち主の決め: タスク番号 0d6927）。会話を再開させると、手が空いて時間が経った会話は
    キャッシュが切れていて文脈を全部読み直すので、機械で決められる部署は会話を再開させずに畳む:
    - 会話が手すきか止まっていて、--done の断る条件（orders.leftover と _department_busy: 結果報告していないタスク・回答待ち・順番待ち・
      未コミットの変更・手元にしか無い commit か stash・main に入っていない）に当たらず、窓の入力フィールドが見えて打ちかけの字が無く、
      同じ場所にほかの会話が無く、最初の結果報告より後に人がその会話へ文を打っていない（orders.talked_since。--done の印が人の文で外れるのと同じ守り）なら、
      --retire と同じ手で畳む。
    - 結果報告の後に人が打った・会話の記録で見分けられないときだけ、--say と同じ道で短い合図（orders.fold_line）を 1 本送り、印を打つかは
      部署が決める。同じタスクには 2 度送らない（属性 company.fold-told）。
    --retire の手が断った部署は、同じタスクでは試し直さない（属性 company.fold-tried）。leftover が finish でない部署は何も出さない。
    返すのは報告の行。"""
    places = [p for p in places if p.get("path")]
    if not places:
        return []
    try:
        listed = [s for acc in cfg.accounts for s in ports.list_sessions(acc.config_dir)]
    except chat.Error as e:
        return [f"main に入った部署を畳むのを飛ばした（開いている会話を読めない: {e}）"]
    dirs = {acc.name: acc.config_dir for acc in cfg.accounts}
    out = []
    for p in sorted(places, key=lambda p: p["path"]):
        try:
            line = _fold_one(a, repo, ports, p, names, listed, dirs)
        except (OSError, gitx.GitError, ghx.GhError, chat.Error, term.Error, deliver.DeliverError) as e:
            # 1 つの部署で読めない・書けない物が在っても、一覧の回のほかの報告と、ほかの部署の片付けは止めない
            line = f"部署「{names.get(p.get('branch'), p['path'])}」: 畳むかを決める途中で止めた。触っていない所は残した（{e}）"
        if line:
            out.append(line)
    return out


def _fold_company(a, ports, root):
    """--due の回の、会社（代表の clone root）の部署の片付け（_fold_departments。一覧の回と同じ決まり）。報告の行。引数なしの dispatch は
    人が打つときにしか走らないので、終わりの印を打てずに止まった部署（2026-11-28 に my_notes の部署がディスクの満杯で --done に失敗した）を、
    タスクと結果報告のたびに裏で走る --due でも拾う。"""
    cfg = config.load(a.config, os.environ, missing_ok=True)
    repo = _department_repo(cfg, root, ports, root)
    found = ports.places(repo)
    depts = {x["branch"]: name for x, name in _department_worktrees(found, ports, repo.source) if x.get("branch")}
    return _fold_departments(a, cfg, repo, ports, [p for p in found if p.get("branch") in depts], depts)


def _fold_one(a, repo, ports, p, names, listed, dirs):
    """_fold_departments の部署 1 つ分。報告の 1 行（触らない部署は None）。"""
    path = p["path"]
    try:
        attrs = ports.attrs(path)
        got = orders.leftover(path, attrs, ports.git, ports.gh)
    except (gitx.GitError, ghx.GhError, OSError) as e:
        return f"部署「{names.get(p.get('branch'), path)}」: 終わりの印が要るかを読めないので触らない（{e}）"
    if got is None or got[0] not in ("finish", "unlanded"):
        return None
    landed_at, landed_and, into = "main に入った", "main に入り", None
    if got[0] == "unlanded":
        # ほかの部署のブランチへ積み重ねた PR が squash で入った部署は、先頭がどのブランチの祖先にもならず、メインブランチにも入らない
        # （2026-11-01、guided-resolver の #2280。タスク番号 bc8c0b）。PR のマージ先が origin に在れば成果はそこに残るので、main に入った
        # 部署と同じに扱う。マージ済みの PR の無い部署は、PR のレビューか --land を待つので何も出さない
        merged = orders.merged_into(path, attrs, ports.git, ports.gh)
        if not merged:
            return None
        try:
            heads = ports.git.remote_heads(path)
        except gitx.GitError as e:
            return f"部署「{names.get(p.get('branch'), path)}」: origin のブランチを読めないので触らない（{e}）"
        into = next(((n, b) for n, b in merged if b in heads), None)
        if into is None:
            return None
        landed_at, landed_and = f"PR #{into[0]} が {into[1]} にマージされた", f"PR #{into[0]} が {into[1]} にマージされ"
    name, ask = attrs.get("name") or p["branch"], attrs["ask"]
    where = f"部署「{name}」（タスク番号 {ask}）"
    mine = _at(listed, path)
    other = [s.get("sessionId") or "?" for s in mine if not attrs.get("session") or s.get("sessionId") != attrs["session"]]
    # ブランチは main か、マージ済みの PR のマージ先に入っている。マージの後に head のブランチが消えた PR の commit を手元の作業と数えない
    why = (_department_busy(ports, path, mine, landed=lambda: True) or _typing(ports, p.get("workspace"))
           or (other and f"同じ場所に部署の会話のほかの会話（{', '.join(other)}）が開いている"))
    if why:
        return f"{where}: 結果報告済みで {landed_at}が、{why}ので今回は畳まない"
    talked = None
    if attrs.get("session") and dirs.get(attrs.get("account")):
        since = orders.delivered_at([deliver.inbox_of(ports.git.common_dir(path)), attrs.get("boss-inbox")], ask, path)
        if since is not None:
            talked = orders.talked_since(os.path.join(chat.talk_dir(dirs[attrs["account"]], path, ports.account_env),
                                                      f"{attrs['session']}.jsonl"), since)
    if talked is False:
        if attrs.get(orders.FOLD_TRIED) == ask:
            # 前の回に --retire の手が断った（訳は --clean の一覧とログの retired の行）。回ごとにログへ同じ行を足さない
            return f"{where}: 結果報告済みで {landed_at}が、前の回に畳もうとして残した（訳は --clean の一覧）。畳むなら --retire '{name}'"
        if a.dry_run:
            return f"{where}: 結果報告済みで {landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳む（--retire と同じ手）"
        rc, said = _quiet(retire.retire, argparse.Namespace(**{**vars(a), "retire": name}), ports, repo.source,
                          _department_rows, DEPT_REASONS)
        if rc == 0:
            return f"{where}: 結果報告済みで {landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳んだ"
        try:
            if os.path.isdir(path):
                provision.mark(path, repo.source, {orders.FOLD_TRIED: ask}, ports.git)
        except (gitx.GitError, OSError) as e:
            said += f"。試した印を書けなかったので、次の回にまた試す（{e}）"
        return f"{where}: 会話を再開させずに畳もうとしたが残した（{said}）"
    reason = "結果報告の後に人がこの会話に打った" if talked else "結果報告の後に人が打ったかを会話の記録から見分けられない"
    if into:
        # 部署の --done はメインブランチに入っていないブランチを断るので、合図を送っても部署は印を打てない
        return f"{where}: 結果報告済みで {landed_at}が、{reason}ので畳まない（畳むなら --retire '{name}'）"
    if attrs.get(orders.FOLD_TOLD) == ask:
        return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図は送り済みで、部署の --done を待つ（畳むなら --retire '{name}'）"
    if a.dry_run:
        return f"{where}: 結果報告済みで {landed_at}が、{reason}ので、畳んでよいかの合図を 1 行送る（印を打つかは部署が決める）"
    rc, said = _quiet(orders.say, argparse.Namespace(**{**vars(a), "say": name, "text": orders.fold_line(ask), "brief": None,
                                                        "from_name": "dispatch"}), ports, repo.source)
    if rc != 0:
        return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図を送れなかった（{said}）"
    try:
        provision.mark(path, repo.source, {orders.FOLD_TOLD: ask}, ports.git)
    except (gitx.GitError, OSError) as e:
        said += f"。送った印を書けなかったので、次の回にまた送る（{e}）"
    return f"{where}: 結果報告済みで {landed_at}が、{reason}ので、畳んでよいかの合図を送った（{said}）"


def _quiet(run, *args):
    """出力を画面に出さずに run(*args) を呼ぶ。(終了の値, 出力の最後の行)。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = run(*args)
    lines = [x for x in buf.getvalue().splitlines() if x.strip()]
    return rc, (lines[-1] if lines else "出力なし")


def _typing(ports, workspace):
    """部署の窓で attach の画面の入力フィールドに、人の打ちかけの字が在るか、入力フィールドが見えなければ、その訳（無ければ None）。
    窓が無ければ None。"""
    if not workspace:
        return None
    try:
        for x in [x["pane_id"] for x in ports.term.panes() if x.get("workspace_id") == workspace]:
            if not any(" attach " in f" {c} " for c in ports.term.foreground(x)):
                continue
            typed = chat.typed(ports.term.read(x, 40, ansi=True))
            if typed is None:   # 字を受けられる形でない画面（確かめの画面など）。打ちかけが無いと言い切れないので畳まない（orders.restart_quiet と同じ）
                return f"窓 {x} の入力フィールドが見えない"
            if typed:
                return f"窓 {x} の入力フィールドに打ちかけの字が在る"
    except term.Error as e:
        return f"窓を読めない（{e}）"
    return None


def _department_busy(ports, path, mine, landed=None):
    """部署の窓を閉じない訳（無ければ None）。mine はその場所の会話の一覧の行。landed（引数なしで呼ぶ関数）が真を返せば、remote の
    どのブランチにも無い commit を手元の作業と数えない（gitx.unpushed。マージの後に head のブランチが消えた PR の部署。--done と同じ）。"""
    if any(s.get("state") == "blocked" or (s.get("status") or s.get("state")) not in ("idle",) + clean.DONE for s in mine):
        return "会話が作業中か回答待ち"
    attrs = ports.attrs(path)
    if attrs.get("ask") and attrs.get("delivered") != attrs["ask"]:
        return f"結果報告していないタスク（タスク番号 {attrs['ask']}）が在る"
    common, place = ports.git.common_dir(path), ports.git.git_dir(path)
    if not (common and place) or wake.queued(deliver.inbox_of(common), place):
        return "順番待ちにタスクが在るか、順番待ちを読めない"
    if not ports.is_clean(path):
        return "未コミットの変更が有る"
    if ports.unpushed(path, landed=landed):
        return "手元にしか無い commit か stash が有る"
    return None


def _not_listed_why(rec, mine):
    """その場所の会話（mine。1 つ以上）が、dispatch が一覧の回で送った会話と言い切れない訳。言い切れれば None。
    持ち主に閉じない訳が見えるように、_step_back が報告の行に書く（2026-10-20 に、前の版で送った会話が訳を出さずに残った）。"""
    if len(mine) > 1:
        return f"同じ手元に会話が {len(mine)} つ開いている"
    if not isinstance(rec["at"], (int, float)):
        return "送った記録が無い。持ち主が自分で開いた会話か"
    if rec["open_only"]:
        return "送った記録に一覧の回の印 via: listing が無い。--open-only で開いた会話（持ち主が会話で手で打つ）"
    if not rec["listed"]:
        return "送った記録に一覧の回の印 via: listing が無い。--pr・--issue で開いた会話か、印を書く前の版で送った会話"
    if not isinstance(mine[0]["started"], (int, float)):
        return "会話の起動の時刻が分からない"
    if mine[0]["started"] > rec["at"]:
        return "記録より後に起動された会話。持ち主が自分で開いた会話か"
    return None


def _contact(caller, account):
    """サブエージェントの最初の文の後ろに書き足す、連絡の道の 1 文。呼んだ会話と同じアカウントで、その名前が分かれば SendMessage。
    アカウントが違うと SendMessage が届かない（2026-10-16 に持ち主の手元で、別のアカウントの会話どうしで両方向とも
    「No agent named … is reachable」になり、各会話の一覧にも同じアカウントの会話しか出なかった）ので、タスク番号を通す --say で
    呼んだ会話へ送らせる（前は画面に書いて止まらせ、呼んだ側が herdr でこの画面に打ち込んで読んでいた。タスク番号 23101c）。呼んだ会話の
    名前が分からなければ --say の宛先も決められないので、画面に書いて止まらせる。"""
    if caller["name"] and caller["account"] == account:
        return f"報告は区切りごとに SendMessage で「{caller['name']}」へ送る（呼んだ会話と同じアカウントなので届く）。"
    if caller["name"]:
        return (f"報告は区切りごとに {orders.RUN} --say {shlex.quote(caller['name'])} --text <報告> で「{caller['name']}」へ送る"
                "（呼んだ会話とはアカウントが違い、SendMessage が届かない。--say が宛先を見つけられずに止めたら、画面に短く書いて止まる）。")
    why = "呼んだ会話が分からず" if not caller["account"] else "呼んだ会話の名前が分からず"
    return f"報告は区切りごとにこの画面に短く書いて止まる（{why}、SendMessage と --say の宛先を決められない）。"


def _brief_text(brief, caller, account, tail=None):
    """サブエージェントに最初に送る文（1 行）。tail は連絡の道の文の代わり（--ask は結果報告のコマンドでの返し方）。
    「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。タスクの文がそれを打ち消さないように）。"""
    return f"作業のタスクです。{brief} を読んで進めてください。" + (tail or _contact(caller, account))


def _task(cfg, repo, a, ports, extra_attrs=None, tail=None, refreshed=False):
    """部署を 1 つ立てる（会社の形の設計 9.1）。場所は PR と同じ決まり（provision.prepare_task。herdr が元の clone の子の作業場として
    worktree を作る）、アカウントは同じ割り振り（accounts.rank と assign.plan。1 件なので、使用率が上限に届かないアカウントのうち
    順の頭）。部署の属性を git に書き（provision.mark）、その作業場のペインで Claude Code の裏の会話を起動し（launch.start_background。
    裏の会話が自分で worktree を作らないよう、templates/department-settings.json で worktree.bgIsolation を none にする）、会話の一覧から
    会話の id を読んで属性に足し、同じペインで attach する（launch.attach）。表示名と札は --sync と同じ組み立て（sync）。

    置き場とブランチを下回りが決めるために、Claude Code に worktree を作らせず、先に作った worktree の中で起動する。WorktreeCreate のフックでも
    置き場とブランチは決められた（2026-10-16 に試した）が、フックはその会話の中の全部の worktree（サブエージェントの isolation など）を
    置き換え、フックの作った worktree は claude rm が消さずに断る。

    会社の形は、読む前に origin の既定のブランチを取り直してから読む（provision.refresh_shape。--dry-run では取り直さない）。refreshed は、
    呼んだ側（--ask）がもう取り直したこと。"""
    brief = os.path.abspath(os.path.expanduser(a.brief))
    if not os.path.isfile(brief):
        print(f"止めた: タスクのファイルが無い: {brief}")
        return 2
    # 役の項目（会社の形の [[roles]]）と gh のアカウント。会社の形は --tree と同じ読み方（会社の形の設計 4.7・4.8）
    cfg_path = config.path_of(a.config, os.environ)
    fetched = None if a.dry_run or refreshed else provision.refresh_shape(repo.source, ports.git)
    info = tree.read_info(repo.source, os.path.dirname(cfg_path), ports.git)
    shape = role.load(info["path"], info["text"])
    role_name, why = (a.role, None) if a.role else role.default(shape, DEFAULT_ROLE)
    the_role, why = (None, why) if why else role.pick(shape, role_name, a.role is not None)
    if why:
        print(f"止めた: {why}")
        return 2
    # 部署の名前で引いた受け持ち（[[skills]]。名前が同じ物か、「<受け持ち>：<何をするか>」の受け持ちの物。role.duty_of）に model・effort・
    # settings が有れば、役の値より先に効く（settings は役の設定の上に重ねる）。effort の inherit は、呼んだ会話の今の effort
    duty = role.duty_of(info["skills"], a.task)
    # 受け持ちの席の役（担当）は、受け持ちの名前でしか立てない。--persistent を名指した回（--move の起動し直しなど）は問わない
    why = None if a.persistent else role.seat_problem(shape, role_name, the_role, info["skills"], a.task)
    if why:
        print(f"止めた: {why}")
        return 2
    # 寿命が always（役か受け持ちの lifetime。role.lifetime_at）なら --persistent と同じ。until-idle・per-ask の受け持ちの部署は畳む部署で立てる
    persistent = a.persistent or bool(the_role) and role.lifetime_at(the_role, info["skills"], a.task) == role.ALWAYS
    gh_user, gh_note = role.gh_user(repo.gh_user, shape)
    repo = repo._replace(gh_user=gh_user)
    # 始める前の確かめは、部署を立てるこの repo だけを見る（設定の [[repos]] に無い repo も、ほかの repo の足りない物で止めない）
    cfg = cfg._replace(repos=(repo,))
    names = [x.name for x in cfg.accounts]
    if a.from_account and a.from_account not in names:
        print(f"止めた: --from-account の {a.from_account} が設定の accounts に無い（{', '.join(names)}）")
        return 2
    problems, notes = ports.preflight(cfg, task=True)
    notes = (list(cfg.notes) + [n for n in [fetched] if n] + info["notes"] + shape["problems"]
             + [p for p in info["problems"] if p not in shape["problems"]]
             + [n for n in [gh_note] if n]
             + role.warnings(the_role) + notes)
    if problems:
        print("止めた（始める前の確かめで足りない物）:")
        print("\n".join(f"- {p}" for p in problems))
        return 2
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
        found = ports.places(repo)
    except (chat.Error, term.Error) as e:
        print(f"止めた: {e}")
        return 1
    # 部署だけのモデルと effort（--model・--effort。受け持ち・役の値より先に効く。role.launch_spec）。渡さなかったフィールドは、立っている
    # 部署の場所を開き直す回（--move の起動し直し・--task の打ち直し）なら、その場所の属性に残る値を使う（会社の形の値へ戻さない）
    own = {"model": getattr(a, "model", None), "effort": getattr(a, "effort", None)}
    place = provision.find(found, a.branch)
    if place and not all(own.values()):
        try:
            kept = role.own_of(ports.attrs(place["path"]))
        except (gitx.GitError, OSError):
            kept = {}
        own = {k: v or kept.get(k) for k, v in own.items()}
    model, effort, flags_note = role.launch_flags(the_role, ports.env, duty, own)
    if flags_note:
        notes.append(flags_note)
    # 同じ名前の会話。止めた裏の会話（--move が起動し直す前の会話）は数えない。SendMessage の宛先はアカウントの中で、dispatch の
    # 宛て方（「会社/名前」）は会社の中で 1 つに決まれば足りる。同じ会社の中の重なりは止め、ほかの会社の重なりは、そのアカウントを
    # 避けて振る（部署の名前に会社の名前を付けない決まりのまま、会社ごとに同じ名前の受け持ちを並べて立てるため）
    alive = [(acc, s) for acc, items in listed.items() for s in items
             if s.get("name") == a.task and s.get("state") not in ("done", "failed", "stopped")]
    here = [acc for acc, s in alive if s.get("cwd") and any(filex.inside(s["cwd"], p["path"]) for p in found if p.get("path"))]
    if here:
        print(f"止めた: 「{a.task}」という名前の会話がこの会社にもう開いている（アカウント {', '.join(sorted(set(here)))}）。"
              "宛先が 1 つに決まらないので、別の名前で頼む")
        return 1
    try:
        heir = [w["path"] for w in ports.git.listed_worktrees(repo.source) if a.task in gitx.inherited_names(ports.attrs(w["path"]))]
    except (gitx.GitError, OSError):
        heir = []   # 場所を読めなければ、ここでは止めない（宛先を引く --ask が、同じ名前の場所が 2 つ以上あれば止める）
    if heir:
        print(f"止めた: 「{a.task}」は、この会社の部署（{'、'.join(heir)}）が --handover で継いだ名前。その名前宛てのタスクと結果報告の返し先は"
              "継いだ部署に当たるので、別の名前で頼む")
        return 1
    taken = {acc for acc, _ in alive}
    found_account, found_name = ports.caller(listed)
    caller = {"account": a.from_account or found_account, "name": a.from_name or found_name}
    if not caller["account"]:
        notes.append(f"呼んだ会話が分からない（{chat.NAME} の外から走らせたか、その会話が一覧に見えない）ので、サブエージェントには画面に報告を"
                     "書かせる。SendMessage で受けたいなら --from-name と --from-account で渡す")
    sess = sessions.collect(listed, ports.branch, ports.origin)
    metered = [x.name for x in cfg.accounts if x.limits]
    if not a.dry_run:
        ports.refresh_limits(cfg, metered)
    # --move はアカウントを名指して起動し直す（only_account）。ほかの回は、使用率の順の頭
    only = getattr(a, "only_account", None)
    pool = [x for x in cfg.accounts if x.name == only] or cfg.accounts
    if taken:
        free = [x for x in pool if x.name not in taken]
        if not free:
            print(f"止めた: 「{a.task}」という名前の会話がほかの会社でもう開いていて（アカウント {', '.join(sorted(taken))}）、"
                  "振れるアカウントがほかに無い。同じアカウントでは SendMessage の宛先が 1 つに決まらないので、"
                  "設定の accounts にアカウントを足すか、その会話が終わってから頼む")
            return 1
        notes.append(f"「{a.task}」という名前の会話がほかの会社でアカウント {', '.join(sorted(taken))} に開いているので、"
                     "そのアカウントを避けて振る")
        pool = free
    ranked = accounts.rank(pool, ports.read_limits(cfg.limits_dir, metered), cfg.limit_percent, ports.now(),
                           accounts.count_running(listed), margin_minutes=cfg.hours_margin_minutes,
                           early_percent=cfg.early_percent, early_reset_hours=cfg.early_reset_hours)
    # 会社の形の役か受け持ちが名指したアカウント（account）は、使えれば順の頭へ。使えなければ使用率の順のまま、訳を注記に出す。
    # --move の起動し直し（only_account）では名指しを見ない（アカウントを替えるのは --move の受け持ち）
    wish, wisher = (None, None) if only else role.launch_account(the_role, duty)
    if only:
        ranked = accounts.named(ranked, only)   # --move の名指しは、名指しのときだけ使うアカウントも使う
    wished = next((x for x in cfg.accounts if x.name == wish), None)
    ranked, wish_note = accounts.prefer(ranked, wish, accounts.count_open(listed.get(wish, [])), wisher,
                                        wished.max_open if wished else 1, bool(wished and wished.named_only))
    if wish_note and not ranked:   # 名指しのときだけ使うアカウントの名指しが使えない。ほかのアカウントで立てずに止める
        print("\n".join(notes + [f"止めた: {wish_note}（使えるようになってから頼み直す。会話の数で止まったなら、設定の max_open を上げてもよい）"]))
        return 1
    if wish_note:
        notes.append(wish_note)
    row = assign.plan(repo, [{"number": None, "kind": "task", "title": a.task, "head": a.branch}], sessions.open_keys(sess),
                      {s["cwd"] for s in sess if s["cwd"]}, ranked, cfg.limit_percent, None, _branch_places(found))[0]
    row["label"] = a.task
    if row["outcome"] != "assigned":
        why = {"already_open": "そのブランチの場所で会話がもう開いている（会話を閉じるのは持ち主だけ）",
               "no_account": "使用率が上限に届かず、使える時間帯の中のアカウントが無い"}[row["outcome"]]
        print("\n".join(notes + [f"部署 {a.task}  {a.branch}  -  {row['outcome']}（{why}）"]))
        return 0
    account = row["account"]["name"]
    many = len(cfg.accounts) > 1
    pane_label = sync.label(a.task, account, many)
    # 部署の属性（正本）。依頼元は呼んだ会話。分からない物は書かない
    attrs = {"role": role_name, "lifecycle": gitx.PERSISTENT if persistent else gitx.EPHEMERAL, "fresh": role.FRESH if the_role and the_role["context"] == role.NEW else None,
             "account": account,
             "name": a.task, "boss": caller["name"], "boss-account": caller["account"], "gh-user": gh_user,
             # 既定の置き場でない dispatch の設定を使ったときだけ、その場所（役を足すフックが、設定の置き場の会社の形を探すため）
             "config": None if cfg_path == config.path_of(None, {}) else cfg_path,
             # 起動したときの会社の形の model・effort（new の部署の待ち受けが、今の値と比べて起動し直すかを決める）
             role.OWN_MODEL: own["model"], role.OWN_EFFORT: own["effort"],
             wake.LAUNCHED: role.launch_key(the_role, duty, own), **{k: v for k, v in (extra_attrs or {}).items() if v}}
    route = ("結果報告のコマンドで依頼元の窓へ" if tail else f"SendMessage で「{caller['name']}」へ"
             if caller["name"] and caller["account"] == account else f"--say で「{caller['name']}」へ"
             if caller["name"] else "区切りで画面に書いて止まる")
    # ディスクの空きの確かめ（タスク 96620c）。作業場を新しく作る回だけ、作る前に止める。空きを読めないときは止めない
    existed = bool(provision.find(found, a.branch))
    room = {"free": None, "checkout": None} if existed else ports.room(repo.source)
    need = provision.room_need(room["checkout"])
    short = provision.room_short(room["free"], need)
    if short and not a.dry_run:
        print("\n".join(notes + [f"止めた: {short}"]))
        return 1
    if not existed and room["free"] is None and not a.dry_run:
        notes.append("ディスクの空きを読めないので、確かめずに作業場を作る")
    if a.dry_run:
        print("\n".join(notes + [
            f"部署 {a.task}  {a.branch}  {account}  {provision.would(row, found)}",
            "- ディスクの空き: " + ("作業場を使い直すので確かめない" if existed else "読めない（止めない）" if room["free"] is None
                                    else f"{provision.room_text(room['free'], need)}（{'足りないので、実際の回は止める' if short else '足りる'}）"),
            f"- 起動するフォルダ: {row['path'] or '<作る作業場の場所>'}",
            f"- ペインの名前: {pane_label}／会話の名前: {a.task}",
            "- 部署の属性: " + "、".join(f"company.{k}={v}" for k, v in attrs.items() if v),
            f"- 連絡の道: {route}",
            f"- 会社の形: {info['path'] or '無い'}（--dry-run なので origin を取り直さず、手元の控えで読んだ）",
            "- 先に使うアカウント: " + (f"{wish}（{wisher}。{'使わない' if wish_note else '使う'}）" if wish else "名指し無し（使用率の順）"),
            f"- 役の起動の設定: モデル {model or '既定'}、effort {effort or '既定'}"
            + (f"（部署だけの値: {'、'.join(f'{k} {v}' for k, v in own.items() if v)}）" if any(own.values()) else "")
            + "、--settings の鍵 "
            + ", ".join(role.settings_for(the_role, duty))
            + (f"（受け持ち {duty['name']} の settings を重ねた）" if duty and duty.get("settings") else ""),
            "- gh のアカウント: " + (f"{gh_user}（会話の Bash がコマンドごとに鍵を取り出し、GH_TOKEN に入れる）" if gh_user else "渡さない"),
            f"- 最初の文: {_brief_text(brief, caller, account, tail)}"]))
        return 0
    try:
        base = None if existed else (a.base or ports.default_branch(repo))
    except (ghx.GhError, gitx.GitError) as e:
        print(f"止めた: {e}（ブランチを作る元の既定のブランチを読めない。--base で渡す）")
        return 1
    prov = provision.prepare_task(row, repo, base, ports.term, ports.git)
    if prov["detail"]:
        notes.append(prov["detail"])
    result = prov["status"]
    pane = prov["pane"]
    if prov["status"] == "ready":
        untrusted = _trust_note(ports, row["account"], repo.source, prov["path"], cfg.accounts)
        if untrusted:
            notes.append(untrusted)
        try:
            provision.hide_claude_dir(repo.source, ports.git)
            # 本社の属性が部署に写って残ると、部署が窓口の会話を自分の会話と取り違える（まっさらな環境での 4 回目の試しの 3）。
            # 本社と同じ値のまま残っている属性のうち、今回書かない物は消す（provision.copied）
            # 立っている部署の場所を開き直したとき（--task の打ち直し・--move）は、属性は部署の物なので消さない（依頼元の受信箱
            # company.boss-inbox は、ふつう本社の物と同じ値なので、消されていた。d7d50c）
            office = {} if existed else ports.attrs(repo.source)
            # company.pid は --desk だけが本社に書く（--desk は部署の worktree で止まる）ので、部署の場所に在れば写った物。使い直した
            # 場所（前の版で作った PR の作業場など）でも消す（残ると部署が窓口の席と見られ、役の本文を受けない）
            copied = {**provision.copied(office, ports.attrs(prov["path"]), attrs), "pid": None}
            provision.mark(prov["path"], repo.source, {**copied, **attrs}, ports.git)
            if not ports.attrs(prov["path"]).get("base"):
                # この部署がメインブランチを知った位置（ブランチを作ったときの origin のメインブランチ）。--land の書き換えの取り合いのゲートが、ここより後に
                # ほかの部署が入れた行を、この部署のブランチが消していないかを見る。--land の後は入れた後のメインブランチに進む
                known = ports.git.rev(repo.source, f"refs/remotes/origin/{ports.default_branch(repo)}")
                if known:
                    provision.mark(prov["path"], repo.source, {"base": known}, ports.git)
            if attrs["lifecycle"] == gitx.PERSISTENT and a.branch and not existed and not ports.unpushed(prov["path"]):
                # always の部署の最初のブランチも、入れたブランチと同じに記録する。タスクごとにブランチを移るので、入れずに移った最初のブランチ（--brief で
                # 立てただけのブランチなど）も手元に残る。先頭が今のままなら、部署が移った後の --land か --clean --apply が消す。
                # 書くのは部署を立てたときだけ（開き直し〔--task の打ち直し・--move〕の先頭には、まだ入れていない commit が載りうる）。
                # 立てたときも、手元にしか無い commit の載ったブランチ（前に入れずに移ったブランチを開き直した）は書かない（消すと commit ごと失う）
                first = {**clean.landed_of(ports.attrs(prov["path"]), strict=True), a.branch: ports.git.rev(prov["path"], "HEAD")}
                provision.mark(prov["path"], repo.source, {clean.LANDED_BRANCHES: json.dumps(first, ensure_ascii=False)}, ports.git)
        except (gitx.GitError, OSError) as e:
            notes.append(f"部署の属性を書けなかった（{e}）。--tree に役・依頼元が出ず、--sync で札を付け直せず、--clean が部署を片付けない")
        row["label"] = pane_label
        settings = ports.department_settings()
        if (the_role or {}).get("settings") or (duty or {}).get("settings"):
            try:
                settings = role.write_settings(ports.git.git_dir(prov["path"]), role.settings_for(the_role, duty))
            except (OSError, TypeError) as e:
                notes.append(f"役 {role_name} と受け持ちの設定を書けなかったので、それらの設定なしで起動する（{e}）")
        got = launch.start_background(row, pane, a.task, settings, _brief_text(brief, caller, account, tail),
                                      ports.term, pause=ports.pause, model=model, effort=effort)
        if got["detail"]:
            notes.append(got["detail"])
        result = got["status"]
        if got["status"] == "sent":
            talk, why = _started(ports, row["account"].get("config_dir"), a.task, prov["path"], pane)
            if talk is None:
                result = "launch_failed"
                notes.append(why)
            else:
                sid = chat.attach_id(talk)
                try:
                    provision.mark(prov["path"], repo.source, {"session": talk["sessionId"], "job": sid}, ports.git)
                except (gitx.GitError, OSError) as e:
                    notes.append(f"会話の id を属性に書けなかった（{e}）。--clean がこの部署を片付けない")
                got = launch.attach(row, pane, sid, ports.term)
                result = "started" if got["status"] == "attached" else got["status"]
                if got["detail"]:
                    notes.append(f"裏の会話 {sid} は始まったが、窓につなげなかった（{got['detail']}）")
                # 表示名と札は、書いた属性を git から読み戻して付ける（--sync と同じ組み立て。名前は launch が付けた）
                written = ports.attrs(prov["path"])
                shown = sync.apply([sync.op(pane, written, many, current_label=pane_label)], ports.term)
                notes += [f"ペインに表示名と札を付けられなかった（{x['detail']}）" for x in shown if x["status"] != "done"]
                if prov.get("workspace"):
                    shown = sync.apply_workspaces([sync.kind_op(prov["workspace"], role.seat(written, info["skills"], shape))], ports.term)
                    notes += [f"作業場に席の印（寿命と会話）を付けられなかった（{x['detail']}）" for x in shown if x["status"] != "done"]
                    notes += _order_company(repo.source, info["skills"], shape, ports)
                route += f"（会話 {sid}）"
    if result == "started" and not existed:
        # 部署を新しく立てた後の合図（会社の形の [[task.after]]）。開き直し（--task の打ち直し・--move）では呼ばない
        after, bad = calls.task_rules(info)
        notes += [f"注記: {b}" for b in bad]
        if after:
            notes += [n for n in [calls.task_later(a, ports, repo.source, prov["path"])] if n]
    print("\n".join(notes + [f"部署 {a.task}  {a.branch}  {account}  {result}"] +
                    ([f"- ペイン {pane}（{pane_label}）、作業場 {prov['path']}、連絡の道: {route}"] if pane else [])))
    return 0 if result == "started" else 1   # 起きなかった（launch_failed・blocked など）を、呼んだ側（--ask・台本）に終了の値で知らせる


# 起動した裏の会話が会話の一覧に出るのを見る回数（1 回ごとに ports.pause）。Windows の `claude --bg` は、裏の会話を受ける
# 仕組み（background service）を起動するのに 2〜3 秒かかり、その間もペインの前のプロセスを見る口（shell_in_front）は戻ったと
# 答える（2026-10-16 に Windows 11 ARM64 の Claude Code 2.1.301 で、打ってから一覧に出るまで 2.7 秒を測った）。1 回だけ
# 見ると、立った会話を見落として launch_failed にし、attach を打たなかった（まっさらな環境での 4 回目の試しの 2）。
STARTED_LOOKS = 20
# `claude --bg` が起動した後にペインへ出す行（「backgrounded · <短い id> · <名前>」）。一覧より先に画面に出ることがある
BACKGROUNDED = re.compile(r"backgrounded\s*·\s*([0-9a-f]{6,})\s*·")


def _started(ports, config_dir, name, path, pane):
    """起動した裏の会話を、そのアカウントの会話の一覧（終わった物も）から、名前と場所で探す。(会話の 1 件, None) か
    (None, 訳)。出るまで STARTED_LOOKS 回まで見直す。見つからなければ、ペインの画面の終わりを訳に添える。"""
    tail = ""
    for look in range(STARTED_LOOKS):
        if look:
            ports.pause()
        try:
            items = ports.list_sessions(config_dir, include_done=True)
        except chat.Error as e:
            return None, f"起動した後に会話の一覧を読めない（{e}）"
        mine = [s for s in items if s.get("name") == name and s.get("cwd") and filex.inside(s["cwd"], path)]
        if mine:
            return max(mine, key=lambda s: s.get("startedAt") or 0), None
        try:
            screen = ports.term.read(pane, 6)
        except term.Error as e:
            screen = f"画面も読めない（{e}）"
        tail = " ".join(screen.split())[-300:]
        shown = BACKGROUNDED.search(screen)
        if shown:   # 画面には起きたと出た: 一覧のその id の会話を使う（名前の字が一覧で違って見えるときも拾う）
            hit = [s for s in items if (s.get("id") or "").startswith(shown.group(1))
                   or (s.get("sessionId") or "").startswith(shown.group(1))]
            if hit:
                return hit[0], None
    return None, f"打ち込んだが、会話の一覧に「{name}」の裏の会話が出ない（{STARTED_LOOKS} 回見た。画面の終わり: {tail}）"


def _company(a, ports):
    """--tree と --sync。herdr の作業場から会社を出し、部署と属性と会社の情報を読んで組み立て（survey_companies）、--sync はその
    組み立てから付け直す（sync_companies）。dispatch の設定は無くてよい。有れば、アカウントごとの会話の一覧で部署の会話のアカウントを
    見て、設定の置き場の会社の情報を読む。"""
    if a.tree == a.sync:
        print("止めた: --tree か --sync のどちらか 1 つを付ける（--json は --tree と一緒に）")
        return 2
    if a.json and not a.tree or a.dry_run and not a.sync:
        print("止めた: --json は --tree と、--dry-run は --sync と一緒にだけ使う")
        return 2
    if a.sync:
        lines, rc = sync_companies(a.config, ports, a.dry_run)
        print("\n".join(lines))
        return rc
    try:
        accounts_, _, companies, settings, notes = survey_companies(a.config, ports, plugins=True)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    calls.annotate(companies, settings, ports.git)
    for d in (d for c in companies for d in c["departments"]):
        d["talk_away"] = orders.talk_away(d, ports)   # 窓は在るのに会話が居ない（「窓 あり」に添える）
    shown = _overview(accounts_, ports)
    if a.json:
        jsonio.dump({"companies": companies, "accounts": shown, "notes": notes}, None)
        return 0
    print("\n".join(notes + tree.lines(companies) + (accounts.overview_lines(shown) if shown else [])))
    return 0


def survey_companies(config_path, ports, only=None, plugins=False):
    """herdr の作業場から会社を出し（tree.roots）、会社ごとに部署（herdr アダプタの worktrees）と属性（git）と会社の情報を読んで
    組み立てる（tree.build）。only を渡せば、その代表の clone の会社だけ。(アカウントの並び, herdr の作業場の並び, 会社の並び,
    設定の置き場, 注記)。plugins が真なら、注記に wiring.setting_notes（使えない版を指す設定など）と limits.expiry_notes
    （Keychain のトークンの期限）も足す（どちらも --tree だけが出す）。herdr を読めなければ term.Error。"""
    notes = []
    cfg, accounts_, path = roster.load_accounts(config_path, notes)
    limits_dir = cfg.limits_dir if cfg else None
    if plugins:
        notes += wiring.setting_notes(os.environ, [config.effective_config_dir(a, os.environ) for a in accounts_], limits_dir)
        notes += limits.expiry_notes(accounts_, os.environ)
    if limits_dir:
        notes += limits.problems(accounts_, os.path.expanduser(limits_dir), time.time())
    sessions_ = {}
    for acc in accounts_:
        try:
            sessions_[acc.name] = ports.list_sessions(acc.config_dir, include_done=True)
        except chat.Error as e:
            notes.append(f"アカウント {acc.name} の会話の一覧を読めないので、そのアカウントの会話を見ない（{e}）")
    panes, workspaces_ = ports.term.panes(), ports.term.workspaces()
    roots = tree.roots(workspaces_, panes, ports.common_of,
                       list(dict.fromkeys(s["cwd"] for items in sessions_.values() for s in items if s.get("cwd"))))
    if only:
        roots = [r for r in roots if os.path.realpath(r) == os.path.realpath(only)]
    settings = os.path.dirname(path)
    companies = roster.companies_of(roots, panes, sessions_, settings, ports, notes)
    for d in (d for c in companies for d in c["departments"]):
        d["tool_place"] = not d["branch"] and tools.is_place(d["path"])   # 機械のツールを走らせる一時の worktree（--tree が「（ブランチ無し）」と分けて出す）
    return accounts_, workspaces_, companies, settings, notes


def _order_company(source, skills, shape, ports):
    """立てた部署の会社の作業場を、仕事の流れの順に並べ直す（sync.flow_order。herdr は新しい作業場を後ろに足すので、always の部署を
    立てたときは前へ動かす）。ほかの会社の作業場は、会社の印を外して渡し、動かさない。並べ直せなかった訳の注記の並び。"""
    root = os.path.realpath(source)
    try:
        listed = [w if w.get("repo_root") and os.path.realpath(w["repo_root"]) == root else {**w, "repo_root": None}
                  for w in ports.term.workspaces()]
    except term.Error as e:
        return [f"作業場を流れの順に並べられなかった（{term.NAME} を読めない: {e}）"]
    def seat_of(path):
        attrs = ports.attrs(path)
        return role.seat(attrs, skills, shape), attrs.get("name")
    done = sync.apply_order(sync.flow_order(listed, seat_of, lambda r: skills), ports.term)
    return [f"作業場を流れの順に並べられなかった（{x['detail']}）" for x in done if x["status"] == "failed"]


def sync_companies(config_path, ports, dry_run=False, only=None):
    """--sync の中身。会社の形の役を部署と本社の属性に写し直し（_sync_roles）、付ける物を決めて（sync.plan）herdr に書く（sync.apply）。
    only を渡せば、その代表の clone の会社だけ（会社の形が替わったときのターンの終わりのフック。shape_hook.py）。(出す行の並び, 終了の値)。"""
    try:
        accounts_, workspaces_, companies, settings, notes = survey_companies(config_path, ports, only)
    except term.Error as e:
        return [f"止めた: {term.NAME} を読めない（{e}）"], 1
    try:
        repos = config.load(config_path, os.environ, missing_ok=True).repos
    except config.ConfigError:
        repos = ()   # 読めない訳は survey_companies が注記に出した。gh のアカウントは会社の形の gh_user だけで決める
    notes += _sync_roles(companies, settings, ports, dry_run, repos)
    ops, why = sync.plan(companies, len(accounts_) > 1)
    ws_ops = sync.workspace_ops(companies, workspaces_)
    moves = sync.flow_order(*_flow_inputs(companies, workspaces_))
    notes += why
    none = [] if ops or ws_ops else ["付け直す部署は無い（属性を持つ部署が無い）"]
    lines = [sync.workspace_line(o) for o in ws_ops] + [_op_line(o) for o in ops] + [sync.order_line(o) for o in moves]
    if dry_run:
        return notes + lines + none, 0
    done = sync.apply_workspaces(ws_ops, ports.term) + sync.apply(ops, ports.term) + sync.apply_order(moves, ports.term)
    return (notes + [f"{line}  {r['status']}" + (f"（{r['detail']}）" if r["detail"] else "") for line, r in zip(lines, done)] + none,
            1 if any(r["status"] != "done" for r in done) else 0)


def _flow_inputs(companies, workspaces_):
    """sync.flow_order に渡す (作業場の並び, 場所 → (席のキー, 部署の名前), ルート → 受け持ちの並び)。会社の並び（tree.build）の部署を使い、並べるのは
    その会社の作業場だけ（ほかの作業場は会社の印を外して渡す。--sync の only で絞った会社のほかは動かさない）。"""
    roots = {os.path.realpath(c["root"]): c for c in companies}
    seats = {os.path.realpath(d["path"]): (d.get("seat"), d["attrs"].get("name")) for c in companies for d in c["departments"] if d.get("path")}
    listed = [w if w.get("repo_root") and os.path.realpath(w["repo_root"]) in roots else {**w, "repo_root": None} for w in workspaces_]
    return (listed, lambda path: seats.get(os.path.realpath(path), (None, None)),
            lambda root: roots[os.path.realpath(root)].get("skills") or [])


def _sync_roles(companies, settings, ports, dry_run, repos=()):
    """会社の形の役を、今いる部署と本社の属性に写し直す（会社の形を変えたら、--sync 1 回で全部の場所に行き渡らせる。--ask・
    --reorg --role を待たない）。属性 company.role が役の前の名前（former_names）なら今の名前に、company.fresh は役の context に（new なら付け、carry なら消す）。
    gh のアカウント（company.gh-user）は、--task と同じ決め方（place_gh_user。repos は dispatch の設定の [[repos]]）の値が在れば、
    役の無い PR の作業場と本社にも書く（PR を開く回と --desk が書く前の版で開いた場所に、抜けたまま残る。タスク 4a8deb）。値が無ければ
    今の値のまま（手で書いた物を消さない）。ツールの一時の場所には書かない。本社の属性が写って残った作業場（tree.copied_from）は、
    PR を開く回が作った作業場にするのと同じく、写しを消してから書く。
    companies の中の属性も書き換え、続く表示がそれを使う。出す行の並び。会社の形に無い役の場所は触らない。--dry-run なら書かずに、
    書く物だけを出す。"""
    out = []
    for c in companies:
        info = tree.read_info(c["root"], settings, ports.git)
        shape = role.load(info["path"], info["text"])
        listed = next((r.gh_user for r in repos if r.source and os.path.realpath(r.source) == os.path.realpath(c["root"])), None)
        gh_user = role.gh_user(listed, shape)[0]   # place_gh_user と同じ決め方（会社の形はここで読んだ物を使う）
        office = next((d["attrs"] for d in c["departments"] if d["head_office"]), {})
        for d in c["departments"]:
            got = shape["roles"].get(role.current(shape, d["attrs"].get("role")))
            changes, why = {}, []
            if got and d["attrs"].get("role") != got["name"]:
                changes["role"] = got["name"]
                why.append(f"company.role {d['attrs'].get('role')} → {got['name']}（役の前の名前を今の名前に）")
            want = role.FRESH if got and got["context"] == role.NEW else None
            if got and (d["attrs"].get("fresh") or None) != want:
                changes["fresh"] = want
                why.append(f"company.fresh {d['attrs'].get('fresh') or '-'} → {want or '（消す）'}（役 {got['name']} の context を写す）")
            if gh_user and d["attrs"].get("gh-user") != gh_user and not d.get("tool_place"):
                here = {} if d["head_office"] else ports.attrs(d["path"])
                if tree.copied_from(office, here):
                    # 本社の属性の写し（id を書く前の版の本社から写った物）の上に gh-user だけを書くと、書いた worktree の id が写しの名前と
                    # 役までこの場所の物に見せ、本社と同じ名前の場所が 2 つになる。PR を開く回が作った作業場にするのと同じく、写しを消して書く
                    gone = provision.copied(office, here, keep=("gh-user",))
                    changes.update(gone)
                    why.append(f"本社から写った属性 {', '.join('company.' + k for k in gone)} を消す")
                changes["gh-user"] = gh_user
                why.append(f"company.gh-user {d['attrs'].get('gh-user') or '-'} → {gh_user}（会話の gh のアカウント）")
            if not changes:
                continue
            line = f"{c['name']} {d['attrs'].get('name') or d['branch'] or d['path']}: " + "、".join(why)
            if not dry_run:
                try:
                    provision.mark(d["path"], c["root"], changes, ports.git)
                except (gitx.GitError, OSError) as e:
                    out.append(f"{line}  書けなかった（{e}）")
                    continue
            d["attrs"] = {k: v for k, v in {**d["attrs"], **changes}.items() if v}
            if "role" in changes:
                d["role"] = changes["role"]   # 写しを消した場所は None
            d["seat"] = role.seat(d["attrs"], info["skills"], shape)
            out.append(line)
    return out


def _op_line(o):
    shown = [f"名前 {o['label']}" if o["label"] else "名前はそのまま", f"表示名 {o['display_agent'] or '-'}",
             f"題名 {o['title'] or '-'}", "札 " + ("、".join(f"{k}={v}" for k, v in o["tokens"].items()) or "-")]
    return f"ペイン {o['pane']}: " + "  ".join(shown)


def _clone_of(cfg, name, ports):
    """--check の --repo が、設定の [[repos]] の名前でも source でもない、git の中のフォルダなら、その代表の clone の repo（[[repos]] の
    物か、無ければ最小の repo。config.repo_at）。そうでなければ None（今までどおり pick_repo で選ぶか止める）。"""
    if not name or not os.path.isdir(os.path.expanduser(name)):
        return None
    try:
        config.pick_repo(cfg, name)
        return None
    except config.ConfigError:
        pass   # 名前でも source でもないので、フォルダから代表の clone を引く
    root = ports.common_of(os.path.expanduser(name))
    return config.repo_at(cfg, root, ports.origin) if root else None


def _check(cfg, ports, task=None, lead=None):
    """--check。task は部署の回の前提だけを確かめるか（省けば、設定に [[repos]] が無いとき）。lead は注記の先頭に置く 1 行。"""
    if task is None:
        task = not cfg.repos
    # 先に要るツールの段（tiers）を点検する。足りなければ、その案内を出して止まる（設計 4.11）。部品が無ければ注記にして、今までの確かめを続ける
    tier_notes = []
    try:
        tiers = ports.tiers(list(dict.fromkeys(a.command for a in cfg.accounts)))
    except tierx.TierError as e:
        # 段の点検を回せないまま「足りない物は無い」と言わない（herdr が動いていなくても通ってしまう）
        print(f"足りない物（要るツールの段の点検を回せない）:\n- {e}")
        return 2
    if tiers is not None and task:
        tiers, no_gh = tierx.without_gh(tiers)
        tier_notes += [f"{line}（部署の回には要らない。PR を開く回と、gh を使う役の部署に要る）" for line in no_gh]
    if tiers is not None and not tiers.get("ok"):
        print("足りない物（要るツールの段の点検。手で入れてから --check を打ち直す）:")
        print("\n".join(tierx.report(tiers)))
        return 2
    problems, notes = ports.preflight(cfg, task=task)
    # origin/HEAD が無い元の clone は、会社の形を作業ツリーから読む（止めずに直し方を出す）
    heads = [n for n in dict.fromkeys(tree.head_note(r.source, ports.git) for r in cfg.repos if r.source) if n]
    notes = list(cfg.notes) + tier_notes + notes + heads
    rent = rentx.missing_note()
    if rent:
        notes.append(rent)
    if lead:
        notes.insert(0, lead)
    elif not cfg.repos:
        notes.insert(0, "設定に [[repos]] が無いので、部署の回（--task・--ask・--land）の前提だけを確かめた"
                        "（PR を開く回も使うなら python3 dispatch.py --init --repo OWNER/NAME --source <代表の clone> で下書きを作る）")
    for acc in cfg.accounts:
        try:
            ports.list_sessions(acc.config_dir)
        except chat.Error as e:
            problems.append(f"アカウント {acc.name}: {e}（開いている会話を読む {chat.LIST_COMMAND} が通らない。{chat.NAME} を新しくする）")
    shown = _overview(cfg.accounts, ports)
    if shown:
        notes += accounts.overview_lines(shown)
    print("\n".join(notes))
    if problems:
        print("足りない物:")
        print("\n".join(f"- {p}" for p in problems))
        return 2
    print("始める前の確かめ: 足りない物は無い")
    return 0


# 代表の clone の、git が追わないファイルのうち、PR ごとの clone へ写す候補（環境変数・手元だけの設定）
LOCAL_FILE = re.compile(r"(^|/)\.env[^/]*$|\.local(\.[^/]+)?$")


def _init(a, ports):
    if not (a.repo and a.source):
        print("止めた: --init には --repo OWNER/NAME と --source <代表の clone> が要る")
        return 2
    path = config.path_of(a.config, os.environ)
    if os.path.exists(path):
        print(f"設定はもうある: {path}（上書きしない。足すなら手で書く）")
        return 1
    source = os.path.abspath(os.path.expanduser(a.source))
    origin = ports.origin(source)
    if origin != a.repo:
        # --check も同じ所（元の clone が、このリポジトリの clone でない）で止まる。書く前に知らせる
        print(f"止めた: --source の {source} は " + (f"origin が {origin} の clone で" if origin else "origin の在る git の clone でなく")
              + f"、--repo の {a.repo} と合わない（--repo に origin の OWNER/NAME を渡すか、そのリポジトリの clone を --source に渡す）")
        return 2
    local = [f for f in ports.git.ignored_files(source) if LOCAL_FILE.search(f)]
    second = os.path.join(os.path.dirname(path), "dispatch-second-prompt.md")
    home = ports.env.get("HOME") or os.path.expanduser("~")
    seen = chat.config_dirs(home)
    q = json.dumps
    lines = [
        "# works の dispatch の設定（--init が書いた下書き）。直したら --check で確かめる。",
        "# フィールドの書き方: works-dispatch の skills/dispatch/references/setup.md の「初めて」と「アカウントの書き方」（前提の訳は docs/prerequisites.md）",
        "",
        "limit_percent = 95                      # 週か 5 時間の使用率がこれに達したアカウントは使わない",
        '# limits_dir = "~/.cache/claude-limits"   # アカウントごとの使用率の控え（<name>.json）。無ければ使用率は見ない',
        "",
        *chat.accounts_draft(seen),
        "",
        "[[repos]]",
        f"repo = {q(a.repo)}",
        f"second_prompt_file = {q(second)}   # 2 ターン目に送る文。空のままだと --check が止める。後ろに /catchup の調べを引き継ぐ一言を足して送る",
        f"source = {q(source)}   # 代表の clone。ブランチごとの worktree はここから作る（置き場は {term.NAME} の worktrees.directory）",
        "copy_files = [   # git が追わない手元だけのファイル。代表の clone で見つかった候補",
        *[f"  {q(f)}," for f in local],
        "]",
        '# copy_from = "<フォルダ>"   # copy_files を写す元。省けば代表の clone から',
        '# gh_user = "<ログイン名>"   # gh の有効なアカウントでこのリポジトリを読めないときだけ',
        "",
    ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    if not os.path.exists(second):
        open(second, "w", encoding="utf-8").close()
    print(f"書いた: {path}")
    print(f"2 ターン目の文: {second}（空。送りたい文を書く）")
    print("次: python3 dispatch.py --check")
    return 0


# 会社の形の下書き（--init-company）。フィールドの読み手は nodes/tree.py（name・description・skills）・nodes/role.py（gh_user・roles）・
# nodes/land.py（land）。名前は herdr の画面で読む物から決めた日本語（持ち主 2026-10-16。会社らしい名前・英語はやめた）:
# 役は 窓口・担当（受け持ちごとに keep）・作業（一度きり）・相談 の 4 つで、[[roles]] に書くのは 担当・作業・窓口（窓口は代表の clone の
# 会話で、組織の決まりを届けるために役の本文を持つ。相談は持ち主が直接話す会話で、会社ごとに要るときに足す）。受け持ちは会社ごとに
# 違うので、例を 1 つだけ <…> の置き字で書く
COMPANY_DRAFT = """# 会社の形: このリポジトリで部署（作業ごとの会話）を立てるときの、会社の名前・役・gh のアカウント・メインブランチへの入れ方。
# 読むのは works-dispatch（--tree・--task・--ask・--deliver・--land と、役を足すフック）。--init-company が書いた下書き。
# 書き方: works-dispatch の skills/dispatch/references/roles.md（役）と references/land.md（メインブランチに入れる）。
# 置き場は 2 つ。リポジトリの中（.claude/company.toml）なら commit すると同じリポジトリを使う人に効く。commit しない物は、
# dispatch の設定の置き場の companies/ に置く（--init-company --local）。両方に在れば、リポジトリの中の物を読む。
# <…> は置き字なので、受け持ちの名前と中身に直す（受け持ちを増やすなら、[[skills]] の項目を写して足す）。
# 役の本文の決まり（ブランチの名前・試験の回し方・メインブランチへの入れ方）は既定の例なので、このリポジトリの決まりに合わせて直す。

name = {name}   # 会社の名前（--tree と --ask の「会社/役」に出る。{term} ではリポジトリの親の作業場の名前になる）
description = {description}   # この会社が受ける仕事
gh_user = {gh_user}   # 部署の会話の gh が使うアカウント{gh_note}
default_role = "作業"   # --task で --role を省いたときの役
desk_role = "窓口"   # 本社で持ち主と話す会話の役（--desk で --role を省いたときの役）
# どの役の部署の会話にも、役の本文の前に足す会社の共通の本文（試験の回し方など、役をまたいで同じ決まり。役ごとに写すと、直すときに
# 全部の役を同時に直す要が出る）。本社の窓口の会話には足さない
# shared_instructions = "<どの部署にも効かせる決まり>"   # 長くなれば、ほかの役の本文と同じく 3 つの引用符で囲んで複数行で書く

# 受け持ち。1 つの受け持ちに担当が always で 1 人つき、担当の部署の名前（{term} の作業場の名前）は受け持ちの name にする。
# 担当の会話の始まりに、部署の名前と同じ name の受け持ちの description が足される。--tree にも出る
[[skills]]
id = "duty"
name = "<受け持ち>"
description = "<受け持ちのフォルダかプラグイン>の直し"
role = "担当"
# model = "sonnet"   # この受け持ちの部署を起動するときの --model（役の model より優先する。省けば役の値、それも無ければアカウントの既定）
# effort = "low"     # この受け持ちの部署を起動するときの --effort（役の effort より優先する。書ける値は役の effort と同じ）
# settings = {{ promptCacheTtl = "5m" }}   # この受け持ちの部署の --settings に、役の [roles.settings] の上から重ねる {chat} の設定
# lifetime = "until-idle"   # この受け持ちの部署の寿命（per-ask・until-idle・always。省けば役の lifetime）。until-idle は頼まれたときに立て、手が空いたら畳む
# rent_or_buy = false   # この受け持ちの部署に借りるか買うかの判断（キャッシュの寿命の前に短い文を送る keepalive と、費用で決める compact）を効かせない（省けば効かせる）

[[skills]]
id = "one-off"
name = "一度きりの作業"
description = "受け持ちの無い一度きりの作業と、担当が並べて進めたい作業を、一時の作業の部署で受ける"
role = "作業"

# 受け持ちで分けるか、役で分けるか: 受け持ち（上の [[skills]]）は、同じフォルダの直しを 1 人の担当の下で順番に進める形。受け持ちの
# model・effort・settings は、部署の名前が受け持ちの name と同じ部署と、「<受け持ち>：<何をするか>」の名前の一度きりの部署に効く。
# 同じ名前の部署は 1 つしか立たないので、受け持ちの名前の部署へのタスクは同時に走らず、1 件ずつ順に進む。
# 一度きりの仕事を並べて走らせ、仕事の種類（レビュー・直し・下調べなど）でモデルや effort を替えたいなら、受け持ちと担当を消し、
# 種類ごとに役を足す（--role で選び、部署の名前は自由に付ける）。例（# を外して使う。役の本文には、下の作業と同じく結果報告と --done まで書く）:
# [[roles]]
# name = "レビュー"   # 読むだけの仕事。判断が要るので opus
# model = "opus"
# effort = "medium"
# instructions = "頼まれた所を読んでレビューする。ファイルを直さず、commit もしない。…"
# deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
# [[roles]]
# name = "写し"       # タスクに書いた機械的な変更だけをする仕事。安いモデルでよい
# model = "sonnet"
# effort = "medium"
# instructions = "タスクに書いた変更だけをする。タスクに無い判断が要る所は変えずに、結果報告の未解決の質問に書く。…"
# deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]

# 役。部署を立てるときに --role で選ぶ（省けば default_role）。instructions は、その役の会話の頭に毎回足す役の本文
# deliver は結果報告する要約の必須の項目。担当と作業はコードの直しなので、差分と試験を返させる（省くと既定の 結論・決め手・未解決の質問・ブランチ
# になり、決め手に原典の URL を求める。調べものの役に向く）
# 「見直し」を足すと、main に入れる前に変更を見せた見直し役と判定（要約の頭書きの [review]）を求め、欠ければ送らない（skills/dispatch/references/deliver.md の「見直しのフィールド」）
# 担当: 受け持ちごとに always で 1 人（lifetime = "always" なので、--persistent を付けなくても always の部署で立つ。片付けで畳まれず、次のタスクを
# 同じ部署で受ける）。context = "new" なので、タスクごとに空の会話で受ける（前のタスクを結果報告し終えていれば、--ask が新しいタスクを打つ前に
# /clear を打つ。always の値打ちは記憶ではなく受け持ちごとの席〔順番を 1 本にする・宛先の名前・決まった窓〕で、前のタスクの記憶は
# 太るうえ、覚えた中身で書き直すと、ほかの部署が入れた行を消す）。引き継ぐなら context = "carry"（省いたときの値）。
# 最初のタスクと一緒に立てるなら --ask {plain}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク>。
# タスク無しで立てるなら --task <受け持ち> --branch <ブランチ> --role 担当 --brief <タスクのファイル>（--task には --brief が要る）
[[roles]]
name = "担当"
instructions = {duty}
deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
lifetime = "always"
context = "new"
# model = "opus"   # 部署を起動するときの --model（省けばアカウントの既定）
# effort = "high"  # 部署を起動するときの --effort（low・medium・high・xhigh・max・ultracode。inherit なら頼んだ会話と同じ。省けば既定）
# deliver_check = "<結果報告の検査のコマンド>"   # --deliver が部署の作業場のルートで走らせ、0 以外で終われば送らない（省けば検査しない）
# 部署の会話にだけ効かせる {chat} の設定（--settings で渡す。要らないプラグインを切るなどもここ）。
# autoMode.allow は、自動の権限の判定（auto mode の classifier）の組み込みの拒否への例外を文で書く（"$defaults" で組み込みの
# 決まりを残す）。--land はメインブランチへ fast-forward するので「Merge Without Review」として止められることがある。人のレビューの代わりに
# 会社の形の [land] のゲートを通す決まりであることを書いて、止めないようにする（https://code.claude.com/docs/en/auto-mode-config）
[roles.settings]
autoMode = {{ allow = ["$defaults", {land_allow}] }}
permissions = {{ deny = ["AskUserQuestion", "EnterWorktree"] }}   # 部署の画面は誰も見ていないので画面で問わせない。作業場からも出さない
# enabledPlugins = {{ "<プラグイン>@<マーケットプレイス>" = false }}

# 作業: 一度きりの作業をする一時の部署（タスクごとに立ち、結果報告して --done を打つと、そのターンの終わりに畳まれる）。
# --done は、ブランチがメインブランチに入っていない部署を断る（commit の無い部署は入っているとみなす）。[land] が none の会社で
# 入れるのが人なら、断られた部署は --done を打たずに止まり、入った後に窓口が --retire で畳む（本文にそう書いてある）
[[roles]]
name = "作業"
instructions = {work}
deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
[roles.settings]
autoMode = {{ allow = ["$defaults", {land_allow}] }}
permissions = {{ deny = ["AskUserQuestion", "EnterWorktree"] }}   # 部署の画面は誰も見ていないので画面で問わせない。作業場からも出さない

# 相談: 持ち主が直接話して考えを詰める会話。要る会社だけ # を外して足す。always で、話の流れを引き継ぐ（context は省いて carry）
# [[roles]]
# name = "相談"
# instructions = "持ち主と話して考えを詰める。決まったことはタスクに書き直して窓口に渡す。"
# lifetime = "always"

# 窓口: 持ち主と話してタスクを配る、代表の clone の会話（部署ではない）。部署に頼む会話は、最初から本社（代表の clone）で起動して
# --desk で窓口にする（ほかの clone の会話から頼むと、タスクの本文とその結果報告はその clone の受信箱に置かれる。後で窓口を本社に移しても、
# その clone から頼んだタスクが全部結果報告されるまでは、その clone を消さない。消すと、まだ届いていない結果報告の置き場が無くなる）。
# 窓口の会話から --desk を打つと、この役の本文が次の会話の始まりから足される（組織の決まりを窓口に届けるため。コメントの決まりは、どの会話にも届かない）。本文を替えると、会話を引き継いで
# いる部署と窓口にも、次のターンの頭に今の本文が足される
# 役の名前を替えるときは、前の名前を former_names = ["<前の名前>"] に書く（前の名前で宛てたタスクと、前の名前を持つ部署が今の役に当たる）
[[roles]]
name = "窓口"
instructions = {desk}

# 部署の成果をメインブランチに入れる決まり（--land）。none は何もしない（入れるのは人）。
# pr はメインブランチへの PR を出して止まる。ff-after-ci はゲート（gate。CI のブランチの形か check）が緑ならメインブランチを fast-forward する。
# none 以外にしたら、担当と作業の本文の「push し」を「--land <自分の部署の名前> でメインブランチに入れ」に替える
[land]
mode = "none"
# gate = "check"
# check = "<手元の検証のコマンド>"

# 組織の決まり（この会社の作り方。部署の会話には届かないので、部署に守らせることは役の本文にも書く）
# - 役は 4 つ: 窓口（持ち主と話してタスクを配る、本社の会話。--desk で名付ける）・担当（受け持ちごとに always で 1 人）・作業（一度きりの
#   作業をする一時の部署）・相談（持ち主が直接話して考えを詰める会話。要る会社だけ [[roles]] に足す）。同じ受け持ちの直しは担当の
#   下で順番に進むので、同じファイルの取り合いにならない。
# - 名前は日本語で、{term} の画面で読んで分かる短い言葉にする。担当の部署の名前は受け持ちの名前（例: 「<受け持ち>」）、作業の部署の
#   名前は「<受け持ち>：<何をするか>」（作業場の名前になるので 12 字くらいまで）。会社の名前は {term} の親の作業場にだけ出るので、
#   部署の名前には付けない。
# - ブランチの名前は英小文字とハイフンにする（git と GitHub の URL で崩れないため）。直しは fix/…、足すものは feat/…、調べや下書きは work/…。
# - 担当へのタスクは部署の名前で宛てる（--ask <受け持ち>。部署の名前は役より先に当たる）。担当がまだ居ない受け持ちは
#   --ask {plain}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク> で、最初のタスクと一緒に立てる。頼んだ部署が依頼元になり、結果報告はそこに返る。
# - 担当の受け持ちの中の作業は、担当に頼む（窓口が作業に直に頼まない。同じファイルを 2 つの部署が触ると、後から入れた方が前の変更を消す）。
# - 結果報告の後に判断が要ることが出たら、画面に書いて止まらず、もう一度結果報告のコマンド（--deliver に --again を付ける）で返す（画面にだけ書いた問いは届かない）。
"""
# 役の本文の共通の終わり。組織の決まりのうち、部署が守ることを部署の会話に届ける（コメントは部署に届かない）
DRAFT_RETURN = ("完了したら作業のブランチに push し、要約を結果報告のコマンド（--deliver）で依頼元に返す。結果報告の後に判断が要ることが出たら、"
                "画面に書いて止まらず、もう一度結果報告のコマンドで返す（--again を付ける。画面にだけ書いた問いは依頼元に届かない）。")
DRAFT_BRANCH = "ブランチの名前は英小文字とハイフンにし、直しは fix/…、足すものは feat/…、調べや下書きは work/… にする。"
# 自動の権限の判定への例外（役の settings の autoMode.allow）。--land は、ゲートを通した後にメインブランチを fast-forward して push する
DRAFT_LAND_ALLOW = ("この部署が works-dispatch の --land（dispatch.py --land <自分の部署の名前>）で自分のブランチをメインブランチに入れること。"
                    "メインブランチへの取り込みは、人のレビューの代わりに、会社の形（.claude/company.toml）の [land] のゲートを通してから"
                    "fast-forward する決まりで、持ち主がこの会社の部署に許している。")
# 自動の権限の判定に止められたときの手。打ち直しで判定を回り込まず、窓口に入れてもらう
DRAFT_DENIED = ("--land が自動の権限の判定（auto mode）に止められたら、打ち直さず、窓口に --land <部署の名前> を打って入れてほしいと"
                "--ask <会社の名前> で依頼し、その番号を結果報告の未解決の質問の担当者に書いて返す（未解決の質問に書くだけでは窓口に届かない）。")
# commit に足す物の決まり。git add -A は、試験や検証が作った生成物（__pycache__ など。.gitignore の無いリポジトリ）までメインブランチに入れる
DRAFT_COMMIT = "commit に足すのは自分が触ったファイルだけにする（git add -A や git add . をしない）。"
DRAFT_DUTY = ("受け持ちを keep で預かる。自分の受け持ちは部署の名前で決まる。keep なので、作業場は同じまま、タスクごとに git fetch origin "
              "してから origin の既定のブランチからブランチを切って作業する。" + DRAFT_BRANCH + "ブランチを切った後、触るファイルをメインブランチから読み直してから"
              "書く（前のタスクで覚えた中身で書かない。覚えた中身で書くと、ほかの部署が入れた変更を消してしまう）。" + DRAFT_COMMIT + "並べて進めたい作業は作業に頼む"
              "（--ask {company}/作業 に --task <受け持ち>：<何をするか> --branch <ブランチ> を添える）。試験は触った所の物だけを回す。"
              + DRAFT_RETURN + DRAFT_DENIED + "受け持ちの外のファイルを変える必要が出たら、その受け持ちの担当に部署の名前で頼む（--ask <受け持ち>）。")
# 畳む部署の畳み方。書かないと、結果報告した部署が会話を残したまま並び続ける（2026-10-19 の works-factory の会社で、持ち主が指摘して足した）
DRAFT_DONE = ("結果報告し、ブランチがメインブランチに入ったら（commit の無いタスクなら結果報告の後に）、--done を打ってターンを終える。--done が"
              "「ブランチがメインブランチに入っていない」と断れば、git fetch origin してから打ち直し、それでも断れば --done を打たずに止まる"
              "（ブランチがメインブランチに入った後に窓口が --retire で畳む）。")
DRAFT_WORK = ("一度きりの作業をする。頼まれた所を直す。" + DRAFT_BRANCH + DRAFT_COMMIT + "試験は触った所の物だけを回す。" + DRAFT_RETURN
              + DRAFT_DENIED + DRAFT_DONE)
DRAFT_DESK = ("持ち主と話し、仕事をタスクに変えて部署に配る。自分ではファイルを直さない。受け持ちの中の仕事は、その担当に部署の名前で頼む"
              "（--ask <受け持ち>）。担当がまだ居ない受け持ちは --ask {company}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク> で立てる。"
              "受け持ちの無い一度きりの作業だけを作業に頼む（--ask {company}/作業 --task <受け持ち>：<何をするか> --branch <ブランチ>）。"
              "担当の受け持ちの中の作業を、作業に直に頼まない（同じファイルを 2 つの部署が触ると、後から入れた方が前の変更を消す）。"
              + DRAFT_BRANCH + "担当と作業は、メインブランチに入れる決まり（会社の形の [land]）が none でなければ、自分で --land してメインブランチに入れてから"
              "結果報告する（窓口から頼まなくてよい）。担当や作業が「--land が自動の権限の判定に止められた」と返したら、窓口から "
              "--land <部署の名前> を打って入れる。結果報告は要約を読んで持ち主に伝える。結果報告の後も残っている部署（--clean の一覧に出る）は、"
              "ブランチがメインブランチに入っていれば --retire <部署の名前> で畳む。")


def _draft_gh_user(ports, candidates):
    """下書きに書く gh_user と、その行の注記（1 行）。candidates は (アカウント, 注記) の先に試す並び（設定の [[repos]] の gh_user・origin の
    持ち主）で、鍵を `gh auth token --user` で取り出せる最初の物を書く（部署の会話は gh_user の鍵をそれで取り出す。origin の持ち主が組織なら
    取り出せないので飛ばす）。どれも取り出せなければ gh の今のアカウント。それも読めないか鍵を取り出せない（鍵を GH_TOKEN で渡している人など）
    なら書かず (None, 訳)。注記は TOML の 1 行の注記の中に置くので、gh の誤りの文は 1 行に畳む（複数行のまま入れると、2 行目が # の外に
    出て TOML が壊れる）。2026-10-19 に works-factory の会社で、gh の今のアカウント（会社の仕事のアカウント）が入り、リポジトリの持ち主の
    アカウントに手で直した。"""
    def one_line(e):
        return " ".join(str(e).split())[:160]
    for user, note in candidates:
        if not user:
            continue
        try:
            ports.gh.env_for(user, dict(ports.env))
        except ghx.GhError:
            continue   # 鍵を取り出せない候補（組織の名前など）は書けないので次へ。どれも駄目なら下の今のアカウントの訳を注記に出す
        return user, note
    try:
        user = ports.gh.login()
    except ghx.GhError as e:
        return None, f"。gh の今のアカウントを読めなかったので書かない（{one_line(e)}）。書かなければ、その人の今の gh の設定で動く"
    try:
        ports.gh.env_for(user, dict(ports.env))
    except ghx.GhError as e:
        return None, (f"。gh の今のアカウント {user} の鍵を gh auth token --user で取り出せないので書かない（GH_TOKEN で鍵を渡している"
                      f"ときなど。{one_line(e)}）。書かなければ、その人の今の gh の設定で動く")
    return user, ("（--init-company を打った時の gh の今のアカウント。リポジトリの持ち主のアカウントと違うなら直す）"
                  if any(u for u, _ in candidates) else "（--init-company を打った時の gh の今のアカウント）")


def _init_company(a, ports, cwd):
    """--init-company。会社の形の下書きを、リポジトリの中の .claude/company.toml（--local なら設定の置き場の companies/）に書く。
    在れば上書きしない。commit はしない（するかは利用者が決める）。"""
    place = os.path.expanduser(a.repo) if a.repo else cwd
    root = ports.common_of(place) if os.path.isdir(place) else None
    if not root:
        print(f"止めた: {place} が git のリポジトリでない（--repo に代表の clone のパスを渡すか、その clone の中から打つ）")
        return 2
    settings = os.path.dirname(config.path_of(a.config, os.environ))
    path = tree.settings_info_path(settings, root) if a.local else os.path.join(root, *tree.INFO_FILE)
    if os.path.exists(path):
        print(f"会社の形はもうある: {path}（上書きしない）")
        return 1
    other = os.path.join(root, *tree.INFO_FILE) if a.local else tree.settings_info_path(settings, root)
    # 会社の名前は origin の OWNER/NAME の NAME（clone のフォルダの名前は、同じリポジトリの 2 つ目の clone で works-factory-co のように
    # 違う）。gh_user は設定の [[repos]] の gh_user、次に origin の持ち主を先に試す（2026-10-19 の works-factory の会社で両方を手で直した）
    origin = ports.origin(root) or ""
    owner, _, repo_name = origin.partition("/")
    try:
        configured = config.repo_at(config.load(a.config, os.environ, missing_ok=True), root, ports.origin).gh_user
    except config.ConfigError:
        configured = None   # 設定が読めなくても下書きは書ける（--check が設定の誤りを出す）。gh_user は origin の持ち主から先を試す
    gh_user, gh_note = _draft_gh_user(ports, [(configured, "（dispatch の設定の [[repos]] の gh_user）"),
                                              (owner if repo_name else None, "（origin のリポジトリの持ち主のアカウント）")])
    def q(v):
        return json.dumps(v, ensure_ascii=False)   # TOML の基本の文字列と同じ書き方
    company = repo_name or os.path.basename(os.path.normpath(root))
    text = COMPANY_DRAFT.format(term=term.NAME, chat=chat.NAME, name=q(company), description=q("<この会社が受ける仕事を 1 行で>"), gh_user=q(gh_user or ""),
                                gh_note=gh_note, plain=" ".join(company.split()), duty=q(DRAFT_DUTY.format(company=company)),
                                work=q(DRAFT_WORK), desk=q(DRAFT_DESK.format(company=company)),
                                land_allow=q(DRAFT_LAND_ALLOW))
    if not gh_user:
        text = text.replace('gh_user = ""', '# gh_user = "<ログイン名>"')
    tomllib.loads(text)   # 下書きは必ず TOML として読める形にする（読めなければ書かずに例外で止める。作り手の誤り）
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"書いた: {path}")
    if os.path.exists(other):
        print(f"注意: {other} にも会社の形が在る。読むのはリポジトリの中の物（origin の既定のブランチに commit された物が先）")
    where = "commit しない置き場に書いた。" if a.local else ""
    print(f"{where}名前・説明と、<…> の置き字（受け持ちの名前と中身）・役の本文を直す"
          + ("" if a.local else "。同じリポジトリを使う人にも効かせるなら commit する（commit しないなら --init-company --local で設定の置き場に書く）"))
    return 0


def _department_rows(cfg, repo, ports, found, notes, assume_stopped=()):
    """部署（--task が立てた worktree）の片付けの候補（clean.departments）。会話は全アカウントの一覧（終わった物も）で引く。
    メインブランチは origin の既定のブランチの手元の控え。ブランチが入ったかは orders.landed で見る（マージ済みの PR も入ったとみなす）。
    読めなければ、部署は並べない（消さない側に倒す）。assume_stopped の会話の id
    （sessionId か短い id）は、止まった物とみなす（--retire が、止める前に会話のほかに残す訳が無いかを見る）。"""
    try:
        listed = {acc.name: (acc, ports.list_sessions(acc.config_dir, include_done=True)) for acc in cfg.accounts}
        main = ports.default_branch(repo)
    except (chat.Error, ghx.GhError, gitx.GitError) as e:
        notes.append(f"部署の片付けを飛ばした（会話の一覧か既定のブランチを読めない: {e}）")
        return []

    def entry(acc, s):
        return {**s, "config_dir": acc.config_dir, **({"state": "stopped"} if {s.get("sessionId"), s.get("id")} & set(assume_stopped) else {})}

    def session_of(attrs, path):
        if attrs.get("session"):
            return next((entry(acc, s) for acc, items in listed.values() for s in items if s.get("sessionId") == attrs["session"]), None)
        # 長い id（company.session）が無い部署は、短い id（company.job。会話の一覧の id）で引く。job は前の裏の会話のまま残りうるので、
        # 部署の場所でほかの会話が動いていればそちらを返す（動いているとみなして畳まない）
        here = [entry(acc, s) for acc, items in listed.values() for s in items
                if s.get("cwd") and os.path.realpath(s["cwd"]) == os.path.realpath(path)]
        live = [s for s in here if not clean.ended(s)]
        return next(iter(live), None) or next((s for s in here if s.get("id") == attrs.get("job")), None)

    def queued(path):
        common, place = ports.git.common_dir(path), ports.git.git_dir(path)
        return bool(common and place and wake.queued(deliver.inbox_of(common), place))

    merged, into = {}, {}

    def landed(path):   # gh に問うことがあるので、部署の場所ごとに 1 度だけ
        if path not in merged:
            merged[path] = orders.landed(path, main, ports.attrs(path), ports.git, ports.gh)
        return merged[path]

    def kept_on_github(path):
        # マージ済みの PR に入った commit は GitHub に残る。メインブランチでなく、ほかの部署のブランチへ squash で入った PR も
        # 同じ（その先は not_merged として --retire が origin のマージ先を確かめる。タスク番号 bc8c0b）
        if landed(path):
            return True
        if path not in into:
            into[path] = bool(orders.merged_into(path, ports.attrs(path), ports.git, ports.gh))
        return into[path]

    def waiting(path, attrs):   # この部署が頼んで返事の来ていないタスク（--done が断るのと同じ見方。タスク番号 e7bbd1・d70b23）
        common = ports.git.common_dir(path)
        return orders.asked_open(deliver.inbox_of(common), attrs, ports.git.toplevel(path) or path) if common else []

    return clean.departments(found, ports.attrs, session_of, ports.is_clean,
                             lambda path: ports.unpushed(path, landed=lambda: kept_on_github(path)), landed, ports.head_sha,
                             source=repo.source, queued=queued, waiting=waiting)


DEPT_REASONS = {"persistent": "always の部署は畳まない", "running": "会話がまだ動いている", "dirty": "未コミットの変更が有る", "unpushed": "手元にしか無い commit か stash が有る",
                "not_merged": "ブランチがメインブランチに入っていない", "no_branch": "ブランチに乗っていない",
                "queued": "順番待ちにタスクが在る（待ち受けが渡す次のタスクを済ませてから畳む。会話が止まっていれば --nudge <部署> で戻す）",
                "open_ask": "受けたタスクをまだ結果報告していない（会話が止まっていれば --nudge <部署> で戻す）",
                "waiting": "この部署が頼んだ返事がまだ来ていない（返事を待たずに畳むなら --retire <部署>。返事は受信箱に届き、--todo で追える）"}


def _running_note(d, attrs, ports):
    """会話がまだ動いているので残す部署の訳に足す、段取りが止めるかを決める手がかり。返事を待つ部署（waiting）には待つタスク番号を足す
    （ほかの訳の部署には足さない）。"""
    if d["reason"] == "waiting":
        return f"。タスク番号 {'・'.join(d['waiting'])}"
    if d["reason"] != "running":
        return ""
    if attrs.get(wake.RETIRE_KEPT):
        return f"。終わりの印で畳もうとして残った: {attrs[wake.RETIRE_KEPT]}"
    if attrs.get(wake.FINISHED):
        return f"。終わりの印が有る（ターンの終わりに畳む。裏の処理が残れば、終わるか {wake.RETIRE_GRACE // 60} 分たってから畳む）"
    name = d["name"] or d["branch"]
    got = orders.leftover(d["path"], attrs, ports.git, ports.gh)
    if got is None:
        return ""
    if got[0] == "waiting":
        return f"。タスクは結果報告済みで、この部署が頼んだ返事を待っている（タスク番号 {'・'.join(got[1])}）"
    if got[0] == "handed":
        return (f"。タスクは結果報告済みだが、ブランチがメインブランチに入っていない。この部署がタスクを受けてから出したタスクの答えがまだ出ていない"
                f"（タスク番号 {'・'.join(got[1])}。--todo で追える。入れる手を預けたのでなければ --land {name}）")
    if got[0] == "unlanded":
        try:
            # 入れ先のブランチの先頭は GitHub が作った commit（マージの commit など）で手元に無いことがあるので、取ってから比べる
            parked = retire.parked_on(d["path"], d["pr_head"], d["branch"], ports.git, fetch=True,
                                      merged=orders.merged_into(d["path"], attrs, ports.git, ports.gh))
        except gitx.GitError:
            parked = None   # origin を読めなければ、入れ損ねの訳のまま出す
        if parked == got[1]:
            return (f"。タスクは結果報告済みで、部署の先頭は origin の {parked} に入っている（手元の origin/{parked} の控えが古い。"
                    f"git fetch origin で揃う）。畳むなら --retire {name}")
        if parked:
            return (f"。タスクは結果報告済みで、部署の先頭は origin の {parked} に入っている（{got[1]} へはまだ）。"
                    + (f"入れるなら --land {name}。" if parked == d["branch"] else "") + f"入れずに畳むなら --retire {name}（push は要らない）")
        return (f"。タスクは結果報告済みだが、ブランチがメインブランチ（origin/{got[1]}）に入っていない（入れ損ねか、入れる手を待っている。消すと成果を失う）。"
                f"入れるなら --land {name}。入れずに畳むなら（タスクを中止したときなど）、ブランチを origin に push してから --retire {name}"
                "（ブランチは origin に残る）")
    return f"。タスクは結果報告済みで、終わりの印（--done）が無い。止めて畳むなら --retire {name}"


def _tool_places(repo, ports, apply):
    """機械のツールを走らせる一時の worktree（tools.place）を並べ、apply なら作った処理がもう居ない物を消す（tools.sweep。ツールを走らせる
    たびにも消す。未コミットの変更と、どのブランチにも無い先頭の commit は、消す前に tools.KEPT_REF の下に残す）。(消せなかった数, 消せる物が在ったか)。"""
    listed = [e for e in ports.git.listed_worktrees(repo.source) if tools.is_place(e["path"])]
    stale = set(tools.leftovers(listed))
    for e in listed:
        if e["path"] not in stale and (e["locked"] or "").startswith(tools.OWNER):
            print(f"ツールの一時の場所 {e['path']}  残す（ツールが走っている）")
            continue
        got = tools.judge(e, ports.git, repo.source)
        if e["path"] not in stale:
            # 鍵が無い（前の版が作った）か、ほかの訳の鍵: 走っているかを確かめられないので消さない。手で消すときも commit を失わない手順を添える
            print(f"ツールの一時の場所 {e['path']}  残す（" + ("鍵が無い" if e["locked"] is None else f"鍵の訳が「{e['locked']}」")
                  + "。ツールが走っているかもしれないので消さない。走っていなければ"
                  + ("、未コミットの変更が在るので中を見てから" if got["dirty"] else "")
                  + (f"、先に git -C {repo.source} update-ref {tools.KEPT_REF}{got['keep']} {got['keep']} で先頭の commit を残してから"
                     if got["keep"] else "")
                  + f" git -C {repo.source} worktree remove -f -f {e['path']} で消す）")
            continue
        print(f"ツールの一時の場所 {e['path']}  消せる（作った処理がもう居ない" + (
            f"。未コミットの変更を commit にして {tools.KEPT_REF} の下に残してから消す" if got["dirty"] else
            f"。どのブランチにも無い先頭の commit を {tools.KEPT_REF}{got['keep']} に残してから消す" if got["keep"] else "") + "）")
    removable = bool(stale)
    if not apply or not removable:
        return 0, removable
    done, bad = tools.sweep(repo.source, ports.git)
    for got in done:
        print(f"ツールの一時の場所 {got['path']} 消した" + (
            f"（未コミットの変更を {tools.KEPT_REF}{got['keep']} に残した。中身は git -C {repo.source} show --stat {got['keep']} で見る）"
            if got["dirty"] else f"（先頭の commit を {tools.KEPT_REF}{got['keep']} に残した）" if got["keep"] else ""))
    for path, _, why in bad:
        print(f"ツールの一時の場所 {path} 消せなかった: {why}")
    return len(bad), True


AGENT_REASONS = {"locked": "鍵が掛かっている（サブエージェントが最初の走りの途中か、人が掛けた）", "session": "会話の作業フォルダがその中",
                 "dirty": "未コミットの変更か git に足していないファイルが有る",
                 "unpushed": "メインブランチに入っていない commit（rebase・cherry-pick で同じ差分が入った commit は入ったとみなす）か、merge の commit か、"
                             "そのブランチの上の stash が有る",
                 "recent": f"{clean.AGENT_IDLE_MIN} 分の内に触った（再開したサブエージェントが使っているかもしれない）"}


def _agent_places(repo, ports, apply, cwds, notes):
    """Claude Code のサブエージェントの作業場（<元の clone>/.claude/worktrees/agent-*）を並べ、apply なら変更もメインブランチに入っていない
    commit も無い物を消す（clean.agent_rows・clean.remove_agent。rebase・cherry-pick で同じ差分が入った commit は入ったとみなす。gitx.applied_in）。(消せなかった数, 消せる物が在ったか, 並べた数)。メインブランチを読めなければ、
    並べずに注記を足す。"""
    listed = [e for e in ports.git.listed_worktrees(repo.source) if clean.is_agent_place(e["path"], repo.source)]
    if not listed:
        return 0, False, 0
    try:
        main = f"origin/{ports.default_branch(repo)}"
    except (ghx.GhError, gitx.GitError) as e:
        notes.append(f"サブエージェントの作業場の片付けを飛ばした（既定のブランチを読めない: {e}）")
        return 0, False, 0
    rows = clean.agent_rows(listed, repo.source, cwds, ports.is_clean, ports.stashed,
                            lambda path, sha: ports.applied_in(path, sha, main), lambda path: clean.touched_at(path, ports.git),
                            ports.now())
    for r in rows:
        print(f"サブエージェントの作業場 {r['path']}  " + ("消せる" if r["removable"] else f"残す（{AGENT_REASONS[r['reason']]}）"))
    removable = any(r["removable"] for r in rows)
    if not apply:
        return 0, removable, len(rows)
    failed = 0
    for r in (r for r in rows if r["removable"]):
        got = clean.remove_agent(r, repo.source, ports.git)
        print(f"サブエージェントの作業場 {r['path']} {'消した' if got['removed'] else '消せなかった'}"
              + (f": {got['detail']}" if got["detail"] else ""))
        failed += not got["removed"]
    return failed, removable, len(rows)


def _boards_note(path, ports):
    """消せる場所に graphloops の盤面が在れば、写す先を添える注記（無ければ空の字）。"""
    got = clean.boards_of(path, ports.git)
    return f"（graphloops の盤面は {got[1]} に写してから消す）" if got else ""


def _prune_kept(repo, ports):
    """--clean --apply のたびに、会話の一時の置き場の写し（共通の .git の company/kept-tmp）の古い物と上限を超えた分を消す（clean.prune_kept。
    前の版は写すときにしか消さず、部署を畳まない間は期限を過ぎた写しが残った）。消した数を 1 行出す（0 なら出さない）。
    1 日より新しい写しは上限の超えでは消さない（同じ回に畳んだ部署の写しは、claude rm の後に残るただ 1 つの写しなので）。"""
    common = ports.git.common_dir(repo.source)
    if not common:
        return
    kept = os.path.join(common, *clean.KEPT_TMP)
    now = ports.now()
    fresh = tuple(p for t, p in clean.kept_entries(kept) if now - t < 86400)
    gone = clean.prune_kept(kept, now, keep=fresh)
    if gone:
        print(f"一時の置き場の写し {kept} の古い物か上限（{clean.KEPT_LIMIT // (1024 * 1024)} MiB）を超えた分を {gone} つ消した"
              f"（{clean.KEPT_DAYS} 日より古い物と、合計が上限を超えた分の 1 日より古い物）")


def _clean(cfg, repo, apply, ports):
    try:
        listed = {acc.name: ports.list_sessions(acc.config_dir) for acc in cfg.accounts}
        found = ports.places(repo)
    except (chat.Error, term.Error) as e:
        print(f"止めた: {e}（開いている会話か元の clone の worktree を読めないので、何も消さない）")
        return 1
    notes = []
    depts = _department_rows(cfg, repo, ports, found, notes)
    dept_paths = {os.path.realpath(d["path"]) for d in depts}
    swept = landing.sweep_branches(repo, ports, found, apply)
    for d in depts:
        kept = len(clean.tmp_entries(chat.job_tmp(d["config_dir"], d["session"], ports.account_env))) if d["removable"] and d["session"] else 0
        print(f"部署 {d['name'] or '-'} {d['branch'] or '（ブランチ無し）'}  {d['state']}  "
              + (("消せる" + (f"（会話の一時の置き場の {kept} 件は、共通の .git の company/kept-tmp/ に写してから消す）" if kept else "")
                  + _boards_note(d["path"], ports))
                 if d["removable"] else f"残す（{DEPT_REASONS[d['reason']]}{_running_note(d, ports.attrs(d['path']), ports)}）"))
    if notes or swept:
        print("\n".join(notes + swept))
    failed, stale = _tool_places(repo, ports, apply)
    cwds = {s.get("cwd") for items in listed.values() for s in items if s.get("cwd")}
    agent_notes = []
    agent_failed, agents, agent_count = _agent_places(repo, ports, apply, cwds, agent_notes)
    if agent_notes:
        print("\n".join(agent_notes))
    failed += agent_failed
    if apply:
        for d in (d for d in depts if d["removable"]):
            got = clean.retire(d, repo.source, provision.label(repo, d["branch"]), ports.term, ports.git, chat, ports.account_env)
            print(f"部署 {d['name'] or '-'} {'消した' if got['removed'] else '消せなかった'}" + (f": {got['detail']}" if got["detail"] else ""))
            failed += not got["removed"]
        _prune_kept(repo, ports)
    found = [p for p in found if os.path.realpath(p.get("path") or "") not in dept_paths and not tools.is_place(p.get("path"))
             and not clean.is_agent_place(p.get("path"), repo.source)]
    removable = stale or agents or any(d["removable"] for d in depts)
    # 設定の [[repos]] に無い会社: PR の作業場は見ない（PR の状態を GitHub に問うのは、PR を開く回に使うリポジトリだけ）
    known = any(os.path.realpath(r.source) == os.path.realpath(repo.source) for r in cfg.repos)
    rows = _candidates(repo, ports, found, cwds, _changed(repo)) if known else []
    if not rows:
        if not depts and not agent_count:
            print(f"元の clone {repo.source} の worktree は無い" if known else
                  f"元の clone {repo.source} に部署は無い（設定の [[repos]] に無いので、PR の作業場は見ない）")
        if not apply and removable:
            print("消すには --clean --apply を付けて打ち直す")
        return 1 if failed else 0
    for r in rows:
        mark = ("消せる" + _boards_note(r["path"], ports)) if r["removable"] else f"残す（{r['reason']}{': ' + ', '.join(r['files']) if r['files'] else ''}）"
        print(f"{_where(r)}  {r['state'] or '-'}  {mark}")
    if not apply:
        if removable or any(r["removable"] for r in rows):
            print("消すには --clean --apply を付けて打ち直す")
        return 0
    for r in (r for r in rows if r["removable"]):
        got = clean.remove(r, repo.source, provision.label(repo, r["branch"]), ports.term, ports.git)
        print(f"{_where(r)} {'消した' if got['removed'] else '消せなかった'}" + (f": {got['detail']}" if got["detail"] else ""))
        failed += not got["removed"]
    return 1 if failed else 0


if __name__ == "__main__":
    # 前の版の置き場のパスで打たれたら、今入っている版で打ち直す（installed.py）
    hopped = installed.hop(__file__, sys.argv[1:])
    sys.exit(main() if hopped is None else hopped)
