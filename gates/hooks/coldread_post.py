"""coldread-gate.py の部品: 投稿のゲートの本体(main)。読み手を飛ばす印・回ごとの記録・止めるか通すかの決め方。"""
import hashlib
import json
import os
import re
import sys
import time

from coldread_common import _lost, DENY_LOG, DENY_STREAK_WINDOW, MAX_LEN, MISS_LOG, SKIP_LOG, STATE_DIR, STUCK_LOG
from coldread_lex import SEND_WORD_RE
from coldread_normalize import prepare
from coldread_shell import simple_commands, tokenize
from coldread_dispatch import owner_view, sent_digests
from coldread_classify import DISPATCH_SUB
from coldread_heads import command_start, FIND_OPEN_WHY
from coldread_screen import new_item_screen, NEW_ITEM_SUBS, replaces_body, screen_for
from coldread_body import Analysis, analyze
from coldread_bodyenv import SHARED_ENV
from coldread_log import deny_streak, GATE_VERSION, log_line, same_post
from coldread_verdict import (
    allow, carried_only, CARRY_ONLY_ROUND, clip_sections, COLD_KINDS, demote, deny, finding_lines, followup_prompt,
    KINDS, MISQUOTED_NOTE, model_notices, NEW_SCREEN_ITEMS, passed, quoted_in, reader_prompt, reader_schema,
    ReaderAuth, ReaderShape, SCREEN_ITEMS, sort_findings, STOP_KINDS, UNSURE_NOTE,
)
from coldread_reader import READER_SOURCE, reader_source, run_reader
from coldread_doc_state import _remember, _write_findings, DOC_FINDINGS
from coldread_doc_record import docs_snapshot


def spill(session, title, full, dropped):
    """clip_sections で落とした分の在り処の 1 行。全文 full を findings のファイルに書き、その場所を指す。書けなければ、
    書けなかった訳を言う。落とした物が無ければ空文字。"""
    if not dropped:
        return ""
    try:
        return "ほか %d 件は省いた。全文は %s 。" % (dropped, _write_findings(session, title + "\n\n" + full))
    except Exception as exc:   # OSError に狭めない。ここで落ちると止める投稿がフックの例外で通る
        _lost("省いた指摘の全文を書けない(%s)" % DOC_FINDINGS, exc)
        return "ほか %d 件は省いた(全文をファイルに書けなかった: %s)。" % (dropped, type(exc).__name__)


SKIP_TOKEN = "COLDREAD_SKIP=1"
# 生の文字列の先頭に置かれた逃げ道。解析できないコマンドでも読めるので先に見る。
SKIP_PREFIX_RE = re.compile(r"\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*" + SKIP_TOKEN + r"(?=\s|$)")


def wants_skip(command, prepared=None):
    """逃げ道(COLDREAD_SKIP=1)が書き手の前置として置かれているか。本文に文字列が入っているだけでは数えない。

    **逃げ道はもう効かない**(持ち主の判断 2026-10-16: エージェントに使わせない)。これは、書いた事実を
    記録に残し、止めた理由に「効かない」と添えるためだけに読む。前は逃げ道が 22 回、本文ファイルの書き直しを
    避けて未検査のまま出す口になっていた。持ち主が自分で出すときは、Claude Code の ! か自分の端末で打つ。
    """
    if SKIP_PREFIX_RE.match(command):
        return True
    tokens = tokenize((prepared or prepare(command))[0], words=False)   # 置換の中の前置も見る
    if tokens is None:
        return False
    # 読み飛ばす範囲は gh_calls と同じ command_start(予約語は simple_commands が先に落とす)。
    # 前置が途切れたら、そこから先は引数か本文
    return any(SKIP_TOKEN in cmd[:command_start(cmd)] for cmd in simple_commands(tokens))


