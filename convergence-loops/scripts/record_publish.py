#!/usr/bin/env python3
"""doctor-record.py と research-record.py が共有する、発行できるかを見る記録の部品。

2 つの記録が同じ形で持つ物——厚みの三段・ゲート・抜き取り・収束の結末——の検査と、阻害要因を数えて発行の可否を言う入口の本体
（`publish_main`）。どの検査も、記録が不正なら record_common.fail で 2 に倒す。値はキー、表示の語は各本の LABELS。
review の記録はこの形を持たない（周ごとの記録の並びで、review_*.py が見る）。
"""
import sys
import typing
from collections.abc import Callable, Container, Iterable, Mapping, Sequence

from cli_base import print_list
from record_common import (
    BLOCKERS_SHOWN, fail, is_one_of, load, require_choice, require_dict, require_int, require_key, require_list, require_objects, require_str,
)
from record_types import Decider, GateReply, GateVerdict, JsonObject, Outcome, PublishRecord, RecordPath, Thickness

__all__ = [
    "DECIDERS", "THICKNESS", "Gate", "check_convergence", "check_gates", "check_lists", "check_outcome", "check_sampling",
    "check_thickness", "choices", "gate_blockers", "not_applicable", "publish_main", "require_record",
]

def require_record(rec: object, path: RecordPath, keys: Iterable[str]) -> JsonObject:
    """記録の最上位が object で、必須のフィールド `keys` が全部在ることを確かめて、その object を返す"""
    if not isinstance(rec, dict):
        fail(f"{path}: 記録の最上位が object でない")
    for key in keys:
        if key not in rec:
            fail(f"{path}: 必須のフィールド '{key}' が無い")
    return rec

def choices(keys: Iterable[str], labels: Mapping[str, str] | None = None) -> str:
    """診断の文に出す、許す値の一覧。表示の語の表 `labels` に在るキーは「キー（語）」の組で、無いキーはキーのまま書く。
    以前は doctor の関数と、2026-12-16 に外した firstread-loop の検証器のその場の式が別々に書き、厚みの一覧は check_thickness の呼ぶ側が組んで渡していた
    （research は語を添えずにキーだけを渡していた）。2026-12-08 にここへ寄せた"""
    labels = labels or {}
    return "/".join(f"{k}（{labels[k]}）" if k in labels else k for k in keys)

def not_applicable(v: object) -> bool:
    """「該当なし」の共通形。理由なしの該当なしは認めない。"""
    if not isinstance(v, dict) or v.get("status") != "not_applicable":
        return False
    reason = v.get("reason")
    return isinstance(reason, str) and bool(reason.strip())

THICKNESS: tuple[Thickness, ...] = typing.get_args(Thickness)   # 薄い順（型の並びのまま。_gate_required が順を読む）
DECIDERS: tuple[Decider, ...] = typing.get_args(Decider)
_GATE_VERDICTS: tuple[GateVerdict, ...] = typing.get_args(GateVerdict)

def check_thickness(rec: JsonObject, path: RecordPath, labels: Mapping[str, str]) -> Thickness:
    """厚みとその決め手を確かめて、厚みを返す。`labels` はその本の表示の語の表（診断の文の許す値に添える）"""
    thickness, decider = rec["thickness"], rec["thickness_decider"]
    if not is_one_of(thickness, THICKNESS):
        fail(f"{path}: 'thickness' が不正: {thickness!r}（{choices(THICKNESS, labels)}）")
    if not is_one_of(decider, DECIDERS):
        fail(f"{path}: 'thickness_decider' が不正: {decider!r}")
    return thickness

class Gate(typing.NamedTuple):
    """ゲートの表の行。**名前で分岐せず、行の属性で分ける**——以前は「cartographer なら重厚だけ必須」「cold_reader なら周の並び」を
    本ごとに名前の if で持ち、止まった run の飛ばし（not_run）は research にだけ足されて doctor には無かった（片側にだけ当てた直し）。"""
    from_: Thickness | None  # 必須になる最も薄い段（THICKNESS のキー。None は必須にしない）
    rounds: bool  # 判定を周ごとの並びで持つか（cold-reader）
    ints: tuple[str, ...]  # 走ったときに要る 0 以上の整数のフィールド
    why: str  # 必須なのに省略したときの訳

