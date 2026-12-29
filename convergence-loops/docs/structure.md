# convergence-loops の構成

このプラグインの置き場ごとの受け持ちと、`scripts/` のファイルの依存の向き、新しいファイルを置く場所の決まり。次に直す人が、どこを開けばよいかと、どこに足せばよいかを迷わないための文書。

用語:

- 手順書: 各スキルの `SKILL.md` と、その下の `references/*.md`。AI が読んでループを回す
- 検証器: ループの周ごとの記録（JSON）を検べるスクリプト（`scripts/<ループ>-record.py`）。手順書がコマンドの行で打つ。終了の値は 0（収束）・1（阻害要因あり。収束を妨げる物が残っている）・2（記録の不正。記録の形や型が壊れている）
- 部品: 検証器の入口が import するモジュール（`scripts/cli_base.py`・`scripts/record_types.py`・`scripts/record_common.py`・`scripts/record_publish.py`・`scripts/review_*.py`）。手順書からは打たない。下回りは、ほかのファイルから import されるだけで、自分は上を import しない側のこと

## 置き場ごとの受け持ち

```text
convergence-loops/
├── .claude-plugin/plugin.json   プラグインの名前・説明・依存（pr-review-toolkit）
├── README.md                    利用者向けの説明（英語）
├── REVIEW.md                    review-loop の観点の正本（手順書と役が、セクション名を鉤括弧で囲んで引く）
├── skills/<ループ>/             ループ 1 本ごとの手順書。SKILL.md が入口で、段ごとの詳しい手順は references/ に分ける
├── agents/                      ループが起動する役（judge・inspector・cold-reader など）の定義
├── scripts/                     手順書が打つスクリプト（検証器・照合・測り）と、その部品
├── templates/                   記録の雛形（検証器が通す見本。手順書が「この形で書け」と指す）
└── docs/                        直す人・変える人向けの文書（この文書・customize.md・ループの図と説明の loops.md・構造を変えるときに守る規律の loop-rules.md）
```

## scripts/ のファイルと依存の向き

```text
手順書のコマンドの行 ─→ run-python.sh ─→ 各入口（*-record.py・dep-names.py）
手順書のコマンドの行 ─→ comment-ratio.sh ─→ run-python.sh ─→ comment_ratio.py
run-python.sh ─source→ vendor/pick-python.sh

入口・部品                          import する先
review-record.py                 → review_checks.py・review_across.py・review_blockers.py・review_report.py・record_common.py・cli_base.py
review_checks.py                 → review_rules.py・record_common.py
review_across.py                 → review_rules.py・record_common.py
review_report.py                 → review_blockers.py・review_history.py・review_rules.py・record_common.py・cli_base.py
review_blockers.py・review_history.py → review_rules.py
review_rules.py                  → record_common.py
research-record.py・doctor-record.py → record_publish.py・record_common.py・cli_base.py
record_publish.py                → record_common.py・cli_base.py
record_common.py                 → cli_base.py
検証器の入口と、cli_base.py を除く部品の全部 → record_types.py（→ なし）
dep-names.py・comment_ratio.py   → cli_base.py
cli_base.py                      → （なし）
```

矢印は「呼ぶ・import する」の向き。向きは一方向（入口 → 処理 → 下回り）で、逆向きと循環は無い。`tach.toml` に同じ向きを書いてあり、Tach（import の向きを検査し、`depends_on` に無い向きと循環を赤にするツール）が CI と軽い検査で見る。

