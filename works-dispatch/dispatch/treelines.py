"""--tree の人の読む形（会社・受ける仕事・窓口・部署の行）と、窓に会話が居ない部署の添え字（away_note）。会社と部署を組み立てるのは nodes/tree.py で、ここは組み立てた物を字にするだけ。"""

import time

import rolelaunch
from nodes import role, tree
from ports import term


def _at(t):
    return time.strftime("%m-%d %H:%M", time.localtime(t)) if t else "-"


# 回答待ちのタスクが順番待ちを止めている訳（--tree の行と --nudge の stuck_why の字。{0} はタスク番号、{1} は --wait の訳）
WAIT_BLOCKS = "回答待ちのタスク {0}（{1}）を持ったまま順番待ちを渡していない"


def away_note(d):
    """窓は在るのに会話が居ない部署（talk_away）の「窓 あり」に添える字。--nudge のすること（nudges.nudge）と同じ見分けで言う:
    - 結果報告していないタスクが回答待ち（--wait）でなければ、戻して結果報告を促す手。
    - 回答待ちで順番待ちが渡らずに止まっていれば（wake.wait_blocks）、戻す手（戻った会話の待ち受けが回答待ちのタスクを保留にして次を渡す。
      順番待ちの行の「止まっている」と同じ）。止まっていなければ（裏の会話の今の版の待ち受けが渡す）、戻さなくてよいこと。
    - 回答待ちで順番待ちが空なら、戻さなくてよいこと（答えが来るか次の --ask が戻す）。
    - 結果報告し終えていれば、戻さなくてよいこと（裏の会話の記録は残り、次の --ask が attach で戻してから頼む。用の無い会話を先に戻しても、
      する事が無いままプロセスが残るだけ）。"""
    a = d.get("attrs") or {}
    held = a.get("ask") if a.get("ask") and a.get("delivered") != a["ask"] else None
    name = d.get("name") or d.get("branch")
    if held and a.get("waiting") == held:
        if d.get("wait_blocks"):
            return f"・会話が居ない（タスク番号 {held} は回答待ち。--nudge {name} で戻すと、そのタスクを保留にして順番待ちを渡す）"
        if d.get("queue"):
            return f"・会話が居ない（タスク番号 {held} は回答待ち。順番待ちは裏の会話の待ち受けがそのタスクを保留にして渡すので、戻さなくてよい）"
        return f"・会話が居ない（タスク番号 {held} は回答待ちなので戻さなくてよい。順番待ちにタスクが来たら --ask が戻す）"
    if held:
        return f"・会話が居ない（タスク番号 {held} を結果報告していない。--nudge {name} で戻して結果報告を促す）"
    return "・会話が居ない（受けたタスクは結果報告済みなので attach で戻さなくてよい。次の --ask が戻してから頼む）"


def _skill_line(s):
    """受ける仕事 1 件の行。"""
    return (f"  受ける仕事: {s['name']}" + (f"（{s['description']}）" if s["description"] else "")
            + (f" → {s['role']}" if s["role"] else "")
            + "".join(f"  {k} {s[k]}" for k in ("model", "effort") if s.get(k))
            + (f"  先に使うアカウント {s['account_wish']}" if s.get("account_wish") else "")
            + (f"  起動方法: {(s['start']['every'] + ' ごとか') if s['start']['every'] else ''}--start"
               f"、{s['start']['report_to']} に返す" if s.get("start") else "")
            + (f"（前 {_at(s.get('last_started'))}・次 {_at(s.get('next_start'))}）"
               if "next_start" in s else "")
            + (f"  {s['lifetime']}" if s.get("lifetime") else "")
            + ("  rent-or-buy off" if s.get("rent_or_buy") is False else "")
            + (f"  宛て方 {s['ask']}" if s.get("ask") else ""))


def _desk_lines(c):
    """窓口の行（無ければ空の並び）。"""
    if c.get("desk"):
        desk = c["desk"]   # model・effort はこの会社の本社の窓口だけ（ほかの会社が兼ねる窓口は、その会社の行に出る）
        return [f"  窓口: {desk['name']}（受ける仕事に当たらない件・部署をまたぐ件）"
                + ("".join(f"  {k} {desk[k] or '既定'}" for k in ("model", "effort")) if "model" in desk else "")
                + f"  宛て方 {desk['ask']}"]
    if "desk" in c and c["skills"]:
        return ["  窓口: 名付けていない（本社で持ち主と話す会話から --desk を打つと名付く）"]
    return []


def _tool_line(t):
    """ツール 1 件の行。"""
    return (f"  ツール: {t['role']}/{t['name']}" + (f"（{t['title']}）" if t["title"] else "")
            + f"  片づかなければ {t['fallback_role']} に回す"
            + (f"（先に使うアカウント {t['account']}）" if t.get("account") else "") + f"  外れ {t['misses']} 回")


