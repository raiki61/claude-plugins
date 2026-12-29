# works-dispatch の構成図と、新しいファイルを置く場所

works-dispatch の `dispatch/` の下の、どのファイルが何を持ち、何を読むか（import するか）を 1 か所にまとめた物。次にファイルを足す・直す人（文脈の無い部署の会話でもよい）が、迷わずに持ち主のファイルと置き場を見つけるために読む。
層ごとの細かい決まりは [internals.md](internals.md) の「形（ノードと外への口）」に、ファイルの分け方は同じファイルの「モジュールの分け方」に在る。ここは地図と置き場の決まりだけで、それらを写さない。
向きの正本は [tach.toml](../tach.toml)（各モジュールの段と `depends_on`）。パスは特に書かない限り `dispatch/` の下。

## 構成図

import の向きは上から下だけで、import の向きを検査するツール tach が見る（段 N のモジュールは、段 N より下のモジュールだけを import する。循環は禁止）。図の `orders.py(Stop)` の Stop は、起動する Claude Code のフックの名前（ターンの終わりのたびに走る）。

```
入口（フックとコマンド）  dispatch.py  *_hook.py  orders.py(Stop)  limits_entry.py  mcp_stdio.py
   │
   ▼
流れ（入口から分けた、コマンドごとの回）  landing  deliver 系  move  reorg ...      待ち受けの部品  wake_*
   │            │
   │            └──────────────▶ 共有の部品  windows  wiring  roster  placeattrs  health  mdview ...
   ▼                                  │
ノード  nodes/*（1 つの仕事を JSON の入出力で持つ。ノードどうし・流れは import しない）
   │                                  │
   ▼                                  ▼
外への口  ports（束ね役）  herdr（+ _call _argv）  claudex（+ _talk _proc _trust _price _hook _screen）  gitx（+ gitcore gitattrs gitland）  ghx  tierx  rentx  vscode
   │
   ▼
下回り  kit/（使い回せる部品。cmdrun  filex  outcome  procx  py311  timex）  jsonio  config  known_keys  installed

タスク管理の芯  taskcore/（芯の外を何も読まない。流れとノードが読む）
写し  vendor/（ほかの場所の正本の写し。claude_auth・multi_account_lib・login_shell のライブラリが tach の対象。写して配るツール whose-turn/ は外す）
流れの外のツール  limits（+ _probe _store _tabbar）  activity  terms ...（どの層にも入れない任意のツール）
```

守る向きは 3 つ。

- ノードは、ほかのノードも流れも import しない（チェック D3。既知の例外は `dispatch/tests/fences.py` の `D3_KNOWN` に載せ、増やさない）。
- 外への口は、`dispatch/` の中の下回りのほかは何も読まない（口どうしの例外は `ports.py` が束ねる側と、同じツールの口を分けた先を読む `herdr.py`・`claudex.py`・`gitx.py` だけ）。
- 芯は芯の外を何も読まない。

段の数字（tach.toml の並び）は直す度に変わるので、ここには書かない。調べるときは tach.toml を見る。

## ファイルの一覧（役目ごと）

どのモジュールも 1 回だけ載せる。

### 入口（フックとコマンド）

`hooks/hooks.json` が起動するファイルと、使う側が直に打つファイル。パスは替えず、中身は分けて持たせる（internals.md の「モジュールの分け方」）。

- `dispatch.py` — コマンドの入口。`main` と `--queue-run` の入口と、口ごとのモジュール（`*cmds.py`）を `--help` に並べる順（`OPTIONS`）と、段を回す順（`STAGES`）を持つ。引数の定義と、一緒に使えない引数を止める確かめと、入口への振り分けは、口ごとのモジュールが一緒に持つ（約束は `routing.py`）。
- `orders.py` — Stop フックの入口（`hooks.json` が `orders.py stop` で起動する）。判定の本体は `stops.py`。依頼（`--ask`）の流れは `askflow.py` に在る。
- `wake_hook.py` — 待ち受けのフックの入口。会話のターンの終わりに、タスクと知らせを届ける・会話を空にする・起動し直すを決める（段の中身は `wake_*` の部品に分けた）。待つ会話の決め方・人の文でターンが始まったときに、印（回答待ち・区切り・終わりの `--wait`・`--rest`・`--compact`・`--done`）を外すことを持つ。待つと決めた会話で待つ段は `wake_wait.py`。
- `role_hook.py` — SessionStart のフック。部署か本社の窓口の会話に、役の本文を指示として足す（足す文を組む処理とフックの入口を持つ。会社の形から役の値を読む部品は `roleshape.py`、会話の席の取り合いは `roleseat.py`、開いた持ち主の問いの文は `roleopen.py` に分けた）。
- `rolesize.py` — 会社の形（`.claude/company.toml`）から部署と窓口の会話に足す役の文の字数を、main ブランチへ入れる前に測る（`role_hook.compose` で組んだ文を数え、フックの上限から余裕を引いた線を超えたら赤）。このリポジトリの軽い検査 `scripts/light-check.sh` が回す。
- `limit_hook.py` — StopFailure のフック。部署（畳む部署はタスクを受けている間だけ。PR の部署はいつも）と窓口の会話が使用上限で止まったら、ほかのアカウントで起動し直す。
- `refresh_hook.py` — Stop のフック（裏で走る）。古い版のプラグインで動く会話の窓に `/reload-plugins` を打つ（中身は `nodes/refresh.py`）。
- `prcheck_hook.py` — Bash のツールを使う前のフック（`gh pr *`・`gh api *` のときだけ起動）。役の在る場所で、PR を人に渡す gh のコマンド（draft を外す・draft でない PR を出す・レビュアーを頼む）の前に、会社の形の `pr_check` を走らせ、通らなければ止める（走らせるのは `prcheck.py`）。
- `shellread.py` — ツールを使う前のフックが、打つコマンドの字を 1 つずつのコマンドの語の並びに分ける部品（`prcheck_hook.py` が読む）。
- `shape_hook.py` — Stop のフック（裏で走る）。会社の形が替わっていたら、その会社の部署の属性と herdr の表示を揃え直す。
- `limits_entry.py` — herdr のタブバーが呼ぶ、版に依らない入口。今入っている版の `limits.py` を起動する。表示（show）は、起動した物が落ちても代わりの字を出し、訳を控えに残す。
- `mcp_stdio.py` — MCP の stdio のサーバー（`dispatch.py --mcp`）。

### 流れ（入口から分けた、コマンドごとの回）

`dispatch.py` の流れを、変わる理由ごとに分けたファイル。どのノードをどの順に呼ぶかを持つ。ノードはこれらを import しない（チェック D3 の `UPWARD`）。

