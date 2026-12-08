# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- 全部のプラグインのスキル・コマンド・役の説明（頭の YAML の description） ----
# 説明は会話の始めに読み込まれ、壊れても読み込みは失敗しない（dispatch の説明が「 #」から後ろを YAML の注釈として読み捨てられていた）。
# 見ることと出典は台本の頭。YAML の読み手（PyYAML）は CI がどの OS にも入れる。ローカルに無ければ見送りにし、CI の FAIL_ON_SKIP=1 が
# SKIP_ALLOW に無い名前（pyyaml）として赤にするので、入れる段を消しても黙って緑には戻らない
SD_CASE="$ROOT/tests/skill-descriptions-case.py"
if "$PY_BIN" -c 'import yaml' >/dev/null 2>&1; then
    expect_output 0 "SKILL_DESCRIPTION_ARMS_OK" "スキルの説明のチェック: 空白の後の # で切れる・引用符の後ろの注釈・値の中の ---・読めない YAML・1 行目でない頭・空の説明・SKILL.md の 1,025 字・スキルとコマンドの description と when_to_use の合わせて 1,537 字・置き場を変えたプラグイン・何も見つからないプラグインを落とし、引用符や畳む書き方の中の # と CRLF・BOM・フィールドと同じ深さの注釈の行・bin/ のコマンドだけのプラグインは通す" \
        "$PY_BIN" "$SD_CASE" arms
    expect_output 0 "SKILL_DESCRIPTIONS_OK" "スキルの説明のチェック: 全部のプラグインのスキル・コマンド・役の説明が YAML で黙って切れず、公式の字数の上限（SKILL.md 1,024 字・一覧 1,536 字）に収まる" \
        "$PY_BIN" "$SD_CASE" tree
else
    skip_check "スキルの説明のチェック" "pyyaml: YAML の読み手（PyYAML）がローカルに無い（CI はどの OS にも入れる）"
fi

# ---- 全部のプラグインのスキル・コマンドの本文（スキルの書き方の標準 docs/standards/skill-authoring.md の決まり 1・4・5） ----
# 本文は呼ばれたときに丸ごと会話に載り、圧縮の後は頭の 5,000 トークンだけが残る。見ることと出典は台本の頭。
# 今 標準を満たさない物は台本の EXEMPT に載せて緑で始め、満たしたら赤で知らせて一覧から消させる（配る形の標準の検査 tests/plugin-validate.py と同じ形）
SB_CASE="$ROOT/tests/skill-body-case.py"
expect_output 0 "SKILL_BODY_ARMS_OK" "スキルの本文のチェック: 500 行の本文・無いリンクの先・ルートの外を指すリンク・目次の無い 100 行超えの別ファイル・外す一覧に残った満たした物と無い物・置き場を変えたプラグイン・空の走査を落とし、頭の YAML・コードの中のリンクの形・URL と変数・スクリプトは見ない" \
    "$PY_BIN" "$SB_CASE" arms
expect_output 0 "SKILL_BODY_OK" "スキルの本文のチェック: 全部のプラグインのスキルとコマンドの本文が 500 行未満で、指したリンクの先がプラグインの中に在り、100 行を超える別ファイルに目次が有る（外す一覧の物を除く）" \
    "$PY_BIN" "$SB_CASE" tree

# ---- 全部のプラグインのフックとスキル・コマンドの本文が Python を起動する形（OS をまたいで動かす標準 docs/standards/cross-os.md の決まり 1） ----
# 素の python3 と「command -v python3 || command -v python」は Windows で Microsoft Store へ誘う代わりの物に当たり、フックなら黙って外れる。
# 見ることと外す一覧は台本の頭。正しい形は各プラグインの run-python.sh を通す形
PL_CASE="$ROOT/tests/python-launch-case.py"
expect_output 0 "PYTHON_LAUNCH_ARMS_OK" "Python の起動の形のチェック: 素の python・python3・python3.N の起動と command -v・which・type -p で選ぶ形を落とし、run-python.sh を通す行・文の中の python・路の一部は通す。hooks.json・plugin.json に直に書いたフック・skills と commands の下の深い .md を見て、外した字の隣の起動・外す一覧の当たらなくなった字・置き場を変えたプラグイン・空の走査を落とす" \
    "$PY_BIN" "$PL_CASE" arms
expect_output 0 "PYTHON_LAUNCH_OK" "Python の起動の形のチェック: 全部のプラグインのフック（hooks/hooks.json）とスキル・コマンドの本文が、Python を素の名前か「在るか」で起動しない（外す一覧の物を除く）" \
    "$PY_BIN" "$PL_CASE" tree

# ---- shell の静的検査（shellcheck） ----
# **定番解を入れて、自作の regex を落とした。** 自作のチェックは for の位置しか見ず、同じ問題クラス
# （SC2086 系の無引用展開）の他の位置は誰も見ていなかった——「射程が狭い」と注記で断る零処方を
# 3 周続けた結果、同じ断り書きが 3 か所に増えただけで母数は 1 件も減らなかった。
# **配布の必須依存は増えない**: shellcheck は利用者が入れる物ではなく、CI と開発者のローカルで動くツールである
# （README の「必須」は git / python3 / bash のまま）。
# 回すのは scripts/shellcheck.sh（CI と同じ版を PATH か uvx で選ぶ。軽い検査〔scripts/light-check.sh〕も同じ物を回す）。
# 同じ版を用意できなければ（終わりの値 3）回さないが、**黙って消えない**——下の CI_LINT_OK が「CI が回す設定か」を見る。
sc_rc=0
sc_out=$(bash "$ROOT/scripts/shellcheck.sh" 2>&1) || sc_rc=$?
if [ "$sc_rc" = 0 ]; then
    echo "  ok   SHELLCHECK_OK リポジトリの .sh が shellcheck -S warning を通る"
elif [ "$sc_rc" = 3 ]; then
    sc_skip="  ok   リポジトリの .sh が shellcheck -S warning を通る # SKIP shellcheck: CI と同じ版の shellcheck がローカルに無い（CI はどの OS にも入れる。下の CI_LINT_OK がその設定を見る）"
    echo "$sc_skip"
    note_skips "$sc_skip"
else
    printf '%s\n' "$sc_out"
    echo "  FAIL shellcheck が指摘を出した"
    fail=1
fi
# 見送りも計画の件数に入れる——回した分岐でだけ数えていたとき、ツールの無い環境で件数の照合が合わなくなった。合格とは別の印で出し、末尾の一覧に載る
ran=$((ran + 1))
# ローカルとゲートの shellcheck の版（scripts/shellcheck.sh の SHELLCHECK_PY）が CI の入れる版（test.yml の pip の行）と同じか。
# ずれると、ローカルとゲートで緑・CI で赤（またはその逆）になり、ゲートで回す意味が無くなる
expect_output 0 "SHELLCHECK_PIN_OK" "ローカルとゲートの shellcheck の版（scripts/shellcheck.sh）が、CI が入れる版（.github/workflows/test.yml）と同じ" \
    bash -c 'a=$(sed -n "s/^SHELLCHECK_PY=\([0-9.]*\)\$/\1/p" "$1/scripts/shellcheck.sh")
        b=$(sed -n "s/.*pip install shellcheck-py==\([0-9.]*\).*/\1/p" "$1/.github/workflows/test.yml")
        if [ -n "$a" ] && [ "$a" = "$b" ]; then echo SHELLCHECK_PIN_OK; else echo "版が違う: scripts/shellcheck.sh は「$a」、test.yml は「$b」"; fi' _ "$ROOT"
# actionlint も同じ（scripts/actionlint.sh の ACTIONLINT_PY と test.yml の pip の行）。ずれると CI の段が 3 で赤になるが、訳が遠い
expect_output 0 "ACTIONLINT_PIN_OK" "ローカルの actionlint の版（scripts/actionlint.sh）が、CI が入れる版（.github/workflows/test.yml）と同じ" \
    bash -c 'a=$(sed -n "s/^ACTIONLINT_PY=\([0-9.]*\)\$/\1/p" "$1/scripts/actionlint.sh")
        b=$(sed -n "s/.*pip install actionlint-py==\([0-9.]*\).*/\1/p" "$1/.github/workflows/test.yml")
        if [ -n "$a" ] && [ "$a" = "$b" ]; then echo ACTIONLINT_PIN_OK; else echo "版が違う: scripts/actionlint.sh は「$a」、test.yml は「$b」"; fi' _ "$ROOT"
# Tach も同じ（scripts/tach.sh の TACH_VERSION と test.yml の pip の行）。ずれると CI の段が 3 で赤になるが、訳が遠い（タスク 9947df）
expect_output 0 "TACH_PIN_OK" "依存の向きの検査 Tach の版（scripts/tach.sh）が、CI が入れる版（.github/workflows/test.yml）と同じ" \
    bash -c 'a=$(sed -n "s/^TACH_VERSION=\([0-9.]*\)\$/\1/p" "$1/scripts/tach.sh")
        b=$(sed -n "s/.*pip install tach==\([0-9.]*\).*/\1/p" "$1/.github/workflows/test.yml")
        if [ -n "$a" ] && [ "$a" = "$b" ]; then echo TACH_PIN_OK; else echo "版が違う: scripts/tach.sh は「$a」、test.yml は「$b」"; fi' _ "$ROOT"
