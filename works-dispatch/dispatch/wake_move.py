"""待ち受け（wake_hook.py）が、部署と窓口の会話をほかのアカウントへ移すかを決める部品（タスク 1abaa4）。決めるのは機械で、材料は
使用率の控えと会話の文脈の長さだけ（会話の AI には聞かない）。移す処理は --move --if-changed（moverestart）が、控えを取り直してから決め直す。

- judge: 使用率の控えを取り直さずに読み、accounts.early（移す腕と移る先の選び。立てる時の rank と同じ線）の答えを返す。設定の一覧に、今の
  アカウントのほかに移せる先（名指しのときだけ使うアカウントを除く）が無く、ほかのアカウントへの予約（company.move-to）も無ければ、控えも読まずに None
  （1 つのアカウントで使う人には、この仕組みの手間も行も出さない）。移さない訳はログに 1 度だけ残し、使えない予約は外す。
- note_unmoved・unmoved_since・unmoved_text: 予約した移しができなかった訳を、ログに残し、会話に知らせる（段は wake_check の _move）。予約は人の
  頼みなので、できなければ黙らない（2026-12-31 に、保留のタスクを持つ窓口の予約が、行も知らせも無いまま移らず、持ち主が気づくまで止まった。
  my_notes のタスク ef8fc5）。
- light: 今が移す費用の安い時か。タスクの区切り（受けたタスクを結果報告し終えたか、タスクが無い）か、文脈が compact の床
  （wakenames.COMPACT_FLOOR）より短い時。文脈が床より短ければ、この先 compact で短くなる見込みが無く、待つほど移す（新しい会話で
  文脈を作り直す）費用が増えるので今が安い。床以上なら近く compact で短くなるので、その後まで待つ。どちらも同じ単価のトークンの数の
  比べなので、額（rent-or-buy の値段の表）は要らない。

控えの古さ: 待ち受けは控えを取り直さない（ターンの終わりごとに API へ問い合わせない）。今のアカウントの控えは、そのアカウントの会話の
statusline が毎ターン書き（limits.py の record）、ほかのアカウントの控えは limits.py の probe が 60 分より古ければ取り直す。
控えが multi_account_lib の usage.TRUST_HOURS（3 時間）より古いアカウントは、使用率の分からない物（rank の known が偽）として、移す腕にも移る先にも
使わない。移す処理（--move --if-changed）は、全部のアカウントの控えを取り直してから、同じ accounts.early で決め直す。
"""

from __future__ import annotations

import os
import time
import typing

import config
import deptattrs
import gitx
import wakenames
from nodes import accounts, deliver, provision, wake
from ports import chat_talk
from vendor.multi_account_lib import usage
from wake_compact import context_of

if typing.TYPE_CHECKING:
    from accounttypes import MoveChoice
    from collections.abc import Callable, Mapping
    from porttypes import Payload
    from waketypes import WakePlan


def reserved(attrs: deptattrs.Attrs) -> bool:
    """ほかのアカウントへ移す予約（company.move-to が今のアカウントと違う）が在るか。今のアカウントのまま起動し直す印は数えない。"""
    return attrs.move_to not in (None, "", attrs.account)


def movable(cfg: config.Config, attrs: deptattrs.Attrs) -> bool:
    """設定の一覧に、今のアカウントのほかに移せる先（名指しのときだけ使うアカウントでない物）が在るか、ほかのアカウントへの予約
    （company.move-to が今のアカウントと違う）が在るか。今のアカウントのまま起動し直す印（follow_main が書く）は数えない（1 つのアカウントでも付く）。"""
    return reserved(attrs) or any(a.name != attrs.account and not a.named_only for a in cfg.accounts)


def boundary(attrs: deptattrs.Attrs) -> bool:
    """タスクの区切りか（受けたタスクを結果報告し終えたか、タスクが無い）。"""
    ask = attrs.ask
    return not ask or attrs.delivered == ask


def light(payload: Payload, attrs: deptattrs.Attrs, size_of: Callable[[str | None], int | None] = context_of) -> bool:
    """今が移す費用の安い時か（タスクの区切りか、文脈が compact の床より短い）。文脈の長さを読めなければ安くないと見る。"""
    if boundary(attrs):
        return True
    size = size_of(chat_talk.transcript(payload))
    return size is not None and size < wakenames.COMPACT_FLOOR


