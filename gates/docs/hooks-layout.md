# gates のフックの構成図と置き場の決まり（2026-12-08）

gates のフック（`gates/hooks/`）の、どのファイルが何を持ち、何を読むかの図と、新しいファイルを置く場所の決まりと、今の形に分けた理由の控え。
読むのは、gates のフックを直す担当（CI とルートの `tests/` も受け持つ「点検」）。ルートの `tests/` と `.github/` の図は [tests/layout.md](../../tests/layout.md) に在る。
決まりの元は [docs/standards/module-boundaries.md](../../docs/standards/module-boundaries.md)（リポジトリのルートから見たパス）の決まり 2〜5。
モジュールの依存の向きの正本は [gates/tach.toml](../tach.toml) で、CI の Tach（モジュールごとに読んでよい先を書き、外れた import を赤にするツール）が見る。下の図と tach.toml が食い違ったら tach.toml が正しい。

## 変えない物

- フックの入口のファイルの名前とパス（`coldread-gate.py`・`dest-gate.py`・`search-gate.py`・`wait-gate.py`）。`hooks/hooks.json` と、試験・ほかのプラグインがこのパスで起動する。
- 入口の引数（`coldread-gate.py` の `docs-record`・`branch-check` など）と、標準入出力の JSON の形。
- `coldread-gate.py` から引ける名前。試験は、入口をパスから import し、`g.KINDS`・`g.log_line` のように名前で引き、差し替える。import された入口は部品の名前を全部写し、差し替えを同じ物を持つ部品へ伝える（`coldread_facade` の `_Entry`）。フックが起動したときは写さない（下の「起動で読む物」）。

## 構成図

入口は 4 本で、中身は役目ごとの部品に在る。矢印は「import する」の向きで、どの部品も自分より下の物だけを読む（循環しない）。「下」は読まれる側（`tach.toml` の `depends_on` に書かれる先）、「上」は読む側。一覧の並びの上下とは別で、下の coldread の部品の一覧は、下回り（読まれる側）を先に書く。

- 入口（`hooks.json` が起動する。Tach では `<root>`）
  - `coldread-gate.py`: 投稿の初見読み（引数なし）・ローカルの文書の初見読み（`docs-record`・`docs-check`・`docs-check-async`・`docs-session-end`）・main に入れる前のゲート（`branch-check`）・手で 1 本読む（`read`）。coldread は、会話の経緯を持たない読み手（`claude -p`）に、投稿の本文やローカルの文書を初見で読ませて通じるかを確かめる仕組みで、この入口が 1 つにまとめている。中身は下の `coldread_*` に在り、起動されたときは `coldread_run`、import されたときは `coldread_facade` に渡すだけ。
  - `search-gate.py` → `searchgate_*`。`wait-gate.py` → `waitgate_*`。`dest-gate.py`（投稿の宛先を許可一覧で縛る）は部品を持たない。この 3 本は `gate_shell` を読む。シェルの字の解析は coldread の部品を借り、要るときだけ関数の中で読む（`search-gate.py` は探す語が在るときに `coldread_syntax`、`dest-gate.py` は許可一覧が在るときに `coldread_ghcalls`）。
