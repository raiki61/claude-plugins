# 0009. 実行の核（engine）はループ固有の知識を持たない

- 状態: 廃止（2026-12-22。決めの対象だった graphloops を 2026-12-06 に消した）
- 日付: 2026-09-25
- 決めた人: 人（手順 F の承認 16:10 と、目標の作りの層）
- 実装: 一部（残る破れ 10 件は手順 3・H で直す）

## 文脈

- graphloops は review-loop と research-loop を載せており、ほかのループ（convergence-loops の doctor-loop・firstread-loop）も載る枠組みにしたい。
- 実測では、核がループを知っている所が 10 ある（例: `init --loop` の既定が research-loop・検証器の名付けの規則を核が持つ・next の案内が回す側を Claude Code の会話と決めている）。

## 決定

- 実行の核は、順番・並列・周回・再開・人待ちを持ち、レビューや調査の中身は持たない。ループ固有の判断は rules・graph・指示書・検証器に置く。
- 境界の破れは手順 3 と手順 H の中で直し（F2）、核とループを分けてから doctor-loop か firstread-loop を 1 つ載せて汎用さを確かめる（F3）。
- この決まりは run をまたいで効く人の方針でもある。人の方針としての正本は人が書く方針の文書（[research-graph〔graphloops プラグインの調べのループ〕の手順書の「人の方針」](https://github.com/raiki61/claude-plugins/blob/9c730dea/graphloops/skills/research-graph/references/policy.md#人の方針)）で、この ADR は決まったときの文脈と理由の記録である。食い違えば方針の文書が勝つ。

## 比べた案

作業メモに記載なし。

## 理由

目的の 1 つが、ほかのループも載る枠組みにすることだから（計画版の 1 章「目的」）。

## 結果

- 残っている破れ 10 件は、手順 3 と H の進みに合わせて直す。
- 「engine はループの中身を知らない」は今は定義で、検査ではない（[先行例の見立て](https://github.com/raiki61/claude-plugins/blob/d91b016af/docs/graphloops-prior-art.md)の白地図に挙がっている）。

## 見直す条件

作業メモに記載なし。

## 出どころ

- 記録した時点の出どころ（リポジトリの外の作業メモ。消えうる）: 計画版の 1 章「目標の作り」・3 章の手順 F、`REPLAN-0926.md` の「新しい順番」の 5、この記録の run の依頼の「人の方針」。
