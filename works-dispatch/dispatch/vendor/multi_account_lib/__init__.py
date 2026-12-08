"""複数のアカウントの Claude Code と gh を使い分ける部品のライブラリ。アカウントの一覧を読み（settings）、使用率の控えを読み（usage）、
使用率と使える時間帯から順を決め（ranking）、gh のアカウントの鍵を子の環境にだけ入れる（gh）。コマンドは隣の multi_account.py。
使う側は、使うモジュールを名指して import する（例 `from multi_account_lib import ranking`）。

shared-copy: libs/multi-account/multi_account_lib/__init__.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない。
直すのは正本で、写しへ配るのは、直したファイルごとに `python3 scripts/shared-copies.py --sync libs/multi-account/multi_account_lib/<ファイル>`。
別のリポジトリへは、正本の commit の SHA を決めてこのフォルダを写し、写した元の SHA を写した側に書いて使う（設計 docs/design.md の 4）。

決まり:
- 標準ライブラリだけで書く。Python 3.9 で読める文法で書く（macOS に付いてくる python3 が 3.9 のことがあるため）。
- モジュールの間は相対の import で読む（写した先の置き場の名前〔vendor など〕に縛られないため）。
- 値（アカウントの名前・フォルダ・コマンド・gh のアカウント）はコードに書かず、設定のファイルと引数から入れる。
- 鍵・トークンを標準出力・標準エラー・ファイルに書かない。gh の鍵は子のプロセスの環境にだけ入れ、マシン全体の gh の有効なアカウント
  （gh auth switch）は替えない（https://cli.github.com/manual/gh_help_environment の GH_TOKEN は保存したログインより優先される）。
- Claude Code のアカウントは設定のフォルダで分ける（https://code.claude.com/docs/en/env-vars の CLAUDE_CONFIG_DIR。ログインの記録は
  フォルダごとに別に持つ）。
"""

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["gh", "ranking", "settings", "usage"]
