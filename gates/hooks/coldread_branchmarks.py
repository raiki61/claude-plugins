"""coldread-gate.py の部品: main に入れる前のゲート(branch-check)の判定の控えと問い直し。依頼文ごとの判定の控え(_branch_cached)・
メインブランチの版にも同じ理由で在った詰まりの見分け(_carried_from_base)・前の回の詰まりがまだ詰まるかの問い直し(_still_stuck)・
前の回に読んだ版の控え(_load_last・_save_last)と、1 本の文書の判定の決め方(_branch_verdict)。"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import typing
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal, TypeVar

from coldread_lib import drop_oldest, read_dict, RelPath, replace_text
from coldread_common import _lost
from coldread_log import log_line
from coldread_findings import COLD_KINDS, Finding, finding_line, Findings, ReaderShape
from coldread_verdict import COLD_PROMPT
from coldread_reader import run_reader
from coldread_doc_state import DOC_DIR, DOC_LOG, DOC_READ_TIMEOUT
from coldread_doc_excerpt import DOC_FOCUS_NOTE
from coldread_doc_read import DOC_EFFORT, DOC_MODEL, read_doc


DOC_BRANCH = os.path.join(DOC_DIR, "branch")   # 依頼文・モデル・effort のハッシュごとの判定(読み直さない。_cache_key)
DOC_BRANCH_KEEP = 2000   # 覚える判定の数(古いものから消す)


def _cache_key(prompt: str) -> str:
    """覚えた判定(DOC_BRANCH)の鍵: 依頼文とモデル・effort。モデルか effort を替えたら(COLDREAD_DOC_MODEL・
    COLDREAD_DOC_EFFORT)前のモデルの判定を使わない(前は依頼文だけで、替えても前の判定を使い回していた)。"""
    return hashlib.sha256("\0".join((DOC_MODEL, DOC_EFFORT, prompt)).encode("utf-8")).hexdigest()[:40]


_T = TypeVar("_T")


def _branch_cached(key: str, compute: Callable[[], _T], load: Callable[[Mapping[str, Any]], _T], dump: Callable[[_T], object]) -> tuple[_T, bool]:
    """覚えた結果か、compute() で出して覚えた結果。(結果, 覚えた結果か)。compute の例外はそのまま出す。load と dump は、覚えの JSON との
    行き来。load が ReaderShape を投げた(形の違う覚え・前の版の形)ときは捨てて出し直す(形の違う覚えで止まり続けない)。"""
    where = os.path.join(DOC_BRANCH, key + ".json")
    got = read_dict(where, _lost, "ブランチの読みの覚えを読めない(出し直す)")   # 無ければ None: 出す(下の compute)
    if got is not None:
        try:
            return load(got), True
        except ReaderShape:
            _lost("ブランチの読みの覚えの形が違う(出し直す)", where)
    found = compute()
    try:
        os.makedirs(DOC_BRANCH, exist_ok=True)
        replace_text(where, json.dumps(dump(found), ensure_ascii=False))
        drop_oldest(DOC_BRANCH, DOC_BRANCH_KEEP)
    except OSError as exc:
        _lost("ブランチの読みの結果を覚えられない(次も読み直す)", exc)
    return found, False


# ブランチの文書の詰まりのうち、メインブランチの版にも同じ理由で在った物は止めない(一覧には残す)。語の置き換え(持ち主 2026-10-18
# 「節とかITになじみのない言葉を使ってる箇所を置き換えておいて」)は文書の全体に散るので、書き換えたセクションだけを読ませても
# 長く専門語の多い文書はほぼ全体が読まれ、前からの読みにくさが詰まりとして出て、直すたびに別の所で詰まった(2026-10-19、説明書の
# 頼みで 36 → 17 → 23 件と減らず、main に入れられなかった。指摘の詰まりの引用の多くは分かれ目の版にそのまま在った)。
# 分かれ目の版も読ませて指摘を突き合わせる形は採らない: 読み手は回ごとに拾う所が替わる(coldread_doc_excerpt の DOC_SECTION_MAX の注)ので、前からの
# 詰まりでも 2 回の読みの指摘は合わない。出た詰まりを 1 件ずつ、分かれ目の版でも同じ理由で詰まるかを問う。前の版で語を説明して
# いた文をブランチが消したなら、前の版では詰まらないので止める。迷えば新しい詰まり、問えなければ全部を新しい詰まりにする
# (どちらも今までどおり止める)。ブランチが足した文書は全部がブランチの文なので問わない
BASE_CHECK_HEAD = """あなたは文書の 2 つの版を比べる係です。初見の読み手が文書の新しい版を読み、下の「詰まり」を報告しました。
詰まりごとに、前の版を初見で読んでも、同じ箇所で同じ理由で詰まるかを判定してください。
- old: 前の版にも同じ箇所(言い回しが少し違っても中身が同じ文)が在り、前の版のほかの所にも説明が無く、同じ理由で意味が取れない
- new: 前の版にその箇所が無い・前の版では意味が取れる(説明が在る・言い方が違って分かる)・新しい版で書き換えた語や文が詰まりの原因
- 迷ったら new
答えは指定の JSON の形で返し、verdicts に詰まり 1 件ごとに番号(n)と old か new(verdict)を入れる。
"""


def _verdict_schema(words: Sequence[str]) -> dict[str, Any]:
    """比べる係・問い直す係の答えの JSON Schema。詰まり 1 件ごとに番号(n)と words のどれか(verdict)。"""
    return {
        "type": "object",
        "properties": {"verdicts": {"type": "array", "items": {
            "type": "object",
            "properties": {"n": {"type": "integer", "minimum": 1}, "verdict": {"type": "string", "enum": list(words)}},
            "required": ["n", "verdict"],
            "additionalProperties": False,
        }}},
        "required": ["verdicts"],
        "additionalProperties": False,
    }


BASE_WORDS: tuple[Literal["old", "new"], ...] = ("old", "new")


_W = TypeVar("_W", bound=str)   # 係の答えの語(BASE_WORDS か RECHECK_WORDS のどれか)


def _verdict_marks(reply: Mapping[str, Any], words: Sequence[_W]) -> dict[int, _W]:
    """比べる係・問い直す係の答え(structured_output)を {番号: words のどれか} にする。形が違えば例外(呼び元が止める側に倒す)。"""
    items = reply.get("verdicts")
    marks: dict[int, _W] = {}
    for item in items if isinstance(items, list) else ():
        n, said = (item.get("n"), item.get("verdict")) if isinstance(item, dict) else (None, None)
        word = next((w for w in words if w == said), None)
        if type(n) is not int or word is None:
            marks.clear()
            break
        if n in marks:   # 同じ番号の答えが 2 つあれば、どちらが答えか決まらない
            raise ReaderShape("verdicts の番号が重なる: %r" % str(reply)[:150])
        marks[n] = word
    if not marks:
        raise ReaderShape("番号と %s の verdicts が無い: %r" % ("・".join(words), str(reply)[:150]))
    return marks


def _load_marks(raw: Mapping[str, Any], words: Sequence[_W]) -> dict[int, _W]:
    """覚えた答え {"番号": words のどれか}(JSON の鍵は文字列)から。形が違えば ReaderShape。"""
    if not all(n.isdecimal() and word in words for n, word in raw.items()):
        raise ReaderShape("覚えた答えの形が違う: %r" % str(raw)[:150])
    return {int(n): word for n, word in raw.items()}


def _asked_marks(prompt: str, words: Sequence[_W]) -> dict[int, _W]:
    """prompt を係に問い、{番号: 答え} を覚えた物か出して覚えた物で返す。"""
    marks, _ = _branch_cached(_cache_key(prompt), lambda: _verdict_marks(
        run_reader(prompt, _verdict_schema(words), model=DOC_MODEL, effort=DOC_EFFORT, timeout=DOC_READ_TIMEOUT), words),
        lambda raw: _load_marks(raw, words), lambda got: got)
    return marks


def _listed(stuck: Sequence[Finding]) -> str:
    """係に渡す、1 からの番号を付けた詰まりの一覧。"""
    return "\n--- 詰まり ---\n" + "".join("%d. %s\n" % (k, finding_line("stuck", item)) for k, item in enumerate(stuck, 1))


def _carried_from_base(stuck: Sequence[Finding], body: str, base: str) -> tuple[set[int], bool]:
    """(詰まり(stuck)のうち、メインブランチの版(base)にも同じ理由で在った物の番号(0 から), 問えたか)。問えなければ空(全部を新しい詰まりにする)と False。"""
    prompt = BASE_CHECK_HEAD + _listed(stuck) + "\n--- 新しい版(読み手が読んだ本文) ---\n" + body + "\n--- 前の版 ---\n" + base
    try:
        marks = _asked_marks(prompt, BASE_WORDS)
    except Exception as exc:
        log_line(DOC_LOG, "base-check-down\t%s" % str(exc)[:150].replace("\n", " "))
        return set(), False
    return {k for k in range(len(stuck)) if marks.get(k + 1) == "old"}, True


# 同じブランチで打ち直したときは、前の回に読んだ版から変えたセクションだけを新しく読む(GitHub の「前のレビューからの変更」・
# CodeRabbit の incremental review と同じ形)。前の回の版と比べずにメインブランチとの分かれ目から読み直していた頃は、1 行の直しで
# 同じ抜き出しの直していない段落まで読み手が読み直し、読み手は回ごとに拾う所が替わるので、詰まりが直した所と別の段落から出続けた
# (2026-10-19、works のスキルの分けで --land を 4 回打ち、詰まり 10 → 2 → 約 10 → 7 件)。前の回の詰まり(止めた物)は、字か前提が
# 変わったときだけ、今の版でもまだ詰まるかを 1 件ずつ問い(RECHECK_HEAD)、まだ詰まる物は止める。別のセクションや SKILL.md に語の
# 説明を足した直しも見えるよう、問う係には今の版の全体と前提を渡す。問えなければ前の回の詰まりは全部まだ詰まる物にする。
# 字も前提も同じなら問い直さない(問うたびに読み手の揺れで、直していない詰まりが通りうる)。前の回の版は、ブランチと文書ごとに読み終えた
# 版を覚える。読めなかった回と、問い直しかメインブランチの版との比べを問えなかった回は覚えず、次の回にその前の版から読み直して問い直す
# (覚えた判定で読み直しは只)。読み手への依頼文かモデルが替われば(gates を上げたときなど)前の回を使わない
DOC_BRANCH_LAST = os.path.join(DOC_DIR, "branch-last")
RECHECK_HEAD = """あなたは文書の直しを確かめる係です。前の回に初見の読み手がこの文書を読んで下の「詰まり」を報告し、書き手はその後に文書を直しました。
詰まりごとに、今の版を初見で読んでも、同じ箇所で同じ理由でまだ詰まるかを判定してください。
- still: 今の版にも同じ箇所(言い回しが少し違っても中身が同じ文)が在り、今の版のほかの所にも説明が無く、同じ理由で意味が取れない
- fixed: その箇所が消えた・書き換えられて意味が取れる・語の説明や指す先が今の版のどこかに足された
- 迷ったら still
答えは指定の JSON の形で返し、verdicts に詰まり 1 件ごとに番号(n)と still か fixed(verdict)を入れる。
"""
RECHECK_WORDS: tuple[Literal["still", "fixed"], ...] = ("still", "fixed")
QUOTE_MIN = 4   # 引いた文として数える字数の下限(短い語は本文のほかの所にも在り、消えたかの見分けにならない)


def _quoted(item: Finding, text: str) -> bool:
    """詰まり(item)の quotes(読み手が本文から写した文)が、その詰まりを出した版(text)に字のとおり全部在るか(読み手が言い換えて
    写した物・短すぎる物・quotes の無い前の版の覚えは False で、問い直しに回る)。"""
    return bool(item.quotes) and all(len(q) >= QUOTE_MIN and q in text for q in item.quotes)


def _said(item: Finding) -> tuple[str, str | None, bool]:
    """詰まりが言った事(同じ詰まりかの見分け)。写した文(quotes)は回ごとに写し方が揺れるので見分けに入れない。"""
    return item.text, item.cause, item.carried


def _rewritten(item: Finding, now: str) -> bool:
    """字のとおり引いた詰まり(item)の引いた所が、今の版(now)から全部消えたか。消えたなら、その所のセクションは書き換わって今回
    新しく読んだので、問い直さない(2026-10-19、引いた文を書き換えた詰まりに、問う係が「まだ詰まる」と答えた)。一部が残る物は問い直す"""
    return not any(q in now for q in item.quotes)


def _still_stuck(stuck: Sequence[Finding], text: str, premise: str = "") -> tuple[list[Finding], bool]:
    """前の回の詰まり(stuck)のうち、今の版(text)でもまだ詰まる物と、問えたか。問えなければ全部と False。"""
    prompt = RECHECK_HEAD + _listed(stuck) + premise + "\n--- 今の版 ---\n" + text
    try:
        marks = _asked_marks(prompt, RECHECK_WORDS)
    except Exception as exc:
        log_line(DOC_LOG, "recheck-down\t%s" % str(exc)[:150].replace("\n", " "))
        return list(stuck), False
    return [item for k, item in enumerate(stuck) if marks.get(k + 1) != "fixed"], True


def _last_path(where: str | None, rel: RelPath) -> str | None:
    """ブランチ(where)の文書(rel)の、前の回に読み終えた版の控えの置き場。where が None なら None。"""
    if where is None:
        return None
    return os.path.join(DOC_BRANCH_LAST, hashlib.sha256(("%s\0%s" % (where, rel)).encode("utf-8")).hexdigest()[:40] + ".json")


def _last_sig() -> str:
    """控えを使ってよいかの印: 読み手と問い直しの依頼文・モデル・effort。"""
    return hashlib.sha256("\0".join((COLD_PROMPT, DOC_FOCUS_NOTE, RECHECK_HEAD, DOC_MODEL, DOC_EFFORT)).encode("utf-8")).hexdigest()[:40]


@dataclasses.dataclass(frozen=True)
class Last:
    """1 本の文書の、前の回に読み終えた版の控え。"""
    text: str                      # 読んだ版
    premise: str                   # スキルのフォルダの補足
    found: Findings                # 判定(止めた詰まりだけ)
    quoted: tuple[Finding, ...]    # 詰まりのうち、出した版の字のとおりに引いた物

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Last:
        """控えの JSON から。形か印(_last_sig)が違えば ReaderShape。"""
        sig, text, premise, quoted = map(raw.get, ("sig", "text", "premise", "quoted"))
        if not (sig == _last_sig() and isinstance(text, str) and isinstance(premise, str) and isinstance(quoted, list)):
            raise ReaderShape("前の回の控えの形か印が違う")
        return cls(text, premise, Findings.of(raw.get("found"), COLD_KINDS), tuple(map(Finding.of, quoted)))

    def raw(self) -> dict[str, Any]:
        return {"sig": _last_sig(), **dataclasses.asdict(self)}


def _load_last(path: str) -> Last | None:
    """前の回の控え。無い・読めない・形が違う・印(_last_sig)が違えば None。"""
    raw = read_dict(path, _lost, "前の回の控えを読めない(分かれ目から読む)")
    if raw is None:
        return None   # 前の回が無いか読めない: 分かれ目から読む
    try:
        return Last.of(raw)
    except ReaderShape:
        _lost("前の回の控えの形か印が違う(分かれ目から読む)", path)
        return None


def _save_last(path: str, last: Last) -> None:
    try:
        os.makedirs(DOC_BRANCH_LAST, exist_ok=True)
        replace_text(path, json.dumps(last.raw(), ensure_ascii=False))
        drop_oldest(DOC_BRANCH_LAST, DOC_BRANCH_KEEP)
    except OSError as exc:
        _lost("前の回の控えを書けない(次の回は分かれ目から読む)", exc)


class BranchDoc(typing.NamedTuple):
    """ブランチの文書のうち、読むと決めた 1 本。"""
    rel: RelPath         # ルートからのパス
    text: str            # 今の版の字
    body: str | None     # 読み手に読ませる本文(前の回から字が変わらなければ None)
    focus: bool          # body が、書き換えた所の抜き出しか
    key: str             # 判定を覚える鍵(_cache_key。body が None なら "")
    old: str | None      # 分かれ目の版の字(ブランチが足した文書は None)
    premise: str         # スキルのフォルダの補足(skill_premise)
    last: Last | None    # 前の回の控え
    lpath: str | None    # 前の回の控えの場所(覚えないブランチは None)


class Verdict(typing.NamedTuple):
    """文書 1 本の判定。"""
    found: Findings
    cached: bool                   # 覚えた判定か
    old: set[int]                  # 詰まりのうち、メインブランチの版にも在った物の番号(0 から)
    asked: bool                    # 問い直しと、メインブランチの版との比べを問えたか
    quoted: Sequence[Finding]      # 詰まりのうち、字のとおりに引いた物


def _branch_verdict(doc: BranchDoc) -> Verdict:
    """文書 1 本の判定。覚えた物か、読んで覚えた物。読めなければ例外。前の回の控え(last)が在れば、その詰まりのうち今の版でも
    まだ詰まる物を判定の詰まりの後ろに足す。body が None(前の回から字が変わらない)なら読まない。メインブランチの版と比べるのは
    今回読んで出た詰まりだけ(前の回の詰まりは比べて止めた物)"""
    last, body = doc.last, doc.body
    before, before_quoted = (last.found, last.quoted) if last else (Findings(), ())
    old: set[int] = set()
    cached = asked = True
    if body is None:
        found = before.with_stuck(())
    else:
        found, cached = _branch_cached(doc.key, lambda: read_doc(body, doc.focus, premise=doc.premise),
                                       lambda raw: Findings.of(raw, COLD_KINDS), Findings.raw)
        if found.stuck and doc.old is not None:
            old, asked = _carried_from_base(found.stuck, body, doc.old)
    seen = {_said(item) for item in found.stuck}
    prev = [item for item in before.stuck if _said(item) not in seen   # 読み直した所で同じ字で出た物は 1 件に
            and not (item in before_quoted and _rewritten(item, doc.text))]
    if prev and last and (body is not None or doc.premise != last.premise):
        prev, rechecked = _still_stuck(prev, doc.text, doc.premise)
        asked = asked and rechecked
    quoted = [item for item in found.stuck if _quoted(item, doc.text)] + [item for item in prev if item in before_quoted]
    return Verdict(found.with_stuck((*found.stuck, *prev)), cached, old, asked, quoted)
