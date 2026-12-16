# Claude Code の会話を持たない依頼元（外の依頼元）が、会社へタスクを出して結果報告を読むための部品の切り分け

タスク 73c671（my_notes の司令塔から。2026-12-16）。my_notes の側の部品（調べ・写し・照合・検証の合否）は、my_notes のタスク 071dfe が別に切り分ける。この文書は works-dispatch の受付と台帳だけを扱う。

持ち主の言葉:「今claudecodeからmynotesに依頼して操作してるけど、museからも平等にできていいよねってこと」「調べるツールをMCP化するんじゃなくて、もっと別のIFかなと」「とりあえず今のツール群たちはどんな形になっても切りやすいように、使い分けしやすいように、リファクタリングしていって」「だから何を切り出して、部品として保持しておけばやりやすいのかってことですよ」。

この文書で使う語:

- **外の依頼元**: Claude Code の会話を持たずにタスクを出す依頼元。手元のコマンドを打てるエージェント（Muse など）、API のトークンの持ち主（電話のアプリなど）、Claude Code の外で動く MCP のクライアント（Codex など）。
- **会話の依頼元**: Claude Code の会話（部署・窓口・持ち主の会話）。待ち受け（会話の裏で受信箱のログを見張る処理）が、宛先「会社/名前」に置いた知らせを会話へ渡す。
- **台帳**: 会社ごとの受信箱のログ `.git/company/inbox/log.jsonl`（行の形は [ledger.md](../ledger.md)）。**射影**: 台帳から毎回作り直すタスクの状態（芯 `taskcore/`。[タスク管理の芯の設計](2026-12-06-task-core-design.md)）。
- **口**: タスクを出す入口。CLI（`dispatch.py`）・HTTP の API（`--board` の `/api/v1/`）・stdio の MCP（`--mcp`）。使い方は [api.md](../api.md)。
- **受け口の層**: API と MCP が共に呼ぶ `api_core.py`（[API の設計](2026-12-06-task-api-and-phone-notify-design.md) の 3・8）。

## 1. 何が足りなかったか（2026-12-16 の main 2b1add44 で）

タスク管理の芯（`taskcore/`）・受け口の層・HTTP の API・stdio の MCP は、前の設計で既に在った。Muse から使えなかった訳は、口の数ではなく次の 3 つだった。

1. **依頼元の名前が会話の名前と同じ空間に在った。** 依頼元の名前は、結果報告と知らせの宛先「会社/名前」になり、待ち受けはその名前で引かれる（`convos.listener`）。API の依頼元はトークンの名前（例 `muse`）で、部署に同じ名前が在れば、結果報告・止まった知らせ（`stops.stalled`）・持ち主の答え（`boardsettle`）が、その部署の会話を再開させる。CLI には外の依頼元を名乗る道が無く、会話の外から `--ask` を打つと、本社では依頼元が決まらず（結果報告の返り先が無い）、部署の作業場ではその部署が依頼元になり、そのタスクの親も打った場所の部署のタスクになった。
2. **結果報告の本文を読む口が無かった。** API の答えは受信箱のファイルのパスを隠し、`--todo --json` は結果報告の要約のファイルを指さない。外の依頼元はタスクが閉じたことまでしか読めなかった。
3. **台帳の読み書きと書式が、部署の属性と Stop フックの判定と同じモジュールに在った。** `nodes/deliver.py` が、タスク番号・受信箱へ置く・台帳の読み書き・要約の項目の書式と、部署の属性（保留・結果報告の控え）・結果報告の検査・Stop フックの判定を一緒に持ち、受け口の層もこれを読んでいた。

## 2. 部品の地図

受付と台帳を、打つ側（会話・API・MCP・外のエージェントの CLI）と、受けて動かす側（Claude Code の部署の会話と待ち受け）から切り離し、次の部品で持つ。依存の向きは `works-dispatch/tach.toml` に書き、外れた import は Tach が赤にする。

