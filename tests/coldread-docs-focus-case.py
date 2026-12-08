"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_FOCUS_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import importlib.util, json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls, repo = work / "cfg", work / "calls", work / "repo"
calls.mkdir()
repo.mkdir()
spec = importlib.util.spec_from_file_location("gate_focus", gate)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

def run(mode, payload, reader=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD=reader or "cat >/dev/null; exit 1",
             COLDREAD_TMP_DIRS=str(work / "tmp-root"))   # WORK の下の git の外の文書も読ませる
    r = subprocess.run([sys.executable, str(gate), *([mode] if mode else [])], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=e, timeout=60)
    assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8")

def git(*a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)

# 読み手の差し替え: 受けた依頼文を calls/ に 1 本ずつ残す。返すのは CLEAN(渡った本文だけを見る)。
# 1 回の終わりに複数の文書を並べて読むので、名前は mktemp で分ける(数えて名付けると、並んだ読み手が同じ名前に書く)
READER = 'f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; "$CR_PY" "$CR_REPLY_PY"' % calls.as_posix()
def prompts():
    return [f.read_text(encoding="utf-8") for f in sorted(calls.iterdir(), key=lambda f: f.stat().st_mtime_ns)]
def last_prompt():
    got = prompts()
    return got[-1], len(got)

def design(mark_c="", mark_e=""):
    secs = "".join("## セクション%s\n\n%s\n\n" % (k, "".join("印%s の %d 行目。\n" % (k, i) for i in range(12)) + (mark_c if k == "C" else mark_e if k == "E" else ""))
                   for k in "ABCDE")
    return "# 設計の題\n\nこの文書は印T の設計を書く。\n\n" + secs

git("init", "-q")
git("config", "user.email", "t@example.com")
git("config", "user.name", "t")
git("config", "core.autocrlf", "false")
(repo / ".gitattributes").write_text("gen/*.txt linguist-generated\nsnap.md linguist-generated=true\nkeep.md -linguist-generated\nno.md linguist-generated=false\nprim.md -coldread\nkept.md coldread\n", encoding="utf-8")
doc = repo / "design.md"
doc.write_text(design(), encoding="utf-8")
(repo / "gen").mkdir()
for name in ("gen/a.txt", "snap.md", "keep.md", "no.md", "prim.md", "kept.md"):
    (repo / name).write_text("写しの原文。" * 100, encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "init")

# 1) Edit: 前の版は PostToolUse の tool_response の originalFile。セクションC を書き換えると、冒頭とセクションC だけが渡る
before = doc.read_text(encoding="utf-8")
doc.write_text(design(mark_c="印X を足した。\n"), encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": str(doc)},
                    "tool_response": {"filePath": str(doc), "originalFile": before}})
# 同じ回に 2 度目の Edit(セクションE)。前の版は最初の記録のまま(2 つの書き換えが両方渡る)
mid = doc.read_text(encoding="utf-8")
doc.write_text(design(mark_c="印X を足した。\n", mark_e="印Y を足した。\n"), encoding="utf-8")
run("docs-record", {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": str(doc)},
                    "tool_response": {"filePath": str(doc), "originalFile": mid}})
run("docs-check", {"session_id": "s1", "hook_event_name": "Stop"}, READER)
prompt, n = last_prompt()
assert n == 1, n
assert prompt.startswith(g.COLD_PROMPT[:-len(g.BODY_MARK)] + g.DOC_FOCUS_NOTE + g.BODY_MARK), "抜き出しの補足が本文の印の手前に無い"
body = prompt[len(g.COLD_PROMPT) + len(g.DOC_FOCUS_NOTE):]
assert "印T" in body and g.DOC_LEAD_LABEL in body, f"冒頭(題と最初の段落)が添えられていない: {body[:300]}"
assert "印X" in body and "印C の 0 行目" in body and "印Y" in body and "印E の 0 行目" in body, f"書き換えたセクションが丸ごと渡っていない: {body}"
assert "印A" not in body and "印B" not in body and "印D" not in body, f"書き換えていないセクションまで渡った: {body}"
assert not list((cfg / "coldread-gate/docs/base").iterdir()), "読んだ後に前の版の控えが残る"
assert "\t%d/%d\t" % (len(body), len(doc.read_text(encoding="utf-8"))) in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8"), "docs.log に渡した字数/全体の字数が無い"

