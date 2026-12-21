# モデルと effort の目安: 部署を立てるときに model と effort を選ぶ

- 5.6 世代（Opus 5.6・Sonnet 5.6。Haiku は 5.5、最上位は Fable 5.2）
- 5.5 世代（Opus 5.5・Sonnet 5.5・Haiku 5.5。最上位は Fable 5.1）
- 5.5 では未測定（前の世代ではこうだった）
- 書き足し方
- 出典

dispatch のスキル（works-dispatch のプラグイン）の別ファイル。部署（作業ごとの worktree と、そこで働く Claude Code の会話の組）を立てる前に、会社の形（`.claude/company.toml`）の役や受け持ちに書く `model`・`effort`（書き方は同じフォルダの roles.md の「役の中身と起動方法」のセクション）の値を選ぶときに読む。

ここに在るのは事実の側だけで、「この仕事でこの格（Haiku・Sonnet・Opus・Fable）・effort なら、これだけの成績と費用だった」を並べる。どれを採るかの重み付け（正確さと費用のどちらを重く見るか）は書かない。それは会社ごとの会社の形と、会社ごとのリポジトリの AGENTS.md で決める。effort は、1 つのモデルの中で、考える量・ツールを使う回数・自分で確かめる量をまとめて決める設定で[^effort]、段は low・medium・high・xhigh・max の順に重くなる。数はどれも、断りの無い限り Anthropic か評価を作った会社が測ったもので、Anthropic は自分の仕事で測り直すよう書き、前の世代の設定を持ち越さないよう書く[^sweep]。そのため世代ごとに見出しを分ける。各数の出典（原典の URL・確かめた日・原文の一句）は、末尾の脚注に在る。

## 5.6 世代（Opus 5.6・Sonnet 5.6。Haiku は 5.5、最上位は Fable 5.2）

2026-12-22 にまとめた。Opus 5.6 と Sonnet 5.6 は 2026-12-21 に出た。Haiku 5.5 と Fable 5.2 も、同じ評価で並べられる数をここに書く。

### 格の順・値段・既定の effort

- 値段（100 万トークンあたりの入力・出力）は、Fable 5.2 が $8・$40、Opus 5.6 が $4・$20、Sonnet 5.6 が $2・$10、Haiku 5.5 が $0.10・$0.50 から（Haiku はプロンプトが 10 万トークンを超えると上がる）である[^56-price]。Opus と Sonnet は 5.5 と同じ値段で[^56-same-price]、文脈の長さ（100 万トークン）と出力の上限（12.8 万トークン）は 4 つとも同じである[^56-price]。
- API の既定の effort は、Fable 5.2 が high、ほかの 3 つが medium である[^56-price]。Sonnet は 5.5 の high から medium に下がった[^56-sonnet-default]。Claude Code の既定は、Fable 5.2 も含めて 4 つとも medium である[^56-cc-default]。Artificial Analysis のページは Sonnet 5.6 の既定を high と書き、公式と食い違う[^56-aa-sonnet]。
- 同じ名前の段でも、考える量は 5.5 と同じではない[^56-recalibrate]。Opus 5.6・Sonnet 5.6・Fable 5.2 は thinking（答える前にモデルが考えを書き出す仕組み）を切れない[^56-thinking]。
- Anthropic は、たいていの仕事を Opus 5.6 で始め、難しい推論や長く続くエージェントの仕事と、Opus 5.6 の上の effort でも足りないときに Fable 5.2 を使うよう書く[^56-start]。Opus 5.6 も Sonnet 5.6 も medium から始めて自分の仕事で比べ、Sonnet 5.6 は medium で足りなければ high と xhigh を max より先に試すよう書く（max は、トークンが大きく増えて得が無いことがある）[^56-sonnet-max]。
- Sonnet 5.6 は、Claude Code の既定の段どうしで、Sonnet 5.5 より費用が約 10% 高い[^56-sonnet-cost]。

### 定額の契約（Pro・Max など）での重さ

- Max では、Fable を週の上限の 50% まで使え、ほかのモデルより早く上限を使う。Pro では、Fable は上限に含まれず、従量の支払いになる[^56-plan-fable]。モデルごとの具体的な倍率は、2026-12-22 に開いた 3 本の記事に無い[^56-plan-searched]。

### 段ごとの点と費用: CursorBench 4.1

Cursor が実際の会話から取った、複数のファイルにまたがる仕事を、Cursor の実行の形で測った点（%）と 1 タスクの費用。小さな点の差は意味が無いことがある、と Cursor は書く[^56-cursor]。4.0 から課題と時間の上限が変わったので、下の「5.5 世代」に在る 4.0 の点とは比べない。

| モデル | low | medium | high | xhigh | max |
|---|---|---|---|---|---|
| Opus 5.6 | 58.9・$2.27 | 58.6・$2.56 | 61.0・$3.25 | 60.9・$4.62 | 63.9・$15.62 |
| Sonnet 5.6 | 48.5・$0.72 | 51.1・$0.92 | 53.7・$1.57 | 57.0・$2.57 | 58.9・$6.24 |
| Fable 5.2 | 53.4・$4.26 | 54.2・$5.01 | 56.5・$10.51 | 58.8・$17.84 | 61.3・$48.11 |
| Haiku 5.5 | 27.8・$0.08 | 34.2・$0.17 | 37.5・$0.31 | 45.2・$0.56 | 48.4・$1.14 |
| Opus 5.5 | 42.7・$1.43 | 50.0・$2.85 | 54.5・$3.87 | 56.7・$6.54 | 58.1・$11.88 |
| Sonnet 5.5 | 31.8・$0.44 | 34.3・$0.63 | 43.8・$1.41 | 49.9・$3.13 | 54.4・$8.63 |

- Opus 5.6 は low から xhigh まで 58.6〜61.0 の間に収まり、max で 63.9 に上がるが、費用は xhigh の約 3.4 倍になる。Sonnet 5.6 は 1 段ごとに 1.9〜3.3 点ずつ伸びる。
- Opus 5.6 の low は、Sonnet 5.6 の max と同じ点を約 3 分の 1 の費用で出す。

### 段ごとの点と費用: Artificial Analysis の総合点

外部の評価機関 Artificial Analysis が、知識の仕事・コーディング・科学・一般の知識の 9 つの評価を合わせた点（Intelligence Index v5.1）と、1 タスクの費用[^56-aa-index]。

| モデル | low | medium | high | xhigh | max |
|---|---|---|---|---|---|
| Opus 5.6 | 59・$1.42 | 59・$1.58 | 61・$2.12 | 62・$3.35 | 65・$11.37 |
| Sonnet 5.6 | 46・$0.55 | 49・$0.73 | 54・$1.40 | 57・$2.80 | 59・$7.82 |
| Fable 5.2 | 51・$3.74 | 54・$4.61 | 58・$11.00 | 59・$18.26 | 62・$32.63 |
| Haiku 5.5 | 17・$0.18 | 22・$0.46 | 26・$0.84 | 31・$1.33 | 34・$2.28 |
| Opus 5.5 | 32・$1.16 | 45・$2.91 | 48・$4.17 | 54・$7.40 | 55・$12.22 |
| Sonnet 5.5 | 23・$0.63 | 28・$0.94 | 38・$1.98 | 46・$4.96 | 52・$12.25 |

- 比べるときは版をそろえる。v5.1 は 2026-12-18 に出て、点は平均で約 3 点下がった[^56-aa-v51]。下の「5.5 世代」の脚注に在る総合点は前の版の値なので、この表と並べない。
- 1 タスクの時間（分。low・medium・high・xhigh・max の順）は、Fable 5.2 が 7.0・8.5・18.5・30.1・51.1、Haiku 5.5 が 2.9・5.1・7.9・11.3・18.1、Opus 5.5 が 3.6・8.0・11.1・18.5・28.3、Sonnet 5.5 が 3.4・4.6・8.6・18.0・37.8 である[^56-aa-time]。Opus 5.6 と Sonnet 5.6 の時間は載っていない。

