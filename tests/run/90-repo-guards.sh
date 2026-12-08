# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- リポジトリ全体の照合: 写しの同一性・語と値の決まり・push の前のフック・認証の部品・検証器の順・--land のゲート・done-guard・removed-tests ----
# **プラグインに写した本文は、バイトまで同一であること。** プラグインは 1 つずつ配られ、インストール後の
# 実体は自分のサブディレクトリだけになる(実測 2026-09-15: `~/.claude/plugins/cache/raiki61/gates/<版>/` に
# 在るのは `hooks/ README.md skills/` だけで、リポジトリの他の場所は無い)。だから共有の本文——今は
# 認証の段(claude_auth.py)——は**実行時に共有できず、写して配るしかない**。写しは黙って割れるので機械で縛る。
# **確かめる口と配る口は同じ 1 本**（scripts/shared-copies.py --sync で配る）——チェックをここに写すと、
# 直す側と見る側が別々に古くなる。走査対象は印から導く（名前を手で並べない）。
expect_output 0 "SHARED_COPIES_OK" "プラグインへ写した共有の本文(認証の段)が、写し先を持ちバイト単位で同一" \
    "$PY_BIN" "$ROOT/scripts/shared-copies.py"
# 割れたときの案内が、並びの頭の写しを配る元に名指ししない（頭が古い写しだと、直した 1 本をそれで上書きさせた）
expect_output 0 "SHARED_SPLIT_HINT_OK" "写しが割れたときの案内が、古い写しを配る元に名指しせず、中身の同じ組を出す" \
    "$PY_BIN" - "$ROOT/scripts/shared-copies.py" "$WORK/shared-split" <<'PY'
import contextlib, importlib.util, io, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
spec = importlib.util.spec_from_file_location("shared_copies", sys.argv[1])
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
root = pathlib.Path(sys.argv[2]); sc.ROOT = root
ps = []
for d, body in (("a", b"old"), ("b", b"old"), ("c", b"new")):
    (root / d).mkdir(parents=True); (root / d / "x.py").write_bytes(body); ps.append(root / d / "x.py")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    rc = sc.check({"x.py": ps})
got = out.getvalue().replace("\\", "/")   # Windows はパスを \ で区切る
assert rc == 1, rc
assert "--sync a/x.py" not in got, got
assert "c/x.py / a/x.py・b/x.py" in got and "--sync <直した 1 本>" in got, got
print("SHARED_SPLIT_HINT_OK")
PY
# 印は ASCII の行 `shared-copy: <正本の path>`（語の直しで書き換わらない）。行の全体が印の形の行だけを数え（本文で触れた説明は
# 数えない）、.md は frontmatter の中だけを見て（.py・.sh・.js・.mjs は本文のどこでも）、CRLF で checkout したローカルの cloneでも読む。正本が無い・正本に自分を名指す印が無い・works の台帳の写しに印が在るは赤
expect_output 0 "SHARED_MARK_OK" "写しの印が行の全体の ASCII の行だけで、正本が無い・正本に印が無い・works の台帳の写しに印が在るを赤にする" \
    "$PY_BIN" - "$ROOT/scripts/shared-copies.py" "$WORK/shared-mark" <<'PY'
import importlib.util, pathlib, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
spec = importlib.util.spec_from_file_location("shared_copies", sys.argv[1])
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
root = pathlib.Path(sys.argv[2]); root.mkdir(parents=True); sc.ROOT = root
def put(name, body):
    f = root / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(body.encode()); return f