# 止めたときに書き手が取れる手。逃げ道を案内しない——自分で検査を外せる口は、往復を避けて未検査のまま出す口になった
OWNER_NOTE = (
    "直せない・検査できないと判断したら、書き直しを重ねず、本文の場所と止めた理由を持ち主に渡して止まる"
    "(出すかどうかは持ち主が決め、出すなら持ち主が Claude Code の ! か自分の端末で打つ)。"
)
SKIP_REFUSED_NOTE = "COLDREAD_SKIP=1 はもう効かない(付けても検査は外れない)。"
# 通過・差し戻しのどちらでも保証範囲を言う。無言で通すと、摩擦を越えた事実が
# 「審査に合格した」と読まれ、権限・名義の検査の代わりにされる(実例あり)。
SCOPE_NOTE = (
    "この検査が見るのは通じやすさのみ——出してよい投稿か・名義・宛先は検査していない"
    "(宛先の許可制は同梱の destgate)。"
)

# 往復の上限は置かず、持ち主に通させもしない(持ち主 2026-10-17「上限はいらないわ」「人からパスを売ってもらう運用はやめて」)。
# ゲートが自分で収まる: 2 回目の読み手は前の回の指摘と直しを見て、解けていない物と直しが持ち込んだ物だけで止め(FOLLOWUP_OPEN)、
# CARRY_ONLY_ROUND 回目からは前の回から残った物だけで止める(FOLLOWUP_CARRY・carried_only)。止める物は回を追って減る。
# 持ち主の決め「ある程度出たと判断したら進む形にしよう」(2026-10-17)。前は持ち主が「coldread-pass <番号>」を打って通す口を
# 置いたが、持ち主が会話で「通していい」と言っても機械が受け取れず、書き手が止まった(works-factory の PR #677、5 回)。
# 同じ投稿がこの回数続けて止まったら、収まらない合図として stuck.log に残す(ゲートの側を直す材料)。3 にしたのは、denies.log
# (2026-09〜10 の 4 profile)の連続の分布から: 1 回止まった後の次で通ったのは 301 本中 178 本、2 回止まった後の次で
# 通ったのは 94 本中 49 本、3 回止まった後の次で通ったのは 33 本中 2 本だった(前の回を知らない読み手のときの数)。
STUCK_MARK = 3
# 同じ投稿が続けて止まり、次の回が CARRY_ONLY_ROUND 回目以降になるときに deny 理由の先頭に添える知らせ。
# 埋めるのは 続けて止まった数・本文の字数の書き直し(無ければ空)・CARRY_ONLY_ROUND。tests/run.sh の
# 「続けて止まった知らせは、この先は前の回から残った物だけで止まると言う」が】より後ろを引いて照合する
STREAK_CARRY_NOTE = ("【同じ投稿が %d 回続けて止まった%s】%d 回目の検査からは、前の回から残った詰まり・なぞりだけが投稿を止め、"
                     "止める数は直すたびに減る(新しく気づいた物は止めずに疑問として返る)。挙がった所だけを直して打ち直す。")
FP_SIZE = 16       # 本文の指紋(MinHash)の数。log に本文を写さずに「同じ投稿の書き直しか」を比べるため
_FP_SALTS = [int(hashlib.sha256(b"coldread-fp-%d" % i).hexdigest()[:16], 16) for i in range(FP_SIZE)]
_MASK64 = (1 << 64) - 1


