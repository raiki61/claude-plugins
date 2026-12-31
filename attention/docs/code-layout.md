# attention のコードの構成

attention のどのファイルが何を持ち、何に依存するかと、新しいファイルを置く場所の決まり。読むのは attention を直す人（見渡しの担当の部署）で、直す前にここで置き場と依存の向きを確かめる。
決まりの正本はリポジトリの標準 [部品の共有とモジュールの境界](../../docs/standards/module-boundaries.md)（決まり 5「ファイルは行数でなく役目で分ける」と、依存の向きを `attention/tach.toml` に書く決まり 2〜4）。`scripts/lib/` の中の依存の向きは `attention/tach.toml` が正本で、CI と軽い検査（`bash scripts/light-check.sh`）の `tach check` が外れた import と循環を赤にする。
2026-12-08 の持ち主の目標「大ブラッシュアップ、リファクタリング、責務の分離、メソッド分離、ファイル分離」と「しっかりメンテしやすい構成にリファクタリングしていこう」で、タスク 70d84c（works-dispatch が振った作業の番号）が書いた。以下の「タスク 710a18」「タスク e126e7」も同じく作業の番号で、中身は読まなくてよい。分けた回は振る舞いを変えていない。

## 層と依存の向き

依存は上から下への一方向だけにする（入口 → 処理の部品 → 共用の部品 → 下回り）。下の層は上の層を import しない。図の `A → B` は「A が B を import する」の意味だけに使う（処理の順ではない）。

```text
スキル（skills/*/SKILL.md）が打つ。bin/ の attention-open は会話が Bash から直に打つ（Claude Code が
有効なプラグインの bin/ を Bash のツールの PATH に入れる）
  ▼
入口（scripts/*.py。引数を読み、処理の部品を順に呼び、出す。誰からも import されない）
  catchup.py → outfile と、起動した口の本体を 1 つだけ（報告は catchup_report、--render は catchup_render、--setup は catchup_html）
  whose-turn.py → whose_turn_cli
  open-file.py（bin/attention-open の中身）→ open_file
  ▼
処理の部品（scripts/lib/。/catchup の役目ごと。読む先は attention/tach.toml の depends_on）
  catchup_report（報告の口。引数の語から対象を決めて振り分ける）→ catchup_item・catchup_local・catchup_fetch、--out のときだけ catchup_page・catchup_html・outfile
  catchup_item（PR か issue 1 件の報告）→ catchup_text・catchup_threads・catchup_since・catchup_map・catchup_local・catchup_body・catchup_judge・catchup_events・catchup_fetch・catchup_switch・changemap・localgit・ghcli、--out のときだけ catchup_page
  catchup_render（--render の口。フィールドを確かめて描く）→ catchup_html、PR のページのときだけ catchup_fetch
  catchup_page（ページの材料）→ catchup_text・catchup_local・catchup_threads・catchup_since・catchup_map・
                                catchup_body・catchup_judge・catchup_events・catchup_fetch・catchup_html・catchup_code・catchup_diff・changemap・extcmd・localgit・pagefile・people
  catchup_text（文字の報告）→ catchup_threads・catchup_since・catchup_body・catchup_judge・catchup_events・people
  catchup_local（PR の無いブランチ）→ catchup_map・changemap・extcmd・localgit
  catchup_threads（指摘と CI）→ catchup_since・catchup_judge・catchup_events・catchup_fetch・catchup_code・changeframe・filelang・gitdiff
  catchup_since（次の 4 つを取る。取り込み先〔この PR のマージ先ブランチ〕とそのブランチの PR、上に積む PR〔この PR の head ブランチがマージ先の PR〕、依頼先の候補〔GitHub が提案するレビュアー〕、自分〔gh にログインしている人。下の行の「私」も同じ〕の最後の発言・レビュー・push より後の commit とそれで変わったファイル）→ catchup_judge・catchup_events・catchup_fetch・localgit
  catchup_map（変更の地図）→ catchup_fetch・changemap・changeframe・filetree・fileoutline・filelang・gitdiff
  catchup_switch（--switch。ローカルのブランチを PR の head のブランチへ切り替える）→ catchup_fetch・localgit・gitremote・extcmd・filetree     catchup_body（本文）→ catchup_fetch・ghtext
  catchup_fetch（取得）→ catchup_diff・localgit・gitremote・turn・people・ghpage・ghcli・extcmd・pagefile     catchup_judge（判定）→ catchup_events・turn・people・stance・ghtext
  catchup_events（出来事の並び・私の最後の発言・行の整形の補助）→ people・ghtext
  catchup_node（取った PR・issue の型と、GitHub の答えをその型に直す読み）→ ghnode・localgit。上の行の部品の多くが読む（行には略した。どれが読むかは tach.toml）
  ページを書く: catchup_html → catchup_fields（AI が書くフィールドの検査）→ catchup_figure（図の形の検査）→ catchup_code（変更点が指すコード）→ catchup_diff（差分の解析）→ gitdiff
                catchup_html → vscode_view・pagefile・atomic
                catchup_pagetypes（ページに埋める JSON の形。型だけ。ほかを読まない）を、catchup_html・catchup_fields・catchup_code・catchup_diff・catchup_events・catchup_fetch・catchup_item・catchup_page・catchup_render・catchup_report が読む
処理の部品（scripts/lib/。名前にハイフンの在る入口の本体。理由は下の決まり 1）
  open_file（attention-open の本体）→ vscode_opener
処理の部品（scripts/lib/。/whose-turn の役目ごと。どれも works-dispatch の vendor/whose-turn/lib/ に写しが在る）
  whose_turn_cli（本体。引数を読み、全件を取って判定に渡し、報告の JSON を出す。--role は番号の PR だけを取る）→ whose_turn_open・whose_turn_posts・whose_turn_scan・whose_turn_report・turn・ghnode・ghpage・ghcli・outfile
  whose_turn_report（報告の JSON の形。全件と --role）→ whose_turn_scan・whose_turn_facts・whose_turn_signals・whose_turn_posts・people・ghtext
  whose_turn_scan（取った全件の判定。対象の人の段・返していないメンション・担当・走査の上限を集める）→ whose_turn_tiers・whose_turn_signals・whose_turn_posts・people
  whose_turn_facts（行に添える事実）→ whose_turn_signals・whose_turn_posts・turn・people・ghpage・ghtext
  whose_turn_tiers（信号を人ごとにまとめて 4 段に分ける）→ whose_turn_signals・whose_turn_posts・turn・people
  whose_turn_signals（PR 1 件から立つ、誰のターンかの信号）→ whose_turn_posts・turn・people・ghtext
  whose_turn_posts（発言・メンション・時刻と表示の幅の読み）→ people・ghpage・ghtext
  whose_turn_open（open な PR と issue・リアクションの問いと、GitHub の答えを直す型）→ ghnode・turn・people。上の 7 本がどれも読む（行には略した）
  ▼
共用の部品（scripts/lib/。2 つ以上のコマンドか、下の行に書いた 1 つのコマンドが使う）
  turn（PR の今の番。次に誰が動くかの判定）→ people（関わる人）・ghtext・ghnode     ghpage（一覧を全ページ）→ ghcli・ghnode
  ページ（/catchup が使う。vscode_opener は attention-open も使う）:
    vscode_view（描いたページを VS Code で開く）→ vscode_opener（フォーカスを取らずに開く拡張との受け渡しと、~/.vscode-server の場所）→ atomic・pagefile
    vscode_view → extcmd（code の CLI を走らせる）・jsonc（注記の有る設定のファイル）・atomic
    pagefile（ページの置き場 ~/.cache/attention/<コマンド>/・<script> に埋める JSON・file 名の字。ほかを読まない）
  変更の地図（/catchup が使う）:
    changemap（ローカルの git の答えで木と変更の中身のセクションを組む）→ changeframe・filetree・fileoutline・filelang・gitdiff・localgit
    changeframe（「変更の枠」＝現在のコードの抜粋に変更行の帯を付けた物を描く）→ gitdiff・filelang・eawidth
    filetree（「木」＝変更ファイルを周りの追跡ファイルの中に置いた表示。IDE の変更一覧と同じ形）→ filelang・eawidth
    fileoutline（新しいファイルの先頭のコメントと骨組み）→ filelang
  ▼
下回り（scripts/lib/。ほかの部品を読まない。depends_on = []。ghtext だけは ghnode の型を読む）
  ghcli（gh を呼ぶ）  ghnode（GitHub の答えを直す型。GitHub の答えを読む部品の多くが読む。上の行には turn・ghpage・catchup_node・whose_turn_open のほかは略した。どれが読むかは tach.toml）  ghtext（発言の読み）  stance（立場）
  filelang（拡張子ごとの表）  outfile（報告をファイルへ）
  ▼
プラグインに依らない部品（scripts/lib/kit/。ライブラリの元。`from kit import localgit` の形で読む。上の図では kit. を略した。kit の外を読まない）
  extcmd（外のコマンドを上限の秒つきで 1 回走らせる。起動できない・時間切れを例外にせず値で返す）
  localgit（git を呼び、ブランチ・commit・変わったファイルを問い合わせる）→ extcmd     gitremote（remote の URL の owner/name）→ localgit
  gitdiff（diff の本文の読み）  eawidth（東アジア幅の桁）  atomic（書きかけを残さない書き方）  jsonc（注記の有る JSON の読みと、注記を残した key の足し）

雛形（templates/）: catchup.html と、ページの JS の部品 catchup/*.js。catchup_html の page_template が部品を差し込んで 1 枚にし、build_html が材料を流し込む
  ページの JS の部品（下の行の部品が上の行の名前を読む。逆の向きは 3 つだけ: graph → points の showPop・code → changes の selectView・about → toc の isWide。どれも、押した時か main が組む時に呼ぶ）:
    calc（DOM に触らない計算の関数をまとめたオブジェクト CALC。ほかの部品は CALC.関数名 で呼ぶ）
    data（材料の読み）  dom（要素を組む。ライブラリの元）
    text（字・Markdown・リンク）  figure-parts（図の枠・前後の印・コマ送り）
    code（差分の描き方・コードの窓）  graph（箱と線）  points（変えたことの並びと、札〔図の箱や線を押すと横に出る小さな枠。そこに結んだ変更を並べる〕）  figures（ほかの図の形と、形の名前から描く関数への表 FIGURES）
    about・now・threads・changes・toc（セクション 1 つずつ。要素か null を返す）
    main（上から順にページへ足す）
  型の検査だけが読む物（ページには入らない）: page-data.d.ts（材料の形。catchup_pagetypes から作る）・parts.d.ts（部品どうしで渡す値の形と、埋め込んだライブラリの口）・tsconfig.json
VS Code の拡張（vscode-opener/）: package.json・extension.js。Remote-SSH の先の VS Code で動き、vscode_opener が書き出した「このファイルを開いて」の依頼のファイルを読んで、
  フォーカスを取らずに開く（描いたページと、attention-open が頼むホームの下のファイルと行）。/catchup setup が vscode_opener で vsix に詰めて入れる（marketplace には出さない）
```

ほかの場所の正本の写しは、`scripts/run-python.sh` が読む Python の選び方の本体（正本 `libs/pick-python/pick-python.sh`）を `scripts/vendor/pick-python.sh` に置き、手で直さない（リポジトリの標準 [プラグインをまたぐライブラリ](../../docs/standards/shared-libraries.md)の決まり 5・6）。
`attention/tach.toml` の `source_roots` は `scripts/lib` だけで、入口（`scripts/*.py`）は誰からも import されない一番上の層として Tach の外に置いている（訳は tach.toml の頭）。

## 起動で読む部品の数

入口が起動で読む自前の部品の数を、口ごとに `attention/import-lines.toml` に書く。書いた数と違えば、減っていても、軽い検査と CI が赤にする（数え方はリポジトリの `scripts/import-lines.py`）。

