#!/usr/bin/env python3
"""入口の --land（部署の成果をメインブランチに入れる）の流れ。dispatch.py の一部で、同じ入口の層に置く（ほかの部署と同時に dispatch.py を
触るぶつかりを減らすため、別のファイルにした）。ノード（nodes/land.py・nodes/landrebase.py・nodes/landcheck.py・nodes/clean.py）を並べる順だけを持つ。

順（会社の形の設計 8 章。決まりのフィールドは nodes/land.py の read_rules）:
1. 部署を名前（属性 company.name。無ければ前の名前 company.former-names）かブランチの名前で探し、会社の形の [land] を、部署の役で読む。取り込み方が none なら何もしない。
2. pr: 会社の形の pr_check（PR を人に渡す前の確かめのコマンド。prcheck.py）が在れば走らせ（通らなければ止める）、部署のブランチを origin に出し、
   メインブランチへの PR を出して止める。
3. ff-after-ci: メインブランチを取り直す。もう入っていれば片付けへ。メインブランチが部署のブランチの祖先でなければ、部署の場所で git でリベースする
   （nodes/landrebase.py の auto_rebase）。機械で解けないぶつかりが残れば、元に戻して部署にリベースを頼んで止める。
4. ゲート: CI のブランチの形なら、そのブランチの頭を GitHub Actions の設定が書いていることを確かめ、そのブランチへ部署のブランチの先頭を push して run を待つ。check なら、ローカルの検証のコマンドを部署の場所で回す。
   版の番号は上げない（プラグインの版は commit の SHA に任せる。claude-plugins の docs/adr/0078-plugin-version-is-commit-sha.md）。
5. 赤なら、部署に失敗の要点を頼む。緑ならメインブランチを取り直し、まだ祖先ならメインブランチを fast-forward して push する（ゲートのブランチは消す）。
   進んでいれば、同じにリベースしてゲートから回し直す（リベースできなければ部署に頼む）。
6. 入れたら、畳む部署は --clean と同じ部品（clean.departments・clean.retire）で片付ける。always の部署は残す。片付けられない
   畳む部署（結果報告の直後で会話がまだ止まりきっていない、など）には入れた印（属性 company.landed）を書いて残し、次の --land
   （どの部署でも）が、片付けられる形になっていれば一緒に片付ける。止まるのを待たないのは、こちらから期限を足さないため（D5）。

会社の形の [land] に queue（列の置き場）が有れば、3 のメインブランチの取り直しの直前に列（nodes/landqueue.py）へ申し出て、5 で push し終える
（か、止まる）まで列の先頭を持つ。同じ clone で同時に打った --land と、同じ列に並ぶほかの処理（my_notes の collect など）は、申し出た順に
1 本ずつ「リベース → ゲート → push」を通り、互いの push でメインブランチが先に進んでやり直すことが無い。

1 回の --land は、読む（_open・_aim と、メインブランチの先頭）→ 決める（decide。読んだ先頭と決まりから、することの値 Plan を返すだけ）→
行う（_carry_out）の 3 つに分かれる。--dry-run（_preview）は、同じ decide の値を文にして出し（_show）、そこで止まる。何も書かない（取り込み方 pr の pr_check は走らせるので、そのコマンドが書く物は別）: メインブランチの先頭は fetch せず origin に問い合わせて読み（ls-remote。ローカルの ref は変えない）、
ゲートに出さず、ローカルの検証を回さず、
部署に知らせを置かず、片付けない。本当の流れが止まる所と、見立てそのものの失敗では 1 を返す。

段の部品は役目ごとに分けた: ゲートの段は landgate.py、部署の場所への操作（探す・頼む・リベース・書き換えの取り合いのゲート）は landplace.py、
PR を出す道（取り込み方 pr）は landoffer.py、束の道は landbatch.py、push し終えた後の始末は landafter.py、入れた部署の片付けは landtidy.py。ここは並べる順と空打ちの見立てを持つ。
"""

from __future__ import annotations

import dataclasses
import os
import typing

from ports import term
import config
import ghx
import gitx
import roleload
from nodes import batch, land, landcheck, landqueue, landrebase, provision, role, tree
import landafter
import landbatch
import landgate
import landoffer
import landplace
import landtidy
import landverify

