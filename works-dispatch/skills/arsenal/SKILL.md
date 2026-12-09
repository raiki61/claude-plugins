---
name: arsenal
description: arsenal（Archon の上で AI のワークフローを動かすリポジトリ）のワークフローを、会話から Claude の認証を足して動かし、結果を会話に返す。「arsenal で、この変更をレビューして」「arsenal でワークフローを回して」「ワークフロー review-change を回して」と、arsenal かそのワークフローの名前を添えて頼まれたときに使う。名前を添えないレビューの頼み（「この変更をレビューして」だけ）には使わず、Claude Code 同梱の code-review に任せる。手順の正本は arsenal の run-workflow のスキル。
---

# arsenal

arsenal（https://github.com/raiki61/arsenal ）のワークフローを、この会話から動かす。手順（ワークフローの選び方・起動・待ち方・結果の読み方）は arsenal の `skills/run-workflow/SKILL.md` が正本で、ここには書かない。ここが持つのは、その手順の起動の 1 行を、認証を足して打つ形に置き換えることだけ。

なぜ置き換えるか: Claude Code は会話の Bash の子に `CLAUDE_CODE_OAUTH_TOKEN` を渡さず、arsenal は認証を決めない。arsenal の起動スクリプトを会話から直に打つと `Credential preflight failed` で止まる。下の入口は、認証を足した子として起動スクリプトを呼ぶ。

会話から arsenal を呼ぶ入口は、このスキル 1 つにする。arsenal はプラグインとしては入れず（有効にすると、そのスキル `arsenal:run-workflow` が同じ頼みで起動し、認証を足さずに止まる道が残る）、clone を環境変数 `ARSENAL_ROOT` で指す。

## 手順

1. arsenal の置き場を出す。

   ```
   bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/arsenal.py" where
   ```

   置き場は、環境変数 `ARSENAL_ROOT` が指す arsenal の clone。無い・指した所に起動スクリプトが無いときは、出力の 1 行と次の入れ方を使う人に見せて止まる。入れる・設定するのは使う人で、代わりにしない。
   - arsenal を clone し（`git clone https://github.com/raiki61/arsenal`）、その置き場を `ARSENAL_ROOT` に書く（Claude Code の settings.json の `env` に書けば会話の Bash に届く）。
   - arsenal のプラグインを入れているなら、無効にする（`claude plugin disable arsenal@arsenal`）。
2. `<置き場>/skills/run-workflow/SKILL.md` をファイルとして読み、その手順に従う。その手順は、arsenal のプラグインの置き場を変数（名前は CLAUDE_PLUGIN_ROOT。ここに `$` と波括弧で書くと、Claude Code がこのプラグインの置き場に置き換えてしまうので、名前だけを書く）で書いている。読んだ手順の中のその変数は、次のとおり置き換えて打つ。
   - 起動スクリプト（`bun "<その変数>/engine/launch/arsenal.ts"` の形の部分）は、このプラグインの入口 `bash "${CLAUDE_PLUGIN_ROOT}/hooks/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/dispatch/arsenal.py"` に置き換える（後ろの引数はそのまま）。
   - それ以外のその変数（ワークフローの一覧・README・`install-archon.ts` など）は、1 の置き場に置き換える。

## 落とし穴

- 入口は、足した認証の段の名前を標準エラーに `arsenal: 認証の段 …` の 1 行で出す（トークンの値は出さない）。`none` のまま `Credential preflight failed` で止まったら、run-workflow のスキルの 2 のとおり出力を使う人に見せて止まる。認証の足し方の設定（`CLAUDE_TOKEN_HELPER` など）は、claude-plugins の `libs/claude-auth/README.md`（https://github.com/raiki61/claude-plugins/tree/main/libs/claude-auth ）。
- 待つ `workflow wait` は Bash のツールの時間の上限を 10 分にして打つ（run-workflow のスキルの 3）。