- `cli_base.py`（下回り。ライブラリの元）: 手順書が起動する Python の台本が共有する、記録もレビューも知らない部品。公開の名前は `__all__` に在る——出力を UTF-8 にする `utf8_output`・git の標準出力を読む `git_text`・JSON を読む `read_json`・一覧を上限つきで出す `print_list`・処理中の例外の traceback を一時ファイルに残す `save_traceback`・使えない入力を表す例外 `InputError`。終了の値は決めない（台本ごとに違うので、起動の口が `InputError` を受けて決める）。ほかを import しない
- `record_types.py`（下回り）: 検証器が読む記録の形。型（記録の TypedDict・状態や判定の語の Literal・識別子とパスの NewType）だけを持ち、値を作る所も確かめる所も持たない。使い方は下の「記録の読み方と型」
- `record_common.py`（下回り。ライブラリの元）: 3 本の検証器（`review-record.py`・`research-record.py`・`doctor-record.py`）が共有する土台。公開の名前は `__all__` に在る——終了コードの約束（0 は阻害なし・1 は阻害あり・2 は記録が不正）を守る `run` と `fail`・記録を読む `load`・列の書き忘れと、行の無い語を import の時に落とす表の組み立て `table_rows` と `require_words`・値の形を確かめる `require_*`（フィールドの名前を受け取る物は、無いときと中身が誤りのときを別の診断にする）。import するのは `cli_base.py` と `record_types.py` だけ
- `record_publish.py`（下回り）: `doctor-record.py` と `research-record.py`（診断のループ doctor-loop と調査のループ research-loop の検証器）の記録が同じ形で持つ項目の検査と、入口の本体 `publish_main`。`check_thickness` は厚みの値とその決め手・`check_gates` と `gate_blockers` は、検証器ごとのゲートの表〔`Gate` の行。ゲートは厚みに応じて通す検査のゲートで、行にはどの厚みから要るか・周ごとの判定を記録するか・要る整数のフィールド・省いたときに出す理由を書く〕を読んで確かめる・`check_sampling` は抜き取りが済みか該当なし+理由か・`check_convergence` は周の数と結末
- `review-record.py`（入口）: review-loop の検証器。引数を見て、部品の関数を順に呼ぶ。判定の中身は持たない（`review` は関数を順に呼び、終了コードを返す）
  - `review_rules.py`: 語彙の表の正本（素材・R1〜R4 の判定・問いの台帳〔人に聞く候補の一覧〕の種類と状態など）と、表だけで答えが出る小さな述語（`targets`・`is_open`・`settled_state_errors` など）。記録を読まず、印字しない
  - `review_checks.py`: 記録の不正（2）に倒す検査のうち、1 周の記録だけで決まる物。ディレクトリの読み込み・1 周の形（素材・R1〜R4・units・問いの台帳）
  - `review_across.py`: 記録の不正（2）に倒す検査のうち、前の周の記録が要る物。周をまたぐ突合（持ち越しの連鎖・defer 台帳・問いの台帳の連続性・出どころの実在）・stuck（同じ [block] が 3 周続いた）の振り分けの漏れ
  - `review_blockers.py`: 検査を通った記録から、阻害要因（1）と、その帰属（その阻害要因が、前の周から持ち越した未決の問いの答え待ちか）・連続 2 ラウンドの会計を数えて返す。印字しない
  - `review_history.py`: 全周の記録から、キー・問い・件数・scalar（周ごとの規模の数値。追加行の数など）の推移と、持ち越しの一覧の行を組んで返す。印字しない
  - `review_report.py`: 上の 2 つ（`review_blockers.py`・`review_history.py`）が返した物を並べて出し、人に聞く時かを言う
- `research-record.py`・`doctor-record.py`（入口）: review 以外のループ（research・doctor）の検証器。1 本の中に、表・`validate`（記録の形）・`blockers`（阻害要因）・`main` を、この順に持つ。`validate` はフィールドごとの検査（`_check_<フィールド>`）を呼ぶ順だけを持つ
- `dep-names.py`（入口）: 手順書が名前で呼ぶ、別プラグイン pr-review-toolkit のエージェントとコマンドが、そのプラグインに今も在るかの照合
- `comment-ratio.sh`（入口）: 差分の追加行に占める注釈の行数と比率（review-loop の手順書の P4 段が使う scalar。周ごとの規模の数値）を測る。引数を見て Python を選び、`comment_ratio.py` を起動するだけ。引数・出力・終了の値の契約はこのファイルの頭が正本
  - `comment_ratio.py`: 測る中身（git の差分を読み、Python は tokenize、C 系はコメントの行を数える）
- `run-python.sh`: 使える Python を選んで起動するシェルの共通の入口（手順書のコマンドの行と comment-ratio.sh が通す）
  - `vendor/pick-python.sh`: Python の選び方の本体。プラグインをまたぐライブラリ pick-python の写しで、直さない（正本はリポジトリの `libs/pick-python/pick-python.sh`。直すのは正本で、`python3 scripts/shared-copies.py --sync libs/pick-python/pick-python.sh` で配る。決まりはリポジトリの `docs/standards/shared-libraries.md`）。`run-python.sh` は、知らせに出すプラグインの名前（convergence-loops）・`--min` を省いたときの Python の版の下限（3.12）・選べないときの終了の値（127）を決めてこれを読むだけ

