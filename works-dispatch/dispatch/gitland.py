"""メインブランチに入れる（--land）・リベースするための、git を書く部品。gitx.py が名前を出し直す口の一部。

push・リベース一式・ローカルのブランチを進める・一時の worktree を作る/消す・commit を残す。読むだけの git の口は gitx.py。
"""

from __future__ import annotations

import os

import gitattrs
import gitcore
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from kit.cmdrun import Runner


def push(cwd: str, sha: str, ref: str, force: bool = False, runner: Runner = gitcore.default_runner) -> None:
    """origin のブランチ ref を sha にする（git push origin <sha>:refs/heads/<ref>）。書く口。force が偽なら fast-forward でしか進めず、
    origin が先に進んでいれば git が断る（GitError）。"""
    gitcore.must(["git", "-C", cwd, "push", "--quiet", "origin", f"{'+' if force else ''}{sha}:refs/heads/{ref}"], runner)


# リベースで、前に手で解いたぶつかりを git に使い直させる（git rerere。rebase は rerere を自動で呼ぶ）。解いた所は index に足す
# 利用者の設定の autoStash・updateRefs は切る（やめたときに作業場を戻す reset が、リベースの間に書かれた字を消さないように。ほかのブランチを動かさないように）
REBASE_OPTS = ["-c", "rerere.enabled=true", "-c", "rerere.autoUpdate=true", "-c", "core.editor=true",
               "-c", "rebase.autoStash=false", "-c", "rebase.updateRefs=false"]