if typing.TYPE_CHECKING:
    from batchtypes import TicketFacts
    from landtypes import LandStep
    from companytypes import AfterCall, Info, LandRules
    from wiring import Ports

    Ruled = tuple[landplace.Dept, Info, LandRules]   # 部署と、会社の形の読みと、部署の役で読んだ取り込みの決まり


@dataclasses.dataclass(frozen=True)
class Request:
    """打った --land の指定。repo は会社のリポジトリ（config.Repo）、name は部署の名前かブランチの名前、fold は片付けの決め手（landtidy.Fold）、
    config_path は設定のファイル（会社の形の置き場と、部署への知らせの送り方を決める）、keep_removal は書き換えの取り合いを通すか。
    回し直し（main_again）は、同じ指定で頭からやり直す。"""

    repo: config.Repo
    name: str
    fold: landtidy.Fold
    config_path: str | None = None
    keep_removal: bool = False
    undo: bool = True   # 入れた後の検証（verify）が落ちたら戻すか。戻す commit を入れる回は偽（戻しを重ねない）


@dataclasses.dataclass(frozen=True)
class Run:
    """--land の 1 回。打った指定 request と、それから読んだ部署 dept・会社の形 shape、外への口 outer、列の順番 hold（landqueue.Hold。
    中身が動くのはこれだけ）。回し直しは request・outer・hold を引き継ぎ、dept と shape を読み直す。"""

    request: Request
    dept: landplace.Dept
    shape: landplace.Shape
    outer: landgate.Outer
    hold: landqueue.Hold


@dataclasses.dataclass(frozen=True)
class Tips:
    """入れる前に読んだ先頭。head は部署のブランチ、base は origin のメインブランチ（取り込み方 pr では読まないので None）。landed は head が
    もう base に入っているか、behind は base が head の祖先でない（リベースが要る）か。"""

    head: str
    base: str | None = None
    landed: bool = False
    behind: bool = False


@dataclasses.dataclass(frozen=True)
class Plan:
    """--land がすること（decide の答え）。step は offer-pr（PR を出す）・landed（もう入っているので片付ける）・rebase（リベースしてから
    ゲートに出して入れる）・gate（ゲートに出して入れる）のどれか。head と base は決めた元の先頭。queue は並ぶ列の置き場の名前（列が無ければ
    None）、batch は束の上限（束にしないなら 1）、after は入れた後に呼ぶ合図。"""

    step: LandStep
    head: str
    base: str | None
    queue: str | None
    batch: int
    after: list[AfterCall]

    @property
    def onto(self) -> str:
        """origin のメインブランチの先頭（取り込み方 pr のほかの段が読む）。"""
        assert self.base is not None
        return self.base


def decide(rules: LandRules, tips: Tips) -> Plan:
    """取り込みの決まり rules（land.read_rules）と読んだ先頭 tips から、することを決める（Plan）。読みも書きもしない。"""
    step: LandStep = "offer-pr" if rules["mode"] == "pr" else "landed" if tips.landed else "rebase" if tips.behind else "gate"
    # 束は列で待つ札から作るので、列が無ければ束にしない
    return Plan(step, tips.head, tips.base, rules["queue"], rules["batch"] if rules["queue"] else 1, rules["after"])


def main(request: Request, outer: landgate.Outer, dry_run: bool = False) -> int:
    """--land <名前>。request は打った指定（Request）、outer は外への口（landgate.Outer）。dry_run なら、することの見立てを出すだけで
    何も書かない（_preview）。終了の値。"""
    with landqueue.Hold() as hold:
        return _preview(request, outer, hold) if dry_run else _land(request, outer, hold)


