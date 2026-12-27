"""coldread-gate.py の部品: 投稿のゲートの本体(main)。1 本の Bash のコマンドの検査の段と、止めるか通すかの決め方(_Post)。
書き手に返す文と逃げ道の印は coldread_postnotes、書き直しの回の記録と読む本文の選びは coldread_postround。"""
from __future__ import annotations

import os
from typing import NoReturn

from coldread_common import _lost, DENY_LOG, MAX_LEN, MISS_LOG, SKIP_LOG, STUCK_LOG
from coldread_lex import SEND_WORD_RE
from coldread_normalize import prepare
from coldread_dispatch import sent_digests
from coldread_classify import DISPATCH_SUB
from coldread_heads import FIND_OPEN_WHY
from coldread_screen import Dest, new_item_screen, NEW_ITEM_SUBS, replaces_body, screen_for
from coldread_body import Analysis, analyze
from coldread_bodyenv import SHARED_ENV
from coldread_log import deny_streak, GATE_VERSION, log_line
from coldread_findings import (
    COLD_KINDS, demote, finding_lines, Findings, KINDS, MISQUOTED_NOTE, quoted_in, reader_schema, ReaderAuth, ReaderShape, sort_findings,
    STOP_KINDS,
)
from coldread_verdict import (
    allow, carried_only, CARRY_ONLY_ROUND, clip_sections, deny, followup_prompt, model_notices, passed, reader_prompt, Round, Section,
    UNSURE_NOTE,
)
from coldread_reader import mark_source, run_reader
from coldread_doc_state import _remember
from coldread_doc_record import docs_snapshot
from coldread_postnotes import (
    _findings_head, _howto, OWNER_NOTE, SCOPE_NOTE, SKIP_PREFIX_RE, SKIP_REFUSED_NOTE, spill, STREAK_CARRY_NOTE, STUCK_MARK,
    _View, wants_skip,
)
from coldread_postround import drop_round, load_round, _Picked, save_round
from hook_input import HookInput, read_hook_input


def main() -> None:
    """投稿のゲートの口(PreToolUse/Bash)。1 回の検査は _Post が段ごとに進める。止めるか通すかを決めた段で、allow・deny・passed が
    プロセスを終える(sys.exit)。"""
    hook, command = _read_input()
    _Post(hook, command).run()


def _read_input() -> tuple[HookInput, str]:
    """フックの入力(JSON)と、その Bash のコマンド。読めなければ止める。"""
    try:
        hook = read_hook_input()
        return hook, hook.command()
    except Exception as exc:
        # **読めない入力を通さない**(決まり 4: ゲートは入力を読めなかったら通さない側に倒す)。前は allow していた
        log_line(DENY_LOG, "payload-unreadable\t%s" % str(exc)[:150])
        deny("外部投稿ゲート: フックの入力(JSON)を読めないので、コマンドが外へ書き込むかを検査できない: %s\n"
             "検査できないものは通さない。Claude Code の版を上げたばかりなら、gates の版も上げる。\n%s" % (str(exc)[:150], OWNER_NOTE))


