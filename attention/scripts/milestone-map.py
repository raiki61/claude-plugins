#!/usr/bin/env python3
"""1 つのリポジトリの open のマイルストーン全部を、GitHub の今の状態のまま 1 枚の HTML の地図にする。

〈目的〉/whose-turn（自分の番の PR の全件）と /catchup（1 件）に並ぶ、マイルストーン全体を見る口。正本は GitHub の
マイルストーン・issue・blocked by で、ここはそれを読むだけで書き換えない。GitHub から取った事実だけを描き、推定・見込み
（AI の推論やモンテカルロの日付）は載せない（持ち主 2026-11-04「推論とか予想はあとでできるよね」）。

〈母集団〉open のマイルストーン全部と、その open の issue（blocked by と、閉じる予定の open の PR）と、マイルストーンの
付いていない open の issue（右の端の「No milestone」の枠に、マイルストーン 1 本と同じ形で置く）。

〈渡す日付〉GitHub の issue には期日のフィールドがない。--dates に「issue の番号 → 日付」の JSON を渡すと、マイルストーンの付いて
いない issue のうち日付のあるものを、日付ごとの「No milestone」の枠にしてその日の列に置く（マイルストーンのある issue は
マイルストーンの期日で置き、渡した日付は使わない）。日付をどこから取るか（Projects の日付のフィールドなど）はこのスクリプトの外の
固有の部品が決める。Projects の日付のフィールドから取る部品は scripts/project-dates.py。

〈図〉左から右へ期日の列が並ぶ（期日なしは右の端）。issue 1 件を番号と題名のカード 1 枚にし、マイルストーン 1 本を、
その issue を包む薄い枠 1 つにする。枠は期日の列に置き、空いた所へ詰める（クリティカルパスのある枠を先に上へ置く）。
枠は開け閉めできる。列の中は依存の順番で、線のあるカードは止めている側ほど左の段に置き、鎖を横 1 本に並べる。線の
ないカードはその下に格子で並べ、地図に線が 1 本でもあれば、そのうち灰のカードを枠ごとに畳む（押すと開く）。カードの色を GitHub の
事実で分ける:
  - 赤: Blocked（open の blocked by を 1 件以上持つ。相手がどこに居ても）
  - 緑: Linked PR（この issue を閉じる予定の open の PR がある。GitHub の closedByPullRequestsReferences）
  - 灰: それ以外
  赤と緑の両方に当たる issue は赤にする（止まっている方を先に見せる）。

〈線〉open の issue の blocked by のうち、相手もこの地図に載っている（このリポジトリの open のマイルストーンの open の
issue）ものを、カードからカードへの矢印にする（向きは「止めている側 → 待つ側」）。待つ側の issue より左の列へ止めている側を
寄せ、同じ期日の列の中では止めている側を左の段に置くので、矢印は右へ向かう（輪の中の線だけは向きを揃えられない）。
同じマイルストーンの中の線も引く。閉じた枠の issue の線は、枠の帯のうちその issue の列の端から引く（帯が列をまたいでも、線を右向きに保つため）。相手が
地図に載っていない blocked by（別のリポジトリ・閉じた issue・閉じたマイルストーン）は線にせず、カードを赤くして、
カードの説明（マウスを載せると出る）に相手の番号を書く。
線が増えても読めるように、3 つの手を打つ（持ち主 2026-11-04「blockedby とかがひかれていくと、線がすごいことになる」）:
  - 描く線を推移的に削る（Graphviz の tred と同じ考え。lib/milestone_graph.py の reduce_edges）。A → C は、ほかの線で A → … → C と辿れるなら描かない。
    輪の中の線は削らない。見出しの数には blocked by の件数と描いた線の本数を並べ、削った線はカードを光らせたときだけ点線で出す。
  - ふだんはクリティカルパス（紫の太線）と期日の逆転（橙の破線）だけを濃く、ほかの線を灰の細線で薄く描く。カードに載せる・
    Tab で送ると、そのカードから辿れる前後の鎖（止めている側も待つ側も、遠い先まで）だけを濃く出し、ほかを沈める。押すと
    その形で留め、もう一度押すか Esc か地図の空いた所を押すと戻す。
  - 線の端のカードを、交わりが減る順に並べる（Sugiyama の方法の重心。lib/milestone_graph.py の card_order）。同じ材料なら毎回同じ並びで、ページと同じ置き方で
    数えた交差の目安は前の版の並びより増えない。

〈粒度〉ページの上の切り替え（M のキー）で、マイルストーン 1 本を 1 つの塊にした引きの地図にする。マイルストーンをまたぐ
blocked by を、マイルストーンの組ごとに 1 本へ束ねて件数を添え（削る前の全部の線で数える。lib/milestone_graph.py の milestone_level）、issue の
クリティカルパスが通るマイルストーンを紫で縁取る。引きの地図のクリティカルパスは issue の鎖をマイルストーンに写したもので、
組の線で測り直さない（組の線は輪になりやすく、issue の鎖とずれるため）。塊を押すと issue の粒度に戻ってその枠を開く。

〈誰が〉実質の担当を、issue の担当者（GitHub の assignee）と、その issue を閉じる PR を出した人とする（担当者のフィールドに
入っていなくても、PR の本文に closes を書いて進めている人は担当と同じ。持ち主 2026-11-04）。open の issue は閉じる予定の
open の PR、閉じた issue は閉じた PR（GitHub の最後の ClosedEvent の closer）の作者を見る。PR でなく手で閉じた issue は、
担当者が居なければ閉じる操作をした人を担当とする。カードに頭文字の丸で出し、担当者のフィールドに居ない人は点線の丸にする。上の
人の一覧で人を押すと、その人のカードだけを光らせる。

〈期間〉ページの上で期間（既定は今日までの 14 日）を選ぶと、その間に閉じた issue（closedAt）と作られた issue
（createdAt）を数え、日ごとの棒と、残りの数の線で描く。残りの数は「今そのマイルストーンにある issue のうち、その日に
作られていて、まだ閉じていなかったもの」の数（マイルストーンを移した・外した日は GitHub の timeline を読まないと分からない
ので数えない）。期間の中で閉じた issue は、枠の中に薄いカードで残し、期間の中で作られた open の issue には「New」を付ける。
日付はローカルの時刻の日付で切る。

〈クリティカルパス〉線をつないだ鎖のうち、issue の件数がいちばん多い鎖。issue ごとの所要日数は GitHub にないので、
日数でなく件数で測る。線が 1 本もなければない（ページには何も出さない）。輪の中の線は鎖から外し、ページに輪を 1 行出す。
削る前の全部の線で測る（いちばん長い鎖の隣どうしの線は削られないので、描いた線の上にそのまま乗る）。
"""

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import pathlib
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import atomic  # noqa: E402 — 書きかけを残さない書き方。/catchup と共用
import pagefile  # noqa: E402 — ページの置き場・埋める JSON・file 名の字。/catchup・/reflect と共用
import vscode_view  # noqa: E402 — 描いたページを VS Code で開く口。/catchup・/reflect と共用
import milestone_graph  # noqa: E402 — 線・輪・クリティカルパス・列と段・交差を減らす並び
import milestone_page  # noqa: E402 — 1 枚の HTML のページ（見出しとスクリプトへ渡す材料）
# 担当者・Linked PR の作者・閉じた人の事実は /whose-turn・/catchup と共用。誰が進めているか（doers）の規則だけをここに置く
from people import ASSIGNEES_FIRST, LEGACY_ASSIGNEES, closer_of, linked_prs, logins  # noqa: E402
from ghcli import gh  # noqa: E402 — gh を呼ぶ共通部。/whose-turn・/catchup と共用
from ghpage import fetch_all, stop_on_errors, truncated  # noqa: E402 — 全ページの取得と上限の行。/whose-turn と共用

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "templates" / "milestone-map.html"

