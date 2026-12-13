# プラグインの部品の整理・共通化・モジュールの分け方の設計（2026-12-06）

持ち主の言葉（2026-12-05）「claudepluginsの部品の整理とか共通化とか切り出しとかしていきましょうか。あとはディレクトリやモジュールとしてフォルダきって分割とか」「で決めるときはそもそもメタにこの問題の根本原因を考えて、いらなかったらごっそり汚い領域を削除したりしてもいい」を受けた頼み（タスク 20261205-214732-0be71a。元は my_notes の相談のタスク 0a5a53）の設計。
先に全体を測り、根本の原因から、消す・揃える・分ける物を順と見込みを付けて並べる。決まりとして続けて守る物は[部品の共有とモジュールの境界の標準](../standards/module-boundaries.md)に置いた。

読み手: 持ち主（このリポジトリの持ち主。頼みを出した人）は、結論の 1 の graphloops を消すかを選んだ（消すと選び、2026-12-06 に消した）。ほかの項目は、下の「順と見込み」で名指しした担当の部署へ頼んだ。

この文書で使う語:

- **my_notes**: 持ち主の、このリポジトリとは別のノートのリポジトリ。プラグインを入れて使う側で、自分の会社の形（`.claude/company.toml`）を持つ。
- **部署・担当**: works-dispatch（このリポジトリのプラグイン）が仕事ごとに立てる、役を持った別の会話と作業場。担当は、受け持ち（預かるファイルの範囲）を持って続けて居る部署で、名前と受け持ちは `.claude/company.toml` に書いてある。この文書に出る担当は次のとおり。
  - 仕組み: works-dispatch・tiers・rent-or-buy
  - 点検: gates と、CI・ルートの `tests/`
  - 見直し: convergence-loops と graphloops
  - 見渡し: attention
  - 説明書: プラグインをまたぐ文書（ルートの README・CLAUDE.md・CONTRIBUTING.md・docs/）と `.claude/company.toml`
- **graphloops**: convergence-loops（レビュー・調べなどを結果が変わらなくなるまで回すスキルの集まり）の手順を、会話でなくプログラム（エンジン）が段ごとに回すプラグイン。スキルは review-graph（コードの変更のレビュー。2026-10-19 に消した）と research-graph（調べ）。2026-12-06 にプラグインごと消した。
- **works・works-factory**: works はコードの直しの頼みを AI の段の流れで回す別立ての大きな物（下の表で 26 万行）で、works-factory はその工場の版を固定する置き場。どの部署の受け持ちでもなく、ルートの CLAUDE.md で部署が触らないと決めてあったので、この整理の対象から外し、数も分けて出す（works-factory は 2026-12-06、works は 2026-12-09 に消した）。

## 結論

1. **一番効くのは graphloops を消すこと**（持ち主が選ぶ物で、2026-12-06 に消した）。works と works-factory を除いたリポジトリの約 4 割（約 13.7 万行。うち試験と期待値が約 10.3 万行、コードとグラフが約 3.3 万行）を持ち、CI が 1 つの job だった頃の試験の実行時間（`tests/run.sh` を回す時間。962 秒のうち 808 秒）の約 84% を食い、直近 60 日に commit 320 本を受けた。それなのに、確かめた範囲（人が打ったコマンド・エージェントのスキルの呼び出し・残す置き場）では、直近 90 日に一度も使われていない。
2. **プラグインの間の共通化は今の形（写しを残して機械で揃える）のままにする。** works と works-factory を除くと、印の無い写し（機械が見張っていない写し）は 4 行の関数 1 つだけで、ほかの写しは全部、印を付けて `scripts/shared-copies.py` が見張っている。
3. **直すのはプラグインの中の境界。** モジュールの依存の向きをどこにも書いておらず、関数の中の import を含む循環が 4 組（works-dispatch 2・graphloops 2）、2,000 行を超えるファイルが 11 本（試験を除くと 6 本）在る。境界を Tach（Python のモジュールの依存を設定のファイルに書いて検査するツール）で書き、CI で守ってから、循環を解き、大きいファイルを役目で分ける。

