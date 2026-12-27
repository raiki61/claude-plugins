# タスク管理の芯を外から操作する API と、電話への通知（ntfy）の設計

タスク 766b6b（my_notes の司令塔から。2026-12-06）と、その足し 1891c1（同期の向き）・904336（タスクを取る操作を芯に入れる）・bfa676（取る操作の期限・延長・取り直しの作りを、AI エージェント向けの課題管理のツール Beads に合わせる。3 の「タスクを取る（claim）」）。7（同期）は、同期の作りの調べ 3913d8 の結果でタスク 368ed2 が書いた。本文は my_notes の受信箱（my_notes の `.git/company/inbox/` の `20261206-072950-766b6b-ask.md` と、`-1891c1-note.md`・`-904336-note.md`・`-bfa676-note.md`・`-368ed2-ask.md` で終わるファイル）に在る。作るのは、この設計が main に入った後の別のタスクにする。この文書は、そのタスクを頼むときと作るときの拠り所で、読んで急いでする作業は無い。

持ち主の言葉:「自分でOSSとして固めて、APIで操作できるようになれば、Androidアプリと連携して、依頼をなげてPushしてサーバが拾って処理したり、Museとサーバが協同したりできそうじゃない？」「3: memoriaがあるからそれでやればいい気がしてた」（電話の側は持ち主の Android アプリ Memoria）。足しで「museからもタスクを取ることもできるし、memoriaからもタスクを取ることができるし、serverからもタスクを取ることができるし、みんな好きに同期とって更新することができるみたいな風にしたい」「てことでmemoriaはオンライン限定になるな」「連携したらオンライン限定かな」。足し 904336 で「タスク管理のコア部分はあれでしょ。綺麗に切り出したとしたら、部署名とかにしても意味ないのでは」。

この文書で使う語:

- **ログ**・**射影**・**芯**・**流れ**・**不変の条件**: [タスク管理の芯の設計](2026-12-06-task-core-design.md) の頭と同じ。ログは会社ごとの `.git/company/inbox/log.jsonl`、芯は `dispatch/taskcore/`、不変の条件はその設計の 6 の 1〜11。
- **API**: この文書で足す、HTTP で JSON をやり取りする口。タスクを足す・足しを書く・持ち主の問いを閉じる・射影を読む。
- **受け口の層**: API と MCP サーバーが共通に呼ぶ関数の集まり（新しいモジュール `dispatch/api_core.py`）。認証の済んだ要求を、流れの側の入口の関数に渡す。持つのは、同じ番号の 2 度目の POST の判定（3 の予約）と、起動を裏の糸で回すことと、タスクを取る操作の錠と書き（3）だけで、タスクの決まり（止める条件など）は持たない。
- **値を返す入口**: 今の CLI の入口（`orders.ask`・`says.note`・`board.settle`）は argparse の値を受け、結果を画面に print して終了の値で返すので、API からはそのまま呼べない。そこで流れの側に、辞書を受けて結果を値（番号・止めた訳・注記）で返す入口を足し、CLI の入口はそれを呼んで print する形に替える。CLI と API が同じ入口を通るので、止める条件がずれない。
- **ntfy**: HTTP で POST した文を電話へ push で届ける OSS のサーバーとアプリ。https://docs.ntfy.sh/
- **Tailscale Serve と Funnel**: Tailscale（端末どうしを WireGuard でつなぐ私用のネットワーク。その中を tailnet と呼ぶ）の機能。Serve はローカルのサービスを tailnet の中だけに出し、Funnel はインターネットに公開する。
- **MCP**: AI のアプリが外のツールを呼ぶための決まり（Model Context Protocol）。この文書は 2025-11-25 の版に合わせる。
- **Muse**: 持ち主が使う Meta の AI アシスタント。外の公開 API か、ホスト型の MCP サーバーへのカスタム統合を作れる（https://parallel.ai/articles/meta-muse-custom-integrations.md ）。
- **取る（claim）**・**取り手**・**期限（lease）**: タスクを 1 者だけが期限つきで受け持つ印を付けること・その者・その期限。3 の「タスクを取る（claim）」で決める。取り手は中身を問わない短い字で、部署・作業場・会話の語を持たない。
- **`fence`**: 取りの lease ごとに 1 ずつ増える番号（フェンシングトークン）。延ばす・外すときに添え、古い取り手の操作を弾く。7 の「古い取り手を弾く番号」で決める。
- **送り待ちの列**: Memoria がつながらない間の書きを貯めておく、端末の中の列。サーバーに届くまで、その書きは成り立っていない。7 で決める。
- **窓口**: 会社の本社で持ち主と話し、部署にタスクを配る会話。会社に 1 つ。今の `--ask` は、依頼元の会話が決まらないとき、結果報告をこの窓口の会話へ返す。
- **目標**・**領域**: タスクをまとめる 2 種の束（[目標の盤の設計](2026-12-05-goals-board-design.md)）。目標は終わりの条件を持つ束、領域は終わりの無い分類。`--ask` の任意の項目 `under` はタスクを結ぶ目標、`area` は結ぶ領域、`single` はどの目標にも結ばない単発の印。ログに目標か領域の在る会社では、ルートのタスクをどれにも結ばずに足すと `--ask` が止める（これを「結び忘れ」と呼ぶ）。
- **持ち主の問い**: 結果報告の頭書きの `[[open]]` のうち、担当者が `owner:choose` か `owner:confirm` の物。`--board` が「持ち主の問い」に並べる。

## 1. 何が足りないか

- 操作の口は `dispatch.py` のコマンドと `--board`（127.0.0.1 だけで待つ読みだけのページ。`dispatch/board.py`）しか無い。電話・Muse・ほかの AI のアプリから、タスクを足すことも、射影を読むこともできない。
- 持ち主が問いと結果報告に気づく道は、`--board` のページを開いているときのブラウザーの通知（`templates/board.html` の `Notification`）だけ。席を離れると届かない。
- 持ち主の問いには重さの差が無い。止まっている部署が在る問いも、急がない選択も、同じ並びに出る。

## 2. 借りるか作るか

結論: サーバーとアプリとネットワークは借り、口（API・MCP の層）は芯の上に作る。

- **通知は ntfy を借りる**。Android のアプリが在り、自前のサーバーを立てられ、HTTP の POST 1 回で送れる。送る側は標準ライブラリの `urllib` で足りる。
- **外からの道は Tailscale Serve を借りる**。TLS と端末の認証を Tailscale が持つので、自前で証明書や公開の口を持たない。
- **MCP は SDK を借りない**。works-dispatch は標準ライブラリだけで動く（芯の設計の 2）。stdio の MCP は JSON-RPC の行のやり取りで、使うメソッドは `initialize`・`tools/list`・`tools/call` の 3 つなので、自前で足りる。
- **既に在るツールは形だけ借りる**。claude-ntfy-hook（Claude Code の承認待ちを ntfy で電話へ送り、Allow・Deny で答える。https://adrian-gomez.github.io/claude-ntfy-hook/ ）と ntfy-mcp（https://raw.githubusercontent.com/ni-c/ntfy-mcp/HEAD/README.md ）は、どちらも 1 つの会話の承認か知らせのための物で、ログの射影（タスクの木・持ち主の問い）を知らない。借りるのは、トピック名をランダムにする・サーバーの URL を設定で替える、の 2 点。
- **重大度の段は Gas Town の形を借りる**（6）。**フックの口は Taskwarrior の形を借りる**が、外から差す実行ファイルは今は作らない（6）。

## 3. API

### 置き場

`--board` のサーバー（`dispatch/board.py`）に `/api/v1/` の道を足す。別のサーバーを立てない。訳は 2 つ。`--board` は既にログを 1 秒ごとに見て射影を作り直していて（`Snapshot`）、読みの道はその射影をそのまま返せる。もう 1 つは、通知（4）もこの射影の差分から出すので、同じプロセスに居ると見張りが 1 つで済む。

HTTP の処理は `board.py` に置き、受け口の層（`api_core.py`）は値を返す入口を呼ぶ。芯は API を知らない（`tach.toml` の芯の `depends_on` は替えない）。

- **口は 2 つに分ける**。今の口（127.0.0.1 の 8790 番）は今のままローカルだけのものにし、Tailscale Serve の後ろに置く口を別の番号（例 8791 番。これも 127.0.0.1 だけで待つ）で開く。Serve はこちらにだけ中継する。tailnet から来た要求かどうかを Host や身元のヘッダーで見分けずに、口の番号で分けられる（Serve は `Tagged` の端末からの要求には身元のヘッダーを付けないので、ヘッダーの有無では見分けられない。https://tailscale.com/kb/1312/serve ）。
- **常駐は systemd のユーザーのサービスにする**（`systemctl --user`。ログアウトしても動かすため `loginctl enable-linger`）。通知（4）は `--board` が動いている間しか出ないので、今のように持ち主がページを見るときだけ立てる形では足りない。unit の例を README に書く。
- **書きの副作用**: API でタスクを足すと、CLI の `--ask` と同じに、宛先の部署が在れば順番待ちに積み、無ければ部署を立てる（herdr と Claude Code を起動する）。`--board` は持ち主の OS ユーザーで本社に立っているので、`--ask` を打つのと同じ権限で起動できる。
- **応答は起動を待たない**。部署を立てるのは数十秒かかり、電話の要求の待ちの上限を越えうる。そこで値を返す入口を、検査（宛先の解決・領域と目標の結び忘れなど。すぐ終わる）と起動（順番待ちに積むか部署を立てる）の 2 段に分ける。POST は検査までを待ち、止まれば 422、通れば下の「不変の条件との当たり」の予約を書いて 202 と番号を返す。起動は裏の糸で回し、結果（`sent`・`failed`・同じ中身のタスクへの寄せ）を予約に書く。`GET /api/v1/tasks/<番号>` は、ログに行が在ればその射影を、まだ無ければ（今の `orders.ask` はログの行を起動の後に書く）予約の中身（`starting` か起動の結果と注記）を返す。HTTP の 202 と、結果を後で GET で取る形は https://www.rfc-editor.org/rfc/rfc9110#name-202-accepted に合わせた。

### 道

| 道 | メソッド | 中身 |
|---|---|---|
| `/api/v1/tasks` | GET | タスクの木 |
| `/api/v1/tasks/<番号>` | GET | 1 件と子 |
| `/api/v1/questions` | GET | 持ち主の問い |
| `/api/v1/tasks` | POST | タスクを足す |
| `/api/v1/tasks/<番号>/notes` | POST | 足しを書く |
| `/api/v1/questions/<問いの番号>/settle` | POST | 問いを閉じる |
| `/api/v1/tasks/<番号>/claim` | POST | タスクを取る |
| `/api/v1/tasks/<番号>/heartbeat` | POST | 期限を延ばす |
| `/api/v1/tasks/<番号>/release` | POST | 取りを外す |
| `/api/v1/events` | GET | 変わった知らせ（SSE） |