- `routing.py` — コマンドの口の約束（段が受け持たないときに返す `NEXT`・止める `refused`・段を順に回す `first_taken`）。引数を足すときは、下の `*cmds.py` のうちその口の 1 本だけを直す（引数の定義・組み合わせの確かめ・回す入口がそこに揃う）。新しい口を足すときは、`dispatch.py` の `OPTIONS` と `STAGES` にも並べる。
- `askcmds.py` — タスクのやりとりの口（`--ask`・`--take`・`--withdraw`・`--first`・`--nudge`・`--note`・`--say`）と、外の依頼元の印（`--via` など）の引数と段。
- `movecmds.py` — `--move` の口と、部署だけのモデルと effort（`--model`・`--effort`）の引数と段。
- `startcmds.py` — 時や合図で部署を動かす口（`--call`・`--after-task`・`--start`・`--due`・`--remind`・`--remind-done`）の引数と段。
- `viewcmds.py` — 記録を見る口（`--todo`・`--board`・`--rent-effect`）と、問いを閉じる `--settle` の引数と段。
- `goalcmds.py` — 目標と領域の口（`--goal`・`--area-add` など）の引数と段。
- `placecmds.py` — 打った会話の部署の場所に結び付く口（`--deliver`・`--wait`・`--rest`・`--compact`・`--done`・`--handover`）の引数と段。
- `companycmds.py` — 会社の形と部署の属性の口（`--tree`・`--sync`・`--init`・`--init-company`・`--reorg`・`--desk`・`--retire`）の引数と段。
- `apicmds.py` — タスクを外から操作する口（`--claim`・`--heartbeat`・`--release`・`--token`・`--mcp`）の引数と段と、値を返す入口（API・MCP）の部品（`dispatch.py` を別の処理として打つ入口 3 つ）。
- `repocmds.py` — 設定と会社を読んでから回す口（`--land-order`・`--land`・`--task`・`--clean`・`--check` と、PR と issue を開く回）の引数と段。
- `catchups.py` — PR と issue を開く回（`--pr`・`--issue` と、引数なしの一覧）の流れ（集める → 部署の物を外す → 開いている会話を見る → 割り振る → 開いて送る → 片付ける）。PR・issue ごとに PR の部署（組み込みの役「PR」の部署）を立てる（`prdept.py`）。決まりは持たず、下の `catchup_*.py` に 1 つずつ持たせる。
- `catchup_depts.py` — どの作業場と PR が部署の物かの見分け（部署の作業場を並べる・前に開いていたブランチを引く・自分の番の PR から作業の部署の物を外す）。
- `catchup_judge.py` — 開いている会話を見て、その PR を送り直す・そのまま残す・開き直さない・触らない、のどれにするかの決まり。
- `catchup_sent.py` — PR の部署に /catchup を送った控え（部署の属性の送った時刻・head・送った回）の形。
- `catchup_busy.py` — 部署の会話と窓に手を出さない訳（作業中・結果報告していないタスク・順番待ち・ローカルの作業・窓の打ちかけの字）。
- `catchup_stepback.py` — 自分の番でなくなった PR の部署の窓を閉じる時の決まりと、その手。
- `catchup_ask.py` — 返していない人のスレッドが残る PR を、いつ部署に頼み、いつ頼み直さないかの決まりと、頼んだ控え。
- `catchup_fold.py` — 終わった部署（main に入ったのに終わりの印の無い作業の部署・PR の閉じた PR の部署）を、人に聞かずに畳んでよい時の決まりと、その手。`--due` の回も使う。
- `catchup_tidy.py` — 一覧の回の片付けの振り分け（PR の部署は `catchup_stepback.py` と `catchup_fold.py` へ）と、部署でない閉じた PR の場所の片付け。
- `catchup_open.py` — PR と issue を開いて送る段の部品（issue の 1 件を PR の形にする・前の会話の報告を残す・`--then` のコマンドを打つ・作業場に書く gh のアカウント）。
- `prdept.py` — dispatch が開く PR・issue の部署を立てる口（`deptstart.py` の段を使う。`deptstart.py` から分けた）。
- `rounds.py` — 入口の 1 回の値 `Round`（打った引数・設定・会社・外への口の 4 つ）。会社を 1 つ決めてから回す入口（`--task` と、PR と issue を開く回）の段が、4 つを別々の引数で引き回さずにこれを受ける。
- `deptstart.py` — 部署を 1 つ立てる回（`--task`）。部品は `deptfind.py`・`deptbrief.py`・`deptorder.py`。
- `deptbrief.py` — 立てた部署に最初に送る文と、連絡の道の決め方（`deptstart.py` から分けた）。
- `deptfind.py` — 起動した裏の会話が会話の一覧に出るのを見て探す段（`deptstart.py` から分けた）。
- `deptorder.py` — 部署を立てた後に、その部署と同じ会社の部署の作業場（端末の一覧に部署ごとに並ぶ herdr の workspace）を全部、仕事の流れの順へ並べ直す段。ほかの会社の作業場は動かさない（`deptstart.py` から分けた）。
- `shapes.py` — 会社を決めて読み、herdr の表示をそろえる回（`--tree`・`--sync`・`--check`）。
- `inits.py` — 初めの設定（`--init`・`--init-company`）。
- `cleans.py` — 片付け（`--clean`）。
- `compacts.py` — compact の区切りの印（`--compact`）。
- `landing.py` — `--land` の流れ（部署の成果を main に入れる）。段を並べる順と、空打ち（`--dry-run`）の見立て。
- `landoffer.py` — `--land` の、PR で渡す道（取り込み方 pr）: 人に渡す前の確かめを走らせ、PR を出す。`--dry-run` を付けたとき、PR を出さずに、何をするかだけを画面に出す段（`foresee`）も持つ。
- `landgate.py` — `--land` のゲートの段（ローカルの検証か CI のブランチで回す）と、ローカルの検証に渡す環境変数。
- `landplace.py` — `--land` が部署の場所にする操作（部署を探す・知らせで直しを頼む・リベース・書き換えの取り合いのゲート）。
- `landbatch.py` — `--land` の束の道（後ろに待つ部署を束ねて 1 回のゲートで入れる）と、前の束で入った部署の受け取り。
- `landafter.py` — `--land` が push し終えた後の始末と、代表の clone の main を origin にそろえる処理（`--deliver` の後も使う）。
- `landtidy.py` — 入れた部署の片付けと、どの worktree も開いていない、メインブランチに入ったローカルのブランチの掃除（`--clean` も使う）。
- `landorder.py` — `--land-order`（main へ入れる列の順を判断役が決める）。
- `queuerun.py` — `--queue-run`（main へ入れる列に並んで外のツールのコマンドを 1 つ走らせる）。
- `askflow.py` — 依頼（`--ask`）の流れ（宛先と役を決め、検査を通し、順番待ちに積むか新しく部署を立てるかへ回す段の並び）。`--take`・`--withdraw`・`--first` は `queuecmds.py`、依頼元の決め方は `askboss.py`、積む段は `askqueue.py`、新しく立てる段は `asknew.py` に分けた。
- `queuecmds.py` — 順番待ちのタスクを扱うコマンド（`--take`・`--withdraw`・`--first`）。`--take --ask` は `askflow.ask` を呼ぶ。`askflow.py` から分けた。
- `askqueue.py` — `--ask` の宛先の部署が立っているときに、タスクを順番待ちに積む段（同じ中身の確かめ・積み・部署を動かす）。`askflow.py` から分けた。
- `asknew.py` — `--ask` の宛先の部署が無いときに、新しい部署を立てて最初の文でタスクを渡す段（部署の名前とブランチを決める・作業場を用意して会話を起動する `deptstart.py` の `--task` の処理に渡す・届いたかをログに書く）。`askflow.py` の `_Asking` が継ぐ。`askflow.py` から分けた。
- `shaperole.py` — 会社の形から、部署の役の項目を引く（`shape_role`）。ほかに、宛先に役の前の名前（`former_names`）が書かれていれば今の名前に読み替える口（`current_role`）と、役の項目にこの版の読まない鍵が在れば `--ask`・`--deliver` を止める訳（`gate_keys`。検査を決める鍵の書き間違いを、検査なしで通さないため）を持つ。`askflow.py` から分けた。
- `askboss.py` — `--ask` の依頼元（boss）と親のタスク（cause）を決める部品（依頼元の鍵・渡された依頼元を借りる・窓口を依頼元にする・打った場所が受けているタスク）。`askflow.py` から分けた。
- `calls.py` — 機械窓口の流れ（`--call`）。会社の形に書いたツールを 1 本走らせ（`invoke`）、片づかなければ AI へのタスクにして回す。
- `aftercalls.py` — 出来事の後に、会社の形に書いたツールを順に呼ぶ合図（メインブランチに入れた後の `[[land.after]]` と、部署を立てた後の `[[task.after]]`）。どの出来事に・どの並びを・どの依頼元で呼ぶかを持ち、走らせ方は `calls.invoke`。`calls.py` から分けた。
- `treeasks.py` — `--tree` の会社と部署の行に、ツール・順番待ち・部署の今の形・開いているタスク・会社の形に書いた会話の名前のうち引けない物を足す（`annotate`）。読むだけ。`calls.py` から分けた。
- `toolplace.py` — 機械窓口のツールを走らせる一時の worktree を、呼び出しのたびに作る。作る前に、同時に走る本数の上限とディスクの空きを確かめ、足りなければ申し出た順に待たせる。会社の形（`.claude/company.toml`）のツールの項目に `paths`（要るフォルダの並び）が在れば、worktree にはそのフォルダだけを出し、本数の上限は掛けない。worktree の作り方と消し方は `nodes/tools.py`、順番待ちの列の実装は `nodes/landqueue.py` が持つ。`calls.py` が使う。
- `startrows.py` — 部署を新しく立ててタスクを渡すときの、ログの 2 行（立てる前の `starting` と、立てた後の `ask`）と、間で処理が落ちた物に結末を書く段（`--due` が呼ぶ）。
- `delivers.py` — 結果報告の流れ（`--deliver`）。段の並びと、要約を確かめて受信箱に置く段を持つ。返すタスクの引き当ては `deliver_find.py`、依頼元への届け方は `deliver_reach.py`、送った後の閉じ方は `deliver_close.py` に分けた。
- `deliver_reach.py` — 結果報告が依頼元にどう届くか（待ち受け・会話の終わった依頼元・外の依頼元などの届け方の種類と選ぶ順）と、その届け方での知らせ方。`delivers.py` は届け方を選り分けずに使う。
- `deliver_find.py` — `--deliver` が返すタスクを引き当てる部品（`--for` の引き当て・結果報告済みの止め・担当者に書けるタスク番号・持ち主の問いの写しの検査）。`delivers.py` から分けた。
- `relays.py` — `--forward` で回したタスクの結果を依頼元へ返す務めの部品（回した先の結果報告が届いてから `--deliver --for` で返すまでの務めを数える・差し戻しの返し方の行・回した先の結果報告の 1 行に添える返し方）。Stop フック（`stops.py`）・`--done`（`endings.py`）・`--deliver`（`delivers.py`）が読む。
- `deliver_close.py` — `--deliver` を送った後の閉じ方（結果報告済みの印・依頼元が自分自身のときの閉じ方・代表の clone の main をそろえる処理）と、ログの status の値。`delivers.py` から分けた。
- `prcheck.py` — PR を人に渡す前の確かめ（会社の形の `[land]` の `pr_check` のコマンド）を走らせ、部署に見せる文を作る（1 行目に通ったか・通らなかったか、続けてコマンドの出力の終わりの 20 行）。コマンドの中身は知らない。`--land`（取り込み方 pr）・`--deliver`・`prcheck_hook.py` が呼ぶ。
- `posts.py` — 受信箱のログに書いた知らせを、宛先の会話へ渡す部品。渡すのは待ち受け（フックが会話ごとに裏で起動し、ログの知らせを読んでその会話に渡すプロセス）で、端末の画面に文字を打ち込んで渡すことはしない。`handoff` は渡り方を決める（待ち受けが居なければ、部署の会話を attach で開き直すか裏で起動し直し、会話の始まりに起動する待ち受けに渡させる。ターンの途中の会話と窓口は起動し直さず、ターンの終わりに起動する待ち受けに任せる）。ほかに、依頼元の会話を引いて知らせる `asker_route`・`post_to_asker` と、宛先の名前だけから知らせる `tell` を持つ。`says.py`・`deliver_reach.py`・`nudges.py`・`boardsettle.py` が呼ぶ。
- `says.py` — 返事の要らない知らせ（`--say`）と、頼んだ後の足し・変更（`--note`）と、`--deliver` が送る前に、まだ会話に渡っていない足しを渡して止める確かめ（`hand_untold`）。
- `nudges.py` — 止まって見える部署への催促（`--nudge`）。
- `endings.py` — 部署の会話が自分で打つ、止まり方と終わり方（`--wait`・`--rest`・`--done`）。印（部署の属性に書く。`--wait` は人の回答待ち、`--rest` は会話を空にしてよい区切り、`--done` は部署を片付けてよい終わり）を書く条件と、断る訳を持つ。
- `askedwork.py` — 部署がほかへ頼んだタスクのうち、答えの出ていない物を受信箱のログから引く（どのログを読み、どの行をこの部署が頼んだと見るか）。`--done` を断るかと、結果報告した部署のターンの終わりを Stop フックが差し戻す（終わらせずに続けさせる）かを決めるのに使う。`endings.py` から分けた。
- `leftovers.py` — 結果報告した部署が畳まれずに残る訳（`leftover`）と、ブランチがメインブランチに入ったか（`landed`・`merged_into`）、結果報告の後に人が話しかけたか（`talked_since`）。`--clean`・一覧を開く回・Stop フックが使う。`endings.py` から分けた。
- `autoask.py` — 人の代わりに台本が `--ask` を打つ口（`AutoAsk`）。片づかなかったツールの仕事（`calls.py`）・受け持ちの起動（`starts.py`）・担当者の部署が立っていないリマインダー（`reminds.py`）が、どれもこの `AutoAsk` を通して `askflow.ask` にタスクを渡す。
- `starts.py` — 受け持ちを起動する流れ。
- `move.py` — `--move` と `--move --from <アカウント>`。立っている部署か窓口の会話を、ほかのアカウントで起動し直す入口と、1 回分の流れ（設定を読み、移る先を選び、起動し直すか待つかを決める）。
- `movestop.py` — 立っている部署か窓口の会話を、入れ替えるために終える所と、終えた会話へ戻る手（窓の前に居る物の見分け・`/exit` か `claude stop` か・ターンの途中なら止めない守り・残った裏の Bash）。`--move` と、PR の部署の送り直し（`catchups.py`）が使う。会話の終え方を替えるときに直すのはここ。
- `movelaunch.py` — `--move` の、移る先で新しい会話を起動する所（部署は `--task` と同じ道、窓口は同じペイン）と、結果の残し方（ログ・予約・知らせ）。打たれた `--move` 1 回の値（`Command`）と、決めた移しの値（`Order`）を持つ。
- `movetext.py` — `--move` が起動し直した会話へ渡す最初の文（続きへ戻る手がかり・前の会話の引継ぎ・止めた裏の処理）と、受信箱のログの `moved` の行の `why`（起動し直した訳）に書く文。
- `movehold.py` — `--move --if-limited` が使用上限で移さずに待つ所（待ちの印・見直す時刻・続きの知らせ）。
- `moverestart.py` — `--move --if-changed` の判断（会社の形の起動の設定が替わったか、ほかのアカウントへ移す訳が在るか）。
- `retire.py` — `--retire`。畳む部署の会話を止め、作業場とローカルのブランチを片付ける。
- `retirelost.py` — 作業場が先に消えた部署（gh pr merge --delete-branch が worktree を消した形など）の残り（会話・端末の作業場・ペイン）を、消えた場所を鍵に集める。`retire.py` が名前で部署を引けなかったときに畳み、`cleans.py` が `--clean` の一覧に出す。消す手は `nodes/clean.py` の `retire_lost`。
- `retiresafe.py` — 畳む部署の成果が、部署を消しても残るか（部署の先頭を、ローカルのほかのブランチか origin のブランチが持つか）の見分け。`retire.py` と `cleans.py` が使う。
- `reorg.py` — 組み直しの流れ（`--reorg`）と、属性を書いて表示を付け直し、報告する所（`--desk` と `--handover` も使う）。
- `desks.py` — 本社の窓口の席（`--desk`）。窓口に付ける役と名前・本社に書く属性・席に付いてよい会話の決まり。`autodesk.py` も使う。
- `autodesk.py` — `--ask` の依頼元の名付け。本社のまだ窓口でない会話を、`--desk` と同じ属性で窓口に名付ける。
- `handover.py` — 引き継ぎの流れ（`--handover`）。後継と前の部署を決め、移せない訳と移す物の一覧を出し、錠を取って手順を回す。
- `handoversteps.py` — 引き継ぎの、書く手順（後継の属性・未読の知らせの写し直し・前の場所の属性・順番待ち）。順と、途中で落ちた後に続けられるための決まりを持つ。
- `reminds.py` — リマインダーの流れ。
- `goals.py` — 目標（`--goal`・`--goal-set`・`--goal-update`・`--goal-link`・`--goals`）の流れと、`--ask` の結び忘れの規則。
- `areas.py` — 領域（`--area-add` など）の流れ。
- `taskclaim.py` — 部署がタスクを取る（claim）所。
- `todo.py` — `--todo` の流れ。
- `board.py` — 持ち主の TODO のダッシュボード（`--board`）の起動と止める手順（もう動いているかの確かめ・`--detach`・`--restart`・前景の HTTP の組み立て）。ページは雛形 `templates/board.html` に JavaScript の部品 `templates/board/*.js` を差し込んで 1 枚にする（`page_template`）。Python の側で分けたモジュールは `boardview.py`・`boardsnap.py`・`boardhttp.py`。問いを閉じる印（`--settle`）は `boardsettle.py`。
- `boardview.py` — `--board`・`--settle`・MCP の stdio が共に使う、ログと結果報告のファイルを読む手と射影（`model`・`questions`・`read_view`・担当者の札の `holder_at`・タスク番号から受信箱を引く `inbox_for`）。`board.py` から分けた。
- `boardsnap.py` — `--board` の見張りが持つ、作った中身と版の数（`Snapshot`）。ログの更新を見て射影を作り直し、通知へ出来事を渡す。`board.py` から分けた。
- `boardhttp.py` — `--board` の HTTP の受け手（ページ・`/data`・`/text`・`/events`・`/health`）と `/api/v1/` の道、認証の外れを遅らせる `Fails`。`board.py` から分けた。
- `boardsettle.py` — `--settle`（持ち主が担当者の未解決の質問を閉じる印を書く）。`board.py` から分けた。
- `rentfx.py` — `--rent-effect`（借りるか買うかの部品が効いたかの集計）。期間の会話をまとめ、部品の判断の記録に結果を足し、画面に出す。
- `renttalk.py` — 会話 1 つの記録の上で、部品が足した・変えた物と、部品の無かった世界の差を測る部品（ターンの種類の見分け `turns`・待ちと compact の得失 `Session`・モデルの単価 `Prices`）。`rentfx.py` から分けた。
- `api_core.py` — 受け口の層。`--board` の API と MCP の stdio が共に使う。読むのは書式・受信箱と台帳の読み書き・芯だけで、部署の属性のモジュール（`nodes/deliver.py`）を読まない。
- `api_tokens.py` — API のトークンの置き場と形（ハッシュだけを置く設定ファイル）。値から名前と範囲を引く。`api_core.py` から分けた。
- `api_reserve.py` — 同じ番号の 2 度目の POST を 1 つにする予約のファイル。`api_core.py` から分けた。
- `notify.py` — 電話への通知（ntfy）。`--board` の見張りが出来事を渡す。

