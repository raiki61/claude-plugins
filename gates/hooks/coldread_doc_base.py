"""coldread-gate.py の部品: 書く前の版の控えと取り出し。記録の口(docs-record)が書いた役ごとに控え、
読む口(docs-check)が控えから前の版の本文を取り出す(git の版なら git cat-file で読む)。"""
import hashlib
import json
import os
import shutil
import subprocess
import time

from coldread_common import _git_text, GIT_TIMEOUT
from coldread_doc_state import DOC_DIR, DOC_SNAP_KEEP, _role


DOC_BASE_DIR = os.path.join(DOC_DIR, "base")   # 書いた役ごとの、文書の前の版(またはその在り処)の控え


def _base_dir(session, agent):
    """書いた役ごとの、前の版の控えの置き場(待ちの一覧と同じ名前)。"""
    return os.path.join(DOC_BASE_DIR, _role(session, agent))


def _base_file(where, path):
    return os.path.join(where, hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()[:40] + ".json")


def _rev_entry(path, root=None, head=None):
    """文書の HEAD の版の在り処 {"rev", "root", "rel"}。git の外・HEAD の無い checkout・作業ツリーの外なら {}(全体を読む)。"""
    if not (root and head):
        out = _git_text(["rev-parse", "--show-toplevel", "--verify", "-q", "HEAD"], os.path.dirname(path) or ".")
        lines = out.split("\n") if out else []
        if len(lines) < 2 or not lines[1].strip():
            return {}
        root, head = lines[0].strip(), lines[1].strip()
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    except ValueError:   # Windows で別のドライブ
        return {}
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return {}
    return {"rev": head, "root": root, "rel": rel.replace(os.sep, "/")}


def _keep_base(where, path, entry):
    """前の版の控えを、その回で最初に記録したときのものだけ残す(後から書いた分で上書きしない。O_EXCL なので並行でも 1 つ)。"""
    try:
        os.makedirs(where, exist_ok=True)
        with open(_base_file(where, path), "x", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False)
    except OSError:  # noqa: S110
        pass   # 在る(先に記録した版が勝つ)か、書けない(全体を読む側に倒れる)


def _prune_bases():
    """終わりが来ずに残った控え(会話を閉じた等)を、走る前の控えと同じ秒数で消す。"""
    now = time.time()
    try:
        for e in os.scandir(DOC_BASE_DIR):
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                shutil.rmtree(e.path, ignore_errors=True)
    except OSError:  # noqa: S110
        pass   # 置き場が無い・消せない古い控えは次の回にまた消す(控えは役ごとの置き場で、残っても今の回の読みを崩さない)


def _cat_blobs(root, specs):
    """git cat-file --batch で <rev>:<path> の中身を読む。読めない(HEAD に無い・UTF-8 でない)ものは None。"""
    try:
        r = subprocess.run(["git", "-C", root, "cat-file", "--batch"], input="".join(s + "\n" for s in specs).encode("utf-8"),
                           capture_output=True, timeout=GIT_TIMEOUT, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.SubprocessError):
        return [None] * len(specs)
    out, pos, data = [], 0, r.stdout if r.returncode == 0 else b""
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


def _bases(where, paths):
    """{パス: 前の版の本文}。控えの無い・前の版の無い(新しい)文書は None(全体を読む)。"""
    out, revs = {}, {}
    for p in paths:
        try:
            with open(_base_file(where, p), encoding="utf-8") as f:
                e = json.load(f)
        except (OSError, ValueError):
            e = {}
        if isinstance(e.get("text"), str):
            out[p] = e["text"]
        elif e.get("rev") and e.get("root") and e.get("rel") and "\n" not in e["rel"]:
            revs.setdefault(e["root"], []).append((p, "%s:%s" % (e["rev"], e["rel"])))
        else:
            out[p] = None
    for root, items in revs.items():
        for (p, _), blob in zip(items, _cat_blobs(root, [spec for _, spec in items])):
            out[p] = blob
    return out
