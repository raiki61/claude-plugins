#!/usr/bin/env python3
"""検証器が読む記録の形（型だけ）。値を作る所も、確かめる所も持たない。

記録（JSON）は、読んだ時は形の分からない値（object）で、各検証器の `validate` がフィールドを確かめてから、下の型の値として返す
（Parse, don't validate。https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/ ）。`validate` より後ろは下の型だけを読み、
フィールドの名前の打ち間違いは、試験を走らせずに型の検査（mypy。設定は ../mypy.ini）が止める。

dataclass でなく TypedDict にした訳: 検証器は記録を書き換えず、診断は記録のフィールドの名前と値をそのまま言う。TypedDict は実行時には
読んだ dict そのものなので、名前の対応が増えない。

状態・判定・種類の値は str と書く。取れる値の正本は各検証器の表（review_rules.py の STATUS など）で、表に無い値は `validate` が落とす。
NotRequired は、状態や判定によって在ったり無かったりするフィールド（どの値で要るかも表が正本）。
形を確かめるのは要る値のときだけなので、読む側は状態や判定を見てから読む。
"""
import typing
from collections.abc import Mapping

JsonObject = Mapping[str, object]   # 確かめる前の JSON の object。中の値の形は分からない
Prose = str | list[object]   # 文か配列で書くフィールド（review_checks.require_fields が中身の在ることまで見る）


# ---- review-loop の 1 周の記録（round-<N>.json） ----

class Reply(typing.TypedDict):
    """素材か R1〜R4 の、明示返答 1 つ"""
    status: str
    reason: typing.NotRequired[Prose]
    from_round: typing.NotRequired[int]
    count: typing.NotRequired[int]
    detail: typing.NotRequired[Prose]
    checked: typing.NotRequired[Prose]


class WorktreeCheck(typing.TypedDict):
    """P1 の前後の作業ツリーの突合"""
    status: str
    restored: typing.NotRequired[Prose]
    reason: typing.NotRequired[Prose]


class Unit(typing.TypedDict):
    """根本ユニット 1 件"""
    key: str
    label: str
    disposition: typing.NotRequired[str]
    reason: typing.NotRequired[object]
    reopen_evidence: typing.NotRequired[object]


class Question(typing.TypedDict):
    """問いの台帳の 1 件"""
    key: str
    kind: str
    status: str
    reason: Prose
    resolution: typing.NotRequired[Prose]
    options: typing.NotRequired[list[str]]
    depends: typing.NotRequired[list[str]]
    origin: typing.NotRequired[str]


class Round(typing.TypedDict):
    """1 周の記録"""
    base: object
    round: int
    worktree_check: WorktreeCheck
    materials: Mapping[str, Reply]
    units: list[Unit]
    reviews: Mapping[str, Reply]
    questions: list[Question]
    scalars: typing.NotRequired[Mapping[str, float]]


# review-record.py の --json の stop（止める訳のキー）
StopKey = typing.Literal["premise_escalate", "round_limit", "work_exhausted"]


# ---- 発行できるかを見る記録（doctor と research）が同じ形で持つ物 ----

class GateRound(typing.TypedDict):
    """周ごとに走らせるゲートの、1 周の判定"""
    verdict: str
    findings: int


class GateReply(typing.TypedDict, total=False):
    """ゲート 1 つの返答。走らせなかったなら status と reason、走ったなら verdict と reason か、周の並び rounds"""
    status: str
    reason: str
    verdict: str
    rounds: list[GateRound]
    new_blind_spots: int


class Sampling(typing.TypedDict, total=False):
    """抜き取り。済んだなら抜いた物の一覧（doctor は sampled_keys、research は sampled_ids）と、覆った判定の数"""
    status: str
    reason: str
    sampled_keys: list[str]
    sampled_ids: list[str]
    overturned: int


class Convergence(typing.TypedDict):
    """周の数と結末"""
    rounds_total: int
    consecutive_zero: int
    outcome: str
    stopped_reason: typing.NotRequired[str]


class PublishRecord(typing.TypedDict):
    """2 つの記録が同じ形で持つフィールド"""
    thickness: str
    thickness_decider: str
    gates: Mapping[str, GateReply]
    sampling: Sampling
    convergence: Convergence


class Node(typing.TypedDict):
    """doctor の木のノード 1 件。判定ごとに要るフィールドは doctor-record.py の VERDICT_FIELDS"""
    key: str
    height: int
    verdict: str
    confidence: str
    evidence: str
    weight: typing.NotRequired[str | None]
    parent: typing.NotRequired[str | None]


class DoctorRecord(PublishRecord):
    """doctor-loop の実行記録のうち、`validate` の後ろが読むフィールド"""
    nodes: list[Node]


class Claim(typing.TypedDict):
    """research の主張 1 件。判定ごとに要るフィールドは research-record.py の VERDICT_FIELDS"""
    id: str
    cluster: str
    claim: str
    verdict: str
    load_bearing: bool
    refuted: bool
    sources: typing.NotRequired[list[str]]


class ResearchRecord(PublishRecord):
    """research-loop の実行記録のうち、`validate` の後ろが読むフィールド"""
    claims: list[Claim]