# 2) Bash: 前の版は走る前の HEAD。commit したあとに書き換え、同じコマンドで commit しても、走る前の HEAD と比べる
git("add", ".")
git("commit", "-q", "-m", "c")
def bash(sid, tid, command, effect):
    pay = {"session_id": sid, "tool_name": "Bash", "tool_use_id": tid, "cwd": str(repo), "tool_input": {"command": command}}
    run("", dict(pay, hook_event_name="PreToolUse"))
    effect()
    run("docs-record", dict(pay, hook_event_name="PostToolUse"))
def edit_b_and_commit():
    doc.write_text(doc.read_text(encoding="utf-8").replace("印B の 5 行目。", "印B の 5 行目を印Z に直した。"), encoding="utf-8")
    git("commit", "-q", "-am", "b")
bash("s2", "tu1", "python3 tools/edit.py && git commit -am b", edit_b_and_commit)
run("docs-check", {"session_id": "s2", "hook_event_name": "Stop"}, READER)
prompt, n = last_prompt()
assert n == 2, n
body = prompt[len(g.COLD_PROMPT) + len(g.DOC_FOCUS_NOTE):]
assert "印Z" in body and "印B の 0 行目" in body and "印C" not in body and "印A" not in body, f"Bash で書き換えたセクションだけが渡っていない: {body}"

# 3) 新しい文書は全体: Write の新規(type create)と、Bash で作った HEAD に無い文書
new = repo / "new.md"
new_text = design()
new.write_text(new_text, encoding="utf-8")
run("docs-record", {"session_id": "s3", "tool_name": "Write", "tool_input": {"file_path": str(new)},
                    "tool_response": {"type": "create", "filePath": str(new), "originalFile": None}})
run("docs-check", {"session_id": "s3", "hook_event_name": "Stop"}, READER)
prompt, n = last_prompt()
assert n == 3 and prompt == g.COLD_PROMPT + new_text, "新しく作った文書が全体のまま(投稿と同じ依頼文)で渡っていない"
new2 = repo / "new2.md"
bash("s4", "tu2", "python3 tools/make.py", lambda: new2.write_text(design(mark_c="印W\n"), encoding="utf-8"))
run("docs-check", {"session_id": "s4", "hook_event_name": "Stop"}, READER)
prompt, n = last_prompt()
assert n == 4 and prompt == g.COLD_PROMPT + new2.read_text(encoding="utf-8"), "HEAD に無い文書を全体で読んでいない"

# 4) 書く前と同じ中身は読まない(読み手を起動しない)。まだ読んでいない中身で、同じ中身を書き直した形
doc.write_text(doc.read_text(encoding="utf-8") + "印S\n", encoding="utf-8")
run("docs-record", {"session_id": "s6", "tool_name": "Edit", "tool_input": {"file_path": str(doc)},
                    "tool_response": {"filePath": str(doc), "originalFile": doc.read_text(encoding="utf-8")}})
