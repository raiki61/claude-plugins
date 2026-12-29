"""部署と窓口の属性（worktree ごとの git の設定 `company.<名前>`）を、読んだ入口で直す型 Attrs。

git の設定から読んだ物は {名前: 値} の dict で来る（gitattrs.worktree_attrs）。入口（wiring.Ports.attrs と placeattrs.read）がここの
Attrs に直し、中のコードはフィールドで読む。名前を打ち間違えると、dict の get のように「無い」と読まれず、その場で例外になる。

- 名前の `-` は、フィールドでは `_`（company.boss-inbox は boss_inbox）。値はどれも文字列で、無ければ None。中身の読み方（JSON の並び・時刻・
  番号など）は、その属性を持つモジュールが決める（在りかはフィールドの横に書く）。
- 書く側（provision.mark）には、書く属性だけの dict を {`-` の名前: 値} で渡す。値が None の名前は消す、という決まりが要るので、型にしない。
"""

import dataclasses
from typing import TYPE_CHECKING, Any, Callable, Dict, Mapping, Optional

if TYPE_CHECKING:
    from taskcore.ids import AskId, JobId, PaneId, SessionId
    from taskcore.logs import InboxDir


def _field(name: str) -> str:
    return name.replace("-", "_")


@dataclasses.dataclass(frozen=True)
class Attrs:
    """1 つの場所の部署の属性。何も書かれていなければ偽（部署でも窓口でもない場所）。"""

    # 部署そのもの（deptstart・desks・reorg が書く）
    name: Optional[str] = None
    role: Optional[str] = None
    lifecycle: Optional[str] = None       # gitattrs.PERSISTENT・EPHEMERAL
    fresh: Optional[str] = None           # タスクごとに会話を空にする部署
    base: Optional[str] = None            # ブランチを作った元の commit
    config: Optional[str] = None          # dispatch の設定のフォルダ
    gh_user: Optional[str] = None
    former_names: Optional[str] = None    # gitattrs.former_names
    inherited: Optional[str] = None       # gitattrs.inherited

    # 会話（会話の始まりのフックと --move が書き直す）
    session: "Optional[SessionId]" = None
    job: "Optional[JobId]" = None
    account: Optional[str] = None
    pid: Optional[str] = None             # 窓口だけ（gitattrs.DESK_ONLY）
    model: Optional[str] = None
    effort: Optional[str] = None
    blocked_start: Optional[str] = None   # provision.BLOCKED_START

    # 受けているタスクと依頼元
    ask: "Optional[AskId]" = None
    ask_digest: Optional[str] = None
    delivered: "Optional[AskId]" = None
    delivered_to: Optional[str] = None    # deliver.DELIVERED_TO
    claim: Optional[str] = None           # taskclaim.ATTR
    parked: Optional[str] = None          # deliver.parked_of
    waiting: "Optional[AskId]" = None         # deliver.WAITING
    waiting_why: Optional[str] = None     # deliver.WAITING_WHY
    boss: Optional[str] = None
    boss_session: "Optional[SessionId]" = None
    boss_account: Optional[str] = None
    boss_pane: "Optional[PaneId]" = None
    boss_inbox: "Optional[InboxDir]" = None

    # 会話の区切りと起動し直し（wakenames.py が名前と意味を持つ）
    rest: Optional[str] = None
    compact: Optional[str] = None
    compact_focus: Optional[str] = None
    cleared: Optional[str] = None
    typed: Optional[str] = None
    reloaded: Optional[str] = None        # nodes/refresh.py の ATTR
    finished: Optional[str] = None
    retire_kept: Optional[str] = None
    bare_start: Optional[str] = None
    launched: Optional[str] = None
    launching: Optional[str] = None
    restarting: Optional[str] = None
    restart_kept: Optional[str] = None
    move_to: Optional[str] = None
    move_kept: Optional[str] = None
    move_skipped: Optional[str] = None
    move_failed: Optional[str] = None
    limit_hold: Optional[str] = None

    # main に入れる・畳む・一覧を開く回が覚えておく物
    landed: Optional[str] = None
    behind: Optional[str] = None          # 本社だけ
    fold_told: Optional[str] = None       # leftovers.FOLD_TOLD
    fold_tried: Optional[str] = None      # leftovers.FOLD_TRIED
    opened: Optional[str] = None
    sent_at: Optional[str] = None         # catchup_sent.py
    sent_head: Optional[str] = None
    sent_via: Optional[str] = None
    review_asked_at: Optional[str] = None  # catchup_ask.py
    review_ask: "Optional[AskId]" = None

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> "Attrs":
        """{名前: 値} から。知らない名前（前の版が書いた物・人が足した物）は落とす。空の値は無いと同じ。"""
        return cls(**{_field(k): v for k, v in raw.items() if _field(k) in cls.__dataclass_fields__ and v})

    def __bool__(self) -> bool:
        return bool(self.raw())

    def raw(self) -> Dict[str, str]:
        """在る属性だけの {`-` の名前: 値}（provision.mark に渡す形）。"""
        return {f.name.replace("_", "-"): getattr(self, f.name) for f in dataclasses.fields(self) if getattr(self, f.name)}

    def value(self, name: str) -> Optional[str]:
        """`-` の名前で 1 つ読む（名前が定数や並びで来る所のため）。知らない名前は AttributeError。"""
        got: Optional[str] = getattr(self, _field(name))
        return got

    def over(self, changes: Mapping[str, Any]) -> "Attrs":
        """changes（`-` の名前 → 値。None は消す）を重ねた物。provision.mark で書いた後に、読み直さずに今の値を持つ（読み直したときと同じく、
        知らない名前は落とす）。"""
        return Attrs.of({**self.raw(), **changes})


NONE = Attrs()

Reader = Callable[[str], Attrs]   # 場所（cwd）の属性を読む口。既定は placeattrs.read
