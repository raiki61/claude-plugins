"""/whose-turn の報告に添える事実。PR の行ごとに、本文と規模・レビュー依頼・判定と CI・担当・未解決のスレッド・
最後に話した人・古くなった参照を、読む人が今日動かせるかを決めるための短い文にする。

判定はしない（どの段に置くかは whose_turn_tiers）。gh は呼ばない。
"""

# shared-copy: attention/scripts/lib/whose_turn_facts.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_facts.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_facts.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_facts.py。

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Literal, Optional

import ghnode
import ghpage
import ghtext
import people
import turn
import whose_turn_posts
import whose_turn_signals
from whose_turn_open import OpenPr
from whose_turn_posts import Item, Post
from whose_turn_signals import Answered


def intro_line(body: str) -> str:
    """本文の最初の 1 文。見出し・空行・HTML コメント・コードブロックを飛ばし、句点か行末で
    切る。なければ空。"""
    text = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    text = text.split("<!--", 1)[0]  # 閉じていないコメントは以降を捨てる（テンプレートの残骸）
    fenced = False
    for line in text.splitlines():
        t = line.strip()
        # 後ろに ` を含む行（```npm test``` が落ちる）は行内のコードで、囲みではない（ghtext と同じ GFM の決まり）
        if re.match(r"`{3,}[^`]*$", t):
            fenced = not fenced
            continue
        # 見出し（# 概要）は題であって説明ではない。囲いの中はコードで、説明ではない
        if fenced or not t or t.startswith(("#", "<", "|")):
            continue
        t = re.sub(r"\*\*|`", "", t)
        # 句点・感嘆・疑問で切る。半角ピリオドは後ろが空白か行末のときだけ（v1.2 を切らない）で、
        # e.g. / i.e. / etc. / cf. / vs. の直後は切らない
        m = re.match(
            r"(.+?(?:[。．！？!?]|(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bcf)(?<!\bvs)\.(?=\s|$)))", t)
        return whose_turn_posts.cut(m.group(1) if m else t, 90)
    return ""


def pr_facts(pr: OpenPr, who: Optional[str] = None, targets: Optional[Mapping[int, Item]] = None, repo: Optional[ghnode.Repo] = None,
             intro: bool = False) -> list[str]:
    """判断材料。who を渡すと、その人から見た事実（作者は誰か・自分のレビュー・相手の沈黙）も足す。
    intro は自分の番の人の PR にだけ付ける「何の PR か」（作者の本文の 1 文）と規模——件名だけでは
    次の問いが「内容は？」になる（実測）。相手の番には付けない（読まない件で行が増える）。"""
    author = people.login(pr.author)
    facts: list[str] = []
    if pr.draft:
        facts.append("下書き")
    facts += role_facts(pr, who)
    # 担当に渡した作者は自分の PR でも直す側ではないが、本文は自分が書いたので添えない
    if intro and who and author != who:
        facts += _intro_facts(pr)
    facts += _request_facts(pr, who)
    facts += _decision_facts(pr, who)
    facts += _assignee_facts(pr, who, author)
    facts += _thread_facts(pr, author)
    recall = whose_turn_signals.recall_since(pr, who) if who else None
    if recall:
        facts.append(f"{who} の最後の発言の後に push と @ のメンション（{whose_turn_posts.local_time(recall)}）")
    facts += review_state_fact(pr, who)
    facts += last_speaker_facts(pr, who)
    facts += stale_reference_facts(pr, targets, repo)
    return facts


def _intro_facts(pr: OpenPr) -> list[str]:
    """何の PR か（作者の本文の 1 文）と規模。"""
    facts = []
    line = intro_line(pr.body)
    if line:
        facts.append("本文: " + line)
    if pr.size:
        facts.append(f"規模: {pr.size.files} ファイル +{pr.size.additions}/-{pr.size.deletions}")
    return facts


def _request_facts(pr: OpenPr, who: Optional[str]) -> list[str]:
    """数えるレビュー依頼・draft の間は数えない依頼・未送信のレビュー。"""
    facts = []
    counted = whose_turn_signals.counted_requests(pr)
    if counted:
        facts.append("レビュー依頼: " + ", ".join(sorted(counted)))
    # draft の PR で数えない依頼（最後に draft へ戻す前のものか、日時が履歴にないもの）。依頼先には相手の番にも出ない
    held = sorted(w for w in map(people.reviewer, pr.requests.nodes) if w and w not in counted)
    if held:
        facts.append("draft へ戻す前のレビュー依頼（作者が ready にするまで数えない）: " + ", ".join(held))
    if pr.pending and who in (None, pr.pending.by):
        facts.append(f"未送信のレビュー {pr.pending.comments} 件。書いただけで相手には届いていない")
    return facts


