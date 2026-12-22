<!-- coldread:skip 収束ループの内部の作りの説明。ループを直す人とエージェントが読む -->
# 3 つのループの図と説明

`/review-loop`・`/research-loop`・`/doctor-loop` の工程と依存を図にし、手順書を段ごとに読むだけでは見えにくい所（何を同時に走らせてよいか・どこで待ち合わせるか・何を機械が見ないか）を書いた文書。ループの構造を変える人が、手順書を開く前に全体を掴むために読む。使うだけなら読まなくてよい（使い方は [README](../README.md)）。

正本は手順書（`skills/<名前>-loop/` の `SKILL.md` と `references/`）と検証器（`scripts/<名前>-record.py` と、それが読み込むモジュール）で、この文書はその写し。食い違ったら正本に合わせて、この文書を直す。構造を変えるときに落としてはいけない規律は [loop-rules.md](loop-rules.md)、`scripts/` のファイルの分け方は [structure.md](structure.md) に在る。

## 用語

- **回す側**: ループを実行するメインの会話。手順書の呼び名はループごとに違い、review は writer（実装者）、research は surveyor（調査者）、doctor は prospector（統合者）
- **役**: 回す側とは別の会話で動くサブエージェント。持てるツールの正本は `agents/<役>.md`
  - `inspector`: リポジトリを読むだけ
  - `investigator`: 読む・shell・web
  - `judge`: 回す側が覆せない判定を下す。読む・web
  - `blind-judge`: ツールなし。渡された文だけから導く
  - `cold-reader`: ツールなし。初見の読み手
- **記録**: 実行の結果を書く JSON。検証器が読み、終了コード 0（阻害なし）・1（阻害あり）・2（記録が不正）で返す。検証器は不合格だけを宣言し、合格は宣言しない
- **ゲート**: 収束を名乗る前や、報告を出す前に通す、独立した役の判定。`pass`・`redesign-needed`・`unverifiable` のどれかを返す（review の R2 だけは `premise-invalid` も返す）
- **P0〜P5・P-R**: 手順書の段の名前

図の矢印は「これが終わってから」。矢印でつながっていない工程は同時に走らせてよい。

## review-loop

コード変更を、レビューと修正を繰り返して阻害要因が出なくなるまで回す。

```mermaid
flowchart TB
  subgraph P0[P0 基準点と元の目的・writer]
    base[BASE を決める] --> ppr[並行 PR の突合]
    base --> pd[先行議論の突合]
    lc[CI の試験と lint をローカルで緑に]
    prem[前提を実測] --> purp[元の目的を文にして凍結<br/>writer の自書なら inspector が見る]
  end
  base & lc & purp --> wb[作業ツリーの控え・前]
  subgraph P1[P1 素材集め・並行]
    lr[局所レビュー<br/>review-pr・simplify ほか]
    cb[整合性と標準機構の迂回<br/>inspector]
    hy[コード衛生・文脈遮断<br/>cold-reader]
    es[外部標準との照合<br/>investigator]
    pt[手順トレース<br/>investigator・該当する変更だけ]
    wr[writer が実行して確かめる物<br/>ゲートの実効性・代役の忠実性<br/>主経路の観測・根拠の出所]
  end
  wb --> lr & cb & hy & es & pt & wr --> wa[作業ツリーの控え・後と突合]
  wa & pd & ppr --> diag[P2 診断 1〜7<br/>judge・今の周の材料だけ]
  diag --> hist[P2 診断 8・2 周目から<br/>同じ judge に履歴と問いの台帳を渡す]
  hist --> lab{P2 の判定}
  lab -- block か未対応の do-now が残る --> fix[P3 修正<br/>writer・根本ユニットごと]
  subgraph PR[P-R 俯瞰・累積差分]
    cc[コメントの削除候補<br/>comment-analyzer] --> r1[R1 冗長と最小性<br/>judge]
    r2d[R2 独立設計<br/>blind-judge・目的の文だけ] --> r2c[R2 比較<br/>別の blind-judge]
    r3[R3 全体整合<br/>inspector]
    r4[R4 差分の外の横断リスク<br/>inspector]
  end
  purp --> r2d
  lab -- 1 周目と再発火条件に当たる周 --> cc & r2c
  lab -- block と未対応の do-now が 0 で CI 緑 --> r3 & r4
  fix & r1 & r2c & r3 & r4 --> wrec[P4 この周の記録を書く<br/>writer・判定は写すだけ]
  wrec --> rec{review-record.py<br/>記録のディレクトリを突合}
  rec -- 連続 2 ラウンド阻害なし --> rep[最終報告<br/>人に聞く所は cold-reader が先に読む]
  rec -- 問いに帰属しない阻害が残る・阻害なしがまだ 1 ラウンド目 --> next([次のラウンド: CI を再実行し、P1 から新しい会話で])
  rec -- 残りは問いの答え待ちだけ・前提不成立・5 ラウンド --> ask([止めて最終報告で聞く])
```

