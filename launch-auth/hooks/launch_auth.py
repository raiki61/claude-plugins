"""会話の Bash が打つ、ツールが宣言した起動スクリプトを、Claude の認証を足した子として起動させる。

  run-python.sh launch_auth.py hook                     PreToolUse のフック。Bash の入力の中の `<プログラム> <起動スクリプト>` のうち、
                                                        宣言の在る物を、下の launch を通す形に書き換えて返す（updatedInput）。
                                                        ほかのコマンドには何も返さない
  run-python.sh launch_auth.py launch <控え> <起動スクリプト> <引数…>
                                                        フックが出した控えに書いたプログラムで起動スクリプトを、認証を足した環境で
                                                        起動し、その終わりの値で終わる

なぜ要るか: Claude Code は会話の Bash の子に CLAUDE_CODE_OAUTH_TOKEN を渡さないので、Claude を呼ぶツール（arsenal の起動スクリプトなど）を
スキルから打つと、認証が無くて止まる。フックが打つ前の 1 行を書き換えるので、ツールの側のスキルの手順はそのまま使え、こちらに写さない。
認証は vendor/claude_auth.py（正本はリポジトリの libs/claude-auth/claude_auth.py）の auth_env で足す。足した段の名前は標準エラーに出し、
トークンの値はどこにも出さない（書き換えた後のコマンドの字にも入らない）。

このプラグインは個々のツールを知らない。どの 1 行に認証を足すかは、ツールの側が自分の plugin.json の metadata の launchers に書く
（DECLARE。プログラムの名前と、ルートから見た起動スクリプトの path）。ツールが起動スクリプトを動かしても、同じ commit で自分の
plugin.json を直せば、こちらは直さない。鍵は読む側の名前を含まない launchers にする（package.json の bin と同じく、提供する側が
自分の事実を中立の名前で書く。読む側の名前を鍵にすると、読む側の名前替えで古くなる）。
渡す相手を置き場で絞らない。入れたプラグイン・clone・部署の作業場のどれでも、宣言の在る起動スクリプトには足す（持ち主 2026-12-10
「普通に渡せばいいだけでしょって」。前の入口の works-dispatch の arsenal.py と同じ広さ）。
書き換えなかった起動スクリプト（頭に無い・プログラムが無い）は、その訳を会話に足す（additionalContext）。宣言の無いコマンドには何も言わない。

控え（ticket）: launch は、フックが CLAUDE_PLUGIN_DATA の下に書いた 1 回きりの控えに書いたプログラムと起動スクリプトだけを起動する。
控えが無いと、launch がどのプログラムにも認証を付けて起動する口になる。プログラムの絶対パスもフックが（会話のコマンドが替えられない、
Claude Code の PATH で）引いて控えに書く。控えが防ぐのは取り違えまで。同じ利用者のコードが控えの形のファイルを自分で書けば通る
（同じ利用者の間に壁は無い）。
"""

import contextlib
import json
import os
import pathlib
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import time

from vendor import claude_auth

NAME = "launch-auth"
DECLARE = "launchers"   # ツールの plugin.json の metadata の、起動スクリプトの宣言のキー（値は {"program", "script"} の並び）
MANIFEST = (".claude-plugin", "plugin.json")
TICKETS = "tickets"   # CLAUDE_PLUGIN_DATA の下の、控えの置き場
TICKET_DAYS = 1   # これより古い控えは消す（権限の確かめで断られ、使われずに残った物）
HERE = pathlib.Path(__file__).resolve().parent

# `<プログラム> <パス>` の 1 組。前の字が名前の続きなら当てない（mybun など）。重なる組も全部見るため、先読みの中で取る。
# パスは "…"・'…'・空白やシェルの区切りを含まない字の並びのどれか。当たった所がコマンドの頭か（引用符の中でないか）は、下の _heads で別に見る
PAIR = re.compile(r"""(?<![\w./\\+=-])(?=([\w.+-]+)(\s+)(?:"([^"]+)"|'([^']+)'|([^\s;&|()<>"'`]+)))""")
# コマンドの頭からプログラムまでに置いてよい物: 空白と、頭の代入（FOO=1 bun …。値に空白・区切り・引用符を含まない物）
ASSIGNS = re.compile(r"""\s*(?:[A-Za-z_]\w*=[^\s;&|()<>"'`]*\s+)*""")
SEPARATORS = ";&|(\n`"   # 引用符の外でこの字の後ろから次のコマンドが始まる


