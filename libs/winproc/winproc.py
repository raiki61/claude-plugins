"""Windows の処理（プロセス）を、外のコマンドを起動せずに読む部品（ps の代わり）。標準ライブラリの ctypes で Win32 の関数を呼ぶ。読むだけで、
処理に合図を送ったり止めたりはしない。ほかの OS では、どの関数も「何も読めない」答え（空・None・偽）を返す。
shared-copy: libs/winproc/winproc.py

- 一覧（番号・親の番号・実行ファイルの名前）は Toolhelp のスナップショットで読む。権限の無い処理も載る。
  https://learn.microsoft.com/en-us/windows/win32/toolhelp/taking-a-snapshot-and-viewing-processes
- 親の番号は、親が終わった後も書き換わらず、その番号を別の処理が使い回すことがある。親を名乗る処理が子より後に起きていれば、別の処理と見る
  （https://devblogs.microsoft.com/oldnewthing/20150403-00/?p=44313 ）。
- コマンド行は NtQueryInformationProcess の ProcessCommandLineInformation（Windows 8.1 から）で読む。相手の処理のメモリを読まないので、
  PROCESS_QUERY_LIMITED_INFORMATION の権限だけで済む（psutil の cmdline と同じ読み方。
  https://github.com/giampaolo/psutil/blob/release-7.0.0/psutil/arch/windows/proc_info.c ）。
- Git Bash の $$ や ps が出す番号は Git Bash の中だけの物で、ここの番号（os.getpid() と同じ Windows の番号）とは違う。
"""

from __future__ import annotations

import os
import re
import sys
import typing

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

__all__ = ["Proc", "alive", "ancestors", "claude_chain", "command", "is_claude", "started", "table"]

# Claude Code の実行ファイルの名前。入れた claude.exe か、版ごとの置き場（~/.local/share/claude/versions/）の、版を名前にした物
_CLAUDE_EXE = re.compile(r"claude\.exe|\d+\.\d+\.\d+(\.exe)?", re.I)
_CLAUDE_PID = "CLAUDE_PID"   # Claude Code が子（フック・Bash のツール・statusLine のコマンド）に渡す、会話の処理の番号


class Proc(typing.NamedTuple):
    """処理 1 つ。name は実行ファイルの名前（パスは付かない）。"""

    parent: int
    name: str


def ancestors(pid: int, procs: typing.Mapping[int, Proc] | None = None) -> list[int]:
    """pid から親をたどった番号の並び（pid を含む）。親がもう居ないか、番号を使い回した別の処理なら、そこで止まる。"""
    procs = table() if procs is None else procs
    chain: list[int] = []
    while pid in procs and pid not in chain:
        if chain:
            child, parent = started(chain[-1]), started(pid)
            if child is not None and parent is not None and parent > child:
                break
        chain.append(pid)
        pid = procs[pid].parent
    return chain


def is_claude(name: str) -> bool:
    """実行ファイルの名前 name が Claude Code の物か。"""
    return _CLAUDE_EXE.fullmatch(name) is not None


def claude_chain(pid: int | None = None) -> tuple[list[int], int | None]:
    """この処理（pid を渡せばその処理）から親をたどった番号の並びと、その中で最初の Claude Code の番号（無ければ None）。
    Git Bash は、Git Bash の処理から起動した処理の親を、起動してすぐ終わる処理にすることがあり、そのときは親の鎖が会話の処理まで届かない。
    この処理からたどるときだけ、Claude Code が子に渡す番号（環境変数 CLAUDE_PID。https://code.claude.com/docs/en/env-vars ）から続ける。"""
    procs = table()
    chain = ancestors(os.getpid() if pid is None else pid, procs)
    found = next((x for x in chain if is_claude(procs[x].name)), None)
    told = os.environ.get(_CLAUDE_PID, "")
    if found is None and pid is None and told.isdigit() and int(told) in procs and is_claude(procs[int(told)].name):
        found = int(told)
        chain += ancestors(found, procs)
    return chain, found


