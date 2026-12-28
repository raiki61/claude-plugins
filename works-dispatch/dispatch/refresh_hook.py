#!/usr/bin/env python3
"""Stop のフック（裏で走る）: 部署と窓口の会話が、読み込んだ後に更新されたプラグインのまま動いていたら、ターンの終わりの手の空いた
時に、自分の窓に /reload-plugins を打って新しい版へ替える（仕組みは nodes/refresh.py）。

プラグインを配った後も、起きている会話は前の版のスキルとフックのまま動き続けた（2026-10-17 の朝、持ち主が段取りの窓で手で
/reload-plugins を 2 回打った）。配るツール（リポジトリの scripts/spread-plugins.py）は配った時に手の空いた会話にだけ打ち、ターンの途中の
会話と入力フィールドに字が在る会話は飛ばす。飛ばした会話は、このフックがそのターンの終わりに替える。どの会社の会話でも、どの道でプラグインが
更新されても（配るツール・手の claude plugin update・Claude Code の自動の更新）同じに効く。

部署か窓口（その場所の git の設定に company.role が在る）でなければ、すぐ 0 で終わる。窓口（代表の clone）では、--desk が書いた
会話の処理（company.pid）の会話だけを見る（代表の clone には持ち主のほかの会話も居る）。窓は、待ち受けのフックが /clear を打つ窓と
同じ決め方（windows.talk_window。場所が同じペインのうち、窓の前のプロセスにこの会話が居ると確かめた物）で 1 つに決め、決まらなければ（herdr の
外の会話など）何もしない。環境変数 HERDR_PANE_ID は使わない（裏の会話〔claude --bg〕は前もって起動した控えの処理で動き、その値が
別のペインを指していた。2026-10-17 に見た）。打つ前に打った字を属性 company.typed に控え（keys.type_command）、打ったら属性 company.reloaded に処理の番号と時刻を控え、同じ更新で打ち直さない。
裏で走るのでターンの終わりを待たせない。誤りは stderr に 1 行出し、会話は止めない。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
import time
import typing
import deptattrs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import py311  # noqa: E402,F401 読むだけで版を確かめる
    from kit import filex  # noqa: E402
    from ports import chat, chat_proc  # noqa: E402
    import gitx  # noqa: E402
    import placeattrs  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # 裏で走るので、古い Python でも会話を止めない。知らせは止まる前のフック（orders.py stop）が会話ごとに 1 回出す
    sys.exit(0)

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from depttypes import ReloadEnd
    from collections.abc import Callable, Mapping
    from nodes import keys
    from porttypes import Payload, Term

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

PLUGIN_ROOT = str(pathlib.Path(__file__).resolve().parent.parent)


@dataclasses.dataclass(frozen=True)
class Running:
    """動いている会話と、それが読み込んだプラグイン。host は会話の処理の (番号, 起きた時刻) を返す口、same は番号の処理がこの会話の物かを見る口、
    plugin_root は読み込んだこの版の置き場。どれも、読み込んだ後に更新されたか（refresh.stale）を決める元。"""

    host: Callable[[], tuple[int | None, float | None]] = chat_proc.host
    same: Callable[[int | str | None], bool] = chat_proc.in_process
    plugin_root: str = PLUGIN_ROOT


def _type_and_note(pane: PaneId, h: Term, cwd: str, common: str, sid: SessionId | None) -> Callable[[str], object]:
    """窓 pane に字を打つ口（refresh.reload_when_free の type_in）。keys.type_command で、打つ前に打った字と会話 sid の控えを
    属性 company.typed に書く（送られずに残った字を、wakenames.own_typed が人の打ちかけと見分ける）。"""
    from nodes import keys, provision
    import wakenames

    def record(text: str) -> None:
        provision.mark(cwd, gitx.root_of(common), {wakenames.TYPED: wakenames.typed_mark(sid, text)}, gitx)
    return lambda text: keys.type_command(pane, h, text, record)


def _jobs(payload: Payload, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[str | None, ...]:
    """この会話の裏の処理の短い id になりうる物（窓の前で attach している claude を、この会話の物と見分ける）。"""
    return attrs.job, chat.job_of(env), chat.attach_id(None, payload.get("session_id"))


def _common_if_reloadable(payload: Payload, cwd: str, attrs: deptattrs.Attrs, same: Callable[[str | None], bool]) -> str | None:
    """読み直しを打ちうる会話の場所なら、git の共通の置き場。打たない場所か会話なら None。"""
    if not attrs.role or not placeattrs.own_talk(attrs, payload):
        return None   # 部署でない場所か、場所の属性の会話でない会話（入れ子の claude -p が部署の窓に読み直しを打たない）
    from nodes import provision
    common, place = gitx.common_dir(cwd), gitx.git_dir(cwd)
    if not common or not place or provision.desk_seat(place, common, attrs) and not same(attrs.pid):
        return None   # git の外か、窓口の席（本社か、本社の属性が写った作業場）の、窓口でない会話
    return common


def run(payload: Payload, env: Mapping[str, str] = os.environ, running: Running = Running(), hands: keys.Hands | None = None, now: Callable[[], float] = time.time) -> ReloadEnd | None:
    """古ければ替える。結末の語（refresh.reload_when_free の物）か、見るまでもなければ None。
    打ち先の窓は、/clear と同じく、窓の前のプロセスにこの会話が居ると確かめた窓だけ（会話の印と場所だけでは、前に居た会話や別の
    部署の会話の窓に打ちうる。c52730 の 5）。会話の処理の番号か、この会話の裏の処理へ attach した claude で確かめる。"""
    cwd = payload.get("cwd") or os.getcwd()
    attrs = placeattrs.read(cwd)
    common = _common_if_reloadable(payload, cwd, attrs, running.same)
    if not common:
        return None
    from nodes import keys, provision, refresh   # 部署の会話だけが使う
    path = refresh.installed_file(running.plugin_root)   # 読み込んだこの版の置き場の、入れた物の控え
    if not path:
        return None
    pid, started = running.host()
    if not refresh.stale(refresh.newest_update(path, cwd), started, refresh.reloaded_at(attrs.value(refresh.ATTR), pid)):
        return None
    import windows   # 替えるときだけ、窓を探す
    hands = (hands or keys.Hands()).paced(1)
    h = hands.h
    assert hands.pause is not None   # paced が埋める
    try:
        pane = windows.talk_window(cwd, h, [pid], _jobs(payload, attrs, env))
    except h.Error:
        return "unseen"
    if not pane:
        return None
    type_in = _type_and_note(pane, h, cwd, common, payload.get("session_id") or attrs.session)
    status = refresh.reload_when_free(pane, h, hands.pause, type_in, lambda: refresh.clearing(placeattrs.read(cwd)))
    if status == "sent":
        provision.mark(cwd, gitx.root_of(common), {refresh.ATTR: refresh.mark_value(pid, now())}, gitx)
    return status


def main(stdin: typing.IO[str] = sys.stdin, env: Mapping[str, str] = os.environ) -> int:
    payload = typing.cast("Payload", filex.stream_dict(stdin) or {})   # フックの入力の表
    try:
        why = "failed" if run(payload, env) == "failed" else None
    except Exception as e:  # フックの誤りで会話を止めない
        why = str(e)
    if why is not None:
        from nodes import refresh
        print(f"works-dispatch: 古い版のプラグインのまま動いている会話を替えられなかった（{why}。次のターンの終わりにもう一度見る。"
              f"手でなら {refresh.RELOAD}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
