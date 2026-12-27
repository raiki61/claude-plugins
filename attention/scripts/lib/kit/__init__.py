"""プラグインに依らない部品を集めたパッケージ（ライブラリの元）。PR のターンや /catchup の決まりを知らず、値を受け取って値を返す。

- extcmd: 外のコマンドを上限の秒つきで 1 回走らせる
- atomic: 書きかけを残さずにファイルを書く
- localgit・gitremote・gitdiff: ローカルの git への問い合わせ・remote の URL・diff の本文の読み
- jsonc: 注記の有る JSON を読み、注記を残したまま key を足す
- eawidth: 東アジア幅の桁

使う側は `from kit import localgit` の形で読み、各モジュールの __all__ に在る名前だけを使う。ここの部品は、lib/ のほかの部品を
import しない（attention/tach.toml が守る）。2 つ目のプラグインが同じ物を要ると分かったら libs/ へ切り出す
（docs/standards/shared-libraries.md の決まり 1）。"""
