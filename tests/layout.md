# ルートの tests/ と .github/ の構成図と置き場の決まり（2026-12-08）

ルートの `tests/`（全部のプラグインの試験の台本。プラグインはルート直下の `gates/`・`attention/` などのフォルダ）と `.github/`（CI）の、どのファイルが何を持つかの図と、新しいファイルを置く場所の決まり。
読むのは、CI とルートの `tests/` を受け持つ担当（点検）。gates（`gates/` のプラグイン）のフックの図は [gates/docs/hooks-layout.md](../gates/docs/hooks-layout.md) に在る。
試験はローカルで回さず、main に入った後の CI が回す（[docs/adr/0077-tests-run-only-in-ci.md](../docs/adr/0077-tests-run-only-in-ci.md)）。

## 構成図

- `.github/workflows/test.yml`: main への push で回る CI の本体。job は次のとおり。
  - `test`: OS ごとに `tests/run.sh` を回す。
  - `pytest`: `tests/py` を回す。
  - `validate`: 版を固定した Claude Code で、配る形を `tests/plugin-validate.py` で見る。
  - `dep-names`: 依存先の名前を照合する。
- `.github/workflows/claude-latest.yml`: 週 1 回、最新の Claude Code と依存先の今の main で同じ検査を回す。赤でも main は止めない。
- `.github/workflows/cover-moved.yml`: 手で起動する、`tests/py` へ移した検査の被覆の照合。
- `.github/actions/install-claude`: Claude Code を npm で入れ、3 回まで入れ直す手順。`test.yml` の `validate`（版を固定）と `claude-latest.yml`（latest）が版を渡して使う。前は 2 つの workflow に同じ 12 行が在り、「直すときは両方を直す」の注で揃えていた。
- `tests/run.sh`: 試験の台本の入口。頭に共通の部分（環境の確かめ・done-guard の trap・`expect_output` などの関数と、その関数自身の検査）を持ち、検査の本体は `tests/run/` の部品に置いて、名前の順にこの同じシェルで `source` する。最後に見送りの一覧と「N 件すべて緑」の行を出す。
  - `tests/run/NN-<何を見るか>.sh`: 検査の本体の部品（`NN` は部品ごとに違う 2 桁の番号で、読む順）。プラグインごとの `# ---- … ----` のセクションに、1 件ずつ `expect_output <終了の値> <期待の字> <説明> <コマンド…>` を並べる。
  - 終了の値は、コマンドの終了コードの期待。期待の字は、コマンドの出力に含まれるはずの字で、`DOCS_GATE_OK` のように検査の最後に出す合図。
  - `scope <プラグイン> <パス…>` は、その後の検査が見る入力の宣言。`tests/land-check.py` で回すと、`scope` を宣言した検査は、宣言したプラグイン（変わった物と、それに依存する物）か、宣言したパスの頭に当たる変わったファイルが在る物だけが走り、ほかは見送られる（`scope` の無い検査と、`tests/run.sh` 自身か `tests/run/` の部品が変わった回は全部が走る）。宣言は部品の境目で切れず、次の部品へ続く。
  - 今の `--land`（部署のブランチを main に入れる操作）のゲート（`.claude/company.toml` の `[land]` の `check`）は `tests/land-check.py` を回さない（[docs/adr/0077-tests-run-only-in-ci.md](../docs/adr/0077-tests-run-only-in-ci.md)）。試験は main に入った後の CI が全部回す。`scope` と `land-check.py` は、ローカルで試験を回す形へ戻すときのために残してある。
