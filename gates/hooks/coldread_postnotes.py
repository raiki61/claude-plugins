"""coldread-gate.py の部品: 投稿のゲートが書き手に返す文。止めた理由の見出しと直し方・持ち主へ渡す案内・保証範囲の断り・
続けて止まった知らせ。読み手に渡す画面の組(_View)もここに置く。"""
from __future__ import annotations

import typing

from coldread_common import _lost
from coldread_screen import Noun
from coldread_verdict import CARRY_ONLY_ROUND, NEW_SCREEN_ITEMS, SCREEN_ITEMS
from coldread_doc_state import _write_findings, DOC_FINDINGS
from hook_input import ShortSid


def spill(session: ShortSid, title: str, full: str, dropped: int) -> str:
    """clip_sections で落とした分の在り処の 1 行。全文 full を findings のファイルに書き、その場所を指す。書けなければ、
    書けなかった訳を言う。落とした物が無ければ空文字。"""
    if not dropped:
        return ""
    try:
        return "ほか %d 件は省いた。全文は %s 。" % (dropped, _write_findings(session, title + "\n\n" + full))
    except Exception as exc:   # OSError に狭めない。ここで落ちると止める投稿がフックの例外で通る
        _lost("省いた指摘の全文を書けない(%s)" % DOC_FINDINGS, exc)
        return "ほか %d 件は省いた(全文をファイルに書けなかった: %s)。" % (dropped, type(exc).__name__)


# 止めたときに書き手が取れる手。逃げ道を案内しない——自分で検査を外せる口は、往復を避けて未検査のまま出す口になった
OWNER_NOTE = (
    "直せない・検査できないと判断したら、書き直しを重ねず、本文の場所と止めた理由を持ち主に渡して止まる"
    "(出すかどうかは持ち主が決め、出すなら持ち主が Claude Code の ! か自分の端末で打つ)。"
)
# 通過・差し戻しのどちらでも保証範囲を言う。無言で通すと、摩擦を越えた事実が
# 「審査に合格した」と読まれ、権限・名義の検査の代わりにされる(実例あり)。
SCOPE_NOTE = (
    "この検査が見るのは通じやすさのみ——出してよい投稿か・名義・宛先は検査していない"
    "(宛先の許可制は同梱の destgate)。"
)

# 往復の上限は置かず、持ち主に通させもしない(持ち主 2026-10-17「上限はいらないわ」「人からパスを売ってもらう運用はやめて」)。
# ゲートが自分で収まる: 2 回目の読み手は前の回の指摘と直しを見て、解けていない物と直しが持ち込んだ物だけで止め(FOLLOWUP_OPEN)、
# CARRY_ONLY_ROUND 回目からは前の回から残った物だけで止める(FOLLOWUP_CARRY・carried_only)。止める物は回を追って減る。
# 持ち主の決め「ある程度出たと判断したら進む形にしよう」(2026-10-17)。前は持ち主が「coldread-pass <番号>」を打って通す口を
# 置いたが、持ち主が会話で「通していい」と言っても機械が受け取れず、書き手が止まった(works-factory の PR #677、5 回)。
# 同じ投稿がこの回数続けて止まったら、収まらない合図として stuck.log に残す(ゲートの側を直す材料)。3 にしたのは、denies.log
# (2026-09〜10 の 4 profile)の連続の分布から: 1 回止まった後の次で通ったのは 301 本中 178 本、2 回止まった後の次で
# 通ったのは 94 本中 49 本、3 回止まった後の次で通ったのは 33 本中 2 本だった(前の回を知らない読み手のときの数)。
STUCK_MARK = 3
# 同じ投稿が続けて止まり、次の回が CARRY_ONLY_ROUND 回目以降になるときに deny 理由の先頭に添える知らせ。
# 埋めるのは 続けて止まった数・本文の字数の書き直し(無ければ空)・CARRY_ONLY_ROUND。tests/py/test_coldread_rounds.py の
# 「続けて止まった知らせは、この先は前の回から残った物だけで止まると言う」が】より後ろを引いて照合する
STREAK_CARRY_NOTE = ("【同じ投稿が %d 回続けて止まった%s】%d 回目の検査からは、前の回から残った詰まり・なぞりだけが投稿を止め、"
                     "止める数は直すたびに減る(新しく気づいた物は止めずに疑問として返る)。挙がった所だけを直して打ち直す。")


Mode = typing.Literal["screen", "new", "cold"]   # 読み方(スレッドの画面・新しい PR や issue の画面・文脈ゼロ)


class _View(typing.NamedTuple):
    """読み手に渡す画面。"""
    screen: str | None   # 画面の字
    screen_note: str     # 書き手への添え書き
    noun: Noun | None    # 新しく作る物の名(PR・issue)
    mode: Mode


def _findings_head(view: _View, round_no: int, again: bool) -> str:
    """止めた理由の見出し: 誰が読んだか(読み方)と、何回目の検査で何を見て止めたか。"""
    role: dict[Mode, str] = {"screen": "この返信を受け取る相手として、スレッドの画面と本文を読んだ別プロセスの読み手",
            "new": "この %s を初めて開く人として、GitHub が本文の周りに出すものと本文を読んだ別プロセスの読み手" % view.noun,
            "cold": "文脈ゼロの別プロセスの読み手"}
    return (
        "外部投稿ゲート: coldreader(%s)がこの本文で詰まった(%s)。詰まりを直してから同じ形で再実行すること"
        "(再実行時は新しい coldreader が、この回の指摘と直した差分を渡されて読み、回を追って止める物を絞る):"
        % (role[view.mode], "%d 回目の検査。前の回から残った詰まり・なぞりだけで止めた(止める数は直すたびに減る)" % round_no
                 if round_no >= CARRY_ONLY_ROUND else
                 "%d 回目の検査。前の回の指摘が解けたかと、直しが持ち込んだ物だけを見て、読み手が解けないと言い切った物で止めた"
                 % round_no if again
                 else "1 回目の検査。本文の全体を読んだ")
    )


def _howto(view: _View, again: bool) -> str:
    """止めた理由に添える直し方。読み方で変える。画面モードで「同型を掃討」と言うと、画面に有るものの説明を
    本文全体に足す向きに働く(PR 1583 で実測: 宛先本人に本人の名前の説明が付いた)。"""
    if view.mode == "screen":
        howto = (
            "直し方: 足すより削る。読み手は " + SCREEN_ITEMS + " を画面で見ているので、それらを本文で"
            "説明しない(説明は「冗長」として返る)。詰まりは画面と本文を合わせても解けないものだけなので、"
            "その語の初出 1 か所に中身を添える。相手の語は指してよいが、相手の語で書かない(相手の言い回しを"
            "地の文に写した箇所は、画面に同じ語が有っても「なぞり」として止まる。直し方は自分の言葉に置き換える)。")
    else:
        howto = (("" if again else "直し方: 指摘の類型を言語化してから、同型を本文全体で掃討する(指摘された 1 箇所だけ直さない)。")
                 + ("読み手は " + (NEW_SCREEN_ITEMS[view.noun] if view.noun else "") + " を画面で見ているので、それらを本文で説明し直さなくてよい。"
                    if view.mode == "new" else ""))
    # 2 回目からは、次の回の読み手が見る所(前の指摘と直した所)に直しを絞らせる。掃討で直していない所まで書き換えると、
    # 書き換えた所がみな次の回に読まれる
    if again:
        howto = ("直し方: 挙がった所だけを直す(次の回の読み手は、この回の指摘が解けたかと、直した所だけを見る。"
                 "直していない所で新しく気づいた物では止めない)。") + howto
    return howto
