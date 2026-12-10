# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- attention・works-dispatch・tiers・rent-or-buy・multi-account・login-shell の部品とツール ----
scope attention tests/catchup tests/changemap tests/reflect tests/attention-run-python
# ---- attention/catchup: 1 件の PR / issue の「前回から何が起きたか」 ----
# 取得(gh / GraphQL)はテストの外。ここで検査するのは材料 → 出力の規則だけで、取得をモックすると
# 検査対象が自分で書いたモックになる
CU_CASE="$ROOT/tests/catchup-case.py"

expect_output 0 "レビュー結果です。block が 1 件あります" \
    "catchup: 自分の最後の発言が「私が最後にしたこと」になる" "$PY_BIN" "$CU_CASE" mine
expect_output 0 "自分宛の依頼が来ていて、その後に自分は発言していない" \
    "catchup: 依頼ボタンも未解決スレッドも無い名指しの依頼をターンとして拾う" \
    "$PY_BIN" "$CU_CASE" mine
expect_output 0 "人にしか判断できない 3 点" \
    "catchup: 依頼が「渡された時点」より前でも拾う" "$PY_BIN" "$CU_CASE" ask-before-handover
expect_output 0 "で自分に渡された" \
    "catchup: 未発言の件はそう言う（作成時に落とさず、渡された時点を出す）" \
    "$PY_BIN" "$CU_CASE" ask-before-handover
expect_output 0 "レビュアー · ● 自分の番" \
    "catchup: レビュー依頼が来ていれば立場はレビュアー" "$PY_BIN" "$CU_CASE" ask-before-handover
expect_output 0 "レビュー依頼 を出している" \
    "catchup: 本文の依頼を優先しつつ、後から押された依頼ボタンも申し送る" \
    "$PY_BIN" "$CU_CASE" ask-prefers-text
expect_output 0 "未参加 · ○ 待ち — レビュー待ち: someone" \
    "catchup: 依頼も担当も発言も無ければ「私の番」ではなく、立場は未参加" "$PY_BIN" "$CU_CASE" waiting
expect_output 0 "実装者（作者） · ● 自分の番" \
    "catchup: 作者なら立場は実装者" "$PY_BIN" "$CU_CASE" ci-unknown-conclusion
expect_output 0 "    - CI 赤は作者（自分）しか外せない" \
    "catchup: 知らない conclusion は赤に倒す。理由が複数なら箇条書き" \
    "$PY_BIN" "$CU_CASE" ci-unknown-conclusion
expect_output 0 "赤 1 件（deploy）" \
    "catchup: 赤いチェックの名前を出す" "$PY_BIN" "$CU_CASE" ci-unknown-conclusion
expect_output 0 "lint  https://example.invalid/runs/1" \
    "catchup: 赤いチェックに行き先の URL を添える" "$PY_BIN" "$CU_CASE" ci-red-url
expect_output 0 "CI が落ちた理由（上の URL か gh pr checks で見る）" \
    "catchup: 焦点で CI の材料を外したときは、落ちた理由は見ていないと断り、CI を付ける口を書く" \
    "$PY_BIN" "$CU_CASE" ci-red-url
expect_output 0 "実行中 1 件" \
    "catchup: 走っている最中は赤にも緑にも数えない" "$PY_BIN" "$CU_CASE" ci-running
expect_output 0 "書きかけのレビューが未送信" \
    "catchup: 未送信レビューを自分の宿題として出す" "$PY_BIN" "$CU_CASE" pending-review
expect_output 0 "その後に起きたこと — 0 件" \
    "catchup: 未送信レビューを時系列に混ぜない（相手には届いていない）" \
    "$PY_BIN" "$CU_CASE" pending-review
expect_output 0 "未解決スレッド 1 件で相手が返している（自分が返すターン）" \
    "catchup: 自分が入っている未解決スレッドの返答をターンとして拾う" \
    "$PY_BIN" "$CU_CASE" thread-turn
expect_output 0 "CI: 報告なし" \
    "catchup: チェックが 1 本も無い状態を「全 pass」と言わない" "$PY_BIN" "$CU_CASE" no-checks
expect_output 0 "この件で自分はまだ何もしていない" \
    "catchup: 触っていない件はそう言う" "$PY_BIN" "$CU_CASE" no-checks
expect_output 0 "まだ承認されていない（REVIEW_REQUIRED）" \
    "catchup: API の値をそのまま出さず、中身を先に書いて原語を括弧で添える" \
    "$PY_BIN" "$CU_CASE" waiting
expect_output 0 "コメントの古い方 139 件（140 件中、新しい 1 件だけ取った）" \
    "catchup: 取得上限に当たったら黙って切らず、何を見落としうるかまで申告する" \
    "$PY_BIN" "$CU_CASE" cap
expect_output 0 "（本文なし）" \
    "catchup: 引用だけの本文を発言の中身として扱わない" "$PY_BIN" "$CU_CASE" quote-only
expect_output 0 "その後に起きたこと — 0 件" \
    "catchup: login に結び付いていない commit を、ローカルの git config の user.email と照合して自分の push にする" \
    "$PY_BIN" "$CU_CASE" push-alias
expect_output 0 "me-git が push" \
    "catchup: メールが一致しなければ、結び付いていない commit は名前のまま他人として出す（名前では照合しない）" \
    "$PY_BIN" "$CU_CASE" push-stranger
expect_output 0 "結び付いていない commit（名前: me-git）が誰のものか" \
    "catchup: 照合に外れた結び付き無しの commit を末尾で申告する" \
    "$PY_BIN" "$CU_CASE" push-stranger
expect_output 0 "自分の最後の発言（" \
    "catchup: 自分の件で本文なしの承認と解決済みスレッドは「求められていること」に拾わない" \
    "$PY_BIN" "$CU_CASE" ask-on-my-item-empty
expect_output 0 "レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）" \
    "catchup: 自分の PR でレビュー依頼が誰にも出ていなければ、渡すのは私" \
    "$PY_BIN" "$CU_CASE" own-pr-unrequested
expect_output 0 "未参加 · ● 自分の番 — 自分宛の依頼が来ていて" \
    "catchup: 名指しで呼ばれただけの件は「未参加 · 私の番」（どちらでもないと断定しない）" \
    "$PY_BIN" "$CU_CASE" mentioned-outsider
expect_output 0 "再確認をお願いします" \
    "catchup: push は返事ではない——最後の痕跡が push でも、依頼は最後の発言より後から探す" \
    "$PY_BIN" "$CU_CASE" push-not-cutoff
expect_output 0 "名指しはない。自分の件への発言" \
    "catchup: 自分の件では名指しの無い発言も最後の 1 件を拾い、名指しが無いと断る" \
    "$PY_BIN" "$CU_CASE" ask-on-my-item
expect_output 0 "問いかは本文で確かめる" \
    "catchup: 名指しの無い発言は、問いかどうかを機械で決めずにターンの理由に書く" \
    "$PY_BIN" "$CU_CASE" ask-on-my-item
expect_output 0 "その後に起きたこと — 0 件" \
    "catchup: 参照（他の PR がこの番号を書いた）を出来事に数えない" \
    "$PY_BIN" "$CU_CASE" refs-not-events
expect_output 0 "#99 別の PR" \
    "catchup: 参照はつながっている先に置く" "$PY_BIN" "$CU_CASE" refs-not-events
expect_output 0 "○ 待ち — レビュー待ち: someone" \
    "catchup: 自分の PR の assignee は、それだけでは「私の番」の理由にならない" \
    "$PY_BIN" "$CU_CASE" assignee-own-pr
expect_output 0 "担当 · ● 自分の番 — 自分が担当（assignee）" \
    "catchup: issue では担当がターンの根拠で、立場も担当" "$PY_BIN" "$CU_CASE" issue-assignee
expect_output 0 "ISSUE_UNSEEN_OK" \
    "catchup: issue の「見ていないもの」に diff を書かず、本文は上限で切れた分だけ申告する" \
    "$PY_BIN" "$CU_CASE" issue-not-seen
expect_output 1 "使い方" \
    "catchup: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" "$PY_BIN" "$CU_CASE"
expect_output 1 "番号か PR / issue の URL、ローカルの commit を渡す" \
    "catchup: 番号でも URL でもない引数は、gh を叩く前に落とす" \
    "$PY_BIN" "$ROOT/attention/scripts/catchup.py" abc
expect_output 1 "対象は 1 つだけ渡す" \
    "catchup: 対象を 2 つ渡したら gh を叩く前に落とす" \
    "$PY_BIN" "$ROOT/attention/scripts/catchup.py" 1 2
expect_output 0 "SPLIT_OK" \
    "catchup: 引数の語を対象と焦点（指摘・地図・CI）に分ける。焦点だけ・引数なしは今のブランチ" \
    "$PY_BIN" "$CU_CASE" split-words
