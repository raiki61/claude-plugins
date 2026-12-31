# ルートの台本から pytest へ移して消したセクションの記録

ルートの台本（`tests/run.sh` と `tests/run/` の部品）のセクションを、この置き場（`tests/py/` の pytest）へ移して消した記録。消してよい条件は
[docs/adr/0067 の「台本を消す条件」](../../docs/adr/0067-test-migration-layer2-and-removal-conditions.md#台本を消す条件)（必須は 1 の台帳と 4 の被覆）。

## 外した台本

### review-record.py のセクション（2026-12-09 に消した。タスク bab6a2）

- 消した物: `tests/run/10-review-record.sh`（記録の検証器 `convergence-loops/scripts/review-record.py` の検査 174 件と、壊した記録を作る
  `write_broken_records`）。検査は [test_review_record.py](test_review_record.py) の 1 か所になった
- 条件 1（台帳）: 台本の検査 174 件の全部に行き先が在った。消す前は `tests/py/ledger.py` が台本の行と表（[review_record_cases.py](review_record_cases.py) の
  `CASES`）を突き合わせ、台帳の表をこのファイルに刷っていた。表は同じ中身を `CASES` の `was`（台本の説明文）と `id`（行き先の node id の
  `[…]` の中）が持つので、ツールと一緒に消した。消す前の表は https://github.com/raiki61/claude-plugins/blob/9d5ca6c1/tests/py/MIGRATION.md
- 条件 4（被覆）: 含まれた。https://github.com/raiki61/claude-plugins/actions/runs/48235391510 （commit 783e4df0、coverage.py 7.16.1）で、
  台本のセクションが検証器と部品 6 本の中で通した 837 行が、全部この置き場の通した行に含まれた（はみ出し 0 行・終了 0）。赤の腕は同じ回の
  旧い側の測りに当て、`test_review_record.py::test_validator[unreadable]` を外すと `record_common.py:91`（記録を開けない時の行）が
  はみ出して終了 1 になった
- 測った commit では、台本の検査 1 件（上限の周に収束したら暴走ガードの知らせを足さない）の期待から末尾の改行を外し、表の同じ行もそろえた。
  台本は出力を `$(...)` で捕るので末尾の改行が落ち、この検査は main で赤だった（期待の字が変わるだけで、通る行は変わらない）。表の行は
  セクションを消す commit で末尾の改行を含む期待に戻した
- 条件 2・3（変異）は撃っていない（変異テストの仕組みは 2026-12-06 に消した）。移した期待の強さは変異で確かめないまま、台本の側が消えた
- 人の方針「シェルの検査台本は第二の網として残す」から、このセクションの分だけ外れた（ADR 0067 の同じ人の決定の範囲）
- 壊した記録の作り方の正本は [broken_records.py](broken_records.py) に移した（前は台本の heredoc が正本で、broken_records.py はそれを読んで
  走らせていた）。台本の研究記録・診断記録のセクションが読む深いネストの記録（`deep.json`）だけは、それを読む `tests/run/20-loop-records.sh` が自分で書く

### gates の投稿と宛先のゲート・ケースの台本の起動・リポジトリの走査（2026-12-27 に消した。タスク 92aa54）

- 消した物: `tests/run/40-gates-coldread.sh`・`50-coldread-reply.sh`・`60-coldread-holes-and-gates.sh`（searchgate と waitgate の unittest の一式の
  起動は `40-gates-suites.sh` に残した）、`70-attention-plugins.sh` のケースの台本の起動、`80-repo-lint.sh` の shellcheck の外の検査。1 件だけを
  起動する台本 `tests/coldread-case.sh`・`destgate-case.sh`・`coldread-raise-case.py` も消した。消す前の形は
  https://github.com/raiki61/claude-plugins/tree/b2e1f71b/tests/run
- 条件 1（台帳）: 台本の検査の説明の字を、行き先の表の行（pytest の id）か、試験の docstring の 1 行に写した。`python3 tests/removed-tests.py b2e1f71b` が、
  行き先の行に字が写っていない説明だけを出す。出る 5 件の行き先は次のとおり（「catchup --switch」は表の行ごとに説明を組み立てていた検査、ほかの 4 件は 1 件の検査を複数の試験に分けた物）
  - 「attention 3 本: --out は値を取らず…」→ `test_attention_cases.py` の `test_out_takes_no_value`・`test_the_section_lines_stop_at_the_mark`・`test_the_report_file_is_only_for_its_owner`
  - 「catchup --switch: $cs_desc」（表を回す行）→ `test_attention_cases.py` の表の行（説明ごとに 1 行）
  - 「${scan##*/} の照合が違反の見本の表で…」→ `test_repo_code.py` の `test_a_copied_table_is_found`・`test_a_tree_without_validators_is_not_green`・`test_a_missing_encoding_is_found`
  - 「CI の設定が shellcheck を回す…」→ `test_workflows.py` の、`ci` を受ける試験の全部と `test_the_install_action_uses_the_given_version`
  - 「コマンドの本文 2 本と README と仕様書が…」→ `test_repo_docs.py` の `test_the_pages_of_catchup_use_the_words_of_the_machine`・`test_the_pages_with_frames_use_the_words_of_the_machine`
- 条件 4（被覆）: 消した台本の検査が通したコードの行を、移した先の pytest も全部通すかを、[coverage_proof.py](coverage_proof.py) で測った（2026-12-27）。
  台本の検査だけが通し、pytest が通さない行（はみ出し）は、検査が起動する入口 12 本のどれでも 0 行。測った回は下の一覧
  - 台本の側からは、消さずに残す unittest の一式の起動 14 件を抜いて測った。消した検査と同じセクションに在り、抜かないと、その一式だけが通す行まで
    はみ出しに数えられる（`scripts/doc-symbols.py` の回だけは抜かずに測り、それでも 0 行）
  - この測り方が検査の減りを見つけることも確かめた。pytest の側から試験を 1 件外して測り直すと、はみ出しが出た: `coldread-gate.py` の回は
    `test_coldread_parts.py` の `test_a_long_screen_drops_the_oldest_comments` を外して 1 行、`dest-gate.py` の回は `test_destgate.py` の
    `test_an_unreadable_input_does_not_pass` を外して 4 行
  - `gates/hooks/coldread-gate.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110565359
  - `gates/hooks/dest-gate.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110568787
  - `attention/scripts/catchup.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110571583
  - `attention/scripts/what-am-i-doing.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110574765
  - `attention/scripts/figure-check.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110577748
  - `attention/scripts/my-turn-prep.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110580626
  - `attention/scripts/whose-turn.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110583472
  - `tests/ci-watch.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110586515
  - `tests/ci-wait.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110589541
  - `scripts/spread-plugins.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110592427
  - `scripts/sub-encoding.py`: https://github.com/raiki61/claude-plugins/actions/runs/52110595949
  - `scripts/doc-symbols.py`: https://github.com/raiki61/claude-plugins/actions/runs/52106721031
- 条件 2・3（変異テストで期待の強さを確かめる任意の条件）は実施していない（変異テストの仕組みは 2026-12-06 に消した）
- 1 つの起動の出力を `sh -c` の `case` で見分けていた検査は、出た JSON の決め（止める・通す・何も出さない）と
  理由の字と、読み手に届いた字を、別々に見る形になった

## 次にセクションを消すとき

被覆の包含は [coverage_proof.py](coverage_proof.py) で測る（使い方と終了コードはツールの docstring）。撃つのは CI の手で起動する
[.github/workflows/cover-moved.yml](../../.github/workflows/cover-moved.yml) で、セクションの境目の行と検証器の入口を渡す。ローカルでは撃たない
（台本のセクションと pytest を走らせるため。docs/adr/0077）。

- 赤の腕は、同じ回の旧い側の測りに当てる（workflow の `red` に、外す 1 件の node id を tests/py をルートに書いて渡す）。どの 1 件で赤になるかは
  見当で選び、終了 1 にならなければ別の 1 件で撃ち直す
- 測るのは行だけで、分岐は測らない。新しい側の同じプロセスの行は 1 つの文脈（`new`）にまとまる

## 門と CI の段

この置き場は [.github/workflows/test.yml](../../.github/workflows/test.yml) の pytest の job の段 root pytest と、
[.review-checks.json](../../.review-checks.json) の suite の root pytest が回す。飛ばした試験と、試験が 1 件も無いファイルを失敗にするチェック
（[fence.py](fence.py)。[conftest.py](conftest.py) が pytest の起動のたびに掛ける）は、この置き場を回す起動だけに掛かる。
