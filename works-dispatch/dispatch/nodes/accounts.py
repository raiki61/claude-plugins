#!/usr/bin/env python3
"""accounts ノード: 使用率の控えと動いている会話の数から、選べるアカウントとその順を決める（設計書のセクション 2 の 3）。外には書かない
（--pick だけは、古い控えを取り直す。limits.py の probe と同じく、古いアカウントにだけ出力 0 トークンで問い合わせる）。

- 週の枠（seven_day）か 5 時間の枠（five_hour）の使用率が上限に達したアカウントは選ばない。使用率は 1% 刻みの整数で届き、ちょうど上限の値は上限を超えている見込みがあるので、上限ちょうども選ばない。
- 切り替わりの時刻（resets_at）が過ぎた枠は、切り替わった後なので使用率 0 とみなす。
- 選べるものを、次の順に並べる（持ち主の決め 2026-11-30「それなら早く使い切ったほうが良いとかっていう考え方ない？」「95ぐらいまで」。
  タスク 8467bf。前の 2026-10-29 の pace の式〔週の残り ÷ 切り替わりまでの時間〕を置き換えた）。
  1. 区切りで早めに移す目安（設定の move_early_percent。既定 93）に、5 時間か週の枠が達し、その枠が move_early_reset_hours（既定 1 時間）より
     先まで戻らないアカウント（held）は後ろ。立てても区切りで early がほかへ移すので、立ててすぐ移す往復をしない。全部が held なら held の中で選ぶ。
  2. 点数（score）の高い順。点数は urgency の式で、5 時間の枠の上限までの残りの割合を、週の切り替わりまでの時間で割った物。
     週の切り替わりの早いアカウントから使い切り（早く期限の来る枠から使う。残りの少ないアカウントも上限の手前まで使い、
     残りの多いアカウントを後に取っておく）、5 時間の枠を使うほど滑らかに下がる（5 時間の枠を先に食い潰さない）。
  同じ点数なら、そのアカウントで動いている会話の数の少ない順、次に設定の順。
- 使える時間帯（設定の hours）の外のアカウントと、時間帯の終わりまで設定の hours_margin_minutes（既定 30 分。ちょうども含む）を切ったアカウントは選ばない。
  終わりで要求が断られ、ターンの途中で切られるため。日をまたぐ時間帯は始まった日の物として見る。
- 控えが無い・読めないアカウントは、使用率が分からないものとして選べる側に残し、順の最後に置く（D7）。
- 控えの新しいアカウントで 5 時間の枠が null なら、5 時間の枠の無いアカウント（2026-11-01 から、いちばん上のサブスクリプション）と見る。
  週の枠だけで上限と点数を決め（点数の 5 時間の項は 1。週の切り替わりの早い順そのもの）、行の absent に枠の名を載せ、選んだ訳には「5 時間の枠なし」と出す（「不明」は、
  控えが無い・古い・枠の中の値が読めないときだけ）。
- 使用率の枠の無いアカウント（設定の limits = false。Ollama・Foundry など）は控えを読まず、控えの無いものと同じに扱う。
- 名指しのときだけ使うアカウント（設定の named_only = true。弱いモデルへ読み替わる中継など）は、自動では選ばない（eligible を偽にする）。
  使用率と時間帯で外れていなければ named_ok を真にし（訳は NAMED_ONLY）、会社の形の役か受け持ちが account で名指したとき（prefer）と、
  --move --account・区切りの名指し（early の wish）で名指したときだけ使う。会社の形の名指しが使えなければ、ほかのアカウントへ回さない（prefer の strict）。
- 動いている会話は、`claude agents --json` の 1 件のうち、背景の会話は state が working・blocked のもの、state の無い対話の会話は status が busy のもの。
  アカウントの一覧を読めなければ 0 件とみなして先へ進み、注記を出す。

使い方:
  python3 nodes/accounts.py [--config <パス>] [--out <パス>] [--now <Unix 時刻>]   … 全部のアカウントの順を JSON で出す
  python3 nodes/accounts.py --pick [--json] [--no-probe] [--config <パス>]          … 1 つ選び、名前と起動コマンドを出す
--pick は、人が読む 1 行（「<名前>: <起動コマンド> — <選んだ訳>」）を標準出力に、注記を標準エラーに出す。--json は、選んだ 1 件（pick）と
全部の順（accounts）と注記（notes）と取り直しの結果（probe・unchecked）を JSON で出す。選べるアカウントが無ければ、終了の値は 1。
--pick の取り直しは全体で PICK_PROBE_BUDGET 秒まで（1 回の問い合わせは limits_probe.FETCH_WAIT 秒で切れる）で、取り直せなかった
アカウントは前の控えのまま選ぶ（控えが 3 時間より古いか無ければ、使用率が分からない物として順の最後）。そのアカウントは unchecked に
名前と訳を載せ、注記にも出す（通信が返らない間も、呼び手の時間切れより先に答えを返すため。タスク 27f431）。
"""

