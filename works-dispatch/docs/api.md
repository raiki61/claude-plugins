# タスクを外から操作する API（`--board` の `/api/v1/`）

電話の Android アプリ Memoria や AI（Meta の Muse など）のツールから、タスクを足す・足しを書く・持ち主の問いを閉じる・タスクを取る・射影を読む
ための HTTP の口と、同じ操作をローカルの AI エージェント（Claude Code・Codex）に出す MCP の stdio のサーバー（下の「MCP の stdio」）。
呼ぶ側が使うときの仕様で、読んだら `curl` などで呼べる。設計は
[specs/2026-12-06-task-api-and-phone-notify-design.md](specs/2026-12-06-task-api-and-phone-notify-design.md) の 3（API）・7（同期。タスクを取る操作）。
作ったときの決め（CLI を別の処理として打つ形にした訳など）は同じ設計の 11。

用語:
- 会社: works-dispatch を回しているリポジトリ。部署: タスク 1 つごとの Claude Code の会話と git の worktree。窓口: 会社の受付の会話。
- ログ: `.git/company/inbox/log.jsonl`（タスクの出来事を 1 行ずつ足すファイル）。射影: そのログから毎回組み直すタスクの今の状態の一覧。
- 足し: タスクに書き足す本文（`--note`）。持ち主の問い: 部署が結果報告の未解決の質問として持ち主へ出した質問で、持ち主が答えて閉じる（`--settle`）。問いの番号は「<結果報告の番号>#<何番目>」で、`GET /api/v1/questions` の各項目の `id`。
- `--board`: works-dispatch のローカルのダッシュボードの常駐サーバー。会社の main の clone から `python3 works-dispatch/dispatch/dispatch.py --board` で立てる。
- ntfy: 電話へ通知を送る外部のサービス。

## 今使える範囲

- 口は `--board` のローカルの口（127.0.0.1 の 8790 番。API は同じ口の `/api/v1/` の下）だけ。Host はローカルの名前（`localhost`・`127.0.0.1`・`::1`）だけ受ける。
- Tailscale Serve の後ろに置く口（8791 番）は持たず、電話からは届かない（設計の 3 の「認証」の終わりと 11）。
- 書きの道は、CLI と同じ入口（`--ask`・`--note`・`--settle`）を、`--board` が別の処理として打って通す（検査の段は `--dry-run`）。止める条件（領域・目標の結び忘れ・閉じたタスクへの
  足しなど）は CLI と同じに止まり、止めた訳の文を 422 で返す。

## トークン

```
python3 dispatch/dispatch.py --token new memoria --scope owner   # 値は 1 度だけ出る。owner は対話の端末からだけ作れる
python3 dispatch/dispatch.py --token new muse --scope ask
python3 dispatch/dispatch.py --token revoke muse                  # 動いている --board にも次の要求から効く
```

- 置き場は `~/.config/works-dispatch/tokens.toml`（`XDG_CONFIG_HOME` に従う。権限 600）。値でなく SHA-256 の値だけを置く。
- 範囲: `read`（読みだけ）・`ask`（タスク・足し・取る）・`owner`（`ask` に加えて持ち主の問いを閉じる）。
- 送り方は `Authorization: Bearer <値>` だけ。クエリーには載せない。外れは 401、範囲の外は 403。同じ相手の外れが 5 回を超えると応答を遅らせる。

## 道

| 道 | メソッド | 範囲 |
|---|---|---|
| `/api/v1/tasks` | GET | read |
| `/api/v1/tasks/<番号>` | GET | read |
| `/api/v1/questions` | GET | read |
| `/api/v1/events` | GET（SSE） | read |
| `/api/v1/tasks` | POST | ask |
| `/api/v1/tasks/<番号>/notes` | POST | ask |
| `/api/v1/questions/<問いの番号>/settle` | POST | owner |
| `/api/v1/tasks/<番号>/claim` | POST | ask |
| `/api/v1/tasks/<番号>/heartbeat` | POST | ask |
| `/api/v1/tasks/<番号>/release` | POST | ask |

- POST は `Content-Type: application/json` だけ受け（外れは 415）、本文は 64KB まで（超えれば 413）。JSON に読めなければ 400。
- 問いの番号の `#` は URL では `%23` にする（例 `/api/v1/questions/abcdef%231/settle`）。
- 問いの番号は `GET /api/v1/questions` の一覧の各項目から得る。
- `/api/v1/events` は、射影が変わるたびに `event: changed` と射影の版の数（変わるたびに増える番号）だけを SSE（サーバーから続けて流れる HTTP のイベント）で流す。中身は GET で読み直す。