- 口や引数で要否の決まる部品は、ファイルの頭でなく、使う関数の中で import する（`catchup_report` が `--out` のときだけ `catchup_page` を読む、など）。どの回も使う部品は頭に書く。関数の中の import も `attention/tach.toml` に書く。
- 型の注釈にだけ使う名前は `if TYPE_CHECKING:` の下で import する（`catchup_pagetypes` は、どの口も実行時には読まない）。
- `Sink.keep` のように例外を受ける所の中で初めて読む部品は、その前に 1 度読んでおく（部品が壊れていることが、組めなかった訳に紛れないように）。

## 値の型

字で渡す値の取り違えを、型の検査（mypy の strict。`attention/mypy.ini`。試験も同じ）が止める形にする。形は gates の「値の型」（gates/docs/hooks-layout.md）と同じ。

- 値と、値を返せなかった訳は、`(値, 訳)` の組でなく別の型で返す（`catchup_switch` の `Branch | Refused`、`vscode_view` の `ReadSettings | Unusable`）。いつも揃って在るか揃って無い値は、1 つの名前付きの組にして、無いときは全体を `None` にする（`catchup_events.Anchor`、`catchup_since.After`、`changemap.ChangeTree`、`catchup_map.PrDiff`、`catchup_switch.Here`）。
- 引数の指す先は、種類ごとの型の和で持つ（`catchup_fetch` の `Item | NoTarget`）。種類の字と中身を組にしない。
- attention が決めた語のどれかを取る値は `typing.Literal` の型を付け、語の一覧の隣に置く（ターンの種別 `whose_turn_signals.Signal`、依頼の種別 `turn.RequestKind`、出来事の種類 `catchup_events.EventKey`、ページの字は `catchup_pagetypes`）。GitHub が決める語（PR の状態・レビューの判定など）は GitHub が増やすので `str` のままにする。
- 語や型で分ける関数は、どの分岐でも値を返す形にし、書き忘れを mypy の missing return で止める。`typing.assert_never` は 3.11 からで、配布の下限の 3.9 に無い。
- 並べて渡す識別子は、値の生まれる部品で型を分ける: `kit/localgit` の `Top`（作業場のルート）・`Branch`・`Oid`（commit）、`catchup_node.Email`、`catchup_threads` の `RunId`・`JobId`（どれも `typing.NewType`）。リポジトリは持ち主と名前を並べず `ghnode.Repo` で渡し、`owner/name` の字は出す所で `.slug` にする。人の login には付けない（比べる相手がどれも login で、取り違える別の字が隣に無い）。

## 新しいファイルを置く場所

1. スキルが打つ入口は `scripts/<コマンドの名>.py`。入口に置くのは、引数の読み・処理の部品を呼ぶ順・出力だけにする。判定や取得は `scripts/lib/` の部品にする。
   名前にハイフンの在る入口（`whose-turn.py` など）は `import` 文で読めず、パスから読むと中の型が型の検査に見えない。試験が中の関数を呼ぶ物は、本体を `scripts/lib/` の `_` 区切りの同じ名（`whose-turn.py` は、`whose_turn_` の部品の並びに合わせて `whose_turn_cli.py`）に置き、入口は docstring と起動だけにする。
2. `scripts/lib/` の名前で持ち主を示す: 1 つのコマンドだけが使う部品は `<コマンド>_<役目>.py`（例: `catchup_fetch.py`）、2 つ以上のコマンドが使う部品は役目だけの名（例: `people.py`・`turn.py`）。使うコマンドが 1 つに減った部品（`ghpage`・`gitremote`・`pagefile`・`changemap` など）は、コマンドに依らない役目のままなら名前を替えない。
   プラグインに依らない部品（PR のターンや /catchup の決まりを知らず、値を受け取って値を返す物）は `scripts/lib/kit/` に置き、公開の名前を `__all__` に書き、ほかの名前は `_` で始める。kit の部品は kit の外を import しない。2 つ目のプラグインが同じ物を要ると分かったら `libs/` へ切り出す（リポジトリの標準 [プラグインをまたぐライブラリ](../../docs/standards/shared-libraries.md)の決まり 1・4）。
3. `scripts/lib/` にファイルを足したら、同じ commit で `attention/tach.toml` に置き場と `depends_on` を手で書く（`tach sync` で写さない）。頼る先の無い部品にも `depends_on = []` を書く。
4. 入口から別の入口を読まない。2 つの入口が同じ関数を使うなら、その関数を `scripts/lib/` に下ろす。
5. 外のコマンド（gh・git・claude・code）を呼ぶ所は、判定の関数と分ける。判定の関数は値を受け取って値を返し、試験は偽の値を渡して確かめられる形にする。
6. works-dispatch に写しが在る物（`scripts/whose-turn.py` と `scripts/lib/` の `ghcli`・`ghnode`・`ghpage`・`ghtext`・`outfile`・`people`・`turn` と、名前が `whose_turn_` で始まる部品。写し先は同じリポジトリの `works-dispatch/dispatch/vendor/whose-turn/`。部品はその下の `lib/`）は、直したら写しも同じ commit で揃える。ファイルを足すと写しの組も増えるので、まずファイルの中の関数の分けで済むかを見る。
7. ページの雛形は `templates/<コマンド>.html` に、自分で書くページの JS は `templates/<コマンド>/<役目>.js` に置き（埋め込むライブラリは雛形に残す）、雛形の `/*__PART__ <役目>.js*/` の行で差し込む（描いたページは 1 枚で完結する）。部品は、別の `<script>` に入る `calc.js` を除いて、差し込みの並びの順に 1 つの関数の中へ入り、名前を共有する。ページへ足す・聞き耳を立てるなどの順のある手は `main.js` に置き、ほかの部品は、呼ばれて要素を返す関数にする（押した所の札のように、ページに 1 つだけの物の聞き耳は、その物の部品に置く）。DOM に触らない計算は `calc.js` に置く（試験が node で呼ぶ）。`.js` に置くのは、汚れの照合（ルートの `scripts/code-dirt.sh`）と型の検査が `.html` の中の JS を見ないため。関数の引数の型は JSDoc（`/** @param {…} 名前 */`）で書く（下の「ページの JS の型」）。
8. 試験はリポジトリのルートの `tests/`（CI とルートの tests/ は点検の部署の受け持ち。点検の部署は、`.claude/company.toml` に定めた、この受け持ちを持つ Claude Code の会話）。attention の名前を動かしたときは、試験の import も、attention の担当が同じ commit で直す（差し替えの当て先のずれは型の検査が止める）。書き方は下の「試験」。

## 試験

試験も本体と同じ `attention/mypy.ini` の strict で見る。本体の関数の引数・返す値・フィールドが変わると、古いままの材料と偽物が、試験を走らせる前に止まる。

1. 試す本体は、`scripts/lib/` を `sys.path` に足して `import` 文で読む。パスから読まない（中の型が見えず、材料と偽物の間違いも見えない）。
2. GitHub の答えの材料は、`tests/gh_answers.py` の形（TypedDict）と、`tests/catchup_case_fixtures.py`・`tests/whose_turn_suite_fixtures.py` の `PrAnswer` などで答えの JSON を組み、本物の読みに通す（下の「外から来た JSON を型に直す入口」）。問いに取るフィールドを足したら、同じ形にも足す。
3. 本体の関数の差し替えは `tests/typed_fakes.py` の `swap(モジュール, 本体の関数)(偽物)` で書く。偽物の型を本体の関数の型と比べる。名前を字で受ける `mock.patch.object` は、標準ライブラリ（`subprocess.run` など）と定数だけに使う。
4. None になりうる値は `tests/typed_values.py` の `given`、正規表現の当たりは `found` で取り出す。
5. `Any`・`type: ignore` は、jsdom の答えのような形の決まらない物の受け口だけに置く。

## 外から来た JSON を型に直す入口

外のコマンドの答えとファイルの JSON は、読む入口で 1 度だけ、フィールドの決まった型（`dataclass(frozen=True)`）に直す。そこから先の判定と報告は、辞書を文字列の鍵で引かず、フィールドで読む。どの問いも取る鍵は `raw["鍵"]` で読むので、取り忘れは使う所でなく入口で `KeyError` になる。取らない問いの在る鍵は `raw.get` で読み、取らなければ型のフィールドの既定値になる（こちらの取り忘れは例外にならない）。フィールドの打ち間違いと引数の渡し違いは、型の検査（`attention/mypy.ini` の strict。`scripts/typecheck.sh` が回す）が止める。形は「検証せずに解析する」（Parse, don't validate https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/ ）に合わせた。

- GitHub の GraphQL の答え: `ghnode`（2 つのコマンドが同じ形で取る物。`answer` が字を 1 度だけ解く）と、問いごとの読み。`/whose-turn` は `whose_turn_open` の `read_pr`・`read_issue`・`read_reactions`、`/catchup` は `catchup_node` の `read_item`。
- `gh pr view`・`gh pr list` の `--json` と `gh api` の答え: `catchup_node` の `read_ends`・`read_stacked`・`read_line_counts`、`catchup_body.fetch_ref`。
- 描いたページに埋めた JSON（一覧を組み直すときに読み返す）: `catchup_html._entry`（返すのは下の `TypedDict`）。VS Code の拡張との受け渡しのファイルと `package.json`: `vscode_opener`。
- 型に直さない物: VS Code の Machine の設定（`vscode_view`）。中身は持ち主の設定の全部で、鍵は決められない。足す鍵の有る無しだけを、辞書のまま見る。

ページの JS へ渡す JSON は、自分で組んで自分で読み返す物なので、辞書のまま形だけを `catchup_pagetypes` の `TypedDict` に書く（鍵の打ち間違いは、Python の側は上の mypy が、JS の側は下の「ページの JS の型」の検査が止める）。`catchup.py --render` は版（`SCHEMA`）を見てから、この型として読む。
AI が書く JSON（`--render` のフィールドと図）は、形の間違いを全部並べて AI に返すのが役目なので、型に直さず、`catchup_fields`・`catchup_figure` が辞書のまま検査する。検査を通った後の形は、`catchup_pagetypes` の `PageFields` に書く。検査が受けるフィールドの名前と型の鍵が同じかは、`tests/catchup_html_shapes.py` が見る。

GitHub に取るフィールドを足すときは、問い（GraphQL）・型のフィールド・読みの 3 つを同じ commit で直す。両方のコマンドが取る物は `ghnode` に、片方だけが取る PR・issue のフィールドはその問いの隣の型に置く（発言・レビュー・スレッド・チェック・出来事のように入れ子の物は、片方だけが取るフィールドも `ghnode` の型に置く）。試験の PR と issue の偽物も、答えの JSON を組んで同じ読みを通し、型を直に組まない（読みの間違いが試験で見えるようにするため）。

## ページの JS の型

ページの JS は、TypeScript の `checkJs`（JS に JSDoc の注記で型を書き、検査だけをする。https://www.typescriptlang.org/docs/handbook/type-checking-javascript-files.html ）の strict で見る。Python が組む JSON の鍵を替えたのに JS が古い鍵を読む、在り得る null を見落とす、という間違いが、ページを描く前に止まる。回すのはルートの `scripts/js-types.sh`（軽い検査と CI）で、設定の土台はルートの `tsconfig.base.json`。

1. 材料の形は、Python の `catchup_pagetypes`（`PageData`）だけに書く。JS の側の型 `templates/catchup/page-data.d.ts` は、そこから `bash scripts/js-types.sh --write` が作る。手で直さず、Python の型を変えた commit に作り直した物を入れる（作り直し忘れは赤になる）。
2. 部品どうしで渡す値の形（図の配置・目次など）と、雛形に埋め込んだライブラリの使う口は `templates/catchup/parts.d.ts` に書く。
3. 必ず在ると分かっている要素（雛形に書いてある id など）は、`/** @type {型} */ (式)` で型を言い切る。その場しのぎの `any`・`@ts-ignore` は書かない。`any` は、入れ子の子を平らにする `el` の中と、押す処理の引数だけに在る。
4. 別のページの JS を見るときは、その部品のフォルダに、`tsconfig.base.json` を `extends` する `tsconfig.json` を置く（台本は git が追う `*/tsconfig.json` を全部回す）。Python の型から作る物が在れば、`scripts/js-types.sh` の `SHAPES` に 1 行足す。

