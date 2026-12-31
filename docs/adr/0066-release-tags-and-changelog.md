# 0066. 版ごとに plugin の tag と変更の記録を残す

- 状態: 置き換え（0073 に）
- 日付: 2026-09-27
- 決めた人: 判定役（review-graph の判定から入る run の 1 周目）。marketplace の版に tag を付けないことは判定役の推し。tag の名前の形は、tag を前提に入れる別の作業が形を名指ししていないことを、人の側が確かめた
- 実装: 当たらない（置き換え済み）
- 広げた日: 2026-09-27。graphloops だけだった記録・tag の一覧・見出しの検査を、配る全部の plugin に広げた（review-graph の判定から入る run の 1 周目。人の依頼「他のリリース物もある」）

## 文脈

- 版の tag が 1 本も無く、変更の記録も無かった。版は「fix か feat の 1 commit と版上げの 1 commit」で main に入り、版の中身は commit の本文にしか残らなかった。
- engine は版の番号を報告の頭と intake の記録に刻むが、利用者の手元（プラグインのキャッシュ）には git の履歴が無く、版の番号から中身へ辿れない。
- Claude Code の固定の口（marketplace の ref・plugin の source の ref）と依存の版の範囲の解決は、名前の付いた ref を前提にする。tag を前提に入れる別の作業も現れた。
- [0022](0022-release-often.md) で版を 1 日 1 回ほどの速さで出すので、版と中身の対応が無い害が速く積もる。

## 決定

- 変更の記録は Keep a Changelog 1.1.0 の形で、各 plugin の根（`.claude-plugin/marketplace.json` の `plugins[].source` が指す置き場）の `CHANGELOG.md` に置く。プラグインのキャッシュに入るのは source の木だけなので、そこに置く。source が `./` の convergence-loops は、リポジトリのルートの `CHANGELOG.md` になる。
- tag の名前は Claude Code の公式の形 `<plugin の名前>--v<版>`（graphloops なら `graphloops--v<版>`）。付ける commit は main に入った版上げの commit で、その commit の plugin.json の版と tag の名前の版が一致すること。
- marketplace の版（`metadata.version`）には tag を付けない。
- 版上げの commit で変更の記録の見出しを足し、`tests/run.sh` が marketplace.json の一覧に在る全部の plugin について、今の版の見出しの在ることを確かめる。
- tag を作って push するのは人。手順の正本は [docs/releasing.md](../releasing.md)。

## 比べた案

- commit の件名で代える（捨てた案）: 利用者のキャッシュには git の履歴が無い。main の履歴には試用の枝の commit も混じり、版の区切りが件名から機械で出ない。
- GitHub Releases の本文で代える（捨てた案）: 外への書き込みで、プラグインのキャッシュに入らない。社内の git や共有フォルダで配る道では読めない。
- 変更の記録を生成の道具（git-cliff・release-please・changesets）で作る（捨てた案）: 新しい依存になり、日本語の本文から起こす目的に届かない。
- marketplace の版にも tag を付ける（今は採らない）: catalog は plugin の tag で固定できる。後から足すのは既存を壊さない追加だが、一度配った tag を消すと利用者が壊れるので、付けない方を既定にした。
- 変更の記録の各版に、marketplace の版・版上げの commit の id・tag の名前の行を書く（捨てた案）: 版上げの commit は自分の id を自分の中に書けない。作業枝の commit は main に入るときに作り直される。marketplace の版は版上げの commit が持ち、tag の名前は版から導ける。

## 理由

世の中の解が揃っていた。変更の記録は Keep a Changelog、1 つのリポジトリで複数の plugin を配るときの tag の形は Claude Code の公式の形で、形を選び直す岐路が無かった。記録を手順に書くだけでは次の版上げで書き忘れるので、版の見出しの在ることだけは検査で縛る。

## 結果

