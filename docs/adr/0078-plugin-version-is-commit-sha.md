# 0078. プラグインは版の番号を持たず、版は commit の SHA に任せる（版を上げる commit をやめる）

プラグインを直す人と部署に関わる決め。急ぎの対応は要らない。plugin.json とマーケットの一覧（`.claude-plugin/marketplace.json`）に版の番号（`version`）を書かない。版は Claude Code が commit の SHA の頭 12 字で決める。`--land`（部署のブランチを main に入れる works-dispatch のコマンド）は版を上げる commit を足さなくなった。
works だけは版の番号を残す（works は誰の受け持ちでもなく、どの部署も触らないため）。

- 状態: 採用（一部。決定 5＝CHANGELOG を残す決めは [0079](0079-no-changelog-commit-messages-are-the-record.md) が置き換えた。決定 7＝works の版の番号を残す決めは、works を 2026-12-09 に消したので効かない。ほかの決定は今も効く）
- 一部の置き換え: [0073](0073-land-bumps-and-no-tags.md) の決定のうち「版は `--land` が上げる（`[land]` の `bump = "marketplace"`）」と「`tests/run.sh` が今の版の見出しの在ることを確かめる決まり」を置き換える（後者は [0066](0066-release-tags-and-changelog.md) から 0073 が引き継いだ物）。0073 のほかの決定（手元のゲートで main に入れる・CI は入った後に回す・tag を作らない）はそのまま
- 日付: 2026-12-06
- 決めた人: 持ち主（版を上げる commit をやめる案 A と案 B のうち、案 B〔版の番号を消して commit の SHA に任せる〕を選んだ。my_notes の相談のタスク 95a51c）。直す範囲の線引き（works の版を残す・CHANGELOG を残す〔後に 0079 が置き換えた〕・試験の job の fetch-depth を残す）は、頼みを受けた仕組みの部署の推し（覆せる）
- 実装: 入った（works-dispatch の `--land` から版上げを消した。会社の形 `.claude/company.toml` の `[land]` の `bump` を消した。各 plugin.json と marketplace.json の `version` を消した。`tests/run.sh` の版の据え置きの検査 `VERSION_BUMP_OK` を消し、版の番号を書いた plugin.json を赤にする照合に替えた）

## 文脈

- 0073 から、`--land` は main に入れるたびに版を上げる commit を足していた。直近 1 か月の commit 1,128 本のうち 191 本が版上げの commit で、手で繰り返す作業（toil）に当たる（Google の SRE の「Eliminating Toil」）。
- Claude Code は、plugin.json にもマーケットの一覧の項目にも `version` が無いプラグインの版を、commit の SHA の頭 12 字で決め、置き場のフォルダの名前も同じ 12 字にする。更新は版の違いで見つけるので、commit ごとに届く（公式の「How Claude Code computes the version」と「Release a new version」）。持ち主のアカウントは、このリポジトリのマーケットを GitHub から足していて、自動の更新が効いている。
- 版の番号で中身を辿る使い方は無かった。tag は作らない（0073）ので、版の番号から git の履歴へ辿る道も元から無い。
- 前の調べ（タスク f780ae）で、使う側で壊れる所を洗った。
  - graphloops の依存の範囲（`>=0.50.0`）は SHA の版に当たらず壊れる、と出た。graphloops は 2026-12-06 にプラグインごと消したので、この形は残っていない。今の依存は名前だけで、版の範囲を書いた依存は無い。
  - 版の番号を読む所（works-dispatch の部署に渡す版・gates の初見読みのゲート・rent-or-buy の翻訳・`scripts/spread-plugins.py` の入った版の照合）は、同じブランチで直した。
  - my_notes の結果報告と頼みのゲートの版の並べ方は、my_notes の側で先に直した（my_notes の f08c0bd）。

## 決定