## 記録の読み方と型

`scripts/` の Python は全部、型の検査 mypy の strict で見る（設定は `mypy.ini`。回すのはリポジトリの `scripts/typecheck.sh`）。

1. 記録（JSON）は、読んだ時は形の分からない値（`object`）で受ける。フィールドの値を使う前に、`record_common.py` の `require_*` で確かめる。`require_*` は、確かめた値をその型で返す
2. 各検証器の `validate` は、全部を確かめてから、記録を `record_types.py` の型（`Round`・`ResearchRecord`・`DoctorRecord`）で返す。確かめた 1 件ごと（ユニット・問い・ノード・主張など）も、その検査がその型で返す。型への読み替え（`typing.cast`）は、確かめた関数の中で、その 1 件のフィールドを確かめた後にだけ書く
3. `validate` より後ろ（周をまたぐ突合・阻害要因・推移・印字）は、`record_types.py` の型だけを読む。フィールドの名前の打ち間違いは mypy が止める。`.get` の外れた名前は止まらないことが在るので、必ず在るフィールドは `[]` で読む
4. 型は TypedDict で書く。実行時は読んだ dict そのものなので、診断は記録のフィールドの名前と値をそのまま言える（dataclass に写すと、名前の対応が 1 段増える）
5. 状態・判定・種類の語は、`record_types.py` に閉じた型（`typing.Literal`）で書き、語ごとの意味と性質は各検証器の表に書く。2 つの語はいつもそろう——表に余る語は mypy が、表に足りない語は import の時の `table_rows` と `require_words` が止める（終了の値は 2）。表が語の並びだけで、語ごとの説明も要らないなら、`typing.get_args` で型から作り、並びを 2 度書かない。記録に無い値を落とすのは `validate`
   - 語で分ける分岐は `match` で書き、最後に `case never: typing.assert_never(never)` を置く。語を足すと、書き忘れた分岐を mypy が止める。1 つの語だけを見る所は `==` でよい（打ち間違いは mypy の strict が止める）
   - 語を足すときは、`record_types.py` の型に足し、軽い検査（`scripts/light-check.sh`）が赤にした表と分岐を埋める
   - 確かめるだけで、`validate` より後ろのコードが読まない語（制約の出典 `ORIGINS`・実行可能性 `FEASIBILITY` など）は、型を作らずに表だけで持つ
6. `NotRequired` のフィールドのうち、状態・判定が要求する物（`reason`・`from_round`・`resolution` など）の形は、要求するときだけ確かめる（どの値で要るかは表が正本）。`validate` より後ろは、状態を見てから読む。`options`・`depends`・`origin`・`scalars`・`weight`・`parent` は、在ればいつも確かめる。`materials`・`reviews`・`gates` に表に無い名前が在っても落とさず、中身も確かめないので、名前は表から引く
7. フィールドを足すときは、`record_types.py` の型と、それを確かめる検査を同じ commit で足す
8. 語を鍵にする表（`STATUS` など）の代入には、`dict[<語の型>, <行の型>]` の注記を書く。`table_rows` は注記から語の型を知るので、書かないと語の打ち間違いが止まらない。行は `lambda` の中で、列の名前を付けて作る（訳は `table_rows` の docstring）
9. 取り違えると黙って別の物を指す識別子とパスは、`typing.NewType` で字と分ける（`UnitKey`・`ClaimId`・`ClusterKey`・`RecordPath`・`RecordDir`、`comment_ratio.py` の `Base`・`RepoPath`）。字から作るのは、その字が何を名指すかが決まる所（`validate` の検査、入口、問いの種類の域が unit と分かった所）だけ。型が言うのは何の名前かだけで、名指す物が在るとは言わない（在るかは検査が別に見る）。診断の文に埋めるだけの字（`where`・`what`・`why`）には付けない
10. 値が在るか無いかで意味の変わる結果は、`(値 か None, 訳 か None)` の組で返さず、在るときの値と None に分ける。記録の中の「済んだ・該当しない」も、`status` で分かれる 2 つの型（`Sampled`・`NotSampled`）にする

## 起動で読む物

手順書は検証器を周のたびに打つので、起動で読む物は、その回に使う物だけにする。

