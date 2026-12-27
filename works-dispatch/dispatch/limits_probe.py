"""使用率を Anthropic の API に問い合わせて控えを取り直す部分（probe）。応答ヘッダから控えを作り、取り直しが要るかを決め、
アカウントごとに問い合わせて控えと失敗の控えを書く。控えを 1 行に出す・statusline から取り込む（limits.py）、
タブバーの入口の写し（limits_tabbar.py）は持たない。タブバーから呼ぶ道が引くので、macOS 付属の Python 3.9 でも読める形で書く。
"""

from __future__ import annotations

import dataclasses
import datetime
import http.client
import json
import pathlib
import threading
import time
import typing
import urllib.error
import urllib.request

from kit import filex, timex
import limits_store
from vendor import claude_auth
from vendor.multi_account_lib import settings as ma_settings, usage as ma_usage

if typing.TYPE_CHECKING:
    from accounttypes import AccountLike, FailNote, Probed
    from collections.abc import Callable, Iterable, Mapping
    from _typeshed import StrPath
    from vendor.multi_account_lib.usage import Snapshot, SnapshotWindow
    from vendor.claude_auth import Token
    FindToken = Callable[[str | None, str | None], Token]   # (設定のフォルダ, 名指した鍵の項目) → 鍵
    Fetched = typing.TypedDict("Fetched", {"ok": dict[str, str], "error": BaseException}, total=False)   # 別のスレッドの問い合わせの答えか誤り

# 取り直しの間隔（分）。使っていないアカウントの値は claude.ai など外で使わない限り動かないので、5 時間の枠は長く取る。
# 7 日の枠は statusline が大きさで採らず（放置した会話の古い高い値が今の値を潰すため）、書き手が probe だけなので短く取る。
PROBE_STALE_MIN = 60
PROBE_7D_STALE_MIN = 15
# 失敗の後に投げ直さない間（分）。通信が落ちている間に投げ続けないため
PROBE_RETRY_MIN = 10
# 1 回の問い合わせを待つ上限（秒）。上限を置かないと、届かない接続を OS の接続の時間切れ（Linux の既定で約 130 秒）まで待ち、
# accounts.py --pick の呼び手（my_notes の research.py は 120 秒）が先に時間切れになる（2026-11-23、probe.log に約 135 秒おきの
# 「Connection timed out」が並んだ。タスク 27f431）。ふだんは 1 秒かからない。期限を足さない決まり D5 の狭い例外
# （docs/specs/2026-10-14-catchup-dispatch-design.md の D5）。打ち切るのは自分で投げた問い合わせだけで、部署の会話の仕事は打ち切らない
FETCH_WAIT = 10

API = "https://api.anthropic.com/v1/messages"
# 2026-09-23 に max_tokens 0 で 200 とヘッダが返ると確かめた形。Opus・Sonnet で投げると 429 でヘッダが付かなかった
MODEL = "claude-haiku-4-5-20251001"
BODY = json.dumps({"model": MODEL, "max_tokens": 0,
                   "messages": [{"role": "user", "content": "."}]}).encode()
HEADER_PREFIX = "anthropic-ratelimit-unified-"
# 状態のヘッダ（anthropic-ratelimit-unified-status と <枠>-status）の、知っている値。ほかの値は控えの unknown に残し、--tree に出す
# （外の形が変わったのを黙って読み落とさない。tests/samples/ratelimit-headers.json は 2026-10-19 に採った実物の応答ヘッダ）
KNOWN_STATUS = ("allowed", "allowed_warning", "rejected")
STATUS, ERROR = ":status", ":error"   # fetch が応答ヘッダに添える HTTP の状態と、誤りの応答の本文の頭（ヘッダの名前と重ならない）


