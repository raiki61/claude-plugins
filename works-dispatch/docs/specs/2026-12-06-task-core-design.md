# タスク管理の芯（taskcore）を works-dispatch の中の 1 つのモジュールに切り出す設計

タスク 0dace0（my_notes の相談から。2026-12-05）と、その足し 096c25（似た OSS と製品の調べ。調べは my_notes の調べものの部署のタスク e7ce2a）。

持ち主の言葉:「タスクの管理方法としての抜け穴じゃないか」「museはぬけが無いように工夫してると思うが、なぜ抜けた」「そのタスク管理の仕組みだけコアとして切り出してちゃんとソース管理したほうがよさそうだよね。」「あと類似のOSSとかね製品がないかとかも調べておかないと」

この文書で使う語:

- **ログ**: 会社ごとの受信箱 `.git/company/inbox/log.jsonl`。足すだけで書き換えない JSON の行の並び。行の種類（`kind`）の一覧は [docs/ledger.md](../ledger.md)。
- **射影**: ログの行から毎回計算し直す物（`--todo` のタスクの木、`--board` のページに渡す JSON）。保存しない。
- **芯**: この文書で切り出す、タスク管理の決まりだけを持つモジュール `dispatch/taskcore/`。
- **流れ**: 芯の外の、コマンドを動かす側（`orders.py`・`dispatch.py`・フック・herdr・git・アカウントを扱うコード）。
- **不変の条件**: どんなログの行の並びでも、射影が満たすべき性質（例: 開いている子を持つ親は完了でない）。
- 語の対応（タスク・結果報告・未解決の質問・状態の字など）は [用語集](../glossary.md)。

## 1. 何が起きているか

12 月 5 日だけで、タスク管理の抜け穴が 5 つ見つかった（c4776f 親が子より先に完了・2816d3 出したときに断られたタスクが「失敗」に残る・327e3d 上へ写した質問を閉じても元が残る・fcc86a 終わりの無い主題が目標に並ぶ・a8b7bb 画面と中の語の食い違い）。

works-dispatch の中を洗い出すと（2026-12-06、main f0e6e0ed）、抜け穴の元は同じ決まりの書き直しだった。

- 「タスクが閉じたか」を 3 か所が別々に決めている: `nodes/ledger.py` の `build`、`nodes/deliver.py` の `closed_ids` と `open_asks`（この 2 つは同じ条件の写し）。ほかに `orders.py` の 3 か所が同じ条件を行の中に書いている。引き継ぎで写した行（`copied`）を数えるか、`failed` を閉じたと見るか、子を見るかが、3 つで違う。
- 「終わっていない」（`done`・`dropped`・`failed` のどれでもない）の判定が `nodes/ledger.py` の中に同じ形で 6 か所、`nodes/remind.py` に 1 か所。当時の `board.py` が持っていた `CLOSED`（今は taskcore/views.py に移した）は `failed` を閉じたと見ず、`ledger.py` の `_open` は閉じたと見る。`--todo` と `--board` で、失敗したタスクの親の扱いが違う。
- 「どこで受けたか」（`ledger.received_at` と `board._received`）、「木の下」（`ledger._open` と `board._below`）、「本物の結果報告の行」（3 か所）、「担当者の読み取り」（`deliver.open_holders` と `board._last_holder`）、「6 文字の短い番号の引き方」（5 か所）が 2〜5 通りずつ在る。
- 持ち主への質問は `--board` だけが見る（`board.questions`）。`--todo` の「開いているか」は質問も `settled`（閉じた印）も見ない。質問の番号（`<結果報告の番号>#<n>`）は `--board` の中でだけ作られ、ログには無い。写した質問と元の質問を結ぶ物は無い。
- 試験は手で書いた例だけで、入力を作って性質を確かめる試験は無い。例に無い組み合わせ（親が完了・子が動いている、など）は、持ち主が画面で見つけるまで分からなかった。
- 決まりの多くは既に I/O を持たない関数（`nodes/ledger.py`・`nodes/goal.py`・`nodes/remind.py`）だが、`board.py`（HTTP サーバーと同じファイル）・`nodes/deliver.py`（herdr と git への道と同じファイル）・`orders.py` の中にも散っている。境界を書いた物（`tach.toml`）は works-dispatch に無い。

