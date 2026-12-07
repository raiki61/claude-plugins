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
stop は review_report.py の STOP_KEYS のキー（"premise_escalate"・"work_exhausted"）で、人向けの文から拾わせない——文言を直すと読む側の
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

import json
import os
import sys

# 検証器 4 本が共有する土台（隣の record_common）。**`sys.path[0]` に頼らない**——
# importlib でパスから読み込まれる場でも効くように、自分の在り処から明示で足す。
import pathlib  # noqa: E402
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E402
from record_common import fail, print_list, run, utf8_output  # noqa: E402

# 出力を UTF-8 にするのは部品の import より前——部品は import の時に表を組み、壊れていれば日本語の診断を出して 2 で落ちる。
# 後ろに置くと、cp932 などのコンソールでその診断が書けずに exit 1 に化ける（理由は record_common.utf8_output）
utf8_output()

# 中身は 3 つのモジュールに分けてある（分け方と理由は convergence-loops/docs/scripts.md）: 語彙の表と述語（review_rules）・
# 記録の不正（2）に倒す検査（review_checks）・阻害要因（1）と履歴の出力（review_report）。このファイルは入口と順番だけを持つ。
from review_checks import load_dir, question_origins_exist, stuck_unlisted, validate_against  # noqa: E402
from review_report import (  # noqa: E402
    blockers, bullet, carry_summary, history, print_blockers, round_accounting, scalar_changes,
)
from review_rules import ASKING  # noqa: E402

_stop = None   # main が決めた止める訳のキー（--json の stop に出す）


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        fail(f"引数は記録のディレクトリ 1 個（受け取った数: {len(sys.argv) - 1}）")
    if not os.path.isdir(sys.argv[1]):
        fail(f"{sys.argv[1]}: ディレクトリでない（記録は round-<N>.json をまとめた"
             "ディレクトリごと渡せ。ファイル 1〜2 個を渡す入口は消した——"
             "隣り合う 1 ラウンドしか見ないので、1 ラウンド書かずに飛ばすだけで"
             "defer 台帳と過去の [block] の縛りが外れた）")

    rounds = load_dir(sys.argv[1])
    rec = rounds[-1]
    prev = rounds[-2] if len(rounds) > 1 else None
    ledger = {}
    # 連鎖と台帳は隣り合う全ての組で突合する（履歴の途中で壊れていても最新だけ見ると通る）。
    # 台帳は**代入でなく累積**する。組ごとに置き換えると隣の 1 ラウンドしか残らず、
    # 1 ラウンド記録から落とすだけで再審の縛りが消える（手順書は全ラウンドの和と書いている）。
    question_origins_exist(rounds[0], ledger)
    for a, b in zip(rounds, rounds[1:]):
        ledger = validate_against(b, a, ledger)
        question_origins_exist(b, ledger)

    print_list("増えた scalar（阻害要因ではない。相殺する削除があるか R1 に見せろ）:", scalar_changes(rec, prev), bullet)
    print_list("持ち越し（機械は中身を見ない。古いものほど、見直す理由が無いかを疑え）:", carry_summary(rec), bullet)

    if rec["questions"]:
        print("問いの台帳（人に聞く候補。載せた周には聞かない——次の周の judge が再審する。"
              "目的の内側でないかは R1 が監査）:")
        for q in rec["questions"]:
            tag = {"held": "未決", "escalate": "人へ", "decided": "ループが決めた（欠陥は残存）",
                   "resolved": "ループが決めた"}[q["status"]]
            tail = q["reason"] if q["status"] in ASKING else q["resolution"]
            print(bullet(f"[{tag}] {q['kind']}: {q['key']} — {tail}"))

    # `if rounds:` は書かない——`load_dir` が空なら fail するので恒真だった。
    print_list(f"履歴（round 1〜{rec['round']}。P2 の judge に渡せ。機械は解釈しない）:", history(rounds, sys.argv[1]), bullet)

    # **落とすのは、直すのに要るものを出し切ってから。** 他の exit 2 の経路は印字より前に在るが、
    # この 1 本だけは「どのキーが 3 周続いたか」を履歴で見ないと直しようがない。印字の前に
    # 落としていたとき、この 1 行以外の診断が何も出なかった。
    for n, k in stuck_unlisted(rounds):
        fail(
            f"round {n}: 同じ [block] が 3 ラウンドの記録に続けて在る（2 ラウンド連続の残存＝stuck）のに"
            f"問いの台帳に無い: {k}（処方の誤りか設計の問題かを judge に振り分けさせ、stuck か fork として載せろ）"
        )

    prev_blocks = {
        u["key"] for r in rounds[:-1] for u in r["units"] if u["label"] == "block"
    }
    found = blockers(rec, prev, ledger, prev_blocks)
    if prev is not None:
        here = {u["key"] for u in rec["units"]}
        print_list("前ラウンドの defer で今ラウンドの記録に無いキー（台帳には残る。最終報告に載せろ）:",
                   [k for k in ledger if k not in here], bullet)
        # **機械はこれを数えない**——一覧は判定でなく P2 の judge への入力である（数えられない
        # 理由の 2 通りの検討は手順書 P2「履歴との突合」が持つ。ここに写すと片方が腐る）。
        print_list("過去のラウンドの [block] で今ラウンドの記録に無いキー"
                   "（直ったのか、記録から落ちたのかは機械には見えない。P2「履歴との突合」でルーターに掛けろ）:",
                   [k for k in sorted(prev_blocks) if k not in here], bullet)

    accounting = round_accounting(prev)
    global _stop
    _stop = print_blockers(found, accounting, rec, sys.argv[1])
    # 台帳に未決が残っていれば、人が決めることは残っている。**exit 0 と exit 1 の両方で言う**
    # ——「聞く時」の 3 分岐は帰属する阻害が在るときにしか通らないので、`thrash` / `split` /
    # `rule` のように出どころで手を止めない問いだけが残る周も、阻害要因が 0 の周も、台帳が
    # 黙ったまま終わっていた（同梱の雛形 3 周がまさにその形だった）。数え直しを片側にだけ
    # 置くと、同じ非対称がそのまま戻る。
    open_q = [q for q in rec["questions"] if q["status"] in ASKING]
    if open_q:
        to_human = sum(1 for q in open_q if q["status"] == "escalate")
        print(f"台帳に未決の問いが {len(open_q)} 件（うち人へ {to_human} 件）——"
              "阻害要因の有無に依らず、最終報告の冒頭に載せろ。")
    if found or accounting:
        sys.exit(1)
    print(
        "機械で見つけられる阻害要因は、今ラウンドにも前ラウンドにも無い（連続 2 ラウンド）。"
        "**これは収束の宣言ではない**——記録に載らない懸念の有無と、持ち越しが古すぎないかは人が見ろ。"
    )


def _run_json():
    """--json の口。人向けの文は捕まえて text に入れ、止める訳はキーで stop に入れる。exit 2（記録が不正）でも、それまでに
    出した文を落とさない（落とす前に診断を出し切る main の約束を、JSON の口でも保つ）"""
    import contextlib
    import io
    buf, code = io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(buf):
            run(main)   # **終了コードの契約を担保する例外境界**は record_common.run
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 2)
    print(json.dumps({"exit": code, "stop": _stop if code == 1 else None, "text": buf.getvalue()}, ensure_ascii=False))
    sys.exit(code)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--json"]:
        del sys.argv[1]
        _run_json()
    run(main)
