"""その件に関わっている人の事実。/whose-turn・/catchup で共用。

置くのは GitHub の材料から読み取る事実だけ（担当者とその種別・レビューの依頼先・login の取り方・返答できる人か）。
その事実から「誰のターンか」を決める規則は turn.py と各コマンドの側に置く。同じ事実を各スクリプトが別々に読むと、片方だけ直って食い違う（持ち主 2026-11-04
「それぞれ担保してるロジックはmyturnと共有してるだろうが、それを綺麗に担保していかないと修正で崩れるのは怖いね」）。
ghnode の型の値だけで決める純関数にしてあるので、gh に触らず全分岐を試験できる（tests/people-suite.py。同じ試験が、ほかの
スクリプトがここの事実を読み直していないことも見る）。

人の種別（User・Bot・Mannequin・Organization・退会済み〔null〕）の扱いは、問いごとに違ってよく、名前を分けてここに置く:
- answerable: 返答できる人か（User だけ）。ターンを渡せる相手か、に使う（turn.py）。Bot は一覧を読まないので渡せない。
- ghtext.is_bot: Bot か。人の発言か、に使う（Mannequin と退会済みは人の側）。
- assigned_people: 担当者のうち返答できる人。種別の取れない GitHub（kinds_unknown）では login の取れた全員。
- logins: 担当者の login を種別を見ずに全部。/catchup の担当者の表示に使う。Copilot の coding agent など Bot に振った
  issue は、その Bot が担当の issue で、/whose-turn の「担当未設定」にも入らない（GitHub では Copilot を Assignees に入れると、Copilot が
  進めて PR を出す。https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github
  の「Assigning an issue to Copilot」）。ターンの持ち主の規則（返答できる人にしか渡さない。turn.owners と /whose-turn の
  判定）とは問いが違うので、揃えない。自分が担当かの理由（/catchup の reason_table）と issue を持つ人（/catchup の waiting_on）は assigned_people で、Bot だけに振った issue は起票者が持つ。
- requested_person: レビューの依頼先が人か（User か Team）。Bot（Copilot など）宛の依頼は依頼に数えない。
- team_slug: レビューの依頼先が Team なら、その org/slug。
- reviewer: レビューの依頼先の名前（User の login か Team の org/slug）。

GraphQL で取る断片（担当者の ASSIGNEES・LEGACY_ASSIGNEES と、レビューの依頼先の REVIEWER）もここに置き、各スクリプトは
自分で書かない（取り方が割れると、同じ名前の事実が片方だけ別の形で来る）。
"""

# shared-copy: attention/scripts/lib/people.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/people.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/people.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/people.py。

from __future__ import annotations

from typing import Optional

from ghnode import Actor, Item

# assignees は UserConnection で種別を持たず、Copilot 等の Bot を人と見分けられない。assignedActors は
# Assignee union（Bot・Mannequin・Organization・User）なので種別が取れる。別名で受けて下流の形を変えない
KINDS_FIELD = "assignedActors"
# 1 件に付けられる assignee の上限（https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/assigning-issues-and-pull-requests-to-other-github-users
# 「You can assign up to 10 people to each issue or pull request」）。totalCount も取るので、超えたら呼ぶ側が上限の行を出せる
ASSIGNEES_FIRST = 10
ASSIGNEES = (f"assignees: {KINDS_FIELD}(first: {ASSIGNEES_FIRST}) "
             "{ totalCount nodes { __typename ... on Actor { login } } }")
# UserConnection の __typename はいつも User で、Bot も人と名乗る。種別は取らない。assignedActors のない GitHub で
# 取り直すときに使う
LEGACY_ASSIGNEES = f"assignees(first: {ASSIGNEES_FIRST}) {{ totalCount nodes {{ login }} }}"
# レビューの依頼先。Team は名前（name）でなく org/slug（combinedSlug）で取る。名前は表示用で、GitHub の画面の
# 依頼先と @ のメンションは org/slug（/whose-turn と /catchup で同じ Team が別の字で出ていた。タスク 48676c）。
# Bot には fragment を書かない（requested_person の注を見る）
REVIEWER = "{ __typename ... on User { login } ... on Team { combinedSlug } }"


def login(actor: Optional[Actor]) -> Optional[str]:
    # 退会済みユーザーの author は null で返る
    return actor.login if actor else None


def answerable(actor: Optional[Actor]) -> Optional[str]:
    """返答できる人の login。User だけで、Bot・Mannequin・Organization・退会済み（null）は None。
    login の有無で見分けると、クエリのフラグメントに Bot { login } を足した途端 Bot が人になる"""
    return actor.login if actor and actor.kind == "User" else None


def has_assignee(item: Item) -> bool:
    """担当者が居るか。Bot と退会済みの担当者も数える（「担当未設定」の数）"""
    return bool(item.assignees.nodes)


def assigned_people(item: Item) -> list[str]:
    """担当者のうち返答できる人の login。種別が取れない GitHub では人か Bot か分からないので、login の取れた全員"""
    read = login if item.kinds_unknown else answerable
    return [p for p in map(read, item.assignees.nodes) if p]


def logins(item: Item) -> list[str]:
    """担当者の login を、GitHub の並びのまま種別を見ずに全部（Bot も入る）。表示と、Bot も数える問いに使う"""
    return [p for p in map(login, item.assignees.nodes) if p]


def requested_person(reviewer: Optional[Actor]) -> bool:
    """レビューの依頼先が人（User か Team）か。Copilot などの Bot 宛の依頼は依頼に数えない（/whose-turn・/catchup）。
    クエリは Bot に login を取らない（GHES の古い版の RequestedReviewer には Bot がなく、fragment を書くとクエリごと
    落ちる）ので、login の有無で見分けると Bot 宛が名前のない依頼先として残る"""
    return reviewer is not None and reviewer.kind in ("User", "Team")


def team_slug(reviewer: Optional[Actor]) -> Optional[str]:
    """レビューの依頼先が Team ならその org/slug（combinedSlug）。Team でなければ None"""
    return reviewer.slug if reviewer and reviewer.kind == "Team" else None


def reviewer(requested: Optional[Actor]) -> Optional[str]:
    """レビューの依頼先の名前。User なら login、Team なら org/slug、それ以外（Bot・退会済み）は None"""
    return team_slug(requested) or answerable(requested)
