"""受信箱と台帳の読み書きの部品: タスク番号の作り方（new_id）・本文の指紋（digest）・受信箱に本文を置く（put）・台帳（log.jsonl）に
1 行足す（log）・台帳の行を読む（records）。

受信箱の場所（inbox_of）と台帳の行から射影を作る決まりは芯（taskcore/ledger.py）が持ち、ここは読み書きだけを持つ。部署の属性・
herdr・Claude Code の会話を知らない。打つ側（部署の会話・API・MCP・Claude Code の外のエージェントが打つ CLI）と、受けて動かす側
（部署の会話と待ち受け）のどちらからも、この部品だけで台帳を読み書きできる（設計 docs/specs/2026-12-16-outside-requester-design.md の 2）。
nodes/deliver.py から分けた。nodes/deliver.py は、呼ぶ側のため同じ名前を読み直して出す。
"""

import hashlib
import json
import os
import time
import uuid

import filex
from taskcore.ledger import LOG


def digest(text):
    """タスクの本文の指紋（前後の空白を除いた字の sha256）。同じ中身のタスクを 2 度積まない見分けに使う。"""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def new_id(now, rand=None):
    """タスク番号。時刻（UTC）と短い乱数。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    return f"{stamp}-{rand or uuid.uuid4().hex[:6]}"


def put(inbox, name, text):
    """受信箱に本文を 1 件置き、そのパスを返す。"""
    os.makedirs(inbox, exist_ok=True)
    path = os.path.join(inbox, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    return path


def log(inbox, record):
    """受信箱のログ（log.jsonl）に 1 行足す（ロックを持って足す。filex.append_line）。"""
    filex.append_line(os.path.join(inbox, LOG), json.dumps(record, ensure_ascii=False, sort_keys=True))


def records(inbox):
    """受信箱のログの行の並び。書きかけの最後の行（改行の前）は読まない（待ち受けが読む間に書かれることがある）。読めない行は飛ばし、
    標準エラーに知らせる（filex.read_jsonl。黙って飛ばすと、その行のタスクや結果報告が無かったのと同じに見える）。"""
    path = os.path.join(inbox, LOG)
    got = filex.read_jsonl(path)
    if got.bad:
        filex.warn("注記: " + filex.bad_text(path, got.bad) + "（その行を飛ばして読んだ）")
    return got.rows
