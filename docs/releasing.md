# 版を出す手順

このリポジトリ（marketplace）で plugin の版を出すときの段を書く。配る plugin の全部（`.claude-plugin/marketplace.json` の `plugins[]` に並ぶ全部）に同じ段が当たる。保守する人向けの文書で、利用者が読む物ではない。いつ出すか（頻度）は [ADR 0022](adr/0022-release-often.md) に在る。

## 平易版（3 行）

- plugin は版の番号を持たない。版は Claude Code が commit の SHA の頭 12 字で決めるので、main に入った commit がそのまま新しい版になる（[ADR 0078](adr/0078-plugin-version-is-commit-sha.md)）。版を上げる commit は作らない。
- 出荷は works-dispatch の `--land`（部署のブランチを main に入れるコマンド）での main への push で終わる。`--land` は CI を待たない（持ち主の方針 2026-10-16。会社の形 `.claude/company.toml` の `[land]` のコメント）。CI は入った後の赤を見つける。git の tag は作らない（持ち主の決め 2026-09-29「タグはつくりません」）。
- 作業ブランチでは、利用者に効く違いをその plugin の変更の記録（`CHANGELOG.md`）の `## [Unreleased]` に書き足していく。

## 置き場

どの plugin の置き場も、`.claude-plugin/marketplace.json` の `plugins[]` の `source` が指す plugin のルートから決まる（一覧の正本はこの 1 か所で、ここに plugin ごとの表は写さない）。どの plugin も自分のフォルダをルートに持ち、リポジトリのルートを `source` にしない（ルートを配ると、キャッシュに写るのがリポジトリの木の全部になる。`tests/run.sh` が赤にする）。

- plugin の版: 書かない。`<根>/.claude-plugin/plugin.json` にも、marketplace.json の `plugins[]` の項目にも `metadata` にも `version` を置かない。この 3 か所のどこにも無いとき、Claude Code は版を commit の SHA の頭 12 字にし、利用者の手元の置き場のフォルダ（`~/.claude/plugins/cache/<marketplace>/<plugin>/<版>/`）の名前も同じ 12 字にする（[公式の文書「How Claude Code computes the version」](https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version)）。`version` を書くと、その値を変えない限り更新が届かなくなるので、`tests/run.sh` が赤にする。例外は works で、`version` を残している（誰の受け持ちでもなく、どの部署も触らないため。ADR 0078 の決定 7）。
- 変更の記録: `<根>/CHANGELOG.md`。プラグインのキャッシュに入るのはルートの下の木だけなので、ルートに置く。

## 作業ブランチで

- 利用者に効く違い（足した口・変えた動き・直した不具合）を、その plugin の `<根>/CHANGELOG.md` の `## [Unreleased]` の下のセクション（Added・Changed・Fixed など）に 1 行ずつ書き足す。1 つの変更が複数の plugin に効くなら、それぞれの記録に書く。
- commit の id と作業ブランチの名前は書かない。この記録は利用者の手元（プラグインのキャッシュ）に届き、そこには git の履歴が無い。
- 版の見出し（`## [<版>] - <YYYY-MM-DD>`）は新しく切らない。`## [Unreleased]` の下に足し続ける。前に切った版の見出しは記録として残す。

## main に入れる

部署はブランチを出し、`--land <部署の名前>` を打つ。`--land` は会社の形（`.claude/company.toml`）の `[land]` に従って、次をする（`gate = "check"` のとき。順の全部は `works-dispatch/docs/land.md`、使い方は `works-dispatch/skills/dispatch/SKILL.md` の「本流に入れる: `--land 部署`」）。

1. 一時の場所（ブランチに乗らない git worktree）で、部署のブランチの先頭に対して `[land]` の `check` のコマンド（ゲート）を回す。試験は回さない（[ADR 0077](adr/0077-tests-run-only-in-ci.md)）。
2. ゲートが緑なら、main をブランチの先頭へ fast-forward して push する。CI は待たない。

main に入った commit の SHA が新しい版になり、自動の更新を有効にした利用者の手元には次の起動か `/plugin marketplace update` で届く（[公式の文書「Release a new version」](https://code.claude.com/docs/en/plugins/host-marketplace#release-a-new-version)）。plugin のフォルダの外だけを変えた commit でも、版の字（main の SHA）は変わる。

## tag を作らない理由と、依存の版の範囲

- `dependencies` に版の範囲（`version`）を書かない。版の番号が無いので、どの範囲にも当たらない。Claude Code の文書は、範囲に合う git の tag から入れると書くが、相対パスの plugin（このリポジトリの全部）で範囲に合う tag が無いときは、marketplace の今の写しを使い、読み込むときに範囲を確かめ、外れていれば依存する側を無効のままにする（[公式の文書](https://code.claude.com/docs/en/plugins/dependencies)）。依存は名前とマーケットだけで書き、main の今の版で解決する。
- 今は、`dependencies` に版の範囲を書いているプラグインは無い（graphloops が convergence-loops の下限を書いていたが、2026-12-06 にプラグインごと消した）。
- [ADR 0066](adr/0066-release-tags-and-changelog.md) は tag の名前の形（`<plugin の名前>--v<版>`）と付ける commit を決めたが、tag は 1 つも作っていない（2026-10-15 に `git ls-remote --tags origin` で 0 件）。その決めは [ADR 0073](adr/0073-land-bumps-and-no-tags.md) が置き換えた。
