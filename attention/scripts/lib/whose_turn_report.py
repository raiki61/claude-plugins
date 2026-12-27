"""/whose-turn の報告の形。--json の組み立て（json_report）と、文の報告（text_report。--all・自分だけ・--materials）。

並べる中身はwhose_turn_scan の Scan が決め、行に添える事実は whose_turn_facts が組む。ここは並べ方と字の形だけを持つ。
"""

# shared-copy: attention/scripts/lib/whose_turn_report.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/whose_turn_report.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/whose_turn_report.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/whose_turn_report.py。

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Literal, Optional

import ghtext
import people
import whose_turn_facts
import whose_turn_posts
import whose_turn_signals
from whose_turn_open import OpenIssue, OpenPr
from whose_turn_scan import Scan, Wait
from whose_turn_tiers import Tier
from ghnode import Repo

Json = dict[str, Any]          # 報告の JSON のオブジェクト 1 つ
PrRow = tuple[Tier, str, int]  # (段, いつから, PR の番号)。Scan.pr_rows の 1 行


MATERIALS_MARK = "==== ここから下は判定の入力データ。貼らない ===="


# tier() が返す段。0〜2 は今日動かせる（自分の番）、3 は相手が動くまで進まない（相手の番）。
# 報告は 2 つに分けて出し、段そのものは並びのキーとしてだけ使う——動かせる中での優先順は
# 「その人しか動かせない」→「動ける人はほかにもいる」→「まだ誰にも渡していない」の順
MINE: tuple[Tier, ...] = (0, 1, 2)


# (キー, 見出し, 段の選び方)。比べるのはキーで、見出しは印字にだけ使う
BUCKETS: tuple[tuple[Literal["mine", "theirs"], str, Callable[[Tier], bool]], ...] = (
    ("mine", "自分の番", lambda t: t in MINE), ("theirs", "相手の番", lambda t: t not in MINE))


def json_report(s: Scan) -> Json:
    """--json の報告。キーの意味は各行の注記。読む側（works-dispatch の dispatch）はキーで読む。"""
    data: Json = {
        "schema": 1,
        "repo": s.view.repo.slug,
        "login": s.view.me,
        "generated_at": s.view.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        # 「自分の番」の PR（読む側: works-dispatch の dispatch）。集合と並びは sections の me の mine と同じ
        "prs": _mine_items(s),
        # 走査の上限に当たった open な PR の番号（prs にないものも含む）。自分の番かの判定が取りこぼしで外れうる。
        # 判定に効かないリアクションの上限は入れない
        "limited": sorted(s.limited),
        "all": s.view.everyone,
        "scope": {"open_prs": len(s.prs), "open_issues": len(s.issues), "unassigned_issues": s.unassigned,
                  # Bot だけが担当の open な issue の数。種別の取れない GitHub では null
                  "bot_only_issues": s.bot_only},
        # 人ごとの 2 つのセクション。並びは文の報告と同じ（段の順・古い順）。--all でなければ me だけ
        "sections": [
            {
                "who": who,
                **{
                    key: [_pr_item(s, who, since, n, key == "mine") for t, since, n in s.pr_rows(who) if keep(t)]
                    for key, _title, keep in BUCKETS
                },
            }
            for who in s.people
        ],
        # 返していないメンション（古い順）。--materials なら text に投稿の全文（1500 字まで）
        "waits": [_wait_item(s, w) for w in s.waits],
        # 担当 issue（me の分。文の報告は --all のときは出さない）
        "assigned_issues": _issue_items(s),
        "limits": s.limits,
        # 見ていないもの。死角の確認（スキルの手順 5）が引く数は blind_spots に、全文は not_seen に
        "blind_spots": {
            "team_review_requests": s.teams,
            "unverified_replies": [{"number": n, "count": s.unverified[n]} for n in sorted(s.unverified)],
        },
        "not_seen": s.not_seen,
    }
    if s.view.materials:
        # 返すターンがあるスレッドの、相手の最後の発言の全文（1500 字まで）
        data["threads"] = _thread_items(s)
    return data


def roles_report(repo: Repo, me: str, prs: Iterable[OpenPr]) -> Json:
    """--role の報告。番号で指した PR ごとの、me の役割。決め方は --json の prs の role と同じ（whose_turn_facts.role_key）"""
    return {"schema": 1, "repo": repo.slug, "login": me,
            "roles": [{"number": p.number, "role": whose_turn_facts.role_key(p, me)} for p in prs]}


def _mine_items(s: Scan) -> list[Json]:
    """--json の prs。「自分の番」の PR を、文の報告と同じ並びで。"""
    me = s.view.me
    mine = [(s.by_number[n], since) for t, since, n in s.pr_rows(me) if t in MINE]
    return [
        {
            "number": p.number,
            "url": p.url,
            "title": p.title,
            "head": p.head_ref,
            "role": whose_turn_facts.role_key(p, me),
            "days": s.days(since),
            # 返すターンが自分にある、人の未解決スレッドの数（Bot だけのスレッドは数えない）。dispatch が、部署の PR を
            # 部署に回すかと、前に送った後に相手が動いていない PR を開き直すかを、この数で決める
            "owed_threads": whose_turn_signals.owed_count(p, me),
        }
        for p, since in mine
    ]