### 5.5 より下がった評価と、段で向きが変わる評価

Artificial Analysis が段ごとに測った値[^56-aa-evals]。Elo は、ほかのモデルとの比べで決まる点。

| 評価 | モデル | low | medium | high | xhigh | max |
|---|---|---|---|---|---|---|
| GDPval-AA v2.1（Elo） | Opus 5.6 | 1655 | 1655 | 1682 | 1717 | 1766 |
| 同上 | Opus 5.5 | 1241 | 1593 | 1710 | 1837 | 1866 |
| 同上 | Sonnet 5.6 | 1565 | 1609 | 1709 | 1751 | 1801 |
| 同上 | Sonnet 5.5 | 1186 | 1329 | 1551 | 1745 | 1838 |
| AA-Briefcase v1.1（Elo） | Opus 5.6 | 1616 | 1647 | 1678 | 1702 | 1758 |
| 同上 | Opus 5.5 | 1276 | 1612 | 1675 | 1753 | 1789 |
| 同上 | Sonnet 5.6 | 1428 | 1496 | 1605 | 1666 | 1732 |
| 同上 | Sonnet 5.5 | 1268 | 1433 | 1628 | 1730 | 1804 |
| GDP.pdf v1.1（%） | Opus 5.6 | 42.0 | 41.0 | 42.2 | 41.8 | 42.0 |
| 同上 | Opus 5.5 | 32.8 | 39.8 | 38.0 | 41.8 | 39.4 |
| 同上 | Sonnet 5.6 | 39.6 | 40.2 | 38.8 | 40.2 | 39.2 |
| 同上 | Sonnet 5.5 | 25.2 | 27.6 | 34.8 | 41.6 | 44.0 |

- GDPval-AA（44 の職業の、文書・スライド・表計算などの成果物を作る仕事）と AA-Briefcase（何週間分もの、多くの元資料を読む業務の課題）は、max で比べると 5.6 が 5.5 より低い（GDPval-AA で Opus が 100 点、Sonnet が 37 点）。low と medium で比べると、どちらの評価でも 5.6 のほうが高い。
- 電子カルテの仕事（PhysicianBench。max）は、Opus 5.6 が 57.8% で Opus 5.5 より 11.0 点、Sonnet 5.6 が 53.9% で Sonnet 5.5 より 9.6 点低い。5.6 は、検査や処方を自分で出さずに、勧めるか先に延ばすことが多かった[^56-physician]。
- 端末での込み入った仕事（Terminal-Bench 4.1）は、Anthropic の測り（max）で、5.5 から 5.6 で Sonnet が 68.8% から 67.9% に下がり、Opus が 69.2% から 73.0% に上がった。標準誤差は Opus 5.6 が ±1.7 点、Sonnet 5.6 が ±1.8 点である[^56-terminal]。Artificial Analysis の測り（max）では、Sonnet が 65.2% から 62.6%、Opus が 59.1% から 73.2% で、Opus 5.5 の点が測り手で約 10 点違う[^56-aa-evals]。
- バイナリからプログラムを書き直す長い仕事（ProgramBench）は、Opus 5.6 が 78.6% で Opus 5.5 の 91.2% より低い。残りの文脈の量を毎回見せると、Opus 5.6 は 95.4%、Opus 5.5 は 91.1% になる。Sonnet 5.6 も、見せると 80.5% から 92.6% に上がる[^56-program]。

### コーディング

- FrontierCode 2.0（マージできる差分を書けるかの評価。Claude Code で走らせた）では、Opus 5.6 は 5 つの段がどれも 55.7〜57.6% に収まり、1 タスクの費用は low の $1.28 から max の $12.68 まで開く（xhigh は $3.12）。Sonnet 5.6 は low 42.1%・$0.48 から xhigh 52.1%・$1.61 まで伸び、max（$3.79）は xhigh を超えない。2.0 は課題と採点が前の版と違うので、下の「5.5 世代」の FrontierCode の話とは比べない[^56-frontier]。
- 前の項と同じ FrontierCode 2.0 で、5.5 と 5.6 をどちらも medium にして比べると、Opus が 31% から 56% に上がって費用は下がり、Sonnet が 15% から 47% に上がって費用は $0.37 から $0.59 に上がった[^56-frontier-medium]。
- Artificial Analysis が走らせた FrontierCode-AA 2.0 では、Opus 5.6 は段を上げても伸びず、Sonnet 5.6 は high まで伸びて xhigh と max で下がる（low・medium・high・xhigh・max の順に、Opus 5.6 が 54.3・52.9・53.2・53.2・50.9%、Sonnet 5.6 が 44.6・48.2・52.4・51.1・48.9%）[^56-aa-evals]。
- 同じ機関の Terminal-Bench 4.1 では、段ごとに伸びる（同じ順に、Opus 5.6 が 64.6・66.2・67.7・68.7・73.2%、Sonnet 5.6 が 46.0・52.0・57.1・61.6・62.6%）[^56-aa-evals]。
- 顧客が自社で測った声として、不具合の直しと回帰試験を混ぜた仕事で、Sonnet 5.6 の medium は high とほぼ同じだけ終え、出力トークンが約 45% 少なかった[^56-factory]。

### 調べもの・知識

どちらも Anthropic の測りで、値はシステムカードの図の数値ラベルから読んだ（%）。「—」は、図に点は在るが数値ラベルが無い段である[^56-search]。HLE-Diamond は HLE を 1,000 問に作り直した版で、ここでは検索のツールを使うので、下の「5.5 世代」の HLE の数とは比べない。

| 評価 | モデル | low | medium | high | xhigh | max |
|---|---|---|---|---|---|---|
| WANDR（広く集める調べもの） | Opus 5.6 | 70.0 | 70.4 | 72.5 | 74.3 | 76.0 |
| 同上 | Sonnet 5.6 | 54.5 | 59.6 | 66.1 | 68.6 | 69.3 |
| 同上 | Fable 5.2 | 63.3 | — | — | — | 73.9 |
| 同上 | Opus 5.5 | 26.8 | — | — | — | 69.0 |
| 同上 | Sonnet 5.5 | 9.4 | — | — | — | 64.2 |
| HLE-Diamond（難問。検索あり） | Opus 5.6 | 85.1 | 84.7 | 85.0 | 86.7 | 90.2 |
| 同上 | Sonnet 5.6 | 72.3 | 75.4 | 79.0 | 82.0 | 84.3 |
| 同上 | Fable 5.2 | 79.5 | 80.1 | 84.8 | 86.3 | 88.3 |
| 同上 | Opus 5.5 | 59.6 | 71.4 | 75.0 | 79.8 | 83.4 |
| 同上 | Sonnet 5.5 | 43.8 | 49.6 | 62.3 | 72.3 | 77.9 |

- 長い調べもの（DeepResearch Bench II）で、Fable 5.2 は low 54.5%・$1.49、medium 55.0%・$2.16、high 57.7%・$4.82 で、どの段でも Fable 5.1 より 4.7〜7.0 点低い[^56-deepresearch]。Opus 5.6 と Sonnet 5.6 をこの評価で測った数は、同じ手引きに無い。
- Opus 5.6 は、検索や文書のツールが有ると、要るより多く読むことがある[^56-opus-reads]。Sonnet 5.6 は、1 つの問いに検索を何度も重ねることがあり、逆に答えが見つけにくいと早く止めることもある（前者には effort を下げる、後者には上げる、と手引きは書く）[^56-sonnet-search]。
- 検索なしで答える事実性の試験（AA-Omniscience v1.1。max）で、正答率と、正答できなかった問い（回答を控えた問いも含む）のうち誤答した割合は、Opus が 5.5 の 66%・50% から 5.6 の 76%・31%、Sonnet が 51%・43% から 72%・35% になった[^56-omni]。下の「5.5 世代」の純スコアとは数え方が違う。

