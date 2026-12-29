"""coldread の検査の本体。tests/py/test_gate_cases.py が、リポジトリのルートと作業の置き場を引数に渡して起動する
(見る物はその表の説明に在る)。ローカルでは回さない(docs/adr/0077-tests-run-only-in-ci.md)。"""
import pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
from coldread_docs_bench import Bench  # noqa: E402
# --land のゲートの中で回ると、--land が渡す環境変数(WORKS_LAND_*)を継いで、この試験の木に無い commit を読もうとするので外す
bench = Bench(*sys.argv[1:3], drop=("CLAUDE_JOB_DIR", "WORKS_LAND_"), outside_tmp=False)
work, cfg, calls, repo, git = bench.work, bench.cfg, bench.calls, bench.repo, bench.git
calls.mkdir()
repo.mkdir()

# 読み手の差し替え: 依頼文を calls/ に残し、印「印STUCK」が在れば詰まり、「印GUESS」が在れば推測だけ、ほかは指摘ゼロを返す。
# 「印FRESH」も在れば、その詰まりを印STUCK の詰まりの前に出す。「印QUOTE」が在れば、ほかの印より先に「印QUOTE の文」を quotes に写した詰まりだけを返す
# (「印QUOTEX」なら、text で「」に引くだけで quotes を空にした詰まり。「印QUOTEP」なら本文に無い言い換えを、「印QUOTES」なら 4 字に満たない「印QS」を quotes に写した詰まり)。
# 前の回の詰まりがまだ詰まるかを問う依頼文(RECHECK_HEAD)は名前の末尾を .recheck にして残し、今の版に印STUCK が在れば全部を still、無ければ全部を fixed と返す。
# 詰まりをメインブランチの版と比べる依頼文(BASE_CHECK_HEAD)は名前の末尾を .base にして残し、前の版にも印STUCK が在れば印STUCK の詰まりを
# old と返す(印FRESH の詰まりが 1 番に在れば 1 は new、印STUCK の詰まりは 2 番)
READER = ('R() { "$CR_PY" "$CR_REPLY_PY" "$@"; }; '
          'f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; if grep -q "直しを確かめる係" "$f"; then mv "$f" "$f.recheck"; '
          'v=fixed; sed -n "/^--- 今の版 ---$/,\\$p" "$f.recheck" | grep -q 印STUCK && v=still; '
          'R --verdicts $(for n in $(grep -o "^[0-9]*\\. 詰まり" "$f.recheck" | cut -d. -f1); do echo "$n=$v"; done); '
          'elif grep -q "2 つの版を比べる係" "$f"; then mv "$f" "$f.base"; '
          'if sed -n "/^--- 前の版 ---$/,\\$p" "$f.base" | grep -q 印STUCK; then '
          'if grep -q "^1\\. 詰まり: 印FRESH" "$f.base"; then R --verdicts 1=new 2=old; else R --verdicts 1=old; fi; else R --verdicts 1=new; fi; '
          'elif grep -q 印QUOTEX "$f"; then R "stuck=「印QUOTEX の文」が取れない"; '
          'elif grep -q 印QUOTEP "$f"; then R "stuck=「印QUOTEP の文」が取れない::印QUOTEP という文"; '
          'elif grep -q 印QUOTES "$f"; then R "stuck=「印QUOTES の文」が取れない::印QS"; '
          'elif grep -q 印QUOTE "$f"; then R "stuck=「印QUOTE の文」が取れない::印QUOTE の文"; '
          'elif grep -q 印STUCK "$f"; then if grep -q 印FRESH "$f"; then R "stuck=印FRESH の語が分からない" "stuck=印STUCK の語が分からない"; '
          'else R "stuck=印STUCK の語が分からない"; fi; '
          'elif grep -q 印GUESS "$f"; then R "guess=印GUESS を推測で読んだ"; else R; fi') % calls.as_posix()

def check(reader: str = READER, *args: str) -> tuple[int, str]:
    return bench.command("branch-check", *args, cwd=repo, reader=reader)