### タスクを足す

```
curl -s -X POST http://localhost:8790/api/v1/tasks \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"to": "claude-plugins", "title": "題", "text": "本文", "area": "a-1a2b3c", "id": "20261207-010203-abcdef"}'
```

- 領域（`area`）は終わりの無い分類、目標（`under`）は終わりの条件を持つ束で、どちらもタスクとは別にログに立てる物（[ledger.md](ledger.md) の「目標」「領域」）。番号（`a-` か `g-` の付く id）は API で読めず、CLI の `--areas`・`--goals` で見る。
- 本文: `to`（「会社」か「会社/部署」）・`title`（1 行、200 字まで）・`text`、任意で `under`（目標の id。`--ask --under`）・`area`（領域の id か題。`--ask --area`）・`single`（目標に結ばないと明示する真偽値。`--ask --single`）・`assignee`
  （`<トークンの名前か local>/<名前>`。その取り手だけが取れる）・`id`（端末で作った番号。送り直しを 1 つにする）。
- 目標は `under` に書く。領域のある会社のルートのタスクは `area` が要り、領域の無い会社で目標がログに在れば `under` か `single` が要る（CLI と同じ。外れは 422）。
- 検査が通れば 202 と `{"id", "state": "starting"}` を返し、起動（順番待ちに積むか部署を立てる）は裏で回す。結果は `GET /api/v1/tasks/<番号>` で読む。
- 同じ `id` の 2 度目は、中身が同じなら 1 度目の答え（起動の結果が `failed` でも）、違えば 409。やり直しは新しい番号で送る。
- 同じ宛先に同じ中身のタスクが動いていれば、新しく積まずにそのタスクへ寄せ、答えの `held` に寄せた先の番号を書く（claim の 409 の理由 `held` とは別で、そちらは別の取り手が握っている意味）。
- 依頼元は外の依頼元「api:<トークンの名前>」になる（下の「Claude Code の外のエージェントから CLI で」と同じ扱い）。結果報告は会話を再開させず、ログの結果報告の行だけで返り、`GET /api/v1/tasks/<番号>` の状態（`state` が `done` になる）で見る。`GET /api/v1/events` は射影が変わったことを告げるだけで、どのタスクかは言わない。

### 足しを書く・問いを閉じる

- 足し: 本文 `{"text", "id"?}`。`id`（足しの番号）を付ければ、送り直しても 1 つ。宛先のタスクがまだ起動の途中なら 503 と `Retry-After`。
- 問いを閉じる: 本文 `{"why"?}` か `{"answer"}`（どちらか 1 つ）。`why` は閉じた訳（任意）。もう閉じている問いは 200 に `already: true`。
- `answer`（持ち主の答え）を付けると、答えを届けてから閉じる（CLI の `--settle <問いの番号> --answer --text <答え>` と同じ。閉じた訳にも答えを書く）。届け先は、その問いを載せた結果報告を受けた会話（タスクを頼んで結果報告を受け取った窓口や部署。宛先の形は「<会社の名前>/<会話の名前>」）で、`answer_to` に返す。`answer_status` は、`noticed`（宛先の待ち受けか会話へ渡した）か `posted`（宛先の会話が見つからず、宛先の会社のログに知らせを置いただけ。その会話の待ち受けが張られたときに届く）。
- 届け先が決まらない（結果報告の行に宛先が無い）ときは 422 で、届けも閉じもしない。もう閉じた問いには届けない。届けると閉じるは問いごとのロックの中で 1 組にし、答えの番号を問いから決めるので、送り直しても同時に 2 本送っても、1 つの問いに届く答えは 1 本だけ（届けた後に閉じ損ねたときの送り直しは、届け直さずに閉じる）。

### タスクを取る

```
POST /api/v1/tasks/<番号>/claim      {"claimant": "phone", "ttl_seconds": 300}
POST /api/v1/tasks/<番号>/heartbeat  {"claimant": "phone", "fence": 1}
POST /api/v1/tasks/<番号>/release    {"claimant": "phone", "fence": 1}
```

