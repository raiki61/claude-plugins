"""catchup の試験の本体の部品: 本文と参照の材料・末尾の文・スレッドの材料と、私の発言以降の変更の帯。"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from typing import Optional

from catchup_case_fixtures import (
    case, check_run, checks, ClosingIssue, comment, commit, issue, ME, pr, render, T1, T2, T3, thread, verdict,
)
from gh_answers import bot, Conn, conn, Thread, user
import catchup_body
import catchup_diff
import catchup_events
import catchup_fetch
import catchup_item
import catchup_judge
import catchup_node
import catchup_page
import catchup_report
import catchup_pagetypes
import catchup_since
import catchup_text
import catchup_threads
import ghnode
from kit.localgit import Oid
from typed_fakes import swap


def unresolved(node: catchup_node.PullRequest) -> list[catchup_judge.OpenThread]:
    return catchup_judge.unresolved_threads(node, ME)


@case("body-material")
def _body_material() -> str:
    """本文の材料: 作者の本文を 60 行まで（--full で全部）、閉じる issue は冒頭 12 行。空ならそう言う。
    行は 1 文字も変えない（引用も HTML コメントも残す）。切れた分は「見ていないもの」に出る。"""
    body = "## 何を\n> 引用も残す\n<!-- コメントも -->\n" + "\n".join(
        f"本文 {i}" for i in range(1, 71)) + "\n\n"
    linked: Conn[ClosingIssue] = conn([
        {"number": 5, "title": "困りごと", "state": "OPEN", "body": "\n".join(f"issue 行 {i}" for i in range(1, 21))},
        {"number": 6, "title": "空の issue", "state": "OPEN", "body": ""},
        {"number": 7, "title": "3 つ目", "state": "OPEN", "body": "c"},
        {"number": 8, "title": "4 つ目（上限の外）", "state": "OPEN", "body": "d"},
    ])
    node = pr(author=user(ME), body=body, closingIssuesReferences=linked)
    out = catchup_body.render_body(node, full=False)
    full = catchup_body.render_body(node, full=True)
    empty = catchup_body.render_body(issue(body="   \n"), full=False)
    seen = render(node)
    want = {
        "count": "=== PR の本文（73 行）" in out,
        "verbatim": "  | > 引用も残す" in out and "  | <!-- コメントも -->" in out,
        "cap": "  | 本文 57" in out and "本文 58" not in out
        and "（本文はあと 13 行。--full か gh pr view で見る）" in out,
        "full": "  | 本文 70" in full and "本文はあと" not in full,
        "issue_head": "=== 閉じる issue #5 困りごと（本文の冒頭 12 行／20 行）" in out
        and "  | issue 行 12" in out and "issue 行 13" not in out
        and "（続きは --full か gh issue view 5 で見る）" in out,
        "issue_cap": "閉じる issue #8" not in out and "（閉じる issue は他に 1 件。--full で全部）" in out,
        "issue_cap_full": "=== 閉じる issue #8 4 つ目（上限の外）" in full and "閉じる issue は他に" not in full,
        "quotes_full": catchup_events.excerpt("> [!CAUTION]\n> 引用だけ", 0) == "（本文なし）"
        and catchup_events.excerpt("> [!CAUTION]\n> 引用だけ", 0, keep_quotes=True) == "> [!CAUTION] > 引用だけ",
        "issue_empty": "=== 閉じる issue #6 空の issue（本文なし）" in out,
        "issue_full": "  | issue 行 20" in full and "続きは gh issue view" not in full,
        "empty": "=== issue の本文: （本文なし）" in empty,
        "unseen": "本文の残り 13 行（--full か gh pr view で見る）" in seen
        and "本文と diff" not in seen and "diff の中身（gh pr diff で見る" in seen,
        "unseen_full": "本文の残り" not in render(node, full=True),
    }
    return verdict("BODY", want, out + "\n" + seen)


@case("body-refs")
def _body_refs() -> str:
    """本文が # で指す番号の冒頭: 出た順・重複なし・3 件まで。自分と閉じる issue は除き、URL の fragment
    （…/y#42）や word#12 は番号にしない。PR は PR と言う。取れなければそう言う。"""
    body = ("背景は #1078 と #1105。#1 は自分で #5 は閉じる。#1078 は再掲。https://x/y#42 は URL。"
            " word#12 も違う。#2000 と #2001 で 4 件目・5 件目")
    linked: Conn[ClosingIssue] = conn([{"number": 5, "title": "閉じる", "state": "OPEN", "body": "x"}])
    node = pr(author=user(ME), body=body, closingIssuesReferences=linked)
    asked: list[int] = []

    def get_ref(n: int) -> Optional[catchup_body.Referred]:
        asked.append(n)
        referred = catchup_body.Referred
        return {1078: referred(1078, "困りごと", "\n".join(f"行 {i}" for i in range(1, 21)), is_pr=False, state="open"),
                1105: referred(1105, "権限", "a\nb", is_pr=True, state="closed"),
                2000: None}.get(n)

    out = catchup_body.render_body(node, full=False, get_ref=get_ref)
    want = {
        "order_and_cap": asked == [1078, 1105, 2000],
        "refs": catchup_body.body_refs(body, 1, {5}) == [1078, 1105, 2000, 2001],
        "issue": "=== 本文が指す issue #1078 困りごと（open。本文の冒頭 12 行／20 行）" in out
        and "  | 行 12" in out and "行 13" not in out and "（続きは --full か gh issue view 1078 で見る）" in out,
        "pr": "=== 本文が指す PR #1105 権限（closed。本文の冒頭 2 行／2 行）" in out and "続きは gh pr view" not in out,
        "missing": "=== 本文が指す #2000: 取れなかった（gh issue view 2000 で見る）" in out,
        "rest": "（本文が指す番号は他に 1 件。--full で全部）" in out,
        "no_fetch_without_hook": "本文が指す" not in catchup_body.render_body(node, full=False),
    }
    return verdict("REFS", want, out)