assert sc.marked(put("a/x.py", '"""doc\nshared-copy: a/x.py\n"""\n')) == ["a/x.py"]
assert sc.marked(put("b/x.py", "# shared-copy: a/x.py\r\nx = 1\r\n")) == ["a/x.py"]
assert sc.marked(put("c/y.py", "# 印は `shared-copy: a/x.py` の形\n")) == []
assert sc.marked(put("d/r.md", "---\nname: r\n# shared-copy: d/r.md\n---\n")) == ["d/r.md"]
assert sc.marked(put("e/r.md", "---\nname: r\n---\nshared-copy: d/r.md\n")) == []
ok = {"a/x.py": [root / "a/x.py", root / "b/x.py"]}
assert sc.canon_problems(ok) == [], sc.canon_problems(ok)
gone = sc.canon_problems({"z/x.py": [root / "b/x.py"]})
assert len(gone) == 1 and "正本のファイルが無い" in gone[0], gone
unmarked = sc.canon_problems({"c/y.py": [root / "b/x.py"]})
assert len(unmarked) == 1 and "自分を名指す印が無い" in unmarked[0], unmarked
# works の台帳（COPIED_FROM*）に載る写しは commit を固めて works の試験が見るので、印を持てば組に入れずに赤（説明と手直しの行は写しでない）
put("works/.shared/core/COPIED_FROM.p", "abc1234  写しの元\n# 説明の行\n! {}\nagents/r.md  d/r.md  # 注\n")
assert sc.pinned() == {root / "works/.shared/core/agents/r.md"}, sc.pinned()
put("works/.shared/core/agents/r.md", "---\nname: r\n# shared-copy: d/r.md\n---\n")
# 汚れの照合（code-dirt.sh）が写しとして重なりから外すコード（.sh・.js など）も、同じかを確かめる組に入れる
put("f/p.sh", "#!/bin/sh\n# shared-copy: f/p.sh\n")
put("g/p.sh", "# shared-copy: f/p.sh\n")
subprocess.run(["git", "init", "-q", str(root)], check=True)
gs, bad = sc.groups()
assert sorted(str(p.relative_to(root)).replace("\\", "/") for p in gs["f/p.sh"]) == ["f/p.sh", "g/p.sh"], gs
assert [str(p.relative_to(root)).replace("\\", "/") for p, _ in bad] == ["works/.shared/core/agents/r.md"], bad
assert "COPIED_FROM" in bad[0][1] and root / "works/.shared/core/agents/r.md" not in gs.get("d/r.md", []), (gs, bad)
print("SHARED_MARK_OK")
PY
# 写し（正本でない、印を持つファイル）は vendor/ の下に置く（docs/standards/shared-libraries.md の決まり 5）。外に在って一覧
# OUTSIDE_VENDOR に無い写しと、一覧に在るのにもう外の写しでない（移した・消した）項目は赤で、works/ の下の写しと正本は見ない。
# __init__.py の在る正本のフォルダは、写しを 1 つでも持つ写しのフォルダが印を持つ正本の全部を写していないと赤
expect_output 0 "SHARED_PLACE_OK" "vendor/ の外の写しと古い一覧、パッケージの一部だけを写した写しのフォルダを赤にし、works/ の下の写しは見ない" \
    "$PY_BIN" - "$ROOT/scripts/shared-copies.py" "$WORK/shared-place" <<'PY'
import importlib.util, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
spec = importlib.util.spec_from_file_location("shared_copies", sys.argv[1])
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
root = pathlib.Path(sys.argv[2]); root.mkdir(parents=True); sc.ROOT = root
def put(name):
    f = root / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_text("x = 1\n"); return f
def paths(*names):
    return [root / n for n in names]
def ng(lines):
    return sorted(l.split(":")[0].replace("\\", "/") for l in lines)
# 置き場: 外に在り一覧に無い写し（p/lib/stray.py）と、一覧に在るが vendor/ へ移した（p/vendor/moved.py）・消した（p/lib/gone.py）
# 項目が赤。一覧に在る外の写し・vendor/ の下の写し・works/ の下の写し・正本は赤にならない
sc.OUTSIDE_VENDOR = ("p/lib/listed.py", "p/vendor/moved.py", "p/lib/gone.py")
# 似た名前のフォルダ（p/vendored/）と、頭が works で始まるだけの別のフォルダ（works-dispatch/）の写しも外の写しとして赤
gs = {"c/a.py": paths("c/a.py", "p/vendor/a.py", "p/lib/stray.py", "works/.shared/core/a.py", "p/vendored/a.py",
                      "works-dispatch/lib/a.py"),
      "c/listed.py": paths("c/listed.py", "p/lib/listed.py"),
      "c/moved.py": paths("c/moved.py", "p/vendor/moved.py")}
got = sc.place_problems(gs)
assert ng(got) == ["NG p/lib/gone.py", "NG p/lib/stray.py", "NG p/vendor/moved.py", "NG p/vendored/a.py",
                  "NG works-dispatch/lib/a.py"], got
assert sum("一覧から消せ" in l for l in got) == 2 and "vendor/ へ移せ" in next(l for l in got if "stray" in l), got
sc.OUTSIDE_VENDOR = ("p/lib/listed.py",)
gs["c/a.py"] = paths("c/a.py", "p/vendor/a.py", "works/x/a.py")
assert sc.place_problems(gs) == [], sc.place_problems(gs)
# パッケージ: lib/pkg（__init__.py が在る）の印を持つ正本 a.py・b.py のうち、y/vendor/pkg が a.py だけを写していれば赤。
# b.py の組は x/vendor/pkg の写しで 2 つ在り、組ごとの揃いの検査（check）は通ってしまう形。y にも b.py を写せば通る
for n in ("lib/pkg/__init__.py", "lib/pkg/a.py", "lib/pkg/b.py", "solo/a.py", "solo/b.py"):
    put(n)
part = {"lib/pkg/a.py": paths("lib/pkg/a.py", "x/vendor/pkg/a.py", "y/vendor/pkg/a.py"),
        "lib/pkg/b.py": paths("lib/pkg/b.py", "x/vendor/pkg/b.py")}
