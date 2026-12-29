#!/usr/bin/env python3
"""clean ノード: ブランチごとの場所（元の clone の linked worktree）のうち、消してよいものを選び、消す（設計書のセクション 3 の片付け）。外に書く。

見るのは、元の clone の linked worktree だけ（元の clone 自身は、herdr が linked と返しても見ない）。並びは herdr アダプタの
worktrees が返す、元の clone と中身を共有する worktree なので、関係ないリポジトリの場所は並びにも入らない。
消してよいのは、次の全部を満たす場所だけ。
- ブランチに居る（ブランチに乗っていない checkout は消さない）
- そのブランチの PR が閉じている（MERGED か CLOSED）。PR の無いブランチ（PR をまだ作っていないもの）は消さない。
  PR が読めなければ消さない
- その場所かその下を作業フォルダにする会話が、どのアカウントにも無い（会話の居る場所は、入口が残して名指す。PR の部署は
  入口が --retire と同じ手で畳む。catchup_fold）
- 未コミットの変更も、git にまだ足していない新しいファイルも、そのブランチの上の stash も無い
- ローカルのブランチの先頭が PR の head の commit と同じか、その祖先（origin より遅れているだけで、ローカルにしか無い commit が無い。in_pr）
- 設定の copy_files に書いたファイルのうち、写し元と中身が違うもの（その場所で書き換えたローカルだけのファイル）が無い
git が追わないファイルのうち、それ以外（依存・生成物など）は場所と一緒に捨ててよい（作り直せる）。
パスはリンクを辿った実際のパスで比べる（会話の作業フォルダを見落とさない）。
消す時は herdr の worktree の口で checkout と作業場を消し（--force は付けない）、消えたことを読み戻してから、ローカルのブランチも消す
（先頭が候補に選んだ時の先頭と同じときだけ）。部署を消すときも同じ remove を通る。前の版の PR ごとの clone（<リポジトリの名前>-pr-<番号>）は扱わない。

部署（入口の --task が立て、属性 company.session を持つ linked worktree）は、別の決まりで選ぶ（departments・retire）。
- 畳む部署である（属性 company.lifecycle が persistent の always の部署は畳まない。属性が無ければ畳む部署とみなす。会社の形の設計 4.10 の 1）
- 部署の会話が終わっている（state が stopped・failed か、done で処理の番号が無い）か、会話の一覧にもう無い（done で処理の番号の有る
  会話は、手が空いただけで生きているので残す）
- 受けたタスクを結果報告していて、この部署が頼んだ返事（頼んだ先の結果報告）を待っていない（結果報告の未解決の質問の担当者に書いたタスク番号は数えない）
- 未コミットの変更も git に足していないファイルも、ローカルにしか無い commit や stash も無い
- 部署のブランチの先頭がメインブランチ（origin の既定のブランチのローカルの控え）に入っている（ブランチに乗っていない部署も、先頭が入っていれば消す）
消す時は、会話を `claude rm` で消し（会話の worktree は下回りが作ったので、rm は worktree を残す。rm が一緒に消す会話の一時の
置き場は、物が在れば先に共通の .git の下の company/kept-tmp/<会話の id> に写す）、続けて上と同じく herdr の
worktree の口で場所と作業場（attach の窓）を消し、ローカルのブランチも消す。メインブランチに入れる方法は会社ごとに決める（設計の 8 章）ので、
ここは「入っていれば消す」だけを持つ。

ローカルのブランチは、作業場や部署の記録でなく、リポジトリのブランチの並びで片付ける（stale_branches）。どの worktree も開いておらず、先頭が
メインブランチに入っている（祖先か、rebase・cherry-pick で同じ差分が全部入っている）ブランチは、git branch -d と同じく消しても失う物が無いので、
--clean --apply・--land の後・部署を畳んだ後（retire・retire_lost）に消す。前の版は、畳む時に部署が今いたブランチと、always の部署が
--land の後に記録したブランチ（属性 company.landed-branches）だけを消したので、作業の初めに部署が git switch -c で移る前のブランチ・
畳む時にブランチに乗っていなかった部署のブランチ・作業場が先に消えた部署のブランチが残り続けた（2026-12-12 に claude-plugins で 31 本。タスク番号 9536d9）。
メインブランチに入っていないブランチは消さず、畳んだ部署が乗ったブランチ（HEAD の reflog。gitx.visited_branches）なら、残したことを畳んだ記録に書く。

使い方は入口から: python3 dispatch.py --clean [--apply]
"""