import argparse
import os
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ports import chat  # noqa: E402
import config  # noqa: E402
import jsonio  # noqa: E402
from vendor import multi_account  # noqa: E402

# Windows の既定の標準出力は cp1252 などで、日本語を書くと UnicodeEncodeError で落ちる。UTF-8 に直す
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# 使用率と使える時間帯から順を決める部分は、複数アカウントの部品（vendor/multi_account.py。正本はリポジトリ直下の multi-account/）に在る。
# ここからも同じ名前で読めるようにする（呼ぶ側と試験はこのモジュールの名前を使う）
WINDOWS = multi_account.WINDOWS
WEEK_HOURS = multi_account.WEEK_HOURS
MIN_HOURS = multi_account.MIN_HOURS
NAMED_ONLY = multi_account.NAMED_ONLY
_window = multi_account.window
opening = multi_account.opening
shut = multi_account.shut
_reopens = multi_account.reopens
urgency = multi_account.urgency
lasting_hot = multi_account.lasting_hot
rank = multi_account.rank
named = multi_account.named
next_look = multi_account.next_look
_pct = multi_account.pct
_left = multi_account.left
why = multi_account.why
RUNNING_STATES = ("working", "blocked")  # 背景の会話の state のうち、動いているもの
# --pick の取り直しの全体の時間の上限（秒）。多くて PICK_PROBE_BUDGET + limits_probe.FETCH_WAIT と鍵の探しの分（50 秒ほど）で答えを返し、
# 呼び手の時間切れ（my_notes の research.py は 120 秒）より先に返す
PICK_PROBE_BUDGET = 30
UNCHECKED = ("failed", "over_budget")   # 取り直しの結果（limits_probe.probe_all）のうち、使用率を確かめられなかった物


def is_running(item):
    """`claude agents --json` の 1 件が動いている会話か。背景の会話は state、state の無い対話の会話は status で見る。
    確かめの画面で人の答えを待つ waiting もターンの途中なので数える（裏の会話の同じ待ちは state が blocked で数えている）。"""
    state = item.get("state")
    if state is not None:
        return state in RUNNING_STATES
    return item.get("status") in chat.MID_TURN


def count_running(listed):
    """listed: アカウントの名 → そのアカウントの `claude agents --json` の並び。返すのは名 → 動いている会話の数。"""
    return {name: sum(1 for s in items if isinstance(s, dict) and is_running(s)) for name, items in listed.items()}


def gather_running(accounts, list_sessions):
    """アカウントごとに会話の一覧を読み、動いている会話を数える。読めないアカウントは 0 件とみなし、注記を返す。"""
    listed, notes = {}, []
    for a in accounts:
        try:
            listed[a.name] = list_sessions(a.config_dir)
        except (chat.Error, OSError) as e:
            listed[a.name] = []
            notes.append(f"アカウント {a.name} の動いている会話を数えられない（{e}）。0 件とみなした")
    return count_running(listed), notes


def count_open(items):
    """1 つのアカウントの `claude agents --json` の並びのうち、終わっていない会話の数。背景の会話は state が done・failed・stopped の
    どれでもないもの（待機中も数える。次のタスクでいつ動き出すか分からない）、state の無い対話の会話は動いているもの（is_running）。"""
    return sum(1 for s in items if isinstance(s, dict) and (s.get("state") not in (None, "done", "failed", "stopped")
                                                             if s.get("state") is not None else is_running(s)))