@case("split-words")
def _split_words() -> str:
    """引数の語を対象と焦点に分ける。焦点だけなら今のブランチ、無ければ今のブランチ。
    焦点は英語の鍵（threads・map・ci）でも、大文字小文字を問わず受ける。"""
    got = [catchup_report.split_words(w) for w in (["1569", "指摘"], ["指摘"], [],
                                            ["this", "ci", "地図"], ["https://x/o/r/pull/3"],
                                            ["1569", "threads", "Map"], ["CI"])]
    want = [("1569", {"threads"}), ("this", {"threads"}), ("this", set()),
            ("this", {"ci", "map"}), ("https://x/o/r/pull/3", set()),
            ("1569", {"threads", "map"}), ("this", {"ci"})]
    return "SPLIT_OK" if got == want else f"SPLIT_NG {got}"


@case("tails-by-existence")
def _tails_by_existence() -> str:
    """末尾の材料は有れば出す——地図は PR なら常に（自分の PR でも）、指摘は人が入っている未解決
    スレッドが有れば、CI は赤が有れば。焦点はその 1 つに絞り、無くても出す。issue には無い。"""
    asked: tuple[tuple[bool, set[catchup_text.Focus], bool, bool], ...] = (
        (True, set(), False, False),        # 自分の PR に材料が無くても地図は出る
        (True, set(), True, True),          # 指摘と赤が有れば全部
        (True, set(), True, False),         # 指摘だけ有る（CI と取り違えない）
        (True, set(), False, True),         # 赤だけ有る
        (True, {"threads"}, False, False),  # 焦点は絞る。無くても出して「無い」と言わせる
        (True, {"ci", "map"}, True, False),
        (True, {"map"}, True, True),        # 焦点は、有る材料も落とす
        (False, set(), True, True),         # issue には何も無い
        (False, {"map"}, False, False),
    )
    tails = [catchup_item.pick_tails(*a) for a in asked]
    want = [(True, False, False), (True, True, True), (True, True, False), (True, False, True),
            (False, True, False), (True, False, True), (True, False, False),
            (False, False, False), (False, False, False)]
    got = [(t.map, t.threads, t.ci) for t in tails]
    return "TAILS_OK" if got == want else f"TAILS_NG {got}"


@case("tails-default-wording")
def _tails_default_wording() -> str:
    """焦点なしの既定の「見ていないもの」: 赤なら CI の材料が末尾に付くので「落ちた理由は見ていない」と
    断らず、PR なら地図が付くので「diff の全文（下の地図は…）」と言う。人が入っている未解決スレッドが
    有れば「スレッドの経緯（下の指摘は…）」。焦点で外したときの断り文は出ない。"""
    node = pr(author=user(ME),
              head=checks(check_run("lint", "FAILURE", url="https://example.invalid/runs/1")),
              reviewThreads=conn([thread("app/main.py", False, comment(T1, "other", "[nit] 表記"))]))
    out = render(node, tails=True)
    want = {
        "ci_material_attached": "CI が落ちた理由（上の URL" not in out and "CI を付けて呼ぶと" not in out,
        "map_attached": "diff の全文（下の地図は" in out and "地図 を付けて呼ぶと" not in out,
        "threads_attached": "スレッドの経緯（下の指摘は" in out and "指摘 を付けて呼ぶと" not in out,
    }
    return verdict("WORDING", want, out)


@case("threads-material")
def _threads_material() -> str:
    """指摘の材料: 人が入っている未解決スレッドごとに、相手の最後の発言の全文と head のその行の前後。
    解決済み・私しか発言していないスレッドは出さない。行の無いスレッドはそう言う。"""
    gone = thread("app/gone.py", False, comment(T1, "other", "消えた行の件"))
    gone["line"], gone["isOutdated"] = None, True
    node = pr(author=user(ME), reviewThreads=conn([
        thread("app/main.py", False, comment(T1, "other", "[block] ここは握り潰し\n> 引用は落とす"),
               comment(T2, ME, "直します")),
        thread("app/main.py", False, comment(T1, "other", "[nit] 表記")),
        thread("app/util.py", True, comment(T1, "other", "済み")),
        thread("app/only-me.py", False, comment(T1, ME, "自分が出した指摘")),
        gone,
        thread("app/short.py", False, comment(T1, "other", "短い file の外の行")),
    ]))
    files = {"app/main.py": [f"line {i}" for i in range(1, 30)], "app/short.py": ["a", "b", "c"]}
    out = catchup_threads.render_threads(node, ME, lambda p: files.get(p))
    want = {
        # 私が返すターンのスレッドが先（一覧を THREAD_CAP 件で切っても落ちない）。ほかは GitHub の順
        "theirs_turn": "=== 4/4 app/main.py:10  ← 自分が最後に発言している（相手のターン）" in out,
        "my_turn": "=== 1/4 app/main.py:10  ← 自分が返すターン （言語名 python）" in out,
        "body": "[block] ここは握り潰し" in out and "引用は落とす" not in out,
        "window": "|    5 line 5" in out and "|   15 line 15" in out and "line 16" not in out,
        "gone": "=== 2/4 app/gone.py  ←" in out and "今の head にない" in out,
        "outside": "行 10 は head のファイル（3 行）の外" in out and "|    1 a" not in out,
        "skip": "util.py" not in out and "only-me" not in out,
        "human_count": len(unresolved(node)) == 4,
    }
    return verdict("THREADS", want, out)


