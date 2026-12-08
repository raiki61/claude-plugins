"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_BASH_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg = work / "cfg"
repo, plain = work / "repo", work / "plain"
repo.mkdir()
plain.mkdir()

def run(mode, payload, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD="cat >/dev/null; exit 1", **env)
    r = subprocess.run([sys.executable, str(gate), *([mode] if mode else [])], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

def git(*a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)

def pending(sid):
    f = cfg / "coldread-gate/docs" / (sid + ".pending")
    return sorted(set(f.read_text(encoding="utf-8").split())) if f.exists() else []

real = lambda p: os.path.realpath(str(p))
git("init", "-q")
git("config", "user.email", "t@example.com")
git("config", "user.name", "t")
(repo / "t.md").write_text("tracked\n", encoding="utf-8")
(repo / "m.md").write_text("tracked\n", encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "init")
(repo / "m.md").write_text("changed before the command\n", encoding="utf-8")   # 前から変わっている文書は拾わない

def bash(sid, tid, cwd, command, effect):
    """PreToolUse(投稿のゲートと同じ口) → コマンドの効果 → PostToolUse(docs-record) を流す。"""
    pay = {"session_id": sid, "tool_name": "Bash", "tool_use_id": tid, "cwd": str(cwd), "tool_input": {"command": command}}
    run("", dict(pay, hook_event_name="PreToolUse"))
    effect()
    run("docs-record", dict(pay, hook_event_name="PostToolUse"))

def in_repo():
    (repo / "new.md").write_text("new\n", encoding="utf-8")
    (repo / "t.md").write_text("tracked and edited by python\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub/deep.txt").write_text("deep\n", encoding="utf-8")
    (repo / "x.py").write_text("x = 1\n", encoding="utf-8")
bash("s1", "tu1", repo, "python3 tools/write_docs.py", in_repo)
got = pending("s1")
want = sorted(real(repo / n) for n in ("new.md", "t.md", "sub/deep.txt"))
assert got == want, f"git の変更一覧の差で拾った文書が違う: {got} / 期待 {want}"
assert not list((cfg / "coldread-gate/docs/snap").glob("*.json")), "Bash の後に控えが残る"

def in_plain():
    (plain / "a.md").write_text("a\n", encoding="utf-8")
    (plain / "b.md").write_text("b\n", encoding="utf-8")
    (plain / "c.md").write_text("c\n", encoding="utf-8")
    (plain / "d").mkdir()
    (plain / "d/c.md").write_text("c\n", encoding="utf-8")
    (plain / "e.rst").write_text("e\n", encoding="utf-8")
    for n in ("p.md", "ex.txt", "py.md", "h.txt"):
        (plain / n).write_text(n + "\n", encoding="utf-8")
# 中身が字面に在る書き込み先(ヒアドキュメント・echo/printf をパイプで受けた tee・printf・ヒア文字列・sed -i)は拾い、
# ほかのコマンドの出力のリダイレクト先(sed -n … >・ヒアドキュメントを台本として走らせた python の出力)と cp/mv の行き先は拾わない
cmd = ("cat > %s/a.md <<'EOF'\nhello\nEOF\necho hi | tee b.md >/dev/null && cp a.md c.md && mv c.md d/ "
       "&& sed -i.bak s/x/y/ e.rst && cat untouched.md > /dev/null && printf '%%s\\n' p > p.md "
       "&& sed -n 1,5p ci.log > ex.txt && cat <<< h > h.txt\npython3 - > py.md <<'EOF'\nprint(1)\nEOF" % plain.as_posix())   # \ 区切りは Git Bash に落とされる
bash("s2", "tu2", plain, cmd, in_plain)
got = pending("s2")
want = sorted(real(plain / n) for n in ("a.md", "b.md", "e.rst", "p.md", "h.txt"))
assert got == want, f"git の外で、中身が字面に在る書き込み先だけを拾えていない: {got} / 期待 {want}"

# git の中でも、ほかのコマンドの出力をリダイレクトした写し(git の変更一覧には出る)は外す。python が書いた文書は差で拾う
def in_repo_copy():
    (repo / "log.txt").write_text("log\n", encoding="utf-8")
    (repo / "py2.md").write_text("py\n", encoding="utf-8")
bash("s5", "tu5", repo, "git log > log.txt; python3 tools/write.py", in_repo_copy)
assert pending("s5") == [real(repo / "py2.md")], pending("s5")

# MCP の書くツールの path は拾い、読むだけのツールの path は拾わない
(plain / "mcp.md").write_text("m\n", encoding="utf-8")
run("docs-record", {"session_id": "s3", "tool_name": "mcp__fs__write_file", "tool_input": {"path": str(plain / "mcp.md")}})
run("docs-record", {"session_id": "s4", "tool_name": "mcp__fs__read_file", "tool_input": {"path": str(plain / "mcp.md")}})
assert pending("s3") == [real(plain / "mcp.md")] and pending("s4") == [], (pending("s3"), pending("s4"))

# フックの宣言: Bash の後と失敗の後、MCP のツールの後にも記録の口が在る(前は Write|Edit|MultiEdit だけ)
hooks = json.loads((root / "gates/hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
import re
def fires(event, tool):
    return any(re.search(grp.get("matcher", ""), tool) and any(h["command"].endswith("docs-record") for h in grp["hooks"])
               for grp in hooks.get(event, []))
assert all(fires("PostToolUse", t) for t in ("Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "mcp__fs__write_file")), "PostToolUse の記録の口が足りない"
assert fires("PostToolUseFailure", "Bash"), "失敗した Bash(書いてから落ちたもの)の記録の口が無い"
assert not fires("PostToolUse", "BashOutput"), "Bash の matcher が BashOutput にも当たる(^…$ で囲む)"
print("DOCS_BASH_OK")