# コードの汚れのラチェット（scripts/code-dirt.py）も同じ: CI の段が台本を回し、台本の RUFF と同じ版の ruff を入れる。段が消えると、
# 汚れの悪化を見るのは uvx か同じ版の ruff の在る機械の軽い検査だけになる。版がずれると台本が 3 で終わって CI が赤になるが、訳が遠い（タスク 75911e）
expect_output 0 "CODE_DIRT_CI_OK" "CI がコードの汚れのラチェット（scripts/code-dirt.py）を回し、台本の RUFF と同じ版の ruff を入れる" \
    bash -c 'a=$(sed -n "s/^RUFF = \"\([0-9.]*\)\"\$/\1/p" "$1/scripts/code-dirt.py")
        b=$(sed -n "s/.*pip install ruff==\([0-9.]*\).*/\1/p" "$1/.github/workflows/test.yml")
        if ! grep -q "^ *python scripts/code-dirt.py\$" "$1/.github/workflows/test.yml"; then echo "test.yml に python scripts/code-dirt.py を回す段が無い"
        elif [ -n "$a" ] && [ "$a" = "$b" ]; then echo CODE_DIRT_CI_OK; else echo "版が違う: scripts/code-dirt.py は「$a」、test.yml は「$b」"; fi' _ "$ROOT"

# **外の action は commit の SHA で固定し、行末の注に元のタグを残す。** 見る口は scripts/action-pins.py の 1 本（軽い検査でも回す）。
# タグは action の持ち主が後から付け替えられる（足した訳は台本の頭）
expect_output 0 "ACTION_PINS_OK" "workflow の外の action が commit の SHA で固定され、行末の注に元のタグが在る" \
    "$PY_BIN" "$ROOT/scripts/action-pins.py"

# **チェックが CI から消えないことを見る。** ローカルにツールが無い環境では上が回らないので、
# 「CI が回す設定になっている」ことだけは必ず測る（設定ごと消せば静かに覆いが無くなる形を塞ぐ）
# YAML の読み手（PyYAML）で読む。ローカルに無ければ見送り、CI の FAIL_ON_SKIP=1 が SKIP_ALLOW に無い名前（pyyaml）として赤にする（上のスキルの説明と同じ）
if "$PY_BIN" -c 'import yaml' >/dev/null 2>&1; then
    expect_output 0 "CI_LINT_OK" "CI の設定が shellcheck を回す（ローカルにツールが無い環境でも覆いが消えない）。どの OS にも同じ版の shellcheck を入れ、tests/run.sh の段に FAIL_ON_SKIP=1 と OS ごとの SKIP_ALLOW を渡す。engine が走らせる宣言（.review-checks.json）の段の名前が CI の run を持つ段に在る。works の job が全履歴で取り、works/tests/run.sh を 0..N-1 の組に分けて組の数を段に渡し、FAIL_ON_SKIP=1 で回す。validate の job が版を固定した claude を入れて tests/plugin-validate.py を回す。dep-names の job が依存先を commit の SHA で固定して取り、convergence-loops/scripts/dep-names.py を回す。actionlint の段が版を固定して workflow を見る。tach の段が版を固定してモジュールの依存の向きを見る。どの job の頭にも if: と continue-on-error: が無い。起動するのは main と release/** への push と手での起動だけで、同じブランチで待つ run は 1 つまで（走っている run は止めない）" \
        "$PY_BIN" - "$ROOT" <<'PYCI'
import json, pathlib, re, sys
import yaml
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
wf = pathlib.Path(sys.argv[1]) / ".github" / "workflows" / "test.yml"
# **YAML の読み手で読む**（docs/standards/machine-readable-values.md の決まり 2）。前は行を字下げと頭の語で切って job と段を組み立てていて、
# 書き方（流れの形 {…}・引用符・段の鍵の順）を替えるだけで、同じ設定が赤にも緑にもなった。注記は読み手が捨てるので、語が注記に
# 残っただけで通る形（実測 2026-09-21: 腕 f5 が段を消しても注記の同じ語で緑のまま素通りした）も起きない
doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
jobs = doc.get("jobs") or {}
steps = [s for j in jobs.values() for s in j.get("steps") or []]
runs = [s["run"] for s in steps if isinstance(s.get("run"), str)]
# ツールそのものを起動する run: だけを数える（入れる段の shellcheck-py は語が続くので当たらない）
hits = [r for r in runs if re.search(r"(^|[\s|;&])shellcheck(\s|$)", r)]
assert hits, f"{wf}: shellcheck を実際に回す run: の段が無い（注記に語が在るだけでは通さない）"
assert all("-S warning" in r for r in hits), f"{wf}: shellcheck の深さ（-S warning）がローカルの検査と揃っていない: {hits}"
# **走らせるのは main と release/** への push と手での起動。** push のブランチの絞りが外れると wip の push のたびに全部が走り、main が外れると
# 取り込みのコマンド（--land）がローカルの検証で入れた main で CI が起きず、release/** が外れると release/* のブランチへの push で起きない。
# 鍵の on は YAML 1.1 の真偽値の綴りなので、PyYAML は True の鍵として読む（GitHub は文字列の on として読む）
on = doc.get("on", doc.get(True))
want_on = {"push": {"branches": ["main", "release/**"]}, "workflow_dispatch": None}
assert on == want_on, f"{wf}: 起動する条件が main と release/** への push と手での起動だけの形（{want_on}）でない: {on}"
# **同じブランチで待つ run は 1 つまで、走っている run は止めない。** 外れると main の --land が続いた日に待ちの列が積み上がる（2026-10-16 に
# 10 本並んだ）。cancel-in-progress を true にすると、入れた後の赤を見つける run が次の push で毎回止まる
want_conc = {"group": "test-${{ github.ref }}", "cancel-in-progress": False}
assert doc.get("concurrency") == want_conc, f"{wf}: 同じブランチで待つ run を 1 つにする形（{want_conc}）でない: {doc.get('concurrency')}"
assert {"test", "pytest"} <= set(jobs), f"{wf}: job の test・pytest が揃っていない（{sorted(jobs)}）"
def step(name):
    got = [s for s in steps if s.get("name") == name]
    assert len(got) == 1, f"{wf}: 段 {name} がちょうど 1 つでない（{len(got)} 個）"
    return got[0]
def matrix(job):
    return (jobs[job].get("strategy") or {}).get("matrix") or {}
# **見送り自体を無くすツールはどの OS にも同じ版で入れる。** OS の条件（if:）を付けると、条件から外れた OS で tests/run.sh の中の
# shellcheck が見送りになり、SKIP_ALLOW に無い名前なので赤になる——黙って緑には戻らないが、原因が遠い
inst = [s for s in steps if re.fullmatch(r"python -m pip install shellcheck-py==[0-9][0-9.]*", str(s.get("run", "")))]
assert inst, f"{wf}: shellcheck を版を固定して入れる段（run: python -m pip install shellcheck-py==<版>）が無い"
assert not any("if" in s for s in inst), f"{wf}: shellcheck を入れる段に OS の条件（if:）が付いている: {inst}"
# **workflow の書き方の検査（actionlint）を回す段が在る。** 版を固定して入れ、台本（scripts/actionlint.sh）を回す。台本が版を照合し、
# 用意できない（終わりの値 3）も赤になる。段が消えると、重複した key などを見るのはローカルの軽い検査（uv の在る機械）だけになる
al = step("actionlint")
assert re.fullmatch(r"python -m pip install actionlint-py==[0-9][0-9.]*\nbash scripts/actionlint\.sh\n?", str(al.get("run", ""))) \
    and "continue-on-error" not in al, f"{wf}: actionlint の段が、版を固定して入れて scripts/actionlint.sh を回す形でない: {al}"
# **モジュールの依存の向きの検査（Tach）を回す段が在る。** 版を固定して入れ、台本（scripts/tach.sh）を回す。台本が版を照合し、用意できない
# （終わりの値 3）も赤になる。段が消えると、tach.toml の向きを見るのは同じ版の tach が PATH に在る機械の軽い検査だけになる（タスク 9947df）
tc = step("tach")
assert re.fullmatch(r"python -m pip install tach==[0-9][0-9.]*\nbash scripts/tach\.sh\n?", str(tc.get("run", ""))) \
    and "continue-on-error" not in tc, f"{wf}: tach の段が、版を固定して入れて scripts/tach.sh を回す形でない: {tc}"
rs = step("tests/run.sh")
want = {"name": "tests/run.sh", "shell": "bash",
        "env": {"FAIL_ON_SKIP": "1", "SKIP_ALLOW": "${{ matrix.skip_allow }}"},
        "run": "bash tests/run.sh"}