- 読みの道は、`/data` と同じ射影（`taskcore/views.py`）から作る。返す JSON の形は `dispatch/schemas/` にスキーマを足して決め、試験はスキーマと照合する（`/data` と同じ扱い）。
- タスクを足す本文は `to`・`title`・`text` と、`--ask` と同じ任意の項目（`under`・`area`・`single`）。`to` は `--ask` と同じに「会社」か「会社/部署」で指し、宛先の解決も `--ask` と同じ。複数の会社は 1 つの `--board` から、この `to` で指す。`--ask` が止める条件（領域・目標の結び忘れなど）は同じに止まり、止めた訳の文をそのまま 422 で返す。
- 足しは `--note`、問いを閉じるのは `--settle` と同じ値を返す入口を呼ぶ。問いの番号は `--board` と同じ `<結果報告の番号>#<n>`。`--settle` と同じに、写しと元を束ねた問いは、どちらの番号を指しても束の全部を閉じる（不変の条件 6）。
- ログに直に書く道は作らない。行を書くのは、いつも CLI と同じ値を返す入口。
- **依頼元と返り先**: API から来たタスクの依頼元は、トークンに結んだ名前（`memoria`・`muse` など）にする。会話が無いので、今の `--ask` の依頼元の決め方（会話・ペイン・窓口の順）では決まらない。今の `orders.ask` の `tool_boss`（会話の外から `--call` したツールのタスク）の扱いは流用しない。あの道は、まず親のタスクの依頼元か窓口（`desk_boss`）を借りるので、API から来たタスクの結果報告が窓口の会話に届いて、窓口を起動してしまう。値を返す入口に依頼元を直に渡す引数を足し、API は `boss` にトークンの名前、`boss-session` は空、`boss-inbox` に `--board` を立てた会社（stdio の MCP は打った場所の会社）の受信箱を渡す。部署の `--deliver` は、会話の無い名前に宛てた知らせとしてログに置き、タスクは閉じる（今の `tool_boss` で窓口も決まらないときと同じ終わり方）。結果報告は、API の読み（`GET /api/v1/tasks/<番号>`）と ntfy の知らせ（4）で持ち主に届く。2026-12-16 に、依頼元の名前を「api:<トークンの名前>」に替え、結果報告は知らせを置かずに台帳の行だけで返す形にした（同じ名前の部署の会話を再開させないため。[外の依頼元の設計](2026-12-16-outside-requester-design.md) の 3・4）。

### 不変の条件との当たり

- **番号は打つ側が作る**（芯の設計の 2）。POST の本文に `id`（`deliver.new_id` と同じ形。外れは 400）を入れてよく、入れなければ受け口の層が `deliver.new_id` で作る。今の `--ask` の `ask_id`（回し直しのときに番号を渡す経路。題と本文の検査を飛ばす）は使わない。外から来た番号は、値を返す入口の新しい引数で渡し、検査は飛ばさない。
- **同じ番号の 2 度目の POST**（電話の再送やネットワークの切れ目）は、予約のファイルで 1 つにする。
  - 置き場は会社の外の 1 か所（`~/.local/state/works-dispatch/api-requests/<番号>.json`。`XDG_STATE_HOME` に従う）。`--board` と stdio の MCP（5）は別のプロセスで、別の会社に立つこともあるので、会社のログで引くと引く先が割れる。
  - 検査が通ったら、受け口の層がこのファイルを作る。中身を書いた一時のファイル（同じディレクトリ）を `os.link` で予約の名前に結ぶ形にし、名前が在れば失敗する（`O_CREAT|O_EXCL` と同じ排他で、中身の無いファイルを読む者が出ない）。作れた要求だけが起動に進む。後で起動の結果を書き足すときも、一時のファイルに書いて `os.replace` で置き換える。中身は本文の digest（`deliver.digest`）・トークンの名前・起動の結果。プロセスの中の錠でなくファイルの作成で決めるので、プロセスが 2 つでも割り込まれない。
  - 既に在れば、digest が同じなら前の応答（202 か起動の結果）をそのまま返し、違えば 409 で断る。前の起動が `failed` でも、同じ番号では起動し直さず `failed` を返す。やり直しは新しい番号で送る。同じ鍵の 2 度目には、成否に依らず 1 度目の結果を返す（https://docs.stripe.com/api/idempotent_requests の「Subsequent requests with the same key return the same result, including 500 errors」）。不変の条件 11（出し直しを断られても状態は変わらない）とも当たらない。
  - 今の `orders.ask` は、同じ宛先に同じ中身のタスクが動いていれば、新しく積まずにそのタスクの番号を返す。そのときは予約に「要求の番号 → 寄せた先の番号」を書き、応答に寄せた先の番号を `held` として返す。要求の番号で GET すると、予約を引いて寄せた先のタスクを返す。
- 閉じたタスクへの足しは、CLI の `--note` と同じに断る（今の `--note` は「もう結果報告した」で止める）。閉じた問いの閉じ直しは、`--settle` と同じに「もう閉じている」と返す。API の答えは 200 に `already: true` を付けた物にし、4xx にしない（送り直しで閉じ直しが届いても、誤りに見せないため。7 の「再送と冪等」）。どちらも入口の決まりで、API は同じ入口を通るだけ。
- 行の種類は、下の「タスクを取る（claim）」の `claim` を 1 つだけ足す。ほかは増やさない。API から来た行は、`from` の `name` にトークンに結んだ名前を入れ、行の直下（`from` の中でなく）にフィールド `via`（`api`・`mcp`）を足す。持ち主の問いを閉じる行（`settled`）の `from` は今 `session`・`place` しか持たないので、`name` を足す。どれもフィールドを足すだけなので、版を上げない（[docs/ledger.md](../ledger.md) の「古い行の扱い」の「フィールドを足すだけなら版は上げない」）。`dispatch/schemas/ledger.schema.json` にも同じフィールドを足す。

### タスクを取る（claim）

タスクを 1 者だけが期限つきで受け持つ操作を、芯の操作として足す。作りは Beads v1.3.0-rc.1（Git の上で動く、AI エージェント向けの課題管理のツール）に合わせる（https://newreleases.io/project/github/gastownhall/beads/release/v1.3.0-rc.1 ）。Beads は、前の版で取りに期限が無かったために、途中で死んだワーカーの物が `in_progress` のまま残ったので、取りに期限（`lease_expires_at`。既定 5 分）と延ばし（`bd heartbeat`）を付けた。

訳: arsenal（持ち主のほかのリポジトリの 1 つで、works-dispatch の会社の 1 つ）の部署で、同じタスクを会話 2 本が取り合った（タスク 20261206-074820-265241）。部署を起動する道が 2 つ重なり、裏の会話が 2 本立った。今の `taken` の行は、部署の場所から打った `--take`（`taskcore/ledger.py` の `_took_here`。行の `by.place` を見る）に結ばれていて、取った者を部署と作業場でしか表せない。外から取る Memoria・Muse・サーバーは部署を持たない。持ち主の言葉「綺麗に切り出したとしたら、部署名とかにしても意味ないのでは」のとおり、取り手の名前は部署・作業場・会話の語を持たない短い字にする。

#### 行

- 新しい行の種類 `claim` を 1 つ足す（芯の設計の 9 は新しい行の種類を足すのを許す。9 が替えないと決めた今の行の `id`・`ask`・`file`・`to.name` には触らない。不変の条件 10 のため、`docs/ledger.md` の一覧と `ledger.schema.json` に足す）。フィールドは `op`（`acquire` 取る・`renew` 延ばす・`release` 外す）・`id`（タスク番号）・`claimant`（取り手）・`lease_expires_at`（`acquire` と `renew` のとき。`at` に期限の長さを足した時刻）・`ttl_seconds`（`acquire` と `renew` のとき。その期限の長さ）・`fence`（その lease の番号。7 の「古い取り手を弾く番号」）・`at`・`from`・`via`。
- `from` は `name`（API はトークンの名前、CLI と stdio は `local`）だけを持ち、`session`・`place` は入れない。取り手を部署や作業場に結ばないため。
- 今の読み手は知らない種類の行をどのタスクにも結ばない（`ledger.subject` が `KINDS` に無い種類に None を返す）ので、古い版の読み手は `claim` の行を飛ばす。
- **更新の時刻を進めない**: `ledger.KINDS` では `claim` の値を、`keepalive`・`compact` と同じ `None`（どのタスクにも結ばない）にする。今の `build` は、タスクに結ばれる行の全部でそのタスクの `updated` を進めるので、結ぶと 5 分ごとの延ばしのたびにタスクが更新されたように見え、`--board` の並びが崩れる。`claim` の行は `build` の中の別の走査で、行の `id` でタスクに結び、`lease` だけを組み立てる。
- **`taken` に足さない訳**: `taken` は部署の場所に結ばれ、射影で状態を期限の無い `working` にする。ここに期限を足して期限で `working` を外すと、射影が読んだ時刻に依り、不変の条件 1（射影は行の集まりだけで決まる）に当たる。

#### 射影

- **状態を変えない**: `claim` は 6 つの状態（`queued`・`working`・`waiting`・`done`・`dropped`・`failed`）を変えない。射影は各タスクに `lease`（`claimant`・`lease_expires_at`・`ttl_seconds`・`fence`）を足すだけ。射影の `lease` は期限の切れた物も残す（読んだ時刻で射影を変えないため。不変の条件 1）。生きているかは読む側が今の時刻と比べて決め、API の応答は切れていれば `lease: null` を返す。閉じたタスク（不変の条件 2）は `lease` を持たない（`failed` も持たない）。
- **「閉じている」の定義**: このセクションと下の表では、射影の状態が `states.is_open` で偽になること（射影の後の状態が `states.ENDED` の `done`・`dropped`・`failed` のどれか。`forwarded` は `build` が最後に `done` へ直した後の値で読む）。`failed` は最初の出しを断られたタスクで、取る物が無いので、取れなくするのは意図した決め。芯の 5 では `failed` が後の行で動きうるが、射影がほかの状態に動けば、その時から取れる。
- **切れの定義**: 比べる時刻を `t` として、`t >= lease_expires_at` なら切れている。この 1 つにそろえる（射影の決まりの中では `t` は読んでいる行の `at`、読む側と入口では今の時刻）。
- **期限切れの戻し**: Beads の `bd reclaim` に当たる書きは作らない。期限の切れた lease は誰も持っていないと読み、次の `acquire` がそのまま取れる。戻す行が要らないので、戻し忘れも起きない。
- **並べ方**: タスクごとの `claim` の行を `(fence, op の順, at, claimant)` で並べ、その順に読む。`fence`（7 の「古い取り手を弾く番号」）は `acquire` のたびに 1 ずつ増え、`renew` と `release` はその lease の `fence` を持つので、書いた順を表す。`at` で並べないのは、入口が `at` を前の行の `at` 以上にそろえる（下の「期限の長さ」）ため同じ時刻の行が起こりえて、時刻では外す・取るの順が決まらないから。op の順は `acquire`・`renew`・`release`（1 つの lease の中では、取ってから延ばし、外す）。`at` の無い行は 0 として読む。同じ `fence`・同じ op の行が 2 つ在る（錠の外で手で足したなど）ときは、`at`、次に名前の辞書順で小さい方を先に読む。並べ方を決めているので、行の集まりから 1 つに決まる。
- **読む決まり**（行ごとに、その行の `at` を `t` とする）:
  1. `acquire`: 生きた lease が無ければ、その行の `claimant`・`lease_expires_at`・`fence` が lease になる。生きた lease が在れば（自分の物も、ほかの者の物も）無いものとして読む。自分の物を延ばさないのは、送り直しの答えを 1 度目と同じにするため。そのタスクの `assignee`（下の「横取りの防止」）がほかの者なら、無いものとして読む。
  2. `renew`: 今の lease の取り手と `fence` が同じで、その lease が生きていれば、`lease_expires_at` をその行の値に置き換える。ほかは無いものとして読む。
  3. `release`: 今の lease の取り手と `fence` が同じなら、lease を外す。ほかは無いものとして読む。
