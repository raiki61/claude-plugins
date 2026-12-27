#!/usr/bin/env python3
"""入口の --land-order（メインブランチへ入れる列の順を、判断役が見て決める）。dispatch.py の一部で、landing.py と同じ入口の層に置く。

列（会社の形の [land] の queue。nodes/landqueue.py）は、ふだんは申し出た順に 1 本ずつ通す。判断役（タスクを配る会話。段取りなど）は
- 名前を渡さずに打つと、待っている札を今の入れる順に出す。--land の札には、部署の名前・ブランチ・待った分・変えたファイルの数・
  ほかの待ちと重なるファイルを添える（順の決め手。docs/land.md の「入れる順を決める」）。
- 部署の名前かブランチを並べて打つと、その順を置き場の order に書く。書いた部署が前に出て、残りはその後に申し出た順で通る。
  今ゲートを回している 1 本は止めない（次から効く）。
- `-` だけを渡すと order を消し、申し出た順に戻す。
判断役が何もしなければ、列は今までどおり申し出た順に通る。
"""

from __future__ import annotations

import dataclasses
import os
import time
import typing

import config
from kit import filex
import gitx
from nodes import batch, land, landqueue, tree

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from gittypes import Git
    from wiring import Ports

    Files = set[str] | typing.Literal["no-branch"] | None   # 札のブランチが変えたファイル（_changed_files）

SHOWN = 5   # 重なるファイルを名前で出す数
NO_QUEUE = "会社の形の [land] に queue が無い"


@dataclasses.dataclass(frozen=True)
class Line:
    """会社の形が決める、メインブランチへ入れる列。queue は列の置き場、main は入れ先のメインブランチ（会社の形に書いていなければ None）、limit は束の
    上限（[land] batch）。会社の形の [land] を書き換えたときに一緒に替わる。"""

    queue: str
    main: str | None
    limit: int = 1


def place(repo: config.Repo, ports: Ports, config_path: str | None) -> tuple[str | None, str | None]:
    """(列の置き場, 会社の形に書いたメインブランチ〔無ければ None〕) か、読めなければ (None, 訳)。--queue-run（queuerun.py）も同じ置き場を使う。"""
    got, why = _rules(repo, ports, config_path)
    return (None, why) if got is None else (got.queue, got.main)


def _rules(repo: config.Repo, ports: Ports, config_path: str | None) -> tuple[Line, None] | tuple[None, str]:
    """(列〔Line〕, None) か、読めなければ (None, 訳)。"""
    g = ports.git
    info = tree.read_info(repo.source, config.folder_of(config_path, os.environ),
                          committed=lambda root: tree.committed_info(root, g))
    rules = land.read_rules(info.get("path"), None, info.get("text"))
    if rules["problems"]:
        return None, "取り込みの決まりが読めない: " + " / ".join(rules["problems"])
    if not rules["queue"]:
        return None, NO_QUEUE
    common = g.common_dir(repo.source)
    assert common is not None   # 代表の clone なので git の場所
    return Line(os.path.join(common, rules["queue"]), rules["main"], rules["batch"]), None


def write(queue: str, names: Sequence[str]) -> None:
    """入れる順 names を order に書く（途中で読まれても半端な中身を見せないよう、置き換えで書く）。names が空なら消す。"""
    path = os.path.join(queue, landqueue.ORDER)
    if not names:
        if os.path.exists(path):
            os.remove(path)
        return
    filex.replace(path, "# 判断役が --land-order で書いた入れる順（上から先に入る）\n" + "".join(n + "\n" for n in names))


