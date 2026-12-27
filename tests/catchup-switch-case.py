#!/usr/bin/env python3
"""catchup.py の --switch（該当ブランチへ移る）を、一時の git リポジトリで実際に動かして確かめる。

GitHub には触らない。PR の node は固定の材料（headRefName・headRepository・head の oid）で、git だけ本物。
「読むより動かす」——guard（追跡の未コミットで止まる・別 worktree で止まる・ignored を上書きしない）は、
git 自身が止めない状態で組んで、guard を消したら赤くなる形にする（ブランチで中身が違うファイルで汚すと、guard を
消しても git が拒んで緑のまま＝恒真）。合否は行の文言だけでなく git の状態（branch --show-current・
status --porcelain・for-each-ref）で見る。

テストの外: main の配線（fetch の後・render の前に呼ぶ、this と --switch 無しでは呼ばない、地図は移った後の
HEAD で描く）。数行なのでレビューで読む。tests/py/test_attention_cases.py は --help に --switch が出ることだけ固定する。
status-none（git status が読めない）は git を決定的に失敗させる方法が無いので、純関数 tree_blocker で見る。

Windows では作業場を消せないことがあるので、片づけは `TemporaryDirectory(ignore_cleanup_errors=True)` に
任せる（手で持っていたのはこの引数が 3.10 からで配布の下限が 3.9 だった頃の名残）。cwd は変えず、path を渡す
（chdir を忘れた検査が 試験からこのリポジトリ本体に git switch を打つのを防ぐ）。"""

from __future__ import annotations

import dataclasses
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from typing import Optional, TYPE_CHECKING
from unittest import mock

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from catchup_case_fixtures import Head, HeadRepository, issue, pr, PrAnswer  # noqa: E402
import catchup_local  # noqa: E402
import catchup_node  # noqa: E402
import catchup_switch  # noqa: E402
import changemap  # noqa: E402
from ghnode import Repo  # noqa: E402
from kit import localgit  # noqa: E402
from kit.localgit import Branch, Oid  # noqa: E402

if TYPE_CHECKING:
    from typing_extensions import Unpack

GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
       "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
REPO = Repo("o", "r")
HEAD_REF = "feat/1569-x"
NUM = 1569


def git(repo: str, *args: str) -> str:
    r = subprocess.run([*GIT, "-C", repo, *args], check=True, capture_output=True,
                       encoding="utf-8", errors="replace")
    return r.stdout.strip()


def git_runs_sh(tmp: str) -> bool:
    """git が sh でコマンドを起動できるか（hook と GIT_SSH_COMMAND は git が sh で起動する）。OS の名前で推し量らず、git に sh の
    別名を 1 回起動させて確かめる——Git for Windows は同梱の sh で起動するので、PATH に sh が在るかとも別の問い"""
    try:
        return subprocess.run([*GIT, "-C", tmp, "-c", "alias.shprobe=!exit 0", "shprobe"],
                              capture_output=True).returncode == 0
    except OSError:
        return False


def write(repo: str, rel: str, text: str) -> str:
    path = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def read(repo: str, rel: str) -> str:
    with open(os.path.join(repo, rel), encoding="utf-8") as f:
        return f.read()


