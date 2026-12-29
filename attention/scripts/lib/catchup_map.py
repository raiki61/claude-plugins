"""/catchup の変更の地図の入力データ。変更ファイルのツリー（filetree）・並びのフォルダ・merge 済みの PR の規模・関数ごとの差分。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import functools
from collections.abc import Collection, Mapping, Sequence
from typing import NamedTuple, Optional

import changeframe
import changemap
import filelang
import fileoutline
import filetree
from kit import gitdiff
from ghnode import Repo
import catchup_fetch
import catchup_node
from catchup_node import ChangedFile, PullRequest

Siblings = Sequence[tuple[str, Optional[list[str]]]]  # (フォルダ, 追跡しているファイル名)。ローカルにないフォルダは None


# PR なら作者を問わず出す。戻るとき「何の PR か」も失われている——自分の PR でも（理由は冒頭の
# 〈末尾の入力データ〉）。それでも行の要約は出さない（思い出す助けにならず、AI が要約すると実物と違う
# 言葉になる）。出すのは置き場所・骨組み・配線の入力データで、判断はしない。AI はここから選んで並べ、散文
# だけ自分で書く。部品は scripts/lib/ の changemap・changeframe・filetree など（置き場は attention/docs/code-layout.md）。
#
# 出すもの:
#   - 変更ファイルの一覧（種別と ±行数）と、直近マージの規模の目安
#   - 変更ファイルのツリー（周辺の既存を薄く並べたもの。そのまま diff のコードブロックに貼れる）
#   - 名前の言及（追加行が他の変更ファイルの名前を含む関係と、その行。呼び出しの当たり）
#   - 新規ファイルの先頭コメント / docstring（作者の自己紹介）と骨組み（step 名・def・上位 key）
#   - 既存ファイルの変更（今の姿に帯を入れたコードブロック。関数まるごと。lib/changeframe.py の「変更の枠」）
#
# 行は 1 文字も変えずに `| ` の後ろに出す。AI が写す元になるので、ここで整えると写した先が実物と
# 違ってしまう。

TREE_NOTE = "  変更ファイルのツリー（行頭 + が新規・~ が変更・- が削除。そのまま diff のコードブロックに貼る）:"
MAP_SIBLINGS_CAP = 40    # 同じ階層の名前の上限（入力データの一覧。ツリーは lib が数件に絞る）
MAP_DIFF_CAP = 400_000   # 取った diff（ローカルなら git diff -W、なければ gh pr diff）がこの文字数を超えたら中身の
                         # 抽出をやめる。-W は文脈が関数まるごとに広がるので、同じ PR でも gh より早く当たる


def sibling_dirs(repo: Repo, paths: Collection[str]) -> Optional[Siblings]:
    """ローカルの checkout が同じリポジトリなら、変更ファイルと同じ階層の追跡ファイル名を返す。
    違えば None。中身はローカルの HEAD のもので、PR の head ではない。"""
    top = catchup_fetch.local_checkout(repo)
    if not top:
        return None
    sib = changemap.siblings_for(top, paths)
    return [(d, sib[d]) for d in sorted(sib)]


@functools.lru_cache(maxsize=None)
def merged_size_context(repo: Repo) -> Optional[tuple[int, int, int]]:
    """直近マージ 60 本の行数（追加＋削除）の中央値と上位 25%。「大きい PR か」の目安。"""
    out = catchup_fetch.gh_try("pr", "list", "-R", repo.slug, "--state", "merged",
                 "--limit", "60", "--json", "additions,deletions")
    if not out:
        return None
    sizes = sorted(catchup_node.read_line_counts(out))
    if not sizes:
        return None
    n = len(sizes)
    return n, sizes[n // 2], sizes[min(n - 1, (3 * n) // 4)]


def scale_text(node: PullRequest, repo: Repo) -> str:
    """PR の規模と、直近マージの規模の目安。地図と HTML の札が同じ文を使う。"""
    size = f"{node.size.files} ファイル +{node.size.additions}/-{node.size.deletions}"
    ctx = merged_size_context(repo)
    return size + (f" ／ 直近マージ {ctx[0]} 本の中央値 {ctx[1]} 行、上位 25% {ctx[2]} 行" if ctx else "")


def render_map(node: PullRequest, repo: Repo) -> str:
    out: list[str] = []
    w = out.append
    files = sorted(node.files.nodes, key=lambda f: f.path)
    paths = [f.path for f in files]

    w("## 変更の地図（入力データ。PR なら作者を問わず出る。焦点で他の入力データに絞ったときだけ出ない）")
    w("  `| ` の後ろは 1 文字も変えていない。写すときはそのまま使う")
    w("  規模: " + scale_text(node, repo))
    if node.files.missing:
        w(f"  変更ファイルは {node.files.total} 件中、先頭の {len(files)} 件だけ取った")
    w("  変更ファイル（ADDED = 新規）:")
    out.extend(f"    {f.change:9} {'+%d/-%d' % (f.additions, f.deletions):<12} {f.path}" for f in files)
    sib = sibling_dirs(repo, paths)
    _sibling_lines(out, sib)
    _tree_lines(out, files, sib, repo)

    # diff はローカルに base と head があれば git（コードは関数まるごと、散文は前後 PROSE_CONTEXT 行）、なければ gh pr diff（文脈 3 行）。
    # 先頭・骨組み・名前の言及は + の行しか見ないので、文脈の広さで変わらない
    diff = pr_function_diff(repo, node)
    if diff is None:
        w("  中身: 出せない（diff が取れない。gh pr diff が失敗した）")
        return "\n".join(out)
    if len(diff.text) > MAP_DIFF_CAP:
        w(f"  中身: 出さない（diff が {len(diff.text)} 文字で上限 {MAP_DIFF_CAP} を超える）")
        return "\n".join(out)
    hunks, renames = gitdiff.split_diff(diff.text)
    _mention_lines(out, paths, hunks)
    _new_file_lines(out, [f.path for f in files if f.change == "ADDED"], hunks)
    _changed_file_lines(out, [f for f in files if f.change != "ADDED"], diff, renames)
    return "\n".join(out)


def _sibling_lines(out: list[str], sib: Optional[Siblings]) -> None:
    """同じ階層の既存のファイル（sibling_dirs の答え。None はローカルがこのリポジトリでない）。"""
    w = out.append
    if sib is None:
        w("  同じ階層の既存: 出せない（ローカルがこのリポジトリの checkout ではない）")
        return
    w("  同じ階層の既存（ローカルの HEAD が追跡しているファイル。変更ファイル自身も含む）:")
    for d, names in sib:
        if names is None:
            w(f"    {d}/: ローカルにない階層")
            continue
        shown = names[:MAP_SIBLINGS_CAP]
        more = f" …ほか {len(names) - len(shown)}" if len(names) > len(shown) else ""
        w(f"    {d}/ ({len(names)}): " + " ".join(shown) + more)


_MARKS: dict[str, filetree.Mark] = {"ADDED": "+", "DELETED": "-"}  # GitHub の changeType → 木の印。ほかは変更


def _tree_lines(out: list[str], files: Sequence[ChangedFile], sib: Optional[Siblings], repo: Repo) -> None:
    """変更ファイルを同じ階層の既存の中に置いた木。"""
    entries = []
    for f in files:
        mark = _MARKS.get(f.change, "~")
        entries.append(filetree.Entry(f.path, mark, filetree.change_note(mark, f.additions, f.deletions)))
    out.append(TREE_NOTE)
    out.extend(filetree.render_tree(entries, dict(sib) if sib else None, root_label=repo.name))


def _mention_lines(out: list[str], paths: Sequence[str], hunks: Mapping[str, list[str]]) -> None:
    """追加行がほかの変更ファイルの名前を含む所（呼び出しか言及）。"""
    rel = gitdiff.call_refs([p for p in paths if not p.endswith((".adoc", ".md", ".txt"))], hunks)
    if rel:
        out.append("  名前の言及（追加行が他の変更ファイルの名前を含む。下の行が uses:・run:・-f・import なら"
                   "呼び出し、コメントなら言及だけ）:")
        for a in sorted(rel):
            for b, hits in sorted(rel[a]):
                out.append(f"    {a} → {b}")
                out.extend("    | " + ln for ln in hits)


def _new_file_lines(out: list[str], new: Sequence[str], hunks: Mapping[str, list[str]]) -> None:
    """新規ファイルの先頭と骨組み。"""
    w = out.append
    if new:
        w("  新規ファイルの先頭と骨組み:")
        for p in new:
            lines = gitdiff.added_lines(hunks.get(p, []))
            w(f"    === {p}  ({len(lines)} 行) {filelang.lang_tag(p)}")
            if not lines:
                w("    | （中身が diff にない。バイナリか空）")
                continue
            out.extend("    " + prefix + ln for prefix, ln in fileoutline.head_and_outline(
                p, lines, more="。続きは gh pr diff で見る。切れた文を作者の言葉として写さない"))


def _changed_file_lines(out: list[str], mod: Sequence[ChangedFile], diff: PrDiff, renames: Mapping[str, str]) -> None:
    """既存ファイルの変更の枠。合計の上限を超えた file は、続きを出すコマンドの案内だけにする。"""
    w = out.append
    if mod:
        frames = changeframe.framed_diff(diff.text)
        total = 0
        w("  既存ファイルの変更（" + changeframe.FRAME_NOTE + changeframe.cap_note(diff.rest) + "。" + changeframe.JUMP_NOTE
          + (f"。{diff.note}" if diff.note else "") + "）:")
        for f in mod:
            old = renames.get(f.path)
            frm = f"  旧: {old}" if old else ""
            w(f"    === {f.path}  ({f.change} +{f.additions}/-{f.deletions}){frm} "
              + filelang.lang_tag(f.path))
            info = frames.get(f.path)
            if not info:
                w("    （改名のみ。中身の変更なし）" if old and not (f.additions or f.deletions)
                  else "    （中身が diff にない。バイナリか空）")
                continue
            rows = changeframe.frame_lines(f.path, info, diff.rest)
            # 合計の上限（今のブランチの報告と同じ）。地図だけ青天井だと、散文の多い PR で報告が
            # 入力データに埋もれる。先頭の file はそれ 1 本で超えても出す
            if total and total + len(rows) > changeframe.FRAME_TOTAL_CAP:
                w(f"    （合計の上限 {changeframe.FRAME_TOTAL_CAP} 行。{diff.rest(f.path)} で出る）")
                continue
            out.extend(rows)
            total += len(rows)


class PrDiff(NamedTuple):
    """PR の diff の本文と、見出しに添える断り（関数まるごとなら ""）と、上限で切れた続きを出すコマンド。"""

    text: str
    note: str
    rest: changeframe.Rest


def pr_function_diff(repo: Repo, node: PullRequest) -> Optional[PrDiff]:
    """PR の diff をコードブロックの文脈で（コードは関数まるごと、散文は 3 行）。ローカルがこのリポジトリの checkout で
    base と head の commit を持っていれば changemap.frame_diff(base...head)。なければ gh pr diff（文脈 3 行）を
    そのまま使い、断りに理由を書く。どちらも取れなければ None。"""
    top = catchup_fetch.local_checkout(repo)
    if not top:
        return _narrow(repo, node.number, "ローカルがこのリポジトリの checkout ではない")
    if not catchup_fetch.local_range(repo, *node.ends):
        return _narrow(repo, node.number, "ローカルに base と head の commit がない。fetch すれば関数まるごとになる")
    span = f"{node.ends.base}...{node.ends.head}"
    wide = changemap.frame_diff(cwd=top, rev=span)
    if wide is None:
        return _narrow(repo, node.number, "ローカルの git diff が失敗した")
    return PrDiff(wide, "", changemap.by_git(span))


def _narrow(repo: Repo, num: int, why: str) -> Optional[PrDiff]:
    """文脈 3 行の diff（取れなければ None）と、関数まるごとにできなかった訳。gh pr diff は file で絞れない。"""
    text = catchup_fetch.gh_pr_diff(repo, num)
    return None if text is None else PrDiff(text, f"文脈は 3 行——{why}", lambda _path: f"gh pr diff {num} -R {repo.slug}")
