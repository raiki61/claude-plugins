# プラグインをまたぐ部品をライブラリとして設計し直す（2026-12-08）

持ち主の言葉（2026-12-08）「大リファクタした結果。ライブラリ化できるものはそろってきてますか」「ライブラリを意識したかっこいい作りにしていきますか」を受けたタスク 5fae84 の設計。
全部のプラグイン（works を除く）を棚卸しし、ライブラリにする物とプラグインに留める物を分け、配り方を既製品と比べて決めた。続けて守る決まりは[プラグインをまたぐライブラリの標準](../standards/shared-libraries.md)に置いた。

読み手と求めること: 下の「移す順」の各段は、標準の台帳の 11 回目のタスクとして、名の付いた担当へ頼んだ。持ち主に選んでもらう物は無い（外への公開はしないと決めたので、問う物が出なかった）。

この文書で使う語は標準と同じ（ライブラリ・写して配るツール・正本・写し・印・ソースのルート）。担当の名前と受け持ちは `.claude/company.toml` と[標準の一覧](../standards/README.md)に在る。

## 結論

1. ライブラリは今 2 か所以上で使っている 3 つ（claude_auth・multi_account_lib・pick-python）だけ（後の 2 回目の棚卸しで login_shell を足した。下の「2 回目の棚卸し」）。ファイルの読み書きの部品（works-dispatch の `dispatch/filex.py`）は、使うのが works-dispatch だけなので、共通の置き場の `libs/filex/` は作らない（`filex.py` は works-dispatch の中に在るまま）（持ち主の線「小さな関数で書き、2 つ目の使う側が現れた時に切り出す」。標準の決まり 1）。attention の whose-turn と、それが読む 11 本の部品は、ライブラリでなく「写して配るツール」として扱う。
2. 正本はリポジトリ直下の `libs/<名前>/` に集め、仕組みが預かる。使うプラグインは、ソースのルートの下の `vendor/` に写し、`from vendor import <名前>` で読む。
3. 配り方は今の「写して印で揃える」を続ける。公式の symlink の道は Windows で壊れるので採らない。外への公開（PyPI・別のリポジトリ）はしない。

## 棚卸し（2026-12-08、main 89cd4fa1）

読み取り専用のサブエージェントが、attention・convergence-loops・gates・tiers・works-dispatch・rent-or-buy・multi-account とルートの `scripts/` の Python とシェルを、役目ごとに集めた。2 つ以上のプラグインが同じ役目を持つかと、中身が慣用句を超えるかで分けた（標準の決まり 1）。

### ライブラリにする物

- **claude_auth**（今の正本はルートの `scripts/claude_auth.py`。使う側は attention・gates・works-dispatch。works は commit を固めた写しを持つ）。Claude Code の設定のフォルダと、子の claude に足す認証（macOS の Keychain を含む）。使う側が読む名前は `config_dir`・`auth_env`・`auth_failed`・`account_token`・`expiry_note`・`keychain_service`・`added` と定数 3 つ。どの担当の受け持ちにも入っていなかった。
- **multi_account_lib**（今の正本はルートの `multi-account/`。使う側は works-dispatch）。アカウントの一覧の読み方・選び方・gh の鍵の環境。既にパッケージで、中は相対の import。設計は [multi-account の設計](../../libs/multi-account/docs/design.md)。
- **pick-python**（今の正本は works-dispatch の `hooks/pick-python.sh`。使う側は gates）。Python の選び方の本体で、各プラグインの `run-python.sh` が名前と既定の版を決めてから source する。attention の `scripts/run-python.sh` と convergence-loops の `scripts/run-python.sh` は、同じ選び方を自分の中に書いている（違うのは既定の版と、選べないときの終了の値だけ）ので、使う側に足す。
- **`libs/filex/` は作らない**（タスクの足し 20261208-113228-aec5a6 で持ち主の線が入り、見直した）。works-dispatch の `dispatch/filex.py`（原子的な書き込み・ファイルのロック・JSON Lines の足しと読み）を使うのは works-dispatch だけ。ほかのプラグインは似た役目を自前の別のコードで持つ（ロックは gates の `hooks/coldread_common.py` の `_locked`、原子的な書き込みは attention の `scripts/lib/atomic.py`、gates の `hooks/coldread_common.py` の `_replace_text`、tiers の `lib/tiers_statusline.py` の `write_file`、rent-or-buy の `prompt_cache/prices.py` の `_atomic_write`）が、重なりの照合（`scripts/code-dirt.sh`）は重なりを出していない。似た物を 1 つに書き換えると、一時ファイルの名前・権限の引き継ぎ・待つか待たないかの差で振る舞いが変わる。どれかのプラグインが `filex.py` と同じ関数を写して使う時に `libs/filex/` へ切り出す。