def _land(request: Request, outer: landgate.Outer, hold: landqueue.Hold) -> int:
    """本当に入れる 1 回。部署と決まりを読み、列に並んでメインブランチを取り直し、することを決めて行う。終了の値。"""
    opened = _open(request, outer.ports)
    if isinstance(opened, int):
        return opened
    try:
        run, head = _aim(request, outer, hold, opened)
        if run.shape.rules["mode"] == "pr":
            return _carry_out(run, decide(run.shape.rules, Tips(head)))
        if run.shape.rules["queue"] and not _line_up(run):
            return 1
        base = land.main_tip(run.dept.source, run.shape.main, outer.ports.git)
    except (gitx.GitError, ghx.GhError) as e:
        print(f"止めた: {e}")
        return 1
    if run.shape.rules["batch"] > 1:
        # 束の会社は順番を取った後に HEAD を読み直し（列で待つ間に足した commit も入れる）、前の束で入っていれば受け取る（束の設計 8.2）
        code, run, head = landbatch.adopt(run, _head(outer.ports, run.dept), base)
        if code is not None:
            return code
    return _carry_out(run, decide(run.shape.rules, _tips(run, head, base)))


def _open(request: Request, ports: Ports, lead: str | None = None) -> int | Ruled:
    """部署を探し（_find_dept）、取り込みの決まりを読み（_land_rules）、部署の場所を確かめる（_land_ready）。lead は決まりの次に出す行。
    (部署, 会社の形の読み, 決まり) か、止めるときの終了の値。"""
    dept = _find_dept(request, ports)
    if isinstance(dept, int):
        return dept
    opened = _land_rules(request, ports, dept)
    if isinstance(opened, int):
        return opened
    if lead:
        print(lead)
    code = _land_ready(ports, dept)
    return opened if code is None else code


def _find_dept(request: Request, ports: Ports) -> int | landplace.Dept:
    """部署を名前かブランチの名前（無ければ前の名前）で探す。部署（landplace.Dept）か、止めるときの終了の値。"""
    name = request.name
    try:
        found = ports.places(request.repo)
    except term.Error as e:
        print(f"止めた: 元の clone の worktree を読めない（{e}）")
        return 1
    hits = landplace.find(found, name, ports.attrs)
    if len(hits) != 1:
        print(f"止めた: 部署 {name} が" + ("無い（今の名前・前の名前・ブランチの名前で探した。部署の名前は --tree の「会話」に出る）"
                                         if not hits else f" {len(hits)} つ在る（ブランチの名前で指す）"))
        return 1
    place, attrs = hits[0]
    if attrs.name != name and place.get("branch") != name:
        print(f"注記: {name} は前の名前。部署の今の名前は {attrs.name or '-'}")
    return landplace.Dept(request.repo, found, place, attrs, name)


def _land_rules(request: Request, ports: Ports, dept: landplace.Dept) -> int | Ruled:
    """会社の形を読み、部署の役で [land] の決まりを読む。gh のアカウントも決める。取り込み方が none なら 0 で終える。
    (gh のアカウントを決めた部署, 会社の形の読み, 決まり) か、止めるときの終了の値。"""
    info = tree.read_info(dept.source, config.folder_of(request.config_path, os.environ), ports.git)
    rules = land.read_rules(info.get("path"), dept.attrs.role, info.get("text"))
    for n in info["notes"]:
        if n not in rules["problems"]:   # [land] の知らない鍵は、下の止めた訳に出す
            print(f"注記: {n}")
    if rules["problems"]:
        print("止めた（取り込みの決まりが読めない）:\n" + "\n".join(f"- {p}" for p in rules["problems"]))
        return 2
    # gh のアカウントは --task と同じ決め方（dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user）
    repo = dept.repo._replace(gh_user=role.gh_user(dept.repo.gh_user, roleload.load(info.get("path"), info.get("text"))))
    print(f"部署 {dept.name}（ブランチ {dept.branch or '-'}）: 取り込み方 {rules['mode']}、ゲート {rules['gate'] or '-'}")
    if rules["mode"] == "none":
        print("取り込みの決まりが none なので、何もしない（会社の形の [land] で決める）")
        return 0
    return dataclasses.replace(dept, repo=repo), info, rules


