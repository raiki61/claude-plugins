"""Claude Code のステータスライン（statusline/statusline.sh）と、その印「⧖ バックグラウンド作業中 N 本」を herdr に作業中と見分けさせる
判定ルールを、入れて保つツール。tiers の点検（tiers_check.py）と違い、利用者が打って初めて設定を書く。

なぜツールが要るか（2026-10-19 に読んだ公式の文書）:
- プラグインは statusLine を入れられない。プラグインの settings.json で効くのは agent と subagentStatusLine だけ
  （https://code.claude.com/docs/en/plugins-reference の settings）。そこで、アカウントごとの settings.json の statusLine を、ここで書く。
- herdr の判定ルールのローカルの上書き（~/.config/herdr/agent-detection/claude.toml）は、配られたルールに足すのでなく丸ごと置き換え、
  上書きが在る間は herdr が配り直したルールも効かない（パスは macOS と Linux の物。Windows の置き場は herdr_paths。https://raw.githubusercontent.com/herdrdev/herdr/v0.9.5/docs/next/website/src/content/docs/agents.mdx
  の「Local overrides can replace a remote or bundled manifest」「Local overrides always win」）。そこで上書きを手で写さず、herdr が取った
  配られたルール（~/.local/state/herdr/agent-detection/remote/claude.toml）の後ろに statusline/claude-rule.toml を足して作り、配られた
  ルールが替わるたびに作り直す（statusline.sh が、配られたルールか足す規則の方が新しいのを見て refresh を起動する）。
- statusLine のコマンドは、プラグインの版が上がっても替わらない場所を指す必要がある（版ごとにフォルダが替わる。キャッシュのフォルダの
  名前には commit の印の物も混ざるので、名前の並びで最新を選べない）。プラグインの SessionStart のフックが、会話を始めるたびに
  ${CLAUDE_PLUGIN_DATA}/current を今の版（${CLAUDE_PLUGIN_ROOT}）へのリンクに張り替え、statusLine はそのリンクの下を指す。リンクが無くても、
  settings.json の statusLine がそのリンクの下を指していれば、フックが作る（ほかのフォルダから写した settings.json で、setup を打たずに出るように）。
  Windows ではシンボリックリンクを張るのに権限（管理者か開発者モード）が要るので、権限の要らないジャンクションで張る（Scoop が入れた版を指す
  current と同じ形。https://github.com/ScoopInstaller/Scoop/blob/master/lib/install.ps1 の link_current）。

使い方:
    tiers-statusline setup [--config-dir フォルダ ...]   アカウントごとに statusLine を書き（前の settings.json は .bak で残す）、
                                                        herdr の上書きを作る（前の上書きが tiers の物でなければ .bak で残して置き換える）
    tiers-statusline refresh                            herdr の上書きを、配られたルールと足す規則から作り直す（tiers の物でない
                                                        上書きは触らない）
    tiers-statusline link <データのフォルダ> <今の版>    リンク current を張り替える（Windows で、SessionStart のフック hooks/point-current.sh が呼ぶ）

終了コード: 0 = 済んだ / 1 = できなかった物がある / 2 = 使い方が違う
statusline.sh は bash と jq で動く。Windows では Git for Windows の Git Bash で動く（Claude Code が statusLine のコマンドを Git Bash で起動する。
https://code.claude.com/docs/en/statusline ）。Python 3.11 以上（上書きが TOML として読めるかを tomllib で確かめる）。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import time
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    Read = Callable[[str], str | None]   # ファイルの中身を返す関数（無ければ None。読めなければ OSError）

MARKETPLACE = "raiki61"
PLUGIN_ID = f"tiers@{MARKETPLACE}"
DATA_NAME = f"tiers-{MARKETPLACE}"   # ${CLAUDE_PLUGIN_DATA} のフォルダの名前（id の英数字・_・- 以外を - にした物）
RULE_ID = "local_bg_wait_mark_working"
ROOT = pathlib.Path(__file__).resolve().parent.parent
RULE = ROOT / "statusline" / "claude-rule.toml"
MARK = "# tiers-statusline が作った herdr の判定ルールの上書き。"   # 上書きの 1 行目。これで始まる物だけを作り直す（statusline.sh も頭で見分ける）
FAILED = ".tiers-failed"   # 上書きが無いまま作れなかった印（上書きの名前の後ろに付ける。statusline.sh も同じ名前で見る）

# 外の JSON のうち、読むフィールド。人と Claude Code が書く物なので、値の型は読む所で確かめる
Settings = typing.TypedDict("Settings", {   # アカウントの settings.json。ほかの設定も持ったまま書き戻す
    "statusLine": object, "permissions": object, "feedbackDrafts": object}, total=False)
Install = typing.TypedDict("Install", {   # plugins/installed_plugins.json の項目 1 つ
    "installPath": object, "scope": object, "projectPath": object}, total=False)


def data_link(config_dir: str) -> pathlib.Path:
    """そのアカウントの、今の版の tiers を指すリンク（SessionStart のフックが張り替える）。"""
    return pathlib.Path(os.path.expanduser(config_dir)) / "plugins" / "data" / DATA_NAME / "current"


def command_for(config_dir: str) -> str:
    """そのアカウントの settings.json の statusLine.command に書く値。Windows では、起動する Git Bash が \\ を落とし、空白で語を切るので、
    / で区切り、要るときだけ引用符で囲む。"""
    script = data_link(config_dir) / "statusline" / "statusline.sh"
    return shlex.quote(script.as_posix()) if os.name == "nt" else str(script)


def herdr_paths(env: Mapping[str, str], windows: bool = os.name == "nt") -> tuple[pathlib.Path, pathlib.Path]:
    """(ローカルの上書き, herdr が取った配られたルール)。置き場の順は herdr 0.9.5 の src/config/io.rs の config_dir・state_dir と同じ
    （https://raw.githubusercontent.com/herdrdev/herdr/v0.9.5/src/config/io.rs ）。statusline.sh も同じ置き場を見る。"""
    home = env.get("HOME") or os.path.expanduser("~")
    conf, state = os.path.join(home, ".config"), os.path.join(home, ".local", "state")
    if windows:
        profile = env.get("USERPROFILE")
        conf = env.get("APPDATA") or (os.path.join(profile, "AppData", "Roaming") if profile else conf)
        state = env.get("LOCALAPPDATA") or (os.path.join(profile, "AppData", "Local") if profile else state)
    conf, state = env.get("XDG_CONFIG_HOME") or conf, env.get("XDG_STATE_HOME") or state
    return (pathlib.Path(conf, "herdr", "agent-detection", "claude.toml"),
            pathlib.Path(state, "herdr", "agent-detection", "remote", "claude.toml"))


