"""git への口。dispatch で git を呼ぶのはこの口（gitx と、役目で分けた gitcore・gitattrs・gitland）だけ。

作業場は元の clone の git worktree（作る・消すは herdr の口。herdr.py）。worktree は中身（objects・refs・stash）を元の clone と
共有するので、ローカルの作業の判定は「その worktree の HEAD とそのブランチ」に絞る（ほかのブランチや元の clone の作業を数えない）。

部署の属性（役・アカウント・依頼元など）は、部署（worktree）ごとの git の設定 `company.<名前>` に置く（worktree_attrs・
enable_worktree_config・set_worktree_attr）。値は元の clone の `.git/worktrees/<部署>/config.worktree` に入り、ほかの部署と元の clone に
混ざらず、commit されず、`git worktree remove` で一緒に消える（会社の形の設計 4.2）。

部署の属性の読み書き（gitattrs.py）と、メインブランチに入れる・リベースする書く部品（gitland.py）、土台のエラーと起動（gitcore.py）は
別のモジュールに在り、この口が同じ名前で出し直す（モジュールそのものが口なので。ほかのモジュールは出し直さない）。

書く関数は fetch・fast_forward・fast_forward_to・`reset_keep`・drop_stray_upstreams・delete_branch・enable_worktree_config・set_worktree_attr・unset_worktree_attr・exclude と、
メインブランチに入れる（取り込みのコマンド）ための push・drop_remote・advance_branch・add_detached・remove_detached と、メインブランチが先に
進んだブランチをリベースするための rebase・rebase_continue・rebase_abort・add_path・push_rebased と、入れた commit を戻すための revert_range で、
呼んでよいノードはチェック（tests/fences.py の D4 の表 WRITES）が構文木で見る。
"""

from __future__ import annotations

import codecs
import os
import re
import subprocess
import typing

from kit import filex
import gitcore

# gitx はモジュールそのものが git の口（Ports.git）で、呼ぶ側と試験の偽物（tests/fakegit.py）は gitx の名前で呼ぶ。役目で分けた先の名前を、ここから出し直す
from gitattrs import (
    ATTR, CONFIG_LOCKED, CONFIG_PAUSE, CONFIG_TRIES, DESK_ONLY, EPHEMERAL, INHERITED, MAIN_ID, OWN_ID, PERSISTENT,
    drop_copied_attrs, enable_worktree_config, former_names, inherited, inherited_desk, inherited_names, inherited_since,
    set_worktree_attr, shape_attrs, unset_worktree_attr, worktree_attrs, worktree_id
)
from gitcore import (
    AttrError, GitDir, GitError, is_ancestor, rev
)
from gitland import (
    REBASE_OPTS, add_detached, add_path, advance_branch, conflicted, detach, drop_remote, keep_commit, push, push_rebased,
    rebase, rebase_abort, rebase_continue, rebase_onto, rebasing, remove_detached, remove_worktree, reset_to, revert_range,
    save_changes
)

if typing.TYPE_CHECKING:
    from gittypes import DeleteEnd
    from depttypes import FollowStatus
    from collections.abc import Callable, Collection, Container, Iterable, Sequence
    from kit.cmdrun import Runner
    from porttypes import Worktree


# git@host:o/r.git・ssh://git@host/o/r.git・https://host/o/r(.git)・ローカルのパス（Windows では C:\…\o\r.git）の末尾 2 つを OWNER/NAME として取る
_REPO = re.compile(r"[:/\\]([^/:\\]+)[/\\]([^/\\]+?)(?:\.git)?[/\\]?$")


