"""待ち受けのフック（wake_hook.py）が、待つと決めた会話で知らせを待つ段: 起動の直後に今入っている版へ替わる（newer_self・hop）・知らせを待つ
（_Waiter。wake.watch）・会話を再開させる字を整える（WithRole）。待つかを決める plan と、人の文で印を外す・止める口は wake_hook.py に在る。

wake_hook.py から分けた（タスク a54539）。待たない会話（部署でない場所の会話と、人の文の始まり）が、待つための部品を読まずに終わるため。待つ
会話は裏で何時間も動くので、この段が直に使う部品は頭でまとめて読む（判定の先の部品には、使うときに読む物も在る）。
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import signal
import sys
import tempfile
import time
import typing

import deptattrs
import gitx
import installed
from kit import filex
from kit.outcome import Refused
import placeattrs
import role_hook
import roleseat
import talkpause
import taskmarks
import wake_check
import wake_handoff
import wake_room
import wake_warm
import wakemark
import wakenames
import wakestate
from nodes import deliver, provision, role, wake

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from porttypes import Payload
    from taskcore.viewtypes import LogRow
    from waketypes import Verdict, WakeOut, WakePlan

    Jump = Callable[[str, Sequence[str], Payload, str | None], int | None]   # (替わる先, 引数, フックの入力, 印) → 終了の値（hop）

ENTRY = str(pathlib.Path(__file__).resolve().with_name("wake_hook.py"))   # この待ち受けを起動した入口（今入っている版の同じ入口へ替わる）


def keep_job(got: WakePlan, attrs_of: deptattrs.Reader = placeattrs.read) -> None:
    """部署の属性 company.job（落ちた部署を attach で戻すときと、/clear を打つ窓を確かめるときの短い id）を、この会話の裏の処理の
    短い id に合わせる。裏の会話を起動し直すと短い id が替わり、古い id のままだと窓を自分の物と確かめられずに順番待ちを渡さなかった
    （2026-10-17 の割り振り。属性は a5b0bc07、窓は 8c4a1102 に attach していた）。書けなくても待ち受けは続ける。"""
    try:
        if got.get("job") and attrs_of(got["cwd"]).job != got["job"]:
            provision.mark(got["cwd"], got["root"], {"job": got["job"]}, gitx)
    except (gitx.GitError, OSError):  # noqa: S110 印を書けなくても続ける（次の回に書き直す）
        pass


def woken(got: WakePlan, attrs_of: deptattrs.Reader = placeattrs.read) -> None:
    """待ち受けが会話を再開させる（結果報告・足しの知らせか、順番待ちのタスクを渡す）ときに、new の部署（役が fresh）なら、空にした印
    （company.cleared）を外す。起動されたターンの文脈が会話に残るので、そのターンの終わりに待ち受けがまた空にする（must_clear）。今までは、
    タスクを受けていないターン（社長室の結果報告で起動された業務改革など）の後も印が残り、次のタスクが前のターンの文脈のまま渡った
    （my_notes のタスク f4ca34 で見つかった。6a9337）。人が窓に打ったターンでは外さない（持ち主と話している途中の会話を空にしない）。"""
    attrs = attrs_of(got["cwd"])
    if attrs.fresh == role.FRESH and attrs.cleared:
        provision.mark(got["cwd"], got["root"], {"cleared": None}, gitx)


def mend(got: WakePlan) -> None:
    """受けているタスクの属性を、ログに合わせる（taskmarks.Receiver.rebuild）。行を書いた後に落ちた処理の続きで、合っていれば何もしない。書けなくても待ち受けは
    続ける（次の回がまた合わせる）。"""
    here = wake_handoff.receiver(got)
    try:
        with here.lock():
            marks = here.rebuild()
    except (gitx.GitError, OSError) as e:
        filex.warn(f"注記: 受けているタスクの属性をログに合わせられない（{type(e).__name__}: {e}）")
        return
    if marks:
        filex.warn(f"注記: 受けているタスクの属性がログより遅れていたので合わせた（{taskmarks.told(marks)}）")


def newer_self(script: str = ENTRY, look: Callable[[str, Mapping[str, str]], str | Refused | None] = installed.look, posix: bool = os.name != "nt") -> str | None:
    """今入っている版の wake_hook.py が、この待ち受けの版と別の置き場に在れば、そのパス（無い・この版なら None）。
    /reload-plugins は裏で待っている待ち受けを止めないので（nodes/refresh.py）、プラグインを更新する前に立った待ち受けは、何時間も前の版のまま
    タスクを渡しうる（2026-10-21 に my_notes の調べものへ、0.103.1 で足した作業場を進める直しの無い前の版が、入ってから 9 時間半後に渡した。
    my_notes のタスク 35aa1b）。環境の乗り換えた先の印（installed.HOPPED）は見ない（dispatch.py の乗り換えた先が起動した会話にも継がれている）。
    Windows では替わらない（os.execv が呼んだ側に先に戻るので子として起動するしかなく、子の親が会話の処理でなくなり、会話が終わっても
    子が残って生きた待ち受けに見え続ける）。"""
    if not posix:
        return None
    there = look(script, {})
    if isinstance(there, Refused):
        filex.warn(f"注記: 今入っている版の待ち受けを探せないので、この版のまま待つ（{there.why}）")
        return None
    return there


def hop(there: str, argv: Sequence[str], payload: Payload, token: str | None, execv: Callable[[str, list[str], dict[str, str]], int | None] = os.execve) -> int | None:
    """今入っている版の待ち受け there に、同じ引数とフックの入力で替わる（POSIX だけ。newer_self）。exec で同じ処理のまま替わるので、
    処理の番号・親の会話の処理・Claude Code が読む標準エラーと終了の値がそのまま続く。フックの入力は読み終えているので、書いた一時の
    ファイルを標準入力に付け直す。token（この待ち受けの印）を環境の wakenames.HANDED_OVER で渡し、替わった先は印がまだそれなら続ける（替わる間に
    人の文で止められていれば〔--pause〕終わる。main）。token が None なら（起動の直後に替わる。main）印を渡さず、替わった先は
    フックの入力を自分の物として初めから扱う。exec できなければ OSError を投げる（呼んだ側がこの版のまま待ち直す）。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        os.lseek(f.fileno(), 0, os.SEEK_SET)
        os.dup2(f.fileno(), 0)
    sys.stdout.flush()
    sys.stderr.flush()
    env = {k: v for k, v in os.environ.items() if k != wakenames.HANDED_OVER}
    return execv(sys.executable, [sys.executable, there, *argv], {**env, wakenames.HANDED_OVER: token} if token else env)


