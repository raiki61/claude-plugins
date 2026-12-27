"""ローカルの git を呼ぶ下回り。上限の秒つきで git を起動し（run・git）、リポジトリ・ブランチ・commit・変わったファイルの一覧を問い合わせる。

失敗は None（か run の終了コード None）で返し、例外にしない——地図の材料が無くても本体の報告は成り立つ。
読み手の git の設定で出力の形が変わらないよう、diff には DIFF_SANE を付ける。

〈path〉ローカルの git の path の一覧（status・numstat・ls-tree・name-status）は -z（NUL 区切り）で読む——引用形にならず、
改名の矢印（" -> "・"{old => new}"）を文字列から割らずに済む（矢印を割る読み方は、path に " -> " や改行が入ると
別の path に化ける）。"""

from __future__ import annotations

import os
import shutil
from collections.abc import Collection, Iterable, Mapping
from typing import NamedTuple, NewType

from . import extcmd  # 外のコマンドを上限の秒つきで走らせる

__all__ = [
    "CONFIG_SANE", "DIFF_SANE", "Branch", "Change", "Oid", "Range", "Top",
    "run", "git", "repo_top", "has_commit", "current_branch", "branch_exists", "default_branch_ref", "commit_oid",
    "commit_range", "pathspecs", "diff_base", "name_status", "changed_pairs", "tracked_set", "tracked_names",
]

# どれも中身は字で、並べて渡しても取り違えが見えないので、型の検査だけが見る別の型にする（値が生まれる下の問い合わせが付ける）
Top = NewType("Top", str)        # チェックアウトのルートのフォルダ
Branch = NewType("Branch", str)  # ブランチの名前（refs/heads/ の後ろ）
Oid = NewType("Oid", str)        # commit の名前（40 桁）
Range = NewType("Range", str)    # 差を取る範囲 "A..B"

# 読み手の git の設定のうち、出力の形を変える物を git の既定に戻す（-c は設定のファイルより強い）。
# diff.relative=true は下の階層から呼ぶと path が cwd からの相対になり、cwd の外の file が落ちる（--no-relative は git 2.28 から。
# 古い git は知らない設定の -c を黙って捨てる）。diff.renames と status.renames は改名の探し方で、copies だと複写先を元との差にして
# そのままの複写に中身も行数も無くなり、false だと改名を削除と新規に割る。既定（true。改名だけを探す）に固定すると、木の組・行数・
# コードブロックの diff が同じ探し方になり、設定ごとに組を取り直して合わせる所が要らない。
CONFIG_SANE = ("-c", "diff.relative=false", "-c", "diff.renames=true", "-c", "status.renames=true")


def run(*args: str, cwd: extcmd.Where = None, timeout: float | None = 15,
        env: Mapping[str, str] | None = None) -> extcmd.Done:
    """git を呼んで Done（終了コード, stdout, stderr）を返す。失敗の言い分（stderr）が要るとき用（/catchup の
    git switch）。git がない・timeout・起動できないなら (None, "", 理由)。timeout は読むだけの呼び出し用
    ——書く操作（switch）は timeout=None で呼ぶ。途中で殺すと書きかけの木と index.lock が残る（実測）。
    stdin は閉じる（hook や filter が入力待ちで固まらない）。env は環境に足す変数（/catchup の fetch が
    GIT_TERMINAL_PROMPT=0 を足す。git は認証を stdin でなく端末に聞くので、stdin を閉じるだけでは固まる）。
    LC_ALL=C は常に足す。呼び手は stderr の英文（"couldn't find remote ref"・"Switched to"・"Please" など）と
    比べるので、git が利用者の言語で答えると一致せず、別の分岐へ黙って落ちる。"""
    exe = shutil.which("git")
    if not exe:
        return extcmd.Done(None, "", "git が見つからない")
    return extcmd.run([exe, *CONFIG_SANE, *args], cwd=cwd, timeout=timeout, env={"LC_ALL": "C", **(env or {})})


