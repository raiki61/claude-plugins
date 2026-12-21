# 0026. 実行の核を LangGraph に載せ替える

- 状態: 置き換え（0027 に）
- 日付: 2026-09-25
- 決めた人: 人（いったん決め、同じ日に取り下げて保留にした）
- 実装: 当たらない（置き換え済み）

## 文脈

- 止まっても気づかない・部品化・再開・観測の困りごとに、既製の実行の基盤を使う案を検討した。

## 決定

（取り下げ済み）実行の核を LangGraph（Python 版）に載せ替える。

## 比べた案

作業メモに記載なし。

## 理由

止まらない実行・部品化・再開・期限・観測を既製品に任せられると見た。

## 結果

- 同じ日の見積もりで取り下げ、保留にした: engine のうち LangGraph が肩代わりするのは約 11% で、同じ意味を書き直す層が要り、差し引きで行数が増える見込みだった。止まっても気づかない問題の大半は、役を子プロセスとして直接待つ形で今の engine のまま直る。
- 保留の間の方針（人が承認）は「載せ替える寄り（見立て 6〜7 割）。手順 1〜3a の後、1 ブロックの試作を今の engine と LangGraph の両方で作り、保守性で比べて決める」だった（[計画文書の手順 3c](https://github.com/raiki61/claude-plugins/blob/d91b016af/docs/graphloops-rearchitecture.md#手順-3c-実行の核の決め直し保留中)）。
- その後の比べ（試作 3 回と事故の棚卸し）で、今の engine を続けると決めた（[0027](0027-keep-own-engine.md)）。

## 見直す条件

作業メモに記載なし。

## 出どころ

- リポジトリの中（正本）: [計画文書の 6 章の 2](https://github.com/raiki61/claude-plugins/blob/d91b016af/docs/graphloops-rearchitecture.md#6-人が決めること)・[計画文書の手順 3c](https://github.com/raiki61/claude-plugins/blob/d91b016af/docs/graphloops-rearchitecture.md#手順-3c-実行の核の決め直し保留中)。
- 記録した時点の出どころ（リポジトリの外の作業メモ。消えうる）: `HANDOFF-log-20260925.md` の「決まりごと」（以前の記述）。
