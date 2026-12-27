"""--board と --settle と MCP の stdio が共に使う、ログと結果報告のファイルを読む手と射影。HTTP の待ち受け・ログの写し・--settle の書く側は持たない（boardhttp・boardsnap・boardsettle）。

中身（射影。保存せず毎回作り直す。model）は、I/O の無い部分をタスク管理の芯 taskcore/views・taskcore/questions に置き、ここは要約のファイルを
読む手（owner_questions_of・read_text）を付けて呼ぶ。射影の中身: ログの行（目標の行 goal・goal_update・goal_link を含む。taskcore/goal）と、持ち主の問いを読む
結果報告のファイルから、設計 docs/specs/2026-12-05-goals-board-design.md の 5 のセクション（「要対応」「目標」「AI が追っている物」「領域」「完了」）を
作る。タスクの状態は A2A の語（working・input_required・completed・canceled・failed。a2a）で、ログの射影（taskcore/ledger）の状態と、
閉じていない持ち主の問い（結果報告の未解決の質問のうち担当者が owner:choose・owner:confirm で、種類 settled の行〔--settle〕で閉じていない物）と、
受けた部署を畳んだ retired の行から決める。自分が完了・取り消しでも、木の下（子と続き）に完了・取り消しでないタスクが在れば、
その状態を親に繰り上げた木の状態（rollup）を札とセクションに使う。正本はログだけで、md は読まない（持ち主 2026-12-05「todo.mdを使ってBIしてるの？」「使わないでほしい」）。
読む手: read_view（ログをたどる）・questions・model・holder_at・gist_of・inbox_for（タスク番号から受信箱を引く）。
"""

from __future__ import annotations

import os
import re
import typing

import deliver_front
import deliver_legacy
import todo
from nodes import deliver
from taskcore import ledger, remind
from taskcore import questions as Q
from taskcore import views as V
from taskcore.questions import OWNER

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Sequence
    from taskcore.viewtypes import LedgerView, LogRow, Question
    from taskcore.pagetypes import Page
    from taskcore.questions import OwnerQuestions
    CommonDir = Callable[[str], str | None]
    TextReader = Callable[[str | None], str | None]


def _last_holder(item: str) -> re.Match[str] | None:
    """箇条の 1 件の、最後に始まる「担当者:」の当たり。finditer は重ならない当たりしか返さず、問いが「担当者:」の字を含むと最初の当たりが
    行末まで食って持ち主の字を取り違えるので、始まりを 1 字ずつ送って探し直す。"""
    last, pos = None, 0
    while (m := deliver_legacy.HOLDER_RE.search(item, pos)):
        last, pos = m, m.start() + 1
    return last


def holder_at(line: str) -> tuple[int, str] | None:
    """箇条の 1 行の末尾の「担当者: <名前>」→ (「担当者」の字の始まりの位置, 名前)。末尾に無ければ None。本文のパネルの未解決の質問の札
    （mdview.outline の holder）に渡す。読み方は結果報告の書き方（deliver_front.render_open）を知る deliver_legacy.HOLDER_RE の 1 か所に寄せる。"""
    last = _last_holder(line)
    if last and not line[last.end():].strip() and (name := last.group(1).strip()):   # 名前の後ろに句点などの字が続く物は、文の中の語と見る
        return last.start(), name
    return None


def owner_questions_of(text: str) -> list[tuple[str, str | None, str]] | None:
    """結果報告のファイルから、担当者が持ち主の未解決の質問の並び [(choose か confirm, 問い, 重大度〔P0〜P2。書かなければ P2〕)]。受信箱に置いた要約は、頭書きの [[open]] を
    本文の「## 未解決の質問」の箇条（`- 問い 担当者: 持ち主（価値で選ぶ）`）に直してあるので、そこをログの holders と同じ割り方
    （deliver_legacy.open_items）で読む。頭書きの [[open]] が残っている物はそちらを読む。読めなければ None。"""
    data, body, problems = deliver_front.front(text)
    if problems:
        return None
    if isinstance(data.get("open"), list):
        return [(OWNER[q["holder"].strip()], " ".join(str(q.get("question") or "").split()), Q.severity_value(q.get("severity"))) for q in data["open"]
                if isinstance(q, dict) and OWNER.get(str(q.get("holder") or "").strip())]
    out: list[tuple[str, str | None, str]] = []
    for item in deliver_legacy.open_items(deliver.parse(body, {deliver.OPEN}).get(deliver.OPEN) or ""):
        last = _last_holder(item)   # 担当者は行の末尾に付く（deliver_front.render_open）ので、最後の「担当者:」から読む
        kind = OWNER.get(last.group(1).strip()) if last else None
        if last and kind:
            head = item[:last.start()]
            level = deliver_front.SEVERITY_TAIL_RE.search(head)   # 担当者の前の重大度の札（deliver_front.render_open）。問いの字には入れない
            if level:
                head = head[:level.start()]
            out.append((kind, " ".join(deliver_legacy.ITEM_RE.sub("", head, count=1).split()) or None, level.group(1) if level else Q.SEVERITY_DEFAULT))
    return out