- `tests/<名前>-case.py`・`<名前>-case.sh`: ケースの台本。引数のケースを 1 つ回し、最後に期待の字（検査が通ったときの合図で、`DOCS_GATE_OK` など）か、確かめる出力を出す。起動するのは `tests/py/test_*_cases.py` の表（説明・引数・出力に要る字の行）か、`tests/run/` の部品の `expect_output`。
- `tests/<名前>-suite.py`: 1 つの部品を細かく見る unittest の一式。`run.sh` が起動する。
- `tests/<頭>_<役目>.py`: 1000 行を超えた `-suite.py`・`-case.py` を分けた部品。入口（`-suite.py`・`-case.py`）は短く残し、試験は部品に置く。材料を作る関数と試す本体の読み込みは `<頭>_fixtures.py`（searchgate は `searchgate_hook.py`）に在る。今の部品は `whose_turn_suite_*`・`catchup_html_*`・`catchup_case_*`・`searchgate_*`（頭の `whose_turn_suite`・`catchup`・`searchgate` は、試す本体のファイルや部品の名前で、プラグイン名とは限らない）。
- `tests/<頭>_<役目>.mjs`: 1000 行を超えた `-dry.mjs` を分けた部品。入口の `-dry.mjs`（`run.sh` が node で起動する）はケースの名前の表と起動だけを持ち、部品が export するケースの関数を import する。偽物の agent と共有の部品は `<頭>_fixtures.mjs` に在る。
- `tests/py/`: pytest の試験（`test.yml` の `pytest` の job。依存と版は `requirements.txt`）。`MIGRATION.md` は `run.sh` から移して消した台本のセクションの記録。
  - gates のフックに投稿のコマンドを渡し、出た JSON と読み手に届いた字を見る表: `test_coldread_commands.py`（投稿の書き方）・`test_coldread_screens.py`（投稿先の画面）・`test_coldread_bodies.py`（本文の取り出し）・`test_destgate.py`（宛先）。同じ会話の書き直しを重ねる `test_coldread_rounds.py`。モジュールとして読んで見る `test_coldread_reader.py`・`test_coldread_parts.py` と、入っている版のずれの `test_coldread_versions.py`。
  - `test_gate_answers.py`: ゲートが見せる文の全体を、答えの種類ごとに 1 件、承認済みの写し（`__snapshots__/`）と比べる。
  - `test_shell_reading.py`: 作った字でシェルの字の読みの決まり（例外で落ちない・引用の外の空白で答えが変わらない・引用の中はコマンドでない）を見る性質の試験。
  - `test_attention_cases.py`・`test_gate_cases.py`・`test_tool_cases.py`: ケースの台本を起動する表。
  - `test_workflows.py`（CI の設定）・`test_repo_docs.py`（文書とスキルの本文）・`test_repo_code.py`（コードの全体の走査）: リポジトリの全体の照合。
  - 部品: `gate_hook.py`（フックを起動する机と表の行の作り）・`hook_tools.py`（読み手と gh の代役）・`case_scripts.py`（ケースの台本の表の行と起動）・`fence.py`（飛ばしと空のファイルを失敗にするチェック）・`coverage_proof.py`（移した検査の被覆の照合）。
  - 記録の検証器（convergence-loops/scripts/ の `*-record.py`）に渡す壊した記録: `broken_records.py`（review-loop の 1 周）・`broken_histories.py`（review-loop の周の並び）・`broken_publish_records.py`（research-loop と doctor-loop。`tests/run/20-loop-records.sh` が起動する）。部品は `review_rounds.py`（形の正しい周を本体の型で組む）と `record_edits.py`（型に書けない壊し方と、書き出し）。検査の表は `review_record_cases.py` で、`test_review_record.py` が読む。
  - `test_record_tables.py`: 同じ検証器の、語ごとの性質の表が壊れたときの終わり方。
