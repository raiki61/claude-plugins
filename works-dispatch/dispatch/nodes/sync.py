#!/usr/bin/env python3
"""sync ノード: 部署の git の属性（正本）から、herdr の表示（ペインの名前・表示名・題名・札）を組み立て直す。外に書く。

会社の形の設計 4.2 の「herdr は表示と操作の場所。下回りが正本を読み、表示を組み立て直す。何度実行しても同じ結果」に当たる。
- 付けるのは、属性（company.*）を 1 つでも持つ部署だけ。属性の無い部署（手で開いた場所）は触らない。
- 付ける先は、部署の中で会話の居るペイン。属性の会話（company.session）の居るペインが分かれば、そのペインだけ。会話が居なくて、
  ペインが 1 つだけならそのペイン（herdr を立ち上げ直した後など）。本社（元の clone。--desk で窓口の属性を書く）は持ち主の
  ほかの会話も居るので、会話の居るペインが 2 つ以上あって属性の会話と結べなければ付けない。
- ペインの名前は 会話の名前（アカウントが 2 つ以上なら、後ろにアカウントの名）。--task が付ける名前と同じ決まり（label）。
  今の名前と同じなら付け直さない。
- 作業場の名前も 会話の名前（属性の name。アカウントの名は添えない）。herdr のサイドバーの 1 行目はペインでなく作業場の名前を
  出すため。本社（元の clone。--desk で窓口の属性を書く）の作業場は herdr の木の親なので、属性を持てば会社の名前を付ける（会社の
  名前は親の作業場にだけ出し、部署の名前には付けない。持ち主 2026-10-16）。今の名前と同じなら付け直さず、属性を持つ場所が
  2 つ以上居る作業場は触らない。
- 作業場には、席の見え方（always · carry、always · new、until-idle · new、per-ask など。rent-or-buy を切った部署は rent-or-buy off を
  足す）を印 kind として付ける（サイドバーの作業場の行に herdr の設定の $kind で出す。会話の行でなく作業場の行で見せる。持ち主
  2026-10-16・17・31）。見せる語と並べて、席のキー（role.seat の always.carry など）を印 seat に付け、今の値と比べるのは seat で行う
  （見せる語は言い方を変えれば変わるので、機械の比べに使わない。
  docs/standards/machine-readable-values.md の決まり 3。タスク番号 0715c5）。名前と同じく、今の値と同じなら付け直さず、属性を持つ
  場所が 2 つ以上居る作業場は触らない。前の版の席のキーの作業場には、次の --sync で一度だけ kind と seat を付け直す。
- 会社ごとの部署の作業場（元の clone の linked worktree の作業場）は、仕事の流れの順に並べる（flow_order。順の鍵は role.flow_rank で、
  --tree の部署の並びと同じ。持ち主 2026-10-17 の案 A）。
  always · carry（相談の社長室など）、always · new（担当）、until-idle（この中と always · new の中は会社の形の [[skills]] の書き順）、
  per-ask（作業。この中は今の並び。
  herdr は新しい作業場を後ろに足すので、起動した順）、属性の無い作業場（手で開いた場所）の順。順は属性と会社の形から毎回出し、
  順の表は持たない。本社（元の clone）の作業場は herdr が会社のまとまりの頭に置くので動かさない。会社の部署の作業場が herdr の
  並びで占める位置の中だけで入れ替え、ほかの会社とまとまりの無い作業場の位置は変えない。
- ペインの表示名は役、題名は会話の名前、札は role（役）・account（アカウント）・boss（依頼元）。出どころ SOURCE の分として付けるので、
  打ち直すと置き換わる。属性に無い物は消す。

入口の dispatch.py --sync（と、会社の形が替わったときのターンの終わりのフック shape_hook.py）が tree ノードの組み立てを渡して plan を呼び、
apply で herdr に書く（--dry-run は plan だけ）。
"""

from __future__ import annotations

import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import deptattrs
from nodes import role  # noqa: E402
from ports import term  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from collections.abc import Callable, Iterable, Sequence
    from companytypes import Company, Department, DeptPane, Skill
    from depttypes import PaneOp, PaneResult, WorkspaceMove, WorkspaceOp, WorkspaceResult, WriteStatus
    from porttypes import Term, Workspace

SOURCE = "company"  # herdr pane report-metadata・workspace report-metadata の出どころ
TOKENS = ("role", "account", "boss")  # 札に出す属性