got = sc.package_problems(part)
assert ng(got) == ["NG y/vendor/pkg"] and "無い写し: b.py" in got[0], got
part["lib/pkg/b.py"].append(root / "y/vendor/pkg/b.py")
assert sc.package_problems(part) == [], sc.package_problems(part)
# __init__.py の無い正本のフォルダ（solo/）は、一部だけを写しても赤にしない
assert sc.package_problems({"solo/a.py": paths("solo/a.py", "z/vendor/a.py"), "solo/b.py": paths("solo/b.py", "w/vendor/b.py")}) == []
print("SHARED_PLACE_OK")
PY
# **リポジトリの文の、IT の定着語でない言い方の件数が、ファイルごとに基準どおりであること。** 見る口は scripts/terms.py の 1 本
# （基準は scripts/terms-baseline.json）。--land のゲート（会社の形 .claude/company.toml の [land] の check）でも回すが、main は
# GitHub で保護しておらず、--land を通さずに手で push する道もある（docs/releasing.md）ので、main に入った後の CI でも同じ口で見る
expect_output 0 "TERMS_OK" "リポジトリの文の IT の定着語でない言い方の件数が、ファイルごとに基準（scripts/terms-baseline.json）と同じ" \
    "$PY_BIN" "$ROOT/scripts/terms.py"
# 語の検査（scripts/terms.py）が、人に見せる画面のひな形（.html。attention/templates/ の catchup.html・reflect.html）も見ること。
# ツールの出力の文も定着語で書く決まり（ルートの CLAUDE.md の「会話」）に入るので、拡張子の一覧から落ちると黙って見なくなる
expect_output 0 "TERMS_HTML_OK" "語の検査（scripts/terms.py）が、画面のひな形の .html も見る" \
    "$PY_BIN" -c 'import importlib.util, sys
s = importlib.util.spec_from_file_location("t", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
print("TERMS_HTML_OK" if "attention/templates/catchup.html" in m.targets() else "見ない: attention/templates/catchup.html")' "$ROOT/scripts/terms.py"
# **機械が読む値の標準の決まり 3（日本語の定数で比べる所）の数が、ファイルごとに基準どおりであること。** 決まり 4（訳を書かずに
# 例外を握りつぶす except）は ruff の S110・S112 に任せた（scripts/code-dirt.sh が 1 件でも赤にする）。数え方は docs/standards/machine-readable-values.md の「守らせ方」で、見る口は tests/value-rules.py の 1 本
# （基準は tests/value-rules-baseline.json。増えたら赤、減ったら --update で基準を書き直させる。terms.py と同じ形）
expect_output 0 "VALUE_RULES_OK" "決まり 3 の数が、ファイルごとに基準（tests/value-rules-baseline.json）と同じ" \
    "$PY_BIN" "$ROOT/tests/value-rules.py"
# 数え方の腕: 数える形（比べる式の左右・右のタプルの中・startswith と endswith・re の関数の 1 つ目・連なりの比べる式で 1 度）と、
# 数えない形（f-string・re の 2 つ目の引数・is の比べ）を、書いた通りに数えるか
expect_output 0 "VALUE_RULES_ARMS_OK" "決まり 3 の数え方が、標準の「守らせ方」の数える形と数えない形の通り" \
    "$PY_BIN" - "$ROOT" <<'PYVR'
import importlib.util, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
spec = importlib.util.spec_from_file_location("value_rules", pathlib.Path(sys.argv[1]) / "tests" / "value-rules.py")
vr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vr)
src = """import re
x = "a"
if x == "日本": pass
if x in ("あ", "b", "イ"): pass
if "漢" in x: pass
if x != f"日{x}": pass
x.startswith(("（", "a"))
x.endswith("。")
re.search("詰まり", x); re.sub(r"a", "日", x)
try: pass
except OSError: pass
try: pass
except OSError: pass  # 訳
for _ in ():
    try: pass
    except OSError:
        continue  # 訳
try: pass
except ValueError:
    y = 1
    pass
"日" == x == "本"
if x is "日": pass
import re as _re
from re import compile as rc_
_re.search("詰まり", x)
rc_("日")
re.match(pattern="日", string=x)
x == "\U0002000b"
x == "日" == x
"""
got = vr.hits(src)
# 26〜28 行は re の別名・from import の名前・pattern= の名前つき、29 行は拡張 B の漢字、30 行は連なりの真ん中の定数（1 度だけ）
want = [3, 4, 4, 5, 7, 8, 9, 22, 22, 26, 27, 28, 29, 30]
assert got == want, f"数え方が標準と違う: {got}（期待 {want}）"
try:
    vr.hits("def (:\n")
except SyntaxError:
    pass   # 構文木にできない物は counts() が「読めない」と赤にする（ここは投げることだけを見る）
else:
    raise AssertionError("構文木にできない本文を数えた")