expect_output 0 "TAILS_OK" \
    "catchup: 末尾の材料は有れば全部出す（自分の PR にも地図）。焦点はその 1 つに絞り、issue には無い" \
    "$PY_BIN" "$CU_CASE" tails-by-existence
expect_output 0 "WORDING_OK" \
    "catchup: 焦点なしの既定では、赤なら CI の材料が付くので「見ていない」と断らず、PR なら地図が付くと言う" \
    "$PY_BIN" "$CU_CASE" tails-default-wording
expect_output 0 "THREADS_OK" \
    "catchup: 指摘の材料は相手の発言がある未解決スレッドだけ。相手の最後の発言と head の前後の行、file の外の行はそう言う" \
    "$PY_BIN" "$CU_CASE" threads-material
expect_output 0 "SINCE_OK" \
    "catchup: 私が返すターンで相手が私の発言の後に返した件は、私の発言以降の変更を今の姿に帯で出す。共通の字下げは落とし、代入の文字列リテラルの中は畳む。字下げのある def も関数の境目" \
    "$PY_BIN" "$CU_CASE" threads-since
expect_output 0 "BRANCH_OK" \
    "catchup: ブランチ名の番号は区切りに挟まれた数字だけ（版の数字を番号にせず、1 桁は通す）" \
    "$PY_BIN" "$CU_CASE" branch-number
expect_output 0 "CI_OK" \
    "catchup: CI の材料は Actions の run だけログを取り、行頭の印を落として最後の ##[error] までにする" \
    "$PY_BIN" "$CU_CASE" ci-material
expect_output 0 "BODY_OK" \
    "catchup: 本文の材料は作者の本文を 60 行まで（--full で全部）、閉じる issue は冒頭 12 行。行は 1 文字も変えない" \
    "$PY_BIN" "$CU_CASE" body-material
expect_output 0 "REFS_OK" \
    "catchup: 本文が # で指す番号の冒頭を 3 件まで出す（自分・閉じる issue・URL の fragment は除く。PR は PR と言う）" \
    "$PY_BIN" "$CU_CASE" body-refs
expect_output 0 "STACKED_OK" \
    "catchup: 取り込み先が既定ブランチでなければそのブランチとブランチの PR（fork の同名は除く）を出し、上に積む open PR は 3 件＋「他にもある」" \
    "$PY_BIN" "$CU_CASE" stacked
expect_output 0 "STACKED_OK" \
    "catchup: 取り込み先が既定ブランチなら取り込み先の行は出ない" \
    "$PY_BIN" "$CU_CASE" stacked-default
expect_output 0 "SUGGESTED_OK" \
    "catchup: 依頼先の候補（GitHub の提案）は持ち主の PR で今の依頼が無く、人に依頼したことが無いか依頼が外れてレビューが付いていないときに根拠つきで出し、空なら「なし」、依頼・依頼後のレビューなら出ない。作者以外の人だけが担当でレビューが無ければ作者でなく担当に出す" \
    "$PY_BIN" "$CU_CASE" suggested
expect_output 0 "FORMAL_OK" \
    "catchup: 作者以外の人のレビューが付いて依頼が残っていない自分の PR は再依頼のターン（人宛の依頼の記録が無ければ理由を言い分けて候補も出す。Bot 宛と混ざっても並びに依らず人宛を拾う）、レビューの無い作者以外だけの担当なら担当待ち、依頼が外れただけ・作者自身や Bot のレビュー・Bot 宛や依頼先が null の依頼だけなら今どおり未依頼、Team への依頼は待ちで時系列に名前で出す、reviewDecision が null でも意見から導かず再依頼のターン、依頼の出来事の窓が埋まり hasPreviousPage が偽でないときだけ見ていないものに出し、自分の PR で分け方が変わる読み違いを添える、QUERY が判定の頼る選択（依頼先と作者の __typename・依頼の出来事の itemTypes と pageInfo）を取る（#1901）。持ち主は /whose-turn と同じ lib/turn.py の owners で、作者以外の人だけが担当の PR は下書き・CI 赤・衝突・要修正・マージのターンを担当へ移し、依頼の記録か他人のレビューがあれば依頼先を決めるターンは作者に残す。変更要求の全員に人として依頼し直していれば要修正を立てない（#1843）。assignee の種別が取れない GitHub では作者が持ち、見ていないものに出す" \
    "$PY_BIN" "$CU_CASE" formal-state
expect_output 0 "FETCH_OK" \
    "catchup: assignedActors の無い GitHub では種別なしで取り直して印を付け、ほかの GraphQL エラーと gh の失敗では止まる。504 は本文に errors があってもやり直す" \
    "$PY_BIN" "$CU_CASE" fetch-legacy
expect_output 0 "SINCE_OK" \
    "catchup: 私の痕跡以降に変わった file——基準がレビューなら厳密、作者側の commit だけ file を取り取り込みは数だけ、status は git の 1 文字で最後の commit のもの" \
    "$PY_BIN" "$CU_CASE" since-review
expect_output 0 "SINCE_OK" \
    "catchup: 基準が本文コメントなら commit の日付で置いた近似と断り、最初の commit より前ならセクションを出さない" \
    "$PY_BIN" "$CU_CASE" since-approx
expect_output 0 "SINCE_OK" \
    "catchup: 基準の commit が履歴に無ければ（rebase / amend）その 1 行だけで、file は取りに行かない" \
    "$PY_BIN" "$CU_CASE" since-rewritten
expect_output 0 "SINCE_OK" \
    "catchup: allCommits が 100 本で切れていて基準が窓に無ければ「書き換え」と断定せず、取っていないと言う" \
    "$PY_BIN" "$CU_CASE" since-outside
expect_output 0 "MAP_JUMPS_OK" \
    "catchup: 地図の変更に、各枠の前の飛び先 path:行 と見出しの断り。散文（md）も枠、新規は path:1、削除 file だけ飛び先が無い" \
    "$PY_BIN" "$CU_CASE" map-jumps

expect_output 0 "OK" \
    "catchup: ブランチ名で呼ぶと移る（ローカルのブランチ／origin にだけ有るブランチは作って／既に居る／未コミットで移らない）。移ったブランチでは既定ブランチより先の commit の変更が木と枠で出て、main では出ない" \
    "$PY_BIN" "$ROOT/tests/catchup-switch-case.py" branch-name

expect_output 0 "SINCE_BIG_OK" \
    "catchup: 私の発言以降の変更の最初の枠は、1 枠で上限の行数を超えても出す（何も出さずに「残り 1 枠」だけ言わない）" \
    "$PY_BIN" "$CU_CASE" threads-since-big

expect_output 0 "THREAD_RULES_OK" \
    "catchup: スレッドの私が返すターンは理由・依頼・指摘の材料で同じ式——bot の発言は数えない・人の PR の他の人同士のスレッドは私のターンでない・自分の PR の新しい指摘は私のターン・待つスレッドが 2 つなら新しい返事を依頼にする" \
    "$PY_BIN" "$CU_CASE" thread-turn-rules

expect_output 0 "GIT_FAILED_OK" \
    "catchup: git が読めなかった（timeout など）とき、範囲・既定ブランチより先・未コミットの変更で「変更なし」と断定せず、読めなかったと書く" \
    "$PY_BIN" "$CU_CASE" git-failed

expect_output 0 "RANGE_DOTTED_OK" \
    "catchup: 範囲の両端は . を含んでよい（v1.2.0..v1.3.0 のタグ・release/1.2...HEAD）。最初の .. が区切り" \
    "$PY_BIN" "$CU_CASE" range-dotted

expect_output 0 "CAP_CHECKS_OK" \
    "catchup: CI のチェックが取得の上限を超えていれば、取った分だけで全 pass と言い切らず、残りを見ていないものに書く。CI の行も「取った N 件は全 pass」と言い、HTML の札を緑にしない" \
    "$PY_BIN" "$CU_CASE" cap-checks

expect_output 0 "THREADS_QUOTE_OK" \
    "catchup: 指摘の相手の発言が引用行だけ（alert 記法）なら全文を空で出さずにそのまま出す。引用と本文が混ざれば引用を落とす" \
    "$PY_BIN" "$CU_CASE" threads-quote-only

expect_output 0 "THREADS_LEFT_OK" \
    "catchup: 削除された行への指摘（diffSide が LEFT）は head の同じ番号の行を出さず、端末は削除された側と言い、HTML の抜粋は削除された行の前後" \
    "$PY_BIN" "$CU_CASE" threads-left

expect_output 0 "THREAD_SPEAKER_AND_MENTIONS_OK" \
    "catchup: @Me は me への呼びかけ・他の人同士のスレッドを私が最後に発言したと言わない・空行で終わる引用だけの発言も全文を出す・自分の PR の未返信の指摘を 1 行目の理由に数える・削除された行の場所に base の版と添える・渡した PR で担当の仲間が返したスレッドを私のターンにしない" \
    "$PY_BIN" "$CU_CASE" thread-speaker-and-mentions