### 業務の流れ

- AutomationBench 1.5（業務アプリをまたぐ仕事を 5 回走らせ、5 回とも通った割合。max）は、5.5 から 5.6 で Opus が 27% から 63%、Sonnet が 35% から 50% に上がった。版が違うので、下の「5.5 世代」に在る AutomationBench の点とは比べない[^56-automation]。
- 法律の仕事（Harvey LAB 2.0。max）は、Opus 5.6 が Elo 2219 で 1 回 $53.46、Opus 5.5 が 2031 で $24.05、Sonnet 5.6 が 2109 で $26.01、Fable 5.2 が 2132 で $64.88 である[^56-harvey]。

### コードレビュー・欠陥探し

- 脆弱性を探す製品の会社は、ソースコードを読ませて既知の脆弱性を見つけた割合が Opus 5.5 の 46% から Opus 5.6 の 75.4% に上がり、誤報も増えたと書く（段は書いていない）[^56-vuln]。
- 約 2,200 万トークンのコードに仕込んだ 130 個の欠陥を探す Anthropic の社内の評価（F1（拾った欠陥と誤報の釣り合いを取る点）と 1 回の費用）では、Fable 5.2 が low 0.866・$357、medium 0.877・$378、high 0.909・$563、Opus 5.5 が low 0.489・$38、medium 0.827・$200、high 0.850・$236、Sonnet 5.5 が high 0.760・$103、Haiku 5.5 が medium 0.577・$25 だった。Opus 5.5 の high が Sonnet 5.5 のサブエージェント（既定の effort）に分けると 0.831・$139 になる[^56-defect]。Opus 5.6 と Sonnet 5.6 の数は無い。

### 低い段で出やすい手抜き

- Sonnet 5.6 は、低い段ほど自分の仕事の確かめが減る[^56-sonnet-low]。
- Opus 5.6 は、low か medium で数だけを答えさせると、途中を飛ばして計算を間違えることがまれにある[^56-opus-low]。

### 5.6 では未測定

次は、Opus 5.6 と Sonnet 5.6 の数が見つからない所である（2026-12-22 に探した範囲）。前の世代の数は下の「5.5 では未測定」に在り、5.6 の数として読まない。

- 長い文書を読んで答える評価（AA-LCR）: 未測定。Artificial Analysis のページに 5.6 の値が無い。
- 1 タスクの時間: 未測定。Artificial Analysis は 5.6 の時間を載せていない。
- 段ごとのコードレビュー: 原典で確かめた数が無い。CodeRabbit（コードレビューの製品の会社）が 5.6 を測った記事は在るが、本文を開けなかったので数を載せない[^56-coderabbit]。
- 仕事の種類（リファクタリング・テストの生成・コードの理解など）ごとの Opus と Sonnet の差: 未測定。
- ソフトウェアの設計、指示を細かくしたときの Opus と Sonnet・段の差: 未測定。

## 5.5 世代（Opus 5.5・Sonnet 5.5・Haiku 5.5。最上位は Fable 5.1）

2026-10-19 にまとめた。原典を確かめた日は脚注ごとに書く。

### 格の順・値段・既定の effort

- 費用と能力の順は、安い方から Haiku 5.5、Sonnet 5.5、Opus 5.5、Fable 5.1（最上位）である[^order]。
- 値段（100 万トークンあたりの入力・出力）は、Fable 5.1 が $10・$50、Opus 5.5 が $4・$20、Sonnet 5.5 が $2・$10、Haiku 5.5 が $0.10・$0.50（プロンプトが 10 万トークンまで）である[^price]。文脈の長さは 4 つとも 100 万トークン、出力の上限は 12.8 万トークンである[^context]。
- 既定の effort は、Opus 5.5 と Haiku 5.5 が medium、Sonnet 5.5 と Fable 5.1 が high である[^default][^default-table]。Sonnet 5.5 は low・medium・high で thinking（答える前にモデルが考えを書き出す仕組み）を切れるが、Opus 5.5 は thinking の切り替えを受け付けない、と CodeRabbit（コードレビューの製品の会社）は書く[^thinking-toggle]。
- Anthropic は、たいていのエージェントの仕事を Opus 5.5 の medium で始め、Opus 5.5 を上の段にしても足りないときに Fable 5.1 を使うよう書く[^start]。モデルを替える前に effort を調整するほうが効くことが多いとも書く[^effort-lever]。

### 定額の契約（Pro・Max）での重さ

- Claude Code の使用量の記事は、Opus は 1 ターンあたり Sonnet の数倍、Sonnet は Haiku より多く使うと書く[^plan-weight]。ただしこの記事の使用量の表が挙げるのは Enterprise の席と API キーで、Pro と Max に当たるとは言い切れない。定額の契約の上限に対するモデルごとの具体的な倍率は、ヘルプセンターの記事に書かれていない（2026-10-16 に探した範囲）[^plan-searched]。
- effort を上げると上限に早く届く[^plan-effort]。Max では Fable を週の上限の 50% まで使える[^plan-fable]。

### エージェントのコーディング

- CursorBench 4.0（実際の Cursor の会話から取った、複数のファイルにまたがる仕事）で、Opus 5.5 は medium 52.5%、high と xhigh 56.0%、max 57.8% だった[^cursor-opus]。medium は 1 タスク約 3 ドルで、max の Fable 5.1 より上だった[^cursor-cost]。
- 同じ評価で、Sonnet 5.5 は medium 39.2%、high 47.8%、xhigh 53.1%、max 55.5% だった[^cursor-sonnet]。medium から max までの差は、Sonnet 5.5 が 16.3 点、Opus 5.5 が 5.3 点である（上の数から引いた値）。Sonnet 5.5 の 1 タスクの費用は原典に無い。
- FrontierCode（マージできる差分を書けるかの評価。範囲外の変更を減点する）では、Opus 5.5 は medium より上の段で点が下がる[^frontiercode]。
- Terminal-Bench 4.0（コマンドラインの込み入った仕事）では、既定の段の Opus 5.5 が、max の Opus 5 を約 5 分の 1 の費用で上回った[^terminal]。外部の評価機関 Artificial Analysis の測りでは、Opus 5.5 の Terminal-Bench 4.0 は low 31%・medium 53%・high 57%・max 60% である[^aa-tools]。
- 込み入ったエージェントのコーディングには Sonnet 5.5 と Opus 5.5 が向き、Haiku 5.5 は範囲の狭い仕事に向く、と Haiku 5.5 の発表記事は書く[^haiku-scope]。
- Sonnet 5.5 は、低い effort では、プロンプトが求めない限り、確かめを走らせずに変更を完了したと報告することがある、と CodeRabbit は Anthropic の手引きから書く[^sonnet-low-check]。
- 顧客が自社で測った声として、Factory は medium を既定にしてよいと思えた初めてのモデルだと書き[^factory]、Deloitte はいちばん低い段の Opus 5.5 が high の Opus 5 より多くバグを見つけたと書く[^deloitte]。

### ツール使い・業務の流れ・長い文脈

