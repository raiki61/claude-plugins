"""同じ番号の 2 度目の POST を 1 つにする予約のファイル（api-requests/<番号>.json）。中身を書いた一時のファイルを os.link で予約の名前に結ぶので、
名前が在れば失敗し、プロセスが 2 つでも割り込まれない。起動を回していたプロセスが途中で終わった予約は、失敗と読む。

api_core.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import json
import os
import secrets
import typing

from kit import filex, procx

if typing.TYPE_CHECKING:
    from apitypes import Reserved


STARTING, FAILED = "starting", "failed"


class Reservations:
    """api-requests/<番号>.json。作るのは os.link（名前が在れば失敗）、書き足しは一時のファイルから os.replace。"""

    def __init__(self, folder: str) -> None:
        self.folder = folder

    def path(self, i: str) -> str:
        return os.path.join(self.folder, f"{i}.json")

    def read(self, i: str) -> Reserved | None:
        return typing.cast("Reserved | None", filex.read_dict(self.path(i)))

    def create(self, i: str, data: Reserved) -> bool:
        """予約を作る。もう在れば False。"""
        os.makedirs(self.folder, exist_ok=True)
        tmp = os.path.join(self.folder, f".{i}.{os.getpid()}-{secrets.token_hex(4)}.tmp")
        with open(tmp, "x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True)
        try:
            os.link(tmp, self.path(i))
            return True
        except FileExistsError:
            return False
        finally:
            os.unlink(tmp)

    def update(self, i: str, data: Reserved) -> None:
        filex.write_json(self.path(i), data, sort_keys=True)

    def live(self, i: str) -> Reserved | None:
        """予約を読む。起動の途中（starting）で、起動を回すプロセスが居なければ failed に書き直す（列の先頭で 503 が続かない）。"""
        rec = self.read(i)
        pid = rec.get("pid") if rec else None
        if rec and rec.get("state") == STARTING and not (pid is not None and procx.alive(pid)):
            rec = {**rec, "state": FAILED, "said": "起動を回していたプロセスが途中で終わった（同じ中身は新しい番号で送り直す）"}
            self.update(i, rec)
        return rec
