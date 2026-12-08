"""my-turn-prep の試験（tests/my-turn-prep-case.py）の部品: 一時の git リポジトリと偽の gh・claude を持つ組（Env）と、
commit・差分の材料を作る関数、POSIX でない機械で見送る skip。"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile


ROOT = pathlib.Path(__file__).resolve().parent.parent
PREP = str(ROOT / "attention" / "scripts" / "my-turn-prep.py")
HEADLESS = str(ROOT / "attention" / "scripts" / "my-turn-headless.py")
GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
       "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
POSIX = os.name != "nt"  # 偽の gh・claude は shebang の台本なので、Windows では走らせない


def git(repo, *args, stdin=None):
    r = subprocess.run([*GIT, "-C", repo, *args], check=True, capture_output=True, input=stdin,
                       encoding="utf-8", errors="replace")
    return r.stdout.strip()


def write(repo, rel, text):
    path = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def commit(repo, msg, **files):
    for rel, text in files.items():
        write(repo, rel.replace("__", "/").replace("_DOT_", "."), text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def check(cond, msg):
    if not cond:
        print("FAIL: " + msg)
        sys.exit(1)


def fake(path, body):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("#!%s\n%s" % (sys.executable, body))
    os.chmod(path, 0o755)


FAKE_GH = """import os, sys
sys.stdout.write(open(os.environ["FAKE_GH_JSON"], encoding="utf-8").read())
sys.exit(int(os.environ.get("FAKE_GH_RC", "0")))
"""
FAKE_CLAUDE = """import json, os, sys
d = os.environ["FAKE_CLAUDE_DIR"]
json.dump({"argv": sys.argv[1:], "env": sorted(os.environ), "cwd": os.getcwd(),
           "bgWait": os.environ.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS")}, open(os.path.join(d, "seen.json"), "w"))
sys.stdout.write(open(os.path.join(d, "canned.json"), encoding="utf-8").read())
sys.exit(int(os.environ.get("FAKE_CLAUDE_RC", "0")))
"""


class Env:
    """repo（作業場）・origin（bare）・偽の gh を持つ一時の組。main に base の commit が 1 つ入っている。"""

    def __init__(self, tmp):
        self.tmp = tmp
        self.origin = os.path.join(tmp, "origin.git")
        self.repo = os.path.join(tmp, "r")
        self.bin = os.path.join(tmp, "bin")
        self.work = os.path.join(tmp, "work")
        os.makedirs(self.bin)
        os.makedirs(self.work)
        subprocess.run([*GIT, "init", "-q", "--bare", self.origin], check=True)
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", self.origin)
        self.gh_json = os.path.join(tmp, "gh.json")
        fake(os.path.join(self.bin, "gh"), FAKE_GH)
        self.pr = 7

    def base_commit(self, **files):
        c = commit(self.repo, "base", **files)
        git(self.repo, "push", "-q", "origin", "main")
        return c

    def set_gh(self, head, base="main", raw=None):
        with open(self.gh_json, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(
                {"headRefOid": head, "baseRefName": base, "url": "https://github.com/o/r/pull/%d" % self.pr}))

    def env(self, **extra):
        e = dict(os.environ)
        e.pop("CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL", None)
        e["PATH"] = self.bin + os.pathsep + e["PATH"]
        e["FAKE_GH_JSON"] = self.gh_json
        e.update(extra)
        return e

    def prep(self, *args, env=None, script=None, cwd=None, stdin=None):
        r = subprocess.run([sys.executable, script or PREP, *args], cwd=cwd or self.repo, env=env or self.env(),
                           capture_output=True, encoding="utf-8", errors="replace", input=stdin)
        try:
            return r.returncode, json.loads(r.stdout)
        except ValueError:
            print("FAIL: 出力が JSON でない: rc=%s out=%r err=%r" % (r.returncode, r.stdout, r.stderr))
            sys.exit(1)


def with_env(fn):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        fn(Env(tmp))


def feature(e, **files):
    """main の base から feat を切り、files を 1 commit。set_gh まで済ませて head を返す。"""
    git(e.repo, "switch", "-q", "-c", "feat")
    head = commit(e.repo, "feat change", **files)
    e.set_gh(head)
    return head


def skip(name):
    # 見送りの行（「  ok   <検査> # SKIP <能力>:」）で出し、tests/run.sh の見送りの一覧と FAIL_ON_SKIP に載せる。
    # 「見送り」の文だけで出していたときは、14 本のうち 13 本が Windows で黙って緑になっていた（2026-11-28 の点検のタスク 900eef）
    print("  ok   my-turn-prep-case %s # SKIP posix-mode: 偽の gh・claude を #! の台本で PATH に置く形は POSIX の物" % name)
    return None
