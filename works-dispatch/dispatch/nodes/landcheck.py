#!/usr/bin/env python3
"""landcheck ノード: --land が部署に返す点検の文（赤の要点・ほかの部署の行を消す・受け持ちの外・検査の基準の緩み）と、その元になる読み取りを持つ。外に書かない。

決まりを読む・ゲートに出す・メインブランチへ入れるのは land.py、リベースは landrebase.py。入口の --land（landgate.py・landplace.py・landbatch.py）が呼ぶ。
"""

from __future__ import annotations

import fnmatch
import json
import re
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from companytypes import Skill
    from gittypes import Git
    from landtypes import Hunk, TakenLine

FAIL_LINES = 20  # 赤の要点に載せる記録の行数
ASK_CHARS = 2000  # 部署に渡す文の上限の字数
SHOWN = 5  # 知らせ（受け持ちの外・基準の緩み）に名前を並べる上限の件数


# エラーと警告の行の見分け方。警告を先に見る（「WARN ... error」は警告）。CI の「落ちた job」の行（ghx.run_failure）はどちらでもない行として、エラーの行の後ろに残す
WARN_LINE = re.compile(r"\s*(::)?warn(ing)?\b", re.I)
# 例外の名前（AssertionError・ValueError など）は大小の字を見て拾う
ERROR_LINE = re.compile(r"(?i:\b(errors?|fail(s|ed|ure)?|fatal|traceback)\b)|\w(Error|Exception)\b")


def _kind(line: str) -> typing.Literal["warn", "error"] | None:
    return "warn" if WARN_LINE.match(line) else "error" if ERROR_LINE.search(line) else None


def fail_points(lines: list[str], tail: int = FAIL_LINES) -> list[str]:
    """ローカルの検証の出力から要点の行を選ぶ: 終わりの tail 行と、それより前のエラーと警告の行（警告は red_text が数だけにする）。
    出力の終わりが警告の山でも、前に出たエラーの行を落とさないため（タスク e7c495）。"""
    lines = [x for x in lines if x.strip()]
    early = lines[:-tail] if len(lines) > tail else []
    return [x for x in early if _kind(x)] + lines[-tail:]


def red_text(branch: str, where: str, points: Iterable[str]) -> str:
    """赤のときに部署に渡す文。エラーの行を先に置き、エラーが在れば警告の行は数だけにし、残りの行はその後ろに元の順で置く。
    ASK_CHARS で切るのは後ろからなので、警告の山がエラーを押し出さない（Google の SRE 本の見張りの章。読まれない知らせは邪魔になる。タスク e7c495）。
    エラーの行が無いとき（警告を誤りとして止めるゲートなど）は、警告の行も元の順のまま残す。"""
    lines = [x.strip() for x in points if x.strip()]
    errors = [x for x in lines if _kind(x) == "error"]
    if errors:
        warned = sum(1 for x in lines if _kind(x) == "warn")
        rest = [x for x in lines if _kind(x) is None]
        lines = errors + ([f"警告の行 {warned} 本は省いた"] if warned else []) + rest
    body = " / ".join(lines)
    text = f"ゲート（{where}）が赤だったので、ブランチ {branch} をメインブランチに入れなかった。直して push し直し、--land を打ち直す。失敗の要点: {body}"
    return text[:ASK_CHARS]


TAKEN_SHOWN = 12   # 部署への知らせに並べる「消す行」の上限の数


def hunks(text: str | None, side: str = "new") -> dict[str, list[Hunk]]:
    """git diff -U0 の字を読み、{ファイルの名前: [(古い側の始まり, 数, 新しい側の始まり, 数, その hunk の行の並び)]} を返す。
    ファイルの名前は side が "new" なら新しい側の名前、"old" なら古い側の名前（名前を付け替えたファイルでは付け替える前の名前）。
    名前は hunk より前のヘッダーの行からだけ読む（hunk の中の「--- a/」「+++ b/」で始まる行は、消した行・足した行の中身）。
    「"」・「\\」・タブ・改行を含む名前は git が引用符で囲むので読めず、そのファイルは数えない。"""
    out: dict[str, list[Hunk]] = {}
    names: dict[str, str | None] = {"old": None, "new": None}
    cur: Hunk | None = None
    body = False
    for line in (text or "").splitlines():
        if line.startswith("diff --git "):
            a, sep, b = line[len("diff --git "):].partition(" b/")
            names, cur, body = {"old": a[2:] if sep and a.startswith("a/") else None, "new": b if sep else None}, None, False
        elif line.startswith("@@"):
            body, cur = True, None
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            name = names[side]
            if m and name is not None:
                cur = (int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1), [])
                out.setdefault(name, []).append(cur)
        elif body:
            if cur is not None and line[:1] in "+-":
                cur[4].append(line)
        else:
            _header_name(line, names)
    return out
