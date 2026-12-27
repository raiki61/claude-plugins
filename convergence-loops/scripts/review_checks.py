#!/usr/bin/env python3
"""review-record.py の記録の検査: 記録のディレクトリを読み、1 周の中の形を見て、不正なら落とす（exit 2）。

置くのは、1 周の記録だけで決まる、記録が不正（2）に倒れる検査——ディレクトリの読み込み（`load_dir`）・1 周の形（`validate`・
`validate_questions`）。前の周との突合と stuck の振り分けの漏れは review_across.py、阻害要因を数えるのは
review_blockers.py、印字するのは review_report.py。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
import os
import re
import typing
from collections.abc import Collection, Iterable, Mapping

from record_common import fail, is_int, is_one_of, load, require_choice, require_dict, require_list, require_objects
from record_types import (
    JsonObject, MaterialName, MaterialReply, Question, RecordDir, RecordPath, Reply, ReviewName, ReviewReply, Round, Unit, UnitKey,
)
from review_rules import (
    ASKING, DISPOSITIONS, KIND_FOR_REVIEW_STATUS, LABELS, MATERIALS, NO_OPEN_ORIGIN, NUMERIC_FIELDS, ORIGIN_NOTE, QUESTION_FIELDS,
    QUESTION_KINDS, QUESTION_STATUS, REVIEW_STATUS, REVIEW_STATUS_FOR_KIND, REVIEW_TO_HUMAN, REVIEWS, STATUS, UNIT_FIELDS,
    WORKTREE_CHECK, WORKTREE_COMMANDS, is_open, origin_not_awaiting, settled_state_errors, targets,
)


def require_fields(obj: JsonObject, fields: Iterable[str], what: str, why: str, cond: str) -> None:
    """`what` が `cond` なので `fields` が要る、を検査する。**欠落と空を別の診断に分ける**（record_common の require_key の上の注記）。
    状態ごとに要るフィールドを表に持つ検査（作業ツリーの突合・素材・俯瞰・問いの台帳）が使う。
    以前は本ごとに写していて、2026-12-16 に外した firstread-loop の検証器だけが `not m.get(...)` のまま「要る」の誤りを残していた。

    **縮退値を「埋まっている」と扱わない**ために、空の判定は型でなくフィールドの名前で免除する
    （0 が正しい値になるのは、数で書くフィールド review_rules.NUMERIC_FIELDS だけ）。"""
    for field in fields:
        if field not in obj:
            fail(f"{what} は {cond} なので '{field}' が要る")
        v = obj[field]
        if field in NUMERIC_FIELDS:
            if not is_int(v):
                fail(f"{what} の '{field}' は数で書け: {v!r}")
        elif not v:   # 縮退値（""・[]・false・0・{}・null）は中身が無いので「空」と言う
            fail(f"{what} の '{field}' が空（{why}）")
        elif not isinstance(v, (str, list)):
            fail(f"{what} の '{field}' は文か配列で書け: {v!r}（{why}）")


def validate_carry(entry: Reply, at: int, path: RecordPath, what: str) -> None:
    """持ち越した判定の from_round が、1 以上で、今の周 `at` より前か"""
    # **型は見ない。** `from_round` は NUMERIC_FIELDS なので、ここに来る時点で
    # require_fields が整数であることを保証している（2 箇所で見ると片方が恒真になる）。
    # ここが持つのは範囲だけ——1 以上で、今ラウンドより前。
    fr = entry["from_round"]
    if fr < 1:
        fail(f"{path}: {what} の from_round が 1 以上でない: {fr!r}")
    if fr >= at:
        fail(f"{path}: {what} の from_round（{fr}）が今ラウンド（{at}）より前でない")


def _check_round(at: object, path: RecordPath) -> int:
    """周の番号を確かめて返す。連番検査（`rec["round"] != prev["round"] + 1`）は間隔しか見ないので、基点を
    押さえないと負値から始めて連番のまま永久に素通りできる。手順書は「1 から 1 ずつ」。"""
    if not is_int(at):
        fail(f"{path}: 'round' が整数でない: {at!r}")
    if at < 1:
        fail(f"{path}: 'round' が 1 以上でない: {at!r}")
    return at


def _check_scalars(rec: JsonObject, path: RecordPath) -> None:
    """規模指標（任意のフィールド）: 在るなら object で、値が数（validate の一部）"""
    # `scalars` は任意のフィールドだが、**在るなら object**（無いと `"scalars": null` が「想定外の例外」
    # になり、書き手に何を直せばよいかが伝わらない）。
    if "scalars" in rec:
        scalars = require_dict(rec["scalars"], f"{path}: 'scalars'", "（規模指標の名前 → 数値。無いならフィールドごと省け）")
        # **値が数であることも見る。** 器の型だけ守っていたとき、`"doc_lines": "135"` と書くと
        # scalar_changes が数でない値を黙って弾いて「増えた scalar」が一生出ず、R1 に膨張が
        # 見えなかった（exit 2 にも 1 にもならない）。`bool` は int の派生なので別に落とす
        # ——`True` を通すと `False → True` が「増えた」として混ざる。
        for k, v in scalars.items():
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                fail(f"{path}: scalar '{k}' が数でない: {v!r}（規模指標は R1 が増分を見る）")


# 必須のフィールドが無いときに添える案内（validate の一部）
_MISSING_NOTE = {
    "questions": "（問いの台帳。人に聞く候補が無いなら空の配列を書け）",
    "worktree_check": f"（P1 の局所レビュー全体の前後で {WORKTREE_COMMANDS} を取って"
                      "突き合わせた結果。手順書 references/p1-materials.md の「局所」の項）",
}


def _check_worktree(given: object, path: RecordPath) -> None:
    """P1 の前後の作業ツリーの突合: object で、status が表 WORKTREE_CHECK に在り、その状態で要るフィールドが在る（validate の一部）"""
    where = f"{path}: worktree_check"
    wc = require_dict(given, f"{path}: 'worktree_check'")
    status = require_choice(wc, "status", WORKTREE_CHECK, where, "/".join(WORKTREE_CHECK))
    require_fields(wc, WORKTREE_CHECK[status].fields, where, "何を戻したか・なぜ取らなかったかを書け", f"status={status}")


def _check_materials(materials: JsonObject, at: int, path: RecordPath) -> dict[MaterialName, MaterialReply]:
    """素材: 全素材に明示返答があり、状態ごとに要るフィールドと持ち越しの周（validate の一部）。素材名 → 返答を返す"""
    replies = {}
    for name in MATERIALS:
        if name not in materials:
            fail(f"{path}: 素材 '{name}' の返答が無い（明示返答は全素材に要る）")
        where = f"{path}: 素材 '{name}'"
        m = require_dict(materials[name], f"{where} の返答")
        status = require_choice(m, "status", STATUS, where, "/".join(STATUS))
        require_fields(m, STATUS[status].fields, where, "何を見たかを書け", f"status={status}")
        replies[name] = typing.cast(MaterialReply, m)
        if status == "carried_over":
            validate_carry(replies[name], at, path, f"素材 '{name}'")
    return replies


def _check_reviews(reviews: JsonObject, at: int, path: RecordPath) -> dict[ReviewName, ReviewReply]:
    """R1〜R4: 全部に判定があり、その R に許す値で、状態ごとに要るフィールドと持ち越しの周（validate の一部）。R の名前 → 判定を返す"""
    replies = {}
    for name in REVIEWS:
        where = f"{path}: {name}"
        if name not in reviews:
            fail(f"{where} の verdict が無い（R1〜R4 は全て明示返答が要る）")
        r = require_dict(reviews[name], f"{where} の verdict")
        status = require_choice(r, "status", REVIEW_STATUS, where, "/".join(REVIEW_STATUS))
        rule = REVIEW_STATUS[status]
        if name not in rule.only_for:
            fail(f"{where} は {status} にできない（許されるのは {'/'.join(rule.only_for)}）")
        require_fields(r, rule.fields, where, "何を見たかを書け", f"status={status}")
        replies[name] = typing.cast(ReviewReply, r)
        if status == "carried_over":
            validate_carry(replies[name], at, path, name)
    return replies


def _check_units(given: list[object], path: RecordPath) -> dict[UnitKey, Unit]:
    """units: key の重複・知らないフィールド・label と suggest の処置（validate の一部）。
    key → ユニットを返す（問いの台帳の検査が、出どころのユニットを引くのに使う）"""
    units: dict[UnitKey, Unit] = {}
    for where, u in require_objects(given, f"{path}: units"):
        key = UnitKey(_check_key(u, where, "ラウンド間の突合に使う"))
        # 後勝ちで潰れると、重い方が消えて受容していないものが受容扱いになる。
        if key in units:
            fail(
                f"{where} の key が units[{list(units).index(key)}] と同じ: "
                f"{key}（突合の識別子なので 1 ラウンドに 1 つ）"
            )
        _reject_unknown_fields(u, UNIT_FIELDS, where)
        if require_choice(u, "label", LABELS, where) == "suggest":
            _check_suggest_disposition(u, where)
        units[key] = typing.cast(Unit, u)
    return units


def _check_key(item: JsonObject, where: str, purpose: str) -> str:
    """突合の識別子 key が在り、空でない文字列であることを確かめて、key を返す。`purpose` は何に使うか（ユニットと問いの検査が使う）"""
    if "key" not in item:
        fail(f"{where} に key が無い（{purpose}）")
    key = item["key"]
    if not key:
        fail(f"{where} の key が空: {key!r}（{purpose}）")
    if not isinstance(key, str):
        fail(f"{where} の key が文字列でない: {key!r}（{purpose}）")
    return key


def _reject_unknown_fields(item: JsonObject, known: Collection[str], where: str, why: str = "") -> None:
    """`known` に無いフィールドが在れば落とす（綴り違いが黙って無効になる側でなく、書いた本人に返る側へ倒す）"""
    unknown = sorted(set(item) - set(known))
    if unknown:
        fail(f"{where} に知らないフィールドが在る: {', '.join(unknown)}（書けるのは {'/'.join(known)}{why}）")


def _check_suggest_disposition(u: JsonObject, where: str) -> None:
    """suggest のユニットの処置: do-now か defer で、defer なら構造的理由が要る（_check_units の一部）"""
    if "disposition" not in u:
        fail(f"{where} は suggest なので disposition が要る")
    if require_choice(u, "disposition", DISPOSITIONS, where, "/".join(DISPOSITIONS)) == "do-now":
        return
    if "reason" not in u:
        fail(f"{where} の defer に構造的理由が無い")
    if not u["reason"]:
        fail(f"{where} の defer の構造的理由（reason）が空: {u['reason']!r}")


def validate(rec: object, path: RecordPath, hint: str | None = None) -> Round:
    """1 周の記録の形（最上位の必須フィールド・scalar・P1 の前後の作業ツリーの突合・素材・R1〜R4・units・問いの台帳）を確かめて、
    記録の型で返す。前の周との突合は validate_against。どの検査が先に落ちるかで出る診断が決まるので、順を変えない。
    `hint` は必須のフィールドが無いときの案内に添える（ディレクトリから読んだ記録では、別のレビューの記録が混ざった疑い）"""
    if not isinstance(rec, dict):
        fail(f"{path}: 記録の最上位が object でない")
    for key in ("base", "round", "materials", "units", "reviews", "questions", "worktree_check"):
        if key not in rec:
            extra = _MISSING_NOTE.get(key, "")
            fail(f"{path}: 必須のフィールド '{key}' が無い{extra}"
                 + (f"。{hint}" if hint else ""))
    at = _check_round(rec["round"], path)
    materials = require_dict(rec["materials"], f"{path}: 'materials'")
    units = require_list(rec["units"], f"{path}: 'units'")
    reviews = require_dict(rec["reviews"], f"{path}: 'reviews'")
    questions = require_list(rec["questions"], f"{path}: 'questions'", "（人に聞く候補が無いなら空の配列）")
    _check_scalars(rec, path)
    _check_worktree(rec["worktree_check"], path)
    replies = _check_materials(materials, at, path)
    verdicts = _check_reviews(reviews, at, path)
    validate_questions(questions, path, _Origins(replies, verdicts, _check_units(units, path)))
    return typing.cast(Round, rec)


class _Origins(typing.NamedTuple):
    """問いの出どころになる物: 問いの台帳より先に確かめた、1 周の記録の部分"""
    materials: Mapping[MaterialName, MaterialReply]
    reviews: Mapping[ReviewName, ReviewReply]
    units: Mapping[UnitKey, Unit]


def validate_questions(given: list[object], path: RecordPath, origins: _Origins) -> None:
    """問いの台帳の 1 ラウンド内の整合。素材・R 由来の出どころは実在と状態まで見る。
    units 由来の出どころ（origin と depends）の実在は defer 台帳が要るので、周をまたぐ突合の側
    （question_origins_exist。check_across_rounds が周ごとに呼ぶ）。人の起動待ちの素材・人に諮る verdict は必ず台帳に
    載っている（聞く候補が散文にだけ在って、台帳を見た人が「無い」と読む形を塞ぐ）。"""
    questions: dict[str, Question] = {}
    for where, q in require_objects(given, f"{path}: questions"):
        key = _check_key(q, where, "周をまたぐ突合に使う。何を決めるかを一文で")
        if key in questions:
            fail(f"{where} の key が重複: {key}（突合の識別子なので 1 ラウンドに 1 つ）")
        questions[key] = _check_question_fields(q, where)
        _check_question_origin(questions[key], where, origins)
    _check_waits_listed(questions.values(), path, origins)


def _check_question_fields(q: JsonObject, where: str) -> Question:
    """1 件の問いのフィールド: 知らないフィールド・種類と状態の値・種類と状態ごとに要るフィールド・fork の選択肢・depends の形を確かめて、
    問いの型で返す"""
    _reject_unknown_fields(q, QUESTION_FIELDS, where, "。綴り違いは黙って無効になる")
    kind = require_choice(q, "kind", QUESTION_KINDS, where, "/".join(QUESTION_KINDS))
    status = require_choice(q, "status", QUESTION_STATUS, where, "/".join(QUESTION_STATUS))
    extra_fields = QUESTION_KINDS[kind].fields
    require_fields(q, ("reason",) + extra_fields + QUESTION_STATUS[status], where,
                   "きっかけ・根拠を書け", f"kind={kind} / status={status}")
    options = q.get("options", [])
    if "options" in extra_fields and not (_is_filled_strs(options) and len(options) >= 2):
        fail(f"{where} の options は選択肢 2 つ以上の配列（各項に帰結まで書け）")
    _check_optional_fields(q, options, where)
    return typing.cast(Question, q)


def _check_optional_fields(q: JsonObject, options: object, where: str) -> None:
    """種類に依らず、書いてあるなら形を守るフィールド: options・depends・origin（_check_question_fields の一部）"""
    if not _is_filled_strs(options):
        fail(f"{where} の options は選択肢の文字列の配列: {options!r}")
    if not _is_filled_strs(q.get("depends", [])):
        fail(f"{where} の depends は、この答え待ちで手を止めるユニットの key の配列")
    if not isinstance(q.get("origin", ""), str):
        fail(f"{where} の origin が文字列でない: {q['origin']!r}（1 つの出どころの名前を書け）")


def _is_filled_strs(v: object) -> typing.TypeGuard[list[str]]:
    """長さのある文字列だけの配列か（record_common.is_str_list と違い、空白だけの文字列は通す）"""
    return isinstance(v, list) and all(isinstance(s, str) and s for s in v)


def _check_question_origin(q: Question, where: str, origins: _Origins) -> None:
    """1 件の問いの出どころ: 決着の状態と出どころの食い違い・開いたユニットを指せない種類・種類の域ごとの origin の実在と状態。
    種類と状態の値は _check_question_fields が先に確かめてある"""
    for msg in settled_state_errors(q, origins.units):
        fail(f"{where}: {msg}")
    # **開き禁止は域の分岐の外に置く。** `NO_OPEN_ORIGIN` の 2 種類はどちらも域が unit なので
    # 中に置いても今は等価だが、非 unit 域の種類をこの表に足した瞬間にチェックが黙って外れる
    # （`depends` は域に依らずユニットの key なので、その種類でも開いたユニットを指せる）。
    # 「表に足して書き忘れたら落ちる」という当のファイルの規律の、例外になっていた。
    if q["status"] in ASKING and q["kind"] in NO_OPEN_ORIGIN:
        _check_no_open_target(q, where, origins.units)
    _check_origin_domain(q, where, origins)


def _check_origin_domain(q: Question, where: str, origins: _Origins) -> None:
    """種類の域ごとの、origin の有無・実在・状態（_check_question_origin の一部）"""
    kind = q["kind"]
    domain = QUESTION_KINDS[kind].domain
    if domain != "none" and "origin" not in q:
        fail(f"{where} は kind={kind} なので origin が要る（{ORIGIN_NOTE[domain]}）")
    match domain:
        case "unit":
            _origin_in_units(q, where)
        case "material":
            _origin_in_materials(q, where, origins.materials)
        case "review":
            _origin_in_reviews(q, where, origins.reviews)
        case "none":
            _origin_absent(q, where)
        case never:
            typing.assert_never(never)


def _check_no_open_target(q: Question, where: str, units: Mapping[UnitKey, Unit]) -> None:
    """origin / depends が、開いたユニット（[block] か do-now）を指していない（_check_question_origin の一部）"""
    still_open = {key for key, u in units.items() if is_open(u)}
    for target in targets(q):
        if target.value in still_open:
            fail(
                f"{where}: {q['kind']} の origin / depends が [block] / do-now: {target.value}"
                "（人に聞く前に直す義務が消える。defer にして構造的理由を書け）"
            )


def _origin_in_units(q: Question, where: str) -> None:
    """域 unit: origin は units の key（実在は前の周との突合 question_origins_exist が見る）"""
    if not q.get("origin"):
        fail(f"{where} の origin が空: {q.get('origin')!r}（kind={q['kind']} は units の key を書く）")


def _origin_in_materials(q: Question, where: str, materials: Mapping[MaterialName, MaterialReply]) -> None:
    """域 material: origin は素材名で、awaiting の問いならその素材が awaiting_human のまま"""
    origin = q.get("origin")
    if not is_one_of(origin, MATERIALS):
        fail(f"{where} は kind={q['kind']} なので origin は素材名: {origin!r}")
    if origin_not_awaiting(q, materials[origin]):
        fail(
            f"{where}: awaiting の origin '{origin}' が awaiting_human でない"
            "（動かせた・確かめられたなら resolved にして根拠を書け）"
        )


def _origin_in_reviews(q: Question, where: str, reviews: Mapping[ReviewName, ReviewReply]) -> None:
    """域 review: origin は R1〜R4 で、未決の問いならその R が種類に合う判定のまま"""
    kind, origin = q["kind"], q.get("origin")
    if not is_one_of(origin, REVIEWS):
        fail(f"{where} は kind={kind} なので origin は R1〜R4: {origin!r}")
    want = REVIEW_STATUS_FOR_KIND[kind]
    if q["status"] in ASKING and reviews[origin]["status"] != want:
        fail(f"{where}: {kind} の origin {origin} が {want} でない（解けたなら resolved にしろ）")


def _origin_absent(q: Question, where: str) -> None:
    """域 none: origin も depends も持てない"""
    # **origin も depends も持てない。** origin だけ塞いでいたとき、同じ紐づけが
    # depends から通って開いた [block] 全件に帰属が付いた（実測で再現）。
    if targets(q):
        fail(
            f"{where} は kind={q['kind']} なので origin / depends を持てない（出どころを"
            "持たない種類。特定のユニットに紐づけると、帰属と stuck の縛りをそこから外せる）"
        )


def _check_waits_listed(questions: Collection[Question], path: RecordPath, origins: _Origins) -> None:
    """人の起動待ちの素材と、人に諮る R の判定が、未決の問いとして台帳に載っていること"""
    # 載っていないと「聞く時」の判定（帰属）に乗らず、聞かれないまま暴走ガードまで回る。
    # **未決で**数えるのは、resolved を数えると素材が awaiting_human のままでも要求が満たされるから。
    listed = {
        (q["kind"], q.get("origin")) for q in questions if q["status"] in ASKING
    }
    for name in MATERIALS:
        if origins.materials[name]["status"] == "awaiting_human" and ("awaiting", name) not in listed:
            fail(
                f"{path}: 素材 '{name}' が awaiting_human なのに問いの台帳に無い"
                "（何を誰に聞くかを questions に kind=awaiting で書け。再審で消えることが多い）"
            )
    for r in REVIEWS:
        st = origins.reviews[r]["status"]
        if st in REVIEW_TO_HUMAN:
            kind = KIND_FOR_REVIEW_STATUS[st]
            if (kind, r) not in listed:
                fail(
                    f"{path}: {r} が {st} なのに問いの台帳に無い"
                    f"（questions に kind={kind} / origin={r} で載せ、judge の再審に掛けろ）"
                )


def _round_number(path: RecordDir, name: str) -> int | None:
    """ディレクトリの中の名前 1 つの、記録の番号。記録でなくてよい物（下位のディレクトリとドットで始まる物）は None、ほかの名前は落とす（_round_files の一部）"""
    # 受理は厳しく: `\d` は Unicode の桁（`round-\u0661.json` 等）を拾い `int()` も
    # それを解釈するので、**正規でない綴りが黙って受理される**。ASCII の桁に限る。
    m = re.fullmatch(r"round-([0-9]+)\.json", name)
    if not m:
        # **検知は受理の補集合で持つ。** 「正規名に近い」を正規表現の軸（桁・英字の大小）
        # で定義していたとき、桁の軸を塞いだら区切り・語・拡張子の軸から同じ逃げ道が
        # 通った（実測: `round\u20111.json`〈非改行ハイフン〉・`\uff52ound-1.json`・
        # `round-1.js\u03bfn`〈ギリシャ文字 o〉はどれも黙って捨てられた）。軸を足す形は
        # 足すたびに残りの軸から通られるので、**受理しなかったものを全部鳴らす**。
        # 除くのは 2 つだけ——ディレクトリは退避先（`archive-<BASE>`）で、下位は読まない
        # 規約。ドットで始まるものは OS・ツールの成果物で記録ではない。
        if os.path.isdir(os.path.join(path, name)) or name.startswith("."):
            return None
        fail(f"{path}: {name} は記録の名前でない（`round-<N>.json`。N は ASCII の数字）"
             "——綴り違いが黙って捨てられると、1 ラウンド書かずに飛ばしたのと同じに"
             "なる。記録でないファイルをこのディレクトリに置くな")
    n = int(m.group(1))
    # 0 番は load_dir の range(1, ...) から外れ、読まれも検証もされずに捨てられる。
    # 連番の穴は落とすのに 0 番だけ黙って消えるのは、同じ形の取りこぼし。
    if n < 1:
        fail(f"{path}: {name} は 1 から始まる番号でない（round-1.json から始めろ）")
    return n


def _round_files(path: RecordDir) -> dict[int, RecordPath]:
    """ディレクトリの中の `round-<N>.json` を 番号 → パス で返す。同じ番号の別名と、1 つも無いのは落とす（load_dir の一部）"""
    found: dict[int, RecordPath] = {}
    for name in sorted(os.listdir(path)):
        n = _round_number(path, name)
        if n is None:
            continue
        # ゼロ詰めの別名（round-01.json）は同じ番号に潰れ、片方が読まれもせずに
        # 捨てられる。連番の穴は落とすのに重複が通ると、静かに別の記録を検証する。
        if n in found:
            fail(f"{path}: {name} と {os.path.basename(found[n])} が同じ番号 {n} を指している")
        found[n] = RecordPath(os.path.join(path, name))
    if not found:
        fail(f"{path}: round-<N>.json が 1 つも無い")
    return found


def load_dir(path: RecordDir) -> list[Round]:
    """`round-<N>.json` を番号順に全部読む。**入口をこれ 1 つにした理由は review-record.py の冒頭 docstring。**"""
    found = _round_files(path)
    rounds = []
    for n in range(1, max(found) + 1):
        if n not in found:
            fail(f"{path}: round-{n}.json が無い（前ラウンド分を消すな。連番の穴は履歴を壊す）")
        # 前のレビューの記録が残っていると、古い schema のフィールド不足か base の不一致で
        # ここから先へ進めない。手順書は記録を消すなと言っているので、退避先を案内する。
        rec = validate(load(found[n]), found[n], hint="別のレビューの記録が混ざっていないか——"
                                                      "混ざっているなら消さずに別ディレクトリへ退避しろ")
        if rec["round"] != n:
            fail(f"{found[n]}: 'round' が {rec['round']}——ファイル名の番号と違う")
        rounds.append(rec)
    return rounds