from __future__ import annotations

import dataclasses
import filecmp
import os
import pathlib
import sys
import typing
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import cleankeep  # noqa: E402
from kit import filex  # noqa: E402
import deptattrs  # noqa: E402
import gitx  # noqa: E402
from ports import chat, term  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import TalkId
    from cleantypes import CleanChat, CleanRow, DeptRow, KeepReason, Lost, PrRow, Released, Removed, SweepStatus, SweptBranch, Talk
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from gittypes import DeleteEnd, Git
    from porttypes import BranchPr, Place, Session, Term

FINISHED = ("MERGED", "CLOSED")


def _same(a: str | None, b: str | None) -> bool:
    return filex.same(a or "", b or "")


class Unknown(Exception):
    """PR が読めない（pr_for_branch が投げる）。その場所は消さない。"""


def changed_copies(path: str, copy_root: str, copy_files: Iterable[str]) -> list[str]:
    """copy_files のうち、場所に在って、写し元（copy_root）と中身が違うもの（写し元が無いものも含む）。"""
    out = []
    for rel in copy_files:
        here, there = os.path.join(path, rel), os.path.join(copy_root, rel)
        if os.path.isfile(here) and not (os.path.isfile(there) and filecmp.cmp(here, there, shallow=False)):
            out.append(rel)
    return out


def in_pr(path: str, pr_head: str | None, head_sha: Callable[[str], str | None], is_ancestor: Callable[[str, str, str], bool]) -> str | None:
    """ローカルのブランチの先頭が PR の head と同じか、その祖先（origin より遅れているだけ）なら、その先頭の commit。ローカルにしか無い commit が有る・
    読めない（PR の head の commit がローカルに無いときも含む）なら None（消さない側に倒す）。is_ancestor(場所, a, b) は a が b の祖先か。
    2026-10-20 に、遅れているだけのマージ済みの PR のローカルのブランチ（behind 10 と 2）を、先頭が PR の head と違うだけでローカルの作業と数えて残し続けた。"""
    head = head_sha(path)
    if head and pr_head and (head == pr_head or is_ancestor(path, head, pr_head)):
        return head
    return None


@dataclasses.dataclass(frozen=True)
class PlaceWork:
    """PR の場所に、消すと失うローカルの作業が残っているかを見る口。is_clean(場所)・stashed(場所, ブランチ)・head_sha(場所) と、
    changed(場所)（写し元と中身の違う copy_files の並び。changed_copies）・is_ancestor(場所, a, b)（in_pr に渡す）。"""
    is_clean: Callable[[str], bool]
    stashed: Callable[[str, str | None], bool]
    head_sha: Callable[[str], str | None]
    changed: Callable[[str], list[str]] = lambda path: []
    is_ancestor: Callable[[str, str, str], bool] = lambda path, a, b: False


def _settle(row: PrRow, branch: str, pr: BranchPr, open_cwds: Collection[str], work: PlaceWork) -> None:
    """PR を持つ行の消せるか（removable）と訳（reason）を決める。branch は行のブランチ。"""
    path = row["path"]
    if pr["state"] not in FINISHED:
        row["reason"] = "pr_open"
    elif any(filex.inside(c, path) for c in open_cwds if c):
        row["reason"] = "session"
    elif not work.is_clean(path):
        row["reason"] = "dirty"
    elif work.stashed(path, branch) or not (head := in_pr(path, pr.get("head_sha"), work.head_sha, work.is_ancestor)):
        row["reason"] = "unpushed"
    else:
        row["head"] = head
        row["files"] = work.changed(path)
        if row["files"]:
            row["reason"] = "local_files"
        else:
            row["removable"] = True


