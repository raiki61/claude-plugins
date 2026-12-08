# プラグインをまたぐ部品をライブラリとして設計し直す（2026-12-08）

持ち主の言葉（2026-12-08）「大リファクタした結果。ライブラリ化できるものはそろってきてますか」「ライブラリを意識したかっこいい作りにしていきますか」を受けたタスク 5fae84 の設計。
全部のプラグイン（works を除く）を棚卸しし、ライブラリにする物とプラグインに留める物を分け、配り方を既製品と比べて決めた。続けて守る決まりは[プラグインをまたぐライブラリの標準](../standards/shared-libraries.md)に置いた。

読み手と求めること: 各担当は、下の「移す順」で自分の名が付いた段を、標準の台帳の 11 回目のタスクとして受けて進める。持ち主に選んでもらう物は無い（外への公開はしないと決めたので、問う物が出なかった）。

この文書で使う語は標準と同じ（ライブラリ・写して配るツール・正本・写し・印・ソースのルート）。担当の名前と受け持ちは `.claude/company.toml` と[標準の一覧](../standards/README.md)に在る。

## 結論

1. 今あるライブラリは 3 つ（claude_auth・multi_account_lib・pick-python）、新しく作るのは 1 つ（ファイルの読み書きの部品 filex）。attention の whose-turn と、それが読む 11 本の部品は、ライブラリでなく「写して配るツール」として扱う。
2. 正本はリポジトリ直下の `libs/<名前>/` に集め、仕組みが預かる。使うプラグインは、ソースのルートの下の `vendor/` に写し、`from vendor import <名前>` で読む。
3. 配り方は今の「写して印で揃える」を続ける。公式の symlink の道は Windows で壊れるので採らない。外への公開（PyPI・別のリポジトリ）はしない。

## 棚卸し（2026-12-08、main 77b4650d）

読み取り専用のサブエージェントが、attention・convergence-loops・gates・tiers・works-dispatch・rent-or-buy・multi-account とルートの `scripts/` の Python とシェルを、役目ごとに集めた。2 つ以上のプラグインが同じ役目を持つかと、中身が慣用句を超えるかで分けた（標準の決まり 1）。

### ライブラリにする物

- **claude_auth**（今の正本はルートの `scripts/claude_auth.py`。使う側は attention・gates・works-dispatch。works は commit を固めた写しを持つ）。Claude Code の設定のフォルダと、子の claude に足す認証（macOS の Keychain を含む）。使う側が読む名前は `config_dir`・`auth_env`・`auth_failed`・`account_token`・`expiry_note`・`keychain_service`・`added` と定数 3 つ。どの担当の受け持ちにも入っていなかった。
- **multi_account_lib**（今の正本はルートの `multi-account/`。使う側は works-dispatch）。アカウントの一覧の読み方・選び方・gh の鍵の環境。既にパッケージで、中は相対の import。設計は [multi-account の設計](../../multi-account/docs/design.md)。
- **pick-python**（今の正本は works-dispatch の `hooks/pick-python.sh`。使う側は gates）。Python の選び方の本体で、各プラグインの `run-python.sh` が名前と既定の版を決めてから source する。attention の `scripts/run-python.sh` と convergence-loops の `scripts/run-python.sh` は、同じ選び方を自分の中に書いている（違うのは既定の版と、選べないときの終了の値だけ）ので、使う側に足す。
- **filex**（新しく作る。今の一番まとまった物は works-dispatch の `dispatch/filex.py`）。原子的な書き込み（一時ファイルに書いて差し替える）・ファイルのロック（POSIX は flock、Windows は msvcrt）・JSON Lines の足しと読み。同じ役目を各自で書いている所:
  - ロック: gates の `hooks/coldread_common.py` の `_locked`、works-dispatch の `dispatch/filex.py` の `lock` と `dispatch/nodes/landqueue.py`。
  - 原子的な書き込み: attention の `scripts/lib/atomic.py`、gates の `hooks/coldread_log.py` の `_replace_text`、tiers の `lib/tiers_statusline.py` の `write_file`、rent-or-buy の `prompt_cache/prices.py` の `_atomic_write`、works-dispatch の `dispatch/filex.py` の `replace`。
  - OS で分かれる処理と、標準ライブラリに無い物なので、[OS をまたいで動かす標準](../standards/cross-os.md)の決まり 2 と[機械が読む値の受け渡しの標準](../standards/machine-readable-values.md)の決まり 5・6 が、もう 1 か所に寄せるよう求めている。ライブラリに入れるのは `replace`・`lock`・`LOCK_SUFFIX`・`append_line`・`Read`・`read_jsonl`。`warn`・`bad_text`（works-dispatch の知らせの文）と `inside`（作業場の中かを見る関数）はファイルの読み書きでないので works-dispatch に残す。