def branch(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """今のブランチの名前。ブランチに居ない（detached）・git でない時は None。"""
    return gitcore.run_git(cwd, ["branch", "--show-current"], runner) or None


def is_clean(cwd: str, runner: Runner = gitcore.default_runner) -> bool:
    """未コミットの変更も、git にまだ足していない新しいファイルも無いか。読めない時は、汚れているとみなす（消さない側に倒す）。

    .gitignore に当たるファイル（.env.local など、写し元から作り直せるローカルだけのファイル）は数えない。
    """
    out = gitcore.run_git(cwd, ["status", "--porcelain"], runner)
    return out == ""


def origin_repo(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """origin の OWNER/NAME。origin が無い・git でない時は None。"""
    url = gitcore.run_git(cwd, ["remote", "get-url", "origin"], runner)
    m = _REPO.search(url) if url else None
    return f"{m.group(1)}/{m.group(2)}" if m else None


def origin_url(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """origin の URL そのもの。無ければ None。"""
    return gitcore.run_git(cwd, ["remote", "get-url", "origin"], runner)


def fetch(cwd: str, branch: str, runner: Runner = gitcore.default_runner) -> None:
    """origin のそのブランチだけを取り、origin/<ブランチ> を今の head に揃える（git fetch の、決まった remote のブランチを取る時の
    remote-tracking のブランチの更新）。origin にブランチが無ければ GitError。書く口。"""
    gitcore.must_past_records(["git", "-C", cwd, "fetch", "--quiet", "origin", branch], runner)


def fast_forward(cwd: str, branch: str, runner: Runner = gitcore.default_runner) -> FollowStatus:
    """そのブランチを開いている worktree（cwd）で、ローカルのブランチが origin/<ブランチ> の祖先なら fast-forward だけする。書く口。
    current（もう同じ）・updated（fast-forward した）・local_only（ローカルにしか無い commit が有るので動かさない）のどれか。
    未コミットの変更と重なって git が断れば GitError（変更は消さない）。"""
    if gitcore.run_git(cwd, ["rev-parse", "HEAD"], runner) == gitcore.run_git(cwd, ["rev-parse", f"refs/remotes/origin/{branch}"], runner):
        return "current"
    if not gitcore.is_ancestor(cwd, "HEAD", f"refs/remotes/origin/{branch}", runner):
        return "local_only"
    gitcore.must(["git", "-C", cwd, "merge", "--ff-only", "--quiet", f"refs/remotes/origin/{branch}"], runner)
    return "updated"


def fast_forward_to(cwd: str, ref: str, runner: Runner = gitcore.default_runner) -> FollowStatus:
    """worktree（cwd）の今のブランチを、ref（例 refs/remotes/origin/main）の先頭を含むところまで fast-forward だけする。書く口。
    current（もう ref の先頭を含む）・updated（fast-forward した）・local_only（ref に無い commit が有るので動かさない）のどれか。
    未コミットの変更と重なって git が断れば GitError（変更は消さない）。ref が読めなければ GitError。"""
    if not gitcore.run_git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner):
        raise gitcore.GitError(f"{cwd}: {ref} が無い")
    if gitcore.is_ancestor(cwd, ref, "HEAD", runner):
        return "current"
    if not gitcore.is_ancestor(cwd, "HEAD", ref, runner):
        return "local_only"
    gitcore.must(["git", "-C", cwd, "merge", "--ff-only", "--quiet", ref], runner)
    return "updated"


def reset_keep(cwd: str, branch: str, runner: Runner = gitcore.default_runner) -> None:
    """そのブランチを開いている worktree（cwd）を、origin/<ブランチ> へ `git reset --keep` で揃える。書く口。
    作者が force-push して、ローカルの HEAD が origin の祖先でなくなったときだけ使う（呼ぶ側が、HEAD が前に送った時の head と同じで、
    場所がきれいなことを確かめてから）。--keep は、未コミットの変更と重なるなら git が断る（変更は消さない）。"""
    gitcore.must(["git", "-C", cwd, "reset", "--quiet", "--keep", f"refs/remotes/origin/{branch}"], runner)


def is_main_worktree(cwd: str, runner: Runner = gitcore.default_runner) -> bool | None:
    """cwd が、linked worktree でなく本体の checkout か（`git rev-parse` の git-dir と git-common-dir が同じ）。読めなければ None。"""
    out = gitcore.run_git(cwd, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"], runner)
    lines = (out or "").splitlines()
    if len(lines) != 2:
        return None
    return filex.same(lines[0], lines[1])


def head_sha(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """その worktree の HEAD の commit。読めなければ None。"""
    return gitcore.run_git(cwd, ["rev-parse", "HEAD"], runner) or None


def delete_branch(source: str, branch: str, expected_sha: str, runner: Runner = gitcore.default_runner) -> DeleteEnd:
    """元の clone のローカルのブランチを消す。先頭が expected_sha（PR の head）と同じときだけ消す。書く口。
    deleted・moved（先頭が違うので消さない）・absent（もう無い）のどれか。どこかの worktree が開いているブランチは git が断る（GitError）。"""
    now = gitcore.run_git(source, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], runner)
    if not now:
        return "absent"
    if now != expected_sha:
        return "moved"
    gitcore.must_past_records(["git", "-C", source, "branch", "--quiet", "-D", branch], runner)
    return "deleted"


def drop_stray_upstreams(source: str, branches: Iterable[str | None], runner: Runner = gitcore.default_runner) -> list[tuple[str, str]]:
    """ローカルのブランチ（branches）のうち、upstream（git の設定 branch.<名前>.merge）が別の名前のブランチ（origin/main など）を指す物の
    upstream を外す（git branch --unset-upstream）。書く口。外したブランチと、外す前に指していた ref の [(ブランチ, ref)] を返す。

    git の worktree add -b <ブランチ> <場所> origin/main は、branch.autoSetupMerge の既定（true）で、新しいブランチの upstream を
    origin/main にする（https://git-scm.com/docs/git-config#Documentation/git-config.txt-branchautoSetupMerge ）。そのまま引数なしの
    git push を、push.default が upstream の設定で打つと、部署のブランチが main に入る（https://git-scm.com/docs/git-config#Documentation/git-config.txt-pushdefault 。
    既定の simple は名前の違う push を断るので、今は入らない）。外した後は、同じ名前の origin のブランチだけを upstream に持つ形
    （autoSetupMerge の simple と同じ）になる。同じ名前のブランチを指す upstream（PR のブランチの origin/<ブランチ>）は残す。
    設定を読めなければ外さない（空を返す）。1 つ外せなくても、ほかは外す（外せた物だけを返す）。"""
    raw = gitcore.run_git(source, ["config", "-z", "--get-regexp", r"^branch\..*\.merge$"], runner)
    merges = {}
    for item in (raw or "").split("\0"):
        key, _, value = item.partition("\n")
        if key.startswith("branch.") and key.endswith(".merge"):
            merges[key[len("branch."):-len(".merge")]] = value
    dropped = []
    for b in dict.fromkeys(x for x in branches if x):
        ref = merges.get(b)
        if ref and ref != f"refs/heads/{b}" and gitcore.run_git(source, ["branch", "--unset-upstream", b], runner) is not None:
            dropped.append((b, ref))
    return dropped


def stashed(cwd: str, branch: str | None, runner: Runner = gitcore.default_runner) -> bool:
    """そのブランチの上で作った stash が有るか。branch の None は、ブランチに乗っていない HEAD（branch() の答えをそのまま渡せる）。stash は worktree の間で共有なので、stash の記録の「WIP on <ブランチ>:」「On <ブランチ>:」で絞る。
    ブランチに乗っていない HEAD の stash は、題からはどの worktree の物かを見分けられないので、ほかの worktree の物も数える。読めない時は、有るとみなす（消さない側に倒す）。"""
    out = gitcore.run_git(cwd, ["stash", "list", "--format=%gs"], runner)
    if out is None:
        return True
    on = branch or "(no branch)"   # git が stash の題に書く、ブランチに乗っていない HEAD の名前（git の builtin/stash.c）
    return any(line.startswith((f"WIP on {on}: ", f"On {on}: ")) for line in out.splitlines())


# HEAD の reflog の 1 行（reflog show --date=unix --format=%gd%x09%gs）のうち、ブランチを替えた行（git checkout・git switch が書く）
_CHECKOUT = re.compile(r"^HEAD@\{(\d+)\}\tcheckout: moving from (\S+) to (\S+)$")


def visited_branches(cwd: str, runner: Runner = gitcore.default_runner) -> dict[str, int]:
    """その worktree の HEAD が居たことのあるブランチ → 最後にそこへ移った・そこから移った時刻（unix 秒）。HEAD の reflog は worktree ごとの
    記録（.git/worktrees/<id>/logs/HEAD）で、ブランチを替えた行の、移る前と移った先の名前を取る（ブランチに居なかった間の commit の id も
    混ざるが、PR のブランチの名前とは当たらない）。reflog が無い・読めないときは空（reflog の行は git gc が既定で 90 日〔指す commit がどこからも辿れない行は 30 日〕で消し、core.logAllRefUpdates が
    false なら書かれない）。"""
    out = gitcore.run_git(cwd, ["reflog", "show", "--date=unix", "--format=%gd%x09%gs", "HEAD", "--"], runner)
    got: dict[str, int] = {}
    for line in (out or "").splitlines():
        m = _CHECKOUT.match(line)
        if m:
            at = int(m.group(1))
            for name in m.group(2, 3):
                got[name] = max(got.get(name, 0), at)
    return got


def unpushed(cwd: str, runner: Runner = gitcore.default_runner, landed: Callable[[], object] | None = None) -> bool:
    """その worktree に、ローカルにしか無い作業があるか。読めない時は、有るとみなす（消さない側に倒す）。

    HEAD の上の、どの remote のブランチにも入っていない commit（ブランチに乗っていない HEAD も同じ）と、今のブランチの上で作った stash を数える。
    ほかのブランチ（元の clone のブランチなど）は数えない。worktree はブランチと stash を元の clone と共有するため。
    landed（引数なしで呼ぶ関数）が真を返せば、その commit は数えない（マージ済みの PR に入った commit は GitHub に残る。マージの後に head の
    ブランチが消され、ローカルの origin/<ブランチ> の控えも fetch --prune で消えると、remote のどのブランチにも入っていない形になる）。
    """
    out = gitcore.run_git(cwd, ["rev-list", "-n", "1", "HEAD", "--not", "--remotes"], runner)
    if out is None or out != "" and not (landed and landed()):
        return True
    return stashed(cwd, branch(cwd, runner), runner)


def ignored_files(cwd: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """git が追わないファイル（.gitignore に当たるもの）。丸ごと無視したフォルダ（node_modules など）は中を数えない。"""
    out = gitcore.run_git(cwd, ["ls-files", "--others", "--ignored", "--exclude-standard", "--directory"], runner)
    return sorted(line for line in (out or "").splitlines() if line and not line.endswith("/"))


def common_dir(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """cwd の属するリポジトリの共通の .git の場所（linked worktree でも元の clone の .git）。git でなければ None。"""
    out = gitcore.run_git(cwd, ["rev-parse", "--path-format=absolute", "--git-common-dir"], runner)
    return os.path.normpath(out) if out else None


def git_dir(cwd: str, runner: Runner = gitcore.default_runner) -> GitDir | None:
    """cwd の worktree の .git の場所（linked worktree なら元の clone の .git/worktrees/<名前>）。commit されず、git worktree remove で
    消える。git でなければ None。"""
    out = gitcore.run_git(cwd, ["rev-parse", "--path-format=absolute", "--git-dir"], runner)
    return GitDir(os.path.normpath(out)) if out else None


def toplevel(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """cwd の worktree のルート。git でなければ None。"""
    out = gitcore.run_git(cwd, ["rev-parse", "--show-toplevel"], runner)
    return os.path.normpath(out) if out else None


def root_of(common: str) -> str:
    """共通の .git の場所から、元の clone のルート。ふつうは .git の親。bare など .git で終わらなければ、その場所そのもの。"""
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def untracked(cwd: str, runner: Runner = gitcore.default_runner) -> set[str]:
    """git にまだ足していないファイルの集合（cwd の worktree のルートからの相対。.gitignore に当たる物は入れない）。読めなければ GitError。"""
    out = gitcore.must(["git", "-C", cwd, "ls-files", "--others", "--exclude-standard", "-z"], runner)
    return {x for x in out.split("\0") if x}


def exclude(source: str, pattern: str, runner: Runner = gitcore.default_runner) -> str:
    """元の clone の .git/info/exclude（commit されない、ローカルだけの無視の決まり。worktree と共有）に pattern の行が無ければ足す。書く口。
    added（足した）・already（もう有る）。勤め先のリポジトリの .gitignore を触らずに、Claude Code が作る .claude/ を隠すのに使う。"""
    common = common_dir(source, runner)
    if not common:
        raise gitcore.GitError(f"{source} が git でない")
    path = os.path.join(common, "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    if pattern in (line.strip() for line in text.splitlines()):
        return "already"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(("" if not text or text.endswith("\n") else "\n") + pattern + "\n")
    return "added"


def is_merged(cwd: str, target: str, runner: Runner = gitcore.default_runner) -> bool:
    """その場所の HEAD が target（例: refs/remotes/origin/main）の祖先か。読めなければ偽（消さない側に倒す）。squash でマージした PR の
    ブランチは祖先にならない。部署のブランチが入ったかは leftovers.landed で見る（マージ済みの PR も見る）。"""
    return gitcore.is_ancestor(cwd, "HEAD", target, runner)


def applied_in(cwd: str, sha: str, upstream: str, runner: Runner = gitcore.default_runner) -> bool:
    """sha が upstream に入っているか: sha が upstream の祖先か、upstream に無い sha の側の commit（upstream..sha）が全部、同じ差分の
    commit として upstream に入っている（git cherry upstream sha の行が全部 -。rebase・cherry-pick で入ったブランチ）。
    git cherry は merge の commit を数えない（merge で足した中身が upstream に無くても - だけになる）ので、upstream..sha に merge の
    commit が有れば偽。git cherry の同じ差分の見分け（patch-id）は空白の違いを見ないので、空白だけ違えて入れた commit も入ったとみなす
    （upstream に在る版が残る）。読めなければ偽（消さない側に倒す）。https://git-scm.com/docs/git-cherry ・https://git-scm.com/docs/git-patch-id"""
    if gitcore.is_ancestor(cwd, sha, upstream, runner):
        return True
    merges = gitcore.run_git(cwd, ["rev-list", "--merges", f"{upstream}..{sha}", "--"], runner)
    if merges is None or merges:
        return False
    out = gitcore.run_git(cwd, ["cherry", upstream, sha], runner)
    return out is not None and all(line.startswith("- ") for line in out.splitlines())


def holding_branches(cwd: str, sha: str, own: str | None = None, runner: Runner = gitcore.default_runner) -> list[str]:
    """ローカルのブランチ（refs/heads/*。worktree の間で共有）のうち、先頭か祖先に sha を持つ物の名前の並び（名前の順。own は除く）。
    読めなければ空（無いとみなし、消さない側に倒す）。--retire が、部署のブランチのほかに部署の先頭を持つ控えのブランチ
    （backup/<ブランチ> など）が在れば、ローカルにしか無い commit も消えないとみなすのに使う（タスク番号 bc8c0b・d70b23）。"""
    if not sha:
        return []
    out = gitcore.run_git(cwd, ["for-each-ref", "--contains", sha, "--format=%(refname:short)", "refs/heads/"], runner)
    return sorted(x for x in (out or "").splitlines() if x and x != own)


def remote_rev(cwd: str, branch: str, runner: Runner = gitcore.default_runner) -> str | None:
    """origin のそのブランチの先頭の commit を origin に問い合わせて読む（git ls-remote）。ブランチが無ければ None。ローカルの ref は書かない。"""
    out = gitcore.must(["git", "-C", cwd, "ls-remote", "--heads", "origin", f"refs/heads/{branch}"], runner)
    return out.split()[0] if out else None


def remote_heads(cwd: str, runner: Runner = gitcore.default_runner) -> dict[str, str]:
    """origin のブランチと先頭の commit を origin に問い合わせて読む（git ls-remote --heads）。{ブランチ: commit}。ローカルの ref は書かない。
    読めなければ GitError。"""
    out = gitcore.must(["git", "-C", cwd, "ls-remote", "--heads", "origin"], runner)
    return {ref[len("refs/heads/"):]: sha for sha, ref in (line.split() for line in out.splitlines() if line.strip())
            if ref.startswith("refs/heads/")}


def local_branches(cwd: str, runner: Runner = gitcore.default_runner) -> dict[str, str] | None:
    """ローカルのブランチ（refs/heads/ の下。worktree の間で共有）の {名前: 先頭の commit}。読めなければ None（片付けは消さない側に倒す）。"""
    out = gitcore.run_git(cwd, ["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads"], runner)
    if out is None:
        return None
    return {ref[len("refs/heads/"):]: sha for sha, _, ref in (line.partition(" ") for line in out.splitlines() if line.strip())
            if ref.startswith("refs/heads/")}


def branch_names(cwd: str, runner: Runner = gitcore.default_runner) -> set[str]:
    """ローカルのブランチ（refs/heads/ の下）と、remote を追うブランチ（refs/remotes/<remote>/ の下。<remote>/HEAD は除く）の名前の集まり。
    読めなければ空。remote の名前に / を含むリポジトリは考えない。"""
    out = gitcore.run_git(cwd, ["for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"], runner)
    names = set()
    for ref in (out or "").splitlines():
        if ref.startswith("refs/heads/"):
            names.add(ref[len("refs/heads/"):])
        elif ref.startswith("refs/remotes/"):
            rest = ref[len("refs/remotes/"):].partition("/")[2]
            if rest and rest != "HEAD":
                names.add(rest)
    return names


def clash(names: Iterable[str], branch: str) -> str | None:
    """branch と ref の名前でぶつかる在るブランチの名前（names の中。無ければ None）。ブランチ work が在ると work/x を、work/x が在ると
    work を作れない（git は「cannot lock ref 'refs/heads/work/x': 'refs/heads/work' exists」で断る。2026-11-28 に git 2.43.0 と herdr 0.9.5 で見た）。
    同じ名前はぶつからない（在るブランチを開く）。大文字と小文字は同じとみなす（字の大小を分けないファイルシステムの loose な ref では
    Work と work/x もぶつかる）。"""
    want = branch.casefold()
    return next((n for n in sorted(names) if want.startswith(n.casefold() + "/") or n.casefold().startswith(want + "/")), None)


ASK_BRANCHES = ("work/ask-{}", "work-ask-{}")   # タスクの部署の既定のブランチ名の候補。前から順に、ぶつからない物を使う


def ask_branch(tail: str, names: Collection[str]) -> str:
    """タスクの部署の既定のブランチ名（tail はタスク番号の終わり 6 字、names は在るブランチの名前の集まり。branch_names の返し）。
    ASK_BRANCHES の前から、在るブランチとぶつからない（clash）物を選ぶ。どれもぶつかれば最初の物（作る所で git が断り、その訳が出る）。
    前は work/ask-<6 字> に決め打ちで、ブランチ work の在るリポジトリでは部署が立たなかった（my_notes のタスク e77306）。"""
    wants = [f.format(tail) for f in ASK_BRANCHES]
    return next((b for b in wants if not clash(names, b)), wants[0])


def fetch_heads(cwd: str, branches: Sequence[str], runner: Runner = gitcore.default_runner) -> None:
    """origin のそのブランチたちを 1 度に取る（fetch の複数の ref を取る形）。取れなければ GitError。書く口。"""
    gitcore.must_past_records(["git", "-C", cwd, "fetch", "--quiet", "origin", *branches], runner)


def subjects(cwd: str, a: str, b: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """a..b の commit の「短い id 件名」を新しい順に。読めなければ GitError。"""
    return gitcore.must(["git", "-C", cwd, "log", "--format=%h %s", f"{a}..{b}"], runner).splitlines()


def changed_paths(cwd: str, since: str, path: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """since から HEAD までに変わった、path（cwd からの相対）の下のファイルの並び（リポジトリのルートからの相対）。読めなければ GitError。
    ASCII でない名前も引用符で囲まずに出させ、名前の付け替えは前の名前も出す（持ち主の設定 core.quotePath・diff.renames に依らない）。"""
    return gitcore.must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", since, "HEAD", "--", path],
                 runner).splitlines()


def forked_paths(cwd: str, base: str, branch: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """branch が base から分かれた所から変えたファイルの並び（git diff base...branch。リポジトリのルートからの相対）。読めなければ GitError。"""
    return gitcore.must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", f"{base}...{branch}"],
                 runner).splitlines()


def diff_zero(cwd: str, a: str, b: str, runner: Runner = gitcore.default_runner) -> str:
    """a から b への差分を、前後の行を付けずに（-U0）、名前の付け替えを追って（-M）。読めなければ GitError。
    読む側がファイルの名前を「a/」「b/」の後ろから取るので、持ち主の設定（diff.noprefix・core.quotePath）に依らず、
    名前に a/ と b/ を付け、ASCII でない名前も引用符で囲まずに出させる。"""
    return gitcore.must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "-U0", "--no-color", "--no-ext-diff", "-M",
                  "--src-prefix=a/", "--dst-prefix=b/", a, b], runner)


def blame_line(cwd: str, rev: str, path: str, line: int, runner: Runner = gitcore.default_runner) -> tuple[str, str] | None:
    """rev の path の line 行目を最後に変えた commit の (id, 件名)。読めなければ None。"""
    out = gitcore.run_git(cwd, ["blame", "--porcelain", "-L", f"{line},{line}", rev, "--", path], runner) or ""
    lines = out.splitlines()
    sha = lines[0].split()[0] if lines and lines[0].split() else None
    summary = next((x[len("summary "):] for x in lines if x.startswith("summary ")), "")
    return (sha, summary) if sha else None


def origin_head(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """origin の既定のブランチを指すローカルの ref（origin/HEAD が指す先。例 origin/main）。origin/HEAD が無い・git でない時は None。
    ローカルの ref を読むだけで、origin へは問い合わせない（最後に fetch・push した時の形）。"""
    return gitcore.run_git(cwd, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], runner) or None


def default_branch(cwd: str, runner: Runner = gitcore.default_runner) -> str:
    """origin の既定のブランチの名前（メインブランチ。例 main）。ローカルの origin/HEAD を先に、無ければ origin に `git ls-remote --symref origin HEAD`
    で問う（GitHub に限らず、ローカルの bare リポジトリでも答える）。どちらでも決まらなければ GitError（直し方を添える）。
    メインブランチの名前の元はこれ 1 つにする（会社の形を読む ref の origin/HEAD と同じ物を、部署のブランチを作る元と --land のメインブランチにも使う）。"""
    head = origin_head(cwd, runner)
    if head and head.startswith("origin/"):
        return head.split("/", 1)[1]
    out = gitcore.run_git(cwd, ["ls-remote", "--symref", "origin", "HEAD"], runner) or ""
    for line in out.splitlines():
        if line.startswith("ref: refs/heads/") and line.rstrip().endswith("HEAD"):
            return line[len("ref: refs/heads/"):].split("\t")[0].strip()
    raise gitcore.GitError(f"{cwd}: origin の既定のブランチを決められない（ローカルの origin/HEAD が無く、origin も HEAD を答えない。"
                   f"origin にメインブランチを push してから git -C {cwd} remote set-head origin --auto を打つ）")


def file_at(cwd: str, commit: str, path: str, runner: Runner = gitcore.default_runner) -> str | None:
    """その commit の path（cwd からの相対）の中身。無ければ None。"""
    return gitcore.run_git(cwd, ["show", f"{commit}:./{path}"], runner)


def merge_base(cwd: str, a: str, b: str, runner: Runner = gitcore.default_runner) -> str | None:
    """a と b の分かれ目の commit。無ければ None。"""
    return gitcore.run_git(cwd, ["merge-base", a, b], runner) or None


def merges_clean(cwd: str, a: str, b: str, runner: Runner = gitcore.default_runner) -> bool | None:
    """a と b を merge するとぶつからないか（git merge-tree --write-tree。作業ツリーも ref も替えない）。読めなければ None。"""
    code = runner(["git", "-C", cwd, "merge-tree", "--write-tree", "--name-only", a, b]).returncode
    return {0: True, 1: False}.get(code)


def tree_bytes(cwd: str, ref: str = "HEAD", runner: Runner = gitcore.default_runner, paths: Sequence[str] = ()) -> int | None:
    """ref の木に載ったファイル（git が追う物）の大きさの和（バイト）。worktree を 1 つ作ると書き出される量の見積もり。
    paths を渡せば、その下のファイルだけの和。読めないときは None。submodule（大きさのフィールドが - の行）は数えない。"""
    p = runner(["git", "-C", cwd, "ls-tree", "-r", "-l", "--full-tree", ref, *(["--", *paths] if paths else [])])
    if p.returncode != 0:
        return None
    total = 0
    for line in p.stdout.splitlines():
        size = line.split("\t", 1)[0].split()[-1:]
        if size and size[0].isdigit():
            total += int(size[0])
    return total


def _unquote(text: str) -> str:
    """git が引用符で囲んで出した字（日本語や改行を含むと C の書き方で 8 進に直す。core.quotePath）を元に戻す。囲まれていなければそのまま。"""
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    return codecs.escape_decode(text[1:-1].encode("ascii", "backslashreplace"))[0].decode("utf-8", "replace")


def listed_worktrees(source: str, runner: Runner = gitcore.default_runner) -> list[Worktree]:
    """source のリポジトリの worktree の並び（git worktree list --porcelain。元の clone 自身も入る）。1 件は {path, head, branch, locked}。
    head は先頭の commit、branch はブランチの名前（ブランチに居なければ None）、locked は鍵の訳（鍵が無ければ None、訳の無い鍵は空の字）。
    読めなければ空。"""
    out: list[Worktree] = []
    cur: Worktree | None = None
    for line in gitcore.worktree_list(source, runner).splitlines():
        if line.startswith("worktree "):
            cur = {"path": _unquote(line[len("worktree "):]), "head": None, "branch": None, "locked": None}
            out.append(cur)
        elif cur is None:
            continue
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):]
        elif line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):]
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = _unquote(line[len("locked "):]) if line.startswith("locked ") else ""
    return out


def on_some_ref(source: str, sha: str, prefixes: Sequence[str] = ("refs/heads", "refs/remotes", "refs/company"), runner: Runner = gitcore.default_runner) -> bool:
    """sha が、prefixes の下のどれかの ref から辿れるか（その commit がほかに残っているか）。読めなければ偽（残す側に倒す）。"""
    return bool(gitcore.run_git(source, ["for-each-ref", "--count=1", "--format=%(refname)", f"--contains={sha}", *prefixes], runner))
