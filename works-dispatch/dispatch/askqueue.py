"""立っている部署への --ask を順番待ちに積む段（`queue_ask`）。同じ中身が積まれていれば使い回し、積んだら宛先の会社のログに知らせを足して、
部署を動かす（渡すのは待ち受け。窓には打たない）。新しく部署を立てる段（asknew.py）と、--ask の段の並び（orders.py）は持たない。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク a1e13d）。
"""

import os

import convos
import queues
import unstick
import wakemark
import wakequeue
from nodes import deliver, role, wake


def moved_away(seen, now):
    """宛先の部署の属性を読んだ後に、その場所が部署でなくなったか、名前が替わったか（--handover で畳んだ・--reorg --name で替えた）。"""
    return not now.get("role") or now.get("name") != seen.get("name")


def moved_text(where):
    return (f"止めた: 宛先 {where} は、読んでから頼むまでの間に畳まれたか名前が替わった（--handover か --reorg）。同じ --ask を打ち直すと、"
            "今の宛先を引き直す（前の名前は、継いだ部署に当たる）")


def queue_ask(a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent):
    """立っている部署への --ask: 順番待ちに積み（同じ中身が積まれていればそのタスク番号を返す）、宛先の会社のログに知らせを
    足す。渡すのは部署の待ち受け（wake_hook.py）で、部署の窓には打たない（タスク番号 9dccfe・d70b23）。待ち受けが居なければ:
    - 窓に会話が居なければ attach で戻す（revive。戻った会話の始まりの待ち受けが渡す）。結果報告していないタスクを持つ部署（回答待ちを除く）には、
      戻す前に結果報告を促す 1 行（nudge_line）をログの知らせ（kind say）で置き、戻った会話の始まりの待ち受けが渡す。
    - 窓に会話が居れば、順番待ちが渡らずに止まった部署と同じに動かす（unstick.wake_stuck。ターンの途中ならターンの終わりの待ち受けが渡し、
      手が空いていれば裏の会話を止めて attach で起動し直す）。
    積んだ（か同じ中身が積まれていた）なら、sent にそのタスクの id と宛先を書く。"""
    q = _QueueAsk(a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent)
    waiting = wakequeue.queued(dest_inbox, place_dir)
    same = q.same_in(waiting)
    if same:
        q.sent.update(id=same.get("id"), to=q.dest)
        if not a.dry_run:
            q.notes += unstick.wake_stuck(dept, where, dest_inbox, place_dir, accounts_, ports, sessions_, source)
            q.link_goal(same.get("id"))
        return q.report_same(same)
    file = os.path.join(ask["inbox"], f"{ask['id']}-ask.md")
    if a.dry_run:
        return q.preview(waiting, file)
    path = deliver.put(ask["inbox"], os.path.basename(file), ask["body"])
    line = deliver.ask_head(ask["id"], ask["sender"], ask["body"], path)   # 返し方のコマンドの字は渡す側が組む（deliver.queued_text）
    marks = {**ask["boss"], "fresh": role.FRESH if ask["fresh"] else None, "ask-digest": digest}
    stop = q.enqueue(path, line, marks)
    if stop is not None:
        return stop
    convos.start_reading(dest_inbox, place_dir, q.notes)
    deliver.log(dest_inbox, wake.notice(to, ask["id"], wake.QUEUED, path, None, ports.now()))
    q.record(path, q.wake_dept())
    return 0


