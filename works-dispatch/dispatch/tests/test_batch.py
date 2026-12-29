"""束（[land] batch を 2 以上にした会社で、列の先頭の --land が後ろに待つ部署のブランチを重ねて 1 回のゲートで入れる。
docs/specs/2026-10-26-land-batch-design.md。landing.py・landbatch.py・nodes/batch.py・nodes/land.py・nodes/landqueue.py）。

決めるだけの関数（batch.select・adopt_step・upcoming・finished）は表で試す。重ねる・受け取る・ゲートの流れは、git の
振る舞い（rebase --onto・reset --keep・merge-tree）そのものを見るので、一時のフォルダの本物の git で試す（land_cases の World と同じ形）。
乗る札は、列の置き場に後ろの時刻の札と名乗りを置いて作る（作ったばかりの札はロックが無くても生きていると見る。landqueue.GRACE）。
"""

from __future__ import annotations

import contextlib
import os
import time
import typing
import unittest

from taskcore.logs import InboxDir
from deptattrs import Attrs
from . import DISPATCH  # noqa: F401
import gitx
import landgate
import landverify
import wake_handoff
from nodes import batch, land, landqueue

from .land_cases import QUEUE_RULES, LandCase, Ports, World, commit, git
from . import scratch, write
from .typed import given, wake_plan

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Unpack

    from batchtypes import TicketFacts
    from companytypes import LandRules
    from landtypes import Checker

RULES = QUEUE_RULES + "batch = 3\n"


def fact(**kw: Unpack[TicketFacts]) -> TicketFacts:
    """batch.select に渡す札の事実（乗れる形が既定）。"""
    return {"ticket": kw.get("ticket", "t"), "who": ("d", "feat/d"), "alive": True, "path": "/p", "landed": False,
            "same": True, "clean": True, "suspect": False, **kw}


class Select(unittest.TestCase):
    def test_closes_at_the_first_ticket_that_cannot_ride_and_skips_landed_ones(self) -> None:
        cases = [
            (fact(ticket="2", who=None), "名乗らない札（--queue-run など）"),
            (fact(ticket="2", alive=False), "札が列を抜けた"),
            (fact(ticket="2", path=None), "部署の場所が見つからない"),
            (fact(ticket="2", unadopted=True), "前の束で入った中身をまだ受け取っていない"),
            (fact(ticket="2", same=False), "取り込みの決まりが束ね役と違う"),
            (fact(ticket="2", clean=False), "未コミットの変更が有る"),
            (fact(ticket="2", suspect=True), "疑いの印が有る（前の束が赤だった）"),
        ]
        for bad, why in cases:
            with self.subTest(why=why):
                riders, closed, got = batch.select([fact(ticket="1"), bad, fact(ticket="3")], 4)
                self.assertEqual(([f["ticket"] for f in riders], given(closed)["ticket"], got), (["1"], "2", why))
        riders, closed, reason = batch.select([fact(ticket="1", landed=True), fact(ticket="2"), fact(ticket="3"), fact(ticket="4")], 3)
        self.assertEqual(([f["ticket"] for f in riders], given(closed)["ticket"], reason), (["2", "3"], "4", "束の上限"))
        self.assertEqual(batch.select([fact(ticket="1")], 4)[1:], (None, None))

    def test_adopt_step(self) -> None:
        self.assertEqual(batch.adopt_step(True, "o", "o", True), "reset")
        self.assertEqual(batch.adopt_step(True, "n", "o", True), "onto")
        self.assertEqual(batch.adopt_step(False, "o", "o", True), "dirty")
        self.assertEqual(batch.adopt_step(False, "n", "o", False), "none")   # 部署が書き換えた: 汚れていても今の道へ

    def test_upcoming_estimates_the_next_batch_from_names_and_marks(self) -> None:
        a, b, c, d = (("a", "feat/a"), ("b", "feat/b"), ("c", "feat/c"), ("d", "feat/d"))
        self.assertEqual(batch.upcoming([("1", a), ("2", b), ("3", c), ("4", d)], 3, {}), ["1", "2", "3"])
        self.assertEqual(batch.upcoming([("1", None), ("2", b)], 3, {}), ["1"])   # 名乗らない札は 1 本で走る
        self.assertEqual(batch.upcoming([("1", a), ("2", b), ("3", c)], 3, {"feat/b": "x"}), ["1"])
        self.assertEqual(batch.upcoming([("1", a), ("2", b)], 3, {"feat/a": "x"}), ["1"])
        self.assertEqual(batch.upcoming([], 3, {}), [])


