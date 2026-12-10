"""/check-world の下ごしらえ（steps-prep.py）とヘッドレスの形（steps-headless.py）が共用する下回り。

止めるときの例外 `Stop`・git の呼び口（`git`・`must_git`・`show`）・受け渡しのファイルの置き場（`steps_dir`）・書き方
（`write_json`）・args の検査値（`args_sum`）・ハイフンの名の入口をパスで読み込む口（`load_file`）。前は steps-prep.py に在り、
steps-headless.py が入口のファイルをパスで読み込んで使っていた（2026-12-08、タスク f641c7 で下ろした）。
`Stop`・`git`・`must_git` は /my-turn の git の呼び口（my_turn_git）の物そのもの（2026-12-08、タスク ded914 で寄せた）。
steps-prep.py が読み込む PR の差分の下ごしらえ（my-turn-prep.py）の止まりも、同じ例外で受けられる。
"""

import importlib.util
import json
import os

import atomic
import fnv
import my_turn_git  # 止める例外と git の呼び口。/my-turn と同じ物を使う

# dig-world.js・dig-lines.js の SUM_KEYS と同じ値（sum を掛けるキー。世界の解の DW と依頼の行の DW）
SUM_KEYS = ["lines", "purpose", "means", "deps", "deps_note", "lang", "own_names"]
LINES_SUM_KEYS = ["pr", "head", "base", "diff", "thread"]

# 止める例外と git の呼び口は my_turn_git の物を出し直す（steps_names・steps_shape・入口が steps_io の名で読む）。
# ここの中では my_turn_git.git の形で呼ぶ（試験が my_turn_git の物を差し替えても効くように）。
Stop = my_turn_git.Stop
git = my_turn_git.git
must_git = my_turn_git.must_git


def show(head, path):
    rc, out = my_turn_git.git("show", "%s:%s" % (head, path))
    return out if rc == 0 else None


def args_sum(args, keys=SUM_KEYS):
    """dig-world.js・dig-lines.js の sumOf と同じ値（キーで並べ、U+0080 から上を \\uXXXX にした JSON の FNV）"""
    picked = {k: args.get(k) for k in keys}
    return fnv.fnv32(json.dumps(picked, sort_keys=True, ensure_ascii=True, separators=(",", ":")))


def steps_dir(pr):
    common = my_turn_git.must_git("rev-parse", "--git-common-dir").strip()
    return os.path.join(os.path.realpath(common), "attention", "my-turn", "%s-steps" % pr)


def write_json(path, val):
    """書きかけのファイルを残さずに書く（lib/atomic.py）"""
    atomic.write_text(path, json.dumps(val, ensure_ascii=False, indent=1) + "\n")


def load_file(name, path):
    """path の Python のファイル（名前にハイフンが在って import できない入口）を、name のモジュールとして読み込む。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
