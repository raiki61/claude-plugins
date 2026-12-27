"""初めの設定（入口の dispatch.py --init と --init-company）。dispatch の設定ファイルと、会社の形（.claude/company.toml）の下書きを書く。

dispatch.py から分けた（役目で分ける。docs/standards/module-boundaries.md の決まり 5。タスク 431aaa）。
"""

from __future__ import annotations

import json
import os
import re
import tomllib
import typing

import config
import ghx
from nodes import tree
from ports import chat, chat_talk, term

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence
    from wiring import Ports


# 代表の clone の、git が追わないファイルのうち、PR ごとの clone へ写す候補（環境変数・ローカルだけの設定）
LOCAL_FILE = re.compile(r"(^|/)\.env[^/]*$|\.local(\.[^/]+)?$")


def _write_new(path: str, text: str) -> None:
    """まだ無いファイル path に text を書く（置き場も作る）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _config_draft(repo: str, source: str, second: str, local: Sequence[str], seen: Sequence[str]) -> str:
    """dispatch の設定の下書きの字。second は 2 ターン目の文のファイル、local は代表の clone で見つかった写す候補、seen は在るアカウント。"""
    q = json.dumps
    return "\n".join([
        "# works-dispatch の設定（--init が書いた下書き）。直したら --check で確かめる。",
        "# フィールドの書き方: works-dispatch の skills/dispatch/references/setup.md の「初めて」と「アカウントの書き方」（前提の訳は docs/prerequisites.md）",
        "",
        "limit_percent = 95                      # 週か 5 時間の使用率がこれに達したアカウントは使わない",
        '# limits_dir = "~/.cache/claude-limits"   # アカウントごとの使用率の控え（<name>.json）。無ければ使用率は見ない',
        "",
        *chat.accounts_draft(seen),
        "",
        "[[repos]]",
        f"repo = {q(repo)}",
        f"second_prompt_file = {q(second)}   # 2 ターン目に送る文。空のままだと --check が止める。後ろに /catchup の調べを引き継ぐ一言を足して送る",
        f"source = {q(source)}   # 代表の clone。ブランチごとの worktree はここから作る（置き場は {term.NAME} の worktrees.directory）",
        "copy_files = [   # git が追わないローカルだけのファイル。代表の clone で見つかった候補",
        *[f"  {q(f)}," for f in local],
        "]",
        '# copy_from = "<フォルダ>"   # copy_files を写す元。省けば代表の clone から',
        '# gh_user = "<ログイン名>"   # gh の有効なアカウントでこのリポジトリを読めないときだけ',
        "",
    ])


def _init(a: argparse.Namespace, ports: Ports) -> int:
    if not (a.repo and a.source):
        print("止めた: --init には --repo OWNER/NAME と --source <代表の clone> が要る")
        return 2
    path = config.path_of(a.config, os.environ)
    if os.path.exists(path):
        print(f"設定はもうある: {path}（上書きしない。足すなら手で書く）")
        return 1
    source = os.path.abspath(os.path.expanduser(a.source))
    origin = ports.origin(source)
    if origin != a.repo:
        # --check も同じ所（元の clone が、このリポジトリの clone でない）で止まる。書く前に知らせる
        print(f"止めた: --source の {source} は " + (f"origin が {origin} の clone で" if origin else "origin の在る git の clone でなく")
              + f"、--repo の {a.repo} と合わない（--repo に origin の OWNER/NAME を渡すか、そのリポジトリの clone を --source に渡す）")
        return 2
    local = [f for f in ports.git.ignored_files(source) if LOCAL_FILE.search(f)]
    second = os.path.join(os.path.dirname(path), "dispatch-second-prompt.md")
    seen = chat_talk.config_dirs(ports.env.get("HOME") or os.path.expanduser("~"))
    _write_new(path, _config_draft(a.repo, source, second, local, seen))
    if not os.path.exists(second):
        _write_new(second, "")
    print(f"書いた: {path}")
    print(f"2 ターン目の文: {second}（空。送りたい文を書く）")
    print("次: python3 dispatch.py --check")
    return 0


# 会社の形の下書き（--init-company）。フィールドの読み手は nodes/tree.py（name・description・skills）・roleload.py（gh_user・roles）・
# nodes/land.py（land）。名前は herdr の画面で読む物から決めた日本語（持ち主 2026-10-16。会社らしい名前・英語はやめた）:
# 役は 窓口・担当（受け持ちごとに keep）・作業（一度きり）・相談 の 4 つで、[[roles]] に書くのは 担当・作業・窓口（窓口は代表の clone の
# 会話で、組織の決まりを届けるために役の本文を持つ。相談は持ち主が直接話す会話で、会社ごとに要るときに足す）。受け持ちは会社ごとに
# 違うので、例を 1 つだけ <…> の置き字で書く
COMPANY_DRAFT = """# 会社の形: このリポジトリで部署（作業ごとの会話）を立てるときの、会社の名前・役・gh のアカウント・メインブランチへの入れ方。
# 読むのは works-dispatch（--tree・--task・--ask・--deliver・--land と、役を足すフック）。--init-company が書いた下書き。
# 書き方: works-dispatch の skills/dispatch/references/roles.md（役）と references/land.md（メインブランチに入れる）。
# 置き場は 2 つ。リポジトリの中（.claude/company.toml）なら commit すると同じリポジトリを使う人に効く。commit しない物は、
# dispatch の設定の置き場の companies/ に置く（--init-company --local）。両方に在れば、リポジトリの中の物を読む。
# <…> は置き字なので、受け持ちの名前と中身に直す（受け持ちを増やすなら、[[skills]] の項目を写して足す）。
# 役の本文の決まり（ブランチの名前・試験の回し方・メインブランチへの入れ方）は既定の例なので、このリポジトリの決まりに合わせて直す。

