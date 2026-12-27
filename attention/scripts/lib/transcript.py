"""Claude Code の会話の記録（`<設定のフォルダ>/projects/<置き場>/<session id>.jsonl`）を読む共通部。
/what-am-i-doing が使う。

記録の形と置き場の名前の作り方はハーネスの持ち物で、公開の約束がない。ほかに読む口がないので読むが、
読み方はここに 1 つだけ置く（docs/standards/machine-readable-values.md の「直さないと決めたもの」）。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import pathlib
import re
from collections.abc import Mapping
from typing import Literal, NamedTuple, Optional, Union

# Bash の中身から「区切りになる操作」を拾う。全部のコマンドを並べても追いつく助けにならないので、
# 後から見て節目と分かるものだけキーを付ける。キーは言語に依らない値で、表示の語は LANDMARK_LABELS から引く
Landmark = Literal["commit", "push", "rebase", "pr_create", "review_comment", "ci", "test"]
LANDMARKS: tuple[tuple[re.Pattern[str], Landmark], ...] = (
    (re.compile(r"\bgit\s+commit\b"), "commit"),
    (re.compile(r"\bgit\s+push\b"), "push"),
    (re.compile(r"\bgit\s+rebase\b"), "rebase"),
    (re.compile(r"\bgh\s+pr\s+create\b"), "pr_create"),
    (re.compile(r"\bgh\s+(pr\s+(review|comment)|api\s+\S*/(comments|reviews))"), "review_comment"),
    (re.compile(r"\bgh\s+run\s+(watch|view)\b"), "ci"),
    (re.compile(r"tests?/run\.sh|\bpytest\b|\bnpm\s+test\b|\bunittest\b"), "test"),
)
LANDMARK_LABELS: dict[Landmark, str] = {"commit": "コミット", "push": "push", "rebase": "rebase", "pr_create": "PR 作成",
                   "review_comment": "レビュー・コメント", "ci": "CI 確認", "test": "テスト実行"}


# user の行の promptSource（その発言の出どころ）。人が打ったものと、人でないもの（`claude -p` と SDK の sdk・
# ハーネスが差し込む system）を分ける。どちらにもない値は、Claude Code が足した新しい種類として数えて出す——
# 黙ってどちらかに混ぜると、人の発言が落ちても数が減るだけで誰も気づかない（2026-10-19、
# suggestion_accepted〔出された提案の文を人が受けて送ったもの〕を知らずに 6 件落としていた）。
# 2026-10-19 に 5 つのアカウントの直近 3 日の記録で見た値は、この 5 つだけ
HUMAN_SOURCES = frozenset({"typed", "queued", "suggestion_accepted"})
OTHER_SOURCES = frozenset({"sdk", "system"})


@dataclasses.dataclass(frozen=True)
class Record:
    """会話の記録の 1 行。"""

    kind: object           # type（user・assistant・ai-title など）
    timestamp: object
    title: str | None      # aiTitle
    prompt_source: object  # promptSource の生の値。ない行は None
    content: object        # message.content


def record(raw: object) -> Record | None:
    """json.loads した 1 行を Record に。object でない行は None。"""
    if not isinstance(raw, dict):
        return None
    message, title = raw.get("message"), raw.get("aiTitle")
    return Record(kind=raw.get("type"), timestamp=raw.get("timestamp"), title=str(title) if title else None,
                  prompt_source=raw.get("promptSource"),
                  content=message.get("content") if isinstance(message, dict) else None)


def prompt_source(src: object) -> Optional[Literal["human", "other", "unknown"]]:
    """user の行の出どころのキー。unknown は知らない値、None は promptSource がない。"""
    if src is None:
        return None
    if src in HUMAN_SOURCES:
        return "human"
    return "other" if src in OTHER_SOURCES else "unknown"


def unknown_sources_note(counts: Mapping[str, int]) -> str | None:
    """知らない promptSource の値の注記の文。counts は値ごとの件数で、空なら None。"""
    if not counts:
        return None
    return ("会話の記録に、知らない promptSource（発言の出どころ）の値があった: "
            + "・".join(f"{k} {n} 件" for k, n in sorted(counts.items()))
            + "。人の発言かどうか決められないので、人の発言に数えていない")


def content_text(content: object) -> str | None:
    """行の message.content から人に見える文字。文字列はそのまま、塊の並びは text の塊を改行でつなぐ（空の塊は飛ばす）。
    ツールの結果（tool_result の塊を持つ user の行）と、文字列でも並びでもない物は None。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and b.get("text"))


def timestamp(raw: object) -> dt.datetime | None:
    """記録の timestamp（ISO 8601。末尾は Z）を時刻帯付きの datetime に。文字列でない・読めないなら None。"""
    if not isinstance(raw, str):
        return None
    try:
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def landmarks(command: object) -> list[Landmark]:
    """コマンドの文字列に当たる区切りのキー（LANDMARKS の順）。文字列でなければ空。"""
    if not isinstance(command, str):
        return []
    return [key for rx, key in LANDMARKS if rx.search(command)]


def project_folder(config: pathlib.Path, cwd: object) -> pathlib.Path:
    """cwd の記録の置き場。session id がないときと、同じ id の記録が複数あるときの絞り込みに使う。

    実物は英数字以外を全部 `-` に替えた名前（例: `/Users/me/.herdr/wt` → `-Users-me--herdr-wt`）。
    `/` だけを替えていたとき、`.herdr` を含む作業場で記録が見つからなかった（2026-10-19）。長いパスは名前が
    切り詰められて合わないので、session id が取れる所ではまず名前に依らずに探す（transcript_path）。"""
    return config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


class Found(NamedTuple):
    """記録の実体と、読む人に添える注記（なければ None）。"""

    path: pathlib.Path
    note: str | None


class NotFound(NamedTuple):
    """記録が見つからない訳。"""

    why: str


def transcript_path(config: pathlib.Path, session_id: str | None, cwd: object) -> Union[Found, NotFound]:
    """記録の実体を探す。

    session id が取れれば、置き場の名前を自分で作らずに `projects/*/<id>.jsonl` を探す
    （graphloops の rules/research-loop.py の transcript_path と同じ形）。見つからなくても
    最新の記録へは倒さない——並んだ会話の別の記録を、この会話のものとして見せてしまう。
    session id が取れないときだけ、cwd の置き場の最新を出し、そう出したと注記する。"""
    if session_id:
        hits = sorted(config.glob(f"projects/*/{session_id}.jsonl"))
        if len(hits) == 1:
            return Found(hits[0], None)
        if not hits:
            return NotFound(f"{config}/projects/*/{session_id}.jsonl に記録がない")
        # 同じ id が 2 つの置き場にあるのは、記録を写したときくらい。cwd の置き場のものなら選べる
        mine = [h for h in hits if h.parent == project_folder(config, cwd)]
        if len(mine) == 1:
            return Found(mine[0], None)
        return NotFound("session id の記録が {} 件あり、どれか決められない（{}）".format(
            len(hits), "、".join(str(h) for h in hits)))
    folder = project_folder(config, cwd)
    files = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    if not files:
        return NotFound(f"{folder} に記録がない（CLAUDE_CODE_SESSION_ID もない）")
    return Found(files[-1], "CLAUDE_CODE_SESSION_ID がないので、この作業場の最新の記録を出した"
                            "（並んだ会話があれば、別の会話の記録かもしれない）")