def _issue_items(s: Scan) -> list[Json]:
    """--json の assigned_issues。me が担当の issue。"""
    return [_issue_item(s, i, whose_turn_posts.assigned_at(i, s.view.me)) for i in s.assigned_sorted()]


def _issue_item(s: Scan, i: OpenIssue, assigned: Optional[str]) -> Json:
    return {
        "number": i.number,
        "url": i.url,
        "title": i.title,
        "assigned_days": s.days(assigned) if assigned else None,
        "updated_at": i.updated_at,
        "referenced_by_open_prs": whose_turn_posts.open_prs_referencing(i, s.prs),
    }


def _thread_items(s: Scan) -> list[Json]:
    """--json --materials の threads。返すターンがあるスレッドごとに、相手の最後の発言。"""
    return [
        {
            "who": who,
            "number": n,
            "url": s.by_number[n].url,
            "path": t.path,
            "line": t.line,
            "outdated": t.outdated,
            "author": people.login(last.author),
            "at": last.at,
            "text": whose_turn_posts.cut(ghtext.readable(last.body), 1500),
        }
        for who, n, t, last in s.owed_threads()
    ]


def _pr_item(s: Scan, who: Optional[str], since: str, n: int, intro: bool) -> Json:
    p = s.by_number[n]
    author = people.login(p.author)
    item: Json = {
        "number": n,
        "url": p.url,
        "title": p.title,
        "head": p.head_ref,
        "author": author,
        "role": whose_turn_facts.role_key(p, who),
        "days": s.days(since),
        # 文の報告の各行の下に並ぶ事実の行（人向けの文。読む側が写すもので、語で分岐しない）
        "facts": whose_turn_facts.pr_facts(p, who, s.targets, s.view.repo, intro=intro),
    }
    if intro and author != who:
        item["intro"] = whose_turn_facts.intro_line(p.body) or None
        item["size"] = dataclasses.asdict(p.size) if p.size else None
    return item


def _wait_item(s: Scan, w: Wait) -> Json:
    who, info, item = w
    pr = item if isinstance(item, OpenPr) else None
    out: Json = {
        "who": who,
        "kind": "pr" if pr else "issue",
        "number": item.number,
        "url": item.url,
        "title": item.title,
        "since": info.since,
        "days": s.days(info.since),
        "by": info.by,
        "excerpt": info.excerpt,
        "reply_to_own": info.reply_to_own,
        "reacted": info.reacted,
        "referenced_by_open_prs": _referencing(s, item),
        # PR のメンションの役割（sections の role と同じ決め方）。issue には PR の役割がないので null
        "role": whose_turn_facts.role_key(pr, who) if pr else None,
        # draft の PR で、最後に draft へ戻した時以前のメンションか。戻す前のレビューの頼みは、作者が直している間は
        # 返さなくてよい（中身がレビューの頼みかは読む側が決める）。issue は false
        "before_draft": pr is not None and whose_turn_posts.before_draft(pr, info.since),
    }
    if s.view.materials:
        out["text"] = whose_turn_posts.cut(info.text, 1500)
    return out


def _referencing(s: Scan, item: whose_turn_posts.Item) -> list[int]:
    """メンションの在る issue を参照している open な PR。PR のメンションには出さない"""
    return whose_turn_posts.open_prs_referencing(item, s.prs) if isinstance(item, OpenIssue) else []


# 各行の 2 行目は URL。読む側が番号をリンクにする材料で、番号から組み立てさせない——
# GHES では host が違い、issue と PR で path も違う（/issues と /pull）


def text_report(s: Scan) -> None:
    view = s.view
    print(
        f"# 残件 — {view.repo.slug} — {'全員' if view.everyone else view.me} — {view.now.astimezone(whose_turn_posts.LOCAL_TZ):%Y-%m-%d %H:%M %Z}"
    )
    print(
        f"  open PR {len(s.prs)} 件・open issue {len(s.issues)} 件を全件判定"
        f"（issue の担当未設定 {s.unassigned} 件" + (f"と Bot だけが担当の {s.bot_only} 件" if s.bot_only else "")
        + "は誰の一覧にも出ない）。"
        "N 日 = 今の状態になってからの日数"
    )
    if view.everyone:
        _text_everyone(s)
    else:
        _text_me(s)
    print("\n走査の上限に当たったもの: " + ("なし" if not s.limits else ""))
    for w in s.limits:
        print("  " + w)
    print("\n" + s.not_seen)
    if view.materials:
        _text_materials(s)


