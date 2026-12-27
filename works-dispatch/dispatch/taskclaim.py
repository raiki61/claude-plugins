"""部署がタスクを取る（claim）所。タスクを部署に渡すときに取り、ほかの取り手が生きた lease を持つタスクは渡さない。同じタスクに会話を
2 本立てる起動を、起動の前に機械で止める（my_notes のタスク f0e56a。265241 の続き）。取る操作そのもの（錠・行・答え）は受け口の層の
api_core.Core.claim と芯の taskcore/claim.py で、ここは部署の側の 3 つだけを持つ。

- 取り手の名前（claimant_of）: 部署の会社の clone とブランチから決める。同じ部署の起動し直し（--move・確認で止まった起動の後に始まった
  会話）は同じ名前なので取り直しが通り、ほかの部署が同じタスクを取ろうとすると、生きた lease があれば 409 held で断られる。同じ作業場の
  2 本目の会話は、取りでなく、会話の始まりのフック（roleseat.take_seat）と --task の同じ名前の会話の検査が止める。
- 取る（take）: 渡す道（--ask が部署を立てる道・待ち受けが順番待ちを渡す道・--take）が、部署の属性を書く前に呼ぶ。答えは
  「取れた」「ほかが持つ」「取らずに渡す（割り当てがほかの者・タスクがログに無い・閉じている）」の 3 つ。取れたら、属性 company.claim
  （JSON {"ask", "claimant", "fence", "until"}）に書く物を返す。
- 延ばす（keep）: 部署の会話のターンの終わり（Stop フック）が呼ぶ。期限まで TTL の半分を切っていれば延ばし、切れていれば取り直す。
  ターンの終わりの無い 1 時間より長いターンの間は延ばせず、lease は切れうる（効率のための錠。設計の 7 の「効く範囲」）。

期限は 3600 秒（taskcore/claim.TTL_MAX）。部署の会話はターンの終わりごとに延ばし、手の空いた部署も、待ち受けが keepalive（キャッシュの
寿命より少し前に送る文）を送る間はそのターンの終わりで延びる。keepalive を止めた部署（本数の上限・借りるか買うかの部品が止めた）と
落ちた部署の lease は 1 時間で切れ、次の取りが通る。結果報告でタスクが閉じると lease は無くなる
（射影は閉じたタスクに lease を持たせない）ので、外す行は書かない。"""

import dataclasses
import hashlib
import json
import os
import re
import time
import typing

import api_core
import boardview
import deptattrs
from nodes import deliver

ATTR = "claim"            # 部署の属性 company.claim（JSON {"ask", "claimant", "fence", "until"}）
TTL = api_core.C.TTL_MAX  # 部署が取る期限の長さ（秒）
PREFIX = "dept-"          # 部署の取り手の名前の頭（取り手の名前の全体は local/dept-<ブランチ>-<8 字>）
TAKEN, HELD, SKIP = "taken", "held", "skip"


def claimant_of(source, branch):
    """部署の取り手の短い名前（[a-z0-9._-] の 1〜64 字）。読める形のブランチの名前と、clone の場所とブランチの SHA-256 の頭 8 字（会社を
    またいで同じブランチの名前の部署を分ける）。ブランチが無ければ None（取らない）。"""
    if not (source and branch):
        return None
    slug = re.sub(r"[^a-z0-9._-]+", "-", branch.lower()).strip("-._")[:40] or "branch"
    tag = hashlib.sha256(f"{os.path.realpath(source)}\0{branch}".encode("utf-8")).hexdigest()[:8]
    return f"{PREFIX}{slug}-{tag}"


@dataclasses.dataclass(frozen=True)
class Book:
    """タスクの取りを読み書きする台帳: 読む受信箱 inboxes（受けた会社と頼んだ会社）・受信箱を引く git の口・環境 env・期限を測る時計 clock。
    取る（take）・外す（release）・延ばす（keep）が、同じ台帳に対して回る。"""

    inboxes: list
    git: typing.Any
    env: typing.Any = dataclasses.field(default_factory=lambda: os.environ)
    clock: typing.Callable = time.time

    def core(self):
        """この台帳を見る受け口の層（api_core.Core）。"""
        starts = [x for x in dict.fromkeys(self.inboxes) if x]
        return api_core.Core(None, boardview.inbox_for(starts, self.git.common_dir), now=self.clock, env=self.env)


def _stamp(ask_id, lease):
    return json.dumps({"ask": ask_id, "claimant": lease["claimant"], "fence": lease["fence"], "until": lease["lease_expires_at"]},
                      ensure_ascii=False)


def _me(name):
    """部署の取り手 name（ログの行に来た口は書かない）。"""
    return api_core.Taker(api_core.LOCAL, name, via=None)


def held_text(ask_id, lease):
    """ほかの取り手が持つときの訳の文。"""
    who = (lease or {}).get("claimant") or "ほかの取り手"
    text = (f"タスク番号 {ask_id} はほかの取り手 {who} が取っている（同じタスクに会話を 2 本立てない。取り手が落ちていれば、"
            f"期限〔長くて {TTL // 60} 分〕が切れた後に渡す")
    if isinstance(who, str) and who.startswith(api_core.LOCAL + "/") and (lease or {}).get("fence"):
        # 取り手の部署が落ちたと分かっていて待たないときの外し方（--release は取り手の名前と fence が合えば外す）
        text += f"。待たずに外すなら --release {ask_id} --claimant {who.split('/', 1)[1]} --fence {lease['fence']}"
    return text + "）"


