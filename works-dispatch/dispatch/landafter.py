#!/usr/bin/env python3
"""--land が push し終えた後の始末（landing.py から分けた）。後始末の段 finish、束の控えと疑いの印の掃除、代表の clone のメインブランチを
origin にそろえる catch_up（--deliver の後も使う）・tell_desk を持つ。ゲートや束の道は持たない。"""

from __future__ import annotations

import dataclasses
import time
import typing

from ports import term
import deptattrs
import ghx
import gitx
import deliver_target
import shaperole
import wakenames
from nodes import batch, deliver, land, landqueue, provision, tree, wake
import landtidy

if typing.TYPE_CHECKING:
    from taskcore.logs import InboxDir
    from collections.abc import Collection, Iterable, Mapping, Sequence
    import landing
    import landplace
    from batchtypes import TicketFacts
    from companytypes import Info
    from gittypes import Git
    from porttypes import Place

FAILED = "failed"   # 代表の clone のメインブランチをそろえる git が誤りを返した（gitx.advance_branch の値に並べる、こちらの札）
LAGS = ("dirty", "local_only", FAILED)   # 代表の clone のメインブランチが遅れたまま残り、窓口に知らせる形


@dataclasses.dataclass(frozen=True)
class Followed:
    """代表の clone のローカルのメインブランチを、origin のメインブランチの先頭 sha へそろえようとした 1 回の結果。local は gitx.advance_branch の値か
    FAILED、err は FAILED のときの git の誤り。"""

    sha: str
    local: str
    err: Exception | None = None


def _sweep_held(run: landing.Run, candidate: str, riders: Sequence[TicketFacts]) -> None:
    """順番を持つ間（列が有るとき）の掃除。束の控えと、入れたブランチの疑いの印を掃く。"""
    if not run.hold.queue:
        return
    # 順番を持つ間に掃く（後ろの束ね役が push の前に書いた控えを、push されなかった物と見て消さない）。入れたブランチの疑いの印も外す
    sweep_batches(run, candidate)
    try:
        suspects_without(run, {run.dept.work_branch, *(f["branch"] for f in riders)})
    except OSError as e:
        print(f"注記: 疑いの印を書き直せなかった（{e}）。印はブランチの先頭が動けば当たらなくなる")


def record_base(dept: landplace.Dept, commit: str, g: Git) -> bool:
    """部署がメインブランチを知った位置（company.base）を commit にできたか。書けなければ注記を出す。"""
    try:
        provision.mark(dept.path, dept.source, {"base": commit}, g)
    except (gitx.GitError, OSError) as e:
        print(f"注記: メインブランチを知った位置（company.base）を書けなかった（{e}）。次の --land の書き換えのゲートは前の位置で見る")
        return False
    return True


def finish(run: landing.Run, candidate: str, ref: str | None, riders: Sequence[TicketFacts] = ()) -> int:
    """後始末の段（push し終えた後）: 束の控えと疑いの印を掃き、列の順番を渡し、代表の clone をそろえ、合図を打ち、company.base を進め、ゲートのブランチと
    入れたブランチを origin から消し（drop_landed）、片付ける。
    riders は束に乗せた部署（_look の事実の並び）で、合図に乗った部署の属性を渡す（合図は束ごとに 1 回。束の設計 9）。"""
    dept, shape, outer = run.dept, run.shape, run.outer
    g, source, main = outer.ports.git, dept.source, shape.main
    _sweep_held(run, candidate, riders)
    run.hold.drop()   # push し終えたので、列の次の処理に順番を渡す（代表の clone のそろえ・合図・片付けは順番の外で）
    followed, notes = _follow(source, main, g, candidate)
    assert followed is not None   # そろえる先 candidate を渡した
    for n in notes:
        print(n)
    print(f"メインブランチ {main} を {candidate[:7]} へ fast-forward して push した（ローカルの {main}: {followed.local if followed.err is None else f'そろえられなかった: {followed.err}'}）")
    if followed.local in LAGS:
        print(tell_desk(source, shape.info, main, followed, g))
    if outer.after and shape.rules["after"]:
        for line in outer.after(shape.rules["after"], source, dept.attrs, **({"members": [f["attrs"] for f in riders]} if riders else {})):
            print(line)
    # この部署がメインブランチを知った位置を、入れた後のメインブランチに進める（次の --land のゲートは、ここより後にほかの部署が入れた行を見る）
    record_base(dept, candidate, g)
    _drop_branches(run, ref, [dept.work_branch, *(f["branch"] for f in riders)], candidate)
    return landtidy.tidy(run.request.fold, outer.ports, dept, candidate)


