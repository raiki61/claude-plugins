#!/usr/bin/env python3
"""--land が部署の場所に対してする操作（landing.py から分けた）。部署を探す find、部署に直しを頼む ask・tell、リベース rebase_here、
書き換えの取り合いのゲート overwrite_gate・clear_to_land、止めない知らせ notices と、部署と会社の形の値 Dept・Shape を持つ。ゲートを回す段（landgate.py）と流れの順（landing.py）は持たない。"""

from __future__ import annotations

import argparse
import dataclasses
import os
import typing

from ports import chat, term
import deptattrs
import gitx
import deliver_target
from nodes import landcheck, landrebase, role, tree

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    import config
    import landing
    from companytypes import Info, LandRules
    from gittypes import Git
    from nodes import land
    from porttypes import Place
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class Dept:
    """--land が名前で引いた部署。repo は会社のリポジトリ（config.Repo。gh のアカウントは会社の形で決めた物）、found は引いたときの元の clone の
    worktree の並び、place はそのうちの部署の行、attrs は部署の属性（company.*）、asked は --land に打った名前。部署を引く 1 度の読みで揃う。"""

    repo: config.Repo
    found: list[Place]
    place: Place
    attrs: deptattrs.Attrs
    asked: str

    @property
    def name(self) -> str:
        return self.attrs.name or self.asked

    @property
    def branch(self) -> str | None:
        return self.place.get("branch")

    @property
    def work_branch(self) -> str:
        """乗っているブランチの名前。ブランチに乗っていない部署は --land の入口（landing._land_ready）が止めるので、その後の段はこちらを読む。"""
        assert self.branch is not None
        return self.branch

    @property
    def path(self) -> str:
        return self.place["path"]

    @property
    def source(self) -> str:
        return self.repo.source


@dataclasses.dataclass(frozen=True)
class Shape:
    """部署の会社の形と、そこから決まる入れ方。info は会社の形の読み（tree.read_info）、rules は部署の役で読んだ [land] の決まり
    （land.read_rules）、main は入れ先のメインブランチ、hub は GitHub に問う口（gh の鍵は会社の形のアカウントの物。GitHub を使わない決まりなら
    鍵は無い）。会社の形を読み直せば 4 つとも替わる。"""

    info: Info
    rules: LandRules
    main: str
    hub: land.Hub


def tell(name: str, text: str, config_path: str | None, ports: Ports, cwd: str) -> tuple[int, str]:
    """部署 name に返事の要らない知らせを --say と同じ口（says.say）で置く。(終わりの値, 出した行)。試験が差し替える。"""
    import contextlib
    import io
    import says   # says は askflow を読み、askflow は入口の層で landplace より重いので、要るときだけ読む
    out = io.StringIO()
    a = argparse.Namespace(say=name, text=text, brief=None, from_name="--land", from_account=None, dry_run=False, config=config_path)
    with contextlib.redirect_stdout(out):
        code = says.say(a, ports, cwd)
    return code, out.getvalue().strip()


def ask(ports: Ports, place: Place, text: str, config_path: str | None = None) -> str:
    """部署に直しを頼む。部署の窓（herdr のペイン）には打たず、--say と同じにログへ知らせを置き、待ち受けが裏で渡す（持ち主 2026-11-01
    「herdrが逆に直でうたれるとまずい。裏で送ってほしい」。タスク番号 9dccfe・7714db）。--land を打ったのが部署の会話そのものなら、知らせは
    置かず、文を出すだけにする（出力をその会話が読む）。置けなければ、文を出して呼んだ側に渡させる。"""
    attrs = ports.attrs(place["path"])
    name = attrs.name or place.get("branch")
    if attrs.session and attrs.session == chat.session_of(getattr(ports, "env", os.environ)):
        return f"この部署の会話が直す: {text}"
    if not name:
        return f"部署の名前もブランチも無いので知らせを置けなかった。次の文を部署に渡す: {text}"
    try:
        code, said = tell(name, text, config_path, ports, place["path"])
    except (term.Error, deliver_target.DeliverError, OSError) as e:
        code, said = 1, str(e)
    if code:
        return f"部署 {name} に知らせを置けなかった（{said or f'終わりの値 {code}'}）。次の文を部署に渡す: {text}"
    return f"部署 {name} に知らせを置いた（窓には打たない）: {text}" + (f"\n{said}" if said else "")


def find(found: Sequence[Place], name: str, attrs_of: deptattrs.Reader) -> list[tuple[Place, deptattrs.Attrs]]:
    """部署を名前かブランチの名前で探す。当たらなければ前の名前（--reorg が書く company.former-names）で探す。"""
    office = next((attrs_of(p["path"]) for p in found if not p.get("linked")), deptattrs.NONE)
    rows = [(p, a) for p in found if p.get("linked") and not p.get("prunable")
            for a in [attrs_of(p["path"])] if not tree.copied_from(office, a)]   # 本社の属性の写しは部署でない
    hits = [(p, a) for p, a in rows if a.name == name or p.get("branch") == name]
    return hits or [(p, a) for p, a in rows if name in gitx.former_names(a)]


