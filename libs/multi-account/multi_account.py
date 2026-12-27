#!/usr/bin/env python3
"""複数のアカウントの Claude Code と gh を使い分ける部品。アカウントの一覧を読み、使用率の控えと使える時間帯から 1 つを選び、
選んだアカウントの設定のフォルダ（CLAUDE_CONFIG_DIR）や gh の鍵（GH_TOKEN）を、子のプロセスの環境にだけ入れて起動する。

ライブラリは隣の multi_account_lib/（設定の読み方・使用率の控え・選び方・gh の鍵）。別のリポジトリへは、このファイルと
multi_account_lib/ を、正本の同じ commit の SHA から写す（設計 docs/design.md の 4）。TOML を読むので Python 3.11 以上が要る。

使い方（設定のファイルは --config か環境変数 MULTI_ACCOUNT_CONFIG。形は README.md）:
  python3 multi_account.py [--config <パス>] rank [--now <Unix 時刻>]   … 全部のアカウントの順を JSON で出す
  python3 multi_account.py [--config <パス>] pick [--json]              … 1 つ選び、名前と起動コマンドと選んだ訳を出す
  python3 multi_account.py [--config <パス>] exec [--account <名前>] -- <コマンド> …
      … 名指したアカウントか選んだアカウントの CLAUDE_CONFIG_DIR を子の環境に入れて <コマンド> を起動する
  python3 multi_account.py gh-exec (--user <gh のアカウント> | --owner <OWNER> | --repo <OWNER/NAME>) [--owners <対応表>] -- <コマンド> …
      … gh のアカウントの鍵を GH_TOKEN として子の環境にだけ入れて <コマンド> を起動する
選べるアカウントが無ければ、終了の値は 1。設定の形が違えば 2。exec と gh-exec は子の終了の値を返す。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import typing

from multi_account_lib import gh, ranking, settings, usage

if typing.TYPE_CHECKING:
    from collections.abc import Mapping

CONFIG_ENV = "CLAUDE_CONFIG_DIR"   # Claude Code の設定のフォルダを指す環境変数
SETTINGS_ENV = "MULTI_ACCOUNT_CONFIG"   # この部品の設定のファイルを指す環境変数
OWNERS_ENV = "MULTI_ACCOUNT_GH_OWNERS"   # gh の OWNER → アカウントの対応表を指す環境変数
DEFAULT_COMMAND = "claude"   # アカウントを書かない設定のときの、起動のコマンド


def config_env(env: Mapping[str, str], config_dir: str | None) -> dict[str, str]:
    """env の写しに、アカウントの設定のフォルダ config_dir を CLAUDE_CONFIG_DIR として入れて返す。config_dir が None なら写しのまま
    （親の CLAUDE_CONFIG_DIR か、無ければ Claude Code の既定の ~/.claude を使う）。env は変えない。"""
    out = dict(env)
    if config_dir:
        out[CONFIG_ENV] = os.path.expanduser(config_dir)
    return out


def load_settings(path: str | None, env: Mapping[str, str] = os.environ) -> tuple[settings.Settings | None, list[str]]:
    """設定のファイル（TOML）を読んで (Settings, 問題の文の並び)。accounts を書かなければ、`claude` 1 つだけのアカウントにする。"""
    import tomllib   # 3.11 から。CLI だけが要る（ライブラリとして読むだけの 3.9 では import しない）
    where = os.path.expanduser(path or env.get(SETTINGS_ENV) or "")
    if not where:
        return None, [f"設定のファイルを --config か環境変数 {SETTINGS_ENV} で指す"]
    try:
        with open(where, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        return None, [f"設定のファイルが無い: {where}"]
    except tomllib.TOMLDecodeError as e:
        return None, [f"設定のファイルを TOML として読めない: {where}（{e}）"]
    s, problems = settings.parse_settings(raw)
    if not s.accounts:
        s = s._replace(accounts=(settings.Account("default", DEFAULT_COMMAND),))
    return s, problems


def _say(msg: object, code: int) -> int:
    """msg を標準エラーに出し、終わりの値 code を返す。"""
    print(msg, file=sys.stderr)
    return code


def _child(cmd: list[str], env: Mapping[str, str]) -> int:
    """子を起動して終了の値を返す。起動できなければ 127。"""
    cmd = cmd[1:] if cmd[:1] == ["--"] else cmd
    if not cmd:
        return _say("起動するコマンドを -- の後に書く", 2)
    try:
        return subprocess.run(cmd, env=env).returncode
    except OSError as e:
        return _say(f"{cmd[0]} を起動できない（{e.strerror}）", 127)


def _parser() -> argparse.ArgumentParser:
    """コマンドの引数の表（rank・pick・exec・gh-exec）。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help=f"設定のファイル（TOML）。省くと環境変数 {SETTINGS_ENV}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rank", help="全部のアカウントの順を JSON で出す")
    p = sub.add_parser("pick", help="1 つ選び、名前と起動コマンドと選んだ訳を出す")
    p.add_argument("--json", action="store_true")
    x = sub.add_parser("exec", help="アカウントの CLAUDE_CONFIG_DIR を子の環境に入れてコマンドを起動する")
    x.add_argument("--account", help="名指すアカウント（省くと選ぶ）")
    g = sub.add_parser("gh-exec", help="gh のアカウントの鍵を子の環境にだけ入れてコマンドを起動する")
    who = g.add_mutually_exclusive_group(required=True)
    for opt in ("--user", "--owner", "--repo"):
        who.add_argument(opt)
    g.add_argument("--owners", help=f"OWNER → アカウントの対応表。省くと環境変数 {OWNERS_ENV}")
    for q in (x, g):
        q.add_argument("rest", nargs=argparse.REMAINDER)
    for q in (r, p, x):
        q.add_argument("--now", type=float, help="時刻を固定する（試験用）。省くと今")
    return ap


