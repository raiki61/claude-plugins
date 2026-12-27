"""部署ごとの順番待ち（受信箱の queue/<場所の鍵>/<タスク番号>.json）: 積む・並べる・探す・書き換える・渡す間だけ手元に取る・消す・移す。
積まれた件を変える入口は edit・hold・pull・move だけで、どれも 1 つの錠（changing）の中で今の件を読み直してから変える。

どの段で処理が落ちても、件は消えない: 渡す間の件は消さずに手元の置き場（held/）へ rename し、渡し終えてから消す（hold）。渡す前に処理が
落ちれば、次に順番待ちを読む処理が元の場所へ戻す（_reclaim）。形は Redis の reliable queue（取った物を処理中の並びへ移し、済んだら消す。
https://redis.io/docs/latest/commands/lmove/ ）と同じで、戻す時を時間切れでなく錠で決める（持つ処理が落ちれば OS が錠を外す）。
渡すかどうかの決めは持たない（nodes/wake.py の watch と wake_check.py）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import typing

from kit import filex
import wakenames

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from taskcore.ids import AskId
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from waketypes import ItemNote


class _Ident(typing.TypedDict):
    id: AskId


_More = typing.TypedDict("_More", {
    "to": str,                                    # 宛先（「会社/名前」）
    "file": "str | None",                         # タスクの本文のファイル
    "line": str,                                  # 会話に渡す 1 行
    "required": "list[str]",                      # 結果報告に要る項目
    "digest": str,                                # 同じ中身のタスクを 2 度積まないための、本文の要約値
    "marks": "dict[str, str | None]",             # 受けた部署の属性に書く物（依頼元など。`-` の名前 → 値）
    "at": float,                                  # 積んだ時刻
    "from": str,                                  # 頼んだ側の名前
    "title": "str | None",
    "front": float,                               # 先頭に回した時刻（--first）
    "added": "list[str]",                         # 後から打った足しの行（--note）
    "notes": "list[ItemNote]",                    # 後から打った足しの控え
}, total=False)


class Item(_Ident, _More):
    """順番待ちの 1 件（ファイルの JSON の物）。id のほか（_More）は、積んだ版と後から足した物によって無いことがある。

    積む側も渡す側も辞書のまま読み書きし、知らないフィールドも落とさずに書き戻す（edit・hold・move）ので、値を包み直さない TypedDict にする
    （実行時は普通の dict と同じで、フィールドの名前は型の検査 scripts/typecheck.sh が見る）。"""


class Found(Item):
    """順番待ちから読んだ 1 件。path は読んだファイルで、取る・戻す・移すときに使う（ファイルには書かない）。"""

    path: str


Change = typing.Callable[[Item], Item]   # 今の件の中身（path は無い）を受けて、書き換えた中身を返す


@dataclasses.dataclass(frozen=True)
class Spot:
    """1 つの部署の順番待ちと待ち受けの控えの置き場。会社の受信箱 inbox と、部署の作業場の git の場所 place で決まり、片方だけでは
    どこも指さない。"""
    inbox: InboxDir
    place: GitDir

    @classmethod
    def of(cls, inbox: InboxDir | None, place: GitDir | None) -> Spot | None:
        """両方そろえば置き場、片方でも引けていなければ None。"""
        return cls(inbox, place) if inbox and place else None

    def queued(self) -> list[Found]:
        """この部署の順番待ちの並び（queued）。"""
        return queued(self.inbox, self.place)


HELD_DIR = "held"   # 受信箱の下の、渡す間だけ手元に取った件の置き場。名前は <場所の鍵>-<タスク番号>.json


def queue_dir(inbox: InboxDir, place: GitDir) -> str:
    return os.path.join(inbox, wakenames.QUEUE_DIR, wakenames.key(place))


def queued(inbox: InboxDir, place: GitDir) -> list[Found]:
    """その場所の順番待ちの並び（渡す順。各件に path を添える）。先頭に回した件（front に回した時刻）が、新しく回した物から先に
    並び、ほかは積んだ順。"""
    return listed(queue_dir(inbox, place))


def _item(path: str) -> Found | None:
    """順番待ちの 1 件のファイルを読む。無ければ None。読めない・JSON の物でなければ、標準エラーに知らせて None（積むのは
    filex.replace なので書きかけは無く、読めないのは壊れた物。黙って飛ばすと、そのタスクが順番待ちからも --todo からも消えて見える）。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except FileNotFoundError:
        return None   # 読む間にほかが取った
    except (OSError, ValueError) as e:
        filex.warn(f"注記: 順番待ちの {path} が読めない（{e}）。このタスクを飛ばした。直すか、要らなければ消す")
        return None
    if not isinstance(got, dict):
        filex.warn(f"注記: 順番待ちの {path} が JSON の物でない（{type(got).__name__}）。このタスクを飛ばした。直すか、要らなければ消す")
        return None
    return typing.cast(Found, {**got, "path": path})


