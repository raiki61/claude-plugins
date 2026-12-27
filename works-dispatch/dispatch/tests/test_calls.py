"""機械窓口（タスク番号の設計 5 章）: ツールのフィールド（role ノード）・入力の確かめ（tools ノード）・--call と回す・[[land.after]] の合図・--tree。
git は一時のフォルダの本物、herdr・claude は偽物で回す。"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import typing
import unittest

from taskcore.ids import AskId, PaneId, SessionId
from taskcore.logs import InboxDir
from deptattrs import Attrs
from .gitworld import git
from .worlds import FlowStage, FlowWorld, RealFlowWorld
import aftercalls
import calls
from kit import filex, procx
import askboss
import autoask
import roleload
import roster
import treeasks
import treelines
import gitx
import wakequeue
import wakestate
from nodes import deliver, land, provision, tools, tree
from . import rmtree, scratch
from .portstubs import unanswered
from .typed import company, department, given, info, party, refusal, taken, tool as tool_of

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any, Literal
    from asktypes import StartDept
    from rounds import Round
    from companytypes import ToolSchema
    from porttypes import Worktree
    from taskcore.viewtypes import RowParty


def shape_text(command: str, fallback: str = 'fallback_role = "調べ役"', machine: str = "machine = true") -> str:
    return f"""
[[roles]]
name = "調べ役"
lifetime = "always"

[[roles]]
name = "配布"
{machine}