def rows(line: Line, source: str, g: Git, now: float | None = None) -> list[str]:
    """待っている札ごとの行の並び（今の入れる順）。line は列（Line。main は決まった物）で、束の上限が 2 以上なら次の束に入る見込みの札に印を添える。"""
    now = time.time() if now is None else now
    queue = line.queue
    names = landqueue.alive(queue) if os.path.isdir(queue) else []
    nxt = batch.upcoming([(n, landqueue.who(queue, n)) for n in names[1:]], line.limit, landqueue.suspects(queue)) if line.limit > 1 else []
    seen: dict[str, tuple[tuple[str, str] | None, Files]] = {}
    for n in names:
        w = landqueue.who(queue, n)
        seen[n] = (w, _changed_files(g, source, line.main, w))
    out = []
    for i, n in enumerate(names, 1):
        w, files = seen[n]
        head = f"{i}. " + (f"部署 {w[0] or '-'}（ブランチ {w[1] or '-'}）" if w else "名乗りの無い札（my_notes の collect など、--land でない処理）")
        waited = _waited_minutes(n, now)
        bits = [f"待って {waited} 分" if waited is not None else "待った分は読めない"]
        if w:
            bits += _file_bits(n, files, seen)
        if n in nxt:
            bits.append("次の束の束ね役（見込み）" if n == nxt[0] else "次の束に乗る見込み")
        out.append(head + ": " + "、".join(bits))
    return out


def _changed_files(g: Git, source: str, main: str | None, w: tuple[str, str] | None) -> Files:
    """名乗り w のブランチが origin/main から変えたファイルの集合。名乗りにブランチが無ければ "no-branch"、読めなければ None。"""
    if not (w and w[1]):
        return "no-branch"
    try:
        return set(g.forked_paths(source, f"origin/{main}", w[1]))
    except gitx.GitError:
        return None


def _waited_minutes(n: str, now: float) -> int | None:
    """札 n が列で待った分。札の名前から読めなければ None。"""
    try:
        return int((now - int(n[:20]) / 1e9) // 60)
    except ValueError:
        return None


def _file_bits(n: str, files: Files, seen: Mapping[str, tuple[tuple[str, str] | None, Files]]) -> list[str]:
    """札 n の変えたファイルの注記（読めない・件数・ほかの待ちとの重なり）。"""
    if files == "no-branch":
        return ["名乗りにブランチが無い（変えたファイルを読めない）"]
    if files is None:
        return ["変えたファイルを読めない"]
    others = [f for m, (v, f) in seen.items() if m != n and isinstance(f, set)]
    shared = sorted(set().union(*others) & files) if files else []
    bits = [f"変えたファイル {len(files)} 件"]
    if shared:
        bits.append(f"ほかの待ちと重なる {len(shared)} 件（{', '.join(shared[:SHOWN])}{' ほか' if len(shared) > SHOWN else ''}）")
    return bits


def main(repo: config.Repo, names: list[str], ports: Ports, config_path: str | None = None) -> int:
    """--land-order [部署 ...]。名前が無ければ列を出し、有れば入れる順を書き、`-` だけなら消す。"""
    if "-" in names and names != ["-"]:
        print("止めた: - は指定を消すときに 1 つだけ渡す（ほかの名前と混ぜない）")
        return 2
    try:
        return _main(repo, names, ports, config_path)
    except (OSError, gitx.GitError) as e:
        print(f"止めた: 列を読めないか書けない（{e}）")
        return 1


def _main(repo: config.Repo, names: list[str], ports: Ports, config_path: str | None) -> int:
    line, why = _rules(repo, ports, config_path)
    if line is None:
        print(f"止めた: {why}" + ("（列が無いので、入れる順は打った順に決まる）" if why == NO_QUEUE else ""))
        return 1
    line = dataclasses.replace(line, main=line.main or ports.default_branch(repo))
    queue = line.queue
    if names:
        write(queue, [] if names == ["-"] else names)
        print("入れる順を消した（申し出た順に戻した）" if names == ["-"] else f"入れる順を書いた: {' → '.join(names)}（書いていない札はその後に申し出た順）")
    want = landqueue.order(queue)
    listed = rows(line, repo.source, ports.git)
    print(f"列 {queue}: 待っているのは {len(listed)} 本（上から入る順）。入れる順の指定: {' → '.join(want) if want else '無し（申し出た順）'}")
    for row in listed:
        print(row)
    if not names:
        print("入れる順を決める: --land-order <部署> [<部署> ...]（書いた順に先に入る）。消す: --land-order -。決め手は works-dispatch の docs/land.md の「入れる順を決める」")
        if line.limit > 1:
            print(f"束: 先頭の --land が後ろに待つ札を {line.limit} 本まで束ねて 1 回のゲートで入れる。「次の束」の印は名乗りと疑いの印だけで見積もった物で、"
                  "部署の場所・未コミットの変更・ぶつかりで束はもっと手前で閉じうる")
    return 0