def rebase_here(ports: Ports, dept: Dept, base: str, main: str, config_path: str | None = None) -> str | None:
    """メインブランチが先に進んだ部署のブランチを、部署の場所で git のリベース（landrebase.auto_rebase）でメインブランチの上に載せ、origin の部署のブランチにも出す。
    リベースした頭の commit を返す。git が機械で解けないぶつかりが残れば、リベースをやめて元のブランチに戻し、部署の会話にリベースを
    頼んで（ログの知らせ。ask）None（今までどおり）。部署の会話の手直しは、git の解けないぶつかりだけに要る（持ち主 2026-10-17「gitとかの機能で
    マージをできるだけ」）。"""
    branch = dept.work_branch
    if not ports.is_clean(dept.path):
        # ゲートを待つ間に部署の会話が書いた（窓口から打った --land）。書きかけをリベースに巻き込まない
        print(ask(ports, dept.place, landrebase.rebase_text(branch, main), config_path))
        return None
    try:
        new, left = landrebase.auto_rebase(dept.path, branch, base, ports.git)
    except gitx.GitError as e:
        new, left = None, [f"（{e}）"]
    if new:
        print(f"メインブランチ {main} が先に進んでいたので、ブランチ {branch} を git でメインブランチの上にリベースした（{new[:7]}）"
              + (f"。注記: {'・'.join(left)}" if left else f"。origin の {branch} にも出した"))
        return new
    print(f"メインブランチ {main} が先に進んでいて、git でリベースするとぶつかりが残った（{'・'.join(left)}）。リベースは元に戻した")
    print(ask(ports, dept.place, landrebase.rebase_text(branch, main) + f" ぶつかるファイル: {'・'.join(left)}", config_path))
    return None


def overwrite_gate(ports: Ports, dept: Dept, main_sha: str, head: str, keep_removal: bool) -> str | None:
    """書き換えの取り合いのゲート。部署がメインブランチを最後に知った位置（属性 company.base。--task がブランチを作ったときと、この部署の --land の
    後に書く）より後に、ほかの部署がメインブランチへ入れた行を、部署のブランチが消していれば、部署に頼む文を返す（渡すのは呼ぶ側）。
    通すなら None。位置の記録が無い部署（前の版で立てた部署）は見ずに注記だけを出す（今のメインブランチとの merge-base は、
    リベースした後のブランチではメインブランチの先頭になり、何も見つけないため）。"""
    since = dept.attrs.base
    if not since:
        print("注記: この部署にはメインブランチを知った位置（company.base）の記録が無いので、書き換えの取り合いのゲートは見ない"
              "（前の版で立てた部署。この --land の後から記録する）")
        return None
    try:
        hits = landcheck.taken(dept.path, since, main_sha, head, ports.git)
    except gitx.GitError as e:
        print(f"注記: 書き換えの取り合いのゲートを見られなかった（{e}）")
        return None
    if not hits:
        print(f"書き換えの取り合いのゲート: 通った（{since[:7]} より後にほかの部署が入れた行を、このブランチは消していない）")
        return None
    if keep_removal:
        print(f"書き換えの取り合いのゲート: このブランチはほかの部署が入れた {len(hits)} 行を消すが、--keep-removal で通す")
        return None
    return landcheck.taken_text(dept.work_branch, since, hits)


def clear_to_land(ports: Ports, dept: Dept, base: str, head: str, request: landing.Request) -> bool:
    """部署の先頭 head が書き換えの取り合いのゲートを通るか。止まれば、部署に直しを頼んで偽。request は打った --land の指定。"""
    text = overwrite_gate(ports, dept, base, head, request.keep_removal)
    if text is not None:
        print(ask(ports, dept.place, text, request.config_path))
    return text is None


def notices(g: Git, dept: Dept, shape: Shape, base: str, head: str) -> None:
    """止めない知らせを 2 つ出す（タスク 3d08a5）。1 つは検査の基準のファイル（[land] の baselines）を緩める書き換え（--update など）で、
    結果報告に理由を書かせるため。もう 1 つは部署の受け持ち（[[skills]] の paths）の外のファイルの変更で、触った受け持ちを結果報告に書くか、
    その受け持ちに --ask で頼むかを促すため。どちらも、受け持ちの外を一続きに直す正しい場合が有るので止めない。"""
    source, rules = dept.source, shape.rules
    try:
        changed = g.forked_paths(source, base, head)
        hits = [h for h in (landcheck.loosened(p, g.file_at(source, base, p), g.file_at(source, head, p))
                            for p in rules["baselines"] if p in changed) if h]
    except gitx.GitError as e:
        print(f"注記: 変えたファイルを読めないので、基準の書き換えと受け持ちの外の照合をしなかった（{e}）")
        return
    if hits:
        print(landcheck.loosened_text(hits))
    skills = shape.info.get("skills") or []
    duty = role.duty_of(skills, dept.attrs.name)
    groups = landcheck.outside(skills, duty, [p for p in changed if p not in rules["baselines"]])
    if groups and duty:   # 受け持ちの無い部署は照合しない（groups が None）
        print(landcheck.outside_text(duty["name"], groups))
