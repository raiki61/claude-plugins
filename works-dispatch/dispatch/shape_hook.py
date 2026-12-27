#!/usr/bin/env python3
"""Stop のフック（裏で走る）: 会社の形が、前に表示を揃えた時から替わっていたら、その会社の部署と本社の属性と herdr の表示を
揃え直す（--sync と同じ中身を、その会社の分だけ。shapes.sync_companies）。

会社の形（.claude/company.toml）の役の名前・fresh・会社の名前を替えても、herdr の表示（ペインの表示名・札・作業場の名前）は、
誰かが手で --sync を打つまで古いまま残った（my_notes で役の名前を 窓口 → 段取り に替えたとき。2026-10-17）。会社の形は origin の
既定のブランチから読む（tree.read_info）ので、替わるのはメインブランチに入った物がローカルの origin のブランチに来た時（--land や本社の push の後、部署の
git fetch の後）。そのターンを終えた会話のこのフックが、どの道でメインブランチに入ったかに関わらず替わったことに気づく。

替わったかは、読んだ会社の形の中身の digest を、代表の clone の .git/company/shape-synced に控えた物と比べて決める。違えば揃え直し、
全部付け終えたら控えを書く（付けられなかった物があれば書かず、次のターンの終わりにもう一度揃える）。同じなら何もしない（会社の形を
読む git の 1 回だけ）。会社の形の無いリポジトリと git でない場所では何もしない。何度走っても同じ結果になる（--sync と同じ）。
裏で走るのでターンの終わりを待たせない。誤りは stderr に 1 行出し、会話は止めない。
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import py311  # noqa: E402,F401 読むだけで版を確かめる
    from kit import filex  # noqa: E402
    import gitx  # noqa: E402
    import placeattrs  # noqa: E402
except (ImportError, SyntaxError) as _e:
    print(f"works-dispatch: 会社の形の替わりを herdr に揃えるフックを動かせない（Python 3.11 以上が要る: {_e}）", file=sys.stderr)
    sys.exit(0)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from porttypes import Payload

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def mark_path(common: str) -> str:
    """前に表示を揃えた会社の形の digest の控え。"""
    return os.path.join(common, "company", "shape-synced")


def _sync(config_path: str | None, root: str) -> tuple[list[str], int]:
    import shapes   # 替わったときだけ読む（会社を読む部品と外への口の束を読むので重い）
    import wiring
    return shapes.sync_companies(config_path, wiring.Ports(), only=root)


def run(payload: Payload, env: Mapping[str, str] = os.environ, sync: Callable[[str | None, str], tuple[list[str], int]] = _sync) -> tuple[bool, list[str]]:
    """替わっていれば揃え直す。(揃え直したか, 出す行の並び)。"""
    cwd = payload.get("cwd") or os.getcwd()
    common = gitx.common_dir(cwd)
    if not common:
        return False, []
    import config
    from nodes import tree
    root = gitx.root_of(common)
    config_path = placeattrs.read(cwd).config
    info = tree.read_info(root, config.folder_of(config_path, env), gitx)
    text = info.get("text")
    if not text:
        return False, []
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    mark = mark_path(common)
    try:
        with open(mark, encoding="utf-8") as f:
            if f.read().strip() == digest:
                return False, []
    except OSError:  # noqa: S110 印が読めなければ、まだ見ていないとみる
        pass
    lines, rc = sync(config_path, root)
    if rc != 0:
        return True, lines
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        f.write(digest)
    return True, []


def main(stdin: typing.IO[str] = sys.stdin, env: Mapping[str, str] = os.environ) -> int:
    payload = typing.cast("Payload", filex.stream_dict(stdin) or {})   # フックの入力の表
    try:
        _, lines = run(payload, env)
    except Exception as e:  # フックの誤りで会話を止めない
        lines = [str(e)]
    if lines:
        from ports import term
        print(f"works-dispatch: 会社の形の替わりを {term.NAME} に揃え切れなかった（次のターンの終わりにもう一度揃える。手でなら --sync）: "
              + " / ".join(lines), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
