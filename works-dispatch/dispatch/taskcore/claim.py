"""タスクを取る（claim）の決まり: claim の行の並べ方・読み方（射影の lease）と、取る・延ばす・外す頼みへの答え。

I/O を持たない。錠を取り、ログを読み直し、ここに答えを聞いて行を足すのは部署の側（taskclaim.py）。
lease は {"claimant", "lease_expires_at", "ttl_seconds", "fence"}。取り手の名前（claimant）は字のまま比べる
（形を決めるのは taskclaim.py）。fence は古い取り手を弾く番号で、タスクごとに acquire のたびに 1 ずつ増える。
切れの定義は 1 つ: 比べる時刻を t として、t >= lease_expires_at なら切れている（alive）。"""

from __future__ import annotations

import dataclasses
import typing
from collections.abc import Iterable, Sequence

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Answer, Lease, LogRow
    from taskcore.wordtypes import ClaimOp, ClaimRefusal

KIND: typing.Final = "claim"
OPS: typing.Final[tuple[ClaimOp, ...]] = ("acquire", "renew", "release")   # 取る・延ばす・外す。並べ方の op の順もこの順
TTL = 3600   # 期限の長さ（秒）


def _int(v: object) -> typing.TypeGuard[int]:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v: object) -> typing.TypeGuard[float]:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def sort_key(row: LogRow) -> tuple[int, int, float, str, float]:
    """1 つのタスクの claim の行を読む順: (fence, op の順, at, claimant)。at の無い行は 0。形の外れた値は 0 や空の字として並べる。
    4 つが同じ行（同じ取り手が、時計が戻って同じ at にそろえた renew を 2 度書いた）は、期限の早い方を先に読み、行の集まりから 1 つに決める。"""
    fence, op, at, who, end = row.get("fence"), row.get("op"), row.get("at"), row.get("claimant"), row.get("lease_expires_at")
    return (fence if _int(fence) else 0, OPS.index(op) if op in OPS else len(OPS), at if _num(at) else 0,
            who if isinstance(who, str) else "", end if _num(end) else 0)


def alive(lease: Lease | None, now: float) -> typing.TypeGuard[Lease]:
    """lease が時刻 now に生きているか（now >= lease_expires_at なら切れている）。"""
    return lease is not None and now < lease["lease_expires_at"]


def lease_of(claim_rows: Iterable[LogRow]) -> Lease | None:
    """1 つのタスクの claim の行から、最後に残った lease（無ければ None）。行を sort_key の順に当て、各行の at を
    比べる時刻にする。期限の切れた lease も残す（読んだ時刻で射影を変えない）。生きた lease の上の acquire と、
    持っていない者の renew・release と、形の外れた行（期限か fence が数でない）は、無いものとして読む。"""
    lease: Lease | None = None
    for r in sorted(claim_rows, key=sort_key):
        who, fence, at = r.get("claimant"), r.get("fence"), r.get("at")
        t = at if _num(at) else 0
        if not isinstance(who, str) or not _int(fence):
            continue
        if r.get("op") == "acquire":
            if not alive(lease, t):
                lease = _acquired(r) or lease
        elif lease is not None and (lease["claimant"], lease["fence"]) == (who, fence):
            lease = _next_lease(lease, r, t)
    return lease


def _acquired(r: LogRow) -> Lease | None:
    """acquire の行 r が作る lease。期限が数でなければ None。"""
    if not _num(r.get("lease_expires_at")):
        return None
    return {"claimant": r["claimant"], "lease_expires_at": r["lease_expires_at"], "ttl_seconds": r.get("ttl_seconds"), "fence": r["fence"]}


def _next_lease(lease: Lease, r: LogRow, t: float) -> Lease | None:
    """lease を持つ取り手の、acquire でない行 r を時刻 t に当てた後の lease。release は手放し（None）、renew は生きている間だけ期限を延ばす。"""
    if r.get("op") == "release":
        return None
    if r.get("op") == "renew" and alive(lease, t) and _num(r.get("lease_expires_at")):
        return {**lease, "lease_expires_at": r["lease_expires_at"], "ttl_seconds": r.get("ttl_seconds", lease["ttl_seconds"])}
    return lease


