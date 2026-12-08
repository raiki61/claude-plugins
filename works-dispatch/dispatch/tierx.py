"""要るツールの段の点検（tiers プラグインの bin/tiers）への口。

works-dispatch の要る段は 2（gh で自分の番の PR を集め、herdr に作業場を開き、アカウントの起動コマンドで Claude Code を起動する）。
点検の中身は tiers が持ち、ここは呼んで JSON を読むだけ。tiers は plugin.json の dependencies で入り、Claude Code が
その bin/ を Bash のツールの PATH に入れる。リポジトリの checkout から走らせるとき（試験・開発）は、隣の tiers/bin/tiers を使う。
依存は claude plugin install のほか /reload-plugins・入れ直し・自動更新では入るが、claude plugin update では入らない
（公式の文書 code.claude.com/docs/en/plugins/dependencies の「Besides claude plugin install」のセクション。2026-10-16 に 2.1.301 で再現）。
なので、無いときは入れるコマンドをそのまま出す。
"""

import json
import os
import pathlib
import subprocess
import sys

NEEDED_TIER = 2
NAME = "tiers"


class TierError(Exception):
    pass


def install_command(here=None):
    """tiers を入れるコマンド。マーケットプレイスの名はこのプラグインの plugin.json の dependencies から読む（決め打ちしない）。"""
    root = pathlib.Path(here or __file__).resolve().parent.parent
    market = "<works-dispatch を入れたマーケットプレイス>"
    try:
        deps = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("dependencies") or []
    except (OSError, ValueError, AttributeError):
        deps = []
    for d in deps:
        if isinstance(d, dict) and d.get("name") == NAME and d.get("marketplace"):
            market = d["marketplace"]
    return f"claude plugin install {NAME}@{market}"


def _recorded(installed):
    """Claude Code の入れた物の控え（<設定のフォルダ>/plugins/installed_plugins.json）が指す tiers の置き場（無い・読めなければ None）。
    installed は <設定のフォルダ>/plugins/cache/<マーケットプレイス>/tiers。"""
    record = installed.parent.parent.parent / "installed_plugins.json"
    try:
        with open(record, encoding="utf-8") as f:
            entries = (json.load(f).get("plugins") or {}).get(f"{NAME}@{installed.parent.name}") or []
    except (OSError, ValueError, AttributeError):
        return None
    # 同じプラグインを user と project の両方に入れていれば、アカウント全体に効く user の物を先にする（installed.py と同じ）
    for e in sorted((e for e in (entries if isinstance(entries, list) else [entries]) if isinstance(e, dict) and e.get("installPath")),
                    key=lambda e: e.get("scope") != "user"):
        if (pathlib.Path(e["installPath"]) / "bin" / NAME).is_file():
            return pathlib.Path(e["installPath"])
    return None


def locate(env, here=None):
    """tiers の入口のパス（無ければ None）。探す順:
    1. PATH の上の、拡張子の無い台本（Claude Code の会話の中では、依存の tiers の bin/ が PATH に入る。Windows の which は拡張子で
       探すので使わない）
    2. リポジトリの checkout の隣の tiers/bin/tiers（試験・開発）
    3. プラグインの置き場の隣（Claude Code が入れたプラグインは <置き場>/<マーケットプレイス>/<名前>/<版>/ に並ぶので、
       works-dispatch の版のフォルダの 2 つ上の tiers/<版>/bin/tiers）。Claude Code の会話の外から --check を打つとき（PATH に
       依存の bin/ が無い）に要る。版の字は commit の SHA で新旧の順が無い（claude-plugins の docs/adr/0078）ので、入れた物の控えが
       指す置き場を選び、控えで決まらなければ置き場のフォルダの時刻がいちばん新しい物を選ぶ"""
    for d in (env.get("PATH") or "").split(os.pathsep):
        p = os.path.join(d, NAME) if d else ""
        if p and os.path.isfile(p):
            return p
    root = pathlib.Path(here or __file__).resolve().parent.parent   # このプラグインのルート
    sibling = root.parent / "tiers" / "bin" / NAME
    if sibling.is_file():
        return str(sibling)
    installed = root.parent.parent / NAME
    if not installed.is_dir():
        return None
    chosen = _recorded(installed)
    if chosen is None:
        found = sorted((d for d in installed.iterdir() if (d / "bin" / NAME).is_file()), key=lambda d: d.stat().st_mtime)
        chosen = found[-1] if found else None
    return str(chosen / "bin" / NAME) if chosen else None