def candidates(places: Iterable[Place], pr_for_branch: Callable[[str], BranchPr | None], open_cwds: Collection[str], work: PlaceWork, source: str | None = None) -> list[PrRow]:
    """places は herdr.worktrees の並び。pr_for_branch(ブランチ) は {number, state, head_sha}・None（PR が無い）・Unknown を投げる。
    open_cwds は開いている会話の作業フォルダ、work は PlaceWork。
    返す 1 行は {path, branch, number, state, pr_head, head, removable, reason, files}。head は、ローカルのブランチの先頭が PR の head と同じかその祖先と
    確かめた先頭（in_pr）で、消す時にローカルのブランチの先頭と比べる。確かめていなければ None。"""
    rows = []
    for place in sorted((p for p in places if p.get("linked")), key=lambda p: p.get("path") or ""):
        path, branch = place["path"], place.get("branch")
        if source and _same(path, source):
            continue
        row: PrRow = {"path": path, "branch": branch, "number": None, "state": None, "pr_head": None, "head": None,
                      "removable": False, "reason": None, "files": []}
        rows.append(row)
        if not branch:
            row["reason"] = "no_branch"
            continue
        try:
            pr = pr_for_branch(branch)
        except Unknown:
            row["reason"] = "pr_state_unknown"
            continue
        if pr is None:
            row["reason"] = "no_pr"
            continue
        row["number"], row["state"], row["pr_head"] = pr["number"], pr["state"], pr.get("head_sha")
        _settle(row, branch, pr, open_cwds, work)
    return rows


def release(source: str, path: str, h: Term = term) -> Released:
    """その場所の worktree の作業場（herdr がその場所に返す open_workspace_id）を閉じる（checkout は残す）。
    送り直す前に古い作業場を畳むのに使う。{status, workspace, detail}。status は closed・none（開いていない）・close_failed。
    閉じる前に、その作業場の全部のペインの前が、シェルか、裏の会話を開いた attach の画面（閉じても会話は裏で続く）かを確かめ、ほかの物（手前の会話・
    エディタ・dev server）が居れば閉じない。
    同じフォルダに cd しただけのほかの作業場には触らない（そのペインを探して閉じると、持ち主の別の作業場ごと閉じてしまう）。"""
    out: Released = {"status": "close_failed", "workspace": None, "detail": None}
    try:
        place = next((p for p in h.worktrees(source) if _same(p.get("path"), path)), None)
        ws = place.get("workspace") if place else None
        if not ws:
            out["status"] = "none"
            return out
        out["workspace"] = ws
        busy = [p["pane_id"] for p in h.panes() if p.get("workspace_id") == ws and not h.shell_in_front(p["pane_id"])
                and not chat.attach_view(h.foreground(p["pane_id"]))]
        if busy:
            out["detail"] = f"作業場 {ws} のペイン {', '.join(busy)} の前でシェルでない物が動いている（閉じない）"
            return out
        h.close_workspace(ws)
    except h.Error as e:
        out["detail"] = str(e)
        return out
    out["status"] = "closed"
    return out


def ended(s: Session) -> bool:
    """会話の一覧の 1 件 s が終わっているか。state が stopped・failed か、done で処理の番号（pid）が無い物。done で pid の有る会話は、
    ターンを終えて手が空いただけで処理は生きている（タスク番号 e7bbd1 で、手が空いた部署を --clean が「消せる」と出していた。タスク番号 d70b23）。"""
    return chat.finished(s) and not (s.get("state") == "done" and s.get("pid"))


def _department_row(place: Place, attrs: deptattrs.Attrs, s: Talk | None, talks: Iterable[Talk], head: str | None) -> DeptRow:
    """departments の返す 1 行の、消してよいかを決める前の形。s は部署の会話の 1 件（一覧に無ければ None）、head はブランチの今の先頭。"""
    path, talk = place["path"], s or {}
    return {"path": path, "branch": place.get("branch"), "name": attrs.name, "account": attrs.account,
            "session": talk.get("id") or talk.get("sessionId"), "config_dir": talk.get("config_dir"),
            "state": talk.get("state") or talk.get("status") or "gone", "pid": talk.get("pid"), "pr_head": head,
            "removable": False, "reason": None, "waiting": [],
            "former": former([x for x in talks if x.get("cwd") and filex.inside(x["cwd"], path)], s)}


