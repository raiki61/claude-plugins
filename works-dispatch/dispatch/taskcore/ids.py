"""タスク番号・会話の id・ペインの id。どれも実行時は字で、型の検査だけが別の物として見る（引数の並びの取り違えを見つける）。

外の JSON（会話の一覧・端末の一覧・フックの入力）と受信箱のログから来る値は、その形（TypedDict）のフィールドの型が付ける。ここの名前で包むのは、
番号を新しく作る所と、コマンドの引数・環境変数・worktree の属性のように、形の無い字から取る所だけ。受信箱のパスは logs.InboxDir。
フックの起動で読むファイルは、読む本数を増やさないように、包む代わりに typing.cast で型だけを付ける（import-lines.toml の線）。
"""

from __future__ import annotations

import typing

AskId = typing.NewType("AskId", str)          # 受信箱のログの行の番号。タスク番号・結果報告・足し（inboxio.new_id が作る字）と、目標・領域の行の id
SessionId = typing.NewType("SessionId", str)  # Claude Code の会話の id
PaneId = typing.NewType("PaneId", str)        # 端末（herdr）のペインの id
JobId = typing.NewType("JobId", str)          # 裏の会話の短い id（`claude agents --json` の id。会話の id の頭の 8 字と同じ字だった）
TalkId = JobId | SessionId                     # 裏の会話か手前の会話を消す・写すときの id（裏の会話なら短い id、手前の会話なら会話の id）
