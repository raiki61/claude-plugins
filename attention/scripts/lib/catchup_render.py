"""/catchup の --render。入力データ（--out が書いた JSON）と AI が書いたフィールドの JSON を読み、確かめて、1 枚の HTML に描く。

入口の scripts/catchup.py が、--render で呼ばれたときだけ読む。GitHub から取る部品（catchup_fetch）は、PR のページを描くとき
（図や変更点が差分の外のファイルを指しうる）だけ読む。"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any, Optional, cast

import catchup_html

if TYPE_CHECKING:
    from catchup_code import Json, ReadLines
    from catchup_pagetypes import Page


def _load_json(path: str, what: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as e:
        sys.exit(f"{what} {path} が読めない（{e.strerror or e}）")
    except ValueError as e:
        sys.exit(f"{what} {path} が JSON として読めない（{e}）")


def _load_data(path: str) -> Optional[Page]:
    """--render の入力データ。会話の話題（-）なら None。"""
    if path == "-":
        return None
    data = _load_json(path, "入力データ")
    if data is None:
        return None
    if (not isinstance(data, dict) or data.get("schema") != catchup_html.SCHEMA):
        sys.exit(f"入力データ {path} の形が違う（版 {catchup_html.SCHEMA} の catchup.py --out が書いたものを渡す。"
                 "走らせ直せば新しく書く）")
    return cast("Page", data)


def _data_head_reader(data: Optional[Page]) -> Optional[ReadLines]:
    """図や変更点が差分の外のファイルを指したら、PR の先頭の版から読む関数（ローカルに同じ commit が有れば git show、なければ
    GitHub）。PR でなければ None。"""
    if not data:
        return None
    oid = data["head"].get("oid")
    if not ("/" in data["repo"] and oid):
        return None
    import catchup_fetch
    import ghnode
    from kit import localgit
    return catchup_fetch.head_reader(ghnode.repo(data["repo"]), localgit.Oid(oid))


def render_command(data_path: str, fields_path: str) -> int:
    """--render: 入力データ（--out が書いた JSON。会話の話題なら -）と AI のフィールドを雛形に流し込み、path と 1 行を出す。"""
    data = _load_data(data_path)
    fields: Json = _load_json(fields_path, "フィールドの JSON")
    read = _data_head_reader(data)
    errs = catchup_html.validate_fields(fields, need_title=data is None, data=data, read=read)
    if errs:
        print(f"フィールドの JSON {fields_path} を直す所が {len(errs)} 件ある:", file=sys.stderr)
        for e in errs:
            print("  - " + e, file=sys.stderr)
        return 2
    path, line = catchup_html.write_page(data, fields, read=read)
    print(path)
    print(line)
    print(catchup_html.open_in_vscode(path), file=sys.stderr)
    return 0
