#!/usr/bin/env python3
"""検証器が読む記録の形（型だけ）。値を作る所も、確かめる所も持たない。

記録（JSON）は、読んだ時は形の分からない値（object）で、各検証器の `validate` がフィールドを確かめてから、下の型の値として返す
（Parse, don't validate。https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/ ）。`validate` より後ろは下の型だけを読み、
フィールドの名前の打ち間違いは、試験を走らせずに型の検査（mypy。設定は ../mypy.ini）が止める。

dataclass でなく TypedDict にした訳: 検証器は記録を書き換えず、診断は記録のフィールドの名前と値をそのまま言う。TypedDict は実行時には
読んだ dict そのものなので、名前の対応が増えない。

状態・判定・種類の語は、閉じた型（Literal）で書く。比べる所の打ち間違いと、語を足したときの分岐の書き忘れ（typing.assert_never）を mypy が止める。
語ごとの性質と意味は各検証器の表（review_rules.py の STATUS など）が持つ。表と型の語がそろっていることは、表に余る語を mypy が、足りない語を
record_common の table_rows と require_words（import の時）が見る。表に無い値は `validate` が落とす。

取り違えると黙って違う物を指す識別子とパスは、NewType で字と分ける。字から作るのは、何の名前かが決まる所だけ（`validate` の検査・入口・問いの種類の域が
unit と分かった review_rules.origin_unit）。型が言うのは「何の名前か」までで、その名前の物が在ることは言わない（実在は検査が別に見る）。

NotRequired は、状態や判定によって在ったり無かったりするフィールド（どの値で要るかも表が正本）。
形を確かめるのは要る値のときだけなので、読む側は状態や判定を見てから読む。
"""
import typing
from collections.abc import Mapping

JsonObject = Mapping[str, object]   # 確かめる前の JSON の object。中の値の形は分からない
Prose = str | list[object]   # 文か配列で書くフィールド（review_checks.require_fields が中身の在ることまで見る）

RecordPath = typing.NewType("RecordPath", str)   # 記録のファイル 1 つ
RecordDir = typing.NewType("RecordDir", str)   # round-<N>.json をまとめたディレクトリ
UnitKey = typing.NewType("UnitKey", str)   # 根本ユニットの key。問いの key・素材名・R の名前とは別の名前空間


# ---- review-loop の 1 周の記録（round-<N>.json） ----

# 語の意味は review_rules.py の同じ役の表（MATERIALS・STATUS・WORKTREE_CHECK・REVIEW_STATUS・LABELS・QUESTION_KINDS・QUESTION_STATUS）の行に在る
MaterialName = typing.Literal[
    "base_determination", "local_checks", "parallel_pr", "prior_decisions", "local_review", "consistency", "bypass", "hygiene", "external_standards",
    "procedure_trace", "gate_efficacy", "test_double_fidelity", "main_path_observation", "provenance", "fix_closure",
]
MaterialStatus = typing.Literal["found", "clean", "carried_over", "not_applicable", "awaiting_human", "not_run"]
WorktreeStatus = typing.Literal["match", "restored", "not_run"]
ReviewName = typing.Literal["R1", "R2", "R3", "R4"]
ReviewStatus = typing.Literal["pass", "redesign-needed", "unverifiable", "premise-invalid", "carried_over", "not_applicable", "not_run"]
UnitLabel = typing.Literal["block", "suggest", "nit", "question", "info"]
Disposition = typing.Literal["do-now", "defer"]
QuestionKind = typing.Literal["fork", "split", "rule", "stuck", "thrash", "premise", "unverifiable", "awaiting", "field"]
QuestionStatus = typing.Literal["held", "decided", "resolved", "escalate"]


class _ReplyFields(typing.TypedDict):
    """明示返答が、状態のほかに持つフィールド"""
    reason: typing.NotRequired[Prose]
    from_round: typing.NotRequired[int]
    count: typing.NotRequired[int]
    detail: typing.NotRequired[Prose]
    checked: typing.NotRequired[Prose]


class MaterialReply(_ReplyFields):
    """素材の明示返答 1 つ"""
    status: MaterialStatus


class ReviewReply(_ReplyFields):
    """R1〜R4 の明示返答 1 つ"""
    status: ReviewStatus


Reply = MaterialReply | ReviewReply


class WorktreeCheck(typing.TypedDict):
    """P1 の前後の作業ツリーの突合"""
    status: WorktreeStatus
    restored: typing.NotRequired[Prose]
    reason: typing.NotRequired[Prose]


class Unit(typing.TypedDict):
    """根本ユニット 1 件"""
    key: UnitKey
    label: UnitLabel
    disposition: typing.NotRequired[Disposition]   # 確かめてあるのは label が suggest のときだけ
    reason: typing.NotRequired[object]
    reopen_evidence: typing.NotRequired[object]


class Question(typing.TypedDict):
    """問いの台帳の 1 件"""
    key: str
    kind: QuestionKind
    status: QuestionStatus
    reason: Prose
    resolution: typing.NotRequired[Prose]
    options: typing.NotRequired[list[str]]
    depends: typing.NotRequired[list[UnitKey]]
    origin: typing.NotRequired[str]   # 何の名前かは種類の域が決める（review_rules.QUESTION_KINDS）


