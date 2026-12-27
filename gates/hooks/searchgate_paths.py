"""searchgate の起点の場所の決まり: 何を広い場所(WIDE)と見るか・パスを比べる形に直す・起点の語を絶対パスに解き、広ければ Hit を投げる。

入口は search-gate.py(このファイルはその部品。分けた形は search-gate.py の docstring の終わり)。
"""
from __future__ import annotations

import fnmatch
import os
import posixpath
import re


def home() -> str:
    """ホーム。Bash のシェルが ~ と $HOME で開く値(HOME)を先に、無ければ Python が引く値。"""
    return os.environ.get("HOME") or os.path.expanduser("~")


def norm(path: str) -> str:
    """起点を比べる形に直す: \\ を / に、.. を畳み、末尾の / を落とす(/ そのものは /)。"""
    p = path.replace("\\", "/")
    drive = re.match(r"([A-Za-z]:)(/.*)\Z", p)
    if drive:   # C:/… は C: の後ろだけを畳む(まとめて畳むと C: を 1 つのフォルダと読み、C:/Users/.. が . になる)
        rest = "/" + posixpath.normpath(drive.group(2)).lstrip("/")
        return drive.group(1) + ("" if rest == "/" else rest)
    p = posixpath.normpath(p) if p else p
    if p.startswith("//"):
        p = "/" + p.lstrip("/")   # normpath は先頭の // を残す(POSIX の決まり)。bfs は / と同じに読む
    return p


# ドライブの書き方(C:・C:/…・/c/…・/cygdrive/c/…・WSL の /mnt/c/…)。norm の後の形(\\ は / に、C:/ は C: に畳まれている)
DRIVE_RE = re.compile(r"(?:([A-Za-z]):|/(?:cygdrive/|mnt/)?([A-Za-z]))(/.*)?\Z")

# / の直下の大きいフォルダ(macOS・Linux)。/System/Volumes/Data は macOS で /Users などの実体が載る場所(firmlink)で、
# / の全体と同じ重さになる
ROOT_DIRS = ("/Users", "/System", "/System/Volumes/Data", "/Volumes", "/private", "/opt",
             "/home", "/usr", "/var", "/mnt", "/media", "/root", "/srv")


# ドライブのルートの直下の大きいフォルダ(Windows)
DRIVE_DIRS = ("/Users", "/Windows", "/Program Files", "/Program Files (x86)", "/ProgramData")


def key(path: str) -> str:
    """norm の後の形 → 比べる形: ドライブの書き方を /c/… に揃え、大文字と小文字を畳む。"""
    m = DRIVE_RE.match(path)
    if m:
        path = "/" + (m.group(1) or m.group(2)).lower() + (m.group(3) or "")
    return path.casefold()


def wide_set() -> set[str]:
    h = norm(home())
    drives = ["/" + chr(c) for c in range(ord("a"), ord("z") + 1)]
    base = {"/", h, *ROOT_DIRS, *drives, *(d + sub for d in drives for sub in DRIVE_DIRS)}
    base |= {"/System/Volumes/Data" + p for p in (h, "/Users") if p.startswith("/")}
    return {key(p) for p in base}


WIDE = wide_set()

# 止めたときに見せる一覧(WIDE は比べる形なので、読める形を別に持つ)
WIDE_TEXT = "・".join(("/",) + ROOT_DIRS) + "・ドライブのルート(C:/・/c/ など)とその下の " + "・".join(
    d.lstrip("/") for d in DRIVE_DIRS) + "・ホームそのもの(%s)" % norm(home())


def is_abs(path: str) -> bool:
    """/ で始まるか、ドライブで始まる(C:/…)。"""
    return path.startswith("/") or re.match(r"[A-Za-z]:(?:/|\Z)", path) is not None


def user_home(name: str) -> str | None:
    """~名前 のホーム(シェルと同じく利用者の台帳で引く)。引けなければ、名前がホームのフォルダの名前と同じときだけホーム。"""
    try:
        import pwd
        return pwd.getpwnam(name).pw_dir
    except (ImportError, KeyError):
        h = norm(home())
        return h if posixpath.basename(h) == name else None


def expand_home(value: str) -> str:
    """~・~/…・~名前・$HOME・${HOME} をホームに置き換える(Bash のシェルと同じ利用者・同じ HOME で起動されるので)。"""
    h = home().rstrip("/") or "/"
    if value == "~" or value.startswith("~/"):
        value = h + value[1:]
    else:
        m = re.match(r"~([A-Za-z0-9._][A-Za-z0-9._-]*)(?=/|\Z)", value)
        d = user_home(m.group(1)) if m else None
        if m and d:
            value = (d.rstrip("/") or "/") + value[m.end():]
    return re.sub(r"\$(?:\{HOME\}|HOME(?![A-Za-z0-9_]))", lambda m: h, value)