@case("threads-quote-only")
def _threads_quote_only() -> str:
    """指摘の相手の発言が引用行だけ（GitHub の alert 記法 `> [!NOTE]`）でも、全文を空で出さない。前は引用を落として
    発言者の行の下が空だった。引用と本文が混ざる発言は今までどおり引用を落とす。"""
    node = pr(author=user(ME), reviewThreads=conn([
        thread("app/main.py", False, comment(T1, "other", "> [!NOTE]\n> ここは別の関数に分けたい")),
        thread("app/main.py", False, comment(T1, "other", "> 前の発言\n本文"))]))
    out = catchup_threads.render_threads(node, ME, lambda p: None)
    page = catchup_page.page_threads(unresolved(node), "https://example.invalid/pull/1", {}, lambda p: None, None)
    want = {
        "alert_kept": "    > ここは別の関数に分けたい" in out and page[0]["quote"].endswith("ここは別の関数に分けたい"),
        "mixed_drops_quote": "前の発言" not in out and page[1]["quote"] == "本文",
    }
    return verdict("THREADS_QUOTE", want, out + str([t["quote"] for t in page]))


@case("thread-speaker-and-mentions")
def _thread_speaker_and_mentions() -> str:
    """スレッドの最後の発言者と呼びかけの読み。
    @Me は me への呼びかけ（login は大文字小文字を区別しない。/whose-turn と同じ）。人の PR の
    他の人同士のスレッドを「私が最後に発言している」と言わない。空行で終わる引用だけの発言も全文を出す。自分の PR で私がまだ入っていない指摘も 1 行目の理由に数える。削除された行への指摘は、場所の
    行番号が base の版だと添える。"""
    called = pr(comments=conn([comment(T1, "other", "@Me ここを見てください")]))
    ev, _, _ = catchup_events.collect_events(called, ME)
    ask = catchup_judge.find_ask(ev, called, ME, None, False)
    others = pr(reviewThreads=conn([thread("app/b.py", False, comment(T1, "bob", "なぜ？"), comment(T2, "alice", "理由は…"))]))
    alert = "> [!NOTE]\n> fix this\n\n"
    quoted = pr(reviewThreads=conn([thread("app/q.py", False, comment(T1, ME, "q"), comment(T2, "other", alert))]))
    ev2, _, _ = catchup_events.collect_events(quoted, ME)
    ask2 = catchup_judge.find_ask(ev2, quoted, ME, None, False)
    own = pr(author=user(ME), reviewThreads=conn([
        thread("app/a.py", False, comment(T1, "rev", "A"), comment(T3, ME, "直した")),
        thread("app/c.py", False, comment(T1, "rev", "B"))]))
    left = thread("app/m.py", False, comment(T1, "other", "なぜ消した？"))
    left["diffSide"] = "LEFT"
    # 私が作って bob に渡した PR で、レビュアーの指摘に bob が返した。相手（レビュアー）のターンで、私のターンでない
    handed = pr(author=user(ME), assignees=conn([user("bob")]),
                reviewThreads=conn([thread("app/h.py", False, comment(T1, "rev", "ここは？"), comment(T2, "bob", "直した"))]))
    want = {
        "teammate_reply_not_mine": [th.my_turn for th in catchup_judge.unresolved_threads(handed, ME)] == [False]
        and "持ち主の側の bob が最後に返している" in catchup_threads.render_threads(handed, ME, lambda p: None),
        "mention_any_case": ask is not None and ask.said.text == "@Me ここを見てください",
        "others_not_mine_last": "自分は入っていない" in catchup_threads.render_threads(others, ME, lambda p: None),
        "alert_body_kept": catchup_events.their_lines(alert) == ["> [!NOTE]", "> fix this", ""],
        "ask_text_kept": ask2 is not None and ask2.said.text == alert,
        "own_new_thread_counted": "未解決スレッド 1 件" in " ".join(catchup_judge.my_turn(own, ME, ())),
        "left_where": catchup_events.thread_where(ghnode.thread(left)) == "app/m.py:10（削除された側。base の版の行）",
    }
    return verdict("THREAD_SPEAKER_AND_MENTIONS", want, str(want))


def _asks_picked() -> dict[str, bool]:
    """依頼に拾う発言。私の後の発言より前の新しい指摘・解決済みのスレッドの @me は拾わず、担当に渡した PR の指摘は担当のターン。"""
    judge, events = catchup_judge, catchup_events
    rev_then_me = pr(author=user(ME), comments=conn([comment(T2, ME, "明日見ます")]),
                     reviewThreads=conn([thread("app/a.py", False, comment(T1, "rev", "ここは？"))]))
    ev, _, _ = events.collect_events(rev_then_me, ME)
    fresh = judge.find_ask(ev, rev_then_me, ME, None, True)
    handed = pr(author=user(ME), assignees=conn([user("bob")]),
                reviewThreads=conn([thread("app/h.py", False, comment(T1, "rev", "ここは？"))]))
    done = pr(reviewThreads=conn([thread("app/c.py", True, comment(T1, "rev", "@me 名前を変えて"))]))
    ev_done, _, _ = events.collect_events(done, ME)
    return {
        "ask_not_before_my_word": judge.find_ask(ev, rev_then_me, ME, events.ts(T2), True) is None,
        "ask_unaddressed": fresh is not None and fresh.unaddressed,
        "handed_not_my_turn": judge.my_turn(handed, ME, ()) == [],
        "resolved_mention_not_ask": judge.find_ask(ev_done, done, ME, None, False) is None,
    }


def _ci_material_unseen() -> str:
    """チェックが 100 件より多い PR の、CI の材料のセクション。"""
    head = checks(*[check_run(f"job{i}", "SUCCESS") for i in range(100)], total=120)
    return catchup_threads.render_ci(pr(head=head), [], 0)


