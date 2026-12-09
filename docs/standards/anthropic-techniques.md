# Anthropic の公開リポジトリの技を、このリポジトリに照合した記録（2026-11-30）

my_notes（持ち主の、このリポジトリとは別のノートのリポジトリ）の調べでは、Anthropic の公開リポジトリから、AI でリポジトリを回すときの技を約 125 本集めた。この記録は、それを claude-plugins の各プラグイン・ルートの決まり（CLAUDE.md・docs/standards/）・CI（`.github/workflows/`）に照合したものである。
照合の時点で壊れている疑いがあったのは 1 件だけ（下の 1）。ほかは壊れる余地があるだけか、もう同じ形になっていた。
直しは受け持ちごとに頼んだ。括弧の「見直し 20261130-…」のような書き方は、頭の語が依頼先の受け持ち（会社の形 `.claude/company.toml` の `[[skills]]` の名前。その名前の部署が受ける）で、続くのがタスク番号（works-dispatch がタスクごとに振る番号。末尾の 6 桁で略すこともある）。作りを大きく変える物・何かをやめる物は案までにして、持ち主の選択に回した。持ち主は 2026-12-08 に 6 件とも作らないと決めた（「持ち主が選んだ物（6 件とも作らない）」）。

読むのは 3 者。
- 標準の担当（docs/standards/ を受け持つ部署）: 頼んだ直しがどうなったかは、受信箱のログ（`dispatch.py --todo`）と git の履歴で見る。この記録は書き直さない。
- 各担当（プラグインなどを受け持つ部署）: 自分の受け持ちの行を読む。
- 持ち主: 選んだ結果が記録と合っているかを見る。

## 語

- ADR: 設計の決めの記録（docs/adr/）。
- deny: Claude Code の設定（`.claude/settings.json`）の `permissions.deny`。並べたツールの呼び出しを拒む一覧。
- engine: graphloops の、グラフを段ごとに回す実行の本体。役ごとに子の会話を `claude -p` で起動する。
- job・action: GitHub Actions の実行の単位と、workflow から呼ぶ部品。SHA 固定は、action をタグでなく commit の SHA で指すこと。actionlint は workflow の静的検査のツール。
- PostToolUse: Claude Code のフックの種類の 1 つ。ツールを使った直後に動く。
- 括弧の中の英語の名前（kill-switch・canary・held-out oracle など）は、原典のリポジトリでの技やファイルの名前。

## 材料と照合の仕方

- 材料は my_notes の二次のノート 7 本（下の「出典」）。標準のタスク 20261130-094929-693a60 で、元は my_notes のタスク 20261130-094904-c59464。
- ノートの手書きのセクションは、反証を通っていない。そのため、技ごとに「効く条件・崩れる条件」も読み、このリポジトリで条件が成り立たない物は「当てない」に訳を付けて分けた。
- このリポジトリに固有の条件は次のとおりで、外の人を前提にした技の多くはここで外れる。
  - 持ち主 1 人のリポジトリで、外から PR を受けない。
  - main へは `--land` で fast-forward する。
  - タグを作らない。
  - 試験は CI だけで回す（docs/adr/0077-tests-run-only-in-ci.md）。
  - `claude -p` の試しは、1 つの直しにつき前の版と直した版の 1 対まで。
- 読み取り専用のサブエージェント 4 本に、ノートを分けて照合させた。分け方は、指示ファイル・スキル・フック／生成物・試験・リポジトリの形／CI の守り／PR の受け入れと完了の判定。
  - 下の 1・2・4・5・6・7 の当たりは、標準の担当が該当のファイルを開いて確かめた。ほかはサブエージェントの読みのままで、頼んだ先が直す前に確かめる。
  - 試験は回していない。
- 外した物: attention プラグインのスキル check-world（dig-world）は my_notes で作り直し中なので照合していない。works は誰の受け持ちでもないので、記録だけにして直しを頼まない。

## 当たる物（効く順）

順は「効き目 × 起きやすさ ÷ 費用」で並べた。費用は 3 段階。
- S: 1 時間未満の文の直し
- M: 数時間で、コードと試験を伴う
- L: 作りの変更

