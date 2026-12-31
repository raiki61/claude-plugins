"""部署に足す役の文の字数を、main へ入れる前に測る検査（rolesize）。"""

import contextlib
import io
import json
import os
import pathlib
import unittest
from unittest import mock

from .portstubs import swap
from . import DISPATCH, fakegit, scratch, write
import installed
import claudex
import role_hook
import rolesize
from nodes import deliver, provision

SHAPE = '''
name = "試しの会社"
default_role = "担当"
desk_role = "窓口"
shared_instructions = "{shared}"

[[skills]]
name = "調べ"
description = "{duty}"
role = "担当"
lifetime = "until-idle"

[[skills]]
name = "直し"
description = "直す。"
role = "担当"
lifetime = "per-ask"

[[roles]]
name = "担当"
instructions = "{body}"

[[roles]]
name = "窓口"
instructions = "{desk}"

[[roles]]
name = "書き手"
instructions = "{writer}"

[[roles]]
name = "見張り"
machine = true
instructions = "{machine}"
'''
LONG = "長" * claudex.CONTEXT_LIMIT


def shape(**long: str) -> str:
    return SHAPE.format(**{**dict.fromkeys(("shared", "duty", "body", "desk", "writer", "machine"), "短い。"), **long})


def placed(text: str, folder: str = "repo") -> str:
    """会社の形 text を置いた、名前が folder のフォルダ。"""
    root = str(pathlib.Path(scratch()) / folder)
    write(pathlib.Path(root) / ".claude" / "company.toml", text)
    return root


def measured(text: str) -> tuple[int, str]:
    """会社の形 text を置いたフォルダで検査を走らせた (終わりの値, 出力)。"""
    root = placed(text)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = rolesize.main([root])
    return code, out.getvalue()


def flagged(said: str) -> list[str]:
    """線を超えたと名指された見出しの並び。"""
    return [x[2:].split(":")[0] for x in said.splitlines() if x.startswith("- ")]


