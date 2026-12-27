"""coldread-gate.py の部品: 読み手の指摘。種類の表・答えの JSON Schema・指摘 1 件(Finding)と種類ごとの並び(Findings)への読み・
止める指摘を疑問に下げる口・人に見せる行の形。読み手の答えと、覚えた判定(JSON)は、ここで 1 度だけ形を確かめて直す。"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Collection, Iterable
from typing import Any, Literal


# 読み手の答えの種類。比べるのは ASCII のキーで、表示の語はこの表から引く(docs/standards/machine-readable-values.md の決まり 3)。
# 依頼文が指示する種類と 1 対 1 なので隣に置く——種類を増やすときに、指示と仕分けと止める/止めないが同じ画面で目に入る形にしておく。
# 「なぞり」(相手の言い回しを地の文に写した箇所)は画面モードにだけ在り、詰まりと同じく投稿を止める——
# 画面が既知にするのは指す先であって語彙ではない。詰まりの条件文の中に「相手の語で書けば詰まり」と
# 埋めた形は、実物の読み手(sonnet)に 1 件も拾われなかった(2026-09-07 に実測: 北極星・ニアバイ・
# クロージングを地の文に写した返信が詰まり 0 件)。独立の種類として問う
Kind = Literal["stuck", "echo", "question", "guess", "redundant"]
StopKind = Literal["stuck", "echo"]
Cause = Literal["word", "referent", "flow", "ask"]
KINDS: dict[Kind, str] = {"stuck": "詰まり", "echo": "なぞり", "question": "疑問", "guess": "補完", "redundant": "冗長"}
STOP_KINDS: tuple[StopKind, ...] = ("stuck", "echo")
COLD_KINDS: tuple[Kind, ...] = ("stuck", "question", "guess")   # 文脈ゼロ・新しい PR/issue の読み手(画面の語を知らないので冗長・なぞりを問わない)
CAUSES: dict[Cause, str] = {"word": "語", "referent": "指す先", "flow": "筋", "ask": "求めること・急ぐか"}   # 詰まりの訳(依頼文の _FORMAT_COMMON)
# 読み手が詰まり(stuck・なぞり)の text を、書き出してから終わりで取り消した物(「…説明されているので意味は取れる。詰まりなし。」
# 「…推測可能。詰まりとしては扱わない。」)は、止める指摘ではない。依頼文で疑問か補完にせよと言っても書く
# (2026-10-19 に実測: ブランチのゲートの読み手〔haiku〕が詰まり 4 件のうち 3 件をこの形で出し、--land が止まった)。
# 中身は読み手の気づきなので落とさず、疑問に回す。見るのは text の最後の文だけで、その文の全体が取り消しの形のときに限る
# (頭の数文字〔ここは・ただし〕と決まった語尾だけを許す)。「見出し「詰まりなし」の意味が不明」のように語を引いた本物の
# 詰まりを回さないため。種類は schema のキーで受けるが、取り消しは読み手が text の地の文に書くので、ここだけは文で見る
RETRACT_RE = re.compile(r"^[^「」『』\"]{0,6}?(?:詰まり|なぞり)(?:は|では|とは|として(?:は)?|に(?:は)?)?\s*"
                        r"(?:なし|無し|ない|無い|ありません|扱わない|しない|当たらない|あたらない|ならない|入らない|"
                        r"数えない|該当しない|言えない|ではなく(?:疑問|補完)|というより(?:疑問|補完))"
                        r"(?:として扱う|と判断する|と判断|とする|と考える|です)?\s*[。．.]?$|^詰まらない[。．.]?$")


def retracted(text: str) -> bool:
    """止める種類の指摘の text が、最後の文の全体で自分を取り消しているか(RETRACT_RE)。"""
    last = [s for s in re.split(r"(?<=[。．])", text.strip()) if s.strip()]
    return bool(last) and bool(RETRACT_RE.match(last[-1].strip()))


class ReaderShape(RuntimeError):
    """読み手の答えが決めた形をしていない(検査できていない)。起動の失敗(reader-down)と分けて記録する。"""


class ReaderAuth(RuntimeError):
    """読み手が認証の失敗か使用枠の上限の形で返した(claude_auth.auth_failed。検査できていない)。答えの形の違い
    (reader-shape)と分けて、読み手が読めなかった物として扱い、採った認証の段を添えて人に返す。"""


def reader_schema(kinds: Iterable[Kind]) -> dict[str, Any]:
    """読み手に返させる答えの JSON Schema(claude -p --json-schema)。種類はキーで選ばせる(決まり 3)。"""
    return {
        "type": "object",
        "properties": {"findings": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(kinds)},
                "cause": {"type": "string", "enum": list(CAUSES)},
                "carried": {"type": "boolean"},
                "sure": {"type": "boolean"},
                "text": {"type": "string", "minLength": 1},
                "quotes": {"type": "array", "items": {"type": "string", "minLength": 1}},
            },
            "required": ["kind", "text"],
            "additionalProperties": False,
        }}},
        "required": ["findings"],
        "additionalProperties": False,
    }


@dataclasses.dataclass(frozen=True)
class Finding:
    """指摘 1 件。"""
    text: str
    cause: Cause | None = None       # 詰まりの訳
    carried: bool = False            # 前の回から残った印
    sure: bool = False               # 推測でも埋められず、解けないと言い切った印
    quotes: tuple[str, ...] = ()     # 読み手が本文から写した文

    @classmethod
    def of(cls, raw: object) -> Finding:
        """JSON を読んだ値から。空の text・知らない cause・型の違うフィールドは ReaderShape。"""
        if isinstance(raw, dict):
            text, cause, quotes = raw.get("text"), raw.get("cause"), raw.get("quotes", [])
            carried, sure = raw.get("carried", False), raw.get("sure", False)
            if (isinstance(text, str) and text.strip() and cause in (None, *CAUSES) and isinstance(carried, bool) and isinstance(sure, bool)
                    and isinstance(quotes, list) and all(isinstance(q, str) and q for q in quotes)):
                return cls(text.strip(), cause, carried, sure, tuple(quotes))
        raise ReaderShape("指摘の形が違う: %r" % str(raw)[:150])


@dataclasses.dataclass(frozen=True)
class Findings:
    """1 回の読みの指摘。種類(KINDS)ごとの並び。"""
    stuck: tuple[Finding, ...] = ()
    echo: tuple[Finding, ...] = ()
    question: tuple[Finding, ...] = ()
    guess: tuple[Finding, ...] = ()
    redundant: tuple[Finding, ...] = ()

    @classmethod
    def of(cls, raw: object, kinds: Iterable[Kind]) -> Findings:
        """覚えた判定の JSON(raw() の形)から。kinds の種類が並びで在ることを求め、ほかの種類は無ければ空。形が違えば ReaderShape。"""
        got = {**dict.fromkeys(KINDS, []), **dict.fromkeys(kinds), **raw} if isinstance(raw, dict) else {}
        if not got or not all(isinstance(got[kind], list) for kind in KINDS):
            raise ReaderShape("覚えた判定の形が違う: %r" % str(raw)[:150])
        return cls(**{kind: tuple(map(Finding.of, got[kind])) for kind in KINDS})

    def raw(self) -> dict[str, Any]:
        """JSON に書く形。"""
        return dataclasses.asdict(self)

    def by_kind(self, kind: Kind) -> tuple[Finding, ...]:
        """種類 1 つの並び。"""
        by: dict[Kind, tuple[Finding, ...]] = {"stuck": self.stuck, "echo": self.echo, "question": self.question,
                                               "guess": self.guess, "redundant": self.redundant}
        return by[kind]

    def with_stuck(self, stuck: Iterable[Finding]) -> Findings:
        """詰まりだけを替えた物。"""
        return dataclasses.replace(self, stuck=tuple(stuck))


def sort_findings(reply: dict[str, Any], kinds: Collection[Kind] = tuple(KINDS)) -> Findings:
    """読み手の答え(structured_output)を種類ごとの指摘の並びにする。

    知らない種類・空の text・形の違う要素は読み飛ばさずに ReaderShape にする(決まり 4)。--json-schema が形を
    守らせるが、差し替えの読み手(COLDREAD_READER_CMD)と schema の外の版の claude はここで止める。"""
    items = reply.get("findings")
    if not isinstance(items, list):
        raise ReaderShape("findings が配列でない: %r" % str(reply)[:150])
    found: dict[Kind, list[Finding]] = {kind: [] for kind in KINDS}
    for raw in items:
        word = raw.get("kind") if isinstance(raw, dict) else None
        kind = next((k for k in kinds if k == word), None)
        if kind is None:
            raise ReaderShape("指摘の形が違う: %r" % str(raw)[:150])
        item = Finding.of(raw)
        if kind in STOP_KINDS and retracted(item.text):
            found["question"].append(Finding("(読み手が取り消した%s) %s" % (KINDS[kind], item.text), carried=item.carried))
        else:
            found[kind].append(item)
    return Findings(**{kind: tuple(got) for kind, got in found.items()})


def demote(found: Findings, keeps: Callable[[Finding], bool], label: str) -> Findings:
    """止める種類の指摘のうち keeps(指摘 → bool)が偽の物を、label を頭に付けて疑問に移した物(止めずに書き手へ返す)。
    keeps は指摘ごとに並びの順で 1 度だけ呼ぶ(carried_only は残りの数を数えながら決める)。"""
    kept: dict[StopKind, tuple[Finding, ...]] = {}
    moved: list[Finding] = []
    for kind in STOP_KINDS:
        items = [(item, keeps(item)) for item in found.by_kind(kind)]
        kept[kind] = tuple(item for item, keep in items if keep)
        moved += [dataclasses.replace(item, text="(%s) %s" % (label, finding_line(kind, item)), cause=None, carried=False)
                  for item, keep in items if not keep]
    return dataclasses.replace(found, question=(*found.question, *moved), **kept)


# 投稿の前の検査で、読み手が詰まりの根拠に引いた字(quotes)が本文に無い指摘は止めない。同じ本文が次の回には通る、読み手の揺れだった
# (gates/docs/coldread-stop-cost-2026-10-29.md の型 D。持ち主 2026-10-31 に採った)。引いた字の在る・無いは、空白を除いて比べ、
# 頭と終わりの括弧と、途中を省いた「…」は外して比べる(読み手の写し方の癖で、正しい指摘を落とさない向きに倒す)。quotes の無い指摘は今までどおり止める。
# 画面を添えて読んだ回は、画面(題・元の指摘など)の字を引いた詰まりも在る物として比べる。求めること・急ぐかの詰まり(cause の ask)は、
# 本文に書かれていない事への詰まりで写す字が無いので、引いた字では移さない
MISQUOTED_NOTE = "止めない。読み手が引いた字が本文に無い"
_QUOTE_EDGE = "「」『』\"'“”‘’"


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def quote_parts(item: Finding) -> list[str]:
    """指摘(item)の quotes を、空白を除き、頭と終わりの括弧を外し、途中を省いた「…」で切った字の列(空の切れは除く)。"""
    return [p for quote in item.quotes
            for p in (_squash(q).strip(_QUOTE_EDGE) for q in re.split(r"…+|\.{3,}", quote)) if p]


def quoted_in(item: Finding, text: str) -> bool:
    """指摘(item)の quotes が全部 text に在るか(quotes が無ければ真)。"""
    body = _squash(text)
    return all(p in body for p in quote_parts(item))


def finding_line(kind: Kind, item: Finding) -> str:
    """指摘 1 件の表示の行(人が読む。機械はこの行を読み直さない)。"""
    return "%s: %s%s%s" % (KINDS[kind], "(前の回) " if item.carried else "",
                           "(%s) " % CAUSES[item.cause] if item.cause else "", item.text)


def finding_lines(found: Findings, kind: Kind) -> list[str]:
    return [finding_line(kind, item) for item in found.by_kind(kind)]