def read_file(path: str | pathlib.Path) -> str | None:
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def settings_path(config_dir: str) -> pathlib.Path:
    """そのアカウントの Claude Code の settings.json。"""
    return pathlib.Path(os.path.expanduser(config_dir), "settings.json")


def read_settings(path: pathlib.Path, read: Read | None = None) -> tuple[str | None, Settings]:
    """settings.json の (中身の字か None, 表)。無い・空は {}。読めない（フォルダ・権限・UTF-8 でない）・JSON でない・一番外が {} でない
    なら、訳の文の ValueError。read はファイルの中身を返す関数（無ければ None。読めなければ OSError。省けば read_file）。"""
    try:
        text = (read or read_file)(str(path))
        got = json.loads(text) if text and text.strip() else {}
    except (OSError, ValueError) as e:
        raise ValueError(f"{path} が JSON として読めない（{e}）") from e
    if not isinstance(got, dict):
        raise ValueError(f"{path} の一番外が {{}} でない")
    return text, typing.cast(Settings, got)


def as_install(entry: object) -> Install:
    """プラグインの控えの項目 1 つ。表でなければ、何も無い項目として返す。"""
    return typing.cast(Install, entry) if isinstance(entry, dict) else {}


def stat_key(path: pathlib.Path) -> tuple[int, int] | None:
    """読んでいる間に書き換わったかを見分ける目印。無ければ None。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def write_file(path: pathlib.Path, text: str) -> None:
    """書きかけを読ませない（statusline.sh が 30 秒ごとに、ペインの数だけ並んで起動しうる）。path がリンク（dotfiles の管理など）なら、
    リンクを普通のファイルで置き換えず、リンクの先に書く。"""
    path = pathlib.Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:   # Windows でも、人や chezmoi などが書いた LF のまま書き戻す
        f.write(text)
    os.replace(tmp, path)


def backup(path: pathlib.Path) -> pathlib.Path:
    """前の物を同じフォルダに .bak.<日時>-tiers で残す（持ち主の今の残し方 settings.json.bak.<日時>-<訳> に合わせる）。"""
    dest = path.with_name(f"{path.name}.bak.{time.strftime('%Y%m%d-%H%M%S')}-tiers")
    dest.write_bytes(path.read_bytes())
    return dest


def compose(base: str, rule: str) -> str:
    """配られたルール base の後ろに足す規則 rule を足した上書き。TOML として読めなければ ValueError（壊れた上書きを herdr は捨てて
    配られたルールに戻るので、印が作業中に見えなくなる）。読めるかを確かめられない Python（3.10 まで）でも ValueError（確かめずに書くと、
    壊れた上書きが次に herdr が配り直すまで残る）。"""
    try:
        import tomllib
    except ImportError:
        raise ValueError("上書きが TOML として読めるかを確かめるのに Python 3.11 以上が要る") from None
    # base は herdr が取って書いた物。書きかけを読んで行の切れ目で途切れると、TOML として読めたまま herdr の規則が欠ける
    try:
        got = tomllib.loads(base)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"herdr が配った Claude の判定ルールが TOML として読めない（{e}）") from e
    if got.get("id") != "claude" or not got.get("rules"):
        raise ValueError("herdr が配った Claude の判定ルールに id = \"claude\" か規則が無い（herdr が書いている途中かもしれない）")
    text = (f"{MARK}tiers の statusline/claude-rule.toml を、herdr が配った claude.toml の後ろに足した。手で直さない"
            "（herdr が配り直すと tiers-statusline refresh が作り直す）。\n" + base.rstrip("\n") + "\n\n" + rule.rstrip("\n") + "\n")
    try:
        got = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"作った上書きが TOML として読めない（{e}）") from e
    if not any(r.get("id") == RULE_ID for r in got.get("rules", []) if isinstance(r, dict)):
        raise ValueError(f"作った上書きに規則 {RULE_ID} が無い")
    return text


def _hold_off(over: pathlib.Path, cur: str | None, why: str) -> None:
    """上書き over を作れなかった訳 why が次に herdr が配り直すまで変わらないので、statusline.sh が 30 秒ごとに起動して同じ失敗を
    繰り返さないよう待たせる。cur は今の上書きの字（無ければ None）。"""
    if cur is not None and cur.startswith(MARK):
        os.utime(over)
    elif cur is None:   # 上書きが無いときは、時刻を進める物が無いので失敗の印を残す（statusline.sh は印より新しいルールを待つ）
        try:
            write_file(over.with_name(over.name + FAILED), why + "\n")
        except OSError:   # noqa: S110 印が書けないだけなら、作れない訳は呼び元に返す（前と同じく 30 秒ごとに起動し直すだけ）
            pass


def refresh(env: Mapping[str, str] | None = None, force: bool = False, run: Callable[..., object] | None = None) -> tuple[bool, str]:
    """herdr の上書きを作り直す。(済んだか, 言うこと)。force なら tiers の物でない上書きも .bak で残して置き換える（setup から）。"""
    env = os.environ if env is None else env
    run = run or subprocess.run   # 既定を引数に書くと、読み込んだ時の subprocess.run に決まり、試験が差し替えられない
    over, remote = herdr_paths(env)
    seen = stat_key(remote)
    base = read_file(remote)
    if base is None:
        return False, f"herdr が配った Claude の判定ルール（{remote}）が無い。herdr を起動するか herdr server update-agent-manifests を打ってから、もう一度打つ"
    cur = read_file(over)
    if cur is not None and not cur.startswith(MARK) and not force:
        return True, f"{over} は tiers が作った物でないので触らない（置き換えるなら tiers-statusline setup）"
    try:
        want = compose(base, RULE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        # 途中で替わったなら、herdr が書いている途中を読んだかもしれない。今の時刻で印を付けると書き終わった物より新しくなり、
        # 次に配り直すまで取り直さないので、付けずに次の描画で取り直す
        if stat_key(remote) == seen:
            _hold_off(over, cur, str(e))
        return False, str(e)
    over.with_name(over.name + FAILED).unlink(missing_ok=True)   # 残すと、後で上書きを消したときに statusline.sh が作り直さない
    if cur == want:
        os.utime(over)   # 配られたルールの方が新しいままだと、statusline.sh が 30 秒ごとに起動し続ける
        return True, f"{over} は今の配られたルールから作った物のまま"
    saved = backup(over) if cur is not None and not cur.startswith(MARK) else None
    write_file(over, want)
    # 動いている herdr に読み直させる。動いていなければ、次に起動したときに読む
    try:
        run(["herdr", "server", "reload-agent-manifests"], capture_output=True)
    except OSError:   # noqa: S110 herdr が PATH に無い。上書きは書けたので、herdr を起動したときに読まれる
        pass
    return True, f"{over} を作り直した" + (f"（前の物は {saved}）" if saved else "")


def installed_root(config_dir: str) -> str | None:
    """そのアカウントに user の範囲で入った tiers の置き場。無ければ None。"""
    text = read_file(pathlib.Path(os.path.expanduser(config_dir), "plugins", "installed_plugins.json"))
    try:
        entries = json.loads(text).get("plugins", {}).get(PLUGIN_ID) if text else None
    except (ValueError, AttributeError):
        return None
    for e in map(as_install, entries if isinstance(entries, list) else []):
        path = e.get("installPath")
        if e.get("scope") == "user" and isinstance(path, str) and os.path.isdir(path):
            return path
    return None


def uses_it(config_dir: str, read: Read | None = None) -> bool:
    """そのアカウントの statusLine が、ここの statusline を指しているか。settings.json が読めない・JSON の表でないのは、使っていないのと
    同じに扱う（Claude Code の起動が先に止まる）。read は read_settings に渡す。"""
    try:
        line = read_settings(settings_path(config_dir), read)[1].get("statusLine")
    except ValueError:
        return False
    command = line.get("command") if isinstance(line, dict) else None
    # Windows のパスは大文字と小文字・区切りの違いが同じ所を指す（normcase はほかの OS では何も変えない）
    return isinstance(command, str) and os.path.normcase(command) == os.path.normcase(command_for(config_dir))


def is_link(path: pathlib.Path) -> bool:
    """path がリンクか。Windows のジャンクションも数える（os.path.islink は数えず、os.path.isjunction は Python 3.12 から）。"""
    try:
        os.readlink(path)
    except OSError:
        return False
    return True


def point_link(link: pathlib.Path, root: str) -> None:
    """リンク link を、フォルダ root を指すように張り替える（無ければ作る）。"""
    tmp = link.with_name(f"current.{os.getpid()}.tmp")
    if os.path.lexists(tmp):
        os.unlink(tmp)
    if sys.platform == "win32":
        import _winapi   # ジャンクションを張る口は、公開の os には無い（2027-01-01 に Python 3.14 で見た）
        _winapi.CreateJunction(os.path.abspath(root), str(tmp))
        try:
            # フォルダへのリンクは、os.replace で置き換えられない。消してから名前を替えるので、間の一瞬だけリンクが無い（その回の表示が
            # 出ないだけで、次の描画で戻る）
            link.unlink(missing_ok=True)
            os.rename(tmp, link)
        except OSError:
            os.unlink(tmp)
            if not os.path.samefile(link, root):   # 同時に始まったほかの会話のフックが、先に同じ先へ張り替えたのなら済んでいる
                raise
    else:
        os.symlink(root, tmp)
        os.replace(tmp, link)


def setup_one(config_dir: str) -> tuple[bool, str]:
    """(済んだか, 言うこと)。"""
    root = installed_root(config_dir)
    if root is None:
        return False, f"{config_dir}: {PLUGIN_ID} が user の範囲で入っていない。CLAUDE_CONFIG_DIR={config_dir} claude plugin install {PLUGIN_ID} を打ってから、もう一度打つ"
    link = data_link(config_dir)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(link) and not is_link(link):
        return False, f"{config_dir}: {link} がリンクでない（フォルダかファイル）。中を確かめて退けてから、もう一度打つ"
    if os.path.realpath(link) != os.path.realpath(root):
        point_link(link, root)
    path = settings_path(config_dir)
    try:
        text, settings = read_settings(path)
    except ValueError as e:
        return False, f"{e}。直してから、もう一度打つ"
    line, command = settings.get("statusLine"), command_for(config_dir)
    want = {**(line if isinstance(line, dict) else {}), "type": "command", "command": command}
    want.setdefault("refreshInterval", 30)   # 裏の処理の数は会話が黙っている間にも替わる。印を消すのが遅れないように時計でも描き直す
    if line == want:
        return True, f"{config_dir}: statusLine は前から tiers の statusline を指している"
    saved = backup(path) if text is not None else None
    write_file(path, json.dumps({**settings, "statusLine": want}, ensure_ascii=False, indent=2) + "\n")
    return True, f"{config_dir}: statusLine を {command} にした" + (f"（前の物は {saved}）" if saved else "")


def account_dirs(given: list[str], env: Mapping[str, str]) -> list[str]:
    """--config-dir で渡された設定のフォルダ（重複を除く）。省けば CLAUDE_CONFIG_DIR か ~/.claude。"""
    return list(dict.fromkeys(given)) or [env.get("CLAUDE_CONFIG_DIR") or "~/.claude"]


def report(results: list[tuple[bool, str]], stdout: typing.TextIO, stderr: typing.TextIO) -> int:
    """(成否, 文) の並びを出して終了コードを返す。できなかった物は stderr にも出す（statusline.sh は裏で打つ refresh の stderr だけをエラーの記録に残す）。"""
    for ok, said in results:
        print(said if ok else f"できなかった: {said}", file=stdout if ok else stderr)
    return 0 if all(ok for ok, _ in results) else 1


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tiers-statusline", description="tiers の statusline と herdr の判定ルールの上書きを入れて保つ")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="アカウントごとに statusLine を書き、herdr の上書きを作る")
    s.add_argument("--config-dir", action="append", default=[], metavar="フォルダ",
                   help="アカウントの Claude Code の設定のフォルダ（繰り返して複数。省けば CLAUDE_CONFIG_DIR か ~/.claude）")
    sub.add_parser("refresh", help="herdr の上書きを作り直す（tiers の物でなければ触らない）")
    li = sub.add_parser("link", help="今の版を指すリンクを張り替える（プラグインのフックが呼ぶ）")
    li.add_argument("data", metavar="データのフォルダ")
    li.add_argument("root", metavar="今の版のフォルダ")
    return ap


def main(argv: list[str] | None = None, stdout: typing.TextIO | None = None, env: Mapping[str, str] | None = None,
         stderr: typing.TextIO | None = None, windows: bool = os.name == "nt") -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    env = os.environ if env is None else env
    try:
        a = _parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if a.cmd == "link":
        point_link(pathlib.Path(a.data, "current"), a.root)
        return 0
    if a.cmd == "setup" and windows and shutil.which("jq") is None:
        # macOS と Linux と違い、Windows に jq は付いてこない。無いまま statusLine を書くと、何も出ない行になる
        print("できなかった: jq が PATH に無い（statusline.sh が使う）。winget install jqlang.jq で入れ、端末を開き直してから、もう一度打つ", file=stderr)
        return 1
    results = []
    if a.cmd == "setup":
        results += [setup_one(d) for d in account_dirs(a.config_dir, env)]
    results.append(refresh(env, force=a.cmd == "setup"))
    return report(results, stdout, stderr)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main())
