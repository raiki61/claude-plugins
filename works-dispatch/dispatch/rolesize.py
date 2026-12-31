#!/usr/bin/env python3
"""会社の形が部署と窓口に足す役の文の字数を、main へ入れる前に測る（`rolesize.py <リポジトリのルート>`）。作業ツリーの .claude/company.toml から、
受け持ちごと・受け持ちの無い役ごと・窓口の文を、フックと同じ組み立て（role_hook.compose）で組んで字数を出し、線 LINE を超える物が在るか、
会社の形を読めなければ終わりの値 1。リポジトリの軽い検査（scripts/light-check.sh）が回す。

フックの上限（chat.CONTEXT_LIMIT 字。https://code.claude.com/docs/en/hooks ）を超えた文は、会話に頭しか入らず、後ろの手順が落ちる。会話が
始まった後の控え（health.note_size）でしか分からなかったので、超えた会社の形が main に入り、2 度縮め直した（タスク d32ad0・26ccf8）。
"""

from __future__ import annotations

import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from nodes import role, tree  # noqa: E402
from ports import chat  # noqa: E402
import deptattrs  # noqa: E402
import gitx  # noqa: E402
import installed  # noqa: E402
import role_hook  # noqa: E402
import roleload  # noqa: E402
import roleparked  # noqa: E402
from taskcore.ids import AskId

if typing.TYPE_CHECKING:
    from collections.abc import Iterator
    from companytypes import Info, Shape

# 機械とアカウントで長さの変わる物は、決まった字に置き換えて数える（どの機械でも同じ字数になる）。長さは、mise の Python と、裏の会話の置き場の実物に合わせた
SAMPLE_HOME = "/home/user.name"
SAMPLE_RUN = (f"{SAMPLE_HOME}/.local/share/mise/installs/python/3.14/bin/python3 "
              f"{SAMPLE_HOME}/.config-dir/plugins/cache/marketplace/works-dispatch/0123456789ab/dispatch/dispatch.py")
SAMPLE_TMP = f"{SAMPLE_HOME}/.config-dir/jobs/01234567/tmp/tmpdir"
SAMPLE_ROOT = f"{SAMPLE_HOME}/repository-name"   # 会社の形に name が無いとき、会社の名前は代表の clone のフォルダの名前になる
# 上限より手前に引く余裕。会社の形から決まらない物の分: 保留のタスクの文（何件在っても roleparked.PARKED_LIMIT 字まで）と、見本より長いパスの分
PATH_ROOM = 50
MARGIN = roleparked.PARKED_LIMIT + PATH_ROOM
LINE = chat.CONTEXT_LIMIT - MARGIN
LABEL = "/".join(tree.INFO_FILE)   # 出す行と読めない所の訳に書く、会社の形のファイルの名前


def seats(info: Info, shape: Shape) -> Iterator[tuple[str, deptattrs.Attrs, bool]]:
    """会社の形から立つ会話の (見出し, 部署の属性, 窓口か)。受け持ちの部署・受け持ちの無い役の部署（名前は役の名前とみる）・窓口の順。
    役の無い受け持ちの役・書いていない窓口の役・寿命は、部署と窓口を立てる側（deptstart・desks）と同じ部品と既定で決める。"""
    default, _ = role.default(shape, role.DEFAULT)
    desk = role.current(shape, shape["desk_role"] or role.DESK)
    used = {desk} - {default}   # 窓口の役の部署は立てないが、既定の役を兼ねれば --role を省いた部署が立つ
    for duty in info["skills"]:
        name = role.current(shape, duty.get("role") or default)
        used.add(name)
        dept = role.per_ask_name(duty["name"], AskId("0" * 6)) if duty.get("lifetime") == role.PER_ASK else duty["name"]
        yield f"受け持ち {duty['name']}（役 {name}）", _attrs(info, shape, dept, name), False
    for name in dict.fromkeys([default, *shape["roles"], *shape["builtin"]]):   # 会社の形に役が無くても、既定の役と組み込みの役の部署は立つ
        entry = role.entry(shape, name)
        if name not in used and not (entry and entry["machine"]):
            yield f"役 {name}", _attrs(info, shape, name, name), False
    yield f"窓口（役 {desk}）", _attrs(info, shape, desk, desk), True


def _attrs(info: Info, shape: Shape, dept: str, role_name: str) -> deptattrs.Attrs:
    life = role.lifetime_at(role.entry(shape, role_name), info["skills"], dept)
    return deptattrs.Attrs(name=dept, role=role_name, lifecycle=gitx.PERSISTENT if life == role.ALWAYS else gitx.EPHEMERAL)


def sizes(info: Info, shape: Shape) -> list[tuple[str, int]]:
    """会話ごとの (見出し, 足す文の字数)。窓口は、/clear の後に席を引き継いだ行の付く、長いほうの文で数える。"""
    out = []
    for label, attrs, desk in seats(info, shape):
        text = role_hook.compose(SAMPLE_ROOT, info, shape, attrs, head_office=desk).replace(installed.RUN, SAMPLE_RUN)
        if desk:
            text += role_hook.seat_line(attrs)
        out.append((label, len(text + "\n\n" + role_hook.tmpdir_note(SAMPLE_TMP))))
    return out


def measure(root: str) -> tuple[list[tuple[str, int]], list[str]]:
    """作業ツリーの会社の形の (sizes の答え, 読めない所の並び)。読めない所が在れば測らない（足す文が決まらない）。"""
    text = pathlib.Path(root).joinpath(*tree.INFO_FILE).read_text(encoding="utf-8")
    info, shape = tree.read_info(root, None, committed=lambda _: (LABEL, text)), roleload.load(LABEL, text)
    problems = list(dict.fromkeys(info["problems"] + shape["problems"]))
    return ([] if problems else sizes(info, shape)), problems


def main(argv: list[str]) -> int:
    got, problems = measure(str(pathlib.Path(argv[0] if argv else ".").resolve()))
    if problems:
        print("rolesize: 会社の形を読めない所が在り、部署に足す役の文を測れない:\n" + "\n".join(f"- {p}" for p in problems))
        return 1
    over = [x for x in got if x[1] > LINE]
    print("rolesize: 部署に足す役の文の字数（線 " + f"{LINE:,}）: " + "、".join(f"{name} {n:,}" for name, n in got))
    if not over:
        return 0
    print(f"rolesize: 線 {LINE:,} 字を超えた（フックの上限 {chat.CONTEXT_LIMIT:,} 字から余裕 {MARGIN} 字を引いた物。上限を超えると、会話には頭の "
          f"{chat.CONTEXT_PREVIEW:,} 字しか入らず、後ろの手順が落ちる）。{LABEL} の役の本文（instructions）・共通の本文（shared_instructions）・"
          "受け持ちの説明（[[skills]] の description）のどれかを縮める:\n" + "\n".join(f"- {name}: {n:,} 字（{n - LINE:,} 字の超過）" for name, n in over))
    return 1


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
