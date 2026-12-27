"""GitHub の GraphQL の答えを、読む入口で 1 度だけ直す型。/whose-turn・/catchup で共用。

答えの辞書の鍵（"createdAt" など）を読むのはここと、各コマンドの問いの隣に置いた読み（whose_turn_open・catchup_node）だけで、
判定と報告はフィールドで読む。どの問いも取る鍵の取り忘れは、使う所でなく読む入口で KeyError になり（取らない問いの在る鍵は .get で
読み、既定値になる）、フィールドの打ち間違いは型の検査（scripts/typecheck.sh）が止める。読みの形は「検証せずに解析する」（https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/ ）。

2 つのコマンドの問いは取るフィールドが違う。PR と issue のフィールドは、両方が取る物だけを Item と PullRequest に置き、片方だけが
取る物は、そのコマンドの型（継いだ型）に置く。入れ子の物（Comment・Review・Thread・Check・Event）は、片方だけが取るフィールドもここに置く。同じ値の書き方の違い（CheckRun と StatusContext・null と空の字）は、ここでそろえる。
"""

# shared-copy: attention/scripts/lib/ghnode.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/lib/ghnode.py、写しは works-dispatch/dispatch/vendor/whose-turn/lib/ghnode.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/lib/ghnode.py。

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Collection, Mapping
from typing import Any, Generic, NamedTuple, Optional, TypeVar

T = TypeVar("T")
Raw = Mapping[str, Any]  # 答えの JSON のオブジェクト 1 つ


class Repo(NamedTuple):
    """GitHub のリポジトリ 1 つ。持ち主と名前を別々の字で並べて渡すと、入れ替えても型の検査を通る。"""

    owner: str
    name: str

    @property
    def slug(self) -> str:
        """"owner/name" の字。"""
        return f"{self.owner}/{self.name}"


@dataclasses.dataclass(frozen=True)
class GraphError:
    """GraphQL のエラー 1 つ。"""

    kind: str   # type（NOT_FOUND など）
    code: str   # extensions の code（undefinedField など）
    field: str  # extensions の fieldName
    raw: Raw    # 止めるときに、そのまま見せる物


@dataclasses.dataclass(frozen=True)
class Answer:
    """GraphQL の答え 1 つ。"""

    data: Raw
    errors: tuple[GraphError, ...]

    def missing_only(self, fields: Collection[str]) -> bool:
        """エラーが全部、fields に挙げたフィールドをその GitHub が持たないこと（graphql-ruby の静的検証の
        undefinedField）か。真なら呼ぶ側は種別なしの問い合わせで取り直す——止めると、その GitHub では丸ごと走らない"""
        return bool(self.errors) and all(e.code == "undefinedField" and e.field in fields for e in self.errors)


@dataclasses.dataclass(frozen=True)
class Actor:
    """人・Bot・Team。退会済みの名義は null で返るので、Actor でなく None で持つ。"""

    kind: str                    # __typename。取らない所（種別の取れない GitHub の assignee など）は ""
    login: Optional[str] = None  # Team と、login を取らない Bot 宛の依頼は None
    slug: Optional[str] = None   # Team の org/slug（combinedSlug）


@dataclasses.dataclass(frozen=True)
class Conn(Generic[T]):
    """GraphQL の一覧（connection）。nodes は取れた分、total は GitHub に在る数（totalCount）。"""

    nodes: tuple[T, ...]
    total: int

    @property
    def missing(self) -> int:
        """取得の上限で取れなかった数"""
        return max(0, self.total - len(self.nodes))

    def keep(self, pred: Callable[[T], object]) -> Conn[T]:
        """条件に合う要素だけの一覧。

        total も一緒に減らす。取得上限の検査が total と件数の差で判定しているので、
        減らさないと落とした分がそのまま「上限に当たった」に化ける。"""
        kept = tuple(n for n in self.nodes if pred(n))
        return Conn(kept, self.total - (len(self.nodes) - len(kept)))


@dataclasses.dataclass(frozen=True)
class Comment:
    """本文のコメントか、レビューのスレッドの発言。"""

    author: Optional[Actor]
    at: str
    body: str
    id: str                # /catchup は取らない（""）
    pending: bool          # 未送信のレビューの発言（書いた本人にだけ見える）
    url: str
    commit: Optional[str]  # 発言を付けた時点の commit（originalCommit）。取らない所と、消えた commit は None


