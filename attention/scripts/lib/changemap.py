"""変更の地図を組む。ローカルの git から、変わったファイルの木（working_tree・commit_tree）と変更の中身のセクション
（frames_section）を作る。/catchup（PR の diff とローカルのブランチ・commit）と /what-am-i-doing（ローカルの変更）が共用する。

部品は役目ごとに分けてある（置き場と依存の向きは attention/docs/code-layout.md）: git を呼ぶ下回りは localgit、
diff の本文の読みは gitdiff、枠の描画は changeframe、木の描画は filetree、新しいファイルの頭と骨組みは fileoutline、
拡張子ごとの表は filelang。ここは、それらをローカルの git の答えで繋ぐ所だけを持つ。

〈立場〉判断はしない。行は 1 文字も変えずに返す——AI が写す元になるので、ここで整えると写した
先が実物と違う。出すのは置き場所（木）・骨組み（step 名・def・上位 key）・配線の当たり（名前の
言及）で、行の要約はしない（思い出す助けにならず、要約は実物と違う言葉になる）。"""

from __future__ import annotations

import os
import pathlib
from collections.abc import Iterable, Sequence
from typing import NamedTuple, Optional

import changeframe  # 同じ lib/ にある。呼び手が lib/ を sys.path に足してから読む
import filelang
import fileoutline
import filetree
from kit import extcmd, gitdiff, localgit


def frame_diff(cwd: extcmd.Where = None, rev: str = "HEAD", paths: Sequence[str] = ()) -> str | None:
    """枠のための diff。コードは関数まるごと（git diff -W）、散文・設定は文脈 PROSE_CONTEXT 行（-W は関数の境目を
    探すので、境目のない file では文脈が file 全体に広がる）。rev は比べる元（ローカルなら HEAD、PR なら
    base...head。HEAD がまだなければ空の木と比べる）。paths を省くと rev の変更 file を git に聞いて振り分ける
    （改名は新旧を同じ側に入れる——割ると対が作れない）。paths を渡しても改名の新側には旧側を足す（--frame
    新しい名前で、全行 + の「新規」にしない。changed_pairs の注意と同じ）。どれか 1 本でも失敗したら None
    （半分の diff を返すと、落ちた側の file が「変更なし」に見える）。"""
    rev = localgit.diff_base(rev, cwd)
    pairs = localgit.changed_pairs(cwd=cwd, rev=rev)
    if pairs is not None and paths:
        # 変更の一覧にない path（未追跡・変更なし）はそのまま渡す
        known = dict(pairs)
        pairs = [(p, known.get(p, (p,))) for p in paths]
    if pairs is None:
        return None
    parts = []
    for flag, group in ((("-W",), [g for key, g in pairs if not filelang.is_prose(key)]),
                        ((f"-U{changeframe.PROSE_CONTEXT}",), [g for key, g in pairs if filelang.is_prose(key)])):
        names = [n for g in group for n in g]
        if not names:
            continue
        text = localgit.git("-c", "core.quotePath=false", "diff", *localgit.DIFF_SANE, *flag, rev, "--",
                            *localgit.pathspecs(names), cwd=cwd)
        if text is None:
            return None
        parts.append(text)
    return "".join(parts)


def siblings_for(top: localgit.Top, paths: Iterable[str]) -> dict[str, list[str] | None]:
    """変更ファイルの各階層について、同じ階層の追跡ファイル名を引く。"""
    dirs = sorted({filetree.parent_dir(p) for p in paths})
    return {d: localgit.tracked_names(top, d) for d in dirs}


class ChangeTree(NamedTuple):
    """変わったファイルと、それを周りの中に置いた木の行。変更がなければどちらも空。"""

    paths: list[str]
    rows: list[str]


def working_tree(cwd: extcmd.Where = None) -> Optional[ChangeTree]:
    """ローカルの未コミットの変更。git が失敗したら None——空で返すと、呼び手が読めなかったのを「未コミットの変更なし」と断定する（15 秒の timeout など）。
    /catchup（今のブランチで呼んだとき）と /what-am-i-doing が共用。"""
    # -uall: 未追跡の階層を中のファイルに展開する（既定は "newdir/" の 1 行で、木に名前のない行が出る）
    porcelain = localgit.git("status", "--porcelain", "-z", "--untracked-files=all", cwd=cwd)
    if porcelain is None:
        return None
    entries = filetree.entries_from_records(filetree.porcelain_records(porcelain),
                                            _numstat(localgit.diff_base("HEAD", cwd), cwd))
    return _tree(entries, cwd)


def commit_tree(rev: str, cwd: extcmd.Where = None) -> Optional[ChangeTree]:
    """commit（範囲）の変更。working_tree の commit 版で、
    出す形は同じ——読む人が「ローカルの木」と「commit の木」で読み方を変えなくていい。git が失敗したら
    None（working_tree と同じ。空だと「変更なし」と読まれる）。"""
    recs = localgit.name_status(cwd=cwd, rev=rev)
    if recs is None:
        return None
    nums = _numstat(rev, cwd)
    entries = []
    for status, old, path in recs:
        mark = filetree.status_mark(status[:1])
        entries.append(filetree.Entry(path, mark, filetree.change_note(mark, *nums.get(path, (None, None)), old=old)))
    return _tree(entries, cwd)