- 「無いものとして読む」行は、錠（下の「compare-and-swap」）が書かせない。7 で `claim` の行を書くのをサーバーの入口だけにしたので、ふつうは現れない。錠の外で書かれた行（手で足した行など）が混ざっても、射影を 1 つに決めるための決まり。

#### 入口の答え

冪等のキーは、タスク番号と取り手の組にする。部署の名前や作業場には置かない（Stripe は同じキーの 2 度目に 1 度目の結果を返す。https://stripe.com/blog/idempotency ・ https://docs.stripe.com/api/idempotent_requests 。AWS EC2 の client token は、同じ token の 2 度目を同じ要求として扱う。https://docs.aws.amazon.com/ec2/latest/devguide/ec2-api-idempotency.html 。Temporal は、手順の再実行でも外への作用が 1 度で済むよう冪等のキーを業務の識別子に置く。https://temporal.io/blog/idempotency-and-durable-execution ）。

表は上から当て、最初に当たった行で答える（`acquire` なら、閉じている〔409 `closed`〕→ 割り当てがほかの者〔403〕→ ほかの者が持つ〔409 `held`〕の順）。「持つ」は生きた lease を持つこと。

| 操作 | 場合 | 答え |
|---|---|---|
| 全部 | 字の形の外れ | 400 |
| 全部 | 番号を知らない | 404 |
| `acquire` | 閉じている | 409 `closed` |
| `acquire` | 割り当てがほかの者 | 403 `assigned` |
| `acquire` | ほかの者が持つ | 409 `held` |
| `acquire` | 自分が持つ | 200・行を足さない |
| `acquire` | 誰も持たない | 200・行を足す |
| `renew` | 閉じている | 409 `closed` |
| `renew` | 自分が持つ・`fence` が違う | 409 `stale` |
| `renew` | 自分が持つ | 200・行を足す |
| `renew` | 自分が持たない | 409 `not_holder` |
| `release` | 閉じている | 200・行を足さない |
| `release` | ほかの者が持つ | 409 `held` |
| `release` | 自分が持つ・`fence` が違う | 409 `stale` |
| `release` | 自分が持つ | 200・行を足す |
| `release` | 誰も持たない | 200・行を足さない |

- 409・403 は本文の `reason`（表の `closed`・`assigned`・`held`・`not_holder`・`stale`）で見分ける。400 はタスク番号・`claimant`・`ttl_seconds`・`fence` の形の外れと、`renew`・`release` の `fence` の書き忘れ。
- 200 は今の lease（`claimant`・`lease_expires_at`・`fence`。外したなら `lease: null`）を返す。409 は、そのときの取り手と期限（閉じているなら状態）を返す。同じ取り手の `acquire` の送り直しは期限を延ばさず、同じ lease を返す（延ばすのは `renew` だけ）。
- **期限の長さ**: `acquire` と `renew` の本文の `ttl_seconds`（CLI は `--ttl`）。既定 300（Beads の既定 5 分に合わせる）。60〜3600 の外は 400。`renew` で書かなければ、今の lease の `ttl_seconds`（最後に効いた `acquire` か `renew` の行の値）を引き継ぐ。`lease_expires_at` は、サーバーの入口の時計で `at` に足して決める（`claim` の行を書くのはサーバーの入口だけ。7）。入口は `at` を「今の時刻」と「そのタスクの最後の `claim` の行の `at`」の大きい方にする（時計が戻っても、後から足した行が前の行より前に並ばず、入口の答えと射影がずれない）。
- **冪等の限界**: 冪等にするのは「同じ取り手の、今の lease への送り直し」まで。外れる場合は 2 つ。1 つは、`release` の後に遅れて届いた `acquire` の送り直しで、新しく取ってしまう（期限で切れる）。もう 1 つは、`release` の送り直しの間にほかの者が取った場合で、1 度目は 200、2 度目は 409 `held` になる（送った側は「もう自分の物ではない」と読めばよい）。`fence` を足したので、同じ取り手が取り直した後に古い lease の `renew`・`release` の送り直しが届くと 409 `stale` になる。これも「もう自分の物ではない」と読めばよい。`fence` が弾くのは古い番号を持ったままの延ばし・外しだけで、同じ名前の古い処理が `acquire` を送り直すと、今の lease と今の `fence` を受け取る（取り手の名前を処理ごとに分けるのは、名前を渡す側の役目）。3 の POST のような要求の番号は、claim には足さない。取りは今の lease を上書きする操作で、答えは今の lease から決まり、外れる 2 つも期限か読み替えで済むので、番号を覚える置き場を増やすほどの益が無い。
- **場所をまたいだ取り合いは起きない**: 取りはサーバーの入口だけが受け、端末で貯めて後で送ることもしない（7 の「操作ごとの線」）。二か所がそれぞれの錠で同じタスクを取り、どちらも 200 を返す形にはならない。

#### 作り

- **横取りの防止**: `ask` の行に任意のフィールド `assignee`（取り手の名前の全体。`<トークンの名前>/<claimant>` か `local/<claimant>`）を足す。入口は API の POST の本文の `assignee` と、CLI の `--ask` の `--assignee`。効くのは、そのタスク番号の最初の `ask` の行の物だけ（頼み直しの行では替えない）。在ればその取り手だけが取れ、無ければ誰でも取れる。最初の `ask` の行が断られたタスクは `failed` で閉じているので、`assignee` を見る前に表の 409 `closed` に当たる。Beads の「名前の在る特定の作業者（アクター）に割り当てた物は横取りさせず、誰が取ってもよい置き場（プール）の物は誰でも取れる」に当たる。
- **書く先と読む先**: `claim` の行は、タスクを受けた会社（そのタスクの `ask` の行の宛先の会社）のログに書く。錠の中では、受けた会社と頼んだ会社のログを重ねて読む（`ask` の行と閉じる行がどちらに載っても見落とさない）。番号から受けた会社と頼んだ会社の受信箱を引く関数 `inbox_for` は、受け口の層に引数で渡す（8 の差し替えの関数。会社の形を知るのは works-dispatch の側だけ。`ledger.inbox_of` は git の共通のディレクトリから受信箱を引く別の関数なので、名前を分ける）。
- **compare-and-swap**（読んでから書くまでの間に、ほかの者に割り込ませない書き方）: Beads はデータベースの compare-and-swap で行う。ここはログのファイルに行を足すだけで、その操作が無いので、錠と読み直しで同じ効果にする。書く前に錠（`XDG_STATE_HOME`〔既定 `~/.local/state`〕の下の `works-dispatch/claims/<タスク番号>.lock` を今の `filex.lock` で取る。`filex.lock` はファイルを作って開き、`flock`〔Windows は `msvcrt`〕を掛ける。3 の予約の `api-requests/` と同じ親だが、予約の `os.link`・`os.replace` は使わない）を取り、錠の中でログを読み直して今の lease を確かめてから行を足す。`--board` の 1 秒ごとの射影（`Snapshot`）は使わない（古いことが在る）。`--board`・MCP の stdio・CLI が同じ錠を使うので、プロセスが分かれても 1 者しか取れない。錠のファイルは消さない（消すと、古いファイルで錠を待っていた者と新しく作った者とで錠が 2 つに割れる）。中身の無いファイルで、取ったタスク 1 件に 1 つ。
- **取り手の名前**: 入力の字（本文の `claimant`・CLI の `--claimant`）とトークンの名前は、どちらも `[a-z0-9._-]` の 1〜64 字にする（`/` を許さない）。行と射影に残すのは、前に付けた全体の名前（下の形。`/` を 1 つ含む）。`local` はトークンの名前に使えない。API は `<トークンの名前>/<本文の claimant>` を `claimant` にする（トークンの名前を前に付けるので、ほかのトークンの取り手を名乗れない）。CLI と MCP の stdio は `local/<claimant>`。同じ OS ユーザーの AI はどの名前も書けるが、3 の「認証」と同じに、これは防壁でなく取り違えを防ぐ物。部署の会話が使うときに何を `claimant` に渡すか（会話の id など）は会社の形の側で決め、芯は中身を問わない。
- **入口**: CLI に `--claim <番号>`・`--heartbeat <番号>`・`--release <番号>`（どれも `--claimant <名前>` が要る。既定は置かない。取り手を書き忘れた 2 本が同じ名前で取り合いに勝ってしまうのを防ぐため。`--claim` と `--heartbeat` は `--ttl <秒>` も。`--heartbeat` と `--release` は `--claim` が出した `--fence <番号>` も要る）を足す。API の道（範囲は `ask`。`read` のトークンは 403）と MCP のツールは、同じ値を返す入口を呼ぶ。
- **コードの置き場**: 表の答えを決める部分（`claim` の行の並びと今の時刻と操作から、答えと足す行を返す。I/O を持たない）は芯の `taskcore/claim.py` に置く（芯は `depends_on` が空のまま）。錠を取り、`inbox_for` で引いた受信箱のログを `ledger` で読み直し、`taskcore/claim.py` に答えを聞いて行を足すのは、受け口の層（`api_core.py`）の `claim`・`heartbeat`・`release` の入口。CLI・API・MCP はこの入口を呼ぶ。`works-dispatch/tach.toml` には `api_core` を足し、`depends_on` は `taskcore` と、今のモジュールの `filex`（`append_line` と `lock`）と `nodes.deliver`（3 の `new_id` と `digest`）にする（`tach.toml` は `exact = true` なので、使う物だけを書く）。並びは `nodes.deliver` より後、`board` より前に置く。`api_core` を呼ぶ `board` の `depends_on` には `api_core` を足す。`api_core` は流れの入口（`orders` など）を import せず関数で受ける（8）ので、輪にならない。

### 認証