def prefer(rows, wish, open_count, who, max_open=1, strict=False):
    """会社の形の役か受け持ちが名指したアカウント wish（rolelaunch.launch_account）を、使えるなら rows（rank の並び）の頭に出す。(並び, 注記)。
    open_count は wish のアカウントの終わっていない会話の数（count_open）、who は名指した所（注記に出す。例「役 写しの後始末」）。
    max_open は wish のアカウントに開いていてよい終わっていない会話の数（設定の max_open。既定 1 は、同時に 1 件しか走らない口に合わせた数）。
    使えないと見るのは、rows に無い（設定に無いか、同じ名前の会話が在って避けた）・選べない（使用率の上限か、使える時間帯の外か終わる
    手前。rank の eligible。名指しのときだけ使うアカウントは named_ok）・終わっていない会話が max_open 件以上在る、とき。そのときは rows のまま
    （今の選び方の順）にし、名指しを使わなかった訳を注記にする。strict（wish が名指しのときだけ使うアカウント）なら、ほかのアカウントへ
    回さずに空の並びを返す（そのアカウントでしか動かないモデルを名指した役が、黙って別のモデルで立たないため）。名指しが無ければ (rows, None)。"""
    if not wish:
        return rows, None
    row = next((r for r in rows if r["name"] == wish), None)
    bad = ("振れるアカウントの中に無い（設定の accounts に無いか、同じ名前の会話が在るので避けた）" if row is None
           else row["reason"] if not (row["eligible"] or row.get("named_ok"))
           else f"終わっていない会話が {open_count} 件在り、設定の max_open（{max_open}）に達した" if open_count >= max_open else None)
    if bad and strict:
        return [], (f"{who} が名指したアカウント {wish} は{bad}。名指しのときだけ使うアカウント（named_only）なので、"
                    "ほかのアカウントでは立てない")
    if bad:
        return rows, f"{who} が名指したアカウント {wish} は{bad}ので、使用率の順で選ぶ"
    return named(rows, wish), None


def kept(value):
    """属性 company.move-kept の字（起動できなかったアカウントの名前を , でつないだ物）を名前の集まりに。"""
    return {x for x in (value or "").split(",") if x}


def kept_with(value, name):
    """属性 company.move-kept の字に name を足した字。1 つだけ覚えると、起動できない部署で 2 つの移る先を交互に選び直し続ける
    （2026-10-29、works-factory の変更のレビューが main → p1・main → p2 を約 25 秒おきに 30 回ほど繰り返した）。"""
    return ",".join(sorted(kept(value) | {name}))


