"""役の渡し方（会社の形の設計 4.7・4.8）: 会社の形の役の項目（role ノード）、部署を起動するときの --settings・--model・--effort と gh の
アカウントの属性（launch と入口の --task）。SessionStart のフック（role_hook）は test_role_hook.py。git（tests/fakegit.py）・herdr・claude は偽物で回す。"""

from __future__ import annotations

import json
import os
import pathlib
import re
from taskcore.ids import JobId, PaneId, SessionId
from deptattrs import Attrs
import shlex
import typing
import unittest

from .dispatch_cases import FakeHerdr, gitx_source
from .worlds import TaskWorld
import claudex
import dispatch
import known_keys
import rolelaunch
import roleload
from nodes import deliver, launch, provision, role, tree
from . import scratch, write
from .role_cases import SHAPE
from .typed import given, refusal, role as role_of, shape as shape_of, skill, taken

if typing.TYPE_CHECKING:
    import companytypes
    from collections.abc import Mapping
    from depttypes import LaunchRow, LaunchStatus, PaneResult
    from porttypes import Session
    from .dispatch_cases import FakePorts


class Shape(unittest.TestCase):
    def setUp(self) -> None:
        self.d = scratch()

    def test_roles_and_gh_user_are_read(self) -> None:
        got = roleload.load(write(f"{self.d}/c.toml", SHAPE))
        self.assertEqual(got["problems"], [])
        self.assertEqual(got["gh_user"], "gh-co")
        self.assertEqual(got["roles"]["調べ役"]["model"], "haiku")
        self.assertEqual(got["roles"]["調べ役"]["instructions"], "結論と原典の一句を返す。")
        self.assertEqual(got["roles"]["調べ役"]["deliver"], ["結論", "差分", "試験"])
        self.assertEqual(got["roles"]["調べ役"]["effort"], "low")
        # 本文の無い役は、書かなかった項目を既定の値で持つ（項目が足されても、ここに挙げた既定は変わらない）
        bare = got["roles"]["出荷役"]
        for key, want in dict[str, object]({"name": "出荷役", "instructions": None, "model": None, "effort": None, "account": None, "settings": None,
                          "deliver": None, "deliver_check": None, "lifetime": None, "context": None, "rent_or_buy": None, "machine": False,
                          "tools": [], "holders": None, "ask_holders": None, "ask_check": None, "odd": []}).items():
            with self.subTest(key):
                self.assertIn(key, bare)
                self.assertEqual(dict(bare)[key], want)

    def test_the_builtin_pr_role_is_found_unless_the_shape_writes_its_own(self) -> None:
        # dispatch が開く PR・issue の部署の役「PR」は組み込み（roleload.builtin_roles。タスク 957fdb）。役を書いていない会社でも引け、
        # 既定の役は替えない。会社の形が同じ名前の役を書けば、そちらが先に効く
        empty = roleload.load(None)
        got = role.entry(empty, role.PR)
        self.assertIn("AskUserQuestion", given(given(got)["settings"])["permissions"]["deny"])   # 選択肢の画面で止まると、窓を開くまで進まない
        self.assertIn("pr_check", given(given(got)["instructions"]))   # 通らずに止められたとき、何を直すかを部署が分かる
        self.assertEqual(given(given(got)["settings"])["env"]["ATTENTION_CATCHUP_OPEN"], "0")   # 裏の会話は起動したシェルの環境を継がない
        self.assertEqual(role.pick(empty, role.PR, True), got)
        self.assertEqual(empty["roles"], {})
        self.assertEqual(role.default(empty, "作業"), ("作業", None))
        shaped = roleload.load(write(f"{self.d}/c.toml", SHAPE))
        self.assertEqual(taken(role.pick(shaped, role.PR, True))["name"], role.PR)   # 役を書いた会社でも名指せる
        own = roleload.load(write(f"{self.d}/d.toml", SHAPE + '\n[[roles]]\nname = "PR"\ninstructions = "自前の手順"\n'))
        self.assertEqual(given(role.entry(own, role.PR))["instructions"], "自前の手順")

    def test_no_file_is_empty_and_broken_shapes_are_problems_but_others_are_read(self) -> None:
        empty = roleload.load(None)
        for key, want in dict[str, object]({"roles": {}, "gh_user": None, "shared": None, "default_role": None, "desk_role": None,
                          "note_check": None, "note_check_bad": None, "former": {}, "problems": []}).items():
            with self.subTest(key):
                self.assertIn(key, empty)
                self.assertEqual(dict(empty)[key], want)
        got = roleload.load(write(f"{self.d}/c.toml", '''gh_user = 3
[[roles]]
instructions = "名前が無い"
[[roles]]
name = "a"
settings = "文字"
[[roles]]
name = "b"
[[roles]]
name = "b"
model = "x"
'''))
        self.assertEqual(list(got["roles"]), ["b"])
        self.assertIsNone(got["roles"]["b"]["model"])   # 2 度目は使わない
        # 外れた所ごとに 1 件。どの値（項目の名前・役の位置と名前）が外れたかを持つ
        self.assertEqual(len(got["problems"]), 4, got["problems"])
        for problem, marks in zip(got["problems"], (("gh_user",), ("roles[0]", "name"), ("roles[1]", "（a）", "settings"),
                                                    ("roles[3]", "b"))):
            with self.subTest(marks[0]):
                for mark in marks:
                    self.assertIn(mark, problem)
        self.assertIn("TOML", roleload.load(write(f"{self.d}/bad.toml", "[[roles]"))["problems"][0])

    def test_roles_by_name_and_misplaced_deliver_are_problems_not_silence(self) -> None:
        got = roleload.load(write(f"{self.d}/old.toml", '[roles."サブエージェント"]\ndeliver = ["結論"]\n'))
        self.assertEqual(got["roles"], {})
        self.assertIn('[roles."役"] の形で書いている（サブエージェント）', got["problems"][0])
        self.assertIn("[[roles]] の項目", got["problems"][0])
        got = roleload.load(write(f"{self.d}/c.toml", '''[[roles]]
name = "a"
deliver = "結論"
[[roles]]
name = "b"
[roles.settings]
deliver = ["結論"]
deliver_check = "x"
[[roles]]
name = "c"
deliver_check = ""
'''))
        self.assertEqual(list(got["roles"]), ["b"])
        self.assertIn("deliver の形が違う", got["problems"][0])
        self.assertIn("deliver が [roles.settings] の中に入っている", got["problems"][1])
        self.assertIn("deliver_check が [roles.settings] の中に入っている", got["problems"][2])
        self.assertIn("deliver_check の形が違う", got["problems"][3])
        self.assertIsNone(got["roles"]["b"]["deliver_check"])

    def test_pick_stops_only_on_an_explicit_role_missing_from_a_shape_that_has_roles(self) -> None:
        shape = roleload.load(write(f"{self.d}/c.toml", SHAPE))
        self.assertEqual(taken(role.pick(shape, "調べ役", True))["name"], "調べ役")
        self.assertIn("在る役: 調べ役, 出荷役", refusal(role.pick(shape, "調べやく", True)))
        self.assertIsNone(role.pick(shape, "サブエージェント", False))
        self.assertIsNone(role.pick(roleload.load(None), "何か", True))

    def test_default_role_and_lifetime_are_read_and_checked(self) -> None:
        got = roleload.load(write(f"{self.d}/d.toml", 'default_role = "b"\n[[roles]]\nname = "a"\nlifetime = "always"\n[[roles]]\nname = "b"\n'))
        self.assertEqual((got["default_role"], got["roles"]["a"]["lifetime"], got["roles"]["b"]["lifetime"], got["problems"]),
                         ("b", "always", None, []))
        self.assertEqual(role.default(got, "作業"), ("b", None))
        # until-idle は受け持ちごとの寿命なので、役には書けない
        got = roleload.load(write(f"{self.d}/e.toml", 'default_role = "無い"\n[[roles]]\nname = "a"\nlifetime = "until-idle"\n'
                                                  '[[roles]]\nname = "c"\n'))
        self.assertIsNone(got["default_role"])
        self.assertEqual(list(got["roles"]), ["c"])
        self.assertIn("lifetime の形が違う", got["problems"][0])
        self.assertIn("default_role の役 無い が [[roles]] に無い", got["problems"][1])
        name, why = role.default(got, "作業")   # 会社の形に無い既定の役は止める（英語の役の名前の会社で、役の無い部署を立てない）
        self.assertEqual(name, "作業")
        self.assertIn("在る役: c", given(why))
        self.assertEqual(role.default(roleload.load(None), "作業"), ("作業", None))   # 役を書いていない会社では注記を出さない

    def test_settings_keep_the_role_keys_and_the_fixed_keys_win(self) -> None:
        r = roleload.load(write(f"{self.d}/c.toml", SHAPE))["roles"]["調べ役"]
        self.assertEqual(rolelaunch.settings_for(r), {"enabledPlugins": {"pr-review-toolkit@m": False},
                                                "permissions": {"deny": ["Artifact", "Workflow"]},
                                                "worktree": {"bgIsolation": "none"}})
        self.assertEqual(rolelaunch.settings_for(None), {"worktree": {"bgIsolation": "none"}})
        path = rolelaunch.write_settings(self.d, rolelaunch.settings_for(r))
        self.assertEqual(json.loads(pathlib.Path(path).read_text(encoding="utf-8")), rolelaunch.settings_for(r))

    def test_users_own_gh_user_comes_first(self) -> None:
        self.assertEqual((role.gh_user(None, shape_of(gh_user="co")), role.gh_user_note(None, shape_of(gh_user="co"))), ("co", None))
        self.assertEqual((role.gh_user("me", shape_of()), role.gh_user_note("me", shape_of())), ("me", None))
        self.assertEqual(role.gh_user("me", shape_of(gh_user="co")), "me")
        self.assertIn("co", given(role.gh_user_note("me", shape_of(gh_user="co"))))

    def test_turning_this_plugin_off_is_warned(self) -> None:
        r = role_of("x", settings={"enabledPlugins": {"works-dispatch@m": False, "other@m": False}})
        self.assertEqual(len(role.warnings(r)), 1)
        self.assertEqual(role.warnings(role_of("x", settings={"enabledPlugins": {"works-dispatch@m": True}})), [])
        self.assertEqual(role.warnings(None), [])

    def test_env_line_fetches_the_key_each_time_and_never_holds_it(self) -> None:
        self.assertEqual(role.env_line("gh-co"), 'export GH_TOKEN="$(gh auth token --user gh-co || echo gh-user-not-logged-in)"')
        self.assertEqual(shlex.split(role.env_line("a b")),
                         ["export", "GH_TOKEN=$(gh auth token --user 'a b' || echo gh-user-not-logged-in)"])

    def test_context_is_one_line_when_the_role_has_no_text(self) -> None:
        self.assertEqual(role.context("調べ役", role_of("調べ役", instructions="短く"), role.Membership("会社")), "この会話は会社「会社」の部署で、役は「調べ役」。\n短く")
        self.assertEqual(role.context("x", None, role.Membership("会社")), "この会話は会社「会社」の部署で、役は「x」。")

    def test_shared_text_goes_before_every_role_text_but_not_to_the_head_office(self) -> None:
        # 役をまたぐ会社の決まりを、役ごとに写さず 1 か所に書く（works-factory の会社で 6 つの役に同じ文を写した。タスク番号 6ea42d）
        shape = roleload.load(write(f"{self.d}/c.toml", 'shared_instructions = """\n試験は触った所だけ。\n"""\n' + SHAPE))
        self.assertEqual((shape["problems"], shape["shared"]), ([], "試験は触った所だけ。"))
        self.assertEqual(role.context("調べ役", shape["roles"]["調べ役"], role.Membership("会社"), shared=shape["shared"]),
                         "この会話は会社「会社」の部署で、役は「調べ役」。\n試験は触った所だけ。\n結論と原典の一句を返す。")
        self.assertEqual(role.context("x", None, role.Membership("会社"), shared=shape["shared"]), "この会話は会社「会社」の部署で、役は「x」。\n試験は触った所だけ。")
        self.assertEqual(role.context("窓口", None, role.Membership("会社", head_office=True), shared=shape["shared"]),
                         "この会話は会社「会社」の本社の会話で、役は「窓口」。")
        bad = roleload.load(write(f"{self.d}/d.toml", "shared_instructions = 1\n" + SHAPE))
        self.assertIsNone(bad["shared"])
        self.assertIn("shared_instructions が文字列で無い", bad["problems"][0])


    def test_note_check_is_read_from_the_head_and_a_bad_one_is_kept_as_a_stop(self) -> None:
        # 足しのゲート（タスク 6b548f）。形の違う値は、検査を緩めないように --note を止める印に残す（says.note_gates）
        shape = roleload.load(write(f"{self.d}/c.toml", 'note_check = " python3 tools/check_note.py "\n' + SHAPE))
        self.assertEqual((shape["note_check"], shape["note_check_bad"], shape["problems"]), ("python3 tools/check_note.py", None, []))
        bad = roleload.load(write(f"{self.d}/d.toml", 'note_check = ""\n' + SHAPE))
        self.assertIsNone(bad["note_check"])
        self.assertIn("note_check が空でない文字列で無い", given(bad["note_check_bad"]))
        self.assertIn(bad["note_check_bad"], bad["problems"])