図から読めること:

- P1 の工程は互いに依存が無い。待ち合わせは、作業ツリーが変わっていないことの突合の 1 点。
- P2 は 2 段。同じ judge が今の周の材料だけで根本ユニットとラベルを決め（1〜7）、2 ラウンド目からは、その後で履歴と問いの台帳を受け取って再審する（8）。先に渡すと、前の判定の追認になる。
- R2 は 2 体。独立設計は目的の文だけに依存するので早く始められ、比較は累積差分が要るので後になる。
- R1 と R2 は `[block]` が 0 になるのを待たない。1 周目に必ず走らせ、以降は再発火条件（`references/p4-rescore.md`）に当たった周に回す。欠陥が多い差分ほど枠の検査が遠ざかるのを防ぐため。

このループにだけある形:

- **問いの台帳**（記録の `questions`）: 人に聞く候補は立った周に止めて聞かず、台帳に載せて次の周の judge が再審する（前提不成立の確定だけは、立った周に聞く）。止めて聞くのは、残る阻害が台帳の問いの答え待ちだけになったとき・前提不成立が確定したとき・総ラウンドが上限に達したときの 3 つだけ（`references/stop.md`）。
- **持ち越し**（`carried_over`）: 前の周の判定を流用した素材と、再発火条件に当たらない周の R1・R2 は、実際に見たラウンドを添えて書く。
- **記録は周ごとに 1 つ**: `.claude/review-rounds/round-<N>.json`。検証器はディレクトリを受けて全部の周を読み、連続 2 ラウンド・持ち越しの連鎖・defer の台帳・問いの台帳の連続を数え、履歴を出す。

機械が見ない所: 判定を書いたのが writer か judge か・役に渡した文に前の周の経緯が混ざっていないか・記録に載らない懸念。

## research-loop

設計・手法・技術選定の見立てを、業界や学界の一次情報で校正してから、自分のドメインに合わせる。

```mermaid
flowchart TB
  subgraph P0[P0 断面の固定・surveyor]
    q[問い・制約・厚み]
    cl[主張の棚卸し] --> cs[クラスタに割る<br/>結論が乗る主張に荷重の印]
    tm[社内語の仮止め]
    ir[問いと制約の独立性<br/>自書のとき inspector]
    pd[先行議論の突合<br/>investigator]
    gen[断面の生成<br/>重厚の初回・手詰まりのとき]
    q --> cl & tm & ir & pd
    cs --> gen
  end
  gen -- 生成した断面も主張にして濾す --> ck
  subgraph P1[P1 校正・クラスタごとに流す]
    ck[checker<br/>investigator] --> rf[refuter<br/>judge・相違と荷重の確証だけ]
  end
  cs & tm --> ck
  q --> int[内部の突合<br/>inspector・P1 と並走]
  rf & pd --> p2[P2 統合<br/>surveyor]
  q --> rd[rederiver の導出<br/>blind-judge・問いと制約だけ・先に始めてよい]
  subgraph P3[P3 ゲート・新規の相違が 0 の周の後だけ]
    rdc[独立の導出との突合<br/>surveyor]
    ct[cartographer<br/>blind-judge・領域と問いだけ・重厚だけ]
    cr[cold-reader<br/>成果物の本文だけ]
  end
  rd --> rdc
  p2 -- 新規の相違が 0 の周 --> rdc & ct & cr
  p2 -- 検証対象が空の周 --> sp[P4 抜き取り<br/>新しい investigator]
  p2 & rdc & ct & cr & sp --> conv{P4 収束判定}
  conv -- 連続 2 ラウンド新規の相違 0 でゲートが全部 pass --> ad[P5 ドメイン適応<br/>3 つに仕分ける]
  int --> ad
  ad --> rec[記録を書いて research-record.py] --> rep[最終報告] --> rf2[型への還流]
  conv -- 未収束 --> next([次のラウンド: 新規の主張と訂正の波及分だけ P1 へ])
  conv -- stuck・thrash・ゼロベース乖離・独立検証不能・先行議論が未確認 --> ask[人に諮る<br/>無人なら保守的な既定で続け、要人間判断に書く]
  conv -- 4 ラウンド --> lim[収束せずとして止める]
  ask & lim -- 止まった実行も記録と報告を出す --> rec
```