### 待ち受けの部品（`wake_*`）

`wake_hook.py` から役目ごとに分けたモジュール（詳しくは internals.md の「待ち受けのモジュール」）。

- `wake_wait.py` — 待つと決めた会話で知らせを待つ段（`wait`）。プラグインの別の版が入っていれば、起動の直後かタスクを渡す前に、同じ処理のまま（exec）その版の `wake_hook.py` に入れ替わって待ち続ける（`hop`。Windows では入れ替わらない）。会話を再開させる文の頭に、会社の形の今の役の文を足す処理（`WithRole`）も持つ。
- `wake_window.py` — 止まった会話の窓に `/clear` と `/compact` を打つ。
- `wake_compact.py` — compact と keepalive の判断と、compact の区切りのターンの終わりに打つ回。
- `wake_knot.py` — 子のタスクの返事待ちと、返事待ちが部署どうしで輪になったか（回答待ちの輪）を読む。読むだけで書かない。
- `wake_spawn.py` — `--retire`・`--take`・`--move` を会話から切り離して走らせる回。ここの `--take` は、部署どうしの回答待ちの輪をほどくために輪のタスクを既定の役の部署へ回すコマンドで、`wake_handoff.py` の「タスクを取る」とは別の操作。
- `wake_vacant.py` — 席の空いた本社の、席に付いていない会話の待ち受け。窓口宛ての物が届いたら、席に付く手を知らせる。本社は代表の clone、窓口はそこで持ち主と話し部署に仕事を配る会話、席はその会話の枠で、席に付く手は `dispatch.py --desk` を打つこと。
- `wake_move.py` — ターンの終わりにほかのアカウントへ移すかの判断と、移す費用の安い時の見分け。
- `wake_handoff.py` — 次のタスクを渡す前の確かめと準備（空にするか・起動し直すか・ターンの終わりに移すか・作業場を進める・保留にする・タスクを取る）。
- `wake_check.py` — ターンの終わりの確かめ（`checker`）。compact・保留・移す・畳む・空にする・起動し直す・取る・渡すの段を順に回す。
- `wake_warm.py` — keepalive の時計（`Warm`）と、遅れた差し戻し（`Late`）。keepalive は、プロンプトキャッシュが切れる前に短い一言を送ってキャッシュを保つ物。
- `wake_room.py` — 会話の一時の置き場が大きくなりすぎたら、その会話に知らせる口（`Room`）。測り方と文は `tmproom.py`。

