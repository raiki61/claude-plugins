"""/catchup の報告。引数の語から対象を決め、PR か issue 1 件（catchup_item）・ローカルの commit と範囲・PR も番号もないブランチ
（catchup_local）のどれかに渡す。--out のときは、描く入力データ（catchup_page）も組んで書く。

入口の scripts/catchup.py が、報告のときだけ読む。対象の種類と引数で要否の決まる部品は、使う関数の中で import する
（読む数の線は attention/import-lines.toml）。"""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, Optional

from kit import localgit
import catchup_fetch
from catchup_fetch import BranchRef, Item, NoTarget, RangeRef, Rev, Settled

if TYPE_CHECKING:
    import argparse
    from catchup_pagetypes import Page
    from catchup_text import Focus

# 焦点の語。番号の後ろに付けると、末尾の入力データをその 1 つに絞る（付けなければ有るものを全部）。
# 内部のキー（threads / map / ci）そのものでも受ける——日本語の語だけだと英語で使う人が絞れない。
# 大文字小文字は問わない。表示は FOCUS_LABELS の日本語の語
FOCUS_LABELS: dict[Focus, str] = {"threads": "指摘", "map": "地図", "ci": "CI"}
FOCUS: dict[str, Focus] = {**{k: k for k in FOCUS_LABELS}, **{v.lower(): k for k, v in FOCUS_LABELS.items()}}


def split_words(words: Sequence[str]) -> tuple[str, set[Focus]]:
    """引数の語を (対象, 焦点の集合) に分ける。対象がなければ今のブランチ（this）。
    焦点だけを渡した `catchup 指摘` も、今のブランチの指摘として通る。"""
    focus: set[Focus] = set()
    rest: list[str] = []
    for w in words:
        key = FOCUS.get(w.lower())
        if key:
            focus.add(key)
        else:
            rest.append(w)
    if len(rest) > 1:
        sys.exit(f"対象は 1 つだけ渡す（受け取った値: {' '.join(rest)}）")
    return (rest[0] if rest else "this"), focus


def focus_words(focus: Collection[Focus]) -> str:
    """焦点の内部 key（threads / map / ci）を人の語（指摘・地図・CI）に戻して「・」で繋ぐ。"""
    return "・".join(FOCUS_LABELS[k] for k in FOCUS_LABELS if k in focus)


class Sink:
    """描く入力データの受け皿。組めれば page、組めなければ error に訳が入る。"""

    def __init__(self) -> None:
        self.page: Optional[Page] = None
        self.error = ""

    def keep(self, build: Callable[[], Page]) -> None:
        """文字の入力データの後で呼ぶ。組めなくても文字の入力データ（AI が読む本体）は落とさない。"""
        try:
            self.page = build()
        except Exception as e:  # noqa: BLE001 — 落とすと、取り終えた文字の入力データまで失われる
            self.error = f"{type(e).__name__}: {e}"


Keep = Callable[[Callable[[], "Page"]], None]  # 描く入力データを組む関数を受け取る（Sink.keep か、組まずに捨てる物）


def report_to_file(a: argparse.Namespace) -> int:
    """--out: 報告をファイルに書き、HTML の入力データも JSON に書く（--out のときだけ組む。組むのに gh と git を余分に呼ぶ）。"""
    import catchup_html
    import catchup_page  # noqa: F401 — 組む部品を読めないなら、GitHub から取る前に落ちる（Sink.keep の中で初めて読むと、組めなかった訳に紛れる）
    import outfile
    sink = Sink()
    code = outfile.run_to_file(lambda: report(a, sink), "catchup")
    if sink.page:
        path = catchup_html.save_data(sink.page)
        print(f"描く入力データは {path} に書いた。フィールドの JSON を書いて catchup.py --render {path} <フィールドの JSON> で描く")
    elif sink.error:
        print(f"描く入力データを組めなかった（{sink.error}）。ページは描けない——報告のファイルを読んで端末で返す")
    return code


def report_rev(a: argparse.Namespace, rev: Rev, focus: set[Focus], keep: Keep) -> int:
    """commit か commit の範囲の報告。"""
    import catchup_local
    if a.switch:
        print(f"ブランチ: {'commit の範囲' if isinstance(rev, RangeRef) else 'commit '}には切り替える先がない（--switch は何もしない）")
        print()
    print(catchup_local.render_range(rev.range, frame=a.frame, full=a.full) if isinstance(rev, RangeRef)
          else catchup_local.render_commit(rev.oid, frame=a.frame, full=a.full))
    keep(lambda: _rev_page(rev))
    # 地図は commit にも出る（上で出した）。指摘・CI だけが PR / issue の入力データ。語は人の語で
    # （内部 key の threads / ci を出すと、スキルの文書のどの語にも結び付かない。実測）
    rest = focus_words(focus - {"map"})
    if rest:
        print()
        print(f"（{rest} の入力データは PR / issue のもの。commit にはない）")
    return 0