def listed(d: str) -> list[Found]:
    """順番待ちの置き場 d（queue/<場所の鍵>）の並び（queued と同じ順）。"""
    _reclaim(typing.cast("InboxDir", os.path.dirname(os.path.dirname(d))))
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except FileNotFoundError:
        return []
    out = [x for x in (_item(os.path.join(d, n)) for n in names) if x]
    out.sort(key=_order)
    return out


def _order(q: Found) -> tuple[int, float]:
    """渡す順の鍵。先頭に回した件（front に回した時刻）が、新しく回した物から先に並ぶ。ほかは同じ鍵で、並べ替えの前の順（ファイルの名前の順）のまま。"""
    front = q["front"] if "front" in q else None
    return (0, -float(front)) if isinstance(front, (int, float)) else (1, 0)


def _bare(item: Item) -> Item:
    """件の、ファイルに書く中身（path を除く）。"""
    return typing.cast(Item, {k: v for k, v in item.items() if k != "path"})


def find(inbox: InboxDir, ask_id: AskId) -> Found | None:
    """受信箱のどれかの順番待ちに積まれたタスク番号 ask_id の件（path を添える）。無ければ None。"""
    _reclaim(inbox)
    return _look(inbox, ask_id)


def _look(inbox: InboxDir, ask_id: AskId) -> Found | None:
    """find の、今の順番待ちを探すだけの段。"""
    root = os.path.join(inbox, wakenames.QUEUE_DIR)
    try:
        keys = sorted(os.listdir(root))
    except OSError:
        return None
    for k in keys:
        got = _item(os.path.join(root, k, f"{ask_id}.json"))
        if got:
            return got
    return None


def inbox_of(item: Found) -> InboxDir:
    """件のファイル（<受信箱>/queue/<場所の鍵>/<タスク番号>.json）から、その受信箱。"""
    return typing.cast("InboxDir", os.path.dirname(os.path.dirname(os.path.dirname(item["path"]))))   # 芯を起動で読まない


@contextlib.contextmanager
def changing(inbox: InboxDir) -> typing.Iterator[None]:
    """受信箱 inbox の順番待ちの錠を持つ。積まれた件を書き換える・取る・移す・戻すのは、どれもこの錠の中でする（edit・hold・pull・move）。
    持つ間に、ほかの道が同じ件を書き換えることは無い。件を読むだけの道（queued・find）は取らない（書き込みは差し替えなので、書きかけは見えない）。

    部署の錠（wakemark.ask_lock）とは別の物: 部署の錠は 1 つの部署の属性と受けているタスクを守り、件を書き換える道の一部（--withdraw・--first・
    --note）は取らない。両方を取るときは、部署の錠を先に取る。この錠を持ったまま、この錠を取る関数を呼ばない（同じ処理の中でも待ち合う）。"""
    with filex.lock(os.path.join(inbox, wakenames.QUEUE_DIR + filex.LOCK_SUFFIX)):
        yield