print("VALUE_RULES_ARMS_OK")
PYVR
# **試験のファイル（test_*.py）を持つフォルダは、どれも CI が回す。** 各フォルダの試験は台本（tests/run.sh と tests/run/ の部品）か
# .github/workflows/test.yml に 1 本ずつ手で書いて回すので、新しいプラグインの試験を書き足し忘れると、CI は黙って回さない。
# 置き場の集合から、台本と workflow が回す形（`unittest discover -s "$ROOT/<フォルダ>"`・`pytest <フォルダ>`・`"$ROOT/<フォルダ>/<台本>.py"`
# の起動）で名指すフォルダを引き、残りを赤にする（30-manifests-docs.sh の「plugin.json を持つのに marketplace.json の plugins に無い
# フォルダ」と同じ形）。説明の文・コメントの名指しは回したことにしない。works/ は自分の job（test.yml の works）が丸ごと回すので除く。
# 台本が置き場を全部 discover する形にしないのは、フォルダごとに起動の仕方（works-dispatch は tests/parallel.py で並べる）と、変わった
# ファイルで見送る範囲（scope）と説明が違うから
expect_output 0 "TEST_DIRS_RUN_OK" "試験のファイルを持つフォルダは、どれも台本か workflow が名指して回す" \
    "$PY_BIN" - "$ROOT" <<'PYTD'
import pathlib, re, subprocess, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, encoding="utf-8",
                         check=True).stdout.split("\0")
dirs = sorted({p.rsplit("/", 1)[0] for p in tracked
               if re.search(r"(^|/)test_[^/]*\.py$", p) and "/" in p and not p.startswith("works/")})