1. **文脈を切った読み手のエージェントが、全部のツールを持って起動している疑い（照合の時点で壊れている疑い）。**
   - 当てる先: convergence-loops/agents/cold-reader.md・blind-judge.md
   - 今の形: どちらも `tools: []` と書いてある。convergence-loops/docs/customize.md は、2.1.238 でツール無しで起動すると実測している。ところが今の Claude Code のエージェントの一覧では、2 本とも「All tools」と出る（inspector は Read, Glob, Grep と出る）。公式の文書は、tools を省いたときに全部を継ぐとだけ書き、空の一覧の扱いを書いていない。
   - 直す案: 試しの 1 対で、ツールを本当に持つかを確かめる。呼び出し側がファイル 1 本の Read を渡す使い方（cold-reader.md の本文）も前提に入れて確かめる。持つなら `disallowedTools` に全部のツールを並べて重ねる（attention/scripts/steps-headless.py が同じ形）。
   - 費用 S。頼んだ（見直し 20261130-095814-638c86）。
   - 元の技: cookbooks の code-reviewer（読む範囲とツールを絞る）。
2. **手元で試験を打たない決まりを、設定の拒否でも守らせる。**
   - 当てる先: .claude/settings.json
   - 今の形: deny が拒むのは `tests/run.sh` と `graphloops/tests/run.sh` の 6 つの書き方だけ。ADR 0077 が禁じる pytest・unittest・`tests/mutate.py`・模擬実行の台本は、文で頼むだけになっている。ADR 0077 のきっかけ（部署が手元で回し、機械が重くなった）は実際に起きた。
   - 直す案: deny に足す。deny は抜け道のあるガードレールで、境界ではない（`python` と `python3` の書き分けで抜ける）ことを注に書く。graphloops の engine が子に deny を写す経路を潰さないかを確かめる。
   - 費用 S。頼んだ（作業 20261130-095911-cdd590。settings.json は受け持ちの無いファイル）。
   - 元の技: code-migration-kit の「高い操作を頼みでなく設定で禁じる」と、agent-sdk-python の settings.json。
3. **main に入れる前の見直しを、結果報告のフィールドで確かめる。**
   - 当てる先: works-dispatch/dispatch/nodes/deliver.py と .claude/company.toml
   - 今の形: 文脈の無い見直し役に変更を見せる決まりは、役「担当」「作業」の本文に文で書いてあるだけ。結果報告の検査（deliver_check と頭書きの検査）は言葉づかいと頭書きの形だけを見て、見直しをしたかは見ない。main へ入れるゲート（`[land]` の check）は、軽い検査と文書の初見読みだけで、コードの見直しをしたかは見ない。
   - 直す案: 結果報告に「誰が見たか・判定」のフィールドを足し、欠ければ差し戻す（「無し」は訳を書けば通す）。
   - 費用 M。頼んだ（仕組み 20261130-095838-5c841f）。持ち主がもう決めた決まりを機械で守らせるだけなので、持ち主に問わない。
   - 元の技: cwc-long-running-agents の evaluator（別の文脈で採点し、証拠が無ければ不合格）と、buffa の CLAUDE.md（commit の前にレビューのエージェントを回す）。
4. **固定した claude と最新版のずれを、週 1 回の CI で先に拾う。**
   - 当てる先: .github/workflows/
   - 今の形: CI は `@anthropic-ai/claude-code@2.1.332` に固定していて、最新版で公式の検査が通るかを見る物が無い。
   - 直す案: mutation.yml と同じ形の週 1 回の job を足し、`@latest` で tests/plugin-validate.py を回す。赤は main を止めず、版を上げる前の知らせにする。
   - 費用 S。頼んだ（点検 20261130-095826-4ff372 の 1）。
   - 元の技: anthropic-sdk-typescript の ecosystem-tests（cron で外の環境と照合する）。
5. **配る一覧に無いプラグインのフォルダを、赤にする。**
   - 当てる先: tests/run.sh（1930 行目付近）
   - 今の形: 注は「一覧に無い置き場も照合する」と書くが、見るのは版の形だけ。plugin.json を持つフォルダが marketplace.json に無くても赤にならない。
   - 直す案: フォルダの集合から一覧の集合を引き、残りを赤にする。
   - 費用 S。頼んだ（点検 4ff372 の 2）。
   - 元の技: buffa の check-publish-coverage。
6. **workflow の書き方の誤りを、入る前に拾う。**
   - 当てる先: tests/run.sh の CI_LINT_OK と scripts/light-check.sh
   - 今の形: CI_LINT_OK は `yaml.safe_load` で読む。重複した key を黙って通し、test.yml しか見ない。
   - 直す案: actionlint を足すか、少なくとも重複した key で止まる読み方にする。
   - 費用 M。頼んだ（点検 4ff372 の 3）。
   - 元の技: buffa の Workflow lint。