class RoleSize(unittest.TestCase):
    def test_a_shape_within_the_line_passes_and_lists_every_seat(self) -> None:
        code, said = measured(shape())
        self.assertEqual((code, flagged(said)), (0, []))
        for label in ("受け持ち 調べ（役 担当）", "受け持ち 直し（役 担当）", "役 書き手", "窓口（役 窓口）"):
            self.assertIn(label, said)
        self.assertNotIn("見張り", said)   # 機械だけの役は会話を持たない

    def test_each_part_over_the_line_stops_and_names_the_seats_it_reaches(self) -> None:
        duties = ["受け持ち 調べ（役 担当）", "受け持ち 直し（役 担当）"]
        for part, want in (("duty", duties[:1]), ("body", duties), ("shared", [*duties, "役 書き手", "役 PR"]), ("writer", ["役 書き手"]),
                           ("desk", ["窓口（役 窓口）"])):
            with self.subTest(part):
                code, said = measured(shape(**{part: LONG}))
                self.assertEqual((code, flagged(said)), (1, want))
        self.assertEqual(measured(shape(machine=LONG))[0], 0)

    def test_defaults_the_shape_leaves_out_are_measured_as_they_are_started(self) -> None:
        # 役を 1 つも書かない会社にも既定の役・PR・窓口の会話が立ち、共通の本文は部署だけに足される
        code, said = measured(f'shared_instructions = "{LONG}"')
        self.assertEqual((code, flagged(said)), (1, ["役 作業", "役 PR"]))
        # role の無い受け持ちは既定の役で立つので、受け持ちの説明と役の本文を足して数える
        half = "長" * (claudex.CONTEXT_LIMIT // 2)
        duty = f'[[skills]]\nname = "調べ"\ndescription = "{half}"\n[[roles]]\nname = "作業"\ninstructions = "{half}"\n'
        code, said = measured(duty)
        self.assertEqual((code, flagged(said)), (1, ["受け持ち 調べ（役 作業）"]))

    def test_a_role_that_is_both_the_desk_and_the_default_is_measured_as_a_department_too(self) -> None:
        both = shape(shared=LONG).replace('default_role = "担当"', 'default_role = "窓口"')   # 共通の本文は部署だけに足される
        code, said = measured(both)
        self.assertEqual((code, flagged(said)),
                         (1, ["受け持ち 調べ（役 担当）", "受け持ち 直し（役 担当）", "役 窓口", "役 書き手", "役 PR"]))

    def test_the_count_does_not_depend_on_the_folder_name(self) -> None:
        unnamed = shape().replace('name = "試しの会社"\n', "", 1)
        short, long = (rolesize.measure(placed(unnamed, folder)) for folder in ("r", "r" * 60))
        self.assertEqual(short, long)

    def test_the_line_itself_passes_and_one_more_character_stops(self) -> None:
        root = placed(shape(writer="長"))
        base = dict(rolesize.measure(root)[0])["役 書き手"]
        room = rolesize.LINE - base + 1
        self.assertEqual([measured(shape(writer="長" * n))[0] for n in (room, room + 1)], [0, 1])

    def test_the_count_does_not_depend_on_where_the_plugin_is_installed(self) -> None:
        here = measured(shape())
        with mock.patch.object(installed, "RUN", "/x/python3 /a/much/longer/place/" + "p" * 300 + "/dispatch.py"):
            self.assertEqual(measured(shape()), here)

    def test_an_unreadable_shape_stops(self) -> None:
        for text in ("name = ", shape() + "\n[[roles]]\ninstructions = 1\n"):
            with self.subTest(text[-20:]):
                self.assertEqual(measured(text)[0], 1)

    def started(self, text: str, desk: bool = False, parked: int = 0) -> str:
        """会社の形 text の部署「調べ」か窓口（desk）の会話の始まりに、フックが出した文（パスは見本に置き換える）。parked は保留のタスクの件数。
        窓口は /clear の後の会話で、席を引き継いだ行も付く。"""
        g, src, root = fakegit.world()
        fakegit.wire(self, g, role_hook)
        place = src if desk else g.add_worktree(str(pathlib.Path(root) / "dept"), "dept/a", "origin/main")
        write(pathlib.Path(src) / ".claude" / "company.toml", text)
        name, role = ("窓口", "窓口") if desk else ("調べ", "担当")
        asks = [{"id": f"20261227-161046-{i:06x}", "boss": "依頼元" * 5, "why": "持ち主の\n答え待ち。" * 40} for i in range(parked)]
        # 窓口は、属性の会話と同じ処理（pid。フックは会話の処理の子で走る）の、id の替わった会話
        provision.mark(place, src, {"role": role, "name": name, "session": "s0" if desk else "s1", "pid": str(os.getpid()) if desk else None,
                                    "lifecycle": None if desk else "ephemeral", deliver.PARKED: json.dumps(asks, ensure_ascii=False) if asks else None}, g)
        env = {"WORKS_DISPATCH_CONFIG": str(pathlib.Path(root).parent / "conf" / "dispatch.toml"), "TMPDIR": scratch(),
               "CLAUDE_JOB_DIR": scratch(), "CLAUDE_ENV_FILE": f"{scratch()}/env"}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), swap(role_hook, "put_tmpdir", role_hook.put_tmpdir)(lambda *_: rolesize.SAMPLE_TMP), \
                mock.patch.object(installed, "RUN", rolesize.SAMPLE_RUN):
            role_hook.main(io.StringIO(json.dumps({"cwd": place, "session_id": "s1", "source": "clear" if desk else "startup"})), env)
        said: str = json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]
        return said

    def test_the_count_is_the_text_the_hook_really_adds(self) -> None:
        # 会話の始まりにフックが出した文と、パスを見本に置き換えた字数が同じ
        for label, desk in (("受け持ち 調べ（役 担当）", False), ("窓口（役 窓口）", True)):
            with self.subTest(label):
                self.assertIn(f"{label} {len(self.started(shape(), desk)):,}", measured(shape())[1])

    def test_a_shape_on_the_line_stays_within_the_hook_limit_however_many_asks_are_parked(self) -> None:
        for label, part, desk in (("受け持ち 調べ（役 担当）", "duty", False), ("窓口（役 窓口）", "desk", True)):
            base = dict(rolesize.measure(placed(shape(**{part: "長"})))[0])[label]
            full = shape(**{part: "長" * (rolesize.LINE - base + 1)})
            self.assertEqual(measured(full)[0], 0)
            for parked in (0, 1, 2, 3, 10, 1000):
                with self.subTest(label, parked=parked):
                    self.assertLessEqual(len(self.started(full, desk, parked)), claudex.CONTEXT_LIMIT)

    def test_parked_asks_that_do_not_fit_are_counted_and_the_way_to_answer_stays(self) -> None:
        for desk in (False, True):
            for parked in (1, 2, 3, 10, 1000):
                with self.subTest(desk=desk, parked=parked):
                    said = self.started(shape(), desk, parked)
                    shown = said.count("- タスク番号 2026")
                    self.assertGreaterEqual(shown, 1)
                    self.assertIn(f"20261227-161046-{parked - 1:06x}", said)   # 一番新しい物は必ず並ぶ
                    self.assertEqual(f"古い {parked - shown} 件" in said, shown < parked)
                    self.assertIn("--for <タスク番号>", said)

    def test_the_shape_of_this_repository_fits(self) -> None:
        repo = DISPATCH.parent.parent
        if not (repo / ".claude" / "company.toml").is_file():
            self.skipTest("プラグインだけの置き場で、会社の形が無い")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rolesize.main([str(repo)])
        self.assertEqual(code, 0, out.getvalue())
