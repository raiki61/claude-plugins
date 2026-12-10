"""PR の下ごしらえ（my-turn-prep.py）の、git の呼び口と差分のファイル。

- git と外のコマンドを 1 回走らせる口（run・git・git_bytes・must_git）と、止めるときの例外 Stop。
- 差分の範囲の中身: 変えたファイルと、段が読む差分のファイル（write_diff）。lock file は本文から外す。
steps-prep.py（/check-world）は、my-turn-prep.py を読み込んでこの形で差分を書く。
"""

import extcmd  # 外のコマンドを上限の秒つきで走らせる下回り（attention で共用）
import localgit  # ローカルの git の部品（DIFF_SANE・CONFIG_SANE）を /what-am-i-doing と共用

# 差分の本文から外す lock file（basename で照合）。--stat と changed には残す
LOCK_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock",
              "go.sum", "bun.lockb", "packages.lock.json", "Package.resolved"}

# 使う人の git の設定（diff.external・textconv・color.ui=always・接頭辞）で差分の本文と patch-id を変えない
DIFF_PLAIN = localgit.DIFF_SANE
# 日本語などの path を \350… の形に書き換えない（段が読む差分のファイルの path を、変えたファイルの一覧と同じ綴りにする）
QUOTE_OFF = ("-c", "core.quotepath=off")


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def run(args, cwd=None, timeout=120, stdin=None, text=True, env=None):
    """外部コマンドを 1 回走らせる。(終了の値, 標準出力)。起動できない・時間切れは (-1, "")。text=False はバイトのまま。"""
    done = extcmd.run(args, cwd=cwd, timeout=timeout, env=env, input=stdin, text=text)
    return (-1 if done.code is None else done.code), done.out


def git_bytes(*args, stdin=None):
    """git をバイトのまま走らせる。テキストの読みは \r\n を \n に変えるので、改行だけの直しを見落とす。"""
    return run(["git", *localgit.CONFIG_SANE, *args], stdin=stdin, text=False)


def git(*args, stdin=None):
    """git を走らせる。読み手の設定のうち出力の形を変える物（改名の探し方など）は localgit.CONFIG_SANE で既定に戻す
    （/what-am-i-doing・/catchup と同じ探し方で差分を読む）。"""
    return run(["git", *localgit.CONFIG_SANE, *args], stdin=stdin)


def must_git(*args, stdin=None):
    rc, out = git(*args, stdin=stdin)
    if rc != 0:
        sub = list(args)
        while sub[:1] == ["-c"]:  # 頭の -c <設定> は飛ばし、どのコマンドが失敗したかを言う
            sub = sub[2:]
        raise Stop("git-failed", "git %s が失敗しました。作業場が git のリポジトリか確かめてください" % " ".join(sub[:2]))
    return out


def is_lock(path):
    base = path.rsplit("/", 1)[-1]
    return base.endswith(".lock") or base in LOCK_NAMES


def changed_files(a, b):
    # --no-renames: 名前を変えたファイルの古い path も載せる（lock file を移したとき、古い側の全部の削除が本文に残らない）
    out = must_git(*QUOTE_OFF, "diff", *DIFF_PLAIN, "--no-renames", "--name-only", "-z", a, b)
    return sorted(p for p in out.split("\0") if p)


def body_args(a, b, excluded):
    return [*QUOTE_OFF, "diff", *DIFF_PLAIN, "-U10", a, b, "--", ".", *[":(exclude,literal)" + p for p in excluded]]


def write_diff(path, a, b, a7, b7):
    """差分ファイルを書く: 見出し・commit 一覧・stat・本文（lock file を除く）。(変えたファイル, 外したもの, stat) を返す。"""
    files = changed_files(a, b)
    excluded = [p for p in files if is_lock(p)]
    # log.showSignature を切る（gpg の検証の行が commit の一覧に混ざる）
    log = must_git("-c", "log.showSignature=false", "log", "--reverse", "--format=%H %s", "%s..%s" % (a, b))
    stat = must_git(*QUOTE_OFF, "diff", *DIFF_PLAIN, "--stat=1000", a, b)
    # 本文はバイトで取る（テキストの読みは \r\n と単独の \r を \n に変え、改行の字だけの直しが本文から消える）
    rc, raw = git_bytes(*body_args(a, b, excluded))
    if rc != 0:
        raise Stop("git-failed", "git diff %s %s が失敗しました" % (a7, b7))
    body = raw.decode("utf-8", "replace")

    def nl(s):
        return s if s == "" or s.endswith("\n") else s + "\n"

    text = ("# commits %s..%s\n%s# stat\n%s# diff -U10 (lock files left out: %s)\n%s"
            % (a7, b7, nl(log), nl(stat), ", ".join(excluded) or "none", nl(body)))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return files, excluded, stat
