"""記録（JSON）を壊す直しの部品と、壊した記録を書き出す口。broken_records.py（review-loop の記録）と
broken_publish_records.py（research-loop と doctor-loop の記録）が使う。

直し（Edit）は、記録の写しをその場で書き換える関数。update・drop・append は、場所をフィールドの名前の並びで受け、値の型を見ない。
フィールドを消す・違う型の値を入れるという、型に書けない壊し方には直に使い、本体の型（convergence-loops/scripts/record_types.py）で書ける値は、
使う側が、本体の型の引数を持つ薄い関数で包んで使う（本体の型が変われば、型の検査が包んだ呼びを止める）。並びの途中か、消す先が記録に無ければ例外で止まる
（update は無いフィールドを足せるので、書き換えるつもりのフィールドの名前の誤りは、検証器の診断の文を見る検査が拾う）。
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
from collections.abc import Callable, Mapping

type Edit = Callable[[object], None]


@dataclasses.dataclass(frozen=True)
class Where:
    """配列の中の、フィールド `field` の値が `value` である最初の object を指す"""
    field: str
    value: object

    def index(self, items: list[object]) -> int:
        for i, item in enumerate(items):
            if _fields(item).get(self.field) == self.value:
                return i
        raise LookupError(f"{self} に当たる項が無い")


type Step = str | int | Where   # object のフィールドの名前か、配列の番号か、配列の中の条件


def _fields(at: object) -> dict[str, object]:
    if not isinstance(at, dict):
        raise TypeError(f"object でない: {at!r}")
    return at


def _items(at: object) -> list[object]:
    if not isinstance(at, list):
        raise TypeError(f"配列でない: {at!r}")
    return at


def _index(items: list[object], step: int | Where) -> int:
    return step.index(items) if isinstance(step, Where) else step


def _at(record: object, path: tuple[Step, ...]) -> object:
    """記録の中の、`path` の先に在る値"""
    for step in path:
        if isinstance(step, str):
            record = _fields(record)[step]
        else:
            items = _items(record)
            record = items[_index(items, step)]
    return record


def _copied(value: object) -> object:
    """JSON の往復で作った写し。記録として書き出せない値が混ざっていれば、ここで TypeError で止まる
    （copy.deepcopy は通してしまい、書き出しの段で初めて落ちる）"""
    copy: object = json.loads(json.dumps(value))
    return copy


# 渡された値は写しを入れる。そのまま入れると、後に続く直しが、表どうしで共有する値（雛形など）を書き換える

def update(*path: Step, **fields: object) -> Edit:
    """`path` の先の object の、フィールドを足すか書き換える"""
    return lambda record: _fields(_at(record, path)).update(_fields(_copied(fields)))


def append(*path: Step, item: object) -> Edit:
    """`path` の先の配列の末尾に足す"""
    return lambda record: _items(_at(record, path)).append(_copied(item))


def drop(*path: Step) -> Edit:
    """`path` の先のフィールドか、配列の項を消す"""
    *parent, last = path

    def edit(record: object) -> None:
        at = _at(record, tuple(parent))
        if isinstance(last, str):
            del _fields(at)[last]
        else:
            items = _items(at)
            del items[_index(items, last)]
    return edit


def together(*edits: Edit) -> Edit:
    """直しを順に当てる"""
    def edit(record: object) -> None:
        for each in edits:
            each(record)
    return edit


def without(given: Mapping[str, object], field: str) -> dict[str, object]:
    """フィールド `field` の欠けた写し"""
    rest = dict(given)
    del rest[field]
    return rest


def merged[Value](*tables: Mapping[str, Value]) -> dict[str, Value]:
    """記録の名前を鍵にした表を 1 つに合わせる。名前が重なれば例外で止まる（後の表が勝つと、片方の記録が黙って消え、検査が 1 件減る）"""
    whole: dict[str, Value] = {}
    for table in tables:
        if twice := whole.keys() & table.keys():
            raise ValueError(f"記録の名前が重なる: {sorted(twice)}")
        whole.update(table)
    return whole


def edited(record: object, edit: Edit) -> object:
    """直しを当てた写し"""
    copy = _copied(record)
    edit(copy)
    return copy


def write_file(path: pathlib.Path, content: object) -> None:
    """記録 1 つを書く。bytes はそのまま、ほかは JSON にする"""
    path.write_bytes(content if isinstance(content, bytes) else json.dumps(content, ensure_ascii=False).encode("utf-8"))


# json モジュールが JSONDecodeError 以外を投げる、深いネストの JSON
DEEP_JSON = b"[" * 100000 + b"]" * 100000
