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
起動し直す部品は convos.py、受信箱のログと順番待ちを探す部品は queues.py。順番待ちが渡らずに止まった部署を動かす部品は unstick.py（タスク 4f1797）。

`python3 orders.py stop`: プラグインの Stop フックの入口（パスは替えない）。判定の本体は stops.py（stops.stop_hook）。部署でない場所では
何もしない。差し戻しの文は stops.stop_reason が決める（結果報告の後の文は endings.stop_after）。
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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from ports import chat, term  # noqa: E402
    import roleload  # noqa: E402
    import windows  # noqa: E402
    import config  # noqa: E402
    import gitx  # noqa: E402
    import installed  # noqa: E402
    from nodes import deliver, provision, role, tools, tree, wake  # noqa: E402
    from taskcore import ledger  # noqa: E402
    import roster  # noqa: E402
    import convos  # noqa: E402
    import queues  # noqa: E402
    import endings  # noqa: E402
    import unstick  # noqa: E402
    import stops  # noqa: E402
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


for _s in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def current_role(settings, g=gitx):
    """find_target に渡す (会社, 役の名前) → 今の役の名前（その会社の形の former_names）。会社ごとに 1 度だけ読む。"""
    shapes = {}

    def current(company, name):
        if company["root"] not in shapes:
            info = tree.read_info(company["root"], settings, g)
            shapes[company["root"]] = roleload.load(info["path"], info["text"])
        return role.current(shapes[company["root"]], name)
    return current


def shape_role(root, settings, name, g=gitx):
    """会社の形（--task と同じ読み方。root が None なら無い）からその役の項目と、会社の形の注記（読み方の注記と形の誤り）。"""
    info = tree.read_info(root, settings, g) if root else {"path": None, "text": None, "notes": []}
    shape = roleload.load(info["path"], info["text"])
    return shape["roles"].get(role.current(shape, name)), info["notes"] + shape["problems"]


def gate_keys(the_role, what):
    """役の項目に知らない鍵か外した鍵（roleload.load の odd）が有れば、その役の --deliver・--ask を止める訳。無ければ None。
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
    goal（ask の docstring）が目標を持てば、タスクの行を書いた時と、同じ中身のタスクを使い回した時に goal_link を書く（log_goal_link）。
    段は _Asking が持ち、どれかの段が終了の値を返せばそこで止める。宛先の部署が立っていれば順番待ちに積み（to_standing）、
    無ければ新しく立てる（to_new）。"""
    run = _Asking(a, ports, cwd, task, sent, goal)
    for stage in (run.read_body, run.find_target, run.check_goal, run.check_own, run.read_role, run.run_gate,
                  run.name_sender, run.check_open, run.check_self, run.fill_boss, run.link_fields):
        rc = stage()
        if rc is not None:
            return rc
    if run.dept is not None:
        return run.to_standing()
    return run.to_new()