assert rs == want, (f"{wf}: tests/run.sh の段が、見送りを失敗に数えて OS ごとの許しの一覧を渡す形（{want}）と違う——"
                    f"env の値・run: の頭の代入・shell:・if:・continue-on-error: のどれでも見送りが黙って緑になる: {rs}")
assert any(s is rs for s in jobs["test"]["steps"]), f"{wf}: tests/run.sh の段が test の job に無い"
oses = matrix("test").get("os")
assert isinstance(oses, list) and oses, f"{wf}: test の matrix の os が一覧でない: {oses}"
# 許しの一覧（include）は OS ごとに 1 件ずつ skip_allow を持つ。無いと matrix.skip_allow が空になり、上の段の SKIP_ALLOW も
# 空のまま通る（両方の job から include が消えても、下の「同じ物か」は None is None で真になる）
inc = matrix("test").get("include")
assert isinstance(inc, list) and all(isinstance(e, dict) and isinstance(e.get("skip_allow"), str) for e in inc) and \
    sorted(e.get("os") for e in inc) == sorted(oses), (
    f"{wf}: test の matrix の include が、OS（{oses}）ごとに 1 件ずつ skip_allow を持つ一覧でない: {inc}")
# 錨（&os・&skip_allow）を引いた値は、PyYAML では錨の物と同じオブジェクトになる。写しは値が今同じでも片方だけ直るので、同じ物かで見る
assert matrix("pytest").get("os") is oses and matrix("pytest").get("include") is matrix("test").get("include"), (
    f"{wf}: pytest の job が test の os と許しの一覧を錨（*os・*skip_allow）で引いていない——写しは片方だけ直る: {matrix('pytest')}")
# job の頭の if: と continue-on-error: は全 job で禁じる（skipped の job も、落ちても緑の job も、失敗に数えられない）。段の continue-on-error: も同じ
for name, j in jobs.items():
    assert not ({"if", "continue-on-error"} & set(j)), f"{wf}: job {name} の頭に if: か continue-on-error: が在る（その job の検査ごと外れる）: {sorted(j)}"
assert not any("continue-on-error" in s for s in steps), f"{wf}: continue-on-error: の段が在る（落ちても緑になる）"
# pytest のチェック（tests/py/fence.py）も同じ許しの一覧で宣言つきの見送りを許す——同じ matrix の値を渡し、写しを持たない
ps = step("root pytest")
assert (ps.get("env") or {}).get("SKIP_ALLOW") == "${{ matrix.skip_allow }}", (f"{wf}: pytest の段が OS ごとの許しの一覧"
    f"（SKIP_ALLOW: ${{{{ matrix.skip_allow }}}}）を渡していない——Windows の宣言つきの見送りが失敗に数えられる／固定の値だと他の OS で許しすぎる: {ps}")
# **works の試験の全段を回す job。** 見るのは要の 3 つだけ（2026-10-09 の掃除: 段の並びを丸ごと写して見ていた頃は、版の上げや
# 段の足し引きのたびに写しも直すだけで、捕まえた食い違いは無かった）: 全履歴を取る（works の試験は git の全履歴を引く）・
# 見送りを失敗に数える（FAIL_ON_SKIP=1）・組（shard）の番号を 0..N-1 で欠けなく並べ、N を段の WORKS_SHARD の「/N」と揃える
# （欠けた組のモジュールはどの runner でも回らない）
assert "works" in jobs, f"{wf}: works の試験の全段を回す job works が無い（{sorted(jobs)}）"
wsteps = jobs["works"].get("steps") or []
wco = [s for s in wsteps if str(s.get("uses", "")).split("@")[0] == "actions/checkout"]
assert len(wco) == 1 and (wco[0].get("with") or {}).get("fetch-depth") == 0, f"{wf}: works の job が全履歴（fetch-depth: 0）で取っていない: {wco}"
wrun = [s for s in wsteps if s.get("run") == "sh works/tests/run.sh"]
assert len(wrun) == 1, f"{wf}: works の job に works/tests/run.sh を回す段がちょうど 1 つ無い: {wsteps}"
wenv = wrun[0].get("env") or {}
assert wenv.get("FAIL_ON_SKIP") == "1", f"{wf}: works の段が見送りを失敗に数えていない（FAIL_ON_SKIP: \"1\"）: {wrun[0]}"
wshards = matrix("works").get("shard")
assert isinstance(wshards, list), f"{wf}: works の job の matrix に組の一覧（shard: [0, 1, ...]）が無い: {matrix('works')}"
assert wshards == list(range(len(wshards))) and len(wshards) >= 2, f"{wf}: works の組の一覧 {wshards} が 0..N-1 の並びでない"
assert wenv.get("WORKS_SHARD") == f"${{{{ matrix.shard }}}}/{len(wshards)}", (
    f"{wf}: works の段の WORKS_SHARD が組の数 {len(wshards)} と揃っていない: {wrun[0]}")
# **配る形の標準（docs/standards/plugin-manifest.md）は validate の job だけが見る**（公式の検査に claude が要るので tests/run.sh では回さない）。
# job か段が消えると標準の検査が黙って消え、版を固定せずに入れると Anthropic が警告を足した日に commit と関わりなく赤になる
assert "validate" in jobs, f"{wf}: 公式の検査で配る形を見る job validate が無い（{sorted(jobs)}）"
vs = step("claude plugin validate")
assert any(s is vs for s in jobs["validate"].get("steps") or []) and vs.get("run") == "python tests/plugin-validate.py", (
    f"{wf}: validate の job に tests/plugin-validate.py を回す段が無い: {vs}")
# 入れ方は .github/actions/install-claude に 1 つだけ置き、test.yml（版を固定）と claude-latest.yml（latest）が版を渡して使う
assert any(s.get("uses") == "./.github/actions/install-claude"
           and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", str((s.get("with") or {}).get("version", "")))
           for s in jobs["validate"]["steps"]), f"{wf}: validate の job が claude を版を固定して（.github/actions/install-claude に version: x.y.z）入れていない"
ia = yaml.safe_load((pathlib.Path(sys.argv[1]) / ".github" / "actions" / "install-claude" / "action.yml").read_text(encoding="utf-8"))
ia_steps = (ia.get("runs") or {}).get("steps") or []
assert (ia.get("runs") or {}).get("using") == "composite" and any(
    re.search(r"npm install -g [^\n]*\"@anthropic-ai/claude-code@\$\{CLAUDE_VERSION\}\"", str(s.get("run", "")))
    and (s.get("env") or {}).get("CLAUDE_VERSION") == "${{ inputs.version }}" for s in ia_steps), (
    f".github/actions/install-claude: 渡された版（inputs.version を env の CLAUDE_VERSION にして）の claude を npm で入れていない: {ia_steps}")
# **依存先の名前の照合（convergence-loops/scripts/dep-names.py）は dep-names の job だけが回す。** job か段が消えると照合が黙って消え、
# 依存先を commit で固定せずに取ると、相手が改名した日に commit と関わりなく main が赤になる（固定する訳は test.yml のその job の上の注）
assert "dep-names" in jobs, f"{wf}: 依存先の名前を照合する job dep-names が無い（{sorted(jobs)}）"
ds = step("dep-names")
assert any(s is ds for s in jobs["dep-names"].get("steps") or []) and re.fullmatch(
    r"python convergence-loops/scripts/dep-names\.py --toolkit \S+/plugins/pr-review-toolkit", str(ds.get("run", ""))), (
    f"{wf}: dep-names の job に convergence-loops/scripts/dep-names.py を回す段が無い: {ds}")
dep = [s.get("with") or {} for s in jobs["dep-names"]["steps"]
       if (s.get("with") or {}).get("repository") == "anthropics/claude-plugins-official"]
assert len(dep) == 1 and re.fullmatch(r"[0-9a-f]{40}", str(dep[0].get("ref", ""))), (
    f"{wf}: dep-names の job が依存先（anthropics/claude-plugins-official）を commit の SHA（40 桁）で固定して取っていない: {dep}")
# **engine が走らせる宣言は CI の段の写し**（ローカルは pytest を uv で入れ、CI は pip で入れるので語は揃わない）。名前だけ突き合わせる
# ——宣言に在って CI に無い段は、CI が回していない物を engine だけが回している。逆向き（CI の段を宣言が持たない）は許す:
# shellcheck は CI だけが段として回し、ローカルでは tests/run.sh が在れば回す任意のツール
named = {s["name"] for s in steps if "name" in s and "run" in s}
decl = json.loads((pathlib.Path(sys.argv[1]) / ".review-checks.json").read_text(encoding="utf-8"))
missing = sorted({s["name"] for s in decl["suite"]} - named)
assert not missing, f".review-checks.json の段 {missing} が {wf} の run を持つ段（{sorted(named)}）に無い"
print("CI_LINT_OK")
PYCI
    # 最新の claude の週 1 回の検査（claude-latest.yml）は main を止めない形のままか。push で起動したり、test.yml に混ぜたりすると、
    # Anthropic が警告を足した日に commit と関わりなく main が赤になる（足した訳は claude-latest.yml の頭の注）
    expect_output 0 "CLAUDE_LATEST_OK" "最新の claude で配る形の検査を回す workflow が、定期と手での起動だけで起き、読むだけの権限で、@latest の claude を入れて tests/plugin-validate.py を回し、依存先の今の main と呼んでいる名前を照合する" \
        "$PY_BIN" - "$ROOT" <<'PYLATEST'