- 殻の共有: `gate_shell`（標準入出力を UTF-8 に・止めた記録を書いて拒む口）→ `vendor.claude_auth` と、止めるときだけ `coldread_common`・`coldread_log`・`coldread_verdict`。
- フックの入力の形: `hook_input`（何も読まない）。4 本の入口が、標準入力の JSON をここで 1 度だけ型 `HookInput` に直し（`read_hook_input`）、中の部品はフィールドで読む。形の違う入力は `HookInputError` にし、止めるか通すかは入口が決める。
- 字の位置の探し: `gate_chars`（何も読まない）。閉じる字まで飛ぶ（`find_or_end`・`past`）・`\` で引用していない字を探す（`unescaped`）・字ごとに引用の中かを渡す（`quoted_chars`）・引用を数えながら 1 字越える（`past_plain`）。公開の名前は `__all__`。シェルの文法もゲートの決まりも持たず、coldread・searchgate・waitgate の字の読みが使う。
- 認証: `vendor/claude_auth.py`（Tach では `vendor.claude_auth`、読む側は `from vendor import claude_auth`。読み手の `claude -p` を起動するときに、認証を子の環境へ足す部品。`coldread_common` は、状態の置き場を決めるときに、Claude Code の設定の置き場の求め方をこの部品から借りる）。正本はリポジトリの `libs/claude-auth/claude_auth.py` で、ここは写し。直すのは正本だけ（`scripts/shared-copies.py` が揃える）。`vendor/` は写しだけの置き場で、`vendor/__init__.py` は空（置き場と読み方の決まりは docs/standards/shared-libraries.md の決まり 5・7）。
- coldread の部品（一覧の先に書いた物ほど下回り。「→」は、左の部品が右の部品を読む（import する）向き。「何も読まない」は、ほかの部品を import しない意味）。「投稿」は、`gh` で GitHub に書き込むコマンド（issue・PR の本文やコメントなど）と、works-dispatch の結果報告（`--deliver`）の送信を指す。works-dispatch は、部署（作業ごとの別の会話）を立てて頼み・結果報告を返すこのリポジトリのプラグイン（`works-dispatch/`）
  - `coldread_lib`（何も読まない）: OS のファイルと git の扱い。ロック（`locked`）・一時のファイルを経た書き出し（`replace_text`）・本人だけが読める書き込み（`write_private`）・JSON の控えの読み（`read_dict`）・TOML の読み（`read_toml`）・記録を `.1` に替える所（`rotate`）と末尾の読み（`tail_lines`）・git の呼び方（`git_bytes` は bytes、`git_text` は字）。公開の名前は `__all__`。ゲートの決まり（置き場・上限の値・知らせの文）を持たず、失敗の知らせ方は呼ぶ側が引数 `warn` で渡す。2 つ目のプラグインが要るときに `libs/` へ切り出す元（[docs/standards/shared-libraries.md](../../docs/standards/shared-libraries.md) の決まり 1）
  - `coldread_common`: 状態の置き場・上限と時間切れの値・失敗の知らせ（`_lost`）・部品が共有する型（下の「値の型」）→ `vendor.claude_auth`
  - シェルの字の解析（下の「投稿の判定」）: `coldread_lex`（何も読まない）・`coldread_subst` → lex・`coldread_shield` → lex・`coldread_normalize` → lex・subst・shield・`coldread_shell` → lex・subst（lex のほかは `gate_chars` も読む）
  - `coldread_dispatch`: works-dispatch の結果報告の読み（送る要約のうち持ち主に向けた問い `[[open]]` だけの取り出し `owner_view` と、送った本文を覚えるための要約の値 `sent_digests`）→ lib
  - コマンドの見分け: `coldread_heads` → lex・shell・`coldread_values` → common・lex・shell・`coldread_ghargs` → lex・heads・`coldread_classify` → lex・heads・values・ghargs
  - `coldread_ghview`（何も読まない）: 画面の材料として gh から取る JSON の形（issue・PR・コメント・リポジトリ）
  - `coldread_screen`: 投稿先の画面 → lib・common・heads・ghargs・ghview
  - 本文の取り出し: `coldread_bodyenv` → common・shell・heads・values・`coldread_bodywriters` → bodyenv ほか・`coldread_bodyfiles` → bodywriters ほか・`coldread_body` → 上の部品
  - `coldread_log`: 記録の書き方・期限の知らせ → vendor.claude_auth・hook_input・lib・common
  - `coldread_findings`（何も読まない）: 読み手の指摘。種類の表 `KINDS`・答えの JSON Schema・指摘 1 件の型 `Finding` と 1 回の読みの型 `Findings`・止めない側に下げる口 `demote`
  - `coldread_verdict`: 依頼文（観点の正本 `COLD_PROMPT`）・前の回の引き継ぎ・allow と deny → common・screen・log・findings
  - `coldread_result`: 読み手の `claude` が返す JSON の読み（答えと使用量）→ findings
  - `coldread_reader`: 読み手（`claude -p`）の起動 → vendor.claude_auth・hook_input・lib・common・log・findings・result
  - ローカルの文書の部品 `coldread_doc_*`（下の「ローカルの文書の初見読み」）→ 上の部品
  - `coldread_docs`: 文書を書いた会話（「役」。サブエージェントのこともある）がターンを終えるときに、その役が書いた文書のうちまだ読ませていない物を読み手に読ませ、指摘をその役に返す。入口のサブコマンド `docs-check` の口 `coldread_doc_end` が、読む物か書く注記の在るときだけ読む → 文書の部品
  - 入口の 2 つの使われ方: `coldread_run`（起動されたとき。引数で口を振り分け、その口の部品だけを読む）・`coldread_facade`（試験が import したとき。隣の `coldread_*.py` をファイルの一覧から全部読む）
  - ほかのゲートに貸す名前の束: `coldread_syntax`（`search-gate.py` へ。シェルの字の読み）・`coldread_ghcalls`（`dest-gate.py` へ。gh の呼び出しの読み）
  - 投稿のゲート（次の 4 本。先に書いた物ほど下回り）
    - `coldread_postnotes`（書き手に返す文）→ hook_input・common・screen・verdict・`coldread_doc_state`
    - `coldread_postround`（書き直しの回の記録と、読み手に読ませる本文の選び）→ postnotes・hook_input・lib・common・dispatch・classify・screen・body・log・findings・verdict・`coldread_doc_state`
    - `coldread_post`（検査の本体の `inspect`）→ postnotes・postround・hook_input・common・dispatch・heads・classify・screen・bodyenv・body・log・findings・verdict・reader・`coldread_doc_state`
    - `coldread_pretool`（フックの口の `main`。走る前の文書の控えを取り、送るコマンドの語が無ければここで通す）→ hook_input・common・lex・`coldread_doc_snap` と、語が在るときだけ post、読み手の中で起動したときだけ log
  - main に入れる前のゲート（次の 3 本）
    - `coldread_branchmarks`（判定の控えと問い直し。メインブランチの版との比べ・前の回の詰まり）→ 上の部品と `coldread_doc_state`・`coldread_doc_excerpt`・`coldread_doc_read`
    - `coldread_branchdocs`（ブランチが main から分かれた後に書いた文書を git の履歴から選び、読み手に読ませる版と、比べる前の版を決める。ほかの文書から移しただけの行と、main に前に在った版へ戻しただけの文書を見分けて、読む物から外せるようにする。`--land` が環境変数で渡す、読む commit とブランチの名前もここで受け取る）→ lib・`coldread_doc_state`・`coldread_doc_base`
    - `coldread_branch`（入口のサブコマンド `branch-check` の中身。ブランチが足したか書き換えた文書を読み手に読ませ、詰まりが在れば main に入れるのを止める）→ branchmarks・branchdocs と `coldread_doc_state`・`coldread_doc_excerpt`・`coldread_doc_pick`・`coldread_doc_read`（下の「ローカルの文書の初見読み」の部品）
- searchgate の部品: `searchgate_limits`（何も読まない）・`searchgate_paths`（何も読まない）・`searchgate_text` → gate_chars・limits・`searchgate_words` → text・`searchgate_tools` → limits・`searchgate_layout`（何も読まない）・`searchgate_reach` → layout・`searchgate_scope` → limits・paths・layout・reach
- waitgate の部品: `waitgate_flags`（何も読まない）・`waitgate_ends` → gate_chars・flags・`waitgate_hash` → gate_chars・flags・ends・`waitgate_shells`（何も読まない）・`waitgate_heredoc` → gate_chars・ends・hash・shells・`waitgate_text` → gate_chars・ends・hash・shells・heredoc
- `run-python.sh`: フックと手で打つコマンドが Python を選ぶ入口（OS をまたぐ標準 docs/standards/cross-os.md）。gates の名前と、`--min` を省いたときの版（3.9）を決めて、選び方の本体 `vendor/pick-python.sh` を読む。`vendor/pick-python.sh` はリポジトリの `libs/pick-python/pick-python.sh` を正本とする写しで、`scripts/shared-copies.py` が同じ中身かを確かめる（直すのは正本）。

## 起動で読む物

フックは Bash のコマンドのたびに走り、部品を読む時間がそのまま待ち時間になる。だから、どの口も要る部品だけを読む。

- 要る場合の決まった部品は、使う関数の中で import する。遅らせる import の既製の手のうち、標準の `importlib.util.LazyLoader` は、読み込みの失敗が後の別の所で出るので使わない（Python の文書も、起動の時間が大事な場合のほかは勧めない。https://docs.python.org/3/library/importlib.html#importlib.util.LazyLoader ）。`lazy import` の文（https://peps.python.org/pep-0810/ ）は Python 3.15 からで、gates が動く下限の 3.9 では書けない。
- 口ごとの本数の線は [gates/import-lines.toml](../import-lines.toml) に在り、`scripts/import-lines.py` が軽い検査と CI で見る。超えたら、その回に要らない部品を関数の中の import に移す。減ったときも赤になる（途中で落ちて少なく数えた物を緑にしないため）ので、数を書き直す。
- 2026-12-28 に測った中央値（Linux 1 台、15 回ずつ。Python の起動だけなら 7 ミリ秒。「本」は、1 回の起動で読んだ gates のモジュールの数）: 投稿でない Bash の前は 48 本・59 ミリ秒から 11 本・30 ミリ秒、Bash の後は 48 本・61 ミリ秒から 23 本・36 ミリ秒、ターンの終わりは 48 本・56 ミリ秒から 12 本・29 ミリ秒、grep の前の探しのゲートは 56 本・64 ミリ秒から 24 本・38 ミリ秒（タスク 101ff2）。

## 値の型

字で渡す値の取り違えを、型の検査（mypy の strict。`gates/mypy.ini`）が止める形にする。

- 読めた値と読めなかった訳は、`(値, 訳)` の組でなく別の型で返す（本文ファイルの `str | Unread`、`--input` の JSON の `str | BadJson | None`、文書の `DocText | Skip`）。呼ぶ側は型で分ける。
- 決まった語のどれかを取る値は `typing.Literal` の型を付け、語の一覧の隣に置く（指摘の種類 `Kind`、投稿先の種別 `ViewKind`・`ItemKind`・`ReviewKind`、読み方 `Mode`、文書の口 `DocMode`、本文の旗の種別 `BodyKind`、ブロックの頭の語 `BlockWord` など）。分岐の最後には `coldread_common.assert_never` を置く。走ったときに例外でなく止める文へ倒す所（`BodySink._add_kind`）は、どの分岐でも値を返す形にし、書き忘れを mypy の missing return で止める。
- 並べて渡す識別子とパスは `typing.NewType` で分け、値の生まれる部品に置く: `hook_input` の `SessionId`・`ShortSid`（先頭の 8 字）・`AgentId`、`coldread_common` の `Target`（投稿先の綴り）・`Fingerprint`（本文の指紋）、`coldread_lib` の `GitRoot`・`Commit`・`RelPath`、`coldread_doc_rows` の `Role`、`coldread_doc_state` の `PendingPath`、`coldread_doc_queue` の `ClaimPath`。字を何にでも使う引数（コマンド・本文）には付けない。

## 新しいファイルの置き場の決まり

1. フックの入口を足すときだけ、名前に `-` を使う（`<名前>-gate.py`）。`hooks.json` に書き、`tach.toml` の `<root>`（Tach が、どのモジュールにも入らないコードの集まり、ここでは 4 本の入口を指す名前）の `depends_on` に読む部品を書く。
2. 入口の中身は、入口の名前の頭を揃えた部品に置く（`coldread_*`・`searchgate_*`・`waitgate_*`）。`-` は `_` に、`-gate` は落とす。coldread の部品は `coldread_` で始める（試験の一部が `coldread_*.py` の glob で部品を集める。下の「coldread」）。
3. 2 つ以上の入口が使う物は、どれかの入口の部品に置かず、入口の殻の物（標準入出力・記録・拒む口）は `gate_shell`（`hooks/gate_shell.py`）に、フックの入力の形は `hook_input`（`hooks/hook_input.py`。入口だけでなく中の部品も型を読むので、殻と分ける）に、字の位置の探しは `gate_chars`（`hooks/gate_chars.py`）に置く。gates 以外のプラグインも使う物は、`libs/` に正本を置き、`hooks/vendor/` に `scripts/shared-copies.py` の写しで置く（`claude_auth` と同じ）。
4. 部品を足したら、同じ commit で `tach.toml` に `[[modules]]` と `depends_on` を書き、入口が import するなら `<root>` にも足す。coldread の部品は `coldread_facade` がファイルの一覧から読むので、名前を並べる所は無い。
5. 部品は自分より下の物だけを読む。上の部品の物が欲しくなったら、その物を下の部品へ移す（循環を作らない）。
6. 1 つの部品には、変わる理由が 1 つの物だけを置き、docstring の 1 行目にそれを書く。部品は 1 ファイル 500 行以下、関数はルートの `ruff.toml` の線（文の数 PLR0915 と複雑さ C901）以下に収め（このリポジトリの持ち主が 2026-12-08 に線を置くと決めた。コードの大きさ・複雑さ・重なりなどを見る検査 `scripts/code-dirt.sh` が軽い検査と CI で止める）、超えるなら部品か段ごとの関数に分ける。例外は下の「長い関数の分け方」の末に書く。

## coldread（投稿の初見読みと、ローカルの文書の初見読み）

部品の名前の頭を `coldread_` に揃えるのは、試験の一部（`tests/coldread-rules-case.py` の部品・`coldread-table-case.py`・`coldread-usage-case.py`）が `coldread_*.py` の glob で部品を集めるため。頭の違う部品を足すと、その試験の見る範囲から漏れる。
works-dispatch の結果報告の読み（`owner_view`・`sent_digests`）は、シェルの字の解析ではないので `coldread_shell` から `coldread_dispatch` へ移した（`coldread_shell` の変わる理由をシェルの文法だけにする）。

### 投稿の判定（シェルの字の解析・コマンドの見分け・本文の取り出し）

分ける前は `coldread_shell`（1381 行）・`coldread_classify`（1197 行）・`coldread_body`（870 行）の 3 本だった。今は次のように分けた（一覧の先に書いた物ほど下回り）。

- `coldread_lex`: シェルの字を読む下回り。本文を運ぶ旗と予約語と区切りの表・盾の印の形・ヒアドキュメントの区切りの語（探しのゲートの `searchgate_text` も引く）・括弧と case と # の読み。読めないと決めたことを伝える `_Unreadable` もここに置く。段を積みながら字を読む class の土台 `StagedReader` もここに置き、盾と `normalize_shell` が継ぐ。
- `coldread_subst`: `$( )`・`` ` ` ``・`${ }` の置換の範囲と、展開される置換・変数が在るかの見分け。
- `coldread_shield`: ヒアドキュメントの盾（`shield_heredocs`）。1 回の読みは `_Shield` の class で、どの段でどの字をどう読むかの表（`_STEPS`・`_CODE`）と、読みの `_on_*` のメソッドに分けた。`$'…'` の書き方も、`\` の次の字で引く表（`_ANSI_C_READERS`）で開く。
- `coldread_normalize`: 行継続と注釈の除去（`normalize_shell`。1 回の読みは `_Normalize` で、`_Shield` と同じ形の表を持つ）と、盾と合わせた前処理の口（`prepare`）。
- `coldread_shell`: トークン化と単純コマンドへの区切り。shlex は引用を落とすので、引用の外の区切りは型 `Operator`、ほかは語（`str` か `Word`）で渡し、後ろの段は区切りかを字でなく型で見る（引用した `')'`・`\;` は語）。`Word` の `shown` は、字のままの `$`・`` ` `` を伏せた写しで、語の中の置換はここから探す。
- `coldread_heads`: コマンドの頭の見分け（前に付く env・sudo・xargs などを越えたコマンドの名前）と、gh と works-dispatch の呼び出しの見つけ方。
- `coldread_values`: 本文の旗の値の読み。値を積む口 `BodySink` は値の種類ごとのメソッド（`_add_json`・`_add_text`・`_add_file`）に分けた。試験（`tests/coldread-table-case.py`）は実装の `blocked.append("…")` の字を AST で集めて止めた理由の一覧と照合するので、メソッドの中でも `self.blocked` でなく `blocked` の名前で積む。
- `coldread_ghargs`: gh の引数列の表と読み（旗の表・サブコマンド・案内の旗・gist と agent-task の位置引数・gh api の宛先のパス）。
- `coldread_classify`: 投稿の判定の口。`classify` の 1 回の読みは `_GhArgs` で、段（読みに進むかの判定・旗・位置引数・graphql）ごとのメソッドに分けた。
- `coldread_bodyenv`・`coldread_bodywriters`・`coldread_bodyfiles`: gh が読む本文ファイルと変数の静的な解き（`BodyFiles`）。本文ファイルを同じコマンドの中で書く物の見分けは、mixin の `FileWriters`（`coldread_bodywriters`）に分けた。
- `coldread_body`: コマンドの解析（`analyze`。単純コマンドごとの段 `_read_command`（`_calls_in`・`_read_calls`・`_note_miss`）と置換の中の足し `_add_inner`）と、置換の中の読み。コマンドの全体も置換の中身も同じ `_read_text` で語と単純コマンドに割り、読めなければ `_Unparsed` を投げて `analyze` が parsed=False に替える。

