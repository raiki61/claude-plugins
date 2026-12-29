"""待ちだけの見立て: 返事の期限を過ぎたタスク（late）と、次に動く人の居る待ちの一覧（listing。--todo --blocked が出す）。どちらもログの行から
開くたびに組み、保存しない。I/O は持たない。決めた事は docs/ledger.md の「返事の期限」。"""

from __future__ import annotations

import typing
from collections.abc import Sequence

from taskcore import ledger, remind

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.viewtypes import Blocked, LedgerView, LogRow, TaskView

# 期限（--ask の --on）を書かないタスクの、頼んでから返事までの長さの上限。2026-12-29 までの 4,316 件の返事は 99% が 10 時間より早く、
# 1 日を超えたのは 22 件だけだった
REPLY_WITHIN = 24 * 3600.0


class Late(typing.NamedTuple):
    """返事の期限 due を過ぎても閉じていないタスク id。ask は一番新しい頼みの行。"""

    id: AskId
    ask: LogRow
    due: float


def _due(at: float, on: object) -> float:
    """時刻 at に頼んだタスクの返事の期限。頼むときに決めた日時 on。決めていないか、頼み直した時にもう過ぎていれば、at から REPLY_WITHIN。"""
    return on if isinstance(on, (int, float)) and on > at else at + REPLY_WITHIN


def late(rows: Sequence[LogRow], now: float, untold: bool = False) -> list[Late]:
    """返事の期限を過ぎても閉じていないタスク（頼んだ順）。人の回答待ちの物は、受けた部署が動けないので入れない。決めた期限は、頼み直した行が
    持たなくても続く（通らなかった頼み直しの期限は使わない）。untold なら、今の頼みについてもう知らせた物（後の reminded の行が在る物）を除く。"""
    on = {r.get("id"): r.get("on") for r in rows if r.get("kind") == "ask" and r.get("status") != "failed" and r.get("on") is not None}
    told = {r.get("id"): r.get("at") or 0 for r in rows if r.get("kind") == remind.REMINDED}
    out: list[Late] = []
    for r in ledger.open_asks(rows):
        i, at = r.get("id"), r.get("at")
        if not i or at is None or (due := _due(at, on.get(i))) > now or untold and told.get(i, 0) >= at:
            continue
        got = ledger.standing(rows, i)   # 行を全部読み直すので、期限を過ぎた物だけに使う
        if got and got.state in ("queued", "working"):
            out.append(Late(i, r, due))
    return out


def _to(t: TaskView) -> str:
    return f"{t['to']['company'] or '-'}/{t['to']['name'] or '-'}"


def listing(view: LedgerView, rows: Sequence[LogRow], now: float) -> list[Blocked]:
    """待ちの一覧（長く止まっている順）。返事の期限の切れたタスク（次に動くのは受けた部署）と、人の回答待ちのタスク（訳を添える）。閉じていない
    持ち主の問いは入れない（--board に専用の表示が在り、数が多く、混ぜると止まったタスクが埋もれる）。"""
    tasks = view["tasks"]
    out: list[Blocked] = []
    for x in late(rows, now):
        t = tasks[x.id]
        out.append({"reason": "期限切れ", "id": t["id"], "title": t["title"], "who": _to(t), "since": x.due, "why": None})
    for t in tasks.values():
        if t["state"] == "waiting":
            s = ledger.standing(rows, t["id"])
            out.append({"reason": "回答待ち", "id": t["id"], "title": t["title"], "who": "人", "since": s.at if s else None, "why": t["why"]})
    return sorted(out, key=lambda b: b["since"] or 0)
