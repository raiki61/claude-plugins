# check-world の Workflow の指示文

/attention:check-world が回す 2 本の Workflow の script（`attention/workflows/dig-world.js` と `attention/workflows/dig-lines.js`）が段ごとのエージェントに渡す英語の指示文のうち、観点（段が何を見て、どう判定するか）を、1 つの定数に 1 本の md で置く。データの並べ方と、決まったコマンドを打たせるだけの運び役の文は md にせず、値を組むコードの隣に script の関数か式で書く。訳も付けない（持ち主 2026-11-18。タスク 0e03c3）。script はファイルを読めない（https://code.claude.com/docs/en/workflows の「No direct filesystem or shell access from the workflow itself」）ので、生成器 `attention/scripts/gen-prompts.mjs` が md から JS の関数を作り、script を組むときに区画として入れる。script のほかのコードは部品 `attention/workflow-parts/<script の名>/*.js` に在り、生成器が部品と区画をつないで script を書く（script は手で直さない。部品の並びは生成器の TARGETS の `parts`）。

- `<定数の名前>.md`: エージェントに届く英語の文。正本はこれ。
- `<定数の名前>.ja.md`: 持ち主が読む日本語の訳。頭の `source_sha256` は、訳した時の英語の md の sha256。`about` は、その文がどの段の何かの説明。エージェントには届かない。
- 各 md は、エージェントに渡す 1 本の文の部品（テンプレート）。単体で読むと `{{x}}` が展開されておらず、読む物と返す形（出力のスキーマ）も入っていない。実行時に script が値を埋める。返す形は script 側の出力のスキーマで決まり、md には書かない。

## 指示文を直す手順

1. 英語の `<定数の名前>.md` を直す。受け取る値を足す・消すときは、頭の `vars:` も直し、呼ぶ側（`workflow-parts/<script の名>/` の部品のコード）で値を渡す。
2. `node attention/scripts/gen-prompts.mjs` を打って script を組み直す。壊れた md（下の「止まる物」）なら、書かずに理由を出して止まる。訳が古いと `warning:` の行に、`.ja.md` に書く `source_sha256` の値が出る。
3. `<定数の名前>.ja.md` の訳を英語に合わせて直し、`source_sha256` を 2 の値に書き替える。`node attention/scripts/gen-prompts.mjs --check` が「prompts: up to date」を出せば揃っている。

訳だけを直すときは 3 だけでよい（ハッシュは英語の md の物なので変わらない）。英語だけを直して 2 か 3 を忘れると、main に入った後の CI の空回しの試験（`tests/dig-world-dry.mjs` と `tests/dig-lines-dry.mjs` の `texts`）が赤になる。

## md の書き方

頭（front matter）の `vars:` に、文が受け取る値と型を 1 行ずつ書く。`#` から後はコメント。

- `text`: 文字か数。`{{x}}` でそのまま入る
- `list`: 文字の一覧。`{{x|join:", "}}` で繋ぐか、`{{x|bullets}}` で 1 件ずつ `- ` を付けた行にする（空なら `- (none)`）
- `flag`: 真か偽。`{{#if x}}` の中でだけ使える
- 型の後に `?` を付けると null を許す（`{{#if x != null}}` で分けられる）

本文で使える物:

- `{{x}}`・`{{x|join:"区切り"}}`・`{{x|bullets}}`
- `{{x|or:"代わり"}}`: 値が空の文字か null（一覧なら繋いだ結果が空）のときに代わりの字を出す。`join` の後に繋げる
- `{{#if x}}…{{else}}…{{/if}}`: 文字は空でない、一覧は 1 件以上、flag は真のときに前を出す。`{{else}}` は省ける。`{{#if …}}`・`{{else}}`・`{{/if}}` だけを書いた行は、その行の改行ごと消える（`{{x}}` だけを書いた行は消えず、改行も残る）

`form: list` を書いた md は、本文の `- ` の行が文字の一覧の定数になる。

## 止まる物

生成器は次の md が在ると、script を書かずに止める。