def _limit_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """応答ヘッダのうち ratelimit の物を {前置きを除いた小文字の名前: 値} で返す。"""
    h = {}
    for k, v in headers.items():
        k = k.lower()   # HTTP のヘッダの名前は大文字と小文字を区別しない（RFC 9110 の 5.1）
        if k.startswith(HEADER_PREFIX):
            h[k[len(HEADER_PREFIX):]] = v.strip()
    return h


def _num(h: Mapping[str, str], k: str) -> float | None:
    """ヘッダの表 h の k の数。無いか数でなければ None。"""
    try:
        return float(h[k])
    except (KeyError, ValueError):
        return None


def _window(h: Mapping[str, str], k: str, claim: str, now: float) -> SnapshotWindow | None:
    """ヘッダの表 h から作る 1 つの枠の控え。枠にならなければ None。"""
    used = _num(h, f"{k}-utilization")
    if used is not None:
        reset = _num(h, f"{k}-reset")
        return {"used_percentage": round(used * 100, 6), "resets_at": int(reset) if reset is not None else None,
                "updated_at": now}
    whole = _num(h, "reset")
    if h.get("status") == "rejected" and h.get("representative-claim") == claim and whole is not None:
        return {"used_percentage": 100, "resets_at": int(whole), "updated_at": now}
    return None


def from_headers(headers: Mapping[str, str], now: float) -> Snapshot | None:
    """応答ヘッダ（鍵 → 値の表。fetch の返り）から控えを作る。ratelimit のヘッダが 1 つも枠にならなければ None。

    弾かれた（status=rejected）枠に自分のヘッダが無いときは、弾いた枠（representative-claim）を 100% として、
    全体の戻り時刻（reset）で埋める。埋めないと、弾かれる前の値が出続ける。
    """
    h = _limit_headers(headers)
    snap: Snapshot = {"five_hour": _window(h, "5h", "five_hour", now), "seven_day": _window(h, "7d", "seven_day", now),
            "updated_at": now, "source": "probe"}
    unknown = sorted(f"{k}={v}" for k, v in h.items() if (k == "status" or k.endswith("-status")) and v not in KNOWN_STATUS)
    if unknown:
        snap["unknown"] = unknown
    return snap if snap["five_hour"] or snap["seven_day"] else None


def read_kept(path: StrPath) -> Snapshot | None:
    """使用率の控えのファイル。無いか表でなければ None。枠の中の値は、読む側が使う前に確かめる。"""
    return typing.cast("Snapshot | None", filex.read_dict(path))


def need_probe(snap: Snapshot | None, now: float) -> bool:
    """取り直すか。控えが無い・週の枠が欠けている・どれかの枠の切り替わりが過ぎた・古い（100% の枠がある間は除く）のどれか。

    5 時間の枠の欠けた（null の）控えは、5 時間の枠の無いアカウントの形なので、欠けを取り直しの訳にしない（週の枠の古さで取り直すので、
    5 時間の枠が戻れば次の取り直しで載る）。5 時間の枠の在るアカウントで、応答に 5h のヘッダが一度だけ欠けたときも、取り直しは
    週の枠の古さ（PROBE_7D_STALE_MIN）まで待ち、その間は 5 時間の枠の無いアカウントと同じに読む（statusline の record が先に埋めうる）。
    切り替わりの過ぎた枠は、次の切り替わりの時刻が取り直すまで分からないので、古さに関係なく取り直す。
    100% の枠がある間は、すべての要求が弾かれて値が動かないので投げない。古さは枠ごとの updated_at で測る。
    """
    seven = snap.get("seven_day") if isinstance(snap, dict) else None
    if not isinstance(snap, dict) or not isinstance(seven, dict):
        return True
    ws = ma_usage.windows_of(snap)
    if any(ma_settings.is_num(at := w.get("resets_at")) and at <= now for w in ws):
        return True
    if any(ma_settings.is_num(used := w.get("used_percentage")) and used >= 100 for w in ws):
        return False
    five = snap.get("five_hour")
    age5 = now - (five.get("updated_at") or 0) if isinstance(five, dict) else 0
    age7 = now - (seven.get("updated_at") or 0)
    return age5 > PROBE_STALE_MIN * 60 or age7 > PROBE_7D_STALE_MIN * 60


