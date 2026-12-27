#!/usr/bin/env python3
"""引き継ぎの流れ（入口の dispatch.py --handover <前の名前>）。同じ会社の部署か窓口（前の部署）の受け持ちを、今いる部署（後継）へ移す。

後継の場所の会話が、そのターンの中で打つ（後継の待ち受けが動いていない間に、読んだ所を決める）。前の部署は待ち受けを止めておく
（会話を止めるか、ターンの途中にする）。--dry-run は何も書かずに、移す物と止める訳を出す。

移す物と、移さずに残す物:
- 宛先: 前の名前（と前の部署の former-names）を後継の company.former-names に足す。会社の名前だけの宛先と会社の形の desk も、
  後継の company.inherited の desk（本社の窓口を継いだ）か前の名前で後継へ届く（deliver_target.find_target）。前の場所の company.* は全部消す。
- 未読の知らせ: 前の部署の待ち受けが読んだ所からログの終わりまでの、前の宛先宛ての知らせを、後継の宛先宛てに写し直す。後継の待ち受けは、
  前の宛先宛ての知らせを、移した時のログの終わり（since）より後の物だけ拾う（wake.watch の since）。重ねず、取りこぼさない。
- 順番待ち: 前の部署の順番待ちの件を、後継の役の ask_check を通してから後継の順番待ちへ移す（通らない件が 1 つでも在れば移さずに止める）。
- 保留にしたタスク（--wait --park）: 後継の company.parked へ移す。答えは後継が --deliver --for <タスク番号> で返す。
- タスク番号・タスクの親子（cause・forwarded の行）・依頼元の属性: 替えない。結果報告の返し先は、依頼元が前の部署で、移すより前に頼んだ物なら、
  依頼元の受信箱のログの handover の行で後継へ読み替える（delivers.deliver_summary）。担当者の検査（役の holders）と結果報告の検査も、読み替えた後の
  依頼元で見る。読み替えた先がこの部署自身なら送らずに閉じる（status self）。
- 前の部署が結果報告していないタスクを持つ間は止める（そのタスクは前の部署の会話が結果報告で閉じる。打ち直しの続きでも、前の場所の属性が残っていれば見る）。
- 移す物（読んだ所と順番待ち）は錠を取る前に読み、錠の中で読み直して替わっていれば止める。続きで、始めた後に積まれた順番待ちの件も
  後継の役の ask_check を通す。後継に読んだ所が無ければ、移した時のログの終わりを書く（写した行を取りこぼさない）。

途中で落ちたら、同じコマンドを打ち直すと、ログの started で done の無い handover の行から、残りの手順を続ける（どの手順も 2 度打って同じ）。
"""

import contextlib
import json
import os

import config
from kit import filex
import gitx
from ports import term
import orders
import delivers
import roster
import reorg
import windows
import wakemark
import wakenames
import wakequeue
import wakestate
from nodes import deliver, handover as ho, provision, tree, wake


def _plan_lines(old, prev, attrs, names, queue, copies, parked, children, owed, mine, since):
    out = [f"- 移す宛先: {'、'.join(names)} → {attrs.get('name')}（後継の company.former-names に足す）",
           f"- 前の場所 {prev['path']} の company.* を全部消す" + ("（本社の窓口を解く）" if prev["head"] else ""),
           f"- 写し直す未読の知らせ: {len(copies)} 件（後継はログの {since} バイトより後の、前の宛先宛ての知らせを拾う）",
           f"- 移す順番待ち: {'、'.join(q['id'] for q in queue) or 'なし'}",
           f"- 移す保留のタスク: {'、'.join(p['id'] for p in parked) or 'なし'}"]
    if children:
        out.append(f"- 依頼元が {old} の部署（結果報告の返し先を後継に読み替える）: " + "、".join(children))
    if owed:
        out.append(f"- {old} が回して、まだ --for で返していないタスク（後継が --deliver --for <タスク番号> で返す）: " + "、".join(owed))
    if mine:
        out.append(f"- この部署が持つタスクのうち依頼元が {old} の物（結果報告すると依頼元が自分になり、送らずに閉じる）: " + "、".join(mine))
    return out