- **Bearer トークン**を `Authorization` ヘッダーで受ける。クエリーには載せない（MCP の認可の決まりも同じ。https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization ）。
- トークンは会社の外の設定ファイル（`~/.config/works-dispatch/tokens.toml`、権限 600）に、値でなく SHA-256 の値で置き、`hmac.compare_digest` で比べる。1 つのトークンに名前と範囲を結ぶ。
- 範囲は 3 つ: `read`（読みだけ）・`ask`（タスクと足しを書ける）・`owner`（`ask` に加えて、持ち主の問いを閉じられる）。Memoria の電話には `owner` を、Muse と AI のツールには `ask` を渡す。目標の操作（`--by-owner` の要る物）は API に出さない。
- `owner` の範囲が防ぐのは、外の端末（tailnet の中のほかの機械・漏れたトークン）だけ。同じ OS ユーザーで動く AI は、ログに直に書けるし `--settle` も打てるので、この範囲はその AI への防壁にならない。そのうえで、AI が自分で `owner` のトークンを持たないよう、`--token new --scope owner` は対話の端末（標準入力が TTY）からだけ受け、MCP の stdio（5）は `WORKS_DISPATCH_SCOPE=owner` なら起動を断る。
- トークンを出す・取り消すコマンド（`--token new <名前> --scope <範囲>` と `--token revoke <名前>`）を足す。値は作ったときに 1 度だけ画面に出す。`--board` は要求ごとに設定ファイルの更新時刻（mtime）を見て、変わっていれば読み直す。取り消しは立て直さずに効く。
- 外れは 401、範囲の外の操作は 403。認証の外れは標準エラーに記録し、同じ相手からの外れが続いたら応答を遅らせる（総当たりを遅くする）。「同じ相手」は、ローカルの口では送り元の番地で数える。Serve の口は送り元が全部 127.0.0.1 になるので、`Tailscale-User-Login` の値で数え、無ければ（`Tagged` の端末）その口の全体で 1 つの数にする。
- ローカルの口（8790 番）は今のまま。HTML のページ（`/`・`/data`・`/events`・`/text`）は認証なしで、ローカルの名前（`LOCAL_HOSTS`）の Host だけ受ける。`/api/v1/` は Host の検査に加えてトークンが要る。
- ページの鍵（タスク 4b1110 で足した）: ページから持ち主の問いに答えるため、`--board` は起動ごとに範囲 `owner`・名前 `board` の使い捨ての鍵をメモリーにだけ作り（`api_tokens.page_token`）、ローカルの口のページに埋める。ページはこの鍵で `/api/v1/` の足しと閉じの道を呼ぶ。名前 `board` はトークンに使えない。守りと残る弱みは `docs/board.md` の「持ち主の問いにボードから答える」。Serve の口を作るときは、ページに鍵を埋めるかを、そこで決め直す。
- Serve の口（8791 番）は全部の道に認証を求める。`/api/v1/` はトークン。HTML のページとその読み（`/`・`/data`・`/events`・`/text`。`/text` は結果報告の本文を返す）は、Serve が付ける `Tailscale-User-Login` を設定の許可リスト（持ち主のアカウント）と照合し、無いか外れなら 403。Serve は外から偽った身元のヘッダーを消す。同じ機械のプロセスはヘッダーを偽れるが、それはローカルの口を認証なしで読めるのと同じ範囲。
- `/health`（pid と cwd を返す）は Serve の口では出さない（404）。ローカルの口だけに置く。
- Serve の口の Host の検査は、設定で渡す期待の Host（`serve_host`。例 `<機械>.<tailnet>.ts.net`）だけを受ける。設定が無いか、届いた Host が合わなければ、全部の道を断る（fail closed。Serve の口は開いても何も返さない）。DNS rebinding（悪いページが自分の名前を tailnet の中のこの機械の番地に向け直し、持ち主のブラウザーから Serve を通して読ませる攻撃。Serve は持ち主の身元のヘッダーを付けてしまう）で来る要求は、相手の名前の Host を持つので断れる。Serve が中継のときに Host をそのまま渡すか書き換えるかは、9 の 1 に着手する前に実機で確かめ、`serve_host` の既定の値と説明をそれに合わせる。確かめが済むまで Serve の口は作らない。

### POST の検査

- `Content-Type` が `application/json` でなければ 415、本文が上限（64KB）を超えれば 413、JSON に読めなければ 400。
- CSRF（ほかのサイトのページから持ち主のブラウザーに POST させる攻撃）は、認証を `Authorization` ヘッダーの Bearer トークンだけで行い、cookie を使わないことで防ぐ。ブラウザーはほかのサイトからの要求にこのヘッダーを自分で付けない。`application/json` を求めるので、ヘッダーを付ける要求は CORS の事前の確かめ（preflight）を通ることになり、`/api/v1/` は CORS を許すヘッダーを返さない。
- 重ねて、POST の `Origin` ヘッダーが在り、`http://<Host>`（ボード自身）でなければ 403（`{"reason": "origin"}`）で断る。`Origin` を付けない要求（curl・電話のアプリなど）はトークンだけで通す（タスク 4b1110）。

### 外からの道

既定は **Tailscale Serve**（tailnet の中だけ）にする。Funnel（公開の 443 番）は今は開けない。

- Serve はローカルのサービスへ HTTPS で中継し、相手の身元を `Tailscale-User-Login` などのヘッダーで渡し、外から偽ったそのヘッダーは消す。サービスは localhost だけで待つよう勧めている（「only have the service listen on localhost」）。Serve の口（8791 番）も 127.0.0.1 だけで待つので、この勧めに合う。https://tailscale.com/kb/1312/serve
- `/api/v1/` の認証はトークンで行い、身元のヘッダーは、ログの行に誰が書いたかの控えとして残すだけにする（Memoria のアプリが送る要求も、ブラウザーと同じ持ち主のアカウントで来るので、ヘッダーではアプリとブラウザーを分けられない）。
- Memoria の電話は Tailscale の Android のアプリで tailnet に入る。
- Funnel を開けない訳: Funnel はインターネットの誰からも届き（https://tailscale.com/kb/1223/funnel 。待てるのは 443・8443・10000 番だけ）、API の書きはコードを動かす部署にタスクを渡す。トークンが漏れたときの害が、tailnet の中に閉じた場合より大きい。
- Funnel が要るのは、Muse のように相手のクラウドから届く必要が在る物だけ（5）。開けるかは持ち主に問う。

## 4. 電話への通知（ntfy）

### 何を知らせるか

| 出来事 | ntfy の優先度 |
|---|---|
| 持ち主の問いが開いた（P0） | 5 |
| 持ち主の問いが開いた（P1） | 4 |
| 持ち主の問いが開いた（P2） | 3 |
| タスクが失敗した | 4 |
| 持ち主の目標の下の結果報告 | 2 |
| API から来たタスクの結果報告 | 3 |

- 優先度は ntfy の 1〜5（`X-Priority`。https://docs.ntfy.sh/publish/ ）。P0〜P2 は 6 の重大度。
- ほかの結果報告（部署どうしの物）は知らせない。数が多く、電話が鳴りやまない。API から来たタスク（3 の「依頼元と返り先」）は、依頼元に会話が無く結果報告がほかに届かないので知らせる。2026-12-16 に、会話の外から CLI で出したタスク（`via` が `cli`）も同じ訳で知らせに足した（[外の依頼元の設計](2026-12-16-outside-requester-design.md) の 4）。

### 中身を流さない

ntfy には端から端までの暗号が無く、サーバーを持つ者は文を読める。公開の ntfy.sh は既定で誰でもトピックに書けて読め（「By default, the ntfy server is open for everyone」）、トピック名は「essentially a password」。文は既定で 12 時間サーバーに残る。https://docs.ntfy.sh/config/ ・ https://docs.ntfy.sh/publish/

このため、送る文は次の 3 つだけにする。

- 出来事の種類（「問い 2 件」「失敗」など）と、タスク番号の短い 6 字。
- タスクの題・問いの文・結果報告の本文は送らない。
- `Click` ヘッダーに、3 の Serve の口のページの URL（`https://<機械>.<tailnet>.ts.net/?id=<番号>`）。押すと tailnet の中でだけ中身が開く。今の `--board` のページは `?id=` を読まないので、9 の 1 で、そのタスクを開いて見せる形を足す。自前の ntfy のときだけ付ける（下の「サーバー」）。

ntfy の操作のボタン（Actions。最大 3 つ）には、ページを開く `view` だけを置く。ボタンから API を叩く `http` の操作は、トークンを ntfy の文に入れることになるので使わない（ntfy のサーバーと、トピックを読める者にトークンが見える）。問いへの答えは、ページか Memoria から API で行う。

### サーバー

自前の ntfy を Tailscale Serve の後ろに立てるのを既定にする。

- `auth-default-access` を `deny-all` にし、送る側の利用者にはトピックへの書きだけ、電話の利用者には読みだけを許す（https://docs.ntfy.sh/config/ ）。ntfy のアクセストークンは利用者の全部の権限を持つ（「Granular access tokens are on the roadmap」）ので、送る側と電話で利用者を分ける。
- Android の ntfy のアプリは自前のサーバーへ直につなぐので、Google や ntfy.sh を経ない。iOS は ntfy.sh の upstream を経るが、渡るのは「contains only the message ID」。持ち主の電話は Android。
- 自前のサーバーを立てない間は、ntfy.sh にランダムなトピック名で送ってもよい。そのときは `Click` も付けない（tailnet の名前が漏れる）。漏れても出来事の種類と番号の短い 6 字だけ。設定は `NTFY_BASE`（サーバーの URL）・トピック・送る側のトークンを、トークンの設定ファイルと同じ所に置く。

### 送る所

`--board` のサーバーの中で、射影が変わったときに差分（新しく開いた問い・新しく失敗したタスク・知らせる結果報告）を見て送る（6 の「足した後の口」）。`--deliver` や `--ask` の中では送らない。ネットワークが切れても、結果報告とタスクの書きは止めない。

- 今の見張り（`Snapshot.watch`）は、ページを開いている相手が居ない（`clients` が 0）と射影を作り直さず、印（`dirty`）を立てるだけ。通知が有効なら、相手の数に依らず作り直すように替える。重さは、ページを開いている間と同じ（ログの更新を 1 秒ごとに見て、作り直しは 2 秒に 1 度まで。`POLL`・`MIN_GAP`）。
- 送った物の控えを会社の外の 1 か所（`~/.local/state/works-dispatch/notify-sent.jsonl`。3 の予約と同じ所）に置き、サーバーを立て直しても同じ物を 2 度送らない。`--board` は 1 つで複数の会社を見る（`inboxes_from`）ので、会社ごとに控えを置くと、別の会社に立てた 2 つ目の `--board` が同じ問いを送ってしまう。送る前に控えのファイルの錠（今の `filex.lock`。`board` の `depends_on` に `filex` を足す）を取り、控えに無いことを錠の中で確かめてから送って書く。控えはタスクの状態でないので、ログには書かない。
- 控えのファイルが無いとき（初めて通知を有効にしたとき）だけ、その時に開いている物を送らずに控えへ入れる（過去の問いが一度に鳴らない）。控えが在れば、止まっていた間に開いた物も、立てたときの差分として送る。
- 送れなかった物は、次の差分の見張りでもう 1 度送る。3 回続けて送れなければ、そのサーバーへの送りを止め、ローカルの口の `/health` と `--board` のページに出す（Gas Town のスケジューラーが、派遣の失敗を数えて止める閾値 `maxDispatchFailures = 3` と同じ数。https://github.com/gastownhall/gastown/blob/main/docs/design/scheduler.md ）。
- 止めた後は 10 分ごとに 1 通だけ試し、通ったら控えに無い物を優先度の高い順（P0 から）に送る。5 件を超えるなら 1 通にまとめる（「問い 3 件・失敗 4 件」）。電話が続けて鳴らないため。

