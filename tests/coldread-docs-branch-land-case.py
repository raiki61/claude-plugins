"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_BRANCH_LAND_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls, repo, lead, stage = work / "cfg", work / "calls", work / "repo", work / "lead", work / "stage"
calls.mkdir()
repo.mkdir()
# 読み手の差し替え: 依頼文を calls/ に残し、印STUCK が在れば詰まりを返す
READER = ('f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; if grep -q 印STUCK "$f"; then "$CR_PY" "$CR_REPLY_PY" "stuck=印STUCK の語が分からない"; '
          'else "$CR_PY" "$CR_REPLY_PY"; fi') % calls.as_posix()

def git(*a, cwd=repo):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True).stdout.decode("utf-8").strip()

def check(**land):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("COLDREAD_", "CLAUDE_JOB_DIR", "WORKS_LAND_"))}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD=READER, **land)
    r = subprocess.run([sys.executable, str(gate), "branch-check"], cwd=str(stage), capture_output=True, env=e, timeout=120)
    return r.returncode, r.stdout.decode("utf-8")

def doc(mark, extra=""):
    return "# 題\n\nこの文書は印T の設計を書く。\n\n## セクション\n\n" + "".join("印%s の %d 行目。\n" % (mark, i) for i in range(40)) + extra

git("init", "-q", "-b", "main")
git("config", "user.email", "t@example.com")
git("config", "user.name", "t")
git("config", "core.autocrlf", "false")
git("config", "extensions.worktreeConfig", "true")
(repo / "old.md").write_text(doc("O"), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "base")
git("update-ref", "refs/remotes/origin/main", "HEAD")
git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
# 乗る部署のブランチ ride: メインブランチに前から在る old.md に詰まりを足す
git("switch", "-q", "-c", "ride")
(repo / "old.md").write_text(doc("O", "印STUCK を足した。\n"), encoding="utf-8")
git("commit", "-q", "-am", "ride")
ride = git("rev-parse", "HEAD")
git("switch", "-q", "main")
# 束ね役の部署のブランチ lead は別の作業場(部署の名前 L)に乗り、詰まりの無い文書を足す
git("worktree", "add", "-q", "-b", "lead", str(lead), "main")
git("config", "--worktree", "company.name", "L", cwd=lead)
(lead / "lead.md").write_text(doc("L"), encoding="utf-8")
git("add", "lead.md", cwd=lead)
git("commit", "-q", "-m", "lead", cwd=lead)
# 一時の場所に束を重ねる: lead の頭の上に ride の commit を写す(写しは元と別の commit なので、ride は HEAD から辿れない)
git("worktree", "add", "-q", "--detach", str(stage), "lead")
git("cherry-pick", ride, cwd=stage)
tip = git("rev-parse", "HEAD", cwd=stage)

# 1) 頭の 1 commit 先でも、その commit が版上げの変えるファイルの外(old.md)を変えたなら作業ツリーから読み、乗った部署の詰まりで止める
rc, out = check()
assert rc == 1 and "old.md — 詰まり: 印STUCK" in out, (rc, out)
# 2) 版上げの commit を足して頭の 2 commit 先になっても作業ツリーから読む
(stage / ".claude-plugin").mkdir()
(stage / ".claude-plugin/marketplace.json").write_text('{"metadata": {"version": "1"}}\n', encoding="utf-8")
git("add", ".claude-plugin/marketplace.json", cwd=stage)
git("commit", "-q", "-m", "bump", cwd=stage)
rc, out = check()
assert rc == 1 and "old.md — 詰まり: 印STUCK" in out, (rc, out)
# 3) --land の環境変数が在れば推し量りより先に使う: 版上げの前の先頭の字を読み、帰属は渡したブランチ(lead)の作業場の部署
usage = cfg / "coldread-gate" / "reader-usage.jsonl"
rc, out = check(WORKS_LAND_TIP=tip, WORKS_LAND_KEY="lead batch", WORKS_LAND_BRANCH="lead")
assert rc == 1 and "old.md — 詰まり: 印STUCK" in out, (rc, out)
last = json.loads(usage.read_text(encoding="utf-8").strip().splitlines()[-1])
assert last.get("department") == "L", last
# 4) 読む commit が HEAD の祖先でなければ(写す前の ride の commit)、作業ツリーに黙って戻さず 2 で止める
rc, out = check(WORKS_LAND_TIP=ride, WORKS_LAND_KEY="lead batch", WORKS_LAND_BRANCH="lead")
assert rc == 2 and "WORKS_LAND_TIP" in out, (rc, out)
print("DOCS_BRANCH_LAND_OK")