### 写して配るツール

- **whose-turn**（正本は attention の `scripts/whose-turn.py` と、それが読む `scripts/lib/` の 11 本: ghcli・ghpage・ghtext・outfile・people・turn・whose_turn_facts・whose_turn_posts・whose_turn_report・whose_turn_signals・whose_turn_tiers）。works-dispatch の `dispatch/nodes/prs.py` が、写しの `dispatch/vendor/whose-turn.py` をパスで起動して JSON を読むだけで、どの部品も import しない。だから公開の口はコマンドの引数と JSON の出力で、正本は attention に残す。GitHub を読む部品（ghcli・ghpage・ghtext）は、今は attention の中でしか import されないので、ライブラリにしない。

### プラグインに留める物と訳

- 外のコマンドを起動する関数（attention の `extcmd.run`、gates の `_git`、convergence-loops の `comment_ratio.git`、works-dispatch の `gitcore.run_git`、multi_account_lib の `gh._run`）: 失敗の扱いが違う（落とす・空を返す・例外・呼ぶ物を外から渡す）。1 つに寄せると、どれかの振る舞いが変わる。2 つ目の使う側が同じ扱いを要るときに見直す。
- JSON の状態の読み書き（works-dispatch の `limits_store`・`wakestate`、attention の `steps_io` など。`steps_io` は 2026-12-14 に /check-world ごと消した（タスク 90de0f。消す前の形は commit 04eb45e9））: 数行で、各自の原子的な書き込みの上に書けば足りる。
- フックの入力の読みと出力の形（gates の `gate_shell.py`、works-dispatch の `claudex.py`）: 出す物が違う（gates は止める判断、works-dispatch は会話に足す文）。
- 会話の記録（transcript の `.jsonl`）の読み: 使う側ごとに読む項目が違う（attention は時刻、rent-or-buy は使用量、works-dispatch は待ちの数、tiers はサブエージェント）。
- 標準出力を UTF-8 に替える 3 行: 慣用句（35 か所以上）。写すより書く方が安く、`scripts/sub-encoding.py` が形を見る。
- `CLAUDE_CONFIG_DIR` の既定の 1 行（tiers・works-dispatch の一部）: claude_auth の `config_dir` と同じ意味だが、300 行のライブラリを写して 1 行を替える得が無い。
- frontmatter と TOML の読み: 形が違う（TOML・YAML に近い `---`）うえ、attention は 3.9 のために TOML を自分で読む。
- herdr の呼び出し（works-dispatch）・語の検査の辞書（works-dispatch の `terms.py`。ルートの `scripts/terms.py` は importlib で正本を読み、写さない）・時刻の読み: 使う側が 1 つか、標準ライブラリで足りる。
- attention の `steps/world/copied/`: ほかのリポジトリ（works-factory）の commit を固めた写しで、台帳 `COPIED_FROM` が sha256 で見る。このリポジトリの中の写しとは別の決まり（標準の決まり 6 の「このリポジトリの外」）。2026-12-14 に /check-world ごと消した（タスク 90de0f。消す前の形は commit 04eb45e9）。

### 2 回目の棚卸し（2026-12-08、main 729dbacc、タスク c4863e）

重なりの照合は字面の重なりを 0 組と言うので、字面が違っても同じ役目の小さな関数が 2 つ以上のプラグインに在るかを、役目ごと（gh の呼び出し・外のコマンドの起動・コマンドと Python の探し方・時刻・ファイルへの書き出し・設定の読み）に読み取り専用のサブエージェントで集めた。決め方は「目的を満たし、全体がより簡潔か」と標準の決まり 1。