class WithRole:
    """会話を再開させる字（err に書く物）の頭に、その会話の役の文が替わっていれば今の文を足す（role_hook.changed）。"""

    def __init__(self, err: WakeOut, payload: Payload, changed: Callable[[Payload], str | None] = role_hook.changed, woke: Callable[[], object] = lambda: None) -> None:
        self.err, self.payload, self.changed, self.done, self.woke = err, payload, changed, False, woke

    def write(self, text: str) -> None:
        if not self.done:
            self.done = True
            try:
                self.woke()
            except Exception:  # noqa: S110 印を外せなくても、知らせは届ける
                pass
            try:
                note = self.changed(self.payload)
            except Exception:  # 役の文を読めなくても、知らせは届ける
                note = None
            text = f"{note}\n\n{text}" if note else text
        self.err.write(text)

    def flush(self) -> None:
        self.err.flush()


def _release_on_signal(got: WakePlan, token: str) -> None:
    """TERM・HUP・INT を受けたら、待ち受けの印（token）を消して終わる。会話が終わる（claude stop）・フックの持ち時間が尽きると
    Claude Code が TERM を送る。印を消して、送る側をすぐ予備へ回す。"""
    def stop(*_: object) -> None:
        wakemark.release(got["inbox"], got["place"], token)
        sys.exit(0)
    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)