持ち主の「なぜ抜けた」への答え: 決まりが 1 か所に無く、同じ決まりを書いた所ごとに少しずつ違い、違いを止める試験が無かったから。直すたびに 1 か所だけ直り、ほかの写しが残った（c4776f は `--board` の `rollup` を直したが、`--todo` の `_open` と `closed_ids` は別の決まりのまま）。

## 2. 借りるか作るか

調べもの e7ce2a の結果報告（my_notes の受信箱の a3fdd6）は、my_notes の会社の形の検証が壊れていて写せず、Beads の台帳の置き場の 1 点だけで止まった。足りない所は、この部署で原典を読んで補った（2026-12-06）。

結論: コードは借りない。決まりを借りる。

コードを借りない訳: works-dispatch は Python の標準ライブラリだけで動き（配る先の各アカウントに依存を入れない）、ログは git の共通のフォルダの JSON の行のファイルに置く。下の候補はどれも別の言語か別の保存先で、取り込むと配り方とログの形が変わる。

- **Beads**（Go。保存先は Dolt で、`.beads/issues.jsonl` は「an export for viewers and interchange, not the source of truth」）: https://github.com/steveyegge/beads
- **Backlog.md**（Bun/TypeScript。タスクを Markdown のファイルで持つ）: https://github.com/MrLesk/Backlog.md
- **claude-task-master**（Node。`tasks.json` に入れ子で持ち、親子の状態のつじつまを見ない）: https://docs.task-master.dev/capabilities/task-structure
- **vibe-kanban**（Rust/TypeScript の画面つきのアプリ）: https://github.com/BloopAI/vibe-kanban

借りる決まり（どれも芯の決まりに写す）:

- **閉じた状態は動かない**（不変の条件 2）: MCP の Tasks は状態の遷移を表で決め、終わりの状態（completed・failed・cancelled）から「MUST NOT transition」とする。後から出来事が来ても cancelled は cancelled のまま。https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks
- **断られたのと失敗を分ける**（タスク 2816d3）: A2A はタスクの状態に REJECTED（受ける側が始める前に断った）を置き、FAILED（始めた後にしくじった）・CANCELED と分ける。出したときに断られたタスクを「失敗」に出さない案 A は、この分け方と同じ。https://a2a-protocol.org/latest/specification/
- **質問は番号を持ち、明示に閉じるまで開いている**（タスク 327e3d）: Beads の gate は、番号を持つ 1 つの issue で、複数の待つ側がそれを指す。人の答えを待つ gate は `bd gate resolve` でだけ閉じる。写した質問が元の番号を指し、どちらを閉じても 1 つとして閉じる形は、これを借りる。https://beads.gascity.com/workflows/gates.md ・ https://raw.githubusercontent.com/steveyegge/beads/main/docs/CLI_REFERENCE.md
- **待ちの状態は保存せず計算する**（木の状態）: Beads は blocked を保存せず、依存から毎回計算する（`bd ready`・`bd blocked`）。芯の木の状態も射影で毎回作る。
- **目標と領域を分ける**（タスク fcc86a）: Linear は project を「a grouping of issues that have a clear outcome or planned completion date」とし、終わりの無いまとまりは team で持つ。親の自動の完了は team ごとの選べる設定。https://linear.app/docs/projects ・ https://linear.app/docs/conceptual-model ・ https://linear.app/docs/parent-and-sub-issues

