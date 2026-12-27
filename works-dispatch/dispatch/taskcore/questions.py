"""持ち主への質問（結果報告の未解決の質問のうち、担当者が持ち主の物）と、それを閉じた印（種類 settled の行。--settle）の射影。I/O を持たず、
要約のファイルを読む関数は呼ぶ側（boardview.py）から受ける。設計は docs/specs/2026-12-06-task-core-design.md。"""

from __future__ import annotations

import dataclasses
import os
import typing
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.wordtypes import ActedHow, OwnerAct, Severity
    from taskcore.viewtypes import Acted, Answered, Group, HolderRow, LedgerView, LogRow, Member, Question, Reply, RowParty, Settled

OwnerQuestions = typing.Callable[[typing.Optional[str]], typing.Optional[Sequence[tuple[str, typing.Optional[str], str]]]]   # 要約のファイルのパス → 持ち主の問い（questions の owner_qs）

OWNER_KEYS = {"owner:choose": "持ち主（価値で選ぶ）", "owner:confirm": "持ち主（確認してからやる）"}   # 担当者の持ち主の値 → 見せる字
SEVERITIES: tuple[Severity, ...] = ("P0", "P1", "P2")   # 重大度（Gas Town の gt escalate の 3 段）。重い順。P0 は部署が止まっていて答えまで進めない物、P1 は今日中に答えが要る物、P2 はそれ以外
SEVERITY_DEFAULT: typing.Final = "P2"   # 書かなければ P2（severity の無い古い行も P2 と読む）
SETTLED: typing.Final = "settled"   # ログの行の種類: 持ち主の未解決の質問を閉じた（--settle）
_ACTS: dict[str, OwnerAct] = {"owner:choose": "choose", "owner:confirm": "confirm"}
OWNER = {**{OWNER_KEYS[k]: act for k, act in _ACTS.items()}, **_ACTS}   # 見せる字（ログの holders）か頭書きの値（owner:choose）→ choose・confirm


def severity_value(value: object) -> Severity:
    """重大度の値 → P0〜P2。書かないか、P0〜P2 でない値なら P2。"""
    return next((x for x in SEVERITIES if x == value), SEVERITY_DEFAULT)


def heaviest(levels: Iterable[object]) -> Severity:
    """重大度の並びの一番重い段（P0 が一番重い）。空なら P2。"""
    return min((severity_value(x) for x in levels), key=SEVERITIES.index, default=SEVERITY_DEFAULT)


def company_of_file(path: str | None) -> str | None:
    """本文・要約のファイルのパスから会社の名前（受信箱のフォルダの上の clone の名前）。受信箱の中でなければ None。"""
    if not path:
        return None
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 3):
        if parts[i + 1:i + 4] == [".git", "company", "inbox"]:
            return parts[i] or None
    return None


def settled_of(rows: Iterable[LogRow]) -> dict[str, Settled]:
    """種類 settled の行から {結果報告の番号: {"all": 時刻か None, "n": {番号: 時刻}}}。n の無い行は、その結果報告の持ち主の問いを全部閉じる。"""
    out: dict[str, Settled] = {}
    for r in rows:
        deliver = r.get("deliver")
        if r.get("kind") != SETTLED or not deliver:
            continue
        got = out.setdefault(deliver, {"all": None, "n": {}})
        ns = r.get("n")
        if ns:
            for n in ns:
                got["n"].setdefault(n, r.get("at"))
        elif got["all"] is None:
            got["all"] = r.get("at")
    return out


def _owner_rows(rows: Iterable[LogRow]) -> list[tuple[AskId, LogRow, list[tuple[OwnerAct, str | None, Severity]]]]:
    """持ち主の問いを持つ結果報告の番号と行と、その問いの並び [(番号, 行, [(choose か confirm, 元の問い〔holders の of〕か None, 重大度〔holders の severity。無ければ P2〕)])]。本物の結果報告（失敗の行と、
    待ち受けへの知らせを除く）で、同じ番号の行は最初の 1 つだけ（2 つのログに在っても 1 度だけ数える）。"""
    seen: set[AskId] = set()
    out: list[tuple[AskId, LogRow, list[tuple[OwnerAct, str | None, Severity]]]] = []
    for r in rows:
        i = r.get("id")
        if r.get("kind") != "deliver" or isinstance(r.get("to"), str) or r.get("status") == "failed" \
                or not isinstance(r.get("holders"), list) or not i or i in seen:
            continue
        owned = [(OWNER[h["holder"]], of if isinstance(of := h.get("of"), str) and of else None, severity_value(h.get("severity")))
                 for h in _owned(r)]
        if owned:
            seen.add(i)
            out.append((i, r, owned))
    return out