def prompts(suffix: str = "") -> list[str]:
    return [f.read_text(encoding="utf-8") for f in sorted(calls.iterdir(), key=lambda f: f.stat().st_mtime_ns)
            if f.suffix == suffix or (not suffix and f.suffix not in (".base", ".recheck"))]

def doc(*secs: tuple[str, str]) -> str:
    return "# 題\n\nこの文書は印T の設計を書く。\n\n" + "".join("## セクション%s\n\n%s\n\n" % (k, "".join("印%s の %d 行目。\n" % (k, i) for i in range(40)) + extra)
                                                  for k, extra in secs)   # 1 つのセクションで 300 字(DOC_MIN_LEN)を超える

bench.git_init("-b", "main")
git("config", "core.autocrlf", "false")
(repo / ".gitattributes").write_text("gen.md linguist-generated\n", encoding="utf-8")
(repo / "old.md").write_text(doc(("A", ""), ("B", ""), ("C", "")), encoding="utf-8")
(repo / "untouched.md").write_text(doc(("U", "")), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "base")
git("update-ref", "refs/remotes/origin/main", "HEAD")
git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
git("switch", "-q", "-c", "feat")
(repo / "old.md").write_text(doc(("A", ""), ("B", "印STUCK を足した。\n"), ("C", "")), encoding="utf-8")
(repo / "new.md").write_text(doc(("N", "印GUESS の語。\n")), encoding="utf-8")
(repo / "gen.md").write_text(doc(("G", "")), encoding="utf-8")
(repo / "short.md").write_text("印SHORT\n", encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "feat")

# 1) ブランチが変えた old.md は書き換えたセクションだけ、足した new.md は全体を読む(移した行は題と冒頭だけで、抜き出しが 8 割を超える)。生成物・短い文書・ブランチが触っていない文書は読まない。
#    詰まりが在るので 1。詰まりの行に作業ツリーのルートからのパスが付き、末尾の行に件数と全文の場所が出る
rc, out = check()
got = prompts()
assert rc == 1, (rc, out)
assert len(got) == 2, f"読んだ文書の数が違う: {len(got)}"
body = next(p for p in got if "印STUCK" in p)
assert "印B の 0 行目" in body and "印A" not in body and "印C" not in body, "old.md の書き換えたセクションだけを読んでいない"
assert any("印N の 0 行目" in p for p in got) and not any("印G の" in p or "印U の" in p or "印SHORT" in p for p in got), "読む文書の選び方が違う"
assert "old.md — 詰まり: 印STUCK の語が分からない" in out, out
last = out.strip().splitlines()[-1]
assert "2 本を読んだ" in last and "詰まり 1 件・推測で埋めた箇所 1 件" in last and "全文: " in last, last
assert "new.md" in pathlib.Path(last.split("全文: ")[1]).read_text(encoding="utf-8"), "全文に推測の指摘が無い"

# 2) 同じ依頼文は読み直さず、覚えた判定で同じく止める(メインブランチが進んでリベースしたときの打ち直し)
rc, out = check()
assert rc == 1 and len(prompts()) == 2 and "新しく読んだ 0 本" in out, (rc, len(prompts()), out)

# 3) 詰まりを直せば、推測で埋めた箇所が残っていても通す(直したセクションだけを新しく読む)
(repo / "old.md").write_text(doc(("A", ""), ("B", "語の意味を書いた。\n"), ("C", "")), encoding="utf-8")
git("commit", "-q", "-am", "fix")
rc, out = check()
assert rc == 0 and len(prompts()) == 3 and "詰まり 0 件・推測で埋めた箇所 1 件" in out, (rc, len(prompts()), out)

# 4) 読み手を起動できない文書が在れば止める(読まずに通すとゲートが黙って空になる)
(repo / "new2.md").write_text(doc(("M", "")), encoding="utf-8")
git("add", "new2.md")
git("commit", "-q", "-m", "more")
rc, out = check("cat >/dev/null; exit 1")
assert rc == 1 and "読めなかった文書" in out and "new2.md" in out, (rc, out)
git("rm", "-q", "new2.md")
git("commit", "-q", "-m", "drop")
# 4b) UTF-8 で開けない文書は、数えずに飛ばさずに止める(読んだ文書の数から黙って消さない)
(repo / "bin.md").write_bytes(b"\xff\xfe" + "印Z".encode("utf-16-le") * 200)
git("add", "bin.md")
git("commit", "-q", "-m", "binary doc")
rc, out = check()
assert rc == 1 and "開けなかった文書" in out and "bin.md" in out, (rc, out)
git("rm", "-q", "bin.md")
git("commit", "-q", "-m", "drop binary")