def early(rows, old, early_percent, reset_hours, now, wish=None, avoid=None):
    """区切りで早めに移すか（--move --if-changed と待ち受け）。rows は rank の並び、old は今のアカウント、wish は持ち主か窓口が
    --move で名指したが、ターンの途中で移せなかったアカウント（属性 company.move-to）。avoid は前に早めに移そうとして起動できなかった
    アカウントの並び（属性 company.move-kept の字。kept で読む。選び直すと区切りのたびに止めて戻すのを繰り返す）。
    {"to": 移る先か None, "why": 移す訳か移さない訳, "kind": move・wish・soon・none・bad・hours・hours_none}。移す訳の無いとき（まだ目安に届かない・控えが無い）は None。
    - wish が在れば、それが選べて（上限に届かず、使える時間帯の中で）今のアカウントと違えば移る先にする（使用率の目安を待たない）。
    - 今のアカウントが使える時間帯の外か終わる手前（rank の shut）なら、選べるほかのアカウントのうち rank の順の頭へ移す（kind hours）。
    - 今のアカウントの 5 時間か週の枠が early_percent に達し、達した枠のどれかが reset_hours より先まで戻らなければ、
      使用率が分かり、高い方の枠が early_percent に届かないほかのアカウントのうち、rank の順の頭へ移す。"""
    avoid = kept(avoid)
    if wish and wish != old:
        row = next((r for r in rows if r["name"] == wish), None)
        if row and (row["eligible"] or row.get("named_ok")) and wish not in avoid:
            return {"to": wish, "why": f"--move で名指したアカウント {wish} へ、区切りまで待って移す", "kind": "wish"}
        bad = ("設定に無い" if row is None else "前に起動できなかった" if wish in avoid
               else "使える時間帯の外か終わる手前な" if row.get("shut") else "使用率が上限に達した")
        mine = next((r for r in rows if r["name"] == old), None)
        if not (mine and mine.get("shut")):   # 今のアカウントが時間帯で選べないなら、名指しが使えなくても下でほかへ移す
            return {"to": None, "why": f"--move で名指したアカウント {wish} は{bad}ので移さない", "kind": "bad"}
    mine = next((r for r in rows if r["name"] == old), None)
    if mine and mine.get("shut"):
        # 使える時間帯の外になる前に移す。移る先は rank の順の頭（使用率の分からないアカウントも、目安を見ずに選べる）
        to = next((r["name"] for r in rows if r["name"] != old and r["name"] not in avoid and r["eligible"]), None)
        if to is None:
            return {"to": None, "why": f"アカウント {old} は{mine['reason']}が、選べるほかのアカウントが無いので移さない", "kind": "hours_none"}
        return {"to": to, "why": f"アカウント {old} は{mine['reason']}（時間帯の外になる前に、区切りで移す）", "kind": "hours"}
    if not mine or not mine["known"]:
        return None
    hot = [k for k in WINDOWS if mine[k]["used"] is not None and mine[k]["used"] >= early_percent]
    if not hot:
        return None
    use = "・".join(f"{'週' if k == 'seven_day' else '5 時間'}の枠 {mine[k]['used']:g}%" for k in hot)
    lasting = lasting_hot(mine, early_percent, reset_hours, now)
    if not lasting:
        return {"to": None, "why": f"アカウント {old} の{use}は目安 {early_percent}% に達したが、{reset_hours:g} 時間以内に戻るので移さない",
                "kind": "soon"}
    to = next((r["name"] for r in rows if r["name"] != old and r["name"] not in avoid and r["eligible"] and r["known"]
               and r["peak"] is not None and r["peak"] < early_percent), None)
    if to is None:
        return {"to": None, "why": f"アカウント {old} の{use}が目安 {early_percent}% に達したが、使用率がそれに届かないほかのアカウントが無いので移さない",
                "kind": "none"}
    return {"to": to, "why": f"アカウント {old} の{use}が目安 {early_percent}% に達した（上限に当たる前に、区切りで移す）", "kind": "move"}


def unchecked(probed, limits):
    """取り直しの結果 probed（limits_probe.probe_all の返り。取り直していなければ None）のうち、確かめられなかったアカウントの
    [{"name", "reason", "since"}]。since は使った控え limits[名] の枠の updated_at の古い方（Unix 時刻。控えが無いか時刻が無ければ None）。"""
    out = []
    for name, got in (probed or {}).items():
        if got.get("result") not in UNCHECKED:
            continue
        raw = limits.get(name) or {}
        times = [w["updated_at"] for w in (raw.get(k) for k in WINDOWS)
                 if isinstance(w, dict) and isinstance(w.get("updated_at"), (int, float))]
        out.append({"name": name, "reason": got.get("reason"), "since": int(min(times)) if times else None})
    return out


def unchecked_note(item, now):
    """unchecked の 1 件の注記の文。"""
    since = item["since"]
    if since is None:
        used = "控えの時刻が分からない（控えが無ければ、使用率の分からない物として順の最後に置いた）"
    else:
        at = f"{time.strftime('%m-%d %H:%M', time.localtime(since))}（{_left(now - since)}前）の控え"
        used = (f"{at}は {multi_account.TRUST_HOURS} 時間より古いので、使用率の分からない物として順の最後に置いた"
                if now - since > multi_account.TRUST_HOURS * 3600 else f"{at}の値で選んだ")
    return f"アカウント {item['name']} の使用率を取り直せなかった（{item['reason']}）。{used}"


def overview(accts, env):
    """アカウントの一覧の 1 件ずつの {name, named_only, max_open, limits, hours, models}。models はモデルの別名の読み替え先
    （chat.model_aliases。正本はそのアカウントの設定のフォルダの settings.json で、ここでは読むだけ）。--tree と --check が出す。"""
    return [{"name": a.name, "named_only": getattr(a, "named_only", False), "max_open": getattr(a, "max_open", 1), "limits": a.limits,
             "hours": a.hours.text if a.hours else None,
             "models": chat.model_aliases(config.effective_config_dir(a, env), env)} for a in accts]


