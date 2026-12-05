#!/usr/bin/env python3
"""依頼と結果報告の流れ（会社の形の設計 4.5・4.10 の 3・9.2）。入口の dispatch.py --ask・--deliver と、プラグインの Stop フックから呼ぶ。

dispatch.py の流れの続きで、ノード（nodes/deliver.py ほか）を呼ぶ順をここが持つ。ほかの部署と dispatch.py を同時に直すので、
ぶつかりを減らすために別のファイルにした。

--ask <宛先>（ask）: 頼む会話の場所から、宛先の部署を「会社/役」か部署の名前か会社の名前（その会社の窓口）で決め（deliver.find_target。会社は herdr に開いている
リポジトリ。tree と同じ読み方）、タスクの本文を頼む側の受信箱に置き、宛先の部署に知らせる。宛先（「会社/部署の名前」）の待ち受けが
居れば、宛先の会社の受信箱のログに知らせの 1 行を足し、待ち受けが会話を再開させる（nodes/wake.py）。立っている部署へのタスクは
いつも順番待ちに積み、待ち受けが居なければ、窓に打たずに部署の会話を attach で戻すか裏で起動し直して、始まりの待ち受けに渡させる
（queue_ask）。宛先の部署が立っていなければ、--task と同じ道（dispatch._task）で
立て、最初の文でタスクを渡す。宛先の部署の属性に、受けたタスク（company.ask）と依頼元（company.boss・boss-account・boss-session・
boss-pane・boss-inbox）を書く。依頼元の名前は、頼んだ場所の名前（company.name。place_name）か、会話の一覧の名前。--forward を添えれば、打った部署か窓口が受けているタスクを、このタスクで回したとして閉じる（forwarded。
回した先はログにだけ書き、依頼元の会話は起動しない）。

--deliver <要約のファイル>（deliver）: 部署の場所から、要約の項目がそろっているかを確かめ（欠けていれば送らずに欠けた項目を返す）、
役に結果報告の検査（会社の形の deliver_check）が在れば走らせ（0 以外で終われば送らずに検査の出力を返す。deliver.gate）、
依頼元の受信箱に置き、依頼元（「依頼元の会社/company.boss」。引けなければ company.boss-session の会話）の待ち受けが居ればその
ログに知らせの 1 行を足す。居なければ、窓に打たずに依頼元の会話の宛先へログの知らせを置き、--say と同じに待ち受けに渡させる
（asker_route・post_to_asker）。属性に結果報告済み（company.delivered）を書く。
--for <タスク番号> を添えれば、--forward で回して閉じたタスクの依頼元（ログの forwarded の行）か、cause 付きの --ask で回した子のタスクの
元のタスクの依頼元（元のタスクの kind ask の行）へ返し、今受けているタスクは閉じない。

`python3 orders.py stop`（stop_hook）: プラグインの Stop フック。部署でない場所では何もしない。
"""

import argparse
import contextlib
import datetime
import io
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from ports import chat, term  # noqa: E402
    import windows  # noqa: E402
    import config  # noqa: E402
    import filex  # noqa: E402
    import ghx  # noqa: E402
    import gitx  # noqa: E402
    import todo  # noqa: E402
    from nodes import deliver, handover, land, launch, provision, role, sync, tools, tree, wake  # noqa: E402
    from taskcore import ledger, remind  # noqa: E402
    from taskcore import goal as G  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # Stop のフックはどの会話の終わりにも走るので、古い Python（tomllib の無い 3.10 以前）でも traceback を出さず、短い言葉で
    # 知らせて会話を止めない（終了の値 1 は、Claude Code が会話を止めない誤りとして stderr を見せる）。ターンごとに出さず、
    # 会話ごとに 1 回だけ出す（hooks/run-python.sh の --once と同じ。会話の id はフックの入力から読む）
    try:
        _sid = (json.loads(sys.stdin.read() or "{}") or {}).get("session_id") or "none"
    except ValueError:
        _sid = "none"
    _mark = pathlib.Path(tempfile.gettempdir()) / f"works-dispatch-no-python-{_sid}"
    if _mark.exists():
        sys.exit(0)
    try:
        _mark.touch()
    except OSError:
        pass
    print(f"works-dispatch: 止まる前のフックを動かせない（Python 3.11 以上が要る: {_e}）", file=sys.stderr)
    sys.exit(1)

DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")
# 部署に「この字で返せ」と渡す dispatch.py の起動コマンド。今動いている Python で、パスは / 区切りで引用符を付ける
# （Windows の Claude Code の Bash のツールは Git Bash で、\ と空白のパスがそのままでは崩れ、python3 が無いこともある）
RUN = " ".join(shlex.quote(pathlib.Path(x).as_posix()) for x in (sys.executable, DISPATCH_PY))