expect_output 0 "ASK_CONDITIONS_AND_SIDE_THREADS_OK" \
    "catchup: 私の後の発言より前の指摘を依頼にしない・担当に渡した自分の PR の新しい指摘を私のターンにしない・解決済みのスレッドの @me を依頼にしない・CI の材料も見ていない残りを断る・削除された側の行への指摘で file まるごとを枠にしない・HTML も持ち主の側の人が最後に返したと言う・commit の無いリポジトリでも HTML に差分を出す" \
    "$PY_BIN" "$CU_CASE" ask-conditions-and-side-threads

expect_output 0 "HANDED_PR_REASONS_AND_THREAD_ORDER_OK" \
    "catchup: 担当に渡した自分の PR で、レビュアーの新しい指摘・担当が返したスレッド・名指しの無いコメントを 1 行目の私の番の理由と依頼にしない・削除された側の行への指摘でも私の発言以降に変わったかを出す・私が返すターンのスレッドを一覧の先に出す・依頼は私が入っているスレッドの返事を先に取る・HTML の差分も複写先を元との差にしない" \
    "$PY_BIN" "$CU_CASE" handed-pr-reasons-and-thread-order
expect_output 0 "ASSIGNEE_THREAD_AND_PUSH_ATTRIBUTION_OK" \
    "catchup: 担当に渡した自分の PR で担当が立てたスレッドを私のターンにする・名指しの無い発言を見ていないのに「私の件への発言も無い」と言わない・日付のブランチ名の年を番号にしない・他の人が rebase した私の commit を私の push に数えない" \
    "$PY_BIN" "$CU_CASE" assignee-thread-and-push-attribution
expect_output 0 "ISSUE_ASKS_AND_ASSIGNEE_THREAD_TURNS_OK" \
    "catchup: ほかの人だけが assignee の自分の issue で名指しの無い発言を私への依頼に読まない・他の人の commit を私が rebase して push したら私の push に数える・持ち主でない共同の担当に作者のスレッドのターンを立てない・担当が立てて重ねて聞いたスレッドを私のターンにする" \
    "$PY_BIN" "$CU_CASE" issue-asks-and-assignee-thread-turns
expect_output 0 "THREAD_TURNS_MATCH_WHOSE_TURN_OK" \
    "catchup: スレッドのターンを /whose-turn と同じ式で決める——担当に渡した PR で担当のメモや私も書いたスレッドにレビュアーが返したら担当のターン、ほかの人の PR で作者でないレビュアーが重ねたら作者のターン" \
    "$PY_BIN" "$CU_CASE" thread-turns-match-whose-turn
expect_output 0 "BOT_ASSIGNEE_ISSUE_AND_HEAD_LINES_OK" \
    "catchup: Bot だけが assignee の自分の issue で名指しの無い発言を依頼に読む・私が rebase して push した結び付き無しの commit を挙げない・変わった file を path 順に並べる・head の file の行を改行でだけ分ける" \
    "$PY_BIN" "$CU_CASE" bot-assignee-issue-and-head-lines
expect_output 0 "OWED_THREAD_STAYS_IN_ASK_OK" \
    "catchup: 私が返すターンのスレッドは、ほかの所で後から私が発言しても依頼から落とさない" \
    "$PY_BIN" "$CU_CASE" owed-thread-stays-in-ask

expect_output 0 "BRANCH_WIRING_OK" \
    "catchup: ブランチ名で呼んだ回の配線——origin にだけ在る PR の無いブランチは origin/<名前> の tip を commit として出し、引けなければ理由で止まる。移れた先に PR が無ければ移った行を出し「移らない」と言わない（HTML のローカルのセクションにも残す）" \
    "$PY_BIN" "$CU_CASE" branch-wiring

expect_output 0 "WIRING_OK" \
    "catchup: main() の受け口の配線——焦点の断りは人の語（内部 key を出さない）、commit の 地図 は断らない、none の --frame は PR か commit に案内して止まる、commit の --switch は移る先が無いと言う" \
    "$PY_BIN" "$CU_CASE" main-wiring

expect_output 0 "COMMIT_OK" \
    "catchup: commit（sha・HEAD~2・タグ）を渡すと GitHub に聞かず、題と本文・木・変更の中身（枠と飛び先）を出す。--frame は 1 file を全部" \
    "$PY_BIN" "$CU_CASE" commit

expect_output 0 "RANGE_OK" \
    "catchup: commit の範囲 A..B（A...B は merge-base から）を渡すと、commit の一覧（古い順）・木・変更の中身（枠と飛び先は B の版）を 1 commit と同じ形で出す。--frame は 1 file を全部" \
    "$PY_BIN" "$CU_CASE" range

expect_output 0 "NO_TARGET_OK" \
    "catchup: PR も番号も無いブランチ（main 等）でも止まらず、GitHub に聞かずにローカルのブランチと未コミットの中身（枠と飛び先）を出す" \
    "$PY_BIN" "$CU_CASE" no-target
# stdio の UTF-8 固定を OS 非依存で検査する(reconfigure が消えると cp1252 強制下で
# UnicodeEncodeError になり、日本語の報告そのものが出せない＝ツールが丸ごと使えなくなる。
# GitHub Actions の windows-latest で実測して赤くなった)
expect_output 1 "番号か PR / issue の URL、ローカルの commit を渡す" \
    "catchup: cp1252 強制下でも引数エラーの日本語が出る" \
    env PYTHONIOENCODING=cp1252 "$PY_BIN" "$ROOT/attention/scripts/catchup.py" abc

# ---- attention/scripts/run-python.sh: スキルとコマンドの本文が打つ行の、Python を選ぶ入口 ----
# Windows の python3 が Microsoft Store へ誘う代わりの物でも、起きる python を選ぶ（PATH を偽の python3 と python だけにする）
expect_output 0 "PICKED" "attention run-python.sh: python3 が Microsoft Store へ誘う代わりの物なら、次の python を選ぶ" \
    bash "$ROOT/tests/attention-run-python-case.sh" store "$PY_BIN"
# 本物が python3.14 の名前でだけ PATH に在る形（uv は版の付いた名前だけを入れる。docs/standards/cross-os.md の決まり 1）
expect_output 0 "PICKED" "attention run-python.sh: python3・python で見つからなくても、版の付いた名前（python3.14）の本物を選ぶ" \
    bash "$ROOT/tests/attention-run-python-case.sh" versioned "$PY_BIN"
expect_output 1 "Python 3.9 以上が見つからない" "attention run-python.sh: 起きる Python が無ければ、訳と直し方を出して 1 で終わる" \
    bash "$ROOT/tests/attention-run-python-case.sh" none "$PY_BIN"

# ---- attention/catchup --switch: 該当ブランチへ移る（一時の git リポジトリで実際に動かす） ----
# GitHub には触らない。guard は「git 自身が止めない状態」で組む（ブランチで中身が違う file で汚すと guard を
# 消しても git が拒んで緑のまま）。合否は行の文言と git の状態（branch --show-current 等）の両方で見る
CS_CASE="$ROOT/tests/catchup-switch-case.py"
expect_output 0 "--switch" "catchup: --switch の口がある（コマンドの本文が番号か URL の呼び方に付ける）" \
    "$PY_BIN" "$ROOT/attention/scripts/catchup.py" --help
expect_output 0 "ISSUE_OK" \
    "catchup --switch: issue の移る先は名前に番号を持つローカルのブランチが 1 本のときだけ（純関数。0 本・2 本以上は候補名）" \
    "$PY_BIN" "$CU_CASE" issue-branch
expect_output 0 "LINE_OK" "catchup --switch: 結果の行は見出しの URL の直下（コマンドの本文が位置に依存する）。無ければ足さない" \
    "$PY_BIN" "$CU_CASE" branch-line
