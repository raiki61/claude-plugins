#!/usr/bin/env python3
"""review-record.py の出力: 判断の材料（推移・持ち越し・問いの台帳）と阻害要因を並べ、人に聞く時かを言う。

review の部品のうち、印字するのはこのモジュールだけ（入口は結びの文・使い方・--json の JSON を出す）。阻害要因の数え方は review_blockers.py、周をまたぐ推移の行は review_history.py が持つ。
記録の不正（2）に倒すのは review_checks.py（1 周の形）と review_across.py（周をまたぐ突合）。値の表と述語は review_rules.py が正本で、ここは読むだけ。
"""
import typing
from collections.abc import Sequence, Set

from cli_base import print_list
from record_common import BLOCKERS_SHOWN
from record_types import Prose, Question, RecordDir, Round, StopKey, UnitKey
from review_blockers import Blocker
from review_history import carry_summary, history, scalar_changes
from review_rules import ASKING, QUESTION_STATUS_LABEL, RUNAWAY_ROUNDS, Ledger

# 「聞く時」の分岐を外のツールが読めるように定数で持つ。**文言を直すときはここを直す**
# ——本文に生リテラルで書くと、読む側が部分一致で写しを持ち、文言を変えた周に分岐が黙って倒れる。
# 止める訳の人向けの文（キーは record_types.StopKey）。**読む側は --json の stop（キー）を読み、
# 文を読まない**——文言はここで自由に直してよい。
STOP_PREMISE = "前提不成立が確定（escalate）"
STOP_WORK_EXHAUSTED = "答え無しに進める仕事は無い"
STOP_ROUND_LIMIT = "暴走ガード（総ラウンドの上限）に達した"


def bullet(s: str) -> str:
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
    return "  - " + "\n    ".join(s.splitlines() or [""])


class Blocked(typing.NamedTuple):
    """収束を妨げるものが在る。`stop` は、ここで止めて人に聞く訳（None なら、止めずに直し続ける）"""
    stop: StopKey | None


def print_blockers(found: Sequence[Blocker], accounting: Sequence[str], rec: Round, where: RecordDir) -> Blocked | None:
    """収束を妨げるものを並べ、人に聞く時かを言う。妨げるものが無ければ None を返す——入口が終了コードと --json の stop に出す。

    止める訳が重なったら、前提不成立の確定・暴走ガード・答え無しに進める仕事が尽きた、の順に 1 つを選ぶ（前提不成立は残る仕事が
    全部その答えに従属するので先に聞く。暴走ガードの周は帰属しない仕事が残っていても止めるので、「先に直せ」を出さない）。

    並べるのは BLOCKERS_SHOWN 件まで（docs/standards/agent-output.md の決まり 1・2）。件数の見出しと、下の
    「聞く時」の数えは全件で行う——絞るのは会話に出す量だけで、判定は変えない"""
    if not (found or accounting):
        return None
    print(f"収束を妨げるもの {len(found) + len(accounting)} 件:")
    _print_found(found, where)
    for msg in accounting:
        print(bullet(msg))
    stop = _stop_reason(found, rec)
    line = _keep_going(found) if stop is None else stop.line
    # 上限を越えた知らせは、止める訳を 1 つ選ぶ if の外で出す——前提不成立が先に選ばれた周でも落とさない
    for told in (line, over_limit(rec)):
        if told:
            print(told)
    return Blocked(None if stop is None else stop.key)


def _print_found(found: Sequence[Blocker], where: RecordDir) -> None:
    """今の周の阻害要因を BLOCKERS_SHOWN 件まで並べ、切った件数を言う（print_blockers の一部）"""
    # 切るときは帰属しない物（今直せる仕事）から選ぶ——「帰属しない N 件を先に直せ」と言う件が、帰属する物に
    # 押し出されて見えなくならないように。並びは元のまま（切らない量なら出力は前と同じ）
    keep = set(sorted(range(len(found)), key=lambda i: found[i].waiting)[:BLOCKERS_SHOWN])
    for i, b in enumerate(found):
        if i in keep:
            print(bullet(b.text + ("（保留の問いに帰属——答えを待っている）" if b.waiting else "")))
    cut = [b.waiting for i, b in enumerate(found) if i not in keep]
    if cut:
        print(bullet(f"ほか {len(cut)} 件（うち保留の問いに帰属 {sum(cut)} 件。全部は {where} の最新の周の記録に在る。"
                     "出した分を直して打ち直すと次が出る）"))


