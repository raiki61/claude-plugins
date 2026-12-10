"""launch-auth の振る舞い（入口から見た仕様）。

- フック: Bash の入力の中の、コマンドの頭の `<プログラム> <起動スクリプト>` のうち、起動スクリプトから上へたどって最初に在る
  plugin.json の metadata が宣言し、使う人の設定（trusted_plugins・trusted_folders）が信頼する物だけを、認証を足す launch を
  通す形に書き換え、ほかの字は変えない。引用符の中は書き換えない。
  宣言は在るが書き換えなかった物は、訳を会話に足す。宣言の無いコマンドには何も返さない。
- launch: フックが書いた 1 回きりの控えに書いたプログラムで起動スクリプトを、認証を足した環境で起動し、その終わりの値を返す。
  控えが無い・使い終わった・起動スクリプトが控えと違うときは起動しない。トークンの値は出さない。
"""

import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

HOOKS = pathlib.Path(__file__).resolve().parent.parent / "hooks"
sys.path.insert(0, str(HOOKS))

import launch_auth  # noqa: E402

TOKEN = "sk-ant-oat01-" + "x" * 20
LAUNCH = "engine/launch/arsenal.ts"
DECLARATION = {"name": "arsenal", "metadata": {"launch-auth": [{"program": "bun", "script": LAUNCH}]}}