def own_version():
    """この works-dispatch の版（plugin.json の version）。読めなければ None。ゲート（deliver_check・ask_check）に JSON の version で渡し、
    会社の側の台本が版の下限を確かめられるようにする（古い版は知らないフィールドを読み飛ばすので、会社の形に下限を書いても止まらない。3c9a61）。"""
    try:
        return json.loads((pathlib.Path(__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json")
                          .read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None

for _s in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def load_accounts(config_path, notes):
    """dispatch の設定を読む。(設定か None, アカウントの並び, 設定のパス)。読めなければ既定のアカウント 1 つとして見て、設定のファイルが
    在れば読めない訳を notes に足す（survey と dispatch.survey_companies の読み方）。"""
    path = config.path_of(config_path, os.environ)
    try:
        cfg = config.load(config_path, os.environ, missing_ok=True)
    except config.ConfigError as e:
        if os.path.exists(path):
            notes.append(f"dispatch の設定を読めないので、既定のアカウント 1 つとして見る（{e}）")
        return None, (config.Account("default", chat.COMMAND),), path
    return cfg, cfg.accounts, path


def survey(config_path, ports):
    """herdr に開いている会社と部署を読む（dispatch.survey_companies と同じ読み方）。(設定か None, アカウントの並び, 会話の一覧, ペイン,
    会社の並び, 設定の置き場, 注記)。herdr を読めなければ term.Error。"""
    notes = []
    cfg, accounts_, path = load_accounts(config_path, notes)
    sessions_ = {}
    for acc in accounts_:
        try:
            sessions_[acc.name] = ports.list_sessions(acc.config_dir, include_done=True)
        except chat.Error as e:
            notes.append(f"アカウント {acc.name} の会話の一覧を読めないので、そのアカウントの会話を見ない（{e}）")
            continue
        odd = chat.unknown_values(sessions_[acc.name])
        if odd:
            notes.append(f"アカウント {acc.name} の会話の一覧（{chat.LIST_COMMAND}）に、読み方を知らない値がある: "
                         f"{', '.join(f'{k} が {n} 件' for k, n in sorted(odd.items()))}（claudex.py の KNOWN_STATUS・KNOWN_STATE と読む所を見直す）")
    panes = ports.term.panes()
    roots = tree.roots(ports.term.workspaces(), panes, ports.common_of,
                       list(dict.fromkeys(s["cwd"] for items in sessions_.values() for s in items if s.get("cwd"))))
    settings = os.path.dirname(path)
    companies = companies_of(roots, panes, sessions_, settings, ports, notes)
    return cfg, accounts_, sessions_, panes, companies, settings, notes


def companies_of(roots, panes, sessions_, settings, ports, notes):
    """会社のルートの並び（tree.roots）から、会社ごとの部署を組み立てる（tree.build）。worktree を並べられない会社は部署を空にし、
    訳を notes に足す（survey と dispatch.survey_companies が同じ読み方をする）。"""
    places_of = {}
    for root in roots:
        try:
            places_of[root] = ports.term.worktrees(root)
        except term.Error as e:
            places_of[root] = []
            notes.append(f"{root}: worktree を並べられない（{e}）")
    return tree.build(roots, places_of, panes, ports.attrs, lambda root: tree.read_info(root, settings, ports.git), sessions_)


def account_of(dept, accounts_):
    """部署の属性のアカウント（company.account）の設定。無ければ、アカウントが 1 つだけならそれ、ほかは None。"""
    return next((x for x in accounts_ if x.name == dept["attrs"].get("account")), accounts_[0] if len(accounts_) == 1 else None)


def current_role(settings, g=gitx):
    """find_target に渡す (会社, 役の名前) → 今の役の名前（その会社の形の former_names）。会社ごとに 1 度だけ読む。"""
    shapes = {}

    def current(company, name):
        if company["root"] not in shapes:
            info = tree.read_info(company["root"], settings, g)
            shapes[company["root"]] = role.load(info["path"], info["text"])
        return role.current(shapes[company["root"]], name)
    return current


def shape_role(root, settings, name, g=gitx):
    """会社の形（--task と同じ読み方。root が None なら無い）からその役の項目と、会社の形の注記（読み方の注記と形の誤り）。"""
    info = tree.read_info(root, settings, g) if root else {"path": None, "text": None, "notes": []}
    shape = role.load(info["path"], info["text"])
    return shape["roles"].get(role.current(shape, name)), info["notes"] + shape["problems"]


def gate_keys(the_role, what):
    """役の項目に知らない鍵か外した鍵（role.load の odd）が有れば、その役の --deliver・--ask を止める訳。無ければ None。
    その役の結果報告とタスクのゲート（deliver_check・holders・ask_check・ask_holders）の鍵を書き間違えたか、鍵が版で消えたかもしれず、
    黙って通すと検査を緩めるため（Kubernetes のフィールドの検査の Strict に当たる。ゲートを持たない表は注記だけ）。"""
    odd = (the_role or {}).get("odd")
    if not odd:
        return None
    return (f"役「{the_role['name']}」の会社の形に、この版の読まない鍵 {'・'.join(odd)} があるので{what}（ゲートの鍵の書き間違いか、"
            f"版で消えた鍵なら、検査をせずに通してしまうため）。会社の形の役の鍵を直してメインブランチに入れるか、works-dispatch の版を"
            f"会社の形に合わせてから打ち直す")


# タスクごとに空の会話で受ける部署の属性の値と、それを写す役の context の値（ask の中では role が役の名前の字なので、ここで写す）
FRESH, NEW = role.FRESH, role.NEW

# 落ちた部署の会話を attach で戻した後、窓に会話が出るのを見る回数（1 回ごとに ports.pause）
REVIVE_LOOKS = 20


FALLEN = tree.FALLEN   # 会話の一覧の状態のうち、会話が落ちている物
# attach の画面が終わったときに Claude Code がペインに出す行（「Session cb2d81c3 has exited.」。2.1.301 で見た）
EXITED = re.compile(r"Session \S+ has exited\.")

# 依頼元の属性の鍵と、ログの行の依頼元（forwarded の行の boss・cause_boss）の鍵
BOSS_KEYS = deliver.BOSS_KEYS
BOSS_FIELDS = dict(zip(BOSS_KEYS, ("name", "session", "account", "pane", "inbox")))


def inbox_company(inbox, settings, g=gitx):
    """受信箱の在る会社の名前（宛先の「会社/名前」の会社。待ち受けと同じ読み方）。"""
    root = gitx.root_of(deliver.common_of_inbox(inbox))
    return tree.company_name(root, tree.read_info(root, settings, g))


def listener(inbox, company_name, name):
    """宛先「会社/名前」の待ち受けの (宛先, 印)。名前が無いか、待ち受けが居なければ (宛先か None, None)。"""
    if not (inbox and company_name and name):
        return None, None
    to = wake.address(company_name, name)
    return to, wake.listening(inbox, to)


def resting_listener(inbox, company_name, entry, ports):
    """会話の一覧の 1 件 entry の依頼元の会話が、ターンの途中（status が busy か waiting。chat.MID_TURN）で待ち受けが止まっているだけなら、ターンの終わりに
    張り直す待ち受けが受ける宛先の並び（wake_hook.plan と同じ作り方）。ほかは []。見るのは、会話の作業フォルダに待ち受けの居た跡
    （wake.has_history）が在り、その場所の属性の会話がこの会話であること（plan は属性の会話でない会話には待ち受けを張らない。本社の
    窓口でないほかの会話のタスクを、窓口の待ち受けに宛てない）。跡の無い場所はフックの無い前の版の会話で、--deliver は asker_route の宛先にログの知らせを置く（窓には打たない）。"""
    cwd = (entry or {}).get("cwd")
    if not (inbox and company_name and cwd and entry.get("status") in chat.MID_TURN):
        return []
    place = ports.git.git_dir(cwd)
    if not (place and wake.has_history(inbox, place)):
        return []
    attrs = ports.attrs(cwd) or {}
    if not attrs.get("role") or attrs.get("session") != entry.get("sessionId"):
        return []
    return wake.addresses(company_name, attrs, gitx.former_names(attrs))


def place_name(here, sid, ports):
    """頼んだ場所の名前（属性 company.name）か None。窓口と部署の待ち受けはこの名前で宛先を受ける（wake_hook.plan）ので、依頼元の
    名前に会話の一覧の名前より先に使う（一覧の名前は替わりうる。段取りが会話の名前 my-notes-d7 で依頼し、結果報告が待ち受けに届かず
    窓に打ち込まれた。my_notes のタスク 20261017-032608-18b5f5）。本社（代表の clone）は持ち主のほかの会話も居るので、--desk が書いた
    会話（company.session）か、その会話の処理（company.pid）の中から頼んだときだけ。窓口が /clear で会話を空にすると会話の id が
    替わり、待ち受けが company.session を書き直すまでの間は id が合わない（その間のタスクが会話の一覧の名前 my-notes-d7 で依頼元を
    書き、結果報告が窓に直に打ち込まれ続けた。my_notes のタスク 20261017-054115-5bc0b0）ので、処理でも見る（wake_hook.plan と同じ見分け方）。"""
    attrs = ports.attrs(here)
    if not attrs.get("role") or not attrs.get("name"):
        return None
    place, common = ports.git.git_dir(here), ports.git.common_dir(here)
    desk = provision.desk_seat(place, common, attrs)
    return attrs["name"] if not desk or (sid and attrs.get("session") == sid) or ports.same_process(attrs.get("pid")) else None


def own_place(ports, cwd):
    """場所に結び付く口（--deliver・--wait・--rest・--compact・--done と --ask の --forward）が読む部署の場所と、読み替えたときの
    注記（読み替えなければ None）の対。打った場所（cwd）の属性の会話（company.session）が打った会話でなく、同じリポジトリの作業場の
    うち 1 つだけの部署の属性の会話が打った会話なら、その場所に読み替える。部署の会話がシェルで本社（代表の clone）などへ移って打つと、
    そこの部署の属性（受けたタスク company.ask）を読み、別の部署のタスクを閉じようとした（2026-10-20、my_notes の社長室が本社で
    --deliver を打ち、段取りが回して閉じたタスク 1a800c で止まった。渡された問い 2a4396 を返せなかった。タスク番号 7d7f41）。打った会話が
    分からない・打った場所の会話と同じ・どの部署の会話でもない（/clear の直後で待ち受けがまだ書き直していないなど）なら、打った場所のまま。"""
    sid = chat.session_of(ports.env)
    try:
        attrs = ports.attrs(cwd)
        common = ports.git.common_dir(cwd)
        if not sid or attrs.get("session") == sid or not common:
            return cwd, None
        here = ports.git.toplevel(cwd) or cwd
        others = [(e["path"], ports.attrs(e["path"]) or {}) for e in ports.git.listed_worktrees(gitx.root_of(common))
                  if os.path.normpath(e["path"]) != os.path.normpath(here)]
    except (gitx.GitError, OSError):
        return cwd, None
    found = [(path, x) for path, x in others if x.get("role") and x.get("session") == sid]
    if len(found) != 1:
        return cwd, None
    (path, mine), = found
    return path, (f"注記: 打った場所 {here} の部署（{attrs.get('name') or '-'}）の会話はこの会話でないので、この会話の部署"
                  f"（{mine.get('name') or '-'}）の場所 {path} で読む")


def live_window(dept, ports):
    """部署の窓（会話の居るペイン）か None。herdr はペインの会話の印を、attach の画面が終わってシェルに戻った後も残すので、
    印だけでは落ちた会話を見分けられない（まっさらな環境での 6 回目の試しの 1）。前に居るのがシェルなら（macOS・Linux）、
    画面の終わりに「Session … has exited.」が出ていれば（Windows を含む。Windows は前のプロセスを見る口が当てにならない）、
    会話は居ないと見る。"""
    pane = deliver.window(dept)
    if pane is None:
        return None
    if dept.get("state") in FALLEN:
        # 会話の一覧が止まったと言う。裏の処理が止まった後も、窓の attach が「Waking session …」のまま前に残る（Linux で見た。
        # まっさらな環境での 7 回目の試しの 2）ので、窓の前のプロセスだけでは見分けられない
        return None
    try:
        if os.name != "nt" and ports.term.shell_in_front(pane):
            return None
        tail = ports.term.read(pane, 6)
    except term.Error:
        return pane   # 確かめられないときは、居ると見て今までどおり（打ち込んで会話を乱さない側）
    lines = [x for x in (tail or "").splitlines() if x.strip()]
    if lines and EXITED.search("\n".join(lines[-3:])):
        return None
    return pane


def talk_away(dept, ports):
    """部署の窓（herdr のペイン）は在るのに、そこに会話が居ない（live_window と同じ見分け）か。窓の無い部署と本社（窓口は手前の会話で、
    attach では戻らない）は偽。--tree の「窓 あり」と、引数なしの dispatch・--nudge の言葉に、会話が落ちたままなのを出すのに使う
    （2026-11-01 に guided-resolver で、PC の再起動で窓がシェルだけになった結果報告済みの部署が「終わった … 窓 あり」と出続けた。タスク番号 29b389）。"""
    if dept.get("head_office") or not dept.get("panes"):
        return False
    try:
        return live_window(dept, ports) is None
    except term.Error:
        return False   # 窓を読めないときは、居ると見て今までどおりに出す


def place_talk(dept, sessions_):
    """会話の一覧（アカウントの名 → 並び。終わった物も含む）のうち、作業フォルダが部署の場所の裏の会話の (アカウントの名, 1 件)。
    属性にアカウントが残っていれば、そのアカウントの一覧だけを見る。動いている（作業中か回答待ち）物を先に、次に名前が部署の名前の
    物を先に、その中で起きた時刻の新しい物。本社（窓口）は選ばない（代表の clone には持ち主のほかの会話も居る）。無ければ None。"""
    if dept.get("head_office"):
        return None
    here = os.path.realpath(dept["path"])
    mine = dept["attrs"].get("account")
    hits = [(name, x) for name, items in (sessions_ or {}).items() if not mine or name == mine for x in items
            if x.get("kind") == "background" and x.get("sessionId") and x.get("cwd") and os.path.realpath(x["cwd"]) == here]
    live = [h for h in hits if h[1].get("state") in ("working", "blocked")]
    named = [h for h in (live or hits) if h[1].get("name") == dept["attrs"].get("name")]
    return max(named or live or hits, key=lambda h: h[1].get("startedAt") or 0, default=None)


def revive(dept, accounts_, ports, sessions_=None, source=None):
    """部署の窓に会話が居ない（PC やサーバーの再起動で attach の窓が落ちたなど）とき、部署の属性の会話の id で、部署のペインに
    `<アカウントのコマンド> attach <id>` を打ち、窓に会話が戻るのを見る。裏の会話は落ちても記録が残り、attach で前の続きから
    戻る（まっさらな環境での 5 回目の試しの 1。Windows で確かめた）。(戻ったペインか None, 言葉)。"""
    full = dept["attrs"].get("session")
    found = None if full else place_talk(dept, sessions_)
    if not full and not found:
        return None, "部署の属性に会話の id（company.session）が無く、会話の一覧にも部署の場所の裏の会話が無いので戻せない（部署を立て直す）"
    if found:
        # 属性の会話の id が消えていた（前の版の --move が前の会話を止めた直後に止められ、id を消したまま終わった。2026-10-17 の
        # 割り振り・説明書・ノートの手入れ）: 会話の一覧の、部署の場所の裏の会話で戻し、属性も書き戻す
        account, entry = found
        full = entry["sessionId"]
        dept = {**dept, "attrs": {**dept["attrs"], "session": full, "job": chat.attach_id(entry), "account": account}}
    acc = account_of(dept, accounts_)
    entry = next((x for items in (sessions_ or {}).values() for x in items if x.get("sessionId") == full), None)
    # attach は短い id で打つ（部署を立てるときと同じ）。一覧に無ければ属性の短い id（company.job。/clear で会話の id が変わっても
    # 変わらない）
    sid = chat.attach_id(entry, full) if entry or not dept["attrs"].get("job") else dept["attrs"]["job"]
    command = chat.attach_command(acc.command if acc else None, sid)
    try:
        if not dept["panes"] and source:
            # ペインを閉じると部署の作業場も閉じる。開き直し、新しいペインのシェルで attach を打つ
            fresh, ws = provision.reopen(source, dept["path"], dept["attrs"].get("name") or os.path.basename(dept["path"]), ports.term)
            if fresh:
                dept = {**dept, "panes": [{"pane_id": fresh, "agent": None}]}
                # 開き直したペインにも、部署の名前・表示名・札を --sync と同じに付ける。開き直した作業場は新しいので、印も付け直す
                sync.apply([sync.op(fresh, dept["attrs"], len(accounts_) > 1)], ports.term)
                if ws:
                    sync.apply_workspaces([sync.kind_op(ws, dept.get("seat"))], ports.term)
                for _ in range(REVIVE_LOOKS):
                    if ports.term.shell_in_front(fresh):
                        break
                    ports.pause()
        pane = next((p["pane_id"] for p in dept["panes"] if ports.term.shell_in_front(p["pane_id"])), None)
        if pane is None:
            # 止まった attach が窓の前に残っていれば Ctrl+Z（2.1.302 からは続けて Esc）でシェルに戻し、シェルに戻るのを見る
            for p in dept["panes"]:
                if launch.to_shell(p["pane_id"], ports.term, ports.pause, REVIVE_LOOKS):
                    pane = p["pane_id"]
                    break
    except term.Error as e:
        pane = None
        why = str(e)
    else:
        why = f"部署の作業場が {term.NAME} に開いていない" if not dept["panes"] else "部署のペインの前にシェルが居ない"
    if pane is None:
        return None, f"部署の会話を戻せなかった（{why}）。部署の作業場のペインで {command} を打って戻す"
    got = launch.attach({"account": {"command": acc.command if acc else chat.COMMAND}}, pane, sid, ports.term)
    if got["status"] != "attached":
        return None, f"部署の会話を戻せなかった（{got['detail']}）。部署のペイン {pane} で {command} を打って戻す"
    for look in range(REVIVE_LOOKS):
        ports.pause()
        try:
            screen = ports.term.read(pane, 6)
            alive = (ports.term.agent(pane) or {}).get("agent") and not EXITED.search(screen or "") \
                and "No job matching" not in (screen or "") and (os.name == "nt" or not ports.term.shell_in_front(pane))
        except term.Error:
            alive = False
        if alive:
            said = f"部署の窓に会話が居なかったので、ペイン {pane} で {command} を打って戻した"
            if found:
                # 会話の一覧から選んだ会話が窓に戻ったのを見てから、属性に書き戻す（外れた会話を属性に残さない）
                try:
                    provision.mark(dept["path"], source or gitx.root_of(ports.git.common_dir(dept["path"])),
                                   {k: dept["attrs"][k] for k in ("session", "job", "account")}, ports.git)
                    said += "（属性に会話の id が無かったので、会話の一覧の部署の場所の会話で戻し、属性に書き戻した）"
                except (gitx.GitError, OSError) as e:
                    said += f"（会話の一覧の部署の場所の会話で戻したが、属性に書き戻せなかった: {e}）"
            return pane, said
    try:
        screen = ports.term.read(pane, 6)
    except term.Error:
        screen = ""
    if "00~" in screen:
        # attach の画面を強く終わらせると、窓の端末に貼り付けの印（ESC[200~）が残り、打ったコマンドの前後に 00~ と 01~ が付いて
        # 届く（まっさらな環境での 7 回目の試しの 4。macOS で見た）。dispatch の打つ字も同じ道を通るので、ここでは直せない
        return None, (f"ペイン {pane} の端末に貼り付けの印が残っていて、{command} が崩れて届いた（画面に 00~ が出ている）。"
                      f"部署の窓で reset を打って端末を戻してから、--ask を打ち直す")
    return None, f"ペイン {pane} で {command} を打ったが、窓に会話が戻らない（画面を見て、会話が戻ったら --ask を打ち直す）"


def dept_talk(dept, items):
    """会話の一覧から部署の会話の 1 件。属性の会話の id（company.session）の物、無ければ部署の場所に居る裏の会話が 1 つだけならそれ。
    部署の会話で /clear を打つと会話の id が変わり、属性の id は古いまま残る（2026-10-16 の試しの部署で、属性と一覧の id が違った）。"""
    full = dept["attrs"].get("session")
    mine = next((x for x in items if full and x.get("sessionId") == full), None)
    if mine:
        return mine
    here = [x for x in items if x.get("kind") == "background" and x.get("state") not in ("done", "failed", "stopped")
            and x.get("cwd") and os.path.realpath(x["cwd"]) == os.path.realpath(dept["path"])]
    return here[0] if len(here) == 1 else None


def busy_check(dept, accounts_, ports):
    """部署の会話がターンの途中（会話の一覧の status が busy か waiting。chat.MID_TURN）かを見る関数。裏で起動し直す前に、ターンが始まっていないかの見直しに使う（restart_quiet）。
    見つけた会話の id を関数の found に、確かめの画面で人の答えを待っている（waiting）かを waiting に残す（属性の id が古ければ、
    タスクの属性と一緒に書き直す）。"""
    acc = account_of(dept, accounts_)

    def busy():
        busy.waiting = False   # 一覧を読めない回に、前の回の印を残さない
        try:
            items = ports.list_sessions(acc.config_dir if acc else None)
        except chat.Error:
            return False
        talk = dept_talk(dept, items)
        if talk:
            busy.found = talk.get("sessionId")
        busy.waiting = bool(talk) and talk.get("status") == chat.WAITING
        return bool(talk) and talk.get("status") in chat.MID_TURN
    busy.found, busy.waiting = None, False
    return busy


def nudge_line(held, boss, now=None, fell=True):
    """戻した部署に、落ちる前のタスクの結果報告を促す 1 行。頭に時刻を入れて、前に送った促しと字を分ける（届いたかの確かめが、画面に
    残った前の促しを今の促しと見誤らないように）。fell が偽なら、落ちていない手の空いた会話への促し（nudge_idle）で、「落ちて戻った」と
    書かない。"""
    stamp = time.strftime("%H:%M:%S", time.localtime(now)) if now else ""
    how = "落ちて戻った" if fell else "手が空いたまま"
    return (f"再開の知らせです{f'（{stamp}）' if stamp else ''}: この会話は{how}。タスク番号 {held}（{boss or '依頼元'} から）のタスクをまだ結果報告していない。"
            "完了していれば要約を結果報告のコマンド（--deliver）で返し、途中なら続けてから返す。")


def ask(a, ports, cwd, task, sent=None, goal=None):
    """--ask。task は dispatch._task（部署を立てる道）。終了の値を返す。--forward なら、打った場所が受けているタスクを、このタスクで
    回したとして閉じる（forwarded）。sent を渡せば、タスクが宛先に届いたとき回した先のタスクの id と宛先（to）を書く（_ask と同じ）。
    goal は入口の --ask の結び忘れの規則（goals.for_ask の辞書。_ask が cause を決めた後で判じる）。内部の呼び元（リマインダー・起動・
    合図・PR のスレッド）は渡さず、規則を掛けない。"""
    held = None
    if getattr(a, "forward", False):
        at, moved = own_place(ports, cwd)   # 回して閉じるのは、打った会話の部署が受けたタスク（打った場所の部署の物でなく）
        if moved:
            print(moved)
        mine = ports.attrs(at)
        held = mine.get("ask")
        if not mine.get("role") or not held or mine.get("delivered") == held:
            print("止めた: --forward は、受けたタスクをまだ結果報告していない部署か窓口の場所から打つ（回す元のタスクが無い）")
            return 2
    sent = {} if sent is None else sent
    rc = _ask(a, ports, cwd, task, sent, goal)
    if held and rc == 0:
        if a.dry_run:
            print(f"- 回した元: タスク番号 {held} を閉じ、回した先をログに書く（依頼元 {mine.get('boss') or '-'} の会話は起動しない）")
        elif sent:
            print("\n".join(forwarded(mine, sent, ports, at)))
    return rc


def forwarded(attrs, sent, ports, cwd):
    """--forward で回した後: 受けたタスク（attrs の company.ask）から回した先のタスク（sent の id と to）への結び付きを、自分と依頼元の
    受信箱のログに kind forwarded で残し、受けたタスクを結果報告済みにする。依頼元には知らせない（回しただけの知らせで依頼元の会話を
    起動しない。依頼元は、結果か問いの結果報告で起きたときにログで追う）。結果と問いは --deliver --for <受けたタスク> で返す（依頼元は
    この行から引く）。出す行を返す。"""
    held = attrs["ask"]
    common = ports.git.common_dir(cwd)
    record = {"id": held, "kind": "forwarded", "at": ports.now(), "child": sent["id"], "to": sent["to"],
              "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd},
              "boss": {f: attrs.get(k) for k, f in BOSS_FIELDS.items()}}
    boss_inbox = attrs.get("boss-inbox")
    for inbox in dict.fromkeys([deliver.inbox_of(common)] + ([boss_inbox] if boss_inbox and os.path.isdir(boss_inbox) else [])):
        deliver.log(inbox, record)
    try:
        provision.mark(cwd, gitx.root_of(common), {"delivered": held, WAITING: None, WAITING_WHY: None}, ports.git)
    except (gitx.GitError, OSError) as e:
        return [f"回した元の番号 {held} を結果報告済みにできなかった（{e}）。ログには回した先を書いた。--deliver で閉じる"]
    return [f"回した元の番号 {held} を閉じた（依頼元 {attrs.get('boss') or '-'} の会話は起動せず、回した先をログに書いた）"]


def asked_name(target, ask_id):
    """頼まれたときだけ立てる受け持ちへのタスク（deliver.find_target が asked を付けた宛先）で立てる部署の名前。受け持ちの名前か、
    lifetime = "per-ask" ならタスクごとの部署の名前（role.per_ask_name）。"""
    return role.per_ask_name(target["asked"], ask_id) if target.get("per_ask") else target["asked"]


def text_of(a, flag, what):
    """--text <文> か --brief <ファイル> の本文。どちらか 1 つでないか、ファイルを読めなければ、止めた訳を出して None。"""
    if bool(a.text) == bool(a.brief):
        print(f"止めた: {flag} には --text <文> か --brief <ファイル> のどちらか 1 つが要る")
        return None
    if not a.brief:
        return a.text
    try:
        return pathlib.Path(os.path.expanduser(a.brief)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:   # UTF-8 でないファイル（Windows の Shift_JIS など）も訳を出して止める
        print(f"止めた: {what}のファイルを読めない（{e}）")
        return None


def refusal(head, bad):
    """--ask の断りの字: 理由（head の行と不足の項目 bad）、書き方の例（deliver.ASK_FORMAT）、最後に理由をもう 1 度 1 行で。例は長いので、
    出力を tail で切ると先頭の理由が落ち、理由を見ないまま本文を「x」の 1 行に縮めて打ち直す形で送られた（1 行の本文は題になって検査を
    通る。my_notes のタスク 20261126-083236-dbc8b7）。"""
    again = f"止めた理由（上の再掲）: {head[-1].removeprefix('止めた: ')}: " + " ／ ".join(" ".join(x.split()) for x in bad)
    return "\n".join(head + [f"  {x}" for x in bad] + [deliver.ASK_FORMAT, again])


def _ask(a, ports, cwd, task, sent, goal=None):
    """--ask の本体。タスクが宛先に届いた（送った・積んだ・同じ中身が動いている）なら、sent に回した先のタスクの id と宛先（to）を書く。
    goal（ask の docstring）が目標を持てば、タスクの行を書いた時と、同じ中身のタスクを使い回した時に goal_link を書く（log_goal_link）。"""
    body = text_of(a, "--ask", "タスク")
    if body is None:
        return 2
    data, rest, bad = deliver.front(body)
    bad += deliver.front_problems(data, deliver.ASK_FIELDS)
    title = deliver.ask_title_of(body) or getattr(a, "title", None)   # 回し直し（--take）は順番待ちの件の題
    if not title and not getattr(a, "ask_id", None):   # 回し直し（--take・合図）は元のタスクの行の題を使う
        bad.append("題が無い。本文が 2 行以上なら、頭書きに title を書く")
    if bad:
        print(refusal(["止めた: タスクの本文の頭書き（機械が読むフィールド）が足りないか形が違う"], bad))
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 頼む会話の場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から頼む）")
        return 2
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = survey(a.config, ports)
        target = deliver.find_target(companies, gitx.root_of(common), a.ask, a.task, current_role(settings, ports.git), ask=True)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    company, dept, role = target["company"], target["department"], target["role"]
    own = [f"--{k} {v}" for k, v in (("model", getattr(a, "model", None)), ("effort", getattr(a, "effort", None))) if v]
    if dept is not None and own:
        # 部署だけのモデルと effort は立てるときに渡す物。立っている部署のタスクに付けても効かないので、黙って捨てずに止める
        print("\n".join(notes + [f"止めた: 宛先の部署 {company['name']}/{dept['attrs'].get('name') or role} は立っているので、"
                                 f"{'・'.join(own)} は効かない（部署だけの値は部署を新しく立てるときに渡す）。立っている部署の値を替えるなら "
                                 f"--move {dept['attrs'].get('name') or '<部署>'} {' '.join(own)} を打ってから、それを付けずに頼む"]))
        return 2
    if dept is None and not a.dry_run:
        # 部署を新しく立てる: 結果報告の項目と起動するときの設定を、立てた後のフックと同じ会社の形で決める（--task と同じ。task には
        # 取り直したことを渡し、2 度は取らない）
        notes += [n for n in [provision.refresh_shape(company["root"], ports.git)] if n]
    the_role, problems = shape_role(company["root"], settings, role, ports.git)
    required = deliver.required_items(the_role)
    notes += problems
    why = gate_keys(the_role, "頼まなかった")
    if why:
        print("\n".join(notes + [f"止めた: {why}"]))
        return 2
    relays = (the_role or {}).get("ask_holders")
    ask_id = getattr(a, "ask_id", None) or deliver.new_id(ports.now())
    check = (the_role or {}).get("ask_check")
    if check:
        # 受ける会社のゲート: 頼む会話の会社でなく、受ける会社の origin の既定のブランチの中身で走らせる（止める中身は受ける会社の持ち物。
        # 代表の clone の作業ツリーは古いブランチのことがあるので、機械窓口のツールと同じ場所の作り方。242baa）
        try:
            with tools.place(company["root"], ports.git) as (here, said):
                code, out = deliver.gate(check, here, {"to": a.ask, "role": role, "body": body, "ask": ask_id,
                                                       "type": deliver.ask_type_of(data), "from": chat.session_of(ports.env),
                                                       "version": own_version()},
                                         subprocess.run)
        except (gitx.GitError, OSError) as e:
            code, out, said = 1, str(e), None
        if said:
            notes.append(said)
        if code != 0:
            print("\n".join(notes + [f"止めた: 受ける会社 {company['name']} のゲート（役「{role}」の ask_check: {check}）が通さなかった"
                                     f"（終了の値 {code}）"] + [f"  {x}" for x in out.splitlines()]))
            return 2
    found_account, found_name = ports.caller(sessions_)
    inbox = deliver.inbox_of(common)
    sid = chat.session_of(ports.env)
    # 依頼元の窓は、頼んだ会話の居るペイン（windows.own_pane。環境変数 HERDR_PANE_ID は裏の会話では別のペインを指すことがある）。
    # Claude Code の外から頼んだ（会話の id が無い）なら、頼んだ会話が無いので窓も記録しない
    # 会話の一覧に見えなければ、打った会話の部署の場所（own_place。--forward で閉じるタスクと、このタスクの cause・依頼元をそろえる）
    here = next((s.get("cwd") for items in sessions_.values() for s in items if sid and s.get("sessionId") == sid and s.get("cwd")),
                None) or own_place(ports, cwd)[0]
    named = a.from_name or place_name(here, sid, ports)
    if not named and sid and not getattr(a, "from_boss", None) and not getattr(a, "tool_boss", None):
        # 会社の形に desk_role が在る会社の本社の会話は、初めて頼むときに窓口に名付ける（reorg.auto_desk。タスク ee7368）
        import reorg   # reorg は orders を読むので、ここで読む
        named, more = reorg.auto_desk(a, ports, here, sid, sessions_, cfg, companies)
        notes += more
    account, name = a.from_account or found_account, named or found_name
    sender = name or "名の無い会話"
    if relays is not None:
        # 問いを受ける役（相談）へ宛てたタスクにも、未解決の質問（頭書きの open）が在れば同じ担当者の検査を掛ける。頼む側が自分で持つ物は
        # 頼む側の名前を担当者に書ける
        # 回し直し（--take）の本文は、頭書きの入る前に積まれた物も在るので、本文の見出しは見ない
        bad = deliver.holder_problems(data.get("open"), relays, name) + (
            [deliver.OPEN_IN_BODY] if not getattr(a, "ask_id", None) and deliver.OPEN in deliver.parse(rest, {deliver.OPEN}) else [])
        if bad:
            print(refusal(notes + [f"止めた: 宛先の役「{role}」へのタスクの未解決の質問に、担当者が足りない（役の ask_holders の検査）"], bad))
            return 2
    elif data.get("open"):   # 受ける役が未解決の質問を読まないのに書いた（ログにも残らず、黙って捨てることになる）
        print("\n".join(notes + [f"止めた: 宛先の役「{role}」はタスクの未解決の質問（頭書きの [[open]]）を受けない（役に ask_holders が無い）。"
                                 "疑問は本文に書く"]))
        return 2
    self_ask = dept is not None and bool(sid) and dept["attrs"].get("session") == sid   # 宛先の会話が、頼むこの会話
    # 機械のツールが片づかずに回したタスク（calls.hand_over。依頼元は合図の物を借りる）は、頼んだのがこの会話でなくツールなので、
    # 宛先がこの会話でも止めず、下で順番待ちに積む（--land を打った点検の部署へ、合図の CI の見張りが赤を回すと、ここで止まって
    # 赤がどこにも届かなかった。タスク番号 20261031-122658-baff87。タスク c02eef）
    to_self_queue = self_ask and getattr(a, "self_queue", False) and getattr(a, "from_boss", None)
    if self_ask and not to_self_queue:
        print("\n".join(notes + [f"止めた: 宛先「{a.ask}」はこの会話自身（{dept['attrs'].get('name') or dept['path']}）"
                                 + (f"。{target['via']}が、この会話だった" if target.get("via") else "")]))
        return 2
    if target.get("via"):
        notes.append(f"宛先「{a.ask}」は{target['via']}の {company['name']}/{dept['attrs'].get('name')} に届ける")
    # 結果報告を受ける受信箱は、頼んだ会話の居る場所の会社の物（待ち受けはそこで宛先を受ける）。コマンドを打った場所（cwd）がほかの会社の
    # clone でも替えない（段取りが claude-plugins の clone で打ったタスクの返り先が claude-plugins の受信箱になり、段取りの待ち受けに
    # 届かなかった。my_notes のタスク 20261017-054115-5bc0b0）
    here_common = ports.git.common_dir(here) if here != cwd else common
    boss = {"ask": ask_id, "boss": name, "boss-account": account, "boss-session": sid,
            "boss-pane": windows.own_pane(here, sid, panes) if sid else None,
            "boss-inbox": deliver.inbox_of(here_common) if here_common else inbox}
    cause = cause_of(a, here, ports)
    goal = goal or {}
    if goal.get("required") and not cause and not goal.get("goal") and not goal.get("single"):
        # 結び忘れを止める（設計 docs/specs/2026-12-05-goals-board-design.md の 3）。ログに目標の在る会社のルートのタスクは、目標に結ぶか単発と言う
        print("\n".join(notes + ["止めた: この会社のログには目標（goal の行）が在るので、ルートのタスク（打った場所が受けているタスクが無い）は"
                                 "目標に結ぶか単発と言う。--under <目標>（g- 付きの id か 6 文字。--goals で見る）で結ぶか、"
                                 "--single で目標なしのタスクにする"]))
        return 2
    if goal.get("goal"):
        named_goal = goal.get("title") or goal["goal"]
        notes.append(f"目標『{named_goal}』（{goal['goal']}）の下に結ぶ。報告に「目標『{named_goal}』の下」と添える")
    cause_boss = cause_boss_of(a, here, ports, cause)
    tool = getattr(a, "tool_boss", None)   # 機械のツールが片づかずに回したタスク（calls.hand_over）の、ツールの役の名前
    if getattr(a, "from_boss", None) or (tool and not (name or sid)):
        # 合図で回したタスク（calls.fire）・リマインダーのタスク: 依頼元は渡された物。会話の外から --call したツールのタスクは、頼んだ会話が
        # 無いので、合図のタスクと同じく親のタスクの依頼元か窓口を借りる
        home = next((c for c in companies if os.path.realpath(c["root"]) == os.path.realpath(gitx.root_of(common))), company)   # 頼む側の会社
        own_inbox = boss["boss-inbox"]
        boss.update(lent_boss(a.from_boss or {}, cause_boss,
                              lambda: desk_boss(home["name"], companies, home["root"], current_role(settings, ports.git), ports.git)))
        if tool and not (boss.get("boss") or boss.get("boss-session")):
            # 窓口も決まらない（会社の形の desk に書いた窓口の会話が開いていない）: ツールの役の名前を依頼元に残す。依頼元が空だと、
            # 立った部署の --deliver が知らせの宛先を作れずに failed になり、結果報告済みにならないので --done も断られた（タスク番号
            # 20261105-043534-61c373。タスク 70d941）。結果報告はその名前に宛てた知らせとしてログに置かれ、タスクは閉じる
            boss.update({"boss": tool, "boss-inbox": boss.get("boss-inbox") or own_inbox})   # 合図の空の依頼元は受信箱も空で上書きする
        name = boss.get("boss")
        sender = name or sender
    if not boss.get("boss"):
        notes.append("依頼元が分からないので、このタスクの結果報告の返り先が無い（会話の中から打つか --from-name を渡す）")
    # タスクの行の親の鍵。束の合図で回したタスクは、乗った部署のタスクも親に並べる（calls.fire）
    links = {"cause": cause, **({"causes": a.causes} if getattr(a, "causes", None) else {}),
             **({"cause_boss": cause_boss} if cause_boss else {})}
    # 依頼元の場所は、頼んだ会話の部署の場所（here）。打った場所（cwd）を書くと、部署の会話がシェルで本社へ移って打ったタスクを、
    # --done と Stop フックが部署の出したタスクと見ず（asked_here・wake_hook.open_children）、返事を待たずに畳めた
    origin = {"name": name, "account": account, "session": boss["boss-session"], "place": here}
    where = f"{company['name']}/{(dept or {}).get('attrs', {}).get('name') or role}"
    if (the_role or {}).get("machine"):
        print("\n".join(notes + [f"止めた: 役「{role}」は機械だけの役（AI の部署を持たない）なので頼めない。ツールを --call で呼ぶ"
                                 f"（--tree がツールを出す）"]))
        return 2
    if dept is not None:
        held = dept["attrs"].get("ask")
        pending = held and dept["attrs"].get("delivered") != held
        digest = deliver.digest(body)
        if pending and dept["attrs"].get("ask-digest") == digest:
            sent.update(id=held, to={"company": company["name"], "name": dept["attrs"].get("name"), "role": role})
            if not a.dry_run:   # 使い回すタスクも目標に結ぶ（結ぶと出したのに行が無い、を作らない）
                log_goal_link(goal, held, name, ports)
            print("\n".join(notes + [f"タスク {held} → {where}  同じ中身のタスクが動いている（新しく積まない）"]))
            return 0
        dest_common = ports.git.common_dir(company["root"])
        dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
        place_dir = ports.git.git_dir(dept["path"])
        to, heard = listener(dest_inbox, company["name"], dept["attrs"].get("name"))
        fresh = (the_role or {}).get("context") == NEW
        def queue(d):   # 順番待ちに積み、待ち受けが渡す（タスク番号の設計 4.1）。窓には打たない（タスク番号 9dccfe・d70b23）
            return queue_ask(a, ports, notes, where, d, dest_inbox, place_dir, to, heard, digest,
                             {"id": ask_id, "sender": sender, "body": body, "title": title, "inbox": inbox, "required": required, "boss": boss,
                              "fresh": fresh, "links": links, "from": origin, "company": company["name"], "role": role,
                              "own": self_ask, "goal": goal},
                             accounts_, sessions_, company["root"], sent)
        if to_self_queue:
            # この会話のターンの終わりの待ち受け（wake_hook）が、今のタスクの後に渡す。窓には打たない（打つと、動いているこの会話の入力に混ざる）
            if to and dest_inbox and place_dir and wake.has_history(dest_inbox, place_dir):
                return queue(dept)
            print("\n".join(notes + [f"止めた: 宛先「{a.ask}」はこの会話自身（{dept['attrs'].get('name') or dept['path']}）で、"
                                     "この作業場に待ち受けの居た跡が無いので、順番待ちに積んでも渡す者が居ない。"
                                     "この会話で上のツールの出力を読んで進めるか、ほかの部署に頼む"]))
            return 2
        if a.task or a.branch:
            notes.append(f"宛先の部署 {where} は立っているので、--task・--branch は使わない")
        if to and dest_inbox and place_dir:
            # 立っている部署へは、いつも順番待ちに積み、部署の待ち受けが裏で渡す。部署の窓（herdr のペイン）には打たない（持ち主
            # 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe。--say・--nudge と同じ形にした。タスク番号 d70b23）。
            # 前は待ち受けの居ない部署の窓にタスクの 1 行を打ち、タスクごとに空の会話で受ける役には先に /clear を打っていた。今は空にするのも
            # 渡す待ち受けがする（wake_hook の fresh）
            return queue(dept)
        print("\n".join(notes + [f"止めた: 宛先の部署 {where} の名前（company.name）・受信箱・作業場の git の場所のどれかを引けないので、順番待ちに積めない"
                                 "（部署の窓には打たない。--tree で部署の場所を確かめる）"]))
        return 1
    # 宛先の役の部署が無い: タスクごとに新しい部署を立てる（会社の形の設計 4.10 の 2。ブランチの名前は頼む側が渡す）
    if target.get("asked"):
        # 頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask）: 部署の名前は受け持ちの名前、ブランチはタスク番号から作る
        # （--task・--branch を渡さなくてよい）。部署は畳む部署で立ち（dispatch._task が role.lifetime_at を見る）、結果報告してメインブランチに
        # 入れたら --done で畳まれる。per-ask の受け持ちは、タスクごとに「<受け持ち>：<タスク番号の終わり 6 字>」の部署を立てる（並べて進む）
        # 既定のブランチ名は、在るブランチと ref の名前でぶつかれば次の候補にする（ブランチ work の在るリポジトリでは work/ask-… を
        # 作れない。my_notes のタスク e77306）
        branch = a.branch
        if not branch:
            first, names = gitx.ASK_BRANCHES[0].format(ask_id[-6:]), ports.git.branch_names(company["root"])
            branch = gitx.ask_branch(ask_id[-6:], names)
            if branch != first:
                notes.append(f"既定のブランチ名 {first} は在るブランチ {gitx.clash(names, first)} とぶつかるので、{branch} にする")
        a = argparse.Namespace(**{**vars(a), "task": asked_name(target, ask_id), "branch": branch})
        notes.append(f"{target["asked"]} は " + ("per-ask の受け持ち（タスクごとに別の部署で受ける）" if target.get("per_ask")
                                                     else "until-idle の受け持ち（頼まれたときに立て、手が空いたら畳む）")
                     + f"なので、部署 {a.task}（ブランチ {a.branch}）を立てる")
    if not (a.task and a.task.strip() and a.branch):
        print("\n".join(notes + [f"止めた: {company['name']} に役「{role}」の always の部署が無いので新しく立てる。"
                                 "部署の名前を --task <名前>、ブランチを --branch <ブランチ> で渡す"]))
        return 2
    if cfg is None:
        print("\n".join(notes + ["止めた: 部署を立てるには、読める dispatch の設定が要る（アカウントと使用率の上限を読む。"
                                 "ファイルが無ければ既定で動くが、在って読めない物は直す）"]))
        return 2
    repo = config.repo_at(cfg, company["root"], ports.origin)
    if own_branch(cwd, a.branch, repo.source, ports.git):
        # 部署はブランチの作業場で起動するので、頼んだ会話の居るブランチには立たない。前は立てる道が「会話がもう開いている」で
        # 何もせず、ログに訳の無い failed を残し、会話は道を持ち主に問い直した（3d3ccc）
        print("\n".join(notes + [f"止めた: ブランチ {a.branch} は、このタスクを打った会話の居る作業場 {cwd} が開いている。部署は"
                                 "ブランチの作業場で起動するので、同じブランチには立てない。この会話がそのブランチの作業場に居るので、"
                                 "部署を立てずにこの会話で進める（別の仕事なら別の --branch で頼む）"]))
        return 2
    if a.dry_run:
        print("\n".join(notes + [f"頼む先: {company['name']} に部署 {a.task}（役 {role}、ブランチ {a.branch}）を立て、最初の文で頼む"
                                 + (f"（部署だけの値: {'、'.join(own)}）" if own else ""),
                                 f"- 受信箱: {inbox}",
                                 "- 書く属性: " + "、".join(f"company.{k}={v}" for k, v in boss.items() if v)]))
        return 0
    path = deliver.put(inbox, f"{ask_id}-ask.md", body)
    ns = argparse.Namespace(**{**vars(a), "brief": path, "role": role})
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            rc = task(cfg, repo, ns, ports, extra_attrs=boss, tail=deliver.tail(required, RUN), refreshed=True)
    finally:
        sys.stdout.write(said.getvalue())   # 立てる道が誤りで抜けても、そこまでに書いた物を捨てない
    try:
        got = next((p for p in ports.places(repo) if p.get("branch") == a.branch), None)
    except term.Error as e:
        got = None
        notes.append(f"立てた後に部署の場所を読めない（{e}）")
    attrs = ports.attrs(got["path"]) if got else {}
    # 届いたかは、部署にこのタスクの属性が在り、会話の id（company.session）が書かれたか、立てる道が会話を起動して窓につないだ（rc 0）かで見る。
    # 前は会話の id だけを見たので、会話の id を書く git が設定の鍵の取り合いで断られると、タスクが部署の会話に届いて作業が始まっていても
    # failed と書き、--forward と未解決の質問の担当者の検査がこの番号を使えなかった（my_notes のタスク 8fc454。55ff19）。
    # 会話の id が無いまま届いたときは、書けなかった訳を detail に残す
    status = "sent" if attrs.get("ask") == ask_id and (attrs.get("session") or rc == 0) else "failed"
    _log_ask(inbox, boss["boss-inbox"], {"id": ask_id, "kind": "ask", "at": ports.now(), "status": status,
                        "detail": None if status == "sent" and attrs.get("session") else (why_not(said.getvalue()) or f"rc={rc}"),
                        **links, "from": origin,
                        "to": {"company": company["name"], "name": a.task, "role": role, "branch": a.branch,
                               "path": got and got["path"], "pane": None}, "file": path, "title": title})
    log_goal_link(goal, ask_id, name, ports)
    if status == "sent":
        sent.update(id=ask_id, to={"company": company["name"], "name": a.task, "role": role})
    print("\n".join(notes + [f"タスク {ask_id} → {company['name']}/{a.task}（新しく立てた部署）  {status}", f"- 本文: {path}"]))
    return rc if status == "sent" else (rc or 1)


def own_branch(cwd, branch, source, g=gitx):
    """頼んだ会話の居る場所（cwd）が、同じリポジトリのブランチの作業場（linked worktree）で、そのブランチ（branch）を開いているか。"""
    common, theirs = g.common_dir(cwd), g.common_dir(source)
    if not common or not theirs or os.path.realpath(common) != os.path.realpath(theirs):
        return False
    return g.is_main_worktree(cwd) is False and g.branch(cwd) == branch


def why_not(said):
    """部署を立てる道（dispatch._task）が画面に書いた物から、立たなかった訳の 1 行（ログの detail）。止めた行が有ればその最後、
    無ければ箇条（「- 」で始まる行）でない行を「；」でつないだ物（起動に失敗した訳は要約の行より前の行に在る）。何も書いていなければ None。"""
    lines = [x.strip() for x in said.splitlines() if x.strip()]
    told = [x for x in lines if not x.startswith("- ")]
    return next((x for x in reversed(lines) if x.startswith("止めた")), None) or ("；".join(told) or None)


def lent_boss(given, cause_boss, desk):
    """渡された依頼元 given（部署の属性の形。ask の鍵は除く）。given に依頼元が無いとき（合図で回したタスクで、メインブランチに入れた部署が
    機械の上げ〔works-factory-pin〕の作業場だった --land など。--take で回し直す件に依頼元が空で残っていたときも）は、このタスクの親
    （cause）の依頼元、それも無ければ頼む側の会社（--land を打った部署のいる会社）の窓口（desk が
    返す。決まらなければ given のまま）。依頼元の無いまま回すと、立った部署の結果報告が受信箱を引けずに止まる（2026-10-29 のタスク cee7e1。
    寿命の語を英単語にそろえる部署の --land の機械の上げが打った --land の CI の見張りのタスク。タスク 2c4310）。"""
    lent = {k: v for k, v in given.items() if k != "ask"}
    if lent.get("boss") or lent.get("boss-session"):
        return lent
    if cause_boss:
        return {k: cause_boss.get(f) for k, f in BOSS_FIELDS.items()}
    return desk() or lent


def desk_boss(company, companies, here_root, current, git):
    """会社 company（名前）の窓口を依頼元にする属性か None（窓口が決まらない）。依頼元の名前の待ち受けが結果報告を受ける（starts._boss と
    同じく、会話の id は持たない）。リマインダーのタスクと、依頼元の無い合図のタスク（lent_boss）が使う。"""
    try:
        got = deliver.find_target(companies, here_root, company, None, current)
    except deliver.DeliverError:
        return None
    common, desk = git.common_dir(got["company"]["root"]), ((got.get("department") or {}).get("attrs") or {}).get("name")
    if not common or not desk:
        return None
    return {"boss": desk, "boss-account": None, "boss-session": None, "boss-pane": None, "boss-inbox": deliver.inbox_of(common)}


def cause_of(a, here, ports):
    """タスクの行の cause（このタスクを打った場所が、そのとき受けていて、まだ結果報告していないタスク番号。ログのタスクの木の親。
    docs/ledger.md）。合図で回したタスクは、メインブランチに入れた部署のタスク。受けているタスクが無い場所（窓口・持ち主の会話）は None。"""
    boss = getattr(a, "from_boss", None) or {}
    if boss.get("ask"):
        return boss["ask"]
    try:
        attrs = ports.attrs(here) or {}
    except (gitx.GitError, OSError):
        return None
    held = attrs.get("ask")
    return held if held and attrs.get("delivered") != held else None


def cause_boss_of(a, here, ports, cause):
    """タスクの行の cause_boss（cause のタスクの依頼元。forwarded の行の boss と同じ形）か None。子のタスクの答えを --deliver --for で
    元の依頼元へ返すときに引く（元のタスクの依頼元は、部署の属性が次のタスクで書き替わると、ほかに残らない）。"""
    if not cause:
        return None
    boss = getattr(a, "from_boss", None) or {}
    if boss.get("ask") != cause:
        try:
            boss = ports.attrs(here) or {}
        except (gitx.GitError, OSError):
            return None
        if boss.get("ask") != cause:
            return None
    if not (boss.get("boss") or boss.get("boss-session")):
        return None   # 依頼元の分からないタスク: 中身の無い写しを書かない（--for は元のタスクの行から引き直す）
    return {f: boss.get(k) for k, f in BOSS_FIELDS.items()}


def moved_away(seen, now):
    """宛先の部署の属性を読んだ後に、その場所が部署でなくなったか、名前が替わったか（--handover で畳んだ・--reorg --name で替えた）。"""
    return not now.get("role") or now.get("name") != seen.get("name")


def moved_text(where):
    return (f"止めた: 宛先 {where} は、読んでから頼むまでの間に畳まれたか名前が替わった（--handover か --reorg）。同じ --ask を打ち直すと、"
            "今の宛先を引き直す（前の名前は、継いだ部署に当たる）")


def queue_ask(a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent):
    """立っている部署への --ask: 順番待ちに積み（同じ中身が積まれていればそのタスク番号を返す）、宛先の会社のログに知らせを
    足す。渡すのは部署の待ち受け（wake_hook.py）で、部署の窓には打たない（タスク番号 9dccfe・d70b23）。待ち受けが居なければ:
    - 窓に会話が居なければ attach で戻す（revive。戻った会話の始まりの待ち受けが渡す）。結果報告していないタスクを持つ部署（回答待ちを除く）には、
      戻す前に結果報告を促す 1 行（nudge_line）をログの知らせ（kind say）で置き、戻った会話の始まりの待ち受けが渡す。
    - 窓に会話が居れば、順番待ちが渡らずに止まった部署と同じに動かす（wake_stuck。ターンの途中ならターンの終わりの待ち受けが渡し、
      手が空いていれば裏の会話を止めて attach で起動し直す）。
    積んだ（か同じ中身が積まれていた）なら、sent にそのタスクの id と宛先を書く。"""
    waiting = wake.queued(dest_inbox, place_dir)
    same = next((q for q in waiting if q.get("digest") == digest), None)
    dest = {"company": ask["company"], "name": dept["attrs"].get("name"), "role": ask["role"]}
    if same:
        sent.update(id=same.get("id"), to=dest)
        if not a.dry_run:
            notes += wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source)
            log_goal_link(ask.get("goal"), same.get("id"), (ask.get("from") or {}).get("name"), ports)
        print("\n".join(notes + [f"タスク {same.get('id')} → {where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
        return 0
    file = os.path.join(ask["inbox"], f"{ask['id']}-ask.md")
    if a.dry_run:
        line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], file, ask["required"], RUN)
        print("\n".join(notes + [f"頼む先: {where}  順番待ちに積む（{len(waiting) + 1} 件目。窓には打たない。"
                                 + ("待ち受けが渡す）" if heard else "待ち受けが居ないので、窓に会話が居なければ attach で戻し、"
                                    "居れば手が空いてから裏で起動し直して、会話の始まりの待ち受けが渡す）"),
                                 f"順番待ち: {wake.queue_dir(dest_inbox, place_dir)}", f"会話に渡す 1 行: {line}",
                                 "渡すときに書く属性: " + "、".join(f"company.{k}={v}" for k, v in ask["boss"].items() if v)]))
        return 0
    path = deliver.put(ask["inbox"], os.path.basename(file), ask["body"])
    line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], path, ask["required"], RUN)
    marks = {**ask["boss"], "fresh": FRESH if ask["fresh"] else None, "ask-digest": digest}
    with wake.ask_lock(dest_inbox, place_dir):
        # 錠の中で宛先の属性を読み直す（読んでから今までの間に --handover が宛先を畳んでいれば、誰も渡さない順番待ちに積まない）
        if moved_away(dept["attrs"], ports.attrs(dept["path"])):
            print("\n".join(notes + [moved_text(where)]))
            return 1
        # 同じ中身の確かめを錠の中でし直す（錠の外で見てから今までの間に、同じタスクを打ったほかの --ask が積んでいれば 2 度渡る）
        same = next((q for q in wake.queued(dest_inbox, place_dir) if q.get("digest") == digest), None)
        if same:
            sent.update(id=same.get("id"), to=dest)
            log_goal_link(ask.get("goal"), same.get("id"), (ask.get("from") or {}).get("name"), ports)   # dry-run は錠の前で返っている
            print("\n".join(notes + [f"タスク {same.get('id')} → {where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
            return 0
        wake.enqueue(dest_inbox, place_dir, {"id": ask["id"], "to": to, "file": path, "line": line, "digest": digest, "marks": marks,
                                             "at": ports.now(), "from": ask["sender"], "title": ask.get("title")})
    start_reading(dest_inbox, place_dir, notes)
    deliver.log(dest_inbox, wake.notice(to, ask["id"], wake.QUEUED, path, None, ports.now()))
    failed = None
    if ask.get("own"):
        pass   # 宛先は頼んだこの会話（calls.hand_over）で、動いている。戻しも 1 行も要らない（ターンの終わりの待ち受けが渡す）
    elif not heard and live_window(dept, ports) is None:
        if not dept.get("head_office"):
            notes += nudge_notice(dept, to, dest_inbox, ports)
        pane, said = revive(dept, accounts_, ports, sessions_, source)
        notes.append(said)
        if pane is None:
            # タスクは積んだので届いている（--forward は閉じてよい）。戻せなかったことはログのタスクの行の detail と出力に残す
            failed = said
    else:   # 待ち受けが居ても渡らずに止まっていれば動かす。居なければ、ターンの途中ならターンの終わりに張られ、手が空いていれば起動し直す
        notes += wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    n = len(wake.queued(dest_inbox, place_dir))
    detail = f"順番待ちに積んだ（{n} 件目。{'待ち受けが渡す' if heard else '部署の待ち受けが張られたら渡す'}）"
    if failed:
        detail += f"。部署の会話を戻せなかった（{failed}）。会話が戻れば、その始まりの待ち受けが渡す"
    _log_ask(ask["inbox"], ask["boss"]["boss-inbox"], {"id": ask["id"], "kind": "ask", "at": ports.now(), "status": "queued", "detail": detail,
                               **ask["links"], "from": ask["from"], "to": {"company": ask["company"], "name": dept["attrs"].get("name"),
                                                          "role": ask["role"], "branch": dept["branch"], "path": dept["path"],
                                                          "pane": None, "wake": to}, "file": path, "title": ask.get("title")})
    log_goal_link(ask.get("goal"), ask["id"], (ask.get("from") or {}).get("name"), ports)
    sent.update(id=ask["id"], to=dest)
    print("\n".join(notes + [f"タスク {ask['id']} → {where}  {detail}", f"- 本文: {path}"]))
    return 0


def start_reading(dest_inbox, place_dir, notes):
    """ログに知らせを足す前に、その場所の待ち受けの読んだ所が無ければ今の終わりを書く（wake.start_at_end。初めての待ち受けが、
    足した知らせを取りこぼさない）。書けなければ notes に訳を足す。"""
    try:
        wake.start_at_end(dest_inbox, place_dir)
    except OSError as e:
        notes.append(f"作業場に待ち受けの読んだ所を書けなかった（{e}）。知らせはログに置くが、初めての待ち受けは渡さないことがある")


def nudge_notice(dept, to, dest_inbox, ports, fell=True):
    """窓に会話が居ない部署を attach で戻す前に、結果報告していないタスクが在れば、結果報告を促す 1 行（nudge_line）をログの知らせ（kind say）で
    置く。戻った会話の始まりの待ち受けが渡し、会話を再開させる（前は戻した窓に直に打っていた。タスク番号 9dccfe・d70b23）。回答待ち（--wait）の
    タスクは促さない（待つと決めたタスクを急かす）。fell は nudge_line へ渡す（落ちていない会話への促しなら偽）。出す注記の並び。"""
    held = wake.pending(dept["attrs"])
    if not held or dept["attrs"].get(WAITING) == held:
        return []
    if not to:   # 部署の名前（company.name）が無い: 待ち受けの宛先が作れず、置いても誰も読まない
        return [f"部署の名前（company.name）が無いので、タスク番号 {held} の結果報告を促す 1 行をログに置けない（戻った会話で続きを頼む）"]
    notes = []
    start_reading(dest_inbox, ports.git.git_dir(dept["path"]), notes)
    deliver.log(dest_inbox, wake.notice(to, held, wake.SAY, None, nudge_line(held, dept["attrs"].get("boss"), ports.now(), fell), ports.now()))
    return notes + [f"タスク番号 {held} の結果報告を促す 1 行をログに置いた（戻った会話の始まりの待ち受けが渡す）"]


POSTED = "posted"   # 結果報告のログの status: 依頼元の窓が無いので、依頼元の名前に宛てた知らせをログに置いた（結果報告済みにする）

STALLED = "渡す待ち受けが居ない"   # stuck_why の訳のうち、ターンを終えたのに渡す待ち受けが居ない物


# stuck_why の訳のうち、回答待ちのタスクが順番待ちを止めている物（--tree の行と同じ字。tree.WAIT_BLOCKS）
WAIT_BLOCKS = tree.WAIT_BLOCKS


def stuck_why(dest_inbox, place_dir, dept):
    """部署の順番待ちが渡らずに止まっていれば、その訳。止まっていなければ None。止まり方は 3 つ: ターンを終えたのに渡す待ち受けが居ない
    （wake.stalled。受けたままのタスクを持つ会話がもう居ない〔tree.talk_gone〕物を含む）と、回答待ち（--wait）のタスクを持ったまま順番待ちが
    在る（wake.wait_blocks。今の版の待ち受けは保留にして渡すので、続いていれば待ち受けが居ないか前の版）と、待ち受けは居るが渡さずに
    待っている（wake.held。ログの最後の行が held）。--tree の「止まっている」も同じ 3 つで出す（calls.annotate）。"""
    gone = dept.get("talk_gone")
    if wake.stalled(dest_inbox, place_dir, dept["attrs"], gone=gone):
        held = wake.pending(dept["attrs"]) if gone else None
        return f"{STALLED}（受けたままのタスク {held} を持つ会話 {dept['attrs']['session']} がもう居ない）" if held else STALLED
    blocked = wake.wait_blocks(dest_inbox, place_dir, dept["attrs"])
    if blocked:
        return WAIT_BLOCKS.format(*blocked)
    why = wake.held(dest_inbox, dept["path"], place_dir, dept["attrs"], gone)
    return f"待ち受けが渡さずに待っている（{why}）" if why else None


def seat_lost(dept, pane):
    """受けたままのタスクを持つ会話がもう居ない部署（tree.talk_gone）で、1 行を打っても attach で戻しても待ち受けが張られない形なら、
    その訳と動かす手。ほかは None。形は 2 つ:
    - 窓に、属性の会話（company.session）と別の会話が居る。待ち受けは属性の会話の id の会話にしか張られない（wake_hook.plan）ので、
      打った 1 行のターンの終わりにも張られない。
    - 本社の窓口で、窓に会話が居ない。窓口の会話は手前の会話で、attach で戻せない（revive が戻すのは裏の会話）。
    どちらも、受けたままのタスクが結果報告されるまで待ち受けは次を渡さない（wake_hook の check）ので、席に付いた会話がそのタスクを済ませる。
    2026-10-31 に guided-resolver の本社で、10-19 の席の会話が止まり、窓には席に付いていない別の会話が居て、順番待ちが 4 日渡らなかった。"""
    a = dept["attrs"]
    held = wake.pending(a)
    if not (dept.get("talk_gone") and held):
        return None
    other = next((p.get("agent_session") for p in dept.get("panes") or [] if pane and p.get("pane_id") == pane), None)
    if not (other and other != a.get("session")) and not (pane is None and dept.get("head_office")):
        return None
    brief = os.path.join(a["boss-inbox"], f"{held}-ask.md") if a.get("boss-inbox") else None
    task = f"受けたままのタスク {held}" + (f"（本文は {brief}）" if brief and os.path.isfile(brief) else "")
    if dept.get("head_office"):
        who = (f"窓 {pane} の会話 {other} は窓口の席に付いていないので、1 行を打っても待ち受けは張られない。その会話で" if other else
               "窓口の会話は手前の会話で attach では戻らない。本社で会話を開き、その会話で")
        return (f"{who} --desk を打って席に付き、{task}を済ませて --deliver で結果報告する（済ませる物が無ければ、その旨を結果報告する）。"
                "結果報告したターンの終わりに待ち受けが張られ、順番待ちを渡す")
    return (f"窓 {pane} の会話 {other} は部署の会話（{a.get('session')}）でないので、1 行を打っても待ち受けは張られない。"
            f"窓の会話を確かめ、要らなければ終えてから --nudge で部署の会話を attach で戻す（戻った会話が{task}を続ける）")


def vacant_desk(dept, pane, dest_inbox=None, place_dir=None):
    """本社の窓口の席の会話がもう居ない（tree.talk_gone）とき、窓口宛ての物がどう渡るか（渡らないか）と、窓に打たずに済ませる手の言葉。
    ほかは None（いつもの道。席の会話が居る・本社でない・窓の会話の印が席の会話のまま）。席に付いていない会話のターンの終わりにも
    窓口の待ち受けは張られない（wake_hook.plan）ので、「窓口の会話の次のターンの終わりに張られる」と言わない。その会話に、席が空いた
    ときの待ち受け（wake_hook.watch_vacant。wake.vacant_watcher）が居れば、届いた物とその会話が --desk で席に付く手を知らせる。
    2026-11-28 に guided-resolver の本社で、窓口の会話が終わり、同じ窓に席に付いていない会話が居て、--ask と --nudge が「次のターンの
    終わりに張られる」と言ったまま渡らず、司令塔が持ち主に窓へ一言打つよう頼んだ（タスク番号 cbc737）。"""
    a = dept.get("attrs") or {}
    if not (dept.get("head_office") and dept.get("talk_gone")):
        return None
    other = next((p.get("agent_session") for p in dept.get("panes") or [] if pane and p.get("pane_id") == pane), None)
    if other and other == a.get("session"):
        return None
    seat = f"窓口の席の会話 {a.get('session') or '-'} はもう終わっている"
    take = ("窓に打たずに済ませるなら、依頼元が --take <タスク番号> --ask <会社>/<受ける仕事> で順番待ちのタスクをほかの部署へ回す"
            "（受ける仕事と順番待ちは --tree に出る）")
    if pane is None:
        return f"{seat}。窓口の窓に会話が居ないので、本社で会話を起動して --desk で席に付くまで渡らない。{take}"
    if not other:
        return (f"{seat}。窓 {pane} の会話を特定できない（{term.NAME} が会話の id を出していない）。その会話が --desk で席に付くまで"
                f"渡らない。{take}")
    if dest_inbox and place_dir and wake.vacant_watcher(dest_inbox, place_dir) == other:
        return (f"{seat}。窓 {pane} の会話 {other} は席に付いていないが、席が空いたときの待ち受けがその会話を再開させ、窓口宛ての物が"
                "届いたことと --desk で席に付く手を知らせる（その会話が --desk を打てば、そのターンの終わりの待ち受けが渡す）")
    return (f"{seat}。窓 {pane} の会話 {other} は席に付いていないので、その会話のターンの終わりにも窓口の待ち受けは張られない。"
            "その会話には、席が空いたときに再開させる待ち受けもまだ居ない"
            + ("（席が空いてからターンを終えていないか、前の版の works-dispatch）。" if os.name != "nt" else
               "（Windows では、席の会話の処理が動いているかを確かめる手段が無いので張らない）。")
            + take)


# 待ち受けが渡さずに待つ訳のうち、すぐ替わる物（待ち受けが 5 秒ごとに試し直して自分で抜ける）。この訳では会話を起動し直さない（待ち受けの
# /clear とぶつからないように）。中身は wake_hook.clear_now の訳の頭（窓の入力フィールドが見えない・打ちかけの字が在る）。
# 子のタスクの回答待ちと裏の処理は、何時間も替わらないことがあるので入れない（今の版の待ち受けはこの 2 つでは止めずに渡す。ログにこの
# 訳が在れば前の版の待ち受けなので、会話を起動し直して今の版の待ち受けに張り替える。2026-10-18 に claude-plugins の割り振りが子のタスクの
# 回答待ちで半日止まり、--nudge が「訳がすぐ替わる」で何もしなかった）
PASSING = ("会話がまだ動いている", "窓の入力フィールド")

def wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_=None, source=None, moved=None):
    """順番待ちが渡らずに止まった部署（stuck_why）を、人の手なしに、窓に字を打たずに動かす。出す注記の並びを返す（止まっていなければ空）。
    - 受けたままのタスクを持つ会話がもう居なく、起動し直しても戻しても待ち受けが張られない形（seat_lost）なら、動かさずに手を返す。
      本社の窓口の席の会話がもう居なければ、受けたままのタスクが無くても同じく動かさず、vacant_desk の言葉を返す。
    - 窓に会話が居なければ（live_window）、attach で戻す（revive。戻った会話の始まりの待ち受けが渡す）。
    - 待ち受けが渡さない訳がすぐ替わる物（PASSING）なら動かさない（待ち受けが 5 秒ごとに試し直して自分で抜ける）。
    - ほかは、裏の会話を止めて attach で起動し直す（restart_quiet。戻った会話の始まりに今の版の待ち受けが張られて渡す）。会話が動いている・
      入力フィールドに人の打ちかけの字が在る・裏の処理を残しているときは起動し直さず、その訳を返す。
    以前は窓にプラグインの読み直し（/reload-plugins）と 1 行（ターンを 1 つ回す知らせ）を打っていた（2026-10-19 の 06:04 に割り振りへ打った
    1 行は、前の版の待ち受けが同じ訳でまた止めたので、読み直しを足した）。起動し直すと会話は今の版のプラグインを読み込むので、読み直しは
    要らない。窓に直に打たないのは持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」（タスク番号 9dccfe）。
    動かしたかは受信箱のログに kind nudged で残し、動かしたら moved（並び）に True を足す。以前は「部署の窓に 1 文打つ」と持ち主に
    打たせていた（2026-10-17 の割り振り・説明書）。"""
    why = stuck_why(dest_inbox, place_dir, dept)
    if not why:
        return []
    head = f"宛先の部署 {where} の順番待ちが止まっていた（{why}）"
    first_id = (wake.queued(dest_inbox, place_dir) or [{}])[0].get("id")

    def logged(status, detail):
        deliver.log(dest_inbox, {"id": first_id, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                                 "why": why, "status": status, "detail": detail})
    pane = live_window(dept, ports)
    lost = seat_lost(dept, pane) or vacant_desk(dept, pane, dest_inbox, place_dir)
    if lost:
        logged("failed", lost)
        return [f"{head}。{lost}"]
    if pane is None and dept.get("head_office"):
        said = "窓口の窓に会話が居ない。窓口は手前の会話で attach では戻せないので、本社のペインで窓口の会話を起動し直し、--desk で席に付ける"
        logged("failed", said)
        return [f"{head}。{said}"]
    if pane is None:
        pane, said = revive(dept, accounts_, ports, sessions_, source)
        logged("revived" if pane else "failed", said)
        if pane and moved is not None:
            moved.append(True)
        return [f"{head}。{said}"]
    if any(x in why for x in PASSING):
        return [f"{head}。訳がすぐ替わる物なので打たなかった（待ち受けが 5 秒ごとに試し直す）"]
    said, pane2 = restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    logged("restarted" if pane2 else "failed", said)
    if pane2 and moved is not None:
        moved.append(True)
    return [f"{head}。{said}"]


# 裏の会話を止めてから attach で戻すまでに、会話の一覧で止まったのを見る回数（1 回ごとに pause）
STOP_LOOKS = 20


def restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_=None, source=None):
    """窓に会話が居るのに待ち受けが居ない（か前の版の待ち受けが渡さずに待つ）部署の裏の会話（claude --bg）を、窓に字を打たずに
    起動し直す: 窓の attach の画面をシェルに戻し（launch.to_shell）、claude stop で止め、attach で戻す（revive）。戻った会話の始まり
    （SessionStart）に今の版の待ち受けが張られ、ログの知らせと順番待ちを渡す。会話の記録は残り、続きから再開する。(言葉, 戻った窓か None)。
    以前は窓にプラグインの読み直し（/reload-plugins）と 1 行を打ってターンを回していたが、窓に直に打つと人の打ちかけや会話の
    状態とぶつかるので、打たずに裏で起動し直す（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe）。
    起動し直さない（訳を返す）のは、本社の窓口（手前の会話で attach で戻せない）・会話が動いているか確かめの画面で止まっている・
    入力フィールドに人の打ちかけの字が在る（attach の画面を閉じると消える）・前のターンが裏の処理を残した（止めると消える。処理が
    終われば知らせでターンが回り、ターンの終わりに待ち受けが張られる）とき。"""
    a = dept["attrs"]
    name = a.get("name") or os.path.basename(dept["path"])
    if dept.get("head_office"):
        return (dept.get("talk_gone") and vacant_desk(dept, live_window(dept, ports), dest_inbox, place_dir)
                or "窓口の会話は手前の会話なので、裏で起動し直せない。窓口の会話の次のターンの終わりに待ち受けが張られる"), None
    pane = live_window(dept, ports)
    if pane is None:
        return revive(dept, accounts_, ports, sessions_, source)[::-1]
    job = a.get("job") or a.get("session")
    if not job:
        return "部署の属性に会話の id（company.job・company.session）が無いので、裏で起動し直せない", None
    try:
        status = (ports.term.agent(pane) or {}).get("agent_status")
        typed = chat.typed(ports.term.read(pane, 40, ansi=True))
    except term.Error as e:
        return f"窓 {pane} を読めないので起動し直さなかった（{e}）", None
    if status not in ("idle", "done"):
        return f"部署の会話が{'確かめの画面で人の答えを待っている' if status == 'blocked' else '動いている'}ので起動し直さなかった（ターンの終わりに待ち受けが張られる）", None
    if typed is None or (typed and not wake.own_clear(typed, a)):
        return (f"窓 {pane} の" + ("入力フィールドが見えない" if typed is None else "入力フィールドに人の打ちかけの字が在る")
                + f"ので起動し直さなかった（attach の画面を閉じると消える。字を送るか消してから --nudge {name}）"), None
    kept = wake.waiting_of(dest_inbox, place_dir) if dest_inbox and place_dir else {}
    # 控えは、その場所の会話が裏の処理を残さずにターンを終えると消える。在れば、/clear で会話の id が替わっていても今の会話の物と見る
    if kept.get("tasks"):
        return ("部署の会話は前のターンで裏の処理を残している（止めると消える）ので起動し直さなかった。処理が終われば知らせでターンが回り、"
                "ターンの終わりに待ち受けが張られる"), None
    acc = account_of(dept, accounts_)

    def put_back(said):
        # 窓を attach の画面から外した後で止めずに終える時は、窓を attach で戻す（会話もシェルも前に居ない窓を残さない）
        back, why = revive(dept, accounts_, ports, sessions_, source)
        return f"{said}。" + ("窓は attach で戻した" if back else why), None
    try:
        shell = launch.to_shell(pane, ports.term, ports.pause)
    except term.Error as e:
        return put_back(f"部署の窓 {pane} をシェルに戻せないので起動し直さなかった（{e}）")
    if not shell:
        return put_back(f"部署の窓 {pane} をシェルに戻せないので起動し直さなかった")
    # 窓の状態を見てから attach の画面を外すまでの間にターンが始まっていないかを、会話の一覧（busy・waiting）で見直す
    busy = busy_check(dept, accounts_, ports)
    if busy():
        return put_back("窓を外す間に部署の会話のターンが始まったので起動し直さなかった（ターンの終わりに待ち受けが張られる）")
    ok, said = ports.stop_session(acc.config_dir if acc else None, job)
    if not ok:
        return put_back(f"部署の会話 {job} を止められなかった（{said}）")
    stopped = False
    for _ in range(STOP_LOOKS):
        try:
            items = ports.list_sessions(acc.config_dir if acc else None)
        except chat.Error:
            break
        talk = dept_talk(dept, items)
        if not talk or talk.get("state") in ("done", "failed", "stopped"):
            stopped = True
            break
        ports.pause()
    seen = "" if stopped else "（会話の一覧で止まったのを見られないまま attach で戻した）"
    back, why = revive(dept, accounts_, ports, sessions_, source)
    if not back:
        return f"部署の会話 {job} を止めたが、戻せなかった（{why}）{seen}", None
    return (f"窓に字を打たずに、部署の裏の会話 {job} を止めて attach で起動し直した（戻った会話の始まりに今の版の待ち受けが張られ、渡す）{seen}"), back


def nudge(a, ports, cwd):
    """--nudge <部署>。順番待ちが渡らずに止まった部署を動かす（wake_stuck）。--ask が止まった部署に積むときは同じことを自分でする
    ので、これはタスクを足さずに動かす口（段取りが --tree の「止まっている」を見て打つ）。順番待ちが止まっていなくても、窓に会話が居ない
    部署は戻し（nudge_away）、受けたタスクを結果報告しないまま手の空いた部署には結果報告を促す（nudge_idle）。終了の値を返す。"""
    common = ports.git.common_dir(cwd)
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = survey(a.config, ports)
        target = deliver.find_target(companies, gitx.root_of(common) if common else None, a.nudge, None, current_role(settings, ports.git))
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    company, dept = target["company"], target["department"]
    where = f"{company['name']}/{(dept or {}).get('attrs', {}).get('name') or a.nudge}"
    dest_common = ports.git.common_dir(company["root"])
    place_dir = ports.git.git_dir(dept["path"]) if dept else None
    if not (dest_common and place_dir):
        print("\n".join(notes + [f"止めた: 「{a.nudge}」という立っている部署が無い"]))
        return 2
    dest_inbox = deliver.inbox_of(dest_common)
    why = stuck_why(dest_inbox, place_dir, dept)
    if not why:
        n = len(wake.queued(dest_inbox, place_dir))
        # 窓に会話が居なければ、順番待ちの有無によらず、--tree の「会話が居ない」（tree.away_note）と同じ見分けで戻す。以前は順番待ちが
        # 在ると「止まっていない」で何もせず、--tree は「--nudge で戻して結果報告を促す」と出していた（2026-11-03、my_notes の業務改革。タスク番号 481ed4）
        to = listener(dest_inbox, company["name"], dept["attrs"].get("name"))[0]
        if talk_away(dept, ports):
            return nudge_away(a, dept, where, dest_inbox, accounts_, ports, sessions_, company["root"], notes, to)
        if wake.pending(dept["attrs"]) and not dept.get("head_office"):
            # 窓に会話が居て、受けたタスクを結果報告していない部署。以前は順番待ちが空だと「止まっていない」で何もせず、--tree が「止まっている」
            # （会話の一覧の state が blocked）と出す部署を動かす口が --say しか無かった（2026-11-21、my_notes。タスク番号 ba1e73）
            return nudge_idle(a, dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, company["root"], notes, to)
        print("\n".join(notes + [f"{where} の順番待ち（{n} 件）は止まっていない（" + ("待ち受けが渡す）" if n else "順番待ちが空）")]))
        return 0
    if a.dry_run:
        try:
            pane = live_window(dept, ports)
            lost = seat_lost(dept, pane) or vacant_desk(dept, pane, dest_inbox, place_dir)
        except term.Error:
            lost = None
        print("\n".join(notes + [f"{where} の順番待ちが止まっている（{why}）。" + (
            f"--nudge では動かせない: {lost}" if lost else
            "窓に会話が居なければ attach で戻し、居れば窓に字を打たずに裏の会話を止めて attach で起動し直す")]))
        return 0
    moved = []
    print("\n".join(notes + wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, company["root"], moved)))
    return 0 if moved else 1


def asked_note(dept, accounts_, ports):
    """部署の会話が人の返事を待って止まっている（会話の一覧の state が blocked で、status が確かめの画面〔waiting〕でない。Claude Code の
    文書の「blocked always means the session needs something from you」。会話が問いを出してターンを終えた形）なら、その問い（最後の答えの頭）を
    出す 1 行。ほかは None。--tree の「止まっている」はこの state で、タスクを結果報告していない部署は、問いが窓にしか出ず依頼元へ届かない
    （2026-11-21、my_notes の部署が、自分で壊したフックで全部のツールを止め、窓で「この 1 コマンドを打って」と頼んだまま 5 日止まった）。"""
    acc = account_of(dept, accounts_)
    try:
        talk = dept_talk(dept, ports.list_sessions(acc.config_dir if acc else None))
    except chat.Error:
        return None
    if not talk or talk.get("state") != "blocked" or talk.get("status") == chat.WAITING or not talk.get("sessionId"):
        return None
    path = os.path.join(chat.talk_dir(acc.config_dir if acc else None, dept["path"], ports.account_env), f"{talk['sessionId']}.jsonl")
    said = chat.last_text(chat.payload_of(talk["sessionId"], path))
    return ("部署の会話は人の返事を待って止まっている（会話の一覧の state が blocked）。最後の答えの頭: "
            + (f"「{said}」" if said else f"（会話の記録 {path} の終わりに字の答えが見つからない）")
            + "。問いに答えられるのが依頼元か持ち主なら、そちらで答えを用意してから --say で渡す")


def nudge_idle(a, dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source, notes, to):
    """--nudge の、止まっていない（stuck_why が None）のに、窓に会話が居て受けたタスクを結果報告していない部署（本社の窓口を除く）。回答待ち
    （--wait）のタスクと、ターンの途中の会話は促さない。ほかは、nudge_away と同じ結果報告を促す 1 行（nudge_line）をログの知らせで置く。
    その場所の待ち受けが動いていれば（wake.watching）それが渡し、居なければ裏の会話を窓に字を打たずに起動し直す（restart_quiet。
    戻った会話の始まりの待ち受けが渡す）。会話が人の返事を待って止まっていれば、その問いも出す（asked_note）。ログに kind nudged で
    残す。終了の値を返す（部署の名前が無いか、裏の会話を起動し直さなければ 1）。タスク番号 ba1e73。"""
    held = wake.pending(dept["attrs"])
    if dept["attrs"].get(WAITING) == held:
        print("\n".join(notes + [f"{where} の番号 {held} は回答待ち（{dept['attrs'].get(WAITING_WHY) or '-'}）なので、結果報告を促さない"]))
        return 0
    busy = busy_check(dept, accounts_, ports)
    if busy():
        print("\n".join(notes + [f"{where} の会話は" + ("確かめの画面で人の答えを待っている（部署の窓で答える）" if busy.waiting else "ターンの途中")
                                 + f"なので、タスク番号 {held} の結果報告を促さない（ターンの終わりに待ち受けが張られる）"]))
        return 0
    if not to:   # 部署の名前（company.name）が無い: 待ち受けの宛先が作れず、置いても誰も読まない（--dry-run でも同じに止める）
        print("\n".join(notes + [f"止めた: {where} は部署の名前（company.name）が無いので、タスク番号 {held} の結果報告を促す 1 行をログに置けない"]))
        return 1
    asked = asked_note(dept, accounts_, ports)
    notes = notes + ([asked] if asked else [])
    listening = wake.watching(dest_inbox, place_dir)
    if a.dry_run:
        print("\n".join(notes + [f"{where} の会話は手が空いていて、タスク番号 {held} をまだ結果報告していない。結果報告を促す 1 行をログに置き、"
                                 + ("その場所の待ち受けが渡す" if listening else
                                    "待ち受けが居ないので、窓に字を打たずに裏の会話を止めて attach で起動し直す（戻った会話の始まりの待ち受けが渡す）")]))
        return 0
    notes += nudge_notice(dept, to, dest_inbox, ports, fell=False)
    if listening:
        deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": None,
                                 "why": "受けたタスクを結果報告していない", "status": "noticed", "detail": "結果報告を促す 1 行をログに置いた（待ち受けが渡す）"})
        print("\n".join(notes + [f"{where} の会話は手が空いていて、タスク番号 {held} をまだ結果報告していないので、その場所の待ち受けが促しの 1 行を渡す"]))
        return 0
    said, pane = restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                             "why": "受けたタスクを結果報告していない", "status": "restarted" if pane else "failed", "detail": said})
    print("\n".join(notes + [f"{where} の待ち受けが居ないので、{said}" if pane else
                             f"止めた: {where} の待ち受けが居ないが、裏の会話を起動し直さなかった（{said}）。促しの 1 行はログに残り、"
                             "会話の次のターンの終わりか次の始まりの待ち受けが渡す（訳が窓の打ちかけの字か読めない窓なら、窓を見てから打ち直す）"]))
    return 0 if pane else 1


