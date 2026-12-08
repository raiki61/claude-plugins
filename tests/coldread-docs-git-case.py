"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_GIT_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, repo, fresh = work / "cfg", work / "repo", work / "fresh"
repo.mkdir()
fresh.mkdir()

def run(mode, payload):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("COLDREAD_", "GIT_"))}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD="cat >/dev/null; exit 1")
    r = subprocess.run([sys.executable, str(gate), *([mode] if mode else [])], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))

def git(*a, cwd=repo, check=True):
    return subprocess.run(["git", "-C", str(cwd), *a], check=check, capture_output=True)

def pending(sid):
    f = cfg / "coldread-gate/docs" / (sid + ".pending")
    return sorted(set(f.read_text(encoding="utf-8").split())) if f.exists() else []

def bash(sid, command, effect, cwd=repo):
    pay = {"session_id": sid, "tool_name": "Bash", "tool_use_id": "tu-" + sid, "cwd": str(cwd), "tool_input": {"command": command}}
    run("", dict(pay, hook_event_name="PreToolUse"))
    effect()
    run("docs-record", dict(pay, hook_event_name="PostToolUse"))

def write(name, text, at=repo):
    (at / name).write_text(text, encoding="utf-8")

real = lambda p: os.path.realpath(str(p))
for d in (repo, fresh):
    git("init", "-q", "-b", "main", cwd=d)
    git("config", "user.email", "t@example.com", cwd=d)
    git("config", "user.name", "t", cwd=d)
    git("config", "core.autocrlf", "false", cwd=d)
for n in ("up.md", "own.md", "clash.md"):
    write(n, n + " の初めの版\n")
git("add", ".")
git("commit", "-q", "-m", "init")
git("switch", "-q", "-c", "feat")
write("own.md", "部署が書いた版\n")
git("commit", "-q", "-am", "own")
git("switch", "-q", "main")
write("up.md", "メインブランチで書き換えた版\n")
write("clash.md", "メインブランチの側の版\n")
write("other.md", "メインブランチで足した文書\n")
git("add", ".")
git("commit", "-q", "-m", "upstream")
git("switch", "-q", "feat")

# 1) リベース: メインブランチから入った up.md・other.md は拾わない
bash("s1", "git rebase main", lambda: git("rebase", "-q", "main"))
assert pending("s1") == [], f"リベースで入った文書を拾った: {pending('s1')}"

# 2) 同じコマンドで書いて commit してからリベースする: 書いた文書だけを拾い、前の版は commit の前
git("switch", "-q", "-c", "feat2", "main~1")
def write_commit_rebase():
    write("mine.md", "部署が新しく書いた文書\n")
    git("add", "mine.md")
    git("commit", "-q", "-m", "mine")
    git("rebase", "-q", "main")
bash("s2", "python3 tools/w.py && git commit -m mine && git rebase main", write_commit_rebase)
assert pending("s2") == [real(repo / "mine.md")], f"書いて commit した文書だけを拾えていない: {pending('s2')}"

# 3) ブランチの切り替え・merge(fast-forward): 入った文書は拾わない
git("switch", "-q", "-c", "old", "main~1")
bash("s3", "git checkout main", lambda: git("checkout", "-q", "main"))
bash("s4", "git switch old && git merge --ff-only main", lambda: (git("switch", "-q", "old"), git("merge", "-q", "--ff-only", "main")))
assert pending("s3") == [] and pending("s4") == [], (pending("s3"), pending("s4"))

# 4) 衝突して止まった merge: 衝突した文書(UU)と、メインブランチから入って index に載った文書は拾わない。直して git add した後は拾う
git("switch", "-q", "-c", "clash", "main~1")
write("clash.md", "部署の側の版\n")
git("commit", "-q", "-am", "clash")
bash("s5", "git merge main", lambda: git("merge", "-q", "main", check=False))
assert git("status", "--porcelain").stdout.decode().count("UU clash.md") == 1, "試験の前提: clash.md が衝突していない"
assert pending("s5") == [], f"merge で入った文書を拾った: {pending('s5')}"
def resolve():
    write("clash.md", "部署が衝突を直した版\n")
    git("add", "clash.md")
bash("s6", "python3 tools/fix.py && git add clash.md", resolve)
assert pending("s6") == [real(repo / "clash.md")], f"衝突を直して git add した文書を拾えていない: {pending('s6')}"
git("merge", "--abort")

# 5) stash を戻す: git が戻した文書は拾わない(書いたときに記録してある)
git("switch", "-q", "main")
write("up.md", "部署が書きかけた版\n")
git("stash", "-q")
bash("s7", "git stash pop", lambda: git("stash", "pop", "-q"))
assert pending("s7") == [], f"stash から戻した文書を拾った: {pending('s7')}"
git("checkout", "-q", "--", "up.md")

# 6) 最初の commit(走る前に HEAD が無い)で書いて commit した文書は拾う
def first_commit():
    write("first.md", "最初の文書\n", at=fresh)
    git("add", "first.md", cwd=fresh)
    git("commit", "-q", "-m", "first", cwd=fresh)
bash("s8", "python3 tools/w.py && git commit -m first", first_commit, cwd=fresh)
assert pending("s8") == [real(fresh / "first.md")], f"最初の commit で書いた文書を拾えていない: {pending('s8')}"

# 7) commit の amend は、amend で変えた文書だけ
write("amend.md", "直す前\n", at=fresh)
git("add", "amend.md", cwd=fresh)
git("commit", "-q", "-m", "a", cwd=fresh)
def amend():
    write("amend.md", "amend で直した\n", at=fresh)
    git("commit", "-q", "-a", "--amend", "--no-edit", cwd=fresh)
bash("s9", "python3 tools/w.py && git commit -a --amend --no-edit", amend, cwd=fresh)
assert pending("s9") == [real(fresh / "amend.md")], f"amend で変えた文書だけを拾えていない: {pending('s9')}"
print("DOCS_GIT_OK")