def _settled(mark: Settled, n: int) -> float | None:
    return min((t for t in (mark["all"], mark["n"].get(n)) if t is not None), default=None)


def _members(rows: Sequence[LogRow]) -> tuple[list[Member], dict[str, str]]:
    """(持ち主の問いの並び, 写しから元の問いを引く表)。"""
    settled = settled_of(rows)
    members: list[Member] = []
    link: dict[str, str] = {}
    for i, r, owned in _owner_rows(rows):
        mark: Settled = settled.get(i, {"all": None, "n": {}})
        for n, (kind, of, severity) in enumerate(owned, 1):
            key = f"{i}#{n}"
            members.append({"key": key, "deliver": i, "ask": r.get("ask"), "n": n, "kind": kind, "severity": severity, "at": r.get("at"),
                            "file": r.get("file"), "row": r, "closed": _settled(mark, n)})
            if of:
                link[key] = of
    return members, link


def _root(link: Mapping[str, str], key: str) -> str:
    """問い key の写しの元をたどった、束の id。"""
    seen: set[str] = set()
    while key in link and key not in seen:   # 輪（壊れたログ）は 1 度たどった所で止める
        seen.add(key)
        key = link[key]
    return key


def _group(gid: str, ms: list[Member]) -> Group:
    """id が gid の 1 つの束。ms の並びと各問いの severity はここでそろえる。"""
    ms.sort(key=lambda m: (_stamp(m["at"]), m["key"]))
    closed = min((m["closed"] for m in ms if m["closed"] is not None), default=None)
    level = heaviest(m["severity"] for m in ms)
    for m in ms:
        m["severity"] = level
    return {"id": gid, "members": ms, "rep": ms[-1], "settled": closed, "severity": level}


def groups(rows: Sequence[LogRow]) -> list[Group]:
    """持ち主の問いを、同じ問いの写し（結果報告の [[open]] の of で元の問いを指した物）ごとに束ねた並び。1 つの束が 1 つの問いで、
    id は元の問い（一番下の結果報告の「結果報告の番号#番号」。番号は、その結果報告の持ち主の問いを書かれた順に 1 から数えた物で、
    --settle の #番号と同じ）。members は束に入る問いの並び（元と写し。時刻の順）で、各々 {"key", "deliver", "ask", "n", "kind", "severity", "at",
    "file", "row"}。severity は束の中の一番重い段（heaviest。写しと元を束ねた問いは、束の全部の問いで同じ値）。settled は、束のどれかを閉じた一番早い時刻（元と写しのどこで閉じても、束の全部が閉じる）か None。rep は持ち主に
    出す代表（一番遅く届いた問い。上へ返した一番上の写しで、持ち主はそのタスクの問いとして見る）。of の指す先がたどったログに無ければ、
    of の字をそのまま束の id にする（元が別の会社のログに在って読めなくても、写しどうしは同じ束に入る）。"""
    members, link = _members(rows)
    out: dict[str, list[Member]] = {}
    for m in members:
        out.setdefault(_root(link, m["key"]), []).append(m)
    return [_group(gid, ms) for gid, ms in out.items()]


def _stamp(at: object) -> float:
    return at if isinstance(at, (int, float)) else 0


def asking(rows: Sequence[LogRow]) -> set[AskId | None]:
    """閉じていない持ち主の問いが在るタスクの番号の集まり。行だけで決まる（問いの数はログの holders の数）ので、要約のファイルを読まない。
    --todo の開いているか（ledger.build）と --board の入力待ち（views.states）が同じ答えを出すのに使う（設計 6 の 5）。写しで束ねた問いは、
    束の代表（groups の rep。上へ返した一番上の写し）のタスクだけが持つ（同じ問いを 2 つのタスクの回答待ちに出さない）。"""
    return {g["rep"]["ask"] for g in groups(rows) if g["settled"] is None}