# hunk より前のヘッダーの行の並び: (行の頭, names のどちら側か, 後ろのタブを外すか)

# hunk より前のヘッダーの行の頭 → (names のどちら側か, 頭の長さ, 後ろのタブを外すか)
_HEADERS = (("--- a/", "old", True), ("+++ b/", "new", True), ("rename from ", "old", False), ("rename to ", "new", False))


def _header_name(line: str, names: dict[str, str | None]) -> None:
    """hunk より前のヘッダーの行（--- a/・+++ b/・rename from・rename to）から、ファイルの名前を names に読む。
    新しいファイル（--- /dev/null）・消したファイル（+++ /dev/null）は diff --git の行の名前のまま。"""
    for head, side, strip_tab in _HEADERS:
        if line.startswith(head):
            name = line[len(head):]
            names[side] = name.rstrip("\t") if strip_tab else name   # 空白を含む名前の後には、git がタブを付ける
            return


def _added_lines(diff: str) -> dict[str, dict[int, str]]:
    """差分 diff が足した行 {パス: {足した側の行番号: 字}}。"""
    added: dict[str, dict[int, str]] = {}
    for path, hs in hunks(diff).items():
        nums = added.setdefault(path, {})
        for _, _, new_start, new_count, lines in hs:
            texts = [x[1:] for x in lines if x.startswith("+")]
            for i in range(new_count):
                nums[new_start + i] = texts[i] if i < len(texts) else ""
    return added


def taken(source: str, since: str, main: str, head: str, g: Git) -> list[TakenLine]:
    """since（部署がメインブランチを最後に知った位置）より後にメインブランチへ入った行のうち、部署のブランチ（main から head への差分）が消す行。
    [{path, line（main での行番号）, text, commit, subject}]。部署が前に読んだ中身を覚えたまま書き直すと、ほかの部署がその間に
    入れた行を消しても git の衝突にならず、ゲートの試験も通る（まっさらな環境での 2 回目の試しの 5）ので、行の出どころで見る。
    名前の付け替えは追う。部署のブランチがファイルの名前を替えたときは、main での古い名前と行番号で突き合わせるので、
    新しい名前へ運んだ行は消したと数えず、名前を替えたうえで本当に消した行だけが残る。"""
    added = _added_lines(g.diff_zero(source, since, main))
    out: list[TakenLine] = []
    for path, hs in hunks(g.diff_zero(source, main, head), side="old").items():
        if path not in added:
            continue
        for old_start, old_count, _, _, _ in hs:
            for n in range(old_start, old_start + old_count):
                if n in added[path]:
                    sha, subject = g.blame_line(source, main, path, n) or (None, None)
                    out.append({"path": path, "line": n, "text": added[path][n], "commit": sha, "subject": subject})
    return out


def taken_text(branch: str, since: str, hits: Sequence[TakenLine]) -> str:
    """部署に置く（ログの知らせ）、消す行の知らせ。"""
    shown = " / ".join(f"{h['path']}:{h['line']}「{' '.join(h['text'].split())[:60]}」（{(h['commit'] or '-')[:7]} "
                       f"{(h['subject'] or '')[:40]}）" for h in hits[:TAKEN_SHOWN])
    more = f" ほか {len(hits) - TAKEN_SHOWN} 行" if len(hits) > TAKEN_SHOWN else ""
    text = (f"ブランチ {branch} をメインブランチに入れる前に止めた。この部署がメインブランチを最後に知った後（{since[:7]}）にほかの部署がメインブランチへ入れた行を、"
            f"このブランチが消している: {shown}{more}。前に読んだ中身で書き直していないかを確かめ、その行を残す形に取り込み直して push し、"
            "--land を打ち直す。わざと消すなら --land <部署の名前> --keep-removal で入れる。")
    return text[:ASK_CHARS]