def _land_ready(ports: Ports, dept: landplace.Dept) -> int | None:
    """部署がブランチに乗り、場所に未コミットの変更が無いかを確かめる。止めるなら終了の値、進めるなら None。"""
    if not dept.branch:
        print("止めた: 部署がブランチに乗っていない")
        return 1
    try:
        provision.hide_claude_dir(dept.source, ports.git)   # 前の版で立てた部署にも、ローカルだけの無視の決まり（__pycache__/ など）を足す
    except (gitx.GitError, OSError):  # noqa: S110
        pass   # 足せなくても、下の確かめがそのまま見る
    if not ports.is_clean(dept.path):
        print("止めた: 部署の場所に未コミットの変更か git に足していないファイルが有る")
        return 1
    return None


def _head(ports: Ports, dept: landplace.Dept) -> str:
    """部署の場所の先頭の commit。ブランチに乗った場所（_land_ready）なので在る。"""
    head = ports.git.rev(dept.path, "HEAD")
    assert head is not None
    return head


def _aim(request: Request, outer: landgate.Outer, hold: landqueue.Hold, opened: Ruled) -> tuple[Run, str]:
    """メインブランチの名前と gh の鍵と部署の先頭を読む。(この回〔Run〕, 部署の先頭)。読めなければ GitError か GhError。"""
    dept, info, rules = opened
    ports = outer.ports
    main_ = rules["main"] or ports.default_branch(dept.repo)
    # gh の鍵は、GitHub を使う取り込み方（pr と CI のブランチのゲート）でだけ取り出す。ローカルの検証のゲートなら GitHub を要さない
    env = ports.gh_env(dept.repo) if rules["mode"] == "pr" or rules["gate"] != land.GATE_CHECK else None
    shape = landplace.Shape(info, rules, main_, land.Hub(dept.repo.repo, ports.gh, env))
    return Run(request, dept, shape, outer, hold), _head(ports, dept)


def _queue_dir(run: Run) -> str:
    """メインブランチへ入れる列の置き場（共通の .git の下）。"""
    common, queue = run.outer.ports.git.common_dir(run.dept.source), run.shape.rules["queue"]
    assert common is not None and queue is not None   # 代表の clone は git で、呼ぶ側は queue の在る会社でだけ呼ぶ
    return os.path.join(common, queue)


def _line_up(run: Run) -> bool:
    """メインブランチへ入れる列に部署の名で並べたか。並べなければ止めた行を出す。"""
    queue = _queue_dir(run)
    try:
        run.hold.take(queue, name=(run.dept.name, run.dept.work_branch))
    except OSError as e:
        print(f"止めた: メインブランチへ入れる列（{queue}）に入れない: {e}")
        return False
    return True


def _tips(run: Run, head: str, base: str) -> Tips:
    """部署の先頭 head と、ローカルに在るメインブランチの先頭 base の前後を読む。"""
    g, source = run.outer.ports.git, run.dept.source
    landed = g.is_ancestor(source, head, base)
    return Tips(head, base, landed, not landed and not g.is_ancestor(source, base, head))


def _carry_out(run: Run, plan: Plan) -> int:
    """決めたこと plan を行う。もう入っていれば片付け、遅れていればリベースし、書き換えの取り合いのゲートと知らせを見て、
    ゲートを回し、緑なら push して片付ける。終了の値。"""
    match plan.step:
        case "offer-pr":
            return landoffer.offer(run, plan.head)
        case "landed":
            print(f"ブランチ {run.dept.work_branch} はもうメインブランチ {run.shape.main} に入っている")
            run.hold.drop()
            return _close(run, plan.head)
        case "rebase":
            return _land_from(run, plan, landplace.rebase_here(run.outer.ports, run.dept, plan.onto, run.shape.main, run.request.config_path))
        case "gate":
            return _land_from(run, plan, plan.head)
        case never:
            typing.assert_never(never)


def _land_from(run: Run, plan: Plan, head: str | None) -> int:
    """メインブランチの先に居る先頭 head（リベースできなかったなら None）を、取り合いのゲートと知らせを見て、束にするなら束ねてゲートに出し、
    緑なら push して片付ける。終了の値。"""
    ports, dept = run.outer.ports, run.dept
    if head is None or not landplace.clear_to_land(ports, dept, plan.onto, head, run.request):
        return 1
    landplace.notices(ports.git, dept, run.shape, plan.onto, head)
    suspect = None
    if plan.batch > 1 and run.request.undo:   # 戻す commit には、ほかの部署の札を乗せない（乗せた札が落ちると、main が赤のまま残る）
        ended = landbatch.bundle(run, head, plan.onto)
        if isinstance(ended, int):
            return ended
        head, suspect = ended.head, ended.suspect
    return _gate_and_publish(run, head, suspect)


