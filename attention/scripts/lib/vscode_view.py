"""描いたページ（/catchup）を VS Code で開く部品と、/catchup setup が整える VS Code の側の準備
（code の CLI・生きた窓・拡張 Simple HTML Viewer・フォーカスを取らずに開く拡張・Remote の Machine の設定）。
開くのは、フォーカスを取らずに開く拡張に頼む形だけ（受け渡しは vscode_opener）。code の CLI で開くと端末からフォーカスを取るので、
CLI は setup が拡張を入れるときにだけ使う。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。見本のページを描く所は
catchup_html の setup に残した（ページの書き方に頼るため）。/catchup の呼び手と試験は catchup_html の同じ名前で読む。
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import pathlib
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Dict, List, NamedTuple, Optional, Union

from kit import atomic, extcmd, jsonc  # 書きかけを残さない書き方・外のコマンドを上限の秒つきで走らせる下回り・注記の有る JSON
import vscode_opener  # 同じ lib/ にある。フォーカスを取らずに開く拡張との受け渡し

OPEN_ENV = "ATTENTION_CATCHUP_OPEN"  # 0 なら描いた後に開かない（works-dispatch が起動する会話）。ほかは、フォーカスを取らない拡張で開く
# 外部コマンドを無制限に待たない。code --status は生きた窓なら数秒、
# 死んだ socket ならすぐ失敗する
CODE_TIMEOUT_SEC = 20
EXTENSION_ID = "austin-spagnolo.simple-html-viewer"
VIEW_TYPE = "simpleHtmlViewer.preview"
ASSOC_GLOB = "**/.cache/attention/**/*.html"  # /catchup のページ
AUTO_REFRESH = ("simpleHtmlViewer.autoRefresh", "onFileChange")
ASSOC_KEY = "workbench.editorAssociations"

Settings = Dict[str, object]  # VS Code の設定（持ち主が書く任意の JSON の object）
Run = Callable[[List[str], Dict[str, str]], Optional[int]]  # (コマンド, 環境に足す変数) → 終了コード
Which = Callable[[str], Optional[str]]  # コマンドの名前 → パス
Sleep = Callable[[float], object]


# ---- VS Code で開く -------------------------------------------------------------


def run_code(args: Sequence[str], env: Mapping[str, str]) -> int | None:
    """code を呼んで終了コードを返す。起動できない・時間内に返らないなら None。env は環境に足す変数（extcmd.run と同じ）。"""
    return extcmd.run(args, env=env, timeout=CODE_TIMEOUT_SEC).code


def code_cli(home: str | os.PathLike[str] | None = None, which: Which = shutil.which) -> str | None:
    """VS Code の CLI。PATH の code、なければ Remote の server が置いた remote-cli の code のうち新しいもの。"""
    exe = which("code")
    if exe:
        return exe
    server = vscode_opener.vscode_server(home)
    found = glob.glob(str(server / "cli" / "servers" / "*" / "server" / "bin" / "remote-cli" / "code"))
    found += glob.glob(str(server / "bin" / "*" / "bin" / "remote-cli" / "code"))
    return max(found, key=_mtime) if found else None


def _mtime(p: str) -> float:
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def ipc_sockets(env: Mapping[str, str]) -> list[str]:
    """VS Code のウィンドウが CLI に開く socket（vscode-ipc-*.sock）を新しい順に。TMPDIR（なければ /tmp）と
    XDG_RUNTIME_DIR を探し、環境の VSCODE_IPC_HOOK_CLI も候補に入れる（古いことがあるので生死は別に見る）。"""
    dirs = [env.get("TMPDIR") or "/tmp", env.get("XDG_RUNTIME_DIR") or ""]
    found: set[str] = set()
    for d in dirs:
        if d:
            found.update(glob.glob(os.path.join(d, "vscode-ipc-*.sock")))
    hook = env.get("VSCODE_IPC_HOOK_CLI")
    if hook and os.path.exists(hook):
        found.add(hook)
    return sorted(found, key=_mtime, reverse=True)


def live_sockets(cli: str, socks: Sequence[str], env: Mapping[str, str], run: Run = run_code) -> list[str]:
    """`code --status` が 0 で返る socket だけ。herdr などの中の会話は、起動した時の古い VSCODE_IPC_HOOK_CLI を
    継いでいる。持ち主が見ていた窓は 2 つの生きた socket の古い方で答えた（2026-10-15 実測）ので、全部を試す。"""
    return [s for s in socks if run([cli, "--status"], {**env, "VSCODE_IPC_HOOK_CLI": s}) == 0]


def open_in_vscode(path: str | os.PathLike[str], env: Mapping[str, str] | None = None,
                   home: str | os.PathLike[str] | None = None) -> str:
    """フォーカスを取らずに開く拡張（vscode_opener）に、動いている窓のすべてで path を開かせる。OPEN_ENV=0 なら開かない。
    戻り値は人に見せる 1 行（開けなくても例外にしない。開けなければ、path をクリックして開くよう添える）。"""
    return open_page(path, env, home)[1]


def open_page(path: str | os.PathLike[str], env: Mapping[str, str] | None = None,
              home: str | os.PathLike[str] | None = None) -> tuple[int, str]:
    """open_in_vscode の中身。戻り値は (開けた窓の数, 人に見せる 1 行)。"""
    env = dict(os.environ if env is None else env)
    if env.get(OPEN_ENV) == "0":
        return 0, f"開いていない（{OPEN_ENV}=0）"
    try:
        got = vscode_opener.request_open(path, VIEW_TYPE, home)
    except Exception as e:  # noqa: BLE001 — 開けないことで catchup を落とさない
        return 0, f"開けなかった（{type(e).__name__}: {e}。上の path をクリックして開く）"
    if got is None:
        why = ("フォーカスを取らずに開く拡張は入っているが、動いている窓が無い（VS Code を繋ぐか、入れた後なら窓を読み直す）"
               if vscode_opener.installed_dirs(home)
               else "フォーカスを取らずに開く拡張が入っていない。/catchup setup で入れる")
        return 0, f"開いていない（{why}。上の path をクリックして開く）{_assoc_note(home)}"
    waited, acks = got
    opened = sum(1 for a in acks if a.ok)
    if opened:
        return opened, f"VS Code のウィンドウ {opened} 個で、フォーカスを取らずに開いた{_assoc_note(home)}"
    if acks:
        return 0, f"開けなかった（拡張の答え: {acks[0].error or '訳なし'}。上の path をクリックして開く）"
    return 0, (f"開いていない（拡張が {waited} 個の窓で動いているはずが、{vscode_opener.ACK_WAIT_SEC} 秒のうちに応えなかった。"
               "上の path をクリックして開く）")


def _assoc_note(home: str | os.PathLike[str] | None = None) -> str:
    """Remote の Machine の設定にページの紐付けがなければ、そう添える 1 句。code は紐付けがないと HTML をソースのまま開き、
    開いたことは成功に見える（2026-11-30 に持ち主の窓で起きた。Machine の設定は注記付きで setup が書かずにいた）。
    ローカルの User の設定に紐付けが有れば効くので、断定せずに添える。Remote でないマシン・読めない設定には何も添えない。"""
    if not vscode_opener.vscode_server(home).is_dir():
        return ""
    got = read_settings(settings_path(home))
    if isinstance(got, Unusable) or not any(ASSOC_KEY in g for g in settings_gaps(got.obj)):
        return ""
    return "（このマシンの VS Code の設定に、ページをプレビューで開く紐付けがない。ソースのまま出たら /catchup setup）"


# ---- 準備（/catchup setup） ------------------------------------------------------


def settings_path(home: str | os.PathLike[str] | None = None) -> pathlib.Path:
    return vscode_opener.vscode_server(home) / "data" / "Machine" / "settings.json"


def settings_gaps(obj: Mapping[str, object]) -> list[str]:
    """足りない設定を人の言葉で並べる（空なら揃っている）。"""
    gaps: list[str] = []
    assoc = obj.get(ASSOC_KEY)
    if not isinstance(assoc, dict) or assoc.get(ASSOC_GLOB) != VIEW_TYPE:
        gaps.append(f'{ASSOC_KEY} の "{ASSOC_GLOB}": "{VIEW_TYPE}"')
    if obj.get(AUTO_REFRESH[0]) != AUTO_REFRESH[1]:
        gaps.append(f'"{AUTO_REFRESH[0]}": "{AUTO_REFRESH[1]}"')
    return gaps


class ReadSettings(NamedTuple):
    """読めた設定。"""

    obj: Settings
    comments: bool  # 注記が有ったか


class Unusable(NamedTuple):
    """設定を読めない・注記を残して書けない訳。"""

    why: str


def read_settings(path: str | os.PathLike[str]) -> Union[ReadSettings, Unusable]:
    """設定を読む。file がなければ空の設定。"""
    path = pathlib.Path(path)
    if not path.exists():
        return ReadSettings({}, False)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        return Unusable(f"読めない（{e}）")
    text, comments = jsonc.strip_comments(raw)
    try:
        obj: Any = json.loads(text) if text.strip() else {}
    except ValueError as e:
        return Unusable(f"JSON として読めない（{e}）")
    if not isinstance(obj, dict):
        return Unusable("中身が {…} でない")
    return ReadSettings(obj, comments)


def _conflicting_value(obj: Settings) -> str:
    """足す 2 つの key に、別の値や形が既に有る訳（なければ ""）。値の違う key は書き換えない。"""
    assoc = obj.get(ASSOC_KEY)
    if ASSOC_KEY in obj and not isinstance(assoc, dict):  # null も入る（足すと key が 2 つになる）
        return f"{ASSOC_KEY} が {{…}} の形でない"
    if isinstance(assoc, dict) and assoc.get(ASSOC_GLOB, VIEW_TYPE) != VIEW_TYPE:
        return f'{ASSOC_KEY} の "{ASSOC_GLOB}" に別の値が有る'
    if obj.get(AUTO_REFRESH[0], AUTO_REFRESH[1]) != AUTO_REFRESH[1]:
        return f'"{AUTO_REFRESH[0]}" に別の値が有る'
    return ""


def _insert_missing(raw: str, obj: Settings) -> str | None:
    """設定の文字に、足りない key だけを差し込む。差し込む位置が読めなければ None。"""
    text: str | None = raw
    assoc = obj.get(ASSOC_KEY)
    if ASSOC_KEY not in obj:
        text = jsonc.add_member(raw, ASSOC_KEY, {ASSOC_GLOB: VIEW_TYPE})
    elif isinstance(assoc, dict) and ASSOC_GLOB not in assoc:
        text = jsonc.add_member(raw, ASSOC_GLOB, VIEW_TYPE, inside=ASSOC_KEY)
    if text is not None and AUTO_REFRESH[0] not in obj:
        text = jsonc.add_member(text, *AUTO_REFRESH)
    return text


def _only_added(new: object, old: Settings) -> bool:
    """new が、old に 2 つの設定を足しただけの中身か。"""
    if not isinstance(new, dict) or settings_gaps(new):
        return False

    def others(assoc: object) -> dict[object, object]:
        return {k: v for k, v in assoc.items() if k != ASSOC_GLOB} if isinstance(assoc, dict) else {}
    return others(new[ASSOC_KEY]) == others(old.get(ASSOC_KEY)) \
        and all(new.get(k) == v for k, v in old.items() if k != ASSOC_KEY)


def _add_keeping_comments(raw: str, obj: Settings) -> Union[str, Unusable]:
    """注記の有る設定の文字に、足りない 2 つを文字で差し込む。戻り値は新しい文字か、手で直す訳。"""
    conflict = _conflicting_value(obj)
    if conflict:
        return Unusable(conflict)
    text = _insert_missing(raw, obj)
    if text is None:
        return Unusable("差し込む位置が読めない")
    # 差し込んだ後を読み直して確かめる（読めないか揃わなければ書かない）
    try:
        new: Any = json.loads(jsonc.strip_comments(text)[0])
    except ValueError:
        return Unusable("差し込んだ後が JSON として読めない")
    if not _only_added(new, obj):
        return Unusable("差し込んだ後の中身が合わない")
    return text


def _filled(obj: Settings) -> str:
    """注記の無い設定に 2 つを足して、書き直す文字。"""
    old = obj.get(ASSOC_KEY)
    assoc = old if isinstance(old, dict) else {}
    filled = {**obj, ASSOC_KEY: {**assoc, ASSOC_GLOB: VIEW_TYPE}, AUTO_REFRESH[0]: AUTO_REFRESH[1]}
    return json.dumps(filled, ensure_ascii=False, indent=4) + "\n"


def _back_up(path: pathlib.Path, now: dt.datetime | None) -> list[str]:
    """同じ階層に、時刻を付けた控えを置く。戻り値は人に見せる行の並び（file がなければ空）。"""
    if not path.exists():
        return []
    stamp = (now or dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, backup)
    return [f"設定の控えを {backup} に置いた"]


def merge_settings(path: str | os.PathLike[str], now: dt.datetime | None = None) -> tuple[list[str], bool]:
    """2 つの設定を足す。他の key は消さない。書く前に同じ階層へ控えを置く。戻り値は (人に見せる行の並び, 揃ったか)。
    注記（// や /* */）の有る file は、書き直すと注記が消えるので、注記を残したまま文字で差し込む（dotfiles の chezmoi が
    頭に注記の 1 行を付けて作る。2026-11-30 に、ここで止まって紐付けが入らず、ページがソースのまま開いていた）。"""
    path = pathlib.Path(path)
    got = read_settings(path)
    if isinstance(got, Unusable):
        return [f"設定 {path} は{got.why}ので触らない。手で足す: " + "、".join(settings_gaps({}))], False
    obj, comments = got
    gaps = settings_gaps(obj)
    if not gaps:
        return [f"設定は揃っている（{path}）"], True
    if isinstance(obj.get(ASSOC_KEY), list):
        return [f"設定 {path} の {ASSOC_KEY} が古い形（並び）なので触らない。手で足す: " + "、".join(gaps)], False
    # 注記の有る file は、CRLF を残すため改行を変えずに読む
    text = _add_keeping_comments(path.read_bytes().decode("utf-8"), obj) if comments else _filled(obj)
    if isinstance(text, Unusable):
        return [f"設定 {path} は注記が有り、{text.why}ので書かない。手で足す: " + "、".join(gaps)], False
    lines = _back_up(path, now)
    atomic.write_text(path, text)
    return [*lines, f"設定 {path} に足した: " + "、".join(gaps) + ("（注記は残した）" if comments else "")], True


def extension_dirs(home: str | os.PathLike[str] | None = None) -> list[str]:
    return sorted(glob.glob(str(vscode_opener.vscode_server(home) / "extensions" / f"{EXTENSION_ID}-*")))


# ---- /catchup setup の VS Code の側（見本のページを描く所は catchup_html の setup） ----------------------------
# 段は did（した・確かめたこと）と missing（まだ足りないもの）に人に見せる行を足す。並びは setup の報告の並び。


def check_windows(home: str | os.PathLike[str] | None, env: Mapping[str, str], run: Run, which: Which, did: list[str],
                  missing: list[str]) -> tuple[str | None, list[str]]:
    """code の CLI と生きている窓を探す。戻り値は (CLI, 生きている窓の socket)。"""
    cli = code_cli(home, which)
    live = live_sockets(cli, ipc_sockets(env), env, run) if cli else []
    if not cli:
        missing.append("VS Code の CLI（code）が見つからない。VS Code の Remote-SSH で一度このマシンに繋ぐ")
    elif not live:
        missing.append("生きている VS Code のウィンドウがない（VS Code が繋がっていない）。繋いでから /catchup setup をもう一度")
    else:
        did.append(f"VS Code のウィンドウ {len(live)} 個が繋がっている（{live[0]} ほか）")
    return cli, live


def no_server(home: str | os.PathLike[str] | None, cli: str | None, missing: list[str]) -> bool:
    """Remote-SSH で繋いだことのないマシンなら真。ローカルの VS Code は拡張と設定を別の置き場から読むので、ここに書いても効かない。
    置き場を作らずに訳を足す（code がないときの訳は check_windows が足している）。"""
    server = vscode_opener.vscode_server(home)
    if server.is_dir():
        return False
    if cli:
        missing.append(f"このマシンに VS Code の Remote-SSH の置き場（{server}）がない。/catchup setup は Remote-SSH"
                       "で繋いだ先のマシンの準備だけをする（ローカルの VS Code は拡張と設定を別の置き場から読み、ここに書いても"
                       "効かない）。Remote-SSH で繋いだウィンドウの端末から打ち直す")
    return True


def ensure_extension(check: bool, home: str | os.PathLike[str] | None, env: Mapping[str, str], run: Run, cli: str | None,
                     live: list[str], did: list[str], missing: list[str]) -> None:
    """拡張 Simple HTML Viewer が入っているかを見て、check でなく窓が生きていれば入れる。"""
    ext = extension_dirs(home)
    if ext:
        did.append(f"拡張 Simple HTML Viewer は入っている（{os.path.basename(ext[-1])}）")
    elif check or not live or not cli:
        missing.append(f"拡張 Simple HTML Viewer が入っていない（code --install-extension {EXTENSION_ID}）")
    else:
        rc = run([cli, "--install-extension", EXTENSION_ID], {**env, "VSCODE_IPC_HOOK_CLI": live[0]})
        if rc == 0:
            did.append(f"拡張 Simple HTML Viewer を入れた（{EXTENSION_ID}）")
        else:
            missing.append(f"拡張 Simple HTML Viewer を入れられなかった（code --install-extension {EXTENSION_ID} が失敗）")


OPENER = "フォーカスを取らずに開く拡張"
RELOAD = "VS Code の窓でコマンドパレットの Developer: Reload Window を打ち、/catchup setup をもう一度"


def ensure_opener(check: bool, home: str | os.PathLike[str] | None, env: Mapping[str, str], run: Run, cli: str | None,
                  live: list[str], did: list[str], missing: list[str]) -> bool:
    """フォーカスを取らずに開く拡張（attention/vscode-opener/）が元と同じ中身で入っているかを見て、check でなく窓が生きていれば
    vsix を作って入れる（元が変わっていれば入れ直す）。戻り値は、この回に入れたか。"""
    ext_id = vscode_opener.extension_id()
    if vscode_opener.up_to_date(home):
        if live and not vscode_opener.receivers(home):
            missing.append(f"{OPENER}（{ext_id}）は入っているが動いていない。{RELOAD}")
        else:
            did.append(f"{OPENER}は入っている（{ext_id}）")
        return False
    state = "古い中身のまま" if vscode_opener.installed_dirs(home) else "入っていない"
    if check or not live or not cli:
        missing.append(f"{OPENER}（{ext_id}）が{state}（/catchup setup で入れる）")
        return False
    vsix = vscode_opener.build_vsix(vscode_opener.root(home) / f"{vscode_opener.manifest().name}.vsix")
    rc = run([cli, "--install-extension", str(vsix), "--force"], {**env, "VSCODE_IPC_HOOK_CLI": live[0]})
    if rc != 0:
        missing.append(f"{OPENER}を入れられなかった（code --install-extension {vsix} --force が失敗）")
        return False
    did.append(f"{OPENER}を入れた（{ext_id}。{vsix} から）")
    return True


def wait_for_opener(home: str | os.PathLike[str] | None, tries: int = 20, sleep: Sleep = time.sleep) -> bool:
    """入れたばかりの拡張が動き出すのを、0.5 秒ごとに tries 回まで待つ。動いている窓が在れば真。"""
    for _ in range(tries):
        if vscode_opener.receivers(home):
            return True
        sleep(0.5)
    return bool(vscode_opener.receivers(home))


def ensure_settings(check: bool, home: str | os.PathLike[str] | None, now: dt.datetime | None, did: list[str],
                    missing: list[str]) -> None:
    """Machine の設定にページの紐付けと自動の描き直しが在るかを見て、check でなければ足す。"""
    spath = settings_path(home)
    if check:
        got = read_settings(spath)
        gaps = [f"設定 {spath} が{got.why}"] if isinstance(got, Unusable) else settings_gaps(got.obj)
        if gaps:
            missing.append(f"設定 {spath} に足りない: " + "、".join(gaps))
        else:
            did.append(f"設定は揃っている（{spath}）")
    else:
        lines, ok = merge_settings(spath, now)
        (did if ok else missing).extend(lines)
