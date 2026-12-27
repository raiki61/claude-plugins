"""coldread-gate.py の部品: ブランチが書いた文書と、その版を git から決める(分かれ目・移しただけの行・--land との環境変数の約束)。
文書を読ませるか・止めるかは決めない(それは coldread_branch)。"""
from __future__ import annotations

import os
import typing
from collections.abc import Collection, Mapping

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


# --land(works-dispatch)が check を回すときに渡す環境変数(works-dispatch/docs/specs/2026-10-26-land-batch-design.md の 5.3)。在れば推し量り
# (_guess_branch)より先に使う。束(複数のブランチを重ねて 1 回のゲートで入れる)では、HEAD から辿れるブランチの頭が乗った部署の変更を
# 含まないので、推し量りでは乗った部署の文書をメインブランチと同じ字で読んで通してしまう
LAND_TIP = "WORKS_LAND_TIP"         # 文書を読む commit(部署のブランチの先頭)。HEAD の祖先でなければ 2 で止める
LAND_KEY = "WORKS_LAND_KEY"         # 前の回の控えの鍵だけに使う字(束なら「束ね役のブランチ batch」で、実在のブランチの鍵とぶつからない)
LAND_BRANCH = "WORKS_LAND_BRANCH"   # 読み手の呼び出しの記録の帰属を引く、実在のブランチ


class WhereError(Exception):
    """--land が渡した文書を読む commit を使えない(作業ツリーに黙って戻さず、branch-check を 2 で止める)。"""


class Where(typing.NamedTuple):
    """文書をどこから読み、どのブランチの物と見るか。"""
    key: str | None      # 前の回の控えを分ける鍵。None なら前の回を使わず、分かれ目から読む
    tip: Commit | None      # 文書を読む commit。None なら作業ツリーから読む
    branch: str | None   # 読み手の記録の帰属を引く、実在のブランチ


def _branch_where(root: GitRoot, mb: Commit, env: Mapping[str, str] | None = None) -> Where:
    """文書を読む所を決める。鍵は共通の .git の場所と、ブランチ(か --land が渡した鍵)の名前。--land の環境変数
    (LAND_TIP・LAND_KEY・LAND_BRANCH)が 1 つでも在れば、それだけを使う。読む commit が HEAD の祖先でなければ WhereError。"""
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
            raise WhereError("$%s の %s が HEAD の祖先でない(--land が渡した文書を読む commit を使えない)" % (LAND_TIP, tip))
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


def _tip_text(root: GitRoot, tip: Commit, rel: RelPath) -> str | None:
    """ブランチの頭(tip)の文書(rel)の字。tip に無い・UTF-8 でなければ None(作業ツリーから読む)。"""
    got = git_bytes(["show", "%s:%s" % (tip, rel)], root)
    try:
        return got.decode("utf-8").replace("\r\n", "\n") if got is not None else None
    except UnicodeDecodeError:
        return None   # 作業ツリーから読み、読めなければ開けなかった文書に数える


def _branch_text(root: GitRoot, tip: Commit | None, rel: RelPath, full: str) -> str:
    """文書の今の版の字。--land が文書を読む commit(WORKS_LAND_TIP)を HEAD と別に渡したとき(tip)は、その commit の字を読んで控える。"""
    text = _tip_text(root, tip, rel) if tip else None
    if text is None:
        with open(full, encoding="utf-8") as f:
            text = f.read()
    return text