# ケースの表（ケース名|説明）。台本（catchup-switch-case.py）の CASES と表がずれないかは、表の後の行で照合する
CS_TABLE=$(cat <<'SWITCH'
moved|きれいな木なら移り、元のブランチ名を行に残す
dirty|追跡ファイルの未コミット（git は持ち越せる）があれば移らず、変更もそのまま
untracked|未追跡だけなら移り、持ち越した数を行に書く
ignored|ignored の file を対象のブランチが追跡していれば上書きせず止まる（--no-overwrite-ignore）
already|既に居れば移らず、居る扱い（ローカルのセクションが付く）
worktree|別の worktree に checkout 済みのブランチには移らず、機械の言葉でその旨
remote-only|origin にだけあるブランチは、その 1 本を fetch して作って移る（ローカルの古い追跡 ref からは作らない。追跡先は origin/<ブランチ>）
remote-dirty|ローカルに無いブランチでも guard が先——未コミットがあれば fetch もせず止まり、一手は git switch でなく「もう一度 /catchup」、行に今どこに居るかが添う
remote-ignored|origin から作るときも ignored の file を上書きせず、拒まれたらブランチを作らない
none|ローカルにも origin にも無ければ作らずそう言う（merge 済みなら削除済みと取り方、届かなければ git の言い分、応答が無ければ timeout）
fork-remote|fork の PR のブランチがローカルに無ければ origin の refs/pull/N/head から作って移り、追跡先は gh pr checkout と同じ
origin-mismatch|origin が別のリポジトリ・origin 無しなら移らない（その行にも今どこに居るかが付く）
no-git|git の checkout でない場所では移らない（落ちない）
status-none|guard の git status が読めなければ（None）止める。空と同じにしない（純関数）
fork|fork の PR は名前だけでは移らず、ローカルのブランチが head の commit を含むときだけ移る（ローカルが古い・無関係なら移らない）
fork-main|head が main の fork PR でローカルの main に移らず、<owner>/main を無ければ refs/pull/N/head から作り、あればそれに移る。消えた fork は名前だけでは移らない
triangular|origin が自分の fork（三角 workflow）なら、その fork からの PR は名前一致で移る
merge|解決済みの merge（MERGE_HEAD あり）は「途中」と言って移らない（stash は MERGE_HEAD を消す）
hook|post-checkout hook が非 0 でも HEAD は移っているので移った扱い（終了コードで判定しない）
lock|index.lock（他のセッションが git を動かしている最中）なら移れず、その名前が行に出る
tag-shadow|同名のタグがあってもブランチを見失わない
dash-name|- で始まるブランチ名をオプションと取り違えない
detached|detached から移れ、置き去りの commit の警告を行に添える
rebase|衝突した rebase の途中なら「途中」と言って移らない（commit か stash とは言わない）
issue|issue は名前に番号を持つローカルのブランチが 1 本のときだけ移る（0 本・2 本以上は候補名）
behind|ローカルのセクションで、PR の head より後ろなら数え、head を持っていなければそう言う
SWITCH
)
while IFS='|' read -r cs_case cs_desc; do
    # 表を流す標準入力を台本の git に読ませない
    expect_output 0 "SWITCH_OK" "catchup --switch: $cs_desc" "$PY_BIN" "$CS_CASE" "$cs_case" </dev/null
done <<CS
$CS_TABLE
CS
# 台本に足したケースを表に足し忘れると、そのケースは誰にも回されない。branch-name は上の「ブランチ名で呼ぶと移る」が回す
cs_want=$({ printf '%s\n' "$CS_TABLE" | cut -d'|' -f1; echo branch-name; } | LC_ALL=C sort)
expect_output 0 "SWITCH_LIST_OK" "catchup --switch: 表のケースと台本のケース（CASES）が 1 つずつ揃う" \
    sh -c 'got=$("$1" "$2" --list | tr -d "\\r" | LC_ALL=C sort); if [ "$got" = "$3" ]; then echo SWITCH_LIST_OK; else printf "台本:\n%s\n表:\n%s\n" "$got" "$3"; fi' _ "$PY_BIN" "$CS_CASE" "$cs_want"
expect_exit 1 "catchup --switch: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" "$PY_BIN" "$CS_CASE"

# ---- attention/scripts/lib/changemap ほか: 変更の地図の部品（/catchup と /what-am-i-doing が共用。役目ごとに分けた gitdiff・changeframe・filetree・localgit など） ----
# git にも GitHub にも触らない。diff の分解・骨組み・木の描画を固定の材料で叩く
expect_output 0 "OK" "changemap: 変更の地図の部品の回帰（unittest。引用形の日本語 path・改名・木の周辺）" \
    "$PY_BIN" "$ROOT/tests/changemap-suite.py"

# ---- attention/scripts/lib/catchup_html: /catchup の報告を 1 枚の HTML に描く部品と catchup.py --render ----
# GitHub にも git にも VS Code にも触らない。VS Code の CLI は差し替え、置き場と設定は一時の階層に書く
expect_output 0 "OK" "catchup_html: フィールドの検査・雛形への差し込み・index の組み直し・socket の選び方・Machine の設定の足し方・PR の材料のターンと止めているもの・--render の出力・雛形の作り（unittest）" \
    "$PY_BIN" "$ROOT/tests/catchup-html-suite.py"

# ---- attention/reflect: ある期間を振り返り、改善の提案と気づきを 1 枚の HTML に出す ----
# 本物の会話の記録・GitHub・VS Code には触らない。設定のフォルダ・git・台帳・日記は一時の階層に作る
expect_output 0 "OK" "reflect: 期間・人と裏の会話の見分け・トークンを返答ごとに 1 回・起動した元ごとのまとめ・commit の引き方・GitHub の絞り方・GitHub が切れたら時刻を出して検索で補う・人の発言の見分け（実物から採った見本・知らない promptSource の値を知らせる）・見た範囲の欠け（消えた記録・読めなかった記録の件数・読んでいない設定のフォルダ）・フィールドの検査・台帳（却下は落とす）・日記のセクションの置き換え・持ち主の値を書かない（unittest）" \
    "$PY_BIN" "$ROOT/tests/reflect-suite.py"

scope
# ---- scripts/spread-plugins.py: 会社の形の役「配布」のツール（全アカウントに配る） ----
# claude・herdr・git は偽物の runner で回す。/reload-plugins を部署と窓口の会話にだけ打つのはこの組織の決まりで、works-dispatch には置かない
SPREAD_CASE="$ROOT/tests/spread-plugins-case.py"
expect_output 0 "ONLY_COMPANY_TALKS_OK" \
    "spread-plugins: 手の空いた部署と窓口の会話にだけ打ち、ターンの途中・打ちかけの会話とローカルの除外は飛ばす（薄字の候補は打ちかけと見ない）。自分の marketplace の物だけ更新" \
    "$PY_BIN" "$SPREAD_CASE" only-company-talks
expect_output 0 "BAD_CONFIG_OK" \
    "spread-plugins: 設定の accounts と skip に形の違う物が混ざれば、黙って飛ばさずに止める" \
    "$PY_BIN" "$SPREAD_CASE" bad-config
expect_output 0 "FAILURE_IS_NONZERO_OK" \
    "spread-plugins: 1 つでも失敗したら 0 以外で終わる（works-dispatch が AI の部署に回す）。marketplace の更新は落ちたら 1 回だけ打ち直し、なお落ちても入った版がメインブランチとそろえば数えない。プラグインの更新が落ちたアカウントは 1 回だけ配り直す" \
    "$PY_BIN" "$SPREAD_CASE" failure-is-nonzero
expect_output 0 "LOCAL_ACCOUNTS_OK" \
    "spread-plugins: ローカルの設定の accounts（部署を起動しないアカウント）にも配り、同じ設定のフォルダは 1 回だけ" \
    "$PY_BIN" "$SPREAD_CASE" local-accounts
expect_output 0 "BROKEN_COPY_OK" \
    "spread-plugins: 更新が 0 で終わっても入った写しに plugin.json が無いか版がメインブランチ（全アカウントに配った後に読む）と違えば、ずれたアカウントだけ 1 回配り直してなお違うときに失敗に数え、失敗の行を出力の終わりに並べ直す" \
    "$PY_BIN" "$SPREAD_CASE" broken-copy
expect_output 0 "MEND_CLONE_OK" \
    "spread-plugins: marketplace の clone の作業ツリーから消えたファイルを、プラグインの更新の前に戻す。clone の置き場が無いとき（別の会話が取り直している間）は失敗に数えずに進む" \
    "$PY_BIN" "$SPREAD_CASE" mend-clone
expect_output 0 "REAL_SHAPES_OK" \
    "spread-plugins: claude plugin list --json と herdr pane list の実物から採った見本で、使うフィールドが読めて配れる" \
    "$PY_BIN" "$SPREAD_CASE" real-shapes
expect_output 0 "INSTALL_MISSING_OK" \
    "spread-plugins: marketplace の clone に載っているのに入っていないプラグインは install で入れ、写しと版も照合する（ローカルの設定の no_install は入れない。marketplace から外した物は update しない。入っている物を読めなければ入れない。一覧の形が違えば失敗に数える）" \
    "$PY_BIN" "$SPREAD_CASE" install-missing
expect_output 0 "SHAPE_CHANGED_OK" \
    "spread-plugins: 外のツールの形が変わったら（id が無い・この marketplace の物が 0 件・claude の窓が 0 件・知らない状態）、配ったと出さずに失敗に数える" \
    "$PY_BIN" "$SPREAD_CASE" shape-changed
