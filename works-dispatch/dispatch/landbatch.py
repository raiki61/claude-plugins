#!/usr/bin/env python3
"""--land の束の道（landing.py から分けた。束の設計 4〜8）。後ろに待つ札を束ねて 1 回のゲートで入れる bundle と、前の束で入った
部署の受け取り adopt を持つ。束にしない道の流れ（landing.py）は持たない。"""

from __future__ import annotations

import dataclasses
import tempfile
import typing

import ghx
import gitx
from nodes import batch, land, landcheck, landqueue, landrebase
import landafter
import landgate
import landplace
import landtidy

if typing.TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    import landing
    from batchtypes import BatchRow, TicketFacts
    from landtypes import BatchEnd, BatchStop, Pushed


def _look(run: landing.Run, base: str, only: Collection[str] | None = None) -> list[TicketFacts]:
    """束の顔ぶれを決める事実を集める（batch.select に渡す。束の設計 4.2）。見るのは、束ね役が先頭を取った時に待っていた札（hold.seen）の
    うち束ね役より後ろの物（only を渡せばその札だけ）。乗る札の部署の場所は読むだけで書かない。"""
    g, hold = run.outer.ports.git, run.hold
    queue, mine = hold.held()
    waiting = hold.seen[hold.seen.index(mine) + 1:] if mine in hold.seen else []
    alive = set(landqueue.alive(queue))
    marks, records = landqueue.suspects(queue), landqueue.batches(queue)
    out: list[TicketFacts] = []
    for ticket in waiting:
        if only is not None and ticket not in only:
            continue
        who = landqueue.who(queue, ticket)
        f: TicketFacts = {"ticket": ticket, "who": who, "alive": ticket in alive, "name": (who and who[0]) or ticket, "path": None}
        out.append(f)
        branch = who[1] if who else ""
        hits = [(p, a) for p, a in landplace.find(run.dept.found, branch, run.outer.ports.attrs) if p.get("branch") == branch] if branch else []
        head = g.rev(hits[0][0]["path"], "HEAD") if len(hits) == 1 else None
        if not head:
            continue
        place, attrs = hits[0]
        step = (batch.adoptable(records, batch.Tip(run.dept.source, branch, head, True), base, g) or (None,))[0]
        rules = land.read_rules(run.shape.info.get("path"), attrs.role, run.shape.info.get("text"))
        f.update({"branch": branch, "place": place, "path": place["path"], "attrs": attrs, "head": head,
                  # 前の束で入り、まだ受け取っていない札も入っている（写しは元と別の commit なので、祖先の判定だけでは見えない）。
                  # 束の後に commit を足した札は、自分の場所で受け取ってから入れる（束の設計 8.2）
                  "landed": g.is_ancestor(run.dept.source, head, base) or step == "reset", "unadopted": step == "onto",
                  "same": not rules["problems"] and all(rules[k] == run.shape.rules[k] for k in land.FIELDS),
                  "clean": run.outer.ports.is_clean(place["path"]), "suspect": marks.get(branch) == head})
    return out


def _stack(run: landing.Run, head: str, base: str, riders: Iterable[TicketFacts], stage: str) -> tuple[str, list[TicketFacts]]:
    """重ねる段（束の設計 4.3）: 一時の場所を束ね役の先頭 head で作り、乗る札のブランチを順に写す。ぶつかる・ほかの部署が入れた行を消す・
    札に当たったら、その札を外してそこで閉じる。(重ねた先頭, 乗せた札の並び〔各札に元 original と写し stacked を足す〕)。"""
    g = run.outer.ports.git
    land.stage(run.dept.source, stage, head, g)
    top = head
    kept: list[TicketFacts] = []
    for f in riders:
        fork = g.merge_base(stage, f["head"], base) or base
        new, left = landrebase.stack_one(stage, top, fork, f["head"], g)
        why = None if new else f"ぶつかる（{'・'.join(left)}）"
        since = f["attrs"].base
        if new is not None and since:
            try:
                hits = landcheck.taken(stage, since, top, new, g)
                why = f"ほかの部署が入れた行を {len(hits)} 行消す" if hits else None
            except gitx.GitError as e:
                why = f"書き換えの取り合いを見られない（{e}）"
        if why or new is None:
            if new:
                landrebase.drop_to(stage, top, g)
            print(f"束: 札 {f['name']} で閉じた（{why}）。その札は自分の順番で 1 本で通る")
            break
        kept.append({**f, "original": f["head"], "stacked": new})
        top = new
    return top, kept