- **書式**（`deliver_front.py`）: タスクと結果報告の頭書き（1 行目と閉じの行が `+++` の TOML）の読みと検査、書き方の文、未解決の質問を字にすること、要約の本文の項目（見出しで分けた本文の読み `parse`・欠けの検査 `check`・受信箱に置く形 `summary_text`）。読むのは芯だけ。
- **受信箱と台帳の読み書き**（`inboxio.py`）: タスク番号 `new_id`・本文の指紋 `digest`・本文を置く `put`・台帳に 1 行足す `log`・台帳を読む `records` と、外の依頼元の名前の決まり（3）。読むのは `filex` と芯だけ。
- **射影**（`taskcore/`）: 台帳の行からタスクの木・状態・質問・目標・領域を作る。I/O を持たない。
- **受け口の層**（`api_core.py`）: 同じ番号の 2 度目の要求の扱い・タスクを取る操作・トークン。読むのは上の 2 つと芯だけで、部署の属性のモジュールを読まない。流れの入口（`--ask`・`--note`・`--settle` を打つ関数）と、タスク番号から受信箱を引く関数を引数で受ける（API の設計の 8）。
- **口**: CLI（`dispatch.py`）・HTTP（`boardhttp.py`）・stdio の MCP（`mcp_stdio.py`）。どの口も、書きは CLI と同じ入口を通る（ログに直に書く道を作らない。API の設計の 10）。
- **受けて動かす側（Claude Code に結んだ物）**: 部署を立てる・順番待ちに積む（`orders.py`・`asknew.py`・`askqueue.py`）、結果報告の届け方（`delivers.py`）、待ち受け（`wake_*.py`）、herdr と Claude Code の口（`herdr.py`・`claudex*.py`）、部署の属性（`nodes/deliver.py` の残り）。

`nodes/deliver.py` は、分けた名前を呼ぶ側のために読み直して出す（芯を切り出したときと同じ移し方。芯の設計の 7 の手順 2）。works-dispatch を別のプロセスや言語で受ける側に替えるときは、書式・受信箱と台帳・射影・受け口の層をそのまま使い、受けて動かす側と、受け口の層に渡す入口の関数を差し替える。

### Ports and Adapters に当てた形

この切り分けは、Alistair Cockburn の Ports and Adapters（ヘキサゴナルアーキテクチャ）の形に合わせる。目的は「Allow an application to equally be driven by users, programs, automated test or batch scripts」で、守る決まりは「code pertaining to the inside part should not leak into the outside part」（https://alistair.cockburn.us/hexagonal-architecture/ ）。

- **内側**: 書式・受信箱と台帳の読み書き・射影。外のどの道具（herdr・Claude Code・HTTP）も知らない。Tach が内側から外側への import を赤にする。
- **動かす側のポート（primary port）**: タスクを出す・足しを書く・問いを閉じる・タスクを取る・射影を読む、の操作。形は CLI の `--ask`・`--note`・`--settle`・`--claim`・`--todo` で、受け口の層がこれを値で返す。
- **動かす側のアダプター**: Claude Code の会話（部署・窓口・持ち主）、外のエージェントが打つ CLI（`--via cli`）、HTTP の API、stdio の MCP。どれも同じポートを通るので、止める条件と台帳の行は口に依らず同じ。
- **動かされる側のポートとアダプター（secondary）**: タスクを受けた部署を立てて渡す・結果報告を依頼元へ届ける。アダプターは herdr と Claude Code の会話と待ち受け（`asknew.py`・`delivers.py`・`wake_*.py`）。外の依頼元へは届けるアダプターを持たず、台帳に置くだけにする（4）。

Claude Code のアダプターは、Claude Code にしか無い働きを持ってよく、この切り分けはそれを減らさない（持ち主の言葉「今までのClaudeCodeだからこそできる恩恵は失いたくないよね」）。外の依頼元の道は、依頼元の名前が「<口>:<名前>」のときだけ分かれる別の枝で、会話の依頼元の道の判定と動きは替えていない。Claude Code の側で効き続ける働きは、Stop フックの差し戻し（結果報告まで止まらせない）・待ち受け（知らせを会話へ渡し、止まった会話を再開させる）・部署の会話の起動と順番待ち・結果報告の検査（会社の形の `deliver_check`）と要約の項目の検査・`--land` のゲート・`--compact` の区切り・スキルとサブエージェント・役の本文をフックで足すこと。外の依頼元から出たタスクも、受けるのは Claude Code の部署の会話なので、受けた側ではこの働きが全部効く。

## 3. 外の依頼元の名前

外の依頼元の名前は「<口>:<名前>」にする。