def _gate_and_publish(run: Run, head: str, suspect: TicketFacts | None = None) -> int:
    """ゲートを回し、緑なら push して、入れた後の検証と片付けまで進む。suspect は、乗せた束が赤だった札（この部署 1 本が緑なら、その札が
    原因）。終了の値。"""
    try:
        verdict, label, points, ref = landgate.gate(run, head, run.dept.path)
    except (gitx.GitError, ghx.GhError, OSError, ValueError) as e:
        print(f"止めた: {e}")
        return 1
    print(f"ゲート（{label}）: {'緑' if verdict['result'] == 'green' else '赤'}")
    if verdict["result"] == "red":
        print(landplace.ask(run.outer.ports, run.dept.place, landcheck.red_text(run.dept.work_branch, label, points), run.request.config_path))
        return 1
    if suspect:
        landbatch.mark_culprit(run, suspect)
    base = run.outer.ports.git.rev(run.dept.path, f"refs/remotes/origin/{run.shape.main}")   # 入れる前の先頭（push すると head に進む）
    code = _publish(run, head)
    if code is not None:
        return code
    landafter.finish(run, head, ref)
    return _close(run, head, base)


def _close(run: Run, landed: str, base: str | None = None) -> int:
    """入れた後の検証と片付け（landverify.close）。落ちて戻す commit ができたら、それを同じ列とゲートに通して入れ、部署に知らせて 1。"""
    ended = landverify.close(run, landed, base)
    if not isinstance(ended, landverify.Undone):
        return ended
    print("入れた commit を戻す commit を作った。頭から回して入れる")
    landverify.told(run, _land(dataclasses.replace(run.request, undo=False), run.outer, run.hold), ended.said)
    return 1


def _publish(run: Run, candidate: str) -> int | None:
    """出す段: メインブランチを取り直し、まだ候補の祖先ならメインブランチを候補へ fast-forward して push する。push したら None。
    メインブランチが先に進んでいれば、部署の場所でリベースしてゲートから回し直した終わりの値（リベースできなければ 1）、止まれば 1。"""
    g, source, main = run.outer.ports.git, run.dept.source, run.shape.main
    try:
        base = land.main_tip(source, main, g)
    except gitx.GitError as e:
        print(f"止めた: メインブランチを取り直せない（{e}）")
        return 1
    if not g.is_ancestor(source, base, candidate):
        # ゲートを回す間にメインブランチが先に進んだ: リベースできれば、リベースしたブランチでゲートから回し直す
        return _rebase_again(run, base)
    try:
        # push は部署の作業場から打つ。push の前のゲート（core.hooksPath の相対の .githooks など）は git を打った作業場の物が走るので、
        # 代表の clone が遅れていると古いゲートが走り、メインブランチの今の決まりで通るはずの push を止めた（2026-10-17 の my_notes。5d75df）
        land.advance(run.dept.path, main, candidate, g)
    except gitx.GitError as e:
        # 断られた訳を、メインブランチを取り直して分ける: 先に進んでいればリベースを依頼し、そうでなければ（ブランチの保護・認証など）止める
        try:
            moved = not g.is_ancestor(source, land.main_tip(source, main, g), candidate)
        except gitx.GitError:
            moved = False
        if not moved:
            print(f"止めた: メインブランチ {main} への push が断られた（{e}）")
            return 1
        try:
            base = land.main_tip(source, main, g)
        except gitx.GitError as e2:
            print(f"止めた: メインブランチを取り直せない（{e2}）")
            return 1
        return _rebase_again(run, base)
    return None


def _rebase_again(run: Run, base: str) -> int:
    """部署の場所でメインブランチの先頭 base の上にリベースし、ゲートから回し直した終わりの値。リベースできなければ 1。"""
    landed = landplace.rebase_here(run.outer.ports, run.dept, base, run.shape.main, run.request.config_path)
    return main_again(run) if landed else 1


