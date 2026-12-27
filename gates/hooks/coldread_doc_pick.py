"""coldread-gate.py の部品: 待ちの一覧の文書のうち、読む物の選び。短すぎる・読まない印・一時の置き場・
キャッシュの置き場・.git の下・生成物の印(.gitattributes)の文書を外す。"""
from __future__ import annotations

import hashlib
import os
import tempfile
import typing
from collections.abc import Collection, Iterable

from coldread_lib import git_bytes
from coldread_common import CONFIG_DIR


DOC_MIN_LEN = int(os.environ.get("COLDREAD_DOC_MIN_LEN", "300"))   # これ未満の文書は読まない(字)
# 1 行目にこの印が在る文書は読まない(書き手が意図して置く逃げ道。印がファイルに残るので記録は要らない)。
# coldwrite(このゲートに移る前の、書く前に止めるゲート)の印もそのまま効かせる
DOC_SKIP_MARKS = ("coldread:skip", "coldwrite:skip")
GENERATED_ATTR = "linguist-generated"
SKIP_ATTR = "coldread"   # .gitattributes で -coldread(unset)にした文書は読まない


def _spellings(dirs: Iterable[str | None]) -> set[str]:
    """dirs の綴りと実パスの両方(正規化した物)の集合。綴りと実体の違うルート(symlink)でも、どちらの書き方のパスも当てる。"""
    return {os.path.normcase(f(d)) for d in dirs if d for f in (os.path.abspath, os.path.realpath)}


def _tmp_roots() -> set[str]:
    """一時の置き場のルートの集合(正規化した綴りと実パスの両方)。

    既定は Python の tempfile が一時フォルダを選ぶ候補(環境変数 TMPDIR・TEMP・TMP と OS の決まった場所。最後の候補の
    カレントディレクトリは除く)と、実際に選んだ tempfile.gettempdir()。gettempdir() だけでは足りない: macOS では
    TMPDIR が /var/folders/… を指し、Claude Code の scratchpad(/private/tmp/claude-<uid>/…)は /tmp の下にある
    (2026-10-16 に実測)。macOS の /tmp → /private/tmp・/var → /private/var のように綴りと実体が違うので、両方を持つ。
    COLDREAD_TMP_DIRS(os.pathsep 区切り)が在れば、既定の代わりにそれを使う(試験は一時フォルダの下で走るので)。
    """
    dirs: list[str | None]
    raw = os.environ.get("COLDREAD_TMP_DIRS")
    if raw is not None:
        dirs = [*raw.split(os.pathsep)]
    else:
        dirs = [tempfile.gettempdir(), *map(os.environ.get, ("TMPDIR", "TEMP", "TMP"))]
        if os.name == "nt":
            dirs += [os.path.expanduser(r"~\AppData\Local\Temp"), os.path.expandvars(r"%SYSTEMROOT%\Temp")]
        else:
            dirs += ["/tmp", "/var/tmp", "/usr/tmp"]
    return _spellings(dirs)


def _cache_root() -> str:
    """利用者のキャッシュの置き場。XDG_CACHE_HOME、無い・空・相対パスなら ~/.cache。

    XDG Base Directory の仕様(https://specifications.freedesktop.org/basedir/latest/)は、ここを利用者ごとの必須でないデータ
    (non-essential data)の置き場と決め、環境変数の相対パスは無視せよとする。消えてよい物の置き場なので、一時の置き場と同じに扱う。
    前は読んでいて、窓口の会話が部署へ渡すタスクの文と受けた答えの控えを ~/.cache/desk/ に置くたびに、渡し終えた控えの詰まりで
    会話が起きていた(2026-12-21〜23 の docs.log。タスク 164267)。
    """
    raw = os.environ.get("XDG_CACHE_HOME", "")
    return raw if os.path.isabs(raw) else os.path.join(os.path.expanduser("~"), ".cache")


def _job_tmp(p: str, jobs_roots: Iterable[str]) -> bool:
    """正規化したパス p が、Claude Code の会話ごとの一時の置き場 <jobs>/<会話の id>/tmp の下か。

    場所の決まりは公式の文書(agent-view「Where state is stored」の `~/.claude/jobs/<id>/tmp/`「Per-session scratch
    directory」と、env-vars の CLAUDE_JOB_DIR。2026-10-16 に確認)。jobs は設定の置き場(CLAUDE_CONFIG_DIR)の下。
    0.16.0 の一時の置き場のルートはこれを含まず、部署が結果報告のために書く要約(jobs/<id>/tmp/summary.md など)を読んでいた
    (2026-10-16 の docs.log)。会話の id ごとに置き場が在るので、ルートの集合でなく形で見る。
    """
    for jobs in jobs_roots:
        try:
            rel = os.path.relpath(p, jobs)
        except ValueError:   # noqa: S112 Windows で別のドライブ
            continue
        parts = rel.split(os.sep)
        if parts[0] != os.pardir and len(parts) >= 3 and parts[1] == "tmp":
            return True
    return False


