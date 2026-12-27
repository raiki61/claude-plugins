#!/usr/bin/env python3
"""受信箱のまわりで、壊れても誰にも知らせが来ない所を見て、--tree と --todo の注記にする（壊れの見つけ方の標準
docs/standards/breakage-detection.md）。

- 裏の処理（background）: 待ち受けと使用上限のフックが会話から切り離して走らせる --move・--retire・--take は、出力を受信箱の
  moves/・retires/・takes/ に <名前>-<秒>.log で、終わりの値を同じ名前の .done に書く（nodes/wake.py の detached。走らせる前に空の
  .done を作る）。0 と 75（今は起動し直さない。wakenames.NOT_NOW）でない終わりの値と、UNFINISHED_MIN 分たっても .done が空の物を出す。
  同じ種類の同じ名前（部署）の裏の処理が、その後で 0 で終わっていれば、片づいた失敗なので出さない。
  .done の無い物（Windows で殻を使わずに走らせた物・空の .done を作るより前の版の跡）は、終わりが分からないので出さない。出すのは RECENT_HOURS 時間
  以内の物だけ。KEEP_DAYS 日より古い出力は、読むときに消す（足し続ける置き場の片付け。標準の決まり 5）。
- 順番待ち（stale_queue）: QUEUE_STALE_MIN 分より前に積まれたまま誰も受けていないタスクの在る順番待ち（宛先ごとに 1 行）。
- 足し続ける物（growth）: ログ log.jsonl と due.log の大きさが LEDGER_LIMIT を超えたら出す（ログはタスクの木の元なので消さない）。
  log.jsonl の読めない行（filex.read_jsonl の bad。読む側は飛ばして標準エラーにだけ出す）も数えて出す。
  空になった順番待ちの置き場（queue/<場所の鍵>）は、EMPTY_DAYS 日より古い物を読むときに消す。
- 一時の置き場の控え（kept_tmp）: --clean・--retire が会話の一時の置き場を消す前に写した控え（cleankeep.py の keep_tmp）。
  cleankeep.KEPT_DAYS 日より古い物が在れば、読むときに片付け（cleankeep.sweep_kept）、それでも残った物だけを出す。
- 周期（due）: 会社の形の受け持ちの周期（[skills.start] の every）の、前に起動した時と次の時。次の時を DUE_LATE_MIN 分過ぎても起動して
  いなければ出す（--due はタスクと結果報告が流れたときにしか打たれない）。
- 役の本文の字数（oversize）: 役の本文を足すフック（role_hook.py）が部署と窓口に足した文が chat.CONTEXT_LIMIT 字を超えると、会話には
  頭の chat.CONTEXT_PREVIEW 字と保存先のパスしか入らず、後ろの手順が黙って落ちる。フックが超えた場所を受信箱の SIZES_DIR に 1 つずつ
  控え（note_size。収まれば消す）、ここで出す。控えた場所が無くなった（部署が畳まれた）物は、読むときに消す。
- 値段の分からないモデル（unpriced）: 借りるか買うかの部品が答えず、読みの倍率も chat_price の表に無いモデルの会話に keepalive を送ると、
  上限は仮の倍率（CACHE_READ_RATE）で決まる。待ち受けが keepalive の行（inboxio.watch_records）に残したモデルの名前を、RECENT_HOURS 時間以内の物だけ出す。
  表に足した版では出さない。
"""

from __future__ import annotations

import errno
import json
import os
import time
import typing

import cleankeep
from kit import filex
from kit.outcome import Refused
import inboxio
import wakenames
import wakequeue
from nodes import start
from ports import chat, chat_price

if typing.TYPE_CHECKING:
    from gitcore import GitDir
    from taskcore.logs import InboxDir
    from collections.abc import Iterable, Sequence
    from companytypes import Skill
    from smalltypes import SizeNote
    from taskcore.viewtypes import LogRow

