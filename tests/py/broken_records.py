"""記録の検証器 review-record.py に渡す「壊した記録」を作る（作り方の正本はここと、周の並びを持つ broken_histories.py）。

- `write_all(<置き場>)` が、1 件につき記録のディレクトリを 1 つ、置き場（在る空のディレクトリ）の下に書く。読むのは test_review_record.py の work の fixture。
  何が不正かは、表（review_record_cases.CASES）と検証器の診断の文が持つ
- 「壊すと落ちる」ことまで確かめないと、検証が空振りしても合格になる（fail-open）。まとめて作ってよいのは素材だけで、検査はケースごとに
  分けたままにする（合否が個別に報告されることが要件）
- 本体の型（record_types.py）で書ける値は、下の whole・material・review・worktree・asks・adds・unit を通す。record_edits の update・drop・append を
  直に使うのは、フィールドを消す・違う型の値を入れるという、型に書けない壊し方だけ
"""
from __future__ import annotations

import pathlib
import typing

import broken_histories
from record_edits import Edit, Where, append, drop, edited, merged, together, update, without, write_file
from review_rounds import LIMIT, LIMIT_KEY, MISSING_ORIGIN, ROUND_1, ROUND_2, ROUND_3, block, unit_key, with_material

if typing.TYPE_CHECKING:
    from record_types import MaterialName, MaterialReply, Question, ReviewName, ReviewReply, Round, Unit, WorktreeCheck

DEFER = Where("disposition", "defer")
NIT = Where("label", "nit")
DEFER_2, DEFER_3 = (next(u for u in rec["units"] if u.get("disposition") == "defer") for rec in (ROUND_2, ROUND_3))   # 各周の、最初の defer
DEFER_KEY = DEFER_2["key"]
NIT_KEY = next(u["key"] for u in ROUND_2["units"] if u["label"] == "nit")
PAST_BLOCK_KEY = ROUND_1["units"][0]["key"]


def whole(rec: Round) -> Edit:
    """記録の全部のフィールドを、型どおりの記録で上書きする。ほかの直しと並べるときは先に置く"""
    return update(**rec)


def worktree(**given: typing.Unpack[WorktreeCheck]) -> Edit:
    """作業ツリーの突合を、型どおりの返答に置き換える"""
    return update(worktree_check=given)


def unit(at: int | Where, given: Unit) -> Edit:
    """`at` に在るユニットを、型どおりのユニットで上書きする"""
    return update("units", at, **given)


def material(name: MaterialName, **reply: typing.Unpack[MaterialReply]) -> Edit:
    """素材の返答を、型どおりのフィールドで上書きする（渡さなかったフィールドは残る）"""
    return update("materials", name, **reply)


def review(name: ReviewName, **reply: typing.Unpack[ReviewReply]) -> Edit:
    """R1〜R4 の返答を、型どおりのフィールドで上書きする（渡さなかったフィールドは残る）"""
    return update("reviews", name, **reply)


def asks(question: Question) -> Edit:
    """型どおりの問いを台帳に足す"""
    return append("questions", item=question)


def adds(unit: Unit) -> Edit:
    """型どおりのユニットを足す"""
    return append("units", item=unit)


# ---- round-2 を壊し、round-1 の雛形と突合する ----