import pathlib, re, sys
import yaml
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
wf = pathlib.Path(sys.argv[1]) / ".github" / "workflows" / "claude-latest.yml"
doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
# PyYAML（YAML 1.1）は鍵の on を真偽の True として読む
on = doc.get("on", doc.get(True)) or {}
assert isinstance(on, dict) and set(on) == {"schedule", "workflow_dispatch"}, f"{wf}: 起動が定期と手での起動だけでない: {on}"
assert doc.get("permissions") == {"contents": "read"}, f"{wf}: 権限が読むだけでない: {doc.get('permissions')}"
steps = [s for j in (doc.get("jobs") or {}).values() for s in j.get("steps") or []]
runs = [str(s.get("run", "")) for s in steps]
assert any(s.get("uses") == "./.github/actions/install-claude" and (s.get("with") or {}).get("version") == "latest" for s in steps), (
    f"{wf}: claude を @latest で入れていない（.github/actions/install-claude に version: latest）")
assert any(re.search(r"(^|\s)python tests/plugin-validate\.py(\s|$)", r) for r in runs), f"{wf}: tests/plugin-validate.py を回していない"
# 依存先の今の main と、呼んでいる名前を照合する（test.yml の dep-names の job は依存先を固定するので、相手の改名はここでしか拾わない）
assert any(re.search(r"(^|\s)python convergence-loops/scripts/dep-names\.py --toolkit ", r) for r in runs), f"{wf}: convergence-loops/scripts/dep-names.py を回していない"
dep = [s.get("with") or {} for s in steps if (s.get("with") or {}).get("repository") == "anthropics/claude-plugins-official"]
assert dep and not any("ref" in w for w in dep), f"{wf}: 依存先（anthropics/claude-plugins-official）を今の main で取っていない（ref を書くと固定になる）: {dep}"
assert "secrets." not in wf.read_text(encoding="utf-8"), f"{wf}: secrets を使っている（読むだけの検査には要らない）"
print("CLAUDE_LATEST_OK")
PYLATEST
else
    skip_check "CI の設定のチェック" "pyyaml: YAML の読み手（PyYAML）がローカルに無い（CI はどの OS にも入れる）"
fi

# ---- attention のコマンドの本文と README: 機械の出力語を同じ綴りで持つ（絵の例が規則を通るかは figure-check の pass が /what-am-i-doing のコマンドの本文から読む） ----
# /catchup は 2026-10-15 から HTML のページを機械が描き、AI はフィールドの JSON だけを書く。端末の枠（飛び先・言語名）と絵の検査を
# 使うのは /what-am-i-doing だけになったので、その語は /what-am-i-doing のコマンドの本文と README に。/catchup の側は、AI が材料から
# 読む語（取り込み先など）と、描く口（--render・ATTENTION_CATCHUP_OPEN）をコマンドの本文・README・仕様書が同じ綴りで持つ
expect_output 0 "DOC_WORDS_OK" "コマンドの本文 2 本と README と仕様書が、機械の出力行の語（/what-am-i-doing のジャンプ先・言語名・figure-check.py、/catchup の取り込み先・上に積む・依頼先の候補・自分の痕跡以降に変わった file・--render・ATTENTION_CATCHUP_OPEN）を同じ綴りで持つ（綴り違いは AI が探せない）" \
    "$PY_BIN" - "$ROOT" <<'PY'
import sys, pathlib, ast, re, importlib.util
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
def read(n):
    p = root / n
    if p.is_dir():  # スキルは本文と別ファイル（references/）を合わせて 1 つのコマンドの本文と見る（語はどちらに在ってもよい）
        return "\n".join(f.read_text(encoding="utf-8") for f in [p / "SKILL.md", *sorted((p / "references").glob("*.md"))])
    return p.read_text(encoding="utf-8")
docs = {n: read(n) for n in
        ["attention/skills/catchup", "attention/skills/what-am-i-doing", "attention/README.md",
         "attention/docs/catchup-spec.md"]}
others = docs.keys() - {"attention/skills/what-am-i-doing"}  # /what-am-i-doing は PR の材料を持たない
frames = {"attention/skills/what-am-i-doing", "attention/README.md"}  # 端末に枠と絵を出すのは /what-am-i-doing だけ
# 語は機械の側から引く。機械が語を変えたら、文書が古い語のままでは赤になる（試験に語を写すだけだと、両方が古いまま緑）
def strings(rel):
    """機械の出力の元になる字。文字列リテラル（f-string の地の字も入る）で、docstring と comment は入れない"""
    tree = ast.parse((root / rel).read_text(encoding="utf-8"))
    docstr = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstr]
def spoken(word, rels):
    """rels はファイル 1 つか、その組（/catchup は入口の catchup.py と lib/catchup_*.py に分けてある）"""
    rels = (rels,) if isinstance(rels, str) else rels
    assert any(word in t for rel in rels for t in strings(rel)), f"{rels} の出力に「{word}」が無い（機械が語を変えたなら文書も直す）"
    return word
CU = ("attention/scripts/catchup.py",
      *sorted(str(p.relative_to(root)) for p in (root / "attention/scripts/lib").glob("catchup_*.py")))
CF = "attention/scripts/lib/changeframe.py"   # 変更の枠（飛び先の行）を描く部品
FL = "attention/scripts/lib/filelang.py"      # 拡張子ごとの表（枠の見出しの言語名）。ほかの部品を読まないので、ファイルから直に読める
_s = importlib.util.spec_from_file_location("filelang", root / FL); fl = importlib.util.module_from_spec(_s); _s.loader.exec_module(fl)
lang = fl.lang_tag("a.py").replace(fl.fence_lang("a.py"), "X")   # 枠の見出しの（言語名 X）。X は highlight.js の名前の置き場
assert lang != fl.lang_tag("a.py") and "X" in lang, lang
open_env = re.search(r'^OPEN_ENV = "([^"]+)"', (root / "attention/scripts/lib/vscode_view.py").read_text(encoding="utf-8"), re.M).group(1)
assert (root / "attention/scripts/figure-check.py").is_file()
for word, files in [(spoken("ジャンプ先", CF), frames), ("figure-check.py", frames), (lang, frames), (spoken("取り込み先", CU), others),
                    (spoken("上に積む", CU), others), (spoken("依頼先の候補", CU), others), (spoken("自分の痕跡以降に変わった file", CU), others),
                    (spoken("--render", CU), others), (open_env, others)]:
    for f in files:
        assert word in docs[f], f"{f}: 「{word}」が無い"
print("DOC_WORDS_OK")
PY

expect_output 0 "DOC_NUMBERS_OK" "仕様書のセクション 7 の上限の表が、機械の定数と同じ数値を持つ（数値の正本は仕様書。ずれたら片方が古い）" \
    "$PY_BIN" - "$ROOT" <<'PYNUM'
import sys, pathlib, importlib.util
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
spec = (root / "attention/docs/catchup-spec.md").read_text(encoding="utf-8")
table = spec[spec.index("## 7."):spec.index("## 8.")]
sys.path.insert(0, str(root / "attention/scripts"))
sys.path.insert(0, str(root / "attention/scripts/lib"))   # 枠の部品 changeframe は同じ lib/ の eawidth・filelang・gitdiff を読む
def load(name, rel):
    s = importlib.util.spec_from_file_location(name, root / rel); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
cf = load("changeframe", "attention/scripts/lib/changeframe.py")
cu = load("catchup", "attention/scripts/catchup.py")
for label, value in [("本文", f"{cu.catchup_body.BODY_CAP} 行"), ("冒頭", f"{cu.catchup_body.ISSUE_HEAD_LINES} 行"), ("件数", f"{cu.catchup_body.ISSUE_CAP} 件"),
                     ("スレッド", f"{cu.catchup_threads.THREAD_BODY_CAP} 行"), ("1 file", f"{cf.FRAME_FILE_CAP} 行"), ("合計", f"{cf.FRAME_TOTAL_CAP} 行"),
                     ("指摘の件数", f"{cu.catchup_threads.THREAD_CAP} 件"), ("依頼の出来事", f"{cu.catchup_judge.REQUEST_WINDOW} 件"), ("帯", f"{cf.FRAME_WIDTH} 桁"), ("畳む", f"{cf.FRAME_WHOLE} 行"),
                     ("残す", f"{cf.FOLD_KEEP} 行"), ("散文", f"前後 {cf.PROSE_CONTEXT} 行"), ("指摘の前後", f"前後 {cu.catchup_threads.THREAD_CONTEXT} 行"),
                     ("まとめる間", f"{cf.FRAME_GAP} 行")]:
    assert value in table, f"仕様書のセクション 7 に {label} の {value} が無い"