## 測った物（2026-12-06、main 7c52bf3d）

### プラグインごとの大きさ

`git ls-files` の行数。py は Python、md は Markdown。

| 置き場 | ファイル | 行 | py | md | 60 日の commit |
|---|---|---|---|---|---|
| graphloops | 617 | 136,565 | 50,995 | 2,860 | 320 |
| works-dispatch | 181 | 67,060 | 58,904 | 6,446 | 1,237 |
| tests（ルート） | 60 | 44,137 | 22,192 | 242 | 616 |
| attention | 194 | 33,527 | 14,263 | 11,114 | 450 |
| gates | 14 | 12,959 | 10,968 | 1,806 | 417 |
| docs | 132 | 11,196 | 920 | 9,918 | 323 |
| convergence-loops | 65 | 6,755 | 2,761 | 2,873 | 96 |
| tiers | 21 | 3,677 | 2,332 | 539 | 106 |
| rent-or-buy | 23 | 2,913 | 1,649 | 830 | 67 |
| scripts（ルート） | 10 | 1,800 | 1,642 | 0 | 83 |
| works（測るだけ） | 1,800 | 262,758 | 160,209 | 26,401 | 536 |
| works-factory（測るだけ） | 11 | 1,162 | 180 | 853 | 167 |

graphloops の 136,565 行のうち 103,395 行が `graphloops/tests/`（その中の 70,546 行が試験の期待値の JSON 370 本）。

### 長いファイル

works を除く Python 347 本のうち、1,000 行を超えるのが 39 本、2,000 行を超えるのが 11 本（試験を除くと 6 本）。試験でない物の上位:

| ファイル | 行 | 受け持ち |
|---|---|---|
| gates/hooks/coldread-gate.py | 7,613 | 点検 |
| graphloops/rules/review-loop.py | 4,957 | 見直し |
| attention/scripts/catchup.py | 3,188 | 見渡し |
| works-dispatch/dispatch/orders.py | 2,938 | 仕組み |
| works-dispatch/dispatch/dispatch.py | 2,779 | 仕組み |
| graphloops/engine/commands.py | 2,743 | 見直し |
| works-dispatch/dispatch/wake_hook.py | 1,984 | 仕組み |
| gates/hooks/search-gate.py | 1,842 | 点検 |
| attention/scripts/whose-turn.py | 1,658 | 見渡し |

### プラグインの間の写し

関数の本体（docstring を除いた構文の木）が同じ物を、最上位のフォルダをまたいで集めた。

- works と works-factory を除くと、印の無い写しは `_mtime`（4 行。attention/scripts/lib/catchup_html.py と works-dispatch/dispatch/vscode.py）の 1 つだけ。名前が同じで中身の違う小さい関数（`_git`・`child_env` など）は、どれも数行で、揃えても得が無い。
- 印の在る写し（`scripts/shared-copies.py` が見張る 13 組）: claude_auth.py（305 行 × 6 か所）、attention の whose-turn.py と lib/ の 6 本を works-dispatch の `dispatch/vendor/` へ写した物（計 2,216 行）、convergence-loops の役の定義 5 本を works へ写した物。
- works の `.shared/core/` は graphloops 0.21.0 などからの写しで、関数の重なりの 291 組のほとんどがここ。決まり（ルートの CLAUDE.md「graphloops・convergence-loops の本体は works のために直さず、要素は写して works の側で育てる」）どおりの写しで、元と揃えない。

### 依存の向き

