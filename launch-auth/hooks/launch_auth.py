"""会話の Bash が打つ、ツールが宣言した起動スクリプトを、Claude の認証を足した子として起動させる。

  run-python.sh launch_auth.py session                  SessionStart のフック。入れたプラグインが宣言したプログラム（bun など）と
                                                        同じ名前の中継（shim）を CLAUDE_PLUGIN_DATA の下の bin に置き、その bin を
                                                        PATH の頭に足す 1 行を CLAUDE_ENV_FILE に書き、この会話に中継が効く印を置く
  run-python.sh launch_auth.py check                    Bash の PreToolUse のフック。中継が無いか指す先の消えたか前の形のプログラムの中継を書き直し、
                                                        印の無い会話（会話の開始のフックが走っていない）で宣言された起動スクリプトを
                                                        打とうとしたら、認証が足されないかもしれないことと通し方を知らせる
  run-python.sh launch_auth.py run [--shim <中継>] <プログラム> <ファイル> <引数…>
                                                        中継が、最初の引数がファイルのときに打つ。ファイルが宣言された起動スクリプトなら
                                                        認証を足した環境で、そうでなければそのままの環境で、本物のプログラムを起動する

なぜ要るか: Claude Code は会話の Bash の子に CLAUDE_CODE_OAUTH_TOKEN を渡さないので、Claude を呼ぶツール（arsenal の起動スクリプトなど）を
スキルから打つと、認証が無くて止まる。認証は vendor/claude_auth.py（正本はリポジトリの libs/claude-auth/claude_auth.py）の auth_env で足す。
足した段の名前は標準エラーに出し、トークンの値はどこにも出さない（ファイルにも、コマンドの字にも、CLAUDE_ENV_FILE にも書かない）。

なぜ中継か: 確かめるのを、シェルが変数・cd・相対のパスを解いた後の、実の引数と実の作業のフォルダでする。打つ前の 1 行の字を読んで
書き換える形（2026-12-13 まで。PreToolUse のフック）は、`bun "$A/…"` の変数や `cd X && bun 相対のパス` を解けず、認証を足さずに
素通りさせた（my_notes の部署と司令塔で Credential preflight failed）。中継は、mise・pyenv の shim と同じく、PATH で先に当たる同名の
ファイルが打たれた時点で本物へ渡す形。

なぜ打つ前にも見るか: 中継を PATH に足せるのは会話の開始のフックだけ（CLAUDE_ENV_FILE を読めるのは SessionStart などに限る）で、
/reload-plugins はフックを読み直すが、会話の開始のフックを走らせるとは公式の文書に無く、#3060 でも走らなかった。会話の途中で launch-auth かツールを入れた・更新した会話は
中継を持たず、ツールは Claude Code の外の文（Archon の no usable login など）で止まり、launch-auth が効いていないと分からない
（guided-resolver の部署 #3060。2026-12-14）。打つ前のフックは 1 行を書き換えず、知らせるだけ（書き換えた 1 行は、auto mode では
捨てられるか断られる: https://code.claude.com/docs/en/hooks#pretooluse-updatedinput-in-auto-mode ）。知らせには、会話を開き直さずに
通す打ち方（中継と同じ入口 `launch_auth.py run` を直に打つ形）を書く。中継の置き場は同じアカウントの会話で 1 つなので、打つ前の
フックは、会話の途中の更新で指す先が消えた中継と、会話の途中で入れたツールのプログラムの中継も書き直す（_mend）。

このプラグインは個々のツールを知らない。どのファイルに認証を足すかは、ツールの側が自分の plugin.json の metadata の launchers に書く
（DECLARE。プログラムの名前と、ルートから見た起動スクリプトの path）。中継を置くプログラムの名前も、入れたプラグインの宣言から取る。
渡す相手を置き場で絞らない。入れたプラグイン・clone・部署の作業場のどれでも、宣言の在る起動スクリプトには足す（持ち主 2026-12-10
「普通に渡せばいいだけでしょって」）。
"""

