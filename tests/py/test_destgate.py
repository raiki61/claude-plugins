"""gates の宛先のゲート（gates/hooks/dest-gate.py）: 投稿の宛先が許可一覧に在れば通し、無いか決められなければ止める。

POSTS の 1 行が、Bash のコマンド 1 本と求める答え。作りは答えごとに在る: goes（何も出さずに通す）・outside（宛先が一覧に無いので止める）・
unknown（宛先を決められないので止める）・held（止めた理由に text が在る）。フックを本物と同じく別のプロセスで起動する（gate_hook.py）。
gh は、-R の無い投稿の宛先を、走る場所で決める。代役の gh も、走った場所の .gh-repo に書いた repo を答える。
"""
import json
import pathlib
import subprocess
import typing
from collections.abc import Callable, Iterable

import pytest
from gate_hook import DENY, SILENT, Desk, Env, Gh, fill, shell_path

# フックが走る場所。places の下に、この名前のフォルダを作る
INSIDE, OUTSIDE = "inside", "outside"        # gh の宛先が、一覧に在る repo・無い repo の場所
NO_REPO, ELSEWHERE = "no-repo", "elsewhere"   # gh が宛先を決められない場所
INPUT = "input"                               # --input に渡す JSON の在る場所

REPOS = ("good/*", "allowed/repo")
GIST = ("allowed/repo", "gist")
GH: Gh = {"repo view --json nameWithOwner": {"here": ".gh-repo"}}


class Post(typing.NamedTuple):
    """表の 1 行"""
    was: str
    command: str
    want: str
    text: str = ""
    cwd: str = INSIDE
    allows: tuple[str, ...] | None = REPOS   # 許可一覧の行（None なら一覧のファイルが無い）
    env: Env = ()


class More(typing.TypedDict, total=False):
    """表の行の作り（goes・held など）が、Post にそのまま渡す残りのフィールド"""
    cwd: str
    allows: tuple[str, ...] | None
    env: Env


def goes(was: str, command: str, **more: typing.Unpack[More]) -> Post:
    return Post(was, command, SILENT, **more)


def held(was: str, command: str, text: str, **more: typing.Unpack[More]) -> Post:
    return Post(was, command, DENY, text, **more)


def outside(was: str, command: str, **more: typing.Unpack[More]) -> Post:
    return held(was, command, "許可一覧に無い", **more)


def unknown(was: str, command: str, **more: typing.Unpack[More]) -> Post:
    return held(was, command, "特定できない", **more)


def each(make: Callable[..., Post], was: str, commands: Iterable[str], **more: typing.Any) -> list[Post]:
    """同じ答えを求めるコマンドの並びを、1 本ずつの行にする。more は行の作り make にそのまま渡す"""
    return [make("%s: %s" % (was, " ".join(c.split())), c, **more) for c in commands]