def _match(pattern: str, path: str) -> int | None:
    """受け持ちの paths の 1 件 pattern が path に当たれば、当たりの強さ（pattern の字数。長いほど細かい）。当たらなければ None。
    / で終わる pattern はフォルダ（その下の全部）、ほかは fnmatch の形（* は / もまたぐ）。"""
    if pattern.endswith("/"):
        return len(pattern) if path.startswith(pattern) else None
    return len(pattern) if fnmatch.fnmatchcase(path, pattern) else None


def owners(skills: Iterable[Skill], path: str) -> list[str]:
    """path を受け持つ受け持ちの名前の並び。paths が当たる受け持ちのうち、一番長い pattern で当たった物（CODEOWNERS と同じく、
    細かい決まりが勝つ）。同じ長さで当たった物は全部。どれにも当たらなければ空。"""
    best = -1
    out: list[str] = []
    for s in skills:
        for p in s.get("paths") or ():
            n = _match(p, path)
            if n is None or n < best:
                continue
            if n > best:
                best, out = n, []
            if s["name"] not in out:
                out.append(s["name"])
    return out


def outside(skills: Sequence[Skill], duty: Skill | None, changed: Iterable[str]) -> dict[str, list[str]] | None:
    """部署の受け持ち duty（[[skills]] の 1 件）の paths の外の、変えたファイル。{受け持ちの名前（複数なら・で結ぶ。どれにも当たらなければ ""）: [パス]}。
    duty に paths が無ければ None（照合しない。一度きりの直しや作業など、どこでも直す受け持ち）。"""
    if not duty or not duty.get("paths"):
        return None
    out: dict[str, list[str]] = {}
    for path in changed:
        who = owners(skills, path)
        if duty["name"] not in who:
            out.setdefault("・".join(who), []).append(path)
    return out


def outside_text(name: str, groups: Mapping[str, Sequence[str]]) -> str:
    """受け持ちの外のファイルの知らせ（止めない）。groups は outside の返す物。"""
    def files(xs: Sequence[str]) -> str:
        more = f" ほか {len(xs) - SHOWN} 件" if len(xs) > SHOWN else ""
        return "、".join(xs[:SHOWN]) + more
    lines = [f"- {who or '受け持ちの無いファイル（作業）'}: {files(xs)}" for who, xs in sorted(groups.items())]
    return (f"注記: 受け持ち「{name}」の paths の外のファイルを変えている（止めない。頼みで受け持ちの外を直したなら、結果報告に触った受け持ちの"
            f"名前を書く。頼んでいないなら、その受け持ちに --ask で頼む）:\n" + "\n".join(lines))


def _leaves(raw: object, head: tuple[str, ...] = ()) -> dict[tuple[str, ...], float]:
    """基準の JSON の数の葉を {キーの並び: 数}。表は下へたどり、数でない葉は外す。"""
    if isinstance(raw, dict):
        out: dict[tuple[str, ...], float] = {}
        for k, v in raw.items():
            out.update(_leaves(v, head + (str(k),)))
        return out
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return {head: raw}
    return {}


def loosened(path: str, old: str | None, new: str | None) -> str | None:
    """検査の基準のファイル path の、base の中身 old から head の中身 new への書き換えのうち、基準を緩める物（数が増えた・新しい項目）の知らせ。
    緩めていなければ None。どちらかが読めない JSON なら、読めないと言う知らせ（基準の書き換えを黙って通さない）。ファイルを消したときも知らせる。"""
    if old == new:
        return None
    if new is None:
        return f"{path} を消した"
    try:
        before = _leaves(json.loads(old)) if old is not None else {}
        after = _leaves(json.loads(new))
    except ValueError:
        return f"{path} を書き換えた（JSON として読めないので、緩めたかを照合していない）"
    rose = [(k, before.get(k), v) for k, v in after.items() if v > before.get(k, 0) or k not in before]
    if not rose:
        return None
    shown = "、".join(f"{' の '.join(k)} {'新規' if a is None else a}→{v}" for k, a, v in rose[:SHOWN])
    more = f" ほか {len(rose) - SHOWN} 件" if len(rose) > SHOWN else ""
    return f"{path} で {len(rose)} 件緩めた（{shown}{more}）"


def loosened_text(hits: Iterable[str]) -> str:
    """基準を緩める書き換えの知らせ（止めない。--land の出力に必ず出す）。hits は loosened の返した文の並び。"""
    return ("注記: 検査の基準を緩める書き換え（--update など）が入っている。結果報告の決め手に、何を緩めたかと理由を書く:\n"
            + "\n".join(f"- {h}" for h in hits))
