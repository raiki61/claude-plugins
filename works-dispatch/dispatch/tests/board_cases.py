"""test_board.py に在った試験の、複数のファイルで共有する物（ログの行を作る部品・射影を回す部品・偽のブラウザーを動かす部品）。試験は持たない（test_ で始まらない名前にして、import しても試験が二重に回らない）。"""

from __future__ import annotations

import html
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import typing
from taskcore.ids import AskId
import board
import boardview
import deliver_front
from .typed import given
from nodes import deliver
from taskcore import ledger
from taskcore import goal as G
from taskcore import area as AR

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Any, Unpack
    from boardview import TextReader
    from delivertypes import OpenQuestion
    from taskcore.pagetypes import AskEntry, GoalEntry, Page
    from taskcore.viewtypes import LogRow
    from taskcore.wordtypes import RetireStatus


class Write(typing.TypedDict):
    """ページが書いた字 1 つ（board_page.js の writes）。"""

    step: int
    kind: str
    value: str


class Browsed(typing.TypedDict):
    """偽のブラウザーで見た結果（board_page.js の出力。各フィールドの意味は同じファイルの頭のコメント）。"""

    writes: list[Write]
    notifications: list[dict[str, typing.Any]]
    notificationsAfter: list[dict[str, typing.Any]]
    requests: list[dict[str, typing.Any]]
    navigations: list[dict[str, typing.Any]]
    errors: list[str]
    storage: dict[str, str]
    body: dict[str, typing.Any]
    eventSources: int


A, B = AskId("20261201-000001-aaaaaa"), AskId("20261201-000002-bbbbbb")


D1, D2 = AskId("20261202-000001-111111"), AskId("20261202-000002-222222")


G1, G2, G3, G4, G5 = "g-111111", "g-222222", "g-333333", "g-444444", "g-555555"


NOW = time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, -1))   # ローカルの時刻の 2026-12-01 の昼。「要対応」の期限の境目は 12-08（今日から 7 日）


def rid(n: int) -> AskId:
    """タスク番号の形の id（末尾の 6 文字は n の 16 進）。"""
    return AskId(f"20261203-{n:06d}-{n:06x}")


