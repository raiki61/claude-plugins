---
source_sha256: 22417115ac2639621b7755846290b8b9f9188825b6fc6326c06b2de669600561
about: dig-lines（/attention:check-world が、今の head の /attention:my-turn-deep の記録が無いときに起動する、依頼の行を作る Workflow の script）の段「目的と手段」の目。PR の目的と手段を返す（重い版の目的の段 attention/prompts/PURPOSE_PROMPT.md の 1・2 と同じ文で、種類の 1 文と主張は取らない）。手段の語が目的に漏れたら、script がその語を名指してもう 1 回だけ書き直させる。実行時に script が次を埋める: {{files}} は PR の会話と差分のファイルの置き場と、読むだけの決まり（script の FILES）、{{leaked}} は 1 回目の答えで目的に入っていた手段の語（1 回目は空）。出力の schema（purpose・means）は script が Workflow に渡すので、文には載らない。
---
{{files}}

PR の会話を先に読み、次に差分のファイルを読む。

1. purpose: この PR が何のためにあるかを、手段を全部抜いた 1 文で。人が欲しい結果であって、この PR がそれをどう得るかではない。差分を読む前に、PR の本文と、PR が閉じる issue から取る。
2. means: この PR が選んだ手段の 1 つずつを、PR が書いた字のまま 1 件ずつ（ツール・仕組み・ファイルの置き方・検査・名前の組み方）。字を写し、言い換えない。
上の手段の語は、purpose に入れない。
{{#if leaked}}

1 回目の答えで、手段の次の語が purpose に入っていた: {{leaked|join:", "}}。それらの語を使わずに purpose を書き直す。means は、誤りが無ければそのまま返す。
{{/if}}