def kept_for(row: DeptRow) -> str:
    """片付けられない（removable が偽の）部署の行が必ず持つ、消さない訳の語。"""
    assert row["reason"] is not None   # _decide_removable は、訳の無い行だけを removable にする
    return row["reason"]


@dataclasses.dataclass(frozen=True)
class DeptWork:
    """部署の成果に、消すと失う物が残っているかを見る口。is_clean(場所)・unpushed(場所)・merged(場所)（ブランチの先頭がメインブランチに
    入っているか）・head_sha(場所)。"""
    is_clean: Callable[[str], bool]
    unpushed: Callable[[str], bool]
    merged: Callable[[str], bool]
    head_sha: Callable[[str], str | None]


@dataclasses.dataclass(frozen=True)
class InFlight:
    """部署にまだ動いている物（会話・渡していないタスク・待っている返事）を引く口。
    - session_of(属性, 場所): 会話の 1 件（{id, sessionId, state, …, config_dir}）か、一覧に無ければ None。会話は属性の長い id
      （company.session）で見分け、無ければ短い id（company.job）で見分ける（部署を立てた直後に会話のフックと書き込みがぶつかり、
      company.session だけが書かれなかった部署が在った）。
    - talks: 全アカウントの会話の一覧（終わった物も。各々 config_dir を足した物）。
    - queued(場所): 部署の順番待ちにタスクが在るか（在る部署を消すと、積まれたタスクを渡す者が居なくなり、依頼元が返事を待ち続ける。
      2026-10-18 に点検の部署が順番待ちの 2 件を残して消え、見渡しが半日返事を待った）。
    - waiting(場所, 属性): この部署が頼んで返事（頼んだ先の結果報告）のまだ来ていないタスク番号の並び（askedwork.asked_open。結果報告の
      未解決の質問の担当者に書いたタスク番号は除く）。"""
    session_of: Callable[[deptattrs.Attrs, str], Talk | None]
    talks: Sequence[Talk] = ()
    queued: Callable[[str], bool] = lambda path: False
    waiting: Callable[[str, deptattrs.Attrs], Iterable[str]] = lambda path, attrs: []


def departments(places: Iterable[Place], attrs_of: deptattrs.Reader, work: DeptWork, flight: InFlight, source: str | None = None) -> list[DeptRow]:
    """部署ごとに、消してよいか。attrs_of(場所) は部署の git の属性、work は DeptWork、flight は InFlight。会話を見分ける id がどちらも
    無い部署と、短い id の会話が一覧に無い部署は並べない。会話は ended が真のときだけ終わったとみなす（手が空いただけの会話は running）。
    flight.talks のうち作業フォルダ（cwd）がその場所かその下で、今の会話でなく終わった物を、部署の前の会話（former）として行に載せ、
    retire が今の会話と一緒に消す。--move は前のアカウントの会話を止めるだけで残すので、今の会話だけを消すと、前の会話とその一時の置き場
    （<設定のフォルダ>/jobs/<短い id>/tmp）が畳んだ後も残り続けた
    （2026-12-12 に、作業場の消えた claude-plugins の部署の終わった会話が 30 件、一時の置き場が約 1.3 GB 残っていた。タスク番号 7acbb6）。
    返す 1 行は {path, branch, name, account, session, config_dir, state, pid, pr_head, removable, reason, waiting, former}。pid は会話の一覧の処理の番号で、
    動く処理の無い会話には無い。pr_head は消す時にローカルのブランチの先頭と比べる commit で、今の先頭。waiting は reason が waiting のときの
    タスク番号の並び（ほかは空）。reason は persistent・running・queued・open_ask（受けたタスクを結果報告していない）・dirty・unpushed・not_merged・
    no_branch・waiting（ほかの訳が無く、頼んだ返事だけを待つ。--retire はこの訳の部署を畳み、返事は受信箱に届く）。"""
    rows = []
    for place in sorted((p for p in places if p.get("linked") and not p.get("prunable")), key=lambda p: p.get("path") or ""):
        path = place["path"]
        if source and _same(path, source):
            continue
        attrs = attrs_of(path)
        if not (attrs.session or attrs.job):
            continue   # 会話を見分ける id が無い。止まったかを読めないので並べない（消さない側に倒す）
        s = flight.session_of(attrs, path)
        if s is None and not attrs.session:
            continue   # 短い id の会話が一覧に無い（id が古いか、一覧を読めない）。止まったと決められないので並べない
        row = _department_row(place, attrs, s, flight.talks, work.head_sha(path))
        rows.append(row)
        _decide_removable(row, attrs, s, work, flight)
    return rows


