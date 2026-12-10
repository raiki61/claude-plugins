"""一覧の回（引数なしの dispatch と --due）で、部署の作業場を扱う部品。catchups.py（PR と issue を開く回）が呼ぶ。

- 部署の作業場を並べる（department_worktrees・department_past）。
- 自分の番でなくなった PR の部署の窓を閉じる（step_back_departments）。
- 返していない人のスレッドが残る部署の PR を、その部署に --ask で頼む（ask_departments）。
- 結果報告して main に入ったのに終わりの印（--done）の無い畳む部署を片付ける（fold_departments・fold_company）。
- 部署の窓が開いているのに会話が居ない場所を調べる（talk_away_places）。

PR の部署に送った控え（部署の属性。sent_of・sent_marks。OPEN_ONLY の印も）と、場所の下の会話を選ぶ（sessions_at）は
catchups.py・catchup_tidy.py と共に使う。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。
"""

import argparse
import contextlib
import io
import os

import cleans
import config
import convos
import deptstart
import endings
import filex
import ghx
import gitx
import orders
import retire
import says
import shapes
import deliver_target
import unstick
import wakenames
import wakequeue
from nodes import clean, deliver, launch, provision, tree, wake
from ports import chat, chat_talk, term


def sessions_at(items, path):
    """会話の並びのうち、その場所かその下を作業フォルダにする物。"""
    return [s for s in items if s.get("cwd") and filex.inside(s["cwd"], path)]


# PR の部署に /catchup を送った控え（部署の属性 company.<名前>。部署と一緒に消える）。送った時刻（エポック秒）・その時の作業場の head・
# 送った回（LISTING か OPEN_ONLY。--pr・--issue で送った物は書かない）。2026-12-10 に dispatch-sent.json から移した（控えを部署の属性
# 1 つに寄せる。タスク 1ff462 の足し 2b4d94）
SENT_AT, SENT_HEAD, SENT_VIA = "sent-at", "sent-head", "sent-via"
LISTING = "listing"   # 一覧の回で送った
OPEN_ONLY = "open_only"   # --open-only で開いただけで、/catchup を送っていない（持ち主が手で打つ）
# 作業の部署の PR に、返していない人のスレッドを頼んだ控え（その部署の属性）。頼んだ時刻とタスク番号
REVIEW_AT, REVIEW_ASK = "review-asked-at", "review-ask"


def sent_of(attrs):
    """PR の部署の属性から、送った控え {at, head, listed, open_only}。送っていなければ at が None。listed は一覧の回で送った印、
    open_only は --open-only で開いた印（at と head は開いた時の物）。"""
    attrs = attrs or {}
    try:
        at = float(attrs[SENT_AT]) if attrs.get(SENT_AT) else None
    except ValueError:
        at = None
    via = attrs.get(SENT_VIA)
    return {"at": at, "head": attrs.get(SENT_HEAD) or None, "listed": via == LISTING, "open_only": via == OPEN_ONLY}


def sent_marks(at, head, via=None):
    """送った控えとして部署の属性に書く物（provision.mark に渡す）。via が None なら送った回の印を消す。"""
    return {SENT_AT: repr(float(at)), SENT_HEAD: head, SENT_VIA: via}


def review_of(attrs):
    """作業の部署に返していないスレッドを頼んだ控え {at, ask}。頼んでいなければ None。"""
    try:
        return {"at": float(attrs[REVIEW_AT]), "ask": attrs.get(REVIEW_ASK)} if (attrs or {}).get(REVIEW_AT) else None
    except ValueError:
        return None