# 5) ブランチが足した文書のうち、ブランチが消した・変えた文書の分かれ目の版に在った行は移しただけとして読まない(スキルの本文のセクションを
#    references/ へ移す分け)。見出しの深さが変わっても移した行。新しく書いた行を含むセクションだけを読み、全部が移した行なら読まない
before = len(prompts())
(repo / "old.md").write_text(doc(("A", "")), encoding="utf-8")   # セクション B・C を old.md から削った
(repo / "moved.md").write_text("# 移した先\n\n移したセクション。\n\n" + "".join("### セクション%s\n\n%s\n" % (k, "".join("印%s の %d 行目。\n" % (k, i) for i in range(40)))
                                                           for k in "BC") + "印MOVEDNEW を足した。\n", encoding="utf-8")
(repo / "copied.md").write_text("## セクションB\n\n" + "".join("印B の %d 行目。\n" % i for i in range(40)), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "split")
rc, out = check()
got = prompts()[before:]
assert rc == 0 and len(got) == 2, (rc, len(got), out)   # old.md(削った所)と moved.md(新しい行のセクション)。copied.md は読まない
moved = next(p for p in got if "印MOVEDNEW" in p)
assert "印C の 39 行目" in moved and "印B の 39 行目" not in moved, "moved.md の新しい行のセクションだけを読んでいない"

# 6) 移した元を消した(diff の D。リネームもここ)ときも同じ。移した行が 1 つも無い足した文書は全体を読む
before = len(prompts())
git("mv", "untouched.md", "renamed.md")
(repo / "fresh.md").write_text("# 別\n\n" + "".join("印F の %d 行目。\n" % i for i in range(40)), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "rename")
rc, out = check()
got = prompts()[before:]
assert rc == 0 and len(got) == 1 and "印F の 0 行目" in got[0] and "印F の 39 行目" in got[0], (rc, len(got), out)   # renamed.md は読まない

# 7) メインブランチの版にも同じ理由で在った詰まりは止めず、全文の一覧に残す(語の置き換えが前からの読みにくさを拾う)。
#    比べる依頼文には詰まりと新旧の版を渡す。ブランチが足した詰まりは今までどおり止め、比べる係を起動できなければ止める
git("switch", "-q", "main")
(repo / "legacy.md").write_text(doc(("L", "印STUCK は前から在る。\n")), encoding="utf-8")
git("add", "legacy.md")
git("commit", "-q", "-m", "legacy")
git("update-ref", "refs/remotes/origin/main", "HEAD")
git("switch", "-q", "feat")
git("rebase", "-q", "main")
(repo / "legacy.md").write_text(doc(("L", "印STUCK は前から在る。\n語を置き換えた。\n")), encoding="utf-8")
git("commit", "-q", "-am", "terms")
rc, out = check(READER.replace("--verdicts 1=old", "--verdicts 1=maybe"))
assert rc == 1 and "legacy.md — 詰まり: 印STUCK" in out, (rc, out)   # 比べる係の答えが読めなければ新しい詰まり(読めない答えは覚えない)
before = len(prompts(".base"))
rc, out = check()
got = prompts(".base")[before:]
assert rc == 0 and "詰まり 0 件(ほかにメインブランチの版にも在った詰まり 1 件は止めない)" in out, (rc, out)
new_side, old_side = got[0].split("--- 前の版 ---") if len(got) == 1 else ("", "")
assert "1. 詰まり: 印STUCK の語が分からない" in new_side and "語を置き換えた" in new_side and "語を置き換えた" not in old_side \
    and "印STUCK は前から在る" in old_side, got   # 新しい版と分かれ目の版を取り違えていない
