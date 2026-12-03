---
source_sha256: 577d58eab8e6ace56d725c73dd26a5c9cb549d4bf290beff7fe4748c9d346c8f
about: dig-lines（/attention:check-world が、今の head の /attention:my-turn-deep の記録が無いときに起動する、依頼の行を作る Workflow の script）の段「依頼の行」の目。PR が作る仕組みと、それが補う前提を 1 件ずつ返す（重い版の構造の段 attention/prompts/W1_PROMPT.md の 2 と 7 と同じ文で、構造の図・標準などは取らない）。返った仕組みが dig-world の依頼の行になる。実行時に script が {{files}} に PR の会話と差分のファイルの置き場と、読むだけの決まり（script の FILES）を埋める。出力の schema（mechanisms の各要素は mechanism・premise、noParts・noPartsReason）は script が Workflow に渡すので、文には載らない。
---
{{files}}

差分のファイルの全部と、その周りのコードを読む。

1. mechanisms: この PR が作る仕組みの 1 つずつを 1 文で、それが補う前提（それが無いと何が壊れるか: 人の手・よそで守る約束・外のツールの振る舞い）と一緒に。「X を作る。Y が Z を持たないので要る」の形。PR が足す検査と試験の仕組みも全部入れる。仕組みは mechanism に、前提は premise に入れる。
2. noParts: 仕組みを言えない（版の番号を上げるだけなど）なら true にし、noPartsReason を書く。そのとき mechanisms は空でよい。そうでなければ false にし、noPartsReason は空にする。