def take(ask_id, source, branch, book):
    """タスク ask_id を、clone source のブランチ branch の部署が、台帳 book（Book）で取る。
    返すのは (答え TAKEN・HELD・SKIP, 属性 company.claim に書く値〔TAKEN のときだけ〕, 訳の文〔HELD と SKIP のとき〕)。
    取り手が決まらない・タスクがログに無い（404）・閉じている・割り当てがほかの者（403）・錠やログを読めないときは SKIP（取らずに
    今までどおり渡す。取りの仕組みの外れで渡すのを止めない）。"""
    name = claimant_of(source, branch)
    if not (ask_id and name):
        return SKIP, None, "部署のブランチが分からないので、タスクを取らない"
    try:
        code, got = book.core().claim("acquire", ask_id, _me(name), TTL)
    except Exception as e:   # noqa: BLE001（取りの仕組みの外れ〔錠・ログの読み・形の外れた行〕で、タスクを渡すのを止めない）
        return SKIP, None, f"タスク番号 {ask_id} を取れなかった（{e}）。取らずに渡す"
    if code == 200 and got.get("lease"):
        return TAKEN, _stamp(ask_id, got["lease"]), None
    if code == 409 and got.get("reason") == "held":
        return HELD, None, held_text(ask_id, got.get("lease"))
    why = {404: "ログにまだ無い", 403: "割り当て（assignee）がほかの取り手"}.get(code) or (
        f"閉じている（{got.get('state')}）" if got.get("reason") == "closed" else f"{code} {got.get('reason')}")
    return SKIP, None, f"タスク番号 {ask_id} は{why}ので、取らずに渡す"


def release(stamp, book):
    """take が取った lease（属性 company.claim の値 stamp）を、台帳 book（Book）から外す。取った後に渡せなかった（部署が立たなかった・順番待ちから取れなかった）
    ときに呼び、ほかの部署が期限まで待たずに取れるようにする。外せなければ訳の文、外せたか外す物が無ければ None。"""
    try:
        mine = json.loads(stamp)
        code, got = book.core().claim("release", mine["ask"], _me(mine["claimant"].split("/", 1)[-1]), fence=mine["fence"])
    except Exception as e:   # noqa: BLE001（外せなくても呼んだ流れは止めない）
        return f"取ったタスクの取り（claim）を外せなかった（{e}）。期限が切れるまでほかの部署は取れない"
    return None if code == 200 else f"取ったタスクの取り（claim）を外せなかった（{code} {got.get('reason')}）"


def _read_stamp(raw, ask):
    """属性の値 raw の (タスク番号, 取り手, fence, 期限)。読めないか、今のタスク ask の物でなければ None。"""
    try:
        mine = json.loads(raw)
        ask_id, full, fence, until = mine["ask"], mine["claimant"], mine["fence"], mine["until"]
    except (ValueError, TypeError, KeyError):
        return None
    if ask_id != ask or not isinstance(until, (int, float)) or not isinstance(full, str):
        return None
    return ask_id, full, fence, until


def _renew(core, ask_id, name, fence):
    """lease を延ばし、期限が切れたか取り直されていれば取り直す。(終了の番号, 答え)。"""
    code, got = core.claim("renew", ask_id, _me(name), TTL, fence)
    if code != 200 and got.get("reason") in ("not_holder", "stale"):
        code, got = core.claim("acquire", ask_id, _me(name), TTL)
    return code, got


def keep(attrs: deptattrs.Attrs, cwd, git, env=os.environ, clock=time.time):
    """部署の会話のターンの終わりに、属性 company.claim の lease を延ばす。返すのは (属性 company.claim に書く値〔替えないなら ...、
    消すなら None〕, 持ち主に見せる訳か None)。期限まで TTL の半分より長く残っていれば何もしない。延ばせない（期限が切れた・取り直した）
    なら取り直す。ほかの取り手が持てば属性を消して訳を返す。タスクが閉じた・属性のタスクが今のタスクでないなら属性を消す。"""
    raw = attrs.value(ATTR)
    if not raw:
        return ..., None
    stamp = _read_stamp(raw, attrs.ask)
    if stamp is None:
        return None, None
    ask_id, full, fence, until = stamp
    if until - clock() > TTL / 2:
        return ..., None
    name = full.split("/", 1)[-1]
    inboxes = [deliver.inbox_at(cwd, git), attrs.boss_inbox]
    try:
        code, got = _renew(Book(inboxes, git, env, clock).core(), ask_id, name, fence)
    except OSError as e:
        return ..., f"works-dispatch: タスク番号 {ask_id} の取り（claim）を延ばせなかった（{e}）"
    if code == 200 and got.get("lease"):
        return _stamp(ask_id, got["lease"]), None
    if code == 409 and got.get("reason") == "held":
        return None, f"works-dispatch: {held_text(ask_id, got.get('lease'))}。この部署の取りは切れていた"
    return None, None   # 閉じた・ログに無い・割り当てがほかの者: 取りは要らない
