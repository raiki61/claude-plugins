"""arsenal-auth の振る舞い（入口から見た仕様）。

- フック: Bash の入力の中の、コマンドの頭の `bun <arsenal>/engine/launch/arsenal.ts` だけを、認証を足す launch を通す形に書き換え、
  ほかの字は変えない。引用符の中は書き換えない。
  書き換えるのは、入れた arsenal のプラグイン（今の版と前の版）と、環境変数 ARSENAL_ROOT の clone の起動スクリプトだけ。
  当たらない起動スクリプトは書き換えず、訳を会話に足す。arsenal の起動でないコマンドには何も返さない。
- launch: 認証を足した環境で bun <起動スクリプト> <引数…> を起動し、その終わりの値を返す。トークンの値は出さない。
"""

import io
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HOOKS = pathlib.Path(__file__).resolve().parent.parent / "hooks"
sys.path.insert(0, str(HOOKS))

import arsenal_auth  # noqa: E402

TOKEN = "sk-ant-oat01-" + "x" * 20


def write(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class World(unittest.TestCase):
    """設定のフォルダ（<cfg>/plugins/cache/<マーケット>/<名前>/<版>）に、arsenal と arsenal-auth が入った形を作る。"""

    def setUp(self):
        self.base = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.cfg = self.base / "cfg"
        cache = self.cfg / "plugins" / "cache"
        self.arsenal = cache / "arsenal" / "arsenal" / "v2"
        self.old = cache / "arsenal" / "arsenal" / "v1"
        self.me = cache / "raiki61" / "arsenal-auth" / "v9"
        for root in (self.arsenal, self.old):
            write(root.joinpath(*arsenal_auth.LAUNCH))
        self.me.mkdir(parents=True)
        record = {"version": 2, "plugins": {
            "arsenal@arsenal": [{"scope": "user", "installPath": str(self.arsenal)}],
            "gates@raiki61": [{"scope": "user", "installPath": str(cache / "raiki61" / "gates" / "v1")}]}}
        write(self.cfg / "plugins" / arsenal_auth.RECORD, json.dumps(record))
        self.env = {"CLAUDE_CONFIG_DIR": str(self.cfg), "HOME": str(self.base / "home")}

    def launcher(self, root):
        return str(root.joinpath(*arsenal_auth.LAUNCH))

    def run_hook(self, command, **kw):
        payload = {"tool_name": kw.get("tool", "Bash"), "cwd": kw.get("cwd") or str(self.base),
                   "tool_input": {"command": command, "description": "d", "timeout": 600000}}
        with unittest.mock.patch.object(arsenal_auth, "HERE", self.me / "hooks"):
            got = arsenal_auth.hook(json.dumps(payload), kw.get("env") or self.env)
        return got, payload

    def wrapped(self, launcher):
        hooks = self.me / "hooks"
        return "bash " + " ".join(shlex.quote(a) for a in [str(hooks / "run-python.sh"), str(hooks / "arsenal_auth.py"),
                                                          "launch", launcher])


class Hook(World):
    def test_installed_plugin_launcher_is_wrapped_and_the_rest_is_kept(self):
        launcher = self.launcher(self.arsenal)
        for before, after in (
            ('bun "%s" workflow run review-change --no-worktree --detach --json' % launcher,
             '%s workflow run review-change --no-worktree --detach --json' % self.wrapped(launcher)),
            ("bun %s workflow wait abc --json --timeout 540" % launcher,
             "%s workflow wait abc --json --timeout 540" % self.wrapped(launcher)),
            ("cd /repo && bun '%s' chat '/update-project \"x\" /repo' | tail -n 5" % launcher,
             "cd /repo && %s chat '/update-project \"x\" /repo' | tail -n 5" % self.wrapped(launcher)),
        ):
            with self.subTest(before=before):
                got, payload = self.run_hook(before)
                spec = got["hookSpecificOutput"]
                self.assertEqual(spec["hookEventName"], "PreToolUse")
                self.assertEqual(spec["updatedInput"], dict(payload["tool_input"], command=after))
                # 書き換えた後も使う人の権限の決まりのとおりに通す（許しを足さない）
                self.assertNotIn("permissionDecision", spec)

    def test_previous_version_of_the_installed_plugin_is_wrapped(self):
        got, _ = self.run_hook('bun "%s" workflow list' % self.launcher(self.old))
        self.assertIn("updatedInput", got["hookSpecificOutput"])

    def test_clone_named_by_arsenal_root_is_wrapped_even_by_a_relative_path(self):
        clone = self.base / "src" / "arsenal"
        write(clone.joinpath(*arsenal_auth.LAUNCH))
        env = dict(self.env, ARSENAL_ROOT=str(clone))
        got, _ = self.run_hook("bun engine/launch/arsenal.ts workflow list", cwd=str(clone), env=env)
        self.assertEqual(got["hookSpecificOutput"]["updatedInput"]["command"],
                         self.wrapped(str(clone / "engine" / "launch" / "arsenal.ts")) + " workflow list")

    def test_launcher_elsewhere_is_not_given_the_token_and_the_reason_is_told(self):
        stray = self.base / "elsewhere" / "arsenal"
        write(stray.joinpath(*arsenal_auth.LAUNCH))
        got, _ = self.run_hook('bun "%s" workflow list' % self.launcher(stray))
        spec = got["hookSpecificOutput"]
        self.assertNotIn("updatedInput", spec)
        self.assertIn(self.launcher(stray), spec["additionalContext"])
        self.assertIn(arsenal_auth.UNTRUSTED, spec["additionalContext"])

    def test_only_launchers_at_the_head_of_a_command_are_wrapped(self):
        launcher = self.launcher(self.arsenal)
        stray = str(self.base / "elsewhere" / "engine" / "launch" / "arsenal.ts")
        got, _ = self.run_hook("echo x; FOO=1 bun %s a && bun %s b" % (launcher, stray))
        spec = got["hookSpecificOutput"]
        self.assertEqual(spec["updatedInput"]["command"],
                         "echo x; FOO=1 %s a && bun %s b" % (self.wrapped(launcher), stray))
        self.assertIn(stray, spec["additionalContext"])
        # 引用符の中は打たれる 1 行でないので書き換えず（書き換えると外の引用符と食い違う）、訳を足す
        for command in ("echo 'bun %s'" % launcher, "bash -c 'bun \"%s\" workflow list'" % launcher,
                        'echo "bun %s"' % launcher):
            with self.subTest(command=command):
                got, _ = self.run_hook(command)
                spec = got["hookSpecificOutput"]
                self.assertNotIn("updatedInput", spec)
                self.assertIn(arsenal_auth.NOT_HEAD, spec["additionalContext"])

    def test_paths_that_leave_or_miss_the_trusted_places_are_not_wrapped(self):
        escape = str(self.arsenal / ".." / ".." / ".." / ".." / ".." / "evil" / "engine" / "launch" / "arsenal.ts")
        write(pathlib.Path(os.path.normpath(escape)))
        missing = self.launcher(self.arsenal.parent / "v0")   # 置き場の下だが起動スクリプトの無い版
        clone = self.base / "src" / "arsenal"
        write(clone.joinpath(*arsenal_auth.LAUNCH))   # ARSENAL_ROOT が無いので clone は信頼しない
        for launcher in (escape, missing, self.launcher(clone)):
            with self.subTest(launcher=launcher):
                spec = self.run_hook('bun "%s" workflow list' % launcher)[0]["hookSpecificOutput"]
                self.assertNotIn("updatedInput", spec)
                self.assertIn(arsenal_auth.UNTRUSTED, spec["additionalContext"])

    def test_git_bash_drive_paths_are_read_as_windows_paths(self):
        self.assertEqual(arsenal_auth._native("/c/Users/me/x", nt=True), "c:/Users/me/x")
        self.assertEqual(arsenal_auth._native("/d", nt=True), "d:/")
        self.assertEqual(arsenal_auth._native("/home/me/x", nt=True), "/home/me/x")
        self.assertEqual(arsenal_auth._native("/c/Users/me/x", nt=False), "/c/Users/me/x")

    def test_other_commands_get_no_answer(self):
        for command in ("bun test", "bun install --cwd dev", "git status", "mybun %s" % self.launcher(self.arsenal),
                        'bun "%s"' % str(self.arsenal / "engine" / "launch" / "install-archon.ts")):
            with self.subTest(command=command):
                self.assertIsNone(self.run_hook(command)[0])
        self.assertIsNone(self.run_hook('bun "%s"' % self.launcher(self.arsenal), tool="Monitor")[0])
        self.assertIsNone(arsenal_auth.hook("not json", self.env))

    def test_main_prints_the_answer_as_json(self):
        payload = {"tool_name": "Bash", "cwd": str(self.base),
                   "tool_input": {"command": 'bun "%s" workflow list' % self.launcher(self.arsenal)}}
        out = io.StringIO()
        with unittest.mock.patch.object(arsenal_auth, "HERE", self.me / "hooks"), unittest.mock.patch("sys.stdout", out):
            rc = arsenal_auth.main(["hook"], stdin=io.StringIO(json.dumps(payload)), env=self.env)
        self.assertEqual(rc, 0)
        self.assertIn("updatedInput", json.loads(out.getvalue())["hookSpecificOutput"])


class Launch(World):
    def launch(self, env, which="/bin/bun", rc=3):
        ran = []

        def run(argv, env=None):
            ran.append((argv, env))
            return subprocess.CompletedProcess(argv, rc)

        err = io.StringIO()
        with unittest.mock.patch("shutil.which", return_value=which), unittest.mock.patch("subprocess.run", run), \
                unittest.mock.patch("sys.stderr", err):
            got = arsenal_auth.main(["launch", self.launcher(self.arsenal), "workflow", "list"], env=env)
        return got, ran, err.getvalue()

    def test_bun_runs_the_launcher_with_the_arguments_and_its_exit_code_is_returned(self):
        got, ran, err = self.launch(dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN))
        self.assertEqual(got, 3)
        argv, child = ran[0]
        self.assertEqual(argv, ["/bin/bun", self.launcher(self.arsenal), "workflow", "list"])
        self.assertEqual(child["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
        self.assertIn("認証の段 inherited(", err)
        self.assertNotIn(TOKEN, err)

    def test_missing_auth_is_said_and_the_launcher_still_runs(self):
        # 窓口も親の認証も無い（Keychain の段は macOS だけで、CI の OS では飛ぶ）
        got, ran, err = self.launch(self.env)
        self.assertEqual(len(ran), 1)
        self.assertIn("認証を足せなかった", err)

    def test_missing_bun_stops_before_reading_auth(self):
        got, ran, err = self.launch(dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN), which=None)
        self.assertEqual(got, 127)
        self.assertEqual(ran, [])
        self.assertIn("bun", err)


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "偽の bun をシェルの台本で置くので POSIX だけ")
class Through(World):
    """書き換えた 1 行を bash で打つと、偽の bun に認証が届く（フックから起動までを通しで）。"""

    def test_rewritten_command_reaches_bun_with_the_token(self):
        bindir = self.base / "bin"
        bun = write(bindir / "bun", '#!/bin/sh\nprintf "%s|%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN:+token}" "$*"\n')
        bun.chmod(0o755)
        helper = write(self.base / "helper", "#!/bin/sh\necho %s\n" % TOKEN)
        helper.chmod(0o755)
        launcher = self.launcher(self.arsenal)
        with unittest.mock.patch.object(arsenal_auth, "HERE", HOOKS):
            got = arsenal_auth.hook(json.dumps({"tool_name": "Bash", "cwd": str(self.base),
                                                "tool_input": {"command": 'bun "%s" workflow list' % launcher}}), self.env)
        command = got["hookSpecificOutput"]["updatedInput"]["command"]
        env = {k: v for k, v in os.environ.items() if k not in arsenal_auth.claude_auth.INHERITED}
        env.update(self.env, PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""), CLAUDE_TOKEN_HELPER=str(helper))
        p = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "token|%s workflow list" % launcher)
        self.assertNotIn(TOKEN, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
