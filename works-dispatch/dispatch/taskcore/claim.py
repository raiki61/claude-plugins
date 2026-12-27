"""タスクを取る（claim）の決まり: claim の行の並べ方・読み方（射影の lease）と、入口の答え（設計
docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3 の「タスクを取る（claim）」と 7 の「古い取り手を弾く番号（fence）」）。

I/O を持たない。錠を取り、ログを読み直し、ここに答えを聞いて行を足すのは受け口の層（api_core.py）。
lease は {"claimant", "lease_expires_at", "ttl_seconds", "fence"}。取り手の名前（claimant）は、行と射影では前に付けた全体の名前
（<トークンの名前>/<名前> か local/<名前>）で、入力の字（本文の claimant・CLI の --claimant）は / の無い短い名前（NAME）。
切れの定義は 1 つ: 比べる時刻を t として、t >= lease_expires_at なら切れている（alive）。"""

from __future__ import annotations

import dataclasses
import re
import typing
from collections.abc import Iterable, Mapping, Sequence

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import Answer, Lease, LogRow
    from taskcore.wordtypes import ClaimOp, ClaimRefusal

KIND: typing.Final = "claim"
OPS: typing.Final[tuple[ClaimOp, ...]] = ("acquire", "renew", "release")   # 取る・延ばす・外す。並べ方の op の順もこの順
TTL_DEFAULT = 300   # 期限の長さの既定（秒。Beads の既定 5 分に合わせる）
TTL_MIN = 60
TTL_MAX = 3600
NAME = re.compile(r"[a-z0-9._-]{1,64}")   # 入力の取り手の名前とトークンの名前の字（/ を許さない。fullmatch で当てる）


def _int(v: object) -> typing.TypeGuard[int]:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v: object) -> typing.TypeGuard[float]:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check(op: str, claimant: object, ttl: object = None, fence: object = None) -> str | None:
    """入力の字の形の外れ（入口の答えの 400）なら訳の文、外れなければ None。claimant は前に付ける前の短い名前。ttl は acquire と renew
    でだけ読み、release では見ない。fence は renew と release で要る（acquire では見ない）。"""
    if op not in OPS:
        return f"操作 {op!r} は {'・'.join(OPS)} のどれでもない"
    if not isinstance(claimant, str) or not NAME.fullmatch(claimant):
        return f"取り手の名前 {claimant!r} は [a-z0-9._-] の 1〜64 字でない"
    if op != "release" and ttl is not None and not (_int(ttl) and TTL_MIN <= ttl <= TTL_MAX):
        return f"期限の長さ {ttl!r} は {TTL_MIN}〜{TTL_MAX} の整数（秒）でない"
    if op == "acquire":
        return None
    if fence is None:
        return f"{op} には fence（取ったときに返した番号）が要る"
    if not (_int(fence) and fence >= 1):
        return f"fence {fence!r} は 1 以上の整数でない"
    return None


def sort_key(row: LogRow) -> tuple[int, int, float, str, float]:
    """1 つのタスクの claim の行を読む順: (fence, op の順, at, claimant)。at の無い行は 0。形の外れた値は 0 や空の字として並べる。
    4 つが同じ行（同じ取り手が、時計が戻って同じ at にそろえた renew を 2 度書いた）は、期限の早い方を先に読み、行の集まりから 1 つに決める。"""
    fence, op, at, who, end = row.get("fence"), row.get("op"), row.get("at"), row.get("claimant"), row.get("lease_expires_at")
    return (fence if _int(fence) else 0, OPS.index(op) if op in OPS else len(OPS), at if _num(at) else 0,
            who if isinstance(who, str) else "", end if _num(end) else 0)


def alive(lease: Lease | None, now: float) -> typing.TypeGuard[Lease]:
    """lease が時刻 now に生きているか（now >= lease_expires_at なら切れている）。"""
    return lease is not None and now < lease["lease_expires_at"]


def lease_of(claim_rows: Iterable[LogRow], assignee: str | None = None) -> Lease | None:
    """1 つのタスクの claim の行から、最後に残った lease（無ければ None）。設計の「読む決まり」の 1〜3 を sort_key の順に当て、各行の at を
    比べる時刻にする。期限の切れた lease も残す（読んだ時刻で射影を変えない）。assignee はそのタスクの最初の ask の行の取り手の名前の
    全体で、在ればほかの名前の acquire を無いものとして読む。形の外れた行（期限か fence が数でない）も無いものとして読む。"""
    lease: Lease | None = None
    for r in sorted(claim_rows, key=sort_key):
        who, fence, at = r.get("claimant"), r.get("fence"), r.get("at")
        t = at if _num(at) else 0
        if not isinstance(who, str) or not _int(fence):
            continue
        if r.get("op") == "acquire":
            if not alive(lease, t) and (not assignee or who == assignee):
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


def leases(rows: Iterable[LogRow], assignees: Mapping[str, str | None]) -> dict[str, Lease | None]:
    """行の並びから {タスク番号: lease}（claim の行を持つタスクだけ）。assignees は {タスク番号: 取り手の名前の全体か None}。"""
    groups: dict[str, list[LogRow]] = {}
    for r in rows:
        i = r.get("id")
        if r.get("kind") == KIND and isinstance(i, str):
            groups.setdefault(i, []).append(r)
    return {i: lease_of(group, assignees.get(i)) for i, group in groups.items()}


