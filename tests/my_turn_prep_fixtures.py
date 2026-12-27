"""my-turn-prep の試験（tests/my-turn-prep-case.py）の部品: 一時の git リポジトリと偽の gh を持つ組（Env）と、
commit を作る関数、POSIX でない機械で見送る skip。"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
from collections.abc import Callable
from typing import TypedDict

ROOT = pathlib.Path(__file__).resolve().parent.parent
PREP = str(ROOT / "attention" / "scripts" / "my-turn-prep.py")
GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
       "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
POSIX = os.name != "nt"  # 偽の gh は shebang の台本なので、Windows では走らせない


# my-turn-prep.py の出す JSON。止まったときは stop と message、済んだときは synced と head（進めたときは branch・from・commits も）
Prepared = TypedDict("Prepared", {"ok": bool, "stop": str, "message": str, "synced": bool, "head": str, "branch": str, "from": str,
                                  "commits": int}, total=False)


def git(repo: str, *args: str) -> str:
    r = subprocess.run([*GIT, "-C", repo, *args], check=True, capture_output=True,
                       encoding="utf-8", errors="replace")
    return r.stdout.strip()


def write(repo: str, rel: str, text: str) -> None:
    path = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def commit(repo: str, msg: str, **files: str) -> str:
    for rel, text in files.items():
        write(repo, rel.replace("__", "/").replace("_DOT_", "."), text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def check(cond: bool, msg: str) -> None:
    if not cond:
        print("FAIL: " + msg)
        sys.exit(1)


def fake(path: str, body: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("#!%s\n%s" % (sys.executable, body))
    os.chmod(path, 0o755)


FAKE_GH = """import os, sys
sys.stdout.write(open(os.environ["FAKE_GH_JSON"], encoding="utf-8").read())
sys.exit(int(os.environ.get("FAKE_GH_RC", "0")))
"""


class Env:
    """repo（作業場）・origin（bare）・偽の gh を持つ一時の組。main に base の commit が 1 つ入っている。"""

    def __init__(self, tmp: str) -> None:
        self.tmp = tmp
        self.origin = os.path.join(tmp, "origin.git")
        self.repo = os.path.join(tmp, "r")
        self.bin = os.path.join(tmp, "bin")
        os.makedirs(self.bin)
        subprocess.run([*GIT, "init", "-q", "--bare", self.origin], check=True)
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", self.origin)
        self.gh_json = os.path.join(tmp, "gh.json")
        fake(os.path.join(self.bin, "gh"), FAKE_GH)

    def base_commit(self, **files: str) -> str:
        c = commit(self.repo, "base", **files)
        git(self.repo, "push", "-q", "origin", "main")
        return c

    def set_gh(self, raw: str) -> None:
        """偽の gh が返す JSON の字を書く。"""
        with open(self.gh_json, "w", encoding="utf-8") as f:
            f.write(raw)

    def env(self) -> dict[str, str]:
        e = dict(os.environ)
        e["PATH"] = self.bin + os.pathsep + e["PATH"]
        e["FAKE_GH_JSON"] = self.gh_json
        return e

    def prep(self, *args: str) -> tuple[int, Prepared]:
        r = subprocess.run([sys.executable, PREP, *args], cwd=self.repo, env=self.env(),
                           capture_output=True, encoding="utf-8", errors="replace")
        try:
            said: Prepared = json.loads(r.stdout)
            return r.returncode, said
        except ValueError:
            print("FAIL: 出力が JSON でない: rc=%s out=%r err=%r" % (r.returncode, r.stdout, r.stderr))
            sys.exit(1)


def with_env(fn: Callable[[Env], None]) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        fn(Env(tmp))


def skip(name: str) -> None:
    # 見送りの行（「  ok   <検査> # SKIP <能力>:」）で出し、tests/run.sh の見送りの一覧と FAIL_ON_SKIP に載せる。
    # 「見送り」の文だけで出していたときは、14 本のうち 13 本が Windows で黙って緑になっていた（2026-11-28 の点検のタスク 900eef）
    print("  ok   my-turn-prep-case %s # SKIP posix-mode: 偽の gh を #! の台本で PATH に置く形は POSIX の物" % name)