ALIAS_LABEL = {"subagent": "サブエージェント", "default": "既定"}   # overview の models のキーで、別名（opus など）でない物の出し方


def overview_lines(items):
    """overview の人が読む行。見出しと 1 アカウント 1 行。読み替え先は、同じモデルに読み替わる別名をまとめて出す。"""
    out = ["アカウント（選び方: 自動 は使用率の順で選ぶ、名指しだけ は会社の形の account か --move --account で名指したときだけ。"
           "モデルは別名の読み替え先と既定のモデルで、各アカウントの設定のフォルダの settings.json の env と model から読む。そこに書いていない物は出さない）:"]
    for x in items:
        to = {}
        for alias, model in x["models"].items():
            to.setdefault(model, []).append(ALIAS_LABEL.get(alias, alias))
        out.append("  " + "  ".join([x["name"], "名指しだけ" if x["named_only"] else "自動"]
                                    + ([f"名指しで同時 {x['max_open']} 件まで"] if x.get("max_open", 1) != 1 else [])
                                    + ([] if x["limits"] else ["使用率の枠なし"])
                                    + ([f"時間帯 {x['hours']}"] if x["hours"] else [])
                                    + (["モデル " + "、".join(f"{'・'.join(a)} → {m}" for m, a in to.items())] if to else [])))
    return out


def _default_ports(env):
    """会話の一覧・控えの取り直しの口。入口（dispatch.py）と同じ口の束（wiring.Ports）を使う。config_dir の無いアカウントの会話は、
    このコマンドを打った会話のアカウントでなく、作業場のペインで新しく起きるログインのシェルのフォルダで読むため（wiring.Ports.account_env）。
    wiring は関数の中で読む。このモジュールを読む待ち受け（wake_hook.py）と入口は rank などだけを使うので、外への口の束を起動の時に
    読まずに済ませる（循環を避けるためではない。wiring はこのモジュールを読まない）。"""
    import wiring
    return wiring.Ports(env=env)


def main(argv=None, env=os.environ, ports=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--out")
    ap.add_argument("--now", type=float, help="時刻を固定する（試験用）。省くと今")
    ap.add_argument("--pick", action="store_true", help="1 つ選び、名前と起動コマンドを出す")
    ap.add_argument("--json", action="store_true", help="--pick の結果を JSON で出す")
    ap.add_argument("--no-probe", action="store_true", help="--pick で、古い控えを取り直さない")
    a = ap.parse_args(argv)
    try:
        cfg = config.load(a.config, env)
    except config.ConfigError as e:
        print(e, file=sys.stderr)
        return 2
    ports = ports or _default_ports(env)
    now = a.now or ports.now()
    metered = [x.name for x in cfg.accounts if x.limits]
    probed = None
    if a.pick and not a.no_probe:
        probed = ports.refresh_limits(cfg, metered, force=False, budget=PICK_PROBE_BUDGET)
    running, notes = gather_running(cfg.accounts, ports.list_sessions)
    lim = ports.read_limits(cfg.limits_dir, metered)
    rows = rank(cfg.accounts, lim, cfg.limit_percent, now, running, margin_minutes=cfg.hours_margin_minutes,
                early_percent=cfg.early_percent, early_reset_hours=cfg.early_reset_hours)
    missed = unchecked(probed, lim)
    notes += [unchecked_note(x, now) for x in missed]
    if not a.pick:
        jsonio.dump({"accounts": rows, "notes": notes}, a.out)
        return 0
    head = rows[0] if rows and rows[0]["eligible"] else None
    pick = None if head is None else {"name": head["name"], "command": head["command"], "config_dir": head["config_dir"],
                                      "why": why(head, now)}
    if a.json:
        jsonio.dump({"pick": pick, "accounts": rows, "notes": notes, "probe": probed, "unchecked": missed}, a.out)
    elif pick:
        print(f"{pick['name']}: {pick['command']} — {pick['why']}")
    else:
        print("選べるアカウントが無い: " + "／".join(f"{r['name']}（{r['reason']}）" for r in rows), file=sys.stderr)
    if not a.json:
        for n in notes:
            print(f"注記: {n}", file=sys.stderr)
    return 0 if pick else 1


if __name__ == "__main__":
    sys.exit(main())