- 1 つの関数だけが使う重い標準ライブラリは、その関数の中で import する（`cli_base.py` の subprocess・json・tempfile・traceback）。引く先を確かめる: `python3 -X importtime <台本> <引数>`
- 入口が読む自前のモジュールの数は、`import-lines.toml` に書いた数と同じでなければ、リポジトリの `scripts/import-lines.py` が軽い検査と CI で赤にする（減ったときも赤。訳はその台本の頭）。部品を足して数が増えたら、どの回にも要る物かを見てから数を上げる。標準ライブラリの数は、Python の版で変わるので見ない

## 小さな型と関数を作る線

本体の行を増やさないため、次の物は型や関数にせず、使う所に書く。

- フィールドが 2 個以下で、作る所も読む所も 1 か所で、取り違えを止める役（NewType・Literal・閉じた型）を持たない型
- 使う所が 1 か所で、名前が中身より多くを言わない関数。ただし、書き戻すと複雑さの線（ルートの `ruff.toml`）を超えるなら関数のまま置く

フィールド（継いだ物を除き、その型が自分で足す物）が 2 個以下でも残している型は、記録の JSON のフィールドの名前を型の検査が見ている物（`MaterialReply`・`ReviewReply`・`GateRound`・`NotSampled`・`DoctorRecord`・`ResearchRecord`）、語 → 性質の表の行で、列の書き忘れを止める物（`WRule`・`Kind`）、作る所か読む所が何か所も在る物（`Blocker`）、処理を持つ物（`_Asked`）、例外（`InputError`）。

## 新しいファイルを置く場所の決まり

1. 手順書が打つ新しいスクリプトは `scripts/` の直下に置く。名前はハイフンでつなぐ（`<ループ>-record.py`・`dep-names.py` の形）。Python は `run-python.sh` を通して打たせる
2. 検証器の部品（入口が import するモジュール）と、シェルの入口が `run-python.sh` で起動する Python の本体（`comment_ratio.py`）も `scripts/` の直下に置き、名前はアンダースコアでつなぐ（部品は import できるように。`comment_ratio.py` は import されないが、手順書が直に打たない物だと名前で分かるように部品の形にそろえる）。review の部品は `review_*.py` にする
3. 部品は、受け持ちを 1 つに決めて名前で分かるようにする（使う検証器で分け、1 本の検証器の中では、終了の値のどれを決めるかと、印字するかで分ける。例: 終了の値を決めない表と述語〔`review_rules.py`〕・記録の不正として 2 で止める検査〔`review_checks.py`〕・阻害要因を数えて返すだけの関数〔`review_blockers.py`〕・印字〔`review_report.py`〕）。入口に判定の中身を書かない
4. 足した・分けたファイルは、同じ commit で `tach.toml` に置き場と `depends_on` を書く（書き方はそのファイルの頭）。向きは 入口 → 処理 → 下回り の一方向にし、下回り（`cli_base.py`・`record_types.py`・`record_common.py`・`record_publish.py`・`review_rules.py`）から上を import しない
5. 部品は検証器から import して使う。ルートの検査（名前表の写しの検査 `tests/py/test_repo_code.py` と、被覆の包含の測り `tests/py/coverage_proof.py`）は、検証器が直にか間接に import する部品を自分でたどって数えるので、検査の側に部品の名前を並べた一覧は無く、部品を足しても検査を書き直す手は要らない（import せずにパスから読む部品は数えられない）
6. 部品は `scripts/` を `sys.path` に足さない。入口が自分の在り処を足してから import する。出力を UTF-8 にする関数（`utf8_output`）は、入口が、表を組む部品（`review_rules.py` とそれを読む物）より先に、自分の表を組むより前に呼ぶ（部品の import の時に出る診断を、cp932 などのコンソールでも書けるように）
7. 2 本以上の検証器が同じ処理を持つようになったら、`record_common.py` に 1 本にして寄せる（doctor と research の記録だけが持つ形は `record_publish.py`）。記録の言葉も終了の値も持たない処理（git・ファイル・出力）は `cli_base.py` に置き、名前を `__all__` に足す。写しは黙って割れる（`record_common.py` の頭の実測）
8. 関数は 1 画面（45 行ほど）で追える大きさにする。超えたら、記録のフィールドか出力の 1 まとまりごとに、名前の付いた関数に分ける
9. 手順書を足すときは `skills/<ループ>/references/` に置き、`SKILL.md` から指す（決まりはリポジトリの docs/standards/skill-authoring.md）。役は `agents/` に置く。記録の見本は `templates/` に置く

