# このリポジトリで作業するエージェントへ

持ち主が決めた、このリポジトリの作業の決まり。会話の記憶（アカウントごとの memory）に頼らず、ここを正とする。
決まりの経緯（持ち主の言葉・日付・タスク番号・起きた事）は docs/reform/ledger.md の「ルートの CLAUDE.md の経緯」に在る。決まりの末の「経緯 N」は、そのセクションの項 N を指す。

言葉:
- 会社の形: `.claude/company.toml`。役・受け持ち（部署が預かるファイルの範囲）と、main へ入れるゲート（`[land]` の `check`）を書く。
- 部署: works-dispatch が仕事ごとに立てる、役を持った会話と作業場（worktree）。役は作業場の `git config --worktree` の `company.role` に在り、役の手順は起動時にフックが会話に足す。
- 本社: 代表の clone `~/src/claude-plugins`。
- `--ask`（タスクを頼む）・`--deliver`（依頼元へ結果報告を返す）・`--land`（部署のブランチを main に入れる）: works-dispatch の dispatch.py のコマンド。
- `[[open]]`: 結果報告の要約の頭書き（先頭の `+++` で囲んだ TOML）に、未解決の質問 1 件ごとに書く表。`holder` フィールドに、その質問を最後まで追う担当者（`--ask` が出したタスク番号など）を書く。

## 会話

- 持ち主との会話は日本語。サブエージェントへの指示は英語でもよいが、持ち主に見せる文は全部日本語。
- 判断してほしいことは冒頭の 1 か所に集める。途中経過の実況は書かない。
- 文（指示ファイル・スキル・ツールの出力・結果報告）は IT の定着語で書く（ブランチ・ターン・セクション・ゲート・担当者・ローカルなど）。語の一覧は works-dispatch/dispatch/terms.py の TERMS と works-dispatch/docs/glossary.md。直すときは `python3 works-dispatch/dispatch/terms.py --fix <ファイル>` を打ち、差分を読んで意味の変わった所を手で直す。人の言葉とほかの文書の見出しは「」で囲む（「」・`` ` ``・コードブロックの中は検査が見ない）。経緯 1。
  - main へ入れるゲートの `python3 scripts/terms.py` と `python3 tests/value-rules.py`（docs/standards/machine-readable-values.md の決まり 3・4）は、ファイルごとの件数が基準（scripts/terms-baseline.json・tests/value-rules-baseline.json）と違えば減っても止まる。直したら各々 `--update` で基準を書き直して一緒に commit する。
  - 部署と窓口の結果報告は、検査（会社の形の `deliver_check`）が定着語でない言い方を見つけると送られない。
- 英語のまま通じる短い IT の語（tmp・main・CI・PR・push・fast-forward など）と、カタカナにすると長くなる語は英語で書いてよい。許すのは語だけで、文は日本語。和製の語・コンサル英語（アジェンダ・アサイン など）・直訳の横文字は使わない。TERMS の正しい表記もこの線で決める。経緯 2。
- AI だけが読む文は英語、持ち主が読む文は日本語で書く。経緯 3。
  - AI だけが読む文: 会社の形の役の本文（`[[roles]]` の instructions）、受け持ち（`[[skills]]`）の description のうち部署の会話にだけ足される物、works-dispatch のフックが部署へ返す自動の差し戻し（Stop のフックの文など）。
  - 持ち主が読む文: 画面・報告・問い・docs・結果報告（窓口が持ち主へ渡す）・commit のメッセージ・systemMessage・ツールの出力。
  - 英語の文は `# terms: english-begin` と `# terms: english-end` の行で囲む。囲んだ中は語の検査から外れるかわりに、日本語の字が残るか閉じの行が無いと赤になる（「」と `` ` `` の中は見ないので、日本語の固有の語はそこに入れる）。

## 判断の線

- 人に聞くかは「答えが自明か」で決める。業界の定石（一次の出典が揃う）・元にした graphloops と同じ・持ち主が前に決めた事、のどれかで 1 つに決まるなら、根拠を書いて進め、決めたことの記録（works は works/docs/owner-decisions.md、組織の改善は docs/reform/ledger.md）に残す。出典が割れる・どれでも決まらない物だけ聞く。graphloops は、レビューなどの手順を機械が段ごとに回した、今は無いプラグイン（最後の形 https://github.com/raiki61/claude-plugins/tree/9c730dea/graphloops 、works の写しは works/.shared/core/graphloops）。経緯 4。
- works は graphloops の review-graph（https://github.com/raiki61/claude-plugins/blob/58c6d08b/graphloops/skills/review-graph/SKILL.md ）の上位互換を作る。能力で比べて同等か上位互換なら聞かずに進める。経緯 4。
  - 移し替え・作り替えでよく起きる失敗は、元の能力を気づかずに削ること。削る・置き換える前に、元の能力（works/docs/keep-essence.md の 12 の仕組みと、review-graph の同じ場面での振る舞い）が残るかを確かめる。残るなら「目的を満たし、全体がより簡潔か」で決めて、決めたことの記録に残し、元の能力が落ちる物だけ先に聞く。
  - graphloops の写しにしない。先に works 自身の事実（配る先・OS・負荷・何が壊れうるか）から要るかを導き、その後で比べる。