run("docs-check", {"session_id": "s6", "hook_event_name": "Stop"}, READER)
assert last_prompt()[1] == 4, "書く前と同じ中身の文書で読み手を起動した"
assert "書く前と同じ中身" in (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")

# 5) 生成物の印(linguist-generated。値なし・=true)と -coldread の付いた文書は読まない。-linguist-generated・=false・coldread(値なし)は読む
for name in ("gen/a.txt", "snap.md", "keep.md", "no.md", "prim.md", "kept.md"):
    f = repo / name
    f.write_text(name + " の写しの原文を取り直した。" * 100, encoding="utf-8")   # 中身を分ける(同じ中身は 1 回しか読まない)
    run("docs-record", {"session_id": "s7", "tool_name": "Write", "tool_input": {"file_path": str(f)},
                        "tool_response": {"type": "create", "filePath": str(f), "originalFile": None}})
run("docs-check", {"session_id": "s7", "hook_event_name": "Stop"}, READER)
got = prompts()[4:]
assert len(got) == 3, f"読まない印の付いた文書を読んだか、印を外した文書を読まなかった: {len(got)} 回"
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
skipped = [ln for ln in log.splitlines() if "読まない印" in ln]
assert len(skipped) == 3 and all(any(ln.endswith(n) for ln in skipped) for n in ("a.txt", "snap.md", "prim.md")), skipped

# 6) 見出しの無い文書(txt)は、書き換えた行の前後を段落の切れ目まで
plain = repo / "plain.txt"
paras = "\n\n".join("段落%d の文。\n続き%d。" % (i, i) for i in range(40)) + "\n"
plain.write_text(paras.replace("段落20 の文", "段落20 を印V に直した文"), encoding="utf-8")
run("docs-record", {"session_id": "s8", "tool_name": "Edit", "tool_input": {"file_path": str(plain)},
                    "tool_response": {"filePath": str(plain), "originalFile": paras}})
run("docs-check", {"session_id": "s8", "hook_event_name": "Stop"}, READER)
body = last_prompt()[0][len(g.COLD_PROMPT) + len(g.DOC_FOCUS_NOTE):]
assert "印V" in body and "段落0 の文" in body and "段落5 の文" not in body and "段落35 の文" not in body, body

# 7) 前の版を返さないツール(MCP の書くツール)は、記録したときの HEAD の版と比べる
doc.write_text(doc.read_text(encoding="utf-8").replace("印D の 3 行目。", "印D の 3 行目を印U に直した。"), encoding="utf-8")
run("docs-record", {"session_id": "s9", "tool_name": "mcp__fs__write_file", "tool_input": {"path": str(doc)}, "tool_response": [{"type": "text"}]})
run("docs-check", {"session_id": "s9", "hook_event_name": "Stop"}, READER)
body = last_prompt()[0][len(g.COLD_PROMPT) + len(g.DOC_FOCUS_NOTE):]
assert "印U" in body and "印D の 0 行目" in body and "印A" not in body and "印C" not in body, f"HEAD の版と比べたセクションだけが渡っていない: {body}"

# 8) DOC_SECTION_MAX 字を超えるセクションは、セクションの見出しと、書き換えた箇条(字下げした子の箇条と、字下げした囲みを含む。囲みの中の
#    字下げの無い行・空行では切らない)だけ
def long_doc(mark=""):
    items = "".join("- **箇条%d**: %s\n" % (i, "印L%d の文。" % i * 30) for i in range(12))
    child = "- **親の箇条**: 印P の文。\n  - 子の箇条: 印Q の文%s。\n\n  ```\n- 囲みの中: 印R\n\n続き: 印S\n  ```\n" % mark
    return "# 長い文書\n\nこの文書は印T の長いセクションを持つ。\n\n## 短いセクション\n\n印A の文。\n\n## 長いセクション\n\n" + items + child + "- **後の箇条**: 印N の文。\n"
big = repo / "big.md"
big.write_text(long_doc(), encoding="utf-8")
before = big.read_text(encoding="utf-8")
assert len(before.split("## 長いセクション")[1]) > g.DOC_SECTION_MAX
big.write_text(long_doc("を印K に直した"), encoding="utf-8")
run("docs-record", {"session_id": "s10", "tool_name": "Edit", "tool_input": {"file_path": str(big)},
                    "tool_response": {"filePath": str(big), "originalFile": before}})
run("docs-check", {"session_id": "s10", "hook_event_name": "Stop"}, READER)
body = last_prompt()[0][len(g.COLD_PROMPT) + len(g.DOC_FOCUS_NOTE):]
assert g.DOC_HEAD_LABEL + "\n## 長いセクション" in body, f"長いセクションの見出しが添えられていない: {body}"
assert all(s in body for s in ("印K", "印P", "印R", "印S")), f"書き換えた箇条が親と囲みごと渡っていない: {body}"
assert not any(s in body for s in ("印L0", "印L11", "印N", "印A")), f"長いセクションの書き換えていない箇条まで渡った: {body}"
print("DOCS_FOCUS_OK")