def talk_away_places(ports, places, listed):
    """部署の場所の並びのうち、herdr の窓は開いているのに会話が居ない（convos.talk_away）物の、ブランチ → (結果報告していないタスク番号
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
        if convos.talk_away({"panes": mine, "state": tree.session_state(talk)}, ports):
            # 結果報告していないタスクと回答待ち（--wait）かは、--tree・--nudge と同じ分類（unstick.dept_state）の答えを読む
            # （回答待ちのタスクは結果報告を促さない）。順番待ちの止まりは見ない（窓に会話が居ない部署の言葉だけ）ので、seen は talk_away だけ
            _, state = unstick.dept_state({"attrs": attrs}, {"talk_away": True})
            out[p["branch"]] = (state["task"], state["waiting"]) if state["task"] else None
    return out


def department_worktrees(places, ports, source, opened=False):
    """worktree の並びのうち、作業の部署の作業場（属性 company.role を持つ linked worktree。元の clone は除く）の (場所, 部署の名前) の並び。
    PR の部署（開いた印 company.opened の在る部署。prdept.open_pr）は、opened が真のときだけ並べ、偽なら作業の部署だけ（一覧の回が
    PR と同じ道で開き・送り直し・片付けるので、作業の部署として脇へ置かない）。
    ブランチに居ない作業場は、消えかけ（prunable。フォルダが無い）でない物だけ（前に開いていたブランチを reflog から読むため）。"""
    out = []
    for p in places:
        if (not p.get("linked") or os.path.realpath(p["path"]) == os.path.realpath(source)
                or not p.get("branch") and p.get("prunable")):
            continue
        attrs = ports.attrs(p["path"])
        if attrs.get("role") and bool(attrs.get(wakenames.OPENED)) == opened:
            out.append((p, attrs.get("name") or p.get("branch") or p["path"]))
    return out


def department_past(rows, places, ports):
    """部署の作業場が前に開いていたブランチ（HEAD の reflog。gitx.visited_branches）→ (部署の名前, 部署の場所)。今どれかの worktree が
    開いているブランチは除く（部署が今開いている物はその部署の今のブランチの側、ほかの worktree の物はその場所の物）。2 つ以上の部署が
    開いたブランチは、最後に居た部署の物。部署は 1 本のタスクの中で PR を出すたびに同じ作業場でブランチを替えることがあり、今のブランチ
    だけで見分けると、前に出した PR を部署の物でない PR として開き、部署がそのブランチに戻れなくなった（git は 1 つのブランチを 2 つの
    worktree で開かせない。2026-11-02 に guided-resolver の部署「設計書の書き直し」の #2362・#2365。タスク 759276）。
    rows は department_worktrees の値、places は worktree の並び。"""
    taken = {p.get("branch") for p in places}
    best = {}
    for p, name in rows:
        if p.get("prunable"):   # フォルダの無い作業場は reflog も読めない
            continue
        for b, at in ports.visited(p["path"]).items():
            if b not in taken and (b not in best or at > best[b][0]):
                best[b] = (at, name, p)
    return {b: (name, p) for b, (_, name, p) in best.items()}


def step_back_departments(cfg, repo, ports, dry_run, places, names, turn_numbers, limited):
    """自分の番でなくなった開いている PR の部署の作業場（herdr の窓）を閉じる（一覧の回だけ）。places は部署の場所（department_worktrees のうちブランチを
    開いている物）、names は {ブランチ: 部署の名前}、turn_numbers は自分の番に居る部署の PR の番号。部署の裏の会話・worktree・ブランチは
    残す（--retire しない。レビューの指摘を、事情を知った同じ会話へ --ask で回すため。次の --ask が作業場を開き直す: convos.revive）。
    閉じるのは、窓が開いていて、部署の場所の会話がどれも手すきか止まっていて、受けたタスクを結果報告し終え、順番待ちにタスクが無く、未コミットの
    変更もローカルにしか無い commit・stash も無いときだけ（2026-10-29 に guided-resolver で、相手の番の PR の部署の窓が 8 つ開いたまま残った。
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
        line = _step_back_one(repo, ports, dry_run, p, names, turn_numbers, limited, listed)
        if line:
            out.append(line)
    return out


