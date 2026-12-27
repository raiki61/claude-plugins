"""coldread-gate.py の部品: 投稿のゲートの書き直しの回の記録と、読み手に読ませる本文の選び。本文の指紋(fingerprint)・
書き手と投稿先の組ごとの前の回の記録(load_round・save_round・drop_round)・読む本文の選び(_Picked)。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import NoReturn, Protocol

from coldread_lib import read_dict, remove_file, write_private
from coldread_common import _lost, DENY_STREAK_WINDOW, Fingerprint, STATE_DIR, Target
from coldread_dispatch import owner_view, sent_digests
from coldread_classify import DISPATCH_SUB
from coldread_screen import Dest
from coldread_body import Analysis
from coldread_log import GATE_VERSION, same_post
from coldread_findings import Findings, ReaderShape
from coldread_verdict import allow, Round
from coldread_doc_state import _remember
from coldread_postnotes import OWNER_NOTE
from hook_input import ShortSid

FP_SIZE = 16       # 本文の指紋(MinHash)の数。log に本文を写さずに「同じ投稿の書き直しか」を比べるため
_FP_SALTS = [int(hashlib.sha256(b"coldread-fp-%d" % i).hexdigest()[:16], 16) for i in range(FP_SIZE)]
_MASK64 = (1 << 64) - 1


def fingerprint(text: str) -> Fingerprint:
    """本文の指紋(5 字の断片の MinHash を 16 個、16 進 64 字)。本文を復元できない形で、書き直しの近さだけを比べる。"""
    t = re.sub(r"\s+", " ", text.strip())
    shingles = {t[i:i + 5] for i in range(max(1, len(t) - 4))}
    hs = [int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big") for s in shingles]
    mins = (min((((h ^ salt) * 0x9E3779B97F4A7C15) & _MASK64) for h in hs) >> 48 for salt in _FP_SALTS)
    return Fingerprint("".join("%04x" % m for m in mins))


# 書き直しの回の記録。前の回の本文と指摘を、書き手(session)と投稿先の組ごとに 1 つ持つ(2 回目からの読み手に渡すため)。
# 本文を持つので log には書かず、組ごとの小さなファイルにして、通ったら消し、DENY_STREAK_WINDOW を過ぎた物は書くときに消す。
ROUND_DIR = os.path.join(STATE_DIR, "rounds")
# 前の回の記録を引き継ぐ本文の近さ(指紋 16 個中の一致数。推定の Jaccard ≥ 0.5)。続けて止まった数(FP_SAME)より厳しくする——
# 引き継ぐと書き換えていない所の新しい気づきで止めなくなるので、同じ宛先への別の投稿(見出しだけ共通の PR の型など)を
# 書き直しと取り違えると、別の投稿の検査が甘くなる。半分を超えて書き換えた本文は、1 回目として全体を読む
ROUND_SAME = 8


def _pair_key(session: ShortSid, target: Target) -> str:
    return hashlib.sha256(("%s\0%s" % (session, target)).encode("utf-8")).hexdigest()


def _round_path(session: ShortSid, target: Target) -> str:
    return os.path.join(ROUND_DIR, _pair_key(session, target)[:32] + ".json")


def load_round(session: ShortSid, target: Target, fp: Fingerprint) -> Round | None:
    """同じ投稿の前の回の記録(save_round が書いた物)。無い・古い・別の版の・本文が似ていない(別の投稿)なら None。"""
    prev = read_dict(_round_path(session, target)) or {}
    at, body, number = map(prev.get, ("t", "body", "round"))
    try:
        found = Findings.of(prev.get("found"), ())
    except ReaderShape:
        return None
    if not (isinstance(at, (int, float)) and isinstance(body, str) and isinstance(number, int)):
        return None   # 壊れた記録は無いものとして、1 回目の読み方に戻る
    if time.time() - at > DENY_STREAK_WINDOW or prev.get("v") != GATE_VERSION or not same_post(fp, prev.get("fp"), ROUND_SAME):
        return None   # 別の版の回は続けて止まった数にも足さない(deny_streak)ので、ここでも 1 回目から読み直す
    return Round(number, body, found)


def save_round(session: ShortSid, target: Target, fp: Fingerprint, this: Round) -> None:
    try:
        os.makedirs(ROUND_DIR, exist_ok=True)
        now = time.time()
        for name in os.listdir(ROUND_DIR):
            path = os.path.join(ROUND_DIR, name)
            try:
                if now - os.path.getmtime(path) > DENY_STREAK_WINDOW:
                    os.remove(path)
            except OSError:  # noqa: S110
                pass   # 消せない古い記録が 1 つ在っても、この回の記録は書く
        write_private(_round_path(session, target), json.dumps(   # 本文を持つので本人だけが読める
            {"round": this.number, "t": now, "v": GATE_VERSION, "fp": fp, "body": this.body, "found": this.found.raw()}, ensure_ascii=False))
    except OSError as exc:
        _lost("回の記録を書けない", exc)   # 記録できなくても検査は続く(次の回が 1 回目の読み方に戻るだけ)


def drop_round(session: ShortSid, target: Target) -> None:
    remove_file(_round_path(session, target), _lost, "回の記録を消せない")   # 1 回目で通った投稿は記録が無い


class Stopper(Protocol):
    """投稿を止める・記録する口(coldread_post の _Post)。"""

    def record(self, text: str) -> None:
        """判定の 1 行を記録に残す。"""

    def stop(self, kind: str, message: str) -> NoReturn:
        """訳 message を添えて止める。"""


class _Picked:
    """読み手に読ませる本文の選び。結果報告(peers)は AI の会話どうしの文なので、持ち主に向けた問いだけを長さにかかわらず
    文脈ゼロで読む(owner_view)。送った要約は、読み手を走らせたかにかかわらず通すときに覚える(sent。送った後に直せない指摘を
    出さない。タスク 5bb988)。"""

    owner_only: bool   # 読むのが持ち主への問いだけか。ここから下の 4 つは stop_or_pass が決める
    body: str          # 代表の本文
    text: str          # 読み手に渡す字
    fp: Fingerprint    # text の指紋

    def __init__(self, analysis: Analysis) -> None:
        self.analysis = analysis
        self.peers = [b for b in analysis.candidates if self._peer(b)]
        self.owner_text = "".join(owner_view(b) for b in self.peers)
        self.bodies = [b for b in analysis.candidates if not self._peer(b) and len(b.strip()) >= 200]

    def _peer(self, b: str) -> bool:
        return all((call.sub or ())[:1] == (DISPATCH_SUB,) for call in self.analysis.calls if b in call.candidates)

    def sent(self) -> None:
        """送った要約の中身を、読んだ物として覚える。"""
        _remember([d for b in self.peers for d in sent_digests(b)])

    def stop_or_pass(self, post: Stopper) -> None:
        """読む本文が無ければ通し、外に出す本文と持ち主への問いが同居すれば止める。どちらでもなければ、読む本文を決める。"""
        bodies, owner_text, peers = self.bodies, self.owner_text, self.peers
        if bodies and owner_text:
            # 読み手は 1 回に 1 つの読み方(画面か文脈ゼロ)で読むので、外に出す本文と持ち主への問いを 1 回にまとめない
            post.stop("mixed",
                      "外部投稿ゲート: gh の投稿と、持ち主への問いを持つ結果報告(--deliver)が同じコマンドに在る。"
                      "別々のコマンドに分けて再実行すること(それぞれを読む)。\n" + OWNER_NOTE)
        if not bodies and not owner_text:
            if peers:
                post.record("allow\t%d\tpeer" % max(map(len, peers)))
            self.sent()
            allow()
        # 複数の本文が同居するときは最長を代表として読ませる(全部読ませると読み役の回数と
        # 待ち時間が本文の数だけ増える)。取りこぼしの受容は gates/README.md「Reach of the net (honest limits)」
        self.owner_only = not bodies
        self.body = max([b for b in peers if owner_view(b)] if self.owner_only else bodies, key=len)
        self.text = owner_text if self.owner_only else self.body
        self.fp = fingerprint(self.text)

    def target_and_dest(self) -> tuple[Target, Dest | None]:
        """(投稿先の記録の名前, 画面を引く宛先)。投稿先の解釈で例外が出てもゲートを落とさない(落ちるとフックのクラッシュ=
        無検査で通る)。解釈できないときは文脈ゼロ側(厳しい側)へ倒れる。"""
        try:
            return self.analysis.target_of(self.body)
        except Exception:
            return Target("-"), None
