"""coldread-gate.py の部品: 書く前の版の控えと取り出し。記録の口(docs-record)が書いた役ごとに控え、
読む口(docs-check)が控えから前の版の本文を取り出す(git の版なら git cat-file で読む)。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Iterable, Sequence

from coldread_lib import Commit, git_bytes, git_text, GitRoot, read_dict, RelPath
from coldread_doc_rows import Base
from coldread_doc_state import DOC_DIR, DOC_SNAP_KEEP, _role
from hook_input import AgentId, SessionId


DOC_BASE_DIR = os.path.join(DOC_DIR, "base")   # 書いた役ごとの、文書の前の版(またはその在り処)の控え


def _base_dir(session: SessionId, agent: AgentId) -> str:
    """書いた役ごとの、前の版の控えの置き場(待ちの一覧と同じ名前)。"""
    return os.path.join(DOC_BASE_DIR, _role(session, agent))


def _base_file(where: str, path: str) -> str:
    return os.path.join(where, hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()[:40] + ".json")


def _rev_entry(path: str, root: GitRoot = GitRoot(""), head: Commit = Commit("")) -> Base:
    """文書の HEAD の版の在り処。git の外・HEAD の無い checkout・作業ツリーの外なら空の Base(全体を読む)。"""
    if not (root and head):
        out = git_text(["rev-parse", "--show-toplevel", "--verify", "-q", "HEAD"], os.path.dirname(path) or ".")
        lines = out.split("\n") if out else []
        if len(lines) < 2 or not lines[1].strip():
            return Base()
        root, head = GitRoot(lines[0].strip()), Commit(lines[1].strip())
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    except ValueError:   # Windows で別のドライブ
        return Base()
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return Base()
    return Base(rev=head, root=root, rel=RelPath(rel.replace(os.sep, "/")))


def _keep_base(where: str, path: str, base: Base) -> None:
    """前の版の控えを、その回で最初に記録したときのものだけ残す(後から書いた分で上書きしない。O_EXCL なので並行でも 1 つ)。"""
    try:
        os.makedirs(where, exist_ok=True)
        with open(_base_file(where, path), "x", encoding="utf-8") as f:
            json.dump(base.raw(), f, ensure_ascii=False)
    except OSError:  # noqa: S110
        pass   # 在る(先に記録した版が勝つ)か、書けない(全体を読む側に倒れる)


def _prune_bases() -> None:
    """終わりが来ずに残った控え(会話を閉じた等)を、走る前の控えと同じ秒数で消す。"""
    now = time.time()
    try:
        for e in os.scandir(DOC_BASE_DIR):
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                shutil.rmtree(e.path, ignore_errors=True)
    except OSError:  # noqa: S110
        pass   # 置き場が無い・消せない古い控えは次の回にまた消す(控えは役ごとの置き場で、残っても今の回の読みを崩さない)


def _cat_blobs(root: GitRoot, specs: Sequence[str]) -> list[str | None]:
    """git cat-file --batch で <rev>:<path> の中身を読む。読めない(HEAD に無い・UTF-8 でない)ものは None。"""
    out: list[str | None] = []
    pos, data = 0, git_bytes(["cat-file", "--batch"], root, "".join(s + "\n" for s in specs).encode("utf-8")) or b""
    for _ in specs:
        nl = data.find(b"\n", pos)
        if nl < 0:
            out.append(None)
            continue
        head = data[pos:nl].split()
        pos = nl + 1
        if len(head) == 3 and head[1] == b"blob" and head[2].isdigit():
            size = int(head[2])
            try:
                out.append(data[pos:pos + size].decode("utf-8"))
            except UnicodeDecodeError:
                out.append(None)
            pos += size + 1
        else:
            out.append(None)   # missing(追跡外・新しい文書)
    return out


def _bases(where: str, paths: Iterable[str]) -> dict[str, str | None]:
    """{パス: 前の版の本文}。控えの無い・前の版の無い(新しい)文書は None(全体を読む)。"""
    out: dict[str, str | None] = {}
    revs: dict[GitRoot, list[tuple[str, str]]] = {}
    for p in paths:
        base = Base.of(read_dict(_base_file(where, p)) or {})
        if base.text is None and base.in_git() and "\n" not in base.rel:
            revs.setdefault(base.root, []).append((p, "%s:%s" % (base.rev, base.rel)))
        else:
            out[p] = base.text
    for root, items in revs.items():
        for (p, _), blob in zip(items, _cat_blobs(root, [spec for _, spec in items])):
            out[p] = blob
    return out