def _step_back_one(repo, ports, dry_run, p, names, turn_numbers, limited, listed):
    """step_back_departments の部署 1 つ分。報告の 1 行（触らない部署は None）。"""
    path, where = p["path"], f"部署「{names[p['branch']]}」"
    try:
        got = ports.pr_for_branch(repo, p["branch"])
    except clean.Unknown as e:
        return f"{where}: ブランチの PR を読めないので窓を残した（{e}）"
    if not got or got.get("state") != "OPEN" or got["number"] in turn_numbers:
        return None
    where = f"#{got['number']} {where}"
    if got["number"] in limited:
        return f"{where}: 自分の番でないと出たが、whose-turn が材料を取り切れなかった（走査の上限に当たった）ので窓を残した"
    why = _department_busy(ports, path, sessions_at(listed, path))
    if why:
        return f"{where}: 自分の番でない PR だが、{why}ので窓を残した"
    return _close_department_window(repo, ports, dry_run, p, names, where)


def _close_department_window(repo, ports, dry_run, p, names, where):
    """閉じてよい部署の窓を、ペインを確かめて閉じる。報告の 1 行。"""
    path = p["path"]
    try:
        panes = [x["pane_id"] for x in ports.term.panes() if x.get("workspace_id") == p["workspace"]]
        other = [x for x in panes if not ports.term.shell_in_front(x)
                 and not any(" attach " in f" {c} " for c in ports.term.foreground(x))]
    except term.Error as e:
        return f"{where}: 自分の番でない PR だが、窓のペインを読めないので残した（{e}）"
    if other:
        return f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(other)} の前で attach の画面でない物が動いているので残した"
    if dry_run:
        return f"{where}: 自分の番でない PR なので、部署の窓を閉じる（会話と worktree は残す）"
    stuck = [x for x in panes if not launch.to_shell(x, ports.term, ports.pause)]
    if stuck:
        return f"{where}: 自分の番でない PR だが、窓のペイン {', '.join(stuck)} の attach の画面をシェルに戻せないので残した"
    rel = clean.release(repo.source, path, ports.term)
    return f"{where}: " + (f"自分の番でない PR だが、部署の窓を閉じられなかった（{rel['detail']}）" if rel["status"] == "close_failed" else
                           f"自分の番でない PR だが、部署の窓は {term.NAME} にもう開いていなかった" if rel["status"] == "none" else
                           f"自分の番でない PR なので、部署の窓を閉じた（会話と worktree は残した。"
                           + (f"続きは --say '{names[p['branch']]}' で知らせるか、次の一覧の回が開き直す）" if ports.attrs(path).get(wakenames.OPENED) else
                              f"返しは --ask '{names[p['branch']]}' で回す）"))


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
    （askboss.lent_boss。結果報告は窓口の待ち受けに届き、窓口が持ち主へ渡す）。(終了の値, タスク番号, --ask の出す行)。"""
    ask_id = deliver.new_id(ports.now())
    ns = argparse.Namespace(**{**vars(a), "ask": name, "text": _review_text(p), "brief": None, "task": None, "branch": None,
                               "role": None, "persistent": False, "ask_id": ask_id, "forward": False, "dry_run": False,
                               "title": f"PR #{p['number']} の返していないスレッド", "from_boss": {"boss": None}})
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        rc = orders.ask(ns, ports, repo.source, deptstart._task)
    return rc, ask_id, [x for x in said.getvalue().splitlines() if x.strip()]


def _dept_activity(ports, repo, p, rec):
    """PR p の、前に頼んだ後の発言（rec は送った控え）。頼んだことが無ければ None、読めなければその誤りの字。"""
    if not rec:
        return None
    try:
        return ports.activity(repo, p["number"])
    except ghx.GhError as e:
        return str(e)


def ask_departments(a, repo, ports, owed, places):
    """返していない人のスレッドが残る部署の PR（owed。(PR, 部署の名前) の並び）を、_dept_review が頼むとした物だけ部署に頼む。
    頼んだらその部署の属性に頼んだ時刻とタスク番号を書く（review_of）。試し打ち（--dry-run）なら頼まずに、頼む物を言う。返すのは報告の頭に置く行。"""
    if not owed:
        return []
    paths = {x["branch"]: x["path"] for x in places}
    out = []
    for p, name, gone in owed:
        try:
            attrs = ports.attrs(paths[p["head"]]) if p["head"] in paths else {}
        except (gitx.GitError, OSError) as e:
            out.append(f"#{p['number']}: 部署「{name}」の属性を読めないので頼まない（{e}）")
            continue
        rec = review_of(attrs)
        act = _dept_activity(ports, repo, p, rec)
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
        try:
            provision.mark(paths[p["head"]], repo.source, {REVIEW_AT: repr(float(at)), REVIEW_ASK: ask_id}, ports.git)
        except (KeyError, gitx.GitError, OSError) as e:
            out.append(f"#{p['number']}: 部署に頼んだ控えを属性に書けなかった（{e}）。部署が結果報告した後の回で、同じタスクをもう一度積む")
    return out


def fold_departments(a, cfg, repo, ports, places, names):
    """結果報告し終えてブランチが main に入ったのに、終わりの印（--done）の無い畳む部署（endings.leftover が finish）を片付ける（一覧の回だけ）。
    PR で入れる会社では、部署は結果報告して PR のマージを待ちながらターンを終えるので、持ち主がマージしても部署にターンが来ず、--done を
    打つきっかけが無い（2026-11-01 に guided-resolver で残った。持ち主の決め: タスク番号 0d6927）。会話を再開させると、手が空いて時間が経った会話は
    キャッシュが切れていて文脈を全部読み直すので、機械で決められる部署は会話を再開させずに畳む:
    - 会話が手すきか止まっていて、--done の断る条件（endings.leftover と _department_busy: 結果報告していないタスク・回答待ち・順番待ち・
      未コミットの変更・ローカルにしか無い commit か stash・main に入っていない）に当たらず、窓の入力フィールドが見えて打ちかけの字が無く、
      同じ場所にほかの会話が無く、最初の結果報告より後に人がその会話へ文を打っていない（endings.talked_since。--done の印が人の文で外れるのと同じ守り）なら、
      --retire と同じ手で畳む。
    - 結果報告の後に人が打った・会話の記録で見分けられないときだけ、--say と同じ道で短い合図（endings.fold_line）を 1 本送り、印を打つかは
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
        except (OSError, gitx.GitError, ghx.GhError, chat.Error, term.Error, deliver_target.DeliverError) as e:
            # 1 つの部署で読めない・書けない物が在っても、一覧の回のほかの報告と、ほかの部署の片付けは止めない
            line = f"部署「{names.get(p.get('branch'), p['path'])}」: 畳むかを決める途中で止めた。触っていない所は残した（{e}）"
        if line:
            out.append(line)
    return out


