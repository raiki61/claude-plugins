"""review-loop の、形の正しい 1 周の記録（record_types.Round）を組む部品。broken_records.py と broken_histories.py が使う。

どの関数も、渡された記録を書き換えずに新しい記録を返す。フィールドは本体の型で組むので、本体の型が変われば型の検査（tests/mypy.ini）が止める。
雛形が本体の型どおりかは、雛形をそのまま検証器に渡す検査（review_record_cases.CASES の tmpl-1・tmpl-12・hist）が見る。
"""
from __future__ import annotations

import json
import pathlib
import typing

if typing.TYPE_CHECKING:
    from record_types import MaterialName, MaterialReply, Question, ReviewName, ReviewReply, Round, Unit, UnitKey

TEMPLATES = pathlib.Path(__file__).resolve().parents[2] / "convergence-loops" / "templates"


def _template(number: int) -> Round:
    rec: Round = json.loads((TEMPLATES / f"round-{number}.example.json").read_text(encoding="utf-8"))
    return rec


ROUND_1, ROUND_2, ROUND_3 = _template(1), _template(2), _template(3)

CLEAN: MaterialReply = {"status": "clean", "checked": "見たが無かった"}
PASS: ReviewReply = {"status": "pass", "reason": "見た"}


def unit_key(text: str) -> UnitKey:
    """根本ユニットの key（本体の型 UnitKey。実行の時はただの字なので、本体を import せずに型だけを付ける）"""
    return typing.cast("UnitKey", text)


def block(key: UnitKey) -> Unit:
    """開いた [block] のユニット"""
    return {"key": key, "label": "block"}


# [block] の根本ユニットと、それを出どころにする保留の問い
LIMIT_KEY = unit_key("src/api/limit.py:apply — 上限が効かない")
SORT_KEY = unit_key("src/api/sort.py:order — 並び順が指定を無視する")
LIMIT, SORT = block(LIMIT_KEY), block(SORT_KEY)
LIMIT_FORK: Question = {"key": "上限をどこで掛けるか", "kind": "fork", "origin": LIMIT_KEY, "status": "held",
                        "reason": "共有面に及ぶ", "options": ["(A) 入口 → 全経路に効く", "(B) 各経路 → 漏れる"]}
MISSING_ORIGIN = unit_key("src/none.py — 無い")   # どの周の units にも defer 台帳にも無い key


def quiet_round(number: int, *units: Unit) -> Round:
    """ユニット `units` のほかに阻害の無い、中立な周。

    round-1 の雛形が持つ「人の起動待ちの素材と、その問い」を外し、**found の素材も落とす**——found が残ると、units を空にした記録に
    「素材が found なのに units が空」という 2 つ目の阻害が常に立ち、帰属を狙った検査が狙いの分岐に決して入らない
    （実測: その形で、当の欠陥を注入しても全件緑のままだった）。"""
    materials = {name: CLEAN if reply["status"] in ("found", "awaiting_human") else reply
                 for name, reply in ROUND_1["materials"].items()}
    return {**ROUND_1, "round": number, "units": list(units), "materials": materials, "questions": []}


def with_questions(rec: Round, *questions: Question) -> Round:
    return {**rec, "questions": list(questions)}


def with_material(rec: Round, name: MaterialName, reply: MaterialReply) -> Round:
    return {**rec, "materials": {**rec["materials"], name: reply}}


def with_review(rec: Round, name: ReviewName, reply: ReviewReply) -> Round:
    return {**rec, "reviews": {**rec["reviews"], name: reply}}