- `tests/fixtures/`: 試験が読む固定の入力。
- 試験の部品: `sibling_modules.py`（入口が同じ置き場から import する部品をたどる。`repo_rules.py` と `coverage_proof.py` が使う）・`coldread_docs_bench.py`（coldread のローカルの文書の試験 `coldread-docs-*-case.py` などが使う作業の置き場。会話の環境を継がせずにゲートを子として起動する・git を打つ・待ちの一覧を読む・読み手の代役）・`run_parts.py`（`tests/run.sh` の中の、`tests/run/` の部品を順に `source` するループ〔印 `# >>> parts` から `# <<< parts` まで〕を、部品の本文に置き換え、つながった 1 本の台本を行のリストで返す）・`gh_answers.py`（GitHub の GraphQL の答えの形を書いた TypedDict と、その形で attention の試験の材料を組む関数）・`typed_fakes.py`（本体の関数の差し替え。偽物の型を本体の関数の型と比べる）・`typed_values.py`（None になりうる値の取り出し）・`module_file.py`（名前にハイフンの在る台本を、パスからモジュールとして読む。決まり 4）・`child_cpu.py`（子のプロセスの CPU の秒）・`frontmatter.py`（頭の YAML の読み）・`marketplace_plugins.py`（marketplace.json を読み、載っている、このリポジトリの中のプラグインをたどる。`plugin-validate.py` も使う）・`page_js.py`（ページの JS を node で呼び、ページを jsdom で描く）・`pytest_nodes.py`（pytest の結果を JSON に書くプラグイン）・`coldread-reply.py`（読み手の偽物の答え）・`*-dry.mjs`（Workflow の台本を偽物の agent で回す）。
- `tests/mypy.ini`: 型の検査の設定（`scripts/typecheck.sh` が回す）。`tests/` の下の Python を、ツールも試験も全部 strict で見る。attention だけを見る試験は、ここでなく `attention/mypy.ini` が同じ strict で見る（works-dispatch と attention に同じ名前の部品 `kit`・`vendor` が在り、1 回の実行で両方を読めないため）。偽物は本体の口（Protocol かクラス）の型で受け渡し、口が変わったら古い偽物がここで止まる形にする。
- 試験の外の検査とツール:
  - `removed-tests.py`: ブランチが消した試験の一覧。
  - `repo_rules.py`: 木のファイルを読むだけで破れが分かる決まりの一覧（試験の置き場の定数の訳・検証器の名前表の写し・`/catchup` の文書と機械の語や数値）。軽い検査と CI の両方が回す。
  - `value-rules.py`: 機械が読む値の決まり 3（[docs/standards/machine-readable-values.md](../docs/standards/machine-readable-values.md)）を、ファイルごとの数で守らせる。決まり 3 は日本語の定数を `==`・`in`・`startswith`・`re` の引数などで比べる所。決まり 4（訳の無い例外の握りつぶし）は ruff の S110・S112 を `scripts/code-dirt.sh` が回す。
  - `plugin-validate.py`: プラグインを配る形（`plugin.json`・`marketplace.json`・README の入れ方の行）が標準（[docs/standards/plugin-manifest.md](../docs/standards/plugin-manifest.md)）に合うかの検査。
  - `land-check.py`: `run.sh` のうち変わった入力に当たる検査を回し、赤を `land-known-red.txt` と照合する。今の `--land` のゲートは回さない（上の `tests/run.sh` の項）。
  - `ci-watch.py`: main の CI の赤を点検に届ける。
  - `ci-wait.py`: `--land` が、main に入れた後の検証（会社の形の `[land]` の `verify`）として回す。入れた commit を含む、最初に決着した main の run を待ち、緑か赤かと次の手を出す（[docs/adr/0080-deliver-after-main-ci-green.md](../docs/adr/0080-deliver-after-main-ci-green.md)）。赤の原因が自分の push かも、回し直すか後の run と比べて決める（[docs/adr/0081-land-reverts-its-own-red.md](../docs/adr/0081-land-reverts-its-own-red.md)）。`--land` の外で main の CI を見直すときだけ、手で打つ。
  - `gh_runs.py`: `ci-watch.py` と `ci-wait.py` の部品。gh で読んだ workflow・run・job の JSON を値のクラスに直し、job のログから落ちた試験の名前を拾う。
  - `fail_lines.py`: 試験の出力の赤の行の形。`land-check.py` と `gh_runs.py` が使う。

## 新しいファイルの置き場の決まり

