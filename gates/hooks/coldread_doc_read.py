"""coldread-gate.py の部品: 文書 1 本を読み手に読ませる。依頼文(スキルのフォルダの補足・抜き出しの補足)・読み手の起動・
指摘の文の形・読めなかった訳と、人が手で 1 本を読ませるコマンド(read_cmd)を持つ。"""
from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import time
import typing
from collections.abc import Sequence

from coldread_common import _lost
from coldread_findings import COLD_KINDS, demote, finding_lines, Findings, reader_schema, ReaderAuth, sort_findings
from coldread_verdict import BODY_MARK, COLD_PROMPT, DOC_ASK_NOTE, section
from coldread_reader import run_reader
from coldread_doc_state import DOC_READ_TIMEOUT
from coldread_doc_excerpt import DOC_FOCUS_NOTE


DOC_MODEL = os.environ.get("COLDREAD_DOC_MODEL", "haiku")
DOC_EFFORT = os.environ.get("COLDREAD_DOC_EFFORT", "high")
# スキルのフォルダの文書は、AI がそれより先に読む物を補足として添える。スキル(<プラグイン>/skills/<名前>/)を使う AI は SKILL.md を
# 先に読み、同じフォルダの別ファイル(references/*.md など)は SKILL.md が指す場面で開く(スキルの書き方の標準
# docs/standards/skill-authoring.md の決まり 3・4)。別ファイルを 1 本だけ読ませると SKILL.md で説明した語(機械・材料など)が取れず、
# SKILL.md を 1 本だけ読ませると指した別ファイルの中身が無いと詰まり、直すたびに別の所で詰まって --land が止まった(2026-10-18、
# attention の 3 本の分けで詰まり 7 → 19 件)。別ファイルには SKILL.md を前提として添える(標準では SKILL.md の本文は 500 行未満)。SKILL.md には
# 指した先の中身を添えず、指した先は開く場面で読む物だと言うだけにする: AI は別ファイルを開く前に SKILL.md で詰まるので、SKILL.md の語は
# SKILL.md の中で取れるかを今までどおり見る。中身まで添えると、12 本を指す SKILL.md(works-dispatch の dispatch)を 1 行直すだけで
# フォルダのほぼ全部を読ませ、抜き出しで縮めた意味が無くなる。前提は作業ツリーの今の中身
DOC_PREMISE_NOTE = ("補足: 本文は、AI が使う手順書(スキル)の別ファイル。AI はスキルの本文(SKILL.md)を先に読み、SKILL.md が指す場面で"
                    "この文書を開く。下の「前提」はその SKILL.md で、AI は読み終えている。SKILL.md で説明している語・手順は分かっているものとして読む。"
                    "前提への指摘は書かない。本文についてだけ報告する。\n\n")


PREMISE_MARK = "--- 前提: %s ---\n"
PREMISE_END = "--- 前提ここまで ---\n\n"
DOC_POINTED_NOTE = ("補足: 本文は、AI が使う手順書(スキル)の本文(SKILL.md)。本文が指す同じフォルダのファイル(%s)は、AI が本文の指す場面で"
                    "開いて読む物で、ここには添えていない。指した先の中身が本文に無いことは詰まりにしない。ただし、いつ開くか・何が入っているかが"
                    "本文から分からない指し方と、本文の語・手順が本文の中だけで取れない所は、今までどおり報告する。\n\n")


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def _skill_dir(full: str) -> str | None:
    """full を含むスキルのフォルダ(skills/<名前>/ で、名前が大文字小文字まで SKILL.md のファイルの在るフォルダ)。無ければ None。"""
    d = os.path.dirname(full)
    while True:
        if os.path.basename(os.path.dirname(d)) == "skills":
            try:
                if "SKILL.md" in os.listdir(d):
                    return d
            except OSError as exc:
                _lost("スキルのフォルダを読めない(%s。スキルの外の文書として読む)" % d, exc)
        if os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)


def skill_premise(path: str) -> str:
    """path がスキルのフォルダの文書なら、依頼文の本文の印の手前に足す補足(上の DOC_PREMISE_NOTE か DOC_POINTED_NOTE)。ほかは空。"""
    full = os.path.abspath(path)
    d = _skill_dir(full)
    skill = _read_text(os.path.join(d, "SKILL.md")) if d else None
    if d is None or skill is None:
        return ""
    rel = os.path.relpath(full, d).replace(os.sep, "/")
    if rel != "SKILL.md":
        return DOC_PREMISE_NOTE + PREMISE_MARK % "SKILL.md" + skill.rstrip("\n") + "\n" + PREMISE_END
    pointed = []
    for top, dirs, files in os.walk(d):
        dirs.sort()
        for name in sorted(files):
            r = os.path.relpath(os.path.join(top, name), d).replace(os.sep, "/")
            # パスとして書いた所だけ(references/a.md の a.md や、x.md を含む index.md には当てない)
            if r != "SKILL.md" and re.search(r"(?<![\w./-])" + re.escape(r) + r"(?![\w/-])", skill):
                pointed.append(r)
    return DOC_POINTED_NOTE % "・".join(pointed) if pointed else ""


