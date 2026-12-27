"""生きているプロセスの一覧（/proc）を読み、会話が生きているか・場所を使っているかを答える、古い版の片付け（spread_prune.py）の部品。

見えるのは Linux の、このツールと同じ pid の名前空間のプロセスだけ。一覧を信じられないとき（/proc の無い OS・ほかの人のプロセスを隠す /proc）は
read_procs が None を返す。
"""

import os
import pathlib
from collections.abc import Iterable, Mapping

__all__ = ["Procs", "read_procs"]


class Procs:
    """/proc から読んだ、生きているプロセスの起動の時刻（/proc/<pid>/stat の 22 番目のフィールド）と、プロセスが持つ場所の字の並び。"""

    def __init__(self, starts: Mapping[int, str], refs: Iterable[str]) -> None:
        self.starts = starts
        # 版ごとに全部の字を回すと版の数 × 字の数になるので、NUL で繋いだ 1 本の字の中を探す（場所の字は NUL を含まない）
        self.blob = "\0".join(refs)

    def alive(self, pid: int, start: str | None) -> bool:
        """印の会話が生きているか。pid が在り、印の procStart が数字なら起動の時刻も合う（pid の使い回しを見分ける）。"""
        now = self.starts.get(pid)
        if now is None:
            return False
        return not (isinstance(start, str) and start.isdigit()) or start == now

    def uses(self, path: str | os.PathLike[str]) -> bool:
        """どれかのプロセスが、その場所を字の一部に持つか。後ろの字は見ない（フックの起動の行は `"<場所>"/hooks/…` のように
        引用符で切れる）。名前の頭が同じ別の版（1.0.1 と 1.0.10）も使うと見て残るが、残す向きなので壊れない。"""
        # 設定のフォルダより上が symlink を通った字でも見つかるよう、設定のフォルダの名前から下（<設定のフォルダ>/plugins/cache/…/<版>）も探す
        tail = os.path.join(*pathlib.Path(path).parts[-6:])
        return any(r in self.blob for r in {str(path), os.path.abspath(path), os.path.realpath(path), tail})


def links(base: str, names: Iterable[str]) -> list[str]:
    """/proc/<pid> の下の名前ごとの指す先（読めない物は飛ばす。ほかの人のプロセスの fd などは読めない）。"""
    out = []
    for n in names:
        try:
            out.append(os.readlink(os.path.join(base, n)))
        except OSError:  # noqa: S110 ほかの人のプロセスや終わったプロセスの指す先は読めない。読めない物は使う場所に数えない（印と起動の引数で見る）
            pass
    return out


def one_proc(base: str) -> tuple[str, list[str]] | None:
    """1 つのプロセスの (起動の時刻, 場所の字の並び)。stat を読めなければ None（もう終わった）。"""
    try:
        with open(os.path.join(base, "stat"), encoding="utf-8", errors="replace") as f:
            # 2 番目のフィールド（コマンドの名前）は空白や ) を含みうるので、最後の ) の後ろから数える（3 番目のフィールドが頭）
            start = f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None
    refs: list[str] = []
    try:
        with open(os.path.join(base, "cmdline"), "rb") as f:
            refs += f.read().decode("utf-8", "replace").split("\0")
    except OSError:
        refs = []   # 起動の引数を読めないプロセスは、ほかのフィールドだけで見る
    try:
        fds = [os.path.join("fd", fd) for fd in os.listdir(os.path.join(base, "fd"))]
    except OSError:
        fds = []
    return start, refs + links(base, ["cwd", "exe", *fds])


def read_procs(proc: str = "/proc") -> Procs | None:
    """/proc を読んで Procs を作る。/proc が無ければ None（この OS では使っている版を確かめられない）。"""
    if not os.path.isdir(os.path.join(proc, "self")):
        return None
    starts: dict[int, str] = {}
    refs: list[str] = []
    for name in os.listdir(proc):
        got = one_proc(os.path.join(proc, name)) if name.isdigit() else None
        if got:
            starts[int(name)] = got[0]
            refs += got[1]
    # ほかの人のプロセスを隠す /proc（hidepid）や別の pid の名前空間の中では、生きている会話が居ないように見え、使用中の版を消してしまう。
    # pid 1 と自分の親が見えなければ、プロセスの一覧を信じずに飛ばす
    if not {1, os.getppid()} <= starts.keys():
        return None
    return Procs(starts, [r for r in refs if r])