### 共有の部品

流れとノードの両方が使う、役目の小さな部品。

- `windows.py` — 会話の窓（その会話を映すペイン）の決め方。
- `wiring.py` — 口の束（`Ports`）の組み立て（composition root）。どの口にどのアダプタを差すかを決める 1 か所。始める前の確かめ（`Ports.preflight`）も持つ。herdr の設定を読む注記は `termsettings.py` に分けた。
- `termsettings.py` — herdr の設定とアカウントの settings.json を読み、使えない版のこのプラグインを指す所・作業場の行の `$kind` の抜け・herdr の設定が指すのに無いタブバーの起動用ファイル・herdr のタブバーに貼った使用率の行と dispatch の設定のアカウントとのずれ（dispatch の設定のアカウントの行がタブバーに無い・タブバーの行の `timeout_seconds` が今の版の雛形より短いか書かれていない）を注記にする（`plugin_notes`・`tab_bar_notes`・`setting_notes`・`spaces_show_kind`）。`--check` と `--tree` が出す。口の束の組み立てと始める前の確かめは持たない。`wiring.py` から分けた。
- `roster.py` — herdr に開いている会社と部署を読み、頼んだ場所の名前を引く。部署の会話の id を決める唯一の決まり（`talk_id`。属性 → 打った会話 → 属性の短い id → 会話の一覧の部署の場所の順に、渡された材料だけを見る）も持ち、`endings.py`（`--done`）・`retire.py`・`convos.py`（`revive`）が読む。
- `convos.py` — 部署の会話と待ち受けの様子を見て、止まった会話を起動し直す。
- `deptattrs.py` — 1 つの場所（worktree）の部署の属性を持つ型 `Attrs`。git の設定から読んだ {名前: 値} の dict を、読む入口（`wiring.Ports.attrs` と `placeattrs.read`）がここで直し、中のコードはフィールドで読む（名前を打ち間違えると、「無い」と読まれずに例外になる）。属性を足すときは、ここにフィールドを足す。重ねた物は `over`、git に書く形は `raw`。書く側（`provision.mark`）には、書く属性だけの dict を渡す。タスク 2a3479 で dict の読みから替えた。
- `placeattrs.py` — フックが打たれた場所の部署の属性を読む既定の口（`placeattrs.read`）。単独の入口のフック（`wake_hook.py`・`limit_hook.py`・`refresh_hook.py`）と `stops.py` が、属性を読む関数の既定の引数に渡す。ターンの途中と終わりのフックが働いてよいかの決まり（`placeattrs.own_talk`。フックの `session_id` が `company.session` と同じか、`company.session` が未記入なら真。[internals.md](internals.md) の決まり A）も持つ。
- `stops.py` — Stop フックの判定（部署の会話が結果報告せずにターンを終えるのを差し戻す文と数え方。`stop_hook`・`stop_reason`）。入口は `orders.py stop` のまま。待ち受け（`wake_warm.py`）も同じ `stop_reason` を呼ぶ。
- `treelines.py` — `--tree` の人の読む形（会社・受ける仕事・窓口・部署の行）と、窓に会話が居ない部署の添え字（`away_note`）。部署の止まりと添え字は、`unstick.dept_state` が決めた部署の形を字にするだけ。組み立ては `nodes/tree.py`。`shapes.py` と `unstick.py` が呼ぶ。
- `unstick.py` — 部署の今の形を 1 つに決め（`dept_state`。`--tree` と `--nudge` が共に見る）、順番待ちが渡らずに止まった部署の訳を読み、窓に字を打たずに動かす（`convos.py` の上。`askqueue.py`・`posts.py`・`treeasks.py`・`catchup_depts.py`・`nudges.py`・`movehold.py` が呼ぶ）。
- `taskmarks.py` — 受けているタスクの属性と順番待ちの件を、ログの写しとして書く所。出来事の行をログに書いてから、属性をログから作り直す（ledger.md の「正本を先に書き、写しは作り直す」）。
- `queues.py` — 受信箱のログを書き、順番待ちのタスクを探す。
- `deliver_target.py` — 宛先（「会社/役」か部署の名前か会社の名前）と依頼元の窓を決める（`find_target`・`boss_session`・`boss_window`）。会社の形に書いた会話の名前（`report_to`・`by`・`desk`）を今の会話に当てるのもここ（`find_standing`）。`nodes/deliver.py` から分けた。
- `deliver_front.py` — タスクと結果報告の書式の部品。頭書き（本文の頭の TOML）の読みと形の検査、タスクと要約の書き方の文、未解決の質問を字にすること、見出しで分ける要約の本文の読み（`parse`）と項目の検査（`check`）。`nodes/deliver.py` から分けた。
- `inboxio.py` — 受信箱と台帳の読み書きの部品（タスク番号 `new_id`・本文の指紋 `digest`・本文を置く `put`・台帳に 1 行足す `log`・台帳を読む `records`・待ち受けの動きの行を読む `watch_records`）と、外の依頼元の名前の決まり（`outside_name`・`is_outside`。設計 [specs/2026-12-16-outside-requester-design.md](specs/2026-12-16-outside-requester-design.md)）。部署の属性・herdr・Claude Code の会話を知らない。`nodes/deliver.py` から分けた。
- `deliver_legacy.py` — 頭書きの無い古いタスクと結果報告を読む部品（題の拾い方と、古い要約の担当者）。`nodes/deliver.py` から分けた。
- `roleload.py` — 会社の形のファイルを読んで、役の項目・gh のアカウント・頭の項目の表にする（`roleload.load`）。形の違う役は注記に書いて外す。`nodes/role.py` から分けた。
- `rolelaunch.py` — 部署と窓口を起動する設定を組み立てる（旗の model・effort・account、起動したときの字 `launch_key`、`--settings` の中身、keepalive と自動の compact の線、設定のファイルの書き込み、フォルダの信頼の印の写し）。`nodes/role.py` から分けた。ノードの `nodes/tree.py` が読むので、ノードに置かず共有の部品にした。
- `roleshape.py` — 会社の形と部署の属性から、その場所の役の値を読む（役の名前の書き直し `rename_role`・起動の値 `launch_key`・keepalive の設定・プロンプトキャッシュの寿命と自動の compact の線）。役の本文フックと待ち受けの部品が読む。`role_hook.py` から分けた。
- `roleseat.py` — 会話の始まりの、部署の会話の席の取り合い。席は部署（窓口なら窓口）の会話の枠で、作業場の属性 `company.session` が部署の会話として指す会話が席を持つ。取り合いは、どの会話がその席を持つかを決めること。持つ物は 4 つ。(1) やり直し（/clear・compact・resume）で変わった会話の id と、属性の会話が止まった後に新しく起動した会話（startup）の id を、属性へ書き直してよいかの決まり（`renews`。`wake_hook.py` も使う）と、その書き直し（`seat_marks`。startup の会話は手で起動した会話として書く `hand_seat`。`--reorg --seat` も使う）。(2) 起動がフォルダの信頼などの確認の画面で止まり、人が答えた後に始まった会話が席を取る処理。(3) 同じ作業場の 2 本目の会話（人が見る画面でなく裏で動く会話）を止める処理。(4) 役の本文を会話へ足してよいかの判定。(1) のやり直しと (4) は、属性の会話（`company.session` の会話）が、いま始まった会話と別の処理でまだ動いているか（`elsewhere`。見方は [internals.md](internals.md) の決まり B）を見る。(1) の startup は、属性の会話がもう動いていないと会話の一覧で分かったか（`vacated`）を見る。動いていれば、始まった会話は部署の会話が Bash から起動した入れ子の会話や人が開いたほかの会話なので、席（属性の id の書き直し）も役の本文も渡さない。(2) と (3) は `source` が startup の裏の会話だけが対象で、属性の会話が動いているかを `elsewhere` でなく自分の見方（`claude agents --json` の会話の一覧に属性の会話の id が在るか）で見る。pid の比べは、/clear・compact・resume と入れ子の `claude -p` を見分けるための物なので、(1) と (4) にだけ要る。役の本文を組む処理とほかのフックの処理は `role_hook.py` に残り、このファイルはそこから分けた。
- `roleopen.py` — 部署が結果報告に書いた、持ち主への質問のうち、まだ答えの記録が無い物を並べ、持ち主が会話で答えたら `--settle` で閉じるよう部署の会話に伝える文を作る（`owner_open`）。`role_hook.py` から分けた。
- `tmproom.py` — 会話の一時の置き場（`$CLAUDE_JOB_DIR/tmp`）の大きさを測り、本人に知らせる大きさの線と知らせる文を持つ。リポジトリの古い版（commit）を丸ごと取り出さずに `git show` などで読む手の案内の文（`READ_OLD`）も持ち、知らせる文と、部署の会話の始まりの案内の両方に入る。何も消さない。`wake_room.py`・`wake_compact.py`・`role_hook.py`・`wiring.py` が読む。
- `cleankeep.py` — 部署を消す前に残す、会話の一時の置き場の写しと、写しの片付け（古い物と上限を超えた分を消す）。どの場所を消してよいかの選び方と、場所を消す手は持たない。`nodes/clean.py` が読み、`cleans.py`・`health.py`・`treeasks.py`・`role_hook.py`・`wiring.py` も読む。`nodes/clean.py` から分けた。
- `wakenames.py` — 待ち受けと順番待ちが使う名前: 受信箱の置き場と場所の鍵（`key`）、部署と窓口の属性（`REST`・`COMPACT`・`FINISHED`・`MOVE_TO` など）の名前、宛先の作り方（`address`・`addresses`）、機械が打った字の控えの値（`typed_mark`）と、入力フィールドに残った字が機械の物かの見分け（`own_typed`）。ファイルは読み書きしない。
- `wakestate.py` — 待ち受けが受信箱の `wake/` の下に置く控えのファイルの読み書きと、`--tree` が出す止まった部署の見立て（`long_wait`・`finish_stuck`）。控えは次の 5 種類。（1）keepalive（裏の処理を待つ間に会話を保つために送る 1 ターン）を送った本数と費用。（2）keepalive の時刻に会話へ compact を勧めたかの判断。（3）裏の処理（バックグラウンドのコマンドやサブエージェント）を残したまま終えたターンの中身。（4）受信箱のログ（log.jsonl）をどのバイトまで読んだかと、読めない行を知らせた所。（5）窓口の席〔本社で持ち主と話す会話の枠〕が空いている間に、席に付いていない会話に張る待ち受けの状態。
- `wakemark.py` — 待ち受けの印（`claim`・`release`・`read_mark`）と、生きた会話の印を探す口（`listening`・`alive`・`watching`）、タスクの錠（`ask_lock`）。
- `wakequeue.py` — 部署ごとの順番待ちを受信箱の `queue/` に積む・並べる・探す・書き換える・渡す間だけ手元（`held/`）に取る・消す・移す（`enqueue`・`queued`・`find`・`edit`・`hold`・`pull`・`move`）。錠は 2 種類在る。`changing` は、受信箱ごとに 1 つの錠。1 件を書き換える間だけ掛ける。`in_hand` は、タスクごとの錠。件を部署に渡すとき、`hold` が掛ける。掛けるのは件を順番待ちから取り出す直前で、外すのは、部署が件を受けたか、件を元の順番待ちに戻した後。
- `health.py` — 受信箱のまわりの、壊れても知らせが来ない所を見て、`--tree` と `--todo` の注記にする。
- `mdview.py` — `--board` の本文のパネルに出す HTML を作る（頭書きを畳む・見出しでセクションに分ける・担当者つきの項目を札にする）。
- `mdblocks.py` — Markdown の行の並びをブロック（見出し・箇条・表・囲みなど）に分けて HTML にする（`mdview.py` から分けた）。
- `mdinline.py` — 行の中の Markdown（コード・リンク・太字など）を HTML にする。字のエスケープと、リンクにしてよい行き先の決まりもここ（`mdview.py` から分けた）。

