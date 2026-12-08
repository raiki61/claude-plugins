"""描いたページ（/catchup・/reflect・/milestone-map）を VS Code で開く部品と、/catchup setup が整える VS Code の側の準備
（code の CLI・生きた窓・拡張 Simple HTML Viewer・フォーカスを取らずに開く拡張・Remote の Machine の設定）。
開くのは、フォーカスを取らずに開く拡張に頼む形だけ（受け渡しは vscode_opener）。code の CLI で開くと端末からフォーカスを取るので、
CLI は setup が拡張を入れるときにだけ使う。

catchup_html.py から分けた（分け方は attention/docs/code-layout.md）。見本のページを描く所は
catchup_html の setup に残した（ページの書き方に頼るため）。/catchup の呼び手と試験は catchup_html の同じ名前で読み、
reflect.py と milestone-map.py はここを直に読む。
"""

import datetime as dt
import glob
import json
import os
import pathlib
import shutil
import subprocess
import time

import atomic  # 同じ lib/ にある。書きかけを残さない書き方
import vscode_opener  # 同じ lib/ にある。フォーカスを取らずに開く拡張との受け渡し

OPEN_ENV = "ATTENTION_CATCHUP_OPEN"  # 0 なら描いた後に開かない（works-dispatch が起動する会話）。ほかは、フォーカスを取らない拡張で開く
# 外部コマンドを無制限に待たない（lib/reflect_github.py の GIT_TIMEOUT_SEC と同じ秒）。code --status は生きた窓なら数秒、
# 死んだ socket ならすぐ失敗する
CODE_TIMEOUT_SEC = 20
EXTENSION_ID = "austin-spagnolo.simple-html-viewer"
VIEW_TYPE = "simpleHtmlViewer.preview"
ASSOC_GLOB = "**/.cache/attention/**/*.html"  # /catchup と /reflect のページ
AUTO_REFRESH = ("simpleHtmlViewer.autoRefresh", "onFileChange")
ASSOC_KEY = "workbench.editorAssociations"


# ---- VS Code で開く -------------------------------------------------------------


def _vscode_server(home=None):
    return pathlib.Path(home or pathlib.Path.home()) / ".vscode-server"