def doc_prompt(body: str, focus: bool = False, premise: str = "") -> str:
    """読み手に渡す依頼文+本文。スキルのフォルダの補足(skill_premise)と、抜き出し(focus)なら読む範囲の補足を、本文の印の手前に足す。"""
    if not (focus or premise):
        return COLD_PROMPT + body
    return COLD_PROMPT[:-len(BODY_MARK)] + premise + (DOC_FOCUS_NOTE if focus else "") + BODY_MARK + body


def read_doc(text: str, focus: bool = False, premise: str = "", timeout: float = DOC_READ_TIMEOUT) -> Findings:
    """文書を 1 本、投稿と同じ観点(COLD_PROMPT)で読ませて、種類ごとの指摘を返す。答えの形が違えば例外。premise はスキルのフォルダの補足(skill_premise)。
    求めること・急ぐかの詰まりは止めない側に移す(DOC_ASK_NOTE)。"""
    found = sort_findings(run_reader(doc_prompt(text, focus, premise), reader_schema(COLD_KINDS),
                                     model=DOC_MODEL, effort=DOC_EFFORT, timeout=timeout), COLD_KINDS)
    return demote(found, lambda item: item.cause != "ask", DOC_ASK_NOTE)


DOC_FOCUS_MARK = "(書き換えたセクションだけを読んだ)"   # doc_feedback の 1 行目のパスの後ろに付ける印


def doc_feedback(path: str, found: Findings, focus: bool = False, carried: Sequence[str] = ()) -> str:
    """1 本の文書の指摘を、直してほしい順のセクションにする(詰まりも補完も前からの詰まりも無ければ空)。focus は書き換えた所だけを
    読ませたとき。carried はブランチのゲートで、メインブランチの版にも在ったので止めなかった詰まり。"""
    if not (found.stuck or found.guess or carried):
        return ""
    return "\n".join(filter(None, (
        "■ %s%s" % (path, DOC_FOCUS_MARK if focus else ""),
        section("詰まり(直す):", finding_lines(found, "stuck")),
        section("メインブランチの版にも在った詰まり(このブランチでは止めない。直すかは判断してよい):", carried),
        section("coldreader が推測で埋めた箇所(意図と違うなら直す):", finding_lines(found, "guess")),
        section("残った疑問(反映するかは判断してよい):", finding_lines(found, "question")),
    )))


def _down_reason(exc: BaseException) -> str:
    """読めなかった訳を、書き手に返す短い言葉にする。"""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "読み手が %d 秒で時間切れ" % exc.timeout
    if isinstance(exc, ReaderAuth):
        return "読み手の認証が切れたか使用枠が尽きた(%s)" % str(exc)[:120].replace("\n", " ")
    return "読み手を起動できなかった(%s)" % str(exc)[:80].replace("\n", " ")


class Reading(typing.NamedTuple):
    """文書 1 本の読みの結果。"""
    got: Findings | Exception   # 指摘か、読めなかった訳
    secs: float                 # かかった秒。docs.log に残し、次に重さを測れるようにする


def _timed_read(text: str, focus: bool, timeout: float, premise: str = "") -> Reading:
    """read_doc に、かかった秒を添える。例外も結果として返す。"""
    start = time.monotonic()
    got: Findings | Exception
    try:
        got = read_doc(text, focus, premise, timeout)
    except Exception as exc:
        got = exc
    return Reading(got, time.monotonic() - start)


def read_cmd() -> str:
    """知らせの文が人に打たせる、手で 1 本を読ませるコマンド(後ろに <パス> を足して打つ)。SKILL.md と同じく run-python.sh を
    通す。素の python3 は、Windows で python.org から Python を入れた機械では Microsoft Store へ誘う代わりの物に当たって終わる
    (終了の値 49。docs/trials/2026-10-26-cross-os.md・docs/standards/cross-os.md の決まり 1)。パスは / で書き、Git Bash でも
    そのまま打てる形にする。"""
    here = pathlib.Path(__file__).resolve().parent
    return "bash %s %s read" % (shlex.quote((here / "run-python.sh").as_posix()),
                                shlex.quote((here / "coldread-gate.py").as_posix()))
