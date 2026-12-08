#!/usr/bin/env python3
"""open な PR と issue の全件から、あなたのターンの件と判断用の入力データを機械で取り切って出す。

〈目的〉「自分の番の PR は」「担当 issue は」「呼ばれて返していないのは」に答える入力データを、
GitHub から取れる範囲で全部、決定的に集める。判断（返信が要るか・急ぎか）はしない——
それは読む人か、/whose-turn の AI の仕事。母集団と、見ていないものを必ず併記する。
各行の 2 行目はその PR / issue の URL——読む側が番号をリンクにするための入力データ。

〈PR のターン〉1 つの PR が複数人に載る。形式上の状態と会話の状態を別の信号として出す。信号は
ASCII のキーで持ち（判定が比べるだけで、印字はしない）、括弧の中は日本語の呼び名。
返答できる人は User のアカウント（Bot・Mannequin・Organization・退会済みでない人）。持ち主は、
返答できる assignee がいて作者がその中にいなければその全員（作者は渡し終えている）、それ以外は作者。
assignee の種別が取れない GitHub（assignedActors がない）では作者。
持ち主の側は作者と持ち主で、スレッドではこの側が答える:
  draft              持ち主。draft のまま。draft の間は下の review は、最後に draft へ戻した時（戻していなければ
                     作成）より後に出た依頼だけに立つ——戻す前の依頼は「直すから待って」で消えずに残ったもの
  ci_red（CI 赤）    持ち主。head commit のチェックに SUCCESS / NEUTRAL / SKIPPED / PENDING /
                     EXPECTED / CANCELLED / STALE 以外の結論がある（未知の値は赤に倒す）
  changes_requested（指摘対応）
                     持ち主。reviewDecision が CHANGES_REQUESTED で、最新の意見が変更要求の人のうち
                     レビュー依頼が出ていない人がいる（全員に再依頼が出ていればターンはレビュアー）
  review（レビュー） 依頼先。Bot 以外（人か Team）へのレビュー依頼が未消化（copilot 等の Bot 宛は数えない）。
                     draft の PR では上の draft の行の条件に合う依頼だけ
  awaiting_review（レビュー待ち）
                     持ち主。その依頼が残っている間。持ち主に動かせることはないが、行を立てないと
                     open な PR が持ち主のどの段にも出ず、依頼を出したことごと一覧から消える
  merge（マージ）    持ち主。APPROVED で依頼も残っていない（main 未追従なら併記）
  rerequest（再依頼）持ち主。持ち主の側でない人のレビューが付いて依頼が消えたまま
  review_requested（レビュー依頼）
                     持ち主。Bot 以外へ依頼を出したが、レビューが付かないまま依頼も消えた
  unrequested（未依頼）
                     持ち主。Bot 以外へレビューを依頼したことが一度もない。相手はこの PR を知らないので、
                     「待ち」は作成日ではなく最後に動かした日（head commit）から数える
  unclassified（分類なし）
                     持ち主。reviewDecision が上のどれでもない値
  pending_review（未送信）
                     レビューを書いた人。下書き（PENDING）のまま送っていない。相手には届いていない
  awaiting_reply（返答待ち）
                     指摘した人。未解決スレッドで自分の指摘の後に答える側がまだ返していない。持ち主が
                     自分で立てた問いには立てない
  thread_reply（スレッド返答）
                     持ち主（側の人が立てたスレッドでは、側の残りの人）。未解決スレッドで答える側の
                     最後の発言の後に指摘が来ている
  recheck（再確認）  指摘した人。未解決スレッドで自分の指摘の後に答える側が返した（再依頼は押されていない）
  recall（呼び戻し） レビューを出した人（持ち主でなく、レビュー依頼も残っていない）。その人の最後の発言の後に、
                     PR の head commit が新しくなり（push。commit の時刻で見る）、持ち主がコメントでその人を @ で呼んだ。
                     依頼のボタンを使わずに見直しや承認を頼む形（Gerrit の attention set の「作者が返事をしたら
                     レビュアーに戻す」を、GitHub の @ のメンションと push で写したもの）。push のないメンション
                     （直す前の「先にお知らせ」）では立てない
  assigned（担当）   返答できる assignee のうち持ち主でない人（作者も assignee の PR の、作者と別の人）。
                     種別が取れない GitHub では作者以外の assignee 全員
持ち主の側の人が立てたスレッドは、側の残りの人への問いとして扱う（渡した作者が受けた人の実装を
レビューする形と、受けた人が作者に聞く形）。側の残りに返答できる人がいなければ自注で、ターンを立てない。
ただし側を 1 人で持つ人の自注に側の外の人が返したら、その人への返事のスレッドとして、立てた持ち主が返す。
付け替わった PR では、持ち主の行の「待ち」をその人が assignee になった日より前へは戻さない。
「待ち」はその信号が出た日からの日数。PR の作成日ではない。信号の名前は報告に出さない——
読む人が要るのは「今日動かせるか」と、行に添えた事実の方で、語彙を覚えることではない。
並びは「その人が動けば進むか」の 4 段。各段の中では待ちの古い順:
  あなたを待っている人がいる            相手がその人のターンで止まっている。動かせるのはその人だけ
  あなたを待っている人がいる（動ける人はほかにもいる）
                                        同上だが、Bot 以外の依頼先が 2 人以上いるレビュー、持ち主が
                                        2 人以上いる PR で持ち主どうしが共有する行（CI 赤・指摘対応・
                                        マージなど。draft・未依頼だけの行は下の段）、または同じ PR の
                                        相手にも返すターンが残っているもの
  まだ誰にも渡していない                draft・未依頼・未送信のレビュー。待っている人はいないが、
                                        動かせるのはその人だけ
  相手が動くまで進まない                その人が最後に発言してターンもない（レビューを依頼されている人は
                                        依頼より後の発言だけ数え、本人が解決済みスレッドに書いた
                                        発言は数えない。依頼か呼び戻しより前に本人が返事を待ち始めた
                                        スレッドも数えない）、依頼したレビューが返って
                                        きていない、または持ち主しか外せない障害（その人が持ち主で
                                        ない PR の main 未追従・コンフリクト・CI 赤）が残っていて、その人の
                                        残りが再確認だけ、または assignee の種別が取れない GitHub で
                                        作者が自分を入れずに assignee を付けた未依頼の PR の作者
上 2 段と 3 段目を分けるのは、渡していない PR は誰も待っていないが動かせるのは本人だけで、
「相手待ち」と混ぜると本当に動かせる件が沈むため。最下段は形式上の状態だけで信号が立ち続け、
待ちの日数だけが伸びるので、混ぜると上を占めて実際に人を止めている行が沈む。

〈メンション〉issue の本文・コメント、PR のコメント・レビュー・スレッドで @login と呼ばれ、
その後に本人のコメントがないもの。Bot のメンションと、コード・引用（>）の中は数えない。
要返信かは判定せず、抜粋・本人の 👍・直前が本人の発言か・参照する open PR を添える。draft の PR の
メンションには、最後に draft へ戻した時より前のものかも添える（戻す前のレビューの頼みは、作者が直している間は
返さなくてよい。中身がレビューの頼みかは読む側が決める）。

〈入力データ〉--materials はメンションの全文に加え、返すターンがあるスレッドの最後の発言も全文で出す。
数だけでは「相手が直した報告（見て resolve するだけ）」と「相手が問いを返した（答えないと
止まる）」が区別できず、読む側が段の言い直ししか書けなくなる。

〈出力先〉入力データを付けた出力は Claude Code の Bash の 1 回あたりの上限（約 30,000 バイト）を
越える。上限はバイトで測るので、日本語はおよそ 1 万文字で当たる（実測 2026-09-16: 21,870 文字
＝39,375 バイトが退避された）。越えても中身は欠けずツール側がファイルへ退避してパスを返すが、
走らせてから気づく形になり、gh の呼び出しごと 2 回走る。--out は最初からファイルへ書いて
パスだけ返すので、実行が 1 回で済む。読み戻しは Read で行う——cat で読むと同じ量が再び
Bash の出力に乗って、また退避される。
"""

