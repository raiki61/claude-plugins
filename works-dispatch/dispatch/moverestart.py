#!/usr/bin/env python3
"""--move --if-changed（待ち受けが区切りで付ける）の判断。会社の形の起動の設定が起動したときと違うか、早めに移す先が在るかを見て、起動し直すかを決める。
起動し直す所は movelaunch が持つ。
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rolelaunch  # noqa: E402
import roleshape  # noqa: E402
import movelaunch  # noqa: E402
import movetext  # noqa: E402
import wakenames  # noqa: E402
from nodes import accounts, deliver, provision, role  # noqa: E402


def _restart_pick(early, old, roomy, changed):
    """起動し直すアカウントと、その訳（ログの why）。早めに移す先が在ればそこ、無ければ今のアカウント（空きが無ければ順の先頭）。"""
    if early and early["to"]:
        return early["to"], movetext.EARLY
    return old if old in roomy else roomy[0], movetext.CHANGED if changed else movetext.SAME


def _dry_why(why, early, was, now_key):
    """--dry-run で言う、起動し直す訳。was・now_key は起動の設定の前と今。"""
    if why == movetext.EARLY:
        return f"{movetext.EARLY}: {early['why']}"
    return movetext.SAME if why == movetext.SAME else f"{movetext.CHANGED}: {was} → {now_key}"


def restart(a, ports, task, cfg, sessions_, company, dept, settings, notes):
    """--if-changed。new の部署か、区切りと印した（--rest）部署・窓口を、会社の形の起動の設定が起動したときと違えば
    起動し直す。ほかのアカウントへ移す訳（accounts.early。使用率の控えは取り直してから読む）が在れば、区切りの印の無い部署と窓口も
    移す（待ち受けのターンの終わりの移す段。--mid-task なら、使用率の目安の腕では移さない）。終了の値。"""
    attrs = dept["attrs"]
    where = f"{company['name']}/{attrs.get('name') or dept['branch']}"
    head = bool(dept.get("head_office"))
    rc = _restart_refused(a, ports, cfg, company, dept, notes, where)
    if rc is not None:
        return rc
    if not a.dry_run:
        notes = notes + [n for n in [provision.refresh_shape(company["root"], ports.git)] if n]
    now_key = roleshape.launch_key(dept["path"], attrs, ports.env)
    if now_key is None:
        print("\n".join(notes + [f"起動し直さない: {where} の会社の形を読めない（役が無いか、読めない所がある）"]))
        return 0
    was = attrs.get(wakenames.LAUNCHED) or rolelaunch.NO_FLAGS
    changed = now_key != was
    old = attrs.get("account")
    ranked, early = _restart_ranked(a, ports, cfg, sessions_, company, dept, old)
    if not (early and early["to"] and early["to"] != old) and not attrs.get(wakenames.REST) and (head or attrs.get("fresh") != role.FRESH):
        print("\n".join(notes + [f"止めた: {where} は new の部署でなく、区切りの印（--rest）も無い（会話を引き継ぐ部署と窓口は、"
                                 "話の流れを切らないよう、区切りのターンの終わりにだけ起動し直す）。ほかのアカウントへ移す訳も無い"
                                 + (f"（{early['why']}）" if early else "")]))
        return 2
    again = attrs.get(wakenames.MOVE_TO) == old and old is not None   # --move が今のアカウントを名指したが、ターンの途中で起動し直せなかった
    roomy = [r["name"] for r in ranked if r["eligible"] or r["name"] == old and r.get("named_ok")]
    rc = _restart_stays(a, company, dept, notes, where, now_key, changed, again, early, roomy, ports)
    if rc is not None:
        return rc
    chosen, why = _restart_pick(early, old, roomy, changed)
    if a.dry_run:
        print("\n".join(notes + [f"{'窓口' if head else '部署'} {where} をアカウント {chosen} で起動し直す（{_dry_why(why, early, was, now_key)}）"]))
        return 0
    return movelaunch.relaunch(a, ports, task, cfg, company, dept, chosen, why, head, settings, notes, early_why=early and early["why"])


def _restart_refused(a, ports, cfg, company, dept, notes, where):
    """--if-changed を始める前の確かめ。起動し直せない・起動し直さない形なら終了の値、続けてよければ None。"""
    if a.if_limited or a.account:
        print("止めた: --if-changed は --if-limited・--account と一緒に使わない（アカウントは今の物を先に選ぶ）")
        return 2
    if cfg is None:
        print("\n".join(notes + ["止めた: 起動し直すには、読める dispatch の設定が要る（アカウントと使用率の上限を読む）"]))
        return 2
    blocked = movelaunch.blocker(ports, company, dept)
    if blocked:
        # 待ち受けは今の会話にタスクを渡す（前の会話を止めていない）
        print("\n".join(notes + [f"起動し直さない: {where} は{blocked}"]))
        return 0
    return None


def _restart_ranked(a, ports, cfg, sessions_, company, dept, old):
    """使用率を読み直してアカウントを並べ、ほかのアカウントへ移す先を決める（待ち受けの wake_move.judge と同じ accounts.early）。
    (並び, 移し, 今)。移さなかった訳はログに 1 度だけ残す。"""
    attrs = dept["attrs"]
    metered = [x.name for x in cfg.accounts if x.limits]
    if not a.dry_run:
        ports.refresh_limits(cfg, metered)
    now = ports.now()
    ranked = accounts.rank(cfg.accounts, ports.read_limits(cfg.limits_dir, metered), cfg.limit_percent, now,
                           accounts.count_running(sessions_), margin_minutes=cfg.hours_margin_minutes,
                           early_percent=cfg.early_percent, early_reset_hours=cfg.early_reset_hours)
    # 使用上限に当たる前の区切りで、空いているアカウントへ早めに移す（上限で移す --if-limited はターンの途中で切られ、そのターンの作業が消える）
    early = accounts.early(ranked, old, cfg.early_percent, cfg.early_reset_hours, now, attrs.get(wakenames.MOVE_TO), attrs.get(wakenames.MOVE_KEPT),
                           cfg.limit_percent, light=not getattr(a, "mid_task", False))
    if early and early["to"] is None and not a.dry_run:
        # 移さなかった訳をログに残す（同じ訳は 1 度だけ）。待ち受けが同じ訳で何度も打たないよう、名指しの印は外す
        seen = f"{old}/{early['kind']}"
        if attrs.get(wakenames.MOVE_SKIPPED) != seen:
            deliver.log(deliver.inbox_of(ports.git.common_dir(company["root"])),
                        {"kind": "moved", "at": now, "name": attrs.get("name"), "path": dept["path"], "from": old, "to": None,
                         "why": movetext.EARLY, "status": "skipped", "detail": early["why"]})
        # 文脈が長いので待つ（heavy）は待つだけの答えなので、今のアカウントのまま起動し直す印も残す
        provision.mark(dept["path"], company["root"], {**({} if early["kind"] == "heavy" else {wakenames.MOVE_TO: None}),
                                                       wakenames.MOVE_SKIPPED: seen}, ports.git)
    return ranked, early


def _restart_stays(a, company, dept, notes, where, now_key, changed, again, early, roomy, ports):
    """起動し直さない形の見分け。起動し直さないなら終了の値（0）、起動し直すなら None。"""
    old = dept["attrs"].get("account")
    if not changed and not again and not (early and early["to"]):
        print("\n".join(notes + [f"起動し直さない: {where} の起動の設定は起動したときと同じ（{now_key}）"
                                 + (f"。{early['why']}" if early else "")]))
        return 0
    # 今のアカウントは、名指しのときだけ使うアカウント（named_only）でも、上限と時間帯で外れていなければ使える（名指しで立った）
    if again and not changed and not (early and early["to"]) and old not in roomy:
        # 同じアカウントの名指しなのに、そのアカウントが選べない。ほかへ移さず、印を外す（区切りのたびに試し直さない）
        if not a.dry_run:
            provision.mark(dept["path"], company["root"], {wakenames.MOVE_TO: None}, ports.git)
        print("\n".join(notes + [f"起動し直さない: --move で名指したアカウント {old} は使用率が上限に達したか、使える時間帯の外なので、"
                                 f"同じアカウントのまま起動し直さない（印 company.{wakenames.MOVE_TO} を外した）"]))
        return 0
    if not roomy:
        # 上限に達したアカウントで起動すると、--task が起動せずに終わり、前の会話だけが止まる。前の会話に渡させる
        print("\n".join(notes + [f"起動し直さない: 使用率が上限に届かず、使える時間帯の中のアカウントが無い（{where} は前の起動の設定のまま続ける）"]))
        return 0
    return None