### 写して配るツール

- **whose-turn**（正本は attention の `scripts/whose-turn.py` と、それが読む `scripts/lib/` の 11 本: ghcli・ghpage・ghtext・outfile・people・turn・whose_turn_facts・whose_turn_posts・whose_turn_report・whose_turn_signals・whose_turn_tiers）。works-dispatch の `dispatch/nodes/prs.py` が、写しの `dispatch/vendor/whose-turn.py` をパスで起動して JSON を読むだけで、どの部品も import しない。だから公開の口はコマンドの引数と JSON の出力で、正本は attention に残す。GitHub を読む部品（ghcli・ghpage・ghtext）は、今は attention の中でしか import されないので、ライブラリにしない。

### プラグインに留める物と訳

- 外のコマンドを起動する関数（attention の `extcmd.run`、gates の `_git`、convergence-loops の `comment_ratio.git`、works-dispatch の `gitcore.run_git`、multi_account_lib の `gh._run`）: 失敗の扱いが違う（落とす・空を返す・例外・呼ぶ物を外から渡す）。1 つに寄せると、どれかの振る舞いが変わる。2 つ目の使う側が同じ扱いを要るときに見直す。
- JSON の状態の読み書き（works-dispatch の `limits_store`・`wakestate`、attention の `steps_io` など）: 数行で、filex の `replace` の上に各自で書けば足りる。
- フックの入力の読みと出力の形（gates の `gate_shell.py`、works-dispatch の `claudex.py`）: 出す物が違う（gates は止める判断、works-dispatch は会話に足す文）。
- 会話の記録（transcript の `.jsonl`）の読み: 使う側ごとに読む項目が違う（attention は時刻、rent-or-buy は使用量、works-dispatch は待ちの数、tiers はサブエージェント）。
- 標準出力を UTF-8 に替える 3 行: 慣用句（35 か所以上）。写すより書く方が安く、`scripts/sub-encoding.py` が形を見る。
- `CLAUDE_CONFIG_DIR` の既定の 1 行（tiers・works-dispatch の一部）: claude_auth の `config_dir` と同じ意味だが、300 行のライブラリを写して 1 行を替える得が無い。
- frontmatter と TOML の読み: 形が違う（TOML・YAML に近い `---`）うえ、attention は 3.9 のために TOML を自分で読む。
- herdr の呼び出し（works-dispatch）・語の検査の辞書（works-dispatch の `terms.py`。ルートの `scripts/terms.py` は importlib で正本を読み、写さない）・時刻の読み: 使う側が 1 つか、標準ライブラリで足りる。
- attention の `steps/world/copied/`: ほかのリポジトリ（works-factory）の commit を固めた写しで、台帳 `COPIED_FROM` が sha256 で見る。このリポジトリの中の写しとは別の決まり（標準の決まり 6 の「このリポジトリの外」）。

## 比べた既製品

ルートの CLAUDE.md「既製品を先に探す」に従い、作る前に探した（2026-12-08、web の一次の文書）。