def fold_company(a, ports, root):
    """--due の回の、会社（代表の clone root）の部署の片付け（fold_departments。一覧の回と同じ決まり）。報告の行。引数なしの dispatch は
    人が打つときにしか走らないので、終わりの印を打てずに止まった部署（2026-11-28 に my_notes の部署がディスクの満杯で --done に失敗した）を、
    タスクと結果報告のたびに裏で走る --due でも拾う。"""
    cfg = config.load(a.config, os.environ, missing_ok=True)
    repo = shapes._department_repo(cfg, root, ports, root)
    found = ports.places(repo)
    depts = {x["branch"]: name for x, name in department_worktrees(found, ports, repo.source) if x.get("branch")}
    return fold_departments(a, cfg, repo, ports, [p for p in found if p.get("branch") in depts], depts)


def _fold_one(a, repo, ports, p, names, listed, dirs):
    """fold_departments の部署 1 つ分。報告の 1 行（触らない部署は None）。"""
    path = p["path"]
    try:
        attrs = ports.attrs(path)
        got = endings.leftover(path, attrs, ports.git, ports.gh)
    except (gitx.GitError, ghx.GhError, OSError) as e:
        return f"部署「{names.get(p.get('branch'), path)}」: 終わりの印が要るかを読めないので触らない（{e}）"
    if got is None or got[0] not in ("finish", "unlanded"):
        return None
    landing = _fold_landing(got, p, attrs, ports, names)
    if not isinstance(landing, tuple):
        return landing
    fold = _Fold(a, repo, ports, p, attrs, *landing)
    why = fold.blocker(listed)
    if why:
        return f"{fold.where}: 結果報告済みで {fold.landed_at}が、{why}ので今回は畳まない"
    talked = fold.talked(dirs)
    return fold.retire() if talked is False else fold.signal(talked)