def _gate_required(row: Gate, thickness: Thickness) -> bool:
    """その厚みの段で、ゲートが必須か（厚みの三段の表が正本で、段は薄い順に並ぶ）"""
    return row.from_ is not None and THICKNESS.index(thickness) >= THICKNESS.index(row.from_)

def _gate_verdict(row: Gate, v: GateReply) -> GateVerdict:
    """走ったゲートの判定（周の並びなら最後の周）"""
    return v["rounds"][-1]["verdict"] if row.rounds else v["verdict"]

def check_gates[Name: str](given: object, path: RecordPath, table: Mapping[Name, Gate], thickness: Thickness, outcome: Outcome) -> None:
    """記録の gates（`given`）を、ゲートの表 `table`（名前 → Gate）の全部で見る: 省略（not_applicable）は必須でない段だけ、飛ばし（not_run と理由）は止まった記録の必須のゲートだけ、
    走ったゲートは形を見る。**not_run は not_applicable と別の値**——収束を名乗る記録で受けると、走らなかったゲートが緑と区別できなくなる"""
    gates = require_dict(given, f"{path}: 'gates'")
    for g, row in table.items():
        if g not in gates:
            fail(f"{path}: gates に '{g}' が無い")
        v = gates[g]
        required = _gate_required(row, thickness)
        if not_applicable(v):
            if required:
                fail(f"{path}: {thickness} 段でゲート '{g}' を省略している——{row.why}"
                     "（止まった run で走らなかったなら status=not_run と reason）")
        elif _is_not_run(v):
            _check_not_run(g, require_dict(v, f"{path}: gates.{g}"), path, thickness, required, outcome)
        else:
            _check_ran(g, v, path, row)

def _is_not_run(v: object) -> bool:
    """一度も走らずに止まったゲートの返答か"""
    return isinstance(v, dict) and v.get("status") == "not_run"

def _check_not_run(g: str, v: JsonObject, path: RecordPath, thickness: Thickness, required: bool, outcome: Outcome) -> None:
    """飛ばしたゲート 1 つ: 理由が在り、止まった記録の、その段で必須のゲートである"""
    require_str(v, "reason", f"{path}: gates.{g}（not_run）")
    if outcome != "stopped":
        fail(f"{path}: outcome={outcome} の記録でゲート '{g}' を飛ばしている（not_run は outcome=stopped の記録でだけ受ける）")
    if not required:
        fail(f"{path}: {thickness} 段で走らせないゲート '{g}' を飛ばしたと名乗っている（not_applicable と reason で書け）")

def _gates_ran[Name: str](rec: PublishRecord[Name], table: Mapping[Name, Gate]) -> list[tuple[Name, Gate, GateReply]]:
    """走ったゲートの (名前, 行, 返答) の並び（省略と飛ばしを除く。gate_blockers が読む）"""
    return [(g, row, rec["gates"][g]) for g, row in table.items()
            if not not_applicable(rec["gates"][g]) and not _is_not_run(rec["gates"][g])]

def gate_blockers[Name: str](rec: PublishRecord[Name], table: Mapping[Name, Gate], claim: str) -> list[str]:
    """走ったのに pass していないゲートの阻害要因。`claim` は名乗っているもの（収束・飽和）"""
    return [f"{g} が pass していないのに{claim}を名乗っている（{_gate_verdict(row, v)}）"
            for g, row, v in _gates_ran(rec, table) if _gate_verdict(row, v) != "pass"]

def _check_ran(g: str, given: object, path: RecordPath, row: Gate) -> None:
    """走ったゲート 1 つの形。周の並び（row.rounds）なら周ごとの判定と指摘の数、他は判定と理由。row.ints の整数も要る"""
    where = f"{path}: gates.{g}"
    v = require_dict(given, where)
    if row.rounds:
        _check_rounds(require_key(v, "rounds", where), f"{path}: {g}")
    else:
        if require_key(v, "verdict", where) not in _GATE_VERDICTS:
            fail(f"{path}: {g} の verdict が不正: {v['verdict']!r}")
        require_str(v, "reason", where)
    for k in row.ints:
        require_int(v, k, where)

def _check_rounds(rounds: object, gate: str) -> None:
    """周の並び: 空でない配列で、周ごとに判定と指摘の数を持つ"""
    if not isinstance(rounds, list) or not rounds:
        fail(f"{gate} の rounds が空か配列でない: {rounds!r}")
    for at, r in require_objects(rounds, f"{gate} rounds"):
        require_choice(r, "verdict", _GATE_VERDICTS, at)
        require_int(r, "findings", at)

