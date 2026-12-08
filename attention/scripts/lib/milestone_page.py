"""/milestone-map の 1 枚の HTML のページ。見出しの HTML（body_html）と、ページのスクリプトへ渡す材料（view）を組み、
雛形（templates/milestone-map.html）の差し込み口に入れる（build_html）。

材料は milestone-map.py の build が組んだ事実で、列・段・並びの計算は milestone_graph.py に任せる。
"""

import html

import milestone_graph
import pagefile

BODY_SLOT = "<!--__BODY__-->"
TITLE_SLOT = "<title>milestone-map</title>"
DATA_SLOT = "/*__DATA__*/null"

SINCE_DAYS = 400  # ページで選べる期間の上限（日）。milestone-map.py は、マイルストーンの付いていない閉じた issue をこの日数だけ取る


def esc(s):
    return html.escape(str(s))


def md(iso, year):
    """期日の書き方。今年なら月-日だけ、別の年なら年から書く。"""
    return iso[5:] if iso[:4] == str(year) else iso


def card_title(i):
    """カードにマウスを載せると出る説明。"""
    lines = [f"#{i['number']} {i['title']}"]
    if i["blocked_by"]:
        lines.append("Blocked by: " + "・".join((b["repo"] + "#" if b["repo"] else "#") + str(b["number"])
                                               for b in i["blocked_by"]))
    if i["prs"]:
        lines.append("PR: " + "・".join(f"#{p}" for p in i["prs"]) + (f"（{'・'.join(i['pr_by'])}）" if i["pr_by"] else ""))
    if i["who"]:
        lines.append("Assignee: " + "・".join(i["who"]))
    lines.append("作られた日: " + i["made"])
    return "\n".join(lines)


def late_edges(data):
    """止めている側のマイルストーンの期日が、待つ側の期日より後ろの線（期日の逆転）。"""
    where = {i["number"]: m for m in data["milestones"] for i in m["issues"]}
    out = []
    for a, b in data["edges"]:
        if milestone_graph.is_late(where[a]["due"], where[b]["due"]):
            out.append([a, b])
    return out


def view(data):
    """ページのスクリプトへ渡す材料。どの列に置くかはここで決め、画面の上の座標はスクリプトが決める
    （枠の開け閉めで置き直すため）。字はスクリプトが textContent で入れるので、ここではエスケープしない。"""
    col, rank, heads, width = milestone_graph.columns(data)
    due_col = {d: c for c, d in heads.items()}
    rows, keys, _ = milestone_graph.card_order(data, col, rank, due_col)
    year, today = int(data["today"][:4]), data["today"]
    path = data["critical"]["path"]
    on_path = set(path)
    cols = [{"label": ("Due " + md(heads[c], year)) if heads.get(c) else "No due date" if c in heads else "",
             "late": bool(heads.get(c) and heads[c] < today)} for c in range(width)]
    past = [c for c, d in heads.items() if d and d < today]
    ms = [{"n": m["number"], "title": m["title"], "url": m["url"], "col": due_col[m["due"]], "none": m["none"],
           "key": keys.get(m["number"]),
           "due": (("渡した日付 " if m["none"] else "Due ") + md(m["due"], year)) if m["due"] else "No due date",
           "overdue": m["overdue_days"],
           "open": m["open"], "closed": m["closed"],
           "count": {s: sum(1 for i in m["issues"] if i["state"] == s) for s in ("blocked", "pr", "idle")},
           "issues": [{"n": i["number"], "title": i["title"], "url": i["url"], "state": i["state"],
                       "col": col[i["number"]], "rank": rank[i["number"]], "row": rows.get(i["number"]),
                       "crit": i["number"] in on_path, "blockers": len(i["blocked_by"]),
                       "prs": i["prs"], "prBy": i["pr_by"], "prOf": i["pr_of"], "who": i["who"], "doers": i["doers"], "made": i["made"],
                       "tip": card_title(i)}
                      for i in m["issues"]],
           "done": [{"n": i["number"], "title": i["title"], "url": i["url"], "made": i["made"], "shut": i["shut"],
                     "who": i["who"], "by": i["by"], "how": i["how"], "doers": i["doers"]} for i in m["done"]]}
          for m in data["milestones"]]
    return {"columns": cols, "today": {"at": max(past) + 1 if past else 0, "label": "今日 " + md(today, year), "day": today},
            "milestones": ms, "edges": data["drawn"], "implied": [e for e in data["edges"] if e not in data["drawn"]],
            "path": [list(e) for e in zip(path, path[1:])], "late": late_edges(data), "mlevel": milestone_graph.milestone_level(data),
            "since_days": SINCE_DAYS}


def edges_note(s):
    """blocked by の件数と描いた線の本数の違いの説明（見出しの数に載せると出る）。"""
    left = s["edges"] - s["drawn"]
    return ("地図に載った issue どうしの blocked by の件数と、描いた線の本数。"
            + (f"ほかの線で辿れる {left} 件は線にしない（カードにホバーすると点線で出る）" if left else "全部を線にした"))


