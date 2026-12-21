# 0065. engine が起こす役には利用者の CLAUDE.md・設定・フックを読ませない

- 状態: 廃止（2026-12-22。決めの対象だった graphloops を 2026-12-06 に消した）
- 日付: 2026-09-25
- 決めた人: 作業メモに記載なし（手順 1 の中で決めた）
- 実装: 0.20.0 に入った

## 文脈

- 手順 1 で、判定役などに CLAUDE.md を読ませるか（`--setting-sources`）を決めることになっていた。Agent ツールで起こした道具ゼロの初見の読み手が、利用者の CLAUDE.md の 1 項目を逐語で引用した。

## 決定

- 役は `--setting-sources ""` で起こし、利用者の CLAUDE.md・設定・プラグインのフックを読ませない。道具つきの役も同じ。

## 比べた案

作業メモに記載なし。

## 理由

- 作業メモに理由の記載なし。
- 手順書は理由を 3 つ挙げる: 役が見る物は graph が宣言した物だけにする／利用者の CLAUDE.md は回す側（run を回す会話の AI。利用者と話す側）に向けた出力の作法で、JSON だけを返す契約とぶつかる／利用者とプラグインのフックが子で発火しないので、読了の記録（どのファイルを読んだかをフックが盤面の `reads.jsonl` に書く記録）が回す側の読みだけになる（[review-graph の手順書](https://github.com/raiki61/claude-plugins/blob/58c6d08b/graphloops/skills/review-graph/SKILL.md)の engine の起こし方）。

## 結果

- 組織管理の CLAUDE.md だけは外せないので、完全な遮断とは名乗らない。

## 見直す条件

作業メモに記載なし。

## 出どころ

- リポジトリの中: 0.20.0（5dfb0bf）。[review-graph の手順書](https://github.com/raiki61/claude-plugins/blob/58c6d08b/graphloops/skills/review-graph/SKILL.md)。
- 記録した時点の出どころ（リポジトリの外の作業メモ。消えうる）: 計画版の 3 章の手順 1。