調べの続き（OpenHands・Devin・Codex クラウドのタスク・GitHub Copilot のエージェントの原典）は、my_notes の相談が出し直す。上の決まりで芯の形は決まるので、続きの結果を待たずに進める。続きで違う決まりが出たら、この 2 に足して 7 の手順 3 以降で直す。

## 3. 芯の範囲

芯に入れる物（どれも I/O を持たない。時刻は引数で受ける）:

- **ログの行の型**: 行の種類の一覧（今の `ledger.KINDS`）、行がどのタスクを指すか（`subject`）、行の並びの足し合わせ（`merge`）、芯が書く行の組み立て（`ask`・`deliver`・`withdrawn`・`settled`・`goal` などの行の dict を作る関数）。
- **タスク**: ログの行からタスクの木を作る射影（今の `ledger.build`）。親子・続き（未解決の質問の担当者にしたタスク）・回した先。
- **状態**: 自分の状態（行から決まる 6 つ）と木の状態（下から繰り上げた物）。「閉じたか」「開いているか」は芯の 1 つの関数だけが答える。
- **質問**: 結果報告の未解決の質問。番号を持ち、写しは元を指す（タスク 327e3d）。閉じた印（`settled`）。担当者の読み取り（頭書き〔要約の先頭の `+++` で囲んだ TOML〕の `[[open]]` と、古い要約の本文の箇条）。
- **目標と領域**: 目標の射影（今の `nodes/goal.py`）、タスクの目標への割り振り（今の `board.assign`）、終わりの無い分類の「領域」（タスク fcc86a で足す）。
- **リマインダー**: 今の `nodes/remind.py`。
- **画面に渡す射影**: `--board` のページに渡す JSON（今の `board.model`）と `--todo` の行（今の `ledger.lines`・`page`）。HTML の組み立ても I/O が無いので入れる。

芯に入れない物（流れに残す）:

- ログのファイルを読む・足す（`deliver.log`・`deliver.records`・`todo.inboxes_from`）。受信箱の場所は git の共通のフォルダから決まるので、流れが読み、行の並びを芯に渡す。
- 要約・本文のファイルを読む（`board._read`）。芯は読む関数を引数で受ける（今の `board.questions(rows, view, read)` の形）。
- herdr・アカウント・git・GitHub・HTTP サーバー・コマンドの引数の読み。

芯の外から芯へだけ依存する。芯は流れのモジュールを import しない。

## 4. 型

Python の dict のまま持ち、型の名前とフィールドを `taskcore/types.py` に `TypedDict` で書く（今の射影の dict と同じフィールド。試験とレビューの読み手のため。実行の時には何もしない）。

- **Row**: ログの 1 行。`kind`・`at`・`id` と種類ごとのフィールド。今の形を変えない（10）。
- **Task**: `id`・`title`・`state`（自分の状態）・`tree_state`（木の状態）・`parent`・`parent_by`（`forwarded`・`cause`・`inferred`）・`children`・`follows`・`reminders`・`questions`・`created`・`updated`・`closed`・`to`・`from`・`file`・`why`。
- **Question**: `id`（`<結果報告の番号>#<n>`。今 `--board` が作っている物を芯が作る）・`ref`（写しのとき、元の質問の `id`。元なら無し）・`ask`（どのタスクの結果報告か）・`holder`（`owner:choose`・`owner:confirm`・タスク番号・リマインダー番号）・`text`・`settled`（閉じた時刻か無し）。同じ元を持つ質問は 1 つと数え、どれを閉じても全部閉じる。
- **Goal**: 今の `nodes/goal.py` のフィールド（`id`・`status`・`source`・`parent`・`due` など）。
- **Area**: 終わりの無い分類（タスク fcc86a でフィールドを決める。目標のフィールドに混ぜず、別の型にする）。
- **State**: 自分の状態は今の 6 つ（`queued`・`working`・`waiting`・`done`・`dropped`・`failed`）。画面の状態は A2A・MCP に揃えた 5 つ（`working`・`input_required`・`completed`・`canceled`・`failed`）。対応表と「閉じたか」を芯の 1 か所に置く。

