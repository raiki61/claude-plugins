#!/usr/bin/env python3
"""依頼の流れ（会社の形の設計 4.5・4.10 の 3・9.2）。入口の dispatch.py --ask ほかと、プラグインの Stop フックから呼ぶ。

dispatch.py の流れの続きで、ノード（nodes/deliver.py ほか）を呼ぶ順をここが持つ。ほかの部署と dispatch.py を同時に直すので、
ぶつかりを減らすために別のファイルにした。

--ask <宛先>（ask）: 頼む会話の場所から、宛先の部署を「会社/役」か部署の名前か会社の名前（その会社の窓口）で決め（deliver.find_target。会社は herdr に開いている
リポジトリ。tree と同じ読み方）、タスクの本文を頼む側の受信箱に置き、宛先の部署に知らせる。宛先（「会社/部署の名前」）の待ち受けが
居れば、宛先の会社の受信箱のログに知らせの 1 行を足し、待ち受けが会話を再開させる（nodes/wake.py）。立っている部署へのタスクは
いつも順番待ちに積み、待ち受けが居なければ、窓に打たずに部署の会話を attach で戻すか裏で起動し直して、始まりの待ち受けに渡させる
（queue_ask）。宛先の部署が立っていなければ、--task と同じ道（deptstart._task）で
立て、最初の文でタスクを渡す。宛先の部署の属性に、受けたタスク（company.ask）と依頼元（company.boss・boss-account・boss-session・
boss-pane・boss-inbox）を書く。依頼元の名前は、頼んだ場所の名前（company.name。roster.place_name）か、会話の一覧の名前。--forward を添えれば、打った部署か窓口が受けているタスクを、このタスクで回したとして閉じる（forwarded。
回した先はログにだけ書き、依頼元の会話は起動しない）。

--take・--withdraw（take・withdraw）: 順番待ちのタスクを取る・取り下げる。

--deliver <要約のファイル> の流れは delivers.py に在る（循環を解くために分けた。タスク 431aaa）。ほかの流れも役目で分けた（タスク 431aaa）:
--say・--note は says.py、--nudge は nudges.py、--wait・--rest・--done と結果報告の後に部署が残る訳は endings.py、部署の会話を見る・
起動し直す部品は convos.py、受信箱のログと順番待ちを探す部品は queues.py。

`python3 orders.py stop`（stop_hook）: プラグインの Stop フック。部署でない場所では何もしない。差し戻しの文は stop_reason が決める
（結果報告の後の文は endings.stop_after）。
"""

import argparse
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from ports import chat, term  # noqa: E402
    import windows  # noqa: E402
    import config  # noqa: E402
    import ghx  # noqa: E402
    import gitx  # noqa: E402
    from nodes import deliver, launch, provision, role, tools, tree, wake  # noqa: E402
    from taskcore import ledger  # noqa: E402
    import roster  # noqa: E402
    import convos  # noqa: E402
    import queues  # noqa: E402
    import endings  # noqa: E402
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


def own_version(root=None):
    """この works-dispatch の版。plugin.json に version が在ればそれ、無ければ入った置き場のフォルダの名前（Claude Code は version の無い
    プラグインを commit の SHA で版を付け、~/.claude/plugins/cache/<マーケット>/<プラグイン>/<版> に置く。
    https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version ）。どちらも無ければ None（作業場から直に動かすとき）。
    ゲート（deliver_check・ask_check）に JSON の version で渡す。表示にだけ使う値で、SHA は大小を比べられないので版の下限の確かめには使えない
    （claude-plugins の docs/adr/0078-plugin-version-is-commit-sha.md）。"""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    try:
        got = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        got = None
    if got:
        return got
    return root.name if root.parent.parent.parent.name == "cache" else None

for _s in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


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


# 依頼元の属性の鍵と、ログの行の依頼元（forwarded の行の boss・cause_boss）の鍵
BOSS_KEYS = deliver.BOSS_KEYS
BOSS_FIELDS = dict(zip(BOSS_KEYS, ("name", "session", "account", "pane", "inbox")))


