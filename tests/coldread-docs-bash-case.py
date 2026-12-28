"""coldread の検査の本体。tests/py/test_gate_cases.py が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその表の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, re, sys
from collections.abc import Callable
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
from coldread_docs_bench import Bench, NO_READER  # noqa: E402
bench = Bench(*sys.argv[1:3], reader=NO_READER, outside_tmp=False)
root, work, repo, run, git, pending = bench.root, bench.work, bench.repo, bench.run, bench.git, bench.pending
plain = work / "plain"
repo.mkdir()
plain.mkdir()

def real(p: pathlib.Path) -> str:
    return os.path.realpath(p)
bench.git_init()
(repo / "t.md").write_text("tracked\n", encoding="utf-8")
(repo / "m.md").write_text("tracked\n", encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "init")
(repo / "m.md").write_text("changed before the command\n", encoding="utf-8")   # 前から変わっている文書は拾わない

def bash(sid: str, tid: str, cwd: pathlib.Path, command: str, effect: Callable[[], object]) -> None:
    """PreToolUse(投稿のゲートと同じ口) → コマンドの効果 → PostToolUse(docs-record) を流す。"""
    pay = {"session_id": sid, "tool_name": "Bash", "tool_use_id": tid, "cwd": str(cwd), "tool_input": {"command": command}}
    run("", dict(pay, hook_event_name="PreToolUse"))
    effect()
    run("docs-record", dict(pay, hook_event_name="PostToolUse"))

def in_repo() -> None:
    (repo / "new.md").write_text("new\n", encoding="utf-8")
    (repo / "t.md").write_text("tracked and edited by python\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub/deep.txt").write_text("deep\n", encoding="utf-8")
    (repo / "x.py").write_text("x = 1\n", encoding="utf-8")
bash("s1", "tu1", repo, "python3 tools/write_docs.py", in_repo)
got = pending("s1")
want = sorted(real(repo / n) for n in ("new.md", "t.md", "sub/deep.txt"))
assert got == want, f"git の変更一覧の差で拾った文書が違う: {got} / 期待 {want}"
assert not list((bench.state / "snap").glob("*.json")), "Bash の後に控えが残る"

def in_plain() -> None:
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
def in_repo_copy() -> None:
    (repo / "log.txt").write_text("log\n", encoding="utf-8")
    (repo / "py2.md").write_text("py\n", encoding="utf-8")
bash("s5", "tu5", repo, "git log > log.txt; python3 tools/write.py", in_repo_copy)
assert pending("s5") == [real(repo / "py2.md")], pending("s5")

# MCP の書くツールの path は拾い、読むだけのツールの path は拾わない
(plain / "mcp.md").write_text("m\n", encoding="utf-8")
run("docs-record", {"session_id": "s3", "tool_name": "mcp__fs__write_file", "tool_input": {"path": str(plain / "mcp.md")}})
run("docs-record", {"session_id": "s4", "tool_name": "mcp__fs__read_file", "tool_input": {"path": str(plain / "mcp.md")}})
assert pending("s3") == [real(plain / "mcp.md")] and pending("s4") == [], (pending("s3"), pending("s4"))

# フックの宣言: Bash の後と失敗の後、MCP のツールの後にも記録の口が在る(前は Write|Edit だけ)
hooks = json.loads((root / "gates/hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
def matches(matcher: str, tool: str) -> bool:
    """Claude Code と同じ当て方。字・数字・`_`・`-`・空白・`,`・`|` だけの当て先は名前の並びとの完全一致、ほかの字が在れば
    正規表現の部分一致(https://code.claude.com/docs/en/hooks の「Matcher patterns」)。"""
    if matcher in ("", "*"):
        return True
    if re.fullmatch(r"[A-Za-z0-9_\- ,|]+", matcher):
        return tool in re.split(r" *[,|] *", matcher.strip())
    return re.search(matcher, tool) is not None
def fires(event: str, tool: str) -> bool:
    return any(matches(grp.get("matcher", ""), tool) and any(h["command"].endswith("docs-record") for h in grp["hooks"])
               for grp in hooks.get(event, []))
assert all(fires("PostToolUse", t) for t in ("Write", "Edit", "Bash", "mcp__fs__write_file")), "PostToolUse の記録の口が足りない"
assert fires("PostToolUseFailure", "Bash"), "失敗した Bash(書いてから落ちたもの)の記録の口が無い"
# 名前の一部が同じだけのツールでは起きない(gates/README.md は NotebookEdit を拾わないと書く)
assert not any(fires("PostToolUse", t) for t in ("NotebookEdit", "BashOutput")), "PostToolUse の記録の口が、記録の対象でないツールでも起きる"
print("DOCS_BASH_OK")