print("DOC_NUMBERS_OK")
PYNUM

# 文書が名指しする機械の定数の実在検査。見る口は scripts/doc-symbols.py の 1 本（軽い検査でも回し、main に入る前に止める。
# 決まりと、外の名に出典の URL で印を付ける書き方はその頭。2026-12-06、タスク 1a899f でこの台本の中から移した）
expect_output 0 "DOC_SYMBOLS_OK" "文書が名指しする機械の定数が実在する（改名で片方だけ動かない）" \
    "$PY_BIN" "$ROOT/scripts/doc-symbols.py" "$ROOT"

# **宣言した下限と、CI が測る版を機械で突き合わせる。** 版を固定した周に、固定と宣言を結ぶ検査を足さなかった
# ——README を上げれば CI は古い版を測り続け、workflow だけ上げれば宣言した下限を誰も測らなくなる。どちらも
# 赤くならない（実測 2026-09-13: tests/run.sh に python-version を照合する行が 0 件）。近傍の doc-symbols（scripts/doc-symbols.py）が
# 同型の突合（文書の名指しする定数の実在）を既に持っており、そこに揃える。
cat > "$WORK/py-floor.py" <<'PYFLOOR'
import re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
wf = (root / ".github/workflows/test.yml").read_text(encoding="utf-8")
m = re.search(r'python-version:\s*"([0-9.]+)"', wf)
if not m:
    print("NG .github/workflows/test.yml に python-version の固定が無い"); sys.exit(1)
ci = m.group(1)
readme = (root / "convergence-loops/README.md").read_text(encoding="utf-8")
want = [ln for ln in readme.splitlines() if "**Required**" in ln]
if not want:
    print("NG convergence-loops/README.md に「**Required**」の行が無い（宣言した下限が読めない）"); sys.exit(1)
# **一致箇所が 1 つであることまで見る。** `want[0]` だけを見ていたので、宣言が 2 行に増えた周は
# 2 行目が誰にも測られないまま食い違える——「最初の一致だけを見る」は母数を 1 に決め打つのと同じ。
if len(want) != 1:
    print(f"NG README.md の「**Required**」の行が {len(want)} 行ある（宣言は 1 か所に。"
          f"どれが正本か決まらないまま片方だけ測ることになる）: {[w[:60] for w in want]}"); sys.exit(1)
if f"**{ci} or later**" not in want[0]:
    print(f"NG CI が測る版 {ci} と README の宣言が食い違う: {want[0][:120]}"); sys.exit(1)
# **workflow は全部見る。** test.yml だけを見ていた頃、週 1 回の全腕（2026-12-06 に消した mutation.yml）の版を上げ下げしても赤くならなかった。
# 版の書き方は引用符の有無・単引用符・一覧（[..]）のどれでも拾い、setup-python を使うのに版を読めない workflow は赤にする
# （二重引用符の形だけを拾っていた頃は、ほかの書き方の workflow を黙って飛ばした）
for f in sorted(list((root / ".github/workflows").glob("*.yml")) + list((root / ".github/workflows").glob("*.yaml"))):
    body = f.read_text(encoding="utf-8")
    vals = []
    for raw in re.findall(r"python-version:\s*(.+)", body):
        vals += re.findall(r"[0-9]+(?:\.[0-9]+)+", raw) or ["<読めない: " + raw.strip()[:30] + ">"]
    if "setup-python" in body and not vals:
        print(f"NG {f.name} は setup-python を使うのに python-version を読めない"); sys.exit(1)
    for v in vals:
        if v != ci:
            print(f"NG {f.name} の python-version {v} が test.yml（README の宣言）の {ci} と違う"); sys.exit(1)
# **写した側まで数えるチェックは、ここには置かない。** 一度置いたが、**発火しえない形だった**——語（「名乗る下限」）で
# 母数を取る走査を足した同じ周に、その語を含む注記の側を書き替えてしまい、母数が 0 になった。にもかかわらず
# コメントは「母数はこの下限を名乗る箇所すべて」と名乗っていた（実測 2026-09-13: 判定者が、語の出現が
# run.sh 自身の 2 行だけであることを grep で示した）。**発火しえないチェックは、無いチェックより悪い**——守られていると
# 誤認させる。母数を「実装より広い範囲を名乗る箇所の一覧」で取る形は、その一覧を誰がどう作るかが未決なので
# （台帳の held）、決まるまでチェックを置かない。今そこに残る 3.9 の言及はいずれも過去形の経緯（「下限が 3.9 だった頃」）で、
# 宣言ではない。
print("PY_FLOOR_OK")
PYFLOOR
expect_output 0 "PY_FLOOR_OK" "README が宣言した Python の下限と、CI が測る python-version が一致する（片方だけ動かすと赤）" \
    "$PY_BIN" "$WORK/py-floor.py" "$ROOT"
mkdir -p "$WORK/pyf/.github/workflows" && mkdir -p "$WORK/pyf/convergence-loops" && cp "$CL/README.md" "$WORK/pyf/convergence-loops/" && cp "$ROOT/.github/workflows/test.yml" "$WORK/pyf/.github/workflows/" \
    && printf 'jobs:\n  m:\n    steps:\n      - uses: actions/setup-python@v5\n        with:\n          python-version: "3.11"\n' > "$WORK/pyf/.github/workflows/other.yml"
expect_output 1 "NG other.yml の python-version 3.11" "test.yml 以外の workflow の python-version も README の下限と突き合わせる" \
    "$PY_BIN" "$WORK/py-floor.py" "$WORK/pyf"
printf 'jobs:\n  m:\n    steps:\n      - uses: actions/setup-python@v5\n        with:\n          python-version: 3.11\n' > "$WORK/pyf/.github/workflows/other.yml"
expect_output 1 "NG other.yml の python-version 3.11" "引用符の無い python-version も拾う" \
    "$PY_BIN" "$WORK/py-floor.py" "$WORK/pyf"
rm "$WORK/pyf/.github/workflows/other.yml"
printf 'jobs:\n  m:\n    strategy:\n      matrix:\n        py: [x]\n    steps:\n      - uses: actions/setup-python@v5\n        with:\n          python-version: ${{ matrix.py }}\n' > "$WORK/pyf/.github/workflows/m.yaml"
expect_output 1 "NG m.yaml の python-version" "版を読めない workflow（.yaml・matrix の式）は黙って飛ばさず赤" \
    "$PY_BIN" "$WORK/py-floor.py" "$WORK/pyf"