def body_html(data):
    s = data["scope"]
    path = data["critical"]["path"]
    repo = esc(data["repo"])
    out = ['<header class="top"><div class="hrow">',
           f'<h1>マイルストーンの地図 <a class="repo" href="{esc(data["url"])}">{repo}</a></h1>',
           '<ul class="chips">'
           f'<li><b>{s["milestones"]}</b> マイルストーン</li><li><b>{s["open_issues"]}</b> issue</li>'
           f'<li class="blocked"><i></i>Blocked <b>{s["blocked"]}</b></li>'
           f'<li class="pr"><i></i>Linked PR <b>{s["pr"]}</b></li>'
           f'<li class="idle"><i></i>それ以外 <b>{s["idle"]}</b></li>'
           f'<li title="{esc(edges_note(s))}">blocked by <b>{s["edges"]}</b> 件・線 <b>{s["drawn"]}</b> 本</li></ul></div>',
           f'<p class="meta">{esc(data["taken_at"])} に GitHub から取った事実だけを描いている（推定・見込みは載せない）。'
           + (f'マイルストーンの付いていない open の issue {s["no_milestone_issues"]} 件は、右の端の「No milestone」の枠に置いた。'
              if s["no_milestone_issues"] else "") + "</p>"]
    if path:
        out.append(f'<p class="path ipath"><span class="label crit">クリティカルパス {len(path)} 件</span> ' + '<span class="arrow">→</span>'.join(
            f'<a href="https://github.com/{repo}/issues/{n}" data-n="{n}">#{n}</a>' for n in path) + "</p>")
        title = {m["number"]: m["title"] for m in data["milestones"]}
        out.append('<p class="path mpath" hidden><span class="label crit">マイルストーンの粒度</span> ' + '<span class="arrow">→</span>'.join(
            f'<button type="button" class="mstep" data-m="{st["m"]}" title="{esc(title[st["m"]])}">{esc(title[st["m"]])}'
            f' <small>{len(st["issues"])} 件</small></button>' for st in milestone_graph.milestone_level(data)["path"]) + "</p>")
    if data["critical"]["cycles"]:
        out.append('<p class="path bad">循環している blocked by（クリティカルパスから外した）: ' + "、".join(
            " → ".join(f"#{n}" for n in c) for c in data["critical"]["cycles"]) + "</p>")
    if data["limits"]:
        out.append('<p class="path bad">取得の上限に当たった: ' + esc("・".join(data["limits"])) + "</p>")
    out.append("</header>")
    out.append('<section id="pulse" aria-label="期間の動きと、誰が進めているか"></section>')
    out.append('<div class="bar">'
               '<input id="q" type="search" placeholder="番号か題名で探す" aria-label="番号か題名で探す">'
               '<span id="hits" class="muted"></span>'
               '<span class="keys"><span><i class="ln crit"></i>クリティカルパス</span>'
               '<span><i class="ln late"></i>Blocking の期日が Blocked より後ろ</span>'
               '<span><i class="ln"></i>Blocking → Blocked（矢印の向き）</span>'
               '<span class="hint">カードにホバー・クリックすると前後の鎖だけを濃く出す（Esc で戻す）</span></span>'
               '<span class="seg level" role="group" aria-label="粒度">'
               '<button type="button" data-level="issue" class="on" aria-pressed="true" title="issue 1 件をカード 1 枚にする（M のキーで切り替え）">issue</button>'
               '<button type="button" data-level="milestone" aria-pressed="false" title="マイルストーン 1 本を 1 つにまとめ、マイルストーンをまたぐ blocked by を束ねる（M のキーで切り替え）">マイルストーン</button></span>'
               '<span class="tools"><button type="button" data-act="open">全部開く</button>'
               '<button type="button" data-act="close">全部閉じる</button>'
               '<button type="button" data-act="out" title="縮小">−</button>'
               '<button type="button" data-act="in" title="拡大">＋</button>'
               '<button type="button" data-act="fit">全体</button>'
               '<button type="button" data-act="one">等倍</button></span></div>')
    out.append('<div id="view" tabindex="0" aria-label="マイルストーンの地図。ホイールかドラッグか矢印のキーで動かし、Ctrl とホイールで拡大・縮小する">'
               '<div id="world"></div></div>')
    return "\n".join(out)


def build_html(template, data):
    for slot in (BODY_SLOT, TITLE_SLOT, DATA_SLOT):
        if slot not in template:
            raise ValueError(f"雛形に差し込み口 {slot} がない")
    head, tail = template.split(BODY_SLOT, 1)
    title = f"<title>{esc('マイルストーンの地図 ' + data['repo'])}</title>"
    return (head.replace(TITLE_SLOT, title, 1) + body_html(data)
            + tail.replace(DATA_SLOT, pagefile.script_json(view(data)), 1))