name = {name}   # 会社の名前（--tree と --ask の「会社/役」に出る。{term} ではリポジトリの親の作業場の名前になる）
description = {description}   # この会社が受ける仕事
gh_user = {gh_user}   # 部署の会話の gh が使うアカウント{gh_note}
default_role = "作業"   # --task で --role を省いたときの役
desk_role = "窓口"   # 本社で持ち主と話す会話の役（--desk で --role を省いたときの役）
# どの役の部署の会話にも、役の本文の前に足す会社の共通の本文（試験の回し方など、役をまたいで同じ決まり。役ごとに写すと、直すときに
# 全部の役を同時に直す要が出る）。本社の窓口の会話には足さない
# shared_instructions = "<どの部署にも効かせる決まり>"   # 長くなれば、ほかの役の本文と同じく 3 つの引用符で囲んで複数行で書く

# 受け持ち。1 つの受け持ちに担当が always で 1 人つき、担当の部署の名前（{term} の作業場の名前）は受け持ちの name にする。
# 担当の会話の始まりに、部署の名前と同じ name の受け持ちの description が足される。--tree にも出る
[[skills]]
id = "duty"
name = "<受け持ち>"
description = "<受け持ちのフォルダかプラグイン>の直し"
role = "担当"
# model = "sonnet"   # この受け持ちの部署を起動するときの --model（役の model より優先する。省けば役の値、それも無ければアカウントの既定）
# effort = "low"     # この受け持ちの部署を起動するときの --effort（役の effort より優先する。書ける値は役の effort と同じ）
# settings = {{ promptCacheTtl = "5m" }}   # この受け持ちの部署の --settings に、役の [roles.settings] の上から重ねる {chat} の設定
# lifetime = "until-idle"   # この受け持ちの部署の寿命（per-ask・until-idle・always。省けば役の lifetime）。until-idle は頼まれたときに立て、手が空いたら畳む
# rent_or_buy = false   # この受け持ちの部署に借りるか買うかの判断（キャッシュの寿命の前に短い文を送る keepalive と、費用で決める compact）を効かせない（省けば効かせる）

[[skills]]
id = "one-off"
name = "一度きりの作業"
description = "受け持ちの無い一度きりの作業と、担当が並べて進めたい作業を、一時の作業の部署で受ける"
role = "作業"

