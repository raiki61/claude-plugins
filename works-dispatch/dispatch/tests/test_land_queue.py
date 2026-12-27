"""--land の列（会社の形の [land] の queue）と --queue-run（test_land.py の続き。共通の物は land_cases.py）。"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
import typing
import unittest
from unittest import mock

from deptattrs import Attrs
from . import DISPATCH  # noqa: F401
import config
import dispatch
import shapes
import gitx
import landgate
import landing
import landorder
import queuerun
from config import Repo
from nodes import land, landqueue

from . import write
from .land_cases import World, Ports, FakeWorld, FakePorts, no_fold, LandCase, CI_RULES, QUEUE_RULES
from .portstubs import BarePorts, swap
from .typed import given

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from . import fakegit

T = typing.TypeVar("T")


def recorder(events: list[tuple[str, str]], lock: threading.Lock) -> Callable[[str], None]:
    """起きた事を (スレッドの名前, 何) で events に足す関数を返す。"""
    def note(what: str) -> None:
        with lock:
            events.append((threading.current_thread().name, what))
    return note


def await_event(events: list[tuple[str, str]], event: tuple[str, str], going: Callable[[], bool] = lambda: True) -> None:
    """events に event が起きるまで待つ。going が偽を返したら、起きないまま戻る。"""
    while event not in events and going():
        time.sleep(0.01)


def noting_wait(note: Callable[[str], None]) -> contextlib.AbstractContextManager[object]:
    """landqueue._wait を替える: 待つ行を出した後に眠るとき、"wait" を note に記録する。"""
    real_wait = landqueue._wait

    def wait(queue: pathlib.Path, name: str, gate: typing.IO[bytes], waiting: landqueue.Waiting) -> None:
        def nap(seconds: float) -> None:
            note("wait")   # 待つ行を出した後に眠る
            waiting.sleep(seconds)
        return real_wait(queue, name, gate, dataclasses.replace(waiting, sleep=nap))
    return swap(landqueue, "_wait", landqueue._wait)(wait)


def watch_git(g: fakegit.FakeGit, note: Callable[[str], None]) -> None:
    """偽物の git g の上で、origin のメインブランチ（main）の取り直し（fetch）を "refresh"、push を "push"（push が通った後）と記録する。
    land の中の関数の名前に頼らず、git に届いた操作で順を見る。"""
    real_fetch, real_push = g.fetch, g.push

    def fetch(cwd: str, branch: str) -> None:
        if branch == "main":
            note("refresh")
        real_fetch(cwd, branch)

    def push(cwd: str, sha: str, ref: str, force: bool = False) -> None:
        real_push(cwd, sha, ref, force=force)
        if ref == "main":
            note("push")
    g.fetch, g.push = fetch, push


class TwoPorts(FakePorts):
    """部署 a（feat/a）と部署 b（feat/b）の 2 つを持つ。"""

    def __init__(self, world: FakeWorld, second: str) -> None:
        super().__init__(world)
        self.second = second

    def attrs(self, path: str) -> Attrs:
        if os.path.realpath(path) == os.path.realpath(self.second):
            return Attrs.of({"name": "b", "session": "s2", "role": "worker"})
        return super().attrs(path)


class Queue(LandCase):
    """同じ clone で同時に打った 2 つの --land（会社の形の [land] の queue。nodes/landqueue.py）。"""

    def setUp(self) -> None:
        super().setUp()
        poll = mock.patch.object(landqueue, "POLL", 0.01)
        poll.start()
        self.addCleanup(poll.stop)

    def two_departments(self, rules: str) -> tuple[FakeWorld, TwoPorts]:
        """部署 a（feat/a）と b（feat/b）が、別のファイルの commit を 1 つずつ持つ世界。(世界, 2 つの部署の口)。"""
        w = FakeWorld(self.tmp, {".claude/company.toml": rules})
        w.work()
        second = w.g.add_worktree(os.path.join(self.tmp, "wt", "b"), "feat/b", "origin/main")
        w.g.commit(second, {"c.txt": "c\n"}, "部署 b の作業")
        return w, TwoPorts(w, second)

    def race(self, rules: str, until: str) -> tuple[dict[str, int], list[tuple[str, str]], str]:
        """部署 a のゲートを止めている間に部署 b の --land を打ち、b に until（"wait": 列で待ち始めた・"refresh": メインブランチを取り直した）が
        起きてから a を放す。(終わりの値, 起きた事の並び, 出力)。"""
        w, ports = self.two_departments(rules)
        repo = Repo("o/r", "", w.source, (), None, None)
        codes: dict[str, int] = {}
        events: list[tuple[str, str]] = []
        release_a = threading.Event()
        note = recorder(events, threading.Lock())
        watch_git(w.g, note)

        def checker(command: str, cwd: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
            if threading.current_thread().name == "a":
                note("gate")
                release_a.wait()
            return 0, ""

        def run(name: str) -> None:
            codes[name] = landing.main(landing.Request(repo, name, no_fold(), self.config),
                                       landgate.Outer(ports, pause=lambda: None, checker=checker))
        a, b = (threading.Thread(target=run, args=(name,), name=name) for name in ("a", "b"))
        with contextlib.redirect_stdout(io.StringIO()) as out, noting_wait(note):
            a.start()
            await_event(events, ("a", "gate"))   # a が列の先頭を持ってゲートに入るまで
            b.start()
            # b に until が起きてから a を放す。時計（0.5 秒）で放すと、遅い runner では b がその間に取り直しにも列の待ちにも届かなかった。
            # 起きないまま b が終わるか期限が来たら放し、順の照合で赤にする（列が壊れて b が待たない・列が無いのに b が待つ）
            deadline = time.monotonic() + 30
            await_event(events, ("b", until), lambda: b.is_alive() and time.monotonic() < deadline)
            release_a.set()
            a.join()
            b.join()
        return codes, events, out.getvalue()

    def test_the_later_land_waits_in_the_queue_until_the_earlier_push(self) -> None:
        codes, events, out = self.race(QUEUE_RULES, "wait")
        self.assertEqual(codes, {"a": 0, "b": 0}, out)
        first_b = events.index(("b", "refresh"))
        self.assertLess(events.index(("a", "push")), first_b, f"b が a の push の前にメインブランチを取り直した: {events}")
        self.assertIn("メインブランチへ入れる列", out)
        self.assertNotIn("リベースしたブランチで、ゲートから回し直す", out)   # どちらも「先に進んだ」でやり直さない
        self.assertEqual(os.listdir(os.path.join(self.tmp, "src", ".git", "land-queue")), ["lock"])   # 札は残らない

    def test_two_requests_in_the_same_clock_tick_get_their_own_tickets(self) -> None:
        queue = pathlib.Path(self.tmp, "tick")
        queue.mkdir()
        with mock.patch.object(time, "time_ns", return_value=1):
            made = [landqueue._new_ticket(queue) for _ in range(2)]
        for handle, _ in made:
            handle.close()
        self.assertEqual(sorted(p.name for _, p in made), [p.name for _, p in made])   # 名が別で、申し出た順に並ぶ
        self.assertEqual(len(set(p for _, p in made)), 2)

    def test_without_the_queue_the_later_land_does_not_wait(self) -> None:
        codes, events, out = self.race(CI_RULES.replace('gate = "release/*"', 'gate = "check"\ncheck = "true"'), "refresh")
        self.assertLess(events.index(("b", "refresh")), events.index(("a", "push")), events)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "src", ".git", "land-queue")))

    def test_a_ticket_whose_holder_died_is_dropped_and_a_live_one_waits(self) -> None:
        queue = pathlib.Path(self.tmp, "q")
        queue.mkdir()
        dead = queue / f"{time.time_ns() - 60 * 10**9:020d}-1.ticket"
        dead.write_bytes(b"")
        self.assertEqual(landqueue.alive(queue), [])
        self.assertFalse(dead.exists())
        young = queue / f"{time.time_ns():020d}-2.ticket"   # 作ったばかりでロックの前かもしれない札は消さない
        young.write_bytes(b"")
        self.assertEqual(landqueue.alive(queue), [young.name])

    def test_own_ticket_is_locked_even_if_another_alive_holds_it_for_a_moment(self) -> None:
        """ほかの処理の alive() が札のロックを一瞬取っていても、掛け直して持つ（掛けずに進むと札を消されて割り込む）。"""
        real, calls = landqueue._try_lock, []

        def flaky(handle: typing.IO[bytes]) -> bool:
            calls.append(handle.name)
            return False if len(calls) == 1 else real(handle)
        queue = pathlib.Path(self.tmp, "q")
        with swap(landqueue, "_try_lock", landqueue._try_lock)(flaky):
            with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None):
                mine = calls[0]
        self.assertTrue(mine.endswith(".ticket"))
        self.assertEqual(calls[1], mine)   # 同じ札に掛け直した

    def test_a_queue_folder_that_cannot_be_made_stops_with_a_message(self) -> None:
        w = World(self.tmp, {".claude/company.toml": QUEUE_RULES})
        w.work()
        write(os.path.join(w.source, ".git", "land-queue"), "")   # 置き場の名前のファイルが在って、フォルダを作れない
        code, out = self.land(w, Ports(w))
        self.assertEqual(code, 1, out)
        self.assertIn("メインブランチへ入れる列", out)
        self.assertIn("に入れない", out)

    def ticket(self, queue: pathlib.Path, age_s: float, pid: int, who: tuple[str, str] | None = None) -> str:
        name = f"{time.time_ns() - int(age_s * 10**9):020d}-{pid}.ticket"
        (queue / name).write_bytes(b"")
        if who:
            (queue / (name + landqueue.WHO)).write_text("\n".join(who) + "\n", encoding="utf-8")
        return name

    def test_the_judges_order_puts_named_tickets_first_and_the_rest_in_offer_order(self) -> None:
        queue = pathlib.Path(self.tmp, "q")
        queue.mkdir()
        a = self.ticket(queue, 3, 1, ("部署 a", "feat/a"))
        other = self.ticket(queue, 2, 2)   # 名乗らない札（my_notes の collect など）
        b = self.ticket(queue, 1, 3, ("部署 b", "feat/b"))
        self.assertEqual(landqueue.alive(queue), [a, other, b])   # order が無ければ申し出た順
        landorder.write(str(queue), ["feat/b", "居ない部署"])     # ブランチでも引ける。当たらない名前は飛ばす
        self.assertEqual(landqueue.alive(queue), [b, a, other])
        landorder.write(str(queue), [])
        self.assertEqual(landqueue.alive(queue), [a, other, b])

    def test_a_land_names_itself_beside_its_ticket_and_takes_the_name_away(self) -> None:
        queue = pathlib.Path(self.tmp, "q")
        with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None, name=("部署 a", "feat/a")):
            (mine,) = landqueue.alive(queue)
            self.assertEqual(landqueue.who(queue, mine), ("部署 a", "feat/a"))
        self.assertEqual(sorted(os.listdir(queue)), ["lock"])
        dead = self.ticket(queue, 60, 9, ("部署 z", "feat/z"))   # 落ちた処理の札は、名乗りも一緒に消す
        self.assertEqual(landqueue.alive(queue), [])
        self.assertFalse((queue / (dead + landqueue.WHO)).exists())

    def two_waiting_lands(self) -> tuple[FakeWorld, pathlib.Path]:
        """同じ shared.txt を変えた部署 a（120 秒待ち）と部署 b（60 秒待ち。c.txt も変えた）の札が並ぶ列。(世界, 列の置き場)。"""
        w = FakeWorld(self.tmp, {".claude/company.toml": QUEUE_RULES})
        w.work("shared.txt")
        second = w.g.add_worktree(os.path.join(self.tmp, "wt", "b"), "feat/b", "origin/main")
        w.g.commit(second, {"shared.txt": "b\n", "c.txt": "c\n"}, "部署 b の作業")
        queue = pathlib.Path(given(w.g.common_dir(w.source)), "land-queue")
        queue.mkdir()
        grace = mock.patch.object(landqueue, "GRACE", 10**6)   # 札のロックを持つ処理の代わり（古い札でも消さない）
        grace.start()
        self.addCleanup(grace.stop)
        self.ticket(queue, 120, 1, ("部署 a", "feat/a"))
        self.ticket(queue, 60, 2, ("部署 b", "feat/b"))
        return w, queue

    def test_land_order_shows_the_queue_with_the_files_each_land_changes_and_writes_the_order(self) -> None:
        w, queue = self.two_waiting_lands()

        def order(*names: str) -> str:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = landorder.main(Repo("o/r", "", w.source, (), None, None), list(names), FakePorts(w), self.config)
            self.assertEqual(code, 0, out.getvalue())
            return out.getvalue()
        out = order()
        self.assertIn("1. 部署 部署 a（ブランチ feat/a）: 待って 2 分、変えたファイル 1 件、ほかの待ちと重なる 1 件（shared.txt）", out)
        self.assertIn("2. 部署 部署 b（ブランチ feat/b）: 待って 1 分、変えたファイル 2 件", out)
        out = order("部署 b")
        self.assertLess(out.index("部署 部署 b"), out.index("部署 部署 a"), out)
        self.assertIn("入れる順の指定: 部署 b", out)
        self.assertIn("申し出た順", order("-"))
        self.assertFalse((queue / landqueue.ORDER).exists())

    def test_a_land_that_leaves_the_queue_takes_its_name_out_of_the_order(self) -> None:
        queue = pathlib.Path(self.tmp, "q")
        landorder.write(str(queue), ["部署 a", "部署 b"])
        with landqueue.turn(queue, say=lambda _: None, sleep=lambda _: None, name=("部署 a", "feat/a")):
            pass
        self.assertEqual(landqueue.order(queue), ["部署 b"])   # 同じ名前で後に申し出た --land を、前の指定で前に出さない

    def test_land_order_refuses_a_dash_mixed_with_names_and_other_entries(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(landorder.main(Repo("o/r", "", "", (), None, None), ["-", "部署 a"], BarePorts()), 2)
        self.assertIn("- は指定を消すとき", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(config, "load", return_value=None), \
                mock.patch.object(shapes, "_department_repo", return_value="repo"):
            self.assertEqual(dispatch.main(["--land-order", "--land", "a"], ports=type("P", (), {"cwd": lambda self: "/"})()), 2)
        self.assertIn("--land-order はほかの入口", out.getvalue())

    def test_land_order_without_a_queue_stops_with_a_message(self) -> None:
        w = FakeWorld(self.tmp, {".claude/company.toml": CI_RULES})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = landorder.main(Repo("o/r", "", w.source, (), None, None), [], FakePorts(w), self.config)
        self.assertEqual(code, 1)
        self.assertIn("queue が無い", out.getvalue())

    def test_queue_is_read_only_on_the_top_land_table(self) -> None:
        self.assertEqual(land.read_rules("c.toml", None, QUEUE_RULES)["queue"], "land-queue")
        for bad in ('"/tmp/q"', '"../q"', '""', "3"):
            self.assertTrue(land.read_rules("c.toml", None, QUEUE_RULES.replace('"land-queue"', bad))["problems"], bad)
        on_role = '[land]\nmode = "ff-after-ci"\ngate = "check"\ncheck = "true"\n[land.roles.worker]\nqueue = "q"\n'
        self.assertTrue(land.read_rules("c.toml", "worker", on_role)["problems"])


HOLDS = {"land": "gate", "queue-run": "start"}   # 列の先頭を持ったときに、それぞれに最初に起きる事


@dataclasses.dataclass(frozen=True)
class Front:
    """列の先頭を持つ仕事の代わり。first の仕事は、hold が立つまで先頭を持ち続ける。"""

    first: str
    hold: threading.Event
    note: Callable[[str], None]

    def held(self, name: str, answer: T) -> T:
        """先頭を持った仕事 name。放す時に answer を返す。"""
        self.note(HOLDS[name])
        if name == self.first:
            self.hold.wait()
        self.note("end")
        return answer


class QueueRun(LandCase):
    """外のツールが --queue-run（queuerun.py）で --land と同じ列に並ぶ。"""

    def setUp(self) -> None:
        super().setUp()
        poll = mock.patch.object(landqueue, "POLL", 0.01)
        poll.start()
        self.addCleanup(poll.stop)
        self.w = FakeWorld(self.tmp, {".claude/company.toml": QUEUE_RULES})
        self.w.work()
        self.repo = Repo("o/r", "", self.w.source, (), None, None)
        self.queue = os.path.join(self.tmp, "src", ".git", "land-queue")

    def race(self, first: str) -> tuple[list[tuple[str, str]], str]:
        """first（"land" か "queue-run"）を先に申し出させて止めている間に、もう片方を申し出させ、起きた事の並びと標準エラーを返す。"""
        events: list[tuple[str, str]] = []
        codes: dict[str, int] = {}
        hold = threading.Event()
        note = recorder(events, threading.Lock())
        watch_git(self.w.g, note)
        front = Front(first, hold, note)

        def run_land() -> None:
            codes["land"] = landing.main(landing.Request(self.repo, "a", no_fold(), self.config), landgate.Outer(
                FakePorts(self.w), pause=lambda: None, checker=lambda command, cwd, env=None: front.held("land", (0, ""))))

        def run_queue() -> None:
            codes["queue-run"] = queuerun.main(self.repo, ["collect"], FakePorts(self.w), self.config, run=lambda argv: front.held("queue-run", 0))
        threads = {"land": threading.Thread(target=run_land, name="land"),
                   "queue-run": threading.Thread(target=run_queue, name="queue-run")}
        (second,) = threads.keys() - {first}
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err, \
                noting_wait(note):
            threads[first].start()
            await_event(events, (first, HOLDS[first]))
            threads[second].start()
            # 後のほうが列で待ち始めてから先のほうを放す。時計で放すと、遅い runner では後のほうが待つ行を出す前に先のほうが
            # 終わった（2026-10-29 の main の CI の windows。タスク 89e17d）
            await_event(events, (second, "wait"))
            hold.set()
            for t in threads.values():
                t.join()
        self.assertEqual(codes, {"land": 0, "queue-run": 0}, out.getvalue() + err.getvalue())
        self.assertEqual(os.listdir(self.queue), ["lock"])   # 札は残らない
        return events, err.getvalue()

    def test_a_land_waits_until_the_command_run_through_the_queue_ends(self) -> None:
        events, err = self.race("queue-run")
        self.assertLess(events.index(("queue-run", "end")), events.index(("land", "refresh")), events)

    def test_a_command_run_through_the_queue_waits_until_the_earlier_land_pushes(self) -> None:
        events, err = self.race("land")
        self.assertLess(events.index(("land", "push")), events.index(("queue-run", "start")), events)
        self.assertIn("メインブランチへ入れる列", err)   # 待つ間の行は標準エラーに出す（標準出力はコマンドの物）

    @unittest.skipIf(os.name == "nt", "札のロックを子の処理から flock で確かめる")
    def test_dispatch_runs_the_command_holding_the_queue_and_returns_its_code(self) -> None:
        probe = ("import fcntl, sys\nf = open(sys.argv[1], 'a+b')\ntry:\n    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                 "except OSError:\n    sys.exit(3)\nsys.exit(10)\n")   # 列の lock が掛かっていれば 3、掛かっていなければ 10
        argv = ["--repo", self.w.source, "--queue-run", "--", sys.executable, "-c", probe, os.path.join(self.queue, "lock")]
        ports = FakePorts(self.w)
        ports.cwd = lambda: self.w.source
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(config, "load", return_value=None), \
                swap(shapes, "_department_repo", shapes._department_repo)(lambda cfg, name, ports, cwd: self.repo):
            self.assertEqual(dispatch.main(argv, ports=ports), 3)
        self.assertEqual(os.listdir(self.queue), ["lock"])

    def test_codes_when_the_command_does_not_run_or_dies(self) -> None:
        def run(code: int | None = None, error: OSError | None = None) -> tuple[int, str]:
            def fake(argv: Sequence[str]) -> int:
                if error:
                    raise error
                return given(code)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = queuerun.main(self.repo, ["tool"], FakePorts(self.w), self.config, run=fake)
            return got, err.getvalue()
        self.assertEqual(run(-9)[0], 137)                                         # シグナルで落ちたら 128 + 番号
        self.assertEqual(run(error=FileNotFoundError(2, "no such file"))[0], 127)  # 見つからない
        self.assertEqual(run(error=PermissionError(13, "denied"))[0], 126)         # 在るが起動できない
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(queuerun.main(self.repo, [], FakePorts(self.w), self.config), 2)
        self.assertIn("-- と走らせるコマンド", err.getvalue())

    def test_without_a_queue_the_command_does_not_run(self) -> None:
        w = FakeWorld(os.path.join(self.tmp, "other"), {".claude/company.toml": CI_RULES})
        ran: list[Sequence[str]] = []
        err = io.StringIO()

        def not_run(argv: Sequence[str]) -> int:
            ran.append(argv)
            return 0
        with contextlib.redirect_stderr(err):
            code = queuerun.main(Repo("o/r", "", w.source, (), None, None), ["tool"], FakePorts(w), self.config, run=not_run)
        self.assertEqual((code, ran), (queuerun.QUEUE_FAILED, []))
        self.assertIn("queue が無い", err.getvalue())

    def test_queue_run_takes_its_command_after_the_double_dash_and_refuses_other_entries(self) -> None:
        self.assertEqual(dispatch._split_queue_run(["--repo", "r", "--queue-run", "--", "git", "--version"]),
                         (["--repo", "r", "--queue-run"], ["git", "--version"]))
        self.assertEqual(dispatch._split_queue_run(["--queue-run", "git"]), (["--queue-run"], []))   # -- が無ければコマンド無し
        for mixed in (["--land", "a"], ["--call", "c/r", "t"], ["--deliver", "s.md"], ["--tree"]):   # 先に読む入口に黙って飲ませない
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(dispatch.main([*mixed, "--repo", "r", "--queue-run", "--", "true"], ports=BarePorts()), 2, mixed)
            self.assertIn(f"--queue-run と一緒に使えるのは --repo と --config だけ（{mixed[0]}", err.getvalue())

    @unittest.skipIf(os.name == "nt", "SIGTERM を送り直す形は POSIX だけ")
    def test_a_terminated_queue_run_keeps_the_queue_until_its_command_ends(self) -> None:
        marker = os.path.join(self.tmp, "child-ended")
        child = (f"import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: (time.sleep(0.3), open({marker!r}, 'w').close(), sys.exit(7)))\n"
                 "print('ready', flush=True)\ntime.sleep(30)\n")   # SIGTERM を受けてから 0.3 秒かけて片付けて終わるコマンド
        script = (f"import sys\nsys.path.insert(0, {os.path.dirname(os.path.abspath(queuerun.__file__))!r})\nimport queuerun\n"
                  f"sys.exit(queuerun._run([sys.executable, '-c', {child!r}]))\n")
        p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.assertEqual(given(p.stdout).readline().strip(), "ready")
        p.terminate()   # 親（--queue-run）に SIGTERM。コマンドに送り直し、コマンドが終わるまで抜けない
        self.assertEqual(p.wait(timeout=10), 7)
        self.assertTrue(os.path.exists(marker), "コマンドが終わる前に --queue-run が抜けた")

    @unittest.skipIf(os.name == "nt", "SIGTERM を送り直す形は POSIX だけ")
    def test_a_sigterm_while_the_command_starts_is_sent_to_it_once_it_runs(self) -> None:
        # 起動の途中（Popen が返る前）に届いた SIGTERM を、起動してから送り直す。受け手を起動の後に据えていた頃は、ここで届くと
        # --queue-run だけが既定の受け手で落ち（列を抜け）、コマンドは走り続けた（main の CI の run 41200963309 の赤の筋）
        script = (f"import os, signal, subprocess, sys\nsys.path.insert(0, {os.path.dirname(os.path.abspath(queuerun.__file__))!r})\n"
                  "import queuerun\nreal = subprocess.Popen\n"
                  "def starting(*a, **k):\n    os.kill(os.getpid(), signal.SIGTERM)\n    return real(*a, **k)\n"
                  "subprocess.Popen = starting\n"
                  "print(queuerun._run([sys.executable, '-c', 'import time; time.sleep(10)']), flush=True)\n")
        p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, encoding="utf-8", timeout=5)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, str(-signal.SIGTERM)), p.stderr)   # コマンドが SIGTERM で落ち、それを待って抜けた
