#!/usr/bin/env python3
"""--move <部署か窓口>（move）: 立っている部署か本社の窓口の会話を、ほかのアカウント（--account で名指せば今のアカウント）で
起動し直す（37f8b1・d7d50c の 3）。

always の部署の会話は、起動したアカウントが 5 時間か 1 週間の使用上限に当たると、上限が戻るまで止まる。--move は、移る先のアカウント
（--account で名指すか、使用率の順で今のアカウントの次に空いている物）で、同じ役・名前・場所の会話を起動し直す。同じ役の会話が
同時に 2 つ動かないよう、前の会話を止めてから起動する。会話の記憶は引き継がない（自動の覚え書きにも頼らない）ので、起動した会話への
最初の文で、受けているタスク（属性 company.ask とタスクのファイル）と作業場のブランチから続きへ戻らせる。

前の会話の終え方（窓の前に居る物・ターンの途中なら止めない守り・裏の処理の猶予）は movestop、新しい会話の起動の仕方（部署は --task と同じ道、
窓口は同じペイン）は movelaunch の頭に書いた。

--account に今のアカウントを名指すと、同じアカウントのまま、会社の形の今の起動の設定で起動し直す（持ち主が起動し直してよいと
答えた、区切りを印さない会話を引き継ぐ部署。タスク番号 93d98b）。部署の窓に会話が見えていれば（窓口と同じく）、ターンの途中か入力フィールドに字が
在るときは止めずに NOT_NOW で終わる（使用上限で移す --if-limited を除く）。会話の外から打った --move がそうして止まったら
（--if-changed を除く）、起動し直さなかった訳をその会話にログの知らせで渡す。止めたときは断らずに予約する: ほかのアカウントへ移すなら
属性 company.move-to に名指したアカウント（名指さなければ accounts.ANY。移す時に空いている物を選ぶ）を書き、そのターンの終わりに
待ち受け（wake_handoff.move_due）が --if-changed で移す（2026-12-08、p2 の週の枠が 98% のとき、窓口の --move が部署ごとに「ターンの途中」で
断られ、打ち直しを繰り返した）。今のアカウントを名指したときは同じく印し、区切り（new の部署は次のタスクを渡す前、ほかは --rest のターンの
終わり）で同じアカウントのまま起動し直す（2026-10-20、調べものが自分の会話から同じアカウントで起動し直そうとして、印が残らなかった。タスク番号 c149fa）。
--move --from <アカウント>（move_from）は、そのアカウントで動いている全部の会社の部署と窓口に 1 つずつ --move を打つ（手の空いた会話は今、
ターンの途中の会話はそのターンの終わりに移る）。アカウントを空ける 1 つの口。
知らせは待ち受けが入力フィールドに打たずに会話へ渡すので、持ち主はその会話の窓で訳を見る（打ちかけの字は消えない）。

--if-limited は、上限に当たって止まったときのフック（limit_hook.py）が付ける。今のアカウントの使用率の控えが上限に達しておらず、
使える時間帯（設定の hours）の中でもあれば（一時の混み合いの rate_limit）、移さない。移したことは会社の受信箱のログに kind moved で残す。
移さないときと移る先が無いときは、止まった会話をそのままにせず待つ（止まった会話は待ち受けを張らず、ほかに続けさせる物が無い。タスク番号 e33748）。
待つ長さは WAIT から LONGEST の間で、選べるアカウントが無ければ一番早く選べるようになる時刻（accounts.next_look）まで。待った後に見直し、
今のアカウントが使えれば同じ会話に続きの知らせ（GO_ON）をログで渡し（会話の記憶を残す。窓には打たない）、使えずにほかのアカウントが空けば移す。続きの知らせの後も
また断られ続けるときは、待つ間を 2 倍ずつ延ばす（LONGEST まで）。待った後に会話がもう動いていれば何もせずにやめ、窓の入力フィールドに
打ちかけの字が在れば待ち直す。待つ間の一時の誤り（herdr や git に届かない・設定を読めない）と、移す先で起動できなかったときと、
続きの知らせを渡せなかった（会話を戻せない・起動し直せない）ときも待ち直す。部署を移したときも、新しい会話の初めのターンが断られうる（フックは同じ場所で 10 分の間に
2 度は走らない）ので、印を付けて 1 度見直す。続きの知らせは、部署なら会話を attach で戻すか裏で起動し直して始まりの待ち受けが渡し、
窓口（手前の会話で裏で起動し直せない）なら置くだけで、窓口の会話の次のターンの終わりに張られる待ち受けが渡す。待ちの印
（属性 company.limit-hold）が替われば（ターンが誤りなく終わった〔wake_hook.ended_well が外す〕・起動し直した・後から止まった回の
--move が待ちを引き継いだ）、何もせずにやめる。

--if-changed は、待ち受け（wake_hook.py）が付ける。new の部署（役が fresh）では次のタスクを渡す前（6bdc72）、会話を引き継ぐ
部署と本社の窓口では、会話が自分で区切りと印した（--rest）ターンの終わりに、/clear の代わりに走らせる。ほかのアカウントへ移す訳が
在れば（wake_handoff.move_due）、どの部署と窓口でもターンの終わりに走らせる。/clear は会話を空にしても
起動したときの --model・--effort・--settings を残すので、会社の形の起動の設定を替えても、立っている会話には起動し直すまで効かない。
会話の中で /model を打つと、そのアカウントの新しい会話の既定まで替わる（持ち主の会話にも効く）ので打たない。会社の形の今の値
（rolelaunch.launch_key。origin の既定のブランチを取り直してから読む）が、起動したときの値（属性 company.launched）と違えば起動し直す。
アカウントは、今のアカウントの使用率が上限に届かなければ同じアカウント、届けば空いているほかの物。どれも無ければ起動し直さない。
起動の設定が同じでも、名指し（company.move-to）が今のアカウントなら、同じアカウントのまま起動し直す（SAME）。
起動の設定が同じでも、ほかのアカウントへ移す訳が在れば移す（accounts.early。腕と線は nodes/accounts.py と wake_move.py）: 予約
（company.move-to）・今のアカウントが使える時間帯の外か終わりまで設定の hours_margin_minutes（既定 30 分）を切った・5 時間か週の枠が設定の
limit_percent（このアカウントを選ばない線）に達した、のどれかならいつでも、枠が設定の move_early_percent に達し、達した枠のどれかが
move_early_reset_hours（既定 1 時間）より先まで戻らないときは、移す費用の安い時（--mid-task が無い）だけ移す。移る先は accounts.spare
（立てる時の rank と同じ線）。移る先が無いなどで移さなかった訳は、ログに kind moved・status skipped で残す。
ほかのアカウントへ移す訳が無ければ、区切りの印の無い、会話を引き継ぐ部署と窓口は起動し直さない（持ち主と話している途中の会話を切らない。区切りの印は、人がその
会話に打つと外れる）。区切りで起動し直しても、/clear で空にするのと比べて失う物は無い。前の会話を止めたら、待ち受けが付けた印
（属性 company.restarting）と区切りの印を外す。待ち受けは --if-changed が終わるのを待ち、印が残っていれば（前の会話を止めずに終わった）、
タスクを前の会話に渡す（wake_spawn.restart_first）。窓口か部署の会話がターンの途中か窓の入力フィールドに打ちかけの字が在って止めなかったときは
NOT_NOW（75）で終わり、待ち受けは今の値を残さずに次の区切りで試し直す。入力フィールドの薄字（Claude Code の次の文の候補）は打ちかけと
数えない（claudex.typed）。

--task と同じ道で起動し直せない部署（作業場がブランチに居ない〔detached HEAD〕・元の clone がそのブランチを開いている。provision.task_blockers）は、
どの口でも移さない。前の会話を止める前に断り、--if-limited は移さずに待つ。区切りで早めに移そうとして移せなかった先のアカウントは、属性 company.move-kept に
足していき（1 つだけ覚えると、2 つの先を交互に選び直す）、起動し直すまで早めに移す先に選ばない。移せなかった訳はアカウントに在るとは限らない
（覚えるのは、機械が区切りのたびに同じ先へ移し直さないため）ので、持ち主か窓口が --account でそのアカウントを名指して打った --move は、
覚えた中からそのアカウントを外してから移す（ターンの途中で予約になっても、予約が覚えた物に止められない）。
部品は 4 つに分けた。待って見直す所（movehold）・前の会話を終える所（movestop）・新しい会話を起動する所（movelaunch）・--if-changed の判断（moverestart）。ここには --move の入口と、
1 回分の流れ（設定を読み、アカウントを選び、起動し直すか待つかを決める _Once）と、部署だけの値（--model・--effort）を書く所を置く。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ports import chat, term  # noqa: E402
import gitx  # noqa: E402
import rolelaunch  # noqa: E402
import roster  # noqa: E402
import convos  # noqa: E402
import movehold  # noqa: E402
import movelaunch  # noqa: E402
import movestop  # noqa: E402
import movetext  # noqa: E402
import moverestart  # noqa: E402
import deliver_target  # noqa: E402
import wakenames  # noqa: E402
from nodes import accounts  # noqa: E402

if typing.TYPE_CHECKING:
    from accounttypes import Probed
    from asktypes import StartDept, Target
    from collections.abc import Iterable, Mapping
    from companytypes import Company, Department
    from movetypes import WaitAgain, Watched
    from porttypes import Sessions
    from wiring import Ports

    Done = int | str | WaitAgain   # 終了の値・GONE・待って見直す


def move(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int:
    """--move。終了の値。"""
    got = _until_done(a, ports, cwd, task)
    assert isinstance(got, int)   # GONE で終わるのは、move_from が打つ --move（a.leaving の在る回）だけ
    return got


def _until_done(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int | str:
    """--move の 1 件を終わりまで回す。終了の値か GONE。--if-limited で移さずに待つと決めたら、決めた時刻まで待って見直す（_once が待ちを返す間、繰り返す）。
    見直す前に、待っている部署か窓口が消えていれば（movehold.gone）、ログに訳を残して 0 で終える。"""
    token: str | None = None
    held: Watched | None = None
    got: Done
    while True:
        if token and held:
            gone = movehold.gone(held, token, ports)
            if gone is not None:
                return gone
        try:
            got = _once(a, ports, cwd, task, token)
        except Exception as e:   # noqa: BLE001
            if token is None:
                raise
            # 待っている間の誤り（herdr に届かない・git の設定のロック・設定の書き替えの途中など）で待つのをやめない（会話が止まったまま残る）
            print(f"見直せなかった（{type(e).__name__}: {e}）。{movehold.WAIT // 60} 分後に見直す")
            got = {"until": ports.now() + movehold.WAIT, "token": token}
        if not isinstance(got, dict):
            return got
        token, held = got["token"], got.get("held") or held
        ports.sleep(max(got["until"] - ports.now(), 0))


GONE = "gone"   # --move --from の 1 件の結末: 順番が来た時に、もうそのアカウントに居ない


def _living_at(account: str, sessions_: Sessions, companies: Iterable[Company]) -> list[str]:
    """アカウント account で動いている会話を持つ部署と窓口の宛先（会社/名前）の並び。"""
    alive = {s.get("name") for s in sessions_.get(account, []) if not chat.finished(s)}
    return [f"{c['name']}/{d['attrs'].name}" for c in companies for d in c["departments"]
            if d["attrs"].account == account and d["attrs"].role and d["attrs"].name in alive]


def _moved_lines(account: str, count: int, done: Mapping[str, int | str]) -> tuple[list[str], list[str]]:
    """--move --from で当たった count 件の会話の結末 done（宛先 → 終了の値）を報告する行と、移せなかった宛先の並び。"""
    kinds = (("今移した", (0,)), ("ターンの終わりに移すよう予約した", (movelaunch.NOT_NOW,)),
             ("もうほかのアカウントに居るので触らなかった", (GONE,)))
    lines = [f"{what}: {'、'.join(t for t, rc in done.items() if rc in codes)}" for what, codes in kinds
             if any(rc in codes for rc in done.values())]
    bad = [t for t, rc in done.items() if rc not in (0, movelaunch.NOT_NOW, GONE)]
    return [f"アカウント {account} の {count} 件の会話:"] + lines + ([f"移せなかった: {'、'.join(bad)}"] if bad else []), bad


def move_from(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int:
    """--move --from <アカウント>。そのアカウントで動いている全部の会社の部署と窓口に、1 つずつ --move を打つ（移す先は会話ごとに使用率の
    順で選ぶ）。手の空いた会話は今移り、ターンの途中の会話はそのターンの終わりに移す予約になる（movelaunch.relaunch）。1 つずつ移す間に、
    待ち受けの自動の移しなどでもうほかのアカウントへ移った会話は、順番が来た時に読み直して残す（_Once.find。GONE）。終了の値は、全部が
    移ったか予約できれば 0、ほかは 1。使用率の控えは初めに 1 度だけ取り直す（会話ごとに全部のアカウントへ問い合わせない）。"""
    try:
        cfg, _, sessions_, _, companies, _, notes = roster.survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    if cfg is None or a.move_from not in [x.name for x in cfg.accounts]:
        print("\n".join(notes + [f"止めた: --from の {a.move_from} が設定の accounts に無い"
                                 + (f"（{', '.join(x.name for x in cfg.accounts)}）" if cfg else "")]))
        return 2
    targets = _living_at(a.move_from, sessions_, companies)
    if not targets:
        print("\n".join(notes + [f"アカウント {a.move_from} で動いている部署も窓口も無い"]))
        return 0
    if not a.dry_run:
        ports.refresh_limits(cfg, [x.name for x in cfg.accounts if x.limits])
    probed = typing.cast("Ports", _Probed(ports))   # 書いていない名前は __getattr__ が元の口から引くので、口の束の名前が全部そろう
    done: dict[str, int | str] = {}
    for target in targets:
        try:
            done[target] = _until_done(argparse.Namespace(**{**vars(a), "move": target, "move_from": None, "leaving": a.move_from}), probed, cwd, task)
        except Exception as e:   # noqa: BLE001  1 つの会話で落ちても、ほかの会話は移す
            print(f"{target}: 移せなかった（{type(e).__name__}: {e}）")
            done[target] = 1
    lines, bad = _moved_lines(a.move_from, len(targets), done)
    print("\n".join(lines))
    return 1 if bad else 0


class _Probed:
    """--move --from の 2 件目からの口。使用率の控えを取り直さない（初めに 1 度だけ取り直した）。ほかは元の口のまま。"""

    def __init__(self, ports: Ports) -> None:
        self._ports = ports

    def __getattr__(self, name: str) -> object:
        return getattr(self._ports, name)

    def refresh_limits(self, *_: object, **__: object) -> dict[str, Probed]:
        return {}


def _once(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, token: str | None) -> Done:
    """--move を 1 度見る。終了の値か、待つなら {"until": 次に見直す Unix 時刻, "token": 待ちの印の字}。token は待った後の見直しなら
    前に書いた待ちの印の字（初めは None）。"""
    run = _Once(a, ports, cwd, task, token)
    done: Done | None = run.find()
    if done is not None:
        return done
    if a.if_changed:
        return moverestart.restart(run.command(), run.survey, run.target())
    for stage in (run.check_values, run.rank, run.limited_now, run.choose, run.prepare):
        done = stage()
        if done is not None:
            return done
    return run.relaunch()


class _Once:
    """_once の 1 回の状態（読んだ設定・部署・アカウントの順位・選んだ先）と、その段。段は、続けるなら None、終えるなら終了の値か
    待ちを返す。a は --model・--effort だけでアカウントを名指さないとき、check_values が今のアカウントを名指した物に替える。
    dept は prepare が部署だけの値を書いた後の物に替えるが、attrs は替える前の属性のまま持つ。"""

    def __init__(self, a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, token: str | None) -> None:
        self.a, self.ports, self.cwd, self.task, self.token = a, ports, cwd, task, token

    def command(self) -> movelaunch.Command:
        """打たれた --move（movelaunch.Command）。a は check_values が替えることがあるので、渡す時に組む。"""
        return movelaunch.Command(self.a, self.ports, self.cwd, self.task)

    def target(self) -> movestop.Target:
        """起動し直す部署か窓口（movestop.Target）。dept は prepare が替えることがあるので、渡す時に組む。"""
        return movestop.Target(self.company, self.dept)

    def _read_target(self) -> tuple[roster.Survey, Target] | int:
        """(roster.survey の答え, --move の名前の指し先)。読めなければ止めた行を出して終了の値。待っている間は例外をそのまま上げる。"""
        a, ports, token = self.a, self.ports, self.token
        common = ports.git.common_dir(self.cwd)
        try:
            found = roster.survey(a.config, ports)
            return found, deliver_target.find_target(deliver_target.Book(found.companies, gitx.root_of(common) if common else None), a.move)
        except term.Error as e:
            if token:
                raise   # 待っている間は、move が見直しを先へ延ばす
            print(f"止めた: {term.NAME} を読めない（{e}）")
            return 1
        except deliver_target.DeliverError as e:
            if token:
                raise
            print(f"止めた: {e}")
            return 2

    def _nobody(self, notes: list[str]) -> int:
        """名前の部署も窓口も無いときの終了の値。"""
        if self.token:
            print(f"待つのをやめた: 「{self.a.move}」という部署も窓口も無くなった")
            return 0
        print("\n".join(notes + [f"止めた: 「{self.a.move}」という部署も窓口も無い（起動し直すのは立っている部署か、--desk で名付けた窓口）"]))
        return 2

    def _moved_away(self, dept: Department) -> int | str | None:
        """移さなくてよくなっていれば（もう移った先に居る・待ちの印が替わった）終了の値、まだ移すなら None。"""
        a, token = self.a, self.token
        leaving, now_on = getattr(a, "leaving", None), dept["attrs"].account
        if leaving and now_on != leaving:
            print(f"{a.move}: もうアカウント {now_on or '-'} に居るので、{leaving} からは移さない")
            return GONE
        if token and dept["attrs"].limit_hold != token:
            print(f"待つのをやめた: {a.move} の待ちの印（company.{wakenames.LIMIT_HOLD}）が替わった（会話のターンが誤りなく終わったか、起動し直したか、"
                  "後から止まった回の --move が待ちを引き継いだ）")
            return 0
        return None

    def find(self) -> int | str | None:
        """設定と部署の一覧を読み、--move の名前の部署か窓口を探す。待った後の見直しで待ちの印が替わっていれば 0 で終える。"""
        got = self._read_target()
        if isinstance(got, int):
            return got
        survey, found = got
        self.survey = survey
        self.accounts_, self.sessions_, self.notes = survey.accounts, survey.sessions, survey.notes
        self.company, dept = found["company"], found["department"]
        if dept is None:
            return self._nobody(self.notes)
        self.dept = dept
        return self._moved_away(dept)

    def check_values(self) -> int | None:
        """設定が読めるかと、--model・--effort（部署だけの値）を渡せるかを見る。"""
        a, dept, notes, cfg = self.a, self.dept, self.notes, self.survey.cfg
        if cfg is None:
            if self.token:
                raise RuntimeError("dispatch の設定を読めない")   # 待っている間は、move が見直しを先へ延ばす
            print("\n".join(notes + ["止めた: 起動し直すには、読める dispatch の設定が要る（アカウントと使用率の上限を読む）"]))
            return 2
        self.cfg = cfg
        self.own = own = _own_changes(a)
        if own and dept.get("head_office"):
            print("\n".join(notes + [f"止めた: {a.move} は本社の窓口。窓口は会社の形の役の model・effort で起動する"
                                     "（--model・--effort は部署だけの値で、部署にだけ渡す）"]))
            return 2
        if own and not a.account and dept["attrs"].account:
            # 名指さなければ、ほかのアカウントへ移さず、同じアカウントのまま起動し直す（--account に今のアカウントを名指したのと同じ）
            self.a = argparse.Namespace(**{**vars(a), "account": dept["attrs"].account})
        return None

    def rank(self) -> None:
        """使用率の控えを取り直し、アカウントを順に並べ、今のアカウントが使えるか（usable）・一時の混み合いか（passing）を見る。"""
        a, ports, cfg = self.a, self.ports, self.cfg
        self.attrs = self.dept["attrs"]
        self.old = old = self.attrs.account
        self.names = [x.name for x in cfg.accounts]
        metered = [x.name for x in cfg.accounts if x.limits]
        if not a.dry_run:
            ports.refresh_limits(cfg, metered)
        self.ranked = ranked = accounts.rank(cfg.accounts, ports.read_limits(cfg.limits_dir, metered), cfg, ports.now(), accounts.count_running(self.sessions_))
        self.mine = mine = next((r for r in ranked if r["name"] == old), None)
        # 名指しのときだけ使うアカウント（named_only）で動いている会話は、名指しで立ったので、上限と時間帯で外れていなければ使える
        self.usable = bool(mine and (mine["eligible"] or mine.get("named_ok")) and not mine.get("stale_over"))
        self.passing = bool(self.usable and mine and (mine["known"] or mine.get("stale")))   # 使用率の分かる今のアカウントが上限に届かない: 一時の混み合い
        return None

    def _talks(self) -> convos.Talks:
        """部署と窓口の会話を見る口の束。"""
        return convos.Talks(self.accounts_, self.ports, self.sessions_, self.company["root"])

    def _waiting(self, token: str | None) -> movehold.Waiting:
        """使用上限で待つ 1 件（movehold.Waiting）。token は待ちの印に書いた字（まだなら None）。"""
        return movehold.Waiting(self.target(), token, self.notes)

    def limited_now(self) -> int | WaitAgain | None:
        """--if-limited で、今のアカウントがまだ使える（一時の混み合い・待った後に戻った）なら、移さずに待つか続きの知らせを渡す。"""
        a, token, passing, old = self.a, self.token, self.passing, self.old
        if a.if_limited and not a.dry_run and (passing or token and self.usable):
            if token:
                # 待った後も今のアカウントが使える: 同じ会話に続きの知らせを渡す（会話の記憶を残す）
                assert self.mine is not None   # passing も usable も、今のアカウントの行が在るときだけ真
                return movehold.go_on(self._waiting(token), self._talks(), self.mine)
            return movehold.hold(self._waiting(token), self.ports, self.ranked, self.mine,
                                 f"アカウント {old} の使用率は上限 {self.cfg.limit_percent}% に達していない（一時の混み合いと見る）ので移さない")
        if a.if_limited and passing:
            print("\n".join(self.notes + [f"移さない: アカウント {old} の使用率は上限 {self.cfg.limit_percent}% に達していない（一時の混み合いと見る）。"
                                          f"{movehold.WAIT // 60} 分待って、同じ会話に続きの知らせを渡す"]))
            return 0
        return None

    def choose(self) -> int | WaitAgain | None:
        """移る先のアカウント（chosen）を選ぶ。名指しならそのアカウント、ほかは今のアカウントの次に空いている物。"""
        a = self.a
        self.stuck = stuck = movelaunch.blocker(self.ports, self.company, self.dept)
        if stuck and (a.account or not a.if_limited):   # 待つのは --if-limited で移し先を選ばせたときだけ（名指しは止める前に断る）
            print("\n".join(self.notes + [f"止めた: {a.move} は{stuck}"]))
            return 2
        done = self._named() if a.account else self._spare()
        if done is not None:
            return done
        if self.chosen == self.old and a.if_limited:
            print(f"止めた: {a.move} はもうアカウント {self.old} で動いている（--if-limited は使用上限で移すので、今のアカウントを名指さない）")
            return 2
        return None

    def _named(self) -> int | None:
        """--account で名指したアカウントを、設定に在り、上限か時間帯の外でなければ選ぶ。"""
        a, notes = self.a, self.notes
        if a.account not in self.names:
            print(f"止めた: --account の {a.account} が設定の accounts に無い（{', '.join(self.names)}）")
            return 2
        self.chosen = chosen = a.account
        row = next(r for r in self.ranked if r["name"] == chosen)
        # 上限か時間帯の外のアカウントは名指しても使わない。前の会話を止める前に止める（止めた後では起動できず、部署が空になる）
        if not (row["eligible"] or row.get("named_ok")):
            print("\n".join(notes + [f"止めた: アカウント {chosen} は、{row['reason']}"
                                     + ("（時間帯の外では要求が断られる）" if row["shut"] else "（使用率が上限のアカウントでは起動しない）")]))
            return 2
        return None

    def _spare(self) -> int | WaitAgain | None:
        """今のアカウントのほかで、使える物を順位の順に選ぶ。無ければ、--if-limited は待ち、ほかは止める。"""
        a, old, stuck, notes = self.a, self.old, self.stuck, self.notes
        # ブランチの決まらない部署は移さずに待つ（今のアカウントが使えるようになれば、同じ会話に続きの知らせを渡す）
        # 移す先は待ち受けの移し（accounts.early）と同じ spare の順の頭（目安を越えていない物が先。ほかが無ければ目安を越えた物も選ぶ）
        chosen = None if stuck else accounts.spare(self.ranked, old)
        none = stuck or (f"移れるアカウントが無い（{old or '-'} のほかに、使用率が上限に届かず、"
                                         "使える時間帯の中のアカウントが無い）")
        if chosen is None and a.if_limited and not a.dry_run:
            return movehold.hold(self._waiting(self.token), self.ports, self.ranked, self.mine, none)
        if chosen is None and a.if_limited:
            print("\n".join(notes + [f"待つ: {none}。"
                                     "待って見直し、ほかのアカウントが空けば移し、今のアカウントが使えれば同じ会話に続きの知らせを渡す"]))
            return 0
        if chosen is None:
            print("\n".join(notes + [f"止めた: 移れるアカウントが無い（{old or '-'} のほかに、使用率が上限に届かず、使える時間帯の中のアカウントが無い）"]))
            return 2
        self.chosen = chosen
        return None

    def prepare(self) -> int | None:
        """部署だけの値を書き、ログの why を決める。--dry-run なら起動し直す先を出して 0。"""
        a, chosen, old, mine, own = self.a, self.chosen, self.old, self.mine, self.own
        if own and not self.token:
            # 部署だけの値は、止める訳（ブランチの無い部署・名指したアカウントが無いか使えない）を全部見た後に書く。止めたのに値だけが
            # 残ると、後で待ち受けが頼まれていない起動し直しをする
            self.dept = _write_own_values(a, self.ports, self.target(), own, self.notes)
        target = self.target()
        self.where = where = target.where
        self.why = why = ((movetext.CLOSED if mine and mine["shut"] else movetext.LIMITED) if a.if_limited else (movetext.OWN if own else movetext.SAME) if chosen == old
                          else "持ち主か窓口が移した")
        if a.dry_run:
            to = f"{chosen} のまま" if chosen == old else f"{old or '-'} から {chosen} へ"
            print("\n".join(self.notes + [f"{target.kind} {where} をアカウント {to}起動し直す（{why}）"]))
            return 0
        if a.account and not a.if_limited and a.account in accounts.kept(self.attrs.move_kept):
            # 名指しは持ち主か窓口の新しい判断。前に区切りで移せなかった覚え（accounts.kept）から外し、ターンの途中で予約になっても、
            # 予約がその覚えに止められないようにする（2026-12-11 に、名指しの予約が「前に起動できなかった」で
            # 捨てられた。移せなかった訳は dispatch の側に在った）
            target.mark({wakenames.MOVE_KEPT: accounts.kept_without(self.attrs.move_kept, a.account), wakenames.MOVE_SKIPPED: None},
                        self.ports)
        return None

    def relaunch(self) -> int | WaitAgain:
        """前の会話を止めて起動し直す。--if-limited で起動できなければ待ち、起動し直した部署は誤りで止まっていないかを後で見る。"""
        a, ports, token, company, dept, chosen = self.a, self.ports, self.token, self.company, self.dept, self.chosen
        if token:
            # 待った後に移す: 待つ間に持ち主が続きを打って会話が動き出したか、窓に打ちかけているなら、止めない（止まった直後に移す
            # 初めの回と違い、会話はもう止まったままとは限らない）
            stay = movehold.stay(self._waiting(token), movehold.pane_of(dept, ports), self._talks())
            if stay is not None:
                return stay
        # 使用上限で移すときは、起動し直した部署の会話にも待ちの印を付ける。新しい会話の初めのターンも断られうる（移った先も同時の要求の
        # 超過を返すなど）が、フックは同じ場所で limit_hook.AGAIN 秒の間は走らないので、この処理が 1 度見直す（ターンが誤りなく終われば印が
        # 外れる）。窓口は見直さない: 新しい窓口の会話は --desk を打つまで属性の会話（company.session）が前の会話のままで、見直しても窓を
        # 見つけられず、印も外れない（窓口は持ち主の前で動く）
        watch = f"{os.getpid()}-{int(ports.now())}" if a.if_limited and not self.target().head else None
        try:
            rc = movelaunch.relaunch(self.command(), self.survey, self.target(), movelaunch.Order(chosen, self.why, hold=watch))
        except Exception as e:   # noqa: BLE001
            if not a.if_limited:
                raise
            # 前の会話を止めた後の思わぬ誤りで、止まったまま残さない（フックは AGAIN 秒の間は走らない）
            print(f"起動し直す途中で誤りが出た（{type(e).__name__}: {e}）")
            rc = 1
        if a.if_limited and rc != 0:
            # 起動できなかった（前の会話へ戻した）か、窓口が今は止められなかった: 止まったまま残さず、待つ
            return movehold.hold(self._waiting(None), ports, self.ranked, self.mine, f"アカウント {chosen} で起動し直せなかった")
        if watch:
            print(f"{movehold.WAIT // 60} 分後に、起動し直した会話が誤りで止まっていないかを見る（ターンが誤りなく終われば見ずにやめる）")
            return {"until": ports.now() + movehold.WAIT, "token": watch, "held": movehold.watched(dept, company)}
        return rc


def _own_changes(a: argparse.Namespace) -> dict[str, str | None]:
    """--model・--effort で替える部署の属性（rolelaunch.OWN_MODEL・rolelaunch.OWN_EFFORT → 値。rolelaunch.OWN_CLEAR は None にして外す）。渡さなければ {}。"""
    given = {rolelaunch.OWN_MODEL: getattr(a, "model", None), rolelaunch.OWN_EFFORT: getattr(a, "effort", None)}
    return {k: None if v == rolelaunch.OWN_CLEAR else v for k, v in given.items() if v is not None}


def _write_own_values(a: argparse.Namespace, ports: Ports, target: movestop.Target, own: Mapping[str, str | None], notes: list[str]) -> Department:
    """部署だけのモデルと effort（own。_own_changes）を部署の属性に書き、書いた後の dept を返す。起動し直す前に書くので、今は起動し直せ
    なくても（ターンの途中・アカウントが使えない）、待ち受けが次の区切りで、会社の形の今の値と比べて（roleshape.launch_key が属性の値を
    入れる）起動し直す。--dry-run では書かない。"""
    said = "、".join(f"{k} {v or '（外して会社の形の値）'}" for k, v in own.items())
    if not a.dry_run:
        target.mark(own, ports)
    notes.append(f"{target.where} の部署だけの値を {said} に{'する（--dry-run なので書かない）' if a.dry_run else 'した'}（属性 "
                 + "・".join(f"company.{k}" for k in own) + "）。今起動し直せなければ、次の区切り（new の部署は次のタスクを渡す前、"
                 "ほかはその会話で --rest を打ったターンの終わり）で待ち受けが起動し直す")
    return {**target.dept, "attrs": target.attrs.over(own)}
