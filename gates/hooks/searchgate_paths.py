"""searchgate の起点の場所の決まり: 何を広い場所(WIDE)と見るか・パスを比べる形に直す・起点の語を絶対パスに解き、広ければ Hit を投げる。

入口は search-gate.py(このファイルはその部品。分けた形は search-gate.py の docstring の終わり)。
"""
import os
import posixpath
import re


def home():
    """ホーム。Bash のシェルが ~ と $HOME で開く値(HOME)を先に、無ければ Python が引く値。"""
    return os.environ.get("HOME") or os.path.expanduser("~")


def norm(path):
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


def key(path):
    """norm の後の形 → 比べる形: ドライブの書き方を /c/… に揃え、大文字と小文字を畳む。"""
    m = DRIVE_RE.match(path)
    if m:
        path = "/" + (m.group(1) or m.group(2)).lower() + (m.group(3) or "")
    return path.casefold()


def wide_set():
    h = norm(home())
    drives = ["/" + chr(c) for c in range(ord("a"), ord("z") + 1)]
    base = {"/", h, *ROOT_DIRS, *drives, *(d + sub for d in drives for sub in DRIVE_DIRS)}
    base |= {"/System/Volumes/Data" + p for p in (h, "/Users") if p.startswith("/")}
    return {key(p) for p in base}


WIDE = wide_set()

# 止めたときに見せる一覧(WIDE は比べる形なので、読める形を別に持つ)
WIDE_TEXT = "・".join(("/",) + ROOT_DIRS) + "・ドライブのルート(C:/・/c/ など)とその下の " + "・".join(
    d.lstrip("/") for d in DRIVE_DIRS) + "・ホームそのもの(%s)" % norm(home())


def is_abs(path):
    """/ で始まるか、ドライブで始まる(C:/…)。"""
    return path.startswith("/") or re.match(r"[A-Za-z]:(?:/|\Z)", path) is not None


def user_home(name):
    """~名前 のホーム(シェルと同じく利用者の台帳で引く)。引けなければ、名前がホームのフォルダの名前と同じときだけホーム。"""
    try:
        import pwd
        return pwd.getpwnam(name).pw_dir
    except (ImportError, KeyError):
        h = norm(home())
        return h if posixpath.basename(h) == name else None


def expand_home(value):
    """~・~/…・~名前・$HOME・${HOME} をホームに置き換える(Bash のシェルと同じ利用者・同じ HOME で起動されるので)。"""
    h = home().rstrip("/") or "/"
    if value == "~" or value.startswith("~/"):
        value = h + value[1:]
    else:
        m = re.match(r"~([A-Za-z0-9._][A-Za-z0-9._-]*)(?=/|\Z)", value)
        d = m and user_home(m.group(1))
        if d:
            value = (d.rstrip("/") or "/") + value[m.end():]
    return re.sub(r"\$(?:\{HOME\}|HOME(?![A-Za-z0-9_]))", lambda m: h, value)


class Hit(Exception):
    """止める起点が見つかった(args[0] はツールの名前、args[1] は起点の正規の形)。"""


def resolve(value, cwd):
    """起点の語 → 比べる形の絶対パス。決まらなければ None(止めない)。"""
    if value is None:
        return None
    v = expand_home(value).replace("\\", "/")
    if "$" in v or "`" in v:
        return None
    if any(ch in v for ch in "*?["):
        # シェルが開く型(~/*・/Users/*)は、型を含む区切りの前のフォルダの中を全部探すのと同じ
        v = glob_root(v, "*?[")
    if not is_abs(v):   # C:\x も C:/x と同じく絶対(cwd に繋がない)
        if not cwd:
            return None
        v = posixpath.join(cwd.replace("\\", "/"), v)
    return norm(v)


def check_path(tool, value, cwd):
    p = resolve(value, cwd)
    if p is not None and key(p) in WIDE:
        raise Hit(tool, p)


def glob_root(pattern, chars="*?[{"):
    """Glob の型から、字のまま決まる頭の部分(最初の chars〔型の字〕を含む区切りの前まで)。"""
    parts = pattern.replace("\\", "/").split("/")
    head = []
    for part in parts:
        if any(ch in part for ch in chars):
            break
        head.append(part)
    if len(head) == len(parts):
        head = head[:-1]   # 型に字の物しか無ければ、最後はファイルの名前
    root = "/".join(head)
    return root or ("/" if pattern.startswith("/") else ".")
