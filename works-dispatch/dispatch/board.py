"""持ち主の TODO のダッシュボード（--board）の起動と止める手順。入口の dispatch.py から呼ぶ。決めた事と採らなかった案は docs/board.md。

--board: ローカルの機械の中だけで待ち受ける小さな HTTP サーバー（127.0.0.1）でページを出す。打った場所の会社の受信箱から --todo と
同じくログをたどる（todo.inboxes_from）。ログの更新を 1 秒ごとに見て、変われば作り直し、開いているページへ Server-Sent Events で
流す（ページは開き直さずに描き直す）。/text?id=<タスク番号> は、その番号のログの行の file に書かれたタスクの本文と結果報告だけを読んで返す
（files_of）。外へは何も送らない。同じポートで動いていれば URL を出して終わる。--detach は裏で起動して終わる。
--restart は動いている --board（ps でコマンドを確かめた物だけ）を止めてから起動し直す。

分けた先: 射影と読み手 boardview・ログの写し boardsnap・HTTP の受け手と /api/v1/ boardhttp・--settle boardsettle。
"""

from __future__ import annotations

import http.server
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time
import typing
import urllib.error
import urllib.request

import api_tokens
import boardhttp
import boardsnap
import boardview
import installed
import notify
import routing
from nodes import deliver

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from boardtypes import BoardApi, BoardHealth
    from collections.abc import Callable
    import api_core
    from wiring import Ports
    ApiFactory = Callable[[Callable[[AskId], tuple[InboxDir, InboxDir] | None]], api_core.Core]

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = pathlib.Path(HERE, "templates", "board.html")
PARTS = PAGE.with_suffix("")   # ページの JavaScript の部品（templates/board/*.js）
PART_SLOT = re.compile(r"^/\*__PART__ ([\w-]+\.js)\*/\n", re.M)
LOG = "~/.cache/works-dispatch/board.log"
KEY_SLOT = b'<meta name="works-dispatch-key" content="">'   # ページの中の、持ち主の問いに答える鍵を埋める所