VS Code の拡張（`vscode-opener/extension.js`）は見ない。Python から渡すページの材料を読まず、見るには VS Code と Node の型の部品が要る。

## 守る線（分けるとき）

- 外から呼ばれる入口は替えない: コマンドの引数、スキルが打つファイルのパス（`scripts/*.py`）、ほかのプラグインと試験が import する名前。
- 部品を別のファイルへ移したときは、呼び手と試験が読んでいた名前を元のファイルから出し直してよい（例: `catchup_html.validate_fields` は `catchup_fields` が正本で、`catchup_html` は出し直すだけ）。試験は `mock.patch.object(<元のモジュール>, ...)` で差し替えるので、差し替えられている関数は、差し替える側と同じファイルに残す。
- 出し直さずに呼び手を新しいモジュールへ向けるときは、試験の差し替えの当て先も同じ commit で新しいモジュールに替える。部品どうしは `localgit.git(...)` のようにモジュール名を付けて呼ぶ（`from kit.localgit import git` で読むと、試験が `localgit.git` を差し替えても、読んだ側には効かない）。
- 本体のコードは 1 ファイル 500 行以下・1 関数 50 行以下にする（持ち主の決め。2026-12-08、タスク 710a18）。超える物は、下の「目安の例外」に訳を書く。長い関数は名前の付いた段に分け、場合ごとに分かれた検査の並びは、場合から検査への表にする。試験は 1 ファイル 1000 行以下にする。

## 分けた物

### /catchup の HTML の部品（`scripts/lib/catchup_html.py`、1494 行を 5 本に。後で catchup_fields から catchup_figure を分けて 6 本）

変わる訳の違う 4 つの物が 1 本に在った。分けた後の向き（下が上を読む。逆は 2 つで、`catchup_fields` が `catchup_figure` を、`vscode_view` が `vscode_opener` を読む）:

- `catchup_diff.py`: 差分の文字列を file ごとに解き、指摘の行の前後の抜粋を作る（差分の形が変わるときに直す）。
- `catchup_code.py`: 変更点と図の箱が指すコードを差分から引く（`catchup_diff` を読む）。
- `catchup_fields.py`: AI が書くフィールドの検査（ページの形の決まりが変わるときに直す）。
- `catchup_figure.py`（2026-12-08、タスク 710a18 で `catchup_fields.py` の 568 行から分けた）: 2 種類の検査を持つ。1 つは図（figure）の形ごとの検査（`figure_errors`）。もう 1 つは図の検査の中で使う小さな検査で、`catchup_fields` もフィールドの検査に読んで使う: 文字（`label`）・知らないフィールド（`keys`）・色（`tone`）・前後の印（`phase`）・コードの指し先（`code_errors`。`catchup_code` で指した先が在るかを見る）。図の形を足すときはここだけを直す。長い 2 本は段に分けた: `catchup_fields.validate_fields`（79 行）は 1 つの文字・事実の並び・文字列の並び・図の並びの検査（`_text`・`_facts`・`_str_list`・`_figures_errors`）に、`_graph_errors`（60 行）は箱 1 つと線 1 本の検査（`_graph_node_errors`・`_graph_edge_errors`）に。
- `vscode_view.py`: 描いたページを VS Code で開く所と、`/catchup setup` の VS Code の側（CLI・窓・拡張・Machine の設定）。VS Code と拡張の版が変わるときに直す。/reflect と /milestone-map も使う。
- `vscode_opener.py`（2026-12-08、タスク e126e7 で足した）: フォーカスを取らずに開く拡張（`attention/vscode-opener/` の `package.json` と `extension.js`）との受け渡し（`~/.cache/attention/opener/` の下の動いている印・頼み・返事）と、拡張の vsix を作る所。拡張との受け渡しの形を変えるときは、`extension.js` と同じ commit で直す。頼みに項目を足すときは、拡張が生きている印（`alive/<pid>.json`）に書く頼みの版（`extension.js` の `PROTO`。今は 2）を上げ、新しい項目を使う呼び手は同じ数を `request_open` の `proto` に渡す（attention-open は `open_file.py` の `PROTO`）（2026-12-08、タスク 27f20b で版 2 にした。入れ直した後に窓を読み直していない窓は前の版のまま動き、黙って項目を読み捨てるため）。
- `catchup_html.py`: ページを書く・index を組み直す・`setup` の入口・見本のページ。上の部品（vscode_opener を除く 5 本）の公開の名前を出し直す。`setup` は VS Code の側の 4 つの段（`vscode_view` の `check_windows`・`no_server`・`ensure_extension`・`ensure_settings`）と見本を描く段に分けた。

### /whose-turn の報告（`scripts/whose-turn.py` の `report` 341 行・`pr_facts` 121 行）

このときは写しの組が増えるのを避けてファイルは分けず、関数を分けた（後にファイルも分けた。下の「/whose-turn の判定と報告」。今は `report` の 2 つの形が `whose_turn_report`、`pr_facts` が `whose_turn_facts` に在る）。

- `report` は、走査と判定（`Scan`。取得・PR ごとと issue ごとの判定・範囲の数・死角の数を段ごとのメソッドに）、`--json` の組み立て（`json_report` と `_pr_item`・`_wait_item`）、文の報告（`text_report` と、`--all` の `_text_everyone`・自分だけの `_text_me`・`--materials` の `_text_materials`・行を組む `_pr_lines`・`_wait_lines`・`_issue_lines`）に分けた。前は入れ子の関数が外の変数を読み合っていたので、どの値がどこで決まるかが `Scan` の属性に集まった。
- `pr_facts` は、事実の種類ごとに `_intro_facts`（本文と規模）・`_request_facts`（レビュー依頼と未送信のレビュー）・`_decision_facts`（判定・CI 赤・main 未追従）・`_assignee_facts`・`_thread_facts`（未解決のスレッドの内訳）に分けた。並びは前と同じ。

### 入口と部品の長い関数（6 本。ファイルの中で段ごとに分けた）

- `my-turn-prep.py` の `prep`（151 行）: PR を引く `_pr_view`・見る範囲を決める `_pr_range`・指紋の `_fingerprints`・前の回との比べ `_compare_prior`・差分の行数や消した試験などを数えて出力に足す `_stage0`。
- `catchup.py` の `report`（103 行）: ブランチ名で呼ばれたときの `report_branch_name`・PR か issue 1 件の `report_item`・裏で並べて取る `stacked_and_since`。2026-12-28 に、`report` とこの 3 つを入口の `catchup.py` から `scripts/lib/` へ移した: `report` と `report_branch_name` は `catchup_report.py`、`report_item` と `stacked_and_since` は `catchup_item.py`。`catchup.py` には、引数の読みと、起動する口の選びだけが残る（103 行は分ける前の数。タスク 072f46）。
- `what-am-i-doing.py` の `render`（112 行）: セクションごとの `turn_lines`・`item_lines`・`commit_lines`・`local_lines`・`unseen_lines`。
- `my-turn-headless.py` の `main`（94 行）: 入力を書く `write_args`・`claude -p` の引数の `claude_argv`・返りを読む `summarize`。
- `catchup_map.render_map`（95 行）: 地図のセクションごとの `_sibling_lines`・`_tree_lines`・`_mention_lines`・`_new_file_lines`・`_changed_file_lines`。
- `catchup_switch.switch_branch`（80 行）: 切り替える先を決める `_target_branch` と、守りを通った後に切り替える `_switch`（`_switch` は後にタスク c76d63 で戻した。下の「浅い関数を戻した」）。

### 変更の地図の部品（`scripts/lib/changemap.py`、1171 行を 9 本に）

差分の解析・変更の枠・ローカルの git・木・新しいファイルの骨組みが 1 本に在り、/reflect は remote URL の読み方 1 つのために、figure-check.py は桁の物差し 1 つのために全体を読んでいた。役目ごとに分け、呼び手は使う部品を直に読む（`changemap` が部品の名前を再公開せず、呼び手は部品のモジュールを import する）。

- `localgit.py`: git を上限の秒つきで呼ぶ `run`・`git` と、リポジトリ・ブランチ・commit・変わったファイルの一覧の問い合わせ。読み手の git の設定で形が変わらないための `DIFF_SANE`（diff の引数）と `CONFIG_SANE`（`run` が毎回足す `-c`）もここ。
- `gitremote.py`: origin の URL の末尾（owner/name）を読み、比べ、fork の URL に差し替える（/catchup と /reflect）。
- `gitdiff.py`: unified diff の本文を path ごとの hunk に分け、追加行・hunk の見出し・ほかの変更ファイルの名前の言及を拾う。git は呼ばない。
- `filelang.py`: 拡張子ごとの表（コメントの記号・散文か・枠の言語名）。
- `changeframe.py`: 「変更の枠」を描く（帯・畳み・飛び先・上限）。枠の数値の定数（仕様書のセクション 7 と同じ値）もここ。
- `filetree.py`: git の一覧（status・name-status・numstat）を木の材料に読み、木を描く。
- `fileoutline.py`: 新しいファイルの先頭のコメントと骨組み。
- `eawidth.py`: 東アジア幅の物差し（枠・木・figure-check.py が同じ物で数える）。
- `changemap.py`: 上の部品をローカルの git の答えで繋ぐ所だけ（枠のための diff の取り方 `frame_diff`・ローカルと commit の木 `working_tree`・`commit_tree`・変更の中身のセクション `frames_section`）。ローカルと commit の木が別々に持っていた行数の取り方は `_numstat` の 1 つにした。

名前の頭の `_` を外したのは、ほかのモジュールから呼ぶようになった 2 つ（`_ext` → `filelang.ext_of`、`_parent` → `filetree.parent_dir`）。

### 部品の長い関数（3 本。関数を、同じファイルの中で名前の付いた段〔処理のまとまりごとの関数〕に分けた。後にファイルごと移した物は、今の場所を添えた）

- `catchup_judge.collect_events`（91 行。今は `catchup_events.collect_events`）: 出来事を積む入れ物 `_Timeline` と、出どころごとの段（発言の `_spoken_events`・push の `_push_events` と誰の push に数えるかの `_pusher`・レビュー依頼の `_request_events`・受け渡しと参照の `_timeline_events`）。
- `milestone-map.py` の `card_order`（83 行。今は `milestone_graph.card_order`）: 材料（枠はマイルストーン 1 本ぶんの囲み、帯はその枠が左右に渡る列の範囲。線の向き・区画・枠の帯の幅・線のないカードの高さ）と置き方を持つ `_CardLayout`（座標と交差を出す `place`・最初の置き方に使う枠の順 `first_key`（帯の幅・左の列・高さで決める、重心で並べ替える前の順）・重心で並べ替える `barycenter`・枠を置く順 `frame_order`）。`card_order` には、並べ替えを繰り返して交差のいちばん少ない並びを採る所だけを残した。
- `whose-turn.py` の `formal_rows`（82 行。今は `whose_turn_signals.formal_rows`）: PR 1 件の `_Formal`（作者が止めている行 `blocking_rows`・依頼先の行 `request_rows`・依頼も止めている物も無いときの持ち主の行 `owner_row`）。works-dispatch の写しも同じ commit でそろえた。

### /reflect の材料と台帳（`scripts/reflect.py`、1165 行を 7 本に。2026-12-08、タスク 710a18）