def ask(a, ports, cwd, task, sent=None, goal=None):
    """--ask。task は deptstart._task（部署を立てる道）。終了の値を返す。--forward なら、打った場所が受けているタスクを、このタスクで
    回したとして閉じる（forwarded）。sent を渡せば、タスクが宛先に届いたとき回した先のタスクの id と宛先（to）を書く（_ask と同じ）。
    goal は入口の --ask の結び忘れの規則（goals.for_ask の辞書。_ask が cause を決めた後で判じる）。内部の呼び元（リマインダー・起動・
    合図・PR のスレッド）は渡さず、規則を掛けない。"""
    held = None
    if getattr(a, "forward", False):
        at, moved = convos.own_place(ports, cwd)   # 回して閉じるのは、打った会話の部署が受けたタスク（打った場所の部署の物でなく）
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
        provision.mark(cwd, gitx.root_of(common), {"delivered": held, endings.WAITING: None, endings.WAITING_WHY: None}, ports.git)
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
        cfg, accounts_, sessions_, panes, companies, settings, notes = roster.survey(a.config, ports)
        target = deliver.find_target(companies, gitx.root_of(common), a.ask, a.task, current_role(settings, ports.git), ask=True)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    except deliver.DeliverError as e:
        print(f"止めた: {e}")
        return 2
    company, dept, role = target["company"], target["department"], target["role"]
    sid = chat.session_of(ports.env)
    # 依頼元の窓は、頼んだ会話の居るペイン（windows.own_pane。環境変数 HERDR_PANE_ID は裏の会話では別のペインを指すことがある）。
    # Claude Code の外から頼んだ（会話の id が無い）なら、頼んだ会話が無いので窓も記録しない
    # 会話の一覧に見えなければ、打った会話の部署の場所（own_place。--forward で閉じるタスクと、このタスクの cause・依頼元をそろえる）
    here = next((s.get("cwd") for items in sessions_.values() for s in items if sid and s.get("sessionId") == sid and s.get("cwd")),
                None) or convos.own_place(ports, cwd)[0]
    # 断る検査（領域・目標の結び忘れ）は、どの副作用（会社の形の取り直し・受ける会社のゲート・窓口の名付け・部署を起動する）よりも先に
    # する（断るタスクは何も変えない。2026-12-06、my_notes のタスク 265241）
    # API から来たタスク（via。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）は、打った場所（--board を立てた本社）が
    # 受けているタスクの子にしない（本社の窓口が受けているタスクの下に、電話から来たタスクが並ばない）。ルートのタスクとして結び忘れを判じる
    cause = None if getattr(a, "via", None) else cause_of(a, here, ports)
    goal = goal or {}
    if goal.get("area_required") and not cause and not goal.get("area"):
        # 領域の付け忘れを止める（設計 docs/specs/2026-12-05-goals-board-design.md の 10）。ログに領域の在る会社のルートのタスクは、
        # どの領域（終わりの無い分類）の物かを言う。目標（--under）は付けても付けなくてもよい
        print("\n".join(notes + ["止めた: この会社のログには領域（area の行）が在るので、ルートのタスク（打った場所が受けているタスクが無い）は"
                                 "領域を付ける。--area <領域>（a- 付きの id か 6 文字か題。--areas で見る）を足して打ち直す。"
                                 "終わりの有る目標に結ぶなら --under <目標> も足す。合う領域が無ければ --area-add <題> で立てる"]))
        return 2
    if goal.get("required") and not goal.get("area_required") and not cause and not goal.get("goal") and not goal.get("single"):
        # 結び忘れを止める（設計 docs/specs/2026-12-05-goals-board-design.md の 3）。ログに目標の在る会社のルートのタスクは、目標に結ぶか単発と言う
        print("\n".join(notes + ["止めた: この会社のログには目標（goal の行）が在るので、ルートのタスク（打った場所が受けているタスクが無い）は"
                                 "目標に結ぶか単発と言う。--under <目標>（g- 付きの id か 6 文字。--goals で見る）で結ぶか、"
                                 "--single で目標なしのタスクにする"]))
        return 2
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
    # 外から来た番号（API の本文の id。given_id）は検査を飛ばさない。ask_id は回し直しの番号（題と本文の検査を飛ばす）で、別の道
    ask_id = getattr(a, "given_id", None) or getattr(a, "ask_id", None) or deliver.new_id(ports.now())
    check = (the_role or {}).get("ask_check")
    if check:
        # 受ける会社のゲート: 頼む会話の会社でなく、受ける会社の origin の既定のブランチの中身で走らせる（止める中身は受ける会社の持ち物。
        # 代表の clone の作業ツリーは古いブランチのことがあるので、機械窓口のツールと同じ場所の作り方。242baa）
        try:
            # ゲートを走らせる一時の場所は here と別の名前で受ける（here は頼んだ会話の場所で、後の依頼元の場所・窓・受信箱に使う）
            with tools.place(company["root"], ports.git) as (gate_at, said):
                code, out = deliver.gate(check, gate_at, {"to": a.ask, "role": role, "body": body, "ask": ask_id,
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
    named = a.from_name or roster.place_name(here, sid, ports)
    if not named and sid and not getattr(a, "from_boss", None) and not getattr(a, "tool_boss", None):
        # 会社の形に desk_role が在る会社の本社の会話は、初めて頼むときに窓口に名付ける（reorg.auto_desk。タスク ee7368）
        import reorg   # 窓口の名付けは --ask のときだけ要る。Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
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
    if goal.get("goal"):
        named_goal = goal.get("title") or goal["goal"]
        notes.append(f"目標『{named_goal}』（{goal['goal']}）の下に結ぶ。報告に「目標『{named_goal}』の下」と添える")
    if goal.get("area"):
        notes.append(f"領域『{goal.get('area_title') or goal['area']}』（{goal['area']}）に結ぶ")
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
    # assignee（取り手の名前の全体。その取り手だけがタスクを取れる）と via（api・mcp。API から来た行の印）も、タスクの行に書くフィールド
    links = {"cause": cause, **({"causes": a.causes} if getattr(a, "causes", None) else {}),
             **({"cause_boss": cause_boss} if cause_boss else {}),
             **({"assignee": a.assignee} if getattr(a, "assignee", None) else {}),
             **({"via": a.via} if getattr(a, "via", None) else {})}
    # 依頼元の場所は、頼んだ会話の部署の場所（here）。打った場所（cwd）を書くと、部署の会話がシェルで本社へ移って打ったタスクを、
    # --done と Stop フックが部署の出したタスクと見ず（asked_here・wake_knot.open_children）、返事を待たずに畳めた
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
                queues.log_goal_link(goal, held, name, ports)
            print("\n".join(notes + [f"タスク {held} → {where}  同じ中身のタスクが動いている（新しく積まない）"]))
            return 0
        dest_common = ports.git.common_dir(company["root"])
        dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
        place_dir = ports.git.git_dir(dept["path"])
        to, heard = convos.listener(dest_inbox, company["name"], dept["attrs"].get("name"))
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
        # （--task・--branch を渡さなくてよい）。部署は畳む部署で立ち（deptstart._task が role.lifetime_at を見る）、結果報告してメインブランチに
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
    # 同じタスクに会話を 2 本立てない（taskclaim。my_notes のタスク f0e56a）: 立てる前に、立てる部署（clone とブランチ）がタスクを取る。
    # 頼み直し（--take --ask）のタスクはログに在るので、ほかの部署が生きた lease を持てば止める。新しい番号はまだログに無いので、
    # 立てた後に取る
    import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
    dest_common = ports.git.common_dir(company["root"])
    claim_boxes = [deliver.inbox_of(dest_common) if dest_common else None, inbox, boss["boss-inbox"]]
    pre, stamp, claim_why = taskclaim.take(ask_id, repo.source, a.branch, claim_boxes, ports.git, ports.env)
    if pre == taskclaim.HELD:
        print("\n".join(notes + [f"止めた: {claim_why}"]))
        return 1
    path = deliver.put(inbox, f"{ask_id}-ask.md", body)
    ns = argparse.Namespace(**{**vars(a), "brief": path, "role": role})
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            rc = task(cfg, repo, ns, ports, extra_attrs=boss, tail=deliver.tail(required, roster.RUN), refreshed=True)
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
    queues.log_ask(inbox, boss["boss-inbox"], {"id": ask_id, "kind": "ask", "at": ports.now(), "status": status,
                        "detail": None if status == "sent" and attrs.get("session") else (why_not(said.getvalue()) or f"rc={rc}"),
                        **links, "from": origin,
                        "to": {"company": company["name"], "name": a.task, "role": role, "branch": a.branch,
                               "path": got and got["path"], "pane": None}, "file": path, "title": title})
    queues.log_goal_link(goal, ask_id, name, ports)
    if status == "sent" and pre != taskclaim.TAKEN:
        pre, stamp, claim_why = taskclaim.take(ask_id, repo.source, a.branch, claim_boxes, ports.git, ports.env)
        if pre == taskclaim.HELD:   # 番号を知る者がほかに無いので起きないはず。起きたら訳を出す（立てた部署は止めない）
            notes.append(f"注記: {claim_why}")
    if status == "sent" and pre == taskclaim.TAKEN and got:
        try:
            provision.mark(got["path"], repo.source, {taskclaim.ATTR: stamp}, ports.git)
        except (gitx.GitError, OSError) as e:
            notes.append(f"タスクの取り（claim）を部署の属性に書けなかった（{e}）。期限〔{taskclaim.TTL // 60} 分〕を延ばせない")
    elif pre == taskclaim.TAKEN:
        notes += [f"注記: {x}" for x in [taskclaim.release(stamp, claim_boxes, ports.git, ports.env)] if x]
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
    """部署を立てる道（deptstart._task）が画面に書いた物から、立たなかった訳の 1 行（ログの detail）。止めた行が有ればその最後、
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
            queues.log_goal_link(ask.get("goal"), same.get("id"), (ask.get("from") or {}).get("name"), ports)
        print("\n".join(notes + [f"タスク {same.get('id')} → {where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
        return 0
    file = os.path.join(ask["inbox"], f"{ask['id']}-ask.md")
    if a.dry_run:
        line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], file, ask["required"], roster.RUN)
        print("\n".join(notes + [f"頼む先: {where}  順番待ちに積む（{len(waiting) + 1} 件目。窓には打たない。"
                                 + ("待ち受けが渡す）" if heard else "待ち受けが居ないので、窓に会話が居なければ attach で戻し、"
                                    "居れば手が空いてから裏で起動し直して、会話の始まりの待ち受けが渡す）"),
                                 f"順番待ち: {wake.queue_dir(dest_inbox, place_dir)}", f"会話に渡す 1 行: {line}",
                                 "渡すときに書く属性: " + "、".join(f"company.{k}={v}" for k, v in ask["boss"].items() if v)]))
        return 0
    path = deliver.put(ask["inbox"], os.path.basename(file), ask["body"])
    line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], path, ask["required"], roster.RUN)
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
            queues.log_goal_link(ask.get("goal"), same.get("id"), (ask.get("from") or {}).get("name"), ports)   # dry-run は錠の前で返っている
            print("\n".join(notes + [f"タスク {same.get('id')} → {where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
            return 0
        wake.enqueue(dest_inbox, place_dir, {"id": ask["id"], "to": to, "file": path, "line": line, "digest": digest, "marks": marks,
                                             "at": ports.now(), "from": ask["sender"], "title": ask.get("title")})
    convos.start_reading(dest_inbox, place_dir, notes)
    deliver.log(dest_inbox, wake.notice(to, ask["id"], wake.QUEUED, path, None, ports.now()))
    failed = None
    if ask.get("own"):
        pass   # 宛先は頼んだこの会話（calls.hand_over）で、動いている。戻しも 1 行も要らない（ターンの終わりの待ち受けが渡す）
    elif not heard and convos.live_window(dept, ports) is None:
        if not dept.get("head_office"):
            notes += convos.nudge_notice(dept, to, dest_inbox, ports)
        pane, said = convos.revive(dept, accounts_, ports, sessions_, source)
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
    queues.log_ask(ask["inbox"], ask["boss"]["boss-inbox"], {"id": ask["id"], "kind": "ask", "at": ports.now(), "status": "queued", "detail": detail,
                               **ask["links"], "from": ask["from"], "to": {"company": ask["company"], "name": dept["attrs"].get("name"),
                                                          "role": ask["role"], "branch": dept["branch"], "path": dept["path"],
                                                          "pane": None, "wake": to}, "file": path, "title": ask.get("title")})
    queues.log_goal_link(ask.get("goal"), ask["id"], (ask.get("from") or {}).get("name"), ports)
    sent.update(id=ask["id"], to=dest)
    print("\n".join(notes + [f"タスク {ask['id']} → {where}  {detail}", f"- 本文: {path}"]))
    return 0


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
# /clear とぶつからないように）。中身は wake_window.clear_now の訳の頭（窓の入力フィールドが見えない・打ちかけの字が在る）。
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
    pane = convos.live_window(dept, ports)
    lost = seat_lost(dept, pane) or vacant_desk(dept, pane, dest_inbox, place_dir)
    if lost:
        logged("failed", lost)
        return [f"{head}。{lost}"]
    if pane is None and dept.get("head_office"):
        said = "窓口の窓に会話が居ない。窓口は手前の会話で attach では戻せないので、本社のペインで窓口の会話を起動し直し、--desk で席に付ける"
        logged("failed", said)
        return [f"{head}。{said}"]
    if pane is None:
        pane, said = convos.revive(dept, accounts_, ports, sessions_, source)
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
        return (dept.get("talk_gone") and vacant_desk(dept, convos.live_window(dept, ports), dest_inbox, place_dir)
                or "窓口の会話は手前の会話なので、裏で起動し直せない。窓口の会話の次のターンの終わりに待ち受けが張られる"), None
    pane = convos.live_window(dept, ports)
    if pane is None:
        return convos.revive(dept, accounts_, ports, sessions_, source)[::-1]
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
    acc = convos.account_of(dept, accounts_)

    def put_back(said):
        # 窓を attach の画面から外した後で止めずに終える時は、窓を attach で戻す（会話もシェルも前に居ない窓を残さない）
        back, why = convos.revive(dept, accounts_, ports, sessions_, source)
        return f"{said}。" + ("窓は attach で戻した" if back else why), None
    try:
        shell = launch.to_shell(pane, ports.term, ports.pause)
    except term.Error as e:
        return put_back(f"部署の窓 {pane} をシェルに戻せないので起動し直さなかった（{e}）")
    if not shell:
        return put_back(f"部署の窓 {pane} をシェルに戻せないので起動し直さなかった")
    # 窓の状態を見てから attach の画面を外すまでの間にターンが始まっていないかを、会話の一覧（busy・waiting）で見直す
    busy = convos.busy_check(dept, accounts_, ports)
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
        talk = convos.dept_talk(dept, items)
        if not talk or talk.get("state") in ("done", "failed", "stopped"):
            stopped = True
            break
        ports.pause()
    seen = "" if stopped else "（会話の一覧で止まったのを見られないまま attach で戻した）"
    back, why = convos.revive(dept, accounts_, ports, sessions_, source)
    if not back:
        return f"部署の会話 {job} を止めたが、戻せなかった（{why}）{seen}", None
    return (f"窓に字を打たずに、部署の裏の会話 {job} を止めて attach で起動し直した（戻った会話の始まりに今の版の待ち受けが張られ、渡す）{seen}"), back


def take(a, ports, cwd, task):
    """--take <タスク番号>。順番待ちの 1 件を、積んだ順を飛ばして取り出す（2d707e）。--ask を添えなければ、打った部署（その順番待ちの
    持ち主）が今受ける（待ち受けが渡すときと同じに、依頼元の属性を書いてタスクの 1 行を出す）。--ask <宛先>（と --task・--branch）を
    添えれば、タスク番号と依頼元をそのままに、ほかの部署に頼み直す（担当が手一杯のときに、受け持ちの名前の付いた作業へ回す。結果報告は
    元の依頼元に返る）。--text は回す側の添え書きで、元の本文の前に置く。取り出しと回した先はログに kind taken で残す。終了の値を返す。"""
    if a.ask is None:
        return _take_here(a, ports, cwd)
    item, notes = queues.find_queued(a.take, a.config, ports, cwd)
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
        brief = deliver.put(deliver.inbox_of(common) if common else queues.queue_inbox(item), f"{item.get('id')}-ask.md",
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
    queues.log_taken(item, {"id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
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
    # 同じタスクに会話を 2 本立てない（taskclaim。my_notes のタスク f0e56a）: ほかの部署が生きた lease を持つタスクは取らない
    import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
    root = gitx.root_of(common)
    boxes = [inbox, (item.get("marks") or {}).get("boss-inbox")]
    answer, stamp, why = taskclaim.take(item.get("id"), root, ports.git.branch(cwd), boxes, ports.git, ports.env)
    if answer == taskclaim.HELD:
        print(f"止めた: {why}")
        return 1
    if not wake.pull(item):
        print("\n".join([f"止めた: タスク番号 {a.take} はほかが先に取った"]
                        + [f"注記: {x}" for x in [answer == taskclaim.TAKEN and taskclaim.release(stamp, boxes, ports.git, ports.env)] if x]))
        return 2
    provision.mark(cwd, root, {**(item.get("marks") or {}), taskclaim.ATTR: stamp if answer == taskclaim.TAKEN else None}, ports.git)
    queues.log_taken(item, {"id": item.get("id"), "kind": "taken", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "to": {"name": attrs.get("name"), "role": attrs.get("role")}, "skipped": skipped, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join([f"タスク番号 {a.take} を順番待ちから取った（先に積まれた {len(skipped)} 件" + (f"〔{'・'.join(skipped)}〕" if skipped else "")
                      + "は順番待ちに残る）。このタスクを今受ける:", item.get("line") or wake.wake_text([item])]))
    return 0


def withdraw(a, ports, cwd):
    """--withdraw <タスク番号>。順番待ちの 1 件を中止する（渡さずに消し、順番待ちの在る受信箱と依頼元の受信箱のログに kind withdrawn で
    残す。依頼元が中止を頼んだときや、段取りが同じタスクを別の道で出し直したとき）。順番待ちに無ければ、ログがまだ開いていると
    出すタスクを、中止の行を足して閉じる（_withdraw_stray）。終了の値を返す。"""
    try:
        companies, notes = roster.survey(a.config, ports)[4], []
    except term.Error as e:
        companies, notes = [], [f"{term.NAME} を読めないので、打った場所の会社と、そのログがたどれる会社だけを探した（{e}）"]
    item = queues.find_queued(a.withdraw, a.config, ports, cwd, companies)[0]
    found = rows = None
    if item is None:   # herdr に開いていない会社の順番待ちも、ログがたどれれば探す
        found, rows = queues.read_ledger(ports, cwd, companies)
        item = next((got for got in (wake.find(x, a.withdraw) for x in found) if got), None)
    if item is None:
        return _withdraw_stray(a, ports, cwd, found, rows, notes)
    if a.dry_run:
        print("\n".join(notes + [f"タスク番号 {a.withdraw} を順番待ち（{os.path.dirname(item['path'])}）から中止する"]))
        return 0
    if not wake.pull(item):
        print("\n".join(notes + [f"止めた: タスク番号 {a.withdraw} はほかが先に取った"]))
        return 2
    queues.log_taken(item, {"id": item.get("id"), "kind": "withdrawn", "at": ports.now(), "from": os.path.dirname(item["path"]),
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
        queues.log_each([x for x in found if any(ledger.subject(r) == i for r in deliver.records(x))],
                  {"id": i, "kind": "withdrawn", "at": ports.now(), "was": t["state"], "why": why,
                   "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {i} は、{why}ので、ログで「{t['label']}」と出るタスクを中止で閉じた（ログに行を足した）"]))
    return 0


def first(a, ports, cwd):
    """--first <タスク番号>。順番待ちの 1 件を、その順番待ちの先頭に回す（急ぐ物を先にする。渡すのは今までどおり待ち受けで、今のタスクの
    結果報告の後）。後から回した物ほど前に並ぶ。ログに kind reordered で、追い越した件と一緒に残す。終了の値を返す。"""
    item, notes = queues.find_queued(a.first, a.config, ports, cwd)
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
    queues.log_taken(item, {"id": item.get("id"), "kind": "reordered", "at": ports.now(), "from": os.path.dirname(item["path"]),
                      "passed": passed, "by": {"session": chat.session_of(ports.env), "place": cwd}})
    print("\n".join(notes + [f"タスク番号 {a.first} を順番待ちの先頭に回した（{len(passed)} 件" + (f"〔{'・'.join(passed)}〕" if passed else "")
                              + "を追い越した。ログに残した）。今のタスクの結果報告の後に待ち受けが渡す"]))
    return 0


def stalled(attrs, settings_dir, company_of=None, now=time.time):
    """差し戻しを使い切って止まった部署を、依頼元の待ち受けへログの知らせ（wake.NOTE）で知らせる。依頼元の受信箱か会社が分からなければ
    知らせない（真偽を返す）。依頼元の待ち受けが今いなくても、張られればログの知らせで届く（結果報告の知らせと同じ宛て方）。"""
    inbox, boss = attrs.get("boss-inbox"), attrs.get("boss")
    if not (inbox and boss and os.path.isdir(inbox)):
        return False
    company = (company_of or (lambda x: convos.inbox_company(x, settings_dir, gitx)))(inbox)
    if not company:
        return False
    at = now()   # 知らせの番号は新しく取る（タスク番号で書くと、--todo がそのタスクに足しが来たと数える。ledger.subject）
    deliver.log(inbox, wake.notice(wake.address(company, boss), deliver.new_id(at), wake.NOTE, None, deliver.stall_line(attrs, roster.RUN), at))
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
    reason = deliver.stop_verdict(payload, attrs, count, roster.RUN)
    if reason is None and count == deliver.STOP_LIMIT and deliver.stop_verdict(payload, attrs, 0, roster.RUN):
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
        reason = endings.stop_after(payload, cwd, attrs, count, os.path.dirname(config.path_of(attrs.get("config"), os.environ)), gitx,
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
    told = keep_claim(cwd, attrs) if attrs.get("role") else None
    if not attrs.get("role") or not attrs.get("ask") or chat.resumers(payload, shells):
        if told:
            out.write(json.dumps({"systemMessage": told}, ensure_ascii=False))
        return 0
    reason = stop_reason(payload, cwd, attrs, tmp_dir, company_of)
    if reason or told:
        out.write(json.dumps({**({"decision": "block", "reason": reason} if reason else {}),
                              **({"systemMessage": told} if told else {})}, ensure_ascii=False))
    return 0


def keep_claim(cwd, attrs, now=time.time):
    """部署の会話のターンの終わりに、受けたタスクの取り（属性 company.claim。taskclaim）を延ばし、属性を書き直す。持ち主に見せる訳か None。
    取りの印の無い場所では何も読まない。延ばせなくても会話は止めない。"""
    if not attrs.get("claim"):
        return None
    try:
        import taskclaim   # 印の在る部署だけが読む（Stop フックの起動を軽くする）
        stamp, told = taskclaim.keep(attrs, cwd, gitx, clock=now)
        # 読んだ後に待ち受けが次のタスクを渡して印を書き替えていれば、古いタスクの印で上書きしない
        if stamp is not ... and gitx.worktree_attrs(cwd).get(taskclaim.ATTR) == attrs.get(taskclaim.ATTR):
            provision.mark(cwd, gitx.root_of(gitx.common_dir(cwd)), {taskclaim.ATTR: stamp}, gitx)
    except Exception as e:   # noqa: BLE001（取りの延ばしの外れで、ターンの終わりを止めない）
        return f"works-dispatch: 受けたタスクの取り（claim）を延ばせなかった（{e}）"
    return told


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        try:
            sys.exit(stop_hook())
        except Exception as e:  # フックの誤りで会話を止めない。訳は利用者に見せる（終了の値 1 は止めずに stderr を出す）
            print(f"works-dispatch の Stop フックが動かなかった: {e}", file=sys.stderr)
            sys.exit(1)
    print("使い方: python3 orders.py stop（Stop フックとして。--ask・--deliver は dispatch.py から）", file=sys.stderr)
    sys.exit(2)