BACKGROUND = ("moves", "retires", "takes")   # 受信箱の下の、裏の処理の出力の置き場（limit_hook.py・wake_hook.py と同じ名前）
FINE = (0, wakenames.NOT_NOW)
UNFINISHED_MIN = 30
RECENT_HOURS = 48   # .done を書く殻より前の版の跡（.done が無い）を出し続けない
KEEP_DAYS = 14
QUEUE_STALE_MIN = 30
LEDGER_LIMIT = 32 * 1024 * 1024
LEDGERS = (wakenames.LOG, "due.log")   # due.log は starts.DUE_LOG と同じ名前
EMPTY_DAYS = 1
DUE_LATE_MIN = 60
SIZES_DIR = "role-sizes"   # 受信箱の下の、足した文が上限を超えた場所の控えの置き場（note_size）


def _stamp(name: str) -> int | None:
    """<名前>-<秒>.log の秒。読めなければ None。"""
    tail = name[:-len(".log")].rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _exit(done: str) -> int | str | None:
    """.done の終わりの値。無ければ None（殻の外で走らせた物か、殻が空の .done を作るより前の版の跡）、空なら ""（走っている途中）。"""
    try:
        with open(done, encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return None
    return int(text) if text.lstrip("-").isdigit() else text


def _tail(path: str, n: int = 160) -> str:
    try:
        return " ".join(filex.tail(path, n).decode("utf-8", "ignore").split())   # 切った所で割れた字は捨てる（「�」を出さない）
    except OSError:
        return ""


def _remove(path: str) -> str | None:
    """消せなければその注記の文（消せたか、もう無ければ None）。"""
    try:
        os.unlink(path)
    except FileNotFoundError:  # noqa: S110
        pass   # もう無い（.done を書かない走らせ方の .log だけの跡か、ほかの --tree が先に消した）
    except OSError as e:
        return f"古い裏の処理の出力 {path} を消せない（{e.strerror or e}）。中を見て要らなければ消す"
    return None


def _listed_logs(d: str) -> tuple[list[str], str | None]:
    """置き場 d の .log の名前の並びと、読めない注記の文（名前は読めなければ空）。置き場がまだ無いのは注記なし。"""
    try:
        return sorted(n for n in os.listdir(d) if n.endswith(".log")), None
    except FileNotFoundError:
        return [], None   # この種類の裏の処理はまだ走っていない（置き場は走らせるときに作る）
    except OSError as e:
        return [], f"裏の処理の置き場 {d} を読めない（{e.strerror or e}）。この置き場の失敗と止まった物は出ない"


def _log_time(kind: str, n: str, log: str) -> float | Refused | None:
    """出力の時刻。名前に時刻が無ければ mtime を見る。並べた後に消えた物は None、読めなければ注記の文。"""
    at = _stamp(n)
    if at is not None:
        return at
    try:
        return os.stat(log).st_mtime
    except FileNotFoundError:
        return None   # 並べた後に消えた（ほかの --tree が古い物として先に消した）
    except OSError as e:
        return Refused(f"裏の処理の出力 {kind}/{n} を読めない（{e.strerror or e}）。終わり方が分からない")


def _run_name(n: str) -> str:
    """<名前>-<秒>.log の名前（部署）。"""
    return n[:-len(".log")].rsplit("-", 1)[0]


def _last_fine(d: str, names: Iterable[str], now: float) -> dict[str, int]:
    """置き場 d の出力の名前（部署）ごとの、0 で終わった一番新しい裏の処理を始めた秒。見るのは RECENT_HOURS 時間以内の物だけ
    （それより古い失敗は出さないので、消す相手が無い）。"""
    fine: dict[str, int] = {}
    for n in names:
        at = _stamp(n)
        if at is not None and now - at <= RECENT_HOURS * 3600 and _exit(os.path.join(d, n[:-len(".log")] + ".done")) == 0:
            fine[_run_name(n)] = max(at, fine.get(_run_name(n), at))
    return fine


def _log_note(kind: str, n: str, log: str, age: float, settled: bool) -> str | None:
    """出力 1 つの年齢 age から、出す注記の文（無ければ None）。KEEP_DAYS 日より古ければ消す。settled が真なら、同じ部署の後の裏の処理が
    0 で終わって片づいているので、失敗も途中で止まったことも出さない。"""
    done = log[:-len(".log")] + ".done"
    if age > KEEP_DAYS * 86400:
        # .done を先に消し、消せなければ .log も残す（並べるのは .log なので、先に .log を消すと残った .done を二度と見ない）
        return _remove(done) or _remove(log)
    if age > RECENT_HOURS * 3600 or settled:
        return None
    code = _exit(done)
    if code is None:
        return None
    if code == "":
        if age > UNFINISHED_MIN * 60:
            return (f"裏の処理 {kind}/{n} が {int(age // 60)} 分たっても終わりの値（.done）を書いていない"
                    f"（途中で止められたか、止まったまま）。出力の最後: {_tail(log) or '空'}")
        return None
    if code not in FINE:
        return f"裏の処理 {kind}/{n} が終わりの値 {code} で終わった。出力の最後: {_tail(log) or '空'}"
    return None


def background(inbox: InboxDir, now: float) -> list[str]:
    """裏の処理の失敗（同じ部署の後の成功で片づいた物は除く）と、終わりの値の無い物の注記の並び。KEEP_DAYS 日より古い出力は消す。"""
    out = []
    for kind in BACKGROUND:
        d = os.path.join(inbox, kind)
        names, note = _listed_logs(d)
        if note:
            out.append(note)
        fine = _last_fine(d, names, now)
        for n in names:
            log = os.path.join(d, n)
            at = _log_time(kind, n, log)
            if at is None:
                continue
            if isinstance(at, Refused):
                out.append(at.why)
                continue
            note = _log_note(kind, n, log, now - at, settled=at < fine.get(_run_name(n), at))
            if note:
                out.append(note)
    return out


def stale_queue(inbox: InboxDir, now: float) -> list[str]:
    """QUEUE_STALE_MIN 分より前に積まれたまま誰も受けていないタスクの在る順番待ちの注記の並び（宛先ごとに 1 行）。EMPTY_DAYS 日より古い空の置き場は消す。"""
    out: list[str] = []
    root = os.path.join(inbox, wakenames.QUEUE_DIR)
    try:
        keys = sorted(os.listdir(root))
    except OSError:
        return out
    for k in keys:
        d = os.path.join(root, k)
        if not os.path.isdir(d):
            continue   # .DS_Store など。置き場でない物を読むと NotADirectoryError で --tree と --todo ごと落ちる
        items = wakequeue.listed(d)
        note = _old_queue_note(items, now) if items else _drop_old_empty(d, now)
        if note:
            out.append(note)
    return out


def _old_queue_note(items: list[wakequeue.Found], now: float) -> str | None:
    """1 つの宛先の順番待ち items の、一番古い物が QUEUE_STALE_MIN 分より前に積まれていれば、その注記。でなければ None。"""
    oldest = min(items, key=lambda q: _mtime(q["path"]))
    age = now - _mtime(oldest["path"])
    if age <= QUEUE_STALE_MIN * 60:
        return None
    return (f"{oldest.get('to')} の順番待ちに {len(items)} 件。一番古いタスク番号 {oldest.get('id')} は {int(age // 60)} 分積まれたまま、"
            "まだ誰も受けていない（--tree でその部署の様子を見る。止まっていれば --nudge）")


def _drop_old_empty(d: str, now: float) -> str | None:
    """EMPTY_DAYS 日より古い空の置き場 d を消す。消せなければその注記、ほかは None。"""
    try:
        if now - os.stat(d).st_mtime > EMPTY_DAYS * 86400:
            os.rmdir(d)   # 空でなければ OS が断る（読んだ後に積まれた物は消さない）
    except OSError as e:
        if e.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):   # ほかが先に消したか、読んだ後に積まれた: 消さなくてよい
            return f"空の順番待ちの置き場 {d} を消せない（{e.strerror or e}）。中を見て要らなければ消す"
    return None


