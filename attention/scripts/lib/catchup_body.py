"""/catchup の本文の入力データ。作者の本文と閉じる issue の本文の冒頭、本文が指す issue・PR の冒頭。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import json

from ghtext import refs
import catchup_fetch


def closing_issues(node):
    """PR が閉じる issue。issue なら空。"""
    if node["__typename"] != "PullRequest":
        return []
    return node.get("closingIssuesReferences", {}).get("nodes", [])


# 作者の本文と、閉じる issue の本文の冒頭。PR でも issue でも、焦点に関係なく末尾の先頭に出す——
# 件名（型の 1 段落目）と「説明」の入力データで、どの呼び方でも要る。行は 1 文字も変えない。

BODY_CAP = 60          # 本文を出す行数の上限（--full で外れる）
ISSUE_HEAD_LINES = 12  # 閉じる issue・本文が指す番号の本文の冒頭を出す行数
ISSUE_CAP = 3          # 冒頭を出す閉じる issue の数
BODY_REF_CAP = 3       # 本文が # で指す番号のうち、冒頭を出す数


def body_refs(body, self_number, exclude):
    """本文が # で指す番号（出た順・重複なし）。自分と閉じる issue は除く。拾い方（URL の fragment や
    word#12、コード・引用の中は番号にしない）は lib/ghtext.py の refs。"""
    return [n for n in refs(body) if n != self_number and n not in exclude]


def fetch_ref(owner, name, num):
    """本文が指す番号の題名と本文。REST の issues は PR も返す（pull_request キーで見分ける）。
    取れなければ None——入力データはなくても本体の報告は成り立つ。"""
    out = catchup_fetch.gh_try("api", f"repos/{owner}/{name}/issues/{num}")
    if not out:
        return None
    try:
        d = json.loads(out)
    except ValueError:
        return None
    return {"number": num, "title": d.get("title") or "", "body": d.get("body") or "",
            "kind": "PR" if d.get("pull_request") else "issue",
            "state": (d.get("state") or "").lower()}


def body_rows(body):
    """本文の行。改行コードを揃え、末尾の空行だけ落とす。引用も HTML コメントも残す——
    作者が置いたものは作者の言葉で、落とすと本文の形が変わる。"""
    rows = (body or "").replace("\r\n", "\n").split("\n")
    while rows and not rows[-1].strip():
        rows.pop()
    return rows


def body_head(title, note, body, full, more):
    """閉じる issue・本文が指す番号の本文の冒頭（見出し・`| ` の行・続きの口）。note は括弧の先頭に添える語。"""
    rows = body_rows(body)
    head = rows if full else rows[:ISSUE_HEAD_LINES]
    out = [f"  === {title}（{note}" + (f"本文の冒頭 {len(head)} 行／{len(rows)} 行）" if rows else "本文なし）")]
    out += ["  | " + ln for ln in head]
    if len(head) < len(rows):
        out.append(f"  （続きは --full か {more} で見る）")
    return out


def render_body(node, full, get_ref=None):
    """get_ref は番号 → fetch_ref の戻り値（検査用の差し替え口。None なら本文が指す番号は引かない）。"""
    is_pr = node["__typename"] == "PullRequest"
    linked = closing_issues(node)
    numbers = body_refs(node.get("body"), node["number"], {i["number"] for i in linked}) if get_ref else []
    return "\n".join([
        "## 本文（入力データ。作者の言葉。件名と「説明」はここと地図の先頭コメントから書く）" if is_pr
        else "## 本文（入力データ。作者の言葉。件名はここから書く）",
        "  `| ` の後ろは 1 文字も変えていない。写すときはそのまま使う",
        *_own_body_lines(node.get("body"), "PR" if is_pr else "issue", full),
        *_closing_lines(linked, full),
        *_referred_lines(numbers, full, get_ref),
    ])


def _own_body_lines(body, kind, full):
    """作者の本文。"""
    rows = body_rows(body)
    if not rows:
        return [f"  === {kind} の本文: （本文なし）"]
    shown = rows if full else rows[:BODY_CAP]
    out = [f"  === {kind} の本文（{len(rows)} 行）", *("  | " + ln for ln in shown)]
    if len(shown) < len(rows):
        out.append(f"  （本文はあと {len(rows) - len(shown)} 行。--full か gh {kind.lower()} view で見る）")
    return out


def _closing_lines(linked, full):
    """閉じる issue の本文の冒頭。"""
    out = []
    for i in (linked if full else linked[:ISSUE_CAP]):
        out += body_head(f"閉じる issue #{i['number']} {i['title']}", "", i.get("body"), full, f"gh issue view {i['number']}")
    if not full and len(linked) > ISSUE_CAP:
        out.append(f"  （閉じる issue は他に {len(linked) - ISSUE_CAP} 件。--full で全部）")
    return out


def _referred_lines(numbers, full, get_ref):
    """本文が指す番号の本文の冒頭。"""
    out = []
    for n in (numbers if full else numbers[:BODY_REF_CAP]):
        out += _referred_head(n, get_ref(n), full)
    if not full and len(numbers) > BODY_REF_CAP:
        out.append(f"  （本文が指す番号は他に {len(numbers) - BODY_REF_CAP} 件。--full で全部）")
    return out


def _referred_head(n, ref, full):
    if not ref:
        return [f"  === 本文が指す #{n}: 取れなかった（gh issue view {n} で見る）"]
    return body_head(f"本文が指す {ref['kind']} #{n} {ref['title']}", f"{ref['state']}。", ref["body"], full,
                     f"gh {'pr' if ref['kind'] == 'PR' else 'issue'} view {n}")