# shared-copy: attention/scripts/whose-turn.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/whose-turn.py、写しは works-dispatch/dispatch/vendor/whose-turn/whose-turn.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/whose-turn.py。

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/catchup と共用
from ghcli import gh  # noqa: E402 — gh を呼ぶ共通部。/catchup と共用
from ghpage import MissingField, fetch_all, stop_on_errors, truncated  # noqa: E402 — 全ページの取得と上限の行。/milestone-map と共用
import turn  # noqa: E402 — PR のターンの持ち主と指摘対応の判定。/catchup と共用
from people import REVIEWER, assigned_people, assignee_nodes, login, team_slug  # noqa: E402 — 人の事実。/catchup・/milestone-map と共用
# ここから下の 4 本は /whose-turn だけの部品（置き場と依存の向きは docs/code-layout.md の「/whose-turn の判定と報告」）
import whose_turn_posts  # noqa: E402 — 発言・メンション・時刻と幅の読み
import whose_turn_signals  # noqa: E402 — PR 1 件から立つ信号（誰のターンか）
import whose_turn_tiers  # noqa: E402 — 信号を人ごとにまとめて 4 段に分ける
import whose_turn_report  # noqa: E402 — --json と文の報告の形（行に添える事実は whose_turn_facts）

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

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

ACTOR = "{ login __typename }"