# 値かフィールドを 1 つだけ壊す。個別のフィールドの検査を発火させる
VALUES: dict[str, Edit] = {
    "drop-material": drop("materials", "hygiene"),
    "drop-defer-reason": drop("units", DEFER, "reason"),
    "drop-base": drop("base"),
    "drop-round": drop("round"),
    "bad-base": whole({**ROUND_2, "base": "1" * 40}),
    "bad-round": whole({**ROUND_2, "round": 9}),
    "bad-status": update("materials", "hygiene", status="probably-fine"),
    "clean-without-checked": drop("materials", "hygiene", "checked"),
    # 中身の在る値でも、文か配列でなければ「空」と言わずに型を言う（review_checks.require_fields）
    "checked-object": update("materials", "hygiene", checked={"何を": "見た"}),
    # ラベルと key の検査は、消えても記録が「阻害要因なし（exit 0）」で通ってしまう
    # ——[block] が黙って数えられなくなる、このツールの存在理由そのものの穴。
    "bad-label": update("units", 0, label="blocker"),
    "drop-key": drop("units", 0, "key"),
    # key は周をまたぐ突合の識別子なので、文字列だけ（数で書くと、次の周に文字列で書いた同じ key と別の物になる）
    "key-number": update("units", 0, key=230),
    # R1〜R4 の verdict。フィールドごと無い・1 つ欠ける・語彙外・役に許されない値。
    "drop-reviews": drop("reviews"),
    "drop-review-R3": drop("reviews", "R3"),
    "bad-review-status": update("reviews", "R1", status="looks-fine"),
    "review-only-R2": review("R1", status="premise-invalid"),
    "review-only-R34": review("R1", status="not_applicable"),
    "pass-without-reason": drop("reviews", "R3", "reason"),
    # 持ち越し。from_round が無い・今ラウンド以降を指す・前ラウンドに判定が無い素材から持ち越す。
    "carry-without-from": drop("materials", "prior_decisions", "from_round"),
    "carry-from-future": material("prior_decisions", status="carried_over", from_round=2),
    "carry-from-not-applicable": material("procedure_trace", status="carried_over", from_round=1, reason="前と同じ"),
    # P1 の前後の作業ツリーの突合。書かない・語彙の外・戻したのに何を戻したかが無い。
    "drop-worktree-check": drop("worktree_check"),
    "bad-worktree-status": update(worktree_check={"status": "probably-same"}),
    "restored-without-what": worktree(status="restored"),
}
# 「型が違う」系（round-below-one は、同じ round のフィールドの範囲）。値の書き換えだけでは個別の型検査が一度も発火しない。
TYPES: dict[str, Edit] = {
    "bad-round-type": update(round="2"),
    "bad-round-bool": update(round=True),
    "round-below-one": whole({**ROUND_2, "round": -100}),
    "bad-materials-type": update(materials=[]),
    "bad-units-type": update(units={}),
    "bad-unit-type": update(units=["not-an-object", *ROUND_2["units"][1:]]),
    "bad-reviews-type": update(reviews=[]),
    "bad-from-round-type": update("materials", "prior_decisions", from_round="1"),
    "bad-worktree-type": update(worktree_check=True),
    "bad-scalars-type": update(scalars=["oops"]),
    # `"scalars": null` は JSON として正当。境界の「想定外の例外」に倒さず、書き手に何を直せばよいかを伝える診断が要る
    "null-scalars": update(scalars=None),
    # 個別の検査を通り抜け、末尾の例外境界だけが受け止める
    "unhashable-status": update("materials", "hygiene", status=["found"]),
}

# 問いの台帳（1 ラウンド内）。下の型どおりの問いを土台に、確かめる所に要るフィールドだけを変える
RULE: Question = {"key": "x", "kind": "rule", "origin": NIT_KEY, "status": "held", "reason": "r"}
FORK: Question = {**RULE, "kind": "fork", "origin": DEFER_KEY, "options": ["(A) a", "(B) b"]}
SPLIT: Question = {**RULE, "key": "別 PR に積むか", "kind": "split", "reason": "目的の外"}
AWAITING: Question = {"key": "主経路を誰がどこで動かすか", "kind": "awaiting", "origin": "main_path_observation",
                      "status": "held", "reason": "動かせない"}
MAIN_PATH_AWAITS = material("main_path_observation", status="awaiting_human", reason="実機が要る")