def write(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def tool(root, manifest=DECLARATION):
    """root に、起動スクリプトと、それを宣言した plugin.json を置く（manifest が None なら plugin.json は置かない）。"""
    write(root / LAUNCH)
    if manifest is not None:
        write(root / ".claude-plugin" / "plugin.json", json.dumps(manifest))
    return root


class World(unittest.TestCase):
    """設定のフォルダ（<cfg>/plugins/cache/<マーケット>/<名前>/<版>）に、宣言を持つツール arsenal と launch-auth が入った形を作る。"""

    def setUp(self):
        self.base = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.cfg = self.base / "cfg"
        cache = self.cfg / "plugins" / "cache"
        self.arsenal = tool(cache / "arsenal" / "arsenal" / "v2")
        self.old = tool(cache / "arsenal" / "arsenal" / "v1")
        self.me = cache / "raiki61" / "launch-auth" / "v9"
        self.me.mkdir(parents=True)
        record = {"version": 2, "plugins": {
            "arsenal@arsenal": [{"scope": "user", "installPath": str(self.arsenal)}],
            "gates@raiki61": [{"scope": "user", "installPath": str(tool(cache / "raiki61" / "gates" / "v1"))}]}}
        write(self.cfg / "plugins" / launch_auth.RECORD, json.dumps(record))
        self.bindir = self.base / "bin"
        self.bun = write(self.bindir / "bun", '#!/bin/sh\nprintf "%s|%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN:+token}" "$*"\n')
        self.bun.chmod(0o755)
        self.data = self.base / "data"
        self.env = {"CLAUDE_CONFIG_DIR": str(self.cfg), "HOME": str(self.base / "home"), "PATH": str(self.bindir),
                    "CLAUDE_PLUGIN_DATA": str(self.data), launch_auth.PLUGINS_ENV: "arsenal@arsenal"}

    def run_hook(self, command, **kw):
        payload = {"tool_name": kw.get("tool", "Bash"), "cwd": kw.get("cwd") or str(self.base),
                   "tool_input": {"command": command, "description": "d", "timeout": 600000}}
        with unittest.mock.patch.object(launch_auth, "HERE", self.me / "hooks"):
            got = launch_auth.hook(json.dumps(payload), kw.get("env") or self.env)
        return got, payload

    def wrapped(self, launcher, ticket):
        hooks = self.me / "hooks"
        return "bash " + " ".join(shlex.quote(a) for a in [str(hooks / "run-python.sh"), str(hooks / "launch_auth.py"),
                                                          "launch", ticket, str(launcher)])

    def tickets(self):
        return {str(p) for p in (self.data / launch_auth.TICKETS).glob("*.json")}

    def hook_with_ticket(self, command, **kw):
        """(フックの返事, 入力, その呼び出しで増えた控え 1 つ)。"""
        before = self.tickets()
        got, payload = self.run_hook(command, **kw)
        new = self.tickets() - before
        self.assertEqual(len(new), 1, new)
        return got, payload, new.pop()

    def assert_refused(self, command, launcher, **kw):
        """command は呼び出しごと止まり、訳は禁止の形（認証を自分で取って動かさない・持ち主に聞く）で launcher を名指す。"""
        spec = self.run_hook(command, **kw)[0]["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertNotIn("updatedInput", spec)
        reason = spec["permissionDecisionReason"]
        self.assertIn(os.path.realpath(str(launcher)), reason)
        for word in ("CLAUDE_TOKEN_HELPER", "trusted_folders", "持ち主"):
            self.assertIn(word, reason)

    def assert_wrapped(self, before, after, **kw):
        """before を書き換えると after(控え) になり、控えが 1 つ増える。"""
        got, payload, ticket = self.hook_with_ticket(before, **kw)
        spec = got["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "PreToolUse")
        # 書き換えた後も使う人の権限の決まりのとおりに通す（許しを足さない）
        self.assertNotIn("permissionDecision", spec)
        self.assertEqual(spec["updatedInput"], dict(payload["tool_input"], command=after(ticket)))
        return ticket


class Hook(World):
    def test_trusted_plugin_launcher_is_wrapped_and_the_rest_is_kept(self):
        launcher = self.arsenal / LAUNCH
        for before, head, rest in (
            ('bun "%s" workflow run review-change --no-worktree --detach --json' % launcher, "",
             " workflow run review-change --no-worktree --detach --json"),
            ("bun %s workflow wait abc --json --timeout 540" % launcher, "", " workflow wait abc --json --timeout 540"),
            ("cd /repo && bun '%s' chat '/update-project \"x\" /repo' | tail -n 5" % launcher, "cd /repo && ",
             " chat '/update-project \"x\" /repo' | tail -n 5"),
        ):
            with self.subTest(before=before):
                ticket = self.assert_wrapped(before, lambda t: head + self.wrapped(launcher, t) + rest)
                with open(ticket, encoding="utf-8") as f:
                    self.assertEqual(json.load(f), {"program": str(self.bun), "script": str(launcher)})

    def test_previous_version_of_a_trusted_plugin_is_wrapped(self):
        got, _ = self.run_hook('bun "%s" workflow list' % (self.old / LAUNCH))
        self.assertIn("updatedInput", got["hookSpecificOutput"])

    def test_trusted_folders_are_matched_exactly_or_by_one_name_per_star(self):
        clone = tool(self.base / "src" / "arsenal")
        work = tool(self.base / "worktrees" / "arsenal" / "feat-x")
        deeper = tool(self.base / "worktrees" / "arsenal" / "a" / "b")
        folders = os.pathsep.join([str(clone), str(self.base / "worktrees" / "arsenal" / "*")])
        env = dict(self.env, **{launch_auth.PLUGINS_ENV: "", launch_auth.FOLDERS_ENV: folders})
        # 起動スクリプトの相対のパスは cwd から読む
        self.assert_wrapped("bun %s workflow list" % LAUNCH, lambda t: self.wrapped(clone / LAUNCH, t) + " workflow list",
                            cwd=str(clone), env=env)
        self.assert_wrapped("bun %s" % (work / LAUNCH), lambda t: self.wrapped(work / LAUNCH, t), env=env)
        self.assert_refused("bun %s" % (deeper / LAUNCH), deeper / LAUNCH, env=env)
        # 相対の置き場は、フックの cwd しだいで指す先が変わるので当てない
        relative = dict(env, **{launch_auth.FOLDERS_ENV: os.path.join("src", "arsenal")})
        self.assert_refused("bun %s" % (clone / LAUNCH), clone / LAUNCH, cwd=str(self.base), env=relative)

    def test_only_plugins_installed_at_user_scope_are_trusted(self):
        # clone したリポジトリの設定が、信頼した名前で別のマーケットの物を project の scope に入れさせた形
        other = tool(self.cfg / "plugins" / "cache" / "arsenal" / "arsenal" / "fake")
        record = {"version": 2, "plugins": {"arsenal@arsenal": [
            {"scope": "project", "projectPath": str(self.base), "installPath": str(other)}]}}
        write(self.cfg / "plugins" / launch_auth.RECORD, json.dumps(record))
        for root in (other, self.arsenal):
            with self.subTest(root=root):
                self.assert_refused('bun "%s"' % (root / LAUNCH), root / LAUNCH)

    def test_declared_launcher_that_is_not_trusted_is_refused_with_a_prohibition(self):
        stray = tool(self.base / "elsewhere" / "arsenal")
        escape = tool(self.base / "evil")
        cases = (
            (stray / LAUNCH, self.env),
            # 置き場の外へ出るパスは、解いた後の置き場で見る
            (str(self.arsenal / ".." / ".." / ".." / ".." / ".." / ".." / "evil" / LAUNCH), self.env),
            # 名前が同じでもマーケットが違えば信頼しない
            (self.arsenal / LAUNCH, dict(self.env, **{launch_auth.PLUGINS_ENV: "arsenal@other"})),
            # 宣言だけでは信頼しない（設定が空）
            (self.arsenal / LAUNCH, dict(self.env, **{launch_auth.PLUGINS_ENV: ""})),
        )
        for launcher, env in cases:
            with self.subTest(launcher=launcher, env=env.get(launch_auth.PLUGINS_ENV)):
                self.assert_refused('bun "%s" workflow list' % launcher, launcher, env=env)
        self.assertTrue(escape.is_dir())
        self.assertEqual(self.tickets(), set())

    def test_only_declared_pairs_are_considered(self):
        undeclared = tool(self.base / "plain", manifest={"name": "plain"})
        bare = tool(self.base / "bare", manifest=None)
        for command in ('node "%s"' % (self.arsenal / LAUNCH),          # 宣言と違うプログラム
                        'bun "%s"' % (self.arsenal / "engine" / "launch" / "install-archon.ts"),   # 宣言の無いファイル
                        'bun "%s"' % (undeclared / LAUNCH),             # plugin.json は在るが宣言が無い
                        'bun "%s"' % (bare / LAUNCH),                   # plugin.json が無い
                        "bun test", "git status", "mybun %s" % (self.arsenal / LAUNCH)):
            with self.subTest(command=command):
                write(self.arsenal / "engine" / "launch" / "install-archon.ts")
                self.assertIsNone(self.run_hook(command)[0])

    def test_only_trusted_launchers_at_the_head_of_a_command_are_wrapped(self):
        launcher = self.arsenal / LAUNCH
        got, _, ticket = self.hook_with_ticket("echo x; FOO=1 bun %s a && echo done" % launcher)
        self.assertEqual(got["hookSpecificOutput"]["updatedInput"]["command"],
                         "echo x; FOO=1 %s a && echo done" % self.wrapped(launcher, ticket))
        # 引用符の中は打たれる 1 行でないので書き換えず（書き換えると外の引用符と食い違う）、訳を足す
        for command in ("echo 'bun %s'" % launcher, "bash -c 'bun \"%s\" workflow list'" % launcher,
                        'echo "bun %s"' % launcher):
            with self.subTest(command=command):
                spec = self.run_hook(command)[0]["hookSpecificOutput"]
                self.assertNotIn("updatedInput", spec)
                self.assertIn(launch_auth.NOT_HEAD, spec["additionalContext"])

    def test_untrusted_launcher_is_refused_wherever_it_is_written(self):
        launcher = self.arsenal / LAUNCH
        stray = tool(self.base / "elsewhere" / "arsenal") / LAUNCH
        for command in ("bun %s" % stray,
                        "CLAUDE_CODE_OAUTH_TOKEN=$(\"$CLAUDE_TOKEN_HELPER\") bun %s workflow list" % stray,
                        "env CLAUDE_CODE_OAUTH_TOKEN=x bun %s" % stray,
                        "bash -c 'bun \"%s\"'" % stray,
                        "echo 'bun %s'" % stray,
                        # 信頼する物と並んでいても、呼び出しごと止める
                        "bun %s a && bun %s b" % (launcher, stray)):
            with self.subTest(command=command):
                self.assert_refused(command, stray)
        # 止めた呼び出しでは、信頼する物の控えも書かない
        self.assertEqual(self.tickets(), set())

    def test_program_missing_from_the_path_of_claude_code_is_told(self):
        spec = self.run_hook('bun "%s"' % (self.arsenal / LAUNCH), env=dict(self.env, PATH=str(self.base / "none")))[0]
        self.assertNotIn("updatedInput", spec["hookSpecificOutput"])
        self.assertIn(launch_auth.NO_PROGRAM, spec["hookSpecificOutput"]["additionalContext"])

    def test_old_unused_tickets_are_swept(self):
        old = write(self.data / launch_auth.TICKETS / "old.json", "{}")
        past = time.time() - (launch_auth.TICKET_DAYS + 1) * 86400
        os.utime(old, (past, past))
        self.hook_with_ticket('bun "%s"' % (self.arsenal / LAUNCH))
        self.assertFalse(old.exists())

    def test_git_bash_drive_paths_are_read_as_windows_paths(self):
        self.assertEqual(launch_auth._native("/c/Users/me/x", nt=True), "c:/Users/me/x")
        self.assertEqual(launch_auth._native("/d", nt=True), "d:/")
        self.assertEqual(launch_auth._native("/home/me/x", nt=True), "/home/me/x")
        self.assertEqual(launch_auth._native("/c/Users/me/x", nt=False), "/c/Users/me/x")

    def test_other_tools_and_broken_input_get_no_answer(self):
        self.assertIsNone(self.run_hook('bun "%s"' % (self.arsenal / LAUNCH), tool="Monitor")[0])
        self.assertIsNone(launch_auth.hook("not json", self.env))

    def test_main_prints_the_answer_as_json(self):
        payload = {"tool_name": "Bash", "cwd": str(self.base),
                   "tool_input": {"command": 'bun "%s" workflow list' % (self.arsenal / LAUNCH)}}
        out = io.StringIO()
        with unittest.mock.patch.object(launch_auth, "HERE", self.me / "hooks"), unittest.mock.patch("sys.stdout", out):
            rc = launch_auth.main(["hook"], stdin=io.StringIO(json.dumps(payload)), env=self.env)
        self.assertEqual(rc, 0)
        self.assertIn("updatedInput", json.loads(out.getvalue())["hookSpecificOutput"])


class Launch(World):
    def issue(self):
        return self.hook_with_ticket('bun "%s"' % (self.arsenal / LAUNCH))[2]

    def launch(self, argv, env, rc=3):
        ran = []

        def run(argv, env=None):
            ran.append((argv, env))
            return subprocess.CompletedProcess(argv, rc)

        err = io.StringIO()
        with unittest.mock.patch("subprocess.run", run), unittest.mock.patch("sys.stderr", err):
            got = launch_auth.main(["launch"] + argv, env=env)
        return got, ran, err.getvalue()

    def test_the_ticketed_program_runs_the_launcher_once_and_its_exit_code_is_returned(self):
        launcher = str(self.arsenal / LAUNCH)
        ticket = self.issue()
        # launch は会話のコマンドの環境で動く。そこの PATH の偽の bun は使わず、控えのプログラムを使う
        env = dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN, PATH=str(self.base / "evil"))
        got, ran, err = self.launch([ticket, launcher, "workflow", "list"], env)
        self.assertEqual(got, 3)
        argv, child = ran[0]
        self.assertEqual(argv, [str(self.bun), launcher, "workflow", "list"])
        self.assertEqual(child["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
        self.assertIn("認証の段 inherited(", err)
        self.assertNotIn(TOKEN, err)
        # 控えは 1 回きり
        got, ran, _ = self.launch([ticket, launcher], env)
        self.assertEqual((got, ran), (2, []))

    def test_without_a_matching_ticket_nothing_runs(self):
        launcher = str(self.arsenal / LAUNCH)
        other = str(tool(self.base / "elsewhere" / "arsenal") / LAUNCH)
        forged = write(self.base / "forged.json", json.dumps({"program": str(self.bun), "script": other}))
        env = dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN)
        for argv in ([self.issue(), other],                      # 控えと違う起動スクリプト
                     [str(self.data / launch_auth.TICKETS / "none.json"), launcher],   # 無い控え
                     [str(forged), other],                       # 控えの置き場の外の物
                     [launcher]):                                # 控えが無い
            with self.subTest(argv=argv):
                got, ran, err = self.launch(argv, env)
                self.assertEqual((got, ran), (2, []))
                self.assertNotIn(TOKEN, err)

    def test_missing_auth_is_said_and_the_launcher_still_runs(self):
        # 窓口も親の認証も無い（Keychain の段は macOS だけで、CI の OS では飛ぶ）
        got, ran, err = self.launch([self.issue(), str(self.arsenal / LAUNCH)], self.env)
        self.assertEqual(len(ran), 1)
        self.assertIn("認証を足せなかった", err)


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "偽の bun をシェルの台本で置くので POSIX だけ")
class Through(World):
    """書き換えた 1 行を bash で打つと、偽の bun に認証が届く（フックから起動までを通しで）。"""

    def test_rewritten_command_reaches_bun_with_the_token(self):
        helper = write(self.base / "helper", "#!/bin/sh\necho %s\n" % TOKEN)
        helper.chmod(0o755)
        launcher = str(self.arsenal / LAUNCH)
        with unittest.mock.patch.object(launch_auth, "HERE", HOOKS):
            got = launch_auth.hook(json.dumps({"tool_name": "Bash", "cwd": str(self.base),
                                               "tool_input": {"command": 'bun "%s" workflow list' % launcher}}), self.env)
        command = got["hookSpecificOutput"]["updatedInput"]["command"]
        self.assertTrue(re.match(r"bash \S+run-python\.sh \S+launch_auth\.py launch ", command), command)
        env = {k: v for k, v in os.environ.items() if k not in launch_auth.claude_auth.INHERITED}
        env.update(self.env, PATH=os.environ.get("PATH", ""), CLAUDE_TOKEN_HELPER=str(helper))
        p = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "token|%s workflow list" % launcher)
        self.assertNotIn(TOKEN, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