def nudge_away(a, dept, where, dest_inbox, accounts_, ports, sessions_, source, notes, to):
    """--nudge の、止まっていない（stuck_why が None）のに窓に会話が居ない部署（talk_away）。結果報告していないタスクが回答待ち（--wait）で
    なければ、--ask が落ちた部署に頼むときと同じに、結果報告を促す 1 行（nudge_line）を宛先 to のログの知らせで置いてから attach で戻す
    （nudge_notice。戻った会話の始まりの待ち受けが渡す。窓には打たない。タスク番号 9dccfe・d70b23）（タスクが無くても、受けたままのタスクを済ませる会話を戻す口。PC の再起動で途中の
    部署が落ちると、順番待ちが空なら誰も戻さなかった）。結果報告し終えた部署は戻さない: する事が無く、次の --ask が戻してから依頼し、
    PR のマージを待つ部署は引数なしの dispatch が会話を戻さずに畳む。回答待ちのタスクも戻さない（順番待ちが在って渡せずに止まって
    いれば、手前の stuck_why が wake.wait_blocks で見て戻すので、ここに来るのは順番待ちが空か、今の版の待ち受けが保留にして渡す
    とき）。終了の値を返す。タスク番号 29b389・481ed4。"""
    held = wake.pending(dept["attrs"])
    n = len(wake.queued(dest_inbox, ports.git.git_dir(dept["path"])))
    # 順番待ちが在るのに止まっていない（stuck_why が None）のは、裏の会話の待ち受けが動いていて渡す形（窓に attach の画面が無いだけ）
    queue = f"順番待ち（{n} 件）は裏の会話の待ち受けが渡す" if n else "順番待ちは空"
    if not held:
        print("\n".join(notes + [f"{where} の窓に会話は居ないが、受けたタスクは結果報告済みなので戻さない（次の --ask が attach で"
                                 f"戻してから頼む。{queue}）"]))
        return 0
    if dept["attrs"].get(WAITING) == held:
        # 回答待ちのタスクに結果報告を促すと、待つと決めたタスクを急かす。渡さずに止まっていれば stuck_why が見て戻す（wake.wait_blocks）
        print("\n".join(notes + [f"{where} の窓に会話は居ないが、タスク番号 {held} は回答待ち（{dept['attrs'].get(WAITING_WHY) or '-'}）なので戻さない（"
                                 + ("順番待ちは裏の会話の待ち受けがそのタスクを保留にして渡す）" if n else
                                    "順番待ちは空。順番待ちにタスクが来たら --ask が戻し、戻った会話の待ち受けがそのタスクを保留にして渡す）")]))
        return 0
    if a.dry_run:
        print("\n".join(notes + [f"{where} の窓に会話が居ない。タスク番号 {held} をまだ結果報告していないので、結果報告を促す 1 行をログに置いて"
                                 "attach で戻す（戻った会話の始まりの待ち受けが渡す。窓には打たない）"]))
        return 0
    notes += nudge_notice(dept, to, dest_inbox, ports)
    pane, said = revive(dept, accounts_, ports, sessions_, source)
    notes.append(said)
    if pane is None:
        deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": None,
                                 "why": "窓に会話が居ない", "status": "failed", "detail": said})
        print("\n".join(notes + [f"止めた: {where} の窓に会話が居ないが、戻せなかった（促す 1 行はログに残り、会話が戻れば"
                                 "その始まりの待ち受けが渡す）"]))
        return 1
    deliver.log(dest_inbox, {"id": held, "kind": "nudged", "at": ports.now(), "place": dept["path"], "pane": pane,
                             "why": "窓に会話が居ない", "status": "revived",
                             "detail": f"{said}。結果報告を促す 1 行をログに置いた"})
    print("\n".join(notes + [f"{where} の窓に会話が居なかったので戻し、タスク番号 {held} の結果報告を促す 1 行をログに置いた"
                             "（戻った会話の始まりの待ち受けが渡す）"]))
    return 0


