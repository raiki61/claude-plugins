"""投稿の初見読みのゲート（gates/hooks/coldread-gate.py）が、どの形のコマンドを投稿と見て、どこを本文として読み手に渡すか。

COMMANDS の 1 行が、Bash のコマンド 1 本と求める答え。作りは答えごとに在る（gate_hook.py の stops・refused・passes・reads・silent）。
読み手は代役で、答えと、届いた字を試験が決める・読む（CI に claude も Keychain も無い）。
"""
import pathlib

import pytest
from gate_hook import CANNOT_START, DENIED, DOWN, POST, STUCK, UNPARSED, Case, Desk, Reader, fill, judge, passes, reads, refused, says, shell_path, silent, stops

COMMANDS = [
    silent("投稿以外の長いコマンドは素通し", "git status && echo «PAD»"),
    silent("gh の読み取りは素通し", "gh pr view 12 --json state # «PAD»"),
    silent("400 文字未満の返信は素通し", "gh issue comment 1 --body 'ありがとうございます'"),
    # 逃げ道 COLDREAD_SKIP=1 はエージェントに使わせない(持ち主の判断 2026-10-16)。書かれていても検査を外さず、
    # 書いた事実だけを記録に残す。持ち主が自分で出すときは Claude Code の ! か自分の端末で打つ(gates/README.md)
    stops("COLDREAD_SKIP=1 を付けても検査は外れない", "COLDREAD_SKIP=1 " + POST),
    # 本文や旗の値に逃げ道の文字列が入っていても、検査は外れない。「詰まり」を期待するのは、deny になった事実でなく
    # 読み役が実際に本文を読んだことまで見るため
    stops("本文が COLDREAD_SKIP=1 に言及するだけでは外れない",
         """gh issue comment 1 --body-file - <<'EOF'
«BODY»
検査を飛ばすときは COLDREAD_SKIP=1 を付けて再実行します。
«PAD»
EOF"""),
    stops("旗の値としての COLDREAD_SKIP=1 でも外れない", "gh issue comment 1 --body 'COLDREAD_SKIP=1 «LONG»'"),
    stops("cd の次の行に逃げ道を前置しても外れない",
         """cd /tmp
COLDREAD_SKIP=1 """ + POST),
    stops("&& の先に逃げ道を前置しても外れない", "cd /tmp && COLDREAD_SKIP=1 " + POST),
    refused("解析できないコマンドは、逃げ道を前置しても止める", "COLDREAD_SKIP=1 gh issue comment 1 --body '引用が閉じない «LONG»", UNPARSED),
    refused("本文ファイルが無ければ deny", "gh issue comment 1 --body-file «NOWHERE»/real.md # «PAD»"),
    passes("読み役が CLEAN なら通り、保証範囲の注が載る", POST, "通じやすさのみ"),
    stops("読み役の詰まりで deny になり指摘が載る", POST),
    passes("疑問のみなら通り、申し送りが載る", POST, "必要なら本文に反映して編集してよい", reader=says("question=期限はいつか")),
    stops("読み役の故障は止めて、持ち主に渡す案内を出す", POST, CANNOT_START, DOWN),
    # 行継続(`\` + 改行)。tokenize は改行を区切りの演算子として残すので、正規化しないと 1 つの
    # gh 呼び出しが複数の単純コマンドに割れる。旗だけが載った断片は gh 呼び出しと認識されず、
    # 本文旗が引数列から消えて「投稿でない」として無検査・無記録で素通しになっていた。
    # 2026-09-03 の issue 3 本は逃げ道で通った(記録は残る)が、同じ 3 本から逃げ道を外すと
    # この経路で記録の無い素通しになることを実測した——同じコマンドに独立した穴が 2 つ在った。
    # 4 形を張るのは折り返す位置で壊れ方が変わるため。期待を「詰まり」にするのは、
    # deny になった事実でなく読み役が実際に本文を読んだことまで見るため。
    stops("行継続: 旗の前で折り返してもゲートに掛かる",
         r"""gh issue comment 1 \
  --body '«LONG»'"""),
    stops("行継続: サブコマンドの後で折り返してもゲートに掛かる",
         r"""gh issue \
  comment 1 --body '«LONG»'"""),
    stops("行継続: gh api の本文をヒアドキュメント(-F body=@-)で渡し、旗ごとに折り返してもゲートに掛かる",
         r"""gh api repos/o/r/issues -X POST \
  -f title='t' \
  -F body=@- <<'EOF'
«BODY»
«PAD»
EOF"""),
    stops("行継続: CRLF で届いてもゲートに掛かる", "gh issue comment 1 \\\r\n  --body '«LONG»'"),
    # 単一引用の中の `\`+改行 は行継続ではない(シェルが畳まない)。畳むと本文が書かれたとおりに読み役へ渡らないので、届いた字を見る。
    # 印の後ろに \r が挟まっても「書かれたとおり」でない(2026-09-16 に windows-latest だけで起きた)
    reads("単一引用の中の改行は畳まず、本文が書かれたとおり読み役へ渡る", r"""gh issue comment 1 --body 'まえ\
うしろ «LONG»'""", "まえ\\\nうしろ"),
    # 注釈(#)。shlex の既定は行末まで読み捨てるので、区切りにしている改行まで消えて
    # 単純コマンドが融合し、先頭語が cd や echo になって gh が見えなくなる。
    # 行継続を畳むようにしたぶん融合の射程が「物理行」から「論理行」へ広がるので、
    # 塞ぐ側を張る(1 件目は今回の変更が入れた退行、2 件目は元から在った穴)
    stops("語中の # があっても行継続の先の本文旗を見失わない",
         r"""gh issue create -R o/r --title fix#123 \
  --body '«LONG»'"""),
    stops("注釈行の次の行の gh を見失わない",
         """cd /tmp  # 作業場所
gh issue comment 1 --body '«LONG»'"""),
    # 注釈と行継続は 1 パスで落とす。2 パスだと順序をどちらに置いても、bash が実行する gh を
    # 片方で見失う(どちらも gh スタブを PATH に置いた bash で「実行される」ことを実測):
    #   注釈が先   → 1 件目を落とす(行が連結されるので #y は語中の # であって注釈ではない)
    #   行継続が先 → 2 件目を落とす(注釈は行末で切れるので、その \ は注釈の一部)
    # 2 件同時に緑になるのは 1 パスのときだけなので、この 2 本で順序への逆戻りを縛る
    stops("行継続で連結した後の # は語中(注釈にせず、後ろの gh を残す)",
         r"""echo x\
#y; gh issue comment 1 --body '«LONG»'"""),
    stops(r"注釈の中の \ は行継続にしない(次の行の gh を残す)",
         r"""echo a # メモ \
gh issue comment 1 --body '«LONG»'"""),
    # シェルの予約語。( gh … ) は元からゲートに掛かるのに { gh …; } は抜ける、という
    # 「書き方だけで片方が抜ける」状態だった
    stops("{ } で括った gh もゲートに掛かる", "{ gh issue comment 1 --body '«LONG»'; }"),
    stops("if の then に置いた gh もゲートに掛かる", "if true; then gh issue comment 1 --body '«LONG»'; fi"),
    stops("while の do に置いた gh もゲートに掛かる", "while true; do gh issue comment 1 --body '«LONG»'; break; done"),
    # ゲートから漏れた投稿を数えられるようにする。sh -c は受容済みの限界(gates/README.md)だが、
    # 落ちた事実が 0 行なのは「投稿でなかった」と区別が付かず、押し出しの量を測れない
    silent("sh -c の中の gh は今も素通し(受容済みの限界)", """sh -c 'gh issue comment 1 --body "«LONG»"'"""),
    # 補完(読み手が推測で埋めた箇所)。詰まり 0 件で通る自信のある誤読を書き手に返すためのフィールドで、
    # 投稿は止めない。事故で最悪だった誤読(「いま CI が壊れている」)がこの型
    # 決めた形(JSON の findings)でない答えは、地の文で「無い」と書いてあっても「指摘ゼロ」と読まない
    # 2 行の地の文(短い 1 行の JSON でない答えは、認証の失敗か使用枠の上限の形として別に止める)
    passes("補完のみなら通り、埋めた中身が載る", POST, "推測で埋めた箇所", reader=says("guess=障害は今起きていると読んだ")),
    stops("補完は deny の指摘にも載る(直す機会があるのは deny の側)", POST, "補完: 障害は今起きている", reader=says("stuck=F3 が何か本文で解決できない", "guess=障害は今起きていると読んだ")),
    stops("JSON でない地の文の答えは、指摘ゼロと読まずに止める", POST, "決めた形", Reader("詰まりは無い。\n本文は将来の話をしている。\n".encode("utf-8"))),
    stops("deny の指摘は見出しで分ける(直す詰まりと、直さなくてよい補完)", POST, "止めてはいないが", reader=says("stuck=F3 が何か本文で解決できない", "guess=障害は今起きていると読んだ")),
    # 知らない種類の指摘を読み飛ばさない(読み飛ばすと、形の崩れた答えが指摘ゼロに見える)
    stops("知らない種類の指摘が在る答えは止める(読み飛ばして通さない)", POST, "決めた形", reader=says("blocker=F3 が何か本文で解決できない")),
    # misses.log は当たった旗の綴りだけを残す。コマンドの抜粋を残すと、gh secret set --body の値のような秘密そのものが平文で溜まる。
    # 記録に残る字を見る試験は、記録を書く形（sh -c の中の gh secret set）で見る。直に打つ gh secret set は記録を書かない
    silent("gh secret set は投稿でないので素通し", "gh secret set MY_TOKEN --body 'sk-secret-value-«PAD»'"),
    # ゲートの掛け方: 「本文を運ぶ旗」を、ヒアドキュメント盾置換+shlex トークン化+単純コマンド単位の帰属で見る
    stops("release create --notes-file もゲートに掛かる",
         """gh release create v9.9.9 --notes-file - <<'EOF'
«BODY»
«PAD»
EOF"""),
    stops("issue close --comment もゲートに掛かる", "gh issue close 9 --comment '«LONG»'"),
    silent("gh api graphql の長い読み取りは巻き込まない", "gh api graphql -f query='query { repository { pullRequest { comments(first: 50) { nodes { body } } } } } # «PAD»'"),
    stops("--body の長文が読み役に届く", "gh issue comment 1 --body '«LONG»'"),
    stops("-b 短縮形もゲートに掛かる", "gh pr comment 1 -b '«LONG»'"),
    stops("-F - (--body-file 短縮形)のヒアドキュメントもゲートに掛かる",
         """gh issue comment 1 -F - <<'EOF'
«BODY»
«PAD»
EOF"""),
    stops("release create -n 短縮形もゲートに掛かる", "gh release create v1 -n '«LONG»'"),
    stops("gh api -f body= もゲートに掛かる", "gh api repos/o/r/issues/1/comments -f body='«LONG»'"),
    # gh api は自分の旗を endpoint の前に置ける。読むだけの形を「サブコマンドを特定できない」で止めない（2026-10-15 に実測した誤り）。
    # 前に旗を置いた投稿は、旗の値ごと読み飛ばしたうえでゲートに掛かる
    silent("gh api の読み取りは、endpoint の前に値を取らない旗が在っても素通し", "for j in 1 2; do gh api --allow-escape-sequences repos/o/r/actions/jobs/$j/logs > w$j.log; done # «PAD»"),
    silent("gh api の読み取りは、endpoint の前に値を取る旗が在っても素通し", "gh api -X GET --jq .name --paginate repos/o/r/actions/jobs/1 # «PAD»"),
    stops("endpoint の前に旗を置いた gh api の投稿もゲートに掛かる", "gh api --silent -XPOST repos/o/r/issues/1/comments -f body='«LONG»'"),
    refused("gh api の知らない旗は今までどおり検査できない側に倒す", "gh api --no-such-flag repos/o/r/issues/1/comments -f body='«LONG»'"),
    stops("--input - の JSON 本文もゲートに掛かる",
         """gh api repos/o/r/issues/1/comments --input - <<'EOF'
{"body": "«LONG»"}
EOF"""),
    stops("graphql の mutation は body: の文字列を本文として読ませる", """gh api graphql -f query='mutation { addComment(input:{subjectId:"x", body:"«LONG»"}) }'"""),
    stops("列挙に無いサブコマンドでも本文の旗があればゲートに掛かる", "gh discussion comment 1 --body '«LONG»'"),
    stops("複合コマンド中の gh も判定する", "cd /tmp && gh issue comment 1 --body '«LONG»'"),
    stops("小文字・数字入りの環境変数前置でも gh を見失わない", "x1=1 gh issue comment 1 --body '«LONG»'"),
    stops("gist create - のヒアドキュメントもゲートに掛かる",
         """gh gist create - <<'EOF'
«BODY»
«PAD»
EOF"""),
    # gh agent-task create(Copilot のエージェントに仕事を渡す)の説明は GitHub へ出る本文。位置引数と -F のファイル・標準入力を読む(タスク 76475f)
    stops("gh agent-task create の位置引数の説明もゲートに掛かる", "gh agent-task create --base main '«LONG»'"),
    stops("gh agent-task の別名(gh agent create)の説明もゲートに掛かる", "gh agent create '«LONG»'"),
    stops("gh agent-task create -F - のヒアドキュメントもゲートに掛かる",
         """gh agent-task create -F - <<'EOF'
«BODY»
«PAD»
EOF"""),
    silent("gh agent-task create の -b はブランチ(--base)なので本文と見なさない", "gh agent-task create -b '«LONG»'"),
    # 帰属の負例: 旗が gh 以外のコマンドに付いていても巻き込まない
    silent("別コマンドの -b を gh の旗と誤認しない", "gh pr list --limit 100 && git checkout -b feature/x && echo '«PAD»'"),
    silent("引用の中の gh はコマンドと見なさない", "grep -r 'gh issue comment --body' . # «PAD»"),
    # --comment が真偽旗と分かっていないと、次の -b を値として食い、本文が位置引数に落ちて取りこぼす
    stops("pr review の --comment は真偽旗なので後続の -b を本文として拾う", "gh pr review 12 --comment -b '«LONG»'"),
    silent("pr review の --comment 自体は本文扱いしない", "gh pr review 12 --comment # «PAD»"),
    # 旗表・帰属の各分岐を個別に殺すテスト(消すとどれか 1 件だけが赤くなる形にする)
    stops("--旗=値 の密着形もゲートに掛かる", "gh issue comment 1 --body='«LONG»'"),
    stops("-b 値 の密着形もゲートに掛かる", "gh issue comment 1 -b'«LONG»'"),
    stops("release create --notes 長形もゲートに掛かる", "gh release create v1 --notes '«LONG»'"),
    stops("issue close -c 短縮形もゲートに掛かる", "gh issue close 9 -c '«LONG»'"),
    stops("command 前置越しの gh もゲートに掛かる", "command gh issue comment 1 --body '«LONG»'"),
    stops("絶対パス起動の gh もゲートに掛かる", "/usr/local/bin/gh issue comment 1 --body '«LONG»'"),
    stops("-R 前置があってもサブコマンドを見失わない", "gh -R o/r pr review 12 --comment -b '«LONG»'"),
    stops("-H 前置があっても graphql の mutation を見逃さない", """gh api -H 'X-Foo: bar' graphql -f query='mutation { addComment(input:{body:"«LONG»"}) }'"""),
    # リダイレクトは区切りではない(演算子と行き先だけを除く)。挟まれた本文を見失えば無検査で通る
    stops("本文旗の直後のリダイレクトで本文を見失わない", "gh issue comment 5 --body >&2 '«LONG»'"),
    stops("2>&1 を挟んでも本文を見失わない", "gh pr comment 123 --body 2>&1 '«LONG»'"),
    stops("出力リダイレクト付きでも本文を見失わない", "gh issue comment 5 --body '«LONG»' >/dev/null"),
    # 引用か \ の後の区切りの字だけの語は、シェルには字のままの引数。区切りと読むと、後ろの本文の旗が gh の引数から外れて無検査で通る
    stops("題が引用した ) だけでも、後ろの本文を見失わない", "gh issue create -t ')' --body '«LONG»'"),
    stops("題が引用した && だけでも、後ろの本文を見失わない", "gh issue create -t '&&' --body '«LONG»'"),
    stops("題が二重引用の ; だけでも、後ろの本文を見失わない", 'gh issue create -t ";" --body \'«LONG»\''),
    stops("題が引用した > だけでも、後ろの旗をリダイレクトの行き先と読まない", "gh issue create -t '>' --body '«LONG»'"),
    stops(r"題が \) だけでも、後ろの本文を見失わない", r"gh issue create -t \) --body '«LONG»'"),
    # 引用した区切りも、受け取ったコマンドが引数をつないでシェルに渡せば区切りになる。渡すコマンドの名前にも、前置にも依らず、後ろの gh を見る
    stops("parallel に渡す引用した && の後ろの gh もゲートに掛かる", "parallel cd {} '&&' gh issue comment 1 --body '«LONG»' ::: a b"),
    stops("xargs の後ろの ssh に渡す引用した && の後ろの gh もゲートに掛かる", "echo h | xargs -I{} ssh {} cd /r '&&' gh issue comment 1 --body '«LONG»'"),
    stops("展開だけの語の後ろの ssh に渡す引用した && の後ろの gh もゲートに掛かる", "$SUDO ssh h cd /r '&&' gh issue comment 1 --body '«LONG»'"),
    stops("find -exec の ssh に渡す引用した && の後ろの gh もゲートに掛かる", r"find . -exec ssh h cd /r '&&' gh issue comment 1 --body '«LONG»' \;"),
    stops("gh codespace ssh に渡す引用した && の後ろの gh もゲートに掛かる", "gh codespace ssh -c n -- cd /w '&&' gh issue comment 1 --body '«LONG»'"),
    stops("引用した括弧で囲んで渡した gh もゲートに掛かる", "ssh h '(' gh issue comment 1 --body '«LONG»' ')'"),
    stops("引用した && と括弧の後ろの gh もゲートに掛かる", "ssh h cd /r '&&' '(' gh issue comment 1 --body '«LONG»' ')'"),
    stops("sshpass の後ろの ssh に渡す引用した ; の後ろの gh もゲートに掛かる", r"sshpass -p x ssh h true \; gh issue comment 1 --body '«LONG»'"),
    # ヒアドキュメントのデリミタ記法(gh --help や人が実際に書く形)
    stops("二重引用符デリミタのヒアドキュメントもゲートに掛かる",
         """gh issue comment 1 --body-file - <<"EOF"
«BODY»
«PAD»
EOF"""),
    stops("ハイフン入りデリミタのヒアドキュメントもゲートに掛かる",
         """gh issue comment 1 --body-file - <<'JSON-EOF'
«BODY»
«PAD»
JSON-EOF"""),
    # 本文でない値を読み役へ送らない・投稿でない gh を止めない
    # 読み役に渡るのが JSON の殻だと、初見の読み手は本文でなくエスケープ済みの構造を読まされる
    passes("--input - の JSON は殻でなく .body が読み役に届く",
         """gh api repos/o/r/issues/1/comments --input - <<'EOF'
{"body": "«LONG»"}
EOF""", hides=("body",)),
    # 解析を打ち切る上限。超える入力を素通しにすると、長さで検査を外せる。
    # あわせて「解析中の想定外の例外は deny に倒す」も検査する(上限超過は ValueError 以外で投がる)
    refused("上限を超える長さのコマンドは deny し、上げ方を案内する", "gh issue comment 1 --body '«LONG»'", "COLDREAD_MAX_LEN", env=(("COLDREAD_MAX_LEN", "300"),)),
    # 引用が閉じない形は解析器が None を返す経路(例外ではない)
    refused("引用が閉じないコマンドは deny(fail-closed)", "gh issue comment 1 --body '«LONG»", UNPARSED),
    # 読み役の中で発火すると、読み役が読み役を起動する入れ子になる(外側はタイムアウトで無検査通過)
    silent("読み役の中では発火しない(入れ子を作らない)", "gh issue comment 1 --body '«LONG»'", env=(("COLDREAD_IN_READER", "1"),)),
    # 引用の中の ` や $( は展開されないので、本文の一部として読ませる(止めると普通の文章が通らない)
    stops("コードフェンスで始まる本文も読み役に届く",
         """gh issue comment 1 --body '```
«LONG»
```'"""),
    stops("単一引用の中の $( は展開されないので本文として読ませる", "gh issue comment 1 --body '$(cat x) と書く。«LONG»'"),
    # ヒアドキュメントは付いた単純コマンドに帰属させる(同じ行の別コマンドの中身を巻き込まない)
    silent("別コマンドのヒアドキュメントを gh の本文に混ぜない",
         """cat > /tmp/cfg.json <<'SEC'
{"api_key": "«LONG»"}
SEC
gh pr comment 123 -F - <<'BODY'
短い本文
BODY"""),
    # 解析器が読めなかったものは「投稿でない」ではなく「検査できない」に倒す(素通りにしない)
    stops("融合形の global 旗(--repo=)でもサブコマンドを見失わない", "gh --repo=o/r issue comment 1 -b '«LONG»'"),
    refused("未クォートのコマンド置換は検査できないので deny", "gh issue comment 1 --body $(cat /tmp/x) # «PAD»"),
    refused("バッククォートのコマンド置換も検査できないので deny", "gh issue comment 1 --body `cat /tmp/x` # «PAD»"),
    refused("知らない旗でサブコマンドを特定できないときは deny", "gh --unknown-flag=x issue comment 1 -b '«LONG»'"),
    stops("project edit の --readme もゲートに掛かる", "gh project edit 1 --readme '«LONG»'"),
    # mutation は body 以外のフィールドにもブロック文字列を書ける。中身を丸ごと本文として抜くと ID・
    # トークン・設定値まで読み役(外部プロセス)へ渡るので、body: のフィールドの値だけを抜く
    passes("graphql の mutation は body: のフィールドだけを読ませ、ほかのフィールドの値は読み役へ送らない",
         'gh api graphql -f query=\'mutation { addComment(input:{subjectId: """DB_PASSWORD=«PAD»""", body: """«BODY»"""}) }\'', hides=("DB_PASSWORD",)),
    # body のフィールドを持たない mutation(resolveReviewThread など)は投稿ではない。止めていた 57 件の往復の元
    silent("body のフィールドを持たない graphql の mutation は止めない",
         """gh api graphql -f query='mutation { resolveReviewThread(input:{threadId:"PRRT_x"}) { thread { isResolved } } }' # «PAD»"""),
    reads("graphql の mutation の body: $変数 は、-f で渡した値を読ませる",
         """gh api graphql -f query='mutation($b: String!) { addComment(input:{subjectId:"x", body: $b}) { clientMutationId } }' -f b='MARK_V «LONG»'""", "MARK_V"),
    refused("graphql の mutation の body: $変数 の値が無ければ止める",
         """gh api graphql -f query='mutation($b: String!) { addComment(input:{subjectId:"x", body: $b}) { clientMutationId } }' # «PAD»"""),
    # 短縮形は綴りが同じでも意味が違う。投稿でないサブコマンドの -b/-c/-n を本文と誤認すると、
    # ローカル操作の引数が読み役(外部プロセス)へ渡り、的外れな deny で作業も止まる
    silent("pr checkout の -b(ブランチ名)は本文扱いしない", "gh pr checkout 123 -b «BODY»«PAD»"),
    silent("issue develop の -n(ブランチ名)は本文扱いしない", "gh issue develop 5 -n «BODY»«PAD»"),
    silent("issue view の -c(--comments)は本文扱いしない", "gh issue view 12 -c # «PAD» «BODY»"),
    # gh api --input の中身は本文とは限らない(secrets の暗号値等)。.body を持つときだけ読ませる
    refused("api --input の .body でない長い JSON は読み役に送らず deny",
         """gh api -X PUT /repos/o/r/actions/secrets/K --input - <<'EOF'
{"encrypted_value": "«PAD»«PAD»", "key_id": "1"}
EOF"""),
    # secret/variable set は長い旗まで --body なので、綴りだけでは投稿と見分けられない
    silent("secret set の値(--body)は読み役に送らない", "gh secret set DEPLOY_KEY --body '«LONG»'"),
    silent("variable set の値(--body)は読み役に送らない", "gh variable set CONF --body '«LONG»'"),
    silent("workflow run の -F は本文ではないので止めない", "gh workflow run deploy.yml -F name=scully -F greeting=hello # «PAD»"),
    # ファイルの名前の無い gh gist create は標準入力を読む(- と同じ)ので、説明文の検査は短い中身のヒアドキュメントを付けて回す
    silent("gist create の説明文(-d)だけでは本文と見なさない",
         """gh gist create -d '«LONG»' - <<'EOF'
短い中身
EOF"""),
    refused("gist create にファイルの名前が無ければ、標準入力を本文と見る", "cat notes.md | gh gist create -d desc", "別プロセスからの stdin 渡し"),
    # 部分文字列で拾うと、gh コマンドの無い長文が「解析できない」で止まる(引用未終端で判別できる)
    silent("gh を含む語(highlight 等)だけでは解析に入らない", "echo it's a highlight of the day # «PAD»"),
    # 検査できない本文は、読める本文が同居していても握り潰さない
    refused("読める本文と同居しても、読めない本文ファイルは止める", "gh issue comment 1 --body '«LONG»' && gh pr comment 2 --body-file «NOWHERE»/x.md"),
    refused("--input の JSON ファイルが無ければ止める", "gh api repos/o/r/issues/1/comments --input «NOWHERE»/payload.json # «PAD»"),
    # --input - でヒアドキュメントを取り損ねると候補ゼロ・止めた理由ゼロになり、「投稿でない」と
    # 読まれて無検査で通る。兄弟の --body-file - と同じ向きに倒すことの検査
    refused("--input - にヒアドキュメントが無ければ検査できないので deny", "cat «NOWHERE»/payload.json | gh api repos/o/r/issues/1/comments --input - # «PAD»"),
    # 行末が CRLF のヒアドキュメント。\n 固定で照合すると開始行・終端行ともマッチせず、正しく書いた
    # 投稿が「stdin 渡し」という嘘の理由で止まる(--body-file)か、無検査で通る(--input)
    stops("行末が CRLF のヒアドキュメントでも本文を取り出す", "gh issue comment 1 --body-file - <<'EOF'\r\n«BODY»\r\n«PAD»\r\nEOF\r"),
    stops("CRLF のヒアドキュメントを --input - で渡しても本文を検査する", 'gh api repos/o/r/issues/1/comments --input - <<\'EOF\'\r\n{"body": "«BODY»«PAD»"}\r\nEOF\r'),
    refused("-F(--body-file 短縮形)の本文ファイルが無ければ止める", "gh pr create -t T -F «NOWHERE»/body.md # «PAD»"),
    refused("パイプの stdin は検査できないので deny", "cat «NOWHERE»/b.md | gh issue comment 1 --body-file - # «PAD»"),
    refused("変数渡しの本文は検査できないので deny", 'gh issue comment 1 --body "$BODY" # «PAD»'),
    refused("引用が閉じない gh コマンドは deny(fail-closed)", "gh issue comment 1 --body 'これは閉じない引用 «PAD»", UNPARSED),
    # 倒れ先の検査: 読み役出力が UTF-8 で読めないときは deny に倒す(復号を errors="replace" に
    # 緩めると詰まりマーカーが化けて無音 allow になる——それを赤くする回帰テスト)
    stops("読み役出力が UTF-8 でないときは deny に倒す", POST, CANNOT_START, Reader("詰まり: 読めない\n".encode("cp932"))),
    # stdio の UTF-8 固定を OS 非依存で検査する(reconfigure が消えると cp1252 強制下で
    # UnicodeEncodeError → exit 1 = フック素通りになり、この 1 件が赤くなる)
    stops("stdio を cp1252 に強制しても deny 文言が出る", POST, env=(("PYTHONIOENCODING", "cp1252"),)),
    # 行を足すときは、消すとどれか 1 件だけが赤くなる形にする
]