def goal(i: str, at: float, /, **kw: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": G.GOAL, "at": at, **kw}


def link(n: int, at: float, ask_id: str, gid: str) -> LogRow:
    """タスクを目標に結ぶ行（goal_link）。"""
    return {"id": AskId(f"20261205-00000{n}-00000{n}"), "kind": G.LINK, "at": at, "ask": AskId(ask_id), "goal": gid, "by": "相談"}


R1, R2 = "a-aaaaaa", "a-bbbbbb"


def area(i: str, at: float, /, **kw: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": AR.AREA, "at": at, **kw}


def area_link(n: int, at: float, ask_id: str, aid: str) -> LogRow:
    """タスクを領域に結ぶ行（area_link）。"""
    return AR.link_row(AskId(f"20261206-00000{n}-00000{n}"), at, AskId(ask_id), aid, "相談")


GOALS = [goal(G1, 1, title="書類を出す", status="active", due="2026-12-08", summary="メモ", source="owner", by="owner"),
         goal(G2, 2, title="用紙を取る", parent=G1, status="completed", source="owner"),
         goal(G3, 3, title="書いて出す", parent=G1, status="active", due="2026-12-05", source="owner"),
         goal(G4, 4, title="終わった札", status="completed", source="owner", by="owner")]


def ask(i: str, at: float, /, company: str = "co", **kw: Unpack[LogRow]) -> LogRow:
    return {"id": AskId(i), "kind": "ask", "at": at, "status": "sent", "from": {"name": "窓口", "place": "/desk"},
            "to": {"company": company, "name": "担当", "path": "/co/dept"}, "file": None, **kw}


def delivered(i: AskId, ask_id: AskId, at: float, holders: Iterable[str], file: str | None = None) -> LogRow:
    return {"id": i, "kind": "deliver", "ask": ask_id, "at": at, "from": {"name": "担当"}, "file": file,
            "holders": [{"holder": h, "ask": None} for h in holders]}


def copied(i: AskId, ask_id: AskId, at: float, of: str, file: str | None = None, kind: str | None = None) -> LogRow:
    """上へ写して返した持ち主の問い 1 件の結果報告（[[open]] の of で元の問いを指した物。holders の of は --deliver が束の id に引いた物）。"""
    return {"id": i, "kind": "deliver", "ask": ask_id, "at": at, "from": {"name": "窓口"}, "file": file,
            "holders": [{"holder": kind or CHOOSE, "ask": None, "of": of}]}


def gone(i: AskId, at: float, /, company: str = "co", **kw: Unpack[LogRow]) -> list[LogRow]:
    """失敗のタスク: 受けた部署が結果報告せずに畳まれた物（タスク 2816d3 から、出したときに断られたタスク〔ask の status failed〕は失敗でなく
    取り消し）。受けた作業場をタスクごとに分け、その作業場を畳んだ retired の行を後に置く。"""
    place = f"/co/gone-{i[-6:]}"
    row = ask(i, at, company=company, **kw)
    row["to"] = {"company": company, "name": "担当", "path": place}
    return [row, retired(at + 0.5, path=place)]


def retired(at: float, path: str = "/co/dept", status: RetireStatus = "done") -> LogRow:
    """部署を畳んだ行（--retire。retire.py が書く形）。status kept は畳まずに残した行。"""
    return {"kind": "retired", "at": at, "name": "担当", "path": path, "status": status}


CHOOSE, CONFIRM = deliver.OWNER_KEYS["owner:choose"], deliver.OWNER_KEYS["owner:confirm"]


def run(rows: Iterable[LogRow], now: float = NOW, read: TextReader | None = None, inboxes: Sequence[InboxDir] = (), notes: Sequence[str] = ()) -> Page:
    """ログの行から --board の射影（boardview.model）。行は ledger.merge で時刻の順にする。"""
    rows = ledger.merge(list(rows))
    return boardview.model(boardview.Reading(list(inboxes), rows, ledger.build(rows)), now, notes, read or (lambda _: None))


def ids(entries: Iterable[AskEntry | GoalEntry]) -> list[str]:
    return [e["id"] for e in entries]


def _walk_asks(entries: Iterable[AskEntry], out: dict[str, AskEntry]) -> None:
    for e in entries:
        out.setdefault(e["id"], e)
        _walk_asks(e.get("children") or [], out)


def _walk_goals(entries: Iterable[GoalEntry], out: dict[str, AskEntry]) -> None:
    for g in entries:
        _walk_asks(g.get("asks") or [], out)
        _walk_goals(g.get("children") or [], out)


def asks_of(got: Page) -> dict[str, AskEntry]:
    """射影の全部のセクションに出たタスクの項目 {タスク番号: 項目}（木の下のタスクも）。"""
    out: dict[str, AskEntry] = {}
    _walk_asks(got["turn"]["asks"], out)
    _walk_goals(got["goals"], out)
    _walk_goals(got["tracking"]["goals"], out)
    for x in got["areas"]:
        _walk_asks(x["asks"], out)
    _walk_asks(got["unsorted"], out)
    _walk_asks(typing.cast("list[AskEntry]", [i for i in got["done"]["items"] if i["type"] == "ask"]), out)
    return out


def goal_in(entries: Iterable[GoalEntry], gid: str) -> GoalEntry | None:
    """目標の項目の並び（子の目標も）から id の物。"""
    for g in entries:
        if g["id"] == gid:
            return g
        hit = goal_in(g.get("children") or [], gid)
        if hit:
            return hit
    return None


def summary_text(questions: Sequence[OpenQuestion]) -> str:
    """受信箱に置く形の要約（頭書きの [[open]] を本文の「未解決の質問」に直した物）。"""
    return f"## 結論\n完了した\n\n## {deliver.OPEN}\n{deliver_front.render_open(questions)}\n"


NODE = shutil.which("node")


HARNESS = pathlib.Path(__file__).with_name("board_page.js")


# ページの画面の言葉（docs/board.md の「画面の言葉」）。射影の turn は「要対応」、unsorted は「領域」の最後の「領域未設定」、done は「完了」の
# 表示に描く
TURN_HEAD, UNSORTED_HEAD, DONE_HEAD, MORE = "要対応", "領域未設定", "完了", "さらに表示"


BANNER, INBOX_EMPTY = "新しいお知らせ", "お知らせはありません"


INBOX_STATE, VIEW_STATE = "works-dispatch-board:inbox", "works-dispatch-board:view"


STATE_LABELS = {"working": "進行中", "input_required": "回答待ち", "completed": "完了", "canceled": "中止", "failed": "失敗"}


def browse(data: Page, updates: Iterable[Page] = (), permission: str = "granted", storage: dict[str, str] | None = None, texts: Mapping[AskId, Any] | None = None, click: str | None = None, key: str = "") -> Browsed:
    """組んだページ（board.page_template）のスクリプトを偽のブラウザー（tests/board_page.js）で動かす。data は /data と、つないだ直後の SSE の
    update で届く JSON、updates はその後に届く update の並び、key は --board がページに埋める鍵（空なら答える口を出さない）。
    返す物は board_page.js の頭のコメントのとおり。"""
    with tempfile.TemporaryDirectory() as tmp:
        sc = pathlib.Path(tmp, "scenario.json")
        sc.write_text(json.dumps({"data": data, "updates": list(updates), "permission": permission, "storage": storage or {},
                                  "texts": texts or {}, "click": click, "key": key}, ensure_ascii=False), encoding="utf-8")
        page = pathlib.Path(tmp, "board.html")
        page.write_text(board.page_template(), encoding="utf-8")
        p = subprocess.run([given(NODE), str(HARNESS), str(page), str(sc)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"node が止まった: {p.stderr}")
    got: Browsed = json.loads(p.stdout)
    return got


def html_writes(got: Browsed, step: int | None = None) -> str:
    return "\n".join(w["value"] for w in got["writes"] if w["kind"] == "html" and (step is None or w["step"] == step))


def shown(got: Browsed, step: int | None = None) -> str:
    """ページが書いた字（HTML はタグを除いて実体参照を戻す）を書いた順につないだ物。step を渡せばその回に書いた物だけ。"""
    parts = []
    for w in got["writes"]:
        if step is not None and w["step"] != step:
            continue
        parts.append(html.unescape(re.sub(r"<[^>]*>", " ", w["value"])) if w["kind"] == "html" else w["value"])
    return "\n".join(parts)


def last_render(got: Browsed) -> tuple[int, str]:
    """一番新しく描き直した回の字（「要対応」の見出しを含む最後の回）。"""
    steps = sorted({w["step"] for w in got["writes"]}, reverse=True)
    for s in steps:
        text = shown(got, s)
        if TURN_HEAD in text:   # 見出しの字は変数で比べる（tests/value-rules.py の rule3 は定数だけを数える）
            return s, text
    raise AssertionError("「要対応」の見出しを描いていない")


def projected(rows: Iterable[LogRow], now: float | None = None, read: TextReader | None = None) -> Page:
    """ログの行 → ページに届く JSON（boardview.model をそのまま JSON に通した物）。"""
    got: Page = json.loads(json.dumps(run(rows, now=now or NOW, read=read), ensure_ascii=False))
    return got


def inbox_part(got: Browsed, step: int | None = None) -> str:
    """「お知らせ」の表示の HTML（main に描いた字の、view-inbox の section から後）。step を渡せばその回の物、無ければ最後に描いた物。"""
    parts = [w["value"] for w in got["writes"] if w["kind"] == "html" and 'id="view-inbox"' in w["value"] and (step is None or w["step"] == step)]
    if not parts:
        raise AssertionError("「お知らせ」の表示を描いていない")
    return parts[-1][parts[-1].index('id="view-inbox"'):]


def plain(part: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", " ", part))
