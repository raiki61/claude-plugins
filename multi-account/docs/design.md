# 複数アカウントの部品（multi-account）の設計（2026-12-06）

1 台の機械で、Claude Code のアカウントと GitHub のアカウントを複数使い分ける所を、使うツール（works-dispatch・arsenal など）から切り出した部品の設計。
持ち主の言葉（2026-12-06）「あとはarsenalでどうせ使うと思うので、この複数アカウントのときの認証入れる部分を綺麗に切り出して再利用可能なようにしたい」を受けたタスク 20261206-075909-b03c1d で書いた。

この文書で使う語:

- **部品**: このフォルダの `multi_account.py` 1 本。ライブラリとしても、コマンドとしても使う。
- **使う側**: 部品を写して使うプログラム。works-dispatch（このリポジトリのプラグイン。もう使っている）と arsenal（Archon のワークフローを置く、持ち主の公開の別のリポジトリ。これから写して使う）の 2 つ。
- **部署・会社の形**: このリポジトリで仕事ごとに立てる、役を持った AI の会話と作業場が部署。その役と受け持ちの決めが会社の形。arsenal にも別の会社（arsenal を直す AI の会話の一式）が在る。
- **控え**: アカウントごとの使用率を書いた JSON（`<limits_dir>/<名前>.json`）。部品は読むだけで、書くのは使う側。
- **1 段目・2 段目**: 1 段目は、この文書と同じ commit（タスク b03c1d）で部品に移した範囲（2）。2 段目は、まだ移していない使用率の取り直しとフォルダの信頼の継ぎ（2・6）。
- **写し**: 正本と中身がバイトで同じファイル。このリポジトリでは `scripts/shared-copies.py` が、印の行 `shared-copy: <正本の path>` を持つファイルを、名指す正本ごとに組にして揃いを見る（[部品の共有とモジュールの境界の標準](../../docs/standards/module-boundaries.md)の決まり 1）。

## 1. 結論

1. 置き場はこのリポジトリの直下の `multi-account/`（プラグインでない部品のフォルダ）。新しい公開のリポジトリは作らない。
2. 使う側は、正本の 1 ファイルを写して使う。このリポジトリの中の写しは shared-copies が揃いを見て、ほかのリポジトリは正本の commit の SHA を決めて写し、その SHA を写しの隣に書いて版を固定する（4）。
3. 部品に入れるのは、アカウントの一覧の読み方・選び方・起動の環境（CLAUDE_CONFIG_DIR）・gh の鍵の環境（GH_TOKEN）まで。使用率の取り直し（API への問い合わせ）と、使う側の言葉の付いた判断は入れない（2）。

## 2. 何を入れるか

入れる物（1 段目。この文書と同じ commit で入れた）:

- 設定: `Account`・`Hours`・`parse_hours`・`zone_of`・`parse_accounts`・`parse_settings`。TOML を読んだ表から、アカウントの並びと選び方の値を作る。読むのは、選び方とコマンドが使う鍵（アカウントの表では name・command・config_dir・limits・hours・named_only）だけで、ほかの鍵は見ないので、使う側の設定のファイル（works-dispatch の dispatch.toml など）をそのまま渡せる。
- 控えの読み方: `read_usage`・`stale`（`TRUST_HOURS` より古い控えを当てにしない）。
- 選び方: `rank`（使用率が上限に達したアカウント・今の時間帯に使えないアカウント・名指しのときだけ使うアカウント（名指しが無いとき）を外し、週の枠の切り替わりの早い順に並べる）・`named`・`why`。
- 起動の環境: `config_env`（子の環境に CLAUDE_CONFIG_DIR を入れる）。Claude Code はログインの記録を設定のフォルダごとに持つので、フォルダを替えればアカウントが替わる（https://code.claude.com/docs/en/env-vars 、https://code.claude.com/docs/en/authentication ）。
- gh の鍵: `gh_env`（`gh auth token --user` で取り出した鍵を、子の環境の GH_TOKEN にだけ入れる）・`owner_of`・`read_owners`・`user_for`。gh にはフォルダごとにアカウントを替える仕組みが無く、GH_TOKEN が保存したログインより優先される（https://cli.github.com/manual/gh_help_environment 、https://cli.github.com/manual/gh_auth_token ）。マシン全体の有効なアカウントを替える `gh auth switch` は、並行するほかの作業まで巻き込むので使わない。
- コマンド: `rank`・`pick`・`exec`・`gh-exec`。Python で書いていない使う側（arsenal の Archon は TypeScript と Bun）が、ファイルを写してコマンドとして呼べるようにする。