def _batch_once(run: landing.Run, head: str, base: str, riders: Sequence[TicketFacts], stage: str) -> BatchEnd:
    """束を 1 回作って回す（重ねる → ゲート → 出す）。(結末, 値)。結末は single（束にしない）・red（赤。束をほどいた）・
    gone（乗る札が抜けた。値は残す札の並び）・moved（メインブランチが進んだ。値は新しい先頭）・stop（値は終わりの値）・
    pushed（値は (候補, ゲートのブランチ, 乗せた札の並び)）。"""
    queue, _ = run.hold.held()
    try:
        candidate, kept = _stack(run, head, base, riders, stage)
        if not kept:
            print("束: 乗せられる札が無いので、1 本で通す")
            return "single", None
        landqueue.mark_riders(queue, [f["ticket"] for f in kept], run.dept.name)
        print(f"束: {run.dept.name} と {'・'.join(f['name'] for f in kept)} の {1 + len(kept)} 本を、1 回のゲートで入れる")
        verdict, label, points, ref = landgate.gate(run, candidate, stage, [f["branch"] for f in kept])
    except (gitx.GitError, ghx.GhError, OSError, ValueError) as e:
        print(f"止めた: {e}")
        return "stop", 1
    print(f"ゲート（{label}）: {'緑' if verdict['result'] == 'green' else '赤'}")
    if verdict["result"] == "red":
        landafter.suspects_without(run, (), {f["branch"]: f["original"] for f in kept})
        print("束が赤だったので束をほどき、束ね役 1 本で回し直す（乗っていた札には疑いの印を付け、それぞれの順番で 1 本ずつ通る）")
        return "red", None
    alive = landqueue.alive(queue)
    gone = next((i for i, f in enumerate(kept) if f["ticket"] not in alive), None)
    if gone is not None:
        print(f"束: 札 {kept[gone]['name']} がゲートの間に列を抜けたので、その札から後ろを外して束を作り直す")
        return "gone", kept[:gone]
    return _note_batch(run, head, base, candidate, kept) or _push_batch(run, stage, candidate) or ("pushed", (candidate, ref, kept))


def _note_batch(run: landing.Run, head: str, base: str, candidate: str, kept: Sequence[TicketFacts]) -> BatchStop | None:
    """束の控えを書く。push の前に書く（push の後に落ちても、乗った部署が写しを引ける。束の設計 8.1）。push されなければ次の掃除が消す。
    出せないなら _batch_once の (結末, 値)、書けたら None。"""
    queue, ticket = run.hold.held()
    members: list[BatchRow] = [{"ticket": ticket, "name": run.dept.name, "branch": run.dept.work_branch, "original": head, "stacked": head}]
    members += [{"ticket": f["ticket"], "name": f["name"], "branch": f["branch"], "original": f["original"], "stacked": f["stacked"]} for f in kept]
    g = run.outer.ports.git
    try:
        now = land.main_tip(run.dept.source, run.shape.main, g)
        if not g.is_ancestor(run.dept.source, now, candidate):
            return "moved", now
        landqueue.write_batch(queue, ticket,
                              {"leader": run.dept.name, "main_before": base, "candidate": candidate, "members": members})
    except (gitx.GitError, OSError) as e:
        print(f"止めた: {e}")
        return "stop", 1
    return None


