"""/catchup の変更の地図の入力データ。変更ファイルのツリー（filetree）・並びのフォルダ・merge 済みの PR の規模・関数ごとの差分。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import functools
import json

import changeframe
import changemap
import filelang
import fileoutline
import filetree
from kit import gitdiff
import catchup_fetch


# PR なら作者を問わず出す。戻るとき「何の PR か」も失われている——自分の PR でも（理由は冒頭の
# 〈末尾の入力データ〉）。それでも行の要約は出さない（思い出す助けにならず、AI が要約すると実物と違う
# 言葉になる）。出すのは置き場所・骨組み・配線の入力データで、判断はしない。AI はここから選んで並べ、散文
# だけ自分で書く。部品は scripts/lib/ の changemap・changeframe・filetree など（/what-am-i-doing と共用。置き場は attention/docs/code-layout.md）。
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


def sibling_dirs(owner, name, paths):
    """ローカルの checkout が同じリポジトリなら、変更ファイルと同じ階層の追跡ファイル名を返す。
    違えば None。中身はローカルの HEAD のもので、PR の head ではない。"""
    top = catchup_fetch.local_checkout(owner, name)
    if not top:
        return None
    sib = changemap.siblings_for(top, paths)
    return [(d, sib[d]) for d in sorted(sib)]


@functools.lru_cache(maxsize=None)
def merged_size_context(owner, name):
    """直近マージ 60 本の行数（追加＋削除）の中央値と上位 25%。「大きい PR か」の目安。"""
    out = catchup_fetch.gh_try("pr", "list", "-R", f"{owner}/{name}", "--state", "merged",
                 "--limit", "60", "--json", "additions,deletions")
    if not out:
        return None
    sizes = sorted(p["additions"] + p["deletions"] for p in json.loads(out))
    if not sizes:
        return None
    n = len(sizes)
    return n, sizes[n // 2], sizes[min(n - 1, (3 * n) // 4)]


def scale_text(node, owner, name):
    """PR の規模と、直近マージの規模の目安。地図と HTML の札が同じ文を使う。"""
    size = f"{node['changedFiles']} ファイル +{node['additions']}/-{node['deletions']}"
    ctx = merged_size_context(owner, name)
    return size + (f" ／ 直近マージ {ctx[0]} 本の中央値 {ctx[1]} 行、上位 25% {ctx[2]} 行" if ctx else "")


def render_map(node, owner, name):
    out = []
    w = out.append
    files = node.get("files") or {}
    nodes = sorted(files.get("nodes") or [], key=lambda f: f["path"])
    paths = [f["path"] for f in nodes]
    kinds = {f["path"]: f["changeType"] for f in nodes}

    w("## 変更の地図（入力データ。PR なら作者を問わず出る。焦点で他の入力データに絞ったときだけ出ない）")
    w("  `| ` の後ろは 1 文字も変えていない。写すときはそのまま使う")
    w("  規模: " + scale_text(node, owner, name))
    if files.get("totalCount", 0) > len(nodes):
        w(f"  変更ファイルは {files['totalCount']} 件中、先頭の {len(nodes)} 件だけ取った")
    w("  変更ファイル（ADDED = 新規）:")
    out.extend(f"    {f['changeType']:9} {'+%d/-%d' % (f['additions'], f['deletions']):<12} {f['path']}"
               for f in nodes)
    sib = sibling_dirs(owner, name, paths)
    _sibling_lines(out, sib)
    _tree_lines(out, nodes, sib, name)

    # diff はローカルに base と head があれば git（コードは関数まるごと、散文は前後 PROSE_CONTEXT 行）、なければ gh pr diff（文脈 3 行）。
    # 先頭・骨組み・名前の言及は + の行しか見ないので、文脈の広さで変わらない
    text, note = pr_function_diff(owner, name, node, lambda: catchup_fetch.gh_pr_diff(owner, name, node["number"]))
    if text is None:
        w("  中身: 出せない（diff が取れない。gh pr diff が失敗した）")
        return "\n".join(out)
    if len(text) > MAP_DIFF_CAP:
        w(f"  中身: 出さない（diff が {len(text)} 文字で上限 {MAP_DIFF_CAP} を超える）")
        return "\n".join(out)
    hunks, renames = gitdiff.split_diff(text)
    _mention_lines(out, paths, hunks)
    _new_file_lines(out, [p for p in paths if kinds[p] == "ADDED"], hunks)
    _changed_file_lines(out, [f for f in nodes if f["changeType"] != "ADDED"], text, renames, note)
    return "\n".join(out)


def _sibling_lines(out, sib):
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


def _tree_lines(out, nodes, sib, name):
    """変更ファイルを同じ階層の既存の中に置いた木。"""
    entries = []
    for f in nodes:
        mark = {"ADDED": "+", "DELETED": "-"}.get(f["changeType"], "~")
        entries.append({"path": f["path"], "mark": mark,
                        "note": filetree.change_note(mark, f["additions"], f["deletions"])})
    out.append(TREE_NOTE)
    out.extend(filetree.render_tree(entries, dict(sib) if sib else None, root_label=name))


def _mention_lines(out, paths, hunks):
    """追加行がほかの変更ファイルの名前を含む所（呼び出しか言及）。"""
    rel = gitdiff.call_refs([p for p in paths if not p.endswith((".adoc", ".md", ".txt"))], hunks)
    if rel:
        out.append("  名前の言及（追加行が他の変更ファイルの名前を含む。下の行が uses:・run:・-f・import なら"
                   "呼び出し、コメントなら言及だけ）:")
        for a in sorted(rel):
            for b, hits in sorted(rel[a]):
                out.append(f"    {a} → {b}")
                out.extend("    | " + ln for ln in hits)


def _new_file_lines(out, new, hunks):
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


def _changed_file_lines(out, mod, text, renames, note):
    """既存ファイルの変更の枠。合計の上限を超えた file は --frame で出す案内だけにする。"""
    w = out.append
    if mod:
        frames = changeframe.framed_diff(text)
        total = 0
        w("  既存ファイルの変更（" + changeframe.FRAME_NOTE + changeframe.FRAME_CAP_NOTE + "。" + changeframe.JUMP_NOTE
          + (f"。{note}" if note else "") + "）:")
        for f in mod:
            old = renames.get(f["path"])
            frm = f"  旧: {old}" if old else ""
            w(f"    === {f['path']}  ({f['changeType']} +{f['additions']}/-{f['deletions']}){frm} "
              + filelang.lang_tag(f['path']))
            info = frames.get(f["path"])
            if not info:
                w("    （改名のみ。中身の変更なし）" if old and not (f["additions"] or f["deletions"])
                  else "    （中身が diff にない。バイナリか空）")
                continue
            rows = changeframe.frame_lines(f["path"], info)
            # 合計の上限（/what-am-i-doing と同じ）。地図だけ青天井だと、散文の多い PR で報告が
            # 入力データに埋もれる。先頭の file はそれ 1 本で超えても出す
            if total and total + len(rows) > changeframe.FRAME_TOTAL_CAP:
                w(f"    （合計の上限 {changeframe.FRAME_TOTAL_CAP} 行。--frame {f['path']} で出る）")
                continue
            out.extend(rows)
            total += len(rows)


def pr_function_diff(owner, name, node, get_text):
    """PR の diff をコードブロックの文脈で（コードは関数まるごと、散文は 3 行）。ローカルがこのリポジトリの checkout で
    base と head の commit を持っていれば changemap.frame_diff(base...head)。なければ get_text()
    （gh pr diff。文脈 3 行）をそのまま使い、理由を返す。戻り値は (diff の本文 or None, 見出しに添える
    断り。関数まるごとなら "")。"""
    top = catchup_fetch.local_checkout(owner, name)
    if not top:
        return get_text(), "文脈は 3 行——ローカルがこのリポジトリの checkout ではない"
    base, head = node.get("baseRefOid"), node.get("headRefOid")
    if not catchup_fetch.local_range(owner, name, base, head):
        return get_text(), "文脈は 3 行——ローカルに base と head の commit がない。fetch すれば関数まるごとになる"
    wide = changemap.frame_diff(cwd=top, rev=f"{base}...{head}")
    return (wide, "") if wide is not None else (get_text(), "文脈は 3 行——ローカルの git diff が失敗した")