def former(here: Iterable[Talk], s: Talk | None) -> list[Talk]:
    """場所の会話の並び here のうち、今の会話 s でない終わった物（ended）。動いている物は載せない（消さない側に倒す）。"""
    now = {(s or {}).get("id"), (s or {}).get("sessionId")} - {None}
    return [x for x in here if ended(x) and not ({x.get("id"), x.get("sessionId")} & now)]


def _decide_removable(row: DeptRow, attrs: deptattrs.Attrs, s: Talk | None, work: DeptWork, flight: InFlight) -> None:
    """部署 1 件の行 row に、消してよいか（removable）と、消せない訳（reason。waiting のときは waiting も）を書く。訳は上から順に当て、最初の物で止める。"""
    path, branch = row["path"], row["branch"]
    reasons: tuple[tuple[KeepReason, Callable[[], object]], ...] = (
        ("persistent", lambda: attrs.lifecycle == gitx.PERSISTENT),
        ("running", lambda: s is not None and not ended(s)),
        ("queued", lambda: flight.queued(path)),
        ("open_ask", lambda: attrs.ask and attrs.delivered != attrs.ask),   # 受けたタスクを結果報告していない（--done と --retire も断る）
        # ブランチに乗っていなくても、先頭がメインブランチに入っていれば失う物は無い（読むために main の commit を開いた
        # 部署が、そのまま残った。2026-10-19 の claude-plugins の見渡し）
        ("no_branch", lambda: not branch and not work.merged(path)),
        ("dirty", lambda: not work.is_clean(path)),
        ("unpushed", lambda: work.unpushed(path)),
        ("not_merged", lambda: not work.merged(path)))
    row["reason"] = next((why for why, hit in reasons if hit()), None)
    if row["reason"] is None:
        row["waiting"] = list(flight.waiting(path, attrs))
        row["reason"] = "waiting" if row["waiting"] else None
    row["removable"] = row["reason"] is None


@dataclasses.dataclass(frozen=True)
class Removers:
    """部署を消す口: 端末（作業場を閉じる・worktree を消す）・git（ブランチを消す）・会話のツール（会話を消す）と、それを呼ぶ環境 env。
    env は claude を呼ぶ環境で、config_dir を書かないアカウントの置き場をこの環境の CLAUDE_CONFIG_DIR で決める。
    打った会話の環境のままにせず、会話の一覧を読んだのと同じ環境を渡す（2026-10-17 に p2 の会話から打った --clean --apply が、main の
    会話を p2 の置き場で探して「No job matching」で断られた）。"""
    term: Term
    git: Git
    chat: CleanChat
    env: Mapping[str, str] | None = None


def retire(row: DeptRow, source: str, label: str, by: Removers) -> Removed:
    """部署の 1 行を消す: 部署の会話（行の former に載った前の会話と、今の会話）を drop_talks で消し、続けて remove で場所と窓と
    ローカルのブランチを消す。by は Removers。会話の一時の置き場を写せない・rm が断る（未 push の commit など）なら、場所も消さない。
    {path, branch, removed, branch_deleted, detail}。"""
    talks = [_end_of(x) for x in row.get("former") or []]
    if row["session"]:
        talks.append((row["session"], row["config_dir"]))
    g = by.git
    ok, notes = drop_talks(talks, source, by)
    if not ok:
        return {"path": row["path"], "branch": row["branch"], "removed": False, "branch_deleted": False, "detail": notes}
    seen = set(g.visited_branches(row["path"])) - {row["branch"]}   # 作業場を消すと reflog も消えるので先に読む
    out = remove(row, source, label, by.term, g)
    if out["removed"]:
        out["detail"] = "。".join(x for x in (out["detail"], tidy_branches(source, seen, g)) if x) or None
    if notes:
        out["detail"] = f"{notes}。{out['detail']}" if out["detail"] else notes
    return out


