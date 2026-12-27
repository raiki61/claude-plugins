#!/usr/bin/env python3
"""アカウントごとの使用率の控え（<limits_dir>/<アカウント名>.json）を作り、読んで 1 行にする。dispatch はこの控えでアカウントを選ぶ。

控えの形: {"five_hour": {used_percentage, resets_at, updated_at}, "seven_day": {...}, "updated_at", "source"?}
five_hour は null のことがある。5 時間の枠を持たないプラン（2026-11-01 から、いちばん上のサブスクリプション）は、応答ヘッダに
5h の値が無い。週の枠が在って 5 時間の枠が null の控えは、5 時間の枠の無いアカウントのふつうの形として読む（欠けた控えとして扱わない）。
アカウントの数と名前は dispatch の設定（accounts）から読む。1 つでも 7 つでも同じに動く。
使用率の枠の無いアカウント（limits = false。Ollama・Foundry など）は、取り直しも表示もしない。

書き手は 2 つある。
- probe: 控えが古い・欠けているアカウントだけ、Haiku に出力 0 トークンの要求を 1 回投げ、応答ヘッダ
  anthropic-ratelimit-unified-{5h,7d}-* を読む。Claude Code 自身が rate_limits を作るのと同じヘッダ。
  入力は 8 トークンほどで、出力は 0。
- record: Claude Code の statusline に渡る JSON の rate_limits を取り込む。使っているアカウントの 5 時間の枠がすぐ動く。

使い方:
  python3 limits.py [--config <パス> | --accounts <写し>] show <名前>   … 控えを読んで 1 行出す（herdr のタブバーが呼ぶ）
  python3 limits.py [--config <パス> | --accounts <写し>] probe         … 取り直しが要るアカウントだけ API に問い合わせる
  python3 limits.py [--config <パス> | --accounts <写し>] record        … statusline の JSON を標準入力から読んで控えに取り込む
  python3 limits.py [--config <パス>] herdr-config  … アカウントの写しと版に依らない入口を書き、herdr の config.toml の [ui] に置く
                                                    tab_bar_right を出す
  python3 limits.py [--config <パス>] plan [--json] … アカウントごとのプラン（Max 20x など）を出す。ログインの記録から引けないアカウントは、
                                                    設定の plan に書いた値をそう分かるように出し、それも無ければ理由を出す

アカウントの写し（<limits_dir>/accounts.json）は、herdr-config が dispatch の設定から書く JSON。herdr のタブバーから呼ぶ道は
設定の TOML を読まずにこれを読む。herdr がタブバーのコマンドに渡す PATH の python3 は、macOS では OS に付いてくる 3.9 のことがあり、
TOML を読む tomllib（3.11 から）が無いため。タブバーから呼ぶ道（このファイルと vendor/claude_auth.py・vendor/multi_account_lib/）は 3.9 の文法で書く。

タブバーの行は、版ごとのフォルダのこのファイルでなく、herdr-config が limits_dir に写した入口（limits_entry.py。起動のたびに
今入っている版のこのファイルを探して起動する）を指す。プラグインを上げても行を書き直さなくてよい。

こちらから打ち切るのは、使用率を確かめる 1 回の問い合わせだけ（limits_probe.FETCH_WAIT 秒。期限を足さない決まり D5 の狭い例外）。
コマンド全体は、herdr のタブバーから呼ぶときは、herdr の設定の秒（雛形 templates/herdr-tab-bar.toml）が打ち切る。
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import pathlib
import sys
import time
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from kit import filex, timex  # noqa: E402
import limits_entry  # noqa: E402
import limits_probe  # noqa: E402
import limits_store  # noqa: E402
import limits_tabbar  # noqa: E402
from vendor import claude_auth  # noqa: E402
from vendor.multi_account_lib import settings as ma_settings, usage as ma_usage  # noqa: E402

if typing.TYPE_CHECKING:
    from accounttypes import AccountLike, FailNote, LoginRecord, PlanInfo
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from vendor.multi_account_lib.usage import Snapshot, SnapshotWindow, WindowName
    from _typeshed import StrPath

# 控えの枠の鍵・古さの線・読み方は、複数アカウントの部品（vendor/multi_account_lib/usage.py。正本はリポジトリの libs/multi-account/）に在る。
# ここからも同じ名前で読めるようにする
TRUST_HOURS = ma_usage.TRUST_HOURS
stale = ma_usage.stale
_num = ma_settings.is_num
read_limits = ma_usage.read_usage

# Windows の既定の標準入出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

HERE = pathlib.Path(__file__).resolve().parent


def _when(fail: FailNote) -> str:
    at = fail.get("at")
    return timex.local(at) if _num(at) else "?"


def problems(accounts: Iterable[AccountLike], limits_dir: StrPath, now: float) -> list[str]:
    """使用率の控えの、当てにならない所の注記の並び（取り直しの失敗・タブバーに出せない訳・古い控え・知らない状態の値）。--tree と --check が出す。"""
    out: list[str] = []
    for a in accounts:
        if not a.limits:
            continue
        snap = limits_probe.read_kept(pathlib.Path(limits_dir) / f"{a.name}.json")
        fail = limits_store.failure(limits_dir, a.name)
        if fail:
            out.append(f"アカウント {a.name} の使用率の取り直しが失敗している（{_when(fail)}: {fail.get('reason')}。probe.log に続きがある）")
        unseen = typing.cast("FailNote | None", filex.read_dict(pathlib.Path(limits_dir) / limits_entry.SHOW_FAILED.format(a.name)))
        if unseen:
            out.append(f"アカウント {a.name} の使用率を herdr のタブバーに出せていない（最後の失敗は {_when(unseen)}: {unseen.get('reason')}）")
        if stale(snap, now):
            out.append(f"アカウント {a.name} の使用率の控えが {TRUST_HOURS} 時間より古い（使用率が分からない物として選ぶ順の最後に置く）")
        if isinstance(snap, dict) and snap.get("unknown"):
            out.append(f"アカウント {a.name} の使用率の応答に、知らない状態の値がある: {', '.join(map(str, snap['unknown']))}"
                       "（limits_probe.py の KNOWN_STATUS と読み方を見直す）")
    return out


def expiry_notes(accounts: Iterable[AccountLike], env: Mapping[str, str], platform: str = sys.platform, note: Callable[[str], str | None] = claude_auth.expiry_note) -> list[str]:
    """利用者が Keychain に書いたトークンの、切れる日が近い・過ぎた見込みの注記の並び。--tree が出す。

    見る項目は、取り直し（probe_all）が最初に探す項目（keychain_service の名か、設定のフォルダから導いた名）。
    書き換えた日しか読まないので、項目が無いアカウントと mac でない環境では何も言わない。"""
    if platform != "darwin":
        return []
    home = env.get("HOME") or str(pathlib.Path.home())
    out = []
    for a in accounts:
        if not a.limits:
            continue
        line = note(claude_auth.keychain_service(a.config_dir or os.path.join(home, ".claude"), limits_probe.probe_env(env), a.keychain_service))
        if line:
            out.append(f"アカウント {a.name}: {line}")
    return out


def _left(sec: float) -> str:
    sec = math.floor(sec)
    if sec <= 0:
        return "0m"
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    return f"{d}d{h}h" if d else f"{h}h{m}m" if h else f"{m}m"


def render(name: str, snap: Snapshot | None, now: float, fail: FailNote | None = None) -> str:
    """1 アカウントぶんの 1 行。例: "p1 5h 38% 1h4m  7d 32% 2d4h"。どの控えでも空にしない。

    80% 以上の枠は "%!"。切り替わりの過ぎた枠は 0% と読み、取り直すまで残り時間を付けない。
    枠の中は 1 空白、枠の境は 2 空白（herdr はアカウントの境に tab_bar_right_separator を入れる）。
    控えが無い・読めない・値の在る枠が無いときは「値なし」と出す。空を出すと herdr が行を消し、アカウントが黙って抜けて見える。
    控えが古い（stale）と後ろに「古い」、取り直しの失敗（fail）が控えより新しいと「取り直し失敗」を足す（訳は --tree が出す）。
    """
    tags = (["古い"] if stale(snap, now) else []) + (
        ["取り直し失敗"] if fail and _num(failed := fail.get("at"))
        and failed >= ((snap.get("updated_at") or 0) if isinstance(snap, dict) else 0) else [])
    parts = []
    windows: tuple[tuple[str, WindowName], ...] = (("5h", "five_hour"), ("7d", "seven_day"))
    for label, key in windows:
        w = snap.get(key) if isinstance(snap, dict) else None
        if not isinstance(w, dict) or not _num(used := w.get("used_percentage")):
            continue
        at = w.get("resets_at")
        live = _num(at) and at > now
        p = 0 if _num(at) and not live else math.floor(used + 0.5)
        text = f"{label} {p}{'%!' if p >= 80 else '%'}"
        parts.append(text + (f" {_left(at - now)}" if _num(at) and live else ""))
    return f"{name} " + "  ".join((parts or ["値なし"]) + tags)


def _newer(o: SnapshotWindow | None, n: SnapshotWindow | None) -> SnapshotWindow | None:
    """5 時間の枠の新しい方。切り替わりの後の枠が新しい。同じ枠なら高い方（枠の中で使用率は下がらない）。"""
    if n is None:
        return o
    if o is None or not _num(o.get("resets_at")):
        return n
    return n if _order(n) > _order(o) else o


def _order(w: SnapshotWindow) -> tuple[float, float]:
    """枠 w の新しさ（切り替わりの時刻, 使用率）。無い・数でない値は、どの数よりも前に置く。"""
    at, used = w.get("resets_at"), w.get("used_percentage")
    return at if _num(at) else -math.inf, used if _num(used) else -math.inf


def _bare(w: SnapshotWindow | None) -> SnapshotWindow | None:
    """枠 w の、statusline から控えに書く 2 つのフィールドだけの写し。枠の形でないか、使用率が数でなければ None（測った値の無い枠は、枠の無いのと
    同じに扱い、控えに在る値を消さない）。"""
    if not isinstance(w, dict) or not _num(used := w.get("used_percentage")):
        return None
    return {"used_percentage": used, "resets_at": w.get("resets_at")}


def _five_hour(old: SnapshotWindow | None, new: SnapshotWindow | None, now: float) -> SnapshotWindow | None:
    """5 時間の枠: 新しい方（_newer）を採り、採った値が変わったときだけ updated_at を今にする。"""
    w = _newer(old, new)
    if w is None or old is not None and _bare(w) == _bare(old):
        return w
    return {**w, "updated_at": now}


def _seven_day(old: SnapshotWindow | None, new: SnapshotWindow | None, now: float) -> SnapshotWindow | None:
    """7 日の枠: 大きさで採らない。移動する窓なので古い使用が抜けると下がり、放置した会話の古い高い値が probe の測った今の値を潰すため。
    枠が進んだときと、控えに測った値が無いときだけ書く。"""
    ahead = old is None or _bare(old) is None or new and _num(new_at := new.get("resets_at")) and _num(old_at := old.get("resets_at")) and new_at > old_at
    return {**new, "updated_at": now} if new and ahead else old


def merge_statusline(old: Snapshot | None, rate_limits: Snapshot | None, now: float) -> Snapshot | None:
    """statusline の rate_limits を控えに取り込んだ形を返す。何も変わらなければ None（書かない）。

    statusline の値は、その会話が最後に受けた応答の値で、放置した会話は古い値を渡し続ける。そこで上書きせず枠ごとに見る
    （_five_hour・_seven_day）。updated_at は「値が最後に動いた時刻」で、probe はこれで古さを測る。
    """
    rl: Snapshot = rate_limits if isinstance(rate_limits, dict) else {}
    if not rl.get("five_hour") and not rl.get("seven_day"):
        return None
    o: Snapshot = old if isinstance(old, dict) else {}
    w5 = _five_hour(o.get("five_hour"), _bare(rl.get("five_hour")), now)
    w7 = _seven_day(o.get("seven_day"), _bare(rl.get("seven_day")), now)
    if w5 == o.get("five_hour") and w7 == o.get("seven_day"):
        return None
    got: Snapshot = {"five_hour": w5, "seven_day": w7, "updated_at": now}
    if o.get("unknown"):
        got["unknown"] = o["unknown"]   # probe の見た知らない状態の値。statusline は状態を渡さないので、次の probe まで残す
    return got


def account_for(accounts: Iterable[AccountLike], env: Mapping[str, str]) -> str | None:
    """statusline を動かしている Claude Code の設定のフォルダ（CLAUDE_CONFIG_DIR、無ければ ~/.claude）から、アカウントの名前を返す。

    設定に config_dir を書かないアカウントは、既定のフォルダ（~/.claude）のアカウントとして数える。どれにも当たらなければ None。
    """
    home = env.get("HOME") or str(pathlib.Path.home())
    default = os.path.join(home, ".claude")
    current = os.path.normpath(os.path.expanduser(env.get("CLAUDE_CONFIG_DIR") or default))
    for a in accounts:
        if os.path.normpath(a.config_dir or default) == current:
            return a.name
    return None


# プランが引けないときの理由。setup-token のトークンはモデルへの要求しかできず（Claude Code の文書の「Generate a long-lived
# token」）、プランを返す口（/api/oauth/profile）は user:profile の権限が要ると 403 で断る（2026-10-18 に p2・p3 の鍵で確かめた）。
# 応答ヘッダ（anthropic-ratelimit-unified-*）にもプランは出ない。そのため Claude Code がログインのときに書く記録だけを読む。
# 一度ログインしたフォルダは、その後 setup-token の鍵で動かしても記録が残る（2026-10-18 に p3 で見た。setup-token の鍵を環境変数で渡すと、
# ログインより先に使われる。Claude Code の文書の「Authentication precedence」）
NO_PLAN = ("{record} からプラン（Claude Code のログインの記録 oauthAccount の organizationRateLimitTier）が読めない。"
           "setup-token や API キーだけで入るアカウントはこの記録を作らず、setup-token の鍵ではプランを問い合わせられないので、"
           "ツールからは引けない。引けるようにするには、同じアカウントでそのフォルダに一度ログインする（{login}。"
           "書かれるのはそのフォルダのログインだけ）か、ログインしないなら dispatch の設定のそのアカウントに plan を書く"
           "（例 plan = \"default_claude_max_20x\"。教わった値として出す）")


def plan_record(account: AccountLike, env: Mapping[str, str]) -> str:
    """Claude Code がログインの記録（oauthAccount）を書くファイル。設定のフォルダの .claude.json、フォルダを書かないアカウントは
    ~/.claude.json（account_for と同じく、既定のフォルダのアカウントとして数える）。"""
    if account.config_dir:
        return os.path.join(os.path.expanduser(account.config_dir), ".claude.json")
    return os.path.join(env.get("HOME") or str(pathlib.Path.home()), ".claude.json")


def plan_of(account: AccountLike, env: Mapping[str, str]) -> PlanInfo:
    """1 アカウントのプラン。{"name", "tier", "type", "fetched_at", "source", "told", "record", "reason"}。tier が None なら reason に訳を書く。

    tier は Claude Code が記録する organizationRateLimitTier（例 default_claude_max_20x）、type は organizationType（例 claude_max）。
    fetched_at は Claude Code がプランを問い合わせた時刻（ローカルの時差を付けた ISO 8601。記録に無いか読めなければ None）。記録は Claude Code が問い合わせ直す
    まで古いまま（setup-token の鍵で動かしているアカウントは問い合わせ直せない）なので、契約を変えた後は時点を見る。
    source は tier の出どころ。"record" はログインの記録（Anthropic から引いた値）、"told" は設定の plan（持ち主が教えた値）で、
    記録が読めないときだけ使う。told は設定の plan をそのまま写す（記録が読めても入れ、記録と食い違えば render_plan が添える）。
    """
    record = plan_record(account, env)
    told = account.plan
    out: PlanInfo = {"name": account.name, "tier": None, "type": None, "fetched_at": None, "source": None, "told": told,
           "record": record, "reason": None}
    if not account.limits:
        out["reason"] = "使用率の枠の無いアカウント（設定の limits = false）で、プランは無い"
        return out
    kept = (filex.read_dict(record) or {}).get("oauthAccount")
    o: LoginRecord = typing.cast("LoginRecord", kept if isinstance(kept, dict) else {})
    tier = o.get("organizationRateLimitTier")
    if not tier or not isinstance(tier, str):
        if told:
            out.update({"tier": told, "source": "told"})
            return out
        login = (f"CLAUDE_CONFIG_DIR={account.config_dir} " if account.config_dir else "") + "claude auth login"
        out["reason"] = NO_PLAN.format(record=record, login=login)
        return out
    at = o.get("profileFetchedAt")
    try:
        fetched = datetime.datetime.fromtimestamp(at / 1000).astimezone().isoformat(timespec="seconds") if _num(at) else None
    except (OverflowError, OSError, ValueError):
        fetched = None   # 壊れた時刻で、ほかのアカウントの行まで落とさない
    out.update({"tier": tier, "type": o.get("organizationType"), "fetched_at": fetched, "source": "record"})
    return out


def render_plan(p: PlanInfo) -> str:
    """plan_of の 1 件を 1 行にする。例: "p1 default_claude_max_20x（claude_max） 2026-10-15T09:00:00+09:00 時点"。"""
    if not p["tier"]:
        return f"{p['name']} 分からない: {p['reason']}"
    if p["source"] == "told":
        return f"{p['name']} {p['tier']}（設定の plan に書いた値。ログインの記録から読めないので、Anthropic から引いた値でない）"
    kind = f"（{p['type']}）" if p["type"] else ""
    when = f" {p['fetched_at']} 時点" if p["fetched_at"] else ""
    differs = f"。設定の plan の {p['told']} と違う（設定を直すか消す）" if p["told"] and p["told"] != p["tier"] else ""
    return f"{p['name']} {p['tier']}{kind}{when}{differs}"


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] = os.environ, stdin: typing.IO[str] = sys.stdin) -> int:
    a = _parse_args(argv)
    got = _load_accounts(a, env)
    if got is None:
        return 1
    accts, limits_dir = got
    now = time.time()
    if a.cmd == "show":
        snap = limits_probe.read_kept(pathlib.Path(limits_dir) / f"{a.name}.json")
        print(render(a.name, snap, now, limits_store.failure(limits_dir, a.name)))
    elif a.cmd == "probe":
        limits_probe.probe_all(accts, limits_dir, now, limits_probe.Asker(env))
    elif a.cmd == "plan":
        plans = [plan_of(x, env) for x in accts]
        print(json.dumps(plans, ensure_ascii=False, indent=2) if a.json else "\n".join(render_plan(p) for p in plans))
    elif a.cmd == "record":
        _record(accts, limits_dir, env, stdin, now)
    else:
        return _herdr_config(accts, limits_dir)
    return 0


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """コマンドの引数の表を組んで読む。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--accounts", help="herdr-config が書いたアカウントの写し。渡すと設定の TOML を読まない")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show").add_argument("name")
    sub.add_parser("probe")
    sub.add_parser("record")
    sub.add_parser("herdr-config")
    sub.add_parser("plan").add_argument("--json", action="store_true", help="機械向けに JSON の並びで出す")
    return ap.parse_args(argv)