図から読めること:

- rederiver（問いと制約だけから結論を導き直す役）の導出と内部の突合は、P1 と同じ時に始められる。導出を見立てと突き合わせるのと、cartographer（領域と問いだけから、完全な地図に要る観点を挙げる役）は、新規の相違が 0 の周の後。
- P1 はクラスタごとに流す。checker が返ったクラスタから refuter に回し、全部のクラスタを待ち合わせない。
- ゲートは毎ラウンド回さない。相違が出ている間に回しても、訂正で捨てられる。

このループにだけある形:

- **荷重と反証**: 結論が乗る主張（荷重）は、確証でも反証にかける。相違は反証を経て初めて確定する。反証が掛からなかった荷重は理由を付けて申告し、検証器がこれを縛る。
- **件数の突合**: クラスタに入れた主張の数と、返った判定の数が合わなければ記録の不正になる。P1 の Workflow の script は、`null` が返ったクラスタを結果から落とすので、欠けはこの突合で見つける。
- **抜き取り**: 2 ラウンド目の検証対象が空になるときは、確定済みの主張の 1〜2 割を新しい checker が引き直す。空のまま成り立つ「相違 0」を収束と認めない。
- **開いた問いは解かない**: 選択肢の洗い出しは deep-research（開いた問いを広く調べる、別の調査の工程）に任せ、持ち帰った事実を主張にして P1 に入れる。

厚み（軽量・標準・重厚）で走る工程が変わる。軽量はゲートなしの 1 ラウンドで打ち切り、標準のゲートは rederiver と cold-reader、重厚は cartographer を足した 3 体（`references/p0-scope.md`）。

機械が見ない所: ラウンドの上限（4）と軽量の打ち切り・連続 2 ラウンド（記録の `convergence.consecutive_zero` は自己申告で、1 実行に 1 記録なので周の間の突合が無い）・`investigator` の前後の作業ツリーの突合（記録にフィールドが無い）。

## doctor-loop

リポジトリの今の姿（コード・文書・CI・開発環境）を読み取り専用で診て、改善の候補を反証で刈り込みながら根本の木を組み、残った候補と一撃（直すと消える候補の数と、実行可能性の積が最も大きい根本）を提案する。変更は適用しない。

