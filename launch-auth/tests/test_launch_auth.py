"""launch-auth の振る舞い（入口から見た仕様）。

- session（会話の開始のフック）: 入れたプラグインの plugin.json の metadata の launchers が宣言するプログラムと同じ名前の中継を
  CLAUDE_PLUGIN_DATA の下の bin に置き、その bin を PATH の頭に足す 1 行を CLAUDE_ENV_FILE に足す（ほかのフックの行は消さず、
  同じ行を二度書かない）。トークンはどこにも書かない。宣言の無い名前・素の名前でない物の中継は置かない。
- 中継を通した打ち方: 打ち方（頭の cd・変数で書いたパス・相対のパス・頭の代入・bash -c の中）に依らず、シェルが解いた後のファイルが、
  上へたどって最初に在る plugin.json が宣言する起動スクリプトなら、置き場（入れたプラグイン・clone・作業場）に依らず、本物の
  プログラムに認証を足して渡す。宣言の無いファイルやファイルでない引数は、そのまま本物に渡す。トークンの値は出さない。
- session は、中継を置けた会話にだけ印を置き（会話の id が使えなければ、中継は置き印は置かない）、CLAUDE_PLUGIN_DATA の bin・sessions の
  ほかの物（前の作りの tickets など）と、30 日触られていない印を消す。check は、印の在る会話の印を触って新しくする。
- check（Bash の打つ前のフック）: 印の無い会話（会話の開始のフックが走っていない）で、宣言されたプログラムと起動スクリプトのファイル名を
  含む 1 行を打とうとしたら、認証が足されないかもしれないことと通し方（中継と同じ入口を直に打つ形・新しい会話・
  claude --resume <会話の id>）を、会話に 1 回だけ知らせる。1 行は書き換えず、止めない。印の在る会話・宣言に当たらない 1 行・
  会話の id の無い入力では何も言わない。
- check は、どの会話・どの 1 行でも、中継の置き場が在れば、宣言されたプログラムのうち中継が無いか中継の指す launch_auth.py が無い物と、
  置き場をパスの字で書いた前の形（bin= の行）の物を、自分の版を指す形で書き直す。指す先の在る今の形の中継（別の版の物も）は
  書き直さない。置き場が無ければ何も作らない。
- 中継は自分を呼ばない: 中継の置き場が、書いた時と別の字（symlink 越し・末尾の /・相対）で PATH に在っても、本物のプログラムに届き、
  子の PATH にその置き場は残らない。run は --shim <中継> を受けると、その置き場と物理の同じ要素を PATH から抜いて本物を引く。
"""

import io
import json
import os
import pathlib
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
DECLARATION = {"name": "arsenal", "metadata": {"launchers": [{"program": "bun", "script": LAUNCH}]}}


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
    """設定のフォルダ（<cfg>/plugins/cache/<マーケット>/<名前>/<版>）に、宣言を持つツール arsenal が入った形を作る。"""

    def setUp(self):
        self.base = pathlib.Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.cfg = self.base / "cfg"
        cache = self.cfg / "plugins" / "cache"
        self.arsenal = tool(cache / "arsenal" / "arsenal" / "v2")
        self.plain = tool(cache / "other" / "plain" / "v1", manifest={"name": "plain"})
        self.install({"arsenal@arsenal": [{"scope": "user", "installPath": str(self.arsenal)}],
                      "plain@other": [{"scope": "user", "installPath": str(self.plain)}]})
        self.bindir = self.base / "bin"
        # 偽の bun（認証が届いたかと引数を出す）。Windows の shutil.which は PATHEXT の拡張子の付いた名前しか当てないので拡張子を付ける。
        # 中身を走らせるのは Through（POSIX だけ）
        written = write(self.bindir / ("bun.exe" if os.name == "nt" else "bun"),
                        '#!/bin/sh\nprintf "%s|%s|%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN:+token}" "$*" "$PATH"\n')
        written.chmod(0o755)
        found = shutil.which("bun", path=str(self.bindir))
        self.assertIsNotNone(found, f"偽の bun を {self.bindir} から引けない（Windows なら PATHEXT に .EXE が在るかを見る）")
        self.bun = found
        self.data = self.base / "data"
        self.env_file = write(self.base / "session-env" / "hook.sh", "export OTHER=1\n")
        self.env = {"CLAUDE_CONFIG_DIR": str(self.cfg), "HOME": str(self.base / "home"), "PATH": str(self.bindir),
                    "CLAUDE_PLUGIN_DATA": str(self.data), "CLAUDE_ENV_FILE": str(self.env_file)}

    def install(self, plugins):
        write(self.cfg / "plugins" / "installed_plugins.json", json.dumps({"version": 2, "plugins": plugins}))

    def shims(self):
        bindir = self.data / launch_auth.BIN
        return sorted(p.name for p in bindir.iterdir()) if bindir.is_dir() else []