def conflicted(cwd: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """ぶつかって解けていないファイルの並び（作業場のルートからの道）。"""
    out = gitcore.run_git(cwd, ["diff", "--name-only", "--diff-filter=U"], runner)
    return [x for x in (out or "").splitlines() if x]


def rebase(cwd: str, onto: str, runner: Runner = gitcore.default_runner) -> tuple[bool, list[str]]:
    """今のブランチを onto の上にリベースする（git rebase）。書く口。(リベースできたか, 解けていないファイルの並び)。ぶつかったら途中のまま返す
    （rebase_continue か rebase_abort で終える）。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--quiet", onto])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def rebase_onto(cwd: str, onto: str, upstream: str, tip: str | None = None, runner: Runner = gitcore.default_runner) -> tuple[bool, list[str]]:
    """upstream から tip（省けば今のブランチ）までの commit を onto の上へ写す（git rebase --onto）。書く口。返しは rebase と同じ。
    tip は commit で渡す（ブランチの名前を渡すと、git はそのブランチを cwd で checkout しようとし、ほかの作業場が開いていれば断る）。
    tip を渡せば、cwd はブランチに乗らない HEAD のまま写した先頭に居る。やめれば（rebase_abort）始める前の HEAD に戻る。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--quiet", "--onto", onto, upstream, *([tip] if tip else [])])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def detach(cwd: str, sha: str, runner: Runner = gitcore.default_runner) -> None:
    """cwd（ブランチに乗らない一時の場所）の HEAD を sha に移す（git checkout --detach）。書く口。"""
    gitcore.must(["git", "-C", cwd, "checkout", "--quiet", "--detach", sha], runner)


def reset_to(cwd: str, sha: str, runner: Runner = gitcore.default_runner) -> None:
    """cwd の今のブランチを sha へ `git reset --keep` で替える。書く口。--keep は、未コミットの変更と替わるファイルが重なれば
    git が断る（GitError。変更は消さない）。"""
    gitcore.must(["git", "-C", cwd, "reset", "--quiet", "--keep", sha], runner)


def rebase_continue(cwd: str, runner: Runner = gitcore.default_runner) -> tuple[bool, list[str]]:
    """途中のリベースを続ける（ぶつかりを解いて index に足した後）。書く口。返しは rebase と同じ。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--continue"])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def rebase_abort(cwd: str, runner: Runner = gitcore.default_runner) -> None:
    """途中のリベースをやめて、リベースする前のブランチに戻す。書く口。"""
    gitcore.must(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--abort"], runner)   # rerere を有効にして、途中のぶつかりの記録も消させる


def revert_range(cwd: str, base: str, head: str, message: str, runner: Runner = gitcore.default_runner) -> list[str]:
    """base より後 head までの commit を打ち消す commit を 1 つ、cwd の今のブランチに積む（git revert --no-commit の後に commit）。書く口。
    積めたら空。積めなければ始める前に戻し、ぶつかったファイルの並びを返す（ぶつかりが無いのに git が断れば GitError。commit のフックが止めた・
    打ち消すと中身が変わらない、など）。cwd に未コミットの変更が
    無いのを、呼ぶ側が確かめてから打つ。"""
    git = ["git", "-C", cwd, "-c", "core.editor=true"]
    p = runner([*git, "revert", "--no-commit", f"{base}..{head}"])
    if p.returncode == 0:
        p = runner([*git, "commit", "--quiet", "-m", message])
        if p.returncode == 0:
            return []
    left = conflicted(cwd, runner)
    gitcore.must([*git, "revert", "--quit"], runner)
    gitcore.must([*git, "reset", "--quiet", "--merge", "HEAD"], runner)
    if not left:
        raise gitcore.GitError(f"git -C {cwd} revert {base}..{head}: {(p.stderr or p.stdout).strip()[:300]}")
    return left


def rebasing(cwd: str, runner: Runner = gitcore.default_runner) -> bool:
    """その作業場がリベースの途中か（.git の rebase-merge か rebase-apply が在る）。"""
    d = gitcore.run_git(cwd, ["rev-parse", "--git-dir"], runner)
    if not d:
        return False
    d = d if os.path.isabs(d) else os.path.join(cwd, d)
    return any(os.path.isdir(os.path.join(d, n)) for n in ("rebase-merge", "rebase-apply"))


def add_path(cwd: str, path: str, runner: Runner = gitcore.default_runner) -> None:
    """解いたファイルを index に足す。書く口。"""
    gitcore.must(["git", "-C", cwd, "add", "--", path], runner)


def push_rebased(cwd: str, branch: str, old: str, new: str, runner: Runner = gitcore.default_runner) -> None:
    """リベースしたブランチを origin に出す（origin のブランチが old のままのときだけ上書きする。old が空なら、origin にブランチが無いときだけ作る。
    --force-with-lease）。書く口。"""
    gitcore.must(["git", "-C", cwd, "push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{old}", "origin",
           f"{new}:refs/heads/{branch}"], runner)


def drop_remote(cwd: str, ref: str, expect: str | None = None, runner: Runner = gitcore.default_runner) -> str:
    """origin のブランチ ref を消す。書く口。もう無ければ何もしない。expect を渡せば、origin の先頭がまだ expect のときだけ消す
    （--force-with-lease。読んだ後に push された commit ごと消さない。https://git-scm.com/docs/git-push#Documentation/git-push.txt---force-with-leaseltrefnamegtltexpectgt ）。
    在るかは refs/heads/ からの名前で問う（git ls-remote は名前の終わりが合えば当てるので、a だけを渡すと x/a にも当たる。
    https://git-scm.com/docs/git-ls-remote#Documentation/git-ls-remote.txt-ltpatternsgt82308203 ）。"""
    if gitcore.run_git(cwd, ["ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{ref}"], runner) is None:
        return "absent"
    lease = [f"--force-with-lease=refs/heads/{ref}:{expect}"] if expect else []
    gitcore.must(["git", "-C", cwd, "push", "--quiet", *lease, "origin", "--delete", ref], runner)
    return "deleted"


def _holder(source: str, branch: str, runner: Runner) -> str | None:
    """そのブランチを開いている worktree の場所（無ければ None）。一覧を読めなければ GitError: 無いとみなすと、呼ぶ側（advance_branch）が、
    開いている場所の中身を置いたままブランチだけを動かす。"""
    path = None
    for line in gitcore.must_past_records(gitcore.list_argv(source), runner).splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def advance_branch(source: str, branch: str, sha: str, runner: Runner = gitcore.default_runner) -> str:
    """ローカルのブランチ branch を sha へ fast-forward だけする。書く口。current（もう同じ）・updated（進めた）・absent（ローカルにブランチが無い）・
    local_only（ローカルのブランチにしか無い commit が有るので動かさない）・dirty（ブランチを開いている worktree の書きかけがメインブランチの変更とぶつかるので
    動かさない）のどれか。ブランチを開いている worktree が有れば、そこで git merge --ff-only を打つ（中身もそろえる。書きかけがメインブランチの
    変更に触れなければ進む）。"""
    old = gitcore.rev(source, f"refs/heads/{branch}", runner)
    if old is None:
        return "absent"
    if old == sha:
        return "current"
    if not gitcore.is_ancestor(source, old, sha, runner):
        return "local_only"
    holder = _holder(source, branch, runner)
    if holder is None:
        gitcore.must(["git", "-C", source, "update-ref", f"refs/heads/{branch}", sha, old], runner)
        return "updated"
    # ブランチを開いている worktree に書きかけ（未コミットの変更・git に足していないファイル）が有っても、fast-forward を試す。git merge --ff-only は、
    # メインブランチの変更が書きかけのファイルに触れるときだけ何も変えずに断るので、触れない書きかけ（持ち主の日記など）は壊さずに進む（5d75df）
    # 利用者の設定の autoStash は切る（書きかけを退避して戻すときにぶつかると、印と stash が残る）。無視するファイルも上書きしない
    p = runner(["git", "-C", holder, "-c", "merge.autoStash=false", "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", sha])
    return "updated" if p.returncode == 0 else "dirty"


def add_detached(source: str, path: str, sha: str, lock: str | None = None, paths: Sequence[str] = ()) -> None:
    """ブランチに乗らない一時の worktree を path に sha で作る（取り込みの束を重ねる場所・機械のツールを走らせる場所）。
    lock を渡せば、作ると同時にその訳で鍵を掛ける（git worktree add --lock --reason。後から lock を打つのと違い、鍵の無い間が無い。
    2026-10-18 に git 2.50 で、作っている途中〔post-checkout のフックの中〕から訳の鍵が在るのを見た）。
    書く口。git の worktree add は、extensions.worktreeConfig が入っていると元の worktree の config.worktree を新しい worktree に
    写すので、source が部署（代表の clone の本社など）なら部署の属性 company.* も載り、一時の場所が同じ名前の部署に見える
    （2026-10-17 に my_notes で --call の間、段取りへの --ask が「名前が 2 つ以上ある」で止まった）。作ったらすぐ消す。git は中身を
    出す前に写すので、出し終えるまでは消せない。その間は部署の一覧と --land の部署探しの側が写しを数えない（tree.copied_from。2026-10-18、タスク番号 596ed5）。
    extensions.worktreeConfig が入っていなければ config --worktree は共通の設定を指すので、そのときは触らない（写しも起きない）。
    paths（ルートからのフォルダの並び）を渡せば、ルートのファイルとそのフォルダだけを出す（git sparse-checkout の cone。ほかのファイルは
    index と commit には在り、場所の中で git sparse-checkout disable を打てば出る）。"""
    runner = gitcore.default_runner
    gitcore.must_past_records(["git", "-C", source, "worktree", "add", "--quiet", "--detach", *(["--no-checkout"] if paths else []),
                               *(["--lock", "--reason", lock] if lock else []), path, sha], runner)
    _drop_copied_company(source, path, runner)
    if not paths:
        return
    try:
        gitcore.must(["git", "-C", path, "sparse-checkout", "set", "--cone", *paths], runner)
        gitcore.must(["git", "-C", path, "checkout", "--quiet", "--detach", sha], runner)
    except gitcore.GitError:
        gitcore.past_records(["git", "-C", source, "worktree", "remove", "--force", "--force", path], runner)   # 中身の揃わない場所を残さない
        raise


def _drop_copied_company(source: str, path: str, runner: Runner) -> None:
    """git が元の worktree から写した部署の属性を、作った worktree（path）から消す（add_detached の説明）。"""
    if (gitcore.run_git(path, ["config", "--local", "--type=bool", "--get", "extensions.worktreeConfig"], runner) or "") != "true":
        return
    p = runner(["git", "-C", path, "config", "--worktree", "--remove-section", "company"])
    if p.returncode != 0 and gitattrs.worktree_attrs(path, runner, copies=True):   # セクションが無いとき（終了の値 128）は消す物が無い
        gitcore.past_records(["git", "-C", source, "worktree", "remove", "--force", "--force", path], runner)   # 部署に見える場所を残さない
        raise gitcore.GitError(f"git -C {path} config --worktree --remove-section company: {(p.stderr or p.stdout).strip()[:300]}")


def remove_detached(source: str, path: str, runner: Runner = gitcore.default_runner) -> None:
    """add_detached で作った一時の worktree を消す（中の変更ごと。鍵が掛かっていても。場所がもう無ければ git の記録だけを消す）。
    書く口。path は git worktree list の出す形（絶対のパス）で渡す。"""
    gitcore.must_past_records(["git", "-C", source, "worktree", "remove", "--force", "--force", path], runner)


def remove_worktree(source: str, path: str, runner: Runner = gitcore.default_runner) -> None:
    """worktree を消す（--force を付けない。未コミットの変更か git に足していないファイルが在る・鍵が掛かっている物は git が断る〔GitError〕。
    .gitignore に当たる物は場所ごと消える）。書く口。--clean がサブエージェントの作業場を消すのに使う。"""
    gitcore.must_past_records(["git", "-C", source, "worktree", "remove", path], runner)


def keep_commit(source: str, ref: str, sha: str, runner: Runner = gitcore.default_runner) -> None:
    """ref を sha に向けて書く（どのブランチにも無い commit を、場所を消した後も辿れるように残す）。書く口。"""
    gitcore.must(["git", "-C", source, "update-ref", ref, sha], runner)


def save_changes(cwd: str, message: str, runner: Runner = gitcore.default_runner) -> str:
    """cwd の未コミットの変更と git に足していないファイル（.gitignore に当たる物は除く）を、HEAD を親にした commit にして、その id を返す。
    ブランチも HEAD も動かさない（git commit-tree。commit のフックも走らない）。cwd の index は書き換わるので、消す前の場所に使う。
    git stash push -u と違い、ほかの worktree と共有の stash の並びに積まない。書く口。"""
    # --sparse: フォルダを絞った場所（add_detached の paths）で、絞った外に書いた物も残す。出していないだけのファイルは、消した物にならない
    gitcore.must(["git", "-C", cwd, "add", "--all", "--sparse"], runner)
    tree = gitcore.must(["git", "-C", cwd, "write-tree"], runner)
    # 作るのは機械なので、作り手の名前は固定する（名前の設定の無い環境でも作れる。人の名前を機械の commit に載せない）
    return gitcore.must(["git", "-c", "user.name=works-dispatch", "-c", "user.email=works-dispatch@localhost", "-C", cwd, "commit-tree", tree,
                  "-p", "HEAD", "-m", message], runner)