入口に、期間と会話の読み・git と GitHub・/insights の控え・非公開の名前と番号・台帳・フィールドの検査が 1 本に在った。読む先（会話の記録・git と gh・設定のフォルダ・台帳のファイル）ごとに分け、入口は使う部品を直に読む（`reflect.py` が部品の名前を再公開しない）。試験（`tests/reflect-suite.py`）も、関数を持つ部品のモジュール名で読み、gh と git の呼び出しを偽物に差し替える `mock.patch.object`（対象は `run`・`repo_label`・`on_github`）は `reflect_github` に当てる。

- `reflect_sessions.py`: 期間の読み方・読む設定のフォルダとその欠けの注記・会話の記録の読み（人が打った会話と、人が直接の相手でない自動の会話の見分け、会話の記録から数える LLM のトークン数を返答ごとに 1 回）・繰り返しの数え方。文の切り詰め `clip` とホームの略記 `home_short` もここで、ほかの reflect_ が読む。
- `reflect_github.py`: 会話の作業フォルダのリポジトリ（worktree をまとめる）・commit・gh のアカウントごとの動きと、動きの一覧（GitHub の events は新しい 300 件まで）が期間の頭まで届かなかったときの、検索の API での補い。git と gh はここの `run`（`extcmd` の上）を通す。
- `reflect_assets.py`: Claude Code の /insights（会話の使い方を分析して報告を作るコマンド）が `usage-data/` に残した、会話ごとの要約（facets）と報告のページと、持ち物（入れたプラグインのコマンドとスキルの説明・指示のファイル）。
- `reflect_privacy.py`: 非公開のリポジトリの名前と番号を集める所と、AI の書いたフィールドへの漏れを見る所。
- `reflect_ledger.py`: 台帳の読み書き・`--decide`（`reflect.py --decide <id> <状態>` で台帳の提案 1 件の状態を open・adopted・dismissed・held に変える。台帳の状態を変える唯一の口）・提案の並べ方と台帳への足し。台帳の形の版 `SCHEMA` は、材料の形の版（`reflect.SCHEMA`）と別の物として持つ（台帳と材料は別々に形が変わる。今はどちらも 1）。
- `reflect_fields.py`: AI が書くフィールドの検査。提案 1 件と気づき 1 件の検査を `_proposal`・`_insight` に分けた。
- `reflect.py`: 入口・材料を 1 つにまとめる `collect`（数の行は `_counts`）・ページと台帳と日記を書く `render`。

ページの置き場・`<script>` に埋める JSON・file 名の字は、/reflect と /milestone-map が `catchup_html` の私用の関数（`_script_json`・`_safe`）と置き場（`cache_root().parent`）を借りていたので、共用の `pagefile.py` に下ろした。VS Code で開く口も `vscode_view` を直に読む。これで `catchup_html` を読むのは /catchup だけになった。

### /catchup の判定（`scripts/lib/catchup_judge.py`、649 行を 2 本に。2026-12-08、タスク 710a18）

出来事を時刻の順に並べる所と、その並びと PR の状態から判定する所が 1 本に在った。

- `catchup_events.py`: 出来事の並び（`collect_events`。発言・push・レビュー依頼・受け渡し）と私の最後の発言（`find_anchor`・`last_spoken`）、報告の行に使う整形の補助（`ts`・`hhmm`・`excerpt`・`name_of`・`thread_where`・`their_lines`）と出来事の種別（`SPOKEN`・`PUSH`・`EVENT`）。PR の状態は見ない。
- `catchup_judge.py`: CI と承認とレビューの状態・誰のターンか・私への依頼・未解決のスレッド（`threads_awaiting` も、`unresolved_threads` を読むのでここに残した）。`catchup_events` を読む。

呼び手（`catchup.py`・`catchup_since`・`catchup_threads`・`catchup_text`・`catchup_page`）と試験は、移した名前を `catchup_events` から読む（`catchup_judge` から再公開しない）。

### /milestone-map の地図（`scripts/milestone-map.py`、873 行を 3 本に。2026-12-08、タスク 710a18）

入口に、GitHub からの取得・事実を組む所・地図の形の計算・ページの HTML が 1 本に在った。GitHub を読む所と、読んだ事実だけで決まる計算と、ページの字を分けた。

- `milestone_graph.py`: 地図の形の計算。地図に載った issue どうしの線（`edges_of`）・輪（`cycles_of`）・クリティカルパス（`critical_path`）・描く線の削減（`reduce_edges`）・期日の列と列の中の段（`columns`）・線の交差を減らす並び（`card_order` と `_CardLayout`）・線の期日の逆転（`is_late`。止めている側の期日が待つ側より後ろの線かを返す）・マイルストーンの粒度の地図（`milestone_level`）。GitHub にもページの字にも触らない。
- `milestone_page.py`: 見出しの HTML（`body_html`）・ページのスクリプトへ渡す材料（`view`）・雛形への差し込み（`build_html`）。ページで選べる期間の上限 `SINCE_DAYS` もここに置き、入口は `milestone_page.SINCE_DAYS` を読み、その日数の中で閉じた issue だけを取る（別の定数は持たない）。
- `milestone-map.py`: 入口・GitHub からの取得（`fetch`）・事実を組む所（`build`。誰が進めているかの `doers` もここ）・保存先と画面に出す 1 行。

試験（`tests/milestone-map-suite.py`）は、移した名前を `mm.milestone_graph`・`mm.milestone_page` から読む（`mm` は試験が入口 `milestone-map.py` を読み込んだモジュールの名前。入口は移した名前を再公開しない）。並びの交差の数を見る試験の `mock.patch.object` は、`view` が `milestone_graph.card_order` を呼ぶので `milestone_graph` に当てる。

### /my-turn の下ごしらえ（`scripts/my-turn-prep.py`、1204 行を分ける。2026-12-08、タスク 710a18）

入口に、git の呼び口・差分のファイル・段 0 の数え・前の記録の使い回し・根拠の写しの照合が 1 本に在った。3 回に分けて、役目ごとに 5 本を下ろした（1 回目は git を読む下の 2 つ、2 回目は記録を読む 2 つ、3 回目は範囲の始まりの 1 つ）。

- `my_turn_git.py`: git と外のコマンドの呼び口（`run`・`git`・`git_bytes`・`must_git`）と止めるときの例外 `Stop`・差分の範囲の中身（変えたファイル・本文の鍵 `diff_key`・段が読む差分のファイル `write_diff`。lock file は本文から外す）・規約の文書の場所（`rule_paths`）・その版のファイルの字（`show_text`）・path の直し（`abs_path`・`norm_path`）。
- `my_turn_stage0.py`: 段 0 の足し。ファイルの区分ごとの行（`count_lines`）・消した試験（`deleted_tests`）・決まりの文書の広げ（`extra_rule_paths`）・権限と秘密に触る足した行（`identity_signals`）。`my_turn_git` を読む。
- `my_turn_prior.py`: 前の回の記録を読む（`load_record`・どの段も欠けずに返した回かの `record_complete`）・記録の中の path の読み・指紋の印（`file_state`）・今の回に使い回せる答え（`prior_reuse`。読んだファイルが変わった答えと、GitHub の今の状態に頼った答えは外す）。
- `my_turn_quotes.py`: 根拠の写しの照合（`--quotes`）。記録の中の根拠（`check_quotes`）と、Workflow の写しの照合の段が打つ `--b64` の行（`b64_rows`・`check_rows`。写し違いの印 `fnv` も見る）。
- `my_turn_base.py`（3 回目に下ろした）: 取り込み先のブランチが書き換わった PR で、範囲の始まりを PR 自身の commit の下に置き直す `own_base`。63 行を、先頭から PR 自身の commit をたどる `_own_run` と、取り込んだ側を前の版の先頭に merge し直す `_merge_onto` に分けた。
- `my-turn-prep.py`: 入口・PR のブランチへの fast-forward（`--sync`）・下ごしらえ（`prep`）・記録の書き込み（`--save-record`）と報告の照合（`--check-report`）。

`steps-prep.py` は `my-turn-prep.py` をファイルのパスで読み込み、`run` と `Stop` を、読み込んだ物の `my_turn_git` から使う（入口が再公開しない）。試験（`tests/my-turn-prep-case.py`）の `fnv32` の照合も、照合が使う `my_turn_quotes.fnv` を読む。

### /whose-turn の判定と報告（`scripts/whose-turn.py`、1769 行を 6 本に。2026-12-08、タスク 710a18）

入口に、GitHub からの取得・発言とメンションの読み・信号の判定・段の分け・行に添える事実・報告の形が 1 本に在った。前の回（上の「/whose-turn の報告」）は写しの組が増えるのを避けてファイルを分けなかったが、1 本 500 行の目安に合わせて分けた。写しは `python3 scripts/shared-copies.py --sync <正本>` で配る。照合は、正本と写しの両方が持つ印の行 `shared-copy: <正本の path>` から組を導くので、足した部品にもこの行を書く（書かないと、組から黙って外れる）。下の層から:

- `whose_turn_posts.py`: PR と issue の発言の並び（`posts_of_pr`・`posts_of_issue`・`latest_human_post`）・メンションに本人が返したか（`unanswered`・`pr_unanswered`・`unverified_replies`）・draft へ戻した時（`back_to_draft_at`）・担当になった日（`assigned_at`）・取得の上限に当たった行（`limits_of_pr`・`limits_of_issue`）・時刻（`local_time` と `LOCAL_TZ`）と表示の幅（`width`・`cut`）。ほかの `whose_turn_` を読まない。
- `whose_turn_signals.py`: PR 1 件から立つ信号。形式上の状態（`formal_rows` と `_Formal`・レビュー依頼の数え方 `counted_requests`・CI 赤 `red_checks`・マージ `merge_rows`）と会話の状態（`conversation_balls`・呼び戻し `recall_since`・スレッド `turn_threads`）、未送信のレビューを畳む `drop_pending`。
- `whose_turn_tiers.py`: 信号を人ごとにまとめ（`pr_balls`）、「その人が動けば進むか」の 4 段に分ける（`tier`・`pr_tiers`）。
- `whose_turn_facts.py`: 行に添える事実（`pr_facts` とその段・`intro_line`・`last_speaker_facts`・`stale_reference_facts`）。段は決めない。
- `whose_turn_report.py`: 出力の JSON の形。全件の報告（`json_report`。自分の番と相手の番の 2 つに分けて出し、どの段までが自分の番かは `MINE`）と、番号で指した PR の役割（`roles_report`）。
- `whose-turn.py`: 入口・GraphQL のクエリと取得（`fetch_prs`・`fetch_issues`。メンションの候補のリアクションを後から引く `fill_reactions` も）・走査（`Scan`）・引数と出力先。gh を呼ぶのは入口だけで、部品は値を受けて値を返す。信号と段の決まり（〈PR のターン〉）とメンションの決まりは、入口の冒頭の docstring に 1 か所で書いたまま。

関数の中の変数 `people`（`recalled` の、レビューを出した人の集まり）は、部品のモジュール `people` と名がぶつかるので `reviewers` に替えた。ほかの関数は、モジュール名の頭を外すと前の版と構文木で同じ。

試験（`tests/whose-turn-suite.py`）は部品のモジュールを直に import して読む（入口が `sys.path` に足した `scripts/lib/` から読むので、入口が読み込んだ物と同じモジュール）。入口から読むのは、取得と走査（`main`・`fetch_prs`・クエリ）と、差し替える `gh`・`fetch_all`。時刻の差し替え（`LOCAL_TZ`）は `whose_turn_posts` に当てる。`tests/people-suite.py` の「/catchup と同じ依頼先の名を出すか」の照合は、`whose_turn_signals` が読む `people.reviewer` を見る。

### 50 行を超えていた関数（14 本。2026-12-08、タスク 710a18）

どれも振る舞いは変えず、名前の付いた段に分けた。分けた段は、元の関数と同じファイルに置いた（`own_base` だけは、入口 `my-turn-prep.py` が 500 行を超えたので `my_turn_base.py` へ移した）。