- **login_shell を足した**（正本 `libs/login-shell/login_shell.py`。使う側は works-dispatch と tiers）。アカウントの起動コマンドが利用者のシェルで見つかるかを、works-dispatch の `wiring.py`（始める前の確かめ）と tiers の `tiers_probe.py`（段 2 の点検）が別々に書いていた。Windows で割れていた: tiers は PATH の次に PowerShell の関数を探すが、works-dispatch は PATH しか見ず、`$PROFILE` に書いた起動コマンドを、tiers は在ると言い works-dispatch は無いと言う（コードを読んで確かめた。Windows で走らせてはいない）。OS の違いで割れやすい物なので、tiers の振る舞いを正本にして切り出した。標準ライブラリの `shutil.which` はシェルの関数を見ないので、置き換えにならない。
- gates の初見読みの読み手がアカウントを選ぶ `coldread_reader.py` の `direct_accounts` は、multi_account_lib（既に在るライブラリ）と同じ役目を自前で持つ。gates の受け持ちなので、写しに替えるかを点検に頼んだ（タスク 20261208-124255-072d8b）。
- 留めた物と訳:
  - gh の呼び出し（attention の `ghcli.gh`・`gh_try`・`gh_json`、gates の `Screen.gh`、works-dispatch の `ghx`）と、外のコマンドの起動（attention の `extcmd.run`、works-dispatch の `cmdrun.run`、tiers の `_run_apart` など）: 1 回目と同じで、失敗の扱い（止める・空・None・例外）と待つ時間が呼ぶ側ごとに違う。
  - attention の `reflect_github.gh_env`: multi_account_lib の `gh.gh_env` と同じ役目だが、鍵が取れないときは止めずに今のアカウントのまま進む（ライブラリは例外）。2 行のために 5 本のパッケージを写すと、全体が大きくなる。2026-12-22 に /reflect ごと消した（タスク 8fecf7。消す前の形は commit 1cea2b3f）。
  - 時刻の読み（ISO 8601 の字を時刻にする関数が works-dispatch・attention・rent-or-buy に 9 つ）: どれも標準ライブラリの `datetime.fromisoformat` の上の 1〜2 行で、返す形（Unix 時刻・その地の時刻・UTC）が呼ぶ側ごとに違う。末尾の `Z` を書き換える行は、3.9 で動く attention にだけ要る。
  - 期間の表示（works-dispatch の `limits._left`・`todoview.age`、multi_account_lib の `ranking.left`）: 言い方が違う（英字の短い形・日本語の 1 単位・時間と分）。
  - 原子的な書き込みとファイルのロック: 1 回目のとおり（`libs/filex/` を作らない）。ほかのプラグインが works-dispatch の `dispatch/filex.py` の関数を写していない。
  - `CLAUDE_CONFIG_DIR` の既定・XDG のフォルダ・tomllib の読めない版への備え・使用率の控えのフォルダの名前: 1〜2 行の慣用句。
  - frontmatter の読み: 1 回目のとおり形が違う（TOML の `+++` と YAML に近い `---`）。
  - works-dispatch の中で同じ役目の物（tiers と rent-or-buy の入口を探す `tierx.locate`・`rentx.locate`、JSON の状態を読む `limits_store.read_json`・`wakestate.read_json`）: 使う側が 1 つのプラグインなので、ライブラリの話ではない。後に works-dispatch の中で 1 つずつに寄せた（タスク 8a91a7）。入口の探し方のうち共通の所（リポジトリの checkout の隣と、Claude Code の入れた物の控え `installed_plugins.json` が指すフォルダを見る）は `installed.plugin_bin`、JSON の状態の読みは works-dispatch の `dispatch/filex.py` の `read_dict` にした。tiers の入口だけは、その前に PATH も探し、控えで決まらなければ入れた版のフォルダのうち更新日時のいちばん新しい物を使う。tiers は依存で、見つからないと `--check` が止まるため。rent-or-buy は無くても決まった数で動くので、控えに無いフォルダ（外した後の残り）は使わない。
  - gates の中で同じ役目の物も、同じ目で gates の中の 1 つずつに寄せた（タスク 19c87d）。JSON の控えの読みは `coldread_common._read_dict`、git の起動は `coldread_common._git`、一時のファイルを経た書き出しは `coldread_common._replace_text`。寄せた所と寄せなかった訳は gates の `docs/hooks-layout.md` の「重なりを寄せた所と、寄せなかった所」。
  - attention の中で同じ役目の物（VS Code の server のフォルダの場所・標準出力だけを取るコマンドの起動・/check-world と /my-turn の git の呼び口〔/check-world の側は 2026-12-14 に /check-world ごと消した（タスク 90de0f。消す前の形は commit 04eb45e9）〕・会話の記録の行の字の読み・GitHub の検索のページ送り〔2026-12-22 に /reflect・/milestone-map と一緒に消した（タスク 8fecf7。消す前の形は commit 1cea2b3f）〕など）: これも使う側が 1 つのプラグインなので、attention の中で 1 つずつに寄せた（タスク ded914）。寄せた物と、呼ぶ側ごとに振る舞いが違うので寄せなかった物の訳は、attention の `docs/code-layout.md` の「同じ役目の小さな関数」。