## 5. MCP サーバー

受け箱（タスクを足す・射影を読む口）を MCP のツールとして出す。ツールは 3 の道と 1 対 1 にする（`/api/v1/events` の SSE は除く。MCP のツールは 1 回呼んで 1 回返すので、流し続ける道は当たらない）。

| ツール | 当たる道 |
|---|---|
| `list_tasks` | GET `/api/v1/tasks` |
| `get_task` | GET `/api/v1/tasks/<番号>` |
| `list_questions` | GET `/api/v1/questions` |
| `ask` | POST `/api/v1/tasks` |
| `note` | POST `/api/v1/tasks/<番号>/notes` |
| `settle` | POST `/api/v1/questions/<問いの番号>/settle` |
| `claim`・`heartbeat`・`release` | POST `/api/v1/tasks/<番号>/claim` など（3 の「タスクを取る（claim）」） |

MCP の決まりの「Tasks」（長く掛かるツールの呼び出しを待つための仕組み。https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks ）には、この会社のタスクを載せない。こちらのタスクは部署が数時間かけて片付ける物で、ツールの 1 回の呼び出しの待ちではない。`ask` のツールは、番号を返してすぐ終わる。

### Claude Code と Codex: stdio

- `dispatch.py --mcp` で、標準入力と標準出力で JSON-RPC をやり取りする MCP サーバーを起動する。MCP の決まりは、クライアントにできるだけ stdio を使うよう求める（「Clients SHOULD support stdio whenever possible」。https://modelcontextprotocol.io/specification/2025-11-25/basic/transports ）。
- ネットワークを使わないので、トークンも Host の検査も要らない。stdio の資格情報は環境から取る決まり（「retrieve credentials from the environment」）に従い、どの会社の受信箱に書くかは打った場所（`git rev-parse` で見つかる会社）で決め、範囲は環境変数 `WORKS_DISPATCH_SCOPE`（`read` か `ask`。既定 `ask`）で決める。`owner` なら起動を断り、`settle` のツールは stdio では出さない。`read` なら、書くツール（`ask`・`note`・`claim`・`heartbeat`・`release`）も出さない（AI のツールが持ち主として問いを閉じない。3 の「認証」のとおり、これは防壁でなく取り違えを防ぐ物）。stdio から来たタスクの依頼元は、`--ask` と同じに打った会話から決める（MCP のクライアントの会話の中で動くので）。
- 受け口の層の関数を、同じプロセスの中で直に呼ぶ。HTTP を経ない。

### Muse: Streamable HTTP（後に回す）

Muse は Meta のクラウドから届く公開の口（公開 API か、ホスト型の MCP サーバー）を求める。tailnet の中の口には届かない。つなぐには 3 つが要る。

1. Funnel を開ける（3 の「外からの道」。持ち主に問う）。
2. Streamable HTTP の MCP（1 つのエンドポイントで POST と GET。`MCP-Session-Id`・`MCP-Protocol-Version` のヘッダー。`Origin` の検証は MUST で、外れは 403）。
3. 認可: HTTP の MCP は OAuth 2.1 に従い、保護されたリソースの情報（RFC 9728）を出すのが MUST。トークンの宛先（`aud`）も確かめる。Claude の側でも、自前の OAuth と動的な登録を足したカスタムのコネクターがつながらなかった報告が在る（https://github.com/anthropics/claude-ai-mcp/issues/227 ）。

作る量と公開の害が大きいので、1〜4 の後に回し、Funnel を開けると持ち主が決めてから作る。それまで Muse から依頼を入れる道は、持ち主が Memoria か Claude Code を経て入れる形のまま。

## 6. 重大度の段とフックの口

### 重大度

Gas Town の `gt escalate` の 3 段（「Severity levels: CRITICAL (P0), HIGH (P1), MEDIUM (P2).」。https://github.com/gastownhall/gastown ）を借りる。

- 結果報告の頭書きの `[[open]]` に `severity`（`P0`・`P1`・`P2`）を足す。書かなければ `P2`。持ち主の問い（担当者が `owner:choose`・`owner:confirm`）にだけ意味を持つ。
- 段の目安: P0 は部署が止まっていて答えまで進めない物。P1 は今日中に答えが要る物。P2 はそれ以外。
- 段で変わるのは、4 の通知の優先度と、`--board` の持ち主の問いの並び順（P0 が上）だけ。
- Gas Town は重大度で上げ先を替える（「Escalations route through Deacon -> Mayor -> Overseer based on severity.」）。ここでは上げ先は今の担当者の決まり（部署 → 窓口 → 司令塔 → 持ち主）のまま変えない。上げ先は担当者が既に決めていて、重大度で替えると同じ問いの持ち主が 2 通りになる。
- ログまで運ぶ: 今の結果報告の行の `holders`（`nodes/deliver.py` の `holders_of`）は各要素に `holder`・`ask`・`of` しか持たず、受信箱に置く要約の本文（`render_open`）も重大度を書かない。`holders_of` の各要素に `severity` を足し、`ledger.schema.json` の `holders` の要素にも足す。`render_open` は持ち主の問いの行に段を書き添える。
- 読む側の返す形も替える: `taskcore/questions.py`（`_owner_rows`・`groups`・`questions`）と `board.owner_questions_of` は今 `(choose か confirm, 問い)` だけを返すので、段を足す。`/data` と `/api/v1/questions` は問いごとに `severity` を返す。`severity` の無い古い行は `P2` と読む。写しと元を束ねた問い（不変の条件 6）は、束の中の一番重い段を束の段にする。
- 足すのはフィールドだけなので版を上げない。結果報告の検査（`deliver_check`）に、`P0`〜`P2` 以外の字を断る検査を足す。

### フックの口

Taskwarrior のフックの形（https://taskwarrior.org/docs/hooks/ ）は、足す前（`on-add`。保存の前に受ける・断る・変える。0 以外で終わると止まる）と、終わった後（`on-exit`。変えられない）の 2 種類を持つ。

- **足した後の口は借りる**。4 の通知をここに載せる。ログの射影の差分を受けて動き、ログを書き換えない。今は中の関数（通知）だけを載せ、外の実行ファイルを差す設定は作らない。足したくなったら、同じ差分を標準入力に JSON で渡す形にする。
- **足す前の口は今は作らない**。足す前の検査は `orders.ask` が既に持ち（領域・目標の結び忘れなど）、外から来た依頼の扱いはトークンの範囲（3）で分ける。足す前に行を「変える」口は、不変の条件を通った後の行を書き換えられるので、作らない。

## 7. 同期

足し 1891c1 で向きが変わった。サーバーだけが正本を持つ形でなく、サーバー・Memoria・Muse のどこからでもタスクを取って更新し、同期で揃える形にする。このセクションは、同期の作りの調べ（my_notes のタスク 20261206-073246-3913d8。結果報告は my_notes の受信箱の `20261206-104331-af11d2-deliver.md`）の結果で書いた（タスク 368ed2）。

結論: 正本はサーバーのログ 1 本にする。どこからでも読めて書けるが、書きが成り立つ（ログに行が載る）のはサーバーに届いたときだけ。Memoria は届くまで書きを送り待ちの列に貯めておける。タスクを取る操作だけは貯めず、届かないと始められない。

### 持ち主の言葉との合わせ方

- 「どこからでも取れる・更新できる」: サーバー（本社の機械の部署と CLI）・Memoria・Muse のどれからも、同じ入口（3 の値を返す入口と受け口の層）で、タスクを足す・足しを書く・問いを閉じる・取るができる。
- 「てことでmemoriaはオンライン限定になるな」「連携したらオンライン限定かな」: 操作が成り立つのは、サーバーに届いたときだけにする。Memoria はつながらない間も、読む・足す・答えるをローカルでできるが、書きは「送り待ち」で、まだ成り立っていない。取る操作は送り待ちにしない（下の「操作ごとの線」）。この線は、このセクションを頼んだタスク 368ed2 の文が、持ち主の言葉との合わせ方を仕組みが決めると任せ、例に挙げた線（読む・足す・答えるは端末で貯めて後で送れる。取るはサーバーに届いたときだけ）に合わせた。オンライン限定を操作の成り立ちに当て、つながらない間のローカルの操作までは止めない。
- Muse は記録を持たない: Muse は Meta のクラウドから呼ぶ AI で、写しや送り待ちの列を置く端末が無い。呼んだときに成り立つだけなので、いつもオンライン限定。

### 正本の置き場

- **サーバー**: 本社の機械の、会社ごとのログ（`log.jsonl`）を正本にする。行を書くのは、いつもサーバーの入口（10 の「ログに直に書く道を作らない」）。
- **Memoria**: 射影の写し（最後に読んだ GET の答え）と、送り待ちの列を持つ。ログは持たない。
- 端末ごとにログを持たせて重ねる形（このセクションの前の版〔commit 8134e37b の時点。git の履歴で見る〕が見込みに挙げていた「場所ごとのログを番号で重ねる」）は採らない。訳は 3 つ。
  - 取る操作の「1 者だけ」は、重ねて揃う（収束する）だけでは作れない。一意性の制約は、コミットの前にほかの更新を止めるか断る必要が在り、自動の収束はその問題の全部を解かない（「uniqueness constraints, where one update has to block, validate, or reject another before commit. Automatic convergence isn't the whole problem there」。https://redis.io/blog/how-crdts-power-active-active-database-replication/ ）。決める者が 1 か所に要る。
  - タスク管理の同期の実例も、順を 1 か所で決める。Taskwarrior 3 の同期の仕組み TaskChampion のサーバーは、版を 1 本の列に保つため、親の版がサーバーの最新と一致したときだけ受ける（「the server will only accept a proposed version from a replica if its parent version matches the latest version on the server」。https://docs.rs/crate/taskchampion/3.1.0/source/docs/src/sync-model.md ）。Todoist は、前の同期で受けた `sync_token` を送ると、サーバーが変わった物だけを返す（https://developer.todoist.com/sync/v9 ）。
  - 今の作りの事実: タスクを足すときの検査（領域・目標の結び忘れ・閉じたタスクへの足し）と取る操作の錠（3）は、サーバーの入口の中に在る。端末で書いた行を後で重ねると、その行はこの検査と錠を通らない。
- 前の版のこのセクションが挙げた「場所ごとに取りを許し、Beads の `leases.granted_node` のように与えた場所を行に残す」案も採らない。上の 1 つ目の訳のとおり、場所ごとに与えると同じタスクを二か所で取れてしまう。

### 操作ごとの線

| 操作 | つながらない間 | 成り立つとき |
|---|---|---|
| 読む（木・1 件・問い） | 写しを読む | — |
| タスクを足す | 送り待ちに貯める | 届いて検査が通った |
| 足しを書く | 送り待ちに貯める | 届いて検査が通った |
| 問いを閉じる | 送り待ちに貯める | 届いた |
| 取る・延ばす・外す | できない | 届いた（その場で答える） |