### ローカルの文書の初見読み（coldread_doc_* と coldread_docs）

「役」は、文書を書いた会話（親の会話か、サブエージェント）。「待ちの一覧」は、書いたのにまだ読まれていない文書のパスを役ごとに溜める帳面で、場所は `coldread_doc_state` が決める。「切られた口」は、読みの途中で止まった読む口。

分ける前は `coldread_docs.py` 1 本（1638 行）に、記録の口（docs-record）と読む口（docs-check）と、main に入れる前のゲート（`coldread_branch`）・投稿のゲート（`coldread_post`）が借りる部品が同居していた。`coldread_branch` は 1 本の読みと抜き出しを借りるだけなのに、読む口の流れ全体に依存していた。今は次のように分けた（一覧の先に書いた物ほど下回り）。

- `coldread_doc_state`: 状態の置き場のパス・1 回の終わりの読みの時間と数の上限・役の名前と待ちの一覧の場所・帳面（JSON の行）の読み書き・読んだ中身の一覧・詰まりを返した文の一覧・指摘の全文の書き出し。読む文書の部品は `coldread_doc_rows` だけ。
- `coldread_doc_rows`: 帳面の行と控えの JSON の形（書いた印 `Claim`・Bash の窓 `Window`・Bash が走る前の控え `Snap`・書く前の版 `Base` など）→ hook_input・lib（型だけ）。ファイルとの行き来は、各々の `of`（読む）と `raw`（書く）だけが知る。
- `coldread_doc_snap`: Bash が走る前の文書の控え（`docs_snapshot`）と、その読み・片付け。投稿のゲートが Bash のたびに呼ぶので、記録の口から分け、コマンドの解析を読まない。
- `coldread_doc_writes`: Bash のコマンドの字から、どの文書を書いたかを読む。git を見ない。
- `coldread_doc_base`: 書く前の版の控え（記録の口が置く）と、控えからの取り出し（読む口が読む）。
- `coldread_doc_excerpt`: 前の版と比べて、書き換えた所を含むセクションを抜き出す。字の比べだけ。
- `coldread_doc_pick`: 待ちの一覧の文書のうち、読む物の選び（短い・読まない印・一時の置き場・キャッシュの置き場・.git の下・生成物の印を外す）。
- `coldread_doc_queue`: 待ちの一覧を読みかけ（`.reading`）に替えて取る手順と、読みの途中で止まった読む口（切られた口）が残した読みかけの取り戻し・丸 1 日取り戻されない読みかけが覚えた中身を忘れること（`_forget_left`）。
- `coldread_doc_read`: 文書 1 本の読み（依頼文・読み手の起動・指摘の文の形・読めなかった訳・手で読ませるコマンド `read_cmd`）。
- `coldread_doc_record`: 記録の口。走る前の控えと走った後の差・書くツールの入力の読みと、書いた役の commit からの拾い・同じ作業ツリーで並んで動く役のうち、どの役が書いた文書かの見分け・待ちの一覧への書き足し。
- `coldread_doc_told`: 前に返した詰まりを、引いた文が変わらない間は返し直さない見分け。
- `coldread_doc_clear`: `/clear` で終わった会話の帳面（入口の `docs-session-end`）。
- `coldread_docs`: 終わりの読みの本体。待ちの一覧を取り、読む物を選び、並べて読ませ、前に返した変わっていない文への詰まりを外し、指摘を書いた役か親の会話に返す。全体の設計の注（なぜ書いた後に記録して終わりに読むか）は、このファイルの頭に在る。
- `coldread_doc_end`: 終わりの口（入口の `docs-check` と `docs-check-async`）。待つ口（`docs-check`。読み終えるまでターンの終わりを待たせる）と裏の口（`docs-check-async`。ターンを待たせずに裏で読む）のどちらが読むかを決め、読む物も書く注記も無ければここで終える。在るときだけ `coldread_docs` を読む。

