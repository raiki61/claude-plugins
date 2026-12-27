#!/usr/bin/env python3
"""review-record.py の阻害要因（exit 1 の元）の数え方: 検査を通った記録から、収束を妨げる物と、その帰属（人の答えを待っているか・まだ仕事か）を出す。

置くのは、記録を読んで値を返すだけの関数——今の周の阻害要因（`blockers`）・連続 2 ラウンドの会計（`round_accounting`）・過去の周に
[block] だったキー（`past_block_keys`）。印字と「聞く時」の判断は review_report.py、記録の不正（2）に倒すのは review_checks.py と
review_across.py。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
import typing
from collections.abc import Sequence, Set

from record_types import Round, Unit, UnitKey
from review_rules import (
    ASKING, MATERIALS, REVIEW_STATUS, REVIEW_TO_HUMAN, REVIEWS, STATUS, WORKTREE_CHECK, WORKTREE_COMMANDS, Ledger, OriginDomain, is_open, targets,
)

_NO_LEDGER: Ledger = {}

class Blocker(typing.NamedTuple):
    """阻害要因 1 件"""
    text: str
    waiting: bool = False  # 帰属——前の周から持ち越した未決の問いの答えを待っているか（偽なら、まだ仕事が在る）


# 今ラウンドに立った問いの出どころには、帰属でなくこの印を付ける。**印が要るのは、
# 問いが付いているのに「仕事」に数えられている理由が、これが無いと読み手に見えないから。**
# 肯定の文言なので、「立った周には聞かない」が効いていることを検査で positive に確かめられる。
NOTE_FRESH = "（今ラウンドに立った問い——再審は次の周）"


class _Asked:
    """未決の問いが指す出どころ（(域, 値) の組）。前の周から持ち越した問いの物（carried）と、今の周に立った問いの物（fresh）に分けて持つ。
    出どころを**平坦な文字列にしない**——unit の key がリテラル `"R2"` や素材名だと、別の域の問いがその行を掴む。"""

    def __init__(self, rec: Round, prev: Round | None) -> None:
        before = {q["key"] for q in prev["questions"] if q["status"] in ASKING} if prev else set()
        self.carried: set[tuple[OriginDomain, str]] = set()
        self.fresh: set[tuple[OriginDomain, str]] = set()
        for q in rec["questions"]:
            if q["status"] in ASKING:
                where = self.carried if q["key"] in before else self.fresh
                where.update((target.domain, target.value) for target in targets(q))

    def blocker(self, text: str, domain: OriginDomain, value: str) -> Blocker:
        """出どころ (域, 値) の阻害要因に帰属を付ける。帰属しないが今ラウンドの問いが指しているものには、
        なぜ「仕事」のままなのかを本文に添える。"""
        if (domain, value) in self.carried:
            return Blocker(text, waiting=True)
        return Blocker(text + NOTE_FRESH if (domain, value) in self.fresh else text)


def blockers(rec: Round, prev: Round | None = None, ledger: Ledger = _NO_LEDGER, prev_blocks: Set[UnitKey] = frozenset()) -> list[Blocker]:
    """今ラウンドの阻害要因を Blocker の並びで返す。**帰属（waiting）は真偽の 2 値だけ**——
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
    （既受容の再審）を添える。ledger は defer 台帳、prev_blocks は「過去に [block] だったキー」の集合（全ラウンドの和）。"""
    asked = _Asked(rec, prev)
    found = [
        *_material_blockers(rec, asked), *_worktree_blockers(rec), *_empty_units_blockers(rec),
        *_unit_blockers(rec, prev, ledger, prev_blocks, asked), *_review_blockers(rec, asked),
    ]
    return found or _skipped_pr_blockers(rec)


def _material_blockers(rec: Round, asked: _Asked) -> list[Blocker]:
    """止めている素材（未実施・人の起動待ち）"""
    out = []
    for name in MATERIALS:
        m = rec["materials"][name]
        if STATUS[m["status"]].blocks:
            label = "人の起動待ち" if m["status"] == "awaiting_human" else "未実施"
            out.append(asked.blocker(f"素材 '{name}' が{label}: {m['reason']}", "material", name))
    return out


def _worktree_blockers(rec: Round) -> list[Blocker]:
    """P1 の前後の作業ツリーの突合を取らなかった。どの問いの出どころにもならない（帰属しない＝仕事）"""
    wc = rec["worktree_check"]
    if not WORKTREE_CHECK[wc["status"]].blocks:
        return []
    return [Blocker(f"P1 の前後の作業ツリーの突合が未実施: {wc['reason']}"
                    f"（P1 をやり直し、前後で {WORKTREE_COMMANDS} を取って突き合わせろ）")]


def _empty_units_blockers(rec: Round) -> list[Blocker]:
    """素材に found が在るのに units が空"""
    # 「見つけた」と書いた素材が 1 つでも在るのに units が空なら、judge が根本ユニットに
    # 落としていないか、落とした結果が記録に載っていない。中身は解釈しないが、
    # 「正直に見つけたと書いたのに 1 件も挙げていない」という形だけは数えられる。
    # **[nit] を 1 件置けば形は満たせる。中身は機械が保証しない**——記録を弱く書けば黙るのは
    # 「開いたユニットを記録から落とす」のと同じ族で、どちらも key と label が履歴と最終報告に
    # 残るので人が見る。**「開いた unit が 0」に変えるな**——[nit] だけ・defer だけで終わる周は
    # 正当な収束の形（defer は定義上この PR で直さない）なので、素材を found と正直に書いた
    # 周に限って exit 0 が原理的に出なくなり、記録を偽る以外の収束経路が消える。
    got = [n for n in MATERIALS if rec["materials"][n]["status"] == "found"]
    if rec["units"] or not got:
        return []
    return [Blocker(f"素材が found なのに units が空: {', '.join(got)}"
                    "（見つけたものを根本ユニットに落としたか確かめろ）")]


def _unit_blockers(rec: Round, prev: Round | None, ledger: Ledger, prev_blocks: Set[UnitKey], asked: _Asked) -> list[Blocker]:
    """開いたユニット（[block] と do-now）。前の周が在れば、新規・残存・既受容の再審の注記を添える"""
    out = []
    for u in rec["units"]:
        if is_open(u):
            head = "[block] 未解消" if u["label"] == "block" else "[suggest] do-now 未対応"
            note = _unit_note(u, ledger, prev_blocks) if prev is not None else ""
            out.append(asked.blocker(f"{head}{note}: {u['key']}", "unit", u["key"]))
    return out


def _unit_note(u: Unit, ledger: Ledger, prev_blocks: Set[UnitKey]) -> str:
    """開いたユニット 1 件の、過去ラウンド比の注記"""
    if u["key"] in ledger:
        return f"（既受容 defer の再審。新証拠: {u['reopen_evidence']}）"
    if u["label"] != "block":
        return ""
    if u["key"] in prev_blocks:
        # 「stuck の疑い」とは書かない——手順書の stuck は 2 ラウンド連続で、
        # 全ラウンドの和で見るこの印はそれより広く発火する（一度消えて別原因で
        # 戻った場合にも付き、履歴側の「消えて N 回戻った」と矛盾する）。
        return "（残存——過去のラウンドにも在った）"
    return "（新規）"


def _review_blockers(rec: Round, asked: _Asked) -> list[Blocker]:
    """止めている R の判定（人に諮る値は見出しを分け、帰属を付ける）"""
    out = []
    for name in REVIEWS:
        r = rec["reviews"][name]
        if not REVIEW_STATUS[r["status"]].blocks:
            continue
        if r["status"] in REVIEW_TO_HUMAN:
            out.append(asked.blocker(
                f"{name} が {r['status']}（収束を宣言せずユーザーに諮れ）: {r['reason']}", "review", name))
        else:
            out.append(Blocker(f"{name} が {r['status']}: {r['reason']}"))
    return out


def _skipped_pr_blockers(rec: Round) -> list[Blocker]:
    """ほかに阻害要因が無いのに R3 / R4 が not_applicable（P-R を飛ばした）"""
    # R3 / R4 の not_applicable は「P-R に到達していない」の意味なので、到達を妨げる
    # 阻害要因が他に無いなら、P-R を飛ばしたことになる。
    return [Blocker(f"{name} が not_applicable だが、P-R への到達を妨げる阻害要因が記録に無い"
                    f"（[block] 0・素材の未実施 0 なら P-R を実行しろ）: {rec['reviews'][name]['reason']}")
            for name in REVIEWS if rec["reviews"][name]["status"] == "not_applicable"]


def round_accounting(prev: Round | None) -> list[str]:
    """前ラウンドの記録の有無と阻害要因から、連続 2 ラウンドの会計の行を返す（今ラウンドの阻害には混ぜない）"""
    # 連続 2 ラウンドの会計。今ラウンドが阻害なしでも、前ラウンドに阻害があれば 1 ラウンド目。
    # **これを writer に数えさせない**——採点を自己申告にしないのと同じ理由。
    # これは今ラウンドの阻害ではなく帰属の概念を持たないので、blockers の戻り値に混ぜず
    # ここで別に持つ（混ぜると呼び出し側が 3 値目を書かされ、表示は真偽・判定は 3 値という
    # 2 通りの読み方が同じフィールドに同居する）。回せば消えるので「仕事」にも数えない。
    if prev is None:
        return ["前ラウンドの記録が無い（連続 2 ラウンドの 1 ラウンド目。収束は次ラウンド以降）"]
    prev_found = blockers(prev)
    if not prev_found:
        return []
    return [f"前ラウンドに阻害要因が {len(prev_found)} 件あった"
            "（連続 2 ラウンドの 1 ラウンド目。今ラウンドが阻害なしでも収束は次ラウンド）"]


def past_block_keys(rounds: Sequence[Round]) -> set[UnitKey]:
    """今の周より前のどれかの周で [block] だったキー（全周の和）"""
    return {
        u["key"] for r in rounds[:-1] for u in r["units"] if u["label"] == "block"
    }
