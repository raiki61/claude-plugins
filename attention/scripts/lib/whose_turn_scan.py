"""/whose-turn の 1 回の走査の判定。取った PR と issue の全件から、対象の人の段・返していないメンション・担当・走査の上限・
見ていないものを集め、報告（whose_turn_report）が並べる値にする。

gh は呼ばない。取るのは whose_turn_cli で、リアクションだけは判定の途中で要るので、引く関数をそこから受ける。
"""

# shared-copy: attention/scripts/lib/whose_turn_scan.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_scan.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_scan.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_scan.py。

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

import ghnode
import people
import whose_turn_posts
import whose_turn_signals
import whose_turn_tiers
from whose_turn_open import OpenIssue, OpenPr
from whose_turn_posts import Item, Mention
from whose_turn_tiers import Tier

NOT_SEEN = """\
見ていないもの:
  - メンションの中身（質問か FYI か）と、返信が要るかの判断。抜粋と事実だけ出す
  - GitHub の外（チャット・口頭）での返答
  - Projects のフィールドと通知 API（トークンに read:project / notifications がない）
  - Team 宛のレビュー依頼の所属展開{teams}
  - どこにも記録されていない担当（assignee 未設定の件数は上に出す）
  - 本文コメントで来た指摘と返信の噛み合い。スレッドと違い返信が紐づかないので、最後の
    発言者しか見ていない（相手の指摘の後に別の話で発言すると、返したことになる）{unverified}
  - スレッドの入力データは最後の発言だけ。そこまでの経緯が要るなら gh で読む
  - 切り出し先は「この PR より後に立った open な issue / PR」に限る。close 済み・
    別リポジトリの行き先は見ない{kinds}"""

# assignedActors のない GitHub（GHES。cli/cli の featuredetection も actor の API を github.com に限る）
KINDS_NOT_SEEN = """
  - PR の assignee が人か Bot か（この GitHub は assignedActors を返さない。assignee の種別が
    取れないので、作者のターンを assignee へ移さず起票者が持つ形で出した。Bot の assignee も人として
    数えて担当の行を立て、起票者が入っていない assignee がいる未依頼の PR は、渡した扱いにして起票者の
    「相手の番」に置いた）"""
ISSUE_KINDS_NOT_SEEN = """
  - issue の assignee が人か Bot か（この GitHub は assignedActors を返さない。Bot だけが担当の
    issue も誰の一覧にも出ないが、見分けられないので数えていない）"""


@dataclasses.dataclass(frozen=True)
class View:
    """どのリポジトリを、誰の目で、どこまで見るか（引数と gh の答えから whose_turn_cli が決める）。"""

    repo: ghnode.Repo
    me: str
    now: dt.datetime
    materials: bool = False  # --materials（メンションとスレッドの本文の全文も出す）


class Wait(NamedTuple):
    """返していないメンション 1 件。"""

    who: str
    info: Mention
    item: Item


# メンションに、本人のリアクションが付いているかを埋めた並びと、走査の上限に当たった行を返す（gh を呼ぶので whose_turn_cli が渡す）
FillReactions = Callable[[Sequence[Wait]], tuple[list[Wait], list[str]]]