def main_again(run: Run) -> int:
    """リベースしたブランチで、--land を頭から回し直す（ゲートも書き換えの取り合いのゲートも、リベースしたブランチでもう一度通す）。
    列の順番（run.hold）は持ったまま回し直す（列に並び直さない）。"""
    print("リベースしたブランチで、ゲートから回し直す")
    return _land(run.request, run.outer, run.hold)


def _preview(request: Request, outer: landgate.Outer, hold: landqueue.Hold) -> int:
    """--land --dry-run。本当の流れ（_land）と同じ物を読んで同じに決め、決めた値を文にして出す（_show）だけで止まる。列に並ばず、
    メインブランチは取り直さずに origin に問い合わせて読む。本当の流れと同じ所で止まると見立てたら、同じ終わりの値を返す。"""
    opened = _open(request, outer.ports, "空打ち（--dry-run）: することを見立てるだけで、何も書かない・push しない・部署に頼まない"
                                         "（取り込み方 pr の pr_check は走らせる）")
    if isinstance(opened, int):
        return opened
    try:
        run, head = _aim(request, outer, hold, opened)
        tips = Tips(head) if run.shape.rules["mode"] == "pr" else _remote_tips(run, head)
        return 1 if tips is None else _show(run, decide(run.shape.rules, tips))
    except (gitx.GitError, ghx.GhError) as e:
        print(f"止めた: {e}")
        return 1


def _remote_tips(run: Run, head: str) -> Tips | None:
    """空打ちの先頭の読み。origin に問い合わせ、ローカルの ref は変えない。origin のメインブランチを読めない・無いときは理由を出して None。"""
    g, source, main_ = run.outer.ports.git, run.dept.source, run.shape.main
    try:
        base = g.remote_rev(source, main_)
    except gitx.GitError as e:
        print(f"止めた: origin のメインブランチ {main_} を読めない（{e}）")
        return None
    if base is None:
        print(f"止めた: origin にメインブランチ {main_} が無い")
        return None
    # ローカルに無い commit なら、メインブランチはローカルの clone が知らない commit へ進んでいる（前後は比べられず、リベースが要る）
    return _tips(run, head, base) if g.rev(source, base) is not None else Tips(head, base, behind=True)


def _show(run: Run, plan: Plan) -> int:
    """決めたこと plan を見立ての文にして出す。終了の値（本当の流れが止まる所なら 1）。"""
    ports, dept, main_ = run.outer.ports, run.dept, run.shape.main
    if plan.step == "offer-pr":
        return landoffer.foresee(run, plan.head)
    if plan.queue:
        print(f"列: 本当に打てば、メインブランチを取り直す前に列 {_queue_dir(run)} に並び、"
              "push し終えるまで先頭を持つ（空打ちでは並ばない）")
    print(f"メインブランチ {main_}: origin の先頭 {plan.onto[:7]}（origin に問い合わせて読んだ。ローカルの ref は取り直していない）")
    if plan.step == "rebase":
        print(f"見立て: メインブランチが部署のブランチの祖先でないので、本当に打てば部署の場所で git でリベースしてからゲートに出す（空打ちでは"
              f"リベースしないので、ここで止まる）。機械で解けないぶつかりが残れば、部署に頼む文:\n"
              f"{landrebase.rebase_text(dept.work_branch, main_)}")
        return 1
    if plan.step == "landed":
        print(f"見立て: ブランチ {dept.work_branch} はもうメインブランチ {main_} に入っているので、片付けに進む")
    elif not _show_gate(run, plan):
        return 1
    landtidy.foresee(run.request.fold, ports, dept)
    return 0


