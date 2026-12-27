"""coldread-gate.py の部品: 読み手(claude -p --output-format json)が標準出力に返す JSON の読み。答え(structured_output)と、記録に残す
使用量の数だけを取り出す。JSON の鍵で引くのはここだけで、中のコードは ReaderResult のフィールドで読む。"""
from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Iterable, Mapping
from typing import Any, Union

from coldread_findings import ReaderShape

Meter = Union[int, float, None]   # 使用量の数。欠測は None


def _dict_or_empty(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _meter_number(value: object) -> Meter:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 and (not isinstance(value, float) or math.isfinite(value)) else None


def _meters(raw: Mapping[str, Any], names: Iterable[str]) -> dict[str, Meter]:
    return {name: _meter_number(raw.get(name)) for name in names}


def _token_meters(usage: Mapping[str, Any]) -> dict[str, Meter]:
    """答えの usage のトークンの数(欠測は None)。"""
    output = _meter_number(usage.get("output_tokens"))
    # API の推論量は output_tokens に含まれる。CLI の result の内訳を使い、無ければ欠測。
    thinking = _meter_number(_dict_or_empty(usage.get("output_tokens_details")).get("thinking_tokens"))
    return {**_meters(usage, ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")),
            "thinking_tokens": thinking,
            "nonthinking_output_tokens": output - thinking if output is not None and thinking is not None and output >= thinking else None,
            **_meters(_dict_or_empty(usage.get("cache_creation")), ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"))}


def _model_meters(models: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """答えの modelUsage の、モデルごとのトークンの数と費用(欠測は None)。"""
    names = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "costUSD")
    return {name: {**_meters(v, names), "costBasis": "list" if v.get("costBasis") == "list" else None}
            for name, v in models.items() if isinstance(v, dict)}


@dataclasses.dataclass(frozen=True)
class ReaderResult:
    """読み手の 1 回の答え。読めなかった回は全部が欠測(既定の値)。"""
    error: str | None = None                # 読み手がエラーを返したときの訳
    output: dict[str, Any] | None = None    # structured_output。形は依頼した schema しだいなので、受けた側が読む
    model_usage: object = None              # modelUsage の生の値(check_model が、どのモデルで走ったかを見る)
    session_id: str | None = None
    models: Mapping[str, Mapping[str, Any]] = dataclasses.field(default_factory=lambda: _model_meters({}))
    usage: Mapping[str, Meter] = dataclasses.field(default_factory=lambda: _token_meters({}))
    num_turns: Meter = None
    total_cost_usd: Meter = None

    @classmethod
    def of(cls, raw: str) -> ReaderResult:
        """標準出力の字から。JSON の object でなければ ReaderShape。"""
        try:
            got = json.loads(raw)
        except ValueError:
            raise ReaderShape("JSON でない: %r" % raw[:150])
        if not isinstance(got, dict):
            raise ReaderShape("JSON の object でない: %r" % raw[:150])
        error = None
        if got.get("is_error") or got.get("subtype", "success") != "success":
            error = "読み手がエラーを返した(%s): %r" % (got.get("subtype"), str(got.get("result"))[:150])
        output, session = got.get("structured_output"), got.get("session_id")
        return cls(error, output if isinstance(output, dict) else None, got.get("modelUsage"),
                   session if isinstance(session, str) and session else None,
                   _model_meters(_dict_or_empty(got.get("modelUsage"))), _token_meters(_dict_or_empty(got.get("usage"))),
                   _meter_number(got.get("num_turns")), _meter_number(got.get("total_cost_usd")))


def reader_reply(raw: str) -> tuple[dict[str, Any], ReaderResult]:
    """claude -p --output-format json の出力の (structured_output, 読んだ全部)。形が違えば ReaderShape。

    **形が違う答えを「指摘ゼロ」と読まない。** 認証落ちは終了コード 0 で返ることがある(2026-09-15 に実測: 素で起動した
    claude が『Failed to authenticate: OAuth session expired …』の 1 行を標準出力に・終了コード 0 で返した)。
    JSON の形では is_error と result に出るので、それを見て止める。"""
    got = ReaderResult.of(raw)
    if got.error is not None:
        raise ReaderShape(got.error)
    if got.output is None:
        raise ReaderShape("structured_output が無い: %r" % raw[:150])
    return got.output, got


def check_model(used: object, model: str, note: str | None) -> None:
    """読み替えを外した回の答えの modelUsage(used)が、頼んだモデル(Claude)で走った印か。違えば ReaderShape(note は採った認証の段)。
    外し損ねて読み替えの先で読んだ回を通さない。読み替えていない回には当てない(Bedrock の ID は claude- で始まらない)。"""
    if not (isinstance(used, dict) and used and any(model in name for name in used)
            and all(name.startswith("claude-") for name in used)):
        raise ReaderShape("%s で走った印が無い(modelUsage: %r)(認証: %s)" % (model, used, note))