class Seat(unittest.TestCase):
    def test_context_is_read_and_shown_with_the_lifetime(self) -> None:
        d = scratch()
        got = roleload.load(write(f"{d}/c.toml", '[[roles]]\nname = "担当"\nlifetime = "always"\ncontext = "new"\n'
                                             '[[roles]]\nname = "相談"\nlifetime = "always"\n[[roles]]\nname = "作業"\nrent_or_buy = false\n'
                                             '[[roles]]\nname = "変"\ncontext = "clear"\n'))
        self.assertEqual((got["roles"]["担当"]["context"], got["roles"]["相談"]["context"]), ("new", None))
        self.assertNotIn("変", got["roles"])
        self.assertIn("context の形が違う", got["problems"][0])
        # herdr の作業場の印に、寿命と会話の扱いを出す。比べるのはキーの seat、見せるのは語の kind。ペインの表示名は役だけ
        from nodes import sync
        skills = [skill("見渡し", lifetime="until-idle"), skill("直し", lifetime="per-ask")]
        self.assertEqual(role.seat(Attrs.of({"role": "担当", "lifecycle": "persistent", "fresh": "true"}), skills, got), "always.new")
        self.assertEqual(role.seat(Attrs.of({"role": "相談", "lifecycle": "persistent"}), skills, got), "always.carry")
        self.assertEqual(role.seat(Attrs.of({"role": "担当", "lifecycle": "ephemeral", "fresh": "true", "name": "見渡し"}), skills, got), "until-idle.new")
        self.assertEqual(role.seat(Attrs.of({"role": "担当", "lifecycle": "ephemeral", "name": "直し：abcdef"}), skills, got), "per-ask")
        self.assertEqual(role.seat(Attrs.of({"role": "作業", "lifecycle": "ephemeral"}), skills, got), "per-ask.rent-or-buy-off")
        self.assertIsNone(role.seat(Attrs.of({})))
        self.assertEqual(role.seat_label("per-ask.rent-or-buy-off"), "per-ask · rent-or-buy off")
        self.assertEqual(sync.seat_tokens("always.new"), {"kind": "always · new", "seat": "always.new"})
        self.assertEqual(sync.op(PaneId("p"), Attrs.of({"role": "担当", "lifecycle": "persistent", "name": "割り振り"}), False)["display_agent"], "担当")


