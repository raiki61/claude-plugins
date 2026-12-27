#!/usr/bin/env python3
"""Claude Code のフックから、herdr のサイドバーへ「今なにをしているか」を 1 行で送る（任意）。

PR ごとの作業場がいくつも並ぶと、サイドバーの作業場の名前だけでは、どの会話が何をしているかが分からない。
herdr の端末のタイトルは会話の始めに一度だけ付く名前で、そのあと変わらないので、見分けには使えない。
作業中は動いているツール、ターンが終わったら直前に頼まれた内容を、herdr のペインの印（カスタムのトークン $act）として送る。

使い方: `python3 <このファイル> settings` が、Claude Code の設定（settings.json）に足す hooks の塊（UserPromptSubmit・PreToolUse・
Stop・Notification で、Python をフックと同じ決まり〔hooks/run-python.sh〕で選んでこのファイルを呼ぶ）を JSON で出す。herdr の設定の [ui.sidebar.agents.rows_by_agent] の claude の行に
$act を置く（skills/dispatch/references/setup.md）。引数なしで起動すると、フックとして標準入力の 1 回ぶんを処理する。
herdr の外で動く会話では何もしない。herdr への送信は待たずに手放し、ツールの呼び出しを待たせない。印を送るペインは、会話の id か
場所で herdr のペインから引く（pane_of）。
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import sys
import tempfile
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import herdr  # noqa: E402

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from collections.abc import Callable, Mapping
    from porttypes import Payload
    FindPane = Callable[[str | None, SessionId | None], PaneId | None]
    SendActivity = Callable[[PaneId, str, int], object]

# Windows の既定の標準入出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

TTL_MS = 3600000  # 送った印が消えるまで。会話が止まったまま 1 時間たてば、古い作業内容を出し続けない
INJECTED = re.compile(r"<(system-reminder|task-notification)>.*?</\1>", re.S)


def _flat(text: object, n: int) -> str:
    text = " ".join(str(text).split())
    return text[:n] + "…" if len(text) > n else text


_TARGET_KEY = {"Bash": "command", "Read": "file_path", "Edit": "file_path", "Write": "file_path", "NotebookEdit": "file_path",
               "Grep": "pattern", "Glob": "pattern", "WebFetch": "url", "WebSearch": "query", "Agent": "description",
               "Task": "description", "Skill": "skill"}


def _target(tool: str, inp: Mapping[str, typing.Any]) -> object:
    key = _TARGET_KEY.get(tool)
    if key is None:
        return ""
    value = inp.get(key, "")
    return os.path.basename(value) if key == "file_path" else value


def label(payload: Payload) -> str | None:
    """フックの入力から 1 行を作る。頼まれた内容（UserPromptSubmit）とツール（PreToolUse）のほかは None。

    頼まれた内容からは、機械が足した塊（system-reminder・task-notification）を落とす。人が打った文字ではないため。
    """
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        return _flat(INJECTED.sub("", payload.get("prompt") or ""), 30)
    if event == "PreToolUse":
        tool = payload.get("tool_name") or "?"
        inp: typing.Any = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}   # 中身はツールごとに違う
        target = _flat(_target(tool, inp), 22)
        return f"{tool} {target}" if target else tool
    return None


def confirmed_pane(cwd: str | None, sid: SessionId | None, env: Mapping[str, str] = os.environ) -> PaneId | None:
    """この会話の居るペインのうち、窓の前のプロセスにこの会話が居ると確かめた物（/clear の打ち先と同じ確かめ方。windows.talk_window。wake_hook は tomllib を読むので、下限 3.9 のこのフックからは引かない）。
    会話の印と場所だけで決めると、前に居た会話や別の部署の会話の窓に札を付けた（2026-10-17、割り振りの窓にほかの会話の作業内容が
    出た。c52730 の 5）。決まらなければ None。"""
    assert cwd is not None   # フックの入力は cwd を持つ
    import claudex   # noqa: E402  ここだけで使う（ツールのたびに読み込まない）
    import claudex_proc   # noqa: E402  ここだけで使う（ツールのたびに読み込まない）
    import windows   # noqa: E402
    return windows.talk_window(cwd, herdr, [claudex_proc.host()[0]], (claudex.job_of(env), claudex.attach_id(None, sid)))


def pane_of(payload: Payload, tmp: pathlib.Path, find: FindPane | None = None) -> PaneId | None:
    """この会話の居るペイン（confirmed_pane。windows.talk_window の決め方。環境変数 HERDR_PANE_ID は裏の会話では別のペインを指すことがあるので使わない）。
    決まったら会話の id ごとの控えに残す。ツールの呼び出し（PreToolUse）では控えだけを見て、決まっていなければ印を送らない（ツールの
    たびに herdr を待たせない）。ほかの時（頼まれた時・ターンの終わりなど）は毎回引き直して控えを書き直す（同じ会話の id が --resume や
    呼び戻しで別のペインに出ると、控えは前のペイン〔今はほかの会話の物かもしれない〕を指したままになる）。確かめられなければ控えを消す。"""
    sid = payload.get("session_id")
    memo = tmp / f"herdr-pane-{sid}" if sid else None
    if payload.get("hook_event_name") == "PreToolUse":
        try:
            kept = memo.read_text(encoding="utf-8").strip() if memo else ""
            return typing.cast("PaneId", kept) if kept else None
        except OSError:
            return None
    try:
        pane = find(payload.get("cwd"), sid) if find else confirmed_pane(payload.get("cwd"), sid)
    except herdr.Error:
        pane = None
    if memo:
        if pane:
            memo.write_text(pane, encoding="utf-8")
        else:
            try:
                memo.unlink()
            except OSError:  # noqa: S110 片付けの失敗で本処理を止めない
                pass
    return pane


def _payload(text: str) -> Payload | None:
    """フックの入力の字を表にした物。JSON の表でなければ None。"""
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    return typing.cast("Payload", payload) if isinstance(payload, dict) else None   # フックの入力の表


def _line_to_send(payload: Payload, ask: pathlib.Path) -> str | None:
    """このフックでペインに送る 1 行（無ければ空か None）。頼まれた内容は控え ask に書き、ターンの終わりは控えから戻す。"""
    event = payload.get("hook_event_name")
    line = label(payload)
    if event == "UserPromptSubmit" and line:
        ask.write_text(line, encoding="utf-8")
    elif event in ("Stop", "SubagentStop", "Notification"):
        try:
            line = ask.read_text(encoding="utf-8")
        except OSError:
            line = None
    return line


def handle(text: str, env: Mapping[str, str], send: SendActivity = herdr.report_activity, find: FindPane | None = None) -> None:
    """1 回のフックの入力を処理する。頼まれた内容はペインごとの控えに残し、ターンの終わり（Stop など）にそこへ戻す。"""
    if env.get("HERDR_ENV") != "1":
        return
    payload = _payload(text)
    if payload is None:
        return
    tmp = pathlib.Path(env.get("TMPDIR") or tempfile.gettempdir())   # Windows は TMPDIR がふつう無く、/tmp も無い（role_hook.seen_path と同じ）
    pane = pane_of(payload, tmp, find)
    if not pane:
        return
    line = _line_to_send(payload, tmp / f"herdr-ask-{pane.replace(':', '_')}")
    if line and line.strip():
        send(pane, line, TTL_MS)


EVENTS = ("UserPromptSubmit", "PreToolUse", "Stop", "Notification")


def settings(script: str) -> dict[str, object]:
    """settings.json に足す hooks の塊。PreToolUse は全部のツールに当てる（matcher は空）。"""
    # Python はフックと同じ決まりで選ぶ（hooks/run-python.sh。Windows の Store へ誘う代わりの物を飛ばす）。この台本は TOML を読まないので下限は 3.9
    entry = pathlib.Path(script).resolve()   # 台本と選ぶ台本を同じ形で書く（Windows で片方だけドライブ名が付かない）
    picker = entry.parent.parent / "hooks" / "run-python.sh"
    hook = [{"type": "command", "command": f"bash {shlex.quote(picker.as_posix())} --min 3.9 {shlex.quote(entry.as_posix())}"}]
    return {"hooks": {e: [{"matcher": "", "hooks": hook} if e == "PreToolUse" else {"hooks": hook}] for e in EVENTS}}


if __name__ == "__main__":
    if sys.argv[1:] == ["settings"]:
        print(json.dumps(settings(str(pathlib.Path(__file__).resolve())), ensure_ascii=False, indent=2))
        sys.exit(0)
    try:
        handle(sys.stdin.read(), os.environ)
    except Exception:  # noqa: S110, BLE001 — サイドバーの表示のために、Claude Code の作業を止めない
        pass
    sys.exit(0)