QUESTIONS: dict[str, Edit] = {
    "q-split-on-do-now": together(asks({**SPLIT, "origin": DEFER_KEY}), unit(DEFER, {**DEFER_2, "disposition": "do-now"})),
    # do-now でなく **label が block** の腕。上の q-split-on-do-now は suggest/do-now しか通さない。
    "q-split-on-block": together(adds(LIMIT), asks({**SPLIT, "origin": LIMIT_KEY})),
    "q-bad-kind": append("questions", item={**RULE, "kind": "skip"}),
    "q-bad-status": append("questions", item={**RULE, "status": "pending"}),
    "q-without-reason": append("questions", item=without(RULE, "reason")),
    "q-fork-one-option": asks({**FORK, "options": ["(A) だけ"]}),
    "q-resolved-without-resolution": asks({**RULE, "status": "resolved"}),
    "q-origin-missing": asks({**FORK, "origin": MISSING_ORIGIN}),
    "q-awaiting-unlisted": together(whole({**ROUND_2, "questions": []}), MAIN_PATH_AWAITS),
    "q-awaiting-origin-clean": asks({**RULE, "kind": "awaiting", "origin": "hygiene"}),
    "q-review-unlisted": review("R1", status="unverifiable", reason="出典が無い"),
    "q-premise-origin-mismatch": asks({**RULE, "kind": "premise", "origin": "R2"}),
    "q-dup-key": together(asks(RULE), asks(RULE)),
    "q-unit-unknown-field": update("units", NIT, dispositon="defer"),
    "q-not-list": update(questions={}),
    "q-drop": drop("questions"),
    # 腕が無いと、検査を消しても全件緑になる（実測で 6 本がそうだった）。どれも「記録を静かに間違わせる」向きなので、1 本ずつ赤を見る。
    "q-not-object": append("questions", item="問い"),
    "q-no-key": append("questions", item=without(RULE, "key")),
    "q-key-number": append("questions", item={**RULE, "key": 230}),
    # 出どころ・選択肢の形は、種類と状態に依らず見る（決着した問いの出どころは実在を見ないので、ここで見ないと素通りする）
    "q-origin-list": append("questions", item={**RULE, "origin": [NIT_KEY]}),
    "q-origin-number-resolved": append("questions", item={**RULE, "origin": 230, "status": "resolved", "resolution": "決めた"}),
    "q-options-type-not-fork": append("questions", item={**RULE, "options": "(A) と (B)"}),
    "q-empty-reason": asks({**RULE, "reason": ""}),
    "q-depends-type": append("questions", item={**RULE, "depends": "まとめて 1 本の文字列"}),
    "q-fork-options-type": append("questions", item={**FORK, "options": "(A) と (B)"}),
    "q-origin-field-missing": append("questions", item={**without(RULE, "origin"), "kind": "stuck"}),
    "q-awaiting-origin-not-material": asks({**RULE, "kind": "awaiting", "origin": "main_path"}),
    "q-review-origin-not-r": asks({**RULE, "kind": "premise", "origin": "R9"}),
    # thrash は出どころを持たない種類。origin を許すと、帰属と stuck の縛りをそこから外せる。
    # **depends も同じ入口**——origin だけ塞いでいたとき、ここから開いた [block] 全件に帰属が付いた。
    "q-thrash-with-origin": asks({**RULE, "kind": "thrash"}),
    "q-thrash-with-depends": together(adds(LIMIT), asks({"key": "x", "kind": "thrash", "status": "held", "reason": "r",
                                                         "depends": [LIMIT_KEY]})),
    # options / depends の「要素の型・空文字」（個数の不足と「配列でない」は上の腕）。
    "q-fork-options-empty-item": asks({**FORK, "options": ["(A) a", ""]}),
    "q-depends-item-type": append("questions", item={**RULE, "depends": [1]}),
    # 逆向きの掲載要求（人に諮る verdict は台帳に載っていること）の premise 側。unverifiable 側は q-review-unlisted
    "q-premise-unlisted": review("R2", status="premise-invalid", reason="解くべき問いが立っていない"),
    # 非 unit 域の depends も実在検査に掛かる（綴り違いが黙って無効にならない）。
    "q-awaiting-depends-missing": together(MAIN_PATH_AWAITS, asks({**AWAITING, "depends": [unit_key("src/typo.py — 存在しないキー")]})),
    # 逆向きの対応表のうち unverifiable 側（premise 側は q-premise-origin-mismatch が見ている）。
    "q-review-origin-status-unverifiable": asks({**RULE, "kind": "unverifiable", "origin": "R2"}),
    # 開いたユニットへの帰属禁止は origin だけでなく depends にも当たる。origin を許される先
    # （nit）にしておいて depends から開いた [block] を掴むのが、塞ぎ残しの当の形。
    "q-no-open-via-depends": together(adds(LIMIT), asks({**RULE, "key": "どの観点を見直すか", "reason": "同じ指摘が新証拠なく再燃",
                                                         "depends": [LIMIT_KEY]})),
    # 逆向きの掲載要求も未決で数える。閉じた問いを置いても、素材が人の起動待ちなら満たされない。
    "q-awaiting-listed-resolved": together(MAIN_PATH_AWAITS, asks({**AWAITING, "status": "resolved", "reason": "起動できなかった",
                                                                   "resolution": "テスト用設定で起動できる"})),
}

