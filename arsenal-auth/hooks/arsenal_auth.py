"""arsenal（Archon の上で AI のワークフローを動かすリポジトリ https://github.com/raiki61/arsenal ）の起動スクリプトを、会話から打ったときに
認証を足した子として起動させる。arsenal は認証を足さない（呼ぶ側の担当。arsenal の docs/specs/launch.md の 5 章）ので、その呼ぶ側をここが持つ。

  run-python.sh arsenal_auth.py hook                  PreToolUse のフック。Bash の入力の中の `bun <arsenal>/engine/launch/arsenal.ts` を、
                                                      下の launch を通す形に書き換えて返す（updatedInput）。ほかのコマンドには何も返さない
  run-python.sh arsenal_auth.py launch <起動スクリプト> <引数…>
                                                      認証を足した環境で bun <起動スクリプト> <引数…> を起動し、その終わりの値で終わる

なぜ要るか: Claude Code は会話の Bash の子に CLAUDE_CODE_OAUTH_TOKEN を渡さないので、arsenal のスキル（arsenal:run-workflow・
arsenal:design-review など）が打つ起動スクリプトは、直に打つと「Credential preflight failed」で止まる。フックが打つ前の 1 行を書き換えるので、
arsenal のスキルの手順（正本は arsenal の skills/run-workflow/SKILL.md）はそのまま使え、こちらに写さない。
認証は vendor/claude_auth.py（正本はリポジトリの libs/claude-auth/claude_auth.py）の auth_env で足す。足した段の名前は標準エラーに出し、
トークンの値はどこにも出さない（書き換えた後のコマンドの字にも入らない）。

書き換えるのは、入れた arsenal のプラグイン（入れた物の控え installed_plugins.json の arsenal@<マーケット>。前の版の置き場も含む）か、
環境変数 ARSENAL_ROOT の clone の起動スクリプトだけ。ほかの所の同じ名前のファイルには認証を渡さない（会話の AI が書いた台本に
トークンを渡す道にしない）。当たらない起動スクリプトは書き換えず、その訳を会話に足す（additionalContext）。
"""

import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

from vendor import claude_auth

ROOT_ENV = "ARSENAL_ROOT"   # arsenal の clone の置き場（任意。clone から使う人だけが書く）
PLUGIN = "arsenal"   # arsenal のプラグインの名前（入れた物の控えの <名前>@<マーケット> の左）
LAUNCH = ("engine", "launch", "arsenal.ts")   # arsenal の置き場から見た起動スクリプト
RECORD = "installed_plugins.json"   # <設定のフォルダ>/plugins の、入れた物の控え
HERE = pathlib.Path(__file__).resolve().parent

# `bun <パス>` の 1 つ。パスは "…"・'…'・空白やシェルの区切りを含まない字の並びのどれか。前の字が名前の続き（mybun など）なら当てない。
# 当たった所がコマンドの頭か（引用符の中でないか）は、下の _heads で別に見る
BUN = re.compile(r"""(?<![\w./\\-])bun(\s+)(?:"([^"]+)"|'([^']+)'|([^\s;&|()<>"'`]+))""")
# コマンドの頭から bun までに置いてよい物: 空白と、頭の代入（FOO=1 bun …。値に空白・区切り・引用符を含まない物）
ASSIGNS = re.compile(r"""\s*(?:[A-Za-z_]\w*=[^\s;&|()<>"'`]*\s+)*""")
SEPARATORS = ";&|(\n`"   # 引用符の外でこの字の後ろから次のコマンドが始まる


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _plugins_dirs(env, plugin_root):
    """入れた物の控えの在る <設定のフォルダ>/plugins の候補。このプラグインの置き場（<plugins>/cache/<マーケット>/<名前>/<版>）から
    引いた物と、環境変数 CLAUDE_CONFIG_DIR（無ければ ~/.claude）から引いた物。"""
    found = []
    p = pathlib.Path(plugin_root)
    if len(p.parents) > 3 and p.parents[2].name == "cache":
        found.append(p.parents[3])
    found.append(pathlib.Path(claude_auth.config_dir(env)) / "plugins")
    return found


def _installed(plugins_dir):
    """控えの中の arsenal のプラグインの (マーケット, installPath) の並び。控えが無い・読めなければ空。"""
    try:
        with open(plugins_dir / RECORD, encoding="utf-8") as f:
            entries = (json.load(f).get("plugins") or {})
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for key, got in entries.items() if isinstance(entries, dict) else ():
        name, _, market = key.partition("@")
        if name != PLUGIN:
            continue
        for e in got if isinstance(got, list) else [got]:
            if isinstance(e, dict) and e.get("installPath"):
                out.append((market, e["installPath"]))
    return out


