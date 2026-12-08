"""dispatch の設定（TOML）を読む。持ち主の環境の値（アカウント・起動のコマンド・置き場）はここから入り、コードには書かない（設計書 D6）。

置き場は、引数 → 環境変数 WORKS_DISPATCH_CONFIG → ~/.config/works-dispatch/dispatch.toml の順。形は設計書のセクション 5。
知らない鍵（書き間違いなど）と外した鍵（前の版の clone_root・task_cwd）は、止めずに注記（Config.notes）を出して読み飛ばす。
読む鍵と外した鍵の一覧は known_keys.CONFIG・CONFIG_RETIRED。
アカウントを書かなければ、`claude` 1 つだけのアカウントとして扱う（D7。普通の利用者の環境でもそのまま動く）。
[[repos]] は PR を開く回（pick_repo）にだけ要る。部署の回（--task・--ask・--land・--tree）は、代表の clone の場所から会社を決め
（repo_at）、設定の [[repos]] は gh_user・copy_files などを上書きしたいときだけ書く。second_prompt_file も PR を開く回だけの物で、
書かなければ 2 ターン目の文は空（PR を開く回は始める前の確かめが止める）。
"""

import os
import tomllib

import known_keys
from ports import chat
from vendor import claude_auth
from vendor import multi_account
from typing import NamedTuple

DEFAULT_PATH = "~/.config/works-dispatch/dispatch.toml"
ENV = "WORKS_DISPATCH_CONFIG"
# アカウントの一覧と選び方の値は、複数アカウントの部品（vendor/multi_account.py。正本はリポジトリ直下の multi-account/）に在る。
# ここからも同じ名前で読めるようにする
DEFAULT_LIMIT = multi_account.DEFAULT_LIMIT
DEFAULT_LIMITS_DIR = multi_account.DEFAULT_LIMITS_DIR
DEFAULT_EARLY_PERCENT = multi_account.DEFAULT_EARLY_PERCENT
DEFAULT_EARLY_RESET_HOURS = multi_account.DEFAULT_EARLY_RESET_HOURS
DEFAULT_HOURS_MARGIN_MINUTES = multi_account.DEFAULT_HOURS_MARGIN_MINUTES
HOURS_FORM = multi_account.HOURS_FORM
HOURS_EXAMPLE = multi_account.HOURS_EXAMPLE
Hours = multi_account.Hours
Account = multi_account.Account
zone_of = multi_account.zone_of
parse_hours = multi_account.parse_hours


class ConfigError(Exception):
    """設定が読めない・形が違う。足りない物を全部 1 つの文にして持つ。"""


class Repo(NamedTuple):
    repo: str  # OWNER/NAME
    second_prompt: str  # 2 ターン目の文（second_prompt_file の中身）
    source: str  # 元の clone。ブランチごとの worktree はここから作る（置き場は herdr の worktrees.directory）
    copy_files: tuple[str, ...] = ()  # git が追わないローカルだけのファイル（リポジトリの中の相対パス）
    copy_from: str | None = None  # copy_files を写す元のフォルダ。None は元の clone
    gh_user: str | None = None  # このリポジトリを読む gh のアカウント。None はその人の今の設定（有効なアカウントか GH_TOKEN）


class Config(NamedTuple):
    limit_percent: int
    limits_dir: str
    accounts: tuple[Account, ...]
    repos: tuple[Repo, ...]
    notes: tuple[str, ...] = ()  # 止めはしないが、書いた人に伝える事（外した鍵が書かれているなど）
    early_percent: int = DEFAULT_EARLY_PERCENT
    early_reset_hours: float = DEFAULT_EARLY_RESET_HOURS
    hours_margin_minutes: float = DEFAULT_HOURS_MARGIN_MINUTES


def _path(v):
    return os.path.expanduser(v)


def _str(d, key, where, problems):
    v = d.get(key)
    if not isinstance(v, str) or not v:
        problems.append(f"{where}: {key} が文字列で無い")
        return None
    return v


def _odd(table, d, where):
    """設定の表 d の、知らない鍵と外した鍵の注記（止めない。前の版の鍵が残っていても動く）。"""
    return [known_keys.say(where, k, g) for k, g in known_keys.odd(table, d, known_keys.CONFIG, known_keys.CONFIG_RETIRED)]


def path_of(path=None, env=os.environ):
    """設定のファイルの場所。引数 → 環境変数 WORKS_DISPATCH_CONFIG → 既定の順。"""
    return _path(path or env.get(ENV) or DEFAULT_PATH)


def _read_raw(path, missing_ok):
    """設定のファイルを TOML の表として読む。無いとき missing_ok なら空の表、そうでなければ ConfigError。"""
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        if missing_ok:
            return {}
        raise ConfigError(f"設定のファイルが無い: {path}（python3 dispatch.py --init --repo OWNER/NAME --source <代表の clone> で下書きを作る）")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"設定のファイルを TOML として読めない: {path}（{e}）")