def _idle_for(turn: wakestate.Turn, handed: str | None, err: WakeOut) -> Callable[[], str | None] | None:
    """知らせの無いまま待つ間に呼ぶ口（wake.watch の idle）。遅れた差し戻し（late_for）・持ち主との話の途切れ（talkpause.pause_for）・一時の置き場の大きさの知らせ
    （wake_room.room_for）・keepalive（warm_for）の順に見て、初めに返った字を渡す。どれも決められなければ None にして、タスクと結果報告の知らせは待つ。"""
    try:
        warm = wake_warm.warm_for(turn, again=bool(handed))
    except Exception as e:  # keepalive を決められなくても、タスクと結果報告の知らせは待つ
        filex.warn(f"注記: keepalive を送るかを決められないので送らない（{type(e).__name__}: {e}）", err)
        warm = None
    try:
        late = wake_warm.late_for(turn, again=bool(handed))
    except Exception as e:  # 遅れた差し戻しを決められなくても、タスクと結果報告の知らせは待つ
        filex.warn(f"注記: 待ち行列に残った知らせで会話が再開しないときの差し戻しを決められない（{type(e).__name__}: {e}）", err)
        late = None
    try:
        pause = talkpause.pause_for(turn)
    except Exception as e:  # 話の途切れを決められなくても、タスクと結果報告の知らせは待つ
        filex.warn(f"注記: 持ち主との話が途切れたかを決められないので知らせない（{type(e).__name__}: {e}）", err)
        pause = None
    looks = [x for x in (late, pause, wake_room.room_for(turn.got), warm) if x]
    return (lambda: next(filter(None, (look() for look in looks)), None)) if looks else None


@dataclasses.dataclass(frozen=True)
class Hopper:
    """今入っている版の待ち受けへ替わる口: newer は替わる先を探す口（newer_self）、jump は替わる口（hop）、now は替わったことのログの行に書く時刻。"""

    newer: Callable[[], str | None] = newer_self
    jump: Jump = hop
    now: Callable[[], float] = time.time