def trusted(launcher, env, plugin_root):
    """launcher（起動スクリプトの絶対パス）が、認証を渡してよい arsenal の物か。"""
    if not os.path.isfile(launcher):
        return False
    root = pathlib.Path(launcher).parents[len(LAUNCH) - 1]
    named = os.path.expanduser(env.get(ROOT_ENV) or "")   # settings.json の env は ~ を広げない
    if named and _same(root, named):
        return True
    for plugins in _plugins_dirs(env, plugin_root):
        for market, path in _installed(plugins):
            # 今の版の置き場と、同じマーケットの arsenal の置き場の下の版のフォルダ全部（上げる前に読んだスキルは前の版のパスを書く。
            # Claude Code は前の版を 14 日残す）。どちらも起動スクリプトが在る物だけ（上の isfile）
            if _same(root, path) or _same(root.parent, plugins / "cache" / market / PLUGIN):
                return True
    return False


def _heads(command):
    """(コマンドの頭の位置の並び, 引用符の中の位置の集まり)。シェルの引用符（'…'・"…"・\\ の 1 字）だけを追い、引用符の外の
    区切り（SEPARATORS）の後ろを次のコマンドの頭と見る。'…' の中の bun（echo '… bun …' や bash -c '…'）は打たれる 1 行でないので書き換えない。"""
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


def _launcher(raw, cwd):
    """`bun` の後ろの字が arsenal の起動スクリプトの形なら、その絶対パス。違えば None。"""
    path = pathlib.Path(_native(os.path.expanduser(raw)))
    if tuple(path.parts[-len(LAUNCH):]) != LAUNCH:
        return None
    return str(path if path.is_absolute() else pathlib.Path(cwd or ".") / path)


UNTRUSTED = "入れた arsenal のプラグインでも環境変数 %s の clone でもない" % ROOT_ENV
NOT_HEAD = "コマンドの頭でない（引用符の中か、bun の前に代入でない字が在る）"


def rewrite(command, cwd, env, plugin_root=None):
    """(書き換えたコマンドか None, 書き換えなかった (起動スクリプト, 訳) の並び)。"""
    plugin_root = HERE.parent if plugin_root is None else plugin_root
    heads, quoted = _heads(command)
    skipped, changed = [], False

    def swap(m):
        nonlocal changed
        raw = next(g for g in m.groups()[1:] if g)
        launcher = _launcher(raw, cwd)
        if launcher is None:
            return m.group(0)
        why = (NOT_HEAD if not _at_head(command, m.start(), heads, quoted)
               else None if trusted(launcher, env, plugin_root) else UNTRUSTED)
        if why:
            skipped.append((launcher, why))
            return m.group(0)
        changed = True
        runner = [str(HERE / "run-python.sh"), str(HERE / "arsenal_auth.py"), "launch", launcher]
        return "bash" + m.group(1) + " ".join(shlex.quote(a) for a in runner)

    out = BUN.sub(swap, command)
    return (out if changed else None), skipped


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
        spec["additionalContext"] = "arsenal-auth: 次の起動スクリプトには認証を足していない: " + "、".join(
            "%s（%s）" % pair for pair in skipped)
    return {"hookSpecificOutput": spec} if len(spec) > 1 else None


def launch(argv, env):
    """認証を足した環境で bun <起動スクリプト> <引数…> を起動し、終わりの値を返す。"""
    if not argv:
        sys.stderr.write("arsenal-auth: 起動スクリプトのパスが無い（使い方は arsenal_auth.py の頭）\n")
        return 2
    bun = shutil.which("bun", path=env.get("PATH"))
    if not bun:
        sys.stderr.write("arsenal-auth: bun が PATH に無い。arsenal の README の入れ方を見て入れる\n")
        return 127
    child, note = claude_auth.auth_env(env)
    sys.stderr.write("arsenal-auth: 認証の段 %s\n" % note)
    if not claude_auth.added(note):
        sys.stderr.write("arsenal-auth: 認証を足せなかった。足し方は https://github.com/raiki61/claude-plugins/tree/main/libs/claude-auth\n")
    return subprocess.run([bun] + list(argv), env=child).returncode


def main(argv, stdin=sys.stdin, env=None):
    env = dict(os.environ) if env is None else env
    if argv[:1] == ["hook"]:
        out = hook(stdin.read(), env)
        if out is not None:
            print(json.dumps(out, ensure_ascii=False))
        return 0
    if argv[:1] == ["launch"]:
        return launch(argv[1:], env)
    sys.stderr.write("arsenal-auth: 使い方は arsenal_auth.py の頭（hook か launch）\n")
    return 2


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