import contextlib
import json
import os
import pathlib
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import time

from vendor import claude_auth

NAME = "launch-auth"
DECLARE = "launchers"   # ツールの plugin.json の metadata の、起動スクリプトの宣言のキー（値は {"program", "script"} の並び）
MANIFEST = (".claude-plugin", "plugin.json")
INSTALLED = ("plugins", "installed_plugins.json")   # 設定のフォルダの下の、入れたプラグインの一覧（Claude Code が書く）
BIN = "bin"   # CLAUDE_PLUGIN_DATA の下の、中継の置き場
SESSIONS = "sessions"   # CLAUDE_PLUGIN_DATA の下の、もう見なくてよい会話の印（会話の id ごとに 1 つ。中継が効くか、知らせ済み）
KEEP = (BIN, SESSIONS)   # CLAUDE_PLUGIN_DATA に置く物。ほかの物は前の作りの残り（2026-12-13 までの控えの tickets など）なので消す
SESSION_DAYS = 30   # 打つ前のフックが触らずにこれだけ経った印は消す（終わった会話の物）
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")   # 印のファイルの名前にしてよい会話の id
PROGRAM = re.compile(r"[\w.+-]+")   # 中継の名前にしてよい字（/ を含まない素の名前。宣言の program がこれでなければ中継を置かない）
HERE = pathlib.Path(__file__).resolve().parent

