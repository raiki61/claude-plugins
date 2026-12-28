"""受信箱のログの行の語彙（種類の一覧 KINDS と、行が指すタスク番号 subject）と、1 行を型の決まった値 Row に読む入口（parse）。

ログの行は外から来る JSON で、書いた版が古い物も混ざる（フィールドが無い・to が知らせでは字で、頼みでは辞書）。行の形の違いを見分けるのは
ここだけにし、射影（taskcore/ledger）は Row だけを読む（Parse, don't validate:
https://lexi-lambda.github.io/blog/2019/11/05/parse-don-t-validate/ ）。形の外れた値（字のはずが数など）は、無いのと同じ None に読む。
"""

from __future__ import annotations

import typing

from taskcore import states

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.viewtypes import LogRow, RowParty
    from taskcore.wordtypes import AskStatus, Closing, RowKind

# ログの行の種類（kind）と、行が指すタスク番号を持つフィールド。None はタスクを指さない行（部署やツールの出来事）。
# 知らせ（to が字の行。宛先の待ち受けが拾う）の id は、どの種類でもタスクか足しの番号（リマインダーの知らせならリマインダーの番号。
# タスクを指さない知らせは None）
KINDS: dict[RowKind, typing.Literal["id", "ask"] | None] = {
    "ask": "id",          # 頼んだ（status: sent 届いた・queued 順番待ちに積んだ・failed 届かなかった）。cause は親のタスク
    "starting": "id",     # 部署を立ててこのタスクを渡し始めた（立てる前に書く「する」の行。立てた後の「した」は同じ番号の ask の行。startrows.py）
    "queued": "id",       # 知らせ: 順番待ちに積んだ
    "handed": "id",       # 待ち受けが順番待ちのタスクを部署の会話に渡した
    "held": "id",         # 待ち受けが渡さずに待った（detail に訳）
    "taken": "id",        # 順番待ちから取り出した（--take。その場で受けたなら動いている）
    "reordered": "id",    # 順番待ちの先頭に回した（--first）
    "withdrawn": "id",    # タスクを中止した（--withdraw。順番待ちに無い物は was に前の状態、why に訳）
    "forwarded": "id",    # 受けたタスク（id）を回して閉じた。child が回した先のタスク
    "deliver": "ask",     # 結果報告した（id は要約のファイルの番号、ask がタスク。for は回して閉じたタスクへの返し、parked は保留にしたタスクへの返し、
                          # status self は依頼元がこの部署自身で知らせずに閉じた）。知らせの行は id がタスク
    "note": "ask",        # 足した（id は足しの番号、ask がタスク）
    "say": None,          # タスクに結び付かない、返事の要らない知らせを送った（--say。id は知らせの番号で、タスクではない）
    "told": None,         # 待ち受けが知らせ（結果報告・足し・--say など）を会話に渡した（ids に知らせの番号の並び、names に待ち受けの宛先。nodes/wake.told_line）
    "waiting": "id",      # 部署がタスクを人の回答待ちと印した（--wait。why に訳。parked は --park で保留にして次のタスクを受けた）
    "resumed": "id",      # 人の文で回答待ちの印が外れた
    "nudged": "id",       # 止まった部署を動かした・動かせなかった（--nudge・--ask など。status と detail に結果と訳）
    "knot": "id",         # 回答待ちの輪をほどくため、輪のタスクを --take で回した
    "start": "id",        # 起動方法の有る受け持ちを起動した（--start・--due）
    "moved": None,        # 部署の会話を別のアカウントで起動し直した（--move）
    "followed": None,     # 待ち受けが always の部署の作業場をメインブランチの先頭へ進めた・進めなかった（detail に訳、next に順番待ちの先頭のタスク。wake_handoff.follow_main）
    "keepalive": None,    # 待ち受けが仕事の終わらない部署・窓口に keepalive を送った（ask に受けているタスク、sent に何回目か、
                          # tasks に待つ物〔裏の処理の id、受けたタスクの ask:<タスク番号>、出したタスクの child:<タスク番号>、保留のタスクの parked:<タスク番号>〕。
                          # 借りるか買うかの部品が答えたら spent に送った費用の累計〔ドル〕と reason に部品の訳、答えなければ limit に上限と
                          # fixed に答えない訳、読みの倍率の分からないモデルなら unpriced にその名前。compact に compact を打たなかった・打った訳〔部品の reason か聞けなかった訳〕。
                          # status stopped は止めた〔部品が buy と答えたか上限〕、skipped は送らなかった〔detail に訳〕、asked は keepalive の
                          # 代わりに compact の焦点を問うた、answered は問いへの答え〔answer〕を読んで部品に聞き直した、compacted は判断で
                          # compact を打った、compact-failed は判断で付けた compact の印を打てずに外した〔detail に訳〕。asked と compacted の
                          # 行で when が turn-end なのは、keepalive の時刻でなくターンの終わりの判断〔Warm._turn_end〕。answered の行の
                          # reply は問いへの答えの種類〔focus・skip・end・none〕、skipped の行の reply は読めなかった訳〔unreadable・
                          # interrupted〕。wake_warm.Warm・warm_for・consult_answer・compact_turn）。
                          # 機械が書くので、タスクの更新の時刻を進めない
    "compact": None,      # compact の判断と打った口（計画 docs/specs/2026-10-25-compact-restart-plan.md の 6 の足す 7）。status marked・declined は
                          # --compact が印を付けた・付けなかった〔worth・why・context・spent・compact_cost・reason〕、compacted は compact を
                          # 打った〔mouth が mark・keepalive・forced、focus は焦点付きか、when が turn-end ならターンの終わり〕。
                          # wake_compact.compact_log・compacts.compact_here。機械が書くので、タスクの更新の時刻を進めない
    "hopped": None,       # 前の版の待ち受けが、今入っている版の待ち受けに替わった（from・to に版の置き場。wake_wait.newer_self）
    "retired": None,      # 畳む部署を畳んだ（--retire）
    "retiring": None,     # 終わりの印の部署が裏の処理を残してターンを終えたので、待ち受けが畳むのを待った（status waiting）・猶予
                          # （wakestate.STOP_GRACE）を過ぎて会話ごと止めて畳んだ（status late）。tasks に残った裏の処理。wake_check.checker
    "call": None,         # 機械窓口のツールを呼んで片づいた（--call）。status failed はツールを走らせる場所を作れず走らせなかった（why に訳）
    "miss": None,         # 機械窓口のツールが片づかなかった
    "remind": None,       # リマインダーを立てた（--remind。id はリマインダーの番号で、タスクではない。taskcore/remind）
    "reminded": None,     # 見る時の来たリマインダーを担当者に知らせた（--due）
    "remind-done": None,  # リマインダーを閉じた（--remind-done）
    "settled": None,      # 持ち主が担当者の未解決の質問を閉じた（--settle。deliver に結果報告の番号、ask にタスク、n に閉じた問いの番号〔無ければ
                          # その結果報告の持ち主の問いの全部〕、why に訳。boardsettle.py）
    "goal": None,         # 目標を立てた・直した（--goal・--goal-set。id は目標の id〔g- と 16 進の 6 文字〕で、タスクではない。
                          # 同じ id の行を時刻の順に当て、行に在るフィールドだけ上書きする。parent が親の目標〔2 段まで〕。taskcore/goal）
    "goal_update": None,  # 目標の進みの一言（--goal-update。goal が目標の id、ask は任意で、どのタスクについての記録か。タスクの状態は変えない）
    "goal_link": None,    # タスクを目標に結んだ・外した（--ask … --under・--goal-link。ask がタスク、goal が目標の id か null〔外す〕。
                          # 1 つのタスクについては一番新しい行が効く。タスクの状態は変えない。taskcore/goal.links）
    "area": None,         # 領域（終わりの無い分類）を立てた・直した（--area-add・--area-set。id は領域の id〔a- と 16 進の 6 文字〕で、タスクでは
                          # ない。同じ id の行を時刻の順に当て、行に在るフィールドだけ上書きする。taskcore/area）
    "area_link": None,    # タスクを領域に結んだ・外した（--ask … --area・--area-link。ask がタスク、area が領域の id か null〔外す〕。
                          # 1 つのタスクについては一番新しい行が効く。タスクの状態は変えない。taskcore/area.links）
    "inherited": "id",    # 部署か窓口の受け持ちを移した（--handover）ときに、順番待ちか保留のまま後継へ移ったタスク 1 件（to が後継。handover に引き継ぎの id）
    "handover": None,     # 部署か窓口の受け持ちをほかの部署へ移した（--handover。status は started と done。nodes/handover.py）。
                          # 移すときに写し直した知らせの行は、元の行の種類のまま handover に引き継ぎの id、copied に元の行の鍵を持つ
    "claim": None,        # タスクを期限つきで取った・延ばした・外した（op が acquire・renew・release。id がタスク、claimant が取り手の名前の全体、
                          # fence が lease の番号。taskcore/claim）。延ばしのたびにタスクの更新の時刻を進めないよう、どのタスクにも結ばず、
                          # build の別の走査で id からタスクの lease だけを組み立てる
}