def _rev_page(rev: Rev) -> Page:
    """commit か commit の範囲のページ。"""
    import catchup_page
    return catchup_page.page_range(rev.range) if isinstance(rev, RangeRef) else catchup_page.page_commit(rev.oid)


def report_no_target(a: argparse.Namespace, focus: set[Focus], pre_lines: Sequence[str], keep: Keep) -> int:
    """PR も番号もない今のブランチの報告。GitHub には聞かず、ローカルのブランチだけ出す（gh も走らせない）。"""
    if a.frame:
        sys.exit("--frame は PR か commit でだけ使える（今のブランチに PR がない。ローカルの未コミットの 1 file は"
                 " what-am-i-doing.py --frame path で）")
    if pre_lines:
        # ブランチ名で切り替えた先に PR も番号もない。切り替えたことは見出しに残す（「切り替えない」と言わない）
        print("\n".join("  " + ln for ln in pre_lines))
        print()
    elif a.switch:
        print("ブランチ: this では切り替えない（今のブランチのまま）")
        print()
    import catchup_local
    print(catchup_local.render_no_target())
    keep(lambda: _local_page(pre_lines))
    if focus:
        print()
        print(f"（{focus_words(focus)} の入力データは PR / issue のもの。今のブランチには PR がない）")
    return 0


def _local_page(pre_lines: Sequence[str]) -> Page:
    """今のブランチのページ。"""
    import catchup_page
    return catchup_page.page_local(pre_lines=pre_lines)


def report(a: argparse.Namespace, sink: Optional[Sink] = None) -> int:
    """端末の報告を出す。sink を渡すと、HTML の入力データを組んで入れる（--frame では組まない）。"""
    keep: Keep = sink.keep if sink and not a.frame else lambda _build: None
    word, focus = split_words(a.words)
    target = catchup_fetch.resolve_target(word, a.repo)
    pre_lines: list[str] = []  # ブランチ名で切り替えた・切り替えなかったの行（見出しに足す）
    if isinstance(target, BranchRef):
        pre_lines, settled = report_branch_name(a, target.name, keep)
        if settled is None:
            return 0
        target = settled
    return _report_on(a, target, focus, pre_lines, keep)


def _report_on(a: argparse.Namespace, target: Settled, focus: set[Focus], pre_lines: Sequence[str], keep: Keep) -> int:
    """対象ごとの報告。"""
    if isinstance(target, Item):
        import catchup_item
        return catchup_item.report_frame(a.frame, target) if a.frame else catchup_item.report_item(a, target, focus, pre_lines, keep)
    if isinstance(target, NoTarget):
        return report_no_target(a, focus, pre_lines, keep)
    return report_rev(a, target, focus, keep)


def report_branch_name(a: argparse.Namespace, branch: localgit.Branch, keep: Keep) -> tuple[list[str], Optional[Settled]]:
    """ブランチ名で呼ばれたとき。原則 1: 指定があればそこへ切り替えてから追いつく。切り替えられたら this と同じに解く。
    切り替えられなければ、そのブランチの PR が有れば PR として（ローカルのセクションはなし）、なければブランチの tip の commit として
    出す。戻り値は (見出しに足す行, 解いた対象)。tip の commit として出し終えたら、解いた物は None。"""
    pre_lines, on = _switch_to(branch) if a.switch else (
        ["ブランチ: --switch を付けていないので切り替えない（今のブランチのまま）"], False)
    if on:
        return pre_lines, catchup_fetch.resolve_this(a.repo)
    url = catchup_fetch.gh_try("pr", "view", branch, "--json", "url", "-q", ".url") or ""
    item = catchup_fetch.item_of(url.strip())
    if item:
        return pre_lines, item
    print("\n".join("  " + ln for ln in pre_lines))
    print()
    # origin にだけあるブランチは、短い名前では rev-parse が解けない（refs/remotes/origin/ を付けて引く）
    oid = localgit.commit_oid(branch) or localgit.commit_oid(f"refs/remotes/origin/{branch}")
    if not oid:
        sys.exit(f"ブランチ {branch} の tip の commit が引けない（ローカルにも origin/{branch} にもない）")
    import catchup_local
    print(catchup_local.render_commit(oid, frame=a.frame, full=a.full))
    keep(lambda: _tip_page(oid, pre_lines))
    print()
    print(f"（切り替えていないので、ブランチ {branch} の tip の commit として出した。ブランチ全体の差は切り替えてから this で）")
    return pre_lines, None


def _switch_to(branch: localgit.Branch) -> tuple[list[str], bool]:
    import catchup_switch
    return catchup_switch.switch_to_branch(branch)


def _tip_page(oid: localgit.Oid, pre_lines: Sequence[str]) -> Page:
    """ブランチの tip の commit のページ。切り替えなかった訳の行をローカルのセクションに残す。"""
    import catchup_page
    page = catchup_page.page_commit(oid)
    page["local"] = "\n".join(ln.strip() for ln in pre_lines)
    return page
