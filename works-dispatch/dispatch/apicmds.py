"""値を返す入口（API・MCP）の部品と、タスクの取り手（--claim など）・トークン（--token）・目標と領域（--goal など）の口。dispatch.py の振り分け（routing.py）が呼ぶ。
引数の表と、どの口を呼ぶかの順は持たない（dispatch.py・routing.py）。"""
import json
import os
import pathlib
import subprocess
import sys

from kit import timex
from ports import chat
import api_core
import areas
import boardview
import goals
from nodes import deliver


def result(a, **value):
    """--result <ファイル>: 終わりの値（番号・閉じた数など）を JSON で書く（API の値を返す入口が読む）。"""
    if a.result:
        pathlib.Path(a.result).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _child_env(env, mcp):
    """値を返す入口が打つ dispatch.py の環境。env を省けば今の環境で、mcp でなければ会話の id を外した物。"""
    env = dict(os.environ if env is None else env)
    if not mcp:
        env.pop(chat.SESSION_ENV, None)
    return env


def api_entries(cwd, env=None, run=subprocess.run, mcp=False):
    """受け口の層（api_core.Core）に渡す値を返す入口の 3 つ（api_core.Entries。設計の 3 の「値を返す入口」と 8）。どれも CLI の --ask・--note・--settle を、
    この dispatch.py を別の処理として打って通す（止める条件が CLI とずれない。--board の糸の中で print を拾い合わない。部署を立てる途中で
    落ちても --board を巻き込まない）。期限は足さない（D5。CLI の --ask を手で打つのと同じに、終わるまで待つ）。会話の id（chat.SESSION_ENV）は渡さない: --board を会話の中から立てても、API から来たタスクの
    依頼元はトークンの名前で、その会話ではない。
    mcp が真（MCP の stdio。設計の 5）なら逆に、環境をそのまま渡し、Claude Code の会話の中で動くなら --from-name を付けない: 依頼元は CLI の --ask を
    打ったときと同じに、打った会話から決める。会話の外（Codex など）で動くなら --from-name に受け口の名前（local）を付け、依頼元を外の依頼元の
    「mcp:local」にする（設計 docs/specs/2026-12-16-outside-requester-design.md の 3）。"""
    env = _child_env(env, mcp)
    in_chat = mcp and bool(chat.session_of(env))

    def boss(req):
        return [] if in_chat else [f"--from-name={req['boss']}"]

    def call(args):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "result.json")
            p = run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch.py"), *args, "--result", out], cwd=cwd, env=env,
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
        said = ["--answer", f"--text={req['answer']}"] if req.get("answer") else [f"--text={req['why']}"] if req.get("why") else []
        return call(["--settle", req["question"], *boss(req), f"--via={req['via']}", *said])

    return api_core.Entries(ask, note, settle)


def claim(a, ports, op, tid):
    """--claim・--heartbeat・--release（設計の 3 の「タスクを取る（claim）」）。取り手は local/<--claimant>。"""
    if not a.claimant:
        print("止めた: --claimant <名前> が要る（既定は置かない。書き忘れた 2 本が同じ名前で取り合いに勝たないため）")
        return 2
    common = ports.git.common_dir(os.getcwd())
    if not common:
        print("止めた: 打った場所が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    core = api_core.Core(None, boardview.inbox_for([deliver.inbox_of(common)], ports.git.common_dir), env=ports.env)
    code, got = core.claim(op, tid, api_core.Taker(api_core.LOCAL, a.claimant, via=None), a.ttl, a.fence)
    lease = got.get("lease")
    if code == 200:
        print(f"{tid}: " + (f"取り手 {lease['claimant']}・fence {lease['fence']}・期限 "
                            f"{timex.local(lease['lease_expires_at'], '%Y-%m-%d %H:%M:%S')}" if lease else "誰も取っていない"))
        return 0
    print(f"止めた: {tid}（{code} {got.get('reason')}）" + (f" {got.get('said')}" if got.get("said") else "")
          + (f" 今の取り手 {lease['claimant']}・fence {lease['fence']}" if lease else "")
          + (f" 状態 {got['state']}" if got.get("state") else ""))
    return 2 if code in (400, 404) else 1


def token(a):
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


def goal(a, ports, which):
    """目標の口（goals.py）へ渡す。一緒に使えないオプションを先に止める。"""
    allowed = {"--goal": ("goal-source", "by-owner", "under", "text", "on", "order", "done-when"),
               "--goal-set": ("title", "text", "under", "on", "order", "goal-status", "goal-source", "momentum", "momentum-note", "by-owner",
                              "done-when"),
               "--goal-update": ("text", "about", "by-owner"), "--goal-link": ("under", "single", "by-owner"), "--goals": ("all",),
               "--area-add": ("text", "order"), "--area-set": ("title", "text", "order", "area-status"),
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
            "--goals": goals.show, "--area-add": areas.add, "--area-set": areas.change,
            "--area-link": areas.link, "--areas": areas.show, "--goal-move": areas.move}[which](a, ports, cwd)
