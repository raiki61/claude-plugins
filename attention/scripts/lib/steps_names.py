"""/check-world の、PR の中の名前（設計 attention/docs/small-workflows-design.md の 3.2・3.7）。

依頼の行の識別子（呼び手が steps/world/excerpts.py の banned_tokens で取り出して渡す）のうち、PR の差分かリポジトリの中で
定義されたものだけを、PR の中の名前に数える。依頼の行に書かれた世の中の製品・標準の名前（PostgreSQL・pg_stat_activity など）は、
依存の一覧になくても数えない（#2637 の 1 回目で、探す役の行 2・行 12 が PostgreSQL で 3 周差し戻されて落ちた。
attention/docs/measures/2637-world-result.md）。
定義の形は、ファイルのパス（とその後ろの部分）・コードの定義の文（def・class・const など）・行の頭のキーか代入・SQL の CREATE。
文書（.md・.mdx・.markdown・.adoc・.rst・.txt）の中の言及と、コードのコメントの行の言及は定義に数えない。
前は steps-prep.py に在った（2026-12-08、タスク f641c7 で下ろした）。
"""

import posixpath
import re

import steps_io

DOC_EXCLUDE = [":(exclude)*.md", ":(exclude)*.mdx", ":(exclude)*.markdown", ":(exclude)*.adoc", ":(exclude)*.rst",
               ":(exclude)*.txt"]
COMMENT_LINE = re.compile(r"^\s*(#|//|/\*|\*|--|<!--)")


def defined_patterns(token):
    e = re.escape(token)
    end = r"(?![\w$])"
    return [
        re.compile(r"\b(def|class|function|func|fn|const|let|var|type|interface|enum|struct)\s+" + e + end),
        re.compile(r"^\s*(export\s+)?[\"']?" + e + r"[\"']?\s*(:|=(?!=))"),
        re.compile(r"(?i:\bcreate\s+(or\s+replace\s+)?(table|view|function|index|type|schema)\s+(if\s+not\s+exists\s+)?)"
                   + e + end),
    ]


def _paths(base, head):
    """base と head の追跡ファイルのパスと、その後ろの部分（a/b/c.py なら b/c.py・c.py と各段の名）"""
    paths = set()
    for rev in (base, head):
        for f in steps_io.must_git("-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", rev).splitlines():
            parts = [x for x in f.split("/") if x]
            paths |= {"/".join(parts[i:]) for i in range(len(parts))} | set(parts)
    return paths


def _repo_names():
    """作業場のフォルダの名と、origin の URL の owner と name（小文字）"""
    top = posixpath.basename(steps_io.must_git("rev-parse", "--show-toplevel").strip().replace("\\", "/"))
    rc, url = steps_io.git("remote", "get-url", "origin")
    return {top.lower()} | ({x.lower() for x in re.split(r"[/:]", re.sub(r"\.git$", "", url.strip()))[-2:] if x}
                            if rc == 0 else set())


def _defined_in(token, revs):
    """revs のどれかの、文書を除くファイルのコメントでない行に、token の定義の形が在るか"""
    pats = defined_patterns(token)
    for rev in revs:
        rc, found = steps_io.git("grep", "-I", "-h", "-F", "-w", "-e", token, rev, "--", ".", *DOC_EXCLUDE)
        if rc == 0 and any(p.search(ln) for ln in found.splitlines() if not COMMENT_LINE.match(ln) for p in pats):
            return True
    return False


def own_names(tokens, base, head):
    """識別子 tokens（並べた一覧）のうち、PR の差分（base と head）かリポジトリの中で定義されたもの（同じ並び）"""
    paths, repo = _paths(base, head), _repo_names()
    return [t for t in tokens if t in paths or t.lower() in repo or _defined_in(t, (head, base))]