def _mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return float("inf")   # 読む間にほかが取った


def growth(inbox: InboxDir) -> list[str]:
    """足し続けるログの大きさが上限を超えていれば、その注記の並び。"""
    out = []
    for name in LEDGERS:
        try:
            size = os.path.getsize(os.path.join(inbox, name))
        except FileNotFoundError:  # noqa: S112
            continue   # まだ 1 行も書いていないログ
        except OSError as e:
            out.append(f"受信箱の {name} の大きさを読めない（{e.strerror or e}）。上限を超えたかが分からない")
            continue
        if size > LEDGER_LIMIT:
            out.append(f"受信箱の {name} が {size // (1024 * 1024)} MiB（上限の目安 {LEDGER_LIMIT // (1024 * 1024)} MiB）。"
                       "読むたびに全部を読むので遅くなる。片付け方を決める")
    bad = filex.read_jsonl(os.path.join(inbox, wakenames.LOG)).bad
    if bad:
        out.append(f"受信箱の {wakenames.LOG} に読めない行が {len(bad)} 行ある（その行のタスクや結果報告は --todo に出ない）。"
                   f"最初の行は {bad[0]['at']} バイト目: {bad[0]['why']}")
    return out


def kept_tmp(kept: str, now: float) -> list[str]:
    """cleankeep.KEPT_DAYS 日より古い控えを片付け、それでも残った物が在れば、その注記の並び。片付けは部署を畳むときにしか走らず、期限を
    過ぎただけの控えが「消せていない」と並び続けて、本物の警告が埋もれていた（2026-12-22 に 7 件のうち 6 件。タスク 031a42）。"""
    if cleankeep.old_entries(kept, now):
        cleankeep.sweep_kept(kept, now)
    old = cleankeep.old_entries(kept, now)
    if not old:
        return []
    return [f"一時の置き場の控え {kept} に {cleankeep.KEPT_DAYS} 日より古い物が {len(old)} つ残っている（--tree の片付けで消せなかった。"
            f"権限などを見て、要らなければ手で消す。例: {old[0]}）"]