def subject(row: LogRow) -> AskId | None:
    """行が指すタスク番号（無ければ None）。"""
    kind = row.get("kind")
    field = KINDS.get(kind) if kind else None
    if isinstance(row.get("to"), str) or field == "id":   # 知らせの行は、どの種類でも id
        return row.get("id")
    return row.get("ask") if field else None


def party_of(value: RowParty | str | None) -> RowParty:
    """行の from・to・by・boss の値の、辞書の中身。字（知らせの宛先・受信箱のパスなど）と、無い物は空。"""
    return value if isinstance(value, dict) else {}


def took_here(row: LogRow) -> str | None:
    """taken の行が、部署の場所から打った --take でその場で受けた物（to が受けた部署の名前で、by に打った場所が在る）なら、その場所。ほかは None。"""
    to = row.get("to")
    return _text(party_of(row.get("by")).get("place")) or None if isinstance(to, dict) and "ask" not in to else None


class Party(typing.NamedTuple):
    """行の from・to・by・boss（だれが・どこで）。place は作業場のパス（to では path、ほかでは place に書いてある）。"""

    company: str | None = None
    name: str | None = None
    place: str | None = None


def placed(row: LogRow) -> str | None:
    """行 row が、指すタスク（id）を受けた（か、これから受ける）部署を決める行なら、その作業場のパス。ほかの行は None。決めるのは、宛先に届いた
    ask の行（status が failed でない物）と、後継へ移した inherited の行の to.path、待ち受けが渡した handed の行の place、その場で受けた
    taken の行の by.place。「どこで受けたか」を読む所（ledger.received_at・views）は、どれもこの決まりを使う。"""
    kind, to = row.get("kind"), row.get("to")
    if kind in ("ask", "inherited") and isinstance(to, dict) and row.get("status") != "failed":
        return _text(to.get("path")) or None
    if kind == "handed":
        return _text(row.get("place")) or None
    return took_here(row) if kind == "taken" else None


