"""タスクを外から操作する口: 値を返す入口（API・MCP）の部品と、タスクの取り手（--claim など）・トークン（--token）・MCP のサーバー（--mcp）の引数と段。
受け口の層は api_core.py、MCP のサーバーは mcp_stdio.py が持つ。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import typing

import routing

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    import api_core
    import argparse
    from apitypes import AskRequest, EntryOut, NoteRequest, SettleRequest
    from collections.abc import Callable, Iterable, Mapping
    from wiring import Ports
    from taskcore.wordtypes import ClaimOp


def options(ap: argparse.ArgumentParser) -> None:
    """引数の定義: タスクを外から操作する API・MCP。"""
    ap.add_argument("--claim", metavar="タスク番号", help="タスクを期限つきで取る（--claimant が要る。--ttl で期限の秒。答えに fence の番号が出る）")
    ap.add_argument("--heartbeat", metavar="タスク番号", help="取ったタスクの期限を延ばす（--claimant と --fence が要る。--ttl で期限の秒）")
    ap.add_argument("--release", metavar="タスク番号", help="取ったタスクを外す（--claimant と --fence が要る）")
    ap.add_argument("--claimant", metavar="名前", help="--claim・--heartbeat・--release と一緒に: 取り手の名前（[a-z0-9._-] の 1〜64 字。"
                    "ログには local/<名前> で残る。既定は無い）")
    from taskcore import claim as claim_rules
    ap.add_argument("--ttl", type=int, metavar="秒", help=f"--claim・--heartbeat と一緒に: 期限の長さ（{claim_rules.TTL_MIN}〜{claim_rules.TTL_MAX}。"
                    f"省けば --claim は {claim_rules.TTL_DEFAULT}、--heartbeat は今の期限の長さ）")
    ap.add_argument("--fence", type=int, metavar="番号", help="--heartbeat・--release と一緒に: --claim が出した fence の番号")
    ap.add_argument("--token", nargs="+", metavar=("new|revoke", "名前"), help="API のトークンを作る（new <名前> --scope <範囲>。値は 1 度だけ出す）"
                    "か消す（revoke <名前>）。置き場は ~/.config/works-dispatch/tokens.toml")
    ap.add_argument("--scope", choices=routing.TOKEN_SCOPES, help="--token new と一緒に: read・ask・owner（owner は持ち主の問いを閉じられる。"
                    "対話の端末からだけ作れる）")
    from ports import chat
    ap.add_argument("--mcp", action="store_true", help=f"MCP の stdio のサーバーとして動く（{chat.NAME}・Codex の設定から起動する。範囲は環境変数 "
                    "WORKS_DISPATCH_SCOPE の read か ask。docs/api.md の「MCP の stdio」）")


def result(a: argparse.Namespace, **value: object) -> None:
    """--result <ファイル>: 終わりの値（番号・閉じた数など）を JSON で書く（API の値を返す入口が読む）。"""
    if a.result:
        pathlib.Path(a.result).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _child_env(env: Mapping[str, str] | None, mcp: bool) -> dict[str, str]:
    """値を返す入口が打つ dispatch.py の環境。env を省けば今の環境で、mcp でなければ会話の id を外した物。"""
    out = dict(os.environ if env is None else env)
    if not mcp:
        from ports import chat
        out.pop(chat.SESSION_ENV, None)
    return out


def api_entries(cwd: str, env: Mapping[str, str] | None = None, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run, mcp: bool = False) -> api_core.Entries:
    """受け口の層（api_core.Core）に渡す値を返す入口の 3 つ（api_core.Entries。設計の 3 の「値を返す入口」と 8）。どれも CLI の --ask・--note・--settle を、
    この dispatch.py を別の処理として打って通す（止める条件が CLI とずれない。--board の糸の中で print を拾い合わない。部署を立てる途中で
    落ちても --board を巻き込まない）。期限は足さない（D5。CLI の --ask を手で打つのと同じに、終わるまで待つ）。会話の id（chat.SESSION_ENV）は渡さない: --board を会話の中から立てても、API から来たタスクの
    依頼元はトークンの名前で、その会話ではない。
    mcp が真（MCP の stdio。設計の 5）なら逆に、環境をそのまま渡し、Claude Code の会話の中で動くなら --from-name を付けない: 依頼元は CLI の --ask を
    打ったときと同じに、打った会話から決める。会話の外（Codex など）で動くなら --from-name に受け口の名前（local）を付け、依頼元を外の依頼元の
    「mcp:local」にする（設計 docs/specs/2026-12-16-outside-requester-design.md の 3）。"""
    env = _child_env(env, mcp)
    from ports import chat
    in_chat = mcp and bool(chat.session_of(env))

    def boss(req: AskRequest | NoteRequest | SettleRequest) -> list[str]:
        return [] if in_chat else [f"--from-name={req['boss']}"]

    def call(args: Iterable[str]) -> EntryOut:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "result.json")
            p = run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch.py"), *args, "--result", out], cwd=cwd, env=env,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
            value: EntryOut
            try:
                value = json.loads(pathlib.Path(out).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                value = {}
        return {**value, "rc": p.returncode, "said": (p.stdout + p.stderr).strip()}

    def ask(req: AskRequest, check: bool) -> EntryOut:
        head = "+++\ntitle = " + json.dumps(req["title"], ensure_ascii=False) + "\n+++\n"
        # 値は「--名前=値」の 1 つの要素で渡す（- で始まる本文や名前を、argparse がオプションと読まない）
        args = [f"--ask={req['to']}", "--text=" + head + (req.get("text") or ""), *boss(req), f"--via={req['via']}", f"--id={req['id']}"]
        args += [f"--{k}={v}" for k, v in (("under", req.get("under")), ("area", req.get("area")), ("assignee", req.get("assignee"))) if v]
        args += ["--single"] if req.get("single") else []
        return call(args + (["--dry-run"] if check else []))

    def note(req: NoteRequest) -> EntryOut:
        return call([f"--note={req['task']}", f"--text={req['text']}", *boss(req), f"--via={req['via']}", f"--id={req['id']}"])

    def settle(req: SettleRequest) -> EntryOut:
        said = ["--answer", f"--text={req['answer']}"] if req.get("answer") else [f"--text={req['why']}"] if req.get("why") else []
        return call(["--settle", req["question"], *boss(req), f"--via={req['via']}", *said])

    import api_core
    return api_core.Entries(ask, note, settle)


def commands(a: argparse.Namespace, ports: Ports) -> object:
    """--claim・--heartbeat・--release・--token と、それらとだけ一緒に使う引数の確かめ。"""
    asked: tuple[tuple[ClaimOp, AskId | None], ...] = (("acquire", a.claim), ("renew", a.heartbeat), ("release", a.release))
    claims = [(op, v) for op, v in asked if v is not None]
    if len(claims) > 1:
        return routing.refused("--claim・--heartbeat・--release は 1 つずつ打つ")
    if (a.claimant is not None or a.ttl is not None or a.fence is not None) and not claims:
        return routing.refused("--claimant・--ttl・--fence は --claim・--heartbeat・--release と一緒にだけ使う")
    if claims:
        return _claim(a, ports, *claims[0])
    if a.scope is not None and a.token is None:
        return routing.refused("--scope は --token new と一緒にだけ使う")
    return _token(a) if a.token is not None else routing.NEXT


def mcp(a: argparse.Namespace, ports: Ports) -> object:
    """--mcp。"""
    if not a.mcp:
        return routing.NEXT
    import mcp_stdio
    where = mcp_stdio.place(ports.env, os.getcwd())
    import api_core
    return mcp_stdio.serve(ports, where, lambda inbox_for: api_core.Core(api_entries(where, env=ports.env, mcp=True), inbox_for,
                                                                         env=ports.env, spawn=mcp_stdio.spawn))


def _claim(a: argparse.Namespace, ports: Ports, op: ClaimOp, tid: AskId) -> int:
    """--claim・--heartbeat・--release（設計の 3 の「タスクを取る（claim）」）。取り手は local/<--claimant>。"""
    if not a.claimant:
        print("止めた: --claimant <名前> が要る（既定は置かない。書き忘れた 2 本が同じ名前で取り合いに勝たないため）")
        return 2
    common = ports.git.common_dir(os.getcwd())
    if not common:
        print("止めた: 打った場所が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    import api_core
    import boardview
    from nodes import deliver
    core = api_core.Core(None, boardview.inbox_for([deliver.inbox_of(common)], ports.git.common_dir), env=ports.env)
    code, got = core.claim(op, tid, api_core.Taker(api_core.LOCAL, a.claimant, via=None), a.ttl, a.fence)
    lease = got.get("lease")
    if code == 200:
        from kit import timex
        print(f"{tid}: " + (f"取り手 {lease['claimant']}・fence {lease['fence']}・期限 "
                            f"{timex.local(lease['lease_expires_at'], '%Y-%m-%d %H:%M:%S')}" if lease else "誰も取っていない"))
        return 0
    print(f"止めた: {tid}（{code} {got.get('reason')}）" + (f" {got.get('said')}" if got.get("said") else "")
          + (f" 今の取り手 {lease['claimant']}・fence {lease['fence']}" if lease else "")
          + (f" 状態 {got['state']}" if got.get("state") else ""))
    return 2 if code in (400, 404) else 1


def _token(a: argparse.Namespace) -> int:
    """--token new <名前> --scope <範囲> / --token revoke <名前>（設計の 3 の「認証」）。"""
    import api_tokens
    path = api_tokens.tokens_path()
    verb, rest = a.token[0], a.token[1:]
    if verb not in ("new", "revoke") or len(rest) != 1:
        print("止めた: --token new <名前> --scope <範囲> か --token revoke <名前> の形で打つ")
        return 2
    if verb == "revoke":
        if not api_tokens.revoke_token(path, rest[0]):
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
        value = api_tokens.new_token(path, rest[0], a.scope)
    except (ValueError, OSError) as e:
        print(f"止めた: {e}")
        return 2
    print(f"作った: トークン {rest[0]}（範囲 {a.scope}。{path} には SHA-256 の値だけを置いた）")
    print(f"値（この 1 度だけ出す。Authorization: Bearer <値> で送る）: {value}")
    return 0