expect_output 0 "PRUNE_UNUSED_OK" \
    "spread-plugins: 配った後に、前の版の印から 1 時間を超え、生きている会話のいま読む版でもプロセスが場所を持つ版でもない古い版だけを消す（終わった会話・pid の使い回し・新しい版へ移った会話の印は使用中と見ない。空打ちは消さない。印を読めない版の在るプラグインは消さない。/proc の無い OS では消さずに 1 行出す）" \
    "$PY_BIN" "$SPREAD_CASE" prune-unused

# ---- 一時の場所の残り: ci-watch の場合は、TMPDIR に空のディレクトリを渡して回し、回し終えて空のままかを見る ----
# 試験が mkdtemp で作った場所を消さずにいたとき、/private/tmp に 5 日で ci-watch-* が 1,500 余り残った（タスク 24f62a。同じ時に
# 見ていた works-factory-pin は 2026-12-06 に消した）。試験の側の場所が残ればここで赤になる。
# Windows の Python は Git Bash の形のパスを読めず、黙って既定の一時の場所に作るので、cygpath が在ればネイティブの形で渡す
LEAK_TMP="$WORK/leak-tmp"
mkdir -p "$LEAK_TMP"
LEAK_TMP_NATIVE=$LEAK_TMP
command -v cygpath >/dev/null 2>&1 && LEAK_TMP_NATIVE=$(cygpath -w "$LEAK_TMP")
LEAK_OLD_TMPDIR=${TMPDIR-}
LEAK_HAD_TMPDIR=${TMPDIR+x}
export TMPDIR="$LEAK_TMP_NATIVE"

# ---- tests/ci-watch.py: 会社の形の役「CI の見張り」のツール（main の CI の赤を点検の受信箱に届ける） ----
# gh と git は偽物の runner で回し、受信箱のログは一時の階層に作る。本物の GitHub と受信箱には触らない
CIW_CASE="$ROOT/tests/ci-watch-case.py"
expect_output 0 "RED_RANGE_OK" \
    "ci-watch: main の最新の決着した run（取り消しを除く）が赤なら知らせ、最後の緑から赤までの commit の範囲を添える。読む数の外の緑・取り消しに埋もれた赤も引き、ファイルの無い workflow は見ない。落ちた job がどれも step 0 の取り消しなら範囲の代わりにそう書く" \
    "$PY_BIN" "$CIW_CASE" red-range
expect_output 0 "TOLD_WHILE_OPEN_OK" \
    "ci-watch: 知らせた件は、このツールから回したタスクが開いているうちは知らせ直さず、新しい件だけを知らせる。開いたタスクを回してから 1 日を過ぎたら、そのタスク番号を添えて知らせ直す" \
    "$PY_BIN" "$CIW_CASE" told-while-open
expect_output 0 "CROSS_OK" \
    "ci-watch: 依頼元がほかの会社の会話で、結果報告がその会社の受信箱にだけ在るタスクも、ログの行が指す受信箱まで足し合わせて閉じたとみる" \
    "$PY_BIN" "$CIW_CASE" cross
expect_output 0 "REOPEN_AFTER_CLOSE_OK" \
    "ci-watch: タスクが閉じた後は、閉じた後に決着した赤だけ知らせ直し（戻しの run を待つ）、緑に戻った件は忘れる。タスクが直しをほかの部署へ回して閉じたら、回したタスクが開いている間は黙る" \
    "$PY_BIN" "$CIW_CASE" reopen-after-close
expect_output 0 "AGE_OK" \
    "ci-watch: 1 度も回っていない workflow・止められた workflow・間隔と 1 日より古い定期の run（push の run に埋もれても別に引く）を知らせる" \
    "$PY_BIN" "$CIW_CASE" age
expect_output 0 "UNREADABLE_OK" \
    "ci-watch: gh が落ちたら黙らずに知らせ、読めない入力は 2 で止める" \
    "$PY_BIN" "$CIW_CASE" unreadable
expect_output 0 "LIMITED_OK" \
    "ci-watch: GitHub の利用制限で断られた回はタスクにせず黙って時刻を覚え、1 日を過ぎても続けば知らせ、読めた回に時刻を消す" \
    "$PY_BIN" "$CIW_CASE" limited
expect_output 0 "UNREACHABLE_OK" \
    "ci-watch: gh が通信の失敗（proxy への接続の時間切れなど）で GitHub に届かなかった回もタスクにせず黙って時刻を覚え、1 日を過ぎても続けば知らせる。HTTP 502 のような届いた上での失敗は知らせる" \
    "$PY_BIN" "$CIW_CASE" unreachable
expect_output 0 "FIXED_BY_COMMIT_OK" \
    "ci-watch: 赤の run より後の main の commit がその run の番号を書いていれば、ほかの機械の clone から直した赤も直し済みとみて黙る（桁の違う番号・読めない git log・より新しい赤の run では知らせる）" \
    "$PY_BIN" "$CIW_CASE" fixed-by-commit
expect_output 0 "OFTEN_OK" \
    "ci-watch: 直近 7 日に main で赤が始まった回（続いた赤は 1 回）が 2 回より多ければ、ADR 0077 の見直す条件として知らせる（7 日より前・ランナーを割り当てられなかった赤は数えず、読む数が 7 日を覆わなければ引き直す）" \
    "$PY_BIN" "$CIW_CASE" often
expect_output 0 "TITLE_OK" \
    "ci-watch: works-dispatch がタスクに付ける題の形が、ツールが自分のタスクを見分ける形のまま" \
    "$PY_BIN" "$CIW_CASE" title

if [ -n "$LEAK_HAD_TMPDIR" ]; then export TMPDIR="$LEAK_OLD_TMPDIR"; else unset TMPDIR; fi
expect_output 0 "TMP_CLEAN_OK" \
    "一時の場所の残り: ci-watch の場合を回し終えた TMPDIR に、試験が一時の場所を残さない" \
    "$PY_BIN" -c 'import os, sys; left = sorted(os.listdir(sys.argv[1])); print("TMP_CLEAN_OK" if not left else "残った: " + " ".join(left)); sys.exit(1 if left else 0)' "$LEAK_TMP_NATIVE"

scope attention tests/my-turn tests/my_turn
# ---- attention/my-turn: 掘る段の下ごしらえ（my-turn-prep.py）とヘッドレスの起動（my-turn-headless.py） ----
expect_output 0 "ENV_STOP_OK" \
    "my-turn-prep: 環境変数 CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL が在れば止まり、--headless なら止まらない" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" env-stop
expect_output 0 "STOPS_OK" \
    "my-turn-prep: head の不一致・gh の失敗・fetch の失敗・共通の祖先なし・空の範囲で、それぞれの理由で止まる" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" stops
expect_output 0 "SYNC_OK" \
    "my-turn-prep: --sync は PR のブランチに居て遅れているだけなら PR の先頭まで fast-forward し、別のブランチ・detached・未コミット・先に進んだ・分かれたローカルは動かさずに止まる" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" sync
expect_output 0 "REWRITTEN_BASE_OK" \
    "my-turn-prep: 取り込み先が書き換わった PR は、取り込み先の前の版の先頭（間に main の merge が在れば、前の版の先頭に同じ物を merge した commit）から範囲を取って訳を出し、PR 自身の commit が混ざれば merge-base のままにして訳を出す" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" rewritten-base
expect_output 0 "DIFF_OK" \
    "my-turn-prep: 差分ファイルの 3 部・lock file の除外・commit 一覧・変えたファイル・記録の置き場を出す" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" diff
expect_output 0 "RULES_OK" \
    "my-turn-prep: base に在る CLAUDE.md・REVIEW.md だけを規約に拾い、PR が足した CLAUDE.md は claudeMdChanged に立てる" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" rules
expect_output 0 "PRIOR_OK" \
    "my-turn-prep: --prior で 2 つ目の差分・unchanged・前回の head の欠け・指紋の短い印（same・moved など）を出し、版の違う記録は使い回さない" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" prior
expect_output 0 "QUOTES_OK" \
    "my-turn-prep: --quotes が引用の一致・文字違い・行の範囲外・base 側の版・URL の見送りを照合し、1 行の --b64 の形は印の合わない行と戻せない語を garbled に出し、同じ id の 2 度目を数えない" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" quotes
expect_output 0 "HEADLESS_OK" \
    "my-turn-prep: ヘッドレスの起動: 環境変数の落とし方・引数・役の定義と、偽の claude での実走の要約と、出力のファイルからの記録の書き込み" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" headless
expect_output 0 "LINES_OK" \
    "my-turn-prep: 足した行・消した行を区分（実装・試験・検査・CI・文書・設定・生成物）ごとに数え、試験と検査が実装の何倍かを出す" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" lines
expect_output 0 "DELETED_TESTS_OK" \
    "my-turn-prep: base に在って head に無い試験（Python・JS・Go・ファイルごと・数えられない言語）を deletedTests に出す" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" deleted-tests
