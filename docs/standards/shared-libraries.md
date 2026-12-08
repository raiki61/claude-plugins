# プラグインをまたぐライブラリの標準（正本は libs/・写しは vendor/・公開の口は __all__・依存は使う側からの 1 方向・版は同じ commit で揃える）

2 つ以上のプラグインが使う部品を、ライブラリとして作り・配り・直すときの形。
読むのは、プラグインの Python とシェルの部品を書く・直す各担当と、ライブラリの正本を預かる担当（仕組み）。新しく書く物は今日からこの標準に合わせ、今ある物は [README](README.md) の台帳の 11 回目のタスクで各担当が合わせる。
棚卸しの結果・比べた既製品・移す順は[設計の文書](../specs/2026-12-08-shared-libraries-design.md)に在る。今壊れている物は無い。今の写しは全部 `scripts/shared-copies.py` が揃いを見ているので、下の決まりは置き場と口と向きを揃えるための物。

対象は [README](README.md) の「対象」の 5 つのプラグイン（attention・convergence-loops・gates・tiers・works-dispatch）と rent-or-buy、ライブラリの正本の置き場 `libs/`、ルートの `scripts/`。works は外す（ルートの CLAUDE.md の「試験」で、どの部署も触らない）。

この文書で使う語:

- ライブラリ: 2 つ以上のプラグインが import か source して使う部品。正本は 1 つで、使うプラグインは写しを持つ。
- 写して配るツール: ほかのプラグインのコマンドを、import せずにパスで起動して使うために、フォルダごと写した物（今は attention の whose-turn を works-dispatch が写して起動する物だけ）。
- 正本・写し・印: 正本は直す 1 本。写しは正本とバイトで同じファイルで、本文に印の行 `shared-copy: <正本の path>` を持つ（印の書き方と訳は `scripts/shared-copies.py` の冒頭と[部品の共有とモジュールの境界の標準](module-boundaries.md)の決まり 1）。
- ソースのルート: そのプラグインの `tach.toml` の `source_roots` に書いたフォルダ。入口のスクリプトが `sys.path` に足して、部品を平らな名前で import する所（attention は `scripts/lib/`、gates は `hooks/`、works-dispatch は `dispatch/`、convergence-loops は `scripts/`、tiers は `lib/`、rent-or-buy はプラグインのフォルダ）。

## なぜ要るか

2026-12-08 までの整理で、重なったコードは 0 件になった（`scripts/code-dirt.sh`）。ただ、重なっていた物を寄せただけで、ライブラリとして決めた物ではなかった。測った形（設計の文書の「棚卸し」）:

- 正本の置き場が 4 通りに散っていた（ルートの `scripts/`・ルートの `multi-account/`・attention の `scripts/lib/`・works-dispatch の `hooks/`）。ルートの `scripts/claude_auth.py` は、どの担当の受け持ちにも入っていなかった。
- 写しの置き場と読み方が 3 通りだった（gates は `hooks/` の直下に平らに、attention は `scripts/lib/` に平らに置いて `import claude_auth`、works-dispatch は `dispatch/vendor/` に置いて `from vendor import claude_auth`）。
- どの名前が公開の口かを書いた物が無く、使う側は中身の名前まで読んでいた（例: multi_account_lib の `ranking` から 14 の名前）。
- ファイルのロック（flock と msvcrt）と原子的な書き込みは、似た役目を各プラグインが別のコードで持つ（重なりの照合は重なりを出していない）。これは先回りして 1 つに寄せず、どれかのプラグインが同じ関数を写す時に切り出す（決まり 1）。[機械が読む値の受け渡しの標準](machine-readable-values.md)の決まり 6（プラグインをまたいで同じ処理を写すときは写しの仕組みに載せる）も、写す時の決まり。