def check(launchers, env=None, runner=subprocess.run, here=None):
    """段 NEEDED_TIER の点検の結果（tiers の --json の dict）。入口が無い・読めない出力は TierError。"""
    env = dict(os.environ if env is None else env)
    entry = locate(env, here)
    if entry is None:
        raise TierError("段の点検の部品（tiers プラグインの bin/tiers）が見つからない。works-dispatch の依存だが、"
                        f"claude plugin update では入らない。シェルで {install_command(here)} を打ち、"
                        "開いている会話では /reload-plugins を打つ")
    argv = [sys.executable, entry, "--tier", str(NEEDED_TIER), "--json"]
    for c in launchers:
        argv += ["--launcher", c]
    p = runner(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    try:
        got = json.loads(p.stdout)
    except (TypeError, ValueError):
        raise TierError(f"段の点検（{entry}）の出力が JSON でない（終了コード {p.returncode}）: {(p.stdout or p.stderr or '').strip()[:200]}")
    if not isinstance(got, dict) or got.get("schema") != 1 or not isinstance(got.get("checks"), list):
        raise TierError(f"段の点検（{entry}）の出力の形が違う（schema 1 を待つ）")
    return got


def problems(result):
    """足りない物ごとに 1 行（入れ方を添える）。"""
    out = []
    for x in result["checks"]:
        if not x.get("ok"):
            fix = " / ".join(x.get("fix") or [])
            out.append(f"段 {x.get('tier')} {x.get('name')}: {x.get('problem')}" + (f"（入れ方（手で）: {fix}）" if fix else ""))
    return out


def report(result):
    """--check に出す行。足りない物ごとに 1 行（problems）と、その下に tiers の案内（guide。tiers 0.2.0 から。無ければ出さない）を
    字下げで並べ、終わりに、同じ案内を人の読む形で出す入口（人のコマンドと会話のコマンド）を 1 行足す。"""
    out = []
    for line, x in zip(problems(result), (x for x in result["checks"] if not x.get("ok"))):
        out.append(f"- {line}")
        out.extend(f"  - {g}" for g in x.get("guide") or [] if isinstance(g, str) and g.strip())
    if out:
        # 会話は /tiers:check を呼べない（tiers は常に載る文脈を 0 にするため disable-model-invocation を付けた）。会話が打てる入口も添える
        out.append(f"詳しい案内は /tiers:check（人が打つ）か tiers --tier {NEEDED_TIER}（会話の Bash のツールで打つ）で見られる")
    return out


GH_TIER = 1   # gh（GitHub の CLI）の段。部署の回（ローカルの git だけで動く）には要らない


def without_gh(result):
    """部署の回だけを確かめるとき（設定に [[repos]] が無い --check）の点検の結果。gh の段（GH_TIER）の足りない物を外し、
    残りで ok を決め直した写しと、外した物の行（注記に出す）。段は小さい段を含むので、段 2 の点検は gh も見るが、部署の回は
    メインブランチの名前をローカルの origin/HEAD から取り、GitHub を読まない。"""
    gone = [x for x in result.get("checks", []) if not x.get("ok") and x.get("tier") == GH_TIER]
    kept = {**result, "checks": [x for x in result.get("checks", []) if x not in gone]}
    kept["ok"] = all(x.get("ok") for x in kept["checks"])
    return kept, problems({**result, "checks": gone})

