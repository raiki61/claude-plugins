#!/usr/bin/env python3
"""doctor-loop の実行記録を検証し、最終報告の発行を妨げているものを列挙する。

**このツールは不合格しか宣言しない。** 「阻害なし」は品質・飽和の宣言ではなく、機械で
見つけられる欠落が無いという意味にすぎない。木の妥当性・一撃の筋・散文の質を見るのは
人と cold-reader。

守備範囲は「欠落の検出」——散文の報告で落ちるのは誤りでなく欠落（返答の突合・
抜き取りの結果・変更禁止の確認・再走査の手引き）で、欠落は読んでも見えない。
**飽和の偽装だけを塞ぎ、停止（軽量の打ち切り・上限・stuck・thrash）の正直な申告は
通す**——`convergence.outcome` を "stopped" にして理由を書けば、ゲートの未 pass や
未検証のノードは「未飽和の申告」であって阻害ではない。

使い方:
    python3 doctor-record.py <実行記録.json>

終了コード:
    0  発行を妨げるものなし（品質・飽和の宣言ではない）
    1  発行を妨げるものあり（飽和を名乗りながら条件が揃っていない）
    2  記録が不正（フィールドの欠落・値の不正・読めない・引数が違う）——1 と取り違えるな

契約を担保するのは末尾の例外境界 1 つだけ。**個々の型検査は診断メッセージのために
在るのであって、契約の保証ではない——列挙を増やして塞いだつもりになるな**
（review-record.py が同じ穴で 4 経路漏らした記録を残している）。手書き検証の理由も
兄弟 2 本と同じ: フィールドをまたぐ突合（親参照・重さと増し掛け・厚みとゲートの対応）は
単一スキーマに閉じず、`jsonschema` は README の必須の依存（git・Python・bash）と衝突する。
"""

import os
import sys
import typing
from collections.abc import Collection, Mapping

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))   # 理由は record_common の冒頭の「入口の頭」
from cli_base import utf8_output
import record_common as common
import record_publish as publish
from record_types import (
    Confidence, DoctorGate, DoctorOutcome, DoctorRecord, JsonObject, ModCheck, Node, NodeVerdict, RecordPath, Weight,
)

utf8_output()

# ここが正本で、手順書は列挙を持たない（二重管理を避ける）。
# 「未検証」は判定の不在（フィールドの初期値）——停止した実行でだけ記録に残ってよい。
NODE_VERDICTS: tuple[NodeVerdict, ...] = typing.get_args(NodeVerdict)
# 判定ごとに追加で要求するフィールド。成立条件のない条件付き・理由のない棄却・
# 確認手段のない検証不能・決着先のない既決着は、いずれも不完全な判定。
VERDICT_FIELDS: dict[NodeVerdict, tuple[str, ...]] = {
    "recommended": (),
    "conditional": ("condition",),
    "rejected": ("reason",),
    "unverifiable": ("needs",),
    "factually_wrong": ("reason",),
    "already_settled": ("settled_by",),
    "split_verdict": ("reason",),
    "unverified": (),
}
common.require_words("判定ごとに要るフィールド", VERDICT_FIELDS, NODE_VERDICTS)
# 採用候補になる判定（採用一覧に載り、一撃に選べる）
ADOPTABLE: tuple[NodeVerdict, ...] = ("recommended", "conditional")
CONFIDENCES: tuple[Confidence, ...] = typing.get_args(Confidence)
WEIGHTS: tuple[Weight, ...] = typing.get_args(Weight)
ESCALATION_WEIGHTS: tuple[Weight, ...] = ("library", "architecture")  # 増し掛け（独立 3 票）の対象
OUTCOMES: tuple[DoctorOutcome, ...] = typing.get_args(DoctorOutcome)
MOD_CHECKS: tuple[ModCheck, ...] = typing.get_args(ModCheck)
# ゲートと、必須になる段（厚みの三段の表が正本: cartographer の突合と cold-reader は標準以上、rederiver の突合は重厚だけ）。
# 検査は record_publish.check_gates が行の属性で分ける（名前で分岐しない）
GATES: dict[DoctorGate, publish.Gate] = common.table_rows("ゲート", typing.get_args(DoctorGate), lambda: {
    "cartographer_comparison": publish.Gate("standard", rounds=False, ints=(), why="これ無しで「掘り尽くした」を名乗るな"),
    "cold_reader": publish.Gate("standard", rounds=True, ints=(), why="初見の読み手なしで報告を出すな"),
    "rederiver_comparison": publish.Gate("heavy", rounds=False, ints=(), why="重厚段は独立再導出の突合までを含む段"),
})
FEASIBILITY = ("high", "medium", "low")
# 消化の三分類
TRIAGE_CLASSES = ("discretion", "verification_decides", "human_only")
# **値は ASCII のキーで持ち、比べる。** 日本語の語は人に見せる表示で、キーから引く（docs/standards/machine-readable-values.md の
# 決まり 3）。以前は値そのものが日本語の語（推奨・軽量など）で、文言を直すと記録と検証器の比較が黙って割れた
LABELS = {
    "recommended": "推奨", "conditional": "条件付き", "rejected": "棄却", "unverifiable": "検証不能",
    "factually_wrong": "事実誤り", "already_settled": "既決着", "split_verdict": "判定不一致", "unverified": "未検証",
    "certain": "確実", "likely": "有力", "hypothesis": "仮説",
    "mechanical_small": "機械検証可能・小", "behavior_medium": "振る舞いに触れる・中", "library": "ライブラリ級",
    "architecture": "構成変更級",
    "light": "軽量", "standard": "標準", "heavy": "重厚", "requester": "依頼者指定", "default": "既定",
    "high": "高", "medium": "中", "low": "低",
}
common.require_words("表示の語", LABELS, (*NODE_VERDICTS, *CONFIDENCES, *WEIGHTS, *publish.THICKNESS, *publish.DECIDERS, *FEASIBILITY))


