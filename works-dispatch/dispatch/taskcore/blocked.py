"""待ちだけの見立て: 返事の期限を過ぎたタスク（late）と、次に動く人の居る待ちの一覧（listing。--todo --blocked が出す）。どちらもログの行から
開くたびに組み、保存しない。I/O は持たない。決めた事は docs/ledger.md の「返事の期限」。"""

from __future__ import annotations

import typing
from collections.abc import Sequence

from taskcore import ledger

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Blocked, LedgerView, LogRow, TaskView

# 期限（--ask の --on）を書かないタスクの、頼んでから返事までの長さの上限。2026-12-29 までの 4,316 件の返事は 99% が 10 時間より早く、
# 1 日を超えたのは 22 件だけだった
REPLY_WITHIN = 24 * 3600.0


def due_of(row: LogRow) -> float | None:
    """タスクの行 row の返事の期限（UNIX 時刻）。頼むときに決めた日時（on）か、頼んだ時刻から REPLY_WITHIN。時刻の無い行は None。"""
    on, at = row.get("on"), row.get("at")
    return on if isinstance(on, (int, float)) else at + REPLY_WITHIN if isinstance(at, (int, float)) else None


def late(rows: Sequence[LogRow], now: float) -> list[LogRow]:
    """返事の期限を過ぎても閉じていないタスクの ask の行（頼んだ順）。人の回答待ちの物は、受けた部署が動けないので入れない。"""
    past = [r for r in ledger.open_asks(rows) if (due := due_of(r)) is not None and due <= now]
    return [r for r in past if (i := r.get("id")) and (s := ledger.standing(rows, i)) and s.state in ("queued", "working")]


def _to(t: TaskView) -> str:
    return f"{t['to']['company'] or '-'}/{t['to']['name'] or '-'}"


def listing(view: LedgerView, rows: Sequence[LogRow], now: float) -> list[Blocked]:
    """待ちの一覧（長く止まっている順）。返事の期限の切れたタスク（次に動くのは受けた部署）と、人の回答待ちのタスク（訳を添える）。閉じていない
    持ち主の問いは入れない（--board に専用の表示が在り、数が多く、混ぜると止まったタスクが埋もれる）。"""
    tasks = view["tasks"]
    out: list[Blocked] = []
    for r in late(rows, now):
        i = r.get("id")
        t = tasks.get(i) if i else None
        if t:
            out.append({"reason": "期限切れ", "id": t["id"], "title": t["title"], "who": _to(t), "since": due_of(r), "why": None})
    for t in tasks.values():
        if t["state"] == "waiting":
            s = ledger.standing(rows, t["id"])
            out.append({"reason": "回答待ち", "id": t["id"], "title": t["title"], "who": "人", "since": s.at if s else None, "why": t["why"]})
    return sorted(out, key=lambda b: b["since"] or 0)
