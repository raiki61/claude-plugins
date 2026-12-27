"""選び方。使用率の控えと使える時間帯から、アカウントを選ぶ順に並べ（rank）、頭の 1 件を選んだ訳を文にする（why）。

shared-copy: libs/multi-account/multi_account_lib/ranking.py
**この本文は複数のプラグインに写しで在る**。正本はリポジトリ直下の `libs/multi-account/multi_account_lib/` で、写しを直さない（決まりは __init__.py）。
"""

import datetime
from typing import NamedTuple

from .settings import DEFAULT_EARLY_PERCENT, DEFAULT_EARLY_RESET_HOURS, DEFAULT_HOURS_MARGIN_MINUTES, zone_of
from .usage import TRUST_HOURS, WINDOWS, stale

# 公開の口（使う側が読んでよい名前。docs/standards/shared-libraries.md の決まり 4）
__all__ = ["WEEK_HOURS", "MIN_HOURS", "NAMED_ONLY", "window", "opening", "shut", "reopens", "urgency", "lasting_hot",
           "Rules", "rank", "named", "pct", "left", "why"]

WEEK_HOURS = 7 * 24   # 週の枠の長さ。切り替わりの時刻が分からない週の枠は、今から 1 週間で切り替わるとみなす
MIN_HOURS = 1   # 週の切り替わりまでの時間の下限。切り替わりの直前で点数が際限なく大きくならないため
NAMED_ONLY = "名指しのときだけ使うアカウント（設定の named_only = true）"   # 自動で選ばない訳


class Rules(NamedTuple):
    """順を決める線。設定（settings.Settings）が同じ名前の属性で持つので、使う側はふつう設定をそのまま渡す。"""
    limit_percent: float   # 使用率がここに達したアカウントは選ばない
    early_percent: float = DEFAULT_EARLY_PERCENT   # 早めに移す目安
    early_reset_hours: float = DEFAULT_EARLY_RESET_HOURS   # 目安に達した枠が、この時間以内に戻るなら後ろに回さない
    hours_margin_minutes: float = DEFAULT_HOURS_MARGIN_MINUTES   # 使える時間帯の終わりのこの分数より手前からは選ばない


def window(raw, now):
    """控えの 1 つの枠を {used, resets_at} にする。切り替わりの過ぎた枠は used 0・resets_at None。"""
    if not isinstance(raw, dict):
        return {"used": None, "resets_at": None}
    used, at = raw.get("used_percentage"), raw.get("resets_at")
    if isinstance(at, (int, float)) and at <= now:
        return {"used": 0, "resets_at": None}
    return {"used": used if isinstance(used, (int, float)) else None,
            "resets_at": int(at) if isinstance(at, (int, float)) else None}


def opening(hours, now):
    """使える時間帯 hours（Hours）の今 now の様子。{"open": 中か, "closes_at": 中なら終わりの Unix 時刻, "opens_at": 外なら次の始まり}。"""
    tz = zone_of(hours.zone)
    day = datetime.datetime.fromtimestamp(now, tz).date()
    starts = [datetime.datetime(d.year, d.month, d.day, tzinfo=tz) + datetime.timedelta(minutes=hours.start)
              for d in (day - datetime.timedelta(days=1), day, day + datetime.timedelta(days=1))]
    for s in starts:
        begin, end = s.timestamp(), (s + datetime.timedelta(minutes=hours.length)).timestamp()
        if begin <= now < end:
            return {"open": True, "closes_at": int(end), "opens_at": None}
    return {"open": False, "closes_at": None, "opens_at": int(next(s.timestamp() for s in starts if s.timestamp() > now))}


def shut(hours, now, margin_minutes):
    """使える時間帯の外か、終わりまで margin_minutes を切ったなら、訳の文。ほかは None。"""
    if hours is None or hours.length >= 24 * 60:
        return None   # 一日中（00:00-24:00）は、日の境目で終わらない
    got = opening(hours, now)
    if not got["open"]:
        at = datetime.datetime.fromtimestamp(got["opens_at"], zone_of(hours.zone)).strftime("%H:%M")
        return f"使える時間帯（{hours.text}）の外（次は {at} {hours.zone} に始まる）"
    if got["closes_at"] - now <= margin_minutes * 60:
        return f"使える時間帯（{hours.text}）が {left(got['closes_at'] - now)}後に終わる（終わりの {margin_minutes:g} 分前からは選ばない）"
    return None


