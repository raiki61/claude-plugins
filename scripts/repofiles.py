"""scripts/ の検査が見る、リポジトリのファイルの一覧。"""
import os
import subprocess

__all__ = ["listed"]


def listed(root: str | os.PathLike[str], suffixes: tuple[str, ...], untracked: bool = False) -> list[str]:
    """git の追っているファイルのうち、suffixes のどれかで終わる物の、root からの相対のパス（/ 区切り、並べ替え済み）。
    untracked なら、まだ add していない物も入れる（無視されるファイルはどちらでも入れない）。"""
    argv = ["git", "-C", str(root), "ls-files", "-z"] + (["--cached", "--others", "--exclude-standard"] if untracked else [])
    out = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return sorted({x for x in out.split("\0") if x.endswith(suffixes)})