def _gh_exec(a: argparse.Namespace, env: Mapping[str, str]) -> int:
    """gh-exec。gh のアカウントの鍵を子の環境にだけ入れて起動し、終わりの値を返す。OWNER が対応表に無ければ、gh の今の設定のまま起動する。"""
    user, owner, table = a.user, a.owner or gh.owner_of(a.repo), a.owners or env.get(OWNERS_ENV)
    if not user:
        if not owner:
            return _say(f"--repo {a.repo} から OWNER を読めない（OWNER/NAME の形で書く）", 2)
        if not table:
            return _say(f"--owner と --repo には、対応表を --owners か環境変数 {OWNERS_ENV} で指す", 2)
        if not os.path.isfile(os.path.expanduser(table)):
            return _say(f"対応表 {table} が無い（--owners か環境変数 {OWNERS_ENV} のパスを確かめる）", 2)
        user = gh.user_for(owner, gh.read_owners(table))
        if not user:
            print(f"対応表に {owner} が無いので、gh の今の設定のまま起動する", file=sys.stderr)
            return _child(a.rest, dict(env))
    try:
        child = gh.gh_env(user, env)
    except gh.TokenError as e:
        return _say(e, 2)
    child.pop("GITHUB_TOKEN", None)   # gh の外のツールが古い鍵を拾わないよう、渡すのは GH_TOKEN だけにする
    return _child(a.rest, child)


def _none_eligible(rows: list[ranking.Row]) -> int:
    """選べるアカウントが無いときの訳を出し、終わりの値を返す。"""
    return _say("選べるアカウントが無い: " + "／".join(f"{x['name']}（{x['reason']}）" for x in rows), 1)


def _rank(a: argparse.Namespace, rows: list[ranking.Row], now: float, env: Mapping[str, str]) -> int:
    """rank。全部のアカウントの順（rows）を JSON で出す。"""
    print(json.dumps({"accounts": rows}, ensure_ascii=False, indent=2))
    return 0


def _pick(a: argparse.Namespace, rows: list[ranking.Row], now: float, env: Mapping[str, str]) -> int:
    """pick。順の頭のアカウントを、選んだ訳と一緒に出す。"""
    if not rows or not rows[0]["eligible"]:
        return _none_eligible(rows)
    head = rows[0]
    why = ranking.why(head, now)
    pick = {"name": head["name"], "command": head["command"], "config_dir": head["config_dir"], "why": why}
    print(json.dumps({"pick": pick, "accounts": rows}, ensure_ascii=False, indent=2) if a.json
          else f"{head['name']}: {head['command']} — {why}")
    return 0


def _exec(a: argparse.Namespace, rows: list[ranking.Row], now: float, env: Mapping[str, str]) -> int:
    """exec。名指したアカウント（省けば順の頭）の CLAUDE_CONFIG_DIR を子の環境に入れて起動し、終わりの値を返す。"""
    if a.account:
        rows = ranking.named(rows, a.account)
        if not rows or rows[0]["name"] != a.account:
            return _say(f"アカウント {a.account} は設定に無い", 2)
        if not rows[0]["eligible"]:
            return _say(f"アカウント {a.account} は選べない（{rows[0]['reason']}）", 1)
    if not rows or not rows[0]["eligible"]:
        return _none_eligible(rows)
    return _child(a.rest, config_env(env, rows[0]["config_dir"]))


def main(argv: list[str] | None = None, env: Mapping[str, str] = os.environ) -> int:
    a = _parser().parse_args(argv)
    if a.cmd == "gh-exec":
        return _gh_exec(a, env)
    s, problems = load_settings(a.config, env)
    if problems:
        return _say("設定の形が違う: " + "／".join(problems), 2)
    assert s is not None   # 問題の文が無ければ、設定は読めている（load_settings）
    now = a.now or time.time()
    rows = ranking.rank(s.accounts, usage.read_usage(s.limits_dir, [x.name for x in s.accounts if x.limits]), s, now)
    return {"rank": _rank, "pick": _pick, "exec": _exec}[a.cmd](a, rows, now, env)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")   # Windows の既定の cp1252 などで日本語を書くと落ちるので UTF-8 に直す
    sys.exit(main())