- `catchup_fetch.query`（65 行）: GraphQL のクエリの、PullRequest の側と Issue の側のフィールド（`_pr_fields`・`_issue_fields`）。組み上がるクエリの字は前と同じ。
- `catchup_threads.render_since_thread`（58 行）: 私の発言以降の hunk と commit の数を引く `_since_hunks` と、帯を入れたコードブロックを並べる `_since_blocks`。`render_threads`（51 行）: スレッド 1 本のコードの姿を出す `_thread_code`。
- `catchup_judge.find_ask`（56 行）: 依頼の 3 つの出どころ（名指しとレビュー依頼の `_named_ask`・私が返すターンのスレッドの `_thread_ask`・自分の件への名指しのない発言の `_unaddressed_ask`）を、この順に見る。`unresolved_threads`（53 行）: スレッド 1 本で私の側に数える人を決める `_our_side`。
- `catchup.py` の `report_item`（53 行）: `--switch` で先に切り替える `_switch_first` と、ローカルの状態のセクション `_local_text`。
- `what-am-i-doing.py` の `read`（54 行）: 返答 1 件を往復に足す `add_reply`。
- `my-turn-prep.py` の `prep`（78 行）: 環境変数の検査 `_check_env`・前の回の記録 `_load_prior`・記録の置き場 `_record_dir`・差分のファイル `_diff_files`・前の回の先頭 `_prior_head`。
- `filetree.render_tree`（59 行）: 入れ子の関数が外の変数を読み合っていた所を、1 回分の木を積む `_Tree`（階層の見出し `label`・階層をたどる `walk`・ファイルの行 `file_line`）にした。
- `turn.thread_turns`（58 行）: スレッド 1 本で答えに数える人と返すターンを負う人を決める `_answer_and_owe`。決め方の説明は `thread_turns` の docstring に残した。
- `whose_turn_report.json_report`（79 行）: 並びの 3 つ（`_mine_items`・`_issue_items`・`_thread_items`）。`whose_turn_facts._thread_facts`（54 行）: 内訳の字の `_part`・`_per_person` と、自注のスレッドの内訳 `_self_note_parts`。`last_speaker_facts`（52 行）: 催促の宛先を決める `_owing`。

`turn`・`whose_turn_report`・`whose_turn_facts` は works-dispatch の `vendor/lib/`（今の `vendor/whose-turn/lib/`）の写しも同じ commit でそろえた。前後で同じかは、`catchup_fetch.query` はクエリの字を比べ、`filetree.render_tree` は乱数で作った 3000 通りの入力、`what-am-i-doing.py` の `read` は会話の記録 40 本で、前の版と出力を比べた。ほかは段を出しただけで、式は変えていない。

### Workflow と VS Code の拡張の長い関数（JS の 2 本。2026-12-08、タスク 710a18）

- `workflows/my-turn-dig.js` の `emptyFields`（84 行）: 段ごとの `switch` を、段の名から検査への表（台本の中の名は EMPTY_CHECKS。JS の Map）にした。`emptyFields` は、空かを見る手（`need`・`each`・`finding`）を作り、表から段の検査を引いて当てるだけ。`Redig` は `W6` と同じ検査を指す。前の版と、乱数で作った 4 万通りの答えで出力を比べた。
- `vscode-opener/extension.js` の `activate`（92 行）: 生きている印を書く `writeBeat`・頼み 1 件を開いて返事を書く `handleRequest`・新しい頼みを古い順に取る `takeRequests` を外に出した。`activate` には、置き場を作る所と、印と頼みを見るタイマーだけを残した。`tests/catchup-html-suite.py` が照合する字（`'alive'`・`` `${req.id}.${host}.json` ``・`req.view_type` など）は残した。

### 外のコマンドの呼び口（2026-12-08、タスク 710a18 で `extcmd.py` に寄せた）

`localgit.py`・`reflect.py`・`my-turn-prep.py`・`steps-prep.py`・`what-am-i-doing.py`・`catchup_fetch.py` が、外のコマンドを上限の秒つきで走らせる所をそれぞれ持ち、文字の読み方（UTF-8 に固定するか）・標準入力を閉じるか・起動できないときの返し方が揃っていなかった。走らせる所を `extcmd.run`（戻り値は終了コード・標準出力・標準エラーの組で、起動できない・時間切れは終了コードが None）の 1 か所にし、呼び手は上限の秒と、失敗したときに止めるか材料を減らして続けるかだけを持つ。呼び手の関数の名前と戻り値の形（`localgit.run` の組・`my_turn_git.run`〔前は `my-turn-prep` の `run`〕の (-1, "")・`reflect_github.run` の None など）は変えていない。

寄せていない物と訳:

- `ghcli.gh`: works-dispatch の `vendor/` に写しが在る組で、ほかの部品を読まない（`ghcli` 1 本で写しが済む）。`extcmd` を読ませると、`vendor/` の写しにも `extcmd` を足すことになり、写しの組が 1 本増える（上の「新しいファイルを置く場所」の 6）。gh の一時的な失敗のやり直しも自分で持つ。
- `my-turn-headless.py`・`steps-headless.py` の `claude -p`: 出力を捕まえず、長く走る子の標準出力をファイルへ流す形で、上限の秒も持たない（止め方は `--max-budget-usd` で、使った額がその上限に届くまで走り続けることがある）。

### 読み手の git の設定への合わせ（2026-12-08、タスク 710a18）

改名の探し方の設定（`diff.renames`・`status.renames`）が `copies` の読み手のために、木の組を改名だけの探し方で取り直して複写の元を添える所（`localgit.no_copies`・`with_copy_sources`・`changemap.working_tree` の取り直し）が 3 か所に重なっていた。設定ごとに出力を合わせる代わりに、`localgit.run` が毎回 `-c diff.renames=true -c status.renames=true`（git の既定）を足し、どの読み手でも同じ探し方にした（`diff.relative=false` と同じ考え）。/my-turn の git の呼び口（`my_turn_git.git`・`git_bytes`）も同じ `CONFIG_SANE` を足す（/check-world の git の呼び口 `steps_io.git` も、2026-12-08 のタスク ded914 から `my_turn_git.git` そのものなので同じ）。木・行数・コードブロックの diff が同じ対で数えられるので、合わせる所は要らなくなった。

読み手から見て変わる所: `copies` の読み手の木で、複写先の右に出ていた「複写元: <元>」が出なくなり、設定の無い読み手と同じく新規（`+`）とだけ出る。`false` の読み手でも、改名は削除と新規に割らずに 1 行で出る。試験（`tests/changemap-suite.py` の `test_reader_rename_setting_cannot_change_the_tree_or_the_frames`）は、設定なし・`false`・`true`・`copies` の 4 通りで、木とコードブロックが設定なしのときと同じかを見る。

### 複雑さの規則に当たる関数（16 本。2026-12-08、タスク 09ac56）

業務改革の照合（`docs/reform/code-dirt.py`。ruff の C901〔McCabe の複雑さ〕が既定の 10 を超える関数）に当たっていた 22 本のうち、/check-world の外の 16 本を、同じファイルの中で名前の付いた段に分け、10 以下にした。分け方は、場合ごとの処理と前後の段（読む・確かめる・組み立てる）を、それぞれ 1 つの役目の関数にした。どれも前の版と、作った入力（実の差分・手で作った端の例・乱数）で戻り値と例外を比べ、全部同じだった。

- /catchup の 6 本: `catchup_diff.parse_diff`・`catchup_fetch.resolve_target`・`catchup_judge.reason_table`・`catchup_switch.switch_branch`・`fileoutline.file_head`・`gitdiff.split_diff`（22838 通り）
- /my-turn・/milestone-map・/what-am-i-doing の 7 本: `milestone_graph.cycles_of`・`my_turn_prior.prior_reuse`・`my_turn_quotes.why_missing`・`my_turn_quotes.check_rows`・`my-turn-prep.py` の `check_report`・`sync`・`what-am-i-doing.py` の `read`（18421 通り）
- /reflect の 3 本: `reflect_assets.frontmatter_description`・`reflect_privacy.leaks`・`reflect_sessions.scan`（6300 通り）

### /check-world の下ごしらえ（`scripts/steps-prep.py`、636 行を 5 本に。2026-12-08、タスク f641c7）

入口に、git の呼び口・依存の一覧・PR の中の名前・返りの照合が 1 本に在り、ヘッドレスの形（`steps-headless.py`）は照合と保存のために入口ごとパスで読み込んでいた。役目ごとに `scripts/lib/` へ下ろし、両方の入口が部品を直に読む。

- `steps_io.py`: 止める例外 `Stop`・git の呼び口（`git`・`must_git`・`show`）・受け渡しのファイルの置き場 `steps_dir`・書き方 `write_json`・args の検査値 `args_sum` と、sum を掛けるキー（`SUM_KEYS`・`LINES_SUM_KEYS`）。`Stop`・`git`・`must_git` は、後にタスク ded914 で `my_turn_git` の物の出し直しにした（下の「同じ役目の小さな関数」）。
- `steps_deps.py`: 依存の一覧（`collect_deps`）。54 行・複雑さ 13 を、マニフェスト 1 本の行（`_py_rows`・`_npm_rows`）・ロックファイルの読み `_lock_of`・import している名 `_imported`・重ねの除き `_unique` に分けた。TOML の配列の読み `toml_strings`（複雑さ 11）は、引用の中を読む `_quoted` と行の終わり `_line_end` に分けた。
- `steps_names.py`: PR の中の名前（`own_names`）。依頼の行の識別子は、呼び手が `steps/world/excerpts.py` の `banned_tokens` で取って渡す（部品が Tach のルートの外を読まないため）。
- `steps_shape.py`: DW の返りの照合（`shape_problems`。複雑さ 18 を、行 1 つの `_row_problems` と比べ 1 件の `_cmp_problems` に分けた）・依頼の行の DW の返りの照合と形の直し・保存（`save_val`）。
- `steps-prep.py`: 入口・依頼の行の DW の args（PR の会話を書く `write_thread` を含む）・記録の選び `pick_record`・世界の解の DW の args。試験が入口から読む名前（`args_sum`・`SUM_KEYS`・`LINES_SUM_KEYS`・`LINES_DW_KEYS`・`shape_problems`・`CALLERS`）は出し直す。
- `steps-headless.py` の `main`（113 行・複雑さ 20）: args を読む `_load_args`・役と取り直しの台本を足す `_headless_args`・`claude -p` の引数 `_claude_argv`・起動 `_launch`・返りの読み `_returned`・保存 `_save`・まとめ `_summary` に分け、途中で終わる所は例外 `_Done` で出力と終了の値を運ぶ。
- `score-world.py` の `tool_calls`（複雑さ 12）: 記録のファイルの並び `_jsonl_files` と、1 行の tool_use の取り出し `_tool_uses` に分けた。
- `steps/world/excerpts.py`（前は `copied/excerpts.py`）: 工場の写しの `verify`（複雑さ 13）を、取り直す前の検査 `_row_problem`・同じ URL を 1 度だけ取り直す `_Bodies`・答えの検査 `_body_problem` に分けた。字のままの写しでなくなったので `copied/` から出し、台帳 `COPIED_FROM` の行を「書き替えた」にした（工場は 2026-12-06 にアーカイブ済みで、写し直す元は無い）。

前後で同じかは、`toml_strings` は乱数の 3 万通り、照合 3 本（`shape_problems`・`lines_shape_problems`・`unwrap`）は乱数の 6 万通り（例外の種類も比べた）、`verify` は乱数の 2 万通り（取り直しを呼んだ順も比べた）、`collect_deps` と `own_names` は一時の git リポジトリ（マニフェスト・ロックファイル・定義の形を入れた物）、`tool_calls` は実の会話の記録 11 フォルダ（呼び出し 215 件）で前の版と比べ、全部同じだった。`steps-prep.py --next world` の args も前の版と同じ字だった。

