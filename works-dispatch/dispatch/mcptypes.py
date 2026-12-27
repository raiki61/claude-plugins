"""MCP の stdio のサーバー（mcp_stdio.py）が持ち回る値の形: ツールの表と、要求の params と引数。要求は MCP のクライアントが送る JSON。

どれも実行時は普通の dict で、ここは型だけを持つ。
"""

from __future__ import annotations

import typing


class ToolSpec(typing.TypedDict):
    """ツール 1 つの表。inputSchema は JSON Schema で、中身の形はここでは決めない。"""

    name: str
    need: str
    read_only: bool
    description: str
    inputSchema: dict[str, object]


class RpcParams(typing.TypedDict, total=False):
    """要求の params のうち読むフィールド。値はクライアントが何を入れてもよいので、使う所で形を見る。"""

    protocolVersion: object
    name: object
    arguments: object


class ToolArgs(typing.TypedDict, total=False):
    """ツールの引数のうち読むフィールド。値の形は使う所か受け口の層が見る。"""

    id: object
    task: object
    text: object
    claimant: object
    ttl_seconds: object
    fence: object
