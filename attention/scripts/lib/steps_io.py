"""/check-world の下ごしらえ（steps-prep.py）とヘッドレスの形（steps-headless.py）が共用する下回り。

止めるときの例外 `Stop`・git の呼び口（`git`・`must_git`・`show`）・受け渡しのファイルの置き場（`steps_dir`）・書き方
（`write_json`）・args の検査値（`args_sum`）。前は steps-prep.py に在り、steps-headless.py が入口のファイルをパスで読み込んで
使っていた（2026-12-08、タスク f641c7 で下ろした）。
"""

import json
import os

import atomic
import extcmd
import fnv

# dig-world.js・dig-lines.js の SUM_KEYS と同じ値（sum を掛けるキー。世界の解の DW と依頼の行の DW）
SUM_KEYS = ["lines", "purpose", "means", "deps", "deps_note", "lang", "own_names"]
LINES_SUM_KEYS = ["pr", "head", "base", "diff", "thread"]


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def git(*args):
    done = extcmd.run(["git", *args], timeout=120)
    return (-1 if done.code is None else done.code), done.out


def must_git(*args):
    rc, out = git(*args)
    if rc != 0:
        raise Stop("git-failed", "git %s が失敗しました。PR の作業場で打ってください" % " ".join(args[:2]))
    return out


def show(head, path):
    rc, out = git("show", "%s:%s" % (head, path))
    return out if rc == 0 else None


def args_sum(args, keys=SUM_KEYS):
    """dig-world.js・dig-lines.js の sumOf と同じ値（キーで並べ、U+0080 から上を \\uXXXX にした JSON の FNV）"""
    picked = {k: args.get(k) for k in keys}
    return fnv.fnv32(json.dumps(picked, sort_keys=True, ensure_ascii=True, separators=(",", ":")))


def steps_dir(pr):
    common = must_git("rev-parse", "--git-common-dir").strip()
    return os.path.join(os.path.realpath(common), "attention", "my-turn", "%s-steps" % pr)


def write_json(path, val):
    """書きかけのファイルを残さずに書く（lib/atomic.py）"""
    atomic.write_text(path, json.dumps(val, ensure_ascii=False, indent=1) + "\n")