class Session(World):
    def test_shims_are_placed_for_declared_programs_and_put_at_the_head_of_path_once(self):
        other = tool(self.base / "py-tool", manifest={"metadata": {"launchers": [
            {"program": "python3", "script": "run.py"}, {"program": "../evil", "script": "x"}, {"program": 3}, {"program": ["x"]}, {"program": {}},
            {"program": "node", "script": ["x"]}, "bun"]}})
        self.install({"arsenal@arsenal": [{"installPath": str(self.arsenal)}, {"installPath": str(self.base / "gone")}],
                      "py@x": [{"installPath": str(other)}], "broken": "x"})
        self.assertEqual(launch_auth.session(self.env), ["bun", "python3"])
        self.assertEqual(self.shims(), ["bun", "python3"])
        shim = (self.data / launch_auth.BIN / "bun").read_text(encoding="utf-8")
        self.assertIn("launch_auth.py", shim)
        self.assertTrue(os.access(self.data / launch_auth.BIN / "bun", os.X_OK) or os.name == "nt")
        # 会話の再開・compact で二度走っても、ほかのフックの行を残し、同じ行を二度書かない
        launch_auth.session(self.env)
        lines = self.env_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "export OTHER=1")
        self.assertEqual(len(lines), 2)
        self.assertIn(launch_auth._bash_path(str(self.data / launch_auth.BIN)), lines[1])
        self.assertTrue(lines[1].startswith("export PATH=") and lines[1].endswith(':$PATH"'), lines[1])

    def test_token_is_written_nowhere(self):
        launch_auth.session(dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN))
        for path in [self.env_file] + list((self.data / launch_auth.BIN).iterdir()):
            self.assertNotIn(TOKEN, path.read_text(encoding="utf-8"))

    def test_shims_of_programs_no_longer_declared_are_removed(self):
        write(self.data / launch_auth.BIN / "node", "old")
        launch_auth.session(self.env)
        self.assertEqual(self.shims(), ["bun"])

    def test_nothing_is_placed_without_a_declaration_or_a_place_to_write(self):
        for env in (dict(self.env, CLAUDE_CONFIG_DIR=str(self.base / "none")),
                    {k: v for k, v in self.env.items() if k != "CLAUDE_ENV_FILE"},
                    {k: v for k, v in self.env.items() if k != "CLAUDE_PLUGIN_DATA"}):
            with self.subTest(env=env):
                self.assertEqual(launch_auth.session(env), [])
                self.assertEqual(self.shims(), [])
                self.assertEqual(self.env_file.read_text(encoding="utf-8"), "export OTHER=1\n")

    def test_windows_paths_are_written_in_the_git_bash_form(self):
        self.assertEqual(launch_auth._bash_path(r"C:\Users\me\data\bin", nt=True), "/c/Users/me/data/bin")
        self.assertEqual(launch_auth._bash_path("D:", nt=True), "/d")
        self.assertEqual(launch_auth._bash_path("/home/me/bin", nt=True), "/home/me/bin")
        self.assertEqual(launch_auth._bash_path(r"C:\x", nt=False), r"C:\x")


