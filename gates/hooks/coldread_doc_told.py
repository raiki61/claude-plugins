"""coldread-gate.py の部品: 前に書き手へ返した詰まりを、引いた文が変わっていない間は返し直さない見分け。どの文書かの名前(_doc_key)と、
詰まりが引いた行のハッシュ(覚えるのは coldread_doc_state の DOC_TOLD)で決める。"""
from __future__ import annotations

import hashlib
import os
from collections.abc import Collection
from typing import Tuple

from coldread_lib import git_text
from coldread_findings import demote, Finding, Findings, quote_parts


# 中身のハッシュ(_seen)は文書の全体で比べるので、文書のほかの所を書き換えると、前に詰まりとして返して書き手が直さなかった文も
# また読まれ、同じ詰まりで書き手を呼び起こしていた。my_notes で書き手に指摘が返った 633 回のうち 417 回(66 %)は直されず、
# 多くは変えられない文への同じ指摘の返し直しだった(持ち主の採否待ちのファイルに 145 回。2026-11-14〜12-12 の docs.log と会話の測り、
# my_notes の業務改革の回 75。タスク 253822)。
# 書き手に返した詰まりは、読み手が引いた字(quotes)を含む行を文書と組んで覚え(DOC_TOLD)、次に読んだときに、引いた字の行が全部
# 覚えた行のままの詰まりは止めない側(疑問)に移す。同じ指摘かは読み手の書いた文でなく引いた行で見る: 読み手(haiku)は回ごとに
# 同じ所への詰まりを違う言い回し・違う訳(cause)で書く。引いた字が無い・どの行にも見つからない詰まりは、今までどおり返す。
# 文書は、リポジトリの共通の .git と作業ツリーの頭からのパスの組で見分ける(同じリポジトリの別の worktree で同じ文書を書いても、同じ文として扱い、
# 別のリポジトリの同じパスの文書とは分ける)。
Tops = Tuple[str, str]   # (リポジトリの共通の .git の実パス, 作業ツリーの頭の実パス)
TOLD_NOTE = "止めない。前に書き手へ返した詰まりで、引いた文が変わっていない"


def _doc_key(path: str, tops: dict[str, Tops | None]) -> str:
    """文書の見分けの名前。git の作業ツリーの中なら、リポジトリの共通の .git の実パスと、作業ツリーの頭からのパスの組。外なら実パス。
    tops はフォルダごとの (共通の .git, 頭) の控え(呼ぶ側が持つ)。"""
    real = os.path.realpath(path)
    d = os.path.dirname(real)
    if d not in tops:
        got = (git_text(["rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel"], d) or "").split("\n")
        tops[d] = (os.path.realpath(got[0]), os.path.realpath(got[1])) if len(got) > 1 and got[0] and got[1] else None
    found = tops[d]
    if found is None:
        return real
    common, top = found
    return "%s\0%s" % (common, os.path.relpath(real, top).replace(os.sep, "/"))


def _told_keys(doc: str, text: str, item: Finding) -> set[str]:
    """詰まり item が引いた字を含む行(空白を除いた字)を、文書 doc と組んだハッシュの集まり。引いた字が無い・どれかが行に無いなら空。"""
    lines = [_squash_line(line) for line in text.split("\n")]
    keys: set[str] = set()
    for part in quote_parts(item):
        hit = [line for line in lines if part in line]
        if not hit:
            return set()
        keys.update(hashlib.sha256(("%s\0%s" % (doc, line)).encode("utf-8")).hexdigest() for line in hit)
    return keys


def _squash_line(line: str) -> str:
    return "".join(line.split())


def _drop_told(doc: str, text: str, found: Findings, told: Collection[str]) -> tuple[Findings, set[str]]:
    """found の詰まりのうち、引いた字の行が全部 told(前に返した文)に在る物を疑問に移した物と、残った詰まりの行のハッシュ。"""
    keys = {item: _told_keys(doc, text, item) for item in found.stuck}
    left = demote(found, lambda item: not (keys.get(item) and keys[item].issubset(told)), TOLD_NOTE)
    return left, set().union(*(keys[item] for item in left.stuck))