1. 入力と期待の表で書ける検査と、フック 1 回の答えを見る検査は、`tests/py/` の表に行を足す（新しい表は `tests/py/test_<何を見るか>.py`）。手順の長い検査の本体は、`tests/run.sh` とその部品（`tests/run/`）に heredoc で埋めず `tests/<プラグインか部品>-<何を見るか>-case.py` に置き、`tests/py/test_*_cases.py` の表から起動する。`run.sh` の `expect_output` に新しく足すのは、unittest の一式（見送りの本数を数える）と、`run.sh` 自身・ゲートの台本を見る検査だけ。その本体の名前の頭は、検査の `scope` のパスの頭に合わせる（例: `scope gates tests/searchgate tests/waitgate` の検査は `tests/searchgate-…` か `tests/waitgate-…`。合わないと、本体だけを直したときに `tests/land-check.py` がその検査を見送る）。
2. `expect_output` の説明と期待の字は、検査を移すときも変えない。`tests/py/` へ移すときは、説明の字をそのまま表の行か docstring の 1 行に写す（`removed-tests.py` が、説明の字で、消えた試験と移しただけの試験を見分ける）。
3. 2 つ以上の検査が使う部品は、`tests/<役目>.py`（`_` 区切りの import できる名前）に置く。
4. 名前にハイフンの在る台本（`ci-watch.py`・`coldread-gate.py` など）は、`tests/module_file.py` の `load` でパスから読む（1 本の試験を部品に分けたときは、決まり 6 のとおり `<頭>_fixtures.py` に 1 回だけ書く）。返る物は中の型が型の検査に見えないので、`import` 文で読める部品（`gates/hooks/` の `coldread_screen.py` など）の型を使う所は、入口を読んだ後にその名前で `import` する。Python の文書の 3 行（https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly ）を直に書くと、読めないときの分岐（`spec` と `loader` が None になりうる）を、型の検査が 1 か所ずつ求める。`tests/py/` は、前に読んだプラグインの部品を忘れさせる `gate_hook.py` の `load` を使う。
5. 2 つ以上の workflow が使う手順は `.github/actions/<名前>/action.yml`（複合アクション。`action.yml` の `runs.using` が `composite` の種類）に置き、`uses: ./.github/actions/<名前>` で呼ぶ。`tests/py/test_workflows.py` が workflow の形を見ているので、同じ commit で直す。
6. 試験のファイルは 1 本 1000 行以下、試験の関数は 1 本 50 行以下にする。ファイルが超えるなら、入口を残して役目ごとの部品 `tests/<頭>_<役目>.py` に分ける。unittest の一式は、入口が `load_tests`（https://docs.python.org/3/library/unittest.html#load-tests-protocol ）で部品の試験を足す。ケースの名前で起動する `-case.py` は、入口が部品を読み、部品が `case` で表に載せる（`case(名前)` は `<頭>_fixtures.py` に定義するデコレータの関数で、飾った関数をケース名で辞書 `CASES` に登録する。入口は部品を import して登録させ、コマンドラインで渡されたケース名の関数を回す。例は `tests/catchup_case_fixtures.py` の `def case(name)`）。試す本体の読み込み（決まり 4）は `<頭>_fixtures.py` に 1 回だけ書き、部品はそこから名前を引く（部品ごとに読むと別のモジュールになり、試験が `mock.patch.object` や `setattr` で差し替えた、試す本体の関数がほかの部品に届かない）。部品の名前は、試す本体が `sys.path` の頭に足す置き場のモジュールと同じにしない（`whose-turn.py` は `attention/scripts/lib/` を頭に足し、そこに `whose_turn_facts.py` などが在る。同じ名前の部品は、入口の `import` で本体の側のモジュールに取り違えられ、部品の試験が黙って抜ける。whose-turn の部品の頭を `whose_turn_suite` にしたのはこのため）。部品の名前の頭が `scope` のパスの頭に当たらないとき（`tests/whose-turn` と `tests/whose_turn` のように `-` と `_` が違うとき）は、`tests/run.sh` の検査に付ける `scope <プラグイン> <パス…>` の宣言（上の「`scope`」の項）の `<パス…>` に、`_` の頭のパスも足す。50 行の目安はファイルの数と別に、関数 1 本ごとに見る。関数が超えるなら、場合ごとの関数か、入力と期待の表に分ける。ファイルの 1000 行は、軽い検査（`scripts/light-check.sh`）の中のコードの汚れの照合（`scripts/code-dirt.sh`）が守らせ、1000 行を超える試験のファイルが 1 本でも在れば赤になる。試験の関数の 50 行は、機械では見ず、人が守る上限として扱う（照合が関数を見るのは本体だけで、それも行でなく文の数〔ruff の PLR0915〕）。
7. `tests/run.sh` の検査は、そのプラグインのセクションを持つ部品（`tests/run/NN-<何を見るか>.sh`）に足す。部品が 1000 行を超えるなら、セクションの境目（heredoc・`if`・`for`・関数・行末の `\` で続く行の外）で切って新しい部品にし、番号は前後の部品の間の空いた 2 桁にする（`30` と `40` の間なら `35`）。
   - 部品の頭は、ほかの部品と同じ 3 行（shellcheck の `shell=bash` と、1 本ずつ見ると読めない変数の受け渡しの指摘 SC2154・SC2034 を外す行と、その訳）と、`# ---- … ----` の見出しにする。
   - `tests/run.sh` に部品の一覧は無い（置き場の glob で読む）。名前の形と順は、`tests/run.sh` の RUN_PARTS_OK の検査が見る。
   - `tests/run.sh` の本文を読むツールは、部品も読む。台本の行の並びが要る物は `tests/run_parts.py` の `script_lines` を通し、名前や字を探すだけの物は `tests/run.sh` と `tests/run/*.sh`（名前の順）を読む。今、この本文を読むのは次の物。
     - スクリプト: `scripts/doc-symbols.py`、`tests/land-check.py`、`tests/py/coverage_proof.py`。
     - スクリプト `scripts/sub-encoding.py`: 台本に埋めた Python が標準出力の encoding を直しているか、子の出力を文字で読む呼びに encoding を付けているかを確かめる。
     - 部品の中の検査 LAND_CHECK_OK: `tests/land-check.py` の照合が、台本の検査の名前と出力の形に合っているかを確かめる。