- 写しは古いことが在る。Memoria は写しを読んだ時刻を画面に出す。
- 送り待ちの操作は、画面で「送り待ち」と出し、成り立った物と分ける。
- 送り待ちの列は、アプリを閉じても消えない所（端末の保存域）に置く。Todoist は、同期が済む前にアプリを閉じる・ログアウトする・ローカルのデータを消すと、オフラインの変更を消す（「Don’t close Todoist, shut down your computer, log out, or clear local data before your offline changes have finished syncing, because those changes are deleted.」。https://www.todoist.com/help/articles/205144561-Can-I-use-Todoist-offline- ）。
- 取る操作を貯めない訳: 取れたかどうかは、届いたときの lease で決まる（3 の「入口の答え」）。貯めて後で送ると、端末は取れたつもりで手を動かし、届いたときに 409 `held` になりうる。
- 取りの期限はサーバーの時計だけで決まる。`claim` の行を書くのはサーバーの入口だけなので、`at` と `lease_expires_at` はサーバーの時計の値。端末は自分の時計と比べず、API の答え（切れていれば `lease: null`）を使う。前の版のこのセクションの心配（場所の時計がずれると期限の切れ目がずれる）は、これで起きない。

### 再送と冪等

- 送り待ちの操作は、貯めたときに番号を付け、送り直しでも同じ番号で送る。オフラインの操作の再送には、操作ごとに安定した識別子が要り、時刻や列の位置だけでは足りない（「Each logical action needs a stable identity of its own. Not just a timestamp. Not just array position.」）。冪等でないと、再送で記録が重なり、副作用が繰り返される（「Without idempotency, replay can cause: duplicate records, duplicate payments, repeated side effects」）。どちらも https://dev.to/crisiscoresystems/offline-queue-replay-and-idempotency-in-offline-first-pwas-3hpg 。
  - タスクを足す: 本文の `id`（タスク番号。3 の「不変の条件との当たり」）。端末で作る。
  - 足しを書く: 本文に任意の `id`（足しの番号。`deliver.new_id` と同じ形）を足し、タスクを足すときと同じ予約のファイル（3。`api-requests/<番号>.json`）で、同じ番号の 2 度目を 1 つにする。今の `--note` は足しの番号を入口の中で作る（`says.note` の `note_id`）ので、値を返す入口に、外から番号を渡す引数を足す。
    - 足しには起動の結果を予約に書き足す段が無いので、予約を作ってから行を足すまでの間にプロセスが落ちると、再送が 1 度目の答えを返すだけで行が載らない。そこで足しの受け付けは全体を、予約と同じ名前の錠（`api-requests/<番号>.lock`。今の `filex.lock`）の中で行う。予約が在っても結果が書かれていなければ、錠の中でログに同じ足しの番号の行が在るかを見て、無ければ足してから結果を書く。
    - 足しの番号で `GET /api/v1/tasks/<番号>` を引いても、足しの予約は返さない（404）。予約を引くのはタスクの番号のときだけ。
    - 宛先のタスクの番号に予約が在り、まだ `starting`（起動の途中で、ログに `ask` の行が無い。3 の「応答は起動を待たない」）なら、足しは 404 でなく 503 と `Retry-After` で答える。端末で足したタスクへの足しを、タスクを足した直後に送っても捨てられない。起動の途中でプロセスが落ちて `starting` が残り続け、列の先頭で 503 が続くのを防ぐため、予約に起動を回すプロセスの pid を書き、`starting` の予約を読んだときにその pid が居なければ、その予約を `failed` に書き直す（足しは 3 の閉じたタスクへの足しと同じに断られ、列から外れる）。
    - 宛先のタスクの番号の予約が、同じ中身の動いているタスクへ寄せた物（3 の `held`）なら、足しは寄せた先のタスクに足す。`GET` が寄せた先を返すのと同じ読み方にする。
  - 問いを閉じる: 番号を足さない。閉じ直しは「もう閉じている」と答えるだけで行を足さない（3）ので、送り直しても行が増えない。
- 答えの扱い: 3 の予約は、同じ番号の 2 度目に 1 度目の答えをそのまま返す。そこで端末は、答えで次のように分ける。
  - 列から外す: 2xx と、中身で断られた 4xx（400・404・409・413・415・422）。4xx は止めた訳を持ち主に見せる。問いの閉じ直しは 200（`already: true`。3 の「不変の条件との当たり」）なので、誤りに見せない。
  - 列に残して後で送る: 中身でなく、つなぎ方や時機で断られた物（401 トークンの外れ・403 範囲の外か Serve の口の Host・許可リストの外れ・408・429）。設定を直すか時間を置いてから、同じ番号で送る。
  - 同じ番号で送り直す: 答えが返らなかった物（つながらない）と 5xx（足しの 503 を含む）。
  - この分け方は 3 の予約の決まりと HTTP の状態の意味から導いた。調べでは、オフラインから戻ったときの 409 の扱いの原典が確からしい止まりで（下の「試すまで分からない事」）、それには拠らない。
- 列は貯めた順に 1 件ずつ送る。同じ端末で足したタスクへの足しは、タスクを足す操作より後に届く。
- 貯めた間に変わった物（ほかの所で閉じたタスク・閉じた問い）への再送は、入口の決まりで答える。閉じたタスクへの足しは断られ、閉じた問いの閉じ直しは「もう閉じている」。端末の側で合わせる決まりは持たない。

### 時刻と順

- ログの順は、サーバーの入口が行を足した順。行の `at` はサーバーの入口が書く時刻で、端末の時計の時刻は行に入れない。射影は順に依らない（不変の条件 1）。
- 時計の後勝ち（同じ値を上書きし合ったとき、時刻の新しい方を残す。LWW）は使わない。Jepsen の Riak の試験では、LWW の設定（lww-sloppy-quorum）で、分断の無い健全なクラスターでも、確認を返した書き込みの約 7 割を失った（「Riak lost 71% of acknowledged writes on a fully-connected, healthy cluster.」。https://www.aphyr.com/posts/285-jepsen-riak ）。そもそも端末から来る操作（足す・足しを書く・閉じる）に、同じ値を上書きし合う物は無い。閉じた物は閉じたまま（不変の条件 2）。
- 端末の時計をそろえる仕組み（壁時計に論理の数を組み合わせた時計 HLC〔Hybrid Logical Clock〕など）も入れない。行を書くのはサーバーだけなので要らない。

### 古い取り手を弾く番号（`fence`）

- 取りの lease に、タスクごとに 1 ずつ増える番号 `fence`（フェンシングトークン）を付ける。`acquire` で新しく取れたとき、入口が錠の中で、そのタスクの今までの `claim` の行の `fence` の最大に 1 を足して行に書き、答えで返す（初めては 1）。`renew` と `release` は本文に `fence` が要り、今の lease の `fence` と違えば 409 `stale` で断る（3 の「入口の答え」）。
- 防ぐ場面: 同じ取り手の名前で、前の lease が切れた後に取り直した物に、古い側（止まっていた処理や、遅れて届いた送り直し）の延ばし・外しが当たる場面。名前を比べるだけでは分けられない。
- 原典の形: フェンシングトークンを使う資源の側は、処理した一番大きいトークンを覚え、それより小さいトークンの書きを断る（「The resource server records the highest token it has processed; it rejects any write whose token is lower than this high-water mark.」。https://alivedise.github.io/backend-engineering-essentials/distributed-systems/fencing-tokens ）。ここでは「一番大きいトークン」を、ログから出る今の lease の `fence` に置き換え、それと等しくなければ断る。番号を出すのも確かめるのも同じ入口の錠の中なので、今の lease の番号が一番大きい番号に当たり、等しいかを見れば足りる。
- 効く範囲: 番号を確かめるのは、ログに `claim` の行を足す入口だけ。取り手が lease の外でする作業（commit・push・結果報告）は番号を確かめないので、古い取り手のその作業は止まらない。資源の側がトークンを確かめられないなら、その錠はよくて効率のための錠にとどまる（「If your storage layer cannot check fencing tokens, you do not have a safe distributed lock. You have an efficiency lock at best.」。https://hackernoon.com/building-distributed-leases-with-consensus-heartbeats-and-fencing-tokens ）。取る操作が守るのは「同じタスクを二重に始めない」までで、効率のための錠と読む。効率のための錠なら、多数決の錠のような重い仕組みは要らない（Kleppmann「if you are using locks merely for efficiency purposes, it is unnecessary to incur the cost and complexity of Redlock, running 5 Redis servers and checking for a majority to acquire your lock」。https://pages.cs.wisc.edu/~remzi/Classes/739/Papers/leases-redis-problem.pdf ）。
- 番号を出すのはサーバーの入口だけにする。同じ会社のサーバーを 2 台の機械で立てると、錠（3。機械ごとの `XDG_STATE_HOME` の下のファイル）と番号が 2 本に割れるので、サーバーは本社の clone の在る 1 台だけにする。

### 同期の口

- 新しい道は作らず、3 の API をそのまま同期の口にする。送るのは POST、揃えるのは GET（射影の全体）、変わったことを知るのは `/api/v1/events`（SSE）。
- 差分だけを返す形（Todoist の `sync_token`）は今は作らず、射影の全体を読む。TaskChampion は、新しい端末が初めから全部の版を落とす手間をスナップショットで避けている（https://docs.rs/crate/taskchampion/3.1.0/source/docs/src/snapshots.md ）。こちらの GET の答えは、行でなく射影なので、初めから同じ形になっている。大きさが困るようになったら、`since` を足す。
- git の push・pull でログを揃える形は採らない。ログに直に書く道になり（10）、入口の検査と錠を通らない。

### 試すまで分からない事

- Memoria・Muse・サーバーが、それぞれ実際にタスクを取れるか。持ち主の環境で試すまで分からない。Memoria は tailnet に入って Serve の口（3）に届くか、Muse は Funnel を開けると決めた後（5）に届くか。
- 調べで決まりきらなかった物は、この設計の決め手に使っていない。確からしい止まりの物（Yjs・HLC・Automerge の振る舞いと、オフライン復帰の 409 の扱い）と、引用が取れなかった物（Super Productivity・Things Cloud・Beads の衝突の解き方と、Todoist・Things Cloud がオフラインから戻った更新をどう取り込むか）。

## 8. 分けられる形（OSS の線引き）

分けるか・名前・ライセンスは、この設計の後に持ち主に問う。設計は、分けるとしたらどこで切るかだけを決める。

