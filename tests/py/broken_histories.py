"""review-loop の、周の並びを持つ記録（履歴・周またぎの突合・聞く時・暴走ガード）と、ファイルの名前か中身が記録でない置き場を作る。
書き出すのは broken_records.write_all で、何を見る組かは表（review_record_cases.CASES）の was が持つ。

周はどれも本体の型（record_types.Round）で組む。1 周の形を崩した記録は broken_records.py に置く。
"""
from __future__ import annotations

import typing

from record_edits import DEEP_JSON, merged
from review_rounds import (
    LIMIT, LIMIT_FORK, LIMIT_KEY, MISSING_ORIGIN, PASS, ROUND_1, ROUND_2, ROUND_3, SORT, SORT_KEY, block, quiet_round, with_material,
    unit_key, with_questions, with_review,
)

if typing.TYPE_CHECKING:
    from record_types import Question, ReviewReply, Round, Unit

LIMIT_STAYS = [quiet_round(n, LIMIT) for n in (1, 2, 3)]   # 同じ [block] が 3 周続く

# ---- 雛形の並び ----

FROM_TEMPLATES: dict[str, list[Round]] = {
    "tmpl-1": [ROUND_1],
    "tmpl-12": [ROUND_1, ROUND_2],
    "hist": [ROUND_1, ROUND_2, ROUND_3],
    "hist-gap": [ROUND_1, ROUND_3],
    "hist-return": [ROUND_1, ROUND_2,
                    {**ROUND_3, "units": [*ROUND_3["units"], {"key": ROUND_1["units"][0]["key"], "label": "nit"}]}],
    # 別のレビュー（基準点が違う）の記録が同じディレクトリに残っている。
    "mixed-base": [ROUND_1, {**ROUND_2, "base": "f" * 40}],
}

# ---- 台帳と [block] の周またぎ ----

POOL_KEY = unit_key("src/db/pool.py — 接続プールの上限を設定に出す")
ESCALATED: Question = {**LIMIT_FORK, "status": "escalate"}
DECIDED: Question = {**LIMIT_FORK, "status": "decided", "resolution": "入口に寄せると決めた"}
TYPO_DEPENDS: Question = {**LIMIT_FORK, "depends": [unit_key("src/api/typo.py — 存在しないキー")]}
WAITS_ON_BOTH: Question = {**LIMIT_FORK, "depends": [SORT_KEY]}
NO_ORIGIN_UNIT: Question = {**LIMIT_FORK, "origin": MISSING_ORIGIN}
THRASH: Question = {"key": "新規が出続ける", "kind": "thrash", "status": "held", "reason": "件数が落ちない"}

LEDGER: dict[str, list[Round]] = {
    "block-dropped": [quiet_round(1, LIMIT), quiet_round(2)],
    # defer が 1 ラウンド記録から消えてから [block] で戻る。台帳が隣の 1 ラウンドしか見ないと
    # 新証拠なしで素通りし、しかも「（新規）」と事実に反する注記が付いていた。
    "ledger-gap": [
        quiet_round(1, {"key": POOL_KEY, "label": "suggest", "disposition": "defer", "reason": "共有面を触るので別の変更で扱う"}),
        quiet_round(2),
        quiet_round(3, block(POOL_KEY)),
    ],
    "q-dropped": [with_questions(quiet_round(1, LIMIT), LIMIT_FORK), quiet_round(2, LIMIT)],
    "q-dropped-escalate": [with_questions(quiet_round(1, LIMIT), ESCALATED), quiet_round(2, LIMIT)],
    "q-depends-missing": [with_questions(quiet_round(n, LIMIT, SORT), TYPO_DEPENDS) for n in (1, 2)],
    # 2 周目以降だけに掛けると初回が素通りする。
    "q-origin-missing-round1": [with_questions(quiet_round(1, LIMIT), NO_ORIGIN_UNIT)],
    "q-origin-missing-mid": [quiet_round(1, LIMIT, SORT), *(with_questions(quiet_round(n, LIMIT, SORT), NO_ORIGIN_UNIT) for n in (2, 3))],
    # 縛るのは「まだ聞く気がある問い」だけで、resolved には何も要求しない（緩める向きの 2 本）。
    "q-resolved-origin-gone": [with_questions(quiet_round(1, LIMIT), {
        **LIMIT_FORK, "origin": "src/gone.py — 直って消えたキー", "status": "resolved", "resolution": "修正で形が変わり岐路が消えた"})],
    "q-resolved-split-open": [with_questions(quiet_round(1, LIMIT), {
        "key": "別 PR に積むか", "kind": "split", "origin": LIMIT_KEY, "status": "decided", "reason": "目的の外に見えた",
        "resolution": "目的の内側と分かったので本 PR で直す"})],
    "q-thrash-silent": [quiet_round(1, LIMIT), with_questions(quiet_round(2, LIMIT), THRASH)],
}

