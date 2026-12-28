"""--board の見張りが持つ、作った中身と版の数（Snapshot）。ログの更新を見て射影を作り直し、ページの要求へ出来た物を返し、通知へ出来事を渡す。
HTTP の受け手（boardhttp）・起動と止める手順（board）・読み手（boardview）は持たない。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import typing

import mdview
import notify
import boardview
from nodes import deliver
from taskcore.views import files_of

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from taskcore.viewtypes import FileRef
    from collections.abc import Callable, Sequence
    from mdtypes import TextAnswer, TextFile
    from notifytypes import NoticeEvent
    from taskcore.viewtypes import LedgerView, LogRow, Question
    CommonDir = Callable[[str], str | None]

POLL = 1.0       # ログの更新を見る間隔（秒）
MIN_GAP = 2.0    # 作り直しの最短の間隔（秒）。ログの行が続けて書かれても、作り直しは 2 秒に 1 度まで


class Snapshot:
    """作った中身と版の数。作り直すのは見張りの糸だけで、ページの要求は出来た物を読むだけ（見る人の居ない間は作り直さず、印だけ付ける。
    通知〔notifier〕が有効なら、見る人が居なくても作り直し、作り直すたびに知らせる出来事を渡す。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 4）。"""

    def __init__(self, starts: Sequence[InboxDir], common_dir: CommonDir, now: Callable[[], float] = time.time) -> None:
        self.starts, self.common_dir, self.now = starts, common_dir, now
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.body, self.version, self.dirty, self.clients, self.last = b"", 0, True, 0, 0.0
        self.sig: tuple[tuple[str, int | None, int | None], ...] | None = None
        self.watching: list[str] = []
        self.files: dict[AskId, list[FileRef]] = {}   # タスク番号 → /text が出してよいファイル（files_of。作り直すたびに入れ替える）
        # 作る前の仮の射影。読む側は fresh で作ってから読む
        self.view = typing.cast("LedgerView", {"tasks": {}, "roots": []})
        self.qs: list[Question] = []   # API の読み（/api/v1/）が返す射影と持ち主の問い（作り直すたびに入れ替える）
        self.notifier: notify.Notifier | None = None   # 通知（notify.Notifier。有効な物だけ。serve が付ける）
        self.events: list[NoticeEvent] | None = None     # 通知に渡す、今知らせる出来事の並び（notify.events。一度も作れていなければ None で、通知に渡さない）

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
            inboxes, rows, view = got
            body = json.dumps(boardview.model(got, self.now()), ensure_ascii=False).encode("utf-8")
            files = files_of(rows)
            qs = boardview.questions(rows, view)
            events = self._notice_events(rows, view, qs) if self.notifier is not None else None
            with self.cond:
                self.files, self.view, self.qs = files, view, qs
                if events is not None:
                    self.events = events
                self.watching = [os.path.join(x, deliver.LOG) for x in inboxes]
                self.sig = sig if self.watching == [s[0] for s in sig] else self.signature()
                self.body, self.dirty, self.last = body, False, time.monotonic()
                self.version += 1
                self.cond.notify_all()

    @staticmethod
    def _notice_events(rows: Sequence[LogRow], view: LedgerView, qs: Sequence[Question]) -> list[NoticeEvent] | None:
        """知らせる出来事（notify.events）。作れなければ None（前の物を残し、ページの作り直しは止めない）。"""
        try:
            return notify.events(rows, view, qs)
        except Exception as e:   # 出来事の読み方の誤りで、ページの作り直しまで止めない
            print(f"注記: 通知の出来事を作れなかった（{type(e).__name__}: {e}）。次の作り直しで作り直す", file=sys.stderr, flush=True)
            return None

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
        told = None   # 通知に渡した版の数
        while not stop.wait(POLL):
            live = self.clients or self.notifier is not None   # 通知が有効なら、見る人が居なくても作り直す（重さは POLL と MIN_GAP で同じ）
            try:
                if self.signature() != self.sig:
                    if live and time.monotonic() - self.last >= MIN_GAP:
                        self.build()
                    elif not live:
                        self.dirty = True
            except Exception as e:   # 見張りの糸は落とさない（ログの読み方の誤りで止まると、ページが黙って古いままになる）
                print(f"注記: 作り直しに失敗した（{type(e).__name__}: {e}）。次の更新で作り直す", file=sys.stderr, flush=True)
            if self.notifier is not None:
                told = self.tell(told)

    def tell(self, told: int | None) -> int | None:
        """通知に、作り直した版の出来事を渡す（版が進んだか、送れなかった物を送り直す時〔notifier.due〕だけ）。送り〔ネットワーク〕は
        build_lock と cond の外で行い、ページの要求を止めない。ページの要求（fresh）が作り直した版も、ここで拾う。渡した版の数を返す。"""
        assert self.notifier is not None   # watch は通知が有効なときだけ呼ぶ
        with self.cond:
            ver, events = self.version, self.events
        if events is None or (ver == told and not self.notifier.due()):
            return told
        try:
            self.notifier.observe(events)
        except Exception as e:   # 控えのファイルの誤りなどで、見張りの糸を落とさない
            print(f"注記: 通知に失敗した（{type(e).__name__}: {e}）。次の作り直しで送り直す", file=sys.stderr, flush=True)
        return ver

    def wait(self, seen: int, every: float) -> tuple[bytes, int]:
        with self.cond:
            self.cond.wait_for(lambda: self.version != seen, every)   # every 秒ごとに起きて空の知らせを送る（期限ではない）
            return self.body, self.version