expect_output 0 "RULES_WIDE_OK" \
    "my-turn-prep: 決まりの文書に、構成・貢献の文書・ADR・台帳の名の文書を base の版で足し、40 件で切って rulesCut に数える" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" rules-wide
expect_output 0 "IDENTITY_OK" \
    "my-turn-prep: 差分が足した permissions・secrets.・トークンの設定の名前・IAM の定義を identitySignals に出し、50 件で切る" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" identity
expect_output 0 "CHECK_REPORT_OK" \
    "my-turn-prep: --check-report が台帳の id と下書きの path:行の欠けを出し、版違いは終了の値 2 で止める" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py" check-report
expect_output 1 "使い方" \
    "my-turn-prep-case: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" \
    "$PY_BIN" "$ROOT/tests/my-turn-prep-case.py"
# ---- attention/my-turn: 掘る段の Workflow（my-turn-dig.js）を、agent() などを偽物に替えて node で空回しする ----
# 段とノードの立て方・件数・上限での切り方・前の回の使い回し・返す形の検査・今の手順の文の行き先の表を見る（設計の 11）
DIG_DRY="$ROOT/tests/my-turn-dig-dry.mjs"
while IFS='|' read -r dig_case dig_desc; do
    if command -v node >/dev/null 2>&1; then
        expect_output 0 "$(printf '%s' "$dig_case" | tr '[:lower:]' '[:upper:]')_OK" "my-turn-dig: $dig_desc" node "$DIG_DRY" "$dig_case"
    else
        skip_check "my-turn-dig: $dig_desc" "node: node が無い（Workflow の script を空回しできない）"
    fi
done <<'DIG'
fixed|段ごとのモデル・遮断の目と役（roles）の引き当て・CLAUDE.md の書き足し・W1 が返らないときの止め方と、記録を戻り値で返す形・伏せた問いでの問い直し・前の回の使い回しの条件が設計のとおりになる
grow|子の問いが増え続けても、ノードの上限で止め、掘らなかった問いを未確認で返す
same|違う親が出した同じ問いを 1 つのノードに束ねて親を複数持たせ、束の取りこぼし・二重・知らない問いを件数に出す
allot|上限で切るとき、親ごとに均等に割り、重さの順に後ろから切る
skips|null の段とノード・空のフィールド・全部 null の段・見て決まらない物を件数の別々の項目に出し、制御の字を消す
schema|段ごとの返す形が Workflow の決まり（ルートは object・required は properties の内）を満たす
map|今の手順 6〜15 の文の全部に移した先が在り、表の元の版が変わっていない
rests|既に在るノードに畳まれた問いの親と、子の問いが 1 つも掘られない split（使える子が無い・W7 が落とした・自分か祖先の問いを繰り返した）とその親を、確かめていない物に乗せ、W7 の束と落とした問いを key と問いの文で組にまとめてノードに当てる
dedup|W7 の前に、問いの鍵が木の key か同じ回の前の問いと同じ完全な繰り返しをコードで畳み、W7 に渡さず、畳んだ元を parents・alsoFrom に残し、畳んだ数を log() に出す
quotes|掘った後に根拠の写しを照合の段に渡し、指した行に無い根拠を外し、根拠が全部外れたリーフと臭いを未確認にして反証に回さない。数の合わない束と写し違いの行は外さずに数える
refute|台帳の指摘と臭いには反証を 2 つの目（誤検出の証明と失敗の筋書き）で立て、割れたら疑い・欠けたら確かめられないに倒し、2 体とも崩した指摘だけを直しの案に渡さない。行の写しの無い臭いは未確認にし、指摘にならない物の一覧を見つける段と反証と線引きの文に載せる
prompts|頭の指示文の区画が attention/prompts の md から生成器で作り直した物と同じで、md ごとの和訳の source_sha256 が合い、生成器が壊れた md を止める
purpose|目的の段が手段を抜いた目的と種類を遮断の目に渡し、手段の語が漏れたら 1 回だけ問い直し、PR の主張を区分 9 のルートにし、返らなければ比べる段を飛ばす
eyes|観点の目がいつも 6 つ立ち、身元の印と 2 つ以上の標準があるときだけ 2 つ足り、段 0 の行数・消した試験・身元の印が目に渡り、breakage でない臭いは費用で反証する
redig|確かめられなかったノードを前の答えを手がかりに 1 回だけ掘り直し、分かれる答えと返らない答えは取らず、決まらなければ台帳に確かめていない物で載る
ledger|台帳で同じ種類・同じ在り処の指摘を畳み、種類の違う物は畳まず、費用の無い費用の反証を票にせず、「直さなくてよい」の末端の前提を数え直して崩れたら開き直す
lines|線引きの段の番号の取り違え・畳む先の無い畳み・決まりを挙げない落とし・下書きにならない物・細部にしてはならない種類をコードが直し、返らなければ全部を出すにする
fixes|直しの案は台帳の番号だけを指し、崩れた案を外しても指摘は残り、まとまりは 1 件ずつ判定して崩れた物を抜き、2 件未満になれば外す
DIG
if command -v node >/dev/null 2>&1; then
    expect_output 1 "使い方" \
        "my-turn-dig-dry: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" \
        node "$DIG_DRY" no-such-case
fi

scope attention tests/dig-world
# ---- attention/check-world: 世界の解の小さな Workflow（dig-world.js）を、agent() などを偽物に替えて node で空回しする ----
# 起動の止め・段の流れ・言い直しの受け付け・探す役と抜き書きの取り直し・比べの受け付け・下ごしらえ・写しの台帳・正解の札の照合を見る
# （設計 attention/docs/small-workflows-design.md の 3・8）。Python を使うケースは $PY_BIN で打つ
WORLD_DRY="$ROOT/tests/dig-world-dry.mjs"
while IFS='|' read -r world_case world_desc; do
    if command -v node >/dev/null 2>&1; then
        expect_output 0 "$(printf '%s' "$world_case" | tr '[:lower:]' '[:upper:]')_OK" "dig-world: $world_desc" env PY_BIN="$PY_BIN" node "$WORLD_DRY" "$world_case"
    else
        skip_check "dig-world: $world_desc" "node: node が無い（Workflow の script を空回しできない）"
    fi
done <<'WORLD'
stops|起動の合図の無い・違う起動、sum の合わない args、足りない args、言い直しと漏れの照合が同じモデルの起動を、エージェントを立てずに止める
flow|類ごとに探す・取り直す・比べるを流し、返す形と件数が設計の 3.8 のとおりになり、sum が Python の側の計算と同じになる
restate|言い直しの答えに対象の名前か手段の語が残れば訳を付けて問い直し、対象が定義していない世の中の名前は数えず、機械の照合で対象の名前の残らない行だけを漏れの照合に渡し、通った行の答えを次の回に残し、3 回で手段の漏れか depsWhy だけが残った行は印を付けて比べ、対象の名前などが残った行は missing に出す
arises|前の行で PR が選んだ手段の上でしか起きない問題の行を、落とさずに元の行の印を付けて返し、元の行の類の水準でも比べる
search|探す役の答えの形を受け付け、抜き書きを上限で切り、依存の行の抜き書きが全部落ちたら 1 回だけ探し直させる
compare|比べの答えの none と differs の条件を受け付け、lang が英語でないときに型の英語や X・Y の字を写した challenge を差し戻し、3 回で揃わなければ missing に出す
texts|写した関数と検索の決まりの文が元と同じで、指示文に日本語の字が無く、CALLERS と SUM_KEYS が台本と DW で同じで、meta が純粋な字の並び
banned|依頼の行から取る名前と、手段の語の照合が工場の取り方と同じに当たり、依存の名と版は外す
excerpts|取り直しの台本が抜き書きの残り・落ち・写し違い・上限を数え、ネットワークに出られない回を照合できなかった物にする
prep|下ごしらえが記録から依頼の行・目的・手段を写し（記録が無ければ no-record で止め）、近いマニフェストとロックから依存を取り、依頼の行の識別子のうち対象が定義した物だけを対象の名前にし、head の違う作業場と形の違う返りで止める
copies|工場から字のまま写したファイルの sha256 が台帳と同じ
score|正解の札の照合が、相手・層・判定・文の揃った比べだけを拾い、外れた比べに訳を付け、検索語に出た対象の名前を数える
WORLD
if command -v node >/dev/null 2>&1; then
    expect_output 1 "使い方" \
        "dig-world-dry: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" \
        node "$WORLD_DRY" no-such-case
fi

