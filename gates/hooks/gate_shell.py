"""searchgate・waitgate・destgate の殻が共有する部品: 標準入出力を UTF-8 にする・隣の coldread-gate.py を読み込む口・
止めた記録を書いて拒む口・検査に失敗したら拒む包み。

前は 3 本がそれぞれ同じ物を書いていた。止めた記録の置き場のフォルダは coldread の log_line が作る。
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import time
import traceback
import types
from collections.abc import Callable
from typing import NoReturn

# 各殻は入力を読む前にこの部品を読み込むので、ここで直せば 3 本とも読む前に UTF-8 になる
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")

_coldread: types.ModuleType | None = None


def load_coldread() -> types.ModuleType:
    """止めた記録の置き場・記録の書き方・deny の出し方と解析部は coldread と同じ 1 本を使う。1 回のフックで 1 度だけ読む。"""
    global _coldread
    if _coldread is None:
        spec = importlib.util.spec_from_file_location(
            "coldread_gate", os.path.join(os.path.dirname(os.path.abspath(__file__)), "coldread-gate.py"))
        assert spec is not None and spec.loader is not None   # .py の場所から作るので、必ず在る
        cr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cr)
        _coldread = cr
    return _coldread


def refuse(cr: types.ModuleType, gate: str, entry: str, reason: str) -> NoReturn:
    """止めた記録（<設定の置き場>/<gate>/denies.log）に entry を 1 行書き、reason で拒む。"""
    cr.log_line(os.path.join(cr.CONFIG_DIR, gate, "denies.log"), entry)
    deny: Callable[[str], NoReturn] = cr.deny   # 答えを出して終える(sys.exit)
    deny(reason)


# ゲート自身が落ちた記録(traceback)の置き場。<設定の置き場>/coldread-gate/ の下(coldread の止めた記録と同じ所)
CRASH_LOG = "gate-errors.log"
CRASH_LOG_MAX = 1 << 20   # 超えたら .1 に替える(落ちるのは稀なので小さく持つ)


def keep_traceback() -> str | None:
    """今の例外の traceback を CRASH_LOG の末尾に足し、その場所を返す。書けなければ None(止めるのは続ける)。
    coldread-gate.py を読み込めずに落ちた場合も書けるよう、置き場は claude_auth だけで決める。"""
    try:
        from vendor import claude_auth   # 隣の vendor/ の共有の部品。読めなければ記録を諦めるだけにするため、ここで読む
        folder = os.path.join(claude_auth.config_dir(os.environ), "coldread-gate")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, CRASH_LOG)
        if os.path.exists(path) and os.path.getsize(path) > CRASH_LOG_MAX:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s\t%s\n%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), os.path.basename(sys.argv[0] or "-"),
                                        traceback.format_exc()))
        return path
    except Exception:
        return None


def next_step(where: str | None) -> str:
    """落ちたときの次の手の文(標準 docs/standards/agent-output.md の決まり 3)。where は traceback の置き場(書けなければ None)。"""
    return ("検査できないので止めた(落ちたまま通すと、検査なしで出る)。同じコマンドを 1 回だけ打ち直してよい。"
            "また同じ訳で止まるなら、打ち直しを重ねず、この訳と traceback の在り処を持ち主に 1 行で伝えて止まる。traceback は "
            + ("%s の末尾。" % where if where else "残せなかった(Claude Code の --debug の記録に、このフックの標準エラーが残る)。"))


def run(main: Callable[[], object], failed: Callable[[str], str], deny: Callable[[str], object] | None = None) -> None:
    """main を回し、検査できないもの(例外)を黙って通さず止める(coldread と同じ倒し方)。failed は訳(例外の文の頭 150 字)から
    拒む理由の文を作る。拒む理由には次の手(next_step)を足す。deny を渡せばそれで拒み、無ければ PreToolUse の deny の JSON を出す。"""
    try:
        main()
    except Exception as exc:
        where = keep_traceback()
        try:
            sys.stderr.write(traceback.format_exc())   # ファイルに書けなかったときの残り所(Claude Code の --debug の記録)
        except Exception:  # noqa: S110
            pass   # 標準エラーも書けなければ、出す先が残っていない
        reason = failed(str(exc)[:150]) + "\n" + next_step(where)
        try:
            (deny or _print_deny)(reason)
        except Exception:
            # 渡した deny 自体が落ちても(coldread-gate.py を読めないなど)、例外のまま終えると Claude Code は止めずに通すので、
            # 自前の deny で止める
            _print_deny(reason)


def _print_deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}, ensure_ascii=False))
