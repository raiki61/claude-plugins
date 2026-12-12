"""--settle: 持ち主が担当者の未解決の質問を閉じた印（種類 settled の行）を書く。入口の dispatch.py から呼ぶ。決めた事は docs/board.md。射影の読み手（boardview）は使うだけで、--board の待ち受けは持たない。

--settle <タスク番号>[#番号] … / --settle --before <日付> / --settle --copies: 持ち主が担当者の未解決の質問を閉じた印を、
その結果報告の置き場の受信箱のログに書く。--text に訳。ログは書き換えず、行を足すだけ。上へ返した写し（結果報告の [[open]] の of で元の問いを
指した物）と元は 1 つの問いとして束ね（taskcore.questions.groups）、どれを閉じても束の全部の結果報告に印を書く。--copies は、of の無かった頃に
写して返した問いのうち、写しの側だけ閉じて元の側が開いたまま残った物を拾って閉じる（taskcore.questions.stale_copies）。
"""

import os

import boardview
import todo
from nodes import deliver
from ports import chat
from taskcore import ledger, remind
from taskcore import goal as G
from taskcore import questions as Q
from taskcore.questions import SETTLED, pick


def below_of(view):
    """タスク番号 → そのタスクの木の下（子と続き）の番号の並び。写しの検査（taskcore.questions.unlinked・stale_copies）に渡す。"""
    return lambda i: list(dict.fromkeys(((view["tasks"].get(i) or {}).get("children") or [])
                                        + ((view["tasks"].get(i) or {}).get("follows") or [])))


COPIES_WHY = "写しの結果報告 {} の問いを閉じた後に、元の側が開いたまま残っていた（--settle --copies）"


def settle(a, ports, cwd, out=None):
    """--settle。終了の値を返す。out を渡せば、閉じた数を closed、指した問いがみなもう閉じていたかを already に書く（API の値を返す入口が
    読む。閉じ直しは誤りに見せない。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 3）。写しで束ねた問い（taskcore.questions.groups。元と、of で元を指した写し）は、どれを指しても束の全部
    （元と写しの各々の結果報告）に閉じた印を書く。"""
    common = ports.git.common_dir(cwd)
    if not common:
        print(f"止めた: {cwd} が git でないので、受信箱が決まらない（会社の本社か部署の場所から打つ）")
        return 2
    copies = getattr(a, "copies", False)
    if not a.settle and not a.before and not copies:
        print("止めた: 閉じる問いの番号（結果報告かタスク番号。何番目かは #番号）か、--before <日付> か、--copies を付ける")
        return 2
    _, rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)
    view = ledger.build(rows)
    qs = boardview.questions(rows, view, read=lambda _: None)   # 閉じるのに問いの字は要らない（数だけ holders から）
    chosen, whys = {}, {}
    out = {} if out is None else out
    already = _pick_targets(a.settle or [], qs, chosen)
    if already is None:
        return 2
    if a.before and not _pick_before(a.before, qs, chosen):
        return 2
    if copies:
        _pick_copies(rows, view, qs, chosen, whys)
    out.update(closed=0, already=bool(already) and not chosen)
    if not chosen:
        print("閉じる問いは無い")
        return 0
    marks, whole = _marks(chosen, whys, qs)
    linked = sum(1 for q in chosen.values() if len(q["members"]) > 1)
    if a.dry_run:
        _show_marks(marks, whole, chosen, linked)
        return 0
    _write_marks(a, ports, cwd, common, marks, whole)
    out["closed"] = len(chosen)
    print(f"閉じた: 持ち主の問い {len(chosen)} 件（結果報告 {len(marks)} 件"
          + (f"。うち {linked} 件は写しと元を一緒に閉じた" if linked else "") + "）。--board のページから消える")
    return 0