def label(name: str, account: str | None, many_accounts: bool) -> str:
    """ペインの名前。アカウントが 2 つ以上なら、どのアカウントの会話かを名前の後ろに添える（例: catchup作り直し p2）。"""
    return f"{name} {account}" if many_accounts and account else name


def op(pane: PaneId, attrs: deptattrs.Attrs, many_accounts: bool, current_label: str | None = None) -> PaneOp:
    """1 つのペインに付ける物。{pane, label（付け直さないなら None）, display_agent, title, tokens, clear_tokens}。
    属性に無い表示名・題名・札は消す側に回す（正本から消えた物を表示に残さない）。"""
    name = attrs.name
    want = label(name, attrs.account, many_accounts) if name else None
    return {"pane": pane, "label": want if want and want != current_label else None,
            "display_agent": attrs.role, "title": name,
            "tokens": {k: v for k in TOKENS if (v := attrs.value(k))}, "clear_tokens": [k for k in TOKENS if not attrs.value(k)]}


def seat_tokens(seat: str) -> dict[str, str]:
    """作業場に付ける印: 比べる seat（席のキー。role.seat）と、サイドバーに出す kind（見せる語。role.seat_label）。"""
    shown = role.seat_label(seat)
    assert shown is not None   # 席のキーが在れば、見せる語も在る
    return {"kind": shown, "seat": seat}


def kind_op(workspace: str, seat: str | None) -> WorkspaceOp:
    """1 つの作業場に印 kind と seat だけを付ける物（名前は付け直さない。部署を立てたとき・開き直したときに、--sync と同じ値を付ける）。
    seat は席のキー（role.seat。役が無ければ None で、付けない）。"""
    return {"workspace": workspace, "label": None, "seat": seat}


def _target(dept: Department) -> list[DeptPane]:
    talking = [p for p in dept["panes"] if p.get("agent")]
    sid = dept["attrs"].session
    mine = [p for p in talking if sid and p.get("agent_session") == sid]
    if mine:
        return mine
    if dept.get("head_office") and len(talking) > 1:
        return []   # 本社には持ち主の会話がほかにも居る。窓口の会話（company.session）と結べないペインには付けない
    if talking:
        return talking
    return dept["panes"] if len(dept["panes"]) == 1 else []


def plan(companies: Iterable[Company], many_accounts: bool) -> tuple[list[PaneOp], list[str]]:
    """(付ける物の並び, 付けられない部署の注記)。companies は tree ノードの build の結果。"""
    ops: list[PaneOp] = []
    notes: list[str] = []
    for c in companies:
        for d in c["departments"]:
            if not d["attrs"]:
                continue
            panes = _target(d)
            if not panes:
                talking = sum(1 for p in d["panes"] if p.get("agent"))
                why = ("作業場が開いていない" if not d["panes"] else
                       "本社に会話の居るペインが 2 つ以上あり、属性の会話（company.session）の居るペインが分からない" if talking > 1 else
                       "会話の居ないペインが 2 つ以上")
                notes.append(f"{c['name']} {d['branch'] or d['path']}: 付ける先のペインが無い（{why}）")
                continue
            ops += [op(p["pane_id"], d["attrs"], many_accounts, p.get("label")) for p in panes]
    return ops, notes


def workspace_ops(companies: Iterable[Company], workspaces: Iterable[Workspace]) -> list[WorkspaceOp]:
    """作業場に付ける物の並び。1 件は {workspace, label, seat}（付け直さない物は None）。workspaces は herdr の作業場の並び
    （1 件は {workspace_id, label, tokens}。今の名前と印 seat を比べる）。"""
    now = {w["workspace_id"]: (w.get("label"), (w.get("tokens") or {}).get("seat")) for w in workspaces}
    claims: dict[str, list[tuple[str | None, str | None]]] = {}
    for c in companies:
        for d in c["departments"]:
            workspace = d.get("workspace")
            if d["attrs"] and workspace:
                # 本社（元の clone）の作業場は herdr の木の親なので、会社の名前にする（会社の名前は親の作業場にだけ出す）
                name = c["name"] if d.get("head_office") else d["attrs"].name
                claims.setdefault(workspace, []).append((name, d.get("seat")))
    out: list[WorkspaceOp] = []
    for ws, got in claims.items():
        if len(got) != 1 or ws not in now:
            continue
        (name, want), (label, seat_now) = got[0], now[ws]
        o: WorkspaceOp = {"workspace": ws, "label": name if name and label != name else None, "seat": want if want and seat_now != want else None}
        if o["label"] or o["seat"]:
            out.append(o)
    return out