def _declared(program, script):
    """script（起動スクリプトの絶対パス）から上へたどって最初に在る plugin.json が、(program, script) を宣言していればそのルート。
    宣言が無い・読めなければ None。"""
    path = pathlib.Path(script)
    for root in path.parents:
        manifest = root.joinpath(*MANIFEST)
        if not os.path.isfile(manifest):   # 読めない置き場も「無い」と見る（Path.is_file は権限の誤りを投げる）
            continue
        try:
            with open(manifest, encoding="utf-8") as f:
                entries = ((json.load(f).get("metadata") or {}).get(DECLARE)) or []
        except (OSError, ValueError, AttributeError):
            return None
        rel = path.relative_to(root).as_posix()
        for e in entries if isinstance(entries, list) else ():
            if isinstance(e, dict) and e.get("program") == program and e.get("script") == rel:
                return root
        return None
    return None


def _heads(command):
    """(コマンドの頭の位置の並び, 引用符の中の位置の集まり)。シェルの引用符（'…'・"…"・\\ の 1 字）だけを追い、引用符の外の
    区切り（SEPARATORS）の後ろを次のコマンドの頭と見る。'…' の中（echo '… bun …' や bash -c '…'）は打たれる 1 行でないので書き換えない。"""
    heads, quoted, q, i = [0], set(), None, 0
    while i < len(command):
        c = command[i]
        if q:
            quoted.add(i)
            if q == '"' and c == "\\":
                i += 1
                quoted.add(i)
            elif c == q:
                q = None
        elif c == "\\":
            i += 1
        elif c in "'\"":
            q = c
            quoted.add(i)
        elif c in SEPARATORS:
            heads.append(i + 1)
        i += 1
    return heads, quoted


def _at_head(command, start, heads, quoted):
    if start in quoted:
        return False
    head = max(h for h in heads if h <= start)
    return ASSIGNS.fullmatch(command[head:start]) is not None


def _native(raw, nt=None):
    """Windows の Git Bash の形（/c/Users/…）を Python の読める形（c:/Users/…）に直す。ほかの OS ではそのまま。"""
    nt = os.name == "nt" if nt is None else nt
    m = re.match(r"/([A-Za-z])(/.*)?$", raw) if nt else None
    return "%s:%s" % (m.group(1), m.group(2) or "/") if m else raw


def _absolute(raw, cwd):
    """`<プログラム>` の後ろの字の、実の絶対パス（.. と symlink を解く。宣言と信頼は解いた後の置き場で見る）。
    パスにならない字（NUL など）なら None。"""
    path = pathlib.Path(_native(os.path.expanduser(raw)))
    path = path if path.is_absolute() else pathlib.Path(cwd or ".") / path
    return None if "\0" in str(path) else os.path.realpath(str(path))


def _sweep(tickets):
    cutoff = time.time() - TICKET_DAYS * 86400
    for old in tickets.glob("*.json"):
        with contextlib.suppress(OSError):   # 同じ時に別の会話のフックが消した物は飛ばす
            if old.stat().st_mtime < cutoff:
                old.unlink()


def _issue(env, program, script):
    """1 回きりの控えを書き、そのパスを返す。CLAUDE_PLUGIN_DATA が無い・書けなければ None。"""
    data = env.get("CLAUDE_PLUGIN_DATA")
    if not data:
        return None
    tickets = pathlib.Path(data) / TICKETS
    try:
        tickets.mkdir(parents=True, exist_ok=True)
        _sweep(tickets)
        path = tickets / (secrets.token_hex(16) + ".json")
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"program": program, "script": script}, f)
    except OSError:
        return None
    return str(path)


NOT_HEAD = "コマンドの頭でない（引用符の中か、プログラムの前に代入でない字が在る）。頭に書き直せば足す"
NO_PROGRAM = "プログラムが Claude Code の PATH に無い"
NO_TICKET = "控えを書けなかった（CLAUDE_PLUGIN_DATA が無いか書けない）"


def _launchers(command, cwd):
    """command の中の、宣言の在る `<プログラム> <起動スクリプト>` の組の並び。各組は
    (書き出しの位置, 終わりの位置, プログラムの後ろの空白, プログラム, 起動スクリプトの実の絶対パス)。"""
    found = []
    for m in PAIR.finditer(command):
        program, gap = m.group(1), m.group(2)
        script = _absolute(next(g for g in m.groups()[2:] if g), cwd)
        if script is None or not os.path.isfile(script):
            continue
        if _declared(program, script):
            stop = m.end(m.lastindex) + (1 if m.lastindex in (3, 4) else 0)   # 引用符で囲んだパスは閉じの字まで
            found.append((m.start(1), stop, gap, program, script))
    return found


