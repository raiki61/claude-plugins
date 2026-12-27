"""/catchup の PR か issue 1 件の報告。取って（catchup_fetch）、必要ならブランチを切り替え（catchup_switch）、報告の材料を揃えて、
端末の報告（catchup_text）と末尾の入力データ（本文・指摘・CI・地図・ローカル）を並べる。

catchup_report が、対象が PR か issue のときだけ読む。"""

from __future__ import annotations

import concurrent.futures
import functools
import sys
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, Optional

import changeframe
import filelang
from ghcli import gh
from kit import localgit
import changemap
import catchup_body
import catchup_events
import catchup_fetch
import catchup_judge
import catchup_local
import catchup_map
import catchup_node
import catchup_since
import catchup_text
import catchup_threads
from catchup_fetch import Item
from catchup_node import Node, PullRequest

if TYPE_CHECKING:
    import argparse
    from catchup_code import ReadLines
    from catchup_pagetypes import Page

Keep = Callable[[Callable[[], "Page"]], None]  # 描く入力データを組む関数を受け取る（catchup_report の Sink.keep か、組まずに捨てる物）


def pick_tails(is_pr: bool, focus: Collection[catchup_text.Focus], has_threads: bool, has_red: bool) -> catchup_text.Tails:
    """末尾に付ける入力データを決める。有れば出す——地図は PR なら常に、指摘は人が
    入っている未解決スレッドが有れば、CI は赤が有れば。作者が私かどうかは見ない（このツールを呼ぶこと
    自体が、自分の PR でも中身を忘れている印）。焦点を付けたときはその入力データだけで、なくても出して
    「ない」と言わせる——黙って落とすと、絞った側が「出なかった」のか「なかった」のか分からない。
    issue には何もない。"""
    if not is_pr:
        return catchup_text.Tails()
    if focus:
        return catchup_text.Tails(map="map" in focus, threads="threads" in focus, ci="ci" in focus)
    return catchup_text.Tails(map=True, threads=has_threads, ci=has_red)


def report_frame(frame: str, item: Item) -> int:
    """PR の 1 file の変更だけを、関数まるごとのコードブロックで出す（--frame）。地図の 1 file の上限で切れた続きを見るための口。"""
    # 本体の報告は組まないので、gh は base と head の 2 値を取る 1 回（とローカルに commit がないときの
    # pr diff）だけ——本体の GraphQL（発言・レビュー・スレッド・commit・timeline）は要らない
    got = catchup_fetch.gh_try("pr", "view", str(item.number), "-R", item.repo.slug, "--json", "baseRefOid,headRefOid")
    if got is None:
        sys.exit("--frame は PR でだけ使える（issue には diff がない）。PR なら gh pr view が失敗した")
    diff = catchup_map.pr_function_diff(item.repo, catchup_node.read_ends(got),
                                        lambda: catchup_fetch.gh_pr_diff(item.repo, item.number))
    if diff is None:
        sys.exit("diff が取れない（gh pr diff が失敗した）")
    info = changeframe.framed_diff(diff.text).get(frame)
    if not info:
        sys.exit(f"{frame} はこの PR の変更にない（改名だけの file も含む。path はリポジトリのルートからの相対）")
    print(f"    === {frame} " + ("（新規）" if info.new else f"（{changeframe.JUMP_NOTE}）")
          + (f"（{diff.note}）" if diff.note else "") + filelang.lang_tag(frame))
    print("\n".join(changeframe.frame_lines(frame, info, cap=None)))
    return 0


def report_item(a: argparse.Namespace, item: Item, focus: set[catchup_text.Focus], pre_lines: Sequence[str], keep: Keep) -> int:
    """PR か issue 1 件の報告。"""
    me = a.me or gh("api", "user", "--jq", ".login").strip()
    node = catchup_fetch.fetch(item.repo, item.number)
    branch_lines, on_branch = _switch_first(a, item, pre_lines, node)
    r = build_report(a, me, item, node, focus)
    print(catchup_text.render(r, branch_lines))
    pr = node if isinstance(node, PullRequest) else None
    read_lines = catchup_fetch.head_reader(item.repo, pr.head_oid) if pr and r.tails.threads else None
    failures, ci_more = catchup_threads.ci_failures(pr, item.repo, full=a.full) if pr and r.tails.ci else ([], 0)
    tails = [catchup_body.render_body(node, a.full, functools.partial(catchup_body.fetch_ref, item.repo))]
    if pr:
        tails += _pr_tails(r, pr, item, read_lines, (failures, ci_more))
    local_text = _local_text(item, on_branch, pr)
    if local_text:
        tails.append(local_text)  # GitHub にないローカルの状態は最後

    def page() -> Page:
        import catchup_page
        return catchup_page.page_item(
            r, item.repo, failures=failures, ci_more=ci_more, read_lines=read_lines,
            local_text="\n".join([ln.strip() for ln in branch_lines] + ([local_text] if local_text else [])))
    keep(page)
    if not pr and focus:
        tails.append("（issue には地図・指摘・CI の入力データはない）")
    for t in tails:
        print()
        print(t)
    return 0