def workspace_line(o: WorkspaceOp) -> str:
    """作業場に付ける物の 1 行（--sync・--reorg の報告と --dry-run）。"""
    return f"作業場 {o['workspace']}: 名前 {o['label'] or 'そのまま'}  印 {role.seat_label(o['seat']) or 'そのまま'}"


def apply_workspaces(ops: Iterable[WorkspaceOp], h: Term) -> list[WorkspaceResult]:
    """作業場の名前と印を herdr に書く。1 件ごとに {workspace, status: done|failed, detail}。1 件の失敗で残りを止めない。"""
    out: list[WorkspaceResult] = []
    for o in ops:
        try:
            if o["label"]:
                h.rename_workspace(o["workspace"], o["label"])
            if o["seat"]:
                h.report_workspace_metadata(o["workspace"], SOURCE, seat_tokens(o["seat"]))
            out.append({"workspace": o["workspace"], "status": "done", "detail": None})
        except h.Error as e:
            out.append({"workspace": o["workspace"], "status": "failed", "detail": str(e)})
    return out


def apply(ops: Iterable[PaneOp], h: Term) -> list[PaneResult[WriteStatus]]:
    """herdr に書く。1 件ごとに {pane, status: done|failed, detail}。1 件の失敗で残りを止めない。"""
    out: list[PaneResult[WriteStatus]] = []
    for o in ops:
        try:
            if o["label"]:
                h.rename_pane(o["pane"], o["label"])
            h.report_pane_metadata(o["pane"], SOURCE, term.PaneFace(o["display_agent"], o["title"], o["tokens"], o["clear_tokens"]))
            out.append({"pane": o["pane"], "status": "done", "detail": None})
        except h.Error as e:
            out.append({"pane": o["pane"], "status": "failed", "detail": str(e)})
    return out


def flow_order(workspaces: Sequence[Workspace], seat_of: Callable[[str], tuple[str | None, str | None]], skills_of: Callable[[str], Iterable[Skill]]) -> list[WorkspaceMove]:
    """部署の作業場を仕事の流れの順にする動かし方の並び。1 件は {workspace, index, label}（herdr.move_workspace に渡す。順に当てる）。
    workspaces は herdr の作業場の並び（herdr.workspaces の形。並びの順）、seat_of は worktree の場所 → (席のキー〔role.seat〕, 部署の名前)、skills_of は
    元の clone のルート → 会社の形の受け持ちの並び（[[skills]] の書き順）。もう流れの順なら空。"""
    ids = [w["workspace_id"] for w in workspaces]
    want = list(ids)
    slots: dict[str, list[int]] = {}
    paths: dict[int, str] = {}
    for i, w in enumerate(workspaces):
        root, path = w.get("repo_root"), w.get("path")
        if root and w.get("linked") and path:
            slots.setdefault(root, []).append(i)
            paths[i] = path
    for root, places in slots.items():
        names = [x.get("name") for x in skills_of(root)]
        for place, i in zip(places, sorted(places, key=lambda i: (*role.flow_rank(*seat_of(paths[i]), names), i))):
            want[place] = ids[i]
    labels = {w["workspace_id"]: w.get("label") for w in workspaces}
    now = list(ids)
    out: list[WorkspaceMove] = []
    for i, ws in enumerate(want):
        if now[i] != ws:
            now.insert(i, now.pop(now.index(ws)))
            out.append({"workspace": ws, "index": i, "label": labels.get(ws)})
    return out


def order_line(o: WorkspaceMove) -> str:
    """作業場を動かす 1 行（--sync の報告と --dry-run）。"""
    return f"作業場 {o['workspace']}（{o['label'] or '-'}）: 並びの {o['index'] + 1} 番目へ"


def apply_order(moves: Iterable[WorkspaceMove], h: Term) -> list[WorkspaceResult]:
    """flow_order の動かし方を herdr に当てる。1 件ごとに {workspace, status: done|failed|skipped, detail}。位置は前の動かしの後の並びで
    数えるので、1 件が失敗したら残りは当てない（skipped）。"""
    out: list[WorkspaceResult] = []
    failed: str | None = None
    for o in moves:
        if failed:
            out.append({"workspace": o["workspace"], "status": "skipped", "detail": "前の作業場を動かせなかった"})
            continue
        try:
            h.move_workspace(o["workspace"], o["index"])
            out.append({"workspace": o["workspace"], "status": "done", "detail": None})
        except h.Error as e:
            failed = str(e)
            out.append({"workspace": o["workspace"], "status": "failed", "detail": failed})
    return out
