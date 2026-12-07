# attention のコードの構成

attention のどのファイルが何を持ち、何に依存するかと、新しいファイルを置く場所の決まり。読むのは attention を直す人（見渡しの担当の部署）で、直す前にここで置き場と依存の向きを確かめる。
決まりの正本はリポジトリの標準 [部品の共有とモジュールの境界](../../docs/standards/module-boundaries.md)（決まり 5「ファイルは行数でなく役目で分ける」と、依存の向きを `attention/tach.toml` に書く決まり 2〜4）。`scripts/lib/` の中の依存の向きは `attention/tach.toml` が正本で、CI と軽い検査（`bash scripts/light-check.sh`）の `tach check` が外れた import と循環を赤にする。
2026-12-08 の持ち主の目標「大ブラッシュアップ、リファクタリング、責務の分離、メソッド分離、ファイル分離」と「しっかりメンテしやすい構成にリファクタリングしていこう」で、タスク 70d84c が書いた。分けた回は振る舞いを変えていない。

## 層と依存の向き

依存は上から下への一方向だけにする（入口 → 処理の部品 → 共用の部品 → 下回り）。下の層は上の層を import しない。図の `A → B` は「A が B を import する」の意味だけに使う（処理の順ではない）。

```text
スキル・コマンド（skills/*/SKILL.md・commands/*.md）が打つ
  ▼
入口（scripts/*.py。引数を読み、処理の部品を順に呼び、出す。誰からも import されない）
  catchup.py → catchup_ を略した fetch・judge・since・body・map・threads・switch・local・text・page・html と、changemap・outfile・ghcli
  whose-turn.py → turn・people・ghpage・ghcli・ghtext・outfile
  milestone-map.py → catchup_html・ghpage・ghcli・people・atomic
  what-am-i-doing.py → changemap・stance・ghtext・transcript・claude_auth・outfile
  reflect.py → catchup_html・changemap・transcript・claude_auth・atomic
  my-turn-prep.py → changemap・my_turn_record・fnv     my-turn-headless.py → my_turn_record・claude_auth
  project-dates.py → ghpage・ghcli     figure-check.py → changemap
  steps-prep.py → atomic・people・fnv（と my-turn-prep.py をパスで読む）
  steps-headless.py → claude_auth（と my-turn-headless.py・steps-prep.py をパスで読む）
  ▼
処理の部品（scripts/lib/。/catchup の役目ごと。読む先は attention/tach.toml の depends_on）
  catchup_page（ページの材料）→ catchup_text・catchup_local・catchup_threads・catchup_since・catchup_map・
                                catchup_body・catchup_judge・catchup_fetch・catchup_html
  catchup_text（文字の報告）→ catchup_threads・catchup_since・catchup_body・catchup_judge
  catchup_local（PR でない対象）→ catchup_map・catchup_body
  catchup_threads（指摘と CI）→ catchup_since・catchup_judge・catchup_fetch・changemap
  catchup_since（積まれている先と私の痕跡以降）→ catchup_judge・catchup_fetch・changemap
  catchup_map（変更の地図）・catchup_switch（--switch）→ catchup_fetch・changemap     catchup_body（本文）→ catchup_fetch・ghtext
  catchup_fetch（取得）→ catchup_html・turn・people・ghcli     catchup_judge（判定）→ turn・people・stance・ghtext
  ページを書く: catchup_html → catchup_fields（AI が書くフィールドの検査）→ catchup_code（変更点が指すコード）→ catchup_diff（差分の解析）→ changemap
                catchup_html → vscode_view（VS Code で開く）→ atomic
  ▼
共用の部品（scripts/lib/。2 つ以上のコマンドが使う）
  turn（PR のターン）→ people（関わる人）→ ghtext     ghpage（一覧を全ページ）→ ghcli・turn
  my_turn_record（/my-turn の記録）→ atomic
  ▼
下回り（scripts/lib/。ほかの部品を読まない。depends_on = []）
  ghcli（gh を呼ぶ）  ghtext（発言の読み）  changemap（変更の地図。「変更の枠」は現在のコードの抜粋に変更行の帯を付けた物、「木」は変更ファイルを周りの追跡ファイルの中に置いた木の表示で IDE の変更一覧と同じ形）  stance（立場）  transcript（会話の記録）
  atomic（書きかけを残さない書き方）  outfile（報告をファイルへ）  fnv（FNV-1a 32 ビットのハッシュ。Workflow の台本 my-turn-dig.js・dig-world.js 内の `fnv` 関数と同じ値を出し、写した引用の照合に使う）
  claude_auth（子の claude に認証を足す。正本はリポジトリのルートの `scripts/claude_auth.py` で、これは他のプラグインにもある写し。`scripts/shared-copies.py` が同一に保つ）

Workflow（workflows/*.js）: スキルが Workflow のツールで回す。ほかのファイルを読めないので 1 本に全部を持つ。
  my-turn-dig.js: my-turn-prep.py が材料を作り、my-turn-headless.py が `claude -p` で回す
  dig-lines.js・dig-world.js: steps-prep.py と steps-headless.py が回す（/check-world）
雛形（templates/*.html）: catchup.html・reflect.html・milestone-map.html。入口か catchup_html が材料を流し込む
```

