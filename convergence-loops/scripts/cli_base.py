#!/usr/bin/env python3
"""手順書が起動する Python の台本が共有する下回り（ライブラリの元）。記録・レビューの言葉と、終了の値の約束を持たない。

使う側は `__all__` の名前だけを使う。隣のほかのモジュールを import しない。

**使えない入力は `InputError` を上げるだけで、ここでは終わらない。** 終わり方（終了の値・標準エラーの前置き）は台本ごとの契約なので、
契約を持つ起動の口が 1 か所で受けて決める（記録の検証器は record_common.fail、注釈の測りは comment_ratio.py、名前の照合は dep-names.py）。

**1 つの関数だけが使う重い標準ライブラリ（subprocess・json・tempfile・traceback）は、その関数の中で import する。** 頂で読むと、git を呼ばない
検証器も落ちなかった回も、起動のたびに全部を読む（2026-12-28 に測ると、頂で読む形は起動の時間の 4 割だった）。
"""
import io
import os
import sys
import types
from collections.abc import Callable, Sequence

__all__ = ["InputError", "git_text", "print_list", "read_json", "save_traceback", "utf8_output"]

# 認証待ちで固まる git 操作（credential helper のプロンプト等）で無制限に待たない——待ち続けると、呼んだ手順の段が進まないまま止まる
_GIT_TIMEOUT_SEC = 120


class InputError(Exception):
    """使えない入力（読めないファイル・失敗した git など）。文は、そのまま標準エラーに出せる訳"""


def utf8_output() -> None:
    """標準出力と標準エラーを UTF-8 に固定する。起動の口が import の直後（例外境界より前）に 1 回呼ぶ。

    Windows の既定コンソールは cp932 等で、本文の記号（—）を encode できずに落ちる。落ちると終了の値が 1 になり、
    記録の検証器では「阻害要因あり」と区別が付かないため、収束を永久に宣言できなくなる。

    **try で包む。** ここは例外境界より前（インポート時）に走る。型の確かめは `reconfigure` を持たないストリーム（差し替えられた物・None）を
    外すだけなので、detach 済み・クローズ済みのストリームでは `reconfigure` が例外を投げ、未捕捉のまま終了の値 1 になる
    ——塞ごうとしている当の状態を、塞ぐ処理自体が作る。出力の文字化けは致命ではないので、失敗したら黙って諦める。
    以前は 4 本が同じ try/except を 1 つずつ写していた（2026-10-26、タスク 0ed9d5 で寄せた）。
    """
    for stream in (sys.stdout, sys.stderr):
        if not isinstance(stream, io.TextIOWrapper):
            continue
        try:
            stream.reconfigure(encoding="utf-8")
        except (ValueError, OSError):  # noqa: S110
            pass   # 出力の文字化けは致命でないので諦める（1 で落とすより良い）


def git_text(*args: str) -> str:
    """git の標準出力。**失敗を握り潰さない**——空を返すと、読めなかったファイルが「何も無かった」として呼ぶ側の数に混じる。

    text=True は locale のエンコーディングで読むため、Windows（cp932）では日本語を含む diff を読んだ時点で UnicodeDecodeError になり、
    reader thread の中で落ちて returncode の検査より前に stdout が None になる。リポジトリの中身は UTF-8 と決めて読む
    （不正なバイトはパス名を壊さない surrogateescape で通す）。"""
    import subprocess
    command = f"git {' '.join(args)}"
    try:
        p = subprocess.run(["git", *args], capture_output=True, encoding="utf-8", errors="surrogateescape",
                           timeout=_GIT_TIMEOUT_SEC)
    except subprocess.TimeoutExpired as e:
        raise InputError(f"{command} が {_GIT_TIMEOUT_SEC} 秒で応答しない") from e
    if p.returncode != 0:
        raise InputError(f"{command} が失敗: {p.stderr.strip()}")
    return p.stdout


def read_json(path: str) -> object:
    """UTF-8 の JSON のファイルの中身。形は分からないので object で返し、読む側が確かめてから使う。開けない・JSON でない・UTF-8 でないを、別の訳の InputError にする"""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            loaded: object = json.load(f)
            return loaded
    except OSError as e:
        raise InputError(f"{path}: 開けない（{e.strerror}）") from e
    except json.JSONDecodeError as e:
        raise InputError(f"{path}: JSON として読めない（{e}）") from e
    except UnicodeDecodeError as e:
        raise InputError(f"{path}: UTF-8 として読めない（{e}）") from e


def print_list(header: str, lines: Sequence[str], item: Callable[[str], str] = lambda s: f"  - {s}",
               limit: int | None = None, rest: str = "") -> None:
    """見出しと項目の行。項目が無ければ何も出さない。

    `limit` を渡すと先頭の `limit` 件だけを出し、切った件数と残りの在り処 `rest` を最後の項目に書く
    （docs/standards/agent-output.md の決まり 2。項目の切れ目で切り、黙って切らない）"""
    if not lines:
        return
    print(header)
    shown = lines if limit is None else lines[:limit]
    for line in shown:
        print(item(line))
    if len(lines) > len(shown):
        print(item(f"ほか {len(lines) - len(shown)} 件（{rest}）"))


def save_traceback() -> str:
    """処理中の例外の traceback を一時ファイルに書き、在り処を言う句を返す。書けなければ例外の場所だけを言う。except の中で呼ぶ。

    **ここから例外を出さない**——例外の口の中で上がると、呼んだ側の終了の値の約束が 1 に化けるので、何が起きても握る（孤立サロゲートが
    traceback に載っても書けるよう errors="replace"）。ファイルは消さない（人に知らせるときに添える物なので、OS の一時の置き場の掃除に任せる）"""
    tb = sys.exc_info()[2]   # 元の例外の場所（下の except の中では、書けなかった側の例外に替わる）
    try:
        import tempfile
        import traceback
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="replace", delete=False, suffix=".txt",
                                         prefix=os.path.basename(sys.argv[0] or "record") + "-traceback-") as f:
            f.write(traceback.format_exc())
        return f"traceback は {f.name} に書いた"
    except Exception:
        return f"traceback はファイルに書けなかった{_raised_at(tb)}"


def _raised_at(tb: types.TracebackType | None) -> str:
    """traceback の一番内側の場所を言う句。取れなければ空（save_traceback の一部で、同じく例外を出さない）"""
    try:
        import traceback
        frames = traceback.extract_tb(tb)
        return f"（例外の場所: {frames[-1].filename}:{frames[-1].lineno}）" if frames else ""
    except Exception:
        return ""
