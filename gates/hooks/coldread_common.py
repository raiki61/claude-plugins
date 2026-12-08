"""coldread-gate.py の部品: 記録と状態の置き場(CLAUDE_CONFIG_DIR の下の coldread-gate/)・帳面のロック・読み書きの失敗の知らせ・
上限と時間切れの値・git の呼び方。ほかの部品はみなこれを読む。

入口(coldread-gate.py)が __main__ で走るときの口の名前(MODE)も、入口がここに置く(読み役の記録が口ごとに数える。run_reader)。"""
import errno
import json
import os
import re
import subprocess
import sys
import threading
from vendor import claude_auth
try:
    import fcntl
except ImportError:   # Windows(msvcrt で閉じる。_locked)
    fcntl = None
import contextlib


def _lost(what, exc):
    """状態の読み書きが崩れたことを標準エラーに出す。止めないで続ける所でも、「読めなかった・書けなかった」を
    「何も無かった」と同じに見せない(docs/standards/machine-readable-values.md の決まり 4)。フックの標準エラーは
    Claude Code の記録(と --debug)に残る。"""
    if globals().get("READER_LOG") and READER_LOG in what:
        READER_NOTICES.add("読み手の使用量記録の保存・ロック・ローテーションに失敗した。検査結果は返すが、使用量に欠測・重複・記録の消失がありうる。持ち主にこの失敗を1行で伝えること。")
    try:
        sys.stderr.write("coldread-gate: %s: %s\n" % (what, exc))
    except (OSError, ValueError):  # noqa: S110
        pass   # 標準エラーも書けなければ、出す先が残っていない


@contextlib.contextmanager
def _locked(path):
    """path の隣の .lock を排他で取る間だけ中を走らせる(並ぶフックが同じ帳面を読み書きして、片方の行を消さない)。
    ロックの置き場を作れない・ロックを取れないときは、ロック無しで走る(前と同じ)が、_lost で知らせる。
    Windows の LK_LOCK は約 10 秒待つと EDEADLK で諦めるので、POSIX の flock と同じく取れるまで取り直す(並ぶ書き手が多いと
    10 秒を超えて待つ。諦めてロック無しで書くと片方の行を消す。2026-10-19 の windows-latest で 40 本の書き手のうち 1 本が落ちた)。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        f = open(path + ".lock", "a+b")
    except OSError as exc:
        _lost("ロックを取れない(%s)" % path, exc)
        yield
        return
    with f:
        try:
            if fcntl:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            else:
                import msvcrt
                f.seek(0)
                while True:
                    try:
                        msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno != errno.EDEADLK:
                            raise
        except OSError as exc:
            _lost("ロックを取れない(%s)" % path, exc)
            yield
            return
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            else:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


CONFIG_DIR = claude_auth.config_dir(os.environ)   # 決め方の正本は共通の claude_auth（リポジトリの libs/claude-auth/ から vendor/ へ写す）
STATE_DIR = os.path.join(CONFIG_DIR, "coldread-gate")
SKIP_LOG = os.path.join(STATE_DIR, "skip.log")
DENY_LOG = os.path.join(STATE_DIR, "denies.log")
MISS_LOG = os.path.join(STATE_DIR, "misses.log")
STUCK_LOG = os.path.join(STATE_DIR, "stuck.log")
# 上限。これを超える文字列は正規表現の後方追跡(HEREDOC_RE)が重くなりうるので解析せず deny
MAX_LEN = int(os.environ.get("COLDREAD_MAX_LEN", "100000"))
READER_TIMEOUT = 210
GH_TIMEOUT = 12   # 画面取得の gh 呼び出し 1 回分
GH_BUDGET = 40    # 画面取得の合計。読み役の 210 とローカルの文書の控え(git 2 回・各 5 秒まで)と合わせてフックの timeout(275s)に収める——
                  # 超えるとフック自体が時間切れになり、投稿が無検査で通る(fail-open)
GH_PAGES = 5      # 会話の取得で辿る最大ページ数(1 ページ 100 件)
DENY_STREAK_WINDOW = 30 * 60
READER_LOG = os.path.join(STATE_DIR, "reader-usage.jsonl")
READER_NOTICES = set()


def _read_dict(path, what=None):
    """path の JSON の物(dict)。無ければ None。壊れている・読めない・物でないときも None で、what を渡せば _lost で知らせる
    (控えの読みの全部がこれを使う。無いのは知らせず、読めないのを知らせるかは呼ぶ側が what で決める)。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        if not isinstance(got, dict):
            raise ValueError("JSON の物でない(%s)" % type(got).__name__)
        return got
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        if what:
            _lost(what, exc)
        return None


def _replace_text(path, text):
    """path を text に替える。一時のファイルに書き切ってから名前を替えるので、読む口は書きかけを見ない。一時のファイルは
    口(プロセス)とスレッドごとに分ける(並んだ口どうしと、1 つの口で並べた読み手どうしで、同じ一時のファイルを取り合わない)。
    名前は <path>.<pid>.<スレッド>.tmp で、置き場を見て回る口は .tmp で終わる名前を控えに数えない。"""
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


GIT_TIMEOUT = 5             # git 1 回の上限(秒)。PostToolUse のフックの timeout(10s)に収める。超えたら静的な読みだけにする


def _git(args, cwd, stdin=None):
    """git を読み取りで走らせ、標準出力(bytes)を返す。失敗・時間切れは None。index の lock を取らない(並行の会話と競らない)。
    stdin(bytes)を渡せば標準入力に流す(cat-file --batch・check-attr --stdin)。"""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], input=stdin, capture_output=True, timeout=GIT_TIMEOUT,
                           env=dict(os.environ, GIT_OPTIONAL_LOCKS="0", LC_ALL="C"))   # 訳されない形で読む(coldread_doc_record の OWN_COMMIT_MSGS)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _git_text(args, cwd):
    """_git の標準出力を字で返す(UTF-8 で読み、読めない字は置き換える)。失敗・時間切れは None。
    パス・ブランチの名前など、字として扱う出力はこれで読む(commit の SHA のように bytes のまま比べる物は _git)。"""
    out = _git(args, cwd)
    return None if out is None else out.decode("utf-8", "replace")