def reopens(hours, now):
    """使える時間帯 hours の外か終わる手前なら、次に時間帯が始まる Unix 時刻。"""
    got = opening(hours, now)
    return got["opens_at"] if not got["open"] else opening(hours, got["closes_at"])["opens_at"]


def urgency(seven_day, five_hour, limit_percent, now):
    """選ぶ順の点数。5 時間の枠の上限までの残りの割合 ÷ 週の切り替わりまでの時間（MIN_HOURS より短くしない）。週の切り替わりの早いほど高い。
    枠は window の形。使用率の分からない枠と、控えに無い枠（5 時間の枠の無いアカウント）は 0% とみなす（その項は 1）。上限に達した枠が在れば 0。
    週の残りの量は点数に入れない（残りの少ないアカウントも、切り替わりが早ければ先に上限の手前まで使う）。週の上限は eligible で外す。"""
    used7, used5 = seven_day["used"] or 0, five_hour["used"] or 0
    if used7 >= limit_percent:
        return 0.0
    at = seven_day["resets_at"]
    hours_left = WEEK_HOURS if at is None else max((at - now) / 3600, MIN_HOURS)
    return (max(limit_percent - used5, 0) / limit_percent) / hours_left


def lasting_hot(windows, early_percent, reset_hours, now):
    """早めに移す目安 early_percent に達し、reset_hours より先まで戻らない枠の名の並び。windows は枠の名 → window の形。"""
    return [k for k in WINDOWS if windows[k]["used"] is not None and windows[k]["used"] >= early_percent
            and (windows[k]["resets_at"] is None or windows[k]["resets_at"] - now > reset_hours * 3600)]


def _barred(a, w, rules, now):
    """アカウント a を選べない (訳の並び, 選べるようになる時刻, 時間帯で閉じているか)。時刻は、訳が無いか、時刻の分からない訳が在れば None。
    w は枠の名 → window の形。"""
    over = [k for k in WINDOWS if w[k]["used"] is not None and w[k]["used"] >= rules.limit_percent]
    closed = shut(a.hours, now, rules.hours_margin_minutes)
    why = [f"{k} が {w[k]['used']}% で上限 {rules.limit_percent}% に達した" for k in over] + ([closed] if closed else [])
    ends = [w[k]["resets_at"] for k in over] + ([reopens(a.hours, now)] if closed else [])
    return why, max(ends) if ends and None not in ends else None, closed is not None


def _row(a, limits, rules, now, running):
    """アカウント 1 つの行（rank の 1 要素）。"""
    raw = limits.get(a.name) if a.limits else None
    old = stale(raw, now)   # 古い控え（取り直せていない）は、使用率が分からない物と同じに扱う
    known = isinstance(raw, dict) and not old
    w = {k: window(raw.get(k) if known else None, now) for k in WINDOWS}
    used = [w[k]["used"] for k in WINDOWS if w[k]["used"] is not None]
    last = [window(raw.get(k), now)["used"] for k in WINDOWS] if old else []
    why_not, opens, closed = _barred(a, w, rules, now)
    named_only = getattr(a, "named_only", False)
    return {
        "name": a.name,
        "command": a.command,
        "config_dir": a.config_dir,
        "seven_day": w["seven_day"],
        "five_hour": w["five_hour"],
        "known": known,
        "absent": [k for k in WINDOWS if known and raw.get(k) is None and any(isinstance(raw.get(j), dict) for j in WINDOWS)],
        "stale": old,
        "stale_over": any(u is not None and u >= rules.limit_percent for u in last),
        "eligible": not why_not and not named_only,
        "reason": "、".join(why_not) or (NAMED_ONLY if named_only else None),
        "named_only": named_only,
        "named_ok": named_only and not why_not,
        "eligible_at": None if named_only else opens,
        "hours": a.hours.text if a.hours else None,
        "shut": closed,
        "score": urgency(w["seven_day"], w["five_hour"], rules.limit_percent, now) if known else None,
        "held": known and bool(lasting_hot(w, rules.early_percent, rules.early_reset_hours, now)),
        "peak": max(used) if used else None,
        "running": running.get(a.name, 0),
    }