def _owed(records, old, prev_path):
    """前の部署が --forward で回し、まだ --for で返していないタスク（回した元の番号）の並び。"""
    back = {r.get("for") for r in records if r.get("kind") == "deliver" and r.get("for") and r.get("status") != "failed"}
    out = []
    for r in records:
        sender = r.get("from") or {}
        if r.get("kind") == "forwarded" and (sender.get("name") == old or os.path.realpath(sender.get("place") or "-")
                                             == os.path.realpath(prev_path)) and not {r.get("id"), r.get("child")} & back:
            out.append(r["id"])
    return list(dict.fromkeys(out))


def _children(companies, old, inbox):
    """依頼元が前の部署で、まだ結果報告していない部署（どの会社でも）の「会社/名前（タスク番号）」の並び。"""
    return [f"{c['name']}/{d['attrs'].get('name') or d['branch']}（{d['attrs'].get('ask')}）" for c in companies for d in c["departments"]
            if wake.pending(d["attrs"]) and d["attrs"].get("boss") == old
            and os.path.realpath(d["attrs"].get("boss-inbox") or "-") == os.path.realpath(inbox)]


def _find_prev(ports, source, old, here):
    """同じ会社の場所のうち、今の名前が old の物の並び（[{path, attrs, place, head}]）と、old を前の名前に持つほかの場所の並び。"""
    hits, former = [], []
    for w in ports.git.listed_worktrees(source):
        if os.path.realpath(w["path"]) == os.path.realpath(here):
            continue
        got = ports.attrs(w["path"])
        if not got.get("role"):
            continue
        one = {"path": w["path"], "attrs": got, "place": ports.git.git_dir(w["path"]),
               "head": ports.git.is_main_worktree(w["path"]) is True}
        if got.get("name") == old:
            hits.append(one)
        elif old in gitx.former_names(got) or old in gitx.inherited_names(got):
            former.append(one)
    return hits, former


def _unread(path, start, end, names):
    """ログの start〜end バイトの、names（宛先の並び）宛ての知らせの行の並び（待ち受けと同じ見分け。wake.mine）。"""
    if start is None or end is None or start >= end:
        return []
    return [r for r in filex.read_jsonl(path, start, end).rows if wake.mine(r, names)]


def _line_end(log, pos):
    """ログの、書き終わった最後の行の終わり（バイト）。待ち受けが読む切れ目に使うので、書きかけの行の途中を指さない。"""
    if not os.path.isfile(log):
        return 0
    start = pos if pos is not None and pos <= os.path.getsize(log) else 0
    return filex.read_jsonl(log, start).pos


def _own_pane(ports, here, sid):
    try:
        listed = ports.term.panes()
    except term.Error:
        return None
    return windows.own_pane(here, sid, listed) if sid else None


def handover(a, ports, cwd):
    """--handover <前の名前>。終了の値（2 は使い方の誤りか、移せない訳がある）。"""
    run = _Handover(a, ports, cwd)
    for stage in (run.check_here, run.find_prev, run.check_prev, run.read_plan, run.show_plan, run.move_locked):
        done = stage()
        if done is not None:
            return done
    return run.finish()