# ---- round-3 を壊し、round-2 と突合する。連鎖・defer 台帳・P-R の飛ばし・停止条件は、2 ラウンド目以降の記録でしか発火しない ----

ACROSS: dict[str, Edit] = {
    # 前ラウンドが round 1 から持ち越しているのに、今ラウンドが round 2 からと書く。
    "carry-chain-broken": material("prior_decisions", status="carried_over", from_round=2),
    # R1 は「台帳に問いが載った周」なので round-3 の雛形では pass。持ち越しの連鎖は R2 で見る。
    "review-carry-chain-broken": review("R2", status="carried_over", from_round=1),
    # 前ラウンドで defer と確定したキーが、新証拠なしに [block] へ上がる。
    "reopen-without-evidence": unit(DEFER, {**DEFER_3, "label": "block"}),
    # 新証拠つきの再審は記録として正しく、阻害要因（exit 1）として出る。
    "reopen-with-evidence": unit(DEFER, {**DEFER_3, "label": "block", "reopen_evidence": "本番ログで上限超過のクエリを 3 件観測"}),
    # 阻害要因ゼロなのに R3 が未実施——P-R を飛ばした形。
    "skip-PR": review("R3", status="not_applicable", reason="到達せず"),
    "redesign": review("R2", status="redesign-needed", reason="機構の規模が実態に対して大きい"),
    # 人に諮る verdict は台帳に問いとして載っていること（載っていない形は q-review-unlisted）。
    "premise-invalid": together(
        review("R2", status="premise-invalid", reason="1 デプロイ 1 リポジトリなので記録する問いが無い"),
        asks({"key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2", "status": "held", "reason": "judge が仮定を検算中"})),
    "unverifiable": together(
        review("R2", status="unverifiable", reason="目的テキストの出典が無い"),
        asks({"key": "元の目的をどこから取るか", "kind": "unverifiable", "origin": "R2", "status": "held", "reason": "出典が無い"})),
    "review-not-run": review("R4", status="not_run", reason="時間切れ"),
    # 前ラウンドの [block] キーがそのまま残る（stuck。前の周は PREVIOUS_ROUND_2）。3 周続くので台帳への記載も要る（無い形は q-stuck-unlisted）。
    "stuck": together(
        adds(block(PAST_BLOCK_KEY)),
        asks({"key": "分岐の統合が 2 周直しても残る——処方の誤りか設計か", "kind": "stuck", "origin": PAST_BLOCK_KEY,
              "status": "held", "reason": "2 周連続で残った"})),
    # defer のキーが今ラウンドの記録から消えた——台帳には残ることを出力で知らせる。
    "defer-dropped": drop("units", DEFER),
    # 素材の「人の起動待ち」「やるべきだったが飛ばした」。このループが塞いだと主張する穴（無言の省略を「なし」と誤認する）の当の腕
    "material-awaiting": together(
        material("consistency", status="awaiting_human", reason="grader が権限エラーで起動できなかった"),
        asks({"key": "整合性の grader を誰が起動するか", "kind": "awaiting", "origin": "consistency", "status": "held",
              "reason": "権限エラー"})),
    "material-not-run": material("hygiene", status="not_run", reason="時間切れで飛ばした"),
    # 突合を取らなかった周は、ほかに阻害が無くても収束しない（round-3 の雛形は阻害 0 なので、exit 1 はこの 1 件だけから来る）。
    "worktree-not-run": worktree(status="not_run", reason="P1 の前に取り忘れた"),
    # 同じ key が 1 ラウンドに 2 つ在ると、履歴も台帳も後勝ちで潰れる。
    "dup-key": adds(ROUND_3["units"][0]),
    # 「見つけた」と書いた素材が在るのに units が空。units を空にすると、今ラウンドに初出の defer（split の origin）は台帳にも無くなるので、
    # その問いだけ外す（前ラウンドから続く fork は defer 台帳に origin が在るので残せる）。
    "found-no-units": together(
        whole({**ROUND_3, "units": [], "questions": [q for q in ROUND_3["questions"] if q["kind"] != "split"]}),
        material("local_review", status="found", count=3, detail="欠陥レビューが 3 件返した")),
}
# 前の周に、雛形でない round-2 を置く記録
PREVIOUS_ROUND_2: dict[str, Round] = {"stuck": {**ROUND_2, "units": [*ROUND_2["units"], block(PAST_BLOCK_KEY)]}}