def _show_gate(run: Run, plan: Plan) -> bool:
    """ゲートに出して入れる見立て（書き換えの取り合い・知らせ・入れる commit・ゲート・緑ならすること）。本当の流れが止まる所なら偽。"""
    ports, dept = run.outer.ports, run.dept
    taken = landplace.overwrite_gate(ports, dept, plan.onto, plan.head, run.request.keep_removal)
    if taken is not None:
        print(f"止まる見立て: {taken}")
        return False
    landplace.notices(ports.git, dept, run.shape, plan.onto, plan.head)
    if not _show_commits_and_gate(run, plan):
        return False
    print(f"緑なら: メインブランチをもう一度取り直し、まだ祖先ならメインブランチ {run.shape.main} を候補へ fast-forward して push する。赤なら失敗の要点を部署に頼む")
    if plan.batch > 1:
        _show_batch(run, plan)
    if run.shape.rules["verify"]:
        print(f"入れた後の検証: {run.shape.rules['verify']} を回し、入れた物が原因で落ちた（終わりの値 {landverify.BLAMED}）なら、入れた commit を戻す")
    if plan.after:
        print("入れた後の合図: " + "、".join(f"{x['role']}/{x['tool']}" for x in plan.after) + " を呼ぶ（片づかなければ AI に回す）")
    return True


def _show_commits_and_gate(run: Run, plan: Plan) -> bool:
    """見立てのうち、入れる commit とゲートの回し方を出す段。読めなければ偽。"""
    dept, rules, main_ = run.dept, run.shape.rules, run.shape.main
    try:
        got = run.outer.ports.git.subjects(dept.source, plan.onto, plan.head)
        print(f"入れる commit（{len(got)} 件）:\n" + "\n".join(f"- {c}" for c in got))
        assert rules["gate"] is not None   # 取り込み方が ff-after-ci なら在る（land._check_mode）
        if rules["gate"] == land.GATE_CHECK:
            print(f"ゲート: ローカルの検証 {rules['check']} を部署の場所で回す")
        else:
            ref = landgate.gate_ref(rules["gate"], dept.name, dept.work_branch, dept.path, (main_, dept.work_branch))
            print(f"ゲート: 候補の commit をブランチ {ref} に push し、その run の結末を待つ（緑ならゲートのブランチを消す）")
    except (gitx.GitError, OSError, ValueError) as e:
        print(f"止めた: {e}")
        return False
    return True


def _show_batch(run: Run, plan: Plan) -> None:
    """--land --dry-run の束の見立て（束の設計 10）。読むだけで、一時の場所を作らない。本当に打てば列の最後に並ぶので、この部署は先に並んだ
    札の束に乗るか、先頭を取って後ろに待つ札を束ねる。今列に待つ札の次の束の見込みと、部署のブランチと merge してぶつかる見込みの札を出す。"""
    g, source, branch, queue = run.outer.ports.git, run.dept.source, run.dept.work_branch, _queue_dir(run)
    waiting = landqueue.alive(queue) if os.path.isdir(queue) else []
    print(f"束: 上限 {plan.batch} 本。本当に打てば列の最後に並び、先に並んだ札の束に乗るか、先頭を取ったときに後ろに待つ札を束ねる（今待つ札 {len(waiting)} 本）")
    if not waiting:
        return
    marks = landqueue.suspects(queue)
    nxt = batch.upcoming([(n, landqueue.who(queue, n)) for n in waiting[1:]], plan.batch, marks)

    def name(ticket: str) -> str:
        who = landqueue.who(queue, ticket)
        return who[0] if who and who[0] else ticket

    print(f"- 今先頭で進む札: {name(waiting[0])}。次の束の見込み: {'・'.join(name(n) for n in nxt) or '無し'}")
    clash = [name(n) for n in waiting for w in [landqueue.who(queue, n)] if w and w[1] and w[1] != branch
             and g.rev(source, f"refs/heads/{w[1]}") and g.merges_clean(source, plan.head, f"refs/heads/{w[1]}") is False]
    if clash:
        print(f"- 部署のブランチと merge するとぶつかる見込み: {'・'.join(clash)}（同じ束に入れば、ぶつかる札の手前で束を閉じる）")
    if branch in marks:
        print("- このブランチには疑いの印が有る（前の束が赤だった）ので、束に乗らずに 1 本で通る")
    print("- 見積もりは名乗り・疑いの印・merge の見込みだけで見た物で、外れうる（当たらなかったぶつかりは本番の重ねる段で出る）")
