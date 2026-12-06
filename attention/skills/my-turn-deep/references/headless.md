# /my-turn-deep のヘッドレスの形（`--headless` を付けて打たれたときに読む）

掘る段を、設定・フック・CLAUDE.md を読まない別の会話（`claude -p`）で回す形。本文（SKILL.md）の手順 9 の既定の形の代わりにこの起動をし、手順 15 の確かめにこのファイルの最後の項を足す。番号（6・8・9・11・15）は本文の手順の番号。台本（`my-turn-headless.py` など）は、本文の手順 6 のとおり `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/<台本>"` で打ち、`python3` に替えない。

## 起動と、終わりの知らせの読み方（手順 9）

ヘッドレスの形: 8 の args を `<recordDir>/<番号>-args.json` に書き、Bash の run_in_background で `my-turn-headless.py <その path>` を打つ（`--budget-usd` の既定は 100。`nohup` や `&` で切り離さない）。この台本が、設定・フック・CLAUDE.md・プラグインを読まず、環境変数のうち、名前が CLAUDE か ANTHROPIC で始まるもの（設定のフォルダ `CLAUDE_CONFIG_DIR` と認証の経路を除く）を持ち込まない `claude -p` の会話を作業場で起動し、その会話が Workflow を回す。返った値（記録）は、この台本が prep の `record` に書く。終わりの知らせが来たら、台本が出した 1 行の JSON を読む。`materials` が null なら、その JSON（`message` があればそれ）と `output`（`claude -p` の出力のファイル）の中身を言って止まる。`materials` があれば、そのファイルを材料に 11 から続ける。`ok` が偽で `message` があれば（記録を書けなかった回など。`record` が null）、`message` を報告の「確かめた前提」に 1 行書く。`models` の `unexpected`（段の表〔`my-turn-dig.js` が段ごとに決めたモデルの一覧。設計の 9〕にないモデル）と `expectedMissing`（使われなかった、表のモデル）は、空でなければ 15 で報告に書く。

## 見せる前の確かめ（手順 15 に足す）

- モデル: ヘッドレスの形なら、9 の `models` の `unexpected`（段の表と `models` にない名）と `expectedMissing`（回った段に渡したのに使われなかったモデル。数えのない回は null で、見ない）が空か。空でなければ報告に書く。