- **分けられる側**: 芯（`taskcore/`）・受け口の層（`api_core.py`）・HTTP の道・MCP の stdio・ntfy の通知・トークン・タスクを取る操作（3。答えを決める `taskcore/claim.py` と、錠と書きを持つ受け口の層の入口。書く先の受信箱だけを下の差し替えの関数 `inbox_for` で引く）。どれも、会社の形を知らずに「ログを読む・入口の関数を呼ぶ」だけで動く形にする。
- **会社の形の側**: 部署・herdr・アカウントの選び方・`company.toml`・待ち受け・`--land`。`orders.ask` の中の、宛先の部署を起動する所もここ。
- 受け口の層は流れの入口を直に import せず、`ask(req) -> 結果`・`note(req) -> 結果`・`settle(req) -> 結果` の 3 つの関数と、タスク番号から受けた会社と頼んだ会社の受信箱を引く `inbox_for(番号) -> (受けた会社の受信箱, 頼んだ会社の受信箱)` を受け取って呼ぶ（`req` は 3 の本文の辞書に、トークンの名前・`via`・`id` を足した物。結果は番号・止めた訳・注記）。works-dispatch はその 3 つに「値を返す入口」（頭の用語と 3 の「書きの副作用」）を、`inbox_for` に会社の形から受信箱を引く関数を渡す。分けたときは、この 4 つを差し替えれば会社の形の無い使い方ができる。
- 芯の設計の 7 は「別のプラグインやリポジトリに分けない」と決めている（プラグインの間で import すると、配った先で相手の版を探すことになる）。分けると決めたら、その決めを直す。分けないなら、この線引きは works-dispatch の中のモジュールの境界（`tach.toml`）として残る。

## 9. 作る順

司令塔の見立て（「まず ntfy で結果報告と問いを知らせるだけでも効き目が大きい」）に合わせ、通知を先にする。

1. **重大度と通知**: `[[open]]` の `severity`、`--board` の中の通知（見張りの替え・systemd のユーザーのサービス）、送った物の控え、ntfy の設定、ページの `?id=`。API が無くても、ページの URL を Click に入れれば効く（ページを電話で開くには、Serve の口〔8791 番〕と、その口の Host の検査・`Tailscale-User-Login` の許可リストまでを、この段で先に作る）。着手の条件: Serve が中継のときに渡す Host を実機で確かめ、`serve_host` の値を決めてから（3 の「認証」）。
2. **API**: 値を返す入口（`orders`・`says`・`board` の替え。`says` には外から足しの番号を渡す引数〔7 の「再送と冪等」〕も）、受け口の層、`/api/v1/` の読みと書き、タスクを取る操作（`claim` の行・錠・`--claim`・`--heartbeat`・`--release`・射影の `lease`・`fence`）、トークンのコマンド、`ledger.schema.json` のフィールドと `claim` の行の足し。Tailscale Serve の後ろに置く手順を README に書く。
3. **MCP の stdio**: `--mcp`。Claude Code と Codex の設定の例を README に書く。作ったときの決めは 13（タスク c33187）。
4. **同期**: サーバーの側の足し（足しの番号・`fence`）は 2 に入れたので、残るのは Memoria の側の写しと送り待ちの列（7）。Memoria の作り込みと一緒に、Memoria の側のタスクにする。
5. **Muse**: Funnel を開けると持ち主が決めてから。Streamable HTTP と OAuth 2.1。

部署を立てるときに取る操作を使う所（同じタスクに部署の会話を 2 本立てない。期限の延ばしは待ち受けが打つ）は、会社の形の側の別のタスクにする。タスク 20261206-074820-265241（arsenal で会話 2 本が同じタスクを取り合った件の、実行側の直し）の続きに当たる。

Memoria の側の作り込みは 2 の後（司令塔の見立て「Memoria の作り込みは API が固まってから」）。

## 10. しないこと

- Funnel を今は開けない（3）。
- API に目標の操作（`--by-owner` の要る物）を出さない（3）。
- ntfy に中身（題・問いの文・本文）とトークンを載せない（4）。
- ログに直に書く道を作らない。書きはいつも CLI と同じ入口の関数（3）。
- 行の種類は `claim` の 1 つだけ足し、ほかは増やさない。ほかに足すのはフィールド（`via`・`severity`・`settled` の行の `from` の `name`・`ask` の行の `assignee`・`claim` の行の `fence`）だけ（3・6・7）。
- 取る操作に、部署・herdr・Claude Code の語を入れない（3）。
- MCP の SDK などの依存を入れない（2）。
- 足す前に行を変えるフックを作らない（6）。
- ログの保存先を替えない（芯の設計の 10）。
- 端末にログを持たせて重ねない。正本はサーバーのログ 1 本（7）。
- 取る操作を端末で貯めない・端末で与えない（7）。
- 時計の後勝ち（LWW）や端末の時計をそろえる仕組み（HLC など）で揃えない（7）。
- git の push・pull でログを揃えない（7）。

## 11. 作ったときの決め（タスク 2284f6）

9 の 1（重大度と通知）と 2（API）を作ったときに、この設計から替えた所と、決めた所。使い方は [docs/api.md](../api.md)。

- **値を返す入口は、CLI を別の処理として打つ形にした**。`orders`・`says`・`board` を辞書を受ける形に書き替えず、受け口の層に渡す 3 つの関数
  （`apicmds.api_entries` の中の入口で、`--ask`・`--note`・`--settle` に 1 つずつ対応する）が、`dispatch.py --ask`・`--note`・`--settle` を、
  隠しの引数 `--id`（外から来た番号）・`--via`（どの口から来たか。`api` か `mcp`）・`--result`（番号などの値を JSON で書くファイル）を付けて打つ。
  `orders`・`says`・`board` は、それぞれ `--ask`・`--note`・`--settle` の処理を持つ `dispatch/` の下のモジュール。2 段の検査は、1 段目に `--dry-run`（止める条件だけを調べる）を打ち、
  通れば 2 段目として本番の起動を裏のスレッドで打つ。訳は 3 つ。
  - 止める条件が CLI と字のとおり同じになる（3 の「値を返す入口」の目的）。
  - `orders._ask` は結果を print で返す 300 行余りの手続きで、部署を立てる道は標準出力を `redirect_stdout` で拾う。`--board` のスレッドの中で
    呼ぶと、同じ時に動くほかの要求と出力を拾い合う。
  - 部署（タスク 1 つごとの会話と worktree）を立てる途中で落ちても、`--board` の処理を巻き込まない。
  - 渡す環境から会話の id（`CLAUDE_CODE_SESSION_ID`）を外す。`--board` を会話の中から立てても、API から来たタスクの依頼元はトークンの名前になる。
  - 費用: 要求ごとに Python を 1 つ起動する（1 秒ほどかかる見込みで、実測はしていない）。電話からの書きは持ち主の手で打つ数なので足りる。
- **API から来たタスクは親を持たない**。`--board` を立てた本社（会社の代表の clone）が受けているタスク（窓口の会話のタスク）の子にしない。ルートのタスク（親の無いタスク）として、
  `--ask` の検査が、領域（`--area`）か目標（`--under`・`--single`）の付け忘れを CLI と同じ基準で止める（領域・目標の意味は docs/api.md の「タスクを足す」）。
- **期限を足さない**。値を返す入口は、CLI を手で打つのと同じに終わるまで待つ。途中で打ち切ると、ログに半端な行が残るか二重に打たれる余地が出るため（根拠の続きは docs/internals.md の D5）。
- **Serve の口（8791 番）と `serve_host` は作っていない**。着手の条件（Serve が中継のときに渡す Host を実機で確かめる）を、このタスクを
  回した機械で満たせなかった（Tailscale が入っていない）。確かめが済むまで、通知の `Click` は設定の `click_base` を書いたときだけ付け、既定は付けない。
  API はローカルの口だけで出す。重大度・通知・API の残りは、Serve の口に依らないので先に作った。
  見込み: Tailscale の main のソースでは、Serve の中継（`ipn/ipnlocal/serve.go` の `reverseProxy.ServeHTTP`）は、TCP の先へは届いた Host をそのまま
  渡し（`r.Out.Host = r.In.Host`）、Unix のソケットの先へだけ書き換える（https://github.com/tailscale/tailscale/blob/main/ipn/ipnlocal/serve.go ）。
  なので `serve_host` の既定は `<機械>.<tailnet>.ts.net` になる見込み。ソースは版で替わりうるので、決めるのは [docs/api.md](../api.md) の
  「Serve の確かめ」の手順で実機を見てから。
- **取る操作の比べる時刻**: 入口の答えは、今の時刻でなく、入口が行に書く `at`（今の時刻とそのタスクの最後の `claim` の行の `at` の大きい方）で
  lease が期限内かを比べる。射影（ログから毎回組み直す今の状態）は行をその `at` で読むので、時計が戻ったときも入口の答えと射影がずれない。
- **取る操作の並べ方に 5 つ目を足した**: `(fence, op の順, at, claimant, lease_expires_at)`（`fence` は取るたびに 1 増える番号、`op` は行の種類〔acquire・renew・release〕、`claimant` は取り手）。同じ取り手が同じ `at` で `renew` を 2 度書いたとき
  （時計が戻って `at` をそろえた場合）も、行の集まりから 1 つに決まる。
- **重大度の札は ASCII**: 受信箱の要約の本文では、持ち主の問い（担当者が `owner:choose`・`owner:confirm` の行）に `[severity: P0]` と書く。例 `- 止まる [severity: P0] 担当者: 持ち主（価値で選ぶ）`。札は「担当者:」のフィールドの前で、担当者は行の末尾のまま。日本語の
  札にすると、機械が読む値を日本語の字で比べることになる（docs/standards/machine-readable-values.md の決まり 3）。
- **通知の送りに待ちの上限（10 秒）を足した**。D5 は期限を足さない決まりだが、届かない ntfy のサーバーを OS の時間切れまで待つと、見張りの糸と
  控えの錠が止まる。使用率を確かめる問い合わせ（`limits.fetch`）と同じ狭い例外として、設計 [2026-10-14-catchup-dispatch-design.md](2026-10-14-catchup-dispatch-design.md) の D5 に足した。
- **ntfy へは JSON で送る**（https://docs.ntfy.sh/publish/#publish-as-json ）。日本語の題を `Title` のヘッダーに載せると、HTTP のヘッダーの字（latin-1）の
  外なので送れない。`priority`・`title`・`click`・`actions` に 4 の値を入れる。
- **送れない物の送り直しは時刻でも回す**: 止める前は 60 秒ごと、止めた後は 10 分ごとに 1 通。ログが静かな間は差分が出ず、4 の「次の差分で送り直す」
  だけでは送り直しが起きないため。5 件を超えたら 1 通にまとめる決まりは、止めた後に限らず、立てたときの差分にも効かせる。
- **送りを止めたことは `/health` にだけ出す**。`--board` のページに出すのは後のタスクにする。
- **`Click` の `?id=` は短い 6 字**（送る番号は短い 6 字だけ、の決まり）。ページの `?id=` は短い 6 字も受ける。

## 12. 部署がタスクを取る（タスク f0e56a）