## 5. 状態の遷移

自分の状態は、タスクを指す行を時刻の順に当てて決める（今の `ledger.build` の 212〜250 行と同じ。変えるのは 7 の手順 3 以降）。

- 始まり: `ask` の行の `status` で、`sent` → working・`queued` → queued・`failed` → failed。
- working にする: `handed`、その場で受けた `taken`、`resumed`（waiting からだけ）。
- waiting にする: `waiting`。
- 閉じる: `withdrawn` → dropped、`forwarded` → done（回した印付き）、`deliver` → done。ただし `deliver` のうち、次の 2 つは閉じない。届かなかった結果報告の行（`status` が `failed`）と、回した先の答えを回した元へ返す行（`--deliver --for <回して閉じたタスク>` で書き、`for` のフィールドを持つ。回した元はもう閉じている）。
- 閉じた後は `note` の数だけを数え、状態は変えない。
- 引き継ぎで写した行（`copied`）は数えない。

木の状態: 自分の状態が閉じていても、木の下（子と続き）に閉じていないタスクか、閉じていない持ち主の質問か、閉じていないリマインダーが在れば、閉じていない物の中の状態を繰り上げる（順は input_required → working → failed。複数あれば、この順で先に在る状態を採る）。ここで「閉じていない」は、自分の状態が `done`・`dropped`・`failed` のどれでもないこと（自分の状態の `failed`＝出したときに断られた物は閉じている）。繰り上げ先の画面の `failed` は別の物で、自分の状態が `queued`・`working` のタスクを受けた部署が結果報告せずに畳まれた時に当てる。今の `board.rollup` の決まりで、`--todo` もこれに揃える（7 の手順 3）。

失敗の扱い（タスク 2816d3。司令塔が案 A に決めた）: 出したときに断られた（`ask` の `status` が `failed`）タスクは、打った会話がその場で知って打ち直すので、閉じた物と見て「失敗」に出さない。「失敗」は、受けた部署が結果報告せずに畳まれた物だけ。打ち直されずに残った物を拾うかは 2816d3 で決める。

## 6. 不変の条件と試験

芯の決まりを、次の不変の条件として書き、性質の試験（入力のログをたくさん作って、全部で条件が成り立つかを見る試験）で守る。

1. 射影は行の集まりだけで決まる: 同じ行を 2 度足しても（2 つの受信箱に同じ行が在っても）、行の並びを時刻の順に並べ直しても、射影は変わらない。
2. 閉じたタスクは閉じたまま: 閉じる行の後にどの行（`note` を除く）を足しても、自分の状態は変わらない。
3. 親子は木になる: 親をたどって輪にならず、どのタスクもちょうど 1 つのルートから届く。
4. 開いている物を下に持つタスクは完了でない: 木の下に閉じていないタスク・質問・リマインダーが在るタスクの木の状態は、completed でも canceled でもない（c4776f）。
5. 「閉じたか」の答えは 1 つ: `--todo` の開いているか・`--board` の木の状態・待ち受けとフックが使う開いているタスクの並び（今の `closed_ids`・`open_asks`）が、同じタスクに同じ答えを出す。
6. 同じ質問は 1 つ: 写しと元は 1 つの質問として数え、どちらかを閉じると、どの画面にも出ない（327e3d）。閉じた質問は `--board` のどのセクションにも、`--todo` にも出ない。
7. `--board` で、どのタスクもちょうど 1 つのセクションに出る（「完了」か、どれかの目標の木か、どれかの領域のまとまりか「領域未設定」。fcc86a の前は「目標なし」）。
8. 目標の並びには終わりの在る物だけが出て、領域は出ない（fcc86a）。
9. 出したときに断られただけのタスクは「失敗」に出ない（2816d3）。
10. 書く行の種類は全部、行の種類の一覧とログのスキーマ（`dispatch/schemas/ledger.schema.json`）に在る（今の `test_ledger.py` の `Catalog` の試験。続ける）。

