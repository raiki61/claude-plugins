"""投稿の初見読みのゲートの、書き直しの回。同じ会話の同じ投稿が続けて止まったときに、前の回から何を引き継ぎ、何で止め、何を知らせるか。

- 2 回目の読み手には、前の回の指摘と直した差分を渡す。毎回まっさらな読み手は前の回を知らず、逆の注文を出し、前の読み手が言わなかった
  端の所を拾い続けた（2026-10-17 の works-factory で 5 本が 3 回止まった）
- 3 回目からは、前の回から残った詰まり・なぞりだけで止める（持ち主 2026-10-17「ある程度出たと判断したら進む形にしよう」）。往復の上限は
  置かない（同じ日の持ち主の決め）
"""
import json
import re
import pathlib
import subprocess
import types
from unittest import mock

import pytest
from gate_hook import CANNOT_START, CLEAN, DENIED, DENY, DOWN, PASS, PASSED, POST, STUCK, Desk, Reader, Shown, fill, says
from typed_fakes import swap

FIXED = POST.replace("«PAD»", "ZZFIXED\n«PAD»")        # POST の本文に 1 行足した書き直し
OTHER = "gh issue comment 1 --body '%s «PAD»'" % ("まったく別の話題の文章です。" * 30)   # 宛先が同じで、本文の似ていない別の投稿
UNREADABLE_POST = "gh issue comment 1 --body \"$BODY\" # «PAD»"   # 本文を取り出せない投稿

# 3 回目からは前の回から残った詰まりだけが止めるので、続けて止まる数を見る試験は、前の回の印（carried）の付いた詰まりを返す読み手を使う
CARRY = says("stuck+carried=F3 が何か本文で解決できない", "question=期限はいつか")
# 直した本文では止める数が前の回より 1 つ減るので、直しながら止まり続ける試験は 2 件返す
CARRY_TWO = says("stuck+carried=F3 が何か本文で解決できない", "stuck+carried=F4 が何か本文で解決できない")
NEW_ONLY = says("stuck/word=直しで足した ZZNEW が分からない")
CARRIED = says("stuck/word+carried=F3 が何かまだ解けていない")
UNSURE = says("stuck/flow+unsure=ZZUNSURE の言い回しが引っかかる")

STREAK = "回続けて止まった"


class Talk:
    """1 つの会話（session）"""

    def __init__(self, desk: Desk, session: str = "s1") -> None:
        self.desk, self.session = desk, session

    def post(self, reader: Reader | None, command: str = POST, times: int = 1) -> Shown:
        """command を times 回続けて打ち、最後の回にフックが出した物を返す"""
        for _ in range(times):
            shown = self.desk.post(fill(command), reader, session=self.session)
        return shown


@pytest.fixture
def talk(desk: Desk) -> Talk:
    return Talk(desk)


def stopped_without_streak(shown: Shown) -> bool:
    """止めていて、続けて止まった知らせは無い（知らせが無い事だけを見ると、何も出さずに通したときも緑になる）"""
    return shown.want == DENY and STREAK not in shown.text


# ---- 続けて止まった知らせ ----
def test_the_third_stop_tells_the_streak(talk: Talk) -> None:
    """同じ投稿が 3 回止まると、続けて止まったことと、この先の止まり方を知らせる(ちょうど 3 で発火)"""
    assert stopped_without_streak(talk.post(CARRY, times=2))
    assert "3 回続けて止まった" in talk.post(CARRY).text


def test_the_streak_is_logged_without_the_body(talk: Talk) -> None:
    """3 回続けて止まった投稿は stuck.log に宛先の種類と止めた理由の並びを残し、本文は写さない"""
    talk.post(CARRY, times=3)
    log = "\n".join(talk.desk.log("stuck.log"))
    assert "kind=issue" in log and "why=finding,finding,finding" in log and "x" * 100 not in log, log


def test_the_reader_still_reads_after_three_stops(talk: Talk) -> None:
    """3 回止まった後の書き直しも、読み役が読む(往復の上限は無い)"""
    talk.post(CARRY, times=3)
    assert CANNOT_START in talk.post(DOWN).text


def test_another_body_to_the_same_place_starts_over(talk: Talk) -> None:
    """宛先が同じでも、本文の似ていない別の投稿は続けて止まった数に入れない"""
    talk.post(CARRY, times=3)
    shown = talk.post(CARRY, OTHER)
    assert DENIED in shown.text and STREAK not in shown.text, shown


