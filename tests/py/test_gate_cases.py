"""gates のフックの、手順の長い振る舞いのケースの台本を起動する表: ローカルの文書の読み・ブランチのゲート・works-dispatch の送り・
Python を選ぶ入口・判定表。1 回の起動の答えだけを見る投稿のゲートの表は test_coldread_*.py。

読み手は台本の中で差し替え、呼ばれた回数と渡った依頼文をファイルに残させて数える（指摘を返すかだけを見ると、読まずに通す形も緑になる）。
"""
import pathlib
import typing

import pytest
from case_scripts import PYTHON, Row, check, rows
from gate_hook import REPO


def bench(name: str, was: str, want: str) -> list[typing.Any]:
    """リポジトリのルートと、まだ無い作業の置き場を渡して起動する台本の行"""
    return rows("tests/coldread-%s-case.py" % name, (was, (str(REPO), "«WORK»"), want))


CASES = [
    *rows("tests/gates-run-python-case.sh",
          ("gates run-python.sh: python3 が要る版に足りず、版の付いた名前（python3.10）が起きるなら、それを選ぶ", ("versioned", PYTHON), "PICKED"),
          ("gates run-python.sh: python3 が起きて要る版なら、版の付いた名前が在っても python3 を選ぶ（今の機械で選ぶ物を変えない）", ("order", PYTHON), "PICKED"),
          ("gates run-python.sh: 起きる Python が無ければ、試した物と、入れ方と PATH の直し方を出して 1 で終わる", ("none", PYTHON), "入れた場所を PATH に足す", 1)),
    *rows("tests/coldread-table-case.py", ("判定表の全項目が効いている", "", "TABLE_OK")),
    *bench("docs-gate", "coldread のローカルの文書: 文書だけを記録し、ターンの終わりに 1 本 1 回だけ投稿と同じ依頼文で読み、親には指摘をファイルに書いて短い知らせだけを返す",
           "DOCS_GATE_OK"),
    *bench("docs-told", "coldread のローカルの文書: 前に返した、変わっていない文への詰まりで書き手を呼び起こさず、新しい文・書き換えた文・引いた字の無い詰まりは返す",
           "DOCS_TOLD_OK"),
    *bench("dispatch-send", "coldread: works-dispatch のタスク・足し・結果報告は止めず、結果報告の持ち主への問いだけを読み、送った要約をターンの終わりに読み直さない",
           "DISPATCH_SEND_OK"),
    *bench("docs-claim", "coldread のローカルの文書: 待ちの一覧を読み終えてから消し、切られた読みを次の終わりに読み直し、丸 1 日残った読みかけの中身は忘れて、ほかの会話が書いたら読む",
           "DOCS_CLAIM_OK"),
    *bench("log-bound", "coldread: 記録が上限を超えたら .1 に替えて書き始め、末尾の行の読みは途中の欠けた行を捨てる",
           "LOG_BOUND_OK"),
    *bench("docs-bash", "coldread のローカルの文書: Bash が書いた文書を git の変更一覧の差と書き込み先の静的な読みで拾い、MCP の書くツールの path も拾う",
           "DOCS_BASH_OK"),
    *bench("docs-git", "coldread のローカルの文書: リベース・merge・checkout で入った文書は拾わず、同じコマンドで書いて commit した文書は拾う",
           "DOCS_GIT_OK"),
    *bench("docs-agent", "coldread のローカルの文書: 書いた役ごとに記録し、サブエージェントの分はその役の終わりに読んで全文をその役に返し、親の Stop は読まない",
           "DOCS_AGENT_OK"),
    *bench("docs-siblings", "coldread のローカルの文書: 並べたサブエージェントの Bash が走る間にほかのサブエージェントが書いた文書は、その Bash の役に載せず、書いた役に載せる",
           "DOCS_SIBLINGS_OK"),
    *bench("docs-focus", "coldread のローカルの文書: 前から在る文書は書き換えたセクションと冒頭だけを読ませ、新しい文書は全体を読ませ、生成物の印の付いた文書は読まない",
           "DOCS_FOCUS_OK"),
    *bench("docs-race", "coldread のローカルの文書: 読みの最中に同じ中身が記録し直されても、次の終わりの読みは読み直さず、読めなかった中身は次の終わりにまた読む",
           "DOCS_RACE_OK"),
    *bench("docs-branch", "coldread のブランチのゲート: メインブランチとの分かれ目からブランチが書いた文書だけを読み、同じブランチの打ち直しは前の回から変えた所だけを読んで前の詰まりは問い直し、詰まりで止め、推測だけなら通し、同じ依頼文は読み直さず、読めなければ止め、語の置き換えだけの行は数えず、メインブランチに前に在った版へ戻しただけの文書は読まない",
           "DOCS_BRANCH_OK"),
    *bench("docs-branch-land", "coldread のブランチのゲート: 束で重ねた一時の場所では乗った部署の文書を作業ツリーから読み、--land の環境変数(読む commit・控えの鍵・帰属のブランチ)を推し量りより先に使い、読む commit が HEAD の祖先でなければ 2 で止める",
           "DOCS_BRANCH_LAND_OK"),
    *bench("docs-tmp", "coldread のローカルの文書: 一時の置き場とキャッシュの置き場の下の git の外のファイルは読まず、git の中と置き場の外は読む",
           "DOCS_TMP_OK"),
]


@pytest.mark.parametrize("row", CASES)
def test_gate(row: Row, tmp_path: pathlib.Path) -> None:
    # 台本の中の読み手の代役は、起動する Python と、答えを組む coldread-reply.py を環境から取る
    reader = {"CR_PY": PYTHON, "CR_REPLY_PY": (REPO / "tests" / "coldread-reply.py").as_posix()}
    check(row._replace(args=tuple(arg.replace("«WORK»", str(tmp_path / "work")) for arg in row.args)), **reader)