- Artificial Analysis の 10 の評価では、Opus 5.5 の low から medium への伸びが medium から high への伸びより大きい評価が 7 つだった（表の数から数えた）[^aa-step]。ただし、10 のうち SciCode・AA-Omniscience・AA-LCR の 3 つは段の差が 1〜4 点で、表の数は整数に丸めてあるので、丸める前の値なら判定が変わりうる。Zapier の AutomationBench を Artificial Analysis が走らせた AutomationBench-AA（業務アプリを REST API のツールで回す。下の、Anthropic のシステムカードが載せる AutomationBench の数とは別の測り）は low 53%・medium 61%・high 63%・max 70% である[^aa-tools]。1 タスクの費用は low $0.55・medium $1.34・high $1.82、時間は約 80 秒・200 秒・273 秒である[^aa-cost]。
- 約 10 万トークンの長い文書を読んで答える AA-LCR では、Opus 5.5 は 81%・84%・83%・85%（low・medium・high・max）で、100 問の評価なので段の差は見分けられない（問題の数からの見立てで、原典がそう書いているのではない。同じ 100 問を全部の段が解く比べなので、揺れはこの見立てより小さいこともある）[^aa-lcr]。
- Zapier が作った AutomationBench を Anthropic がシステムカードに載せた数で、Sonnet 5.5 は max 44.7%（API の既定のフォールバック〔安全の仕組みが止めた仕事を代わりのモデルで続ける仕組み〕あり）、断りで終わった仕事をフォールバックありで走らせ直した Opus 5.5 は 42.5% だった[^automation-sonnet][^fallback]。
- 電子カルテのツールを使う医療のエージェントの仕事（PhysicianBench）では、Sonnet 5.5 の low と medium は見分けられず（27.2% と 30.0%）、その上は段ごとに伸びる[^physician]。医療の質問に答えるだけの評価では、回答の長さで補正した点なら low でほぼ全部の点が出て、補正しない点は max がいちばん高い[^health-qa]。

### 調べもの・知識の仕事

- 調べものの評価（DRACO）、知識の難問の評価（HLE）、物理の問題集で、Opus 5.5 の 1 体のエージェントは、low にすると medium より 13.3 点・3.4 点・14.0 点低く、典型の仕事の時間は 84%・30%・47% 減った[^research-low]。この 3 つで Opus 5.5 の medium と high を比べた数は、調べた範囲に無い。別の評価の HLE-Diamond（検索あり）では、medium 71.4%・high 75.0% だった[^56-search]。
- 長い調べもの（DeepResearch Bench II）では、Fable 5.1 は low・medium・high でほぼ同じ点で、1 タスクの費用だけが low の $4.66 から high の $7.12 に上がった[^fable-research]。
- Haiku 5.5 は、理科の難しい選択問題の評価（GPQA Diamond）で Opus 5.5 の約 20 分の 1 の費用で、正答率 85%（Opus 5.5 は 91%）だった[^gpqa]。Haiku 5.5 を low にすると、長いエージェントのプロンプトで検索を飛ばす・早く止める・確かめを飛ばすことが増え、Anthropic は知識の仕事と長いエージェントの仕事に high を勧める[^haiku-low]。
- 検索なしで答える事実性の試験（AA-Omniscience）の純スコア（正答の割合から誤答の割合を引いた値で、答えを控えると 0 点）は、Opus 5.5 が 0.58[^fact-opus]、Sonnet 5.5 が 0.35[^fact-sonnet]、Haiku 5.5 が 0.12[^fact-haiku] である。

### コードレビュー

- CodeRabbit の難しい既知の欠陥 13 件で、Opus 5.5 は 8〜10 件を、Sonnet 5.5 は 6 件を見つけ、精度（出した指摘のうち、判定役が当たりとした割合）も Opus 5.5 が上だった[^cr-catch]。Opus 5.5 の数は CodeRabbit が同じ 13 件を 9 月に測った物で、8〜10 件は記事の表の 2 つの設定（「Standard」が 8 件、「Max」が 10 件。何の設定かは記事に説明が無い）の幅である[^cr-opus-sep]。13 件は向きを見るには足り、決めるには足りないと記事は書く[^cr-small]。Sonnet 5.5（thinking あり）の 1 回のレビューの費用は約 $0.47 で、Opus 5.5 の費用は記事に無い[^cr-cost]。
- Sonnet 5.5 で thinking をありにすると、なしより費用が約 15% 増え、見つけた件が 1 つ増えた[^cr-thinking]。
- CodeRabbit は、易しいレビューと中くらいのレビューを Sonnet 5.5 に移していると書く[^cr-move]。

### 要約・分類・サブエージェント

- Haiku 5.5 の発表記事は、Opus 5.5 と Sonnet 5.5 のコーディングのサブエージェントとして組むとよいと書く[^haiku-sub]。API の文書は、分類・抽出・振り分けのような量が多く待ち時間に敏感な仕事を挙げる[^price-haiku]。
- 安いモデルが回して難所だけ上のモデルに聞く形（advisor）の計測では、Haiku 5.5 と Sonnet 5.5 は Opus 5.5 の advisor に 198 問のどれでも聞かなかった[^advisor]。

### 間違えたときの見分け

- 文脈が揃っていて真面目に試しても間違えたなら上の格のモデルを、ファイルを飛ばす・テストを走らせないなど手を抜いて間違えたなら上の effort を、と Anthropic は書く[^wrong]。決まりきった仕事（正確に言い表せる編集、機械的な変更）には小さいモデルを選ぶ、とも書く[^routine]。

## 5.5 では未測定（前の世代ではこうだった）

次は、5.5 世代で測った数が見つからない所である。前の世代の数は、5.5 の数として読まない。

- 仕事の種類ごとの Opus と Sonnet の差: 5.5 では未測定。Zhou ほかの論文「Agent-as-a-Router」の表（コーディングの仕事を種類に分けて 8 つのモデルを測った物。下の数は、何手も要るエージェントの仕事を除く 9 の種類〔コードの生成・補完・リファクタリングなど〕で、1 問に 1 回答えた点）では、Opus 4.6 と Sonnet 4.6 は、リファクタリング・バグの修正・多言語・理解・テストの生成で差が小さく（0.015 以下）、補完とデータサイエンスで大きかった[^task-type]。このうちリファクタリング・理解・テストの生成の 3 つは、コードを動かして採らず、代わりの指標に LLM の採点を足して測る[^task-judge]。計画やファイルの行き来を何手も要するエージェントの仕事では、解いた率が Opus 4.6 57.14%、Sonnet 4.6 49.11% だった[^task-ood]。
- ソフトウェアの設計: どの世代でも、モデルの段ごとに測った数は見当たらない（2026-10-19 に探した範囲）。
- レビューで Opus から Sonnet に替えた差: 5.5 は CodeRabbit の 13 件だけ（上の「コードレビュー」）。Opus 5 と Sonnet 5 では、CRBugBench（Microsoft と Microsoft Research の論文の測りで、人が確かめて直したバグを入れた PR をレビューのエージェントに見せ、上位の指摘で拾えた割合を数える）の上位 5 件の指摘で拾えた割合が、マージ前に見つかったバグで Opus 5 79.6%・Sonnet 5 64.7%、マージ後に見つかったバグで 64.2%・45.2% だった[^crb-table]。指摘の並びのいちばん上の 1 件だけで数えると、マージ前は 48.3% と 47.8% でほぼ並び、マージ後は 36.2% と 30.6% である[^crb-table]。HarnessEval（Dave Sifry が個人で測って公開した、AI のコードレビューの設定の比べ。テストで確かめたバグ 147 件で採点する）では、3 段の effort の平均で拾ったバグが、1 つのプロンプトで答えさせる one-shot で Opus 5 45.7 件・Sonnet 5 25 件、レビューを何段かに分けて回すオープンソースの 2 つの実行の形（ハーネス）のうち metareview で 69.3 件・40.7 件、Compound Engineering で 71.7 件・17.3 件だった[^he-mean]。
- レビューの effort を high から medium に下げた差: 5.5 では未測定。8 つのモデルを測った HarnessEval は、同じモデル・同じ実行の形の high と medium を 22 組比べ（22 の内訳は原典に無い）、17 組で見分けられなかった[^review-effort]。high が F1（拾ったバグと誤報の釣り合いを取る点）を有意に上げたのは 4 組、有意に下げたのは 1 組である[^review-effort-sig]。Claude の Opus 5 と Sonnet 5 では、ハーネスの実行の 4 組は見分けられず、one-shot の 2 組は high が有意に上だった（F1 で Opus 5 が +0.237、Sonnet 5 が +0.089。Sonnet 5 の metareview の +0.09 は区間が 0 をまたぐ別の組）[^review-effort-claude]。
- 指示を細かくしたときの Opus と Sonnet・effort の段: どの世代でも、比べた数は無い（2026-10-19 に探した範囲）。
- 調べていない所: モデルごとの出力の速さ、Fable 5.1 の API での提供条件。