class _Stop(typing.NamedTuple):
    """止めて人に聞く訳"""
    key: StopKey
    line: str   # 人向けの 1 行


def _stop_reason(found: Sequence[Blocker], rec: Round) -> _Stop | None:
    """止めて人に聞く訳を選ぶ。止めないなら None（print_blockers の一部）"""
    # 人に聞く時。**writer が数えるな**——聞くのが早すぎると、次の周の目が解けた問いで
    # 人を止める。遅すぎることは無い（帰属しない阻害が 0 になった瞬間に出る）。
    if any(q["kind"] == "premise" and q["status"] == "escalate" for q in rec["questions"]):
        # 「再審で」と書くな——この短絡は持ち越しを条件にしないので、問いが立った
        # その周にも発火する（手順書がそう設計している。premise だけの例外）。同じ出力に
        # 「今ラウンドに立った問い——再審は次の周」と並ぶと、読み手には矛盾にしか見えない。
        return _Stop("premise_escalate", f"{STOP_PREMISE}——残る仕事は全てその答えに従属する。ここで止めて聞け（最終報告の冒頭）。")
    if rec["round"] >= RUNAWAY_ROUNDS:
        return _Stop("round_limit", f"{STOP_ROUND_LIMIT}（round {rec['round']}・上限 {RUNAWAY_ROUNDS}）——収束せずとして止め、"
                                    "台帳の held / escalate をまとめて聞け（最終報告の冒頭）。")
    if found and all(b.waiting for b in found):
        return _Stop("work_exhausted", f"残る阻害要因は保留の問いに帰属するものだけ（{len(found)} 件）——"
                                       f"{STOP_WORK_EXHAUSTED}。ここで止めて聞け（最終報告の冒頭）。")
    return None


def _keep_going(found: Sequence[Blocker]) -> str:
    """止めない周に、答えを待つ阻害要因をまだ聞くなと言う 1 行。待つ物が無ければ空（print_blockers の一部）"""
    waiting = sum(b.waiting for b in found)
    if not waiting:
        return ""
    return f"保留の問いに帰属する阻害要因 {waiting} 件は聞くのを待て——帰属しない {len(found) - waiting} 件を先に直せ（聞くのはまだ）。"


def over_limit(rec: Round) -> str:
    """上限を越えた周（round が RUNAWAY_ROUNDS より大きい）なら、その知らせの文。越えていなければ空"""
    over = rec["round"] - RUNAWAY_ROUNDS
    if over <= 0:
        return ""
    return (f"上限を {over} 周越えている——人が続けると決めた周でないなら、round {RUNAWAY_ROUNDS} で止めていない"
            "手順の逸脱（最終報告に書け）。")


def print_context(rounds: Sequence[Round], where: RecordDir) -> None:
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
            print(bullet(f"[{tag}] {q['kind']}: {q['key']} — {_why(q)}"))

    # `if rounds:` は書かない——`load_dir` が空なら fail するので恒真だった。
    print_list(f"履歴（round 1〜{rec['round']}。P2 の judge に渡せ。機械は解釈しない）:", history(rounds, where), bullet)


def _why(q: Question) -> Prose:
    """問いの行に添える文: まだ聞く気が在る問いは立てた訳、決着した問いは何をどう決めたか（print_context の一部）"""
    match q["status"]:
        case "held" | "escalate":
            return q["reason"]
        case "decided" | "resolved":
            return q["resolution"]
        case never:
            typing.assert_never(never)


def print_gone_keys(rec: Round, prev: Round | None, ledger: Ledger, prev_blocks: Set[UnitKey]) -> None:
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


def print_open_questions(rec: Round) -> None:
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