def _queue_inbox(item):
    """順番待ちの件のファイル（<受信箱>/queue/<場所の鍵>/<タスク番号>.json）から、その受信箱。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(item["path"])))


def _forwarded_to(ask_id, ports, cwd, companies):
    """タスク番号 ask_id が回して閉じたタスク（ログに kind forwarded の行が在る）なら、回した先をたどった、まだ終わっていないタスク番号の
    並び（ログの射影の taskcore/ledger。docs/ledger.md）。回していなければ None。ログは打った場所の会社と herdr に開いている会社の物から、
    --todo と同じく行が指すほかの会社の受信箱へたどる（開いていない会社にだけ在る回した先も見つける）。"""
    rows = _ledger(ports, cwd, companies)[1]
    if not any(r.get("kind") == "forwarded" and r.get("id") == ask_id for r in rows):
        return None
    return [i for i in ledger.forwarded_open(ledger.build(rows), ask_id) if i != ask_id]


def _ledger(ports, cwd, companies):
    """打った場所の会社と herdr に開いている会社の受信箱から、--todo と同じく行が指すほかの会社の受信箱へたどった (受信箱の並び, 全部の行)。"""
    return todo.inboxes_from(_inboxes(ports, cwd, companies), ports.git.common_dir)


def _inboxes(ports, cwd, companies):
    """打った場所の会社と、companies（会社の並び）の受信箱の並び。"""
    return [deliver.inbox_of(got) for got in [ports.git.common_dir(cwd)] + [ports.git.common_dir(c["root"]) for c in companies] if got]


def _find_queued(ask_id, config_path, ports, cwd, companies=None):
    """タスク番号 ask_id の順番待ちの件を、打った場所の会社と herdr に開いている会社の受信箱から探す。(件か None, 注記)。
    companies（survey の会社の並び）を渡せば herdr を読み直さない。"""
    notes = []
    if companies is None:
        try:
            companies = survey(config_path, ports)[4]
        except term.Error as e:
            companies = []
            notes.append(f"{term.NAME} を読めないので、打った場所の会社の順番待ちだけを探した（{e}）")
    for inbox in dict.fromkeys(_inboxes(ports, cwd, companies)):
        item = wake.find(inbox, ask_id)
        if item:
            return item, notes
    return None, notes


def _log_taken(item, record, also=()):
    """順番待ちから取った知らせを、順番待ちの在る受信箱と依頼元の受信箱（と also の受信箱）のログに足す（中止と回した先を
    両方に残す）。記録の行なので、to は辞書にする（to が字の行は待ち受けが知らせと読み、宛先の会話を再開させる。設計の 3.1）。"""
    boss_inbox = (item.get("marks") or {}).get("boss-inbox")
    _log_each([_queue_inbox(item), boss_inbox, *also], record)


def log_goal_link(goal, ask_id, by, ports):
    """--ask … --under <目標>: タスクの行を書いた時（同じ中身のタスクを使い回した時はそのタスク番号で）に、タスクを目標に結ぶ goal_link の行を、目標の最初の行が在る受信箱
    （goal の inbox。goals.for_ask）に書く。目標の無いタスク（--single・内部の呼び元）は何も書かない。"""
    if goal and goal.get("goal"):
        deliver.log(goal["inbox"], G.link_row(deliver.new_id(ports.now()), ports.now(), ask_id, goal["goal"], by))


def _log_ask(inbox, boss_inbox, record):
    """タスクの行を、打った場所の受信箱と、依頼元の受信箱（boss-inbox）の両方に書く。ほかの会社の clone で打ったタスクを、打った場所の
    受信箱にだけ書くと、依頼元の部署の --done・Stop フック・待ち受け（asked_open・open_children）が自分の受信箱だけを読むので、
    回答待ちのタスクを見落とし、部署を畳めた。"""
    deliver.log(inbox, record)
    if boss_inbox and boss_inbox != inbox:
        _log_each([boss_inbox], record)


def _log_each(inboxes, record):
    """在る受信箱のそれぞれのログに 1 行ずつ足す（同じ受信箱には 1 行だけ）。"""
    for inbox in dict.fromkeys(x for x in inboxes if x and os.path.isdir(x)):
        deliver.log(inbox, record)


def take(a, ports, cwd, task):
    """--take <タスク番号>。順番待ちの 1 件を、積んだ順を飛ばして取り出す（2d707e）。--ask を添えなければ、打った部署（その順番待ちの
    持ち主）が今受ける（待ち受けが渡すときと同じに、依頼元の属性を書いてタスクの 1 行を出す）。--ask <宛先>（と --task・--branch）を
    添えれば、タスク番号と依頼元をそのままに、ほかの部署に頼み直す（担当が手一杯のときに、受け持ちの名前の付いた作業へ回す。結果報告は
    元の依頼元に返る）。--text は回す側の添え書きで、元の本文の前に置く。取り出しと回した先はログに kind taken で残す。終了の値を返す。"""
    if a.ask is None:
        return _take_here(a, ports, cwd)
    item, notes = _find_queued(a.take, a.config, ports, cwd)
    if item is None:
        print("\n".join(notes + [f"止めた: タスク番号 {a.take} はどの順番待ちにも無い（もう渡ったか、中止された）"]))
        return 2
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.take} を順番待ち（{os.path.dirname(item['path'])}）から取り、{a.ask} に頼み直す"
                                 f"（依頼元 {(item.get('marks') or {}).get('boss') or '-'} はそのまま）"]))
        return 0
    if not wake.pull(item):
        print("\n".join(notes + [f"止めた: タスク番号 {a.take} はほかが先に取った"]))
        return 2
    marks = item.get("marks") or {}
    brief = item.get("file")
    if a.text:
        # 回す側の添え書き（担当が回したこと・避けるファイルなど）を、元のタスクの本文の前に置く
        try:
            body = pathlib.Path(brief).read_text(encoding="utf-8")
        except (OSError, TypeError) as e:
            wake.put_back(item)
            print(f"止めた: タスク番号 {a.take} のタスクのファイルを読めないので、元の順番待ちに戻した（{e}）")
            return 2
        common = ports.git.common_dir(cwd)
        brief = deliver.put(deliver.inbox_of(common) if common else _queue_inbox(item), f"{item.get('id')}-ask.md",
                            deliver.wrap(a.text, body))
    ns = argparse.Namespace(**{**vars(a), "brief": brief, "text": None, "ask_id": item.get("id"), "title": item.get("title"),
                               "from_boss": {k: v for k, v in marks.items() if k == "boss" or k.startswith("boss-")}})
    sent = {}
    rc = ask(ns, ports, cwd, task, sent)
    if rc != 0 and not sent:
        wake.put_back(item)
        if a.text:
            # 添え書きを足した本文は元のタスクのファイルと同じ名前に書くので、戻すタスクは元の本文に戻す（重ねて包まないように）
            try:
                pathlib.Path(item["file"]).write_text(body, encoding="utf-8")
            except OSError as e:
                print(f"注記: タスクのファイルを元の本文に戻せなかった（{e}）。添え書きの付いたまま順番待ちに在る")
        print(f"タスク番号 {a.take} を {a.ask} に頼み直せなかったので、元の順番待ちの同じ場所に戻した")
        return rc
    # 0 以外でも、タスクが宛先に届いていれば（部署の会話は起動したが窓につなげなかったなど）戻さない。戻すと同じタスクが 2 度渡る
    _log_taken(item, {"id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "to": {"ask": a.ask}, "name": a.task, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    return rc


def _take_here(a, ports, cwd):
    common = ports.git.common_dir(cwd)
    attrs = ports.attrs(cwd) if common else {}
    if not attrs.get("role"):
        print(f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role が無い）。ほかの部署の順番待ちから回すなら --ask <宛先> を添える")
        return 2
    inbox, place_dir = deliver.inbox_of(common), ports.git.git_dir(cwd)
    with wake.ask_lock(inbox, place_dir):   # 待ち受けが同じ間に順番待ちのタスクを渡して、属性を書き換えないように
        return _take_locked(a, ports, cwd, common, inbox, place_dir)


def _take_locked(a, ports, cwd, common, inbox, place_dir):
    attrs = ports.attrs(cwd)
    held = wake.pending(attrs)
    if held:
        print(f"止めた: タスク番号 {held} をまだ結果報告していない（依頼元の属性は 1 組なので、結果報告してから取る。今のタスクを手放して回すなら、"
              f"ほかの部署から --take {a.take} --ask <宛先>）")
        return 2
    item = wake.find(inbox, a.take)
    if item is None or os.path.dirname(item["path"]) != wake.queue_dir(inbox, place_dir):
        print(f"止めた: タスク番号 {a.take} はこの部署の順番待ちに無い（ほかの部署の物を回すなら --ask <宛先> を添える）")
        return 2
    skipped = [q.get("id") for q in wake.queued(inbox, place_dir)]
    skipped = skipped[:skipped.index(a.take)] if a.take in skipped else []
    if a.dry_run:
        print(f"タスク番号 {a.take} を順番待ちから取り、この部署で今受ける（先に積まれた {len(skipped)} 件を飛ばす）")
        return 0
    if not wake.pull(item):
        print(f"止めた: タスク番号 {a.take} はほかが先に取った")
        return 2
    provision.mark(cwd, gitx.root_of(common), item.get("marks") or {}, ports.git)
    _log_taken(item, {"id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "to": {"name": attrs.get("name"), "role": attrs.get("role")}, "skipped": skipped, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join([f"タスク番号 {a.take} を順番待ちから取った（先に積まれた {len(skipped)} 件" + (f"〔{'・'.join(skipped)}〕" if skipped else "")
                      + "は順番待ちに残る）。このタスクを今受ける:", item.get("line") or wake.wake_text([item])]))
    return 0


def withdraw(a, ports, cwd):
    """--withdraw <タスク番号>。順番待ちの 1 件を中止する（渡さずに消し、順番待ちの在る受信箱と依頼元の受信箱のログに kind withdrawn で
    残す。依頼元が中止を頼んだときや、段取りが同じタスクを別の道で出し直したとき）。順番待ちに無ければ、ログがまだ開いていると
    出すタスクを、中止の行を足して閉じる（_withdraw_stray）。終了の値を返す。"""
    try:
        companies, notes = survey(a.config, ports)[4], []
    except term.Error as e:
        companies, notes = [], [f"{term.NAME} を読めないので、打った場所の会社と、そのログがたどれる会社だけを探した（{e}）"]
    item = _find_queued(a.withdraw, a.config, ports, cwd, companies)[0]
    found = rows = None
    if item is None:   # herdr に開いていない会社の順番待ちも、ログがたどれれば探す
        found, rows = _ledger(ports, cwd, companies)
        item = next((got for got in (wake.find(x, a.withdraw) for x in found) if got), None)
    if item is None:
        return _withdraw_stray(a, ports, cwd, found, rows, notes)
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.withdraw} を順番待ち（{os.path.dirname(item['path'])}）から中止する"]))
        return 0
    if not wake.pull(item):
        print("\n".join(notes + [f"止めた: タスク番号 {a.withdraw} はほかが先に取った"]))
        return 2
    _log_taken(item, {"id": item.get("id"), "kind": "withdrawn", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {a.withdraw} を順番待ちから中止した（ログに残した）"]))
    return 0


def _withdraw_stray(a, ports, cwd, found, rows, notes):
    """順番待ちに無いのに、ログの射影が開いている（順番待ち・進行中・回答待ち）と出すタスクを、中止の行を足して閉じる。
    ログに閉じる行の無いまま、順番待ちの件が消えた（--withdraw の無かった 2026-10-17 の朝に、段取りが my_notes の 6 件を手で
    動かした）か、受けた部署の作業場が結果報告せずに消えた（my_notes の 75aeee）タスクで、閉じないと --todo に開いている物として残り続ける。
    古い行は書き換えず、行を足す（docs/ledger.md）。行には前の状態（was）と訳（why）を書く。受けた部署がまだそのタスクを受けていれば
    （属性のタスクがその番号で、まだ結果報告していない）閉じない。確かめと書き込みは、その部署の待ち受けと同じ錠の中でする（待ち受けは
    順番待ちの件を消してから属性を書くので、その間に確かめると、渡している最中のタスクを閉じてしまう）。"""
    i = a.withdraw
    t = ledger.build(rows)["tasks"].get(i)
    if t is None:
        print("\n".join(notes + [f"止めた: タスク番号 {i} はどの順番待ちにも、読んだログにも無い（短い 6 桁でなく、長いタスク番号で渡す）"]))
        return 2
    if t["state"] not in ("queued", "working", "waiting"):
        print("\n".join(notes + [f"止めた: タスク番号 {i} はどの順番待ちにも無く、ログではもう閉じている（{t['label']}）"]))
        return 2
    place = ledger.received_at(rows, i)
    there = bool(place) and os.path.isdir(place)
    common = ports.git.common_dir(place) if there else None
    lock = wake.ask_lock(deliver.inbox_of(common), ports.git.git_dir(place)) if common else contextlib.nullcontext()
    with lock:
        if there and wake.pending(ports.attrs(place)) == i:
            print("\n".join(notes + [f"止めた: タスク番号 {i} は {place} の部署がまだ受けている（中止するなら、その旨を --note {i} で足す）"]))
            return 2
        why = ("順番待ちの置き場に無い" if t["state"] == "queued" else
               f"受けた作業場 {place} がもう無い" if place and not there else
               f"受けた作業場 {place} の部署は、今はこのタスクを受けていない" if place else "受けた作業場がログに無い")
        if a.dry_run:
            print("\n".join(notes + [f"タスク番号 {i} は、{why}ので、ログで「{t['label']}」と出るタスクを中止で閉じる"]))
            return 0
        # タスクの行の在る受信箱のそれぞれに足す（頼んだ会社と受けた会社）
        _log_each([x for x in found if any(ledger.subject(r) == i for r in deliver.records(x))],
                  {"id": i, "kind": "withdrawn", "at": ports.now(), "was": t["state"], "why": why,
                   "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {i} は、{why}ので、ログで「{t['label']}」と出るタスクを中止で閉じた（ログに行を足した）"]))
    return 0


def first(a, ports, cwd):
    """--first <タスク番号>。順番待ちの 1 件を、その順番待ちの先頭に回す（急ぐ物を先にする。渡すのは今までどおり待ち受けで、今のタスクの
    結果報告の後）。後から回した物ほど前に並ぶ。ログに kind reordered で、追い越した件と一緒に残す。終了の値を返す。"""
    item, notes = _find_queued(a.first, a.config, ports, cwd)
    if item is None:
        print("\n".join(notes + [f"止めた: タスク番号 {a.first} はどの順番待ちにも無い（もう渡ったか、中止された）"]))
        return 2
    line = [q.get("id") for q in wake.listed(os.path.dirname(item["path"]))]
    passed = line[:line.index(a.first)] if a.first in line else []
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.first} を順番待ち（{os.path.dirname(item['path'])}）の先頭に回す（{len(passed)} 件を追い越す）"]))
        return 0
    if not wake.pull(item):
        print("\n".join(notes + [f"止めた: タスク番号 {a.first} はほかが先に取った"]))
        return 2
    wake.put_back({**item, "front": ports.now()})
    _log_taken(item, {"id": item.get("id"), "kind": "reordered", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "passed": passed, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {a.first} を順番待ちの先頭に回した（{len(passed)} 件" + (f"〔{'・'.join(passed)}〕" if passed else "")
                              + "を追い越した。ログに残した）。今のタスクの結果報告の後に待ち受けが渡す"]))
    return 0


def note_line(ask_id, note_id, sender, text, file):
    """今受けているタスクへの足しを、部署の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"タスクの足しです（タスク番号 {ask_id} への、{sender} から。足しの番号 {note_id}）: {body} "
            "今のタスクの進め方に入れて続ける（足しに別の結果報告はしない。今のタスクの結果報告にまとめる。中止なら、そこで止めて、"
            "どこまで済んだかを結果報告で返す）。")


