"""借りるか買うかの判断の部品（rent-or-buy プラグインの bin/rent-or-buy）への口。

keepalive をあと何本送るか・いつ送るかと、compact を打つかを、部品に JSON を渡して決める（設計は
docs/specs/2026-10-24-rent-or-buy-design.md。つなぎ方は 6）。計算は部品が持ち、ここは呼んで JSON を読むだけ。
部品は works-dispatch の依存にしない（入れていなくても今の決まった数で動く。費用の最適化で、止めるゲートではない）。
置き場は、リポジトリの checkout の隣（試験・開発）か、このプラグインと同じ入れた物の控えの、同じマーケットプレイスの rent-or-buy。
見つからない・0 以外で終わった・出力が読めないときは、訳を返し、呼んだ側は今の決まった数で動く。
"""

import json
import os
import pathlib
import subprocess
import sys

from ports import chat, chat_talk

NAME = "rent-or-buy"


def _plugin_root(here=None):
    return pathlib.Path(here or __file__).resolve().parent.parent


def locate(here=None):
    """部品の入口のパス（無ければ None）。探す順:
    1. リポジトリの checkout の隣の rent-or-buy/bin/rent-or-buy（試験・開発）
    2. このプラグインの置き場（<設定のフォルダ>/plugins/cache/<マーケット>/<プラグイン>/<版>）の入れた物の控えの、同じマーケットの
       rent-or-buy の置き場の bin/rent-or-buy（アカウント全体に入れた物〔scope が user〕を先にする）"""
    root = _plugin_root(here)
    sibling = root.parent / NAME / "bin" / NAME
    if sibling.is_file():
        return str(sibling)
    parts = root.parts
    if len(parts) < 5 or parts[-4] != "cache":
        return None
    record = pathlib.Path(*parts[:-4]) / chat_talk.PLUGINS_FILE
    try:
        entries = (json.loads(record.read_text(encoding="utf-8")).get("plugins") or {}).get(f"{NAME}@{parts[-3]}") or []
    except (OSError, ValueError, AttributeError):
        return None
    entries = [e for e in (entries if isinstance(entries, list) else [entries]) if isinstance(e, dict) and e.get("installPath")]
    for e in sorted(entries, key=lambda e: e.get("scope") != "user"):
        there = pathlib.Path(e["installPath"]) / "bin" / NAME
        if there.is_file():
            return str(there)
    return None


def missing_note(here=None):
    """部品が見つからないときの --check の注記の 1 行（見つかれば None）。止めない（部品は依存でなく、無ければ決まった数で動く）。
    入れるコマンドのマーケットは、このプラグインの置き場（<設定のフォルダ>/plugins/cache/<マーケット>/…）から読む。"""
    if locate(here):
        return None
    parts = _plugin_root(here).parts
    market = parts[-3] if len(parts) >= 5 and parts[-4] == "cache" else "<works-dispatch を入れたマーケットプレイス>"
    return (f"借りるか買うかの部品（{NAME}）が見つからない。keepalive と compact は決まった数で動く"
            f"（入れるなら {chat.COMMAND} plugin install {NAME}@{market}。開いている会話では /reload-plugins を打つ）")


def _run(args, stdin, here, runner, env, lines=False):
    """部品を args で起動した出力。(読んだ値, None) か (None, 訳)。lines なら出力を JSON Lines の行の並びに読む。"""
    entry = locate(here)
    if entry is None:
        return None, f"借りるか買うかの部品（{NAME}）が入っていない"
    try:
        p = runner([sys.executable, entry] + args, input=stdin, capture_output=True, text=True, encoding="utf-8",
                   errors="replace", env=dict(os.environ if env is None else env))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return None, f"{NAME} を起動できない（{type(e).__name__}: {e}）"
    try:
        got = [json.loads(x) for x in (p.stdout or "").splitlines() if x.strip()] if lines else json.loads(p.stdout)
    except (TypeError, ValueError):
        return None, f"{NAME} の出力が JSON でない（終了コード {p.returncode}）: {(p.stdout or p.stderr or '').strip()[:200]}"
    if lines:
        return (got, None) if p.returncode == 0 else (None, f"{NAME} が答えなかった（終了コード {p.returncode}）")
    if not isinstance(got, dict):
        return None, f"{NAME} の出力が表でない（終了コード {p.returncode}）"
    if p.returncode != 0 or got.get("error"):
        return None, f"{NAME} が答えなかった（終了コード {p.returncode}、{got.get('error')}: {str(got.get('why') or '')[:200]}）"
    return got, None


def ask(scene, facts, transcript=None, here=None, runner=subprocess.run, env=None):
    """部品の場面（keepalive か compact）に facts を渡した答え。(答えの dict, None) か、答えられなければ (None, 訳)。
    transcript は会話の記録のファイル（部品がモデル・文脈の量・最後の要求の時刻などを読む）。"""
    got, why = _run([scene] + (["--transcript", transcript] if transcript else []), json.dumps(facts, ensure_ascii=False),
                    here, runner, env)
    if got is None:
        return None, why
    if got.get("action") not in ("rent", "buy"):
        return None, f"{NAME} の答えの action が rent・buy のどちらでもない（{got.get('action')!r}）"
    return got, None


def prices(model, here=None, runner=subprocess.run, env=None):
    """モデルの単価（部品の prices の答え。rates に input・write_5m・write_1h・read・output の 1 トークンの額）。(答え, None) か (None, 訳)。"""
    return _run(["prices", model], "", here, runner, env)


def records(since=None, until=None, here=None, runner=subprocess.run, env=None):
    """部品の判断の記録の行（since ≤ ts < until。時刻は ISO 8601 の日時の字で、部品が日時として比べる）。(行の並び, None) か (None, 訳)。"""
    args = ["records"] + (["--since", since] if since else []) + (["--until", until] if until else [])
    return _run(args, "", here, runner, env, lines=True)


def outcome(items, here=None, runner=subprocess.run, env=None):
    """判断の鍵に結果の行を足す（items は key・paid・alternative・detail の表の並び。結果の在る鍵は部品が飛ばす）。
    ({"recorded", "duplicates"}, None) か (None, 訳)。"""
    return _run(["outcome"], json.dumps({"outcomes": list(items)}, ensure_ascii=False), here, runner, env)
