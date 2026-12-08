"""結果報告の流れ（入口の dispatch.py --deliver。会社の形の設計 4.5・4.10 の 3・9.2）。

--deliver <要約のファイル>（deliver_summary）: 部署の場所から、要約の項目がそろっているかを確かめ（欠けていれば送らずに欠けた項目を返す）、
役に結果報告の検査（会社の形の deliver_check）が在れば走らせ（0 以外で終われば送らずに検査の出力を返す。deliver.gate）、
依頼元の受信箱に置き、依頼元（「依頼元の会社/company.boss」。引けなければ company.boss-session の会話）の待ち受けが居ればその
ログに知らせの 1 行を足す。居なければ、窓に打たずに依頼元の会話の宛先へログの知らせを置き、--say と同じに待ち受けに渡させる
（says.asker_route・says.post_to_asker）。属性に結果報告済み（company.delivered）を書く。
--for <タスク番号> を添えれば、--forward で回して閉じたタスクの依頼元（ログの forwarded の行）か、cause 付きの --ask で回した子のタスクの
元のタスクの依頼元（元のタスクの kind ask の行）へ返し、今受けているタスクは閉じない。

orders.py から分けた（orders.py と landing.py が互いを import する循環を解くため。結果報告の後のメインブランチのそろえ〔follow_main〕が
landafter〔旧 landing〕を読む。タスク 431aaa）。Stop フック（orders.py stop）はこのファイルを読まない。
"""

import json
import os
import pathlib
import subprocess
import sys

import config
import convos
import endings
import gitx
import installed
import landafter
import askboss
import orders
import roster
import says
import todo
import deliver_front
import deliver_target
import wakemark
import wakenames
from nodes import deliver, handover, land, provision, tools, tree, wake
from ports import term
from taskcore import ledger, remind, states
from taskcore import questions as Q


def forwarded_ask(inbox, ask_id):
    """--deliver --for の引き当て: 受信箱のログから、回した元のタスク（id）か回した先のタスク（child）が ask_id の forwarded の行の
    最後の 1 件。無ければ None。"""
    rows = [r for r in deliver.records(inbox) if r.get("kind") == "forwarded" and ask_id in (r.get("id"), r.get("child"))]
    return rows[-1] if rows else None


def caused_ask(rows, ask_id):
    """--deliver --for の 2 つ目の引き当て: cause 付きの --ask で回した子のタスク（受けたタスクを閉じずに、未解決の質問などをほかの部署へ
    回した物）。ask_id が子の番号（kind ask の行の id）か、子を出した元の番号（その行の cause）なら、子の行の cause_boss（--ask が
    書く）か、それが無ければ元の番号の kind ask の行（依頼元の受信箱のログに在る。依頼元が部署でない会話でも、別の会社でも在る）から
    依頼元を組み立て、forwarded の行と同じ形（id と boss）で返す。無ければ None。rows は会社をまたいでたどったログの行（todo.inboxes_from）。"""
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("cause")]
    # 子の番号に当たる行を先に見る（cause で当てると、子がさらに回した孫の行を拾う）。同じタスク番号の行が何本も在れば最初の行
    # （--take で回し直した行は、回し直した部署が受けているタスクを cause に書く）
    children = [r for r in asks if r.get("id") == ask_id] or [r for r in asks if r.get("cause") == ask_id]
    if not children:
        return None
    origin = children[0]["cause"]
    if isinstance(children[0].get("cause_boss"), dict):
        return {"id": origin, "boss": children[0]["cause_boss"], "from": children[0].get("from")}
    # cause_boss を書く前の版の行: 元のタスクの行の依頼元（ログの行のファイルの置き場や作業場からたどれた受信箱に在る物だけ）
    asks = [r for r in rows if r.get("kind") == "ask" and r.get("id") == origin and r.get("file") and r.get("from")]
    if not asks:
        return None
    sender = asks[-1]["from"]
    return {"id": origin, "from": children[0].get("from"),
            "boss": {"name": sender.get("name"), "session": sender.get("session"), "account": sender.get("account"),
                                   "pane": None, "inbox": os.path.dirname(asks[-1]["file"])}}


def sent_elsewhere(record, rows, ask_id, attrs, top):
    """--deliver --for で引き当てた行（forwarded の行か、cause 付きの子のタスクの行）を書いたのがこの部署でなければ、止める訳を返す。
    この部署なら None。この部署かは、行の from の名前が属性 company.name か前の名前（company.former-names。--handover で継いだ名前も
    入る）と同じか、from の場所がこの作業場（top）の中かで見る（from の無い前の版の行は通す）。ほかの部署が回したタスク番号を --for に渡すと、その部署の依頼元へ届く（2026-10-18 の割り振り。点検から
    受けたタスク 481db2 の要約を --for 481db2 で返そうとし、届け先が割り振り自身に決まった。my_notes の段取りのタスク b54685）。"""
    sender = record.get("from")
    if not isinstance(sender, dict):
        return None
    if attrs.get("name") and sender.get("name") in [attrs["name"]] + gitx.former_names(attrs):
        return None
    place = sender.get("place")
    if place and top and (os.path.normpath(place) == os.path.normpath(top)
                          or os.path.normpath(place).startswith(os.path.normpath(top) + os.sep)):
        return None
    lines = [f"止めた: タスク番号 {ask_id} を回したのはこの部署（{attrs.get('name') or top}）でなく {sender.get('name') or place or '-'}。--for は、"
             "この部署が回したタスクの答えを、この部署の依頼元へ返す口。この部署が受けたタスクの答えは、そのタスクを受けている間に --for を"
             "付けずに --deliver で返す"]
    done = [r for r in rows if states.is_report(r) and r["ask"] == ask_id]
    if done:
        lines.append(f"- タスク番号 {ask_id} は、{(done[-1].get('from') or {}).get('name') or '-'} が結果報告 {done[-1].get('id')} で返して閉じている。"
                     "この要約は送らない")
    return "\n".join(lines)