def leases(rows: Iterable[LogRow]) -> dict[str, Lease | None]:
    """行の並びから {タスク番号: lease}（claim の行を持つタスクだけ）。"""
    groups: dict[str, list[LogRow]] = {}
    for r in rows:
        i = r.get("id")
        if r.get("kind") == KIND and isinstance(i, str):
            groups.setdefault(i, []).append(r)
    return {i: lease_of(group) for i, group in groups.items()}


@dataclasses.dataclass(frozen=True)
class Request:
    """取り手の頼み 1 つ: 操作（OPS のどれか）・取り手の名前・取ったときに返した番号（acquire では要らない）。"""

    op: ClaimOp
    claimant: str
    fence: int | None = None


@dataclasses.dataclass(frozen=True)
class Target:
    """頼まれたタスクの、ログから読んだ今の姿: 開いているか・そのタスクの claim の行の全部（錠の中で読み直した物）。"""

    is_open: bool
    rows: Sequence[LogRow]


def decide(request: Request, target: Target, now: float) -> Answer:
    """頼みへの答え {"reason", "lease", "row"}: reason は断った訳（通れば None）、lease は操作の後に生きている lease（断ったなら今の取り手と
    期限。無ければ None）、row は足す行（足さなければ None。id と from は呼ぶ側が足す）。行の at は今の時刻と、そのタスクの最後の
    claim の行の at の大きい方にし、生きているかもその時刻で比べる（射影はその行を同じ時刻で読むので、答えと射影がずれない）。"""
    state = _Standing(target, request.claimant, now)
    match request.op:
        case "acquire":
            return state.acquire()
        case "renew":
            return state.renew(request.fence)
        case "release":
            return state.release(request.fence)
        case never:
            typing.assert_never(never)


def _answer(reason: ClaimRefusal | None = None, lease: Lease | None = None, row: LogRow | None = None) -> Answer:
    """答えの 1 件（decide の返す形）。"""
    return {"reason": reason, "lease": lease, "row": row}


class _Standing:
    """decide が操作ごとの答えを出すための、今の lease の立ち位置（claim の行を読んだ結果）。held は生きている lease、mine は自分が
    持っているその lease（持っていなければ None）、other は他人が持っている。at は行の at と、生きているかを比べる時刻。"""

    def __init__(self, target: Target, claimant: str, now: float) -> None:
        current = lease_of(target.rows)
        self.target, self.claimant = target, claimant
        self.at = max([now] + [r["at"] for r in target.rows if _num(r.get("at"))])
        self.held = current if alive(current, self.at) else None
        self.mine = self.held if self.held is not None and self.held["claimant"] == claimant else None
        self.other = self.held is not None and self.mine is None

    def row_of(self, kind_op: ClaimOp, lease_fence: int) -> LogRow:
        """足す行。取るか延ばす行には期限（lease_expires_at・ttl_seconds）も書く。"""
        row: LogRow = {"kind": KIND, "op": kind_op, "claimant": self.claimant, "at": self.at, "fence": lease_fence}
        if kind_op != "release":
            row["lease_expires_at"], row["ttl_seconds"] = self.at + TTL, TTL
        return row

    def acquire(self) -> Answer:
        if not self.target.is_open:
            return _answer("closed")
        if self.other:
            return _answer("held", self.held)
        if self.mine:   # 送り直し: 期限を延ばさず、同じ lease を返す
            return _answer(lease=self.mine)
        top = max([r["fence"] for r in self.target.rows if _int(r.get("fence"))] + [0])
        row = self.row_of("acquire", top + 1)
        return _answer(lease=_lease(row), row=row)

    def renew(self, fence: int | None) -> Answer:
        mine = self.mine
        if not self.target.is_open:
            return _answer("closed")
        if mine is None:
            return _answer("not_holder", self.held)
        if mine["fence"] != fence:
            return _answer("stale", mine)
        row = self.row_of("renew", mine["fence"])
        return _answer(lease=_lease(row), row=row)

    def release(self, fence: int | None) -> Answer:
        mine = self.mine
        if not self.target.is_open:
            return _answer()
        if self.other:
            return _answer("held", self.held)
        if mine is None:
            return _answer()
        if mine["fence"] != fence:
            return _answer("stale", mine)
        return _answer(row=self.row_of("release", mine["fence"]))


def _lease(row: LogRow) -> Lease:
    return {"claimant": row["claimant"], "lease_expires_at": row["lease_expires_at"], "ttl_seconds": row["ttl_seconds"], "fence": row["fence"]}
