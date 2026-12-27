"""受け持ちの起動方法（[skills.start]）: フィールドの読み（start ノード・tree）と、--start・--due を入口から。
git（tests/fakegit.py）・herdr・claude は偽物で回す。部署は worlds.FlowWorld の always の部署「調べ」（役 調べ役）。"""

from __future__ import annotations

import argparse
import os
import pathlib
import typing
import unittest
import unittest.mock

from taskcore.ids import AskId
from .portstubs import swap
from .deliver_cases import GOOD
from .worlds import FlowWorld
from .deliver_cases import dept_row
import askflow
import asknew
import deliver_target
import starts
import wakequeue
from nodes import deliver, provision, start, tree
from .typed import company, given, skill, start_of

if typing.TYPE_CHECKING:
    from asktypes import GoalRule, StartDept
    from taskcore.viewtypes import LogRow
    from wiring import Ports


def shape_text(start_table: str, role_line: str = 'lifetime = "always"', name: str = "調べ") -> str:
    return f"""
[[roles]]
name = "調べ役"
{role_line}

[[skills]]
id = "survey"
name = "{name}"
role = "調べ役"
[skills.start]
{start_table}
"""


class Fields(unittest.TestCase):
    def test_start_is_read_from_the_skill(self) -> None:
        problems: list[str] = []
        got = tree._skills([{"name": "業務改革", "role": "作業",
                             "start": {"every": "7d", "report_to": "社長室", "brief": "docs/reform.md", "by": ["社長室"]}}],
                           "/c.toml", problems)
        self.assertEqual(problems, [])
        self.assertEqual(got[0]["start"], {"report_to": "社長室", "brief": "docs/reform.md", "text": None, "every": "7d",
                                           "by": ["社長室"]})

    def test_a_bad_start_is_dropped_with_every_reason(self) -> None:
        problems: list[str] = []
        got = tree._skills([{"name": "x", "start": {"every": "1y", "text": "a", "brief": "b", "by": "社長室"}}], "/c.toml", problems)
        self.assertIsNone(got[0]["start"])
        for want in ("report_to", "どちらか 1 つ", "every は数と単位", "by は会話の名前の並び"):
            self.assertIn(want, problems[0])

    def test_due_counts_from_the_last_sent_start_and_catches_up_once(self) -> None:
        st = start_of("2h")
        records: list[LogRow] = [{"kind": "start", "skill": "x", "status": "sent", "at": 100},
                   {"kind": "start", "skill": "x", "status": "failed", "at": 5000},
                   {"kind": "start", "skill": "y", "status": "sent", "at": 9000}]
        last = start.last_started(records, "x")
        self.assertEqual(last, 100)
        self.assertFalse(start.due(st, last, 100 + 7199))
        self.assertTrue(start.due(st, last, 100 + 7200 * 5))   # 過ぎた回が幾つ有っても、起動するのは今の 1 回
        self.assertTrue(start.due(st, None, 0))
        self.assertFalse(start.due(start_of(None), None, 0))   # 周期の無い物はコマンドでだけ起動する

    def test_branch_of_a_started_department(self) -> None:
        self.assertEqual(start.branch(skill("x", id="Org_Reform"), AskId("20261017-010203-a1b2c3")), "work/org-reform-a1b2c3")
        self.assertEqual(start.branch(skill("x"), AskId("20261017-010203-a1b2c3")), "work/start-a1b2c3")


