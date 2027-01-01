"""使い回せる部品の置き場（ライブラリの元）。標準ライブラリだけを読み、dispatch のほかのモジュールも works-dispatch の言葉（部署・会社の形・タスク）も
知らない物だけを置く。2 つ目のプラグインが同じ関数を要るときに、リポジトリの libs/ へそのまま切り出せる形に保つ
（docs/standards/shared-libraries.md の決まり 1・3・4）。

使う側は `from kit import filex` の形でモジュールを読み、各モジュールの `__all__` に在る名前だけを使う。向きは tach.toml の kit（depends_on = []）が守る。
macOS 付属の Python 3.9 でも読める文法で書く（herdr のタブバーから呼ぶ limits.py が 3.9 で読む）。

- filex: ファイルの原子的な書き込み・ロック・JSON と JSON Lines の読み書き・パスの比べ
- cmdrun: 外のコマンドを起動して待ち、出力を字で受ける
- outcome: 値を返せないときに、値の代わりに返す訳の型と、外のコマンドが無い誤り
- py311: 読むだけで、Python が 3.11 より古ければ ImportError（フックの入口が頭で読む）
- procx: ほかの処理が居るかと、コマンドの並びの字
- timex: UNIX 時刻と字の間の書き換え
- winproc: Windows の処理の一覧・親・起きた時刻（ps の代わり）
"""

from __future__ import annotations

__all__ = ["cmdrun", "filex", "outcome", "procx", "py311", "timex", "winproc"]
