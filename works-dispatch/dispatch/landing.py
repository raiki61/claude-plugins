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

--dry-run（_preview）は 1 の後で分かれ、決まりと、することの見立て（リベースが要るか・入れる commit・ゲート・片付け）を
出すだけにする。何も書かない（取り込み方 pr の pr_check は走らせるので、そのコマンドが書く物は別）: メインブランチの先頭は fetch せず origin に問い合わせて読み（ls-remote。ローカルの ref は変えない）、
ゲートに出さず、ローカルの検証を回さず、
部署に知らせを置かず、片付けない。本当の流れが止まる所と、見立てそのものの失敗では 1 を返す。

段の部品は役目ごとに分けた: ゲートの段は landgate.py、部署の場所への操作（探す・頼む・リベース・書き換えの取り合いのゲート）は landplace.py、
束の道は landbatch.py、push し終えた後の始末は landafter.py、入れた部署の片付けは landtidy.py。ここは並べる順と空打ちの見立てを持つ。
"""

import os
import time
import types

from ports import term
import config
import ghx
import gitx
import prcheck
import roleload
from nodes import batch, land, landcheck, landqueue, landrebase, provision, role, tree
import landafter
import landbatch
import landgate
import landplace
import landtidy

RUN_PAUSE_S = 10  # ゲートのブランチに push した後、run が現れるのを見に行く間


def main(cfg, repo, name, ports, rows, reasons, config_path=None, pause=lambda: time.sleep(RUN_PAUSE_S), today=None,
        checker=landgate.run_check, dry_run=False, keep_removal=False, after=None, hold=None):
    """--land <名前>。rows は cleans._department_rows、reasons は片付けで残す訳（cleans.DEPT_REASONS）。
    after はメインブランチへ push し終えた後に、会社の形の [[land.after]]（合図。タスク番号の設計 5.5）の並びと代表の clone と部署の属性を渡して
    呼ぶ関数（calls.fire）で、出す行の並びを返す。
    dry_run なら、することの見立てを出すだけで何も書かない（_preview）。hold は列の順番（landqueue.Hold）で、回し直し（main_again）が
    前の回の順番を持ったまま渡す。省けば、この回で持ち、終わるときに手放す。"""
    if hold is not None:
        return _main(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, dry_run, keep_removal, after, hold)
    with landqueue.Hold() as hold:
        return _main(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, dry_run, keep_removal, after, hold)


def _main(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, dry_run, keep_removal, after, hold):
    """main の中身（列の順番 hold を受け取った後）。段: 部署を探す（_land_target）→ 取り込みの決まりを読む（_land_rules）→
    部署の場所を確かめる（_land_ready）→ メインブランチを取り直す（_land_prepare。空打ち・pr はここで終わる）→ 入れる（_land_head）。"""
    code, hit = _land_target(ports, repo, name)
    if code is not None:
        return code
    found, place, attrs = hit
    branch, path, source = place.get("branch"), place["path"], repo.source
    code, got = _land_rules(ports, repo, name, place, attrs, config_path)
    if code is not None:
        return code
    info, rules, repo = got
    code = _land_ready(ports, source, path, branch, dry_run)
    if code is not None:
        return code
    code, got = _land_prepare(cfg, repo, name, ports, rows, reasons, found, place, attrs, rules, info, keep_removal, dry_run, hold, checker)
    if code is not None:
        return code
    main, env, head, base = got
    run = types.SimpleNamespace(
        cfg=cfg, repo=repo, ports=ports, rows=rows, reasons=reasons, found=found, place=place, attrs=attrs, name=attrs.get("name") or name,
        branch=branch, path=path, source=source, info=info, rules=rules, main=main, env=env, pause=pause, today=today, checker=checker,
        after=after, hold=hold, keep_removal=keep_removal, config_path=config_path,
        again=lambda: main_again(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, keep_removal, after, hold))
    return _land_head(run, head, base)


def _land_target(ports, repo, name):
    """部署を名前かブランチの名前（無ければ前の名前）で探す。(止めるときの終了の値, (worktree の並び, 部署の場所, 部署の属性))。"""
    try:
        found = ports.places(repo)
    except term.Error as e:
        print(f"止めた: 元の clone の worktree を読めない（{e}）")
        return 1, None
    hits = landplace.find(found, name, ports.attrs)
    if len(hits) != 1:
        print(f"止めた: 部署 {name} が" + ("無い（今の名前・前の名前・ブランチの名前で探した。部署の名前は --tree の「会話」に出る）"
                                         if not hits else f" {len(hits)} つ在る（ブランチの名前で指す）"))
        return 1, None
    place, attrs = hits[0]
    if attrs.get("name") != name and place.get("branch") != name:
        print(f"注記: {name} は前の名前。部署の今の名前は {attrs.get('name') or '-'}")
    return None, (found, place, attrs)


def _land_rules(ports, repo, name, place, attrs, config_path):
    """会社の形を読み、部署の役で [land] の決まりを読む。gh のアカウントも決める。取り込み方が none なら 0 で終える。
    (止めるときの終了の値, (会社の形, 決まり, gh のアカウントを決めた repo))。"""
    info = tree.read_info(repo.source, config.folder_of(config_path, os.environ), ports.git)
    rules = land.read_rules(info.get("path"), attrs.get("role"), info.get("text"))
    for n in info["notes"]:
        if n not in rules["problems"]:   # [land] の知らない鍵は、下の止めた訳に出す
            print(f"注記: {n}")
    if rules["problems"]:
        print("止めた（取り込みの決まりが読めない）:\n" + "\n".join(f"- {p}" for p in rules["problems"]))
        return 2, None
    # gh のアカウントは --task と同じ決め方（dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user）
    repo = repo._replace(gh_user=role.gh_user(repo.gh_user, roleload.load(info.get("path"), info.get("text")))[0])
    gate = rules["gate"] or "-"
    print(f"部署 {attrs.get('name') or name}（ブランチ {place.get('branch') or '-'}）: 取り込み方 {rules['mode']}、ゲート {gate}")
    if rules["mode"] == "none":
        print("取り込みの決まりが none なので、何もしない（会社の形の [land] で決める）")
        return 0, None
    return None, (info, rules, repo)


def _land_ready(ports, source, path, branch, dry_run):
    """部署がブランチに乗り、場所に未コミットの変更が無いかを確かめる。止めるなら終了の値、進めるなら None。"""
    if dry_run:
        print("空打ち（--dry-run）: することを見立てるだけで、何も書かない・push しない・部署に頼まない（取り込み方 pr の pr_check は走らせる）")
    if not branch:
        print("止めた: 部署がブランチに乗っていない")
        return 1
    try:
        provision.hide_claude_dir(source, ports.git)   # 前の版で立てた部署にも、ローカルだけの無視の決まり（__pycache__/ など）を足す
    except (gitx.GitError, OSError):  # noqa: S110
        pass   # 足せなくても、下の確かめがそのまま見る
    if not ports.is_clean(path):
        print("止めた: 部署の場所に未コミットの変更か git に足していないファイルが有る")
        return 1
    return None


def _offer_pr(repo, ports, rules, path, branch, main, head, env, checker):
    """取り込み方 pr の道。確かめが通れば PR を出す（開いていれば push だけ）。終了の値。"""
    if not _pr_checked(rules, path, main, head, checker):
        return 1
    url, how, onto = land.offer_pr(repo.source, branch, main, ports.git, land.Hub(repo.repo, ports.gh, env))
    if how == "stacked":
        print(land.stacked_text(branch, url, onto, main))
        return 1
    print(f"PR を出した: {url}" if how == "made" else f"PR は既に開いているので、ブランチを push しただけ: {url}")
    return 0


def _line_up(g, source, rules, hold, who):
    """メインブランチへ入れる列に who の名で並べたか。並べなければ止めた行を出す。"""
    queue = os.path.join(g.common_dir(source), rules["queue"])
    try:
        hold.take(queue, name=who)
    except OSError as e:
        print(f"止めた: メインブランチへ入れる列（{queue}）に入れない: {e}")
        return False
    return True


def _land_prepare(cfg, repo, name, ports, rows, reasons, found, place, attrs, rules, info, keep_removal, dry_run, hold, checker):
    """メインブランチの名前と gh の鍵と部署の先頭を読み、空打ちなら見立て（_preview）を、取り込み方 pr なら PR を出して終える。
    ff-after-ci なら列に並び（queue が有れば）、メインブランチを取り直す。
    (終えるときの終了の値, (メインブランチ, gh の鍵, 部署の先頭, 取り直したメインブランチの先頭))。"""
    g, source, branch, path = ports.git, repo.source, place.get("branch"), place["path"]
    try:
        main = rules["main"] or ports.default_branch(repo)
        # gh の鍵は、GitHub を使う取り込み方（pr と CI のブランチのゲート）でだけ取り出す。ローカルの検証のゲートなら GitHub を要さない
        env = ports.gh_env(repo) if rules["mode"] == "pr" or rules["gate"] != land.GATE_CHECK else None
        head = g.rev(path, "HEAD")
        if dry_run:
            return _preview(cfg, repo, ports, found, place, attrs.get("name") or name, rules, main, head, rows, reasons,
                            attrs, keep_removal, info, checker), None
        if rules["mode"] == "pr":
            return _offer_pr(repo, ports, rules, path, branch, main, head, env, checker), None
        # 名乗れば、判断役の --land-order が順を決められる
        if rules["queue"] and not _line_up(g, source, rules, hold, (attrs.get("name") or name, branch)):
            return 1, None
        base = land.refresh(source, main, g)
    except (gitx.GitError, ghx.GhError) as e:
        print(f"止めた: {e}")
        return 1, None
    return None, (main, env, head, base)


def _pr_checked(rules, path, main, head, checker):
    """取り込み方 pr で PR を出す（か push する）前に、会社の形の pr_check を走らせる（prcheck.py）。書いていなければ何もせずに真。
    通れば結果を出して真、通らなければ止めた訳と出力の終わりを出して偽。"""
    if not rules["pr_check"]:
        return True
    ok, said = prcheck.result(rules["pr_check"], path, f"origin/{main}", head, checker)
    print(f"{prcheck.ITEM}: {said}" if ok else f"止めた: PR を人に渡す前の確かめが通らないので、PR を出さない・push しない\n{said}")
    return ok


def _ready_head(run, head, base):
    """ゲートに出せる部署の先頭: base より遅れていればリベースし、書き換えの取り合いのゲートを通す。出せなければ None。"""
    g, source, branch, path, place = run.ports.git, run.source, run.branch, run.path, run.place
    if not g.is_ancestor(source, base, head):
        head = landplace.rebase_here(run.ports, place, path, branch, base, run.main, run.rules, run.config_path)
        if head is None:
            return None
    stop = landplace.overwrite_gate(run.ports, place, run.attrs, branch, base, head, run.keep_removal, config_path=run.config_path)
    if stop is not None:
        print(stop)
        return None
    return head


def _land_head(run, head, base):
    """取り直したメインブランチ base に部署の先頭 head を入れる: 束なら前の束で入った物を受け取り、もう入っていれば片付け、
    遅れていればリベースし、書き換えの取り合いのゲートと知らせを見て、ゲートを回し、緑なら push して片付ける。終了の値。"""
    g, source, branch, path = run.ports.git, run.source, run.branch, run.path
    bundles = run.rules["batch"] > 1 and run.hold.queue is not None
    if bundles:
        # 束の会社は順番を取った後に HEAD を読み直し（列で待つ間に足した commit も入れる）、前の束で入っていれば受け取る（束の設計 8.2）
        head = g.rev(path, "HEAD")
        code, head = landbatch.adopt(run, head, base)
        if code is not None:
            return code
    if g.is_ancestor(source, head, base):
        print(f"ブランチ {branch} はもうメインブランチ {run.main} に入っている")
        run.hold.drop()
        return landtidy.tidy(run.cfg, run.repo, run.ports, run.found, path, run.rows, run.reasons, head)
    head = _ready_head(run, head, base)
    if head is None:
        return 1
    landplace.notices(g, source, run.info, run.attrs, run.rules, base, head)
    if bundles:
        code, head = landbatch.bundle(run, head, base)
        if code is not None:
            return code
    return _gate_and_publish(run, head)


def _gate_and_publish(run, head):
    """ゲートを回し、緑なら push して片付ける。終了の値。"""
    try:
        verdict, label, points, ref = landgate.gate(run, head, head, run.path)
    except (gitx.GitError, ghx.GhError, OSError, ValueError) as e:
        print(f"止めた: {e}")
        return 1
    print(f"ゲート（{label}）: {'緑' if verdict['result'] == 'green' else '赤'}")
    if verdict["result"] == "red":
        print(landplace.ask(run.ports, run.place, landcheck.red_text(run.branch, label, points), run.config_path))
        return 1
    code = _publish(run, head)
    return landafter.finish(run, head, ref) if code is None else code


def _publish(run, candidate):
    """出す段: メインブランチを取り直し、まだ候補の祖先ならメインブランチを候補へ fast-forward して push する。push したら None。
    メインブランチが先に進んでいれば、部署の場所でリベースしてゲートから回し直した終わりの値（リベースできなければ 1）、止まれば 1。"""
    g, source, main = run.ports.git, run.source, run.main
    rebase = lambda base: run.again() if landplace.rebase_here(run.ports, run.place, run.path, run.branch, base, main, run.rules, run.config_path) else 1
    try:
        base = land.refresh(source, main, g)
    except gitx.GitError as e:
        print(f"止めた: メインブランチを取り直せない（{e}）")
        return 1
    if not g.is_ancestor(source, base, candidate):
        # ゲートを回す間にメインブランチが先に進んだ: リベースできれば、リベースしたブランチでゲートから回し直す
        return rebase(base)
    try:
        # push は部署の作業場から打つ。push の前のゲート（core.hooksPath の相対の .githooks など）は git を打った作業場の物が走るので、
        # 代表の clone が遅れていると古いゲートが走り、メインブランチの今の決まりで通るはずの push を止めた（2026-10-17 の my_notes。5d75df）
        land.advance(run.path, main, candidate, g)
    except gitx.GitError as e:
        # 断られた訳を、メインブランチを取り直して分ける: 先に進んでいればリベースを依頼し、そうでなければ（ブランチの保護・認証など）止める
        try:
            moved = not g.is_ancestor(source, land.refresh(source, main, g), candidate)
        except gitx.GitError:
            moved = False
        if not moved:
            print(f"止めた: メインブランチ {main} への push が断られた（{e}）")
            return 1
        try:
            base = land.refresh(source, main, g)
        except gitx.GitError as e2:
            print(f"止めた: メインブランチを取り直せない（{e2}）")
            return 1
        return rebase(base)
    return None


def main_again(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, keep_removal, after, hold):
    """リベースしたブランチで、--land を頭から回し直す（ゲートも書き換えの取り合いのゲートも、リベースしたブランチでもう一度通す）。
    列の順番（hold）は持ったまま回し直す（列に並び直さない）。"""
    print("リベースしたブランチで、ゲートから回し直す")
    return main(cfg, repo, name, ports, rows, reasons, config_path, pause, today, checker, False, keep_removal, after, hold)


def _preview_queue(g, source, rules):
    """空打ちで、列の有る会社なら並び方の行を出す。"""
    if rules["queue"]:
        print(f"列: 本当に打てば、メインブランチを取り直す前に列 {os.path.join(g.common_dir(source), rules['queue'])} に並び、"
              "push し終えるまで先頭を持つ（空打ちでは並ばない）")


def _preview(cfg, repo, ports, found, place, name, rules, main, head, rows, reasons, attrs=None, keep_removal=False, info=None,
             checker=landgate.run_check):
    """--land --dry-run の見立て。本当の流れ（main）と同じ所で止まると見立てたら、同じ終わりの値を返す。"""
    g, branch, path, source = ports.git, place["branch"], place["path"], repo.source
    if rules["mode"] == "pr":
        return _preview_pr(rules, path, branch, main, head, checker)
    base = _preview_base(g, source, main)
    if base is None:
        return 1
    _preview_queue(g, source, rules)
    known = g.rev(source, base) is not None   # ローカルに無い commit なら、メインブランチはローカルの clone が知らない commitへ進んでいる
    print(f"メインブランチ {main}: origin の先頭 {base[:7]}（origin に問い合わせて読んだ。ローカルの ref は取り直していない）")
    if known and g.is_ancestor(source, head, base):
        print(f"見立て: ブランチ {branch} はもうメインブランチ {main} に入っているので、片付けに進む")
        return landtidy.tidy(cfg, repo, ports, found, path, rows, reasons, head, dry_run=True)
    if not (known and g.is_ancestor(source, base, head)):
        print(f"見立て: メインブランチが部署のブランチの祖先でないので、本当に打てば部署の場所で git でリベースしてからゲートに出す（空打ちでは"
              f"リベースしないので、ここで止まる）。機械で解けないぶつかりが残れば、部署に頼む文:\n"
              f"{landrebase.rebase_text(branch, main)}")
        return 1
    stop = landplace.overwrite_gate(ports, place, attrs or {}, branch, base, head, keep_removal, dry_run=True)
    if stop is not None:
        print(stop)
        return 1
    landplace.notices(g, source, info, attrs or {}, rules, base, head)
    if _preview_commits_and_gate(g, source, rules, name, branch, path, main, base, head) != 0:
        return 1
    _preview_green(g, source, rules, branch, main, head)
    return landtidy.tidy(cfg, repo, ports, found, path, rows, reasons, head, dry_run=True)


def _preview_green(g, source, rules, branch, main, head):
    """ゲートが緑だったときにする事の見立て（push・束・入れた後の合図）。"""
    print(f"緑なら: メインブランチをもう一度取り直し、まだ祖先ならメインブランチ {main} を候補へ fast-forward して push する。赤なら失敗の要点を部署に頼む")
    if rules["batch"] > 1 and rules["queue"]:
        _preview_batch(g, source, os.path.join(g.common_dir(source), rules["queue"]), rules["batch"], branch, head)
    if rules["after"]:
        print("入れた後の合図: " + "、".join(f"{x['role']}/{x['tool']}" for x in rules["after"]) + " を呼ぶ（片づかなければ AI に回す）")


def _preview_pr(rules, path, branch, main, head, checker):
    """取り込み方 pr の見立て。PR を人に渡す前の確かめが通らなければ、本当の流れと同じく止めて 1。"""
    if not _pr_checked(rules, path, main, head, checker):
        return 1
    print(f"する事: 部署のブランチ {branch}（{head[:7]}）を origin に push し、メインブランチ {main} への PR を出す"
          "（開いた PR が既に在れば push だけ。マージ先がメインブランチでない開いた PR しか無ければ、push だけして PR は出さずに止める）")
    return 0


def _preview_base(g, source, main):
    """origin のメインブランチの先頭。読めない・無いときは理由を出して None。"""
    try:
        base = g.remote_rev(source, main)
    except gitx.GitError as e:
        print(f"止めた: origin のメインブランチ {main} を読めない（{e}）")
        return None
    if base is None:
        print(f"止めた: origin にメインブランチ {main} が無い")
    return base


def _preview_commits_and_gate(g, source, rules, name, branch, path, main, base, head):
    """見立てのうち、入れる commit とゲートの回し方を出す段。読めなければ 1、出せたら 0。"""
    try:
        got = g.subjects(source, base, head)
        print(f"入れる commit（{len(got)} 件）:\n" + "\n".join(f"- {c}" for c in got))
        if rules["gate"] == land.GATE_CHECK:
            print(f"ゲート: ローカルの検証 {rules['check']} を部署の場所で回す")
        else:
            ref = landgate.gate_ref(rules["gate"], name, branch, path, (main, branch))
            print(f"ゲート: 候補の commit をブランチ {ref} に push し、その run の結末を待つ（緑ならゲートのブランチを消す）")
    except (gitx.GitError, OSError, ValueError) as e:
        print(f"止めた: {e}")
        return 1
    return 0


def _preview_batch(g, source, queue, limit, branch, head):
    """--land --dry-run の束の見立て（束の設計 10）。読むだけで、一時の場所を作らない。本当に打てば列の最後に並ぶので、この部署は先に並んだ
    札の束に乗るか、先頭を取って後ろに待つ札を束ねる。今列に待つ札の次の束の見込みと、部署のブランチと merge してぶつかる見込みの札を出す。"""
    waiting = landqueue.alive(queue) if os.path.isdir(queue) else []
    print(f"束: 上限 {limit} 本。本当に打てば列の最後に並び、先に並んだ札の束に乗るか、先頭を取ったときに後ろに待つ札を束ねる（今待つ札 {len(waiting)} 本）")
    if not waiting:
        return
    marks = landqueue.suspects(queue)
    nxt = batch.upcoming([(n, landqueue.who(queue, n)) for n in waiting[1:]], limit, marks)
    name = lambda n: (landqueue.who(queue, n) or (n,))[0] or n   # noqa: E731
    print(f"- 今先頭で進む札: {name(waiting[0])}。次の束の見込み: {'・'.join(name(n) for n in nxt) or '無し'}")
    clash = [name(n) for n in waiting for w in [landqueue.who(queue, n)] if w and w[1] and w[1] != branch
             and g.rev(source, f"refs/heads/{w[1]}") and g.merges_clean(source, head, f"refs/heads/{w[1]}") is False]
    if clash:
        print(f"- 部署のブランチと merge するとぶつかる見込み: {'・'.join(clash)}（同じ束に入れば、ぶつかる札の手前で束を閉じる）")
    if branch in marks:
        print("- このブランチには疑いの印が有る（前の束が赤だった）ので、束に乗らずに 1 本で通る")
    print("- 見積もりは名乗り・疑いの印・merge の見込みだけで見た物で、外れうる（当たらなかったぶつかりは本番の重ねる段で出る）")
