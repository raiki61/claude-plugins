#!/usr/bin/env python3
"""herdr のタブバーが呼ぶ、版に依らない入口。limits.py herdr-config が、使用率の控えの置き場（limits_dir）に limits-entry.py として
写す（Python を選ぶ hooks/run-python.sh と、その本体の hooks/vendor/pick-python.sh も、同じ並びで同じ所に写す）。

プラグインの置き場は版ごとのフォルダ（<設定のフォルダ>/plugins/cache/<マーケット>/works-dispatch/<版>/）で、プラグインを上げると
前の版のフォルダには .orphaned_at が付き、Claude Code が 14 日で消す。タブバーの行が版のフォルダの limits.py を直に指すと、上げた
後も前の版を呼び続け、消えた日から表示が出なくなる（2026-10-18 に、.orphaned_at の付いた 0.1.3 を呼び続けていた）。

この入口は起動のたびに、アカウントの写し（--accounts）の各アカウントの設定のフォルダの plugins/installed_plugins.json から
works-dispatch の入った場所（installPath）を読み、在って .orphaned_at の付いていない場所の dispatch/limits.py を、同じ引数で
起動する（user の scope を先にする。rbenv・asdf の shim と同じ形）。
表示（show）は、見つからない・limits.py が落ちたときも、「<アカウント> 表示できない」を出して 0 で終わる。herdr は失敗か空の出力の行を
消すので、0 以外で終わるとアカウントが黙って抜けて見える（https://herdr.dev/docs/configuration/ ）。訳は標準エラーに出し、
写しの隣の show-failed-<アカウント>.json（SHOW_FAILED。--check と --tree が読む）に残す。出せたら消す。

タブバーから呼ぶ道なので 3.9 の文法で書き、プラグインのほかのファイルを import しない（写した先で動く）。
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from accounttypes import InstallEntry

PLUGIN = "works-dispatch@"
ORPHANED = ".orphaned_at"
SHOW_FAILED = "show-failed-{}.json"   # 表示できなかった {at, reason}（取り直しの失敗の控え probe-failed-* と同じ形）


def config_dirs(snapshot: str, env: Mapping[str, str] = os.environ) -> list[str]:
    """写しのアカウントの設定のフォルダの並び（書いていないアカウントは CLAUDE_CONFIG_DIR、無ければ ~/.claude）。"""
    with open(snapshot, encoding="utf-8") as f:
        accounts = json.load(f).get("accounts") or []
    default = env.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    dirs = [a.get("config_dir") or default for a in accounts if isinstance(a, dict)] or [default]
    return list(dict.fromkeys(os.path.expanduser(d) for d in dirs))


def installed_plugins(config_dir: str) -> typing.Any:
    """その設定のフォルダの入れた物の控え（installed_plugins.json）の plugins。読めなければ None。"""
    try:
        with open(os.path.join(config_dir, "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            return json.load(f).get("plugins") or {}
    except (OSError, ValueError, AttributeError):
        return None


def install_paths(config_dir: str) -> list[str]:
    """その設定のフォルダに works-dispatch の入った場所の並び（user の scope が先）。読めなければ空。"""
    plugins = installed_plugins(config_dir)
    if plugins is None:
        return []
    entries: list[InstallEntry] = []
    for name, got in plugins.items():
        if name.startswith(PLUGIN):
            # isinstance と installPath の有無を確かめた項目を、読む形として扱う
            entries += [typing.cast("InstallEntry", e) for e in (got if isinstance(got, list) else [got]) if isinstance(e, dict) and e.get("installPath")]
    return [e["installPath"] for e in sorted(entries, key=lambda e: e.get("scope") != "user")]


def gone_installs(config_dir: str) -> list[tuple[str, str, str]]:
    """その設定のフォルダの入れた物の控えのうち、置き場（installPath）が無い項目の (プラグイン, 範囲, 置き場) の並び（どのプラグインも見る）。
    project の範囲の項目は、そのプロジェクトで開き直すまで控えに残り、どの項目が効くかが分からなくなる。"""
    plugins = installed_plugins(config_dir)
    if plugins is None:
        return []
    out = []
    for name, got in plugins.items() if isinstance(plugins, dict) else ():
        for e in got if isinstance(got, list) else [got]:
            if isinstance(e, dict) and isinstance(e.get("installPath"), str) and not os.path.isdir(e["installPath"]):
                out.append((name, e.get("scope") or "?", e["installPath"]))
    return out


def target(snapshot: str, env: Mapping[str, str] = os.environ) -> str | None:
    """起動する limits.py。見つからなければ None。"""
    for d in config_dirs(snapshot, env):
        for root in install_paths(d):
            script = pathlib.Path(root) / "dispatch" / "limits.py"
            if script.is_file() and not (pathlib.Path(root) / ORPHANED).exists():
                return str(script)
    return None


def main(argv: list[str], env: Mapping[str, str] = os.environ) -> int:
    snapshot = argv[argv.index("--accounts") + 1] if "--accounts" in argv[:-1] else None
    try:
        script = target(snapshot, env) if snapshot else None
    except (OSError, ValueError, AttributeError, TypeError) as e:
        script, why = None, f"アカウントの写し {snapshot} が読めない（{e}）"
    else:
        why = "--accounts が無い" if not snapshot else "入っている works-dispatch の limits.py が見つからない"
    why = "" if script else f"{why}（limits.py herdr-config を打ち直す）"
    if "show" in argv[:-1]:
        return _show(script, argv, why, snapshot)
    if script:
        return subprocess.call([sys.executable, script] + argv)
    print(f"works-dispatch: {why}", file=sys.stderr)
    return 1


def _show(script: str | None, argv: list[str], why: str, snapshot: str | None) -> int:
    """表示の 1 行を必ず出して 0 で終わる。script（無ければ None。訳は why）が落ちたか何も出さなければ、代わりの字を出して訳を控えに残す。"""
    name, out = argv[argv.index("show") + 1], ""
    if script:
        try:
            p = subprocess.run([sys.executable, script] + argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
            out = p.stdout.strip() if p.returncode == 0 else ""
            why = f"{script} が終了の値 {p.returncode} で終わり、表示の行を出さなかった: {p.stderr.strip()[-300:]}"
        except OSError as e:
            why = f"{script} を起動できない（{e}）"
    _remember(snapshot, name, None if out else why)
    if not out:
        print(f"works-dispatch: {why}", file=sys.stderr)
    print(out or f"{name} 表示できない")
    return 0


def _remember(snapshot: str | None, name: str, why: str | None) -> None:
    """表示できなかった訳 why を控え（SHOW_FAILED）に書く。None なら控えを消す。書けなくても、表示は止めない。"""
    if not snapshot:
        return
    path = pathlib.Path(snapshot).with_name(SHOW_FAILED.format(name))
    try:
        if why is None:
            if path.exists():
                path.unlink()
            return
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"at": time.time(), "reason": why}, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        print(f"works-dispatch: 表示の失敗の控えを書けない（{e}）", file=sys.stderr)


if __name__ == "__main__":
    # Windows の既定の標準出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
