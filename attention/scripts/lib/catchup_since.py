"""/catchup の「積まれている先」と「私の痕跡以降」。取り込み先と上に積む PR・依頼先の候補・私の痕跡以降の commit と
変わった file を集めて、報告の行にする。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import concurrent.futures
import json

from kit import localgit
import catchup_fetch
import catchup_events
import catchup_judge


# どれも機械は事実だけ出す。取り込み先が既定ブランチでないこと、そのブランチに開いている PR、GitHub が
# 提案する依頼先、基準の commit より後に作者側が触った file。判断（積み直すか・誰に頼むか・どこを
# 読み直すか）は読む人か AI の側。

STACKED_SHOWN = 3        # 「上に積む」で名前を出す数。gh pr list は +1 件取って「他にもある」を言う
BASE_PRS_SHOWN = 3       # 取り込み先のブランチの PR を出す数（GraphQL は新しい方から 5 件と総数を取る）
SINCE_COMMIT_CAP = 20    # gh 経路で file を取る commit の上限（新しい方から）
SINCE_FILE_CAP = 20      # 変わった file を並べる行数の上限
GH_FILES_CAP = 300       # gh api の commits/{sha} が返す files の上限。ちょうど届いたら切れている
# gh api の files[].status を git の 1 文字に寄せる。ない値は頭文字（大文字）で出す
STATUS_LETTER = {"modified": "M", "added": "A", "removed": "D", "renamed": "R", "copied": "C",
                 "changed": "T", "unchanged": "U"}
COMMIT_FILES_JQ = ".files[]|[.status,.filename]|@tsv"
# suggestedReviewers の根拠 (isCommenter, isAuthor) → 添える語
SUGGESTED_WHY = {(True, True): "発言あり・commit 者", (True, False): "この PR に発言あり",
                 (False, True): "変更 file の commit 者", (False, False): ""}


def base_lines(node, me):
    """取り込み先が既定ブランチでない PR の、そのブランチとブランチの PR の行。既定と同じなら空。既定が分からなければ
    （baseRepository がない）比べられないので空。fork からの同名のブランチの PR（isCrossRepository）は
    そのブランチの PR ではない。GraphQL は古い順なので新しい 5 件を取り、新しい順に並べる（長寿のブランチは同名の
    PR を何十件も持つ——最古の 5 件では今 open のものが窓に入らない。実測: release ブランチで 748 件）。"""
    base, default = node.get("baseRefName"), catchup_fetch.default_branch(node)
    if not base or not default or base == default:
        return []
    ref = node.get("baseRef")
    if ref is None:
        # ブランチが消えているので、そのブランチの PR は分からない（「ない」とは言えない）
        return [f"  取り込み先: {base}（ブランチは消えている）"]
    out = [f"  取り込み先: {base}（既定 {default} ではない）"]
    assoc = ref.get("associatedPullRequests") or {}
    fetched = assoc.get("nodes") or []
    prs = [p for p in reversed(fetched) if not p.get("isCrossRepository")][:BASE_PRS_SHOWN]
    total = assoc.get("totalCount") or len(fetched)
    for p in prs:
        out.append(f"  そのブランチの PR: #{p['number']} {p['state'].lower()}・{catchup_judge.approval(p.get('reviewDecision'))}"
                   f"・作者 {catchup_judge.me_or(catchup_events.name_of(p.get('author')), me)}")
    see = f"gh pr list --head {base} --state all で見る"
    if not prs:
        out.append("  そのブランチの PR: ない" if not total else
                   f"  そのブランチの PR: 新しい {len(fetched)} 件は fork の同名のブランチの分（全 {total} 件。{see}）")
    elif total > len(prs):
        out.append(f"  （そのブランチの PR は他に {total - len(prs)} 件。fork の分も含む。{see}）")
    return out


def suggested_line(node):
    """GitHub が提案する依頼先（suggestedReviewers）と、提案の根拠。決めるのは私で、機械は選ばない。"""
    names = []
    for sg in node.get("suggestedReviewers") or []:
        why = SUGGESTED_WHY[(bool(sg.get("isCommenter")), bool(sg.get("isAuthor")))]
        names.append(catchup_events.name_of(sg.get("reviewer")) + (f"（{why}）" if why else ""))
    if not names:
        return "  依頼先の候補（GitHub の提案）: なし"
    return "  依頼先の候補（GitHub の提案。決めるのは自分）: " + "、".join(names)


def commit_window(node):
    """allCommits の nodes（古い→新しい）と総数。last:100 なので、古い PR では nodes が総数より少ない。"""
    cs = node.get("allCommits") or {}
    nodes = [c["commit"] for c in cs.get("nodes", [])]
    return nodes, cs.get("totalCount") or len(nodes)


def since_base(anchor, node):
    """「私の痕跡以降」の基準の commit。(oid, 近似か) か None。痕跡が commit を指していれば（レビュー・
    スレッドの最初の発言・push）それを厳密に使う。本文コメントとスレッドへの返信には commit がないので、
    その時刻以前の最新の commit で置く（近似。rebase や merge で前後していればずれる）。発言が取った
    commit の全部より前なら基準を置けない。"""
    if anchor.get("oid"):
        return anchor["oid"], False
    before = [c for c in commit_window(node)[0] if catchup_events.ts(c["committedDate"]) <= anchor["t"]]
    if not before:
        return None
    return before[-1]["oid"], True


def since_commits(node, base_oid):
    """基準より後ろの commit を allCommits の並び（古い→新しい）で切る。戻り値は (作者側の oid の列,
    取り込みの数, 基準が nodes にないか)。parents が 2 つ以上の commit は取り込み（base の merge 等）で、
    file を取ると base 側の変更が全部混ざるので数だけ数える。基準が nodes にないのは、履歴が書き換えられた
    （rebase / amend）か、窓（last:100）より古いか——どちらかは呼び手が総数で見分ける。"""
    cs, _ = commit_window(node)
    idx = next((i for i, c in enumerate(cs) if c["oid"] == base_oid), None)
    if idx is None:
        return [], 0, True
    after = cs[idx + 1:]
    authored = [c["oid"] for c in after if (c.get("parents") or {}).get("totalCount", 1) < 2]
    return authored, len(after) - len(authored), False


def latest_status(rows):
    """[(status の 1 文字, path)] を古い→新しいの順で重ね、path ごとに最後の status。並びは path 順。
    ローカルの git 経路と gh 経路が同じ合成を通る。"""
    files = {path: st for st, path in rows}
    return sorted(((st, path) for path, st in files.items()), key=lambda r: r[1])


def since_files_git(owner, name, base, head):
    """経路 1（ローカル）。基準と head の commit を持っていれば、作者側の commit（first-parent の非 merge）が
    触った file を git log 1 回で。持っていなければ None（gh 経路へ）。"""
    top = catchup_fetch.local_range(owner, name, base, head)
    if not top:
        return None
    out = localgit.git("-c", "core.quotePath=false", "log", "--first-parent", "--no-merges",
                        "--format=", "--name-status", f"{base}..{head}", cwd=top)
    if out is None:
        return None
    rows = [(r.split("\t")[0][:1], r.split("\t")[-1]) for r in out.splitlines() if "\t" in r and r[:1]]
    return latest_status(reversed(rows))  # log は新しい→古い


def gh_file_rows(text):
    """gh api commits/{sha} の TSV（status \t path）を [(status の 1 文字, path)] に。"""
    return [(STATUS_LETTER.get(r[0], r[0][:1].upper()), r[-1])
            for r in (row.split("\t") for row in text.splitlines() if "\t" in row)]


def since_files_gh(oids, get):
    """経路 2（gh）。commit ごとに get(sha)（gh api commits/{sha} の TSV。取れなければ None）を並列で呼び、
    file を合成する。戻り値は ([(status, path)], 300 件で切れた commit が有るか, 取れなかった commit の数)。
    oids は古い→新しい。"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(len(oids), SINCE_COMMIT_CAP))) as ex:
        texts = list(ex.map(get, oids))
    rows, cap300, failed = [], False, 0
    for text in texts:
        if text is None:
            failed += 1
            continue
        got = gh_file_rows(text)
        cap300 = cap300 or len(got) >= GH_FILES_CAP
        rows.extend(got)
    return latest_status(rows), cap300, failed