# 受け持ちで分けるか、役で分けるか: 受け持ち（上の [[skills]]）は、同じフォルダの直しを 1 人の担当の下で順番に進める形。受け持ちの
# model・effort・settings は、部署の名前が受け持ちの name と同じ部署と、「<受け持ち>：<何をするか>」の名前の一度きりの部署に効く。
# 同じ名前の部署は 1 つしか立たないので、受け持ちの名前の部署へのタスクは同時に走らず、1 件ずつ順に進む。
# 一度きりの仕事を並べて走らせ、仕事の種類（レビュー・直し・下調べなど）でモデルや effort を替えたいなら、受け持ちと担当を消し、
# 種類ごとに役を足す（--role で選び、部署の名前は自由に付ける）。例（# を外して使う。役の本文には、下の作業と同じく結果報告と --done まで書く）:
# [[roles]]
# name = "レビュー"   # 読むだけの仕事。判断が要るので opus
# model = "opus"
# effort = "medium"
# instructions = "頼まれた所を読んでレビューする。ファイルを直さず、commit もしない。…"
# deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
# [[roles]]
# name = "写し"       # タスクに書いた機械的な変更だけをする仕事。安いモデルでよい
# model = "sonnet"
# effort = "medium"
# instructions = "タスクに書いた変更だけをする。タスクに無い判断が要る所は変えずに、結果報告の未解決の質問に書く。…"
# deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]

# 役。部署を立てるときに --role で選ぶ（省けば default_role）。instructions は、その役の会話の頭に毎回足す役の本文
# deliver は結果報告する要約の必須の項目。担当と作業はコードの直しなので、差分と試験を返させる（省くと既定の 結論・決め手・未解決の質問・ブランチ
# になり、決め手に原典の URL を求める。調べものの役に向く）
# 「見直し」を足すと、main に入れる前に変更を見せた見直し役と判定（要約の頭書きの [review]）を求め、欠ければ送らない（skills/dispatch/references/deliver.md の「見直しのフィールド」）
# 担当: 受け持ちごとに always で 1 人（lifetime = "always" なので、--persistent を付けなくても always の部署で立つ。片付けで畳まれず、次のタスクを
# 同じ部署で受ける）。context = "new" なので、タスクごとに空の会話で受ける（前のタスクを結果報告し終えていれば、--ask が新しいタスクを打つ前に
# /clear を打つ。always の値打ちは記憶ではなく受け持ちごとの席〔順番を 1 本にする・宛先の名前・決まった窓〕で、前のタスクの記憶は
# 太るうえ、覚えた中身で書き直すと、ほかの部署が入れた行を消す）。引き継ぐなら context = "carry"（省いたときの値）。
# 最初のタスクと一緒に立てるなら --ask {plain}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク>。
# タスク無しで立てるなら --task <受け持ち> --branch <ブランチ> --role 担当 --brief <タスクのファイル>（--task には --brief が要る）
[[roles]]
name = "担当"
instructions = {duty}
deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
lifetime = "always"
context = "new"
# model = "opus"   # 部署を起動するときの --model（省けばアカウントの既定）
# effort = "high"  # 部署を起動するときの --effort（low・medium・high・xhigh・max・ultracode。inherit なら頼んだ会話と同じ。省けば既定）
# deliver_check = "<結果報告の検査のコマンド>"   # --deliver が部署の作業場のルートで走らせ、0 以外で終われば送らない（省けば検査しない）
# 部署の会話にだけ効かせる {chat} の設定（--settings で渡す。要らないプラグインを切るなどもここ）。
# autoMode.allow は、自動の権限の判定（auto mode の classifier）の組み込みの拒否への例外を文で書く（"$defaults" で組み込みの
# 決まりを残す）。--land はメインブランチへ fast-forward するので「Merge Without Review」として止められることがある。人のレビューの代わりに
# 会社の形の [land] のゲートを通す決まりであることを書いて、止めないようにする（https://code.claude.com/docs/en/auto-mode-config）
[roles.settings]
autoMode = {{ allow = ["$defaults", {land_allow}] }}
permissions = {{ deny = ["AskUserQuestion", "EnterWorktree"] }}   # 部署の画面は誰も見ていないので画面で問わせない。作業場からも出さない
# 自動の compact を、モデルの窓（文脈の上限）の何 % で打つか（1〜100。works-dispatch の鍵で、起動するときにその会話だけの環境変数
# {pct_env} に替える。窓が 1M なら {pct}% は約 {pct_tokens} 万トークン。長い会話の読み直しの費用を抑える）
autoCompactPercent = {pct}
# enabledPlugins = {{ "<プラグイン>@<マーケットプレイス>" = false }}

