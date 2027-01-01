# 初めての設定と前提: `setup`・`--check`・`--init`

初めて dispatch（このプラグインの、AI を使わないスクリプト）を使う人と上から進める手順と、`--check` が確かめる前提の訳。持ち主は、このスキルを呼んだ会話の相手（dispatch を使う人）。`<…>` は自分の値に置き換える置き字。コマンドの `${CLAUDE_PLUGIN_ROOT}` は置き字ではなく、Claude Code がこのプラグインの入ったフォルダのパスを入れる変数で、置き換えずにそのまま打つ。このファイルは、dispatch のスキル（このスクリプトの打ち方を書いたスキル。`/works-dispatch:dispatch`）を動かす Claude Code の会話が読む。`/works-dispatch:dispatch setup` と呼ばれたら下の「初めて」のセクションの手順を持ち主と上から進め、`--check`（前提がそろっているかを確かめる引数）・`--init`（dispatch の設定ファイルの下書きを書く引数）を打つときや、前提が足りないと出たときは、当たるセクションだけを参照として読む。

言葉: 会社は、部署を置いて回す git のリポジトリ 1 つ。本社はその代表の clone。部署は、作業ごとの git worktree 1 つと、そこで働く Claude Code の裏の会話 1 つの組。役は部署の会話の決まりで、窓口（本社で持ち主と話し、部署にタスクを配る会話）・担当（受け持ち〔受ける仕事の範囲〕ごとに always で立つ部署）・作業（一度きりの部署）・相談（持ち主が直接話して考えを詰める always の部署。要る会社だけ足す）の 4 つ。部署の寿命（会社の形の `lifetime`）は 3 つで、always（タスクが無くても残り、次のタスクを同じ部署で受ける）・until-idle（受け持ちごとに 1 つ、頼まれたときに立て、手が空いたら畳む）・per-ask（タスクごとに部署を立て、完了したら畳む）。寿命が always の部署の会話は、タスクごとに `/clear` で空にする new（役の `context = "new"`）か、前のタスクの会話を残す carry（省けば）のどちらか。属性は、代表の clone や部署の worktree の git の設定に `git config --worktree` で書いた `company.*` の値。herdr は、端末を作業ごとの作業場とペインに分け、中の Claude Code の会話を外から操作できるツール。tiers は要るツールがそろっているかを点検するプラグイン、attention は `/catchup`（PR や issue で前回自分が触ってから何が起きたかを出すコマンド）と `/whose-turn` を持つプラグイン。

## 前提（`--check` が全部確かめる）

`--check` は最初に、要るツール（gh・herdr・アカウントの起動コマンド）を共通の点検の部品 tiers（依存として入るプラグイン）で確かめ、足りなければ入れ方と案内を出して止まる。入れ方は持ち主に見せ、自分では走らせない（詳しい案内は、持ち主が `/tiers:check` で、会話が Bash のツールの `tiers --tier 2` で見られる。`/tiers:check` は会話からは呼べない）。tiers は、Claude Code の会話の中では依存の `bin/` が PATH に入るので名前で探し、会話の外から打ったときは、プラグインの置き場の隣（`<マーケットプレイス>/tiers/<版>/bin/tiers` のいちばん新しい版）を探す。見つからなければ、段の点検を飛ばして「足りない物は無い」とは言わず、止まって入れ方を出す。Windows では、herdr の連携を入れるコマンドを PowerShell で打てる形（`$env:CLAUDE_CONFIG_DIR='…'; herdr integration install claude`）で出す。


