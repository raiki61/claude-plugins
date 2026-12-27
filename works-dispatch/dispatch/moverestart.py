#!/usr/bin/env python3
"""--move --if-changed（待ち受けが区切りで付ける）の判断。会社の形の起動の設定が起動したときと違うか、早めに移す先が在るかを見て、起動し直すかを決める。
起動し直す所は movelaunch、会話の終え方は movestop が持つ。
"""

from __future__ import annotations

import dataclasses
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rolelaunch  # noqa: E402
import roleshape  # noqa: E402
import movelaunch  # noqa: E402
import movetext  # noqa: E402
import wakenames  # noqa: E402
from nodes import accounts, deliver, provision, role  # noqa: E402

if typing.TYPE_CHECKING:
    import argparse

    import movestop
    from accounttypes import MoveChoice
    from roster import Survey
    from wiring import Ports


@dataclasses.dataclass(frozen=True)
class _Look:
    """起動し直すかを決める材料: 会社の形の今の起動の設定（now_key）と起動したときの設定（was）・ほかのアカウントへ移す見立て（early。
    accounts.early の返り。無ければ None）・使えるアカウントの名前（roomy。順位の順）。"""
    now_key: str
    was: str
    early: MoveChoice | None
    roomy: list[str]

    @property
    def changed(self) -> bool:
        """起動の設定が、起動したときから替わったか。"""
        return self.now_key != self.was

    @property
    def leaving(self) -> bool:
        """ほかのアカウントへ移す先が在るか。"""
        return bool(self.early and self.early["to"])

    def pick(self, old: str | None) -> tuple[str, str]:
        """起動し直すアカウントと、その訳（ログの why）。早めに移す先が在ればそこ、無ければ今のアカウント old（空きが無ければ順の先頭）。"""
        if self.early and self.early["to"]:
            return self.early["to"], movetext.EARLY
        return old if old in self.roomy else self.roomy[0], movetext.CHANGED if self.changed else movetext.SAME

    def dry_why(self, why: str) -> str:
        """--dry-run で言う、起動し直す訳。"""
        if why == movetext.EARLY:
            assert self.early is not None   # この訳は、早めに移す先が在るときだけ pick が選ぶ
            return f"{movetext.EARLY}: {self.early['why']}"
        return movetext.SAME if why == movetext.SAME else f"{movetext.CHANGED}: {self.was} → {self.now_key}"


def restart(command: movelaunch.Command, survey: Survey, target: movestop.Target) -> int:
    """--if-changed。new の部署か、区切りと印した（--rest）部署・窓口を、会社の形の起動の設定が起動したときと違えば
    起動し直す。ほかのアカウントへ移す訳（accounts.early。使用率の控えは取り直してから読む）が在れば、区切りの印の無い部署と窓口も
    移す（待ち受けのターンの終わりの移す段。--mid-task なら、使用率の目安の腕では移さない）。終了の値。"""
    a, ports, attrs, where, old = command.a, command.ports, target.attrs, target.where, target.old
    rc = _restart_refused(a, ports, survey, target)
    if rc is not None:
        return rc
    survey = _fresh_shape(a, ports, survey, target)
    notes = survey.notes
    now_key = roleshape.launch_key(target.dept["path"], attrs, ports.env)
    if now_key is None:
        print("\n".join(notes + [f"起動し直さない: {where} の会社の形を読めない（役が無いか、読めない所がある）"]))
        return 0
    roomy, early = _restart_ranked(a, ports, survey, target)
    if not (early and early["to"] and early["to"] != old) and _mid_talk(target):
        print("\n".join(notes + [f"止めた: {where} は new の部署でなく、区切りの印（--rest）も無い（会話を引き継ぐ部署と窓口は、"
                                 "話の流れを切らないよう、区切りのターンの終わりにだけ起動し直す）。ほかのアカウントへ移す訳も無い"
                                 + (f"（{early['why']}）" if early else "")]))
        return 2
    look = _Look(now_key, attrs.launched or rolelaunch.NO_FLAGS, early, roomy)
    stays, unmark = _stays(look, target)
    if unmark and not a.dry_run:
        target.mark({wakenames.MOVE_TO: None}, ports)
    if stays:
        print("\n".join(notes + [stays]))
        return 0
    chosen, why = look.pick(old)
    if a.dry_run:
        print("\n".join(notes + [f"{target.kind} {where} をアカウント {chosen} で起動し直す（{look.dry_why(why)}）"]))
        return 0
    return movelaunch.relaunch(command, survey, target, movelaunch.Order(chosen, why, early_why=early["why"] if early else None))


def _fresh_shape(a: argparse.Namespace, ports: Ports, survey: Survey, target: movestop.Target) -> Survey:
    """会社の形を origin の既定のブランチから取り直し、取り直せなかった訳を注記に足した survey。--dry-run では取り直さない。"""
    note = None if a.dry_run else provision.refresh_shape(target.root, ports.git)
    return survey._replace(notes=survey.notes + [note]) if note else survey