BLOCKED_FIRST = 50  # 1 件の issue の blocked by を取る数。GitHub の上限（種類ごとに 50 件）と同じ
# 1 件の issue を閉じる予定の PR を取る数。色は open のものが 1 件あるかだけで決まるが、作者は「誰が進めているか」に入るので、
# 超えたら上限の行に出す（取れなかった PR の作者は入らない）
PR_FIRST = 10
# 1 件の issue の担当者を取る数（GitHub の assignee の上限と同じ）。断片は people.py のものを使う。「誰が進めているか」は
# Bot も数えるので種別は取らず（logins）、assignedActors のない GitHub でも落ちない種別なしの断片にする
WHO_FIRST = ASSIGNEES_FIRST


NOT_SEEN = f"""\
見ていないもの:
  - issue の本文やコメントにだけ書かれた依存（blocked by になっていないもの）。線は blocked by だけから引く
  - 別のリポジトリとの依存の線。blocked by の相手が別のリポジトリならカードを赤くするだけで線は引かない。
    別のリポジトリから止められている向き（blocking）は相手のリポジトリを読まないので見ていない
  - GitHub の外（口頭・チャット・文書）で決めた順番と、マイルストーンの説明文に書かれた順番
  - Projects のフィールドの中身（Start Date・Target Date・見積もりなど）。トークンに read:project がなくても走るよう、
    このスクリプトは取りに行かない（日付は --dates で外から渡せる）
  - 閉じたマイルストーンと、その issue
  - 見込み（いつ終わりそうか）と、AI の推定した依存。まだ載せない
  - issue がマイルストーンへ足された日・移された日（timeline を読まない）。期間の数は作られた日と閉じた日だけで数える
  - マイルストーンの付いていない閉じた issue のうち、閉じた日が {milestone_page.SINCE_DAYS} 日より前のもの（期間の数には効かない。
    選べる期間は {milestone_page.SINCE_DAYS} 日まで）
  - 本文で issue を閉じると書いていない PR（GitHub が issue に結び付けていない PR は、緑に数えない）"""

