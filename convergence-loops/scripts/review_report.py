#!/usr/bin/env python3
"""review-record.py の出力: 今の周の阻害要因（exit 1 の元）を数え、持ち越し・scalar・全周の履歴と「聞く時」を人と judge に向けて組む。

置くのは、検査を通った記録だけを読む物——阻害要因と帰属（`blockers`）・連続 2 ラウンドの会計（`round_accounting`）・
持ち越しと scalar の一覧・履歴（`history`）・阻害要因と「聞く時」の印字（`print_blockers`。止める訳のキーを返す）。
記録の不正（2）に倒すのは review_checks.py（1 周の形）と review_across.py（周をまたぐ突合）。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
from cli_base import print_list
from record_common import BLOCKERS_SHOWN
from review_rules import (
    ASKING, DECIDED_STATUS, MATERIALS, QUESTION_STATUS, QUESTION_STATUS_LABEL, REVIEW_STATUS, REVIEW_TO_HUMAN, REVIEWS, RUNAWAY_ROUNDS,
    STATUS, WORKTREE_CHECK, WORKTREE_COMMANDS, is_open, targets,
)

# 「聞く時」の分岐を外のツールが読めるように定数で持つ。**文言を直すときはここを直す**
# ——本文に生リテラルで書くと、読む側が部分一致で写しを持ち、文言を変えた周に分岐が黙って倒れる。
# 止める訳の人向けの文（キーは print_blockers が返す "premise_escalate"・"round_limit"・"work_exhausted"）。**読む側は --json の stop（キー）を読み、
# 文を読まない**——文言はここで自由に直してよい。
STOP_PREMISE = "前提不成立が確定（escalate）"
STOP_WORK_EXHAUSTED = "答え無しに進める仕事は無い"
STOP_ROUND_LIMIT = "暴走ガード（総ラウンドの上限）に達した"


def bullet(s):
    """1 項目を `  - ` の行として組む。**役の自由文が何行でも、2 行目以降は字下げして続ける。**

    以前は読む側（2026-12-06 に消した graphloops の rules の stop_branch）が「行頭が空白でない行」だけを判定行として読んでいた。
    人が読む出力でも、項目の自由文が見出しの行に見えないように字下げは続ける。
    その成立条件は「印字に埋まる自由文が行頭を作らないこと」で、**条件を満たす場所はここ 1 か所**
    ——書く側（記録に文字列を置く 19 のノード）を 1 つずつ覆う形では、覆いの外が残る（実測 2026-09-13:
    書く側の覆いは judge の 2 ノードだけで、materials[].reason・reviews[].reason・questions[].resolution・
    stop.premise_check の key / reason の 4 入口が外に在り、改行 1 文字で周の分岐を倒せた）。
    ここで潰せば、将来 print を足しても bullet を通す限り同じ穴は開かない。

    **切る位置は splitlines が正本**——読む側も splitlines で行に割るので、\\n だけを置換すると
    \\r・\\x0b・\\x1c・\\u2028 等が素通りして、同じ穴が別の文字で開く（母数は「改行文字」でなく
    「splitlines が行と見なす文字」）。
    """
    return "  - " + "\n    ".join(str(s).splitlines() or [""])


# 今ラウンドに立った問いの出どころには、帰属でなくこの印を付ける。**印が要るのは、
# 問いが付いているのに「仕事」に数えられている理由が、これが無いと読み手に見えないから。**
# 肯定の文言なので、「立った周には聞かない」が効いていることを検査で positive に確かめられる。
NOTE_FRESH = "（今ラウンドに立った問い——再審は次の周）"


def _row(msg, target, asked, fresh):
    """阻害要因の 1 行を (本文, 帰属) にする。`target` は `(域, 値)` の組で、**平坦な文字列に
    しない**——unit の key がリテラル `"R2"` や素材名だと、別の域の問いがその行を掴む。
    帰属しないが今ラウンドの問いが指しているものには、なぜ「仕事」のままなのかを本文に添える。"""
    if target in asked:
        return (msg, True)
    return (msg + NOTE_FRESH if target in fresh else msg, False)


def blockers(rec, prev=None, ledger=None, prev_blocks=None):
    """今ラウンドの阻害要因を (本文, 帰属) の組で返す。**帰属は真偽の 2 値だけ**——
    帰属する阻害は「答えを待っている」、しない阻害は「まだ仕事が在る」。連続 2 ラウンドの
    会計のような合成行は帰属の概念を持たないので、ここには混ぜない（round_accounting が別に持つ）。

    **帰属を認めるのは、前の周にも同じ key で保留だった問いが今ラウンドで指す出どころだけ。**
    今ラウンドに初めて立った問いは、まだ再審を 1 周もくぐっていないので「答えを待っている」では
    ない。縛っているのは**問いの key の同一性**であって出どころの固定ではない——再審で
    `thrash` から `fork` へ振り替えて出どころを書き直すのは正当な記録なので、そこは弾かない。ここを今ラウンド
    だけで見ていたとき、機械は問いが立ったその周に「ここで止めて聞け」と出していた——
    「載せた周には聞かない」という当の設計が、同じ出力の中で破れていた（実測）。
    prev が無い初回ラウンドでは帰属が空になり、原理的に聞かない（収束が次ラウンド以降なのと同じ既定）。

    prev を渡すと **[block] の行に** 過去ラウンド比の注記（新規 / 残存）を、台帳に在るキーには
    （既受容の再審）を添える。prev_blocks は「過去に [block] だったキー」の集合（全ラウンドの和）。"""
    ledger = ledger or {}
    prev_blocks = prev_blocks or set()
    asked, fresh = _attribution(rec, prev)
    out = _material_rows(rec, asked, fresh) + _worktree_rows(rec) + _empty_units_rows(rec) + _unit_rows(rec, prev, ledger, prev_blocks, asked, fresh) \
        + _review_rows(rec, asked, fresh)
    if not out:
        out = _skipped_pr_rows(rec)
    return out


def _attribution(rec, prev):
    """未決の問いが指す出どころ（(域, 値) の組）を、帰属する物（前の周から持ち越した問い）と今の周に立った物に分けて返す"""
    carried_q = (
        {q["key"] for q in prev["questions"] if q["status"] in ASKING} if prev else set()
    )
    asked, fresh = set(), set()
    for q in rec["questions"]:
        if q["status"] not in ASKING:
            continue
        where = asked if q["key"] in carried_q else fresh
        where.update((domain, k) for _, domain, k in targets(q))
    return asked, fresh


def _material_rows(rec, asked, fresh):
    """止めている素材（未実施・人の起動待ち）の行"""
    out = []
    for name in MATERIALS:
        m = rec["materials"][name]
        if STATUS[m["status"]].blocks:
            label = "人の起動待ち" if m["status"] == "awaiting_human" else "未実施"
            out.append(_row(f"素材 '{name}' が{label}: {m['reason']}",
                            ("material", name), asked, fresh))
    return out


def _worktree_rows(rec):
    """P1 の前後の作業ツリーの突合を取らなかったときの行。どの問いの出どころにもならない（帰属しない＝仕事）"""
    wc = rec["worktree_check"]
    if not WORKTREE_CHECK[wc["status"]].blocks:
        return []
    return [(f"P1 の前後の作業ツリーの突合が未実施: {wc['reason']}"
             f"（P1 をやり直し、前後で {WORKTREE_COMMANDS} を取って突き合わせろ）", False)]


def _empty_units_rows(rec):
    """素材に found が在るのに units が空のときの行"""
    # 「見つけた」と書いた素材が 1 つでも在るのに units が空なら、judge が根本ユニットに
    # 落としていないか、落とした結果が記録に載っていない。中身は解釈しないが、
    # 「正直に見つけたと書いたのに 1 件も挙げていない」という形だけは数えられる。
    # **[nit] を 1 件置けば形は満たせる。中身は機械が保証しない**——記録を弱く書けば黙るのは
    # 「開いたユニットを記録から落とす」のと同じ族で、どちらも key と label が履歴と最終報告に
    # 残るので人が見る。**「開いた unit が 0」に変えるな**——[nit] だけ・defer だけで終わる周は
    # 正当な収束の形（defer は定義上この PR で直さない）なので、素材を found と正直に書いた
    # 周に限って exit 0 が原理的に出なくなり、記録を偽る以外の収束経路が消える。
    if not rec["units"]:
        got = [n for n in MATERIALS if rec["materials"][n]["status"] == "found"]
        if got:
            return [(
                f"素材が found なのに units が空: {', '.join(got)}"
                "（見つけたものを根本ユニットに落としたか確かめろ）",
                False,
            )]
    return []


def _unit_rows(rec, prev, ledger, prev_blocks, asked, fresh):
    """開いたユニット（[block] と do-now）の行。前の周が在れば、新規・残存・既受容の再審の注記を添える"""
    out = []
    for u in rec["units"]:
        if not is_open(u):
            continue
        head = "[block] 未解消" if u["label"] == "block" else "[suggest] do-now 未対応"
        note = ""
        if prev is not None:
            if u["key"] in ledger:
                note = f"（既受容 defer の再審。新証拠: {u['reopen_evidence']}）"
            elif u["label"] == "block" and u["key"] in prev_blocks:
                # 「stuck の疑い」とは書かない——手順書の stuck は 2 ラウンド連続で、
                # 全ラウンドの和で見るこの印はそれより広く発火する（一度消えて別原因で
                # 戻った場合にも付き、履歴側の「消えて N 回戻った」と矛盾する）。
                note = "（残存——過去のラウンドにも在った）"
            elif u["label"] == "block":
                note = "（新規）"
        out.append(_row(f"{head}{note}: {u['key']}", ("unit", u["key"]), asked, fresh))
    return out


def _review_rows(rec, asked, fresh):
    """止めている R の判定の行（人に諮る値は見出しを分け、帰属を付ける）"""
    out = []
    for name in REVIEWS:
        r = rec["reviews"][name]
        if not REVIEW_STATUS[r["status"]].blocks:
            continue
        if r["status"] not in REVIEW_TO_HUMAN:
            out.append((f"{name} が {r['status']}: {r['reason']}", False))
        else:
            out.append(_row(
                f"{name} が {r['status']}（収束を宣言せずユーザーに諮れ）: {r['reason']}",
                ("review", name), asked, fresh,
            ))
    return out


def _skipped_pr_rows(rec):
    """ほかに阻害要因が無いのに R3 / R4 が not_applicable の行（P-R を飛ばした）"""
    out = []
    # R3 / R4 の not_applicable は「P-R に到達していない」の意味なので、到達を妨げる
    # 阻害要因が他に無いなら、P-R を飛ばしたことになる。
    for name in REVIEWS:
        r = rec["reviews"][name]
        if r["status"] == "not_applicable":
            out.append((
                f"{name} が not_applicable だが、P-R への到達を妨げる阻害要因が記録に無い"
                f"（[block] 0・素材の未実施 0 なら P-R を実行しろ）: {r['reason']}",
                False,
            ))
    return out


def carry_summary(rec):
    """持ち越しの一覧。機械は中身を見ないので、何ラウンド前の判定かを見せるだけ。"""
    out = []
    # 表示名から域を復元しない（review_across.validate_against と同じ理由）。名前の並びを域と一緒に持つ。
    for label, entries, names in (
        ("素材", rec["materials"], MATERIALS),
        ("俯瞰", rec["reviews"], REVIEWS),
    ):
        for name in names:
            e = entries[name]
            if e["status"] == "carried_over":
                age = rec["round"] - e["from_round"]
                out.append(f"{label} {name}: round {e['from_round']} の判定を流用（{age} ラウンド前）")
    return out


def scalar_changes(rec, prev):
    """前ラウンド比で増えた scalar。**相殺の有無は判定せず、R1 へ渡すだけ。**

    これを阻害要因に混ぜないこと——測れるものをゲートにすると、規則が測れるものへ
    寄る。増分の正当化を求める相手は人（R1）であって、このツールではない。
    """
    if prev is None:
        return []
    out = []
    # `or {}` で正規化しない。**非 dict は末尾の例外境界で exit 2 に倒すのが正しい**——
    # falsy を黙って空 dict に読み替えると、`"scalars": 0` のような壊れた記録が「scalar なし」
    # として通る（review-record.py の冒頭 docstring の「検査を足すときは境界に頼れ」と同じ理由）。
    for name, now in rec.get("scalars", {}).items():
        before = prev.get("scalars", {}).get(name)
        if isinstance(before, (int, float)) and now > before:
            out.append(f"scalar '{name}': {before} → {now}")
    return out


def reappeared_after_gap(seen):
    """直したはずのキーが再出現した回数。judge に理由（コード／レビュアー／規約）を問わせる材料。

    seen[i] は round i+1 の記録にそのキーが在ったか。初出は「戻った」ではないので、
    それ以前に一度でも在ったことを条件に入れる。
    """
    return sum(
        1 for i in range(1, len(seen)) if seen[i] and not seen[i - 1] and any(seen[:i - 1])
    )


def timeline(by_round, n):
    """キーごとの「r1:… → r2:…」の系列。ユニットと問いで同じ形を 2 度書かない。"""
    return " → ".join(
        f"r{r}:{by_round[r]}" if r in by_round else f"r{r}:—" for r in range(1, n + 1)
    )


# 履歴に出す「解けたキー」（今ラウンドの記録に無く、消えてから戻っていないキー）の上限。周と指摘が増えても毎周読む量が
# 増え続けないように絞る（docs/standards/agent-output.md の決まり 1）。今ラウンドに在るキーと消えて戻ったキーは数に入れず全部出す
# ——judge の再燃の判定に要る物なので、上限の例外として残す。今ラウンドに在るキーは 1 周の記録の分だけで、周を重ねても積み上がらない
HISTORY_SOLVED_SHOWN = 10


def _trim_solved(keys, n):
    """履歴に出すキー（元の並び）と、省いた件数。

    **judge の判断に要る物は全部残す**: 今ラウンドに在るキー（開いている）と、消えて戻ったキー（再燃。
    `reappeared_after_gap`）。省くのは解けて戻っていないキーのうち、消えたのが古い物だけで、最後に在った周が新しい順に
    HISTORY_SOLVED_SHOWN 件までは出す（前の周に消えた物は「過去のラウンドの [block] で今ラウンドの記録に無いキー」の
    振り分けで推移を見る）。膨張は件数と scalar の推移の行で見るので、ここでは省かない"""
    keep, solved = [], []
    for key, by_round in keys.items():
        seen = [r in by_round for r in range(1, n + 1)]
        (keep if seen[-1] or reappeared_after_gap(seen) else solved).append(key)
    solved.sort(key=lambda k: max(keys[k]), reverse=True)   # sort は安定なので、同じ周に消えた物は元の並び
    shown = set(keep) | set(solved[:HISTORY_SOLVED_SHOWN])
    return [k for k in keys if k in shown], max(0, len(solved) - HISTORY_SOLVED_SHOWN)


def history(rounds, where="記録のディレクトリ"):
    """全ラウンドの傾向。**機械は解釈しない**——judge が読んで、再燃の原因（コード／
    レビュアー／規約）や目的の外への膨張を判断する材料にする。人には最終報告の冒頭。

    キーの推移は `_trim_solved` で絞り、省いた件数と、全部の推移の在り処（`where` の round-<N>.json）を書く。"""
    if len(rounds) < 2:
        return []
    n = rounds[-1]["round"]
    rest = f"今ラウンドの記録に無く、消えてから戻っていない物のうち、消えたのが古い物。全部の推移は {where} の round-<N>.json に在る"
    keys = _unit_states(rounds)
    qkeys = _question_states(rounds)
    return _unit_history(keys, n, rest) + _question_history(qkeys, n, rest) + _count_rows(rounds, qkeys) + _scalar_rows(rounds)


def _unit_states(rounds):
    """ユニットの key → {周: 状態（label。suggest は処置を添える）}"""
    keys = {}
    for rec in rounds:
        for u in rec["units"]:
            state = u["label"]
            if u["label"] == "suggest":
                state += "/" + u["disposition"]
            keys.setdefault(u["key"], {})[rec["round"]] = state
    return keys


def _question_states(rounds):
    """問いの key → {周: 状態(種類)}"""
    qkeys = {}
    for rec in rounds:
        for q in rec["questions"]:
            qkeys.setdefault(q["key"], {})[rec["round"]] = f"{q['status']}({q['kind']})"
    return qkeys


def _unit_history(keys, n, rest):
    """ユニットの key ごとの推移の行（消えて戻った回数を添える）と、省いた件数の行"""
    out = []
    shown, cut = _trim_solved(keys, n)
    for key in shown:
        by_round = keys[key]
        seen = [r in by_round for r in range(1, n + 1)]
        gaps = reappeared_after_gap(seen)
        note = f"（消えて {gaps} 回戻った）" if gaps else ""
        out.append(f"{key}\n      {timeline(by_round, n)}{note}")
    if cut:
        out.append(f"ほか {cut} 件のキー（{rest}）")
    return out


def _question_history(qkeys, n, rest):
    """問いの key ごとの推移の行と、省いた件数の行"""
    out = []
    shown, cut = _trim_solved(qkeys, n)
    for key in shown:
        out.append(f"問い: {key}\n      {timeline(qkeys[key], n)}")
    if cut:
        out.append(f"ほか {cut} 件の問い（{rest}）")
    return out


def _count_rows(rounds, qkeys):
    """周ごとの要対応の件数と、問いの台帳の件数（保留・人へ・ループが決めた）の行"""
    out = []
    open_counts = [sum(1 for u in r["units"] if is_open(u)) for r in rounds]
    out.append("要対応（[block]＋do-now）の件数: " + " → ".join(map(str, open_counts)))
    if qkeys:
        # 「ループが決めた」は DECIDED_STATUS の全部（decided も resolved も）。resolved だけを数えていた
        # 間は、出どころの欠陥が開いたままの decided が 3 つのどこにも入らず、件数から黙って消えた。
        # 3 つの群で QUESTION_STATUS を漏れなく覆う（状態を足したら、どの群に数えるかをここで決める）
        assert set(ASKING) | set(DECIDED_STATUS) == set(QUESTION_STATUS)
        groups = (("held",), ("escalate",), DECIDED_STATUS)
        out.append("問いの台帳の件数（保留・人へ・ループが決めた）: " + " → ".join(
            "・".join(
                str(sum(1 for q in r["questions"] if q["status"] in g))
                for g in groups
            )
            for r in rounds
        ))
    return out


def _scalar_rows(rounds):
    """scalar ごとの周の推移の行"""
    out = []
    for name in sorted({k for r in rounds for k in r.get("scalars", {})}):
        vals = [r.get("scalars", {}).get(name) for r in rounds]
        out.append(f"scalar '{name}': " + " → ".join("—" if v is None else str(v) for v in vals))
    return out


def round_accounting(prev):
    """前ラウンドの記録の有無と阻害要因から、連続 2 ラウンドの会計の行を返す（今ラウンドの阻害には混ぜない）"""
    # 連続 2 ラウンドの会計。今ラウンドが阻害なしでも、前ラウンドに阻害があれば 1 ラウンド目。
    # **これを writer に数えさせない**——採点を自己申告にしないのと同じ理由。
    # これは今ラウンドの阻害ではなく帰属の概念を持たないので、blockers の戻り値に混ぜず
    # ここで別に持つ（混ぜると呼び出し側が 3 値目を書かされ、表示は真偽・判定は 3 値という
    # 2 通りの読み方が同じフィールドに同居する）。回せば消えるので「仕事」にも数えない。
    accounting = []
    if prev is None:
        accounting.append("前ラウンドの記録が無い（連続 2 ラウンドの 1 ラウンド目。収束は次ラウンド以降）")
    else:
        prev_found = blockers(prev)
        if prev_found:
            accounting.append(
                f"前ラウンドに阻害要因が {len(prev_found)} 件あった"
                "（連続 2 ラウンドの 1 ラウンド目。今ラウンドが阻害なしでも収束は次ラウンド）"
            )
    return accounting


def print_blockers(found, accounting, rec, where="記録のディレクトリ"):
    """収束を妨げるものを並べ、人に聞く時かを言う。止める訳のキー（"premise_escalate"・"round_limit"・"work_exhausted"。止めないなら None）を返す——入口が --json の stop に出す。

    止める訳が重なったら、前提不成立の確定・暴走ガード・答え無しに進める仕事が尽きた、の順に 1 つを選ぶ（前提不成立は残る仕事が
    全部その答えに従属するので先に聞く。暴走ガードの周は帰属しない仕事が残っていても止めるので、「先に直せ」を出さない）。

    並べるのは BLOCKERS_SHOWN 件まで（docs/standards/agent-output.md の決まり 1・2）。件数の見出しと、下の
    「聞く時」の数えは全件で行う——絞るのは会話に出す量だけで、判定は変えない"""
    stop = None
    if found or accounting:
        print(f"収束を妨げるもの {len(found) + len(accounting)} 件:")
        # 切るときは帰属しない物（今直せる仕事）から選ぶ——「帰属しない N 件を先に直せ」と言う件が、帰属する物に
        # 押し出されて見えなくならないように。並びは元のまま（切らない量なら出力は前と同じ）
        keep = set(sorted(range(len(found)), key=lambda i: found[i][1])[:BLOCKERS_SHOWN])
        for i, (msg, asked) in enumerate(found):
            if i in keep:
                print(bullet(msg + ("（保留の問いに帰属——答えを待っている）" if asked else "")))
        cut = [a for i, (_, a) in enumerate(found) if i not in keep]
        if cut:
            cut_waiting = sum(1 for a in cut if a)
            print(bullet(f"ほか {len(cut)} 件（うち保留の問いに帰属 {cut_waiting} 件。全部は {where} の最新の周の記録に在る。"
                         "出した分を直して打ち直すと次が出る）"))
        for msg in accounting:
            print(bullet(msg))
        stop, line = _stop_reason(found, rec)
        if line:
            print(line)
        # 上限を越えた知らせは、止める訳を 1 つ選ぶ if の外で出す——前提不成立が先に選ばれた周でも落とさない
        if over_limit(rec):
            print(over_limit(rec))
    return stop


def _stop_reason(found, rec):
    """止める訳のキー（止めないなら None）と、「聞く時」の 1 行（言うことが無ければ None）を選ぶ（print_blockers の一部）"""
    # 人に聞く時。**writer が数えるな**——聞くのが早すぎると、次の周の目が解けた問いで
    # 人を止める。遅すぎることは無い（帰属しない阻害が 0 になった瞬間に出る）。
    waiting = sum(1 for _, a in found if a)
    work = len(found) - waiting
    if any(q["kind"] == "premise" and q["status"] == "escalate" for q in rec["questions"]):
        # 「再審で」と書くな——この短絡は持ち越しを条件にしないので、問いが立った
        # その周にも発火する（手順書がそう設計している。premise だけの例外）。同じ出力に
        # 「今ラウンドに立った問い——再審は次の周」と並ぶと、読み手には矛盾にしか見えない。
        return "premise_escalate", f"{STOP_PREMISE}——残る仕事は全てその答えに従属する。ここで止めて聞け（最終報告の冒頭）。"
    if rec["round"] >= RUNAWAY_ROUNDS:
        return "round_limit", (f"{STOP_ROUND_LIMIT}（round {rec['round']}・上限 {RUNAWAY_ROUNDS}）——収束せずとして止め、"
                               "台帳の held / escalate をまとめて聞け（最終報告の冒頭）。")
    if waiting and not work:
        return "work_exhausted", (f"残る阻害要因は保留の問いに帰属するものだけ（{waiting} 件）——"
                                  f"{STOP_WORK_EXHAUSTED}。ここで止めて聞け（最終報告の冒頭）。")
    if waiting:
        return None, f"保留の問いに帰属する阻害要因 {waiting} 件は聞くのを待て——帰属しない {work} 件を先に直せ（聞くのはまだ）。"
    return None, None


def over_limit(rec):
    """上限を越えた周（round が RUNAWAY_ROUNDS より大きい）なら、その知らせの文。越えていなければ空"""
    over = rec["round"] - RUNAWAY_ROUNDS
    if over <= 0:
        return ""
    return (f"上限を {over} 周越えている——人が続けると決めた周でないなら、round {RUNAWAY_ROUNDS} で止めていない"
            "手順の逸脱（最終報告に書け）。")


def print_context(rounds, where):
    """判定の前に出す、判断の材料の一覧: 増えた scalar・持ち越し・今の周の問いの台帳・全周の履歴"""
    rec = rounds[-1]
    prev = rounds[-2] if len(rounds) > 1 else None
    print_list("増えた scalar（阻害要因ではない。相殺する削除があるか R1 に見せろ）:", scalar_changes(rec, prev), bullet)
    print_list("持ち越し（機械は中身を見ない。古いものほど、見直す理由が無いかを疑え）:", carry_summary(rec), bullet)

    if rec["questions"]:
        print("問いの台帳（人に聞く候補。載せた周には聞かない——次の周の judge が再審する。"
              "目的の内側でないかは R1 が監査）:")
        for q in rec["questions"]:
            tag = QUESTION_STATUS_LABEL[q["status"]]
            tail = q["reason"] if q["status"] in ASKING else q["resolution"]
            print(bullet(f"[{tag}] {q['kind']}: {q['key']} — {tail}"))

    # `if rounds:` は書かない——`load_dir` が空なら fail するので恒真だった。
    print_list(f"履歴（round 1〜{rec['round']}。P2 の judge に渡せ。機械は解釈しない）:", history(rounds, where), bullet)


def past_block_keys(rounds):
    """今の周より前のどれかの周で [block] だったキー（全周の和）"""
    return {
        u["key"] for r in rounds[:-1] for u in r["units"] if u["label"] == "block"
    }


def print_gone_keys(rec, prev, ledger, prev_blocks):
    """前の周まで在って、今の周の記録に無いキー（defer と、過去の [block]）。機械は数えない"""
    if prev is None:
        return
    here = {u["key"] for u in rec["units"]}
    print_list("前ラウンドの defer で今ラウンドの記録に無いキー（台帳には残る。最終報告に載せろ）:",
               [k for k in ledger if k not in here], bullet)
    # **機械はこれを数えない**——一覧は判定でなく P2 の judge への入力である（数えられない
    # 理由の 2 通りの検討は手順書 P2「履歴との突合」が持つ。ここに写すと片方が腐る）。
    print_list("過去のラウンドの [block] で今ラウンドの記録に無いキー"
               "（直ったのか、記録から落ちたのかは機械には見えない。P2「履歴との突合」でルーターに掛けろ）:",
               [k for k in sorted(prev_blocks) if k not in here], bullet)


def print_open_questions(rec):
    """台帳に未決の問いが残っていれば、その件数を言う（阻害要因の有無に依らない）"""
    # 台帳に未決が残っていれば、人が決めることは残っている。**exit 0 と exit 1 の両方で言う**
    # ——「聞く時」の 3 分岐は帰属する阻害が在るときにしか通らないので、`thrash` / `split` /
    # `rule` のように出どころで手を止めない問いだけが残る周も、阻害要因が 0 の周も、台帳が
    # 黙ったまま終わっていた（同梱の雛形 3 周がまさにその形だった）。数え直しを片側にだけ
    # 置くと、同じ非対称がそのまま戻る。
    open_q = [q for q in rec["questions"] if q["status"] in ASKING]
    if open_q:
        to_human = sum(1 for q in open_q if q["status"] == "escalate")
        print(f"台帳に未決の問いが {len(open_q)} 件（うち人へ {to_human} 件）——"
              "阻害要因の有無に依らず、最終報告の冒頭に載せろ。")
