#!/usr/bin/env python3
"""--land が push し終えた後の始末（landing.py から分けた）。後始末の段 finish、束の控えと疑いの印の掃除、代表の clone のメインブランチを
origin にそろえる catch_up（--deliver の後も使う）・tell_desk を持つ。ゲートや束の道は持たない。"""

import time

from ports import term
import ghx
import gitx
import deliver_target
import wakenames
from nodes import batch, deliver, land, landqueue, provision, tree, wake
import landtidy

FAILED = "failed"   # 代表の clone のメインブランチをそろえる git が誤りを返した（gitx.advance_branch の値に並べる、こちらの札）
LAGS = ("dirty", "local_only", FAILED)   # 代表の clone のメインブランチが遅れたまま残り、窓口に知らせる形


def _sweep_held(run, candidate, riders):
    """順番を持つ間（列が有るとき）の掃除。束の控えと、入れたブランチの疑いの印を掃く。"""
    if not run.hold.queue:
        return
    # 順番を持つ間に掃く（後ろの束ね役が push の前に書いた控えを、push されなかった物と見て消さない）。入れたブランチの疑いの印も外す
    sweep_batches(run, candidate)
    try:
        suspects_without(run, {run.branch, *(f["branch"] for f in riders)})
    except OSError as e:
        print(f"注記: 疑いの印を書き直せなかった（{e}）。印はブランチの先頭が動けば当たらなくなる")


def record_base(run, commit):
    """部署がメインブランチを知った位置（company.base）を commit にできたか。書けなければ注記を出す。"""
    try:
        provision.mark(run.path, run.source, {"base": commit}, run.ports.git)
    except (gitx.GitError, OSError) as e:
        print(f"注記: メインブランチを知った位置（company.base）を書けなかった（{e}）。次の --land の書き換えのゲートは前の位置で見る")
        return False
    return True


def finish(run, candidate, ref, riders=()):
    """後始末の段（push し終えた後）: 束の控えと疑いの印を掃き、列の順番を渡し、代表の clone をそろえ、合図を打ち、company.base を進め、ゲートのブランチと
    入れたブランチを origin から消し（drop_landed）、片付ける。
    riders は束に乗せた部署（_look の事実の並び）で、合図に乗った部署の属性を渡す（合図は束ごとに 1 回。束の設計 9）。"""
    g, source, main = run.ports.git, run.source, run.main
    _sweep_held(run, candidate, riders)
    run.hold.drop()   # push し終えたので、列の次の処理に順番を渡す（代表の clone のそろえ・合図・片付けは順番の外で）
    _, local, err, notes = _follow(source, main, g, candidate)
    for n in notes:
        print(n)
    print(f"メインブランチ {main} を {candidate[:7]} へ fast-forward して push した（ローカルの {main}: {local if err is None else f'そろえられなかった: {err}'}）")
    if local in LAGS:
        print(tell_desk(source, run.info, main, candidate, local, g, err))
    if run.after and run.rules["after"]:
        for line in run.after(run.rules["after"], source, run.attrs, **({"members": [f["attrs"] for f in riders]} if riders else {})):
            print(line)
    # この部署がメインブランチを知った位置を、入れた後のメインブランチに進める（次の --land のゲートは、ここより後にほかの部署が入れた行を見る）
    record_base(run, candidate)
    _drop_branches(run, ref, [run.branch, *(f["branch"] for f in riders)], candidate)
    return landtidy.tidy(run.cfg, run.repo, run.ports, run.found, run.path, run.rows, run.reasons, candidate)


def _drop_branches(run, ref, branches, landed):
    """入れた後に、ゲートのブランチ ref と入れたブランチ branches を origin から消す。"""
    if ref:
        try:
            land.drop_gate(run.source, ref, run.ports.git)
        except gitx.GitError as e:
            print(f"注記: ゲートのブランチ {ref} を消せなかった（{e}）")
    for line in drop_landed(run, branches, landed):
        print(line)


def drop_landed(run, branches, landed):
    """入れたブランチ branches を origin から消す（land.drop_landed）。そのブランチから開いた PR と、そのブランチをマージ先にした開いた PR が
    無いかは gh に問う。出す行の並び。書く口。"""
    ports = run.ports

    def open_pr(branch):
        try:
            env = ports.gh_env(run.repo)
            pr = ports.gh.pr_for_branch(run.repo.repo, branch, env=env)
            onto = ports.gh.open_prs_onto(run.repo.repo, branch, env=env)
        except (ghx.GhError, OSError) as e:
            raise LookupError(str(e)) from e
        if pr and pr.get("state") == "OPEN":
            return f"このブランチから開いた PR #{pr.get('number')} が在る"
        return f"消すと GitHub が閉じる、このブランチをマージ先にした開いた PR #{onto[0]} が在る" if onto else None
    return land.drop_landed(run.source, [b for b in branches if b != run.main], landed, ports.git, open_pr)


def suspects_without(run, branches, add=None):
    """疑いの印から branches を外し、add（{ブランチ: commit}）を足して書く。ブランチの先頭が印の commit から動いた印（部署が直して push し直した）も
    ここで掃除する（束の設計 6.2）。"""
    g, queue = run.ports.git, run.hold.queue
    marks = {b: s for b, s in landqueue.suspects(queue).items()
             if b not in branches and g.rev(run.source, f"refs/heads/{b}") == s}
    landqueue.set_suspects(queue, {**marks, **(add or {})})