# **試験の置き場に、件数の定数を置かせない。** 試験の件数の定数（EXPECTED_CHECKS・EXPECTED_TESTS など）は 2026-11-18 にやめた
# （持ち主の決め。docs/reform/ledger.md）。下限（`-lt` / `>=`）の突合は上げ忘れも下げ忘れも黙って通し、等値の突合は試験を足すたびに
# 数を直させる。残っていた到達の一覧（graphloops の VOCAB_REACHED・EXPECTED_SIM_REACHED。等値の突合の形をここで縛っていた）は、
# 2026-12-06 に graphloops のプラグインと一緒に消え、突合を縛る表（FORMS）も外した。
# 母数は宣言から取る: 検査の置き場（tests の下）に在る整数の定数を全部数え、理由の表（NOT_RATCHET）に無い名前が 1 つでも在れば赤
# ——**残すなら理由を書く**。件数の定数を新しく足すとここで赤になる（終わりの行の照合で置き換える）
cat > "$WORK/ratchet.py" <<'RATCHET'
import re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
NOT_RATCHET = {
    "COLDREAD_SKIP": "子へ渡す環境変数の既定値",
    "MIN": "table-copies.py が『並べ直し』と見なす語数の閾値",
    "NUM": "catchup の分岐表の期待値（switch-case の網羅で、件数のラチェットではない）",
    "NOW": "works-dispatch の試験が固定する今の時刻（Unix 時刻）。件数の突合ではない",
    "T0": "works-dispatch の試験が固定する会話の処理が起きた時刻（Unix 時刻）。件数の突合ではない",
    "CHUNK": "works-dispatch の dispatch/tests/parallel.py が 1 つのプロセスで回す試験の数の上限（速さの寸法）。件数の突合ではない",
    "ME": "works-dispatch の試験の中の、この会話の処理の番号（pid）。件数の突合ではない",
    "SKILL_MAX": "tests/skill-descriptions-case.py の SKILL.md の description の字数の上限（Agent Skills の仕様の 1,024 字）。件数の突合ではない",
    "LISTING_MAX": "tests/skill-descriptions-case.py の description と when_to_use の合わせた字数の上限（Claude Code の一覧の 1,536 字）。件数の突合ではない",
    "BODY_LINES_LIMIT": "tests/skill-body-case.py の本文の行数の上限（スキルの書き方の標準の決まり 1）。件数の突合ではない",
    "TOC_OVER": "tests/skill-body-case.py が別ファイルに目次を求める行数（スキルの書き方の標準の決まり 5）。件数の突合ではない",
    "TOC_HEAD": "tests/skill-body-case.py が目次を探す頭の行数（スキルの書き方の標準の決まり 5）。件数の突合ではない",
    "RUNS": "tests/ci-watch.py が workflow ごとに読む run の数（この中に緑が無ければ最後の緑を別に引く）。件数の突合ではない",
    "OFTEN": "tests/ci-watch.py が ADR 0077 の見直す条件に使う、週の赤の回数の閾値（週に 2 回より多ければ持ち主に問う）。件数の突合ではない",
    "RUN_DONE": "tests/run.sh の頭の done-guard の印（最後の行まで来た回だけ 1 を立てる）。件数の突合ではない",
    "GIB": "works-dispatch の dispatch/tests/test_disk.py がディスクの空きの寸法に使う 1 GiB のバイト数。件数の突合ではない",
}
DECLARED = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=\s*[0-9]+", re.M)
universe = {}
for f in sorted(root.rglob("*.py")) + sorted(root.rglob("*.sh")):
    # **区切りは `/` に正規化する。** `str(f)` は Windows で `tests\\run.sh` になり、区切りを字で比べる除外が効かない
    # （実測 2026-09-14: commit b64936d の windows-latest だけ赤。除外は parts で見て、出す名前は as_posix にする）
    rel = f.relative_to(root).as_posix()
    # works は自分の試験の一式（works/tests/run.sh）を持ち、ここのチェックを使わないので走査の外（2026-10-09 の掃除: works の
    # 整数の定数を 1 つずつ NOT_RATCHET に理由つきで足すだけで、突合の要る物は 1 つも無かった）
    if ".git" in f.relative_to(root).parts or "node_modules" in f.relative_to(root).parts or f.relative_to(root).parts[0] == "works":
        continue
    body = f.read_text(encoding="utf-8", errors="replace")
    if "tests" in f.relative_to(root).parts:
        for name in DECLARED.findall(body):
            universe.setdefault(name, []).append(rel)
if not universe:
    print("NG 検査の置き場に整数の定数が 1 つも見つからない（走査が空回り）")
    sys.exit(1)
unclaimed = {n: w for n, w in universe.items() if n not in NOT_RATCHET}
if unclaimed:
    for n, w in sorted(unclaimed.items()):
        print(f"NG {n}（{', '.join(w)}）が NOT_RATCHET に無い"
              "——試験の件数の定数なら置かずに終わりの行の照合で置き換え、違うなら理由を書け")
    sys.exit(1)
stale = sorted(set(NOT_RATCHET) - set(universe))
if stale:
    print(f"NG NOT_RATCHET に、もう宣言が無い名前が残っている（{stale}）——消したら表からも消せ")
    sys.exit(1)
print(f"RATCHET_OK（検査の置き場の整数の定数 {len(universe)} 名・理由つきで対象外 {len(NOT_RATCHET)} 名）")
RATCHET
expect_output 0 "RATCHET_OK" "検査の置き場の整数の定数は、どれも理由つきで、試験の件数の定数が無い" \
    "$PY_BIN" "$WORK/ratchet.py" "$ROOT"

# **子の出力を文字で読むなら encoding を明示しろ。** Windows の既定は cp1252（日本語 Windows なら cp932）で、
# このリポジトリの子プロセスはほぼ日本語を出す——`text=True` だけ付けると UnicodeDecodeError で落ちる。
# 同じ欠陥をこのリポジトリは既に 2 度直しており（出力ストリームの reconfigure、検査の subprocess）、
# **3 度目を新しいチェック自身がやった**（実測 2026-09-13: 今日足した doc-cli.py が windows-latest だけで落ちた。
# 知識はリポジトリに在ったのに、新しい場所に適用されなかった）。母数を機械で持つ。
# バイトで読む呼び（text= を付けない）は対象外——復号が起きないので既定コーデックに依らない。
cat > "$WORK/sub-encoding.py" <<'SUBENC'
import ast, re, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
# **構文は ast で見る。** 自作の正規表現で `subprocess.…(…)` を拾っていたとき、括弧の入れ子を 1 段しか
# 許さず、`str(pathlib.Path(x).resolve())` を含む呼びが母数から静かに落ちた（実測 2026-09-13:
# AST で 68 件・正規表現で 67 件。落ちた 1 件は graphloops/tests/simulate.py の `Run.cmd` で、
# **チェックが防ぐと名乗った当の事故（台本の全 engine 呼びを通す 1 行）が母数の外**だった）。
# 同じ差分の table-copies.py は同種の走査を ast で解いている——定番解はこの中に在った。
RUNNERS = ("run", "check_output", "Popen")
bad = []
# **区切りは `/` に正規化する。** `str(p)` は Windows で `\\` になるので `".git/" in str(p)` が
# 一致せず、除外したはずの .git の中まで走査に入る（実測 2026-09-14: 同じ形が ratchet.py で
# windows-latest だけ赤くした。除外が効かない側は静かに母数が広がるので、緑のまま気づかない）
# works は CI を macOS だけで回し（.github/workflows/test.yml の works の job）、利用者も macOS の keychain でログインする
# ので、Windows の既定コーデックのチェックの外（2026-10-09 の掃除）
def skip(p):
    parts = p.relative_to(root).parts
    return ".git" in parts or "node_modules" in parts or parts[0] == "works"


files = [p for p in root.rglob("*.py") if not skip(p)]
if not files:
    print("NG 走査対象が 0 件（母数が取れていない）")
    sys.exit(1)
calls = 0
textual = 0
for p in files:
    src = p.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(src)
    except SyntaxError:
        continue
    # **module の綴りを決め打ちしない。** `mod != "subprocess"` で見ていたとき、
    # `import subprocess as sp` → `sp.run(...)` が母数から静かに落ちた（実測 2026-09-14: 修正を
    # 残したまま破りに行って見つけた——チェックが名乗るのは「子の出力を文字で読む呼び」であって
    # 「subprocess と綴られた呼び」ではない）。import の別名を先に集める
    mods, funcs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {(a.asname or a.name) for a in node.names if a.name == "subprocess"}
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            funcs |= {(a.asname or a.name) for a in node.names if a.name in RUNNERS}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute):
            if f.attr not in RUNNERS or getattr(f.value, "id", "") not in mods:
                continue
        elif isinstance(f, ast.Name):
            if f.id not in funcs:
                continue
        else:
            continue
        calls += 1
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        textish = any(isinstance(kw.get(a), ast.Constant) and kw[a].value is True
                      for a in ("text", "universal_newlines"))
        # **母数と当たりの差を印字する。** 呼びの総数だけを出していたので、そのうち何件が
        # この不変条件の当たる面（文字で読む呼び）かが緑の顔からは見えなかった
        textual += 1 if textish else 0
        if textish and "encoding" not in kw:
            bad.append(f"{p.relative_to(root)}:{node.lineno}")
if not calls:
    print("NG subprocess の呼びが 1 件も見つからない（走査が空回り）")
    sys.exit(1)
# **書く側も見る。** 読む側だけを見ていたので、今日足したチェック 4 本が「合格の行に日本語を print する」
# ところで windows-latest だけ落ちた（実測 2026-09-13）——**チェックの名乗り（encoding を明示している）が、
# 測る面（読む側だけ）より広かった**。埋め込みの script は自分で標準出力を直せるので、そこを要求する。
# **母数は tests/run.sh のヒアドキュメントの 2 つの形**——ファイルに書く形（cat > "$WORK/<名前>" <<'<印>'）と、標準入力で
# 渡す形（"$PY_BIN" - <引数> <<'<印>'）。前者だけを数えていたとき、後者の 1 本（ENTRY_SURFACE_OK）が日本語の合格行を
# print して windows-latest だけで落ちた（実測 2026-09-26、run 36206449136）。`"$PY_BIN" -c` の 1 行形は数えない——
# 合格の出力は ASCII か、PYTHONIOENCODING=utf-8 を前置した呼びだけで、日本語を stdout に出す形はここに来ない。
# tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、tests/run.sh と部品を 1 本ずつ見る
# （heredoc はファイルをまたがない。tests/run.sh だけを見ると、部品の埋め込みの script が黙って母数から落ちる）
here, stdin_here = [], []
for sh in [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))]:
    rel = sh.relative_to(root).as_posix()
    run_sh = sh.read_text(encoding="utf-8")
    here += [(f"{rel} の {name}", tag, body) for name, tag, body in re.findall(r"cat > \"\$WORK/([\w.-]+)\" <<'(\w+)'\n(.*?)\n\2\n", run_sh, re.S)]
    stdin_here += [(f"{rel} の 標準入力の {m.group(1)}（{run_sh.count(chr(10), 0, m.start()) + 1} 行）", m.group(1), m.group(2))
                   for m in re.finditer(r"\"\$PY_BIN\" - [^\n]*<<'(\w+)'[^\n]*\n(.*?)\n\1\n", run_sh, re.S)]