def _push_batch(run: landing.Run, stage: str, candidate: str) -> BatchStop | None:
    """候補をメインブランチへ push する。候補の木から出す（push の前のフックを候補の木から走らせる。束の設計 5.2）。出せなければ
    _batch_once の (結末, 値)、出せたら None。"""
    g = run.outer.ports.git
    try:
        land.advance(stage, run.shape.main, candidate, g)
        return None
    except gitx.GitError as e:
        try:
            now = land.refresh(run.dept.source, run.shape.main, g)
        except gitx.GitError:
            now = None
        if now is not None and not g.is_ancestor(run.dept.source, now, candidate):
            return "moved", now
        print(f"止めた: メインブランチ {run.shape.main} への push が断られた（{e}）")
        return "stop", 1


def _staged_once(run: landing.Run, head: str, base: str, riders: Sequence[TicketFacts]) -> BatchEnd:
    """一時の場所を作って束を 1 回回し、その場所を片付ける。_batch_once の答え。"""
    stage = tempfile.mkdtemp(prefix="dispatch-land-")
    try:
        return _batch_once(run, head, base, riders, stage)
    finally:
        landgate.unstage(run.dept.source, stage, run.outer.ports.git)


def _run_batches_until_pushed(run: landing.Run, head: str, base: str, riders: list[TicketFacts], marked: set[str]) -> tuple[tuple[int | None, str], None] | tuple[None, tuple[Pushed, str]]:
    """束を押し込めるまで組み直して回し、乗せた札を marked に足していく。押し込めたら (None, ((候補, ゲートのブランチ, 乗った部署), 部署の先頭))、
    そうでなければ (bundle が返す組, None)。"""
    while True:
        marked |= {f["ticket"] for f in riders}
        ended = _staged_once(run, head, base, riders)
        if ended[0] == "single" or ended[0] == "red":
            return (None, head), None
        if ended[0] == "stop":
            return (ended[1], head), None
        if ended[0] == "pushed":
            return None, (ended[1], head)
        if ended[0] == "gone":
            riders = ended[1]
            continue
        stop, base, head, riders = _batch_moved(run, head, ended[1], riders)
        if stop is not None:
            return stop, None


def bundle(run: landing.Run, head: str, base: str) -> tuple[int | None, str]:
    """束の道（束の設計 4〜8）。列の先頭を取ったこの --land が束ね役になり、後ろに待つ札の部署のブランチを一時の場所に重ねて、1 回の
    ゲートで入れる。束にしない・ほどいたなら (None, head)（呼ぶ側が束の数 1 の道を head で回す）、止まるか入れたなら (終わりの値, head)。"""
    queue, _ = run.hold.held()
    riders = _first_riders(run, head, base)
    if not riders:
        return None, head
    marked: set[str] = set()
    try:
        done, pushed = _run_batches_until_pushed(run, head, base, riders, marked)
    finally:
        landqueue.unmark_riders(queue, sorted(marked))
    if done is not None:
        return done
    assert pushed is not None   # 止まらなかったので、push し終えた束が在る
    (candidate, ref, kept), head = pushed
    print(f"束で入れた: {run.dept.name}・{'・'.join(f['name'] for f in kept)}（乗った部署は、それぞれの --land か作業場の追いつきで受け取る）")
    return landafter.finish(run, candidate, ref, kept), head


def _first_riders(run: landing.Run, head: str, base: str) -> list[TicketFacts]:
    """束の最初の顔ぶれ。束にしないなら理由を出して空を返す。"""
    if landqueue.suspects(run.hold.held()[0]).get(run.dept.work_branch) == head:
        print("束にしない（このブランチには疑いの印が有る。前の束が赤だった）")
        return []
    riders, closed, why = batch.select(_look(run, base), run.shape.rules["batch"])
    if closed is not None:
        print(f"束にしない（次の札 {closed['name']}: {why}）" if not riders else f"束: 札 {closed['name']} で閉じた（{why}）")
    return riders