def rewrite(command, cwd, env):
    """(書き換えたコマンドか None, 書き換えなかった (起動スクリプト, 訳) の並び)。"""
    heads, quoted = _heads(command)
    skipped, swaps, end = [], [], -1
    for start, stop, gap, program, script in _launchers(command, cwd):
        found = shutil.which(program, path=env.get("PATH"))
        why = (NOT_HEAD if start < end or not _at_head(command, start, heads, quoted)
               else NO_PROGRAM if not found else None)
        ticket = None if why else _issue(env, os.path.abspath(found), script)
        if why or not ticket:
            skipped.append((script, why or NO_TICKET))
            continue
        runner = [str(HERE / "run-python.sh"), str(HERE / "launch_auth.py"), "launch", ticket, script]
        swaps.append((start, stop, "bash" + gap + " ".join(shlex.quote(a) for a in runner)))
        end = stop
    out = command
    for start, stop, text in reversed(swaps):
        out = out[:start] + text + out[stop:]
    return (out if swaps else None), skipped


def hook(stdin, env):
    """PreToolUse の入力（JSON）から、返す JSON（書き換えも知らせも無ければ None）。"""
    try:
        data = json.loads(stdin)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return None
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    new, skipped = rewrite(command, data.get("cwd"), env)
    spec = {"hookEventName": "PreToolUse"}
    if new is not None:
        # permissionDecision は付けない: 書き換えた後のコマンドも、使う人の権限の決まりのとおりに通す
        spec["updatedInput"] = dict(tool_input, command=new)
    if skipped:
        spec["additionalContext"] = NAME + ": 次の起動スクリプトには認証を足していない: " + "、".join(
            "%s（%s）" % pair for pair in skipped)
    return {"hookSpecificOutput": spec} if len(spec) > 1 else None


def _redeem(ticket):
    """控えを読んで消し、(プログラム, 起動スクリプト) を返す。自分の物の普通のファイルで、控えの置き場に在る物でなければ None。"""
    try:
        st = os.lstat(ticket)
        mine = not hasattr(os, "getuid") or st.st_uid == os.getuid()
        if not stat.S_ISREG(st.st_mode) or not mine or pathlib.Path(ticket).parent.name != TICKETS:
            return None
        with open(ticket, encoding="utf-8") as f:
            got = json.load(f)
        os.unlink(ticket)
    except (OSError, ValueError):
        return None
    if not isinstance(got, dict) or not isinstance(got.get("program"), str) or not isinstance(got.get("script"), str):
        return None
    return got["program"], got["script"]


def launch(argv, env):
    """控えに書いたプログラムで起動スクリプトを、認証を足した環境で起動し、終わりの値を返す。"""
    if len(argv) < 2:
        sys.stderr.write(NAME + ": 控えと起動スクリプトのパスが無い（使い方は launch_auth.py の頭）\n")
        return 2
    got = _redeem(argv[0])
    if got is None or got[1] != argv[1]:
        sys.stderr.write(NAME + ": 控えが無いか、使い終わったか、起動スクリプトが控えと違うので、起動しない。"
                         "launch はフックが書き換えた 1 行からだけ打てる\n")
        return 2
    program, script = got
    child, note = claude_auth.auth_env(env)
    sys.stderr.write("%s: 認証の段 %s\n" % (NAME, note))
    if not claude_auth.added(note):
        sys.stderr.write(NAME + ": 認証を足せなかった。足し方は https://github.com/raiki61/claude-plugins/tree/main/libs/claude-auth\n")
    return subprocess.run([program, script] + list(argv[2:]), env=child).returncode


def main(argv, stdin=sys.stdin, env=None):
    env = dict(os.environ) if env is None else env
    if argv[:1] == ["hook"]:
        out = hook(stdin.read(), env)
        if out is not None:
            print(json.dumps(out, ensure_ascii=False))
        return 0
    if argv[:1] == ["launch"]:
        return launch(argv[1:], env)
    sys.stderr.write(NAME + ": 使い方は launch_auth.py の頭（hook か launch）\n")
    return 2


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