def _load_accounts(a: argparse.Namespace, env: Mapping[str, str]) -> tuple[Sequence[AccountLike], str] | None:
    """(アカウントの並び, 使用率の控えの置き場)。読めなければ理由を出して None。"""
    if a.accounts and a.cmd != "herdr-config":
        try:
            return limits_store.read_snapshot(a.accounts)
        except ValueError as e:
            print(e, file=sys.stderr)
            return None
    import config  # TOML を読む道だけが引く（tomllib は 3.11 から）
    try:
        cfg = config.load(a.config, env)
    except config.ConfigError as e:
        print(e, file=sys.stderr)
        return None
    return cfg.accounts, cfg.limits_dir


def _record(accts: Iterable[AccountLike], limits_dir: str, env: Mapping[str, str], stdin: typing.IO[str], now: float) -> None:
    """statusline の入力から使用率の控えを書く（読めない回・控えを取らないアカウントは書かない）。"""
    try:
        rate_limits: Snapshot | None = json.load(stdin).get("rate_limits")   # 枠の形は控えと同じ
    except (ValueError, AttributeError):
        return  # statusline の入力が読めない回は書かない。statusline の表示を止めない
    name = account_for(accts, env)
    acct = next((x for x in accts if x.name == name), None)
    if acct is None or not acct.limits:
        return
    path = pathlib.Path(limits_dir) / f"{name}.json"
    snap = merge_statusline(limits_probe.read_kept(path), rate_limits, now)
    if snap is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        limits_store.write_json(path, snap)


def _herdr_config(accts: Sequence[AccountLike], limits_dir: str) -> int:
    """herdr の tab_bar_right の設定を出し、アカウントの写しを書く。終わりの値。"""
    try:
        snapshot = pathlib.Path(limits_dir) / limits_store.SNAPSHOT_NAME
        limits_tabbar.herdr_entries(accts, str(HERE / "limits.py"), snapshot)   # 写す前に、行が組めるか（アカウントの数）を確かめる
        entry, picker = limits_tabbar.copy_entry(limits_dir)
        lines = limits_tabbar.herdr_entries(accts, str(entry), snapshot, picker)
        limits_store.write_snapshot(snapshot, accts, limits_dir)
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    print("tab_bar_right = [")
    print("\n".join("  " + x for x in lines))
    print("]")
    print('tab_bar_right_separator = " | "')
    return 0


if __name__ == "__main__":
    sys.exit(main())