# ---- 3 周続いた [block] の、台帳への掲載の要求 ----

STUCK: dict[str, list[Round]] = {
    "q-stuck-unlisted": LIMIT_STAYS,
    # 帰属は前の周から持ち越した保留にだけ付くので、聞く時を見る記録は 2 周以上にする。
    "q-stuck-listed": [LIMIT_STAYS[0], *(with_questions(rec, LIMIT_FORK) for rec in LIMIT_STAYS[1:])],
    # 決着しても出どころが開いているうちは `decided`。**これは台帳から降りていないので要求を満たす**
    # （判断の付いた問いを「未決」と書かされる形が、2 軸に割ったことで消えた）。
    "q-stuck-decided": [*LIMIT_STAYS[:2], with_questions(LIMIT_STAYS[2], DECIDED)],
    # 出どころが開いたまま `resolved` と書くのは記録の不正（2 軸目は記録から判定する）。
    "q-resolved-while-open": [*LIMIT_STAYS[:2], with_questions(LIMIT_STAYS[2], {**DECIDED, "status": "resolved"})],
    "q-stuck-other-kind": [*LIMIT_STAYS[:2], with_questions(LIMIT_STAYS[2], THRASH)],
    "q-stuck-via-depends": [quiet_round(1, LIMIT, SORT), quiet_round(2, LIMIT, SORT), with_questions(
        quiet_round(3, LIMIT, SORT), {**LIMIT_FORK, "origin": SORT_KEY, "depends": [LIMIT_KEY]})],
    # 3 周の窓の**幅**。連鎖が r2・r3 だけなので、窓が 3 周なら要求は立たない（exit 1）。
    # 窓を 2 周に狭めると要求が立って exit 2 になる＝この 1 本が幅を測る。
    "stuck-window-width": [quiet_round(1), *LIMIT_STAYS[1:]],
    # 窓は滑る。同じ連鎖を 1 周のばすと、4 周目の組で初めて要求が立つ。
    "stuck-window-slide": [quiet_round(1), *LIMIT_STAYS[1:], quiet_round(4, LIMIT)],
    # 出どころの域が違えば、値が文字列として同じでも別物である。unit の key をリテラル "R2" に
    # しても、別の域の問い（premise の origin="R2"）はそのユニットを指したことにならない。
    # 平坦な文字列で突き合わせていたとき、これが 3 周続いた [block] の振り分け要求を黙らせる
    # 逃げ道だった（実測で再現）。名前を禁じるチェックでなく、域を持ち回る構造で保証している。
    "domain-separation": [quiet_round(1, block(unit_key("R2"))), quiet_round(2, block(unit_key("R2"))), with_questions(
        with_review(quiet_round(3, block(unit_key("R2"))), "R2", {"status": "premise-invalid", "reason": "解くべき問いが立っていない"}),
        {"key": "前提が立っているか", "kind": "premise", "origin": "R2", "status": "held", "reason": "judge が検算中"})],
}

# ---- 阻害要因の帰属と、聞く時 ----

PURPOSE_UNKNOWN: Question = {"key": "元の目的をどこから取るか", "kind": "unverifiable", "origin": "R1", "status": "held",
                             "reason": "出典①②③のどれも無い"}
NO_PURPOSE = with_questions(
    with_review(quiet_round(1), "R1", {"status": "unverifiable", "reason": "目的テキストの出典が取れない"}), PURPOSE_UNKNOWN)
WHO_RUNS: Question = {"key": "主経路を誰がどこで動かすか", "kind": "awaiting", "origin": "main_path_observation", "status": "held",
                      "reason": "この環境では動かせない"}
PREMISE: Question = {"key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2", "status": "held", "reason": "judge が仮定を検算中"}
PREMISE_FALLS: Question = {**PREMISE, "status": "escalate", "reason": "judge が仮定を実態で確かめた——真"}
NOT_NEEDED: ReviewReply = {"status": "premise-invalid", "reason": "1 デプロイ＝1 リポジトリなら識別子は要らない"}
SORT_FORK: Question = {"key": "並び順をどう直すか", "kind": "fork", "origin": SORT_KEY, "status": "held", "reason": "候補が 2 つ",
                       "options": ["(A) 入口", "(B) 各経路"]}