def judge(got: WakePlan, attrs: deptattrs.Attrs, light_now: bool, env: Mapping[str, str] = os.environ, now: Callable[[], float] = time.time) -> MoveChoice | None:
    """accounts.early の答え（light_now は light の答え）。移せる先が設定に無ければ None。設定を読めなければ例外のまま（呼び手が扱う）。
    移す先の無い・すぐ戻るなどで移さない訳は、ログに kind moved・status skipped で残す（同じアカウントの同じ種類の訳は、属性
    company.move-skipped で 1 度だけ。目安を下回れば外す）。予約が使えない（kind bad）ときは、訳を残して予約を外す（ターンの終わりのたびに
    同じ予約を試し直さない）。"""
    cfg = config.load(attrs.config, env, missing_ok=True)
    if not movable(cfg, attrs):
        return None
    metered = [x.name for x in cfg.accounts if x.limits]
    at = now()
    rows = accounts.rank(cfg.accounts, usage.read_usage(cfg.limits_dir, metered), cfg, at)
    got_ = accounts.early(rows, attrs.account, accounts.Line(cfg.early_percent, cfg.early_reset_hours, at, cfg.limit_percent, light_now),
                          attrs.move_to, attrs.move_kept)
    _note(got, attrs, got_, at)
    return got_


def _note(got: WakePlan, attrs: deptattrs.Attrs, got_: MoveChoice | None, at: float) -> None:
    """移さない訳をログに 1 度だけ残し、使えない予約を外す。"""
    if got_ and not got_["to"]:
        seen = f"{attrs.account}/{got_['kind']}"
        marks: dict[str, str | None] = {wakenames.MOVE_TO: None} if got_["kind"] == "bad" else {}
        if attrs.move_skipped != seen:
            deliver.log(got["inbox"], {"kind": "moved", "at": at, "name": attrs.name, "path": got["cwd"],
                                       "from": attrs.account, "to": None, "why": wakenames.EARLY, "status": "skipped",
                                       "detail": got_["why"]})
            marks[wakenames.MOVE_SKIPPED] = seen
        if marks:
            provision.mark(got["cwd"], got["root"], marks, gitx)
    elif got_ is None and attrs.move_skipped:
        provision.mark(got["cwd"], got["root"], {wakenames.MOVE_SKIPPED: None}, gitx)   # 目安を下回った。次に達したらまた残す


def note_unmoved(got: WakePlan, attrs: deptattrs.Attrs, why: str, at: float) -> None:
    """予約した移しをしなかった訳 why を、ログに kind moved・status skipped で残す（同じ訳は、属性 company.move-failed で 1 度だけ）。"""
    seen = f"{attrs.account}/{attrs.move_to}/{attrs.ask}/{why}"
    if attrs.move_failed == seen:
        return
    deliver.log(got["inbox"], {"kind": "moved", "at": at, "name": attrs.name, "path": got["cwd"], "from": attrs.account, "to": None,
                               "why": wakenames.EARLY, "status": "skipped", "detail": why})
    provision.mark(got["cwd"], got["root"], {wakenames.MOVE_FAILED: seen}, gitx)


def unmoved_since(got: WakePlan, attrs: deptattrs.Attrs, pos: int) -> str | None:
    """ログの pos バイト目より後に、この会話の移しができなかった行（待ち受けの回が書いた moved の行）が足されていれば、最後の行の訳。無ければ None。"""
    rows = wake.read_new(os.path.join(got["inbox"], wakenames.LOG), pos)[0]
    return next((r.get("detail") or r.get("status") for r in reversed(rows)
                 if r.get("kind") == "moved" and r.get("why") == wakenames.EARLY and r.get("status") != "done"
                 and (r.get("name"), r.get("from")) == (attrs.name, attrs.account)), None)


def unmoved_text(why: str, kept: bool) -> str:
    """予約した移しができなかったことを会話に知らせる文。kept は予約がまだ残っているか。"""
    left = ("予約は残っているので、次のターンの終わりに待ち受けがまた試す" if kept
            else "予約は外れたので、まだ移すなら --move を打ち直す")
    return f"{wakenames.UNMOVED}。訳: {why}。{left}。この訳と次の手を、返事の 1〜2 行で持ち主に伝える"