def _mid_talk(target: movestop.Target) -> bool:
    """会話の流れの途中かもしれないか（会話を引き継ぐ部署か窓口で、区切りの印〔--rest〕が無い）。"""
    return not target.attrs.rest and (target.head or target.attrs.fresh != role.FRESH)


def _restart_refused(a: argparse.Namespace, ports: Ports, survey: Survey, target: movestop.Target) -> int | None:
    """--if-changed を始める前の確かめ。起動し直せない・起動し直さない形なら終了の値、続けてよければ None。"""
    if a.if_limited or a.account:
        print("止めた: --if-changed は --if-limited・--account と一緒に使わない（アカウントは今の物を先に選ぶ）")
        return 2
    if survey.cfg is None:
        print("\n".join(survey.notes + ["止めた: 起動し直すには、読める dispatch の設定が要る（アカウントと使用率の上限を読む）"]))
        return 2
    blocked = movelaunch.blocker(ports, target.company, target.dept)
    if blocked:
        # 待ち受けは今の会話にタスクを渡す（前の会話を止めていない）
        print("\n".join(survey.notes + [f"起動し直さない: {target.where} は{blocked}"]))
        return 0
    return None


def _restart_ranked(a: argparse.Namespace, ports: Ports, survey: Survey, target: movestop.Target) -> tuple[list[str], MoveChoice | None]:
    """使用率を読み直してアカウントを並べ、ほかのアカウントへ移す先を決める（待ち受けの wake_move.judge と同じ accounts.early）。
    (使えるアカウントの名前〔順位の順〕, 移す見立て)。移さなかった訳はログに 1 度だけ残す。"""
    cfg, attrs, old = survey.cfg, target.attrs, target.old
    assert cfg is not None   # 設定を読めない回は _restart_refused が先に止める
    metered = [x.name for x in cfg.accounts if x.limits]
    if not a.dry_run:
        ports.refresh_limits(cfg, metered)
    now = ports.now()
    ranked = accounts.rank(cfg.accounts, ports.read_limits(cfg.limits_dir, metered), cfg, now, accounts.count_running(survey.sessions))
    # 使用上限に当たる前の区切りで、空いているアカウントへ早めに移す（上限で移す --if-limited はターンの途中で切られ、そのターンの作業が消える）
    early = accounts.early(ranked, old, accounts.Line(cfg.early_percent, cfg.early_reset_hours, now, cfg.limit_percent, not getattr(a, "mid_task", False)),
                           attrs.move_to, attrs.move_kept)
    if early and early["to"] is None and not a.dry_run:
        # 移さなかった訳をログに残す（同じ訳は 1 度だけ）。待ち受けが同じ訳で何度も打たないよう、名指しの印は外す
        seen = f"{old}/{early['kind']}"
        if attrs.move_skipped != seen:
            deliver.log(target.inbox(ports),
                        {"kind": "moved", "at": now, "name": attrs.name, "path": target.dept["path"], "from": old, "to": None,
                         "why": movetext.EARLY, "status": "skipped", "detail": early["why"]})
        # 文脈が長いので待つ（heavy）は待つだけの答えなので、今のアカウントのまま起動し直す印も残す
        target.mark({**({} if early["kind"] == "heavy" else {wakenames.MOVE_TO: None}), wakenames.MOVE_SKIPPED: seen}, ports)
    return [r["name"] for r in ranked if r["eligible"] or r["name"] == old and r.get("named_ok")], early


def _stays(look: _Look, target: movestop.Target) -> tuple[str | None, bool]:
    """起動し直さない形の見分け。(起動し直さない訳か None, 名指しの印 company.move-to を外すか)。"""
    old, early = target.old, look.early
    again = target.attrs.move_to == old and old is not None   # --move が今のアカウントを名指したが、ターンの途中で起動し直せなかった
    if not look.changed and not again and not look.leaving:
        return (f"起動し直さない: {target.where} の起動の設定は起動したときと同じ（{look.now_key}）" + (f"。{early['why']}" if early else "")), False
    # 今のアカウントは、名指しのときだけ使うアカウント（named_only）でも、上限と時間帯で外れていなければ使える（名指しで立った）
    if again and not look.changed and not look.leaving and old not in look.roomy:
        # 同じアカウントの名指しなのに、そのアカウントが選べない。ほかへ移さず、印を外す（区切りのたびに試し直さない）
        return (f"起動し直さない: --move で名指したアカウント {old} は使用率が上限に達したか、使える時間帯の外なので、"
                f"同じアカウントのまま起動し直さない（印 company.{wakenames.MOVE_TO} を外した）"), True
    if not look.roomy:
        # 上限に達したアカウントで起動すると、--task が起動せずに終わり、前の会話だけが止まる。前の会話に渡させる
        return f"起動し直さない: 使用率が上限に届かず、使える時間帯の中のアカウントが無い（{target.where} は前の起動の設定のまま続ける）", False
    return None, False
