"""coldread-gate.py の部品: Bash が走る前の文書の控え(docs_snapshot)と、その読み・片付け。
投稿のゲートが Bash のコマンドのたびに呼ぶので、コマンドの解析の部品を読まない(読むモジュールの数の線は gates/import-lines.toml)。"""
from __future__ import annotations

import json
import os
import re
import stat
import time

from coldread_lib import Commit, git_bytes, git_text, GitRoot, read_dict, replace_text, safe_name
from coldread_common import _lost
from coldread_doc_state import DOC_DIR, DOC_EXTS, DOC_SNAP_KEEP, docs_off, _role, _who
from coldread_doc_rows import Move, Role, Snap
from hook_input import HookInput


DOC_SNAP_DIR = os.path.join(DOC_DIR, "snap")
UNMERGED = ("DD", "AU", "UD", "UA", "DU", "AA", "UU")   # git status --porcelain の衝突の印(git-status の文書の Short Format)
COMMIT_RE = re.compile(r"\bgit\b[^\n;&|]*\bcommit\b")


def _git_docs(root: GitRoot) -> dict[str, tuple[int, int]] | None:
    """git の作業ツリー root の変更一覧(追跡外も含む)のうち文書 → {実パス: (mtime_ns, 大きさ)}。取れなければ None。"""
    out = git_text(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], root)
    if out is None:
        return None
    docs = {}
    for ent in out.split("\0"):
        if len(ent) < 4 or not ent[3:].lower().endswith(DOC_EXTS) or ent[:2] in UNMERGED:
            continue
        full = os.path.realpath(os.path.join(root, ent[3:]))   # porcelain のパスは作業ツリーのルートから
        try:
            st = os.stat(full)
        except OSError:  # noqa: S112
            continue   # 消された文書
        if stat.S_ISREG(st.st_mode):
            docs[full] = (st.st_mtime_ns, st.st_size)
    return docs


def _snap_file(hook: HookInput) -> str:
    return os.path.join(DOC_SNAP_DIR, safe_name(hook.tool_use_id) + ".json")


def _reflog(root: GitRoot, n: int) -> list[Move]:
    """HEAD の移動の記録を新しい順に n 件まで。無い・取れなければ []。"""
    out = git_text(["log", "-g", "-n", str(n), "--date=raw", "--format=%H%x1f%gd%x1f%gs%x1e", "HEAD", "--"], root)
    rows = [r.lstrip("\n").split("\x1f") for r in (out or "").split("\x1e")]
    return [Move(Commit(r[0]), r[1], r[2]) for r in rows if len(r) == 3]


DOC_NAME_RE = re.compile(r"[^\s'\"`<>|;&()=,]+")


def _named(command: str) -> list[str]:
    """コマンドの字面に現れた文書の名前(小文字)。"""
    return sorted({os.path.basename(w).lower() for w in DOC_NAME_RE.findall(command) if w.lower().endswith(DOC_EXTS)})


def docs_snapshot(hook: HookInput) -> None:
    """PreToolUse(Bash): 走る前の、cwd の git の変更一覧の文書の状態を控える。git の外ならルートは空で、静的な読みだけになる。"""
    if docs_off() or hook.tool_name != "Bash" or not hook.tool_use_id:
        return
    t0 = time.time()   # 変更一覧を取る前の時刻。差に出る書き込みは、この後に起きている
    top = git_text(["rev-parse", "--show-toplevel"], hook.cwd) if os.path.isdir(hook.cwd) else None
    root = GitRoot(top.strip()) if top else None
    docs = _git_docs(root) if root else None
    if root is None or docs is None:
        root, docs = GitRoot(""), {}
    head = git_bytes(["rev-parse", "--verify", "-q", "HEAD"], root) if root else None   # 書く前の版の在り処
    last = _reflog(root, 1) if root else []   # 走る前の HEAD の移動の記録の頭(走った間に足された分を見分ける)
    os.makedirs(DOC_SNAP_DIR, exist_ok=True)
    now = time.time()
    for e in os.scandir(DOC_SNAP_DIR):
        try:
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                os.remove(e.path)
        except OSError:  # noqa: S110
            pass   # 消せない古い控えは次の回にまた消す(古い控えは時刻で外れるので、残っても見分けを崩さない)
    command = hook.command()
    snap = Snap(root, docs, Commit(head.decode("ascii", "replace").strip() if head else ""), last[0] if last else None,
                _role(*_who(hook)), t0, tuple(_named(command)), bool(COMMIT_RE.search(command)))
    replace_text(_snap_file(hook), json.dumps(snap.raw()))


def _load_snap(hook: HookInput) -> Snap | None:
    """走る前の控え(_snap_file。読めなければ None)。読んだ控えは消す。"""
    # 無ければ None(走る前のフックが来なかった): git の差を取らず、書き込み先の読みだけで拾う
    raw = read_dict(_snap_file(hook), _lost, "走る前の文書の控えを読めない")
    if raw is None:
        return None
    try:
        os.remove(_snap_file(hook))
    except OSError as exc:
        _lost("読んだ走る前の文書の控えを消せない(古い控えは時刻で消える)", exc)
    return Snap.of(raw)


def _drop_snaps(role: Role) -> None:
    """終わった役の走る前の控えを消す。後のフックが来なかった控え(投稿のゲートや利用者に止められた Bash)を、走っている窓と
    見続けないため。"""
    try:
        for e in os.scandir(DOC_SNAP_DIR):
            raw = read_dict(e.path)
            try:
                if raw is not None and Snap.of(raw).role == role:
                    os.remove(e.path)
            except OSError:  # noqa: S112
                continue   # ほかの役が先に消した(読めない・書きかけの控えは残し、DOC_SNAP_KEEP の秒で消える)
    except FileNotFoundError:  # noqa: S110
        pass   # 控えの置き場がまだ無い: 消す物も無い