### ノード（`nodes/`）

1 つの仕事と入出力の JSON（`schemas/`）を持つ。ほかのノードも流れも import しない（D3）。

- `nodes/prs.py` — 自分の番の PR を集め、番号で名指した PR の自分の役割を読む。
- `nodes/sessions.py` — 開いている会話を、Claude Code 自身から集める。
- `nodes/fresh.py` — 会話の開いている PR を送り直すかを決める。
- `nodes/accounts.py` — 使用率の控えと動いている会話の数から、選べるアカウントとその順を決める。
- `nodes/assign.py` — PR ごとに結末を 1 つ決める。
- `nodes/cost.py` — 1 件の PR を開くと使用率がどれだけ増えるかを測って覚える。
- `nodes/provision.py` — ブランチごとの作業場（git worktree と herdr の作業場）を作る・使い直す。
- `nodes/launch.py` — 作業場のペインで、アカウントの Claude Code を裏の会話として起動し、窓につなぐ。
- `nodes/turn.py` — 会話にターンを送る。
- `nodes/report.py` — 報告の行を作る。
- `nodes/role.py` — 役の名前と受け持ちの引き方・部署の席の見え方・部署の会話に足す文（読む所は `roleload.py`、起動の設定を組み立てる所は `rolelaunch.py`）。役のフィールドの一覧もここ。
- `nodes/start.py` — 受け持ちの起動方法 `[skills.start]` の中身。
- `nodes/tools.py` — 機械窓口のツールの中身。
- `nodes/tree.py` — 会社ごとに、会社の情報と部署の様子を組み立てる（人の読む形にするのは `treelines.py`）。
- `nodes/sync.py` — 部署の git の属性から、herdr の表示を組み立て直す。
- `nodes/refresh.py` — 古い版のプラグインで動く会話を、手が空いた時に新しい版へ替える。
- `nodes/deliver.py` — 依頼と結果報告の中身のうち部署に結んだ物（部署の属性の保留・結果報告の控え・結果報告の検査・会話に渡す 1 行・Stop フックの判定）。宛先と依頼元の窓の決め方は `deliver_target.py`、書式（頭書き・書き方の文・要約の項目）は `deliver_front.py`、受信箱と台帳の読み書きは `inboxio.py`、頭書きの無い古い物の読みは `deliver_legacy.py`（分けた名前は呼ぶ側のため読み直して出す）。
- `nodes/keys.py` — 窓の会話に `/clear`・`/compact`・`/exit` を打ち、効いたのを見届ける。残った字への Enter と Ctrl+U もここ（待ち受けの `wake_window.py` と `movestop.py` が呼ぶ）。部署と窓口の会話の窓にコマンドを打つ所は、どれも `type_command`（打った字を控えてから打つ）を通す。`/reload-plugins` も同じで、`refresh_hook.py` が `type_command` を包んだ関数を作り、引数でノード `nodes/refresh.py` に渡す（ノードはほかのノードの `nodes/keys.py` を import できないので、打つ関数を呼ぶ側から受け取る）。
- `nodes/wake.py` — 知らせの待ち受けの本体（`watch`）と、知らせの 1 行（`notice`・`mine`）、順番待ちが止まったかの見立て（`stalled`・`wait_blocks`・`held`）。印・控え・順番待ちのファイルは `wakemark.py`・`wakestate.py`・`wakequeue.py`。
- `nodes/handover.py` — 部署か窓口の受け持ちを、後継へ移す。
- `nodes/clean.py` — 消してよい PR の場所と部署を選び、消す（消す前に残す写しは `cleankeep.py`、サブエージェントの作業場は `nodes/agentplaces.py` に分けた）。
- `nodes/agentplaces.py` — サブエージェントの作業場（Claude Code が isolation: worktree で切る worktree）のうち、消してよい物を選び、消す。
- `nodes/land.py` — 部署の成果を main に入れる決まり（[land] の読み・ゲートのブランチ・CI の待ち・PR・fast-forward）。リベースは `nodes/landrebase.py`、点検の文は `nodes/landcheck.py`。
- `nodes/landrebase.py` — 部署のブランチを main の上へリベースする git の手（ぶつかりの機械での解決と、束〔`--land` が後ろに待つ部署のブランチをまとめて 1 回のゲートで入れる組。`landbatch.py`〕のための 2 つの手: 部署の commit を一時の場所で前の部署の上へ写して重ねる段と、束で入った後に部署の場所を写しへそろえる受け取り）と、リベースを頼む文。
- `nodes/landcheck.py` — `--land` が部署に返す点検の文（ゲートが赤のときの失敗の要点・ほかの部署が main に入れた行をこのブランチが消していないかの照合・受け持ちの外のファイルを変えていないかの照合・検査の基準を緩める書き換えの検出）。
- `nodes/landqueue.py` — main へ入れる処理を、申し出た順に 1 本ずつ通す列。機械窓口のツールの順番待ち（`toolplace.py`）も同じ実装を使う（置き場のフォルダが違う別の列）。
- `nodes/batch.py` — 束（1 回のゲートでまとめて入れる部署のブランチの組）を決めるだけの関数。

### 外への口

外のツール 1 つにつき 1 ファイル（herdr と Claude Code と git は、隠す事ごとに分けた）。`dispatch/` の中のほかのファイルは、下回りの `kit/`（起動の `cmdrun`・ファイルの `filex`・時刻の `timex`）のほかは読まない（口どうしで読むのは、同じツールの口を分けた先だけ）。herdr と Claude Code は、ほかの層から名指しせず `ports.py` から用途の名前（`term`・`chat`）で取る（D9）。