def delivered_already(attrs):
    """今受けているタスク（company.ask）を結果報告した後に、--again も --for も無く --deliver を打ったときの、止める訳。前は黙って同じタスク番号へ
    2 通目を送り、ほかのタスクの要約が完了したタスクの結果報告として依頼元に届いた（2026-10-18 の割り振り。タスク番号 311e99 の結果報告の 26 秒後に、
    別のタスク 481db2 の要約を --for を付けずに送った。my_notes の段取りのタスク b54685）。"""
    ask = attrs["ask"]
    inbox = attrs.get("boss-inbox")
    if inbox and os.path.isdir(inbox) and any(r.get("kind") == "forwarded" and r.get("id") == ask for r in deliver.records(inbox)):
        return (f"止めた: 今のタスク（タスク番号 {ask}）は --forward で回して閉じた。回した先の結果か問いを返すなら --for {ask} を付けて打ち直す"
                "（--again は要らない）")
    lines = [f"止めた: 今のタスク（タスク番号 {ask}）はもう結果報告した。この要約がそのタスクの続き（結果報告の後に出た、判断の要ること・直し）なら、"
             "下のタスクの本文と送った要約を見比べてから --again を付けて打ち直す。ほかのタスクの答えなら、そのタスク番号を --for に渡す"
             "（この部署が --forward で回して閉じたタスクか、この部署がタスクを受けている間に --ask で回したタスク）。この部署が前に受けたタスクの要約は送らない"
             "（そのタスクは、受けていた間の結果報告か、回した先の部署の結果報告で閉じている）"]
    if inbox and os.path.isdir(inbox):
        body = os.path.join(inbox, f"{ask}-ask.md")
        if os.path.isfile(body):
            lines.append(f"- タスクの本文: {body}")
        sent = [r for r in deliver.records(inbox) if states.is_report(r) and r["ask"] == ask and r.get("file")]
        if sent:
            lines.append(f"- 送った要約: {sent[-1]['file']}")
    return "\n".join(lines)


def for_attrs(attrs, record):
    """回して閉じたタスクへ結果報告するときの属性: 受けたタスクと依頼元を forwarded の行の物に替える（ほかの属性は今の場所の物）。"""
    return {**attrs, "ask": record["id"], **{k: (record.get("boss") or {}).get(f) for k, f in askboss.BOSS_FIELDS.items()}}


def ledger_asks(attrs, ports, cwd):
    """ログの、届いたタスクと閉じていないリマインダーの番号の集まり（結果報告の未解決の質問の担当者を確かめる）。打った場所の会社と依頼元の
    受信箱から、--todo と同じく行が指すほかの会社の受信箱へたどる（ほかの会社に回したタスクも担当者に書ける）。届かなかったタスク（failed）は
    --todo が閉じた物と見て追わないので入れない。リマインダーは、後でしか起きない事を追う疑問の担当者に書け、閉じるまで --todo が
    続きとして追う。閉じたリマインダーは追う物が無いので入れない（my_notes のタスク 20261020-195701-cbef3b）。"""
    common = ports.git.common_dir(cwd)
    starts = ([deliver.inbox_of(common)] if common else []) + ([attrs["boss-inbox"]] if attrs.get("boss-inbox") else [])
    rows = todo.inboxes_from(starts, ports.git.common_dir)[1]
    view = ledger.build(rows, reminders=remind.project(rows))
    return ({i for i, t in view["tasks"].items() if t["state"] != "failed"}
            | {i for i, r in view["reminders"].items() if not r["closed"]})


def copy_problems(questions, attrs, ports, cwd):
    """持ち主の問いの写しの検査（タスク 327e3d）。頭書きの [[open]] の of（上へ返す問いの元）を、たどったログで束の id（元の問いの「結果報告の
    番号#番号」。taskcore/questions.resolve）に引いて questions の中に書き戻し、引けない物と、今のタスク（attrs の ask）の下のタスクの結果報告の
    閉じていない持ち主の問いのうち、of でも前の結果報告でも指していない物（questions.unlinked）を、止める訳の並びで返す。写して返した問いと元を
    機械が同じ問いと知らないと、写しを閉じても元が開いたまま --board の回答待ちに残る（guided-resolver の窓口の結果報告 93beed）。--for で
    回した子の答えを返すときも、attrs の ask は元のタスクなので同じに見る。"""
    common = ports.git.common_dir(cwd)
    starts = ([deliver.inbox_of(common)] if common else []) + ([attrs["boss-inbox"]] if attrs.get("boss-inbox") else [])
    if not starts:
        return []
    rows = todo.inboxes_from(starts, ports.git.common_dir)[1]
    out = []
    for n, q in enumerate(questions or [], 1):
        if isinstance(q.get("of"), str) and q["of"].strip():
            root, why = Q.resolve(rows, q["of"].strip())
            if why:
                out.append(f"頭書きの open の {n} 件目の of {q['of'].strip()}: {why}")
            else:
                q["of"] = root
    ask_id = attrs.get("ask")
    if out or not ask_id:
        return out
    view = ledger.build(rows)
    task = view["tasks"].get(ask_id) or {}
    below = list(dict.fromkeys((task.get("children") or []) + (task.get("follows") or [])))
    linked = {q["of"] for q in questions or [] if isinstance(q.get("of"), str)}
    for g in Q.unlinked(rows, below, ask_id, linked):
        m = next(m for m in g["members"] if m["ask"] in below)
        out.append(f"下のタスク {m['ask']} の結果報告 {m['deliver']} の持ち主の問い #{m['n']} が閉じていない（{m['file'] or '要約のファイル不明'}）。"
                   f"上へ返すなら、その問いを [[open]] に書き、of = \"{m['deliver']}#{m['n']}\" で元を指す（文は書き直してよい）。"
                   f"自分で答えたか要らなくなったなら、--settle {m['deliver']}#{m['n']} --text <訳> で閉じてから打ち直す")
    return out