写して配る形そのものは変えない。プラグインは 1 つずつ配られ、入れた後の置き場に自分のフォルダしか無い（Claude Code の文書 [Plugin loading](https://code.claude.com/docs/en/plugins/loading)「Files outside the plugin directory aren't copied」）。公式の symlink の道（[Host and maintain a marketplace](https://code.claude.com/docs/en/plugins/host-marketplace)「Share files within a marketplace with symlinks」）は、Windows の Git が既定で symlink を作らない（[Git for Windows の Symbolic Links](https://gitforwindows.org/symbolic-links)「Git for Windows disables support for symbolic links by default」）ので採らない（設計の文書の「比べた既製品」）。

## 決まり

1. **ライブラリは先に設計して作らない。小さな関数で書いた物を、2 つ目の使う側が現れた時に `libs/` へ切り出す。** 各プラグインは、役目ごとの小さな関数で書く。同じ関数を別のプラグインも要ると分かった時（写そうとした時か、重なりの照合 `scripts/code-dirt.sh` が重なりを出した時）に、その関数を `libs/` へ切り出し、両方が写しを使う。持ち主の言葉（2026-12-08）「基本的に、全部は小さくメソッド事に作っていって、いけばそのうちそれがライブラリになる余地が見えてくるってものでしょ」。今 1 か所でしか使わない物は、ほかのプラグインに似た役目の自前の物が在っても、先回りしてライブラリにしない（似た物の書き換えは振る舞いの差を生み、得は使う側が現れるまで出ない）。既にライブラリが在る役目を新しく要るプラグインは、自分で書かずにその写しを使う。切り出す物は、中身が数行の慣用句を超え、各自で書くと割れやすい物（OS の違い・失敗の扱い・外の形の読み方）に限る。1 つのプラグインでしか使わない物と、使う側の言葉（部署・会社の形・PR のターンなど）を持つ物はプラグインに留める。標準出力を UTF-8 に替える 3 行のような慣用句は、ライブラリにせず各自で書く（既製の検査 `scripts/sub-encoding.py` が形を見る）。今のライブラリと、留めた物の訳は設計の文書の「棚卸し」。
2. **ライブラリの正本は、リポジトリ直下の `libs/<名前>/` に置く。** どのプラグインの中にも置かない（正本が使う側の 1 つの中に在ると、ほかの使う側がそのプラグインの中身に頼る向きになる）。フォルダには、import か source する物（モジュール 1 本・パッケージ 1 つ・シェルの部品 1 本）と、英語の README（公開の口と使い方。[README の言葉の決まり](../readme-language.md)）と、試験（`tests/`。CI で回す）を置く。受け持ちは仕組み（`.claude/company.toml`）。写して配るツールは、そのコマンドを持つプラグインが正本を持つ（ツールはそのプラグインの成果物で、ほかの使う側はパスで起動するだけ）。
3. **ライブラリは標準ライブラリだけを使い、ほかのライブラリと使う側を import しない。** 依存の向きは使う側からライブラリへの 1 方向だけにする。パッケージの中のモジュールは相対の import で読み合い、写した先の置き場の名前に縛られない。文法は、そのライブラリを使う側のうち一番古い Python で読める形にする（使う側が要る版は [OS をまたいで動かす標準](cross-os.md)の決まり 1。tiers の `bin/tiers` は 3.8、works-dispatch の `limits.py` は macOS 付属の 3.9 で動く）。
4. **公開の口は `__all__` に書き、中身の名前は `_` で始める。** モジュール 1 本のライブラリはそのモジュール、パッケージは `__init__.py` か、使う側が import するモジュールごとに `__all__` を持つ。使う側は `__all__` に在る名前だけを使う。Python の文書の決まり（[PEP 8 の Public and Internal Interfaces](https://peps.python.org/pep-0008/#public-and-internal-interfaces)「To better support introspection, modules should explicitly declare the names in their public API using the `__all__` attribute.」「Even with `__all__` set appropriately, internal interfaces (packages, modules, classes, functions, attributes or other names) should still be prefixed with a single leading underscore.」）に合わせた。シェルの部品は、頭のコメントに、source した側が使う変数と関数を書く。
5. **使うプラグインは、ソースのルートの下の `vendor/` に写す。** Python のライブラリは `vendor/<名前>.py` か `vendor/<名前>/` に置き、`from vendor import claude_auth`・`from vendor.multi_account_lib import settings` の形で読む。`vendor/` には空の `__init__.py` を置き、ほかの置き場の `vendor` と混ざらない普通のパッケージにする。シェルの部品は、source するスクリプトの在るフォルダの下の `vendor/` に置き（例 `hooks/vendor/pick-python.sh`）、source の行も `vendor/` を指す。そのスクリプトをほかの置き場へ写して起動する物（works-dispatch の `limits_tabbar.py` の `ENTRY_PARTS`）も、写す先の並びを同じにする。写して配るツールは `vendor/<ツールの名前>/` に、正本のフォルダの中の並び（コマンドと、それが読む `lib/` など）をそのまま写して、パスで起動する。パッケージのライブラリは、正本のフォルダの全部のファイルを写す（一部だけを写さない）。
   - 置き場の名前を `vendor` にした訳: pip は先頭に `_` を付けた `_vendor` を使う（[pip の vendoring の決まり](https://github.com/pypa/pip/blob/main/src/pip/_vendor/README.rst)）が、`_` は外の import する側に「中身」と知らせる印で、プラグインのフォルダを外から import する者は居ない。works-dispatch が既に `dispatch/vendor/` に claude_auth と multi_account_lib を置き、5 つのモジュールが `from vendor ...` の形で読んでいるので、そちらに揃えた。
6. **写しは直さない。正本を直し、同じ commit で全部の写しへ配る。** 配るのは `python3 scripts/shared-copies.py --sync <直した正本>`。ライブラリにも写しにも版の番号を付けず、同じ commit の正本と写しがバイトで同じことを版の揃いとする（このリポジトリはプラグインにも版を付けず、commit の SHA を版にする。[docs/adr/0073-land-bumps-and-no-tags.md](../adr/0073-land-bumps-and-no-tags.md)）。公開の口を変えるときは、正本と全部の使う側を同じ commit で直す（CI は同じ commit の両方を試すので、割れたら赤になる）。pip の決まり（「Vendored libraries MUST not be modified except as required to successfully vendor them.」）と同じで、pip が `vendor.txt` に書く版の代わりに、印の行が写した元を指す。このリポジトリの外が写すときは、[multi-account の設計の 4](../../multi-account/docs/design.md) のとおり、正本の commit の SHA を決めて写し、写しの隣に SHA を書く。
7. **使う側の `tach.toml` に、写したライブラリを置き場として書く。** Python のライブラリごとに `[[modules]]` の `path = "vendor.<名前>"` と `depends_on = []` を書き、使う側のモジュールの `depends_on` に名指す（works-dispatch の `tach.toml` の `vendor.claude_auth`・`vendor.multi_account_lib` の形）。写して配るツールは import しないので、`exclude` に入れる。

## 守らせ方

- 決まり 6 の揃い: `scripts/shared-copies.py`（軽い検査 `bash scripts/light-check.sh` と CI）。
- 決まり 5 の置き場: 汚れの照合の jscpd（`scripts/code-dirt.sh` と `.jscpd.json`。軽い検査と CI）。jscpd は `vendor/` の下だけを見ないので、`vendor/` の外に置いた写しは正本との重なりとして赤になる。jscpd が見ない物は止まらない: 中身が説明の文だけの短いファイル（パッケージの `__init__.py` など。jscpd の線の 50 トークン・5 行に届かない。同じフォルダのほかの写しが止まる）、`.md` の写し（jscpd は Python・JavaScript・シェルだけを見る。役の定義の写しは Claude Code が読む `agents/` に置くので、もともと `vendor/` に置けない）、jscpd が見ない `works/` と試験のフォルダの下の写し。前は `scripts/shared-copies.py` が置き場も見ていたが、同じことを 2 つの検査で見ていたので外した（タスク f93062）。
- 決まり 5 のパッケージの全部のファイルを写すこと: 機械では先回りして見ない。使う側が 1 つのパッケージなら、欠けた写しの正本は写し先の無い組として `scripts/shared-copies.py` が赤にする。使う側が 2 つ以上のパッケージ（今は multi_account_lib を works-dispatch と gates が写す）の欠けは、欠けたモジュールを読む import が CI の試験で落ちる。どこからも読まれないモジュールの欠けは動きを壊さないので、見直しの役が見る（タスク f93062 で、`scripts/shared-copies.py` のパッケージの欠けの項目を外した）。
- 決まり 3 と 7: 使う側の `tach.toml`（CI と軽い検査の `tach check`）。ライブラリが使う側やほかのライブラリを読むと、`depends_on = []` の置き場からの向きとして赤になる。
- 決まり 4: 機械では守らせない。Tach の公開の口の検査（[Tach の interfaces](https://docs.gauge.sh/usage/interfaces)）は import の文だけを見るが、使う側の多くはモジュールを import して `claude_auth.config_dir` のように属性で読むので、検査が素通りする。見直しの役が見る。
- 決まり 1・2: 機械では守らせない。新しい写しを作る担当が、この標準と設計の文書の棚卸しを見て決める。