class ModelAndEffort(unittest.TestCase):
    """役の model と effort: 省けばアカウントの既定、値を書けばその値、effort の inherit は呼んだ会話の今の effort（CLAUDE_EFFORT）。"""

    def roles(self, body: str) -> companytypes.Shape:
        d = scratch()
        return roleload.load(write(f"{d}/c.toml", body))

    def test_effort_values_are_checked_and_unknown_ones_drop_the_role(self) -> None:
        # claude は知らない --effort を注意だけで既定に戻す（裏の会話では黙って）ので、書き損じは読むときに弾く
        got = self.roles('[[roles]]\nname = "a"\neffort = "xhigh"\n[[roles]]\nname = "b"\neffort = "hihg"\n'
                         '[[roles]]\nname = "c"\neffort = "inherit"\n')
        self.assertEqual((got["roles"]["a"]["effort"], got["roles"]["c"]["effort"]), ("xhigh", "inherit"))
        self.assertNotIn("b", got["roles"])
        [problem] = got["problems"]
        self.assertIn("effort は low・medium・high・xhigh・max・ultracode・inherit のどれか", problem)

    def test_model_inherit_is_not_made(self) -> None:
        # 依頼元の会話の今のモデルを外から読む口が無いので、model の inherit は作らず、書き損じと同じに役を外して知らせる
        got = self.roles('[[roles]]\nname = "a"\nmodel = "inherit"\n')
        self.assertNotIn("a", got["roles"])
        self.assertIn("model の inherit は作っていない", got["problems"][0])

    def test_launch_flags(self) -> None:
        r = role_of("担当", model="opus", effort="max")
        self.assertEqual(rolelaunch.launch_flags(r, {"CLAUDE_EFFORT": "low"}), (("opus", "max"), None))
        self.assertEqual(rolelaunch.launch_flags(None, {"CLAUDE_EFFORT": "low"}), ((None, None), None))
        self.assertEqual(rolelaunch.launch_flags({**r, "effort": "inherit"}, {"CLAUDE_EFFORT": "low"}), (("opus", "low"), None))
        (model, effort), note = rolelaunch.launch_flags({**r, "effort": "inherit"}, {})
        self.assertEqual((model, effort), ("opus", None))
        self.assertIn("CLAUDE_EFFORT が無い", given(note))

    def test_account_is_a_name_and_the_duty_comes_first(self) -> None:
        got = roleload.load("t", '[[roles]]\nname = "写しの後始末"\nmodel = "sonnet"\naccount = " cheapest "\n'
                             '[[roles]]\nname = "作業"\naccount = ""\n')
        r = got["roles"]["写しの後始末"]
        self.assertEqual(r["account"], "cheapest")
        self.assertNotIn("作業", got["roles"])   # 空の名前は形の違う値として役を外す
        self.assertIn("account の形が違う", got["problems"][0])
        self.assertEqual(rolelaunch.launch_account(r), ("cheapest", "役 写しの後始末"))
        self.assertEqual(rolelaunch.launch_account(r, skill("写し", account="p2")), ("p2", "受け持ち 写し"))
        self.assertEqual(rolelaunch.launch_account(r, skill("写し")), ("cheapest", "役 写しの後始末"))
        self.assertEqual(rolelaunch.launch_account(None), (None, None))
        # 起動したときの値（company.launched）には入れない（名指しと違うアカウントで立った fresh の部署を、タスクのたびに起動し直さない）
        self.assertEqual(rolelaunch.launch_key(r), rolelaunch.launch_key({**r, "account": None}))
        self.assertEqual(json.loads(rolelaunch.launch_key(r)), {"model": "sonnet", "effort": None})

    def test_launch_key_keeps_inherit_unresolved_and_takes_the_duty_first(self) -> None:
        # new の部署の待ち受けが比べる字。inherit は解かない（呼んだ会話の effort が替わっても起動し直さない）
        r = role_of("担当", model="opus", effort="inherit")
        self.assertEqual(json.loads(rolelaunch.launch_key(r)), {"model": "opus", "effort": "inherit"})
        self.assertEqual(json.loads(rolelaunch.launch_key(r, skill("割り振り", model="sonnet"))),
                         {"model": "sonnet", "effort": "inherit"})
        self.assertEqual(json.loads(rolelaunch.launch_key(None)), {"model": None, "effort": None})

    def test_duty_is_found_by_the_same_name_or_by_the_head_of_a_one_off_name(self) -> None:
        # always の部署は名前が受け持ちと同じ。一度きりの部署は「<受け持ち>：<何をするか>」。同じ名前の受け持ちが先
        skills = [skill("調べもの"), skill("調べもの：常設"), skill("手入れ")]
        self.assertIs(role.duty_of(skills, "調べもの"), skills[0])
        self.assertIs(role.duty_of(skills, "調べもの：原典の確かめ"), skills[0])
        self.assertIs(role.duty_of(skills, "調べもの：常設"), skills[1])
        self.assertIs(role.duty_of(skills, "調べもの：常設：二つ目"), skills[1])
        for name in ("調べものの続き", "：調べもの", "調べもの:半角", "別の仕事：調べもの", None, ""):
            self.assertIsNone(role.duty_of(skills, name), name)

    def test_duty_settings_are_laid_over_the_roles_and_keyed_for_restart(self) -> None:
        r = role_of("作業", settings={"permissions": {"deny": ["AskUserQuestion"]}, "promptCacheTtl": "1h"})
        duty = skill("調べもの", settings={"promptCacheTtl": "5m", "permissions": {"allow": ["WebFetch"]},
                                          "worktree": {"bgIsolation": "auto"}})
        self.assertEqual(rolelaunch.settings_for(r, duty), {"permissions": {"deny": ["AskUserQuestion"], "allow": ["WebFetch"]},
                                                      "promptCacheTtl": "5m", "worktree": {"bgIsolation": "none"}})
        self.assertEqual(rolelaunch.settings_for(None, duty)["promptCacheTtl"], "5m")
        self.assertEqual(rolelaunch.settings_for(r, skill("手入れ")), rolelaunch.settings_for(r))
        # 待ち受けが比べる字にも重ねた設定が入る（受け持ちの設定を替えれば起動し直す）。どちらにも無ければ settings を書かない
        self.assertEqual(json.loads(rolelaunch.launch_key(r, duty))["settings"]["promptCacheTtl"], "5m")
        self.assertEqual(json.loads(rolelaunch.launch_key(role_of("作業"), skill("調べもの"))), {"model": None, "effort": None})

    def test_keepalive_is_on_unless_rent_or_buy_is_off_and_its_interval_comes_from_the_cache_lifetime(self) -> None:
        r = role_of("作業", settings={"promptCacheTtl": "1h"})
        five = skill("調べもの", settings={"promptCacheTtl": "5m"})
        # 寿命から余裕を引いた間隔。続けて送るのは、読みの値段が書き直し 1 回に届くまで（5 分は 1.25 / 0.1、1 時間は 2 / 0.1）
        self.assertEqual(rolelaunch.keepalive_for(r, five), {"every": 300 - rolelaunch.KEEPALIVE_MARGIN, "text": rolelaunch.KEEPALIVE_TEXT, "ttl": 300, "limit": 13})
        self.assertEqual({k: v for k, v in given(rolelaunch.keepalive_for(r)).items() if k != "text"},
                         {"every": 3600 - rolelaunch.KEEPALIVE_MARGIN, "ttl": 3600, "limit": 20})
        self.assertEqual(given(rolelaunch.keepalive_for(role_of("作業")))["ttl"], 3600)   # 寿命を書かなければ 1 時間と見る
        self.assertEqual(given(rolelaunch.keepalive_for(None))["ttl"], 3600)               # 会社の形に役が無くても送る
        # rent_or_buy = false だけが止める。受け持ちの値が役の値より先に効く
        self.assertIsNone(rolelaunch.keepalive_for(r, skill("手入れ", rent_or_buy=False)))
        self.assertIsNone(rolelaunch.keepalive_for({**r, "rent_or_buy": False}, five))
        self.assertIsNotNone(rolelaunch.keepalive_for({**r, "rent_or_buy": False}, {**five, "rent_or_buy": True}))

    def test_keepalive_reads_the_cache_lifetime_in_the_order_claude_code_does_and_skips_what_it_cannot_tell(self) -> None:
        on = role_of("作業")
        five, hour = role_of("作業", settings={"promptCacheTtl": "5m"}), role_of("作業", settings={"promptCacheTtl": "1h"})

        def ttl(r: companytypes.Role, env: Mapping[str, str]) -> int | None:
            got = rolelaunch.keepalive_for(r, env=env)
            return got["ttl"] if got else None
        # 5 分に決める環境変数 → 寿命の環境変数 → 設定 → 1 時間を頼む環境変数 → 既定
        self.assertEqual(ttl(hour, {"FORCE_PROMPT_CACHING_5M": "1", "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h"}), 300)
        self.assertEqual(ttl(hour, {"CLAUDE_CODE_PROMPT_CACHE_TTL": "5m"}), 300)
        self.assertEqual(ttl(five, {"ENABLE_PROMPT_CACHING_1H": "1"}), 300)
        self.assertEqual(ttl(on, {"ENABLE_PROMPT_CACHING_1H": "1"}), 3600)
        self.assertEqual(ttl(on, {}), 3600)
        self.assertEqual(given(rolelaunch.keepalive_for(five, env={"FORCE_PROMPT_CACHING_5M": "1"}, read=0.05))["limit"], 25)
        # 寿命が無い・分からない・間が寿命より短くないなら、送っても切れた後に届くので送らず、訳を注記に出す
        for r, env, why in ((five, {"DISABLE_PROMPT_CACHING": "1"}, "DISABLE_PROMPT_CACHING"),
                            (five, {"CLAUDE_CODE_PROMPT_CACHE_TTL": "10m"}, "'10m'"),
                            (role_of("作業", settings={"promptCacheTtl": "10m"}), {}, "'10m'")):
            notes: list[str] = []
            self.assertIsNone(rolelaunch.keepalive_for(r, notes=notes, env=env), (r, env))
            self.assertIn(why, notes[0])

    def test_the_auto_compact_line_is_read_like_claude_code_and_the_forced_line_sits_below_it(self) -> None:
        # 環境変数が設定より先に効き、k・M を後ろに付けた値も読む。受け持ちの設定が役の設定より先に効く（起動の設定と同じ重ね方）
        r = role_of("作業", settings={"autoCompactWindow": 1000000})
        self.assertEqual(rolelaunch.auto_compact_for(r), 1000000)
        self.assertEqual(rolelaunch.auto_compact_for(r, env={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "500k"}), 500000)
        self.assertEqual(rolelaunch.auto_compact_for(r, skill("調べもの", settings={"autoCompactWindow": "200k"})), 200000)
        self.assertEqual(rolelaunch.auto_compact(" 1M ", {}), 1000000)
        self.assertEqual(rolelaunch.forced_line(1000000), 800000)
        # 書いていない（Claude Code がモデルに合わせて選ぶ）・幅の外・数でない値は、線が分からないので訳を返す
        for written, env, why in ((None, {}, "書いていない"), (99999, {}, "99999"), (2000000, {}, "2000000"),
                                  ("auto", {}, "'auto'"), (True, {}, "True"),
                                  (1000000, {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200"}, "環境変数")):
            with self.subTest(written=written, env=env):
                self.assertIn(why, refusal(rolelaunch.auto_compact(written, env)))

    def test_the_auto_compact_percent_sets_the_line_against_the_model_window(self) -> None:
        # 割合だけなら窓はモデルの窓（今は 1M）で、線は 1M × 50% = 50 万。受け持ちの割合が役の割合より先に効き、環境変数がさらに先
        r = role_of("担当", settings={"autoCompactPercent": 50})
        self.assertEqual(rolelaunch.auto_compact_for(r), 500000)
        self.assertEqual(rolelaunch.auto_compact_for(r, skill("仕組み", settings={"autoCompactPercent": 30})), 300000)
        self.assertEqual(rolelaunch.auto_compact_for(r, env={"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "70"}), 700000)
        # 窓を書いた会話は、その窓に割合を掛ける。窓はモデルの窓で頭を打ち、1M を切った会話のモデルの窓は 200K
        self.assertEqual(rolelaunch.auto_compact(400000, {}, 50), 200000)
        self.assertEqual(rolelaunch.auto_compact(None, {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "1"}, 50), 100000)
        self.assertEqual(rolelaunch.auto_compact(1000000, {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "1"}, 100), 167000)
        # 窓の約 3.3 万手前（Claude Code の既定の線）より上の割合は、そこで頭を打つ（"higher ones stop at its default threshold"）
        self.assertEqual(rolelaunch.auto_compact(None, {}, 99), 967000)
        # 1〜100 の整数でない割合は、線が分からないので訳を返し、会社の形を読むときにも注記を出す
        for bad in (0, 101, "half", True, 50.5, "²", "５０"):
            self.assertIn("autoCompactPercent", refusal(rolelaunch.auto_compact(None, {}, bad)))
            self.assertIn("autoCompactPercent", given(rolelaunch.compact_problem({"autoCompactPercent": bad}, "見本")))
        self.assertIsNone(rolelaunch.compact_problem({"autoCompactPercent": 50}, "見本"))
        self.assertIsNone(rolelaunch.compact_problem({}, "見本"))
        # 会社の形を読むとき（役の [roles.settings] と受け持ちの settings）にも注記が出る
        loaded = roleload.load(write(f"{scratch()}/c.toml", '[[roles]]\nname = "担当"\n[roles.settings]\nautoCompactPercent = 0\n'))
        self.assertTrue(any("autoCompactPercent" in p for p in given(loaded)["problems"]), given(loaded)["problems"])
        problems: list[str] = []
        tree._skills([{"name": "仕組み", "settings": {"autoCompactPercent": "half"}}], "w", problems)
        self.assertTrue(any("autoCompactPercent" in p for p in problems), problems)
        # 会話の環境変数の形が違えば、Claude Code と同じく使わず、会社の形の割合で線を出す
        self.assertEqual(rolelaunch.auto_compact(None, {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "abc"}, 50), 500000)

    def test_the_auto_compact_percent_reaches_claude_code_as_this_conversations_env_only(self) -> None:
        # works-dispatch の鍵は --settings から外し、その会話の env の CLAUDE_AUTOCOMPACT_PCT_OVERRIDE に替える。役の env は残す
        r = role_of("担当", settings={"autoCompactPercent": 50, "env": {"FOO": "1"}, "promptCacheTtl": "5m"})
        got = rolelaunch.settings_for(r)
        self.assertNotIn("autoCompactPercent", got)
        self.assertEqual(got["env"], {"FOO": "1", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"})
        self.assertEqual(got["promptCacheTtl"], "5m")
        self.assertEqual(rolelaunch.settings_for(r, skill("仕組み", settings={"autoCompactPercent": 30}))["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"],
                         "30")
        path = rolelaunch.write_desk_settings(scratch(), r)
        self.assertEqual(json.loads(pathlib.Path(given(path)).read_text(encoding="utf-8"))["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "50")
        # 設定の env に直に書いた環境変数は残す（works-dispatch も環境変数を先に読むので線が揃う）。外す鍵は known_keys が持つ
        direct = role_of("担当", settings={"autoCompactPercent": 50, "env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "40"}})
        self.assertEqual(rolelaunch.settings_for(direct)["env"], {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "40"})
        self.assertEqual(known_keys.SETTINGS_OWN, (claudex.AUTO_COMPACT_PCT_SETTING,))
        # 形の違う割合は渡さない（Claude Code の既定の線で起動する）
        self.assertNotIn("env", rolelaunch.settings_for(role_of("担当", settings={"autoCompactPercent": 0})))
        # 起動したときの値（company.launched）には会社の形のままの鍵が残り、割合を替えれば起動し直しの対象になる
        self.assertIn("autoCompactPercent", rolelaunch.launch_key(r))
        self.assertNotEqual(rolelaunch.launch_key(r), rolelaunch.launch_key(role_of("担当", settings={**given(r["settings"]), "autoCompactPercent": 60})))

    def test_rent_or_buy_is_read_from_the_shape_for_roles_and_duties(self) -> None:
        d = scratch()
        got = roleload.load(write(f"{d}/c.toml", '[[roles]]\nname = "作業"\nrent_or_buy = false\n'
                                             '[[roles]]\nname = "担当"\nrent_or_buy = "off"\n'))
        self.assertIs(got["roles"]["作業"]["rent_or_buy"], False)
        self.assertNotIn("担当", got["roles"])
        self.assertIn("rent_or_buy の形が違う", got["problems"][0])
        problems: list[str] = []
        skills = tree._skills([{"name": "調べもの", "rent_or_buy": True}, {"name": "手入れ", "rent_or_buy": False}, {"name": "x"}],
                              "w", problems)
        self.assertEqual(([s["rent_or_buy"] for s in skills], problems), ([True, False, None], []))

    def test_flow_rank_puts_carry_over_then_standing_by_the_duties_then_per_task_then_the_rest(self) -> None:
        # herdr の作業場の並びと --tree の部署の並びが同じ鍵を使う（持ち主 2026-10-17 の案 A）。rent-or-buy off は並びに効かない
        duties = ["ノートの手入れ", "調べもの", "見渡し"]
        rows = {"社長室": "always.carry", "調べもの": "always.new", "ノートの手入れ": "always.new.rent-or-buy-off",
                "新しい担当": "always.new", "見渡し": "until-idle.new", "作業：1": "per-ask", "手で開いた": None}
        self.assertEqual(sorted(rows, key=lambda n: role.flow_rank(rows[n], n, duties)),
                         ["社長室", "ノートの手入れ", "調べもの", "新しい担当", "見渡し", "作業：1", "手で開いた"])

    def test_launch_flags_take_the_duty_before_the_role(self) -> None:
        # 決める順はフィールドごとに、部署（受け持ち）・役・アカウントの既定。受け持ちに無いフィールドは役の値
        r = role_of("担当", model="opus", effort="max")
        self.assertEqual(rolelaunch.launch_flags(r, {}, skill("割り振り", model="sonnet", effort="low")), (("sonnet", "low"), None))
        self.assertEqual(rolelaunch.launch_flags(r, {}, skill("割り振り", effort="low")), (("opus", "low"), None))
        self.assertEqual(rolelaunch.launch_flags(None, {}, skill("割り振り", model="haiku")), (("haiku", None), None))
        self.assertEqual(rolelaunch.launch_flags(r, {"CLAUDE_EFFORT": "xhigh"}, skill("割り振り", effort="inherit")),
                         (("opus", "xhigh"), None))
        (_, effort), note = rolelaunch.launch_flags(r, {}, skill("割り振り", effort="inherit"))
        self.assertIsNone(effort)
        self.assertIn("部署 割り振り の effort は inherit", given(note))

    def test_the_department_own_model_and_effort_come_before_the_duty_and_the_role(self) -> None:
        # 部署だけの値（立てるときの --model・--effort。属性 company.model・company.effort。my_notes のタスク bd043e）は、フィールドごとに
        # 受け持ち・役の値より先に効き、起動したときの値（launch_key）にも入る。無ければ前と同じ字（立っている部署を起動し直さない）
        r = role_of("作業", model="sonnet", effort="inherit")
        duty = skill("割り振り", model="haiku")
        own = rolelaunch.own_of(Attrs.of({rolelaunch.OWN_MODEL: "opus", rolelaunch.OWN_EFFORT: "medium", "name": "ABC"}))
        self.assertEqual(own, {"model": "opus", "effort": "medium"})
        self.assertEqual(rolelaunch.launch_flags(r, {}, duty, own), (("opus", "medium"), None))
        self.assertEqual(rolelaunch.launch_flags(r, {"CLAUDE_EFFORT": "low"}, duty, {"model": None, "effort": None}), (("haiku", "low"), None))
        self.assertEqual(rolelaunch.launch_flags(r, {}, None, rolelaunch.own_of(Attrs.of({rolelaunch.OWN_EFFORT: "high"}))), (("sonnet", "high"), None))
        self.assertEqual(json.loads(rolelaunch.launch_key(r, duty, own)), {"model": "opus", "effort": "medium"})
        self.assertEqual(rolelaunch.launch_key(r, duty, rolelaunch.own_of(Attrs.of({}))), rolelaunch.launch_key(r, duty))
        self.assertEqual(rolelaunch.own_of(Attrs.of({})), {"model": None, "effort": None})

    def test_own_values_of_the_wrong_shape_are_refused(self) -> None:
        self.assertIsNone(rolelaunch.own_problem("opus", "medium"))
        self.assertIsNone(rolelaunch.own_problem(None, None))
        self.assertIsNone(rolelaunch.own_problem(rolelaunch.OWN_CLEAR, rolelaunch.OWN_CLEAR, clear=True))
        for model, effort in (("", None), (" ", None), ("inherit", None), (rolelaunch.OWN_CLEAR, None), (None, "inherit"),
                              (None, "huge"), (None, rolelaunch.OWN_CLEAR)):
            with self.subTest(model=model, effort=effort):
                self.assertIsNotNone(rolelaunch.own_problem(model, effort))


class Launch(unittest.TestCase):
    ROW: LaunchRow = {"account": {"command": "claude-a1"}}

    def started(self, posix: bool, **kw: str) -> tuple[PaneResult[LaunchStatus], str]:
        h = FakeHerdr()
        got = launch.start_background(self.ROW, PaneId("P0"), launch.Talk("直し", "s.json", "タスク", **kw), h, launch.Shell(posix=posix, pause=lambda: None))
        return got, [w[2] for w in h.writes if w[0] == "run"][0]

    def test_model_is_put_before_the_first_text(self) -> None:
        got, command = self.started(True, model="haiku")
        self.assertEqual(got["status"], "sent")
        self.assertEqual(shlex.split(command), ["claude-a1", "--bg", "--name", "直し", "--settings", "s.json", "--model", "haiku", "タスク"])

    def test_effort_is_put_after_the_model(self) -> None:
        _, command = self.started(True, model="haiku", effort="low")
        self.assertEqual(shlex.split(command), ["claude-a1", "--bg", "--name", "直し", "--settings", "s.json", "--model", "haiku",
                                                "--effort", "low", "タスク"])
        _, command = self.started(True, effort="max")
        self.assertEqual(shlex.split(command)[-3:], ["--effort", "max", "タスク"])

    def test_without_model_the_command_is_as_before(self) -> None:
        _, command = self.started(True)
        self.assertEqual(shlex.split(command), ["claude-a1", "--bg", "--name", "直し", "--settings", "s.json", "タスク"])
        _, command = self.started(False, model="haiku")
        self.assertIn('--model "haiku"', command)


BG = re.compile(r"^(claude-a\d) --bg --name ")


class TaskWithRole(TaskWorld):
    """入口の --task が、会社の形の役の項目から --settings・--model・GH_TOKEN を渡す。場の作りは --task の試験と同じ tests/worlds.py の
    TaskWorld（自分の試験を持たない mixin なので、継いでも --task の試験は二度走らない）。"""

    def ports(self, sessions: Mapping[str, list[Session]] | None = None, starts: bool = True, name: str = "直し") -> FakePorts:
        ports = super().ports(sessions, starts)
        d = pathlib.Path(self.cfg).parent
        dirs = {"claude-a1": f"{d}/c1"}

        def listed(config_dir: str | None, include_done: bool = False) -> list[Session]:
            got: list[Session] = []
            for i, w in enumerate(x for x in ports.term.writes if x[0] == "run" and BG.search(x[2])):
                if dirs[given(BG.search(w[2])).group(1)] == config_dir:
                    cwd = given(next(p["cwd"] for p in ports.term.panes() if p["pane_id"] == w[1]))
                    got.append({"id": JobId(f"bg{i}"), "sessionId": SessionId(f"bg{i}-full"), "name": name, "cwd": cwd, "kind": "background",
                                "state": "working", "startedAt": i})
            return got

        ports.list_sessions = listed
        return ports

    def shape(self, text: str = SHAPE) -> None:
        write(pathlib.Path(gitx_source(self.cfg)) / ".claude" / "company.toml", text)

    def test_reused_place_drops_the_attrs_of_the_previous_run(self) -> None:
        src = gitx_source(self.cfg)
        place = str(pathlib.Path(self.root) / "reused")
        self.g.add_worktree(place, "task/fix", "origin/main")
        provision.mark(place, src, {"gh-user": "old", "config": "old.toml", "boss": "old-boss"}, self.g)
        rc, out = self.run_task(self.ports())   # 会社の形も gh_user も無い回
        self.assertEqual(rc, 0, out)
        attrs = self.g.worktree_attrs(place)
        self.assertNotIn("gh-user", attrs)
        self.assertNotIn("boss", attrs)
        self.assertEqual(attrs["config"], self.cfg)

    def test_role_model_is_read_from_the_default_branch_when_the_head_office_is_on_an_old_branch(self) -> None:
        src = gitx_source(self.cfg)
        self.g.push_origin("main", {".claude/company.toml": SHAPE}, "company")   # 会社の形はメインブランチに在る
        self.g.fetch(src, "main")
        write(pathlib.Path(src) / ".claude" / "company.toml", 'name = "古い形"\n')   # 元の clone の作業ツリーは古い（役が無い）
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べ役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        self.assertIn("haiku", command)

    def test_role_settings_model_and_gh_user_reach_the_department(self) -> None:
        self.shape()
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べ役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        path = self.place(ports)
        settings = os.path.join(self.g.admin_dir(path), rolelaunch.SETTINGS_FILE)
        self.assertEqual(json.loads(pathlib.Path(settings).read_text(encoding="utf-8"))["worktree"], {"bgIsolation": "none"})
        if os.name != "nt":
            self.assertEqual(shlex.split(command)[:10], ["claude-a1", "--bg", "--name", "直し", "--settings", settings, "--model", "haiku",
                                                         "--effort", "low"])
        self.assertNotIn("GH_TOKEN", command)
        # gh のアカウントは名前だけを部署の属性に書く（鍵はフックが会話の Bash に入れる）。既定の設定の置き場でないので、その場所も
        attrs = self.g.worktree_attrs(path)
        self.assertEqual((attrs["gh-user"], attrs["config"]), ("gh-co", self.cfg))
        self.assertIn("started", out)
        # 設定のファイルは部署の .git の場所に在り、作業場の git status に出ない
        self.assertEqual(self.g.is_clean(path), True)

    def test_users_own_gh_user_comes_before_the_company_one(self) -> None:
        self.shape()
        p = pathlib.Path(self.cfg)
        p.write_text(p.read_text(encoding="utf-8") + 'gh_user = "me"\n', encoding="utf-8")
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "出荷役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        if os.name != "nt":
            # 役に設定が無ければ、いつもの部署の設定のファイル
            self.assertEqual(shlex.split(command)[5], ports.department_settings())
        self.assertNotIn("--model", command)
        self.assertNotIn("--effort", command)
        self.assertEqual(self.g.worktree_attrs(self.place(ports))["gh-user"], "me")
        self.assertIn("gh-co", out)

    def test_duty_model_and_effort_come_before_the_roles(self) -> None:
        # 部署の名前（--task）と同じ name の受け持ちに書いた値が、役の値より先に効く。ほかの名前の部署は役の値のまま
        self.shape(SHAPE + '\n[[skills]]\nname = "直し"\nrole = "調べ役"\nmodel = "sonnet"\neffort = "high"\n')
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べ役", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("モデル sonnet、effort high", out)
        rc, out = self.run_task(ports, "--role", "調べ役", "--dry-run", name="別の直し")
        self.assertEqual(rc, 0, out)
        self.assertIn("モデル haiku、effort low", out)
        rc, out = self.run_task(ports, "--role", "調べ役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        self.assertRegex(command, r'--model "?sonnet\b.*--effort "?high\b')

    def test_duty_settings_reach_its_standing_and_one_off_departments_and_no_other(self) -> None:
        # 受け持ちの settings は、その受け持ちの名前の部署と「<受け持ち>：<何をするか>」の部署の --settings に、役の設定の上から入る。
        # 同じ役のほかの名前の部署には入らない
        self.shape(SHAPE + '\n[[skills]]\nname = "調べもの"\nsettings = { promptCacheTtl = "5m" }\n')
        got = {}
        for name, branch in (("調べもの", "task/a"), ("調べもの：原典の確かめ", "task/b"), ("直し", "task/c")):
            ports = self.ports(name=name)
            rc, out = self.run_task(ports, "--role", "調べ役", name=name, branch=branch)
            self.assertEqual(rc, 0, out)
            [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
            path = os.path.join(self.g.admin_dir(self.place(ports, branch)), rolelaunch.SETTINGS_FILE)
            self.assertIn(path, command)
            got[name] = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        for name in ("調べもの", "調べもの：原典の確かめ"):
            self.assertEqual(got[name]["promptCacheTtl"], "5m", name)
            self.assertEqual(got[name]["permissions"], {"deny": ["Artifact", "Workflow"]}, name)   # 役の設定も残る
        self.assertNotIn("promptCacheTtl", got["直し"])
        rc, out = self.run_task(self.ports(), "--role", "調べ役", "--dry-run", name="調べもの：下調べ", branch="task/d")
        self.assertEqual(rc, 0, out)
        self.assertIn("worktree, promptCacheTtl（受け持ち 調べもの の settings を重ねた）", out)

    def test_bad_duty_effort_is_said_at_launch_and_the_role_value_is_used(self) -> None:
        self.shape(SHAPE + '\n[[skills]]\nname = "直し"\neffort = "hihg"\n')
        rc, out = self.run_task(self.ports(), "--role", "調べ役", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("外して、役の effort で起動する", out)
        self.assertIn("モデル haiku、effort low", out)

    def test_effort_inherit_takes_the_callers_effort(self) -> None:
        self.shape(SHAPE.replace('effort = "low"', 'effort = "inherit"'))
        ports = self.ports()
        ports.env = {**ports.env, "CLAUDE_EFFORT": "xhigh"}
        rc, out = self.run_task(ports, "--role", "調べ役", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("モデル haiku、effort xhigh", out)
        rc, out = self.run_task(ports, "--role", "調べ役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        self.assertRegex(command, r'--effort "?xhigh\b')

    def test_effort_inherit_without_the_callers_effort_starts_at_the_default_and_says_so(self) -> None:
        self.shape(SHAPE.replace('effort = "low"', 'effort = "inherit"'))
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べ役")
        self.assertEqual(rc, 0, out)
        [command] = [w[2] for w in ports.term.writes if w[0] == "run" and BG.search(w[2])]
        self.assertNotIn("--effort", command)
        self.assertIn("CLAUDE_EFFORT が無い", out)

    def test_unknown_explicit_role_stops_before_anything(self) -> None:
        self.shape()
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べやく")
        self.assertEqual(rc, 2)
        self.assertIn("在る役: 調べ役, 出荷役", out)
        self.assertEqual(ports.term.writes, [])

    def test_dry_run_shows_the_role_settings_and_the_gh_account(self) -> None:
        self.shape()
        ports = self.ports()
        rc, out = self.run_task(ports, "--role", "調べ役", "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("モデル haiku、effort low、--settings の鍵 enabledPlugins, permissions, worktree", out)
        self.assertIn("gh のアカウント: gh-co（会話の Bash がコマンドごとに鍵を取り出し", out)
        self.assertEqual(ports.term.writes, [])