def deliver_summary(a, ports, cwd):
    """--deliver。終了の値を返す（2 は要約の項目が足りず送らなかった）。--for <タスク番号> なら、--forward で回して閉じたタスクか、cause
    付きの --ask で回した子のタスクの元のタスクの依頼元へ返し、今受けているタスク（company.ask）は閉じない。
    段（_Delivery を順に渡す。どれかが終了の値を返せば、そこで止まる）: 返すタスクを決める（_pick_task）→ 要約を読む（_read_summary）→
    頭書きと見出しの形（_check_form）→ 項目と持ち主の問いの写し（_check_items）→ 依頼元の引き継ぎを読み替える（_follow_heir）→
    担当者（_check_holders）→ 結果報告の検査（_run_deliver_check）→ 依頼元が自分なら閉じる（_deliver_to_self）→ 依頼元への届け方
    （_find_boss）→ 置いて知らせる（_send_summary）。"""
    attrs = ports.attrs(cwd)
    if not attrs.get("role"):
        print(f"止めた: {cwd} は部署でない（git の設定 company.role が無い）。結果報告は頼まれた部署の場所から返す")
        return 2
    d = _Delivery(a, ports, cwd, attrs)
    for stage in (_pick_task, _read_summary, _check_form, _check_items, _follow_heir, _check_holders, _run_deliver_check,
                  _deliver_to_self, _find_boss):
        code = stage(d)
        if code is not None:
            return code
    return _send_summary(d)


class _Delivery:
    """--deliver の 1 回で段をまたいで持つ値。attrs は返すタスクと依頼元に替えていく属性、mine はこの部署の属性（--for でタスクと
    依頼元を替える前の物）。"""

    def __init__(self, a, ports, cwd, attrs):
        self.a, self.ports, self.cwd = a, ports, cwd
        self.attrs = self.mine = attrs
        self.for_ask = self.shelved = None   # --for のタスク番号と、それが当たった保留のタスク
        self.text = None   # 要約のファイルの中身
        self.common = self.settings = self.the_role = self.problems = None
        self.required = self.data = self.items = self.questions = self.review = self.branch = None
        self.notes = None   # 最後に出す行の並び（_check_items が作る）
        self.inbox = self.heir = None   # 依頼元の受信箱と、引き継ぎの後継
        # 依頼元への届け方（_find_boss）
        self.to = self.heard = self.route = self.accounts = self.sessions = self.sid = self.pane = self.how = None
        self.gone = False


def _pick_task(d):
    """返すタスクを決める: --for が保留のタスクなら、タスクと依頼元を保留の件の物に、回したタスクなら回した行の物に替える。--for が無ければ、
    今受けているタスクが無いか、もう結果報告したタスクなら止める。止めるなら終了の値。"""
    attrs = d.attrs
    for_ask = d.for_ask = getattr(d.a, "for_ask", None)
    shelved = d.shelved = next((p for p in endings.parked_of(attrs) if p["id"] == for_ask), None) if for_ask else None
    if shelved:
        # 保留にしたタスク（--wait --park）へ返す: タスクと依頼元を保留の件の物に替える（今受けているタスクは閉じない）
        d.attrs = {**attrs, "ask": shelved["id"], **{k: shelved.get(k) for k in askboss.BOSS_KEYS}}
    elif for_ask:
        return _pick_for(d)
    elif not attrs.get("ask") and endings.parked_of(attrs):
        print("止めた: 今受けているタスクが無い。保留にしたタスク（" + "、".join(p["id"] for p in endings.parked_of(attrs))
              + "）へ返すなら、その番号を --for に渡す")
        return 2
    elif attrs.get("ask") and attrs.get("delivered") == attrs["ask"] and not getattr(d.a, "again", False):
        print(delivered_already(attrs))
        return 2
    return None


