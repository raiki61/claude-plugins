"""会話の Bash が打つ、ツールが宣言した起動スクリプトを、Claude の認証を足した子として起動させる。

  run-python.sh launch_auth.py session                  SessionStart のフック。入れたプラグインが宣言したプログラム（bun など）と
                                                        同じ名前の中継（shim）を CLAUDE_PLUGIN_DATA の下の bin に置き、その bin を
                                                        PATH の頭に足す 1 行を CLAUDE_ENV_FILE に書く
  run-python.sh launch_auth.py run <プログラム> <ファイル> <引数…>
                                                        中継が、最初の引数がファイルのときに打つ。ファイルが宣言された起動スクリプトなら
                                                        認証を足した環境で、そうでなければそのままの環境で、本物のプログラムを起動する

なぜ要るか: Claude Code は会話の Bash の子に CLAUDE_CODE_OAUTH_TOKEN を渡さないので、Claude を呼ぶツール（arsenal の起動スクリプトなど）を
スキルから打つと、認証が無くて止まる。認証は vendor/claude_auth.py（正本はリポジトリの libs/claude-auth/claude_auth.py）の auth_env で足す。
足した段の名前は標準エラーに出し、トークンの値はどこにも出さない（ファイルにも、コマンドの字にも、CLAUDE_ENV_FILE にも書かない）。

なぜ中継か: 確かめるのを、シェルが変数・cd・相対のパスを解いた後の、実の引数と実の作業のフォルダでする。打つ前の 1 行の字を読んで
書き換える形（2026-12-13 まで。PreToolUse のフック）は、`bun "$A/…"` の変数や `cd X && bun 相対のパス` を解けず、認証を足さずに
素通りさせた（my_notes の部署と司令塔で Credential preflight failed）。中継は、mise・pyenv の shim と同じく、PATH で先に当たる同名の
ファイルが打たれた時点で本物へ渡す形。

このプラグインは個々のツールを知らない。どのファイルに認証を足すかは、ツールの側が自分の plugin.json の metadata の launchers に書く
（DECLARE。プログラムの名前と、ルートから見た起動スクリプトの path）。中継を置くプログラムの名前も、入れたプラグインの宣言から取る。
渡す相手を置き場で絞らない。入れたプラグイン・clone・部署の作業場のどれでも、宣言の在る起動スクリプトには足す（持ち主 2026-12-10
「普通に渡せばいいだけでしょって」）。
"""

import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

from vendor import claude_auth

NAME = "launch-auth"
DECLARE = "launchers"   # ツールの plugin.json の metadata の、起動スクリプトの宣言のキー（値は {"program", "script"} の並び）
MANIFEST = (".claude-plugin", "plugin.json")
INSTALLED = ("plugins", "installed_plugins.json")   # 設定のフォルダの下の、入れたプラグインの一覧（Claude Code が書く）
BIN = "bin"   # CLAUDE_PLUGIN_DATA の下の、中継の置き場
PROGRAM = re.compile(r"[\w.+-]+")   # 中継の名前にしてよい字（/ を含まない素の名前。宣言の program がこれでなければ中継を置かない）
HERE = pathlib.Path(__file__).resolve().parent

# 中継の中身。最初の引数がファイルでなければ（bun install・bun test など）Python を起動せず、中継の bin を PATH から抜いて本物を打つ。
# 子にも抜いた PATH を渡すので、起動したツールの中の同じプログラムは中継を通らない
SHIM = """#!/usr/bin/env bash
# launch-auth が置いた {program} の中継。会話の開始ごとに書き直す（手で直さない。訳は {source} の頭）
bin={bin}
path= rest=$PATH:
while [ -n "$rest" ]; do
  p=${{rest%%:*}} rest=${{rest#*:}}
  [ -z "$p" ] || [ "$p" = "$bin" ] || path=${{path:+$path:}}$p
done
export PATH=$path
if [ -f "${{1-}}" ]; then exec bash {runner} {source} run {program} "$@"; fi
exec {program} "$@"
"""


def _declared(program, script):
    """script（起動スクリプトの絶対パス）から上へたどって最初に在る plugin.json が、(program, script) を宣言していればそのルート。
    宣言が無い・読めなければ None。"""
    path = pathlib.Path(script)
    for root in path.parents:
        manifest = root.joinpath(*MANIFEST)
        if not os.path.isfile(manifest):   # 読めない置き場も「無い」と見る（Path.is_file は権限の誤りを投げる）
            continue
        rel = path.relative_to(root).as_posix()
        return root if any(e.get("program") == program and e.get("script") == rel for e in _entries(manifest)) else None
    return None


def _entries(manifest):
    """plugin.json の metadata の launchers のうち、dict の物の並び。読めない・形が違えば空。"""
    try:
        with open(manifest, encoding="utf-8") as f:
            entries = (json.load(f).get("metadata") or {}).get(DECLARE)
    except (OSError, ValueError, AttributeError):
        return []
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def programs(env):
    """入れたプラグイン（設定のフォルダの installed_plugins.json の installPath）の宣言にある、中継にしてよいプログラムの名前の集まり。"""
    try:
        with open(pathlib.Path(claude_auth.config_dir(env)).joinpath(*INSTALLED), encoding="utf-8") as f:
            plugins = json.load(f).get("plugins") or {}
    except (OSError, ValueError, AttributeError):
        return set()
    found = set()
    for installs in plugins.values() if isinstance(plugins, dict) else ():
        for install in installs if isinstance(installs, list) else ():
            root = install.get("installPath") if isinstance(install, dict) else None
            if isinstance(root, str):
                found.update(p for p in (e.get("program") for e in _entries(pathlib.Path(root).joinpath(*MANIFEST)))
                             if isinstance(p, str))   # list・dict の値で集まりが壊れないよう、先に字の物だけにする
    return {p for p in found if PROGRAM.fullmatch(p) and p not in (".", "..")}


