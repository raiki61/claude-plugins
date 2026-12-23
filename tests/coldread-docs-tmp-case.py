"""coldread の検査の本体。tests/run.sh の expect_output "DOCS_TMP_OK" が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその expect_output の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import json, os, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
gate = root / "gates/hooks/coldread-gate.py"
work.mkdir(parents=True)
cfg, calls = work / "cfg", work / "calls"
calls.mkdir()
# 読み手の差し替え: 受けた依頼文を calls/ に 1 本ずつ残す(並んで読むので名前は mktemp で分ける)
READER = 'f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; "$CR_PY" "$CR_REPLY_PY"' % calls.as_posix()

def read_marks(docs, **env):
    """docs を 1 回の記録と終わりに流し、読み手に渡った文書の印を返す。"""
    for f in calls.iterdir():
        f.unlink()
    e = {k: v for k, v in os.environ.items() if not k.startswith("COLDREAD_")}
    e.update(CLAUDE_CONFIG_DIR=str(cfg), COLDREAD_READER_CMD=READER, **env)
    for mode, payload in [*(("docs-record", {"session_id": "s1", "tool_name": "Write", "tool_input": {"file_path": str(p)}})
                            for p in docs), ("docs-check", {"session_id": "s1", "hook_event_name": "Stop"})]:
        r = subprocess.run([sys.executable, str(gate), mode], input=json.dumps(payload).encode("utf-8"),
                           capture_output=True, env=e, timeout=60)
        assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
    got = [f.read_text(encoding="utf-8") for f in calls.iterdir()]
    return sorted(m for m in (pathlib.Path(p).stem for p in docs) if any("印" + m + "。" in t for t in got))

def doc(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# 題\n\n" + ("印%s。" % path.stem) * 60, encoding="utf-8")   # 300 字を超える。印は名前ごとに変える
    return path

def git_init(d):
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True, capture_output=True)

# 1) 既定のルート: Python の一時フォルダ(TMPDIR が決める tempfile.gettempdir())の下の git の外は読まず、git の中は読む
tmp = work / "t"
git_init(tmp / "repo")
plain, tracked = doc(tmp / "plain.md"), doc(tmp / "repo" / "tracked.md")
assert read_marks([plain, tracked], TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp)) == ["tracked"], "既定の一時フォルダの下の git の外を読んだか、git の中を読まない"
# 実パスの綴りで渡しても同じ(macOS では一時フォルダが /var/folders/… で、実体は /private/var/folders/…)
real = doc(pathlib.Path(os.path.realpath(tmp)) / "real.md")
assert read_marks([real], TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp)) == [], "実パスの綴りの一時フォルダの下を読んだ"

# 2) ルートを COLDREAD_TMP_DIRS で替える: ルートの下の git の外は読まず、ルートの外は読む(試験の WORK 自体が一時フォルダの下に在るので、外はルートを替えて作る)
roots = work / "k"
inner, outer = doc(roots / "inner.md"), doc(work / "out" / "outer.md")
assert read_marks([inner, outer], COLDREAD_TMP_DIRS=str(roots)) == ["outer"], "ルートの下の git の外を読んだか、ルートの外を読まない"

# 3) 綴りと実体の違うルート: ルートを symlink の綴りで書いても、実体の綴りで書いても、もう片方の綴りのファイルを読まない
link = work / "k-link"
try:
    os.symlink(str(roots), str(link), target_is_directory=True)
except (OSError, NotImplementedError) as exc:
    print("  ok   一時の置き場のルートの綴りと実体の違い # SKIP symlink: %s" % exc)
else:
    via_link, via_real = doc(link / "vialink.md"), doc(roots / "viareal.md")
    assert read_marks([via_real], COLDREAD_TMP_DIRS=str(link)) == [], "ルートを symlink で書いたとき、実体の綴りのファイルを読んだ"
    assert read_marks([via_link], COLDREAD_TMP_DIRS=str(roots)) == [], "ルートを実体で書いたとき、symlink の綴りのファイルを読んだ"
# 4) Claude Code の会話ごとの一時の置き場(<設定の置き場>/jobs/<会話の id>/tmp と $CLAUDE_JOB_DIR/tmp)の下は読まない。
# jobs の下でも tmp の外は読む
job_doc, job_side = doc(cfg / "jobs" / "abc123" / "tmp" / "summary.md"), doc(cfg / "jobs" / "abc123" / "side.md")
own_doc = doc(work / "own-job" / "tmp" / "deliver.md")
assert read_marks([job_doc, job_side, own_doc], COLDREAD_TMP_DIRS=str(roots)) == ["deliver", "side"], "jobs/<id>/tmp の下を読んだか、tmp の外を読まない"
own_doc2 = doc(work / "own-job" / "tmp" / "deliver2.md")   # 上で読んだ中身は覚えられて読まれないので、別の中身で見る
assert read_marks([own_doc2], COLDREAD_TMP_DIRS=str(roots), CLAUDE_JOB_DIR=str(work / "own-job")) == [], "$CLAUDE_JOB_DIR/tmp の下を読んだ"
# 5) リポジトリの管理の場所(.git の下。worktree の git の場所 .git/worktrees/<名前>/ も)は読まない。作業ツリーの文書は読む
gitrepo = work / "gd"
git_init(gitrepo)
ledger, wt_note, top = doc(gitrepo / ".git" / "wf-briefs" / "ledger.md"), doc(gitrepo / ".git" / "worktrees" / "w1" / "note.md"), doc(gitrepo / ".git" / "TOP.md")
beside, lookalike = doc(gitrepo / "beside.md"), doc(gitrepo / ".git-x" / "lookalike.md")   # 名前が .git で始まるだけのフォルダは読む
assert read_marks([ledger, wt_note, top, beside, lookalike], COLDREAD_TMP_DIRS=str(roots)) == ["beside", "lookalike"], ".git の下を読んだか、作業ツリーの文書を読まない"
# 6) キャッシュの置き場(XDG_CACHE_HOME。無い・空・相対パスなら ~/.cache)の下の git の外は読まず、git の中と置き場の外は読む
cache = work / "xdg"
git_init(cache / "repo")
memo, cached_repo, beside_cache = doc(cache / "desk" / "memo.md"), doc(cache / "repo" / "cachedrepo.md"), doc(work / "xdg-x" / "besidecache.md")
assert read_marks([memo, cached_repo, beside_cache], COLDREAD_TMP_DIRS=str(roots), XDG_CACHE_HOME=str(cache)) == ["besidecache", "cachedrepo"], \
    "$XDG_CACHE_HOME の下の git の外を読んだか、git の中か置き場の外を読まない"
home = work / "home"
for k, value in enumerate(("", "relative/cache")):
    in_cache, in_home = doc(home / ".cache" / "desk" / ("incache%d.md" % k)), doc(home / ("inhome%d.md" % k))
    assert read_marks([in_cache, in_home], COLDREAD_TMP_DIRS=str(roots), XDG_CACHE_HOME=value, HOME=str(home), USERPROFILE=str(home)) \
        == ["inhome%d" % k], "XDG_CACHE_HOME=%r のとき、~/.cache の下を読んだか、その外を読まない" % value
log = (cfg / "coldread-gate/docs.log").read_text(encoding="utf-8")
assert "一時の置き場かキャッシュの置き場(git の外)" in log and str(plain) in log, "読まなかった理由が docs.log に無い"
assert "git の管理の場所(.git の下)" in log and str(ledger) in log, ".git の下を読まなかった理由が docs.log に無い"
print("DOCS_TMP_OK")
