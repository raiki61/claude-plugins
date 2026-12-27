"""/catchup の判定。CI と承認とレビューの状態（formal_state・reason_table）・誰のターンか（turn_reasons）・最後に私へ
向けられた依頼（find_ask）・未解決のスレッド（unresolved_threads）。取得も出力もしない。出来事の並び（collect_events）と
私の最後の発言（find_anchor）、行の整形の補助は catchup_events に在り、ここはそれを読む。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Collection, Iterable, Sequence
from typing import Literal, Optional, Union

from stance import stance
from ghtext import DONE_NOT_RED, is_bot, mentioned
import ghnode
import turn
import people
import catchup_events
from catchup_events import Moment
from catchup_node import Node, PullRequest

# CheckRun.conclusion / StatusContext.state のうち、赤ではないもの。未知の値は赤に倒す
# （CI の結論は増える。知らない値を緑に倒すと、増えた瞬間に検査が黙って甘くなる）
GREEN = DONE_NOT_RED

# API の値をそのまま出さず、中身を先に書いて括弧で原語を添える。戻ってきた人が読む報告で
# REVIEW_REQUIRED と書かれても、承認がないのか承認が要らないのかは読み取れない。原語を残すのは
# grep で追えるようにするためで、消すと GitHub の画面や他のツールの出力と突き合わせられなくなる
APPROVAL = {
    "REVIEW_REQUIRED": "まだ承認されていない（REVIEW_REQUIRED）",
    "CHANGES_REQUESTED": "要修正が付いている（CHANGES_REQUESTED）",
    "APPROVED": "承認済み（APPROVED）",
    # null は「まだ誰もレビューしていない」だけでなく、承認の規則がない base でも返る（そこでは承認しても null のまま）
    None: "承認・要修正の判定なし（reviewDecision なし——まだ誰もレビューしていないか、承認の規則がない base。"
          "後者では承認しても付かない）",
}

MERGEABLE = {
    "MERGEABLE": "コンフリクトなし（MERGEABLE）",
    "CONFLICTING": "コンフリクトあり。解消しないと入らない（CONFLICTING）",
    "UNKNOWN": "GitHub が判定中（UNKNOWN）",
}


# QUERY の requestEvents の窓。formal_state はこの中しか見ない
REQUEST_WINDOW = 100


@dataclasses.dataclass(frozen=True)
class Ask:
    """最後に私へ向けられた依頼。"""

    said: Moment
    unaddressed: bool = False          # 名指しのない、自分の件への発言か
    followup: Optional[Moment] = None  # 本文の依頼の後に押されたレビュー依頼のボタン


@dataclasses.dataclass(frozen=True)
class OpenThread:
    """未解決で、私でない人が入っているスレッド。"""

    thread: ghnode.Thread
    last: ghnode.Comment            # 相手（私でない人）の最後の発言
    my_turn: bool                   # 私が返すターンか
    side_last: Optional[str]        # 人の最後の発言が私の側（私以外の持ち主）なら、その人。端末の「相手のターン」の言い方を分ける
    owes: list[str]                 # 返すターンの、私でない人
    # 私の最後の発言。私が返すターンで相手がその後に返していれば、「私の発言以降にその file がどう変わったか」を出す
    # 基準になる（直したと言われた件で要るのは関数の今の姿でなく差分）
    mine: Optional[ghnode.Comment]


Outcome = Literal["red", "running", "green"]
# もう渡したかの分け方。turn.request_kind の種別と、渡し終えた作者の assigned
FormalKind = Union[turn.RequestKind, Literal["assigned"]]


# ---- 状態 --------------------------------------------------------------------


def check_state(node: Node) -> tuple[list[ghnode.Check], int, int]:
    """head commit のチェックを (赤, 実行中の数, 緑の数) に畳む。issue にはチェックがない。"""
    if not (isinstance(node, PullRequest) and node.checks):
        return [], 0, 0
    checks = [(_check_outcome(c), c) for c in node.checks.nodes]
    outcomes = [outcome for outcome, _ in checks]
    return [c for outcome, c in checks if outcome == "red"], outcomes.count("running"), outcomes.count("green")


def _check_outcome(c: ghnode.Check) -> Outcome:
    """チェック 1 件が red・running・green のどれか。"""
    if c.is_run:
        if c.status != "COMPLETED":
            return "running"
        return "green" if c.result in GREEN else "red"
    if c.result in ("PENDING", "EXPECTED"):
        return "running"
    return "green" if c.result == "SUCCESS" else "red"


def role_of(node: Node, me: str, ev: Iterable[Moment]) -> str:
    """この件での私の立場。判定は lib/stance.py（/what-am-i-doing と共用）で、ここは型から
    素の値を取り出すだけ。"""
    pr = node if isinstance(node, PullRequest) else None
    reviewers = [*(r.author for r in pr.reviews.nodes), *(c.author for th in pr.threads.nodes for c in th.comments.nodes)] if pr else []
    return stance(me, people.login(node.author), pr is not None, [reviewer_name(r) for r in requested_reviewers(pr)] if pr else [],
                  me in map(people.login, reviewers), people.logins(node),
                  any(e.who == me and e.cat == catchup_events.SPOKEN for e in ev))


def my_turn(node: Node, me: str, red: Collection[ghnode.Check]) -> list[str]:
    """「なぜ今それが自分の番なのか」を機械で列挙する。空なら自分の番ではない。

    理由を出すのは、ターンだけ告げられても戻れないため——戻ったときに要るのは、自分が何を
    期待されているかの中身の方である。持ち主（作者か、作者から渡された担当）の分は reason_table が決める。"""
    reasons = []
    if isinstance(node, PullRequest):
        if any(reviewer_name(r) == me for r in requested_reviewers(node)):
            reasons.append("レビュー依頼が自分に来ている")
        if any(r.state == "PENDING" and people.login(r.author) == me for r in node.reviews.nodes):
            reasons.append("書きかけのレビューが未送信（相手には届いていない）")

        waiting = len(threads_awaiting(node, me))
        if waiting:
            reasons.append(f"未解決スレッド {waiting} 件で相手が返している（自分が返すターン）")
    return reasons + reason_table(node, red).get(me, [])


ASSIGNED = "自分が担当（assignee）"


def reason_table(node: Node, red: Collection[ghnode.Check]) -> dict[Optional[str], list[str]]:
    """形式上の理由の表 {login: [理由]}。見る人に依らない——my_turn は自分の分を、waiting_on は待ち先を読む。

    持ち主は /whose-turn と同じ turn.owners: 作者が自分を入れずに人を assignee に付けた PR は、下書き・CI 赤・衝突・
    指摘対応・マージ・依頼先を決めるターンが担当に回る。"""
    author = people.login(node.author)
    table: dict[Optional[str], list[str]] = {}
    if not isinstance(node, PullRequest):
        # issue を持つのは返答できる担当（waiting_on・turn_reasons の own と同じ）。Bot だけに振った issue は起票者が持ち、
        # Bot には理由を立てない
        for a in people.assigned_people(node):
            table.setdefault(a, []).append(ASSIGNED)
        return table
    holders = turn.owners(node)
    owned = _owned_reasons(node, red, "作者" if author in holders else "担当")
    for o in holders:
        table.setdefault(o, []).extend(owned)
    _add_formal_reasons(node, table)
    # 作者が assignee にもなっているのは普通の運用で、それだけではターンの理由にならない。持ち主でない assignee は、
    # 担当がターンの根拠
    for a in people.logins(node):
        if a != author and a not in holders:
            table.setdefault(a, []).append(ASSIGNED)
    return table


def _owned_reasons(node: PullRequest, red: Collection[ghnode.Check], holder: str) -> list[str]:
    """PR の持ち主（作者か担当）が自分で動くしかない理由。holder は理由の文に入れる呼び名。"""
    owned = []
    if node.draft:
        owned.append("下書きのまま（渡すのは自分）")
    if red:
        owned.append(f"CI 赤は{holder}（自分）しか外せない")
    if node.mergeable == "CONFLICTING":
        owned.append(f"コンフリクトの解消は{holder}（自分）")
    # 変更要求を出した人全員に依頼し直していれば、ターンはレビュアー（#1843）
    if turn.owes_change_requests(node):
        owned.append("要修正が付いている（指摘対応は自分）")
    elif node.decision == "APPROVED" and not requested_reviewers(node):
        owned.append("承認済みで依頼も残っていない（マージは自分）")
    return owned


def _add_formal_reasons(node: PullRequest, table: dict[Optional[str], list[str]]) -> None:
    """今の依頼がない PR の、渡し方に関する理由を table に足す（分け方は formal_state）。"""
    kinds, asked = formal_state(node)
    for who, kind in kinds.items():
        if kind in ("unrequested", "review_requested"):
            # 誰にも渡していない PR は、渡すまで誰も動けない。ここを「待ち」に落とすと、
            # 自分が止めている件が相手のターンに見える
            table.setdefault(who, []).append("レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）")
        elif kind == "rerequest":
            table.setdefault(who, []).append(
                "作者以外の人のレビューが付き、依頼は残っていない（再依頼か指摘対応は自分）" if asked else
                "作者以外の人のレビューが付いた。人宛のレビュー依頼を出した記録はない（依頼先を決めるか指摘対応は自分）")


# Copilot などの Bot 宛の依頼は依頼に数えない（/whose-turn と同じ。事実は people.py）
is_person = people.requested_person


# レビューの依頼先の名前。User は login、Team は org/slug（/whose-turn と同じ文字。事実は people.py）
reviewer_name = people.reviewer


def requested_reviewers(node: PullRequest) -> list[Optional[ghnode.Actor]]:
    return [r for r in node.requests.nodes if is_person(r)]


def request_window_cut(node: PullRequest) -> bool:
    """依頼の出来事の窓（REQUEST_WINDOW 件）が埋まり、それより前が有りうるか。timelineItems の totalCount は
    itemTypes で絞る前の総数で比べられず、hasPreviousPage が絞った後の意味かは GitHub の文書にない。どちらの意味でも
    偽なら前はないので、件数と両方で見る。"""
    return len(node.review_requests) >= REQUEST_WINDOW and node.more_requests is not False


def formal_state(node: Node) -> tuple[dict[Optional[str], FormalKind], Optional[bool]]:
    """今の依頼がない PR を、人ごとに、もう渡したかで分けた {login: 分け方} と、人宛のレビュー依頼を出したか（asked）の組。
    対象外（issue・下書き・依頼が残る・要修正・承認済み）は ({}, None)。分け方のキーは、持ち主（turn.owners）に立つ
    依頼先を決めるターンの種別（turn.request_kind。/whose-turn と同じ判定で、rerequest・review_requested・
    unrequested）と、渡し終えた作者の assigned（依頼先を決めるのは担当で、作者のターンはない）。
    今の依頼の一覧だけで見ないのは、レビューを送った人を GitHub が依頼から外すため（#1901）。レビューは人ごとの
    最新（latestReviews）から、依頼は依頼の出来事だけの窓（requestEvents）から読み、他の出来事と窓を取り合わない。"""
    if not (isinstance(node, PullRequest)
            and not node.draft and not requested_reviewers(node)
            and node.decision not in ("CHANGES_REQUESTED", "APPROVED")):
        return {}, None
    # 窓になくても前が有りうるなら None。分け方は依頼していない側に倒し、見ていないものに読み違いを添える
    asked = any(is_person(e.target) for e in node.review_requests) \
        or (None if request_window_cut(node) else False)
    author = people.login(node.author)
    holders = turn.owners(node)
    kind = turn.request_kind(node, node.latest_reviewers, asked)
    if author not in holders:
        return {author: "assigned", **{o: kind for o in holders}}, asked
    # 作者が持ち主のまま人へ渡した、まだ誰も依頼もレビューもしていない PR（assignee の種別が取れない GitHub）
    if kind == "unrequested" and turn.author_holds_handed(node):
        return {author: "assigned"}, asked
    return {author: kind}, asked


def shows_candidates(node: Node, me: str) -> bool:
    """依頼先の候補を出すか。依頼先を決める（決め直す）のが私の PR——誰にも渡していない・依頼がレビューなしで外れた・
    人宛の依頼の記録がないままレビューだけ付いた。my_turn の理由と、端末と HTML の候補が同じ述語を見る。"""
    kinds, asked = formal_state(node)
    kind = kinds.get(me)
    return kind in ("unrequested", "review_requested") or (kind == "rerequest" and not asked)


def request_cap_line(node: PullRequest, me: str) -> Optional[str]:
    """依頼の出来事の窓が切れた PR の「見ていないもの」の 1 項（切れていなければ None）。私の分け方が、前に人へ
    依頼していれば変わるときだけ、その読み違いを添える（unrequested は、前に依頼していても review_requested と同じ
    出力なので添えない）。"""
    if not request_window_cut(node):
        return None
    kinds, asked = formal_state(node)
    kind = kinds.get(me)
    note = ""
    if asked is None and kind == "rerequest":
        note = "。前に人へ依頼していれば再依頼のターンで、出している依頼先の候補は要らない"
    elif asked is None and kind == "assigned" and turn.author_holds_handed(node):
        note = "。前に人へ依頼していれば、担当に渡したと分けたのは誤りで、依頼先を決めるのは自分（依頼先の候補も出していない）"
    return (f"レビュー依頼の出来事の古い方（新しい {REQUEST_WINDOW} 件で窓が埋まり、それより前が有りうる。件数は"
            "読めない。Bot 宛の依頼もこの数に入る）。自分宛の依頼がそこにだけあれば見落とす" + note)


def owner_cap_lines(node: PullRequest) -> list[str]:
    """持ち主と指摘対応の判定が見ていないものの項。assignee の種別が取れない GitHub と、人ごとの意見が切れた要修正"""
    out = []
    author = people.login(node.author)
    if node.kinds_unknown and any(a != author for a in people.logins(node)):
        out.append("assignee が人か Bot か（この GitHub は assignedActors を返さない。CI 赤・コンフリクト・要修正・マージ・下書きの"
                   "ターンを担当へ移さず作者が持つ形で出した。Bot の assignee も人として数え、作者が assignee に入っていない"
                   "未依頼の PR は担当待ちと出した）")
    opinions = node.opinions
    if node.decision == "CHANGES_REQUESTED" and opinions.missing:
        out.append(f"人ごとの意見の残り {opinions.missing} 件（{opinions.total} 件中、"
                   f"{len(opinions.nodes)} 件だけ取った）。変更要求の全員に依頼し直したかを見ずに、指摘対応を持ち主の"
                   "ターンとして出している")
    return out


def judge_cap_lines(node: Node, me: str) -> list[str]:
    """判定が見ていないものの項（依頼の出来事の窓と、持ち主・指摘対応の判定）。端末と HTML が同じ並びで使う。"""
    if not isinstance(node, PullRequest):
        return []
    first = request_cap_line(node, me)
    return ([first] if first else []) + owner_cap_lines(node)


def waiting_on(node: Node, me: str) -> str:
    """自分の番でないときに待っている相手。PR は依頼先、なければ形式上の理由を持つ人（持ち主を先に、次に返答できる
    作者）、それもなければ担当がターンの根拠の人。issue は担当、いなければ起票者。担当の印だけで選ばない——作者が持ち主のまま担当を付けた PR（assignee の種別が
    取れない GitHub）で依頼先を決めるターンが作者にあるとき、作者本人には自分の番と出しながら第三者には担当待ちと出す"""
    author = people.login(node.author)
    # 退会済みの作者は None で比べ、名前を出す所でだけ「（不明）」にする
    shown = catchup_events.name_of(node.author)
    if isinstance(node, PullRequest):
        names = [r for r in map(reviewer_name, requested_reviewers(node)) if r]
        if names:
            return "レビュー待ち: " + ", ".join(names)
        who = _owing_people(node, author)
        if who == [author] or (not who and author != me):
            return f"作者 {shown} 待ち"
    else:
        # issue を持つのは、担当（返答できる assignee）がいれば担当で、いなければ起票者（turn_reasons の own と同じ。Bot だけが
        # assignee の issue は起票者が持つ）。私が担当なら自分の番なので、ここへは来ない
        who = [a for a in people.assigned_people(node) if a != me]
        if not who and author != me:
            return f"起票者 {shown} 待ち"
    return "担当 " + ", ".join(p or shown for p in who) + " 待ち" if who else "待っている相手は記録にない"


def _owing_people(node: PullRequest, author: Optional[str]) -> Sequence[Optional[str]]:
    """PR で、形式上の理由を持つ人（持ち主を先に、次に返答できる作者）。いなければ、担当がターンの根拠の人。"""
    table = reason_table(node, check_state(node)[0])
    owes = {p for p, rs in table.items() if any(r != ASSIGNED for r in rs)}
    return [o for o in turn.owners(node) if o in owes] \
        or ([author] if people.answerable(node.author) and author in owes else []) \
        or [a for a in people.assigned_people(node) if table.get(a)]


def approval(decision: Optional[str]) -> str:
    """reviewDecision の日本語。知らない値は生のまま出す（API の値を隠さない）。"""
    return APPROVAL.get(decision, str(decision))


def me_or(who: str, me: str) -> str:
    return "自分" if who == me else who


# ---- 私への依頼とターンの理由 --------------------------------------------------


def find_ask(ev: Iterable[Moment], node: Node, me: str, cutoff: Optional[dt.datetime], own: bool) -> Optional[Ask]:
    """最後に私へ向けられた依頼を 1 つ返す。cutoff より後だけを見る（None なら全期間）。

    自分の最後の発言だけでは戻れない——「相手が今その件で私に何を求めているか」が要る。
    メンション・レビュー依頼・私が返すターンの未解決スレッドを同じ土俵で見て、最も新しいものを取る。

    cutoff を None にできるのが要点。自分がまだ発言していない件では、依頼は「渡された時点」より
    前に来ていることがある（本文で頼まれた後にレビュー依頼ボタンが押される順序）。基準より後に
    限ると、その依頼が丸ごと消えて「依頼は来ていない」と出る（実測: レビュー依頼の 27 分前に
    本文で 3 点を名指しで委ねられていた PR で発生）。

    own（私が持っている自分の PR〔担当に渡していない〕/ 担当の issue・assignee のない自分の issue）では、名指しのない発言も最後の 1 件だけ拾う。自分の件への
    発言は宛先を書かないのが普通で（実測: 「main を取り込むと lint が赤になるので合わせて
    ほしい」が @ なしで来ていた）、名指しだけを待つと丸ごと落ちる。unaddressed=True を付けて
    返し、表示側で「名指しはない」と断る。拾うのは本文のある発言だけで、解決済みスレッドは
    見ない——本文なしの承認や、push で直して閉じたスレッドが「求められていること」に化ける。"""
    later = [e for e in ev if cutoff is None or e.t > cutoff]
    return _named_ask(later, me) or _thread_ask(node, me, cutoff) or (_unaddressed_ask(later, me) if own else None)


def _named_ask(later: Iterable[Moment], me: str) -> Optional[Ask]:
    """名指しの発言とレビュー依頼のうち、最後の 1 つ（find_ask の 1 つ目の出どころ）。"""
    hits = [e for e in later if (
        (e.cat == catchup_events.SPOKEN and mentioned(e.text, me) and not e.resolved)
        or (e.key == "review_request" and e.to == me))]
    if not hits:
        return None
    # 本文を持つ発言を、レビュー依頼ボタンより優先する。ボタンは中身がなく、押された順序も
    # 本文の依頼と前後する（本文で頼んでからボタンを押す運用が普通）。新しい方を機械的に
    # 取ると、実際の用件が書いてある方が消える
    spoken = [h for h in hits if h.cat == catchup_events.SPOKEN]
    chosen = spoken[-1] if spoken else hits[-1]
    buttons = [h for h in hits if h.cat != catchup_events.SPOKEN and h.t > chosen.t]
    return Ask(chosen, followup=buttons[-1] if buttons else None)


def _thread_ask(node: Node, me: str, cutoff: Optional[dt.datetime]) -> Optional[Ask]:
    """私が返すターンの未解決スレッドの、相手の返事（find_ask の 2 つ目の出どころ）。"""
    # 名指しがなくても、私が返すターンの未解決スレッドに相手が返していれば、それが依頼にあたる。新しい返事のものを取る。
    # 私が入っているスレッドは、そのスレッドの私の発言の後に相手が返している（my_turn）ので、cutoff（ほかの所の私の
    # 発言かもしれない）で落とさない。落とすと、まだ返していない返事が「求められていること」から消える。私がまだ
    # 入っていないスレッド（自分の件の新しい指摘）は、cutoff より後のものだけを取り、名指しがないと断る
    waiting = [th for th in threads_awaiting(node, me) if th.mine or cutoff is None or catchup_events.ts(th.last.at) > cutoff]
    if not waiting:
        return None
    # 私が入っているスレッドの返事を、私がまだ入っていない新しい指摘より先に取る（名指しのない方を取ると、私への
    # 返事が「求められていること」から消え、理由も「問いかは本文で確かめる」に弱まる）
    th = max(waiting, key=lambda th: (th.mine is not None, catchup_events.ts(th.last.at)))
    said = Moment(catchup_events.ts(th.last.at), catchup_events.name_of(th.last.author),
                  f"スレッド {catchup_events.thread_where(th.thread)}（未解決）", th.last.body, catchup_events.SPOKEN, "thread",
                  bot=is_bot(th.last.author))
    return Ask(said, unaddressed=th.mine is None)


def _unaddressed_ask(later: Iterable[Moment], me: str) -> Optional[Ask]:
    """自分の件への、名指しのない最後の発言（find_ask の 3 つ目の出どころ。own のときだけ見る）。"""
    # スレッドの発言は _thread_ask（threads_awaiting）が私のターンかを決め終えているので、ここでは見ない。担当に渡した自分の
    # PR は担当のターンで（unresolved_threads・/whose-turn と同じ）、own が偽で来る（turn_reasons）
    others = [e for e in later if e.cat == catchup_events.SPOKEN and e.key != "thread" and e.who != me
              and not e.bot and not e.resolved and e.text.strip()]
    return Ask(others[-1], unaddressed=True) if others else None


def turn_reasons(node: Node, me: str, ev: Sequence[Moment],
                 red: Collection[ghnode.Check]) -> tuple[list[str], Optional[Ask], Optional[Moment], bool]:
    """自分の番の理由と、それを決めた入力データ。戻り値は (理由の列, 私宛の依頼か None, 私の最後の発言か None,
    名指しのない発言も見たか〔自分の件を私が持っている〕)。
    端末の報告（render）と HTML の入力データ（page_item）が同じ式を通る。"""
    reasons = my_turn(node, me, red)
    spoke = catchup_events.last_spoken(ev, me)
    # 名指しのない発言も私への依頼に読むのは、自分の件を私が持っているときだけ。担当に渡した自分の PR は担当のターン
    # で、名指しのない発言を見ない。issue も、ほかの人だけが assignee のものは起票者でなく assignee が持つ（/whose-turn
    # も issue のターンを assignee と名指しで決める）。見ていないのに「私の件への発言もない」と言わないよう、戻り値の
    # 4 つ目もこれにする
    if isinstance(node, PullRequest):
        own = owns(node, me) and me in turn.owners(node)
    else:
        # Bot（Copilot など）だけが assignee の issue は、作者が持ったまま（turn.owners と同じ）
        assigned = people.assigned_people(node)
        own = me in assigned or (people.login(node.author) == me and not assigned)
    ask = find_ask(ev, node, me, spoke.t if spoke else None, own)
    # 名指しで頼まれて返していない状態は、依頼ボタンも未解決スレッドもないまま成立する。
    # 形式の信号が 1 つも立たないときの取りこぼしを、これで塞ぐ。他の理由があっても足す——
    # 別の事実で、片方だけ告げると依頼の存在が 1 行目から消える。名指しのない発言（unaddressed）は
    # 問いかどうか機械では決められないが、自分の件で相手が最後に発言していれば少なくとも読むのは私
    if ask:
        reasons.append("自分の件に相手の発言があり、その後に自分は発言していない（問いかは本文で確かめる）"
                       if ask.unaddressed else
                       "自分宛の依頼が来ていて、その後に自分は発言していない")
    return reasons, ask, spoke, own


def owns(node: Node, me: str) -> bool:
    """自分の件か（作者か assignee）。"""
    return people.login(node.author) == me or me in people.logins(node)


def unresolved_threads(node: Node, me: str) -> list[OpenThread]:
    """未解決で人が入っているスレッド。相手（私でない人）の最後の発言と、私が返すターンかを添える。
    私しか発言していないスレッドは出さない——それは指摘ではなく、私が出した側。私が返すターンかは /whose-turn と
    同じ turn.thread_turns で決める（人の PR で他の人同士が話しているスレッドは、私が返すターンではない）。"""
    if not isinstance(node, PullRequest):
        return []
    seat = _Seat(node, me)
    found = [seat.look(th) for th in node.threads.nodes if not th.resolved]
    # 私が返すターンを先に（並びはそのほかは GitHub の順のまま）。一覧は THREAD_CAP 件で切るので、他の人同士の
    # スレッドが前に 10 件並ぶと、1 行目が「私が返すターン」と言うスレッドが一覧から落ちた
    return sorted((th for th in found if th), key=lambda th: not th.my_turn)


class _Seat:
    """PR 1 件のスレッドを、私の席から読む。"""

    def __init__(self, node: PullRequest, me: str) -> None:
        self.me = me
        # 返すターンと再確認のターン。私が返すターンかと、私でない誰が返すターンかを、スレッドごとに引く
        self.turns = turn.thread_turns(node)
        self.own = owns(node, me)
        # 自分の件では、持ち主の側（作者と、作者から渡された担当）の返事も私の側の返事。担当の仲間が最後に返したスレッドは
        # 相手（レビュアー）のターンで、私が返すターンではない
        self.owner_side: set[Optional[str]] = turn.owner_side(node) if self.own else set()

    def look(self, th: ghnode.Thread) -> Optional[OpenThread]:
        """スレッド 1 本。私でない人が入っていなければ None。"""
        cs = [c for c in th.comments.nodes if not is_bot(c.author)]
        theirs = [c for c in cs if people.login(c.author) != self.me]
        if not theirs:
            return None
        mine = [c for c in cs if people.login(c.author) == self.me]
        last = people.login(cs[-1].author)
        my_turn = any(b.thread is th and b.who == self.me for b in self.turns)
        others_turn = last != self.me and not my_turn
        return OpenThread(
            thread=th, last=theirs[-1], my_turn=my_turn, mine=mine[-1] if mine else None,
            side_last=(last or catchup_events.UNKNOWN) if others_turn and last in self._our_side(cs) else None,
            # 私でない人が返すターン。人の最後の発言が私でなく、私が書いたか自分の件のスレッドだけに添える（私が最後なら「私が
            # 最後に発言している」、人の PR で私の入っていないスレッドは「私は入っていない」）
            owes=self._owing(th) if others_turn and (mine or self.own) else [])

    def _owing(self, th: ghnode.Thread) -> list[str]:
        """返すターンの、私でない人。返答できない名義（退会済みの作者は None）は返せないので挙げない"""
        return [b.who for b in self.turns if b.thread is th and b.waiting and b.who and b.who != self.me]

    def _our_side(self, cs: Sequence[ghnode.Comment]) -> Collection[Optional[str]]:
        """スレッド 1 本で、私の側に数える人（その人の返事は私の側の返事）。"""
        me, side = self.me, {self.me} | self.owner_side
        # 仲間の返事を私の側に数えるのは、スレッドに持ち主の側の外の人（レビュアー）が居るときだけ。私と担当だけの
        # スレッドで担当が返せば、それは私への返事で私が返すターン
        ours: set[Optional[str]] = side if any(people.login(c.author) not in side for c in cs) else {me}
        opener = people.login(cs[0].author)
        # 持ち主の側の私以外の人（渡した担当など）が立てて、側の外の人（返答できる人）が返していないスレッドは、側の残り
        # （私を含む）への問い。答える側は立てた人を除いた残り（turn.thread_turns と同じ）。私が側に居ないとき（持ち主でない
        # 共同の担当）は当たらない
        outsiders = {people.answerable(c.author) for c in cs} - self.owner_side - {None}
        if me in self.owner_side and opener in self.owner_side - {me} and not outsiders:
            ours = self.owner_side - {opener}
        return ours


def threads_awaiting(node: Node, me: str) -> list[OpenThread]:
    """未解決スレッドのうち、私が返すターンのもの。判定は unresolved_threads の my_turn そのもの（bot の発言は数えない。
    自分の件で私がまだ入っていない新しい指摘も数える——指摘の一覧で「私が返すターン」と出るものを 1 行目の理由から落とさない）。"""
    return [th for th in unresolved_threads(node, me) if th.my_turn]