def _sender(a, ports, cwd, sessions_):
    """--note と --say を打った会話の (会話の id, 名前, ログの by)。名前は --from-name、打った場所の部署の名前、会話の一覧の名前の順。
    アカウントは --from-account、無ければ会話の一覧で引いた物。"""
    sid = chat.session_of(ports.env)
    found_account, found_name = ports.caller(sessions_)
    name = a.from_name or place_name(cwd, sid, ports) or found_name
    return sid, name, {"name": name, "account": a.from_account or found_account, "session": sid, "place": cwd}


def _inbox_company(inbox, companies, ports):
    """受信箱 inbox を持つ会社（companies の 1 つ）。無ければ None。"""
    for c in companies:
        common = ports.git.common_dir(c["root"])
        if common and os.path.realpath(deliver.inbox_of(common)) == os.path.realpath(inbox):
            return c
    return None


def note_gates(ports, settings, companies, here_root, dest, payload):
    """足し（--note）のゲート: 打った場所の会社（here_root がルートの会社）と、足す先の会社（dest。順番待ちの在る会社か、タスクを
    受けている部署の会社）の会社の形の頭の note_check を、その会社の origin の既定のブランチの中身で走らせる（--ask の ask_check と同じ
    場所の作り方）。同じ会社は 1 度だけ。payload に from_company・to_company・side（from か to）・version を足して標準入力に渡す。
    (止めた訳の並び, 注記の並び)。止めた訳が空なら通した。会社の足しの決まり（my_notes の「## 持ち主の言葉」「## 司令塔の見立て」の
    見出しの印）を、その会社のフックが見えない所（ほかの会社の会話・フックの外・変数を挟んだコマンド）から打った足しにも効かせる
    （タスク 6b548f）。"""
    here = next((c for c in companies if here_root and os.path.realpath(c["root"]) == os.path.realpath(here_root)), None)
    sides = [(dest, "to")] + ([(here, "from")] if here is not None and (dest is None or here["root"] != dest["root"]) else [])
    bad, said_all = [], []
    for company, side in sides:
        if company is None:
            continue
        try:
            info = tree.read_info(company["root"], settings, ports.git)
        except (gitx.GitError, OSError) as e:   # 会社の形を読めなければ、検査を緩めないように足さない
            bad.append(f"会社 {company['name']} の会社の形を読めないので、足しのゲート（note_check）を確かめられず足さない（{e}）")
            continue
        shape = role.load(info["path"], info["text"])
        if shape["note_check_bad"]:
            bad.append(f"会社 {company['name']} の会社の形の note_check の形が違うので、検査を緩めないように足さない（{shape['note_check_bad']}）")
            continue
        check = shape["note_check"]
        if not check:
            continue
        given = {**payload, "from_company": here["name"] if here else None, "to_company": dest["name"] if dest else None,
                 "side": side, "version": own_version()}
        try:
            with tools.place(company["root"], ports.git) as (place, said):
                code, out = deliver.gate(check, place, given, subprocess.run)
        except (gitx.GitError, OSError) as e:
            code, out, said = 1, str(e), None
        if said:
            said_all.append(said)
        if code != 0:
            bad += [f"会社 {company['name']} の足しのゲート（会社の形の note_check: {check}）が通さなかった（終了の値 {code}）"] \
                + [f"  {x}" for x in out.splitlines()]
    return bad, said_all


