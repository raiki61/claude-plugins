# 0055. 知らない鍵は起動では拒まず知らせ、静的検査と CI では落とす

- 状態: 廃止（2026-12-22。決めの対象だった graphloops を 2026-12-06 に消した）
- 日付: 2026-09-26
- 決めた人: 回す側の答え（関所、00:15・03:30）
- 実装: 0.21.0 に入った

## 文脈

- graph に宣言の無い `--input` の鍵（`gating=merge` のような綴り）を init で拒むかが問いになった。
- graph の静的検査（graphcheck）が節の知らない鍵を NG にする案が出た。

## 決定

- graph に宣言の無い `--input` の鍵は、init で拒まず「効かない」と知らせる（stderr・返りの notes・盤面の notes）。
- 節の知らない鍵は、init では警告、graphcheck 単体と CI では NG。

## 比べた案

- init で拒む。

## 理由

今通っている呼び出しを壊さない・外から持ち込んだ graph の起動を止めない（上位互換）。

## 結果

- R2 の指摘: 知らせるだけだと、無人の run では誰も読まない。

## 見直す条件

作業メモに記載なし。

## 出どころ

- リポジトリの中: 未宣言の --input を知らせる形は 0.21.0（82deb2e）。[手順書の「変異の検算を合流でまとめる」](https://github.com/raiki61/claude-plugins/blob/58c6d08b/graphloops/skills/review-graph/references/flows.md#変異の検算を合流でまとめる選んだときだけ)。
- 記録した時点の出どころ（リポジトリの外の作業メモ。消えうる）: `MORNING.md` の 00:15・03:30・05:40、`merge-request.md` の gates の残り。