## 分けた経緯（2026-12-08、works-dispatch のタスク a06813）

- `review-record.py` は 1 本で 1235 行あり、表・検査・出力・入口が混ざっていた。直す人は、表の 1 行を足すときも検査の 1 行を直すときも、全体を読んで離れた所を探していた。分け方は「落とす（終了の値 2。`review_checks.py`。後に周をまたぐ突合を `review_across.py` に分けた）か・数える（終了の値 1。`review_report.py`）か・どちらでもない表か（`review_rules.py`）」で、終了の値の契約（上の用語の検証器の項）の線にそろえた——どの部品の誤りがどちらの終了の値に化けるかが、ファイルで分かる
- 表を 1 か所（`review_rules.py`）に寄せたのは、手順書・docs が「正本は `QUESTION_KINDS`」の形で表を名指すため。名指す先が 1 つのファイルに在れば、読む人は 1 つ開けば足りる
- ファイルに移すだけでは中の絡みが残るので、60〜150 行あった関数（各検証器の `validate`、review の `validate_questions`・`validate_against`・`blockers`・`history`・`main` など）を、記録のフィールドか出力の 1 まとまりごとの名前の付いた関数に分けた。呼ぶ順は分ける前のまま（どの検査が先に落ちるかで、出る診断が決まるため）
- 阻害要因を上限つきで出して 1 で終わる処理は、research・doctor（`publish_main`）と firstread に同じ形で在ったので、`record_common.exit_on_blockers` に寄せた
- 止める訳のキー（`--json` の `stop`）は、以前はモジュールの変数を印字の関数が書き換えていた。出力を別のファイルに移すと入口から見えないので、戻り値で返す形にした
- research・doctor・firstread の 3 本の検証器は 270〜460 行で、1 本に収まる大きさなのでファイルは分けない
- 振る舞いは変えていない。移した関数と表のコードは変えず、変えたのは import・関数の名前 2 つ（`_accounting` → `round_accounting`、`_print_blockers` → `print_blockers`）・止める訳の渡し方・関数の切れ目（`_check_*` などに分けた所と、入口の `main` から部品へ移した突合と印字）・関数の中の文字の定数を名前の付いた定数にした所（`NOTE_FRESH`）・`exit_on_blockers` への寄せと、docstring とコメントの中の指し先だけ。分ける前と後の検証器に、雛形とそれを 1 か所ずつ壊した記録（2,000 通りほど）を通して、標準出力・標準エラー・終了の値が全部同じことを確かめた（リポジトリの試験での突き合わせは、ローカルでは回さず main に入った後の CI が受け持つ）
- `comment-ratio.sh` は 256 行のうち 200 行ほどが、ヒアドキュメントに埋め込んだ Python だった。埋め込みのままでは、Python のファイル（`.py`）だけを見る検査（Tach・ルートの tests/ の名前表の写しの検査・`tests/value-rules.py`・起動の口の encoding の検査）に載らず、直す人もシェルと Python を同じファイルで読み分けていたので、`comment_ratio.py` に出した。起動の形は `python - <<PY`（標準入力）から `python comment_ratio.py`（ファイル）に変わり、Python の import の探し先の頭が、測る対象のリポジトリ（今のフォルダ）から `scripts/` に替わった。測る対象のリポジトリに `json.py` のような標準ライブラリと同じ名前のファイルが在っても、それを読み込まなくなる（前は読み込みえた）。出力と終了の値は、このリポジトリの差分で前と同じことを確かめた
- 使われていなかった表 SILENT_STATUS・OBSERVED_STATUS（表を読んでいたのは旧プラグイン graphloops の rules だけで、それが 2026-12-06 に消え、読む者が無くなった）を消した

## 複雑さと重なりを減らした経緯（2026-12-08、works-dispatch のタスク 08d24d）