class _Waiter:
    """main の待つ段。checker の check の前に今入っている版を見て（look）、別の版が在ればそこへ替わる（jump_to）。
    there は替わる先（[] はまだ見つけていない。末が None なら替われなかった）。"""

    def __init__(self, turn: wakestate.Turn, argv: Sequence[str], err: WakeOut, hopper: Hopper, handed: str | None) -> None:
        self.turn, self.got, self.payload, self.argv, self.err, self.hopper = turn, turn.got, turn.payload, argv, err, hopper
        self.inner = wake_check.checker(turn)
        self.there: list[str | None] = []
        self.early = [] if handed else [True]   # 起動の直後に今の版を見た（読み始めの check では見直さない）

    def look(self) -> str | None:
        try:
            return self.hopper.newer()
        except (OSError, ValueError, TypeError, AttributeError) as e:   # 控えの形が思っていたのと違う。この版のまま待つ
            filex.warn(f"注記: 今入っている版の待ち受けを探せないので、この版のまま待つ（{type(e).__name__}: {e}）", self.err)
            return None

    def jump_to(self, to: str, token: str | None) -> int | None:
        # 替わる。替われなければ、この版のまま待ち直す（待ち受けが居なくなると、次のターンの終わりまで順番待ちを渡す者が居ない）
        got, err, now = self.got, self.err, self.hopper.now
        row: LogRow = {"kind": "hopped", "at": now(), "place": got["cwd"], "session": got["session"],
               "from": str(pathlib.Path(__file__).resolve().parent.parent), "to": str(pathlib.Path(to).parent.parent)}
        try:
            deliver.log(got["inbox"], row)   # exec の後には書けないので先に書く
        except OSError as e:  # ログに書けなくても替わる
            filex.warn(f"注記: 待ち受けを今の版に替えたことをログに書けない（{e}）", err)
        try:
            return self.hopper.jump(to, self.argv, self.payload, token)
        except OSError as e:
            filex.warn(f"注記: 今入っている版の待ち受け {to} に替われないので、この版のまま待つ（{e}）", err)
            self.there.append(None)
            try:
                deliver.log(got["inbox"], {**row, "at": now(), "status": "failed", "detail": str(e)})
            except OSError as e2:
                filex.warn(f"注記: 替われなかったことをログに書けない（{e2}）", err)
            return None

    def check(self) -> Verdict | None:
        # タスクを渡すか空にする前に、今入っている版に替わる（替わった先の待ち受けが、同じ順番待ちとログの読んだ所から続ける）
        found = self.there == [] and not (self.early and self.early.pop()) and self.look()
        if found:
            self.there.append(found)
            return "end", None
        return self.inner()

    def _jump_early(self) -> int | None:
        """起動の直後に今の版へ替わったなら、替わった先の終了の値。替わらなければ None。"""
        # 前の版で立った待ち受けは、keepalive と compact を聞く前に今の版へ替わる。替わった先はフックの入力を初めから扱う（印を渡さない）。
        # 聞いてから替わると、替わった先が keepalive を聞き直し（2026-10-24 の判断の記録で、10 秒以内の同じ聞き直し 98 組の全部が替わった
        # 行と重なった。my_notes のタスク b527a1）、ターンの終わりの compact の判断は前の版の Warm ごと捨てられていた
        if not self.early:
            return None
        to = self.look()
        return self.jump_to(to, None) if to else None

    def wait(self, handed: str | None) -> int:
        """起動の直後に今の版を見て替わり、替わらなければ知らせを待つ（wake.watch）。check が替わる先を見つけたら、印がまだこの待ち受けの
        物なら替わる。終了の値を返す。"""
        got, payload, there = self.got, self.payload, self.there
        code = self._jump_early()
        if code is not None:
            return code
        seat = wakemark.Seat(got["inbox"], got["place"], got["names"], got["session"], got["owner"], got.get("since"))
        asks = wake.Asks(self.check, lambda: not wake_handoff.unready(payload, got["job"], bare=bool(got.get("bare"))),
                         _idle_for(self.turn, handed, self.err))
        while True:
            token = wakemark.new_token()
            _release_on_signal(got, token)
            code = wake.watch(seat, token, WithRole(self.err, payload, woke=lambda: woken(got)), asks)
            to = there[-1] if there else None
            if code or to is None:   # 替わる先が無いか、前に替われなかった
                return code
            if (wakemark.read_mark(got["inbox"], got["place"]) or {}).get("token") != token:
                return 0   # check の後に、人の文で止められた（--pause）か、新しい待ち受けに替わった
            code = self.jump_to(to, token)
            if code is not None:
                return code


def _adopt_here(got: WakePlan, payload: Payload, env: Mapping[str, str]) -> bool:
    """席を取った会話（roleseat.renews）の印を、今の会話に付け替える（roleseat.seat_marks）。付け替えられなければ False。"""
    try:
        attrs = placeattrs.read(got["cwd"])
        provision.mark(got["cwd"], got["root"], roleseat.seat_marks(payload, attrs, env), gitx)
    except (gitx.GitError, OSError):
        return False
    return True


def wait(got: WakePlan, payload: Payload, argv: Sequence[str], err: WakeOut, hopper: Hopper, env: Mapping[str, str], handed: str | None) -> int:
    """plan の got で待ち、終了の値を返す（2 は会話を再開させる字を err に出した）。handed は、前の版の待ち受けから替わったときの、その印の token。"""
    if handed and (wakemark.read_mark(got["inbox"], got["place"]) or {}).get("token") != handed:
        return 0   # 替わる間に、人の文で止められた（--pause）か、新しい待ち受けに替わった
    if got["adopt"] and not _adopt_here(got, payload, env):
        return 0
    keep_job(got)
    mend(got)
    return _Waiter(wakestate.Turn(got, payload), argv, err, hopper, handed).wait(handed)