def _left_side_thread() -> str:
    """削除された側の行へのスレッドの描いた字。"""
    left = thread("app/m.py", False, comment(T1, "rev", "なぜ消した？"), comment(T2, ME, "不要なので"),
                  comment(T3, "rev", "でも使っている"))
    left["diffSide"] = "LEFT"
    node = pr(author=user("rev"), headRefOid="bbb", allCommits=conn([commit(T1, "aaa", "最初"), commit(T3, "bbb", "次")]),
              reviewThreads=conn([left]))
    lines = [f"line {i}" for i in range(1, 30)]
    since = ("diff --git a/app/m.py b/app/m.py\n--- a/app/m.py\n+++ b/app/m.py\n@@ -3 +3 @@\n-old 3\n+line 3\n")
    return catchup_threads.render_threads(node, ME, lambda p: list(lines), diff_since=lambda p, b, h: since)


def _side_thread_on_page() -> catchup_pagetypes.PageThread:
    """渡した PR で、担当の人が最後に返したスレッドの、HTML のページの 1 件目。"""
    node = pr(author=user(ME), assignees=conn([user("bob")]),
              reviewThreads=conn([thread("app/h.py", False, comment(T1, "rev", "ここは？"), comment(T2, ME, "見ます"),
                                         comment(T3, "bob", "直した"))]))
    return catchup_page.page_threads(unresolved(node), "", {}, None, None)[0]


def _empty_repo_views() -> Sequence[catchup_pagetypes.View]:
    """commit の無いリポジトリに add だけした file が在るときの、HTML のページの差分の並び。"""
    with tempfile.TemporaryDirectory() as top:
        subprocess.run(["git", "init", "-q", top], check=True)
        with open(os.path.join(top, "a.py"), "w") as f:
            f.write("print(1)\n")
        subprocess.run(["git", "-C", top, "add", "a.py"], check=True)
        return catchup_page.page_local(cwd=top)["views"]


@case("ask-conditions-and-side-threads")
def _ask_conditions_and_side_threads() -> str:
    """依頼に拾う発言の条件と、渡した PR・削除された側のスレッドの扱い。
    私の後の発言より前の新しい指摘を「その後に私は発言していない」依頼にしない（名指しの無い
    スレッドは名指しが無いと断る）。担当に渡した自分の PR の新しい指摘は担当のターン。解決済みのスレッドの @me は依頼に
    しない。CI の材料のセクションも見ていない残りを断る。削除された側の行への指摘で file まるごとを枠にしない。HTML の
    スレッドも持ち主の側の人が最後に返したと言う。commit の無いリポジトリでも HTML に未コミットの差分を出す。"""
    left_out = _left_side_thread()
    side = _side_thread_on_page()
    want = _asks_picked() | {
        "ci_section_unseen": "取った分に赤いチェックはない（残り 20 件は見ていない）" in _ci_material_unseen(),
        "left_no_whole_file": "削除された側の行 10（base の版）への指摘" in left_out and "以降のこの file の変更" not in left_out,
        "page_side_last": side.get("side_last") == "bob" and side["my_turn"] is False,
        "empty_repo_page_diff": len(_empty_repo_views()) == 1,
    }
    return verdict("ASK_CONDITIONS_AND_SIDE_THREADS", want, str(want) + "\n" + left_out)


def _anchor_key(ev: Sequence[catchup_events.Moment]) -> str:
    """自分の最後の痕跡の種類"""
    anchor = catchup_events.find_anchor(ev, ME)
    assert anchor
    return anchor.moment.key


def _reasons(node: catchup_node.Node) -> tuple[list[str], Optional[catchup_judge.Ask], Optional[catchup_events.Moment], bool]:
    ev, _, _ = catchup_events.collect_events(node, ME)
    return catchup_judge.turn_reasons(node, ME, ev, ())


def _copy_diff() -> str:
    """diff.renames=copies の一時リポジトリで、複写した b.py の差分（plain_diff の出力）を返す。"""
    with tempfile.TemporaryDirectory() as top:
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", top, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)

        git("init", "-q")
        git("config", "diff.renames", "copies")
        with open(os.path.join(top, "a.py"), "w") as f:
            f.write("".join(f"x{i}\n" for i in range(30)))
        git("add", ".")
        git("commit", "-qm", "1")
        shutil.copy(os.path.join(top, "a.py"), os.path.join(top, "b.py"))
        with open(os.path.join(top, "a.py"), "a") as f:
            f.write("y\n")
        git("add", ".")
        git("commit", "-qm", "2")
        return catchup_fetch.plain_diff("HEAD~1..HEAD", cwd=top) or ""


