#!/usr/bin/env python3
"""検証器（<loop>-record.py）が共有する土台——契約の 3 値を守る口と、記録を読む口と、型を確かめる部品（ライブラリの元）。
記録を知らない下回りは cli_base、doctor と research の記録だけが持つ形（厚み・ゲート・抜き取り・収束）は record_publish。

**なぜ共有できるか。** 検証器は手順書が `scripts/<loop>-record.py` としてプラグインの中のパスで呼ぶ
（2026-12-06 に消した graphloops の find_validator も、同じ置き場から解決していた）。どの入れ方でも `scripts/` ごと在るので、
隣を import できる。
以前は「1 本ずつ配る前提で共有モジュールを持たない」として写していたが、**写しは黙って割れた**
（実測 2026-09-14: `fail` が `_rows`（今の `table_rows`）より後ろに在る本が 1 つあり、契約の 3 値のうち exit 2 が潰れて
未処理例外の exit 1 になっていた）。順序の不変条件はここに 1 回だけ在ればよい。

**代償**（承知の上で受ける）: `--validator /どこか/自作.py` で外のファイルを指すときは、このファイルと
これが import する隣のファイルも置くことになる。単体で持ち出せる性質が 1 つ減る（隣に無いと import の時に exit 1 で落ちる）。

**入口の頭**: 検証器の入口は、自分の在り処を `sys.path` に足してからこのモジュールを import し、その直後（表を組む前）に
cli_base.utf8_output を呼ぶ。`sys.path[0]` に頼らないのは、importlib でパスから読み込まれる場でも効くように。

契約の 3 値: 0 = 収束 / 1 = 阻害要因あり / 2 = 記録が不正。**`fail` はこのファイルの先頭に置く**
——`table_rows` はインポート時に呼ばれるので、`fail` が後ろに在ると属性の書き忘れが
NameError（未処理例外の exit 1）になり、「記録が不正」と「阻害要因あり」の区別が付かなくなる。
"""
import sys
import typing
from collections.abc import Callable, Container, Iterable, Iterator, Mapping

from cli_base import InputError, read_json, save_traceback
from record_types import JsonObject, RecordPath

__all__ = [
    "BLOCKERS_SHOWN", "fail", "is_int", "is_one_of", "is_str_list", "load", "require_bool", "require_choice", "require_dict", "require_int", "require_key",
    "require_list", "require_objects", "require_str", "require_str_list", "require_words", "run", "table_rows",
]

def fail(msg: object) -> typing.NoReturn:
    print(f"記録が不正: {msg}", file=sys.stderr)
    sys.exit(2)

# 阻害要因の一覧を会話に出す上限（docs/standards/agent-output.md の決まり 1・2）。全部は記録に在り、出した分を直して
# 打ち直せば次が出る。判定（終了コード・止める訳）は全件で数えるので、上限は出す量だけを絞る
BLOCKERS_SHOWN = 20

def run[*Args, Result](main: Callable[[*Args], Result], *args: *Args) -> Result:
    """`main(*args)` を走らせ、その戻り値を返す。**終了コードの契約を担保するのはここ 1 箇所**——想定外の例外は未処理のままだと exit 1
    （阻害要因あり）になるので、記録の不正（2）に倒す。

    訳には、記録の誤りか検証器の欠陥かを機械が分けられないことと、次の手と、traceback を残した場所を書く
    （docs/standards/agent-output.md の決まり 3。型の名前だけでは、直して打ち直すのか止めて知らせるのかが決まらない）。"""
    try:
        return main(*args)
    except Exception as e:
        fail(f"想定外の例外（{type(e).__name__}）: {e}——記録の誤り（形や型の違う値）か、この検証器の欠陥かは機械に分けられない。"
             f"{save_traceback()}。traceback で落ちた行を見て、その行が読む記録の値を確かめ、誤りなら直して打ち直す。"
             "記録が正しいなら検証器の欠陥なので、打ち直さずに止めて人に知らせる（traceback のファイルを添える）")

def load(path: RecordPath) -> object:
    """記録を読む。**読めないことは記録の不正（2）で、発行阻害（1）ではない。**"""
    try:
        return read_json(path)
    except InputError as e:
        fail(e)

