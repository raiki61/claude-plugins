"""借りるか買うかの判断の部品（rent-or-buy プラグインの bin/rent-or-buy）への口。

keepalive をあと何本送るか・いつ送るかと、compact を打つかを、部品に JSON を渡して決める（設計は
docs/specs/2026-10-24-rent-or-buy-design.md。つなぎ方は 6）。計算は部品が持ち、ここは呼んで JSON を読むだけ。
部品は works-dispatch の依存にしない（入れていなくても今の決まった数で動く。費用の最適化で、止めるゲートではない）。
置き場は、リポジトリの checkout の隣（試験・開発）か、このプラグインと同じ入れた物の控えの、同じマーケットプレイスの rent-or-buy。
見つからない・0 以外で終わった・出力が読めないときは、訳を返し、呼んだ側は今の決まった数で動く。
"""

import dataclasses
import json
import os
import pathlib
import subprocess
import sys
import typing

import installed
from ports import chat

NAME = "rent-or-buy"


def _plugin_root(here=None):
    return pathlib.Path(here or __file__).resolve().parent.parent


def locate(here=None):
    """部品の入口のパス（無ければ None）。探す順は installed.plugin_bin（リポジトリの checkout の隣、次にこのプラグインと同じ
    マーケットの入れた物の控え）。tierx と違い、控えに無い置き場をフォルダの時刻で拾わない: 部品は依存でなく、無ければ決まった数で
    動くので、外した後に残る前の版（Claude Code は置き場を消すまで残す）を使う訳が無い。tiers は依存で、無いと --check が止まる。"""
    return installed.plugin_bin(NAME, _plugin_root(here))


def missing_note(here=None):
    """部品が見つからないときの --check の注記の 1 行（見つかれば None）。止めない（部品は依存でなく、無ければ決まった数で動く）。
    入れるコマンドのマーケットは、このプラグインの置き場（<設定のフォルダ>/plugins/cache/<マーケット>/…）から読む。"""
    if locate(here):
        return None
    parts = _plugin_root(here).parts
    market = parts[-3] if len(parts) >= 5 and parts[-4] == "cache" else "<works-dispatch を入れたマーケットプレイス>"
    return (f"借りるか買うかの部品（{NAME}）が見つからない。keepalive と compact は決まった数で動く"
            f"（入れるなら {chat.COMMAND} plugin install {NAME}@{market}。開いている会話では /reload-plugins を打つ）")


@dataclasses.dataclass(frozen=True)
class Launch:
    """部品の起動の仕方。here は部品を探す起点（省けばこのファイル）、runner は起動する関数、env は部品の環境（省けばこの処理の物）。
    どの場面に聞くときも同じで、替えるのは試験だけ。"""
    here: str = None
    runner: typing.Callable = subprocess.run
    env: dict = None


def _run(args, stdin, launch, lines=False):
    """部品を args で、launch（Launch）の仕方で起動した出力。(読んだ値, None) か (None, 訳)。lines なら出力を JSON Lines の行の並びに読む。"""
    entry = locate(launch.here)
    if entry is None:
        return None, f"借りるか買うかの部品（{NAME}）が入っていない"
    try:
        p = launch.runner([sys.executable, entry] + args, input=stdin, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=dict(os.environ if launch.env is None else launch.env))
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


def ask(scene, facts, transcript=None, launch=Launch()):
    """部品の場面（keepalive か compact）に facts を渡した答え。(答えの dict, None) か、答えられなければ (None, 訳)。
    transcript は会話の記録のファイル（部品がモデル・文脈の量・最後の要求の時刻などを読む）。"""
    got, why = _run([scene] + (["--transcript", transcript] if transcript else []), json.dumps(facts, ensure_ascii=False), launch)
    if got is None:
        return None, why
    if got.get("action") not in ("rent", "buy"):
        return None, f"{NAME} の答えの action が rent・buy のどちらでもない（{got.get('action')!r}）"
    return got, None


def prices(model, launch=Launch()):
    """モデルの単価（部品の prices の答え。rates に input・write_5m・write_1h・read・output の 1 トークンの額）。(答え, None) か (None, 訳)。"""
    return _run(["prices", model], "", launch)


def records(since=None, until=None, launch=Launch()):
    """部品の判断の記録の行（since ≤ ts < until。時刻は ISO 8601 の日時の字で、部品が日時として比べる）。(行の並び, None) か (None, 訳)。"""
    args = ["records"] + (["--since", since] if since else []) + (["--until", until] if until else [])
    return _run(args, "", launch, lines=True)


def outcome(items, launch=Launch()):
    """判断の鍵に結果の行を足す（items は key・paid・alternative・detail の表の並び。結果の在る鍵は部品が飛ばす）。
    ({"recorded", "duplicates"}, None) か (None, 訳)。"""
    return _run(["outcome"], json.dumps({"outcomes": list(items)}, ensure_ascii=False), launch)