def _decision_facts(pr: OpenPr, who: Optional[str]) -> list[str]:
    """レビューの判定・CI 赤・main 未追従。"""
    facts = []
    if pr.decision == "CHANGES_REQUESTED":
        facts.append("変更要求が付いている")
    # 承認したのが読んでいる本人なら review_state_fact が同じことをより詳しく言う
    elif pr.decision == "APPROVED" and not review_state_fact(pr, who):
        facts.append("承認済み")
    red = whose_turn_signals.red_checks(pr)
    if red:
        facts.append("CI 赤: " + ", ".join(c.name or "?" for c in red) + only_owner_can(who, pr))
    # main 未追従はマージの段で初めて効く（branch protection の strict）。それ以前の PR に出すと全件に付いて読めなくなる
    if pr.decision == "APPROVED" and pr.merge_state == "BEHIND":
        facts.append(
            "main 未追従（BEHIND）。マージ前に取り込みが要る"
            + only_owner_can(who, pr)
        )
    return facts


def _assignee_facts(pr: OpenPr, who: Optional[str], author: Optional[str]) -> list[str]:
    # 事実の行なので Bot の assignee も並べる。役割の行（担当に渡した／担当として受けた）で名指した人は重ねない
    holders = turn.owners(pr)
    named = {author}
    if who and who == author:
        named |= set(holders)
    elif who in holders:
        named.add(who)
    others = [n for n in people.logins(pr) if n not in named]
    return ["assignee: " + ", ".join(others)] if others else []


def _thread_facts(pr: OpenPr, author: Optional[str]) -> list[str]:
    """未解決のスレッドの数と、誰のターンかの内訳。"""
    unresolved = [t for t in pr.threads.nodes if not t.resolved]
    if not unresolved:
        return []
    humans = [[people.login(c.author) for c in t.comments.nodes if not ghtext.is_bot(c.author)] for t in unresolved]
    # 行は人ごとに出るので、内訳も「作者 / 相手」ではなく誰のターンかで書く。作者でない人の行に
    # 「相手の発言で止まっている」と出すと、その「相手」は読んでいる本人を指してしまう。
    # 返すターンも持ち主が 2 人なら人ごとに書く——名前を 1 つに結ぶと、内訳の区切りと見分けられない
    rechecks, owed = whose_turn_signals.answered_threads(pr)
    # 退会済みは login が None
    parts = _per_person(rechecks, lambda w: f"{w or '退会済み'} が再確認")
    parts += _per_person(owed, lambda w: f"{w or '作者'} が返答")
    parts += _self_note_parts(pr, author, unresolved, humans)
    parts += [
        # Bot だけのスレッドにも差分が動いた数を添える。人が誰も発言していないので誰のターンでも
        # なく、指摘した行が動いていれば対応済みで resolve するだけ——数に混ざったまま
        # 「未解決 N」を膨らませると、生きている指摘が何件なのかが読めなくなる
        _part(
            sum(1 for h in humans if not h),
            "Bot だけ",
            sum(1 for t, h in zip(unresolved, humans) if not h and t.outdated),
        ),
    ]
    detail = "・".join(p for p in parts if p)
    return [f"未解決 {len(unresolved)} スレッド" + (f"（{detail}）" if detail else "")]


def _part(n: int, label: str, moved: int = 0) -> Optional[str]:
    """内訳の 1 つ（「bob が再確認 2（1 は差分が動いた）」）。数が 0 なら None。"""
    if not n:
        return None
    return f"{label} {n}" + (f"（{moved} は差分が動いた）" if moved else "")


def _per_person(turns: Sequence[Answered], label: Callable[[Optional[str]], str]) -> list[Optional[str]]:
    """[(ターンの人, …, 差分が動いたか)] を人ごとの内訳にする。label は人 → 呼び名。"""
    return [
        _part(sum(o == w for o, _, _ in turns), label(w), sum(o == w and m for o, _, m in turns))
        for w in sorted({o for o, _, _ in turns}, key=str)
    ]


