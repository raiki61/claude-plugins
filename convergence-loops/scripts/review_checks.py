#!/usr/bin/env python3
"""review-record.py の記録の検査: 記録のディレクトリを読み、1 周の中の形と、周をまたぐ突合を見て、不正なら落とす（exit 2）。

置くのは、記録が不正（2）に倒れる検査だけ——ディレクトリの読み込み（`load_dir`）・1 周の形（`validate`・`validate_questions`）・
前の周との突合（`validate_against`・`question_origins_exist`）・stuck の振り分けの漏れ（`stuck_unlisted`。落とすのは入口の main が
履歴を出した後）。阻害要因を数える（exit 1）・印字するのは review_report.py。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
import os
import re

from record_common import fail, load, require_dict, require_list, require_round
from record_common import require_fields as common_require_fields
from review_rules import (
    ASKING, KIND_FOR_REVIEW_STATUS, LABELS, MATERIALS, NO_OPEN_ORIGIN, NUMERIC_FIELDS, ORIGIN_DOMAINS, QUESTION_FIELDS,
    QUESTION_KINDS, QUESTION_STATUS, REVIEW_STATUS, REVIEW_STATUS_FOR_KIND, REVIEW_TO_HUMAN, REVIEWS, STATUS, TRACKED,
    UNIT_FIELDS, dropped_questions, is_open, ledger_shape, origin_not_awaiting, reopened_without_evidence,
    settled_state_errors, targets,
)


def require_fields(obj, fields, what, why, cond):
    """record_common.require_fields に、review の数のフィールド（review_rules.NUMERIC_FIELDS）を渡す。
    素材・俯瞰・問いの台帳の 3 箇所がこれを呼ぶ——数のフィールドを渡し忘れる呼び手を作らないために 1 本に包む。"""
    common_require_fields(obj, fields, what, why, cond, NUMERIC_FIELDS)


def validate_carry(entry, rec, path, what):
    # **型は見ない。** `from_round` は NUMERIC_FIELDS なので、ここに来る時点で
    # require_fields が整数であることを保証している（2 箇所で見ると片方が恒真になる）。
    # ここが持つのは範囲だけ——1 以上で、今ラウンドより前。
    fr = entry["from_round"]
    if fr < 1:
        fail(f"{path}: {what} の from_round が 1 以上でない: {fr!r}")
    if fr >= rec["round"]:
        fail(f"{path}: {what} の from_round（{fr}）が今ラウンド（{rec['round']}）より前でない")


def _check_scalars(rec, path):
    """規模指標（任意のフィールド）: 在るなら object で、値が数（validate の一部）"""
    # `scalars` は任意のフィールドだが、**在るなら object**（無いと `"scalars": null` が「想定外の例外」
    # になり、書き手に何を直せばよいかが伝わらない）。
    if "scalars" in rec:
        require_dict(rec["scalars"], f"{path}: 'scalars'", "（規模指標の名前 → 数値。無いならフィールドごと省け）")
        # **値が数であることも見る。** 器の型だけ守っていたとき、`"doc_lines": "135"` と書くと
        # scalar_changes が数でない値を黙って弾いて「増えた scalar」が一生出ず、R1 に膨張が
        # 見えなかった（exit 2 にも 1 にもならない）。`bool` は int の派生なので別に落とす
        # ——`True` を通すと `False → True` が「増えた」として混ざる。
        for k, v in rec["scalars"].items():
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                fail(f"{path}: scalar '{k}' が数でない: {v!r}（規模指標は R1 が増分を見る）")


def _check_materials(rec, path):
    """素材: 全素材に明示返答があり、状態ごとに要るフィールドと持ち越しの周（validate の一部）"""
    for name in MATERIALS:
        if name not in rec["materials"]:
            fail(f"{path}: 素材 '{name}' の返答が無い（明示返答は全素材に要る）")
        m = require_dict(rec["materials"][name], f"{path}: 素材 '{name}' の返答")
        status = m.get("status")
        if status not in STATUS:
            fail(
                f"{path}: 素材 '{name}' の status が不正: {status!r}（{'/'.join(STATUS)}）"
            )
        require_fields(m, STATUS[status].fields, f"{path}: 素材 '{name}'",
                       "何を見たかを書け", f"status={status}")
        if status == "carried_over":
            validate_carry(m, rec, path, f"素材 '{name}'")


def _check_reviews(rec, path):
    """R1〜R4: 全部に判定があり、その R に許す値で、状態ごとに要るフィールドと持ち越しの周（validate の一部）"""
    for name in REVIEWS:
        if name not in rec["reviews"]:
            fail(f"{path}: {name} の verdict が無い（R1〜R4 は全て明示返答が要る）")
        r = require_dict(rec["reviews"][name], f"{path}: {name} の verdict")
        status = r.get("status")
        if status not in REVIEW_STATUS:
            fail(
                f"{path}: {name} の status が不正: {status!r}（{'/'.join(REVIEW_STATUS)}）"
            )
        allowed = REVIEW_STATUS[status].only_for
        if name not in allowed:
            fail(
                f"{path}: {name} は {status} にできない（許されるのは {'/'.join(allowed)}）"
            )
        require_fields(r, REVIEW_STATUS[status].fields, f"{path}: {name}",
                       "何を見たかを書け", f"status={status}")
        if status == "carried_over":
            validate_carry(r, rec, path, name)


def _check_units(rec, path):
    """units: key の重複・移った ask_human の案内・知らないフィールド・label と suggest の処置（validate の一部）。
    key → units の添字を返す（問いの台帳の検査が、出どころのユニットを引くのに使う）"""
    seen_keys = {}
    for i, u in enumerate(rec["units"]):
        require_dict(u, f"{path}: units[{i}]")
        if "key" not in u:
            fail(f"{path}: units[{i}] に key が無い（ラウンド間の突合に使う）")
        if not u["key"]:
            fail(f"{path}: units[{i}] の key が空: {u['key']!r}（ラウンド間の突合に使う）")
        # 後勝ちで潰れると、重い方が消えて受容していないものが受容扱いになる。
        if u["key"] in seen_keys:
            fail(
                f"{path}: units[{i}] の key が units[{seen_keys[u['key']]}] と同じ: "
                f"{u['key']}（突合の識別子なので 1 ラウンドに 1 つ）"
            )
        seen_keys[u["key"]] = i
        # **移行の案内を先に出す。** 下の閉世界検査より前に置かないと、`ask_human` が
        # 「知らない欄」に丸められて、移し先（問いの台帳）を書いた診断が読み手に届かない。
        if "ask_human" in u:
            fail(
                f"{path}: units[{i}] に ask_human が在る——人に聞く候補は questions（問いの台帳）に"
                f" kind={u['ask_human']} / origin=このユニットの key で載せろ"
            )
        unknown = sorted(set(u) - set(UNIT_FIELDS))
        if unknown:
            fail(f"{path}: units[{i}] に知らないフィールドが在る: {', '.join(unknown)}"
                 f"（書けるのは {'/'.join(UNIT_FIELDS)}）")
        if u.get("label") not in LABELS:
            fail(f"{path}: units[{i}] の label が不正: {u.get('label')!r}")
        if u["label"] == "suggest":
            if "disposition" not in u:
                fail(f"{path}: units[{i}] は suggest なので disposition が要る")
            if u["disposition"] not in ("do-now", "defer"):
                fail(f"{path}: units[{i}] の disposition が不正: {u['disposition']!r}（do-now/defer）")
            if u["disposition"] == "defer":
                if "reason" not in u:
                    fail(f"{path}: units[{i}] の defer に構造的理由が無い")
                if not u["reason"]:
                    fail(f"{path}: units[{i}] の defer の構造的理由（reason）が空: {u['reason']!r}")
    return seen_keys


def validate(rec, path, hint=None):
    """1 周の記録の形（最上位の必須フィールド・scalar・素材・R1〜R4・units・問いの台帳）。前の周との突合は validate_against。
    `hint` は必須のフィールドが無いときの案内に添える（ディレクトリから読んだ記録では、別のレビューの記録が混ざった疑い）"""
    if not isinstance(rec, dict):
        fail(f"{path}: 記録の最上位が object でない")
    for key in ("base", "round", "materials", "units", "reviews", "questions"):
        if key not in rec:
            extra = "（問いの台帳。人に聞く候補が無いなら空の配列を書け）" if key == "questions" else ""
            fail(f"{path}: 必須のフィールド '{key}' が無い{extra}"
                 + (f"。旧世代の記録ならフィールドを足せ。{hint}" if hint else ""))
    require_round(rec, path)
    require_dict(rec["materials"], f"{path}: 'materials'")
    require_list(rec["units"], f"{path}: 'units'")
    require_dict(rec["reviews"], f"{path}: 'reviews'")
    require_list(rec["questions"], f"{path}: 'questions'", "（人に聞く候補が無いなら空の配列）")
    _check_scalars(rec, path)
    _check_materials(rec, path)
    _check_reviews(rec, path)
    seen_keys = _check_units(rec, path)
    validate_questions(rec, path, seen_keys)


def validate_questions(rec, path, unit_index):
    """問いの台帳の 1 ラウンド内の整合。素材・R 由来の出どころは実在と状態まで見る。
    units 由来の出どころ（origin と depends）の実在は defer 台帳が要るので、周をまたぐ突合の側
    （question_origins_exist。入口の main が周ごとに呼ぶ）。人の起動待ちの素材・人に諮る verdict は必ず台帳に
    載っている（聞く候補が散文にだけ在って、台帳を見た人が「無い」と読む形を塞ぐ）。"""
    seen = set()
    for i, q in enumerate(rec["questions"]):
        where = f"{path}: questions[{i}]"
        require_dict(q, where)
        if "key" not in q:
            fail(f"{where} に key が無い（周をまたぐ突合に使う。何を決めるかを一文で）")
        if not q["key"]:
            fail(f"{where} の key が空: {q['key']!r}（周をまたぐ突合に使う。何を決めるかを一文で）")
        if q["key"] in seen:
            fail(f"{where} の key が重複: {q['key']}（突合の識別子なので 1 ラウンドに 1 つ）")
        seen.add(q["key"])
        _check_question_fields(q, where)
        _check_question_origin(rec, q, where, unit_index)
    _check_waits_listed(rec, path)


def _check_question_fields(q, where):
    """1 件の問いのフィールド: 知らないフィールド・種類と状態の値・種類と状態ごとに要るフィールド・fork の選択肢・depends の形"""
    unknown = sorted(set(q) - set(QUESTION_FIELDS))
    if unknown:
        fail(f"{where} に知らないフィールドが在る: {', '.join(unknown)}"
             f"（書けるのは {'/'.join(QUESTION_FIELDS)}。綴り違いは黙って無効になる）")
    kind = q.get("kind")
    if kind not in QUESTION_KINDS:
        fail(f"{where} の kind が不正: {kind!r}（{'/'.join(QUESTION_KINDS)}）")
    status = q.get("status")
    if status not in QUESTION_STATUS:
        fail(f"{where} の status が不正: {status!r}（{'/'.join(QUESTION_STATUS)}）")
    extra_fields = QUESTION_KINDS[kind].fields
    require_fields(q, ("reason",) + extra_fields + QUESTION_STATUS[status], where,
                   "きっかけ・根拠を書け", f"kind={kind} / status={status}")
    if kind == "fork":
        opts = q["options"]
        if (
            not isinstance(opts, list)
            or len(opts) < 2
            or not all(isinstance(o, str) and o for o in opts)
        ):
            fail(f"{where} の options は選択肢 2 つ以上の配列（各項に帰結まで書け）")
    deps = q.get("depends", [])
    if not isinstance(deps, list) or not all(isinstance(d, str) and d for d in deps):
        fail(f"{where} の depends は、この答え待ちで手を止めるユニットの key の配列")


def _check_question_origin(rec, q, where, unit_index):
    """1 件の問いの出どころ: 決着の状態と出どころの食い違い・開いたユニットを指せない種類・種類の域ごとの origin の実在と状態。
    種類と状態の値は _check_question_fields が先に確かめてある"""
    kind, status = q["kind"], q["status"]
    domain = QUESTION_KINDS[kind].domain
    origin = q.get("origin")
    for msg in settled_state_errors(q, rec["units"]):
        fail(f"{where}: {msg}")
    # **開き禁止は域の分岐の外に置く。** `NO_OPEN_ORIGIN` の 2 種類はどちらも域が unit なので
    # 中に置いても今は等価だが、非 unit 域の種類をこの表に足した瞬間にチェックが黙って外れる
    # （`depends` は域に依らずユニットの key なので、その種類でも開いたユニットを指せる）。
    # 「表に足して書き忘れたら落ちる」という当のファイルの規律の、例外になっていた。
    if status in ASKING and kind in NO_OPEN_ORIGIN:
        for _, _domain, k in targets(q):
            if k in unit_index and is_open(rec["units"][unit_index[k]]):
                fail(
                    f"{where}: {kind} の origin / depends が [block] / do-now: {k}"
                    "（人に聞く前に直す義務が消える。defer にして構造的理由を書け）"
                )
    if domain == "unit":
        if "origin" not in q:
            fail(f"{where} は kind={kind} なので origin（units の key）が要る")
        if not origin:
            fail(f"{where} の origin が空: {origin!r}（kind={kind} は units の key を書く）")
    elif domain == "material":
        if origin not in MATERIALS:
            fail(f"{where} は kind={kind} なので origin は素材名: {origin!r}")
        if origin_not_awaiting(q, rec["materials"]):
            fail(
                f"{where}: awaiting の origin '{origin}' が awaiting_human でない"
                "（動かせた・確かめられたなら resolved にして根拠を書け）"
            )
    elif domain == "review":
        if origin not in REVIEWS:
            fail(f"{where} は kind={kind} なので origin は R1〜R4: {origin!r}")
        want = REVIEW_STATUS_FOR_KIND[kind]
        if status in ASKING and rec["reviews"][origin]["status"] != want:
            fail(f"{where}: {kind} の origin {origin} が {want} でない（解けたなら resolved にしろ）")
    elif domain == "none":
        # **origin も depends も持てない。** origin だけ塞いでいたとき、同じ紐づけが
        # depends から通って開いた [block] 全件に帰属が付いた（実測で再現）。
        if targets(q):
            fail(
                f"{where} は kind={kind} なので origin / depends を持てない（出どころを"
                "持たない種類。特定のユニットに紐づけると、帰属と stuck の縛りをそこから外せる）"
            )
    else:
        # 種類を足して域を書き忘れたらここで落ちる（列挙の覆いを人の注意に頼らない）。
        fail(f"{where}: kind={kind} の origin の域が不正: {domain!r}（{'/'.join(ORIGIN_DOMAINS)}）")


def _check_waits_listed(rec, path):
    """人の起動待ちの素材と、人に諮る R の判定が、未決の問いとして台帳に載っていること"""
    # 載っていないと「聞く時」の判定（帰属）に乗らず、聞かれないまま暴走ガードまで回る。
    # **未決で**数えるのは、resolved を数えると素材が awaiting_human のままでも要求が満たされるから。
    origins = {
        (q["kind"], q.get("origin")) for q in rec["questions"] if q["status"] in ASKING
    }
    for name in MATERIALS:
        if rec["materials"][name]["status"] == "awaiting_human" and ("awaiting", name) not in origins:
            fail(
                f"{path}: 素材 '{name}' が awaiting_human なのに問いの台帳に無い"
                "（何を誰に聞くかを questions に kind=awaiting で書け。再審で消えることが多い）"
            )
    for name in REVIEWS:
        st = rec["reviews"][name]["status"]
        if st in REVIEW_TO_HUMAN:
            kind = KIND_FOR_REVIEW_STATUS[st]
            if (kind, name) not in origins:
                fail(
                    f"{path}: {name} が {st} なのに問いの台帳に無い"
                    f"（questions に kind={kind} / origin={name} で載せ、judge の再審に掛けろ）"
                )


def _check_carry_chain(rec, prev):
    """持ち越し（carried_over）の連鎖: from_round が前の周の持ち越しと同じか、前の周に見た周の番号か（validate_against の一部）"""
    # 持ち越しの連鎖。from_round は「実際に見たラウンド」なので、前ラウンドも持ち越し
    # なら同じ値、前ラウンドで実際に見たなら前ラウンドの番号。未実施・条件外からは
    # 持ち越せない（持ち越しは判定の流用であって、無かった判定は流用できない）。
    # **域を持ち回る。** 以前は `what`（診断に出す表示名）を `what in REVIEWS` で判別に使って
    # いた——素材側だけ `素材 '…'` の接頭辞が付くので偶然当たっていただけで、**俯瞰側の表示を
    # 整えた瞬間に判別が恒偽になり、全ての俯瞰が素材の規則で検査される**（例外も差分も出ない）。
    # `targets()` で潰したのと同じ「平坦な文字列を域をまたいで比べる」形が、ここに残っていた。
    for domain, what, now, before in (
        *(("material", f"素材 '{n}'", rec["materials"][n], prev["materials"][n]) for n in MATERIALS),
        *(("review", n, rec["reviews"][n], prev["reviews"][n]) for n in REVIEWS),
    ):
        if now["status"] != "carried_over":
            continue
        ps = before["status"]
        if ps == "carried_over":
            if now["from_round"] != before["from_round"]:
                fail(
                    f"round {rec['round']}: {what} の持ち越しが連鎖していない: 前ラウンドは "
                    f"round {before['from_round']} から、今ラウンドは round {now['from_round']} から"
                )
        elif (REVIEW_STATUS[ps].carryable if domain == "review" else STATUS[ps].carryable):
            if now["from_round"] != prev["round"]:
                fail(
                    f"round {rec['round']}: {what} の from_round（{now['from_round']}）が前ラウンド"
                    f"（{prev['round']}）でない——前ラウンドは実際に見ている"
                )
        else:
            fail(f"round {rec['round']}: {what} は前ラウンドが {ps} なので持ち越せない（判定が無い）")


def _check_defer_ledger(rec, prev, carried):
    """defer 台帳を前の周の分まで足し、確定した defer が新しい根拠なしに開き直っていないかを見る（validate_against の一部）。
    足した台帳を返す"""
    # defer 台帳。**前ラウンドまでに** defer と確定したキーが再び [block] / do-now に
    # 上がるのは、新しい根拠が付いたときだけ（手順書 P4）。根拠のフィールドが無い再出現は、judge が
    # 台帳を渡されていないか無視したかで、記録を直して（judge を台帳つきで回して）出し直す。
    # carried は「それより前のラウンドまでの台帳」。隣の 1 ラウンドだけを見ると、
    # 1 ラウンド記録から落とすだけで再審の縛りが外れる（受容済みの論点が新証拠なしに戻る）。
    # **理由と一緒にラウンド番号を持つ。** 台帳は全ラウンドの和なので「前ラウンドの defer 理由」
    # は前ラウンドとは限らず、書き手は存在しない周の記録を探しに行った（実測: round 2 で defer・
    # round 3/4 は記録に無し・round 5 で block の形で「前ラウンドの」と出た）。
    ledger = dict(carried or {})
    ledger.update({
        u["key"]: (u.get("reason"), prev["round"])
        for u in prev["units"]
        if u["label"] == "suggest" and u.get("disposition") == "defer"
    })
    for msg in reopened_without_evidence(rec["units"], ledger):
        fail(f"round {rec['round']}: {msg}")
    return ledger


def _check_question_ledger(rec, prev):
    """問いの台帳の連続性（前の周の問いが黙って消えない）と、台帳が動いた周に R1 を持ち越していないか（validate_against の一部）"""
    # 問いの台帳の連続性。黙って落ちるのは「消えた [block]」と同じ形で、聞くはずだった問いが
    # 誰にも聞かれずに終わる。
    for msg in dropped_questions(prev["questions"], rec["questions"]):
        fail(f"round {rec['round']}: {msg}")
    # **台帳を監査する経路は R1 しか無い。** 再発火条件の正本は手順書 P-R の R1 で、そこに
    # 台帳の条件が無かった理由と実測もあちらが持つ。散文の条件に 1 行足しても読み落としは
    # 誰にも見えないので、機械の側からも縛る。
    # 見るのは「行が増えたか」でなく「**監査対象が変わったか**」——同じ述語を、票の持ち越しを
    # 決める定番（Gerrit の copyCondition は `changekind` で中身の変化を見る／GitHub の保護
    # ブランチは差分を変える push で承認を stale にする）が使っている。key の新規性だけを
    # 見ていたとき、**同じ key のまま kind / origin / options を総取り替えする周**と、
    # **resolved を held に戻す周**が、どちらも監査を素通りした（実測）。`reason` は入れない
    # ——書き足しただけで毎周再発火すると、持ち越しの意味が薄れる。
    if ledger_shape(rec) != ledger_shape(prev) and rec["reviews"]["R1"]["status"] == "carried_over":
        fail(
            f"round {rec['round']}: 台帳の未決の問いが前ラウンドから変わったのに R1 が "
            "carried_over（台帳を監査するのは R1 だけ。台帳が動いた周は R1 を走らせろ）"
        )


def validate_against(rec, prev, carried=None):
    """前ラウンドとの突合のうち、記録の不正（2）に倒すもの。"""
    if prev["base"] != rec["base"]:
        fail(
            f"round {rec['round']}: 2 つの記録の base が違う（基準点を動かすな）。"
            "別のレビューの記録が同じディレクトリに混ざっていないか——"
            "混ざっているなら消さずに別ディレクトリへ退避してから始めろ"
        )
    _check_carry_chain(rec, prev)
    ledger = _check_defer_ledger(rec, prev, carried)
    _check_question_ledger(rec, prev)
    return ledger


def question_origins_exist(rec, ledger):
    """保留中の問いの出どころ（units の key）が、今ラウンドの units か defer 台帳に在ること。
    defer は受容が続く限り記録から落ちてよい（台帳が持つ）ので、units だけを見ると
    正当な記録を弾く。どちらにも無ければ、欠陥は直ったのに問いだけが生き残っている。