def _second_prompt(r, where, problems):
    """repo の表 r の second_prompt_file の中身。無い・読めないときは空の文字列（読めない訳は problems に足す）。"""
    pfile = r.get("second_prompt_file")
    if pfile is not None and not (isinstance(pfile, str) and pfile):
        problems.append(f"{where}: second_prompt_file が文字列で無い")
    elif pfile:
        try:
            with open(_path(pfile), encoding="utf-8") as f:
                return f.read()
        except OSError as e:
            problems.append(f"{where}: second_prompt_file を読めない: {_path(pfile)}（{e.strerror}）")
    return ""


def _repo(i, r, path, problems, notes):
    """[[repos]] の i 番目の表 r から Repo。表で無ければ None（訳は problems に、知らない鍵の注記は notes に足す）。"""
    where = f"repos[{i}]"
    if not isinstance(r, dict):
        problems.append(f"{where} が表で無い")
        return None
    name = _str(r, "repo", where, problems)
    notes += _odd("repos", r, f"{path}: {where}（{name}）")
    prompt = _second_prompt(r, where, problems)
    source = _str(r, "source", where, problems)
    copy = r.get("copy_files", [])
    if not isinstance(copy, list) or not all(isinstance(c, str) for c in copy):
        problems.append(f"{where}: copy_files が文字列の並びで無い")
        copy = []
    copy_from = r.get("copy_from")
    if copy_from is not None and not isinstance(copy_from, str):
        problems.append(f"{where}: copy_from が文字列で無い")
        copy_from = None
    gh_user = r.get("gh_user")
    if gh_user is not None and not isinstance(gh_user, str):
        problems.append(f"{where}: gh_user が文字列で無い")
        gh_user = None
    return Repo(name, prompt, _path(source) if source else None, tuple(copy),
                _path(copy_from) if copy_from else None, gh_user or None)


def load(path=None, env=os.environ, missing_ok=False):
    """missing_ok が真なら、設定のファイルが無いときに、何も書いていない設定（既定の値・アカウント 1 つ・repos 無し）を返す（部署の回）。"""
    path = path_of(path, env)
    raw = _read_raw(path, missing_ok)

    notes = _odd("", raw, path)
    for i, a in enumerate(raw.get("accounts", [])):
        if isinstance(a, dict):
            notes += _odd("accounts", a, f"{path}: accounts[{i}]")
    picked, problems = multi_account.parse_settings(raw)
    accounts = list(picked.accounts)
    if not raw.get("accounts"):
        accounts = [Account("default", chat.COMMAND, None)]

    repos = []
    for i, r in enumerate(raw.get("repos", [])):
        repo = _repo(i, r, path, problems, notes)
        if repo is not None:
            repos.append(repo)
    if problems:
        raise ConfigError(f"設定の形が違う（{path}）: " + "／".join(problems))
    return Config(picked.limit_percent, picked.limits_dir, tuple(accounts), tuple(repos), tuple(notes), picked.early_percent,
                  picked.early_reset_hours, picked.hours_margin_minutes)


def pick_repo(cfg, name):
    """名前（OWNER/NAME）か代表の clone のパスの repo を返す。名前が None なら設定の最初の repo。PR を開く回の選び方。"""
    if not cfg.repos:
        raise ConfigError("設定に [[repos]] が 1 つも無い（PR を開く回には要る。python3 dispatch.py --init --repo OWNER/NAME "
                          "--source <代表の clone> で下書きを作る）")
    if name is None:
        return cfg.repos[0]
    for r in cfg.repos:
        if r.repo == name:
            return r
    for r in cfg.repos:
        if r.source and os.path.realpath(_path(name)) == os.path.realpath(r.source):
            return r
    raise ConfigError(f"設定の repos に {name} が無い（OWNER/NAME か、source に書いた代表の clone のパスで指す）")


def repo_at(cfg, root, origin):
    """代表の clone のルート root の repo。設定の [[repos]] に source がそのルートの物が有ればそれ、無ければそのルートを代表の clone とする
    最小の repo（名前は origin の OWNER/NAME、無ければフォルダの名前。gh_user などは会社の形から読む）。部署の回の選び方。"""
    for r in cfg.repos:
        if r.source and os.path.realpath(r.source) == os.path.realpath(root):
            return r
    return Repo(origin(root) or os.path.basename(os.path.normpath(root)), "", root)


def copy_root(repo):
    """copy_files を写す元のフォルダ。copy_from が無ければ元の clone。"""
    return repo.copy_from or repo.source


def effective_config_dir(account, env=os.environ):
    """そのアカウントの Claude Code の設定のフォルダ。設定に書かなければ、利用者の CLAUDE_CONFIG_DIR、無ければ ~/.claude。

    アカウントを切り替えない人は config_dir を書かない。その人の Claude Code がふだん使うフォルダを、そのまま指す。
    決め方の正本はリポジトリ直下の scripts/claude_auth.py の config_dir で、ここは写し（vendor/claude_auth.py）を呼ぶだけ。
    """
    if account.config_dir:
        return account.config_dir
    return claude_auth.config_dir(env)