1. plugin.json とマーケットの一覧の項目・`metadata` に `version` を書かない。版は Claude Code が決める commit の SHA の頭 12 字。
2. `--land` は版を上げない。会社の形の `[land]` と `[land.roles.<役>]` の `bump` は外した鍵になり、書いてあれば読まずに注記を出す（works-dispatch の `known_keys.py`）。
3. 版の番号を読んでいた所は、plugin.json に `version` が無ければ、置き場のフォルダの名前（`cache/<マーケット>/<プラグイン>/<版>/` の `<版>`）を版として読む。置き場の外（clone から直に読むときなど）では `?` にする。
4. `scripts/spread-plugins.py`（入った版が main と合うかの照合）は、`version` の無いプラグインを、origin/main の SHA の頭 12 字か、そのプラグインのフォルダを最後に変えた commit の SHA の頭 12 字のどちらかと合えば通す。
5. 各プラグインの `CHANGELOG.md` は残し、変更は `## [Unreleased]` の下に足し続ける。版の見出しを切る決まりと、今の版の見出しの在ることを確かめる検査はやめる。（[0079](0079-no-changelog-commit-messages-are-the-record.md) が置き換えた。CHANGELOG は消し、変更の記録は commit の本文に一本化した。版の見出しを切らない・見出しを確かめない決めは今も効く）
6. `tests/run.sh` は、works の外の plugin.json とマーケットの一覧に `version` が書かれていたら赤にする（消した版の番号が戻らないための柵）。版の据え置きを止める検査（`VERSION_BUMP_OK`）は消した。
7. works は `version`（0.10.1）を残す。works は誰の受け持ちでもなくどの部署も触らない（ルートの `CLAUDE.md` の「試験」）ので、works の版と works の試験・出荷の決まり（`works/CLAUDE.md`）を直すかは別に決める。

## 比べた案

- **案 A: 版の番号を残し、版を上げる commit を main に入れる commit と 1 つにまとめる**（持ち主が採らなかった案）: commit の本数は減るが、版を決めて書く手間は残る。
- **案 B: 版の番号を消し、commit の SHA に任せる**（採った案）: 版を決める・書く・据え置きを見張る仕組みが全部要らなくなる。
- **`CHANGELOG.md` も消す（案 c）**（今回は採らない）: 版の見出しが無くなった後の変更の記録は、commit の本文と同じ中身を二重に書くことになる。ただ、消すかは記録の値打ちの選びで、この頼みの範囲（版を上げる commit をやめる）の外。次の候補にする。（後に [0079](0079-no-changelog-commit-messages-are-the-record.md) がこの案を採った）
- **試験の job の `fetch-depth: 0` を 1 に戻す**（今回は採らない）: 履歴を引いていた版の据え置きの検査は消えたが、深さ 1 の clone で `tests/run.sh` を回したことが無い。CI を速くする値打ちより、入った後の CI を赤にする危険を避けた。

## 理由

- 版の番号は、人が手で決めて書き、機械が据え置きを見張る、繰り返しの作業だった。版の役目（更新を見つける・置き場を分ける）は、Claude Code が commit の SHA で同じく果たす。手で回す作業を自動にするより、仕組みを替えて作業ごと要らなくする方を採った（SRE workbook の「Engineer toil out of the system」）。
- 版の番号の代わりに置き場の名前を読む形は、Claude Code が版を決めて置き場を作る決まりそのものに乗るので、版を写して持つ所が増えない。

## 結果

- 楽になる: 部署は版を考えない。`--land` が版上げの commit を足さないので、main の履歴から版上げの commit が消える。版の衝突（並んで入れた部署の版上げがぶつかる）も起きない。
- 難しくなる: 版の字（12 字の SHA）からは、新しい・古いの順が読めない。どちらが新しいかは、置き場の時刻か `installed_plugins.json` の `installPath` で見る。
- 版の番号を前提にした手順が外に残る（持ち主の dotfiles の README の、works-dispatch の置き場の「いちばん新しいフォルダ」を選ぶ手順など）。版の字が SHA になっても選べる書き方に直す。

## 見直す条件

- 版の番号で中身を辿る使い方（利用者の報告から版を特定するなど）が出たら、版の番号を戻すかを決め直す。
- Claude Code の版の決め方（SHA の頭 12 字）が変わったら、決定 3・4 を直す。

## 出どころ

- 持ち主の決め: my_notes の相談のタスク 95a51c（案 B を作る）。前の調べ: このリポジトリのタスク f780ae の結果報告。
- 原典:
  - Claude Code の公式の文書「How Claude Code computes the version」<https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version>
  - Claude Code の公式の文書「Release a new version」<https://code.claude.com/docs/en/plugins/host-marketplace#release-a-new-version>
  - Google の SRE workbook「Eliminating Toil」<https://sre.google/workbook/eliminating-toil/>