@pytest.mark.parametrize("case", COMMANDS, ids=lambda case: case.was)
def test_command(case: Case, desk: Desk, tmp_path: pathlib.Path) -> None:
    # 本文ファイルが無い検査の置き場は、作らないので無いと決まる（/tmp/body.md のような決め打ちは、ほかの会話の下書きが在ると赤になった）
    command = fill(case.command, {"NOWHERE": shell_path(tmp_path / "no-such-dir")})
    judge(case, desk.post(command, case.reader, env=case.env))


# ---- 逃げ道（COLDREAD_SKIP=1。もう効かない） ----
def test_a_refused_skip_is_logged(desk: Desk) -> None:
    """効かせなかった逃げ道も記録に残る"""
    desk.post(fill("COLDREAD_SKIP=1 " + POST), STUCK)
    assert any("refused" in line for line in desk.log("skip.log")), desk.log("skip.log")


@pytest.mark.parametrize("command, reader, text", [("COLDREAD_SKIP=1 " + POST, STUCK, DENIED), (POST, DOWN, CANNOT_START)], ids=[
    "止めた理由の文は、逃げ道を付けて出せと案内しない", "読み役の故障の理由の文も、逃げ道を案内しない"])
def test_the_reason_offers_no_way_around(desk: Desk, command: str, reader: Reader, text: str) -> None:
    # 逃げ道（COLDREAD_SKIP=1）を付けて出せと案内しない（持ち主の判断 2026-10-16）
    shown = desk.post(fill(command), reader)
    assert text in shown.text
    assert "COLDREAD_SKIP=1 を付け" not in shown.text and "でその本文を出す" not in shown.text, shown.text