class _QueueAsk:
    """queue_ask の 1 回分の値（宛先の部署・受信箱・積む中身）と段（同じ中身の確かめ・dry-run の表示・錠の中の積み・部署を動かす・ログ）。"""

    def __init__(self, a, ports, notes, where, dept, dest_inbox, place_dir, to, heard, digest, ask, accounts_, sessions_, source, sent):
        self.a, self.ports, self.notes, self.where, self.dept = a, ports, notes, where, dept
        self.dest_inbox, self.place_dir, self.to, self.heard, self.digest = dest_inbox, place_dir, to, heard, digest
        self.ask, self.accounts_, self.sessions_, self.source, self.sent = ask, accounts_, sessions_, source, sent
        self.dest = {"company": ask["company"], "name": dept["attrs"].get("name"), "role": ask["role"]}

    def same_in(self, waiting):
        """順番待ちの中の、同じ中身（digest）の 1 件か None。"""
        return next((q for q in waiting if q.get("digest") == self.digest), None)

    def link_goal(self, task_id):
        """目標のログに、このタスクを結ぶ。"""
        queues.log_goal_link(self.ask.get("goal"), task_id, (self.ask.get("from") or {}).get("name"), self.ports)

    def report_same(self, same):
        """同じ中身が積まれていたので出力する（新しくは積まない。sent は呼ぶ側が先に書く）。"""
        print("\n".join(self.notes + [f"タスク {same.get('id')} → {self.where}  同じ中身のタスクが順番待ちに積まれている（新しく積まない）"]))
        return 0

    def preview(self, waiting, file):
        """--dry-run: 積む先と、会話に渡す 1 行を出す。"""
        ask, heard = self.ask, self.heard
        line = deliver.ask_head(ask["id"], ask["sender"], ask["body"], file) + deliver.tail(ask["required"], "<dispatch.py>")   # 渡す側が自分の置き場で組む
        print("\n".join(self.notes + [f"頼む先: {self.where}  順番待ちに積む（{len(waiting) + 1} 件目。窓には打たない。"
                                      + ("待ち受けが渡す）" if heard else "待ち受けが居ないので、窓に会話が居なければ attach で戻し、"
                                         "居れば手が空いてから裏で起動し直して、会話の始まりの待ち受けが渡す）"),
                                      f"順番待ち: {wakequeue.queue_dir(self.dest_inbox, self.place_dir)}", f"会話に渡す 1 行: {line}",
                                      "渡すときに書く属性: " + "、".join(f"company.{k}={v}" for k, v in ask["boss"].items() if v)]))
        return 0

    def enqueue(self, path, line, marks):
        """錠の中で順番待ちに積む。積まずに終わるなら終わりの値（宛先が畳まれた 1・同じ中身が先に積まれた 0）、積んだら None。"""
        ask, dest_inbox, place_dir = self.ask, self.dest_inbox, self.place_dir
        with wakemark.ask_lock(dest_inbox, place_dir):
            # 錠の中で宛先の属性を読み直す（読んでから今までの間に --handover が宛先を畳んでいれば、誰も渡さない順番待ちに積まない）
            if moved_away(self.dept["attrs"], self.ports.attrs(self.dept["path"])):
                print("\n".join(self.notes + [moved_text(self.where)]))
                return 1
            # 同じ中身の確かめを錠の中でし直す（錠の外で見てから今までの間に、同じタスクを打ったほかの --ask が積んでいれば 2 度渡る）
            same = self.same_in(wakequeue.queued(dest_inbox, place_dir))
            if same:
                self.sent.update(id=same.get("id"), to=self.dest)
                self.link_goal(same.get("id"))   # dry-run は錠の前で返っている
                return self.report_same(same)
            wakequeue.enqueue(dest_inbox, place_dir, {"id": ask["id"], "to": self.to, "file": path, "line": line,
                                                 "required": list(ask["required"]), "digest": self.digest,
                                                 "marks": marks, "at": self.ports.now(), "from": ask["sender"], "title": ask.get("title")})
        return None

    def wake_dept(self):
        """積んだ後に部署を動かす。戻せなかったときだけ、その訳（said）を返す。"""
        ask, dept, ports = self.ask, self.dept, self.ports
        failed = None
        if ask.get("own"):
            pass   # 宛先は頼んだこの会話（calls.hand_over）で、動いている。戻しも 1 行も要らない（ターンの終わりの待ち受けが渡す）
        elif not self.heard and convos.live_window(dept, ports) is None:
            if not dept.get("head_office"):
                self.notes += convos.nudge_notice(dept, self.to, self.dest_inbox, ports)
            pane, said = convos.revive(dept, self.accounts_, ports, self.sessions_, self.source)
            self.notes.append(said)
            if pane is None:
                # タスクは積んだので届いている（--forward は閉じてよい）。戻せなかったことはログのタスクの行の detail と出力に残す
                failed = said
        else:   # 待ち受けが居ても渡らずに止まっていれば動かす。居なければ、ターンの途中ならターンの終わりに張られ、手が空いていれば起動し直す
            self.notes += unstick.wake_stuck(dept, self.where, self.dest_inbox, self.place_dir, self.accounts_, ports, self.sessions_, self.source)
        return failed

    def record(self, path, failed):
        """ログに積んだ行を足し、目標に結び、sent を書いて出力する。"""
        ask, dept, ports = self.ask, self.dept, self.ports
        n = len(wakequeue.queued(self.dest_inbox, self.place_dir))
        detail = f"順番待ちに積んだ（{n} 件目。{'待ち受けが渡す' if self.heard else '部署の待ち受けが張られたら渡す'}）"
        if failed:
            detail += f"。部署の会話を戻せなかった（{failed}）。会話が戻れば、その始まりの待ち受けが渡す"
        queues.log_ask(ask["inbox"], ask["boss"]["boss-inbox"], {"id": ask["id"], "kind": "ask", "at": ports.now(), "status": "queued", "detail": detail,
                                   **ask["links"], "from": ask["from"], "to": {"company": ask["company"], "name": dept["attrs"].get("name"),
                                                              "role": ask["role"], "branch": dept["branch"], "path": dept["path"],
                                                              "pane": None, "wake": self.to}, "file": path, "title": ask.get("title")})
        self.link_goal(ask["id"])
        self.sent.update(id=ask["id"], to=self.dest)
        print("\n".join(self.notes + [f"タスク {ask['id']} → {self.where}  {detail}", f"- 本文: {path}"]))