def _awaits_main_path(number: int, reason: str) -> Round:
    """主経路の観測が人の起動待ちで、その問いを台帳に載せた周"""
    return with_questions(with_material(quiet_round(number), "main_path_observation", {"status": "awaiting_human", "reason": reason}), WHO_RUNS)


def _premise_held(number: int) -> Round:
    """前提不成立の verdict の問いが、まだ保留の周"""
    return with_questions(with_review(quiet_round(number, LIMIT), "R2", {"status": "premise-invalid", "reason": "問いが立っていない"}), PREMISE)


ASKING: dict[str, list[Round]] = {
    "carry-from-human": [NO_PURPOSE, with_review(quiet_round(2), "R1", {
        "status": "carried_over", "from_round": 1, "reason": "再発火条件に当たらないので round 1 の判定を流用"})],
    # 正直な書き方＝同じ値をもう一度書く。諮る義務が続いていることが毎ラウンド数えられる。
    "human-repeat": [NO_PURPOSE, with_questions(
        with_review(quiet_round(2), "R1", {"status": "unverifiable", "reason": "出典は今ラウンドも取れていない"}), PURPOSE_UNKNOWN)],
    "q-material-attribution": [_awaits_main_path(1, "実機が要る"), _awaits_main_path(2, "今も実機が要る")],
    # 短絡すると文言が「前提不成立が確定（escalate）」に変わるので、この期待で status 条件を縛れる。
    "q-premise-not-escalate": [_premise_held(1), _premise_held(2)],
    "q-escalate-not-premise": [with_questions(quiet_round(n, LIMIT), ESCALATED) for n in (1, 2)],
    "q-mixed": [with_questions(quiet_round(n, LIMIT, SORT), LIMIT_FORK) for n in (1, 2)],
    "q-depends": [with_questions(quiet_round(n, LIMIT, SORT), WAITS_ON_BOTH) for n in (1, 2)],
    # 立った周には聞かない。同じ形を 1 周だけにすると、帰属でなく「今ラウンドに立った問い」の印が付く。
    "q-fresh": [with_questions(quiet_round(1, LIMIT, SORT), WAITS_ON_BOTH)],
    "q-premise-escalate": [with_questions(with_review(quiet_round(1, SORT), "R2", NOT_NEEDED), PREMISE_FALLS)],
    # ループが決めた問いは帰属しない＝その阻害は「仕事」。**肯定の文言で確かめる**——
    # 「出ないこと」を見る形にすると、対象が消えても異常終了しても緑になる（実測でそうなった）。
    # 2 周とも held の LIMIT_FORK は帰属するので、decided の SORT_FORK が帰属したら「帰属しない 0 件」になって
    # 文言が変わる。つまりこの 1 本で、decided を数えたら赤くなる。
    "q-resolved-is-work": [
        with_questions(quiet_round(1, LIMIT, SORT), LIMIT_FORK, SORT_FORK),
        with_questions(quiet_round(2, LIMIT, SORT), LIMIT_FORK, {**SORT_FORK, "status": "decided", "resolution": "入口に寄せると決めた"}),
    ],
}

# ---- 問いが動いた周の、R1 の再発火 ----

R1_CARRIED: ReviewReply = {"status": "carried_over", "from_round": 1, "reason": "機構の追加なし"}
ASKED_FIRST = with_questions(quiet_round(1, LIMIT), LIMIT_FORK)
ASKED_SECOND = with_questions(quiet_round(2, LIMIT), LIMIT_FORK)
SWAPPED: Question = {"key": LIMIT_FORK["key"], "kind": "stuck", "origin": LIMIT_KEY, "status": "held", "reason": LIMIT_FORK["reason"]}

REFIRED: dict[str, list[Round]] = {
    "q-new-r1-carried": [quiet_round(1, LIMIT), with_review(ASKED_SECOND, "R1", R1_CARRIED)],
    "q-new-r1-ran": [quiet_round(1, LIMIT), with_review(ASKED_SECOND, "R1", {
        "status": "pass", "reason": "台帳に問いが載ったので再発火。監査した"})],
    "q-carried-r1-carried": [ASKED_FIRST, with_review(ASKED_SECOND, "R1", R1_CARRIED)],
    # 同じ key のまま種類と選択肢を取り替える（key の新規性では捕まらない形）。
    "q-swap-r1-carried": [ASKED_FIRST, with_review(with_questions(quiet_round(2, LIMIT), SWAPPED), "R1", R1_CARRIED)],
    # ループが決めた問いが次の周に未決へ戻る（再燃。key は既出なので「新規」では捕まらない）。
    "q-reopen-r1-carried": [with_questions(quiet_round(1, LIMIT), DECIDED), with_review(ASKED_SECOND, "R1", R1_CARRIED)],
}