- 業務改革の照合（その時点ではルートの `docs/reform/code-dirt.py`。ルートの `ruff.toml`・`.jscpd.json` の線で測る）で、複雑さの規則（ruff の C901。分岐の数が 10 を超える関数）に 5 本（`review_checks.py` の `_check_question_origin`・`_check_units`、`research-record.py` の `_check_claims`、`doctor-record.py` の `_check_nodes`、`firstread-record.py` の `blockers`）と、重なったコード 1 組（review と firstread の素材の検査の 8 行）が出ていた
- 複雑な関数は、1 件ずつの検査（`_check_node`・`_check_claim`・`_check_unit_key` など）と、まとめて数える所に分けた。`_check_question_origin` は、問いの種類の域（unit・material・review・none）ごとの検査を名前の付いた関数にし、域 → 関数の表 `_ORIGIN_CHECKS` から引く。表に無い域は前と同じく落ちる。`blockers` は、この周の記録だけで決まる物と前の周との突合で決まる物に分けた。doctor の採用候補の判定（推奨・条件付き）は 2 か所に写していたので、表 `ADOPTABLE` に寄せた
- 重なりは決まり 7 のとおり `record_common.check_material` に寄せた
- 分けた後の `review_checks.py` が 500 行を超えたので、周をまたぐ突合と stuck の振り分けの漏れを `review_across.py` に出した。線は「1 周の記録だけで決まるか、前の周が要るか」
- 振る舞いは変えていない。どの検査が先に落ちるかの順と、診断の文は前のまま

## 下回りを集め、関数を小さくした経緯（2026-12-27、works-dispatch のタスク 9685ad）

- `record_common.py` は、どの台本も使う下回り・3 本の検証器の土台・doctor と research だけが使う検査・review だけが使う検査を 1 枚に持ち、`dep-names.py` と `comment_ratio.py` は出力を UTF-8 にする関数のためだけにそれを読んでいた。記録を知らない物を `cli_base.py`、doctor と research だけの物を `record_publish.py` に分け、review だけの物は `review_checks.py` に移した（`require_fields` は同じ名前、`require_round` は `_check_round`、`check_material` は `_check_materials` の中）
- 上の経緯に出る `exit_on_blockers` は `record_publish.py` の中（`publish_main` の一部）に、`_rows` は `table_rows` に名前を替えて残る
- `review_report.py` は阻害要因を数える所・推移を組む所・印字を 1 枚に持ち、500 行の線まで数行だった。値を返すだけの関数（`review_blockers.py`・`review_history.py`）と印字に分けた（副作用を外側に寄せる、functional core, imperative shell の形）
- 値が表に在るかの検査と、配列の各項が object かの検査は、同じ形を検査ごとに書いていたので、`require_choice` と `require_objects` に寄せた
- 検査の結果を型（dataclass など）に変えて渡す形にはしていない。記録は検証器が読むだけで書き換えず、診断は記録のフィールドの名前と値をそのまま言うので、型に写すと名前の対応が 1 段増える
- 振る舞いは変えていない。どの検査が先に落ちるかの順・診断の文・終了の値は前のまま

## 型を付けた経緯（2026-12-27、works-dispatch のタスク 0f13e9）

- 上の経緯の「検査の結果を型に変えて渡す形にはしていない」を、診断がフィールドの名前をそのまま言う形は保って改めた。写し先を dataclass でなく TypedDict にすれば、名前の対応は増えずに、名前の打ち間違いを mypy が止める
- 表の列のうち、どこも読まない物（素材の状態の observed・R の判定の machine_written・問いの種類と判定語の note）を消した。読んでいたのは 2026-12-06 に消した graphloops だけで、note の中身は表の行のコメントに移した
- 前の周の記録が要らない検査は、1 周の記録の全部でなく、要る部分だけを受け取る形にした（`review_checks._Origins` など）。確かめ終えていないフィールドを、型の付いた値として読まないため
- 型が `str` と名乗るユニットと問いの `key`・問いの `origin` と、`list[str]` と名乗る `options` は、文字列でない値を記録の不正（2）で落とすようにした。前は通っていた（数で書いた `key` は、次の周に文字列で書いた同じ `key` と別の物として突合された）

## 語・識別子・結果の型を閉じた経緯（2026-12-28、works-dispatch のタスク 8512cb）