class _Asking:
    """_ask の 1 回の状態（タスクの本文・宛先・頼む側の会話・依頼元・ログに書く結び付き・注記の行）と、その段。段は止めるなら
    終了の値、続けるなら None を返す。"""

    def __init__(self, a, ports, cwd, task, sent, goal):
        self.a, self.ports, self.cwd, self.task, self.sent = a, ports, cwd, task, sent
        self.goal = goal or {}

    def read_body(self):
        """タスクの本文と頭書きを読み、足りなければ断る。頼む会話の場所が git でなければ止める。"""
        a = self.a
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
        self.body, self.data, self.rest, self.title = body, data, rest, title
        self.common = self.ports.git.common_dir(self.cwd)
        if not self.common:
            print(f"止めた: 頼む会話の場所 {self.cwd} が git でないので、受信箱を置けない（会社の本社か部署の場所から頼む）")
            return 2
        return None

    def find_target(self):
        """会社と部署を見渡して宛先（会社・部署・役）を決め、頼んだ会話の id と場所（here）を引く。"""
        a, ports = self.a, self.ports
        try:
            (self.cfg, self.accounts_, self.sessions_, self.panes, self.companies, self.settings,
             self.notes) = roster.survey(a.config, ports)
            self.target = deliver.find_target(self.companies, gitx.root_of(self.common), a.ask, a.task,
                                              current_role(self.settings, ports.git), ask=True)
        except term.Error as e:
            print(f"止めた: {term.NAME} を読めない（{e}）")
            return 1
        except deliver.DeliverError as e:
            print(f"止めた: {e}")
            return 2
        self.company, self.dept, self.role = self.target["company"], self.target["department"], self.target["role"]
        sid = self.sid = chat.session_of(ports.env)
        # 依頼元の窓は、頼んだ会話の居るペイン（windows.own_pane。環境変数 HERDR_PANE_ID は裏の会話では別のペインを指すことがある）。
        # Claude Code の外から頼んだ（会話の id が無い）なら、頼んだ会話が無いので窓も記録しない
        # 会話の一覧に見えなければ、打った会話の部署の場所（own_place。--forward で閉じるタスクと、このタスクの cause・依頼元をそろえる）
        self.here = next((s.get("cwd") for items in self.sessions_.values() for s in items
                          if sid and s.get("sessionId") == sid and s.get("cwd")),
                         None) or convos.own_place(ports, self.cwd)[0]
        return None

    def check_goal(self):
        """タスクの親（cause）を決め、領域と目標の結び忘れを断る。"""
        # 断る検査（領域・目標の結び忘れ）は、どの副作用（会社の形の取り直し・受ける会社のゲート・窓口の名付け・部署を起動する）よりも先に
        # する（断るタスクは何も変えない。2026-12-06、my_notes のタスク 265241）
        # API から来たタスク（via。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）は、打った場所（--board を立てた本社）が
        # 受けているタスクの子にしない（本社の窓口が受けているタスクの下に、電話から来たタスクが並ばない）。ルートのタスクとして結び忘れを判じる
        cause = self.cause = None if getattr(self.a, "via", None) else cause_of(self.a, self.here, self.ports)
        goal, notes = self.goal, self.notes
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
        return None

    def check_own(self):
        """部署だけのモデルと effort（own）を、立っている部署へのタスクに付けていれば断る。"""
        a, dept = self.a, self.dept
        own = self.own = [f"--{k} {v}" for k, v in (("model", getattr(a, "model", None)), ("effort", getattr(a, "effort", None))) if v]
        if dept is not None and own:
            # 部署だけのモデルと effort は立てるときに渡す物。立っている部署のタスクに付けても効かないので、黙って捨てずに止める
            print("\n".join(self.notes + [f"止めた: 宛先の部署 {self.company['name']}/{dept['attrs'].get('name') or self.role} は立っているので、"
                                          f"{'・'.join(own)} は効かない（部署だけの値は部署を新しく立てるときに渡す）。立っている部署の値を替えるなら "
                                          f"--move {dept['attrs'].get('name') or '<部署>'} {' '.join(own)} を打ってから、それを付けずに頼む"]))
            return 2
        return None

    def read_role(self):
        """宛先の役の項目（the_role）を会社の形から読み、知らない鍵が有れば断る。タスク番号（ask_id）を決める。"""
        a, ports, company = self.a, self.ports, self.company
        if self.dept is None and not a.dry_run:
            # 部署を新しく立てる: 結果報告の項目と起動するときの設定を、立てた後のフックと同じ会社の形で決める（--task と同じ。task には
            # 取り直したことを渡し、2 度は取らない）
            self.notes += [n for n in [provision.refresh_shape(company["root"], ports.git)] if n]
        self.the_role, problems = shape_role(company["root"], self.settings, self.role, ports.git)
        self.required = deliver.required_items(self.the_role)
        self.notes += problems
        why = gate_keys(self.the_role, "頼まなかった")
        if why:
            print("\n".join(self.notes + [f"止めた: {why}"]))
            return 2
        self.relays = (self.the_role or {}).get("ask_holders")
        # 外から来た番号（API の本文の id。given_id）は検査を飛ばさない。ask_id は回し直しの番号（題と本文の検査を飛ばす）で、別の道
        self.ask_id = getattr(a, "given_id", None) or getattr(a, "ask_id", None) or deliver.new_id(ports.now())
        return None

    def run_gate(self):
        """宛先の役に ask_check が在れば、受ける会社のゲートを走らせ、通さなければ断る。"""
        check = (self.the_role or {}).get("ask_check")
        if not check:
            return None
        a, ports, company, role = self.a, self.ports, self.company, self.role
        # 受ける会社のゲート: 頼む会話の会社でなく、受ける会社の origin の既定のブランチの中身で走らせる（止める中身は受ける会社の持ち物。
        # 代表の clone の作業ツリーは古いブランチのことがあるので、機械窓口のツールと同じ場所の作り方。242baa）
        try:
            # ゲートを走らせる一時の場所は here と別の名前で受ける（here は頼んだ会話の場所で、後の依頼元の場所・窓・受信箱に使う）
            with tools.place(company["root"], ports.git) as (gate_at, said):
                code, out = deliver.gate(check, gate_at, {"to": a.ask, "role": role, "body": self.body, "ask": self.ask_id,
                                                       "type": deliver.ask_type_of(self.data), "from": chat.session_of(ports.env),
                                                       "version": installed.plugin_version()},
                                         subprocess.run)
        except (gitx.GitError, OSError) as e:
            code, out, said = 1, str(e), None
        if said:
            self.notes.append(said)
        if code != 0:
            print("\n".join(self.notes + [f"止めた: 受ける会社 {company['name']} のゲート（役「{role}」の ask_check: {check}）が通さなかった"
                                          f"（終了の値 {code}）"] + [f"  {x}" for x in out.splitlines()]))
            return 2
        return None

    def name_sender(self):
        """頼む側のアカウントと名前（name・sender）と受信箱（inbox）を決める。名の無い本社の会話は窓口に名付ける。"""
        a, ports, sid = self.a, self.ports, self.sid
        found_account, found_name = ports.caller(self.sessions_)
        self.inbox = deliver.inbox_of(self.common)
        named = a.from_name or roster.place_name(self.here, sid, ports)
        if not named and sid and not getattr(a, "from_boss", None) and not getattr(a, "tool_boss", None):
            # 会社の形に desk_role が在る会社の本社の会話は、初めて頼むときに窓口に名付ける（reorg.auto_desk。タスク ee7368）
            import reorg   # 窓口の名付けは --ask のときだけ要る。Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
            named, more = reorg.auto_desk(a, ports, self.here, sid, self.sessions_, self.cfg, self.companies)
            self.notes += more
        self.account, self.name = a.from_account or found_account, named or found_name
        self.sender = self.name or "名の無い会話"
        return None

    def check_open(self):
        """未解決の質問（頭書きの open）を、宛先の役の ask_holders の検査に掛ける。役が受けないのに書いていれば断る。"""
        if self.relays is not None:
            # 問いを受ける役（相談）へ宛てたタスクにも、未解決の質問（頭書きの open）が在れば同じ担当者の検査を掛ける。頼む側が自分で持つ物は
            # 頼む側の名前を担当者に書ける
            # 回し直し（--take）の本文は、頭書きの入る前に積まれた物も在るので、本文の見出しは見ない
            bad = deliver.holder_problems(self.data.get("open"), self.relays, self.name) + (
                [deliver.OPEN_IN_BODY] if not getattr(self.a, "ask_id", None) and deliver.OPEN in deliver.parse(self.rest, {deliver.OPEN}) else [])
            if bad:
                print(refusal(self.notes + [f"止めた: 宛先の役「{self.role}」へのタスクの未解決の質問に、担当者が足りない（役の ask_holders の検査）"], bad))
                return 2
        elif self.data.get("open"):   # 受ける役が未解決の質問を読まないのに書いた（ログにも残らず、黙って捨てることになる）
            print("\n".join(self.notes + [f"止めた: 宛先の役「{self.role}」はタスクの未解決の質問（頭書きの [[open]]）を受けない（役に ask_holders が無い）。"
                                          "疑問は本文に書く"]))
            return 2
        return None

    def check_self(self):
        """宛先がこの会話自身なら断る（ツールが回したタスクは順番待ちに積む: to_self_queue）。"""
        a, dept, target = self.a, self.dept, self.target
        self.self_ask = dept is not None and bool(self.sid) and dept["attrs"].get("session") == self.sid   # 宛先の会話が、頼むこの会話
        # 機械のツールが片づかずに回したタスク（calls.hand_over。依頼元は合図の物を借りる）は、頼んだのがこの会話でなくツールなので、
        # 宛先がこの会話でも止めず、下で順番待ちに積む（--land を打った点検の部署へ、合図の CI の見張りが赤を回すと、ここで止まって
        # 赤がどこにも届かなかった。タスク番号 20261031-122658-baff87。タスク c02eef）
        self.to_self_queue = self.self_ask and getattr(a, "self_queue", False) and getattr(a, "from_boss", None)
        if self.self_ask and not self.to_self_queue:
            print("\n".join(self.notes + [f"止めた: 宛先「{a.ask}」はこの会話自身（{dept['attrs'].get('name') or dept['path']}）"
                                          + (f"。{target['via']}が、この会話だった" if target.get("via") else "")]))
            return 2
        if target.get("via"):
            self.notes.append(f"宛先「{a.ask}」は{target['via']}の {self.company['name']}/{dept['attrs'].get('name')} に届ける")
        return None

    def fill_boss(self):
        """部署に書く依頼元の属性（boss）を決める。合図・リマインダー・ツールのタスクは、渡された物か親のタスクの依頼元か窓口を借りる。"""
        a, ports, goal, here = self.a, self.ports, self.goal, self.here
        # 結果報告を受ける受信箱は、頼んだ会話の居る場所の会社の物（待ち受けはそこで宛先を受ける）。コマンドを打った場所（cwd）がほかの会社の
        # clone でも替えない（段取りが claude-plugins の clone で打ったタスクの返り先が claude-plugins の受信箱になり、段取りの待ち受けに
        # 届かなかった。my_notes のタスク 20261017-054115-5bc0b0）
        here_common = ports.git.common_dir(here) if here != self.cwd else self.common
        boss = self.boss = {"ask": self.ask_id, "boss": self.name, "boss-account": self.account, "boss-session": self.sid,
                            "boss-pane": windows.own_pane(here, self.sid, self.panes) if self.sid else None,
                            "boss-inbox": deliver.inbox_of(here_common) if here_common else self.inbox}
        if goal.get("goal"):
            named_goal = goal.get("title") or goal["goal"]
            self.notes.append(f"目標『{named_goal}』（{goal['goal']}）の下に結ぶ。報告に「目標『{named_goal}』の下」と添える")
        if goal.get("area"):
            self.notes.append(f"領域『{goal.get('area_title') or goal['area']}』（{goal['area']}）に結ぶ")
        self.cause_boss = cause_boss_of(a, here, ports, self.cause)
        tool = getattr(a, "tool_boss", None)   # 機械のツールが片づかずに回したタスク（calls.hand_over）の、ツールの役の名前
        if getattr(a, "from_boss", None) or (tool and not (self.name or self.sid)):
            self._lend_boss(tool)
        if not boss.get("boss"):
            self.notes.append("依頼元が分からないので、このタスクの結果報告の返り先が無い（会話の中から打つか --from-name を渡す）")
        return None

    def _lend_boss(self, tool):
        # 合図で回したタスク（calls.fire）・リマインダーのタスク: 依頼元は渡された物。会話の外から --call したツールのタスクは、頼んだ会話が
        # 無いので、合図のタスクと同じく親のタスクの依頼元か窓口を借りる
        a, ports, boss, companies, settings = self.a, self.ports, self.boss, self.companies, self.settings
        home = next((c for c in companies if os.path.realpath(c["root"]) == os.path.realpath(gitx.root_of(self.common))), self.company)   # 頼む側の会社
        own_inbox = boss["boss-inbox"]
        boss.update(lent_boss(a.from_boss or {}, self.cause_boss,
                              lambda: desk_boss(home["name"], companies, home["root"], current_role(settings, ports.git), ports.git)))
        if tool and not (boss.get("boss") or boss.get("boss-session")):
            # 窓口も決まらない（会社の形の desk に書いた窓口の会話が開いていない）: ツールの役の名前を依頼元に残す。依頼元が空だと、
            # 立った部署の --deliver が知らせの宛先を作れずに failed になり、結果報告済みにならないので --done も断られた（タスク番号
            # 20261105-043534-61c373。タスク 70d941）。結果報告はその名前に宛てた知らせとしてログに置かれ、タスクは閉じる
            boss.update({"boss": tool, "boss-inbox": boss.get("boss-inbox") or own_inbox})   # 合図の空の依頼元は受信箱も空で上書きする
        self.name = boss.get("boss")
        self.sender = self.name or self.sender

    def link_fields(self):
        """タスクの行に書く結び付き（links）・依頼元（origin）・宛先の名（where）を決める。機械だけの役なら断る。"""
        a = self.a
        # タスクの行の親の鍵。束の合図で回したタスクは、乗った部署のタスクも親に並べる（calls.fire）
        # assignee（取り手の名前の全体。その取り手だけがタスクを取れる）と via（api・mcp。API から来た行の印）も、タスクの行に書くフィールド
        self.links = {"cause": self.cause, **({"causes": a.causes} if getattr(a, "causes", None) else {}),
                      **({"cause_boss": self.cause_boss} if self.cause_boss else {}),
                      **({"assignee": a.assignee} if getattr(a, "assignee", None) else {}),
                      **({"via": a.via} if getattr(a, "via", None) else {})}
        # 依頼元の場所は、頼んだ会話の部署の場所（here）。打った場所（cwd）を書くと、部署の会話がシェルで本社へ移って打ったタスクを、
        # --done と Stop フックが部署の出したタスクと見ず（asked_here・wake_knot.open_children）、返事を待たずに畳めた
        self.origin = {"name": self.name, "account": self.account, "session": self.boss["boss-session"], "place": self.here}
        self.where = f"{self.company['name']}/{(self.dept or {}).get('attrs', {}).get('name') or self.role}"
        if (self.the_role or {}).get("machine"):
            print("\n".join(self.notes + [f"止めた: 役「{self.role}」は機械だけの役（AI の部署を持たない）なので頼めない。ツールを --call で呼ぶ"
                                          f"（--tree がツールを出す）"]))
            return 2
        return None

    def to_standing(self):
        """宛先の部署が立っている: 同じ中身のタスクが動いていれば使い回し、でなければ順番待ちに積む（_queue）。"""
        a, ports, dept, company, notes = self.a, self.ports, self.dept, self.company, self.notes
        held = dept["attrs"].get("ask")
        pending = held and dept["attrs"].get("delivered") != held
        digest = deliver.digest(self.body)
        if pending and dept["attrs"].get("ask-digest") == digest:
            self.sent.update(id=held, to={"company": company["name"], "name": dept["attrs"].get("name"), "role": self.role})
            if not a.dry_run:   # 使い回すタスクも目標に結ぶ（結ぶと出したのに行が無い、を作らない）
                queues.log_goal_link(self.goal, held, self.name, ports)
            print("\n".join(notes + [f"タスク {held} → {self.where}  同じ中身のタスクが動いている（新しく積まない）"]))
            return 0
        dest_common = ports.git.common_dir(company["root"])
        dest_inbox = deliver.inbox_of(dest_common) if dest_common else None
        place_dir = ports.git.git_dir(dept["path"])
        to, heard = convos.listener(dest_inbox, company["name"], dept["attrs"].get("name"))
        fresh = (self.the_role or {}).get("context") == NEW
        spot = (dest_inbox, place_dir, to, heard, digest, fresh)
        if self.to_self_queue:
            # この会話のターンの終わりの待ち受け（wake_hook）が、今のタスクの後に渡す。窓には打たない（打つと、動いているこの会話の入力に混ざる）
            if to and dest_inbox and place_dir and wake.has_history(dest_inbox, place_dir):
                return self._queue(spot)
            print("\n".join(notes + [f"止めた: 宛先「{a.ask}」はこの会話自身（{dept['attrs'].get('name') or dept['path']}）で、"
                                     "この作業場に待ち受けの居た跡が無いので、順番待ちに積んでも渡す者が居ない。"
                                     "この会話で上のツールの出力を読んで進めるか、ほかの部署に頼む"]))
            return 2
        if a.task or a.branch:
            notes.append(f"宛先の部署 {self.where} は立っているので、--task・--branch は使わない")
        if to and dest_inbox and place_dir:
            # 立っている部署へは、いつも順番待ちに積み、部署の待ち受けが裏で渡す。部署の窓（herdr のペイン）には打たない（持ち主
            # 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe。--say・--nudge と同じ形にした。タスク番号 d70b23）。
            # 前は待ち受けの居ない部署の窓にタスクの 1 行を打ち、タスクごとに空の会話で受ける役には先に /clear を打っていた。今は空にするのも
            # 渡す待ち受けがする（wake_hook の fresh）
            return self._queue(spot)
        print("\n".join(notes + [f"止めた: 宛先の部署 {self.where} の名前（company.name）・受信箱・作業場の git の場所のどれかを引けないので、順番待ちに積めない"
                                 "（部署の窓には打たない。--tree で部署の場所を確かめる）"]))
        return 1

    def _queue(self, spot):
        """順番待ちに積み、待ち受けが渡す（タスク番号の設計 4.1）。窓には打たない（タスク番号 9dccfe・d70b23）。spot は
        (宛先の受信箱, 部署の git の場所, 待ち受けの宛先, 待ち受けが居るか, 本文の digest, タスクごとに空の会話で受けるか)。"""
        dest_inbox, place_dir, to, heard, digest, fresh = spot
        return queue_ask(self.a, self.ports, self.notes, self.where, self.dept, dest_inbox, place_dir, to, heard, digest,
                         {"id": self.ask_id, "sender": self.sender, "body": self.body, "title": self.title, "inbox": self.inbox,
                          "required": self.required, "boss": self.boss, "fresh": fresh, "links": self.links, "from": self.origin,
                          "company": self.company["name"], "role": self.role, "own": self.self_ask, "goal": self.goal},
                         self.accounts_, self.sessions_, self.company["root"], self.sent)

    def to_new(self):
        """宛先の役の部署が無い: タスクごとに新しい部署を立て、最初の文でタスクを渡す。"""
        # 宛先の役の部署が無い: タスクごとに新しい部署を立てる（会社の形の設計 4.10 の 2。ブランチの名前は頼む側が渡す）
        if self.target.get("asked"):
            self._name_asked()
        rc = self._check_new()
        if rc is not None:
            return rc
        if self.a.dry_run:
            print("\n".join(self.notes + [f"頼む先: {self.company['name']} に部署 {self.a.task}（役 {self.role}、ブランチ {self.a.branch}）を立て、最初の文で頼む"
                                          + (f"（部署だけの値: {'、'.join(self.own)}）" if self.own else ""),
                                          f"- 受信箱: {self.inbox}",
                                          "- 書く属性: " + "、".join(f"company.{k}={v}" for k, v in self.boss.items() if v)]))
            return 0
        return self._start_new()

    def _name_asked(self):
        """頼まれたときだけ立てる受け持ちへのタスク: 部署の名前とブランチを決めて a に入れる。"""
        # 頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask）: 部署の名前は受け持ちの名前、ブランチはタスク番号から作る
        # （--task・--branch を渡さなくてよい）。部署は畳む部署で立ち（deptstart._task が role.lifetime_at を見る）、結果報告してメインブランチに
        # 入れたら --done で畳まれる。per-ask の受け持ちは、タスクごとに「<受け持ち>：<タスク番号の終わり 6 字>」の部署を立てる（並べて進む）
        # 既定のブランチ名は、在るブランチと ref の名前でぶつかれば次の候補にする（ブランチ work の在るリポジトリでは work/ask-… を
        # 作れない。my_notes のタスク e77306）
        a, target, ask_id = self.a, self.target, self.ask_id
        branch = a.branch
        if not branch:
            first, names = gitx.ASK_BRANCHES[0].format(ask_id[-6:]), self.ports.git.branch_names(self.company["root"])
            branch = gitx.ask_branch(ask_id[-6:], names)
            if branch != first:
                self.notes.append(f"既定のブランチ名 {first} は在るブランチ {gitx.clash(names, first)} とぶつかるので、{branch} にする")
        a = self.a = argparse.Namespace(**{**vars(a), "task": asked_name(target, ask_id), "branch": branch})
        self.notes.append(f"{target["asked"]} は " + ("per-ask の受け持ち（タスクごとに別の部署で受ける）" if target.get("per_ask")
                                                          else "until-idle の受け持ち（頼まれたときに立て、手が空いたら畳む）")
                          + f"なので、部署 {a.task}（ブランチ {a.branch}）を立てる")

    def _check_new(self):
        """新しく立てる部署の名前・ブランチ・dispatch の設定を確かめ、repo を決める。頼んだ会話の居るブランチには立てない。"""
        a, notes, company = self.a, self.notes, self.company
        if not (a.task and a.task.strip() and a.branch):
            print("\n".join(notes + [f"止めた: {company['name']} に役「{self.role}」の always の部署が無いので新しく立てる。"
                                     "部署の名前を --task <名前>、ブランチを --branch <ブランチ> で渡す"]))
            return 2
        if self.cfg is None:
            print("\n".join(notes + ["止めた: 部署を立てるには、読める dispatch の設定が要る（アカウントと使用率の上限を読む。"
                                     "ファイルが無ければ既定で動くが、在って読めない物は直す）"]))
            return 2
        self.repo = config.repo_at(self.cfg, company["root"], self.ports.origin)
        if own_branch(self.cwd, a.branch, self.repo.source, self.ports.git):
            # 部署はブランチの作業場で起動するので、頼んだ会話の居るブランチには立たない。前は立てる道が「会話がもう開いている」で
            # 何もせず、ログに訳の無い failed を残し、会話は道を持ち主に問い直した（3d3ccc）
            print("\n".join(notes + [f"止めた: ブランチ {a.branch} は、このタスクを打った会話の居る作業場 {self.cwd} が開いている。部署は"
                                     "ブランチの作業場で起動するので、同じブランチには立てない。この会話がそのブランチの作業場に居るので、"
                                     "部署を立てずにこの会話で進める（別の仕事なら別の --branch で頼む）"]))
            return 2
        return None

    def _start_new(self):
        """タスクを取り（taskclaim）、本文を受信箱に置いて部署を立て（task）、届いたかをログに書く。終了の値を返す。"""
        # 同じタスクに会話を 2 本立てない（taskclaim。my_notes のタスク f0e56a）: 立てる前に、立てる部署（clone とブランチ）がタスクを取る。
        # 頼み直し（--take --ask）のタスクはログに在るので、ほかの部署が生きた lease を持てば止める。新しい番号はまだログに無いので、
        # 立てた後に取る
        import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
        a, ports, ask_id, company = self.a, self.ports, self.ask_id, self.company
        dest_common = ports.git.common_dir(company["root"])
        claim_boxes = [deliver.inbox_of(dest_common) if dest_common else None, self.inbox, self.boss["boss-inbox"]]
        pre, stamp, claim_why = taskclaim.take(ask_id, self.repo.source, a.branch, claim_boxes, ports.git, ports.env)
        if pre == taskclaim.HELD:
            print("\n".join(self.notes + [f"止めた: {claim_why}"]))
            return 1
        path = deliver.put(self.inbox, f"{ask_id}-ask.md", self.body)
        rc, said = self._run_task(path)
        got, status = self._log_new(path, rc, said)
        self._settle_claim(status, got, (pre, stamp, claim_why), claim_boxes)
        if status == "sent":
            self.sent.update(id=ask_id, to={"company": company["name"], "name": a.task, "role": self.role})
        print("\n".join(self.notes + [f"タスク {ask_id} → {company['name']}/{a.task}（新しく立てた部署）  {status}", f"- 本文: {path}"]))
        return rc if status == "sent" else (rc or 1)

    def _run_task(self, path):
        """部署を立てる道（task）を、画面に書いた物を拾いながら走らせる。(終了の値, 拾った物の StringIO)。"""
        ns = argparse.Namespace(**{**vars(self.a), "brief": path, "role": self.role})
        said = io.StringIO()
        try:
            with contextlib.redirect_stdout(said):
                rc = self.task(self.cfg, self.repo, ns, self.ports, extra_attrs=self.boss, tail=deliver.tail(self.required, roster.RUN),
                               refreshed=True)
        finally:
            sys.stdout.write(said.getvalue())   # 立てる道が誤りで抜けても、そこまでに書いた物を捨てない
        return rc, said

    def _log_new(self, path, rc, said):
        """立てた部署の場所（got）を引き、届いたか（sent か failed）を決めてタスクの行と goal_link をログに書く。(got, 届いたかの語)。"""
        a, ports, ask_id = self.a, self.ports, self.ask_id
        try:
            got = next((p for p in ports.places(self.repo) if p.get("branch") == a.branch), None)
        except term.Error as e:
            got = None
            self.notes.append(f"立てた後に部署の場所を読めない（{e}）")
        attrs = ports.attrs(got["path"]) if got else {}
        # 届いたかは、部署にこのタスクの属性が在り、会話の id（company.session）が書かれたか、立てる道が会話を起動して窓につないだ（rc 0）かで見る。
        # 前は会話の id だけを見たので、会話の id を書く git が設定の鍵の取り合いで断られると、タスクが部署の会話に届いて作業が始まっていても
        # failed と書き、--forward と未解決の質問の担当者の検査がこの番号を使えなかった（my_notes のタスク 8fc454。55ff19）。
        # 会話の id が無いまま届いたときは、書けなかった訳を detail に残す
        status = "sent" if attrs.get("ask") == ask_id and (attrs.get("session") or rc == 0) else "failed"
        queues.log_ask(self.inbox, self.boss["boss-inbox"], {"id": ask_id, "kind": "ask", "at": ports.now(), "status": status,
                            "detail": None if status == "sent" and attrs.get("session") else (why_not(said.getvalue()) or f"rc={rc}"),
                            **self.links, "from": self.origin,
                            "to": {"company": self.company["name"], "name": a.task, "role": self.role, "branch": a.branch,
                                   "path": got and got["path"], "pane": None}, "file": path, "title": self.title})
        queues.log_goal_link(self.goal, ask_id, self.name, ports)
        return got, status

    def _settle_claim(self, status, got, claim, claim_boxes):
        """タスクの取り（claim。taskclaim.take の (結末, 印, 訳)）の後始末: 届けば取り（まだなら今取る）を部署の属性に書き、届かなければ放す。"""
        import taskclaim   # Stop フック（orders.py stop）が読み込む物を増やさないため、ここで読む
        ports = self.ports
        pre, stamp, claim_why = claim
        if status == "sent" and pre != taskclaim.TAKEN:
            pre, stamp, claim_why = taskclaim.take(self.ask_id, self.repo.source, self.a.branch, claim_boxes, ports.git, ports.env)
            if pre == taskclaim.HELD:   # 番号を知る者がほかに無いので起きないはず。起きたら訳を出す（立てた部署は止めない）
                self.notes.append(f"注記: {claim_why}")
        if status == "sent" and pre == taskclaim.TAKEN and got:
            try:
                provision.mark(got["path"], self.repo.source, {taskclaim.ATTR: stamp}, ports.git)
            except (gitx.GitError, OSError) as e:
                self.notes.append(f"タスクの取り（claim）を部署の属性に書けなかった（{e}）。期限〔{taskclaim.TTL // 60} 分〕を延ばせない")
        elif pre == taskclaim.TAKEN:
            self.notes += [f"注記: {x}" for x in [taskclaim.release(stamp, claim_boxes, ports.git, ports.env)] if x]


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
    - 窓に会話が居れば、順番待ちが渡らずに止まった部署と同じに動かす（unstick.wake_stuck。ターンの途中ならターンの終わりの待ち受けが渡し、
      手が空いていれば裏の会話を止めて attach で起動し直す）。
    積んだ（か同じ中身が積まれていた）なら、sent にそのタスクの id と宛先を書く。"""
    q = _QueueAsk(a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent)
    waiting = wake.queued(dest_inbox, place_dir)
    same = q.same_in(waiting)
    if same:
        q.sent.update(id=same.get("id"), to=q.dest)
        if not a.dry_run:
            q.notes += unstick.wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source)
            q.link_goal(same.get("id"))
        return q.report_same(same)
    file = os.path.join(ask["inbox"], f"{ask['id']}-ask.md")
    if a.dry_run:
        return q.preview(waiting, file)
    path = deliver.put(ask["inbox"], os.path.basename(file), ask["body"])
    line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], path, ask["required"], roster.RUN)
    marks = {**ask["boss"], "fresh": FRESH if ask["fresh"] else None, "ask-digest": digest}
    stop = q.enqueue(path, line, marks)
    if stop is not None:
        return stop
    convos.start_reading(dest_inbox, place_dir, q.notes)
    deliver.log(dest_inbox, wake.notice(to, ask["id"], wake.QUEUED, path, None, ports.now()))
    q.record(path, q.wake_dept())
    return 0


class _QueueAsk:
    """queue_ask の 1 回分の値（宛先の部署・受信箱・積む中身）と段（同じ中身の確かめ・dry-run の表示・錠の中の積み・部署を動かす・ログ）。"""

    def __init__(self, a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent):
        self.a, self.ports, self.notes, self.where, self.dept = a, ports, notes, where, dept
        self.dest_inbox, self.place_dir, self.to, self.heard, self.digest = dest_inbox, place_dir, to, heard, digest
        self.ask, self.accounts_, self.sessions_, self.source, self.sent = ask, accounts_, sessions_, source, sent
        self.dest = {"company": ask["company"], "name": dept["attrs"].get("name"), "role": ask["role"]}

    def same_in(self, waiting):
        """順番待ちの中の、同じ中身（digest）の 1 件か None。"""
        return next((q for q in waiting if q.get("digest") == self.digest), None)

    def link_goal(self, task_id):
        """目標のログに、このタスクを結ぶ。"""
        queues.log_goal_link(self.ask.get("goal"), task_id, (self.ask.get("from") or {}).get("name"), self.ports)

    def report_same(self, same):
        """同じ中身が積まれていたので出力する（新しくは積まない。sent は呼ぶ側が先に書く）。"""
        print("\n".join(self.notes + [f"タスク {same.get('id')} → {self.where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
        return 0

    def preview(self, waiting, file):
        """--dry-run: 積む先と、会話に渡す 1 行を出す。"""
        ask, heard = self.ask, self.heard
        line = deliver.ask_line(ask["id"], ask["sender"], ask["body"], file, ask["required"], roster.RUN)
        print("\n".join(self.notes + [f"頼む先: {self.where}  順番待ちに積む（{len(waiting) + 1} 件目。窓には打たない。"
                                      + ("待ち受けが渡す）" if heard else "待ち受けが居ないので、窓に会話が居なければ attach で戻し、"
                                         "居れば手が空いてから裏で起動し直して、会話の始まりの待ち受けが渡す）"),
                                      f"順番待ち: {wake.queue_dir(self.dest_inbox, self.place_dir)}", f"会話に渡す 1 行: {line}",
                                      "渡すときに書く属性: " + "、".join(f"company.{k}={v}" for k, v in ask["boss"].items() if v)]))
        return 0

    def enqueue(self, path, line, marks):
        """錠の中で順番待ちに積む。積まずに終わるなら終わりの値（宛先が畳まれた 1・同じ中身が先に積まれた 0）、積んだら None。"""
        ask, dest_inbox, place_dir = self.ask, self.dest_inbox, self.place_dir
        with wake.ask_lock(dest_inbox, place_dir):
            # 錠の中で宛先の属性を読み直す（読んでから今までの間に --handover が宛先を畳んでいれば、誰も渡さない順番待ちに積まない）
            if moved_away(self.dept["attrs"], self.ports.attrs(self.dept["path"])):
                print("\n".join(self.notes + [moved_text(self.where)]))
                return 1
            # 同じ中身の確かめを錠の中でし直す（錠の外で見てから今までの間に、同じタスクを打ったほかの --ask が積んでいれば 2 度渡る）
            same = self.same_in(wake.queued(dest_inbox, place_dir))
            if same:
                self.sent.update(id=same.get("id"), to=self.dest)
                self.link_goal(same.get("id"))   # dry-run は錠の前で返っている
                return self.report_same(same)
            wake.enqueue(dest_inbox, place_dir, {"id": ask["id"], "to": self.to, "file": path, "line": line, "digest": self.digest,
                                                 "marks": marks, "at": self.ports.now(), "from": ask["sender"], "title": ask.get("title")})
        return None

    def wake_dept(self):
        """積んだ後に部署を動かす。戻せなかったときだけ、その訳（said）を返す。"""
        ask, dept, ports = self.ask, self.dept, self.ports
        failed = None
        if ask.get("own"):
            pass   # 宛先は頼んだこの会話（calls.hand_over）で、動いている。戻しも 1 行も要らない（ターンの終わりの待ち受けが渡す）
        elif not self.heard and convos.live_window(dept, ports) is None:
            if not dept.get("head_office"):
                self.notes += convos.nudge_notice(dept, self.to, self.dest_inbox, ports)
            pane, said = convos.revive(dept, self.accounts_, ports, self.sessions_, self.source)
            self.notes.append(said)
            if pane is None:
                # タスクは積んだので届いている（--forward は閉じてよい）。戻せなかったことはログのタスクの行の detail と出力に残す
                failed = said
        else:   # 待ち受けが居ても渡らずに止まっていれば動かす。居なければ、ターンの途中ならターンの終わりに張られ、手が空いていれば起動し直す
            self.notes += unstick.wake_stuck(dept, self.where, self.dest_inbox, self.place_dir, self.accounts_, ports, self.sessions_, self.source)
        return failed

    def record(self, path, failed):
        """ログに積んだ行を足し、目標に結び、sent を書いて出力する。"""
        ask, dept, ports = self.ask, self.dept, self.ports
        n = len(wake.queued(self.dest_inbox, self.place_dir))
        detail = f"順番待ちに積んだ（{n} 件目。{'待ち受けが渡す' if self.heard else '部署の待ち受けが張られたら渡す'}）"
        if failed:
            detail += f"。部署の会話を戻せなかった（{failed}）。会話が戻れば、その始まりの待ち受けが渡す"
        queues.log_ask(ask["inbox"], ask["boss"]["boss-inbox"], {"id": ask["id"], "kind": "ask", "at": ports.now(), "status": "queued", "detail": detail,
                                   **ask["links"], "from": ask["from"], "to": {"company": ask["company"], "name": dept["attrs"].get("name"),
                                                              "role": ask["role"], "branch": dept["branch"], "path": dept["path"],
                                                              "pane": None, "wake": self.to}, "file": path, "title": ask.get("title")})
        self.link_goal(ask["id"])
        self.sent.update(id=ask["id"], to=self.dest)
        print("\n".join(self.notes + [f"タスク {ask['id']} → {self.where}  {detail}", f"- 本文: {path}"]))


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


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        try:
            sys.exit(stops.stop_hook())
        except Exception as e:  # フックの誤りで会話を止めない。訳は利用者に見せる（終了の値 1 は止めずに stderr を出す）
            print(f"works-dispatch の Stop フックが動かなかった: {e}", file=sys.stderr)
            sys.exit(1)
    print("使い方: python3 orders.py stop（Stop フックとして。--ask・--deliver は dispatch.py から）", file=sys.stderr)
    sys.exit(2)
