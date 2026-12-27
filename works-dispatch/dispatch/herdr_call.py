"""herdr を呼ぶ道（CLI の処理とソケットの API）と、答えと誤りの包みの読み方。herdr への口 herdr.py だけが使う。

CLI の答えは {"result": …}、誤りは {"error": {"code", "message"}} の JSON で、CLI に口の無いメソッドはソケットに 1 行の JSON で頼む。
どちらの道で頼んだか・包みをどう開けるかは、このファイルの外に出さない（外に出るのは result の中身と HerdrError だけ）。
"""

from __future__ import annotations

import json
import os
import socket
import typing

from kit import cmdrun

if typing.TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Mapping, Sequence
    from kit.cmdrun import Runner


class HerdrError(Exception):
    """herdr の呼び出しの失敗。detail は herdr の誤りの code（無ければ出力の字）で、呼ぶ側が字で比べる（agent_not_found など）。
    message は herdr が code に添えた文（git の断りの文など。無ければ None）で、画面とログの detail に出す字（str）にだけ入る。
    前は code だけを出し、作業場を作れなかった訳が「worktree_create_failed」だけで分からなかった（my_notes のタスク e77306）。"""

    def __init__(self, argv: Sequence[str], detail: str, message: str | None = None) -> None:
        super().__init__(f"{' '.join(argv[:3])}: {detail}" + (f"（{message}）" if message else ""))
        self.argv = argv
        self.detail = detail
        self.message = message


default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


class _Fault(typing.NamedTuple):
    """herdr の誤りの答えの中身。"""

    code: str | None
    message: str | None


def _error(text: str) -> _Fault:
    """herdr の誤りの答え（{"error": {"code": …, "message": …}}）から code と message。message は行を「 ／ 」でつないで 300 字まで
    （git の断りは「Preparing worktree …」の後の行に fatal: の訳が来るので、後ろを残す）。誤りの答えでなければ、どちらも None。"""
    try:
        obj = json.loads(text)
    except (TypeError, ValueError):
        return _Fault(None, None)
    err = obj.get("error") if isinstance(obj, dict) else None
    if not isinstance(err, dict):
        return _Fault(None, None)
    msg = err.get("message")
    msg = " ／ ".join(x.strip() for x in msg.splitlines() if x.strip())[-300:] if isinstance(msg, str) else ""
    return _Fault(err.get("code"), msg or None)


def failed(argv: Sequence[str], p: subprocess.CompletedProcess[str]) -> HerdrError:
    """0 以外で終わった herdr の呼び出し p の HerdrError。誤りの答えが無ければ、出力の字を detail にする。"""
    code, message = _error(p.stdout)
    if not code:
        code, message = _error(p.stderr)
    return HerdrError(argv, code or (p.stderr or p.stdout).strip()[:300], message)


def call(argv: Sequence[str], runner: Runner, quiet_ok: bool = False) -> typing.Any:
    """herdr を呼び、成功なら result を返す。失敗は (code, 文) を持つ HerdrError。
    quiet_ok は、成功しても何も出さない書く口（pane run・workspace close）のためのもの。"""
    p = runner(argv)
    if p.returncode != 0:
        raise failed(argv, p)
    if quiet_ok and not p.stdout.strip():
        return {}
    try:
        return json.loads(p.stdout).get("result", {})
    except (ValueError, AttributeError):
        raise HerdrError(argv, f"JSON でない出力: {p.stdout[:200]!r}")


def socket_path(env: Mapping[str, str] = os.environ, runner: Runner = default_runner) -> str:
    """herdr のソケットの場所。herdr のペインの中なら環境変数 HERDR_SOCKET_PATH（herdr が渡す）、無ければ herdr status server --json の
    socket（0.9.3 で見た形: {"status": …, "running": …, "socket": "<パス>"}。人向けの「socket:」の行は読まない）。"""
    if env.get("HERDR_SOCKET_PATH"):
        return env["HERDR_SOCKET_PATH"]
    argv = ["herdr", "status", "server", "--json"]
    p = runner(argv)
    try:
        sock = json.loads(p.stdout or "").get("socket")
    except (ValueError, AttributeError):
        sock = None
    if not isinstance(sock, str) or not sock:
        raise HerdrError(argv, f"ソケットの場所が分からない（答えの JSON に socket が無い: {(p.stdout or p.stderr or '').strip()[:200]}）")
    return sock


def request(method: str, params: Mapping[str, typing.Any], env: Mapping[str, str] = os.environ, runner: Runner = default_runner, connect: Callable[[str], socket.socket] | None = None) -> typing.Any:
    """CLI に口の無いメソッドを、herdr のソケットの API に 1 行の JSON で頼む（herdr 0.9.3 の CLI に作業場を並べ替えるコマンドが無い）。
    答えの result を返す。失敗は HerdrError。形は 2026-10-17 に herdr 0.9.3（protocol 22）の実物で見た（タスク {id, method, params} の
    1 行に、答え {id, result} か {id, error: {code, message}} の 1 行が返る）。"""
    argv = ["herdr", "api", method]
    if connect is None:
        connect = _unix_connect(argv)
    try:
        buf = _exchange(connect(socket_path(env, runner)), {"id": "works-dispatch", "method": method, "params": params})
    except OSError as e:
        raise HerdrError(argv, f"ソケットにつなげない（{e}）")
    return _result(argv, buf)


def _unix_connect(argv: Sequence[str]) -> Callable[[str], socket.socket]:
    """ソケットのパスを受けてつなぐ関数。この Python でつなげなければ HerdrError。"""
    if not hasattr(socket, "AF_UNIX"):
        raise HerdrError(argv, "この Python では herdr のソケットにつなげない（AF_UNIX が無い）")

    def connect(path: str) -> socket.socket:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(path)
        return s
    return connect


def _exchange(s: socket.socket, asked: Mapping[str, typing.Any]) -> bytes:
    """つないだソケット s に asked を 1 行で送り、答えの 1 行が揃うまで読んだバイトを返す。s は閉じる。"""
    try:
        s.sendall((json.dumps(asked) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf and (chunk := s.recv(65536)):
            buf += chunk
        return buf
    finally:
        s.close()


def _result(argv: Sequence[str], buf: bytes) -> typing.Any:
    """答えのバイト buf の 1 行目の result。JSON でないか error の答えなら HerdrError。"""
    try:
        got = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    except ValueError:
        raise HerdrError(argv, f"JSON でない答え: {buf[:200]!r}")
    if isinstance(got.get("error"), dict):
        raise HerdrError(argv, got["error"].get("code") or got["error"].get("message") or "失敗")
    return got.get("result", {})
