"""--board の見張りが持つ、作った中身と版の数（Snapshot）。ログの更新を見て射影を作り直し、ページの要求へ出来た物を返す。
HTTP の受け手（boardhttp）・起動と止める手順（board）・読み手（boardview）は持たない。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import typing

import mdview
import boardview
from nodes import deliver
from taskcore.views import files_of

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from taskcore.viewtypes import FileRef
    from collections.abc import Callable, Sequence
    from mdtypes import TextAnswer, TextFile
    CommonDir = Callable[[str], str | None]

POLL = 1.0       # ログの更新を見る間隔（秒）
MIN_GAP = 2.0    # 作り直しの最短の間隔（秒）。ログの行が続けて書かれても、作り直しは 2 秒に 1 度まで


class Snapshot:
    """作った中身と版の数。作り直すのは見張りの糸だけで、ページの要求は出来た物を読むだけ（見る人の居ない間は作り直さず、印だけ付ける）。"""

    def __init__(self, starts: Sequence[InboxDir], common_dir: CommonDir, now: Callable[[], float] = time.time) -> None:
        self.starts, self.common_dir, self.now = starts, common_dir, now
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.body, self.version, self.dirty, self.clients, self.last = b"", 0, True, 0, 0.0
        self.sig: tuple[tuple[str, int | None, int | None], ...] | None = None
        self.watching: list[str] = []
        self.files: dict[AskId, list[FileRef]] = {}   # タスク番号 → /text が出してよいファイル（files_of。作り直すたびに入れ替える）

    def signature(self) -> tuple[tuple[str, int | None, int | None], ...]:
        out: list[tuple[str, int | None, int | None]] = []
        for p in self.watching or [os.path.join(x, deliver.LOG) for x in self.starts]:
            try:
                st = os.stat(p)
                out.append((p, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((p, None, None))
        return tuple(out)

    def build(self) -> None:
        with self.build_lock:
            sig = self.signature()
            got = boardview.read_view(self.starts, self.common_dir)
            inboxes, rows, _ = got
            body = json.dumps(boardview.model(got, self.now()), ensure_ascii=False).encode("utf-8")
            files = files_of(rows)
            with self.cond:
                self.files = files
                self.watching = [os.path.join(x, deliver.LOG) for x in inboxes]
                self.sig = sig if self.watching == [s[0] for s in sig] else self.signature()
                self.body, self.dirty, self.last = body, False, time.monotonic()
                self.version += 1
                self.cond.notify_all()

    def fresh(self) -> tuple[bytes, int]:
        """ページの要求の前に: 作り直しの印が有れば作り直す。"""
        if self.dirty or not self.body or self.signature() != self.sig:   # 見張りの 1 秒の間に変わった物も古いまま返さない
            self.build()
        with self.cond:
            return self.body, self.version

    def text(self, receipt: AskId) -> bytes | None:
        """/text: タスク番号のタスクの本文と結果報告の字の JSON（形は mdtypes.TextAnswer。html は
        text を Markdown として描いた物〔mdview.render〕、outline は見出しで分けたセクションの並び〔mdview.outline。分けられなければ null〕）。読むのは、今のログの
        行の file に書かれたファイル（files_of）だけで、要求からパスは受け取らない。タスク番号がログに無いか、どのファイルも読めなければ None。"""
        self.fresh()
        with self.cond:
            files = list(self.files.get(receipt) or [])
        texts: list[TextFile] = [{**f, "text": t, "html": mdview.render(t), "outline": mdview.outline(t, boardview.holder_at)} for f in files if (t := boardview.read_text(f["path"])) is not None]
        if not texts:
            return None
        answer: TextAnswer = {"id": receipt, "texts": texts}
        return json.dumps(answer, ensure_ascii=False).encode("utf-8")

    def watch(self, stop: threading.Event) -> None:
        while not stop.wait(POLL):
            try:
                if self.signature() != self.sig:
                    if self.clients and time.monotonic() - self.last >= MIN_GAP:
                        self.build()
                    elif not self.clients:
                        self.dirty = True
            except Exception as e:   # 見張りの糸は落とさない（ログの読み方の誤りで止まると、ページが黙って古いままになる）
                print(f"注記: 作り直しに失敗した（{type(e).__name__}: {e}）。次の更新で作り直す", file=sys.stderr, flush=True)

    def wait(self, seen: int, every: float) -> tuple[bytes, int]:
        with self.cond:
            self.cond.wait_for(lambda: self.version != seen, every)   # every 秒ごとに起きて空の知らせを送る（期限ではない）
            return self.body, self.version