- 利用者は手元の版の番号から、変更の記録の同じ見出しへ辿れる。tag が付けば、版を名指しして入れられる。
- 版を上げる人には、同じ commit で変更の記録の見出しを足す義務が立つ。
- 過去の版に付ける tag（人が付ける）。main（010b8c4 まで）の first-parent の履歴で、plugin.json の version が変わった commit を台本で引いた。各 commit の plugin.json の name と version が tag の名前と一致することを確かめてある。1 つの commit が複数の plugin の版を上げた所は、同じ commit に plugin ごとの tag を付ける。
- convergence-loops の 0.1.0〜0.7.2 の 9 版は、その commit の plugin.json の name が review-loops（0.8.0 で convergence-loops に改名）なので、`convergence-loops--v` の tag を付けない。公式の解決は marketplace の plugin の名前の tag を版の範囲で引くので、付けると名前の違う plugin の中身が convergence-loops として入りうる。記録（ルートの CHANGELOG.md）には版を残す。gates の前身の coldread（coldread 0.1.0）にも tag を付けない。
- 版の番号は飛ぶことがある（convergence-loops の 0.39.0 は main に無い）。表に無い版に tag を付けない。

  convergence-loops（51 版。新しい順）:

  | tag | commit |
  |---|---|
  | convergence-loops--v0.41.0 | db1695f |
  | convergence-loops--v0.40.0 | 5374b54 |
  | convergence-loops--v0.38.0 | 7ce8967 |
  | convergence-loops--v0.37.0 | 2ffac1d |
  | convergence-loops--v0.36.2 | 883b98f |
  | convergence-loops--v0.36.1 | 580c219 |
  | convergence-loops--v0.36.0 | 8d0f15c |
  | convergence-loops--v0.35.1 | 67da176 |
  | convergence-loops--v0.35.0 | c26c455 |
  | convergence-loops--v0.34.1 | d6ee417 |
  | convergence-loops--v0.34.0 | 6266638 |
  | convergence-loops--v0.33.3 | 938c385 |
  | convergence-loops--v0.33.2 | cfb1cbd |
  | convergence-loops--v0.33.1 | f688dfd |
  | convergence-loops--v0.33.0 | 6b3df08 |
  | convergence-loops--v0.32.0 | 502a993 |
  | convergence-loops--v0.31.1 | 88777fd |
  | convergence-loops--v0.31.0 | b653564 |
  | convergence-loops--v0.30.1 | 397b9ef |
  | convergence-loops--v0.30.0 | 4fbd387 |
  | convergence-loops--v0.29.0 | afafd98 |
  | convergence-loops--v0.28.0 | 6ea0de7 |
  | convergence-loops--v0.27.0 | 56169e2 |
  | convergence-loops--v0.26.0 | 91808df |
  | convergence-loops--v0.25.1 | 8e7fd4e |
  | convergence-loops--v0.25.0 | 1016a1f |
  | convergence-loops--v0.24.0 | bea3caf |
  | convergence-loops--v0.23.0 | 735168e |
  | convergence-loops--v0.22.0 | a0f51b2 |
  | convergence-loops--v0.21.0 | c8e3a1c |
  | convergence-loops--v0.20.1 | 326368c |
  | convergence-loops--v0.20.0 | 413070e |
  | convergence-loops--v0.19.0 | 237deff |
  | convergence-loops--v0.18.1 | ba9cd00 |
  | convergence-loops--v0.18.0 | 8fe2a68 |
  | convergence-loops--v0.17.1 | 78c2273 |
  | convergence-loops--v0.17.0 | c5ab0df |
  | convergence-loops--v0.16.1 | 3df33c4 |
  | convergence-loops--v0.16.0 | 3186cfa |
  | convergence-loops--v0.15.2 | 0b8734c |
  | convergence-loops--v0.15.1 | 2251044 |
  | convergence-loops--v0.15.0 | aa61030 |
  | convergence-loops--v0.14.0 | 59e3bc8 |
  | convergence-loops--v0.13.0 | d18c602 |
  | convergence-loops--v0.12.0 | 09a2ccc |
  | convergence-loops--v0.11.0 | 3aa99c7 |
  | convergence-loops--v0.10.0 | 3700dea |
  | convergence-loops--v0.9.0 | 532894c |
  | convergence-loops--v0.8.2 | 472682f |
  | convergence-loops--v0.8.1 | 287969e |
  | convergence-loops--v0.8.0 | 8d39616 |

  gates（21 版。新しい順）:

  | tag | commit |
  |---|---|
  | gates--v0.11.3 | 6381f28 |
  | gates--v0.11.2 | 30084ea |
  | gates--v0.11.1 | c6b9bad |
  | gates--v0.11.0 | 7ce8967 |
  | gates--v0.10.1 | a7a7800 |
  | gates--v0.10.0 | a9c74a1 |
  | gates--v0.9.0 | 95bc614 |
  | gates--v0.8.0 | 3ccde43 |
  | gates--v0.7.0 | d7cd314 |
  | gates--v0.6.0 | a9c45be |
  | gates--v0.5.1 | 07a8984 |
  | gates--v0.5.0 | 27e0315 |
  | gates--v0.4.0 | 261d7f4 |
  | gates--v0.3.2 | 72c2177 |
  | gates--v0.3.1 | 24c017b |
  | gates--v0.3.0 | 32d04fb |
  | gates--v0.2.2 | 5f94bd9 |
  | gates--v0.2.1 | 0891bae |
  | gates--v0.2.0 | 71097d4 |
  | gates--v0.1.1 | c4f0eff |
  | gates--v0.1.0 | fa0c63a |

  coldwrite（4 版。新しい順）:

  | tag | commit |
  |---|---|
  | coldwrite--v0.1.3 | 60cb072 |
  | coldwrite--v0.1.2 | 2aecebb |
  | coldwrite--v0.1.1 | f555fca |
  | coldwrite--v0.1.0 | f4078c7 |

  attention（39 版。新しい順）:

  | tag | commit |
  |---|---|
  | attention--v0.25.1 | c6b9bad |
  | attention--v0.25.0 | 407dfe7 |
  | attention--v0.24.1 | fbf9c0a |
  | attention--v0.24.0 | 837c6c6 |
  | attention--v0.23.0 | ebd6ffc |
  | attention--v0.22.3 | 46fb00e |
  | attention--v0.22.2 | 9993e74 |
  | attention--v0.22.1 | cba92dc |
  | attention--v0.22.0 | 8718eb6 |
  | attention--v0.21.0 | e00b418 |
  | attention--v0.20.0 | 8ff7270 |
  | attention--v0.19.0 | 0d88b24 |
  | attention--v0.18.1 | 6628945 |
  | attention--v0.18.0 | 9191386 |
  | attention--v0.17.0 | eeed9a7 |
  | attention--v0.16.0 | 9283979 |
  | attention--v0.15.0 | fcdde67 |
  | attention--v0.14.1 | 729d48d |
  | attention--v0.14.0 | ccd91ae |
  | attention--v0.13.0 | 97d2a9b |
  | attention--v0.12.0 | d966b9b |
  | attention--v0.11.0 | f57756e |
  | attention--v0.10.1 | 91a1182 |
  | attention--v0.10.0 | ebde554 |
  | attention--v0.9.0 | 4cf75b6 |
  | attention--v0.8.0 | 4a30936 |
  | attention--v0.7.1 | b840ca1 |
  | attention--v0.7.0 | 6dc33ab |
  | attention--v0.6.0 | 1017287 |
  | attention--v0.5.2 | 2795465 |
  | attention--v0.5.1 | 8973233 |
  | attention--v0.5.0 | 1174dbe |
  | attention--v0.4.0 | addd2d1 |
  | attention--v0.3.3 | 2f0a5e3 |
  | attention--v0.3.2 | 58ee591 |
  | attention--v0.3.1 | d1fc41e |
  | attention--v0.3.0 | 0f9c842 |
  | attention--v0.2.0 | 55b92c6 |
  | attention--v0.1.0 | ef7db38 |

  graphloops（41 版。新しい順）:

  | tag | commit |
  |---|---|
  | graphloops--v0.21.5 | 2b412cc |
  | graphloops--v0.21.4 | 96cacb1 |
  | graphloops--v0.21.3 | cae40be |
  | graphloops--v0.21.2 | c10b7dc |
  | graphloops--v0.21.1 | 010b8c4 |
  | graphloops--v0.21.0 | f1ae926 |
  | graphloops--v0.20.3 | bc2e9d4 |
  | graphloops--v0.20.2 | 16af41a |
  | graphloops--v0.20.1 | 8fc8a1e |
  | graphloops--v0.20.0 | c684545 |
  | graphloops--v0.19.0 | d683314 |
  | graphloops--v0.18.0 | 5374b54 |
  | graphloops--v0.15.0 | 8439513 |
  | graphloops--v0.14.1 | c6b9bad |
  | graphloops--v0.14.0 | 8c13e67 |
  | graphloops--v0.13.1 | ae045d0 |
  | graphloops--v0.13.0 | dbd4bbd |
  | graphloops--v0.12.0 | 38e6199 |
  | graphloops--v0.11.0 | 08224e2 |
  | graphloops--v0.10.0 | c069650 |
  | graphloops--v0.9.3 | 70d0884 |
  | graphloops--v0.9.2 | 62482a8 |
  | graphloops--v0.9.1 | ec5db12 |
  | graphloops--v0.9.0 | eb40194 |
  | graphloops--v0.8.1 | 71f7c80 |
  | graphloops--v0.8.0 | 7ce8967 |
  | graphloops--v0.6.0 | 2ffac1d |
  | graphloops--v0.5.1 | 580c219 |
  | graphloops--v0.5.0 | 8d0f15c |
  | graphloops--v0.4.5 | 67da176 |
  | graphloops--v0.4.4 | cc52018 |
  | graphloops--v0.4.3 | 9c2dfd7 |
  | graphloops--v0.4.2 | 769655a |
  | graphloops--v0.4.1 | c26c455 |
  | graphloops--v0.4.0 | 6266638 |
  | graphloops--v0.3.3 | 938c385 |
  | graphloops--v0.3.2 | cfb1cbd |
  | graphloops--v0.3.1 | f688dfd |
  | graphloops--v0.3.0 | a88aaf9 |
  | graphloops--v0.2.0 | 6b3df08 |
  | graphloops--v0.1.0 | 502a993 |

- 今の版の tag: graphloops--v0.24.0（この行を書き換えた版上げの commit に付ける。1 つ前の版は graphloops--v0.23.0（b820f3a）、その前は graphloops--v0.22.0（666ecc6）で、graphloops の表の先頭の graphloops--v0.21.5 はさらに前の版）・convergence-loops--v0.41.0（上の表の先頭の行）と、gates--v0.11.4・coldwrite--v0.1.4・attention--v0.25.2。後の 3 本は、この行を足した版上げの commit（main の db1695f の次の commit）に付ける。gates・coldwrite・attention の表の先頭の行（gates--v0.11.3・coldwrite--v0.1.3・attention--v0.25.1）は 1 つ前の版で、今の版ではない。

## 見直す条件

- Claude Code の公式の tag の形が変わったとき。
- marketplace の版を名指しして入れる利用者が現れたとき（marketplace の tag を足す）。

## 出どころ

- 手順の正本: [docs/releasing.md](../releasing.md)。
- 公式の文書: https://code.claude.com/docs/en/plugins/dependencies（Create a release tag）・https://keepachangelog.com/en/1.1.0/