def questions(rows: Sequence[LogRow], view: LedgerView, owner_qs: OwnerQuestions) -> list[Question]:
    """持ち主の問いの並び（閉じた物も含む。各々に settled〔閉じた時刻か None〕）。1 つの束（groups。元と、of で指した写し）を 1 件にし、
    ask・deliver・n・text・at（届いた時刻）・reply（答えを届ける先。_reply）は代表（rep）の物、id は束の id（元の問い）、since は束で一番早く届いた時刻、members は束の全部の問い
    （{"deliver", "ask", "n", "file", "severity"}。--settle が全部に閉じた印を書く。severity は束の一番重い段）。1 つの結果報告の行が 2 つのログに在っても 1 度だけ数える。問いの字は
    owner_qs（要約のファイルのパス → [(choose か confirm, 問い, 重大度)] か、読めなければ None。boardview.py が渡す）で引き、読めないか数が
    ログの holders と合わなければ None。severity は束の一番重い段（P0〜P2。古い行は P2）。owner_qs の各件は (choose か confirm, 問い, 重大度) で、
    問いの字だけを使う（重大度はログの行から引く）。"""
    out: list[Question] = []
    texts: dict[str | None, Sequence[tuple[str, str | None, str]] | None] = {}

    def text_of(m: Member) -> str | None:
        path = m["file"]
        if path not in texts:
            texts[path] = owner_qs(path)
        qs = texts[path]
        return qs[m["n"] - 1][1] if qs is not None and len(qs) == len(_owned(m["row"])) else None
    for g in groups(rows):
        rep = g["rep"]
        task = view["tasks"].get(rep["ask"]) if rep["ask"] else None
        company = (task["to"]["company"] if task else None) or company_of_file(rep["file"])
        row, sender = rep["row"], rep["row"].get("from")
        out.append({"id": g["id"], "deliver": rep["deliver"], "n": rep["n"], "kind": rep["kind"], "severity": g["severity"], "ask": rep["ask"],
                    "company": company, "who": sender.get("name") if isinstance(sender, dict) else None,
                    "title": task["title"] if task else None, "text": text_of(rep), "since": g["members"][0]["at"], "at": rep["at"],
                    "file": rep["file"], "reply": _reply(row),
                    "settled": g["settled"],
                    "members": [{"deliver": m["deliver"], "ask": m["ask"], "n": m["n"], "file": m["file"], "severity": m["severity"]}
                                for m in g["members"]]})
    return out


def _reply(row: LogRow) -> Reply:
    """持ち主の答えを届ける先: 問いを載せた結果報告を受けた会話（結果報告の行の to）。{"wake": 宛先の「会社/名前」か None, "name": 依頼元の
    名前か None}。問いの答えで次を決めるのは、結果報告を受けて問いを持ち主へ渡した依頼元なので、タスクの状態（部署が次の仕事に移った・
    畳まれた）によらず、ここへ届ける（タスク c76400）。"""
    to = row.get("to")
    if not isinstance(to, dict):
        return {"wake": None, "name": None}
    return {"wake": to.get("wake") or None, "name": to.get("name") or None}


ACTED = {"ask": "続きのタスクを出した", "for": "--deliver --for で自分の依頼元へ結果報告を回した", "note": "足し（--note）を送った"}   # 閉じ忘れの疑いの訳