- [herdr](https://herdr.dev)（端末を作業場ごとに分けて、中の AI の会話を外から操作できるツール）が動いている。
- Claude Code が、開いている会話を読む `claude agents --json` を持つ版である。
- 使う各アカウントの `settings.json` に `"feedbackDrafts": "off"` がある（Claude がフィードバックの下書きをためた会話は、`/exit` の前に送るか捨てるかの確認で止まり、dispatch が閉じられない）。tiers の段 2 の点検が見て、無ければ `--check` が止まる。書くのは tiers の `tiers-settings setup --config-dir <フォルダ>`。訳は docs/prerequisites.md の 12。
- 同じ `settings.json` の `permissions.deny` に `"AskUserQuestion"` がある（Claude が選択肢の画面で問うと、窓を開いてキーを押すまで会話が進まず、窓口の会話からは答えられない）。点検と書き方は上と同じ（`tiers-settings setup` が両方を書く）。dispatch は PR の会話を、同じ deny を書いたファイルを `--settings` で渡して起動するので、満たしていない環境でもその会話は止まらない。訳は docs/prerequisites.md の 13。
- 使う各アカウントに、attention プラグインがアカウント全体（user）に入っている。
- 部署の回は、herdr の設定（`~/.config/herdr/config.toml`。Windows は `%APPDATA%\herdr\config.toml`）の作業場の行（`[ui.sidebar.spaces]` の `rows`）のどこかに `{ token = "$kind" }` がある。部署の作業場の行に、always · new／always · carry／until-idle · new／until-idle · carry／per-ask の印を出すため（`$kind` は dispatch が部署の作業場に付ける herdr の印の名前）。無ければ `--check` が足す行を出し、部署を立てる回は止める（PR を開く回は注記だけ）。足したら `herdr server reload-config` を打つ。
- gh でそのリポジトリを読める（PR を開く回だけ。部署の回は GitHub を読まない）。普段の gh のアカウントで読めなければ、設定の `gh_user` に読めるアカウントを書く。
- リポジトリごとに代表の clone（ブランチごとの worktree を作る元にする、ふつうの clone。設定の `source` に書く）がある。どれか 1 つのアカウントで一度そこで Claude Code を起動し、フォルダを信頼しておく（dispatch がほかのアカウントにも信頼の印を広げる）。どのアカウントも信頼していないと、ブランチごとの作業場での起動が「Workspace not trusted」と断られる。画面で Claude Code を起動できない会話（人の居ない会話）からは、どれか 1 つのアカウントの `.claude.json`（`CLAUDE_CONFIG_DIR` を入れるアカウントは `<そのフォルダ>/.claude.json`）の `projects["<代表の clone の絶対パス>"].hasTrustDialogAccepted` を `true` にする（パスはシンボリックリンクを解いた形。macOS の `/tmp/…` なら `/private/tmp/…`。そのアカウントの会話が動いている間に書くと、その会話が古い中身で書き戻して消えることがあるので、消えたら書き直す。Claude Code の文書が手で信頼する形として書く物で、CLI に信頼を付ける口は無い。https://code.claude.com/docs/en/permissions#project-allow-rules-and-workspace-trust ）。信頼すると、その clone の `.claude` の設定とフックが確かめ無しに効くので、中身を信頼できる clone だけにする。代表の clone は既定のブランチ（main など）に置いておく。linked worktree（`git worktree add` で作った側）は代表の clone にできない（`--check` が止める）。代表の clone が開いているブランチの PR は、作業場を作れない（`branch_busy`）。

## 初めて: `/works-dispatch:dispatch setup`

`setup` はスクリプトの引数ではない。そう呼ばれたら、このセクションの手順を上から持ち主と進める。下書きを書く `--init`（dispatch の設定）と `--init-company`（会社の形）は、もうあれば上書きしない。

部署（作業ごとの git worktree と裏の Claude Code の会話の組。`--task` で立て、`--ask` で依頼し、`--land` でメインブランチに入れる。「部署を立てる」）だけを使うなら、ふつうは dispatch の設定のファイルは要らない（要るときは、手順 2 の終わりの `[[repos]]` の段）。部署を立てるリポジトリ（会社）は、`--repo` に渡した代表の clone のパスか、コマンドを打ったフォルダのリポジトリで決まる。

1. 会社の形（`.claude/company.toml`。会社の名前・役・メインブランチへの入れ方）の下書きを書き、名前・説明・役の本文を直す。下書きの役は、受け持ちごとに always の `担当`（`lifetime = "always"`。タスクごとに空の会話で受ける `context = "new"`）と、一度きりの `作業`（`--role` を省いたときの役。`default_role`）と、`窓口`（代表の clone で `--desk` を打った会話に、組織の決まりを役の本文として届ける）の 3 つ（4 つ目の役の `相談` は、下書きでは行の頭の # で外してあり、要る会社だけ # を外して足す）。担当と作業はコードの直しなので、結果報告の項目を `結論・差分・試験・未解決の質問・ブランチ` にする（既定の項目「決め手」〔結論の根拠にした原典の一句と URL〕を求めない）。担当の本文は、ブランチを切った後に触るファイルをメインブランチから読み直すこと（前のタスクで覚えた中身で書かない）を言う。受け持ちは受ける仕事（`[[skills]]`）の項目に名前（`name`）と説明（`description`）で書き、担当の部署の名前を受け持ちの `name` と同じにすると、その受け持ちの `description` が、担当の会話の始まりに役の本文と一緒に足される（足すのは SessionStart のフック。[roles.md](roles.md)）。組織の決まり（役は窓口・担当・作業・相談の 4 つ・名前は herdr で読んで分かる短い日本語で、作業は `<受け持ち>：<何をするか>`・会社の名前は herdr の親の作業場（代表の clone の作業場。部署の作業場はその下に子として並ぶ）にだけ出し部署の名前に付けない・ブランチの名前は英小文字とハイフン・担当へのタスクは部署の名前で宛てる・結果報告の後に判断が要れば、もう一度 `--deliver`〔部署が結果の要約を依頼元へ返す、結果報告のコマンド〕に `--again` を付けて依頼元へ返す）はコメントで書く。`<…>` の置き字（受け持ちの名前と中身）を直す。下書きの会社の名前は origin の `OWNER/NAME` の `NAME`（origin が無ければ代表の clone のフォルダの名前）、`gh_user` は、dispatch の設定の `[[repos]]` の `gh_user`、origin の持ち主のアカウント、`--init-company` を打った時の gh の今のアカウントの順に、`gh auth token --user` で鍵を取り出せる最初の物（どれも取り出せなければ書かない）。作業の本文は、結果報告し、ブランチがメインブランチに入ったら（commit の無いタスクなら結果報告の後に）`--done` で畳むことまで言い、窓口の本文は結果報告の後も残った部署を `--retire` で畳むことを言う。役の本文のブランチの名前・試験の回し方・メインブランチへの入れ方は既定の例なので、そのリポジトリの決まりに合わせて直す。一度きりの仕事を並べて、仕事の種類でモデルを替えたいなら、受け持ちでなく役で分ける（[roles.md](roles.md) と、下書きのコメントの例）。窓口は最初から代表の clone に立てる（手順 5）。既定はリポジトリの中に書くので、同じリポジトリを使う人にも効かせるなら commit する。commit しないなら `--local` を付けて、dispatch の設定のフォルダ（既定は `~/.config/works-dispatch/`）の `companies/` に書く。

   ```
   bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/dispatch.py" --init-company [--local] [--repo <代表の clone>]
   ```

2. PR を開く回（引数なし・`--pr`）も使う人は、dispatch の設定（既定は `~/.config/works-dispatch/dispatch.toml`）の下書きを書く。隣に空の `dispatch-second-prompt.md` ができるので、`/catchup` の後に送る文（2 ターン目の文）を書く。送るとき、プラグインがその後ろに、前のターン（`/catchup`）で調べた物は引き継いでよく、問う事が違えば調べ直す、という大意の一言を足すので、引き継ぎの指示は書かなくてよい（書いてあると二重に送られる）。`--init` は設定がもうあると書かずに止まるので、手順 3 で設定を書くより先に打つ（もうあるなら `[[repos]]` を手で足す）。

   ```
   bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/dispatch.py" --init --repo OWNER/NAME --source <代表の clone>
   ```

   設定の `[[repos]]` が要るのは、PR を開く回のほかは、`--repo` を `OWNER/NAME` の形で指すとき、部署の gh を会社の形と違うアカウント（`gh_user`）にするとき、新しい worktree へローカルだけのファイルを写す（`copy_files`）ときだけ。
3. アカウントを切り替える人だけ、dispatch の設定に `accounts` を書く（下の「アカウントの書き方」）。書かなければ `claude` 1 つで動く。
4. `--check` を、足りない物が出なくなるまで走らせる（`[[repos]]` が無ければ、部署の前提だけを見る）。`[[repos]]` は有るがこのリポジトリが書かれていないときは、`--check --repo <代表の clone>` で、その clone の部署の前提だけを見る（部署の回のために `[[repos]]` を足さなくてよい）。
5. 窓口（持ち主と話し、部署を立てる会話）は、持ち主が名前を付けて起動する（`claude --name 窓口`。アカウントを切り替える人は、そのアカウントのコマンドに `--name 窓口` を足す）。部署はその名前を SendMessage（Claude Code の、同じアカウントのほかの会話へ名前で文を送るツール）の宛先にする。名前が無いと `my-notes-31` のような自動の名前になる。起動した窓口の会話から `--desk`（打った会話を、この会社の窓口として記録する引数）を打つと、代表の clone の属性に窓口（役・名前・アカウント・会話の id）を書き、herdr のペインと作業場の名前・表示を属性に合わせて付け直す（[reorg.md](reorg.md) の「組み直す」）。会社の形の窓口の役に起動の設定（`[roles.settings]`。その会話にだけ効く Claude Code の設定〔権限・プラグインの有効と無効など〕）が有れば、`--desk` はそれをファイルに書き、そのファイルを `--settings <ファイル>` で渡す起動コマンドを出す。そのコマンドで窓口を起動し直すと、役の設定が窓口の会話に効く。

### アカウントの書き方

アカウントの数に決まりは無く、1 つでも 7 つでも同じ形で書く（herdr のタブバーに使用率を並べられるのは 15 個まで）。持ち方は人で違うので、次の 3 通りを 1 つの設定に混ぜてよい。

- **`claude` をそのまま使う。** `accounts` を書かない。`claude` 1 つで動き、鍵は Claude Code 自身が保存したものを使う。
- **設定のフォルダを分ける。** アカウントごとに、`name`（使用率の控えの名前）、`command`（そのアカウントで Claude Code を起動するシェルのコマンド）、`config_dir`（そのアカウントの Claude Code が使う設定のフォルダ。`CLAUDE_CONFIG_DIR` の値）を書く。`config_dir` を書くかは、dispatch がそのフォルダを自分で見つけられるかで決まる。dispatch は、走らせている会話の環境の値を使わず、`config_dir` を書かなければ、作業場のペインで新しく起きるログインのシェルが設定ファイル（`~/.zshrc` など）で入れる `CLAUDE_CONFIG_DIR`、それも無ければ `~/.claude` を見る（Windows はシェルの値を読めないので、いつも `~/.claude`）。だから、`command` が `CLAUDE_CONFIG_DIR` を入れる人（例 `CLAUDE_CONFIG_DIR=~/.claude-p1 claude`）と、端末で手で `export` を打ってから `claude` を起動する人は、そのフォルダを `config_dir` に書く。どこでも入れない人と、シェルの設定ファイルで入れる人は書かなくてよい。書くべき所で書かないと、dispatch が読み書きする信頼の印（Claude Code が設定のフォルダの `.claude.json` の `projects` に書く、そのフォルダを信頼したという記録）・会話の一覧・使用率の控えが、そのアカウントの物でなく別のフォルダの物になる（`docs/prerequisites.md` の 3）。鍵を自分で決めた名前の Keychain の項目に置いたなら、その名前を `keychain_service` に書く。Keychain の無い環境（Linux・WSL）で、`claude setup-token` の鍵を中身がその鍵だけのファイルに置き、シェルの関数がそれを `CLAUDE_CODE_OAUTH_TOKEN` に入れて起動するなら、そのファイルのパスを `token_file` に書く（例 `token_file = "~/.config/claude-tokens/p1"`）。書かないと、Keychain の無い環境では使用率の問い合わせがフォルダの `.credentials.json` しか見ず、そのアカウントの使用率が分からないまま、部署を立てるアカウントの選び方で後ろに回る。setup-token の鍵だけで動かすアカウントは、`limits.py plan`（アカウントごとのサブスクのプランを出すコマンド）がプランを読めない（読むのは Claude Code がログインのときに書く記録で、setup-token の鍵はプランを問い合わせられない）。ログインしないなら、プランを `plan` に書く（例 `plan = "default_claude_max_20x"`。形はログインの記録の `organizationRateLimitTier` と同じ）。書いた値は、記録が読めないときだけ使い、`limits.py plan` は記録から引いた値と分けて出す。
- **使用率の枠が無い（Ollama、Foundry など）。** `limits = false` を足す。dispatch は会話を起動するアカウントを選ぶとき、使用率が上限（設定の `limit_percent`）に届いたアカウントを候補から外し、残りを、点数（週の枠の上限までの残り ÷ 週の切り替わりまでの時間 × 5 時間の枠の上限までの残りの割合）の高い順に並べて先頭を使う。`limits = false` のアカウントは使用率が分からないので、上限で候補から外すことはせず、使用率の分かるアカウントの後ろに並べる（使用率の分かるアカウントがどれも上限に届いたときに選ばれる）。
- **名指しのときだけ使う（弱いモデルへ読み替わる中継など）。** `named_only = true` を足す。dispatch はそのアカウントを自動では選ばない（部署の起動・`--move` の移る先・区切りで早めに移す先・PR を開く回のどれにも入れない。ほかのアカウントが全部上限か時間帯の外でも選ばない）。使うのは、会社の形（`.claude/company.toml`）の役か受け持ちに `account = "<名前>"` を書いたときと、`--move <部署> --account <名前>` で名指したときだけで、使用率の上限と使える時間帯の外は名指しても使わず、会社の形の名指しが使えないときは、ほかのアカウントで立てずに止める（そのアカウントでしか動かないモデルを役に書いても、黙って別のモデルで立たない）。会社の形で名指して同時に何件の部署を立ててよいかは `max_open`（既定 1。references/roles.md の `account` の項）。そのアカウントでモデルの別名（`opus` など）が何に読み替わるかは、そのアカウントの設定のフォルダ（`config_dir`）の `settings.json` の `env` に書き（`ANTHROPIC_DEFAULT_OPUS_MODEL`・`ANTHROPIC_DEFAULT_SONNET_MODEL`・`ANTHROPIC_DEFAULT_HAIKU_MODEL`・`ANTHROPIC_DEFAULT_FABLE_MODEL`・`CLAUDE_CODE_SUBAGENT_MODEL`・`ANTHROPIC_MODEL`。https://code.claude.com/docs/en/model-config ）、dispatch の設定には書かない。`--tree` と `--check` が終わりのアカウントの一覧に、その読み替え先を出す（例 `nim  名指しだけ  使用率の枠なし  モデル opus・sonnet・haiku・fable・サブエージェント・既定 → glm-5.3-flash`）。中継（LiteLLM など）がその名前をさらに別のモデルへ付け替えるかは読まない。例: `{ name = "nim", command = "claude-nim", config_dir = "~/.claude-nim", limits = false, named_only = true }`。
- **使える時間帯が決まっている（1 日の決まった時間だけ要求を受ける API など）。** `hours = "08:00-16:00 UTC"` のように、始まりと終わりの時刻と時刻の基準を書く。時刻の基準は必ず書く（UTC か `Asia/Tokyo` などの IANA の地域の名前。JST・EST のような略は読まない。書き落とすと設定を読む所で止まる。Windows は地域の時刻の表が無いので UTC で書く）。日をまたぐ時間帯は、終わりを始まりより前（`"17:00-01:00 Asia/Tokyo"`）か 24 時より後（`"17:00-25:00 Asia/Tokyo"`）に書く。dispatch は、時間帯の外のアカウントと、終わりまで `hours_margin_minutes`（設定の上の段。既定 30 分）を切ったアカウントを、部署の起動にも移し先にも選ばない。動いている会話の扱いは [move.md](move.md) の「使える時間帯が終わるとき」。
- **同時に 1 つの要求しか受けない（キーごとに 1 本ずつ処理する API など）。** dispatch が同時の数を見るのは、会社の形の `account` でそのアカウントを名指して部署を立てるときだけで、そのアカウントの終わっていない会話が `max_open`（既定 1）件以上在れば名指しを使わない。自動の選び方では数えず、部署の会話が起動するワークフローやサブエージェントの子の会話も数えない（子も同じキーを使うが、後から立つので起動の前に数えられない）。重なった要求が誤り（429）で止まらないよう、そのアカウントの Claude Code の設定（`CLAUDE_CONFIG_DIR` の `settings.json`）の `env` に `"CLAUDE_CODE_RETRY_WATCHDOG": "1"` を書き、429 を待って試し直させる（待つ長さの上限は `CLAUDE_CODE_RETRY_WATCHDOG_MAX_WAIT_MS`。https://code.claude.com/docs/en/env-vars ）。子の会話も同じ設定のフォルダを読むので、同じに待つ。それでも誤りで止まった会話は、[move.md](move.md) の「使用上限で止まったとき」のとおり、`--move` がほかのアカウントへ移すか、移る先が無ければ待って同じ会話に続けさせる。

## 任意: herdr の見た目を整える

dispatch はこれが無くても動く。ブランチごとの作業場が増えたときに、どのアカウントに余裕があり、どの会話が何をしているかを見やすくする。

1. **herdr の連携を、アカウントごとに入れる。** `--check` が、入っていないアカウントについて、入れるコマンド（`CLAUDE_CONFIG_DIR=<フォルダ> herdr integration install claude`）を出す。herdr を立ち上げ直したときに、会話を戻すのに使われる。
2. **タブバーに、アカウントごとの使用率を出す。** 次のコマンドが出す行を、herdr の設定（`~/.config/herdr/config.toml`。Windows は `%APPDATA%\herdr\config.toml`）の `[ui]` に貼る。アカウントごとに表示が 1 つ（例: `p1 5h 38% 1h4m  7d 32% 2d4h`。`5h` は 5 時間の枠、`7d` は週の枠で、使用率と切り替わりまでの時間）と、5 分ごとに控えを取り直す行が 1 つ並ぶ。取り直しは、使っていないアカウントの控えが古くなったときだけ、出力 0 トークンの問い合わせを 1 回投げる。

   ```
   bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/limits.py" herdr-config
   ```

   行は版に依らない入口（`~/.cache/claude-limits/limits-entry.py`。このコマンドが写す）を指す。入口は起動のたびに、今入っている版の `limits.py` を探して起動するので、プラグインを上げても行を貼り直さなくてよい。入口を写し直す要る版（入口の中身が変わった版）では、`--check` と `--tree` が知らせる。

   このコマンドは、アカウントの一覧の写し（`~/.cache/claude-limits/accounts.json`）も書く。タブバーの行は設定のファイルではなくこの写しを読むので、設定のアカウントを足したり変えたりしたら、このコマンドを走らせ直して行を貼り直す。貼った行に無いアカウントが在れば、`--check` と `--tree` が知らせる。

   表示の行の `timeout_seconds` は短くしない。herdr は、コマンドが時間切れか失敗か空の出力で終わると、次に成功するまでその行を消す（[herdr の設定](https://herdr.dev/docs/configuration/)）ので、短いと、機械が重いときにアカウントが消える。値を取れないアカウントは、消えずに「値なし」（控えが無い）か「表示できない」（表示の台本が動かない。訳は `--check` と `--tree` に出る）と出る。

   使用率の控えは、dispatch がアカウントを選ぶのにも使う。Claude Code の statusline のコマンドから、受けた JSON を `bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" --min 3.9 "${CLAUDE_PLUGIN_ROOT}/dispatch/limits.py" record` の標準入力にも渡すと、使っているアカウントの 5 時間の枠がすぐ動く。社内のプロキシの内側では、herdr を起動するシェルに `HTTPS_PROXY` が要る。失敗は `~/.cache/claude-limits/probe.log` に残り、取れるまで、タブバーのそのアカウントの表示に「取り直し失敗」が、`--tree` と `--check` に訳が出る。控えが 3 時間より古ければ、表示に「古い」が付き、アカウントを選ぶ順の最後に置く。
3. **サイドバーに、会話ごとの作業内容を出す。** 作業中は動いているツールを、ターンが終わると直前に頼んだ内容を出す。次のコマンドが出す `hooks` の塊を、各アカウントの Claude Code の設定（`settings.json`）に足す。すでに `hooks` があれば、出来事ごとの並びに足す。

   ```
   bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/activity.py" settings
   ```

   そのうえで、herdr の設定の `[ui.sidebar.agents.rows_by_agent]` にある `claude` の行のどこかに、`{ token = "$act" }` を置く（`$act` は、上のフックが作業内容を送る herdr の印の名前）。

2 と 3 の行（2 で貼るタブバーの行と、3 で足すフックの行）は、Python をフックと同じ決まり（`hooks/run-python.sh`。`python3`・`python`・版の付いた名前（`python3.20` から下限の版まで）・`py -3` の順に、実際に起きる物を選び、Windows の Microsoft Store へ誘う代わりの物を飛ばす。TOML を読まない台本なので下限は 3.9）で選ぶ。3 の行は、プラグインの入った場所（版ごとのフォルダ）を指す。プラグインを更新すると、前の版のフォルダには `.orphaned_at` が付き、14 日で消える。前の版・今入っていない版・消えた場所を指していれば `--check` と `--tree` が知らせるので、そのときは行を出し直す（2 の行の前の形〔版のフォルダの `limits.py` を直に指す行〕も同じく知らせる）。
