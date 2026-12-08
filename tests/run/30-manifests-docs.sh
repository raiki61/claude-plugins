# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- マニフェストと参照の整合: ルートの README の表・marketplace.json・plugin.json と、convergence-loops の配布物の文 ----
echo "マニフェストと参照の整合"
# ルートの README の表は marketplace.json の要約。プラグインを足した周に表を忘れると、数と表がずれたまま残った
# （実測 2026-10-14: 「配るプラグインは 5 本」のまま works・works-factory・works-dispatch が載っていなかった）
# 本数の文は日本語の形と英語の形（README を英語にする周、タスク da159a）の両方を認める
expect_output 0 "README_PLUGINS_OK" "ルートの README の表と本数が、marketplace.json のプラグインと揃う" "$PY_BIN" - "$ROOT" <<'PY'
import json, re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
names = [p["name"] for p in json.loads((root/".claude-plugin/marketplace.json").read_text(encoding="utf-8"))["plugins"]]
readme = (root/"README.md").read_text(encoding="utf-8")
rows = re.findall(r"^\| \*\*([^*]+)\*\* \|", readme, re.M)
count = re.search(r"配るプラグインは (\d+) 本", readme) or re.search(r"ships (\d+) plugins", readme)
assert sorted(rows) == sorted(names), f"README の表 {sorted(rows)} と marketplace.json {sorted(names)} が違う"
assert count and int(count.group(1)) == len(names), f"README の本数 {count and count.group(1)} と marketplace.json の {len(names)} 本が違う"
print("README_PLUGINS_OK", len(names))
PY
# 依存と借り物は、リポジトリの実物で照合する。coldwrite を退かせた周（0.2.0 でフックを外した）に、works の依存と借りる一覧
# （borrow.json。PreToolUse:Write のフックを名指していた）が残り、works の実行が AI を起動する前の確かめで止まった。works の試験は
# 偽のプラグインで回るので見えず、CI は緑だった（実測 2026-10-15）
expect_output 0 "DEPS_REAL_OK" "raiki61 の依存は中身の在るプラグインを指し、works が借りる名前（hook・agent）はリポジトリの実物に在り、依存と一致する" "$PY_BIN" - "$ROOT" <<'PY'
import importlib.util, json, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
sys.dont_write_bytecode = True
root = pathlib.Path(sys.argv[1])
mk = json.loads((root/".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
src = {p["name"]: root / p["source"] for p in mk["plugins"]}
def plugin(name):
    return json.loads((src[name]/".claude-plugin/plugin.json").read_text(encoding="utf-8"))
def hollow(d):
    """フックも agent・command・skill も持たない（退いた最終版の形）"""
    hooks = d/"hooks"/"hooks.json"
    has_hooks = hooks.is_file() and bool(json.loads(hooks.read_text(encoding="utf-8")).get("hooks"))
    return not has_hooks and not any((d/k).is_dir() and any((d/k).rglob("*.md")) for k in ("agents", "commands", "skills"))
bad = []
for name in src:
    for dep in plugin(name).get("dependencies") or []:
        if dep.get("marketplace") != mk["name"]:
            continue
        if dep["name"] not in src:
            bad.append(f"{name} の依存 {dep['name']} が marketplace.json に無い")
        elif hollow(src[dep["name"]]):
            bad.append(f"{name} の依存 {dep['name']} は中身の無いプラグイン（退いた版）")
spec = importlib.util.spec_from_file_location("toolset", root/"works/dev/toolset.py")
toolset = importlib.util.module_from_spec(spec); spec.loader.exec_module(toolset)
borrow = toolset.load_borrow(root/"works")
plugins = {n: i for n, i in borrow.items() if i["kind"] == "plugin"}
deps = {d["name"] for d in plugin("works").get("dependencies") or []}
if set(plugins) != deps:
    bad.append(f"works の借りる plugin {sorted(plugins)} と依存 {sorted(deps)} が違う")
for n, item in sorted(plugins.items()):
    if item["marketplace"] == mk["name"]:
        missing = toolset._missing_names(n, item, src[n]) if n in src else [f"marketplace.json に {n} が無い"]
        bad += [f"works が借りる {n} に {m} が無い" for m in missing]
assert not bad, "\n".join(bad)
print("DEPS_REAL_OK", len(plugins))
PY
expect_exit 0 "marketplace.json / plugin.json が必須のフィールドを持つ" "$PY_BIN" - "$ROOT" <<'PY'
import json, re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
mk = json.loads((root/".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
# marketplace.json の必須のフィールド（name・owner.name）・plugins の空・plugin.json の name・version・description の欠けは、
# 公式の検査（tests/plugin-validate.py。CI の validate の job）が誤りか警告にするので、ここでは見ない。
# 一覧から外した plugin の名前は、残した名前か null へ付け替えて残す（公式 code.claude.com/docs/en/plugins/host-marketplace
# 「Rename or remove a plugin」: 無いと入れていた利用者に "not found in marketplace" が出る）。行き先が一覧に着かない鎖は
# 公式の検査が "chain does not resolve" で弾く。古い名前が plugins にまだ在る形は公式の検査が見ないので、ここで見る
listed = {p["name"] for p in mk["plugins"]}
for old_name in mk.get("renames") or {}:
    assert old_name not in listed, f"renames の {old_name} が plugins にまだ在る"
pl = json.loads((root/"convergence-loops/.claude-plugin/plugin.json").read_text(encoding="utf-8"))

# **配る plugin は版の番号を書かない。** 版は commit の SHA に任せる（docs/adr/0078-plugin-version-is-commit-sha.md）。plugin.json の
# version とマーケットの項目の version は SHA より先に効くので、書いたまま中身だけ変えると、版を上げ忘れた回に利用者のマシンが古いまま残る
# （https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version ）。works だけは自分の出荷の決まり
# （works/CLAUDE.md）で版を持つので外す
import re as _re
_VERSIONED_OK = {"works"}
def _bad_version(name, d):
    """plugin name の宣言 d（plugin.json かマーケットの項目）が版の番号を書いている理由（無ければ None）。**チェックの射程を標本で示す**ためにここに切り出す。"""
    if name not in _VERSIONED_OK and "version" in d:
        return f"version を書いている: {d['version']!r}（版は commit の SHA に任せる。消す）"
    return None
# **チェックそのものを標本で測る**（違反が今 0 件でも、チェックが生きていることを毎回踏む）
assert _bad_version("a", {"version": "0.1.0"}) and _bad_version("a", {"version": ""}), "版のチェックが、書いた version を拾えていない"
assert _bad_version("a", {}) is None and _bad_version("works", {"version": "0.10.1"}) is None, \
    "版のチェックが、version の無い宣言か、外した works まで拾っている"
# **配る plugin の一覧は marketplace.json の plugins[] から導く。** glob の列挙も残し、一覧に無い置き場も照合する。
_dist = {}
for p in mk["plugins"]:
    src = p.get("source")
    assert isinstance(src, str) and src.startswith("./"), \
        f"marketplace.json の {p.get('name')} の source が ./ で始まる置き場でない: {src!r}（検査はローカルの置き場だけを照合できる）"
    # ルートを source にすると、キャッシュに写るのがリポジトリの木の全部になる（他の plugin・tests/・docs/ まで。2026-10-15 に 1 版 35MB を実測）
    assert (root/src).resolve() != root.resolve(), \
        f"marketplace.json の {p.get('name')} の source がリポジトリのルートを指している: {src!r}（plugin は自分のフォルダに置く）"
    _dist[p["name"]] = (root/src).resolve()
# **plugin.json を持つフォルダは、どれも一覧に載る。** 載せ忘れたフォルダは利用者に届かないのに、版の照合（下）だけ通って緑のままになる
# （Anthropic の buffa の scripts/check-publish-coverage.sh と同じ形: 置き場の集合から一覧の集合を引き、残りを赤にする）。
# わざと配らないフォルダは _UNLISTED_OK に名前（ルートからのフォルダ名）を書き、訳を注記に残す。今は無い
_UNLISTED_OK = set()
def _unlisted(found, listed, allowed):
    """置き場の集合 found から一覧の集合 listed と外す名前 allowed を引いた残り（名前の並び）。"""
    return sorted({f.name for f in found} - {d.name for d in listed} - allowed)
assert _unlisted({root/"a", root/"b"}, {root/"a"}, set()) == ["b"] and _unlisted({root/"a", root/"b"}, {root/"a"}, {"b"}) == [] \
    and _unlisted({root/"a"}, {root/"a", root/"c"}, set()) == [], "一覧に無い置き場のチェックが、載せ忘れを拾えていないか、外す名前を効かせていない"
_found = {p2.parent.parent.resolve() for p2 in root.glob("*/.claude-plugin/plugin.json")}
_miss = _unlisted(_found, set(_dist.values()), _UNLISTED_OK)
assert not _miss, (f"plugin.json を持つのに marketplace.json の plugins に無いフォルダ: {_miss}（配るなら一覧に足す。"
                   f"わざと配らないなら tests/run/30-manifests-docs.sh の _UNLISTED_OK に名前と訳を書く）")
assert not (_UNLISTED_OK - {f.name for f in _found}), f"_UNLISTED_OK に、plugin.json を持つフォルダでない名前が在る: {sorted(_UNLISTED_OK - {f.name for f in _found})}"
for sub in sorted({*_dist.values(), *_found}):
    _pj = (sub/".claude-plugin/plugin.json").relative_to(root.resolve()).as_posix()
    d = json.loads((sub/".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    why = _bad_version(sub.name, d)
    assert why is None, f"{_pj}: {why}"
for p in mk["plugins"]:
    why = _bad_version(p["name"], p)
    assert why is None, f".claude-plugin/marketplace.json の {p['name']} の項目: {why}"
assert "version" not in (mk.get("metadata") or {}), \
    ".claude-plugin/marketplace.json の metadata に version が在る（上げる人がいない番号は、中身とずれた版を見せる。消す）"

for name, sub in sorted(_dist.items()):
    d = json.loads((sub/".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert d.get("name") == name, \
        f"marketplace.json の {name} の source が指す plugin.json の name が {d.get('name')!r}（記録と配る名前を取り違える）"

# 局所レビューの依存は公式の宣言機構で入れる。宣言が消えると pr-review-toolkit が
# 入らないまま「欠陥の観点が 1 つ静かに欠けたレビュー」が通るので、宣言の実在を検査する。
deps = [d for d in (pl.get("dependencies") or []) if isinstance(d, dict)]
assert any(d.get("name") == "pr-review-toolkit" for d in deps), \
    "plugin.json が pr-review-toolkit を dependencies で宣言していない"
# **配る plugin 全部の、別 marketplace への依存は、ルートの marketplace の許可リストに要る。** 効くのはルートの一覧だけで、無いと
# marketplace の項目の宣言なら install が拒まれ、plugin.json の宣言なら install は通って plugin が黙って読み込まれない
# （https://code.claude.com/docs/en/plugins/dependencies「Depend on a plugin from another marketplace」）。
# 依存の項は dict（marketplace フィールド）と文字列 "name@marketplace" の両方の形を取る。自分の marketplace は許可が要らない。
def _cross_needed(deps, own):
    """依存の項の並び deps が要る、own でない marketplace の名の集合。"""
    out = set()
    for d in deps or []:
        m = d.get("marketplace") if isinstance(d, dict) else (d.rsplit("@", 1)[1] if isinstance(d, str) and "@" in d else None)
        if m and m != own:
            out.add(m)
    return out
assert _cross_needed([{"name": "a", "marketplace": "x"}, "b@y", {"name": "c", "marketplace": "own"}, "d@own", "e", {"name": "f"}],
                     "own") == {"x", "y"}, \
    "依存の許可のチェックが、dict と name@marketplace の形の別 marketplace を拾えていないか、自分の marketplace・フィールド無しまで拾っている"
allowed = set(mk.get("allowCrossMarketplaceDependenciesOn") or [])
for name, sub in sorted(_dist.items()):
    miss = _cross_needed(json.loads((sub/".claude-plugin/plugin.json").read_text(encoding="utf-8")).get("dependencies"),
                         mk["name"]) - allowed
    assert not miss, f"{name} の plugin.json の依存の {sorted(miss)} が marketplace.json の allowCrossMarketplaceDependenciesOn に無い"
for p in mk["plugins"]:
    miss = _cross_needed(p.get("dependencies"), mk["name"]) - allowed
    assert not miss, f"marketplace.json の {p['name']} の項目の依存の {sorted(miss)} が allowCrossMarketplaceDependenciesOn に無い"
# 宣言に移した以上、手順書側に導入コマンドを戻すな（宣言と自作導入は排他——宣言が
# 解決できない環境ではプラグイン自体がロードされず、導入コマンドに到達しない）。
# **語の間の空白は緩めて見る**——`claude plugin \`＋改行＋`  install` のように整形を
# 変えるだけで完全一致は外れ、検査が素通りする。
rl = root/"convergence-loops/skills/review-loop"
body = "\n".join(f.read_text(encoding="utf-8") for f in [rl/"SKILL.md", *sorted((rl/"references").glob("*.md"))])
install_cmd = re.compile(r"claude\s+plugin\s+(?:\S+\s+)*install")
assert not install_cmd.search(body), \
    "review-loop.md に自作の導入コマンドが戻っている（依存は plugin.json の dependencies が正本）"

# 手順書の文言が `-R` 無しに戻ったことを検知できるのはこの検査だけ（実行時の付け忘れは
# 縛れない）。`-R` を要求する理由は `docs/customize.md`「fork 運用・複数アカウント」が正本。
bare_gh = [
    line.strip()
    for line in body.splitlines()
    if re.search(r"`gh (pr list|pr view|pr diff)", line) and "-R " not in line
]
assert not bare_gh, "gh の呼び出しに -R が無い行がある: " + " / ".join(bare_gh)

# テンプレートは写される前提で読まれる。手順書 P0-5 が「恒真になる」と禁じた `gh repo view` の
# 突き合わせが実例に載っていると、手順書側の禁止が無効になる（実際に載っていた）。
for t in sorted((root/"convergence-loops/templates").glob("round-*.example.json")):
    assert "gh repo view" not in t.read_text(encoding="utf-8"), \
        f"{t.name} が手順書の禁じ手（gh repo view で owner/repo を確認）を実例として見せている"
PY
# 配る形の標準（docs/standards/plugin-manifest.md）は tests/plugin-validate.py が見る（公式の検査 `claude plugin validate` を回し、
# 重ならない決まりを手書きで足す）。claude が要るので、CI は test.yml の validate の job で回す（この台本では回さない）


# **番人を置く。** 隣の定数実在検査は出力（末尾の合図の語）まで見るのに、ここだけ終了コード
# しか見ていなかった。**引用を拾う正規表現を絶対に一致しない形に変えても全件緑**になる（実測）
# ——照合が 0 件なら missing は空で assert が通るため。拾った件数まで出させて縛る。
expect_output 0 "DOC_HEADINGS_OK" "手順書が名指しする REVIEW.md のセクションが実在する" \
    "$PY_BIN" - "$ROOT" <<'PYHEAD'
import re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
REF_RE = r"`?REVIEW\.md`?\s*[のがにはをも]?\s*「((?:[^「」]|『[^『』]*』)+)」"
def known_of(text):
    return set(re.findall(r"^##+ (.+)$", text, re.M)) | set(re.findall(r"\*\*(.+?)\*\*", text))
# **植えた見本で、拾う形が崩れていないことを見る。** 見出しと太字の集合を本文 1 個に潰すと、照合が本文への部分一致に
# 戻ってセクションを丸ごと削っても緑になる（今周それを 1 度やった）。前は拾った数の下限（今の文書の数の写し）で見ていたが、
# 文書を正しく減らすと赤になり、下限を越える限り漏れを見逃すので、見本を拾うかで見る（2026-11-28 の点検の台帳）
got = known_of("# 題\n## 見出し A\n### 見出し B\n散文の **太字 C** と続き\n")
assert got == {"見出し A", "見出し B", "太字 C"}, f"見本の見出し・太字の拾い方が崩れた: {sorted(got)}"
got = re.findall(REF_RE, "`REVIEW.md` の「見出し A」と REVIEW.md が「太字 C」、REVIEW.md「外『入れ子』の名」。REVIEW.md の散文")
assert got == ["見出し A", "太字 C", "外『入れ子』の名"], f"見本の引用の拾い方が崩れた: {got}"
review = (root/"convergence-loops/REVIEW.md").read_text(encoding="utf-8")
known = known_of(review)
assert known, "REVIEW.md の見出し・太字を 1 つも拾えていない"
missing, found = set(), 0
# **手書きの列挙を持たない**（隣の定数検査と同じ理由）。対象集合が狭いと、チェックは緑のまま
# 文書だけが消えた名前を指す——機械のコメントから引く箇所が増えたのに対象が commands /
# agents だけで、実在しない見出しを引いた行が 1 周素通りした。backtick も任意にする。
SCAN = [f for f in sorted(root.rglob("*.md")) if ".git" not in f.parts] + \
       sorted((root/"convergence-loops/scripts").glob("*.py"))
# 走査の集め方が崩れていないことは、2 つの集め方（md の再帰と scripts の py）がそれぞれ必ず在るファイルを拾うかで見る
for must in (root/"convergence-loops/REVIEW.md", root/"convergence-loops/scripts/review-record.py"):
    assert must in SCAN, f"走査対象に {must.relative_to(root)} が無い（集め方が崩れた）"
for f in SCAN:
    body = f.read_text(encoding="utf-8")
    # 内側の『』で途中で切れないよう、同じ種類の鉤で閉じるまでを 1 つの名前として取る。
    # **助詞を「の」に限るな**——`REVIEW.md`**が**「…」という引用が 1 件在って、**1 度も
    # 走査されていなかった**（しかもその引用は正本と逐語一致しない＝走査されていれば赤く
    # なる側だった）。覆いを軸ごとに足していくと、足していない軸から必ず漏れる。
    for name in re.findall(REF_RE, body):
        found += 1
        # 入れ子のときは内側の鉤が『』に置き換わるので、比較の前に揃える。
        name = name.replace("『", "「").replace("』", "」")
        # **本文への部分一致を合格に足すな。** 一度足したとき、`REVIEW.md` のセクションを見出しごと
        # 8 行まるごと削っても全件緑になった（実測）——同じ語が散文に 1 度でも残っていれば
        # 通るため。本文の一文を引いていた 2 箇所（README と review-record.py）は、セクション名・
        # 太字の見出しで指す形に書き換えた。**チェックの名乗りに覆いを揃える。**
        if not any(name in k for k in known):
            missing.add(f"{f.name}: 「{name}」")
assert not missing, "REVIEW.md に無いセクションを参照している: " + " / ".join(sorted(missing))
# **拾った件数が 0 なら赤。** 正規表現が壊れて 0 件になっても missing は空で通る（自分の空振りで合格になる形）。
# 正規表現の形は上の見本が見るので、ここは走査が 1 件も当たらない空振りだけを止める
assert found > 0, "引用を 1 件も拾えていない（走査が空振りした）"
print(f"DOC_HEADINGS_OK {found}")
PYHEAD

# 下の 2 つは手順書と役の定義の頭の YAML を YAML の読み手（PyYAML。tests/frontmatter.py）で読む。ローカルに無ければ見送り、
# CI の FAIL_ON_SKIP=1 が SKIP_ALLOW に無い名前（pyyaml）として赤にする（スキルの説明のチェックと同じ）
if "$PY_BIN" -c 'import yaml' >/dev/null 2>&1; then
    # **重い工程のコマンドは人の指示のときだけ起動する**（人の決定 2026-09-25。トークンをかなり使うので人が決めたときだけ
    # 回す）。AI が起動前に見るのは description だけなので、決定は description に書く（本文には写さない——写しの正本を
    # 1 つにする）。走査の母数は convergence-loops の commands/*.md と skills/*/SKILL.md のファイル集合から導く。
    # 見るのは条件の文が在ることだけで、自分から起動する合図の句（「…に使用する」等）が無いことは語が揺れるので縛らない。
    expect_output 0 "HUMAN_ONLY_OK" "重い工程のコマンドの description が、起動は人の指示のときだけと言う" \
        "$PY_BIN" - "$ROOT" <<'PYHUMAN'
import re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "tests"))
import frontmatter
cmds = []
for d in ("convergence-loops",):
    # 手順書は commands/<名前>.md か、別ファイルを持つなら skills/<名前>/SKILL.md（呼び出しの名前は同じ）
    found = sorted((pathlib.Path(sys.argv[1]) / d).glob("commands/*.md")) + sorted((pathlib.Path(sys.argv[1]) / d).glob("skills/*/SKILL.md"))
    assert found, f"{d} に手順書が無い（走査の母数が 0）"
    cmds += found
def cmd_name(p):
    return p.parent.name if p.name == "SKILL.md" else p.stem
for p in cmds:
    desc = frontmatter.split(p.read_text(encoding="utf-8"))[0].get("description")
    assert isinstance(desc, str), f"{cmd_name(p)}: description が無い"
    # 決まった文で見るのは、description が AI の読む文（読み物）で、AI に起動を控えさせる口がこの文しか無いから（docs/standards/
    # machine-readable-values.md の決まり 3 の外）。機械の口の disable-model-invocation は「工程に回して」の頼みでの起動まで塞ぐ。
    # 英語で書いた description はこの文を持たないので赤になり、黙って通らない
    assert f"人が /{cmd_name(p)} と打ったときか「工程に回して」と言ったときだけ" in desc and "AI は自分から起動せず" in desc, \
        f"{cmd_name(p)}: description が『起動は人の指示のときだけ・AI は自分から起動しない』を言っていない"
print(f"HUMAN_ONLY_OK {len(cmds)}")
PYHUMAN

    expect_exit 0 "役割 agent の定義と手順書の参照が整合する" "$PY_BIN" - "$ROOT" <<'PY'
import re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root / "tests"))
import frontmatter
# 遮断系はツールゼロで起動する。`tools: []` が「ツールなし」、行ごと省くと全ツールを継承、
# 列挙した全部が解決できないときだけ起動拒否——という区別は実測で確かめた
# （2026-08-21・Claude Code 2.1.238・`claude -p` で `tools: []` の agent は Read に失敗、
# `tools: Read` の agent は読めた）。
BLIND = {"cold-reader", "blind-judge"}
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
agents = {}
for f in sorted((root / "convergence-loops/agents").glob("*.md")):
    try:
        fm = frontmatter.split(f.read_text(encoding="utf-8"))[0]
    except ValueError as exc:
        raise AssertionError(f"{f.name}: {exc}")
    for key in ("name", "description", "model", "effort", "tools"):
        assert key in fm, f"{f.name}: frontmatter に {key} が無い"
    assert fm["name"] == f.stem, f"{f.name}: name '{fm['name']}' が filename と違う"
    assert fm["model"] in ("sonnet", "opus", "haiku"), f"{f.name}: model が不正: {fm['model']}"
    assert fm["effort"] in ("low", "medium", "high", "xhigh", "max"), f"{f.name}: effort が不正: {fm['effort']}"
    raw = fm["tools"]
    assert raw is not None and raw != "", f"{f.name}: tools が空——省略と同じで全ツールを継承する。ツールなしは `tools: []` と書け"
    # CSV（`Read, Glob`）と YAML の一覧（`["Read", "Glob"]`・複数行の `- Read`）はどちらも Claude Code が受ける。片方だけ
    # 解くと、もう片方で書いた書くツールが素通りする。スコープ付き（`Write(docs/*)`）は括弧の前で切る。
    assert isinstance(raw, (str, list)), f"{f.name}: tools が文字列でも一覧でもない: {raw!r}"
    items = raw.split(",") if isinstance(raw, str) else raw
    assert all(isinstance(x, str) for x in items), f"{f.name}: tools の一覧に文字列でない物が在る: {raw!r}"
    tools = [t for t in (re.sub(r"\(.*", "", x).strip() for x in items) if t]
    # 「書き換えるな」を言い渡しでなく定義で担保する——どの役にも書くツールを渡さない
    assert not (WRITE_TOOLS & set(tools)), f"{f.name}: 書くツールを持っている: {sorted(WRITE_TOOLS & set(tools))}"
    agents[fm["name"]] = tools
assert agents, "agents/ が空"
for n in sorted(BLIND):
    assert n in agents, f"遮断系の役 {n} が無い"
    assert agents[n] == [], f"{n} はツールを持ってはいけない: {agents[n]}"

# 外のサービスへ問い合わせを出せる役は、検索語の規律を役の定義の本文に持つ。どの起動方法（engine の
# role_file・Agent の subagent）でも役に届く面は定義の本文だけなので、規律はここに置き、写しは字面で揃える。
# 選ぶのはツールの名前でなく「外へ出せるか」——Bash からも curl で外を引ける
OUTBOUND = {"Bash", "WebSearch", "WebFetch"}
WEB_RULE = "- **検索語に対象の名前を載せるな。**"
rule_blocks = {}
for f in sorted((root / "convergence-loops/agents").glob("*.md")):
    if not OUTBOUND & set(agents[f.stem]):
        continue
    lines = f.read_text(encoding="utf-8").splitlines()
    head = [i for i, line in enumerate(lines) if line.startswith(WEB_RULE)]
    assert len(head) == 1, f"{f.name}: 外へ問い合わせを出せる役なのに、検索語の規律（{WEB_RULE}）が 1 項だけ無い（{len(head)} 項）"
    end = next((j for j in range(head[0] + 1, len(lines)) if lines[j].startswith("- ")), len(lines))
    rule_blocks[f.name] = "\n".join(lines[head[0]:end]).rstrip()
# 選び方が壊れて 0 本になっても上の assert は空振りする。今の役の数の写し（前の下限 2）は持たない
assert rule_blocks, "外へ問い合わせを出せる役を 1 本も拾えていない"
assert len(set(rule_blocks.values())) == 1, "検索語の規律の字面が役ごとに割れている: " + ", ".join(sorted(rule_blocks))

# 存在検査は手順書と文書のどこに識別子が出ても効かせる。使用検査（孤児の検出）は手順書だけ——
# README は全役の一覧表を持つので、含めると孤児が原理的に出なくなる。手順書側の語彙宣言行
# （「以降 `X` と書いたものは `subagent_type: convergence-loops:<役割>` を指す」）も全役を列挙するので、同じ理由で使用に数えない。
# 宣言の行は言い回しでなく、名前の置き場の印 `convergence-loops:<` で見分ける（英語で書いても同じ印が残る。決まり 3）
# 手順書は commands/*.md と、skills/<名前>/ の本文（SKILL.md）と別ファイル（references/）
cl = root / "convergence-loops"
commands = [*cl.glob("commands/*.md"), *cl.glob("skills/*/SKILL.md"), *cl.glob("skills/*/references/*.md")]
for f in [*commands, root / "convergence-loops/docs/customize.md", root / "convergence-loops/README.md"]:
    for name in re.findall(r"convergence-loops:([a-z][a-z-]*)", f.read_text(encoding="utf-8")):
        assert name in agents, f"{f.name}: 存在しない役割 convergence-loops:{name} を参照している"
def launches_in(text):
    return re.findall(r"([^\s、。」（(]+)\s*を起動", text) + re.findall(r"(?i)\b(?:launch|spawn|start|invoke)\s+(?:an?\s+|the\s+)?([^\s,.;:()]+)", text)
# 起動の語形は植えた見本で見る（日本語の形・英語の形・役名の付かない起動）。前は拾った数の下限（今の手順書の数の写し）で見ていた
got = launches_in("`inspector` を起動し、launch `judge` と spawn an `investigator`, then 名の無い子を起動する")
assert got == ["`inspector`", "名の無い子", "`judge`", "`investigator`"], f"見本の起動の拾い方が崩れた: {got}"
referenced, launches = set(), 0
for f in commands:
    body = f.read_text(encoding="utf-8")
    for line in body.splitlines():
        if "convergence-loops:<" in line:
            continue
        referenced |= {n for n in re.findall(r"`([a-z][a-z-]*)`", line) if n in agents}
    # 役割に寄せた以上、汎用 agent とモデル名の写し（`model:` の形でも散文でも）を手順書に戻すな（正本は agents/）
    assert "general-purpose" not in body, f"{f.name}: subagent_type: general-purpose が戻っている"
    hit = re.search(r"(?i)\b(sonnet|opus|haiku|fable)\b", body)
    assert not hit, f"{f.name}: モデル名の写しが戻っている: {hit.group(0)}"
    # 役名の無い起動は既定 subagent に落ち、モデルもツールも継承する（遮断が崩れる）。孤児検査は
    # 「役が一度も使われない」しか見ないので、「X を起動」の X が役名であることを別に見る。
    # 見るのはこの語形だけ——doctor / research は「checker＝`inspector`」の形で役を束ねる。
    # 手順書の本文は日本語で書く決まり（docs/readme-language.md）だが、英語で書いた起動（launch `X` など）も同じ形で見る——
    # 日本語の語形だけを見ていると、英語で書いた起動は黙って検査の外に出る
    starts = launches_in(body)
    for tok in starts:
        assert tok.strip("*") in {f"`{n}`" for n in agents}, f"{f.name}: 役名の付いていない起動がある: 「{tok} を起動」"
    launches += len(starts)
# 語形の正規表現が壊れて 0 件になると、上の assert は空振りで通る。形は上の見本が見るので、ここは走査の空振りだけを止める
assert launches > 0, "起動の語形を 1 件も拾えていない（走査が空振りした）"
orphans = set(agents) - referenced
assert not orphans, "どの手順書からも使われない役割がある: " + ", ".join(sorted(orphans))
PY
else
    skip_check "手順書と役の定義の頭の YAML のチェック" "pyyaml: YAML の読み手（PyYAML）がローカルに無い（CI はどの OS にも入れる）"
fi

expect_exit 0 "配布物に固有の技術名・このリポジトリの検証のツールの名前が混ざっていない" "$PY_BIN" - "$ROOT" <<'PY'
import json, re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
# 特定プロジェクト由来の名前が観点側に残ると、そのリポジトリでしか意味を持たない写しになる。
banned = re.compile(r"FastAPI|next-intl|config_kit|DeepAgents|asyncio_mode|guided-resolver")
hits = []
for f in [*(root/"convergence-loops").glob("*.md"), *(root/"convergence-loops/commands").glob("*.md"), *(root/"convergence-loops/skills").rglob("*.md"), *(root/"convergence-loops/agents").glob("*.md"), *(root/"convergence-loops/docs").glob("*.md")]:
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        if banned.search(line):
            hits.append(f"{f.name}:{i}")
# **このリポジトリの検証のツール（CONTRIBUTING.md の「review-loop が読む検証のツール」のセクション）を、役が読む配布物に書かない。**
# ほかのリポジトリでは無いツールを呼べと指示し、このリポジトリでもツールを足した周に指示の側だけが古くなる
# （pytest の土台を足した周に、指示書のテスト一式から漏れた）。語は手で並べず導く——手で持った一覧はツールの追加に遅れる:
# ツールの語はルートの宣言（.review-checks.json の suite。ruff の banned-api と同じく禁止の正本を設定に置く）から、
# 到達のチェックの定数は接頭辞で、ツールのパスは tests/ の成分と、その下に在るファイルの名前で当てる。
# 境界は ASCII で切る——`\w` は日本語も語に数えるので、『はrun.sh』のように和文に接した綴りを見逃す。
# （変異テストの宣言〔mutation の段〕と、その実行器の --help から取った引数の語は、2026-12-06 に変異テストを graphloops と一緒に消して外した）
def derive(decl):
    paths, mods = set(), set()
    for argv in (s["argv"] for s in decl["suite"]):
        for prev, a in zip([None, *argv], argv):
            if prev == "-m":
                mods.add(a)
            elif prev == "--with":
                mods.add(re.split(r"[=<>!~\[]", a, maxsplit=1)[0])
            elif "/" in a or re.search(r"\.[A-Za-z]{1,4}$", a):
                paths.add(a)
    return paths, mods
decl = json.loads((root / ".review-checks.json").read_text(encoding="utf-8"))
decl_paths, decl_mods = derive(decl)
assert decl_paths and decl_mods, f"宣言からツールの語が取れない（パス {decl_paths}・モジュール {decl_mods}）——走査が空回りする"
# 導き方の入口ごとの検算: tests/ の外のパス・-m と --with の語（宣言を差し替えても同じ道で拾う）
probe_paths, probe_mods = derive({"suite": [{"argv": ["bash", "scripts/check.sh"]}, {"argv": ["uv", "run", "--with", "gl-probe>=1", "python", "-m", "gl_mod"]}]})
assert probe_paths == {"scripts/check.sh"} and probe_mods == {"gl-probe", "gl_mod"}, \
    f"宣言から語を導く道が壊れた（{probe_paths}・{probe_mods}）"
assert derive({"suite": [{"argv": ["bash", "Check.SH"]}]})[0] == {"Check.SH"}, "宣言の語の拡張子を大小を畳まずに見ている"
names = sorted({f.name for d in [root/"tests", *root.glob("*/tests")] for f in d.iterdir()
                if f.is_file() and f.suffix.lower() in (".py", ".sh", ".json")})
assert "removed-tests.py" in names, f"テストの置き場のファイルの名前が取れない（{names}）——走査が空回りする"
A = r"A-Za-z0-9_"
END = rf"(?![{A}]|-(?!-))"   # 語の終わり: 英数字が続かず、1 つの - でつないだ語でもない（-- でつないだ引数は拾う）
# パス・ファイル名・モジュール名は大小を畳んで当てる（大小を区別しないファイルシステムでは Tests/Run.SH も同じツール。
# パッケージ名も正規化で小文字に畳む——PEP 503）。大小に意味のある定数の接頭辞は区別したまま
tool = re.compile(
    rf"(?i:(?<![{A}./-])(?:[{A}.-]+/)*tests/[{A}./-]*"
    + "".join(rf"|(?<![{A}]){re.escape(m)}(?![{A}])" for m in sorted(decl_mods))
    + "".join(rf"|(?<![{A}./-]){re.escape(p)}{END}" for p in sorted(decl_paths))
    + "".join(rf"|(?<![{A}./-]){re.escape(n)}{END}" for n in names)
    + rf")|(?<![{A}])(?:EXPECTED|VOCAB)_[A-Z_]*")
for probe in ("は removed-tests.py--x で見る", "python -m pytest で回す", "tests/run.sh を",
              "は REMOVED-TESTS.PY で見る", "Tests/Run.sh を", "EXPECTED_SIM_REACHED の"):
    assert tool.search(probe), f"チェックが {probe!r} を拾わない——境界か導く元が壊れた"
for probe in ("pre-commit の hook", "x-removed-tests.py-y"):
    assert not tool.search(probe), f"チェックがツール名でない {probe!r} を拾う（{tool.search(probe).group(0)}）"
texts = [root/"convergence-loops/REVIEW.md", *sorted((root/"convergence-loops/commands").glob("*.md")), *sorted((root/"convergence-loops/skills").rglob("*.md")), *sorted((root/"convergence-loops/agents").glob("*.md"))]
assert len(texts) > 10, f"走査の対象が空（文 {len(texts)}）"
for f in texts:
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        hits += [f"{f.relative_to(root).as_posix()}:{i}: {m.group(0)}" for m in tool.finditer(line)]
assert not hits, "固有の技術名・このリポジトリの検証のツールの名前が残っている: " + " / ".join(hits)
PY