class _Handover:
    """handover の 1 回の状態（後継の場所と属性・前の部署・移す物・出す行）と、その段。段は、続けるなら None、止めるなら終了の値を返す。
    notes は orders.shape_role が返した list で、段は同じ list に足す。"""

    def __init__(self, a, ports, cwd):
        self.a, self.ports, self.cwd = a, ports, cwd

    def check_here(self):
        """前の名前と、打った場所が後継の部署かを確かめ、後継の場所・受信箱・会社の名前・ログの行を読む。"""
        a, ports, cwd = self.a, self.ports, self.cwd
        self.old = old = (a.handover or "").strip()
        self.attrs = attrs = ports.attrs(cwd)
        common = ports.git.common_dir(cwd)
        if not old:
            print("止めた: --handover に前の部署か窓口の名前を渡す")
            return 2
        if not attrs.get("role") or not attrs.get("name") or not common:
            print(f"止めた: {cwd} は部署でない（git の設定 company.role と company.name が無い）。引き継ぎは後継の部署の場所から打つ")
            return 2
        if old == attrs["name"]:
            print(f"止めた: {old} はこの部署の今の名前。--handover には移す元（前の部署か窓口）の名前を渡す")
            return 2
        self.source = source = gitx.root_of(common)
        self.here = ports.git.toplevel(cwd) or cwd
        self.place = ports.git.git_dir(self.here)
        self.inbox = inbox = deliver.inbox_of(common)
        self.log = os.path.join(inbox, deliver.LOG)
        self.settings = settings = os.path.dirname(config.path_of(a.config, os.environ))
        self.company = tree.company_name(source, tree.read_info(source, settings, ports.git))
        self.records = deliver.records(inbox) if os.path.isdir(inbox) else []
        return None

    def find_prev(self):
        """前の部署を決める。続き（ログの started で done の無い handover の行）ならその行から、初めてなら同じ会社の場所から探す。"""
        old, place, company = self.old, self.place, self.company
        self.row = row = ho.unfinished(self.records, old, place)
        if row:
            prev = {k: row["from"].get(k) for k in ("path", "place", "head")}
            prev["attrs"] = row["from"].get("attrs") or {}
            self.prev, self.hid = prev, row["id"]
            return None
        hits, former = _find_prev(self.ports, self.source, old, self.here)
        if not hits:
            done = [r for r in ho.rows_of(self.records) if r.get("status") == ho.DONE and (r.get("from") or {}).get("name") == old
                    and os.path.realpath((r.get("to") or {}).get("place") or "-") == os.path.realpath(place)]
            if done:
                print(f"{old} はもうこの部署へ移してある（引き継ぎ {done[-1]['id']}）。移す物は無い")
                return 0
            print(f"止めた: 会社 {company} に今の名前が {old} の部署も窓口も無い（--tree で名前を見る）")
            return 2
        if len(hits) > 1:
            print(f"止めた: 会社 {company} に名前 {old} の場所が 2 つ以上ある（{'、'.join(h['path'] for h in hits)}）。"
                  "片方の名前を --reorg で替えてから打つ")
            return 2
        if former:
            print(f"止めた: {old} を前の名前に持つほかの場所が在る（{'、'.join(f['path'] for f in former)}）。移すと、{old} 宛ての"
                  "タスクが 1 つに決まらない")
            return 2
        self.prev, self.hid = hits[0], None
        return None

    def check_prev(self):
        """前の宛先と後継の宛先を決め、属性の読めない所と移せない訳（_blockers）が無いかを見る。"""
        ports, row, prev, attrs, company = self.ports, self.row, self.prev, self.attrs, self.company
        self.prev_attrs = prev_attrs = prev["attrs"]
        self.names = wakenames.addresses(company, prev_attrs, gitx.former_names(prev_attrs)) if not row else row["from"].get("names") or []
        self.me = wakenames.address(company, attrs["name"])
        try:
            self.parked_prev = deliver.parked_of(prev_attrs, strict=True)
            deliver.parked_of(attrs, strict=True)
            gitx.former_names(attrs, strict=True)
        except gitx.AttrError as e:
            print(f"止めた: {e}")
            return 2
        why = _blockers(self.inbox, prev, self.place, ports.attrs(prev["path"]) if row and prev.get("path") else prev_attrs)
        if why:
            print("\n".join(why))
            return 2
        return None

    def read_plan(self):
        """後継の役で順番待ちを通し、読んだ所と写す未読の知らせを読み、移す物の行（plan）を作る。"""
        a, ports, old, prev, attrs, inbox = self.a, self.ports, self.old, self.prev, self.attrs, self.inbox
        self.the_role, self.notes = the_role, notes = orders.shape_role(self.source, self.settings, attrs["role"], ports.git)
        self.queue = queue = wakequeue.queued(inbox, prev["place"]) if prev.get("place") else []
        bad = delivers.gate_queued(queue, the_role, self.company, self.source, attrs["name"], ports)
        if bad:
            print("\n".join(notes + ["止めた: 前の部署の順番待ちに、後継の役が受けないタスクが在る（移さない）"] + [f"  {x}" for x in bad]
                            + ["- その件を前の部署か依頼元が中止するか、後継の役の ask_check が受ける形にしてから打ち直す"]))
            return 2
        self.pos = pos = wakestate.read_pos(inbox, prev["place"]) if prev.get("place") else None
        self.end = end = _line_end(self.log, pos)
        copies = _unread(self.log, end if pos is None else pos, end, self.names)
        try:
            _, _, _, _, companies, _, more = roster.survey(a.config, ports)
            self.notes += more
        except term.Error as e:
            companies = []
            self.notes.append(f"{term.NAME} を読めないので、依頼元が {old} の部署の一覧は出さない（{e}）")
        self.plan = _plan_lines(old, prev, attrs, self.names, queue, copies, self.parked_prev, _children(companies, old, inbox),
                                _owed(self.records, old, prev["path"]),
                                [attrs["ask"]] if wake.pending(attrs) and attrs.get("boss") == old else [], end)
        return None

    def show_plan(self):
        """--dry-run なら移す物を出して 0。"""
        if self.a.dry_run:
            print("\n".join(self.notes + [f"{self.old} を {self.attrs['name']} へ移す（空打ち。何も書かない）:"] + self.plan
                            + ([f"- 続き: 引き継ぎ {self.hid} の残りの手順を続ける"] if self.hid else [])))
            return 0
        return None

    def move_locked(self):
        """後継と前の部署の錠を取り、錠の中で読み直してから、始めの行を書いて手順（_apply）を回し、done の行を書く。"""
        inbox, prev, place = self.inbox, self.prev, self.place
        with contextlib.ExitStack() as stack:
            for p in sorted({place, prev["place"]} - {None}, key=wakenames.key):
                stack.enter_context(wakemark.ask_lock(inbox, p))
            why = self._recheck()
            if why:
                print("\n".join(why))
                return 2
            if not self.row:
                self._log_started()
            try:
                self.out, ok = _apply(self.ports, self.source, inbox, self.log, self.hid, self.row, self.old, prev, self.attrs,
                                      self.here, place, self.me, self.company, self.the_role, self.parked_prev)
            except (gitx.GitError, OSError) as e:
                print("\n".join(self.notes + [f"止めた: 引き継ぎ {self.hid} の途中で書けなかった（{e}）。訳を直して同じコマンドを打ち直すと、残りの手順を"
                                              "続ける（完了した手順は 2 度しない）"]))
                return 1
            if not ok:
                print("\n".join(self.notes + self.out))
                return 2
            deliver.log(inbox, {"id": self.hid, "kind": ho.KIND, "at": self.ports.now(), "status": ho.DONE, "from": {"name": self.old},
                                "to": {"name": self.attrs["name"], "place": place}})
        return None

    def _recheck(self):
        """錠の中で、移せない訳を読み直す（前の場所の今の属性・今の保留・錠の前に読んだ所と順番待ち）。止める訳の並び（空なら移せる）。"""
        ports, inbox, prev, old = self.ports, self.inbox, self.prev, self.old
        live = ports.attrs(prev["path"]) if prev.get("path") else {}
        why = _blockers(inbox, prev, self.place, live)
        if live and live.get("name") != old:
            why.append(f"止めた: 前の場所 {prev['path']} に、今は別の名前 {live.get('name') or '-'} が付いている（引き継ぎを始めた後に --desk か"
                       " --reorg で名付けた）。その名前の部署か窓口を畳まずに残すなら、その場所の属性を --reorg で戻してから打ち直す")
        if live:
            try:
                self.parked_prev = deliver.parked_of(live, strict=True)   # 錠の中の今の保留（読んでから足した物も移す）
            except gitx.AttrError as e:
                why.append(f"止めた: {e}")
        if not self.row and not why:
            # 錠を取る前に読んだ所と順番待ちが、錠の中でも同じか（その間に前の待ち受けが読み進めるか、タスクが積まれたら、
            # 写す知らせと ask_check を通した順番待ちが替わる）
            if (wakestate.read_pos(inbox, prev["place"]) if prev.get("place") else None) != self.pos \
                    or [q["id"] for q in wakequeue.queued(inbox, prev["place"]) if prev.get("place")] != [q["id"] for q in self.queue]:
                why = ["止めた: 移す物を読んだ後に、前の部署の待ち受けがログを読み進めたか、順番待ちにタスクが積まれた。前の待ち受けを止めて"
                       "から打ち直す（--dry-run で移す物を読み直す）"]
        return why

    def _log_started(self):
        """初めての引き継ぎ: 引き継ぎの番号を決め、ログに started の行を書き、続きと同じ形の row を持つ。"""
        ports, prev, prev_attrs, attrs, pos, end = self.ports, self.prev, self.prev_attrs, self.attrs, self.pos, self.end
        self.hid = hid = deliver.new_id(ports.now())
        sid = attrs.get("session")
        deliver.log(self.inbox, {"id": hid, "kind": ho.KIND, "at": ports.now(), "status": ho.STARTED,
                                 "from": {"name": self.old, "former": gitx.former_names(prev_attrs), "names": self.names,
                                          "role": prev_attrs.get("role"), "session": prev_attrs.get("session"),
                                          "account": prev_attrs.get("account"), "path": prev["path"], "place": prev["place"],
                                          "head": prev["head"], "attrs": prev_attrs, "pos": pos, "end": end},
                                 "to": {"name": attrs["name"], "role": attrs.get("role"), "session": sid,
                                        "account": attrs.get("account"), "pane": _own_pane(ports, self.here, sid),
                                        "path": self.here, "place": self.place},
                                 "queue": [q["id"] for q in self.queue], "parked": [p["id"] for p in self.parked_prev]})
        self.row = {"id": hid, "from": {"pos": pos, "end": end, "names": self.names}, "queue": [q["id"] for q in self.queue]}

    def finish(self):
        """錠を放した後に、後継と前の場所の属性をそろえ直し（reorg._resync）、移した物を出す。0。"""
        a, ports, prev, notes = self.a, self.ports, self.prev, self.notes
        out = self.out
        out += reorg._resync(a, ports, self.here, notes) + (reorg._resync(a, ports, prev["path"], notes) if prev.get("path") else [])
        print("\n".join(notes + [f"{self.old} を {self.attrs['name']} へ移した（引き継ぎ {self.hid}）:"] + self.plan + out))
        return 0