- プラグインの間（plugin.json の `dependencies`）: works-dispatch → tiers、graphloops → convergence-loops、convergence-loops → pr-review-toolkit、works → gates と pr-review-toolkit。循環は無い。tiers は `bin/` のコマンドを Claude Code が PATH に入れる道で呼ばれる。
- プラグインの中（`ast` で import を全部拾い、互いに行き来できるモジュールの塊〔強連結成分〕を出した。塊 1 つを循環 1 組と数える。関数の中の import も数える）:
  - works-dispatch/dispatch（68 モジュール・314 本）: 循環 2 つ。`orders`・`landing`・`reorg`・`wake_hook` の 4 つと、`nodes.accounts` と `wiring`。どれも関数の中の import を含む（orders↔landing・orders↔wake_hook は両側とも関数の中）。多くは起動を軽くするための物（例: orders.py 2850 行「--land の流れは Stop フックでは要らないので、ここで読む（フックが読み込む物を増やさない）」）。
  - graphloops（34 モジュール）: 循環 2 つ。`engine.util`・`engine.schema`・`engine.pointers`・`engine.render` の 4 つと、`engine.hist` と `engine.rules`。pointers.py 34 行に「schema と pointers は互いを引く…ので、使う所で import する」。
  - attention/scripts・gates/hooks・convergence-loops/scripts・tiers・rent-or-buy: 循環は無い。
- どのプラグインにも、モジュールの依存の向きを書いた物は無い（import-linter・Tach の設定は 0 件）。

### 使われ方（直近 90 日、4 アカウントの会話の記録）

人が打ったスラッシュのコマンドの回数: attention:catchup 760・attention:my-turn 560・attention:my-turn-deep 148・works-dispatch:dispatch 122・attention:whose-turn 71・attention:check-world 64・convergence-loops:review-loop 8。graphloops の物は 0 回で、`graphloops/<版>/scripts/loop.py` を打った記録も 0 回。直近 60 日にエージェントが Skill のツールで呼んだ数でも、graphloops:research-graph は 0 回。
4 アカウントの `plugins/data/graphloops-raiki61/`（盤面を残す置き場）はどれも空。graphloops のフック（`hooks/record-read.py`。Read のたびに発火し、盤面の在る会話でだけ記録を残す）の発火の回数は数えていない。my_notes の会社の形は、3 つの部署で graphloops を無効にしている（my_notes の `.claude/company.toml` の `enabledPlugins`）。

## 根本の原因

1. **写しが生まれる訳は今も当たる。** プラグインは 1 つずつ配られ、入れた後の置き場には自分のフォルダしか無い（`scripts/shared-copies.py` の冒頭の実測）。Python の import で別のプラグインの置き場を引くには、`installed_plugins.json` から相手の版の置き場を探すことになり、相手の版が自分と合っている保証が無い。だから写して、割れたら赤にする今の形が合う。印の無い写しがほぼ無いので、写しは問題の原因になっていない。
2. **使っていない物を直し続けている。** graphloops の主なスキル review-graph は 2026-10-19 に消し、役目は works に移った（works はその写しを 0.21.0 で止めて自分で育てる）。残った research-graph は使われていないのに、graphloops は 60 日で 320 本の commit を受け、CI が 1 つの job だった頃の試験の実行時間の約 84% を食っていた（`.github/workflows/test.yml` 27 行の注記「tests/run.sh 962 秒のうち graphloops の台本が 808 秒」。今の CI は job を分けたので、今の割合は測っていない）。直す前に使われているかを測る段が無かった。
3. **プラグインの中の境界を書いていない。** 依存の向きを書いた物が無いので、循環ができても赤にならず、関数の中の import で行き来する循環が 4 組できた。大きいファイルも、分ける先の置き場と向きが決まっていないので、足すたびに同じファイルに積まれる。

## 決めたこと

### 共通化の形: 写しを残して機械で揃える（今のまま）

比べた形:

