#!/usr/bin/env python3
"""review-record.py の周をまたぐ推移: 検査を通った全周の記録から、キー・問い・件数・scalar の推移と、持ち越しの一覧の行を組む。

**機械は解釈しない**——組んだ行は、P2 の judge と人が、再燃や膨張を判断する材料になる。置くのは行の並びを返すだけの関数で、印字は
review_report.py が、阻害要因を数えるのは review_blockers.py がする。
"""
from collections.abc import Mapping, Sequence

from record_types import Round
from review_rules import ASKING, DECIDED_STATUS, MATERIALS, QUESTION_STATUS, REVIEWS, is_open


def carry_summary(rec: Round) -> list[str]:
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


def scalar_changes(rec: Round, prev: Round | None) -> list[str]:
    """前ラウンド比で増えた scalar。**相殺の有無は判定せず、R1 へ渡すだけ。**

    これを阻害要因に混ぜないこと——測れるものをゲートにすると、規則が測れるものへ
    寄る。増分の正当化を求める相手は人（R1）であって、このツールではない。
    """
    if prev is None:
        return []
    out = []
    for name, now in rec.get("scalars", {}).items():
        before = prev.get("scalars", {}).get(name)
        if before is not None and now > before:
            out.append(f"scalar '{name}': {before} → {now}")
    return out


def _reappeared_after_gap(seen: Sequence[bool]) -> int:
    """直したはずのキーが再出現した回数。judge に理由（コード／レビュアー／規約）を問わせる材料。

    seen[i] は round i+1 の記録にそのキーが在ったか。初出は「戻った」ではないので、
    それ以前に一度でも在ったことを条件に入れる。
    """
    return sum(
        1 for i in range(1, len(seen)) if seen[i] and not seen[i - 1] and any(seen[:i - 1])
    )


def _timeline(by_round: Mapping[int, str], n: int) -> str:
    """キーごとの「r1:… → r2:…」の系列。ユニットと問いで同じ形を 2 度書かない。"""
    return " → ".join(
        f"r{r}:{by_round[r]}" if r in by_round else f"r{r}:—" for r in range(1, n + 1)
    )


# 履歴に出す「解けたキー」（今ラウンドの記録に無く、消えてから戻っていないキー）の上限。周と指摘が増えても毎周読む量が
# 増え続けないように絞る（docs/standards/agent-output.md の決まり 1）。今ラウンドに在るキーと消えて戻ったキーは数に入れず全部出す
# ——judge の再燃の判定に要る物なので、上限の例外として残す。今ラウンドに在るキーは 1 周の記録の分だけで、周を重ねても積み上がらない
HISTORY_SOLVED_SHOWN = 10


def _trim_solved(keys: Mapping[str, Mapping[int, str]], n: int) -> tuple[list[str], int]:
    """履歴に出すキー（元の並び）と、省いた件数。

    **judge の判断に要る物は全部残す**: 今ラウンドに在るキー（開いている）と、消えて戻ったキー（再燃。
    `_reappeared_after_gap`）。省くのは解けて戻っていないキーのうち、消えたのが古い物だけで、最後に在った周が新しい順に
    HISTORY_SOLVED_SHOWN 件までは出す（前の周に消えた物は「過去のラウンドの [block] で今ラウンドの記録に無いキー」の
    振り分けで推移を見る）。膨張は件数と scalar の推移の行で見るので、ここでは省かない"""
    keep: list[str] = []
    solved: list[str] = []
    for key, by_round in keys.items():
        seen = [r in by_round for r in range(1, n + 1)]
        (keep if seen[-1] or _reappeared_after_gap(seen) else solved).append(key)
    solved.sort(key=lambda k: max(keys[k]), reverse=True)   # sort は安定なので、同じ周に消えた物は元の並び
    shown = set(keep) | set(solved[:HISTORY_SOLVED_SHOWN])
    return [k for k in keys if k in shown], max(0, len(solved) - HISTORY_SOLVED_SHOWN)


def history(rounds: Sequence[Round], where: str) -> list[str]:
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


def _unit_states(rounds: Sequence[Round]) -> dict[str, dict[int, str]]:
    """ユニットの key → {周: 状態（label。suggest は処置を添える）}"""
    keys: dict[str, dict[int, str]] = {}
    for rec in rounds:
        for u in rec["units"]:
            state = u["label"]
            if u["label"] == "suggest":
                state += "/" + u["disposition"]
            keys.setdefault(u["key"], {})[rec["round"]] = state
    return keys


def _question_states(rounds: Sequence[Round]) -> dict[str, dict[int, str]]:
    """問いの key → {周: 状態(種類)}"""
    qkeys: dict[str, dict[int, str]] = {}
    for rec in rounds:
        for q in rec["questions"]:
            qkeys.setdefault(q["key"], {})[rec["round"]] = f"{q['status']}({q['kind']})"
    return qkeys


def _unit_history(keys: Mapping[str, Mapping[int, str]], n: int, rest: str) -> list[str]:
    """ユニットの key ごとの推移の行（消えて戻った回数を添える）と、省いた件数の行"""
    out = []
    shown, cut = _trim_solved(keys, n)
    for key in shown:
        by_round = keys[key]
        seen = [r in by_round for r in range(1, n + 1)]
        gaps = _reappeared_after_gap(seen)
        note = f"（消えて {gaps} 回戻った）" if gaps else ""
        out.append(f"{key}\n      {_timeline(by_round, n)}{note}")
    if cut:
        out.append(f"ほか {cut} 件のキー（{rest}）")
    return out


def _question_history(qkeys: Mapping[str, Mapping[int, str]], n: int, rest: str) -> list[str]:
    """問いの key ごとの推移の行と、省いた件数の行"""
    out = []
    shown, cut = _trim_solved(qkeys, n)
    for key in shown:
        out.append(f"問い: {key}\n      {_timeline(qkeys[key], n)}")
    if cut:
        out.append(f"ほか {cut} 件の問い（{rest}）")
    return out


def _count_rows(rounds: Sequence[Round], qkeys: Mapping[str, Mapping[int, str]]) -> list[str]:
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


def _scalar_rows(rounds: Sequence[Round]) -> list[str]:
    """scalar ごとの周の推移の行"""
    out = []
    for name in sorted({k for r in rounds for k in r.get("scalars", {})}):
        vals = [r.get("scalars", {}).get(name) for r in rounds]
        out.append(f"scalar '{name}': " + " → ".join("—" if v is None else str(v) for v in vals))
    return out