runners = [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh")), root / ".github/workflows/test.yml"]
code = "\n".join(line for f in runners for line in f.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
def named(d, text):
    """フォルダ d を回す起動の形が text に在るか（unittest discover -s "$ROOT/d"・pytest d・"$ROOT/d/<台本>.py"）"""
    q = re.escape(d)
    return re.search(r'discover\s+-s\s+"?\$ROOT/' + q + r'"?(?![\w./-])|\bpytest\s+' + q + r'(?![\w./-])|"\$ROOT/' + q + r'/[\w.-]+\.py"',
                     text) is not None
assert named("a/tests", 'unittest discover -s "$ROOT/a/tests"') and named("tests/py", "python -m pytest tests/py || rc") \
    and named("a/tests", '"$PY_BIN" -B "$ROOT/a/tests/parallel.py"'), "回す形の名指しを拾わない"
assert not named("a/tests", 'discover -s "$ROOT/x/a/tests"') and not named("a/tests", 'discover -s "$ROOT/a/tests2"') \
    and not named("a/tests", 'expect_output 0 "OK" "a/tests の試験"') and not named("a/tests", "echo a/tests"), \
    "回さない名指し（ほかのフォルダの途中・説明の文）を回したことにする"
assert len(dirs) >= 3, f"試験のファイルを持つフォルダを {len(dirs)} 個しか拾えていない（git ls-files の結果が壊れている）: {dirs}"
miss = [d for d in dirs if not named(d, code)]
assert not miss, (f"試験のファイルを持つのに、どの台本と workflow も回さないフォルダ: {miss}（tests/run/ の部品に "
                  "unittest discover などの検査を足す）")
print("TEST_DIRS_RUN_OK")
PYTD
# **main への push の前のフック（.githooks/pre-push）が、軽い検査（scripts/light-check.sh）の赤の commit を main へ入れないこと。**
# --land を通さない急ぎの直接の push で、語の検査に落ちる commit が main に入り、ほかの --land が全部落ちた（2026-10-20、タスク 2ee37b）。
# 検査の本物は数十秒かかるので、ここでは light-check.sh を「BAD というファイルが在れば赤」の代役に替えて、フックの振る舞いだけを見る:
# 緑は通す・赤は止める・main 以外のブランチは見ない・緑の印の在る tree は回し直さない・今の作業ツリーでない commit も一時の worktree で
# 見る（緑も赤も）・linked worktree から打った push でも、push する commit の中身を見る（フックに渡る GIT_DIR に引かれない）
expect_output 0 "PRE_PUSH_OK" "main への push の前のフックが、軽い検査の赤の commit を main へ入れない" \
    bash -s -- "$ROOT" <<'PREPUSH'
set -u
root=$1; t=$(mktemp -d); cd "$t" || exit 1
git init -q --bare remote.git && git init -q work && cd work || exit 1
git config user.email t@example.com; git config user.name t; git config core.hooksPath .githooks; git config core.autocrlf false
git checkout -q -b main
mkdir -p .githooks scripts && cp "$root/.githooks/pre-push" .githooks/ && echo '* text eol=lf' > .gitattributes
cat > scripts/light-check.sh <<'STUB'
cd "$(dirname "$0")/.." || exit 1
echo x >> "$(git rev-parse --path-format=absolute --git-common-dir)/ran"
git ls-files --error-unmatch scripts/light-check.sh >/dev/null 2>&1 || { echo "代役の検査: 自分が index に無い"; exit 1; }
[ -z "$(git ls-files BAD)" ] || { echo "代役の検査: 赤"; exit 1; }
mark="$(git rev-parse --path-format=absolute --git-common-dir)/light-check-ok"
mkdir -p "$mark" && : > "$mark/$(git rev-parse 'HEAD^{tree}')"
STUB
git add -A && git commit -qm good && git remote add origin ../remote.git
ran() { wc -l < "$t/work/.git/ran" | tr -d ' '; }
git push -q origin main 2>/dev/null || { echo "緑の commit を止めた"; exit 1; }
git commit -q --allow-empty -m same-tree
git push -q origin main 2>/dev/null || { echo "緑の印の在る tree を止めた"; exit 1; }
[ "$(ran)" = 1 ] || { echo "緑の印の在る tree で検査を回し直した（回った数 $(ran)）"; exit 1; }
touch BAD && git add BAD && git commit -qm bad
git push -q origin main 2>/dev/null && { echo "赤の commit が main に入った"; exit 1; }
git push -q origin HEAD:refs/heads/side 2>/dev/null || { echo "main 以外のブランチへの push を止めた"; exit 1; }
bad=$(git rev-parse HEAD); git checkout -q HEAD~1
git push -q origin "$bad:refs/heads/main" 2>/dev/null && { echo "作業ツリーでない赤の commit が main に入った"; exit 1; }
echo y > ok && git add ok && git commit -qm good2 && good=$(git rev-parse HEAD) && git checkout -q HEAD~1
before=$(ran)
git push -q origin "$good:refs/heads/main" 2>/dev/null || { echo "作業ツリーでない緑の commit を止めた"; exit 1; }
[ "$(ran)" = $((before + 1)) ] || { echo "作業ツリーでない commit で検査が回らなかった"; exit 1; }
git worktree add -q "$t/linked" "$good" && cd "$t/linked" || exit 1
echo z > z && git add z && git commit -qm good3 && fixed=$(git rev-parse HEAD) && git checkout -q "$bad"
git push -q origin "$fixed:refs/heads/main" 2>/dev/null || { echo "linked worktree から打った緑の commit を止めた（push を打った worktree の index を見た）"; exit 1; }
[ "$(git -C "$t/remote.git" rev-parse main)" = "$fixed" ] || { echo "origin の main が緑の commit でない"; exit 1; }
cd / && rm -rf "$t"
echo PRE_PUSH_OK
PREPUSH
# 共有の認証の部品のうち、アカウントの OAuth トークンを探す口（account_token）と、トークンの期限の近さ・認証の失敗の形の見分け。Keychain と資格情報のファイルは偽物
expect_output 0 "OK" "共有の認証の部品: アカウントのトークンを、作った項目・Claude Code の項目・資格情報のファイルの順に探す。期限の近さと認証の失敗の形を見分ける" \
    "$PY_BIN" -B "$ROOT/tests/claude-auth-suite.py"

# **検証器の同型部分は、順序まで揃っていること。** 検証器は 1 本ずつ配る前提で共有モジュールを持たないので
# `_rows`（表の組み立て）と `fail`（exit 2 で落とす口）が各本に写される。**写しは中身でなく順序で割れた**
# ——`_rows` は import 時に呼ばれるので `fail` が後ろに在ると、属性の書き忘れが NameError → 未処理例外の
# exit 1 になり、`_rows` の docstring が名乗る当の壊れ方になる（実測 2026-09-14: research 側だけ exit 1、
# review 側は exit 2）。注記は赤くならないので順序を機械で縛る。
cat > "$WORK/validator-order.py" <<'VORDER'
import ast, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
# **同型部分は record_common.py に寄せた**（2026-09-15）。順序の不変条件はそこに 1 回だけ在るので、
# 走査は scripts/*.py 全部から導く——検証器側に写しが戻ってきた周も、このチェックが拾う。
vals = sorted((root / "convergence-loops/scripts").glob("*.py"))
if not vals:
    print("NG 検証器が 1 本も無い（走査の母数が 0）")
    sys.exit(1)
checked = 0
bad = 0
outside = []  # **母数と当たりの差は理由つきで印字する**——差が見えないと狭さが緑のまま残る
for v in vals:
    # **Python の構造は ast で見る。** 行頭の正規表現（`^def fail\(`）では、条件つきの定義や
    # class の中の定義を見落とし、文字列・コメントの中の綴りを拾う。位置も lineno で直に取れる
    tree = ast.parse(v.read_text(encoding="utf-8"))
    at = {n.name: n.lineno for n in tree.body
          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if "_rows" not in at:
        outside.append(v.stem)  # _rows を持たない検証器はこの不変条件の外
        continue
    checked += 1
    if "fail" not in at:
        print(f"NG {v.relative_to(root)}: _rows が在るのに fail が無い（表の組み立ての失敗を exit 2 で落とせない）")
        bad = 1
    elif at["fail"] > at["_rows"]:
        print(f"NG {v.relative_to(root)}: fail（{at['fail']} 行目）が "
              f"_rows（{at['_rows']} 行目）より後ろ——_rows は import 時に呼ばれるので、"
              "属性の書き忘れが NameError の exit 1 になり、記録の不正（exit 2）と区別が付かない")
        bad = 1
if bad:
    sys.exit(1)
if not checked:
    print("NG _rows を持つ検証器が 1 本も無い（走査が空回り——このチェックは何も測っていない）")
    sys.exit(1)
print(f"VALIDATOR_ORDER_OK（検証器 {len(vals)} 本のうち _rows を持つ {checked} 本を突合"
      f"／対象外 {len(outside)} 本={outside}: 表の組み立てを持たない）")
VORDER
# 説明文に ` を書くな——ここはシェルの二重引用符の中なので、`fail` がコマンド置換として**実行される**
# （実測 2026-09-14: 説明が「検証器の  が  より前に在る」と穴あきで出て、stderr に `fail: command not found`
# と `_rows: command not found` の 2 行が出た。検査自体は緑のままなので、印字を読まないと気づかない）
expect_output 0 "VALIDATOR_ORDER_OK" "検証器の fail() が _rows() より前に在る（表の組み立ての失敗が exit 2 で落ちる）" \
    "$PY_BIN" "$WORK/validator-order.py" "$ROOT"

# メインブランチに入れるゲートの照合（tests/land-check.py）: 一覧（tests/land-known-red.txt）に無い赤・一覧に在るのに緑・「 — 」の無い赤の行・
# 件数の食い違い・最後の行の無い終わり・赤の行の無い失敗で止め、一覧に在る赤と、走らなかった一覧の検査では止めない。一覧の名前は今の tests/run.sh の検査の名前に在る
expect_output 0 "LAND_CHECK_OK" "メインブランチに入れるゲートが、一覧に無い赤と一覧の古い行で止め、一覧に在る赤では止めず、止めた赤の中で落ちたテストの名前を出す" \
    "$PY_BIN" - "$ROOT" <<'PY'
import importlib.util, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("land_check", root / "tests/land-check.py")
lc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lc)
known = ["甲の検査", "乙の検査"]
red = lambda n: "  FAIL %s — exit 0 を期待したが 1（出力は下の行）\n" % n
ok = lambda n: "  ok   %s\n" % n
done_red, done_green = "\n9 件のうち失敗あり\n", "\n9 件すべて緑\n"
# 名前: (出力, 終わりの値, 止める理由に含む文字列。None は止めない)
cases = {
    "known red only": (red("甲の検査") + ok("丙の検査") + done_red, 1, None),
    "new red": (red("甲の検査") + red("丁の検査") + done_red, 1, "一覧に無い赤: 丁の検査"),
    "known healed": (ok("甲の検査") + ok("乙の検査") + done_green, 0, "一覧に在るのに緑: 甲の検査"),
    "known not run": (red("甲の検査") + done_red, 1, None),
    "known skipped is not healed": (red("甲の検査") + "  ok   乙の検査 # SKIP fifo: 理由\n" + done_red, 1, None),
    "red line without dash": (red("甲の検査") + "  FAIL 壊した記録を作れない\n" + done_red, 1, "「 — 」の無い赤の行が 1 行"),
    "early exit": (red("甲の検査") + "tests/run.sh が最後の行まで走らずに終わりの値 0 で抜けた\n", 2, "最後の行を出さずに"),
    "died after known red": (red("甲の検査") + "tests/run.sh: line 9: X: unbound variable\n", 1, "最後の行を出さずに"),
    "crashed": ("bash: 何か: command not found\n", 2, "最後の行を出さずに"),
    "failed without red line": (done_red, 1, "赤の行を出さずに"),
    "green": (done_green, 0, None),
}
for name, (out, rc, want) in cases.items():
    stop, _ = lc.judge(out, rc, known if name != "green" else [])
    if want is None:
        assert not stop, (name, stop)
    else:
        assert any(want in s for s in stop), (name, want, stop)
assert lc.known_red("# 注\n\n甲\n  # 注\n乙\n") == ["甲", "乙"]
# tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、部品まで読む（検査の名前と scope の宣言は部品に在る）
run = "\n".join(p.read_text(encoding="utf-8") for p in [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))])
listed = lc.known_red((root / "tests/land-known-red.txt").read_text(encoding="utf-8"))
gone = [n for n in listed if '"%s"' % n not in run]
assert not gone, "一覧の名前が tests/run.sh の検査の名前に無い（改名したら一覧も直す）: %s" % gone
# 照合が読む行の形は、tests/run.sh が今出す形と同じ（expect_output の赤と緑の行・最後の行）
for shape in ('echo "  FAIL $desc — ', 'echo "  ok   $desc"', 'echo "$ran 件すべて緑', 'echo "$ran 件のうち失敗あり"'):
    assert shape in run, "tests/run.sh の出力の形が tests/land-check.py の読む形と違う: %s" % shape