def _drop_branches(run: landing.Run, ref: str | None, branches: Sequence[str], landed: str) -> None:
    """入れた後に、ゲートのブランチ ref と入れたブランチ branches を origin から消す。"""
    if ref:
        try:
            land.drop_gate(run.dept.source, ref, run.outer.ports.git)
        except gitx.GitError as e:
            print(f"注記: ゲートのブランチ {ref} を消せなかった（{e}）")
    for line in drop_landed(run, branches, landed):
        print(line)


def drop_landed(run: landing.Run, branches: Iterable[str], landed: str) -> list[str]:
    """入れたブランチ branches を origin から消す（land.drop_landed）。そのブランチから開いた PR と、そのブランチをマージ先にした開いた PR が
    無いかは gh に問う。出す行の並び。書く口。"""
    ports, repo = run.outer.ports, run.dept.repo

    def open_pr(branch: str) -> str | None:
        try:
            env = ports.gh_env(repo)
            pr = ports.gh.pr_for_branch(repo.repo, branch, env=env)
            onto = ports.gh.open_prs_onto(repo.repo, branch, env=env)
        except (ghx.GhError, OSError) as e:
            raise LookupError(str(e)) from e
        if pr and pr.get("state") == "OPEN":
            return f"このブランチから開いた PR #{pr.get('number')} が在る"
        return f"消すと GitHub が閉じる、このブランチをマージ先にした開いた PR #{onto[0]} が在る" if onto else None
    return land.drop_landed(repo.source, [b for b in branches if b != run.shape.main], landed, ports.git, open_pr)


def suspects_without(run: landing.Run, branches: Collection[str], add: Mapping[str, str] | None = None) -> None:
    """疑いの印から branches を外し、add（{ブランチ: commit}）を足して書く。ブランチの先頭が印の commit から動いた印（部署が直して push し直した）も
    ここで掃除する（束の設計 6.2）。"""
    g, (queue, _) = run.outer.ports.git, run.hold.held()
    marks = {b: s for b, s in landqueue.suspects(queue).items()
             if b not in branches and g.rev(run.dept.source, f"refs/heads/{b}") == s}
    landqueue.set_suspects(queue, {**marks, **(add or {})})


def sweep_batches(run: landing.Run, base: str) -> None:
    """受け取りの完了した束の控えと、push されなかった束の控えを消す（束の設計 11。列の先頭を持つ処理だけが打つ）。"""
    g, source, (queue, _) = run.outer.ports.git, run.dept.source, run.hold.held()
    tip_of = lambda b: g.rev(source, f"refs/heads/{b}") if b else None   # noqa: E731
    try:
        for ticket, record in landqueue.batches(queue):
            if batch.finished(record, base, tip_of, g, source):
                landqueue.drop_batch(queue, ticket)
    except (gitx.GitError, OSError) as e:
        print(f"注記: 束の控えを掃けなかった（{e}）。残っても、入ったかは写しが祖先かで見るので、誤って受け取ることは無い")


def catch_up(source: str, info: Info, main: str, g: Git) -> list[str]:
    """代表の clone のローカルのメインブランチを、origin のメインブランチの先頭へそろえる（--deliver の後）。--land の後のそろえと同じく、そろえられなければ
    窓口にログの知らせで渡す。部署が --land を通さずに手で push した成果も、代表の clone に届けるため（2026-10-17 の my_notes。
    部署が git push origin HEAD:master で入れ、代表の clone の master が黙って遅れた。タスク番号 d3f166）。取り直せなくても（ローカルのネットワークの
    誤りなど）、ローカルの origin/<メインブランチ>（部署の push が書き換える）までそろえる。出す行の並びを返す。"""
    followed, out = _follow(source, main, g)
    if followed is None:
        return out
    if followed.local == "updated":
        out.append(f"代表の clone の {main} をメインブランチ {followed.sha[:7]} へ進めた")
    elif followed.local in LAGS:
        out.append(tell_desk(source, info, main, followed, g))
    return out


def _follow(source: str, main: str, g: Git, sha: str | None = None) -> tuple[Followed | None, list[str]]:
    """メインブランチを取り直し、代表の clone のローカルのメインブランチを sha（省けば取り直した origin/<メインブランチ> の先頭）へ fast-forward する。取り直せなくても、
    sha かローカルの origin/<メインブランチ> まではそろえる。(結果〔Followed〕か、そろえる先が無ければ None, 注記の並び)。"""
    notes = []
    try:
        land.refresh(source, main, g)
    except gitx.GitError as e:
        notes.append(f"注記: メインブランチ {main} を取り直せなかった（{e}）。ローカルに在るメインブランチの先頭まで代表の clone をそろえる")
    sha = sha or g.rev(source, f"refs/remotes/origin/{main}")
    if not sha:
        return None, notes
    try:
        return Followed(sha, land.advance_local(source, main, sha, g)), notes
    except gitx.GitError as e:
        return Followed(sha, FAILED, e), notes