full = pathlib.Path(out.strip().splitlines()[-1].split("全文: ")[1]).read_text(encoding="utf-8")
assert "メインブランチの版にも在った詰まり" in full and "印STUCK の語が分からない" in full, full
# 詰まりが 2 件で、比べる係が 2 番だけを OLD と答えたら、2 番の詰まりだけを止めず、1 番の詰まりで止める
(repo / "legacy.md").write_text(doc(("L", "印STUCK は前から在る。\n語を置き換えた。\n印FRESH を足した。\n")), encoding="utf-8")
git("commit", "-q", "-am", "fresh")
rc, out = check()
assert rc == 1 and "legacy.md — 詰まり: 印FRESH" in out and "— 詰まり: 印STUCK" not in out \
    and "詰まり 1 件(ほかにメインブランチの版にも在った詰まり 1 件は止めない)" in out, (rc, out)
(repo / "legacy.md").write_text(doc(("L", "語を置き換えた。\n")), encoding="utf-8")
(repo / "fresh2.md").write_text(doc(("F", "印STUCK を足した。\n")), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "new stuck")
before = len(prompts(".base"))
rc, out = check()
assert rc == 1 and "fresh2.md — 詰まり: 印STUCK" in out and len(prompts(".base")) == before, (rc, out)   # 足した文書は比べない
git("rm", "-q", "fresh2.md")
git("commit", "-q", "-m", "drop fresh2")

# 8) --fixer <Python のファイル>: その fix_text を前の版に当て、置き換えが変えた語の所だけが違う行(置き換えの結果どおりの行と、
#    語の所に手で別の語を選んだ行)は書き換えに数えない(IT の定着語への置き換えが文書の全体に散り、丸ごと読み直させた)。
#    語の所の外も変えた行は読む。fix_text を読めなければ 2 で止め、fix_text が例外を出せば置き換えを当てずに今までどおり読む
(work / "fixer.py").write_text('def fix_text(text):\n    return text.replace("旧語", "新語")\n', encoding="utf-8")
(work / "broken.py").write_text('def fix_text(text):\n    raise ValueError("壊れた")\n', encoding="utf-8")
git("switch", "-q", "main")
(repo / "words.md").write_text(doc(("W", "旧語 を使う 1 行目。\n旧語 を使う 2 行目。\n印STUCK は前から在る。\n")), encoding="utf-8")
git("add", "words.md")
git("commit", "-q", "-m", "words")
git("update-ref", "refs/remotes/origin/main", "HEAD")
git("switch", "-q", "feat")
git("rebase", "-q", "main")
(repo / "words.md").write_text(doc(("W", "新語 を使う 1 行目。\nノード を使う 2 行目。\n印STUCK は前から在る。\n")), encoding="utf-8")
git("commit", "-q", "-am", "swap words")

def read_words(*args: str) -> tuple[int, str, int]:
    before = len(prompts())
    rc, out = check(READER, *args)
    return rc, out, sum("印W の 0 行目" in p for p in prompts()[before:])

rc, out, n = read_words("--fixer", str(work / "fixer.py"))
assert rc == 0 and n == 0, (rc, n, out)   # 語の所だけの違いは読まない
rc, out, n = read_words("--fixer", str(work / "broken.py"))
assert rc == 0 and n == 1, (rc, n, out)   # fix_text が例外なら置き換えを当てずに読む(印STUCK は前の版にも在ったので止めない)
rc, out = check(READER, "--fixer", str(work / "missing.py"))
assert rc == 2 and "fix_text を読めない" in out, (rc, out)
(repo / "words.md").write_text(doc(("W", "新語 を使って書き足した 1 行目。\nノード を使う 2 行目。\n印STUCK は前から在る。\n")), encoding="utf-8")
git("commit", "-q", "-am", "reword")
rc, out, n = read_words("--fixer", str(work / "fixer.py"))
assert rc == 0 and n == 1, (rc, n, out)   # 語の所の外を変えた行は読む
for word in ("新語以外", "ABCDEFGHIJKLM"):   # 語の所でも、漢字・仮名を足した語と 13 字以上の語は書き換えに数える
    (repo / "words.md").write_text(doc(("W", "新語 を使う 1 行目。\n%s を使う 2 行目。\n印STUCK は前から在る。\n" % word)), encoding="utf-8")
    git("commit", "-q", "-am", "word " + word)
    rc, out, n = read_words("--fixer", str(work / "fixer.py"))
    assert rc == 0 and n == 1, (word, rc, n, out)