@case("handed-pr-reasons-and-thread-order")
def _handed_pr_reasons_and_thread_order() -> str:
    """渡した PR の 1 行目の理由と、スレッド一覧の順・差分の出し方。
    担当に渡した自分の PR で、レビュアーの新しい指摘や
    担当が返したスレッドを、1 行目の「私の件に相手の発言があり」の理由と依頼にしない（スレッドの一覧は私のターンでないと言うのに 1 行目が私の番だった）。
    自分で持つ PR の名指しの無いコメントは、これまでどおり依頼に拾う。削除された側の行への指摘でも私の発言以降に
    変わったかを出す。私が返すターンのスレッドを一覧の先に出す。依頼は私が入っているスレッドの返事を先に取る。HTML の
    差分も複写先を元との差にしない。"""
    handed = pr(author=user(ME), assignees=conn([user("bob")]),
                reviewThreads=conn([thread("app/h.py", False, comment(T1, "rev", "ここは？"))]))
    side = pr(author=user(ME), assignees=conn([user("bob")]),
              reviewThreads=conn([thread("app/h.py", False, comment(T1, "rev", "ここは？"), comment(T2, ME, "見ます"),
                                         comment(T3, "bob", "直した"))]))
    handed_comment = pr(author=user(ME), assignees=conn([user("bob")]), comments=conn([comment(T1, "rev", "rebase して")]))
    kept = pr(author=user(ME), comments=conn([comment(T1, "rev", "rebase して")]))

    kept_reasons, kept_ask, _, _ = _reasons(kept)
    # 削除された側の行への指摘でも、私の発言以降に file が変わったかは出す（枠は出さない）
    left = thread("app/m.py", False, comment(T1, "rev", "なぜ消した？"), comment(T2, ME, "不要なので"),
                  comment(T3, "rev", "でも使っている"))
    left["diffSide"] = "LEFT"
    lefty = pr(author=user("rev"), headRefOid="bbb", allCommits=conn([commit(T1, "aaa", "最初"), commit(T3, "bbb", "次")]),
               reviewThreads=conn([left]))
    since = "diff --git a/app/m.py b/app/m.py\n--- a/app/m.py\n+++ b/app/m.py\n@@ -3 +3 @@\n-old 3\n+line 3\n"
    left_out = catchup_threads.render_threads(lefty, ME, lambda p: None, diff_since=lambda p, b, h: since)
    # 他の人同士のスレッドが上限より多く前に並んでも、私が返すターンのスレッドを一覧に出す
    crowd = [thread(f"app/o{i}.py", False, comment(T1, "bob", "なぜ？"), comment(T2, "alice", "理由は…")) for i in range(11)]
    mine_th = thread("app/z.py", False, comment(T1, ME, "なぜ？"), comment(T2, "rev", "直した"))
    busy = pr(author=user("rev"), reviewThreads=conn(crowd + [mine_th]))
    busy_out = catchup_threads.render_threads(busy, ME, lambda p: None)
    # 自分の PR で、私が入っているスレッドへの返事（古い）を、私がまだ入っていない新しい指摘より先に依頼に取る
    two = pr(author=user(ME), reviewThreads=conn([
        thread("app/a.py", False, comment(T1, ME, "ここを見て"), comment(T2, "bob", "直しました")),
        thread("app/c.py", False, comment(T3, "carol", "これは？"))]))
    ev2, _, _ = catchup_events.collect_events(two, ME)
    ask2 = catchup_judge.find_ask(ev2, two, ME, None, True)
    # HTML の差分も、diff.renames=copies の複写先を元との差にしない（端末の枠と同じく新規の中身を出す）
    copy_diff = _copy_diff()
    want = {
        "handed_thread_no_reason": _reasons(handed)[:2] == ([], None),
        "side_reply_no_reason": _reasons(side)[:2] == ([], None),
        "handed_comment_no_reason": _reasons(handed_comment)[:2] == ([], None),
        "own_comment_kept": kept_ask is not None and kept_ask.said.text == "rebase して"
        and any(r.startswith("自分の件に相手の発言があり") for r in kept_reasons),
        "left_since_status": "以降、この file は 1 か所変わっている" in left_out and "ジャンプ先" not in left_out,
        "my_turn_thread_listed": "app/z.py" in busy_out and "=== 1/12 app/z.py" in busy_out,
        "ask_prefers_my_thread": ask2 is not None and ask2.said.text == "直しました" and not ask2.unaddressed,
        "html_copy_is_new": "copy to b.py" not in copy_diff and "+x29" in copy_diff.split("b/b.py", 1)[-1],
    }
    return verdict("HANDED_PR_REASONS_AND_THREAD_ORDER", want, str(want))


@case("assignee-thread-and-push-attribution")
def _assignee_thread_and_push_attribution() -> str:
    """担当が立てたスレッドのターンと、ブランチ番号・push の読み。
    担当に渡した自分の PR で、担当が立てたスレッドは私（側の残り）のターン（/whose-turn と
    同じ）。名指しの無い発言を見ていないのに「私の件への発言も無い」と言わない。日付のブランチ名の年を番号にしない。
    他の人が rebase した私の commit を私の push に数えない。"""
    asked = pr(author=user(ME), assignees=conn([user("bob")]),
               reviewThreads=conn([thread("app/h.py", False, comment(T1, "bob", "作者に聞きたい。これは要る？"))]))
    handed = pr(author=user(ME), assignees=conn([user("bob")]),
                comments=conn([comment(T1, ME, "bob に渡します"), comment(T2, "rev", "rebase して")]))
    ev, _, _ = catchup_events.collect_events(handed, ME)
    _, ask, spoke, own = catchup_judge.turn_reasons(handed, ME, ev, ())
    rebased = commit(T3, "ccc", "自分の直し", login=ME, committer="bob")
    ui = commit(T3, "ddd", "提案を取り込む", login=ME, committer="web-flow")
    ev2, _, _ = catchup_events.collect_events(pr(author=user(ME), comments=conn([comment(T1, ME, "直しました"),
                                                                          comment(T2, "rev", "まだ赤い")]),
                                          allCommits=conn([rebased])), ME)
    ev3, _, _ = catchup_events.collect_events(pr(author=user(ME), allCommits=conn([ui])), ME)
    want = {
        "assignee_thread_mine": [th.my_turn for th in catchup_judge.unresolved_threads(asked, ME)] == [True]
        and "自分は入っていない" not in catchup_threads.render_threads(asked, ME, lambda p: None),
        "no_blanket_claim": ask is None and not any("自分の件への発言も" in ln
                                                    for ln in catchup_text.asked_lines(ME, ask, spoke, own, False)),
        "date_branch": [catchup_fetch.branch_number(b) for b in ("release/2026-10-30", "hotfix/2026-10", "chore/1513-fold")]
        == [None, None, 1513],
        "rebase_not_my_push": _anchor_key(ev2) != "push",
        "ui_commit_mine": _anchor_key(ev3) == "push",
    }
    return verdict("ASSIGNEE_THREAD_AND_PUSH_ATTRIBUTION", want, str(want))


