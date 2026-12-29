"""coldread-gate.py の部品: ブランチが書いた文書と、その版を git から決める(分かれ目・移しただけの行・前の版へ戻しただけの文書・--land との環境変数の約束)。
文書を読ませるか・止めるかは決めない(それは coldread_branch)。"""
from __future__ import annotations

import os
import typing
from collections.abc import Collection, Mapping, Sequence

from coldread_lib import Commit, git_bytes, git_text, GitRoot, RelPath
from coldread_doc_state import DOC_EXTS
from coldread_doc_base import _cat_blobs


def _branch_docs(root: GitRoot, base: str) -> tuple[Commit, list[tuple[RelPath, str]]] | None:
    """(分かれ目の commit, [(作業ツリーのルートからのパス, 実パス)])。ブランチが足した・変えた文書だけ。分かれ目が取れなければ None。"""
    out = git_bytes(["merge-base", "HEAD", base], root)
    if not out:
        return None
    mb = Commit(out.decode("ascii", "replace").strip())
    return mb, [(r, os.path.join(root, r)) for r in _diff_docs(root, mb, "AM") if os.path.isfile(os.path.join(root, r))]


def _diff_docs(root: GitRoot, mb: Commit, kinds: str) -> list[RelPath]:
    """分かれ目 mb から HEAD までに、kinds(git diff の --diff-filter の字)の変わり方をした文書の、作業ツリーのルートからのパス。"""
    out = git_text(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=" + kinds, mb, "HEAD", "--"], root) or ""
    return [RelPath(r) for r in out.split("\0") if r.lower().endswith(DOC_EXTS)]


# ブランチが足した文書のうち、ブランチが消した・変えた文書の分かれ目の版に在った行は、移しただけの行として読み直さない(git の copy の
# 検出を行の単位でする形)。スキルの書き方の標準(docs/standards/skill-authoring.md)で SKILL.md のセクションを字を変えずに
# references/ へ移すと、前からメインブランチに在った文が新しい文書として丸ごと読まれ、元の本文の前のセクションで説明していた語が 1 本だけでは
# 取れないという詰まりが、読むたびに別の文書へ移りながら出続けた(2026-10-18、works-dispatch の dispatch の分けで
# references/ の 12 本に約 70 件。convergence-loops・graphloops の 6 本は .gitattributes の -coldread で逃がしていた)。
# 行は前後の空白と見出しの # を除いて比べる(移すとセクションの深さが変わる)。新しく書いた行(題・書き換えた指し先)を含むセクションは読む
def _line_key(line: str) -> str:
    return line.strip().lstrip("#").strip()


def _moved_lines(root: GitRoot, mb: Commit) -> set[str]:
    """ブランチが消した・変えた文書の、分かれ目の版の行(_line_key で比べる形)の集まり。"""
    rels = _diff_docs(root, mb, "DM")
    keys: set[str] = set()
    for blob in _cat_blobs(root, ["%s:%s" % (mb, r) for r in rels]) if rels else ():
        keys.update(_line_key(line) for line in (blob or "").replace("\r\n", "\n").split("\n"))
    keys.discard("")
    return keys


def _moved_base(text: str, moved: Collection[str]) -> str | None:
    """足した文書の前の版の代わり: 空行と、移した元に在った行だけを残した本文。移した行が 1 つも無ければ None(全体を読む)。"""
    lines = text.split("\n")
    kept = [line for line in lines if not _line_key(line) or _line_key(line) in moved]
    return "\n".join(kept) if any(_line_key(line) for line in kept) else None


# メインブランチに前に在った版と同じ字へ戻す文書は読ませない。前にメインブランチに在った文で、戻すブランチが書いた文ではない。
# 数える版には、ブランチの途中の commit の版(ゲートが読んだのは先頭の版だけ)と、ゲートを通さずに入った版も入る。fast-forward で入った
# 履歴からは先頭だった commit を見分けられず、分けると戻しが止まる側に倒れるので、分けない。
# 分かれ目の版とだけ比べると、戻した文が書き換えに見えて新しい文と同じに読まれ、main の CI の赤を直す git revert が、読むたびに別の語の
# 詰まりで止まった(2026-12-29。タスク 2e3b09)。戻しかどうかは commit のメッセージでなく字で決める(git revert を使わない戻しも同じに扱え、
# 戻しと書いた commit に混ぜた新しい文は読む)。見るのは文書の全体が同じ物だけ: このリポジトリの過去の戻しの commit が触った文書 59 本のうち
# 55 本が前の版と同じ字で、残りの 4 本は版ごとに書き足す CHANGELOG だった(2026-12-29 の測り)
def _past_versions(root: GitRoot, mb: Commit, rels: Collection[RelPath]) -> dict[RelPath, set[str]]:
    """{文書: メインブランチの分かれ目(mb)までに在った版の blob の SHA}。マージで入った版は、入った後の版だけを数える。"""
    out = git_text(["--literal-pathspecs", "log", "--first-parent", "-m", "--format=", "--raw", "-z", "--no-abbrev", "--no-renames", mb, "--", *rels], root)
    fields = (out or "").split("\0")
    past: dict[RelPath, set[str]] = {}
    for meta, rel in zip(fields[::2], fields[1::2]):   # 「:<前の mode> <後の mode> <前の SHA> <後の SHA> <変わり方>」とパスの組
        past.setdefault(RelPath(rel), set()).update(meta.split()[2:4])
    return past


def _restored(root: GitRoot, mb: Commit, tip: Commit | None, rels: Sequence[RelPath]) -> dict[RelPath, str]:
    """{文書: その字}。rels のうち、読む commit(tip。None なら HEAD)の版が、メインブランチに前に在った版と同じ物だけ。"""
    if not rels:
        return {}
    out = git_text(["--literal-pathspecs", "ls-tree", "-r", "-z", "--full-tree", tip or "HEAD", "--", *rels], root) or ""
    now = {RelPath(rel): meta.split()[2] for meta, _, rel in (row.partition("\t") for row in out.split("\0") if row)}
    past = _past_versions(root, mb, rels)
    same = [rel for rel, sha in now.items() if sha in past.get(rel, ())]
    texts = _cat_blobs(root, [now[rel] for rel in same]) if same else []
    return {rel: text.replace("\r\n", "\n") for rel, text in zip(same, texts) if text is not None}


# --land(works-dispatch)が check を回すときに渡す環境変数(works-dispatch/docs/specs/2026-10-26-land-batch-design.md の 5.3)。在れば推し量り
# (_guess_branch)より先に使う。束(複数のブランチを重ねて 1 回のゲートで入れる)では、HEAD から辿れるブランチの頭が乗った部署の変更を
# 含まないので、推し量りでは乗った部署の文書をメインブランチと同じ字で読んで通してしまう
LAND_TIP = "WORKS_LAND_TIP"         # 文書を読む commit(部署のブランチの先頭)。HEAD の祖先でなければ 2 で止める
LAND_KEY = "WORKS_LAND_KEY"         # 前の回の控えの鍵だけに使う字(束なら「束ね役のブランチ batch」で、実在のブランチの鍵とぶつからない)
LAND_BRANCH = "WORKS_LAND_BRANCH"   # 読み手の呼び出しの記録の帰属を引く、実在のブランチ


class Unusable(Exception):
    """渡された引数か環境変数か、走らせた場所では、ブランチの文書を読めない(作業ツリーに黙って戻さず、branch-check を 2 で止める)。"""


class Where(typing.NamedTuple):
    """文書をどこから読み、どのブランチの物と見るか。"""
    key: str | None      # 前の回の控えを分ける鍵。None なら前の回を使わず、分かれ目から読む
    tip: Commit | None      # 文書を読む commit。None なら作業ツリーから読む
    branch: str | None   # 読み手の記録の帰属を引く、実在のブランチ


def _branch_where(root: GitRoot, mb: Commit, env: Mapping[str, str] | None = None) -> Where:
    """文書を読む所を決める。鍵は共通の .git の場所と、ブランチ(か --land が渡した鍵)の名前。--land の環境変数
    (LAND_TIP・LAND_KEY・LAND_BRANCH)が 1 つでも在れば、それだけを使う。読む commit が HEAD の祖先でなければ Unusable。"""
    env = os.environ if env is None else env
    common = git_text(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    if not common:
        return Where(None, None, None)
    common = common.strip()
    if not any(env.get(k) for k in (LAND_TIP, LAND_KEY, LAND_BRANCH)):
        name = _guess_branch(root, mb)
        return Where("%s\0%s" % (common, name) if name else None, None, name)
    tip = env.get(LAND_TIP) or None
    if tip:
        got = git_bytes(["rev-parse", "--verify", "-q", tip + "^{commit}"], root)
        sha = Commit(got.decode("ascii", "replace").strip()) if got else None
        if not sha or git_bytes(["merge-base", "--is-ancestor", sha, "HEAD"], root) is None:
            raise Unusable("$%s の %s が HEAD の祖先でない(--land が渡した文書を読む commit を使えない)" % (LAND_TIP, tip))
        head = git_bytes(["rev-parse", "HEAD"], root)
        tip = None if head and head.decode("ascii", "replace").strip() == sha else sha   # HEAD なら作業ツリーから(今までと同じ)
    key = env.get(LAND_KEY) or None
    return Where("%s\0%s" % (common, key) if key else None, tip, env.get(LAND_BRANCH) or None)


def _guess_branch(root: GitRoot, mb: Commit) -> str | None:
    """環境変数の無いときの、ブランチの名前の推し量り。今のブランチの名前か、ブランチに居ない HEAD なら、HEAD から
    辿れて分かれ目(mb)から辿れないブランチが 1 本だけで、その頭が HEAD と同じときのそのブランチ(文書はいつも作業ツリーから
    読む)。ほかの形(束で重ねた先頭など)は None で、前の回を使わず作業ツリーから読む。頭と HEAD が違う形を受けると、
    束で乗った部署の文書を、そのブランチの頭と同じ字として読まずに通す。--land は版を上げる commit を足さなくなった(claude-plugins の
    docs/adr/0078-plugin-version-is-commit-sha.md)ので、頭の 1 commit 先を頭として読む形は消した。"""
    name = git_text(["symbolic-ref", "-q", "--short", "HEAD"], root)
    if name is not None:
        names = name.split()
        return names[0] if len(names) == 1 else None
    name = git_text(["for-each-ref", "--format=%(refname:short)", "--merged", "HEAD", "--no-merged", mb, "refs/heads/"], root)
    names = name.split() if name else []
    if len(names) != 1:
        return None
    heads = (git_bytes(["rev-parse", "HEAD", names[0]], root) or b"").decode("ascii", "replace").split()
    return names[0] if len(heads) == 2 and heads[0] == heads[1] else None


def _branch_text(root: GitRoot, tip: Commit | None, rel: RelPath, full: str) -> str:
    """文書の今の版の字。--land が文書を読む commit(WORKS_LAND_TIP)を HEAD と別に渡したとき(tip)は、その commit の字を読んで控える。
    tip に無い・UTF-8 でなければ、作業ツリーから読む(読めなければ、呼ぶ側が開けなかった文書に数える)。"""
    got = git_bytes(["show", "%s:%s" % (tip, rel)], root) if tip else None
    try:
        if got is not None:
            return got.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:  # noqa: S110
        pass   # tip の字が UTF-8 でない: 作業ツリーから読む
    with open(full, encoding="utf-8") as f:
        return f.read()
