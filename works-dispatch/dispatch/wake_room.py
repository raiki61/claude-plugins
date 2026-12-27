"""待ち受け（wake_hook.py）の、会話の一時の置き場が大きくなりすぎたら本人に知らせる口 Room（room_for が作る）。wake.watch の idle に渡す。
測り方・線・文は tmproom.py に在る。

待ち受けに置くのは、ターンの終わりごとに張られ、会話が裏の処理を待つ間も動いているため。サブエージェントや裏のコマンドが置き場を膨らませる間、
本体の会話はターンを終えて待っていることが多い（2026-12-23 の 14 GB は、裏のサブエージェントが 3 分で作り、その間に本体はターンを
終えて待っていた。タスク 917e0a）ので、Stop フックだけでは、次の
ターンの終わりまで見つからない。ターンを止めず、待たせもしない。長いターンの途中では知らせない。
"""

from __future__ import annotations

import json
import os
import shutil
import typing

from kit import filex
import placeattrs
import tmproom
import wakenames
import wakestate
from ports import chat

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from waketypes import WakePlan
    from smalltypes import RoomKept

EVERY = 60.0   # 測る間（秒）
SHARE = 20     # 測るのにかかった秒の何倍を次まで空けるか（ファイルの多い置き場や重い機械でも、測る手間を時間の 5% までにする）
MARK = "works-dispatch-tmp-told"   # 前の知らせの控え（tmproom.judge の kept）。会話の置き場に置き、会話と一緒に消える（/clear の後も残る）


def _free(path: str) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


class Room:
    """周ごとに呼ばれ、EVERY 秒ごとに置き場を測る。知らせるときだけ文を返す（tmproom.judge）。張ってすぐの周にも測る。
    終わりと起動し直しの印が在る間は知らせない（会話が終わる所で、置き場も一緒に消える）。compact の印が在る間も知らせない（compact の
    最中で、その後の会話の始まりの待ち受けが知らせる）。区切りの印（--rest）では黙らない
    （空にできる会話なら、待ち受けは周の前の check で空にして終わっている。ここに来たのは、裏の処理などで空にできずに待つ会話）。
    控えを書けなければ知らせない（知らせた文で始まったターンの終わりに、また同じ文を送り続けないため。訳は待ち受けの出力に残す。
    線を超えたのが、ディスクが満杯になった後に初めて見つかった会話には届かない）。"""

    def __init__(self, got: WakePlan, job_dir: str, sight: placeattrs.Sight = placeattrs.Sight(), measure: Callable[[str], dict[str, int]] = tmproom.measure, free: Callable[[str], int | None] = _free) -> None:
        self.got, self.tmp, self.mark = got, os.path.join(job_dir, "tmp"), os.path.join(job_dir, MARK)
        self.sight, self.measure, self.free = sight, measure, free
        self.due = sight.now()

    def __call__(self) -> str | None:
        start = self.sight.now()
        if start < self.due:
            return None
        try:
            return self._look()
        except Exception as e:  # 測れなくても待ち受けは止めない（止めると知らせと順番待ちを渡す者が居なくなる）
            filex.warn(f"注記: 会話の一時の置き場の大きさを知らせられない（{type(e).__name__}: {getattr(e, 'strerror', None) or e}）")   # 書きかけの名前を入れず、同じ訳を 1 度にする
            return None
        finally:
            end = self.sight.now()
            self.due = end + max(EVERY, SHARE * (end - start))

    def _look(self) -> str | None:
        sizes = self.measure(self.tmp)
        kept = typing.cast("RoomKept", filex.read_dict(self.mark) or {})
        tell, keep = tmproom.judge(sizes.get(self.tmp, 0), kept, self.sight.now())
        if tell:
            attrs = self.sight.attrs_of(self.got["cwd"])
            if any(attrs.value(k) for k in (wakenames.FINISHED, wakenames.RESTARTING, wakenames.COMPACT)):
                return None
            wakestate.waiting_kept(self.got["inbox"], self.got["place"])   # このターンで --tree の長い待ちの時計を戻さない（keepalive と同じ）
        if keep != kept:
            filex.replace(self.mark, json.dumps(keep))
        return tmproom.note(self.tmp, sizes, self.free(self.tmp)) if tell else None


def room_for(got: WakePlan, env: Mapping[str, str] = os.environ) -> Room | None:
    """この待ち受けが置き場を見るなら Room。裏の会話でない（置き場 CLAUDE_JOB_DIR が無い）なら None。"""
    job_dir = env.get(chat.JOB_ENV)
    return Room(got, job_dir) if job_dir else None
