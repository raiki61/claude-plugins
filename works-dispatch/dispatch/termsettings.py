"""herdr の設定とアカウントの settings.json を読み、使えない版のこのプラグインを指す所や、作業場の行の $kind の抜けを注記にする。
設定の文字列の読み・注記の組み立てだけを持ち、口の束（Ports）の組み立て（wiring.py）と始める前の確かめは持たない。
herdr の設定の置き場を知ってよい（チェック D9〔tests/fences.py〕の外す所）。
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import tomllib
import typing

from kit import filex
import limits_entry
import limits_tabbar

if typing.TYPE_CHECKING:
    from accounttypes import AccountLike
    from collections.abc import Iterable, Mapping, Sequence
    from _typeshed import StrPath


# タブバーの行とサイドバーのフックが指す、このプラグインのスクリプト。プラグインを更新すると、入った場所（版ごとのフォルダ）が変わる
PLUGIN_SCRIPT = re.compile(r"""[^\s"'=]+[/\\]dispatch[/\\](?:limits|activity)\.py""")
ENTRY_SCRIPT = re.compile(r"""[^\s"'=]+[/\\](?:limits-entry\.py|run-python\.sh)""")   # limits_dir に写した版に依らない入口


def gone_plugin_paths(texts: Sequence[str], installed: Iterable[str] | None = None) -> list[tuple[str, str]]:
    """設定の文字列のなかの、このプラグインのスクリプトを指すパスのうち、使えないもの（重なりは 1 つ）の (パス, 訳) の並び。
    使えないのは、もう無い・版のフォルダに .orphaned_at が付いた（前の版。Claude Code が 14 日で消す）・installed（今入っている
    場所の並び）を渡したとき、版の置き場（plugins/cache/ の下）に在ってそのどれでもない、の 3 つ。"""
    found, seen = [], set()
    roots = {filex.folded(x) for x in installed or ()}
    for text in texts:
        for m in PLUGIN_SCRIPT.findall(text):
            path = os.path.expanduser(m)
            if path in seen:
                continue
            seen.add(path)
            version = pathlib.Path(path).parent.parent
            if not os.path.isfile(path):
                found.append((path, "もう無い"))
            elif (version / limits_entry.ORPHANED).exists():
                found.append((path, f"前の版（{limits_entry.ORPHANED} が付き、Claude Code が消す）"))
            elif roots and version.parent.parent.parent.name == "cache" and filex.folded(str(version)) not in roots:
                found.append((path, "今入っていない版"))
    return found


def herdr_config_path(env: Mapping[str, str], windows: bool = os.name == "nt") -> pathlib.Path:
    """herdr の設定ファイルの場所。herdr 0.9.5 と同じ順で決める（https://github.com/herdrdev/herdr/blob/v0.9.5/src/config/io.rs の config_dir と
    platform_config_dir）: HERDR_CONFIG_PATH（ファイルのパス）、XDG_CONFIG_HOME の下、Windows なら APPDATA の下、USERPROFILE の AppData/Roaming の
    下、どれも無ければ HOME の .config の下。XDG_CONFIG_HOME は Windows でも APPDATA より先に効く。"""
    if env.get("HERDR_CONFIG_PATH"):
        return pathlib.Path(env["HERDR_CONFIG_PATH"])
    base = env.get("XDG_CONFIG_HOME")
    if windows and not base:
        base = env.get("APPDATA") or (os.path.join(env["USERPROFILE"], "AppData", "Roaming") if env.get("USERPROFILE") else None)
    return pathlib.Path(base or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".config")) / "herdr" / "config.toml"


