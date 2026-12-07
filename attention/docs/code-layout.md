# attention のコードの分け方

attention の Python と JS を、どの役目ごとにどのファイル・関数へ分けたかと、その訳。読むのは attention を直す人（見渡しの担当）。
決まりの正本はリポジトリの標準 [部品の共有とモジュールの境界](../../docs/standards/module-boundaries.md)（決まり 5「ファイルは行数でなく役目で分ける」と、依存の向きを `attention/tach.toml` に書く決まり 2〜4）。
2026-12-08 の持ち主の目標「大ブラッシュアップ、リファクタリング、責務の分離、メソッド分離、ファイル分離」で、タスク 70d84c が分けた。振る舞いは変えていない。

## 守る線

- 外から呼ばれる入口は替えない: コマンドの引数、スキルが打つファイルのパス（`scripts/*.py`・`workflows/*.js`）、ほかのプラグインと試験が import する名前。
- 部品を別のファイルへ移したときは、呼び手と試験が読んでいた名前を元のファイルから出し直す（例: `catchup_html.validate_fields` は `catchup_fields` が正本で、`catchup_html` は出し直すだけ）。試験は `mock.patch.object(<元のモジュール>, ...)` で差し替えるので、差し替えられている関数は、差し替える側と同じファイルに残す。
- works-dispatch に写しが在る物（`scripts/whose-turn.py` と `scripts/lib/` の `ghcli`・`ghpage`・`ghtext`・`outfile`・`people`・`turn`。写し先は `works-dispatch/dispatch/vendor/`）は、ファイルを増やすと写しの組も増えるので、ファイルの中の関数の分けに留める。直したら写しも同じ commit で揃える。
- `workflows/*.js` はファイルに分けない。Workflow の台本はほかのファイルやモジュールを読めない（`workflows/my-turn-dig.js` の頭の注記）ので、1 本に全部を持つ。

## 分けた物

### /catchup の HTML の部品（`scripts/lib/catchup_html.py`、1494 行を 5 本に）

変わる訳の違う 4 つの物が 1 本に在った。分けた後の向き（下が上を読む）:

- `catchup_diff.py`: 差分の文字列を file ごとに解き、指摘の行の前後の抜粋を作る（差分の形が変わるときに直す）。
- `catchup_code.py`: 変更点と図の箱が指すコードを差分から引く（`catchup_diff` を読む）。
- `catchup_fields.py`: AI が書くフィールドと図の形の検査（ページの形の決まりが変わるときに直す。`catchup_code` で指した先の在るかを見る）。
- `vscode_view.py`: 描いたページを VS Code で開く所と、`/catchup setup` の VS Code の側（CLI・窓・拡張・Machine の設定）。VS Code と拡張の版が変わるときに直す。/reflect と /milestone-map も使う。
- `catchup_html.py`: ページを書く・index を組み直す・`setup` の入口・見本のページ。上の 4 本の公開の名前を出し直す。`setup` は VS Code の側の 4 つの段（`vscode_view` の `check_windows`・`no_server`・`ensure_extension`・`ensure_settings`）と見本を描く段に分けた。

## 直す順（残り）

効き目が大きく、壊す余地の小さい物から。「長さ」は関数の行数。

1. `scripts/whose-turn.py` の `report`（341 行）と `pr_facts`（121 行）: 1 つの関数が見出しごとの組み立てと出力を全部持つ。ファイルの中で見出しごとの関数に分ける（写しの訳で別のファイルにしない）。
2. `scripts/my-turn-prep.py` の `prep`（151 行）: 段ごとの関数に分ける。
3. 入口の長い関数: `catchup.py` の `report`（103 行）・`what-am-i-doing.py` の `render`（112 行）・`steps-headless.py` と `my-turn-headless.py` の `main`（113 行・94 行）。
4. 部品の長い関数: `catchup_map.render_map`（95 行）・`catchup_judge.collect_events`（91 行）・`milestone-map.py` の `card_order`（83 行）・`catchup_switch.switch_branch`（80 行）。
5. `scripts/reflect.py`（1169 行）と `scripts/lib/changemap.py`（1171 行）: セクション（期間・設定のフォルダ・会話・git と GitHub・台帳・描く／差分・枠・手元の git・木）はもう分かれている。ファイルに分けるのは、試験が差し替える関数を見てから決める。
6. `workflows/my-turn-dig.js`（1798 行）と `workflows/dig-world.js`（836 行）: ファイルには分けない（上の「守る線」）。`my-turn-dig.js` の約 400 行は `attention/prompts/*.md` から生成した観点の文で、手で直す所ではない。関数の分けは、空回しの試験（`tests/my-turn-dig-dry.mjs`）が本文の字を照合しているので、照合の表（`tests/my-turn-dig-map.json`）と一緒に直す別の回にする。