if not here or not stdin_here:
    print(f"NG tests/run.sh と部品（tests/run/）の埋め込みの script を拾えない（ファイルに書く形 {len(here)} 本・標準入力の形 {len(stdin_here)} 本。走査が壊れている）")
    sys.exit(1)
for name, _tag, body in here + stdin_here:
    # **平坦な部分一致で見ない。** `"reconfigure" not in body` で見ていたとき、実コードを消して
    # コメントに語だけ残す退行が通った（実測 2026-09-13）——**呼びの形まで見る**。
    # 同じ commit が stdout-shape.py で潰した `"def bullet" not in t` と同型の穴だった。
    if not re.search(r"^\s*_s\.reconfigure\(encoding=", body, re.M):
        bad.append(f"{name}: 標準出力の encoding を直す呼びが無い"
                   "（Windows の既定 cp1252 で、日本語を print した時点で落ちる。語がコメントに在るだけでは足りない）")


def fixes_encoding(tree):
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "reconfigure"
               and any(k.arg == "encoding" for k in n.keywords) for n in ast.walk(tree))


# **同じ置き場の部品に寄せた呼びも辿る。** そのファイルの ast だけを見ていたとき、検証器 4 本が同じ try/except の
# reconfigure を隣の record_common.py の 1 つの関数に寄せられず、4 つの写しを持った（2026-10-26、タスク 4bd6d4・4bd18a）。
# チェックが名乗るのは「encoding を直す呼びが在る」で、「そのファイルに綴られている」ではない。辿るのは 1 段だけ——
# 起動の口のファイルが、同じ置き場の .py（直に起動したスクリプトの置き場は sys.path に入る。検証器は自分でも足す）から import した関数を呼び、
# その関数の本体が reconfigure(encoding=…) を直に呼ぶ形。import しただけで呼ばない形と、`from … import *` で取り込んだ形は受けない
helpers = {}
def sibling_fixers(path):
    if path not in helpers:
        names = set()
        if path.is_file():
            try:
                names = {n.name for n in ast.walk(ast.parse(path.read_text(encoding="utf-8", errors="replace")))
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and fixes_encoding(n)}
            except SyntaxError:
                pass
        helpers[path] = names
    return helpers[path]


def calls_sibling_fixer(p, tree):
    names, mods = set(), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and not n.level:
            fixers = sibling_fixers(p.parent / f"{n.module}.py")
            names |= {(a.asname or a.name) for a in n.names if a.name in fixers}
        elif isinstance(n, ast.Import):
            for a in n.names:
                fixers = sibling_fixers(p.parent / f"{a.name}.py")
                if fixers:
                    mods[a.asname or a.name] = fixers
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id in names:
            return True
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.attr in mods.get(f.value.id, ()):
            return True
    return False


# **起動の口を持つ .py も書く側に入れる。** 埋め込みの script だけを見ていたとき、単体の入口（2026-12-06 に消した tests/mutate.py）が
# 日本語を print して windows-latest だけで落ちた（実測: 25d6338 以降の Windows の run すべて）。母数は
# `if __name__ == "__main__"` を持ち、print か sys.stdout / sys.stderr に触れるファイル。呼びの形は ast で見る
entries = 0
via_helper = 0
for p in files:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        continue
    if not any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body):
        continue
    writes = any((isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print")
                 or (isinstance(n, ast.Attribute) and n.attr in ("stdout", "stderr") and getattr(n.value, "id", "") == "sys")
                 for n in ast.walk(tree))
    if not writes:
        continue
    entries += 1
    if fixes_encoding(tree):
        continue
    if calls_sibling_fixer(p, tree):
        via_helper += 1
        continue
    bad.append(f"{p.relative_to(root).as_posix()}: 起動の口を持ち標準出力に書くのに、encoding を直す呼び（reconfigure）が無い"
               "（同じ置き場から import して呼ぶ関数の中にも無い）")
if not entries:
    print("NG 起動の口を持つ .py が 1 本も見つからない（走査が空回り）")
    sys.exit(1)
if bad:
    for b in bad:
        print(f"NG {b}" if b.startswith(("tests/run.sh", "tests/run/")) or "起動の口" in b else f"NG {b}: 子の出力を文字で読むのに encoding が無い（Windows の既定 cp1252 で日本語が落ちる）")
    sys.exit(1)
print(f"SUB_ENCODING_OK（走査した呼び {calls} 件のうち文字で読む {textual} 件を突合／対象外 {calls - textual} 件: バイトで読むので既定コーデックに依らない"
      f"・{len(files)} ファイル・書く側 ファイルに書く形 {len(here)} 本・標準入力の形 {len(stdin_here)} 本と起動の口 {entries} 本〔うち同じ置き場の関数で直す {via_helper} 本〕）")
SUBENC
expect_output 0 "SUB_ENCODING_OK" "子の出力を文字で読む呼びは encoding を明示している（Windows の既定コーデックに依らない）" \
    "$PY_BIN" "$WORK/sub-encoding.py" "$ROOT"

# **名前表の要素を、読む側が文字列で並べ直していないこと。** 6 周目に閉じた塊のうち 4 つが同じ形だった
# ——engine か検証器が正本の集合を持つのに、読む側がその要素を手で並べ、**並べた側が本家より狭い**まま
# 誰も気づかない（値を足した周に、その 1 値だけ静かに腕の外へ落ちる）。1 件ずつ人が見つけていたので母数を機械で取る。
# **見るのは所属の判定（`x in (…)` / `not in`）だけ。** 素朴に「本家の部分集合である文字列の並び」を全部
# 落とすと 80 件出て、ほぼ全部が検査の中の普通のデータだった（実測 2026-09-13）——**チェックが自分の測るものより
# 広いことを名乗る**形になるので、今日それを 3 回直した当の周に作らない。
cat > "$WORK/table-copies.py" <<'TBLCOPY'
import ast, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])
MIN = 2  # 1 語の一致は普通の参照。2 語以上そろって初めて「並べ直し」と見なす


def members(node):
    """そのセクションから文字列の集合を取れるなら取る（tuple / list / set / dict の鍵 / 包む呼び出しの引数）。"""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        v = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        return set(v) if node.elts and len(v) == len(node.elts) else None
    if isinstance(node, ast.Dict):
        k = [x.value for x in node.keys if isinstance(x, ast.Constant) and isinstance(x.value, str)]
        return set(k) if node.keys and len(k) == len(node.keys) else None
    if isinstance(node, ast.Lambda):
        # **包む関数の中まで見る。** 表を `_tables("…", lambda: {…})` の形で例外境界の中へ入れた周に、
        # このチェックから 2 つの表が黙って落ちた（実測 2026-09-14: 母数 51 → 49。チェックの母数が狭くなった側は
        # 自分では赤くならないので、退行注入で気づいた）——同じ周の別の修正が、このチェックの面を削っていた
        return members(node.body)
    if isinstance(node, ast.Call):
        for a in node.args:
            m = members(a)
            if m:
                return m
    return None


def pick(globs):
    out = []
    for g in globs:
        out += [p for p in root.glob(g) if p.is_file()]
    return sorted(set(out))


owners = {}  # 正本を持つ側: 検証器と共有の部品の module 直下の大文字の名前表（engine の側は 2026-12-06 に graphloops と一緒に消えた）
declared = 0
# 検証器の側は、検証器 4 本（*-record.py）だけでなく、4 本が import する共有の部品 record_common.py も正本に入れる。doctor と research が
# 別々に持っていた表 THICKNESS・DECIDERS・GATE_VERDICTS がそこへ移り、*-record.py だけでは、名前表の宣言 98 個のうちこの 3 個が
# 黙って数の外に落ちていた（2026-10-26。works-dispatch のタスク 20261026-074948-504978）
# review-record.py の表と述語は、2026-12-08 に同じ置き場の部品 review_rules.py（ほかに review_checks.py・review_report.py）へ分けた
# （タスク a06813）。部品の置き場を足さないと、移った表 20 ほどが黙って母数の外に落ちる
OWNER_GLOBS = ["convergence-loops/scripts/*-record.py", "convergence-loops/scripts/record_common.py", "convergence-loops/scripts/review_*.py"]
# **正本の置き場ごとに 1 本は拾うこと。** 検証器が scripts/ から convergence-loops/scripts/ へ移った後も
# 古い glob のまま 0 本を拾い、検証器の表が黙って母数の外に落ちていた（declared の照合は、拾う数が 0 でも気づかない）
for g in OWNER_GLOBS:
    if not pick([g]):
        print(f"NG 正本の置き場 {g} から 1 本も拾えない（置き場が移ったのに glob が古い）")
        sys.exit(1)
