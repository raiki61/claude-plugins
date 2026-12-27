#!/usr/bin/env python3
"""coldread ゲートの試験で、読み役の代役(COLDREAD_READER_CMD)が返す答えを組む。

ゲートは読み役を claude -p --output-format json --json-schema で起動し、答えの structured_output を読む
(docs/standards/machine-readable-values.md の決まり 1)。代役も同じ形を標準出力に出す。標準入力は読まない
(依頼文を見る代役は、自分で読んでからこれを呼ぶ)。

使い方:
  coldread-reply.py [KIND[/CAUSE][+carried][+unsure]=TEXT[::QUOTE...] ...]   指摘の答え(引数なしは指摘ゼロ。:: の後ろは quotes の要素)
  coldread-reply.py --verdicts [N=old|new|still|fixed ...]  比べる係(OLD/NEW)・問い直す係(STILL/FIXED)の答え
  coldread-reply.py --error MESSAGE                      is_error の答え(認証切れの形)
KIND は stuck・echo・question・guess・redundant、CAUSE は word・referent・flow・ask。
止める種類(stuck・echo)には sure(読み手が解けないと言い切った印)を true で付ける。+unsure なら false にする
(ゲートは書き直しの 2 回目から sure の付いた物だけで止める。試験の多くは 2 回目からも止まる読み手を模すので、既定は true)。
"""
import json
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


def finding(arg: str) -> dict[str, object]:
    head, sep, text = arg.partition("=")
    if not sep:
        sys.exit("coldread-reply: KIND=TEXT の形でない: %r" % arg)
    head, *marks = head.split("+")
    if set(marks) - {"carried", "unsure"}:
        sys.exit("coldread-reply: 知らない印: %r" % arg)
    kind, _, cause = head.partition("/")
    text, *quotes = text.split("::")
    item: dict[str, object] = {"kind": kind, "text": text}
    if quotes:
        item["quotes"] = quotes
    if cause:
        item["cause"] = cause
    if "carried" in marks:
        item["carried"] = True
    if kind in ("stuck", "echo"):
        item["sure"] = "unsure" not in marks
    return item


def reply(args: list[str]) -> dict[str, object]:
    """引数の並び(頭の使い方の形)から、claude -p --output-format json と同じ形の答えを組む"""
    if args[:1] == ["--error"]:
        return {"type": "result", "subtype": "success", "is_error": True, "result": " ".join(args[1:])}
    if args[:1] == ["--verdicts"]:
        pairs = [a.partition("=") for a in args[1:]]
        out = {"verdicts": [{"n": int(n), "verdict": v} for n, _, v in pairs]}
    else:
        out = {"findings": [finding(a) for a in args]}
    return {"type": "result", "subtype": "success", "is_error": False,
            "result": json.dumps(out, ensure_ascii=False), "structured_output": out}


def encoded(args: list[str]) -> bytes:
    """reply の答えの UTF-8 の bytes(Windows の stdout の code page に依らせない。ゲートは UTF-8 strict で読む)"""
    return json.dumps(reply(args), ensure_ascii=False).encode("utf-8") + b"\n"


if __name__ == "__main__":
    sys.stdout.buffer.write(encoded(sys.argv[1:]))