- `vars:` に無い値を本文で使う・`vars:` に在る値を本文で使わない
- 知らないフィルタ・閉じの無い `{{#if}}`

作った関数は、`vars:` の値が渡されないか型が違うと、文を作らずに例外を投げる（`undefined` の字をエージェントに渡さない）。

## dig-world の指示文（world/）

`attention/workflows/dig-world.js`（/attention:check-world が起動する、頼みの手段をほかのやり方と比べる Workflow の script）の観点の文を `attention/prompts/world/` に置く。生成器は `world/` の md から作った関数を dig-world.js の区画（`// ==== world prompts ====` から `// ==== end of world prompts ====` まで）として、部品 `attention/workflow-parts/dig-world/*.js` の間に入れる。

- `LEAK_PROMPT.md`: 段「言い直しの漏れ」。言い直した問題の種類が、頼みの選んだ手段を前提にしていないかを見る。
- `COMPARE_PROMPT.md`: 段「比べる」。頼みの手段と相手の行のやり方を層ごとに比べる。
- `LAYER_RULES.md`: 層の決まり。相手の行を探す段（script の SEARCH_PROMPT）と `COMPARE_PROMPT.md` の `{{layers}}` に入る。

並べ方の文（項目 1 つの `leakItem`・頼みの行の `memberLine`・相手の行の `rowLine`）と、頼みを言い直す段・探す段・一般の構造の段の文は、script の中に在る。直した後は `node attention/scripts/gen-prompts.mjs --check` が「prompts: up to date」を出せば揃っている（2 本の script と訳を見る）。

## dig-lines の指示文（lines/）

`attention/workflows/dig-lines.js` は、依頼の行（PR が作った仕組みを 1 件ずつ、その仕組みが補う前提と並べた一覧に、PR の目的と手段を添えたもの。dig-world.js の入力になる）を作る Workflow の script。/attention:check-world は、PR の今の先頭の commit について依頼の行を書き残した記録（`<PR>-steps/lines.json`）が無いときに、これを起動する。その観点の文を `attention/prompts/lines/` に置く。生成器は `lines/` の md から作った関数を dig-lines.js の区画（`// ==== lines prompts ====` から `// ==== end of lines prompts ====` まで）として、部品 `attention/workflow-parts/dig-lines/*.js` の間に入れる。

- `PURPOSE_PROMPT.md`: 段「目的と手段」。PR の目的の 1 文と、PR が選んだ手段を返す。
- `LINES_PROMPT.md`: 段「依頼の行」。PR が作る仕組みと、それが補う前提を返す。仕組みの部品を言えない PR（版の番号を上げるだけなど）では、言えない理由を返す。

並べ方の文（PR の会話と差分のファイルの置き場と、読むだけの決まり。script の `FILES`）は script の中に在る。

## 小さな関数の共用（helpers.js）

`attention/prompts/helpers.js` は、dig-world.js・dig-lines.js が同じ字で使う小さな関数（文字の掃除の `clean`・写し違いの印の `fnv`・base64 の `b64`・手段の語の `meansWords`・sum の正規化の `canon`・スキーマの部品の `obj` など・args の照合の止めの `argsStop`）の正本。script はファイルを読み込めない（https://code.claude.com/docs/en/workflows の「No module loading」）ので、生成器が script を組むときに、その script が使う名前の定義だけを区画（`// ==== shared helpers: ... ====` から `// ==== end of shared helpers ====` まで）として入れる。どの script がどの名前を取るかは生成器の TARGETS の `helpers`、区画をどの部品の間に入れるかは `parts` の `@helpers`。

- 直すときは helpers.js を直して `node attention/scripts/gen-prompts.mjs` を打つ。script は手で直さない（空回しの試験が、script が部品・md・helpers.js から組んだ物と同じかを見る）。
- 同じ字が 2 本の script に在るのは生成のためで、正本は helpers.js の 1 つ。汚れの照合（`scripts/code-dirt.sh`）は script の置き場 `attention/workflows/` をパスで外し、helpers.js と部品を数える。
- 定義の上のコメントは写さない。何をする関数かは helpers.js の頭に書く。