- 口は `api`・`mcp`・`cli`（台帳の行の直下の `via` と同じ値）。名前は `[a-z0-9._-]` の 1〜64 字（トークンの名前と同じ字。機械が読む値なので ASCII。docs/standards/machine-readable-values.md の決まり 3）。
- API は `api:<トークンの名前>`、Claude Code の外で動く stdio の MCP は `mcp:local`（サーバーに名前が無いので、取り手の名前の頭と同じ `local`）、外のエージェントが打つ CLI は `cli:<--from-name の名前>`。Claude Code の会話の中で動く MCP と、会話から打つ CLI は、今までどおり会話の依頼元になる。
- 外の依頼元か会話の依頼元かは、`--via` が在り、打った処理に Claude Code の会話の id（環境変数 `CLAUDE_CODE_SESSION_ID`）が無いことで決める（`inboxio.requester_name`）。`--ask`・`--note`・`--settle` の 3 つがこの 1 つの決まりで行の `from.name` を書くので、同じ依頼元の行は、どの種類でも同じ名前になる。`--via` だけで決めないのは、Claude Code の会話の中の MCP も `--via mcp` を付けるから。
- 部署と窓口の名前は「<口>:」で始まる形を取れない。`--task`・`--reorg --name`・`--desk` がこの形の名前を断る（`routing._outside_names`）。だから外の依頼元の宛先「会社/<口>:<名前>」は、どの会話の待ち受けの宛先とも重ならない。結果報告・止まった知らせ・持ち主の答えなど、依頼元の名前を宛先にする所を 1 つずつ直さずに、名前の形の 1 か所で重なりを無くす。
- 名前を口ごとに分けるのは、同じ名前（例 `muse`）が API のトークンと CLI の両方から来ても、台帳でどの口から来たかを名前だけで読めるようにするため。

API の設計の 3 の「依頼元と返り先」は、API から来たタスクの依頼元をトークンの名前にしていた。2026-12-16 に「api:<トークンの名前>」に替えた（同じ名前の部署を再開させないため）。

## 4. 結果報告が外の依頼元へ届く道

外の依頼元へは、知らせを押し出さず、依頼元が台帳を読みに来る。

- 部署の `--deliver` は、依頼元が外の依頼元なら、待ち受けも会話も herdr の窓も探さず、知らせの行も置かない。要約を依頼元の受信箱に置き、結果報告の行（`status` が `outside`、`to.name` が依頼元の名前、`to.wake` が `null`）を台帳に足して、結果報告済みにする（`delivers._find_boss`）。
- ほかに依頼元の名前を宛先にする 2 つの知らせも、外の依頼元へは置かない。部署が差し戻しを使い切って止まった知らせ（`stops.stalled`）は置かず、依頼元はタスクが閉じないことを台帳で読む。結果報告の持ち主の問いへの持ち主の答え（`--settle --answer`）は、渡す先が無いので断る（問いを答えずに閉じる `--settle` はできる）。
- 依頼元は `--todo <タスク番号> --json` で、`forest` からタスクの状態を、`reports` から要約のファイルのパスを読み、そのファイルを開く。API の依頼元は `GET /api/v1/tasks/<番号>` で状態を読む。終わったことの知らせは来ないので、間を空けて読み直す。
- 持ち主への通知（ntfy）は、外の口から来たタスク（行の `via` が `api`・`mcp`・`cli`）の結果報告を、今までどおり持ち主の電話へ送る（`notify.py`。API の設計の 4）。外の依頼元へは送らない。

訳: タスクの状態は受ける側（会社の台帳）が持ち、頼んだ側が読みに来る形は、MCP の Tasks と A2A の決まりと同じ。MCP の Tasks は「Tasks are designed to be **requestor-driven** - requestors are responsible for augmenting requests with tasks and for polling for the results of those tasks」とし、状態の知らせ（`notifications/tasks/status`）は任意で「Requestors **MUST NOT** rely on receiving this notifications」（https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks ）。A2A も、クライアントが Get Task を繰り返し呼んで状態を読む道を持ち、押し出し（push notification）はエージェントが持たなくてよい能力にしている（`AgentCard.capabilities.pushNotifications`。https://a2a-protocol.org/latest/specification/ ）。外の依頼元は会話の待ち受けを持たないので、押し出す先が無い。

## 5. 借りるか作るか

新しい口・新しいサーバー・新しい行の種類は作らない。外のエージェントが打つ CLI は、既に在った `--ask` に、API の値を返す入口が使っていた引数（`--via`・`--from-name`）を見せて使えるようにしただけで、結果を読むのも既に在った `--todo --json` に要約のファイルを添えただけ。MCP の HTTP の口（Muse のクラウドから届く公開の口）は、API の設計の 5 のとおり作らない（公開の口を開ける害が大きいため）。持ち主の「MCP化するんじゃなくて、もっと別のIF」に合わせ、どの口からでも同じ入口と同じ台帳を通る形を部品の線で保つ。

## 6. しないこと

- 口（Muse 向けの HTTP の MCP・コネクターなど）を足さない（タスクの範囲は部品の切り分けまで）。
- ログに直に書く道を作らない。外のエージェントも CLI を打つ（API の設計の 10）。
- 外の依頼元へ終わりの知らせを押し出さない（4）。
- 行の種類を足さない。足したのは、`via` の値 `cli`・結果報告の行の `status` の値 `outside`・外の依頼元の名前の形だけ（行の形の版は上げない。[ledger.md](../ledger.md) の「古い行の扱い」）。