def _blockers(inbox, prev, place, prev_attrs):
    """移せない訳の並び（空なら移せる）。prev_attrs は前の場所の今の属性（続きで、もう消してあれば空）。"""
    out = []
    if prev.get("place") and wakemark.watching(inbox, prev["place"]):
        out.append(f"止めた: 前の部署（{prev['path']}）の待ち受けが動いている。前の会話を止める（/exit）か、その会話のターンの途中にしてから打つ"
                   "（待ち受けが知らせを読み進めると、移す未読の知らせが決まらない）")
    if place and wakemark.watching(inbox, place):
        out.append("止めた: この部署の待ち受けが動いている。この部署の会話のターンの中で打つ（ターンの外の別の処理から打つと、待ち受けが"
                   "読み進めて、前の宛先宛ての知らせを取りこぼす）")
    held = wake.pending(prev_attrs)
    if held:
        out.append(f"止めた: 前の部署が受けたタスク（タスク番号 {held}）をまだ結果報告していない。前の部署の会話が結果報告で閉じるか、--wait <訳> --park で"
                   "保留にしてから打つ")
    return out


def _apply(ports, source, inbox, log, hid, row, old, prev, attrs, here, place, me, company, the_role, parked_prev):
    """引き継ぎの手順（どれも 2 度打って同じ）。(出す行の並び, 済ませたか)。止める訳は、前の場所の属性を消す前に全部見る。"""
    names = row["from"].get("names") or []
    refused = _gate_left_queue(ports, source, inbox, hid, row, prev, attrs, company, the_role)
    if refused:
        return refused, False
    out = _inherit_attrs(ports, source, hid, row, old, prev, here, names, parked_prev)
    # 2. 未読の知らせを写し直す（後継の待ち受けは動いていないので、写した行は後継が次に読む）
    records = deliver.records(inbox)
    out += _copy_unread(inbox, log, hid, row, me, place, names, records)
    # 4. 前の場所の属性を全部消す（本社なら窓口を解く）。この後は、前の場所を宛てた --ask が錠の中で読み直して止まる（askqueue.moved_away）
    left = ports.attrs(prev["path"]) if prev.get("path") else {}
    if left:
        provision.mark(prev["path"], source, {**{k: None for k in left}, gitx.OWN_ID: None}, ports.git)
        out.append(f"- {prev['path']} の company.* を消した")
    return out + _move_queue(ports, inbox, hid, prev, place, me, the_role, records), True