def edit(item: Found, change: Change) -> Found | None:
    """find か queued で見つけた件を、その場で書き換える（並びの場所は変わらない）。change は、錠の中で読み直した今の件を受けて、新しい中身を
    返す。見つけた後にほかが取ったか移していれば、change を呼ばずに None。書き換えた件を返す。

    見つけた時の中身を書き戻さないので、見つけてから書くまでの間にほかが足した物は消えず、取った件は戻らない。形はデータベースの
    SELECT … FOR UPDATE と同じ（ほかの書き換えを待ち、今の行を返す。消えていれば返さない。
    https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-ROWS ）。"""
    with changing(inbox_of(item)):
        return _rewrite(item["path"], change)


def _rewrite(path: str, change: Change) -> Found | None:
    """錠の中で、path の今の件を読んで change の返す中身に書き換える（edit と move の共通の段）。無ければ None。"""
    now = _item(path)
    if now is None:
        return None
    body = change(_bare(now))
    filex.write_json(path, body)
    return typing.cast(Found, {**body, "path": path})


def pull(item: Found) -> Found | None:
    """find か queued で見つけた件を、順番待ちから消す（中止）。消した時の中身を返す（見つけた後にほかが足した物も入る）。ほかが先に
    取っていれば None。部署に渡す件は、これでなく hold で取る（消してから渡し終えるまでに落ちると、件が無くなる）。"""
    with changing(inbox_of(item)):
        now = _item(item["path"])
        if now is None:
            return None
        try:
            os.unlink(item["path"])
        except OSError:
            return None
        return now


@dataclasses.dataclass
class Held:
    """渡す間だけ手元に取った件（hold）。item は取った時の中身（path は元の順番待ちの場所）、file は手元の置き場のファイル、let_go は件の錠
    （in_hand）を外す関数、done は渡し終えたか。渡し終えたことは、件を届けた段が、届けたその場で知らせる（handed か requeued）。"""
    item: Found
    file: str
    let_go: Callable[[], object]
    done: bool = False

    def handed(self) -> None:
        """件が部署に届いた（受ける部署の属性を書いた・立てた部署の会話が始まったか、確認の画面に人が答えれば始まる）ので、手元から消す。もう順番待ちには戻らない。錠は hold を
        抜けるまで持つ（ログに受けた部署が載るまで、--withdraw に「どこにも無い」と見せない）。2 度呼んでもよい。"""
        if not self.done:
            os.unlink(self.file)
            self.done = True

    def requeued(self) -> None:
        """件を、ほかの部署の順番待ちに積んだ。手元から消し、積んだ先の待ち受けがすぐ取れるように錠も外す。"""
        self.handed()
        self.let_go()


@contextlib.contextmanager
def hold(item: Found) -> typing.Iterator[Held | None]:
    """find か queued で見つけた件を、部署に渡す間だけ手元に取る。ほかが先に取っていれば None を渡す。届けたら Held の handed か requeued を呼ぶ。
    呼ばずに抜ければ（渡せなかった・途中で例外が出た）元の順番待ちの同じ場所に戻すので、積んだ順は変わらない。持つ間は in_hand の錠を
    持ち、件はどの順番待ちにも見えない。

    届けてから handed を呼ぶまでに処理が落ちた件は、届いていても順番待ちに戻る（少なくとも 1 度は渡す at-least-once。消えるよりよい）。
    属性を書くか別の順番待ちに積む道では、この間は一瞬。部署を立てる道では、起動のコマンドを打ってから、会話が一覧に出るか確認の画面で止まるのを見るまでの間になる
    （コマンドを打っただけでは会話が始まらないことが在るので、見るまで届いたとしない）。
    戻った件を 2 度渡さないように、待ち受けは自分の部署が受けたタスクの件を捨てる（wake_check の _not_yet_handed）。"""
    inbox = inbox_of(item)
    with contextlib.ExitStack() as hands:
        mine = hands.enter_context(in_hand(inbox, item["id"]))
        got = _pick_up(inbox, item, hands.close) if mine else None
        try:
            yield got
        finally:
            if got and not got.done:
                _lay_back(inbox, got.file)


