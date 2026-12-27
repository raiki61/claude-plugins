"""gates のフックが起動する読み手（claude -p）と gh の代役。gate_hook.py の Desk が、フックの環境の COLDREAD_READER_CMD と
COLDREAD_GH_CMD に入れる。置き場は環境変数 STUB_DIR。

- reader: 標準入力に届いた依頼文と本文を prompt-<番号> に写し、答え reply を標準出力に出して、終わりの値 exit で終わる
- gh <引数>: gh.json の表から、空白でつないだ引数の答えを出す。答えが {"here": <名前>} なら、gh が走った場所のそのファイルの中身を出す
  （本物の gh も、走る場所で repo を決める）。表に無い呼び方と、その場所に無いファイルは 1 で終わる

依頼文は標準入力のバイトのまま写す（届いた字がフックの外でどう書かれたかと同じかを見る試験が在る）。
"""
import io
import json
import os
import pathlib
import sys

DESK = pathlib.Path(os.environ["STUB_DIR"])


def reader() -> int:
    got = sys.stdin.buffer.read()
    (DESK / ("prompt-%d" % len(list(DESK.glob("prompt-*"))))).write_bytes(got)
    sys.stdout.buffer.write((DESK / "reply").read_bytes())
    return int((DESK / "exit").read_text(encoding="ascii"))


def gh(args: list[str]) -> int:
    answer = json.loads((DESK / "gh.json").read_text(encoding="utf-8")).get(" ".join(args))
    if isinstance(answer, dict):
        here = pathlib.Path(answer["here"])
        answer = here.read_text(encoding="utf-8") if here.is_file() else None
    if answer is None:
        print("代役の gh に答えが無い: %s" % " ".join(args), file=sys.stderr)
        return 1
    sys.stdout.buffer.write(answer.encode("utf-8"))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(reader() if sys.argv[1] == "reader" else gh(sys.argv[2:]))
