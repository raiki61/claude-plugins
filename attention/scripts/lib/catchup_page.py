"""/catchup の HTML の入力データ（--out のときに書き、--render が描く）を組む。PR・commit・範囲・ローカルのブランチごとの page_*。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Optional

from kit import extcmd, localgit
import ghnode
from ghnode import Repo
import changemap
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
from catchup_code import ReadLines
from catchup_diff import DiffFile
from catchup_events import Moment
from catchup_judge import Ask, OpenThread
from catchup_node import Node, PullRequest
from catchup_since import Since
from catchup_text import Report

if TYPE_CHECKING:
    from catchup_pagetypes import (AnchorKind, CiFailure, Head, Links, Page, PageEvent, PageKind, PageThread, Status, StatusKey,
                                   Tone, Turn, View, ViewId)


# 端末の報告（AI が読む文字の入力データ）と同じ取得から、雛形（attention/templates/catchup.html）が描く構造を組む。
# ここも事実だけで判断はしない。AI のフィールド（headline・where・turn・next・unseen・explain・figure）は別の JSON で
# 来て、catchup_html が 2 つを雛形に流し込む。形の正本は catchup_html.py の見本（SAMPLE_DATA）と仕様のセクション 5。


def page_base(kind: PageKind, page: str, repo: str, head: Head) -> Page:
    return {"schema": catchup_html.SCHEMA, "kind": kind, "page": page, "repo": repo,
            "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "head": head, "anchor": "", "anchor_label": "", "mine": None, "events": [], "status": [],
            "links": {"closes": [], "stacked": [], "refs": []}, "unseen": [], "threads": [], "ci": [],
            "views": [], "scale": "", "local": ""}


def page_event(e: Moment, me: str) -> PageEvent:
    return {"when": catchup_events.hhmm(e.t), "min": int(e.t.timestamp() // 60), "who": catchup_judge.me_or(e.who, me),
            "kind": e.kind, "cat": e.cat, "sha": (e.oid or "")[:7] if e.cat == catchup_events.PUSH else "",
            "text": catchup_events.excerpt(e.text, 160)}


def page_turn(node: Node, me: str, reasons: list[str]) -> Turn:
    """ターンの札。閉じた件は誰のターンでもない（済み）。理由がなければ待ちで、誰を待っているかを添える。"""
    if node.state != "OPEN":
        return {"kind": "done", "label": "済み", "reasons": [],
                "detail": "merge 済み" if node.state == "MERGED" else "close 済み"}
    if not reasons:
        return {"kind": "wait", "label": "待ち", "reasons": [], "detail": catchup_judge.waiting_on(node, me)}
    return {"kind": "mine", "label": "自分の番", "reasons": reasons, "detail": ""}


APPROVAL_TONE: dict[str, Tone] = {"APPROVED": "ok", "REVIEW_REQUIRED": "warn", "CHANGES_REQUESTED": "warn"}
MERGE_TONE: dict[str, Tone] = {"MERGEABLE": "ok", "CONFLICTING": "bad"}


def _status_row(key: StatusKey, label: str, value: str, tone: Tone) -> Status:
    return {"key": key, "label": label, "value": value, "tone": tone}


def page_status(node: Node, me: str, red: Sequence[ghnode.Check], running: int, green: int) -> list[Status]:
    """止めているものの行（GitHub のマージボックスと同じ並び）。tone は札の色: ok・warn・bad・mine・neutral。"""
    if isinstance(node, PullRequest):
        rows = _pr_status_rows(node, me, red, running, green)
    else:
        rows = [_status_row("labels", "ラベル", ", ".join(node.labels), "neutral")] if node.labels else []
    assigned = people.logins(node)
    if any(a != me for a in assigned):
        rows.append(_status_row("assignees", "担当", ", ".join(catchup_judge.me_or(a, me) for a in assigned), "neutral"))
    return rows


def _pr_status_rows(node: PullRequest, me: str, red: Sequence[ghnode.Check], running: int, green: int) -> list[Status]:
    unseen = catchup_threads.ci_unseen(node)
    rows = [
        _threads_row(node, me),
        _status_row("ci", "CI", catchup_threads.ci_summary(red, running, green, unseen),
                    "bad" if red else "warn" if running or unseen else "ok" if green else "neutral"),
        _status_row("approval", "承認", catchup_judge.approval(node.decision), APPROVAL_TONE.get(node.decision or "", "neutral")),
        _status_row("merge", "取り込み", catchup_judge.MERGEABLE.get(node.mergeable, node.mergeable),
                    MERGE_TONE.get(node.mergeable, "neutral")),
    ]
    base = [ln.strip().removeprefix("取り込み先: ") for ln in catchup_since.base_lines(node, me)]
    if base:
        rows.append(_status_row("base", "取り込み先", " ／ ".join(base), "warn"))
    if catchup_judge.shows_candidates(node, me):
        rows.append(_status_row("suggested", "依頼先の候補", catchup_since.suggested_names(node), "neutral"))
    return rows


def _threads_row(node: PullRequest, me: str) -> Status:
    unresolved = [t for t in node.threads.nodes if not t.resolved]
    human = catchup_judge.unresolved_threads(node, me)
    mine = sum(1 for t in human if t.my_turn)
    return _status_row("threads", "未解決の会話",
                       f"{len(unresolved)} 件（うち人が入っているもの {len(human)} 件）" + (f" · 自分が返すターン {mine} 件" if mine else ""),
                       "mine" if mine else "warn" if human else "ok")


def page_threads(threads: Iterable[OpenThread], url: str, by_path: Mapping[str, DiffFile], read_lines: Optional[ReadLines],
                 since_paths: Optional[Collection[str]]) -> list[PageThread]:
    """指摘（人が入っている未解決スレッド）。GitHub のスレッドと同じ形にする入力データ: 指摘の行を含む差分の抜粋
    （差分にない行なら head の前後の行）・私の最後の発言・相手の最後の発言・前回から file が変わったか。"""
    return [{
        "path": th.thread.path, "line": th.thread.line, "left": th.thread.left, "my_turn": th.my_turn, "side_last": th.side_last,
        "owes": th.owes, "outdated": th.thread.outdated,
        "who": catchup_events.name_of(th.last.author), "when": catchup_events.hhmm(catchup_events.ts(th.last.at)),
        "quote": "\n".join(catchup_events.their_lines(th.last.body)).strip(),
        "mine": {"when": catchup_events.hhmm(catchup_events.ts(th.mine.at)),
                 "quote": catchup_events.excerpt(th.mine.body, 300)} if th.mine else None,
        "href": th.last.url or (f"{url}/files#{catchup_html.anchor(th.thread.path)}" if url else ""),
        "excerpt": _thread_excerpt(th.thread, by_path.get(th.thread.path), read_lines),
        "changed": None if since_paths is None else th.thread.path in since_paths,
    } for th in threads]


def _thread_excerpt(th: ghnode.Thread, f: Optional[DiffFile], read_lines: Optional[ReadLines]) -> Optional[str]:
    """指摘の行を含む差分の抜粋。差分にない行なら head の前後の行。どちらも作れなければ None。"""
    if not th.line:
        return None
    found = catchup_html.excerpt(f, th.line, old=th.left) if f else None
    if found is not None or th.left or not read_lines:
        return found
    return catchup_html.context_excerpt(th.path, read_lines(th.path), th.line)


def since_diff_text(repo: Repo, node: PullRequest, since: Optional[Since]) -> Optional[str]:
    """私の痕跡以降に作者側が触った file の差分（基準の commit から head まで）。ローカルに commit が有れば git、
    なければ GitHub の compare。取り込み（merge）が挟まると base 側の変更がその file に混ざりうる。"""
    if not since or not since.files or not since.base:
        return None
    base, head = since.base, node.ends.head
    paths = [p for _, p in since.files]
    top = catchup_fetch.local_range(repo, base, head)
    if top:
        return catchup_fetch.plain_diff(f"{base}..{head}", top, paths)
    text = catchup_fetch.gh_try("api", "-H", "Accept: application/vnd.github.diff", f"repos/{repo.slug}/compare/{base}...{head}")
    return catchup_html.filter_diff(text, paths) if text else None


def pr_views(repo: Repo, node: PullRequest, since: Optional[Since]) -> tuple[list[View], Optional[set[str]]]:
    """変更のセクションの見え方: 前回から（私の痕跡以降）と PR 全体。戻り値は (見え方の並び, 前回から変わった file の集合)。"""
    text = _whole_diff_text(repo, node)
    since_text = since_diff_text(repo, node, since)
    since_paths = [p for _, p in since.files] if since and since_text else []
    views = []
    if since and since_text and len(since_text) <= catchup_map.MAP_DIFF_CAP:
        views.append(_since_view(node, since, since_text, len(since_paths)))
    views.append(_whole_view(node, text, since_paths))
    # 指摘の「前回から変わったか」は差分の文字でなく file の一覧で決める（差分を取れなくても一覧はある）。
    # 基準を置けない（私の痕跡がない・窓の外・書き換え）なら分からないので None
    return views, ({p for _, p in since.files} if since and since.placed else None)


def _whole_diff_text(repo: Repo, node: PullRequest) -> Optional[str]:
    """PR 全体の差分。GitHub の Files changed と同じ base...head の文脈 3 行（ローカルに commit が有れば git、なければ
    gh pr diff）。取れなければ None。"""
    base, head = node.ends
    top = catchup_fetch.local_range(repo, base, head)
    text = catchup_fetch.plain_diff(f"{base}...{head}", top) if top else None
    return text if text is not None else catchup_fetch.gh_pr_diff(repo, node.number)


def _since_view(node: PullRequest, since: Since, text: str, n_files: int) -> View:
    """前回から（私の痕跡以降）の見え方。commit が 1 本なら、その commit を名指す。"""
    authored = since.authored
    one = authored[-1][:9] if len(authored) == 1 else ""
    label = one or f"{len(authored)} 本の commit"
    note = "基準は commit の日付で置いた近似。" if since.approx else ""
    if since.merges:
        note += f"取り込み {since.merges} 本の分が混ざりうる"
    found = catchup_html.view("since", f"前回から（{label} · {n_files} files）", text, note=note,
                              url=f"{node.url}/commits/{authored[-1]}" if one
                              else f"{node.url}/files/{since.base}..{node.ends.head}")
    return {**found, "sha": one, "label": label}


def _whole_view(node: PullRequest, text: Optional[str], since_paths: Collection[str]) -> View:
    """PR 全体の見え方。取れなかった・大きすぎる差分は、載せない訳だけを書く。"""
    label, url = f"PR 全体（{node.size.files} files）", f"{node.url}/files"
    if text is None:
        return catchup_html.view("all", label, "", url=url, note="差分を取れなかった（gh pr diff が失敗した）。")
    if len(text) > catchup_map.MAP_DIFF_CAP:
        return catchup_html.view("all", label, "", url=url,
                                 note=f"差分が {len(text)} 文字で大きいので載せない（上限 {catchup_map.MAP_DIFF_CAP}）。")
    return catchup_html.view("all", label, text, since_paths=since_paths)


def page_unseen(r: Report, ask: Optional[Ask], has_threads: bool, more_threads: int, ci_more: int) -> list[str]:
    """「見ていないもの」（HTML の末尾）。端末の報告の同じセクションから、HTML では見えているもの（差分の全文・
    発言の全文の口）を除いた分。"""
    out = [catchup_text.cap_text(cap) for cap in r.caps] + catchup_judge.judge_cap_lines(r.node, r.me)
    out.append("GitHub の外（チャット・口頭・メール）でのやり取り")
    if has_threads:
        out.append("指摘のスレッドの途中の発言（自分と相手の最後の発言だけを出した）")
    if more_threads:
        out.append(f"指摘の残り {more_threads} 件（上限 {catchup_threads.THREAD_CAP} 件。--full で出る）")
    if ci_more:
        out.append(f"赤の残り {ci_more} 件のログ（上限 {catchup_threads.CI_RED_CAP} 件。--full で出る）")
    if r.since is not None:
        out.extend(catchup_since.since_unseen(r.since))
    if r.unlinked:
        out.append(f"GitHub の login に結び付いていない commit（名前: {', '.join(r.unlinked)}）が誰のものか")
    out.append("名指しのない発言が自分への問いかどうか"
               + ("（自分の件なので、最後の 1 件だけは入力データに出した）" if ask and ask.unaddressed else ""))
    if r.stacked is None and isinstance(r.node, PullRequest):
        out.append(f"このブランチを base にする PR（gh pr list --base {r.node.head_ref} が失敗して読めなかった）")
    return out


ANCHOR_LABELS: dict[AnchorKind, str] = {"mine": "前回から", "handover": "渡されてから", "created": "作られてから", "": ""}


def page_item(r: Report, repo: Repo, *, failures: Sequence[catchup_threads.Failure] = (), ci_more: int = 0,
              read_lines: Optional[ReadLines] = None, local_text: str = "") -> Page:
    """PR / issue の入力データ。failures と ci_more は ci_failures の戻り値（取っていなければ空）。"""
    node, me = r.node, r.me
    pr = node if isinstance(node, PullRequest) else None
    red, running, green = catchup_judge.check_state(node)
    reasons, ask, _, _ = catchup_judge.turn_reasons(node, me, r.ev, red)
    head = _item_head(node, me, r.ev, reasons)
    page = page_base(head["kind"], f"{repo.owner}-{repo.name}/{node.number}", repo.slug, head)  # 時刻は、差分を取る前の物
    views, since_paths = pr_views(repo, pr, r.since) if pr and r.tails.map else ([], None)
    threads = catchup_judge.unresolved_threads(node, me) if r.tails.threads else []
    shown = threads if r.full else threads[:catchup_threads.THREAD_CAP]
    anchor: AnchorKind = r.anchor.kind if r.anchor else "created"
    page.update({
        "anchor": anchor,
        "anchor_label": ANCHOR_LABELS[anchor],
        "mine": page_event(r.anchor.moment, me) if r.anchor else None,
        "events": [page_event(e, me) for e in r.ev if e.t > r.anchor_t],
        "status": page_status(node, me, red, running, green),
        "links": _item_links(r),
        "views": views,
        "scale": catchup_map.scale_text(pr, repo) if pr and r.tails.map else "",
        "threads": page_threads(shown, node.url, _whole_files(views), read_lines, since_paths),
        "ci": [_ci_failure(f) for f in failures],
        "local": local_text,
        "unseen": page_unseen(r, ask, bool(shown), len(threads) - len(shown), ci_more),
    })
    return page


def _ci_failure(f: catchup_threads.Failure) -> CiFailure:
    return {"name": f.name, "url": f.url, "log": f.log, "note": f.note}


def _item_head(node: Node, me: str, ev: Iterable[Moment], reasons: list[str]) -> Head:
    """PR / issue の見出し。"""
    head: Head = {
        "kind": "issue", "ref": f"#{node.number}", "title": node.title, "url": node.url, "state": node.state.lower(), "draft": False,
        "author": catchup_judge.me_or(catchup_events.name_of(node.author), me), "role": catchup_judge.role_of(node, me, ev),
        "turn": page_turn(node, me, reasons), "files": None, "additions": None, "deletions": None, "notes": []}
    if isinstance(node, PullRequest):
        head.update({"kind": "pr", "draft": node.draft, "files": node.size.files, "additions": node.size.additions,
                     "deletions": node.size.deletions})
        if node.head_oid:
            # 差分の外のファイル（受け先の API の形など）を、描くときにこの版から読む
            head["oid"] = node.head_oid
    return head


def _item_links(r: Report) -> Links:
    """閉じる issue・上に積む PR・参照。"""
    return {"closes": [{"number": i.number, "state": i.state.lower(), "title": i.title} for i in catchup_body.closing_issues(r.node)],
            "stacked": [{"number": s.number, "title": s.title} for s in (r.stacked or ())[:catchup_since.STACKED_SHOWN]],
            "refs": [{"when": catchup_events.hhmm(x.t), "text": x.text} for x in r.refs[-3:]]}


def _whole_files(views: Iterable[View]) -> dict[str, DiffFile]:
    """PR 全体の差分の file を path ごとに（見え方がなければ空）。"""
    whole = next((v for v in views if v["id"] == "all"), None)
    return {f.path: f for f in catchup_html.parse_diff(whole["text"])} if whole else {}


def files_view(vid: ViewId, label: str, text: str, note: str = "") -> View:
    """差分 1 つの面。見出しは「<label>（<file の数> files）」"""
    return catchup_html.view(vid, f"{label}（{len(catchup_html.parse_diff(text))} files）", text, note=note)


def page_commit(oid: localgit.Oid, cwd: extcmd.Where = None) -> Page:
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


def page_range(rev: localgit.Range, cwd: extcmd.Where = None) -> Page:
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


def page_local(cwd: extcmd.Where = None, pre_lines: Iterable[str] = ()) -> Page:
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
    local = catchup_local.render_local(changemap.working_tree(cwd), why="this で呼んだので出す", cwd=cwd)
    page["local"] = "\n".join([ln.strip() for ln in pre_lines] + [local])
    page["unseen"] = ["GitHub の PR / issue（今のブランチに PR がなく、名前にも番号がない。番号か URL を渡せば出る）",
                      "他のブランチ・他の worktree の状態"]
    return page