def collect_since(node, anchor, get_git, get_gh):
    """「私の痕跡以降に変わった file」の入力データ。anchor は私の痕跡（find_anchor の mine）。get_git(base, head)
    はローカルの経路（なければ None）、get_gh(sha) は gh の経路（1 commit の TSV か None）——検査で差し替える口。
    基準を置けなければ None。戻り値の dict は render_since と since_unseen が読む。"""
    nodes, total = commit_window(node)
    truncated = total > len(nodes)
    since = {"base": None, "approx": False, "rewritten": False, "outside": False,
             "window": (len(nodes), total), "commits": 0, "merges": 0, "skipped": 0, "files": [],
             "cap300": False, "failed": 0}
    found = since_base(anchor, node)
    if not found:
        if not truncated:
            return None  # 発言が最初の commit より前——全 file が対象で、入力データとして役に立たない
        since["outside"] = True  # 窓の中に基準を置けない。古い側に有るかは取っていない
        return since
    base, approx = found
    since.update(base=base[:7], base_oid=base, approx=approx)
    authored, merges, missing = since_commits(node, base)
    if missing:
        # 窓が切れていれば「取っていない」と「書き換え」を見分けられない。切れていなければ書き換え
        since["outside" if truncated else "rewritten"] = True
        return since
    since.update(commits=len(authored), merges=merges, authored=authored)
    if not authored:
        return since
    files = get_git(base, node.get("headRefOid"))
    if files is None:
        wanted = authored[-SINCE_COMMIT_CAP:]
        since["skipped"] = len(authored) - len(wanted)
        files, since["cap300"], since["failed"] = since_files_gh(wanted, get_gh)
    since["files"] = files
    return since


