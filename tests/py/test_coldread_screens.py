"""投稿の初見読みのゲートが、投稿先の画面（スレッドの題・元の指摘・これまでの返信、新しい PR・issue の題やブランチ）を読み手に渡すか。

文脈ゼロで読ませると、画面に有る物（相手の名前・PR 番号・相手の印・相手の語）が全部詰まりに出て、書き手が宛先の本人に本人の名前を説明する
返信を書く（2026-09-06 に PR 1583 で実測、39 回止まった）。gh は代役で、THREADS の呼び方にだけ答える（CI に gh の認証は無い）。
"""
import json
import types

import pytest
from gate_hook import POST, REPO, Case, Desk, Reader, fill, judge, passes, reads, says, stops

# REST の正式形（PR 番号入り）。2026-09-06 の実物の投稿 16 件がこの形で、PR 番号無しの形を前提にした版は取りこぼして文脈ゼロに落ちていた
REPLY = """gh api repos/o/r/pulls/9/comments/77/replies -X POST --jq .html_url --input - <<'EOF'
{"body": "«LONG»"}
EOF"""
THREADS = {name: json.dumps(answer, ensure_ascii=False) for name, answer in {
    "api repos/o/r/pulls/comments/77": {'id': 77,
         'in_reply_to_id': None,
         'path': 'docs/a.adoc',
         'line': 32,
         'diff_hunk': '@@ -0,0 +1,3 @@\n+= 題\n+本文の行',
         'body': '[block] F3 の行が抜けています。F3 は fixture 3 の略です。',
         'user': {'login': 'reviewer_x'},
         'created_at': '2026-09-04T11:21:40Z',
         'pull_request_url': 'https://api.github.com/repos/o/r/pulls/9'},
    "api repos/o/r/pulls/comments/78": {'id': 78,
         'in_reply_to_id': 77,
         'path': 'docs/a.adoc',
         'line': 32,
         'diff_hunk': '@@ -0,0 +1,3 @@\n+= 題\n+本文の行',
         'body': '先の返信です',
         'user': {'login': 'author_y'},
         'created_at': '2026-09-05T00:00:00Z',
         'pull_request_url': 'https://api.github.com/repos/o/r/pulls/9'},
    "api repos/o/r/pulls/9": {'number': 9, 'title': 'docs: F3 の説明を足す', 'body': 'PR の説明'},
    "api repos/o/r/pulls/9/comments?per_page=100&page=1": [{'id': 77,
          'in_reply_to_id': None,
          'body': '[block] F3 の行が抜けています。F3 は fixture 3 の略です。',
          'user': {'login': 'reviewer_x'},
          'created_at': '2026-09-04T11:21:40Z'},
         {'id': 78, 'in_reply_to_id': 77, 'body': '先の返信です', 'user': {'login': 'author_y'}, 'created_at': '2026-09-05T00:00:00Z'},
         {'id': 90, 'in_reply_to_id': None, 'body': '別スレッドの指摘', 'user': {'login': 'reviewer_x'}, 'created_at': '2026-09-04T11:22:00Z'}],
    "pr view 9 --json number,title,body,comments,url,state,isDraft,files": {'number': 9,
         'title': 'docs: F3 の説明を足す',
         'body': 'PR の説明',
         'url': 'https://github.com/o/r/pull/9',
         'state': 'OPEN',
         'isDraft': False,
         'files': [{'path': 'docs/a.adoc'}, {'path': 'src/f3.py'}],
         'comments': [{'author': {'login': 'reviewer_x'}, 'body': 'レビューしました。F3 は fixture 3 の略です。', 'createdAt': '2026-09-04T11:19:54Z'}]},
    "api repos/o/r/issues/5": {'number': 5, 'title': 'issue 5 の題', 'body': 'issue の本文'},
    "repo view o/r --json nameWithOwner,defaultBranchRef": {'nameWithOwner': 'o/r', 'defaultBranchRef': {'name': 'main'}},
    "repo view --json nameWithOwner,defaultBranchRef": {'nameWithOwner': 'o/r', 'defaultBranchRef': {'name': 'main'}},
    "api repos/o/r/compare/main...feat": {'files': [{'filename': 'src/f3.py'}, {'filename': 'docs/a.adoc'}]},
    "api repos/o/r/issues/5/comments?per_page=100&page=1": [{'id': 501, 'body': 'issue への先のコメント。F3 は fixture 3 の略です。', 'user': {'login': 'reviewer_x'}, 'created_at': '2026-09-04T00:00:00Z'}],
}.items()}