main に入れる前のゲートと投稿のゲートの部品（`coldread_branch*`・`coldread_post*`）は、要る部品を直に読み、`coldread_docs` を読まない。
`coldread_branch` と `coldread_post` は 1 つに戻さない。2026-12-27 に、2 つを一緒に変えた 8 つの commit（`19d63d927` から `35d8f6634`）の中身を読むと、どれも 8〜57 ファイルをまとめて変えた作り直しか語の直しで、2 つが同じ決めごとを持つための変更は無かった。代わりに、`coldread_branch` に同居していた決めごと（どの文書のどの版をブランチが書いた物と見るか）を `coldread_branchdocs` に分けた。git の読みと `--land` の約束が変わる変更はそこだけに、読ませ方と止め方が変わる変更は `coldread_branch` だけに当たる（タスク 92aa54）。
長かった `_read_claimed`（93 行）・`docs_check`（81 行）・`_take_pending`（63 行）・`branch_check`（107 行）は、段ごとの関数に分けた。段の順と記録の行は変えていない。

## searchgate（/ やホームの全体から探すのを止める）

分ける前は `search-gate.py` 1 本（1842 行）で、cd と変数の追い（`Scope`。520 行）は、読み込んだ coldread の型を親にするために関数の中で作っていた。今は次の部品と入口に分けた。

