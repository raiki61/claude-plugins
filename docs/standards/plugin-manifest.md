# 配る形の標準（plugin.json・marketplace の項目・README の入れ方）

プラグインの説明書き（`<プラグイン>/.claude-plugin/plugin.json`。以下 plugin.json）と、ルートの marketplace の一覧（`.claude-plugin/marketplace.json` の `plugins` の項目。以下 marketplace の項目）と、README の入れ方の行をどう書くか。
読むのは、プラグインを直す各担当と、この標準を機械で守らせる検査を書く点検。

## 決まり

1. **公式の検査で、対象のプラグインの警告と助言を 0 にする。** リポジトリのルートで `claude plugin validate .` を打つ。外すプラグインは無い（works は 2026-12-09 に消した）（標準の対象は [README](README.md) の「対象」）。
   ルートで打つと、marketplace の項目と、相対パスで載る各プラグインの plugin.json を一度に見る（[Create a marketplace の Problems that validation reports](https://code.claude.com/docs/en/plugin-marketplaces#problems-that-validation-reports)）。
   警告は読み込みを止めないが、公式は CI では `--strict` で警告を失敗にする道を用意している（[Plugin manifest reference の Validate the manifest](https://code.claude.com/docs/en/plugins-reference#validate-the-manifest)「Pass `--strict` to turn warnings into failures in CI」）。下の 2〜4 は、今の警告と助言を消すための個別の決まり。
   ただし、plugin.json に version が無い警告（`No version specified`）は 0 にせず受け入れる。版の番号を書かず commit の SHA に任せる決め（[ADR 0078](../adr/0078-plugin-version-is-commit-sha.md) の決定 1）の結果で、どのプラグインにも出る。
2. **plugin.json に author を書く。** 形は `"author": { "name": "raiki61" }`（marketplace の `owner.name` と同じ）。
   公式の検査は author の無い plugin.json に警告を出す（同じセクション「a missing `version`, `description`, or `author`」。このうち version の警告は決まり 1 のとおり受け入れる）。
3. **description は plugin.json の 1 か所に書き、marketplace の項目には書かない。**
   - 両方に書くと、利用者の `/plugin` の一覧と詳細に出るのは marketplace の項目の方で、plugin.json の方は画面に出ない（[Marketplace reference の Display fields](https://code.claude.com/docs/en/plugins/marketplace-reference#display-fields)「For a field you set on the entry, users see the entry's value, even when `plugin.json` sets a different one.」）。2 か所に持つと片方だけ直して食い違い、直したのに画面が変わらない。
   - 項目に書かなければ plugin.json の値が出る（同じセクション「For a field the entry leaves unset, users see the `plugin.json` value.」）。相対パスの source の項目は、入れる前の一覧でも plugin.json が読まれる（同じセクション「Before install, Claude Code can read `plugin.json` only for entries with a relative-path source」）。
   - 決まり 6 の、ほかのリポジトリを指す項目にも書かない（入れる前の一覧に説明が出ないが、2 か所に持たない）。
   - version はどちらにも書かない（[ADR 0078](../adr/0078-plugin-version-is-commit-sha.md)）。marketplace の項目に書かない理由は description と同じで、両方に書くと plugin.json が勝ち、公式の検査が警告を出す（[Marketplace reference の Plugin entries](https://code.claude.com/docs/en/plugins/marketplace-reference#plugin-entries)）。
4. **README に入れ方の行を書く。** marketplace を足す行と、`<名前>@raiki61` で入れる行の 2 行（例は下）。
   公式の検査は、入れ方の行の無い README に助言を出す（`This README has no line that installs "<名前>" from a marketplace`）。助言は判定を変えないが、README を読んで入れる人が迷う所なので、警告と同じに扱う。

   ```
   /plugin marketplace add raiki61/claude-plugins
   /plugin install <名前>@raiki61
   ```

   シェルから打つ形（`claude plugin marketplace add …`・`claude plugin install …`）でもよい。どちらの形も、公式の検査が入れ方の行と認める。
5. **新しく作るコマンドは `skills/<名前>/SKILL.md` に置く。** 公式は新しいプラグインに `skills/` を勧める（[Plugin manifest reference の Standard layout](https://code.claude.com/docs/en/plugins-reference#standard-layout)「Prefer `skills/` for new plugins」）。今 `commands/` に在る物は、`commands/` も読み込まれるので移さない。

6. **ほかのリポジトリのプラグインは、写さずにそのリポジトリを指す。** 形は `{"name": "<名前>", "source": {"source": "github", "repo": "<持ち主>/<リポジトリ>"}}` で、`ref` と `sha` を書かない。書かなければ既定のブランチの commit の SHA が版になり、向こうの main の変更が更新で届く（[Marketplace reference の Plugin sources](https://code.claude.com/docs/en/plugins/marketplace-reference#plugin-sources)）。その物のファイル（plugin.json・README・スキル）は、このリポジトリの検査でなく、そのリポジトリが見る。

## 守らせ方

CI（`.github/workflows/test.yml` の validate の job）が Claude Code を npm で入れ、ルートの `tests/plugin-validate.py`（出力の印 `PLUGIN_VALIDATE_OK`）を回す。入れ方は Anthropic の claude-plugins-official の CI と同じ（[validate-plugins.yml](https://github.com/anthropics/claude-plugins-official/blob/0fbfda5a91f4adc311daca25acc99132f40f0b6e/.github/workflows/validate-plugins.yml)）で、版は固定する（向こうは最新の版。固定する理由は test.yml の注記）。

- 決まり 1 は、台本が公式の検査を `--json` で回して見る。`--strict` の終了の値では見ない。助言は `--strict` でも失敗にならず（2.1.332 で実測）、受け入れる version の警告まで失敗にするため。受け入れる警告は、台本の受け入れる警告の一覧に載せる。
- 決まり 6 の項目の形（github の source で、`ref` と `sha` が無い）は、`tests/run.sh` のマニフェストの検査が見る。
- 決まり 2〜4 のうち公式の検査が見ない所は、同じ台本が手書きで見る。作者の名前が owner と同じか・項目の description と version・説明が空白だけでないか・README の marketplace を足す行と `<名前>@raiki61` の行がそれ。
- 手元では、直した後に `python3 tests/plugin-validate.py` か、ルートで `claude plugin validate .` を打って確かめる。