def running(port: int) -> BoardHealth | None:
    """そのポートで動いているダッシュボードの /health の中身。ほかの物が居れば {}、何も居なければ None。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # http_proxy が有っても 127.0.0.1 へ直に聞く
        with opener.open(f"http://127.0.0.1:{port}/health") as r:
            got = json.loads(r.read().decode("utf-8"))
            return typing.cast("BoardHealth", got) if isinstance(got, dict) and got.get("app") == boardhttp.APP else {}   # --board の _health の形
    except urllib.error.HTTPError:
        return {}
    except (OSError, ValueError):
        return None


def _stop(info: BoardHealth, port: int) -> bool:
    """--restart: 動いている --board を止める。ps で読んだコマンドが dispatch.py の --board の物だけ止める（ほかの処理を止めない）。"""
    pid = info.get("pid")
    try:
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        cmd = ""
    if "dispatch.py" not in cmd or "--board" not in cmd:
        print(f"止めた: ポート {port} の pid {pid} のコマンドが --board に見えない（{cmd.strip() or '読めない'}）。手で確かめて止める")
        return False
    assert pid is not None   # --board の /health は pid を返す
    os.kill(int(pid), signal.SIGTERM)
    for _ in range(50):
        if running(port) is None:
            return True
        time.sleep(0.1)
    print(f"止めた: pid {pid} がポート {port} を放さない")
    return False


def _spawn(cwd: str, port: int) -> bool:
    log = os.path.expanduser(LOG)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "dispatch.py"), "--board", "--port", str(port)]
    with open(log, "a", encoding="utf-8") as out:
        subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    for _ in range(100):
        if running(port):
            return True
        time.sleep(0.1)
    print(f"止めた: 裏で起動したが 10 秒で答えない（記録は {log}）")
    return False


def _check_running(a: argparse.Namespace, port: int, url: str) -> int | None:
    """もう動いている物・ポートを使う物を確かめる。そこで終わるなら終了の値を、前へ進むなら None を返す（--restart なら止める）。"""
    info = running(port)
    if info and a.restart:
        if not _stop(info, port):
            return 1
        info = None
    if info:
        mine = installed.plugin_version()
        print(f"もう動いている: {url}（pid {info.get('pid')}・版 {info.get('version')}・場所 {info.get('cwd')}）"
              + (f"。この版は {mine} なので、--restart を付けて打てば入れ替える" if info.get("version") != mine else ""))
        return 0
    if info == {}:
        print(f"止めた: ポート {port} はほかの物が使っている（--port で替える）")
        return 2
    return None


def _detach(cwd: str, port: int, url: str) -> int:
    """--detach。裏で起動して終了の値を返す。"""
    if not _spawn(cwd, port):
        return 1
    print(f"裏で起動した: {url}（VS Code の Remote-SSH なら「ポート」のパネルで {port} を開く。入れ替えは --restart、止めるには "
          f"{url}health の pid を確かめて kill）")
    return 0


def _build_snapshot(ports: Ports, common: str) -> boardsnap.Snapshot:
    """ログの写し（Snapshot）を作って 1 回組む。通知（設計の 4）が使えれば付ける。"""
    snap = boardsnap.Snapshot([deliver.inbox_of(common)], ports.git.common_dir)
    notifier, note = notify.from_env(ports.env)   # 通知（設計の 4）。設定が無ければ出さない
    if note:
        print(note, flush=True)
    snap.notifier = notifier if notifier.enabled else None
    snap.build()
    return snap


def _api_wiring(snap: boardsnap.Snapshot, ports: Ports, api: ApiFactory | None) -> tuple[BoardApi | None, str]:
    """/api/v1/ の受け口の組（core・tokens・fails）と、ページに埋める使い捨ての鍵（api_tokens.page_token）の値の組。
    api が無ければ (None, "")（鍵が無いので、ページは答える口を出さない）。"""
    if api is None:
        return None, ""
    key, entry = api_tokens.page_token()
    wired: BoardApi = {"core": api(boardview.inbox_for(snap.starts, snap.common_dir)),
                       "tokens": api_tokens.Tokens(api_tokens.tokens_path(ports.env), extra=[entry]), "fails": boardhttp.Fails()}
    return wired, key


def page_template() -> str:
    """ページの字。JavaScript の部品の差し込み口（PART_SLOT の行）を、部品のファイルの中身に替えて 1 枚にする。"""
    return PART_SLOT.sub(lambda m: (PARTS / m.group(1)).read_text(encoding="utf-8"), PAGE.read_text(encoding="utf-8"))


def page_with_key(page: bytes, key: str) -> bytes:
    """ページの字（bytes）の KEY_SLOT に鍵を埋める。鍵は token_urlsafe の字（英数と - と _）だけなので、属性の中で逃がす字は無い。
    ページは Host がローカルの名前の要求にだけ出し（boardhttp._local）、ほかのサイトのページからは同一オリジンポリシーで読めない。"""
    return page.replace(KEY_SLOT, KEY_SLOT[:-2] + key.encode("ascii") + b'">', 1)


def _serve_foreground(snap: boardsnap.Snapshot, ports: Ports, api: ApiFactory | None, port: int, url: str) -> None:
    """前景で HTTP を出す。止める合図（Ctrl+C・SIGTERM）が来るまで返らない。"""
    page = page_template().encode("utf-8")
    wired, key = _api_wiring(snap, ports, api)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), boardhttp.handler(snap, page_with_key(page, key), wired))
    server.daemon_threads = True
    stop = threading.Event()
    threading.Thread(target=snap.watch, args=(stop,), daemon=True).start()

    def on_term(*_: object) -> None:
        stop.set()
        threading.Thread(target=server.shutdown).start()

    signal.signal(signal.SIGTERM, on_term)
    print(f"ダッシュボードを出している: {url}（127.0.0.1 だけで待ち受ける。Ctrl+C で止める）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # noqa: S110
        pass   # Ctrl+C は止める合図
    finally:
        stop.set()
        server.server_close()


def serve(a: argparse.Namespace, ports: Ports, cwd: str, api: ApiFactory | None = None) -> int:
    """--board。終了の値を返す（前景で動く間は返らない）。api は inbox_for を受けて受け口の層（api_core.Core）を返す関数で、
    渡せば /api/v1/ を出す（流れの入口を知るのは呼び手の dispatch.py。設計の 8）。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、ログをたどる元の受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    port = a.port or routing.BOARD_PORT
    url = f"http://localhost:{port}/"
    done = _check_running(a, port, url)
    if done is not None:
        return done
    if a.detach:
        return _detach(cwd, port, url)
    _serve_foreground(_build_snapshot(ports, common), ports, api, port, url)
    return 0
