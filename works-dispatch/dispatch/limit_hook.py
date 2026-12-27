#!/usr/bin/env python3
"""StopFailure のフック: always の部署の会話が使用上限で止まったら、ほかのアカウントで起動し直す（37f8b1）。

Claude Code は、API の誤りでターンが終わると Stop の代わりに StopFailure を走らせ、誤りの種類を error に渡す（使用上限は rate_limit）。
使用上限のほかの誤りでも、会話のアカウントが使える時間帯（設定の hours）の外か終わる手前なら、同じに移す（時間帯の外の要求を
提供元がどの誤りで断るかは決まっていないので、誤りの種類で絞らない。matcher は空で、誤りの種類はここで見る）。
会話の場所が always の部署（属性 company.lifecycle が persistent）か、本社の窓口（--desk。属性の会話 company.session がこの会話）なら、
dispatch.py --move <会社>/<名前> --if-limited を、この会話から切り離して（POSIX は nodes/wake.py の detached の殻で、親を init に替えて）裏で走らせる（--move はこの会話を止めてから起動し直すので、
この会話の子として待たない）。畳む部署（作業・until-idle の受け持ち）は、結果報告していないタスクを受けている間だけ移す（タスクの途中で
枠が尽きうる。手の空いた畳む部署は区切りで畳まれ、次のタスクは空いたアカウントで立つ）。PR の部署（dispatch が開いた PR・issue の
部署。役 PR。role.is_pr）はタスクを受けないので、止まれば移す（2026-12-09 に役の無い前の PR の会話が週の上限で止まり、--say の
知らせを受けられなかった。タスク 957fdb）。上限に当たる前に移すのは待ち受け（wake_move.py）。
同じ場所で 10 分の間に 2 度は走らせない（上限の後の自動の続き〔autoContinueAtUsageLimit〕で、同じ誤りが続けて来ることがある）。
走らせた出力は受信箱の moves/ に limit-<会社と名前>-<秒>.log で残す（同じ置き場に会社の形の変わりで起動し直した --move の出力も
入るので、10 分の歯止めは limit- の付いた自分の物だけを見る）。何も出さず、0 で終わる（StopFailure はフックの出力を読まない）。
--move は、移さないときと移る先が無いときも、待って見直し、移すか同じ会話に続きの知らせをログで渡す（窓には打たない。movehold.py の --if-limited。待つ最短の
movehold.WAIT はこの AGAIN と同じにする: 続けたターンがまた断られたら、このフックがまた走る）。
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time
import typing
import deptattrs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from kit import py311  # noqa: E402,F401 読むだけで版を確かめる
    from kit import filex  # noqa: E402
    import gitx  # noqa: E402
    import placeattrs  # noqa: E402
except (ImportError, SyntaxError):
    sys.exit(0)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from porttypes import Payload

AGAIN = 600   # 同じ場所で続けて走らせない秒数
MOVES = "moves"   # 受信箱の下の、走らせた出力の置き場
LABEL = "limit-"   # このフックの出力の名前の頭（wake_hook.py の起動し直しの出力と分ける）


def closed(attrs: deptattrs.Attrs, now: Callable[[], float] = time.time, env: Mapping[str, str] = os.environ) -> bool:
    """会話のアカウント（属性 company.account）が、使える時間帯の外か終わる手前か。設定を読めなければ偽（使用上限の外の誤りでは移さない）。"""
    import config
    from nodes import accounts
    try:
        cfg = config.load(attrs.config, env, missing_ok=True)
    except (config.ConfigError, OSError, ValueError):
        return False   # 設定を読めなければ、時間帯で止まったとは言えない。移さない（使用上限の誤りは設定に依らず移す）
    acc = next((x for x in cfg.accounts if x.name == attrs.account), None)
    return bool(acc and acc.hours and accounts.shut(acc.hours, now(), cfg.hours_margin_minutes))


def _moves_for(payload: Payload, attrs: deptattrs.Attrs, here: str, common: str) -> bool:
    """この会話の誤りで部署を移すなら True。"""
    from nodes import provision, role
    head = provision.desk_seat(here, common, attrs)
    if head and attrs.session != payload.get("session_id"):
        return False   # 窓口の席（本社か、本社の属性が写った作業場）の、窓口でない会話
    if not placeattrs.own_talk(attrs, payload):
        return False   # 部署の作業場のほかの会話（部署の会話が起動した入れ子の claude -p など）の誤りで、部署を移さない
    if (not head and attrs.lifecycle != gitx.PERSISTENT and not role.is_pr(attrs)
            and not (attrs.ask and attrs.delivered != attrs.ask)):
        return False   # 畳む部署は、タスクを受けている間だけ移す（until-idle の受け持ちの部署は、タスクの途中で枠が尽きうる）
    return True


def plan(payload: Payload, attrs_of: deptattrs.Reader = placeattrs.read, closed_of: Callable[[deptattrs.Attrs], bool] = closed) -> tuple[list[str], str, str] | None:
    """走らせるコマンドの並びと、走らせる場所と出力の置き場の (argv, cwd, 出力のファイル)。移さないなら None。"""
    if not payload.get("error"):
        return None
    cwd = payload.get("cwd") or os.getcwd()
    attrs = attrs_of(cwd)
    name = attrs.name
    if not (attrs.role and name):
        return None
    if payload["error"] != "rate_limit" and not closed_of(attrs):
        return None   # 使用上限でも時間帯でもない誤り（混み合い・要求の誤りなど）は、アカウントを替えても直らない
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if not here or not common:
        return None
    if not _moves_for(payload, attrs, here, common):
        return None
    # 会社を添えて宛てる（ほかの会社に同じ名前の部署が在ると、名前だけの --move は止まる。wake_hook.py の起動し直しと同じ宛て方）
    import config
    import installed
    from nodes import tree
    from taskcore import logs
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(attrs.config, os.environ), gitx)
    target = f"{tree.company_name(root, info)}/{name}"
    argv = [sys.executable, installed.DISPATCH_PY, "--move", target, "--if-limited"] + (["--config", attrs.config] if attrs.config else [])
    out = os.path.join(logs.inbox_of(common), MOVES, f"{_label(target)}-{int(time.time())}.log")
    return argv, cwd, out


def _label(target: str) -> str:
    return LABEL + "".join(c for c in target if c.isalnum())


def _recent(out_dir: str, target: str, now: float) -> bool:
    prefix = _label(target) + "-"
    try:
        stamps = [int(n[len(prefix):-4]) for n in os.listdir(out_dir) if n.startswith(prefix) and n.endswith(".log")
                  and n[len(prefix):-4].isdigit()]
    except OSError:
        return False
    return any(now - t < AGAIN for t in stamps)


def main(stdin: typing.IO[str] = sys.stdin, spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen, now: Callable[[], float] = time.time) -> int:
    payload = typing.cast("Payload | None", filex.stream_dict(stdin))   # フックの入力の表
    got = None if payload is None else plan(payload)
    if not got:
        return 0
    argv, cwd, out = got
    out_dir = os.path.dirname(out)
    if _recent(out_dir, argv[3], int(now())):
        return 0
    os.makedirs(out_dir, exist_ok=True)
    if os.name != "nt" and spawn is subprocess.Popen:
        from nodes import wake
        # 会話から切り離す（--move はこの会話を止める。会話を止めると Claude Code はフックの子孫も止め、--move が何も書かずに消えた。
        # 2026-10-17 の点検・説明書の moves/ の出力が 0 バイト。nodes/wake.py の detached）
        open(out, "w", encoding="utf-8").close()
        spawn(wake.detached([argv[0], "-u", *argv[1:]], out, out[:-len(".log")] + ".done"), cwd=cwd, stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).wait()
        return 0
    with open(out, "w", encoding="utf-8") as f:
        spawn(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