7. **似たスキルの description で、互いを名指しする。**
   - 当てる先: graphloops の research-graph と convergence-loops の research-loop、gates の coldread と convergence-loops の firstread-loop。
   - 今の形: 起動の言い方が重なるのに、どちらを選ぶかの線が無い（スキルの description は[スキルの書き方の標準](skill-authoring.md)の決まり 7 の範囲。plugin.json の description にも、主な使いどころを先に書く同じ考え方を当てる）。gates の plugin.json の description は 1,065 字で、いちばん長いほかのプラグイン（attention）でも 600 字未満。
   - 直す案: 両側に「〜なら X、〜なら Y」を 1 文ずつ足す。gates の説明は頭の 1 文で、何をするか・どこまでかを言う形にする。
   - 費用 S。頼んだ（見直し 638c86 の 2、点検 4ff372 の 6）。
   - 元の技: k12-teacher-skills の各 description（対象外と隣のスキルを名指し）と、claude-for-legal の marketplace.json。
8. **review-loop の見直し役に、このリポジトリ固有の決まり破りを「重要」として渡す。**
   - 当てる先: CONTRIBUTING.md（review-loop が「固有規約の把握」で読む先）
   - 今の形: 次のような決まり破りを、見直し役がわなとして持っていない。
     - 試験を手元で回す
     - english-begin の区画に日本語を残す
     - `claude -p` で起動する確かめを、1 つの直しにつき前の版と直した版の 1 回ずつより多く走らせる
     - 基準の `--update` を訳なしに打つ
   - 直す案: CONTRIBUTING.md の「review-loop が読む検証のツール（このリポジトリの宣言）」の決め（固有の宣言は CONTRIBUTING に置き、配る REVIEW.md には書かない）のまま、短い一覧を足す。
   - 費用 S。入った（77864bcc。説明書 20261130-095851-78c438）。
   - 元の技: anthropic-sdk-go と anthropic-cli の REVIEW.md。
9. **外のプラグインへの依存の、名前が消えたことに気づく。**
   - 当てる先: convergence-loops/.claude-plugin/plugin.json
   - 今の形: `pr-review-toolkit@claude-plugins-official` に版の指定無しで依存し、review-loop がそのエージェントを名前で呼ぶ。
   - 直す案: 呼ぶ名前が今も在るかの軽い照合を足すか、版を固定する。
   - 費用 S〜M。頼んだ（見直し 638c86 の 3）。
   - 元の技: claude-plugins-community の owner-liveness-sweep と、claude-plugins-official の bump-plugin-shas。
10. **review-loop の記録で、走らせて確かめた物と読んで確かめた物を分ける。**
    - 当てる先: convergence-loops/scripts/review-record.py
    - 今の形: 試験を手元で回さない下では、読んだだけの「閉じた」と、赤を出して確かめた「閉じた」が、同じ `clean` に潰れる。
    - 直す案: 確かめ方のフィールド（走らせた・読んだ・CI に回した）を足す。
    - 費用 M。頼んだ（見直し 638c86 の 4）。
    - 元の技: defending-code-reference-harness の patch（確かめの種類を、合否と別のフィールドに書く）。
11. **外の action を commit の SHA で固定する。**
    - 当てる先: .github/workflows/
    - 今の形: タグで参照している（`actions/checkout@v5`・第三者の `astral-sh/setup-uv@v10.2.0` など）。トークンは読むだけで secrets も無いので、効きは低〜中。
    - 直す案: workflow の直しは頼んだ（点検 4ff372 の 4）。GitHub の設定で SHA 固定を必須にすることは、持ち主が作らないと決めた（下の「持ち主が選んだ物」）。
    - 費用 S〜M。
    - 元の技: buffa の check-action-pins。
12. **ADR の「見直す条件」を機械で数える。**
    - 当てる先: tests/ci-watch.py
    - 今の形: ADR 0077 の「main の CI の赤が週に 2 回を超えたら問い直す」を数える物が無い。
    - 直す案: 週ごとの赤を数え、超えたらタスクを出す。
    - 費用 M。頼んだ（点検 4ff372 の 5）。
    - 元の技: claude-for-legal の playbook-monitor（件数が溜まったときだけ動く見張り）。

頼まなかった候補（効きが小さいか不確か）:
- 編集の後に、語の検査（terms.py）の当たりを知らせるだけの PostToolUse のフック（agent-sdk-python の、編集後に整形するフック）。照合の時点では、main に入れるゲートと push の前に止まって初めて知る。
- convergence-loops の investigator は Bash を持ち、「変更は禁止」が文だけになっている（defending-code の「能力を持たせない」）。プラグインのエージェントは permissionMode を使えないので、直し方が限られる。