class Holder(typing.NamedTuple):
    """結果報告の未解決の質問 1 件の担当者の字と、担当者がタスクかリマインダーならその番号。"""

    holder: str | None
    ask: AskId | None


class Ask(typing.NamedTuple):
    """タスクを頼んだ行（知らせでない ask）。named は、親を書くフィールド cause が行に在るか（在って None は、親が無いと書いてある）。"""

    status: AskStatus | None = None
    title: str | None = None
    file: str | None = None
    sender: Party = Party()
    to: Party = Party()
    assignee: str | None = None
    named: bool = True
    cause: AskId | None = None
    causes: tuple[AskId, ...] = ()


class Received(typing.NamedTuple):
    """部署がタスクを受けた行。待ち受けが渡した（handed。name は行に無いので None）か、部署の場所から --take でその場で受けた（taken）。"""

    place: str | None
    name: str | None = None
    taken: bool = False


class Inherited(typing.NamedTuple):
    """順番待ちか保留のまま、後継の部署へ移った行（--handover）。to が後継。"""

    to: Party


class Waiting(typing.NamedTuple):
    """回答待ちにした行。parked は、保留にして（--park）次のタスクを受けられるようにしたか。"""

    why: str | None
    parked: bool = False


class Forwarded(typing.NamedTuple):
    """ほかの部署へ回して閉じた行。child が回した先のタスク、by が回した部署、boss が元のタスクの依頼元。"""

    child: AskId | None
    by: Party
    boss: Party