- `fence` は取るたびに 1 ずつ増える番号で、古い取り手を弾くための物（タスクの番号とは別）。`claim` の答えの lease（`{"claimant", "lease_expires_at", "ttl_seconds", "fence"}`）に入っているので、その値を `heartbeat`・`release` にそのまま送る。
- 取り手の名前は `<トークンの名前>/<claimant>` になる（CLI は `local/<名前>`）。`claimant` は `[a-z0-9._-]` の 1〜64 字。
- 期限は 60〜3600 秒（既定 300）。延ばすのは `heartbeat` だけ。`claim` の送り直しは同じ lease を返す。
- 答えは 200（今の lease。外したなら `lease: null`）か、409 の `reason`（`closed`・`held`・`not_holder`・`stale`）か 403 `assigned`。
- 同じことを CLI で: `--claim <番号> --claimant <名前> [--ttl 秒]`・`--heartbeat <番号> --claimant <名前> --fence <claim の答えの fence>`・`--release …`。
- 部署も、タスクを受けるときに `local/dept-<ブランチ>-<8 字>` の名前で取る（期限 3600 秒。ターンの終わりに延ばす）。API で部署の受けたタスクを取ると、
  部署の取りが生きている間は 409 `held` になる。作りは設計の 12（[2026-12-06-task-api-and-phone-notify-design.md](specs/2026-12-06-task-api-and-phone-notify-design.md)）。

## MCP の stdio（Claude Code・Codex から）

ローカルの AI エージェントは、HTTP を経ずに `dispatch.py --mcp` を MCP（AI のアプリが外のツールを呼ぶ決まり）の stdio のサーバーとして起動し、
同じ操作をツールで呼べる。`--board` は要らない。設計は同じ設計の 5、作ったときの決めは 13。

Claude Code（`--scope user` で全部のプロジェクトに。`--env` の後には別のオプションを挟む。https://code.claude.com/docs/en/mcp ）:

```
claude mcp add --env WORKS_DISPATCH_SCOPE=ask --transport stdio --scope user works-dispatch \
  -- python3 /path/to/works-dispatch/dispatch/dispatch.py --mcp
```

Codex（`~/.codex/config.toml`。https://developers.openai.com/codex/mcp ）:

```toml
[mcp_servers.works-dispatch]
command = "python3"
args = ["/path/to/works-dispatch/dispatch/dispatch.py", "--mcp"]
cwd = "/path/to/company/clone"   # 読み書きする会社の clone か部署の作業場
env = { WORKS_DISPATCH_SCOPE = "ask" }
```

- `/path/to/works-dispatch` は入ったプラグインの場所（`--board` の systemd の例と同じ。プラグインを更新したら直す）。
- 会社: 環境変数 `CLAUDE_PROJECT_DIR`（Claude Code がサーバーに渡すプロジェクトのルート）が在ればそこ、無ければ起動された場所の git で決める。git の外なら起動を断る。
- 範囲: 環境変数 `WORKS_DISPATCH_SCOPE` の `read`（読むツールだけ）か `ask`（既定。書くツールも）。`owner` と知らない値は起動を断る。
  持ち主の問いを閉じるツール（`settle`）は出さない。トークンは使わない（同じ OS ユーザーの処理なので、範囲は取り違えを防ぐ物で、防壁ではない）。
- ツール: `list_tasks`・`get_task`・`list_questions`（読み）と `ask`・`note`・`claim`・`heartbeat`・`release`（書き）。引数は上の道の本文と同じ名前
  （`get_task` は `id`、`note` と取る操作はタスク番号を `task` で渡す）。
- 答え: 上の道の答えの JSON に、HTTP と同じ番号を `status` で足した物。400 番台と 500 番台はツールの誤り（`isError`）で返し、`reason`・`said` で訳を読む。
- 依頼元: `ask` と `note` は、CLI の `--ask`・`--note` を、サーバーを起動した会話から打ったのと同じ扱いになる（トークンの名前ではない）。
  Claude Code の会話の外（Codex など）で動くサーバーから出したタスクの依頼元は、外の依頼元「mcp:local」になる。取り手の名前は `local/<claimant>`。
- `ask` は検査が通れば `status` 202 と番号を返してすぐ終わり、部署の起動は裏で回す。結果は `get_task` で読む。クライアントがサーバーを閉じても、
  回している起動を終えてからサーバーが終わる。