def _bash_path(path, nt=None):
    """Windows の path（C:\\Users\\…）を Git Bash の PATH に書ける形（/c/Users/…）に直す。ほかの OS ではそのまま。"""
    nt = os.name == "nt" if nt is None else nt
    if not nt:
        return path
    path = path.replace("\\", "/")
    m = re.match(r"([A-Za-z]):(/.*)?$", path)
    return "/%s%s" % (m.group(1).lower(), m.group(2) or "") if m else path


def _write(path, text):
    """別の会話が同じ時に読んでも半端な中身を見せないよう、横に書いてから置き換える。"""
    tmp = path.with_name(".%s.%d" % (path.name, os.getpid()))
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.chmod(0o755)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):   # 置き換えられなかった横の書きかけを残さない
            tmp.unlink()


def session(env):
    """中継を置き、PATH の頭に足す 1 行を CLAUDE_ENV_FILE に書く。置いた中継の名前の並びを返す（置けなければ空）。"""
    data, env_file = env.get("CLAUDE_PLUGIN_DATA"), env.get("CLAUDE_ENV_FILE")
    names = sorted(programs(env)) if data and env_file else []
    if not names:
        return []
    bindir = pathlib.Path(data) / BIN
    shim_bin = _bash_path(str(bindir))
    try:
        bindir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        sys.stderr.write("%s: 中継の置き場を作れなかったので、宣言された起動スクリプトに認証を足せない（%s）\n" % (NAME, e))
        return []
    # 同じ CLAUDE_PLUGIN_DATA を別の会話が同じ時に書き直すことがある。1 つの中継の誤りで、ほかの中継と PATH の行を止めない
    with contextlib.suppress(OSError):
        for old in bindir.iterdir():   # 宣言から消えたプログラムの中継は残さない
            if old.name not in names and not old.name.startswith("."):
                with contextlib.suppress(OSError):
                    old.unlink()
    for name in names:
        try:
            _write(bindir / name, SHIM.format(
                program=name, bin=shlex.quote(shim_bin), runner=shlex.quote(_bash_path(str(HERE / "run-python.sh"))),
                source=shlex.quote(_bash_path(str(HERE / "launch_auth.py")))))
        except OSError as e:   # Windows で別の会話が打っている中継は置き換えられない。前の中身のまま使う
            sys.stderr.write("%s: %s の中継を書き直せなかった（%s）\n" % (NAME, name, e))
    try:
        line = 'export PATH=%s":$PATH"\n' % shlex.quote(shim_bin)
        with open(env_file, "a+", encoding="utf-8") as f:   # ほかのフックの行を消さないよう足す。同じ会話の再開で二度書かない
            f.seek(0)
            if line not in f.read():
                f.write(line)
    except OSError as e:
        sys.stderr.write("%s: CLAUDE_ENV_FILE に書けなかったので、宣言された起動スクリプトに認証を足せない（%s）\n" % (NAME, e))
        return []
    return names


def _exec(argv, env):
    """argv を起動する。POSIX では置き換わる（終わりの値・シグナルをそのまま渡す）。Windows では子の終わりの値を返す。"""
    if os.name == "posix":
        os.execve(argv[0], argv, env)
    return subprocess.run(argv, env=env).returncode


def run(argv, env, cwd=None):
    """中継から: argv = [プログラム, ファイル, 引数…]。本物のプログラムを、宣言された起動スクリプトなら認証を足して起動する。"""
    if len(argv) < 2:
        sys.stderr.write(NAME + ": プログラムとファイルが無い（使い方は launch_auth.py の頭）\n")
        return 2
    program, script = argv[0], argv[1]
    real = shutil.which(program, path=env.get("PATH"))   # 中継が自分の bin を抜いた PATH で引く
    if real is None:
        sys.stderr.write("%s: %s が PATH に無い\n" % (NAME, program))
        return 127
    child = env
    if _declared(program, os.path.realpath(os.path.join(cwd or os.getcwd(), script))):
        child, note = claude_auth.auth_env(env)
        sys.stderr.write("%s: 認証の段 %s\n" % (NAME, note))
        if not claude_auth.added(note):
            sys.stderr.write(NAME + ": 認証を足せなかった。足し方は https://github.com/raiki61/claude-plugins/tree/main/libs/claude-auth\n")
    return _exec([real] + list(argv[1:]), child)


def main(argv, env=None):
    env = dict(os.environ) if env is None else env
    if argv[:1] == ["session"]:
        session(env)
        return 0
    if argv[:1] == ["run"]:
        return run(argv[1:], env)
    sys.stderr.write(NAME + ": 使い方は launch_auth.py の頭（session か run）\n")
    return 2


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
