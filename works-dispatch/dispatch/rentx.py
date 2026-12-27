"""借りるか買うかの判断の部品（rent-or-buy プラグインの bin/rent-or-buy）への口。

keepalive をあと何本送るか・いつ送るかと、compact を打つかを、部品に JSON を渡して決める（設計は
docs/specs/2026-10-24-rent-or-buy-design.md。つなぎ方は 6）。計算は部品が持ち、ここは呼んで JSON を読むだけ。
部品は works-dispatch の依存にしない（入れていなくても今の決まった数で動く。費用の最適化で、止めるゲートではない）。
置き場は、リポジトリの checkout の隣（試験・開発）か、このプラグインと同じ入れた物の控えの、同じマーケットプレイスの rent-or-buy。
見つからない・0 以外で終わった・出力が読めないときは、訳を返し、呼んだ側は今の決まった数で動く。
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys
import typing

import installed
from ports import chat

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from renttypes import OutcomeCount, OutcomeRow, PriceAnswer, RentAnswer, RentHeard, RentRecord
    from _typeshed import StrPath

NAME = "rent-or-buy"


def _plugin_root(here: StrPath | None = None) -> pathlib.Path:
    return pathlib.Path(here or __file__).resolve().parent.parent


def locate(here: StrPath | None = None) -> str | None:
    """部品の入口のパス（無ければ None）。探す順は installed.plugin_bin（リポジトリの checkout の隣、次にこのプラグインと同じ
    マーケットの入れた物の控え）。tierx と違い、控えに無い置き場をフォルダの時刻で拾わない: 部品は依存でなく、無ければ決まった数で
    動くので、外した後に残る前の版（Claude Code は置き場を消すまで残す）を使う訳が無い。tiers は依存で、無いと --check が止まる。"""
    return installed.plugin_bin(NAME, _plugin_root(here))


def missing_note(here: StrPath | None = None) -> str | None:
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
    here: StrPath | None = None
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    env: Mapping[str, str] | None = None


def _start(args: list[str], stdin: str, launch: Launch) -> subprocess.CompletedProcess[str] | str:
    """部品を args で、launch（Launch）の仕方で起動した結末。起動できなければ、訳の文。"""
    entry = locate(launch.here)
    if entry is None:
        return f"借りるか買うかの部品（{NAME}）が入っていない"
    try:
        p: subprocess.CompletedProcess[str] = launch.runner(
            [sys.executable, entry] + args, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=dict(os.environ if launch.env is None else launch.env))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return f"{NAME} を起動できない（{type(e).__name__}: {e}）"
    return p


def _not_json(p: subprocess.CompletedProcess[str]) -> str:
    return f"{NAME} の出力が JSON でない（終了コード {p.returncode}）: {(p.stdout or p.stderr or '').strip()[:200]}"


def _run(args: list[str], stdin: str, launch: Launch) -> dict[str, typing.Any] | str:
    """部品を起動して（_start）、出力を JSON の表に読んだ物。読めないか、部品が誤りを答えれば、訳の文。"""
    p = _start(args, stdin, launch)
    if isinstance(p, str):
        return p
    try:
        got = json.loads(p.stdout)
    except (TypeError, ValueError):
        return _not_json(p)
    if not isinstance(got, dict):
        return f"{NAME} の出力が表でない（終了コード {p.returncode}）"
    if p.returncode != 0 or got.get("error"):
        return f"{NAME} が答えなかった（終了コード {p.returncode}、{got.get('error')}: {str(got.get('why') or '')[:200]}）"
    return got


def ask(scene: str, facts: Mapping[str, object], transcript: str | None = None, launch: Launch = Launch()) -> RentHeard:
    """部品の場面（keepalive か compact）に facts を渡した答え。(答えの dict, None) か、答えられなければ (None, 訳)。
    transcript は会話の記録のファイル（部品がモデル・文脈の量・最後の要求の時刻などを読む）。"""
    got = _run([scene] + (["--transcript", transcript] if transcript else []), json.dumps(facts, ensure_ascii=False), launch)
    if isinstance(got, str):
        return None, got
    if got.get("action") not in ("rent", "buy"):
        return None, f"{NAME} の答えの action が rent・buy のどちらでもない（{got.get('action')!r}）"
    return typing.cast("RentAnswer", got), None


def prices(model: str, launch: Launch = Launch()) -> tuple[PriceAnswer | None, str | None]:
    """モデルの単価（部品の prices の答え。rates に input・write_5m・write_1h・read・output の 1 トークンの額）。(答え, None) か (None, 訳)。"""
    got = _run(["prices", model], "", launch)
    return (None, got) if isinstance(got, str) else (typing.cast("PriceAnswer", got), None)


def records(since: str | None = None, until: str | None = None, launch: Launch = Launch()) -> tuple[list[RentRecord] | None, str | None]:
    """部品の判断の記録の行（since ≤ ts < until。時刻は ISO 8601 の日時の字で、部品が日時として比べる）。(行の並び, None) か (None, 訳)。"""
    args = ["records"] + (["--since", since] if since else []) + (["--until", until] if until else [])
    p = _start(args, "", launch)
    if isinstance(p, str):
        return None, p
    try:
        rows: list[RentRecord] = [json.loads(x) for x in (p.stdout or "").splitlines() if x.strip()]
    except ValueError:
        return None, _not_json(p)
    return (rows, None) if p.returncode == 0 else (None, f"{NAME} が答えなかった（終了コード {p.returncode}）")


def outcome(items: Iterable[OutcomeRow], launch: Launch = Launch()) -> tuple[OutcomeCount | None, str | None]:
    """判断の鍵に結果の行を足す（items は key・paid・alternative・detail の表の並び。結果の在る鍵は部品が飛ばす）。
    ({"recorded", "duplicates"}, None) か (None, 訳)。"""
    got = _run(["outcome"], json.dumps({"outcomes": list(items)}, ensure_ascii=False), launch)
    return (None, got) if isinstance(got, str) else (typing.cast("OutcomeCount", got), None)
