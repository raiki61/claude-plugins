"""部署の会話と窓に、一覧の回が手を出さない訳。受け持つのは、部署にまだ手が要るか（会話が作業中・結果報告していないタスク・順番待ち・ローカルの作業。
busy）と、人が窓で打っている途中か（typing）の見分け。手を出す側（窓を閉じる catchup_stepback.py・畳む catchup_fold.py）は、ここの訳が無いことを
確かめてから進める。catchup_depts.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING   # typing は下の関数の名前と重なる

import catchup_sent
import wakequeue
from nodes import clean, deliver
from ports import chat, term

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from porttypes import Session
    from wiring import Ports


def busy(ports: Ports, path: str, mine: Iterable[Session], landed: Callable[[], object] | None = None) -> str | None:
    """部署の窓を閉じない訳（無ければ None）。mine はその場所の会話の一覧の行。landed（引数なしで呼ぶ関数）が真を返せば、remote の
    どのブランチにも無い commit をローカルの作業と数えない（gitx.unpushed。マージの後に head のブランチが消えた PR の部署。--done と同じ）。"""
    if any(s.get("state") == "blocked" or (s.get("status") or s.get("state")) not in ("idle",) + clean.DONE for s in mine):
        return "会話が作業中か回答待ち"
    attrs = ports.attrs(path)
    if attrs.ask and attrs.delivered != attrs.ask:
        return f"結果報告していないタスク（タスク番号 {attrs.ask}）が在る"
    common, place = ports.git.common_dir(path), ports.git.git_dir(path)
    if not (common and place) or wakequeue.queued(deliver.inbox_of(common), place):
        return "順番待ちにタスクが在るか、順番待ちを読めない"
    if not ports.is_clean(path):
        return "未コミットの変更が有る"
    rec = catchup_sent.sent_of(attrs)
    # PR の部署の HEAD が /catchup を送った時の head のままなら、remote に見えない commit は作者の force-push で消えた物（ローカルで
    # 積んだ物でない）なので、そのブランチの stash だけを見る（送り直しの catchup_sent.local_work と同じ見分け）
    if (ports.stashed(path, ports.branch(path) or "") if rec["head"] and ports.head_sha(path) == rec["head"]
            else ports.unpushed(path, landed=landed)):
        return "ローカルにしか無い commit か stash が有る"
    return None


def typing(ports: Ports, workspace: str | None) -> str | None:
    """部署の窓で attach の画面の入力フィールドに、人の打ちかけの字が在るか、入力フィールドが見えなければ、その訳（無ければ None）。
    窓が無ければ None。"""
    if not workspace:
        return None
    try:
        for x in [x["pane_id"] for x in ports.term.panes() if x.get("workspace_id") == workspace]:
            if not any(" attach " in f" {c} " for c in ports.term.foreground(x)):
                continue
            typed = chat.typed(ports.term.read(x, 40, ansi=True))
            if typed is None:   # 字を受けられる形でない画面（確かめの画面など）。打ちかけが無いと言い切れないので畳まない（unstick.restart_quiet と同じ）
                return f"窓 {x} の入力フィールドが見えない"
            if typed:
                return f"窓 {x} の入力フィールドに打ちかけの字が在る"
    except term.Error as e:
        return f"窓を読めない（{e}）"
    return None