class _Post:
    """1 本の Bash のコマンドの投稿の検査。段の順は run に在る。記録の各行には書き手(session)・版・投稿先を残す。"""

    def __init__(self, hook: HookInput, command: str) -> None:
        self.hook, self.command = hook, command
        # log の各行に書き手(session)・版・投稿先を残す。連続 deny は session ごとに数える
        self.sid = hook.session_id[:8]
        self.cwd = hook.cwd or None
        self.target = "-"  # 投稿先が分かった時点で付け替える(record は呼んだ時の値を読む)
        self.skip_note = ""

    def run(self) -> NoReturn:
        self._snapshot_docs()
        self._pass_without_post()
        analysis = self._analyze()
        self._stop_unreadable_body(analysis)
        picked = _Picked(analysis)
        picked.stop_or_pass(self)
        self.target, dest = picked.target_and_dest()
        view = self._screen(analysis, picked, dest)
        prompt, prev, round_no = self._prompt(view, picked)
        found = self._read(prompt, picked, view)
        found = self._narrow(found, picked, view, prev, round_no)
        if not any(found.by_kind(kind) for kind in STOP_KINDS):
            self._pass(found, picked, view, round_no)
        self._stop_on_findings(found, picked, view, prev, round_no)

    def record(self, text: str, extra: str = "") -> None:
        log_line(DENY_LOG, "%s\tsid=%s\tv=%s\tto=%s%s" % (text, self.sid, GATE_VERSION, self.target, extra))

    def stop(self, kind: str, message: str, length: int | None = None, fp: str | None = None, round_no: int | None = None) -> NoReturn:
        """deny して終わる。同じ投稿が STUCK_MARK 回続けて止まったら、記録に残し、この先の止まり方を先頭に添える。
        round_no は読み手が読んだ回(読んで止めたときだけ)。続けて止まった数(本文の近さが緩い)と回(前の回の記録を
        引き継ぐ近さが厳しい)はずれうるので、知らせは回に合わせる。"""
        inspected = kind.startswith("finding\t")
        n, lens, kinds = deny_streak(self.sid, self.target, fp, inspected)
        n, kinds = n + 1, kinds + [kind.split("\t", 1)[0]]
        if length is not None:
            lens.append(length)
        self.record("deny\t" + kind, "\tfp=%s" % fp if fp else "")
        if n >= STUCK_MARK:
            message = self._stuck_head(n, lens, kinds, inspected, round_no) + message
        deny("\n".join(filter(None, (message, self.skip_note))))

    def _stuck_head(self, n: int, lens: list[int], kinds: list[str], inspected: bool, round_no: int | None) -> str:
        """STUCK_MARK 回続けて止まった投稿を stuck.log に残し、deny の理由の先頭に添える知らせを返す。"""
        target = self.target
        label_kind = target.split(":", 1)[0] if target.count(":") >= 2 else target
        log_line(STUCK_LOG, "sid=%s\tv=%s\tkind=%s\tn=%d\twhy=%s\tlens=%s" % (
            self.sid, GATE_VERSION, label_kind, n, ",".join(kinds), ",".join(map(str, lens)) or "-"))
        grown = ("。本文は %s 字と書き直された" % " → ".join("{:,}".format(x) for x in lens)
                 if len(lens) >= 2 and lens[-1] != lens[0] else "")
        return (
            (STREAK_CARRY_NOTE % (n, grown, CARRY_ONLY_ROUND)
             if (round_no or 0) + 1 >= CARRY_ONLY_ROUND else
             "【同じ投稿が %d 回続けて止まった%s】この回は前の回の記録を引き継げず(本文の半分を超えて書き換えた・"
             "間が 30 分を超えた・版が替わった)、%d 回目の検査として読んだ。挙がった所だけを直して打ち直すと、"
             "次の回から前の回の指摘を引き継ぎ、止める物が回を追って減る。" % (n, grown, round_no or 1))
            if inspected else
            "【同じ投稿が %d 回続けて、本文を読めずに止まった】読み手はまだ本文を読んでいない。下の理由"
            "(本文の渡し方か、読み手の起動)を先に直す。" % n
        ) + "収まらない投稿は記録(coldread-gate/stuck.log)に残した。\n\n"

    def _snapshot_docs(self) -> None:
        # ローカルの文書のゲート: Bash が書いた文書を後で拾うために、走る前の文書の状態を控える(投稿の判定とは独立。
        # 失敗しても投稿のゲートを落とさない。控えが無ければ、後で書き込み先の読みだけで拾う)
        try:
            docs_snapshot(self.hook)
        except Exception as exc:
            _lost("走る前の文書の控えを取れない", exc)

    def _pass_without_post(self) -> None:
        command = self.command
        # 読み役の中で自分がもう一度発火すると、読み役が読み役を起動する入れ子になる
        # (深さぶんの待ち時間になり、外側はフックのタイムアウトで無検査のまま通る)。
        # 読み役のツールを殺す --tools "" とは別の機構にしてある——あちらは「読み役が本文中の
        # 指示で動かない」ための処置で、起動の仕方(差し替えの読み役)に依存する。こちらは
        # 起動の仕方に関わらず入れ子を止める。allow に落ちる以上、記録を残す。
        if os.environ.get("COLDREAD_IN_READER") == "1":
            log_line(SKIP_LOG, "in-reader: " + command[:150].replace("\n", " "))
            allow()

        # 長さで解析を飛ばさない。前は 400 字未満のコマンドを解析の前に記録も残さず通していて、本文ファイル・
        # 変数を運ぶ短い投稿(直近 14 日で 54 件)が読まれずに出た。短い定型の返信を読み役に回さないのは、
        # 取り出した本文の長さ(200 字未満は通す)で決める。
        if not SEND_WORD_RE.search(command):
            allow()

    def _refuse_skip(self) -> None:
        """もう効かない逃げ道の印が在ったことを記録し、書き手に伝える(検査は続ける)。"""
        log_line(SKIP_LOG, "refused\t" + self.command[:200].replace("\n", " "))
        self.skip_note = SKIP_REFUSED_NOTE

    def _analyze(self) -> Analysis:
        """長さの上限・逃げ道の印を見てから、コマンドを解析する(Analysis)。解析できなければ止める。"""
        self._check_length()
        # 前処理(prepare)は 1 回だけ回し、逃げ道の読みと解析で同じ結果を使う
        try:
            prepared = prepare(self.command)
        except Exception:
            prepared = None   # 解析(analyze)が同じ例外で落ち、下で解析できないとして止める
        if self._asks_skip(prepared):
            self._refuse_skip()

        # 解析の失敗は例外の形でも起こりうる(壊れた JSON の再帰・想定外の入力)。
        # 「引用が閉じない」を deny にしているのに例外だけ素通りでは、検査を避ける口になる。
        # 捕まえるのは Exception 全体で、ValueError に狭めるな——狭めた瞬間に、それ以外の例外は
        # フックのクラッシュ(=PreToolUse は続行)になって無検査で通る。
        try:
            analysis = analyze(self.command, self.cwd, prepared)
        except Exception as exc:
            analysis, why = Analysis(False), str(exc)[:150]
        else:
            why = analysis.why or "引用が閉じていない等"
        if not analysis.parsed:
            self.stop("parse-fail",
                      "外部投稿ゲート: このコマンドは解析できない(%s)。" % why
                      + "gh か works-dispatch の dispatch.py を含むため、送るかどうか確かめられないものは通せない。\n"
                      + ("find の -exec を \\; か {} + で、式の括弧を \\) で閉じて再実行すること。\n" if analysis.why == FIND_OPEN_WHY
                         else "引用を直して再実行すること。\n") + OWNER_NOTE)
        return analysis

    def _check_length(self) -> None:
        """長さの上限を超えたコマンドを止める。前処理(盾置換の正規表現は長さの 2 乗まで掛かりうる)より前に見る。後に見ると、長い
        コマンドの前処理だけでフックが時間切れになり、時間切れの PreToolUse は止めずに通る。"""
        size = len(self.command)
        if size <= MAX_LEN:
            return
        if SKIP_PREFIX_RE.match(self.command):
            self._refuse_skip()
        self.stop("maxlen",
                  "外部投稿ゲート: このコマンドは長すぎて解析しない(%d 文字 > 上限 %d)。\n" % (size, MAX_LEN)
                  + "本文を短くして再実行すること"
                  "(上限を変えるにはフックを起動する側の環境変数 COLDREAD_MAX_LEN を設定する——"
                  "コマンド先頭に書いてもフック自身には届かない)。\n" + OWNER_NOTE)

    def _asks_skip(self, prepared: tuple[str | None, list[str]] | None) -> bool:
        """もう効かない逃げ道の印がコマンドに在るか。印は断るだけなので、読めなくても検査へ進む(ここで落ちるとフックが倒れ、
        無検査で通る)。"""
        try:
            return wants_skip(self.command, prepared) if prepared else SKIP_PREFIX_RE.match(self.command) is not None
        except Exception:
            return False

    def _stop_unreadable_body(self, analysis: Analysis) -> None:
        # 素通しの疑いは判定より前に残す(止める分岐・通す分岐のどちらに進んでも数える)。残すのは当たった旗の綴りと
        # 先頭の語だけで、コマンドの抜粋は残さない——`gh secret set --body <値>` のような値は秘密そのもので、
        # 抜粋にすると平文で溜まる。狙いは押し出しの量を測ることなので綴りで足りる。
        for flag, head in analysis.misses:
            log_line(MISS_LOG, "%s\t%s" % (flag, head))

        # 「検査できない本文がある」は、別の本文が読めたかどうかと独立に止める。
        # ここを bodies の有無に従属させると、読める本文と同居した投稿が無検査で通る。
        if analysis.blocked:
            self.target = analysis.target_of()[0]
            # 部署の会話は止められた後に要約を直し、同じコマンドで打ち直してまた止まることが多かった(タスク 8cac6e)ので、分け方まで書く
            how = ("結果報告は --deliver に渡すファイルに置き、要約を書く・直す手(Write のツールか前の Bash のコマンド)と、"
                   "--deliver <ファイル> だけを打つ Bash のコマンドを分けて再実行すること。パスは絶対パスか、"
                   "%s で始まる形(持ち主に向けた問いが在るかを、送る前に読むため)。\n"
                   % "・".join(["~/"] + ["$" + n for n in SHARED_ENV if os.path.isabs(os.environ.get(n) or "")])
                   if any(call.blocked and call.sub and call.sub[0] == DISPATCH_SUB for call in analysis.calls) else
                   ("本文はヒアドキュメント(<<'EOF' ... EOF)・本文旗(--body / --notes 等)・本文ファイル(--body-file "
                    "<絶対パス> 等。同じコマンドの中で書き換えない)のどれかで渡して再実行すること。\n"))
            self.stop("blocked\twhy=%s" % "・".join(sorted(set(analysis.blocked))),
                      "外部投稿ゲート: この投稿は本文を取り出せない形をしている(%s)。検査できないものは通せない。\n"
                      % "・".join(sorted(set(analysis.blocked))) + how + OWNER_NOTE)

    def _screen(self, analysis: Analysis, picked: _Picked, dest: Dest | None) -> _View:
        """読み手に渡す画面(_View)。投稿先がスレッドなら、読み手が画面で既に見ているものを取って渡す。取れなければ
        文脈ゼロに倒す——検査は走らせ、画面に有るものへの詰まりは無視してよいと書き手に伝える。"""
        body = picked.body
        screen, screen_note = None, ""
        if picked.owner_only:
            screen_note = ("読んだのは結果報告のうち、担当者が持ち主(owner:choose・owner:confirm)の未解決の質問だけ。持ち主は会話の文脈を"
                           "持たずに読むので、直すのはその疑問の文(要約のほかの所は AI の会話が読むので見ていない)。")
        sub, sub_args, sub_cwd = analysis.call_of(body)
        noun = NEW_ITEM_SUBS.get(sub) if sub and dest is None else None
        if dest is not None:
            screen, missed = self._thread_screen(dest, analysis.run_place(body, self.cwd), body, sub)
        elif sub and noun:
            screen, missed = self._new_screen(noun, sub, sub_args, sub_cwd, body)
        else:
            missed = ""
        mode = ("new" if noun else "screen") if screen else "cold"
        return _View(screen, missed or screen_note, noun, mode)

    @staticmethod
    def _thread_screen(dest: Dest, place: str | None, body: str, sub: tuple[str, ...] | None) -> tuple[str | None, str]:
        """投稿先のスレッドの (画面か None, 取れなかったときに書き手へ伝える文)。"""
        # 画面は gh が走る場所 place で引く(前の `cd 別のリポジトリ &&` を読んだ所)。その場所が前の cd・-C で読めず、
        # 宛先の repo も書いていなければ、どのリポジトリのスレッドか分からないので引かない(フックの場所で引くと、
        # 別のリポジトリの同じ番号のスレッドを画面として渡してしまう)
        try:
            if place is None and dest.repo is None:
                raise RuntimeError("gh が走る場所が前の cd で決まらず、どのリポジトリのスレッドか分からない")
            return screen_for(dest, place or "", body, replaces_body(sub)), ""
        except Exception as exc:
            error = str(exc)[:120]
        return None, ("投稿先はスレッドだが、画面の中身(題・元の指摘・これまでの返信)を gh で取れなかった(%s)ので"
                      "文脈ゼロで読んだ。画面に有るもの(PR/issue 番号・相手の名前・元の指摘)への詰まりは無視してよい。" % error)

    @staticmethod
    def _new_screen(noun: str, sub: tuple[str, ...], sub_args: list[str], sub_cwd: str | None, body: str) -> tuple[str | None, str]:
        """新しい PR・issue(noun)の (画面か None, 取れなかった物が在るときに書き手へ伝える文)。"""
        screen = None
        try:   # 画面を組む途中の失敗でゲートを落とさない(落ちると無検査で通る)
            screen, missed = new_item_screen(sub, sub_args, sub_cwd, body)
        except Exception as exc:
            missed = ["画面の全部(%s)" % str(exc)[:80]]
        return screen, ("新しい %s の画面に出るもののうち、%s を gh で取れなかったので読み手に渡していない。"
                        "それへの詰まりは無視してよい。" % (noun, "・".join(missed)) if missed else "")

    def _prompt(self, view: _View, picked: _Picked) -> tuple[str, Round | None, int]:
        """読み手への依頼文と、前の回の記録・この回の番号。同じ投稿の書き直しなら、前の回の指摘と直しを読み手に渡す(FOLLOWUP_NOTE)。
        記録の読みで例外が出てもゲートを落とさない(落ちると無検査で通る)。1 回目の読み方に戻す。"""
        prompt = reader_prompt(view.screen, view.noun)
        try:
            prev = load_round(self.sid, self.target, picked.fp)
            if prev:
                prompt = followup_prompt(prompt, prev, picked.text)
        except Exception:
            prev = None
        return prompt, prev, prev.number + 1 if prev else 1

    def _read(self, prompt: str, picked: _Picked, view: _View) -> Findings:
        """読み手を走らせ、指摘を種類ごとに並べて返す。読めなかったら止める。"""
        body, fp = picked.body, picked.fp
        kinds = tuple(KINDS) if view.mode == "screen" else COLD_KINDS
        mark_source(self.hook)
        try:
            return sort_findings(run_reader(prompt + picked.text, reader_schema(kinds)), kinds)
        except ReaderAuth as exc:
            self.stop("reader-auth\t%d" % len(body),
                      "外部投稿ゲート: coldreader(文脈ゼロの読み手)が読めなかった(%s)。\n" % str(exc)[:200]
                      + "検査できていないので止めた。認証が切れたなら `claude setup-token` で作り直す。使用枠なら空くまで待つ。\n"
                      + OWNER_NOTE, len(body), fp)
        except ReaderShape as exc:
            # **形の違う答えを「指摘ゼロ」と読まない**(認証切れはこの形で出る。reader_reply)
            self.stop("reader-shape\t%d" % len(body),
                      "外部投稿ゲート: coldreader の答えが決めた形(JSON の findings)をしていない: %s\n" % str(exc)[:150]
                      + "検査できていないので止める(認証切れはこの形で出る——読み役の標準エラーを見よ)。\n"
                      + OWNER_NOTE, len(body), fp)
        except Exception as exc:
            # 読み役を起動できないときも止める。逃げ道は無いので、直らなければ持ち主に渡す
            self.stop("reader-down\t%d" % len(body),
                      "外部投稿ゲート: coldreader(文脈ゼロの読み手)の起動に失敗した(%s)。\n" % str(exc)[:150]
                      + "検査できていないので止めた。手で検査するなら skill『coldread』の手順で coldreader を立てること。\n"
                      + OWNER_NOTE, len(body), fp)

    @staticmethod
    def _narrow(found: Findings, picked: _Picked, view: _View, prev: Round | None, round_no: int) -> Findings:
        """止める指摘を回に合わせて絞る: 引いた字が本文に無い物・2 回目から読み手が言い切らなかった物・CARRY_ONLY_ROUND 回目から
        前の回から残っていない物は、止めずに疑問へ下げる。"""
        text = picked.text
        seen = "%s\n%s" % (text, view.screen or "")
        found = demote(found, lambda item: item.cause == "ask" or quoted_in(item, seen), MISQUOTED_NOTE)
        if round_no >= 2:
            found = demote(found, lambda item: item.sure, UNSURE_NOTE)
        if prev and round_no >= CARRY_ONLY_ROUND:
            found = carried_only(found, prev, text != prev.body)
        return found

    def _pass(self, found: Findings, picked: _Picked, view: _View, round_no: int) -> NoReturn:
        """止める種類(詰まりとなぞり)が無い投稿を通す。残った指摘はモデルへの知らせに添える。"""
        questions, fills, redundant = (finding_lines(found, kind) for kind in ("question", "guess", "redundant"))
        self.record("allow\t%d\t%s" % (len(picked.body), view.mode))
        drop_round(self.sid, self.target)
        # 通した本文は、ローカルの文書の読み(ターンの終わりの docs-check)が同じ中身を読み直さないよう覚える。本文ファイル
        # (結果報告・--body-file)を送った後に読み直すと、届いた物に直せない指摘を出す(タスク 5bb988)。gh の本文を覚えるのは
        # docs-check と同じ文脈ゼロで全体を読んで通したときだけ(画面を添えた読みと、前の回から残った物だけで止める
        # 回は緩い)。結果報告は、持ち主への問いだけを読んだときも覚える(AI の会話どうしの文で、送った後は直せない)
        if view.mode == "cold" and round_no < CARRY_ONLY_ROUND and not picked.owner_only:
            _remember(sent_digests(picked.body))
        picked.sent()
        parts: tuple[Section, ...] = (
            ("coldreader が推測で埋めた箇所——意図と違うなら投稿を編集して直すこと:", fills),
            ("画面に有るものを本文で説明している箇所(削ってよい。投稿を編集して短くできる):", redundant),
            ("投稿は通したが、coldreader(初見の読み手)に残った疑問(必要なら本文に反映して編集してよい):", questions),
        )
        listed, dropped = clip_sections(parts)
        extra = "\n".join(filter(None, (
            SCOPE_NOTE,
            self.skip_note,
            view.screen_note,
            model_notices(),
            listed,
            spill(self.sid, "外部投稿ゲート(%s)が通した投稿に残った指摘の全文。" % self.target,
                  clip_sections(parts, float("inf"))[0], dropped),
        )))
        passed("coldreader の検査を通過(詰まりゼロ)\n" + extra if extra else "coldreader の検査を通過(詰まりゼロ)")

    def _stop_on_findings(self, found: Findings, picked: _Picked, view: _View, prev: Round | None, round_no: int) -> NoReturn:
        """詰まり・なぞりの在る投稿を止める。理由は、見出し・指摘(長ければ全文をファイルへ)・直し方の順。"""
        blocking, questions, fills, redundant, traced = (
            finding_lines(found, kind) for kind in ("stuck", "question", "guess", "redundant", "echo"))
        # 見出しで分ける。混ぜて並べると、直さなくてよい補完・疑問が過半を占めたまま
        # 「以下を直せ」と読め、直す量を過大に見せて逃げ道を引く方向に働く(実測で 8.9 行中 4.7 行)。
        # 長ければ項目の切れ目で切り、全文は findings のファイルに書いて指す(clip_sections・spill)
        parts: tuple[Section, ...] = (
            ("投稿を止めている詰まり(直せば通る):", blocking),
            ("投稿を止めている、相手の言い回しを地の文に写した箇所(自分の言葉に直せば通る。説明を足すのではない):", traced),
            ("止めてはいないが coldreader が推測で埋めた箇所(意図と違うなら直す):", fills),
            ("画面に有るものを本文で説明している箇所(削ってよい):", redundant),
            ("残った疑問(反映するかは判断してよい):", questions),
        )
        detail, dropped = clip_sections(parts)
        detail = "\n\n".join(filter(None, (detail, spill(self.sid, "外部投稿ゲート(%s)が止めた投稿の指摘の全文。" % self.target,
                                                           clip_sections(parts, float("inf"))[0], dropped))))
        save_round(self.sid, self.target, picked.fp, Round(round_no, picked.text, found))
        self.stop("finding\t%d\t%s" % (len(picked.body), view.mode),
                  _findings_head(view, round_no, prev is not None) + "\n\n" + detail
                  + "\n\n" + _howto(view, prev is not None) + "詳細は skill『coldread』。\n" + SCOPE_NOTE
                  + ("\n" + view.screen_note if view.screen_note else ""),
                  len(picked.body), picked.fp, round_no)