# ---- ゲートから漏れた投稿の記録（misses.log） ----
def misses(desk: Desk, command: str) -> list[list[str]]:
    desk.post(fill(command))
    return [line.split("\t")[1:] for line in desk.log("misses.log")]


def test_a_missed_post_is_counted_by_its_flag(desk: Desk) -> None:
    """ゲートから漏れた投稿は旗の綴りだけ misses.log に残る"""
    assert misses(desk, """sh -c 'gh issue comment 1 --body "«LONG»"'""") == [["--body", "sh"]]


def test_a_secret_never_reaches_the_log(desk: Desk) -> None:
    """misses.log に秘密の値を残さない

    コマンドの抜粋を残すと、gh secret set --body の値のような秘密そのものが平文で溜まる。見るのは、漏れた物の記録に実際に落ちる形
    （sh -c の中の gh secret set。直に打つ gh secret set は記録を書かない）"""
    assert misses(desk, """sh -c 'gh secret set MY_TOKEN --body "sk-secret-value-«PAD»"'""") == [["--body", "sh"]]


def test_short_commands_are_counted_and_heredoc_bodies_are_not(desk: Desk) -> None:
    """misses.log は短いコマンドの落ちも旗と先頭の語で残し、ヒアドキュメントの中身の綴りは数えない"""
    desk.post("sh -c 'gh issue comment 1 --body hi'")
    assert misses(desk, "cat > /dev/null <<'EOF'\ngh issue comment 1 --body の書き方の説明\nEOF\ngh pr view 1") == [["--body", "sh"]]


# ---- 読めない入力 ----
def test_an_unreadable_input_does_not_pass(desk: Desk) -> None:
    """投稿のゲートは、読めないフックの入力を通さない"""
    assert "フックの入力(JSON)を読めない" in desk.run("coldread-gate.py", b"not json").text


def test_the_documents_mouth_tells_an_unreadable_input(desk: Desk) -> None:
    """ローカルの文書の口は、読めないフックの入力を黙って捨てず標準エラーに出す

    止める物が無いので、止めない"""
    shown = desk.run("coldread-gate.py", b"[1]", "docs-record")
    assert "フックの入力(JSON)を読めない" in shown.err and not shown.text, shown