`attention/tach.toml` の `source_roots` は `scripts/lib` だけで、入口（`scripts/*.py`）は誰からも import されない一番上の層として Tach の外に置いている（訳は tach.toml の頭）。

### 今ある例外（直していない）

- 入口から入口を読む形が 2 つ在る: `steps-prep.py` が `my-turn-prep.py` を、`steps-headless.py` が `my-turn-headless.py` と `steps-prep.py` を、ファイルのパスで読み込む。/check-world（`steps/world/` とこの 2 本）は持ち主の別のリポジトリ my_notes（別の部署を持つ会社のリポジトリ）で作り直し中で、Tach の外に置いている（tach.toml の頭）。作り直しのときに、共用する関数を `scripts/lib/` へ下ろす。
- `catchup_html`・`vscode_view` は /reflect と /milestone-map も使うのに、/catchup の部品の名前（と置き場）のままになっている（下の「新しいファイルを置く場所」の 2「2 つ以上のコマンドが使う部品は役目だけの名」に外れる。/catchup の接頭辞を持つか /catchup の部品の中に在る）。名前を替えると呼び手と試験の import も替わるので、changemap を分ける回に一緒に見る。
- `scripts/lib/changemap.py`（約 1170 行）は、差分の解析・変更の枠・手元の git・木の 4 つの役目を 1 本に持つ。/catchup・/what-am-i-doing・/reflect・my-turn-prep.py・figure-check.py が読み、試験（`tests/changemap-suite.py` など）がこの名前で読む。分けるなら呼び手の import も同じ commit で替える。

## 新しいファイルを置く場所

1. スキルやコマンドが打つ入口は `scripts/<コマンドの名>.py`。入口に置くのは、引数の読み・処理の部品を呼ぶ順・出力だけにする。判定や取得は `scripts/lib/` の部品にする。
2. `scripts/lib/` の名前で持ち主を示す: 1 つのコマンドだけが使う部品は `<コマンド>_<役目>.py`（例: `catchup_fetch.py`）、2 つ以上のコマンドが使う部品は役目だけの名（例: `people.py`・`turn.py`）。
3. `scripts/lib/` にファイルを足したら、同じ commit で `attention/tach.toml` に置き場と `depends_on` を手で書く（`tach sync` で写さない）。頼る先の無い部品にも `depends_on = []` を書く。
4. 入口から別の入口を読まない。2 つの入口が同じ関数を使うなら、その関数を `scripts/lib/` に下ろす。
5. 外のコマンド（gh・git・claude・code）を呼ぶ所は、判定の関数と分ける。判定の関数は値を受け取って値を返し、試験は偽の値を渡して確かめられる形にする。
6. works-dispatch に写しが在る物（`scripts/whose-turn.py` と `scripts/lib/` の `ghcli`・`ghpage`・`ghtext`・`outfile`・`people`・`turn`。写し先は `works-dispatch/dispatch/vendor/`）は、直したら写しも同じ commit で揃える。ファイルを足すと写しの組も増えるので、まずファイルの中の関数の分けで済むかを見る。
7. Workflow は `workflows/<名>.js` の 1 本。観点の文は `prompts/<名>.md` に書き、`node attention/scripts/gen-prompts.mjs` で台本の中へ生成する（手で直さない。`prompts/README.md`）。
8. ページの雛形は `templates/<コマンド>.html`。雛形の中の JS が DOM に触らない計算は `<script id="calc">` に置く（試験が node で呼ぶ）。
9. 試験はリポジトリのルートの `tests/`（点検の受け持ち）。attention の名前を動かしたときは、試験の import と差し替え（`mock.patch.object`）の当て先も同じ commit で合わせる。

## 守る線（分けるとき）

- 外から呼ばれる入口は替えない: コマンドの引数、スキルが打つファイルのパス（`scripts/*.py`・`workflows/*.js`）、ほかのプラグインと試験が import する名前。
- 部品を別のファイルへ移したときは、呼び手と試験が読んでいた名前を元のファイルから出し直してよい（例: `catchup_html.validate_fields` は `catchup_fields` が正本で、`catchup_html` は出し直すだけ）。試験は `mock.patch.object(<元のモジュール>, ...)` で差し替えるので、差し替えられている関数は、差し替える側と同じファイルに残す。
- 長い関数は 1 画面（約 50 行）で追える大きさを目安に、名前の付いた段に分ける。入れ物の dict を 1 つ返すだけの関数（`json_report` など）は、項目が並ぶだけなので長くてもよい。

## 分けた物

### /catchup の HTML の部品（`scripts/lib/catchup_html.py`、1494 行を 5 本に）