class Hit(Exception):
    """止める起点が見つかった(tool はツールの名前、start は起点の正規の形。args も同じ 2 つ)。"""

    def __init__(self, tool: str, start: str) -> None:
        super().__init__(tool, start)
        self.tool, self.start = tool, start


SHELL_GLOB = "*?["   # シェルが開く型の字


def resolve(value: str | None, cwd: str | None) -> str | None:
    """起点の語 → 比べる形の絶対パス。決まらなければ None(止めない)。"""
    if value is None:
        return None
    v = expand_home(value).replace("\\", "/")
    if "$" in v or "`" in v:
        return None
    if any(ch in v for ch in SHELL_GLOB):
        v = shell_start(v)
    if not is_abs(v):   # C:\x も C:/x と同じく絶対(cwd に繋がない)
        if not cwd:
            return None
        v = posixpath.join(cwd.replace("\\", "/"), v)
    return norm(v)


def check_path(tool: str, value: str | None, cwd: str | None) -> None:
    for word in braces(value or ""):
        p = resolve(word, cwd) if value is not None else None
        if p is not None and is_wide(p):
            raise Hit(tool, p)


BRACES_MAX = 256   # 1 つの語の波括弧を開く数の上限。超えたら残りの波括弧を * と読む(止める側に倒す)
BRACE_RE = re.compile(r"(?<!\$)\{([^{}]*)\}")   # 一番内側の波括弧(${名前} は変数なので外す)


def braces(word: str) -> list[str]:
    """シェルの波括弧(~/{*,.*}・~/{,.}*)を、開いた後の語の並び(入れ子でなければ書いた順)にする。{a..z} の並びは * と読む。"""
    out: list[str] = []
    todo = [word]
    while todo:
        w = todo.pop()
        m = next((m for m in BRACE_RE.finditer(w) if "," in m.group(1) or ".." in m.group(1)), None)
        if m is None:
            out.append(w)
            continue
        parts = m.group(1).split(",") if "," in m.group(1) and len(out) + len(todo) < BRACES_MAX else ["*"]
        todo += [w[:m.start()] + part + w[m.end():] for part in parts]
    return out[::-1]   # 後ろの項目から開いたので、逆に並べる


BRACKET_RE = re.compile(r"\[[!^]?\]?(?:\[:\w+:\]|[^\]])*\]")   # 角括弧の型([a-z]・[!.]・[]x]・[[:alnum:]])


def takes_all(part: str) -> bool:
    """区切り 1 つ分の型が、名前を 1 字も決めずにフォルダの中を全部取るか(*・?*・[a-z]*・.*)。空の区切り(末尾の /)と . も、場所を狭めない。"""
    return BRACKET_RE.sub("", part).replace("*", "").replace("?", "") in ("", ".")


def shell_start(pattern: str) -> str:
    """シェルが開く型の起点。末尾の「中を全部取る区切り」を落とす: ~/* と /Users/*/* は ~ と /Users の中を全部探すのと同じ。
    名前を決める区切り(~/.claude*/settings.json・~/*/x)は、開いた先がその名前の物だけなので型のまま残す。** は、シェルの設定
    (globstar・zsh)によってその場所の下を全部たどるので、後ろに名前が在っても手前のフォルダを起点と見る。"""
    # 文字クラスの角括弧は ? と読む(is_wide の fnmatch は [[:alnum:]] を読めない)
    parts = BRACKET_RE.sub(lambda m: "?" if "[:" in m.group(0) else m.group(0), pattern).split("/")
    deep = next((i for i, part in enumerate(parts) if len(part) > 1 and set(part) == {"*"}), len(parts))
    parts = parts[:deep]
    while parts and takes_all(parts[-1]):
        parts.pop()
    return "/".join(parts) or ("/" if pattern.startswith("/") else ".")


def is_wide(path: str) -> bool:
    """比べる形の絶対パスが WIDE のどれかか。シェルが開く型が残っていれば、開いた先に WIDE のどれかが入りうるか(/hom*・/*/<利用者>)。"""
    k = key(path)
    if not any(ch in k for ch in SHELL_GLOB):
        return k in WIDE
    parts = k.split("/")
    return any(len(parts) == len(w) and all(map(fnmatch.fnmatchcase, w, parts)) for w in (p.split("/") for p in WIDE))


def glob_root(pattern: str) -> str:
    """Glob のツールの型から、字のまま決まる頭の部分(最初の型の字を含む区切りの前まで)。このツールはそこから下を全部たどって型に当てるので、
    型の後ろに名前が在っても起点は狭まらない(シェルが開く型の shell_start と違う)。"""
    parts = pattern.replace("\\", "/").split("/")
    head = []
    for part in parts:
        if any(ch in part for ch in "*?[{"):
            break
        head.append(part)
    if len(head) == len(parts):
        head = head[:-1]   # 型に字の物しか無ければ、最後はファイルの名前
    root = "/".join(head)
    return root or ("/" if pattern.startswith("/") else ".")
