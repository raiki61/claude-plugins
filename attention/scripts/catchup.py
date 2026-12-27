#!/usr/bin/env python3
"""1 件の PR / issue について「前回自分が触ってから何が起きたか」を機械で取り切り、短く出す。

〈目的〉並行作業から戻ったときに「この作業のどこで止まっていたか」を思い出す。判定（次に何を
するか）はしない——それは読む人か /catchup の AI の仕事。

〈私が最後にしたこと〉このツールの中心は diff ではなく**自分の最後の痕跡**である。本文コメント・
レビュー・レビュースレッド・push を全部見て最も新しい自分の痕跡を「私が最後にしたこと」に置き、
その後に起きたことだけを並べる。自分がまだ一度も触っていないときは、自分に渡された時点
（レビュー依頼・assign・メンションのうち最も新しいもの）に落とし、それもなければ作成時に落とす。

〈依頼を探す範囲〉push は返事ではない。私宛の依頼を探す範囲は、最後の push ではなく最後の
**発言**（コメント・レビュー・スレッド）より後で切る。push で切ると、push の前に来ていた問いが
答えたことになって消える。

〈commit の主〉GitHub は commit の author をメールで人に結び付ける。結び付いていないメールで
commit していると author の login は空で、名前とメールだけが残る。ローカルの git config の user.email と
一致する commit は自分の push として扱う——これを怠ると、自分の push が「その後に起きたこと」に
他人の出来事として混ざり、「私が最後にしたこと」が実際より古くなる（実測: 個人メールで commit
している PR で 1 か月ずれた）。名前では照合しない（同名の他人の push を私にしてしまう）。照合に
使う config は実行した場所のものなので、一致しなかった結び付きなしの commit は末尾で申告する。

〈参照は出来事ではない〉他の PR / issue がこの番号を書いた（CrossReferenced）だけでは、この件の
状態は変わらない。時系列に混ぜると表示上限を食い、本当の出来事（コメント・レビュー）を押し出す。
「つながっている先」にだけ置く。

〈本文〉作者の本文は、末尾の入力データの先頭に全文（60 行まで。--full で全部）を出す。閉じる issue と、本文が
# で指す issue / PR（3 件まで）の本文の冒頭も添える——背景は Closes のない参照先に書いてあることが多い
（実測: 本文が「あわせて #1105」とだけ書く PR で、AI が gh issue view を自分で引いた）。戻るとき「何の PR か」も失われていて、題名と diff だけでは内容が分からない（実測: 28 file の
PR で、型の 1〜2 文と地図の 1 文だけでは初見に内容が読めなかった）。AI は本文と地図の先頭コメントから
「説明」（背景と課題・何をどう変えるか・使う側の変化）を書く。機械は要約しない。

〈末尾の入力データ〉行の要約は出さない。それは思い出す助けにならず、AI が要約すると実物と違う言葉に
なる。末尾に付けるのは実物の行の入力データ——指摘（相手の発言と head のその行）・CI（落ちた step の
ログ）・地図（置き場所・骨組み・配線）——で、**有れば出す、なければ出さない**。作者が私かどうかでは
出し分けない。このツールを呼ぶこと自体が、自分の PR でも中身を忘れている印だから（実測: 自分の PR で
ツリーが出ず、欲しかった）。焦点の語（指摘・地図・CI）は、その 1 つに絞る口。入力データでも判断はせず、行は
1 文字も変えない。

〈短さ〉既定の出力は画面 1 つに収める。全文が要るときだけ --full を付ける。長い抜粋を既定に
すると、思い出すためのツールが読み直しの作業になり、目的と衝突する。

〈ローカル〉戻るとき、会話の位置と一緒にローカルのブランチも失われている。--switch を付けると、該当ブランチ（PR は
head のブランチ、issue は名前に番号を持つローカルのブランチが 1 本のとき）へ git switch で切り替える。PR のブランチが
ローカルになければ、origin からその元を 1 本だけ fetch して git switch -c で作って切り替える（名前と追跡先は
gh pr checkout と同じ）。ローカルを変える操作はこの git switch と、その 1 本の fetch だけで、ローカルにあるブランチは
動かさない（pull・merge・stash・commit・gh pr checkout はしない）。切り替えた・切り替えなかった理由は見出しの
「ブランチ」の行に出し、切り替えた（または既に居た）ときは末尾に「ローカルのブランチ」のセクションが付く。切り替えない条件と
その実測は「該当ブランチへ切り替える」のセクションに。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import io
import json
import os
import sys
from collections.abc import Callable, Collection, Sequence
from typing import Any, Optional, cast

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import changeframe  # noqa: E402 — 変更の枠（--frame の 1 file）。/what-am-i-doing と共用
import filelang  # noqa: E402 — 枠の見出しの言語名
from kit import localgit  # noqa: E402 — ローカルの git（ブランチの tip の commit）
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/whose-turn と共用
from ghcli import gh  # noqa: E402 — gh を呼ぶ共通部。/whose-turn と共用
import catchup_html  # noqa: E402 — 報告を 1 枚の HTML に描く部品（--render と --setup）
# 下の catchup_*.py は、この入口が読む /catchup だけの部品（lib/ にある。役目ごとに分けた。向きは attention/tach.toml）
import catchup_fetch  # noqa: E402 — GitHub と git から読む口（GraphQL の取得・対象の決め方・gh と git の小さな呼び出し）
import catchup_node  # noqa: E402 — 取った PR・issue の型
import catchup_events  # noqa: E402 — 出来事の並び・私の最後の発言と、整形の補助
import catchup_judge  # noqa: E402 — 状態・誰のターンか・私への依頼の判定
import catchup_since  # noqa: E402 — 積まれている先・依頼先の候補・私の痕跡以降に変わった file
import catchup_body  # noqa: E402 — 本文（入力データ）
import catchup_map  # noqa: E402 — 変更の地図（入力データ）
import catchup_threads  # noqa: E402 — 指摘・CI（入力データ）
import catchup_switch  # noqa: E402 — 該当ブランチへ切り替える（--switch）
import catchup_local  # noqa: E402 — commit・範囲・PR のないブランチのローカルの報告
import catchup_text  # noqa: E402 — 端末の報告の文字
import catchup_page  # noqa: E402 — HTML の入力データ（--out のときに書き、--render が描く）
from catchup_code import Json, ReadLines  # noqa: E402
from catchup_fetch import Item, LocalRef  # noqa: E402
from catchup_node import Node, PullRequest  # noqa: E402
from catchup_pagetypes import Page  # noqa: E402

# Windows では stdio が locale 既定の code page になり(GitHub Actions windows-latest で
# cp1252 を実測。日本語 Windows なら cp932)、日本語の出力が UnicodeEncodeError で落ちる。
# 報告そのものが日本語なので、落ちるとツールが丸ごと使えない。UTF-8 に固定する
for _stream in (sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")


# 焦点の語。番号の後ろに付けると、末尾の入力データをその 1 つに絞る（付けなければ有るものを全部）。
# 内部のキー（threads / map / ci）そのものでも受ける——日本語の語だけだと英語で使う人が絞れない。
# 大文字小文字は問わない。表示は FOCUS_LABELS の日本語の語
FOCUS_LABELS = {"threads": "指摘", "map": "地図", "ci": "CI"}
FOCUS = {**{k: k for k in FOCUS_LABELS}, **{v.lower(): k for k, v in FOCUS_LABELS.items()}}


def split_words(words: Sequence[str]) -> tuple[str, set[str]]:
    """引数の語を (対象, 焦点の集合) に分ける。対象がなければ今のブランチ（this）。
    焦点だけを渡した `catchup 指摘` も、今のブランチの指摘として通る。"""
    focus: set[str] = set()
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


def focus_words(focus: Collection[str]) -> str:
    """焦点の内部 key（threads / map / ci）を人の語（指摘・地図・CI）に戻して「・」で繋ぐ。"""
    return "・".join(FOCUS_LABELS[k] for k in FOCUS_LABELS if k in focus)


def pick_tails(is_pr: bool, focus: Collection[str], has_threads: bool, has_red: bool) -> catchup_text.Tails:
    """末尾に付ける入力データを決める。有れば出す——地図は PR なら常に、指摘は人が
    入っている未解決スレッドが有れば、CI は赤が有れば。作者が私かどうかは見ない（このツールを呼ぶこと
    自体が、自分の PR でも中身を忘れている印）。焦点を付けたときはその入力データだけで、なくても出して
    「ない」と言わせる——黙って落とすと、絞った側が「出なかった」のか「なかった」のか分からない。
    issue には何もない。"""
    if not is_pr:
        return catchup_text.Tails()
    if focus:
        return catchup_text.Tails(map="map" in focus, threads="threads" in focus, ci="ci" in focus)
    return catchup_text.Tails(map=True, threads=has_threads, ci=has_red)


def _load_json(path: str, what: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as e:
        sys.exit(f"{what} {path} が読めない（{e.strerror or e}）")
    except ValueError as e:
        sys.exit(f"{what} {path} が JSON として読めない（{e}）")


def _load_data(path: str) -> Optional[Page]:
    """--render の入力データ。会話の話題（-）なら None。"""
    if path == "-":
        return None
    data = _load_json(path, "入力データ")
    if data is None:
        return None
    if (not isinstance(data, dict) or data.get("schema") != catchup_html.SCHEMA):
        sys.exit(f"入力データ {path} の形が違う（版 {catchup_html.SCHEMA} の catchup.py --out が書いたものを渡す。"
                 "走らせ直せば新しく書く）")
    return cast(Page, data)


def _data_head_reader(data: Optional[Page]) -> Optional[ReadLines]:
    """図や変更点が差分の外のファイルを指したら、PR の先頭の版から読む関数（ローカルに同じ commit が有れば git show、なければ
    GitHub）。PR でなければ None。"""
    if not data:
        return None
    owner, _, name = data["repo"].partition("/")
    oid = data["head"].get("oid")
    return catchup_fetch.head_reader(owner, name, oid) if owner and name and oid else None


def render_command(data_path: str, fields_path: str) -> int:
    """--render: 入力データ（--out が書いた JSON。会話の話題なら -）と AI のフィールドを雛形に流し込み、path と 1 行を出す。"""
    data = _load_data(data_path)
    fields: Json = _load_json(fields_path, "フィールドの JSON")
    read = _data_head_reader(data)
    errs = catchup_html.validate_fields(fields, need_title=data is None, data=data, read=read)
    if errs:
        print(f"フィールドの JSON {fields_path} を直す所が {len(errs)} 件ある:", file=sys.stderr)
        for e in errs:
            print("  - " + e, file=sys.stderr)
        return 2
    path, line = catchup_html.write_page(data, fields, read=read)
    print(path)
    print(line)
    print(catchup_html.open_in_vscode(path), file=sys.stderr)
    return 0


def setup_command(check: bool) -> int:
    code, lines = catchup_html.setup(check=check)
    print("\n".join(lines))
    return code


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="1 件の PR / issue について、前回自分が触ってから何が起きたかを出す")
    p.add_argument("words", nargs="*", metavar="対象 [焦点]",
                   help="対象は番号か PR / issue の URL、またはローカルの commit（sha・HEAD~2・タグ・ブランチ名。"
                        "GitHub は見ない）、または commit の範囲 A..B（2971ea2..HEAD・HEAD~4..HEAD。差は A の版と"
                        " B の版の間）。なければ（または this なら）今のブランチの "
                        "PR、それもなければブランチ名の番号を引く。末尾の入力データは有れば全部出る"
                        "（地図は PR なら常に、指摘は人が入っている未解決スレッドが有れば、CI は赤が"
                        "有れば）。焦点の語 指摘・地図・CI を後ろに付けると、その 1 つに絞る")
    p.add_argument("-R", "--repo", help="owner/repo（URL を渡すときは不要）")
    p.add_argument("--me", help="基準にする login（既定は gh の認証ユーザ）。指定すると、"
                   "ローカルの git config の user.email による commit の照合はしない")
    p.add_argument("--full", action="store_true",
                   help="発言と本文を全文で出す（本文の 60 行、閉じる issue の冒頭 12 行、指摘 10 件、"
                        "CI の赤 3 件の上限も外す）")
    p.add_argument("--limit", type=int, default=12,
                   help="その後に起きたことの表示件数（既定 12）")
    p.add_argument("--frame", metavar="path",
                   help="本体の報告を出さず、この file の変更だけを関数まるごとのコードブロックで全部出す（上限なし。"
                        "PR と commit で使える。ローカルの未コミットは what-am-i-doing.py --frame）")
    p.add_argument("--switch", action="store_true",
                   help="該当ブランチへ git switch で切り替える（PR は head のブランチ、issue は名前に番号を持つ"
                        "ローカルのブランチが 1 本のとき）。PR のブランチがローカルになければ origin からその 1 本だけ"
                        " fetch して作る（名前と追跡先は gh pr checkout と同じ）。追跡ファイルに未コミットが"
                        "あれば切り替えない。ローカルにあるブランチは動かさない（pull・stash・gh pr checkout はしない）。"
                        "this では何もしない")
    p.add_argument("--render", nargs=2, metavar=("入力データ.json", "フィールド.json"),
                   help="--out が書いた入力データ（会話の話題なら -）と AI が書いたフィールドの JSON を雛形に流し込み、"
                        "~/.cache/attention/catchup/<owner>-<repo>/<番号>.html を書いて index を組み直す。"
                        "出すのはページの path と 1 行の要約。フォーカスを取らずに開く拡張（--setup が入れる）で VS Code のウィンドウに開く（ATTENTION_CATCHUP_OPEN=0 なら開かない）")
    p.add_argument("--setup", action="store_true",
                   help="HTML を VS Code で見る準備（生きた窓・拡張 Simple HTML Viewer・フォーカスを取らずに開く拡張・Machine の設定 2 つ）を確かめ、"
                        "足りなければ入れて、見本を描いて開く")
    p.add_argument("--check", action="store_true", help="--setup と一緒に: 何も変えずに確かめて報告だけする")
    outfile.add_flag(p)
    return p


def _check_modes(a: argparse.Namespace) -> None:
    """一緒に使えない引数の組なら止める。"""
    if a.render and (a.words or a.setup or a.check):
        sys.exit("--render は入力データとフィールドの JSON の 2 つだけを取る（対象・--setup と一緒に使えない）")
    if a.setup and a.words:
        sys.exit("--setup は対象を取らない")
    if a.check and not a.setup:
        sys.exit("--check は --setup と一緒に使う（何も変えずに準備を確かめる）")


def main(argv: Optional[Sequence[str]] = None) -> int:
    a = parser().parse_args(argv)
    _check_modes(a)
    if a.render:
        return render_command(*a.render)
    if a.setup:
        return setup_command(a.check)
    return report_to_file(a) if a.out else report(a)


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


Keep = Callable[[Callable[[], Page]], None]  # 描く入力データを組む関数を受け取る（Sink.keep か、組まずに捨てる物）


def report_to_file(a: argparse.Namespace) -> int:
    """--out: 報告をファイルに書き、HTML の入力データも JSON に書く（--out のときだけ組む。組むのに gh と git を余分に呼ぶ）。"""
    sink = Sink()
    code = outfile.run_to_file(lambda: report(a, sink), "catchup")
    if sink.page:
        path = catchup_html.save_data(sink.page)
        print(f"描く入力データは {path} に書いた。フィールドの JSON を書いて catchup.py --render {path} <フィールドの JSON> で描く")
    elif sink.error:
        print(f"描く入力データを組めなかった（{sink.error}）。ページは描けない——報告のファイルを読んで端末で返す")
    return code


def report_rev(a: argparse.Namespace, rev: LocalRef, focus: set[str], keep: Keep) -> int:
    """commit か commit の範囲の報告。"""
    is_range = rev.kind == "range"
    if a.switch:
        print(f"ブランチ: {'commit の範囲' if is_range else 'commit '}には切り替える先がない（--switch は何もしない）")
        print()
    print((catchup_local.render_range if is_range else catchup_local.render_commit)(rev.ref, frame=a.frame, full=a.full))
    keep(lambda: (catchup_page.page_range if is_range else catchup_page.page_commit)(rev.ref))
    # 地図は commit にも出る（上で出した）。指摘・CI だけが PR / issue の入力データ。語は人の語で
    # （内部 key の threads / ci を出すと、スキルの文書のどの語にも結び付かない。実測）
    rest = focus_words(focus - {"map"})
    if rest:
        print()
        print(f"（{rest} の入力データは PR / issue のもの。commit にはない）")
    return 0


def report_no_target(a: argparse.Namespace, focus: set[str], pre_lines: Sequence[str], keep: Keep) -> int:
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
    print(catchup_local.render_no_target())
    keep(lambda: catchup_page.page_local(pre_lines=pre_lines))
    if focus:
        print()
        print(f"（{focus_words(focus)} の入力データは PR / issue のもの。今のブランチには PR がない）")
    return 0


def report_frame(frame: str, item: Item) -> int:
    """PR の 1 file の変更だけを、関数まるごとのコードブロックで出す（--frame）。地図の 1 file の上限で切れた続きを見るための口。"""
    # 本体の報告は組まないので、gh は base と head の 2 値を取る 1 回（とローカルに commit がないときの
    # pr diff）だけ——本体の GraphQL（発言・レビュー・スレッド・commit・timeline）は要らない
    owner, name, num, _ = item
    got = catchup_fetch.gh_try("pr", "view", str(num), "-R", f"{owner}/{name}", "--json", "baseRefOid,headRefOid")
    if got is None:
        sys.exit("--frame は PR でだけ使える（issue には diff がない）。PR なら gh pr view が失敗した")
    wide, note = catchup_map.pr_function_diff(owner, name, catchup_node.read_ends(got),
                                              lambda: catchup_fetch.gh_pr_diff(owner, name, num))
    if wide is None:
        sys.exit("diff が取れない（gh pr diff が失敗した）")
    info = changeframe.framed_diff(wide).get(frame)
    if not info:
        sys.exit(f"{frame} はこの PR の変更にない（改名だけの file も含む。path はリポジトリのルートからの相対）")
    print(f"    === {frame} " + ("（新規）" if info.new else f"（{changeframe.JUMP_NOTE}）")
          + (f"（{note}）" if note else "") + filelang.lang_tag(frame))
    print("\n".join(changeframe.frame_lines(frame, info, cap=None)))
    return 0


def report(a: argparse.Namespace, sink: Optional[Sink] = None) -> int:
    """端末の報告を出す。sink を渡すと、HTML の入力データを組んで入れる（--frame では組まない）。"""
    keep: Keep = sink.keep if sink and not a.frame else lambda _build: None
    word, focus = split_words(a.words)
    target = catchup_fetch.resolve_target(word, a.repo)
    pre_lines: list[str] = []  # ブランチ名で切り替えた・切り替えなかったの行（見出しに足す）
    if isinstance(target, LocalRef) and target.kind == "branchname":
        pre_lines, resolved = report_branch_name(a, target.ref, keep)
        if resolved is None:
            return 0
        target = resolved
    if isinstance(target, Item):
        return report_frame(a.frame, target) if a.frame else report_item(a, target, focus, pre_lines, keep)
    if target.kind == "none":
        return report_no_target(a, focus, pre_lines, keep)
    return report_rev(a, target, focus, keep)


def report_branch_name(a: argparse.Namespace, branch: str, keep: Keep) -> tuple[list[str], Optional[catchup_fetch.Target]]:
    """ブランチ名で呼ばれたとき。原則 1: 指定があればそこへ切り替えてから追いつく。切り替えられたら this と同じに解く。
    切り替えられなければ、そのブランチの PR が有れば PR として（ローカルのセクションはなし）、なければブランチの tip の commit として
    出す。戻り値は (見出しに足す行, 解いた対象)。tip の commit として出し終えたら、解いた物は None。"""
    pre_lines, on = catchup_switch.switch_to_branch(branch) if a.switch else (
        ["ブランチ: --switch を付けていないので切り替えない（今のブランチのまま）"], False)
    if on:
        return pre_lines, catchup_fetch.resolve_target("this", a.repo)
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
    print(catchup_local.render_commit(oid, frame=a.frame, full=a.full))
    keep(lambda: _tip_page(oid, pre_lines))
    print()
    print(f"（切り替えていないので、ブランチ {branch} の tip の commit として出した。ブランチ全体の差は切り替えてから this で）")
    return pre_lines, None


def _tip_page(oid: str, pre_lines: Sequence[str]) -> Page:
    """ブランチの tip の commit のページ。切り替えなかった訳の行をローカルのセクションに残す。"""
    page = catchup_page.page_commit(oid)
    page["local"] = "\n".join(ln.strip() for ln in pre_lines)
    return page


def report_item(a: argparse.Namespace, item: Item, focus: set[str], pre_lines: Sequence[str], keep: Keep) -> int:
    """PR か issue 1 件の報告。"""
    me = a.me or gh("api", "user", "--jq", ".login").strip()
    node = catchup_fetch.fetch(item.owner, item.name, item.number)
    branch_lines, on_branch = _switch_first(a, item, pre_lines, node)
    r = build_report(a, me, item, node, focus)
    print(catchup_text.render(r, branch_lines))
    pr = node if isinstance(node, PullRequest) else None
    read_lines = catchup_fetch.head_reader(item.owner, item.name, pr.head_oid) if pr and r.tails.threads else None
    failures, ci_more = catchup_threads.ci_failures(pr, item.owner, item.name, full=a.full) if pr and r.tails.ci else ([], 0)
    tails = [catchup_body.render_body(node, a.full, functools.partial(catchup_body.fetch_ref, item.owner, item.name))]
    if pr:
        tails += _pr_tails(r, pr, item, read_lines, (failures, ci_more))
    local_text = _local_text(item, on_branch, pr)
    if local_text:
        tails.append(local_text)  # GitHub にないローカルの状態は最後
    keep(lambda: catchup_page.page_item(
        r, item.owner, item.name, failures=failures, ci_more=ci_more, read_lines=read_lines,
        local_text="\n".join([ln.strip() for ln in branch_lines] + ([local_text] if local_text else []))))
    if not pr and focus:
        tails.append("（issue には地図・指摘・CI の入力データはない）")
    for t in tails:
        print()
        print(t)
    return 0


def build_report(a: argparse.Namespace, me: str, item: Item, node: Node, focus: Collection[str]) -> catchup_text.Report:
    """報告の材料を、残りの取得まで済ませて揃える。"""
    # 他人を基準にするときは、ローカルの git config はその人のものではないので照合しない
    my_email = "" if a.me else catchup_fetch.local_email()
    ev, refs, unlinked = catchup_events.collect_events(node, me, my_email)
    anchor, anchor_kind = catchup_events.find_anchor(ev, me)
    stacked, since = stacked_and_since(item, node, anchor if anchor_kind == "mine" else None) \
        if isinstance(node, PullRequest) else ((), None)
    return catchup_text.Report(
        node, me, ev, refs, unlinked, anchor, anchor_kind, full=a.full, limit=a.limit, caps=catchup_text.collect_caps(node),
        tails=pick_tails(isinstance(node, PullRequest), focus, bool(catchup_judge.unresolved_threads(node, me)),
                         bool(catchup_judge.check_state(node)[0])),
        stacked=stacked, since=since)


def _pr_tails(r: catchup_text.Report, pr: PullRequest, item: Item, read_lines: Optional[ReadLines],
              ci: tuple[Sequence[catchup_threads.Failure], int]) -> list[str]:
    """PR の末尾の入力データ。並びは、私が動く入力データ（指摘・CI）→ 読み直す入力データ（地図）。read_lines は指摘を出す
    ときだけ渡す（ほかは None）。ci は ci_failures の戻り値。"""
    tails = []
    if read_lines:
        differ = catchup_threads.since_differ(item.owner, item.name, pr.head_oid)
        tails.append(catchup_threads.render_threads(pr, r.me, read_lines, full=r.full, diff_since=differ))
    if r.tails.ci:
        tails.append(catchup_threads.render_ci(pr, *ci))
    if r.tails.map:
        tails.append(catchup_map.render_map(pr, item.owner, item.name))
    return tails


def _switch_first(a: argparse.Namespace, item: Item, pre_lines: Sequence[str], node: Node) -> tuple[list[str], Optional[str]]:
    """--switch のとき、PR のブランチへ切り替える。戻り値は (見出しに足す行, 切り替えた先のブランチ名か None)。"""
    # 切り替えるのは render より前——地図の「同じ階層の既存」はローカルの HEAD から数えるので、切り替えた後のブランチで描く。
    # this で呼んだときは今のブランチが対象なので何もしない
    # ブランチ名で切り替えた（または切り替えられなかった）行は見出しに足す。PR のブランチへの switch は重ねない
    if a.switch and not pre_lines:
        return (["ブランチ: this では切り替えない（今のブランチのまま）"], None) if item.via \
            else catchup_switch.switch_branch(item.owner, item.name, item.number, node)
    return list(pre_lines), None


def _local_text(item: Item, on_branch: Optional[str], pr: Optional[PullRequest]) -> str:
    """ローカルの状態のセクション。this で呼んだか、--switch でこの件のブランチに居るときだけ（ほかは空の字）。"""
    if not (item.via or on_branch):
        return ""
    return catchup_local.render_local(
        item.number if item.via == "branch" else None,
        "this で呼んだので出す" if item.via else "--switch でこの件のブランチをチェックアウトしているので出す",
        pr_head=pr.head_oid if pr else None, derived_kind="PR" if pr else "issue")


def stacked_and_since(item: Item, node: PullRequest, mine: Optional[catchup_events.Moment],
                      ) -> tuple[Optional[Sequence[catchup_node.StackedPr]], Optional[catchup_since.Since]]:
    """積まれている先と、私の痕跡（mine）以降に変わった file。戻り値は (stacked, since)。
    積まれている先（gh 1 回）と私の痕跡以降に変わった file（git 1 回か gh 数回）は独立で、どちらも
    本体の前に要る。直列だと足し算の待ちになるので、片方を裏で走らせる。私の痕跡がない（渡された
    だけ・作成時）なら基準がないので後者はない"""
    owner, name, _, _ = item

    def commit_files(sha: str) -> Optional[str]:
        return catchup_fetch.gh_try("api", f"repos/{owner}/{name}/commits/{sha}", "--jq", catchup_since.COMMIT_FILES_JQ)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        job = ex.submit(catchup_since.fetch_stacked, owner, name, node)
        since = catchup_since.collect_since(
            node, mine, functools.partial(catchup_since.since_files_git, owner, name), commit_files) if mine else None
        return job.result(), since


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:  # noqa: BLE001 — 想定外は 2 で落とす（1 は「見つからない」に使う）
        sys.exit(f"catchup.py が想定外の例外で停止: {type(e).__name__}: {e}")
