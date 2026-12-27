#!/usr/bin/env python3
"""review-record.py の記録の、周をまたぐ突合: 隣り合う周の組を突き合わせ、不正なら落とす（exit 2）。

置くのは、前の周の記録が無いと決まらない検査だけ——持ち越しの連鎖・defer 台帳・問いの台帳の連続性（`validate_against`）・
問いの出どころの実在（`question_origins_exist`）・stuck の振り分けの漏れ（`stuck_unlisted`。落とすのは入口が履歴を
出した後の `require_stuck_listed`）。ディレクトリの読み込みと 1 周の形は review_checks.py、阻害要因を数えるのは
review_blockers.py、印字するのは review_report.py。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
from collections.abc import Sequence

from record_common import fail
from record_types import Reply, Round, UnitKey
from review_rules import (
    MATERIALS, REVIEW_STATUS, REVIEWS, STATUS, TRACKED, Deferred, Ledger, dropped_questions, ledger_shape, reopened_without_evidence, targets,
)


def _check_carry_chain(rec: Round, prev: Round) -> None:
    """持ち越し（carried_over）の連鎖: from_round が前の周の持ち越しと同じか、前の周に見た周の番号か（validate_against の一部）"""
    # 持ち越しの連鎖。from_round は「実際に見たラウンド」なので、前ラウンドも持ち越し
    # なら同じ値、前ラウンドで実際に見たなら前ラウンドの番号。未実施・条件外からは
    # 持ち越せない（持ち越しは判定の流用であって、無かった判定は流用できない）。
    # **前の周の状態が持ち越せるかは、素材と俯瞰の表を引き分けるここで決めて渡す。** 以前は `what`（診断に出す表示名）を `what in REVIEWS` で判別に使って
    # いた——素材側だけ `素材 '…'` の接頭辞が付くので偶然当たっていただけで、**俯瞰側の表示を
    # 整えた瞬間に判別が恒偽になり、全ての俯瞰が素材の規則で検査される**（例外も差分も出ない）。
    # `targets()` で潰したのと同じ「平坦な文字列を域をまたいで比べる」形が、ここに残っていた。
    for name in MATERIALS:
        material = prev["materials"][name]
        _check_carried(f"round {rec['round']}: 素材 '{name}'", rec["materials"][name], material, STATUS[material["status"]].carryable, prev["round"])
    for r in REVIEWS:
        review = prev["reviews"][r]
        _check_carried(f"round {rec['round']}: {r}", rec["reviews"][r], review, REVIEW_STATUS[review["status"]].carryable, prev["round"])


def _check_carried(what: str, now: Reply, before: Reply, carryable: bool, prev_round: int) -> None:
    """今の周の返答 `now` が持ち越しなら、その from_round が、前の周の返答 `before` とつながるか。`carryable` は `before` の状態が
    持ち越しの元になれるか（_check_carry_chain の一部）"""
    if now["status"] != "carried_over":
        return
    if before["status"] == "carried_over":
        if now["from_round"] != before["from_round"]:
            fail(
                f"{what} の持ち越しが連鎖していない: 前ラウンドは "
                f"round {before['from_round']} から、今ラウンドは round {now['from_round']} から"
            )
    elif not carryable:
        fail(f"{what} は前ラウンドが {before['status']} なので持ち越せない（判定が無い）")
    elif now["from_round"] != prev_round:
        fail(
            f"{what} の from_round（{now['from_round']}）が前ラウンド"
            f"（{prev_round}）でない——前ラウンドは実際に見ている"
        )


def _check_defer_ledger(rec: Round, prev: Round, carried: Ledger) -> Ledger:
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
    ledger = dict(carried)
    ledger.update({
        u["key"]: Deferred(u.get("reason"), prev["round"])
        for u in prev["units"]
        if u["label"] == "suggest" and u.get("disposition") == "defer"
    })
    for msg in reopened_without_evidence(rec["units"], ledger):
        fail(f"round {rec['round']}: {msg}")
    return ledger


def _check_question_ledger(rec: Round, prev: Round) -> None:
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


def validate_against(rec: Round, prev: Round, carried: Ledger) -> Ledger:
    """前ラウンドとの突合のうち、記録の不正（2）に倒すもの。`carried` は前の周より前までの defer 台帳で、前の周の分を足した台帳を返す"""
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


def question_origins_exist(rec: Round, ledger: Ledger) -> None:
    """保留中の問いの出どころ（units の key）が、今ラウンドの units か defer 台帳に在ること。
    defer は受容が続く限り記録から落ちてよい（台帳が持つ）ので、units だけを見ると
    正当な記録を弾く。どちらにも無ければ、欠陥は直ったのに問いだけが生き残っている。"""
    here = {u["key"] for u in rec["units"]}
    for i, q in enumerate(rec["questions"]):
        if q["status"] not in TRACKED:
            continue
        for target in targets(q):
            # 見るのは域が unit のものだけ（素材名・R 名は units に無くて当然）。`depends` は
            # 域に依らず unit なので、どの種類の問いでも実在を見る——ここを種類で絞っていた
            # とき、綴り違いが黙って無効になり 1 文字で「聞く時」の結論が反転した（実測）。
            if target.domain != "unit":
                continue
            if target.value not in here and target.value not in ledger:
                fail(
                    f"round {rec['round']}: questions[{i}] の {target.field} が今ラウンドの units にも "
                    f"defer 台帳にも無い: {target.value}（直ったなら resolved にして根拠を書け）"
                )


def stuck_unlisted(rounds: Sequence[Round]) -> list[tuple[int, UnitKey]]:
    """同じ [block] キーが 3 ラウンドの記録に続けて在る（＝2 ラウンド連続の残存。手順書の stuck）
    のに、問いの台帳に無いもの。judge が処方の誤りか設計の問題かを振り分けた跡（stuck か fork）が
    無いまま回すと、暴走ガードまで同じ修正が繰り返される。隣り合う全ての 3 つ組で見る。"""
    out: list[tuple[int, UnitKey]] = []
    for i in range(2, len(rounds)):
        chain = set.intersection(
            *({u["key"] for u in r["units"] if u["label"] == "block"} for r in rounds[i - 2:i + 1])
        )
        # **台帳から降りていない問いだけを数える**（`resolved` を 1 件置くと永久に黙った——実測。
        # 一方 `decided` を外すと、判断の付いた問いを `held` と書くほか無くなる）。**種類（stuck / fork）では絞らない**
        # ——絞っているのは下の `target.domain == "unit"`（域）である。`split` / `rule` は
        # 開いた出どころを持てない（NO_OPEN_ORIGIN）ので、連鎖のキー（必ず [block]＝開いている）を
        # origin に置けるのは結局 stuck と fork だけになり、種類の絞りは恒真だった。恒真なチェックを
        # 残すと読む人は 2 本で守られていると信じる（REVIEW.md「導線を作る手段の優先順位」）。
        listed = {
            target.value
            for q in rounds[i]["questions"]
            if q["status"] in TRACKED
            for target in targets(q)
            if target.field == "origin" and target.domain == "unit"
        }
        out.extend((rounds[i]["round"], k) for k in sorted(chain - listed))
    return out


def check_across_rounds(rounds: Sequence[Round]) -> Ledger:
    """隣り合う全ての周の組で突合し（持ち越しの連鎖・defer 台帳・問いの台帳）、全周の defer 台帳を返す。
    出どころの実在（question_origins_exist）は台帳が要るので、周ごとに足した台帳で見る"""
    ledger: Ledger = {}
    # 連鎖と台帳は隣り合う全ての組で突合する（履歴の途中で壊れていても最新だけ見ると通る）。
    # 台帳は**代入でなく累積**する。組ごとに置き換えると隣の 1 ラウンドしか残らず、
    # 1 ラウンド記録から落とすだけで再審の縛りが消える（手順書は全ラウンドの和と書いている）。
    question_origins_exist(rounds[0], ledger)
    for a, b in zip(rounds, rounds[1:]):
        ledger = validate_against(b, a, ledger)
        question_origins_exist(b, ledger)
    return ledger


def require_stuck_listed(rounds: Sequence[Round]) -> None:
    """stuck（同じ [block] が 3 周続いた）なのに問いの台帳に無いキーが在れば落とす。入口は履歴を出した後に呼ぶ"""
    # **落とすのは、直すのに要るものを出し切ってから。** 他の exit 2 の経路は印字より前に在るが、
    # この 1 本だけは「どのキーが 3 周続いたか」を履歴で見ないと直しようがない。印字の前に
    # 落としていたとき、この 1 行以外の診断が何も出なかった。
    for n, k in stuck_unlisted(rounds):
        fail(
            f"round {n}: 同じ [block] が 3 ラウンドの記録に続けて在る（2 ラウンド連続の残存＝stuck）のに"
            f"問いの台帳に無い: {k}（処方の誤りか設計の問題かを judge に振り分けさせ、stuck か fork として載せろ）"
        )