## 書き足し方

- 新しいモデルが出たら、その世代の見出しをいちばん上の世代の見出しの上に足し、数を測り直した原典から書く。前の世代の段の勧めは持ち越さない[^sweep]。
- 新しい世代で測った数が出た項目は、「未測定」の項から外す。前の世代の見出しは、新しい世代の数が揃うまで残す。
- キャッシュの読みの値段の倍率（https://platform.claude.com/docs/en/about-claude/pricing ）を `dispatch/claudex_price.py` の表に足し、rent-or-buy の `bin/rent-or-buy snapshot` で部品の値段表の写しを取り直す。
- 数を足すときは、脚注に原典の URL・確かめた日・原文の一句を書く。重み付け（どれを採るか）は書かない。

## 出典

脚注の形は「原典の URL（確かめた日）"原文の一句"」。

[^56-price]: https://platform.claude.com/docs/en/models/overview （2026-12-22）の表の行（Fable 5.2・Opus 5.6・Sonnet 5.6・Haiku 5.5 の順）"Pricing $8 / input MTok $40 / output MTok $4 / input MTok $20 / output MTok $2 / input MTok $10 / output MTok From $0.10 / input MTok From $0.50 / output MTok" "Default effort high medium medium medium" "Context window 1M tokens 1M tokens 1M tokens 1M tokens" "Max output 128K tokens 128K tokens 128K tokens 128K tokens"。Haiku の値上がりの線は https://platform.claude.com/docs/en/about-claude/pricing （2026-12-22）"a request whose prompt is over 100,000 tokens pays higher prices"
[^56-same-price]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"Both models are priced the same as their predecessors"
[^56-sonnet-default]: https://platform.claude.com/docs/en/models/sonnet-5-6/migration-guide （2026-12-22）"The default effort also drops from high to medium ."
[^56-cc-default]: https://code.claude.com/docs/en/model-config （2026-12-22）"`medium`: Fable 5.2, Opus 5.5 and later, Sonnet 5.5 and later, and Haiku 5.5"
[^56-aa-sonnet]: https://artificialanalysis.ai/models/claude-sonnet-5-6 （2026-12-22）"Default effort high"
[^56-recalibrate]: https://platform.claude.com/docs/en/build-with-claude/effort （2026-12-22）"A level doesn’t produce the same amount of thinking as on Claude Opus 5.5." "The levels’ calibration is different from Claude Sonnet 5.5’s."
[^56-thinking]: https://support.claude.com/en/articles/8664678 （2026-12-22）"On Fable 5.2, Fable 5.1, Opus 5.6, Opus 5.5, and Sonnet 5.6, thinking is always on at every effort level, including on the Claude API."
[^56-start]: https://platform.claude.com/docs/en/models/overview （2026-12-22）"start with Claude Opus 5.6 for most workloads. Use Claude Fable 5.2 for demanding reasoning and long-horizon agentic work, or when your evals on Claude Opus 5.6 at higher effort still fall short."
[^56-sonnet-max]: https://platform.claude.com/docs/en/build-with-claude/effort （2026-12-22）"If medium isn’t enough, try high and xhigh before max , which can use many more tokens for no gain."、Opus 5.6 は同じページの "Start with medium , the default. Set it explicitly, and then test other levels on your own tasks."
[^56-sonnet-cost]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"it pulls more tools into its context and costs around 10% more at default levels in Claude Code."
[^56-plan-fable]: https://support.claude.com/en/articles/15424964 （2026-12-22）"You can use up to 50% of your weekly usage limits on Fable models at no extra cost. They draw from your plan's regular weekly usage limits and use them faster than other Claude models." "Pro plans and standard seats on Team plans: Fable models aren’t included in your plan's usage limits."
[^56-plan-searched]: 開いた記事は https://support.claude.com/en/articles/14552983 、 https://support.claude.com/en/articles/15424964 、 https://support.claude.com/en/articles/8664678 の 3 本（2026-12-22）。倍率が無いことの確かめなので、原文の一句は無い
[^56-cursor]: https://cursor.com/evals （2026-12-22）の CursorBench 4.1 の表の行（例 "Opus 5.6 Low 58.9 % $ 2.27"）。注は "Avg cost / task is computed by applying each model's published per-million-token pricing (input, cache read, cache write, and output) to the tokens it used on each task. Results are subject to variance; small differences in scores may not be statistically meaningful."、版の違いは "CursorBench 4.1 Modified instruction following problems. Increased agent time limit."
[^56-aa-index]: 点は https://artificialanalysis.ai/models/claude-opus-5-6 （2026-12-22）"Claude Opus 5.6 scores 65 (max), 62 (xhigh), 61 (high), 59 (medium), and 59 (low) on the Artificial Analysis Intelligence Index." と、同じ形のほかの 5 つのモデルのページ（URL の末尾を claude-sonnet-5-6・claude-fable-5-2・claude-haiku-5-5・claude-opus-5-5・claude-sonnet-5-5 に替えた物）の同じ文。費用は、同じページのグラフの元データ（ページに埋まった JSON の intelligenceIndexCostPerTask）を小数 2 桁に丸めた値で、原文の一句は無い。一部は https://artificialanalysis.ai/articles/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"Opus 5.6 (low) scores 4 points ahead of Opus 5.5 (max) at ~12% of its Cost per Task ($1.42 vs $12.22)" などの本文の額と合う
[^56-aa-v51]: https://artificialanalysis.ai/articles/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）の末尾の記事の一覧 "Scores across models are ~3 points lower on average, but the top three models keep their order. December 18, 2026"
[^56-aa-time]: https://artificialanalysis.ai/models/claude-fable-5-2 （2026-12-22）"Claude Fable 5.2 takes 51.1 minutes (max), 30.1 minutes (xhigh), 18.5 minutes (high), 8.5 minutes (medium), and 7.0 minutes (low) per Intelligence Index task" と、claude-haiku-5-5・claude-opus-5-5・claude-sonnet-5-5 のページの同じ文。5.6 の 2 つのページは "N/A Time per Intelligence Index task (minutes)"
[^56-aa-evals]: https://artificialanalysis.ai/models/claude-opus-5-6 、 https://artificialanalysis.ai/models/claude-sonnet-5-6 、 https://artificialanalysis.ai/models/claude-opus-5-5 、 https://artificialanalysis.ai/models/claude-sonnet-5-5 （2026-12-22）のグラフの元データ（ページに埋まった JSON の gdpval・briefcaseBreakdown・gdpPdfAllPass・terminalBench41・frontiercode20）を丸めた値。max の値は本文にも在る（Opus 5.6 は "GDPval-AA v2.1 (1766)" "AA-Briefcase v1.1 (1758)" "GDP.pdf v1.1 (42.0%)" "FrontierCode-AA 2.0 (50.9%)" "Terminal-Bench 4.1 (73.2%)"、Opus 5.5 は "GDPval-AA v2.1 (1866)" "AA-Briefcase v1.1 (1789)" "Terminal-Bench 4.1 (59.1%)"）。ほかの段の値には原文の一句が無い
[^56-physician]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）"Opus 5.6 passed 57.8% of attempts, 11.0 points below Opus 5.5 and 7.6 below Fable 5.2. Sonnet 5.6 passed 53.9%, 14.9 points below Opus 5.5 and 9.6 below Sonnet 5.5." "the new models were more likely than Opus 5.5 to recommend or defer an order (such as a test or prescription) instead of placing it."
[^56-terminal]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）"For comparison, Opus 5.5 scored 69.2% on this benchmark, Sonnet 5.5 scored 68.8%, and Fable 5.2 scored 68.0%." "the standard error is ±1.7 percentage points for Opus 5.6 and ±1.8 points for Sonnet 5.6."
[^56-program]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）"Opus 5.6 scored 78.6%, compared with 91.2% for Opus 5.5" "When the harness also showed the number of context tokens remaining after each step, Opus 5.6 scored 95.4%, compared with 91.1% for Opus 5.5" "Sonnet 5.6 scored 80.5% and ran out of context before submitting on 60% of tasks. When the harness also showed the number of context tokens remaining after each step, it scored 92.6%."
[^56-frontier]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）"Across the five effort levels, Opus 5.6 scored between 55.7% and 57.6%" "Opus 5.6’s average cost per task ranged from $1.28 at Low effort to $12.68 at Max." "Across the five effort levels, Sonnet 5.6 scored between 42.1% (Low) and 52.1% (Xhigh)." "Sonnet 5.6’s average cost per task ranged from $0.48 at Low effort to $3.79 at Max."、実行の形は "Claude models were run in Claude Code" "Scores on this version are therefore not comparable with those on FrontierCode 1.1"
[^56-frontier-medium]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"At Medium effort, Opus 5.6 scores 56% to Opus 5.5’s 31% at a lower cost per rollout. Sonnet 5.6 scores 47% to Sonnet 5.5’s 15% but at a higher cost ($0.59 vs. $0.37)"
[^56-factory]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"On a mix of code fixes and regression tests, medium got about as much done as high, wrapped up faster, and used ~45% fewer output tokens per run."
[^56-search]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）の 234 ページの図 8.11.2.A（WANDR）と 232 ページの図 8.11.1.A（HLE-Diamond, with tools）の数値ラベル。図の値で、原文の一句は max の "At Max effort, Opus 5.6 scored 90.2% with tools and 78.5% without, and Sonnet 5.6 scored 84.3% with tools and 69.3% without" だけ
[^56-deepresearch]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-12-22）"DeepResearch Bench II 7 Claude Fable 5.2 low Rubric score 54.5% $1.49 USD" "medium Rubric score 55.0% $2.16 USD" "high (default on the Messages API) Rubric score 57.7% $4.82 USD" "Against Claude Fable 5.1, it cost 20% to 61% less at each effort level and scored 4.7 to 7.0 points lower."
[^56-opus-reads]: https://platform.claude.com/docs/en/models/opus-5-6/whats-new-opus-5-6 （2026-12-22）"With search or document tools, Claude Opus 5.6 might read more than Claude Opus 5.5, and sometimes more than the task needs."
[^56-sonnet-search]: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6 （2026-12-22）"Claude Sonnet 5.6 sometimes makes many search and fetch calls to answer one question" "When an answer is hard to find, the model can instead stop searching too early. Raise the effort level for those tasks."
[^56-omni]: https://artificialanalysis.ai/articles/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"Opus 5.6 (max) has a hallucination rate of 31%, down 19 points from Opus 5.5 (max, 50%). Sonnet 5.6 (max) scores 35%, down 8 points from Sonnet 5.5 (max, 43%). Accuracy also rises, to 76% for Opus 5.6 (up 10 points from Opus 5.5) and 72% for Sonnet 5.6 (up 21 points from Sonnet 5.5)"
[^56-automation]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）"At Max effort, Opus 5.6 scored 63% and Sonnet 5.6 scored 50%." "Each task is run five times, and the score, pass^5, is the percentage of tasks passed on all five."、5.5 の値は表 8.1.A の AutomationBench の行 "63 50 27 35 45 45 – 71 52"（Opus 5.6・Sonnet 5.6・Opus 5.5・Sonnet 5.5 の順） "Scores are not comparable with those for AutomationBench 1.0.6 in our earlier system cards."
[^56-harvey]: https://assets.claude.com/7996e9381a207d0a7254bfc3aa6d8a39cb4f5fa9.pdf （2026-12-22）の表 8.14.2.A "Claude Opus 5.6 2219 ± 22 $53.46" "Claude Fable 5.2 2132 ± 26 $64.88" "Claude Sonnet 5.6 2109 ± 23 $26.01" "Claude Opus 5.5 2031 ± 17 $24.05"
[^56-coderabbit]: https://www.coderabbit.ai/blog/claude-opus-sonnet-5-6-code-review （2026-12-22。検索の結果で記事が在ることだけを確かめた。原文の一句は無い）
[^56-vuln]: https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 （2026-12-22）"Opus 5.5 found 46% of them, and Opus 5.6 found 75.4%. It reports more false positives, but we have good verification flows for that."
[^56-defect]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-12-22）"Claude Haiku 5.5 alone: 0.577 (0.550 to 0.606), $25 USD. Claude Sonnet 5.5 alone: 0.760 (0.669 to 0.788), $103 USD. Claude Opus 5.5 alone at low : 0.489 (0.437 to 0.551), $38 USD; at medium : 0.827 (0.797 to 0.850), $200 USD; at high : 0.850 (0.829 to 0.876), $236 USD." "Claude Fable 5.2 alone at low : 0.866 (0.852 to 0.884), $357 USD; at medium : 0.877 (0.863 to 0.884), $378 USD; at high : 0.909 (0.896 to 0.925), $563 USD. Claude Opus 5.5 with Claude Sonnet 5.5 subagents: 0.831 (0.814 to 0.850), $139 USD"。分けたときの段は同じページの "With subagents, Claude Fable 5.2, Claude Fable 5.1, or Claude Opus 5.5 ran at high as the orchestrator" "one predefined agent as the subagent, at its model’s default effort"、社内の評価であることは "Anthropic-internal, for work larger than one context window"
[^56-sonnet-low]: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6 （2026-12-22）"Lower levels use fewer tokens, but the model also checks its work less."
[^56-opus-low]: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6 （2026-12-22）"When you ask for only a number at low or medium effort, Claude Opus 5.6 occasionally skips steps and miscalculates."
[^effort]: https://claude.com/blog/claude-model-and-effort-level-in-claude-code （2026-10-13）"Effort level controls how much work Claude does on your request overall."
[^sweep]: https://platform.claude.com/docs/en/build-with-claude/effort （2026-10-13）"Run an effort sweep on your own evals rather than carrying settings over from an earlier model"
[^order]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"From lowest to highest cost and capability, the current models are Claude Haiku 5.5, Claude Sonnet 5.5, Claude Opus 5.5, and Claude Fable 5.1 (the frontier model)"
[^price-haiku]: https://platform.claude.com/docs/en/about-claude/models/overview （2026-10-13）"Claude Haiku 5.5 For high-volume, latency-sensitive tasks such as classification, extraction, and routing"
[^price]: https://platform.claude.com/docs/en/about-claude/pricing （2026-10-13）"Claude Fable 5.1 For demanding reasoning and long-horizon agentic work $10 / MTok $50 / MTok" "Claude Opus 5.5 For long-running agentic coding and knowledge work $4 / MTok $20 / MTok" "Claude Sonnet 5.5 The best combination of speed and intelligence $2 / MTok $10 / MTok" "Claude Haiku 5.5 ... $0.10 / MTok for prompts up to 100,000 tokens $0.50 / MTok"
[^context]: https://platform.claude.com/docs/en/about-claude/models/overview （2026-10-13）"Context window 1M tokens 1M tokens 1M tokens 1M tokens" "Max output 128K tokens 128K tokens 128K tokens 128K tokens"
[^default-table]: https://platform.claude.com/docs/en/about-claude/models/overview （2026-10-13）の表の行（Fable 5.1・Opus 5.5・Sonnet 5.5・Haiku 5.5 の順）"Default effort high medium high medium"
[^default]: https://platform.claude.com/docs/en/build-with-claude/effort （2026-10-13）"Claude Opus 5.5 and Claude Haiku 5.5 default to medium."
[^thinking-toggle]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17。元の URL が取得の時に応えなかったので、Wayback Machine の保存 https://web.archive.org/web/20261014230630/https://www.coderabbit.ai/blog/sonnet-5-5-model-review から読んだ。以下の CodeRabbit の脚注も同じ）"Unlike Opus 5.5, which rejects explicit thinking toggles, Sonnet 5.5 allows thinking off at low, medium, and high effort"
[^start]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"For most agent workloads, start with Claude Opus 5.5 at its default effort ( medium ), and use Claude Fable 5.1 for demanding reasoning and long-horizon agentic work, or when your evals on Claude Opus 5.5 at higher effort still fall short."
[^effort-lever]: https://platform.claude.com/docs/en/about-claude/models/choosing-a-model （2026-10-13）"Tuning effort is often a better lever than switching models."
[^plan-weight]: https://support.claude.com/en/articles/14552983 （2026-10-16）"Opus costs several times more per turn than Sonnet, and Sonnet more than Haiku."
[^plan-effort]: https://support.claude.com/en/articles/8664678 （2026-10-16）"Higher effort means more thorough responses, but they take longer and use more tokens, so you'll reach your usage limits faster."
[^plan-searched]: 探した記事は https://support.claude.com/en/articles/11647753 、 https://support.claude.com/en/articles/11145838 、 https://support.claude.com/en/articles/11049741 、 https://support.claude.com/en/articles/15424964 、 https://support.claude.com/en/articles/14552983 、 https://support.claude.com/en/articles/8664678 、 https://support.claude.com/en/articles/12429409 、 https://support.claude.com/en/articles/9797557 の 8 本（2026-10-16）。本文を "times"・"ratio"・"faster"・"more of your"・"Haiku"・"token" で探した。倍率が無いことの確かめなので、原文の一句は無い
[^plan-fable]: https://support.claude.com/en/articles/15424964 （2026-10-16）"You can use up to 50% of your weekly usage limits on Fable models at no extra cost."
[^cursor-opus]: https://www-cdn.anthropic.com/fc1b44717c85dc068bc6ba5024219938094694bd/Claude%20Opus%205.5%20System%20Card.pdf （2026-10-18）"Opus 5.5 scored 57.8% on CursorBench at max effort, 56.0% at xhigh and high, and 52.5% at medium."
[^cursor-cost]: https://www-cdn.anthropic.com/fc1b44717c85dc068bc6ba5024219938094694bd/Claude%20Opus%205.5%20System%20Card.pdf （2026-10-18）"At medium effort it scores 52.5% for about $3 per task, still above Claude Fable 5.1 at max effort"
[^cursor-sonnet]: https://www-cdn.anthropic.com/870c8f525702625d2c62fc6dd04c857e3250bec1/Claude%20Sonnet%205.5%20System%20Card.pdf （2026-10-18）"Sonnet 5.5 scored 55.5% on CursorBench at max effort, 53.1% at xhigh, 47.8% at high, and 39.2% at medium."
[^frontiercode]: https://www-cdn.anthropic.com/fc1b44717c85dc068bc6ba5024219938094694bd/Claude%20Opus%205.5%20System%20Card.pdf （2026-10-18）"There is a decline in model performance on FrontierCode (Main and Extended) above medium effort. The evaluation is designed around writing mergeable code diffs without requiring human edits, so its grading penalizes out-of-scope changes that may be unnecessary"
[^terminal]: https://www.anthropic.com/news/claude-opus-5-5 （2026-10-18）"Opus 5.5 at default effort beats Opus 5 at max effort for about a fifth of the cost."
[^aa-step]: https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-low-vs-claude-opus-5-5-medium と https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-medium-vs-claude-opus-5-5-high （2026-10-18）の表を並べて数えた。low と medium の表 "Intelligence Index 42 51 AA-Briefcase v1.1 1280 1625 GDPval-AA v2.1 1235 1584 AutomationBench-AA 53% 61% Terminal-Bench 4.0 31% 53% SciCode 59% 59% Humanity's Last Exam 48% 55% GDP.pdf 26% 26% CritPt 18% 28% AA-Omniscience 39 40 AA-LCR v1.1 81% 84%"、medium と high の表 "Intelligence Index 51 54 AA-Briefcase v1.1 1625 1686 GDPval-AA v2.1 1584 1704 AutomationBench-AA 61% 63% Terminal-Bench 4.0 53% 57% SciCode 59% 60% Humanity's Last Exam 55% 56% GDP.pdf 26% 29% CritPt 28% 31% AA-Omniscience 40 41 AA-LCR v1.1 84% 83%"。数え方は、総合点（Intelligence Index）を除く 10 の評価で、隣の段の値を引いた差を比べた。low→medium が大きいのは AA-Briefcase・GDPval-AA・AutomationBench-AA・Terminal-Bench 4.0・Humanity's Last Exam・CritPt・AA-LCR の 7 つ、小さいのは SciCode と GDP.pdf の 2 つ、同じは AA-Omniscience の 1 つ
[^aa-tools]: https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-low-vs-claude-opus-5-5-medium と https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-high-vs-claude-opus-5-5 （2026-10-18）"AutomationBench-AA 53% 61% ... Terminal-Bench 4.0 31% 53%"（low・medium）、"AutomationBench-AA 63% 70% Terminal-Bench 4.0 57% 60%"（high・max）。AutomationBench-AA の中身は https://artificialanalysis.ai/methodology/intelligence-benchmarking （2026-10-18）"AutomationBench-AA is Artificial Analysis' run of Zapier's AutomationBench. It tests whether models can complete realistic SaaS workflows that span multiple simulated business apps, using REST APIs as the tool interface."
[^aa-cost]: https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-low-vs-claude-opus-5-5-medium と https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-medium-vs-claude-opus-5-5-high （2026-10-18）"Cost per Task $0.55 $1.34" "Time per Task 79.81s 200.44s"（low・medium）、"Cost per Task $1.34 $1.82" "Time per Task 200.44s 273.24s"（medium・high）
[^aa-lcr]: https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-low-vs-claude-opus-5-5-medium と https://artificialanalysis.ai/models/comparisons/claude-opus-5-5-high-vs-claude-opus-5-5 （2026-10-18）"AA-LCR v1.1 81% 84%"（low・medium）、"AA-LCR v1.1 83% 85%"（high・max）。問題の数は https://artificialanalysis.ai/methodology/intelligence-benchmarking （2026-10-18）"100 hard text-based questions spanning 7 categories of documents"
[^haiku-scope]: https://www.anthropic.com/claude-haiku-5-5 （2026-10-13）"Sonnet 5.5 and Opus 5.5 remain better choices for complex agentic coding tasks like those measured by Terminal-Bench 4.0. By contrast, Haiku 5.5 is best suited to more narrowly scoped tasks"
[^sonnet-low-check]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"at low effort it can report a code change as done without running a check unless the prompt asks for one."
[^factory]: https://www.anthropic.com/news/claude-opus-5-5 （2026-10-18）"Claude Opus 5.5 is the first model we'd default to at medium effort."
[^deloitte]: https://www.anthropic.com/news/claude-opus-5-5 （2026-10-18）"Even at its lowest effort setting, Claude Opus 5.5 caught 72% of known bugs in our code reviews to Opus 5's 56% at high effort"
[^automation-sonnet]: https://www-cdn.anthropic.com/870c8f525702625d2c62fc6dd04c857e3250bec1/Claude%20Sonnet%205.5%20System%20Card.pdf （2026-10-18）"At max effort, Sonnet 5.5 scored 44.7%, with the API's default fallbacks enabled. Claude Opus 5.5 scored 42.5% after the tasks that had ended in a refusal were re-run with default fallbacks enabled"
[^fallback]: https://www.anthropic.com/news/claude-opus-5-5 （2026-10-18）"These runs were performed without fallback models, so safeguard interventions were considered failures"
[^physician]: https://www-cdn.anthropic.com/870c8f525702625d2c62fc6dd04c857e3250bec1/Claude%20Sonnet%205.5%20System%20Card.pdf （2026-10-18）"low and medium effort are not distinguishable (27.2% and 30.0%), and every step above that is a gain"
[^health-qa]: https://www-cdn.anthropic.com/870c8f525702625d2c62fc6dd04c857e3250bec1/Claude%20Sonnet%205.5%20System%20Card.pdf （2026-10-18）"For current public question-answering benchmarks in health, low effort already gives nearly all of the length-adjusted score, and the raw score is highest at max effort"
[^research-low]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"At low effort, the single agent scored 13.3 points lower on DRACO, 3.4 on HLE, and 14.0 on the physics set than at medium, and the typical task took 84%, 30%, and 47% less time."
[^fable-research]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"Claude Fable 5.1 scored nearly the same at low, medium, and high while the cost per task rose from $4.66 USD to $7.12 USD"
[^gpqa]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"at about a twentieth of Claude Opus 5.5's cost per question, with 85% accuracy compared with 91% for Opus 5.5 run the same way."
[^haiku-low]: https://platform.claude.com/docs/en/build-with-claude/effort （2026-10-13）"In long agent prompts, the model is more likely to skip a search, stop early, or skip a check at low. Use high for knowledge work, longer agent tasks, and strict instruction following."
[^fact-opus]: https://www-cdn.anthropic.com/fc1b44717c85dc068bc6ba5024219938094694bd/Claude%20Opus%205.5%20System%20Card.pdf （2026-10-13）"Claude Opus 5.5 received a net score of 0.58"、純スコアの定義は "Net score is the fraction of correct responses minus the fraction of incorrect responses on AA-Omniscience. Abstentions receive a score of zero."
[^fact-sonnet]: https://www-cdn.anthropic.com/870c8f525702625d2c62fc6dd04c857e3250bec1/Claude%20Sonnet%205.5%20System%20Card.pdf （2026-10-13）"Claude Sonnet 5.5 received a net score of 0.35"
[^fact-haiku]: https://www-cdn.anthropic.com/e1080d6bf5ae2018ea3c2f414064be03232f5be5/Claude%20Haiku%205.5%20System%20Card.pdf （2026-10-13）"Claude Haiku 5.5 received a net score of 0.12"
[^cr-catch]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"Opus 5.5 caught 8 to 10 issues where Sonnet 5.5 caught 6, at higher precision."、精度の定義は "Actionable precision is passing actionable comments divided by all actionable comments."
[^cr-opus-sep]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"Opus 5.5 figures are from our September evaluation of the same cases."。8 件と 10 件は Figure 1 の表の「Opus 5.5 Standard」8/13 と「Opus 5.5 Max」10/13（表の値で、原文の一句は無い）
[^cr-small]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"Thirteen cases is enough to see direction, not to settle a decision."
[^cr-thinking]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"Thinking on added about 15% to the bill over thinking off and bought one more catch and a little more precision."
[^cr-cost]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）の Figure 3。Signal の 13 回で Sonnet 5.5 の thinking ありが計 $6.16（1 回あたり約 $0.47）。図の値で、原文の一句は無い
[^cr-move]: https://www.coderabbit.ai/blog/sonnet-5-5-model-review （2026-10-17）"We are moving simple and moderate reviews over now, and more in the coming weeks."
[^haiku-sub]: https://www.anthropic.com/claude-haiku-5-5 （2026-10-13）"It pairs well with Opus 5.5 and Sonnet 5.5 as a subagent on coding work."
[^advisor]: https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence （2026-10-13）"Claude Haiku 5.5 and Claude Sonnet 5.5 called the Opus 5.5 advisor on none of the 198 questions"
[^wrong]: https://claude.com/blog/claude-model-and-effort-level-in-claude-code （2026-10-13）"If Claude has all the pertinent context, clearly tried, and still got it wrong, that's a signal to pick a more capable model."
[^routine]: https://claude.com/blog/claude-model-and-effort-level-in-claude-code （2026-10-13）"Pick a smaller model when the work is routine. For example, edits you can describe precisely, mechanical changes, or questions about code that's already in context."
[^task-type]: https://arxiv.org/html/2606.22902v3 （2026-10-19）の付録の表 9（分布の内の試験の組 2,919 件）の行。列は順にコードの生成・アルゴリズムの設計・バグの修正・補完・リファクタリング・データサイエンス・多言語・コードの理解・テストの生成・平均 "Claude Opus 4.6 .337 .275 .722 .837 .612 .109 .432 .190 .388 .438" と "Claude Sonnet 4.6 .311 .296 .707 .729 .600 .035 .431 .177 .391 .413"
[^task-judge]: https://arxiv.org/html/2606.22902v3 （2026-10-19）"Seven dimensions use execution-based scoring (pass@1 in sandboxed environments) for evaluations, while three dimensions use proxy metrics supplemented by LLM-as-Judge."、表 1 の行 "Code Refactoring Improve code quality Bugs2Fix, CanItEdit Proxy+"。3 つの次元の名（リファクタリング・コードの理解・テストの生成）は表 1 の採点の列から読んだ物で、原文の一句はリファクタリングの行だけ引く
[^task-ood]: https://arxiv.org/html/2606.22902v3 （2026-10-19）表 14 "Claude Opus 4.6 57.14 79.46 19.0 $89.28 Claude Sonnet 4.6 49.11 68.75 16.4 $77.23"
[^review-effort]: https://dsifry.github.io/harnesseval/ （2026-10-17）"When a confidence interval includes zero, this sample cannot tell high and medium apart. That happened in 17 of 22 comparisons."、8 つのモデルは "Eight models each reviewed the same pull requests three ways"
[^review-effort-sig]: https://dsifry.github.io/harnesseval/ （2026-10-17）"The dot is the change in F1, a score that balances bugs found against false alarms." "High effort significantly improved F1 in four comparisons and significantly reduced it in one."
[^review-effort-claude]: https://dsifry.github.io/harnesseval/ （2026-10-17）頁の末尾の比べの行 "cost: 1.3 d: 0.237 fw: one-shot hi: 0.389 label: Opus 5 · one-shot lo: 0.083"、本文 "The largest F1 gain was Opus 5 as a one-shot prompt (+0.24, interval +0.08 to +0.39)." "For example, Sonnet 5 running metareview shows a gain of +0.09, but its interval goes from −0.07 to +0.26."。Sonnet 5 の one-shot の +0.089（区間 +0.011〜+0.175）と、Opus 5 のハーネスの 2 組（+0.008・+0.004）、Sonnet 5 の Compound Engineering（−0.082）は、同じ頁の末尾の比べの行の値（原文の一句は無い）
[^crb-table]: https://arxiv.org/html/2610.13668v1 （2026-10-17）表 1。列の並び "Run Track Recall Review Tokens Cost Latency @1 @3 @5 @10 Count Words In Cache Out ($) (min) (K) (M) (M) (K)"、行 "claude-opus-5 Cmt. 48.3 71.2 79.6 86.0 5.76 1.08 2.43 2.34 34.3 2.55 8.6 Fix 36.2 55.4 64.2 68.6 6.78 1.28 3.37 3.27 43.9 3.38 11.1" と "claude-sonnet-5 Cmt. 47.8 62.5 64.7 65.7 2.65 0.69 3.26 3.18 35.1 1.18 9.1 Fix 30.6 43.2 45.2 45.6 3.04 0.80 4.56 4.46 45.9 1.60 11.7"。Cmt. はマージの前にレビューの指摘で見つかったバグ、Fix はマージの後に直しの PR で見つかったバグの組
[^he-mean]: https://dsifry.github.io/harnesseval/ （2026-10-17）"Each row is a model; marks show the mean across the three effort levels, out of 147 verified bugs." と頁の末尾の Sonnet 5 の行 "ce: 17.3 model: Sonnet 5 mrv: 40.7 oneshot: 25"。Opus 5 の行は同じ所の値で oneshot 45.7・ce 71.7・mrv 69.3（ce は Compound Engineering、mrv は metareview）