def table_rows[Word: str, Row](what: str, words: Iterable[str], rows: Callable[[], Mapping[Word, Row]]) -> dict[Word, Row]:
    """語 → 性質の表を組む。`words` は語の閉じた型の語の全部（typing.get_args で取る）で、行の無い語が在れば落とす。

    **表は、組む関数 `rows`（lambda）で受ける。** 行の列の書き忘れは、行を作った時に TypeError になる。表をその場で書くと、
    **末尾の例外境界より前（インポート時）** に上がって未処理例外の exit 1 になり、「阻害要因あり」と区別が付かない——契約の 3 値が 1 つ潰れる。
    ここで呼べば exit 2 に倒せる。受ける側に `dict[<語の型>, <行の型>]` の注記を書けば、語と列の値の打ち間違い・列の書き忘れは、その前に mypy が止める。

    検証器（research・doctor・review）が同じ物を呼ぶ（以前は本ごとの写しで、順序が割れて実際に潰れた）。
    """
    try:
        table = dict(rows())
    except TypeError as e:
        fail(f"{what} の表に不完全な行が在る（属性の書き忘れ）: {e}")
    require_words(what, table, words)
    return table

def require_words(what: str, table: Container[str], words: Iterable[str]) -> None:
    """表 `table` に、語の全部 `words` が在ること（インポート時に呼ぶ）。余る語は、表の注記を見て mypy が止める"""
    missing = [w for w in words if w not in table]
    if missing:
        fail(f"{what} の表に語が無い: {missing}")

def is_int(v: object) -> typing.TypeGuard[int]:
    """bool でない int。bool は int の派生なので、素の isinstance では True が 1 として通る"""
    return isinstance(v, int) and not isinstance(v, bool)

def is_str_list(v: object) -> typing.TypeGuard[list[str]]:
    """空でない文字列だけの配列（配列そのものは空でよい）"""
    return isinstance(v, list) and all(isinstance(s, str) and s.strip() for s in v)

def is_one_of[Word: str](v: object, allowed: Container[Word]) -> typing.TypeGuard[Word]:
    """値が、許す語の表 `allowed` に在るか"""
    return v in allowed

def require_dict(v: object, what: str, note: str = "") -> JsonObject:
    if not isinstance(v, dict):
        fail(f"{what} が object でない{note}")
    return v

def require_list(v: object, what: str, note: str = "") -> list[object]:
    if not isinstance(v, list):
        fail(f"{what} が配列でない{note}")
    return v

def require_str_list(v: object, what: str) -> list[str]:
    if not is_str_list(v):
        fail(f"{what} が文字列の配列でない")
    return v

# **フィールドの検査は、欠落と中身の誤りを別の診断に分ける。** `rec.get(key)` で 1 つにまとめて見ると、無いフィールドに
# 「空か文字列でない」と出て書き手が値を探し、入れてあるフィールドに「要る」「無い」と出て書き手が足す先を探す——
# どちらも探す先を間違える（review の `from_round: 0` に「要る」と出たのが実測。2026-12-08 に検証器 4 本の全部へ広げた。タスク f79cb2）。
# `why` は診断の末尾に足す訳（括弧ごと渡す）。値の型だけを見る部品（`require_dict`・`require_list`・`require_str_list`）に
# フィールドを渡すときは、`rec.get(key)` でなく `require_key(rec, key, ...)` を通す（無いフィールドを「配列でない」と言わない）。

def require_key(rec: JsonObject, key: str, where: str, why: str = "") -> object:
    if key not in rec:
        fail(f"{where}: '{key}' が無い{why}")
    return rec[key]

def require_str(rec: JsonObject, key: str, where: str, why: str = "") -> str:
    v = require_key(rec, key, where, why)
    if not isinstance(v, str) or not v.strip():
        fail(f"{where}: '{key}' が空か文字列でない: {v!r}{why}")
    return v

def require_int(rec: JsonObject, key: str, where: str, minimum: int = 0, why: str = "") -> int:
    v = require_key(rec, key, where, why)
    if not is_int(v) or v < minimum:
        fail(f"{where}: '{key}' が {minimum} 以上の整数でない: {v!r}{why}")
    return v

def require_bool(rec: JsonObject, key: str, where: str, why: str = "") -> bool:
    v = require_key(rec, key, where, why)
    if not isinstance(v, bool):
        fail(f"{where}: '{key}' が bool でない: {v!r}{why}")
    return v

def require_choice[Word: str](rec: JsonObject, key: str, allowed: Container[Word], where: str, shown: str = "") -> Word:
    """フィールドの値が `allowed` に在ることを確かめて、その語の型で返す。`shown` は診断に添える、許す値の一覧"""
    v = require_key(rec, key, where)
    if not is_one_of(v, allowed):
        fail(f"{where} の {key} が不正: {v!r}" + (f"（{shown}）" if shown else ""))
    return v

def require_objects(items: Iterable[object], where: str) -> Iterator[tuple[str, JsonObject]]:
    """配列の各項が object であることを確かめながら、(診断に出す場所, 項) を順に返す"""
    for i, item in enumerate(items):
        at = f"{where}[{i}]"
        yield at, require_dict(item, at)