- **Claude Code の symlink の道**: marketplace の中の symlink は、入れるときに中身へ置き換えて写す（[Host and maintain a marketplace](https://code.claude.com/docs/en/plugins/host-marketplace)「Elsewhere within the same marketplace: the symlink is dereferenced. The target's content is copied into the cache in its place.」）。写しも揃いの検査も要らなくなる一番の候補だった。採らない訳: Claude Code は marketplace を利用者の機械の git で clone し、Windows の Git は既定で symlink を作らない（[Git for Windows の Symbolic Links](https://gitforwindows.org/symbolic-links)「Git for Windows disables support for symbolic links by default」）。このリポジトリは Windows でも動かす（[OS をまたいで動かす標準](../standards/cross-os.md)）。CI の Windows の checkout でも同じで、試験が import で落ちる。また、手元のフォルダから足した marketplace は、プラグインの外を指す symlink を飛ばす（同じ文書「preserves only symlinks that resolve within the plugin's own directory and skips all others」）ので、入れた物と手元で試す物の振る舞いが分かれる。
- **plugin.json の `dependencies`**: ほかのプラグインが入っていることを求めるだけで、import の道は無い（[Plugin dependencies](https://code.claude.com/docs/en/plugins/dependencies)「A plugin dependency is another plugin that your plugin relies on, such as one whose MCP server or skill it calls.」）。コマンドとして呼ぶだけなら使えるが、whose-turn は前の設計で替えないと決めた（[部品の整理の設計](2026-12-06-parts-and-boundaries-design.md)の「共通化の形」）。
- **pradyunsg/vendoring（pip が使う写しのツール）**: PyPI の包みを `pip install` で取って写し、import を書き換える。README に「This tool has no stability promises -- it has only one intended user: pip.」とあり（https://github.com/pradyunsg/vendoring ）、写しが同じかを見る検査も持たない。このリポジトリの部品は PyPI に無く、相対の import なので書き換えも要らない。採らないが、決まり（写しを直さない・写した元を記録する。[pip の vendoring の決まり](https://github.com/pypa/pip/blob/main/src/pip/_vendor/README.rst)「Vendored libraries MUST not be modified except as required to successfully vendor them.」）は標準の決まり 6 に取り込んだ。
- **git subtree・git submodule**: どちらもほかのリポジトリを取り込む道（[git-subtree](https://git-scm.com/docs/git-subtree)・[git-submodule](https://git-scm.com/docs/git-submodule)）。正本も写しも同じリポジトリに在る今の形には、部品ごとに別のリポジトリを作る分だけ重い。
- **copier・cruft（雛形から写して後で追うツール）**: 雛形の版を記録するが、写しが同じかを見る検査を持たない。
- **Tach の公開の口の検査（interfaces）**: 公開の名前を `tach.toml` に書き、それ以外の import を赤にする（[Tach の interfaces](https://docs.gauge.sh/usage/interfaces)）。import の文だけを見るので、モジュールを import して属性で読む使う側（多数）を見ない。標準の決まり 4 は `__all__` で書き、機械では見ない。

決め: 配るのは今の `scripts/shared-copies.py`（印で組を作り、バイトで揃いを見て、`--sync` で配る）を続け、置き場と欠けを見る項目を足す（既存の検査に項目を足すだけなので、新しいツールは作らない）。依存の向きは今の Tach に置き場を書いて守る。

## 決めたこと

### 正本を `libs/` に集める

正本が使う側の 1 つ（attention・works-dispatch）の中や、受け持ちの無いルートの `scripts/` に在ると、ほかの使う側がそのプラグインの中身に頼る向きになり、誰が直すかも決まらない。`libs/<名前>/` に、import か source する物・英語の README・試験を置き、仕組みが預かる（仕組みは今も multi-account〔複数アカウントの選び方と認証の部品〕を預かる）。multi-account は `libs/multi-account/` へ移す（中の `multi_account.py` のコマンドの引数と出力は変えない。このリポジトリの外に、このパスを読む物は無い。持ち主の clone の my_notes・dotfiles・arsenal を grep して確かめた）。

### 写しを `vendor/` に揃える

works-dispatch が既に `dispatch/vendor/` に claude_auth と multi_account_lib を置き、5 つのモジュールが `from vendor ...` の形で読んでいるので、その形に揃える。置き場は各プラグインの `tach.toml` の `source_roots` の下で、gates は `hooks/vendor/`、attention は `scripts/lib/vendor/`（attention の入口は `scripts/lib/` を `sys.path` に足し、Tach のルートも `scripts/lib`）、convergence-loops は `scripts/vendor/`（シェルの部品だけ）、tiers は `lib/vendor/`、rent-or-buy はプラグインのフォルダの直下の `vendor/`。whose-turn は works-dispatch の `dispatch/vendor/whose-turn/` に、正本の並び（`whose-turn.py` と `lib/`）のまま写す。

### 版の揃え方

版の番号を持たず、同じ commit で正本と写しがバイトで同じことを揃いとする（標準の決まり 6）。公開の口を変えるときは、正本と全部の使う側を同じ commit で直す。外への公開はしない（持ち主に問う物。今の使う側はこのリポジトリの中だけなので、出す訳が無い）。

## 移す順

見込みは部署のタスクの数。どれも振る舞いを変えない（置き場と import の行と印の行だけを替える）。filex を使う側に入れる段は、各自の実装を filex の同じ意味の関数に替えるので、替える前と後で意味が同じか（一時ファイルの名前・権限の引き継ぎ・待つか待たないか）を各担当が確かめ、違う所は filex に引数を足すか、その所だけ残す。タスク番号は[標準の台帳](../standards/README.md)の 11 回目に在る。

1. **仕組み: 正本を `libs/` に集め、works-dispatch を新しい形にする**（見込み 2 本。正本を移す物と works-dispatch の中を移す物。2〜5 の前）。
   - `.claude/company.toml` の仕組みの `paths` に `libs/` を足す（`libs/` を作る直しと引き合うので、同じタスクで通しで直す）。
   - `scripts/claude_auth.py` → `libs/claude-auth/claude_auth.py`、`multi-account/` → `libs/multi-account/`、`works-dispatch/hooks/pick-python.sh` → `libs/pick-python/pick-python.sh`、`works-dispatch/dispatch/filex.py` の読み書きの部分 → `libs/filex/filex.py`。各々に英語の README と `__all__` を置き、ルートの `tests/` と CI の回す行を新しいパスに替える。
   - 全部の写しの印の行を新しい正本の path に替える（印も本文なので、正本と写しを同じ commit で揃える）。
   - works-dispatch の中: `dispatch/vendor/__init__.py` を置き、`dispatch/vendor/whose-turn.py` と `dispatch/vendor/lib/` を `dispatch/vendor/whose-turn/` へ移し、`nodes/prs.py` の起動のパスを替える。`tach.toml` に置き場を書く。
   - pick-python: `hooks/pick-python.sh` を `hooks/vendor/pick-python.sh` へ移し、`hooks/run-python.sh` の source の行を替える。herdr のタブバーへ入口を写す `dispatch/limits_tabbar.py` の `ENTRY_PARTS` と `dispatch/limits_entry.py`、その試験、gates の `hooks/run-python.sh`、pick-python を名指す文書とコメント（gates の `docs/hooks-layout.md` と `README.md`、works-dispatch の `docs/structure.md`、`pick-python.sh` の頭の `--sync` のパス）の指す先も同じ commit で替える。`ENTRY_PARTS` の写す先は `vendor/pick-python.sh` の並びにし、平らな名前で比べる試験（`dispatch/tests/test_limits.py` の `entry_drift`）も替える（片方だけだと run-python.sh が source する先が無くなる）。
   - filex: 約 30 のモジュールが `import filex` で `warn`・`inside` まで読むので、`dispatch/filex.py` は残し、ライブラリに入れた名前を `dispatch/vendor/filex.py` から読み直して出す薄いモジュールにする（`import filex` の行は替えない）。`tach.toml` の `filex` の `depends_on` に `vendor.filex` を足す。
2. **見渡し: attention を新しい形にする**（見込み 1 本。1 の後）。claude_auth の写しを `scripts/lib/vendor/` へ、`scripts/run-python.sh` の選び方を pick-python の写し（`scripts/vendor/pick-python.sh`）へ、`atomic.py` などを filex の写しへ替える。`tach.toml` に置き場を書く。
3. **点検: gates を新しい形にする**（見込み 1 本。1 の後）。claude_auth の写しを `hooks/vendor/` へ（pick-python の写しは run-python.sh と引き合うので 1 で移す）、`_locked`・`_replace_text` を filex へ替える。`tach.toml` に置き場を書く。
4. **見直し: convergence-loops の `run-python.sh` を pick-python の写しに替える**（見込み 1 本。1 の後）。
5. **仕組み: tiers と rent-or-buy の原子的な書き込みを filex の写しに替える**（見込み 1 本。1 の後）。
6. **作業: `scripts/shared-copies.py` に項目を足す**（見込み 1 本。1〜5 と順を問わない）。写しが `vendor/` の下に在ること（今そうでない写しは基準の一覧に載せ、移したら一覧から消す。消し忘れも赤）と、パッケージの正本のフォルダの写しに欠けたファイルが無いこと（今は、ある使う側に正本のフォルダの一部だけが写っていても、ほかの使う側に写しが在れば組が 2 つ以上になって通る）。

## 使う側で直す所

入口のファイル（フック・スキル・my_notes が打つコマンド）のパスは変えない。`libs/multi-account/multi_account.py` のパスだけが替わるが、このリポジトリの外に読む物は無い。my_notes で直す所は無い。
