#!/usr/bin/env python3
"""記録の検証器 research-record.py と doctor-record.py に渡す「壊した記録」を作る（作り方の正本はここ）。

使い方: python3 tests/py/broken_publish_records.py <書き出す置き場>
- 雛形（convergence-loops/templates/ の research-record と doctor-record）から、壊した記録を 1 つずつ <書き出す置き場>/<名前>.json に書く。名前の頭は、
  研究記録が rr-、診断記録が dr-。両方の検査が読む、深いネストの JSON を deep.json に書く
- 読むのは tests/run/20-loop-records.sh の検査で、何が不正かは、検査の表の文言と、検証器の診断の文が持つ
- まとめて作ってよいのは素材だけで、検査はケースごとに分けたままにする（合否が個別に報告されることが要件で、束ねると失敗の切り分けが
  できなくなる。生成を 1 ケース 1 プロセスにすると Python の起動の費用が積もる）
- 本体の型（convergence-loops/scripts/record_types.py）で書ける値は、下の research・doctor・claim・node・gate・sampling・ends を通す。record_edits の
  update・drop を直に使うのは、本体の型に無いフィールド（clusters・process など）と、型に書けない壊し方だけ
"""
from __future__ import annotations

import json
import pathlib
import sys
import typing

from record_edits import DEEP_JSON, Edit, drop, edited, merged, together, update, write_file

if typing.TYPE_CHECKING:
    from record_types import (
        Claim, Convergence, DoctorGate, DoctorRecord, GateReply, GateRound, Node, Outcome, ResearchGate, ResearchRecord, Sampling,
    )

TEMPLATES = pathlib.Path(__file__).resolve().parents[2] / "convergence-loops" / "templates"
RESEARCH: ResearchRecord = json.loads((TEMPLATES / "research-record.example.json").read_text(encoding="utf-8"))
DOCTOR: DoctorRecord = json.loads((TEMPLATES / "doctor-record.example.json").read_text(encoding="utf-8"))

NOT_RUN: GateReply = {"status": "not_run", "reason": "収束しないまま報告の仕上げに来た"}


def research(rec: ResearchRecord) -> Edit:
    """本体の型が持つフィールドの全部を、型どおりの研究記録で上書きする。ほかの直しと並べるときは先に置く"""
    return update(**rec)


def doctor(rec: DoctorRecord) -> Edit:
    """本体の型が持つフィールドの全部を、型どおりの診断記録で上書きする。ほかの直しと並べるときは先に置く"""
    return update(**rec)


def claim(at: int, given: Claim) -> Edit:
    """`at` 番目の主張を、型どおりの主張で上書きする"""
    return update("claims", at, **given)


def node(at: int, given: Node) -> Edit:
    """`at` 番目のノードを、型どおりのノードで上書きする"""
    return update("nodes", at, **given)


def gate(name: ResearchGate | DoctorGate, reply: GateReply) -> Edit:
    """ゲート 1 つの返答を、型どおりの返答に置き換える"""
    return update("gates", **{name: reply})


def sampling(given: Sampling) -> Edit:
    """抜き取りの結果を、型どおりの値に置き換える"""
    return update(sampling=given)


def ends(given: Convergence) -> Edit:
    """周の数と結末を、型どおりの値に置き換える"""
    return update(convergence=given)


def stopped(end: Convergence, reason: str = "上限に達した") -> Edit:
    """雛形の結末 `end` を、収束（飽和）せずに止まった申告に替える"""
    return ends({**end, "outcome": "stopped", "stopped_reason": reason})

# ---- 研究記録 ----

CLAIMS, RESEARCH_GATES, RESEARCH_END = RESEARCH["claims"], RESEARCH["gates"], RESEARCH["convergence"]
GAPS = {"claims": "照合の前に止めた", "clusters": "照合の前に止めた"}


def before_claims(gaps: dict[str, str], outcome: Outcome = "stopped") -> Edit:
    """主張とクラスタを作る工程より前に止まった記録。空のフィールドを gaps（フィールド → 理由）で申告する"""
    return together(
        research({**RESEARCH, "claims": [], "sampling": {"status": "not_applicable", "reason": "主張が無い"},
                  "convergence": {**RESEARCH_END, "outcome": outcome, "stopped_reason": "照合の前に止めた"}}),
        update(clusters=[]),
        update("process", unrefuted_load_bearing=[], stopped_gaps=gaps),
        drop("process", "reason"),
    )


