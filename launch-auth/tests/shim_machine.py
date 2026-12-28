"""中継（shim）の置き場を、いくつもの会話が使い合う世界を、本物の一時のフォルダと本物の bash の上で動かす状態の機械（test_stateful.py が回す）。

操作は、会話を始める・打つ前のフックを通して 1 行を打つ・プラグインを更新する（古い版を残すか消す）・起動スクリプトを宣言するツールを入れるか外す・
前の版の会話が前の形の中継を残す。中継を書く処理は、ファイルに書く所（書き足し・置き換え・削除）の手前のどこでも、途中で止まる（die_…）か、
別の会話の書く処理が割り込む（overlap）。止まる側と割り込む側は、本物の別の会話と同じく、別のプロセスで動かす。

確かめる条件は、どの操作の後でも: 中継のファイルは半端な中身にならない・今の形の中継はどれも、置き場が PATH にどの書き方で在っても、自分を呼ばずに
本物のプログラムに届く。フックが終わりまで走った後は、宣言されたプログラムの中継が全部そろい、打った 1 行は本物に 1 度だけ届く。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import typing
from unittest import mock

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

import test_launch_auth as cases   # 本体の hooks/ を import の道に入れるのも、このモジュール

import kit
import launch_auth
import own
import shims
from vendor import claude_auth

if typing.TYPE_CHECKING:
    from collections.abc import Callable

    Work = Callable[[], object]

PROGRAMS = {"bun": cases.LAUNCH, "node": "run.js"}   # 起動するプログラム → それを宣言するツールの起動スクリプト
PICK = st.integers(0, 99)   # 会話のうち何番目か（余りで選ぶ）
WRITES = st.integers(0, 6)   # 途中で止まるか割り込まれるまでに済む、ファイルへの書き込みの数（中継 2 本の書き込みは 6 回ほど）
SPELLED = st.sampled_from(["data", "link"])   # CLAUDE_PLUGIN_DATA の書き方（本物のパスか、symlink 越しか）
PROGRAM = st.sampled_from(sorted(PROGRAMS))

# 置き場をパスの字で比べた、2026-12-15 より前の形の中継。PATH に別の書き方の置き場が残ると、自分を呼び続ける
OLD_FORM = """#!/usr/bin/env bash
bin={bin}
src={source}
path= rest=$PATH:
while [ -n "$rest" ]; do
  p=${{rest%%:*}} rest=${{rest#*:}}
  [ -z "$p" ] || [ "$p" = "$bin" ] || path=${{path:+$path:}}$p
done
export PATH=$path
if [ -f "${{1-}}" ]; then exec bash {runner} "$src" run {program} "$@"; fi
exec {program} "$@"
"""


class Talk(typing.NamedTuple):
    """会話 1 つ。"""

    sid: str
    env: dict[str, str]
    version: int   # 読み込んでいるプラグインの版


class Meddled:
    """中の処理（with の中）が、ファイルに書く所を writes 回済ませた次の書き込みで、1 度だけ event を呼ぶ。字を書く所では、半分まで書いた所で
    呼ぶ。"""

    def __init__(self, writes: int, event: Work) -> None:
        self.left, self.event = writes, event
        self.real = os.replace, os.unlink, pathlib.Path.write_text

    def __enter__(self) -> None:
        self.patches = contextlib.ExitStack()
        self.patches.enter_context(mock.patch.object(os, "replace", self.replace))
        self.patches.enter_context(mock.patch.object(os, "unlink", self.unlink))
        self.patches.enter_context(mock.patch.object(pathlib.Path, "write_text", lambda path, text, **kw: self.write_text(path, text, **kw)))

    def __exit__(self, *_: object) -> None:
        self.patches.close()

    def due(self) -> bool:
        self.left -= 1
        return self.left == -1

    def replace(self, old: pathlib.Path, new: pathlib.Path) -> None:
        if self.due():
            self.event()
        self.real[0](old, new)

    def unlink(self, path: pathlib.Path) -> None:
        if self.due():
            self.event()
        self.real[1](path)

    def write_text(self, path: pathlib.Path, text: str, encoding: str, newline: str) -> int:
        if self.due():
            self.real[2](path, text[:len(text) // 2], encoding=encoding, newline=newline)
            self.event()
        return self.real[2](path, text, encoding=encoding, newline=newline)


def in_child(work: Work) -> None:
    """work を別のプロセスで終わりまで動かす。work の例外は、この試験の誤りにする。"""
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            work()
            code = 0
        finally:
            os._exit(code)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0, "別のプロセスの処理が例外で終わった"


class ShimMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.base = pathlib.Path(os.path.realpath(tempfile.mkdtemp(prefix="launch-auth-shims-")))
        (self.base / "data").mkdir()
        (self.base / "link").symlink_to(self.base / "data", target_is_directory=True)
        for program in PROGRAMS:   # 本物のプログラム: 認証が届いたかと、受けた PATH を出す
            cases.write(self.base / "real" / program, '#!/bin/sh\nprintf "%s|%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN:+token}" "$PATH"\n').chmod(0o755)
        cases.write(self.base / "helper", "#!/bin/sh\necho %s\n" % cases.TOKEN).chmod(0o755)
        self.tools = {program: cases.tool(self.base / f"{program}-tool", {"metadata": {"launchers": [{"program": program, "script": script}]}})
                      for program, script in PROGRAMS.items()}
        cases.write(self.tools["node"] / PROGRAMS["node"])
        self.installed = {"bun"}
        self.versions: set[int] = set()   # 置き場に在る版
        self.version = 0   # 入っている版
        self.talks: list[Talk] = []
        self.started = 0
        self.old_forms: set[str] = set()   # 前の版の会話が残した、前の形の中継の中身

    def teardown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    @initialize()
    def install(self) -> None:
        self.write_installed()
        self.update(keep_old=False)

    def write_installed(self) -> None:
        plugins = {program: [{"installPath": str(self.tools[program])}] for program in sorted(self.installed)}
        cases.write(self.base / "cfg" / "plugins" / "installed_plugins.json", json.dumps({"plugins": plugins}))

    # ---- フックを、入っている版のコードとして走らせる ----

    def hooks_of(self, version: int) -> pathlib.Path:
        return self.base / "plugin" / str(version) / "hooks"

    def shim_text(self, version: int, program: str) -> str:
        """版 version が書く、program の中継の中身。"""
        runner, source = (shlex.quote(str(self.hooks_of(version) / name)) for name in ("run-python.sh", "launch_auth.py"))
        return shims.SHIM.format(program=program, runner=runner, source=source)

    def session(self, talk: Talk) -> None:
        """会話の開始のフック。"""
        with mock.patch.object(shims, "HERE", self.hooks_of(talk.version)):
            launch_auth.session(talk.env, {"session_id": talk.sid})

    def check(self, talk: Talk) -> None:
        """打つ前のフック。"""
        with mock.patch.object(shims, "HERE", self.hooks_of(talk.version)):
            launch_auth.check(talk.env, {"session_id": talk.sid, "tool_input": {"command": "ls"}})

    def new_talk(self, spelled: str) -> Talk:
        self.started += 1
        env_file = cases.write(self.base / "env" / f"{self.started}.sh")
        env = {k: v for k, v in os.environ.items() if k not in claude_auth.INHERITED}
        env.update(HOME=str(self.base / "home"), CLAUDE_CONFIG_DIR=str(self.base / "cfg"), CLAUDE_ENV_FILE=str(env_file),
                   CLAUDE_PLUGIN_DATA=str(self.base / spelled), CLAUDE_TOKEN_HELPER=str(self.base / "helper"),
                   PATH="%s:%s" % (self.base / "real", os.environ.get("PATH", "")))
        return Talk(f"s{self.started}", env, self.version)

    def talking(self, pick: int) -> Talk:
        """会話のうち 1 つ。読み込んでいる版が消えていれば、フックが走らないので、/reload-plugins で今の版を読み込んでから使う。"""
        n = pick % len(self.talks)
        if self.talks[n].version not in self.versions:
            self.talks[n] = self.talks[n]._replace(version=self.version)
        return self.talks[n]

    # ---- 中継の置き場 ----

    def bin(self, spelled: str = "data") -> pathlib.Path:
        return self.base / spelled / own.BIN

    def placed(self) -> dict[str, str]:
        """置き場に在る中継の {名前: 中身}（置き換える前の書きかけ〔. で始まる物〕は、名前で打てないので数えない）。"""
        return {p.name: p.read_text(encoding="utf-8") for p in sorted(self.bin().glob("*")) if not p.name.startswith(".")}

    def current(self, text: str, program: str, versions: set[int]) -> bool:
        return any(text == self.shim_text(v, program) for v in versions)

    def usable(self) -> dict[str, str]:
        """置き場の中継のうち、在る版を指す今の形の物。"""
        return {name: text for name, text in self.placed().items() if self.current(text, name, self.versions)}

    def kept_as_they_were(self, before: dict[str, str]) -> None:
        """打つ前のフックは、終わりまで走っても途中で止まっても、使える中継（before）に触らない。"""
        after = self.placed()
        for name, text in before.items():
            assert after.get(name) == text, f"使える {name} の中継を書き直したか消した: {after.get(name)}"

    def all_declared_are_placed(self) -> None:
        """フックが終わりまで走った後の形: 宣言されたプログラムの中継が、どれも在る版を指す今の形で在る。"""
        placed = self.placed()
        for program in self.installed:
            assert self.current(placed.get(program, ""), program, self.versions), f"{program} の中継が無いか、使えない: {placed.get(program)}"

    def run(self, env: dict[str, str], line: str) -> tuple[str, bool, str]:
        """bash で 1 行を打つ。本物のプログラムに届いた (認証が在れば token の字, PATH に中継の置き場が残っているか, 標準エラー)。"""
        try:
            p = subprocess.run(["bash", "-c", line], env=env, cwd=self.base, capture_output=True, text=True, encoding="utf-8", timeout=30)   # 自分を呼び続けた中継を止める
        except subprocess.TimeoutExpired:
            raise AssertionError(f"本物のプログラムに届かない（中継が自分を呼び続けた）: {line}") from None
        assert p.returncode == 0, p.stderr
        reached = p.stdout.splitlines()
        assert len(reached) == 1, reached
        token, path = reached[0].split("|", 1)
        return token, os.path.realpath(self.bin()) in [os.path.realpath(e) for e in path.split(":") if e], p.stderr

    # ---- 操作 ----

    @rule(spelled=SPELLED)
    def start(self, spelled: str) -> None:
        """会話を始める。"""
        talk = self.new_talk(spelled)
        self.session(talk)
        self.talks.append(talk)
        self.all_declared_are_placed()

    @precondition(lambda self: self.talks)
    @rule(pick=PICK, program=PROGRAM, launcher=st.booleans())
    def type_a_line(self, pick: int, program: str, launcher: bool) -> None:
        """会話が 1 行を打つ: 打つ前のフックが走り、会話の PATH で <プログラム> <起動スクリプト> か <プログラム> --version を起動する。"""
        talk, before = self.talking(pick), self.usable()
        self.check(talk)
        self.all_declared_are_placed()
        self.kept_as_they_were(before)
        argument = shlex.quote(str(self.tools[program] / PROGRAMS[program])) if launcher else "--version"
        token, left, err = self.run(talk.env, f'. "$CLAUDE_ENV_FILE"; {program} {argument}')
        shimmed = program in self.placed()   # 中継の無いプログラムは、本物が直に動く（PATH はほかの中継のために置き場を持ったまま）
        assert left != shimmed, "中継が、置き場を PATH から抜かずに本物へ渡した"
        assert (token, err.count("認証の段")) == (("token", 1) if launcher and shimmed else ("", 0)), err

    @rule(keep_old=st.booleans())
    def update(self, keep_old: bool) -> None:
        """プラグインを更新する。古い版は、使っている会話のために残ることも、消えることも在る。"""
        self.version += 1
        hooks = self.hooks_of(self.version)
        hooks.parent.mkdir(parents=True)
        hooks.symlink_to(cases.HOOKS, target_is_directory=True)
        if not keep_old:
            for old in self.versions:
                self.hooks_of(old).unlink()
            self.versions.clear()
        self.versions.add(self.version)

    @rule()
    def toggle_the_second_tool(self) -> None:
        """2 つ目のツールを入れる・外す。"""
        self.installed ^= {"node"}
        self.write_installed()

    @precondition(lambda self: self.talks)
    @rule(program=PROGRAM, spelled=SPELLED)
    def an_old_version_leaves_its_form(self, program: str, spelled: str) -> None:
        """2026-12-15 より前の版の会話が、その版の形の中継を置いた。"""
        runner, source = (shlex.quote(str(self.hooks_of(self.version) / name)) for name in ("run-python.sh", "launch_auth.py"))
        text = OLD_FORM.format(bin=shlex.quote(str(self.bin(spelled))), program=program, runner=runner, source=source)
        kit.replace(self.bin() / program, text, 0o755)
        self.old_forms.add(text)

    @rule(spelled=SPELLED, writes=WRITES)
    def die_starting(self, spelled: str, writes: int) -> None:
        """会話の開始のフックが、中継を書く途中で止まる。"""
        talk, before = self.new_talk(spelled), self.usable()
        self.die(writes, lambda: self.session(talk))
        lost = {name for name in before if name in self.installed} - set(self.usable())
        assert not lost, f"使えた中継 {lost} が、途中で止まったフックで使えなくなった"

    @precondition(lambda self: self.talks)
    @rule(pick=PICK, writes=WRITES)
    def die_checking(self, pick: int, writes: int) -> None:
        """打つ前のフックが、中継を直す途中で止まる。"""
        talk, before = self.talking(pick), self.usable()
        self.die(writes, lambda: self.check(talk))
        self.kept_as_they_were(before)

    def die(self, writes: int, hook: Work) -> None:
        def work() -> None:
            with Meddled(writes, lambda: os._exit(0)):   # 後始末もさせずに終わらせる
                hook()
        in_child(work)

    @precondition(lambda self: self.talks)
    @rule(pick=PICK, spelled=SPELLED, writes=WRITES, first=st.booleans())
    def overlap(self, pick: int, spelled: str, writes: int, first: bool) -> None:
        """会話の開始のフックと、別の会話の打つ前のフックが、同時に中継を書く。first なら、開始の途中に打つ前のフックが割り込む。"""
        new, old = self.new_talk(spelled), self.talking(pick)
        works: list[Work] = [lambda: self.session(new), lambda: self.check(old)]
        outer, inner = works if first else works[::-1]
        done: list[bool] = []

        def cut_in() -> None:
            in_child(inner)
            done.append(True)
        with Meddled(writes, cut_in):
            outer()
        if not done:   # 書き込みが足りず、割り込む所が無かった
            inner()
        self.talks.append(new)
        self.all_declared_are_placed()

    # ---- いつも成り立つ条件 ----

    @invariant()
    def every_shim_is_whole(self) -> None:
        for name, text in self.placed().items():
            whole = text in self.old_forms or self.current(text, name, set(range(1, self.version + 1)))
            assert whole, f"{name} の中継が半端な中身: {text}"
            assert os.access(self.bin() / name, os.X_OK), name

    @invariant()
    def no_shim_calls_itself(self) -> None:
        """前の形（打つ前のフックが直す物）を除いて、どの中継も、置き場が PATH に 2 つの書き方で並んでいても、本物に届く。"""
        for name, text in self.placed().items():
            if text not in self.old_forms:
                path = ":".join([str(self.bin("link")), str(self.bin()) + "/", str(self.base / "real"), os.environ.get("PATH", "")])
                assert not self.run({"PATH": path}, f"{name} --version")[1], f"{name} の中継が、置き場を PATH から抜かずに本物へ渡した"


def quiet() -> contextlib.redirect_stderr[io.StringIO]:
    """フックが標準エラーに出す知らせを、試験の出力に混ぜない。"""
    return contextlib.redirect_stderr(io.StringIO())
