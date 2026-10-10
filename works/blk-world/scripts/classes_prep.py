# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""言い直す役の支度（lib/worldblk.classes_prep）。入口の控えから指示書を描き、{prompt, prompt_file} を 1 行出して 0。
前の回が拒まれていれば、その理由を指示書の頭に置く（同じ会話で出し直させる）。
入口の控えが無い・環境変数の欠け・思わぬ誤りは標準エラーに 1 行出して 2（rolekit.script_main）
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True   # 下の import が pack の中に __pycache__ を作らないように。必ず import より前
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import worldblk  # noqa: E402  （core を sys.path に足すのもここ）
import rolekit  # noqa: E402

INPUTS = ()   # 読む INPUTS_* は無い


def run(board, repo, env):
    return worldblk.classes_prep(worldblk.place(board))


if __name__ == "__main__":
    sys.exit(rolekit.script_main(run, INPUTS))
