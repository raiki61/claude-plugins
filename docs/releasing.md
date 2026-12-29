# 版を出す手順

このリポジトリ（marketplace）で plugin の版を出すときの段を書く。配る plugin の全部（`.claude-plugin/marketplace.json` の `plugins[]` に並ぶ全部）に同じ段が当たる。保守する人向けの文書で、利用者が読む物ではない。いつ出すか（頻度）は [ADR 0022](adr/0022-release-often.md) に在る。

## 平易版（3 行）

- plugin は版の番号を持たない。版は Claude Code が commit の SHA の頭 12 字で決めるので、main に入った commit がそのまま新しい版になる（[ADR 0078](adr/0078-plugin-version-is-commit-sha.md)）。版を上げる commit は作らない。
- 出荷は works-dispatch の `--land`（部署のブランチを main に入れるコマンド）での main への push で終わる。`--land` は、push の前には CI を待たない（持ち主の方針 2026-10-16。会社の形 `.claude/company.toml` の `[land]` のコメント）。push の後に続けて main の CI の決着まで待ち（「main に入れる」の手順 3）、入れた部署はその緑を見てから結果報告する（[ADR 0080](adr/0080-deliver-after-main-ci-green.md)）。git の tag は作らない（持ち主の決め 2026-09-29「タグはつくりません」）。
- 変更の記録は commit の本文が正本で、plugin は `CHANGELOG.md` を持たない（[ADR 0079](adr/0079-no-changelog-commit-messages-are-the-record.md)）。利用者に効く違いは commit の本文に書く。

## 置き場

どの plugin の置き場も、`.claude-plugin/marketplace.json` の `plugins[]` の `source` が指す plugin のルートから決まる（一覧の正本はこの 1 か所で、ここに plugin ごとの表は写さない）。どの plugin も自分のフォルダをルートに持ち、リポジトリのルートを `source` にしない（ルートを配ると、キャッシュに写るのがリポジトリの木の全部になる。`tests/run.sh` が赤にする）。

- plugin の版: 書かない。`<根>/.claude-plugin/plugin.json` にも、marketplace.json の `plugins[]` の項目にも `metadata` にも `version` を置かない。この 3 か所のどこにも無いとき、Claude Code は版を commit の SHA の頭 12 字にし、利用者のローカルの置き場のフォルダ（`~/.claude/plugins/cache/<marketplace>/<plugin>/<版>/`）の名前も同じ 12 字にする（[公式の文書「How Claude Code computes the version」](https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version)）。`version` を書くと、その値を変えない限り更新が届かなくなるので、`tests/run.sh` が赤にする。
- 変更の記録: 置かない。commit の本文が正本（[ADR 0079](adr/0079-no-changelog-commit-messages-are-the-record.md)）。

## 作業ブランチで

- 利用者に効く違い（足した口・変えた動き・直した不具合）は、commit の本文に書く。1 行目に何を変えたかを短く書き、空けた行の後に、変えた訳と利用者に効く違いを書く（[git の文書「git-commit」の DISCUSSION](https://git-scm.com/docs/git-commit#_discussion)）。
- 1 行目の型は [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/#summary) の意味で付ける。`feat` は足した口、`fix` は直した不具合で、どちらも本文に利用者に効く違いを書く。利用者に効かない後追い（同じブランチで見直しの指摘を直しただけなど）は `feat`・`fix` にせず、`refactor`・`docs` などにする。
- 軽い検査（`scripts/light-check.sh`。`--land` のゲートと main への push の前のフックが回す）は、main に入れる前の commit のうち 1 行目が `feat` か `fix` で本文の無い物を止める（`scripts/commit-body.sh` が gitlint の規則 B6 body-is-missing を回す。設定はルートの `.gitlint`）。
- `CHANGELOG.md` は作らない・書かない（[ADR 0079](adr/0079-no-changelog-commit-messages-are-the-record.md)）。同じ事を commit の本文と 2 か所に書かないため。過去の記録は git の履歴に在る（`git log -- '<根>/CHANGELOG.md'`）。

## main に入れる

部署はブランチを出し、`--land <部署の名前>` を打つ。`--land` は会社の形（`.claude/company.toml`）の `[land]` に従って、次をする（`gate = "check"` のとき。順の全部は `works-dispatch/docs/land.md`、使い方は `works-dispatch/skills/dispatch/SKILL.md` の「本流に入れる: `--land 部署`」）。

1. 一時の場所（ブランチに乗らない git worktree）で、部署のブランチの先頭に対して `[land]` の `check` のコマンド（ゲート）を回す。試験は回さない（[ADR 0077](adr/0077-tests-run-only-in-ci.md)）。
2. ゲートが緑なら、main をブランチの先頭へ fast-forward して push する。push の前には CI を待たない。
3. 入った後、`--land` が続けて `python3 tests/ci-wait.py`（会社の形の `[land]` の `verify`）を回し、main の CI が緑か赤かが決まるまで待つ。緑なら `--land` は 0 で終わるので、結果報告する。赤の原因が今の push と決まれば、`--land` が入れた commit を戻し（[ADR 0081](adr/0081-land-reverts-its-own-red.md)）、部署は直して入れ直す。原因が決まらない赤と、ほかの部署とまとめて入れたか `--land` を打ち直した回の赤は戻さないので、`--land` の出力に出る「次の手」に従う（`tests/ci-wait.py` が、部署が自分で戻して直すか、点検（CI とルートの `tests/` を受け持つ部署）に渡すかを示す。分け方は ADR 0080 の決定 3）。どの run で決めるかは [ADR 0080](adr/0080-deliver-after-main-ci-green.md) の決定 1、赤のときに誰が直すかは決定 3。

main に入った commit の SHA が新しい版になり、自動の更新を有効にした利用者の環境には次の起動か `/plugin marketplace update` で届く（[公式の文書「Release a new version」](https://code.claude.com/docs/en/plugins/host-marketplace#release-a-new-version)）。plugin のフォルダの外だけを変えた commit でも、版の字（main の SHA）は変わる。

## tag を作らない理由と、依存の版の範囲

- `dependencies` に版の範囲（`version`）を書かない。版の番号が無いので、どの範囲にも当たらない。Claude Code の文書は、範囲に合う git の tag から入れると書くが、相対パスの plugin（このリポジトリの全部）で範囲に合う tag が無いときは、marketplace の今の写しを使う。Claude Code は読み込むとき、その写しの版が `dependencies` に書かれた範囲に入るかを確かめ、外れていれば依存する側を無効のままにする。このリポジトリは範囲を書かないので、この確かめには掛からない（[公式の文書](https://code.claude.com/docs/en/plugins/dependencies)）。依存は名前とマーケットだけで書き、main の今の版で解決する。
- graphloops が convergence-loops の下限を `dependencies` に書いていたが、2026-12-06 にプラグインごと消した。
- [ADR 0066](adr/0066-release-tags-and-changelog.md) は tag の名前の形（`<plugin の名前>--v<版>`）と付ける commit を決めたが、tag は 1 つも作っていない（2026-10-15 に `git ls-remote --tags origin` で 0 件）。その決めは [ADR 0073](adr/0073-land-bumps-and-no-tags.md) が置き換えた。ADR 0066 と 0073 の変更の記録（`CHANGELOG.md`）の決めは、[ADR 0079](adr/0079-no-changelog-commit-messages-are-the-record.md) が引き継いで置き換えた（CHANGELOG を消し、commit の本文に一本化した）。