def _fold_landing(got, p, attrs, ports, names):
    """main に入った訳の組 (landed_at, landed_and, into)。畳まない部署は報告の行か None を返す。"""
    path = p["path"]
    landed_at, landed_and, into = "main に入った", "main に入り", None
    if got[0] == "unlanded":
        # ほかの部署のブランチへ積み重ねた PR が squash で入った部署は、先頭がどのブランチの祖先にもならず、メインブランチにも入らない
        # （2026-11-01、guided-resolver の #2280。タスク番号 bc8c0b）。PR のマージ先が origin に在れば成果はそこに残るので、main に入った
        # 部署と同じに扱う。マージ済みの PR の無い部署は、PR のレビューか --land を待つので何も出さない
        merged = endings.merged_into(path, attrs, ports.git, ports.gh)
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
    return landed_at, landed_and, into


class _Fold:
    """畳む部署 1 つ分の値（作業場・属性・main に入った訳）と、畳む手の段。"""

    def __init__(self, a, repo, ports, p, attrs, landed_at, landed_and, into):
        self.a, self.repo, self.ports, self.p, self.attrs = a, repo, ports, p, attrs
        self.landed_at, self.landed_and, self.into = landed_at, landed_and, into
        self.path = p["path"]
        self.name, self.ask = attrs.get("name") or p["branch"], attrs["ask"]
        self.where = f"部署「{self.name}」（タスク番号 {self.ask}）"

    def blocker(self, listed):
        """畳まない訳（ローカルの作業・入力中・ほかの会話）。無ければ空。"""
        attrs, ports, path = self.attrs, self.ports, self.path
        mine = sessions_at(listed, path)
        other = [s.get("sessionId") or "?" for s in mine if not attrs.get("session") or s.get("sessionId") != attrs["session"]]
        # ブランチは main か、マージ済みの PR のマージ先に入っている。マージの後に head のブランチが消えた PR の commit をローカルの作業と数えない
        return (_department_busy(ports, path, mine, landed=lambda: True) or _typing(ports, self.p.get("workspace"))
                or (other and f"同じ場所に部署の会話のほかの会話（{', '.join(other)}）が開いている"))

    def talked(self, dirs):
        """結果報告の後に人が会話に打ったか（None は見分けられない）。"""
        attrs, ports, path = self.attrs, self.ports, self.path
        talked = None
        if attrs.get("session") and dirs.get(attrs.get("account")):
            since = endings.delivered_at([deliver.inbox_of(ports.git.common_dir(path)), attrs.get("boss-inbox")], self.ask, path)
            if since is not None:
                talked = endings.talked_since(os.path.join(chat_talk.talk_dir(dirs[attrs["account"]], path, ports.account_env),
                                                          f"{attrs['session']}.jsonl"), since)
        return talked

    def retire(self):
        """人が打っていない部署を、会話を再開させずに畳む（--retire と同じ手）。報告の 1 行。"""
        a, repo, ports, path, where, name, ask = self.a, self.repo, self.ports, self.path, self.where, self.name, self.ask
        if self.attrs.get(endings.FOLD_TRIED) == ask:
            # 前の回に --retire の手が断った（訳は --clean の一覧とログの retired の行）。回ごとにログへ同じ行を足さない
            return f"{where}: 結果報告済みで {self.landed_at}が、前の回に畳もうとして残した（訳は --clean の一覧）。畳むなら --retire '{name}'"
        if a.dry_run:
            return f"{where}: 結果報告済みで {self.landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳む（--retire と同じ手）"
        rc, said = _quiet(retire.retire, argparse.Namespace(**{**vars(a), "retire": name}), ports, repo.source,
                          cleans._department_rows, cleans.DEPT_REASONS)
        if rc == 0:
            return f"{where}: 結果報告済みで {self.landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳んだ"
        try:
            if os.path.isdir(path):
                provision.mark(path, repo.source, {endings.FOLD_TRIED: ask}, ports.git)
        except (gitx.GitError, OSError) as e:
            said += f"。試した印を書けなかったので、次の回にまた試す（{e}）"
        return f"{where}: 会話を再開させずに畳もうとしたが残した（{said}）"

    def signal(self, talked):
        """人が打った・見分けられない部署へ、畳んでよいかの合図を送る。報告の 1 行。"""
        a, repo, ports, path, where, name, ask = self.a, self.repo, self.ports, self.path, self.where, self.name, self.ask
        landed_at = self.landed_at
        reason = "結果報告の後に人がこの会話に打った" if talked else "結果報告の後に人が打ったかを会話の記録から見分けられない"
        if self.into:
            # 部署の --done はメインブランチに入っていないブランチを断るので、合図を送っても部署は印を打てない
            return f"{where}: 結果報告済みで {landed_at}が、{reason}ので畳まない（畳むなら --retire '{name}'）"
        if self.attrs.get(endings.FOLD_TOLD) == ask:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図は送り済みで、部署の --done を待つ（畳むなら --retire '{name}'）"
        if a.dry_run:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}ので、畳んでよいかの合図を 1 行送る（印を打つかは部署が決める）"
        rc, said = _quiet(says.say, argparse.Namespace(**{**vars(a), "say": name, "text": endings.fold_line(ask), "brief": None,
                                                            "from_name": "dispatch"}), ports, repo.source)
        if rc != 0:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図を送れなかった（{said}）"
        try:
            provision.mark(path, repo.source, {endings.FOLD_TOLD: ask}, ports.git)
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
            if typed is None:   # 字を受けられる形でない画面（確かめの画面など）。打ちかけが無いと言い切れないので畳まない（unstick.restart_quiet と同じ）
                return f"窓 {x} の入力フィールドが見えない"
            if typed:
                return f"窓 {x} の入力フィールドに打ちかけの字が在る"
    except term.Error as e:
        return f"窓を読めない（{e}）"
    return None


