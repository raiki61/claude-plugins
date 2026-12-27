#!/usr/bin/env python3
"""毎回走る入口（フックなど）が起動で読む、自前のモジュールの数を、書いた数と比べる。違えば、減っていても赤。

線は <プラグイン>/import-lines.toml に書く（git が追うか、まだ add していない物の全部を回す。ファイルを置けば回り始める）:

    [[entry]]
    name = "Bash の前（投稿でないコマンド）"
    run = ["hooks/coldread-gate.py"]      # Python に渡す引数。今のフォルダは <プラグイン>。["-c", "import x"] も書ける
    stdin = '{"tool_name": "Bash"}'        # 標準入力（省けば空）
    modules = 11                           # 読む自前のモジュールの数

1 つずつ起動し、Python の `-X importtime`（https://docs.python.org/3/using/cmdline.html#cmdoption-X ）が出す読み込みの一覧から、
プラグインの中に在るモジュールを数える。関数の中の import も、その起動で通れば数える。時間でなく数に線を置くのは、CI の機械は時間が揺れるため。
標準ライブラリは数えない（Python の版で数が変わる）。
減った数も赤にするのは、途中で落ちた・設定で早く返った・一覧を読み違えたために少なく数えた物を、緑にしないため（フックには、落ちても 0 で
終わる物が在り、終わりの値だけでは見分けられない）。本当に減らしたときは、数を書き直して同じ commit に入れる。
設定の置き場（CLAUDE_CONFIG_DIR）は空の一時のフォルダにする。入口が書く記録はそこに落ち、本物の設定に触らない。

既製品を使わない訳（2026-12-28 に調べた）: importcost（https://pypi.org/project/importcost/ ）は数の上限を持つが、標準ライブラリも合わせて数え、
標準入力を渡す口の説明が無い。importguardpy は変更の前後の差を見る物で、数の線を持たない。import-linter と Tach は import の文だけを見るので、
関数の中へ遅らせた import も同じに数える。

回すのは 2 か所: 軽い検査（scripts/light-check.sh）と、main に入った後の CI（tests/py/test_repo_code.py）。
引数はリポジトリのルート（無ければこのファイルの 1 つ上）。終わりの値: 0 は緑、1 は赤。
"""
import dataclasses
import os
import pathlib
import subprocess
import sys
import tempfile
import tomllib

from repofiles import listed

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

MARK = "import time:"   # -X importtime の行の頭


@dataclasses.dataclass(frozen=True)
class Entry:
    """線を置いた入口 1 つ。"""
    name: str
    run: list[str]
    modules: int
    stdin: str = ""


def entries(path: pathlib.Path) -> list[Entry]:
    """import-lines.toml の入口の並び。1 つも無ければ、線が黙って消えたと見て例外にする。"""
    rows = [Entry(**row) for row in tomllib.loads(path.read_text(encoding="utf-8")).get("entry", [])]
    if not rows:
        raise ValueError("%s に [[entry]] が 1 つも無い" % path)
    return rows


def own_modules(plugin: pathlib.Path, names: list[str]) -> list[str]:
    """読んだモジュールの名前 names のうち、プラグインのフォルダの中に在る物。"""
    files = {"/" + file for file in listed(plugin, (".py",), untracked=True)}
    ends = {name: ("/%s.py" % name.replace(".", "/"), "/%s/__init__.py" % name.replace(".", "/")) for name in names}
    return [name for name, end in ends.items() if any(file.endswith(end) for file in files)]


def loaded(plugin: pathlib.Path, entry: Entry) -> list[str]:
    """入口を 1 回起動し、読んだモジュールの名前を返す。0 でない値で終われば例外。"""
    with tempfile.TemporaryDirectory(prefix="import-lines-") as config:
        got = subprocess.run([sys.executable, "-X", "importtime", *entry.run], cwd=plugin, input=entry.stdin, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=60, env={**os.environ, "CLAUDE_CONFIG_DIR": config})
    lines = got.stderr.splitlines()
    if got.returncode:
        said = "\n".join(line for line in lines if not line.startswith(MARK))[-800:]
        raise RuntimeError("起動した物が %d で終わった\n%s" % (got.returncode, said))
    return [line.rsplit("|", 1)[-1].strip() for line in lines if line.startswith(MARK)]


def check(plugin: pathlib.Path, entry: Entry) -> str | None:
    """数が違うか、数えられなかった訳。書いたとおりなら None。"""
    try:
        own = own_modules(plugin, loaded(plugin, entry))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return "数えられない: %s" % exc
    if len(own) == entry.modules:
        return None
    todo = ("その回に要らない物は、使う関数の中で import する。要る物が増えたなら、modules を上げて訳を隣に書く" if len(own) > entry.modules else
            "減らしたなら modules を書き直す。減らした覚えが無ければ、途中で落ちたか早く返った")
    return "自前のモジュールを %d 本読んだ（線は %d 本）。%s。読んだ物: %s" % (len(own), entry.modules, todo, "、".join(own) or "無し")


def main(root: pathlib.Path) -> int:
    bad = seen = 0
    for file in listed(root, ("import-lines.toml",), untracked=True):
        path = root / file
        for entry in entries(path):
            seen += 1
            why = check(path.parent, entry)
            if why:
                bad += 1
                print("import-lines: %s の「%s」: %s" % (file, entry.name, why))
    print("import-lines: 入口 %d つのうち %d つが赤" % (seen, bad))
    return 1 if bad or not seen else 0


if __name__ == "__main__":
    sys.exit(main(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).parent.parent).resolve()))