先に語を決める（このセクションの読み方）。
- **部署**: works-dispatch がタスクごとに立てる、作業場（git の worktree。clone の中のブランチ 1 本）と、そこで動く Claude Code の会話の組。
- **取る（claim）・期限（lease）・`fence`**: 3 と 7 で決めた物。タスクを 1 者だけが期限つきで受け持つ印を付けるのが「取る」、その期限つきの受け持ちが lease、lease ごとに 1 ずつ増え、延ばす・外すときに添えて古い取り手の操作を弾く番号が `fence`。期限が切れた lease は誰も持っていない扱いで、ほかの者がそのまま取れる。
- **待ち受け**: 部署ごとに裏で動く常駐の処理（`dispatch/wake_hook.py`）。順番待ち（その部署に頼まれて、まだ渡していないタスクの列）の先頭を、部署の手が空いたときに会話へ渡す。会話が使うプロンプトのキャッシュ（保つ時間に限りがある）が切れる少し前に、生きていることを知らせる短い文（keepalive）も会話へ送る。
- **`HOLD`**: 待ち受けの「今は渡さない。間を置いて見直す」という答え。
- **ログ**: タスクの依頼・結果報告などを 1 行ずつ足していく、受信箱の台帳ファイル。タスクの現在の状態は、ここから組み立てる（射影。3 と 7）。

3 の「タスクを取る（claim）」を、部署を立てる道とタスクを部署に渡す道で使う。同じタスクに会話を 2 本立てる起動を、起動の前に機械で止める
（2026-12-06、my_notes のタスク 265241 と b03c1d の件で、同じタスクを裏の会話 2 本が並べて進めた）。部署の側の作りは `dispatch/taskclaim.py`。

- **取り手の名前は部署の clone とブランチから決める**: `local/dept-<ブランチ名を小文字の `[a-z0-9._-]` に直した物（40 字まで）>-<clone の場所とブランチ名をつなげた字の SHA-256 の頭 8 字（16 進）>`。3 の「取り手の名前」が
  「部署の会話が使うときに何を `claimant` に渡すかは会社の形の側で決める」とした物。会話の id にしないのは、起動の前（会話がまだ無い）に取るため。
  同じ部署の起動し直し（`--move`・確認の画面で止まった起動の後に始まった会話）は同じ名前なので通る。同じ作業場の 2 本目の会話は取りでは
  止まらず、今までどおり会話の始まりのフック（`roleseat.take_seat`）と、`--task` の「同じ名前の会話がもう開いている」の検査が止める。
- **取る所は 3 つ**。どれも部署の属性を書く前に取り、ほかの部署が生きた lease を持てば渡さない。
  1. `--ask` が部署を新しく立てる道（`orders._ask`）: 頼み直し（`--take <番号> --ask <宛先>`）のタスクはログに在るので、立てる前に取り、
     ほかの部署が持てば止める。新しく振る番号はまだログに無く取れない（取りの入口は 404 を返す）ので、部署を立てた後に取る。立てられなかったら外す。
  2. 待ち受けが順番待ちの次を渡す道（`wake_check.checker`）: ほかの部署が持てば、その件を順番待ちの同じ場所に戻して待ち（`HOLD`）、
     訳をタスクごとに 1 度だけログの `held` の行（「渡せずに止めた」記録）に残す。lease が切れるかタスクが閉じれば渡す。
  3. 部署が順番待ちから自分で取る `--take <番号>`: ほかの部署が持てば止める。
- **取らずに渡す場合**: タスクがログに無い・閉じている・割り当て（`assignee`。そのタスクを取れる者を 1 者に決める印。7）がほかの取り手・ブランチが分からない・錠やログを読めない。
  取りの仕組みの外れで、タスクを渡すのを止めない（今までの振る舞いに戻るだけ）。
- **期限は 3600 秒（上限。3 の期限の長さの 60〜3600 の最大）**、部署の属性 `company.claim`（JSON `{"ask", "claimant", "fence", "until"}`。`ask` はタスク番号、`claimant` は取り手の全体の名前、`fence` はその lease の番号、`until` は期限の時刻）に控える。
  延ばすのは、部署の会話のターンの終わりに走る Stop のフック（`stops.stop_hook` が呼ぶ `keep_claim`）。期限まで半分（1800 秒）を切っていれば延ばし、
  もう切れていれば取り直す。半分の手前では何もしない（ターンのたびにログを読む費用を避ける）。ほかの部署に取られていれば控えを消し、
  持ち主に `systemMessage` で知らせる。
- **手の空いた部署の延ばし方**: 会話が何も打たない間は Stop のフックが走らないので、そのままでは lease が切れる。そこで、待ち受けが
  プロンプトのキャッシュの期限が切れる少し前に keepalive の文を会話へ送る。これで短いターンが 1 つ始まり、その終わりの Stop のフックが上の延ばしを行う。
  つまり「そのターン」は、待ち受けの keepalive が始めるターンのこと。keepalive を送らない部署（役か受け持ちに `rent_or_buy = false` を書いた部署や窓口など、
  待ち受けが keepalive を送らないと決めた物）は、会話が自分で動く間しか延びない。
- **外す行は書かない**: タスクを閉じる終わり方（結果報告・回した・中止）でタスクが閉じると、射影は閉じたタスクに lease を持たせない（3 の「状態を変えない」）。
  外す行を足さなくても、次の取りは通る。
- **待つ間の遅れ**: 待ち受けは順番待ちの先頭から渡すので、先頭のタスクをほかの部署が持つ間は、同じ部署の後ろのタスクも渡らない（長くて
  lease の期限の 1 時間）。取り直すのは 60 秒ごと（`wake_handoff.CLAIM_RETRY`。取るたびにログを読み直すため）。
  取り手の部署が落ちたかを仕組みで見分けることはしない。lease の期限が切れるのを待つか、人（または段取りの部署）が落ちたと判断して外す。
  外すときは、止めた訳の `held` の行（待ち受けが残す。`taskclaim.py` が組む文）に、そのまま打てる形で
  `--release <番号> --claimant <取り手> --fence <番号>` が載るので、それを写して打つ（`<番号>` のうち `--fence` の値は、持っている lease の `fence`。
  取り手の部署の `company.claim` にも同じ値が在る）。`--ask` の部署が立った後に落ち、別のブランチの名前で
  立て直す（既定のブランチ名がぶつかって次の候補になったなど）ときも同じ。
- **効く範囲**: 1 時間より長いターン（Stop の無い間）と、keepalive を送らない部署では lease が切れうる。切れた間は、ほかの部署の取りが通る。
  7 の「効く範囲」のとおり効率のための錠で、二重の起動を減らすのが役目。延ばすのをツールの使うたび（PostToolUse）に足す案は、
  ツールを使うたびに Python を起動する費用に見合わないので採らない。期限を 3600 秒にしたのは、ターンの終わりの延ばしだけで足りる長さの上限だから
  （短いと、長い作業のターンの途中で切れる）。

## 13. MCP の stdio を作ったときの決め（タスク c33187）

9 の 3 を作ったときに、5 の「Claude Code と Codex: stdio」から足した所と決めた所。コードは `dispatch/mcp_stdio.py`、使い方は [docs/api.md](../api.md) の「MCP の stdio」。

- **会社を決める場所**: 5 は「打った場所（`git rev-parse` で見つかる会社）」とした。Claude Code は stdio のサーバーを起動するとき、プロジェクトのルートを
  環境変数 `CLAUDE_PROJECT_DIR` で渡し、起動する場所（cwd）は文書に決まりが無い（https://code.claude.com/docs/en/mcp ）。そこで `CLAUDE_PROJECT_DIR` が
  在ればそれを、無ければ起動された場所を使う。Codex は設定の `cwd` で場所を渡す（https://developers.openai.com/codex/mcp ）。
- **依頼元**: 5 のとおり、`ask`・`note` は CLI の `--ask`・`--note` を、サーバーを起動した会話から打ったのと同じにする。11 の値を返す入口
  （`apicmds.api_entries`）に `mcp` の形を足し、API の形と違って会話の id（`CLAUDE_CODE_SESSION_ID`）を外さず、`--from-name` を付けない。
  会話は、その会話の印（id・herdr の窓）が環境に在れば決まり、無ければ CLI と同じ「依頼元が分からない」の注記になる。行の `via` は `mcp`。
  実機で確かめた（2026-12-07、Claude Code 2.1.337。環境を書き出すだけの MCP のサーバーを `claude -p --mcp-config` で 1 度起動した）: Claude Code は
  stdio のサーバーに、その会話の id（`CLAUDE_CODE_SESSION_ID`。会話の `session_id` と同じ値）・`CLAUDE_PROJECT_DIR`・herdr の窓の印（`HERDR_PANE_ID` など。
  会話が herdr の中で動くとき）を渡し、起動する場所はプロジェクトのルートだった。なので Claude Code から呼ぶ `ask` の依頼元は、呼んだ会話に決まる。
- **受け口の層は API と同じ物を使う**: 同じ番号の 2 度目を 1 つにする予約と、検査を待って起動を裏で回す 2 段（3）も、`--board` と同じに効く。
  予約の置き場は会社の外の 1 か所なので、`--board` と stdio のサーバーが同じ番号を受けても割れない（3 の「不変の条件との当たり」）。
  起動を回す糸は daemon にしない。クライアントが標準入力を閉じても、回している起動を終えてからサーバーが終わる（途中で止めると、予約が `starting` のまま
  残り、後で `failed` に倒れる）。クライアントがサーバーを強く止めた（SIGKILL など）ときは、この限りでない。
- **答えの形**: ツールの答えは、API の答えの JSON に HTTP と同じ番号を `status` で足した物を、`structuredContent` と、同じ JSON の字の `text` の
  両方で返す（構造の在る答えは、古いクライアントのために字でも返すのが SHOULD。https://modelcontextprotocol.io/specification/2025-11-25/server/tools ）。
  400 番台と 500 番台は `isError` を真にする（ツールの実行の誤りは JSON-RPC の誤りでなく `isError` で返す決まり。同じ文書）。知らないツールと、範囲の外で
  出していないツールは JSON-RPC の `-32602` で返す（同じ文書の「Unknown tools」）。
- **読みは呼ぶたびにログを読み直す**: `--board` の 1 秒ごとの射影（`Snapshot`）は使わない。読みの関数（`board.read_view`）を切り出し、`Snapshot` と
  stdio のサーバーが同じ物を呼ぶ。持ち主の問いの答えの形（ファイルのパスを外す）も `api_core.public_questions` に移し、`--board` の道と共に使う。
- **版の交渉**: クライアントが言った版が 2025-11-25・2025-06-18・2025-03-26・2024-11-05 のどれかならその版で、ほかなら 2025-11-25 で答える
  （https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle ）。使うメソッドは `initialize`・`ping`・`tools/list`・`tools/call` だけで、
  JSON-RPC の束ねた要求（配列）は受けない（2025-06-18 で決まりから外れた）。
- **1 つの要求で落ちない**: 形の外れた要求（`tools/call` の `name` が字でない、`params` が object でないなど）は `-32602`、答えを作る途中の例外は
  `-32603` で返し、次の行を読み続ける（落ちると、裏で回している起動も道連れになる）。答えの字の中の U+2028・U+2029 は、行の区切りと読む読み手のために `\u` で書く。
- **標準出力を守る**: 標準出力は JSON-RPC だけに使う（stdio の決まり）。起動したら `sys.stdout` を標準エラーに向け直し、ほかの部品の `print` が混ざらないようにする。
  CLI を打つ入口は出力を拾うので、子の処理の出力も混ざらない。

