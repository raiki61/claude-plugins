"""会話の記録（Claude Code の transcript の JSONL）から、翻訳に渡す事実を出す。

この形は 2026-10-24 の Claude Code 2.1.310 の記録で確かめた物で、公式の文書に書かれた形ではない。
読めない行は数えて飛ばし、必要な値が 1 つも読めなければ TranscriptError。
"""
import json
import os
from typing import Optional, TypedDict, Union

# 記録の行のうち、読むフィールド。公式に決まった形ではないので、違う行は feed が例外を受けて飛ばす
_Usage = TypedDict("_Usage", {"input_tokens": Optional[int], "cache_read_input_tokens": Optional[int],
                              "cache_creation_input_tokens": Optional[int]}, total=False)
_Message = TypedDict("_Message", {"id": str, "model": object, "usage": _Usage})
_Row = TypedDict("_Row", {"type": str, "subtype": str, "querySource": str, "timestamp": str, "isSidechain": bool,
                          "message": _Message}, total=False)
# 記録から読めた事実（read。フィールドの意味もそこ）
Read = TypedDict("Read", {"skipped_lines": int, "model": str, "context_tokens": int, "after_write_tokens": int,
                          "after_read_tokens": int, "contexts_after_compact": list[int], "last_request_at": str}, total=False)


class TranscriptError(Exception):
    """記録を読めない。"""


def _context(usage: _Usage) -> int:
    return (int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
            + int(usage.get("cache_creation_input_tokens") or 0))


def _cache(usage: _Usage) -> tuple[int, int]:
    """(キャッシュに書いた量, 読んだ量)。書いた量にキャッシュに無い入力を含め、和が文脈になるようにする（compact の後の最初の要求が
    キャッシュに当たらなかったときに、compact の後の文脈を小さく見積もらない）。"""
    read = int(usage.get("cache_read_input_tokens") or 0)
    return _context(usage) - read, read


def _lines(path: Union[str, os.PathLike[str]]) -> list[bytes]:
    """記録を行に割って返す。開けなければ TranscriptError。"""
    try:
        # バイトのまま行に割る（bytes.splitlines は \n と \r だけで割る。str.splitlines は JSON の文字列の中の U+2028 などでも割る）。
        # 書き込み中の記録は最後で多バイトの字が切れていることがあるので、字への直しは行ごとにして、その行だけ飛ばす
        with open(path, "rb") as f:
            return f.read().splitlines()
    except OSError as e:
        raise TranscriptError("cannot open the transcript: %s" % e)


class _Scan:
    """記録の行を 1 行ずつ読んで溜める状態。"""

    def __init__(self) -> None:
        self.last_request_at: Optional[str] = None
        self.compacted = False
        self.responses: dict[str, tuple[str, int, tuple[int, int]]] = {}  # message.id → (model, 文脈, (書いた量, 読んだ量))。同じ id の行は内容のブロックごとで、最後の行を採る
        self.order: list[str] = [] # compact の後に出た id の順
        self.skipped = 0

    def feed(self, line: bytes) -> None:
        """1 行を読む。形の違う行は飛ばして数える。"""
        if not line.strip():
            return
        try:
            row: _Row = json.loads(line.decode("utf-8"))
            kind = row.get("type")
            if kind == "api-request":
                if row.get("querySource") == "repl_main_thread" and row.get("timestamp"):
                    self.last_request_at = row["timestamp"]
            elif kind == "system" and row.get("subtype") == "compact_boundary":
                self.compacted, self.responses, self.order = True, {}, []
            elif kind == "assistant" and not row.get("isSidechain"):
                self._response(row)
        except (ValueError, KeyError, TypeError, AttributeError):
            self.skipped += 1  # 形の違う行は飛ばして数える。出力の transcript.skipped_lines に出る

    def _response(self, row: _Row) -> None:
        """assistant の行の応答を溜める。"""
        msg = row["message"]
        ctx = _context(msg["usage"])
        if not isinstance(msg["model"], str):
            raise TypeError("model is not a string")
        if ctx > 0 and not msg["model"].startswith("<"):  # <synthetic> は実の応答ではない
            if msg["id"] not in self.responses:
                self.order.append(msg["id"])
            self.responses[msg["id"]] = (msg["model"], ctx, _cache(msg["usage"]))

    def result(self) -> Read:
        """溜めた物から出力の表を組む。何も読めなければ TranscriptError。"""
        responses, order = self.responses, self.order
        out: Read = {"skipped_lines": self.skipped}
        if order:
            model, ctx, _ = responses[order[-1]]
            out["model"], out["context_tokens"] = model, ctx
            if self.compacted:
                out["after_write_tokens"], out["after_read_tokens"] = responses[order[0]][2]
        # compact の直後に応答がまだ無いときも、直前の応答の値は捨てている（compact の前の文脈は古い）
        out["contexts_after_compact"] = [responses[i][1] for i in order]
        if self.last_request_at:
            out["last_request_at"] = self.last_request_at
        if not self.compacted and not ({"model", "last_request_at"} & set(out)):
            raise TranscriptError("no response, request or compact mark could be read from the transcript (skipped lines: %d)" % self.skipped)
        return out


def read(path: Union[str, os.PathLike[str]]) -> Read:
    """次の鍵を持つ表を返す（読めた物だけ）。

    model・context_tokens（最後の応答）、last_request_at（会話の本体の最後の要求の時刻）、after_write_tokens・after_read_tokens
    （最後の compact の後の最初の応答がキャッシュに書いた量と読んだ量。compact が無いか、その後に応答がまだ無ければ出さない）、
    contexts_after_compact（最後の compact の後の応答ごとの文脈。compact が無ければ全部）、skipped_lines。
    """
    scan = _Scan()
    for line in _lines(path):
        scan.feed(line)
    return scan.result()
