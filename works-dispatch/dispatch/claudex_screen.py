"""Claude Code の会話の画面（端末の口 herdr の read の字）から、入力フィールドに在る字を読む。入力フィールドの描き方（上下の罫線・頭の ❯・薄字の
候補）に縛られるのはこのファイルだけで、描き方が変わったら直すのもここだけ。純粋な関数で、外は呼ばない。claudex.py が名前を出し直す。
"""

from __future__ import annotations

import re


def _rule(x: str) -> bool:
    """会話の画面の横の罫線の行か（入力フィールドの上と下に引かれる「────」。上の罫線には部署の名前が入ることがある）。"""
    return x.count("─") >= 10


def input_box(screen: str | None) -> str | None:
    """会話の画面の入力フィールドの字（下から 2 本の罫線の間の行をつないだ物）。罫線が 2 本無ければ None（字を受けられる形でない）。"""
    lines = (screen or "").splitlines()
    rules = [i for i, x in enumerate(lines) if _rule(x)]
    if len(rules) < 2:
        return None
    return " ".join(" ".join(lines[rules[-2] + 1:rules[-1]]).split())


_ESC = re.compile(r"\x1b\[([0-9;:?<=>]*)[ -/]*([@-~])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|[\x0e\x0f]")


def _faint_after(sgr: str, faint: bool) -> bool:
    """SGR の制御の番号の並び sgr（; で区切った字）の後に、字が薄字か。faint はその前。"""
    codes = sgr.split(";")
    while codes:
        code = codes.pop(0)
        if code in ("38", "48", "58"):   # 色の指定の続き（5;n か 2;r;g;b）は薄字の 2 と読まない
            del codes[:2 if codes[:1] == ["5"] else 4]
        elif code in ("", "0", "22"):
            faint = False
        elif code == "2":
            faint = True
    return faint


def _solid(screen: str | None) -> list[tuple[str, str]]:
    """ANSI の画面の字を、行ごとに (制御の字を除いた字, そのうち薄字〔SGR 2〕でない字) の組にする。薄字は Claude Code が入力フィールドに
    出す次の文の候補と、空の入力フィールドの例の字（打てば消える。https://code.claude.com/docs/en/interactive-mode#prompt-suggestions ）。
    人が打った字と貼った字（[Pasted text …]）は薄字でない（2026-10-18 に claude を端末で起動して見た）。"""
    out, faint = [], False
    for line in (screen or "").splitlines():
        pieces, at = [], 0   # (字, 薄字か)
        for m in _ESC.finditer(line):
            pieces.append((line[at:m.start()], faint))
            at = m.end()
            if m.group(2) == "m":
                faint = _faint_after(m.group(1) or "0", faint)
        pieces.append((line[at:], faint))
        out.append(("".join(x for x, _ in pieces), "".join(x for x, dim in pieces if not dim)))
    return out


def typed(screen: str | None) -> str | None:
    """会話の画面（herdr.read の ansi の字）の入力フィールドに、人が打った字（薄字の候補と頭の ❯ を除く）。入力フィールドが空なら ""、
    罫線が 2 本無ければ None（字を受けられる形でない）。打ちかけの字を消さないための見分け（/clear・/exit・1 行を打つ前に見る）。
    2026-10-18 に my_notes の段取りで、入力フィールドの候補「消していいよ」を打ちかけと見て、区切りの /clear と起動し直しを 1 時間打たなかった。"""
    rows = _solid(screen)
    rules = [i for i, (x, _) in enumerate(rows) if _rule(x)]
    if len(rules) < 2:
        return None
    return " ".join(" ".join(x for _, x in rows[rules[-2] + 1:rules[-1]]).split()).lstrip("❯").strip()