# 新しい PR の画面: 題・リポジトリ・ブランチ・変更ファイル・本文が指す番号の題と、画面の読み方の頼み
NEW_PR = ("初めて開いた", "新しい PR「F3 を足す」(o/r)", "main ← feat", "src/f3.py", "#5「issue 5 の題」(?)", "語の意味ではない", "画面と本文を合わせても")


def raw(answer: object) -> Reader:
    """答えの JSON をそのまま出す読み手（tests/coldread-reply.py が組まない、形の崩れた答え）"""
    return Reader(json.dumps(answer, ensure_ascii=False).encode("utf-8") + b"\n")


def answered(findings: object) -> Reader:
    return raw({"type": "result", "subtype": "success", "is_error": False, "result": "", "structured_output": {"findings": findings}})


SCREENS = [
    reads("review スレッドへの返信では元の指摘と PR の題が読み手に渡る", REPLY, "fixture 3 の略", gh=THREADS),
    reads("同じスレッドのこれまでの返信も渡る", REPLY, "先の返信です", gh=THREADS),
    reads("PR 番号無しの replies の形も同じスレッドと読む", "gh api repos/o/r/pulls/comments/77/replies -f body='«LONG»'", "fixture 3 の略", gh=THREADS),
    passes("編集(PATCH)では元の指摘は見え、直す当の返信は画面から除く",
         "gh api repos/o/r/pulls/comments/78 -X PATCH -f body='«LONG»'", sees=("fixture 3 の略",), hides=("先の返信です",), gh=THREADS),
    reads("旗が先でも後ろの番号を位置引数として読む", "gh pr comment --body '«LONG»' 9", "fixture 3 の略", gh=THREADS),
    passes("別スレッドの指摘は渡さない(画面に無いもの)", REPLY, hides=("別スレッドの指摘",), gh=THREADS),
    reads("gh pr comment は PR の題と会話が読み手に渡る", "gh pr comment 9 --body '«LONG»'", "fixture 3 の略", gh=THREADS),
    reads("gh api issues/N/comments は issue の題と会話が読み手に渡る", "gh api repos/o/r/issues/5/comments -f body='«LONG»'", "fixture 3 の略", gh=THREADS),
    # 新しい PR・issue の読み手も本文だけを見ているのではない。GitHub が本文の周りに出す題・リポジトリ・ブランチ・
    # 変更ファイル・本文が指す #番号 の題を渡す。渡さないと「Closes #660」まで「何の issue か分からない」で止まった
    # (2026-10-17 に実測。works-factory の新しい PR 3 本の本文が、合わせて 7 回止まった)
    passes("新しい PR は題・リポジトリ・ブランチ・変更ファイル・本文が指す番号の題が読み手に渡る",
         """gh pr create -R o/r --title 'F3 を足す' -H feat --body 'Closes #5
«LONG»'""", sees=NEW_PR, gh=THREADS),
    passes("新しい PR の -R・-B を省いても、gh が走る場所でリポジトリと既定のブランチを引いて渡す",
         """gh pr create --title 'F3 を足す' --head=feat --body 'Closes #5
«LONG»'""", sees=NEW_PR, gh=THREADS, cwd="«REPO»"),
    passes("新しい PR の旗は短縮形・つないだ形でも読み、本文の値が「-t」で始まっても題に読まない",
         """gh pr create -R o/r -t 'F3 を足す' -Bmain -H feat --body '-t 偽の題 Closes #5
«LONG»'""", sees=NEW_PR, gh=THREADS),
    # 前の cd で gh の走る場所が変わるなら、フックの場所でリポジトリを引かない(別のブランチの中身を画面として渡さない)
    passes("cd で場所を変えた gh pr create は、フックの場所のリポジトリとブランチを画面に出さない",
         "cd sub && gh pr create --title 'F3 を足す' --body '«LONG»'", sees=("新しい PR「F3 を足す」(このリポジトリ)",), gh=THREADS),
    passes("新しい issue は題・リポジトリ・本文が指す番号の題が読み手に渡る(ブランチは載せない)",
         "gh issue create -R o/r --title t --body '#5 の続き «LONG»'", sees=("この issue を初めて開いた", "新しい issue「t」(o/r)", "#5「issue 5 の題」"),
         hides=("取り込む先 ← 元のブランチ", "PR"), gh=THREADS),
    # gh が使えなくても、コマンドに書いた題は渡し、取れなかった物は書き手に伝える(文脈ゼロに戻さない)
    passes("新しい PR の画面の一部を取れないときは、有る分で読ませ、取れなかった物を伝える",
         """gh pr create -R o/r --title 'F3 を足す' -H feat --body 'Closes #5
«LONG»'""", text="変更ファイルの一覧・本文が参照している番号の題 を gh で取れなかった", sees=("新しい PR「F3 を足す」(o/r)",)),
    passes("題もリポジトリも分からない新しい PR は文脈ゼロで読む", "gh pr create --fill --body '«LONG»'", hides=("画面に既に見えているもの",)),
    passes("gist の新規作成も文脈ゼロのまま",
         """gh gist create - <<'EOF'
«BODY»
«PAD»
EOF""", hides=("画面に既に見えているもの",), gh=THREADS),
    # 画面を取れないときは止めずに文脈ゼロで読み、書き手には「画面に有るものへの詰まりは無視してよい」と伝える
    passes("画面を取れないときは文脈ゼロで読み、その旨を書き手に伝える(通過側)", REPLY, "取れなかった"),
    stops("画面を取れないときの deny にもその旨が載る", REPLY, "取れなかった"),
    # 画面は参加者が実際に見ているものまで: 状態・変更ファイル・本文が参照する #番号 の題(2026-09-07 の
    # PR 1429 で、用語集 19 語を生んだ最初の詰まりは「#1231 #1581 #1283 が何か」だった)
    reads("PR の状態(open/merged/draft)が画面に載る", "gh pr comment 9 --body '«LONG»'", "、open)", gh=THREADS),
    reads("PR の変更ファイルの一覧が画面に載る", "gh pr comment 9 --body '«LONG»'", "src/f3.py", gh=THREADS),
    reads("本文が参照する #番号 の題を引いて画面に載せる", "gh pr comment 9 --body '«BODY» #5 を閉じる «PAD»'", "issue 5 の題", gh=THREADS),
    # なぞりは詰まりと同じく止める。詰まりの条件文に埋めた形は実物の読み手に 1 件も拾われなかった(2026-09-07 に実測)
    stops("相手の言い回しを地の文に写した箇所(なぞり)は投稿を止め、直し方は説明を足すことではないと言う",
         "gh pr comment 9 --body '«LONG»'", "自分の言葉に直せば通る", reader=says("echo=「ニアバイして」は reviewer_x の語をそのまま地の文に使っている"), gh=THREADS),
    stops("認証切れの 1 行(終了コード 0・JSON でない)は allow にせず、読み手が読めなかったとして止める(読めない物一般の reader-down でなく、作り直しの手を言う)",
         "gh pr comment 9 --body '«LONG»'", "setup-token", Reader(b"Failed to authenticate: OAuth session expired and could not be refreshed\n"), gh=THREADS),
    stops("is_error の答え(JSON の形の認証切れ)も allow にせず、読み手が読めなかったとして止める(読めない物一般の reader-down でなく、作り直しの手を言う)",
         "gh pr comment 9 --body '«LONG»'", "setup-token", says("--error", "Failed to authenticate"), gh=THREADS),
    stops("認証でない is_error の答えも allow にせず止める", "gh pr comment 9 --body '«LONG»'", "エラーを返した", says("--error", "overloaded"), gh=THREADS),
    # structured_output の無い答え(--json-schema の効かない版の claude)と、text の空の指摘も指摘ゼロと読まない
    stops("structured_output の無い答えは止める",
         "gh pr comment 9 --body '«LONG»'", text="structured_output が無い", reader=raw({"type": "result", "subtype": "success", "is_error": False, "result": "指摘なし"}), gh=THREADS),
    stops("text の空の詰まりは、読み飛ばさずに止める", "gh pr comment 9 --body '«LONG»'", "指摘の形が違う", reader=says("stuck= "), gh=THREADS),
    stops("quotes が文字列の並びでない詰まりは、読み飛ばさずに止める",
         "gh pr comment 9 --body '«LONG»'", text="指摘の形が違う", reader=answered([{"kind": "stuck", "text": "x", "quotes": "本文の文"}]), gh=THREADS),
    stops("返信の deny の直し方に「相手の語は指してよいが、相手の語で書かない」が在る", "gh pr comment 9 --body '«LONG»'", "相手の語で書かない", gh=THREADS),
    # 引いた字が本文に無くても、画面（元の指摘など）に在れば、在る物への詰まりとして止める
    stops("画面を添えて読んだ返信は、画面の字を引いた詰まりで止める", "gh pr comment 9 --body '«LONG»'", "投稿を止めている詰まり",
         reader=says("stuck/word=ZZSCREENQ が分からない::fixture 3 の略"), gh=THREADS),
    # 冗長(画面に有るものの説明)は止めない申し送り。詰まりと同じフィールドに混ぜると「直せ」と読まれる
    passes("冗長は止めずに申し送る", REPLY, "削ってよい", reader=says("redundant=冒頭で PR 番号とリポジトリ名を説明している"), gh=THREADS),
    # 直し方は読み方で変える。画面モードで「同型を掃討」と言うと、画面に有るものの説明を足す向きに働く
    stops("スレッドへの返信の deny は「足すより削る」と案内する", REPLY, "足すより削る", gh=THREADS),
    stops("新規作成の deny は従来の「同型を掃討」の案内のまま", "gh issue create --title t --body '«LONG»'", "掃討", gh=THREADS),
    stops("新しい PR・issue の deny は、画面に出る物を本文で説明し直さなくてよいと添える", "gh issue create -R o/r --title t --body '«LONG»'", "それらを本文で説明し直さなくてよい", gh=THREADS),
    # 読み手が詰まりの text を書き出してから終わりで取り消した物も止めない(2026-10-19 に実測: ブランチのゲートの
    # 読み手が詰まり 4 件のうち 3 件をこの形で出し、--land が止まった)。疑問に回して残し、本物の詰まりは取り消しの物と並んでも止める
    passes("取り消した詰まりだけの答えは通る", POST, reader=says("stuck/word=「F3」は本文内で説明されているので意味は取れる。詰まりなし。", "stuck/referent=「既定」は例から推測可能。詰まりとしては扱わない。")),
    stops("取り消した物と並んでも、本物の詰まりは止める(途中に「詰まりなし」を含んでも)",
         POST, "何を言っているかが取れない", reader=says("stuck/word=「F3」は本文内で説明されているので意味は取れる。詰まりなし。", "stuck/flow=「詰まりなし」と書いたセクションの後の文が何を言っているかが取れない。")),
]


@pytest.mark.parametrize("case", SCREENS, ids=lambda case: case.was)
def test_screen(case: Case, desk: Desk) -> None:
    judge(case, desk.post(fill(case.command), case.reader, gh=case.gh, cwd=fill(case.cwd, {"REPO": str(REPO)}), env=case.env))


def test_the_screen_prompt_names_every_kind(desk: Desk, gate: types.ModuleType) -> None:
    """画面モードの依頼文は、画面を語彙の辞書にしない(相手の語を地の文で使えば「なぞり」)

    画面が既知にするのは「何を指しているか」で、「どう書くか」ではない。画面を語彙の辞書にすると、スレッドの癖のある書き方に読み手が
    引っ張られ、本文がその癖を写す向きに働く。種類の名は 1 か所の定義（KINDS。読み手の答えのスキーマの kind の enum）から引き、依頼文が
    どの種類にも「kind は <名>」の対応を書いているかを見る（なぞり〔echo〕の決まりが落ちると、その 1 つが無くなる）"""
    case = reads("kind", "gh pr comment 9 --body '«LONG»'", *("kind は %s" % kind for kind in gate.KINDS), gh=THREADS)
    judge(case, desk.post(fill(case.command), case.reader, gh=case.gh))