def _end_of(s: Talk) -> tuple[TalkId, str | None]:
    """会話の一覧の 1 件から、消す会話の (claude rm に渡す id, アカウントの設定のフォルダ)。裏の会話は短い id（id）、手前の会話は sessionId を必ず持つ。"""
    talk = s.get("id") or s.get("sessionId")
    assert talk is not None
    return talk, s.get("config_dir")


def drop_talks(talks: Iterable[tuple[TalkId, str | None]], source: str, by: Removers) -> tuple[bool, str]:
    """会話（_end_of の組）を 1 つずつ消す: 一時の置き場（by.chat.job_tmp）に物が在れば、先に
    source の共通の .git に写し（cleankeep.keep_tmp）、by.chat.remove_session（claude rm。rm は一時の置き場も消す）で消す。部署はそこに残すと
    書いた物を置くことがある。写せない・rm が断る会話が在れば、そこで止める。(全部消せたか, 消した物と止めた訳の文。無ければ空)。書く口。"""
    done: list[str] = []
    for job, config_dir in talks:
        try:
            n, dest = cleankeep.keep_tmp(by.chat.job_tmp(config_dir, job, by.env), source, job, by.git)
        except OSError as e:
            return False, "。".join(done + [f"会話の一時の置き場を写せないので消さない（会話 {job}: {e}）"])
        ok, said = by.chat.remove_session(config_dir, job, base_env=by.env)
        if not ok:
            return False, "。".join(done + [f"{chat.REMOVE_COMMAND} が断った（会話 {job}: {said}）"])
        done.append(f"会話 {job} を消した" + (f"（会話の一時の置き場の {n} 件を {dest} に写した）" if n else ""))
    return True, "。".join(done)


def retire_lost(lost: Lost, source: str, by: Removers) -> tuple[bool, str]:
    """作業場が先に消えた部署（retirelost.find の 1 件。会話は止めてある）の残りを消す: 会話を drop_talks で消し、端末の作業場が
    残っていれば閉じ、メインブランチに入ったローカルのブランチを消す（tidy_branches。作業場が消えると部署のブランチは、どの worktree も
    開いていないブランチになる）。作業場が無いので、retire の remove は呼ばない。写せない・消せない物が在ればそこで止める。
    (消せたか, 訳か消した中身)。書く口。"""
    ok, notes = drop_talks([_end_of(x) for x in lost["sessions"]], source, by)
    done = [notes] if notes else []
    if not ok:
        return False, notes
    if lost["workspace"]:
        try:
            by.term.close_workspace(lost["workspace"])
        except (by.term.Error, OSError) as e:
            return False, "。".join(done + [f"{term.NAME} の作業場 {lost['workspace']} を閉じられない（{e}）"])
        done.append(f"{term.NAME} の作業場 {lost['workspace']} を閉じた")
    swept = tidy_branches(source, (), by.git)
    return True, "。".join(done + ([swept] if swept else []))