def fingerprint(text):
    """本文の指紋(5 字の断片の MinHash を 16 個、16 進 64 字)。本文を復元できない形で、書き直しの近さだけを比べる。"""
    t = re.sub(r"\s+", " ", text.strip())
    shingles = {t[i:i + 5] for i in range(max(1, len(t) - 4))}
    hs = [int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big") for s in shingles]
    mins = (min((((h ^ salt) * 0x9E3779B97F4A7C15) & _MASK64) for h in hs) >> 48 for salt in _FP_SALTS)
    return "".join("%04x" % m for m in mins)


# 書き直しの回の記録。前の回の本文と指摘を、書き手(session)と投稿先の組ごとに 1 つ持つ(2 回目からの読み手に渡すため)。
# 本文を持つので log には書かず、組ごとの小さなファイルにして、通ったら消し、DENY_STREAK_WINDOW を過ぎた物は書くときに消す。
ROUND_DIR = os.path.join(STATE_DIR, "rounds")
# 前の回の記録を引き継ぐ本文の近さ(指紋 16 個中の一致数。推定の Jaccard ≥ 0.5)。続けて止まった数(FP_SAME)より厳しくする——
# 引き継ぐと書き換えていない所の新しい気づきで止めなくなるので、同じ宛先への別の投稿(見出しだけ共通の PR の型など)を
# 書き直しと取り違えると、別の投稿の検査が甘くなる。半分を超えて書き換えた本文は、1 回目として全体を読む
ROUND_SAME = 8


def _pair_key(session, target):
    return hashlib.sha256(("%s\0%s" % (session, target)).encode("utf-8")).hexdigest()


def _round_path(session, target):
    return os.path.join(ROUND_DIR, _pair_key(session, target)[:32] + ".json")


def load_round(session, target, fp):
    """同じ投稿の前の回の記録({round, body, found, fp, t, v})。無い・古い・別の版の・本文が似ていない(別の投稿)なら None。"""
    try:
        with open(_round_path(session, target), encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        return None
    if not (isinstance(prev, dict) and isinstance(prev.get("t"), (int, float)) and isinstance(prev.get("body"), str)
            and isinstance(prev.get("found"), dict) and isinstance(prev.get("round"), int)):
        return None   # 壊れた記録は無いものとして、1 回目の読み方に戻る
    if (time.time() - prev["t"] > DENY_STREAK_WINDOW or prev.get("v") != GATE_VERSION
            or not same_post(fp, prev.get("fp"), ROUND_SAME)):
        return None   # 別の版の回は続けて止まった数にも足さない(deny_streak)ので、ここでも 1 回目から読み直す
    return prev


def save_round(session, target, fp, body, found, round_no):
    try:
        os.makedirs(ROUND_DIR, exist_ok=True)
        now = time.time()
        for name in os.listdir(ROUND_DIR):
            path = os.path.join(ROUND_DIR, name)
            try:
                if now - os.path.getmtime(path) > DENY_STREAK_WINDOW:
                    os.remove(path)
            except OSError:
                pass   # 消せない古い記録が 1 つ在っても、この回の記録は書く
        fd = os.open(_round_path(session, target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # 本文を持つので本人だけが読める
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"round": round_no, "t": now, "v": GATE_VERSION, "fp": fp, "body": body, "found": found}, f,
                      ensure_ascii=False)
    except OSError as exc:
        _lost("回の記録を書けない", exc)   # 記録できなくても検査は続く(次の回が 1 回目の読み方に戻るだけ)


def drop_round(session, target):
    try:
        os.remove(_round_path(session, target))
    except FileNotFoundError:
        pass   # 回の記録の無い(1 回目で通った)投稿
    except OSError as exc:
        _lost("回の記録を消せない", exc)


def main() -> None:
    """投稿のゲートの口(PreToolUse/Bash)。1 回の検査は _Post が段ごとに進める。止めるか通すかを決めた段で、allow・deny・passed が
    プロセスを終える(sys.exit)。"""
    payload, command = _read_payload()
    _Post(payload, command).run()


def _read_payload():
    """フックの入力(JSON)と、その Bash のコマンド。読めなければ止める。"""
    try:
        payload = json.load(sys.stdin)
        command = payload.get("tool_input", {}).get("command", "") or ""
        if not isinstance(command, str):
            raise ValueError("tool_input.command が文字列でない")
    except Exception as exc:
        # **読めない入力を通さない**(決まり 4: ゲートは入力を読めなかったら通さない側に倒す)。前は allow していた
        log_line(DENY_LOG, "payload-unreadable\t%s" % str(exc)[:150])
        deny("外部投稿ゲート: フックの入力(JSON)を読めないので、コマンドが外へ書き込むかを検査できない: %s\n"
             "検査できないものは通さない。Claude Code の版を上げたばかりなら、gates の版も上げる。\n%s" % (str(exc)[:150], OWNER_NOTE))
    return payload, command


class _Post:
    """1 本の Bash のコマンドの投稿の検査。段の順は run に在る。記録の各行には書き手(session)・版・投稿先を残す。"""

    def __init__(self, payload, command):
        self.payload, self.command = payload, command
        # log の各行に書き手(session)・版・投稿先を残す。連続 deny は session ごとに数える
        self.sid = str(payload.get("session_id") or "")[:8]
        self.cwd = payload.get("cwd") or None
        self.target = "-"  # 投稿先が分かった時点で付け替える(record は呼んだ時の値を読む)
        self.skip_note = ""

    def run(self):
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
        if not any(found[kind] for kind in STOP_KINDS):
            self._pass(found, picked, view, round_no)
        self._stop_on_findings(found, picked, view, prev, round_no)

    def record(self, text, extra=""):
        log_line(DENY_LOG, "%s\tsid=%s\tv=%s\tto=%s%s" % (text, self.sid, GATE_VERSION, self.target, extra))

    def stop(self, kind, message, length=None, fp=None, round_no=None):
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

    def _stuck_head(self, n, lens, kinds, inspected, round_no):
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

    def _snapshot_docs(self):
        # 手元の文書のゲート: Bash が書いた文書を後で拾うために、走る前の文書の状態を控える(投稿の判定とは独立。
        # 失敗しても投稿のゲートを落とさない。控えが無ければ、後で書き込み先の読みだけで拾う)
        try:
            docs_snapshot(self.payload)
        except Exception as exc:
            _lost("走る前の文書の控えを取れない", exc)

    def _pass_without_post(self):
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

    def _analyze(self):
        """長さの上限・逃げ道の印を見てから、コマンドを解析する(Analysis)。解析できなければ止める。"""
        command = self.command
        # 長さの上限は prepare(盾置換の正規表現は長さの 2 乗まで掛かりうる)より前に見る。後に見ると、長いコマンドの
        # 前処理だけでフックが時間切れになり、時間切れの PreToolUse は止めずに通る。上限の内側では 1 回だけ prepare を回し、
        # 逃げ道の読みと解析で同じ結果を使う
        if SKIP_PREFIX_RE.match(command) and len(command) > MAX_LEN:
            log_line(SKIP_LOG, "refused\t" + command[:200].replace("\n", " "))
            self.skip_note = SKIP_REFUSED_NOTE

        # 解析の失敗は例外の形でも起こりうる(壊れた JSON の再帰・想定外の入力)。
        # 「引用が閉じない」を deny にしているのに例外だけ素通りでは、検査を避ける口になる。
        # 捕まえるのは Exception 全体で、ValueError に狭めるな——狭めた瞬間に、それ以外の例外は
        # フックのクラッシュ(=PreToolUse は続行)になって無検査で通る。
        if len(command) > MAX_LEN:
            self.stop("maxlen",
                      "外部投稿ゲート: このコマンドは長すぎて解析しない(%d 文字 > 上限 %d)。\n" % (len(command), MAX_LEN)
                      + "本文を短くして再実行すること"
                      "(上限を変えるにはフックを起動する側の環境変数 COLDREAD_MAX_LEN を設定する——"
                      "コマンド先頭に書いてもフック自身には届かない)。\n" + OWNER_NOTE)

        try:
            prepared = prepare(command)
        except Exception:
            prepared = None   # 解析(analyze)が同じ例外で落ち、下で解析できないとして止める
        try:
            skip = wants_skip(command, prepared) if prepared else SKIP_PREFIX_RE.match(command)
        except Exception:
            skip = None   # 飛ばしの印は断るだけなので、読めなくても下の検査へ進む(ここで落ちるとフックが倒れ、無検査で通る)
        if skip:
            log_line(SKIP_LOG, "refused\t" + command[:200].replace("\n", " "))
            self.skip_note = SKIP_REFUSED_NOTE

        try:
            analysis = analyze(command, self.cwd, prepared)
        except Exception as exc:
            analysis = Analysis(False)
            parse_error = str(exc)[:150]
        else:
            parse_error = analysis.why or "引用が閉じていない等"
        if not analysis.parsed:
            self.stop("parse-fail",
                      "外部投稿ゲート: このコマンドは解析できない(%s)。" % parse_error
                      + "gh か works-dispatch の dispatch.py を含むため、送るかどうか確かめられないものは通せない。\n"
                      + ("find の -exec を \\; か {} + で、式の括弧を \\) で閉じて再実行すること。\n" if analysis.why == FIND_OPEN_WHY
                         else "引用を直して再実行すること。\n") + OWNER_NOTE)
        return analysis

    def _stop_unreadable_body(self, analysis):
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
                   if any(blk and sub and sub[0] == DISPATCH_SUB for sub, _, _, blk, _ in analysis.calls) else
                   ("本文はヒアドキュメント(<<'EOF' ... EOF)・本文旗(--body / --notes 等)・本文ファイル(--body-file "
                    "<絶対パス> 等。同じコマンドの中で書き換えない)のどれかで渡して再実行すること。\n"))
            self.stop("blocked\twhy=%s" % "・".join(sorted(set(analysis.blocked))),
                      "外部投稿ゲート: この投稿は本文を取り出せない形をしている(%s)。検査できないものは通せない。\n"
                      % "・".join(sorted(set(analysis.blocked))) + how + OWNER_NOTE)

    def _screen(self, analysis, picked, dest):
        """読み手に渡す画面(_View)。投稿先がスレッドなら、読み手が画面で既に見ているものを取って渡す。取れなければ
        文脈ゼロに倒す——検査は走らせ、画面に有るものへの詰まりは無視してよいと書き手に伝える。"""
        body = picked.body
        screen, screen_error, screen_note = None, None, ""
        if picked.owner_only:
            screen_note = ("読んだのは結果報告のうち、担当者が持ち主(owner:choose・owner:confirm)の未解決の質問だけ。持ち主は会話の文脈を"
                           "持たずに読むので、直すのはその疑問の文(要約のほかの所は AI の会話が読むので見ていない)。")
        sub, sub_args, sub_cwd = analysis.call_of(body)
        noun = NEW_ITEM_SUBS.get(sub) if dest is None else None
        if dest is not None:
            # 画面は gh が走る場所で引く(前の `cd 別のリポジトリ &&` を読んだ所)。その場所が前の cd・-C で読めず、
            # 宛先の repo も書いていなければ、どのリポジトリのスレッドか分からないので引かない(フックの場所で引くと、
            # 別のリポジトリの同じ番号のスレッドを画面として渡してしまう)
            place = analysis.run_place(body, self.cwd)
            try:
                if place is None and dest[1] is None:
                    raise RuntimeError("gh が走る場所が前の cd で決まらず、どのリポジトリのスレッドか分からない")
                screen = screen_for(dest, place or "", body, replaces_body(sub))
            except Exception as exc:
                screen_error = str(exc)[:120]
            if screen is None:
                screen_note = (
                    "投稿先はスレッドだが、画面の中身(題・元の指摘・これまでの返信)を gh で取れなかった(%s)ので"
                    "文脈ゼロで読んだ。画面に有るもの(PR/issue 番号・相手の名前・元の指摘)への詰まりは無視してよい。"
                    % screen_error)
        elif noun:
            # 新しい PR/issue。画面を組む途中の失敗でゲートを落とさない(落ちると無検査で通る)
            try:
                screen, missed = new_item_screen(sub, sub_args, sub_cwd, body)
            except Exception as exc:
                missed = ["画面の全部(%s)" % str(exc)[:80]]
            if missed:
                screen_note = (
                    "新しい %s の画面に出るもののうち、%s を gh で取れなかったので読み手に渡していない。"
                    "それへの詰まりは無視してよい。" % (noun, "・".join(missed)))
        mode = ("new" if noun else "screen") if screen else "cold"
        return _View(screen, screen_note, noun, mode)

    def _prompt(self, view, picked):
        """読み手への依頼文と、前の回の記録・この回の番号。同じ投稿の書き直しなら、前の回の指摘と直しを読み手に渡す(FOLLOWUP_NOTE)。
        記録の読みで例外が出てもゲートを落とさない(落ちると無検査で通る)。1 回目の読み方に戻す。"""
        prompt = reader_prompt(view.screen, view.noun)
        try:
            prev = load_round(self.sid, self.target, picked.fp)
            if prev:
                prompt = followup_prompt(prompt, prev, picked.text)
        except Exception:
            prev = None
        round_no = prev["round"] + 1 if prev else 1
        return prompt, prev, round_no

    def _read(self, prompt, picked, view):
        """読み手を走らせ、指摘を種類ごとに並べて返す。読めなかったら止める。"""
        body, fp = picked.body, picked.fp
        kinds = tuple(KINDS) if view.mode == "screen" else COLD_KINDS
        READER_SOURCE.update(reader_source(self.payload))
        try:
            found = sort_findings(run_reader(prompt + picked.text, reader_schema(kinds)), kinds)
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
        return found

    @staticmethod
    def _narrow(found, picked, view, prev, round_no):
        """止める指摘を回に合わせて絞る: 引いた字が本文に無い物・2 回目から読み手が言い切らなかった物・CARRY_ONLY_ROUND 回目から
        前の回から残っていない物は、止めずに疑問へ下げる。"""
        text = picked.text
        seen = "%s\n%s" % (text, view.screen or "")
        found = demote(found, lambda item: item["cause"] == "ask" or quoted_in(item, seen), MISQUOTED_NOTE)
        if round_no >= 2:
            found = demote(found, lambda item: item["sure"], UNSURE_NOTE)
        if round_no >= CARRY_ONLY_ROUND:
            found = carried_only(found, prev, text != prev.get("body"))
        return found

    def _pass(self, found, picked, view, round_no):
        """止める種類(詰まりとなぞり)が無い投稿を通す。残った指摘はモデルへの知らせに添える。"""
        blocking, questions, fills, redundant, traced = (
            finding_lines(found, kind) for kind in ("stuck", "question", "guess", "redundant", "echo"))
        self.record("allow\t%d\t%s" % (len(picked.body), view.mode))
        drop_round(self.sid, self.target)
        # 通した本文は、手元の文書の読み(ターンの終わりの docs-check)が同じ中身を読み直さないよう覚える。本文ファイル
        # (結果報告・--body-file)を送った後に読み直すと、届いた物に直せない指摘を出す(タスク 5bb988)。gh の本文を覚えるのは
        # docs-check と同じ文脈ゼロで全体を読んで通したときだけ(画面を添えた読みと、前の回から残った物だけで止める
        # 回は緩い)。結果報告は、持ち主への問いだけを読んだときも覚える(AI の会話どうしの文で、送った後は直せない)
        if view.mode == "cold" and round_no < CARRY_ONLY_ROUND and not picked.owner_only:
            _remember(sent_digests(picked.body))
        picked.sent()
        parts = (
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

    def _stop_on_findings(self, found, picked, view, prev, round_no):
        """詰まり・なぞりの在る投稿を止める。理由は、見出し・指摘(長ければ全文をファイルへ)・直し方の順。"""
        blocking, questions, fills, redundant, traced = (
            finding_lines(found, kind) for kind in ("stuck", "question", "guess", "redundant", "echo"))
        # 見出しで分ける。混ぜて並べると、直さなくてよい補完・疑問が過半を占めたまま
        # 「以下を直せ」と読め、直す量を過大に見せて逃げ道を引く方向に働く(実測で 8.9 行中 4.7 行)。
        # 長ければ項目の切れ目で切り、全文は findings のファイルに書いて指す(clip_sections・spill)
        parts = (
            ("投稿を止めている詰まり(直せば通る):", blocking),
            ("投稿を止めている、相手の言い回しを地の文に写した箇所(自分の言葉に直せば通る。説明を足すのではない):", traced),
            ("止めてはいないが coldreader が推測で埋めた箇所(意図と違うなら直す):", fills),
            ("画面に有るものを本文で説明している箇所(削ってよい):", redundant),
            ("残った疑問(反映するかは判断してよい):", questions),
        )
        detail, dropped = clip_sections(parts)
        detail = "\n\n".join(filter(None, (detail, spill(self.sid, "外部投稿ゲート(%s)が止めた投稿の指摘の全文。" % self.target,
                                                           clip_sections(parts, float("inf"))[0], dropped))))
        save_round(self.sid, self.target, picked.fp, picked.text, found, round_no)
        self.stop("finding\t%d\t%s" % (len(picked.body), view.mode),
                  _findings_head(view, round_no, prev) + "\n\n" + detail
                  + "\n\n" + _howto(view, prev) + "詳細は skill『coldread』。\n" + SCOPE_NOTE
                  + ("\n" + view.screen_note if view.screen_note else ""),
                  len(picked.body), picked.fp, round_no)


class _Picked:
    """読み手に読ませる本文の選び。結果報告(peers)は AI の会話どうしの文なので、持ち主に向けた問いだけを長さにかかわらず
    文脈ゼロで読む(owner_view)。送った要約は、読み手を走らせたかにかかわらず通すときに覚える(sent。送った後に直せない指摘を
    出さない。タスク 5bb988)。"""

    def __init__(self, analysis):
        self.analysis = analysis
        self.peers = [b for b in analysis.candidates if self._peer(b)]
        self.owner_text = "".join(owner_view(b) for b in self.peers)
        self.bodies = [b for b in analysis.candidates if not self._peer(b) and len(b.strip()) >= 200]
        self.owner_only = self.body = self.text = self.fp = None

    def _peer(self, b):
        return all((sub or ())[:1] == (DISPATCH_SUB,) for sub, _, cands, _, _ in self.analysis.calls if b in cands)

    def sent(self):
        _remember([d for b in self.peers for d in sent_digests(b)])

    def stop_or_pass(self, post):
        """読む本文が無ければ通し、外に出す本文と持ち主への問いが同居すれば止める。どちらでもなければ、読む本文を決める。"""
        bodies, owner_text, peers = self.bodies, self.owner_text, self.peers
        if bodies and owner_text:
            # 読み手は 1 回に 1 つの読み方(画面か文脈ゼロ)で読むので、外に出す本文と持ち主への問いを 1 回にまとめない
            post.stop("mixed",
                      "外部投稿ゲート: gh の投稿と、持ち主への問いを持つ結果報告(--deliver)が同じコマンドに在る。"
                      "別々のコマンドに分けて再実行すること(それぞれを読む)。\n" + OWNER_NOTE)
        if not bodies and not owner_text:
            if peers:
                post.record("allow\t%d\tpeer" % max(map(len, peers)))
            self.sent()
            allow()
        # 複数の本文が同居するときは最長を代表として読ませる(全部読ませると読み役の回数と
        # 待ち時間が本文の数だけ増える)。取りこぼしの受容は gates/README.md「Reach of the net (honest limits)」
        self.owner_only = not bodies
        self.body = max([b for b in peers if owner_view(b)] if self.owner_only else bodies, key=len)
        self.text = owner_text if self.owner_only else self.body   # 読み手に渡す字
        self.fp = fingerprint(self.text)

    def target_and_dest(self):
        """(投稿先の記録の名前, 画面を引く宛先)。投稿先の解釈で例外が出てもゲートを落とさない(落ちるとフックのクラッシュ=
        無検査で通る)。解釈できないときは文脈ゼロ側(厳しい側)へ倒れる。"""
        try:
            target, dest = self.analysis.target_of(self.body)
        except Exception:
            target, dest = "-", None
        return target, dest


class _View:
    """読み手に渡す画面。screen は画面の字(無ければ None)、screen_note は書き手への添え書き、noun は新しい PR・issue の名、
    mode は読み方(screen=スレッドの画面・new=新しい PR・issue の画面・cold=文脈ゼロ)。"""

    def __init__(self, screen, screen_note, noun, mode):
        self.screen, self.screen_note, self.noun, self.mode = screen, screen_note, noun, mode


def _findings_head(view, round_no, prev):
    """止めた理由の見出し: 誰が読んだか(読み方)と、何回目の検査で何を見て止めたか。"""
    role = {"screen": "この返信を受け取る相手として、スレッドの画面と本文を読んだ別プロセスの読み手",
            "new": "この %s を初めて開く人として、GitHub が本文の周りに出すものと本文を読んだ別プロセスの読み手" % view.noun,
            }.get(view.mode, "文脈ゼロの別プロセスの読み手")
    return (
        "外部投稿ゲート: coldreader(%s)がこの本文で詰まった(%s)。詰まりを直してから同じ形で再実行すること"
        "(再実行時は新しい coldreader が、この回の指摘と直した差分を渡されて読み、回を追って止める物を絞る):"
        % (role, "%d 回目の検査。前の回から残った詰まり・なぞりだけで止めた(止める数は直すたびに減る)" % round_no
                 if round_no >= CARRY_ONLY_ROUND else
                 "%d 回目の検査。前の回の指摘が解けたかと、直しが持ち込んだ物だけを見て、読み手が解けないと言い切った物で止めた"
                 % round_no if prev
                 else "1 回目の検査。本文の全体を読んだ")
    )


def _howto(view, prev):
    """止めた理由に添える直し方。読み方で変える。画面モードで「同型を掃討」と言うと、画面に有るものの説明を
    本文全体に足す向きに働く(PR 1583 で実測: 宛先本人に本人の名前の説明が付いた)。"""
    if view.mode == "screen":
        howto = (
            "直し方: 足すより削る。読み手は " + SCREEN_ITEMS + " を画面で見ているので、それらを本文で"
            "説明しない(説明は「冗長」として返る)。詰まりは画面と本文を合わせても解けないものだけなので、"
            "その語の初出 1 か所に中身を添える。相手の語は指してよいが、相手の語で書かない(相手の言い回しを"
            "地の文に写した箇所は、画面に同じ語が有っても「なぞり」として止まる。直し方は自分の言葉に置き換える)。")
    else:
        howto = (("" if prev else "直し方: 指摘の類型を言語化してから、同型を本文全体で掃討する(指摘された 1 箇所だけ直さない)。")
                 + ("読み手は " + NEW_SCREEN_ITEMS.get(view.noun, "") + " を画面で見ているので、それらを本文で説明し直さなくてよい。"
                    if view.mode == "new" else ""))
    # 2 回目からは、次の回の読み手が見る所(前の指摘と直した所)に直しを絞らせる。掃討で直していない所まで書き換えると、
    # 書き換えた所がみな次の回に読まれる
    if prev:
        howto = ("直し方: 挙がった所だけを直す(次の回の読み手は、この回の指摘が解けたかと、直した所だけを見る。"
                 "直していない所で新しく気づいた物では止めない)。") + howto
    return howto
