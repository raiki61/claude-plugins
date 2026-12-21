"""arsenal（Archon の上で AI のワークフローを動かすプラグイン）の実行の記録への口。

人にレビューを頼む前の見直しの記録（selfreview.py）と、重いレビューの起動を止めるフック（reviewlaunch_hook.py）が、部署の作業場の
プロジェクトの終わった実行を読むのに使う。起動は arsenal が
自分の plugin.json の metadata.launchers に宣言した起動スクリプトを通す（arsenal の決まりで、Archon を直に打たない。宣言は
launch-auth が認証を足す先を決めるのと同じ物）。実行の一覧は Archon の `workflow runs --json` の runs（1 件ずつ id・workflow_name・
status・checkout_baseline.commit〔実行が見た commit〕・metadata.inputs〔起動の --input の値〕を持つ。2026-12-15 に arsenal 74eac3c・ARCHON_VERSION の版で、
metadata.inputs は 2026-12-21 に arsenal 19edf50 の版で確かめた）。
プロジェクトは打った場所（cwd）で決まるので、部署の作業場で打つ。実行の一覧を読むのに Claude の認証は要らない。
"""

import json
import os
import subprocess

import installed

NAME = "arsenal"
RUNS_LIMIT = 200   # 読む実行の数（新しい順）。プロジェクトの実行には deep-review の外も混ざるので広めに取る


class ArsenalError(Exception):
    pass


def launcher(folder):
    """folder（この会話のアカウントの設定のフォルダ）の入れた物の控えから arsenal の置き場を引き、宣言された起動スクリプトを打つ argv の頭
    （[プログラム, スクリプトの絶対パス]）。引けなければ ArsenalError。"""
    record = os.path.join(os.path.expanduser(folder), "plugins", installed.RECORD)
    try:
        with open(record, encoding="utf-8") as f:
            keys = [k for k in (json.load(f).get("plugins") or {}) if k.split("@")[0] == NAME]
        roots = [e["installPath"] for k in keys for e in installed.entries_of(record, k)]
    except (OSError, ValueError, AttributeError) as e:
        raise ArsenalError(f"入れた物の控え {record} を読めないので、{NAME} の置き場が分からない（{e}）") from e
    found = next((x for x in map(_declared, roots) if x), None)
    if found:
        return found
    raise ArsenalError(f"{NAME} のプラグインが {record} に入っていないか、起動スクリプトの宣言（plugin.json の metadata.launchers）が"
                       f"読めない。{NAME} のプラグインを入れる（入れ方は {NAME} の README の「必要なもの」）")


def _declared(root):
    """root（arsenal の置き場）の plugin.json が宣言した最初の起動スクリプトの argv の頭。読めない・宣言が無ければ None（次の置き場を見る）。"""
    try:
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            decl = ((json.load(f).get("metadata") or {}).get("launchers") or [])[0]
        return [decl["program"], os.path.join(root, decl["script"])]
    except (OSError, ValueError, AttributeError, IndexError, KeyError, TypeError):
        return None


def completed_runs(path, folder, run=subprocess.run):
    """path（部署の作業場）のプロジェクトの、終わった実行の並び（新しい順。各々 Archon の実行の記録の dict）。読めなければ ArsenalError。"""
    argv = [*launcher(folder), "workflow", "runs", "--json", "--status", "completed", "--limit", str(RUNS_LIMIT)]
    try:
        p = run(argv, cwd=path, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise ArsenalError(f"{NAME} の実行の一覧を読めない（{e}）") from e
    try:
        got = json.loads(p.stdout).get("runs") if p.returncode == 0 else None
    except (ValueError, AttributeError):
        got = None
    if not isinstance(got, list):
        tail = (p.stderr or p.stdout or "").strip().splitlines()[-3:]
        raise ArsenalError(f"{NAME} の実行の一覧を読めない（終わりの値 {p.returncode}: {' / '.join(tail)}）")
    return [r for r in got if isinstance(r, dict)]


def commit_of(record):
    """実行の記録が見た commit（checkout_baseline.commit）。無ければ None。"""
    base = record.get("checkout_baseline")
    return base.get("commit") if isinstance(base, dict) else None


def read_change(record):
    """実行がブランチの変更を見たか。偽はファイルを丸ごと見た実行（起動の --input paths=<パス> を付けた物。arsenal の deep-review と
    review-docs の定義の description）。"""
    meta = record.get("metadata")
    inputs = meta.get("inputs") if isinstance(meta, dict) else None
    paths = inputs.get("paths") if isinstance(inputs, dict) else None
    return not (isinstance(paths, str) and paths.strip())