# 9) スキルのフォルダ(skills/<名前>/)の文書は、AI が先に読む物を依頼文の本文の印の手前に添える: 別ファイルには SKILL.md を前提として、
#    SKILL.md には指した先の中身でなく、パスで指した同じフォルダのファイルの名前だけ(a.md は references/a.md の一部でも指していない)。
#    スキルの外の文書と、SKILL.md の名前が大文字小文字まで合わないフォルダには添えない。同じブランチで SKILL.md だけを直しても、字の変わらない別ファイルは読み直さない(10)。手の read も同じ
before = len(prompts())
skill, near = repo / "pl/skills/s", repo / "pl/skills/lower"
(skill / "references").mkdir(parents=True)
near.mkdir(parents=True)
def lines(mark: str) -> str:
    return "".join("印%s の %d 行目。\n" % (mark, i) for i in range(40))
(skill / "SKILL.md").write_text("# スキル\n\n" + lines("SB") + "詳しくは [references/a.md](references/a.md) を読む。\n", encoding="utf-8")
(skill / "references/a.md").write_text("# 別ファイル\n\n" + lines("RA"), encoding="utf-8")
(skill / "references/b.md").write_text("# 指されない別ファイル\n\n" + lines("RB"), encoding="utf-8")
(skill / "a.md").write_text("# 同じ名前\n\n" + lines("SA"), encoding="utf-8")
(near / "skill.md").write_text("# 小文字\n\n" + lines("LO"), encoding="utf-8")
(near / "other.md").write_text("# 小文字の隣\n\n" + lines("LN"), encoding="utf-8")
(repo / "plain.md").write_text("# 外\n\n" + lines("PL"), encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "skill")
rc, out = check()
heads = {p.split("--- 本文 ---\n")[1].split("\n", 1)[0]: p.split("--- 本文 ---\n")[0] for p in prompts()[before:]}
assert rc == 0 and set(heads) == {"# スキル", "# 別ファイル", "# 指されない別ファイル", "# 同じ名前", "# 小文字", "# 小文字の隣", "# 外"}, (rc, list(heads), out)
for title in ("# 別ファイル", "# 指されない別ファイル", "# 同じ名前"):
    assert "--- 前提: SKILL.md ---\n# スキル" in heads[title] and "前提ここまで" in heads[title], (title, heads[title])
assert "(references/a.md)は、AI が本文の指す場面で" in heads["# スキル"] and "印RA" not in heads["# スキル"] and "--- 前提" not in heads["# スキル"], heads["# スキル"]
assert not any("補足: 本文は、AI が使う手順書" in heads[t] for t in ("# 小文字", "# 小文字の隣", "# 外")), heads["# 外"]
(skill / "SKILL.md").write_text("# スキル\n\n" + lines("SB") + "印SB2 を足した。詳しくは [references/a.md](references/a.md) を読む。\n", encoding="utf-8")
git("commit", "-q", "-am", "skill body")
before = len(prompts())
rc, out = check()
assert rc == 0 and sum("印SB2" in p for p in prompts()[before:]) == 1, (rc, out)   # SKILL.md だけ。字の変わらない別ファイルは前提が替わっても読み直さない(10)
before = len(prompts())
rc, out = bench.command("read", str(skill / "references/a.md"), cwd=repo, reader=READER)
assert rc == 0, (rc, out)
assert "--- 前提: SKILL.md ---" in prompts()[before], prompts()[before][:300]

