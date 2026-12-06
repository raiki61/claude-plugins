# 決定の記録（ADR）

**graphloops は 2026-12-06 にプラグインごと消した（頼み 1727d2）。** この文書の graphloops の記述は、記録として書き換えずに残す。`graphloops/` の下のパスとそれを打つコマンド（`graphloops/scripts/graphcheck.py` など）は、今の main には無いので打っても動かない。消す前の最後の形は https://github.com/raiki61/claude-plugins/tree/9c730dea/graphloops 。

graphloops の設計で決まったこと（人が決めたこと・判定を経て決着した論点・人の委任で回す側が推しで決めたこと）を、1 決定 1 ファイルで残す置き場。ADR は Architecture Decision Record（設計の決定の記録）の略。読むのは、このリポジトリの設計を直す人と AI で、直す前に、同じ論点がもう決まっていないかを下の一覧で確かめるときに開く。急いで読む物ではない。

## 平易版（3 行）

- graphloops を作りながら決めたことを、なぜそう決めたか・ほかに何を比べたかと一緒に、1 件 1 ファイルで残している。
- 同じ論点をまた人に聞かないために、先行議論を洗う役（research-graph の p0.prior_decisions。review-loop のグラフにも同じノードが在る）がここを読む。
- 決定が覆ったら、元のファイルは書き換えずに新しいファイルを足し、元のファイルの状態を「置き換え」にする。

## なぜ置くか

経緯と理由は [0001](0001-record-decisions-as-adr.md) の文脈のセクション。

## 書き方

- ファイル名は `NNNN-<英小文字の短い名>.md`。番号は連番で、使い回さない。
- 頭のフィールド: 状態・日付（決めた日）・決めた人・実装。本文のセクション: 文脈（なぜ決める必要があったか）・決定・比べた案・理由・結果（何が楽に／難しくなるか）・見直す条件・出どころ。
- 状態の語は 4 つだけ: **提案**（まだ決めていない）・**採用**（決めた。仕組みに入ったかは実装のフィールドで見る）・**廃止**（やめた。代わりの決定は無い）・**置き換え**（別の ADR に置き換わった。どれに替わったかを状態のフィールドに書く）。
- 実装のフィールドは、決めたことが仕組みに入っているかを書く: 入った版（例: 0.21.0 に入った）・作業ブランチで済み（main の版には未収録）・一部（何が済み何が未か）・未・変更なし（今の形を残す決定）・運用の決まり（仕組みの変更を伴わない）・当たらない（置き換え済み）。「採用」で「未」の決定は、決まっているがまだ無い機能である——今のリポジトリで効いていると前提しない。「保留」は状態の語にしない——決めずに置いた論点は、その論点を扱う ADR の文脈か決定のセクションに書く。
- 決定が覆ったら、元の ADR の本文は書き換えない。新しい ADR を足し、元の ADR の状態だけを「置き換え（NNNN に）」に直す。
- 作業メモに理由・比べた案・見直す条件が書かれていない決定は、そのセクションに「作業メモに記載なし」と書く。書かれていないことを補って作らない。
- 決めた人は、人・回す側の推し（人の「自明なものは推しで決めて」の委任による。覆せる）・判定役のように書き分ける。人が一度決めて後で改めた物は、改めた日と一緒に書く。
- 技術の決定だけを書く。技術と関係の無い人の事情・他の人物の話・個人の情報・外の会社の内部の推測は書かない。外のツールや OSS は製品名で書く。

## 正本はどれか