### 同じ役目の小さな関数（2026-12-08、タスク ded914）

字面は違っても同じ役目の関数が attention の中の 2 か所以上に在った物を、1 つの小さな関数に寄せた。決め方は「目的を満たし、全体がより簡潔か」と、リポジトリの標準 [プラグインをまたぐライブラリ](../../docs/standards/shared-libraries.md)の決まり 1（小さな関数で書き、2 つ目の使う側が現れたら寄せる）。使う側が attention だけなので、`libs/` には出していない。

- Remote の VS Code の server のフォルダ（`~/.vscode-server`）: `vscode_view._vscode_server` と `vscode_opener.installed_dirs` の中の式を、`vscode_opener.vscode_server` にした（`vscode_view` は前から `vscode_opener` を読む）。
- `~/.cache/attention/<名>` の置き場: `vscode_opener.root` が `pagefile.cache_dir` と同じ式を持っていたので、`pagefile.cache_dir("opener")` を呼ぶ形にした。
- 外のコマンドを走らせる所: `vscode_view.run_code` が `subprocess.run` を自分で呼んでいたのを `extcmd.run` の上にした（字の読み方・標準入力を閉じる・起動できないときの None が `extcmd` と同じだった。`env` は環境に足す変数として渡る。呼び手は今の環境に VS Code の窓につながる socket を指す環境変数を足した物を渡すので、走る環境は変わらない）。標準出力だけを取り、失敗を None で受ける形（`reflect_github.run`・`catchup_fetch.gh_try`）は、`extcmd.output` にした。
- /check-world の git の呼び口: `steps_io` の `Stop`・`git`・`must_git` は `my_turn_git` の物と同じ役目で、`Stop` は字まで同じだった。`steps_io` は `my_turn_git` の物を出し直す。`steps-prep.py` が重い版（`my-turn-prep.py`）の止まりを自分の `Stop` に包み直していた所は、同じ例外を受けて字だけを替える。/check-world の git にも `localgit.CONFIG_SANE` が付く（`diff --name-only` の改名の探し方が、読み手の設定に依らず git の既定になる）。止まりの字は「作業場が git のリポジトリか確かめてください」になる。
- ハイフンの名の入口をパスで読み込む口: `steps-prep.py` の `heavy_prep` と `steps-headless.py` の `load` の中身を、`steps_io.load_file` にした（上の「今ある例外」の、入口から入口を読む 2 つの形そのものは残る）。
- 会話の記録の行から人に見える字を取る所: `what-am-i-doing.py` と `reflect_sessions` の `text_of` を、記録の読み方を 1 か所に置く `transcript` の `content_text` にした。ツールの結果の行は None、空の text の塊は飛ばす。/what-am-i-doing は人の発言と返答にしか使わず、ツールの結果の行を渡さないので、出力は変わらない。/reflect は、空の text の塊だけの行を空の字として読む（前は空の塊が 2 つ以上だと改行だけの字になり、最初の発言に数えることがあった）。
- GitHub の検索の全ページ: `milestone-map.py` と `project-dates.py` の `search_all` の中のページ送りを、`ghpage.search_all` にした。`ghpage.fetch_all` と同じページ送り（`_pages`）を使う。番号で 1 件にする所（/milestone-map）と、検索の上限を標準エラーに知らせる所（project-dates）は、呼び手に残した。`ghpage` は works-dispatch に写しが在るので、写しも同じ commit で揃えた。試験（`tests/milestone-map-suite.py`）の差し替えの当て先も `ghpage.gh` に替えた。

寄せていない物と訳:

- `whose_turn_posts.width` と `eawidth.width`: 中身は同じ 1 行だが、`whose_turn_posts` は works-dispatch に写しが在る組で、`eawidth` を読ませると写しの組が 1 本増える（上の「新しいファイルを置く場所」の 6）。
- ISO 8601 の時刻の読み（`transcript.timestamp`・`catchup_events.ts`・`milestone-map.py` の `local_day`・`whose_turn_posts.local_time`・`whose-turn.py` の `days`）: どれも `fromisoformat` の上の 1 行で、読めないときの扱い（None か例外か）と返す形（時刻帯のまま・その地の時刻・日付・経った日数）が呼び手ごとに違う。うち 2 つは works-dispatch に写しが在る組。
- 記録の包みを外す `my_turn_record.unwrap` と `steps_shape.unwrap`: 包みとみなす目印のキー（`version` か `rows`・`mechanisms`）と、読めないときの扱い（例外か None か）が違う。
- JSON のファイルの読み（`score-world.py` の `load`・`catchup.py` の `render_command` の `load` ほか）: 読めないときの止め方と字が呼び手ごとに違う。
- `what_am_i_doing.gh`: 失敗を「何を打って何と言われたか」で積んで報告に出すので、`extcmd.output` の None では足りない。`localgit.git`: `localgit.run` の `CONFIG_SANE` と `LC_ALL=C` を通すので、`extcmd.output` を直には使えない。
- `my-turn-headless.py` と `steps-headless.py` の `agents`: 段の並びと許すツールが違う、別の表。

### Workflow の台本（`workflows/my-turn-dig.js` 1876 行・`dig-world.js` 836 行を部品に。2026-12-08、タスク f641c7・c89861）

Workflow のツールが読むのは 1 本の台本で、台本はほかのファイルを import できない（https://code.claude.com/docs/en/workflows の「No module loading」）。そこで、人が直す元と、ツールが読む 1 本を分けた。元は役目ごとの部品（`workflow-parts/<名>/*.js`）・観点の文（`prompts/**/*.md`）・小さな関数（`prompts/helpers.js`）で、生成器 `scripts/gen-prompts.mjs` が TARGETS の `parts` の順につないで `workflows/<名>.js` を書く。部品は前の部品の名前を使う（同じ 1 本の台本の続きなので、import は無い）。

- `my-turn-dig/`: `meta.js`（Workflow の一覧に出る meta）・`head.js`（設計の出典と小さな文字の部品）・`setup.js`（起動の合図・args・段ごとのモデル・小さな部品・スキーマ）・`checks.js`（空のフィールドの表・数の台帳・走る間に変わらない文・観点の表・段 0 の値）・`tree.js`（ルート・木の状態・ノード 1 つを掘る段 W6・同じ問いをまとめる段 W7・上限・前の回の使い回し）・`dig.js`（段 1〜10。目的から引用の照合まで）・`refute.js`（段 11〜15 と最後の段・数・記録）。
- `dig-world/`: `meta.js`・`head.js`（起動の合図）・`setup.js`（args の検査・モデル・スキーマ・数）・`prompts.js`（言い直す・探す・取り直し・一般の構造・比べる段の文と受け入れの検査）・`run.js`（段を回す所）。
- `dig-lines/`: `meta.js`・`head.js`・`setup.js`・`run.js`。
- `prompts/helpers.js` は 3 本が同じ字で持っていた小さな関数の正本（文字の掃除・`fnv`・base64・手段の語・sum の正規化 `canon`・スキーマの部品・args の照合の止め `argsStop`）。前は my-turn-dig.js が写しを手で持ち、dig-world.js と dig-lines.js の区画は jscpd の印で重なりから外していた。今は 3 本とも生成の区画で取るので、写しも印も無い。
- 台本は、頭の `export const meta = {...}`（Workflow の台本の決まりで頭に置く説明の定数）の次の行に生成の印（`// Code generated by attention/scripts/gen-prompts.mjs ... DO NOT EDIT.`。形は Go の決まり https://pkg.go.dev/cmd/go#hdr-Generate_Go_files_by_processing_source ）を持つ。汚れの照合（ルートの `scripts/code-dirt.sh`）は、台本の置き場 `attention/workflows/` の下のファイルを、重なりの検査（ルートの `.jscpd.json` の ignore に書いた）からもファイルの行数の検査（`scripts/code-dirt.sh` が数える前に外す）からも外し、代わりに元の部品を数える。台本が部品と同じでないと、空回しの試験（`tests/my-turn-dig-dry.mjs` の prompts・`tests/dig-world-dry.mjs` と `tests/dig-lines-dry.mjs` の texts）の `gen-prompts.mjs` の `check` が赤になる。

採らなかった手: 段のまとまりを子の Workflow（Claude Code に同梱の手引き /workflow-authoring の `workflow({scriptPath})`）に分ける手。子を呼ぶと予算・同時の数・進みの表示が親と分かれて振る舞いが変わり、子の台本のパスを args で渡す口・子ごとの起動の合図・空回しの試験の `workflow()` の偽物が要り、ふだんの形（ヘッドレスでない会話）で作業場の外の台本を `scriptPath` に受けるかは走らせないと分からない。部品から組む形は、ツールが読む台本がコメントの数行を除いて前と同じ字のままなので、振る舞いが変わらない。

前後で同じかは走らせずに照合した。組んだ台本と前の台本で、トップレベルの定義（`const`・`let`・`function`）はどれも同じ字で、増えたのは `argsStop` と `argsStopped` だけ。定義でもコメントでもない文の差は、dig-world.js と dig-lines.js の args の照合の 2 文が `argsStop` の 1 文になった所だけ（返す値と、足りない値が在るときは sum を計算しない順も前と同じ）。前より上に移った定義（helpers.js の物）は、どれもほかの名前を読まない小さな関数と定数。

### /my-turn-deep を消した（2026-12-10、タスク 1ad4f0）

持ち主の決め（arsenal〔https://github.com/raiki61/arsenal 〕に /my-turn-deep 以上のレビューができた）で、/my-turn-deep と、それだけが使っていた物を消した。考え方のうち arsenal に無い物は https://github.com/raiki61/arsenal/issues/90 に移した。消す前の形は commit `dc9ebfebe1aa2ddcb63e21140c80058a8a1eab2c` で読める。このセクションより上の「分けた物」の記録が名指す my-turn-dig.js・my-turn-headless.py・`my_turn_prior` などは、その commit に在る。

- 消した物: スキル `skills/my-turn-deep/`・Workflow の台本 `workflows/my-turn-dig.js` と部品 `workflow-parts/my-turn-dig/`・観点の文 `prompts/*.md`（world/・lines/ は残した）・写した観点 `perspectives/`・入口 `scripts/my-turn-headless.py`・部品 `my_turn_prior`・`my_turn_quotes`・`my_turn_stage0`・`my_turn_record`・設計の文書 4 本と測りの文書 1 本。
- 残した物と変えた所: `my-turn-prep.py` は /my-turn の `--sync` と /check-world の差分の下ごしらえ（`prep`）だけにした（/my-turn-deep だけが使っていた、前の回の記録の読み・前の回と今で各ファイルが変わったかの印〔指紋〕・差分の行数や消した試験などを数える足し〔段 0 の足し〕・根拠の写しの照合・記録の書き込み・報告の照合を外した）。`my_turn_git` から、それだけが使っていた関数（`diff_key`・`rule_paths` など）を外した。`steps-headless.py` は、`my-turn-headless.py` から読み込んでいた子の環境の絞り（`child_env`）・返りの読み（`parse_result`）・差分もリポジトリも見せない一般の構造の役に渡す指示の文（`BLIND_JUDGE_PROMPT`）・許しの規則の中で意味を持つ字（`RULE_UNSAFE`）を、自分の中に持つ。/check-world は今の head の依頼の行の記録（`<PR>-steps/lines.json`）だけを探す。

### /check-world を消した（2026-12-14、タスク 90de0f）

持ち主の決め（同じ事を arsenal のワークフロー compare-world〔https://github.com/raiki61/arsenal 〕でできる）で、/check-world と、それだけが使っていた物を消した。考え方のうち compare-world に無い物（依存の版をロックファイルから取る・変えたコードが import する依存の印・実の PR で測る正解の札など）は、消す前に arsenal へタスク 84b340 で渡した。消す前の形は commit `04eb45e93ba254314517bd7229687630aef1b997` で読める。このセクションより上の「分けた物」の記録が名指す dig-world.js・steps-prep.py・`steps_io`・`gen-prompts.mjs` などは、その commit に在る。