def _text_everyone(s: Scan) -> None:
    """--all: セクションごとに、人ごとの PR。メンションも人ごと。担当 issue は出さない。"""
    for key, title, keep in BUCKETS:
        print(f"\n## {title} — PR")
        for who in s.people:
            rows = [r for r in s.pr_rows(who) if keep(r[0])]
            if not rows:
                continue
            print(f"  {who} — {len(rows)} 件")
            print("\n".join(_pr_lines(s, who, rows, "  ", intro=key == "mine")))
    print("\n## 返していないメンション")
    for who in sorted({w.who for w in s.waits_all}):
        mine = [w for w in s.waits_all if w.who == who]
        print(f"  {who} — {len(mine)} 件")
        print("\n".join(_wait_lines(s, mine, "  ")))


def _text_me(s: Scan) -> None:
    rows = s.pr_rows(s.view.me)
    for key, title, keep in BUCKETS:
        bucket = [r for r in rows if keep(r[0])]
        print(f"\n## {title} — PR {len(bucket)} 件")
        print("\n".join(_pr_lines(s, s.view.me, bucket, intro=key == "mine")))
    # PR と issue は番号が 1 本なので、メンションは種別で分けずに古い順に並べる
    print(f"\n## 返していないメンション — {len(s.waits)} 件")
    print("\n".join(_wait_lines(s, s.waits)))
    print(f"\n## 担当 issue — {len(s.asg)} 件")
    print("\n".join(_issue_lines(s)))


def _text_materials(s: Scan) -> None:
    """--materials: メンションと、返すターンがあるスレッドの相手の発言の全文（1500 字まで）。"""
    print(f"\n{MATERIALS_MARK}")
    for who, info, item in s.waits:
        kind = "PR" if isinstance(item, OpenPr) else "issue"
        print(f"\n### {kind} #{item.number} → {who}  {info.by} {whose_turn_posts.local_time(info.since, '%Y-%m-%d')}")
        print(whose_turn_posts.cut(info.text, 1500))
    for reader, n, t, last in s.owed_threads():
        where = t.path + (f":{t.line}" if t.line else "")
        moved = "・差分が動いた" if t.outdated else ""
        print(
            f"\n### PR #{n} スレッド → {reader}  {where}"
            f"  {people.login(last.author)} {whose_turn_posts.local_time(last.at, '%Y-%m-%d')}{moved}"
        )
        print(whose_turn_posts.cut(ghtext.readable(last.body), 1500))


def _pr_lines(s: Scan, who: Optional[str], rows: Iterable[PrRow], indent: str = "", intro: bool = False) -> list[str]:
    lines = []
    for _, since, n in rows:
        p = s.by_number[n]
        lines.append(
            f"{indent}  #{n:<5} {s.days(since):>3} 日  {whose_turn_posts.cut(p.title, 62)}"
        )
        lines.append(f"{indent}    {p.url}")
        for f in whose_turn_facts.pr_facts(p, who, s.targets, s.view.repo, intro=intro):
            lines.append(f"{indent}    {f}")
    return lines


def _wait_tags(s: Scan, w: Wait) -> list[str]:
    """メンションの行の末尾に添える事実。"""
    refs = _referencing(s, w.item)
    facts = [
        (w.info.reply_to_own, "直前はあなたの発言"),
        (w.info.reacted, "あなたが 👍 済み"),
        (refs, "open PR " + ", ".join(f"#{r}" for r in refs) + " が参照"),
        (isinstance(w.item, OpenPr) and whose_turn_posts.before_draft(w.item, w.info.since), "draft へ戻す前"),
    ]
    return [text for holds, text in facts if holds]


def _wait_lines(s: Scan, waits: Sequence[Wait], indent: str = "") -> list[str]:
    lines = []
    for w in waits:
        who, info, item = w
        tags = _wait_tags(s, w)
        lines.append(
            f"{indent}  #{item.number:<5} {whose_turn_posts.local_time(info.since, '%Y-%m-%d')} から {s.days(info.since):>3} 日  {whose_turn_posts.cut(item.title, 56)}"
        )
        lines.append(f"{indent}    {item.url}")
        # PR のメンションには役割の行を添える。読む側がその番号を自分の番へ移すとき、役割を引き直さずに済む
        if isinstance(item, OpenPr):
            lines += [f"{indent}    {f}" for f in whose_turn_facts.role_facts(item, who)]
        lines.append(
            f"{indent}         {info.by}: 「{info.excerpt}」"
            + (f"  [{' / '.join(tags)}]" if tags else "")
        )
    return lines


def _issue_lines(s: Scan, indent: str = "") -> list[str]:
    lines = []
    for i in s.assigned_sorted():
        at = whose_turn_posts.assigned_at(i, s.view.me)
        stamp = f"{s.days(at):>3} 日" if at else f"最終更新 {whose_turn_posts.local_time(i.updated_at, '%Y-%m-%d')}"
        refs = whose_turn_posts.open_prs_referencing(i, s.prs)
        tag = f"  [open PR {', '.join('#' + str(r) for r in refs)} が参照]" if refs else ""
        lines.append(f"{indent}  #{i.number:<5} {stamp}  {whose_turn_posts.cut(i.title, 62)}{tag}")
        lines.append(f"{indent}    {i.url}")
    return lines