def check_sampling(smp: object, path: RecordPath, field: typing.Literal["sampled_keys", "sampled_ids"], known: Container[str], noun: str) -> None:
    """抜き取りは status=done か「該当なし+理由」。`field` は抜いた物の一覧の鍵、`known` はその母集団、`noun` は診断の呼び名"""
    if not_applicable(smp):
        return
    if not isinstance(smp, dict) or smp.get("status") != "done":
        fail(f"{path}: 'sampling' は status=done か「該当なし+理由」のどちらかの形")
    sampled = require_key(smp, field, f"{path}: sampling")
    if not isinstance(sampled, list) or not sampled:
        fail(f"{path}: sampling.{field} が空か配列でない: {sampled!r}")
    unknown = [s for s in sampled if s not in known]
    if unknown:
        fail(f"{path}: sampling.{field} に無い{noun}: {unknown}")
    require_int(smp, "overturned", f"{path}: sampling")

def check_lists(rec: JsonObject, path: RecordPath, specs: Iterable[tuple[str, tuple[str, ...]]]) -> None:
    """`(フィールド名, 各項に要る文字列のフィールド)` の組ごとに、配列で、各項が object で文字列が埋まっていること"""
    for name, fields in specs:
        for at, item in require_objects(require_list(rec[name], f"{path}: '{name}'"), f"{path}: {name}"):
            for k in fields:
                require_str(item, k, at)

def check_outcome[Ending: str](conv: JsonObject, path: RecordPath, outcomes: Sequence[Ending]) -> Ending:
    """結末が `outcomes` に在ることを確かめて、結末を返す"""
    outcome = require_key(conv, "outcome", f"{path}: convergence")
    if not is_one_of(outcome, outcomes):
        fail(f"{path}: convergence.outcome が不正: {outcome!r}（{'/'.join(outcomes)}）")
    return outcome

def check_convergence[Ending: str](conv: JsonObject, path: RecordPath, outcomes: Sequence[Ending]) -> Ending:
    """周の数・連続ゼロの数・結末と、止まったときの理由を確かめて、結末を返す"""
    require_int(conv, "rounds_total", f"{path}: convergence", 1)
    require_int(conv, "consecutive_zero", f"{path}: convergence")
    outcome = check_outcome(conv, path, outcomes)
    if outcome == "stopped":
        require_str(conv, "stopped_reason", f"{path}: convergence（outcome=stopped）")
    return outcome

def _exit_on_blockers(found: Sequence[str], heading: str, path: RecordPath) -> None:
    """阻害要因 `found` が在れば、見出し（`heading` に件数を付ける）と BLOCKERS_SHOWN 件までの項目を出して 1 で終わる。
    無ければ何もしない。`path` は全部が在る記録の在り処（切った項目の行に書く）。review-record.py は帰属と「聞く時」を
    添えるので、これを使わず review_report.print_blockers が同じ上限で出す"""
    if found:
        print_list(f"{heading} {len(found)} 件:", found, limit=BLOCKERS_SHOWN,
                   rest=f"全部は記録 {path} に在る。出した分を直して打ち直すと次が出る")
        sys.exit(1)

def publish_main[Record: PublishRecord[typing.Any]](
    doc: str | None, validate: Callable[[object, RecordPath], Record], blockers: Callable[[Record], list[str]], unsettled: str, closing: str,
) -> None:
    """doctor と research の main。`validate` は読んだ値を確かめて記録の型で返し、`blockers` はそれを読む。`unsettled` は停止の申告の括弧の中の語、`closing` は阻害が無いときの結びの文"""
    if len(sys.argv) != 2:
        print(doc, file=sys.stderr)
        fail(f"引数は 1 個（受け取った数: {len(sys.argv) - 1}）")

    path = RecordPath(sys.argv[1])
    rec = validate(load(path), path)

    _exit_on_blockers(blockers(rec), "発行を妨げるもの", path)
    if rec["convergence"]["outcome"] == "stopped":
        print(
            f"停止（{unsettled}）の申告つきで発行できる: {rec['convergence']['stopped_reason']}——"
            "諮りたかった内容は散文の冒頭に「要人間判断」として列挙しろ。"
        )
        return
    print("機械で見つけられる発行の阻害は無い。**これは品質・飽和の宣言ではない**——" + closing)