if sys.platform == "win32":
    _SYNCHRONIZE, _QUERY = 0x00100000, 0x1000   # OpenProcess の権限。_QUERY は PROCESS_QUERY_LIMITED_INFORMATION
    _ACCESS_DENIED, _WAIT_OBJECT_0 = 5, 0
    _SNAP_PROCESSES = 0x2
    _COMMAND_LINE = 60   # ProcessCommandLineInformation
    _EPOCH = 116444736000000000   # FILETIME（1601 年から 100 ナノ秒の単位）で見た 1970 年

    class _Entry(ctypes.Structure):
        """PROCESSENTRY32W。"""
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * wintypes.MAX_PATH)]

    class _Text(ctypes.Structure):
        """UNICODE_STRING。length はバイトの数（閉じの 0 を含まない）。"""
        _fields_ = [("length", wintypes.USHORT), ("room", wintypes.USHORT), ("at", ctypes.c_void_p)]

    def _kernel32() -> ctypes.WinDLL:
        """使う関数の型を付けた kernel32。"""
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Entry))
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.GetProcessId.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.GetProcessId.restype = wintypes.DWORD
        k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        return k32

    def table() -> dict[int, Proc]:
        """動いている処理の {番号: Proc}。読めなければ空。"""
        k32 = _kernel32()
        snap = k32.CreateToolhelp32Snapshot(_SNAP_PROCESSES, 0)
        if snap in (None, wintypes.HANDLE(-1).value):
            return {}
        entry, out = _Entry(size=ctypes.sizeof(_Entry)), {}
        try:
            more = k32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                out[entry.pid] = Proc(entry.parent, entry.name)
                more = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return out

    def alive(pid: int) -> bool:
        """番号 pid の処理が居るか。権限が無くて開けない処理は居る。"""
        if not 0 < pid < 2 ** 32:
            return False
        k32 = _kernel32()
        handle = k32.OpenProcess(_SYNCHRONIZE | _QUERY, False, pid)
        if not handle:
            return ctypes.get_last_error() == _ACCESS_DENIED
        try:
            # OpenProcess は 4 の倍数でない番号を切り捨てて開くので、開いた処理の番号を見直す。終わった処理も、誰かが handle を持つ間は
            # 開けるので、終わったかを待ちの関数で見る
            return bool(k32.GetProcessId(handle) == pid and k32.WaitForSingleObject(handle, 0) != _WAIT_OBJECT_0)
        finally:
            k32.CloseHandle(handle)

    def started(pid: int) -> float | None:
        """番号 pid の処理が起きた時刻〔UNIX 時刻の秒〕。居ないか、権限が無くて読めなければ None。"""
        k32 = _kernel32()
        handle = k32.OpenProcess(_QUERY, False, pid)
        if not handle:
            return None
        try:
            born, *rest = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in (born, *rest)]):
                return None
            return ((born.dwHighDateTime << 32 | born.dwLowDateTime) - _EPOCH) / 1e7
        finally:
            k32.CloseHandle(handle)

    def command(pid: int) -> str | None:
        """番号 pid の処理のコマンド行。居ないか、権限が無くて読めなければ None。"""
        k32, read = _kernel32(), ctypes.WinDLL("ntdll").NtQueryInformationProcess
        read.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG))
        read.restype = wintypes.LONG
        handle = k32.OpenProcess(_QUERY, False, pid)
        if not handle:
            return None
        try:
            size = wintypes.ULONG(0)
            read(handle, _COMMAND_LINE, None, 0, ctypes.byref(size))   # 要る大きさだけを答えさせる
            if size.value < ctypes.sizeof(_Text):
                return None
            room = ctypes.create_string_buffer(size.value)
            if read(handle, _COMMAND_LINE, room, size, ctypes.byref(size)) != 0:
                return None
            text = _Text.from_buffer(room)
            return ctypes.wstring_at(text.at, text.length // 2) if text.at else ""
        finally:
            k32.CloseHandle(handle)
else:
    def table() -> dict[int, Proc]:
        return {}

    def alive(pid: int) -> bool:
        return False

    def started(pid: int) -> float | None:
        return None

    def command(pid: int) -> str | None:
        return None