def _log(d: StrPath, text: str) -> None:
    log = pathlib.Path(d) / "probe.log"
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"{stamp} {text}\n")
    lines = log.read_text(encoding="utf-8").splitlines()
    if len(lines) > 500:  # 育ちすぎないよう末尾だけ残す
        log.write_text("\n".join(lines[-200:]) + "\n", encoding="utf-8")


def fetch(tok: str, wait: float = FETCH_WAIT) -> dict[str, str]:
    """API に出力 0 トークンの要求を 1 回投げ、応答ヘッダを {名前: 値} で返す（前は 1 つの文に直してから from_headers が行に
    切り直していた）。枠切れの 429 でもヘッダは付くので、状態で止めない。HTTP の状態を STATUS に、誤りの応答なら本文の頭を ERROR に
    添える（ヘッダが無いときの訳。モデルの名前が使えなくなったときの 404 など）。

    プロキシは環境変数（HTTPS_PROXY）に従う（urllib の既定）。通信の失敗は OSError で上がる。
    wait 秒で返らなければ OSError で上がる（通信の失敗と同じに扱う）。urlopen に渡す待ちの上限は接続と読みの 1 回ずつにしか
    効かず、名前の引き（DNS）と、宛先の番地が複数あるときの接続の合計は止めないので、別のスレッドで投げて全体を wait 秒で
    打ち切る（打ち切ったスレッドは daemon で、urlopen の待ちの上限で後から終わる）。
    """
    box: Fetched = {}

    def run() -> None:
        try:
            box["ok"] = _fetch(tok, wait)
        except BaseException as e:   # 呼んだ側で上げ直す
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(wait)
    if t.is_alive():
        raise OSError(f"{wait:g} 秒待っても応答が無い")
    if "error" in box:
        raise box["error"]
    return box["ok"]