class Run(World):
    def run_launcher(self, argv, env, cwd=None):
        ran = []
        err = io.StringIO()
        with unittest.mock.patch.object(launch_auth, "_exec", lambda a, e: ran.append((a, e)) or 3), \
                unittest.mock.patch("sys.stderr", err):
            got = launch_auth.run(argv, env, cwd=cwd or str(self.base))
        return got, ran, err.getvalue()

    def test_declared_launchers_get_auth_wherever_they_live(self):
        clone = tool(self.base / "src" / "arsenal")
        work = tool(self.base / "worktrees" / "arsenal" / "feat-x")
        escape = str(self.arsenal / ".." / ".." / ".." / ".." / ".." / ".." / "src" / "arsenal" / LAUNCH)
        env = dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN)
        for script, cwd in ((str(self.arsenal / LAUNCH), None), (str(work / LAUNCH), None), (escape, None),
                            (LAUNCH, str(clone))):   # 相対のパスは打った時の作業のフォルダから読む
            with self.subTest(script=script):
                got, ran, err = self.run_launcher(["bun", script, "workflow", "list"], env, cwd=cwd)
                self.assertEqual(got, 3)
                argv, child = ran[0]
                self.assertEqual(argv, [self.bun, script, "workflow", "list"])
                self.assertEqual(child["CLAUDE_CODE_OAUTH_TOKEN"], TOKEN)
                self.assertIn("認証の段 inherited(", err)
                self.assertNotIn(TOKEN, err)

    def test_undeclared_files_run_as_they_are(self):
        undeclared = tool(self.base / "plain", manifest={"name": "plain"})
        bare = tool(self.base / "bare", manifest=None)
        write(self.arsenal / "engine" / "launch" / "install-archon.ts")
        for program, script in (("node", str(self.arsenal / LAUNCH)),              # 宣言と違うプログラム
                                ("bun", str(self.arsenal / "engine" / "launch" / "install-archon.ts")),   # 宣言の無いファイル
                                ("bun", str(undeclared / LAUNCH)),                 # plugin.json は在るが宣言が無い
                                ("bun", str(bare / LAUNCH))):                      # plugin.json が無い
            with self.subTest(program=program, script=script):
                write(self.bindir / ("node.exe" if os.name == "nt" else "node")).chmod(0o755)
                got, ran, err = self.run_launcher([program, script], self.env)
                self.assertEqual(len(ran), 1)
                self.assertIs(ran[0][1], self.env)
                self.assertEqual(err, "")

    def test_missing_program_or_arguments_run_nothing(self):
        got, ran, err = self.run_launcher(["bun", str(self.arsenal / LAUNCH)], dict(self.env, PATH=str(self.base / "none")))
        self.assertEqual((got, ran), (127, []))
        self.assertIn("PATH に無い", err)
        self.assertEqual(self.run_launcher(["bun"], self.env)[:2], (2, []))

    def test_missing_auth_is_said_and_the_launcher_still_runs(self):
        # 窓口も親の認証も無い（Keychain の段は macOS だけで、CI の OS では飛ぶ）
        got, ran, err = self.run_launcher(["bun", str(self.arsenal / LAUNCH)], self.env)
        self.assertEqual(len(ran), 1)
        self.assertIn("認証を足せなかった", err)


    def test_the_shim_place_is_dropped_from_path_whatever_its_spelling(self):
        place = self.base / "real-data" / "bin"
        write(place / "bun", "#!/bin/sh\n").chmod(0o755)
        link = self.base / "link"
        try:
            link.symlink_to(self.base / "real-data", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink を作れない")
        env = dict(self.env, CLAUDE_CODE_OAUTH_TOKEN=TOKEN)
        for spelled in (str(place), str(place) + os.sep, str(link / "bin"), os.path.join("real-data", "bin")):
            with self.subTest(spelled=spelled):
                path = os.pathsep.join([spelled, str(self.bindir)])
                got, ran, err = self.run_launcher(["--shim", str(link / "bin" / "bun"), "bun", str(self.arsenal / LAUNCH)],
                                                  dict(env, PATH=path))
                argv, child = ran[0]
                self.assertEqual(argv[0], self.bun)
                self.assertEqual(child["PATH"], str(self.bindir))
        got, ran, err = self.run_launcher(["--shim"], env)
        self.assertEqual((got, ran), (2, []))


class Check(World):
    """会話の開始のフックが走っていない会話で、宣言された起動スクリプトを打つ前に知らせる。"""

    LINE = 'A=/somewhere; bun "$A/%s" workflow run simplify-loop' % LAUNCH

    def hook(self, command, sid="sess-1"):
        return {"session_id": sid, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}

    def test_a_conversation_without_shims_is_told_once_how_to_get_them(self):
        note = launch_auth.check(self.env, self.hook(self.LINE))
        self.assertIsNotNone(note)
        for said in ("bun %s" % LAUNCH, "claude --resume sess-1", "/reload-plugins", "`%s`" % launch_auth._direct("bun")):
            self.assertIn(said, note)
        self.assertIsNone(launch_auth.check(self.env, self.hook(self.LINE)))   # 同じ会話には 2 回目を言わない
        self.assertIsNotNone(launch_auth.check(self.env, self.hook(self.LINE, sid="sess-2")))   # 別の会話には言う

    def test_a_conversation_whose_start_placed_the_shims_is_not_told(self):
        launch_auth.session(self.env, {"session_id": "sess-1"})
        self.assertIsNone(launch_auth.check(self.env, self.hook(self.LINE)))

    def test_lines_that_do_not_name_a_declared_launcher_are_not_told(self):
        for command in ("bun install", "bun test", "node %s" % LAUNCH, "bun engine/launch/install-archon.ts", "bunx arsenal.ts"):
            with self.subTest(command=command):
                self.assertIsNone(launch_auth.check(self.env, self.hook(command)))

    def test_input_without_a_usable_session_id_or_data_folder_says_nothing(self):
        no_data = {k: v for k, v in self.env.items() if k != "CLAUDE_PLUGIN_DATA"}
        for env, hook in ((self.env, self.hook(self.LINE, sid="../x")), (self.env, {"tool_input": {"command": self.LINE}}),
                          (self.env, self.hook(None)), (no_data, self.hook(self.LINE))):
            with self.subTest(hook=hook):
                self.assertIsNone(launch_auth.check(env, hook))

    def test_the_hook_prints_a_pretooluse_notice_and_never_blocks(self):
        out = io.StringIO()
        with unittest.mock.patch("sys.stdin", io.StringIO(json.dumps(self.hook(self.LINE)))), \
                unittest.mock.patch("sys.stdout", out):
            self.assertEqual(launch_auth.main(["check"], self.env), 0)
        got = json.loads(out.getvalue())
        self.assertEqual(got["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", got["hookSpecificOutput"])
        self.assertNotIn("updatedInput", got["hookSpecificOutput"])
        self.assertIn("claude --resume", got["systemMessage"])

    def test_the_way_the_notice_gives_runs_the_launcher_through_the_same_entry_as_the_shim(self):
        words = launch_auth._direct("bun").split()
        self.assertEqual(words[0], "bash")
        self.assertEqual(words[-2:], ["run", "bun"])
        for name in ("run-python.sh", "launch_auth.py"):
            self.assertTrue(any(os.path.isfile(launch_auth._native_path(w.strip("'"))) and w.strip("'").endswith(name)
                                for w in words), (name, words))

    def test_shims_that_are_missing_or_point_to_a_removed_version_are_mended_before_any_line(self):
        launch_auth.session(self.env, {"session_id": "sess-1"})
        bindir = self.data / launch_auth.BIN
        here = launch_auth._bash_path(str(launch_auth.HERE / "launch_auth.py"))
        elsewhere = write(self.base / "other-version" / "launch_auth.py")
        tool(self.base / "py-tool", manifest={"metadata": {"launchers": [{"program": "python3", "script": "run.py"}]}})
        self.install({"arsenal@arsenal": [{"installPath": str(self.arsenal)}],
                      "py@x": [{"installPath": str(self.base / "py-tool")}],
                      "node@x": [{"installPath": str(tool(self.base / "node-tool", manifest={
                          "metadata": {"launchers": [{"program": "node", "script": "run.js"}]}}))}]})
        kept = "#!/usr/bin/env bash\nsrc='%s'\n" % elsewhere
        write(bindir / "node", kept)
        for sid in ("sess-1", "other", None):   # 印の在る会話・無い会話・会話の id の無い入力のどれでも
            with self.subTest(sid=sid):
                write(bindir / "bun", "#!/usr/bin/env bash\nsrc=%s\n" % (self.base / "removed-version" / "launch_auth.py"))
                write(bindir / "python3", "#!/usr/bin/env bash\n# 前の形（src の行が無い）\n")
                launch_auth.check(self.env, self.hook("ls", sid=sid))
                for name in ("bun", "python3"):
                    self.assertIn("src=%s\n" % launch_auth.shlex.quote(here), (bindir / name).read_text(encoding="utf-8"))
                self.assertEqual((bindir / "node").read_text(encoding="utf-8"), kept)
        # 置き場をパスの字で書いた前の形は、指す先が在っても書き直す（置き場が symlink 越しだと自分を呼び続けた）
        write(bindir / "bun", "#!/usr/bin/env bash\nbin=%s\nsrc=%s\n" % (self.base / "link" / "bin", here))
        launch_auth.check(self.env, self.hook("ls"))
        self.assertNotIn("bin=", (bindir / "bun").read_text(encoding="utf-8"))
        for name in ("bun", "python3"):
            (bindir / name).unlink()
        launch_auth.check(self.env, self.hook("ls"))
        self.assertEqual(self.shims(), ["bun", "node", "python3"])

    def test_nothing_is_made_where_no_conversation_placed_shims(self):
        launch_auth.check(self.env, self.hook("ls"))
        self.assertEqual(self.shims(), [])

    def test_windows_shim_paths_are_read_back_in_the_native_form(self):
        self.assertEqual(launch_auth._native_path("/c/Users/me/launch_auth.py", nt=True), "C:/Users/me/launch_auth.py")
        self.assertEqual(launch_auth._native_path("/d", nt=True), "D:/")
        self.assertEqual(launch_auth._native_path("/c/x", nt=False), "/c/x")
        path = r"C:\Users\me\launch_auth.py"
        self.assertEqual(launch_auth._native_path(launch_auth._bash_path(path, nt=True), nt=True), path.replace("\\", "/"))

    def marks(self):
        sessions = self.data / launch_auth.SESSIONS
        return sorted(p.name for p in sessions.iterdir()) if sessions.is_dir() else []

    def test_only_a_conversation_whose_shims_were_placed_is_marked(self):
        for env in (dict(self.env, CLAUDE_CONFIG_DIR=str(self.base / "none")),
                    {k: v for k, v in self.env.items() if k != "CLAUDE_ENV_FILE"},
                    dict(self.env, CLAUDE_ENV_FILE=str(self.base / "no-such-dir" / "hook.sh"))):
            with self.subTest(env=env):
                launch_auth.session(env, {"session_id": "sess-1"})
                self.assertEqual(self.marks(), [])
        for hook in ({}, {"session_id": "../x"}, None):
            with self.subTest(hook=hook):
                self.assertEqual(launch_auth.session(self.env, hook), ["bun"])
                self.assertEqual(self.marks(), [])

    def test_old_marks_go_and_marks_in_use_are_kept_fresh(self):
        old = time.time() - (launch_auth.SESSION_DAYS + 1) * 86400
        for sid in ("gone", "in-use"):
            os.utime(write(self.data / launch_auth.SESSIONS / sid), (old, old))
        self.assertIsNone(launch_auth.check(self.env, self.hook(self.LINE, sid="in-use")))
        launch_auth.session(self.env, {"session_id": "sess-1"})
        self.assertEqual(self.marks(), ["in-use", "sess-1"])

    def test_leftovers_of_earlier_designs_are_removed_at_the_start(self):
        write(self.data / "tickets" / "old.json", "{}")
        write(self.data / "stray", "x")
        launch_auth.session(self.env, {"session_id": "sess-1"})
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), [launch_auth.BIN, launch_auth.SESSIONS])


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "偽の bun をシェルの台本で置くので POSIX だけ")
class Through(World):
    """会話の開始のフックが書いた行を読んだ bash で打つと、打ち方に依らず、宣言された起動スクリプトにだけ認証が届く。"""

    def test_any_way_of_writing_the_launcher_reaches_bun_with_the_token(self):
        helper = write(self.base / "helper", "#!/bin/sh\necho %s\n" % TOKEN)
        helper.chmod(0o755)
        clone = tool(self.base / "src" / "arsenal")
        launch_auth.session(self.env)
        shim_bin = str(self.data / launch_auth.BIN)
        env = {k: v for k, v in os.environ.items() if k not in launch_auth.claude_auth.INHERITED}
        env.update(self.env, PATH="%s:%s" % (self.bindir, os.environ.get("PATH", "")), CLAUDE_TOKEN_HELPER=str(helper))
        launcher = str(self.arsenal / LAUNCH)
        for command, token in (
            ('A=%s; cd %s && bun "$A/%s" workflow list' % (self.arsenal, self.base, LAUNCH), "token"),   # 変数で書いたパス
            ("cd %s && bun %s workflow list" % (clone, LAUNCH), "token"),                                  # cd の後の相対のパス
            ("FOO=1 bash -c 'env bun \"%s\" workflow list'" % launcher, "token"),                          # 頭の代入・bash -c・env
            ("bun %s workflow list" % (self.arsenal / "README.md"), ""),                                   # 宣言の無いファイル
            ("bun workflow list", ""),                                                                     # ファイルでない引数
        ):
            with self.subTest(command=command):
                if "README" in command:
                    write(self.arsenal / "README.md")
                p = subprocess.run(["bash", "-c", '. "%s"; %s' % (self.env_file, command)], env=env, cwd=str(self.base),
                                   capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertEqual(p.returncode, 0, p.stderr)
                got, args, path = p.stdout.strip().split("|")
                self.assertEqual(got, token, p.stderr)
                self.assertTrue(args.endswith("workflow list"), args)
                # 起動したツールの中の同じプログラムは中継を通らない
                self.assertNotIn(shim_bin, path.split(":"))
                self.assertNotIn(TOKEN, p.stdout + p.stderr)

    def test_the_shim_reaches_the_real_program_when_its_place_is_spelled_differently_in_path(self):
        launch_auth.session(self.env)
        link = self.base / "link"
        link.symlink_to(self.base, target_is_directory=True)
        place = self.data / launch_auth.BIN
        env = {k: v for k, v in os.environ.items() if k not in launch_auth.claude_auth.INHERITED}
        env.update(self.env, PATH=os.environ.get("PATH", ""), CLAUDE_CODE_OAUTH_TOKEN=TOKEN)   # bash と env はこの環境の PATH で引く
        for spelled in (str(place), str(place) + "/", str(link / "data" / launch_auth.BIN), "data/" + launch_auth.BIN):
            with self.subTest(spelled=spelled):
                for written in (place, link / "data" / launch_auth.BIN):   # 中継を本物のパスからも symlink 越しにも打つ
                    path = "%s:%s:%s" % (spelled, written, self.bindir)
                    p = subprocess.run(["bash", "-c", 'PATH="%s:$PATH"; bun "%s" workflow list' % (path, self.arsenal / LAUNCH)],
                                       env=env, cwd=str(self.base), capture_output=True, text=True, encoding="utf-8", timeout=60)
                    self.assertEqual(p.returncode, 0, p.stderr)
                    self.assertEqual(p.stderr.count("認証の段"), 1, p.stderr)
                    got, args, child_path = p.stdout.strip().split("|")
                    self.assertEqual(got, "token")
                    self.assertNotIn(os.path.realpath(place), [os.path.realpath(os.path.join(str(self.base), e))
                                                              for e in child_path.split(":") if e])


if __name__ == "__main__":
    unittest.main()