class Start(FlowWorld):
    def seated(self, text: str, name: str = "社長室", **attrs: str) -> None:
        """会社の形 text を置き、本社に名付いた窓口 name（役 相談）を居させる（report_to と by が指す会話）。"""
        provision.mark(self.src, self.src, {"name": name, "role": "相談", "lifecycle": "persistent", **attrs}, self.g)
        self.shape(text)

    def starts(self) -> list[LogRow]:
        return [r for r in deliver.records(self.inbox) if r.get("kind") == "start"]

    def test_start_asks_the_resident_department_and_reports_to_report_to(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        self.seated(shape_text('report_to = "社長室"\ntext = "部署の作りを見直す"'))
        rc, out = self.main(self.src, "--start", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertIn("起動した: ", out)
        self.assertEqual(self.prompts(), [])   # 立っている部署の窓には打たず、順番待ちに積む（タスク番号 d70b23）
        self.take_queued()
        attrs = self.g.worktree_attrs(self.place)
        self.assertEqual((attrs["boss"], attrs.get("boss-session")), ("社長室", None))   # 起動した会話でなく report_to に返る
        self.assertEqual(attrs["boss-inbox"], self.inbox)
        brief = next(r["file"] for r in deliver.records(self.inbox) if r.get("kind") == "ask")
        with open(given(brief), encoding="utf-8") as f:
            self.assertIn("受け持ち「調べ」の起動方法（[skills.start]）で、コマンド（desk）が出したタスクです。", f.read())
        (rec,) = self.starts()
        self.assertEqual((rec["skill"], rec["status"], rec["report_to"]), ("調べ", "sent", "社長室"))

    def test_start_of_a_duty_taken_per_ask_still_goes_to_the_department_of_the_duty_name(self) -> None:
        # per_ask = true（タスクごとの部署）の受け持ちでも、[skills.start] の起動は今までどおり受け持ちの名前の部署（調べ）へ頼む
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"').replace(
            'role = "調べ役"\n[skills.start]', 'role = "調べ役"\nlifetime = "per-ask"\n[skills.start]'))
        rc, out = self.main(self.src, "--start", "調べ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.prompts(), [])
        self.take_queued()
        self.assertNotIn("タスクごとに別の部署", out)
        self.assertEqual(self.g.worktree_attrs(self.place)["boss"], "社長室")

    def test_start_of_a_duty_taken_per_ask_raises_a_department_of_its_own_name(self) -> None:
        # 受け持ちの名前の always の部署が無ければ、per-ask の起動はタスクと同じく「<受け持ち>：<タスク番号の終わり 6 字>」で部署を立てる。
        # 前は素の名前「調べ」で立て、後のタスクがみなその部署の順番待ちに積まれた（タスク番号 36ea2a）
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"').replace(
            'role = "調べ役"\n[skills.start]', 'role = "調べ役"\nlifetime = "per-ask"\n[skills.start]'))
        provision.mark(self.place, self.src, {"name": "調べ：abc123"}, self.g)   # 素の名前の部署は無く、ふつうのタスクの部署が立っている
        seen = []

        def send(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept, goal: GoalRule | None = None) -> asknew.Asked:
            seen.append((a.task, a.branch, a.ask_id))
            return asknew.Asked(0, a.ask_id, {"company": "src", "name": a.task, "role": "調べ役"})
        with swap(askflow, "send", askflow.send)(send):
            rc, out = self.main(self.src, "--start", "調べ")
            self.assertEqual(rc, 0, out)
            ((name, branch, ask_id),) = seen
            self.assertEqual((name, branch), (f"調べ：{ask_id[-6:]}", f"work/survey-{ask_id[-6:]}"))
            self.assertIn(f"起動した: src/調べ：{ask_id[-6:]}（", out)
            self.assertEqual([r["id"] for r in self.starts()], [ask_id])
            # 前の起動の部署が立っている間は、次の回を起動しない（concurrencyPolicy: Forbid）
            provision.mark(self.place, self.src, {"name": name}, self.g)
            rc, out = self.main(self.src, "--start", "調べ")
            self.assertEqual(rc, 2, out)
            self.assertIn("前の回の部署がまだ立っている", out)
        self.assertEqual(len(seen), 1)

    def test_by_limits_who_may_start_by_command(self) -> None:
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"\nby = ["社長室"]'))
        rc, out = self.main(self.src, "--start", "調べ", "--from-name", "段取り")
        self.assertEqual(rc, 2, out)
        self.assertIn("コマンドで起動できるのは 社長室（会社の形の by）。打った会話は 段取り", out)
        self.assertEqual(self.prompts(), [])
        rc, out = self.main(self.src, "--start", "調べ", "--from-name", "段取り", "--dry-run")   # 試し打ちは止めずに先まで見立てる
        self.assertEqual(rc, 2, out)   # 終了の値は本当に打った時と同じ
        self.assertIn("本当に打てばここで止まる", out)
        self.assertIn("起動する: ", out)

    def test_by_lets_a_namesake_in_another_company_through_only_when_it_is_the_one_written(self) -> None:
        # 打った会話は名前だけで比べるので、by の名前がほかの会社の会話を指すとき、打った場所の会社に居る同じ名前の会話は通さない
        mine = company("a", "/r/a", dept_row(name="相談", role="相談", lifecycle="persistent", path="/r/a-w"))
        theirs = company("b", "/r/b", dept_row(name="相談", role="統括", lifecycle="persistent", path="/r/b-w"))
        book = deliver_target.Book([mine, theirs], "/r/a")
        self.assertIsNotNone(starts._refusal("調べ", ["b/統括"], "相談", book, "/r/a/.git"))
        self.assertIsNone(starts._refusal("調べ", ["b/統括"], "相談", book, "/r/b/.git"))

    def test_a_person_outside_claude_code_may_always_start(self) -> None:
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"\nby = ["社長室"]'))
        self.ports.env = {}
        rc, out = self.main(self.src, "--start", "調べ", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("起動する: ", out)
        self.assertIn("コマンド（人）", out)

    def test_a_one_off_skill_is_not_started_while_the_last_run_stands(self) -> None:
        self.shape(shape_text('report_to = "社長室"\ntext = "見直す"\nevery = "1d"', role_line=""))
        rc, out = self.main(self.src, "--start", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("前の回の部署がまだ立っている", out)
        self.assertEqual((self.prompts(), self.starts()), ([], []))

    def test_due_starts_only_what_is_due(self) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"\nevery = "1d"'))
        rc, out = self.main(self.src, "--due")
        self.assertEqual(rc, 0, out)
        self.assertIn("起動した: ", out)
        self.assertIn("周期（1d ごと）", out)
        rc, out = self.main(self.src, "--due")   # 起動したばかりなので、まだ来ていない
        self.assertEqual(rc, 0, out)
        self.assertIn("周期の来た受け持ちも、見る時の来たリマインダーも無い", out)
        self.assertEqual(len(self.starts()), 1)

    def test_ask_and_deliver_run_due_in_the_back(self) -> None:
        # 周期を刻むのはタスクと結果報告: 通った --ask と --deliver の後に、--due を切り離して打つ（段取りの打ち忘れで点検が止まらない）
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて", "--dry-run")
        self.assertEqual((rc, self.ports.spawned), (0, []), out)   # 試し打ちは打たない
        rc, out = self.main(self.src, "--ask", "調べ", "--text", "調べて")
        self.assertEqual(rc, 0, out)
        self.take_queued()
        ((argv, cwd, log, env),) = self.ports.spawned
        self.assertEqual((argv[1:], cwd), ([starts.DISPATCH_PY, "--due", "--config", self.cfg], self.src))
        self.assertEqual(log, os.path.join(self.inbox, "due.log"))
        # 打った会話の印は渡さない（渡すと、打った部署自身の受け持ちを起動するタスクが「宛先はこの会話自身」で止まる）。会話の印でない
        # 環境の値（試験の世界が一時の場所に向けた XDG_STATE_HOME）はそのまま渡す
        self.assertEqual(env, {"XDG_STATE_HOME": self.ports.env["XDG_STATE_HOME"]})
        summary = pathlib.Path(self.root).parent / "summary.md"
        summary.write_text(GOOD, encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.ports.spawned), 2)
        with open(log, encoding="utf-8") as f:
            heads = [x.split(" ", 2)[2] for x in f.read().splitlines()]
        self.assertEqual(heads, ["タスクの後", "結果報告の後"])
        summary.write_text("## 結論\n直した。\n", encoding="utf-8")
        rc, out = self.main(self.place, "--deliver", str(summary))   # 送らなかった結果報告（項目が足りない）の後は打たない
        self.assertEqual((rc, len(self.ports.spawned)), (2, 2), out)

    def test_due_in_the_back_does_not_inherit_the_callers_effort_or_job(self) -> None:
        # 打った会話の effort を渡すと、effort = "inherit" の受け持ちが最後に頼んだ会話の effort で起動する（OS の予定から打つ --due と変わる）
        self.ports.env = {"CLAUDE_EFFORT": "max", "CLAUDE_JOB_DIR": "/jobs/abc", "LANG": "C"}
        starts.due_later(argparse.Namespace(config=self.cfg), self.ports, self.src, "タスク")
        ((_, _, _, env),) = self.ports.spawned
        self.assertEqual(env, {"LANG": "C"})

    def test_due_skips_a_company_another_due_is_counting(self) -> None:
        # 裏の --due が 2 つ並ぶと、会社の錠を持つ方だけが数えて起動し、もう一方は待たずにその会社を飛ばす（同じ受け持ちを 2 度
        # 起動せず、待つ処理も積まない）
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        self.seated(shape_text('report_to = "社長室"\ntext = "見直す"\nevery = "1d"'))
        with starts._due_lock(self.inbox) as got:
            self.assertTrue(got)
            rc, out = self.main(self.src, "--due")
        self.assertEqual(rc, 0, out)
        self.assertIn("はほかの --due が数えている", out)
        self.assertEqual((self.starts(), self.prompts()), ([], []))
        rc, out = self.main(self.src, "--due")   # 錠が外れれば数える
        self.assertIn("起動した: ", out)
        self.assertEqual(len(self.starts()), 1)

    def test_a_report_to_that_points_at_no_talk_starts_nothing(self) -> None:
        # 引けない名前のまま起動すると、結果報告は誰の待ち受けも拾わない宛先に置かれる。起動する道のどれも、頼む前に止まる
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        for report_to in ("居ない名", "src/居ない名", "開いていない会社/社長室"):
            self.seated(shape_text(f'report_to = "{report_to}"\ntext = "見直す"\nevery = "1d"'))
            for argv in (["--start", "調べ"], ["--start", "調べ", "--dry-run"], ["--due"]):
                with self.subTest(report_to=report_to, argv=argv):
                    rc, out = self.main(self.src, *argv)
                    self.assertEqual(rc, 1, out)
                    self.assertIn(f"結果報告を返す先「{report_to}」（会社の形の report_to）を引けない", out)
                    self.assertNotIn("起動する: ", out)
        self.assertEqual((self.starts(), wakequeue.queued(self.inbox, self.g.admin_dir(self.place))), ([], []))

    def test_report_to_and_by_follow_a_talk_whose_name_changed(self) -> None:
        # --ask の宛先と同じく、会話の前の名前・役の名前・役の前の名前でも今の会話に当たり、結果報告は今の名前に返る
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.g)
        role = '[[roles]]\nname = "相談"\nlifetime = "always"\nformer_names = ["段取り"]\n'
        for written in ("社長室", "前の社長室", "相談", "段取り", "src/段取り"):
            with self.subTest(written=written):
                self.seated(role + shape_text(f'report_to = "{written}"\ntext = "見直す"\nby = ["{written}"]'),
                            **{"former-names": '["前の社長室"]'})
                rc, out = self.main(self.src, "--start", "調べ", "--from-name", "社長室", "--dry-run")
                self.assertEqual(rc, 0, out)
                self.assertIn("結果報告は 社長室 に返す", out)
                self.assertEqual(self.main(self.src, "--start", "調べ", "--from-name", "ほかの会話", "--dry-run")[0], 2)

    def test_the_tree_names_the_written_talks_it_cannot_find(self) -> None:
        self.seated('desk = "src/居ない窓口"\n' + shape_text('report_to = "居ない名"\ntext = "見直す"\nby = ["居ない名", "社長室", "desk"]'))
        rc, out = self.main(self.src, "--tree")
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, "会社の形に書いた会話の名前「src/居ない窓口」を引けない（.*書いた所: desk。")
        self.assertRegex(out, "会社の形に書いた会話の名前「居ない名」を引けない（.*書いた所: 受け持ち「調べ」の report_to・受け持ち「調べ」の by。")
        self.assertEqual(out.count("会社の形に書いた会話の名前"), 2, out)   # 名前ごとに 1 行。引ける 社長室 と、部署でない開いている会話 desk は出さない

    def test_skill_without_start_cannot_be_started(self) -> None:
        self.shape('[[roles]]\nname = "調べ役"\n[[skills]]\nname = "調べ"\nrole = "調べ役"\n')
        rc, out = self.main(self.src, "--start", "調べ")
        self.assertEqual(rc, 2, out)
        self.assertIn("起動方法（[skills.start]）の有る受け持ち「調べ」が無い", out)


if __name__ == "__main__":
    unittest.main()
