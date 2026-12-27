"""フックの Python の選び方（hooks/run-python.sh）。Windows の python3 が Microsoft Store へ誘う代わりの物に当たっても、
macOS 付属の python3 が 3.9 でも、次の候補の 3.11 以上で台本を起動する。選べなければ、直し方を 1 行で出して終了の値 1。"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from . import DISPATCH
from .typed import given

PICK = DISPATCH.parent / "hooks" / "run-python.sh"


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "偽の Python を PATH に置く形は Windows の外で確かめる")
class HookPython(unittest.TestCase):
    def run_pick(self, folder: str, script: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PATH": os.pathsep.join([folder, os.path.dirname(given(shutil.which("bash"))), "/usr/bin", "/bin"])}
        return subprocess.run([given(shutil.which("bash")), str(PICK), script], capture_output=True, text=True, encoding="utf-8", env=env)

    def test_a_stub_and_an_old_python_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / "python3"
            stub.write_text("#!/bin/sh\necho 'Python was not found'\nexit 9009\n", encoding="utf-8")
            stub.chmod(0o755)
            (pathlib.Path(d) / "python").symlink_to(sys.executable)
            script = pathlib.Path(d) / "s.py"
            script.write_text("import sys; print(sys.version_info >= (3, 11))\n", encoding="utf-8")
            p = self.run_pick(d, str(script))
            self.assertEqual((p.returncode, p.stdout.strip()), (0, "True"), p.stderr)

    def test_the_floor_can_be_lowered_or_raised(self) -> None:
        # タブバーとサイドバーの台本は TOML を読まないので --min 3.9。下限より古い物しか無ければ、その版を言って止まる
        with tempfile.TemporaryDirectory() as d:
            script = pathlib.Path(d) / "s.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            (pathlib.Path(d) / "python3").symlink_to(sys.executable)
            env = {**os.environ, "PATH": os.pathsep.join([d, os.path.dirname(given(shutil.which("bash")))])}
            p = subprocess.run([given(shutil.which("bash")), str(PICK), "--min", "3.9", str(script)], capture_output=True, text=True,
                               encoding="utf-8", env=env)
            self.assertEqual((p.returncode, p.stdout.strip()), (0, "ok"), p.stderr)
            p = subprocess.run([given(shutil.which("bash")), str(PICK), "--min", "99.0", str(script)], capture_output=True, text=True,
                               encoding="utf-8", env=env)
            self.assertEqual(p.returncode, 1)
            self.assertIn("Python 99.0 以上", p.stderr)
            self.assertNotIn("python3.20", p.stderr)   # 3 系でない下限には版の付いた名前を試さない

    def test_once_tells_only_the_first_time_in_a_conversation(self) -> None:
        # 止まる前のフックはターンごとに走る。選べないときの知らせは、会話ごとに 1 回だけ誤り（終了の値 1）として出す
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as tmp:
            stub = pathlib.Path(d) / "python3"
            stub.write_text("#!/bin/sh\nexit 9009\n", encoding="utf-8")
            stub.chmod(0o755)
            env = {**os.environ, "PATH": d, "TMPDIR": tmp}
            runs = [subprocess.run([given(shutil.which("bash")), str(PICK), "--once", "x.py"], input='{"session_id": "s-1"}',
                                   capture_output=True, text=True, encoding="utf-8", env=env) for _ in range(2)]
            self.assertEqual([r.returncode for r in runs], [1, 0])
            self.assertIn("アプリ実行エイリアス", runs[0].stderr)
            self.assertEqual(runs[1].stderr, "")

    def test_a_versioned_name_is_found_when_python3_is_too_old(self) -> None:
        # uv で入れた Python は python3.14 のような版の付いた名前でだけ PATH に在り、PATH の python3 は macOS 付属の 3.9 のことがある
        # （docs/standards/cross-os.md の決まり 1）
        with tempfile.TemporaryDirectory() as d:
            old = pathlib.Path(d) / "python3"   # 古い Python の振る舞い: 版の確かめに 1 で答える
            old.write_text('#!/bin/sh\ncase "$2" in *version_info*) exit 1 ;; esac\nexit 0\n', encoding="utf-8")
            old.chmod(0o755)
            (pathlib.Path(d) / f"python3.{sys.version_info.minor}").symlink_to(sys.executable)
            script = pathlib.Path(d) / "s.py"
            script.write_text("import sys; print(sys.version_info >= (3, 11))\n", encoding="utf-8")
            p = subprocess.run([given(shutil.which("bash")), str(PICK), str(script)], capture_output=True, text=True, encoding="utf-8",
                               env={**os.environ, "PATH": d})
            self.assertEqual((p.returncode, p.stdout.strip()), (0, "True"), p.stderr)

    def test_nothing_to_pick_says_how_to_fix_it(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name in ("python3", "python"):
                stub = pathlib.Path(d) / name
                stub.write_text("#!/bin/sh\nexit 9009\n", encoding="utf-8")
                stub.chmod(0o755)
            # bash の在るフォルダをそのまま PATH に足さない（Ubuntu の CI では /usr/bin の python3.12 などの版の付いた名前が見つかり、
            # 選べない形を作れない）
            p = subprocess.run([given(shutil.which("bash")), str(PICK), "x.py"], capture_output=True, text=True, encoding="utf-8",
                               env={**os.environ, "PATH": d})
            self.assertEqual(p.returncode, 1)
            self.assertIn("python3.20〜python3.11", p.stderr)
            self.assertIn("入れた場所を PATH に足す", p.stderr)
            self.assertIn("アプリ実行エイリアス", p.stderr)


class OldPython(unittest.TestCase):
    """run-python.sh を通さずに 3.10 以前で打たれたとき、フックは自前の部品（git の口 gitx など）を読む前に終わる。会話は止めず（止めるのは終了の
    値 2）、traceback も出さない。動かせないことを言うのは、会話の始まりとターンの終わりのフックだけ（裏で走る物は黙って終わる）。"""

    HOOKS = {"orders.py stop": (1, True), "role_hook.py": (0, True), "role_hook.py --prompt": (0, True), "shape_hook.py": (0, True),
             "refresh_hook.py": (0, False), "wake_hook.py": (0, False), "limit_hook.py": (0, False)}

    def test_the_hooks_step_aside_before_reading_their_parts(self) -> None:
        for hook, (code, says) in self.HOOKS.items():
            with self.subTest(hook), tempfile.TemporaryDirectory() as d:
                name, *args = hook.split()
                script = str(DISPATCH / name)
                run = (f"import atexit, runpy, sys; atexit.register(lambda: print('gitx' in sys.modules)); sys.version_info = (3, 10, 0); "
                       f"sys.argv = {[script, *args]!r}; runpy.run_path({script!r}, run_name='__main__')")
                p = subprocess.run([sys.executable, "-c", run], input='{"cwd": "/", "session_id": "s1", "hook_event_name": "Stop"}',
                                   capture_output=True, text=True, encoding="utf-8", cwd=DISPATCH,   # 台本の置き場を sys.path の頭に置く
                                   env={**os.environ, "TMPDIR": d, "TEMP": d, "TMP": d, "PYTHONIOENCODING": "utf-8"})
                self.assertEqual((p.returncode, p.stdout.strip()), (code, "False"), p.stderr)
                (self.assertIn if says else self.assertNotIn)("Python 3.11 以上が要る", p.stderr)
                self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