- 上の「型を付けた経緯」の時の決まり 5（語は `str` と書く）を改めた。`str` のままだと、比べる語の打ち間違いと、語を足したときの分岐の書き忘れを、試験でしか見つけられなかった。語の並びが型と表の 2 か所に在るのは、ずれた時に必ず止まる検査を付けて受けた
- `table_rows` は、列の値の組でなく、行を作る `lambda` を受ける形にした。前の形は列の型を見られず、問いの種類の域を打ち間違えても、その種類を使う記録が来るまで分からなかった
- 域 → 検査の関数の表 `_ORIGIN_CHECKS` は `match` に替えた。表に無い域を実行の時に落とす行は、型の検査が先に止めるので消した
- ゲートの返答 `GateReply` は 1 つの型のまま残した（ゲートは、cold-reader や rederiver のような、報告が通すべき検査）。型を分けるには、返答の中の値で種類を見分ける必要がある。省いた返答は `status`（not_applicable か not_run）で見分けられる。実際に走らせたゲートの返答には、その目印の `status` が無い。中身は、判定 1 つ（`verdict`）か、周ごとの判定の並び（`rounds`）のどちらかで、どちらを書くかは返答の値でなく、ゲートの表の行がゲートごとに決める
- 記録の読み方・出力・終了の値は変えていない。前の版と、壊した記録 3,134 件（試験が組み立てる物と、雛形を機械で 1〜2 か所壊した物）の標準出力・標準エラー・終了の値を比べて、違いは無かった。変わったのは、表の行の列を書き忘れたときと、表に語が足りないときの診断の文だけ（列の書き忘れは、行の名前でなく足りない列の名前を言う）。どちらも、プラグイン自身のソースが壊れているときにしか出ない

## 1 か所だけの小さな型と浅い関数を戻した経緯（2026-12-28、works-dispatch のタスク 83e881）

- 上の「小さな型と関数を作る線」に当たる型 4 個と関数 21 個を、使う所に書き戻した。`scripts/` の Python（`vendor/` を除く）は 3,352 行から 3,211 行、型は 32 個から 28 個、関数は 174 個から 153 個になった（型と関数は構文木で数えた）
- 戻した型: `comment_ratio.py` の `Comparison`（比べる 2 点。測る関数の引数にした）・`review_report.py` の `Blocked` と `_Stop`（終了コードと止める訳のキーを、`--json` が出す形のまま返す）・`review_rules.py` の `Deferred`（台帳は、確定した周と理由を言う句を持つ。読むのは診断の文だけだった）
- `reopened_without_evidence`・`dropped_questions`・`stuck_unlisted` は、違反の文の一覧を返し、呼ぶ側が 1 件目で落としていた。一覧の形は、2026-12-06 に消した graphloops が判定の受け付けで同じ規則を当てるための物だったので、その場で落とす形にした
- 振る舞い（どの検査が先に落ちるかの順・診断の文・終了の値）は変えていない

## JSON の出力を消した経緯（2026-12-28、works-dispatch のタスク 576135）

- `review-record.py` と `comment-ratio.sh` の `--json`（プログラムが読む JSON の出力）を消した。読んでいたのは 2026-12-06 に消した graphloops だけで、手順書はどちらにも付けていない
- 一緒に、`--json` だけが使っていた物を消した: 止めて人に聞く訳のキーの型 `StopKey` と、それを `review_report.py` から入口まで返す戻り値
- 付けないときの出力と終了の値は変えていない。`--json` を付けて打つと、どちらも 2 で終わる

## 使われていない引数 2 つを消した経緯（2026-12-29、works-dispatch のタスク 01f3ae）

- `comment-ratio.sh` の 2 つ目の引数（比べる相手の commit）を消した。比べるのは、いつも BASE と作業ツリー。手順書が打つのは前からこの形だけ。2 つ目を付けて打つと、使い方を出して 2 で終わる
- `dep-names.py` の、調べる置き場の引数を消した。調べるのは、いつもこのプラグインの全部。CI も README の打ち方も、前からこの引数を渡していない。付けて打つと 2 で終わる
- 付けないときの出力と終了の値は変えていない
- `convergence-loops/import-lines.toml` は、スクリプトごとに、起動で読み込むこのプラグインの Python モジュール(.py ファイル)の数を書く表で、リポジトリの `scripts/import-lines.py` が実際に起動し、数が違えば赤にする。`comment_ratio.py` の行は、前は HEAD と HEAD を比べる(差はいつも無い)形で測りを実行して数えていたが、これには消した 2 つ目の引数が要る。作業ツリーとしか比べられない形で測りを実行すると、その時の未 commit や未追跡のファイル次第でエラー(終了コード 2)になり、数の検査が関係の無い理由で落ちうる。そこで、測りは実行せずに `comment_ratio.py` を読み込むだけにし、それで読み込まれる自前のモジュールを数える形にした(数は前と同じ 1 で、`cli_base.py`)