[[roles.tools]]
name = "spread-plugins"
title = "全アカウントに配る"
inputSchema = {{ type = "object", properties = {{ dry = {{ type = "boolean" }} }}, additionalProperties = false }}
command = '''{command}'''
{fallback}
"""


def no_task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None,
            refreshed: bool = False) -> int:
    unanswered("部署を立てる道")


def worktree(path: str, locked: str | None) -> Worktree:
    return {"path": path, "head": None, "branch": None, "locked": locked}


class Fields(unittest.TestCase):
    def test_machine_role_tools_need_a_role_to_hand_over_to(self) -> None:
        # 回す役が無い・回す先が機械だけの役のどちらも、ツールを外して、外したツールと鍵の名前を注記に出す
        got = roleload.load("/c.toml", shape_text("true", fallback=""))
        self.assertEqual(got["roles"]["配布"]["tools"], [])
        self.assertEqual(len(got["problems"]), 1)
        self.assertIn("spread-plugins", got["problems"][0])
        self.assertIn("fallback_role", got["problems"][0])
        got = roleload.load("/c.toml", shape_text("true", fallback='fallback_role = "配布"'))
        self.assertEqual(got["roles"]["配布"]["tools"], [])
        self.assertEqual(len(got["problems"]), 1)
        self.assertIn("spread-plugins", got["problems"][0])

    def test_fallback_defaults_to_the_owning_role(self) -> None:
        got = roleload.load("/c.toml", shape_text("true", fallback="", machine=""))
        self.assertEqual(got["roles"]["配布"]["tools"][0]["fallback_role"], "配布")

    def test_fallback_may_name_a_duty_and_is_checked_against_its_role(self) -> None:
        # 回す先は --ask 会社/<名前> と同じ宛て方なので、受け持ちの名前でも書ける（CI の見張りの fallback_role = "点検"）
        duty = '\n[[roles]]\nname = "担当"\n[[skills]]\nname = "点検"\nrole = "{}"\n'
        got = roleload.load("/c.toml", shape_text("true", fallback='fallback_role = "点検"') + duty.format("担当"))
        self.assertEqual((got["problems"], got["roles"]["配布"]["tools"][0]["fallback_role"]), ([], "点検"))
        # 回す先の受け持ちの役が機械だけ・回す先がどこにも無い・回す先の受け持ちに役が無い: どれもツールを外し、回す先の名前を注記に出す
        for fallback, tail in (("点検", duty.format("配布")), ("見張り", duty.format("担当")), ("点検", '\n[[skills]]\nname = "点検"\n')):
            with self.subTest(fallback=fallback, tail=tail):
                got = roleload.load("/c.toml", shape_text("true", fallback=f'fallback_role = "{fallback}"') + tail)
                self.assertEqual(got["roles"]["配布"]["tools"], [])
                self.assertEqual(len(got["problems"]), 1, got["problems"])
                self.assertIn("spread-plugins", got["problems"][0])
                self.assertIn(f"回す先 {fallback} ", got["problems"][0])

    def test_tool_fields_follow_the_mcp_tool(self) -> None:
        # MCP の Tool の決まり: name は英数字・_・-・. の 1〜128 字、inputSchema はルートに type = "object" の表。command は空でない字
        good_schema, bad_schema = '{ type = "object" }', '{ type = "string" }'
        cases = [
            # (name の行, inputSchema, command の行, 外れる鍵の並び)
            ('name = "a b"', bad_schema, "", ["name", "inputSchema", "command"]),
            ('name = "a b"', good_schema, 'command = "true"', ["name"]),
            ('name = ""', good_schema, 'command = "true"', ["name"]),
            (f'name = "{"a" * 129}"', good_schema, 'command = "true"', ["name"]),
            (f'name = "{"a" * 128}"', good_schema, 'command = "true"', []),
            ('name = "Spread_Plugins.v2-x"', good_schema, 'command = "true"', []),
            ('name = "ok"', bad_schema, 'command = "true"', ["inputSchema"]),
            ('name = "ok"', good_schema, "", ["command"]),
        ]
        for name, schema, command, want in cases:
            with self.subTest(name=name[:20], schema=schema, command=command):
                got = roleload.load("/c.toml", f'[[roles]]\nname = "r"\n[[roles.tools]]\n{name}\ninputSchema = {schema}\n{command}\n')
                tools_ = got["roles"]["r"]["tools"]
                if not want:
                    self.assertEqual((got["problems"], len(tools_)), ([], 1))
                    continue
                self.assertEqual(tools_, [])
                self.assertEqual(len(got["problems"]), 1, got["problems"])
                fields = got["problems"][0].rpartition(": ")[2].split(", ")
                self.assertEqual([f.split("（")[0] for f in fields], want)   # 注記は外れた鍵の名前を並べる

    def test_the_folders_of_a_tool_are_read_and_must_be_plain_folders_in_the_repository(self) -> None:
        text = '[[roles]]\nname = "r"\n[[roles.tools]]\nname = "t"\ninputSchema = {{ type = "object" }}\ncommand = "true"\n{}\n'
        for line, want in (("", []), ('paths = ["tools", "reference/_provenance", ".claude"]', ["tools", "reference/_provenance", ".claude"])):
            got = roleload.load("/c.toml", text.format(line))
            self.assertEqual((got["problems"], got["roles"]["r"]["tools"][0]["paths"]), ([], want))
        for bad in ("[]", '"tools"', '["/tools"]', '["../x"]', '["a/../b"]', '["tools/"]', '["--stdin"]', '["a*"]', "[1]"):
            with self.subTest(bad=bad):
                got = roleload.load("/c.toml", text.format(f"paths = {bad}"))
                self.assertEqual((got["roles"]["r"]["tools"], len(got["problems"])), ([], 1))

    def test_input_is_checked_only_for_shape(self) -> None:
        schema: ToolSchema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}, "s": {"type": ["string", "null"]}},
                  "additionalProperties": False}
        self.assertEqual(tools.check_input(schema, {"n": 1, "s": None}), [])
        self.assertEqual(tools.check_input(schema, {"n": True, "x": 1}), ["知らない鍵 x", "鍵 n の型が integer で無い"])
        self.assertEqual(tools.check_input(schema, []), ["入力が JSON の物（{...}）で無い"])
        self.assertEqual(tools.check_input(schema, {}), ["要る鍵 n が無い"])

    def test_auto_department_name_and_branch(self) -> None:
        tool = tool_of("Spread_Plugins.v2", title="全アカウントに配る")
        self.assertEqual(tools.auto_name("配布", tool), "配布：全アカウントに配る")
        self.assertEqual(tools.auto_branch(tool, AskId("20261017-010203-a1b2c3")), "work/spread-plugins-v2-a1b2c3")

    def test_leftover_tool_places_are_those_whose_run_is_gone(self) -> None:
        def t(name: str) -> str:
            return f"/tmp/{tools.PREFIX}{name}/tree"
        entries = [worktree(t("live"), f"{tools.OWNER}10"), worktree(t("dead"), f"{tools.OWNER}20"),
                   worktree(t("old"), None),   # この版より前の place が作った（鍵が無い。前の版が走っているかもしれない）
                   worktree(t("oldgone"), None),
                   worktree(t("making"), "initializing"), worktree(t("gone"), "initializing"),
                   worktree(t("odd"), f"{tools.OWNER}１２"),   # pid でない訳は、ほかの訳の鍵と同じに親のフォルダを見る
                   worktree("/w/dept/tree", None), worktree(f"/tmp/{tools.PREFIX}x/other", None)]
        got = tools.leftovers(entries, alive=lambda pid: pid == 10, exists=lambda d: d.endswith(("making", "odd", "old")))
        self.assertEqual(got, [t("dead"), t("oldgone"), t("gone")])
        self.assertFalse(procx.alive(10 ** 30, posix=True))   # 大きすぎる pid で落ちない
        self.assertTrue(procx.alive(os.getpid(), posix=False))   # Windows は確かめずに居るとみなす（消さない）

    def test_land_after_is_read(self) -> None:
        text = '[land]\nmode = "none"\n[[land.after]]\nrole = "配布"\ntool = "spread-plugins"\n[[land.after]]\nrole = ""\n'
        got = land.read_rules("/c.toml", None, text)
        self.assertEqual(got["after"], [{"role": "配布", "tool": "spread-plugins", "input": {}}])
        self.assertIn("land.after[1] は role・tool", got["problems"][0])

    def test_task_after_is_read_like_land_after(self) -> None:
        text = '[[task.after]]\nrole = "配布"\ntool = "spread-plugins"\ninput = { dry_run = true }\n[[task.after]]\ntool = "x"\n'
        got, problems = aftercalls.task_rules(info(path="/c.toml", text=text))
        self.assertEqual(got, [{"role": "配布", "tool": "spread-plugins", "input": {"dry_run": True}}])
        self.assertEqual(problems, ["/c.toml: task.after[1] は role・tool（空でない文字列）と input（表。省けば空）で書く"])
        self.assertEqual(aftercalls.task_rules(info(path="/c.toml", text='task = 1\n')), ([], ["/c.toml: task が表で無い"]))
        self.assertEqual(aftercalls.task_rules(info()), ([], []))


class ToolEnv(unittest.TestCase):
    def test_tools_get_the_running_dispatch_to_call_back(self) -> None:
        env = calls.tool_env()
        self.assertTrue(os.path.isfile(env["WORKS_DISPATCH"]), env["WORKS_DISPATCH"])   # ツールが --queue-run で列に並べる
        self.assertEqual(os.path.basename(env["WORKS_DISPATCH"]), "dispatch.py")
        self.assertEqual(env["WORKS_DISPATCH_PYTHON"], sys.executable)
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")


class CompanyRoot(unittest.TestCase):
    def test_two_clones_with_the_same_company_name_stop_unless_one_has_departments(self) -> None:
        from unittest import mock
        clone = company("co", "/x/co-work")
        real = company("co", "/x/co", department(attrs={"role": "作業"}))
        for found, want in (([clone, real], "/x/co"), ([clone, company("co", "/x/co2")], None)):
            with self.subTest(want=want), mock.patch.object(roster, "survey", return_value=roster.Survey(None, (), {}, [], found, "", [])), \
                    mock.patch.object(tree, "read_info", return_value={}):
                got = calls._company_root("co/調べ", mock.Mock(), "/", None)   # 口は survey と read_info を差し替えたので使わない
                if want:
                    self.assertEqual(taken(got)[0], want)
                else:
                    self.assertIn("2 つ以上", refusal(got))


class CallStage(FlowStage):
    """--call を入口から打つ場の手。会社の形は本社のファイル。回す先は always の部署「調べ」（役 調べ役）。"""

    def use(self, command: str, **kw: str) -> None:
        provision.mark(self.place, self.src, {"lifecycle": "persistent"}, self.ports.git)
        self.shape(shape_text(command, **kw))

    def script(self, body: str) -> str:
        path = pathlib.Path(self.root).parent / "tool.py"
        path.write_text(body, encoding="utf-8")
        return f'"{sys.executable}" "{path}"'


class Call(CallStage, FlowWorld):
    """--call を入口から（git は偽物）。"""

    def test_a_settled_call_answers_and_wakes_no_one(self) -> None:
        self.use(self.script("import json,sys; v=json.load(sys.stdin); print('配った', v)"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins", "--input", '{"dry": true}')
        self.assertEqual(rc, 0, out)
        self.assertIn("配った {'dry': True}", out)
        self.assertEqual(self.prompts(), [])
        (rec,) = deliver.records(self.inbox)
        self.assertEqual((rec["kind"], rec["status"], rec["tool"]), ("call", "done", "spread-plugins"))

    def test_an_unsettled_call_is_counted_and_handed_to_the_ai_role(self) -> None:
        self.use(self.script("import sys; print('p2 で失敗'); sys.exit(4)"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, calls.CALLED, out)
        miss = [r for r in deliver.records(self.inbox) if r["kind"] == "miss"]
        self.assertEqual((len(miss), miss[0]["code"], miss[0]["tail"]), (1, 4, "p2 で失敗"))
        self.assertIn("ツール 配布/spread-plugins は片づかなかった（終了の値 4）。調べ役 に回した: タスク番号 ", out)
        # 回したタスクの題は tools.miss_title の字で、ツールはそのタスクを題でなく外れの行の tool と ask で見分ける（tools.handed_asks。
        # scripts/works-factory-pin.py・tests/ci-watch.py の mine）
        asks = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual({r.get("title") for r in asks}, {tools.miss_title("配布", "spread-plugins")})
        self.assertEqual(tools.handed_asks(deliver.records(self.inbox), "spread-plugins"), {r["id"] for r in asks})
        self.assertEqual(tools.handed_asks(deliver.records(self.inbox), "ほかのツール"), set())
        self.assertEqual(self.prompts(), [])   # always の部署「調べ」に頼む（待ち受けが居なくても窓には打たず、順番待ちに積む）
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        self.assertIn("-ask.md を読んで", item["line"])
        self.assertEqual(item["marks"].get("boss"), "desk")   # 会話の中から打った --call の依頼元は、打った会話
        brief = next(pathlib.Path(self.inbox).glob("*-call.md")).read_text(encoding="utf-8")
        self.assertIn("機械のツール「全アカウントに配る」（配布/spread-plugins）が片づけられなかった（終了の値 4）", brief)
        self.assertIn("p2 で失敗", brief)
        # 外れは --tree で数えられる
        companies = [company("src", self.src)]   # tree.build の会社の 1 件の形
        treeasks.annotate(companies, os.path.dirname(self.cfg), self.g, {})
        self.assertEqual(given(companies[0]["tools"])[0]["misses"], 1)

    def test_a_rerun_inside_the_handed_over_ask_returns_the_miss_instead_of_handing_over_again(self) -> None:
        # 片づかずに回ったタスクを受けた部署が、そのタスクの中で同じ入力を打ち直しても、同じタスクをもう 1 つ積まない（my_notes のタスク 50f4d5）
        self.use(self.script("import sys; print('まだ取れない'); sys.exit(4)"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins", "--input", '{"dry": true}')
        self.assertEqual(rc, calls.CALLED, out)
        (first,) = [r["id"] for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        provision.mark(self.place, self.src, {"ask": first}, self.g)   # 回ったタスクを部署が受けている
        rc, out = self.main(self.place, "--call", "配布", "spread-plugins", "--input", '{"dry":  true}')
        self.assertEqual(rc, 1, out)
        self.assertIn(f"この会話が受けているタスク（タスク番号 {first}）が、同じ入力でこのツールが片づかずに回ったタスクなので、もう一度は回さない", out)
        self.assertIn("まだ取れない", out)
        rows = deliver.records(self.inbox)
        self.assertEqual([r["id"] for r in rows if r["kind"] == "ask"], [first])
        self.assertEqual([(r.get("ask"), r.get("rerun_of")) for r in rows if r["kind"] == "miss"], [(first, None), (None, first)])
        # 別の入力は打ち直しでないので、今までどおり回しに行く（宛先の部署が今のタスクを結果報告していなくても、順番待ちに積む）
        rc, out = self.main(self.place, "--call", "配布", "spread-plugins", "--input", '{"dry": false}')
        self.assertIn("調べ役 に回した: タスク番号 ", out)
        self.assertEqual([r.get("rerun_of") for r in deliver.records(self.inbox) if r["kind"] == "miss"], [None, first, None])
        # 合図（--land の後に呼ぶ）は打ち直しを見分けず、今までどおり回しに行く
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {"dry": True}}], self.src, autoask.AutoAsk(a, self.ports, no_task),
                   Attrs.of({"ask": first, "boss": "窓口", "boss-inbox": self.inbox}))
        last = [r for r in deliver.records(self.inbox) if r["kind"] == "miss"][-1]
        self.assertEqual((last.get("rerun_of"), bool(last.get("ask"))), (None, True))

    def test_a_call_from_outside_a_talk_with_no_desk_keeps_the_tool_role_as_the_boss(self) -> None:
        # 会話の外から打った --call（頼んだ会話が無く、窓口も無い）: ツールの役の名前を依頼元に残し、結果報告で閉じられるようにする（タスク 70d941）
        self.use(self.script("raise SystemExit(1)"))
        self.ports.env = {}
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, calls.CALLED, out)
        self.assertNotIn("依頼元が分からない", out)
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        self.assertEqual((item["marks"].get("boss"), item["marks"].get("boss-session"), item["marks"].get("boss-inbox")),
                         ("配布", None, self.inbox))

    def test_a_dry_run_that_does_not_settle_is_not_handed_over(self) -> None:
        # 空打ち（入力の dry_run が true）は、ツールが知らせる物を出して 1 で終わっても AI に回さず、外れとも数えない（タスク 2827a8。
        # 工場の版の見張りの空打ちで上げ先が在ると、作業の部署が立っていた）
        self.use(self.script("import sys; print('上げ先が在る'); sys.exit(1)"))
        self.shape(shape_text(self.script("import sys; print('上げ先が在る'); sys.exit(1)")).replace("dry = ", "dry_run = "))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins", "--input", '{"dry_run": true}')
        self.assertEqual(rc, 1, out)
        self.assertIn("上げ先が在る", out)
        self.assertIn("空打ち（入力の dry_run が true）なので AI に回さない", out)
        self.assertEqual((deliver.records(self.inbox), self.prompts()), ([], []))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins", "--input", '{"dry_run": false}')
        self.assertEqual(rc, calls.CALLED, out)   # 空打ちでなければ今までどおり回す

    def test_after_task_calls_the_task_after_tools_with_the_desk_as_the_boss(self) -> None:
        # 部署を立てた後の合図（[[task.after]]）。回したタスクの依頼元は会社の窓口（立った部署の依頼元はこの合図を頼んでいない）
        self.use(self.script("raise SystemExit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False, after_task=self.place)
        rc, out = self.capture(lambda: aftercalls.after_task(a, self.ports, no_task))
        self.assertEqual((rc, out.strip()), (0, "呼ぶ物は無い（会社の形に [[task.after]] が無い）"))
        with open(os.path.join(self.src, ".claude", "company.toml"), "a", encoding="utf-8") as f:
            f.write('\n[[task.after]]\nrole = "配布"\ntool = "spread-plugins"\n')
        provision.mark(self.src, self.src, {"name": "タスク番号", "lifecycle": "persistent"}, self.g)   # 本社の名付いた会話（窓口）
        provision.mark(self.place, self.src, {"name": "調べ", "boss": "別の部署", "boss-inbox": "/elsewhere"}, self.g)
        with filex.lock(os.path.join(self.inbox, aftercalls.TASK_AFTER_LOCK), wait=False):   # 同じ会社のほかの合図が呼んでいる
            rc, out = self.capture(lambda: aftercalls.after_task(a, self.ports, no_task))
        self.assertEqual((rc, out.strip(), deliver.records(self.inbox)), (0, "飛ばした: 同じ会社の、部署を立てた後のほかの合図が呼んでいる", []))
        rc, out = self.capture(lambda: aftercalls.after_task(a, self.ports, no_task))
        self.assertEqual(rc, 0, out)
        self.assertIn("合図（部署 調べ を立てた後）: 配布/spread-plugins AI に回した", out)
        (row,) = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual((party(row["from"])["name"], row.get("cause")), ("タスク番号", None))   # 立った部署のタスクは親にしない

    def capture(self, fn: Callable[[], int]) -> tuple[int, str]:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn()
        return rc, buf.getvalue()

    def hand_over(self, a: argparse.Namespace, task: StartDept) -> tuple[int, list[str]]:
        """会社の形のツールが片づかなかった仕事を、会社のルートから回す（部署を立てる道は task）。"""
        company = calls.Company.read(self.src, tree.read_info(self.src, os.path.dirname(self.cfg), self.g))
        tool = company.shape["roles"]["配布"]["tools"][0]
        return calls.hand_over(company, calls.Request("配布", tool["name"], {}), calls.Miss(tool, 1, "", AskId("20261017-010203-a1b2c3")),
                               autoask.AutoAsk(a, self.ports, task), calls.Origin(cwd=self.src))

    def test_bad_input_stops_before_running(self) -> None:
        self.use(self.script("raise SystemExit(9)"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins", "--input", '{"x": 1}')
        self.assertEqual(rc, 2, out)
        self.assertIn("知らない鍵 x", out)
        self.assertEqual(deliver.records(self.inbox), [])

    def test_the_tree_shows_the_account_the_fallback_role_names(self) -> None:
        # 片づかなかった仕事を回す役の部署は hand_over が立てるので、役の account が効く。--tree のツールの行に出す
        self.use("true")
        self.shape(shape_text("true").replace('name = "調べ役"\n', 'name = "調べ役"\naccount = "cheapest"\n', 1))
        companies = [company("src", self.src)]
        treeasks.annotate(companies, os.path.dirname(self.cfg), self.g, {})
        self.assertEqual(given(companies[0]["tools"])[0]["account"], "cheapest")
        companies[0]["info_source"], companies[0]["description"] = None, None
        self.assertIn("片づかなければ 調べ役 に回す（先に使うアカウント cheapest）  外れ 0 回", "\n".join(treelines.lines(companies)))

    def test_a_tool_dropped_for_its_fallback_shows_on_the_tree(self) -> None:
        # 外したツールは --land の合図で黙って呼ばれなくなるので、--tree の会社の注記に出す
        self.use("true", fallback='fallback_role = "見張り"')
        companies = [company("src", self.src)]
        treeasks.annotate(companies, os.path.dirname(self.cfg), self.g, {})
        self.assertEqual(companies[0]["tools"], [])
        self.assertIn("回す先 見張り が会社の形の役にも受け持ちにも無いので外す", companies[0]["problems"][0])

    def test_handing_over_to_an_until_idle_duty_lets_ask_name_its_department(self) -> None:
        # until-idle の受け持ちに回すときは、ツールの名前の部署を立てず、--ask と同じく受け持ちの名前の部署を立てる
        self.use("true", fallback='fallback_role = "見渡し"')
        with open(os.path.join(self.src, ".claude", "company.toml"), "a", encoding="utf-8") as f:
            f.write('\n[[skills]]\nname = "見渡し"\nrole = "調べ役"\nlifetime = "until-idle"\n')
        seen: dict[str, str | None] = {}

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            seen.update(name=rnd.a.task, role=rnd.a.role)
            return 1
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False, base=None)
        self.hand_over(a, task)
        self.assertEqual((seen.get("name"), seen.get("role")), ("見渡し", "調べ役"))

    def test_handing_over_to_a_duty_whose_department_is_down_raises_it_with_the_duty_role(self) -> None:
        # until-idle でない受け持ち「調べ物」の部署が立っていなければ（立っているのは別の名前の「調べ」）、--tree の宛て方（--ask 会社/<役> --task <受け持ち>）と同じ形で立てる
        self.use("true", fallback='fallback_role = "調べ物"')
        with open(os.path.join(self.src, ".claude", "company.toml"), "a", encoding="utf-8") as f:
            f.write('\n[[skills]]\nname = "調べ物"\nrole = "調べ役"\n')
        seen: dict[str, str | None] = {}

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            seen.update(name=rnd.a.task, role=rnd.a.role)
            return 1
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False, base=None)
        self.hand_over(a, task)
        self.assertEqual((seen.get("name"), seen.get("role")), ("調べ物", "調べ役"))

    def test_handing_over_finds_the_keep_department_that_still_has_the_roles_former_name(self) -> None:
        # 役の名前を替えた（former_names）後も、前の名前を属性に持つ always の部署に回す（今の名前に引き直さず、ツールの名前の部署を新しく立てていた）
        self.use("true")
        provision.mark(self.place, self.src, {"role": "旧調べ役"}, self.g)
        self.shape(shape_text("true").replace('name = "調べ役"\n', 'name = "調べ役"\nformer_names = ["旧調べ役"]\n', 1))
        seen: dict[str, str | None] = {}

        def task(rnd: Round, /, *, extra_attrs: Mapping[str, str | None] | None = None, tail: Callable[[str], str] | None = None, refreshed: bool = False) -> int:
            seen.update(name=rnd.a.task)
            return 1
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False, base=None)
        rc, out = self.hand_over(a, task)
        self.assertEqual((rc, seen), (calls.CALLED, {}), out)
        self.assertNotIn("部署", out[0].rsplit("タスク番号", 1)[1])

    def test_fire_after_land_hands_over_with_the_landers_boss(self) -> None:
        self.use(self.script("raise SystemExit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        lines = aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task),
                           Attrs.of({"boss": "窓口", "boss-account": "a1", "boss-inbox": self.inbox}))
        self.assertEqual(lines[0], "合図（メインブランチに入れた後）: 配布/spread-plugins AI に回した")
        # 回したタスクの依頼元は、メインブランチに入れた部署の依頼元（順番待ちの件の印。渡すときに部署の属性へ書く）
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        self.assertEqual((item["marks"]["boss"], item["marks"]["boss-account"]), ("窓口", "a1"))
        self.assertEqual(self.prompts(), [])

    def test_fire_from_the_fallback_department_itself_queues_the_ask_for_after_its_turn(self) -> None:
        # 回す先の部署（調べ）が自分で --land を打った合図: 前は「宛先はこの会話自身」で止まり、訳も合図の行から離れた所に出た
        # （2026-10-31 に点検の --land の後の CI の見張り。タスク番号 20261031-122658-baff87。タスク c02eef）
        self.use(self.script("print('main の CI が赤'); raise SystemExit(1)"))
        self.ports.env = {"CLAUDE_CODE_SESSION_ID": "s-dept", "HERDR_PANE_ID": self.window}   # --land を打ったのは部署の会話
        provision.mark(self.place, self.src, {"ask": "20261031-000000-aaaaaa", "boss": "窓口", "boss-inbox": self.inbox}, self.g)
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        place_dir = self.g.admin_dir(self.place)

        def fire() -> list[str]:
            return aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task),
                                   Attrs.of(self.g.worktree_attrs(self.place)))
        # 待ち受けの居た跡が無ければ積んでも渡す者が居ないので止める。訳は合図の行のすぐ下に出る
        lines = fire()
        self.assertEqual(lines[0], "合図（メインブランチに入れた後）: 配布/spread-plugins AI に回さなかったか回せなかった（訳は下の行）")
        self.assertIn("タスクが通らなかった（終了の値 2）。--ask の出力:", lines[1])
        self.assertIn("この会話自身（調べ）で、この作業場に待ち受けの居た跡が無い", lines[2])
        # 跡が在れば順番待ちに積み、窓には打たない（今のタスクの結果報告の後に待ち受けが渡す）
        pos = pathlib.Path(wakestate.pos_path(self.inbox, place_dir))
        pos.parent.mkdir(parents=True, exist_ok=True)
        pos.write_text("0", encoding="utf-8")
        lines = fire()
        self.assertEqual(lines[0], "合図（メインブランチに入れた後）: 配布/spread-plugins AI に回した", lines)
        self.assertIn("順番待ちに積んだ", "\n".join(lines))
        (item,) = wakequeue.queued(self.inbox, place_dir)
        self.assertEqual(self.prompts(), [])
        (row,) = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        # 依頼元は合図が借りた物（窓口）なので、部署が自分で出したタスク（返事を待つ子）には数えない
        self.assertEqual((row["id"], party(row["from"])["name"], row["cause"]), (item["id"], "窓口", "20261031-000000-aaaaaa"))
        # 会話が自分で打つ --ask は、今までどおり自分には頼めない
        rc, out = self.main(self.place, "--ask", "調べ", "--text", "自分へ")
        self.assertEqual(rc, 2, out)
        self.assertIn("はこの会話自身（調べ）", out)

    def test_fire_after_a_land_by_a_department_without_a_boss_hands_over_with_the_desk(self) -> None:
        # 機械の上げ（works-factory-pin）が自分の作業場から打った --land は、部署に依頼元が無い。依頼元の無いまま回すと、立った部署の結果報告が
        # 受信箱を引けずに止まった（2026-10-29 のタスク cee7e1。タスク 2c4310）
        self.use(self.script("raise SystemExit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        provision.mark(self.src, self.src, {"name": "タスク番号", "lifecycle": "persistent"}, self.g)   # 本社の名付いた会話（窓口）
        lines = aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task), Attrs.of({"name": None}))
        self.assertEqual(lines[0], "合図（メインブランチに入れた後）: 配布/spread-plugins AI に回した")
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))   # 回したタスクの依頼元は会社の窓口
        self.assertEqual((item["marks"].get("boss"), item["marks"].get("boss-inbox")), ("タスク番号", self.inbox))
        (row,) = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual((party(row["from"])["name"], row.get("cause")), ("タスク番号", None))   # 立った部署のタスクは親にしない

    def test_fire_with_no_desk_keeps_the_tool_role_as_the_boss(self) -> None:
        # 窓口も決まらない（会社の形の desk に書いた窓口の会話が開いていない）合図: 依頼元が空のまま回すと、立った部署の --deliver が
        # 知らせの宛先を作れずに failed になり、--done も断られた（タスク番号 20261105-043534-61c373。タスク 70d941）。ツールの役の名前を残す
        self.use(self.script("raise SystemExit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        lines = aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task), Attrs.of({"name": None}))
        self.assertEqual(lines[0], "合図（メインブランチに入れた後）: 配布/spread-plugins AI に回した")
        self.assertNotIn("依頼元が分からない", "\n".join(lines))
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        self.assertEqual((item["marks"].get("boss"), item["marks"].get("boss-inbox")), ("配布", self.inbox))
        (row,) = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual(party(row["from"])["name"], "配布")

    def test_fire_after_a_land_by_a_department_without_a_boss_hands_over_with_the_held_asks_boss(self) -> None:
        # タスク番号 cee7e1 の形: --land を打った場所がタスクを受けていれば、そのタスクの依頼元（cause_boss）を依頼元にする
        self.use(self.script("raise SystemExit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        provision.mark(self.src, self.src, {"ask": "20261029-005748-29e7fd", "boss": "窓口", "boss-session": "s0",
                                            "boss-inbox": self.inbox}, self.g)
        aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task), Attrs.of({"name": None}))
        (item,) = wakequeue.queued(self.inbox, self.g.admin_dir(self.place))
        marks = item["marks"]
        self.assertEqual((marks.get("boss"), marks.get("boss-session"), marks.get("boss-inbox")), ("窓口", "s0", self.inbox))
        (row,) = [r for r in deliver.records(self.inbox) if r["kind"] == "ask"]
        self.assertEqual((party(row["from"])["name"], row["cause"]), ("窓口", "20261029-005748-29e7fd"))

    def test_a_handed_boss_falls_back_to_the_parent_asks_boss_then_the_desk(self) -> None:
        parent: RowParty = {"name": "窓口", "session": SessionId("s0"), "account": "a0", "pane": PaneId("w1:p1"), "inbox": InboxDir("/in")}
        desk: dict[str, str | None] = {"boss": "タスク番号", "boss-inbox": "/desk"}
        self.assertEqual(askboss.lent_boss({"ask": "x", "boss": "依頼元", "boss-inbox": "/b"}, parent, lambda: desk),
                         {"boss": "依頼元", "boss-inbox": "/b"})
        self.assertEqual(askboss.lent_boss({"ask": "x", "boss": None, "boss-session": None}, parent, lambda: desk),
                         {"boss": "窓口", "boss-session": "s0", "boss-account": "a0", "boss-pane": "w1:p1", "boss-inbox": "/in"})
        self.assertEqual(askboss.lent_boss({"boss": None}, None, lambda: desk), desk)
        self.assertEqual(askboss.lent_boss({"boss": None}, None, lambda: None), {"boss": None})

    def test_fire_after_a_batch_names_every_member_and_parents_the_riders_asks(self) -> None:
        # 束（束の設計 9）: 合図は 1 回。ツールに部署の名前の並びを渡し、回したタスクの親に乗った部署の受けているタスクを並べる（結果報告済みと束ね役と同じタスクは除く）
        self.use(self.script(f"import os, sys; print(os.environ['{aftercalls.WORKS_LAND_MEMBERS}'].replace(chr(10), ',')); sys.exit(1)"))
        a = argparse.Namespace(config=self.cfg, dry_run=False, from_name=None, from_account=None, ask=None, text=None,
                               brief=None, task=None, branch=None, role=None, persistent=False)
        members = [Attrs.of(x) for x in ({"name": "b", "ask": "r-b"}, {"name": "c", "ask": "r-c", "delivered": "r-c"}, {"name": "d", "ask": "l"}, {"name": "e"})]
        aftercalls.fire([{"role": "配布", "tool": "spread-plugins", "input": {}}], self.src, autoask.AutoAsk(a, self.ports, no_task),
                   Attrs.of({"name": "a", "ask": "l", "boss": "窓口", "boss-inbox": self.inbox}), members=members)
        rows = deliver.records(self.inbox)
        self.assertEqual([r["tail"] for r in rows if r["kind"] == "miss"], ["a,b,c,d,e"])
        self.assertEqual([(r.get("cause"), r.get("causes")) for r in rows if r["kind"] == "ask"], [("l", ["r-b"])])



# Windows では作った処理が居るかを確かめない（os.kill は 0 を渡しても処理を止める）
SEES_GONE_OWNERS = unittest.skipIf(os.name == "nt", "Windows の --clean・--call は、鍵の pid の処理が居ない場所を消さない"
                                                    "（消し方は test_sweep_with_a_gone_owner で見る）")


class ToolPlace(CallStage, RealFlowWorld):
    """--call がツールを走らせる一時の場所（メインブランチの先頭に切る detached の worktree。鍵・残った場所の片付け・どのブランチにも無い
    commit を残す ref）。git の worktree と ref の振る舞いそのものを見るので、git は一時のフォルダの本物（git との境目の組）。"""

    def test_the_tool_runs_on_the_default_branch_not_on_what_the_clone_has_open(self) -> None:
        self.use("git rev-parse HEAD")
        want = gitx.rev(self.src, given(gitx.origin_head(self.src)))
        git("-C", self.src, "switch", "-q", "-c", "other")   # 持ち主が代表の clone で別のブランチを開いている
        git("-C", self.src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "other")
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        self.assertIn(want, out)
        self.assertEqual(len(git("-C", self.src, "worktree", "list").splitlines()), 2)   # 一時の worktree は消える（代表の clone と部署）

    def test_the_tool_place_does_not_carry_the_clone_department_attrs(self) -> None:
        # git の worktree add は config.worktree を写す。本社の属性が載ると、--call の間だけ同じ名前の部署が 2 つに見えた（2026-10-17）
        self.use("git config --worktree --get-regexp company || echo 属性無し")
        gitx.enable_worktree_config(self.src)
        gitx.set_worktree_attr(self.src, "name", "段取り")
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        self.assertIn("属性無し", out)
        self.assertEqual(gitx.worktree_attrs(self.src)["name"], "段取り")   # 本社の属性はそのまま

    def test_the_tool_place_is_locked_by_the_running_process(self) -> None:
        self.use("git worktree list --porcelain")
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"locked {tools.OWNER}{os.getpid()}", out)
        self.assertEqual(len(git("-C", self.src, "worktree", "list").splitlines()), 2)

    def leave(self, owner: str | Literal[False] | None = False) -> str:
        """殺された処理が残したツールの場所を作る（owner は鍵の訳。省けば終わった処理の pid の鍵、None なら鍵を掛けない）。"""
        if owner is False:
            gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True, encoding="utf-8")
            owner = f"{tools.OWNER}{gone.stdout.strip()}"
        path = os.path.join(scratch(prefix=tools.PREFIX), "tree")
        self.addCleanup(rmtree, os.path.dirname(path))
        gitx.add_detached(self.src, path, given(gitx.rev(self.src, "HEAD")), lock=owner)
        return path

    def left(self) -> set[str]:
        """今、代表の clone に在るツールの一時の場所。"""
        return {os.path.realpath(e["path"]) for e in gitx.listed_worktrees(self.src) if tools.is_place(e["path"])}

    @SEES_GONE_OWNERS
    def test_places_left_by_killed_runs_are_swept_by_the_next_call(self) -> None:
        # 2026-10-17 に my_notes で、消えずに残ったツールの場所と、場所が無いのに鍵だけ残った行が --tree に「（ブランチ無し）」で並んだ
        self.use("true")
        dead = self.leave()
        old = self.leave(None)   # 前の版の place が作った（鍵が無い）。前の版のツールが走っているかもしれない
        moved = self.leave("initializing")
        shutil.rmtree(os.path.dirname(moved))
        live = self.leave(f"{tools.OWNER}{os.getpid()}")
        _, out = self.main(self.src, "--clean")
        self.assertIn(f"ツールの一時の場所 {os.path.realpath(live)}  残す（ツールが走っている）", out)
        self.assertIn(f"ツールの一時の場所 {os.path.realpath(old)}  残す（鍵が無い。ツールが走っているかもしれないので消さない。走っていなければ "
                      f"git -C {self.src} worktree remove -f -f {os.path.realpath(old)} で消す）", out)
        self.assertEqual(out.count("消せる（作った処理がもう居ない）"), 2, out)
        self.assertNotIn("（ブランチ無し）", out)
        self.assertEqual(len(self.left()), 4)   # 並べるだけでは消さない
        self.expect(0, self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(self.left(), {os.path.realpath(live), os.path.realpath(old)})
        self.assertFalse(os.path.exists(os.path.dirname(dead)))
        self.assertEqual(git("-C", self.src, "for-each-ref", tools.KEPT_REF), "")   # 先頭がブランチに在れば ref を足さない

    @SEES_GONE_OWNERS
    def test_a_place_left_by_a_killed_run_is_named_by_tree_and_removed_by_clean(self) -> None:
        self.use("true")
        self.leave()
        self.assertIn("（ツールの一時の場所）", self.main(self.src, "--tree")[1])
        self.assertIn("消した", self.main(self.src, "--clean", "--apply")[1])
        self.assertEqual(self.left(), set())

    def saved(self, sha: str | None, parent: str | None) -> None:
        """KEPT_REF の下に残った、書きかけの場所の中身の commit（親が parent で、half.txt に「書きかけ」）か。"""
        self.assertEqual(gitx.rev(self.src, f"{tools.KEPT_REF}{sha}"), sha)
        self.assertEqual(git("-C", self.src, "rev-parse", f"{sha}^"), parent)
        self.assertEqual(git("-C", self.src, "show", f"{sha}:half.txt"), "書きかけ")

    @SEES_GONE_OWNERS
    def test_a_commit_only_in_a_left_place_is_kept_and_a_dirty_place_is_saved_then_removed(self) -> None:
        # 2026-10-17 に my_notes に残ったツールの場所には、push できないまま殺された写しのツールの commit が載っていた。2026-11-11 には、
        # 書きかけの写しを残した場所が消されずにたまり、/tmp を埋めた（タスク e90405）
        made = self.leave()
        git("-C", made, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "来歴")
        sha = gitx.rev(made, "HEAD")
        dirty = self.leave()
        pathlib.Path(dirty, "half.txt").write_text("書きかけ", encoding="utf-8")
        rc, out = self.main(self.src, "--clean")
        self.assertIn(f"どのブランチにも無い先頭の commit を {tools.KEPT_REF}{sha} に残してから消す", out)
        self.assertIn(f"消せる（作った処理がもう居ない。未コミットの変更を commit にして {tools.KEPT_REF} の下に残してから消す）", out)
        self.assertTrue(os.path.exists(os.path.join(dirty, "half.txt")))   # 並べるだけでは消さない
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(gitx.rev(self.src, f"{tools.KEPT_REF}{sha}"), sha)
        self.assertFalse(os.path.exists(made))
        self.assertFalse(os.path.exists(os.path.dirname(dirty)))
        (kept,) = [r.rsplit("/", 1)[1] for r in git("-C", self.src, "for-each-ref", "--format=%(refname)", tools.KEPT_REF).splitlines()
                   if not r.endswith(given(sha))]
        self.saved(kept, gitx.rev(self.src, "HEAD"))
        self.assertIn(f"未コミットの変更を {tools.KEPT_REF}{kept} に残した。中身は git -C {self.src} show --stat {kept} で見る", out)

    def test_a_commit_made_by_the_tool_is_kept_and_a_dirty_place_is_saved_then_removed(self) -> None:
        # 走り終えた場所を消すときも、sweep と同じく、どのブランチにも無い commit と未コミットの変更を残してから消す（タスク cce9a3・e90405）
        self.use(self.script("import subprocess, sys; subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', "
                             "'-q', '--allow-empty', '-m', '来歴'], check=True); print(subprocess.run(['git', 'rev-parse', 'HEAD'], "
                             "capture_output=True, text=True).stdout.strip()); sys.exit(1)"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, calls.CALLED, out)
        (miss,) = [r for r in deliver.records(self.inbox) if r["kind"] == "miss"]
        sha = miss["tail"]   # ツールが走らせる場所で作った commit（どのブランチにも無い）
        self.assertEqual(gitx.rev(self.src, f"{tools.KEPT_REF}{sha}"), sha)
        self.assertEqual(len(git("-C", self.src, "worktree", "list").splitlines()), 2)
        self.use(self.script("import pathlib, subprocess; pathlib.Path('half.txt').write_text('書きかけ', encoding='utf-8'); "
                             "print(subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip())"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        self.assertEqual([e["path"] for e in gitx.listed_worktrees(self.src) if tools.is_place(e["path"])], [])
        head = out.strip().splitlines()[-1]
        (kept,) = [r.rsplit("/", 1)[1] for r in git("-C", self.src, "for-each-ref", "--format=%(refname)", tools.KEPT_REF).splitlines()
                   if not r.endswith(sha)]
        self.saved(kept, head)

    def test_a_run_whose_changes_cannot_be_saved_leaves_its_place_locked(self) -> None:
        # 走り終えた場所の中身を残せなければ消さない。鍵は残るので、この処理が居なくなれば次の sweep と --clean が残して消す
        from unittest import mock
        self.use(self.script("import pathlib; pathlib.Path('half.txt').write_text('書きかけ', encoding='utf-8')"))
        with mock.patch.object(gitx, "save_changes", side_effect=gitx.GitError("git write-tree: 落ちた")):
            rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        (left,) = [e for e in gitx.listed_worktrees(self.src) if tools.is_place(e["path"])]
        self.addCleanup(rmtree, os.path.dirname(left["path"]))
        self.addCleanup(gitx.remove_detached, self.src, left["path"])
        self.assertEqual(left["locked"], f"{tools.OWNER}{os.getpid()}")
        self.assertTrue(os.path.exists(os.path.join(left["path"], "half.txt")))

    def test_the_tool_place_is_made_under_the_cache_dir_not_the_temp_dir(self) -> None:
        # 場所はメインブランチの中身を全部出すので大きい。/tmp はメモリの上の tmpfs のことがあり、数個で埋まる（タスク e90405）
        # 今の場所は Python に出させる。Windows の Git Bash の pwd は /c/Users/... を出し、realpath が今のドライブの下（D:\c\Users\...）と読む（タスク fd6cfb）
        self.use(self.script("import os; print(os.getcwd())"))
        rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 0, out)
        here = os.path.realpath(out.strip().splitlines()[-1])
        self.assertEqual(os.path.dirname(os.path.dirname(here)), os.path.realpath(tools.base()))
        self.assertTrue(tools.base().startswith(os.environ["XDG_CACHE_HOME"]))

    def test_the_base_follows_xdg_cache_home_and_falls_back_to_the_home_cache(self) -> None:
        self.assertEqual(tools.base({"XDG_CACHE_HOME": "/c"}, "/h"), os.path.join("/c", "works-dispatch", "tools"))
        for env in ({}, {"XDG_CACHE_HOME": ""}, {"XDG_CACHE_HOME": "rel"}):   # 無い・空・絶対のパスでない物は使わない（XDG の決まり）
            self.assertEqual(tools.base(env, "/h"), os.path.join("/h", ".cache", "works-dispatch", "tools"), env)

    def test_a_place_that_cannot_be_made_stops_the_call_without_a_traceback(self) -> None:
        # git worktree add が落ちても（残ったパス・index.lock）、--land の後の合図ごと traceback で止まらず、一時のフォルダも残さない（タスク cce9a3）
        from unittest import mock
        self.use("true")
        made: list[str] = []
        real = tempfile.mkdtemp
        def mkdtemp(**kw: Any) -> str:
            made.append(real(**kw))
            return made[-1]
        with mock.patch.object(tempfile, "mkdtemp", side_effect=mkdtemp), \
                mock.patch.object(gitx, "add_detached", side_effect=gitx.GitError("fatal: index.lock")):
            rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 1, out)
        self.assertIn("止めた: ツールを走らせる場所を作れない（fatal: index.lock）", out)
        # 失敗はログに残す（後から追えるように）。ツールは走っていないので外れとは数えず、ほかの部署へも回さない（タスク 2827a8）
        rows = [r for r in deliver.records(self.inbox) if r.get("kind") in ("call", "miss", "ask")]
        self.assertEqual([(r["kind"], r.get("status"), r.get("tool")) for r in rows], [("call", "failed", "spread-plugins")], rows)
        self.assertIn("fatal: index.lock", given(rows[0]["why"]))
        self.assertTrue(made)
        self.assertFalse(any(os.path.exists(d) for d in made))
        with mock.patch.object(gitx, "add_detached", side_effect=gitx.GitError("fatal: index.lock")), \
                mock.patch.object(deliver, "log", side_effect=OSError("disk full")):
            rc, out = self.main(self.src, "--call", "配布", "spread-plugins")
        self.assertEqual(rc, 1, out)   # ログにも書けないときは、行で知らせて止まる（traceback を出さない）
        self.assertIn("失敗の行をログに書けなかった（disk full）", out)

    def test_sweep_with_a_gone_owner_keeps_a_lone_commit_and_saves_a_dirty_place(self) -> None:
        # 居るかの見方を渡して、消し方そのものを OS に依らずに見る（Windows の既定の見方は「居る」で消さない）
        made = self.leave()
        git("-C", made, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "来歴")
        sha = gitx.rev(made, "HEAD")
        dirty = self.leave()
        pathlib.Path(dirty, "half.txt").write_text("書きかけ", encoding="utf-8")
        done, failed = tools.sweep(self.src, gitx, alive=lambda pid: False)
        self.assertEqual(failed, [])
        got = {os.path.realpath(e["path"]): (e["keep"], e["dirty"]) for e in done}
        self.assertEqual(got[os.path.realpath(made)], (sha, False))
        kept, was_dirty = got[os.path.realpath(dirty)]
        self.assertTrue(was_dirty)
        self.saved(kept, gitx.rev(self.src, "HEAD"))
        self.assertEqual(gitx.rev(self.src, f"{tools.KEPT_REF}{sha}"), sha)
        self.assertFalse(os.path.exists(made) or os.path.exists(dirty))

    def test_a_place_whose_changes_cannot_be_saved_is_left_with_the_reason(self) -> None:
        # 中身を残せなければ消さない（失った物を取り戻せないので、消さない側に倒す）
        from unittest import mock
        dirty = self.leave()
        pathlib.Path(dirty, "half.txt").write_text("書きかけ", encoding="utf-8")
        with mock.patch.object(gitx, "save_changes", side_effect=gitx.GitError("git write-tree: 落ちた")):
            done, failed = tools.sweep(self.src, gitx, alive=lambda pid: False)
        self.assertEqual((done, [(os.path.realpath(p), r) for p, r, _ in failed]), ([], [(os.path.realpath(dirty), tools.GIT_FAILED)]))
        self.assertTrue(os.path.exists(os.path.join(dirty, "half.txt")))

    def test_an_unswept_dirty_place_gets_steps_that_keep_its_commit_too(self) -> None:
        made = self.leave(None)
        git("-C", made, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "来歴")
        sha = gitx.rev(made, "HEAD")
        pathlib.Path(made, "half.txt").write_text("書きかけ", encoding="utf-8")
        rc, out = self.main(self.src, "--clean")
        self.assertIn(f"走っていなければ、未コミットの変更が在るので中を見てから、先に git -C {self.src} update-ref {tools.KEPT_REF}{sha} {sha} で", out)

    def test_an_unswept_place_gets_steps_that_keep_its_commit(self) -> None:
        # 鍵の無い物と、ほかの訳の鍵の物は走っているかを確かめられないので消さず、手で消す手順に commit を残す手を添える
        made = self.leave(None)
        git("-C", made, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "来歴")
        sha = gitx.rev(made, "HEAD")
        held = self.leave("持ち主が調べている")
        rc, out = self.main(self.src, "--clean", "--apply")
        self.assertIn(f"、先に git -C {self.src} update-ref {tools.KEPT_REF}{sha} {sha} で先頭の commit を残してから git -C", out)
        shown = pathlib.Path(os.path.realpath(held)).as_posix() if os.name == "nt" else os.path.realpath(held)   # git の並べる字（Windows は / 区切り）
        self.assertIn(f"ツールの一時の場所 {shown}  残す（鍵の訳が「持ち主が調べている」。ツールが走っているかもしれないので", out)
        self.assertTrue(os.path.exists(made) and os.path.exists(held))

if __name__ == "__main__":
    unittest.main()