def render_since(since):
    """「私の痕跡以降に変わった file」のセクション。基準が窓の外か履歴になければ、その 1 行だけ。"""
    out = []
    w = out.append
    if since["outside"] or since["rewritten"]:
        w("## 自分の痕跡以降に変わった file")
        got, total = since["window"]
        if since["outside"]:
            w(f"  基準（{since['base'] or '自分の痕跡の時点'}）は取った新しい {got} 本より前（commit {total} 本中）。"
              "履歴の書き換えかどうかは分からず、古い方の commit は見ていない")
        else:
            w(f"  基準の commit {since['base']} は今の head の履歴にない（履歴が書き換えられた）。"
              "git range-diff で見る")
        return out
    files = since["files"]
    w(f"## 自分の痕跡以降に変わった file — {len(files)} 件（作者側の commit {since['commits']} 本。"
      f"取り込み {since['merges']} 本の分は含めない）"
      + ("（基準は commit の日付で置いた近似）" if since["approx"] else ""))
    out.extend(f"  {st}  {path}" for st, path in files[:SINCE_FILE_CAP])
    if len(files) > SINCE_FILE_CAP:
        w(f"  …ほか {len(files) - SINCE_FILE_CAP} file")
    if not files:
        w("  なし" + (f"（取り込み {since['merges']} 本だけ）" if since["merges"] else ""))
    if since["failed"]:
        w(f"  （commit {since['failed']} 本の file は取れなかった。gh api が失敗した）")
    return out


def since_unseen(since):
    """「見ていないもの」に足す行（先頭の「  - 」は呼び手が付ける）。窓の外・書き換えはセクションの行が言う。"""
    out = []
    if since["outside"] or since["rewritten"]:
        return out
    if since["approx"]:
        out.append("変わった file の基準は commit の日付で置いた近似。rebase や merge で前後していれば数件ずれる")
    if since["skipped"]:
        out.append(f"自分の痕跡以降の古い方の commit {since['skipped']} 本の file（上限 {SINCE_COMMIT_CAP} 本）")
    if since["cap300"]:
        out.append(f"1 commit の file が {GH_FILES_CAP} 件で切れている")
    return out


def fetch_stacked(owner, name, node):
    """このブランチを base にする open PR（積まれている先）。fork の PR と既定ブランチ自身では探さない——
    fork のブランチは base リポジトリの --base になく、既定ブランチを base にする PR は全部になる。gh が失敗すれば None（「積まれた PR はない」の () と分ける）。"""
    if catchup_fetch.fork_of(node, owner, name) is not None or node.get("headRefName") == catchup_fetch.default_branch(node):
        return ()
    got = catchup_fetch.gh_try("pr", "list", "-R", f"{owner}/{name}", "--base", node["headRefName"],
                 "--state", "open", "--limit", str(STACKED_SHOWN + 1), "--json", "number,title")
    return None if got is None else tuple(json.loads(got))