# 変わったプラグインは、変わったファイルの頭のディレクトリのプラグインと、それに依存するプラグイン（依存の依存も）。tests/run.sh が変われば全部
g = {"tiers": [], "works-dispatch": ["tiers", "pr-review-toolkit"], "convergence-loops": [], "graphloops": ["convergence-loops"],
     "works": ["graphloops"], "gates": []}
assert lc.affected(["works-dispatch/a.py", "docs/b.md"], g) == {"works-dispatch"}
assert lc.affected(["tiers/a.py"], g) == {"tiers", "works-dispatch"}
assert lc.affected(["convergence-loops/a.md"], g) == {"convergence-loops", "graphloops", "works"}
assert lc.affected(["docs/a.md", "README.md", "scripts/x.py"], g) == set()
assert lc.affected(["gates/a.py", "tests/run.sh"], g) is None
assert lc.affected(["tests/run/10-x.sh"], g) is None, "tests/run.sh が読む部品（tests/run/）が変わった回に全部を回さない"
assert lc.affected(["tests/run-other.sh"], g) == set(), "tests/run/ の外のファイルで全部を回した"
assert lc.affected(["gone/x.py"], {"a": ["gone"], "b": []}) == {"a"}, "消したプラグインに依存するプラグインを足していない"
assert "tiers" in lc.plugins(root)["works-dispatch"], "plugin.json の dependencies を読めていない: %s" % lc.plugins(root)
# scope の宣言の語は、在るプラグインか、在るファイルのパスの頭（打ち間違えた語の検査は、--land で毎回見送られて赤を見落とす）
bad = [w for line in run.splitlines() if line.startswith("scope ") for w in line.split()[1:]
       if not ((root / w).is_dir() and (root / w / ".claude-plugin" / "plugin.json").exists() if "/" not in w and "." not in w
               else any(root.glob(w + "*")))]