@case("issue-asks-and-assignee-thread-turns")
def _issue_asks_and_assignee_thread_turns() -> str:
    """issue の依頼の読みと、担当ごとのスレッドのターン。
    ほかの人だけが assignee の自分の issue は、名指しの無い発言を私への依頼に読まない
    （assignee の無い自分の issue は読む）。他の人の commit を私が rebase して push したら私の push。スレッドの
    ターンを /whose-turn の thread_turns に合わせる（持ち主でない共同の担当・側の人が立てて重ねて聞いたスレッド）。"""
    def turns(node: catchup_node.PullRequest) -> list[bool]:
        return [th.my_turn for th in unresolved(node)]

    def ask_of(node: catchup_node.Node) -> Optional[catchup_judge.Ask]:
        ev, _, _ = catchup_events.collect_events(node, ME)
        return catchup_judge.turn_reasons(node, ME, ev, ())[1]
    said = conn([comment(T1, "bob", "着手します。#12 で直す")])
    rebased = commit(T3, "eee", "typo fix", login="bob", committer=ME)
    ev, _, _ = catchup_events.collect_events(pr(author=user(ME), comments=conn([comment(T1, ME, "見ます")]),
                                         allCommits=conn([rebased])), ME)
    want = {
        "handed_issue_no_ask": ask_of(issue(author=user(ME), assignees=conn([user("bob")]), comments=said)) is None,
        "own_issue_ask": ask_of(issue(author=user(ME), comments=said)) is not None,
        "my_rebase_push": _anchor_key(ev) == "push",
        # 持ち主でない共同の担当の私は、作者の自注にも、作者へのレビュアーの返事にも返すターンでない
        "co_assignee_not_asked": turns(pr(author=user("ann"), assignees=conn([user("ann"), user(ME)]),
                                          reviewThreads=conn([thread("a.py", False, comment(T1, "ann", "後で直す")),
                                                              thread("b.py", False, comment(T1, "ann", "要る？"),
                                                                     comment(T2, "rev", "要る"))]))) == [False, False],
        # 担当が立てて私に聞いたスレッドで、担当がもう一度聞いたら私のターン（担当の後の発言を側の返事に数えない）
        "asked_again_mine": turns(pr(author=user(ME), assignees=conn([user("bob")]),
                                     reviewThreads=conn([thread("c.py", False, comment(T1, "bob", "@me 要る？"),
                                                                comment(T3, "bob", "@me どう？"))]))) == [True],
    }
    return verdict("ISSUE_ASKS_AND_ASSIGNEE_THREAD_TURNS", want, str(want))


@case("thread-turns-match-whose-turn")
def _thread_turns_match_whose_turn() -> str:
    """スレッドのターンを /whose-turn と揃える（持ち主 2026-10-31）。担当に渡した自分の PR で、担当のメモに
    レビュアーが返したら担当のターン（受けた担当の私から見れば私のターン）。担当に渡した自分の PR で、私も書いたスレッドに
    レビュアーが返したら担当のターン。ほかの人の PR で、私の返事の後に作者でないレビュアーが返したら作者のターン。"""
    def turns(node: catchup_node.PullRequest) -> list[bool]:
        return [th.my_turn for th in unresolved(node)]
    memo = [comment(T1, "bob", "後で直すメモ"), comment(T2, "rev", "今直してほしい")]
    handed_memo = pr(author=user(ME), assignees=conn([user("bob")]), reviewThreads=conn([thread("a.py", False, *memo)]))
    received_memo = pr(author=user("alice"), assignees=conn([user(ME)]),
                       reviewThreads=conn([thread("a.py", False, comment(T1, ME, "後で直すメモ"),
                                                  comment(T2, "rev", "今直してほしい"))]))
    handed_joined = pr(author=user(ME), assignees=conn([user("bob")]),
                       reviewThreads=conn([thread("b.py", False, comment(T1, "rev", "ここは？"), comment(T2, ME, "意図です"),
                                                  comment(T3, "rev", "でも遅い"))]))
    agreed = conn([thread("c.py", False, comment(T1, "rev", "ここは？"), comment(T2, ME, "同感です"),
                          comment(T3, "dave", "自分もそう思う"))])
    others = pr(author=user("other"), reviewThreads=agreed)
    page = catchup_page.page_threads(unresolved(others), "https://example.invalid/pull/1", {}, lambda p: None, None)
    # 退会済みの作者（author が null）の PR は返す人がいない。名義の無い人を「返すターン」に挙げない
    ghost = pr(author=None, reviewThreads=agreed)
    want = {
        "handed_memo_not_mine": turns(handed_memo) == [False] and catchup_judge.my_turn(handed_memo, ME, ()) == [],
        "handed_memo_label": "← bob が返すターン（相手のターン）" in catchup_threads.render_threads(handed_memo, ME, lambda p: None),
        "received_memo_mine": turns(received_memo) == [True],
        "handed_joined_not_mine": turns(handed_joined) == [False]
        and "← bob が返すターン（相手のターン）" in catchup_threads.render_threads(handed_joined, ME, lambda p: None),
        "others_author_turn": turns(others) == [False] and catchup_judge.my_turn(others, ME, ()) == []
        and "← other が返すターン（相手のターン）" in catchup_threads.render_threads(others, ME, lambda p: None),
        "page_owes": page[0]["owes"] == ["other"] and page[0]["my_turn"] is False,
        "ghost_author_no_owes": [th.owes for th in catchup_judge.unresolved_threads(ghost, ME)] == [[]]
        and isinstance(catchup_threads.render_threads(ghost, ME, lambda p: None), str),
    }
    return verdict("THREAD_TURNS_MATCH_WHOSE_TURN", want, str(want))