MILESTONES_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    milestones(states: OPEN, first: 50, after: $cursor, orderBy: {field: DUE_DATE, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes { number title url dueOn closedIssues: issues(states: CLOSED) { totalCount } }
    }
  }
}"""

OPEN_FIELDS = f"""
          number title url createdAt
          {LEGACY_ASSIGNEES}
          blockedBy(first: {BLOCKED_FIRST}) {{ totalCount nodes {{
            number url state repository {{ nameWithOwner }} }} }}
          closedByPullRequestsReferences(first: {PR_FIRST}, includeClosedPrs: false) {{
            totalCount nodes {{ number url state author {{ login }} }} }}"""
CLOSED_FIELDS = (f"number title url createdAt closedAt stateReason {LEGACY_ASSIGNEES} "
                 "timelineItems(last: 1, itemTypes: [CLOSED_EVENT]) { nodes { ... on ClosedEvent { "
                 "actor { __typename login } closer { ... on PullRequest { author { login } } } } } }")

OPEN_ISSUES_QUERY = f"""
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    milestone(number: $number) {{
      issues(states: OPEN, first: 50, after: $cursor) {{
        pageInfo {{ hasNextPage endCursor }}
        nodes {{{OPEN_FIELDS}
        }}
      }}
    }}
  }}
}}"""

CLOSED_ISSUES_QUERY = f"""
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {{
  repository(owner: $owner, name: $name) {{
    milestone(number: $number) {{
      issues(states: CLOSED, first: 100, after: $cursor) {{
        pageInfo {{ hasNextPage endCursor }}
        nodes {{ {CLOSED_FIELDS} }}
      }}
    }}
  }}
}}"""

# マイルストーンの付いていない issue は検索（no:milestone）で取る。GraphQL の issues の filterBy の milestoneNumber に
# "none" を渡しても 0 件が返るため（2026-11-04 に guided-resolver で、検索では 19 件・filterBy では 0 件だった）。
# 検索は 1 つの問いに 1000 件までしか返さないので、それを超えたら上限の行に出す。
SEARCH_FIRST = 50
def search_query(fields):
    """検索（search）で issue を 1 ページずつ取る問い合わせ。open と閉じたもので、取る中身（fields）だけが違う。"""
    return f"""