### 3 回目の棚卸し（2026-12-27、main c2ce3aad、タスク 24c666）

works-dispatch の `dispatch/kit/`（タスク 24c666）・attention の `scripts/lib/kit/`（タスク bf30b1）・gates の `hooks/coldread_lib.py`（タスク 0c02ba）に、各々の使い回せる部品を集めた後に、役目の重なる物を読み比べた。`libs/` へ切り出した物は無い。どれも、ほかのプラグインの関数を写そうとした物でも、重なりの照合（`scripts/code-dirt.sh`）が重なりを出した物でもない（標準の決まり 1 の、切り出す時に当たらない）。物ごとの違いは次のとおり。

- 原子的な書き込み（works-dispatch の `filex.replace`・attention の `atomic.write_text`・gates の `coldread_lib.replace_text`）: 1 回目と 2 回目のとおり留める。リンクのファイルに書くと、`write_text` だけがリンクの指す先に書き、ほかの 2 つはリンクを普通のファイルに替える。書き替えた後の権限は、`filex.replace` と `write_text` が前のファイルの物を引き継ぎ、`replace_text` は umask に従う。新しく作るときは `write_text` だけが 0600。1 つに寄せると、どれかの振る舞いが変わる。
- ファイルのロック（`filex.lock` と `coldread_lib.locked`）: 同じく留める。前者は待つか待たないかを呼ぶ側が選び、ロックの誤りは投げて止める。後者は必ず待ち、ロックを取れなければ知らせてロック無しで続ける（フックなので会話を止めない）。ロックのファイルの名前を付ける側も違う。attention はロックを使わない。
- 外のコマンドの起動（`cmdrun.run` と `extcmd.run`）: 前者は `subprocess.CompletedProcess` を返し、起動できなければ例外で、時間の上限が無い。後者は起動できない・時間切れを値で返し、標準入力を閉じる。どちらも `subprocess.run` に渡す値を決めるだけの薄い口で、違うのはその約束。
- git の呼び出し（`gitcore`・`localgit`・`coldread_lib.git_text` と `git_bytes`）: `gitcore` は起動の口を引数で受け、書く操作の失敗を `GitError` で投げる。`localgit` は失敗を None で返し、diff の形を変える利用者の設定と言語を固定する。gates の 2 つも None で返すが、フックの上限に収まる 5 秒で切り、index のロックを取らない。
- origin の URL から owner/name を読む所（`gitx.origin_repo` と `gitremote.repo_of`）: 正規表現は同じ物を受け、Windows の `\` の区切りも両方が読む。正規表現 1 本とそれを引く 2 行で、どちらかが写そうとした物でもないので、各自で持つ。
- `gitdiff`・`jsonc`・`eawidth`（attention）と、処理の生死・時刻の字（works-dispatch の `procx`・`timex`）: ほかのプラグインに、この関数を要る所が無い。時刻の読みは 2 回目のとおり。
- 行の読みと控えの読み（`filex.read_jsonl`・`read_dict`・`rotate`・`tail` と、gates の `read_dict`・`rotate`・`tail_lines`）: 数行か、読めないときの知らせ方が違う（`read_jsonl` は読めない行の場所を返し、works-dispatch の `read_dict` は知らせずに None を返し、gates は渡された `warn` で知らせる）。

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

見込みは部署のタスクの数。どれも振る舞いを変えない（置き場と import の行と印の行だけを替える）。pick-python を attention と convergence-loops に入れる段は、各自の選び方を写しに替えるので、既定の版と選べないときの終了の値が変わらないかを各担当が確かめる。タスク番号は[標準の台帳](../standards/README.md)の 11 回目に在る。

1. **仕組み: 正本を `libs/` に集め、works-dispatch を新しい形にする**（見込み 2 本。正本を移す物と works-dispatch の中を移す物。2〜4 の前）。
   - `.claude/company.toml` の仕組みの `paths` に `libs/` を足す（`libs/` を作る直しと引き合うので、同じタスクで通しで直す）。
   - `scripts/claude_auth.py` → `libs/claude-auth/claude_auth.py`、`multi-account/` → `libs/multi-account/`、`works-dispatch/hooks/pick-python.sh` → `libs/pick-python/pick-python.sh`。各々に英語の README と `__all__` を置き、ルートの `tests/` と CI の回す行を新しいパスに替える。
   - 全部の写しの印の行を新しい正本の path に替える（印も本文なので、正本と写しを同じ commit で揃える）。
   - works-dispatch の中: `dispatch/vendor/__init__.py` を置き、`dispatch/vendor/whose-turn.py` と `dispatch/vendor/lib/` を `dispatch/vendor/whose-turn/` へ移し、`nodes/prs.py` の起動のパスを替える。`tach.toml` に置き場を書く。
   - pick-python: `hooks/pick-python.sh` を `hooks/vendor/pick-python.sh` へ移し、`hooks/run-python.sh` の source の行を替える。herdr のタブバーへ入口を写す `dispatch/limits_tabbar.py` の `ENTRY_PARTS` と `dispatch/limits_entry.py`、その試験、gates の `hooks/run-python.sh`、pick-python を名指す文書とコメント（gates の `docs/hooks-layout.md` と `README.md`、works-dispatch の `docs/structure.md`、`pick-python.sh` の頭の `--sync` のパス）の指す先も同じ commit で替える。`ENTRY_PARTS` の写す先は `vendor/pick-python.sh` の並びにし、平らな名前で比べる試験（`dispatch/tests/test_limits.py` の `entry_drift`）も替える（片方だけだと run-python.sh が source する先が無くなる）。
2. **見渡し: attention を新しい形にする**（見込み 1 本。1 の後）。claude_auth の写しを `scripts/lib/vendor/` へ、`scripts/run-python.sh` の選び方を pick-python の写し（`scripts/vendor/pick-python.sh`）へ。`tach.toml` に置き場を書く。
3. **点検: gates を新しい形にする**（見込み 1 本。1 の後）。claude_auth の写しを `hooks/vendor/` へ（pick-python の写しは run-python.sh と引き合うので 1 で移す）。`tach.toml` に置き場を書く。
4. **見直し: convergence-loops の `run-python.sh` を pick-python の写しに替える**（見込み 1 本。1 の後）。
5. （取り消した）tiers と rent-or-buy の原子的な書き込みを works-dispatch の `filex.py` の写しに替える段は、`libs/filex/` を作らないので取り消した。
6. **作業: `scripts/shared-copies.py` に項目を足す**（見込み 1 本。1〜4 と順を問わない。56e1e238 で入った）。写しが `vendor/` の下に在ること（今そうでない写しは基準の一覧に載せ、移したら一覧から消す。消し忘れも赤）と、パッケージの正本のフォルダの写しに欠けたファイルが無いこと（今は、ある使う側に正本のフォルダの一部だけが写っていても、ほかの使う側に写しが在れば組が 2 つ以上になって通る）。後で外した（タスク f93062。置き場は汚れの照合の jscpd が止め、パッケージの欠けは写し先の無い組の検査と CI の試験に任せる。[標準の台帳](../standards/README.md)の 11-6）。

## 使う側で直す所

入口のファイル（フック・スキル・my_notes が打つコマンド）のパスは変えない。`libs/multi-account/multi_account.py` のパスだけが替わるが、このリポジトリの外に読む物は無い。my_notes で直す所は無い。

### winproc を足した（2027-01-01、タスク 73d442）

- **winproc を足した**（正本 `libs/winproc/winproc.py`。使う側は works-dispatch と tiers）。works-dispatch の `kit/winproc.py`（Windows の処理の一覧・親・起きた時刻・居るか）を、tiers の表示行が Windows で裏の作業を数えるのに要るので切り出し、コマンド行（`command`）を足した。会話の Claude Code の処理を親からたどる所（`claude_chain`。works-dispatch の `claudex_proc.py` に在った）も、両方が使うので一緒に移した。
- 比べた既製品: psutil（https://github.com/giampaolo/psutil ）は同じことを読めるが、C の拡張で、プラグインは標準ライブラリだけで動く（標準の決まり 3）ので入れられない。コマンド行の読み方（`NtQueryInformationProcess` の `ProcessCommandLineInformation`）は psutil に合わせた。PowerShell の `Get-CimInstance Win32_Process` は、起動のたびに PowerShell が要り、30 秒ごとと応答のたびに走る表示行には遅い。