class Round(typing.TypedDict):
    """1 周の記録"""
    base: object
    round: int
    worktree_check: WorktreeCheck
    materials: Mapping[MaterialName, MaterialReply]
    units: list[Unit]
    reviews: Mapping[ReviewName, ReviewReply]
    questions: list[Question]
    scalars: typing.NotRequired[Mapping[str, float]]


# review-record.py の --json の stop（止める訳のキー）
StopKey = typing.Literal["premise_escalate", "round_limit", "work_exhausted"]


# ---- 発行できるかを見る記録（doctor と research）が同じ形で持つ物 ----

Thickness = typing.Literal["light", "standard", "heavy"]   # 薄い順。record_publish.THICKNESS がこの順を読む
Decider = typing.Literal["requester", "default"]
GateVerdict = typing.Literal["pass", "redesign-needed", "unverifiable"]
DoctorOutcome = typing.Literal["saturated", "stopped"]
ResearchOutcome = typing.Literal["converged", "stopped"]
Outcome = DoctorOutcome | ResearchOutcome
# ゲートの名前。性質は各検証器の表 GATES の行に在る
DoctorGate = typing.Literal["cartographer_comparison", "cold_reader", "rederiver_comparison"]
ResearchGate = typing.Literal["rederiver", "cold_reader", "cartographer"]


class GateRound(typing.TypedDict):
    """周ごとに走らせるゲートの、1 周の判定"""
    verdict: GateVerdict
    findings: int


class GateReply(typing.TypedDict, total=False):
    """ゲート 1 つの返答。走らせなかったなら status と reason、走ったなら verdict と reason か、周の並び rounds"""
    status: typing.Literal["not_applicable", "not_run"]   # 走ったゲートの返答に在る status は確かめない（読む側は 2 語との一致だけを見る）
    reason: str
    verdict: GateVerdict
    rounds: list[GateRound]
    new_blind_spots: int


class NotSampled(typing.TypedDict):
    """抜き取りが該当しない訳"""
    status: typing.Literal["not_applicable"]
    reason: str


class Sampled(typing.TypedDict):
    """済んだ抜き取り: 抜いた物の一覧（doctor は sampled_keys、research は sampled_ids）と、覆った判定の数"""
    status: typing.Literal["done"]
    sampled_keys: typing.NotRequired[list[str]]
    sampled_ids: typing.NotRequired[list[str]]
    overturned: int


Sampling = Sampled | NotSampled   # status で分けるまで、覆った数も訳も読めない


class Convergence(typing.TypedDict):
    """周の数と結末"""
    rounds_total: int
    consecutive_zero: int
    outcome: Outcome
    stopped_reason: typing.NotRequired[str]


class PublishRecord[GateName: str](typing.TypedDict):
    """2 つの記録が同じ形で持つフィールド"""
    thickness: Thickness
    thickness_decider: Decider
    gates: Mapping[GateName, GateReply]
    sampling: Sampling
    convergence: Convergence


NodeVerdict = typing.Literal[
    "recommended", "conditional", "rejected", "unverifiable", "factually_wrong", "already_settled", "split_verdict", "unverified",
]
Confidence = typing.Literal["certain", "likely", "hypothesis"]
Weight = typing.Literal["mechanical_small", "behavior_medium", "library", "architecture"]
ModCheck = typing.Literal["clean", "restored", "unavailable"]   # 変更禁止の機械確認の状態


class Node(typing.TypedDict):
    """doctor の木のノード 1 件。判定ごとに要るフィールドは doctor-record.py の VERDICT_FIELDS"""
    key: str
    height: int
    verdict: NodeVerdict
    confidence: Confidence
    evidence: str
    weight: typing.NotRequired[Weight | None]
    parent: typing.NotRequired[str | None]


class DoctorRecord(PublishRecord[DoctorGate]):
    """doctor-loop の実行記録のうち、`validate` の後ろが読むフィールド"""
    nodes: list[Node]


ClaimVerdict = typing.Literal["confirmed", "contradicted", "qualified", "unverifiable"]
# 止まった記録が空と申告できるフィールド（research-record.py の stopped_gaps）
GapField = typing.Literal["question", "constraints", "clusters", "claims", "decisions"]
ClaimId = typing.NewType("ClaimId", str)
ClusterKey = typing.NewType("ClusterKey", str)


class Claim(typing.TypedDict):
    """research の主張 1 件。判定ごとに要るフィールドは research-record.py の VERDICT_FIELDS"""
    id: ClaimId
    cluster: ClusterKey
    claim: str
    verdict: ClaimVerdict
    load_bearing: bool
    refuted: bool
    sources: typing.NotRequired[list[str]]


class ResearchRecord(PublishRecord[ResearchGate]):
    """research-loop の実行記録のうち、`validate` の後ろが読むフィールド"""
    claims: list[Claim]