def note(a, ports, cwd):
    """--note <タスク番号>（--text か --brief）。タスク番号のタスクに、変更・足し・中止を届ける。順番待ちに積まれていれば、その件に足しを
    添える（渡すときにタスクの 1 行と一緒に出る）。部署が今受けている（未結果報告の）タスクなら、宛先の会社のログに足しの知らせ
    （kind note）を足し、部署の待ち受けが渡す（--say と同じ _say_handoff。ターンの途中ならターンの終わりの待ち受けが渡し、待ち受けが
    居なければ窓の無い会話は attach で戻し、手が空いた会話は裏で起動し直して、会話の始まりの待ち受けが渡す）。部署の窓には打たない
    （持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・d70b23）。打った場所・依頼元・宛先の
    受信箱のログに kind note で残す。終了の値を返す。"""
    body = text_of(a, "--note", "足し")
    if body is None:
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    inbox = deliver.inbox_of(common)
    sid, name, by = _sender(a, ports, cwd, sessions_)
    sender = name or "名の無い会話"
    note_id = deliver.new_id(ports.now())
    item, more = _find_queued(a.note, a.config, ports, cwd, companies)
    notes += more
    gate = {"note": note_id, "ask": a.note, "body": body, "from": name, "from_session": sid}
    if item is not None:
        bad, said = note_gates(ports, settings, companies, gitx.root_of(common), _inbox_company(_queue_inbox(item), companies, ports),
                               {**gate, "to": None, "role": None})
        notes += said
        if bad:
            print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
            return 2
        if a.dry_run:
            print("\n".join(notes + [f"タスク番号 {a.note} は順番待ち（{os.path.dirname(item['path'])}）に在る。渡すときの 1 行に足しを添える"]))
            return 0
        if not wake.pull(item):
            print("\n".join(notes + [f"止めた: タスク番号 {a.note} は今ちょうど渡った。もう一度打つと、受けた部署に足しを届ける"]))
            return 2
        path = deliver.put(inbox, f"{note_id}-note.md", body)
        line = note_line(a.note, note_id, sender, body, path)
        wake.put_back({**item, "line": f"{item.get('line') or wake.wake_text([item])}\n{line}",
                       "notes": (item.get("notes") or []) + [{"id": note_id, "file": path, "from": sender, "at": ports.now()}]})
        _log_taken(item, {"id": note_id, "kind": "note", "ask": a.note, "at": ports.now(), "status": "queued", "from": by,
                          "file": path}, also=[inbox])
        print("\n".join(notes + [f"足し {note_id} → タスク番号 {a.note}（順番待ちに在る）  渡すときの 1 行に添えた", f"- 本文: {path}"]))
        return 0
    held = [(c, d) for c in companies for d in c["departments"] if d["attrs"].get("ask") == a.note]
    if not held or held[0][1]["attrs"].get("delivered") == a.note:
        leaves = _forwarded_to(a.note, ports, cwd, companies)
        if leaves is not None:
            # 回して閉じたタスク（--forward）: 回した先をたどり、まだ終わっていない先に足す（社長室の足しが「もう結果報告した」で止まった）
            if len(leaves) == 1:
                print("\n".join(notes + [f"タスク番号 {a.note} は回して閉じたタスクなので、回した先の番号 {leaves[0]} に足す"]))
                return note(argparse.Namespace(**{**vars(a), "note": leaves[0]}), ports, cwd)
            if not leaves:
                print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先もみな閉じた（足すなら新しいタスクとして "
                                         "--ask で頼む）"]))
                return 2
            print("\n".join(notes + [f"止めた: タスク番号 {a.note} は回して閉じたタスクで、回した先の開いているタスクが {len(leaves)} 件ある。"
                                     "どれに足すかを決めて、その番号で打ち直す"] + [f"  {x}" for x in leaves]))
            return 2
    if not held:
        print("\n".join(notes + [f"止めた: タスク番号 {a.note} はどの部署も受けておらず、どの順番待ちにも無い（会社が {term.NAME} に開いているか、"
                                 "タスク番号を確かめる）"]))
        return 2
    company, dept = held[0]
    where = f"{company['name']}/{dept['attrs'].get('name') or dept['branch']}"
    if dept["attrs"].get("delivered") == a.note:
        print("\n".join(notes + [f"止めた: {where} はタスク番号 {a.note} をもう結果報告した（足すなら新しいタスクとして --ask で頼む）"]))
        return 2
    bad, said = note_gates(ports, settings, companies, gitx.root_of(common), company,
                           {**gate, "to": dept["attrs"].get("name"), "role": dept["attrs"].get("role")})
    notes += said
    if bad:
        print("\n".join(notes + ["止めた: 足しのゲートが通さなかった"] + bad))
        return 2
    dest_common = ports.git.common_dir(company["root"])
    dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
    place_dir = ports.git.git_dir(dept["path"])
    to, heard = listener(dest_inbox, company["name"], dept["attrs"].get("name"))
    path = os.path.join(inbox, f"{note_id}-note.md")
    line = note_line(a.note, note_id, sender, body, path)
    if not (to and dest_inbox and place_dir):
        print("\n".join(notes + [f"止めた: {where} の名前（company.name）・受信箱・作業場の git の場所のどれかを引けないので、足しの知らせを置けない"
                                 "（部署の窓には打たない。--tree で部署の場所を確かめる）"]))
        return 1
    pane = None if heard else live_window(dept, ports)
    if a.dry_run:
        print("\n".join(notes + [f"足す先: {where}（タスク番号 {a.note} を受けている）  ログに知らせを足す（窓には打たない。"
                                 + ("待ち受けが渡す）" if heard else "窓に会話が居なければ attach で戻し、ターンの途中ならターンの"
                                    "終わりの待ち受けが、手が空いていれば裏で起動し直した会話の始まりの待ち受けが渡す）"),
                                 f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, f"{note_id}-note.md", body)
    start_reading(dest_inbox, place_dir, notes)
    deliver.log(dest_inbox, wake.notice(to, note_id, wake.NOTE, path, line, ports.now()))
    status, detail = "noticed", _say_handoff(dept, heard, pane, False, dest_inbox, place_dir, accounts_, ports, sessions_,
                                             company["root"])
    _log_each([inbox, dest_inbox, dept["attrs"].get("boss-inbox")],
              {"id": note_id, "kind": "note", "ask": a.note, "at": ports.now(), "status": status, "detail": detail, "from": by,
               "to": {"company": company["name"], "name": dept["attrs"].get("name"), "path": dept["path"], "pane": pane,
                      "wake": to}, "file": path})
    print("\n".join(notes + [f"足し {note_id} → {where}（タスク番号 {a.note}）  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 本文: {path}"]))
    return 0


SAY_PR = re.compile(r"^(?:(?P<company>.+)/)?#(?P<number>\d+)$")   # --say の宛先の「#番号」か「会社/#番号」（PR の番号）
SAY_COMMAND = re.compile(r"^/[A-Za-z][\w:-]*(?:\s|$)")   # --say が断る、会話のコマンドの形（/model・/exit。名前の後に / が続くパスは当たらない）


def say_line(say_id, sender, text, file):
    """返事の要らない知らせ（--say）を、宛先の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。"""
    body = text if text and "\n" not in text and len(text) <= deliver.SHORT_TEXT else f"{file} を読む。"
    return (f"知らせです（{sender} から。タスク番号 {say_id}）: {body} "
            "返事は要らない（今の作業に入れて続ける。返すことがあれば、受けているタスクの結果報告に書くか、--ask で頼む）。")


def _say_target(a, ports, cwd, cfg, companies, settings):
    """--say の宛先から (会社, 部署の 1 行（tree.build の物）)。当たらなければ DeliverError。引く順は、PR の番号（「#番号」か
    「会社/#番号」。その PR のブランチの作業場）、部署の名前・前の名前・「会社/名前」・会社の名前（その会社の窓口。deliver.find_target）、
    作業場のブランチの名前（--pr・--issue で開いた、役の無い会話の作業場も引ける）。役で当たって立っている部署が無いときは止める
    （--say は部署を立てない）。"""
    common = ports.git.common_dir(cwd)
    here_root = gitx.root_of(common) if common else None
    target = a.say.strip()
    pr = SAY_PR.match(target)
    if pr:
        name = pr.group("company")
        pool = [c for c in companies if ((c["name"] == name or os.path.basename(os.path.normpath(c["root"])) == name) if name
                                         else here_root and os.path.realpath(c["root"]) == os.path.realpath(here_root))]
        if not pool:
            raise deliver.DeliverError(f"「{target}」の会社が {term.NAME} に開いていない" + (
                "" if name else "（ほかの会社の PR なら「会社/#番号」で宛てる）"))
        company = deliver.one_company(pool, pool[0]["name"])
        if cfg is None:
            raise deliver.DeliverError(f"設定を読めないので、PR #{pr.group('number')} のリポジトリを決められない"
                                       "（部署の名前かブランチの名前で宛てる）")
        try:
            info = ports.pr_info(config.repo_at(cfg, company["root"], ports.origin), int(pr.group("number"))) or {}
        except ghx.GhError as e:
            raise deliver.DeliverError(f"PR #{pr.group('number')} を読めない（{e}）") from e
        if info.get("fork"):
            # fork の PR のブランチの名前は別のリポジトリの物で、この会社の同じ名前のブランチ（main など）と取り違える
            raise deliver.DeliverError(f"PR #{pr.group('number')} は fork の PR で、ブランチの名前から作業場を引けない"
                                       "（開いた作業場のブランチの名前で宛てる）")
        head = info.get("head")
        hits = [d for d in company["departments"] if head and d.get("branch") == head]
        if len(hits) != 1:
            raise deliver.DeliverError(f"PR #{pr.group('number')} のブランチ {head or '-'} の作業場が {company['name']} に"
                                       + ("無い（--pr で開いてから打つ）" if not hits else "2 つ以上ある"))
        return company, hits[0]
    try:
        got = deliver.find_target(companies, here_root, target, None, current_role(settings, ports.git))
        if got["department"] is not None:
            return got["company"], got["department"]
        why = f"「{target}」の役の部署が立っていない（--say は部署を立てない。頼むなら --ask で頼む）"
    except deliver.DeliverError as e:
        why = str(e)
    hits = [(c, d) for c in companies for d in c["departments"] if d.get("branch") == target]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise deliver.DeliverError(f"ブランチ {target} の作業場が 2 つ以上ある（{'、'.join(c['name'] for c, _ in hits)}）。"
                                   "部署の名前か「会社/#番号」で宛てる")
    raise deliver.DeliverError(f"{why}。ブランチの名前の作業場も無い（宛先は --tree で見る）")


def _say_handoff(dept, heard, pane, plain, dest_inbox, place_dir, accounts_, ports, sessions_, source):
    """ログに置いた --say の知らせが、どう渡るか（ログの detail と画面に出す言葉）。窓には打たない。
    - 待ち受けが居れば、待ち受けが渡す。
    - 役の無い会話（--pr・--issue で開いた物）は、ターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが
      渡す（手前の会話なので、裏で起動し直せない）。
    - 窓口（本社の手前の会話）は、ターンの終わりに張られる待ち受けが渡す（裏で起動し直せない）。席の会話がもう居なければ、そうは
      ならないので、vacant_desk の言葉（席に付いていない会話を再開させる待ち受けが居るか、窓に打たずに済ませる手）を返す。
    - 部署で窓に会話が居なければ、attach で戻し（revive）、戻った会話の始まりの待ち受けが渡す。
    - 部署の会話がターンの途中なら、ターンの終わりの待ち受けが渡す。手が空いていれば、裏の会話を止めて attach で起動し直し
      （restart_quiet）、戻った会話の始まりの待ち受けが渡す。起動し直せない訳が在れば、その訳と、次のターンの終わりに渡ることを返す。"""
    if heard:
        return "待ち受けが渡す"
    if plain:
        return ("待ち受けが居ない。その会話の次のターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが渡す"
                + ("（窓に会話が居ない）" if pane is None else ""))
    if dept.get("head_office"):
        vacant = vacant_desk(dept, pane, dest_inbox, place_dir)
        return f"待ち受けが居ない。{vacant}" if vacant else \
            "待ち受けが居ない。窓口は手前の会話なので裏で起動し直さず、窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        back, said = revive(dept, accounts_, ports, sessions_, source)
        return f"窓に会話が居なかった。{said}" + ("。戻った会話の始まりに待ち受けが渡す" if back else "。会話が戻れば、その始まりに待ち受けが渡す")
    try:
        status = (ports.term.agent(pane) or {}).get("agent_status")
    except term.Error:
        status = None
    if status in ("working", "blocked"):
        return "部署の会話がターンの途中なので、ターンの終わりの待ち受けが渡す"
    said, back = restart_quiet(dept, dest_inbox, place_dir, accounts_, ports, sessions_, source)
    return said if back else f"{said}。知らせはログに置いたので、部署の会話の次のターンの終わりに待ち受けが渡す"


def asker_route(sid, entry, companies, ports):
    """待ち受けの居ない、生きた依頼元の会話（--deliver の依頼元）へ知らせを置く先。{company, dept, to, inbox, place, plain} か None。
    依頼元の会話は、部署の属性の会話（company.session）が sid の部署（本社の窓口を含む）か、会話の一覧の作業フォルダ（entry の cwd）の
    部署（本社は除く。本社には窓口のほかの会話も居る）で引く。宛先は、役の在る場所なら「会社/名前」、dispatch が開いた役の無い作業場なら
    場所の鍵（--say と同じ。wake.place_address）。役の無い本社の会話・名前の無い部署・1 つに決まらないときは None（待ち受けが張られない）。"""
    hits = [(c, d) for c in companies or () for d in c["departments"] if sid and d["attrs"].get("session") == sid]
    cwd = (entry or {}).get("cwd")
    if not hits and cwd:
        here = os.path.realpath(cwd)
        hits = [(c, d) for c in companies or () for d in c["departments"]
                if not d.get("head_office") and (here + os.sep).startswith(os.path.realpath(d["path"]) + os.sep)]   # 作業場の中のフォルダの会話も
    if len(hits) != 1:
        return None
    company, dept = hits[0]
    common, place = ports.git.common_dir(company["root"]), ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (common and place) or (attrs.get("role") and not attrs.get("name")) or (not attrs.get("role") and dept.get("head_office")):
        return None
    to = wake.address(company["name"], attrs["name"]) if attrs.get("role") else wake.place_address(place)
    return {"company": company, "dept": dept, "to": to, "inbox": deliver.inbox_of(common), "place": place, "plain": not attrs.get("role")}


def route_plan(route, pane):
    """asker_route の先へ置いた知らせが、どう渡るかの見立て（--deliver --dry-run の言葉。_say_handoff と同じ分け方）。"""
    if route["plain"]:
        return "その会話の次のターンの終わりに張られる待ち受けか、その場所で次に始まる会話の始まりの待ち受けが渡す"
    if route["dept"].get("head_office"):
        return vacant_desk(route["dept"], pane, route["inbox"], route["place"]) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
    if pane is None:
        return "窓に会話が居なければ attach で戻し、戻った会話の始まりの待ち受けが渡す"
    return "ターンの途中ならターンの終わりの待ち受けが渡し、手が空いていれば裏の会話を起動し直して、始まりの待ち受けが渡す"


def post_to_asker(route, ask_id, path, line, pane, accounts_, ports, sessions_, notes):
    """待ち受けの居ない依頼元の会話（asker_route）へ、結果報告の知らせをログに置き、--say と同じに待ち受けに渡させる（_say_handoff。
    窓には打たない。タスク番号 7714db）。ログの detail に書く言葉を返す。"""
    dept, inbox, place = route["dept"], route["inbox"], route["place"]
    if route["plain"] and not dept["attrs"].get(wake.OPENED):
        try:
            # 前の版の dispatch や手で開いた作業場には、開いた印が無い。印が無いと待ち受けが張られない（wake_hook.plain_plan）
            provision.mark(dept["path"], route["company"]["root"], {wake.OPENED: "deliver"}, ports.git)
        except (gitx.GitError, OSError) as e:
            notes.append(f"依頼元の作業場に待ち受けの印を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")
    start_reading(inbox, place, notes)
    deliver.log(inbox, wake.notice(route["to"], ask_id, "deliver", path, line, ports.now()))
    heard = wake.listening(inbox, route["to"])   # 依頼元の名前（company.boss）と違う宛先の待ち受けが居れば、起動し直さない
    if not (heard or route["plain"] or dept.get("head_office")):
        pane = live_window(dept, ports)   # 依頼元の窓（boss_window）は印だけで選ぶので、落ちた会話を見分け直す
    return _say_handoff(dept, heard, pane, route["plain"], inbox, place, accounts_, ports, sessions_, route["company"]["root"])


def say(a, ports, cwd):
    """--say <宛先>（--text か --brief）。タスクに結び付かない、返事の要らない知らせを、部署・窓口・--pr や --issue で開いた会話に届ける。
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（タスク番号 23101c。窓口が PR の会話へのタスク・再開の合図・返しを直に打って
    いた）。窓には打たず、いつも宛先の会社のログに知らせ（kind say）を足し、待ち受けが裏で渡す（_say_handoff。持ち主 2026-11-01
    「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe）。宛先は、部署なら「会社/名前」、役の無い会話なら場所の鍵
    （wake.place_address）。役の無い会話の作業場に開いた印（company.opened）が無ければ書く（待ち受けが張られるように）。
    コマンドの形の字（/model・/exit など）は断る（知らせの文の中に入るだけで効かず、効いたと取り違える）。打った場所と宛先の受信箱のログに kind say で残す。終了の値を返す。"""
    body = text_of(a, "--say", "知らせ")
    if body is None:
        return 2
    if SAY_COMMAND.match(body.lstrip()):
        print("止めた: --say はコマンド（/model・/exit など）を送らない（知らせの文の中に入るだけで効かない）。モデル・effort を替えるなら会社の形を直して --move、"
              "部署を畳むなら --retire、PR の会話を閉じるなら dispatch を引数なしで打つ。確かめの画面（許可など）は持ち主が答える")
        return 2
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: 打った場所 {cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から打つ）")
        return 2
    try:
        cfg, accounts_, sessions_, panes, companies, settings, notes = survey(a.config, ports)
        company, dept = _say_target(a, ports, cwd, cfg, companies, settings)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    inbox = deliver.inbox_of(common)
    sid, name, by = _sender(a, ports, cwd, sessions_)
    say_id = deliver.new_id(ports.now())
    where = f"{company['name']}/{dept['attrs'].get('name') or dept.get('branch') or dept['path']}"
    dest_common = ports.git.common_dir(company["root"])
    dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
    place_dir = ports.git.git_dir(dept["path"])
    attrs = dept["attrs"]
    if not (dest_inbox and place_dir):
        print("\n".join(notes + [f"止めた: {where} の受信箱か作業場の git の場所を引けない（知らせを置けない）"]))
        return 1
    plain = not attrs.get("role")
    if plain and dept.get("head_office"):
        print("\n".join(notes + [f"止めた: {where} は役の無い本社（代表の clone）で、知らせを受ける待ち受けが張られない（--desk で席に付いた窓口に宛てる）"]))
        return 2
    to = wake.place_address(place_dir) if plain else wake.address(company["name"], attrs.get("name"))
    heard = wake.listening(dest_inbox, to)
    path = os.path.join(inbox, f"{say_id}-say.md")
    line = say_line(say_id, name or "名の無い会話", body, path)
    pane = None if heard else live_window(dept, ports)
    if a.dry_run:
        if heard:
            how = "待ち受けが渡す"
        elif dept.get("head_office"):
            how = vacant_desk(dept, pane, dest_inbox, place_dir) or "窓口の会話の次のターンの終わりに張られる待ち受けが渡す"
        elif pane is None:
            how = "窓に会話が居ないので、" + ("その場所で次に始まる会話の始まりに待ち受けが渡す" if plain
                                          else "attach で戻した会話の始まりに待ち受けが渡す")
        else:
            how = ("その会話の次のターンの終わりに張られる待ち受けが渡す" if plain
                   else "ターンの終わりの待ち受けが渡す（手が空いた部署の会話は裏で起動し直す）")
        print("\n".join(notes + [f"知らせる先: {where}  ログに知らせを足す（窓には打たない。{how}）", f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, f"{say_id}-say.md", body)
    try:
        if plain and not attrs.get(wake.OPENED):
            # 前の版の dispatch が開いた作業場や手で開いた作業場には、開いた印が無い。印が無いと待ち受けが張られない（wake_hook.plain_plan）
            provision.mark(dept["path"], gitx.root_of(dest_common), {wake.OPENED: "say"}, ports.git)
        # 初めての待ち受けはログの終わりから読み始める。読んだ所が無ければ、知らせを足す前の終わりを書いておき、取りこぼさせない
        wake.start_at_end(dest_inbox, place_dir)
    except (gitx.GitError, OSError) as e:
        notes.append(f"作業場に待ち受けの印か読んだ所を書けなかった（{e}）。知らせはログに置くが、待ち受けが渡さないことがある")
    deliver.log(dest_inbox, wake.notice(to, say_id, wake.SAY, path, line, ports.now()))
    status, detail = "noticed", _say_handoff(dept, heard, pane, plain, dest_inbox, place_dir, accounts_, ports, sessions_,
                                             company["root"])
    _log_each([inbox, dest_inbox],
              {"id": say_id, "kind": "say", "at": ports.now(), "status": status, "detail": detail, "from": by,
               "to": {"company": company["name"], "name": attrs.get("name"), "branch": dept.get("branch"),
                      "path": dept["path"], "pane": pane, "wake": to}, "file": path})
    print("\n".join(notes + [f"知らせ {say_id} → {where}  {status}" + (f"（{detail}）" if detail else ""), f"- 本文: {path}"]))
    return 0


# 人の回答待ちの印（部署の属性）。値はタスク番号と訳。A2A の input-required（人の入力が要って止まっているタスク）に当たる
WAITING, WAITING_WHY = deliver.WAITING, deliver.WAITING_WHY
PARKED, parked_of = deliver.PARKED, deliver.parked_of   # 保留にしたタスク（--wait <訳> --park）


def wait_for_input(a, ports, cwd):
    """--wait <訳>。部署が今のタスクを、人の答えが要って止まっている（回答待ち）と印す。その間、止まる前のフックは結果報告を促さない。
    人がその会話に打つと、文を受けたフック（wake_hook.py --pause）が印を外す。印は結果報告でも外れる。打った場所の会社と依頼元の
    受信箱のログに kind waiting で残す。終了の値を返す。"""
    attrs = ports.attrs(cwd)
    ask = attrs.get("ask")
    why = (a.wait or "").strip()
    if not attrs.get("role"):
        print(f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。回答待ちは頼まれた部署の場所で印す")
        return 2
    if not ask or attrs.get("delivered") == ask:
        print("止めた: 結果報告していないタスクが無い（回答待ちにするタスクが無い）")
        return 2
    if not why:
        print("止めた: 何の答えを誰から待つのかを --wait に書く")
        return 2
    common = ports.git.common_dir(cwd)
    park = getattr(a, "park", False)
    if park:
        # 保留: 受けたタスクと依頼元を company.parked に移し、今のタスクを空ける（次のタスクを受けられる）。結果報告済みの印は書かない
        # （タスクはログで回答待ちのまま閉じず、--todo にも残る）。答えは --deliver --for <タスク番号> で返す
        try:
            marks, entry = deliver.park_marks(attrs, why, ports.now())
        except gitx.AttrError as e:
            print(f"止めた: {e}")
            return 2
    else:
        marks = {WAITING: ask, WAITING_WHY: why}
    try:
        provision.mark(cwd, gitx.root_of(common), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: 回答待ちの印を書けなかった（{e}）")
        return 1
    # 回答待ちをログにも残す（タスクの状態をログから読めるように。印は git の属性で、ログの射影からは見えない。docs/ledger.md）
    _log_each([deliver.inbox_of(common), attrs.get("boss-inbox")],
              deliver.park_record(attrs, cwd, why, ports.now()) if park else
              {"id": ask, "kind": "waiting", "at": ports.now(), "why": why,
               "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd}})
    if park:
        print(f"タスク番号 {ask} を回答待ちのまま保留にした（{why}）。今のタスクは空いたので、順番待ちの次のタスクをターンの終わりに待ち受けが渡す。"
              f"タスク番号 {ask} はログで回答待ちのまま閉じない。答えが出たら --deliver <要約> --for {ask} で依頼元 {entry['boss'] or '-'} へ返す")
        return 0
    print(f"タスク番号 {ask} を回答待ちにした（{why}）。止まる前のフックは結果報告を促さない。人がこの会話に打つと印が外れる。"
          "答えが出たら --deliver で返す（答えを待つ間にこの部署の順番待ちにタスクが来たら、待ち受けがこのタスクを --park と同じに保留にして"
          f"次を渡す。保留の答えは --deliver <要約> --for {ask} で返す）")
    return 0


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
    moving = attrs.get(wake.MOVE_TO) and attrs[wake.MOVE_TO] != attrs.get("account")
    if pending and not moving:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。区切りは、受けたタスクを結果報告で閉じてから印す（--move がほかのアカウントへ"
              f"移す印 company.{wake.MOVE_TO} を付けた会話だけは、結果報告の前でも印せる）")
        return 2
    common = ports.git.common_dir(cwd)
    try:
        provision.mark(cwd, gitx.root_of(common), {wake.REST: attrs.get("session") or "1"}, ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: 区切りの印を書けなかった（{e}）")
        return 1
    if pending:
        # --move が移す印を付けたが、会話がターンの途中で移せなかった。区切りの印が結果報告の後にしか打てないと、タスクが長いと移す時が
        # 来ない（2026-10-19、p3 の週の枠が尽きる前に移そうとした部署。タスク番号 20261019-004101-f39d00 の困りごと）
        print(f"区切りと印した。このターンの終わりに、待ち受けがこの会話をアカウント {attrs[wake.MOVE_TO]} へ移して起動し直し、"
              f"新しい会話にタスク番号 {ask} を渡す（会話は空にしない。移せなければ区切りの印 company.{wake.REST} を外し、この会話のまま続ける。"
              f"移す先の印 company.{wake.MOVE_TO} は残るので、次の --rest でまた試す）。新しい会話は前の会話の記憶を持たないので、"
              f"このターンを終える前に、作業場の git ディレクトリの {wake.HANDOFF}（{os.path.join(ports.git.git_dir(cwd), wake.HANDOFF)}）に"
              "引継ぎ（完了したこと・次の手）を書く。新しい会話への最初の文がそのファイルを指す")
        return 0
    print("区切りと印した。このターンの終わりに、窓の入力フィールドが空なら、機械がこの会話の窓に /clear を打って空にする"
          "（空にした後の会話の始まりに役の本文が足される。会社の形の起動の設定が起動したときと違えば、/clear の代わりに"
          "その設定で起動し直す）。人がこの会話に打つと印が外れる")
    return 0


def compact_here(a, ports, cwd, judge=None, find=None):
    """--compact [焦点]。部署か窓口の会話が、同じ仕事の前の部分が済み、続きは要約で足りるので、ここで compact してよい区切りだと印す（属性
    company.compact に場所の会話の id、company.compact-focus に焦点）。印す前に、compact の費用の元が取れるかをその場で判断する（計画
    docs/specs/2026-10-25-compact-restart-plan.md の 4.2。wake_hook.mark_judge。会話の記録は属性の会話の id から全アカウントの記録を引く
    〔chat.talk_of〕。借りるか買うかの部品の判断で、部品が無ければ文脈が COMPACT_FLOOR トークン以上か）。取れないと見たら印を書かず、
    このまま続けて次の区切りで改めて打ってよいと返す。取れると見たか、記録を読めずに決められないときは印を書き、このターンの終わりに
    待ち受け（wake_hook.py）が、窓の入力フィールドが空なら、窓に /compact <焦点> を打ち、compact の後の会話の始まりの待ち受けが印を外して、
    会話に続きをさせる 1 行を渡す。判断は受信箱のログに compact の行で残す（計画の 6 の足す 7）。--rest と違い、結果報告していないタスクが在っても
    印せる（タスクの途中の区切りのための口）。区切りかどうかとどの役が打つかは、会社の形の役の本文の決まりで判断する（ここでは決めない）。
    人がその会話に打つと印が外れる。終了の値を返す。judge・find は試験が差し替える口（mark_judge・chat.talk_of。find は会話の id とホームのフォルダを受ける）。"""
    attrs = ports.attrs(cwd)
    if not attrs.get("role") or not attrs.get("name"):
        print(f"止めた: {cwd} は部署でも窓口でもない（git の設定 company.role と company.name が無い）。compact の区切りは部署か窓口の場所で印す")
        return 2
    if not attrs.get("session"):
        print(f"止めた: {cwd} の属性に会話の id（company.session）が無く、印がこの会話の物かを待ち受けが見分けられない")
        return 2
    focus = " ".join((a.compact or "").split())
    common = ports.git.common_dir(cwd)
    inbox = deliver.inbox_of(common)
    import wake_hook   # 判断の口は待ち受けと同じ物を使う。読むのは --compact のときだけ（ほかのコマンドの起動を重くしない）
    try:
        talk = (find or chat.talk_of)(attrs["session"], ports.env.get("HOME"))
        judged = (judge or wake_hook.mark_judge)(cwd, attrs, talk)
    except Exception as e:   # 会社の形や記録が読めないなどで判断が落ちても、決められないときと同じく印を書く（計画の 4.2）
        judged = {"worth": None, "context": None, "spent": None, "compact_cost": None, "reason": None, "why": f"判断できない（{e}）"}
    row = {k: judged.get(k) for k in ("worth", "context", "spent", "compact_cost", "reason", "why")}
    got = {"cwd": cwd, "session": attrs["session"], "inbox": inbox}
    if judged["worth"] is False:   # 待ち受けが keepalive の時刻の判断で付けた印と控えは残す（それはそれで次のターンの終わりに打つ）
        wake_hook.compact_log(got, attrs, status="declined", **row)
        print(f"まだ compact の費用の元が取れない（{judged['why']}）。印を付けなかったので、このまま続けて、次の区切りで改めて打ってよい")
        return 0
    try:
        provision.mark(cwd, gitx.root_of(common), {wake.COMPACT: attrs["session"], wake.COMPACT_FOCUS: focus or None},
                       ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: compact の区切りの印を書けなかった（{e}）")
        return 1
    with contextlib.suppress(OSError):   # 待ち受けが費用の判断で付けた印の控えを消す（この印は会話が付けた物として扱わせる）
        wake.compact_forget(inbox, ports.git.git_dir(cwd))
    wake_hook.compact_log(got, attrs, status="marked", **row)
    seen = ("compact の費用の元が取れると見たので" if judged["worth"]
            else f"compact の費用の元が取れるかを決められなかった（{judged['why']}）。決められないときは印を付けるので")
    print(f"{seen}、compact の区切りと印した。このターンの終わりに、窓の入力フィールドが空なら、機械がこの会話の窓に "
          f"{chat.COMPACT}{' ' + focus if focus else ''} を打ち、完了したら続きをさせる 1 行をこの会話に渡す（打てなかったときは、"
          "compact せずに訳を添えた 1 行を渡す）。ここでターンを終える。止まる前のフックは、このターンの終わりに結果報告を促さない。続きに要ることで、"
          "焦点に書けない長いものは、このターンを終える前にファイルに書いておく。人がこの会話に打つと印が外れる")
    return 0


def finish_here(a, ports, cwd):
    """--done。畳む部署の会話が、結果報告してメインブランチに入れ終えたので片付けてよいと印す（属性 company.finished に場所の会話の id）。このターンの
    終わりに待ち受け（wake_hook.py）が --retire を会話から切り離して走らせ、会話を止めて部屋を --clean と同じ決まりで片付ける。
    断るのは、部署でない・窓口・always・会話の id が属性に無く、打った会話が部署の裏の会話とも確かめられない・結果報告していないタスクか順番待ちのタスクが在る・未コミットの変更か手元にしか無い
    commit が在る・ブランチがメインブランチに入っていない（landed。マージ済みの PR に入った物も入ったとみなす）時（commit の無い部署は入っているとみなす）。前の --retire が
    残した訳（company.retire-kept）は消す。人がその会話に打つと印が外れる。終了の値を返す。
    この部署が頼んで返事の来ていないタスクが在る時も断る（結果報告の未解決の質問の担当者に書いたタスクは数えない。asked_open）。"""
    attrs = ports.attrs(cwd)
    if not attrs.get("role") or not attrs.get("name"):
        print(f"止めた: {cwd} は部署でない（git の設定 company.role と company.name が無い）。終わりは畳む部署の場所で印す")
        return 2
    common, place = ports.git.common_dir(cwd), ports.git.git_dir(cwd)
    if not common or not place or os.path.realpath(place) == os.path.realpath(common):
        print("止めた: 窓口は畳まない。会話を空にしてよい区切りなら --rest で印す")
        return 2
    if attrs.get("lifecycle") == gitx.PERSISTENT:
        print("止めた: always の部署は畳まない。会話を空にしてよい区切りなら --rest で印す")
        return 2
    # 属性に会話の id（company.session）が無ければ、打ったこの会話が部署の裏の会話（短い id が company.job と同じ）のときだけ、この会話の
    # id で埋める（部署を立てた直後に会話のフックと書き込みがぶつかり、書かれなかった部署が在った。2026-10-20）。ほかの会話が部署の
    # 場所で打った id を書くと、部署の会話を見失う
    own = attrs.get("job") and chat.job_of(ports.env) == attrs["job"]
    talk = attrs.get("session") or (chat.session_of(ports.env) if own else None)
    if not talk:
        print("止めた: 部署の属性に会話の id（company.session）が無く、打ったこの会話が部署の裏の会話（短い id が company.job と同じ）とも"
              "確かめられないので、機械が会話を止めて畳めない。部署の会話の中から打ち直す")
        return 2
    ask = attrs.get("ask")
    if ask and attrs.get("delivered") != ask:
        print(f"止めた: 結果報告していないタスク（タスク番号 {ask}）が在る。終わりは、受けたタスクを結果報告で閉じてから印す")
        return 2
    if wake.queued(deliver.inbox_of(common), place):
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
    if not ports.is_clean(cwd):
        print("止めた: 未コミットの変更か、git に足していないファイルが在る（片付けると消える）。commit するか消してから印す")
        return 2
    root = gitx.root_of(common)
    try:
        main = ports.git.default_branch(root)
    except gitx.GitError as e:
        print(f"止めた: ブランチがメインブランチに入っているかを読めない（{e}）")
        return 1
    merged = landed(cwd, main, attrs, ports.git, ports.gh)
    if ports.unpushed(cwd, landed=lambda: merged):
        print("止めた: 手元にしか無い commit か stash が在る（片付けると消える）。メインブランチに入れてから印す")
        return 2
    if not merged:
        # 読むだけの部署がほかのブランチを detached で開いたまま打つと、そのブランチの commit で断られる。手を添える（2026-10-19 の
        # works-factory の会社で、部署が自分で手を考えた）
        here = ports.git.branch(cwd)
        print(f"止めた: ブランチがメインブランチ（origin/{main} の手元の控え）に入っておらず、先頭の commit を含む PR も {main} に"
              "マージされていない。--land で入れるか、PR で入れる会社なら PR がマージされてから印す"
              "（ほかの会話が入れたなら、git fetch してから打ち直す）"
              + ("。今はブランチに乗っていない（detached）。読むためにほかのブランチを開いたなら、自分のブランチ（部署を立てたときのブランチ）を"
                 "checkout し直してから打ち直す" if not here else
                 "。自分の commit が無くても、ほかのブランチの上に切ったブランチ（--task の --base）は、そのブランチがメインブランチに入るまで"
                 "入っていないと見る（入れるのが人の会社なら、--done を打たずに止まり、入った後に窓口が --retire で畳む）。"
                 "タスクを中止されて入れないなら、--done を打たずに、ブランチを origin に push して止まる（ブランチは origin に残り、"
                 "依頼元が --retire で畳む）"))
        return 2
    try:
        provision.mark(cwd, root, {"session": talk, wake.FINISHED: talk, wake.RETIRE_KEPT: None}, ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"止めた: 終わりの印を書けなかった（{e}）")
        return 1
    print("終わりと印した。このターンの終わりに、機械がこの会話を止め、部屋（作業場・worktree・会話・手元のブランチ）を --clean と同じ決まりで"
          "片付ける。片付けられなければ部屋を残し、訳は --clean の一覧に出る。人がこの会話に打つと印が外れる。"
          "裏の処理（run_in_background の Bash・裏のサブエージェントなど）が残っていれば、要らない物は止めてからターンを終える"
          f"（残したままなら、終わるか {wake.RETIRE_GRACE // 60} 分たつまで待ち、会話ごと止めて畳む）")
    return 0


def asked_open(inbox, attrs, cwd):
    """この部署（名前と場所）が頼んで、まだ返事（結果報告）の来ていないタスク番号の並び。タスクの行は頼んだ側の会社の受信箱に残る。
    この部署の結果報告で、未解決の質問の担当者に書いたタスク番号（handed_over）は除く。"""
    handed = handed_over(inbox, attrs)
    return [r["id"] for r in deliver.open_asks(deliver.records(inbox)) if asked_here(r, attrs, cwd) and r["id"] not in handed]


def asked_here(row, attrs, top):
    """ログのタスクの行 row を、この部署（名前と作業場 top）が出したか。行の場所は頼んだ会話の部署の場所で、作業場の下のフォルダのことも在る（前の版の行は --ask を打った所）ので、下のフォルダも当てる。"""
    sender = row.get("from") or {}
    if sender.get("name") != attrs.get("name") or not sender.get("place"):
        return False
    place, top = os.path.realpath(sender["place"]), os.path.realpath(top)
    return place == top or place.startswith(top + os.sep)


def handed_over(inbox, attrs):
    """この部署（名前）が結果報告の未解決の質問の担当者（結果報告の行の holders の ask）に書いたタスク番号の集まり。今のタスクの結果報告に限らず、順番待ちから
    受けた前のタスクの結果報告・--again で返し直した結果報告・--for で返した結果報告の分も足す（--todo のログ〔ledger.build〕も --for の行の担当者を追う）。
    届かなかった結果報告（status が failed）は数えない。結果報告の行は依頼元の受信箱（attrs の boss-inbox）に在るので、inbox と両方を見る。
    結果報告の行の場所は打った所（作業場の下のフォルダのこともある）なので、名前で当てる（タスクの側は asked_open が場所でも当てる）。
    担当者に書いたタスクの返事は、部署が畳まれても受信箱に届き、--todo がその番号で追うので、この部署が残って受けなくてよい（2026-10-20 に
    my_notes の作業の部署が、役の本文どおり業務改革への測りのタスクを担当者に書いて結果報告したのに、--done に断られて畳めなかった。
    タスク番号 20261020-054702-182900）。"""
    rows = ledger.merge(*[deliver.records(x) for x in dict.fromkeys([inbox, attrs.get("boss-inbox")]) if x and os.path.isdir(x)])
    return {q["ask"] for r in rows
            if r.get("kind") == "deliver" and r.get("status") != "failed" and (r.get("from") or {}).get("name") == attrs.get("name")
            for q in r.get("holders") or [] if isinstance(q, dict) and q.get("ask")}


def handed_open(common, attrs, cwd, g=gitx):
    """この部署が今のタスク（attrs の ask）を受けてから出したタスクのうち、ログの射影（taskcore/ledger）で答えがまだ出ていない物（ledger.awaited）の
    タスク番号の並び。返事（結果報告）が来ても、返事の未解決の質問の担当者のタスクが終わっていなければ答えは出ていない（--todo にも開いているタスクとして出る）。
    入れられない訳を別のタスクに預けた部署（--land を窓口や段取りに依頼し、その返事が「持ち主の回答待ち」の番号を担当者に書いて返った形）を、
    預けた先の答えが出るまで差し戻さないのに使う（2026-10-19 に my_notes の写しの部署が、段取りに預けた後も 3 回差し戻された。
    タスク番号 2a2001）。出したタスクは、タスクの行の cause が今のタスクの物（結果報告の前に出した物）と、cause が無く、今のタスクを結果報告した後に出した物
    （--ask は結果報告の後には cause を書かない。cause_of）。前のタスクを受けていた間に出した物と、ほかの部署のタスクは数えない。
    会社をまたいでログをたどるので、ブランチが入っていないときだけ呼び、手元の受信箱に出したタスクが無ければたどらない。"""
    ask = attrs.get("ask")

    def mine(rows):
        # 今のタスクを結果報告した時（結果報告の行は依頼元の受信箱に在る）。cause の無いタスクは、この時より後に出した物だけ数える
        done = [r.get("at") or 0 for r in rows if r.get("kind") == "deliver" and r.get("ask") == ask and not isinstance(r.get("to"), str)
                and not r.get("for") and r.get("status") != "failed"]
        after = min(done) if done else None
        return [r["id"] for r in rows if r.get("kind") == "ask" and r.get("id") and not isinstance(r.get("to"), str)
                and (r.get("cause") == ask or "cause" in r and r["cause"] is None and after is not None and (r.get("at") or 0) >= after)
                and asked_here(r, attrs, cwd)]

    # 手元と依頼元の受信箱だけで出したタスクが無ければ、会社をまたいでたどらない
    starts = [x for x in dict.fromkeys([deliver.inbox_of(common), attrs.get("boss-inbox")]) if x and os.path.isdir(x)]
    if not mine(ledger.merge(*[deliver.records(x) for x in starts])):
        return []
    _, rows = todo.inboxes_from(starts, g.common_dir)
    got = mine(rows)
    view = ledger.build(rows, questions_of=todo.questions, reminders=remind.project(rows))
    return [i for i in dict.fromkeys(got) if ledger.awaited(view, i)]


def landed(cwd, main, attrs, g=gitx, gh=ghx):
    """部署のブランチの先頭がメインブランチ main に入ったか。origin/<main> の手元の控えの祖先なら入った。祖先でなくても、先頭の commit を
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
    消えるので、成果の在りかはここでしか分からない（2026-11-01、guided-resolver の #2280。タスク番号 bc8c0b）。gh に問う鍵は landed と同じ。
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
    if not attrs.get("role") or not ask or attrs.get("delivered") != ask or attrs.get(wake.FINISHED):
        return None
    common, place = g.common_dir(cwd), g.git_dir(cwd)
    if not common or not place or os.path.realpath(place) == os.path.realpath(common):
        return None
    inbox = deliver.inbox_of(common)
    if wake.queued(inbox, place):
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
                f"with {RUN} --done (the machine stops the conversation and cleans up the room). If you are in the middle of a talk "
                f"with the owner, you may end the turn without running --done{limit}")
    # terms: english-end
    root = gitx.root_of(g.common_dir(cwd))
    info = tree.read_info(root, settings, g)
    if land.read_rules(info.get("path"), attrs.get("role"), info.get("text"))["mode"] != "ff-after-ci":
        return None
    # terms: english-begin
    return (f"Ask {attrs['ask']} is delivered, but the branch is not in the main branch (the local copy of origin/{main}). Before "
            f"you stop, land it with {RUN} --land {shlex.quote(name)} (if another conversation landed it, run git fetch origin and "
            f"then stop). If auto mode's permission check blocked --land, do not retry; ask the front desk (「窓口」) to land it with "
            f"{RUN} --ask {shlex.quote(tree.company_name(root, info))} (this send-back stays off until that ask is answered; even "
            "after a reply, it counts as unanswered until the asks of the reply's open-question holders close; both show in "
            "--todo). Writing a holder in the open questions alone does not deliver an ask to that holder. If the ask was "
            "withdrawn and you will not land, push the branch to origin and end the turn (the asker cleans up with --retire). "
            f"If you are in the middle of a talk with the owner, you may end the turn without landing{limit}")
    # terms: english-end


def delivered_at(inboxes, ask, place):
    """部署（作業場 place）がタスク ask を最初に結果報告した時刻（ログの kind deliver の行の at。--again の分より前の物）。見つからなければ None。
    結果報告の行は依頼元の受信箱に書くので、呼ぶ側が部署の会社の受信箱と依頼元の受信箱（company.boss-inbox）を渡す。"""
    times = [r["at"] for inbox in inboxes if inbox and os.path.isdir(inbox) for r in deliver.records(inbox)
             if r.get("kind") == "deliver" and r.get("ask") == ask and isinstance(r.get("at"), (int, float))
             and (r.get("from") or {}).get("place") and filex.inside((r.get("from") or {})["place"], place)]
    return min(times) if times else None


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
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            if i == len(lines) - 1 and not line.endswith("\n"):
                continue   # 改行の無い最後の行は書きかけ（Claude Code が書いている途中）。前の行までで決める
            return None   # 読めない行が人の文かもしれない。見分けられないとして、畳まずに合図の側へ倒す
        if not isinstance(row, dict) or row.get("type") != "user" or row.get("isSidechain"):
            continue
        origin = row.get("origin")
        if not isinstance(origin, dict):
            continue
        marked = True
        if origin.get("kind") != "human":
            continue
        try:
            at = datetime.datetime.fromisoformat(str(row.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
        if at > since:
            return True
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


def forwarded_ask(inbox, ask_id):
    """--deliver --for の引き当て: 受信箱のログから、回した元のタスク（id）か回した先のタスク（child）が ask_id の forwarded の行の
    最後の 1 件。無ければ None。"""
    rows = [r for r in deliver.records(inbox) if r.get("kind") == "forwarded" and ask_id in (r.get("id"), r.get("child"))]
    return rows[-1] if rows else None


def caused_ask(rows, ask_id):
    """--deliver --for の 2 つ目の引き当て: cause 付きの --ask で回した子のタスク（受けたタスクを閉じずに、未解決の質問などをほかの部署へ
    回した物）。ask_id が子の番号（kind ask の行の id）か、子を出した元の番号（その行の cause）なら、子の行の cause_boss（--ask が
    書く）か、それが無ければ元の番号の kind ask の行（依頼元の受信箱のログに在る。依頼元が部署でない会話でも、別の会社でも在る）から
    依頼元を組み立て、forwarded の行と同じ形（id と boss）で返す。無ければ None。rows は会社をまたいでたどったログの行（todo.inboxes_from）。"""
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("cause")]
    # 子の番号に当たる行を先に見る（cause で当てると、子がさらに回した孫の行を拾う）。同じタスク番号の行が何本も在れば最初の行
    # （--take で回し直した行は、回し直した部署が受けているタスクを cause に書く）
    children = [r for r in asks if r.get("id") == ask_id] or [r for r in asks if r.get("cause") == ask_id]
    if not children:
        return None
    origin = children[0]["cause"]
    if isinstance(children[0].get("cause_boss"), dict):
        return {"id": origin, "boss": children[0]["cause_boss"], "from": children[0].get("from")}
    # cause_boss を書く前の版の行: 元のタスクの行の依頼元（ログの行のファイルの置き場や作業場からたどれた受信箱に在る物だけ）
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("id") == origin and r.get("file") and r.get("from")]
    if not asks:
        return None
    sender = asks[-1]["from"]
    return {"id": origin, "from": children[0].get("from"),
            "boss": {"name": sender.get("name"), "session": sender.get("session"), "account": sender.get("account"),
                                   "pane": None, "inbox": os.path.dirname(asks[-1]["file"])}}


def sent_elsewhere(record, rows, ask_id, attrs, top):
    """--deliver --for で引き当てた行（forwarded の行か、cause 付きの子のタスクの行）を書いたのがこの部署でなければ、止める訳を返す。
    この部署なら None。この部署かは、行の from の名前が属性 company.name か前の名前（company.former-names。--handover で継いだ名前も
    入る）と同じか、from の場所がこの作業場（top）の中かで見る（from の無い前の版の行は通す）。ほかの部署が回したタスク番号を --for に渡すと、その部署の依頼元へ届く（2026-10-18 の割り振り。点検から
    受けたタスク 481db2 の要約を --for 481db2 で返そうとし、届け先が割り振り自身に決まった。my_notes の段取りのタスク b54685）。"""
    sender = record.get("from")
    if not isinstance(sender, dict):
        return None
    if attrs.get("name") and sender.get("name") in [attrs["name"]] + gitx.former_names(attrs):
        return None
    place = sender.get("place")
    if place and top and (os.path.normpath(place) == os.path.normpath(top)
                          or os.path.normpath(place).startswith(os.path.normpath(top) + os.sep)):
        return None
    lines = [f"止めた: タスク番号 {ask_id} を回したのはこの部署（{attrs.get('name') or top}）でなく {sender.get('name') or place or '-'}。--for は、"
             "この部署が回したタスクの答えを、この部署の依頼元へ返す口。この部署が受けたタスクの答えは、そのタスクを受けている間に --for を"
             "付けずに --deliver で返す"]
    done = [r for r in rows if r.get("kind") == "deliver" and r.get("ask") == ask_id and r.get("status") != "failed" and not r.get("for")]
    if done:
        lines.append(f"- タスク番号 {ask_id} は、{(done[-1].get('from') or {}).get('name') or '-'} が結果報告 {done[-1].get('id')} で返して閉じている。"
                     "この要約は送らない")
    return "\n".join(lines)


def delivered_already(attrs):
    """今受けているタスク（company.ask）を結果報告した後に、--again も --for も無く --deliver を打ったときの、止める訳。前は黙って同じタスク番号へ
    2 通目を送り、ほかのタスクの要約が完了したタスクの結果報告として依頼元に届いた（2026-10-18 の割り振り。タスク番号 311e99 の結果報告の 26 秒後に、
    別のタスク 481db2 の要約を --for を付けずに送った。my_notes の段取りのタスク b54685）。"""
    ask = attrs["ask"]
    inbox = attrs.get("boss-inbox")
    if inbox and os.path.isdir(inbox) and any(r.get("kind") == "forwarded" and r.get("id") == ask for r in deliver.records(inbox)):
        return (f"止めた: 今のタスク（タスク番号 {ask}）は --forward で回して閉じた。回した先の結果か問いを返すなら --for {ask} を付けて打ち直す"
                "（--again は要らない）")
    lines = [f"止めた: 今のタスク（タスク番号 {ask}）はもう結果報告した。この要約がそのタスクの続き（結果報告の後に出た、判断の要ること・直し）なら、"
             "下のタスクの本文と送った要約を見比べてから --again を付けて打ち直す。ほかのタスクの答えなら、そのタスク番号を --for に渡す"
             "（この部署が --forward で回して閉じたタスクか、この部署がタスクを受けている間に --ask で回したタスク）。この部署が前に受けたタスクの要約は送らない"
             "（そのタスクは、受けていた間の結果報告か、回した先の部署の結果報告で閉じている）"]
    if inbox and os.path.isdir(inbox):
        body = os.path.join(inbox, f"{ask}-ask.md")
        if os.path.isfile(body):
            lines.append(f"- タスクの本文: {body}")
        sent = [r for r in deliver.records(inbox) if r.get("kind") == "deliver" and r.get("ask") == ask and r.get("file")
                and not r.get("for") and r.get("status") != "failed"]
        if sent:
            lines.append(f"- 送った要約: {sent[-1]['file']}")
    return "\n".join(lines)


def for_attrs(attrs, record):
    """回して閉じたタスクへ結果報告するときの属性: 受けたタスクと依頼元を forwarded の行の物に替える（ほかの属性は今の場所の物）。"""
    return {**attrs, "ask": record["id"], **{k: (record.get("boss") or {}).get(f) for k, f in BOSS_FIELDS.items()}}


def ledger_asks(attrs, ports, cwd):
    """ログの、届いたタスクと閉じていないリマインダーの番号の集まり（結果報告の未解決の質問の担当者を確かめる）。打った場所の会社と依頼元の
    受信箱から、--todo と同じく行が指すほかの会社の受信箱へたどる（ほかの会社に回したタスクも担当者に書ける）。届かなかったタスク（failed）は
    --todo が閉じた物と見て追わないので入れない。リマインダーは、後でしか起きない事を追う疑問の担当者に書け、閉じるまで --todo が
    続きとして追う。閉じたリマインダーは追う物が無いので入れない（my_notes のタスク 20261020-195701-cbef3b）。"""
    common = ports.git.common_dir(cwd)
    starts = ([deliver.inbox_of(common)] if common else []) + ([attrs["boss-inbox"]] if attrs.get("boss-inbox") else [])
    rows = todo.inboxes_from(starts, ports.git.common_dir)[1]
    view = ledger.build(rows, reminders=remind.project(rows))
    return ({i for i, t in view["tasks"].items() if t["state"] != "failed"}
            | {i for i, r in view["reminders"].items() if not r["closed"]})


def deliver_summary(a, ports, cwd):
    """--deliver。終了の値を返す（2 は要約の項目が足りず送らなかった）。--for <タスク番号> なら、--forward で回して閉じたタスクか、cause
    付きの --ask で回した子のタスクの元のタスクの依頼元へ返し、今受けているタスク（company.ask）は閉じない。"""
    attrs = ports.attrs(cwd)
    if not attrs.get("role"):
        print(f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。結果報告は頼まれた部署の場所から返す")
        return 2
    for_ask = getattr(a, "for_ask", None)
    mine = attrs   # この部署の属性（--for でタスクと依頼元を替える前の物）
    shelved = next((p for p in parked_of(attrs) if p["id"] == for_ask), None) if for_ask else None
    if shelved:
        # 保留にしたタスク（--wait --park）へ返す: タスクと依頼元を保留の件の物に替える（今受けているタスクは閉じない）
        attrs = {**attrs, "ask": shelved["id"], **{k: shelved.get(k) for k in BOSS_KEYS}}
    elif for_ask:
        common = ports.git.common_dir(cwd)
        record = forwarded_ask(deliver.inbox_of(common), for_ask) if common else None
        rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)[1] if common else []
        if not record and common:
            record = caused_ask(rows, for_ask)
            why = record and sent_elsewhere(record, rows, for_ask, attrs, ports.git.toplevel(cwd) or cwd)
            if why:
                print(why)
                return 2
            if record and record["id"] not in deliver.closed_ids(rows):
                # 依頼元への知らせの行は元の番号を閉じたと読まれる。元のタスクを受けている部署がまだ結果報告していないなら、その結果報告で返す
                print(f"止めた: タスク番号 {for_ask} の元のタスク（タスク番号 {record['id']}）がまだ結果報告されていない。--for は元のタスクを結果報告した後に"
                      "届いた子のタスクの答えを返す口なので、答えは元のタスクの結果報告に含めて返す")
                return 2
        if not record:
            print(f"止めた: タスク番号 {for_ask} を回した行がログに無い（この会社の受信箱の kind forwarded の行も、cause 付きの kind ask の行と"
                  "その元のタスクの行も無い）。--for には、--ask … --forward で回した元の番号か回した先の番号、または cause 付きの --ask で"
                  "回した子の番号かその元の番号を渡す")
            return 2
        why = sent_elsewhere(record, rows, for_ask, attrs, ports.git.toplevel(cwd) or cwd)   # forwarded の行（cause の子は上で見た）
        if why:
            print(why)
            return 2
        attrs = for_attrs(attrs, record)
    elif not attrs.get("ask") and parked_of(attrs):
        print("止めた: 今受けているタスクが無い。保留にしたタスク（" + "、".join(p["id"] for p in parked_of(attrs))
              + "）へ返すなら、その番号を --for に渡す")
        return 2
    elif attrs.get("ask") and attrs.get("delivered") == attrs["ask"] and not getattr(a, "again", False):
        print(delivered_already(attrs))
        return 2
    try:
        text = sys.stdin.read() if a.deliver == "-" else \
            pathlib.Path(os.path.expanduser(a.deliver)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"止めた: 要約のファイルを読めない（{e}）")
        return 2
    def refuse(lines):
        """要約を送らずに止まる（直しと打ち直しを分けさせる REDO を最後の行に出す）。"""
        print("\n".join(lines + [deliver.REDO]))
        return 2

    common = ports.git.common_dir(cwd)
    settings = os.path.dirname(config.path_of(a.config, os.environ))
    the_role, problems = shape_role(gitx.root_of(common) if common else None, settings, attrs["role"], ports.git)
    required = deliver.required_items(the_role)
    data, body, bad = deliver.front(text)
    bad += deliver.front_problems(data, deliver.DELIVER_FIELDS)
    items = deliver.parse(body, set(required) | set(deliver.DEFAULT_ITEMS))
    if deliver.PREAMBLE in items:
        bad.append("最初の見出しの前に字がある（どの項目にも入らないので送れない）。見出しの下に移す")
    if deliver.OPEN in items:
        bad.append(deliver.OPEN_IN_BODY)
    if deliver.REVIEW in items and (deliver.REVIEW in required or "review" in data):
        bad.append(deliver.REVIEW_IN_BODY)   # 「見直し」を求めない役が、決まった項目の外の見出しとして書いた物は通す
    if bad:
        return refuse(["送らなかった: 要約の頭書き（機械が読むフィールド）か見出しの形が違う"] + [f"  {x}" for x in bad] + [deliver.DELIVER_FORMAT])
    questions = data.get("open")
    if questions is not None:
        items[deliver.OPEN] = deliver.render_open(questions)
    review = data.get("review")
    if review is not None:
        items[deliver.REVIEW] = deliver.render_review(review)
    branch = ports.branch(cwd)
    if deliver.BRANCH_ITEM in required and not items.get(deliver.BRANCH_ITEM) and branch:
        items[deliver.BRANCH_ITEM] = branch
    missing = deliver.check(items, required)
    notes = list(problems)
    why = gate_keys(the_role, "送らなかった")
    if why:
        return refuse(notes + [f"送らなかった: {why}"])
    if missing:
        return refuse(notes + ["送らなかった: 要約に足りない項目がある: " + "、".join(missing),
                               f"- 必須の項目（{attrs['role']}）: " + "・".join(required)
                               + f"。{deliver.OPEN}の外は見出し（## 結論）で書く。結論は 3 行以内、決め手には原典の URL",
                               deliver.DELIVER_FORMAT])
    inbox = attrs.get("boss-inbox")
    heir = handover.successor(deliver.records(inbox), {"name": attrs.get("boss"), "session": attrs.get("boss-session"),
                                                       "account": attrs.get("boss-account"), "pane": attrs.get("boss-pane")},
                              attrs.get("ask")) if inbox and os.path.isdir(inbox) else None
    if heir and heir.get("path") and os.path.isdir(heir["path"]):
        heir = handover.renamed(heir, ports.attrs(heir["path"]))   # 後継が後で名前を替えていれば、今の名前で返して検査する
    if heir:
        # 依頼元の部署が --handover で受け持ちを移した: 後継へ返す（前の会話の窓に打ち込まない。nodes/handover.py）。担当者の検査と
        # 結果報告の検査より前に読み替える（依頼元が持つ疑問は後継が持つ。--for・保留のタスクへの返しも、タスクと依頼元を替えた後に読み替える）
        notes.append(f"依頼元 {attrs.get('boss') or '-'} は引き継ぎ {heir['via']} で {heir['name']} へ移ったので、{heir['name']} へ返す")
        attrs = {**attrs, "boss": heir["name"], "boss-session": heir["session"], "boss-account": heir["account"],
                 "boss-pane": heir["pane"]}
    relays = (the_role or {}).get("holders")
    if relays is not None:
        # 後継が中継の会話（holders）でも、移すより前に前の部署が頼んだこのタスクでは依頼元として担当者に書ける（ほかのタスクでは書けない）
        own = [r for r in relays if not heir or r != heir["name"]]
        bad = deliver.holder_problems(questions, own, attrs.get("boss")) + deliver.unsure_problems(items)
        if not bad and any(deliver.ASK_ID.fullmatch((q.get("holder") or "").strip()) for q in questions or []):
            bad = deliver.unknown_asks(questions, ledger_asks(attrs, ports, cwd))
        if bad:
            return refuse(notes + ["送らなかった: 未解決の質問の担当者が足りない（役の holders の検査）"] + [f"  {x}" for x in bad]
                          + [deliver.DELIVER_FORMAT])
    check = (the_role or {}).get("deliver_check")
    if check:
        place = ports.git.toplevel(cwd) or cwd
        code, out = deliver.gate(check, place, {"role": attrs["role"], "ask": attrs.get("ask"), "boss": attrs.get("boss"),
                                                "branch": branch, "place": place,
                                                "items": items, "open": questions or [], "summary": deliver.summary_text(items, required),
                                                "version": own_version()},
                                 subprocess.run)
        if code != 0:
            return refuse(notes + [f"送らなかった: 結果報告の検査が通らなかった（終了の値 {code}）: {check}"]
                          + [f"  {x}" for x in out.splitlines()]
                          + [f"- 検査の台本 {x} がこの作業場に無い（会社の形は origin のメインブランチから読むが、検査は作業場で走る）。"
                             "ブランチをメインブランチの上にリベースしてから（git fetch origin && git rebase origin/main）打ち直す"
                             for x in deliver.absent_files(check, place)]
                          + [f"- 検査は会社の形の役 {attrs['role']} の deliver_check。上の訳を直す"])
        notes.append(f"結果報告の検査が通った: {check}")
    if common and inbox and to_self(mine, attrs, deliver.inbox_of(common)):
        return deliver_self(a, ports, cwd, mine, attrs, for_ask, shelved, branch, items, required, questions, review, notes)
    to, heard = listener(inbox, inbox and inbox_company(inbox, settings, ports.git), attrs.get("boss"))
    if not heard and inbox and attrs.get("boss-session"):
        # 依頼元の名前で待ち受けが引けない（前の版は会話の一覧の名前を依頼元に書いた。place_name）: 頼んだ会話の id で引く
        heard = wake.listening_session(inbox, attrs["boss-session"])
        to = heard["names"][0] if heard else to
    gone = False   # 依頼元の会話が終わった（窓も会話の一覧の生きた会話も無い）
    route = None   # 待ち受けの居ない、生きた依頼元の会話へ知らせを置く先（asker_route）
    accounts_ = sessions_ = None
    if heard:
        # 依頼元の待ち受けが居る: herdr の窓を探さない（知らせはログの 1 行で届く）
        sid, pane, how = attrs.get("boss-session"), None, f"{to} の待ち受けが会話を再開させる"
    else:
        try:
            _, accounts_, sessions_, panes, companies, _, more = survey(a.config, ports)
        except term.Error as e:
            print(f"止めた: {term.NAME} を読めない（{e}）")
            return 1
        notes += more
        sid, entry = deliver.boss_session(attrs, sessions_)
        if not inbox and entry and entry.get("cwd"):
            boss_common = ports.git.common_dir(entry["cwd"])
            inbox = deliver.inbox_of(boss_common) if boss_common else None
        if not inbox:
            print("\n".join(notes + ["止めた: 依頼元の受信箱が分からない（属性 company.boss-inbox が無く、依頼元の会話も一覧に見えない）"]))
            return 1
        pane, how = deliver.boss_window(attrs, sid, entry, panes, companies)
        living = [s for items in sessions_.values() for s in items if s.get("sessionId") == sid and s.get("state") not in FALLEN]
        names = resting_listener(inbox, inbox_company(inbox, settings, ports.git), entry if living else None, ports)
        if names:
            # 依頼元の会話はターンの途中で、その場所に待ち受けの居た跡が在る: 人の文で始まったターンの途中で待ち受けが止まっているだけ。
            # 窓に打ち込まず（持ち主の入力に割り込む）、ログに置いてターンの終わりに張り直した待ち受けに渡させる（--ask・--note と
            # 同じ見分け。2026-10-20 に works-factory-co の工場窓口で、結果報告が持ち主の入力として窓に打ち込まれた）
            to = to if to in names else names[0]
            heard, pane, how = True, None, f"{to} の待ち受けがターンの終わりに渡す"
        elif pane is None and attrs.get("boss") and sid and not living:
            # 依頼元の会話が終わった（窓が無く、会話の一覧にも居ないか止まっている）: 依頼元の名前に宛てた知らせをログに置き、結果報告済みにする。
            # 会話が生きているときは下の else（窓に打たず、依頼元の宛先へ知らせを置く）。待ち続けても終わった会話の窓は開かず、部署は次のタスクを受けられないまま止まる（2026-10-17 の点検。依頼元 my-notes-ad が終わり、
            # 順番待ちが 5 時間渡らなかった）。依頼元の名前の待ち受けが後で張られれば、ログの知らせで起きる
            to, gone = wake.address(inbox_company(inbox, settings, ports.git), attrs["boss"]), True
        else:
            # 依頼元の会話は生きているが、待ち受けが居ない: 窓に打たず（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送って
            # ほしい」。タスク番号 9dccfe・d70b23・7714db）、--say と同じに依頼元の宛先へログの知らせを置き、待ち受けに渡させる（_say_handoff）
            # 知らせを置けば結果報告済みにする（--say と同じく、置いた知らせは後で張られる待ち受けが渡すので、渡し方〔戻す・起動し直す〕が
            # 今できなくても打ち直しは要らない。渡し方はログの detail に残る）。依頼元の名前も無いときだけ結果報告済みにしない
            route = asker_route(sid, entry, companies, ports)
            if route:
                to, how = route["to"], None
            elif to:
                # 待ち受けの張られない会話（役の無い本社の会話・部署の一覧に見えない会話）: 依頼元の名前に宛てて置き、結果報告済みにする
                gone, how = True, (f"依頼元の会話には待ち受けが張られない（役の無い本社の会話か、{term.NAME} の部署の一覧に見えない会話）" if sid
                                   else "依頼元は会話でなく名前だけ（機械のツールの役か、開いていない窓口）なので、待ち受けが張られない")
            else:
                how = f"{how}。依頼元の名前（company.boss）も無いので、知らせの宛先を作れない"
    ask_id = attrs.get("ask")
    sender = attrs.get("name") or os.path.basename(os.path.normpath(cwd))
    file_id = deliver.new_id(ports.now())   # 結果報告ごとに別のファイル（打ち直しで前の要約を消さない）
    target = os.path.join(inbox, f"{file_id}-deliver.md")
    line = deliver.deliver_line(ask_id, sender, branch, items, required, target)
    if a.dry_run:
        if heard:
            where = how
        elif route:
            where = f"{to} への知らせをログに置く（窓には打たない。待ち受けが居ないので、{route_plan(route, pane)}）"
        else:
            where = f"窓なし（{how}）" + (f"。{to} への知らせをログに置く" if gone else "")
        print("\n".join(notes + [f"送り先: {attrs.get('boss') or '-'}  {where}", f"受信箱: {target}",
                                 f"会話に渡す 1 行: {line}"]))
        return 0
    path = deliver.put(inbox, os.path.basename(target), deliver.summary_text(items, required))
    if heard:
        deliver.log(inbox, wake.notice(to, ask_id, "deliver", path, line, ports.now()))
        status, detail = "sent", how
    elif gone:
        deliver.log(inbox, wake.notice(to, ask_id, "deliver", path, line, ports.now()))
        status, detail = POSTED, f"{how}。{to} への知らせをログに置いた（依頼元の待ち受けが張られたら届く）"
    elif route:
        status, detail = "sent", post_to_asker(route, ask_id, path, line, pane, accounts_, ports, sessions_, notes)
    else:
        status, detail = "failed", how
    deliver.log(inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": ports.now(), "status": status, "detail": detail,
                        "from": {"name": attrs.get("name"), "account": attrs.get("account"), "session": attrs.get("session"),
                                 "branch": branch, "place": cwd},
                        "to": {"name": attrs.get("boss"), "account": attrs.get("boss-account"), "session": sid, "pane": pane,
                               "wake": to if heard or route or status == POSTED else None},
                        "file": path, "holders": deliver.holders_of(questions), "review": review,
                        **for_fields(for_ask, shelved)})
    if status in ("sent", POSTED):
        notes += closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports)
    if common:
        notes += follow_main(gitx.root_of(common), settings, attrs.get("role"), ports.git)
    if status == POSTED:
        notes.append("依頼元の会話が見つからないか、待ち受けが張られない会話なので、要約と知らせを依頼元の受信箱に置いて結果報告済みにした（次のタスクを受けられる）。"
                     "依頼元の代わりに読む人（窓口など）が要れば、受信箱のログのこの行から要約を渡す")
    elif status != "sent":
        notes.append("要約は受信箱に置いたが、依頼元に知らせられなかったので結果報告済みにしない。依頼元が分かる形（依頼元の会話が一覧に見える・依頼元の名前が在る）になったら打ち直す")
    print("\n".join(notes + [f"結果報告 {file_id} → {attrs.get('boss') or '依頼元'}  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 要約: {path}"]))
    return 0 if status in ("sent", POSTED) else 1


def gate_queued(queue, the_role, company, root, name, ports):
    """順番待ちの件（wake.queued の並び）を、受ける部署（会社 company の name）の役の ask_check で確かめる（--ask と同じ検査を、
    --handover が後継の役で回す）。通らない件の訳の並び。"""
    check = (the_role or {}).get("ask_check")
    if not check or not queue:
        return []
    bad = []
    try:
        with tools.place(root, ports.git) as (place, _):
            for q in queue:
                try:
                    with open(q["file"], encoding="utf-8") as f:
                        body = f.read()
                except (OSError, KeyError, TypeError) as e:
                    bad.append(f"順番待ちの {q.get('id')} の本文を読めない（{e}）")
                    continue
                data = deliver.front(body)[0]
                code, out = deliver.gate(check, place, {"to": f"{company}/{name}", "role": the_role.get("name"), "body": body,
                                                        "ask": q["id"], "type": deliver.ask_type_of(data),
                                                        "from": (q.get("marks") or {}).get("boss-session"),
                                                        "version": own_version()}, subprocess.run)
                if code != 0:
                    bad.append(f"順番待ちの {q['id']} が後継の役の ask_check（{check}）を通らない（終了の値 {code}）: "
                               + " / ".join(out.splitlines()[-3:]))
    except (gitx.GitError, OSError) as e:
        bad.append(f"後継の役の ask_check を走らせる場所を作れなかった（{e}）")
    return bad


SELF = "self"   # 結果報告のログの status: 依頼元がこの部署自身（引き継ぎで依頼元の受け持ちを継いだ）なので、知らせずに閉じた


def to_self(mine, attrs, own_inbox):
    """依頼元（attrs の boss 一式。引き継ぎで読み替えた後の物）がこの部署自身か: 依頼元の受信箱がこの部署の会社の物で、依頼元の名前が
    この部署の今の名前か --handover で継いだ名前か、依頼元の会話の id がこの部署の会話の id。--reorg --name で替える前の名前は見ない
    （替えた後にその名前を名乗ったほかの部署への結果報告を、自分宛てと見て閉じない）。"""
    inbox = attrs.get("boss-inbox")
    if not inbox or os.path.realpath(inbox) != os.path.realpath(own_inbox):
        return False
    names = [mine.get("name")] + gitx.inherited_names(mine)
    return bool(attrs.get("boss") and attrs["boss"] in names
                or attrs.get("boss-session") and attrs["boss-session"] == mine.get("session"))


def for_fields(for_ask, shelved):
    """結果報告の行に足す鍵。保留のタスクへの返しは、そのタスクを閉じる結果報告なので for を書かない（parked を書く）。"""
    if shelved:
        return {"parked": True}
    return {"for": for_ask} if for_ask else {}


def closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports):
    """結果報告が届いた（か、知らせを置いた・自分宛てで閉じた）後の印: 今のタスクなら結果報告済み、保留のタスクなら保留から外す。--for で回して
    閉じたタスクへ返したなら印は変えない。出す行の並び。"""
    if shelved:
        rest = [p for p in parked_of(mine) if p["id"] != shelved["id"]]
        marks = {PARKED: json.dumps(rest, ensure_ascii=False) if rest else None}
    elif ask_id and not for_ask:
        marks = {"delivered": ask_id, WAITING: None, WAITING_WHY: None}
    else:
        return []
    try:
        provision.mark(cwd, gitx.root_of(common), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        what = f"保留のタスク {ask_id} を company.{PARKED} から外せなかった" if shelved else "結果報告済みの印（company.delivered）を書けなかった"
        return [f"{what}（{e}）。Stop フックが差し戻し続ける（上限まで）"]
    return []


def deliver_self(a, ports, cwd, mine, attrs, for_ask, shelved, branch, items, required, questions, review, notes):
    """依頼元がこの部署自身の結果報告: 知らせずに、要約を受信箱に置き、ログに status self で書いて閉じる。終了の値。引き継ぎ（--handover）で
    依頼元の受け持ちを継いだとき、継ぐ前に依頼元の部署から受けたタスク（と、その部署が回したタスクの --for の返し）がこれになる。
    自分の窓に打ち込むと、自分の入力に割り込む。"""
    inbox = attrs["boss-inbox"]
    common = ports.git.common_dir(cwd)
    ask_id = attrs.get("ask")
    file_id = deliver.new_id(ports.now())
    target = os.path.join(inbox, f"{file_id}-deliver.md")
    how = f"依頼元 {attrs.get('boss') or '-'} はこの部署自身（引き継ぎで継いだ受け持ち）。知らせずに閉じる"
    if a.dry_run:
        print("\n".join(notes + [f"送り先: {attrs.get('boss') or '-'}  {how}", f"受信箱: {target}"]))
        return 0
    path = deliver.put(inbox, os.path.basename(target), deliver.summary_text(items, required))
    deliver.log(inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": ports.now(), "status": SELF, "detail": how,
                        "from": {"name": mine.get("name"), "account": mine.get("account"), "session": mine.get("session"),
                                 "branch": branch, "place": cwd},
                        "to": {"name": attrs.get("boss"), "account": attrs.get("boss-account"), "session": attrs.get("boss-session"),
                               "pane": None, "wake": None},
                        "file": path, "holders": deliver.holders_of(questions), "review": review, **for_fields(for_ask, shelved)})
    notes += closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports)
    if common:
        notes += follow_main(gitx.root_of(common), os.path.dirname(config.path_of(a.config, os.environ)), attrs.get("role"), ports.git)
    print("\n".join(notes + [f"結果報告 {file_id} → {attrs.get('boss') or '依頼元'}  {SELF}（{how}）", f"- 要約: {path}"]))
    return 0


def follow_main(source, settings, role_name, g):
    """結果報告の後に、部署の会社の代表の clone のメインブランチを origin のメインブランチにそろえる（そろえられなければ窓口に知らせる。landing.catch_up）。
    --land（取り込み方 ff-after-ci）を使う会社だけ。部署が --land を通さずに手で push しても、成果が代表の clone に届く。出す行の並び。"""
    info = tree.read_info(source, settings, g)
    rules = land.read_rules(info.get("path"), role_name, info.get("text"))
    if rules["mode"] != "ff-after-ci":
        return []
    try:
        main = rules["main"] or g.default_branch(source)
    except gitx.GitError as e:
        return [f"注記: メインブランチの名前を読めないので、代表の clone をそろえていない（{e}）"]
    import landing   # --land の流れは Stop フックでは要らないので、ここで読む（フックが読み込む物を増やさない）
    return landing.catch_up(source, info, main, g) if main else []


def stalled(attrs, settings_dir, company_of=None, now=time.time):
    """差し戻しを使い切って止まった部署を、依頼元の待ち受けへログの知らせ（wake.NOTE）で知らせる。依頼元の受信箱か会社が分からなければ
    知らせない（真偽を返す）。依頼元の待ち受けが今いなくても、張られればログの知らせで届く（結果報告の知らせと同じ宛て方）。"""
    inbox, boss = attrs.get("boss-inbox"), attrs.get("boss")
    if not (inbox and boss and os.path.isdir(inbox)):
        return False
    company = (company_of or (lambda x: inbox_company(x, settings_dir, gitx)))(inbox)
    if not company:
        return False
    at = now()   # 知らせの番号は新しく取る（タスク番号で書くと、--todo がそのタスクに足しが来たと数える。ledger.subject）
    deliver.log(inbox, wake.notice(wake.address(company, boss), deliver.new_id(at), wake.NOTE, None, deliver.stall_line(attrs, RUN), at))
    return True


def read_sent_back(payload, key, tmp_dir):
    """この会話・key（タスク番号）で差し戻した数の控えの (置き場, 数)。読めなければ数は 0。"""
    path = deliver.stop_count_path(tmp_dir or tempfile.gettempdir(), payload.get("session_id") or "-", key)
    try:
        return path, int(pathlib.Path(path).read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return path, 0


def stop_reason(payload, cwd, attrs, tmp_dir=None, company_of=None):
    """部署の会話がターンを終えるときの差し戻しの文か None（差し戻さない）。差し戻すなら、この会話・このタスクで差し戻した数を控えに
    1 つ進める。結果報告の前は deliver.stop_verdict、結果報告の後（ブランチをメインブランチに入れていない・畳む部署が終わりの印を
    打っていない）は stop_after が文を決める。結果報告の前の差し戻しを使い切ったときは、止まるのを通し、知られずに止まらないよう依頼元へ
    1 度だけ止まった知らせを置く（stalled）。呼ぶのは Stop フック（stop_hook）と、ターンの終わりに残った知らせで会話が再開しなかったときの
    待ち受け（wake_hook.Late）。"""
    if attrs.get(wake.COMPACT) and attrs[wake.COMPACT] == payload.get("session_id"):
        return None   # 会話が compact の区切りと印して（--compact）ターンを終える。待ち受けが compact し、続きをさせる
    path, count = read_sent_back(payload, attrs["ask"], tmp_dir)
    reason = deliver.stop_verdict(payload, attrs, count, RUN)
    if reason is None and count == deliver.STOP_LIMIT and deliver.stop_verdict(payload, attrs, 0, RUN):
        # 差し戻しを使い切った: 止まるのは通すが、知られずに止まらないよう依頼元へ 1 度だけ知らせる（数を上限より 1 つ進めて、2 度は知らせない）
        try:
            stalled(attrs, os.path.dirname(config.path_of(attrs.get("config"), os.environ)), company_of)
        except Exception as e:  # 知らせの誤りで Stop フックや待ち受けを落とさない（止まるのは通す）。訳は利用者に見せる
            print(f"works-dispatch が、止まった知らせを依頼元へ置けなかった: {e}", file=sys.stderr)
        pathlib.Path(path).write_text(str(count + 1), encoding="utf-8")
        return None
    if reason is None and attrs.get("delivered") == attrs["ask"]:
        # 結果報告の後: ブランチをメインブランチに入れずに、か畳む部署が終わりの印を打たずに、ターンを終えて残らない（leftover）。数えるのは別の控え
        path, count = read_sent_back(payload, f"{attrs['ask']}-after", tmp_dir)
        reason = stop_after(payload, cwd, attrs, count, os.path.dirname(config.path_of(attrs.get("config"), os.environ)), gitx,
                            rearm=lambda: pathlib.Path(path).unlink(missing_ok=True), gh=ghx)   # gh の口も呼ぶ時に引く（試験は偽物に替える）
    if reason is None:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pathlib.Path(path).write_text(str(count + 1), encoding="utf-8")
    return reason


def stop_hook(stdin=sys.stdin, out=sys.stdout, attrs_of=None, tmp_dir=None, shells=chat.background_shells, company_of=None):
    """プラグインの Stop フック。部署の会話で受けたタスクを結果報告していないか、結果報告の後に残ってはいけないまま止まるなら、止まるのを
    差し戻す（{"decision": "block"}。文と数え方は stop_reason）。
    部署の会話が裏の処理（run_in_background の Bash・裏で立てたサブエージェントなど）を待っている間は差し戻さない（裏の処理が
    終わると Claude Code が会話を再開させるので、結果報告はその後でよい。差し戻すと待つだけのターンを回数の上限まで繰り返した。裏の
    サブエージェントは 0.50.5 まで数えておらず、待つ手の無い会話が 1 つの返答で待つ字を出し続けた。2026-10-17 の割り振り）。裏の処理の
    終わりの知らせが入力の待ち行列に残っている間も差し戻さない（ターンの終わりの後に Claude Code がそれを渡して会話を再開させる。
    差し戻すと、差し戻しの文が先に渡り、知らせは待ち行列に残ったまま差し戻しを使い切った。2026-10-27、タスク番号 f1d5c5）。どちらも
    数え方は会話の口の resumers。待ち行列に残った知らせが会話を再開させないこともある（会話の記録で、積まれたまま渡らない知らせを
    見た）ので、そのときは待ち受けが少し待ってから同じ差し戻しを送る（wake_hook.Late）。動いているのを確かめられないとき
    （一覧も ps も無く、待ち行列も空）は差し戻す。待っている印を herdr に出すのは tiers の statusline
    （tiers-statusline setup で入れる。全部の会話に効き、30 秒ごとに描き直す）の受け持ちで、ここでは出さない。"""
    payload = json.loads(stdin.read() or "{}")
    cwd = payload.get("cwd") or os.getcwd()
    attrs = (attrs_of or gitx.worktree_attrs)(cwd)   # git の口は呼ぶ時に引く（試験は gitx を偽物に替える。tests/fakegit.wire）
    if not attrs.get("role") or not attrs.get("ask") or chat.resumers(payload, shells):
        return 0
    reason = stop_reason(payload, cwd, attrs, tmp_dir, company_of)
    if reason:
        out.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        try:
            sys.exit(stop_hook())
        except Exception as e:  # フックの誤りで会話を止めない。訳は利用者に見せる（終了の値 1 は止めずに stderr を出す）
            print(f"works-dispatch の Stop フックが動かなかった: {e}", file=sys.stderr)
            sys.exit(1)
    print("使い方: python3 orders.py stop（Stop フックとして。--ask・--deliver は dispatch.py から）", file=sys.stderr)
    sys.exit(2)