# 10) 同じブランチで打ち直したら、前の回に読んだ版から変えたセクションだけを新しく読む(読むたびに直していない段落から別の詰まりが出て、
#     直しが収まらなかった)。前の回の詰まりは、字か前提が変わったら今の版の全体を渡してまだ詰まるかを問い、still なら止め、fixed なら通す。
#     字も前提も同じなら問わずに止める(問うたびに揺れで通りうる)。問えなければ前の回の詰まりを止めたままにし、次の回に問い直す。
#     ブランチに居ない HEAD は、HEAD から辿れて分かれ目から辿れないブランチが 1 本でその頭が HEAD と同じなら、そのブランチの前の回を使う。
#     別のブランチは前の回を持たないので、メインブランチとの分かれ目から読む
(repo / "inc.md").write_text(doc(("X", ""), ("Y", "印STUCK を足した。\n"), ("Z", "")), encoding="utf-8")
git("add", "inc.md")
git("commit", "-q", "-m", "inc")
rc, out = check()
assert rc == 1 and "inc.md — 詰まり: 印STUCK" in out, (rc, out)
before, rbefore = len(prompts()), len(prompts(".recheck"))
(repo / "inc.md").write_text(doc(("X", "印X2 を足した。\n"), ("Y", "印STUCK を足した。\n"), ("Z", "")), encoding="utf-8")
git("commit", "-q", "-am", "inc x")
rc, out = check()
got, rgot = prompts()[before:], prompts(".recheck")[rbefore:]
assert rc == 1 and "inc.md — 詰まり: 印STUCK" in out and len(got) == 1 and "印X2" in got[0] and "印Y の 0 行目" not in got[0], (rc, len(got), out)
assert len(rgot) == 1 and "1. 詰まり: 印STUCK の語が分からない" in rgot[0] and "印Z の 39 行目" in rgot[0], rgot   # 問う係には全体を渡す
rc, out = check()
assert rc == 1 and "inc.md — 詰まり: 印STUCK" in out and len(prompts(".recheck")) == rbefore + 1, (rc, out)   # 字が同じなら問い直さない
before = len(prompts())
(repo / "inc.md").write_text(doc(("X", "印X2 を足した。\n"), ("Y", "語の意味を書いた。\n"), ("Z", "")), encoding="utf-8")
git("commit", "-q", "-am", "inc y")
rc, out = check(READER.replace("v=fixed; ", "exit 1; "))
got = prompts()[before:]
assert rc == 1 and "inc.md — 詰まり: 印STUCK" in out and len(got) == 1 and "語の意味を書いた" in got[0] and "印X2" not in got[0], (rc, len(got), out)
rc, out = check()
assert rc == 0 and len(prompts()) == before + 1, (rc, len(prompts()) - before, out)   # 問い直して fixed。字が同じなので読み直さない
rc, out = check()
assert rc == 0 and "新しく読んだ 0 本" in out and len(prompts()) == before + 1, (rc, out)
(repo / "p").mkdir()
(repo / "p/CHANGELOG.md").write_text(doc(("V", "")), encoding="utf-8")
git("add", "p/CHANGELOG.md")
git("commit", "-q", "-m", "changelog")
rc, out = check()
assert rc == 0 and len(prompts()) == before + 2, (rc, len(prompts()) - before, out)
git("switch", "-q", "--detach")
rc, out = check()
assert rc == 0 and len(prompts()) == before + 2, (rc, len(prompts()) - before, out)   # ブランチの頭と同じ所に居るブランチに居ない HEAD は feat の前の回を使う
(repo / ".claude-plugin").mkdir()
(repo / ".claude-plugin/marketplace.json").write_text('{"metadata": {"version": "1"}}\n', encoding="utf-8")
(repo / "p/CHANGELOG.md").write_text((repo / "p/CHANGELOG.md").read_text(encoding="utf-8").replace("## セクションV", "## セクションV 1"), encoding="utf-8")
git("add", ".claude-plugin/marketplace.json", "p/CHANGELOG.md")
git("commit", "-q", "-m", "bump")
rc, out = check()
# 頭の 1 commit 先は、版上げに見える commit でも feat の前の回を使わず、分かれ目から読む(--land は版を上げる commit を足さなくなった。
# docs/adr/0078-plugin-version-is-commit-sha.md。前は feat の前の回を使う形を試していて、run 47609325835 で main の CI を赤にした)
assert rc == 0 and len(prompts()) > before + 2, (rc, len(prompts()) - before, out)
git("switch", "-q", "feat")
before = len(prompts())
rc, out = check()
assert rc == 0 and len(prompts()) == before, (rc, len(prompts()) - before, out)   # 前の回を使わない読みは feat の控えを書き換えない
# スキルの別ファイルの詰まりは、前提の SKILL.md を直せば、別ファイルを読み直さずに今の前提で問い直す
(skill / "references/c.md").write_text("# 詰まる別ファイル\n\n" + lines("RC") + "印STUCK を足した。\n", encoding="utf-8")
git("add", ".")
git("commit", "-q", "-m", "skill stuck")
rc, out = check()
assert rc == 1 and "references/c.md — 詰まり: 印STUCK" in out, (rc, out)
before, rbefore = len(prompts()), len(prompts(".recheck"))
(skill / "SKILL.md").write_text("# スキル\n\n" + lines("SB") + "印SB3 で語を説明した。詳しくは [references/a.md](references/a.md) を読む。\n", encoding="utf-8")
git("commit", "-q", "-am", "skill define")
rc, out = check()
rgot = prompts(".recheck")[rbefore:]
assert rc == 1 and not any("印RC" in p for p in prompts()[before:]) and len(rgot) == 1 and "印SB3" in rgot[0], (rc, len(rgot), out)
git("rm", "-q", str(skill / "references/c.md"))
git("commit", "-q", "-m", "drop c")
# 前の回の詰まりが「」で引いた文が前の版に在り、今の版から消えたら、問い直さずに外す(そのセクションは今回新しく読んだ)。問う係が still と答える版でも通る
(repo / "quote.md").write_text(doc(("Q", "印QUOTE の文。\n"), ("P", ""), ("R", ""), ("S", "印STUCK は前から在る。\n")), encoding="utf-8")
git("add", "quote.md")
git("commit", "-q", "-m", "quote")
rc, out = check()
assert rc == 1 and "quote.md — 詰まり: 「印QUOTE の文」" in out, (rc, out)
rbefore = len(prompts(".recheck"))
(repo / "quote.md").write_text(doc(("Q", "書き換えた文。\n"), ("P", ""), ("R", ""), ("S", "印STUCK は前から在る。\n")), encoding="utf-8")
git("commit", "-q", "-am", "quote fix")
rc, out = check()
assert rc == 0 and len(prompts(".recheck")) == rbefore, (rc, out)
git("rm", "-q", "quote.md")
git("commit", "-q", "-m", "drop quote")
# 写した文は答えの quotes で受ける。text が「」で引いただけの詰まり・本文に字のとおりに無い写し(言い換え)・4 字に満たない写しは、
# 消えたかを見分けず問い直す(問う係が still なら止める)。場合ごとにファイルを分け、前の場合の控えを持ち越さない
for mark, first in (("印QUOTEX", "印QUOTEX の文。"), ("印QUOTEP", "印QUOTEP の文。"), ("印QUOTES", "印QUOTES の文。印QS")):
    name = "q-%s.md" % mark[-1].lower()
    (repo / name).write_text(doc(("Q", first + "\n"), ("P", ""), ("R", ""), ("S", "印STUCK は前から在る。\n")), encoding="utf-8")
    git("add", name)
    git("commit", "-q", "-m", mark)
    rc, out = check()
    assert rc == 1 and "%s — 詰まり: 「%s の文」" % (name, mark) in out, (mark, rc, out)
    rbefore = len(prompts(".recheck"))
    (repo / name).write_text(doc(("Q", "書き換えた文。\n"), ("P", ""), ("R", ""), ("S", "印STUCK は前から在る。\n")), encoding="utf-8")
    git("commit", "-q", "-am", mark + " fix")
    rc, out = check()
    assert rc == 1 and any(mark in p for p in prompts(".recheck")[rbefore:]), (mark, rc, out)
    git("rm", "-q", name)
    git("commit", "-q", "-m", "drop " + mark)