def test_stops_of_another_talk_are_not_counted(desk: Desk) -> None:
    """他セッションの deny 2 回の後でも、自分の 1 回目に連続の案内は出ない

    記録は設定の置き場ごとに 1 つなので、並行の会話の止まりを数えると、1 回目の書き手に「3 回連続」と出た（2026-09-07 に PR 1429 で実測）"""
    Talk(desk, "aaaa1111").post(CARRY, times=2)
    assert stopped_without_streak(Talk(desk, "bbbb2222").post(STUCK))


def test_a_pass_of_another_talk_does_not_cut_the_streak(desk: Desk) -> None:
    """他セッションの通過を挟んでも、自分の 3 回目で知らせる"""
    Talk(desk, "aaaa1111").post(CARRY, times=2)
    Talk(desk, "bbbb2222").post(CLEAN)
    assert "3 回続けて止まった" in Talk(desk, "aaaa1111").post(CARRY).text


def test_every_line_of_the_log_names_the_talk_the_version_and_the_place(desk: Desk) -> None:
    """log の各行に session・版・投稿先が残る(どの版のどのセッションがどこへ出したかを grep で引く)"""
    Talk(desk, "aaaa1111").post(CARRY)
    row = desk.log("denies.log")[-1]
    assert re.search(r"deny\tfinding\t[0-9]+\tcold\tsid=aaaa1111\tv=[^\t]+\tto=issue:cwd:1", row), row


def test_an_unread_body_is_not_a_rewrite(talk: Talk) -> None:
    """読めた回が 2 回続いた後の、本文を読めずに止めた回は、続けて止まった数に入れない

    前は本文ファイルを同じコマンドの中で書き換えて止まった回が「4 回続けて止まった」に数えられた（2026-10-17 の works-factory）"""
    talk.post(CARRY, times=2)
    assert stopped_without_streak(talk.post(None, UNREADABLE_POST))


def test_unread_stops_neither_cut_nor_add_to_the_streak(talk: Talk) -> None:
    """本文を読めずに止めた回・読み手が動かない回を挟んでも、読めた回の連続は切れず、足されもしない"""
    talk.post(CARRY, times=2)
    talk.post(None, UNREADABLE_POST)
    talk.post(DOWN)
    assert "【同じ投稿が 3 回続けて止まった" in talk.post(CARRY).text


def test_three_unread_stops_are_told_as_such(talk: Talk) -> None:
    """本文を読めずに止めた回だけが 3 回続けば、そのことを知らせる"""
    assert "3 回続けて、本文を読めずに止まった" in talk.post(None, UNREADABLE_POST, times=3).text


def test_the_streak_shows_how_the_body_grew(talk: Talk) -> None:
    """3 回続けて止まったとき、本文が増えていれば 1 回ごとの字数の数列を知らせに載せる"""
    talk.post(CARRY_TWO, times=2)
    assert " → " in talk.post(CARRY_TWO, POST.replace("«BODY»", "«BODY»\n«BODY»")).text


@pytest.fixture
def streak(talk: Talk) -> str:
    """3 回続けて止まったときの理由"""
    return talk.post(CARRY_TWO, times=3).text


def test_the_streak_tells_what_stops_from_now_on(streak: str, gate: types.ModuleType) -> None:
    """続けて止まった知らせは、この先は前の回から残った物だけで止まると言う"""
    # 続けて止まった数と字数の書き直しは回ごとに変わるので、】より後ろ（CARRY_ONLY_ROUND だけを埋める所）を引く
    assert gate.STREAK_CARRY_NOTE.split("】", 1)[1] % gate.CARRY_ONLY_ROUND in streak


def test_the_streak_comes_first(streak: str) -> None:
    """続けて止まった知らせは deny 理由の先頭に在る

    末尾に置いた案内は 36 回無視された"""
    assert streak.startswith("【") and STREAK in streak[:40], streak[:80]


def test_the_streak_does_not_ask_the_owner_for_a_pass(streak: str) -> None:
    """続けて止まった知らせは、持ち主に許しを打たせる道を案内しない

    持ち主 2026-10-17「人からパスを売ってもらう運用はやめて」"""
    assert "coldread-pass" not in streak


# ---- 前の回を引き継ぐ ----
def prompt_after(talk: Talk, *before: tuple[Reader, str], command: str = POST) -> str:
    """before の (読み手, コマンド) の回の後に command を打ったとき、読み手に届いた字"""
    for reader, posted in before:
        talk.post(reader, posted)
    return talk.post(CLEAN, command).prompts[-1]


def test_the_second_reader_gets_the_findings_and_the_diff(desk: Desk) -> None:
    """2 回目の読み手には、前の回の指摘が届く"""
    assert "F3" in prompt_after(Talk(desk), (STUCK, POST), command=FIXED)