試験の作り: 標準ライブラリの `random` に種（seed）を渡して、行の種類の小さな文法（タスクを出す・渡す・待つ・回す・結果報告する・質問を書く・閉じる・中止する）から行の並びを作り、種ごとに全部の条件を確かめる。崩れた種は試験の出力に出し、その種で同じ並びを作り直せる。hypothesis（Python の性質の試験の定番）は使わない。works-dispatch の試験は標準ライブラリだけで回っていて、CI に新しい依存を足す益が、種を固定した自前の生成より大きくない。試験は手元で回さず CI に任せる（ルートの CLAUDE.md の「試験」）。

## 7. 境界と移し方

### 置き場

`works-dispatch/dispatch/taskcore/`（フォルダのパッケージ）。中は役目で分ける: `rows`（行の型と一覧）・`tasks`（タスクの射影）・`states`（状態と閉じたか）・`questions`（質問と担当者）・`goals`（目標・領域・割り振り）・`reminders`・`views`（`--todo` と `--board` に渡す射影）・`types`。

別のプラグインやリポジトリに分けない。部品の整理の設計（[docs/specs/2026-12-06-parts-and-boundaries-design.md](../../../docs/specs/2026-12-06-parts-and-boundaries-design.md)）の結論のとおり、プラグインの間で import で寄せると、配った先で相手の版を探すことになり、版のずれを CI が見ない。使う側（my_notes の `tools/ask_notes.py` など）はログのファイルを直に読んでいて、芯の Python を import しない。

### 境界の検査

`works-dispatch/tach.toml` を足す（決まりは [docs/standards/module-boundaries.md](../../../docs/standards/module-boundaries.md) の 2〜4）。

- `source_roots = ["dispatch"]`、`forbid_circular_dependencies = true`、`exact = true`、`root_module = "allow"`。
- 芯のモジュール（`taskcore.*`）を `[[modules]]` に書き、`depends_on` には芯の中の物だけを書く。芯から流れ（`orders`・`gitx`・`herdr` など）を import すると赤になる。
- 芯の外（`orders.py` などの 60 余りのモジュール）は、今は `<root>`（どのモジュールにも入らないコードの集まり）に置く。`root_module = "allow"` では、`<root>` の import も検査され、`<root>` が読んでよい先を `depends_on` に書く。
- 今在る循環（`orders`・`landing`・`reorg`・`wake_hook` と、`nodes.accounts`・`wiring`）は全部 `<root>` の中なので、`forbid_circular_dependencies = true` を初めから付けられる。`<root>` を役目のモジュールに分けて循環を解くのは、部品の整理の設計の 3〜5（循環を解く・大きいファイルを分ける）で行う。
- 今の自前の検査（`dispatch/tests/fences.py` の D3。ノードが流れを読まない）は残す。D3 が見るのは `nodes/` で、芯は Tach が見る。

### 移し方

動きを変えない移し替えと、動きを変える直しを別の commit にする（タスクの「やること」）。