for p in pick(OWNER_GLOBS):
    for n in ast.parse(p.read_text(encoding="utf-8")).body:
        if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id.isupper()):
            m = members(n.value)
            if m and len(m) >= MIN:
                declared += 1
                # **鍵はファイルと名前の組。** 名前だけを鍵にしていたとき、検証器 4 本が同じ名前の表を
                # 持つので後勝ちで潰れ、宣言 51 個のうち 10 個（VERDICT_FIELDS ほか）が黙って母数の外に
                # 落ちていた（実測 2026-09-14）——**チェックが名乗った面より狭い**形そのもの。
                owners[(p, n.targets[0].id)] = m
if not owners:
    print("NG 名前表が 1 つも取れない（母数が 0——走査が壊れている）")
    sys.exit(1)
if len(owners) != declared:
    print(f"NG 名前表の宣言 {declared} 個に対し、表に載ったのは {len(owners)} 個"
          "（鍵が潰れて母数が狭くなっている）")
    sys.exit(1)
bad = []
scanned = 0  # **数えるのは容れ物でなく当たり**——走査が空回りしても合格の顔にならないように
for p in pick(["convergence-loops/scripts/*.py", "scripts/*.py", "tests/*.py"]):
    src = p.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Compare) or not any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops):
            continue
        scanned += 1
        for comp in node.comparators:
            m = members(comp)
            if not m or len(m) < MIN:
                continue
            for (op, name), om in owners.items():
                if op != p and m <= om:
                    bad.append(f"{p.relative_to(root)}:{node.lineno}: {name}（{op.name} の {len(om)} 語）"
                               f"のうち {sorted(m)} を並べ直している——表から導け")
if bad:
    for b in sorted(set(bad)):
        print("NG " + b)
    sys.exit(1)
if not scanned:
    print("NG 走査したファイルが 0 件（このチェックは何も測っていない）")
    sys.exit(1)
print(f"TABLE_COPIES_OK（名前表の宣言 {declared} 個・表に載った {len(owners)} 個"
      f"・走査した所属の判定 {scanned} か所）")
TBLCOPY
expect_output 0 "TABLE_COPIES_OK" "名前表の要素を読む側が文字列で並べ直していない（並べた側だけ狭くなる形）" \
    "$PY_BIN" "$WORK/table-copies.py" "$ROOT"

# **全体を走査する照合 2 本が、違反の見本で赤になること。** 本物の木を走査する上の 2 本は、走査が黙って空回りしても
# 「母数 0」の歯止めのほかに赤になる入力が無く、照合が壊れても緑のまま気づけない（タスク 900eef の点検の台帳）。
# 一時の木に、緑になる最小の材料と、腕ごとに 1 つ違反を足した材料を置き、上で書き出した同じ照合の script を当てる。
# 表は 照合の script ごとに（腕の説明, 足す・替えるファイル〔None は消す〕, 終わりの値, 出力に要る字）
cat > "$WORK/scan-arms.py" <<'SCANARMS'
import pathlib, subprocess, sys, tempfile
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
work, which = pathlib.Path(sys.argv[1]), sys.argv[2]
# sub-encoding.py: run.sh と部品（tests/run/）の埋め込みの 2 つの形（ファイルに書く形・標準入力の形）と、encoding を付けた呼びと、直す起動の口
fix = "for _s in (sys.stdout,):\n    _s.reconfigure(encoding=\"utf-8\")\n"
run_sh = ("cat > \"$WORK/a.py\" <<'A'\nimport sys\n" + fix + "A\n"
          "\"$PY_BIN\" - x <<'B'\nimport sys\n" + fix + "B\n")
good_py = ("import subprocess, sys\nsys.stdout.reconfigure(encoding=\"utf-8\")\n"
           "subprocess.run([\"x\"], text=True, encoding=\"utf-8\")\n"
           "if __name__ == \"__main__\":\n    print(\"x\")\n")
helper = "import sys\ndef fix():\n    sys.stdout.reconfigure(encoding=\"utf-8\")\n"
# table-copies.py: 正本の置き場 2 つに名前表（検証器 2 本と共有の部品）、読む側は表と 1 語だけ重なる所属の判定
eng, rec, common, part, reader = ("convergence-loops/scripts/e-record.py", "convergence-loops/scripts/x-record.py",
                                  "convergence-loops/scripts/record_common.py", "convergence-loops/scripts/review_t.py", "tests/t.py")
TABLE = {
    "sub-encoding.py": ({"tests/run.sh": run_sh, "good.py": good_py}, [
        ("見本どおりなら緑", {}, 0, "SUB_ENCODING_OK"),
        ("別名の import で text=True だけの呼びは赤", {"bad.py": "import subprocess as sp\nsp.run([\"x\"], text=True)\n"}, 1,
         "bad.py:2: 子の出力を文字で読むのに encoding が無い"),
        ("埋め込みの script が reconfigure を語のコメントだけで持つと赤",
         {"tests/run.sh": run_sh.replace("    _s.reconfigure(encoding=\"utf-8\")\nA\n", "    pass  # _s.reconfigure(encoding=\nA\n")}, 1,
         "tests/run.sh の a.py: 標準出力の encoding を直す呼びが無い"),
        ("部品（tests/run/）の埋め込みの script も見る",
         {"tests/run/10-x.sh": run_sh.replace("    _s.reconfigure(encoding=\"utf-8\")\nA\n", "    pass\nA\n")}, 1,
         "tests/run/10-x.sh の a.py: 標準出力の encoding を直す呼びが無い"),
        ("起動の口が直さずに print すると赤", {"entry.py": "if __name__ == \"__main__\":\n    print(\"x\")\n"}, 1,
         "entry.py: 起動の口を持ち標準出力に書くのに"),
        ("同じ置き場の関数で直す起動の口は緑", {"helper.py": helper, "main2.py": "from helper import fix\nif __name__ == \"__main__\":\n    fix()\n    print(\"x\")\n"}, 0,
         "同じ置き場の関数で直す 1 本"),
        ("その関数を import しただけで呼ばない起動の口は赤", {"helper.py": helper, "main2.py": "from helper import fix\nif __name__ == \"__main__\":\n    print(\"x\")\n"}, 1,
         "main2.py: 起動の口を持ち標準出力に書くのに"),
    ]),
    "table-copies.py": ({eng: "KINDS = (\"alpha\", \"beta\", \"gamma\")\n", rec: "FIELDS = [\"one\", \"two\"]\n",
                         common: "COMMON = {\"p\": 1, \"q\": 2}\n", part: "PART = (\"m\", \"n\")\n",
                         reader: "def f(k):\n    return k in (\"alpha\", \"delta\")\n"}, [
        ("見本どおりなら緑", {}, 0, "TABLE_COPIES_OK"),
        ("検証器の表の 2 語を並べ直すと赤", {reader: "def f(k):\n    return k in (\"alpha\", \"beta\")\n"}, 1,
         "KINDS（e-record.py の 3 語）のうち ['alpha', 'beta'] を並べ直している"),
        ("包む呼び（lambda）の中の表も正本に数える", {eng: "KINDS = tables(\"k\", lambda: {\"alpha\": 1, \"beta\": 2})\n",
                                              reader: "def f(k):\n    return k in (\"alpha\", \"beta\")\n"}, 1, "KINDS（e-record.py の 2 語）"),
        ("共有の部品（record_common.py）の表を not in で並べ直すと赤", {reader: "def f(k):\n    return k not in [\"p\", \"q\"]\n"}, 1,
         "COMMON（record_common.py の 2 語）"),
        ("検証器の部品（review_*.py）の表を並べ直すと赤", {reader: "def f(k):\n    return k in (\"m\", \"n\")\n"}, 1,
         "PART（review_t.py の 2 語）"),
        ("正本の置き場から 1 本も拾えなければ赤", {common: None}, 1, "正本の置き場 convergence-loops/scripts/record_common.py から 1 本も拾えない"),
    ]),
}
base, arms = TABLE[which]
bad = []
for desc, change, want_rc, want in arms:
    root = pathlib.Path(tempfile.mkdtemp(dir=work))
    for rel, text in {**base, **change}.items():
        if text is None:
            continue
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    r = subprocess.run([sys.executable, str(work / which), str(root)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    out = r.stdout + r.stderr
    if r.returncode != want_rc or want not in out:
        bad.append(f"NG {which} の腕「{desc}」: 終わりの値 {r.returncode}（期待 {want_rc}）・「{want}」が{'在る' if want in out else '無い'}: {out.strip()[:300]}")
if bad:
    print("\n".join(bad))
    sys.exit(1)
print(f"SCAN_ARMS_OK {which}（腕 {len(arms)} 本）")
SCANARMS
for scan in sub-encoding.py table-copies.py; do
    expect_output 0 "SCAN_ARMS_OK $scan" "$scan の照合が違反の見本の表で腕ごとに赤になり、見本どおりなら緑" \
        "$PY_BIN" "$WORK/scan-arms.py" "$WORK" "$scan"
done

