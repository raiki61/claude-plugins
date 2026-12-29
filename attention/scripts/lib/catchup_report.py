"""/catchup の報告。引数の語から対象を決め、PR か issue 1 件（catchup_item）か、PR も番号もない今のブランチ（catchup_local）に渡す。--out のときは、描く入力データ（catchup_page）も組んで書く。

入口の scripts/catchup.py が、報告のときだけ読む。対象の種類と引数で要否の決まる部品は、使う関数の中で import する
（読む数の線は attention/import-lines.toml）。"""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, Optional

import catchup_fetch
from catchup_fetch import Item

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


def report_no_target(a: argparse.Namespace, focus: set[Focus], keep: Keep) -> int:
    """PR も番号もない今のブランチの報告。GitHub には聞かず、ローカルのブランチだけ出す（gh も走らせない）。"""
    if a.switch:
        print("ブランチ: this では切り替えない（今のブランチのまま）")
        print()
    import catchup_local
    print(catchup_local.render_no_target())
    keep(_local_page)
    if focus:
        print()
        print(f"（{focus_words(focus)} の入力データは PR / issue のもの。今のブランチには PR がない）")
    return 0


def _local_page() -> Page:
    """今のブランチのページ。"""
    import catchup_page
    return catchup_page.page_local()


def report(a: argparse.Namespace, sink: Optional[Sink] = None) -> int:
    """端末の報告を出す。sink を渡すと、HTML の入力データを組んで入れる。"""
    keep: Keep = sink.keep if sink else lambda _build: None
    word, focus = split_words(a.words)
    target = catchup_fetch.resolve_target(word)
    if isinstance(target, Item):
        import catchup_item
        return catchup_item.report_item(a, target, focus, keep)
    return report_no_target(a, focus, keep)