## 持ち主が選んだ物（6 件とも作らない）

案までで止めて持ち主に回した 6 件は、2026-12-08 に持ち主が全部作らないと決めた（窓口のタスク 20261208-002715-e7cd72 とその足し 20261208-002737-d38b9f。決めの記録は docs/reform/ledger.md の「タスク e7cd72」の項）。持ち主は、窓口が 6 件に振った記号 a〜e で答え、スイッチ（a）と `--update` の表示（d）にだけ「d,aも不要」と言葉を添えた。ほかの 4 件に、持ち主は訳を挙げていない。下の各項の「元の案」は、何を作らないかが分かるように残した。

- **部署を全部止めるスイッチ**（a）: 作らない（持ち主の返答「d,aも不要」）。
  - 元の案: cwc-long-running-agents の kill-switch。決まったファイルが在る間、works-dispatch のフックと待ち受けが全部の部署の手を止める。費用 M。
- **LLM の判定役（judge・inspector・初見の読み手）の見る目を、欠陥を仕込んだ材料で測る**（b）: 作らない。
  - 元の案: defending-code の canary、code-migration-kit の「判定役を先に作り、壊したコードで試してから信じる」。機械のゲートは、わざと赤を作って確かめている（CONTRIBUTING.md・mutation.yml）が、LLM の判定役にはそれに当たる物が無い。判定役の定義を変えたときだけ前後の 1 対で回す形を考えた。費用 L。
- **graphloops の engine が起動する子に、額の上限（`--max-budget-usd`）を付ける**: 要らなくなった。graphloops は 2026-12-06 にプラグインごと消した（見直し 20261205-221415-1727d2）。
  - 元の案: single-agent-loop-kit の上限。止め所が周の上限（5 周）だけだったので、engine の子だけに付けるかを問うた。
- **受け持ちの範囲を、main に入れるときにパスで照合する**（c）: 作らない。今のまま、company.toml の受け持ちの文と役の本文で縛る（2026-11-24 以降、受け持ちの外への直しは起きていない）。
  - 元の案: cwc の「頼んだ規則をフックで拒む」。works/ への直しも機械では止まらない（2026-11-24 以降に違反は無い）。費用 M。
- **基準（terms・value-rules）を緩める向きの `--update` を、`--land` の出力か結果報告に必ず出させる**（d）: 作らない（持ち主の返答「d,aも不要」）。今のまま、部署が基準を書き直して同じ commit に入れる（CLAUDE.md が求める手順）。
  - 元の案: Reporails の held-out oracle（作業する側が書き換えられない照合）。費用 S〜M。
- **GitHub の設定で、action の SHA 固定を必須にする**（e。上の 11 の残り）: 作らない。SHA での固定は workflow の直し（点検 4ff372 の 4）までとし、リポジトリの外の設定は変えない。

## すでに同じ形の物（照合した記録）