# 作業: 一度きりの作業をする一時の部署（タスクごとに立ち、結果報告して --done を打つと、そのターンの終わりに畳まれる）。
# --done は、ブランチがメインブランチに入っていない部署を断る（commit の無い部署は入っているとみなす）。[land] が none の会社で
# 入れるのが人なら、断られた部署は --done を打たずに止まり、入った後に窓口が --retire で畳む（本文にそう書いてある）
[[roles]]
name = "作業"
instructions = {work}
deliver = ["結論", "差分", "試験", "未解決の質問", "ブランチ"]
[roles.settings]
autoMode = {{ allow = ["$defaults", {land_allow}] }}
permissions = {{ deny = ["AskUserQuestion", "EnterWorktree"] }}   # 部署の画面は誰も見ていないので画面で問わせない。作業場からも出さない
autoCompactPercent = {pct}   # 理由は役「担当」の autoCompactPercent のコメント

# 相談: 持ち主が直接話して考えを詰める会話。要る会社だけ # を外して足す。always で、話の流れを引き継ぐ（context は省いて carry）
# [[roles]]
# name = "相談"
# instructions = "持ち主と話して考えを詰める。決まったことはタスクに書き直して窓口に渡す。"
# lifetime = "always"

# 窓口: 持ち主と話してタスクを配る、代表の clone の会話（部署ではない）。部署に頼む会話は、最初から本社（代表の clone）で起動して
# --desk で窓口にする（ほかの clone の会話から頼むと、タスクの本文とその結果報告はその clone の受信箱に置かれる。後で窓口を本社に移しても、
# その clone から頼んだタスクが全部結果報告されるまでは、その clone を消さない。消すと、まだ届いていない結果報告の置き場が無くなる）。
# 窓口の会話から --desk を打つと、この役の本文が次の会話の始まりから足される（組織の決まりを窓口に届けるため。コメントの決まりは、どの会話にも届かない）。本文を替えると、会話を引き継いで
# いる部署と窓口にも、次のターンの頭に今の本文が足される
# 役の名前を替えるときは、前の名前を former_names = ["<前の名前>"] に書く（前の名前で宛てたタスクと、前の名前を持つ部署が今の役に当たる）
[[roles]]
name = "窓口"
instructions = {desk}

# 部署の成果をメインブランチに入れる決まり（--land）。none は何もしない（入れるのは人）。
# pr はメインブランチへの PR を出して止まる。ff-after-ci はゲート（gate。CI のブランチの形か check）が緑ならメインブランチを fast-forward する。
# none 以外にしたら、担当と作業の本文の「push し」を「--land <自分の部署の名前> でメインブランチに入れ」に替える
[land]
mode = "none"
# gate = "check"
# check = "<ローカルの検証のコマンド>"