def _pick_for(d):
    """--for <タスク番号>（保留のタスクでない物）: --forward で回して閉じたタスクの forwarded の行か、cause 付きの --ask で回した子の
    タスクの行を引き、タスクと依頼元をその行の物に替える。引けないか、この部署が回した物でなければ止めて 2。"""
    ports, cwd, for_ask, attrs = d.ports, d.cwd, d.for_ask, d.attrs
    common = ports.git.common_dir(cwd)
    record = forwarded_ask(deliver.inbox_of(common), for_ask) if common else None
    rows = todo.inboxes_from([deliver.inbox_of(common)], ports.git.common_dir)[1] if common else []
    if not record and common:
        record = caused_ask(rows, for_ask)
        why = record and sent_elsewhere(record, rows, for_ask, attrs, ports.git.toplevel(cwd) or cwd)
        if why:
            print(why)
            return 2
        if record and record["id"] not in deliver.closed_ids(rows):
            # 依頼元への知らせの行は元の番号を閉じたと読まれる。元のタスクを受けている部署がまだ結果報告していないなら、その結果報告で返す
            print(f"止めた: タスク番号 {for_ask} の元のタスク（タスク番号 {record['id']}）がまだ結果報告されていない。--for は元のタスクを結果報告した後に"
                  "届いた子のタスクの答えを返す口なので、答えは元のタスクの結果報告に含めて返す")
            return 2
    if not record:
        print(f"止めた: タスク番号 {for_ask} を回した行がログに無い（この会社の受信箱の kind forwarded の行も、cause 付きの kind ask の行と"
              "その元のタスクの行も無い）。--for には、--ask … --forward で回した元の番号か回した先の番号、または cause 付きの --ask で"
              "回した子の番号かその元の番号を渡す")
        return 2
    why = sent_elsewhere(record, rows, for_ask, attrs, ports.git.toplevel(cwd) or cwd)   # forwarded の行（cause の子は上で見た）
    if why:
        print(why)
        return 2
    d.attrs = for_attrs(attrs, record)
    return None


def _read_summary(d):
    """要約のファイル（- なら標準入力）を読む。読めなければ止めて 2。"""
    a = d.a
    try:
        d.text = sys.stdin.read() if a.deliver == "-" else \
            pathlib.Path(os.path.expanduser(a.deliver)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"止めた: 要約のファイルを読めない（{e}）")
        return 2
    return None


def _refuse(lines):
    """要約を送らずに止まる（直しと打ち直しを分けさせる REDO を最後の行に出す）。"""
    print("\n".join(lines + [deliver_front.REDO]))
    return 2


def _check_form(d):
    """会社の形から役を読み、要約の頭書き（機械が読むフィールド）と見出しの形を確かめる。違えば送らずに 2。"""
    ports, attrs = d.ports, d.attrs
    common = d.common = ports.git.common_dir(d.cwd)
    d.settings = os.path.dirname(config.path_of(d.a.config, os.environ))
    d.the_role, d.problems = orders.shape_role(gitx.root_of(common) if common else None, d.settings, attrs["role"], ports.git)
    required = d.required = deliver.required_items(d.the_role)
    data, body, bad = deliver_front.front(d.text)
    d.data = data
    bad += deliver_front.front_problems(data, deliver_front.DELIVER_FIELDS)
    items = d.items = deliver.parse(body, set(required) | set(deliver.DEFAULT_ITEMS))
    if deliver.PREAMBLE in items:
        bad.append("最初の見出しの前に字がある（どの項目にも入らないので送れない）。見出しの下に移す")
    if deliver.OPEN in items:
        bad.append(deliver_front.OPEN_IN_BODY)
    if deliver.REVIEW in items and (deliver.REVIEW in required or "review" in data):
        bad.append(deliver_front.REVIEW_IN_BODY)   # 「見直し」を求めない役が、決まった項目の外の見出しとして書いた物は通す
    if bad:
        return _refuse(["送らなかった: 要約の頭書き（機械が読むフィールド）か見出しの形が違う"] + [f"  {x}" for x in bad] + [deliver_front.DELIVER_FORMAT])
    return None


def _check_items(d):
    """持ち主の問いの写しを元の問いに結び、頭書きの open と review を項目に書き、ブランチの項目を埋めて、必須の項目と役の
    ゲートの鍵を確かめる。足りなければ送らずに 2。"""
    attrs, items, required = d.attrs, d.items, d.required
    questions = d.questions = d.data.get("open")
    bad = copy_problems(questions, attrs, d.ports, d.cwd)   # of を束の id に引くので、要約の本文とログの holders を作るより前に見る
    if bad:
        return _refuse(["送らなかった: 持ち主の問いの写しを元の問いに結べない（同じ問いを 2 か所で持つと、片方を閉じても片方が残る）"]
                       + [f"  {x}" for x in bad] + [deliver_front.DELIVER_FORMAT])
    if questions is not None:
        items[deliver.OPEN] = deliver_front.render_open(questions)
    review = d.review = d.data.get("review")
    if review is not None:
        items[deliver.REVIEW] = deliver_front.render_review(review)
    branch = d.branch = d.ports.branch(d.cwd)
    if deliver.BRANCH_ITEM in required and not items.get(deliver.BRANCH_ITEM) and branch:
        items[deliver.BRANCH_ITEM] = branch
    missing = deliver.check(items, required)
    notes = d.notes = list(d.problems)
    why = orders.gate_keys(d.the_role, "送らなかった")
    if why:
        return _refuse(notes + [f"送らなかった: {why}"])
    if missing:
        return _refuse(notes + ["送らなかった: 要約に足りない項目がある: " + "、".join(missing),
                                f"- 必須の項目（{attrs['role']}）: " + "・".join(required)
                                + f"。{deliver.OPEN}の外は見出し（## 結論）で書く。結論は 3 行以内、決め手には原典の URL",
                                deliver_front.DELIVER_FORMAT])
    return None