def make_repo(tmp: str) -> str:
    """main に 2 file の commit、origin は o/r、head のブランチ feat/1569-x は main と同じ先端。"""
    repo = os.path.join(tmp, "r")
    os.makedirs(repo)
    git(repo, "init", "-q")
    write(repo, "a.txt", "a\n")
    write(repo, "same.txt", "same\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    git(repo, "branch", HEAD_REF)
    return repo


def make_origin(tmp: str, repo: str, owner: str = "o", name: str = "r") -> str:
    """origin を、その場に作った bare リポジトリに向ける（path の末尾が owner/name.git なので origin_is が
    通る）。ローカルに無いブランチを fetch する検査用——GitHub には触らない。戻り値は bare の path。"""
    bare = os.path.join(tmp, owner, f"{name}.git")
    os.makedirs(os.path.dirname(bare), exist_ok=True)
    git(tmp, "init", "-q", "--bare", bare)
    git(repo, "remote", "set-url", "origin", bare)
    return bare


def new_commit(repo: str, parent: str, msg: str) -> str:
    """parent の子 commit を、木はそのままで作る（ブランチは動かさない）。"""
    return git(repo, "commit-tree", git(repo, "write-tree"), "-p", parent, "-m", msg)


def head_at(oid: str) -> Head:
    """head の commit が oid の PR の答え（チェックは 1 本も無い）"""
    return {"nodes": [{"commit": {"oid": oid, "statusCheckRollup": None}}]}


def node(repo: str, **over: Unpack[PrAnswer]) -> catchup_node.PullRequest:
    """読み終えた PR。over は GitHub の答えの形で渡す（state・既定ブランチ・maintainerCanModify などの既定は pr が持つ）。"""
    answer: PrAnswer = {"headRefName": HEAD_REF, "head": head_at(git(repo, "rev-parse", "HEAD")), **over}
    return pr(**answer)


def call(repo: str, n: Optional[catchup_node.Node] = None, num: int = NUM) -> tuple[str, Optional[str]]:
    """戻り値は (見出しの行, 居るブランチ名 or None)。"""
    lines, on = catchup_switch.switch_branch(REPO, num, n if n is not None else node(repo), cwd=repo)
    return "\n".join(lines), on


def current(repo: str) -> str:
    return git(repo, "branch", "--show-current")


def heads(repo: str) -> list[str]:
    return git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/").splitlines()


def verdict(want: Mapping[str, object], out: str) -> str:
    bad = [k for k, v in want.items() if not v]
    return "SWITCH_OK" if not bad else "SWITCH_NG " + ",".join(bad) + "\n" + out


Case = Callable[[str], str]  # 一時の置き場を受け、結果の行を返す
CASES: dict[str, Case] = {}


def case(name: str) -> Callable[[Case], Case]:
    def deco(fn: Case) -> Case:
        CASES[name] = fn
        return fn
    return deco


@case("moved")
def _moved(tmp: str) -> str:
    """きれいな木なら移る。元のブランチ名が行に残る（git switch - の戻り先）。"""
    repo = make_repo(tmp)
    out, on = call(repo)
    # 行は等値で見る——きれいな木で移ったときは注釈が 0 行（Switched to は落とす）
    return verdict({"line": out == f"ブランチ {HEAD_REF}: main から切り替えた",
                    "branch": current(repo) == HEAD_REF, "on": on == HEAD_REF}, out)


@case("dirty")
def _dirty(tmp: str) -> str:
    """追跡ファイルの未コミット（両ブランチで中身が同じ file の変更 + staged の追加）では移らず、変更もそのまま。
    ブランチで中身が違う file だと guard を消しても git が拒んで緑のままなので、同じ file で汚す。"""
    repo = make_repo(tmp)
    write(repo, "same.txt", "same\nedited\n")
    write(repo, "new.txt", "n\n")
    git(repo, "add", "new.txt")
    out, on = call(repo)
    st = git(repo, "status", "--porcelain")
    return verdict({"line": "未コミットの変更 2 件" in out and f"git switch {HEAD_REF}" in out,
                    "branch": current(repo) == "main", "not_on": not on,
                    "kept": " M same.txt" in st and "A  new.txt" in st}, out)


@case("untracked")
def _untracked(tmp: str) -> str:
    """未追跡だけなら移り、file は持ち越される（行にその数）。"""
    repo = make_repo(tmp)
    write(repo, "stray.txt", "u\n")
    out, on = call(repo)
    return verdict({"line": "から切り替えた（未追跡 1 件は持ち越した）" in out,
                    "branch": current(repo) == HEAD_REF, "on": on,
                    "kept": "?? stray.txt" in git(repo, "status", "--porcelain")}, out)


@case("ignored")
def _ignored(tmp: str) -> str:
    """ignored の file を対象のブランチが追跡していれば、上書きせずに止まる（--no-overwrite-ignore）。
    邪魔している path が行に出る（拒否文の 1 行目は総称で、path は 2 行目以降）。"""
    repo = make_repo(tmp)
    git(repo, "switch", "-q", HEAD_REF)
    write(repo, ".vscode/settings.json", "TRACKED\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "vscode")
    git(repo, "switch", "-q", "main")
    with open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8") as f:
        f.write(".vscode/\n")
    write(repo, ".vscode/settings.json", "PRIVATE\n")
    out, on = call(repo)
    return verdict({"line": "切り替えられなかった" in out and "settings.json" in out,
                    "branch": current(repo) == "main", "not_on": not on,
                    "kept": read(repo, ".vscode/settings.json").strip() == "PRIVATE"}, out)


@case("already")
def _already(tmp: str) -> str:
    """既に居れば移らず、居る扱い（ローカルのセクションが付く）。"""
    repo = make_repo(tmp)
    git(repo, "switch", "-q", HEAD_REF)
    out, on = call(repo)
    return verdict({"line": "既にチェックアウトしている" in out and "切り替えた" not in out,
                    "branch": current(repo) == HEAD_REF, "on": on == HEAD_REF}, out)


@case("worktree")
def _worktree(tmp: str) -> str:
    """別の worktree に checkout 済みのブランチには移らず、機械の言葉でその旨（git の fatal を出さない）。
    その worktree の dir が消えていれば（prune 前）「そこで続ける」とは言わず、prune を案内する。"""
    repo = make_repo(tmp)
    wt = os.path.join(tmp, "wt")
    git(repo, "worktree", "add", "-q", wt, HEAD_REF)
    out, on = call(repo)
    shutil.rmtree(wt)
    out2, on2 = call(repo)
    return verdict({"line": "別の worktree に checkout 済み" in out and "fatal:" not in out,
                    "branch": current(repo) == "main", "not_on": not on,
                    "gone": "dir がない" in out2 and "git worktree prune" in out2 and not on2
                    and "そこで続ける" not in out2,
                    "still": current(repo) == "main"}, out + "\n" + out2)


def _origin_only_branch(tmp: str) -> tuple[str, str]:
    """origin にだけ有るブランチ only-origin（main より 1 commit 先）を持つ repo を作り、(repo, その先端) を返す。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    git(repo, "config", "branch.autoSetupMerge", "false")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    # origin にだけ有るブランチ（main より 1 commit 先。a.txt を変えた）
    git(repo, "switch", "-q", "-c", "tmp-work")
    write(repo, "a.txt", "a\nb\n")
    # 1 file の上限（300 行）を超える新規 file: 枠は「残り 1 枠」の案内だけになって何も伝えないので、
    # 先頭と骨組みを出す（実測: 346 行の仕様書）
    write(repo, "docs/big.md", "# 題\n\n" + "\n".join(f"## セクション {i}\n本文 {i}" for i in range(170)) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-am", "ahead")
    new = git(repo, "rev-parse", "HEAD")
    git(repo, "push", "-q", "origin", f"{new}:refs/heads/only-origin")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-q", "-D", "tmp-work")
    return repo, new


@case("branch-name")
def _branch_name(tmp: str) -> str:
    """ブランチ名で呼ばれたときの switch_to_branch: ローカルのブランチへ移る／origin にだけ有るブランチは origin/<名前> を追跡する
    ブランチを作って移る／既に居ればその旨／追跡 file に未コミットがあれば移らず理由と今の位置。移ったブランチで
    ahead_of_default が既定ブランチより先の commit の変更（木と枠）を出し、main では何も出さない。"""
    repo, new = _origin_only_branch(tmp)
    exists = localgit.branch_exists("only-origin", cwd=repo)
    local_exists = localgit.branch_exists(HEAD_REF, cwd=repo)
    none_exists = localgit.branch_exists("nope", cwd=repo)
    git(repo, "remote", "set-head", "origin", "main")   # origin/HEAD が有っても HEAD・HEAD~1 はブランチではない
    not_a_branch = not any(localgit.branch_exists(t, cwd=repo) for t in ("HEAD", "HEAD~1", "main~1"))
    on_main = catchup_local.ahead_of_default(cwd=repo)
    lines1, on1 = catchup_switch.switch_to_branch(Branch("only-origin"), cwd=repo)   # origin から作って移る
    tip1 = git(repo, "rev-parse", "HEAD")
    upstream1 = git(repo, "rev-parse", "--symbolic-full-name", "only-origin@{upstream}")
    ahead = "\n".join(catchup_local.ahead_of_default(cwd=repo))
    lines2, on2 = catchup_switch.switch_to_branch(Branch("only-origin"), cwd=repo)   # 既に居る
    lines3, on3 = catchup_switch.switch_to_branch(Branch(HEAD_REF), cwd=repo)        # ローカルのブランチへ
    write(repo, "a.txt", "dirty\n")
    lines4, on4 = catchup_switch.switch_to_branch(Branch("only-origin"), cwd=repo)   # 追跡 file が汚れている → 移らない
    return verdict({
        "exists": exists and local_exists and not none_exists,
        "head_is_not_a_branch": not_a_branch,
        "main_nothing": on_main == [],
        "made_line": "ブランチ only-origin: ローカルになかったので origin/only-origin から作って main から切り替えた" in "\n".join(lines1),
        "made_on": on1 is True,
        "made_tip": tip1 == new,
        "made_upstream": upstream1 == "refs/remotes/origin/only-origin",
        "ahead": "## origin/main より先の commit 1 件の変更（入力データ。ブランチ全体の差。未コミットは含まない）" in ahead
        and "a.txt" in ahead and "ジャンプ先 a.txt:" in ahead and "git diff -W" in ahead,
        "big_new_is_head_and_outline": "=== docs/big.md （新規。342 行。先頭と骨組みだけ——全文は git diff -W" in ahead
        and "    ジャンプ先 docs/big.md:1" in ahead and "    | ## セクション 3" in ahead and "    | 本文 100" not in ahead
        and "残り 1 コードブロック" not in ahead,
        "already": lines2 == ["ブランチ only-origin: 既にチェックアウトしている"] and on2 is True,
        "local": f"ブランチ {HEAD_REF}: only-origin から切り替えた" in "\n".join(lines3) and on3 is True
        and current(repo) == HEAD_REF,
        "dirty": on4 is False and "未コミット" in lines4[0] and f"（ローカルは {HEAD_REF} のまま）" in lines4[0]
        and current(repo) == HEAD_REF,
    }, "\n".join(lines1 + lines2 + lines3 + lines4) + "\n" + ahead)


@case("remote-only")
def _remote_only(tmp: str) -> str:
    """origin にだけあるブランチは、その 1 本を fetch して作り、移る（名前・追跡先は gh pr checkout と同じ）。ローカルの
    origin/<ブランチ> の追跡 ref が古くても、fetch した先端で作る（fetch せずにローカルの ref から作ると古いブランチになる）。
    ローカルにあるブランチ（main・feat）は動かない。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    # 追跡先は --track で明示的に付ける（既定の autoSetupMerge が付けるのに頼らない）。origin のタグは取らない
    git(repo, "config", "branch.autoSetupMerge", "false")
    old = git(repo, "rev-parse", "HEAD")
    new = new_commit(repo, old, "pushed-from-elsewhere")
    git(repo, "push", "-q", "origin", f"{new}:refs/heads/pr-head", f"{new}:refs/tags/v9")
    git(repo, "update-ref", "refs/remotes/origin/pr-head", old)  # ローカルの追跡 ref は古い
    git(repo, "update-ref", "refs/heads/origin/pr-head", old)  # 短縮名 origin/pr-head を曖昧にする同名のブランチ
    write(repo, "stray.txt", "u\n")
    out, on = call(repo, node(repo, headRefName="pr-head", head=head_at(new)))
    return verdict({"line": "ブランチ pr-head: ローカルになかったので origin/pr-head から作って main から切り替えた"
                    "（未追跡 1 件は持ち越した）" in out and "gh pr checkout" not in out,
                    "branch": current(repo) == "pr-head", "on": on == "pr-head",
                    "tip": git(repo, "rev-parse", "HEAD") == new,
                    # 同名のブランチで短縮名が曖昧なので完全名で見る（--abbrev-ref は remotes/origin/pr-head に伸びる）
                    "upstream": git(repo, "rev-parse", "--symbolic-full-name", "pr-head@{upstream}")
                    == "refs/remotes/origin/pr-head",
                    "no_tags": git(repo, "tag", "-l") == "",
                    "others_kept": git(repo, "rev-parse", "main") == old
                    and git(repo, "rev-parse", HEAD_REF) == old}, out)


@case("remote-dirty")
def _remote_dirty(tmp: str) -> str:
    """ローカルに無いブランチでも guard は先——追跡ファイルに未コミットがあれば fetch もせず止まる（古い追跡 ref が
    そのまま＝fetch していない証拠）。ブランチは作らない。止まった行に今どこに居るかが添う。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    old = git(repo, "rev-parse", "HEAD")
    new = new_commit(repo, old, "pushed-from-elsewhere")
    git(repo, "push", "-q", "origin", f"{new}:refs/heads/pr-head")
    git(repo, "update-ref", "refs/remotes/origin/pr-head", old)
    write(repo, "same.txt", "same\nedited\n")
    out, on = call(repo, node(repo, headRefName="pr-head", head=head_at(new)))
    # 片付けた後の一手は「もう一度 /catchup」——git switch pr-head はブランチが無いので失敗するか、古い追跡 ref から作る
    return verdict({"line": "未コミットの変更 1 件" in out and "（ローカルは main のまま）" in out
                    and f"→ もう一度 /catchup {NUM}" in out and "git switch pr-head" not in out,
                    "branch": current(repo) == "main", "not_on": not on,
                    "no_new_branch": "refs/heads/pr-head" not in heads(repo),
                    "no_fetch": git(repo, "rev-parse", "refs/remotes/origin/pr-head") == old}, out)


@case("remote-ignored")
def _remote_ignored(tmp: str) -> str:
    """origin から作るときも ignored の file を上書きしない（switch -c にも --no-overwrite-ignore）。拒まれたら
    ブランチは作られず、ローカルの file もそのまま。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    git(repo, "switch", "-q", HEAD_REF)
    write(repo, ".vscode/settings.json", "TRACKED\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "vscode")
    git(repo, "push", "-q", "origin", f"{HEAD_REF}:refs/heads/vs-branch")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    with open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8") as f:
        f.write(".vscode/\n")
    write(repo, ".vscode/settings.json", "PRIVATE\n")
    out, on = call(repo, node(repo, headRefName="vs-branch", head=head_at(head)))
    return verdict({"line": "作れなかった" in out and "settings.json" in out and "（ローカルは main のまま）" in out,
                    "branch": current(repo) == "main", "not_on": not on,
                    "no_new_branch": "refs/heads/vs-branch" not in heads(repo),
                    "kept": read(repo, ".vscode/settings.json").strip() == "PRIVATE"}, out)


@case("none")
def _none(tmp: str) -> str:
    """ローカルにも origin にも無ければそう言い、ブランチは作らない——merge 済みでブランチが削除された PR ならその旨と、
    refs/pull/N/head からの取り方。origin に届かなければ（認証・URL 違い）git の言い分を添える。どちらも
    ローカルの origin/<ブランチ> の古い ref からは作らない。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    git(repo, "update-ref", "refs/remotes/origin/nope", "HEAD")  # 古い追跡 ref だけ残っている
    out, on = call(repo, node(repo, headRefName="nope", state="MERGED"))
    git(repo, "remote", "set-url", "origin", os.path.join(tmp, "nowhere", "o", "r.git"))
    out2, on2 = call(repo, node(repo, headRefName="nope"))
    # 応答が無ければ FETCH_TIMEOUT 秒で切る（ssh を sleep する script に差し替えて再現）。
    # 待つのは検査の実時間なので、切る秒数は縮めて借りる（timeout は float を受ける）
    short = 0.2
    out3 = f"origin から取れなかった（{short} 秒で応答がない）"
    if git_runs_sh(tmp):
        git(repo, "remote", "set-url", "origin", "ssh://nowhere.invalid/o/r.git")
        slow = write(tmp, "slow-ssh", "#!/bin/sh\nsleep 5\n")
        os.chmod(slow, 0o755)
        # git は GIT_SSH_COMMAND を sh のコマンドとして読むので、Windows の逆斜線の path は前向きに直して引用する
        ssh = shlex.quote(slow.replace(os.sep, "/"))
        with mock.patch.dict(os.environ, GIT_SSH_COMMAND=ssh), mock.patch.object(catchup_switch, "FETCH_TIMEOUT", short):
            out3, _ = call(repo, node(repo, headRefName="nope"))
    else:
        print("  ok   応答の無い origin は FETCH_TIMEOUT 秒で切る # SKIP sh: git が ssh の代役の script を起動する sh が無い")
    return verdict({"gone": "origin にももうない（PR は merge 済みで、ブランチは削除済み）" in out
                    and f"git fetch origin refs/pull/{NUM}/head" in out and "（ローカルは main のまま）" in out,
                    "unreachable": "origin から取れなかった（git fetch が失敗）" in out2
                    and "does not appear to be a git repository" in out2,
                    "timeout": f"origin から取れなかった（{short} 秒で応答がない）" in out3,
                    "branch": current(repo) == "main", "not_on": not on and not on2,
                    "no_new_branch": "refs/heads/nope" not in heads(repo)}, "\n".join((out, out2, out3)))


@case("fork-remote")
def _fork_remote(tmp: str) -> str:
    """fork の PR のブランチがローカルに無ければ origin の refs/pull/N/head から作って移る。追跡先は gh pr checkout と
    同じ——既定は origin の refs/pull/N/head（pull は効き、push は上流名が違うので git が拒む）、PR が
    maintainer の push を許していれば fork の URL の refs/heads/<head>。"""
    repo = make_repo(tmp)
    bare = make_origin(tmp, repo)
    head = new_commit(repo, "main", "on-fork")
    git(repo, "push", "-q", "origin", f"{head}:refs/pull/{NUM}/head")
    n = node(repo, headRefName="fork-feat", headRepository={"nameWithOwner": "other/r"},
             head=head_at(head))

    def again(pr: catchup_node.PullRequest) -> tuple[str, Optional[str]]:
        """main に戻してブランチを消してから、もう一度呼ぶ（毎回「ローカルに無い」状態から始める）。"""
        git(repo, "switch", "-q", "main")
        git(repo, "branch", "-q", "-D", "fork-feat")
        return call(repo, pr)

    def cfg() -> tuple[str, ...]:
        return tuple(git(repo, "config", "--get", f"branch.fork-feat.{k}")
                     for k in ("remote", "pushRemote", "merge"))

    out1, on1 = call(repo, n)
    moved1 = current(repo) == "fork-feat" and git(repo, "rev-parse", "HEAD") == head
    cfg1 = cfg()
    out2, on2 = again(dataclasses.replace(n, maintainer_can_modify=True))
    moved2 = current(repo) == "fork-feat" and git(repo, "rev-parse", "HEAD") == head
    cfg2 = cfg()
    fork_bare = bare.replace(os.path.join(tmp, "o", "r.git"), os.path.join(tmp, "other", "r.git"))
    # 消えた fork（headRepository null）は maintainerCanModify でも fork の URL が無いので origin の refs/pull へ
    out3, on3 = again(dataclasses.replace(n, head_repo=None, maintainer_can_modify=True))
    cfg3 = cfg()
    # 追跡先が書けなければ（他のセッションが .git/config を書いている最中 = config.lock）移った上で注釈
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-q", "-D", "fork-feat")
    lock = write(repo, os.path.join(".git", "config.lock"), "")
    out4, on4 = call(repo, n)
    os.remove(lock)
    return verdict({
        "line": f"ブランチ fork-feat: ローカルになかったので PR の head（origin の refs/pull/{NUM}/head。fork other/r）"
                "から作って main から切り替えた" in out1,
        "moved": moved1 and on1 == "fork-feat" and moved2 and on2 == "fork-feat",
        "track_pull_ref": cfg1 == ("origin", "origin", f"refs/pull/{NUM}/head"),
        "track_fork": cfg2 == (fork_bare, fork_bare, "refs/heads/fork-feat"),
        "gone_fork": "消えた fork）から作って" in out3 and on3 == "fork-feat"
        and cfg3 == ("origin", "origin", f"refs/pull/{NUM}/head"),
        "config_lock": on4 == "fork-feat" and current(repo) == "fork-feat"
        and "追跡先を書けなかった（branch.fork-feat.remote / pushRemote / merge）" in out4,
        "main_kept": git(repo, "rev-parse", "main") != head,
    }, "\n".join((out1, out2, out3, out4)))


@case("origin-mismatch")
def _origin_mismatch(tmp: str) -> str:
    """origin が別のリポジトリなら移らない。origin が無くてもその旨。"""
    repo = make_repo(tmp)
    git(repo, "remote", "set-url", "origin", "https://github.com/x/y.git")
    out1, on1 = call(repo)
    git(repo, "remote", "remove", "origin")
    out2, on2 = call(repo)
    # 別のリポジトリで呼ぶのは普通に起きるので、この行にも今どこに居るかが要る
    return verdict({"mismatch": "origin が o/r でない" in out1 and "x/y" in out1 and not on1,
                    "no_origin": "origin がない" in out2 and not on2,
                    "where": out1.endswith("（ローカルは main のまま）") and out2.endswith("（ローカルは main のまま）"),
                    "branch": current(repo) == "main"}, out1 + "\n" + out2)


@case("no-git")
def _no_git(tmp: str) -> str:
    """git の checkout でない場所なら移らない（落ちない）。"""
    plain = os.path.join(tmp, "plain")
    os.makedirs(plain)
    lines, on = catchup_switch.switch_branch(REPO, NUM, pr(headRefName=HEAD_REF), cwd=plain)
    out = "\n".join(lines)
    return verdict({"line": "git の checkout がない" in out, "not_on": not on}, out)


@case("status-none")
def _status_none(tmp: str) -> str:
    """guard の git status が読めなければ（None）止める（空 "" と同じにしない＝fail-open にしない）。
    git status を決定的に失敗させる方法が無いので、判断を持つ純関数 tree_blocker で見る。"""
    none = catchup_switch.tree_blocker(None, "x")
    clean = catchup_switch.tree_blocker("", "x")
    return verdict({"none_blocks": isinstance(none, catchup_switch.Refused) and "読めない" in none.why,
                    "clean_passes": clean == 0}, f"{none} {clean}")


@case("fork")
def _fork(tmp: str) -> str:
    """fork の PR は名前だけでは移らない。ローカルの同名のブランチが head の commit を含めば移る（ローカルが先でも）。
    含まなければ（無関係・ローカルが head より古い）移らない。head の commit を持っていなければ照合できない。
    逆向きだけ（ローカルの先端が head の先祖）で移ると、head が main の fork PR でローカルの main に移る。"""
    repo = make_repo(tmp)
    fork: HeadRepository = {"nameWithOwner": "other/r"}
    base = git(repo, "rev-parse", "HEAD")
    # ローカルの feat を main より 1 commit 先にする（head = main の先端。ローカルが head を含む）
    git(repo, "update-ref", f"refs/heads/{HEAD_REF}", new_commit(repo, base, "ahead"))
    out_ahead, on_ahead = call(repo, node(repo, headRepository=fork))
    moved = current(repo) == HEAD_REF
    git(repo, "switch", "-q", "main")
    # head がローカルの feat の子（ローカルが古い）。逆向きの判定なら移ってしまう
    child = new_commit(repo, HEAD_REF, "newer-on-fork")
    out_old, on_old = call(repo, node(repo, headRepository=fork, head=head_at(child)))
    orphan = git(repo, "commit-tree", git(repo, "write-tree"), "-m", "orphan")  # 親が無いので new_commit では作れない
    out_unrel, on_unrel = call(repo, node(repo, headRepository=fork,
                                          head=head_at(orphan)))
    out_none, on_none = call(repo, node(repo, headRepository=fork,
                                        head=head_at("0" * 40)))
    still = current(repo) == "main"
    return verdict({
        "ahead_moves": "から切り替えた" in out_ahead and on_ahead == HEAD_REF and moved,
        "older_stays": "含まない" in out_old and "fork other/r のブランチ" in out_old and not on_old,
        "unrelated": "別物" in out_unrel and not on_unrel,
        "no_oid": "照合できない" in out_none and not on_none,
        "hint": all(f"gh pr checkout {NUM}" in o for o in (out_old, out_unrel, out_none)),
        "still": still,
    }, "\n".join((out_ahead, out_old, out_unrel, out_none)))


@case("fork-main")
def _fork_main(tmp: str) -> str:
    """head が main の fork PR: ローカルの main は候補にしない（base 側のブランチで、fork の main とは別物）。gh pr checkout が
    付ける <fork の owner>/main の名前がローカルに無ければ refs/pull/N/head からその名前で作って移り、あればそれに
    移る。既定ブランチ名が node に無ければ（取れなかったとき）従来どおりローカルの main を照合して「含まない」で
    止まる。fork が消えている（headRepository null）PR は名前だけでは移らず、head が既定ブランチ名なら作る名前を
    決められないと言う。"""
    repo = make_repo(tmp)
    make_origin(tmp, repo)
    fork: HeadRepository = {"nameWithOwner": "other/r"}
    base = git(repo, "rev-parse", "main")
    head = new_commit(repo, "main", "on-fork-main")
    git(repo, "push", "-q", "origin", f"{head}:refs/pull/{NUM}/head")
    from_main: PrAnswer = {"headRefName": "main", "headRepository": fork, "head": head_at(head)}
    n = node(repo, **from_main)
    no_default: PrAnswer = {**from_main, "baseRepository": None}
    out_nodef, on_nodef = call(repo, node(repo, **no_default))
    stayed = current(repo) == "main"
    out_made, on_made = call(repo, n)
    made = current(repo) == "other/main" and git(repo, "rev-parse", "HEAD") == head
    git(repo, "switch", "-q", "main")
    out_pref, on_pref = call(repo, n)
    moved = current(repo) == "other/main"
    git(repo, "switch", "-q", "main")
    out_null, on_null = call(repo, node(repo, headRepository=None, head=head_at(head)))
    out_null_main, on_null_main = call(repo, node(repo, headRefName="main", headRepository=None,
                                                  head=head_at(head)))
    return verdict({
        "no_default_stays": "既にチェックアウトしている" not in out_nodef and "含まない" in out_nodef and not on_nodef and stayed,
        "made": "ブランチ other/main: ローカルになかったので PR の head" in out_made and on_made == "other/main"
        and made and git(repo, "rev-parse", "main") == base,
        "prefixed": "ブランチ other/main: main から切り替えた" in out_pref and on_pref == "other/main" and moved,
        "gone_default": "作る名前を決められない" in out_null_main and f"refs/pull/{NUM}/head" in out_null_main
        and not on_null_main,
        "gone_fork": "消えた fork" in out_null and "含まない" in out_null and not on_null,
        "still": current(repo) == "main",
    }, "\n".join((out_nodef, out_made, out_pref, out_null, out_null_main)))


@case("triangular")
def _triangular(tmp: str) -> str:
    """三角 workflow（origin が自分の fork で、PR の head がその fork）: ローカルは head の側なので名前一致で移る。"""
    repo = make_repo(tmp)
    git(repo, "remote", "set-url", "origin", "https://github.com/other/r.git")
    out, on = call(repo, node(repo, headRepository={"nameWithOwner": "other/r"}))
    return verdict({"line": f"ブランチ {HEAD_REF}: main から切り替えた" in out,
                    "branch": current(repo) == HEAD_REF, "on": on == HEAD_REF}, out)


@case("hook")
def _hook(tmp: str) -> str:
    """post-checkout hook が非 0 でも HEAD は移っているので、移った扱い（終了コードで判定しない）。
    hook の言い分は行に添える（git が hook の sh を起動できない環境では、そこは見ない。global の
    core.hooksPath は main() で読ませないようにしてある）。"""
    repo = make_repo(tmp)
    os.chmod(write(repo, os.path.join(".git", "hooks", "post-checkout"),
                   "#!/bin/sh\necho hook-said-no >&2\nexit 1\n"), 0o755)
    out, on = call(repo)
    runs_sh = git_runs_sh(tmp)
    if not runs_sh:
        print("  ok   hook の言い分を行に添える # SKIP sh: git が hook を起動する sh が無い")
    return verdict({"line": f"ブランチ {HEAD_REF}: main から切り替えた" in out,
                    "branch": current(repo) == HEAD_REF, "on": on,
                    "note": not runs_sh or "hook-said-no" in out}, out)


@case("lock")
def _lock(tmp: str) -> str:
    """index.lock（他のセッションが git を動かしている最中）なら移れず、その file 名が行に出る。"""
    repo = make_repo(tmp)
    write(repo, os.path.join(".git", "index.lock"), "")
    out, on = call(repo)
    return verdict({"line": "切り替えられなかった" in out and "index.lock" in out,
                    "branch": current(repo) == "main", "not_on": not on}, out)


@case("tag-shadow")
def _tag_shadow(tmp: str) -> str:
    """同名のタグがあってもブランチを見失わない（%(refname:short) は heads/x になる）。"""
    repo = make_repo(tmp)
    git(repo, "tag", HEAD_REF)
    out, on = call(repo)
    return verdict({"line": "から切り替えた" in out, "branch": current(repo) == HEAD_REF, "on": on}, out)


@case("dash-name")
def _dash_name(tmp: str) -> str:
    """- で始まるブランチ名をオプションと取り違えない（--）。"""
    repo = make_repo(tmp)
    git(repo, "update-ref", "refs/heads/-foo", "HEAD")
    out, on = call(repo, node(repo, headRefName="-foo"))
    return verdict({"line": "ブランチ -foo: main から切り替えた" in out,
                    "branch": current(repo) == "-foo", "on": on}, out)


@case("detached")
def _detached(tmp: str) -> str:
    """detached から移れる。置き去りになる commit があれば git の警告を行に添える。"""
    repo = make_repo(tmp)
    git(repo, "switch", "-q", "--detach")
    git(repo, "commit", "-q", "--allow-empty", "-m", "stray")
    write(repo, "same.txt", "same\nedited\n")
    out_stay, on_stay = call(repo)  # 止まった行の末尾は、ブランチ名が無いので detached HEAD と書く
    git(repo, "checkout", "-q", "--", "same.txt")
    out, on = call(repo)
    return verdict({"stay": out_stay.endswith("（ローカルは detached HEAD のまま）") and not on_stay,
                    "line": "（detached） から切り替えた" in out, "warn": "leaving 1 commit behind" in out,
                    "branch": current(repo) == HEAD_REF, "on": on}, out_stay + "\n" + out)


@case("rebase")
def _rebase(tmp: str) -> str:
    """衝突した rebase の途中なら「途中」と言って移らない（commit か stash の助言は違う）。"""
    repo = make_repo(tmp)
    write(repo, "a.txt", "b\n")
    git(repo, "commit", "-q", "-am", "b")
    git(repo, "switch", "-q", HEAD_REF)
    write(repo, "a.txt", "c\n")
    git(repo, "commit", "-q", "-am", "c")
    subprocess.run([*GIT, "-C", repo, "rebase", "main"], capture_output=True)  # 衝突して止まる
    st = git(repo, "status", "--porcelain")
    out, on = call(repo, node(repo, headRefName="main"))
    return verdict({"setup": "UU a.txt" in st,
                    "line": "rebase / cherry-pick / revert の途中" in out and "commit か stash" not in out,
                    "not_on": not on, "still_conflict": "UU a.txt" in git(repo, "status", "--porcelain")}, out)


@case("merge")
def _merge(tmp: str) -> str:
    """衝突を解決し終えた merge（MERGE_HEAD あり・衝突の行なし）は普通の staged 変更に見えるが、
    「途中」と言って移らない（commit か stash と言うと、stash が MERGE_HEAD を消す）。"""
    repo = make_repo(tmp)
    write(repo, "a.txt", "b\n")
    git(repo, "commit", "-q", "-am", "b")
    git(repo, "switch", "-q", HEAD_REF)
    write(repo, "a.txt", "c\n")
    git(repo, "commit", "-q", "-am", "c")
    subprocess.run([*GIT, "-C", repo, "merge", "main"], capture_output=True)  # 衝突して止まる
    write(repo, "a.txt", "resolved\n")
    git(repo, "add", "a.txt")
    st = git(repo, "status", "--porcelain")
    out, on = call(repo, node(repo, headRefName="main"))
    return verdict({"setup": st.startswith("M ") and "U" not in st[:2],
                    "line": "merge / rebase" in out and "途中" in out and "commit か stash" not in out,
                    "not_on": not on, "branch": current(repo) == HEAD_REF}, out)


@case("issue")
def _issue(tmp: str) -> str:
    """issue は名前に番号を持つローカルのブランチが 1 本のときだけ移る。0 本・2 本以上は理由（候補名）を出す。"""
    repo = make_repo(tmp)
    git(repo, "branch", "chore/1513-a")
    out1, on1 = call(repo, issue(), num=1513)
    moved = current(repo) == "chore/1513-a"
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "fix/1513-b")
    out2, on2 = call(repo, issue(), num=1513)
    out0, on0 = call(repo, issue(), num=99)
    return verdict({"one": "ブランチ chore/1513-a: main から切り替えた" in out1 and on1 == "chore/1513-a" and moved,
                    "two": "2 本ある（chore/1513-a, fix/1513-b）" in out2 and not on2,
                    "zero": "名前に #99 を持つローカルのブランチはない" in out0 and not on0,
                    "still": current(repo) == "main"}, "\n".join((out1, out2, out0)))


@case("behind")
def _behind(tmp: str) -> str:
    """ローカルのセクション: ローカルが PR の head より後ろなら数える。head の commit を持っていなければそう言う。"""
    repo = make_repo(tmp)
    git(repo, "switch", "-q", HEAD_REF)
    git(repo, "commit", "-q", "--allow-empty", "-m", "pushed-elsewhere")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    tree = changemap.working_tree(repo)
    out_behind = catchup_local.render_local(tree, "x", pr_head=Oid(tip), cwd=repo)
    out_none = catchup_local.render_local(tree, "x", pr_head=Oid("0" * 40), cwd=repo)
    out_same = catchup_local.render_local(tree, "x", pr_head=Oid(git(repo, "rev-parse", "HEAD")), cwd=repo)
    return verdict({"heading": f"## ローカルのブランチ {HEAD_REF}（x）" in out_behind,
                    "behind": f"PR の head {tip[:7]} より 1 commit 後ろ" in out_behind,
                    "none": "をローカルに持っていない" in out_none,
                    "same": "後ろ" not in out_same and "持っていない" not in out_same},
                   "\n".join((out_behind, out_none, out_same)))


def main() -> int:
    if sys.argv[1:] == ["--list"]:
        # tests/py/test_attention_cases.py が表のケースと CASES のずれを照合するための一覧（1 行に 1 つ）
        print("\n".join(CASES))
        return 0
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        sys.exit("使い方: catchup-switch-case.py <" + "|".join(CASES) + ">")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        # 開発者の global / system の git 設定（core.hooksPath・status.showUntrackedFiles・commit.gpgsign）を
        # 読ませない。検査側の git も機械側（localgit.run は環境を継ぐ）も同じ空の設定で動く
        os.environ["GIT_CONFIG_GLOBAL"] = write(tmp, "gitconfig", "")
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        print(CASES[sys.argv[1]](tmp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