def sweep_batches(run, base):
    """受け取りの完了した束の控えと、push されなかった束の控えを消す（束の設計 11。列の先頭を持つ処理だけが打つ）。"""
    g = run.ports.git
    tip_of = lambda b: g.rev(run.source, f"refs/heads/{b}") if b else None   # noqa: E731
    try:
        for ticket, record in landqueue.batches(run.hold.queue):
            if batch.finished(record, base, tip_of, g, run.source):
                landqueue.drop_batch(run.hold.queue, ticket)
    except (gitx.GitError, OSError) as e:
        print(f"注記: 束の控えを掃けなかった（{e}）。残っても、入ったかは写しが祖先かで見るので、誤って受け取ることは無い")


def catch_up(source, info, main, g):
    """代表の clone のローカルのメインブランチを、origin のメインブランチの先頭へそろえる（--deliver の後）。--land の後のそろえと同じく、そろえられなければ
    窓口にログの知らせで渡す。部署が --land を通さずに手で push した成果も、代表の clone に届けるため（2026-10-17 の my_notes。
    部署が git push origin HEAD:master で入れ、代表の clone の master が黙って遅れた。タスク番号 d3f166）。取り直せなくても（ローカルのネットワークの
    誤りなど）、ローカルの origin/<メインブランチ>（部署の push が書き換える）までそろえる。出す行の並びを返す。"""
    sha, local, err, out = _follow(source, main, g)
    if not sha:
        return out
    if local == "updated":
        out.append(f"代表の clone の {main} をメインブランチ {sha[:7]} へ進めた")
    elif local in LAGS:
        out.append(tell_desk(source, info, main, sha, local, g, err))
    return out


def _follow(source, main, g, sha=None):
    """メインブランチを取り直し、代表の clone のローカルのメインブランチを sha（省けば取り直した origin/<メインブランチ> の先頭）へ fast-forward する。取り直せなくても、
    sha かローカルの origin/<メインブランチ> まではそろえる。(sha, 結果, 誤り, 注記の並び)。結果は gitx.advance_branch の値か FAILED。"""
    notes = []
    try:
        land.refresh(source, main, g)
    except gitx.GitError as e:
        notes.append(f"注記: メインブランチ {main} を取り直せなかった（{e}）。ローカルに在るメインブランチの先頭まで代表の clone をそろえる")
    sha = sha or g.rev(source, f"refs/remotes/origin/{main}")
    if not sha:
        return None, None, None, notes
    try:
        return sha, land.advance_local(source, main, sha, g), None, notes
    except gitx.GitError as e:
        return sha, FAILED, e, notes


def tell_desk(source, info, main, candidate, local, g, err=None):
    """代表の clone のメインブランチを進められなかったことを、その会社の窓口（本社の --desk の会話）にログの知らせで渡す。窓口の会話のフックと
    決まりは代表の clone の作業ツリーから読まれるので、進まないとメインブランチに入れた物が窓口に効かない（5d75df）。出す行を返す。"""
    why, fix = {"dirty": ("git merge --ff-only が断った（書きかけがメインブランチの変更とぶつかるか、merge・rebase の途中など）",
                          f"書きかけを片付けるか commit してから、代表の clone で git merge --ff-only origin/{main} を打つ"),
                "local_only": (f"代表の clone の {main} に、メインブランチに無い commit が有る",
                               f"その commit をメインブランチに入れるか別のブランチに移してから、代表の clone で git merge --ff-only origin/{main} を打つ"),
                FAILED: (f"git が誤りを返した（{err}）",
                         f"代表の clone で git fetch origin {main} と git merge --ff-only origin/{main} を打つ")}[local]
    attrs = g.worktree_attrs(source)
    company = tree.company_name(source, info)
    to = wakenames.address(company, attrs["name"]) if attrs.get("name") else info.get("desk")   # 会社の形の desk: ほかの会社の窓口が兼ねる
    if not to:
        return f"注記: 代表の clone の {main} をメインブランチ {candidate[:7]} に進められなかった（{why}）。窓口が名付けられていないので知らせていない"
    seen = f"{local} {g.rev(source, f'refs/heads/{main}')}"
    if attrs.get("behind") == seen:
        return f"注記: 代表の clone の {main} を進められなかった（{why}）。同じ形は前に窓口へ知らせたので、知らせ直さない"
    text = (f"知らせ（返事は要らない）: {company} の代表の clone（{source}）の {main} をメインブランチ {candidate[:7]} に進められなかった（{why}）。"
            f"代表の clone の作業ツリーから読むフックと会社の形は前の版のまま。{fix}")
    try:
        far, _ = deliver_target.parse_target(to)
        inbox = deliver.inbox_of(g.common_dir(source))
        if far and far != company:
            # ほかの会社の窓口: その窓口の居る会社の受信箱のログに置く（待ち受けはその会社のログを読む）
            inbox = next((deliver.inbox_of(g.common_dir(p)) for p in _company_roots() if tree.company_name(p, tree.read_info(p, None, g)) == far),
                         inbox)
        deliver.log(inbox, wake.notice(to, None, wake.NOTE, None, text, time.time()))
        provision.mark(source, source, {"behind": seen}, g)
    except (gitx.GitError, OSError) as e:
        return f"注記: 代表の clone の {main} を進められなかった（{why}）。窓口に知らせられなかった（{e}）"
    return f"注記: 代表の clone の {main} を進められなかった（{why}）。窓口 {to} にログの知らせで渡した"


def _company_roots():
    """herdr に開いている会社の代表の clone の並び（ほかの会社の窓口の受信箱を引く）。読めなければ空。"""
    try:
        return [w["repo_root"] for w in term.workspaces() if w.get("repo_root")]
    except (term.Error, OSError):   # herdr が入っていない（FileNotFoundError）も、知らせを自分の会社のログに置く
        return []