def due(skills: Iterable[Skill], records: Sequence[LogRow], now: float) -> list[str]:
    """周期の有る受け持ちの、(前に起動した時, 次の時) を skill に書き足し、次の時を DUE_LATE_MIN 分過ぎた物と、一度も起動していない物の注記の並び。"""
    out = []
    for s in skills:
        st = s.get("start")
        if not (st and st.get("every")):
            continue
        last = start.last_started(records, s["name"])
        s["last_started"] = last
        every = start.seconds(st["every"])   # 形の違う周期は会社の形の検査が出す
        s["next_start"] = None if last is None or every is None else last + every
        if last is None and every is not None:   # start.due は「もう起動すべき」と見る。--due が一度も走らなければ黙ったまま
            out.append(f"受け持ち {s['name']} の周期（{st['every']} ごと）が一度も起動した記録が無い"
                       "（--due はタスクと結果報告が流れたときに裏で打たれる。流れが無ければ手で --due を打つか、OS の予定に置く）")
        elif s["next_start"] is not None and now - s["next_start"] > DUE_LATE_MIN * 60:
            out.append(f"受け持ち {s['name']} の周期（{st['every']} ごと）が {int((now - s['next_start']) // 60)} 分過ぎても起動していない"
                       "（--due はタスクと結果報告が流れたときに裏で打たれる。流れが無ければ手で --due を打つか、OS の予定に置く）")
    return out