- `ports.py` — 移り変わりの激しい外のツールの口を、どのツールが受け持つかを決める 1 か所（`term` は今 herdr、`chat` は今 Claude Code）。
- `herdr.py` — herdr への口。作業場・ペイン・ブランチの場所を扱う関数と、herdr の JSON から works-dispatch の形への組み直し。
- `herdr_call.py` — herdr を呼ぶ道（CLI とソケットの API）と、答えの包み（`result` と `error`）の開け方・エラー（`HerdrError`）。`herdr.py` だけが使う。
- `herdr_argv.py` — 処理の argv を `/proc` から、止まっても dispatch ごと止まらないように読む。`herdr.py` だけが使う。
- `claudex.py` — Claude Code への口。裏の会話の一覧・起動のコマンドと環境変数の名前・止める（stop）と消す（rm）・子に足す認証（`auth_env`）・会話を空にするなどの打ち込みの字。次の 6 本に分けた残りで、`claudex_hook.py` と `claudex_screen.py` の名前を出し直す。
- `claudex_hook.py` — フックの入出力の JSON の形（イベントの名前・入力の読み方・文を足す答えと、ツールを止める答え）。
- `claudex_screen.py` — 会話の画面の、入力フィールドの描かれ方と、そこに打たれた字の読み方。
- `claudex_talk.py` — アカウントの設定のフォルダの決め方と、その中の会話の記録（transcript）の読み方（最後の答え・出来事・裏で動く処理の数）。読むだけで、何も書かない。`ports.chat_talk`。
- `claudex_proc.py` — 会話の処理（Claude Code のプロセス）を `ps` で読む（親をたどる・動いているか・一時停止か・起きた時刻・裏の Bash の数）。止めた会話が残した裏の Bash を止める口（`stop_shells`）もここ。`ports.chat_proc`。
- `claudex_trust.py` — フォルダの信頼の印（`.claude.json` の `projects`）を読む・付ける。元の clone の信頼を作業場へ引き継ぐ。`ports.chat_trust`。
- `claudex_price.py` — モデルごとの、キャッシュの書き込みと読みの値段の倍率の表。借りるか買うかの部品が答えないときに、keepalive を続けて送る本数の上限を決めるのに使う。`ports.chat_price`。
- `gitx.py` — git への口（`Ports.git`）。ブランチ・commit・worktree を読む関数と、取り込み前の取り直し・ブランチを消すなどの書く関数を持ち、次の 3 本の名前を出し直す。
- `gitcore.py` — git の口の土台。外のコマンドの既定の起動（`default_runner`）・エラー（`GitError`・`AttrError`）・git を打つ最小の部品（`run_git`・`must`・`is_ancestor`・`rev`）。worktree の記録を全部読む git のコマンド（`worktree` の一覧・作成・削除、`fetch`、`branch -D`）は、ほかの処理が記録を消している最中に落ちるので、打ち直す `past_records`・`must_past_records`・`worktree_list` で打つ。
- `gitattrs.py` — 部署の属性（worktree ごとの git の設定 `company.<名前>`）を読む・書く。読む側は、`git worktree add` が別の worktree の属性を写した物を空と読み、継いだ物（`--handover`）と前の名前を読む。書く側は、属性の書き込みと、その前提の `extensions.worktreeConfig` を元の clone に入れる処理。
- `gitland.py` — メインブランチに入れる・リベースするための git を書く部品（push・リベース一式・ローカルのブランチを進める・一時の worktree の作成と削除・commit を残す）。
- `ghx.py` — gh への口（PR と issue・アカウントの鍵・issue へのブランチの結び）。
- `tierx.py` — 要るツールの段の点検（tiers プラグイン）への口。
- `rentx.py` — 借りるか買うかの判断（rent-or-buy プラグイン）への口。
- `vscode.py` — VS Code への口（attention の拡張にファイルで頼み、フォーカスを取らずにページを開く）。

### 下回り

- `kit/` — 使い回せる部品の置き場（ライブラリの元。tach では 1 つのモジュール）。標準ライブラリだけを読み、works-dispatch の言葉（部署・会社の形・タスク）を知らない物だけを置く。使う側は `from kit import filex` の形で読み、各モジュールの `__all__` に在る名前だけを使う。2 つ目のプラグインが同じ関数を要るときに、リポジトリの `libs/` へ切り出す（docs/standards/shared-libraries.md の決まり 1）。
  - `kit/cmdrun.py` — 外のコマンドを起動して、終わりの値と出力を字（UTF-8。読めない字は置き換える）で受ける既定の起動（`cmdrun.run`）。コマンドが PATH に無ければ、名前と直し方を 1 行で持つ `outcome.CommandMissing` を上げる。外への口と `nodes/prs.py` が `_default_runner` の名前で持つ。
  - `kit/filex.py` — ファイルの原子的な書き込み・ロック・JSON と JSON Lines の読み書き・終わりだけの読み（`tail`）・パスの比べ（`same`・`inside`・`folded`）。
  - `kit/outcome.py` — 値を返せないときに、値の代わりに返す訳の型 `Refused`。値か訳のどちらか 1 つだけを返す関数の返り値の型は、組でなく `値の型 | Refused` にする。外のコマンドが無い誤り `CommandMissing` もここに在り、入口 `dispatch.py` の `main` が受けて 1 行で止める。口の誤り（`term.Error`・`chat.Error`）の一種にはしない（読めないときに注記を出して続ける所が受けると、コマンドが無いのに、一覧を確かめないまま属性を書いて成功で終わるため）。
  - `kit/procx.py` — ほかの処理が居るか（`alive`）と、コマンドの並びをシェルに打てる字にする `command_text`。外のコマンドは起動しない（起動は `cmdrun`）。
  - `kit/py311.py` — 読むだけで、Python が 3.11 より古ければ ImportError を出す。フックの入口（`prcheck_hook.py` を除く）が一番先に読み、ImportError を受けたら、会話を止めない終了の値で終わる。`tomllib`（3.11 から）を使う部品は後で読むので、ここで確かめないと途中で落ちる。
  - `kit/timex.py` — UNIX 時刻と字の間の書き換え（人に見せるこの機械の時刻 `local`・`when`、記録に書く UTC の `utc`、ISO 8601 の字を読む `epoch`）。
- `jsonio.py` — ノードの入出力の JSON。
- `config.py` — dispatch の設定（TOML）を読む。
- `known_keys.py` — 会社の形と dispatch の設定の、読む鍵と外した鍵の一覧。
- `installed.py` — Claude Code の入れた物の控えを読む。会話が、前の版の置き場に在る `dispatch.py` を実行すると、このモジュールが、今入っている版の `dispatch.py` に切り替え、同じ引数で実行し直す。このプラグインの版（`plugin_version`。タスクの行・結果報告・ボードが使う）も、ここが出す。この切り替えの処理を持つので、ノードからは import しない（D3 の `UPWARD` に入っている）。

### 芯（`taskcore/`）

- `taskcore/` — タスク管理の芯（設計は `docs/specs/2026-12-06-task-core-design.md`）。受信箱のログの行から、タスク・質問・目標・領域・リマインダーの状態を作る決まりだけを持つ。I/O を持たず、芯の外を読まない。中は `logs.py`（ログの置き場と、会社をまたいだ足し合わせ）・`logrow.py`（行の種類の一覧と、1 行を型の決まった値に読む入口）・`ledger.py`（行からタスクの状態と木を組み立てる射影）・`ids.py`（タスク番号・会話の id・ペインの id の型。実行時は字で、型の検査だけが別の物として見る）・`wordtypes.py`（行の種類・状態・結末の、決まった字の型）・`viewtypes.py`（ログの行と、射影が出す辞書の型）・`pagetypes.py`（`--board` のページの JSON の型）・`states.py`・`claim.py`・`goal.py`・`area.py`・`remind.py`・`questions.py`・`views.py`・`todoview.py` に分かれる（tach では 1 つのモジュール）。

### 値の形（`*types.py`）

型だけを持つファイル。型は、辞書のフィールドの名前と値の型（TypedDict）と、外への口が持つべき関数の形（Protocol）。読むのは型の検査（mypy）だけで、使う側は `if typing.TYPE_CHECKING:` の中で import する（実行時には読まないので、tach の段は持たない）。下の「ページの JS の型」で JS の型を作る元になる型は、その中の型の部品を `if typing.TYPE_CHECKING:` の下に置かず、ふつうに import する（型を作る段が、型を実行時に読むため）。芯の型を読む `apitypes.py` と `mdtypes.py` だけは、`tach.toml` に置き場を書く。各行の説明は、そのファイルがどの値の形を書くか。芯の値の形は `taskcore/` の中に在る。