def _self_note_parts(pr: OpenPr, author: Optional[str], unresolved: Iterable[ghnode.Thread],
                     humans: Iterable[Sequence[Optional[str]]]) -> list[Optional[str]]:
    """人が書いたのにターンが 1 つも立たないスレッド（答えられる人のいない自注。thread_turns）の内訳。
    書いた人の名で数える——数えないと「未解決 N」の合計にだけ入り、内訳のどこにも出ない。
    退会済みの書き手を作者の名へ寄せるのは、作者自身が退会済みのときだけ。"""
    turned = {id(b.thread) for b in turn.thread_turns(pr)}
    notes: dict[str, int] = {}
    for t, h in zip(unresolved, humans):
        if h and id(t) not in turned:
            label = ", ".join(sorted({w or ("退会済み" if author else "作者") for w in h}))
            notes[label] = notes.get(label, 0) + 1
    return [_part(n, f"人は {label} だけ") for label, n in sorted(notes.items())]


def role_facts(pr: OpenPr, who: Optional[str]) -> list[str]:
    """読む人から見た役割の行。

    一覧には自分の PR と人の PR が混ざる。やること（直す・依頼する / 読む・答える・resolve する）が
    別物なので、作者が自分でないことは行から読めないといけない。担当として受けた PR は作者が
    別でも直す側なので、`作者:` と同じ字面にしない（読む側は `作者:` の有無で役割を分ける）。"""
    if not who:
        return []
    author = people.login(pr.author)
    holders = turn.owners(pr)
    if author == who:
        return [] if who in holders else [f"担当に渡した PR（担当は {_names(holders)}）"]
    if who in holders:
        return [f"担当として受けた PR（起票は {author or '退会済み'}）"]
    return [f"作者: {author or '退会済み'}"]


def _names(holders: Iterable[Optional[str]]) -> str:
    return ", ".join(h or "退会済み" for h in holders)


Role = Literal["implementer", "reviewer"]


def role_key(pr: OpenPr, who: Optional[str]) -> Role:
    """--json の role。直す側（持ち主。担当として受けた人も）か、それ以外か。担当に渡した作者は直す側ではない"""
    return "implementer" if who in turn.owners(pr) else "reviewer"


def only_owner_can(who: Optional[str], pr: OpenPr) -> str:
    """持ち主しか外せない障害に添える持ち主。自分が持ち主なら余計なので付けない"""
    holders = turn.owners(pr)
    if not who or who in holders:
        return ""
    author = people.login(pr.author)
    if holders == [author]:
        return f"。外せるのは作者の {author or '退会済み'} だけ"
    return f"。外せるのは担当の {_names(holders)} だけ"


def review_state_fact(pr: OpenPr, who: Optional[str]) -> list[str]:
    """その人が既に出しているレビュー。承認済みなら残りは resolve 操作で、読む前とは重さが違う"""
    if not who:
        return []
    # COMMENTED は「読んだ」以上を言わないので数えない。判定を出したかどうかだけが効く
    mine = [
        (r.submitted_at, r.state)
        for r in pr.reviews.nodes
        if people.login(r.author) == who and r.submitted_at and r.state in ("APPROVED", "CHANGES_REQUESTED")
    ]
    if not mine:
        return []
    at, state = max(mine, key=lambda m: m[0])
    return [f"{who} のレビュー: {state}（{whose_turn_posts.local_time(at)}）"]