def _batch_moved(run: landing.Run, head: str, base: str, riders: list[TicketFacts]) -> tuple[tuple[int, str] | None, str, str, list[TicketFacts]]:
    """束のゲートの間にメインブランチが進んだ回の続き。(止めるなら bundle の返す組 else None, base, head, riders)。"""
    # ゲートの間にメインブランチが進んだ: 束ね役を部署の場所でリベースし、同じ顔ぶれで重ね直してゲートから回し直す（束の設計 8.1）
    if not run.outer.ports.git.is_ancestor(run.dept.source, base, head):
        rebased = landplace.rebase_here(run.outer.ports, run.dept, base, run.shape.main, run.request.config_path)
        if rebased is None:
            return (1, head), base, head, riders
        head = rebased
    if not landplace.clear_to_land(run.outer.ports, run.dept, base, head, run.request):
        return (1, head), base, head, riders
    print("メインブランチが先に進んでいたので、同じ顔ぶれで重ね直してゲートから回し直す")
    riders, closed, why = batch.select(_look(run, base, {f["ticket"] for f in riders}), run.shape.rules["batch"])
    if closed is not None:
        print(f"束: 札 {closed['name']} で閉じた（{why}）")
    return None, base, head, riders


def _move_onto(run: landing.Run, step: str, row: BatchRow, leader: str) -> str | None:
    """束で入った写しを部署の場所で受け取った後の先頭。受け取れなければ、部署に頼む文を出して None。"""
    g, ports = run.outer.ports.git, run.outer.ports
    again = f"中身はメインブランチに入った（束ね役 {leader}）。ローカルの変更を commit してから --land を打ち直す"
    if step == "dirty":
        print(landplace.ask(ports, run.dept.place, again, run.request.config_path))
        return None
    try:
        new, said = landrebase.adopt(run.dept.path, run.dept.work_branch, row, step, g)
    except gitx.GitError as e:
        print(f"受け取りの git が断った（{e}）")
        print(landplace.ask(ports, run.dept.place, again, run.request.config_path))
        return None
    if new is None:
        print(f"束（束ね役 {leader}）で入った中身の上に、その後の commit を移すとぶつかりが残った（{'・'.join(said)}）。元に戻した")
        print(landplace.ask(ports, run.dept.place, landrebase.rebase_text(run.dept.work_branch, run.shape.main) + f" ぶつかるファイル: {'・'.join(said)}", run.request.config_path))
        return None
    for n in said:
        print(f"注記: {n}")
    return new


def adopt(run: landing.Run, head: str, base: str) -> tuple[int | None, landing.Run, str]:
    """受け取り（束の設計 8.2）: 前の束でこの部署のブランチの写しがメインブランチに入っていれば、部署の場所で受け取る。(終わりの値か None, run, head)。
    run の部署の属性は、メインブランチを知った位置（company.base）を進めた物に替わる。
    終わりの値が None なら今の道を head で続ける（受け取る物が無い・束の後に足した commit を写しの上へ移した）。"""
    g, ports = run.outer.ports.git, run.outer.ports
    got = batch.adoptable(landqueue.batches(run.hold.held()[0]), batch.Tip(run.dept.path, run.dept.work_branch, head, ports.is_clean(run.dept.path)), base, g)
    if got is None:
        return None, run, head
    step, record, row = got
    leader = record.get("leader") or "-"
    new = _move_onto(run, step, row, leader)
    if new is None:
        return 1, run, head
    if landafter.record_base(run.dept, record["candidate"], g):
        run = dataclasses.replace(run, dept=dataclasses.replace(run.dept, attrs=run.dept.attrs.over({"base": record["candidate"]})))
    landafter.suspects_without(run, {run.dept.work_branch})
    if step == "onto":
        print(f"束（束ね役 {leader}）で入った中身の上に、その後の commit を移した（{new[:7]}）。残りを入れる")
        return None, run, new
    print(f"束（束ね役 {leader}）でメインブランチに入った（ブランチ {run.dept.work_branch} を写し {new[:7]} に替えた）")
    landafter.sweep_batches(run, base)
    run.hold.drop()
    return landtidy.tidy(run.request.fold, ports, run.dept, new), run, new
