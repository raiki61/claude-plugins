"""一覧の回で、返していない人のスレッドが残る作業の部署の PR を、その部署に --ask で頼む（ask_departments）。受け持つのは、いつ頼み・いつ重ねて
頼まないか（_dept_review）と、頼んだ控えの形（review_of）と、頼む文。catchup_depts.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import contextlib
import io
import typing

import deptattrs
import deptstart
import ghx
import gitx
import askflow
from nodes import deliver, wake

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from plantypes import OpenItem
    from porttypes import Place, PrActivity
    from smalltypes import ReviewAsked
    import catchup_depts
    from rounds import Round


# 作業の部署の PR に、返していない人のスレッドを頼んだ控え（その部署の属性）。頼んだ時刻とタスク番号
REVIEW_AT, REVIEW_ASK = "review-asked-at", "review-ask"


def review_of(attrs: deptattrs.Attrs) -> ReviewAsked | None:
    """作業の部署に返していないスレッドを頼んだ控え {at, ask}。頼んでいなければ None。"""
    try:
        return {"at": float(attrs.review_asked_at), "ask": attrs.review_ask} if attrs.review_asked_at else None
    except ValueError:
        return None


def _dept_review(p: OpenItem, name: str, attrs: deptattrs.Attrs, rec: ReviewAsked | None, act: PrActivity | str | None) -> tuple[bool, str]:
    """返していない人のスレッドが残る部署の PR を、部署に頼むか。(頼むか, 出す行)。持ち主 2026-11-02 の決め: 部署が前のタスクを
    まだ結果報告していなければ重ねて頼まない（wake.pending）。前に頼んだ控え rec が有れば、頼んだ後に自分のほかの人の動き（ghx.activity の
    last_other。発言と、自分が著者に入っていない commit）が有ったときだけ頼み直す。head が替わったかは見ない——部署の PR の push の
    多くは部署が自分の名義で直した物で、それを動きに数えると、持ち主が下書きの返信を投稿する前の回ごとに同じタスクを積み直す。act は ghx.activity の値（rec が無ければ None でよい。読めなければ GhError の文）。"""
    n, owed = p["number"], p["owed_threads"]
    head = f"#{n}: 部署「{name}」の PR に、返していない人のスレッドが {owed} 本ある"
    held = wake.pending(attrs)
    if held:
        return False, f"{head}。タスク番号 {held} をまだ結果報告していないので、重ねて頼まない"
    if rec:
        if isinstance(act, str):
            return False, f"{head}。前に頼んだ後の動きが分からないので、頼み直さない（{act}）"
        last = act.get("last_other") if act else None
        if last is None or last <= rec.get("at", 0):
            return False, f"{head}。前に頼んだ（タスク番号 {rec.get('ask') or '-'}）後に自分のほかの人の動きが無いので、頼み直さない"
    return True, head


def _review_text(p: OpenItem) -> str:
    """部署の PR の返していないスレッドを、部署に頼む文（1 行）。"""
    return (f"PR #{p['number']}（{p.get('url') or p['head']}）に、返事を待たれている人のレビューのスレッドが {p['owed_threads']} 本ある。"
            "各スレッドの指摘を確かめ、要る直しをして push し、スレッドごとの返信の下書きを結果報告で返す（返信は投稿しない）")


def _ask_department(rnd: Round, name: str, p: OpenItem) -> tuple[int, str, list[str]]:
    """部署 name に、PR p の返していないスレッドを頼む（askflow.ask。--ask を打ったのと同じ道）。依頼元は頼む側の会社の窓口
    （askboss.lent_boss。結果報告は窓口の待ち受けに届き、窓口が持ち主へ渡す）。(終了の値, タスク番号, --ask の出す行)。"""
    ask_id = deliver.new_id(rnd.ports.now())
    asking = rnd.typed(ask=name, text=_review_text(p), brief=None, task=None, branch=None, role=None, persistent=False, ask_id=ask_id,
                       forward=False, dry_run=False, title=f"PR #{p['number']} の返していないスレッド", from_boss={"boss": None})
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        rc = askflow.ask(asking.a, rnd.ports, rnd.repo.source, deptstart._task)
    return rc, ask_id, [x for x in said.getvalue().splitlines() if x.strip()]


def _dept_activity(rnd: Round, p: OpenItem, rec: ReviewAsked | None) -> PrActivity | str | None:
    """PR p の、前に頼んだ後の発言（rec は送った控え）。頼んだことが無ければ None、読めなければその誤りの字。"""
    if not rec:
        return None
    try:
        return rnd.ports.activity(rnd.repo, p["number"])
    except ghx.GhError as e:
        return str(e)


def ask_departments(rnd: Round, owed: Sequence[catchup_depts.Owed], places: Iterable[Place]) -> list[str]:
    """返していない人のスレッドが残る部署の PR（owed。catchup_depts.Owed の並び）を、_dept_review が頼むとした物だけ部署に頼む。
    頼んだらその部署の属性に頼んだ時刻とタスク番号を書く（review_of）。試し打ち（--dry-run）なら頼まずに、頼む物を言う。返すのは報告の頭に置く行。"""
    if not owed:
        return []
    paths = {x["branch"]: x["path"] for x in places}
    out = []
    for x in owed:
        out += _ask_one(rnd, paths, x)
    return out


def _ask_one(rnd: Round, paths: Mapping[str | None, str], owed: catchup_depts.Owed) -> list[str]:
    """ask_departments の部署 1 つ分の報告の行。paths は {ブランチ: 作業場}。"""
    p, name, gone, ports = owed.pr, owed.name, owed.gone, rnd.ports
    try:
        attrs = ports.attrs(paths[p["head"]]) if p["head"] in paths else deptattrs.NONE
    except (gitx.GitError, OSError) as e:
        return [f"#{p['number']}: 部署「{name}」の属性を読めないので頼まない（{e}）"]
    rec = review_of(attrs)
    act = _dept_activity(rnd, p, rec)
    go, line = _dept_review(p, name, attrs, rec, act)
    if not go:
        return [line + gone]
    if rnd.a.dry_run:
        return [f"{line} → 部署に頼む（試し打ちなので頼んでいない）{gone}"]
    # 頼んだ時刻は頼む前に取る（頼む間に着いた発言を、次の回で頼んだ後の発言に数える。送った控えの時刻と同じ取り方）
    at = ports.now()
    rc, ask_id, told = _ask_department(rnd, name, p)
    if rc != 0:
        return [f"{line}が、部署に頼めなかった（終了の値 {rc}。次の回で頼み直す）。--ask の出力:"] + [f"  {x}" for x in told]
    out = [f"{line} → 部署に頼んだ（タスク番号 {ask_id}）"] + [f"  {x}" for x in told]
    try:
        rnd.mark(paths[p["head"]], {REVIEW_AT: repr(float(at)), REVIEW_ASK: ask_id})
    except (KeyError, gitx.GitError, OSError) as e:
        out.append(f"#{p['number']}: 部署に頼んだ控えを属性に書けなかった（{e}）。部署が結果報告した後の回で、同じタスクをもう一度積む")
    return out
