#!/usr/bin/env python3
"""依頼の流れ（会社の形の設計 4.5・4.10 の 3・9.2）。入口の dispatch.py --ask ほかと、プラグインの Stop フックから呼ぶ。

dispatch.py の流れの続きで、ノード（nodes/deliver.py ほか）を呼ぶ順をここが持つ。ほかの部署と dispatch.py を同時に直すので、
ぶつかりを減らすために別のファイルにした。

--ask <宛先>（ask）: 頼む会話の場所から、宛先の部署を「会社/役」か部署の名前か会社の名前（その会社の窓口）で決め（deliver_target.find_target。会社は herdr に開いている
リポジトリ。tree と同じ読み方）、タスクの本文を頼む側の受信箱に置き、宛先の部署に知らせる。宛先（「会社/部署の名前」）の待ち受けが
居れば、宛先の会社の受信箱のログに知らせの 1 行を足し、待ち受けが会話を再開させる（nodes/wake.py）。立っている部署へのタスクは
いつも順番待ちに積み、待ち受けが居なければ、窓に打たずに部署の会話を attach で戻すか裏で起動し直して、始まりの待ち受けに渡させる
（askqueue.queue_ask）。宛先の部署が立っていなければ、--task と同じ道（deptstart._task）で
立て、最初の文でタスクを渡す。宛先の部署の属性に、受けたタスク（company.ask）と依頼元（company.boss・boss-account・boss-session・
boss-pane・boss-inbox）を書く。依頼元の名前は、頼んだ場所の名前（company.name。roster.place_name）か、会話の一覧の名前。--forward を添えれば、打った部署か窓口が受けているタスクを、このタスクで回したとして閉じる（forwarded。
回した先はログにだけ書き、依頼元の会話は起動しない）。

--take・--withdraw・--first は queuecmds.py（順番待ちのタスクを取る・取り下げる・先頭に回す）。順番待ちに積む段は askqueue.py、新しく部署を立てる段は
asknew.py（`_Asking` が継ぐ）、依頼元と親のタスクを決める部品は askboss.py（タスク a1e13d）。

--deliver <要約のファイル> の流れは delivers.py に在る（循環を解くために分けた。タスク 431aaa）。ほかの流れも役目で分けた（タスク 431aaa）:
--say・--note は says.py、--nudge は nudges.py、--wait・--rest・--done と結果報告の後に部署が残る訳は endings.py、部署の会話を見る・
起動し直す部品は convos.py、受信箱のログと順番待ちを探す部品は queues.py。順番待ちが渡らずに止まった部署を動かす部品は unstick.py（タスク 4f1797）。

`python3 orders.py stop`: プラグインの Stop フックの入口（パスは替えない）。判定の本体は stops.py（stops.stop_hook）。部署でない場所では
何もしない。差し戻しの文は stops.stop_reason が決める（結果報告の後の文は endings.stop_after）。
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import filex  # noqa: E402
    from ports import chat, term  # noqa: E402
    import roleload  # noqa: E402
    import windows  # noqa: E402
    import gitx  # noqa: E402
    import installed  # noqa: E402
    import deliver_front  # noqa: E402
    import deliver_target  # noqa: E402
    import inboxio  # noqa: E402
    import wakestate  # noqa: E402
    from nodes import deliver, provision, role, tools, tree  # noqa: E402
    import roster  # noqa: E402
    import convos  # noqa: E402
    import queues  # noqa: E402
    import endings  # noqa: E402
    import relays  # noqa: E402
    import askboss  # noqa: E402
    import askqueue  # noqa: E402
    import asknew  # noqa: E402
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
    except OSError:  # noqa: S110 印を書けなくても続ける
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
            print(f"- 回した元: タスク番号 {held} を閉じ、回した先をログに書く（依頼元 {mine.get('boss') or '-'} には知らせない。"
                  f"回した先の結果報告はこの会話に届くので、--deliver <要約> --for {held} で依頼元へ返す）")
        elif sent:
            print("\n".join(forwarded(mine, sent, ports, at)))
    return rc


def forwarded(attrs, sent, ports, cwd):
    """--forward で回した後: 受けたタスク（attrs の company.ask）から回した先のタスク（sent の id と to）への結び付きを、自分と依頼元の
    受信箱のログに kind forwarded で残し、受けたタスクを結果報告済みにする。依頼元には知らせない（回しただけの知らせで依頼元の会話を
    起動しない。依頼元は、結果か問いの結果報告で起きたときにログで追う）。回した先の結果報告は回した側に届き（回した側が見直してから
    返せるように、宛先は回した側）、結果と問いは回した側が --deliver --for <受けたタスク> で返す（依頼元はこの行から引く）。返す務めは行の
    印 relay（relays.RELAY）に書き、返すまで Stop フックが差し戻し、--done が断る（relays.relays_owed）。出す行を返す。"""
    held = attrs["ask"]
    common = ports.git.common_dir(cwd)
    record = {"id": held, "kind": "forwarded", "at": ports.now(), "child": sent["id"], "to": sent["to"], relays.RELAY: True,
              "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd},
              "boss": {f: attrs.get(k) for k, f in askboss.BOSS_FIELDS.items()}}
    boss_inbox = attrs.get("boss-inbox")
    for inbox in dict.fromkeys([deliver.inbox_of(common)] + ([boss_inbox] if boss_inbox and os.path.isdir(boss_inbox) else [])):
        deliver.log(inbox, record)
    try:
        provision.mark(cwd, gitx.root_of(common), {"delivered": held, endings.WAITING: None, endings.WAITING_WHY: None}, ports.git)
    except (gitx.GitError, OSError) as e:
        return [f"回した元の番号 {held} を結果報告済みにできなかった（{e}）。ログには回した先を書いた。--deliver で閉じる"]
    return [f"回した元の番号 {held} を閉じ、回した先 {sent['id']} をログに書いた。依頼元 {attrs.get('boss') or '-'} には知らせていない。"
            f"回した先の結果報告はこの会話に届くので、見直してから --deliver <要約> --for {held} で依頼元へ返す"
            "（返すまで、ターンの終わりに Stop フックが差し戻し、--done は断る）"]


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
    """--ask の断りの字: 理由（head の行と不足の項目 bad）、書き方の例（deliver_front.ASK_FORMAT）、最後に理由をもう 1 度 1 行で。例は長いので、
    出力を tail で切ると先頭の理由が落ち、理由を見ないまま本文を「x」の 1 行に縮めて打ち直す形で送られた（1 行の本文は題になって検査を
    通る。my_notes のタスク 20261126-083236-dbc8b7）。"""
    again = f"止めた理由（上の再掲）: {head[-1].removeprefix('止めた: ')}: " + " ／ ".join(" ".join(x.split()) for x in bad)
    return "\n".join(head + [f"  {x}" for x in bad] + [deliver_front.ASK_FORMAT, again])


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


class _Asking(asknew.NewDept):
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
        data, rest, bad = deliver_front.front(body)
        bad += deliver_front.front_problems(data, deliver_front.ASK_FIELDS)
        title = deliver_front.ask_title_of(body) or getattr(a, "title", None)   # 回し直し（--take）は順番待ちの件の題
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
            self.target = deliver_target.find_target(self.companies, gitx.root_of(self.common), a.ask, a.task,
                                              current_role(self.settings, ports.git), ask=True)
        except term.Error as e:
            print(f"止めた: {term.NAME} を読めない（{e}）")
            return 1
        except deliver_target.DeliverError as e:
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
        cause = self.cause = None if getattr(self.a, "via", None) else askboss.cause_of(self.a, self.here, self.ports)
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
                                                       "type": deliver_front.ask_type_of(self.data), "from": chat.session_of(ports.env),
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
        # 会話の外から外の口（--via）で打ったタスクの依頼元は、外の依頼元の名前「<口>:<名前>」（inboxio.outside_name）。会話の待ち受けの宛先と
        # 重ならないので、結果報告と知らせは会話を再開させず、台帳の行で依頼元へ返る（設計 docs/specs/2026-12-16-outside-requester-design.md の 3・4）
        named = inboxio.requester_name(getattr(a, "via", None), a.from_name, sid) or roster.place_name(self.here, sid, ports)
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
            bad = deliver_front.holder_problems(self.data.get("open"), self.relays, self.name) + (
                [deliver_front.OPEN_IN_BODY] if not getattr(self.a, "ask_id", None) and deliver.OPEN in deliver.parse(self.rest, {deliver.OPEN}) else [])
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
        self.cause_boss = askboss.cause_boss_of(a, here, ports, self.cause)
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
        home = next((c for c in companies if filex.same(c["root"], gitx.root_of(self.common))), self.company)   # 頼む側の会社
        # 窓口も決まらないときは、ツールの役の名前を依頼元に残す（askboss.lent_boss。今の依頼元に重ねても空のときだけ）
        boss.update(askboss.lent_boss(a.from_boss or {}, self.cause_boss,
                                      lambda: askboss.desk_boss(home["name"], companies, home["root"], current_role(settings, ports.git), ports.git),
                                      tool, dict(boss)))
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
            if to and dest_inbox and place_dir and wakestate.has_history(dest_inbox, place_dir):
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
        return askqueue.queue_ask(self.a, self.ports, self.notes, self.where, self.dept, dest_inbox, place_dir, to, heard, digest,
                         {"id": self.ask_id, "sender": self.sender, "body": self.body, "title": self.title, "inbox": self.inbox,
                          "required": self.required, "boss": self.boss, "fresh": fresh, "links": self.links, "from": self.origin,
                          "company": self.company["name"], "role": self.role, "own": self.self_ask, "goal": self.goal},
                         self.accounts_, self.sessions_, self.company["root"], self.sent)


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        try:
            sys.exit(stops.stop_hook())
        except Exception as e:  # フックの誤りで会話を止めない。訳は利用者に見せる（終了の値 1 は止めずに stderr を出す）
            print(f"works-dispatch の Stop フックが動かなかった: {e}", file=sys.stderr)
            sys.exit(1)
    print("使い方: python3 orders.py stop（Stop フックとして。--ask・--deliver は dispatch.py から）", file=sys.stderr)
    sys.exit(2)