@dataclasses.dataclass(frozen=True)
class Request:
    """取り手の頼み 1 つ: 操作（OPS のどれか）・前に付けた全体の名前・期限の長さ・取ったときに返した番号。"""

    op: ClaimOp
    claimant: str
    ttl: int | None = None
    fence: int | None = None


@dataclasses.dataclass(frozen=True)
class Target:
    """頼まれたタスクの、ログから読んだ今の姿: 開いているか・取り手の決まった名前（assignee）・そのタスクの claim の行の全部（錠の中で読み直した物）。"""

    is_open: bool
    assignee: str | None
    rows: Sequence[LogRow]


def decide(request: Request, target: Target, now: float) -> Answer:
    """入口の答え（設計の「入口の答え」の表を上から当てる。400 と 404 は呼ぶ側が先に決める）。返すのは
    {"code", "reason", "lease", "row", "ttl_seconds"}: lease は操作の後に生きている lease（409 ならそのときの取り手と期限。403 と、
    無ければ None。closed の状態は呼ぶ側が足す）、
    row は足す行（足さなければ None。id・from・via は呼ぶ側が足す）、ttl_seconds は返す lease の期限の長さ。
    行の at は「今の時刻」と「そのタスクの最後の claim の行の at」の大きい方にし、生きているかもその時刻で比べる（射影はその行を
    同じ時刻で読むので、入口の答えと射影がずれない）。"""
    state = _Standing(target, request.claimant, now)
    match request.op:
        case "acquire":
            return state.acquire(request.ttl)
        case "renew":
            return state.renew(request.fence, request.ttl)
        case "release":
            return state.release(request.fence)
        case never:
            typing.assert_never(never)


def _answer(code: int, reason: ClaimRefusal | None = None, lease: Lease | None = None, row: LogRow | None = None) -> Answer:
    """入口の答えの 1 件（decide の返す形）。"""
    return {"code": code, "reason": reason, "lease": lease, "row": row, "ttl_seconds": lease["ttl_seconds"] if lease else None}


class _Standing:
    """decide が操作ごとの答えを出すための、今の lease の立ち位置（claim の行を読んだ結果）。held は生きている lease、mine は自分が
    持っているその lease（持っていなければ None）、other は他人が持っている。at は行の at と、生きているかを比べる時刻。"""

    def __init__(self, target: Target, claimant: str, now: float) -> None:
        current = lease_of(target.rows, target.assignee)
        self.target, self.claimant = target, claimant
        self.at = max([now] + [r["at"] for r in target.rows if _num(r.get("at"))])
        self.held = current if alive(current, self.at) else None
        self.mine = self.held if self.held is not None and self.held["claimant"] == claimant else None
        self.other = self.held is not None and self.mine is None

    def row_of(self, kind_op: ClaimOp, lease_fence: int, length: int | None = None) -> LogRow:
        """足す行。length があれば期限（lease_expires_at・ttl_seconds）も書く。"""
        row: LogRow = {"kind": KIND, "op": kind_op, "claimant": self.claimant, "at": self.at, "fence": lease_fence}
        if length is not None:
            row["lease_expires_at"], row["ttl_seconds"] = self.at + length, length
        return row

    def acquire(self, ttl: int | None) -> Answer:
        assignee = self.target.assignee
        if not self.target.is_open:
            return _answer(409, "closed")
        if assignee and assignee != self.claimant:
            return _answer(403, "assigned")
        if self.other:
            return _answer(409, "held", self.held)
        if self.mine:   # 送り直し: 期限を延ばさず、同じ lease を返す
            return _answer(200, lease=self.mine)
        top = max([r["fence"] for r in self.target.rows if _int(r.get("fence"))] + [0])
        row = self.row_of("acquire", top + 1, ttl if ttl is not None else TTL_DEFAULT)
        return _answer(200, lease=_lease(row), row=row)

    def renew(self, fence: int | None, ttl: int | None) -> Answer:
        mine = self.mine
        if not self.target.is_open:
            return _answer(409, "closed")
        if mine is None:
            return _answer(409, "not_holder", self.held)
        if mine["fence"] != fence:
            return _answer(409, "stale", mine)
        length = ttl if ttl is not None else mine["ttl_seconds"] if _int(mine["ttl_seconds"]) else TTL_DEFAULT
        row = self.row_of("renew", mine["fence"], length)
        return _answer(200, lease=_lease(row), row=row)

    def release(self, fence: int | None) -> Answer:
        mine = self.mine
        if not self.target.is_open:
            return _answer(200)
        if self.other:
            return _answer(409, "held", self.held)
        if mine is None:
            return _answer(200)
        if mine["fence"] != fence:
            return _answer(409, "stale", mine)
        return _answer(200, row=self.row_of("release", mine["fence"]))


def _lease(row: LogRow) -> Lease:
    return {"claimant": row["claimant"], "lease_expires_at": row["lease_expires_at"], "ttl_seconds": row["ttl_seconds"], "fence": row["fence"]}