def _numstat(rev: str, cwd: extcmd.Where) -> filetree.Numstat:
    """rev と比べた file ごとの (追加, 削除)。ローカルの木（working_tree）と commit の木（commit_tree）が共用する——改名の
    探し方は localgit.run が既定に固定するので、組（name_status・status）と行数が同じ対で数えられ、木の印と行数が食い違わない。"""
    return filetree.parse_numstat(localgit.git("diff", *localgit.DIFF_SANE, "--numstat", "-z", rev, "--", cwd=cwd))


def _tree(entries: list[filetree.Entry], cwd: extcmd.Where) -> ChangeTree:
    """entries を木に。周辺はリポジトリのルートから引く。"""
    if not entries:
        return ChangeTree([], [])
    top = localgit.repo_top(cwd)
    sib = siblings_for(top, [e.path for e in entries]) if top else None
    return ChangeTree([e.path for e in entries],
                      filetree.render_tree(entries, sib, root_label=os.path.basename(top) if top else "."))


def new_file_rows(cwd: extcmd.Where, path: str, kind: str, frame_cmd: str = "--frame") -> list[str]:
    """新規 file（未追跡・add 済み）の見出しと、先頭コメント・骨組み。file が読めなければ []。path は
    ルートからの相対なので、cwd が下の階層でもルートに繋いで読む。"""
    full = pathlib.Path(localgit.repo_top(cwd) or cwd or ".") / path
    if not full.is_file():
        return []
    try:
        lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = fileoutline.head_and_outline(path, lines, more=f"。続きは {frame_cmd} {path} か file を開く")
    return [f"    === {path} （{kind}。{len(lines)} 行。先頭と骨組みだけ——全文は {frame_cmd} {path} か file を開く）"
            + filelang.lang_tag(path)] \
        + ["    " + prefix + ln for prefix, ln in rows]


def frames_section(cwd: extcmd.Where, paths: Sequence[str], rev: str = "HEAD", frame_cmd: str = "--frame",
                   new_from_file: bool = True, jump_note: str = changeframe.JUMP_NOTE) -> list[str]:
    """変更の中身を枠で（コードは関数まるごと、散文・設定は前後 PROSE_CONTEXT 行）。/what-am-i-doing の
    「変更の中身」、/catchup のローカルだけの報告、/catchup の commit が共用する。rev は比べる元
    （ローカルなら HEAD、commit なら 親..その commit）、frame_cmd は続きを出す呼び手のコマンド。
    new_from_file が真なら新規 file はローカルの file から先頭と骨組みだけ（未コミットの新規は diff に
    ないか全行 + で、枠が何も伝えない）。偽なら diff の中身をそのまま枠にする（commit の新規）。
    追跡 file で diff に hunk がなければ（バイナリ・mode・改名だけ）その旨。"""
    text = frame_diff(cwd=cwd, rev=rev)
    if text is None:
        # 失敗を "" で飲むと、全 file を「中身が diff にない」と嘘の断りで断定する（実測）
        return ["  変更の中身: 出せない（git diff が失敗した。ツリーと件数だけが上の入力データ）"]
    frames = changeframe.framed_diff(text)
    hunks, _ = gitdiff.split_diff(text)
    tracked = localgit.tracked_set(cwd, paths) if new_from_file else set(paths)
    out = ["  変更の中身（" + changeframe.FRAME_NOTE + changeframe.cap_note(frame_cmd)
           + f"。合計は {changeframe.FRAME_TOTAL_CAP} 行まで。" + jump_note + "）:"]
    total = 0
    for path in sorted(paths):
        info = frames.get(path)
        if info is None and path in tracked:
            out.append(f"    === {path} （中身が diff にない。バイナリ・mode・改名だけ）")
        elif info is None or (info.new and new_from_file):
            out += new_file_rows(cwd, path, "add 済みの新規" if info else "未追跡の新規", frame_cmd)
        elif info.new and sum(map(len, info.blocks)) > changeframe.FRAME_FILE_CAP:
            out += _outline_rows(path, gitdiff.added_lines(hunks.get(path, [])), frame_cmd)
        else:
            rows = changeframe.frame_lines(path, info, frame_cmd=frame_cmd)
            # 足してから判定する（足す前に見ると、最後の 1 file の分だけ上限を必ず超える）。先頭の file は
            # それ 1 本で超えても出す——1 file も出さずに「上限」とだけ言う出力は材料にならない
            if total and total + len(rows) > changeframe.FRAME_TOTAL_CAP:
                out.append(f"    === {path} （合計の上限。{frame_cmd} {path} で出る）")
                continue
            out += [f"    === {path} {filelang.lang_tag(path)}", *rows]
            total += len(rows)
    return out


def _outline_rows(path: str, added: list[str], frame_cmd: str) -> list[str]:
    """commit・範囲の、1 file の上限を超える新規 file。枠は「残り 1 枠 N 行」の案内だけになって何も伝えない
    （実測: 346 行の仕様書）ので、PR の地図と同じく先頭と骨組みを出し、全文は frame_cmd で。"""
    return [f"    === {path} （新規。{len(added)} 行。先頭と骨組みだけ——全文は {frame_cmd} {path}）" + filelang.lang_tag(path),
            *("    " + prefix + ln for prefix, ln in
              fileoutline.head_and_outline(path, added, more=f"。続きは {frame_cmd} {path}"))]