def _pick_up(inbox: InboxDir, item: Found, let_go: Callable[[], object]) -> Held | None:
    """hold の、順番待ちから手元へ移す段。"""
    folder = os.path.join(inbox, HELD_DIR)
    os.makedirs(folder, exist_ok=True)
    file = os.path.join(folder, f"{os.path.basename(os.path.dirname(item['path']))}-{os.path.basename(item['path'])}")
    with changing(inbox):
        now = _item(item["path"])
        if now is None:
            return None
        os.replace(item["path"], file)
    return Held(now, file, let_go)


def _lay_back(inbox: InboxDir, file: str) -> None:
    """手元の件 file を、元の順番待ちの同じ場所に戻す。同じタスクがもうこの受信箱の順番待ちに在れば（ほかの部署に積んだ直後に落ちたか、例外で
    抜けた）、戻さずに消す。渡し終えて消えていれば何もしない。in_hand の錠を持って呼ぶ。"""
    key, _, name = os.path.basename(file).partition("-")
    home = os.path.join(inbox, wakenames.QUEUE_DIR, key, name)
    with changing(inbox):   # 探す間に、ほかの件の移しで見落とさないように、探すのも錠の中
        if not os.path.exists(file):
            return
        if _look(inbox, typing.cast("AskId", name.removesuffix(".json"))):
            os.unlink(file)
            return
        os.makedirs(os.path.dirname(home), exist_ok=True)   # 空の置き場は片付け（health.stale_queue）が消す
        os.replace(file, home)


def _reclaim(inbox: InboxDir) -> None:
    """渡す途中で処理が落ちて手元に残った件を、元の順番待ちに戻す（順番待ちを読む前に呼ぶ）。持ち主の生きている件は錠を取れないので触らない。"""
    try:
        names = os.listdir(os.path.join(inbox, HELD_DIR))
    except OSError:
        return
    for name in (n for n in names if n.endswith(".json")):
        with in_hand(inbox, typing.cast("AskId", name.partition("-")[2].removesuffix(".json"))) as mine:
            if mine:
                _lay_back(inbox, os.path.join(inbox, HELD_DIR, name))


@contextlib.contextmanager
def in_hand(inbox: InboxDir, ask_id: AskId) -> typing.Iterator[bool]:
    """タスク ask_id の件を手元に持つ錠を、待たずに取る。取れたかを渡す。件を部署に渡す道（hold。--take --ask なら部署を立てる数十秒）が、
    取る前から渡し終えるまで持つ。その間、件はどの順番待ちにも無いが、無くなったのではない。順番待ちに無いタスクを閉じる道（--withdraw）は、
    この錠を取れたときだけ「無い」と決める。持つ処理が落ちれば OS が外す。"""
    with filex.lock(os.path.join(inbox, "hands", ask_id + filex.LOCK_SUFFIX), wait=False) as got:
        yield bool(got)


def enqueue(inbox: InboxDir, place: GitDir, item: Item) -> str:
    """順番待ちに 1 件積み、そのファイルのパスを返す。item には id が要る。"""
    path = os.path.join(queue_dir(inbox, place), f"{item['id']}.json")
    try:
        filex.write_json(path, item)
    except FileNotFoundError:   # 作った置き場を、片付け（health.stale_queue の古い空の置き場）が書く前に消した。作り直して 1 度だけ書き直す
        filex.write_json(path, item)
    return path


def move(item: Found, inbox: InboxDir, place: GitDir, change: Change) -> str | None:
    """find か queued で見つけた件を、change（edit と同じ）で書き換えてから、ほかの場所の順番待ちへ rename で移す（同じ受信箱の中なので、
    件はどの時点でもどちらか 1 か所にだけ在る。途中で落ちても、2 か所に残らず、消えもしない）。移した先のパスを返す。見つけた後に
    ほかが取ったか中止していれば、移さずに None。"""
    with changing(inbox):
        now = _rewrite(item["path"], change)
        if now is None:
            return None
        path = os.path.join(queue_dir(inbox, place), f"{now['id']}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.replace(item["path"], path)
        return path