scope attention tests/dig-lines
# ---- attention/check-world: 依頼の行の小さな Workflow（dig-lines.js）を、agent() などを偽物に替えて node で空回しする ----
# 起動の止め・段の流れ・指示文の写し・下ごしらえと保存（記録の無い PR でも check-world が依頼の行を作れる）を見る
# （設計 attention/docs/small-workflows-design.md の 2.3）。Python を使うケースは $PY_BIN で打つ
LINES_DRY="$ROOT/tests/dig-lines-dry.mjs"
while IFS='|' read -r lines_case lines_desc; do
    if command -v node >/dev/null 2>&1; then
        expect_output 0 "$(printf '%s' "$lines_case" | tr '[:lower:]' '[:upper:]')_OK" "dig-lines: $lines_desc" env PY_BIN="$PY_BIN" node "$LINES_DRY" "$lines_case"
    else
        skip_check "dig-lines: $lines_desc" "node: node が無い（Workflow の script を空回しできない）"
    fi
done <<'LINES'
stops|起動の合図の無い・違う起動、sum の合わない args、足りない args の起動を、エージェントを立てずに止める
flow|目的と依頼の行の段を並べて回し、手段の語が目的に残れば 1 回だけ問い直し、返らない段を partial・failed にし、sum が Python の側の計算と同じになる
texts|観点の区画が md の生成と同じで訳が揃い、写した関数が dig-world.js と同じで、指示文に日本語の字が無く、CALLERS と SUM_KEYS と返りのキーが台本と DW で同じ
prep|使えない返りを書かず、使える返りを重い版の記録の形で lines.json に書き、--record の無い --next world が今の HEAD の記録（重い版を先に）から写し、head が進めば no-record で止まる
LINES
if command -v node >/dev/null 2>&1; then
    expect_output 1 "使い方" \
        "dig-lines-dry: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" \
        node "$LINES_DRY" no-such-case
fi

scope attention tests/what-am-i-doing tests/whose-turn tests/whose_turn tests/milestone-map tests/people
# ---- attention/what-am-i-doing: いま居るセッションで何が起きたか ----
# 本物のセッション記録には触らない。作業用の設定ディレクトリを毎回作って差し替える
WAI_CASE="$ROOT/tests/what-am-i-doing-case.py"

expect_output 0 "→ 直して push しました" \
    "what-am-i-doing: 依頼と返答を対で並べる（片方だけでは追いつけない）" \
    "$PY_BIN" "$WAI_CASE" pairs
expect_output 0 "やり取り 1 往復" \
    "what-am-i-doing: ツールの出力を依頼に数えない（tool_result も user レコードで落ちる）" \
    "$PY_BIN" "$WAI_CASE" ignores-tool-results
expect_output 0 "テスト実行・コミット・push" \
    "what-am-i-doing: 区切りになる操作を Bash の中身から拾う" "$PY_BIN" "$WAI_CASE" landmarks
expect_output 0 "ツール Bash×2, WebSearch×1" \
    "what-am-i-doing: 何のツールを何回使ったかを添える" "$PY_BIN" "$WAI_CASE" tool-counts
expect_output 0 "ONLY_FIRST_OK" \
    "what-am-i-doing: 返答は最初のひとまとまりだけ（全文だと記録の写しになる）" \
    "$PY_BIN" "$WAI_CASE" first-reply-only
expect_output 0 "（タイトルが付いていない）" \
    "what-am-i-doing: 題が無いセッションはそう言う" "$PY_BIN" "$WAI_CASE" no-title
expect_output 0 "開始 01-05" \
    "what-am-i-doing: 開始は記録の 1 件目から取る（ctime は追記のたび動く）" \
    "$PY_BIN" "$WAI_CASE" start-time
expect_output 0 "間の 21 往復は省いた" \
    "what-am-i-doing: 上限を超えたら黙って切らずに省いた数を書く" "$PY_BIN" "$WAI_CASE" elide
expect_output 0 "29 番目のお願いです" \
    "what-am-i-doing: --full なら省かない" "$PY_BIN" "$WAI_CASE" full
expect_output 1 "セッション記録が見つからない" \
    "what-am-i-doing: 記録が無ければ落ちる（黙って空を出さない）" "$PY_BIN" "$WAI_CASE" missing
expect_output 0 "DOTTED_OK" \
    "what-am-i-doing: 作業場のパスに . を含んでも記録を見つける（置き場の名前は英数字以外が全部 -）" \
    "$PY_BIN" "$WAI_CASE" dotted-cwd
expect_output 0 "OTHER_OK" \
    "what-am-i-doing: session id の記録が無いとき、同じ置き場の別の会話の記録へ倒れない" \
    "$PY_BIN" "$WAI_CASE" other-session
expect_output 0 "→ 直して push しました" \
    "what-am-i-doing: stdio を cp1252 に強制しても日本語の報告が出る" \
    env PYTHONIOENCODING=cp1252 "$PY_BIN" "$WAI_CASE" pairs
expect_output 0 "PICK_OK" \
    "what-am-i-doing: 立場の対象は会話で一番呼ばれている番号から当てる（ブランチ頼みは別件を拾う）" \
    "$PY_BIN" "$WAI_CASE" pick-reference
expect_output 0 "DIRTY_OK" \
    "what-am-i-doing: 未コミットのパスを位置で切らない（strip で桁がずれる）" \
    "$PY_BIN" "$WAI_CASE" dirty-paths
expect_output 0 "TREE_OK" \
    "what-am-i-doing: 未コミットの変更を木で出す（周辺つき、新規は行頭 +、変更は ~）" \
    "$PY_BIN" "$WAI_CASE" dirty-tree
expect_output 0 "FRAMES_OK" \
    "what-am-i-doing: 未コミットの中身は今の姿に機械が帯を入れた枠（コードは関数まるごと・散文は文脈 3 行。前の行はコメント）。各枠の前に飛び先 path:行。改名は新規に化けない。未追跡は先頭と骨組み。--frame は 1 file を全部。git diff が失敗したら断る" \
    "$PY_BIN" "$WAI_CASE" frames
expect_output 0 "TOPIC_OK" \
    "what-am-i-doing: --topic はその語が出た往復だけを出す（/catchup が会話の話題を追う背骨）" \
    "$PY_BIN" "$WAI_CASE" topic
expect_output 0 "UNSEEN_OK" \
    "what-am-i-doing: 見ていないものを実際の状態に合わせる（省いた・外した往復は件数と見落としうるものを書く）" \
    "$PY_BIN" "$WAI_CASE" unseen-wording
expect_output 0 "SOURCES_OK" \
    "what-am-i-doing: 人の発言の見分けを /reflect と共用し、suggestion_accepted を数え、知らない promptSource の値と依頼の 0 件を知らせる" \
    "$PY_BIN" "$WAI_CASE" prompt-sources
expect_output 0 "STANCE_OK" \
    "what-am-i-doing: 立場の判定は /catchup と共用の純関数。送ったレビューも数え、「どちらでもない」とは言わない" \
    "$PY_BIN" "$WAI_CASE" stance
expect_output 1 "使い方" \
    "what-am-i-doing: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" "$PY_BIN" "$WAI_CASE"

# ---- attention/whose-turn: open 全件から誰のターンか ----
# GitHub には触らない。判定は純粋関数で、固定の材料が規則を 1 行ずつ固定する
WT="$ROOT/attention/scripts/whose-turn.py"
expect_output 0 "OK" "whose-turn: 判定規則の回帰（unittest。時刻はローカル、検査は UTC 固定）" \
    "$PY_BIN" "$ROOT/tests/whose-turn-suite.py"
expect_output 0 "見ていないもの" "whose-turn: --help に判定の定義と見ていないものが出る" \
    "$PY_BIN" "$WT" --help

# ---- attention/lib/people: その件に関わっている人の事実（/whose-turn・/catchup・/milestone-map で共用） ----
# 担当者・Linked PR の作者・閉じた人・レビューの依頼先の事実と、ほかのスクリプトがそれを読み直していないことを固定する
expect_output 0 "OK" "people: 人の事実の回帰と、各スクリプトが people.py の外で読み直していないこと（unittest）" \
    "$PY_BIN" "$ROOT/tests/people-suite.py"

# ---- attention/milestone-map: open のマイルストーン全部を 1 枚の地図にする ----
# GitHub には触らない。gh を固定の材料に差し替え、blocked by 0 本・期日なし・期日切れ・輪で HTML が壊れないことと、
# カードの色・列の置き方・線・クリティカルパスの規則を固定する
MM="$ROOT/attention/scripts/milestone-map.py"
expect_output 0 "OK" "milestone-map: 色・列・線・クリティカルパス・ページの回帰（unittest）" \
    "$PY_BIN" "$ROOT/tests/milestone-map-suite.py"
expect_output 0 "見ていないもの" "milestone-map: --help に色と線の定義と見ていないものが出る" \
    "$PY_BIN" "$MM" --help

