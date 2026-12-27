"""部署の会話に足す、この部署が出した結果報告の、持ち主が担当者の開いた問いの文（owner_open）。毎ターンの UserPromptSubmit で
role_hook.py の prompt が呼ぶ。役の本文を組む処理と、dispatch.py の起動コマンド（RUN）は持たない（呼ぶ側が run で渡す）。
role_hook.py から分けた。
"""

from __future__ import annotations

import os
import typing

import deptattrs
import gitx
import inboxio
from nodes import deliver

if typing.TYPE_CHECKING:
    from gittypes import Git
    from porttypes import Payload


# 部署の会話に、その部署が出した結果報告の、持ち主が担当者の開いた問いを並べて足す文（owner_open）。持ち主が部署の会話で直に答えても
# 閉じる印（--settle の settled の行）を誰も書かず、ダッシュボードの回答待ちに残った（2026-12-06、タスク ff033d。開いた 53 件のうち 9 件で、
# 出した部署の会話に結果報告の後の人の発言が在った）
OPEN_MAX = 8      # 並べる問いの数（毎ターンの量に入るので絞る。古い残りは数だけ）
OPEN_CHARS = 120  # 問いの字の頭から出す字数
# terms: english-begin
OPEN_NOTE = ("works-dispatch: owner questions from this department's deliveries are still open on the board:\n{items}\n"
             "If the owner's message (typed here, or relayed in an ask or note) answers one of them or makes it moot, act on the "
             "answer, then close it with `{run} --settle <id> --text <why, quoting the owner's words>` (run it from this workspace). "
             "Do not close a question the owner has not answered. If the message does not touch them, ignore this note.")
OPEN_MORE = "- and {n} older ones (listed on the board)"
# terms: english-end


def _under(place: str | None, top: str | None) -> bool:
    """結果報告の行の from.place（打った会話の cwd。worktree の下の場所のこともある）が、worktree のルート top の中か。"""
    if not place or not top:
        return False
    place = os.path.normpath(place)
    return place == top or place.startswith(top.rstrip(os.sep) + os.sep)


def owner_open(payload: Payload, cwd: str, attrs: deptattrs.Attrs, run: str, git: Git | None = None) -> str | None:
    """部署の会話で、この作業場から出した結果報告の、持ち主が担当者の未解決の質問のうちまだ閉じていない物があれば、それを並べて、
    持ち主の発言が答えていたら --settle で閉じよと書く字（OPEN_NOTE）。無い・部署の会話でない・まだ結果報告していないなら None。
    持ち主が部署の会話で直に答えても、閉じる印（settled の行）を誰も書かず、ダッシュボードで回答待ちのまま残った（タスク ff033d）。"""
    sid = payload.get("session_id")
    if (not sid or not attrs.role or not (attrs.delivered_to or attrs.delivered)
            or attrs.session and attrs.session != sid):
        # 部署でない場所・場所の属性の会話でない会話・まだ結果報告していない部署（ログを読まずに抜ける）。結果報告したかは、書いた受信箱の
        # 控え（company.delivered-to）で見る。company.delivered は受けたタスクへの結果報告でだけ立つので、依頼の無い結果報告を拾えない。
        # 控えを書く前の版で結果報告した部署のために company.delivered も見る
        return None
    lines, more = open_lines(cwd, attrs, git)
    if more:
        lines.append(OPEN_MORE.format(n=more))
    return OPEN_NOTE.format(run=run, items="\n".join(lines)) if lines else None


def _open_questions(cwd: str, attrs: deptattrs.Attrs, git: Git) -> list[tuple[float, str, str | None, int]]:
    """cwd の作業場から出した結果報告の、まだ閉じていない未解決の質問の (時刻, 番号, 結果報告のファイル, 何件目か) の並び。新しい順。"""
    common, top = git.common_dir(cwd), git.toplevel(cwd)
    if not common or not top:
        return []
    from taskcore import goal as G, ledger, questions as Q   # ここでだけ使う（ログを読まない会話の起動を重くしない）
    # 読むのは、この作業場が結果報告を書いた受信箱だけで、行が指すほかの会社のログはたどらない。--settle は、束（元の問いとその写し）の全部の
    # 結果報告に、その結果報告の在る受信箱で閉じた印を書く（boardsettle._write_marks）ので、開いているかはこの受信箱だけで決まる。毎ターン走る
    # 所なので、全部の会社のログをたどって射影を作っていたのをやめた（2026-12-22、タスク 031a42）
    rows = ledger.merge(*[inboxio.records(x, kinds=("deliver", Q.SETTLED)) for x in deliver.place_inboxes(common, attrs)])
    mine = {r["id"] for r in rows if r.get("kind") == "deliver" and r.get("id") and isinstance(frm := r.get("from"), dict)
            and _under(frm.get("place"), top)}
    items = []
    for q in Q.groups(rows) if mine else []:
        m = next((m for m in q["members"] if m["deliver"] in mine), None) if q["settled"] is None else None
        if m:   # 写しで束ねた問いは 1 件に数える（--settle はどの番号でも束の全部を閉じる）
            items.append((G.stamp(q["members"][0]["at"]), f"{m['deliver']}#{m['n']}", m["file"], m["n"]))
    return sorted(items, key=lambda x: x[0], reverse=True)   # 新しい問いから（持ち主がこの会話で答えるのは、多くは直前の結果報告の問い）


def open_lines(cwd: str, attrs: deptattrs.Attrs, git: Git | None = None) -> tuple[list[str], int]:
    """cwd の作業場から出した結果報告の、持ち主が担当者の未解決の質問のうちまだ閉じていない物を、新しい順に 1 行ずつ
    （「- `<結果報告の番号>#<n>`: 問いの頭」。OPEN_MAX 件まで）と、並べなかった古い物の数の組。無い・まだ結果報告していないなら ([], 0)。"""
    if not (attrs.delivered_to or attrs.delivered):
        return [], 0
    items = _open_questions(cwd, attrs, git or gitx)
    if not items:
        return [], 0
    import boardview   # 問いの字を読む部品。並べる物が在るときだけ要る
    lines = []
    for _, key, path, n in items[:OPEN_MAX]:
        text = boardview.read_text(path)
        got = boardview.owner_questions_of(text) if text is not None else None
        said = (got[n - 1][1] if got and 0 < n <= len(got) else None) or "?"
        lines.append(f"- `{key}`: {said[:OPEN_CHARS]}" + ("…" if len(said) > OPEN_CHARS else ""))
    return lines, max(len(items) - OPEN_MAX, 0)