- 消した物: スキル `skills/check-world/`・Workflow の台本 `workflows/dig-world.js`・`workflows/dig-lines.js` と部品 `workflow-parts/`・観点の文と小さな関数の正本 `prompts/`・生成器 `scripts/gen-prompts.mjs`・入口 `scripts/steps-prep.py`・`scripts/steps-headless.py`・`scripts/score-world.py`・部品 `steps_io`・`steps_deps`・`steps_names`・`steps_shape`・`fnv`・`my_turn_base`・前の仕組み works-factory（2026-12-06 にアーカイブ済み）から写した抜き書きの照合 `steps/world/`・設計の文書 `docs/small-workflows-design.md`・測りの記録 `docs/measures/`。これで attention の Workflow の台本は無くなった。
- 残した物と変えた所: `my-turn-prep.py` は /my-turn の `--sync` だけにした（/check-world の差分の下ごしらえ `prep` と、それだけが使っていた、取り込み先のブランチが書き換わった PR の差分の範囲の始まりを置き直す `my_turn_base` を外した）。`my_turn_git` は git の呼び口と止める例外だけにした（差分のファイルを書く `write_diff` などを外した）。/my-turn の手順は前から /check-world を呼んでいない。

### /reflect と /milestone-map を消した（2026-12-22、タスク 8fecf7）

持ち主の決め（2026-12-08 から 2026-12-21 までの会話の記録で、どちらも 1 回も使われていなかった）で、/reflect（ある期間を振り返り、改善の提案を出すコマンド）と /milestone-map（open のマイルストーン全部を 1 枚の地図にするスキル）と、それだけが使っていた物を消した。消す前の形は commit `1cea2b3f67582fcf30831cb753d3f336f300d423` で読める。このセクションより上の「分けた物」の記録が名指す reflect.py・milestone-map.py・project-dates.py・`reflect_sessions`・`milestone_graph` などは、その commit に在る。

- 消した物: コマンド `commands/reflect.md`・スキル `skills/milestone-map/`・入口 `scripts/reflect.py`・`scripts/milestone-map.py`・`scripts/project-dates.py`・部品 `reflect_` の 6 本と `milestone_` の 2 本・雛形 2 枚・仕様 `docs/reflect-spec.md`・試験 `tests/reflect-suite.py`・`tests/milestone-map-suite.py`。これで `commands/` は無くなった。
- 残した物と変えた所: `ghpage` は一覧の全ページの取得だけにした（検索の全ページの `search_all` と、入れ子の一覧をたどる `dig` を外した）。`people` から、/milestone-map だけが読んでいた Linked PR の作者（`linked_prs`）と閉じた人（`closer_of`）を外し、`ghtext` を読まなくなった。この 2 本は works-dispatch の写しも同じ commit で揃えた。試験の部品 `tests/page_js.py` から、/reflect のページだけに使っていた偽の DOM（`render`）を外した。
- 利用者の側に残る物は消していない: 描いたページ（`~/.cache/attention/reflect/`・`~/.cache/attention/milestone-map/`）・提案の台帳（`${XDG_STATE_HOME:-~/.local/state}/attention/reflect-ledger.json`）・日記の振り返りのセクション（日記は環境変数 ATTENTION_REFLECT_DIARY_DIR のフォルダに在る利用者の Markdown の日記で、セクションは `<!-- reflect:start -->` から `<!-- reflect:end -->` まで）。どれも読むコマンドはもう無いが、利用者自身のデータなので、消すかは利用者が決める。

### プラグインに依らない部品（`scripts/lib/kit/`。2026-12-27、タスク bf30b1）

`scripts/lib/` の直下に、attention の決まりを知らない部品と、PR や /catchup の決まりを持つ部品が並んで混ざっていた。前者をパッケージ `kit` に集め、モジュールごとに `__all__` で公開の名前を書いた。1 本のファイルにまとめずモジュールを残したのは、変わる理由（git の出力の形・OS のファイルの扱い・字の幅）が違うため（標準 [部品の共有とモジュールの境界](../../docs/standards/module-boundaries.md)の決まり 5）。

- 移した物: `atomic`・`eawidth`・`extcmd`・`gitdiff`・`gitremote`・`localgit`。このセクションより上の記録が `scripts/lib/` の直下の名で書いている物は、ここへ移った。
- `vscode_view.py` から切り出した物: `jsonc`。`/catchup setup` が Machine の設定を足すときの、注記の有る JSON の読みと差し込み。字を 3 か所で別々に走査していた所を、1 つの走査（`_scan`）にした。公開の口は `strip_comments` と `add_member` の 2 つ。
- 寄せた重なり: `my-turn-prep.py` が自分で持っていた remote の URL の末尾の読みは、`gitremote.repo_of` を呼ぶ形にした。
- 移していない物: `ghcli`・`ghpage`・`ghtext`・`outfile`（works-dispatch に写しが在り、置き場を替えると写しの側の並びも替わる）と、`pagefile`（`~/.cache/attention/` の置き場の決まりを持つ）・`filelang`（変更の枠と木の見せ方の決まりを持つ）。
- 寄せていない物: 時刻の読みと JSON のファイルの読みは、上の「同じ役目の小さな関数」の訳のとおり、1 行の上に呼び手ごとの違う扱いが載るので、薄い包みになる。ファイルのロックは attention に無い。

### 分岐の多い関数（C901 で 30 本・PLR0915 で 11 本。2026-12-27、タスク bf30b1）

ruff の C901（McCabe の複雑さ）の線を既定の 10 から 7 に、PLR0915（文の数）の線を 50 から 25 に一時的に下げて測り、C901 に当たった 30 本と PLR0915 に当たった 11 本の関数（両方に当たる関数もある）を、同じファイルの中で分けた。分けた後はどちらも 0 本。線そのもの（ルートの `ruff.toml`）は変えていない。行の並びと字も、次の 1 つのほかは変えていない: `switch_to_branch` が origin のブランチから作る途中で git 自体を起動できなかったときの文が、「切り替えられなかった」から「作れなかった」になった。切り替えなかったときの文は `_refusal` が組み、ブランチを作る途中なら「作れなかった」、ほかは「切り替えられなかった」にする。`switch_to_branch` もこの関数を使うようにしたので字が変わった。切り替わるかどうかは変わらない。変更前後のコードは見直し役（inspector）が読んで比べ、試験は main の CI で回る。

- 検査は、どれも誤りの並びを返す形にそろえた（`catchup_fields`・`catchup_figure`）。図の並び（nodes・rows・steps など）の要素を 1 つずつ見る所は `catchup_figure._each`、図の形ごとの分岐は表 `_KIND_CHECKS` が持つ。図の形を足すときは、検査の関数を 1 本書いて表と `FIGURE_KINDS` に足す。
- 報告とページの材料は、1 つのセクションか 1 つの見え方を 1 つの関数にした（`catchup_local`・`catchup_body`・`catchup_text`・`catchup_page`・`changemap.frames_section`・`what-am-i-doing.py` の `turn_lines`）。
- `--switch` の判定（`catchup_switch`）は、切り替えない訳を例外 `_Stay` で投げ、入口の 2 つ（`switch_branch`・`switch_to_branch`）が今の位置を添える。切り替える先は `_Goal` の 1 つの値で渡す。止める条件を足すときは、訳を投げる関数を足して入口の並びに置く。
- 差分を hunk ごとに分ける所は、`catchup_threads` と `changeframe` が別々に持っていたので `kit.gitdiff.split_hunks` に寄せた。
- attention の /whose-turn（自分を待っている PR や issue を一覧するコマンド）の部品 `scripts/lib/whose_turn_*.py` と、gh の CLI を呼ぶ共通の部品 `scripts/lib/ghcli.py` は、works-dispatch プラグインが `works-dispatch/dispatch/vendor/whose-turn/lib/` にそのままの写しを持つ。直すのは attention の側で、リポジトリのルートで `python3 scripts/shared-copies.py --sync <直したファイルのパス>` を打つと、その内容が写しに配られる。この分け方では、`ghcli.py`・`whose_turn_facts.py`・`whose_turn_signals.py`・`whose_turn_tiers.py` の写しを同じ commit でそろえた。

### VS Code の拡張と、ページの JS（2026-12-27、タスク d2a088）

タスク bf30b1 は Python だけを直した。JS は 2 か所に在り、ページの 1,060 行は `catchup.html` の中に在ったので、汚れの照合（`.js` のファイルだけを見る）のどの線にも当たっていなかった。ESLint 10.17.0 の complexity・max-statements・max-lines-per-function（空行とコメントを除く）を、7・20・50 に下げて測った。

- 前: 27 件（複雑さ 22・文 3・行 2）。一番大きいのは、ページ全体を組む 1 つの関数の、複雑さ 97・153 文・820 行（中の関数の行を含む）。次が `graphFigure` の、複雑さ 21・37 文・156 行。
- 後: 0 件。複雑さの最大は 7、ファイルの最大は 174 行。

分け方:

- `templates/catchup/*.js`: 雛形から行を変えずに切り出し（組んだ字がバイトで同じ）、その後で部品ごとに分けた。同じ処理を寄せた物は、当たりで字を切って並べる `splitBy`（2 か所）・前後の印と色から class を選ぶ `phaseClass`（7 か所）・押せる所の属性 `pressable`（3 か所）・図の枠と凡例 `figure`・`legend`（6 か所）・行の数 `plusMinus`（3 か所）・コードを開くボタン `codeButton`（3 か所）・前と後の 2 行 `beforeAfter`（2 か所）。
- `graph.js` は、宣言を読む・測る・組む・描くの段（Split Phase https://refactoring.com/catalog/splitPhase.html ）。囲みの矩形・線の曲がり・変更点の束ね・出来事の言い方は、DOM に触らない計算として `CALC` に移した。
- 画面の部品の種類ごとの分岐は表 `SCREEN_PARTS`。種類を足すときは `catchup_figure.SCREEN_TYPES` と両方に足す。
- `extension.js`: `takeRequests` を、名前の並び `requestNames`・1 件の読み `readRequest`・新しいか `isFresh`・消えた頼みを忘れる `forgetGone` に、`openQuietly` を、開き方 `showOptions`・エディタの選び `editorFor`・開けたか `openedWith` に分けた。

使い回せる部品（ライブラリの元）は `dom.js` の 1 つに集めた。Python の `__all__` に当たる公開の名前は `el`・`classes`・`pressable`・`splitBy`・`measuring` と、属性 1 つを付ける `setAttr`。`libs/` へは上げていない（works-dispatch の画面 `board.html` は自分の描き方を持ち、同じ関数を写していない。リポジトリの標準 [プラグインをまたぐライブラリ](../../docs/standards/shared-libraries.md)の決まり 1）。拡張の `writeAtomic`・`readJson` は、拡張が 1 本のファイルで配られ、使うのがそこだけなので移していない。

前後で同じかは、main の CI と同じ GitHub の runner で比べた。検査に通る材料を乱数で作り、前の版と新しい版の両方を jsdom で描き、描いた直後と、押す・乗せる・キーを打つ・幅を変えるたびの DOM が同じかを見た（235 通り。例外を投げて描けない材料は、同じ例外で描けないこと）。拡張は、振る舞いの試験（`tests/vscode-opener-suite.py`）を先に書き、前の版と新しい版の両方で通した。ページの振る舞いの試験は `tests/catchup-dom-suite.py`。

採らなかった手: ES modules と束ねるツール（esbuild など）。描いたページは 1 枚で完結させるので束ねる段が要るが、プラグインは git の clone のまま配られ、組んだ物を commit するか、入れた先で組むことになる。雛形には材料を差し込む口が前から在るので、同じ仕組みの口を 1 種類足すだけにした。