入れない物と、その訳:

- 使用率の取り直し（works-dispatch の `limits.py` の probe。API に出力 0 トークンの要求を投げて応答ヘッダを読む）と statusline（Claude Code が下端に出す状態表示。そこから使用率を取り込める）の取り込み。Anthropic の API のヘッダの形に縛られ、変わる理由が選び方と違う。使う側が 2 つになり、同じ取り直しを両方が要ると分かった時に 2 段目として移す。
- 作業場のフォルダの信頼（`.claude.json` の hasTrustDialogAccepted を新しいアカウントへ継ぐ）。Claude Code の手元のファイルの形に縛られ、使う側がまだ 1 つ。
- works-dispatch だけが読む口（2026-12-08、タスク a88539 で works-dispatch へ移した）: アカウントの表の `keychain_service`・`plan`・`max_open`・`token_file`（取り直しの鍵の在りかと、名指しで開いてよい会話の数。works-dispatch の `config.Account` と `config.EXTRA_KEYS` が読む）と、選べるアカウントを待つときに次に見直す時刻 `next_look`（`--move` の待ち。works-dispatch の `nodes/accounts.py`）。どのコマンドも使わない。
- works-dispatch の言葉の付いた判断（区切りで移す `early`・会社の形の名指し `prefer`・起動できなかったアカウントの覚え `kept`・動いている会話の数え方 `is_running`）。部署・会社の形の言葉を部品に持ち込まないため、works-dispatch に残す。`rank` は動いている会話の数を引数（running）で受け取るだけにした。
- macOS の Keychain から Claude Code の鍵を読む所。リポジトリ直下の `scripts/claude_auth.py` が正本で、このリポジトリの works/ にも写しが在り（works のコードと試験は、どの部署も触らない決まり）、移すと works の写しが割れる。部品は CLAUDE_CONFIG_DIR を替えるだけで、鍵は Claude Code 自身がそのフォルダの分を読む。
- gh の呼び出しのたびに鍵を差し替える gh のラッパ。gh を呼ぶたびに Python を起動すると遅いので、ラッパはシェルのままにし、OWNER → アカウントの対応表の形（1 行に「OWNER アカウント」、`#` から注記、OWNER は大文字と小文字を区別しない）を部品と共通の約束にした。部品の `read_owners` は同じ表を読む。

## 3. 境目

部品は次を守る。`tests/test_multi_account.py` の `Boundary`（1〜3）と `Gh`（4）の試験が機械で見る。

