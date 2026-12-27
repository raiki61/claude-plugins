"""compact の判断（借りるか買うかの部品に聞く・延ばす・強制の線・ターンの終わり）と、判断の記録（wake_compact）。"""

import json
import os
import pathlib
import unittest
from unittest import mock

import inboxio
import renttalk
import wake_check
import wake_hook
import wake_warm
import tmproom
import wake_compact
import wake_window
from ports import chat_talk
import wakenames
import wakequeue
import wakestate
from nodes import deliver, provision
from . import scratch
from .wake_cases import write_line, ME, Window, HookBase


class HookCompact(HookBase):
    """compact の判断と記録。"""

    def transcript(self, tokens):
        path = os.path.join(scratch(), "t.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "x"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"usage": {
                "input_tokens": 10, "cache_read_input_tokens": tokens - 110, "cache_creation_input_tokens": 100}}}) + "\n")
        return path

    def test_a_compact_break_types_compact_and_the_talk_after_it_is_told_to_go_on(self):
        # 会話が --compact で印したターンの終わりに、待ち受けが窓に /compact <焦点> を打つ。compact の後の会話の始まりの待ち受けが
        # 印を外し、続きをさせる 1 行を渡す（タスクの途中の会話は、続きを渡されないと止まったまま）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0",
                                              wakenames.COMPACT: "s1", wakenames.COMPACT_FOCUS: "次は直しを書く"}, self.g)
        stop = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(150000)}
        w = Window(self.place)
        start = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}

        def compacted():   # compact の後の会話の始まり（同じ会話の id）の待ち受け
            self.assertEqual(w.writes, ["/compact 次は直しを書く"])
            kind, text = wake_check.checker(self.plan(), start, h=w, now=lambda: 5, me=lambda: ME)()
            self.assertEqual(kind, "wake")
            # 区切りで打った compact と、費用の読み（rentfx）が記録から見分ける印（renttalk.CUT_MARK）と、焦点を添える
            self.assertIn(renttalk.CUT_MARK, text)
            self.assertNotIn(renttalk.JUDGED_MARK, text)
            self.assertIn("次は直しを書く", text)
        self.assertEqual(wake_compact.compact_turn(self.plan(), stop, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                                pause=compacted, looks=1), ("end", None))
        self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        self.assertNotIn(wakenames.COMPACT_FOCUS, self.g.worktree_attrs(self.place))
        self.assertNotIn(wakenames.TYPED, self.g.worktree_attrs(self.place))   # 効いたのを見たら、打った字の控えを外す
        # 印が無ければ、compact の後の会話の始まりでも何も渡さない（持ち主が手で打った compact）
        self.assertIsNone(wake_compact.compact_turn(self.plan(), start, self.g.worktree_attrs(self.place), w, me=lambda: ME))

    def test_a_compact_break_types_whatever_the_size_and_wakes_the_talk_when_it_cannot_type(self):
        # 費用の判断は印のコマンドが印を付ける前に済ませた（mark_judge）。ターンの終わりは部品に聞き直さず、小さくても打つ
        with self.subTest('印が在れば部品に聞き直さず、小さくても打つ'):
            provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", wakenames.COMPACT: "s1"}, self.g)
            small = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(wakenames.COMPACT_FLOOR - 1)}
            w = Window(self.place)
            with mock.patch.object(wake_compact, "RENT", lambda *a, **k: self.fail("部品に聞き直した")):
                wake_compact.compact_turn(self.plan(), small, self.g.worktree_attrs(self.place), w, me=lambda: ME, pause=lambda: None,
                                       looks=1)
            self.assertEqual(w.writes, ["/compact"])
            self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        # 人の打ちかけの字は消さない。打てなければ訳を添えて、この会話のまま続けさせる
        with self.subTest('人の打ちかけの字は消さない'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1"}, self.g)
            big = {**small, "transcript_path": self.transcript(wakenames.COMPACT_FLOOR)}
            w = Window(self.place, box="打ちかけ")
            kind, text = self.checker(big, w)()
            self.assertEqual((kind, w.writes), ("wake", []))
            self.assertIn("compact できなかった: 窓の入力フィールドに打ちかけの字が在る", text)
            self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        # 打ったが完了したのを見られなければ、印を外して続けさせる（止まったままにしない）
        with self.subTest('打ったが完了したのを見られなければ、印を外して続けさせる'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1"}, self.g)
            w = Window(self.place)
            kind, text = wake_compact.compact_turn(self.plan(), big, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                                pause=lambda: None, looks=2)
            self.assertEqual((kind, w.writes), ("wake", ["/compact"]))
            self.assertIn("完了したのを見られない", text)
            # 打つ前に書いた控えは残す（送られずに残った /compact を、次の待ち受けと --move が機械の物と見分ける。wakenames.own_typed）
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.TYPED], wakenames.typed_mark("s1", "/compact"))
        # 打った /compact が入力フィールドに残れば Enter を 1 回だけ足す（残ったまま次の字に連なって届かない）
        with self.subTest('打った /compact が入力フィールドに残れば Enter を 1 回だけ足'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1"}, self.g)
            w = Window(self.place)
            w.prompt = lambda pane, text, wait: (w.writes.append(text), setattr(w, "box", text))
            wake_compact.compact_turn(self.plan(), big, self.g.worktree_attrs(self.place), w, me=lambda: ME, pause=lambda: None, looks=3)
            self.assertEqual(w.writes, ["/compact", ("enter",)])
        # ターンの終わりの直後にまだ動いていると見えても、手が空くのを見直してから打つ
        with self.subTest('ターンの終わりの直後にまだ動いていると見えても、手が空くのを見直してから打つ'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1"}, self.g)
            w = Window(self.place, status="working")
            w.pause = lambda: setattr(w, "status", "done")
            kind, _ = wake_compact.compact_turn(self.plan(), big, self.g.worktree_attrs(self.place), w, me=lambda: ME, pause=w.pause, looks=1)
            self.assertEqual((kind, w.writes), ("wake", ["/compact"]))
        # 区切り（--rest）や終わり（--done）の印が在る・ほかの会話の印のときは、compact しない
        with self.subTest('区切り・終わりの印か、ほかの会話の印なら compact しない'):
            for marks, payload in (({wakenames.REST: "s1"}, big), ({wakenames.COMPACT: "s0"}, big)):
                provision.mark(self.place, self.src, {wakenames.COMPACT: "s1", wakenames.REST: None, **marks}, self.g)
                self.assertIsNone(wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), Window(self.place),
                                                         me=lambda: ME))

    def test_a_compact_break_with_background_work_looks_at_the_transcript_instead_of_the_window(self):
        # 裏の処理が残る会話は、herdr がターンを終えていても working と出す。窓の状態の代わりに、会話の記録にターンの行が
        # 足されていないかで手が空いたと見て打つ（知らせは compact の後の会話に届く。my_notes のタスク 807aee）
        with self.subTest('裏の処理が残る会話は、窓が working でも会話の記録で見て打つ'):
            provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0", wakenames.COMPACT: "s1"}, self.g)
            busy = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(wakenames.COMPACT_FLOOR),
                    "background_tasks": [{"id": "b", "status": "running"}]}
            w = Window(self.place, status="working")
            kind, text = wake_compact.compact_turn(self.plan(), busy, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                                pause=lambda: None, looks=1)
            self.assertEqual((kind, w.writes), ("wake", ["/compact"]))
            self.assertIn("完了したのを見られない", text)   # 偽物の窓では compact の後の会話の始まりが来ない
        # 打つ前に会話が動いた（裏の処理の知らせでターンが始まった）なら打たない。動いている会話を起動せず、印を残して
        # そのターンの終わりにまた試す
        with self.subTest('打つ前に会話が動いた'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1"}, self.g)
            w = Window(self.place, status="working")

            def notified():
                with open(busy["transcript_path"], "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "user", "message": {"content": "<task-notification>"}}) + "\n")
            self.assertIsNone(wake_compact.compact_turn(self.plan(), busy, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                                     pause=notified, looks=1))
            self.assertEqual(w.writes, [])
            self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.COMPACT], "s1")
        # 会話が動いたかを見られない（会話の記録の場所が無い）なら、今までどおり打たない
        with self.subTest('会話が動いたかを見られない'):
            self.assertEqual(wake_window.compact_now(self.plan(), {**busy, "transcript_path": None}, {}, Window(self.place)),
                             wake_window.NOT_CLEARED_BACKGROUND)

    def rent_or_buy(self, *answers):
        """部品の偽物: 呼ばれるたびに answers を順に返し、呼ばれた (場面, facts) を self.asked_part に残す。"""
        self.asked_part = []
        it = iter(answers)

        def ask(scene, facts, transcript=None):
            self.asked_part.append((scene, facts))
            return next(it)
        return mock.patch.object(wake_compact, "RENT", ask)

    def judged_warm(self, log, clock, running=1):
        # running: ターンの終わりに裏で動いていた処理の数。既定は裏の処理を待って終えたターン（タスク a0 を結果報告していなくても、orders の
        # Stop フックは差し戻さず、ターンは本当に終わっている）
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0"}, self.g)
        payload = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": log, "background_tasks": []}
        conf = {"every": 240, "text": "（keepalive）", "ttl": 300, "limit": 2}
        plan = {"action": "rent", "due": 1240.0, "rent": 0.01, "reason": "within_buy_cost", "why": "w"}
        return payload, wake_warm.Warm(self.plan(), payload, conf, ["ask:a0"], now=lambda: clock[0],
                                       attrs_of=lambda cwd: self.g.worktree_attrs(self.place), plan=plan, compact=True,
                                       compact_with=lambda *a, **k: "窓の入力フィールドに打ちかけの字が在る", running=running)

    def test_at_keepalive_time_the_part_asks_the_talk_for_a_focus_and_its_answer_compacts(self):
        # keepalive の時刻に、先に compact を部品に聞く。打つ時で聞けと答えれば、keepalive の文の代わりに焦点の問いを送る（設計書の 6）
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        place = self.g.git_dir(self.place)
        with self.rent_or_buy(({"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}, None)):
            self.assertEqual(warm(), wake_compact.CONSULT_TEXT)
        self.assertRegex(self.asked_part[0][1].pop("key"), r"^s1/[0-9a-f]{8}$")
        # 問う前の判断には問いの費用（出力のトークンと、焦点が返らない割合）を足す（計画の 6 の足す 4。額にするのは部品）
        self.assertEqual(self.asked_part, [("compact", {"lifetime": 300, "ask": True, "deferred": 0,
                                                        "defer_limit": wake_compact.DEFER_LIMIT, "forced": False,
                                                        "consult_output_tokens": wake_compact.CONSULT_OUTPUT_TOKENS,
                                                        "consult_miss": wake_compact.CONSULT_MISS})])
        self.assertTrue(wakestate.compact_state(self.inbox, place, "s1")["asked"])
        self.assertEqual(inboxio.watch_records(self.inbox)[-1]["status"], "asked")
        # 問いで始まったターンの最後の答えを読み、2 回目の判断に渡す。打つなら焦点付きで打ち、compact の後の会話に待ちを続けさせる
        write_line(log, {"type": "user", "message": {"content": "Stop hook blocking error: " + wake_compact.CONSULT_TEXT}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "直しの残りと試験の結果"}]}})
        go = {"action": "buy", "consult": False, "reason": "consult_go", "prep": {"focus": "直しの残りと試験の結果"}, "why": "w"}
        w = Window(self.place)
        start = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}

        def compacted():
            self.assertEqual(w.writes, ["/compact 直しの残りと試験の結果"])
            kind, text = wake_check.checker(self.plan(), start, h=w, now=lambda: 5, me=lambda: ME)()
            # 費用の判断で打った compact の印（renttalk.JUDGED_MARK。費用の読みが記録から見分ける）と、会話が答えた焦点を添える
            self.assertIn(renttalk.JUDGED_MARK, text)
            self.assertIn("直しの残りと試験の結果", text)
        with self.rent_or_buy((go, None)):
            self.assertEqual(wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                                    pause=compacted, looks=1), ("end", None))
        self.assertEqual(self.asked_part[0][1]["answer"], {"go": True, "prep": {"focus": "直しの残りと試験の結果"}})
        self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        self.assertFalse(os.path.exists(wakestate.compact_path(self.inbox, place)))

    def test_a_skip_answer_defers_and_a_turn_not_started_by_the_question_is_not_read(self):
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        place = self.g.git_dir(self.place)
        with self.rent_or_buy(({"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}, None)):
            warm()
        write_line(log, {"type": "user", "message": {"content": wake_compact.CONSULT_TEXT}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "skip: 試験の途中"}]}})
        deferred = {"action": "rent", "consult": False, "reason": "consult_deferred", "why": "w"}
        with self.rent_or_buy((deferred, None)):
            self.assertIsNone(wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), Window(self.place),
                                                     me=lambda: ME))
        self.assertEqual(self.asked_part[0][1]["answer"], {"go": False, "why": "試験の途中"})
        self.assertEqual(wakestate.compact_state(self.inbox, place, "s1"), {"asked": False, "deferred": 1, "ending": False, "judged": False, "forced": False})
        # 問うた後に人の文などでターンが始まったら、その答えは問いへの答えと読まない（部品に聞かず、問うた印だけ外す）
        wakestate.compact_note(self.inbox, place, "s1", asked=True, deferred=1)
        write_line(log, {"type": "user", "message": {"content": "どう？"}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "進んでいる"}]}})
        with self.rent_or_buy():
            self.assertIsNone(wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), Window(self.place),
                                                     me=lambda: ME))
        self.assertEqual(self.asked_part, [])
        self.assertEqual(wakestate.compact_state(self.inbox, place, "s1"), {"asked": False, "deferred": 1, "ending": False, "judged": False, "forced": False})

    def test_past_the_defer_limit_it_compacts_without_asking_and_sends_the_keepalive_if_it_cannot(self):
        # 延ばした回数が上限に着くと部品は聞かずに buy を返す。焦点なしで打つ。打てなければ印を外し、keepalive の文を送る
        with self.subTest('延ばした回数が上限に着くと部品は聞かずに buy を返す'):
            log, clock = self.transcript(150000), [1240.0]
            payload, warm = self.judged_warm(log, clock)
            place = self.g.git_dir(self.place)
            wakestate.compact_note(self.inbox, place, "s1", deferred=wake_compact.DEFER_LIMIT)
            with self.rent_or_buy(({"action": "buy", "consult": False, "reason": "defer_limit_reached", "why": "w"}, None)):
                self.assertEqual(warm(), "（keepalive）")
            self.assertEqual(self.asked_part[0][1]["deferred"], wake_compact.DEFER_LIMIT)
            self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
            self.assertFalse(wakestate.compact_state(self.inbox, place, "s1")["judged"])
            row = inboxio.watch_records(self.inbox)[-1]
            self.assertEqual((row["sent"], row["compact"]), (1, "compact を打てなかった（窓の入力フィールドに打ちかけの字が在る）"))
        # 打てれば keepalive は送らない（compact の要求がキャッシュを読む。compact の後の会話の始まりの待ち受けが会話を起動する）
        with self.subTest('打てれば keepalive は送らない'):
            payload, warm = self.judged_warm(log, clock)
            warm.compact_with = lambda got, payload, attrs, still: self.assertEqual(attrs[wakenames.COMPACT], "s1")
            with self.rent_or_buy(({"action": "buy", "consult": False, "reason": "defer_limit_reached", "why": "w"}, None)):
                self.assertIsNone(warm())
            self.assertTrue(wakestate.compact_state(self.inbox, place, "s1")["judged"])
            self.assertEqual(deliver.records(self.inbox)[-1]["status"], "compacted")
        # 裏の処理が残る会話では、打つ口が窓の状態の代わりに still で会話が動いたかを見る。動いていたら keepalive も送らず、
        # ログにも書かずにこの待ちを終える（_tick で会話が動いたと見た時と同じ）
        with self.subTest('裏の処理が残る会話では、打つ口が窓の状態の代わりに still で会話が動いたか'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: None}, self.g)   # 前の打てた回の印（compact の後の待ち受けが外す物）
            wakestate.compact_forget(self.inbox, place)
            payload, warm = self.judged_warm(log, clock)
            seen = []

            def moved(got, payload, attrs, still):
                seen.append(still())
                with open(log, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "user", "message": {"content": "<task-notification>"}}) + "\n")
                seen.append(still())
                return wake_window.MOVED
            warm.compact_with = moved
            rows = len(inboxio.watch_records(self.inbox))
            with self.rent_or_buy(({"action": "buy", "consult": False, "reason": "defer_limit_reached", "why": "w"}, None)):
                self.assertIsNone(warm())
                self.assertIsNone(warm())
            self.assertEqual((seen, len(inboxio.watch_records(self.inbox))), ([True, False], rows))
            self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
            self.assertFalse(wakestate.compact_state(self.inbox, place, "s1")["judged"])

    def test_the_mark_command_asks_the_part_whether_compact_pays_when_it_is_typed(self):
        # --compact の印は、打った時に部品の action で決める（計画の 4.2。問いの費用は入れない）。部品が答えなければ文脈の下限
        # （COMPACT_FLOOR）か強制の線で決め、記録を読めなければ決めない（worth は None。呼ぶ側は印を書く）
        with self.subTest('--compact の印は、打った時に部品の action で決める'):
            attrs = {"role": "作業", "name": "調べ", "session": "s1"}
            ttl, no_line = (lambda cwd, attrs: 300), (lambda got, attrs: (None, "線が分からない"))
            big = self.transcript(wakenames.COMPACT_FLOOR * 2)
            not_yet = {"action": "rent", "reason": "within_buy_cost", "why": "not yet", "spent": 0.1, "compact_cost": 0.5}
            with self.rent_or_buy((not_yet, None)):
                judged = wake_compact.mark_judge(self.place, attrs, big, ttl, no_line)
            self.assertEqual((judged["worth"], judged["reason"], judged["spent"], judged["compact_cost"], judged["context"]),
                             (False, "within_buy_cost", 0.1, 0.5, wakenames.COMPACT_FLOOR * 2))
            self.assertIn("まだ compact の費用の元が取れないと答えた（not yet）", judged["why"])
            self.assertEqual({k: v for k, v in self.asked_part[0][1].items() if k not in ("lifetime", "key")},
                             {"ask": False, "deferred": 0, "defer_limit": 0, "forced": False})
            small = self.transcript(1000)
            with self.rent_or_buy(({"action": "buy", "reason": "reached_buy_cost", "why": "w"}, None)):
                self.assertTrue(wake_compact.mark_judge(self.place, attrs, small, ttl, no_line)["worth"])   # 下限より小さくても部品の答えで決める
            with self.rent_or_buy((None, "部品が入っていない"), (None, "部品が入っていない")):
                self.assertEqual(wake_compact.mark_judge(self.place, attrs, big, ttl, no_line)["worth"], True)
                judged = wake_compact.mark_judge(self.place, attrs, small, ttl, no_line)
            self.assertEqual((judged["worth"], judged["reason"]), (False, "floor"))
        # 部品が答えず下限より小さくても、強制の線に着いていれば元が取れると見る
        with self.subTest('部品が答えず下限より小さくても、強制の線に着いていれば元が取れると見る'):
            with self.rent_or_buy((None, "部品が入っていない")):
                self.assertTrue(wake_compact.mark_judge(self.place, attrs, small, ttl, lambda got, attrs: (1000, None))["worth"])
            with self.rent_or_buy():
                judged = wake_compact.mark_judge(self.place, attrs, None, ttl, no_line)
                self.assertEqual((judged["worth"], judged["context"]), (None, None))
                self.assertIn("会話の記録が見つからない", judged["why"])
                self.assertIsNone(wake_compact.mark_judge(self.place, attrs, "/none/t.jsonl", ttl, no_line)["worth"])
            self.assertEqual(self.asked_part, [])

    def test_at_the_forced_line_it_compacts_without_asking_even_without_the_part(self):
        # 文脈が強制の線（自動の compact の線の手前）に着いたら forced を真にして聞き、部品は聞かずに buy と答える（設計書の 2.3）。
        # 部品が無い・答えないときも、着いていれば打つ（自動の compact の線を上げた後に会話が伸び続けない）
        with self.subTest('文脈が強制の線に着けば、部品に聞かずに打つ'):
            log, clock = self.transcript(150000), [1240.0]
            payload, warm = self.judged_warm(log, clock)
            warm.line = 150000
            typed = []
            warm.compact_with = lambda got, payload, attrs, still: typed.append(attrs[wakenames.COMPACT_FOCUS])
            with self.rent_or_buy(({"action": "buy", "consult": False, "reason": "forced", "why": "w"}, None)):
                self.assertIsNone(warm())
            self.assertTrue(self.asked_part[0][1]["forced"])
            self.assertEqual(typed, [None])
            provision.mark(self.place, self.src, {wakenames.COMPACT: None}, self.g)   # compact の後の会話の始まりの待ち受けが外す物
            wakestate.compact_forget(self.inbox, self.g.git_dir(self.place))
            payload, warm = self.judged_warm(log, clock)
            warm.line, warm.plan = 150000, None
            warm.compact_with = lambda got, payload, attrs, still: typed.append(attrs[wakenames.COMPACT_FOCUS])
            with self.rent_or_buy((None, "部品が入っていない")):
                self.assertIsNone(warm())
            self.assertEqual(typed, [None, None])
            keep, row = inboxio.watch_records(self.inbox)[-1], deliver.records(self.inbox)[-1]   # keepalive の行と、打った口を書く compact の行
            self.assertEqual((keep["status"], keep["compact"], row["kind"], row["mouth"]), ("compacted", "forced", "compact", "forced"))
        # 線の手前なら forced は偽で、部品が答えなければ打たずに keepalive を送る
        with self.subTest('線の手前なら forced は偽で、部品が答えなければ打たずに keepaliv'):
            provision.mark(self.place, self.src, {wakenames.COMPACT: None}, self.g)
            wakestate.compact_forget(self.inbox, self.g.git_dir(self.place))
            payload, warm = self.judged_warm(log, clock)
            warm.line, warm.plan = 150001, None
            with self.rent_or_buy((None, "部品が入っていない")):
                self.assertEqual(warm(), "（keepalive）")
            self.assertEqual(inboxio.watch_records(self.inbox)[-1]["compact"], "部品が入っていない")

    def test_the_forced_line_overrides_a_part_that_does_not_answer_buy(self):
        # forced を知らない古い版の部品が rent と答えても、線に着いていれば buy にする（線は自動の compact を上げた後の歯止め）
        payload = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(150000)}
        rent = ({"action": "rent", "reason": "within_buy_cost", "why": "old"}, None)
        with self.rent_or_buy(rent, rent, rent):
            found, _ = wake_compact.compact_judge(payload, 300, True, line=150000)
            self.assertEqual((found["action"], found["reason"], found["consult"]), ("buy", "forced", False))
            self.assertIn("部品の答えは 'rent'", found["why"])
            self.assertEqual(wake_compact.compact_judge(payload, 300, True, line=150001), rent)
            self.assertEqual(wake_compact.compact_judge(payload, 300, True), rent)   # 線が無ければ文脈を見ない
        self.assertEqual([facts["forced"] for _, facts in self.asked_part], [True, False, False])
        # 寿命が分からず部品に聞けなくても、線に着いていれば打つ。文脈を読めなければ着いたとは見ない
        self.assertEqual(wake_compact.compact_judge(payload, None, True, line=150000)[0]["reason"], "forced")
        self.assertEqual(wake_compact.compact_judge({**payload, "transcript_path": "/none/t.jsonl"}, None, True, line=1),
                         (None, "キャッシュの寿命が分からない"))

    def test_a_forced_buy_after_the_question_keeps_the_focus_the_talk_gave(self):
        # 焦点を問うた後に線に着くと、部品は prep の無い buy（forced）を返す。会話が返した焦点で打つ
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        with self.rent_or_buy(({"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}, None)):
            self.assertEqual(warm(), wake_compact.CONSULT_TEXT)
        write_line(log, {"type": "user", "message": {"content": wake_compact.CONSULT_TEXT}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "直しの残り"}]}})
        w = Window(self.place)
        with self.rent_or_buy(({"action": "buy", "consult": False, "reason": "forced", "prep": None, "why": "w"}, None)):
            wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), w, me=lambda: ME,
                                   pause=lambda: None, looks=1, line_of=lambda got, attrs: (150000, None))
        self.assertTrue(self.asked_part[0][1]["forced"])
        self.assertEqual(w.writes[0], "/compact 直しの残り")

    def test_at_the_end_of_a_turn_it_only_checks_the_forced_line_and_never_asks(self):
        # ターンの終わりには部品に聞かず、問いも送らない（計画の 4.3。区切りは会話が --compact で印す）。強制の線に着いたときだけ、
        # 焦点なしで打つ（自動の compact はターンの途中でも打つ）
        log, clock = self.transcript(150000), [1000.0]
        payload, warm = self.judged_warm(log, clock)
        warm.ended, warm.line, typed = True, 150001, []
        warm.compact_with = lambda got, payload, attrs, still: typed.append(attrs[wakenames.COMPACT_FOCUS])
        rows = len(inboxio.watch_records(self.inbox))
        with mock.patch.object(wake_compact, "RENT", lambda *a, **k: self.fail("ターンの終わりに部品に聞いた")):
            self.assertIsNone(warm())
            self.assertEqual((typed, len(inboxio.watch_records(self.inbox))), ([], rows))   # ログには打った時だけ書く
            payload, warm = self.judged_warm(log, clock)
            warm.ended, warm.line = True, 150000
            warm.compact_with = lambda got, payload, attrs, still: typed.append(attrs[wakenames.COMPACT_FOCUS])
            self.assertIsNone(warm())
        self.assertEqual(typed, [None])
        keep, row = inboxio.watch_records(self.inbox)[-1], deliver.records(self.inbox)[-1]
        self.assertEqual((keep["status"], keep["when"]), ("compacted", "turn-end"))
        self.assertEqual({k: row.get(k) for k in ("kind", "status", "mouth", "focus", "when")},
                         {"kind": "compact", "status": "compacted", "mouth": "forced", "focus": False, "when": "turn-end"})
        # 強制の線が分からなければ、ターンの終わりには何も見ない
        payload = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": log, "background_tasks": []}
        self.assertFalse(wake_warm.Warm(self.plan(), payload, {"every": 240, "text": "k", "ttl": 300, "limit": 2}, [],
                                        compact=True, ended=True).ended)

    def test_the_turn_end_judgment_yields_to_queued_asks_unwanted_work_and_stopped_waits(self):
        # 順番待ちにタスクが在る（check が HOLD で渡すのを待つ）・仕事が要らなくなった・止めた待ちでは、ターンの終わりに強制の線でも打たない
        log, clock = self.transcript(150000), [1000.0]
        place = self.g.git_dir(self.place)
        typed = []

        def turn_end():
            payload, warm = self.judged_warm(log, clock)
            warm.ended, warm.line = True, 150000
            warm.compact_with = lambda got, payload, attrs, still: typed.append(1)
            self.assertIsNone(warm())
        wakequeue.enqueue(self.inbox, place, {"id": "a1", "line": "a1"})
        turn_end()
        for item in wakequeue.queued(self.inbox, place):
            os.remove(item["path"])
        wakestate.warm_note(self.inbox, place, "s1", ["ask:a0"], 1, stopped=True, spent=0.01)
        turn_end()
        os.remove(wakestate.warm_path(self.inbox, place))
        provision.mark(self.place, self.src, {wakenames.FINISHED: "1"}, self.g)
        turn_end()
        self.assertEqual(typed, [])

    def test_the_turn_end_judgment_does_not_compact_while_the_stop_hook_sends_the_turn_back(self):
        # 結果報告していないタスクが在り、裏の処理も無いターンの終わりは、Stop フック（stops.stop_hook）が差し戻している（ターンは終わっていない）。
        # 強制の線に着いていても打たない（2026-10-26 の見渡し。タスク番号 3ddd8e）
        log, clock = self.transcript(150000), [1000.0]
        typed = []
        for running in (0, None):   # None は裏の処理を数えられないとき（Stop フックも差し戻す）
            with self.subTest(running=running):
                payload, warm = self.judged_warm(log, clock, running=running)
                warm.ended, warm.line = True, 150000
                warm.compact_with = lambda got, payload, attrs, still: typed.append(1)
                self.assertIsNone(warm())
        self.assertEqual(typed, [])
        # --wait で人の回答待ちにしたタスクは差し戻さないので、ターンは終わっている。打つ
        payload, warm = self.judged_warm(log, clock, running=0)
        warm.ended, warm.line = True, 150000
        warm.compact_with = lambda got, payload, attrs, still: typed.append(1)
        provision.mark(self.place, self.src, {"waiting": "a0"}, self.g)
        self.assertIsNone(warm())
        self.assertEqual(typed, [1])

    def test_a_turn_end_compact_that_could_not_type_is_not_retried_in_the_same_round(self):
        # ターンの終わりに強制の線で打てなかったら、同じ周の送る時刻に打ち直さず keepalive を送る
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        warm.ended, warm.line, tried = True, 150000, []
        warm.compact_with = lambda got, payload, attrs, still: tried.append(1) or "窓の入力フィールドに打ちかけの字が在る"
        forced = ({"action": "buy", "consult": False, "reason": "forced", "why": "w"}, None)
        with self.rent_or_buy(forced, forced):
            self.assertEqual(warm(), "（keepalive）")
        self.assertEqual(len(tried), 1)
        self.assertIn("compact を打てなかった", inboxio.watch_records(self.inbox)[-1]["compact"])

    def test_turns_the_waiting_side_started_do_not_ask_again_at_their_end(self):
        # keepalive の文か問いで始まったターンの終わりには、ターンの終わりの判断を聞かない（keepalive は送る直前に聞き、問いの答えは
        # consult_answer が読む）。記録を読めないときも聞かない
        conf = {"text": "（keepalive）"}
        log = self.transcript(150000)
        payload = {"transcript_path": log}
        self.assertFalse(wake_warm.ours(payload, conf))
        for text in ("Stop hook blocking error: （keepalive）", wake_compact.CONSULT_TEXT, f"{tmproom.HEAD} 2.0 GB"):
            write_line(log, {"type": "user", "message": {"content": text}})
            write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "waiting"}]}})
            self.assertTrue(wake_warm.ours(payload, conf), text)
        write_line(log, {"type": "user", "message": {"content": "どう？"}})
        self.assertFalse(wake_warm.ours(payload, conf))
        self.assertTrue(wake_warm.ours({"transcript_path": None}, conf))

    def skip_end_scene(self):
        """終わり際の会話の skip: end を、延ばした回数に数えず、その待ちでは問い直さない所まで進める。ログ・時計・場所・文の組を返す。"""
        self.assertIn("skip: end", wake_compact.CONSULT_TEXT)
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        place = self.g.git_dir(self.place)
        with self.rent_or_buy(({"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}, None)):
            warm()
        write_line(log, {"type": "user", "message": {"content": wake_compact.CONSULT_TEXT}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "skip: end, delivering next"}]}})
        with self.rent_or_buy(({"action": "rent", "consult": False, "reason": "consult_deferred", "why": "w"}, None)):
            wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), Window(self.place), me=lambda: ME)
        self.assertEqual(wakestate.compact_state(self.inbox, place, "s1"), {"asked": False, "deferred": 0, "ending": True, "judged": False, "forced": False})
        self.assertEqual(inboxio.watch_records(self.inbox)[-1]["reply"], "end")
        payload, warm = self.judged_warm(log, clock)
        with mock.patch.object(wake_compact, "RENT", lambda *a, **k: self.fail("終わり際の待ちで部品に聞いた")):
            self.assertEqual(warm(), "（keepalive）")
        self.assertIn("skip: end", inboxio.watch_records(self.inbox)[-1]["compact"])
        return log, clock, place, payload

    def test_a_skip_end_answer_is_not_counted_and_the_wait_is_not_asked_again(self):
        # 終わり際の会話は skip: end と答える。延ばした回数に数えず、その待ちでは問い直さず、延期の上限でも打たない（計画の 4.2）。
        # 待ち受けの送った文で始まっていないターンが終わったら（新しい待ち）、印を下ろす
        self.skip_end_scene()

    def test_a_skip_end_answer_is_not_counted_and_the_wait_is_not_asked_again_forced_line(self):
        # 強制の線には、終わり際でも着けば打つ
        log, clock, place, payload = self.skip_end_scene()
        payload, warm = self.judged_warm(log, clock)
        warm.line, typed = 150000, []
        warm.compact_with = lambda got, payload, attrs, still: typed.append(1)
        with mock.patch.object(wake_compact, "RENT", lambda *a, **k: self.fail("終わり際の待ちで部品に聞いた")):
            self.assertIsNone(warm())
        self.assertEqual(typed, [1])

    def test_a_skip_end_answer_is_not_counted_and_the_wait_is_not_asked_again_turn_end(self):
        # 待ち受けの文で始まったターンの終わりでは下ろさず、人の文で始まったターンの終わりで下ろす
        log, clock, place, payload = self.skip_end_scene()
        payload, warm = self.judged_warm(log, clock)
        provision.mark(self.place, self.src, {wakenames.COMPACT: None, wakenames.COMPACT_FOCUS: None}, self.g)
        wakestate.compact_note(self.inbox, place, "s1", deferred=1, ending=True)
        conf = {"every": 240, "text": "（keepalive）", "ttl": 300, "limit": 2}
        stop = {**payload, "cwd": self.place}
        attrs_of = lambda cwd: self.g.worktree_attrs(self.place)

        def turn_end():
            with mock.patch.object(wake_compact, "RENT", lambda *a, **k: (None, "部品が入っていない")):
                self.assertIsNotNone(wake_warm.warm_for(self.plan(), stop, conf_of=lambda cwd, attrs, read: conf, attrs_of=attrs_of,
                                                        line_of=lambda got, attrs: (None, "線が分からない")))
        write_line(log, {"type": "user", "message": {"content": "Stop hook blocking error: （keepalive）"}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "waiting"}]}})
        turn_end()
        self.assertTrue(wakestate.compact_state(self.inbox, place, "s1")["ending"])
        write_line(log, {"type": "user", "message": {"content": "次はこれ"}})
        write_line(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "やった"}]}})
        turn_end()
        self.assertEqual(wakestate.compact_state(self.inbox, place, "s1"), {"asked": False, "deferred": 1, "ending": False, "judged": False, "forced": False})
        self.assertTrue(wake_compact.ending({"go": False, "why": "End"}))
        self.assertFalse(wake_compact.ending({"go": False, "why": "endless loop"}))
        self.assertTrue(wake_compact.ending({"go": False, "why": "end. delivering next"}))
        self.assertFalse(wake_compact.ending({"go": False, "why": "end user is typing"}))   # end の後が語なら、人が打ちそうだという skip
        self.assertFalse(wake_compact.ending({"go": True, "prep": {"focus": "end"}}))

    def test_the_ledger_tells_the_reply_kinds_of_the_question(self):
        self.assertEqual([wake_compact.reply_kind(a) for a in ({"go": True, "prep": {"focus": "f"}}, {"go": False, "why": "end"},
                                                            {"go": False, "why": "no reply"}, {"go": False, "why": "試験の途中"})],
                         ["focus", "end", "none", "skip"])
        log, clock = self.transcript(150000), [1240.0]
        payload, warm = self.judged_warm(log, clock)
        with self.rent_or_buy(({"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}, None)):
            warm()
        write_line(log, {"type": "user", "message": {"content": "どう？"}})
        with self.rent_or_buy():
            wake_compact.compact_turn(self.plan(), payload, self.g.worktree_attrs(self.place), Window(self.place), me=lambda: ME)
        self.assertEqual((inboxio.watch_records(self.inbox)[-1]["status"], inboxio.watch_records(self.inbox)[-1]["reply"]),
                         ("skipped", "interrupted"))

    def test_the_first_judgment_asks_again_without_the_question_cost_if_an_old_part_refuses_it(self):
        payload = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(150000)}
        buy = {"action": "buy", "consult": True, "reason": "reached_buy_cost", "why": "w"}
        with self.rent_or_buy((None, "unknown key consult_output_tokens"), (buy, None)):
            self.assertEqual(wake_compact.compact_judge(payload, 300, True), (buy, None))
        self.assertEqual(["consult_output_tokens" in facts for _, facts in self.asked_part], [True, False])
        # 2 回目の判断（問いへの答え）と問わない判断には足さない
        with self.rent_or_buy((buy, None), (buy, None)):
            wake_compact.compact_judge(payload, 300, True, answer={"go": False, "why": "x"})
            wake_compact.compact_judge(payload, 300, False)
        self.assertEqual(["consult_output_tokens" in facts for _, facts in self.asked_part], [False, False])

    def test_a_typed_mark_leaves_a_compact_row_with_its_mouth(self):
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", "ask": "a0",
                                              wakenames.COMPACT: "s1", wakenames.COMPACT_FOCUS: "f"}, self.g)
        stop = {"hook_event_name": "Stop", "session_id": "s1", "transcript_path": self.transcript(150000)}
        w = Window(self.place)
        start = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
        pause = lambda: wake_check.checker(self.plan(), start, h=w, now=lambda: 5, me=lambda: ME)()
        wake_compact.compact_turn(self.plan(), stop, self.g.worktree_attrs(self.place), w, me=lambda: ME, pause=pause, looks=1)
        row = deliver.records(self.inbox)[-1]
        self.assertEqual({k: row.get(k) for k in ("kind", "status", "mouth", "focus", "session", "ask")},
                         {"kind": "compact", "status": "compacted", "mouth": "mark", "focus": True, "session": "s1", "ask": "a0"})
        # keepalive の時刻の判断が強制の線で付けた印は forced、ほかの判断で付けた印は keepalive と書く
        for forced, mouth in ((True, "forced"), (False, "keepalive")):
            provision.mark(self.place, self.src, {wakenames.COMPACT: "s1", wakenames.COMPACT_FOCUS: None}, self.g)
            wakestate.compact_note(self.inbox, self.g.git_dir(self.place), "s1", judged=True, forced=forced)
            wake_compact.compact_turn(self.plan(), stop, self.g.worktree_attrs(self.place), w, me=lambda: ME, pause=pause, looks=1)
            self.assertEqual({k: deliver.records(self.inbox)[-1].get(k) for k in ("mouth", "focus")}, {"mouth": mouth, "focus": False})

    def test_a_note_of_the_old_version_with_the_turn_end_count_reads_without_it(self):
        place = self.g.git_dir(self.place)
        wakestate.compact_note(self.inbox, place, "s1")
        with open(wakestate.compact_path(self.inbox, place), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "asked": True, "deferred": 2, "judged": False, "turned": 3}, f)
        self.assertEqual(wakestate.compact_state(self.inbox, place, "s1"),
                         {"asked": True, "deferred": 2, "ending": False, "judged": False, "forced": False})

    def test_talk_of_finds_the_largest_record_of_a_session_across_accounts(self):
        home = pathlib.Path(scratch())
        for account, size in ((".claude-p1", 10), (".claude-p2", 30), (".claude-p3", 0)):
            (home / account / "plugins").mkdir(parents=True)
            (home / account / "plugins" / chat_talk.PLUGINS_FILE).write_text("{}", encoding="utf-8")
            if size:
                (home / account / "projects" / "-x").mkdir(parents=True)
                (home / account / "projects" / "-x" / "s1.jsonl").write_text("x" * size, encoding="utf-8")
        self.assertEqual(chat_talk.talk_of("s1", str(home)), str(home / ".claude-p2" / "projects" / "-x" / "s1.jsonl"))
        for bad in ("s2", "../s1", "", None):
            self.assertIsNone(chat_talk.talk_of(bad, str(home)), bad)

    def test_reply_answer_reads_the_first_line(self):
        self.assertEqual(wake_compact.reply_answer("\n 直しの残り \n二行目"), {"go": True, "prep": {"focus": "直しの残り"}})
        self.assertEqual(wake_compact.reply_answer("Skip：試験の途中"), {"go": False, "why": "試験の途中"})
        self.assertEqual(wake_compact.reply_answer("skip:"), {"go": False, "why": "skip"})
        # skip の後ろに : の無い字は焦点と読む（「Skip list」の見出しなど）
        self.assertEqual(wake_compact.reply_answer("Skip list の直し"), {"go": True, "prep": {"focus": "Skip list の直し"}})
        self.assertEqual(wake_compact.reply_answer(""), {"go": False, "why": "no reply"})

    def test_a_typed_prompt_takes_the_compact_mark_off_but_the_typed_compact_does_not(self):
        provision.mark(self.place, self.src, {"role": "作業", "name": "調べ", "session": "s1", wakenames.COMPACT: "s1",
                                              wakenames.COMPACT_FOCUS: "f"}, self.g)
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s1", "prompt": "/compact f"})
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.COMPACT], "s1")
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s1", "prompt": "どう？"})
        self.assertNotIn(wakenames.COMPACT, self.g.worktree_attrs(self.place))
        self.assertNotIn(wakenames.COMPACT_FOCUS, self.g.worktree_attrs(self.place))

    def test_context_of_reads_the_last_usage(self):
        self.assertEqual(wake_compact.context_of(self.transcript(123456)), 123456)
        self.assertIsNone(wake_compact.context_of(None))
        self.assertIsNone(wake_compact.context_of("/none/t.jsonl"))
        path = self.transcript(123456)
        with open(path, "a", encoding="utf-8") as f:   # エラーや割り込みの <synthetic> の応答は数が 0。飛ばして前の応答を読む
            f.write(json.dumps({"type": "assistant", "message": {"model": "<synthetic>", "usage": {"input_tokens": 0}}}) + "\n")
        self.assertEqual(wake_compact.context_of(path), 123456)

    def test_a_turn_that_ends_well_takes_the_limit_wait_mark_off(self):
        # 使用上限か時間帯で止まった会話のターンが誤りなく終わったら、--move --if-limited の待ちの印を外す（待っている処理は
        # 続きの 1 行を打たずにやめる）。人の文が始めたターンが断られたとき（Stop でなく StopFailure）は外さない
        provision.mark(self.place, self.src, {"role": "相談", "name": "社長室", "session": "s1", wakenames.LIMIT_HOLD: "1-1"}, self.g)
        wake_hook.resume_from_wait({"cwd": self.place, "session_id": "s1"})
        wake_hook.ended_well({"cwd": self.place, "session_id": "s1", "hook_event_name": "StopFailure"})
        wake_hook.ended_well({"cwd": self.place, "session_id": "s9", "hook_event_name": "Stop"})   # 場所のほかの会話では外さない
        self.assertEqual(self.g.worktree_attrs(self.place)[wakenames.LIMIT_HOLD], "1-1")
        wake_hook.ended_well({"cwd": self.place, "session_id": "s1", "hook_event_name": "Stop"})
        self.assertNotIn(wakenames.LIMIT_HOLD, self.g.worktree_attrs(self.place))


if __name__ == "__main__":
    unittest.main()
