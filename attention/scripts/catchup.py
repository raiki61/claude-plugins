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
import io
import os
import sys
from collections.abc import Sequence
from typing import Optional

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/whose-turn と共用
# 口ごとの本体（報告は catchup_report、--render は catchup_render、--setup は catchup_html）は、その口で呼ばれたときだけ main が読む

# Windows では stdio が locale 既定の code page になり(GitHub Actions windows-latest で
# cp1252 を実測。日本語 Windows なら cp932)、日本語の出力が UnicodeEncodeError で落ちる。
# 報告そのものが日本語なので、落ちるとツールが丸ごと使えない。UTF-8 に固定する
for _stream in (sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")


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
        import catchup_render
        return catchup_render.render_command(*a.render)
    if a.setup:
        return _setup(a.check)
    import catchup_report
    return catchup_report.report_to_file(a) if a.out else catchup_report.report(a)


def _setup(check: bool) -> int:
    import catchup_html
    code, lines = catchup_html.setup(check=check)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:  # noqa: BLE001 — 想定外は 2 で落とす（1 は「見つからない」に使う）
        sys.exit(f"catchup.py が想定外の例外で停止: {type(e).__name__}: {e}")