1. 標準ライブラリだけで書き、1 ファイルで写せる。このため、リポジトリの長さの目安（本体の 1 ファイル 500 行以下。`works-dispatch/docs/structure.md` の「長さの目安と例外」）の例外にし、500 行を超えても分けない（1 関数 50 行以下の目安は守る）。汚れの照合（`scripts/code-dirt.py`）の基準に残る長いファイルは、この正本の 1 件だけ（写しの `works-dispatch/dispatch/vendor/multi_account.py` は正本で 1 回だけ数える）。ほかの手を採らなかった訳（2026-12-08、タスク bf4423 で問い直した）:
   - モジュールに分ける（設定の読み方・選び方・gh の鍵・コマンドなど）: ほかのリポジトリは、正本の 1 つの URL を commit の SHA で決めて写す（4）。分けると、写す側が組のファイルを同じ SHA で揃えて写し、互いを import できる置き方にする手順が要る。このリポジトリの中の写しも、`from vendor import multi_account` で読むので、分けた先を import する道（相対の import と、直に起動したときの import の両方）を足すことになる。
   - コマンドの所（`rank`・`pick`・`exec`・`gh-exec`。約 130 行）だけを別のファイルに出す: Python で書いていない使う側（arsenal の Archon）は、写したファイルをコマンドとして呼ぶ（2）。部品とコマンドが別のファイルになると、その使う側は 2 本を揃えて写すことになり、上と同じ手間が残る。
   - パッケージ（PyPI）か別のリポジトリにする: 版の付け方と出荷の手順が 1 つ増え、外への公開なので作る前に持ち主に問う（4）。使う側が 3 つを超えるか、写しの手間が目立ってきたら問う。
   - 1 ファイルのまま 500 行以下に縮める（2026-12-08、タスク 363f82 で確かめた）: 重なった処理を畳んで 693 行から 575 行にした。設定の値の形の確かめを 1 つの関数 `_take` にまとめ、1 か所からしか呼ばない小さな関数（控えの読み・pick の出力・gh のアカウントの決め方など）を呼ぶ側に入れ、`rank` の並べ替えの最後の鍵（設定の順）を消した（Python の並べ替えは安定なので、同じ順の物は設定の順に残る。https://docs.python.org/3/howto/sorting.html#sort-stability-and-complex-sorts ）。残りの行は、`rank` の行の鍵の意味と点数の決め方を書いた docstring（使う側への約束）と、関数の間の空行（PEP 8 の 2 行。https://peps.python.org/pep-0008/#blank-lines ）が多く、消すと読みやすさを下げて行数だけを合わせることになるので、消さない。
   - works-dispatch だけが読む口を works-dispatch へ移す（2026-12-08、タスク a88539）: 「1 ファイルで写せる」が守るのは、ほかのリポジトリが写して呼ぶ口（4 つのコマンドと、その出力）だけ。そこで、コマンドが使わず works-dispatch だけが読む口（2 の「入れない物」の最初の項）を works-dispatch へ移し、575 行から 552 行にした。コマンドの出力と選び方は変わらず、変わるのは、移した 4 つの鍵の値をコマンドが確かめなくなり、悪い値が書いてあっても止めずに読み飛ばすことだけ（README の「Other keys in the same file are ignored」と同じ扱い）。残りの口は、下の一覧のとおり全部をコマンドが使うので、500 行以下にするにはコマンドの振る舞い（`rank` の JSON の行の鍵と並び、`pick` の訳の文、`exec`・`gh-exec` の決まり）を変えることになる。ほかのリポジトリから見た振る舞いを変えないので、ここで止める。

   部品の口と、使う物の一覧（2026-12-08 の正本。行数はセクションの見出しから次の見出しの前まで。works-dispatch のフィールドは `vendor.multi_account` を読むモジュール）:

   | セクション | 行数 | コマンド | works-dispatch |
   | --- | --- | --- | --- |
   | 頭の docstring | 27 | `--help` | — |
   | import・定数・型 | 66 | 全部 | config・limits・nodes/accounts・ghx |
   | 設定 | 107 | 全部 | config |
   | 使用率の控え | 38 | 全部 | limits・limits_probe |
   | 選び方 | 154 | 全部 | nodes/accounts |
   | gh のアカウント | 43 | 全部 | ghx（`gh_env` だけ） |
   | コマンド | 112 | 全部 | — |
   | 起動の入口 | 5 | 全部 | — |

   - 「全部」は、そのセクションの関数と定数をどれもコマンドが使う（呼ぶ物から辿って使う物も入れる）という意味。コマンドだけが使う口は、`CONFIG_ENV`・`SETTINGS_ENV`・`OWNERS_ENV`・`DEFAULT_COMMAND`・`Account`・`Settings`・`parse_accounts`・`config_env`・`owner_of`・`read_owners`・`user_for`・`load_settings`・`main`。works-dispatch だけが読む口は無い。
   - 頭の docstring は、コマンドの `--help` に出る使い方の文を兼ねる。
   - 機械で確かめる手: 正本の関数と定数の名前ごとに、works-dispatch の `vendor/` の外で `multi_account.<名前>` を grep し、どれもコマンドの `main` から辿れるかを見る。口を足すときも同じ手で、works-dispatch だけが読む物なら works-dispatch の側に置く。
