#!/usr/bin/env python3
"""レビューループのラウンド記録を検証し、収束を妨げているものを列挙する。

**このツールは不合格しか宣言しない。** 「阻害なし」は収束の宣言ではなく、機械で
見つけられる阻害要因が無いという意味にすぎない。収束を宣言するのは人。

守備範囲は、明示返答を要求するフィールドが埋まっているか（素材・R1〜R4 の verdict）と、
前ラウンドとの突合（連続 2 ラウンド・持ち越しの連鎖・defer 台帳・残存 [block]）。
フィールドが空なら検証エラーで落ちる——約束を守ったかを、守ると書くのでなく確かめられる
形にするのが目的。**確かめられるのは形だけで、中身は機械が保証しない**——`false` / `0` / `[]`
のような縮退値も、`[nit]` 1 件だけの units も、フィールドとしては埋まっている。中身を見る目は judge と
R1 で、ここではない。記録に載らない懸念の有無も今も人が見る。

使い方:
    python3 review-record.py [--json] <記録のディレクトリ>

`--json` を付けると、標準出力に JSON の 1 個だけを出す（プログラムが読む口）:
`{"exit": <終了コード>, "stop": <止める訳のキー か null>, "text": <付けないときに出す人向けの文>}`。
stop は review_report.py の print_blockers が返す Blocked の stop（"premise_escalate"・"round_limit"・"work_exhausted"）で、人向けの文から拾わせない——文言を直すと読む側の
行き先が黙って変わる（docs/standards/machine-readable-values.md の決まり 1）。終了コードと stderr は付けないときと同じ。

**入口はこれ 1 つ。** 以前はファイル 1〜2 個を渡す入口も在ったが、隣り合う 1 ラウンドしか
見ないので、**1 ラウンド書かずに飛ばすだけで defer 台帳と過去の [block] の縛りが外れた**。手順書は
最初からディレクトリ渡ししか教えておらず、検査だけがその入口を生かしていた。

ディレクトリを渡すと `round-<N>.json` を全部読み、最新を今ラウンドとして検証・突合した
うえで、**全ラウンドの履歴**（キーごとの判定の推移・直したのに再出現した回数・
問いの台帳の推移・scalar の推移）を出す。履歴は P2 の judge に渡す入力で、人には最終
報告の冒頭で見せる——同じ指摘が毎回来る理由（コードか・レビュアーか・規約か）も、
露呈の回収で目的の外へ膨らんでいることも、数周して初めて見える傾向で、隣のラウンドと
だけ比べる形では誰にも見えなかった。

**問いの台帳**（`questions`）は人に聞く候補の置き場で、**載せた周には聞かない**。次の周の
judge が、その周の材料と独立再導出（台帳を見ずに同じ欠陥を採点した目が、同じ岐路を立てたか）で
再審し、答えた・自明・まだ・人でないと決められない、に振り分ける。機械が縛るのは——前の周の
保留（held / escalate）が黙って消えないこと、保留の出どころ（origin と depends）が記録に実在
すること、同じ [block] が 2 ラウンド連続で残ったら未決の stuck か fork で台帳に載っていること、
人の起動待ちの素材と人に諮る verdict が台帳に載っていること、そして阻害要因を「保留の問いに
帰属する」と「しない」に分けて、**前の周から持ち越した**保留にだけ帰属を認め、帰属する阻害が
在って帰属しない阻害が 0 なら「答え無しに進める仕事は無い——ここで止めて聞け」と出すこと
（前提不成立が escalate で確定したときだけは、件数に依らず先に出す）。**人に聞く時を writer が
数えない**ためのツール。

**ただし機械が塞ぐのは 1 周で通る経路だけである。** 帰属の述語は記録の `origin` / `depends` と
いう自己申告で、機械には writer と judge の区別が見えない——2 周かければ、1 周目に出どころを
持たない問いを 1 件置いておくだけで帰属を作れる（実測で再現した）。2 周目以降の正しさを支えるのは
**台帳を書くのが judge であることと、R1 が台帳を監査すること**の 2 枚であって、ここではない。
この主張を広く書いていたとき、3 周にわたって「機械側の入口を 1 つずつ塞ぐ」処方が当てられ、
毎周べつの入口から同じ逃げ道が通った。**塞ぐべきは入口ではなく主張の側だった。**

初回ラウンド（N=1）は「前ラウンドの記録が無い」が阻害要因として 1 件返る（収束は連続
2 ラウンドの比較を要するので、初回が 0 になることはない。初回に阻害が無ければ、2
ラウンド目で連続 2 ラウンドが成立する）。

**暴走ガード**: 今ラウンドの番号が上限（review_rules.RUNAWAY_ROUNDS）以上で収束していなければ、止める合図を出す（`--json` の
stop は "round_limit"）。上限を越えた周の記録は不正（2）にせず、阻害要因の有無で 0 / 1 を返したうえで越えたことを知らせる
（訳は RUNAWAY_ROUNDS の注記）。

終了コード:
    0  阻害要因なし——今ラウンドにも前ラウンドにも無い（連続 2 ラウンド。収束の宣言ではない）
    1  阻害要因あり
    2  記録が不正（フィールドの欠落・値の不正・読めない・引数が違う）——1 と取り違えるな

**1 は「記録は読めたが収束を妨げるものがある」だけに使う。** 読めなかった・引数が
違ったといった計測不成立を 1 に混ぜると、非収束と区別が付かず、記録を直せば済む
状態が「まだ直っていない」と読まれて収束を永久に宣言できない。Python の未処理例外は
exit 1 なので、**例外を素通しした時点でこの契約は破れる。**

**この契約を担保するのは末尾の例外境界 1 つだけ。** 個々の型検査は診断メッセージを
具体的にするために在るのであって、契約の保証ではない——起きうる不正値を列挙する方式は
列挙の完了が原理的に保証されず、実際に列挙を 5 本足した直後に同じファイル内で 2 箇所
（`status` / `key` が unhashable な場合）と `scalars`・深いネストの JSON が漏れた。
検査を足すときは境界に頼れ。**列挙を増やして塞いだつもりになるな。**

検証を JSON Schema で宣言せず手書きにしてあるのは 2 点の理由による。①検証の半分は
ラウンド間の突合（`base` 一致・`round` 連番・持ち越しの連鎖・defer 台帳・scalar の
増分）で、**単一ドキュメントに閉じないので Schema では原理的に表現できない**。
②`jsonschema` の導入は pip を要し、README が必須の依存に挙げるのは git・Python・bash
だけで、pip で入れる物は無い——そこと正面から衝突する。入れても①は
手書きのまま残るため、依存だけが増える。`research-loop.md` が Schema の語彙を使うのは、
あちらの検証をハーネスが持っているため。
"""

