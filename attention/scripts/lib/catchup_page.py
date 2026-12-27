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


def page_status(node, me, red, running, green):
    """止めているものの行（GitHub のマージボックスと同じ並び）。tone は札の色: ok・warn・bad・mine・neutral。"""
    out = []
    add = lambda key, label, value, tone: out.append({"key": key, "label": label, "value": value, "tone": tone})  # noqa: E731
    if node["__typename"] != "PullRequest":
        labels = [lb["name"] for lb in node.get("labels", {}).get("nodes", [])]
        if labels:
            add("labels", "ラベル", ", ".join(labels), "neutral")
    else:
        unresolved = [t for t in node["reviewThreads"]["nodes"] if not t["isResolved"]]
        human = catchup_judge.unresolved_threads(node, me)
        mine_n = sum(1 for t in human if t["my_turn"])
        add("threads", "未解決の会話", f"{len(unresolved)} 件（うち人が入っているもの {len(human)} 件）"
            + (f" · 自分が返すターン {mine_n} 件" if mine_n else ""),
            "mine" if mine_n else "warn" if human else "ok")
        unseen = catchup_threads.ci_unseen(node)
        add("ci", "CI", catchup_threads.ci_summary(red, running, green, unseen),
            "bad" if red else "warn" if running or unseen else "ok" if green else "neutral")
        decision = node["reviewDecision"]
        add("approval", "承認", catchup_judge.approval(decision),
            "ok" if decision == "APPROVED" else "warn" if decision in ("REVIEW_REQUIRED", "CHANGES_REQUESTED") else "neutral")
        merge = node["mergeable"]
        add("merge", "取り込み", catchup_judge.MERGEABLE.get(merge, str(merge)),
            "ok" if merge == "MERGEABLE" else "bad" if merge == "CONFLICTING" else "neutral")
        base = [ln.strip() for ln in catchup_since.base_lines(node, me)]
        if base:
            add("base", "取り込み先", " ／ ".join(re.sub(r"^取り込み先: ", "", ln) for ln in base), "warn")
        if catchup_judge.shows_candidates(node, me):
            add("suggested", "依頼先の候補", catchup_since.suggested_line(node).split(": ", 1)[-1], "neutral")
    others = [a for a in people.logins(node) if a != me]
    if others:
        add("assignees", "担当", ", ".join(catchup_judge.me_or(a, me) for a in people.logins(node)), "neutral")
    return out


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
    """変更のセクションの見え方: 前回から（私の痕跡以降）と PR 全体。PR 全体は GitHub の Files changed と同じ
    base...head の文脈 3 行（ローカルに commit が有れば git、なければ gh pr diff）。"""
    url = node["url"]
    base, head = node.get("baseRefOid"), node.get("headRefOid")
    top = catchup_fetch.local_range(owner, name, base, head) if base and head else None
    text = catchup_fetch.plain_diff(f"{base}...{head}", top) if top else None
    if text is None:
        text = catchup_fetch.gh_pr_diff(owner, name, node["number"])
    since_text = since_diff_text(owner, name, node, since)
    since_paths = [p for _, p in since["files"]] if since_text else []
    views = []
    if since_text and len(since_text) <= catchup_map.MAP_DIFF_CAP:
        authored = since.get("authored") or []
        one = authored[-1][:9] if len(authored) == 1 else ""
        label = one or f"{since['commits']} 本の commit"
        note = f"取り込み {since['merges']} 本の分が混ざりうる" if since["merges"] else ""
        if since["approx"]:
            note = "基準は commit の日付で置いた近似。" + note
        v = catchup_html.view("since", f"前回から（{label} · {len(since_paths)} files）", since_text,
                              url=f"{url}/commits/{authored[-1]}" if one else f"{url}/files/{since['base_oid']}..{head}",
                              note=note)
        v.update(sha=one, label=label)
        views.append(v)
    label = f"PR 全体（{node['changedFiles']} files）"
    if text is None or len(text) > catchup_map.MAP_DIFF_CAP:
        views.append(catchup_html.view("all", label, "", url=f"{url}/files",
                                       note="差分を取れなかった（gh pr diff が失敗した）。" if text is None
                                       else f"差分が {len(text)} 文字で大きいので載せない（上限 {catchup_map.MAP_DIFF_CAP}）。"))
    else:
        views.append(catchup_html.view("all", label, text, since_paths=since_paths))
    # 指摘の「前回から変わったか」は差分の文字でなく file の一覧で決める（差分を取れなくても一覧はある）。
    # 基準を置けない（私の痕跡がない・窓の外・書き換え）なら分からないので None
    valid = since is not None and not since.get("outside") and not since.get("rewritten")
    return views, ({p for _, p in since["files"]} if valid else None)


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
    head = {"kind": "pr" if is_pr else "issue", "ref": f"#{node['number']}", "title": node["title"], "url": node["url"],
            "state": node["state"].lower(), "draft": bool(node.get("isDraft")),
            "author": catchup_judge.me_or(catchup_events.name_of(node["author"]), me), "role": catchup_judge.role_of(node, me, ev),
            "turn": page_turn(node, me, reasons),
            "files": node.get("changedFiles"), "additions": node.get("additions"), "deletions": node.get("deletions"),
            "notes": []}
    if is_pr and catchup_fetch.head_oid(node):
        head["oid"] = catchup_fetch.head_oid(node)  # 差分の外のファイル（受け先の API の形など）を、描くときにこの版から読む
    page = page_base(head["kind"], f"{owner}-{name}/{node['number']}", f"{owner}/{name}", head)
    anchor_t = anchor["t"] if anchor else catchup_events.ts(node["createdAt"])
    page["anchor"] = anchor_kind
    page["anchor_label"] = {"mine": "前回から", "handover": "渡されてから"}.get(anchor_kind, "作られてから")
    if anchor:
        page["mine"] = page_event(anchor, me)
    page["events"] = [page_event(e, me) for e in ev if e["t"] > anchor_t]
    page["status"] = page_status(node, me, red, running, green)
    linked = catchup_body.closing_issues(node)
    page["links"] = {"closes": [{"number": i["number"], "state": i["state"].lower(), "title": i["title"]} for i in linked],
                     "stacked": [{"number": s["number"], "title": s["title"]} for s in (stacked or ())[:catchup_since.STACKED_SHOWN]],
                     "refs": [{"when": catchup_events.hhmm(r["t"]), "text": r["text"]} for r in refs[-3:]]}
    more_threads = 0
    if is_pr and with_map:
        page["views"], since_paths = pr_views(owner, name, node, since)
        page["scale"] = catchup_map.scale_text(node, owner, name)
    else:
        since_paths = None
    if is_pr and with_threads:
        all_view = next((v for v in page["views"] if v["id"] == "all"), None)
        by_path = {f["path"]: f for f in catchup_html.parse_diff(all_view["text"])} if all_view else {}
        page["threads"], more_threads = page_threads(node, me, node["url"], by_path, read_lines, since_paths, full)
    ci_more = 0
    if ci is not None:
        page["ci"], ci_more = ci
    page["local"] = local_text or ""
    page["unseen"] = page_unseen(caps, unlinked, since, more_threads, ci_more, page["threads"], ask)
    # 端末の報告と同じく、上限で切れた分の後ろに
    page["unseen"][len(caps):len(caps)] = catchup_judge.judge_cap_lines(node, me)
    if stacked is None:
        page["unseen"].append(f"このブランチを base にする PR（gh pr list --base {node.get('headRefName')} が失敗して読めなかった）")
    return page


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