def test_the_second_reader_gets_the_added_line(desk: Desk) -> None:
    """2 回目の読み手には、書き手が足した行が差分として届く"""
    assert "+ZZFIXED" in prompt_after(Talk(desk), (STUCK, POST), command=FIXED)


def test_the_second_stop_says_what_it_looked_at(talk: Talk) -> None:
    """2 回目の止めた理由は、前の回の指摘と直しだけを見た回だと言う"""
    assert "2 回目の検査" in talk.post(STUCK, times=2).text


def test_a_pass_forgets_the_round(talk: Talk) -> None:
    """通った後の投稿は 1 回目として読み、前の回の指摘を渡さない"""
    assert "F3" not in prompt_after(talk, (STUCK, POST), (CLEAN, POST))


def test_the_round_belongs_to_the_talk(desk: Desk) -> None:
    """前の回の指摘は書き手(session)ごとで、ほかの会話の分を渡さない"""
    Talk(desk, "one").post(STUCK)
    assert "F3" not in prompt_after(Talk(desk, "two"))


def test_a_rewritten_body_is_another_post(talk: Talk) -> None:
    """同じ宛先への別の本文には、前の回の指摘を渡さない

    半分を超えて違う本文に引き継ぐと、書き換えていない所で止めなくなり、別の投稿の検査が甘くなる"""
    assert "F3" not in prompt_after(talk, (STUCK, POST), command=OTHER)


def rounds(desk: Desk) -> list[pathlib.Path]:
    found = list((desk.config / "coldread-gate" / "rounds").glob("*.json"))
    assert found, "前の回の記録が無い"
    return found


def test_a_broken_round_is_no_round(talk: Talk) -> None:
    """壊れた前の回の記録は無いものとして、1 回目として読む

    落ちると無検査で通る"""
    talk.post(STUCK)
    for path in rounds(talk.desk):
        path.write_text("[]", encoding="utf-8")
    assert "F3" not in prompt_after(talk)


def age(desk: Desk) -> None:
    """今までの記録を、前の版のゲートが書いた物にする"""
    log = desk.config / "coldread-gate" / "denies.log"
    log.write_text(re.sub(r"\tv=[^\t]+", "\tv=0.0.0", log.read_text(encoding="utf-8")), encoding="utf-8")
    for path in rounds(desk):
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "v": "0.0.0"}), encoding="utf-8")


def test_stops_of_an_older_version_are_not_counted(talk: Talk) -> None:
    """前の版で止まった回は、今の版の続けて止まった数に入れない

    前は 0.22.3 で止まった回が 0.23.0 の回に足され、新しい版の 2 回目で「3 回続けて」と出た（2026-10-17 の works-factory）"""
    talk.post(STUCK, times=2)
    age(talk.desk)
    assert stopped_without_streak(talk.post(STUCK))


def test_a_round_of_an_older_version_is_not_carried(talk: Talk) -> None:
    """前の版の回の記録は引き継がず、1 回目として全体を読む"""
    talk.post(STUCK)
    age(talk.desk)
    assert "F3" not in prompt_after(talk)


# ---- 回ごとの、止める物の絞り ----
def test_the_second_round_stops_on_what_the_fix_brought(talk: Talk) -> None:
    """2 回目は、直しが新しく生んだ詰まりでも止める"""
    talk.post(STUCK)
    assert "詰まり: (語) 直しで足した ZZNEW" in talk.post(NEW_ONLY).text


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split("[、。\n]", text) if s.strip() and "%" not in s]


def test_the_third_reader_is_asked_for_carried_ones_only(talk: Talk, gate: types.ModuleType) -> None:
    """3 回目の読み手には、前の回から残った物だけを止めよと頼む"""
    # 頼みの字はゲートの定数から引く（言い回しを直しても、その回の頼みが届けば緑）。3 回目からの頼みにだけ在る一文を探す
    elsewhere = gate.FOLLOWUP_OPEN + gate.FOLLOWUP_NOTE + gate.COLD_PROMPT + gate.NEW_PROMPT + gate.SCREEN_PROMPT
    asked = [s for s in sentences(gate.FOLLOWUP_CARRY) if s not in elsewhere]
    assert asked and asked[0] in prompt_after(talk, (STUCK, POST), (STUCK, POST))


def test_the_second_reader_is_asked_to_mark_what_it_is_sure_of(talk: Talk, gate: types.ModuleType) -> None:
    """2 回目の読み手には、言い切れる物にだけ sure を付けよと頼む"""
    elsewhere = gate.COLD_PROMPT + gate.NEW_PROMPT + gate.SCREEN_PROMPT
    asked = [s for s in sentences(gate.FOLLOWUP_NOTE) if "sure" in s and "true" in s and s not in elsewhere]
    assert asked and asked[0] in prompt_after(talk, (UNSURE, POST))