def run_code(args, env):
    """code を呼んで終了コードを返す。起動できない・時間内に返らないなら None。"""
    try:
        r = subprocess.run(args, env=env, capture_output=True, encoding="utf-8", errors="replace",  # noqa: S603 — code は which か固定の置き場で解決
                           timeout=CODE_TIMEOUT_SEC, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode


def code_cli(home=None, which=shutil.which):
    """VS Code の CLI。PATH の code、なければ Remote の server が置いた remote-cli の code のうち新しいもの。"""
    exe = which("code")
    if exe:
        return exe
    server = _vscode_server(home)
    found = glob.glob(str(server / "cli" / "servers" / "*" / "server" / "bin" / "remote-cli" / "code"))
    found += glob.glob(str(server / "bin" / "*" / "bin" / "remote-cli" / "code"))
    return max(found, key=_mtime) if found else None


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def ipc_sockets(env):
    """VS Code のウィンドウが CLI に開く socket（vscode-ipc-*.sock）を新しい順に。TMPDIR（なければ /tmp）と
    XDG_RUNTIME_DIR を探し、環境の VSCODE_IPC_HOOK_CLI も候補に入れる（古いことがあるので生死は別に見る）。"""
    dirs = [env.get("TMPDIR") or "/tmp", env.get("XDG_RUNTIME_DIR") or ""]
    found = set()
    for d in dirs:
        if d:
            found.update(glob.glob(os.path.join(d, "vscode-ipc-*.sock")))
    hook = env.get("VSCODE_IPC_HOOK_CLI")
    if hook and os.path.exists(hook):
        found.add(hook)
    return sorted(found, key=_mtime, reverse=True)


def live_sockets(cli, socks, env, run=run_code):
    """`code --status` が 0 で返る socket だけ。herdr などの中の会話は、起動した時の古い VSCODE_IPC_HOOK_CLI を
    継いでいる。持ち主が見ていた窓は 2 つの生きた socket の古い方で答えた（2026-10-15 実測）ので、全部を試す。"""
    return [s for s in socks if run([cli, "--status"], {**env, "VSCODE_IPC_HOOK_CLI": s}) == 0]


def open_in_vscode(path, env=None, home=None):
    """フォーカスを取らずに開く拡張（vscode_opener）に、動いている窓のすべてで path を開かせる。OPEN_ENV=0 なら開かない。
    戻り値は人に見せる 1 行（開けなくても例外にしない。開けなければ、path をクリックして開くよう添える）。"""
    return open_page(path, env, home)[1]


def open_page(path, env=None, home=None):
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
    opened = sum(1 for a in acks if a.get("ok"))
    if opened:
        return opened, f"VS Code のウィンドウ {opened} 個で、フォーカスを取らずに開いた{_assoc_note(home)}"
    if acks:
        return 0, f"開けなかった（拡張の答え: {acks[0].get('error') or '訳なし'}。上の path をクリックして開く）"
    return 0, (f"開いていない（拡張が {waited} 個の窓で動いているはずが、{vscode_opener.ACK_WAIT_SEC} 秒のうちに応えなかった。"
               "上の path をクリックして開く）")


def _assoc_note(home=None):
    """Remote の Machine の設定にページの紐付けがなければ、そう添える 1 句。code は紐付けがないと HTML をソースのまま開き、
    開いたことは成功に見える（2026-11-30 に持ち主の窓で起きた。Machine の設定は注記付きで setup が書かずにいた）。
    ローカルの User の設定に紐付けが有れば効くので、断定せずに添える。Remote でないマシン・読めない設定には何も添えない。"""
    if not _vscode_server(home).is_dir():
        return ""
    obj, _, _ = read_settings(settings_path(home))
    if obj is None or not any(ASSOC_KEY in g for g in settings_gaps(obj)):
        return ""
    return "（このマシンの VS Code の設定に、ページをプレビューで開く紐付けがない。ソースのまま出たら /catchup setup）"


# ---- 準備（/catchup setup） ------------------------------------------------------


def settings_path(home=None):
    return _vscode_server(home) / "data" / "Machine" / "settings.json"


def _strip_jsonc(text):
    """// と /* */ の注記と、閉じ括弧の前の余分な , を落とす（文字列の中は触らない）。戻り値は (JSON, 注記が有ったか)。"""
    out, i, n, comments = [], 0, len(text), False
    while i < n:
        c = text[i]
        if c == '"':
            j = _string_end(text, i)
            out.append(text[i:j])
            i = j
        elif text.startswith("//", i):
            comments = True
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            comments = True
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return _drop_trailing_commas("".join(out)), comments


def _string_end(text, i):
    """text[i] の '"' で始まる文字列の、閉じの次の位置（閉じがなければ末尾）。"""
    j = i + 1
    while j < len(text) and text[j] != '"':
        j += 2 if text[j] == "\\" else 1
    return j + 1


def _drop_trailing_commas(text):
    """閉じ括弧の前の余分な , を、文字列の外でだけ落とす（文字列の中の ",]" を壊さない）。注記を落とした後に呼ぶ。"""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = _string_end(text, i)
            out.append(text[i:j])
            i = j
            continue
        if c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def settings_gaps(obj):
    """足りない設定を人の言葉で並べる（空なら揃っている）。"""
    gaps = []
    assoc = obj.get(ASSOC_KEY)
    if not isinstance(assoc, dict) or assoc.get(ASSOC_GLOB) != VIEW_TYPE:
        gaps.append(f'{ASSOC_KEY} の "{ASSOC_GLOB}": "{VIEW_TYPE}"')
    if obj.get(AUTO_REFRESH[0]) != AUTO_REFRESH[1]:
        gaps.append(f'"{AUTO_REFRESH[0]}": "{AUTO_REFRESH[1]}"')
    return gaps


def read_settings(path):
    """(設定の dict か None, 注記が有ったか, 読めない理由)。file がなければ空の dict。"""
    path = pathlib.Path(path)
    if not path.exists():
        return {}, False, ""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        return None, False, f"読めない（{e}）"
    text, comments = _strip_jsonc(raw)
    try:
        obj = json.loads(text) if text.strip() else {}
    except ValueError as e:
        return None, comments, f"JSON として読めない（{e}）"
    if not isinstance(obj, dict):
        return None, comments, "中身が {…} でない"
    return obj, comments, ""


def _jsonc_tokens(text):
    """注記と空白の外の文字を (位置, 文字) で順に返す。文字列は頭の '"' の位置と、引用符ごとの全体で 1 つ。"""
    toks, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = _string_end(text, i)
            toks.append((i, text[i:j]))
            i = j
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in " \t\r\n":
            i += 1
        else:
            toks.append((i, c))
            i += 1
    return toks


def _close_of(toks, k):
    """toks[k] が開きの括弧のとき、対の閉じの添字（なければ None）。"""
    depth = 0
    for m in range(k, len(toks)):
        t = toks[m][1]
        if t in ("{", "["):
            depth += 1
        elif t in ("}", "]"):
            depth -= 1
            if depth == 0:
                return m
    return None


def _member_value(toks, start, close, key):
    """toks[start] の '{' の直下で key の値が始まる添字（なければ None）。同じ key が 2 つ有れば、json.loads と同じく後の方。"""
    depth, m, found = 0, start + 1, None
    while m < close:
        t = toks[m][1]
        if depth == 0 and t.startswith('"') and m + 1 < close and toks[m + 1][1] == ":":
            try:
                if json.loads(t) == key:
                    found = m + 2
            except ValueError:  # noqa: S110
                pass  # 閉じのない文字列。key でないので次へ
        if t in ("{", "["):
            depth += 1
        elif t in ("}", "]"):
            depth -= 1
        m += 1
    return found


def _line_indent(text, pos):
    """pos のある行の頭の空白。"""
    s = text.rfind("\n", 0, pos) + 1
    e = s
    while e < len(text) and text[e] in " \t":
        e += 1
    return text[s:e]


def _jsonc_add(text, key, value, inside=None):
    """注記を残したまま、JSONC の {…}（inside を渡せば、その key の値の {…}）の末尾に "key": value を足した文字を返す。
    形が読めなければ None。"""
    toks = _jsonc_tokens(text)
    if not toks or toks[0][1] != "{":
        return None
    k = 0
    if inside is not None:
        close = _close_of(toks, 0)
        k = _member_value(toks, 0, close, inside) if close is not None else None
        if k is None or toks[k][1] != "{":
            return None
    close = _close_of(toks, k)
    if close is None:
        return None
    pos = toks[close][0]
    first = toks[k + 1][0] if close > k + 1 else None
    if first is not None and not text[text.rfind("\n", 0, first) + 1:first].strip():
        indent = _line_indent(text, first)  # 中の key が行の頭にあれば、その字下げにそろえる
    else:
        indent = _line_indent(text, toks[k][0]) + "    "
    nl = "\r\n" if "\r\n" in text else "\n"  # 元の改行にそろえる
    member = indent + json.dumps(key, ensure_ascii=False) + ": " + json.dumps(value, ensure_ascii=False)
    last = toks[close - 1]
    end = last[0] + len(last[1])
    comma = "" if last[1] in ("{", ",") else ","  # 中が空か、もう , で終わっていれば足さない
    line_start = text.rfind("\n", 0, pos) + 1
    if not text[line_start:pos].strip():  # 閉じが行の頭にある: その行の前に 1 行足す
        return text[:end] + comma + text[end:line_start] + member + nl + text[line_start:]
    return text[:end] + comma + text[end:pos] + nl + member + nl + _line_indent(text, toks[k][0]) + text[pos:]


def _add_keeping_comments(raw, obj):
    """注記の有る設定の文字に、足りない 2 つを文字で差し込む。戻り値は (新しい文字, 手で直す訳)。値の違う key は書き換えない。"""
    assoc = obj.get(ASSOC_KEY)
    if ASSOC_KEY in obj and not isinstance(assoc, dict):  # null も入る（足すと key が 2 つになる）
        return None, f"{ASSOC_KEY} が {{…}} の形でない"
    if isinstance(assoc, dict) and ASSOC_GLOB in assoc and assoc[ASSOC_GLOB] != VIEW_TYPE:
        return None, f'{ASSOC_KEY} の "{ASSOC_GLOB}" に別の値が有る'
    if AUTO_REFRESH[0] in obj and obj[AUTO_REFRESH[0]] != AUTO_REFRESH[1]:
        return None, f'"{AUTO_REFRESH[0]}" に別の値が有る'
    text = raw
    if assoc is None:
        text = _jsonc_add(text, ASSOC_KEY, {ASSOC_GLOB: VIEW_TYPE})
    elif ASSOC_GLOB not in assoc:
        text = _jsonc_add(text, ASSOC_GLOB, VIEW_TYPE, inside=ASSOC_KEY)
    if text is not None and AUTO_REFRESH[0] not in obj:
        text = _jsonc_add(text, *AUTO_REFRESH)
    if text is None:
        return None, "差し込む位置が読めない"
    # 差し込んだ後を読み直して確かめる（読めないか揃わなければ書かない）
    stripped, _ = _strip_jsonc(text)
    try:
        new = json.loads(stripped)
    except ValueError:
        return None, "差し込んだ後が JSON として読めない"
    kept = dict(new.get(ASSOC_KEY) or {}) if isinstance(new, dict) else {}
    kept.pop(ASSOC_GLOB, None)
    if (not isinstance(new, dict) or settings_gaps(new) or kept != {k: v for k, v in (assoc or {}).items() if k != ASSOC_GLOB}
            or any(new.get(k) != v for k, v in obj.items() if k != ASSOC_KEY)):
        return None, "差し込んだ後の中身が合わない"
    return text, ""


def merge_settings(path, now=None):
    """2 つの設定を足す。他の key は消さない。書く前に同じ階層へ控えを置く。戻り値は人に見せる行の並び。
    注記（// や /* */）の有る file は、書き直すと注記が消えるので、注記を残したまま文字で差し込む（dotfiles の chezmoi が
    頭に注記の 1 行を付けて作る。2026-11-30 に、ここで止まって紐付けが入らず、ページがソースのまま開いていた）。"""
    path = pathlib.Path(path)
    obj, comments, why = read_settings(path)
    if obj is None:
        return [f"設定 {path} は{why}ので触らない。手で足す: " + "、".join(settings_gaps({}))], False
    gaps = settings_gaps(obj)
    if not gaps:
        return [f"設定は揃っている（{path}）"], True
    if isinstance(obj.get(ASSOC_KEY), list):
        return [f"設定 {path} の {ASSOC_KEY} が古い形（並び）なので触らない。手で足す: " + "、".join(gaps)], False
    if comments:
        text, why = _add_keeping_comments(path.read_bytes().decode("utf-8"), obj)  # CRLF を残すため改行を変えずに読む
        if text is None:
            return [f"設定 {path} は注記が有り、{why}ので書かない。手で足す: " + "、".join(gaps)], False
    else:
        assoc = obj.get(ASSOC_KEY) if isinstance(obj.get(ASSOC_KEY), dict) else {}
        assoc[ASSOC_GLOB] = VIEW_TYPE
        obj[ASSOC_KEY] = assoc
        obj[AUTO_REFRESH[0]] = AUTO_REFRESH[1]
        text = json.dumps(obj, ensure_ascii=False, indent=4) + "\n"
    lines = []
    if path.exists():
        stamp = (now or dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        shutil.copy2(path, backup)
        lines.append(f"設定の控えを {backup} に置いた")
    atomic.write_text(path, text)
    lines.append(f"設定 {path} に足した: " + "、".join(gaps) + ("（注記は残した）" if comments else ""))
    return lines, True


def extension_dirs(home=None):
    return sorted(glob.glob(str(_vscode_server(home) / "extensions" / f"{EXTENSION_ID}-*")))


# ---- /catchup setup の VS Code の側（見本のページを描く所は catchup_html の setup） ----------------------------
# 段は did（した・確かめたこと）と missing（まだ足りないもの）に人に見せる行を足す。並びは setup の報告の並び。


def check_windows(home, env, run, which, did, missing):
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


def no_server(home, cli, missing):
    """Remote-SSH で繋いだことのないマシンなら真。ローカルの VS Code は拡張と設定を別の置き場から読むので、ここに書いても効かない。
    置き場を作らずに訳を足す（code がないときの訳は check_windows が足している）。"""
    server = _vscode_server(home)
    if server.is_dir():
        return False
    if cli:
        missing.append(f"このマシンに VS Code の Remote-SSH の置き場（{server}）がない。/catchup setup は Remote-SSH"
                       "で繋いだ先のマシンの準備だけをする（ローカルの VS Code は拡張と設定を別の置き場から読み、ここに書いても"
                       "効かない）。Remote-SSH で繋いだウィンドウの端末から打ち直す")
    return True


def ensure_extension(check, home, env, run, cli, live, did, missing):
    """拡張 Simple HTML Viewer が入っているかを見て、check でなく窓が生きていれば入れる。"""
    ext = extension_dirs(home)
    if ext:
        did.append(f"拡張 Simple HTML Viewer は入っている（{os.path.basename(ext[-1])}）")
    elif check or not live:
        missing.append(f"拡張 Simple HTML Viewer が入っていない（code --install-extension {EXTENSION_ID}）")
    else:
        rc = run([cli, "--install-extension", EXTENSION_ID], {**env, "VSCODE_IPC_HOOK_CLI": live[0]})
        if rc == 0:
            did.append(f"拡張 Simple HTML Viewer を入れた（{EXTENSION_ID}）")
        else:
            missing.append(f"拡張 Simple HTML Viewer を入れられなかった（code --install-extension {EXTENSION_ID} が失敗）")


OPENER = "フォーカスを取らずに開く拡張"
RELOAD = "VS Code の窓でコマンドパレットの Developer: Reload Window を打ち、/catchup setup をもう一度"


def ensure_opener(check, home, env, run, cli, live, did, missing):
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
    if check or not live:
        missing.append(f"{OPENER}（{ext_id}）が{state}（/catchup setup で入れる）")
        return False
    vsix = vscode_opener.build_vsix(vscode_opener.root(home) / f"{vscode_opener.manifest()['name']}.vsix")
    rc = run([cli, "--install-extension", str(vsix), "--force"], {**env, "VSCODE_IPC_HOOK_CLI": live[0]})
    if rc != 0:
        missing.append(f"{OPENER}を入れられなかった（code --install-extension {vsix} --force が失敗）")
        return False
    did.append(f"{OPENER}を入れた（{ext_id}。{vsix} から）")
    return True


def wait_for_opener(home, tries=20, sleep=time.sleep):
    """入れたばかりの拡張が動き出すのを、0.5 秒ごとに tries 回まで待つ。動いている窓が在れば真。"""
    for _ in range(tries):
        if vscode_opener.receivers(home):
            return True
        sleep(0.5)
    return bool(vscode_opener.receivers(home))


def ensure_settings(check, home, now, did, missing):
    """Machine の設定にページの紐付けと自動の描き直しが在るかを見て、check でなければ足す。"""
    spath = settings_path(home)
    if check:
        obj, _, why = read_settings(spath)
        gaps = settings_gaps(obj) if obj is not None else [f"設定 {spath} が{why}"]
        if gaps:
            missing.append(f"設定 {spath} に足りない: " + "、".join(gaps))
        else:
            did.append(f"設定は揃っている（{spath}）")
    else:
        lines, ok = merge_settings(spath, now)
        (did if ok else missing).extend(lines)