- `accounttypes.py` — アカウントの設定と使用率の読む側が要るフィールド、使用率の取り直しとアカウントの選びの答え。
- `apitypes.py` — API と MCP の受け口（`api_*.py`・`apicmds.py`）が受ける要求の本文・答え・予約・トークンの項目。
- `asktypes.py` — タスクと結果報告の宛先（`deliver_target.py` が引く）と、`--ask` の流れが持ち回る値。
- `batchtypes.py` — 束（1 回のゲートでまとめて入れるブランチの組）に入る順番待ちの 1 件ごとの事実（部署・ブランチ・先頭の commit など）と、入れた束の控え。
- `boardtypes.py` — `--board` の受け口と `--settle` が持ち回る値。
- `cleantypes.py` — 片付け（`nodes/clean.py`・`retirelost.py`）の行と、消した結果。
- `companytypes.py` — 会社の形を読んだ物（役・受け持ち・入れる決まり）と、今の部署を合わせた会社の木。
- `delivertypes.py` — 結果報告の頭書き（先頭の `+++` で囲んだ TOML）の未解決の質問・保留にしたタスク・依頼元の受け持ちを引き継いだ会話など、結果報告とターンの終わりが持ち回る値。
- `depttypes.py` — 部署を立てる・起動する・表示をそろえる段が持ち回る値。
- `ghtypes.py` — gh が返す JSON（`ghx.py` だけが読む）。
- `gittypes.py` — git の口の形（`gitx.py` の関数のうち、口の外が使う物）。
- `herdrtypes.py` — herdr が返す JSON（herdr の口だけが読む）。
- `landtypes.py` — メインブランチに入れる流れ（`--land`）のゲートの結末と、ツールを走らせる場所。
- `mcptypes.py` — MCP の stdio のサーバーのツールの表と要求。
- `mdtypes.py` — `--board` の本文のパネルに渡す、Markdown を分けた物。
- `movetypes.py` — 会話の起動し直し（`--move`）・部署の片付け（`--retire`）・止まった会話を端末のペインで起動し直す所が持ち回る値。
- `notifytypes.py` — 電話への通知が持ち回る値。
- `plantypes.py` — PR と issue を開く回と部署を立てる回の、割り振りの項目と計画の行。
- `porttypes.py` — 外への口（端末・会話・gh・whose-turn・フックの入力）が返す値と、端末と gh の口の形。
- `renttypes.py` — プラグイン rent-or-buy の答え（待つ会話のプロンプトキャッシュを保つ keepalive を送り続けるか止めるか、compact を打つか）と、その答えから組み直した判断・集計の行。
- `smalltypes.py` — 1 つの部品の中だけで作って読む、小さい控え。
- `stucktypes.py` — 部署の今の形（止まっているか・会話が居るか）の見立て。
- `talktypes.py` — Claude Code が書くファイル（会話の記録・入れたプラグインの控え・信頼の印）と、会話の口が読み替えた出来事。
- `todotypes.py` — `--todo --json` がタスクの木に添えて出す物。
- `waketypes.py` — 待ち受け（知らせを会話に渡す裏のプロセス）を起動するときの値（会話の場所・待つ宛先など）・動いている印・控えと、順番待ちのタスクに後から足した文の控え。

### 写し（`vendor/`）

ほかの場所の正本の写し。直接直さず、正本を直して配り直す。

- `vendor/claude_auth.py` — 別プロセスの claude を起動するときに、認証だけを子の環境へ足す（正本はリポジトリの `libs/claude-auth/claude_auth.py`）。
- `vendor/multi_account_lib/` — 複数アカウントの Claude Code と gh を使い分ける部品のライブラリ（正本は `libs/multi-account/multi_account_lib/`。設定の読み方 `settings`・使用率の控え `usage`・選び方 `ranking`・gh の鍵 `gh`）。使うモジュールを名指して import する。部品のコマンド `libs/multi-account/multi_account.py` は works-dispatch が起動しないので写さない。
- `vendor/login_shell.py` — 利用者のシェル（POSIX はログインかつ対話のシェル、Windows は PATH と PowerShell）でコマンドが見つかるか（正本は `libs/login-shell/login_shell.py`。tiers の点検も同じ写しを使う）。`wiring.py` の始める前の確かめが、アカウントの起動コマンドを探すのに使う。
- `vendor/__init__.py` — 空。`vendor` をほかの置き場の `vendor` と混ざらない普通のパッケージにする（docs/standards/shared-libraries.md の決まり 5）。
- `vendor/whose-turn/` — attention プラグインの `whose-turn.py` と、それが読む `lib/` の写し（正本の並びのまま）。`nodes/prs.py` がパスで起動するだけで import しないので、tach の対象外。

### 流れの外のツール

どの層にも入れていない任意のツール。

- `limits.py` — アカウントごとの使用率の控えを 1 行に出し、statusline の値を取り込み、プランを出す。コマンドの入口（show・probe・record・herdr-config・plan）もここ。
- `limits_probe.py` — 使用率を API に問い合わせて控えを取り直す（応答ヘッダから控えを作る・取り直しが要るかを決める・失敗の控えを書く）。
- `limits_store.py` — 使用率の控えとアカウントの写し（`accounts.json`）の読み書き、取り直しの失敗の控え。
- `limits_tabbar.py` — herdr のタブバーの行を組み、版に依らない入口（`limits_entry.py`）を写して元の版とずれを直す。
- `activity.py` — Claude Code のフックから、herdr のサイドバーへ作業内容を 1 行で送る。
- `terms.py` — 定着語でない言い方を見つけ、定着語に直す（`--fix`）。

## 新しいファイルを置く場所

上から当てて、最初に当たった規則に従う。

1. フックやコマンドの入口を足す・大きくなった入口を分ける: 入口のパスは替えず（`hooks.json` と使う側が指すため）、中身を役目ごとに隣のモジュールへ移す。移した名前は移した先のモジュールの名前で呼ぶ。決まりは internals.md の「モジュールの分け方」。機械の検査は無い。
2. 新しいコマンドの流れ: 入口の隣に新しいモジュールを置く。流れを持つ側なので、`dispatch/tests/fences.py` の `UPWARD` に名前を足す（足さないと、ノードがそれを import しても D3 が止めない）。検査は tach（向き）と D3。
3. 入出力が JSON で決まる、1 つの純粋な判断や仕事: `nodes/` に置く。ほかのノードも流れも import しない。ノードをまたいで使いたい物は、ノードに置かず共有の部品として下げる。検査は D3。
4. 外のツールを呼ぶ（subprocess・コマンド・API）: 外への口のファイルにだけ書く。新しいツールなら口を 1 ファイル足し、`fences.py` の `SUBPROCESS_OK`（subprocess を import してよい一覧）と、書き込みなら `PORTS`・`WRITES` に載せる。herdr と Claude Code の名前は口の外に書かない。検査は D4・D9 と tach。
   - 起動して待ち、出力を字で受けるだけの既定の起動は、`subprocess.run` の 1 行を口ごとに書かず、下回りの `kit/` の `cmdrun.run` を `_default_runner` の名前で持つ（前は同じ 1 行が 5 か所に在った。タスク a1e13d）。`cmdrun` を import してよいのは外への口と `nodes/prs.py` だけ（`fences.py` の `CMDRUN_OK`。D4 が見る）。subprocess を import する必要が残るのは、`Popen` で切り離す・待たずに読むなど、`cmdrun.run` の形に合わない起動だけ。
   - 窓に字やキーを打つ回（会話への `/clear`・`/compact`・`/exit`、残った字への Enter など）は、口（`ports.term`）を引数で受けるノードに置き、`WRITES` の `prompt`・`send_keys` にそのノードを載せる。今は `nodes/keys.py` が持つ。中身を決めるノード（`nodes/deliver.py` など）には置かない（窓に打つ部品が中身を決めるノードの中に在ると、窓に打たないノードまで `WRITES` に載ることになる）。
5. 複数のモジュールが使う小さな部品: 標準ライブラリだけで書けて works-dispatch の言葉を知らない物（ファイル・時刻・コマンドの起動など）は `kit/` に置く。それ以外は、それを使う全部のモジュールが読める、一番下の段に置く。使う側の一つに置いて、ほかが上向きに読む形にしない。tach が向きと循環を止める。
6. 受信箱のログの行から、タスクや目標の状態を決める決まり（I/O を持たない物）: `taskcore/` に置く。tach が、芯から外への import を止める。
7. モジュールのあいだで受け渡す辞書の形（TypedDict）と、口が持つべき関数の形（Protocol）: 値を使う側でなく、作る側の `*types.py` に置く（上の「値の形」の一覧から、その値を受け持つファイルを選ぶ。芯の値は `taskcore/` の中の `*types.py`）。関数や定数は置かない（型だけのファイルに保つため。使われていないコードの検査は、`*types.py` でもモジュール直下の名前を見て、クラスのフィールドの当たりだけを落とす。訳は `scripts/code-dirt.sh` の頭）。D10 が見るのは、ファイルが一覧に載っているかだけ。
8. ほかのプラグインの物の写し: `vendor/` に置く。正本を別に持ち、`scripts/shared-copies.py` が一致を見る。写しを直接直さない。tach に載せるのは、dispatch が import する写しだけ。
9. どれにも当たらない任意のツール: 「流れの外のツール」に置く。検査は無いので、これを増やす前に 1〜8 に当たらないかをよく見る。

どの場合も共通の決まり。