- **評価役に書くツールを持たせない・別の文脈で採点する**（cwc の evaluator、defending-code の patch）: convergence-loops/agents/ の inspector・judge・reader。上の 1 の疑いを除く。
- **見直し役 2 人と、割れた分を裁く 3 人目・合格でなく不合格を宣言させる**（code-migration-kit）: review-loop の judge と、収束の決まり（convergence-loops/skills/review-loop/references/stop.md）。
- **推し量った承認では進まない・人のゲートで止める**（code-migration-kit・single-agent-loop-kit）: 結果報告の `[[open]]` と holder、CLAUDE.md の「判断の線」。
- **止まる時のフックが訳を返して差し戻す・回数に上限**: works-dispatch/dispatch/stops.py の stop_hook（上限 3 回。入口は orders.py stop）。
- **必須の事をフックで守らせる・Write だけでなく Bash の書き込みも見る**（cwc の verify-gate の穴）: gates/hooks/hooks.json（初見読みの記録は Bash と mcp にも掛かる）。
- **既知の失敗の一覧**（buffa の known_failures）: tests/land-known-red.txt と tests/land-check.py（緑になったら赤）。
- **生成物・写しの印と、作り直しての照合**（buffa）: .gitattributes の linguist-generated、scripts/shared-copies.py、各所の COPIED_FROM。
- **OS ごとに回す**（sandbox-runtime）: test.yml の ubuntu と windows、OS ごとの見送りの一覧（SKIP_ALLOW）。
- **走らなかった検査を書き分ける**（FlashProve）: tests/run.sh の `# SKIP <能力>:` の行と `FAIL_ON_SKIP=1`。
- **判定の仕組みを、壊した材料で試す（機械の判定の分）**: CONTRIBUTING.md の「赤を確かめる」、tests/mutate.py、mutation.yml。
- **スキーマの正本を CLI に任せ、自前の下限を足す**（claude-plugins-community の validate-plugins）: tests/plugin-validate.py（公式の `claude plugin validate` の JSON に、[配る形の標準](plugin-manifest.md)の決まりを足す）。
- **検査のスクリプト自身を試験する**（buffa）: plugin-validate.py の self_check、変異テスト。
- **GITHUB_TOKEN を最小にする**: 3 つの workflow とも `permissions: contents: read`。
- **ツール・送り先・権限の絞り**（権限モード auto とツールの制限、送り先の絞り込み）: graphloops の engine の子（`--tools`・`--allowedTools`・sandbox の許可を空に）、gates の初見の読み手（`--tools ""`）。
- **審判の価格で、ループの内か後ろかを決める**（code-migration-kit）: 軽い照合を手元に、試験を CI に置いた（ADR 0077）。初見読みのゲートは最後に置く。
- **ビルドを 1 か所の列に集める**: `--land` の列（`land-queue`）。
- **止め時を外側で決める**: graphloops の `max_rounds`。
- **試運転・見積もり・承認を、有料の実行の前に置く**: CLAUDE.md の試しの決まりと、[スキルの書き方の標準](skill-authoring.md)の決まり 8。
- **入口のスキルを索引にし、資産を参照ファイルに分ける**（oncall-kit・defending-code の quickstart・quickdesign）: [スキルの書き方の標準](skill-authoring.md)の決まり 2〜5、tests/skill-body-case.py。
- **常に効く規則・工程の台本・雛形・スクリプトを分ける**（code-migration-kit）: CLAUDE.md、`skills/*/references/`、`scripts/`。
- **状態の書き込みを 1 本に集める**（defending-code の checkpoint.py）: works-dispatch の filex.py、graphloops の盤面。
- **根拠の成果物を先に作って後に渡す・計画から再開する**（threat-model、single-agent-loop-kit）: graphloops の engine の盤面と p0。
- **正本を 1 つにし、ほかは投影にする**（launch-your-agent）: plugin.json と marketplace.json、terms.py の TERMS。
- **先送りをその場で書き出す**（launch-your-agent）: 結果報告の `[[open]]`、この記録の「頼まなかった候補」。
- **既定値を同梱せず、設定が無ければ止まる**（claude-for-legal の nda-review）: `.review-checks.json` の宣言が無ければ人に諮る。
- **引き継ぎのファイル**（cwc の CLAUDE.md）: 各部署の作業場の git dir に置く compact-next.md、結果報告、台帳。
- **指示を二層で置く・入口と各フォルダの 2 層**（claude-for-legal、claudes-c-compiler）: ルートの CLAUDE.md、役の本文と SKILL.md。
- **段の出力を型で縛る**（claude-for-legal の orchestrate.py）: graphloops の engine の `--json-schema`、review-record.py の状態の表。
- **外のツールの版を固定する**: test.yml の Python・pytest・shellcheck・claude の版。

## 当てない物と訳