def _gate_left_queue(ports, source, inbox, hid, row, prev, attrs, company, the_role):
    """手順 0。後継の役が受けない順番待ちが積まれていれば、止める行の並び。無ければ None。"""
    # 0. 引き継ぎを始めた後に前の部署の順番待ちに積まれた件は、ここで後継の役の ask_check を通す（通らなければ何も替えずに止める）
    left_queue = wakequeue.queued(inbox, prev["place"]) if prev.get("place") else []
    bad = delivers.gate_queued([q for q in left_queue if q["id"] not in set(row.get("queue") or [])], the_role, company, source,
                             attrs["name"], ports)
    if bad:
        return [f"止めた: 引き継ぎ {hid} を始めた後に前の部署の順番待ちに積まれたタスクを、後継の役が受けない（移さない）"] \
            + [f"  {x}" for x in bad] + ["- その件を依頼元が中止するか、後継の役の ask_check が受ける形にしてから打ち直す（残りの手順を続ける）"]
    return None


def _inherit_attrs(ports, source, hid, row, old, prev, here, names, parked_prev):
    """手順 1。後継の属性に、前の名前と継いだ物と（まだ継いでいなければ）保留のタスクを書く。出す行の並び。"""
    out = []
    # 1. 後継の属性: 前の名前と継いだ物。保留のタスクは、まだ継いでいない（この引き継ぎの印が無い）ときだけ移す（打ち直しで、後継が
    #    もう --for で返して外した物を戻さない）
    succ = ports.attrs(here)
    entries = gitx.inherited(succ)
    first = not any(x.get("id") == hid for x in entries)
    if first:
        end = row["from"].get("end") or 0
        entries.append({"id": hid, "from": old, "names": names, "place": prev["path"], "session": prev["attrs"].get("session"),
                        "since": end, "desk": bool(prev.get("head"))})
    former = [n for n in gitx.former_names(succ) + [old] + list(gitx.former_names(prev["attrs"])) if n != succ.get("name")]
    parked = deliver.parked_of(succ)
    moved = [p for p in parked_prev if p["id"] not in {x["id"] for x in parked}] if first else []
    # 引き継ぎの印は最後に書く（mark は 1 つずつ書くので、印を先に書いて保留を書けずに落ちると、打ち直しが first=False で保留を移さない）
    provision.mark(here, source, {"former-names": json.dumps(list(dict.fromkeys(former)), ensure_ascii=False),
                                  deliver.PARKED: json.dumps(parked + moved, ensure_ascii=False) if parked or moved else None,
                                  gitx.INHERITED: json.dumps(entries, ensure_ascii=False)},
                   ports.git)
    out.append(f"- company.former-names に {old} を足し、company.{gitx.INHERITED} に引き継ぎ {hid} を書いた")
    if moved:
        out.append(f"- 保留のタスク {'、'.join(p['id'] for p in moved)} を移した（答えは --deliver --for <タスク番号> で返す）")
    return out