def _follow_heir(d):
    """依頼元の部署が --handover で受け持ちを移していれば、依頼元を後継に読み替える。止めない。"""
    attrs = d.attrs
    inbox = d.inbox = attrs.get("boss-inbox")
    heir = handover.successor(deliver.records(inbox), {"name": attrs.get("boss"), "session": attrs.get("boss-session"),
                                                       "account": attrs.get("boss-account"), "pane": attrs.get("boss-pane")},
                              attrs.get("ask")) if inbox and os.path.isdir(inbox) else None
    if heir and heir.get("path") and os.path.isdir(heir["path"]):
        heir = handover.renamed(heir, d.ports.attrs(heir["path"]))   # 後継が後で名前を替えていれば、今の名前で返して検査する
    d.heir = heir
    if heir:
        # 依頼元の部署が --handover で受け持ちを移した: 後継へ返す（前の会話の窓に打ち込まない。nodes/handover.py）。担当者の検査と
        # 結果報告の検査より前に読み替える（依頼元が持つ疑問は後継が持つ。--for・保留のタスクへの返しも、タスクと依頼元を替えた後に読み替える）
        d.notes.append(f"依頼元 {attrs.get('boss') or '-'} は引き継ぎ {heir['via']} で {heir['name']} へ移ったので、{heir['name']} へ返す")
        d.attrs = {**attrs, "boss": heir["name"], "boss-session": heir["session"], "boss-account": heir["account"],
                   "boss-pane": heir["pane"]}
    return None


def _check_holders(d):
    """役に holders が有れば、未解決の質問の担当者（と、担当者に書いたタスク番号がログに在るか）を確かめる。足りなければ送らずに 2。"""
    relays = (d.the_role or {}).get("holders")
    if relays is None:
        return None
    heir, questions = d.heir, d.questions
    # 後継が中継の会話（holders）でも、移すより前に前の部署が頼んだこのタスクでは依頼元として担当者に書ける（ほかのタスクでは書けない）
    own = [r for r in relays if not heir or r != heir["name"]]
    bad = deliver_front.holder_problems(questions, own, d.attrs.get("boss")) + deliver.unsure_problems(d.items)
    if not bad and any(deliver_front.ASK_ID.fullmatch((q.get("holder") or "").strip()) for q in questions or []):
        bad = deliver_front.unknown_asks(questions, ledger_asks(d.attrs, d.ports, d.cwd))
    if bad:
        return _refuse(d.notes + ["送らなかった: 未解決の質問の担当者が足りない（役の holders の検査）"] + [f"  {x}" for x in bad]
                       + [deliver_front.DELIVER_FORMAT])
    return None


def _run_deliver_check(d):
    """役に結果報告の検査（deliver_check）が在れば作業場で走らせる。0 以外で終われば送らずに 2。"""
    check = (d.the_role or {}).get("deliver_check")
    if not check:
        return None
    attrs, items = d.attrs, d.items
    place = d.ports.git.toplevel(d.cwd) or d.cwd
    code, out = deliver.gate(check, place, {"role": attrs["role"], "ask": attrs.get("ask"), "boss": attrs.get("boss"),
                                            "branch": d.branch, "place": place,
                                            "items": items, "open": d.questions or [], "summary": deliver.summary_text(items, d.required),
                                            "version": installed.plugin_version()},
                             subprocess.run)
    if code != 0:
        return _refuse(d.notes + [f"送らなかった: 結果報告の検査が通らなかった（終了の値 {code}）: {check}"]
                       + [f"  {x}" for x in out.splitlines()]
                       + [f"- 検査の台本 {x} がこの作業場に無い（会社の形は origin のメインブランチから読むが、検査は作業場で走る）。"
                          "ブランチをメインブランチの上にリベースしてから（git fetch origin && git rebase origin/main）打ち直す"
                          for x in deliver.absent_files(check, place)]
                       + [f"- 検査は会社の形の役 {attrs['role']} の deliver_check。上の訳を直す"])
    d.notes.append(f"結果報告の検査が通った: {check}")
    return None


def _deliver_to_self(d):
    """依頼元がこの部署自身なら、知らせずに閉じる（deliver_self）。そうでなければ None。"""
    if d.common and d.inbox and to_self(d.mine, d.attrs, deliver.inbox_of(d.common)):
        return deliver_self(d.a, d.ports, d.cwd, d.mine, d.attrs, d.for_ask, d.shelved, d.branch, d.items, d.required, d.questions,
                            d.review, d.notes)
    return None


def _find_boss(d):
    """依頼元への届け方を決める: 依頼元の待ち受けが居れば待ち受けに、居なければ会話の一覧と窓から決める（_survey_boss）。
    止めるなら終了の値。"""
    attrs, inbox = d.attrs, d.inbox
    d.to, d.heard = convos.listener(inbox, inbox and convos.inbox_company(inbox, d.settings, d.ports.git), attrs.get("boss"))
    if not d.heard and inbox and attrs.get("boss-session"):
        # 依頼元の名前で待ち受けが引けない（前の版は会話の一覧の名前を依頼元に書いた。place_name）: 頼んだ会話の id で引く
        d.heard = wakemark.listening_session(inbox, attrs["boss-session"])
        d.to = d.heard["names"][0] if d.heard else d.to
    d.gone = False   # 依頼元の会話が終わった（窓も会話の一覧の生きた会話も無い）
    d.route = None   # 待ち受けの居ない、生きた依頼元の会話へ知らせを置く先（asker_route）
    d.accounts = d.sessions = None
    if d.heard:
        # 依頼元の待ち受けが居る: herdr の窓を探さない（知らせはログの 1 行で届く）
        d.sid, d.pane, d.how = attrs.get("boss-session"), None, f"{d.to} の待ち受けが会話を再開させる"
        return None
    return _survey_boss(d)