def rank(accounts, limits, rules, now, running=None):
    """アカウントを選ぶ順に並べた行の並び。limits は名 → 控え（read_usage の形）、rules は順を決める線（Rules か設定）、running は名 → 動いている会話の数（無い名は 0）。
    並びは、選べる（eligible）物 → 使用率の分かる（known）物 → 早めに移す目安に達していない（held でない）物 → 点数（score。urgency）の
    高い順 → 動いている会話の少ない順 → 設定の順。
    - eligible: 使用率の上限に達した枠が無く、使える時間帯の中で、名指しのときだけ使うアカウントでない。reason は選べない訳。
    - known: 控えが在り、古くない（stale でない）。古い控えは使用率の分からない物と同じに扱い、stale を真にする。stale_over は、
      古い控えの最後の値で上限に達していたか。
    - held: 早めに移す目安 rules.early_percent に達した枠が rules.early_reset_hours より先まで戻らないか（lasting_hot。known のときだけ）。
    - shut: 使える時間帯の外か、終わりまで rules.hours_margin_minutes を切ったか。
    - eligible_at: 選べないアカウントがまた選べるようになる時刻（上限に達した枠の切り替わりと、使える時間帯の始まりの遅い方。
      分からなければ None。名指しのときだけ使うアカウントは自動では選べるようにならないので None）。
    - named_ok: 名指しのときだけ使うアカウントで、上限にも時間帯にも外れていない（名指せば使える）か。
    - absent: known なのに null だった枠の名の並び（5 時間の枠の無いアカウントなら ["five_hour"]）。どの枠も null のときは空。"""
    rows = [_row(a, limits, rules, now, running or {}) for a in accounts]
    # 並べ替えは安定なので、同じ順の物は設定の順に残る
    return sorted(rows, key=lambda r: (not r["eligible"], not r["known"], r["held"], -(r["score"] or 0), r["running"]))


def named(rows, name):
    """名指したアカウント name を rows（rank の並び）の頭に出す。名指しのときだけ使うアカウントで名指せば使える（named_ok）なら、
    その行を選べる（eligible）にする。ほかの行はそのまま。"""
    row = next((r for r in rows if r["name"] == name), None)
    if row is None:
        return rows
    return [{**row, "eligible": True} if row.get("named_ok") else row] + [r for r in rows if r is not row]


def pct(v):
    return "不明" if v is None else f"{v:g}%"


def left(sec):
    h, m = divmod(max(int(sec), 0) // 60, 60)
    return f"{h} 時間 {m} 分" if h else f"{m} 分"


def why(row, now):
    """順の頭に来た 1 件を選んだ訳を、人が読む 1 文にする。"""
    tail = f"動いている会話 {row['running']} 件"
    if row.get("stale"):
        return f"使用率が分からない（控えが {TRUST_HOURS} 時間より古い。取り直せていない）。{tail}"
    if not row["known"]:
        return f"使用率が分からない（控えが無いか、使用率の枠の無いアカウント）。{tail}"
    at = row["seven_day"]["resets_at"]
    reset = "週の枠の切り替わりの時刻は不明" if at is None else f"週の枠は {left(at - now)}後に切り替わる"
    held = "。使用率の分かるどのアカウントも区切りで早めに移す目安に達しているので、その中で選んだ" if row.get("held") else ""
    five, formula = ((f"5 時間 {pct(row['five_hour']['used'])}", "5 時間の残りの割合 ÷ 週の切り替わりまでの時間")
                     if "five_hour" not in row.get("absent", ()) else
                     ("5 時間の枠なし", "1 ÷ 週の切り替わりまでの時間。5 時間の枠が無いので、その残りの割合は掛けない"))
    return (f"{five}・週 {pct(row['seven_day']['used'])}（{reset}）で、点数 {row['score']:.3f}（{formula}。早く切り替わる物から使い切る）が"
            f"選べるものの中で最も高い{held}。{tail}")