def tell_desk(source: str, info: Info, main: str, followed: Followed, g: Git) -> str:
    """代表の clone のメインブランチを進められなかったことを、その会社の窓口（本社の --desk の会話）にログの知らせで渡す。窓口の会話のフックと
    決まりは代表の clone の作業ツリーから読まれるので、進まないとメインブランチに入れた物が窓口に効かない（5d75df）。出す行を返す。"""
    candidate, local = followed.sha, followed.local
    why, fix = {"dirty": ("git merge --ff-only が断った（書きかけがメインブランチの変更とぶつかるか、merge・rebase の途中など）",
                          f"書きかけを片付けるか commit してから、代表の clone で git merge --ff-only origin/{main} を打つ"),
                "local_only": (f"代表の clone の {main} に、メインブランチに無い commit が有る",
                               f"その commit をメインブランチに入れるか別のブランチに移してから、代表の clone で git merge --ff-only origin/{main} を打つ"),
                FAILED: (f"git が誤りを返した（{followed.err}）",
                         f"代表の clone で git fetch origin {main} と git merge --ff-only origin/{main} を打つ")}[local]
    attrs = deptattrs.Attrs.of(g.worktree_attrs(source))
    company = tree.company_name(source, info)
    desk = attrs.name or info.get("desk")   # 会社の形の desk: ほかの会社の窓口が兼ねる
    if not desk:
        return f"注記: 代表の clone の {main} をメインブランチ {candidate[:7]} に進められなかった（{why}）。窓口が名付けられていないので知らせていない"
    seen = f"{local} {g.rev(source, f'refs/heads/{main}')}"
    if attrs.behind == seen:
        return f"注記: 代表の clone の {main} を進められなかった（{why}）。同じ形は前に窓口へ知らせたので、知らせ直さない"
    text = (f"知らせ（返事は要らない）: {company} の代表の clone（{source}）の {main} をメインブランチ {candidate[:7]} に進められなかった（{why}）。"
            f"代表の clone の作業ツリーから読むフックと会社の形は前の版のまま。{fix}")
    try:
        # ほかの会社の窓口なら、その窓口の居る会社の受信箱のログに、今の名前宛てで置く（待ち受けはその会社のログの、自分の名前宛てだけを読む）
        root, to = (source, wakenames.address(company, desk)) if attrs.name else _standing_desk(source, desk, g)
        inbox = _inbox_at(root, g)
        deliver.log(inbox, wake.notice(to, wake.NOTE, wake.Letter(None, None, text), time.time()))
        provision.mark(source, source, {"behind": seen}, g)
    except (gitx.GitError, OSError, term.Error, deliver_target.DeliverError) as e:
        return f"注記: 代表の clone の {main} を進められなかった（{why}）。窓口に知らせられなかった（{e}）"
    return f"注記: 代表の clone の {main} を進められなかった（{why}）。窓口 {to} にログの知らせで渡した"


def _standing_desk(source: str, desk: str, g: Git) -> tuple[str, str]:
    """代表の clone source の会社の形の desk が今指す窓口の (居る会社の代表の clone, 待ち受けの宛先「会社/今の名前」)。引き方は --ask の
    宛先と同じ（deliver_target.find_standing）で、引けなければ deliver_target.DeliverError。"""
    places: dict[str, list[Place]] = {}
    for p in _company_roots():
        try:
            places[p] = term.worktrees(p)
        except term.Error:   # 読めない会社の部署は空と見て、ほかの会社から引く（roster.companies_of と同じ）
            places[p] = []
    companies = tree.build(list(places), places, tree.Seen([]), lambda p: deptattrs.Attrs.of(g.worktree_attrs(p)),
                           lambda p: tree.read_info(p, None, g))
    company, dept = deliver_target.find_standing(deliver_target.Book(companies, source, shaperole.current_role(None, g)), desk)
    name = dept["attrs"].name
    assert name is not None   # find_standing は名付いた会話だけを返す
    return company["root"], wakenames.address(company["name"], name)


def _inbox_at(root: str, g: Git) -> InboxDir:
    """代表の clone root の会社の受信箱。"""
    common = g.common_dir(root)
    assert common is not None   # 代表の clone なので git の場所
    return deliver.inbox_of(common)


def _company_roots() -> list[str]:
    """herdr に開いている会社の代表の clone の並び（会社の形の desk が指す、ほかの会社の窓口を引く）。読めなければ空。"""
    try:
        return [root for w in term.workspaces() if (root := w.get("repo_root"))]
    except (term.Error, OSError):   # herdr が入っていない（FileNotFoundError）も。空なら desk を引けず、窓口に知らせられなかったと出す
        return []