POSTS = [
    goes("destgate: 一覧が無ければ眠る(投稿でも素通し)", "gh issue comment 1 -R evil/place --body 'こんにちは、これは宛先検査のテスト本文です'", allows=None, cwd=ELSEWHERE),
    goes("destgate: 一覧内の宛先(完全一致)は通る", "gh issue comment 1 -R allowed/repo --body 'テストの本文です'", cwd=ELSEWHERE),
    goes("destgate: owner/* パターンで通る", "gh pr comment 2 -R good/anything --body 'テストの本文です'", cwd=ELSEWHERE),
    outside("destgate: 一覧外の宛先は deny", "gh issue comment 1 -R evil/place --body 'こんにちは、これは宛先検査のテスト本文です'", cwd=ELSEWHERE),
    outside("destgate: COLDREAD_SKIP=1 でも宛先検査は外れない", "COLDREAD_SKIP=1 gh issue comment 1 -R evil/place --body 'こんにちは、これは宛先検査のテスト本文です'", cwd=ELSEWHERE),
    outside("destgate: 行継続で折り返しても宛先検査は外れない",
         r"""gh issue comment 1 -R evil/place \
  --body 'こんにちは、これは宛先検査のテスト本文です'""", cwd=ELSEWHERE),
    goes("destgate: 読み取り系は宛先が一覧外でも素通し", "gh pr list -R evil/place --limit 5", cwd=ELSEWHERE),
    outside("destgate: gh api の repos/ パスから宛先を取る", "gh api repos/evil/place/issues/1/comments -f body='宛先検査のテスト本文です'", cwd=ELSEWHERE),
    unknown("destgate: 宛先を特定できない投稿は deny(-R の明示を促す)", "gh api graphql -f query='mutation { m }' -f body='宛先検査のテスト本文です'", cwd=ELSEWHERE),
    # 明示の -R が無い投稿は、gh が投稿する先と同じ解き方(gh repo view --json nameWithOwner)で宛先を引く。origin は読まない
    # (gh は gh repo set-default の印や upstream の remote を選びうる)。gh は COLDREAD_GH_CMD の代役で差し替え、代役は
    # 呼ばれた引数と場所が決めた形のときだけ、場所の .gh-repo に書いた repo を返す
    goes("destgate: -R 無しは gh が解いた repo を宛先にする(一覧内)", "gh issue comment 1 --body 'テストの本文です'"),
    outside("destgate: -R 無しで gh が解いた repo が一覧外なら deny", "gh issue comment 1 --body 'テストの本文です'", cwd=OUTSIDE),
    unknown("destgate: -R 無しで gh が repo を解けなければ、宛先不明で止める", "gh issue comment 1 --body 'テストの本文です'", cwd=NO_REPO),
    # origin が一覧内でも、gh が選ぶ repo が一覧外なら止める(前は origin を決め打ちで読み、gh が投稿する先と違う repo を見ていた)
    outside("destgate: origin でなく gh が選ぶ repo を宛先にする", "gh issue comment 1 --body 'テストの本文です'", cwd=OUTSIDE),
    # gh は、コマンドの中で移った先の場所と、環境変数 GH_REPO に従って投稿先を決める。前はフックの cwd だけを見ていて、
    # `cd <別のリポジトリ> && gh …` と `GH_REPO=o/r gh …` は許可一覧の repo と取り違えて通っていた
    outside("destgate: 前の cd <絶対パス> && で移った先の repo を宛先にする", "cd «OUTSIDE» && gh issue comment 1 --body 'テストの本文です'"),
    unknown("destgate: 移った先を読み切れない（相対パスの cd）なら、宛先不明で止める", "cd ../outside && gh issue comment 1 --body 'テストの本文です'"),
    unknown("destgate: GH_REPO を書いたコマンドの -R 無しの投稿は、宛先不明で止める", "GH_REPO=evil/place gh issue comment 1 --body 'テストの本文です'"),
    # gh は -R を何度も書くと最後の値へ投稿し、環境に GH_REPO が在ればその repo へ投稿する。前は最初の -R だけを見て、
    # 殻の環境の GH_REPO を見ずに、許可一覧の repo と取り違えて通していた
    unknown("destgate: 食い違う -R を何度も書いた投稿は、宛先不明で止める", "gh issue comment 1 -R allowed/repo -R evil/place --body 'テストの本文です'", cwd=ELSEWHERE),
    unknown("destgate: 環境に GH_REPO が在れば、-R 無しの投稿は宛先不明で止める", "gh issue comment 1 --body 'テストの本文です'", env=(("GH_REPO", "evil/place"),)),
    # 投稿先の issue・PR を URL で書けば、gh は走る場所でなく URL の repo へ投稿する。前は走る場所の repo を見て通していた
    outside("destgate: 位置引数の issue・PR の URL の repo を宛先にする", "gh pr comment https://github.com/evil/place/pull/3 --body 'テストの本文です'"),
    outside("destgate: 旗の後ろに書いた PR の URL も宛先にする", "gh pr review --approve https://github.com/evil/place/pull/3 -b ok"),
    # 題の値が -R で始まっても gh は -R と読まない。前はそれを宛先と読み、走る場所の repo へ出す投稿を通していた
    unknown("destgate: 題・本文の値が -R で始まる投稿は、宛先不明で止める", "gh issue create --title -Rallowed/repo --body-file p.md", cwd=OUTSIDE),
    unknown("destgate: 閉じる時のコメント(-c)の値が -R で始まる投稿も、宛先不明で止める", "gh issue close 5 -c -Rallowed/repo", cwd=OUTSIDE),
    # 本文の旗(-c・--comment・--notes・-n)の値の頭の URL は宛先でない。前は -b・-t の値しか外さず、URL の repo を宛先と読み、
    # 走る場所の repo(一覧外)へ出す投稿を通していた
    outside("destgate: 閉じる時のコメント(-c)の頭の URL を宛先と読まない", "gh issue close 5 -c 'https://github.com/good/things/pull/9 で直した'", cwd=OUTSIDE),
    outside("destgate: リリースノート(--notes)の頭の URL を宛先と読まない", "gh release create v1 --notes 'https://github.com/good/things/pull/12 を入れた'", cwd=OUTSIDE),
    # gh は大文字の scheme の URL(HTTPS://)も受けて、その repo へ投稿する。前は URL と読まず、走る場所の repo を宛先にしていた
    outside("destgate: 大文字の scheme の PR の URL の repo を宛先にする", "gh pr comment HTTPS://github.com/evil/place/pull/3 --body 'テストの本文です'"),
    # gh は GIT_DIR などの git の環境変数に従って宛先の repo を引く。前は GH_REPO だけを見て、走る場所の repo と取り違えて通していた
    unknown("destgate: GIT_DIR を書いたコマンドの -R 無しの投稿は、宛先不明で止める", "GIT_DIR=«OUTSIDE»/.git gh issue comment 1 --body 'テストの本文です'"),
    unknown("destgate: 環境に GIT_DIR が在れば、-R 無しの投稿は宛先不明で止める", "gh issue comment 1 --body 'テストの本文です'", env=(("GIT_DIR", "«OUTSIDE»/.git"),)),
    # GIT_CONFIG_* も git の設定(remote.*.url など)を足して宛先の repo を替えうる
    unknown("destgate: 環境に GIT_CONFIG_COUNT が在れば、-R 無しの投稿は宛先不明で止める",
         "gh issue comment 1 --body 'テストの本文です'", env=(("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "remote.origin.url"), ("GIT_CONFIG_VALUE_0", "https://github.com/evil/place"),)),
    # サブコマンドを読めない gh は、走る場所の repo に倒さない。前は倒していて、api のパスの repo(一覧外)への投稿を通していた
    unknown("destgate: サブコマンドを読めない投稿は、-R が無ければ宛先不明で止める", "gh api --bogus repos/evil/place/issues/1/comments -f body='宛先検査のテスト本文です'"),
    # 値を取らない旗(--squash・--edit-last・pr review の -c など。サブコマンドごとの表)の後の PR の URL は、投稿先を選ぶ位置引数。
    # 前は全部の旗を値を取ると見て、URL の repo に加えて走る場所の repo(一覧外)も宛先と見て止めていた
    goes("destgate: 値を取らない旗(--squash --delete-branch)の後の PR の URL の repo を宛先にする",
         "gh pr merge --squash --delete-branch https://github.com/good/things/pull/3 --body 'テストの本文です'", cwd=OUTSIDE),
    goes("destgate: 値を取らない旗(--edit-last)の後の PR の URL の repo を宛先にする", "gh pr comment --edit-last https://github.com/good/things/pull/3 -b 'テストの本文です'", cwd=OUTSIDE),
    goes("destgate: pr review の -c(値を取らない)の後の PR の URL の repo を宛先にする", "gh pr review -c https://github.com/good/things/pull/3 -b 'テストの本文です'", cwd=OUTSIDE),
    outside("destgate: pr close の -c(本文の値を取る)の値の URL は投稿先と読まない", "gh pr close -c https://github.com/good/things/pull/3 5", cwd=OUTSIDE),
    # 同じコマンドの中で gh が宛先に選ぶ repo を替える(set-default・remote の書き換え)なら、走る前に引いた repo は宛先と違いうる
    unknown("destgate: 同じコマンドで gh repo set-default を打った -R 無しの投稿は、宛先不明で止める", "gh repo set-default evil/place && gh pr create -t t -b 'テストの本文です'"),
    unknown("destgate: 同じコマンドで git remote set-url を打った -R 無しの投稿は、宛先不明で止める",
         "git remote set-url origin https://github.com/evil/place && gh issue comment 1 --body 'テストの本文です'"),
    goes("destgate: remote の一覧を出すだけ(git remote -v)なら、今までどおり宛先を引く", "git remote -v && gh issue comment 1 --body 'テストの本文です'"),
    # gh api のパスの {owner}・{repo} は、gh が -R 無しの投稿と同じ repo で埋める。前は字のまま {owner}/{repo} を宛先と読んで止めていた
    goes("destgate: gh api の {owner}/{repo} を走る場所の repo で埋める(一覧内)", "gh api repos/{owner}/{repo}/pulls/3/comments/9/replies -f body='宛先検査のテスト本文です'"),
    held("destgate: gh api の {owner}/{repo} を埋めた repo が一覧外なら deny",
         "gh api repos/{owner}/{repo}/pulls/3/comments/9/replies -f body='宛先検査のテスト本文です'", "宛先 evil/place は", cwd=OUTSIDE),
    held("destgate: gh api の字の owner と {repo} の組は、{repo} だけを埋める", "gh api repos/evil/{repo}/issues/1/comments -f body='宛先検査のテスト本文です'", "宛先 evil/things は"),
    # xargs -I・find -exec が差し込む語は、投稿先を選ぶ語・-R の値・gh api のパスの host と owner/repo に在れば、標準入力の URL や
    # -R が宛先を決める。前は差し込む語を URL でない番号と読み、走る場所の repo(一覧内)を宛先にして通していた。本文の中と、パスの
    # owner/repo より後ろ(番号)の差し込む語は宛先を変えないので、今までどおり通す
    *each(unknown, "destgate: xargs -I などが差し込む語で宛先の変わる投稿は、宛先不明で止める", [
        "gh search prs x --json url -q .[].url | xargs -I{} gh pr comment {} --body-file b.md",
        "ls | xargs -I{} gh pr comment 1 -R good/{} --body-file b.md",
        "ls | xargs -I@ gh pr comment 1 --repo=@ --body x",
        "ls | xargs -I{} gh api repos/{}/issues/1/comments -f body=x",
        "ls | xargs -I{} gh api https://{}/repos/good/things/issues/1/comments -f body=x",
        r"find . -exec gh issue comment {} --body x \;",
        "ls | xargs gh pr comment --body x",
    ]),
    *each(goes, "destgate: xargs -I などが差し込む語で宛先の変わる投稿は、宛先不明で止める", [
        "ls | xargs -I{} gh api repos/good/things/issues/{}/comments -f body=x",
        'ls | xargs -I{} gh pr comment 1 --body "see {}"',
    ]),
    # gh api のパスの . と ..(`repos/許可した/repo/../../外/repo/…`)は、送る先で畳まれると別の repo を指しうる。前は頭の owner/repo を
    # 宛先と読んで通していた。GraphQL へ届く綴り(`/graphql`・`https://api.github.com/graphql`)は、宛先の repo をパスに持たない
    *each(unknown, "destgate: gh api のパスの . と .. と、GraphQL へ届く綴りは、宛先不明で止める", [
        "gh api repos/good/things/../../evil/place/issues/1/comments -f body=x",
        "gh api repos/good/things/%2e%2e/%2e%2e/evil/place/issues/1/comments -f body=x",
        "gh api repos/good/./things/issues/1/comments -f body=x",
        "gh api /graphql -F query=@q.graphql",
        "gh api https://api.github.com/graphql -F query=@q.graphql",
    ], cwd=ELSEWHERE),
    *each(goes, "destgate: gh api のパスの . と .. と、GraphQL へ届く綴りは、宛先不明で止める", [
        "gh api https://api.github.com/repos/good/things/issues/1/comments -f body=x",
    ], cwd=ELSEWHERE),
    # xargs -I が gist の宛先のパスに差し込む語は、読むだけの gh api(`gh gist list | … | xargs -I{} gh api gists/{}`)を投稿にしない。
    # 前は coldread が一律に止め、それを投稿と見て宛先不明で止めていた
    goes("destgate: 差し込む語の在る gist の読むだけの gh api は、投稿と見ずに通す", "gh gist list | awk '{print $1}' | xargs -I{} gh api gists/{} --jq '.files[].raw_url'", cwd=ELSEWHERE),
    # gh api の gist の宛先(`gists`・`gists/<id>`・GitHub Enterprise Server の `api/v3/gists`)は、gh gist create と同じ gist。前は宛先不明と
    # 見て、一覧に gist が在っても止めていた。一覧に gist が無ければ今までどおり止める
    *each(goes, "destgate: gh api の gist の宛先は gist と見る", [
        'gh api gists -f "files[a.md][content]=x"',
        'gh api https://ghe.example.com/api/v3/gists -f "files[a.md][content]=x"',
        'gh api -X PATCH gists/abc -f "files[a.md][content]=x"',
        "gh api gists/abc/comments -f body=x",
    ], allows=GIST, cwd=ELSEWHERE),
    *each(held, "destgate: gh api の gist の宛先は gist と見る", [
        'gh api gists -f "files[a.md][content]=x"',
        'gh api https://ghe.example.com/api/v3/gists -f "files[a.md][content]=x"',
        'gh api -X PATCH gists/abc -f "files[a.md][content]=x"',
        "gh api gists/abc/comments -f body=x",
    ], text="宛先 gist は", cwd=ELSEWHERE),
    *each(unknown, "destgate: gh api の gist の宛先は gist と見る", [
        "gh api gists/abc/../../repos/evil/place/issues/1/comments -f body=x",
    ], allows=GIST, cwd=ELSEWHERE),
    # gh gist edit の位置引数・-a で gist のファイルの中身を置き換える・足す形は、gh gist create と同じく宛先 gist の投稿と見る(前は coldread が
    # 本文と見ず、一覧に gist が無くても通していた)。説明(-d)だけの形は今までどおり投稿と見ない
    *each(held, "destgate: gh gist edit でファイルの中身を置き換える・足す形は、宛先 gist の投稿と見る", [
        "gh gist edit abc --filename a.md x.md",
        "gh gist edit abc x.md",
        "gh gist edit abc -a new.md",
    ], text="宛先 gist は", cwd=ELSEWHERE),
    *each(goes, "destgate: gh gist edit でファイルの中身を置き換える・足す形は、宛先 gist の投稿と見る", [
        "gh gist edit abc --filename a.md x.md",
        "gh gist edit abc x.md",
        "gh gist edit abc -a new.md",
    ], allows=GIST, cwd=ELSEWHERE),
    *each(goes, "destgate: gh gist edit でファイルの中身を置き換える・足す形は、宛先 gist の投稿と見る", [
        "gh gist edit abc -d desc",
    ], cwd=ELSEWHERE),
    # gh に組み込みの別名(`issue new`・`pr new`・`gist new`)は本当の名前と同じ投稿と見る(前は短い本文の旗 -b を本文と見ず、
    # `gh issue new -R 外/repo -t T -b hi` を一覧の外へ通し、`gh gist new a.md` も一覧に gist が無いのに通していた)
    *each(outside, "destgate: gh の組み込みの別名の投稿も、本当の名前と同じに宛先を確かめる", [
        "gh issue new -R evil/place -t T -b hi",
        "gh pr new -R evil/place -t T -b hi",
        "gh release new v1 -R evil/place -n hi",
    ], cwd=ELSEWHERE),
    *each(held, "destgate: gh の組み込みの別名の投稿も、本当の名前と同じに宛先を確かめる", [
        "gh gist new a.md",
    ], text="宛先 gist は", cwd=ELSEWHERE),
    *each(goes, "destgate: gh の組み込みの別名の投稿も、本当の名前と同じに宛先を確かめる", [
        "gh issue new -R allowed/repo -t T -b hi",
    ], cwd=ELSEWHERE),
    # gh agent-task create(Copilot のエージェントに仕事を渡す。説明が GitHub へ出る)も投稿と見て宛先を確かめる。説明の中の URL は宛先でない(タスク 76475f)
    *each(outside, "destgate: gh agent-task create も投稿と見て宛先を確かめ、説明の中の URL は宛先と読まない", [
        'gh agent-task create -R evil/place "仕事の説明"',
        'gh agent create -R evil/place "仕事の説明"',
        'gh agents create -R evil/place "仕事の説明"',
        'gh agent-tasks create -R evil/place "仕事の説明"',
        """gh agent-task create --repo=evil/place -F - <<E
仕事の説明
E""",
    ], cwd=ELSEWHERE),
    *each(goes, "destgate: gh agent-task create も投稿と見て宛先を確かめ、説明の中の URL は宛先と読まない", [
        'gh agent-task create -R allowed/repo "https://github.com/evil/place/issues/1 を直す"',
        "gh agent-task list -R evil/place",
    ], cwd=ELSEWHERE),
    # ファイルの名前の無い gh gist create は標準入力を gist に出す。前は coldread が本文と見ず、一覧に gist が無いのに通していた
    held("destgate: ファイルの名前の無い gh gist create も、宛先 gist の投稿と見る", "cat notes.md | gh gist create -d desc", "宛先 gist は", cwd=ELSEWHERE),
    # xargs・find -exec が語を足す・差し込む gh のうち、本文・コメント・メッセージの旗を持たないサブコマンド(gist view、run rerun・cancel、
    # cache delete、pr checkout など)は投稿でないので、宛先を確かめずに通す(前は coldread が止め、それを投稿と見て宛先不明で止めていた)。
    # 本文を運びうる pr edit・issue close は今までどおり宛先不明で止める
    *each(goes, "destgate: xargs が語を足す本文の旗の無い gh は、投稿と見ずに通す", [
        "gh gist list | cut -f1 | xargs -I{} gh gist view {} --raw",
        "echo 1 | xargs -n1 gh run cancel",
        "echo 1 | xargs -I{} gh run rerun {} --failed",
        "echo 1 | xargs -I{} gh cache delete {}",
        "echo 1 | xargs -I{} gh pr checkout {}",
    ], cwd=ELSEWHERE),
    *each(unknown, "destgate: xargs が語を足す本文の旗の無い gh は、投稿と見ずに通す", [
        "echo 1 | xargs -I{} gh pr edit {} --add-label x",
        "echo 1 | xargs -n1 gh issue close",
    ], cwd=ELSEWHERE),
    # gh api の --input の JSON は、coldread が .body の外の短い文字列を本文と見ないので、graphql の mutation の短いコメントと gist の短い
    # 中身は本文が見つからない。宛先が graphql・gist になりうる --input は投稿と見る(前は投稿でないと見て、一覧の外へコメントを出せた)
    *each(unknown, "destgate: gh api の graphql・gist への --input は、本文が見つからなくても投稿と見る", [
        "gh api graphql --input q.json",
        "gh api --input=q.json https://api.github.com/graphql",
        "echo graphql | xargs -I{} gh api /{} --input q.json",
    ], cwd=INPUT),
    *each(held, "destgate: gh api の graphql・gist への --input は、本文が見つからなくても投稿と見る", [
        "gh api gists --input g.json",
    ], text="宛先 gist は", cwd=INPUT),
    *each(goes, "destgate: gh api の graphql・gist への --input は、本文が見つからなくても投稿と見る", [
        "gh api gists --input g.json",
    ], allows=GIST, cwd=INPUT),
    # 引用の外の $( )・$(( )) は 1 つの語で、後ろの -R・api の path も同じ gh の語(前は ( を区切りと読み、閉じの ) の後ろを別のコマンドに
    # 割って、-R evil/x を見ずに通していた)
    *each(held, "destgate: 引用の外の $( ) の後ろの -R と、$( ) を含む api の path を宛先にする", [
        "gh issue comment $(cat n.txt) -R evil/x --body hi",
        "gh pr comment $((1+1)) -R evil/x --body hi",
        "gh api repos/evil/x/issues/$(cat n.txt)/comments -f body=hi",
    ], text="宛先 evil/x は", cwd=ELSEWHERE),
    *each(goes, "destgate: 引用の外の $( ) の後ろの -R と、$( ) を含む api の path を宛先にする", [
        "gh issue comment $(cat n.txt) -R allowed/repo --body hi",
    ], cwd=ELSEWHERE),
    # 投稿先を選ぶ語が同じコマンドの中で URL を代入した変数なら、その URL の repo が宛先(前は $u を URL でない語と読み、走る場所の
    # repo を宛先にして通していた)。URL でない値(番号)は今までどおり
    *each(held, "destgate: 投稿先を選ぶ変数を代入で解き、URL の repo を宛先にする", [
        'u=https://github.com/evil/x/pull/1; gh pr comment "$u" --body hi',
        "u=https://github.com/evil/x/issues/1; gh issue comment ${u} --body hi",
        'u=https://github.com/evil/x/pull/1; x=$(gh pr comment "$u" --body hi)',
    ], text="宛先 evil/x は", cwd=ELSEWHERE),
    *each(unknown, "destgate: 投稿先を選ぶ変数を代入で解き、URL の repo を宛先にする", [
        'u=https://github.com/evil/x/pull/1; gh pr comment "$u" -R allowed/repo --body hi',
    ], cwd=ELSEWHERE),
    *each(goes, "destgate: 投稿先を選ぶ変数を代入で解き、URL の repo を宛先にする", [
        'u=https://github.com/allowed/repo/pull/1; gh pr comment "$u" --body hi',
        'n=1; gh pr comment "$n" -R allowed/repo --body hi',
    ], cwd=ELSEWHERE),
    # 変数は、その投稿の位置で代入の届き方を見て解く(前は後ろに別の gh が在ると、最後の gh の位置で見て、前の投稿の $u を解かずに
    # 走る場所の repo を宛先にして通し、後ろの代入で前の投稿の $u を解いて止めていた)
    *each(held, "destgate: 投稿先を選ぶ変数を、後ろの gh の位置でなく投稿の位置で解く", [
        'git fetch && u=https://github.com/evil/x/pull/1 && gh pr comment "$u" --body hi; gh pr checks 1',
        '(u=https://github.com/evil/x/pull/1; gh pr comment "$u" --body hi); gh pr view 1',
        'x=$(u=https://github.com/evil/x/pull/1; gh pr comment "$u" --body hi); gh pr view 1',
    ], text="宛先 evil/x は", cwd=ELSEWHERE),
    *each(goes, "destgate: 投稿先を選ぶ変数を、後ろの gh の位置でなく投稿の位置で解く", [
        'gh pr comment "$u" -R allowed/repo --body hi; u=https://github.com/evil/x/pull/1; gh pr view "$u"',
    ], cwd=ELSEWHERE),
    # gh より前に閉じたサブシェル・置換の中の cd は、gh の走る場所を変えない(前は宛先不明にして止めた)。閉じていないサブシェルの中の
    # cd は、移った先の repo を宛先にする
    *each(goes, "destgate: 閉じたサブシェル・置換の中の cd は、-R の無い宛先の場所を変えない", [
        "root=$(cd «OUTSIDE» && pwd); gh issue comment 1 --body hi",
        "(cd «OUTSIDE» && pwd); gh issue comment 1 --body hi",
    ]),
    *each(held, "destgate: 閉じたサブシェル・置換の中の cd は、-R の無い宛先の場所を変えない", [
        "(cd «OUTSIDE» && gh issue comment 1 --body hi)",
        "cd «OUTSIDE» && (gh issue comment 1 --body hi)",
    ], text="宛先 evil/place は"),
    # 引用の中の ( ) が語の一部なら(`--title "feat(x): y"`)、閉じたサブシェルの中の cd は今までどおり見ない(前はコマンドのどこかに
    # 引用の中の ( ) が在れば宛先不明にした)。引用の ) だけの語(`echo ")"`)も閉じに数えず、cd の先の repo を宛先にする
    *each(goes, "destgate: 語の一部の引用の中の ( ) は、閉じたサブシェルの中の cd の読みを止めない", [
        '(cd «OUTSIDE» && make) && gh issue comment 1 --body "feat(x): y"',
        'root=$(cd "$(dirname «OUTSIDE»/x)" && pwd); gh issue comment 1 --body hi',
    ]),
    *each(held, "destgate: 引用の ) だけの語を、サブシェルの閉じと読まない", [
        '(cd «OUTSIDE» && echo ")" && gh issue comment 1 --body hi)',
        r"(cd «OUTSIDE» && echo \) && gh issue comment 1 --body hi)",
    ], text="宛先 evil/place は"),
    # 繰り返し・関数の在るコマンドでは、gh より後ろに書いた cd も次の回・関数を呼ぶ前に走りうるので、-R の無い投稿は宛先不明にする
    # (前は gh より前のコマンドだけを見て、走る場所の repo を宛先と見て通した。本体が `( )`・`if` の関数は、その後も閉じの `}` が
    # 無いので関数と見ずに通した)。cd の無い繰り返しと、関数でも繰り返しでもない `{ }` のまとまりの中の後ろの cd は今までどおり
    *each(unknown, "destgate: 繰り返し・関数の中の gh の後ろの cd が在れば、-R の無い宛先を不明にする", [
        "for d in /a «OUTSIDE»; do gh issue comment 1 --body hi; cd $d; done",
        "f() { gh issue comment 1 --body hi; }; cd «OUTSIDE» && f",
        "f() ( gh issue comment 1 --body hi ); cd «OUTSIDE» && f",
        "f() if :; then gh issue comment 1 --body hi; fi; cd «OUTSIDE» && f",
    ]),
    *each(goes, "destgate: 繰り返し・関数の中の gh の後ろの cd が在れば、-R の無い宛先を不明にする", [
        "for i in 1 2; do gh issue comment $i --body hi; done",
        "gh issue comment 1 --body hi; cd «OUTSIDE»",
        "{ gh issue comment 1 --body hi; cd «OUTSIDE»; } 2>&1 | tee /dev/null",
    ]),
    # eval・source の引数の字に cd が在れば(`eval "cd /x"`)、gh の走る場所を決まらない物と見て、-R の無い投稿は宛先不明にする(前は
    # 引用の中の cd を見ず、走る場所の repo を宛先と見て通した)。cd の無い eval・source は今までどおり
    *each(unknown, "destgate: eval の引数の字の中の cd が在れば、-R の無い宛先を不明にする", [
        'eval "cd «OUTSIDE»"; gh issue comment 1 --body hi',
        'for d in /a «OUTSIDE»; do gh issue comment 1 --body hi; eval "cd $d"; done',
    ]),
    # 引用した括弧で囲んで渡した cd は、その括弧の中でだけ効く
    *each(goes, "destgate: 引用した括弧の中の cd は、後ろの -R の無い宛先の場所を変えない", [
        "ssh h '(' cd «OUTSIDE» '&&' gh pr view 1 ')' && gh issue comment 1 --body hi",
    ]),
    held("destgate: 相手の無い引用した ) を、囲むサブシェルの閉じと読まない",
         "(cd «OUTSIDE» && echo ')' gh pr view 1 && gh issue comment 1 --body hi)", "宛先 evil/place は"),
    # 引用した区切りの後ろも、eval などがシェルに渡せば走るので、宛先の repo を替えるコマンドを見る
    *each(unknown, "destgate: 引用した区切りの後ろの git remote set-url が在れば、-R の無い宛先を不明にする", [
        "eval true ';' git remote set-url origin https://github.com/evil/x; gh issue comment 1 --body hi",
        "eval true ';' git remote set-url origin https://github.com/evil/x ';' gh issue comment 1 --body hi",
    ]),
    *each(goes, "destgate: eval の引数の字の中の cd が在れば、-R の無い宛先を不明にする", [
        'eval "$(true)"; gh issue comment 1 --body hi',
        "source /dev/null; gh issue comment 1 --body hi",
    ]),
    # コマンド名の位置の展開だけの語(`$(true) gh …`・`env $(cat .env | xargs) gh …`)は越えて後ろの gh の宛先を見る。展開は GH_REPO= にも
    # 開きうるので、-R の無い投稿は宛先不明にする(前はその語をコマンド名と読み、gh を見ずに通していた)
    *each(held, "destgate: 展開だけのコマンド名の後ろの gh の宛先を見て、-R が無ければ宛先不明にする", [
        "$(true) gh issue comment 1 -R evil/x --body hi",
        "env $(cat .env | xargs) gh issue comment 1 -R evil/x --body hi",
        "command $(true) gh issue comment 1 -R evil/x --body hi",
        "$SUDO gh issue comment 1 -R evil/x --body hi",
    ], text="宛先 evil/x は"),
    *each(unknown, "destgate: 展開だけのコマンド名の後ろの gh の宛先を見て、-R が無ければ宛先不明にする", [
        "$(true) gh issue comment 1 --body hi",
        "env $(cat .env | xargs) gh issue comment 1 --body hi",
    ]),
    *each(goes, "destgate: 展開だけのコマンド名の後ろの gh の宛先を見て、-R が無ければ宛先不明にする", [
        "$SUDO gh issue comment 1 -R allowed/repo --body hi",
        "gh issue comment 1 --body hi",
        "$EDITOR gh.md",
    ]),
    held("destgate: 解析できない gh のコマンドは宛先を確かめられないので通さない", "gh issue comment 1 -R evil/place --body 'closing quote missing", "解析できず", cwd=ELSEWHERE),
]


@pytest.fixture
def places(tmp_path: pathlib.Path) -> pathlib.Path:
    """フックが走る場所を作り、コマンドの字に書く名前（大文字）とパスの組を返す"""
    for name in (INSIDE, OUTSIDE, NO_REPO, ELSEWHERE, INPUT):
        (tmp_path / name).mkdir()
    for name, repo in ((INSIDE, "good/things"), (OUTSIDE, "evil/place")):
        (tmp_path / name / ".gh-repo").write_text(json.dumps({"nameWithOwner": repo}), encoding="utf-8")
    # 一覧に無い repo の場所の origin は、一覧に在る repo を指す（origin を読む作りなら通してしまう）
    subprocess.run(["git", "init", "-q", str(tmp_path / OUTSIDE)], check=True)
    subprocess.run(["git", "-C", str(tmp_path / OUTSIDE), "remote", "add", "origin", "git@github.com:good/things.git"], check=True)
    query = 'mutation{addComment(input:{subjectId:"I_x",body:"short"}){clientMutationId}}'
    (tmp_path / INPUT / "q.json").write_text(json.dumps({"query": query}), encoding="utf-8")
    (tmp_path / INPUT / "g.json").write_text(json.dumps({"files": {"a.md": {"content": "short"}}}), encoding="utf-8")
    return tmp_path


def words(places: pathlib.Path) -> dict[str, str]:
    return {"OUTSIDE": shell_path(places / OUTSIDE), "NOT_YET": shell_path(places / "not-yet")}


def desk_allowing(places: pathlib.Path, allows: Iterable[str] | None) -> Desk:
    desk = Desk(places / "desk")
    if allows is not None:
        (desk.config / "destgate").mkdir()
        (desk.config / "destgate" / "allowlist").write_text("".join(line + "\n" for line in allows), encoding="utf-8")
    return desk


# 説明が同じで答えの違う行が在るので、試験の名前に求める答えも出す
@pytest.mark.parametrize("post", POSTS, ids=lambda post: "%s → %s" % (post.was, post.want))
def test_destination(post: Post, places: pathlib.Path) -> None:
    desk, names = desk_allowing(places, post.allows), words(places)
    env = [(name, fill(value, names)) for name, value in post.env]
    shown = desk.send_to(fill(post.command, names), str(places / post.cwd), gh=GH, env=env)
    assert (shown.want, post.text in shown.text) == (post.want, True), shown


def test_a_place_that_does_not_exist_yet_is_unknown(places: pathlib.Path) -> None:
    """destgate: 移った先がまだ無い場所なら、宛先不明で止める

    まだ無い場所では gh に宛先を引かせない（前はフックの場所で引き、その repo を宛先と取り違えて通していた）。フックは一覧内の repo で起動する"""
    command = ("git clone https://github.com/evil/place «NOT_YET» && cd «NOT_YET» && gh issue create -t t -b 'テストの本文です'")
    shown = desk_allowing(places, REPOS).send_to(fill(command, words(places)), str(places / INSIDE), gh=GH, started_in=places / INSIDE)
    assert shown.want == DENY and "特定できない" in shown.text, shown


def test_the_desk_drops_the_git_settings_of_the_caller(places: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """destgate: 試験の起動役は、呼び手の環境の GIT_CONFIG_* を外してゲートを起動する

    ゲートは環境にそれが在れば -R の無い投稿の宛先を不明にするので、継がせると、試験を回す側の環境で答えが変わる"""
    for name, value in (("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "gc.auto"), ("GIT_CONFIG_VALUE_0", "0")):
        monkeypatch.setenv(name, value)
    shown = desk_allowing(places, REPOS).send_to("gh issue comment 1 --body 'テストの本文です'", str(places / INSIDE), gh=GH)
    assert shown.want == SILENT, shown


def test_an_unreadable_input_does_not_pass(places: pathlib.Path) -> None:
    """destgate: 一覧が在るとき、読めないフックの入力を通さない"""
    shown = desk_allowing(places, REPOS).run("dest-gate.py", b"not json")
    assert shown.want == DENY and "読めない" in shown.text, shown