- `searchgate_limits`: 1 つのコマンドの検査で読む量の上限と、読んだ量 `SPENT`。`SPENT` は部品の間で 1 つの `Spent` を共有するので、入れ替えずに中身だけを替える。
- `searchgate_paths`: 何を広い場所と見るか・パスを比べる形・起点の解き方・止める合図の `Hit`。
- `searchgate_text`: コマンドの字の読み（置換の中身・引用したヒアドキュメントの本文を除く）。
- `searchgate_words`: 語の読み。中に `"` を持つ二重引用の中の置換と `` ` … ` `` の中身を、元に戻せる字に隠してから語に割り、語の中の置換の中身を取り出す。探す語が在るときだけ、使う関数の中で読む。
- `searchgate_tools`: 探すツールごとの引数の読み（find・fd・rg・grep の起点、前置を越えた走るコマンド、殻に渡す中身、粗選別の `has_search_word`）。
- `searchgate_layout`: 単純コマンドごとの囲むブロックと区切り（`layout`。1 回の読みは `_Layout`）と、繰り返しの頭の語 `LOOPS`。
- `searchgate_reach`: cd の効果が後ろのコマンドに届くか・必ず走ったかの読み。`ScopeFlow` の基底の class `CdReach` で、状態（`self.lay` と控えの表）は `ScopeFlow.__init__` が作る。
- `searchgate_scope`: cd と変数の追い。`ScopeFlow(CdReach)` を関数の外の class にし、`scope_class(cr)` が coldread の `BodyFiles` と合わせた型を作る（中で coldread を指すのは `self._cr`）。