class ReadRules(unittest.TestCase):
    def rules(self, text: str) -> LandRules:
        return land.read_rules("/c.toml", None, text)

    def test_batch_defaults_to_one_and_needs_a_queue(self) -> None:
        self.assertEqual(self.rules(QUEUE_RULES)["batch"], 1)
        self.assertEqual(self.rules(RULES)["batch"], 3)
        self.assertIn("land.batch を 2 以上にするなら land.queue（列の置き場）が要る",
                      " ".join(self.rules(RULES.replace('queue = "land-queue"\n', ""))["problems"]))
        for bad in ("0", "true", '"4"'):
            with self.subTest(bad=bad):
                self.assertTrue(self.rules(QUEUE_RULES + f"batch = {bad}\n")["problems"])


class Marks(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = scratch(prefix="dispatch-batch-")

    def test_suspects_and_batches_round_trip(self) -> None:
        self.assertEqual(landqueue.suspects(self.queue), {})
        landqueue.set_suspects(self.queue, {"feat/b": "s"})
        self.assertEqual(landqueue.suspects(self.queue), {"feat/b": "s"})
        landqueue.set_suspects(self.queue, {})
        self.assertFalse(os.path.exists(os.path.join(self.queue, landqueue.SUSPECTS)))
        landqueue.write_batch(self.queue, "t1", {"candidate": "c", "members": []})
        self.assertEqual(landqueue.batches(self.queue), [("t1", {"candidate": "c", "members": []})])
        landqueue.drop_batch(self.queue, "t1")
        self.assertEqual(landqueue.batches(self.queue), [])

    def test_a_rider_that_leaves_before_its_turn_says_the_leader_may_have_landed_it(self) -> None:
        said: list[str] = []
        blocker = os.path.join(self.queue, f"{time.time_ns() - 10**9:020d}-1.ticket")   # 前に居る生きた札（作ったばかり）
        open(blocker, "w").close()

        def sleep(_: float) -> None:
            mine = [n for n in landqueue.alive(self.queue) if n != os.path.basename(blocker)]
            landqueue.mark_riders(self.queue, mine, "a")
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            with landqueue.turn(self.queue, say=said.append, sleep=sleep, name=("b", "feat/b")):
                pass
        self.assertIn("束に乗っていたので、束ね役 a が入れたかもしれない", said[-1])
        self.assertEqual(sorted(n for n in os.listdir(self.queue) if n != "lock"), [os.path.basename(blocker)])


class Depts(Ports):
    """部署 a・b・c（feat/a・feat/b・feat/c）を持つ本物の git の口。"""

    def __init__(self, world: World, places: Mapping[str, str]) -> None:
        super().__init__(world)
        self.by_path = {os.path.realpath(p): {"name": n, "session": f"s-{n}", "role": "worker"} for n, p in places.items()}

    def attrs(self, path: str) -> Attrs:
        return Attrs.of(self.by_path.get(os.path.realpath(path), {}))


class Bundle(LandCase):
    """3 つの部署のブランチを 1 回のゲートで入れ、乗った部署が自分の --land で受け取る。"""

    rules = RULES

    def setUp(self) -> None:
        super().setUp()
        self.w = World(self.tmp, {".claude/company.toml": self.rules, "README.md": "r\n"})
        self.places = {"a": self.w.dept}
        for n in ("b", "c"):
            self.places[n] = os.path.join(self.tmp, "wt", n)
            git("-C", self.w.source, "worktree", "add", "-q", "-b", f"feat/{n}", self.places[n], "origin/main")
        self.ports = Depts(self.w, self.places)
        self.queue = os.path.join(self.w.source, ".git", "land-queue")
        self.gates: list[tuple[str, dict[str, str]]] = []

    def work(self, n: str, rel: str | None = None, text: str | None = None) -> str:
        write(os.path.join(self.places[n], rel or f"{n}.txt"), text or f"{n}\n")
        return commit(self.places[n], f"部署 {n} の作業")

    def wait(self, *names: str) -> dict[str, str]:
        """乗る札: 後ろの時刻の札と名乗りを列の置き場に置く（束ね役の札より後ろに並ぶ）。"""
        os.makedirs(self.queue, exist_ok=True)
        out: dict[str, str] = {}
        for i, n in enumerate(names, 1):
            t = f"{time.time_ns() + i * 10**12:020d}-9{i}.ticket"
            open(os.path.join(self.queue, t), "w").close()
            write(os.path.join(self.queue, t + landqueue.WHO), f"{n}\nfeat/{n}\n")
            out[n] = t
        return out

    def leave(self, ticket: str) -> None:
        for suffix in ("", landqueue.WHO, landqueue.RIDER):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(self.queue, ticket + suffix))

    def checker(self, *culprits: str) -> Checker:
        """culprits の名の部署のファイルが 2 つとも（1 つならそれが）在る場所で赤になるゲート。"""
        def run(command: str, cwd: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
            self.gates.append((cwd, dict(env or {})))
            return (1, "落ちた") if culprits and all(os.path.exists(os.path.join(cwd, f"{n}.txt")) for n in culprits) else (0, "")
        return run

    def g_base(self, n: str) -> str | None:
        return gitx.worktree_attrs(self.places[n]).get("base")

    def on_main(self, rel: str) -> bool:
        return subprocess_ok(["git", "--git-dir", self.w.remote, "cat-file", "-e", f"refs/heads/main:{rel}"])

    def the_batch(self) -> tuple[list[str], dict[str, str]]:
        """控えに残った 1 つの束の、(部署の名前の並び, 名前 → 重ねた commit)。"""
        ((_, record),) = landqueue.batches(self.queue)
        return [m["name"] for m in record["members"]], {m["name"]: m["stacked"] for m in record["members"]}

    def adopt(self, name: str) -> str | None:
        """部署の待ち受けの追いつき（follow_main）が、束で入った写しを受け取る。会話へ言う文（受け取る物が無ければ None）。"""
        return wake_handoff.adopt_batch(wake_plan(self.places[name], InboxDir(""), session=None, root=self.w.source, company=""), Attrs.of({"role": "worker"}), "main")

    def test_three_branches_go_in_with_one_gate_and_riders_adopt_on_their_own_land(self) -> None:
        heads = {n: self.work(n) for n in ("a", "b", "c")}
        tickets = self.wait("b", "c")
        code, out = self.land(self.w, self.ports, checker=self.checker(), name="a")
        self.assertEqual(code, 0, out)
        ((cwd, env),) = self.gates   # 3 本を 1 回のゲートで入れる
        self.assertNotEqual(os.path.realpath(cwd), os.path.realpath(self.w.dept))   # 一時の場所で回す
        names, stacked = self.the_batch()
        self.assertEqual(names, ["a", "b", "c"])
        # 初見の読み手のゲートは、重ねた先頭（束の全員の変更）を読み、控えの鍵に束の印を付け、帰属は束ね役のブランチに寄せる
        self.assertEqual((env[landgate.WORKS_LAND_KEY], env[landgate.WORKS_LAND_BRANCH], env[landgate.WORKS_LAND_TIP]),
                         ("feat/a batch", "feat/a", stacked["c"]))
        self.assertTrue(all(self.on_main(f"{n}.txt") for n in "abc"))
        self.assertEqual(gitx.rev(self.w.source, "refs/heads/feat/b"), heads["b"])   # 束ね役は乗った部署の場所を書かない
        self.assertEqual(stacked["a"], heads["a"])
        self.assertFalse([n for n in os.listdir(self.queue) if n.endswith(landqueue.RIDER)])
        # 乗った部署 b が自分の順番で --land を打つ: 写しへ替えて終わる（ゲートも合図も回さない）
        self.leave(tickets["b"])
        code, out = self.land(self.w, self.ports, checker=self.checker(), name="b")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.gates), 1)
        self.assertEqual(gitx.rev(self.places["b"], "HEAD"), stacked["b"])
        self.assertEqual(len(landqueue.batches(self.queue)), 1)   # c がまだ受け取っていない
        # c は待ち受けの追いつき（follow_main）で受け取る
        self.leave(tickets["c"])
        self.assertIn(stacked["c"][:7], self.adopt("c") or "")   # 替えた写しの先頭を会話へ言う
        self.assertEqual(gitx.rev(self.places["c"], "HEAD"), stacked["c"])

    def test_a_conflicting_rider_closes_the_batch_and_later_tickets_do_not_overtake(self) -> None:
        self.work("a", "x.txt", "a\n")
        self.work("b", "x.txt", "b\n")
        self.work("c")
        self.wait("b", "c")
        code, out = self.land(self.w, self.ports, checker=self.checker(), name="a")
        self.assertEqual(code, 0, out)
        self.assertIn("x.txt", out)   # ぶつかるファイルを名指す
        self.assertEqual([e[landgate.WORKS_LAND_KEY] for _, e in self.gates], ["feat/a"])   # 束の印の無い 1 本のゲートだけ
        self.assertFalse(self.on_main("c.txt"))
        self.assertEqual(landqueue.batches(self.queue), [])

    def test_a_red_batch_is_halved_until_the_culprit_is_the_only_one_left_out(self) -> None:
        # 赤の束は前の半分で回し直し、緑になった組は入れる。赤の組と緑の組の差が札 1 つなら、その札だけに疑いの印を付ける。
        # 2 つ揃うと赤になる組（b と、束ね役の a）でも、後から乗った側が原因に残る。束ね役だけが原因なら、1 本でも赤なので、誰にも印を付けない
        for culprits, landed, marked, gates in ((("c",), "ab", "c", 2), (("b",), "a", "b", 3), (("a", "b"), "a", "b", 3), (("a",), "", "", 3)):
            with self.subTest(culprits=culprits):
                self.setUp()
                heads = {n: self.work(n) for n in ("a", "b", "c")}
                self.wait("b", "c")
                code, out = self.land(self.w, self.ports, checker=self.checker(*culprits), name="a")
                self.assertEqual(code, 0 if landed else 1, out)
                self.assertEqual("".join(n for n in "abc" if self.on_main(f"{n}.txt")), landed)
                self.assertEqual(landqueue.suspects(self.queue), {f"feat/{n}": heads[n] for n in marked})
                self.assertEqual(len(self.gates), gates)

    def test_a_commit_that_undoes_a_landing_takes_no_riders(self) -> None:
        # 戻す commit に乗せた札が検証で落ちると、もう戻せずにメインブランチが赤のまま残る
        self.rules = RULES + 'verify = "verify"\n'
        self.setUp()
        for n in ("a", "b"):
            self.work(n)
        blame = [landverify.BLAMED]   # 1 回目の検証だけが落ちる

        def run(command: str, cwd: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
            if command == "verify" and blame:
                self.wait("b")
                return blame.pop(), "落ちた"
            return 0, ""
        code, out = self.land(self.w, self.ports, checker=run, name="a")
        self.assertEqual(code, 1, out)
        self.assertEqual([n for n in "ab" if self.on_main(f"{n}.txt")], [], out)

    def test_a_rider_that_committed_after_the_batch_moves_its_commit_onto_the_copy(self) -> None:
        self.work("a")
        self.work("b")
        tickets = self.wait("b")
        self.assertEqual(self.land(self.w, self.ports, checker=self.checker(), name="a")[0], 0)
        ((_, record),) = landqueue.batches(self.queue)
        stacked = record["members"][1]["stacked"]
        self.work("b", "d.txt")
        self.leave(tickets["b"])
        code, out = self.land(self.w, self.ports, checker=self.checker(), name="b")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.on_main("d.txt"))   # 束の後の commit を写しの上へ移して入れた（下の HEAD~1 が写し）
        self.assertEqual(git("-C", self.places["b"], "rev-parse", "HEAD~1"), stacked)
        self.assertEqual(landqueue.batches(self.queue), [])

    def test_the_leader_landing_again_while_the_record_remains_takes_the_usual_path(self) -> None:
        # 束ね役の行（写しが元と同じ）は受け取りに当たらない。当たると company.base を前の束の候補へ戻してしまう
        self.work("a")
        self.work("b")
        self.wait("b")
        self.assertEqual(self.land(self.w, self.ports, checker=self.checker(), name="a")[0], 0)
        self.assertEqual(len(landqueue.batches(self.queue)), 1)   # b がまだ受け取っていない
        self.work("a", "e.txt")
        code, out = self.land(self.w, self.ports, checker=self.checker(), name="a")
        self.assertEqual(code, 0, out)
        # 受け取り（ゲートを回さない）でなく、いつもの道で自分のゲートを 1 回回す（b の札は受け取っていないので束に乗らない）
        self.assertEqual([e[landgate.WORKS_LAND_KEY] for _, e in self.gates], ["feat/a batch", "feat/a"])
        self.assertTrue(self.on_main("e.txt"))
        self.assertEqual(self.g_base("a"), git("--git-dir", self.w.remote, "rev-parse", "refs/heads/main"))

    def test_dry_run_shows_the_next_batch(self) -> None:
        for n in ("a", "b", "c"):
            self.work(n)
        os.makedirs(self.queue, exist_ok=True)
        head = f"{time.time_ns():020d}-1.ticket"
        open(os.path.join(self.queue, head), "w").close()
        write(os.path.join(self.queue, head + landqueue.WHO), "z\nfeat/z\n")
        self.wait("b", "c")
        code, out = self.land(self.w, self.ports, name="a", dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"z[^\n]*b・c")   # 先頭で進む札 z と、上限 3 本で見積もった次の束 b・c を名指す