```mermaid
flowchart TB
  th[厚みを決める] --> mb[git status と git stash list の控え・前] --> al[面積×レンズ<br/>依頼者に確認]
  al --> sp[面積の分割] & dm[ドメイン地図] & pdd[先行議論と死んだ試み] & hs[ホットスポット] & ins[P1 計器<br/>lint・型検査・試験など]
  sp & ins & hs --> sc[P1 scout<br/>inspector ×レンズ×面積・所見は共有しない]
  sc & pdd --> ca[P2a 事実照合<br/>inspector] --> ex[外部の実在の裏取り<br/>investigator・要る候補だけ]
  ca & ex --> rp[P2b 一次反証<br/>inspector] --> rj[P2b 二次反証<br/>judge・例外駆動]
  ca & ex --> v3[P2b 増し掛け<br/>judge 3 票・ライブラリ級以上]
  ca --> lib[ライブラリ級の一次情報の確認]
  rp & rj & v3 & lib --> tree[P3 木を組む<br/>prospector]
  tree --> pr[生やした親の反証<br/>judge]
  tree & pr --> os[一撃を計算] --> vt[束ねと一撃の 3 票<br/>judge ×3]
  al & dm --> cg[cartographer<br/>blind-judge・先に始めてよい]
  dm --> sr[要約レビュー<br/>inspector・重厚だけ] --> rd[rederiver<br/>blind-judge・重厚だけ]
  al --> exm[模範照合<br/>investigator・重厚だけ]
  pr & vt --> grow{連続 2 ラウンド<br/>新しいノードが 0}
  grow -- まだ --> next([次のラウンド: scout を新しい会話で])
  grow -- 0 が続いた --> smp[P4 抜き取り<br/>inspector か judge] & cgc[被覆の比較係<br/>別の blind-judge・実走査範囲の記録と突合]
  cg --> cgc
  rd --> rdc[構造差の比較係<br/>別の blind-judge]
  smp & cgc & rdc --> conv{P4 飽和<br/>生えない・揺らがない・欠けていない}
  conv -- 未飽和 --> next
  grow & conv -- stuck・割り直しと昇格の後も続く thrash<br/>ゲートの unverifiable・ゼロベース乖離・先行議論が未確認 --> ask[依頼者に諮る<br/>無人なら保守的な既定で続け、要人間判断に書く]
  grow & conv -- 6 ラウンド --> lim[飽和せずとして止める]
  conv -- 飽和 --> ma
  exm --> ma
  ask & lim -- 止まった走査も記録と報告を出す --> ma[git status の控え・後と突合・復旧] --> rec[記録を書いて doctor-record.py] --> cr[報告ゲート<br/>cold-reader・直した後の再検査は 2 回まで] --> rep[最終報告] --> rf[型への還流は提案まで]
```

図から読めること:

- 計器（リポジトリに在る lint・型検査・試験などの読み取り専用のツール）は、面積が決まれば始められる。
- scout はレンズと面積の組ごとに並行し、返った候補から順に P2a へ流す。全部の返答を待つのは木を組む所だけ。
- P2 は、事実（checker）で刈ってから価値（refuter）で刈る。P2b の `judge` は例外駆動で、一次が推奨・条件付きにした候補、ライブラリ級以上の重さの候補（独立 3 票）、回す側が生やしたノードにだけ出る（ほかに、P3 の 3 票と P4 の抜き取りで出る）。
- 抜き取りと被覆の突合は毎ラウンド走らせず、新しいノードが 0 の周が 2 回続いた後に、同時に走らせる。
- 被覆（見落とした観点が無いか）は、観点を挙げる役と突き合わせる役を分ける。回す側が自分の被覆を採点しない。
- 手順書は、回す側が生やした親を同じラウンドの P2b に掛けさせる。依存の上では循環になるので、図では木を組んだ後の別の工程に置いた。

このループにだけある形:

- **根本の木**: ノードは高さ（固定の 4 段）・親・確度・重さ・判定を持つ。棄却した候補も木から外さず注釈にする（弱い候補どうしが同じ親を指すことがあるため）。
- **飽和の三条件**: 連続 2 ラウンド新しいノードが生えない・抜き取りで判定が揺らがない・被覆が欠けていない。新しいノードと数えるのは、判定が推奨・条件付き・検証不能の物だけ。抜き取りで覆った・収束ゲート（cartographer・rederiver）が `redesign-needed` を返した・面積を割り直した、のどれでも連続の数は 0 に戻る。
- **判定の語は 2 系統**: 候補の判定は日本語（推奨・条件付き・棄却・検証不能など）、ゲートの判定は英語で、混ぜない。候補の「検証不能」は、確かめられなかっただけなので「棄却」に丸めない。記録に書く値はどちらも英語のキー。
- **返答の突合**: 返答を欠いた scout の面積は、記録の `unseen` に載っていなければ記録の不正になる。
- **変更禁止の確かめ**: 走査の前後で `git status --porcelain` と `git stash list` を突き合わせ、結果を記録の `mod_check` に書く（必須）。

図は標準と重厚の流れ。軽量は P3 のノードを張る所までで、一撃・3 票・抜き取り・cartographer を走らせず 1 ラウンドで打ち切る。厚みの表の正本は `references/p0-scope.md`。重厚だけが rederiver と模範照合を走らせる（`references/heavy.md`）。

機械が見ない所: ラウンドの上限（6）・連続 2 ラウンド（自己申告）・木の妥当さと一撃の筋。
