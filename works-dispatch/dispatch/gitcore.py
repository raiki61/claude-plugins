"""git の口の土台。外のコマンドの既定の起動・エラー・git を打つ最小の部品を持つ。

gitx.py（口そのもの）・gitattrs.py・gitland.py が使う。git の操作そのもの〔ブランチや commit を読む・書く〕はここに置かない。
"""

from kit import cmdrun

default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


class GitError(Exception):
    pass


class AttrError(GitError):
    """git の設定に入れた属性の値（JSON）が読めない。書き足す道は、読めないまま空として上書きせずに止める。"""


def run_git(cwd, args, runner):
    p = runner(["git", "-C", cwd, *args])
    return p.stdout.strip() if p.returncode == 0 else None


def must(argv, runner):
    p = runner(argv)
    if p.returncode != 0:
        raise GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def is_ancestor(cwd, a, b, runner=default_runner):
    """a が b の祖先（同じ commit も含む）か。読めなければ偽。"""
    return runner(["git", "-C", cwd, "merge-base", "--is-ancestor", a, b]).returncode == 0


def rev(cwd, ref, runner=default_runner):
    """ref の commit。無ければ None。"""
    return run_git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner) or None
