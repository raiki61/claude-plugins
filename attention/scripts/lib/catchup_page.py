"""/catchup の HTML の入力データ（--out のときに書き、--render が描く）を組む。PR・commit・範囲・ローカルのブランチごとの page_*。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import datetime as dt
import os
import re

from kit import localgit
import people
import catchup_html
import pagefile
import catchup_fetch
import catchup_events
import catchup_judge
import catchup_since
import catchup_body
import catchup_map
import catchup_threads
import catchup_local
import catchup_text


# 端末の報告（AI が読む文字の入力データ）と同じ取得から、雛形（attention/templates/catchup.html）が描く構造を組む。
# ここも事実だけで判断はしない。AI のフィールド（headline・where・turn・next・unseen・explain・figure）は別の JSON で
# 来て、catchup_html が 2 つを雛形に流し込む。形の正本は catchup_html.py の見本（SAMPLE_DATA）と仕様のセクション 5。


def page_base(kind, page, repo, head):
    return {"schema": catchup_html.SCHEMA, "kind": kind, "page": page, "repo": repo,
            "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "head": head, "anchor": "", "anchor_label": "", "mine": None, "events": [], "status": [],
            "links": {"closes": [], "stacked": [], "refs": []}, "unseen": [], "threads": [], "ci": [],
            "views": [], "scale": "", "local": ""}


def page_event(e, me):
    return {"when": catchup_events.hhmm(e["t"]), "min": int(e["t"].timestamp() // 60), "who": catchup_judge.me_or(e["who"], me),
            "kind": e["kind"], "cat": e["cat"], "sha": (e.get("oid") or "")[:7] if e["cat"] == catchup_events.PUSH else "",
            "text": catchup_events.excerpt(e["text"], 160)}


def page_turn(node, me, reasons):
    """ターンの札。閉じた件は誰のターンでもない（済み）。理由がなければ待ちで、誰を待っているかを添える。"""
    if node["state"] != "OPEN":
        return {"kind": "done", "label": "済み", "reasons": [],
                "detail": "merge 済み" if node["state"] == "MERGED" else "close 済み"}
    if not reasons:
        return {"kind": "wait", "label": "待ち", "reasons": [], "detail": catchup_judge.waiting_on(node, me)}
    return {"kind": "mine", "label": "自分の番", "reasons": reasons, "detail": ""}


APPROVAL_TONE = {"APPROVED": "ok", "REVIEW_REQUIRED": "warn", "CHANGES_REQUESTED": "warn"}
MERGE_TONE = {"MERGEABLE": "ok", "CONFLICTING": "bad"}


def _status_row(key, label, value, tone):
    return {"key": key, "label": label, "value": value, "tone": tone}


def page_status(node, me, red, running, green):
    """止めているものの行（GitHub のマージボックスと同じ並び）。tone は札の色: ok・warn・bad・mine・neutral。"""
    if node["__typename"] == "PullRequest":
        rows = _pr_status_rows(node, me, red, running, green)
    else:
        labels = [lb["name"] for lb in node.get("labels", {}).get("nodes", [])]
        rows = [_status_row("labels", "ラベル", ", ".join(labels), "neutral")] if labels else []
    assigned = people.logins(node)
    if any(a != me for a in assigned):
        rows.append(_status_row("assignees", "担当", ", ".join(catchup_judge.me_or(a, me) for a in assigned), "neutral"))
    return rows


def _pr_status_rows(node, me, red, running, green):
    unseen = catchup_threads.ci_unseen(node)
    decision, merge = node["reviewDecision"], node["mergeable"]
    rows = [
        _threads_row(node, me),
        _status_row("ci", "CI", catchup_threads.ci_summary(red, running, green, unseen),
                    "bad" if red else "warn" if running or unseen else "ok" if green else "neutral"),
        _status_row("approval", "承認", catchup_judge.approval(decision), APPROVAL_TONE.get(decision, "neutral")),
        _status_row("merge", "取り込み", catchup_judge.MERGEABLE.get(merge, str(merge)), MERGE_TONE.get(merge, "neutral")),
    ]
    base = [re.sub(r"^取り込み先: ", "", ln.strip()) for ln in catchup_since.base_lines(node, me)]
    if base:
        rows.append(_status_row("base", "取り込み先", " ／ ".join(base), "warn"))
    if catchup_judge.shows_candidates(node, me):
        rows.append(_status_row("suggested", "依頼先の候補", catchup_since.suggested_line(node).split(": ", 1)[-1], "neutral"))
    return rows


def _threads_row(node, me):
    unresolved = [t for t in node["reviewThreads"]["nodes"] if not t["isResolved"]]
    human = catchup_judge.unresolved_threads(node, me)
    mine = sum(1 for t in human if t["my_turn"])
    return _status_row("threads", "未解決の会話",
                       f"{len(unresolved)} 件（うち人が入っているもの {len(human)} 件）" + (f" · 自分が返すターン {mine} 件" if mine else ""),
                       "mine" if mine else "warn" if human else "ok")


def page_threads(node, me, url, by_path, read_lines, since_paths, full):
    """指摘（人が入っている未解決スレッド）。GitHub のスレッドと同じ形にする入力データ: 指摘の行を含む差分の抜粋
    （差分にない行なら head の前後の行）・私の最後の発言・相手の最後の発言・前回から file が変わったか。"""
    threads = catchup_judge.unresolved_threads(node, me)
    out = []
    for th in (threads if full else threads[:catchup_threads.THREAD_CAP]):
        c = th["last"]
        f = by_path.get(th["path"])
        ex = catchup_html.excerpt(f, th["line"], old=th["left"]) if f and th["line"] else None
        if ex is None and th["line"] and not th["left"] and read_lines:
            ex = catchup_html.context_excerpt(th["path"], read_lines(th["path"]), th["line"])
        mine = th.get("mine_last")
        out.append({
            "path": th["path"], "line": th["line"], "left": bool(th["left"]), "my_turn": th["my_turn"], "side_last": th["side_last"], "owes": th["owes"], "outdated": bool(th["outdated"]),
            "who": catchup_events.name_of(c["author"]), "when": catchup_events.hhmm(catchup_events.ts(c["createdAt"])),
            "quote": "\n".join(catchup_events.their_lines(c["body"])).strip(),
            "mine": {"when": catchup_events.hhmm(catchup_events.ts(mine["createdAt"])), "quote": catchup_events.excerpt(mine["body"], 300)} if mine else None,
            "href": c.get("url") or (f"{url}/files#{catchup_html.anchor(th['path'])}" if url else ""),
            "excerpt": ex, "changed": None if since_paths is None else th["path"] in since_paths})
    return out, max(0, len(threads) - len(out))


def since_diff_text(owner, name, node, since):
    """私の痕跡以降に作者側が触った file の差分（基準の commit から head まで）。ローカルに commit が有れば git、
    なければ GitHub の compare。取り込み（merge）が挟まると base 側の変更がその file に混ざりうる。"""
    if not since or since.get("outside") or since.get("rewritten") or not since.get("files"):
        return None
    base, head = since["base_oid"], node.get("headRefOid")
    paths = [p for _, p in since["files"]]
    top = catchup_fetch.local_range(owner, name, base, head)
    if top:
        return catchup_fetch.plain_diff(f"{base}..{head}", top, paths)
    text = catchup_fetch.gh_try("api", "-H", "Accept: application/vnd.github.diff", f"repos/{owner}/{name}/compare/{base}...{head}")
    return catchup_html.filter_diff(text, paths) if text else None


def pr_views(owner, name, node, since):
    """変更のセクションの見え方: 前回から（私の痕跡以降）と PR 全体。戻り値は (見え方の並び, 前回から変わった file の集合)。"""
    text = _whole_diff_text(owner, name, node)
    since_text = since_diff_text(owner, name, node, since)
    since_paths = [p for _, p in since["files"]] if since_text else []
    views = []
    if since_text and len(since_text) <= catchup_map.MAP_DIFF_CAP:
        views.append(_since_view(node, since, since_text, len(since_paths)))
    views.append(_whole_view(node, text, since_paths))
    # 指摘の「前回から変わったか」は差分の文字でなく file の一覧で決める（差分を取れなくても一覧はある）。
    # 基準を置けない（私の痕跡がない・窓の外・書き換え）なら分からないので None
    valid = since is not None and not since.get("outside") and not since.get("rewritten")
    return views, ({p for _, p in since["files"]} if valid else None)


def _whole_diff_text(owner, name, node):
    """PR 全体の差分。GitHub の Files changed と同じ base...head の文脈 3 行（ローカルに commit が有れば git、なければ
    gh pr diff）。取れなければ None。"""
    base, head = node.get("baseRefOid"), node.get("headRefOid")
    top = catchup_fetch.local_range(owner, name, base, head) if base and head else None
    text = catchup_fetch.plain_diff(f"{base}...{head}", top) if top else None
    return text if text is not None else catchup_fetch.gh_pr_diff(owner, name, node["number"])


def _since_view(node, since, text, n_files):
    """前回から（私の痕跡以降）の見え方。commit が 1 本なら、その commit を名指す。"""
    url = node["url"]
    authored = since.get("authored") or []
    one = authored[-1][:9] if len(authored) == 1 else ""
    label = one or f"{since['commits']} 本の commit"
    note = "基準は commit の日付で置いた近似。" if since["approx"] else ""
    if since["merges"]:
        note += f"取り込み {since['merges']} 本の分が混ざりうる"
    found = catchup_html.view("since", f"前回から（{label} · {n_files} files）", text, note=note,
                              url=f"{url}/commits/{authored[-1]}" if one
                              else f"{url}/files/{since['base_oid']}..{node.get('headRefOid')}")
    return {**found, "sha": one, "label": label}


def _whole_view(node, text, since_paths):
    """PR 全体の見え方。取れなかった・大きすぎる差分は、載せない訳だけを書く。"""
    label, url = f"PR 全体（{node['changedFiles']} files）", f"{node['url']}/files"
    if text is None:
        return catchup_html.view("all", label, "", url=url, note="差分を取れなかった（gh pr diff が失敗した）。")
    if len(text) > catchup_map.MAP_DIFF_CAP:
        return catchup_html.view("all", label, "", url=url,
                                 note=f"差分が {len(text)} 文字で大きいので載せない（上限 {catchup_map.MAP_DIFF_CAP}）。")
    return catchup_html.view("all", label, text, since_paths=since_paths)


def page_unseen(caps, unlinked, since, more_threads, ci_more, threads, ask):
    """「見ていないもの」（HTML の末尾）。端末の報告の同じセクションから、HTML では見えているもの（差分の全文・
    発言の全文の口）を除いた分。"""
    out = [catchup_text.cap_text(*cap) for cap in caps]
    out.append("GitHub の外（チャット・口頭・メール）でのやり取り")
    if threads:
        out.append("指摘のスレッドの途中の発言（自分と相手の最後の発言だけを出した）")
    if more_threads:
        out.append(f"指摘の残り {more_threads} 件（上限 {catchup_threads.THREAD_CAP} 件。--full で出る）")
    if ci_more:
        out.append(f"赤の残り {ci_more} 件のログ（上限 {catchup_threads.CI_RED_CAP} 件。--full で出る）")
    if since is not None:
        out.extend(catchup_since.since_unseen(since))
    if unlinked:
        out.append(f"GitHub の login に結び付いていない commit（名前: {', '.join(unlinked)}）が誰のものか")
    out.append("名指しのない発言が自分への問いかどうか"
               + ("（自分の件なので、最後の 1 件だけは入力データに出した）" if ask and ask.get("unaddressed") else ""))
    return out


def page_item(node, owner, name, me, ev, refs, unlinked, anchor, anchor_kind, caps, *, full, stacked, since,
              with_map, with_threads, ci, read_lines, local_text):
    """PR / issue の入力データ。ci は ci_failures の戻り値（取っていなければ None）。"""
    is_pr = node["__typename"] == "PullRequest"
    red, running, green = catchup_judge.check_state(node) if is_pr else ([], 0, 0)
    reasons, ask, _, _ = catchup_judge.turn_reasons(node, me, ev, red)
    head = _item_head(node, me, ev, reasons)
    base = page_base(head["kind"], f"{owner}-{name}/{node['number']}", f"{owner}/{name}", head)  # 時刻は、差分を取る前の物
    anchor_t = anchor["t"] if anchor else catchup_events.ts(node["createdAt"])
    views, since_paths = pr_views(owner, name, node, since) if is_pr and with_map else ([], None)
    threads, more_threads = page_threads(node, me, node["url"], _whole_files(views), read_lines, since_paths, full) \
        if is_pr and with_threads else ([], 0)
    failures, ci_more = ci if ci is not None else ([], 0)
    # 端末の報告と同じく、判定の上限の行は、取得の上限で切れた分の後ろに
    unseen = page_unseen(caps, unlinked, since, more_threads, ci_more, threads, ask)
    unseen[len(caps):len(caps)] = catchup_judge.judge_cap_lines(node, me)
    if stacked is None:
        unseen.append(f"このブランチを base にする PR（gh pr list --base {node.get('headRefName')} が失敗して読めなかった）")
    return {
        **base,
        "anchor": anchor_kind,
        "anchor_label": {"mine": "前回から", "handover": "渡されてから"}.get(anchor_kind, "作られてから"),
        "mine": page_event(anchor, me) if anchor else None,
        "events": [page_event(e, me) for e in ev if e["t"] > anchor_t],
        "status": page_status(node, me, red, running, green),
        "links": _item_links(node, stacked, refs),
        "views": views,
        "scale": catchup_map.scale_text(node, owner, name) if is_pr and with_map else "",
        "threads": threads,
        "ci": failures,
        "local": local_text or "",
        "unseen": unseen,
    }


def _item_head(node, me, ev, reasons):
    """PR / issue の見出し。"""
    head = {"kind": "pr" if node["__typename"] == "PullRequest" else "issue", "ref": f"#{node['number']}",
            "title": node["title"], "url": node["url"], "state": node["state"].lower(), "draft": bool(node.get("isDraft")),
            "author": catchup_judge.me_or(catchup_events.name_of(node["author"]), me), "role": catchup_judge.role_of(node, me, ev),
            "turn": page_turn(node, me, reasons),
            "files": node.get("changedFiles"), "additions": node.get("additions"), "deletions": node.get("deletions"),
            "notes": []}
    oid = catchup_fetch.head_oid(node)  # issue なら None
    # 差分の外のファイル（受け先の API の形など）を、描くときにこの版から読む
    return {**head, "oid": oid} if oid else head


def _item_links(node, stacked, refs):
    """閉じる issue・上に積む PR・参照。"""
    return {"closes": [{"number": i["number"], "state": i["state"].lower(), "title": i["title"]}
                       for i in catchup_body.closing_issues(node)],
            "stacked": [{"number": s["number"], "title": s["title"]} for s in (stacked or ())[:catchup_since.STACKED_SHOWN]],
            "refs": [{"when": catchup_events.hhmm(r["t"]), "text": r["text"]} for r in refs[-3:]]}


def _whole_files(views):
    """PR 全体の差分の file を path ごとに（見え方がなければ空）。"""
    whole = next((v for v in views if v["id"] == "all"), None)
    return {f["path"]: f for f in catchup_html.parse_diff(whole["text"])} if whole else {}


def files_view(vid, label, text, **kw):
    """差分 1 つの面。見出しは「<label>（<file の数> files）」"""
    return catchup_html.view(vid, f"{label}（{len(catchup_html.parse_diff(text))} files）", text, **kw)


def page_commit(oid, cwd=None):
    rev = localgit.commit_range(oid, cwd)
    short, author, date, subject = ((localgit.git("show", "-s", "--format=%h%n%an%n%ad%n%s", "--date=short", oid,
                                                   cwd=cwd) or "").split("\n") + ["", "", "", ""])[:4]
    slug, repo = catchup_fetch.local_slug(cwd)
    text = catchup_fetch.plain_diff(rev, cwd)
    head = catchup_fetch.local_head("commit", short, subject, author, [date])
    page = page_base("commit", f"{slug}/commit-{short}", repo, head)
    page["views"] = [files_view("all", "この commit", text)] if text else []
    page["unseen"] = list(catchup_local.COMMIT_UNSEEN)
    return page


def page_range(rev, cwd=None):
    a, b = rev.split("..", 1)
    sa, sb = a[:7], b[:7]
    n = len([ln for ln in (localgit.git("log", "--format=%h", rev, cwd=cwd) or "").splitlines() if ln.strip()])
    slug, repo = catchup_fetch.local_slug(cwd)
    text = catchup_fetch.plain_diff(rev, cwd)
    head = catchup_fetch.local_head("range", f"{sa}..{sb}", f"commit {n} 件")
    page = page_base("range", f"{slug}/range-{pagefile.safe_name(sa)}-{pagefile.safe_name(sb)}", repo, head)
    page["views"] = [files_view("all", "この範囲", text)] if text else []
    page["unseen"] = catchup_local.range_unseen(sa, sb)
    return page


def page_local(cwd=None, pre_lines=()):
    """PR も番号もないブランチ。未コミットの変更（追跡している file）と、既定ブランチより先の commit の差。
    pre_lines はブランチ名で切り替えた行で、ローカルのセクションの前に置く（PR の page_item と同じ並び）。"""
    cwd = cwd or localgit.repo_top() or os.getcwd()
    branch = localgit.current_branch(cwd) or ""
    slug, repo = catchup_fetch.local_slug(cwd)
    head = catchup_fetch.local_head("local", branch or "（detached）", f"今のブランチ {branch or '（detached）'}")
    page = page_base("local", f"{slug}/branch-{pagefile.safe_name(branch or 'detached')}", repo, head)
    views = []
    text = catchup_fetch.plain_diff(localgit.diff_base("HEAD", cwd), cwd)  # commit がまだなければ空のツリーと比べる（端末と同じ）
    if text:
        views.append(files_view("local", "未コミット", text,
                                note="追跡している file だけ。未追跡の新規 file はローカルのセクションのツリーに出る。"))
    base = localgit.default_branch_ref(cwd)
    mb = (localgit.git("merge-base", base, "HEAD", cwd=cwd) or "").strip() if base else ""
    ahead = catchup_fetch.plain_diff(f"{mb}..HEAD", cwd) if mb else ""
    if ahead:
        views.append(files_view("ahead", f"{base} より先", ahead))
    page["views"] = views
    page["local"] = "\n".join([ln.strip() for ln in pre_lines] + [catchup_local.render_local(why="this で呼んだので出す", cwd=cwd)])
    page["unseen"] = ["GitHub の PR / issue（今のブランチに PR がなく、名前にも番号がない。番号か URL を渡せば出る）",
                      "他のブランチ・他の worktree の状態"]
    return page