# 別のブランチが全文を新しく読むのを見分けるため、先に feat で inc.md の字を変えて前の回を進めておく。上のブランチに居ない HEAD の回が
# 分かれ目から今の inc.md の全文を読んで覚えたので、字を変えないと別のブランチの読みは覚えた判定になり、依頼文が増えない
# (run 47614396467 で main の CI を赤にした)
(repo / "inc.md").write_text(doc(("X", "印X3 を足した。\n"), ("Y", "語の意味を書いた。\n"), ("Z", "")), encoding="utf-8")
git("commit", "-q", "-am", "inc x3")
before = len(prompts())
rc, out = check()
assert rc == 0 and not any("印Z の 39 行目" in p for p in prompts()[before:]), (rc, out)   # feat は前の回から変えたセクションだけを読む
before = len(prompts())
git("switch", "-q", "-c", "other")
rc, out = check()
assert rc == 0 and any("印X3" in p and "印X の 0 行目" in p and "印Z の 39 行目" in p for p in prompts()[before:]), (rc, out)

# 11) メインブランチに前に在った版と同じ字へ戻した文書は、その字に詰まりが在っても読まずに通す(前にメインブランチに在った文で、ブランチが書いた文ではない。
#     git revert で戻した文が、書き換えとして読まれて止まった)。消した文書を戻したときも同じ。戻しに新しい文を混ぜた文書・作業ツリーだけに
#     書き足しの在る文書・ほかのブランチにだけ在った版は、今までどおり読む。--land が渡した commit(WORKS_LAND_TIP)でも、その commit の字で決める
FIRST, SECOND = doc(("H", "印STUCK は前の版の文。\n"), ("I", "")), doc(("H", "書き直した文。\n"), ("I", ""))
git("switch", "-q", "main")
for text in (FIRST, SECOND):
    for name in ("back.md", "gone.md"):
        (repo / name).write_text(text, encoding="utf-8")
    git("add", "back.md", "gone.md")
    git("commit", "-q", "-m", "back")