- **作業メモにしか無かった決定**は、この ADR が正本。出どころのセクションの「記録した時点の出どころ」は、ADR を書いたときに読んだリポジトリの外の作業メモの名前とセクションで、後から開けるとは限らない。
- **リポジトリの中の文書にも書かれている決定**（`docs/graphloops-rearchitecture.md`・`docs/graphloops-prior-art.md`・手順書・`README.md`）は、出どころのセクションにその文書のセクションへのリンクを置く。ADR は、その決定を 1 か所で洗えるようにした索引で、作業メモにだけあった経緯と理由を足している。両方を直すときは同じ commit で直す。
- **人の方針**（run〔graphloops の engine で review や research のループを 1 回始めてから終わるまで。`loop.py init` で始まる〕をまたいで効く人の決まり。例: 今ある能力を減らさない・期限を足さない）の正本は、人が書く方針の文書である（置き場は [research-graph〔graphloops プラグインの調べのループ〕の手順書の「人の方針」](https://github.com/raiki61/claude-plugins/blob/9c730dea/graphloops/skills/research-graph/references/policy.md#人の方針)）。この置き場の ADR は、その決まりが決まったときの文脈と理由の記録で、方針の文書の写しではない。食い違えば方針の文書が勝つ。
- commit の id は、main に入った版の commit だけを書く。作業ブランチの commit は main に squash で入るので、ブランチが消えると辿れない。
- この一覧の状態と日付は、各 ADR の頭のフィールドの写しである。ADR の状態を変える commit で、この一覧も直す。

## 作業メモの名前（記録した時点の出どころ）

2026-09-26 に読んだ、リポジトリの外の一時置き場の作業メモ。後から開けるとは限らない。

- `REPLAN-0926.md`: 2026-09-26 の順番の見直しと、同じ日の追記（外のツールの調べ・乗り移る前提の方針）
- `plan/graphloops-rearchitecture.md`（計画版）: 2026-09-25 20 時の時点の計画と決定の一覧。リポジトリの `docs/graphloops-rearchitecture.md` より新しい版
- `MORNING.md`: 2026-09-25 夜〜09-26 の報告と、人の答え（09-26 09:00）
- `HANDOFF.md`・`HANDOFF-log-20260925.md`・`HANDOFF-log-20260926.md`: 引き継ぎのメモと、その時点の決定の記録
- `merge-request.md`: 合流の run の依頼と、各 run の残り・回す側が推しで決めた分かれ目
- `blocks/BLOCKS.md`: 手順 3（ブロック分割）の設計書
- `testplan/REDESIGN.md`（2026-09-27 に読んだ）: テストの設計の作り直しの案（層・回し手・移り方・台本を消す条件）

## 一覧

題の括弧の「手順 1」〜「手順 H」は、[`docs/graphloops-rearchitecture.md`](../graphloops-rearchitecture.md) の「5. やることの一覧」の手順の番号で、H1〜H3 は手順 H の中の段階。

| 番号 | 題 | 状態 | 日付 |
|---|---|---|---|
| [0001](0001-record-decisions-as-adr.md) | 決定を ADR として docs/adr/ に残す | 採用 | 2026-09-26 |
| [0002](0002-backward-compatibility.md) | 上位互換: 今ある能力と使い方を減らさない | 採用 | 2026-09-25 |
| [0003](0003-human-policy-document.md) | 人の方針を 1 つの文書に置き、engine が全部の run に渡す | 採用 | 2026-09-25 |
| [0004](0004-request-states-problem-only.md) | run の依頼には困っていること・守ること・禁じることだけを書く | 採用 | 2026-09-25 |
| [0005](0005-decide-obvious-forks-by-recommendation.md) | 自明な分かれ目は回す側が推しで決め、人に上げるのは能力を手放す取捨だけにする | 採用 | 2026-09-26 |
| [0006](0006-unattended-runs-stop-at-gates.md) | 無人の run も人に聞くゲートで止まってよい | 採用 | 2026-09-25 |
| [0007](0007-no-deadlines.md) | 期限・タイムアウトを持たない | 採用 | 2026-09-25（09-26 に補足 2 点） |
| [0008](0008-pin-run-to-init-graph.md) | 走っている run は init の版の graph に固定する | 採用 | 2026-09-25 |
| [0009](0009-core-without-loop-knowledge.md) | 実行の核（engine）はループ固有の知識を持たない | 採用 | 2026-09-25 |
| [0010](0010-judgment-entry-for-fix-requests.md) | 直す依頼は判定から入る run に通す（直接直すのは誤字・コメント・文言だけ） | 採用 | 2026-09-25 |
| [0011](0011-disable-model-invocation.md) | 重い工程のコマンドに disable-model-invocation を付け、提案だけする案内を別に置く | 置き換え（0012） | 2026-09-25 |
| [0012](0012-heavy-processes-on-human-request.md) | 重い工程は人の指示のときだけ起動し、言葉の「工程に回して」では起動できる形を残す | 採用 | 2026-09-25 |
| [0013](0013-all-edits-through-review-graph.md) | engine・graph・rules・テストの編集は判定から入る run に通す | 置き換え（0074） | 2026-09-25 |
| [0014](0014-commands-from-repo-declaration.md) | 指示書に特定のリポジトリのツール名を書かず、コマンドは対象リポジトリの宣言が持つ | 採用 | 2026-09-25 |
| [0015](0015-engine-runs-command-nodes.md) | 走らせて写すだけのノードは engine が走らせる（手順 3b） | 採用 | 2026-09-25 |
| [0016](0016-drop-checks-approval-gate.md) | テストの宣言の人の承認（allow-checks）を外し、走らせる直前に宣言を読み直す | 採用 | 2026-09-25 |
| [0017](0017-keep-spec-approval-gate.md) | 仕様の承認のゲート（spec.approve）は残す | 採用 | 2026-09-26 |
| [0018](0018-delegates-in-sandbox.md) | 任せ先は既定で OS の sandbox の中で起動し、外すのは人が run ごとに明示したときだけ | 採用 | 2026-09-25（09-27 に補足） |
| [0019](0019-mutation-testing-google-style.md) | 変異テストは Google 型（差分ごとに意味のある少数に絞る）で撃つ | 採用 | 2026-09-26 |
| [0020](0020-mutation-after-merge.md) | 変異テストは並べた run の中では撃たず、合流した版でまとめて撃つ | 採用 | 2026-09-25（09-26 に補足・12-05 に見直し） |
| [0021](0021-parallel-lanes-and-final-gate.md) | 後から追いつかせる検算は並行の線に置き、最後のゲートは収束の前に置く | 採用 | 2026-09-25 |
| [0022](0022-release-often.md) | 版は小刻みに出し、これから始める run は最新の版で回す | 採用 | 2026-09-25（09-26 に補足） |
| [0023](0023-one-round-then-merge-run.md) | 並べた run は 1 周目で止め、2 周目にあたる総点検は合流の run 1 本で行う | 採用 | 2026-09-25 |
| [0024](0024-merge-conflict-rules.md) | 合流で困ったときの決まり | 採用 | 2026-09-25 |
| [0025](0025-maintainability-as-axis.md) | 作りの判断の軸は保守性（行数はその代理の 1 つ） | 採用 | 2026-09-25 |
| [0026](0026-langgraph-as-core.md) | 実行の核を LangGraph に載せ替える | 置き換え（0027） | 2026-09-25 |
| [0027](0027-keep-own-engine.md) | 実行の核は今の engine を続ける（LangGraph に載せ替えない） | 採用 | 2026-09-25 |
| [0028](0028-remove-orchestrator-llm.md) | 回す側の LLM を無くす（手順 H） | 採用 | 2026-09-25 |
| [0029](0029-orchestration-layer-is-replaceable.md) | 回す土台は乗り移る物として扱い、資産は土台に縛られない宣言として持つ | 採用 | 2026-09-26 |
| [0030](0030-block-contracts.md) | 手順 3 のブロックの約束（区切り・置き場・入口と出口の型・規則の関数の形） | 採用 | 2026-09-26 |
| [0031](0031-no-full-archon-migration-yet.md) | Archon に外側を全部寄せる路線は今は採らず、H1 と手順 3 を予定どおり進める | 置き換え（0032） | 2026-09-26 |
| [0032](0032-archon-migration-decided-by-trial.md) | Archon への載せ替えは、Archon の上で一切れを回す試作の結果で決める | 採用 | 2026-09-26 |
| [0033](0033-no-graph-to-yaml-converter.md) | graph の JSON から YAML を作る変換器は作らず、schema の写しを機械で突き合わせる | 採用 | 2026-09-26 |
| [0034](0034-conditions-as-python-functions.md) | 条件（cond）は Python の関数にする（手順 3a） | 採用 | 2026-09-25 |
| [0035](0035-borrow-state-schema.md) | 共有の状態（loop_state）の型は世の中の定まった解から借り、履歴から作る値（hist.）を足す | 採用 | 2026-09-25 |
| [0036](0036-assemble-at-eyes-entry.md) | 修正後の差分を撮り直すノード（p4.assemble）を、独立に審査する役（目）をまとめたブロックの入口へ移す | 採用 | 2026-09-25 |
| [0037](0037-fix-record-by-unit-number.md) | 修正の記録は単位の番号で指し、最後は役が出来事（どの単位を直したか）だけを書いて engine が記録を組む形にする | 採用 | 2026-09-25 |
| [0038](0038-old-boards-left-as-is.md) | 旧い盤面を新しい engine で開いたときの扱いは、今は何もしない | 採用 | 2026-09-25 |
| [0039](0039-framework-consolidation.md) | graphloops を特徴のある枠組みとしてまとめる（手順 F） | 採用 | 2026-09-25 |
| [0040](0040-distribution-and-language.md) | 依存が要るときは即席の導入（uv 優先・無ければ pipx）にし、言語は Python のまま | 採用 | 2026-09-25 |
| [0041](0041-child-process-control-layer.md) | 子を止める口は「数え上げ→送る→数え直し」にし、正常終了でも試行の終わりに片付け、段ごとに背景のプロセスを残す宣言（keep_background）を置ける | 採用 | 2026-09-26 |
| [0042](0042-ci-skip-allowlist-per-os.md) | CI の見送りの許しは OS ごとの「欠けてよい能力」の一覧にし、既定は空 | 採用 | 2026-09-26 |
| [0043](0043-no-symlink-in-windows-allowlist.md) | Windows の見送りの許しの一覧に symlink を入れない | 採用 | 2026-09-26 |
| [0044](0044-keep-ubuntu-shellcheck-stage.md) | ubuntu だけで回す独立の shellcheck の段は残す | 採用 | 2026-09-26 |
| [0045](0045-research-graph-superset.md) | research-graph は research-loop の上位互換にする（開いた問いは依頼者に渡す） | 採用 | 2026-09-25 |
| [0046](0046-narrow-security-review-only.md) | レビューの武器（観点・役のノード・ゲートなど、run が使う仕掛け）のうち外すのは /security-review のレンズ（見る観点）を絞ることだけにする | 採用 | 2026-09-25 |
| [0047](0047-wait-without-notifications.md) | 回す側の待ちは完了の知らせに頼らず、ターンは人に聞く所か run の終わりまで終えない | 採用 | 2026-09-25 |
| [0048](0048-intake-destination-and-defaults.md) | 問題を届ける口: 宛先は自前の設定ファイル、報告の 1 行目と手元への自動の記録は既定で入れる | 採用 | 2026-09-26 |
| [0049](0049-spec-flow-on-tdd.md) | 仕様の流れを TDD の版の上の差し替え（extends の 2 段）にする | 置き換え（0050） | 2026-09-26 |
| [0050](0050-spec-flow-as-component.md) | 仕様の流れは部品として 1 度書き、元の graph と TDD の版の 2 つの入口で重ねる | 採用 | 2026-09-26 |
| [0051](0051-stopped-research-record.md) | 止めた research の記録は空のフィールドを理由つきで受け、走っている run への finalize は記録を書き換えずに失敗で返す | 採用 | 2026-09-26 |
| [0052](0052-policy-change-during-research.md) | research の途中で方針の文書が書き換わったら、収束の問いに 1 行足して知らせる（止めない） | 採用 | 2026-09-26 |
| [0053](0053-keep-liveness-aspect.md) | REVIEW.md の観点「待ちの生存」は今のまま残す | 採用 | 2026-09-26 |
| [0054](0054-keep-weak-condition-term.md) | P1（graphloops のレビューの素材集めの段）の外部標準の照合を起動する条件の、ほぼ効かない項（修正役の「機構を変えた」の申告）も残す | 採用 | 2026-09-26 |
| [0055](0055-unknown-keys-warn-at-start.md) | 知らない鍵は起動では拒まず知らせ、静的検査と CI では落とす | 採用 | 2026-09-26 |
| [0056](0056-unknown-declaration-stage.md) | 検査の宣言に engine の知らない段があっても宣言を丸ごと拒まない | 採用 | 2026-09-26 |
| [0057](0057-prose-review-loop-unchanged.md) | 散文版（/review-loop）に先行例と数える問いを持ち込まない | 採用 | 2026-09-26 |
| [0058](0058-derive-judge-time-rules-from-validator.md) | 判定の時点に当てる記録の規則は、仮の記録に検証器を試しに当てて派生させる | 採用 | 2026-09-26 |
| [0059](0059-review-depth-modes.md) | 調べる側の厚みをモードで選べるようにし、生産工程はあまり変えない | 採用 | 2026-09-26 |
| [0060](0060-findings-beyond-diff.md) | 差分の外（全体・運用）に及ぶ指摘も出してよい | 採用 | 2026-09-26 |
| [0061](0061-cross-run-record.md) | run をまたいだ記録を持つ（1 run 1 ファイル・手元だけ） | 採用 | 2026-09-26 |
| [0062](0062-test-migration-policy.md) | テストの移し替えの方針（壊した行を通った台本〔bash のテスト〕だけ回す段から始める） | 採用 | 2026-09-26 |
| [0063](0063-roles-as-child-processes.md) | 役は engine が claude -p の子プロセスとして起動し、子の終了を直接待つ（手順 1） | 採用 | 2026-09-25（09-27 に補足） |
| [0064](0064-refer-by-number.md) | 役は一覧を番号で指し、engine が名前に戻す（手順 2） | 採用 | 2026-09-25 |
| [0065](0065-roles-without-user-settings.md) | engine が起動する役には利用者の CLAUDE.md・設定・フックを読ませない | 採用 | 2026-09-25 |
| [0066](0066-release-tags-and-changelog.md) | 版ごとに plugin の tag と変更の記録を残す | 置き換え（0073。変更の記録の決めは 0079 が引き継いだ） | 2026-09-27 |
| [0067](0067-test-migration-layer2-and-removal-conditions.md) | テストの移し替えの中身: 層 2（筋書きをデータで書くテストの層）の筋書きの形・通しに残す 10 本・台本を消す条件 | 採用 | 2026-09-27 |
| [0068](0068-engine-launches-runner-nodes.md) | 回す側のノードと comment-analyzer も engine が claude -p で起動する（手順 H3） | 採用 | 2026-09-27 |
| [0069](0069-engine-launches-skill-node-and-lanes.md) | 局所レビューの skill のノードも engine が起動し、背景の線は回し手が立てる | 採用 | 2026-09-27 |
| [0070](0070-works-entry-does-not-classify-requests.md) | /works の入口は依頼を分類しない（何をどう直すかはラインが単位ごとに決める） | 採用 | 2026-09-28 |
| [0071](0071-test-sizes-and-where-they-run.md) | 試験は使う資源の大きさで分け、大きさで回す場所を決める（重い試験と変異テストは手元で回さない） | 採用 | 2026-09-29 |
| [0072](0072-works-post-fix-lens-block.md) | works の修正の後の局所レビューは、レンズを 1 本ずつ独立のノードにしたブロック blk-lens に置く | 採用 | 2026-10-01 |
| [0073](0073-land-bumps-and-no-tags.md) | 版は --land（部署のブランチを main に入れる works-dispatch のコマンド）が上げて手元のゲートで main に入れ、tag は作らず、CI は入った後に回す | 採用（一部置き換え済み。版を上げる決定と版の見出しの照合は 0078 に置き換わり、手元のゲートで main に入れる・tag を作らない・CI は入った後に回す決定は今も効く） | 2026-10-16 |
| [0074](0074-graphloops-edits-by-desk-and-land.md) | graphloops の直しは受け持ちの担当が当てて --land で入れ、review-graph の run は持ち主が頼んだときだけ回す | 採用 | 2026-10-16 |
| [0075](0075-retire-review-graph.md) | /review-graph を退役させる（使う人は /works-factory へ移る。graphloops を受け持つ部署「見直し」が 2026-10-19 に /review-graph のスキルを消した） | 採用 | 2026-10-18 |
| [0076](0076-land-runs-affected-tests.md) | --land の検査は、変更が入力に当たるテストだけを回し、全部のテストは main に入った後の CI が回す | 採用（一部置き換え済み。決定 1〜4＝試験を回す場所・選び方・速さ・落ちた試験の名前の出し方は 0077 に置き換わり、決定 5＝入れる順を決める `--land-order` は今も効く） | 2026-10-20 |
| [0077](0077-tests-run-only-in-ci.md) | 試験は、部署の作業場でも --land のゲートでも回さず、main に入った後の CI だけが回す（試験を走らせない軽い検査 `scripts/light-check.sh` と初見読みだけ手元に残す。赤は 0073 の git revert で戻す。0076 の決定 1〜4 と、0071・0073・0074 の「手元で試験を回す」記述を置き換える。`tests/land-check.py` はゲートから外すがファイルは残す） | 採用 | 2026-11-23 |
| [0078](0078-plugin-version-is-commit-sha.md) | プラグインは版の番号を持たず、版は commit の SHA に任せる（`--land` の版上げと版の見出しの照合をやめる。0073 の一部を置き換える。works プラグインだけは `plugin.json` の版の番号を残す） | 採用（一部置き換え済み。決定 5＝各プラグインの CHANGELOG を残す決めは 0079 に置き換わり、ほかの決定は今も効く） | 2026-12-06 |
| [0079](0079-no-changelog-commit-messages-are-the-record.md) | 各プラグインの CHANGELOG.md を消し、変更の記録は commit の本文に一本化する（0066・0073 の変更の記録の決まりと 0078 の決定 5 を置き換える。works プラグインだけは `works/CHANGELOG.md` を残す） | 採用 | 2026-12-06 |
