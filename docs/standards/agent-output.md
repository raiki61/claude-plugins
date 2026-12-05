# エージェントが読む出力の標準（量に上限・切ったら残りの在り処・止めたら次の手・毎回足す文は短く）

スクリプト・フック・ツールが出す文のうち、Claude Code の会話（エージェント）が読む物を、どれだけの量と形で出すか。
読むのは、プラグインのスクリプト（スキルが打たせるコマンド）とフックを書く・直す各担当。新しく書く物は今日からこの標準に合わせ、今ある物は [README](README.md) の台帳の 9 回目のタスクで各担当が直す（works-dispatch の分は同じ所に見送りの訳を書いた）。
今壊れている物は無い。下の「なぜ要るか」の例は、どれも量が増えたときや稀な失敗の時に、会話を無駄に食う・次の手が分からなくなる余地。

対象は [README](README.md) の「対象」の 5 つのプラグイン（attention・convergence-loops・gates・tiers・works-dispatch）と、ルートの `scripts/`。
機械（プログラム）が読む値の形は[機械が読む値の受け渡しの標準](machine-readable-values.md)が決める。この標準は、会話が読む文の量と中身を決める。

## なぜ要るか

会話に入った文は、会話が続く間、毎回のタスクで読み直される（[Best practices](https://code.claude.com/docs/en/best-practices)「Every request sends the whole conversation」）。文脈が長くなるほど、中の情報を正確に思い出す力が落ちる（[Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)「as the number of tokens in the context window increases, the model’s ability to accurately recall information from that context decreases」）。
Anthropic は、エージェントのツールの出力に、絞り込み・範囲・切り詰めと妥当な既定値を持たせ、切るときは次の手を添え、失敗は直し方の分かる文で返すよう勧める（[Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents)「implementing some combination of pagination, range selection, filtering, and/or truncation with sensible default parameter values」「If you choose to truncate responses, be sure to steer agents with helpful instructions」「clearly communicate specific and actionable improvements, rather than opaque error codes or tracebacks」）。

例（2026-12-05 に読み取り専用のサブエージェントが探し、標準の担当が実物を開いて確かめた物）:

- gates の初見読みのゲートは、投稿を止める訳を `detail[:1500]` で切る。行の途中で切れ、何件を落としたかも、残りをどこで読めるかも言わない。
- convergence-loops の `review-record.py` は、周ごとに全部の周の指摘の傾向（`history`）を上限なしで出す。周と指摘が増えるほど、毎周読む量が増える。

もう同じ形の物（手本）:

- attention の `--out`（`attention/scripts/lib/outfile.py`）: 長い出力をファイルに書き、会話にはパスと、行番号つきのセクションの目次だけを返す。
- graphloops の盤面の要約: 行を 80 で切り、`…残り N 件` と書く（graphloops は 2026-12-06 にプラグインごと消した。同じ形が works の写し `works/.shared/core/graphloops/engine/render.py` に残る）。
- works-dispatch の `--deliver` などの「止めた: 何が（どう直す）」の形と、tiers の点検（足りない物・入れ方・打ち直すコマンド）。
- works-dispatch の役の文（`role_hook.py`）: 替わったときだけ足し、上限を超えたら置き場のファイルを読むよう頭に書く。

## 決まり

1. **会話が読む出力には、量の上限と既定の絞り込みを持たせる。** 件数が増えうる一覧（PR・ファイル・周・指摘・ログの行）は、既定で件数か行数を絞り、全部が要るときの旗（`--full`・`--limit` など）か置き場のファイルを用意する。長い資料はファイルに書き、会話にはパスと件数と目次を返す（上の attention の `--out` の形）。Claude Code はツールの答えを既定で 25,000 トークンで切る（[Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents)「For Claude Code, we restrict tool responses to 25,000 tokens by default」）が、それに頼らず、出す側で絞る。
2. **切ったら、何件を切ったかと、残りの在り処を書く。** 「ほか N 件（`--full` で全部）」「残り N 件は `<ファイル>`」の形。行や項目の途中で切らず、項目の切れ目で切る。黙って `[:N]` で切らない。
3. **止めた・失敗したときは、何が止まったかと次の手を書く。** 次の手は、直して打ち直すコマンド・読むファイル・人に知らせるかのどれか。想定の外の例外で止まるときも、打ち直してよいか、止まって人に知らせるか、記録（ログや traceback を残した場所）がどこかを書く。traceback や型の名前だけを返さない。
4. **フックが毎回足す文（`additionalContext`・止める訳・Stop の差し戻し）は、その時に要る物だけにする。** 同じ知らせは、会話に 1 回か、中身が替わったときだけ足す。2 回目からの差し戻しは、何をすれば済むかの 1 行に縮めてよい。持ち主だけが見ればよい知らせは `systemMessage`（画面に出る文。会話のモデルには渡らない）に出す（[Hooks reference](https://code.claude.com/docs/en/hooks)）。長い説明は、スキルの本文か別ファイルに置き、足す文からは名前で指す（[スキルの書き方の標準](skill-authoring.md)の 3 段の読み込みと同じ考え）。

## 守らせ方

書いた人と見直しの目が見る。機械の検査は置かない（上限の要る一覧かどうかは、コードの形からは決まらない）。