- **共有の部品のプラグインに寄せて import する**: 実行の時に相手の置き場と版を探す道が要り、版がずれても CI は気づかない（CI はリポジトリの同じ commit の両方を試す）。入れる順と版の依存も生まれる。採らない。
- **写しを残して機械で揃える（生成で配るのと同じ）**: 今の形。1 つの正本から写しを書き出す（`scripts/shared-copies.py --sync`）ので、「生成で配る」形はもうこれに入っている。pip も依存を自分の中に写して配る（[pip の vendoring の決まり](https://github.com/pypa/pip/blob/main/src/pip/_vendor/README.rst)）。

決め: 今の形を続ける。費用は写しを直すときの `--sync` の 1 行で、正本を除いた写しの分は約 3,700 行（claude_auth の 5 か所と attention の 7 本）。
コマンドとして呼ぶだけの部品は、tiers と同じ `dependencies` と `bin/` の道も使えるが、attention の whose-turn を works-dispatch がこの道で呼ぶと、works-dispatch を入れると attention も入る形になり、出力の形の版のずれを CI が見なくなる。得は写し 2,216 行を消すことだけなので、替えない。

### 境界の検査のツール: Tach

材料の import-linter と Tach を、works-dispatch の平らなフォルダ（`dispatch/*.py` を `import orders` の形で読む）に当てて確かめた（2026-12-06、手元の一時の venv。ツールを選ぶための一度きりの確かめで、試験は走らせていない。以後の `tach check` は標準の「守らせ方」のとおり CI と軽い検査に任せる）。

- import-linter 2.17 は `'dispatch' is a module, not a package. root_packages should only contain packages (directories with __init__.py), not individual .py files.` で止まった。このリポジトリのプラグインは、スクリプトを並べて隣を import する形がほとんどで、パッケージに直すと、フック・スキル・試験が打つパスが全部変わる。
- Tach 0.35.3 は `source_roots` に平らなフォルダを書けば動き、関数の中の import（landing.py 67 行）も拾い、`forbid_circular_dependencies = true` で `orders`・`landing`・`reorg`・`wake_hook` の間の循環を赤にした。リポジトリは 2026-10 に版を出しており、保守されている（https://github.com/gauge-sh/tach ）。

決め: Tach を使う。設定は各プラグインのフォルダの `tach.toml`（受け持ちの担当が持つ）。CI は版を固定して入れ、`*/tach.toml` の在るプラグインごとに `tach check` を回す（点検が持つ）。

### 分け方の基準

ファイルの行数で切らず、変わる理由（役目）で分ける（単一責任の原則。Robert C. Martin「The Single Responsibility Principle」https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html 「We want to increase the cohesion between things that change for the same reasons, and we want to decrease the coupling between those things that change for different reasons.」）。
上の 2,000 行を超えるファイルは、分ける先を探す候補として挙げただけで、分けるかは受け持ちの担当が中を読んで決める。分けたら同じ commit で `tach.toml` に置き場と向きを書く。

### しないこと

- プラグインを Python のパッケージに作り替えること（import-linter のため）。パスが全部変わる割に、Tach で同じ検査ができる。
- ルートの `tests/` のプラグインごとの試験（attention 12 本・gates 7 本・graphloops 4 本・works-dispatch 3 本）をプラグインのフォルダへ移すこと。移すと試験が利用者の置き場まで配られ、得は直すときに開くフォルダが 1 つ減るだけ。
- プラグインを束ねる・増やすこと。プラグインの間の依存に循環は無く、配る単位（入れて使う単位）として今の分け方に困りごとが見つからなかった。

## 順と見込み

見込みは部署の会話の数（1 つの頼みを 1 本と数える）。動きを変えない整理と、動きを変える直しは、頼みと commit を分ける。
頼み（works-dispatch で部署へ出す仕事。番号はタスク番号の末尾 6 桁）の一覧は[標準の台帳](../standards/README.md)の 10 回目に並べた。

1. **graphloops を消すかを持ち主に問う**（動きを変える。この文書の中でなく、タスク 0be71a の結果報告〔依頼元へ結果を返す要約〕の残った疑問に、持ち主が選ぶ問い〔`owner:choose`〕として書いて返した。持ち主は消すと選び、2026-12-06 に消した）。消すときの頼みは次の 3 本で、見込み 3 本。graphloops に当たる下の 4・5 は、消すかが決まるまで止めた。
   - 見直し: graphloops/ を消し、convergence-loops の research-loop の description と本文から research-graph の名指しを外す。convergence-loops/scripts/dep-names.py の graphloops の照合を外す。
   - 点検: CI（test.yml の graphloops の段・cover-moved.yml・mutation.yml）とルートの `tests/` の graphloops の物。`scripts/claude_auth.py` の写し先の一覧から graphloops を外す（写しは 6 か所から 5 か所になる）。
   - 説明書: `.claude-plugin/marketplace.json` の graphloops の項目、ルートの README・CONTRIBUTING.md の graphloops の記述、`.claude/company.toml` の見直しの description、`docs/` の graphloops の物（docs/loop-graph/・graphloops-prior-art.md・graphloops-rearchitecture.md・loop-contract.md）。
   - works は触らない（誰の受け持ちでもない）。works の `.shared/core/COPIED_FROM` は写した元の commit を書いてあり、元は git の履歴から引けるので、消しても works は壊れない。works/CLAUDE.md の graphloops への言及も残す。
   - 使う側で直す所: my_notes の `.claude/company.toml` の `enabledPlugins` の `"graphloops@raiki61" = false`（3 か所。残しても害は無いが、消えたプラグインの名前が残る）。各アカウントの入れたプラグインを外す（`claude plugin uninstall graphloops@raiki61`）。
2. **Tach の検査を CI と軽い検査に入れ、gates に最初の `tach.toml` を置く**（点検。見込み 1 本）。プラグインの動きは変えないが、main の CI に新しい赤の条件が増える。赤になったら、ほかの赤と同じく、原因の commit を git revert で戻す（docs/adr/0073-land-bumps-and-no-tags.md）。
3. **残りのプラグインに `tach.toml` を置く**（動きを変えない。見込み 3 本。2 が main に入ってから並べてよい）。
   - 見直し: convergence-loops（循環なし）。
   - 見渡し: attention（循環なし。2026-12-06 に my_notes で作り直していた check-world の `attention/steps/world/` は外す。2026-12-14 に /check-world ごと消した（タスク 90de0f。消す前の形は commit 47c69ebb））。
   - 仕組み: tiers・rent-or-buy（循環なし）と works-dispatch。works-dispatch は、同じファイルを触る仕組みのタスク（2026-12-05 に出した、ダッシュボード `--board` の直し 5 件: ca0132 見た目の作り直し・c4776f 子が動いているのに親が完了と出る不具合・a8b7bb 管理の言葉の統一・74baba 通知を止める入口・b890b6 Markdown のプレビュー。と、カードを台帳から作る 99f423）と食い違わないよう、それらの後に並べると 2026-12-06 に決めた。循環の在る間は `forbid_circular_dependencies` を外して今の向きを写し、4 で解いてから付ける。
4. **関数の中の import を含む循環を解く**（見込み 2 本）。works-dispatch（仕組み。3 の後）と graphloops（見直し。1 で残すと決まったときだけ）。出力は変えないが、起動を軽くするための関数の中の import を外に出すと、Stop フックと待ち受けが読み込む量が変わるので、解いた後もフックが読むモジュールが増えていないかを確かめる。
5. **大きいファイルを役目で分ける**（動きを変えない。見込み 3〜4 本）。gates の coldread-gate.py（点検）、attention の catchup.py（見渡し）、works-dispatch の orders.py・dispatch.py（仕組み。4 の後）、graphloops の review-loop.py と engine/commands.py（見直し。1 で残すと決まったときだけ）。入口のファイルの名前とパスは変えず、フック・スキル・my_notes が打つコマンドは変わらない。

2・3・4 と 5 のうち graphloops を除く物は、タスク 0be71a の中で各担当へ頼んだ。

## 使う側で直す所

2〜5 は入口のファイルのパスとコマンドを変えないので、使う側（my_notes と、持ち主の勤め先のリポジトリ guided-resolver。どちらもこのリポジトリのプラグインを入れて使う）で直す所は無い。1 で graphloops を消すときだけ、上の 1 に書いた my_notes の 3 か所と各アカウントの入れたプラグインが残る。