REQUIRED = (
    "area",
    "thickness",
    "thickness_decider",
    "scouts",
    "unseen",
    "nodes",
    "oneshot",
    "triage",
    "ledger_candidates",
    "out_of_scope",
    "sampling",
    "gates",
    "convergence",
    "mod_check",
    "process",
    "rescan",
)


def _check_scouts(rec: JsonObject, path: RecordPath) -> None:
    """scout の返答と「見ていない範囲」の突合（validate の一部）"""
    # 返答の突合。返答を欠いた scout の面積は「見ていない範囲」に載っていなければ
    # ならない——欠落を「見つからなかった」と読む誤りを等式で塞ぐ。
    scouts = common.require_list(rec["scouts"], f"{path}: 'scouts'")
    if not scouts:
        common.fail(f"{path}: 'scouts' が空——走査なしの報告は診断ではない")
    unseen = common.require_str_list(rec["unseen"], f"{path}: 'unseen'")
    for at, s in common.require_objects(scouts, f"{path}: scouts"):
        area = common.require_str(s, "area", at)
        lens = common.require_str(s, "lens", at)
        returned = common.require_bool(s, "candidates_returned", at)
        diag = common.require_bool(s, "diagnosis_returned", at)
        if not (returned and diag) and area not in unseen:
            common.fail(
                f"{path}: scout（{area}×{lens}）の返答が欠けているのに"
                "「見ていない範囲」に載っていない——欠落を「見つからなかった」と読むな"
            )


def _check_nodes(rec: JsonObject, path: RecordPath) -> dict[str, Node]:
    """ノード: キーの重複・高さ・判定ごとに要るフィールド・確度・重さ・採用候補の検証計画と固定化案・親の実在（validate の一部）。
    キー → ノードを返す（一撃と抜き取りの検査が読む）"""
    nodes: dict[str, Node] = {}
    for at, n in common.require_objects(common.require_list(rec["nodes"], f"{path}: 'nodes'"), f"{path}: nodes"):
        key = common.require_str(n, "key", at)
        if key in nodes:
            common.fail(f"{path}: ノードのキー '{key}' が重複（安定キーは突合に使うため一意）")
        nodes[key] = _check_node(n, f"{path}: ノード '{key}'")
    for key, node in nodes.items():
        parent = node.get("parent")
        if parent is not None and parent not in nodes:
            common.fail(f"{path}: ノード '{key}' の parent '{parent}' が nodes に無い")
    return nodes