_READ: dict[str, tuple[tuple[int, int], str]] = {}   # 要約のファイルの字を、パスと更新時刻と大きさで覚える（見ている人が居る間、作り直しのたびに千件余りを読み直さない）


def read_text(path: str | None) -> str | None:
    if path is None:
        return None
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        hit = _READ.get(path)
        if hit and hit[0] == key:
            return hit[1]
        with open(path, encoding="utf-8") as f:
            text = f.read()
        _READ[path] = (key, text)
        return text
    except (OSError, UnicodeDecodeError, TypeError):
        return None


# ---- --board の射影（設計 docs/specs/2026-12-05-goals-board-design.md の 5） ----

def _owner_qs(read: TextReader) -> OwnerQuestions:
    """要約のファイルのパス → 持ち主の未解決の質問の並び（owner_questions_of）か、読めなければ None。芯（taskcore）に渡す読み手。"""
    def get(path: str | None) -> list[tuple[str, str | None, str]] | None:
        text = read(path)
        return owner_questions_of(text) if text is not None else None
    return get


def gist_of(text: str) -> str | None:
    """結果報告の要約の字から、結論の頭の 1 行（お知らせの完了の行に添える。箇条の印と引用の印は外す）。結論が無いか空なら None。読み方は
    --deliver が要約を読む deliver_front.front・deliver.parse と同じ（頭書きを外し、「## 結論」か行の頭の「結論:」で始まる項目）。"""
    _, body, problems = deliver_front.front(text)
    if problems:
        return None
    for line in (deliver.parse(body, {deliver.CONCLUSION_ITEM}).get(deliver.CONCLUSION_ITEM) or "").splitlines():
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)]|>)\s+", "", line).strip()
        if line:
            return line
    return None


def _gist(read: TextReader) -> Callable[[str], str | None]:
    """要約のファイルのパス → 結論の 1 行（gist_of）か None。芯（taskcore.views.model）に渡す読み手。"""
    def get(path: str) -> str | None:
        text = read(path)
        return gist_of(text) if text is not None else None
    return get


def questions(rows: Sequence[LogRow], view: LedgerView, read: TextReader = read_text) -> list[Question]:
    """taskcore.questions.questions に、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return Q.questions(rows, view, _owner_qs(read))


class Reading(typing.NamedTuple):
    """たどって読んだログとその射影（read_view の答え）。inboxes は受信箱の並び、rows はログの行、view は rows を木にした射影（ledger.build）。"""
    inboxes: list[InboxDir]
    rows: list[LogRow]
    view: LedgerView


def model(got: Reading, now: float, notes: Sequence[str] = (), read: TextReader = read_text) -> Page:
    """読んだログ got（Reading）から taskcore.views.model を、要約のファイルを read で読む読み手を付けて呼ぶ。"""
    return V.model(got.rows, got.view, now, V.Reader(_owner_qs(read), _gist(read)), V.Origin(got.inboxes, notes))


def read_view(starts: Sequence[InboxDir], common_dir: CommonDir) -> Reading:
    """打った場所の会社の受信箱から --todo と同じくログをたどって読んだ Reading を返す。--board の Snapshot（boardsnap）と、
    MCP の stdio（mcp_stdio。毎回読み直す）が使う。"""
    inboxes, rows = todo.inboxes_from(starts, common_dir)
    view = ledger.build(rows, title_of=lambda f: deliver_legacy.task_title(f, 80), questions_of=todo.questions, reminders=remind.project(rows))
    return Reading(inboxes, rows, view)


def inbox_for(starts: Sequence[InboxDir], common_dir: CommonDir) -> Callable[[AskId], tuple[InboxDir, InboxDir] | None]:
    """タスク番号 → (受けた会社の受信箱, 頼んだ会社の受信箱) か None を返す関数（受け口の層の inbox_for。設計の 3 の「書く先と読む先」）。
    受けた会社は、そのタスクの ask の行の宛先（to.company。断られた行〔status が failed〕の宛先は、ほかに行が無いときだけ。幾つも在れば最初の頼み）の名前の受信箱。読んだ受信箱に無ければ、ask の行の在る受信箱。頼んだ会社は、
    ask の行の在る受信箱のうち受けた会社でない物（無ければ受けた会社と同じ）。"""
    def find(tid: AskId) -> tuple[InboxDir, InboxDir] | None:
        inboxes, _ = todo.inboxes_from(starts, common_dir)
        holding, asks = [], []
        for inbox in inboxes:
            mine = [r for r in deliver.records(inbox) if r.get("kind") == "ask" and r.get("id") == tid and isinstance(r.get("to"), dict)]
            if mine:
                holding.append(inbox)
                asks += mine
        if not holding:
            return None
        asks.sort(key=lambda r: (r.get("status") == "failed", r.get("at") or 0))   # どの会社から読み始めても同じ答えにする
        named = [to["company"] for r in asks if isinstance(to := r.get("to"), dict) and to.get("company")]
        company = named[0] if named else None
        dest = next((x for x in inboxes if company and ledger.company_of_inbox(x) == company), holding[0])
        return dest, next((x for x in holding if x != dest), dest)
    return find