def _fetch(tok: str, wait: float) -> dict[str, str]:
    """fetch の中身。urlopen に待ちの上限 wait を渡して 1 回投げる（urlopen の 3 つ目の引数。data は req に入れてあるので None）。"""
    req = urllib.request.Request(API, data=BODY, method="POST", headers={
        "Authorization": f"Bearer {tok}",
        "anthropic-beta": "oauth-2025-04-20",
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, None, wait) as r:
            return {**dict(r.headers.items()), STATUS: str(r.status)}
    except urllib.error.HTTPError as e:
        try:
            body = " ".join(e.read(300).decode("utf-8", "replace").split())
        except OSError:
            body = ""
        return {**dict(e.headers.items()), STATUS: str(e.code), ERROR: body}


def probe_env(env: Mapping[str, str]) -> dict[str, str]:
    """鍵を探すときの環境。シェル全体に効く上書き CLAUDE_KEYCHAIN_SERVICE を外す（残すと全アカウントが同じ鍵になる）。"""
    return {k: v for k, v in env.items() if k != "CLAUDE_KEYCHAIN_SERVICE"}


def file_token(path: str) -> Token:
    """中身が `claude setup-token` の鍵だけのファイル（設定の token_file）から鍵を読む。`(鍵, 出どころ)` か `(None, 探した所)`——例外は投げない。

    setup-token の鍵はモデルへの要求しかできない（https://code.claude.com/docs/en/authentication の「Generate a long-lived token」:
    「It can only make model requests」）が、使用率は fetch が投げるモデルへの要求の応答ヘッダから読むので足りる
    （2026-11-03 に Keychain の setup-token の鍵で HTTP 200 と anthropic-ratelimit-unified-7d-* のヘッダを確かめた）。
    形の違う値は渡さない（claude_auth.account_token の file-malformed と同じ訳）。出どころにも探した所にも鍵の値は出さない。
    """
    try:
        with open(path, encoding="utf-8") as f:
            tok = f.read().strip()
    except FileNotFoundError:
        return None, f"{path}:token-file-miss"
    except (OSError, UnicodeDecodeError) as e:
        return None, f"{path}:token-file-error({type(e).__name__})"
    if not tok.startswith(claude_auth.TOKEN_PREFIX):
        return None, f"{path}:token-file-malformed"
    return tok, f"token_file({path})"


@dataclasses.dataclass(frozen=True)
class Asker:
    """API に使用率を問い合わせる口。token(user_config, explicit) は (トークン, 出どころ) か (None, 探した所) を返す鍵の探し方で、None なら環境 env の
    下で vendor/claude_auth.py（正本 libs/claude-auth/claude_auth.py）の account_token を使う。ask(トークン) は問い合わせて応答ヘッダを返す（fetch）。"""

    env: Mapping[str, str]
    token: FindToken | None = None
    ask: Callable[[str], Mapping[str, str]] = fetch

    def find_token(self, user_config: str | None, explicit: str | None) -> Token:
        """アカウントの鍵を探す。(トークン, 出どころ) か (None, 探した所)。"""
        if self.token is not None:
            return self.token(user_config, explicit)
        return claude_auth.account_token(user_config, probe_env(self.env), explicit)


@dataclasses.dataclass(frozen=True)
class Scope:
    """1 回の取り直しで、どこまで問い合わせるか。
    force は古さと試み直しの待ちを見ずに全部に問い合わせる（dispatch が、始める前と /catchup の後の今の値を取るのに使う）。
    budget は全体の時間の上限（秒）。使い切ったら、残りのアカウントには問い合わせない（失敗の控えも書かない。投げていないため）。
    1 回の問い合わせは fetch の FETCH_WAIT で切れるので、かかる時間は多くて budget + FETCH_WAIT と鍵の探しの分。None は上限なし。
    budget も期限を足さない決まり D5 の狭い例外（FETCH_WAIT の注記）で、打ち切るのは残りの問い合わせを投げることだけ。
    clock は経った時間を測る時計（試験用）。"""

    force: bool = False
    budget: float | None = None
    clock: Callable[[], float] = time.monotonic


def _not_asked(d: pathlib.Path, name: str, now: float, scope: Scope, start: float) -> Probed | None:
    """問い合わせないアカウントの結果（probe_all の返りの 1 件）。問い合わせるなら None。start は取り直しを始めた時（scope.clock の値）。"""
    if not (scope.force or need_probe(read_kept(d / f"{name}.json"), now)):
        return {"result": "fresh", "reason": None}
    held = _held_back(d, name, now, scope.force)
    if held is not None:
        return held
    if scope.budget is not None and scope.clock() - start >= scope.budget:
        return {"result": "over_budget", "reason": f"取り直しの時間の上限 {scope.budget:g} 秒を使い切ったので問い合わせていない"}
    return None


def probe_all(accounts: Iterable[AccountLike], limits_dir: StrPath, now: float, asker: Asker, scope: Scope = Scope()) -> dict[str, Probed]:
    """取り直しの要るアカウントだけ、順に問い合わせて（asker）控えを書く。失敗は probe.log に残し、黙って落とさない。どこまで問い合わせるかは scope。

    返すのは、使用率の枠の有るアカウントの名 → {"result": 結果, "reason": 訳か None}。結果は次のどれか。
    - "ok": 問い合わせて控えを書いた
    - "fresh": 控えが新しいので問い合わせなかった（PROBE_RETRY_MIN の間に取れたばかりのときも）
    - "failed": 問い合わせたが取れなかった（鍵が無い・通信の失敗・時間切れ・ヘッダが無い）。PROBE_RETRY_MIN の間に前の回が
      失敗していて投げ直さなかったときも、前の失敗の訳を添えてこれにする
    - "over_budget": budget を使い切ったので問い合わせなかった

    設定に token_file の有るアカウントは、先にそのファイルを読み（file_token）、読めなかったときだけ asker の鍵の探し方で探す。
    取れた時刻を .probe-<名前> に、失敗した時刻と訳を probe-failed-<名前>.json に残し、どちらからも PROBE_RETRY_MIN の間は投げ直さない。
    時刻は試みた後に書く。失敗は .probe-<名前> に書かない（取れたように見せない。--tree とタブバーが失敗を出す）。
    """
    d = pathlib.Path(limits_dir)
    d.mkdir(parents=True, exist_ok=True)
    start = scope.clock()
    out: dict[str, Probed] = {}
    for a in accounts:
        if not a.limits:
            continue
        got = _not_asked(d, a.name, now, scope, start)
        out[a.name] = _probe_one(d, a, now, asker) if got is None else got
    return out


def _held_back(d: pathlib.Path, name: str, now: float, force: bool) -> Probed | None:
    """PROBE_RETRY_MIN の間に前の回が取れたか失敗していて、投げ直さないときの結果（前の回が失敗なら failed と前の訳、取れたなら fresh）。
    投げてよければ None。force なら、いつも None。"""
    stamp = d / f".probe-{name}"
    try:
        got: float | None = float(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    fail: FailNote = limits_store.failure(d, name) or {}
    tried = fail.get("at")
    last = max([x for x in (got, tried) if ma_settings.is_num(x)], default=None)
    if not force and last is not None and now - last < PROBE_RETRY_MIN * 60:
        if ma_settings.is_num(tried) and tried == last:
            when = timex.local(tried, "%H:%M")
            return {"result": "failed",
                    "reason": f"{when} の取り直しが失敗し、{PROBE_RETRY_MIN} 分は投げ直さない: {fail.get('reason')}"}
        return {"result": "fresh", "reason": None}
    return None


def _probe_one(d: pathlib.Path, a: AccountLike, now: float, asker: Asker) -> Probed:
    """アカウント a に 1 回問い合わせて控えを書き、試みた時刻を残す（取れたら .probe-<名前>、失敗なら probe.log と probe-failed-<名前>.json）。
    返すのは probe_all の結果の 1 件（ok か failed）。"""
    stamp, failed = d / f".probe-{a.name}", d / limits_store.FAILED.format(a.name)
    reason = _ask_usage(d, a, now, asker)
    if reason:
        _log(d, f"{a.name}: {reason}")
        limits_store.write_json(failed, {"at": now, "reason": reason})
        return {"result": "failed", "reason": reason}
    stamp.write_text(str(now), encoding="utf-8")
    try:
        failed.unlink()
    except FileNotFoundError:  # noqa: S110
        pass   # 前の回も失敗していない（失敗の印が無い）
    return {"result": "ok", "reason": None}


def _ask_usage(d: pathlib.Path, a: AccountLike, now: float, asker: Asker) -> str | None:
    """鍵を探して API に問い合わせ、取れた使用率を控え（<名前>.json）に書く。取れなければ訳を返す（取れたら None）。"""
    tok, note = file_token(a.token_file) if a.token_file else (None, "")
    if not tok:
        tok, found = asker.find_token(a.config_dir, a.keychain_service)
        note = f"{note}、{found}" if note else found
    if not tok:
        return f"鍵が無い: {note}"
    try:
        headers = asker.ask(tok)
    except (OSError, http.client.HTTPException) as e:
        return f"通信に失敗（プロキシの設定か通信断）: {e!r}"
    snap = from_headers(headers, now)
    if snap is None:
        return (f"応答に ratelimit のヘッダが無い（HTTP {headers.get(STATUS, '?')}。鍵の期限切れか、使用率の枠の無い"
                f"アカウントか、問い合わせのモデル {MODEL} が使えなくなった）" + (f": {headers[ERROR]}" if headers.get(ERROR) else ""))
    limits_store.write_json(d / f"{a.name}.json", snap)
    return None