def build_report(a: argparse.Namespace, me: str, item: Item, node: Node, focus: Collection[catchup_text.Focus]) -> catchup_text.Report:
    """報告の材料を、残りの取得まで済ませて揃える。"""
    # 他人を基準にするときは、ローカルの git config はその人のものではないので照合しない
    my_email = catchup_node.Email("") if a.me else catchup_fetch.local_email()
    ev, refs, unlinked = catchup_events.collect_events(node, me, my_email)
    anchor = catchup_events.find_anchor(ev, me)
    stacked, since = stacked_and_since(item, node, anchor.moment if anchor and anchor.kind == "mine" else None) \
        if isinstance(node, PullRequest) else ((), None)
    return catchup_text.Report(
        node, me, ev, refs, unlinked, anchor, full=a.full, limit=a.limit, caps=catchup_text.collect_caps(node),
        tails=pick_tails(isinstance(node, PullRequest), focus, bool(catchup_judge.unresolved_threads(node, me)),
                         bool(catchup_judge.check_state(node)[0])),
        stacked=stacked, since=since)


def _pr_tails(r: catchup_text.Report, pr: PullRequest, item: Item, read_lines: Optional[ReadLines],
              ci: tuple[Sequence[catchup_threads.Failure], int]) -> list[str]:
    """PR の末尾の入力データ。並びは、私が動く入力データ（指摘・CI）→ 読み直す入力データ（地図）。read_lines は指摘を出す
    ときだけ渡す（ほかは None）。ci は ci_failures の戻り値。"""
    tails = []
    if read_lines:
        differ = catchup_threads.since_differ(item.repo, pr.head_oid)
        tails.append(catchup_threads.render_threads(pr, r.me, read_lines, full=r.full, diff_since=differ))
    if r.tails.ci:
        tails.append(catchup_threads.render_ci(pr, *ci))
    if r.tails.map:
        tails.append(catchup_map.render_map(pr, item.repo))
    return tails


def _switch_first(a: argparse.Namespace, item: Item, pre_lines: Sequence[str], node: Node) -> tuple[list[str], Optional[localgit.Branch]]:
    """--switch のとき、PR のブランチへ切り替える。戻り値は (見出しに足す行, 切り替えた先のブランチ名か None)。"""
    # 切り替えるのは render より前——地図の「同じ階層の既存」はローカルの HEAD から数えるので、切り替えた後のブランチで描く。
    # this で呼んだときは今のブランチが対象なので何もしない
    # ブランチ名で切り替えた（または切り替えられなかった）行は見出しに足す。PR のブランチへの switch は重ねない
    if a.switch and not pre_lines:
        if item.via:
            return ["ブランチ: this では切り替えない（今のブランチのまま）"], None
        import catchup_switch
        return catchup_switch.switch_branch(item.repo, item.number, node)
    return list(pre_lines), None


def _local_text(item: Item, on_branch: Optional[localgit.Branch], pr: Optional[PullRequest]) -> str:
    """ローカルの状態のセクション。this で呼んだか、--switch でこの件のブランチに居るときだけ（ほかは空の字）。"""
    if not (item.via or on_branch):
        return ""
    return catchup_local.render_local(
        changemap.working_tree(),
        "this で呼んだので出す" if item.via else "--switch でこの件のブランチをチェックアウトしているので出す",
        derived=item.number if item.via == "branch" else None, pr_head=pr.head_oid if pr else None, derived_kind="PR" if pr else "issue")


def stacked_and_since(item: Item, node: PullRequest, mine: Optional[catchup_events.Moment],
                      ) -> tuple[Optional[Sequence[catchup_node.StackedPr]], Optional[catchup_since.Since]]:
    """積まれている先と、私の痕跡（mine）以降に変わった file。戻り値は (stacked, since)。
    積まれている先（gh 1 回）と私の痕跡以降に変わった file（git 1 回か gh 数回）は独立で、どちらも
    本体の前に要る。直列だと足し算の待ちになるので、片方を裏で走らせる。私の痕跡がない（渡された
    だけ・作成時）なら基準がないので後者はない"""
    repo = item.repo

    def commit_files(sha: localgit.Oid) -> Optional[str]:
        return catchup_fetch.gh_try("api", f"repos/{repo.slug}/commits/{sha}", "--jq", catchup_since.COMMIT_FILES_JQ)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        job = ex.submit(catchup_since.fetch_stacked, repo, node)
        since = catchup_since.collect_since(
            node, mine, functools.partial(catchup_since.since_files_git, repo), commit_files) if mine else None
        return job.result(), since
