"""判断の記録。JSONL を 1 行足し、大きくなったら古い物を 1 つだけ残して切る。足す所は中身を問わない。

結果の行（scene が outcome）は、前に記録した判断の鍵（key）に、実際に払った額と選ばなかった手の見積もりを結ぶ。
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NotRequired, Optional, TypedDict, Union, cast

from .core import InputError, _number

MAX_BYTES = 10 * 1024 * 1024
KEY_CHARS = 200   # 鍵の字数の上限（呼ぶ側の識別の字で、長い文を入れる所ではない）

PathLike = Union[str, "os.PathLike[str]"]
# 確かめた後の結果の 1 件（check_outcome。フィールドの意味もそこ）
Outcome = TypedDict("Outcome", {"key": str, "paid": float, "alternative": NotRequired[Optional[float]],
                                "detail": NotRequired[dict[str, Any]]})


def _old(p: Path) -> Path:
    return p.with_name(p.stem + ".1" + p.suffix)


def append_record(path: PathLike, row: Mapping[str, object], max_bytes: int = MAX_BYTES) -> Optional[str]:
    """row を 1 行足す。成功なら None、書けなければ訳の文を返す（判断は止めない）。

    max_bytes を超えていたら、名前を `<名前>.1<拡張子>` に替えて新しく始める（古い 1.1 は消える）。
    """
    p = Path(path)
    try:
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > max_bytes:
            # 並行して呼ばれると、別の呼び出しが先に切った新しい記録を古い物として動かしうる。ロックは持たない
            # （記録は失っても判断に響かない）
            os.replace(p, _old(p))
        with p.open("a", encoding="utf-8") as f:
            f.write(line)
    except (OSError, TypeError, ValueError) as e:
        return "cannot write the record: %s" % e
    return None


def _instant(text: str) -> Optional[datetime]:
    """ISO 8601 の日時の字を時刻に読む（Z と +09:00 の時差・秒の有無・日付だけのどれでも）。時差の無い値は UTC と読む（記録の ts は
    UTC）。読めなければ None。"""
    try:
        t = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def read_records(path: Optional[PathLike], since: Optional[str] = None, until: Optional[str] = None) -> Iterator[dict[str, Any]]:
    """記録の行を古い順に返す（切った古い物 `<名前>.1<拡張子>` が先）。since ≤ ts < until の行だけ（字の並びでなく日時として比べる。
    読み方は _instant）。since・until が日時として読めなければ、何も返さずに InputError。読めない行と ts の無い行・ts を日時として
    読めない行は飛ばす。ファイルが無いか path が None なら何も返さない。"""
    bounds = []
    for name, text in (("since", since), ("until", until)):
        t = _instant(text) if text is not None else None
        if text is not None and t is None:   # 空の字も読めない値として断る
            raise InputError("--%s must be an ISO 8601 date and time such as 2026-10-30T00:00:00Z: %r" % (name, text))
        bounds.append(t)
    return _rows(Path(path), *bounds) if path is not None else iter(())


def _rows(p: Path, since: Optional[datetime], until: Optional[datetime]) -> Iterator[dict[str, Any]]:
    for f in (_old(p), p):
        try:
            data = f.read_bytes()
        except FileNotFoundError:  # noqa: S112 前の版のファイルが無ければ飛ばす
            continue
        for line in data.splitlines():
            try:
                # 字の読みは行ごと（書きかけで多バイト字の途中で切れた行も、その行だけ飛ばす。UnicodeDecodeError も ValueError）
                row = json.loads(line.decode("utf-8"))
            except ValueError:  # noqa: S112 書きかけの行は飛ばす（上の注記）
                continue
            ts = row.get("ts") if isinstance(row, dict) else None
            t = _instant(ts) if isinstance(ts, str) else None
            if t is None or (since and t < since) or (until and t >= until):
                continue
            yield row


def check_key(key: object, error: Callable[[str], Exception] = InputError) -> str:
    """判断と結果を結ぶ鍵（1〜KEY_CHARS 字の字。中身は問わない）を確かめて返す。違えば error（呼ぶ側の誤りの型。省けば InputError）。"""
    if not isinstance(key, str) or not 0 < len(key) <= KEY_CHARS:
        raise error("key must be a string of 1 to %d characters" % KEY_CHARS)
    return key


def check_outcome(item: object) -> Outcome:
    """結果の 1 件を確かめて返す。key（判断に渡した鍵）・paid（選んだ手で実際に払った額）は要る。alternative（選ばなかった手の
    見積もり。null は見積もれない）・detail（呼ぶ側の表。中は問わない）は省ける。ほかの鍵は InputError。"""
    if not isinstance(item, dict):
        raise InputError("an outcome must be a JSON object")
    unknown = sorted(set(item) - {"key", "paid", "alternative", "detail"})
    if unknown:
        raise InputError("unknown keys in an outcome: %s" % ", ".join(unknown))
    check_key(item.get("key"))
    _number("paid", item.get("paid"))
    if item.get("alternative") is not None:
        _number("alternative", item["alternative"])
    if "detail" in item and not isinstance(item["detail"], dict):
        raise InputError("detail must be a JSON object")
    return cast(Outcome, item)