git("rm", "-q", "gone.md")
git("commit", "-q", "-m", "gone")
git("update-ref", "refs/remotes/origin/main", "HEAD")

def reverted(branch: str, back: str) -> tuple[int, str, int]:
    """main から切った branch で back.md を back に、消した gone.md を最初の版に戻し、(終わりの値, 出力, 読んだ文書の数)を返す。"""
    git("switch", "-q", "-c", branch, "main")
    (repo / "back.md").write_text(back, encoding="utf-8")
    (repo / "gone.md").write_text(FIRST, encoding="utf-8")
    git("add", "back.md", "gone.md")
    git("commit", "-q", "-m", "revert")
    before = len(prompts())
    rc, out = check()
    return rc, out, len(prompts()) - before

rc, out, n = reverted("undo", FIRST)
assert rc == 0 and n == 0 and "back.md" not in out, (rc, n, out)
tip = git("rev-parse", "HEAD")
(repo / "back.md").write_text(FIRST + "印STUCK を作業ツリーだけに足した。\n", encoding="utf-8")
rc, out = check()
assert rc == 1 and "back.md" in out, (rc, out)
git("commit", "-q", "-am", "after the tip")
before = len(prompts())
rc, out = bench.command("branch-check", cwd=repo, reader=READER, WORKS_LAND_TIP=tip, WORKS_LAND_KEY="undo batch", WORKS_LAND_BRANCH="undo")
assert rc == 0 and len(prompts()) == before, (rc, out)
rc, out, n = reverted("undo-and-more", FIRST.replace("印I の 0 行目。", "印I の 0 行目。印STUCK を新しく足した。"))
assert rc == 1 and n == 1 and "back.md" in out and "gone.md" not in out, (rc, n, out)   # 戻しただけの gone.md は読まない
git("switch", "-q", "main")
git("switch", "-q", "-c", "borrow")
git("checkout", "-q", "undo-and-more", "--", "back.md")   # main に入ったことの無い版
git("commit", "-q", "-m", "borrow")
rc, out = check()
assert rc == 1 and "back.md" in out, (rc, out)
print("DOCS_BRANCH_OK")