- 直しは症状を塞がず、原因の設計を直す。1 件の出来事にだけ当てた場合分け・特例・回避の分岐を足さず、その出来事の元になった作り（データの形・責務の分け方・入口の決まり）を直して、同じ型の出来事がまとめて起きなくなるようにする。試験も、出来事 1 件の再現だけをなぞる物は書かず、仕様（入口から見た振る舞い・不変条件）を確かめる物を書く（その出来事の入力を仕様の試験の例に入れるのはよい）。経緯 15。
- 新しいツール・検査・仕組み（新しいスクリプト・フック・ゲートの検査・コマンドなど。既存の物に項目を足すだけの直しは除く）は、最初のファイルを書く前に既製品を探す。OSS・公式の機能（Claude Code・GitHub・git など）・リポジトリの中の既存の物を探し、どれも合わないときだけ作る。一部だけ合うときは、設定か薄い包みで足りるかを先に見る。リポジトリに同じ種類の自前の検査が多いことは、新しく作る訳にならない。タスクの文が作り方を指していても、受けた側はこの段を飛ばさない。頼む側は作り方より、欲しい結果を書く。作ったら、探した物と合わなかった訳を結果報告の決め手に書く。経緯 16。
- 外への書き込み（公開・PR や issue への書き込み・ほかのリポジトリへの push）と取り消せない操作は持ち主に聞く。部署のブランチの push と main へ入れることは聞かない。main へは `--land` で入れる（会社の形の `[land]` の `check` をゲートに回し、緑なら fast-forward で push する。docs/specs/2026-10-16-company-shape-design.md の 8・docs/releasing.md）。経緯 5。
- 費用のかかる評価実行は聞かずに回してよい。ただし `claude -p` で起動する確かめ（darkfactory の run は除く）は、1 つの直し（1 本のスキルかコマンドの直し。commit の数ではない）につき、1 つのタスクを前の版と直した版で 1 回ずつ、の 1 対までにする。振る舞いは回ごとに揺れ、回数を足しても効き目と揺れを分けられないので、先に機械の照合（走らせずに、文が残ったか・指したファイルが在るかなどをコードで確かめ、毎回同じ答えが出る物）をする（スキルの分割での形は docs/standards/skill-authoring.md の決まり 8）。経緯 6。
  - 1 対より多く走らせたいときは、走らせる前に、何を確かめたいか・回数・見込みの額（`--max-budget-usd` × 回数）を添えて `my_notes/司令塔`（持ち主への中継とタスクの振り分けをする my_notes の部署）に `--ask` で問い、結果報告の `[[open]]` の `holder` にそのタスク番号を書く。
  - 止め所はタスクの文に書き（例: 最初に読むファイルと最初に打つコマンドを書いたら止まる）、`--max-budget-usd` を、ふつうの実行では当たらない額で上限に付ける（`--max-turns` は額を止めない）。上限で止まった回は走らせ直さず、要るときだけ `--resume` で続ける（docs/standards/skill-authoring.md の決まり 8）。
  - アカウントは決め打ちせず、起動の直前に、使用率のキャッシュ（`~/.cache/claude-limits/<アカウント>.json`）の `five_hour` と `seven_day` の `used_percentage` の大きい方（`five_hour` が null なら `seven_day` だけ）が一番小さいアカウントで起動する。キャッシュの無いアカウントは選ばない。
- タグは作らない。出荷は main への push で終わり、CI は待たない。main に入った後の CI の赤は点検（CI とルートの tests/ の受け持ちの部署）が直し、最初の手は原因の commit を git revert で戻すこと（docs/adr/0073-land-bumps-and-no-tags.md）。経緯 7。

## プラグインを作る・直す

