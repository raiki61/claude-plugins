"""投稿の初見読みのゲートが、走っている版と入っている版（plugins/installed_plugins.json の行）のずれを知らせるか。

フックの置き場は会話の開始で決まり、長く開いた会話はプラグインの更新の後も古い版で検査し続ける。知らせるのは、今の場に効く行の場所が、走って
いる写しと違うときだけ。
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
from gate_hook import HOOKS, POST, STUCK, Desk, fill

# 行の並びの後に走らせて、(版のずれの注記, 止めたときの systemMessage〔持ち主の画面に出るフィールド〕) を出す
TOLD = """import contextlib, importlib.util, io, json, sys
spec = importlib.util.spec_from_file_location("g", sys.argv[1])
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
out = io.StringIO()
with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
    g.deny("x")
print(json.dumps([g.VERSION_NOTE, json.loads(out.getvalue()).get("systemMessage")]))
"""
QUIET = ("", None)
Listed = tuple[pathlib.Path, str | None, pathlib.Path | None]   # 入っている物の一覧の 1 行: (置き場, scope, projectPath)
OLD = "入っている版は 0.2.0"


class Installed:
    """プラグインの置き場。0.1.0 は走っている写し、0.2.0 は別の版、0.10.0 は本体の無い（入りかけの）場所。会話は here の中に居る"""

    def __init__(self, home: pathlib.Path) -> None:
        self.home, self.plugins = home, home / "plugins"
        cache = self.plugins / "cache" / "raiki61" / "gates"
        self.running, self.newer, self.half = cache / "0.1.0", cache / "0.2.0", cache / "0.10.0"
        shutil.copytree(HOOKS, self.running / "hooks", ignore=shutil.ignore_patterns("__pycache__"))
        (self.running / ".claude-plugin").mkdir()
        (self.running / ".claude-plugin" / "plugin.json").write_text('{"name":"gates","version":"0.1.0"}', encoding="utf-8")
        for folder in (self.newer, self.half):
            (folder / "hooks").mkdir(parents=True)
        (self.newer / "hooks" / "coldread-gate.py").write_text("", encoding="utf-8")
        self.here, self.other = home / "proj", home / "other"
        for folder in (self.here / "sub", self.here / ".git", self.other):
            folder.mkdir(parents=True)
        self.gate = self.running / "hooks" / "coldread-gate.py"

    def lists(self, *rows: Listed) -> None:
        """入っている物の一覧を書く。行は (置き場, scope, projectPath)"""
        listed = [{"installPath": str(path), "version": path.name, "scope": scope, **({"projectPath": str(project)} if project else {})}
                  for path, scope, project in rows]
        text = json.dumps({"version": 2, "plugins": {"gates@raiki61": listed}})
        (self.plugins / "installed_plugins.json").write_text(text, encoding="utf-8")

    def told(self, *rows: Listed, cwd: pathlib.Path | None = None, gate: pathlib.Path | None = None, project: pathlib.Path | None = None) -> tuple[str, str | None]:
        """rows が入っているときの、(注記, 持ち主の画面に出る字)"""
        self.lists(*rows)
        env = {name: value for name, value in os.environ.items() if name != "CLAUDE_PROJECT_DIR"}
        if project:
            env["CLAUDE_PROJECT_DIR"] = str(project)
        got = subprocess.run([sys.executable, "-c", TOLD, str(gate or self.gate)], capture_output=True, encoding="utf-8",
                             cwd=cwd or self.here / "sub", env=env)
        assert got.returncode == 0, got.stderr
        note, screen = json.loads(got.stdout)
        return note, screen


@pytest.fixture
def installed(tmp_path: pathlib.Path) -> Installed:
    return Installed(tmp_path)


def test_a_newer_installed_version_is_told_with_the_result(desk: Desk, installed: Installed) -> None:
    """入っている版(installed_plugins.json の installPath)が違えば検査結果にその旨が載る"""
    installed.lists((installed.newer, "user", None))
    shown = desk.post(fill(POST), STUCK, gate=installed.gate)
    assert OLD in shown.out["systemMessage"], shown


def test_the_note_goes_to_the_owners_screen(installed: Installed) -> None:
    """入っている版は installPath で決め、消す印の付いた場所・本体の無い場所・自分自身・開発 checkout では注記を出さず、注記は持ち主の画面にも出す"""
    note, screen = installed.told((installed.newer, "user", None))
    assert OLD in note and screen == note


def test_no_note_when_there_is_nothing_newer_to_run(installed: Installed) -> None:
    assert installed.told((installed.running, "user", None)) == QUIET, "自分が入っている版なのに注記を出した"
    assert installed.told((installed.half, "user", None)) == QUIET, "本体の無い場所（入りかけ）を入っている版に数えた"
    assert installed.told((installed.newer, "user", None), gate=HOOKS / "coldread-gate.py") == QUIET, "開発 checkout で注記を出した"
    (installed.newer / ".orphaned_at").write_text("1", encoding="utf-8")
    assert installed.told((installed.newer, "user", None)) == QUIET, "消す印の付いた場所を入っている版に数えた"


def test_the_row_nearest_to_the_talk_wins(installed: Installed) -> None:
    running, newer, here, other = installed.running, installed.newer, installed.here, installed.other
    assert installed.told((newer, "project", other), (running, "user", None)) == QUIET, "別のプロジェクトにだけ入れた版を数えた"
    assert OLD in installed.told((running, "user", None), (newer, "project", here))[0], "今の場の project の行が効いていない"
    assert installed.told((newer, "user", None), (running, "project", here)) == QUIET, "user の行を project の行より先に取った"
    assert OLD in installed.told((running, "project", here), (newer, "local", here))[0], "local の行が project の行より先に効いていない"
    assert installed.told((newer, None, None)) == QUIET, "scope の無い行を数えた"


def test_a_removed_near_row_does_not_fall_back_to_a_wide_one(installed: Installed) -> None:
    (installed.half / ".orphaned_at").write_text("1", encoding="utf-8")
    assert installed.told((installed.newer, "user", None), (installed.half, "project", installed.here)) == QUIET


def test_the_project_of_the_talk_may_be_elsewhere(installed: Installed) -> None:
    """作業フォルダがプロジェクトの外でも、CLAUDE_PROJECT_DIR の行が効く"""
    rows = ((installed.running, "user", None), (installed.newer, "project", installed.other))
    assert OLD in installed.told(*rows, project=installed.other)[0]


def test_a_linked_worktree_uses_the_row_of_its_main_clone(installed: Installed) -> None:
    main, tree = installed.home / "main", installed.home / "wt"
    record = main / ".git" / "worktrees" / "wt"
    record.mkdir(parents=True)
    (record / "commondir").write_text("../..\n", encoding="utf-8")
    tree.mkdir()
    (tree / ".git").write_text("gitdir: %s\n" % record, encoding="utf-8")
    assert OLD in installed.told((installed.running, "user", None), (installed.newer, "project", main), cwd=tree)[0]