def _queue_field(d):
    """部署の順番待ちのフィールド（止まっていれば、その訳と動かし方を添える）。"""
    stuck = ("渡す待ち受けが居ない" + ("（窓口の席の会話がもう居ない。窓の会話が --desk で席に付くまで渡らない"
                                      + ("。受けたままのタスクも持っている）" if d.get("holder_gone") else "）")
                                      if d.get("seat_vacant") else
                                      "（受けたままのタスクを持つ会話がもう居ない）" if d.get("holder_gone") else "")
             if d.get("stalled") else WAIT_BLOCKS.format(*d["wait_blocks"]) if d.get("wait_blocks") else
             (f"渡さずに待っている（{d['held']}）" if d.get("held") else None))
    # 受けたままのタスクを持つ会話が居ない形は、--nudge で動かせないことがある（unstick.seat_lost）ので、動かし方を先に見せる
    how = "--dry-run で動かし方を見る" if d.get("holder_gone") or d.get("seat_vacant") else "で動かす"
    return (f"順番待ち {d['queue']} 件（{d['queue_dir']}）"
            + (f"  ! {stuck}（--nudge {d['name'] or d['branch']} {how}）" if stuck else ""))


def _stuck_fields(d):
    """部署の止まりのフィールド（裏の処理を待ったままの会話・畳まれない終わりの印・会話の id の欠け）。"""
    fields = []
    if d.get("long_wait"):
        w = d["long_wait"]
        fields.append(f"! 裏の処理{'（' + str(w['tasks']) + ' 本）' if w.get('tasks') else ''}を待ってターンを終えたまま、"
                      f"{_at(w['since'])} から同じタスクで会話が動いていない（待つ処理が終わらない形かを窓で確かめる）")
    if d.get("finish_stuck"):
        w = d["finish_stuck"]
        fields.append(f"! 終わりの印（--done）が有るのに、裏の処理{'（' + str(w['tasks']) + ' 本）' if w.get('tasks') else ''}を残した"
                      f"{_at(w['since'])} のターンの終わりから畳まれていない（畳む待ち受けが居ない。--retire {d['name'] or d['branch']} で畳む）")
    if d.get("no_talk_id"):
        fields.append("! 会話の id（company.session）が無い（窓の会話が落ちたとき、--ask か --nudge が会話の一覧の部署の場所の会話で戻して書き戻す）")
    return fields


def _department_line(d, i, depts):
    """部署 1 件の行（i は depts の中の順番）。"""
    head = "本社" if d["head_office"] else ("└" if i == len(depts) - 1 else "├")
    fields = [tree.STATES[d["state"]] + (f"（会話 {d['sessions']}）" if d["sessions"] > 1 else "")]
    if d["name"]:
        fields.append(f"会話 {d['name']}")
    fields += [f"役 {d['role'] or '-'}" + (f"（{role.seat_label(d['seat'])}）" if d.get("seat") else ""), f"アカウント {d['account'] or '-'}", f"依頼元 {d['boss'] or '-'}",
               f"窓 {'あり' if d['panes'] else 'なし'}" + (away_note(d) if d.get("talk_away") else "")]
    own = rolelaunch.own_of(d.get("attrs"))
    if any(own.values()):
        # 立てるときに渡した部署だけのモデルと effort（会社の形の受け持ち・役の値より先に効く。rolelaunch.launch_spec）
        fields.append("部署だけの起動の設定 " + "・".join(f"{k} {v}" for k, v in own.items() if v))
    if d.get("queue"):
        fields.append(_queue_field(d))
    fields += _stuck_fields(d)
    if d.get("tool_place"):
        return f"  {head} （ツールの一時の場所）  {d['path']}  ツールが走り終えれば消える。作った処理が居なければ、次にツールを走らせるときと --clean --apply が消す"
    return f"  {head} {d['branch'] or '（ブランチ無し）'}  " + "  ".join(fields)


def _ask_lines(c):
    """動いているタスクの行（無ければ空の並び）。"""
    if not c.get("asks"):
        return []
    out = [f"  動いているタスク（ログでまだ閉じていない物。{len(c['asks'])} 件）:"]
    for a in c["asks"]:
        stamp = time.strftime("%m-%d %H:%M", time.localtime(a["at"])) if a.get("at") else "-"
        out.append(f"    {a['id']}  {stamp}  {a['from'] or '-'} → {a['to'] or '-'}  {a['state']}"
                   + (f"  {a['title']}" if a.get("title") else ""))
    return out


def lines(companies):
    """人の読む形。会社ごとに、頭の行・受ける仕事（と宛て方）・窓口・本社・部署の行。"""
    if not companies:
        return [f"{term.NAME} に開いている会社（git のリポジトリ）も、裏の会話も無い"]
    out = []
    for c in companies:
        where = {"origin": "既定のブランチ", "repo": "リポジトリの中", "settings": "設定の置き場"}.get(c["info_source"])
        out.append(f"{c['name']}  {c['root']}" + (f"  （会社の情報: {where}）" if where else "  （会社の情報なし）"))
        if c["description"]:
            out.append(f"  {c['description']}")
        out += [_skill_line(s) for s in c["skills"]]
        out += _desk_lines(c)
        out += [_tool_line(t) for t in c.get("tools", [])]
        out += [f"  ! {p}" for p in c["problems"] + c.get("health", [])]
        depts = c["departments"]
        out += [_department_line(d, i, depts) for i, d in enumerate(depts)]
        out += _ask_lines(c)
    return out