def _survey_boss(d):
    """依頼元の待ち受けが居ないとき: 会話の一覧と窓を読み、依頼元の会話・受信箱・窓を引いて、知らせの渡し方を決める（_choose_wake）。
    止めるなら終了の値。"""
    ports, attrs = d.ports, d.attrs
    try:
        _, d.accounts, d.sessions, panes, companies, _, more = roster.survey(d.a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    d.notes += more
    d.sid, entry = deliver_target.boss_session(attrs, d.sessions)
    if not d.inbox and entry and entry.get("cwd"):
        boss_common = ports.git.common_dir(entry["cwd"])
        d.inbox = deliver.inbox_of(boss_common) if boss_common else None
    if not d.inbox:
        print("\n".join(d.notes + ["止めた: 依頼元の受信箱が分からない（属性 company.boss-inbox が無く、依頼元の会話も一覧に見えない）"]))
        return 1
    d.pane, d.how = deliver_target.boss_window(attrs, d.sid, entry, panes, companies)
    living = [s for items in d.sessions.values() for s in items if s.get("sessionId") == d.sid and s.get("state") not in roster.FALLEN]
    names = convos.resting_listener(d.inbox, convos.inbox_company(d.inbox, d.settings, ports.git), entry if living else None, ports)
    _choose_wake(d, entry, companies, living, names)
    return None


def _choose_wake(d, entry, companies, living, names):
    """待ち受けの居ない依頼元へ、知らせをどう渡すかを決める（d の to・heard・pane・how・gone・route を書く）。"""
    attrs = d.attrs
    if names:
        # 依頼元の会話はターンの途中で、その場所に待ち受けの居た跡が在る: 人の文で始まったターンの途中で待ち受けが止まっているだけ。
        # 窓に打ち込まず（持ち主の入力に割り込む）、ログに置いてターンの終わりに張り直した待ち受けに渡させる（--ask・--note と
        # 同じ見分け。2026-10-20 に works-factory-co の工場窓口で、結果報告が持ち主の入力として窓に打ち込まれた）
        d.to = d.to if d.to in names else names[0]
        d.heard, d.pane, d.how = True, None, f"{d.to} の待ち受けがターンの終わりに渡す"
    elif d.pane is None and attrs.get("boss") and d.sid and not living:
        # 依頼元の会話が終わった（窓が無く、会話の一覧にも居ないか止まっている）: 依頼元の名前に宛てた知らせをログに置き、結果報告済みにする。
        # 会話が生きているときは下の else（窓に打たず、依頼元の宛先へ知らせを置く）。待ち続けても終わった会話の窓は開かず、部署は次のタスクを受けられないまま止まる（2026-10-17 の点検。依頼元 my-notes-ad が終わり、
        # 順番待ちが 5 時間渡らなかった）。依頼元の名前の待ち受けが後で張られれば、ログの知らせで起きる
        d.to, d.gone = wakenames.address(convos.inbox_company(d.inbox, d.settings, d.ports.git), attrs["boss"]), True
    else:
        # 依頼元の会話は生きているが、待ち受けが居ない: 窓に打たず（持ち主 2026-11-01「herdrが逆に直でうたれるとまずい。裏で送って
        # ほしい」。タスク番号 9dccfe・d70b23・7714db）、--say と同じに依頼元の宛先へログの知らせを置き、待ち受けに渡させる（_say_handoff）
        # 知らせを置けば結果報告済みにする（--say と同じく、置いた知らせは後で張られる待ち受けが渡すので、渡し方〔戻す・起動し直す〕が
        # 今できなくても打ち直しは要らない。渡し方はログの detail に残る）。依頼元の名前も無いときだけ結果報告済みにしない
        d.route = says.asker_route(d.sid, entry, companies, d.ports)
        if d.route:
            d.to, d.how = d.route["to"], None
        elif d.to:
            # 待ち受けの張られない会話（役の無い本社の会話・部署の一覧に見えない会話）: 依頼元の名前に宛てて置き、結果報告済みにする
            d.gone, d.how = True, (f"依頼元の会話には待ち受けが張られない（役の無い本社の会話か、{term.NAME} の部署の一覧に見えない会話）" if d.sid
                                   else "依頼元は会話でなく名前だけ（機械のツールの役か、開いていない窓口）なので、待ち受けが張られない")
        else:
            d.how = f"{d.how}。依頼元の名前（company.boss）も無いので、知らせの宛先を作れない"


def _send_summary(d):
    """要約を依頼元の受信箱に置き、決めた届け方で知らせて、ログに結果報告の行を書く。--dry-run なら見立てを出すだけ。終了の値。"""
    attrs = d.attrs
    ask_id = attrs.get("ask")
    sender = attrs.get("name") or os.path.basename(os.path.normpath(d.cwd))
    file_id = deliver.new_id(d.ports.now())   # 結果報告ごとに別のファイル（打ち直しで前の要約を消さない）
    target = os.path.join(d.inbox, f"{file_id}-deliver.md")
    line = deliver.deliver_line(ask_id, sender, d.branch, d.items, d.required, target)
    if d.a.dry_run:
        return _preview_send(d, target, line)
    path = deliver.put(d.inbox, os.path.basename(target), deliver.summary_text(d.items, d.required))
    status, detail = _notify_boss(d, ask_id, path, line)
    deliver.log(d.inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": d.ports.now(), "status": status, "detail": detail,
                          "from": {"name": attrs.get("name"), "account": attrs.get("account"), "session": attrs.get("session"),
                                   "branch": d.branch, "place": d.cwd},
                          "to": {"name": attrs.get("boss"), "account": attrs.get("boss-account"), "session": d.sid, "pane": d.pane,
                                 "wake": d.to if d.heard or d.route or status == POSTED else None},
                          "file": path, "holders": deliver_front.holders_of(d.questions), "review": d.review,
                          **for_fields(d.for_ask, d.shelved)})
    return _close_out(d, ask_id, file_id, path, status, detail)


