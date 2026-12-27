"""/catchup の --switch。該当ブランチへ切り替える（git switch と、その 1 本の git fetch）。切り替えないときは理由
（未コミットの変更・merge の途中・別の worktree に checkout 済みなど）を行にする。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import NamedTuple, Optional

import filetree
from kit import extcmd, gitremote, localgit
import catchup_fetch
from catchup_node import Node, PullRequest

Branches = Mapping[str, str]  # ローカルのブランチ名 → それを checkout している worktree の path（していなければ ""）


# 並行作業から戻るとき、会話の位置と一緒にローカルのブランチも失われている。--switch を付けると、該当ブランチ
# （PR は head のブランチ、issue は名前に番号を持つローカルのブランチが 1 本のとき）へ git switch で切り替える。
#
# PR のブランチがローカルになければ、origin からその元を 1 本だけ fetch して git switch -c で作って切り替える（実測: ローカルに
# ないブランチで「gh pr checkout で取れる」と案内して止まり、戻るツールなのに戻れなかった）。作る名前と元は
# gh pr checkout と同じ——同じリポジトリの PR は refs/heads/<head> を origin/<head> に取って追跡させ、fork の
# PR は refs/pull/N/head を取って <head>（head が base の既定ブランチ名なら <fork の owner>/<head>）に作り、
# branch.<名前>.remote / merge を gh と同じ値にする。ローカルにあるブランチは fetch でも動かさない（更新するのは
# origin/<head> の追跡 ref だけ。pull・merge・stash・commit・gh pr checkout はしない）。ローカルの origin/<head> の
# ref を見るだけで作らないのは、fetch していない ref は古いから（--no-guess もそのため）。issue は origin を
# 探さない（番号で origin のブランチを選ぶのは当て推量）。fetch は端末に認証を聞かない（GIT_TERMINAL_PROMPT=0）
# ので、認証が要る origin では固まらず失敗して理由が行に出る。
#
# 追跡ファイルに未コミットの変更があれば切り替えない。git は衝突しない限り黙って持ち越す（実測: exit 0 で
# ` M a.txt` が次のブランチに付いて来る）ので、別のブランチに commit する事故の元になる。未追跡だけなら切り替える
# （git は失われる変更を作らない。衝突すれば拒む）。ignored のファイルは git 自身に守らせる
# （--no-overwrite-ignore。既定は警告なしに置き換え、git のどこにも残らない）。
#
# 成否は git の終了コードでなく前後のブランチ名で決める——post-checkout hook が非 0 を返すと終了コードも
# 非 0 だが HEAD は既に切り替えている。
#
# fork の PR は名前だけでは切り替えない——fork の head が trunk / main のような名前で来るのは普通で、名前一致で
# 切り替えると別物のブランチに「居る」と申告する。ローカルのブランチが PR の head の commit を含むときだけ切り替える
# （gh pr checkout で取ったブランチは head の commit を持っているので通る）。逆向き（ローカルの先端が head の
# 先祖）は見ない——fork の head は base から切られているのでローカルの main が先祖になり、head が main の
# fork PR でローカルの main に切り替えてしまう（実測）。gh pr checkout は fork の head が base の既定ブランチと
# 同名のとき <fork の owner>/<head> の名前で取るので、その名前を先に探す。
#
# 切り替える前に merge / rebase / cherry-pick の途中でないことを git の印（MERGE_HEAD 等）で見る。衝突を解決し
# 終えた merge は普通の staged 変更に見え、「commit か stash」と助言すると stash が MERGE_HEAD を消す。

STDERR_LINES = 4  # git の言い分を出す行数。拒否文の 1 行目は総称で、邪魔している path は 2 行目以降
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
# ローカルにないブランチの元を 1 本 fetch するのに待つ秒数。fetch は殺しても ref を書きかけにしない（ref は転送の
# 最後にまとめて更新される）ので、switch と違って timeout を付ける
FETCH_TIMEOUT = 120
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0"}  # 認証を端末に聞かず失敗する（stdin は閉じてあるが git は /dev/tty で聞く）


def local_branches(cwd: Optional[str] = None) -> tuple[Optional[Branches], Optional[str]]:
    """(ローカルのブランチ名 → それを checkout している worktree の path（していなければ ""）, 今のブランチ名
    （detached なら ""）)。読めなければ (None, None)。for-each-ref 1 回で全部取る。
    %(refname:short) は同名のタグがあると heads/x になる（実測）ので、%(refname) から refs/heads/ を剥ぐ。"""
    out = localgit.git("for-each-ref", "--format=%(HEAD)\t%(refname)\t%(worktreepath)",
                        "refs/heads/", cwd=cwd)
    if out is None:
        return None, None
    found: dict[str, str] = {}
    current = ""
    for line in out.splitlines():
        mark, ref, path = (line.split("\t") + ["", ""])[:3]
        if not ref.startswith("refs/heads/"):
            continue
        name = ref[len("refs/heads/"):]
        found[name] = path.strip()
        if mark == "*":
            current = name
    return found, current


def issue_branch(num: int, branches: Collection[str]) -> tuple[Optional[str], str]:
    """issue の切り替える先。名前に番号を持つローカルのブランチが 1 本のときだけ（this の解決と同じ規則の逆向き。
    0 本・2 本以上なら切り替えない）。戻り値は (名前 or None, 切り替えない理由)。"""
    hits = sorted(b for b in branches if catchup_fetch.branch_number(b) == num)
    if len(hits) == 1:
        return hits[0], ""
    if not hits:
        return None, f"名前に #{num} を持つローカルのブランチはない"
    return None, (f"名前に #{num} を持つローカルのブランチが {len(hits)} 本ある（{', '.join(hits)}）。"
                  "どれかを選んで手で git switch する")


def contains_head(branch: str, oid: Optional[str], cwd: Optional[str] = None) -> Optional[bool]:
    """ローカルの branch が commit oid を含む（先端かその先祖）か。True／False／None（oid をローカルに持っていない）。"""
    if not oid or not localgit.has_commit(oid, cwd):
        return None
    return localgit.git("merge-base", "--is-ancestor", oid, f"refs/heads/{branch}", cwd=cwd) is not None


def in_progress(top: str) -> Optional[bool]:
    """merge / rebase / cherry-pick / revert の途中か。git が置く印の有無で見る（git 1 回）。読めなければ None。"""
    out = localgit.git("rev-parse", *(a for n in IN_PROGRESS for a in ("--git-path", n)), cwd=top)
    if out is None:
        return None
    return any(os.path.exists(os.path.join(top, p)) for p in out.splitlines() if p)


def tree_blocker(text: Optional[str], nxt: str) -> tuple[Optional[str], int]:
    """git status --porcelain -z の出力から、切り替えるのを止める理由と未追跡の件数を返す。(理由 or None, 未追跡の数)。
    text が None（読めない・timeout）なら止める——空と同じに扱うと、状態を測れないまま切り替える（fail-open）。
    nxt は片付けた後の一手。ローカルにあるブランチなら git switch <名前> だが、origin から作るブランチはまだない
    （git switch は失敗するか、古い追跡 ref から DWIM で作る）ので、呼び手が「もう一度 /catchup」を渡す。"""
    if text is None:
        return "ローカルの状態が読めないので切り替えない", 0
    rows = filetree.porcelain_records(text)
    tracked = [r for r in rows if r.xy != "??"]
    untracked = len(rows) - len(tracked)
    if tracked:
        return (f"追跡ファイルに未コミットの変更 {len(tracked)} 件があるので切り替えない（git は持ち越せるが、"
                f"別のブランチに commit する事故になるので止めた。自分の編集か確かめてから commit か stash → "
                f"{nxt}）"), untracked
    return None, untracked


def switch_blocker(top: str, target: str, worktree: Optional[str], nxt: str) -> tuple[Optional[str], int]:
    """切り替える直前にローカルを見て、止める理由（なければ None）と未追跡の件数を返す。理由は「ブランチ <名前>: 」の
    後ろに置く形。安い判定から順に見て、最後が git status（worktree は for-each-ref で既に取れている）。"""
    if worktree:
        if os.path.isdir(worktree):
            return f"別の worktree に checkout 済み: {worktree}（そこで続ける）", 0
        return (f"worktree {worktree} に checkout 済みだが、その dir がない"
                f"（git worktree prune → git switch {target} で切り替えられる）"), 0
    busy = in_progress(top)
    if busy is None:
        return "ローカルの状態が読めないので切り替えない", 0
    if busy:
        return ("merge / rebase / cherry-pick / revert の途中なので切り替えない"
                "（終えるか --quit で止める。別に取るなら git worktree add）"), 0
    # submodule の変更は switch がそのまま持ち越すので数えない
    return tree_blocker(localgit.git("status", "--porcelain", "-z", "--ignore-submodules=all", cwd=top), nxt)


def git_notes(err: str, failed: bool = False) -> list[str]:
    """git switch の stderr から、行に添える言い分。成功なら Switched to 以外（置き去りの commit・origin より
    遅れ・hook の出力）、失敗なら拒否文を Please / Aborting の手前まで（1 行目は総称で、邪魔している path は
    2 行目以降）。どちらも STDERR_LINES 行まで。"""
    notes = [ln.rstrip() for ln in err.splitlines() if ln.strip() and not ln.startswith("Switched to")]
    if failed:
        notes = notes[:next((i for i, n in enumerate(notes) if n.startswith(("Please", "Aborting"))),
                            len(notes))]
    return notes[:STDERR_LINES]


def pull_ref(num: int) -> str:
    """PR の head を GitHub が置く ref。fetch する元であり、branch.<ブランチ>.merge に書く値でもある——
    2 つが食い違うと追跡先が壊れるので、同じ 1 か所から取る。"""
    return f"refs/pull/{num}/head"


def pr_branch_names(head_ref: str, fork: Optional[str], default: str) -> tuple[list[str], Optional[str]]:
    """PR の head をローカルで探す名前の列と、どれもないときに作る名前（決められないなら None）。gh pr checkout と
    同じ——fork の PR は前に gh が付けた <fork の owner>/<head> も探すが、作るのは <head>。head が base の
    既定ブランチ名（main など）なら素の <head> は使わない（ローカルの main は base 側のブランチで fork の main とは
    別物。gh もその名前では作らない）ので <fork の owner>/<head> を作り、消えた fork でそれがなければ
    作る名前がない。"""
    if not fork:
        return [head_ref], head_ref
    prefixed = [f"{fork.split('/', 1)[0]}/{head_ref}"] if fork != catchup_fetch.GONE else []
    if default and head_ref == default:
        return prefixed, (prefixed[0] if prefixed else None)
    return prefixed + [head_ref], head_ref


def fetch_source(top: str, num: int, node: PullRequest, fork: Optional[str]) -> str:
    """ローカルにない PR のブランチの元を origin から 1 本だけ fetch する。戻り値は switch -c の元。取れなければ切り替えない（_Stay）。
    同じリポジトリの PR は refs/heads/<head> を origin/<head> へ（ブランチはそれを追跡する）、fork の PR は
    refs/pull/N/head を FETCH_HEAD へ取り、その commit の oid を元にする（FETCH_HEAD は worktree に 1 つの
    file で、他のセッションの fetch が書き換えるので名前では使わない）。"""
    head_ref = node.head_ref
    spec = pull_ref(num) if fork else f"+refs/heads/{head_ref}:refs/remotes/origin/{head_ref}"
    done = localgit.run("fetch", "--no-tags", "origin", spec, cwd=top, timeout=FETCH_TIMEOUT, env=NO_PROMPT)
    if done.code != 0:
        raise _Stay(*_fetch_failure(done, num, node, fork))
    if not fork:
        # 完全名で渡す。短縮名 origin/<head> はローカルに同名のブランチかタグがあると ambiguous で拒まれる（実測）
        return f"refs/remotes/origin/{head_ref}"
    oid = (localgit.git("rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}", cwd=top) or "").strip()
    if not oid:
        raise _Stay(f"origin から取った {pull_ref(num)} の commit が読めない")
    return oid


def _fetch_failure(done: extcmd.Done, num: int, node: PullRequest, fork: Optional[str]) -> list[str]:
    """git fetch が失敗した訳の行の列（code が None は起動できない・時間切れ）。"""
    if done.code is None:
        return [f"origin から取れなかった（{done.err}）"]
    if "couldn't find remote ref" not in done.err:
        return ["origin から取れなかった（git fetch が失敗）", *_indented(git_notes(done.err, failed=True))]
    if fork:
        return [f"origin に {pull_ref(num)} がない（origin は GitHub の base リポジトリか）"]
    gone = {"MERGED": "PR は merge 済みで、ブランチは削除済み", "CLOSED": "PR は close 済みで、ブランチは削除済み"
            }.get(node.state, "PR は open のままブランチだけが消えている")
    return [f"ローカルになく、origin にももうない（{gone}）。中身は git fetch origin "
            f"{pull_ref(num)} → git switch -c {node.head_ref} FETCH_HEAD で取れる"]


def track_fork(top: str, branch: str, num: int, node: PullRequest, fork: str, origin: str) -> list[str]:
    """fork の PR から作ったブランチの追跡先を gh pr checkout と同じにする——PR が maintainer の push を許していれば
    fork の URL の refs/heads/<head>（pull も push もそこへ）、そうでなければ origin の refs/pull/N/head（pull は
    効き、push は上流名が違うので git が拒む）。書けなかった key を返す。"""
    remote, merge = "origin", pull_ref(num)
    if node.maintainer_can_modify and fork != catchup_fetch.GONE:
        remote, merge = gitremote.swap_repo(origin, fork), f"refs/heads/{node.head_ref}"
    return [k for k, v in (("remote", remote), ("pushRemote", remote), ("merge", merge))
            if localgit.git("config", f"branch.{branch}.{k}", v, cwd=top) is None]


def branch_state(cwd: Optional[str] = None) -> tuple[Optional[str], Optional[Branches], Optional[str]]:
    """(ルート, ローカルのブランチの一覧, 今のブランチ)。ルートがなければ (None, None, None)。"""
    top = localgit.repo_top(cwd)
    # ブランチの一覧と今のブランチは同じ for-each-ref 1 回で取る。一覧が読めなかったときだけ、位置を単独で聞く
    branches, cur = local_branches(top) if top else (None, None)
    if top and branches is None:
        cur = localgit.current_branch(top)
    return top, branches, cur


def where_now(top: Optional[str], cur: Optional[str]) -> str:
    """切り替えなかった行の末尾に添える、今の位置。"""
    return ("ローカルに git の checkout がない" if not top
            else "ローカルの位置は読めない" if cur is None
            else f"ローカルは {cur or 'detached HEAD'} のまま")


def git_switch(top: str, target: str, args: Iterable[str]) -> tuple[bool, extcmd.Done]:
    """git switch を打つ。戻り値は (target に切り替えられたか, git の答え)。成否は前後のブランチ名で決める。"""
    # 書く操作は timeout で殺さない——途中で殺すと HEAD は元のまま file だけ書き換わり、index.lock が残る
    # （実測: smudge filter に sleep を仕込んで 15 秒で殺した）
    done = localgit.run("switch", "--no-guess", "--no-overwrite-ignore", *args, cwd=top, timeout=None)
    moved = localgit.current_branch(top) == target
    if moved:
        # プロセスの cwd の階層が切り替えた先のブランチにないと消え、以後の cwd なしの git が全部落ちる
        # （render_local が「持っていない」「変更なし」と嘘を出す）。ルートに寄せる
        try:
            os.getcwd()
        except FileNotFoundError:
            os.chdir(top)
    return moved, done


def moved_line(head: str, cur: Optional[str], untracked: int) -> str:
    line = head + f"{cur or '（detached）'} から切り替えた"
    return line + (f"（未追跡 {untracked} 件は持ち越した）" if untracked else "")


class _Stay(Exception):
    """切り替えない。lines は見出しに出す訳の行（1 行目が訳、後ろは git の言い分）。判定の側は訳だけを投げ、今の位置は
    here が添える。"""

    def __init__(self, *lines: str) -> None:
        super().__init__(lines[0])
        self.lines = lines

    def here(self, top: Optional[str], cur: Optional[str]) -> list[str]:
        """今どこに居るかを 1 行目の末尾に必ず添えた行——ないと読む手が推測で書く（実測: 別のブランチに居るのに
        「ローカルは main のまま」と報告した）。"""
        return [self.lines[0] + f"（{where_now(top, cur)}）", *self.lines[1:]]


class _Goal(NamedTuple):
    """切り替える先。"""
    target: str           # ローカルのブランチ名
    pr: Optional[PullRequest]  # issue なら None
    fresh: bool           # ローカルになく、origin から取って作るか
    fork: Optional[str]   # PR の head が別の fork なら、その名前（GONE も入る）
    who: str              # fork の呼び名（fork でなければ ""）

    @property
    def label(self) -> str:
        return f"ブランチ {self.target}: "


def switch_branch(owner: str, name: str, num: int, node: Node, cwd: Optional[str] = None) -> tuple[list[str], Optional[str]]:
    """--switch のとき、該当ブランチへ git switch で切り替える。PR のブランチがローカルになければ origin から取って作る。
    戻り値は (見出しに足す行, 居るブランチ名 or None)。居る＝切り替えた、または既に居た（末尾にローカルのセクションを
    出す）。切り替えない理由は行に書く——黙って何もしないことはない。"""
    top, branches, cur = branch_state(cwd)
    try:
        if not top:
            raise _Stay("ブランチ: 切り替えない")
        url = gitremote.origin_url(top)
        fork = _head_fork(node, owner, name, url)
        known = _readable(branches)
        goal = _goal(node, num, known, fork)
        if goal.pr and goal.fork and not goal.fresh:
            _require_pr_head(goal, num, goal.pr, top)
        if cur == goal.target:
            return [goal.label + "既にチェックアウトしている"], goal.target
        # 片付けた後の一手。origin から作るブランチはまだないので git switch では取れない
        nxt = f"もう一度 /catchup {num}（機械が origin から取って作る）" if goal.fresh else f"git switch {goal.target}"
        untracked = _require_switchable(top, goal.target, known, nxt)
        return _switch(top, cur, url or "", num, goal, untracked), goal.target
    except _Stay as stay:
        return stay.here(top, cur), None


def switch_to_branch(name: str, cwd: Optional[str] = None) -> tuple[list[str], bool]:
    """ブランチ名で呼ばれたとき、そのブランチへ git switch で切り替える（仕様の原則 1）。ローカルになく origin にだけ有れば
    origin/<name> を追跡するブランチを作って切り替える。止まる条件は PR のブランチと同じ（switch_blocker）。戻り値は
    (見出しに足す行, 切り替えた・既に居たか)。"""
    top, branches, cur = branch_state(cwd)
    label = f"ブランチ {name}: "
    try:
        if not top:
            raise _Stay("ブランチ: 切り替えない")
        known = _readable(branches)
        fresh = name not in known
        if cur == name:
            return [label + "既にチェックアウトしている"], True
        untracked = _require_switchable(top, name, known, f"git switch {name}")
        args = ("--track", "-c", name, "--", f"origin/{name}") if fresh else ("--", name)
        moved, done = git_switch(top, name, args)
        if not moved:
            raise _Stay(label + _refusal(done, fresh, "origin には有るが"))
    except _Stay as stay:
        return stay.here(top, cur), False
    made = f"ローカルになかったので origin/{name} から作って " if fresh else ""
    return [moved_line(label + made, cur, untracked), *_indented(git_notes(done.err))], True


def _indented(notes: Iterable[str]) -> list[str]:
    return ["    " + n for n in notes]


def _readable(branches: Optional[Branches]) -> Branches:
    """ローカルのブランチの一覧。読めていなければ切り替えない。"""
    if branches is None:
        raise _Stay("ブランチ: ローカルのブランチ一覧が読めないので切り替えない")
    return branches


def _require_switchable(top: str, target: str, branches: Branches, nxt: str) -> int:
    """切り替えてよいローカルかを確かめ、未追跡の件数を返す。"""
    block, untracked = switch_blocker(top, target, branches.get(target), nxt)
    if block:
        raise _Stay(f"ブランチ {target}: {block}")
    return untracked


def _refusal(done: extcmd.Done, fresh: bool, source: str) -> str:
    """git switch で移れなかった訳。source は、作るときの元の言い方。"""
    verb = "作れなかった" if fresh else "切り替えられなかった"
    if done.code is None:
        return f"{verb}（{done.err}）"
    return verb + (f"（{source} git switch -c が拒んだ）" if fresh else "（git switch が拒んだ）")


def _head_fork(node: Node, owner: str, name: str, url: Optional[str]) -> Optional[str]:
    """origin がどちらのリポジトリかを見て、PR の head が別の fork ならその名前を返す（なければ None）。origin が
    どちらでもなければ切り替えない。"""
    fork = catchup_fetch.fork_of(node, owner, name) if isinstance(node, PullRequest) else None
    # 三角 workflow（origin が自分の fork で、PR の head がその fork）ならローカルは head の側。名前一致でよく、
    # ローカルになければ同じリポジトリの PR と同じく origin の refs/heads/<head> から作る
    if fork and fork != catchup_fetch.GONE and gitremote.origin_is(url, *fork.split("/", 1)):
        return None
    if not gitremote.origin_is(url, owner, name):
        raise _Stay(f"ブランチ: ローカルの origin が {owner}/{name} でない（{url or 'origin がない'}）ので切り替えない")
    return fork


def _require_pr_head(goal: _Goal, num: int, node: PullRequest, top: str) -> None:
    """fork の PR で、既にあるローカルのブランチが PR の head を含むことを確かめる。"""
    has = contains_head(goal.target, node.head_oid, top)
    if has:
        return
    why = ("とは照合できない（PR の head の commit をローカルに持っていない）" if has is None
           else "は PR の head の commit を含まない（別物か、head より古い）")
    raise _Stay(goal.label + f"{goal.who} のブランチ。ローカルの {goal.target} {why}ので切り替えない。"
                f"gh pr checkout {num} で取り直せる")


def _goal(node: Node, num: int, branches: Collection[str], fork: Optional[str]) -> _Goal:
    """切り替える先を決める。PR は番号では探さない——別のブランチに切り替えるのは危ない。名前は gh pr checkout と同じ。"""
    who = "" if not fork else (catchup_fetch.GONE if fork == catchup_fetch.GONE else f"fork {fork}")
    if not isinstance(node, PullRequest):
        target, why = issue_branch(num, branches)
        if target is None:
            raise _Stay(f"ブランチ: {why}")
        return _Goal(target, None, False, fork, who)
    head_ref = node.head_ref
    names, make = pr_branch_names(head_ref, fork, node.default_branch)
    target = next((n for n in names if n in branches), None)
    if target is not None:
        return _Goal(target, node, False, fork, who)
    if make is None:
        raise _Stay(f"ブランチ {head_ref}: {who} の PR で head が既定ブランチ名なので、作る名前を決められない"
                    f"（git fetch origin {pull_ref(num)} → git switch -c <名前> FETCH_HEAD で取る）")
    return _Goal(make, node, True, fork, who)


def _switch(top: str, cur: Optional[str], url: str, num: int, goal: _Goal, untracked: int) -> list[str]:
    """守りを全部通った後で切り替える（goal.fresh なら origin から取って作る）。戻り値は見出しに足す行。"""
    args, made = _create_args(top, num, goal.pr, goal) if goal.pr and goal.fresh else (("--", goal.target), "")
    moved, done = git_switch(top, goal.target, args)
    if not moved:
        refused = _refusal(done, goal.fresh, "origin からは取れたが")
        raise _Stay(goal.label + refused, *(_indented(git_notes(done.err, failed=True)) if done.code is not None else []))
    notes = git_notes(done.err)
    failed_keys = track_fork(top, goal.target, num, goal.pr, goal.fork, url) if goal.pr and goal.fork and goal.fresh else []
    if failed_keys:
        notes.append(f"追跡先を書けなかった（branch.{goal.target}.{' / '.join(failed_keys)}）")
    return [moved_line(goal.label + made, cur, untracked), *_indented(notes)]


def _create_args(top: str, num: int, node: PullRequest, goal: _Goal) -> tuple[Sequence[str], str]:
    """ローカルにないブランチの元を origin から取り、作るための git switch の引数と、どこから作ったかの言い方を返す。"""
    # guard を全部通ってから fetch する——止まるツリーのために origin を叩かない
    try:
        src = fetch_source(top, num, node, goal.fork)
    except _Stay as fail:
        raise _Stay(goal.label + fail.lines[0], *fail.lines[1:]) from None
    if goal.fork:
        # この言い方は「）」で閉じるので、続く「から」の前に空白を置かない
        return ("-c", goal.target, "--", src), f"ローカルになかったので PR の head（origin の {pull_ref(num)}。{goal.who}）から作って "
    return ("--track", "-c", goal.target, "--", src), f"ローカルになかったので origin/{node.head_ref} から作って "