2. Python 3.9 で読める文法で書く。works-dispatch の `limits.py` は herdr（複数の AI の会話を並べて動かす端末のツール）のタブバーから macOS の 3.9 で起動されることがあり、部品を import する。TOML を読むコマンドだけは tomllib の在る 3.11 からで、関数の中で import する。
3. 使う側の言葉（部署・会社の形・works-dispatch・herdr）と、手元の値（パス・アカウントの名前・持ち主のほかのリポジトリの名前）を持たない。値は設定のファイルと引数から入る。arsenal も、このリポジトリも公開なので、写しに手元の値を残さない。
4. 鍵とトークンを、標準出力・標準エラー・ファイルに書かない。鍵は子のプロセスの環境にだけ入れる。

依存の向きは使う側から部品への 1 方向だけ。works-dispatch では `tach.toml`（Tach は、Python のどのモジュールがどれを import してよいかを検査するツールで、その設定）に置き場 `vendor.multi_account`（import してよい先の一覧 depends_on は空）を書き、config・limits・limits_probe・ghx・nodes.accounts だけが読む。

## 4. 配り方と版の固定

- このリポジトリの中: 正本は `multi-account/multi_account.py`。works-dispatch には `works-dispatch/dispatch/vendor/multi_account.py` に写す。直すのは正本だけで、`python3 scripts/shared-copies.py --sync multi-account/multi_account.py` で配る。写しが割れると shared-copies が赤にする。プラグインは入れた後の置き場に自分のフォルダしか無いので、実行の時に正本を読む道は無い（標準の決まり 1）。
- ほかのリポジトリ（arsenal など）: 正本の commit の SHA を決め、`https://raw.githubusercontent.com/raiki61/claude-plugins/<SHA>/multi-account/multi_account.py` を写し、写した元の SHA を写しの隣（例 `vendor/multi_account.SOURCE` か README）に書く。上げるときは、新しい SHA から写し直し、書いた SHA を替える。動くブランチ（main）から直に読まない。shared-copies はこのリポジトリの中の写しだけを見るので、ほかのリポジトリの写しが古くなっていないかは、その使う側の持ち主が版を上げる時に確かめる（arsenal は、arsenal の会社にタスクで頼む。6）。pip が依存を写して持つ時の決まり（写した元と版を記録し、直さずに写し直す。https://github.com/pypa/pip/blob/main/src/pip/_vendor/README.rst ）と同じ形にした。
- 公開の置き場を別に作らない訳: 使う側は 2 つ（works-dispatch と arsenal）で、どちらも 1 ファイルを写すだけで足りる。パッケージ（PyPI）や別のリポジトリにすると、版の付け方と出荷の手順が 1 つ増える。使う側が 3 つを超えるか、写しの手間が目立ってきたら、別のリポジトリへ出すかを持ち主に問う（外への公開なので、作る前に問う）。

## 5. works-dispatch の移し方

使う側の名前は変えない。部品へ移した関数と定数は、元のモジュール（`config`・`limits`・`ghx`・`nodes/accounts`）から同じ名前で読めるように、元のモジュールが部品の物を名前に結ぶ。呼ぶ側と試験は直さない（タスク管理の芯 taskcore を切り出した時と同じ形。works-dispatch/docs/specs/2026-12-06-task-core-design.md）。

- `config.load` は、知らない鍵の注記と既定のアカウント（`claude` 1 つ）と [[repos]] を受け持ち、アカウントと選び方の値は `parse_settings` で読む。部品の `Account` に works-dispatch だけが読む鍵（`keychain_service`・`plan`・`max_open`・`token_file`）を足した `config.Account` を、`parse_settings` の返すアカウント（表 1 つにつき 1 つ、並びの順）と同じ表から作る（2026-12-08、タスク a88539）。設定の誤りで出す警告・エラーの文は前と同じで、順は、部品が読む鍵の誤りを全部のアカウントの分だけ先に出し、works-dispatch だけが読む鍵の誤りをその後に出す。
- `ghx.env_for` は `gh_env` を呼び、部品の `TokenError` を works-dispatch の `GhError` に替える。

## 6. 次に要る物

- arsenal が部品を写して使う。arsenal のリポジトリにはこのリポジトリから直に書かない。arsenal を受け持つ側（arsenal の会社）に、タスクで頼む。
- 2 段目（使用率の取り直し・フォルダの信頼の継ぎ）は、arsenal が同じ物を要るときに移す。