def _pick_targets(targets, qs, chosen):
    """--settle に渡した番号の問いのうち、閉じていない物を chosen（問いの id → 問い）に足す。返すのは、指した問いがみなもう閉じていた番号の数。
    番号が当たらないか、2 つ以上の結果報告に当たれば訳を出して None（止める）。"""
    already = 0
    for target in targets:
        got = pick(qs, target)
        hit = Q.hit(target.partition("#")[0].strip())
        ids = {m["deliver"] for q in got for m in q["members"] if hit(m["deliver"]) or hit(m["ask"])}   # 番号が当たった結果報告（束の代表でなく）
        if len(ids) > 1:
            print(f"止めた: {target} に当たる結果報告が {len(ids)} 件ある（長いタスク番号で渡す）: {'・'.join(sorted(ids))}")
            return None
        if not got:
            print(f"止めた: {target} に当たる、持ち主が担当者の未解決の質問がログに無い（結果報告かタスク番号。何番目かは #番号）")
            return None
        left = [q for q in got if not q["settled"]]
        if not left:
            already += 1
            print(f"{target} の問いはもう閉じている")
        chosen.update({q["id"]: q for q in left})
    return already


def _pick_before(before, qs, chosen):
    """--before の日時より前に届いた、閉じていない問いを chosen に足す。日時に読めなければ訳を出して偽（止める）。"""
    cut = remind.parse_on(before)
    if cut is None:
        print(f"止めた: --before {before} を日時に読めない（ローカルの時刻の YYYY-MM-DD か YYYY-MM-DDTHH:MM）")
        return False
    chosen.update({q["id"]: q for q in qs if not q["settled"] and G.stamp(q["since"]) < cut})
    return True


def _pick_copies(rows, view, qs, chosen, whys):
    """--copies: 写しの側だけ閉じて元の側が開いたまま残った問いを chosen に足し、whys（問いの id → 訳）に訳を書く。"""
    found = Q.stale_copies(rows, below_of(view))
    for q in qs:
        if q["id"] in found and q["id"] not in chosen:
            chosen[q["id"]] = q
            whys[q["id"]] = COPIES_WHY.format(found[q["id"]])


def _marks(chosen, whys, qs):
    """(結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）, 結果報告の番号 → その持ち主の問いを全部閉じるか)。"""
    marks = {}   # 結果報告の番号 → {"ask", "file", "n": {番号}, "why"}（束の元と写しの全部）
    for q in chosen.values():
        for m in q["members"]:
            got = marks.setdefault(m["deliver"], {"ask": m["ask"], "file": m["file"], "n": set(), "why": whys.get(q["id"])})
            got["n"].add(m["n"])
    count = {}
    for q in qs:
        for m in q["members"]:
            count[m["deliver"]] = count.get(m["deliver"], 0) + 1
    whole = {d: len(v["n"]) == count.get(d, 0) for d, v in marks.items()}
    return marks, whole


def _show_marks(marks, whole, chosen, linked):
    """--dry-run: 閉じる問いを結果報告ごとに出す（書かない）。"""
    for d, v in marks.items():
        print(f"閉じる: 結果報告 {d}（タスク {v['ask']}）の持ち主の問い " + ("全部" if whole[d] else "・".join(f"#{n}" for n in sorted(v["n"])))
              + (f"（{v['why']}）" if v["why"] else ""))
    print(f"全 {len(chosen)} 件" + (f"（うち {linked} 件は写しと元を一緒に閉じる）" if linked else ""))


def _write_marks(a, ports, cwd, common, marks, whole):
    """結果報告ごとに、閉じた印（種類 settled の行）を、その結果報告の置き場の受信箱のログ（無ければ打った場所の受信箱）に書く。"""
    here = deliver.inbox_of(common)
    sid = chat.session_of(ports.env)
    why = " ".join((a.text or "").split())
    for d, v in marks.items():
        place = os.path.dirname(v["file"] or "")
        inbox = place if place and os.path.isfile(os.path.join(place, deliver.LOG)) else here
        row = {"id": deliver.new_id(ports.now()), "kind": SETTLED, "at": ports.now(), "deliver": d, "ask": v["ask"],
               "n": None if whole[d] else sorted(v["n"]), "from": {"session": sid, "place": cwd}}
        if getattr(a, "from_name", None):
            row["from"]["name"] = a.from_name   # API から閉じた物はトークンの名前（設計の 3）
        if getattr(a, "via", None):
            row["via"] = a.via
        if why or v["why"]:
            row["why"] = why or v["why"]
        deliver.log(inbox, row)