# ---- 暴走ガード ----


def _churn(number: int) -> Round:
    """その周だけの [block] が 1 件残る周（同じキーが続かないので stuck の振り分け要求は立たない）"""
    fresh: Unit = block(unit_key(f"src/api/churn.py:step{number} — 周 {number} に出た欠陥"))
    return quiet_round(number, fresh)


def _settled(number: int) -> Round:
    """阻害 0 で P-R まで済んだ周（quiet_round の R3 / R4 は not_applicable なので、そのままだと P-R の飛ばしが阻害に立つ）"""
    return with_review(with_review(quiet_round(number), "R3", PASS), "R4", PASS)


CHURNS = [_churn(n) for n in range(1, 7)]
RUNAWAY: dict[str, list[Round]] = {
    "runaway-4": CHURNS[:4],
    "runaway-5": CHURNS[:5],
    "runaway-6": CHURNS,
    # 5 周目に阻害は消えたが、前の周に在ったので連続 2 ラウンドが立たない（収束していない）。
    "runaway-5-accounting": [*CHURNS[:4], _settled(5)],
    # 残る阻害が全部、前の周から持ち越した保留の問いに帰属している周でも、上限の周の止める訳は暴走ガード。
    "runaway-5-waiting": [with_questions(quiet_round(n, LIMIT), LIMIT_FORK) for n in range(1, 6)],
    "runaway-5-converged": [*CHURNS[:3], _settled(4), _settled(5)],
    "runaway-6-converged": [*CHURNS[:4], _settled(5), _settled(6)],
    # 上限を越えた周に前提不成立が確定した。止める訳は前提不成立が先で、越えた知らせも落とさない。
    "runaway-6-premise": [*CHURNS[:5], with_questions(with_review(CHURNS[5], "R2", NOT_NEEDED), PREMISE_FALLS)],
}

# ---- ファイルの名前か中身が、記録として読めない置き場（名前 → 中身） ----

ODD_FILES: dict[str, dict[str, object]] = {
    # 記録の名前は round-<ASCII の桁>.json だけ。大小・桁の異体字・区切りの軸でずれた綴りも黙って捨てない
    # （最新ラウンドがこの形だと、記録が 1 つ短いまま「連続 2 ラウンド」の判定に乗る）。
    "name-case": {"round-1.json": quiet_round(1), "round-2.JSON": quiet_round(2)},
    "name-unidigit": {"round-\u0661.json": quiet_round(1)},
    "name-tail": {"round-1.json": quiet_round(1), "round_2.json": quiet_round(2)},
    # ドットファイルは OS の成果物なので鳴らさない（退避先のディレクトリは write_all が足す）。
    "name-ok": {"round-1.json": quiet_round(1), ".DS_Store": b"x"},
    "round-zero": {"round-1.json": quiet_round(1), "round-0.json": quiet_round(1)},
    "round-dup": {"round-1.json": quiet_round(1), "round-2.json": quiet_round(2), "round-01.json": quiet_round(1)},
    # UTF-8 として読めない記録（「開けない」「JSON でない」と別の診断になることを縛る）。
    "badenc": {"round-1.json": b'{"base": "\xff\xfe"}'},
    "truncated": {"round-1.json": b'{ "base": '},
    "deep": {"round-1.json": DEEP_JSON},
}

# 持ち越しの from_round は 1 以上・今の周より前（上限の例は broken_records.py の carry-from-future、これは下限の例）。
# 下限が無いと、素材を一度も見ずに「round 0 の判定を流用」で連続 2 ラウンドが成り立つ。
FROM_ROUND_ZERO = [quiet_round(1), with_material(quiet_round(2), "consistency", {"status": "carried_over", "from_round": 0, "reason": "流用"})]


def record_dirs() -> dict[str, dict[str, object]]:
    """記録のディレクトリの名前 → 中のファイルの名前 → 中身（bytes はそのまま、ほかは JSON にして書く）"""
    histories = merged(FROM_TEMPLATES, LEDGER, STUCK, ASKING, REFIRED, RUNAWAY, {"from-round-zero": FROM_ROUND_ZERO})
    files: dict[str, dict[str, object]] = {name: {f"round-{rec['round']}.json": rec for rec in rounds} for name, rounds in histories.items()}
    return merged(files, ODD_FILES)
