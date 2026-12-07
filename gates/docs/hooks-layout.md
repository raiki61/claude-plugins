# gates のフックの部品の分け方（2026-12-08）

gates のフック（`hooks/`）を、役目ごとの部品のファイルに分けた形と、その理由の控え。読むのは、gates のフックを直す担当（点検）。
決まりの元は [docs/standards/module-boundaries.md](../../docs/standards/module-boundaries.md)（リポジトリのルートから見たパス）の決まり 2〜5。
依存の向きの正本は [gates/tach.toml](../tach.toml) で、CI の Tach が見る。この文書は、向きに書けない「なぜこう分けたか」だけを書く。

## 変えない物

- フックの入口のファイルの名前とパス（`coldread-gate.py`・`dest-gate.py`・`search-gate.py`・`wait-gate.py`）。`hooks/hooks.json` と、試験・ほかのプラグインがこのパスで起動する。
- 入口の引数（`coldread-gate.py` の `docs-record`・`branch-check` など）と、標準入出力の JSON の形。
- `coldread-gate.py` から引ける名前。試験と `gate_shell.load_coldread()` は、入口をパスから読み込み、`g.KINDS`・`cr.log_line` のように名前で引き、差し替える。入口は部品の名前を全部写し、差し替えを同じ物を持つ部品へ伝える（`coldread-gate.py` の `_Entry`）。

## coldread（投稿の初見読みと、手元の文書の初見読み）

部品は `coldread_*.py`。名前の頭を揃えるのは、試験の一部（`tests/run.sh` の版の置き場の写しと、`tests/coldread-fix-case.py`・`coldread-table-case.py`・`coldread-usage-case.py`）が `coldread_*.py` の glob で部品を集めるため。頭の違う部品を足すと、その試験の写しから漏れる。
部品の並びと受け持ちは `coldread-gate.py` の docstring の終わりに在る。部品を足したら、入口の `_PART_NAMES` と `_PARTS` にも足す（足さないと、入口から名前を引けず、差し替えも伝わらない）。

## searchgate（/ やホームの全体から探すのを止める）

分ける前は `search-gate.py` 1 本（1842 行）で、cd と変数の追い（`Scope`。520 行）は、読み込んだ coldread の型を親にするために関数の中で作っていた。今は次の 5 つの部品と入口に分けた。

- `searchgate_limits`: 1 つのコマンドの検査で読む量の上限と、読んだ量 `SPENT`。`SPENT` は部品の間で 1 つの dict を共有するので、入れ替えずに中身だけを替える。
- `searchgate_paths`: 何を広い場所と見るか・パスを比べる形・起点の解き方・止める合図の `Hit`。
- `searchgate_text`: コマンドの字の読み（置換の中身・引用したヒアドキュメントの本文を除く）。
- `searchgate_tools`: 探すツールごとの引数の読み（find・fd・rg・grep の起点、前置を越えた走るコマンド、殻に渡す中身、粗選別の `WORD_RE`）。
- `searchgate_scope`: cd と変数の追い。`ScopeFlow` を関数の外の class にし、`scope_class(cr)` が coldread の `BodyFiles` と合わせた型を作る（中で coldread を指すのは `self._cr`）。

入口に残すのは、入力の読み（`main`）・コマンドを単純コマンドに割って見る流れ（`check_command`・`check_simple`・`before_scope`）・止め方（`deny`）。
coldread-gate.py は重いので、今までどおり探すツールの語が在るときだけ読み込み、そのときに `Scope` の型を作る。部品は coldread の部品を import せず、入口が読んだ物を引数 `cr` で受ける（Tach の向きに coldread を入れない）。
試験は searchgate をプロセスとして起動するだけで、中の名前を引かない（`tests/searchgate-suite.py`）。中の名前を動かしても試験の側は直さなくてよい。ただし、`re.split` などの書き方を見る検査（`tests/coldread-fix-case.py` の 53）は部品のファイルを glob で集める。

## waitgate（手で書いた待ちのループを止める）

- `waitgate_text`: コマンドの字から、シェルが走らせる所だけを取り出す（`executed_text`）。読み方の迷う所（コメントか分からない `#`・`$( )` の中のヒアドキュメントの閉じ方）は、このモジュールの旗（`COMMENTS`・`EARLY_CLOSE`）で読み方を選ぶ。旗を替えて読み直すのは `read_both_ways` だけで、旗と旗を読む関数は同じモジュールに置く（別のモジュールに分けると、書き換えた旗が読む側に届かない）。`#` の読み方を決める `hash_kinds` の 1 回の読みは `_HashScan` で、字の種類ごとのメソッドに分けた。
- 入口の `wait-gate.py` に残すのは、ループと待ちの語の形・止める訳の文・判定（`reason_in`）。