query($q: String!, $cursor: String) {{
  search(type: ISSUE, query: $q, first: {SEARCH_FIRST}, after: $cursor) {{
    issueCount
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ ... on Issue {{ {fields} }} }}
  }}
}}"""


LOOSE_OPEN_QUERY, LOOSE_CLOSED_QUERY = search_query(OPEN_FIELDS), search_query(CLOSED_FIELDS)

COUNT_QUERY = """
query($q: String!) {
  search(type: ISSUE, query: $q, first: 0) { issueCount }
}"""


def search_all(query, q):
    """検索の全ページ。戻り値は {"totalCount": 検索に当たった数, "nodes": 取れた issue}（truncated に渡せる形）。"""
    nodes, cursor = [], None
    while True:
        args = ["api", "graphql", "-f", "query=" + query, "-f", "q=" + q] + (["-f", "cursor=" + cursor] if cursor else [])
        conn = stop_on_errors(json.loads(gh(*args)))["data"]["search"]
        nodes += [n for n in conn["nodes"] if n]
        if not conn["pageInfo"]["hasNextPage"]:
            # 検索の途中で issue が直されると、同じ issue が 2 ページに出ることがある。番号で 1 件にする
            return {"totalCount": conn["issueCount"], "nodes": list({n["number"]: n for n in nodes}.values())}
        cursor = conn["pageInfo"]["endCursor"]


# ---- 取得 ------------------------------------------------------------------


def fetch(owner, name, today):
    """母集団の生の材料。戻り値は (マイルストーンの並び, マイルストーンの付いていない issue をマイルストーンと同じ形にしたもの)。"""
    milestones = fetch_all(MILESTONES_QUERY, owner, name, "milestones")

    def one(m):
        m["openIssues"] = fetch_all(OPEN_ISSUES_QUERY, owner, name, "milestone.issues",
                                    variables=(f"number={m['number']}",))
        m["closedIssueList"] = fetch_all(CLOSED_ISSUES_QUERY, owner, name, "milestone.issues",
                                         variables=(f"number={m['number']}",))
        return m

    # 4 本まで並べる（マイルストーンが 30 本で 1 本ずつだと遅い。GitHub の二次の上限に当たらない数）
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        milestones = list(pool.map(one, milestones))
    base = f"repo:{owner}/{name} is:issue no:milestone sort:created-asc"  # 並びを決めて、ページの間で順が揺れないように
    closed_all = stop_on_errors(json.loads(gh("api", "graphql", "-f", "query=" + COUNT_QUERY,
                                              "-f", "q=" + base + " is:closed")))["data"]["search"]["issueCount"]
    opened = search_all(LOOSE_OPEN_QUERY, base + " is:open")
    since = today - dt.timedelta(days=milestone_page.SINCE_DAYS)
    closed = search_all(LOOSE_CLOSED_QUERY, f"{base} is:closed closed:>={since}")
    loose = {"openIssues": opened["nodes"], "closedIssueList": closed["nodes"], "closedIssues": {"totalCount": closed_all},
             "limits": [truncated(opened, "マイルストーンの付いていない open の issue（検索）", "No milestone"),
                        truncated(closed, f"マイルストーンの付いていない、{milestone_page.SINCE_DAYS} 日の中で閉じた issue（検索）", "No milestone")]}
    return milestones, loose


# ---- 事実を組む（純粋関数。tests/milestone-map-suite.py が規則を pin する） ----------------


def due_date(m):
    """期日。GitHub の dueOn の UTC の日付（時刻の部分は見ない）。"""
    return dt.date.fromisoformat(m["dueOn"][:10]) if m.get("dueOn") else None


def local_day(ts):
    """GitHub の時刻（UTC の ISO 8601）を、ローカルの時刻の日付 YYYY-MM-DD にする。期間をローカルの日付で切るため。"""
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().date().isoformat() if ts else None


def doers(who, others):
    """その issue を進めている人（実質の担当）。担当者（Assignees）に、閉じる PR を出した人と手で閉じた人（others）を
    足したもので、担当者が先、足した人は担当者に居ない人だけを後ろに並べる。持ち主 2026-11-04「PRをやってclosesに
    入れた人も実質担当じゃないかな」。open の issue は open の Linked PR の作者、閉じた issue は closer_of の人を足す。
    人の一覧の数・人を押したときに光らせるカード・「Assigned to nobody」（これが空の open の issue）は全部これで決まり、
    ページの JS は数え直さない（規則を 1 か所に置き、この試験で止めるため）。"""
    return list(who) + [w for w in others if w and w not in who]


def done_row(i):
    """閉じた issue 1 件の、期間の数に使う事実。by と how は閉じた人と閉じ方（closer_of）。"""
    by, how = closer_of(i)
    who = logins(i)
    return {"number": i["number"], "title": i["title"], "url": i["url"], "made": local_day(i["createdAt"]),
            "shut": local_day(i["closedAt"]), "who": who, "by": by, "how": how, "doers": doers(who, [by])}


def issue_row(i, repo):
    """カード 1 枚分の事実。state は blocked（赤）・pr（緑）・idle（灰）。"""
    blockers = []
    for b in i["blockedBy"]["nodes"]:
        if b["state"] != "OPEN":
            continue
        other = (b.get("repository") or {}).get("nameWithOwner")
        blockers.append({"number": b["number"], "url": b["url"],
                         "repo": other if (other or "").casefold() != repo.casefold() else None})
    pr_of = linked_prs(i)   # 消えたアカウントは作者が None
    prs = [n for n, _ in pr_of]
    pr_by = sorted({w for _, w in pr_of} - {None})
    state = "blocked" if blockers else "pr" if prs else "idle"
    who = logins(i)
    return {"number": i["number"], "title": i["title"], "url": i["url"], "state": state, "blocked_by": blockers, "prs": prs,
            "pr_by": pr_by, "pr_of": pr_of, "who": who, "doers": doers(who, pr_by), "made": local_day(i["createdAt"])}


def order_key(m):
    return (m["due"] is None, m["due"] or "", bool(m.get("none")), m["number"])


def loose_frames(loose, dates, repo):
    """マイルストーンの付いていない issue を、マイルストーンと同じ形の枠にする。dates（issue の番号 → 日付）にある issue は
    日付ごとの枠（その日を期日として置く）に、ない issue は期日なしの枠 1 つに入れる。日付の枠は open の issue のある日だけ作り、
    閉じた issue は、同じ日付の枠があればそこへ、なければ期日なしの枠へ入れる（閉じた issue だけの枠を古い日付の列に並べないため）。
    番号は 0（期日なし）と負の数（日付の枠）。
    閉じた数は、日付の枠は取った閉じた issue の数、期日なしの枠は残り（全部の閉じた数から日付の枠の分を引いた数）。"""
    if not loose or not (loose["openIssues"] or loose["closedIssueList"]):
        return []
    dates = dates or {}
    url = f"https://github.com/{repo}/issues?q=is%3Aissue%20is%3Aopen%20no%3Amilestone"
    groups = {}
    group = lambda d: groups.setdefault(d, {"openIssues": [], "closedIssueList": []})  # noqa: E731
    for i in loose["openIssues"]:
        group(dates.get(i["number"]))["openIssues"].append(i)
    for i in loose["closedIssueList"]:
        d = dates.get(i["number"])
        group(d if d in groups else None)["closedIssueList"].append(i)
    out, dated = [], 0
    for k, d in enumerate(sorted(x for x in groups if x), 1):
        g = groups[d]
        dated += len(g["closedIssueList"])
        out.append({"number": -k, "title": "No milestone", "dueOn": d.isoformat(), "none": True, "url": url, **g,
                    "closedIssues": {"totalCount": len(g["closedIssueList"])}})
    if None in groups:
        out.append({"number": 0, "title": "No milestone", "dueOn": None, "none": True, "url": url, **groups[None],
                    "closedIssues": {"totalCount": max(0, loose["closedIssues"]["totalCount"] - dated)}})
    return out


def read_dates(text):
    """--dates の JSON（{"issue の番号": "YYYY-MM-DD"}）を {番号: date} にする。形が違えば ValueError。"""
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("--dates の JSON は {\"issue の番号\": \"YYYY-MM-DD\"} の形にする")
    if any(v is not None and not isinstance(v, str) for v in raw.values()):
        raise ValueError("--dates の日付は \"YYYY-MM-DD\" の文字で書く")
    return {int(k): dt.date.fromisoformat(v) for k, v in raw.items() if v}


def build(raw, loose, repo, today, now=None, dates=None):
    """取得した生の材料から、ページに描く事実を組む。loose はマイルストーンの付いていない issue（fetch の 2 つ目。
    なければ None）で、loose_frames が「No milestone」の枠にする。dates は --dates の日付（read_dates）。"""
    limits, ms = list((loose or {}).get("limits") or []), []
    raw = list(raw) + loose_frames(loose, dates, repo)
    for m in raw:
        due = due_date(m)
        issues = []
        for i in m["openIssues"]:
            limits.append(truncated(i["blockedBy"], "blocked by", f"#{i['number']}"))
            limits.append(truncated(i["assignees"], "Assignees", f"#{i['number']}"))
            limits.append(truncated(i["closedByPullRequestsReferences"], "Linked PR", f"#{i['number']}"))
            issues.append(issue_row(i, repo))
        rank = {"blocked": 0, "pr": 1, "idle": 2}
        issues.sort(key=lambda i: (rank[i["state"]], i["number"]))
        ms.append({"number": m["number"], "title": m["title"], "url": m["url"], "none": bool(m.get("none")),
                   "due": due.isoformat() if due else None,
                   "overdue_days": (today - due).days if due and due < today else 0,
                   "open": len(issues), "closed": m["closedIssues"]["totalCount"], "issues": issues,
                   "done": sorted((done_row(i) for i in m["closedIssueList"]), key=lambda i: (i["shut"], i["number"]))})
        limits.extend(truncated(i["assignees"], "Assignees", f"#{i['number']}") for i in m["closedIssueList"])
    ms.sort(key=order_key)
    edges = milestone_graph.edges_of(ms)
    crit = milestone_graph.critical_path(edges)   # 鎖は削る前の全部の線で測る（削っても鎖の線は残るが、測り方を今のままにする）
    drawn = milestone_graph.reduce_edges(edges)
    count = {s: sum(1 for m in ms for i in m["issues"] if i["state"] == s) for s in ("blocked", "pr", "idle")}
    return {
        "repo": repo, "url": f"https://github.com/{repo}/milestones",
        "taken_at": (now or dt.datetime.now().astimezone()).isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "scope": {"milestones": sum(1 for m in ms if not m["none"]), "open_issues": sum(m["open"] for m in ms), **count,
                  "edges": len(edges), "drawn": len(drawn), "no_milestone_issues": sum(m["open"] for m in ms if m["none"])},
        "milestones": ms, "edges": edges, "drawn": drawn, "critical": crit, "limits": [x for x in limits if x],
    }


# ---- 保存先と画面に出す 1 行 ------------------------------------------------------------


def repo_dir(repo, root=None):
    """保存先。/catchup の保存先（~/.cache/attention/catchup）と並べて ~/.cache/attention/milestone-map に置く。"""
    root = pathlib.Path(root) if root else pagefile.cache_dir("milestone-map")
    return root / pagefile.safe_name(repo.replace("/", "-"))


def summary_line(data):
    s = data["scope"]
    path = data["critical"]["path"]
    crit = (f"クリティカルパス {len(path)} 件" if path else
            "クリティカルパスなし（blocked by の線が 0 本）" if not s["edges"] else "クリティカルパスなし（線は循環だけ）")
    left = s["edges"] - s["drawn"]
    lines = f"blocked by {s['edges']} 件（線 {s['drawn']} 本" + (f"。ほかの線で辿れる {left} 件は描かない）" if left else "）")
    return (f"マイルストーン {s['milestones']} 本・issue {s['open_issues']} 件（Blocked {s['blocked']}・"
            f"Linked PR {s['pr']}・それ以外 {s['idle']}）・{lines}・{crit}")


# ---- 入口 ------------------------------------------------------------------------


def parser():
    ap = argparse.ArgumentParser(description=__doc__ + "\n" + NOT_SEEN,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help="OWNER/NAME（省略時はカレントリポジトリ）")
    ap.add_argument("--today", type=dt.date.fromisoformat, help="今日の日付 YYYY-MM-DD（試験と見直しの再現のため。既定は今日）")
    ap.add_argument("--dates", metavar="FILE", help="マイルストーンの付いていない issue の日付の JSON"
                    "（{\"issue の番号\": \"YYYY-MM-DD\"}。- なら標準入力）。例: --dates <(scripts/project-dates.py --field 'Target Date')")
    return ap


def main(argv=None, env=None, root=None):
    a = parser().parse_args(argv)
    dates = None
    if a.dates:   # GitHub に問う前に読む（形が違えば、取得を待たずに止める）
        try:
            dates = read_dates(sys.stdin.read() if a.dates == "-" else pathlib.Path(a.dates).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"milestone-map: --dates を読めなかった: {e}", file=sys.stderr)
            return 2
    # 正式の名前（大文字小文字）に揃える。blocked by の相手のリポジトリを自リポジトリと照合するため
    repo = gh("repo", "view", *([a.repo] if a.repo else []), "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    owner, name = repo.split("/", 1)
    today = a.today or dt.date.today()
    raw, loose = fetch(owner, name, today)
    data = build(raw, loose, repo, today, dates=dates)
    page = repo_dir(repo, root) / "map.html"
    atomic.write_text(page, milestone_page.build_html(TEMPLATE.read_text(encoding="utf-8"), data))
    print("\n".join([str(page), summary_line(data), vscode_view.open_in_vscode(page, env)]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