- 新しいモジュールは、同じ commit で `tach.toml` に段と `depends_on` を書く。書かない・使っていない向きを書くと、tach（`exact = true`）が赤にする。
- ほかのモジュールから呼ぶ名前には、頭に `_` を付けない。
- 上の「名前は移した先のモジュールの名前で呼ぶ（出し直さない）」の例外は `gitx.py` と `claudex.py` だけ: `claudex.py` は、会話の口（`ports.chat`）の名前の一部を持つ `claudex_hook`・`claudex_screen` の名前を出し直す。`gitx.py` は、モジュールそのものが git の口（`Ports.git`）で、呼ぶ側と試験の偽物（`tests/fakegit.py` の `FakeGit`）は `gitx` の名前で呼ぶので、役目で分けた先（`gitcore`・`gitattrs`・`gitland`）の名前を `gitx` から出し直す（ほかのモジュールは出し直さない）。製品のコードは、分けた先を `gitx` の外から直接 import しない（試験と `tests/fakegit.py` は、移った非公開の名前や定数を差し替えるときだけ直接読む）。
- 名前は、そのファイルが持つ物で付ける（`wake_knot` は待ち受けの輪の読み、のように）。`utils`・`helpers` のような、持ち物の見えない名前は付けない。
- フックなどの単独の入口から分けたモジュールが、モジュールの `gitx` を git の口に使うなら、`dispatch/tests/fakegit.py` の `wire` の呼び出しにも足す。
- 単独の入口のフックが、打たれた場所の部署の属性を既定の引数で読むときは、各フックに `_attrs` を書かず `placeattrs.read` を渡す（`wire` は `placeattrs` の `gitx` をいつも一緒に替える）。
- 試験はローカルで回さず、main に入った後の CI に任せる（リポジトリの CLAUDE.md）。ローカルの確かめは `bash scripts/light-check.sh`。

## ページの JS の型

ボードのページの JS（`templates/board/*.js`）と、試験でそれを動かす偽のブラウザー（`dispatch/tests/board_page.js`）は、TypeScript の `checkJs`（JS に JSDoc の注記で型を書き、検査だけをする。https://www.typescriptlang.org/docs/handbook/type-checking-javascript-files.html ）の strict で見る。Python が渡す JSON のフィールドの名前を替えたのに JS が前の名前を読む、在り得る null を見落とす、雛形に無い要素を引く、という間違いが、ページを描く前に止まる。回すのはルートの `scripts/js-types.sh`（軽い検査と CI）。

1. サーバーから来る JSON の形は、Python の型だけに書く。JS の側の型（下の一覧の `*.d.ts`）は手で直さず、Python の型を変えた commit に、`bash scripts/js-types.sh --write` で作り直した物を入れる（作り直し忘れは赤になる）。
   受けた所（`fetch` と `/events` の答え）で、この型を名指す。`r.json()` は型の分からない値を返し、名指さないと検査が素通りするため。
   - `/data` と `/events`: `taskcore/pagetypes.py` の `Page` → `templates/board/page-data.d.ts`
   - `/text`: `mdtypes.py` の `TextAnswer` → `templates/board/text-data.d.ts`
   - 質問を閉じる要求の答え: `apitypes.py` の `ApiAnswer` → `templates/board/api-answer.d.ts`
   - 偽のブラウザーに渡す物と返る物: `tests/browsertypes.py` の `Run` → `tests/browser-data.d.ts`
2. ページの部品どうしで渡す値の形と、雛形 `templates/board.html` に在る要素の id と型（`PageElements`）は、`templates/board/parts.d.ts` に書く。`$` はここに在る id だけを受ける。null の在り得る物は、本文が届いてから JS が作る要素。部品が `$("…")` で引く id が雛形に在るかは、`tests/test_board_page.py` が見る。
3. `any` と `@ts-ignore` は書かない。例外は、ページが何を渡すかを決められない、偽のブラウザーの中の偽の物（要素・グローバル）だけで、`tests/fakebrowser.d.ts` の `Fake` と `Fakes` に置く。
4. 注記はページにそのまま入る（ページは `templates/board/*.js` を字のまま差し込む）。注記の字にも、外を読む形（`import(` など）を書かない。型の名前は `parts.d.ts` に足して名前で引く。

## 長さの目安と例外

1 画面で追える大きさに保つため、持ち主が次を目安に決めた。ファイルの行数・複雑さ・文の数・重なりは、リポジトリの `scripts/code-dirt.sh` が止める。関数の行数は機械が見ないので、見直しで見る（破ってもゲートは止めない）。

- 本体のコード: 1 ファイル 500 行以下、1 関数 50 行以下（`def` の行から最後の行まで。docstring も数える）。
- 試験のコード: 1 ファイル 1000 行以下。長い試験の関数は、場合ごとの関数か、入力と期待の表に分ける。
- 複雑さと文の数（本体と試験のコード）: 1 関数の複雑さ（ruff の C901。McCabe の複雑さ）と文の数（ruff の PLR0915）は、ルートの `ruff.toml` の線以下。
- 型: `works-dispatch/mypy.ini` が `dispatch/` の下を、試験も含めて全部見る（`vendor/` を除く）。全部の関数に型を書き、`scripts/typecheck.sh`（mypy の strict）が 1 件でも止める。外から来た値（JSON・TOML・git や gh の出力）は、読む入口で 1 度だけ形（TypedDict）を名指し、中では素の辞書を文字列の鍵で引かない。形は、値を作る側の `*types.py`（型だけを持つ。例 `companytypes.py`・`porttypes.py`・`taskcore/viewtypes.py`）に書き、使う側は `if typing.TYPE_CHECKING:` の中で import する。必ず在るフィールドは、打ち間違いを拾える `[]` で読む（mypy は `.get` の外れた鍵を拾わない）。
- 重なり（本体のコード）: 重なったコード無し（jscpd。見ない所などの設定はルートの `.jscpd.json`、重なりと見なす長さは jscpd の既定値）。

線の数はここに写さない。`scripts/code-dirt.sh` は、ファイルの行数も含めて、main へ入れるゲートの軽い検査（`scripts/light-check.sh`）と CI で、線を超えた物を 1 件でも止める。

長い関数は、名前の付いた小さな関数に分け、元の関数はそれを順に呼ぶだけにする。分けた関数の間で多くの値を受け渡すときは、1 回分の状態を持つ内部用のクラス（頭に `_` を付ける）を作り、メソッドを順に並べる（`move._Once`・`retire._Retire` など）。長いファイルは、上の「新しいファイルを置く場所」の規則 1 で隣のモジュールへ分ける。

分けると読みにくくなる物だけを例外にし、ここに訳を書く。2026-12-08 に、works-dispatch の中の例外を 0 件にした（タスク bf4423）。

- 引数の表 `_parser`（`dispatch.py`）: 前は「分けるとどのコマンドがどの引数を持つかを 1 か所で見渡せない」として 206 行の例外にしていた。コマンドの口ごとの `*cmds.py` に、引数の定義（`options*`。何の引数を持つかは各々の docstring の 1 行目）を、その引数の組み合わせの確かめと一緒に分け、`_parser` が `OPTIONS` の順に呼ぶ形にした。引数の定義と、`--help` に並ぶ順は変えていない。
- 複数アカウントの部品の写し `vendor/multi_account_lib/`: 前は正本 `multi-account/multi_account.py`（552 行。今は `libs/multi-account/`）を、ほかのリポジトリが 1 ファイルで写せるように例外にしていた。写して使うほかのリポジトリが無いと確かめ、2026-12-08（タスク 0b51a2）に責務ごとのモジュールに分けて、どのファイルも 500 行以下にした（`libs/multi-account/docs/design.md` の 3 の 1）。写し（印 `shared-copy:` が自分でない正本を名指すファイル）は、汚れの照合が正本で 1 回だけ数える（写しは `scripts/shared-copies.py` が正本と同じかを確かめ、直すのも正本だけ）。
- Python を選ぶ入口 `hooks/run-python.sh`: 選び方の本体を `hooks/vendor/pick-python.sh` に出し、gates プラグインの `hooks/vendor/pick-python.sh` と同じ本文の写し（正本はリポジトリの `libs/pick-python/pick-python.sh`。印 `shared-copy: libs/pick-python/pick-python.sh`）にした。プラグインごとに違う物（名前・`--min` を省いたときの版・知らせに足す一言・選べないときの終了の値 `missing_status`）は、各プラグインの `run-python.sh` が決めてから本体を読む。`missing_status` は省けば 1 で、works-dispatch は決めない（convergence-loops は 127 にする。`libs/pick-python/README.md`）。herdr のタブバーのために `limits_dir` へ写すときも、2 本を組で写す（`limits_tabbar.ENTRY_PARTS`）。

## この文書を新しく保つ

モジュールを足す・分ける・消す・名前を替えるときは、同じ commit でこの文書の一覧の行も直す（足す行・移す行・消す行）。新しいモジュールを、どの役目のセクションに入れるかは上の「新しいファイルを置く場所」で決める。

一覧と tach.toml の食い違いは、決まりのチェック D10（`dispatch/tests/fences.py`。`bash scripts/light-check.sh` と CI が回す）が赤にする。tach.toml の `[[modules]]` の `path` と、型だけのファイル（`dispatch/*types.py`。多くは tach の段を持たないので、ファイルから数える）が一覧に 1 行ずつ在るか、一覧の行のファイルが在るかを見る。一覧の行は、箇条書きの頭にファイルの名前をコードの印（バッククォート）で囲んで置き、その後に「 — 説明」を続ける（チェックはこの形の行だけを数える）。