def git(*args: str, cwd: extcmd.Where = None) -> str | None:
    """git を呼ぶ。ない・失敗なら None（地図の材料はなくても本体の報告は成り立つ）。"""
    rc, out, _ = run(*args, cwd=cwd)
    return out if rc == 0 else None


def repo_top(cwd: extcmd.Where = None) -> Top | None:
    out = git("rev-parse", "--show-toplevel", cwd=cwd)
    return Top(out.strip()) if out else None


def has_commit(oid: Oid | None, cwd: extcmd.Where = None) -> bool:
    """commit oid をローカルに持っているか（^{commit} で tag / blob を除く）。oid がなければ False。"""
    return bool(oid) and git("cat-file", "-e", f"{oid}^{{commit}}", cwd=cwd) is not None


def current_branch(cwd: extcmd.Where = None) -> Branch | None:
    """今のブランチ名。detached なら ""、読めなければ None（区別が要らない呼び手は or "" で受ける）。"""
    out = git("branch", "--show-current", cwd=cwd)
    return Branch(out.strip()) if out is not None else None


_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git の空の木。最初の commit には親がない


def branch_exists(token: str, cwd: extcmd.Where = None) -> bool:
    """token がローカルのブランチか、origin にだけ有るブランチか。ブランチなら「移る」対象（仕様の原則 1）で、commit より先に見る。
    照合は show-ref の完全一致——rev-parse だと HEAD~1 が refs/remotes/origin/HEAD の親に解けてブランチ扱いになる（実走で実測。
    仕様のセクション 3: HEAD~n は commit で、ブランチが勝つのは同じ語がブランチの名前のときだけ）。HEAD はブランチではない（origin/HEAD は
    symbolic ref で show-ref に通る）。"""
    if token == "HEAD":
        return False
    return any(git("show-ref", "--verify", "--quiet", ref, cwd=cwd) is not None
               for ref in (f"refs/heads/{token}", f"refs/remotes/origin/{token}"))


def default_branch_ref(cwd: extcmd.Where = None) -> str | None:
    """既定ブランチの追跡 ref（origin/main など）。origin/HEAD がなければ origin/main・origin/master を試す。"""
    out = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=cwd)
    if out and out.strip().startswith("refs/remotes/"):
        return out.strip()[len("refs/remotes/"):]
    for cand in ("origin/main", "origin/master"):
        if git("rev-parse", "--verify", "--quiet", cand, cwd=cwd) is not None:
            return cand
    return None


def commit_oid(token: str, cwd: extcmd.Where = None) -> Oid | None:
    """token が指す commit の oid（sha・HEAD~2・タグ・ブランチ名も通る）。commit でなければ None。"""
    out = git("rev-parse", "--verify", "--quiet", f"{token}^{{commit}}", cwd=cwd)
    oid = (out or "").strip()
    return Oid(oid) if oid else None


def commit_range(oid: Oid, cwd: extcmd.Where = None) -> Range:
    """その commit 1 つ分の diff の範囲。親がない（最初の commit）なら空の木と比べる。
    merge commit は第 1 親との差（git show の既定と同じ）。"""
    parent = git("rev-parse", "--verify", "--quiet", f"{oid}^", cwd=cwd)
    return Range(f"{(parent or '').strip() or _EMPTY_TREE}..{oid}")


# 読み手の git 設定で diff の形が変わるのを止める。color.ui=always は tty でなくても ANSI を出し、
# diff.external と .gitattributes の diff driver は unified diff を出さず、textconv は行を書き換える。
# 前の 2 つは split_diff の "diff --git " 一致を外して全 file が「中身が diff にない」という嘘の断りになり、
# textconv は嘘の行を枠に貼る（どれも実測）。他人の checkout（fork）は相手の .gitattributes を持つ。
# diff.mnemonicPrefix=true は `git diff HEAD` の接頭辞を c/ w/ にし、gitdiff の見出しの照合（a/ b/ だけ）が外れる。
# 設定のうち -c で既定に戻せる物（diff.relative・diff.renames・status.renames）は run() の CONFIG_SANE が止める
DIFF_SANE = ("--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/")