@case("bot-assignee-issue-and-head-lines")
def _bot_assignee_issue_and_head_lines() -> str:
    """Bot の担当・commit・file の読み。
    Bot だけが assignee の自分の issue は私が持つ（名指しの無い発言を依頼に読む）。
    login に結び付かない作者の commit を私が rebase して push したら、「私の commit かもしれない」に挙げない。変わった file は path 順。
    PR の head の file の行は改行でだけ分ける。"""
    def ask_of(node: catchup_node.Node) -> Optional[catchup_judge.Ask]:
        ev, _, _ = catchup_events.collect_events(node, ME)
        return catchup_judge.turn_reasons(node, ME, ev, ())[1]
    said = conn([comment(T1, "bob", "これも要る。見てもらえる？")])
    rebased = commit(T3, "eee", "typo fix", name="Bob Corp", email="bob@corp.invalid", committer=ME)
    _, _, unlinked = catchup_events.collect_events(pr(author=user(ME), allCommits=conn([rebased])), ME)
    with (swap(catchup_fetch, catchup_fetch.local_checkout)(lambda repo: None),
          swap(catchup_fetch, catchup_fetch.gh_try)(lambda *_args: "a\n\x0c\nb\u2028c\nd\n")):
        head = catchup_fetch.head_reader(ghnode.Repo("o", "r"), Oid("abc"))("m.el")
    want = {
        # head の file の行は git・GitHub と同じく改行でだけ数える（改ページや U+2028 で分けると後ろの行番号がずれる）
        "head_lines_by_newline": head == ["a", "\x0c", "b\u2028c", "d"],
        "bot_assigned_issue_ask": ask_of(issue(author=user(ME), assignees=conn([bot("Copilot")]),
                                               comments=said)) is not None,
        "rebased_not_unlinked": unlinked == [],
        "status_by_path": catchup_since.latest_status([("A", "z.py"), ("D", "b.py"), ("M", "a.py")])
                          == [("M", "a.py"), ("D", "b.py"), ("A", "z.py")],
    }
    return verdict("BOT_ASSIGNEE_ISSUE_AND_HEAD_LINES", want, str(want))


@case("owed-thread-stays-in-ask")
def _owed_thread_stays_in_ask() -> str:
    """私が返すターンのスレッドは依頼に残す。私が入っていて相手が返したスレッド（私が返すターン）は、その後にほかのスレッドで私が
    発言しても依頼から落とさない。前は私の最後の発言（どこでも）より後の返事だけを見て、まだ返していない返事が
    「求められていること」から消えた。"""
    owed = thread("app/b.py", False, comment(T1, ME, "これでどう？"), comment(T2, "rev", "まだ足りない"))
    other = thread("app/a.py", False, comment(T1, "rev", "ここは？"), comment(T3, ME, "直した"))
    node = pr(author=user(ME), reviewThreads=conn([owed, other]))
    ev, _, _ = catchup_events.collect_events(node, ME)
    ask = catchup_judge.find_ask(ev, node, ME, catchup_events.ts(T3), True)
    want = {
        "owed_thread_kept": ask is not None and ask.said.t == catchup_events.ts(T2) and ask.said.who == "rev" and not ask.unaddressed,
    }
    return verdict("OWED_THREAD_STAYS_IN_ASK", want, str(want))


@case("threads-left")
def _threads_left() -> str:
    """削除された行への指摘（diffSide が LEFT。line は base の版の行番号）は、head の同じ番号の行を出さない。端末は
    削除された側への指摘と言い、HTML の抜粋は削除された行の前後を出す。前は head の無関係な行を指摘の行として出した。"""
    old = [f"old {i}" for i in range(1, 31)]
    new = old[:5] + old[25:]
    diff = ("diff --git a/app/m.py b/app/m.py\n--- a/app/m.py\n+++ b/app/m.py\n@@ -1,30 +1,10 @@\n"
            + "".join(" " + x + "\n" for x in old[:5]) + "".join("-" + x + "\n" for x in old[5:25])
            + "".join(" " + x + "\n" for x in old[25:]))
    th = thread("app/m.py", False, comment(T1, "other", "なぜ消した？"))
    th["line"], th["diffSide"] = 20, "LEFT"
    node = pr(author=user(ME), reviewThreads=conn([th]))
    out = catchup_threads.render_threads(node, ME, lambda p: new)
    by_path = {f.path: f for f in catchup_diff.parse_diff(diff)}
    page = catchup_page.page_threads(unresolved(node), "", by_path, lambda p: new, None)
    ex = page[0]["excerpt"] or ""
    want = {
        "text_says_left": "削除された側の行 20（base の版）への指摘" in out and "\n  | " not in out,
        "page_excerpt_deleted": "-old 20" in ex and "+" not in ex.split("@@")[-1],
    }
    return verdict("THREADS_LEFT", want, out + "\n" + ex)


_FLAT = [f"line {i}" for i in range(1, 30)]
_SINCE_FILES = {
    "app/main.py": _FLAT, "app/util.py": _FLAT, "app/other.py": _FLAT, "app/nogit.py": _FLAT,
    "app/deep.py": ["class A:", "    def f(self):"] + [f"        x{i} = {i}" for i in range(12)]
                   + ["", "    def g(self):", "        pass"],
    "app/sql.py": ["def q():", '    query = """', "    INSERT INTO t ("] + [f"        c{i}," for i in range(12)]
                  + ["    ) VALUES (%s)", '    """', "    return query"],
    "app/whole.py": ["def a():", "    return 1", "", "def b():", "    return 2"],
}


def _since_diff(path: str, start: int, old: str, new: str) -> str:
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -{start} +{start} @@\n-{old}\n+{new}\n")