import os
import sys

# 検証器が共有する土台（隣の record_common）。**`sys.path[0]` に頼らない**——
# importlib でパスから読み込まれる場でも効くように、自分の在り処から明示で足す。
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from cli_base import utf8_output  # noqa: E402
from record_common import fail, run  # noqa: E402
from record_types import RecordDir, StopKey  # noqa: E402

# 出力を UTF-8 にするのは部品の import より前——部品は import の時に表を組み、壊れていれば日本語の診断を出して 2 で落ちる。
# 後ろに置くと、cp932 などのコンソールでその診断が書けずに exit 1 に化ける（理由は cli_base.utf8_output）
utf8_output()

# 中身は 6 つのモジュールに分けてある（分け方と理由は convergence-loops/docs/structure.md）: 語彙の表と述語（review_rules）・
# 記録の不正（2）に倒す検査（1 周の形は review_checks、周をまたぐ突合は review_across）・
# 阻害要因（1）の数え方（review_blockers）・周をまたぐ推移（review_history）・出力（review_report）。このファイルは入口と順番だけを持つ。
from review_across import check_across_rounds, require_stuck_listed  # noqa: E402
from review_blockers import blockers, past_block_keys, round_accounting  # noqa: E402
from review_checks import load_dir  # noqa: E402
from review_report import Blocked, over_limit, print_blockers, print_context, print_gone_keys, print_open_questions  # noqa: E402


def review(args: list[str]) -> Blocked | None:
    """記録のディレクトリを検べて人向けの文を出し、収束を妨げるものが在ったか（無ければ None）を返す。記録の不正（2）は fail がその場で終わらせる"""
    where = _record_dir(args)
    rounds = load_dir(where)
    rec = rounds[-1]
    prev = rounds[-2] if len(rounds) > 1 else None
    ledger = check_across_rounds(rounds)
    print_context(rounds, where)
    require_stuck_listed(rounds)
    prev_blocks = past_block_keys(rounds)
    found = blockers(rec, prev, ledger, prev_blocks)
    print_gone_keys(rec, prev, ledger, prev_blocks)
    blocked = print_blockers(found, round_accounting(prev), rec, where)
    print_open_questions(rec)
    if blocked is not None:
        return blocked
    print(
        "機械で見つけられる阻害要因は、今ラウンドにも前ラウンドにも無い（連続 2 ラウンド）。"
        "**これは収束の宣言ではない**——記録に載らない懸念の有無と、持ち越しが古すぎないかは人が見ろ。"
        + over_limit(rec)
    )
    return None


def _exit_code(blocked: Blocked | None) -> int:
    """記録が読めたときの終了コード"""
    return 0 if blocked is None else 1


def _record_dir(args: list[str]) -> RecordDir:
    """引数から記録のディレクトリを取る"""
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        fail(f"引数は記録のディレクトリ 1 個（受け取った数: {len(args)}）")
    if not os.path.isdir(args[0]):
        fail(f"{args[0]}: ディレクトリでない（記録は round-<N>.json をまとめた"
             "ディレクトリごと渡せ。ファイル 1〜2 個を渡す入口は消した——"
             "隣り合う 1 ラウンドしか見ないので、1 ラウンド書かずに飛ばすだけで"
             "defer 台帳と過去の [block] の縛りが外れた）")
    return RecordDir(args[0])


def review_as_json(args: list[str]) -> int | str | None:
    """--json の口。人向けの文は捕まえて text に入れ、止める訳はキーで stop に入れて、終了コードを返す。exit 2（記録が不正）でも、
    それまでに出した文を落とさない（落とす前に診断を出し切る review の約束を、JSON の口でも保つ）"""
    import contextlib   # この口だけが使う（cli_base.py の頭と同じ訳）
    import io
    import json
    buf = io.StringIO()
    code: int | str | None
    stop: StopKey | None = None
    try:
        with contextlib.redirect_stdout(buf):
            blocked = run(review, args)
        code = _exit_code(blocked)
        stop = None if blocked is None else blocked.stop
    except SystemExit as e:   # fail が 2 で終わらせた
        code = e.code
    print(json.dumps({"exit": code, "stop": stop, "text": buf.getvalue()}, ensure_ascii=False))
    return code


def main(argv: list[str]) -> int | str | None:
    if argv[:1] == ["--json"]:
        return review_as_json(argv[1:])
    return _exit_code(run(review, argv))   # **終了コードの契約を担保する例外境界**は record_common.run


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