# works-dispatch の試験は、このリポジトリの会社の形（.claude/company.toml）の鍵も読む（test_known_keys.py）
scope works-dispatch .claude/company.toml
# ---- works-dispatch/dispatch: 自分の番の PR を herdr の作業場に広げるライン ----
# 試験と、設計書のセクション 4 の決まりのチェック（works-dispatch/dispatch/tests/test_rules.py）を 1 本で回す。herdr・gh・claude には触らない。
# 試験は git の子のプロセスを待つ時間が長いので、tests/parallel.py がクラスを小さい組に分けて別のプロセスで並べる（中身は unittest discover と同じ）
expect_output 0 "OK" "works-dispatch/dispatch: ノードの試験と決まりのチェック（D1〜D6・D8）" \
    "$PY_BIN" -B "$ROOT/works-dispatch/dispatch/tests/parallel.py"

scope tiers
# ---- tiers: 要るツールの段ごとの点検（ほかのプラグインが依存として入れ、使い始めに bin/tiers を呼ぶ）----
# 外のツール（claude・gh・herdr・archon）は起動せず、口（Probe）を偽物に替える
expect_output 0 "OK" "tiers: 段ごとの点検が足りない物と入れ方を返し、--json の形と終了コードを守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/tiers/tests"
scope
# ---- rent-or-buy: 借りるか買うかの部品（アルゴリズムと Claude への当てはめの 2 モジュール。ネットワークと ~/.cache には触らない）----
scope rent-or-buy
expect_output 0 "OK" "rent-or-buy: fixed の最悪 2 倍未満・問い合わせ口の 2 回の呼び方・境目の 4 つの決まり・モデル名の揃えを守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/rent-or-buy/tests"

# ---- launch-auth: 信頼すると決めた起動スクリプトに認証を足すフック（宣言と信頼の 2 つのデータ・書き換える 1 行・1 回きりの控え・認証を子にだけ渡す）----
scope launch-auth
expect_output 0 "OK" "launch-auth: ツールが宣言し使う人が信頼した起動スクリプトだけを書き換え、控えの無い launch は起動せず、認証を子にだけ渡してトークンを出さない" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/launch-auth/tests"

# ---- multi-account（libs/multi-account/）: 複数アカウントの部品（アカウントの選び方・CLAUDE_CONFIG_DIR と GH_TOKEN を子の環境にだけ渡す。写しは works-dispatch/dispatch/vendor/）----
scope libs/multi-account/ works-dispatch/dispatch/vendor/multi_account_lib/
expect_output 0 "OK" "multi-account: 設定の読み方・選ぶ順・gh の鍵を子にだけ渡し出力に書かない・境目（標準ライブラリだけ・3.9 で読める・使う側の言葉を持たない）を守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/libs/multi-account/tests"
scope
# ---- login-shell（libs/login-shell/）: 利用者のシェルでコマンドを探す部品（アカウントの起動コマンドの点検。写しは works-dispatch/dispatch/vendor/ と tiers/lib/vendor/）----
scope libs/login-shell/ works-dispatch/dispatch/vendor/login_shell.py tiers/lib/vendor/login_shell.py
expect_output 0 "OK" "login-shell: POSIX はログインかつ対話のシェルに聞き、Windows は PATH の次に PowerShell に聞き、起動できなければ見つからないと答える・境目（標準ライブラリだけ・3.8 で読める）を守る" \
    "$PY_BIN" -B -m unittest discover -s "$ROOT/libs/login-shell/tests"
scope
# --out に値を取らせると `<位置引数> --out` の並びで位置引数を吸う。3 本とも並びごと固定する
expect_output 0 "OUT_FLAG_OK" \
    "attention 3 本: --out は値を取らず位置引数を吸わない。一時ファイルは 0600。セクションの行番号は材料の中の ## を拾わない。手順書が同じ並びで呼び、読み戻しの Read を allowed-tools に持つ" \
    "$PY_BIN" - "$ROOT" <<'PY'
import importlib.util, pathlib, sys
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1])


def load(stem):
    spec = importlib.util.spec_from_file_location(stem, root / f"attention/scripts/{stem}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# (script, 並び, 吸われては困るフィールドと期待値, 手順書, 手順書に在るべき呼び)
cases = [
    ("whose-turn", ["--materials", "taro", "--out"], "login", "taro",
     "whose-turn", "--materials $ARGUMENTS --out"),
    ("catchup", ["--switch", "1569", "指摘", "--out"], "words", ["1569", "指摘"],
     "catchup", "`catchup.py --switch <それ> --out`"),
    ("what-am-i-doing", ["--topic", "今の修正", "--out"], "topic", ["今の修正"],
     "what-am-i-doing", 'what-am-i-doing.py" --out'),
]
for stem, argv, field, want, doc, call in cases:
    a = load(stem).parser().parse_args(argv)
    assert a.out is True, f"{stem}: --out が立たない"
    assert getattr(a, field) == want, f"{stem}: {field} を吸われた（{getattr(a, field)!r}）"
    text = (root / "attention/skills" / doc / "SKILL.md").read_text(encoding="utf-8")
    assert "allowed-tools: Bash, Read" in text, f"{doc}: 読み戻しの Read が allowed-tools に無い"
    assert call in text, f"{doc}: 手順書の呼びが {call} になっていない"

# セクションの行番号は Read の offset に直接使う。材料の本文は行頭に ## を持つことがあるので、
# 印を渡した script はそこで止める（実測: issue の本文が `## 評価方法` で始まっていた）
sys.path.insert(0, str(root / "attention/scripts/lib"))
import outfile  # noqa: E402
body = "# 題\n## 経過（依頼と）\n本文\n## いま手元\n==== 印 ====\n## 人の本文が持つ見出し"
assert outfile.index(body) == ["2 経過", "4 いま手元", "6 人の本文が持つ見出し"], outfile.index(body)
assert outfile.index(body, stop=("==== 印", "材料")) == ["2 経過", "4 いま手元", "5 材料"], \
    outfile.index(body, stop=("==== 印", "材料"))
assert outfile.label("## " + "あ" * 30).endswith("…"), "長い見出しが畳まれない"

# 一時ファイルは 0600。open() で作ると umask 任せ（既定 0022）で 0644 になり、Linux の
# gettempdir()（= /tmp）では同じ機の別の利用者が PR / issue の中身を読める
import contextlib, io, os, re, stat  # noqa: E402
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    outfile.run_to_file(lambda: print("# 題\n## セクション"), "検査")
out = buf.getvalue()
m = re.search(r"報告は (\S+) に書いた", out)
assert m, out
if os.name == "posix":
    mode = stat.S_IMODE(os.stat(m.group(1)).st_mode)
    assert mode == 0o600, f"一時ファイルが {oct(mode)}（/tmp では他の利用者が読める）"
else:
    print("  ok   outfile の一時ファイルは 0600 # SKIP posix-mode: posix でない OS はファイルの mode を持たない")
assert "セクション（Read の offset）: 2 セクション" in out, out
os.unlink(m.group(1))
print("OUT_FLAG_OK")
PY

scope
# ---- attention/scripts/figure-check: 絵（系の前後の図）の幅・行数・縦線・箱の検査 ----
# gh にも git にも触らない。通る図はコマンドの本文の例（14 行）そのもの。合否は落ちる／通るだけでなく行と桁が出ることで見る
FC_CASE="$ROOT/tests/figure-check-case.py"
expect_output 0 "FIGURE_OK" "figure-check: コマンドの本文の例（14 行）が通り、行数と最大桁が出る（file でも stdin でも同じ 1 行、exit 0）" \
    "$PY_BIN" "$FC_CASE" pass
expect_output 0 "FIGURE_OK" "figure-check: 60 桁を超える行は行番号と実際の幅で落ちる（東アジア幅は 2。縦線が揃っていれば幅の 1 件だけ）" \
    "$PY_BIN" "$FC_CASE" width
expect_output 0 "FIGURE_OK" "figure-check: 15 行目（空行でも）があれば行数で落ちる" \
    "$PY_BIN" "$FC_CASE" lines
expect_output 0 "FIGURE_OK" "figure-check: 縦線の列（2 行以上に立つ桁）以外の │ は行と桁で落ち、縦線の列が添う" \
    "$PY_BIN" "$FC_CASE" bar
expect_output 0 "FIGURE_OK" "figure-check: 縦線の列が 1 つも無ければ、その │ がずれとして出て列は「無い」" \
    "$PY_BIN" "$FC_CASE" bar-lone
expect_output 0 "FIGURE_OK" "figure-check: ┌┐ と └┘ の幅が違えば箱がずれ（行と桁と両辺の幅）。対の罫線が無い行もそう言う" \
    "$PY_BIN" "$FC_CASE" box
expect_output 0 "FIGURE_OK" "figure-check: 空の入力は「通った」と言わない" \
    "$PY_BIN" "$FC_CASE" empty
expect_exit 1 "figure-check: 知らないケース名は落ちる（検査自体の空振りを防ぐ）" "$PY_BIN" "$FC_CASE"