# 中継の中身。最初の引数がファイルでなければ（bun install・bun test など）Python を起動せず、中継の置き場を PATH から抜いて本物を打つ。
# 子にも抜いた PATH を渡すので、起動したツールの中の同じプログラムは中継を通らない。
# 置き場は、書いた時のパスの字でなく、打たれたこの中継のパス（BASH_SOURCE）から取り、PATH の要素と、物理の同じ物か（test の -ef。
# 同じ装置と inode）で比べる。字で比べた形（2026-12-15 まで）は、置き場を symlink 越しのパスで書いた中継が本物のパスの要素を抜けず、
# 中継 → run → 中継 … と止まらなかった（偽の HOME の会話が書いた中継で、このアカウントの全会話の arsenal が止まった）
SHIM = """#!/usr/bin/env bash
# launch-auth が置いた {program} の中継。会話の開始と、指す launch_auth.py が無くなった時に書き直す（手で直さない。訳は src の頭）
self=${{BASH_SOURCE[0]}}
case $self in */*) here=${{self%/*}} ;; *) here=. ;; esac
src={source}
path= rest=$PATH:
while [ -n "$rest" ]; do
  p=${{rest%%:*}} rest=${{rest#*:}}
  [ -z "$p" ] || [ "$p" -ef "$here" ] || path=${{path:+$path:}}$p
done
export PATH=$path
if [ -f "${{1-}}" ]; then exec bash {runner} "$src" run --shim "$self" {program} "$@"; fi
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


def launchers(env):
    """入れたプラグイン（設定のフォルダの installed_plugins.json の installPath）が宣言する (プログラム, 起動スクリプト) の集まり。
    プログラムが中継にしてよい名前でない物は外す。"""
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
                pairs = ((e.get("program"), e.get("script")) for e in _entries(pathlib.Path(root).joinpath(*MANIFEST)))
                # 字の物だけを足す（list・dict の値は集まりに入れられず、宣言 1 つの誤りでほかの宣言の中継まで止まる）
                found.update((p, s) for p, s in pairs if isinstance(p, str) and isinstance(s, str)
                             and PROGRAM.fullmatch(p) and p not in (".", ".."))
    return found


def programs(env):
    """入れたプラグインの宣言にある、中継にしてよいプログラムの名前の集まり。"""
    return {p for p, _ in launchers(env)}


def _bash_path(path, nt=None):
    """Windows の path（C:\\Users\\…）を Git Bash の PATH に書ける形（/c/Users/…）に直す。ほかの OS ではそのまま。"""
    nt = os.name == "nt" if nt is None else nt
    if not nt:
        return path
    path = path.replace("\\", "/")
    m = re.match(r"([A-Za-z]):(/.*)?$", path)
    return "/%s%s" % (m.group(1).lower(), m.group(2) or "") if m else path


def _native_path(path, nt=None):
    """_bash_path の逆。Git Bash の形（/c/Users/…）を Windows の path（C:/Users/…）に直す。ほかの OS ではそのまま。"""
    nt = os.name == "nt" if nt is None else nt
    m = re.match(r"/([A-Za-z])(/.*)?$", path) if nt else None
    return "%s:%s" % (m.group(1).upper(), m.group(2) or "/") if m else path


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


def _session_id(hook):
    """フックの入力の session_id。印のファイルの名前にできなければ None。"""
    sid = hook.get("session_id") if isinstance(hook, dict) else None
    return sid if isinstance(sid, str) and SESSION_ID.fullmatch(sid) else None


def _tidy(data):
    """CLAUDE_PLUGIN_DATA から、KEEP に無い物と、古い会話の印を消す。消せない物は次の会話の開始に任せる。"""
    cutoff = time.time() - SESSION_DAYS * 86400
    with contextlib.suppress(OSError):
        for old in data.iterdir():
            if old.name not in KEEP and not old.name.startswith("."):
                if old.is_dir() and not old.is_symlink():
                    shutil.rmtree(old, ignore_errors=True)
                else:
                    with contextlib.suppress(OSError):
                        old.unlink()
        for mark in (data / SESSIONS).iterdir():
            with contextlib.suppress(OSError):
                if mark.stat().st_mtime < cutoff:
                    mark.unlink()


def _mark(data, sid):
    """この会話はもう打つ前に見なくてよい、の印を置く（既に在れば触って新しくする）。置けなければ黙る（次の Bash でまた見るだけ）。"""
    with contextlib.suppress(OSError):
        (data / SESSIONS).mkdir(parents=True, exist_ok=True)
        (data / SESSIONS / sid).touch()


def _place(bindir, names):
    """bindir に names の中継を書き、ほかの中継を消す。"""
    with contextlib.suppress(OSError):
        for old in bindir.iterdir():   # 宣言から消えたプログラムの中継は残さない
            if old.name not in names and not old.name.startswith("."):
                with contextlib.suppress(OSError):
                    old.unlink()
    _put(bindir, names)


def _put(bindir, names):
    """bindir に names の中継を、この版の launch_auth.py を指す形で書く。同じ CLAUDE_PLUGIN_DATA を別の会話が同じ時に書き直すことが
    あるので、1 つの中継の誤りで、ほかの中継と PATH の行を止めない。"""
    for name in names:
        try:
            _write(bindir / name, SHIM.format(
                program=name, runner=shlex.quote(_bash_path(str(HERE / "run-python.sh"))),
                source=shlex.quote(_bash_path(str(HERE / "launch_auth.py")))))
        except OSError as e:   # Windows で別の会話が打っている中継は置き換えられない。前の中身のまま使う
            sys.stderr.write("%s: %s の中継を書き直せなかった（%s）\n" % (NAME, name, e))


def _stale(shim):
    """中継を書き直すか。無い・読めない、src の行が無いか指す launch_auth.py が無い、置き場をパスの字で書いた（bin= の行が在る。
    2026-12-15 より前の形で、置き場が symlink 越しのパスだと自分を呼び続ける）、のどれか。"""
    try:
        lines = shim.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return True
    if any(line.startswith("bin=") for line in lines):
        return True
    for line in lines:
        if line.startswith("src="):
            with contextlib.suppress(ValueError):
                words = shlex.split(line[len("src="):])
                return len(words) != 1 or not os.path.isfile(_native_path(words[0]))
    return True


def _mend(data, declared):
    """中継の置き場が在れば、宣言されたプログラムのうち、中継が無いか指す先の消えた物だけを、この版で書き直す。

    中継の置き場は同じアカウントの会話で 1 つで、中継は書いた版の launch_auth.py を指す。会話の途中で launch-auth を更新して古い版が
    消えると、PATH に中継を持つ会話の `<プログラム> <ファイル>` が全部止まり、会話の途中で新しいプログラムを宣言するツールを入れると、
    その中継が無い。/reload-plugins は会話の開始のフックを走らせないので、打つ前のフック（/reload-plugins で読み直される）で直す。
    指す先の在る今の形の中継は書き直さない（版の違う会話どうしが互いに書き直し合わない）。自分を呼び続ける前の形（_stale）は、
    指す先が在っても書き直す。宣言から消えた中継は会話の開始に任せる。"""
    bindir = data / BIN
    if not bindir.is_dir():   # 中継を置いた会話が無い。PATH に足した会話も無いので、直す物も無い
        return
    names = [n for n in sorted({p for p, _ in declared}) if _stale(bindir / n)]
    if names:
        _put(bindir, names)


def _direct(program):
    """中継を通さずに、中継と同じ入口を直に打つ形（`<プログラム> <ファイル> …` の頭の <プログラム> と替える字）。"""
    return "bash %s %s run %s" % (shlex.quote(_bash_path(str(HERE / "run-python.sh"))),
                                  shlex.quote(_bash_path(str(HERE / "launch_auth.py"))), program)


def session(env, hook=None):
    """中継を置き、PATH の頭に足す 1 行を CLAUDE_ENV_FILE に書き、この会話の印を置く。置いた中継の名前の並びを返す（置けなければ空）。"""
    data, env_file = env.get("CLAUDE_PLUGIN_DATA"), env.get("CLAUDE_ENV_FILE")
    if data:
        _tidy(pathlib.Path(data))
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
    _place(bindir, names)
    try:
        line = 'export PATH=%s":$PATH"\n' % shlex.quote(shim_bin)
        with open(env_file, "a+", encoding="utf-8") as f:   # ほかのフックの行を消さないよう足す。同じ会話の再開で二度書かない
            f.seek(0)
            if line not in f.read():
                f.write(line)
    except OSError as e:
        sys.stderr.write("%s: CLAUDE_ENV_FILE に書けなかったので、宣言された起動スクリプトに認証を足せない（%s）\n" % (NAME, e))
        return []
    sid = _session_id(hook)
    if sid:
        _mark(pathlib.Path(data), sid)
    return names


def _mentions(command, program, script):
    """command の字に、program の語と script のファイル名の両方が在るか。打つ前の字はシェルが解く前なので、中継のように確かには
    決められない。知らせるだけに使い、認証を足すかの判定には使わない（変数で書いたファイル名は当たらず、知らせが出ないだけ）。"""
    word = re.search(r"(?<![\w./-])%s(?![\w.-])" % re.escape(program), command)
    return bool(word) and posixpath.basename(script) in command


def check(env, hook):
    """打つ前のフック（Bash）。中継を直し（_mend）、印の無い会話で、宣言された起動スクリプトらしい 1 行なら、知らせの文を返す
    （知らせは会話に 1 回）。"""
    data, sid = env.get("CLAUDE_PLUGIN_DATA"), _session_id(hook)
    declared = launchers(env) if data else set()
    if data:
        _mend(pathlib.Path(data), declared)
    if not data or not sid:   # どの会話か・印の置き場が分からなければ、知らせを 1 回にできないので黙る（認証の有無は変わらない）
        return None
    data = pathlib.Path(data)
    if os.path.isfile(data / SESSIONS / sid):
        _mark(data, sid)   # 使っている会話の印を古い物として消さない
        return None
    tool_input = hook.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    hits = sorted({(p, s) for p, s in declared if _mentions(command, p, s)})
    if not hits:
        return None
    _mark(data, sid)
    return ("%s: この会話は、中継（shim）を置く会話の開始のフックの印を持たないので、%s に Claude の認証が足されないかもしれない。"
            "会話が始まった後に launch-auth かツールを入れた・更新した会話では、会話の開始のフックが走っておらず、/reload-plugins でも"
            "走らない。認証が無いと、ツールは no usable login などの認証の誤りで止まる。打って `launch-auth: 認証の段` の行が出れば中継は"
            "効いているので、この知らせは無視してよい。出ずに止まったら、その 1 行の頭の %s に替えて打ち直す"
            "（中継が打つのと同じ入口を直に打つので、会話を開き直さずに認証が足される）。この会話の後の打ち方も中継に任せたいなら、"
            "新しい会話を始めるか、この会話を閉じて `claude --resume %s` で開き直す（再開で会話の開始のフックが走る）。"
            "この知らせは会話に 1 回だけ出す"
            % (NAME, "・".join("%s %s" % hit for hit in hits),
               "・".join("`%s` を `%s`" % (p, _direct(p)) for p in sorted({p for p, _ in hits})), sid))


def _exec(argv, env):
    """argv を起動する。POSIX では置き換わる（終わりの値・シグナルをそのまま渡す）。Windows では子の終わりの値を返す。"""
    if os.name == "posix":
        os.execve(argv[0], argv, env)
    return subprocess.run(argv, env=env).returncode


def _without(path, place, cwd=None):
    """PATH の字 path から、place と物理の同じ置き場（symlink・相対・末尾の / を解いた先が同じ）の要素と空の要素を抜いた字。
    相対の要素は cwd（省けば今の作業のフォルダ）から解く。"""
    base = cwd or os.getcwd()

    def same(entry):
        try:
            return os.path.samefile(os.path.join(base, _native_path(entry)), os.path.join(base, _native_path(place)))
        except OSError:   # 無い・読めない要素は place と同じでない
            return False

    return os.pathsep.join(e for e in path.split(os.pathsep) if e and not same(e))


def run(argv, env, cwd=None):
    """中継から: argv = [--shim <中継のパス>] [プログラム, ファイル, 引数…]。本物のプログラムを、宣言された起動スクリプトなら
    認証を足して起動する。--shim が在れば、本物を引く PATH と子に渡す PATH から、その中継の置き場と物理の同じ要素を抜く
    （中継が PATH を抜き損ねても自分を引かない。中継の外から直に打つ形〔_direct〕は --shim を付けない）。"""
    if argv[:1] == ["--shim"] and len(argv) >= 2:
        shim, argv = argv[1], argv[2:]
        path = env.get("PATH") or ""
        kept = _without(path, os.path.dirname(shim) or ".", cwd)   # Git Bash から渡ると \ 区切りのことがある
        if kept != path:
            env = dict(env, PATH=kept)
    if len(argv) < 2:
        sys.stderr.write(NAME + ": プログラムとファイルが無い（使い方は launch_auth.py の頭）\n")
        return 2
    program, script = argv[0], argv[1]
    real = shutil.which(program, path=env.get("PATH"))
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


def _hook_input():
    """フックの標準入力の JSON。読めなければ空の dict（session は印を置かずに中継を置き、check は黙る。どちらも認証の有無を変えない）。"""
    try:
        got = json.load(sys.stdin)
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def main(argv, env=None):
    env = dict(os.environ) if env is None else env
    if argv[:1] == ["session"]:
        session(env, _hook_input())
        return 0
    if argv[:1] == ["check"]:
        note = check(env, _hook_input())
        if note:
            print(json.dumps({"systemMessage": note,
                              "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}},
                             ensure_ascii=False))
        return 0
    if argv[:1] == ["run"]:
        return run(argv[1:], env)
    sys.stderr.write(NAME + ": 使い方は launch_auth.py の頭（session・check・run）\n")
    return 2


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
