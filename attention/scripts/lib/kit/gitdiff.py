"""unified diff の本文を読む。path ごとの hunk の行・改名・追加行・hunk の見出し、追加行に出るほかの変更ファイルの名前（配線の当たり）。

git も GitHub も呼ばない。本文を受け取って分けるだけ。/catchup の地図・指摘のスレッド・ページの差分の解析（catchup_diff）と、
変更の枠（changeframe）が共用する。

〈path〉GitHub のサーバ側 diff は日本語名を "\\346…" の引用形で出す。戻さないと GraphQL の path と
突き合わせられず、その file の中身が黙って落ちる（実測）。-z のない diff の本文は、ローカルでは core.quotePath=false を付けて
読む（localgit）。"""

import re

__all__ = ["unquote_git_path", "head_paths", "side_path", "split_diff", "split_hunks", "added_lines", "call_refs"]


def unquote_git_path(s):
    r"""git の core.quotePath 形式（"…" の中に \ooo の 8 進エスケープ）を UTF-8 に戻す。"""
    if not (len(s) >= 2 and s[0] == '"' and s[-1] == '"'):
        return s
    esc = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}

    def repl(m):
        e = m.group(1)
        return chr(int(e, 8)) if e[0] in "01234567" else esc.get(e, e)

    decoded = re.sub(r"\\([0-7]{3}|.)", repl, s[1:-1])
    try:
        return decoded.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return decoded


# "diff --git a/x b/y" の行。path が ' b/' を含むと切れ目が決まらないので、path の正は '+++ b/…' 行
# （削除なら '--- a/…'）。ここは塊の切れ目と仮の path にだけ使う
_GIT_DIFF_HEAD = re.compile(r'diff --git ("?)a/(.*?)\1 ("?)b/(.*?)\3$')


def head_paths(line):
    """"diff --git a/x b/y" の行から (旧, 新) の path を返す。読めなければ None。"""
    m = _GIT_DIFF_HEAD.match(line)
    if not m:
        return None
    return (unquote_git_path(m.group(1) + m.group(2) + m.group(1)),
            unquote_git_path(m.group(3) + m.group(4) + m.group(3)))


def side_path(line):
    """'--- a/x' / '+++ b/x' の行の path（a/・b/ を外し、引用形を戻す）。/dev/null なら None。"""
    path = unquote_git_path(line[4:].strip())
    if path == "/dev/null":
        return None
    return path[2:] if path.startswith(("a/", "b/")) else path


def split_diff(text):
    """unified diff を path → hunk の行に分ける。ファイル見出し（---/+++/index…）は落とし、
    @@ 行と '+'/'-'/' ' の行だけ残す。見出しの判定は最初の @@ より前に限る——hunk の中の
    '--- ' は削除された行（元の行が '-- ' で始まる）でありうる。
    path は '+++ b/…' 行（削除なら '--- a/…'）を正とする。'diff --git a/x b/y' は path に
    ' b/' を含むと切れ目が決められない。改名は renames[新] = 旧 に入れて返す。"""
    files, renames, cur, in_hunk = {}, {}, None, False
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # 末尾の改行で出る空要素。hunk の空行ではない
    for line in lines:
        if line.startswith("diff --git "):
            cur, in_hunk = _begin_file(line, files), False
            continue
        in_hunk = in_hunk or line.startswith("@@")
        if not in_hunk:
            cur = _head_line(line, cur, files, renames)  # @@ より前の見出し
        elif cur is not None and (line == "" or line.startswith(("+", "-", " ", "@@"))):
            files[cur].append(line)  # 「\ No newline at end of file」は落とす
    renames.pop("__from__", None)
    return files, renames


def _begin_file(line, files):
    """`diff --git` の行から今の path を決め、files に入れ物を作る。読めなければ None。"""
    paths = head_paths(line)
    if not paths:
        return None
    files.setdefault(paths[1], [])
    return paths[1]


def _head_line(line, cur, files, renames):
    """@@ より前の見出しの 1 行を読み、path（+++/---）と改名（rename from/to）を拾って、次の今の path を返す。"""
    side = side_path(line) if line.startswith(("+++ ", "--- ")) else None
    if line.startswith("+++ ") and side:
        if cur != side:
            files[side] = files.pop(cur, []) if cur is not None else []
            cur = side
    elif line.startswith("--- ") and side and cur is None:
        cur = side
        files.setdefault(cur, [])
    elif line.startswith("rename from "):
        renames["__from__"] = unquote_git_path(line[len("rename from "):].strip())
    elif line.startswith("rename to "):
        renames[unquote_git_path(line[len("rename to "):].strip())] = renames.pop("__from__", "")
    return cur


# hunk の見出し「@@ -旧の開始,行数 +新の開始,行数 @@」。group 1・2 は新側の開始行と行数（行数を省いたら 1 行）
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def split_hunks(lines):
    """split_diff が返す 1 file の行（@@ と +/-/空白の行）を hunk ごとに [(新側の開始行, 新側の行数, 行の列)] に。"""
    out = []
    for ln in lines:
        m = _HUNK_RE.match(ln)
        if m:
            out.append((int(m.group(1)), int(m.group(2) or 1), []))
        elif out:
            out[-1][2].append(ln or " ")
    return out


def added_lines(hunk_lines):
    return [ln[1:] for ln in hunk_lines if ln.startswith("+")]


def call_refs(paths, hunks, hits_cap=6):
    """追加行が他の変更ファイルの名前を含む関係と、その行（先頭 hits_cap 行）。名前は _call_name。
    文字列一致なので当たりでしかない——コメントでの言及も混ざる。
    呼び出しかどうかは AI が行を見て決める（uses:・run:・-f・import なら呼び出し）。"""
    names = {p: _call_name(p) for p in paths}
    rel = {}
    for a in (p for p in hunks if p in paths):
        added = added_lines(hunks[a])
        hits = {b: [ln for ln in added if name in ln] for b, name in names.items() if b != a and len(name) >= 4}
        found = sorted((b, lines[:hits_cap]) for b, lines in hits.items() if lines)
        if found:
            rel[a] = found
    return rel


def _call_name(path):
    """ほかのファイルがこの path を呼ぶときに書く名前。basename で、composite action（action.yml）は dir 名。"""
    base = path.rsplit("/", 1)[-1]
    return path.rsplit("/", 2)[-2] if base in ("action.yml", "action.yaml") and "/" in path else base