assert not bad, "scope の宣言に、在るプラグインでもパスの頭でもない語: %s" % bad
# tests/run.sh が出す見送りの印と、照合が数える印が同じ
assert lc.SCOPE_SKIP.strip(" #") in run.replace("$SKIP_MARK", " # SKIP"), "tests/run.sh の見送りの印が tests/land-check.py の SCOPE_SKIP と違う"
# 止めた赤の中で落ちたテストの名前（unittest の 3.11 からの形と前の形・works-dispatch の parallel.py の形・pytest の要約・中の台本の赤の行）を拾い、無ければ NG の行か最後の Error の行を出す
red = ("  ok   甲\n  FAIL 乙 — exit 0 を期待したが 1（出力は下の行）\nFAIL: test_a (works-dispatch.dispatch.tests.test_land.Queue.test_a)\n"
       "ERROR: test_b (test_land.Queue)\nFAIL: works-dispatch.dispatch.tests.test_tree.Tree.test_d\nFAILED t/test_c.py::test_c - x\n    FAIL 中の台本 — y\n  FAIL 丙 — z（出力は下の行）\n"
       "Traceback (most recent call last):\nAssertionError: 形が違う\n2 件のうち失敗あり\n")
assert lc.inner_fails(red, "乙") == ["works-dispatch.dispatch.tests.test_land.Queue.test_a", "test_land.Queue.test_b", "works-dispatch.dispatch.tests.test_tree.Tree.test_d", "t/test_c.py::test_c", "中の台本"], lc.inner_fails(red, "乙")
assert lc.inner_fails(red, "丙") == ["AssertionError: 形が違う"], lc.inner_fails(red, "丙")
ng = "  FAIL 戊 — x\nNG CHUNK（a.py）が FORMS にも無い\nTraceback (most recent call last):\nAssertionError: 1 件\n"
assert lc.inner_fails(ng, "戊") == ["NG CHUNK（a.py）が FORMS にも無い"], lc.inner_fails(ng, "戊")
# どの形の赤の行も無い（台本の訳の行だけを出す検査。SKIPS_UNIQUE など）ときは、捕った出力の頭の 2 行を出す
plain = "  FAIL 己 — x（出力は下の行）\n\n二重に数えた見送り:\n甲 # SKIP a\n乙 # SKIP b\n  ok   庚\n"
assert lc.inner_fails(plain, "己") == ["二重に数えた見送り:", "甲 # SKIP a"], lc.inner_fails(plain, "己")
many = "  FAIL 丁 — x\n" + "".join("FAIL: t%d (m.C.t%d)\n" % (i, i) for i in range(12))
assert lc.show_fails(many, ["丁"]) == ["落ちた: 丁 ← " + ", ".join("m.C.t%d" % i for i in range(lc.NAMES_SHOWN)) + " ほか 4 件"], lc.show_fails(many, ["丁"])
print("LAND_CHECK_OK")
PY