def _preview_send(d, target, line):
    """--dry-run の見立て: 送り先と届け方・受信箱・会話に渡す 1 行を出す。0。"""
    if d.heard:
        where = d.how
    elif d.route:
        where = f"{d.to} への知らせをログに置く（窓には打たない。待ち受けが居ないので、{says.route_plan(d.route, d.pane)}）"
    else:
        where = f"窓なし（{d.how}）" + (f"。{d.to} への知らせをログに置く" if d.gone else "")
    print("\n".join(d.notes + [f"送り先: {d.attrs.get('boss') or '-'}  {where}", f"受信箱: {target}",
                               f"会話に渡す 1 行: {line}"]))
    return 0


def _notify_boss(d, ask_id, path, line):
    """置いた要約を依頼元に知らせる（待ち受けへのログの知らせか、asker_route の先へ）。(ログの status, detail)。"""
    if d.heard:
        deliver.log(d.inbox, wake.notice(d.to, ask_id, "deliver", path, line, d.ports.now()))
        return "sent", d.how
    if d.gone:
        deliver.log(d.inbox, wake.notice(d.to, ask_id, "deliver", path, line, d.ports.now()))
        return POSTED, f"{d.how}。{d.to} への知らせをログに置いた（依頼元の待ち受けが張られたら届く）"
    if d.route:
        return "sent", says.post_to_asker(d.route, ask_id, path, line, d.pane, d.accounts, d.ports, d.sessions, d.notes)
    return "failed", d.how


def _close_out(d, ask_id, file_id, path, status, detail):
    """届いたら結果報告済みの印を書き、代表の clone のメインブランチをそろえ、結果を出す。終了の値。"""
    notes = d.notes
    if status in ("sent", POSTED):
        notes += closed_marks(d.cwd, d.common, d.mine, ask_id, d.for_ask, d.shelved, d.ports)
    if d.common:
        notes += follow_main(gitx.root_of(d.common), d.settings, d.attrs.get("role"), d.ports.git)
    if status == POSTED:
        notes.append("依頼元の会話が見つからないか、待ち受けが張られない会話なので、要約と知らせを依頼元の受信箱に置いて結果報告済みにした（次のタスクを受けられる）。"
                     "依頼元の代わりに読む人（窓口など）が要れば、受信箱のログのこの行から要約を渡す")
    elif status != "sent":
        notes.append("要約は受信箱に置いたが、依頼元に知らせられなかったので結果報告済みにしない。依頼元が分かる形（依頼元の会話が一覧に見える・依頼元の名前が在る）になったら打ち直す")
    print("\n".join(notes + [f"結果報告 {file_id} → {d.attrs.get('boss') or '依頼元'}  {status}" + (f"（{detail}）" if detail else ""),
                             f"- 要約: {path}"]))
    return 0 if status in ("sent", POSTED) else 1


def gate_queued(queue, the_role, company, root, name, ports):
    """順番待ちの件（wakequeue.queued の並び）を、受ける部署（会社 company の name）の役の ask_check で確かめる（--ask と同じ検査を、
    --handover が後継の役で回す）。通らない件の訳の並び。"""
    check = (the_role or {}).get("ask_check")
    if not check or not queue:
        return []
    bad = []
    try:
        with tools.place(root, ports.git) as (place, _):
            for q in queue:
                try:
                    with open(q["file"], encoding="utf-8") as f:
                        body = f.read()
                except (OSError, KeyError, TypeError) as e:
                    bad.append(f"順番待ちの {q.get('id')} の本文を読めない（{e}）")
                    continue
                data = deliver_front.front(body)[0]
                code, out = deliver.gate(check, place, {"to": f"{company}/{name}", "role": the_role.get("name"), "body": body,
                                                        "ask": q["id"], "type": deliver_front.ask_type_of(data),
                                                        "from": (q.get("marks") or {}).get("boss-session"),
                                                        "version": installed.plugin_version()}, subprocess.run)
                if code != 0:
                    bad.append(f"順番待ちの {q['id']} が後継の役の ask_check（{check}）を通らない（終了の値 {code}）: "
                               + " / ".join(out.splitlines()[-3:]))
    except (gitx.GitError, OSError) as e:
        bad.append(f"後継の役の ask_check を走らせる場所を作れなかった（{e}）")
    return bad


