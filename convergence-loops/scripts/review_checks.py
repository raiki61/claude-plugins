#!/usr/bin/env python3
"""review-record.py の記録の検査: 記録のディレクトリを読み、1 周の中の形を見て、不正なら落とす（exit 2）。

置くのは、1 周の記録だけで決まる、記録が不正（2）に倒れる検査——ディレクトリの読み込み（`load_dir`）・1 周の形（`validate`・
`validate_questions`）。前の周との突合と stuck の振り分けの漏れは review_across.py、阻害要因を数える（exit 1）・印字するのは
review_report.py。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
import os
import re

from record_common import fail, is_int, load, require_dict, require_key, require_list
from review_rules import (
    ASKING, KIND_FOR_REVIEW_STATUS, LABELS, MATERIALS, NO_OPEN_ORIGIN, NUMERIC_FIELDS, ORIGIN_DOMAINS, ORIGIN_NOTE, QUESTION_FIELDS,
    QUESTION_KINDS, QUESTION_STATUS, REVIEW_STATUS, REVIEW_STATUS_FOR_KIND, REVIEW_TO_HUMAN, REVIEWS, STATUS, UNIT_FIELDS,
    WORKTREE_CHECK, WORKTREE_COMMANDS, is_open, origin_not_awaiting, settled_state_errors, targets,
)


def require_fields(obj, fields, what, why, cond):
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


def validate_carry(entry, rec, path, what):
    # **型は見ない。** `from_round` は NUMERIC_FIELDS なので、ここに来る時点で
    # require_fields が整数であることを保証している（2 箇所で見ると片方が恒真になる）。
    # ここが持つのは範囲だけ——1 以上で、今ラウンドより前。
    fr = entry["from_round"]
    if fr < 1:
        fail(f"{path}: {what} の from_round が 1 以上でない: {fr!r}")
    if fr >= rec["round"]:
        fail(f"{path}: {what} の from_round（{fr}）が今ラウンド（{rec['round']}）より前でない")


def _check_round(rec, path):
    """周の番号。連番検査（`rec["round"] != prev["round"] + 1`）は間隔しか見ないので、基点を
    押さえないと負値から始めて連番のまま永久に素通りできる。手順書は「1 から 1 ずつ」。"""
    if not is_int(rec["round"]):
        fail(f"{path}: 'round' が整数でない: {rec['round']!r}")
    if rec["round"] < 1:
        fail(f"{path}: 'round' が 1 以上でない: {rec['round']!r}")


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


# 必須のフィールドが無いときに添える案内（validate の一部）
_MISSING_NOTE = {
    "questions": "（問いの台帳。人に聞く候補が無いなら空の配列を書け）",
    "worktree_check": f"（P1 の局所レビュー全体の前後で {WORKTREE_COMMANDS} を取って"
                      "突き合わせた結果。手順書 references/p1-materials.md の「局所」の項）",
}


def _check_worktree(rec, path):
    """P1 の前後の作業ツリーの突合: object で、status が表 WORKTREE_CHECK に在り、その状態で要るフィールドが在る（validate の一部）"""
    where = f"{path}: worktree_check"
    wc = require_dict(rec["worktree_check"], f"{path}: 'worktree_check'")
    status = require_key(wc, "status", where)
    if status not in WORKTREE_CHECK:
        fail(f"{where} の status が不正: {status!r}（{'/'.join(WORKTREE_CHECK)}）")
    require_fields(wc, WORKTREE_CHECK[status].fields, where, "何を戻したか・なぜ取らなかったかを書け", f"status={status}")


def _check_materials(rec, path):
    """素材: 全素材に明示返答があり、状態ごとに要るフィールドと持ち越しの周（validate の一部）"""
    for name in MATERIALS:
        if name not in rec["materials"]:
            fail(f"{path}: 素材 '{name}' の返答が無い（明示返答は全素材に要る）")
        where = f"{path}: 素材 '{name}'"
        m = require_dict(rec["materials"][name], f"{where} の返答")
        status = require_key(m, "status", where)
        if status not in STATUS:
            fail(f"{where} の status が不正: {status!r}（{'/'.join(STATUS)}）")
        require_fields(m, STATUS[status].fields, where, "何を見たかを書け", f"status={status}")
        if status == "carried_over":
            validate_carry(m, rec, path, f"素材 '{name}'")


def _check_reviews(rec, path):
    """R1〜R4: 全部に判定があり、その R に許す値で、状態ごとに要るフィールドと持ち越しの周（validate の一部）"""
    for name in REVIEWS:
        if name not in rec["reviews"]:
            fail(f"{path}: {name} の verdict が無い（R1〜R4 は全て明示返答が要る）")
        r = require_dict(rec["reviews"][name], f"{path}: {name} の verdict")
        status = require_key(r, "status", f"{path}: {name}")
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
    """units: key の重複・知らないフィールド・label と suggest の処置（validate の一部）。
    key → units の添字を返す（問いの台帳の検査が、出どころのユニットを引くのに使う）"""
    seen_keys = {}
    for i, u in enumerate(rec["units"]):
        where = f"{path}: units[{i}]"
        require_dict(u, where)
        _check_unit_key(u, where, seen_keys)
        seen_keys[u["key"]] = i
        unknown = sorted(set(u) - set(UNIT_FIELDS))
        if unknown:
            fail(f"{where} に知らないフィールドが在る: {', '.join(unknown)}"
                 f"（書けるのは {'/'.join(UNIT_FIELDS)}）")
        if require_key(u, "label", where) not in LABELS:
            fail(f"{where} の label が不正: {u['label']!r}")
        if u["label"] == "suggest":
            _check_suggest_disposition(u, where)
    return seen_keys


def _check_unit_key(u, where, seen_keys):
    """ユニット 1 件の key: 在り、空でなく、前のユニットと重ならない（_check_units の一部）"""
    if "key" not in u:
        fail(f"{where} に key が無い（ラウンド間の突合に使う）")
    if not u["key"]:
        fail(f"{where} の key が空: {u['key']!r}（ラウンド間の突合に使う）")
    # 後勝ちで潰れると、重い方が消えて受容していないものが受容扱いになる。
    if u["key"] in seen_keys:
        fail(
            f"{where} の key が units[{seen_keys[u['key']]}] と同じ: "
            f"{u['key']}（突合の識別子なので 1 ラウンドに 1 つ）"
        )


def _check_suggest_disposition(u, where):
    """suggest のユニットの処置: do-now か defer で、defer なら構造的理由が要る（_check_units の一部）"""
    if "disposition" not in u:
        fail(f"{where} は suggest なので disposition が要る")
    if u["disposition"] not in ("do-now", "defer"):
        fail(f"{where} の disposition が不正: {u['disposition']!r}（do-now/defer）")
    if u["disposition"] == "defer":
        if "reason" not in u:
            fail(f"{where} の defer に構造的理由が無い")
        if not u["reason"]:
            fail(f"{where} の defer の構造的理由（reason）が空: {u['reason']!r}")


def validate(rec, path, hint=None):
    """1 周の記録の形（最上位の必須フィールド・scalar・P1 の前後の作業ツリーの突合・素材・R1〜R4・units・問いの台帳）。前の周との突合は validate_against。
    `hint` は必須のフィールドが無いときの案内に添える（ディレクトリから読んだ記録では、別のレビューの記録が混ざった疑い）"""
    if not isinstance(rec, dict):
        fail(f"{path}: 記録の最上位が object でない")
    for key in ("base", "round", "materials", "units", "reviews", "questions", "worktree_check"):
        if key not in rec:
            extra = _MISSING_NOTE.get(key, "")
            fail(f"{path}: 必須のフィールド '{key}' が無い{extra}"
                 + (f"。{hint}" if hint else ""))
    _check_round(rec, path)
    require_dict(rec["materials"], f"{path}: 'materials'")
    require_list(rec["units"], f"{path}: 'units'")
    require_dict(rec["reviews"], f"{path}: 'reviews'")
    require_list(rec["questions"], f"{path}: 'questions'", "（人に聞く候補が無いなら空の配列）")
    _check_scalars(rec, path)
    _check_worktree(rec, path)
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
    kind = require_key(q, "kind", where)
    if kind not in QUESTION_KINDS:
        fail(f"{where} の kind が不正: {kind!r}（{'/'.join(QUESTION_KINDS)}）")
    status = require_key(q, "status", where)
    if status not in QUESTION_STATUS:
        fail(f"{where} の status が不正: {status!r}（{'/'.join(QUESTION_STATUS)}）")
    extra_fields = QUESTION_KINDS[kind].fields
    require_fields(q, ("reason",) + extra_fields + QUESTION_STATUS[status], where,
                   "きっかけ・根拠を書け", f"kind={kind} / status={status}")
    if "options" in extra_fields:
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
    kind = q["kind"]
    domain = QUESTION_KINDS[kind].domain
    for msg in settled_state_errors(q, rec["units"]):
        fail(f"{where}: {msg}")
    # **開き禁止は域の分岐の外に置く。** `NO_OPEN_ORIGIN` の 2 種類はどちらも域が unit なので
    # 中に置いても今は等価だが、非 unit 域の種類をこの表に足した瞬間にチェックが黙って外れる
    # （`depends` は域に依らずユニットの key なので、その種類でも開いたユニットを指せる）。
    # 「表に足して書き忘れたら落ちる」という当のファイルの規律の、例外になっていた。
    if q["status"] in ASKING and kind in NO_OPEN_ORIGIN:
        _check_no_open_target(rec, q, where, unit_index)
    if domain != "none" and "origin" not in q:
        fail(f"{where} は kind={kind} なので origin が要る（{ORIGIN_NOTE[domain]}）")
    check = _ORIGIN_CHECKS.get(domain)
    if check is None:
        # 種類を足して域を書き忘れたらここで落ちる（列挙の覆いを人の注意に頼らない）。
        fail(f"{where}: kind={kind} の origin の域が不正: {domain!r}（{'/'.join(ORIGIN_DOMAINS)}）")
    check(rec, q, where)


def _check_no_open_target(rec, q, where, unit_index):
    """origin / depends が、開いたユニット（[block] か do-now）を指していない（_check_question_origin の一部）"""
    for _, _domain, k in targets(q):
        if k in unit_index and is_open(rec["units"][unit_index[k]]):
            fail(
                f"{where}: {q['kind']} の origin / depends が [block] / do-now: {k}"
                "（人に聞く前に直す義務が消える。defer にして構造的理由を書け）"
            )


def _origin_in_units(rec, q, where):
    """域 unit: origin は units の key（実在は前の周との突合 question_origins_exist が見る）"""
    if not q.get("origin"):
        fail(f"{where} の origin が空: {q.get('origin')!r}（kind={q['kind']} は units の key を書く）")


def _origin_in_materials(rec, q, where):
    """域 material: origin は素材名で、awaiting の問いならその素材が awaiting_human のまま"""
    origin = q.get("origin")
    if origin not in MATERIALS:
        fail(f"{where} は kind={q['kind']} なので origin は素材名: {origin!r}")
    if origin_not_awaiting(q, rec["materials"]):
        fail(
            f"{where}: awaiting の origin '{origin}' が awaiting_human でない"
            "（動かせた・確かめられたなら resolved にして根拠を書け）"
        )


def _origin_in_reviews(rec, q, where):
    """域 review: origin は R1〜R4 で、未決の問いならその R が種類に合う判定のまま"""
    kind, origin = q["kind"], q.get("origin")
    if origin not in REVIEWS:
        fail(f"{where} は kind={kind} なので origin は R1〜R4: {origin!r}")
    want = REVIEW_STATUS_FOR_KIND[kind]
    if q["status"] in ASKING and rec["reviews"][origin]["status"] != want:
        fail(f"{where}: {kind} の origin {origin} が {want} でない（解けたなら resolved にしろ）")


def _origin_absent(rec, q, where):
    """域 none: origin も depends も持てない"""
    # **origin も depends も持てない。** origin だけ塞いでいたとき、同じ紐づけが
    # depends から通って開いた [block] 全件に帰属が付いた（実測で再現）。
    if targets(q):
        fail(
            f"{where} は kind={q['kind']} なので origin / depends を持てない（出どころを"
            "持たない種類。特定のユニットに紐づけると、帰属と stuck の縛りをそこから外せる）"
        )


# 種類の域 → その域の origin の検査。域の名前の正本は review_rules.ORIGIN_DOMAINS
_ORIGIN_CHECKS = {
    "unit": _origin_in_units, "material": _origin_in_materials, "review": _origin_in_reviews, "none": _origin_absent,
}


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