def tab_bar_notes(herdr_toml: StrPath, accounts: Sequence[AccountLike]) -> list[str]:
    """herdr のタブバーに貼った使用率の行（limits.py herdr-config の出す行）が、設定のアカウントとずれている所の注記の並び。行を貼っていなければ
    空（貼るかは人が決める）。行は貼った時の写しなので、後から足したアカウントは、言わないと表示に無いまま気づけない。"""
    try:
        entries = tomllib.loads(pathlib.Path(herdr_toml).read_text(encoding="utf-8"))["ui"]["tab_bar_right"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    shown = limits_tabbar.shown_accounts(entries)
    if not shown:
        return []
    fix = "limits.py herdr-config を打ち、出た行を貼り直す（設定をほかの物が作っているなら、その元を直す）"
    missing = [a.name for a in accounts if a.limits and a.name not in shown]
    notes = [f"herdr のタブバーに、アカウント {'・'.join(missing)} の使用率の行が無い。{fix}"] if missing else []
    line = limits_tabbar.herdr_entries([a for a in accounts if a.limits][:1], "/limits-entry.py", "/accounts.json")[0]   # 秒はどの行も同じ
    want = next(iter(limits_tabbar.shown_accounts(tomllib.loads("x = [" + line + "]")["x"]).values()), {})
    short = {n: "、".join(f"{k} = {got.get(k, 'なし')}（今の版は {v}）" for k, v in want.items() if _shorter(got.get(k), v))
             for n, got in shown.items()}
    if any(short.values()):
        notes.append("herdr のタブバーの使用率の行の打ち切りが、短いか書かれておらず、機械が重いときに行が消える: "
                     + "／".join(f"{n} は {text}" for n, text in short.items() if text) + f"。{fix}")
    return notes


def _shorter(got: object, want: object) -> bool:
    """打ち切りの秒 got が、今の版の want より短いか、書かれていないか。"""
    # want は雛形の行の値で、打ち切りの秒の整数
    return not isinstance(got, int) or got < typing.cast("int", want)


def plugin_notes(herdr_toml: StrPath, config_dirs: Sequence[str], limits_dir: str | None = None, accounts: Sequence[AccountLike] = ()) -> list[str]:
    """herdr の設定とアカウントの settings.json が、使えない版のこのプラグインを指していれば、その注記の並び。入れた物の控えが
    消えた置き場を指していれば、それも足す。設定が指す写した入口（limits-entry.py・run-python.sh）が無ければ、それも足す。limits_dir に写した
    タブバーの入口（limits.py herdr-config）が今の版とずれていれば写し直し、写し直せなかった物を足す。accounts を渡せば、
    タブバーの使用率の行とのずれ（tab_bar_notes）も足す。--check と --tree が出す。"""
    files = [herdr_toml] + [pathlib.Path(d) / "settings.json" for d in config_dirs]
    installed = [x for d in config_dirs for x in limits_entry.install_paths(os.path.expanduser(d))]
    texts = [s for f in files for s in setting_strings(f)]
    notes = [f"herdr の設定かフックが、使えない版のスクリプトを指している: {path}（{why}。プラグインの更新で場所が変わった。"
             "skills/dispatch/references/setup.md の「任意: herdr の見た目を整える」で行を出し直す）"
             for path, why in gone_plugin_paths(texts, installed)]
    lost = sorted({os.path.expanduser(m) for t in texts for m in ENTRY_SCRIPT.findall(t)} - {""})
    notes += [f"herdr の設定が指すタブバーの入口 {p} が無い（消された。limits.py herdr-config を打ち直すと写し直す）"
              for p in lost if not os.path.isfile(p)]
    for d in config_dirs:
        gone = limits_entry.gone_installs(os.path.expanduser(d))
        if gone:
            notes.append(f"{d} の入れたプラグインの控え（plugins/installed_plugins.json）が、消えた置き場を指している: "
                         + "、".join(f"{n}（{s}）" for n, s, _ in gone)
                         + "（どの項目が効くかが分からない。要らなければ CLAUDE_CONFIG_DIR を合わせて claude plugin uninstall <名前> --scope <範囲> を、"
                           "project の範囲はそのフォルダで打つ。tiers --config-dir でも見られる）")
    drift = limits_tabbar.sync_entry(limits_dir) if limits_dir else []   # 違えば写し直す。写し直せなかった物だけ言う
    if drift:
        notes.append(f"{limits_dir} に写したタブバーの入口（{'・'.join(drift)}）が今の版と違い、写し直せなかった（limits.py herdr-config を打ち直す）")
    return notes + tab_bar_notes(herdr_toml, accounts)


def _leaves(value: object) -> list[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [s for v in value for s in _leaves(v)]
    return [value] if isinstance(value, str) else []


def setting_strings(path: StrPath) -> list[str]:
    """設定のファイル（.json か .toml）の中の文字列を、書くときのエスケープ（\\ など）を解いて返す。
    その形で読めなければ中身をそのまま 1 つ、ファイルが無ければ空。"""
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        return _leaves(json.loads(text) if str(path).endswith(".json") else tomllib.loads(text))
    except ValueError:
        return [text]


# herdr の設定に足す作業場の行（$kind に部署の席の見え方を出す。herdr の既定の行〔state_icon・workspace と branch・git_status〕に足した形）
SPACES_ROWS = ('[ui.sidebar.spaces]\n'
               'rows = [\n'
               '  ["state_icon", "workspace", { token = "$kind" }],\n'
               '  ["branch", "git_status"],\n'
               ']')


def spaces_show_kind(path: StrPath) -> bool:
    """herdr の設定（config.toml）の作業場の行（[ui.sidebar.spaces] の rows）に $kind が在るか。字のまま（"$kind"）でも
    表（{ token = "$kind" }）でもよい。ファイルが無い・読めないときも無いとする。"""
    try:
        rows = tomllib.loads(pathlib.Path(path).read_text(encoding="utf-8"))["ui"]["sidebar"]["spaces"]["rows"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    cells = [c for row in rows if isinstance(row, list) for c in row] if isinstance(rows, list) else []
    return any((c.get("token") if isinstance(c, dict) else c) == "$kind" for c in cells)


def setting_notes(env: Mapping[str, str], config_dirs: Sequence[str], limits_dir: str | None = None, accounts: Sequence[AccountLike] = ()) -> list[str]:
    """端末の口の設定とアカウントの settings.json の注記（plugin_notes）。端末の口の設定の場所は env から決める。--tree が出す。"""
    return plugin_notes(herdr_config_path(env), config_dirs, limits_dir, accounts)
