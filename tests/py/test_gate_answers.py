"""gates のフックが書き手と持ち主に見せる文の全体を、承認済みの写し（__snapshots__/test_gate_answers.ambr）と比べる試験。

答えの種類ごとに 1 件だけ置く。決め（止める・通す）と理由の一部を多くの入力で見るのは表の試験（test_coldread_*.py・test_destgate.py）で、
全部の行を写しにすると、共通の文を 1 語直すたびに百件の写しが変わり、読まずに承認することになる。
文を直したら、CI の赤が出す差分を読んで、同じ commit で写しを直す（手で直すか、syrupy の --snapshot-update で書き直す）。
"""
import json

import pytest
from gate_hook import DOWN, POST, REPO, Reader, fill, says
from test_coldread_screens import REPLY, THREADS

EVERY_STOP = says("stuck/word=F3 が分からない", "stuck/referent=「それ」が何を指すか分からない", "stuck/flow=前の段とつながらない",
                  "stuck/ask=何を求めているか言えない")
NOTES = says("question=期限はいつか", "guess=担当は書き手だと補った")
IN_THREAD = says("echo=「ニアバイして」は相手の語をそのまま使っている", "redundant=冒頭で PR 番号を説明している")
CARRIED = says("stuck+carried=F3 が何か本文で解決できない")

POSTS = {
    "通過（申し送りつき）": (POST, NOTES),
    "止める種類の全部": (POST, EVERY_STOP),
    "スレッドへの返信": (REPLY, IN_THREAD),
    "本文を取り出せない": ("gh issue comment 1 --body \"$BODY\" # «PAD»", None),
    "解析できない": ("gh issue comment 1 --body '«LONG»", None),
    "読み手が起動できない": (POST, DOWN),
    "読み手の認証切れ": (POST, says("--error", "Failed to authenticate")),
    "読み手の答えの形違い": (POST, Reader(b"plain text\n")),
}


@pytest.fixture
def shown(desk, gate, snapshot):
    """フックが出した JSON の、見せる文を写しと比べる口。試験ごとに変わる字（置き場・版）は名前に替える"""
    def compare(answer):
        text = json.dumps(answer.out, ensure_ascii=False)
        for value, name in ((str(desk.config), "«設定の置き場»"), (str(REPO), "«リポジトリ»"), (gate.GATE_VERSION, "«版»")):
            text = text.replace(json.dumps(value)[1:-1], name)
        out = json.loads(text)
        assert {"system": out.get("systemMessage"), **out["hookSpecificOutput"]} == snapshot
    return compare


@pytest.mark.parametrize("name", POSTS)
def test_post(desk, shown, name):
    command, reader = POSTS[name]
    shown(desk.post(fill(command), reader, gh=THREADS))


def test_a_post_over_the_limit(desk, shown):
    shown(desk.post(fill(POST), env=[("COLDREAD_MAX_LEN", "100")]))


def test_a_post_that_keeps_stopping(desk, shown):
    for _ in range(2):
        desk.post(fill(POST), CARRIED, session="s1")
    shown(desk.post(fill(POST), CARRIED, session="s1"))


@pytest.mark.parametrize("command", ["gh issue comment 1 -R evil/place --body hi", "gh issue comment 1 --body hi"], ids=["一覧に無い宛先", "決まらない宛先"])
def test_destination(desk, shown, command):
    (desk.config / "destgate").mkdir()
    (desk.config / "destgate" / "allowlist").write_text("good/*\n", encoding="utf-8")
    shown(desk.send_to(command, "/work/repo"))


@pytest.mark.parametrize("hook, command", [
    ("search-gate.py", "find / -name x"), ("search-gate.py", "rg foo $[1]"),
    ("wait-gate.py", "until test -f out; do sleep 5; done"), ("wait-gate.py", "while pgrep -f build; do sleep 5; done"),
], ids=["広い所からの探し", "読み切れない探し", "sleep の待ち", "コマンド行の全体で探す待ち"])
def test_command(desk, shown, hook, command):
    shown(desk.run(hook, json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work/repo"}).encode("utf-8")))