RESEARCH_EDITS: dict[str, Edit] = {
    # 記録の不正（exit 2）
    "rr-drop-claims": drop("claims"),
    "rr-bad-verdict": update("claims", 0, verdict="たぶん確証"),
    "rr-conf-without-conditions": drop("claims", 0, "conditions"),
    # 入れてあるのに空のフィールドは、無いと別の診断で落ちる（無いと言うと、書き手が足す先を探す）
    "rr-conf-empty-conditions": update("claims", 0, conditions=""),
    "rr-count-mismatch": update("clusters", 0, claims_submitted=3),
    "rr-corrections-gap": update(corrections=[{"no": 7, "text": "a"}, {"no": 9, "text": "b"}]),
    "rr-corrections-bool": update("corrections", 0, no=True),
    "rr-undeclared-unrefuted": update("process", unrefuted_load_bearing=[]),
    "rr-na-without-reason": update(sampling={"status": "not_applicable"}),
    "rr-number-without-source": drop("numbers", 0, "source"),
    "rr-origin-missing": drop("constraints", 0, "origin"),
    "rr-heavy-without-cartographer": research({**RESEARCH, "thickness": "heavy"}),
    "rr-stopped-without-reason": ends({**RESEARCH_END, "outcome": "stopped"}),
    "rr-load-zero-undeclared": together(
        research({**RESEARCH, "claims": [{**each, "load_bearing": False} for each in CLAIMS]}),
        update("process", unrefuted_load_bearing=[]), drop("process", "reason")),
    "rr-decisions-empty": update(decisions={"decide_now": [], "poc": [], "human_only": []}),
    # 個別の検査を通り抜け、末尾の例外境界だけが受け止めるもの
    "rr-unhashable-declared": update("process", unrefuted_load_bearing=[["L2"]]),
    # 発行の阻害（exit 1）——記録としては正しいが、収束を名乗ったまま出してはいけない状態
    "rr-overturned": update("sampling", overturned=1),
    "rr-rederiver-fail": gate("rederiver", {**RESEARCH_GATES["rederiver"], "verdict": "redesign-needed"}),
    "rr-unrefuted-disagreement": claim(1, {**CLAIMS[1], "verdict": "contradicted"}),
    "rr-coldreader-fail": gate("cold_reader", {"rounds": [{"verdict": "redesign-needed", "findings": 8},
                                                          {"verdict": "redesign-needed", "findings": 7}]}),
    # 停止（未収束）の正直な申告は発行できる（exit 0）——収束の偽装だけを塞ぐ
    "rr-stopped-ok": together(gate("rederiver", {**RESEARCH_GATES["rederiver"], "verdict": "unverifiable"}),
                              stopped(RESEARCH_END, "独立出典が取れず rederiver が unverifiable")),
    # 一度も走らずに止まった必須のゲートは not_run と理由で書ける（exit 0）。受けるのは止まった記録の必須のゲートだけ
    "rr-stopped-not-run-ok": together(gate("cold_reader", NOT_RUN), stopped(RESEARCH_END)),
    "rr-converged-not-run": gate("cold_reader", NOT_RUN),
    "rr-not-run-without-reason": together(gate("cold_reader", {"status": "not_run"}), stopped(RESEARCH_END)),
    "rr-not-run-unrequired": together(gate("cartographer", NOT_RUN), stopped(RESEARCH_END)),
    # 空のフィールドの申告（process.stopped_gaps）も not_run と同じ線: 止まった記録でだけ、理由つきで、本当に空のフィールドだけ受ける
    "rr-stopped-gaps-ok": before_claims(GAPS),
    "rr-converged-gaps": before_claims(GAPS, outcome="converged"),
    "rr-gaps-rotten": before_claims({**GAPS, "question": "まだ書いていない"}),
    "rr-gaps-unknown-field": before_claims({**GAPS, "terms": "無かった"}),
    "rr-stopped-empty-undeclared": before_claims({"clusters": "照合の前に止めた"}),
    # outcome の語彙は not_run の腕より先に確かめる（語彙外の outcome を「収束を名乗る」と読み違えない）
    "rr-outcome-unknown-with-not-run": together(gate("cold_reader", NOT_RUN), update("convergence", outcome="done")),
    # 結末の決まっていない記録（主張もクラスタも作りかけ）は、作りかけのフィールドより先に結末の不正で落ちる
    "rr-outcome-undecided-midway": together(research({**RESEARCH, "claims": []}), update(clusters=[]),
                                            update("convergence", outcome=None)),
    # convergence とゲートの形の検査。形が崩れた記録を末尾の例外境界（想定外の例外）に落とさず、名指しで落とす
    "rr-convergence-not-object": update(convergence=[]),
    "rr-rounds-total-zero": ends({**RESEARCH_END, "rounds_total": 0}),
    "rr-consecutive-zero-missing": drop("convergence", "consecutive_zero"),
    "rr-gate-not-object": update("gates", rederiver="pass"),
    # ゲートと抜き取りの中のフィールドが無いときは、無いと言う（値の誤りと別の診断）
    "rr-gate-without-reason": drop("gates", "rederiver", "reason"),
    "rr-coldreader-without-rounds": drop("gates", "cold_reader", "rounds"),
    "rr-sampling-without-overturned": drop("sampling", "overturned"),
}