class GitBoundary(LandCase):
    def test_rebase_onto_reset_to_and_merges_clean(self) -> None:
        w = World(self.tmp)
        base = w.origin("main")
        first = w.work("a.txt", "1\n")
        second = w.work("b.txt", "2\n")
        git("-C", w.dept, "checkout", "-q", "--detach", base)
        self.assertEqual(gitx.rebase_onto(w.dept, base, first, second), (True, []))   # first より後（second）だけを base の上へ
        self.assertEqual(git("-C", w.dept, "show", "--name-only", "--format=", "HEAD"), "b.txt")
        gitx.detach(w.dept, first)
        self.assertEqual(gitx.rev(w.dept, "HEAD"), first)
        self.assertEqual(gitx.merge_base(w.dept, first, base), base)
        git("-C", w.dept, "checkout", "-q", "feat/a")
        gitx.reset_to(w.dept, first)
        self.assertEqual(gitx.rev(w.dept, "HEAD"), first)
        self.assertTrue(gitx.merges_clean(w.dept, first, second))
        git("-C", w.dept, "checkout", "-q", "-b", "other", base)
        clash = w.work("a.txt", "x\n")
        self.assertIs(gitx.merges_clean(w.dept, first, clash), False)


def subprocess_ok(cmd: list[str]) -> bool:
    import subprocess
    return subprocess.run(cmd, capture_output=True).returncode == 0


if __name__ == "__main__":
    unittest.main()