def _scratch(path: str) -> bool:
    """git の作業ツリーの外で、一時の置き場かキャッシュの置き場の下に在るファイルか(書いた役が自分のために置いた写し・タスクの文書。読まない)。"""
    roots = _tmp_roots() | _spellings([_cache_root()])
    job_dir = os.environ.get("CLAUDE_JOB_DIR")   # 会話が jobs の外に置かれても、その会話の分はルートとして見る
    if job_dir:
        roots |= _spellings([os.path.join(job_dir, "tmp")])
    jobs_roots = _spellings([os.path.join(CONFIG_DIR, "jobs")])
    under = False
    for p in _spellings([path]):
        under = under or _job_tmp(p, jobs_roots)
        for r in roots:
            try:
                under = under or os.path.commonpath([p, r]) == r
            except ValueError:   # noqa: S110 Windows で別のドライブ
                pass
    if not under:
        return False
    # これらの置き場の下でも、git の作業ツリーの中なら人に見せる文書として読む。git が無い・時間切れなら外と見る
    d = os.path.dirname(os.path.abspath(path))
    return not (os.path.isdir(d) and git_bytes(["rev-parse", "--show-toplevel"], d))


def _in_git_dir(path: str) -> bool:
    """.git の下のファイルか(リポジトリの管理の場所。worktree の git の場所 .git/worktrees/<名前>/ も含む)。

    git は .git の名前を持つパスを索引に入れない(https://github.com/git/git/blob/master/read-cache.c の verify_path。ローカルの git でも
    update-index が「Invalid path」で断る)ので、
    ここのファイルは commit も push もされず、書いた会話と AI だけが読む: 部署へのタスクの下書き(--brief)・窓口の台帳
    (works-factory の .git/wf-briefs/decisions.md)・段取りのメモ(my_notes の .git/company/desk-backlog.md)など。外へ出す文は
    投稿の前の検査が、持ち主への問いは結果報告の前の検査が、送る時に読む。前は読んでいて、p2 の docs.log(2026-10-16〜11-04)では
    読んだ回の 13%(211 回)・読みの秒数の 20% が .git の下で、decisions.md は 39 回読んで 39 回とも窓口を呼び起こした(タスク e27b1f)。
    """
    for p in {os.path.abspath(path), os.path.realpath(path)}:
        if ".git" in (part.lower() for part in os.path.dirname(p).split(os.sep)):
            return True
    return False


class DocText(typing.NamedTuple):
    """読む文書の本文。"""
    text: str
    digest: str   # 中身のハッシュ


class Skip(typing.NamedTuple):
    """読まない文書。"""
    why: str


def doc_to_read(path: str, seen: Collection[str]) -> DocText | Skip:
    """読む文書の本文か、読まない訳。"""
    if _scratch(path):
        return Skip("一時の置き場かキャッシュの置き場(git の外)")
    if _in_git_dir(path):
        return Skip("git の管理の場所(.git の下)")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return Skip("読めない(%s)" % type(e).__name__)
    first = text.split("\n", 1)[0]
    if any(mark in first for mark in DOC_SKIP_MARKS):
        return Skip("1 行目に逃げ道の印")
    if len(text) < DOC_MIN_LEN:
        return Skip("%d 字(%d 字未満は読まない)" % (len(text), DOC_MIN_LEN))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if digest in seen:
        return Skip("同じ中身を前に読んだ")
    return DocText(text, digest)


def _generated(paths: Iterable[str]) -> set[str]:
    """読まない印の付いた文書。git の属性 linguist-generated(GitHub Linguist の、人が書いていない生成物の印)か -coldread。

    linguist-generated の値の読み方は Linguist に合わせる(lib/linguist/lazy_blob.rb の boolean_attribute: 付いていて
    "false" でなければ生成物)。git check-attr は付いていない・-linguist-generated を unspecified・unset と返す。
    coldread は unset(-coldread)だけを外す印にする。git の外の文書は印が無い側。
    """
    by_dir: dict[str, list[str]] = {}
    out: set[str] = set()
    for p in paths:
        by_dir.setdefault(os.path.dirname(p) or ".", []).append(p)
    for d, ps in by_dir.items():
        got = git_bytes(["check-attr", "-z", "--stdin", GENERATED_ATTR, SKIP_ATTR], d,
                   b"".join(os.path.basename(p).encode("utf-8") + b"\0" for p in ps))
        if got is None:
            continue   # 印を引けない: 生成物と見ずに読む側に倒す(読まずに通す側には倒さない)
        f = got.decode("utf-8", "replace").split("\0")
        for k in range(0, len(f) - 2, 3):
            if (f[k + 2] not in ("unspecified", "unset", "false") if f[k + 1] == GENERATED_ATTR else f[k + 2] == "unset"):
                out.update(p for p in ps if os.path.basename(p) == f[k])
    return out