_SINCE_DIFFS = {
    "app/main.py": _since_diff("app/main.py", 10, "old 10", "line 10"),
    "app/util.py": "",                                                    # 変わっていない
    "app/other.py": _since_diff("app/other.py", 25, "old 25", "line 25"),  # 関数（窓 5〜15）の外
    "app/nogit.py": None,                                                 # ローカルに commit が無い
    "app/whole.py": _since_diff("app/whole.py", 2, "    return 0", "    return 1"),
}


def _replied(path: str) -> Thread:
    return thread(path, False, comment(T1, "other", "[block] 直して"), comment(T2, ME, "こう直す"),
                  comment(T3, "other", "直しました"))


@case("threads-since")
def _threads_since() -> str:
    """私が返すターンで相手が私の発言の後に返している件は、私の発言以降のこの file の変更を今の姿に帯で出し（-U0 の
    hunk を head の関数の範囲に重ねる）、今の姿だけの行は重ねない。file が変わっていない・関数が変わっていない・
    diff が取れないはそれぞれそう言う。行の無い指摘は変わった所ごとにその関数。私が未発言の件は今の姿で、共通の
    字下げを落として見出しに桁数を書き、代入の文字列リテラルの中は畳む。字下げのある def も関数の境目。"""
    whole = _replied("app/whole.py")
    whole["line"] = None
    deep = thread("app/deep.py", False, comment(T1, "other", "[nit] インデント"))
    deep["line"] = 5
    sql = thread("app/sql.py", False, comment(T1, "other", "[nit] SQL"))
    sql["line"] = 5
    node = pr(author=user("other"), headRefOid="bbb",
              allCommits=conn([commit(T1, "aaa", "最初"), commit(T3, "bbb", "直した")]),
              reviewThreads=conn([_replied("app/main.py"), _replied("app/util.py"), _replied("app/other.py"),
                                  _replied("app/nogit.py"), whole, deep, sql]))
    out = catchup_threads.render_threads(node, ME, lambda p: _SINCE_FILES.get(p), diff_since=lambda p, b, h: _SINCE_DIFFS.get(p))
    seg = {blk.split("\n", 1)[0].split()[0]: blk for blk in out.split("=== ")[1:]}   # "n/N" → セクション
    main, util, other, nogit, whole_s, deep_s, sql_s = (seg[f"{i}/7"] for i in range(1, 8))
    want = {
        "framed": f"自分の発言（{catchup_events.hhmm(catchup_events.ts(T2))}）以降のこの file の変更（作者側の commit 1 本）" in main
                  and "ジャンプ先 app/main.py:5（head の 5〜15 行）" in main
                  and "  | #│ old 10" in main and "  | line 10" in main and "┏━━ 変更" in main,
        "no_plain_when_framed": "（指摘の行の前後 5 行）" not in main and "|   10 line 10" not in main,
        "file_unchanged": "以降、この file は変わっていない（作者側の commit 1 本）" in util and "|   10 line 10" in util,
        "func_unchanged": "この関数は変わっていない（file の他の所に 1 か所。作者側の commit 1 本）" in other
                          and "|   10 line 10" in other,
        "no_diff": "以降の変更: 出せない（ローカルにこの PR の commit がない" in nogit and "|   10 line 10" in nogit,
        # 2 行の関数は窓（前後 5 行）より小さいので file 全体（1〜5 行）が範囲。行の無い指摘は変わった所の関数
        "file_level": "ジャンプ先 app/whole.py:1（head の 1〜5 行）" in whole_s and "  | #│  return 0" in whole_s
                      and "  |     return 1" in whole_s and "（指摘の行の前後 5 行）" not in whole_s,
        "dedent": "head の 2〜14 行（指摘の行を含む関数まるごと）（共通のインデント 4 桁を落とした）" in deep_s
                  and "|    2 def f(self):" in deep_s and "|    5     x2 = 2" in deep_s and "class A:" not in deep_s,
        "literal_fold": "文字列の中 10 行省略" in sql_s and "|    5         c1," in sql_s and "c5," not in sql_s
                        and "|   16     ) VALUES (%s)" in sql_s and "|   18     return query" in sql_s,
        "silent_me_no_since": "自分の発言" not in deep_s and "自分の発言" not in sql_s,
    }
    return verdict("SINCE", want, out)


@case("threads-since-big")
def _threads_since_big() -> str:
    """私の発言以降の変更の最初の枠は、1 枠で上限（THREAD_DIFF_CAP 行）を超えても出す（render_map と同じ）。前は
    何も出さずに「残り 1 枠」だけ言い、枠を出した扱いで今の姿の窓も飛ばしたので、スレッドにコードが 1 行も出なかった。"""
    body = [f"    x{i} = {i}" for i in range(1, 195)]
    files = {"app/big.py": ["def f():"] + body + ["", "def g():", "    pass"]}
    hunks = "".join(f"@@ -{n} +{n} @@\n-    old{n}\n+{files['app/big.py'][n - 1]}\n" for n in (10, 50, 100, 150))
    text = "diff --git a/app/big.py b/app/big.py\n--- a/app/big.py\n+++ b/app/big.py\n" + hunks
    th = thread("app/big.py", False, comment(T1, "other", "[block] 直して"), comment(T2, ME, "こう直す"),
                comment(T3, "other", "直しました"))
    node = pr(author=user("other"), headRefOid="bbb",
              allCommits=conn([commit(T1, "aaa", "最初"), commit(T3, "bbb", "直した")]),
              reviewThreads=conn([th]))
    out = catchup_threads.render_threads(node, ME, lambda p: files.get(p), diff_since=lambda p, b, h: text)
    want = {
        "first_frame": "ジャンプ先 app/big.py:1（head の 1〜195 行" in out and "  | #│  old10" in out,
        "no_rest_note": "残り" not in out,
    }
    return verdict("SINCE_BIG", want, out)