def last_speaker_facts(pr: OpenPr, who: Optional[str]) -> list[str]:
    """最後に発言した人と、その人が最後なら相手がいつから黙っているか。

    自分が最後という事実だけでは催促の宛先も根拠も出ない。宛先は「返すターンを負っている人」で、
    最後に喋った人ではない——別件で通りすがりに発言した人を宛先にすると、実際に止めている
    相手が隠れる。誰もターンを負っていないときだけ、直近に発言した相手に落とす。

    自分が最後かは、段と同じく自分のターンを決める発言（turn_posts）で見る——再依頼された人の依頼より前の
    発言を起点にすると、段は自分の番なのに相手の無言を催促する行が出る。"""
    posts = whose_turn_posts.posts_of_pr(pr)
    last = whose_turn_posts.latest_human_post(posts)
    if not last:
        return []
    facts = [f"最後の発言: {people.login(last.author)}（{whose_turn_posts.local_time(last.at)}）"]
    mine = whose_turn_posts.latest_human_post(whose_turn_signals.turn_posts(pr, who)) if who else None
    if not mine or people.login(mine.author) != who:
        return facts
    owing, said = _owing(pr, posts, who)
    author = people.login(pr.author)
    cut_off = any(ghpage.truncated(c, w, "") for c, w in whose_turn_posts.post_conns(pr))
    for target in sorted(owing - {who}, key=str):
        # 本文のないレビュー（承認だけなど）も、その PR に居た印
        spoke = whose_turn_posts.latest(
            [said.get(target)] + [r.submitted_at for r in pr.reviews.nodes if people.login(r.author) == target]
        )
        if spoke:
            facts.append(f"{target} は {whose_turn_posts.local_time(spoke)} 以降 発言なし")
            continue
        if target == author and not people.answerable(pr.author):
            continue  # 返答できない作者は催促の宛先にならない（Bot は発言にも数えないので、いつも「発言がない」になる）
        # 一度も発言していない人は、受けた日から黙っている
        received = whose_turn_signals.received_at(pr, target)
        # 取れた窓の外に発言か受けた日が残っていれば、ないと言えるのは見た範囲だけ。作者は作成日に本文を
        # 書いているので、この PR で発言がないとは言えない（「作成日 以降 発言なし」だけで真）
        if cut_off or (received is None and whose_turn_posts.timeline_cut(pr)):
            tail = "（見た範囲で発言がない）"
        else:
            tail = "" if target == author else "（この PR で発言がない）"
        facts.append(f"{target} は {whose_turn_posts.local_time(received or pr.created_at)} 以降 発言なし{tail}")
    return facts


def _owing(pr: OpenPr, posts: Iterable[Post], who: Optional[str]) -> tuple[set[Optional[str]], dict[Optional[str], str]]:
    """催促の宛先（返すターンを負っている人。誰も負っていなければ直近に発言した相手）と、人ごとの最後の発言の時刻。"""
    rechecks, owed = whose_turn_signals.answered_threads(pr)
    owing = {o for o, _, _ in rechecks} - {who}
    owing |= {o for o, _, _ in owed}
    # 同じ人が二度喋れば上書きされ、その人の最新の発言だけが残る
    said: dict[Optional[str], str] = {}
    for p in posts:
        if not ghtext.is_bot(p.author) and people.login(p.author) not in (who, None):
            said[people.login(p.author)] = p.at
    owing.discard(None)  # 退会済みは催促の宛先にならない
    if not owing and said:
        owing = {max(said, key=said.__getitem__)}
    return owing, said


def stale_reference_facts(pr: OpenPr, targets: Optional[Mapping[int, Item]], repo: Optional[ghnode.Repo]) -> list[str]:
    """未解決スレッドが「別に #N を立てた」と逃がした先のうち、参照後に動いていないもの。

    「別で追います」で閉じた話は、行き先が動かなければ落ちる。targets は open な issue と PR。
    PR も入れるのは、逃がし先が issue とは限らないため（実測 2026-08-23・#1360: 9 ジョブの
    上限を PR #1452 へ委ねており、行き先が止まればこの PR の指摘ごと止まる）。

    絞りは 2 つ。解決済みスレッドは追跡の合意が済んでいるので見ない。この PR より前からある
    行き先も見ない——元からある追跡先で、参照しただけで動く義務はない。この PR のレビュー中に
    立った行き先だけが「逃がした先」で、それが止まっているのは指摘が落ちた印。"""
    if not targets:
        return []
    said = [c for t in pr.threads.nodes if not t.resolved for c in t.comments.nodes]
    stale = {(isinstance(targets[n], OpenPr), n)
             for c in said for n in whose_turn_posts.issue_refs(c.body, repo)
             if n != pr.number and _stalled(pr, c, targets.get(n))}
    if not stale:
        return []
    return [
        "スレッドが切り出し先で、参照後に動いていないもの: "
        + ", ".join(f"{'PR ' if is_pr else ''}#{n}" for is_pr, n in sorted(stale))
    ]


def _stalled(pr: OpenPr, c: ghnode.Comment, to: Optional[Item]) -> bool:
    """発言 c が指した行き先 to（open な issue か PR。ほかの物なら None）が、この PR の後に立ち、参照の後に動いていないか"""
    return to is not None and to.created_at > pr.created_at and to.updated_at <= c.at
