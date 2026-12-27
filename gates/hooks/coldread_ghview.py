"""coldread-gate.py の部品: 画面の材料として gh から取る JSON の形。REST(`gh api`)と GraphQL(`gh … view --json`)は同じ物を違う鍵で返すので、
ここで 1 度だけ同じ型に直し、画面を組む側(coldread_screen)は、どちらから来たかを見ずにフィールドで読む。"""
from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any


def _str(raw: Mapping[str, Any], *keys: str) -> str:
    """keys のうち最初に在る空でない値の字。無ければ ""。"""
    return next((str(raw[k]) for k in keys if raw.get(k)), "")


@dataclasses.dataclass(frozen=True)
class Comment:
    """issue・PR の会話のコメントか、PR のレビューの指摘 1 件。"""
    id: object
    login: str               # 分からなければ ?
    created: str             # 書いた時刻(ISO 8601)
    body: str
    reply_to: object = None  # 返信なら元の指摘の id
    thread_url: str = ""     # 付いている issue・PR の API の URL(REST だけ)
    path: str | None = None  # 指摘の付いたファイルと行と差分
    line: object = None
    hunk: str = ""

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Comment:
        return cls(raw.get("id"), _str(raw.get("user") or raw.get("author") or {}, "login") or "?", _str(raw, "created_at", "createdAt"),
                   _str(raw, "body"), raw.get("in_reply_to_id"), _str(raw, "issue_url", "pull_request_url"),
                   raw.get("path"), raw.get("line") or raw.get("original_line"), _str(raw, "diff_hunk"))

    def thread_number(self) -> str:
        """付いている issue・PR の番号。答えに載っていなければ ValueError。"""
        number = self.thread_url.rstrip("/").rsplit("/", 1)[-1]
        if not number:
            raise ValueError("コメントの答えに、付いている issue・PR の URL が無い")
        return number


def _state(raw: Mapping[str, Any]) -> str:
    """画面に出す状態の綴り。REST(issues/pulls: state・draft・merged・pull_request.merged_at)と
    gh view(state=OPEN/MERGED/CLOSED・isDraft)の両方の形を読み、小文字に揃える。"""
    if raw.get("merged") or (raw.get("pull_request") or {}).get("merged_at"):
        return "merged"
    if raw.get("draft") or raw.get("isDraft"):
        return "draft"
    return (_str(raw, "state") or "?").lower()


def file_paths(raw: list[Mapping[str, Any]] | None) -> list[str]:
    """変更ファイルの一覧(REST は filename、gh view は path)のパス。"""
    return [path for path in (_str(f, "filename", "path") for f in raw or []) if path]


def compared_files(raw: Mapping[str, Any]) -> list[str]:
    """2 つのブランチの比べ(REST の compare)の、変更ファイルのパス。"""
    return file_paths(raw.get("files"))


@dataclasses.dataclass(frozen=True)
class Item:
    """issue・PR 1 件。取った口に無いフィールドは空。"""
    number: str
    title: str
    body: str
    state: str
    url: str
    is_pr: bool               # REST の issues の答えが PR の物か(gh view の答えでは分からず偽)
    files: list[str]
    comments: list[Comment]   # 古い順

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Item:
        comments = raw.get("comments")   # gh view はコメントの並び、REST は数
        return cls(_str(raw, "number"), _str(raw, "title"), _str(raw, "body"), _state(raw), _str(raw, "url"), bool(raw.get("pull_request")),
                   file_paths(raw.get("files")), [Comment.of(c) for c in comments] if isinstance(comments, list) else [])


@dataclasses.dataclass(frozen=True)
class RepoInfo:
    """リポジトリの名前(owner/repo)と既定のブランチ。"""
    name: str | None
    default_branch: str | None

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> RepoInfo:
        return cls(_str(raw, "nameWithOwner") or None, _str(raw.get("defaultBranchRef") or {}, "name") or None)
