---
name: check
description: プラグインが要る外のツール（Claude Code・gh・herdr とアカウントの起動コマンド・Archon）が、この PC にそろっているかを段ごとに点検し、足りない物と入れ方を出す。人が /tiers:check で打つ。何も入れない。
disable-model-invocation: true
---

# 要るツールの段ごとの点検

このスキルを使うときは、下の「走らせ方」のとおり `tiers --tier <段>` を走らせ、足りない物があれば「足りない物があったとき」のとおり持ち主に入れ方を見せて止まる。

段は、プラグインが要る外のツールの組を、少ない方から並べた段階。上の段は下の段を含む（例: 段 2 を点検すると、段 0・1 のツールも点検する）。

- 段 0: Claude Code だけ（入っているか、ログイン済みか）
- 段 1: gh（GitHub の CLI。入っているか、ログイン済みか）
- 段 2: herdr（端末の画面を作業ごとの作業場とペインに分け、その中の Claude Code の会話を外から操作できるツール。入っているか、動いているか）と、アカウントの起動コマンド（Claude Code のアカウントごとに、そのアカウントで会話を起動するコマンド。既定は `claude` だけ。シェルで見つかるか、そのアカウントでログイン済みか、そのアカウントの `settings.json` に Claude がフィードバックの下書きをためない設定 `"feedbackDrafts": "off"` と、選択肢の画面で問うツールを外す `permissions.deny` の `"AskUserQuestion"` があるか。書くのは `tiers-settings setup`）
- 段 3: Archon（YAML に書いた AI の段を順に回すツール。arsenal〔https://github.com/raiki61/arsenal 。AI のワークフローを Archon の上で動かすリポジトリ〕が使い、works-dispatch の arsenal のスキルが呼ぶ）

## 走らせ方

Bash のツールで、点検したい段を渡して走らせる（`tiers` はこのプラグインの `bin/` に在り、Claude Code が PATH に入れる）。

```bash
tiers --tier <段>
```

- 段が分からなければ、呼んだプラグインの README の「要る段」を見る。それも無ければ `--tier 3` で全部を見る。
- 段 2 で、複数のアカウントを別々のコマンド（シェルの関数など）で起動しているなら、コマンドごとに `--launcher <コマンド>` を足す。省けば `claude` だけを見る。
- アカウントごとに Claude Code の設定のフォルダを分けているなら、フォルダごとに `--config-dir <フォルダ>` を足す。入れたプラグインの控え（Claude Code が入れたプラグインの置き場を書く `plugins/installed_plugins.json`）が、消えたフォルダや前の版の印 `.orphaned_at` の付いたフォルダを指していないか（段 0）と、herdr の連携（herdr が Claude Code の設定に入れるフック。`herdr integration status` が `current` と出すか）が入っているか（段 2）を、フォルダごとに見る。段 2 では、statusLine が tiers の statusline を指すフォルダだけ、その支度（README の「Status line」）がそろっているかも見る。`feedbackDrafts` と `permissions.deny` の `AskUserQuestion` も、起動コマンドから引いたフォルダに足して、渡したフォルダごとに見る。
- 機械で読むなら `--json` を足す（形は `lib/tiers_check.py` の頭に在る）。
- 終了コードは 0 = そろっている、1 = 足りない物がある、2 = 使い方が違う。

## 足りない物があったとき

`tiers` の出力の、足りない項目ごとの「入れ方（手で）」の行と、その下の「案内:」の行（段 2 の項目にだけ出る）を、足りない項目を全部まとめてそのまま持ち主に見せて止まる。入れるコマンドやログイン（`gh auth login`）を自分で走らせない。どれも利用者の PC にツールを入れる・アカウントを結ぶ操作で、持ち主が自分で決めて打つものだから。持ち主が済ませたと言ったら、同じ `tiers --tier <段>`（足した `--launcher` と `--config-dir` も同じに）で点検し直す。まだ足りなければ、また同じように見せて止まる。