### 素の辞書を型に（2026-12-28、タスク ea6023）

GitHub の答えの辞書を、判定と報告の部品までそのまま渡し、どの部品も文字列の鍵で引いていた。鍵の打ち間違いと、問いに足し忘れたフィールドは、その行を通る実物が来るまで分からなかった。入口で型に直す形（上の「外から来た JSON を型に直す入口」）に替え、`scripts/` の Python の全部を mypy の strict で見る形にした。文字列の鍵で引く所（構文木で、`x["鍵"]` と `x.get("鍵")` を数えた。`lib/vendor/` を含む）は 1,313 か所から 373 か所になった。残りは、入口の読み・AI が書く JSON の検査・ページへ渡す `TypedDict`・写し。

- 足した部品: `ghnode`・`whose_turn_open`・`catchup_node`（取る問いの隣の型と読み）と、`catchup_pagetypes`（ページへ渡す JSON の形）。
- 移した物: `whose-turn.py` の走査 `Scan` は `whose_turn_scan` へ（gh を呼ばず、リアクションを引く関数を入口から受ける）。`catchup.py` の、上限の行を集める所は `catchup_text.collect_caps` へ。
- 替えた渡し方: 段の間を辞書や長い組（tuple）で渡していた物を、名前の付いた型にした（`whose_turn_signals.Row`・`whose_turn_scan.View`・`catchup_events.Moment`・`catchup_since.Since`・`catchup_text.Report` など）。PR か issue かは、鍵の有る無しでなく型（`isinstance`）で見分ける。書き換えて渡す物は無くし、未送信のレビューを外す `drop_pending` は新しい値を返す。

### 試験も型の検査に（2026-12-28、タスク 651b91）

試験は型の検査の外に在り、偽物の引数の名前や数、材料の鍵が本体とずれても、試験は緑のままだった。試験の 27 本を本体と同じ strict に入れ（入れる前にこの 27 本を測ると、mypy の strict のエラーは 4,491 件）、材料を GitHub の答えの形で、偽物を本体の関数の型で組んだ（決まりは上の「試験」）。

- 移した物: 試験が中の関数を呼ぶ、名前にハイフンの在る入口 4 本の本体を `whose_turn_cli`・`what_am_i_doing`・`figure_check`・`open_file` へ。入口のファイルとコマンドは同じ。
- 見つけたずれ: 偽物の引数の名前と、欠けた引数（`resolve_target`・`frames_section`・`page_commit`）、型に直した後も辞書のまま渡していた issue、本体が取らない鍵の在る材料。どれも本体の形に直した。
- 消した物: 目次の見出しに番号を出す分岐（`toc.js`）。読む鍵 `number` を本体は 1 度も渡しておらず、試験の材料だけが持っていた。見出しはいつも「目次」で、見え方は変わらない。

### ページの JS を型の検査に（2026-12-28、タスク c76d63）

ページの JS の部品 15 本を、`checkJs` の strict に入れた（決まりは上の「ページの JS の型」）。材料の型だけを付けた時は指摘が 521 件で、ほとんどが引数の型の無い所。引数の型も付けると 82 件になり、どれも、必ず在る要素を null と見る所や、型の書き分けの要る所だった。Python の JSON と JS の鍵の食い違い・在り得る null の見落としは 0 件で、振る舞いを変える直しは無い。

- 見つけた食い違いは無くても入れた訳: Python の鍵を 1 つ替える・作り直しを忘れる・JS で鍵を打ち間違える、の 3 つをわざとして、どれも止まるのを確かめた。前は、その所を描く試験が在るときだけ分かった。
- 実行される字が同じかは、コメントと字の並べ方を落とした前の版と今の版の差を全部読んで確かめた。差は、同じ値になる書き換え（窓と札の要素を手元の名前で持つ、引く鍵を字に直すなど）だけ。
- 使わなかった既製品: Python の型から TypeScript を直に作る typtyp 0.2.0 と py2ts 0.8.1 は、無いことの有る鍵（`total=False`）を必ず在る鍵にして出した。pydantic と json-schema-to-typescript を続けて使うと、鍵の有る無しも、図の形ごとの型の和も残る。
- 移した物: 出来事の種別 `Cat` を `catchup_events` から `catchup_pagetypes` へ（型だけのファイルが、ほかの部品を読まずに全部の形を持つようにするため）。

### 浅い関数を戻した（2026-12-28、タスク c76d63）

小さく分け過ぎた関数のうち、呼び手を読む人が中まで読みに行くことになる物を、呼び手に戻した。候補は、1 か所からしか呼ばれず、引数が 4 個以上で、10 行以下（docstring を含む）の関数（構文木で数えて 16 個）。考え方は Ousterhout の深いモジュール（口の広さに見合う中身を持たない部品は、読む量を減らさない。https://blog.pragmaticengineer.com/a-philosophy-of-software-design-review/ ）。複雑さと文の数の線（`ruff.toml`）は超えていない。

- 戻した物（4 個）: `catchup_report._report_on`（`report` の最後の 1 行が、手元の値を全部渡して呼ぶだけだった）、`catchup_switch._switch`（`switch_branch` の守りと切り替えが、1 つの続いた手順で読める）、`catchup_threads._numbered`（範囲の 3 つの値を受け渡すだけの切れ目だった）、`fileoutline._take_docstring`（渡した並びを書き換え、切れたかを真偽で返していた）。
- 残した物（12 個）
  - ほかの部品か試験が名前で呼ぶ口: `catchup_diff.context_excerpt`・`catchup_page.page_status`・`catchup_threads.ci_failures`・`ghpage.fetch_one`・`vscode_view.live_sockets`・`kit.extcmd.output`。
  - 同じ形の関数の並びの 1 つで、1 つだけ戻すと並びが崩れる物: `catchup_figure._graph_edge_errors`（箱の検査と対）・`catchup_map._tree_lines`・`catchup_text.head_lines`（報告のセクションごとの関数）。
  - 名前が中身を言い切り、呼び手がその名前だけで読める物: `catchup_switch._require_pr_head`・`turn._turns_of`・`kit.jsonc._member_indent`。

### 1 か所だけの小さな型と浅い関数を戻した（2026-12-28、タスク 2a5b7d）

本体を減らすため、次の型と関数を呼ぶ側に戻した。型は、フィールドが 2 個以下で、作る関数が 1 つの物。関数は、使う所が 1 か所で、名前が中身より多くを言わない物。振る舞いは変えていない。型（クラス）は 150 個から 146 個、関数は 763 個から 740 個になった（構文木で数えた。`vendor/` と試験を除く）。

- 戻した型（4 個）: `catchup_events.Reference`（時刻と文の組にした）・`catchup_local._Ahead`（行を組む関数の中で済む）・`vscode_opener.Ack`（返事は、開けなかった訳の文字列か、開けたなら `None`。訳が空のときの代わりの文「訳なし」は、読む 2 か所が別々に足していた）・`whose_turn_open.Reactions`（投稿の id を鍵にした辞書。読む側がすぐ辞書に直していた）。
- 残した型（フィールドが 2 個以下の 69 個）
  - ページへ渡す JSON の形（`catchup_pagetypes`）: 33 個。
  - 値か訳か、指す先の種類かを分ける型の和: `RangeRef`・`CommitRef`・`BranchRef`・`NoTarget`・`Found`・`NotFound`・`ReadSettings`・`Unusable`・`Refused`。
  - GitHub の答えのフィールドか、入れ替えると誤る 2 つの値: `Issue`・`OpenIssue`・`StackedPr`・`Opinion`・`Answer`・`Conn`・`Repo`・`Ends`。
  - 揃って在るか揃って無い値の組（上の「値の型」の決まり）: `Anchor`・`After`・`ChangeTree`・`PrDiff`。
  - 処理か状態を持つクラス: `Sink`・`Scan`・`_Seat`・`_Tree`・`_Split`・`_Formal`・`_HtmlCheck`。止めるための例外: `_Stay`・`_NoSince`・`MissingField`・`Stop`。
  - 読む所が何か所も在る型か、文字列の値を 2 つ持つ型: `DiffFiles`・`CodeRef`・`Fields`・`Fork`。
- 残した関数は、名前か docstring が呼ぶ側に無い決まりを言う物、同じ形の関数の並びの 1 つ、試験が名前で呼ぶ物。ただし、ほかの関数へ渡すだけの関数は、試験が呼んでいても戻し、試験は渡し先の関数を呼ぶように替えた（戻した `whose_turn_posts.issue_refs` の試験は `ghtext.repo_refs` を呼ぶ）。

### /what-am-i-doing と、使われていない口を消した（2026-12-29、タスク 9fd750）

持ち主の決め（使われていない機能の候補 5 つを全部消してよい）で、次を消した。消す前の形は commit `8dc6adf9183825b049f409ff555188f18ee8e2d8` で読める。このセクションより上の「分けた物」の記録が名指す what-am-i-doing.py・my-turn-prep.py・`transcript`・`text_report` などは、その commit に在る。

- /what-am-i-doing（いま居る会話の経緯を説明するスキル）一式: 入口 `what-am-i-doing.py`・`figure-check.py`、部品 `what_am_i_doing`・`figure_check`・`transcript` と、それだけが読んでいた写し `vendor/claude_auth`。これで `scripts/lib/vendor/` は無くなった。
- /catchup の対象のうち、commit・commit の範囲・ブランチ名・会話の話題と、引数 `--frame`・`--limit`・`--me`・`-R`。対象は番号・URL・今のブランチだけになった。引数なしで、今のブランチに PR も番号も無く、ローカルに未コミットの変更も既定ブランチより先の commit も無いときは、commit に行かず、会話から番号を推定する（決まらなければ聞き返す）。変更の中身が行数の上限で切れたら、`catchup.py` が報告の切れた行に、続きを出すコマンド（`git diff -W` か `gh pr diff`）を書く。`--frame` の代わりに、そのコマンドを打って見る。
- whose-turn.py の文の報告・全員分を出す `--all`・旗 `--json`。出力はいつも JSON で、対象の人の `mine`・`theirs` を一番上の鍵に置く。`Scan` は対象の人のターンとメンションだけを持ち、リアクションもその人のメンションの分だけを引く。works-dispatch の写しと、それを読む `dispatch/nodes/prs.py` も同じ commit で揃えた。
- my-turn-prep.py の `--sync`（ローカルを PR の先頭へ進める）と部品 `my_turn_git`。/my-turn の手順 2 が、同じ確かめを git のコマンドで直に行う。
- 残した物: `changemap`・`changeframe`・`filetree`・`stance`・`outfile` は /catchup が使う。

## 目安の例外（500 行を超えるファイル・50 行を超える関数）

2026-12-08 の時点で、本体のコードに例外は無い（汚れの照合の基準に、見渡しの物は 0 件。数は `git ls-files` に載った attention の本体のコード〔`.py`・`.js`・`.mjs`・`.sh`。生成の印の在る Workflow の台本は除き、その部品を数える〕）。Workflow の台本 2 本は上の「Workflow の台本」で部品に分け、`scripts/lib/vscode_view.py` と works-dispatch の `dispatch/vscode.py` の重なりは、仕組みの部署のタスク 5e5a1f が works-dispatch の側を attention の開き方にそろえて無くした。

- 試験（リポジトリのルートの `tests/`。点検の受け持ち）: 1000 行を超えていた 5 本（`whose-turn-suite.py`・`catchup-case.py`・`catchup-html-suite.py`・`my-turn-prep-case.py`・`my-turn-dig-dry.mjs`）は全部、入口と役目ごとの部品（`tests/whose_turn_suite_*.py`・`catchup_case_*`・`catchup_html_*`・`my_turn_prep_*`・`tests/my_turn_dig_dry_*.mjs`）に分けた（分け方は `tests/layout.md` の決まり 6）。