# 頭の done-guard（最後まで走らずに 0 で抜けた回を赤にする trap）を印の間から取り出して、赤と緑の両方を見る。
# 赤を一度も見ていないチェックは効いていると扱わない
expect_output 0 "DONE_GUARD_OK" "途中で終わりの値 0 で抜けた回を 2 にし、最後まで走った回・赤で抜けた回・子のシェルの exit 0 は変えない（印は最後の exit の直前で立てる）" \
    bash -c 'g=$(sed -n "/^# >>> done-guard\$/,/^# <<< done-guard\$/p" "$1")
        [ -n "$g" ] || { echo "tests/run.sh に done-guard の印が無い"; exit 1; }
        one() { WORK=$(mktemp -d) bash -c "set -u
$g
$1"; }
        early=$(one "exit 0" 2>&1); e=$?
        one "RUN_DONE=1; exit 0" >/dev/null 2>&1; d=$?
        one "exit 1" >/dev/null 2>&1; r=$?
        sub=$(one "( exit 0 ); x=\$(exit 0); RUN_DONE=1; exit 0" 2>&1); s=$?
        last=$(grep -v "^[[:space:]]*\$" "$1" | tail -2)   # 印を立てる行は最後の exit の直前（前へ動かすと残りが走らずに緑になる）
        [[ "$last" == "RUN_DONE=1"*$'"'"'\n'"'"'"exit \"\$fail\"" ]] || { echo "tests/run.sh の最後の 2 行が RUN_DONE=1 と exit \"\$fail\" でない: $last"; exit 1; }
        if [ "$e" = 2 ] && [[ "$early" == *"最後の行まで走らずに"* ]] && [ "$d" = 0 ] && [ "$r" = 1 ] && [ "$s" = 0 ] && [ -z "$sub" ]; then
            echo DONE_GUARD_OK
        else
            echo "途中で抜けた回 $e（2 を期待）・最後まで走った回 $d・赤で抜けた回 $r・子のシェルの回 $s（$sub）: $early"
        fi' _ "$ROOT/tests/run.sh"
# ---- tests/removed-tests.py: ブランチが消した試験の一覧（件数の定数の代わりに、消えた試験を止めずに見せる） ----
# 一時のリポジトリに分かれ目の版を作り、試験を 1 本消す・別のファイルへ移す・検査の説明を消す（説明を次の行へ折り返した検査と、
# 期待の字を単一引用符で書いた検査も）・commit せずに消す、を当てる。
# 消した物だけが出て、移した物は出ず、何も消さない回は「無い」と出る。止めない台本なので、どの回も終わりの値は 0
RT="$WORK/removed-tests"
mkdir -p "$RT/tests" && cp "$ROOT/tests/removed-tests.py" "$RT/tests/" && (
    cd "$RT" && git init -q && git config user.email t@example.invalid && git config user.name t \
    && printf 'def test_keep():\n    pass\n\n\ndef test_gone():\n    pass\n\n\ndef test_moved():\n    pass\n' > tests/test_a.py \
    && printf 'expect_output 0 "OK" "残る検査" \\\n    true\nexpect_output 0 "OK" "消す検査" true\nexpect_exit 0 "消す exit の検査" true\n' > tests/run.sh \
    && printf "expect_output 1 '使い方' \\\\\n    \"折り返した説明の検査\" true\n" >> tests/run.sh \
    && printf 'def test_uncommitted():\n    pass\n' > tests/test_b.py \
    && git add -A && git commit -qm base && git update-ref refs/remotes/origin/main HEAD
) >/dev/null 2>&1
expect_output 0 "消えた試験は無い" "removed-tests: 何も消していない回は「消えた試験は無い」と出し、止めない" \
    "$PY_BIN" "$RT/tests/removed-tests.py"
(
    cd "$RT" && printf 'def test_keep():\n    pass\n' > tests/test_a.py \
    && printf 'def test_moved():\n    pass\n' > tests/test_c.py \
    && printf 'expect_output 0 "OK" "残る検査" \\\n    true\n' > tests/run.sh && git add -A && git commit -qm change \
    && printf 'X = "def test_uncommitted は文字の中"\n' > tests/test_b.py
) >/dev/null 2>&1
expect_output 0 "REMOVED_TESTS_OK" "removed-tests: 消した def test_・expect_output と expect_exit の説明（折り返した行も）・commit していない消しを名前で出し、別のファイルへ移した試験と残った試験は出さない" \
    bash -c 'out=$("$1" "$2/tests/removed-tests.py"); rc=$?
        want=$(printf "%s\n" "removed-tests: 消えた試験 5 件" "  tests/run.sh: 折り返した説明の検査" "  tests/run.sh: 消す exit の検査" "  tests/run.sh: 消す検査" "  tests/test_a.py: test_gone" "  tests/test_b.py: test_uncommitted")
        got=$(printf "%s\n" "$out" | sed "1s/（.*//")
        [ "$rc" = 0 ] && [ "$got" = "$want" ] && echo REMOVED_TESTS_OK || printf "終わりの値 %s:\n%s\n" "$rc" "$out"' _ "$PY_BIN" "$RT"