def note_size(inbox: InboxDir, place: GitDir, name: str | None, chars: int) -> None:
    """場所 place（worktree の .git の場所。部署の名前 name）に足した文の字数 chars を控える。上限を超えていれば控えを書き、収まっていれば消す。"""
    path = os.path.join(inbox, SIZES_DIR, f"{wakenames.key(place)}.json")
    if chars <= chat.CONTEXT_LIMIT:
        try:
            os.unlink(path)
        except FileNotFoundError:  # noqa: S110
            pass   # 前から収まっている（控えは超えたときだけ書く）
        return
    kept: SizeNote = {"place": place, "name": name, "chars": chars, "at": time.time()}
    filex.write_json(path, kept)


def _oversize_note(path: str) -> str | None:
    """役の本文の字数の控え 1 つの注記。場所の無くなった控えは消す。注記が無ければ None。"""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return None   # 読む間にフックが消した（収まった）
    except (OSError, ValueError) as e:
        return f"役の本文の字数の控え {path} を読めない（{e}）。中を見て要らなければ消す"
    got = typing.cast("SizeNote", raw) if isinstance(raw, dict) else None
    chars = got.get("chars") if got else None
    if got is None or not isinstance(chars, int):
        return f"役の本文の字数の控え {path} の形が違う（place・name・chars の JSON でない）。中を見て要らなければ消す"
    if not os.path.isdir(got.get("place") or ""):   # 部署が畳まれた
        try:
            os.unlink(path)
        except FileNotFoundError:
            return None   # ほかの --tree か --todo が先に消した
        except OSError as e:
            return f"畳まれた部署の役の本文の字数の控え {path} を消せない（{e.strerror or e}）。中を見て要らなければ消す"
        return None
    return (f"部署 {got.get('name') or got.get('place')} の会話に足す役の文が {chars:,} 字で、フックの上限"
            f" {chat.CONTEXT_LIMIT:,} 字を超えた（会話には頭の {chat.CONTEXT_PREVIEW:,} 字しか入らず、後ろの手順が落ちる）。"
            "会社の形の役の本文（instructions）・共通の本文（shared_instructions）・その部署の受け持ちの説明（[[skills]] の description）"
            "のどれかを縮めるか、保留にしたタスク（--wait --park）を返して減らす")


def oversize(inbox: InboxDir) -> list[str]:
    """足した文が上限を超えた場所の注記の並び。場所の無くなった控えは消す。"""
    d = os.path.join(inbox, SIZES_DIR)
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except FileNotFoundError:
        return []   # まだ超えた場所が無い（置き場は超えたときに作る）
    except OSError as e:
        return [f"役の本文の字数の控えの置き場 {d} を読めない（{e.strerror or e}）。上限を超えた部署が出ない"]
    return [note for note in (_oversize_note(os.path.join(d, n)) for n in names) if note]


def unpriced(inbox: InboxDir, now: float) -> list[str]:
    """読みの倍率の分からないまま keepalive の上限を決めたモデルの注記の並び（モデルごとに 1 行）。"""
    models = {r["unpriced"] for r in inboxio.watch_records(inbox) if r.get("kind") == "keepalive" and isinstance(r.get("unpriced"), str)
              and now - (r.get("at") or 0) <= RECENT_HOURS * 3600}
    return [f"モデル {m} のキャッシュの読みの値段が分からず、keepalive を続けて送る本数の上限を入力の {chat_price.CACHE_READ_RATE} 倍と仮に置いて決めた。"
            "公式の倍率（https://platform.claude.com/docs/en/about-claude/pricing ）を works-dispatch の dispatch/claudex_price.py の"
            " CACHE_READ_RATES に足し、rent-or-buy の bin/rent-or-buy snapshot で部品の値段表の写しも取り直す"
            for m in sorted(models) if chat_price.read_rate(m) is None]


def inbox_notes(inbox: InboxDir | None, now: float) -> list[str]:
    """受信箱 1 つの注記（裏の処理・順番待ち・ログの大きさ・役の本文の字数・値段の分からないモデル）。"""
    if not inbox or not os.path.isdir(inbox):
        return []
    return background(inbox, now) + stale_queue(inbox, now) + growth(inbox) + oversize(inbox) + unpriced(inbox, now)