変わる訳の違う 4 つの物が 1 本に在った。分けた後の向き（下が上を読む）:

- `catchup_diff.py`: 差分の文字列を file ごとに解き、指摘の行の前後の抜粋を作る（差分の形が変わるときに直す）。
- `catchup_code.py`: 変更点と図の箱が指すコードを差分から引く（`catchup_diff` を読む）。
- `catchup_fields.py`: AI が書くフィールドと図の形の検査（ページの形の決まりが変わるときに直す。`catchup_code` で指した先の在るかを見る）。
- `vscode_view.py`: 描いたページを VS Code で開く所と、`/catchup setup` の VS Code の側（CLI・窓・拡張・Machine の設定）。VS Code と拡張の版が変わるときに直す。/reflect と /milestone-map も使う。
- `catchup_html.py`: ページを書く・index を組み直す・`setup` の入口・見本のページ。上の 4 本の公開の名前を出し直す。`setup` は VS Code の側の 4 つの段（`vscode_view` の `check_windows`・`no_server`・`ensure_extension`・`ensure_settings`）と見本を描く段に分けた。

### /whose-turn の報告（`scripts/whose-turn.py` の `report` 341 行・`pr_facts` 121 行）

写しの訳でファイルは分けず、関数を分けた。

- `report` は、走査と判定（`Scan`。取得・PR ごとと issue ごとの判定・範囲の数・死角の数を段ごとのメソッドに）、`--json` の組み立て（`json_report` と `_pr_item`・`_wait_item`）、文の報告（`text_report` と、`--all` の `_text_everyone`・自分だけの `_text_me`・`--materials` の `_text_materials`・行を組む `_pr_lines`・`_wait_lines`・`_issue_lines`）に分けた。前は入れ子の関数が外の変数を読み合っていたので、どの値がどこで決まるかが `Scan` の属性に集まった。
- `pr_facts` は、事実の種類ごとに `_intro_facts`（本文と規模）・`_request_facts`（レビュー依頼と未送信のレビュー）・`_decision_facts`（判定・CI 赤・main 未追従）・`_assignee_facts`・`_thread_facts`（未解決のスレッドの内訳）に分けた。並びは前と同じ。

### 入口と部品の長い関数（6 本。ファイルの中で段ごとに分けた）

- `my-turn-prep.py` の `prep`（151 行）: PR を引く `_pr_view`・見る範囲を決める `_pr_range`・指紋の `_fingerprints`・前の回との比べ `_compare_prior`・段 0 の足し `_stage0`。
- `catchup.py` の `report`（103 行）: ブランチ名で呼ばれたときの `report_branch_name`・PR か issue 1 件の `report_item`・裏で並べて取る `stacked_and_since`。
- `what-am-i-doing.py` の `render`（112 行）: セクションごとの `turn_lines`・`item_lines`・`commit_lines`・`local_lines`・`unseen_lines`。
- `my-turn-headless.py` の `main`（94 行）: 入力を書く `write_args`・`claude -p` の引数の `claude_argv`・返りを読む `summarize`。
- `catchup_map.render_map`（95 行）: 地図のセクションごとの `_sibling_lines`・`_tree_lines`・`_mention_lines`・`_new_file_lines`・`_changed_file_lines`。
- `catchup_switch.switch_branch`（80 行）: 切り替える先を決める `_target_branch` と、守りを通った後に切り替える `_switch`。

## 直す順（残り）

効き目が大きく、壊す余地の小さい物から。「長さ」は関数の行数。

1. 部品の長い関数: `catchup_judge.collect_events`（91 行）・`milestone-map.py` の `card_order`（83 行）・`whose-turn.py` の `formal_rows`（82 行）。
2. 重なった処理: 外のコマンドを時間の上限つきで呼ぶ小さな関数（`run`・`git`・`gh`）が、`changemap.py`・`reflect.py`・`my-turn-prep.py`・`what-am-i-doing.py` に別々に在る。上限の秒と失敗の返し方がそれぞれ違うので、寄せるときは呼び手ごとの違いを先に並べる。
3. `scripts/lib/changemap.py` を役目ごとに分ける（上の「今ある例外」）。`scripts/reflect.py`（約 1170 行）は、セクション（期間・設定のフォルダ・会話・git と GitHub・台帳・描く）が分かれているので、試験（`tests/reflect-suite.py`）が差し替える関数を見てから部品に下ろす。
4. /check-world の `steps-prep.py`・`steps-headless.py` は、my_notes の作り直しを待つ（上の「今ある例外」）。
5. `workflows/my-turn-dig.js`（1798 行）と `workflows/dig-world.js`（836 行）: ファイルには分けない。`my-turn-dig.js` の約 400 行は `prompts/*.md` から生成した観点の文で、手で直す所ではない。関数の分けは、空回しの試験（`tests/my-turn-dig-dry.mjs`）が本文の字を照合しているので、照合の表（`tests/my-turn-dig-map.json`）と一緒に直す別の回にする。
