"""移り変わりの激しい外のツールへの口を、どのツールが受け持つかを決める 1 か所（ports and adapters の口〔port〕とアダプタの結び目）。

口の外（ノード・流れ・フック）は、ツールのモジュールを名指しで import せず、ここから口の名前で取る:
- term（端末の口）: 作業場・ペイン・ブランチの場所（git worktree）を作る・並べる・読む・打ち込む。今のアダプタは herdr.py
- chat（会話の口）: 会話を起動する・並べる・止める・消す、会話の決まりの字（会話を空にするコマンド・環境変数・フックの入出力）。
  今のアダプタは claudex.py（Claude Code）。役目ごとに 4 本に分けた部品を、次の名前で束ねる（口の形は同じ）:
  chat_proc（会話の処理を ps で読む。claudex_proc.py）・chat_talk（設定のフォルダと会話の記録を読む。claudex_talk.py）・
  chat_trust（フォルダの信頼の印。claudex_trust.py）・chat_price（モデルごとのキャッシュの値段の倍率。claudex_price.py）

ツールを替えるときは、同じ名前の関数と値（下の「口の形」）を持つアダプタを書き、ここの import を替える。口の外は直さない。
口の外に、ツールの名前・コマンド・環境変数・フックのフィールドの名前を書くと、チェック D9（tests/fences.py）が数えて止める。

口の形（口の外が使ってよい物。アダプタはこれを持つ）:
- 両方: NAME（使う人に見せる文でツールを呼ぶ名前）・Error（口の誤りの型）
- 端末の口の読む口・書く口は herdr.py の冒頭に、会話の口の物は claudex.py の冒頭に並べる。
- 端末の口の読む口が返す値の形（ペインのフィールドなど）も herdr.py の冒頭に書く。アダプタはツールの JSON をそのまま渡さず、その形に組み直す。

アダプタは、口の名前が初めて引かれたときに読む（モジュールの __getattr__。https://peps.python.org/pep-0562/ ）。毎回走るフックの多くは chat だけを使い、
端末の口や ps の口まで読むと、その分だけ会話を待たせるため（docs/internals.md の「起動で読む物」）。

サイドバーの作業内容のフック（activity.py）が Python 3.9 でも読むので、3.9 の文法で書く。
"""

import types
import typing

if typing.TYPE_CHECKING:
    import claudex as chat
    import claudex_price as chat_price
    import claudex_proc as chat_proc
    import claudex_talk as chat_talk
    import claudex_trust as chat_trust
    import herdr as term

__all__ = ["chat", "chat_price", "chat_proc", "chat_talk", "chat_trust", "term"]   # 口の外が ports から取ってよい名前


def _adapter(name: str) -> types.ModuleType:
    """口の名前 name を受け持つアダプタを読む。"""
    if name == "chat":
        import claudex
        return claudex
    if name == "chat_price":
        import claudex_price
        return claudex_price
    if name == "chat_proc":
        import claudex_proc
        return claudex_proc
    if name == "chat_talk":
        import claudex_talk
        return claudex_talk
    if name == "chat_trust":
        import claudex_trust
        return claudex_trust
    if name == "term":
        import herdr
        return herdr
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not typing.TYPE_CHECKING:   # 型の検査には上の import だけを見せる（この関数が見えると、無い名前を取る所まで通る）
    def __getattr__(name: str) -> types.ModuleType:
        found = globals()[name] = _adapter(name)
        return found