def _same_party(a: RowParty | str | None, b: RowParty | str | None) -> bool:
    """2 つの行の from・to（辞書）が同じ会話か。会社が両方に在って違えば別。名前が両方に在れば名前で（アカウントを替えると会話の id が替わる）、無ければ会話の id で見る。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if a.get("company") and b.get("company") and a["company"] != b["company"]:
        return False   # 別の会社に同じ名前の部署が在っても、同じ会話とは見ない
    if a.get("name") and b.get("name"):
        return a["name"] == b["name"]
    return bool(a.get("session")) and a.get("session") == b.get("session")


def _acting_keys(r: LogRow) -> list[str]:
    """行 r がタスクを動かしうるなら、そのタスクの番号（そのままか末尾の 6 文字）の並び。_acted_on の索引に使う。"""
    kind = r.get("kind")
    if kind == "ask":
        causes = r.get("causes")
        return [k for k in [r.get("cause"), *(causes if isinstance(causes, list) else [])] if isinstance(k, str) and k]
    key = r.get("for") if kind == "deliver" else r.get("ask") if kind == "note" else None
    return [key] if isinstance(key, str) and key else []


def _acted_on(r: LogRow, task: str) -> ActedHow | None:
    """行 r が、タスク task を動かした行なら ACTED の鍵（ask・for・note）、でなければ None。失敗の行と知らせの行は数えない。"""
    if r.get("status") == "failed" or isinstance(r.get("to"), str):
        return None
    kind = r.get("kind")
    if kind == "ask" and (r.get("cause") == task or task in (r.get("causes") or [])):
        return "ask"
    if kind == "deliver" and hit(r.get("for"))(task):
        return "for"
    if kind == "note" and hit(r.get("ask"))(task):
        return "note"
    return None


def _acted_after(candidates: Iterable[LogRow], rep: Member, task: str) -> list[tuple[LogRow, ActedHow]]:
    """candidates（動かしうる行）のうち、問い rep の届いた後に、その結果報告の行でなく、結果報告を受けた側（行の to）がタスク task を動かした
    行と動かし方の組の並び。"""
    since, to = _stamp(rep["at"]), rep["row"].get("to")
    seen: set[int] = set()
    acted: list[tuple[LogRow, ActedHow]] = []
    for r in candidates:
        if id(r) in seen:
            continue
        seen.add(id(r))
        if _stamp(r.get("at")) > since and r.get("id") != rep["deliver"] and _same_party(r.get("from"), to):
            how = _acted_on(r, task)
            if how:
                acted.append((r, how))
    return acted


def forgotten(rows: Sequence[LogRow]) -> dict[str, Acted]:
    """閉じ忘れの疑い: 閉じていない持ち主の問いの束のうち、代表（rep。持ち主に出す問い）の結果報告を受けた依頼元が、その結果報告より後に
    同じタスクを動かした物。{束の id: {"how"（ACTED の鍵）, "what"（ACTED の訳）, "id"（動かした行の番号）, "at"}}（動かした行の一番早い物）。動かしたと見るのは、
    そのタスクを cause か causes に書いた --ask（続きのタスク）・--deliver --for（依頼元が、さらに自分の依頼元へ結果報告を回した）・--note（足し）で、失敗の行と知らせの行は
    数えない。依頼元が答えを決めて先へ進めたのに --settle を忘れた問いを、持ち主の画面で疑いとして知らせるだけで、閉じはしない
    （動かした訳が問いと別のこともある。閉じるのは --settle）。"""
    acting: dict[str, list[LogRow]] = {}   # タスク番号の末尾の区切り（「-」の後）→ 動かしうる行。問いの束ごとに全部の行を見直さないための索引
    for r in rows:
        for key in _acting_keys(r):
            acting.setdefault(key.rsplit("-", 1)[-1], []).append(r)
    out: dict[str, Acted] = {}
    for g in groups(rows):
        if g["settled"] is not None:
            continue
        rep = g["rep"]
        task = rep["ask"]
        if not task:
            continue
        acted = _acted_after(acting.get(task.rsplit("-", 1)[-1], []), rep, task)
        if acted:
            r, how = min(acted, key=lambda a: (_stamp(a[0].get("at")), a[0].get("id") or ""))
            out[g["id"]] = {"how": how, "what": ACTED[how], "id": r.get("id"), "at": r.get("at")}
    return out


def answered_before(qs: Sequence[Question]) -> dict[str, Answered]:
    """{束の id: 前に答えた問い}。qs は questions の出力。閉じていない問いのうち、同じタスク（代表の ask）に、その問いが届く（at）より前に
    閉じた（--settle）問いが在る物を、答えた後に同じタスクへ届いた新しい問いとして、前に答えた問い（一番遅く閉じた物）の
    {"id", "text", "settled"} を返す。持ち主の画面で、新しい問いを答えた問いと見分けて出すのに使う（タスクの題は同じなので、題では見分けられない）。"""
    closed: dict[str | None, list[Question]] = {}   # タスク番号 → そのタスクの閉じた問い。問いごとに全部の問いを見直さないための索引
    for p in qs:
        if p["settled"] is not None:
            for task in {m["ask"] for m in p["members"]}:
                closed.setdefault(task, []).append(p)
    out: dict[str, Answered] = {}
    for q in qs:
        if q["settled"] is not None:
            continue
        prior = [p for p in closed.get(q["ask"], []) if _stamp(p["settled"]) <= _stamp(q["at"])]
        if prior:
            p = max(prior, key=lambda p: (_stamp(p["settled"]), p["id"]))
            out[q["id"]] = {"id": p["id"], "text": p["text"], "settled": p["settled"]}
    return out


def _owned(row: LogRow) -> list[HolderRow]:
    return [h for h in row["holders"] if isinstance(h, dict) and OWNER.get(h.get("holder") or "")]


def hit(key: str | None) -> Callable[[str | None], bool]:
    """番号の当たり（そのままか、末尾の 6 文字）。"""
    return lambda i: bool(key and i and (i == key or i.endswith(f"-{key}")))


def pick(qs: Sequence[Question], target: str) -> list[Question]:
    """--settle <タスク番号>[#番号] の番号に当たる持ち主の問いの並び。タスク番号は結果報告の番号かタスク番号（どちらも末尾の 6 文字でもよい）。タスク番号
    なら、そのタスクの結果報告の全部の持ち主の問い。#番号は、その結果報告の持ち主の問いの何番目か（1 から）。写しで束ねた問い（questions の
    members）は、束の元と写しのどれの番号でも当たる。"""
    key, _, n = target.partition("#")
    match, n = hit(key.strip()), n.strip()

    def where(field: typing.Literal["deliver", "ask"]) -> list[Question]:
        return [q for q in qs if any(match(m[field]) and (not n or str(m["n"]) == n) for m in q["members"])]
    return where("deliver") or where("ask")


@dataclasses.dataclass(frozen=True)
class Unmatched:
    """番号を問いに引けない訳（why）。"""

    why: str


def resolve(rows: Sequence[LogRow], target: object) -> str | Unmatched:
    """結果報告の [[open]] の of（元の問いの「結果報告かタスクの番号[#番号]」）を、束の id（元の問いの「結果報告の番号#番号」）に引く。
    引けなければ訳（Unmatched）。番号は末尾の 6 文字でもよく、#番号を省けるのは当たる持ち主の問いが 1 つだけのとき。
    写しを指しても、その写しの元（束の id）に引く（3 段の写しも一番下の元を指す）。"""
    key, _, n = str(target).partition("#")
    match, n = hit(key.strip()), n.strip()
    gs = groups(rows)
    fields: tuple[typing.Literal["deliver", "ask"], ...] = ("deliver", "ask")
    for field in fields:
        got = [(g["id"], m) for g in gs for m in g["members"] if match(m[field])]
        if got:
            break
    else:
        return Unmatched("たどったログに、その番号の結果報告かタスクの、持ち主が担当者の未解決の質問が無い（結果報告かタスクの番号。何番目かは #番号）")
    if len({m["deliver"] for _, m in got}) > 1:
        return Unmatched("当たる結果報告が 2 つ以上ある（結果報告の長い番号で指す）: " + "・".join(sorted({m["deliver"] for _, m in got})))
    if n:
        got = [(g, m) for g, m in got if str(m["n"]) == n]
        if not got:
            return Unmatched(f"その結果報告の持ち主の問いに #{n} が無い（番号は持ち主が担当者の問いだけを 1 から数える。--settle の #番号と同じ）")
    if len(got) > 1:
        return Unmatched(f"その結果報告に持ち主の問いが {len(got)} つある。#番号で何番目かを指す（持ち主が担当者の問いだけを 1 から数える）")
    return got[0][0]


def unlinked(rows: Sequence[LogRow], below: Iterable[AskId], ask_id: AskId, linked: Collection[str]) -> list[Group]:
    """--deliver の写しの検査: タスク ask_id の下のタスク（below。ledger の子と続き）の結果報告の、閉じていない持ち主の問いのうち、
    この結果報告の of（linked。束の id の集まり）でも、同じタスクの前の結果報告でも指していない物の並び（各々は groups の束）。
    上へ返すなら of で指し、自分で答えたか要らなくなったなら --settle で閉じる（同じ問いを指さずに写すと、写しを閉じても元が開いたまま残る）。"""
    below = set(below)
    return [g for g in groups(rows) if g["settled"] is None and g["id"] not in linked
            and any(m["ask"] in below for m in g["members"]) and not any(m["ask"] == ask_id for m in g["members"])]


def stale_copies(rows: Sequence[LogRow], below_of: Callable[[AskId | None], Iterable[AskId]]) -> dict[str, str]:
    """--settle --copies: of で指さずに写した問いの、元の側の残り。持ち主の問いを全部閉じた結果報告 P（タスク T）より前に、T の下のタスク
    （below_of(T)。ledger の子と続き）が結果報告した、閉じていない持ち主の問いの束を、{束の id: P の結果報告の番号} で返す（P は写しの側で、
    写しを閉じても元が開いたまま残った物。持ち主が答えたのは写しの側なので、元も閉じてよい）。束のどれかが P より後に届いたか、T 自身の
    結果報告に在る（of で写して、まだ開いている）束は拾わない（持ち主がまだ答えていない問い）。"""
    gs = groups(rows)
    by_deliver: dict[str, list[tuple[Group, Member]]] = {}
    for g in gs:
        for m in g["members"]:
            by_deliver.setdefault(m["deliver"], []).append((g, m))
    out: dict[str, str] = {}
    for d, pairs in by_deliver.items():
        if not all(g["settled"] is not None for g, _ in pairs):
            continue
        rep = pairs[0][1]
        below = set(below_of(rep["ask"]))
        for g in gs:
            if g["settled"] is None and g["id"] not in out and any(m["ask"] in below for m in g["members"]) \
                    and all(_stamp(m["at"]) < _stamp(rep["at"]) and m["ask"] != rep["ask"] for m in g["members"]):
                out[g["id"]] = d
    return out
