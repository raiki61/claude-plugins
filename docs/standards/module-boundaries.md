# 部品の共有とモジュールの境界の標準（プラグインの間は写して揃える・プラグインの中は Tach で向きを書いて守る・循環を作らない・役目で分ける）

プラグインの間で同じ部品を使うときの形と、プラグインの中のモジュール（Python のファイル 1 本、またはフォルダ 1 つ）の依存の向きの守り方。Tach は、モジュールごとに頼ってよい先を設定に書き、外れた import を赤にする検査のツール（決まり 2）。
読むのは、プラグインの Python を書く・直す各担当。新しく書く物は今日からこの標準に合わせ、今ある物は [README](README.md) の台帳の 10 回目のタスクで各担当が合わせる。
測った数・根本の原因・順は[設計の文書](../specs/2026-12-06-parts-and-boundaries-design.md)に在る。今壊れている物は無い。下の例は、直すときに触る所と壊れる所が大きくなる余地。

対象は [README](README.md) の「対象」の 5 つのプラグイン（attention・convergence-loops・gates・tiers・works-dispatch）と rent-or-buy。

この文書で使う語:

- 担当・各担当: プラグインごとの受け持ちを持つ部署（works-dispatch が仕事ごとに立てる、役を持った別の会話と作業場）。受け持ちは `.claude/company.toml` の `[[skills]]` に在る。
- 点検: CI とルートの `tests/` の受け持ちの担当。
- タスク番号: works-dispatch の `--ask` がタスクに付ける 6 桁の番号（例: 9947df）。
- 台帳: [README](README.md) の後ろの、標準ごとのタスクと結果の記録。

## なぜ要るか

変わる理由の違う物を 1 か所に置くと、1 つの直しがほかへ波及する（Robert C. Martin「The Single Responsibility Principle」https://blog.cleancoder.com/uncle-bob/2014/05/08/SingleReponsibilityPrinciple.html 「We want to increase the cohesion between things that change for the same reasons, and we want to decrease the coupling between those things that change for different reasons.」）。
依存の向きを書いた物が無いと、向きの崩れは赤にならない。2026-12-06 の測りでは、どのプラグインにも向きを書いた物が無く、関数の中の import で隠れた循環が 4 組在った（works-dispatch の `orders`・`landing`・`reorg`・`wake_hook` の組など。互いに行き来できるモジュールの塊を 1 組と数えた）。

## 決まり

1. **プラグインの間で同じ部品を使うときは写し、印と `scripts/shared-copies.py` で揃える。** 正本を 1 つ決め、写しの本文（`.py` は docstring か頭のコメント、`.md` は frontmatter）に印の行 `shared-copy: <正本の path>` を書き（語の直しで書き換わらないよう ASCII にした。訳は `scripts/shared-copies.py` の冒頭）、直すのは正本だけにして `python3 scripts/shared-copies.py --sync <正本>` で配る。共有の部品だけのプラグインを作って import で寄せない（入れた後の置き場には自分のフォルダしか無く、相手の版を実行の時に探すことになり、版のずれを CI が見ない）。相手を `bin/` のコマンドとして呼ぶだけなら、plugin.json の `dependencies` と `bin/` の道（works-dispatch が tiers を呼ぶ形）も使ってよい。正本と写しの置き場・公開の口・版の揃え方は[プラグインをまたぐライブラリの標準](shared-libraries.md)が決める（正本は `libs/`、写しは `vendor/`）。
2. **プラグインの中のモジュールの依存の向きは、そのプラグインのフォルダの `tach.toml` に書く。** ツールは Tach（https://github.com/gauge-sh/tach 。モジュールごとに頼ってよい先 `depends_on` を書き、`tach check` が外れた import を赤にする）。`source_roots` には、スクリプトが隣を import するフォルダ（例: `dispatch`・`hooks`・`scripts`）を書く。import-linter はパッケージ（`__init__.py` の在るフォルダ）しかルートに取れず、このリポジトリの平らなスクリプトの並びに当たらない（設計の文書の「境界の検査のツール」）。CI は版を固定した Tach で、`tach.toml` の在るプラグインごとに `tach check` を回す。
3. **循環を作らない。** `tach.toml` に `forbid_circular_dependencies = true` を書く。関数の中の import も数える（Tach はこれも拾う）。起動を軽くするために関数の中で import するのはよいが、循環を避けるためにはしない。循環になるなら、両方が使う物を下のモジュールへ移す。フックの入口から読むモジュールを移すときは、移した先が起動の時に読み込む量を増やさないかを見る（フックはツールの呼び出しごとに起動するので、読み込みが増えると毎回遅くなる）。今ある循環を解くまでは、その `tach.toml` だけこの行を外し、外した訳と解くタスクのタスク番号を注記に書く。
4. **モジュールを足す・分けるときは、同じ commit で `tach.toml` に置き場と `depends_on` を書く。** `tach sync`（今の import を `depends_on` に写すコマンド）は、今の形を初めて写すときだけ使い、その後は意図した向きを手で書く（写すだけだと、崩れた向きもそのまま通る）。
5. **ファイルは行数でなく役目で分ける。** 変わる理由の違う物（例: 入口の引数の読み・判断・外のコマンドの呼び出し・表示）を別のモジュールにする。フック・スキル・使う側が打つ入口のファイルの名前とパスは変えず、中身だけを隣のモジュールへ移す（パスを変えると、使う側の直しが要る）。

## 守らせ方

- 決まり 1: `scripts/shared-copies.py`（軽い検査 `bash scripts/light-check.sh` と CI）。
- 決まり 2〜4: CI の `tach check` と、軽い検査 `bash scripts/light-check.sh` の中の `tach check`（Tach が入っている機械でだけ回す）。どちらも点検が入れる（台帳の 10 回目、タスク 9947df）。入るまでは、各担当が `tach.toml` を書き、CI に任せる。
- 決まり 5: 機械では守らせない。分けるかは受け持ちの担当が中を読んで決める。