def _check_node(n: JsonObject, where: str) -> Node:
    """ノード 1 件: 高さ・判定ごとに要るフィールド・確度・根拠・重さ・採用候補の検証計画と固定化案を確かめて、ノードの型で返す（_check_nodes の一部）"""
    if common.require_int(n, "height", where, 1) > 4:
        common.fail(f"{where} の height が 4 を超えている（高さは固定 4 段）")
    verdict = common.require_choice(n, "verdict", NODE_VERDICTS, where)
    for field in VERDICT_FIELDS[verdict]:
        common.require_str(n, field, f"{where}（verdict={verdict}）")
    common.require_choice(n, "confidence", CONFIDENCES, where, publish.choices(CONFIDENCES, LABELS))
    common.require_str(n, "evidence", where)
    # 重さは scout が付けるフィールド。prospector 生成の親は null でよい（増し掛けの対象外）。
    if n.get("weight") is not None:
        common.require_choice(n, "weight", WEIGHTS, where)
    if verdict in ADOPTABLE:
        # 採用一覧に載るノードは検証計画と固定化案を欠かせない（「検証済み」は名乗れない）。
        common.require_str(n, "verification_plan", where)
        common.require_str(n, "fixation", where)
    return typing.cast(Node, n)


def _check_oneshot(one: object, path: RecordPath, nodes: Mapping[str, Node]) -> None:
    """一撃: 選定の記録か「該当なし+理由」で、選んだノードが推奨・条件付きで、票が 3 つ（validate の一部）"""
    if publish.not_applicable(one):
        return
    if not isinstance(one, dict):
        common.fail(f"{path}: 'oneshot' は選定の記録か「該当なし+理由」のどちらかの形")
    where = f"{path}: oneshot"
    key = common.require_str(one, "key", where)
    if key not in nodes:
        common.fail(f"{where} のノード '{key}' が nodes に無い")
    if nodes[key]["verdict"] not in ADOPTABLE:
        common.fail(f"{path}: 一撃に選べるのは推奨・条件付きのノードだけ（'{key}' は {nodes[key]['verdict']}）")
    common.require_int(one, "descendants", where)
    common.require_int(one, "descendants_with_unverifiable", where)
    common.require_choice(one, "feasibility", FEASIBILITY, where, publish.choices(FEASIBILITY, LABELS))
    votes = common.require_key(one, "votes", where)
    if not common.is_str_list(votes) or len(votes) != 3:
        common.fail(f"{where} の votes は 3 票の文字列——prospector が自分の統合を自分で確定するな")


def _check_triage(rec: JsonObject, path: RecordPath, nodes: Collection[Node]) -> None:
    """消化の三分類: 各分類が文字列の配列で、採用候補があるなら全部は空でない（validate の一部）"""
    tri = common.require_dict(rec["triage"], f"{path}: 'triage'")
    sorted_out = [common.require_str_list(common.require_key(tri, k, f"{path}: triage"), f"{path}: triage.{k}") for k in TRIAGE_CLASSES]
    adoptable = sum(n["verdict"] in ADOPTABLE for n in nodes)
    if adoptable and not any(sorted_out):
        common.fail(f"{path}: 採用候補が {adoptable} 件あるのに消化の三分類が全部空")


def _check_mod_check(rec: JsonObject, path: RecordPath) -> None:
    """変更禁止の機械確認の状態と、clean でないときの注記（validate の一部）"""
    # 変更禁止の機械確認は必須フィールド——確認せずに「変更していない」と書かせない。
    mc = common.require_dict(rec["mod_check"], f"{path}: 'mod_check'")
    status = common.require_key(mc, "status", f"{path}: mod_check")
    if not common.is_one_of(status, MOD_CHECKS):
        common.fail(f"{path}: 'mod_check' の status は clean / restored / unavailable のいずれか: {status!r}")
    if status != "clean":
        common.require_str(mc, "note", f"{path}: mod_check（status={status}）")