def pr_query(assignees):
    return f"""
query($owner: String!, $name: String!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    pullRequests(first: 10, states: OPEN, after: $cursor) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{
        number title url headRefName isDraft reviewDecision mergeStateStatus createdAt updatedAt
        body additions deletions changedFiles
        author {ACTOR}
        {assignees}
        reviewRequests(first: 20) {{ totalCount nodes {{ requestedReviewer {REVIEWER} }} }}
        reviews(last: 100) {{ totalCount nodes {{ id state createdAt submittedAt body author {ACTOR} }} }}
        {turn.OPINIONS}
        comments(last: 100) {{ totalCount nodes {{ id createdAt body author {ACTOR} }} }}
        reviewThreads(first: 50) {{ totalCount nodes {{ isResolved isOutdated path line
          comments(first: 30) {{ totalCount nodes {{ id state createdAt body author {ACTOR} }} }} }} }}
        timelineItems(last: 100, itemTypes: [REVIEW_REQUESTED_EVENT, READY_FOR_REVIEW_EVENT,
                                             CONVERT_TO_DRAFT_EVENT, ASSIGNED_EVENT]) {{
          nodes {{ __typename
            ... on ReviewRequestedEvent {{ createdAt requestedReviewer {REVIEWER} }}
            ... on ReadyForReviewEvent {{ createdAt }}
            ... on ConvertToDraftEvent {{ createdAt }}
            ... on AssignedEvent {{ createdAt assignee {{ ... on User {{ login }} }} }} }} }}
        commits(last: 1) {{ nodes {{ commit {{ committedDate statusCheckRollup {{
          contexts(first: 100) {{ totalCount nodes {{
            ... on CheckRun {{ name conclusion completedAt }}
            ... on StatusContext {{ context state createdAt }} }} }} }} }} }} }}
      }} }} }} }}
"""


PR_QUERY = pr_query(turn.ASSIGNEES)
LEGACY_PR_QUERY = pr_query(turn.LEGACY_ASSIGNEES)

