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
（example-app の部署 #3060。2026-12-14）。打つ前のフックは 1 行を書き換えず、知らせるだけ（書き換えた 1 行は、auto mode では
捨てられるか断られる: https://code.claude.com/docs/en/hooks#pretooluse-updatedinput-in-auto-mode ）。知らせには、会話を開き直さずに
通す打ち方（中継と同じ入口 `launch_auth.py run` を直に打つ形）を書く。中継の置き場は同じアカウントの会話で 1 つなので、打つ前の
フックは、会話の途中の更新で指す先が消えた中継と、会話の途中で入れたツールのプログラムの中継も書き直し、宣言から消えたプログラムの、使えなく
なった中継を消す（shims.mend）。

このプラグインは個々のツールを知らない。どのファイルに認証を足すかは、ツールの側が自分の plugin.json の metadata の launchers に書く
（declares.py。プログラムの名前と、ルートから見た起動スクリプトの path）。中継を置くプログラムの名前も、入れたプラグインの宣言から取る。
渡す相手を置き場で絞らない。入れたプラグイン・clone・部署の作業場のどれでも、宣言の在る起動スクリプトには足す（持ち主 2026-12-10
「普通に渡せばいいだけでしょって」）。

ここに在るのは、入口（session・check・run の振り分け）と 2 つのフックの判断。ほかは役目ごとに分けた: declares（ツールの宣言を読む）・
shims（中継を書く・直す）・launch（run の中身。本物のプログラムを起動する）・own（このプラグインの名前と CLAUDE_PLUGIN_DATA に置く物）・
kit（使い回せる部品。ライブラリの元）。向きは tach.toml。
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import sys
import typing

import declares
import kit
import launch
import own
import shims

if typing.TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable, Mapping


def session(env: Mapping[str, str], hook: own.Hook | None = None) -> list[str]:
    """中継を置き、PATH の頭に足す 1 行を CLAUDE_ENV_FILE に書き、この会話の印を置く。置いた中継の名前の並びを返す（置けなければ空）。"""
    data, env_file = own.DataDir.of(env), env.get("CLAUDE_ENV_FILE")
    if data:
        data.tidy()
    if not data or not env_file:
        return []
    names = _programs(declares.installed(env))
    if not names or not _put_on_path(data.bin, names, env_file):
        return []
    sid = own.session_id(hook)
    if sid:
        data.mark(sid)
    return names


def _programs(launchers: Iterable[declares.Launcher]) -> list[str]:
    """launchers のプログラムの名前の並び（重なりを除く）。"""
    return sorted({found.program for found in launchers})


def _put_on_path(bindir: pathlib.Path, names: list[str], env_file: str) -> bool:
    """bindir に names の中継を置き、bindir を PATH の頭に足す 1 行を env_file に書く。できたか（できなければ訳を標準エラーに出す）。"""
    failed = "中継の置き場を作れなかった"
    try:
        shims.place(bindir, names)
        failed = "CLAUDE_ENV_FILE に書けなかった"
        # ほかのフックの行を消さないよう足す。同じ会話の再開で二度書かない
        kit.append_once(env_file, 'export PATH=%s":$PATH"\n' % shlex.quote(kit.bash_path(str(bindir))))
    except OSError as e:
        own.say("%sので、宣言された起動スクリプトに認証を足せない（%s）" % (failed, e))
        return False
    return True


def check(env: Mapping[str, str], hook: own.Hook) -> str | None:
    """打つ前のフック（Bash）。中継を直し、印の無い会話で、宣言された起動スクリプトらしい 1 行なら、知らせの文を返す
    （知らせは会話に 1 回）。"""
    data, sid = own.DataDir.of(env), own.session_id(hook)
    if not data:
        return None
    launchers = declares.installed(env)
    shims.mend(data.bin, _programs(launchers))
    if not sid:   # どの会話か分からなければ、知らせを 1 回にできないので黙る（認証の有無は変わらない）
        return None
    seen = data.marked(sid)
    hits = [] if seen else _mentioned(_command(hook), launchers)
    if seen or hits:   # 使っている会話の印は、触って新しくする（古い物として消さない）
        data.mark(sid)
    return _notice(hits, sid) if hits else None


def _command(hook: own.Hook) -> str:
    """フックの入力の、Bash が打とうとしている 1 行。無ければ空の字。"""
    tool_input = hook.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else ""


def _mentioned(command: str, launchers: Iterable[declares.Launcher]) -> list[declares.Launcher]:
    """launchers のうち、command の字にプログラムの語と起動スクリプトのファイル名の両方が在る物の並び。打つ前の字はシェルが解く前なので、
    中継のように確かには決められない。知らせるだけに使い、認証を足すかの判定には使わない（変数で書いたファイル名は当たらず、知らせが
    出ないだけ）。"""
    def named(program: str) -> re.Match[str] | None:
        return re.search(r"(?<![\w./-])%s(?![\w.-])" % re.escape(program), command)

    return sorted(found for found in launchers if posixpath.basename(found.script) in command and named(found.program))


def _notice(hits: list[declares.Launcher], sid: str) -> str:
    """認証が足されないかもしれないことと通し方の知らせの文。hits は当たった Launcher の並び、sid は会話の id。"""
    return ("%s: この会話は、中継（shim）を置く会話の開始のフックの印を持たないので、%s に Claude の認証が足されないかもしれない。"
            "会話が始まった後に launch-auth かツールを入れた・更新した会話では、会話の開始のフックが走っておらず、/reload-plugins でも"
            "走らない。認証が無いと、ツールは no usable login などの認証の誤りで止まる。打って `launch-auth: 認証の段` の行が出れば中継は"
            "効いているので、この知らせは無視してよい。出ずに止まったら、その 1 行の頭の %s に替えて打ち直す"
            "（中継が打つのと同じ入口を直に打つので、会話を開き直さずに認証が足される）。この会話の後の打ち方も中継に任せたいなら、"
            "新しい会話を始めるか、この会話を閉じて `claude --resume %s` で開き直す（再開で会話の開始のフックが走る）。"
            "この知らせは会話に 1 回だけ出す"
            % (own.NAME, "・".join("%s %s" % hit for hit in hits),
               "・".join("`%s` を `%s`" % (program, shims.direct(program)) for program in _programs(hits)), sid))


def _hook() -> own.Hook:
    """フックの標準入力の JSON。値の型は読む所（own.session_id・_command）が確かめる。"""
    return typing.cast(own.Hook, kit.stream_dict(sys.stdin))


def _session_hook(_argv: list[str], env: Mapping[str, str]) -> int:
    session(env, _hook())
    return 0


def _check_hook(_argv: list[str], env: Mapping[str, str]) -> int:
    note = check(env, _hook())
    if note:
        print(json.dumps({"systemMessage": note,
                          "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}},
                         ensure_ascii=False))
    return 0


# 入口の 1 語目と、残りの引数と環境を受ける関数
COMMANDS: dict[str, Callable[[list[str], Mapping[str, str]], int]] = {
    "session": _session_hook, "check": _check_hook, "run": launch.run}


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    command = COMMANDS.get(argv[0]) if argv else None
    if command is None:
        own.say("使い方は launch_auth.py の頭（session・check・run）")
        return 2
    return command(argv[1:], dict(os.environ) if env is None else env)


if __name__ == "__main__":
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
