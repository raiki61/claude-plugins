# 用語集（works-dispatch の管理の言葉）

works-dispatch の画面（`--board`）・コマンドの出力・エラーの文・docs・スキル・役の本文で使う語の正本。画面と中で同じ物を同じ語で呼び、持ち主と AI と部署が読み替えなしで話せるようにする（タスク a8b7bb。持ち主「表示だけじゃなくて中の管理の言葉も統一してね」）。語を足す・替えるときはここを先に直す。

## 語の一覧

左が前の語、右が今の語。画面の語（タスク ca0132 で決めた物。`docs/board.md` の「画面の言葉」）を正にし、画面に出ない語も同じ線で決めた。

- 頼み → **タスク**。頼みの中で出した頼み・回した先 → **サブタスク**（画面の木の下の行）
- 頼み元 → **依頼元**、頼み先 → **依頼先**
- 受付・受付番号 → **タスク番号**（画面の行の右の列では「番号」。末尾 6 文字で呼んでよい）。足し（`--note` で後からタスクに足す文）・リマインダー（`--remind` で残す、後で見ることの印）・結果報告の番号は「足しの番号」のように、何の番号かを前に付ける
- 受付箱（会社ごとの `.git/company/` の置き場）→ **受信箱**
- 納品・納品の要約 → **結果報告**（する・した・済みの形もそのまま使う）
- 台帳（受信箱の `log.jsonl`。足すだけで書き換えない行の並び）→ **ログ**
- 残った疑問（結果報告の頭書き〔要約の先頭の、`+++` の行で囲んだ TOML〕の `[[open]]`）→ **未解決の質問**
- 状態の字（`--todo`・`--state`）: 順番待ち（そのまま）・動いている → **進行中**・答え待ち → **回答待ち**・済 → **完了**・取り下げ → **中止**・届かず → **失敗**
- 返事待ち・答え待ち → **回答待ち**。取り下げる → **中止する**（コマンドは `--withdraw` のまま）
- 目標の状態: 進行中・止めている → **一時停止**・済 → **達成**・やめた → **中止**
- 「あなたの番」 → **要対応**、単発の頼み → 領域（終わりの無い分類）ごとのまとまりに出すタスク（画面では領域ごとのまとまりと「領域未設定」。前の「目標なし」の箱は 2026-12-06 にやめた）

## 替えなかった語

- **担当者**: Jira・Backlog の画面の「担当者」（assignee）と同じ意味で使っているので、そのまま。
- **部署・窓口・受け持ち・担当・作業・司令塔・待ち受け**: タスクの管理の語でなく、会社の形（`.claude/company.toml`）の組織の名前。役の名前（担当・作業・窓口）は会社の形の値で、ここで替えると全部の会社の会社の形が要る。替えるなら別のタスクで、会社の形の持ち主が決める。
- **頼む**（動詞）: ふつうの日本語なのでそのまま（名詞の「頼み」だけ替えた。「依頼する」も使ってよい）。
- **結論・決め手・見直し・ブランチ**（結果報告の項目の名前）: ふつうの日本語なのでそのまま。

## 機械の名前は替えない

コマンドの引数の名前（`--ask`・`--deliver`・`--withdraw` など）と、ログの行の鍵（JSON の `kind`・`id`・`status` などの名前と、`ask`・`delivered` などの値）は替えない。

- 英語の名前で、画面にも持ち主の読む文にも出ない（出すときは上の語に訳す）。持ち主の困りごとは日本語の呼び名の食い違いで、英語の機械の名前ではない。
- 替えると、全部の会社の役の本文・フック・スキルの書き換えと、過去のログの行を読む互換の層が要る。古い名前を受け付ける期間を置いても、版の違う works-dispatch（アカウントごとにキャッシュの版が違う）が同じ受信箱を読み書きする間は外せない。費用に見合う益が無い。
- 標準とも合っている: A2A の TaskState（`TASK_STATE_WORKING`・`TASK_STATE_INPUT_REQUIRED`・`TASK_STATE_COMPLETED`・`TASK_STATE_CANCELED`・`TASK_STATE_FAILED`）と MCP の task の状態（`working`・`input_required`・`completed`・`cancelled`・`failed`）に、ログの行から毎回作り直すタスクの状態（射影。`docs/board.md` の「タスクの状態」）は既に揃えてある。

## 古い語も読む所

前の語で書いた物（過去のログの行・古い版の works-dispatch が書いた結果報告・人が手で打つ字）は、次の所で今の語と同じに読む。

- 結果報告の項目「残った疑問」: 会社の形（`.claude/company.toml`）の役ごとの設定 `deliver`（結果報告に必ず書く項目の名前の並び）に書いても、本文の見出しに書いても、「未解決の質問」と読む（`dispatch/nodes/deliver.py` の `ITEM_ALIASES`）。
- `--state` の前の字（動いている・答え待ち・済・取り下げ・届かず）: 今の状態に読む（`dispatch/taskcore/ledger.py` の `OLD_STATE_WORDS`）。
- 頭書きの無い古いタスクの題の決まり文句（「〜からの頼みです」「頼み: …」）: 題にしない（`dispatch/nodes/deliver.py` の `COVER_RE`・`LABEL_RE`）。
- `--goal-import` の todo.md の列「済」: 完了の列として読む（`dispatch/goals.py` の `DONE_COLUMNS`）。

## 調べた物

- A2A の仕様 https://a2a-protocol.org/latest/specification/ — 仕事の単位は Task（`id`）、状態は TaskState（`TASK_STATE_` に SUBMITTED・WORKING・INPUT_REQUIRED・COMPLETED・CANCELED・FAILED・REJECTED・AUTH_REQUIRED を付けた値）、結果は Artifact。
- MCP の Tasks https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks — 頼む側を requestor、受ける側を receiver と呼ぶ（依頼元・依頼先）。番号は task ID（`taskId`）、状態は working・input_required・completed・failed・cancelled、結果は `tasks/result` で取る。監査のために task の出来事をログに残すよう勧めている（Audit and Logging）。
- 日本語の画面の語（Jira の「担当者」「完了」、Notion の「未着手」「進行中」「完了」、Backlog の「課題」「担当者」、Asana の「タスク」「サブタスク」「受信トレイ」）は `docs/specs/2026-12-06-board-look-design.md` の 1 に URL と一緒に在る。

## 揃っていない所

works-dispatch の外（このリポジトリのルートの `CLAUDE.md`・`.claude/company.toml` の役の本文・ルートの `scripts/terms.py`、my_notes の `AGENTS.md`・会社の形・スキル）は、まだ前の語で書いてある。前の語の文も読み替えれば同じ物を指すので壊れはしないが、揃えるのは各リポジトリの持ち主の部署の仕事にする。CHANGELOG.md は過去の版の記録なので書き換えない。