@dataclasses.dataclass(frozen=True)
class Review:
    """送ったレビュー。未送信（PENDING）の submitted_at は None。"""

    author: Optional[Actor]
    state: str
    submitted_at: Optional[str]
    body: str
    id: str                    # /catchup は取らない（""）
    created_at: Optional[str]  # /catchup は取らない
    commit: Optional[str]      # 提出した時の head


@dataclasses.dataclass(frozen=True)
class Opinion:
    """人ごとの最新の意見（latestOpinionatedReviews）。"""

    author: Optional[Actor]
    state: str


@dataclasses.dataclass(frozen=True)
class Thread:
    """レビューのスレッド。同じ中身の 2 本を取り違えないよう、比べるときは is で見る。"""

    resolved: bool
    outdated: bool
    path: str
    line: Optional[int]
    left: bool  # 削除された行への指摘（diffSide が LEFT）。line は base の版の行番号
    comments: Conn[Comment]


@dataclasses.dataclass(frozen=True)
class Check:
    """head のチェック 1 件。CheckRun（GitHub Actions など）と StatusContext（commit status）を同じ形で持つ。"""

    name: str              # CheckRun の name・StatusContext の context
    is_run: bool           # CheckRun か
    status: Optional[str]  # CheckRun の status（COMPLETED など）。/whose-turn は取らない
    result: str            # CheckRun の conclusion・StatusContext の state。まだ無ければ ""
    at: Optional[str]      # CheckRun の completedAt・StatusContext の createdAt。実行中の CheckRun は None
    url: str


@dataclasses.dataclass(frozen=True)
class Source:
    """参照（CrossReferencedEvent）の元の PR か issue。"""

    is_pr: bool
    number: int
    title: str
    state: str


@dataclasses.dataclass(frozen=True)
class Event:
    """履歴（timelineItems）の出来事 1 つ。"""

    kind: str                # __typename
    at: str                  # 時刻を取らない問い（/whose-turn の参照）では ""
    actor: Optional[Actor]   # した人。/whose-turn は取らない
    target: Optional[Actor]  # 依頼先（ReviewRequestedEvent）か、担当になった人（AssignedEvent）
    source: Optional[Source]


@dataclasses.dataclass(frozen=True)
class Size:
    """PR の規模。"""

    files: int
    additions: int
    deletions: int


@dataclasses.dataclass(frozen=True)
class Item:
    """PR と issue の、両方のコマンドが取るフィールド。"""

    number: int
    title: str
    url: str
    created_at: str
    body: str
    author: Optional[Actor]
    assignees: Conn[Optional[Actor]]
    kinds_unknown: bool  # assignee の種別が取れない GitHub（assignedActors がない）で取った物か
    comments: Conn[Comment]
    events: tuple[Event, ...]


@dataclasses.dataclass(frozen=True)
class PullRequest(Item):
    """PR の、両方のコマンドが取るフィールド。"""

    head_ref: str
    draft: bool
    decision: Optional[str]  # reviewDecision。レビューが 1 件もない間と、承認の規則がない base では None
    requests: Conn[Optional[Actor]]
    reviews: Conn[Review]
    opinions: Conn[Opinion]
    threads: Conn[Thread]
    checks: Optional[Conn[Check]]  # チェックが 1 本もない head では None
    size: Optional[Size]


# ---- 読み ------------------------------------------------------------------


def repo(slug: str) -> Repo:
    """"owner/name" の字。"""
    owner, name = slug.split("/", 1)
    return Repo(owner, name)


def answer(text: str) -> Answer:
    """gh api graphql の標準出力。エラーで data が null・無いときは空。"""
    raw = json.loads(text)
    return Answer(raw.get("data") or {}, tuple(_error(e) for e in raw.get("errors") or ()))


def _error(raw: Raw) -> GraphError:
    extensions = raw.get("extensions") or {}
    return GraphError(raw.get("type") or "", extensions.get("code") or "", extensions.get("fieldName") or "", raw)


def conn(raw: Optional[Raw], read: Callable[[Any], T]) -> Conn[T]:
    """一覧。取らなかった・null の一覧は空。totalCount を取らない一覧は、取れた数を総数とする。"""
    nodes = tuple(read(n) for n in (raw or {}).get("nodes") or ())
    return Conn(nodes, (raw or {}).get("totalCount", len(nodes)))