# ---- 診断記録 ----

NODES, DOCTOR_GATES, DOCTOR_END = DOCTOR["nodes"], DOCTOR["gates"], DOCTOR["convergence"]
UNVERIFIED: Node = {
    "key": "断面から生えた新候補（次ラウンド対象）",
    "height": 1,
    "verdict": "unverified",
    "confidence": "hypothesis",
    "weight": None,
    "parent": None,
    "evidence": "走査の断面で観測",
}
FAILED_ROUND: GateRound = {"verdict": "redesign-needed", "findings": 4}

DOCTOR_EDITS: dict[str, Edit] = {
    # 記録の不正（exit 2）
    "dr-drop-nodes": drop("nodes"),
    "dr-bad-verdict": update("nodes", 0, verdict="たぶん推奨"),
    "dr-conditional-without-condition": drop("nodes", 1, "condition"),
    "dr-parent-missing": node(1, {**NODES[1], "parent": "存在しない親"}),
    "dr-scout-unreturned-not-unseen": update("scouts", 0, candidates_returned=False),
    "dr-height-five": node(0, {**NODES[0], "height": 5}),
    "dr-oneshot-on-rejected": update("oneshot", key=NODES[2]["key"]),
    "dr-votes-two": update("oneshot", votes=["票1", "票2"]),
    "dr-votes-missing": drop("oneshot", "votes"),
    "dr-escalation-stale": node(0, {**NODES[0], "weight": "library"}),
    "dr-modcheck-restored-without-note": update(mod_check={"status": "restored"}),
    "dr-rescan-empty": update("rescan", coverage=" "),
    # ゲートの省略・飛ばしは research と同じ表の決まり（record_publish.check_gates）: 省略は必須でない段だけ、飛ばしは止まった記録の必須のゲートだけ
    "dr-standard-without-coldreader": gate("cold_reader", {"status": "not_applicable", "reason": "省いた"}),
    "dr-heavy-without-rederiver": doctor({**DOCTOR, "thickness": "heavy"}),
    "dr-converged-not-run": gate("cold_reader", NOT_RUN),
    "dr-not-run-unrequired": together(gate("rederiver_comparison", NOT_RUN), stopped(DOCTOR_END)),
    "dr-stopped-not-run-ok": together(gate("cartographer_comparison", NOT_RUN), stopped(DOCTOR_END)),
    # 発行の阻害（exit 1）——飽和を名乗ったまま出してはいけない状態
    "dr-unverified-node": doctor({**DOCTOR, "nodes": [*NODES, UNVERIFIED]}),
    "dr-sampling-na": sampling({"status": "not_applicable", "reason": "新規ゼロが自明なので省いた"}),
    "dr-cart-fail": gate("cartographer_comparison", {**DOCTOR_GATES["cartographer_comparison"], "verdict": "redesign-needed"}),
    # 走ったゲートは段に依らず pass が要る（標準段で任意に走らせた rederiver の突合も、落ちたまま飽和を名乗れない）
    "dr-rederiver-fail-standard": gate("rederiver_comparison", {"verdict": "redesign-needed", "reason": "構造差が在る"}),
    "dr-overturned": update("sampling", overturned=2),
    # 停止（未飽和）の正直な申告は発行できる（exit 0）
    "dr-stopped-ok": together(gate("cold_reader", {"rounds": [*DOCTOR_GATES["cold_reader"]["rounds"], FAILED_ROUND]}),
                              stopped(DOCTOR_END, "軽量段の 1 ラウンド打ち切り（設計どおり）")),
}


def write_all(work: pathlib.Path) -> None:
    """壊した研究記録と診断記録の全部を、置き場 `work` に書く"""
    records = merged({name: edited(RESEARCH, edit) for name, edit in RESEARCH_EDITS.items()},
                     {name: edited(DOCTOR, edit) for name, edit in DOCTOR_EDITS.items()})
    for name, record in records.items():
        write_file(work / f"{name}.json", record)
    write_file(work / "deep.json", DEEP_JSON)


if __name__ == "__main__":
    write_all(pathlib.Path(sys.argv[1]))