POSTED = "posted"   # 結果報告のログの status: 依頼元の窓が無いので、依頼元の名前に宛てた知らせをログに置いた（結果報告済みにする）
SELF = "self"   # 結果報告のログの status: 依頼元がこの部署自身（引き継ぎで依頼元の受け持ちを継いだ）なので、知らせずに閉じた


def to_self(mine, attrs, own_inbox):
    """依頼元（attrs の boss 一式。引き継ぎで読み替えた後の物）がこの部署自身か: 依頼元の受信箱がこの部署の会社の物で、依頼元の名前が
    この部署の今の名前か --handover で継いだ名前か、依頼元の会話の id がこの部署の会話の id。--reorg --name で替える前の名前は見ない
    （替えた後にその名前を名乗ったほかの部署への結果報告を、自分宛てと見て閉じない）。"""
    inbox = attrs.get("boss-inbox")
    if not inbox or os.path.realpath(inbox) != os.path.realpath(own_inbox):
        return False
    names = [mine.get("name")] + gitx.inherited_names(mine)
    return bool(attrs.get("boss") and attrs["boss"] in names
                or attrs.get("boss-session") and attrs["boss-session"] == mine.get("session"))


def for_fields(for_ask, shelved):
    """結果報告の行に足す鍵。保留のタスクへの返しは、そのタスクを閉じる結果報告なので for を書かない（parked を書く）。"""
    if shelved:
        return {"parked": True}
    return {"for": for_ask} if for_ask else {}


def closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports):
    """結果報告が届いた（か、知らせを置いた・自分宛てで閉じた）後の印: 今のタスクなら結果報告済み、保留のタスクなら保留から外す。--for で回して
    閉じたタスクへ返したなら印は変えない。出す行の並び。"""
    if shelved:
        rest = [p for p in endings.parked_of(mine) if p["id"] != shelved["id"]]
        marks = {endings.PARKED: json.dumps(rest, ensure_ascii=False) if rest else None}
    elif ask_id and not for_ask:
        marks = {"delivered": ask_id, endings.WAITING: None, endings.WAITING_WHY: None}
    else:
        return []
    try:
        provision.mark(cwd, gitx.root_of(common), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        what = f"保留のタスク {ask_id} を company.{endings.PARKED} から外せなかった" if shelved else "結果報告済みの印（company.delivered）を書けなかった"
        return [f"{what}（{e}）。Stop フックが差し戻し続ける（上限まで）"]
    return []


def deliver_self(a, ports, cwd, mine, attrs, for_ask, shelved, branch, items, required, questions, review, notes):
    """依頼元がこの部署自身の結果報告: 知らせずに、要約を受信箱に置き、ログに status self で書いて閉じる。終了の値。引き継ぎ（--handover）で
    依頼元の受け持ちを継いだとき、継ぐ前に依頼元の部署から受けたタスク（と、その部署が回したタスクの --for の返し）がこれになる。
    自分の窓に打ち込むと、自分の入力に割り込む。"""
    inbox = attrs["boss-inbox"]
    common = ports.git.common_dir(cwd)
    ask_id = attrs.get("ask")
    file_id = deliver.new_id(ports.now())
    target = os.path.join(inbox, f"{file_id}-deliver.md")
    how = f"依頼元 {attrs.get('boss') or '-'} はこの部署自身（引き継ぎで継いだ受け持ち）。知らせずに閉じる"
    if a.dry_run:
        print("\n".join(notes + [f"送り先: {attrs.get('boss') or '-'}  {how}", f"受信箱: {target}"]))
        return 0
    path = deliver.put(inbox, os.path.basename(target), deliver.summary_text(items, required))
    deliver.log(inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": ports.now(), "status": SELF, "detail": how,
                        "from": {"name": mine.get("name"), "account": mine.get("account"), "session": mine.get("session"),
                                 "branch": branch, "place": cwd},
                        "to": {"name": attrs.get("boss"), "account": attrs.get("boss-account"), "session": attrs.get("boss-session"),
                               "pane": None, "wake": None},
                        "file": path, "holders": deliver_front.holders_of(questions), "review": review, **for_fields(for_ask, shelved)})
    notes += closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports)
    if common:
        notes += follow_main(gitx.root_of(common), os.path.dirname(config.path_of(a.config, os.environ)), attrs.get("role"), ports.git)
    print("\n".join(notes + [f"結果報告 {file_id} → {attrs.get('boss') or '依頼元'}  {SELF}（{how}）", f"- 要約: {path}"]))
    return 0


def follow_main(source, settings, role_name, g):
    """結果報告の後に、部署の会社の代表の clone のメインブランチを origin のメインブランチにそろえる（そろえられなければ窓口に知らせる。landafter.catch_up）。
    --land（取り込み方 ff-after-ci）を使う会社だけ。部署が --land を通さずに手で push しても、成果が代表の clone に届く。出す行の並び。"""
    info = tree.read_info(source, settings, g)
    rules = land.read_rules(info.get("path"), role_name, info.get("text"))
    if rules["mode"] != "ff-after-ci":
        return []
    try:
        main = rules["main"] or g.default_branch(source)
    except gitx.GitError as e:
        return [f"注記: メインブランチの名前を読めないので、代表の clone をそろえていない（{e}）"]
    return landafter.catch_up(source, info, main, g) if main else []