# pathspec は既定で glob と magic を解釈する。`*` や `[` を含む file 名が別の file に当たり、先頭が `:` の
# path は magic として読まれる。:(top,literal) で literal 固定・リポジトリのルートからの相対にする
# （cwd が下の階層でも、git が返す path はいつもルートからなので）
def pathspecs(names: Iterable[str]) -> list[str]:
    return [f":(top,literal){n}" for n in names]


def diff_base(rev: str = "HEAD", cwd: extcmd.Where = None) -> str:
    """diff の比べる元。HEAD がまだない（git init の直後で commit が 1 つもない）なら空の木——HEAD のまま
    渡すと git diff が失敗し、木は出るのに中身が「出せない」になる（実測）。HEAD 以外はそのまま。"""
    if rev == "HEAD" and git("rev-parse", "--verify", "-q", "HEAD", cwd=cwd) is None:
        return _EMPTY_TREE
    return rev


class Change(NamedTuple):
    """変わった file 1 つ。"""

    status: str      # --name-status の状態（M・A・D・R100 など）
    old: str | None  # 改名・複写の元の path
    path: str


def name_status(cwd: extcmd.Where = None, rev: str = "HEAD") -> list[Change] | None:
    """rev と比べて変わった file を Change（状態, 改名の元の path か None, path）の並びで。-z なので path は引用形に
    ならない。失敗なら None。"""
    text = git("-c", "core.quotePath=false", "diff", *DIFF_SANE, "--name-status", "-z", rev, "--", cwd=cwd)
    if text is None:
        return None
    parts = [p for p in text.split("\0") if p]
    out: list[Change] = []
    i = 0
    while i + 1 < len(parts):
        if parts[i][:1] in ("R", "C"):     # R100\0旧\0新
            out.append(Change(parts[i], parts[i + 1], parts[i + 2]))
            i += 3
        else:
            out.append(Change(parts[i], None, parts[i + 1]))
            i += 2
    return out


def changed_pairs(cwd: extcmd.Where = None, rev: str = "HEAD") -> list[tuple[str, tuple[str, ...]]] | None:
    """rev と比べて変わった file を [(振り分けに使う path, git に渡す path の組)]。改名は新旧を 1 組で
    返す——新側だけを pathspec に渡すと git が対を作れず、中身の変更が消えて全行 + の「新規」diff に
    なる（実測）。改名の探し方は run() が既定に固定するので、ここで組んだ対と中身の diff の対は一致する。
    失敗なら None。"""
    recs = name_status(cwd=cwd, rev=rev)
    if recs is None:
        return None
    return [(path, (old, path) if old and status[:1] == "R" else (path,)) for status, old, path in recs]


def tracked_set(cwd: extcmd.Where, paths: Collection[str]) -> set[str]:
    """paths のうち index が追跡しているもの。1 回の ls-files で（file ごとに聞くと N 回 spawn する）。
    -z は path を引用形にしないため（日本語名が集合と一致する）。paths が空だと ls-files は全 file を
    列挙するので、空集合を返す。paths はルートからの相対——cwd が下の階層でも当たるよう :(top,literal) で
    渡し、返りもルートからにする（--full-name。既定は cwd からの相対）。"""
    if not paths:
        return set()
    out = git("ls-files", "-z", "--full-name", "--", *pathspecs(paths), cwd=cwd) or ""
    return set(filter(None, out.split("\0")))


def tracked_names(top: extcmd.Where, d: str) -> list[str] | None:
    """階層 d（"." はルート）の、HEAD が追跡している名前。なければ None。
    os.listdir だと .venv や __pycache__ が「既存」に混ざるので ls-tree で数える。"""
    args = ["ls-tree", "-z", "HEAD"]
    args += [] if d == "." else ["--", d + "/"]
    out = git(*args, cwd=top)
    if not out:
        return None
    names = []
    for line in out.split("\0"):
        # <mode> SP <type> SP <hash> TAB <path>
        meta, _, path = line.partition("\t")
        if not path:
            continue
        base = os.path.basename(path)
        names.append(base + "/" if meta.split()[1:2] == ["tree"] else base)
    return sorted(names)