# 組織の決まり（この会社の作り方。部署の会話には届かないので、部署に守らせることは役の本文にも書く）
# - 役は 4 つ: 窓口（持ち主と話してタスクを配る、本社の会話。--desk で名付ける）・担当（受け持ちごとに always で 1 人）・作業（一度きりの
#   作業をする一時の部署）・相談（持ち主が直接話して考えを詰める会話。要る会社だけ [[roles]] に足す）。同じ受け持ちの直しは担当の
#   下で順番に進むので、同じファイルの取り合いにならない。
# - 名前は日本語で、{term} の画面で読んで分かる短い言葉にする。担当の部署の名前は受け持ちの名前（例: 「<受け持ち>」）、作業の部署の
#   名前は「<受け持ち>：<何をするか>」（作業場の名前になるので 12 字くらいまで）。会社の名前は {term} の親の作業場にだけ出るので、
#   部署の名前には付けない。
# - ブランチの名前は英小文字とハイフンにする（git と GitHub の URL で崩れないため）。直しは fix/…、足すものは feat/…、調べや下書きは work/…。
# - 担当へのタスクは部署の名前で宛てる（--ask <受け持ち>。部署の名前は役より先に当たる）。担当がまだ居ない受け持ちは
#   --ask {plain}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク> で、最初のタスクと一緒に立てる。頼んだ部署が依頼元になり、結果報告はそこに返る。
# - 担当の受け持ちの中の作業は、担当に頼む（窓口が作業に直に頼まない。同じファイルを 2 つの部署が触ると、後から入れた方が前の変更を消す）。
# - 結果報告の後に判断が要ることが出たら、画面に書いて止まらず、もう一度結果報告のコマンド（--deliver に --again を付ける）で返す（画面にだけ書いた問いは届かない）。
"""


# 役の本文の共通の終わり。組織の決まりのうち、部署が守ることを部署の会話に届ける（コメントは部署に届かない）
DRAFT_RETURN = ("完了したら作業のブランチに push し、要約を結果報告のコマンド（--deliver）で依頼元に返す。結果報告の後に判断が要ることが出たら、"
                "画面に書いて止まらず、もう一度結果報告のコマンドで返す（--again を付ける。画面にだけ書いた問いは依頼元に届かない）。")


DRAFT_BRANCH = "ブランチの名前は英小文字とハイフンにし、直しは fix/…、足すものは feat/…、調べや下書きは work/… にする。"


# 自動の権限の判定への例外（役の settings の autoMode.allow）。--land は、ゲートを通した後にメインブランチを fast-forward して push する
DRAFT_LAND_ALLOW = ("この部署が works-dispatch の --land（dispatch.py --land <自分の部署の名前>）で自分のブランチをメインブランチに入れること。"
                    "メインブランチへの取り込みは、人のレビューの代わりに、会社の形（.claude/company.toml）の [land] のゲートを通してから"
                    "fast-forward する決まりで、持ち主がこの会社の部署に許している。")


# 自動の権限の判定に止められたときの手。打ち直しで判定を回り込まず、窓口に入れてもらう
DRAFT_DENIED = ("--land が自動の権限の判定（auto mode）に止められたら、打ち直さず、窓口に --land <部署の名前> を打って入れてほしいと"
                "--ask <会社の名前> で依頼し、その番号を結果報告の未解決の質問の担当者に書いて返す（未解決の質問に書くだけでは窓口に届かない）。")


# commit に足す物の決まり。git add -A は、試験や検証が作った生成物（__pycache__ など。.gitignore の無いリポジトリ）までメインブランチに入れる
DRAFT_COMMIT = "commit に足すのは自分が触ったファイルだけにする（git add -A や git add . をしない）。"


DRAFT_DUTY = ("受け持ちを keep で預かる。自分の受け持ちは部署の名前で決まる。keep なので、作業場は同じまま、タスクごとに git fetch origin "
              "してから origin の既定のブランチからブランチを切って作業する。" + DRAFT_BRANCH + "ブランチを切った後、触るファイルをメインブランチから読み直してから"
              "書く（前のタスクで覚えた中身で書かない。覚えた中身で書くと、ほかの部署が入れた変更を消してしまう）。" + DRAFT_COMMIT + "並べて進めたい作業は作業に頼む"
              "（--ask {company}/作業 に --task <受け持ち>：<何をするか> --branch <ブランチ> を添える）。試験は触った所の物だけを回す。"
              + DRAFT_RETURN + DRAFT_DENIED + "受け持ちの外のファイルを変える必要が出たら、その受け持ちの担当に部署の名前で頼む（--ask <受け持ち>）。")


# 畳む部署の畳み方。書かないと、結果報告した部署が会話を残したまま並び続ける（2026-10-19 の works-factory の会社で、持ち主が指摘して足した）
DRAFT_DONE = ("結果報告し、ブランチがメインブランチに入ったら（commit の無いタスクなら結果報告の後に）、--done を打ってターンを終える。--done が"
              "「ブランチがメインブランチに入っていない」と断れば、git fetch origin してから打ち直し、それでも断れば --done を打たずに止まる"
              "（ブランチがメインブランチに入った後に窓口が --retire で畳む）。")


DRAFT_WORK = ("一度きりの作業をする。頼まれた所を直す。" + DRAFT_BRANCH + DRAFT_COMMIT + "試験は触った所の物だけを回す。" + DRAFT_RETURN
              + DRAFT_DENIED + DRAFT_DONE)


DRAFT_DESK = ("持ち主と話し、仕事をタスクに変えて部署に配る。自分ではファイルを直さない。受け持ちの中の仕事は、その担当に部署の名前で頼む"
              "（--ask <受け持ち>）。担当がまだ居ない受け持ちは --ask {company}/担当 --task <受け持ち> --branch <ブランチ> --text <タスク> で立てる。"
              "受け持ちの無い一度きりの作業だけを作業に頼む（--ask {company}/作業 --task <受け持ち>：<何をするか> --branch <ブランチ>）。"
              "担当の受け持ちの中の作業を、作業に直に頼まない（同じファイルを 2 つの部署が触ると、後から入れた方が前の変更を消す）。"
              + DRAFT_BRANCH + "担当と作業は、メインブランチに入れる決まり（会社の形の [land]）が none でなければ、自分で --land してメインブランチに入れてから"
              "結果報告する（窓口から頼まなくてよい）。担当や作業が「--land が自動の権限の判定に止められた」と返したら、窓口から "
              "--land <部署の名前> を打って入れる。結果報告は要約を読んで持ち主に伝える。結果報告の後も残っている部署（--clean の一覧に出る）は、"
              "ブランチがメインブランチに入っていれば --retire <部署の名前> で畳む。")


def _draft_gh_user(ports: Ports, candidates: Sequence[tuple[str | None, str]]) -> tuple[str, str] | tuple[None, str]:
    """下書きに書く gh_user と、その行の注記（1 行）。candidates は (アカウント, 注記) の先に試す並び（設定の [[repos]] の gh_user・origin の
    持ち主）で、鍵を `gh auth token --user` で取り出せる最初の物を書く（部署の会話は gh_user の鍵をそれで取り出す。origin の持ち主が組織なら
    取り出せないので飛ばす）。どれも取り出せなければ gh の今のアカウント。それも読めないか鍵を取り出せない（鍵を GH_TOKEN で渡している人など）
    なら書かず (None, 訳)。注記は TOML の 1 行の注記の中に置くので、gh の誤りの文は 1 行に畳む（複数行のまま入れると、2 行目が # の外に
    出て TOML が壊れる）。2026-10-19 に works-factory の会社で、gh の今のアカウント（会社の仕事のアカウント）が入り、リポジトリの持ち主の
    アカウントに手で直した。"""
    def one_line(e: object) -> str:
        return " ".join(str(e).split())[:160]
    for user, note in candidates:
        if not user:
            continue
        try:
            ports.gh.env_for(user, dict(ports.env))
        except ghx.GhError:  # noqa: S112
            continue   # 鍵を取り出せない候補（組織の名前など）は書けないので次へ。どれも駄目なら下の今のアカウントの訳を注記に出す
        return user, note
    try:
        user = ports.gh.login()
    except ghx.GhError as e:
        return None, f"。gh の今のアカウントを読めなかったので書かない（{one_line(e)}）。書かなければ、その人の今の gh の設定で動く"
    try:
        ports.gh.env_for(user, dict(ports.env))
    except ghx.GhError as e:
        return None, (f"。gh の今のアカウント {user} の鍵を gh auth token --user で取り出せないので書かない（GH_TOKEN で鍵を渡している"
                      f"ときなど。{one_line(e)}）。書かなければ、その人の今の gh の設定で動く")
    return user, ("（--init-company を打った時の gh の今のアカウント。リポジトリの持ち主のアカウントと違うなら直す）"
                  if any(u for u, _ in candidates) else "（--init-company を打った時の gh の今のアカウント）")


def _toml_text(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)   # TOML の基本の文字列と同じ書き方


def _company_draft(a: argparse.Namespace, ports: Ports, root: str) -> str:
    """会社の形の下書きの字。必ず TOML として読める形にする（読めなければ tomllib の例外で止める。作り手の誤り）。"""
    # 会社の名前は origin の OWNER/NAME の NAME（clone のフォルダの名前は、同じリポジトリの 2 つ目の clone で works-factory-co のように
    # 違う）。gh_user は設定の [[repos]] の gh_user、次に origin の持ち主を先に試す（2026-10-19 の works-factory の会社で両方を手で直した）
    owner, _, repo_name = (ports.origin(root) or "").partition("/")
    try:
        configured = config.repo_at(config.load(a.config, os.environ, missing_ok=True), root, ports.origin).gh_user
    except config.ConfigError:
        configured = None   # 設定が読めなくても下書きは書ける（--check が設定の誤りを出す）。gh_user は origin の持ち主から先を試す
    gh_user, gh_note = _draft_gh_user(ports, [(configured, "（dispatch の設定の [[repos]] の gh_user）"),
                                              (owner if repo_name else None, "（origin のリポジトリの持ち主のアカウント）")])
    q = _toml_text
    company = repo_name or os.path.basename(os.path.normpath(root))
    text = COMPANY_DRAFT.format(term=term.NAME, chat=chat.NAME, name=q(company), description=q("<この会社が受ける仕事を 1 行で>"), gh_user=q(gh_user or ""),
                                gh_note=gh_note, plain=" ".join(company.split()), duty=q(DRAFT_DUTY.format(company=company)),
                                work=q(DRAFT_WORK), desk=q(DRAFT_DESK.format(company=company)),
                                land_allow=q(DRAFT_LAND_ALLOW), pct=chat.AUTO_COMPACT_PCT_DEFAULT, pct_env=chat.AUTO_COMPACT_PCT_ENV,
                                pct_tokens=chat.MODEL_WINDOW * chat.AUTO_COMPACT_PCT_DEFAULT // 100 // 10000)
    if not gh_user:
        text = text.replace('gh_user = ""', '# gh_user = "<ログイン名>"')
    tomllib.loads(text)
    return text


def _init_company(a: argparse.Namespace, ports: Ports, cwd: str) -> int:
    """--init-company。会社の形の下書きを、リポジトリの中の .claude/company.toml（--local なら設定の置き場の companies/）に書く。
    在れば上書きしない。commit はしない（するかは利用者が決める）。"""
    place = os.path.expanduser(a.repo) if a.repo else cwd
    root = ports.common_of(place) if os.path.isdir(place) else None
    if not root:
        print(f"止めた: {place} が git のリポジトリでない（--repo に代表の clone のパスを渡すか、その clone の中から打つ）")
        return 2
    shared = os.path.join(root, *tree.INFO_FILE)
    own = tree.settings_info_path(config.folder_of(a.config, os.environ), root)
    path, other = (own, shared) if a.local else (shared, own)
    if os.path.exists(path):
        print(f"会社の形はもうある: {path}（上書きしない）")
        return 1
    _write_new(path, _company_draft(a, ports, root))
    print(f"書いた: {path}")
    if os.path.exists(other):
        print(f"注意: {other} にも会社の形が在る。読むのはリポジトリの中の物（origin の既定のブランチに commit された物が先）")
    where = "commit しない置き場に書いた。" if a.local else ""
    print(f"{where}名前・説明と、<…> の置き字（受け持ちの名前と中身）・役の本文を直す"
          + ("" if a.local else "。同じリポジトリを使う人にも効かせるなら commit する（commit しないなら --init-company --local で設定の置き場に書く）"))
    return 0
