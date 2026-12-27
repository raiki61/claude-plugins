"""一時の部署の作業場を作り、その場所でフックの入口を同じ処理の中で 1 回走らせる: python3 dept_scene.py <入口のファイル名> <出来事> [引数...]

読む自前のモジュールの数の線（works-dispatch/import-lines.toml。scripts/import-lines.py が見る）が、部署の会話の口を測るのに使う。部署でない場所なら
標準入力の cwd に git でない場所を書けば済むが、部署は作業場の git の設定が要るため。この台本は自前のモジュールを何も読まない（読むと、入口が
読んだ数に混ざる）。部署はタスク a1 を受けて、まだ結果報告していない。出来事（SessionStart・UserPromptSubmit・Stop）はフックの入力の hook_event_name。
"""

import contextlib
import io
import json
import os
import pathlib
import runpy
import subprocess
import sys
import tempfile

DISPATCH = pathlib.Path(__file__).resolve().parent.parent
SHAPE = 'name = "co"\n[[roles]]\nname = "担当"\ninstructions = "x"\n[[skills]]\nname = "部"\nrole = "担当"\n'
SESSION = "s1"
ATTRS = {"role": "担当", "name": "部", "session": SESSION, "lifecycle": "ephemeral", "boss": "窓口", "ask": "a1"}


def git(cwd: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def department(folder: pathlib.Path) -> pathlib.Path:
    """folder に会社の形を持つ clone と、部署の属性を書いた作業場を作り、作業場を返す。"""
    source, place = folder / "co", folder / "dept"
    (source / ".claude").mkdir(parents=True)
    (source / ".claude" / "company.toml").write_text(SHAPE, encoding="utf-8")
    git(source, "init", "-q", "-b", "main")
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "x")
    git(source, "config", "extensions.worktreeConfig", "true")
    git(source, "worktree", "add", "-q", "-b", "dept", str(place))
    for name, value in ATTRS.items():
        git(place, "config", "--worktree", f"company.{name}", value)
    return place


def run(entry: str, event: str, args: list[str]) -> object:
    """入口を走らせ、終了の値を返す。会話の中から走らせても同じ答えになるよう、会話の環境変数を外し、裏の処理は無いと渡す。"""
    for name in [n for n in os.environ if n.startswith(("CLAUDE_CODE", "CLAUDE_JOB", "CLAUDE_ENV", "CLAUDE_PID", "GIT_", "WORKS_DISPATCH"))]:
        del os.environ[name]
    with tempfile.TemporaryDirectory(prefix="dept-scene-") as d:
        # 入口が残す控え（足した文・差し戻した数）を回をまたいで残さない。残ると、次の回に通る道と読む数が変わる
        os.environ["TMPDIR"] = tempfile.tempdir = d
        place = department(pathlib.Path(d))
        payload = {"cwd": str(place), "session_id": SESSION, "hook_event_name": event, "source": "resume", "prompt": "x", "background_tasks": []}
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.argv = [entry, *args]
        sys.path[0] = str(DISPATCH)
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                runpy.run_path(str(DISPATCH / entry), run_name="__main__")
            except SystemExit as e:
                return e.code
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1], sys.argv[2], sys.argv[3:]))   # type: ignore[arg-type]