def remove(row: CleanRow, source: str, label: str, h: Term = term, g: Git = gitx) -> Removed:
    """候補の 1 行の場所を消し、ローカルのブランチも消す（先頭が行の head〔無ければ pr_head〕と同じときだけ）。
    {path, branch, removed, branch_deleted, detail}。"""
    path = row["path"]
    out: Removed = {"path": path, "branch": row["branch"], "removed": False, "branch_deleted": False, "detail": None}
    try:
        h.remove_worktree(source, path, label)
    except (h.Error, OSError) as e:
        out["detail"] = str(e)
    out["removed"] = not os.path.exists(path) and all(not _same(p.get("path"), path) for p in _safe_list(h, source))
    if not out["removed"]:
        out["detail"] = out["detail"] or "消した後の読み戻しで、場所がまだ在る"
        return out
    try:
        # ブランチに乗っていない場所は、消すローカルのブランチが無い
        # 先頭を読めなかった行は、どの commit とも違う空の字と比べて残す
        out["branch_deleted"] = not row["branch"] or g.delete_branch(source, row["branch"], row.get("head") or row["pr_head"] or "") in (
            "deleted", "absent")
    except gitx.GitError as e:
        out["detail"] = f"場所は消したが、ローカルのブランチ {row['branch']} を消せなかった（{e}）"
    if not out["branch_deleted"] and not out["detail"]:
        out["detail"] = f"場所は消したが、ローカルのブランチ {row['branch']} の先頭が片付けを決めた時と違うので残した"
    return out


def _safe_list(h: Term, source: str) -> list[Place]:
    try:
        return h.worktrees(source)
    except h.Error:
        return []


SWEPT: dict[DeleteEnd, SweepStatus] = {"deleted": "deleted", "absent": "deleted", "moved": "moved"}   # gitx.delete_branch の値 → stale_branches の status


def stale_branches(source: str, apply: bool, g: Git = gitx) -> list[SweptBranch]:
    """どの worktree も開いていないローカルのブランチのうち、先頭がメインブランチ（origin の既定のブランチのローカルの控え）に入っている物
    （gitx.applied_in）を消す（apply が偽なら見立てだけ）。1 行は {branch, status}。status は deleted（消した・もう無い）・would（apply が偽で、
    消せる）・moved（並べた後に先頭が動いたので残した）・failed（git が断った。次に回す）。worktree の並び・ブランチ・メインブランチのどれかを
    読めなければ空（消さない側に倒す）。書く口。"""
    # ブランチを先に読む。worktree を先に読むと、間に git worktree add -b で作られたブランチが「どの worktree も開いていない」に見える
    tips = g.local_branches(source)
    listed = g.listed_worktrees(source)
    try:
        main = g.default_branch(source)
    except gitx.GitError:
        return []
    if not listed or tips is None:
        return []
    opened = {e["branch"] for e in listed if e.get("branch")} | {main}
    out: list[SweptBranch] = []
    for branch, sha in sorted(tips.items()):
        if branch in opened or not g.applied_in(source, sha, f"refs/remotes/origin/{main}"):
            continue
        status: SweepStatus = "would"
        if apply:
            try:
                status = SWEPT[g.delete_branch(source, branch, sha)]
            except gitx.GitError:
                status = "failed"
        out.append({"branch": branch, "status": status})
    return out


def tidy_branches(source: str, own: Iterable[str] = (), g: Git = gitx) -> str:
    """部署を畳んだ後のローカルのブランチの片付け: stale_branches で消し、own（畳んだ部署が乗ったブランチ）のうち残った物を添えた文
    （無ければ空）。書く口。"""
    rows = stale_branches(source, True, g)
    gone = [r["branch"] for r in rows if r["status"] == "deleted"]
    moved = [r["branch"] for r in rows if r["status"] == "moved"]
    failed = [r["branch"] for r in rows if r["status"] == "failed"]
    tips = g.local_branches(source) or {}
    opened = {e["branch"] for e in g.listed_worktrees(source) if e.get("branch")}
    left = sorted(b for b in own if b in tips and b not in opened and b not in moved + failed)
    parts = ([f"メインブランチに入ったローカルのブランチ {'・'.join(gone)} を消した"] if gone else []) + (
        [f"ローカルのブランチ {'・'.join(moved)} は並べた後に先頭が動いたので残した"] if moved else []) + (
        [f"メインブランチに入ったローカルのブランチ {'・'.join(failed)} は git が断ったので残した（次の片付けに回す）"] if failed else []) + (
        [f"部署が乗ったブランチ {'・'.join(left)} はメインブランチに入っていないので残した"] if left else [])
    return "。".join(parts)