class Report(typing.NamedTuple):
    """依頼元へ届いた結果報告の行（知らせと、届かなかった物を除く）。holders は未解決の質問の担当者で、フィールドの無い古い行は None
    （そのときは raw〔元の行〕から要約のファイルを読む）。"""

    raw: LogRow
    holders: tuple[Holder, ...] | None


Body = typing.Union[Ask, Received, Inherited, Waiting, Forwarded, Report]   # 射影が読む種類ごとのフィールド


class Row(typing.NamedTuple):
    """タスクを指すログの行 1 つ。kind は種類（知らない種類の知らせの行なら None）、task はタスク番号、at は時刻、copied は引き継ぎで写し直した知らせか、end はその行がタスクを
    閉じるときの状態（states.closing）、body は種類ごとのフィールド（射影が読む種類だけ）。ログの全部の行を開くたびに読むので、
    作るのの速い NamedTuple にする（frozen の dataclass はフィールドごとに __setattr__ を通る）。"""

    kind: RowKind | None
    task: AskId
    at: float | None
    copied: bool
    end: Closing | None
    body: Body | None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _id_of(value: object) -> AskId | None:
    """行のフィールドのタスク番号。字でなければ None。"""
    text = _text(value)
    return None if text is None else typing.cast("AskId", text)


_ASKED: dict[object, AskStatus] = {"sent": "sent", "queued": "queued", "failed": "failed"}   # 行の字 → 閉じた型の字


def _party(value: object, place: str = "place") -> Party:
    if not isinstance(value, dict):
        return Party()
    return Party(_text(value.get("company")), _text(value.get("name")), _text(value.get(place)))


def holders_of(value: object) -> tuple[Holder, ...]:
    """担当者の並び（行の holders か、古い要約の文から読んだ物）。"""
    if not isinstance(value, list):
        return ()
    return tuple(Holder(_text(h.get("holder")), _id_of(h.get("ask"))) for h in value if isinstance(h, dict))


def _ask(row: LogRow) -> Ask | None:
    if isinstance(row.get("to"), str):
        return None
    causes = row.get("causes")
    return Ask(_ASKED.get(_text(row.get("status"))), _text(row.get("title")), _text(row.get("file")), _party(row.get("from")), _party(row.get("to"), "path"),
               _text(row.get("assignee")), "cause" in row, _id_of(row.get("cause")),
               tuple(c for c in causes if isinstance(c, str)) if isinstance(causes, list) else ())


def _handed(row: LogRow) -> Received:
    return Received(_text(row.get("place")))


def _taken(row: LogRow) -> Received | None:
    place = took_here(row)
    return Received(place, _text(party_of(row.get("to")).get("name")), taken=True) if place else None


def _inherited(row: LogRow) -> Inherited:
    return Inherited(_party(row.get("to"), "path"))


def _waiting(row: LogRow) -> Waiting:
    return Waiting(_text(row.get("why")), row.get("parked") is True)


def _forwarded(row: LogRow) -> Forwarded:
    return Forwarded(_id_of(row.get("child")), _party(row.get("from")), _party(row.get("boss")))


def _report(row: LogRow) -> Report | None:
    if isinstance(row.get("to"), str) or row.get("status") == "failed":
        return None
    holders = row.get("holders")
    return Report(row, holders_of(holders) if isinstance(holders, list) else None)


_BODIES: dict[RowKind, typing.Callable[[LogRow], Body | None]] = {
    "ask": _ask, "handed": _handed, "taken": _taken, "inherited": _inherited, "waiting": _waiting, "forwarded": _forwarded, "deliver": _report}


def parse(row: LogRow) -> Row | None:
    """ログの行 1 つを Row に読む。タスクを指さない行（部署やツールの出来事）は None。"""
    task = subject(row)
    if not isinstance(task, str) or not task:
        return None
    kind, at, shut = row.get("kind"), row.get("at"), states.closing(row)
    if kind not in KINDS:
        kind = None
    body = _BODIES.get(kind) if kind else None
    return Row(kind, task, at if isinstance(at, (int, float)) else None, bool(row.get("copied")), shut[1] if shut else None,
               body(row) if body else None)