def _check_process(rec: JsonObject, path: RecordPath, nodes: Collection[Node]) -> None:
    """process: 引き直しの数と、増し掛けの対象ゼロの理由（validate の一部）"""
    proc = common.require_dict(rec["process"], f"{path}: 'process'")
    common.require_int(proc, "rerolls", f"{path}: process")
    # 増し掛け（独立 3 票）の対象ゼロは「その旨と重さの根拠」の明示が要る——
    # 選定ゼロで素通りする降格の禁止（P2b）。
    if not any(n.get("weight") in ESCALATION_WEIGHTS for n in nodes):
        common.require_str(proc, "escalation_zero_reason", f"{path}: process（増し掛けの対象がゼロ）")
    elif proc.get("escalation_zero_reason"):
        common.fail(f"{path}: 増し掛けの対象があるのに escalation_zero_reason がある（申告の腐り）")


def _check_rescan(rec: JsonObject, path: RecordPath) -> None:
    """再走査の手引き: 被覆の指定とツールの一覧（validate の一部）"""
    # 再走査の手引き——候補は腐るが被覆の指定は腐らない。報告を捨てても掘り直せる形。
    rs = common.require_dict(rec["rescan"], f"{path}: 'rescan'")
    common.require_str(rs, "coverage", f"{path}: rescan（面積×レンズ×層の指定）")
    common.require_str_list(common.require_key(rs, "instruments", f"{path}: rescan"), f"{path}: rescan.instruments")


def validate(given: object, path: RecordPath) -> DoctorRecord:
    """読んだ値を確かめて、記録の型で返す。どの検査が先に落ちるかで出る診断が決まるので、順を変えない"""
    # 型を見るのは診断メッセージを具体的にするため（保証は末尾の境界。冒頭 docstring 参照）。
    rec = publish.require_record(given, path, REQUIRED)

    common.require_str(rec, "area", path)
    thickness = publish.check_thickness(rec, path, LABELS)
    _check_scouts(rec, path)
    nodes = _check_nodes(rec, path)
    _check_oneshot(rec["oneshot"], path, nodes)
    _check_triage(rec, path, nodes.values())
    publish.check_lists(rec, path, (
        ("ledger_candidates", ("claim", "reason", "revisit", "evidence")),
        ("out_of_scope", ("finding",)),
    ))
    publish.check_sampling(rec["sampling"], path, "sampled_keys", nodes, "ノード")
    conv = common.require_dict(rec["convergence"], f"{path}: 'convergence'")
    outcome = publish.check_convergence(conv, path, OUTCOMES)
    publish.check_gates(rec["gates"], path, GATES, thickness, outcome)   # 止まった記録でだけ飛ばし（not_run）を受けるので、結末を先に見る
    _check_mod_check(rec, path)
    _check_process(rec, path, nodes.values())
    _check_rescan(rec, path)
    return typing.cast(DoctorRecord, rec)


def blockers(rec: DoctorRecord) -> list[str]:
    """**飽和を名乗る記録だけを疑う。** outcome=stopped は未飽和の正直な申告
    （軽量の打ち切り・上限・stuck・thrash）であり、阻害でない。"""
    if rec["convergence"]["outcome"] == "stopped":
        return []

    out = [f"ノード '{n['key']}' が未検証のまま——飽和は全ノードに判定が付いてから"
           for n in rec["nodes"] if n["verdict"] == "unverified"]

    smp = rec["sampling"]
    if smp["status"] == "not_applicable":
        out.append("飽和を名乗るなら抜き取り検査が要る（該当なしでは飽和を宣言できない）")
    elif smp["overturned"] > 0:
        out.append(f"抜き取りで判定が {smp['overturned']} 件覆っている——飽和ではない")

    # 飽和の三条件の「欠けていない」は cartographer の突合が測る（p4-saturation.md）ので、省略できる軽量段でも飽和は名乗れない
    if publish.not_applicable(rec["gates"]["cartographer_comparison"]):
        out.append("cartographer の突合なしで飽和を名乗っている——これ無しで「掘り尽くした」を名乗るな")
    return out + publish.gate_blockers(rec, GATES, "飽和")


def main() -> None:
    publish.publish_main(__doc__, validate, blockers, "未飽和",
                 "木の妥当性・一撃の筋・記録に載らない懸念は人と cold-reader が見ろ。")


if __name__ == "__main__":
    common.run(main)   # 終了コードの契約を担保する例外境界（理由は冒頭 docstring）