- **外の人の PR を前提にした物**（承認の数え方・作者の権限によるツールの拒否・外部 PR の自動クローズ・PR テンプレートの自己申告・trusted-reporter・CODEOWNERS・フォーク PR 用の CI・信頼できない PR のビルドの閉じ込め・マージキュー）: PR を受けず、持ち主 1 人で `--land` が main に入れる。
- **外のプラグインを載せる marketplace の守り**（scan-plugins を必須の検査に・bump-plugin-shas・revert-failed-bumps）: 載せるのは全部このリポジトリの中の `./<名前>`。外への依存は上の 9 で扱う。
- **公開の守り**（リリースの入れ替え止め・破壊的変更の検出・公開インデックスの名前の検査・PyPI と crates の公開漏れの検査・wheel のビルドの確かめ・ミラーの信頼の境界）: タグも公開先も無く、使うのは持ち主のアカウントだけ。
- **Lean・コンパイラ・法律の文書に固有の物**（公理の固定・証明の範囲・GCC を物差しにする・実在のソフトの試験を答えにする・fuzz・数字に出典のタグ・Landlock の閉じ込め）: 作る物の種類が違う。
- **スキルを評価の材料と採点表で回す物**（k12 の 6 列の採点表・スキルと評価の対・oncall-kit の再生と答えの鍵・single-agent-loop-kit の基準を 2〜3 回回す）: 持ち主は、試しを前後の 1 対までにすると決め、回数を足しても揺れと効き目を分けられないとしている（[スキルの書き方の標準](skill-authoring.md)の決まり 8）。判定役に当たる分だけを持ち主に回し、作らないと決まった（上の「持ち主が選んだ物」）。
- **AGENTS.md を CLAUDE.md への symlink にする**（buffa）: Claude Code しか使わない。
- **計測の帰属タグ**（claude-quickstarts）: 計測が無い。
- **止まった時の自動の commit**（cwc の commit-on-stop）: 作業場はディスクに残る。自動の commit はゲートを飛ばしてしまう。
- **スキルの allowed-tools の Bash をスクリプトの形に絞る**（claude-code の triage-issue）: allowed-tools は許可を前もって与えるだけで、使えるツールを減らさない。絞っても守りは増えない。
- **`--max-budget-usd` の無い `claude -p` を機械で断るフック**: 持ち主が取り下げた（docs/reform/ledger.md のタスク d47868）。engine の子の分だけを持ち主に回したが、graphloops を消したので要らなくなった（上の「持ち主が選んだ物」）。
- **日付つきで文書を実物と照合した記録**（claudes-c-compiler の docs_verified）: 照合は機械（terms.py・value-rules.py・shared-copies.py）に寄せる方針で、手の照合の日付は腐る。

## 出典

材料のノート（my_notes。各ノートの脚注に、原典の GitHub の URL が技ごとに在る）:
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/ai/anthropic-instruction-file-subagent-skill-and-hook-techniques-differ-in-what-they-guide-and-enforce.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/testing/anthropic-generated-code-test-and-repo-shape-techniques-differ-in-what-they-catch.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/ci/anthropic-ci-guard-techniques-differ-in-what-they-protect-and-what-they-cost.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/review/anthropic-pr-acceptance-techniques-differ-in-what-they-block-trust-and-who-they-ask.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/ai/anthropic-ai-written-repos-differ-in-plan-state-stop-test-and-guard-methods.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/ai/agent-kit-repos-split-skill-assets-procedures-and-machinery.md
- https://github.com/raiki61/my_notes/blob/master/reference/secondary/ai/long-running-agent-completion-checks-differ-in-what-they-catch-and-cost.md

当たる物の元の技（原典）:
- https://github.com/anthropics/claude-cookbooks/blob/main/.claude/agents/code-reviewer.md
- https://code.claude.com/docs/en/sub-agents （tools と disallowedTools の扱い）
- https://github.com/anthropics/code-migration-kit-with-claude-code/blob/main/templates/settings.README.md
- https://github.com/anthropics/claude-agent-sdk-python/blob/main/.claude/settings.json
- https://github.com/anthropics/cwc-long-running-agents/blob/main/claude-code-config/.claude/agents/evaluator.md
- https://github.com/anthropics/buffa/blob/main/CLAUDE.md
- https://github.com/anthropics/anthropic-sdk-typescript/blob/main/.github/workflows/ecosystem-tests.yml
- https://github.com/anthropics/buffa/blob/main/scripts/check-publish-coverage.sh
- https://github.com/anthropics/buffa/blob/main/.github/workflows/ci.yml
- https://github.com/anthropics/k12-teacher-skills/blob/main/plugin/skills/k12-lesson-plan-creation/SKILL.md
- https://github.com/anthropics/claude-for-legal/blob/main/.claude-plugin/marketplace.json
- https://github.com/anthropics/anthropic-sdk-go/blob/main/REVIEW.md
- https://github.com/anthropics/claude-plugins-community/blob/main/.github/actions/owner-liveness-sweep/README.md
- https://github.com/anthropics/defending-code-reference-harness/blob/main/.claude/skills/patch/SKILL.md
- https://github.com/anthropics/buffa/blob/main/scripts/check-action-pins.sh
- https://github.com/anthropics/claude-for-legal/blob/main/commercial-legal/agents/playbook-monitor.md
- https://github.com/anthropics/cwc-long-running-agents/blob/main/claude-code-config/.claude/hooks/kill-switch.sh
- https://github.com/anthropics/code-migration-kit-with-claude-code/blob/main/prompts/00b-judge-setup.md
- https://github.com/anthropics/defending-code-reference-harness/blob/main/.claude/skills/triage/SKILL.md