# メンション候補の投稿だけ、本人のリアクション（👍 で済ませた返答）を後から引く。
# 本体クエリに入れると GraphQL の資源上限に当たる（実測: issue 40 件/ページで "Resource limits exceeded"）
REACTIONS_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { id
    ... on Issue { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on IssueComment { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on PullRequestReview { reactions(first: 50) { totalCount nodes { user { login } } } }
    ... on PullRequestReviewComment { reactions(first: 50) { totalCount nodes { user { login } } } } } }
"""

def issue_query(assignees):
    return f"""
query($owner: String!, $name: String!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    issues(first: 40, states: OPEN, after: $cursor) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{
        id number title url createdAt updatedAt body
        author {ACTOR}
        {assignees}
        comments(last: 100) {{ totalCount nodes {{ id createdAt body author {ACTOR} }} }}
        timelineItems(last: 100, itemTypes: [ASSIGNED_EVENT, CROSS_REFERENCED_EVENT]) {{
          nodes {{ __typename
            ... on AssignedEvent {{ createdAt assignee {{ ... on User {{ login }} }} }}
            ... on CrossReferencedEvent {{ source {{ __typename
              ... on PullRequest {{ number state }} }} }} }} }}
      }} }} }} }}
"""


ISSUE_QUERY = issue_query(turn.ASSIGNEES)
LEGACY_ISSUE_QUERY = issue_query(turn.LEGACY_ASSIGNEES)


# ---- 取得 ------------------------------------------------------------------


def fetch_kinds(query, legacy, owner, name, field):
    """open な PR か issue の全件。assignedActors のない GitHub では種別なしで取り直す——止めると、その GitHub では
    /whose-turn が丸ごと走らない。取り直したものには assigneeKindsUnknown の印を付ける"""
    try:
        return fetch_all(query, owner, name, field, optional={turn.KINDS_FIELD})
    except MissingField:
        nodes = fetch_all(legacy, owner, name, field)
        for n in nodes:
            n["assigneeKindsUnknown"] = True
        return nodes


def fetch_prs(owner, name):
    return fetch_kinds(PR_QUERY, LEGACY_PR_QUERY, owner, name, "pullRequests")


def fetch_issues(owner, name):
    return fetch_kinds(ISSUE_QUERY, LEGACY_ISSUE_QUERY, owner, name, "issues")


def fill_reactions(waits):
    """メンション候補の投稿に、呼ばれた本人がリアクションしているかを埋める。戻り値は上限到達の行。"""
    ids = sorted({info["post_id"] for _, info, _ in waits})
    reactors, limits = {}, []
    for start in range(0, len(ids), 50):
        batch = ids[start : start + 50]
        args = ["api", "graphql", "-f", "query=" + REACTIONS_QUERY] + [
            a for i in batch for a in ("-f", f"ids[]={i}")
        ]
        data = json.loads(gh(*args, graphql_errors=True))
        # 本体の取得から今までの間に発言が消えると、その id は NOT_FOUND で null になる。それだけは進め、ほかのエラーは止める
        stop_on_errors({"errors": [e for e in data.get("errors") or [] if e.get("type") != "NOT_FOUND"]})
        for node in data["data"]["nodes"]:
            if not node:
                continue
            reactors[node["id"]] = {
                login(r["user"]) for r in node["reactions"]["nodes"]
            }
            limits.append(truncated(node["reactions"], "リアクション", node["id"]))
    for who, info, _ in waits:
        info["reacted"] = any(whose_turn_posts.same_login(who, r) for r in reactors.get(info["post_id"], ()))
    return [w for w in limits if w]


def parser():
    ap = argparse.ArgumentParser(
        description=__doc__ + "\n" + NOT_SEEN.format(teams="", unverified="", kinds=""),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "login", nargs="?", help="対象の GitHub ログイン（省略時は gh の認証ユーザー）"
    )
    ap.add_argument("--repo", help="OWNER/NAME（省略時はカレントリポジトリ）")
    ap.add_argument("--all", action="store_true", help="自分ではなく全員分を人別に出す")
    ap.add_argument(
        "--materials",
        action="store_true",
        help="末尾に、メンションの投稿と、返すターンがあるスレッドの最後の発言の全文を判定の入力データとして付ける（印より下は貼らない前提。gh で読み直さずに済む）",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="「自分の番」の PR だけを機械が読む JSON で出す（番号・URL・タイトル・head のブランチ・役割・日数）。"
        "集合と並びは報告の「自分の番」のセクションと同じ。limited に、判定に使う入力データ（コメント・レビュー・スレッド・チェック・"
        "履歴）が走査の上限に当たった open な PR の番号（自分の番かの判定が取りこぼしで外れうるもの。prs にないものも含む）。"
        "--materials・--all・--out と一緒に使え、報告と同じ中身（人ごとのセクション・メンション・担当 issue・上限・見ていないもの・入力データ）をキーで出す",
    )
    outfile.add_flag(ap)
    return ap


def main(argv=None):
    ap = parser()
    a = ap.parse_args(argv)
    if not a.out:
        return report(a)
    return outfile.run_to_file(
        lambda: report(a), "whose-turn", stop=(whose_turn_report.MATERIALS_MARK, "入力データ")
    )


def report(a):
    s = Scan.run(a)
    if a.json:
        print(json.dumps(whose_turn_report.json_report(s), ensure_ascii=False, indent=2))
        return
    whose_turn_report.text_report(s)


class Scan:
    """report が 1 回の走査で集めて判定した事実。--json（json_report）と文の報告（text_report）は同じ値から組む。
    自分の番か・誰のスレッドかなどの見出しの外の値（日数・役割・URL・数）は、ここで構造に組んでから出す
    （docs/standards/machine-readable-values.md の決まり 1）。"""

    @classmethod
    def run(cls, a):
        repo = (
            a.repo
            or gh(
                "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"
            ).strip()
        )
        owner, name = repo.split("/", 1)
        me = a.login or gh("api", "user", "--jq", ".login").strip()
        now = dt.datetime.now(dt.timezone.utc)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            prs_f = pool.submit(fetch_prs, owner, name)
            issues_f = pool.submit(fetch_issues, owner, name)
            prs, issues = prs_f.result(), issues_f.result()
        # 判定に入る前に一度だけ落とす。読む側が 1 箇所でも生データを見ると、そこだけ下書きが混ざる
        for p in prs:
            whose_turn_signals.drop_pending(p)
        return cls(a, repo, me, now, prs, issues)

    def __init__(self, a, repo, me, now, prs, issues):
        self.a, self.repo, self.me, self.now, self.prs, self.issues = a, repo, me, now, prs, issues
        self.limits = []
        self.limited = set()  # 走査の上限に当たった PR の番号（--json の limited。判定が取りこぼしの上に立っている）
        self.balls = {}  # (who, pr number) -> (段, いつから)
        pr_waits = self._judge_prs()
        issue_waits = self._judge_issues()
        self.limits += fill_reactions(pr_waits + issue_waits)
        self.limits = [w for w in self.limits if w]
        self._count_scope()
        self.by_number = {p["number"]: p for p in prs}
        # 逃がした先は issue とは限らない。open な PR も行き先として引ける形にする
        self.targets = {x["number"]: x for x in issues + prs}
        self.people = sorted({w for w, _ in self.balls}, key=str) if a.all else [me]
        # メンションは古い順。ここで一度並べ、絞った部分集合も同じ順のまま使う
        self.waits_all = sorted(pr_waits + issue_waits, key=lambda w: w[1]["since"])
        self.waits = self.waits_all if a.all else [w for w in self.waits_all if whose_turn_posts.same_login(w[0], me)]
        self.asg = [i for i in issues if me in assigned_people(i)]
        self._blind_spots()

    def _judge_prs(self):
        """PR ごとに、走査の上限・人ごとの段・返していないメンションを集める。戻り値は PR のメンション [(誰, 情報, PR)]。"""
        pr_waits = []  # (who, info, pr)
        for p in self.prs:
            hit = [w for w in whose_turn_posts.limits_of_pr(p) if w]
            # 履歴（timelineItems）は上限の行に出さない（totalCount が使えない）が、ターンの判定はレビュー依頼などの出来事で
            # 決まるので、last: 100 で 100 件ちょうど取れたら古い方が切れている恐れがあるとして limited に入れる
            if hit or whose_turn_posts.timeline_cut(p):
                self.limited.add(p["number"])
            self.limits += hit
            # draft の PR は、最後に draft へ戻した時でレビュー依頼を数えるかが変わる（counted_requests）。履歴が切れていると
            # 戻した時も依頼の時も取りこぼしうるので、limited だけでなく limits（走査の上限に当たったものの一覧）にも出す
            if p["isDraft"] and whose_turn_posts.timeline_cut(p):
                self.limits.append(f"#{p['number']}: 履歴が {whose_turn_posts.TIMELINE_LAST} 件で切れている。最後に draft へ戻した時を取りこぼし、"
                                   "戻す前のレビュー依頼をレビュアーのターンに数えた恐れがある")
            for who, ball in whose_turn_tiers.pr_tiers(p).items():
                self.balls[(who, p["number"])] = ball
            pr_waits += [(who, info, p) for who, info in whose_turn_posts.pr_unanswered(p, [self.me, *whose_turn_posts.participants(p)]).items()]
        return pr_waits

    def _judge_issues(self):
        """issue ごとに、走査の上限と返していないメンションを集める。戻り値は issue のメンション [(誰, 情報, issue)]。"""
        issue_waits = []
        for i in self.issues:
            self.limits += whose_turn_posts.limits_of_issue(i)
            issue_waits += [
                (who, info, i) for who, info in whose_turn_posts.unanswered(whose_turn_posts.posts_of_issue(i), [self.me, *whose_turn_posts.participants(i)]).items()
            ]
        return issue_waits

    def _count_scope(self):
        # 担当未設定は Bot も担当に数える（Copilot に振った issue は担当の居る issue。/milestone-map の「Assigned to nobody」と
        # 同じ）。Bot だけが担当の issue は返答できる人が居らず、それも誰の一覧にも出ないので、別に数える。種別の取れない
        # GitHub では見分けられないので None
        issues = self.issues
        self.unassigned = sum(1 for i in issues if not assignee_nodes(i))
        self.bot_only = None if any(i.get("assigneeKindsUnknown") for i in issues) else \
            sum(1 for i in issues if assignee_nodes(i) and not assigned_people(i))

    def _blind_spots(self):
        """見ていないもの（not_seen）と、死角の確認（スキルの手順 5）が引く数（teams・unverified）。"""
        prs = self.prs
        # draft へ戻す前の Team 宛の依頼は数えない——死角の確認（スキルの手順 5）が Team の所属を引いて自分の番に足すため
        self.teams = sum(
            1
            for p in prs
            for r in p["reviewRequests"]["nodes"]
            if team_slug(r["requestedReviewer"]) in whose_turn_signals.counted_requests(p)
        )
        unverified = {}
        for who in self.people:
            for p in prs:
                n = len(whose_turn_posts.unverified_replies(p, who))
                if n:
                    unverified[p["number"]] = unverified.get(p["number"], 0) + n
        self.unverified = unverified
        self.not_seen = NOT_SEEN.format(
            kinds=(KINDS_NOT_SEEN if any(p.get("assigneeKindsUnknown") for p in prs) else "")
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

    def days(self, ts):
        return (self.now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).days

    def pr_rows(self, who):
        """(段, いつから, 番号) を段の順・古い順で。段は並びのキーで、印字はしない"""
        return sorted((t, since, n) for (w, n), (t, since) in self.balls.items() if w == who)

    def owed_threads(self):
        """返すターンがあるスレッド。[(誰, 番号, スレッド, 読む発言)] を人の順・番号の順で"""
        return [
            (who, n, t, last)
            for who in self.people
            for n in sorted(n for w, n in self.balls if w == who)
            for t, last in whose_turn_signals.turn_threads(self.by_number[n], who)
        ]

    def assigned_sorted(self):
        """担当 issue（me の分）を、担当になった時（無ければ作成）の古い順で。"""
        return sorted(self.asg, key=lambda i: whose_turn_posts.assigned_at(i, self.me) or i["createdAt"])


if __name__ == "__main__":
    main()