def actor(raw: Optional[Raw]) -> Optional[Actor]:
    """人・Bot・Team。退会済み（null）は None。"""
    if raw is None:
        return None
    return Actor(raw.get("__typename") or "", raw.get("login"), raw.get("combinedSlug"))


def oid(raw: Optional[Raw]) -> Optional[str]:
    """{oid} だけを取る commit。消えていれば None。"""
    return raw["oid"] if raw else None


def comment(raw: Raw) -> Comment:
    return Comment(author=actor(raw["author"]), at=raw["createdAt"], body=raw["body"] or "", id=raw.get("id") or "",
                   pending=raw.get("state") == "PENDING", url=raw.get("url") or "", commit=oid(raw.get("originalCommit")))


def review(raw: Raw) -> Review:
    return Review(author=actor(raw["author"]), state=raw["state"], submitted_at=raw["submittedAt"], body=raw["body"] or "",
                  id=raw.get("id") or "", created_at=raw.get("createdAt"), commit=oid(raw.get("commit")))


def opinion(raw: Raw) -> Opinion:
    return Opinion(actor(raw["author"]), raw["state"])


def thread(raw: Raw) -> Thread:
    return Thread(resolved=raw["isResolved"], outdated=bool(raw.get("isOutdated")), path=raw["path"], line=raw.get("line"),
                  left=raw.get("diffSide") == "LEFT", comments=conn(raw["comments"], comment))


def check(raw: Raw) -> Check:
    if "context" in raw:
        return Check(name=raw["context"], is_run=False, status=None, result=raw["state"] or "", at=raw.get("createdAt"),
                     url=raw.get("targetUrl") or "")
    return Check(name=raw["name"], is_run=True, status=raw.get("status"), result=raw["conclusion"] or "",
                 at=raw.get("completedAt"), url=raw.get("detailsUrl") or "")


def source(raw: Optional[Raw]) -> Optional[Source]:
    """参照の元。見えないリポジトリの物は番号を持たずに返るので None。"""
    if not raw or not raw.get("number"):
        return None
    return Source(raw["__typename"] == "PullRequest", raw["number"], raw.get("title") or "", raw.get("state") or "")


def event(raw: Raw) -> Event:
    return Event(kind=raw["__typename"], at=raw.get("createdAt") or "", actor=actor(raw.get("actor")),
                 target=actor(raw.get("requestedReviewer") or raw.get("assignee")), source=source(raw.get("source")))


def requested(raw: Raw) -> Optional[Actor]:
    """レビューの依頼（reviewRequests の 1 件）の依頼先。"""
    return actor(raw["requestedReviewer"])


def rollup(raw: Optional[Raw]) -> Optional[Conn[Check]]:
    """head の commit のチェックの束（statusCheckRollup）。"""
    return conn(raw["contexts"], check) if raw else None


def size(raw: Raw) -> Optional[Size]:
    if raw.get("changedFiles") is None:
        return None
    return Size(raw["changedFiles"], raw.get("additions", 0), raw.get("deletions", 0))


def item_fields(raw: Raw) -> dict[str, Any]:
    """Item の引数。継いだ型を作る読み（各コマンドの側）が、自分のフィールドと合わせて渡す。"""
    return {
        "number": raw["number"], "title": raw["title"], "url": raw["url"], "created_at": raw["createdAt"], "body": raw.get("body") or "",
        "author": actor(raw["author"]), "assignees": conn(raw["assignees"], actor), "kinds_unknown": False,
        "comments": conn(raw["comments"], comment),
        "events": conn(raw["timelineItems"], event).nodes,
    }


def pull_fields(raw: Raw, checks: Optional[Raw]) -> dict[str, Any]:
    """PullRequest の引数（Item の分も入る）。checks は head の commit の statusCheckRollup（在りかが問いごとに違う）。"""
    return {
        **item_fields(raw),
        "head_ref": raw["headRefName"], "draft": raw["isDraft"], "decision": raw["reviewDecision"],
        "requests": conn(raw["reviewRequests"], requested), "reviews": conn(raw["reviews"], review),
        "opinions": conn(raw["latestOpinionatedReviews"], opinion), "threads": conn(raw["reviewThreads"], thread),
        "checks": rollup(checks), "size": size(raw),
    }