# (試験の名前, その前に止まった回の数, 読み手, 通るはずか, 出るはずの字)
LAST_ROUND = [
    ("3 回目からは、前の回の印の無い詰まりでは止めない", 2, NEW_ONLY, True, PASSED),
    ("印の無い詰まりは、疑問として書き手に返す", 2, NEW_ONLY, True, "疑問: (止めない) 詰まり: (語) 直しで足した ZZNEW"),
    # 印は carried のフィールドで見る。新しい指摘が text に「前の回」と書いても止める側に残さない
    ("印が text に在るだけの詰まりでは止めない", 2, says("stuck/word=前の回の直しで足した ZZLOOSE が分からない"), True, PASSED),
    ("3 回目からも、前の回から残った詰まりでは止める", 2, CARRIED, False, "投稿を止めている詰まり"),
    # 2 回目からは、読み手が解けないと言い切った(sure)詰まりだけで止める
    # (gates/docs/coldread-stop-cost-2026-10-29.md の型 A。持ち主 2026-10-31 に採った)
    ("2 回目は、読み手が言い切っていない詰まりでは止めず、疑問として返す", 1, UNSURE, True,
     "疑問: (止めない。読み手が解けないと言い切っていない) 詰まり: (筋) ZZUNSURE"),
    ("1 回目は、言い切っていない詰まりでも止める", 0, UNSURE, False, "投稿を止めている詰まり"),
    # 読み手が詰まりの根拠に引いた字(quotes)が本文に無い指摘は、1 回目から止めない(型 D)
    ("読み手が引いた字が本文に無い詰まりでは止めず、疑問として返す", 0, says("stuck/word=ZZMISQUOTE が分からない::本文に無い言い換えの文"), True,
     "疑問: (止めない。読み手が引いた字が本文に無い) 詰まり: (語) ZZMISQUOTE"),
    ("引いた字が本文に在る詰まりでは止める(括弧と途中の「…」は外して比べる)", 0,
     says("stuck/word=ZZQUOTED が分からない::「これは検査対象の…本文です。」"), False, "投稿を止めている詰まり"),
    # 求めること・急ぐかの詰まり(cause の ask)は、文書の検査では止めず、投稿の前の検査では止める(型 B)
    ("投稿の前の検査は、求めること・急ぐかの詰まりで止める", 0,
     says("stuck/ask=ZZASK 何を求めているか言えない", "stuck/word=ZZWORD が分からない"), False, "詰まり: (求めること・急ぐか) ZZASK"),
    # 求めること・急ぐかの詰まりは本文に無い事への詰まりで写す字が無いので、引いた字が本文に無くても止める
    ("求めること・急ぐかの詰まりは、引いた字が本文に無くても止める", 0,
     says("stuck/ask=ZZASKQ 何を求めているか言えない::本文に無い言い換えの文"), False, "詰まり: (求めること・急ぐか) ZZASKQ"),
]


@pytest.mark.parametrize("before, reader, goes, text", [row[1:] for row in LAST_ROUND], ids=[row[0] for row in LAST_ROUND])
def test_what_stops_in_a_round(talk: Talk, before: int, reader: Reader, goes: bool, text: str) -> None:
    if before:
        talk.post(STUCK, times=before)
    shown = talk.post(reader)
    assert (shown.want == PASS, text in shown.text) == (goes, True), shown


def test_a_fix_lowers_the_number_that_stops(talk: Talk) -> None:
    """直した本文では、止める数が前の回の止めた数より減る(1 件なら 0 になって通る)"""
    talk.post(STUCK, times=2)
    assert PASSED in talk.post(CARRIED, FIXED).text


# ---- 文書の検査との違い ----
def test_a_document_does_not_stop_on_what_is_asked(gate: types.ModuleType) -> None:
    """文書の検査は、求めること・急ぐかの詰まりを止めない側(疑問)に移し、ほかの詰まりは止める"""
    answer = says("stuck/ask=ZZASK 何を求めているか言えない", "stuck/word=ZZWORD が分からない").out
    from coldread_reader import reader_envs   # ゲートが試験ごとに読み直す部品
    with swap(gate, reader_envs)(lambda env: ([({}, "none")], False)), \
         mock.patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, answer, b"")):
        read = gate.read_doc("本文")
    assert [item.text for item in read.stuck] == ["ZZWORD が分からない"]
    assert [item.text for item in read.question] == [
        "(止めない。文書の検査は求めること・急ぐかで止めない) 詰まり: (求めること・急ぐか) ZZASK 何を求めているか言えない"]