1. **動きを変えない**: `nodes/ledger.py`・`nodes/goal.py`・`nodes/remind.py` を `taskcore/` へ同じ名前のまま移し、import を直す。`tach.toml` を同じ commit で足す。置き場の役目ごとの名前（`rows`・`tasks` など）に分けるのは手順 3 で、まとめる関数を決めてから行う。
2. **動きを変えない**: `board.py` の I/O の無い部分（質問・状態・繰り上げ・割り振り・`model`・`pick`）と、`nodes/deliver.py` の `closed_ids`・`open_asks`・受信箱の場所の関数を芯へ移す。元のモジュールは移した名前を読み直して出し、呼ぶ側と試験は変えない。要約の頭書きと本文の読み取り（`deliver.front`・`open_items` など）は、結果報告の検査と同じ字の決まりで `nodes/deliver.py` に残し、芯は「要約のファイルから持ち主の質問の並びを返す関数」を引数で受ける。
3. **動きを変える**: 1 の重なった決まりを、芯の 1 つの関数にまとめる。`--todo`・`--board`・待ち受け・フックの答えがそろう。変わる所を commit のメッセージと CHANGELOG に並べる。実際には 2 つの commit に分けた。
   - 3 の 1: タスクを閉じる行の決まり（`closing`・`is_report`・`is_open`）を `taskcore/states.py` にまとめた。写した行（`copied`）を、待ち受けとフックの「閉じたか」でも数えなくなった。
   - 3 の 2（手順 4 の後）: 「開いているか」を `--todo` と `--board` でそろえた。閉じていない持ち主の問いを数える関数（`taskcore/questions.py` の `asking`）を両方が読み、閉じていないリマインダーを持つタスクを `--board` も閉じていないと見る。`--todo` の木のたどりを、輪が在っても届くタスクを全部たどる形にした。6 の性質の試験（1〜5・9。6〜8 は手順 5・6 で足す）を同じ commit で足した。
   - 失敗（出したときに断られた）タスクを開いていると見る案は、手順 4（タスク 2816d3）で、閉じた物（`--board` では取り消し）と決めたので採らない。
4. **動きを変える**: タスク 2816d3（失敗の扱い）を芯の上で直す。
5. **動きを変える**: タスク 327e3d（質問の番号と写し）を芯の上で直す。頭書きの `[[open]]` に、写した元の質問を指すフィールドを足す。
6. **動きを変える**: タスク fcc86a（領域）を芯の上で直す。ログに領域の行を足す。

## 8. 順番待ちのタスクとの順

仕組みの順番待ちに在るタスクのうち、芯の形に効く物は 7 の手順 3 の後に芯の上で作る。

- 2816d3（失敗）→ 327e3d（質問の番号）→ fcc86a（領域）の順。2816d3 は 5 の状態の決まりだけで済み、327e3d は質問の型、fcc86a はログの行の種類と画面のまとまりを足すので、小さい物から先にする。
- 74baba（知らせの切り替え）と b890b6（本文を Markdown で描く）はページ（`templates/board.html`）だけの直しで、芯に触らない。順は問わない。
- e7c495（`--land` のゲートの要点）は `land.py` の直しで、芯に触らない。順は問わない。
- a8b7bb（語）は済み（works-dispatch 0.187.0）。芯の状態の字と画面の語は用語集から取る。

## 9. 互換

- 入口のコマンド（`--ask`・`--deliver`・`--todo`・`--board`・`--settle`・`--goal` など）と、その引数・出力の形は変えない。
- ログの行の形は変えない。足すのは新しいフィールドと新しい行の種類だけ（質問の写しの元を指すフィールド・領域の行）。古い行は今のとおりに読む。my_notes の `tools/ask_notes.py` は `ask`・`note` の行の `id`・`ask`・`file`・`to.name` を読むので、これらは替えない。
- フィールドを足すので、古い版の works-dispatch（アカウントごとにキャッシュの版が違う）は新しいフィールドを読まずに今の振る舞いを続ける。新しいフィールドが無い行は、新しい版も今の振る舞いで読む。前の形を受け付ける期間は設けず、ずっと読む（替えるフィールドが無いので、外す物が無い）。

## 10. しないこと

- ログの保存先（JSON の行のファイル）を SQLite などに替えない。足すだけのログと射影の形は、Muse・A2A・MCP の Tasks の作り（出来事を残して状態を作り直す）と同じで、抜け穴の元ではなかった。
- 流れ（`orders.py`・`dispatch.py`）の分け直しと循環を解くことは、ここでは行わない（部品の整理の設計の 4・5）。