# ---- round-1 だけの記録 ----

FIRST: dict[str, Edit] = {
    # 初回に持ち越しは書けない（from_round が指せるラウンドが無い）。
    "r1-carry": review("R1", status="carried_over", from_round=1, reason="前と同じ"),
    # 数で書くフィールドの 0 は「見たが 0 件」で正当。文で書くフィールドは、縮退値でも数でも「埋まっている」にならない
    "count-zero": material("local_review", status="found", count=0, detail="0 件だった"),
    "checked-empty": whole(with_material(ROUND_1, "consistency", {"status": "clean", "checked": ""})),
    "checked-false": update("materials", consistency={"status": "clean", "checked": False}),
    "checked-number": update("materials", consistency={"status": "clean", "checked": 0}),
}


def _record_dirs() -> dict[str, dict[str, object]]:
    """記録のディレクトリの名前 → 中のファイルの名前 → 中身。

    壊した周より前の周を無傷の雛形で埋めるのは、突合（base の一致・持ち越しの連鎖・defer 台帳・残存）を発火させる壊し方があるため。
    round のフィールドそのものを壊した記録も、ファイルの名前は壊す前の番号に置く——検証器は、名前の番号と中身の round が違うと
    落とす前に 1 周の形を見るので、狙った検査は変わらず発火する。"""
    return merged(
        {name: {"round-1.json": edited(ROUND_1, edit)} for name, edit in FIRST.items()},
        {name: {"round-1.json": ROUND_1, "round-2.json": edited(ROUND_2, edit)} for name, edit in merged(VALUES, TYPES, QUESTIONS).items()},
        {name: {"round-1.json": ROUND_1, "round-2.json": PREVIOUS_ROUND_2.get(name, ROUND_2), "round-3.json": edited(ROUND_3, edit)}
           for name, edit in ACROSS.items()},
        # 最上位が object でない記録は、直し（object のフィールドを書き換える）の形に乗らない
        {"not-object": {"round-1.json": ["not", "an", "object"]}},
        broken_histories.record_dirs(),
    )


def write_all(work: pathlib.Path) -> None:
    """壊した記録の全部を、置き場 `work` の下に書く"""
    for name, files in _record_dirs().items():
        (work / name).mkdir()
        for file, content in files.items():
            write_file(work / name / file, content)
    # 退避先のディレクトリでは鳴らさない（下位は読まない規約）
    (work / "name-ok" / "archive-deadbeef").mkdir()
    # 「開けない」の腕。round-1.json がディレクトリだと open が OSError を投げる。
    (work / "unreadable" / "round-1.json").mkdir(parents=True)
