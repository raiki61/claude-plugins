"""受信箱のログ（log.jsonl）の置き場と、会社をまたいでログをたどって 1 つの並びに足し合わせる所。

行の中身の意味（種類・タスクとの結び）は taskcore/logrow、行からタスクの状態を組み立てるのは taskcore/ledger が持つ。読み書きは
しない（inboxio.py・nodes/deliver.py の側）。
"""

from __future__ import annotations

import json
import os
import typing
from collections.abc import Iterable

if typing.TYPE_CHECKING:
    from taskcore.viewtypes import LogRow

InboxDir = typing.NewType("InboxDir", str)   # 受信箱のフォルダのパス（inbox_of）。会社の共通の .git や作業場のパスを渡す取り違えを、型の検査が止める
INBOX = ("company", "inbox")      # 共通の .git の下の受信箱
LOG = "log.jsonl"
# 待ち受けが自分の動きを残すだけの種類。タスクの状態にも知らせにも使わないのに my_notes のログの行の半分を占め（2026-12-22 に 42,239 行のうち
# 23,561 行）、ログを読むたびに遅くしていたので、ログと別のファイル WATCH_LOG に書く（inboxio.log が種類で分ける）
WATCH_KINDS = frozenset({"keepalive", "hopped"})
WATCH_LOG = "watch.jsonl"


def inbox_of(common_dir: str) -> InboxDir:
    return InboxDir(os.path.join(common_dir, *INBOX))


def inbox_of_file(path: str | None) -> InboxDir:
    """受信箱の直下に在るファイル（タスクの本文・結果報告。行の file フィールドの字）から、その受信箱。書かれていなければ空の字。"""
    return InboxDir(os.path.dirname(path or ""))


def common_of_inbox(inbox: InboxDir) -> str:
    """受信箱の場所から、その会社の共通の .git の場所（inbox_of の逆）。"""
    path = os.path.normpath(inbox)
    for _ in INBOX:
        path = os.path.dirname(path)
    return path


def company_of_inbox(inbox: InboxDir | None) -> str | None:
    """受信箱のパス（<clone>/.git/company/inbox）から会社の名前（clone のフォルダの名前）。"""
    return os.path.basename(os.path.dirname(common_of_inbox(inbox))) if inbox else None


def merge(*groups: Iterable[LogRow]) -> list[LogRow]:
    """いくつかのログの行を 1 つの並びにする（時刻の順。同じ中身の行は 1 つ。回した行や足しの行は、打った会社と依頼元の会社の
    ログの両方に書くため）。"""
    seen: dict[str, list[LogRow]] = {}
    out: list[LogRow] = []
    for rows in groups:
        for r in rows:
            # 同じ中身の行は時刻・種類・番号も同じなので、行の全部を比べるのは、その 3 つが同じ行とだけ
            same = seen.setdefault(json.dumps([r.get("at"), r.get("kind"), r.get("id")]), [])
            if r not in same:
                same.append(r)
                out.append(r)
    return sorted(out, key=lambda r: r.get("at") or 0)


def _field(row: LogRow, name: str, key: str) -> object:
    """行のフィールド name が辞書なら、その中の key の値（辞書でないか、無ければ None）。"""
    value = row.get(name)
    return value.get(key) if isinstance(value, dict) else None


def inboxes_in(rows: Iterable[LogRow]) -> list[InboxDir]:
    """行が指すほかの受信箱（本文のファイルの置き場と、依頼元の受信箱）の並び。会社をまたいでログをたどるのに使う。"""
    tail = os.path.join(*INBOX)
    found: dict[InboxDir, None] = {}   # 順番つきの集まり（並びで在るかを見ると、行の数 × 見つけた数だけ比べる）
    for r in rows:
        for path in (r.get("file"), _field(r, "boss", "inbox")):
            if not isinstance(path, str) or not path:
                continue
            d = InboxDir(path if path.rstrip(os.sep).endswith(tail) else os.path.dirname(path))
            if d not in found and d.rstrip(os.sep).endswith(tail):
                found[d] = None
    return list(found)


def places_in(rows: Iterable[LogRow]) -> list[str]:
    """行が指す作業場（タスクの宛先の場所・打った場所・渡した場所）の並び。その会社の受信箱を git から引くのに使う（片方の会社から
    だけ頼んだ相手のログは、行の本文のファイルからはたどれないため）。"""
    found: dict[str, None] = {}   # 順番つきの集まり（inboxes_in と同じ訳）
    for r in rows:
        for path in (_field(r, "to", "path"), _field(r, "from", "place"), r.get("place")):
            if isinstance(path, str) and path:
                found[path] = None
    return list(found)