"""
    known = {u["key"] for u in rec["units"]} | set(ledger)
    for i, q in enumerate(rec["questions"]):
        if q["status"] not in TRACKED:
            continue
        for what, domain, key in targets(q):
            # 見るのは域が unit のものだけ（素材名・R 名は units に無くて当然）。`depends` は
            # 域に依らず unit なので、どの種類の問いでも実在を見る——ここを種類で絞っていた
            # とき、綴り違いが黙って無効になり 1 文字で「聞く時」の結論が反転した（実測）。
            if domain != "unit":
                continue
            if key not in known:
                fail(
                    f"round {rec['round']}: questions[{i}] の {what} が今ラウンドの units にも "
                    f"defer 台帳にも無い: {key}（直ったなら resolved にして根拠を書け）"
                )


def stuck_unlisted(rounds):
    """同じ [block] キーが 3 ラウンドの記録に続けて在る（＝2 ラウンド連続の残存。手順書の stuck）
    のに、問いの台帳に無いもの。judge が処方の誤りか設計の問題かを振り分けた跡（stuck か fork）が
    無いまま回すと、暴走ガードまで同じ修正が繰り返される。隣り合う全ての 3 つ組で見る。"""
    out = []
    for i in range(2, len(rounds)):
        chain = set.intersection(
            *({u["key"] for u in r["units"] if u["label"] == "block"} for r in rounds[i - 2:i + 1])
        )
        # **台帳から降りていない問いだけを数える**（`resolved` を 1 件置くと永久に黙った——実測。
        # 一方 `decided` を外すと、判断の付いた問いを `held` と書くほか無くなる）。**種類（stuck / fork）では絞らない**
        # ——絞っているのは下の `what == "origin" and domain == "unit"`（域）である。`split` / `rule` は
        # 開いた出どころを持てない（NO_OPEN_ORIGIN）ので、連鎖のキー（必ず [block]＝開いている）を
        # origin に置けるのは結局 stuck と fork だけになり、種類の絞りは恒真だった。恒真なチェックを
        # 残すと読む人は 2 本で守られていると信じる（REVIEW.md「導線を作る手段の優先順位」）。
        listed = {
            k
            for q in rounds[i]["questions"]
            if q["status"] in TRACKED
            for what, domain, k in targets(q)
            if what == "origin" and domain == "unit"
        }
        out.extend((rounds[i]["round"], k) for k in sorted(chain - listed))
    return out


def _round_files(path):
    """ディレクトリの中の `round-<N>.json` を 番号 → パス で返す。記録の名前でないファイル・0 番・同じ番号の別名・1 つも無いのは落とす（load_dir の一部）"""
    found = {}
    for name in sorted(os.listdir(path)):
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
            if not os.path.isdir(os.path.join(path, name)) and not name.startswith("."):
                fail(f"{path}: {name} は記録の名前でない（`round-<N>.json`。N は ASCII の数字）"
                     "——綴り違いが黙って捨てられると、1 ラウンド書かずに飛ばしたのと同じに"
                     "なる。記録でないファイルをこのディレクトリに置くな")
            continue
        n = int(m.group(1))
        # 0 番は load_dir の range(1, ...) から外れ、読まれも検証もされずに捨てられる。
        # 連番の穴は落とすのに 0 番だけ黙って消えるのは、同じ形の取りこぼし。
        if n < 1:
            fail(f"{path}: {name} は 1 から始まる番号でない（round-1.json から始めろ）")
        # ゼロ詰めの別名（round-01.json）は同じ番号に潰れ、片方が読まれもせずに
        # 捨てられる。連番の穴は落とすのに重複が通ると、静かに別の記録を検証する。
        if n in found:
            fail(f"{path}: {name} と {os.path.basename(found[n])} が同じ番号 {n} を指している")
        found[n] = os.path.join(path, name)
    if not found:
        fail(f"{path}: round-<N>.json が 1 つも無い")
    return found


def load_dir(path):
    """`round-<N>.json` を番号順に全部読む。**入口をこれ 1 つにした理由は review-record.py の冒頭 docstring。**"""
    found = _round_files(path)
    rounds = []
    for n in range(1, max(found) + 1):
        if n not in found:
            fail(f"{path}: round-{n}.json が無い（前ラウンド分を消すな。連番の穴は履歴を壊す）")
        rec = load(found[n])
        # 前のレビューの記録が残っていると、古い schema のフィールド不足か base の不一致で
        # ここから先へ進めない。手順書は記録を消すなと言っているので、退避先を案内する。
        validate(rec, found[n], hint="別のレビューの記録が混ざっていないか——"
                                     "混ざっているなら消さずに別ディレクトリへ退避しろ")
        if rec["round"] != n:
            fail(f"{found[n]}: 'round' が {rec['round']}——ファイル名の番号と違う")
        rounds.append(rec)
    return rounds


def check_across_rounds(rounds):
    """隣り合う全ての周の組で突合し（持ち越しの連鎖・defer 台帳・問いの台帳）、全周の defer 台帳を返す。
    出どころの実在（question_origins_exist）は台帳が要るので、周ごとに足した台帳で見る"""
    ledger = {}
    # 連鎖と台帳は隣り合う全ての組で突合する（履歴の途中で壊れていても最新だけ見ると通る）。
    # 台帳は**代入でなく累積**する。組ごとに置き換えると隣の 1 ラウンドしか残らず、
    # 1 ラウンド記録から落とすだけで再審の縛りが消える（手順書は全ラウンドの和と書いている）。
    question_origins_exist(rounds[0], ledger)
    for a, b in zip(rounds, rounds[1:]):
        ledger = validate_against(b, a, ledger)
        question_origins_exist(b, ledger)
    return ledger


def require_stuck_listed(rounds):
    """stuck（同じ [block] が 3 周続いた）なのに問いの台帳に無いキーが在れば落とす。入口は履歴を出した後に呼ぶ"""
    # **落とすのは、直すのに要るものを出し切ってから。** 他の exit 2 の経路は印字より前に在るが、
    # この 1 本だけは「どのキーが 3 周続いたか」を履歴で見ないと直しようがない。印字の前に
    # 落としていたとき、この 1 行以外の診断が何も出なかった。
    for n, k in stuck_unlisted(rounds):
        fail(
            f"round {n}: 同じ [block] が 3 ラウンドの記録に続けて在る（2 ラウンド連続の残存＝stuck）のに"
            f"問いの台帳に無い: {k}（処方の誤りか設計の問題かを judge に振り分けさせ、stuck か fork として載せろ）"
        )