## Claude Code の外のエージェントから CLI で

手元のコマンドを打てるが Claude Code の会話を持たないエージェント（Muse など）は、`--board` もトークンも MCP も使わずに、会社の clone（会社のリポジトリを手元に clone した場所）の中で
CLI を 1 本打ってタスクを出し、同じく 1 本打って結果報告を読む。作りと決めた訳は設計 [specs/2026-12-16-outside-requester-design.md](specs/2026-12-16-outside-requester-design.md)。

```
python3 /path/to/works-dispatch/dispatch/dispatch.py --ask <宛先> --brief <本文のファイル> --via cli --from-name muse [--area <領域>] [--under <目標> | --single]
python3 /path/to/works-dispatch/dispatch/dispatch.py --todo <タスク番号> --json
```

- 宛先は、会社の名前だけ（その会社の窓口へ）・「会社/役」・部署の名前のどれか（`dispatch.py --help` の `--ask`）。上の「タスクを足す」の `to` と同じ「会社」か「会社/部署」の形でよい。`--ask` はタスク番号を「タスク <番号> → <宛先> …」の行で出し、`--todo` にはこの番号を渡す。
- 依頼元は外の依頼元「cli:<--from-name の名前>」になる（名前は `[a-z0-9._-]` の 1〜64 字）。`--via` と `--from-name` が無い・名前の形が違うときは断る。
  タスクは親を持たないルートのタスクになるので、ルートのタスクの決まりが掛かる。ログに領域の在る会社では `--area` が、領域が無くログに目標の在る会社では `--under <目標>`（目標の id）か `--single`（目標に結ばないと明示する）が要り、無ければ `--ask` はタスクを出さずに断る（上の「タスクを足す」の `area`・`under`・`single` と同じ決まり）。
- 本文は `--ask` と同じ形（1 行目と閉じの行が `+++` の TOML の頭書きに `title`、その下に本文）。
- 結果報告は、部署の会話の待ち受けも依頼元の会話も探さず、知らせを置かずに、ログ（上の「用語」の `log.jsonl`）の結果報告の行（`status` が `outside`。行の形は [ledger.md](ledger.md) の「足したフィールドと種類」）だけで返る。
  `--todo <タスク番号> --json` の `forest`（タスクの木。形は `dispatch/schemas/todo.schema.json`）でタスクの状態（`state` が `done`）を、`reports` で要約のファイルのパスを読み、そのファイルを開く。
  終わったことの知らせは来ないので、読む側が間を空けて読み直す。部署（タスクを受けた会話）が結果報告せずに止まった知らせは外の依頼元へは置かれず、依頼元はタスクが閉じないことをログで読む。
  結果報告の未解決の質問のうち持ち主（このプラグインを使う人）が答える物への答え（`--settle --answer`。答えを依頼元の会話へ渡して問いを閉じる）は、依頼元が外の依頼元だと渡す会話が無いので断られる（答えずに問いを閉じる `--settle` はできる）。

## Serve の確かめ（Serve の口を作る前に）

Tailscale の入った、`--board` を立てる機械で打つ（Tailscale のソースからの見込みは、TCP の先へは Host をそのまま渡す。設計の 11）。

1. 届いた見出しを返すだけの待ち受けを立てる:
   `python3 -c 'import http.server as h
class H(h.BaseHTTPRequestHandler):
    def do_GET(s): b=repr(dict(s.headers)).encode(); s.send_response(200); s.end_headers(); s.wfile.write(b)
h.HTTPServer(("127.0.0.1", 8799), H).serve_forever()'`
2. 別の端末で `tailscale serve --bg http://127.0.0.1:8799` を打つ（tailnet の中だけ。Funnel は開けない）。
3. tailnet の中のほかの端末（電話など）から `https://<機械>.<tailnet>.ts.net/` を開き、出た `Host` と `Tailscale-User-Login` を控える。
4. `tailscale serve reset` で戻し、1 の待ち受けを止める。控えた `Host` を、Serve の口を作るときに足す設定 `serve_host`（受ける Host。今のコードには無い）の既定にする。

## 常駐させる

通知（ntfy）と API は `--board` が動いている間しか効かない。systemd のユーザーのサービスで常駐させる手順と、通知の設定（`notify.toml`）は、
README の「Keep the board running and get phone notifications」に在る。