def _department_busy(ports, path, mine, landed=None):
    """部署の窓を閉じない訳（無ければ None）。mine はその場所の会話の一覧の行。landed（引数なしで呼ぶ関数）が真を返せば、remote の
    どのブランチにも無い commit をローカルの作業と数えない（gitx.unpushed。マージの後に head のブランチが消えた PR の部署。--done と同じ）。"""
    if any(s.get("state") == "blocked" or (s.get("status") or s.get("state")) not in ("idle",) + clean.DONE for s in mine):
        return "会話が作業中か回答待ち"
    attrs = ports.attrs(path)
    if attrs.get("ask") and attrs.get("delivered") != attrs["ask"]:
        return f"結果報告していないタスク（タスク番号 {attrs['ask']}）が在る"
    common, place = ports.git.common_dir(path), ports.git.git_dir(path)
    if not (common and place) or wakequeue.queued(deliver.inbox_of(common), place):
        return "順番待ちにタスクが在るか、順番待ちを読めない"
    if not ports.is_clean(path):
        return "未コミットの変更が有る"
    rec = sent_of(attrs)
    # PR の部署の HEAD が /catchup を送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物（ローカルで
    # 積んだ物でない）なので、そのブランチの stash だけを見る（送り直しの catchup_tidy.local_work と同じ見分け）
    if (ports.stashed(path, ports.branch(path)) if rec["head"] and ports.head_sha(path) == rec["head"]
            else ports.unpushed(path, landed=landed)):
        return "ローカルにしか無い commit か stash が有る"
    return None
