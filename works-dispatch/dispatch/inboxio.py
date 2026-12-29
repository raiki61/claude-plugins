"""受信箱と台帳の読み書きの部品: タスク番号の作り方（new_id）・本文の指紋（digest）・受信箱に本文を置く（put）・台帳（log.jsonl）に
1 行足す（log・log_each）・台帳の行を読む（records。1 つのタスクの行だけなら rows_about）・待ち受けの動きの行を読む（watch_records）。

受信箱の場所（inbox_of。taskcore/logs.py）と台帳の行から射影を作る決まり（taskcore/ledger.py）は芯が持ち、ここは読み書きだけを持つ。部署の属性・
herdr・Claude Code の会話を知らない。打つ側と、受けて動かす側（部署の会話と待ち受け）のどちらからも、この部品だけで
台帳を読み書きできる。
nodes/deliver.py から分けた。nodes/deliver.py は、呼ぶ側のため同じ名前を読み直して出す。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import typing
import uuid

from kit import filex
from taskcore.logs import LOG, WATCH_KINDS, WATCH_LOG, merge

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from collections.abc import Collection, Iterable
    from taskcore.viewtypes import LogRow, WatchRow

WATCH_LIMIT = 16 * 1024 * 1024   # 待ち受けの動きの行のファイルをこの大きさで退ける（filex.rotate。タスクの木の元でないので、2 世代より前は要らない）


def digest(text: str | None) -> str:
    """タスクの本文の指紋（前後の空白を除いた字の sha256）。同じ中身のタスクを 2 度積まない見分けに使う。"""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def new_id(now: float, rand: str | None = None) -> AskId:
    """タスク番号。時刻（UTC）と短い乱数。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    return typing.cast("AskId", f"{stamp}-{rand or uuid.uuid4().hex[:6]}")


def put(inbox: InboxDir, name: str, text: str) -> str:
    """受信箱に本文を 1 件置き、そのパスを返す。"""
    os.makedirs(inbox, exist_ok=True)
    path = os.path.join(inbox, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    return path


def log(inbox: InboxDir, record: LogRow) -> None:
    """受信箱のログ（log.jsonl）に 1 行足す（ロックを持って足す。filex.append_line）。待ち受けの動きを残すだけの種類（ledger.WATCH_KINDS）は、
    ログでなく WATCH_LOG に足す（ログを読む側が、使わない行を毎回読まずに済む）。"""
    watch = record.get("kind") in WATCH_KINDS
    path = os.path.join(inbox, WATCH_LOG if watch else LOG)
    if watch:
        filex.rotate(path, WATCH_LIMIT)
    filex.append_line(path, json.dumps(record, ensure_ascii=False, sort_keys=True))


_WATCH_MARKS = tuple(f'"kind": "{k}"'.encode() for k in sorted(WATCH_KINDS))   # log が書く字の形（中の文に在る引用符は \\" になるので当たらない）


def records(inbox: InboxDir, kinds: Collection[str] | None = None) -> list[LogRow]:
    """受信箱のログの行の並び。書きかけの最後の行（改行の前）は読まない（待ち受けが読む間に書かれることがある）。読めない行は飛ばし、
    標準エラーに知らせる（filex.read_jsonl。黙って飛ばすと、その行のタスクや結果報告が無かったのと同じに見える）。
    待ち受けの動きの行（ledger.WATCH_KINDS）は入れない（読むのは watch_records。別のファイルに分ける前の版が書いた行がログに残るので、
    JSON に直す前に字で飛ばす）。kinds（種類の並び）を渡せばその種類の行だけを返す（ほかの行は JSON に直さないので速く、読めない行も
    その種類の名前が字に在る物だけ知らせる）。"""
    if kinds is None:
        def want(line: bytes) -> bool:
            return not any(m in line for m in _WATCH_MARKS)
    else:
        marks = [f'"{k}"'.encode() for k in kinds]

        def want(line: bytes) -> bool:
            return any(m in line for m in marks)
    rows = typing.cast("list[LogRow]", filex.read_rows(os.path.join(inbox, LOG), want=want))   # JSON の物なのは filex が確かめた。中身は読む側が確かめる（LogRow）
    return [r for r in rows if (r.get("kind") in kinds if kinds is not None else r.get("kind") not in WATCH_KINDS)]


def log_each(inboxes: Iterable[InboxDir | None], record: LogRow) -> None:
    """在る受信箱のそれぞれのログに 1 行ずつ足す（同じ受信箱には 1 行だけ）。"""
    for inbox in dict.fromkeys(x for x in inboxes if x and os.path.isdir(x)):
        log(inbox, record)


def rows_about(inboxes: Iterable[InboxDir | None], ask_id: AskId) -> list[LogRow]:
    """受信箱のログの行のうち、タスク番号 ask_id の字が在る物だけを時刻の順に（ほかの行は JSON に直さないので、全部を読むより速い）。"""
    mark = ask_id.encode()
    return merge(*(typing.cast("list[LogRow]", filex.read_rows(os.path.join(x, LOG), want=lambda line: mark in line))
                   for x in dict.fromkeys(inboxes) if x))


def watch_records(inbox: InboxDir) -> list[WatchRow]:
    """待ち受けの動きの行（ledger.WATCH_KINDS）の並び。退けた前の世代（filex.rotate）は読まない。"""
    return typing.cast("list[WatchRow]", filex.read_rows(os.path.join(inbox, WATCH_LOG)))
