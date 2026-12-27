"""coldread-gate.py の部品: ローカルの文書の初見読みが、ファイルに置いてまた読む JSON の形。帳面の行(書いた印・Bash の窓・/clear で終わった会話・
知らせた残り物)と、Bash が走る前の控え・書く前の版の控え。鍵の字を知るのはここだけで、書く側は raw()、読む側は of() を通す。
欠けたフィールドと形の違うフィールドは空か 0 と読む(前の版が書いた行を落とさず、壊れた控え 1 つで読む口を止めない)。"""
from __future__ import annotations

import dataclasses
import typing
from collections.abc import Mapping
from typing import Any, NewType

from coldread_lib import Commit, GitRoot, RelPath
from hook_input import SessionId

Role = NewType("Role", str)   # 書いた役の名前(coldread_doc_state の _role が待ちの一覧の名前から作る)


def _num(raw: Mapping[str, Any], key: str) -> float:
    got = raw.get(key)
    return got if isinstance(got, (int, float)) else 0


def _str(raw: Mapping[str, Any], key: str) -> str:
    got = raw.get(key)
    return got if isinstance(got, str) else ""


def _words(raw: Mapping[str, Any], key: str) -> tuple[str, ...]:
    got = raw.get(key)
    return tuple(word for word in got if isinstance(word, str)) if isinstance(got, list) else ()


@dataclasses.dataclass(frozen=True)
class Claim:
    """書いた印: 文書 path(実パス)を、役 role が時刻 at に書いた。"""
    path: str
    role: Role
    at: float

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Claim:
        return cls(_str(raw, "p"), Role(_str(raw, "r")), _num(raw, "t"))

    def raw(self) -> dict[str, Any]:
        return {"p": self.path, "r": self.role, "t": self.at}


@dataclasses.dataclass(frozen=True)
class Window:
    """Bash 1 回の窓。"""
    root: GitRoot           # git の作業ツリー
    role: Role
    start: float
    end: float | None       # 走っている間は None
    words: tuple[str, ...]  # 字面に現れた文書の名前
    commits: bool           # 字面に git commit を含むか

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Window:
        return cls(GitRoot(_str(raw, "root")), Role(_str(raw, "r")), _num(raw, "t0"), _num(raw, "t1") or None, _words(raw, "w"), bool(raw.get("c")))

    def raw(self) -> dict[str, Any]:
        return {"root": self.root, "r": self.role, "t0": self.start, "t1": self.end, "w": self.words, "c": self.commits}

    @property
    def at(self) -> float:
        """帳面の古い行を捨てるときに見る時刻(終わり)。"""
        return self.end or 0


class Move(typing.NamedTuple):
    """HEAD の移動の記録(reflog)の 1 件。"""
    sha: Commit   # 移した先の commit
    where: str    # 時刻つきの位置。--date=raw で「HEAD@{1792183593 +0900}」
    subject: str  # 見出し


@dataclasses.dataclass(frozen=True)
class Snap:
    """Bash が走る前の、cwd の git の状態の控え。git の外なら root は ""。"""
    root: GitRoot = GitRoot("")
    docs: Mapping[str, tuple[int, int]] = dataclasses.field(default_factory=dict)   # 変更一覧の文書の 実パス → (mtime_ns, 大きさ)
    head: Commit = Commit("")   # HEAD の commit。commit が無ければ ""
    reflog: Move | None = None   # HEAD の移動の記録の頭
    role: Role = Role("")
    start: float = 0           # 走り始め(変更一覧を取る前の時刻)
    words: tuple[str, ...] = ()
    commits: bool = False

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Snap:
        docs, last = raw.get("docs"), _words(raw, "reflog")
        stats = {path: st for path, st in docs.items() if isinstance(st, list) and list(map(type, st)) == [int, int]} if isinstance(docs, dict) else {}
        return cls(GitRoot(_str(raw, "root")), {path: (st[0], st[1]) for path, st in stats.items()}, Commit(_str(raw, "head")),
                   Move(Commit(last[0]), *last[1:]) if len(last) == len(Move._fields) else None, Role(_str(raw, "r")), _num(raw, "t0"), _words(raw, "w"), bool(raw.get("c")))

    def raw(self) -> dict[str, Any]:
        return {"root": self.root or None, "docs": self.docs, "head": self.head or None, "reflog": self.reflog,
                "r": self.role, "t0": self.start, "w": self.words, "c": self.commits}

    def window(self, role: Role, end: float | None) -> Window:
        """この控えを取った Bash の窓。"""
        return Window(self.root, role, self.start, end, self.words, self.commits)


@dataclasses.dataclass(frozen=True)
class Cleared:
    """/clear で終わった会話。"""
    session: SessionId
    at: float

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Cleared:
        return cls(SessionId(_str(raw, "s")), _num(raw, "t"))

    def raw(self) -> dict[str, Any]:
        return {"s": self.session, "t": self.at}


@dataclasses.dataclass(frozen=True)
class LeftTold:
    """知らせ終えた、読まれずに残った待ちの一覧・読みかけ。"""
    path: str
    mtime: float
    at: float

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> LeftTold:
        return cls(_str(raw, "p"), _num(raw, "m"), _num(raw, "t"))

    def raw(self) -> dict[str, Any]:
        return {"p": self.path, "m": self.mtime, "t": self.at}


@dataclasses.dataclass(frozen=True)
class Base:
    """文書の書く前の版: 本文そのもの(text)か、git の在り処(commit rev の、作業ツリー root の rel)。どちらも無ければ、前の版は無い
    (全体を読む)。"""
    text: str | None = None
    rev: Commit = Commit("")
    root: GitRoot = GitRoot("")
    rel: RelPath = RelPath("")

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Base:
        text = raw.get("text")
        return cls(text if isinstance(text, str) else None, Commit(_str(raw, "rev")), GitRoot(_str(raw, "root")), RelPath(_str(raw, "rel")))

    def raw(self) -> dict[str, Any]:
        if self.text is not None:
            return {"text": self.text}
        return {"rev": self.rev, "root": self.root, "rel": self.rel} if self.in_git() else {}

    def in_git(self) -> bool:
        return bool(self.rev and self.root and self.rel)