class Scan:
    """1 回の走査で取った PR と issue を判定した事実。報告（whose_turn_report）はこの値から組む。"""

    def __init__(self, view: View, prs: Iterable[OpenPr], issues: Sequence[OpenIssue], fill_reactions: FillReactions) -> None:
        self.view = view
        # 判定に入る前に一度だけ落とす。読む側が 1 箇所でも生データを見ると、そこだけ下書きが混ざる
        self.prs = [whose_turn_signals.drop_pending(p) for p in prs]
        self.issues = issues
        self.limits: list[str] = []
        self.limited: set[int] = set()  # 走査の上限に当たった PR の番号（報告の limited。判定が取りこぼしの上に立っている）
        self.balls: dict[int, tuple[Tier, str]] = {}  # view.me のターンの PR の番号 -> (段, いつから)
        # メンションは古い順
        mine = [w for w in self._judge_prs() + self._judge_issues() if whose_turn_posts.same_login(w.who, view.me)]
        self.waits, limits = fill_reactions(sorted(mine, key=lambda w: w.info.since))
        self.limits += limits
        self._count_scope()
        self.by_number = {p.number: p for p in self.prs}
        # 逃がした先は issue とは限らない。open な PR も行き先として引ける形にする
        self.targets: dict[int, Item] = {**{i.number: i for i in issues}, **self.by_number}
        self.asg = [i for i in issues if view.me in people.assigned_people(i)]
        self._blind_spots()

    def _judge_prs(self) -> list[Wait]:
        """PR ごとに、走査の上限・view.me の段・返していないメンションを集める。戻り値は PR のメンション。"""
        waits: list[Wait] = []
        for p in self.prs:
            hit = whose_turn_posts.limits_of_pr(p)
            # 履歴（timelineItems）は上限の行に出さない（totalCount が使えない）が、ターンの判定はレビュー依頼などの出来事で
            # 決まるので、last: 100 で 100 件ちょうど取れたら古い方が切れている恐れがあるとして limited に入れる
            if hit or whose_turn_posts.timeline_cut(p):
                self.limited.add(p.number)
            self.limits += hit
            # draft の PR は、最後に draft へ戻した時でレビュー依頼を数えるかが変わる（counted_requests）。履歴が切れていると
            # 戻した時も依頼の時も取りこぼしうるので、limited だけでなく limits（走査の上限に当たったものの一覧）にも出す
            if p.draft and whose_turn_posts.timeline_cut(p):
                self.limits.append(f"#{p.number}: 履歴が {whose_turn_posts.TIMELINE_LAST} 件で切れている。最後に draft へ戻した時を取りこぼし、"
                                   "戻す前のレビュー依頼をレビュアーのターンに数えた恐れがある")
            tiers = whose_turn_tiers.pr_tiers(p)
            if self.view.me in tiers:
                self.balls[p.number] = tiers[self.view.me]
            called = whose_turn_posts.pr_unanswered(p, [self.view.me, *whose_turn_posts.participants(p)])
            waits += [Wait(who, info, p) for who, info in called.items()]
        return waits

    def _judge_issues(self) -> list[Wait]:
        """issue ごとに、走査の上限と返していないメンションを集める。戻り値は issue のメンション。"""
        waits: list[Wait] = []
        for i in self.issues:
            self.limits += whose_turn_posts.limits_of_issue(i)
            called = whose_turn_posts.unanswered(whose_turn_posts.posts_of_issue(i), [self.view.me, *whose_turn_posts.participants(i)])
            waits += [Wait(who, info, i) for who, info in called.items()]
        return waits

    def _count_scope(self) -> None:
        # 担当未設定は Bot も担当に数える（Copilot に振った issue は担当の居る issue）。Bot だけが担当の issue は返答できる人が居らず、それも誰の一覧にも出ないので、別に数える。種別の取れない
        # GitHub では見分けられないので None
        issues = self.issues
        self.unassigned = sum(1 for i in issues if not people.has_assignee(i))
        self.bot_only = None if any(i.kinds_unknown for i in issues) else \
            sum(1 for i in issues if people.has_assignee(i) and not people.assigned_people(i))

    def _blind_spots(self) -> None:
        """見ていないもの（not_seen）と、死角の確認（スキルの手順 5）が引く数（teams・unverified）。"""
        prs = self.prs
        # draft へ戻す前の Team 宛の依頼は数えない——死角の確認（スキルの手順 5）が Team の所属を引いて自分の番に足すため
        self.teams = sum(
            1
            for p in prs
            for r in p.requests.nodes
            if people.team_slug(r) in whose_turn_signals.counted_requests(p)
        )
        counts = {p.number: len(whose_turn_posts.unverified_replies(p, self.view.me)) for p in prs}
        self.unverified = unverified = {n: count for n, count in counts.items() if count}
        self.not_seen = NOT_SEEN.format(
            kinds=(KINDS_NOT_SEEN if any(p.kinds_unknown for p in prs) else "")
            + (ISSUE_KINDS_NOT_SEEN if self.bot_only is None else ""),
            teams=f"（該当 {self.teams} 件）",
            unverified=(
                "\n    該当 {} 件（返したことにしている分のあり処）: {}".format(
                    sum(unverified.values()),
                    " ".join(f"#{n}" for n in sorted(unverified)),
                )
                if unverified
                else "（該当 0 件）"
            ),
        )

    def days(self, ts: str) -> int:
        return (self.view.now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).days

    def pr_rows(self) -> list[tuple[Tier, str, int]]:
        """(段, いつから, 番号) を段の順・古い順で。段は並びのキーで、報告には出さない"""
        return sorted((t, since, n) for n, (t, since) in self.balls.items())

    def owed_threads(self) -> list[tuple[int, ghnode.Thread, ghnode.Comment]]:
        """返すターンがあるスレッド。[(番号, スレッド, 読む発言)] を番号の順で"""
        return [
            (n, t, last)
            for n in sorted(self.balls)
            for t, last in whose_turn_signals.turn_threads(self.by_number[n], self.view.me)
        ]

    def assigned_sorted(self) -> list[OpenIssue]:
        """担当 issue を、担当になった時（無ければ作成）の古い順で。"""
        return sorted(self.asg, key=lambda i: whose_turn_posts.assigned_at(i, self.view.me) or i.created_at)