8. 本体を動かさず、木のファイルを読むだけで破れが分かる決まりは、pytest の試験に直に書かず、`tests/repo_rules.py` に関数で足して `RULES` に載せる。載せた決まりは、`--land` のゲートの軽い検査と、main に入った後の CI（`tests/py/test_repo_code.py`）の両方が回す。試験の側には、わざと破った小さな木で赤になることを足す。

## 今の形に分けた理由

- `tests/run.sh` は heredoc の検査を移す前に 7645 行（移した後は 6070 行で、その後 tests/run/ の部品に分けた）で、そのうち約 1640 行は gates のローカルの文書・ブランチのゲート・結果報告の送りの検査 13 本を Python の heredoc（シェルの `<<EOF` 形式で、`run.sh` の中に Python のコードを文字列として埋める書き方）で埋めた物だった。heredoc の中は shellcheck も Python の静的検査（pyflakes など）も通らず、エディタも Python として読まない。`tests/coldread-<名前>-case.py` に移した（`expect_output` の期待の字・説明・`scope`・渡す引数は変えず、標準入力も heredoc の頃と同じく空にした〔`</dev/null`〕）。
- 移した 13 本は `.py` になったので、`value-rules.py` の決まり 3（日本語の定数で比べる所）の数に入るようになった。基準（`value-rules-baseline.json`）に足したのは、heredoc の中では数えられず、`.py` になって初めて数えられた分（移す前と同じ比べで、移すときに比べる式を新しく書き足してはいない）。つまり基準の数は増えたが、日本語の定数で比べる所そのものは増えていない。
- `tests/run.sh` とその部品に残る heredoc は、そのセクションを直すときに同じ形で移す。
- 2026-12-27 に、gates の投稿と宛先のゲート・attention のケースの台本の起動・CI の設定と文書とコードの走査の検査（部品 5 本で 3208 行）を、台本から `tests/py/` へ移した（タスク 92aa54）。1 件ごとに `sh -c` の判定と引用の重なりを書く形は、入力と期待が読めず、足すときに前後の準備の順に縛られていた。写しと比べる試験を答えの種類ごとに 1 件だけにした訳は `test_gate_answers.py` の頭に在る。
- `tests/run.sh` は heredoc を移した後も 6070 行で、試験のファイルを 1000 行以下にする決まり（決まり 6）に残った最後の 1 本だった。2026-12-08 に、頭の共通の部分と最後の集計を `tests/run.sh` に残し、検査の本体を `tests/run/` の 9 本の部品に分けた（タスク a967e5）。行は 1 行も変えずに並びのまま移し、足したのは部品の頭と見出し、部品を読む所と RUN_PARTS_OK の検査、本文を読むツールの直しだけ。
  - 部品は別のプロセスで起動せず、同じシェルで `source` する。変数・関数・`scope` の宣言・trap・`exit`・`$0` が 1 本だった頃と同じに効き、検査の中身と順を変えずに済む。
  - 読む部品は手で並べた一覧でなく置き場の glob から取る。一覧を持つと、一覧に書き忘れた部品が黙って読まれず、検査が抜けても緑のままになる。glob なら置き場の `.sh` は必ず読まれ、残る穴（`.sh` でない名前・番号の重なりでロケールにより順が変わること）は RUN_PARTS_OK が赤にする。
  - 部品を読む前に `bash -n` で構文を確かめ、誤りが在ればそこで終わりの値 2 で止める。確かめずに `source` すると、構文の誤りの在る部品は bash が残りを飛ばして次の部品へ進み、その部品の検査が抜けたまま最後まで走る。1 本だった頃は構文の誤りで台本ごと終わりの値 2 で止まったので、その振る舞いを `bash -n` で保つ。