入口に残すのは、入力の読み（`main`）・コマンドを単純コマンドに割って見る流れ（`check_command`・`check_simple`・`before_scope`）・止め方（`deny`）。
長かった字の読みは、1 回の読みを class にした: `without_quoted_bodies`（115 行）は `_QuotedBodies`、`layout`（97 行）は `_Layout`（どちらも字か語の種類ごとの `_on_*` のメソッド。読み切れない形は `_Unreadable` を投げる）。`_close`（67 行）は読みの本体 `_close_scan` を、`substitutions`（70 行）は数え方の中身も読む所 `_read_past_close` を、`ScopeFlow._walk`（84 行）は 1 回のたどりを `_Walk` の class に、届き方の引き `_flow_of` と cd を場所ごとに当てる所 `_cd_places` を関数に分けた。入口の `check_command`（95 行）は、読みに進むかの確かめ（`_worth_reading`）・読めない形（`_unparsed`）・1 つの写しの読み（`_check_text`）・単純コマンド 1 つの読み（`_check_one`）に分けた。
解析部（`coldread_syntax`）は、探すツールの語が在るときだけ読み込み、そのときに `Scope` の型を作る。部品は coldread の部品を import せず、入口が読んだ物を引数 `cr` で受ける（Tach の向きに coldread を入れない）。
試験は searchgate をプロセスとして起動するだけで、中の名前を引かない（`tests/searchgate-suite.py`）。中の名前を動かしても試験の側は直さなくてよい。ただし、`re.split` などの書き方を見る検査（`tests/coldread_rules_words.py` の `regex_split_counts_are_keywords`）は部品のファイルを glob で集める。

## waitgate（手で書いた待ちのループを止める）