def _copy_unread(inbox, log, hid, row, me, place, names, records):
    """手順 2・3。未読の知らせを後継宛てに写し直し、後継に読んだ所が無ければ移した時のログの終わりを書く。出す行の並び。"""
    pos, end = row["from"].get("pos"), row["from"].get("end") or 0
    done = ho.copies(records, hid)
    copies = [r for r in _unread(log, end if pos is None else pos, end, names) if tuple(ho.copy_key(r)) not in done]
    for r in copies:
        deliver.log(inbox, ho.copied(r, me, hid))
    # 3. 後継に読んだ所が無ければ、移した時のログの終わりを書く（初めての待ち受けがログの終わりから読み始めて、写した行を取りこぼさない）
    wakestate.start_pos(inbox, place, end)
    return [f"- 未読の知らせ {len(copies)} 件を {me} 宛てに写し直した"]


def _move_queue(ports, inbox, hid, prev, place, me, the_role, records):
    """手順 5。前の部署の順番待ちを後継へ移す。出す行の並び。"""
    out = []
    # 5. 順番待ちを移す。1 件ずつ、宛先を書き直してから rename で後継の順番待ちへ移す（件はいつもどちらか 1 か所にだけ在るので、
    #    途中で落ちても 2 度渡らず、中止などが片方にだけ効くこともない）。ログの知らせの行は移す前に書き、引き継ぎの id で 2 度書かない
    fresh = orders.FRESH if (the_role or {}).get("context") == orders.NEW else None
    logged = {r.get("id") for r in records if r.get("kind") == wake.QUEUED and r.get(ho.KIND) == hid}
    for q in wakequeue.queued(inbox, prev["place"]) if prev.get("place") else []:
        item = {k: v for k, v in q.items() if k != "path"}
        if item["id"] not in logged:
            deliver.log(inbox, {**wake.notice(me, item["id"], wake.QUEUED, item.get("file"), None, ports.now()), ho.KIND: hid})
        wakequeue.move(q, inbox, place, {**item, "to": me, "marks": {**(item.get("marks") or {}), "fresh": fresh}})
        out.append(f"- 順番待ちの {item['id']} を移した")
    return out