- README（ルートと各プラグイン）は英語の 1 版だけで書く。スキルとコマンドの名前・説明・本文は日本語（docs/readme-language.md）。経緯 8。
- 作る・直す前に docs/standards/README.md の一覧を見て、当たる標準を読む（各項目の括弧に何を決めた標準かが書いてある）。スキル（`<プラグイン>/skills/*/SKILL.md`）とコマンド（`<プラグイン>/commands/*.md`）は docs/standards/skill-authoring.md（本文の長さ・別ファイルへの分け方・description）を必ず読む。
- works（コードの直しの依頼を AI の段の流れで回す Archon の pack）の決まり（作り・出荷・darkfactory の回し方）は works/CLAUDE.md に在り、works/ の下のファイルに触れたときにしか読み込まれない（https://code.claude.com/docs/en/memory#how-claude-md-files-load ）。works/ のファイルを読まずに darkfactory の run を打つ・works の版を出すときは、先に works/CLAUDE.md を読む。
- convergence-loops の本体は works のために直さず、要素は写して works の側で育てる（写した元の版は works/.shared/core/COPIED_FROM などに残す）。graphloops の写しの元は git の履歴にだけ在る。経緯 4。
- darkfactory（works の直しを流す工場）の run（`works/dev/use.sh start`）の起動・ゲートの答え・resume は Bash の run_in_background で打ち、終わりの知らせで次の手を打つ。nohup や & で切り離さず、フォアグラウンドで待ち続けない。keychain のトークンの値は表示も保存もしない（渡し方は works/CLAUDE.md の「darkfactory を Claude Code から回す」）。経緯 14。

## 試験

- 試験はローカルで回さず、main に入った後の CI に任せる。作業場でも `--land` のゲートでも、`bash tests/run.sh`・`sh works/tests/run.sh`・pytest・unittest・模擬実行のスクリプト（simulate.py など）・変異テスト（tests/mutate.py・mutmut・works/dev/selfcheck.py）は打たず、サブエージェントにも回させない（docs/adr/0077-tests-run-only-in-ci.md）。works の試験の決まり（works/CLAUDE.md の「出荷」の 1）も同じで、works のコードと試験はどの部署も触らない。経緯 9。
- ローカルで回してよいのは、試験を走らせない数十秒の検査だけ: `bash scripts/light-check.sh`（何を回すかは同じファイル）と `python3 works-dispatch/dispatch/terms.py --fix <ファイル>`。
- 試験の件数の定数は持たない。試験を消した・説明を書き換えたブランチは、結果報告の前に `python3 tests/removed-tests.py` を打ち、出た一覧を要約の決め手に書いて見直し役（inspector か初見の読み手）にも見せる（止めない。意図どおりかを人と見直し役が見る）。経緯 10。

## ローカルの操作

- プロセスを止める時は pkill -f の広い形を使わず、pid と cwd を確かめて止める。
- 本社には main を出しておき、ブランチの作業は worktree でする。`--land` が本社のファイルをそろえるのは本社に main が出ているときだけで、ほかのブランチだと本社を読む会話（my_notes の司令塔など）が古いファイルを読む。経緯 11。
- サブエージェントのモデルは仕事に適したものを選び、一律に opus を指定しない（倣う先は my_notes の `.claude/AGENTS.md` の「モデル」）。経緯 12。
  - 仕様が決まり、誤りを後ろの試験やゲートが止める実装・機械的な直し・web から集めてまとめる仕事は sonnet でよい。正確さが費用に勝つ判断や、誤りを後ろで止める仕組みの無い仕事は opus。
  - 定義の有るサブエージェント（inspector・初見の読み手など）は定義のモデルを使う。見直し役は書いた役と別のモデルにするので、同じときだけ呼ぶ側で別のモデルを指定する。fork はモデルを指定せずに継がせる。
  - 会社の形で役のモデルを下げた部署では、手を動かすサブエージェントもモデルを継がせ、opus にしない。中の手だけ opus にすると部署の費用の半分ほどが opus に残る（根拠 https://claude.com/blog/claude-model-and-effort-level-in-claude-code の "Pick a smaller model when the work is routine."）。
- 評価実行の `claude -p` は、部署の作業場（`git config --worktree` に `company.role` が有る worktree）で起動しない（フックが役の本文を足し、本物の役として動く）。一時の worktree を切り、その中で `git config --worktree --remove-section company` を打ち（切ったばかりでも元の属性が写っている。元の作業場では打たない）、`--settings '{"disableAllHooks":true}' --max-turns 1 --max-budget-usd 1` で起動する。ターンが要るときは `--max-turns` を外してよく、止め所はタスクの文に書き、`--max-budget-usd` は残す。本社では名前（`claude --name`）の無い会話に役の本文を足さず、窓口の席を `--desk` で取らせない防ぎが有るので、名前を付けずに起動してよい。経緯 13。
