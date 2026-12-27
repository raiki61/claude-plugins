#!/usr/bin/env python3
"""--retire <部署>（retire）: 畳む部署の会話を止めてから、部屋（作業場・worktree・会話・ローカルのブランチ）を --clean と同じ決まりで片付ける。

畳む部署は、結果報告してメインブランチに入れ終えた後も会話が生きたまま残り、--clean は「会話がまだ動いている」と見て残す。終わったかを機械が
推し量るのは難しいので、部署が自分で終わりの印（--done。属性 company.finished）を打ち、そのターンの終わりに待ち受け（wake_hook.py）が
このコマンドを会話から切り離して裏で走らせる。印の無い部屋は、段取りが --clean の一覧で残った訳を見て、止めると決めたらこのコマンドを打つ。

順:
1. 部署を名前で探す（--move と同じ deliver_target.find_target）。窓口・always の部署は畳まない。
1b. 名前で部署を引けなければ、作業場が先に消えた部署（retirelost。部署の記録は作業場と一緒に消えるので、端末の作業場の名札・会話の名前・
   会話の id で引く）を探し、当たればペインをシェルに戻し、会話を止めて消し、端末の作業場を閉じて終える（2 から 4 は確かめる作業場が無いので通らない）。
   部署の PR を本社から gh pr merge --delete-branch で入れると、gh が worktree を消し、会話だけが残った（2026-12-09、arsenal。タスク番号 c8c864）。
1a. per-ask の受け持ちの素の名前で立った always でない部署（deliver_target.stray_duty。前の版の周期の起動が立てた物）なら、順番待ちのタスクを
   1 件ずつ受け持ちへ頼み直し、タスクごとの部署に分ける（spread。タスク番号 36ea2a）。2 の確かめより前に回すので、受けたタスクをまだ結果報告して
   いない部署でも、順番待ちのタスクは先にタスクごとの部署へ移る（その後で 2 が断る）。回せなかった件は残り、2 の確かめで断る。
2. 止める前に確かめる: 受けたタスクを結果報告している・順番待ちにタスクが無い・--clean の部署の決まり（clean.departments）で、会話が止まったとみなしたときに
   残す訳が無い（未コミットの変更・ローカルにしか無い commit・メインブランチに入っていないブランチなど）。訳が有れば何も止めない。
   ただし、残す訳がこの部署の頼んだ返事を待つこと（waiting）だけなら畳み、待っていたタスク番号を出す（返事は部署が畳まれても受信箱に届き、
   --todo がタスク番号で追う。--clean の一覧と --done は残す側のまま。窓口が待たないと決めて打つ手。タスク番号 d70b23）。
   また、部署の先頭を部署のブランチのほかにローカルのブランチ（控えの backup/<ブランチ> など）が持ち、未コミットの変更も stash も無ければ、
   ローカルにしか無い commit やメインブランチに入っていないブランチでも畳み、部署のブランチだけを消す（kept_here。タスク番号 bc8c0b・d70b23）。
   ただし、メインブランチに入っていないブランチでも、部署の先頭が origin のどれかのブランチに在る（同じ名前のブランチの先頭が同じか、
   ほかのブランチの先頭の祖先。origin に問い合わせて確かめる。parked_on）なら畳み、どのブランチに残っているかを出す。成果は origin のブランチに残る（中止したタスクの部署は、入れずにブランチを残せと頼まれる。--done は入れていない部署を断るので、
   依頼元が --retire で畳む。2026-10-20 に、origin に push 済みの中止した部署が「メインブランチに入っていない」で残った。タスク番号 d28a74）。
3. 会話が動いていれば、窓の attach の画面をシェルに戻し（launch.to_shell。attach が開いたままだと会話を再開させる）、claude stop で
   止め、--move と同じ回数だけ止まったかを読み戻す。一覧に処理の番号（pid）の無い会話は、動く処理が無いので止まったとみなす。
3a. --dry-run なら、2 の確かめの後で、止める会話・消す会話（部署の前の会話も）・消す場所を出して終える（何も止めず消さない）。1b の
   作業場が先に消えた部署も同じ。2026-12-12 に --retire が --dry-run を見ずに部署を畳んだ（タスク番号 7acbb6）。
4. --clean と同じ部品（clean.retire）で片付ける。部署の会話は、今の会話と、作業場で終わった前の会話（--move が前のアカウントに止めて
   残した物。clean.departments の former）を一緒に消す。

止められなかった・消せなかったときは、そのまま残し、残った訳を部署の属性 company.retire-kept に書く（--clean の一覧に出る）。
打ち直しや見直しの回りは持たない。片付けたか残したかは、会社の受信箱のログに kind retired で残す。
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import pathlib
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from kit import filex  # noqa: E402
from ports import chat, term  # noqa: E402
import cleans  # noqa: E402
import config  # noqa: E402
import gitx  # noqa: E402
import leftovers  # noqa: E402
import queuecmds  # noqa: E402
import retirelost  # noqa: E402
import retiresafe  # noqa: E402
import roster  # noqa: E402
import deliver_target  # noqa: E402
import wakenames  # noqa: E402
import wakequeue  # noqa: E402
from nodes import clean, deliver, launch, provision  # noqa: E402

if typing.TYPE_CHECKING:
    from asktypes import StartDept, Target
    from cleantypes import DeptRow, Lost
    from collections.abc import Collection, Sequence
    from companytypes import Company, Department
    from movetypes import MovedCompany
    from wiring import Ports

# 会話が止まったのを読み戻す回数（1 回ごとに ports.pause。--move と同じ）
STOP_LOOKS = 20


def retire(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept | None = None) -> int:
    """--retire。部署の行と残す訳は --clean と同じ物を使う（cleans）。task は deptstart._task（部署を立てる道。
    渡せば、per-ask の受け持ちの素の名前の部署の順番待ちをタスクごとの部署へ回す。spread）。終了の値（2 は確かめで断った）。"""
    run = _Retire(a, ports, cwd, task)
    for stage in (run.find, run.spread_queue, run.check, run.preview, run.stop, run.recheck):
        done = stage()
        if done is not None:
            return done
    return run.clean_up()


def _reason_text(row: DeptRow) -> str:
    """部署の行の残す訳の文。"""
    reason = row["reason"]
    assert reason is not None   # 消してよくない（removable が偽の）行には、残す訳が在る
    return cleans.DEPT_REASONS[reason]


class _Retire:
    """retire の 1 回の状態（畳む部署・部署の行・残す訳の見立て）と、その段。段は、続けるなら None、終えるなら終了の値を返す。
    r は今の部署の行、before は会話を止めた後の見立ての行。parked・merged・held は止める前に見た、畳んでよい訳（retire の 2）。"""

    def __init__(self, a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept | None) -> None:
        self.a, self.ports, self.cwd, self.task = a, ports, cwd, task
        self.parked: str | None = None   # 入れずに origin に残したブランチ（メインブランチに入っていないが、origin に同じ先頭が在る）
        self.merged: list[tuple[int, str]] = []   # 先頭を含むマージ済みの PR（leftovers.merged_into。ほかの部署のブランチへ squash で入った部署の成果の在りか）
        self.held: list[str] | None = None   # 部署の先頭を持つローカルのほかのブランチ（控え）

    def _target(self, companies: Sequence[Company], here: str | None) -> tuple[Target | None, str]:
        """(--retire の名前の指し先か None, 部署を引けなかったときに出す断りの文)。"""
        try:
            target = deliver_target.find_target(deliver_target.Book(companies, here), self.a.retire)
        except deliver_target.DeliverError as e:
            return None, f"止めた: {e}"
        return target, f"止めた: 「{self.a.retire}」という部署が無い（畳むのは --task が立てた畳む部署。窓口は畳まない）"

    def _leftover(self, dept: Department | None, refused: str, here: str | None, survey: roster.Survey) -> int:
        """名前で部署を引けないときの終了の値（refused は断りの文）。作業場が先に消えた部署（retirelost）の残りを探す。"""
        # 本社の名前は探さない（窓口は畳まない）
        got = None if dept else self.lost(here, survey)
        if got is None:
            print("\n".join(survey.notes + [refused]))
            return 2
        return got

    def find(self) -> int | None:
        """畳む部署を名前で探す（窓口と、設定の読めないときは断る）。"""
        a, ports = self.a, self.ports
        common = ports.git.common_dir(self.cwd)
        here = gitx.root_of(common) if common else None
        try:
            survey = roster.survey(a.config, ports)
        except term.Error as e:
            print(f"止めた: {term.NAME} を読めない（{e}）")
            return 1
        cfg, notes = survey.cfg, survey.notes
        target, refused = self._target(survey.companies, here)
        dept = target["department"] if target else None
        if not target or not dept or dept.get("head_office"):
            return self._leftover(dept, refused, here, survey)
        company = target["company"]
        if cfg is None:
            print("\n".join(notes + ["止めた: 畳むには、読める dispatch の設定が要る（会話を止めるアカウントを読む）"]))
            return 2
        self.cfg, self.notes, self.company, self.dept = cfg, notes, company, dept
        attrs = self.attrs = dept["attrs"]
        self.path = dept["path"]
        self.where = f"{company['name']}/{attrs.name or dept['branch']}"
        self.repo = config.repo_at(cfg, company["root"], ports.origin)
        root_git = ports.git.common_dir(company["root"])
        assert root_git is not None   # 部署の一覧（git の worktree）を読めた会社の代表の clone
        self.inbox = deliver.inbox_of(root_git)
        return None

    def _lost_hits(self, survey: roster.Survey) -> list[Lost]:
        """作業場が先に消えた部署（retirelost.find）のうち、宛てた名前に当たる物の並び。「会社/名前」で宛てたときは、その会社の元の
        clone の物（元の clone の分からない物も）に絞る。端末を読めなければ訳を survey の注記に足す。"""
        try:
            company_name, name = deliver_target.parse_target(self.a.retire)
        except deliver_target.DeliverError:
            return []
        try:
            found = retirelost.find(self.ports.term.workspaces(), survey.panes, survey.sessions, {acc.name: acc.config_dir for acc in survey.accounts})
        except term.Error as e:
            survey.notes.append(f"作業場が先に消えた部署を探せなかった（{term.NAME} を読めない: {e}）")
            return []
        roots = None if company_name is None else {os.path.realpath(c["root"]) for c in survey.companies
                                                   if company_name in (c["name"], os.path.basename(os.path.normpath(c["root"])))}
        return [e for e in found if (name in retirelost.names(e) or self.a.retire in retirelost.names(e))
                and (roots is None or e["root"] is None or os.path.realpath(e["root"]) in roots)]

    def lost(self, here: str | None, survey: roster.Survey) -> int | None:
        """作業場が先に消えた部署のうち、宛てた名前に当たる物（_lost_hits）を畳む。当たらなければ None、ほかは終了の値。会話の一時の
        置き場は、その部署の元の clone か、打った場所の会社の共通の .git の company/kept-tmp/ に写す。"""
        hits, notes = self._lost_hits(survey), survey.notes
        if not hits:
            return None
        if len(hits) > 1:
            listed = "、".join(f"{retirelost.title(e)} {e['path']}（会話 {'・'.join(retirelost.jobs(e)) or '無し'}）" for e in hits)
            print("\n".join(notes + [f"止めた: 作業場が先に消えた部署で「{self.a.retire}」に当たる物が 2 つ以上ある（{listed}）。"
                                       "会話の id で --retire <会話の id> と宛てる"]))
            return 2
        e = hits[0]
        source = e["root"] or here
        if not source:
            print("\n".join(notes + [f"止めた: 部署 {retirelost.title(e)} は作業場 {e['path']} が先に消えていて、元の clone が分からない。"
                                       "会話の一時の置き場を写す先を決めるため、会社の場所（本社か部署の作業場）から打ち直す"]))
            return 2
        if self.a.dry_run:
            print("\n".join(notes + [f"部署 {retirelost.title(e)}（作業場 {e['path']} は先に消えていた）を畳む見立て: 会話 "
                                       f"{'・'.join(retirelost.jobs(e)) or '無し'} を止めて消し、端末の作業場 {e['workspace'] or '無し'} を閉じる"
                                       "（--dry-run なので何もしていない）"]))
            return 0
        return self._retire_lost(e, source, notes)

    def _retire_lost(self, e: Lost, source: str, notes: list[str]) -> int:
        """作業場が先に消えた部署 e を畳み、ログに残して言う。終了の値。source は会話の一時の置き場を写す元の clone。"""
        ports = self.ports
        common = ports.git.common_dir(source)
        assert common is not None   # 端末が持つ元の clone か、打った場所の会社の代表の clone
        inbox = deliver.inbox_of(common)
        ok, detail = retirelost.retire(e, source, ports)
        deliver.log(inbox, {"kind": "retired", "at": ports.now(), "name": retirelost.title(e), "path": e["path"], "lost": True,
                            "status": "done" if ok else "kept", "detail": detail})
        where = f"部署 {retirelost.title(e)}（作業場 {e['path']} は先に消えていた）"
        print("\n".join(notes + [f"{where}を畳んだ" + (f"（{detail}）" if detail else "") if ok else f"{where}は残した（{detail}）"]))
        return 0 if ok else 1

    def row(self, assume_stopped: Collection[str] = ()) -> DeptRow | None:
        """部署の行（cleans._department_rows の並びのうち、この部署の作業場の物）。無ければ None。"""
        got, notes = cleans._department_rows(self.cfg, self.repo, self.ports, self.ports.places(self.repo), assume_stopped)
        self.notes += notes
        return next((r for r in got if filex.same(r["path"], self.path)), None)

    def kept(self, why: str, code: int = 1) -> int:
        """残した訳を属性 company.retire-kept とログに書いて出す（--dry-run なら出すだけ）。code。"""
        if self.a.dry_run:
            print("\n".join(self.notes + [f"部署 {self.where} は畳まない見立て（{why}。--dry-run なので何も書いていない）"]))
            return code
        try:
            provision.mark(self.path, self.company["root"], {wakenames.RETIRE_KEPT: why}, self.ports.git)
        except (gitx.GitError, OSError):  # noqa: S110
            pass   # 属性に書けなくても、ログと出力には残す
        deliver.log(self.inbox, {"kind": "retired", "at": self.ports.now(), "name": self.attrs.name, "path": self.path,
                                 "status": "kept", "detail": why})
        print("\n".join(self.notes + [f"部署 {self.where} は残した（{why}）"]))
        return code

    def gone(self) -> int:
        """作業場がもう無い。0。"""
        print("\n".join(self.notes + [f"部署 {self.where} はもう無い（作業場 {self.path} が消えている。同じ部署を畳むほかの回が先に畳んだか、"
                                       "手で消した。ほかの回が畳んだなら、ログの retired の行に残る）"]))
        return 0

    def queued(self) -> bool | None:
        """順番待ちにタスクが在るか。作業場がもう無ければ None（同じ部署を畳む回が 2 つ重なり、先の回が消した。2026-10-30 に
        example-app で、--done の後の裏の --retire が git_dir の None で落ちた。タスク番号 bc8c0b）。"""
        place = self.ports.git.git_dir(self.path)
        return None if place is None and not os.path.isdir(self.path) else bool(wakequeue.queued(self.inbox, place or self.path))

    def spread_queue(self) -> None:
        """per-ask の受け持ちの素の名前で立った部署なら、順番待ちをタスクごとの部署へ回す（retire の 1a）。"""
        duty = deliver_target.stray_duty(self.company, self.dept)
        if duty and self.task is not None and os.path.isdir(self.path) and not self.a.dry_run:
            place = self.ports.git.git_dir(self.path)
            if place:
                spread(self.a, self.ports, Duty(self.company, duty), wakequeue.queued(self.inbox, place), self.task)
        return None

    def _rowless(self) -> int:
        """部署の行を引けないときの終わり方。作業場が消えていれば gone、在れば残す。"""
        if not os.path.isdir(self.path):
            return self.gone()
        return self.kept("片付けの候補にならない（会話の属性 company.session も company.job も無いか、会話の一覧を読めない）", 2)

    def check(self) -> int | None:
        """止める前に確かめる（retire の 2）。部署の行と止めた後の見立てを読み、残す訳が在れば残す。"""
        attrs = self.attrs
        # 会話の id。長い id（company.session）が無い部署は短い id（company.job）で見分ける（clean.departments と同じ。roster.talk_id の short）
        talk, _ = roster.talk_id(self.dept, short=True)
        self.talk = [talk] if talk else []
        try:
            r, before = self.row(), self.row(self.talk)   # before は、会話を止めた後の見立て
        except term.Error as e:
            return self.kept(f"worktree を読めない: {e}")
        ask = attrs.ask
        if r is None or before is None:
            return self._rowless()
        self.r, self.before = r, before
        if ask and attrs.delivered != ask:
            return self.kept(f"結果報告していないタスク（タスク番号 {ask}）が在る", 2)
        done = self._reason_ok(before)
        if done is not None:
            return done
        waiting = self.queued()
        if waiting is None:
            return self.gone()
        if waiting:
            return self.kept("順番待ちにタスクが在る（待ち受けが渡す次のタスクを済ませてから畳む）", 2)
        return None

    def _reason_ok(self, before: DeptRow) -> int | None:
        """止めた後の見立ての残す訳が、畳んでよい物か（控え・回答待ち・origin に残したブランチ）。残すなら終了の値、畳めるなら None。"""
        self.held = retiresafe.kept_here(before, self.ports)
        if self.held or before["reason"] == "waiting":
            pass   # 回答待ちだけが残す訳なら畳む（返事は受信箱に届き、--todo で追える。--clean の一覧と --done は残す）
        elif before["reason"] == "not_merged":
            self.merged = leftovers.merged_into(self.path, self.attrs, self.ports.git, self.ports.gh)
            self.parked, why = retiresafe.on_origin(before, self.ports.git, self.merged)
            if why is not None:
                return self.kept(why, 2)
        elif not before["removable"]:
            return self.kept(_reason_text(before), 2)
        return None

    def preview(self) -> int | None:
        """--dry-run なら、止める会話・消す会話と場所を出して 0（何も止めず消さない）。ほかは None。"""
        if not self.a.dry_run:
            return None
        r = self.before
        talks = [i for i in [x.get("id") or x.get("sessionId") for x in r.get("former") or []] + [r.get("session")] if i]
        stop = f"会話 {self.r['session']} を止め、" if self.r["reason"] == "running" else ""
        print("\n".join(self.notes + [f"部署 {self.where} を畳む見立て: {stop}会話 {'・'.join(talks) or '無し'} を消し、"
                                       f"作業場 {self.path} とローカルのブランチ {r['branch'] or '-'} を消す（--dry-run なので何もしていない）"]))
        return 0

    def stop(self) -> int | None:
        """会話が動いていれば、窓をシェルに戻して止め、止まったのを読み戻し、止めた後の行をもう一度確かめる（retire の 3）。"""
        if self.r["reason"] != "running":
            return None
        for pane in self.dept["panes"]:
            if not launch.to_shell(pane["pane_id"], self.ports.term, self.ports.pause):
                return self.kept(f"窓 {pane['pane_id']} をシェルに戻せない（{launch.front_note(pane['pane_id'], self.ports.term)}）")
        session = self.r["session"]
        assert session is not None   # 動いている（running）と見た会話は、一覧に id が在る
        ok, said = self.ports.stop_session(self.r["config_dir"], session)
        if not ok:
            return self.kept(f"会話 {session} を止められない（{said}）")
        done = self._wait_stopped()
        return self._still_foldable() if done is None else done

    def _still_foldable(self) -> int | None:
        """会話を止めた後の行を見直し、止める間に畳めなくなっていれば残して終了の値、ほかは None。"""
        r, before = self.r, self.before
        waiting = self.queued()
        if waiting is None:
            return self.gone()
        if waiting:
            return self.kept("会話を止めたが、止める間に順番待ちにタスクが積まれた（部署の会話を起動し直すまで渡らない。--tree の部署の行に件数が出る）")
        same = r["pr_head"] == before["pr_head"] and r["branch"] == before["branch"]
        if (not r["removable"] and r["reason"] != "waiting" and not (self.parked and r["reason"] == "not_merged" and same)
                and not (self.held and same)):
            return self.kept(f"会話を止めたが、{_reason_text(r)}")
        return None

    def _reread(self, assume_stopped: Collection[str] = ()) -> int | None:
        """止めた後の行を読み直す（self.r を書き替える）。読めないか、行が無くなっていれば、残して終了の値、ほかは None。"""
        try:
            r = self.row(assume_stopped)
        except term.Error as e:
            return self.kept(f"会話を止めた後に worktree を読めない: {e}")
        if r is None:
            return self.kept("会話を止めた後、片付けの候補に見えない")
        self.r = r
        return None

    def _wait_stopped(self) -> int | None:
        """止めた会話の行を、止まるまで STOP_LOOKS 回まで読み戻す（self.r を書き替える）。読めなければ残して終了の値、ほかは None。"""
        for _ in range(STOP_LOOKS):
            done = self._reread()
            if done is not None:
                return done
            if self.r["reason"] != "running":
                break
            if not self.r.get("pid"):
                # 一覧に処理の番号が無い: 動く処理は無く、記録の state だけが working のまま残った（2026-10-19、2.1.303。予約した
                # 繰り返しの仕事〔session_cron〕を残して終わった会話は、claude stop の後も working と出続け、7 回残された）
                return self._reread(self.talk)
            self.ports.pause()
        return None

    def recheck(self) -> int | None:
        """消す直前に、畳んでよい訳（控え・origin に残したブランチ）をもう一度見る。"""
        r = self.r
        if r["removable"] or r["reason"] == "waiting":
            self.parked = self.held = None   # 止める間にメインブランチに入った（か、残す訳が回答待ちだけになった）
        elif self.held:
            # 止める間に控えのブランチを消されていないか・ローカルの作業が足されていないかを、消す直前に見直す
            self.held = retiresafe.kept_here(r, self.ports)
            if not self.held:
                return self.kept(f"会話を止めたが、{_reason_text(r)}")
        elif self.parked:
            # 止めるのを待つ間に origin のブランチが書き換わっていないかを、消す直前に問い直す（ローカルの控えとの比べでは分からない）
            self.parked, why = retiresafe.on_origin(r, self.ports.git, self.merged)
            if why is not None:
                return self.kept(f"会話を止めたが、{why}")
        return None

    def clean_up(self) -> int:
        """--clean と同じ部品で片付け（retire の 4）、畳んでよいとした訳を添えてログに残す。終了の値。"""
        r, parked, held, ports = self.r, self.parked, self.held, self.ports
        main = retiresafe.main_of(self.path, ports.git) if parked else None   # 片付けで作業場が消えると、そこでは問えない
        got = clean.retire(r, self.repo.source, provision.label(self.repo, r["branch"]),
                           clean.Removers(ports.term, ports.git, chat, ports.account_env))
        if not got["removed"]:
            return self.kept(f"片付けられなかった: {got['detail']}")
        if r["reason"] == "waiting":
            note = (f"この部署が頼んだ返事（タスク番号 {'・'.join(r['waiting'])}）は待たずに畳んだ。返事は受信箱に届き、"
                    "--todo で追える")
            got["detail"] = f"{note}。{got['detail']}" if got["detail"] else note
        elif held:
            note = f"部署の先頭 {(r['pr_head'] or '-')[:9]} はローカルのブランチ {'・'.join(held)} に残した（部署のブランチ {r['branch'] or '-'} だけを消した）"
            got["detail"] = f"{note}。{got['detail']}" if got["detail"] else note
        elif parked:
            note = (f"ブランチ {parked} はメインブランチに入れずに origin に残した" if parked == r["branch"]
                    else f"部署の先頭は origin の {parked} に入っている（"
                    + ("ローカルの控えが古かった）" if parked == main else "メインブランチへはまだ）"))
            got["detail"] = f"{note}。{got['detail']}" if got["detail"] else note
        deliver.log(self.inbox, {"kind": "retired", "at": ports.now(), "name": self.attrs.name, "path": self.path,
                                 "status": "done", "detail": got["detail"]})
        print("\n".join(self.notes + [f"部署 {self.where} を畳んだ" + (f"（{got['detail']}）" if got["detail"] else "")]))
        return 0


@dataclasses.dataclass(frozen=True)
class Duty:
    """会社 company の、名前 name の受け持ち（会社の形の [[skills]]）。名前は会社の中でだけ決まるので、組で宛てる。"""
    company: MovedCompany
    name: str

    @property
    def address(self) -> str:
        """宛先の形「会社/受け持ち」。"""
        return f"{self.company['name']}/{self.name}"


def spread(a: argparse.Namespace, ports: Ports, duty: Duty, items: Sequence[wakequeue.Found], task: StartDept) -> int:
    """per-ask の受け持ち duty の素の名前で立った部署（deliver_target.stray_duty）の順番待ち items を、1 件ずつ <会社>/<受け持ち> へ
    頼み直す（--take <タスク番号> --ask <会社>/<受け持ち> と同じ。タスク番号と依頼元はそのまま）。タスクは素の名前の部署を飛ばすので
    （deliver_target.find_target の ask）、1 件ごとに「<受け持ち>：<タスク番号の終わり 6 字>」の部署が立って並んで動く。前の版の周期の起動が
    素の名前で立てた部署は、後から同じ受け持ちへ頼んだ物を順番待ちに積み、1 本ずつしか流さず、順番待ちが在るので --retire も断った
    （2026-11-11 の my_notes の『調べもの』で 7 件。タスク番号 36ea2a）。回せなかった件は元の順番待ちに戻り、--retire はそれを理由に残す。
    回した件の数を返す（各件のタスクの行は --take と同じに出す）。"""
    if not items:
        return 0
    print(f"部署は per-ask の受け持ち「{duty.name}」の素の名前で立った物なので、順番待ちの {len(items)} 件をタスクごとの部署へ回す")
    moved = 0
    for item in items:
        ns = argparse.Namespace(**{**vars(a), "take": item.get("id"), "ask": duty.address, "task": None,
                                   "branch": None, "text": None, "brief": None, "role": None, "persistent": False,
                                   "forward": False, "retire": None, "dry_run": False})
        rc = queuecmds.take(ns, ports, duty.company["root"], task)
        moved += rc == 0
        print(f"- タスク番号 {item.get('id')}: " + ("回した" if rc == 0 else f"終了の値 {rc}（タスクが届いたか・元の順番待ちに戻ったかは上の出力を見る）"))
    return moved
