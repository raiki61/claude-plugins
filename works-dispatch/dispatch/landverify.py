#!/usr/bin/env python3
"""--land が push し終えた後の検証（会社の形の [land] の verify）。検証のコマンドを回して緑なら部署を片付け（close）、入れた物が原因で落ちたと
コマンドが言えば、入れた commit を戻す commit を部署のブランチに作る（_undo）。戻す commit をメインブランチに入れるのは landing.py（同じ列と
ゲートを通す）。main の CI のように、入れる前には回せない検証のための段で、検証の中身（どの CI を、どう待つか）は知らない。

原因と決めるのはコマンドの側で、終わりの値 BLAMED だけが「この --land が入れた物が原因」を言う。ほかの 0 でない値（コマンドが落ちた・
見られなかった・原因を決められない）では戻さない。LUCI Bisection が、原因の変更を自動で戻す前に確かめ直すのと同じ分け方
（https://chromium.googlesource.com/infra/luci/luci-go/+/HEAD/bisection/ の culpritverification と revertculprit）。
"""

from __future__ import annotations

import dataclasses
import typing

import gitx
from nodes import land, landrebase
import landgate
import landplace
import landtidy

if typing.TYPE_CHECKING:
    import landing

BLAMED = 10   # verify の終わりの値: 入れた物が原因で落ちた。1・2・126・127 などは、コマンド自身の失敗（Python の例外・無いコマンド）と重なるので使わない
SHOWN = 3     # 戻す commit の本文に写す、検証の出力の頭の行数


@dataclasses.dataclass(frozen=True)
class Undone:
    """入れた commit を戻す commit を、部署のブランチに作った。said は検証の出力の頭。"""

    said: str


def close(run: landing.Run, landed: str, base: str | None = None) -> int | Undone:
    """入れ終えた --land を閉じる。検証（verify。書いていなければ飛ばす）が緑なら部署を片付けて、その終わりの値。落ちれば部署を残し、
    入れた物が原因なら戻す commit を作って Undone、戻さないなら部署に頼んで 1。landed は入れた先頭、base は入れる前のメインブランチの
    先頭（束で入れた回は、どの部署の commit が原因か決まらないので渡さない。もう入っていた回は、入れる前の先頭が残っていないので渡せない）。"""
    code, said = _verify(run, landed)
    if code == 0:
        # 戻した回は、部署が直して入れ直すので残す
        return landtidy.tidy(run.request.fold, run.outer.ports, run.dept, landed) if run.request.undo else 0
    kept = ("検証は原因を言わなかった" if code != BLAMED else "戻す commit を入れた後の検証なので、重ねて戻さない" if not run.request.undo
            else "束で入れたか --land を打ち直した回で、この部署の commit だけを戻せる範囲が分からない" if base is None else _undo(run, base, landed, said))
    if kept is None:
        return Undone(said)
    print(_ask(run, f"入れた後の検証が落ちた（終わりの値 {code}）。自動では戻さなかった（{kept}）。検証の出力を読んで直す: {said}"))
    return 1


def _verify(run: landing.Run, landed: str) -> tuple[int, str]:
    """検証を部署の場所で回し、出力を出す。(終わりの値, 出力の頭 SHOWN 行)。"""
    command = run.shape.rules["verify"]
    if not command:
        return 0, ""
    print(f"入れた後の検証 {command} を回す（メインブランチへの列は次へ渡してある）", flush=True)
    code, out = run.outer.checker(command, run.dept.path, {landgate.WORKS_LAND_TIP: landed})
    print(out.rstrip(), flush=True)
    return code, "\n".join(out.strip().splitlines()[:SHOWN])


def _undo(run: landing.Run, base: str, landed: str, said: str) -> str | None:
    """部署のブランチを今のメインブランチへ進め、base より後 landed までの commit を戻す commit を 1 つ積む。作れたら None、作れなければ訳。"""
    g, dept, main = run.outer.ports.git, run.dept, run.shape.main
    try:
        if g.rev(dept.path, "HEAD") != landed or not run.outer.ports.is_clean(dept.path):
            return "部署の場所に、入れた後の commit か未コミットの変更が在る"
        gone = g.subjects(dept.path, base, landed)
        left = landrebase.undo(dept.path, land.main_tip(dept.source, main, g), (base, landed),
                               f"revert: 入れた後の検証が落ちたので、部署 {dept.name} の {len(gone)} commit を戻す\n\n{said}\n\n"
                               "戻した commit:\n" + "\n".join(f"- {x}" for x in gone), g)
    except gitx.GitError as e:
        return f"git が断った（{e}）"
    return f"後から入った変更とぶつかる: {'・'.join(left)}" if left else None


def told(run: landing.Run, code: int, said: str) -> None:
    """戻す commit をメインブランチに入れに行った結末を、部署に知らせる。code はその回の --land の終わりの値で、入った後の検証の結末も混ざるので、
    入ったかはメインブランチを見て決める。"""
    g, place = run.outer.ports.git, run.dept.path
    head = g.rev(place, "HEAD")
    assert head is not None   # 戻す commit を積んだ部署の場所
    undone = ("入れた commit を戻す commit を作ったが、入れられなかった（上の出力を見る）" if not g.is_ancestor(place, head, f"refs/remotes/origin/{run.shape.main}")
              else "入れた commit を戻した" if code == 0 else "入れた commit を戻したが、戻した後の検証は緑にならなかった（上の出力を見る）")
    print(_ask(run, f"入れた後の検証が落ちたので、{undone}。"
                    f"入れ直すときは、このブランチで git revert {head} を打って中身を戻し、直してから --land を打つ。検証の出力: {said}"))


def _ask(run: landing.Run, text: str) -> str:
    """部署に頼む（landplace.ask）。"""
    return landplace.ask(run.outer.ports, run.dept.place, text, run.request.config_path)