- `waitgate_text`: コマンドの字から、シェルが走らせる所だけを取り出す口（`executed_text`）。引用符の中身を走らせる形（`bash -c`・`eval`）の読み直しと置換の中身もここ。
- `waitgate_flags`: 読み方の迷う所（コメントか分からない `#`・`$( )` の中のヒアドキュメントの閉じ方）の旗（`COMMENTS`・`EARLY_CLOSE`）と、旗を替えて読み直す `read_both_ways`。旗は読みの途中で替えるので、読む側（`waitgate_hash.comment_at`・`waitgate_ends.heredoc_end`）は `from import` で名前を写さず、`import waitgate_flags as flags` と書いて `flags.COMMENTS` のように属性で引く（名前を写すと、替えた旗が読む側に届かない）。
- `waitgate_ends`: バッククォートとヒアドキュメントの閉じの位置と、ヒアドキュメントの頭の形。
- `waitgate_hash`: `#` をコメントの始まりと読むか（`comment_at`）。`#` の読み方を決める `hash_kinds` の 1 回の読みは `_HashScan` で、字の種類ごとのメソッドと、字からメソッドを引く表（`_QUOTED`・`_CODE`）に分けた。
- `waitgate_shells`: 中身をシェルが走らせる形の見分け（`bash -c '…'`・`eval "…"`・`bash <<EOF`）。
- `waitgate_heredoc`: ヒアドキュメントの中身を外す（`drop_heredoc_bodies`）。終わりの語を引用しない中身の `$( )` と `` ` … ` `` は、外のシェルが走らせるので残す。
  - `Scan`（この部品の class）は、コマンドの字を 1 回読み、ヒアドキュメントの位置と、引用符と `$( )` の閉じる位置を控える。`$( )` の中のヒアドキュメントも同じ 1 回で見つけるので、入れ子ごとに読み直さない。
  - `waitgate_text` も、引用符と `$( )` の閉じる位置を `Scan` から受け取る。別の読みを持つと、コメントの中の `'` などで閉じる所が食い違い、後の行のループが隠れる。
  - `Scan` は `` ` … ` `` の中を読まず、閉じる `` ` `` の次へ飛ぶ。シェルは `` ` … ` `` の中の `\$` などの `\` を先に外してから中を読むので、外す前の字を読むと置換を見落とすため。中は、`waitgate_text` が `\` を外した字を作り、別のコマンドとして読む。
- 入口の `wait-gate.py` に残すのは、ループと待ちの語の形・止める訳の文・判定（`reason_in`）。

## 重なりを寄せた所と、寄せなかった所

- 寄せた: git の出力を字で読む形（UTF-8 で読み、読めない字は置き換える）は 13 か所に散っていたので、`coldread_lib.git_text` 1 つにした。commit の SHA を ASCII で読む所と、読めない字を誤りにする所（`_branch_text`・`_cat_blobs`）は意味が違うので `git_bytes` のまま。
- 寄せた（タスク 19c87d）: JSON の控えを読み、無い・壊れた・物（dict）でないときに None にする形は 10 か所（`coldread_doc_base`・`coldread_doc_record` に 3・`coldread_branchmarks` に 2・`coldread_postround`・`coldread_log` に 3）に散っていたので、`coldread_lib.read_dict` 1 つにした。壊れた控えを `_lost` で知らせるかは前と同じく呼ぶ側が決める（引数 `warn` と `what`）。物でない JSON は、前は呼ぶ側の多くで `.get` の例外になっていた。
- 寄せた（タスク 19c87d）: git を `subprocess.run` で直に起動していた 4 か所（`coldread_doc_base._cat_blobs`・`coldread_doc_pick._generated`・`coldread_reader.reader_source` の 2 つ）を `git_bytes` にした（標準入力を流す引数 `stdin` を足した）。`reader_source` は、前は、作業フォルダが git の作業ツリーの外のとき（`git config` の終了コードが 0 でも 1〔属性が無い〕でもない）だけ、そこで打ち切って返していたが、今は属性が無いときと同じに後の処理へ続ける。作業ツリーの外では後の git（`worktree list`・`rev-parse`）も失敗するので、帰属は前と同じく欠測のまま（git の呼び出しが 1〜2 回増える）。git の時間切れも、ほかの `git_bytes` と同じく黙って欠測にする（前は `_lost` で知らせていた）。
- 寄せた（タスク 19c87d）: 一時のファイルを経た書き出し `replace_text` を `coldread_log` から `coldread_lib` へ移し、一時のファイルの名前（前は呼ぶ側ごとに `<名前>.tmp`・`<名前>.<pid>`・`<名前>.<pid>.tmp`）を中で `<名前>.<pid>.<スレッド>.tmp` に決める（同じプロセスの中で並行に書くスレッドどうしでも、一時のファイルの名前がぶつからない）。Bash のコマンドが走る前に取った文書の控えの置き場を見て回る `coldread_doc_record._windows` は、落ちて残った `.tmp` を控えに数えない。じかに `open(..., "w")` で書いていたブランチの読みの覚え（`coldread_branchmarks._branch_cached`）と、Bash のコマンドが走る前に取った文書の控え（`coldread_doc_snap.docs_snapshot`）もこれで書く（前は読む口が書きかけの控えを読み、壊れた控えと見て捨てることがあった）。
- 寄せた（タスク 19c87d）: 読み手のアカウントの既定の設定のフォルダ（`coldread_reader.direct_accounts` の `~/.claude`）は、共有の `claude_auth.config_dir` で求める。
- 寄せた: CI で Claude Code を入れる手順（3 回まで入れ直す）は `test.yml` と `claude-latest.yml` に同じ 12 行が在ったので、`.github/actions/install-claude` にした（[tests/layout.md](../../tests/layout.md)）。
- 寄せなかった: `coldread_docs._read_all` と `coldread_branch._branch_read` の並べて読む形。どちらも `ThreadPoolExecutor` の数行で、片方は読み終えた物から読みかけに印を付け、片方は覚えた判定を使うので、共有の関数にすると引数で振る舞いを切り替えるだけになる。
- 寄せなかった: `dest-gate.py` の `GIT_VALUE_OPTS` と `coldread_doc_writes.GIT_VALUE_OPTS`（値を次の語に取る git の旗）。dest-gate は解析部を要るときだけ読み込む（毎回は読まない）ので、coldread の部品から import すると起動が重くなる。
- 寄せなかった（タスク 19c87d）: `coldread_reader.settings_redirected` の settings.json の読み。無いとき（読み替えていない＝False）と読めないとき（分からない＝None）で返す値を分けるので、両方を None にする `read_dict` では足りない。`direct_accounts` の TOML の読み（`_dispatch_config`）も、読む形が違う。
- 寄せなかった（タスク 19c87d）: 記録を `.1` に替える形は `coldread_lib.rotate` と `gate_shell.keep_traceback` に在るが、後者は coldread の部品を読めずに落ちたときも traceback を残すため、`vendor.claude_auth` のほかを読まない（ロックも取らない）。
- 寄せた（タスク d4dd9f）: フックの入力（標準入力の JSON）の読みと形の確かめは、入口ごとに `json.load(sys.stdin)` と `.get("session_id")` のような引きが散っていたので、`hook_input.read_hook_input` 1 つにした。読めないときの倒し方（記録だけして通す・止める・止めた記録を書いて止める）は、口ごとに違うので入口に残した。
- 寄せなかった（タスク 19c87d）: `coldread_postround.save_round` の書き出しは本文を持つので本人だけが読める権限で作り、`coldread_doc_base._keep_base` は先に書いた版を残すために在れば書かない（`open` の `x`）ので、`replace_text` にしない。
- 寄せなかった: 帳面（JSON の行）の読み書きは `coldread_doc_state._ledger`・`_note` と `coldread_log` に似た形が在るが、前者は古い行を時刻で捨て、後者は大きさで `.1` に替えるので、捨て方が違う。

## 型

`gates/hooks/` の Python は `gates/mypy.ini` の mypy（strict と `warn_unreachable`。回すのは軽い検査と CI の `scripts/typecheck.sh`）が見る。見ないのは `libs/` の写し `hooks/vendor/` だけ。

- 外から来た JSON・TOML・git と gh の出力は、読む入口で 1 度だけ dataclass か NamedTuple に直し（`HookInput.of`・`ReaderResult.of`・`Findings.of` など）、中では文字列の鍵で引かない。ファイルに残す JSON の形は `of`（読む）と `raw`（書く）の対だけが知る。
- フックは Python 3.9 でも走る。注釈は `from __future__ import annotations` で評価を遅らせるので新しい書き方でよいが、走るときに評価する型の別名は `typing.List`・`typing.Union` で書く。

## 長い関数の分け方

字を 1 字ずつ読む状態機械は、局所の変数を多くの段が読み書きするので、1 回の読みを class にして状態を `self` に移し、字の種類ごとの読みを `_on_*` のメソッドに分ける。どの段でどの字をどれで読むかは、if の並びでなく、段と字からメソッドを引く表（class の `_CODE` など。表で駆動する字句解析）に書く（`waitgate_hash._HashScan`・`coldread_shield._Shield`・`coldread_normalize._Normalize`・`searchgate_text._QuotedBodies`）。語を単位に読む `searchgate_layout._Layout` と `coldread_shell._Splitter` は、表を持たずに語の種類で分ける。字を読むメソッドは、どれも次に読む位置を返し、読み切れないと決めた所は `_Unreadable` を投げて、入口の関数が元の返り値に替える。段の並びの長い関数（`classify`・`analyze`・`dest_of`・`screen_for` など）は、段ごとの関数に分ける。50 行を少し超えた字の読みは、1 つの段（二重引用の段・組の閉じの位置・`{ }` のまとまりの広げ方など）を名前の付いた関数かメソッドに出す。同じ手が複数の部品に在れば下回りに 1 つだけ置く（`$(`・`${` の段を積む `coldread_lex.push_open`・閉じる字まで飛ぶ `gate_chars`）。標準の `shlex`・`tokenize` に替えないのは、どちらも字の位置と、展開の段・ヒアドキュメントの本文を返さないため（`shlex` は、前処理の済んだ字を語に割る `coldread_shell.tokenize` でだけ使う）。
シェルの字の読みは自前のままにし、既製の解析器は正しさを比べる相手にだけ使う（2026-12-28、タスク 5bf1cc）。この機械の会話の記録に残る Bash のコマンド 30 万本を、実行せずに解析だけして比べた。

- 正しさ: シェルの構文解析器 [mvdan/sh](https://github.com/mvdan/sh) 3.15.0 の答えを正解にすると、[tree-sitter-bash](https://github.com/tree-sitter/tree-sitter-bash) 0.25.1 は 2 万本のうち 131 本で、走るコマンドの名前を落とした（うち 114 本は誤りの印も出さない）。[bashlex](https://github.com/idank/bashlex) 0.18 は 5 本に 1 本を読めなかった。
- 時間と依存（混んだ機械で、Python の起動だけなら 14 ミリ秒のとき）: tree-sitter-bash は起動と 1 本の読みで 49 ミリ秒（自前の読みと同じ）で、OS ごとに組んだ部品 4 MB が要る。mvdan/sh は 3 ミリ秒だが、OS と CPU ごとの実行ファイル（3.6 MB）を配ることになる。gates は Python の標準ライブラリだけで動く形で配っているので、どちらも入れない。
- 自前の読みを直したら、`tests/py/test_shell_reading.py` の、コマンドの走る所と走らない所の表に、その形を足す。

振る舞いを変えずに移すには、1 本ずつ進めて main に入れ、CI の試験に掛ける。ローカルでは試験を回さず、元の if の分岐の中身と新しいメソッドの本体を AST で突き合わせて確かめる（`self.x` を `x` に、元の `continue` をメソッドの `return i`（`i` は次に読む位置）に、元の読めないときの `return` を `raise _Unreadable` に読み替えて比べる）。

gates の本体は、どのファイルも 500 行以下、どの関数も 50 行以下、どの関数も複雑さ（ruff の C901 が数える McCabe の複雑さ）をルートの `ruff.toml` の線以下に収めた（測り方は `bash scripts/code-dirt.sh`。軽い検査 `scripts/light-check.sh` の中でこの検査が回り、ファイルの行数・関数の複雑さ・関数の文の数〔ruff の PLR0915〕が線を超える直しを 1 件でも止める。関数の行数そのものは機械が見ないので、50 行以下はレビューで守る）。複雑さを下げるときも上と同じく、if の 1 つのブランチか 1 つの段を名前の付いた関数かメソッドに出し、外へ出せない局所の変数は引数で渡して返り値で受ける。分けると読みにくくなる関数が出ても、読みにくさは名前と引数で補い、線を外す例外にはしない。

例外は無い。前は重なり（jscpd が 50 トークン・5 行で見つける同じコード）の 1 組を例外にしていた: `gates/hooks/run-python.sh` と `works-dispatch/hooks/run-python.sh` の、使える Python を探して `exec` し、見つからないときに会話ごとに 1 回だけ知らせる所。2 本の違い（`--min` を省いたときの版・知らせの文と印のファイルの名前）を各プラグインの `run-python.sh` の頭の 1 行に寄せ、残りを同じ本文の写し `pick-python.sh`（正本は 2026-12-08 から `libs/pick-python/pick-python.sh`。前は works-dispatch の物）にして、重なりを無くした（タスク bf4423）。
