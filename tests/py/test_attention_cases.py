"""attention（/catchup・/what-am-i-doing・/whose-turn・/my-turn の部品）のケースの台本を起動する表。

取得（gh・GraphQL）は試験の外。台本が見るのは、材料から出力を作る規則だけ（取得を代役にすると、検査の対象が自分で書いた代役になる）。
git の状態を動かす物は、台本が一時のリポジトリを作って本物の git で動かす。GitHub・本物のセッションの記録・VS Code には触らない。
"""
import contextlib
import io
import os
import pathlib
import re
import stat
import types

import pytest
from case_scripts import PYTHON, Row, check, ran, rows
from gate_hook import REPO, load

SCRIPTS = REPO / "attention" / "scripts"
SWITCH = "tests/catchup-switch-case.py"
CASES = [
    *rows("tests/catchup-case.py",
          ("catchup: 自分の最後の発言が「私が最後にしたこと」になる", "mine", "レビュー結果です。block が 1 件あります"),
          ("catchup: 依頼ボタンも未解決スレッドも無い名指しの依頼をターンとして拾う", "mine", "自分宛の依頼が来ていて、その後に自分は発言していない"),
          ("catchup: 依頼が「渡された時点」より前でも拾う", "ask-before-handover", "人にしか判断できない 3 点"),
          ("catchup: 未発言の件はそう言う（作成時に落とさず、渡された時点を出す）", "ask-before-handover", "で自分に渡された"),
          ("catchup: レビュー依頼が来ていれば立場はレビュアー", "ask-before-handover", "レビュアー · ● 自分の番"),
          ("catchup: 本文の依頼を優先しつつ、後から押された依頼ボタンも申し送る", "ask-prefers-text", "レビュー依頼 を出している"),
          ("catchup: 依頼も担当も発言も無ければ「私の番」ではなく、立場は未参加", "waiting", "未参加 · ○ 待ち — レビュー待ち: someone"),
          ("catchup: 作者なら立場は実装者", "ci-unknown-conclusion", "実装者（作者） · ● 自分の番"),
          ("catchup: 知らない conclusion は赤に倒す。理由が複数なら箇条書き", "ci-unknown-conclusion", "    - CI 赤は作者（自分）しか外せない"),
          ("catchup: 赤いチェックの名前を出す", "ci-unknown-conclusion", "赤 1 件（deploy）"),
          ("catchup: 赤いチェックに行き先の URL を添える", "ci-red-url", "lint  https://example.invalid/runs/1"),
          ("catchup: 焦点で CI の材料を外したときは、落ちた理由は見ていないと断り、CI を付ける口を書く",
           "ci-red-url", "CI が落ちた理由（上の URL か gh pr checks で見る）"),
          ("catchup: 走っている最中は赤にも緑にも数えない", "ci-running", "実行中 1 件"),
          ("catchup: 未送信レビューを自分の宿題として出す", "pending-review", "書きかけのレビューが未送信"),
          ("catchup: 未送信レビューを時系列に混ぜない（相手には届いていない）", "pending-review", "その後に起きたこと — 0 件"),
          ("catchup: 自分が入っている未解決スレッドの返答をターンとして拾う", "thread-turn", "未解決スレッド 1 件で相手が返している（自分が返すターン）"),
          ("catchup: チェックが 1 本も無い状態を「全 pass」と言わない", "no-checks", "CI: 報告なし"),
          ("catchup: 触っていない件はそう言う", "no-checks", "この件で自分はまだ何もしていない"),
          ("catchup: API の値をそのまま出さず、中身を先に書いて原語を括弧で添える", "waiting", "まだ承認されていない（REVIEW_REQUIRED）"),
          ("catchup: 取得上限に当たったら黙って切らず、何を見落としうるかまで申告する",
           "cap", "コメントの古い方 139 件（140 件中、新しい 1 件だけ取った）"),
          ("catchup: 引用だけの本文を発言の中身として扱わない", "quote-only", "（本文なし）"),
          ("catchup: login に結び付いていない commit を、ローカルの git config の user.email と照合して自分の push にする",
           "push-alias", "その後に起きたこと — 0 件"),
          ("catchup: メールが一致しなければ、結び付いていない commit は名前のまま他人として出す（名前では照合しない）",
           "push-stranger", "me-git が push"),
          ("catchup: 照合に外れた結び付き無しの commit を末尾で申告する", "push-stranger", "結び付いていない commit（名前: me-git）が誰のものか"),
          ("catchup: 自分の件で本文なしの承認と解決済みスレッドは「求められていること」に拾わない", "ask-on-my-item-empty", "自分の最後の発言（"),
          ("catchup: 自分の PR でレビュー依頼が誰にも出ていなければ、渡すのは私",
           "own-pr-unrequested", "レビュー依頼が誰にも出ていない（依頼先を決めるのは自分）"),
          ("catchup: 名指しで呼ばれただけの件は「未参加 · 私の番」（どちらでもないと断定しない）",
           "mentioned-outsider", "未参加 · ● 自分の番 — 自分宛の依頼が来ていて"),
          ("catchup: push は返事ではない——最後の痕跡が push でも、依頼は最後の発言より後から探す", "push-not-cutoff", "再確認をお願いします"),
          ("catchup: 自分の件では名指しの無い発言も最後の 1 件を拾い、名指しが無いと断る", "ask-on-my-item", "名指しはない。自分の件への発言"),
          ("catchup: 名指しの無い発言は、問いかどうかを機械で決めずにターンの理由に書く", "ask-on-my-item", "問いかは本文で確かめる"),
          ("catchup: 参照（他の PR がこの番号を書いた）を出来事に数えない", "refs-not-events", "その後に起きたこと — 0 件"),
          ("catchup: 参照はつながっている先に置く", "refs-not-events", "#99 別の PR"),
          ("catchup: 自分の PR の assignee は、それだけでは「私の番」の理由にならない", "assignee-own-pr", "○ 待ち — レビュー待ち: someone"),
          ("catchup: issue では担当がターンの根拠で、立場も担当", "issue-assignee", "担当 · ● 自分の番 — 自分が担当（assignee）"),
          ("catchup: issue の「見ていないもの」に diff を書かず、本文は上限で切れた分だけ申告する", "issue-not-seen", "ISSUE_UNSEEN_OK"),
          ("catchup: 知らないケース名は落ちる（検査自体の空振りを防ぐ）", "", "使い方", 1),
          ("catchup: 引数の語を対象と焦点（指摘・地図・CI）に分ける。焦点だけ・引数なしは今のブランチ", "split-words", "SPLIT_OK"),
          ("catchup: 末尾の材料は有れば全部出す（自分の PR にも地図）。焦点はその 1 つに絞り、issue には無い", "tails-by-existence", "TAILS_OK"),
          ("catchup: 焦点なしの既定では、赤なら CI の材料が付くので「見ていない」と断らず、PR なら地図が付くと言う",
           "tails-default-wording", "WORDING_OK"),
          ("catchup: 指摘の材料は相手の発言がある未解決スレッドだけ。相手の最後の発言と head の前後の行、file の外の行はそう言う",
           "threads-material", "THREADS_OK"),
          ("catchup: 私が返すターンで相手が私の発言の後に返した件は、私の発言以降の変更を今の姿に帯で出す。共通の字下げは落とし、代入の文字列リテラルの中は畳む。字下げのある def も関数の境目",
           "threads-since", "SINCE_OK"),
          ("catchup: ブランチ名の番号は区切りに挟まれた数字だけ（版の数字を番号にせず、1 桁は通す）", "branch-number", "BRANCH_OK"),
          ("catchup: CI の材料は Actions の run だけログを取り、行頭の印を落として最後の ##[error] までにする", "ci-material", "CI_OK"),
          ("catchup: 本文の材料は作者の本文を 60 行まで（--full で全部）、閉じる issue は冒頭 12 行。行は 1 文字も変えない", "body-material", "BODY_OK"),
          ("catchup: 本文が # で指す番号の冒頭を 3 件まで出す（自分・閉じる issue・URL の fragment は除く。PR は PR と言う）", "body-refs", "REFS_OK"),
          ("catchup: 取り込み先が既定ブランチでなければそのブランチとブランチの PR（fork の同名は除く）を出し、上に積む open PR は 3 件＋「他にもある」",
           "stacked", "STACKED_OK"),
          ("catchup: 取り込み先が既定ブランチなら取り込み先の行は出ない", "stacked-default", "STACKED_OK"),
          ("catchup: 依頼先の候補（GitHub の提案）は持ち主の PR で今の依頼が無く、人に依頼したことが無いか依頼が外れてレビューが付いていないときに根拠つきで出し、空なら「なし」、依頼・依頼後のレビューなら出ない。作者以外の人だけが担当でレビューが無ければ作者でなく担当に出す",
           "suggested", "SUGGESTED_OK"),
          ("catchup: 作者以外の人のレビューが付いて依頼が残っていない自分の PR は再依頼のターン（人宛の依頼の記録が無ければ理由を言い分けて候補も出す。Bot 宛と混ざっても並びに依らず人宛を拾う）、レビューの無い作者以外だけの担当なら担当待ち、依頼が外れただけ・作者自身や Bot のレビュー・Bot 宛や依頼先が null の依頼だけなら今どおり未依頼、Team への依頼は待ちで時系列に名前で出す、reviewDecision が null でも意見から導かず再依頼のターン、依頼の出来事の窓が埋まり hasPreviousPage が偽でないときだけ見ていないものに出し、自分の PR で分け方が変わる読み違いを添える、QUERY が判定の頼る選択（依頼先と作者の __typename・依頼の出来事の itemTypes と pageInfo）を取る（#1901）。持ち主は /whose-turn と同じ lib/turn.py の owners で、作者以外の人だけが担当の PR は下書き・CI 赤・衝突・要修正・マージのターンを担当へ移し、依頼の記録か他人のレビューがあれば依頼先を決めるターンは作者に残す。変更要求の全員に人として依頼し直していれば要修正を立てない（#1843）。assignee の種別が取れない GitHub では作者が持ち、見ていないものに出す",
           "formal-state", "FORMAL_OK"),
          ("catchup: assignedActors の無い GitHub では種別なしで取り直して印を付け、ほかの GraphQL エラーと gh の失敗では止まる。504 は本文に errors があってもやり直す",
           "fetch-legacy", "FETCH_OK"),
          ("catchup: 私の痕跡以降に変わった file——基準がレビューなら厳密、作者側の commit だけ file を取り取り込みは数だけ、status は git の 1 文字で最後の commit のもの",
           "since-review", "SINCE_OK"),
          ("catchup: 基準が本文コメントなら commit の日付で置いた近似と断り、最初の commit より前ならセクションを出さない", "since-approx", "SINCE_OK"),
          ("catchup: 基準の commit が履歴に無ければ（rebase / amend）その 1 行だけで、file は取りに行かない", "since-rewritten", "SINCE_OK"),
          ("catchup: allCommits が 100 本で切れていて基準が窓に無ければ「書き換え」と断定せず、取っていないと言う", "since-outside", "SINCE_OK"),
          ("catchup: 地図の変更に、各枠の前の飛び先 path:行 と見出しの断り。散文（md）も枠、新規は path:1、削除 file だけ飛び先が無い",
           "map-jumps", "MAP_JUMPS_OK"),
          ("catchup: 私の発言以降の変更の最初の枠は、1 枠で上限の行数を超えても出す（何も出さずに「残り 1 枠」だけ言わない）",
           "threads-since-big", "SINCE_BIG_OK"),
          ("catchup: スレッドの私が返すターンは理由・依頼・指摘の材料で同じ式——bot の発言は数えない・人の PR の他の人同士のスレッドは私のターンでない・自分の PR の新しい指摘は私のターン・待つスレッドが 2 つなら新しい返事を依頼にする",
           "thread-turn-rules", "THREAD_RULES_OK"),
          ("catchup: git が読めなかった（timeout など）とき、範囲・既定ブランチより先・未コミットの変更で「変更なし」と断定せず、読めなかったと書く",
           "git-failed", "GIT_FAILED_OK"),
          ("catchup: 範囲の両端は . を含んでよい（v1.2.0..v1.3.0 のタグ・release/1.2...HEAD）。最初の .. が区切り", "range-dotted", "RANGE_DOTTED_OK"),
          ("catchup: CI のチェックが取得の上限を超えていれば、取った分だけで全 pass と言い切らず、残りを見ていないものに書く。CI の行も「取った N 件は全 pass」と言い、HTML の札を緑にしない",
           "cap-checks", "CAP_CHECKS_OK"),
          ("catchup: 指摘の相手の発言が引用行だけ（alert 記法）なら全文を空で出さずにそのまま出す。引用と本文が混ざれば引用を落とす",
           "threads-quote-only", "THREADS_QUOTE_OK"),
          ("catchup: 削除された行への指摘（diffSide が LEFT）は head の同じ番号の行を出さず、端末は削除された側と言い、HTML の抜粋は削除された行の前後",
           "threads-left", "THREADS_LEFT_OK"),
          ("catchup: @Me は me への呼びかけ・他の人同士のスレッドを私が最後に発言したと言わない・空行で終わる引用だけの発言も全文を出す・自分の PR の未返信の指摘を 1 行目の理由に数える・削除された行の場所に base の版と添える・渡した PR で担当の仲間が返したスレッドを私のターンにしない",
           "thread-speaker-and-mentions", "THREAD_SPEAKER_AND_MENTIONS_OK"),
          ("catchup: 私の後の発言より前の指摘を依頼にしない・担当に渡した自分の PR の新しい指摘を私のターンにしない・解決済みのスレッドの @me を依頼にしない・CI の材料も見ていない残りを断る・削除された側の行への指摘で file まるごとを枠にしない・HTML も持ち主の側の人が最後に返したと言う・commit の無いリポジトリでも HTML に差分を出す",
           "ask-conditions-and-side-threads", "ASK_CONDITIONS_AND_SIDE_THREADS_OK"),
          ("catchup: 担当に渡した自分の PR で、レビュアーの新しい指摘・担当が返したスレッド・名指しの無いコメントを 1 行目の私の番の理由と依頼にしない・削除された側の行への指摘でも私の発言以降に変わったかを出す・私が返すターンのスレッドを一覧の先に出す・依頼は私が入っているスレッドの返事を先に取る・HTML の差分も複写先を元との差にしない",
           "handed-pr-reasons-and-thread-order", "HANDED_PR_REASONS_AND_THREAD_ORDER_OK"),
          ("catchup: 担当に渡した自分の PR で担当が立てたスレッドを私のターンにする・名指しの無い発言を見ていないのに「私の件への発言も無い」と言わない・日付のブランチ名の年を番号にしない・他の人が rebase した私の commit を私の push に数えない",
           "assignee-thread-and-push-attribution", "ASSIGNEE_THREAD_AND_PUSH_ATTRIBUTION_OK"),
          ("catchup: ほかの人だけが assignee の自分の issue で名指しの無い発言を私への依頼に読まない・他の人の commit を私が rebase して push したら私の push に数える・持ち主でない共同の担当に作者のスレッドのターンを立てない・担当が立てて重ねて聞いたスレッドを私のターンにする",
           "issue-asks-and-assignee-thread-turns", "ISSUE_ASKS_AND_ASSIGNEE_THREAD_TURNS_OK"),
          ("catchup: スレッドのターンを /whose-turn と同じ式で決める——担当に渡した PR で担当のメモや私も書いたスレッドにレビュアーが返したら担当のターン、ほかの人の PR で作者でないレビュアーが重ねたら作者のターン",
           "thread-turns-match-whose-turn", "THREAD_TURNS_MATCH_WHOSE_TURN_OK"),
          ("catchup: Bot だけが assignee の自分の issue で名指しの無い発言を依頼に読む・私が rebase して push した結び付き無しの commit を挙げない・変わった file を path 順に並べる・head の file の行を改行でだけ分ける",
           "bot-assignee-issue-and-head-lines", "BOT_ASSIGNEE_ISSUE_AND_HEAD_LINES_OK"),
          ("catchup: 私が返すターンのスレッドは、ほかの所で後から私が発言しても依頼から落とさない",
           "owed-thread-stays-in-ask", "OWED_THREAD_STAYS_IN_ASK_OK"),
          ("catchup: ブランチ名で呼んだ回の配線——origin にだけ在る PR の無いブランチは origin/<名前> の tip を commit として出し、引けなければ理由で止まる。移れた先に PR が無ければ移った行を出し「移らない」と言わない（HTML のローカルのセクションにも残す）",
           "branch-wiring", "BRANCH_WIRING_OK"),
          ("catchup: main() の受け口の配線——焦点の断りは人の語（内部 key を出さない）、commit の 地図 は断らない、none の --frame は PR か commit に案内して止まる、commit の --switch は移る先が無いと言う",
           "main-wiring", "WIRING_OK"),
          ("catchup: commit（sha・HEAD~2・タグ）を渡すと GitHub に聞かず、題と本文・木・変更の中身（枠と飛び先）を出す。--frame は 1 file を全部",
           "commit", "COMMIT_OK"),
          ("catchup: commit の範囲 A..B（A...B は merge-base から）を渡すと、commit の一覧（古い順）・木・変更の中身（枠と飛び先は B の版）を 1 commit と同じ形で出す。--frame は 1 file を全部",
           "range", "RANGE_OK"),
          ("catchup: PR も番号も無いブランチ（main 等）でも止まらず、GitHub に聞かずにローカルのブランチと未コミットの中身（枠と飛び先）を出す",
           "no-target", "NO_TARGET_OK"),
          ("catchup --switch: issue の移る先は名前に番号を持つローカルのブランチが 1 本のときだけ（純関数。0 本・2 本以上は候補名）",
           "issue-branch", "ISSUE_OK"),
          ("catchup --switch: 結果の行は見出しの URL の直下（コマンドの本文が位置に依存する）。無ければ足さない", "branch-line", "LINE_OK")),
    *rows("attention/scripts/catchup.py",
          ("catchup: 番号でも URL でもない引数は、gh を叩く前に落とす", "abc", "番号か PR / issue の URL、ローカルの commit を渡す", 1),
          ("catchup: 対象を 2 つ渡したら gh を叩く前に落とす", "1 2", "対象は 1 つだけ渡す", 1),
          ("catchup: cp1252 強制下でも引数エラーの日本語が出る",
           "abc", "番号か PR / issue の URL、ローカルの commit を渡す", 1, (("PYTHONIOENCODING", "cp1252"),)),
          ("catchup: --switch の口がある（コマンドの本文が番号か URL の呼び方に付ける）", "--help", "--switch")),
    *rows(SWITCH,
          ("catchup: ブランチ名で呼ぶと移る（ローカルのブランチ／origin にだけ有るブランチは作って／既に居る／未コミットで移らない）。移ったブランチでは既定ブランチより先の commit の変更が木と枠で出て、main では出ない",
           "branch-name", "OK"),
          ("catchup --switch: きれいな木なら移り、元のブランチ名を行に残す", "moved", "SWITCH_OK"),
          ("catchup --switch: 追跡ファイルの未コミット（git は持ち越せる）があれば移らず、変更もそのまま", "dirty", "SWITCH_OK"),
          ("catchup --switch: 未追跡だけなら移り、持ち越した数を行に書く", "untracked", "SWITCH_OK"),
          ("catchup --switch: ignored の file を対象のブランチが追跡していれば上書きせず止まる（--no-overwrite-ignore）", "ignored", "SWITCH_OK"),
          ("catchup --switch: 既に居れば移らず、居る扱い（ローカルのセクションが付く）", "already", "SWITCH_OK"),
          ("catchup --switch: 別の worktree に checkout 済みのブランチには移らず、機械の言葉でその旨", "worktree", "SWITCH_OK"),
          ("catchup --switch: origin にだけあるブランチは、その 1 本を fetch して作って移る（ローカルの古い追跡 ref からは作らない。追跡先は origin/<ブランチ>）",
           "remote-only", "SWITCH_OK"),
          ("catchup --switch: ローカルに無いブランチでも guard が先——未コミットがあれば fetch もせず止まり、一手は git switch でなく「もう一度 /catchup」、行に今どこに居るかが添う",
           "remote-dirty", "SWITCH_OK"),
          ("catchup --switch: origin から作るときも ignored の file を上書きせず、拒まれたらブランチを作らない", "remote-ignored", "SWITCH_OK"),
          ("catchup --switch: ローカルにも origin にも無ければ作らずそう言う（merge 済みなら削除済みと取り方、届かなければ git の言い分、応答が無ければ timeout）",
           "none", "SWITCH_OK"),
          ("catchup --switch: fork の PR のブランチがローカルに無ければ origin の refs/pull/N/head から作って移り、追跡先は gh pr checkout と同じ",
           "fork-remote", "SWITCH_OK"),
          ("catchup --switch: fork の PR のブランチの追跡先は、作った回が途中で落ちても次の回に揃い、人が付けた追跡先は替えない", "fork-tracking", "SWITCH_OK"),
          ("catchup --switch: 切り替え・途中で落ちる切り替え・人の編集と commit などをでたらめな順に重ねても、人の commit と編集を失わず、切り替えたブランチの追跡先が揃う",
           "any-order", "SWITCH_OK"),
          ("catchup --switch: origin が別のリポジトリ・origin 無しなら移らない（その行にも今どこに居るかが付く）", "origin-mismatch", "SWITCH_OK"),
          ("catchup --switch: git の checkout でない場所では移らない（落ちない）", "no-git", "SWITCH_OK"),
          ("catchup --switch: guard の git status が読めなければ（None）止める。空と同じにしない（純関数）", "status-none", "SWITCH_OK"),
          ("catchup --switch: fork の PR は名前だけでは移らず、ローカルのブランチが head の commit を含むときだけ移る（ローカルが古い・無関係なら移らない）",
           "fork", "SWITCH_OK"),
          ("catchup --switch: head が main の fork PR でローカルの main に移らず、<owner>/main を無ければ refs/pull/N/head から作り、あればそれに移る。消えた fork は名前だけでは移らない",
           "fork-main", "SWITCH_OK"),
          ("catchup --switch: origin が自分の fork（三角 workflow）なら、その fork からの PR は名前一致で移る", "triangular", "SWITCH_OK"),
          ("catchup --switch: 解決済みの merge（MERGE_HEAD あり）は「途中」と言って移らない（stash は MERGE_HEAD を消す）", "merge", "SWITCH_OK"),
          ("catchup --switch: post-checkout hook が非 0 でも HEAD は移っているので移った扱い（終了コードで判定しない）", "hook", "SWITCH_OK"),
          ("catchup --switch: index.lock（他のセッションが git を動かしている最中）なら移れず、その名前が行に出る", "lock", "SWITCH_OK"),
          ("catchup --switch: 同名のタグがあってもブランチを見失わない", "tag-shadow", "SWITCH_OK"),
          ("catchup --switch: - で始まるブランチ名をオプションと取り違えない", "dash-name", "SWITCH_OK"),
          ("catchup --switch: detached から移れ、置き去りの commit の警告を行に添える", "detached", "SWITCH_OK"),
          ("catchup --switch: 衝突した rebase の途中なら「途中」と言って移らない（commit か stash とは言わない）", "rebase", "SWITCH_OK"),
          ("catchup --switch: issue は名前に番号を持つローカルのブランチが 1 本のときだけ移る（0 本・2 本以上は候補名）", "issue", "SWITCH_OK"),
          ("catchup --switch: ローカルのセクションで、PR の head より後ろなら数え、head を持っていなければそう言う", "behind", "SWITCH_OK"),
          ("catchup --switch: 知らないケース名は落ちる（検査自体の空振りを防ぐ）", "", "", 1)),
    *rows("tests/attention-run-python-case.sh",
          ("attention run-python.sh: python3 が Microsoft Store へ誘う代わりの物なら、次の python を選ぶ", ("store", PYTHON), "PICKED"),
          ("attention run-python.sh: python3・python で見つからなくても、版の付いた名前（python3.14）の本物を選ぶ", ("versioned", PYTHON), "PICKED"),
          ("attention run-python.sh: 起きる Python が無ければ、訳と直し方を出して 1 で終わる", ("none", PYTHON), "Python 3.9 以上が見つからない", 1)),
    *rows("tests/my-turn-prep-case.py",
          ("my-turn-prep: --sync は PR のブランチに居て遅れているだけなら PR の先頭まで fast-forward し、別のブランチ・detached・未コミット・先に進んだ・分かれたローカルは動かさずに止まる",
           "sync", "SYNC_OK"),
          ("my-turn-prep-case: 知らないケース名は落ちる（検査自体の空振りを防ぐ）", "", "使い方", 1)),
    *rows("tests/what-am-i-doing-case.py",
          ("what-am-i-doing: 依頼と返答を対で並べる（片方だけでは追いつけない）", "pairs", "→ 直して push しました"),
          ("what-am-i-doing: ツールの出力を依頼に数えない（tool_result も user レコードで落ちる）", "ignores-tool-results", "やり取り 1 往復"),
          ("what-am-i-doing: 区切りになる操作を Bash の中身から拾う", "landmarks", "テスト実行・コミット・push"),
          ("what-am-i-doing: 何のツールを何回使ったかを添える", "tool-counts", "ツール Bash×2, WebSearch×1"),
          ("what-am-i-doing: 返答は最初のひとまとまりだけ（全文だと記録の写しになる）", "first-reply-only", "ONLY_FIRST_OK"),
          ("what-am-i-doing: 題が無いセッションはそう言う", "no-title", "（タイトルが付いていない）"),
          ("what-am-i-doing: 開始は記録の 1 件目から取る（ctime は追記のたび動く）", "start-time", "開始 01-05"),
          ("what-am-i-doing: 上限を超えたら黙って切らずに省いた数を書く", "elide", "間の 21 往復は省いた"),
          ("what-am-i-doing: --full なら省かない", "full", "29 番目のお願いです"),
          ("what-am-i-doing: 記録が無ければ落ちる（黙って空を出さない）", "missing", "セッション記録が見つからない", 1),
          ("what-am-i-doing: 作業場のパスに . を含んでも記録を見つける（置き場の名前は英数字以外が全部 -）", "dotted-cwd", "DOTTED_OK"),
          ("what-am-i-doing: session id の記録が無いとき、同じ置き場の別の会話の記録へ倒れない", "other-session", "OTHER_OK"),
          ("what-am-i-doing: stdio を cp1252 に強制しても日本語の報告が出る", "pairs", "→ 直して push しました", 0, (("PYTHONIOENCODING", "cp1252"),)),
          ("what-am-i-doing: 立場の対象は会話で一番呼ばれている番号から当てる（ブランチ頼みは別件を拾う）", "pick-reference", "PICK_OK"),
          ("what-am-i-doing: 未コミットのパスを位置で切らない（strip で桁がずれる）", "dirty-paths", "DIRTY_OK"),
          ("what-am-i-doing: 未コミットの変更を木で出す（周辺つき、新規は行頭 +、変更は ~）", "dirty-tree", "TREE_OK"),
          ("what-am-i-doing: 未コミットの中身は今の姿に機械が帯を入れた枠（コードは関数まるごと・散文は文脈 3 行。前の行はコメント）。各枠の前に飛び先 path:行。改名は新規に化けない。未追跡は先頭と骨組み。--frame は 1 file を全部。git diff が失敗したら断る",
           "frames", "FRAMES_OK"),
          ("what-am-i-doing: --topic はその語が出た往復だけを出す（/catchup が会話の話題を追う背骨）", "topic", "TOPIC_OK"),
          ("what-am-i-doing: 見ていないものを実際の状態に合わせる（省いた・外した往復は件数と見落としうるものを書く）", "unseen-wording", "UNSEEN_OK"),
          ("what-am-i-doing: 人の発言を見分け、suggestion_accepted を数え、知らない promptSource の値と依頼の 0 件を知らせる",
           "prompt-sources", "SOURCES_OK"),
          ("what-am-i-doing: 立場の判定は /catchup と共用の純関数。送ったレビューも数え、「どちらでもない」とは言わない", "stance", "STANCE_OK"),
          ("what-am-i-doing: 知らないケース名は落ちる（検査自体の空振りを防ぐ）", "", "使い方", 1)),
    *rows("attention/scripts/whose-turn.py",
          ("whose-turn: --help に判定の定義と見ていないものが出る", "--help", "見ていないもの")),
    *rows("attention/scripts/what-am-i-doing.py",
          ("what-am-i-doing: 入口から本体の引数の説明が出る", "--help", "--topic")),
    *rows("attention/scripts/open-file.py",
          ("attention-open: 入口から本体の引数の説明が出る", "--help", "usage: attention-open")),
    *rows("tests/figure-check-case.py",
          ("figure-check: コマンドの本文の例（14 行）が通り、行数と最大桁が出る（file でも stdin でも同じ 1 行、exit 0）", "pass", "FIGURE_OK"),
          ("figure-check: 60 桁を超える行は行番号と実際の幅で落ちる（東アジア幅は 2。縦線が揃っていれば幅の 1 件だけ）", "width", "FIGURE_OK"),
          ("figure-check: 15 行目（空行でも）があれば行数で落ちる", "lines", "FIGURE_OK"),
          ("figure-check: 縦線の列（2 行以上に立つ桁）以外の │ は行と桁で落ち、縦線の列が添う", "bar", "FIGURE_OK"),
          ("figure-check: 縦線の列が 1 つも無ければ、その │ がずれとして出て列は「無い」", "bar-lone", "FIGURE_OK"),
          ("figure-check: ┌┐ と └┘ の幅が違えば箱がずれ（行と桁と両辺の幅）。対の罫線が無い行もそう言う", "box", "FIGURE_OK"),
          ("figure-check: 空の入力は「通った」と言わない", "empty", "FIGURE_OK"),
          ("figure-check: 知らないケース名は落ちる（検査自体の空振りを防ぐ）", "", "", 1)),
]


@pytest.mark.parametrize("row", CASES)
def test_attention(row: Row) -> None:
    check(row)


def test_every_switch_case_is_in_the_table() -> None:
    """catchup --switch: 表のケースと台本のケース（CASES）が 1 つずつ揃う

    台本に足して表に足し忘れたケースは、誰にも回されない"""
    code, listed = ran([PYTHON, str(REPO / SWITCH), "--list"])
    assert code == 0, listed
    assert sorted(listed.split()) == sorted(param.values[0].args[0] for param in CASES if param.values[0].script == SWITCH and param.values[0].args)


# ---- --out（報告を一時のファイルに書き、置き場とセクションの行番号だけを出す旗） ----
@pytest.fixture
def outfile(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS / "lib"))
    return load(SCRIPTS / "lib" / "outfile.py")


@pytest.mark.parametrize("name, body, definition, argv, field, want, call", [
    ("whose-turn", "lib/whose_turn_cli.py", ["判定の定義"], ["--materials", "taro", "--out"], "login", "taro", "--materials $ARGUMENTS --out"),
    ("catchup", "catchup.py", [], ["--switch", "1569", "指摘", "--out"], "words", ["1569", "指摘"], "`catchup.py --switch <それ> --out`"),
    ("what-am-i-doing", "lib/what_am_i_doing.py", [], ["--topic", "今の修正", "--out"], "topic", ["今の修正"], 'what-am-i-doing.py" --out'),
])
def test_out_takes_no_value(monkeypatch: pytest.MonkeyPatch, name: str, body: str, definition: list[str], argv: list[str], field: str,
                            want: str | list[str], call: str) -> None:
    """--out に値を取らせると、`<位置引数> --out` の並びで位置引数を吸う。手順書が同じ並びで呼び、読み戻しの Read を allowed-tools に持つ"""
    monkeypatch.syspath_prepend(str(SCRIPTS / "lib"))
    parsed = load(SCRIPTS / body).parser(*definition).parse_args(argv)
    assert parsed.out is True and getattr(parsed, field) == want
    skill = (REPO / "attention" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    assert "allowed-tools: Bash, Read" in skill and call in skill


def test_the_section_lines_stop_at_the_mark(outfile: types.ModuleType) -> None:
    """セクションの行番号は Read の offset に直に使う。材料の本文は行頭に ## を持ちうるので、印を渡した呼び手ではそこで止める"""
    body = "# 題\n## 経過（依頼と）\n本文\n## いま手元\n==== 印 ====\n## 人の本文が持つ見出し"
    assert outfile.index(body) == ["2 経過", "4 いま手元", "6 人の本文が持つ見出し"]
    assert outfile.index(body, stop=("==== 印", "材料")) == ["2 経過", "4 いま手元", "5 材料"]
    folded = outfile.label("## " + "あ" * 30)
    assert len(folded) < 30 and folded[-1] == "…"


def test_the_report_file_is_only_for_its_owner(outfile: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """open() で作ると umask 任せで 0644 になり、/tmp では同じ機械の別の利用者が PR や issue の中身を読める"""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        outfile.run_to_file(lambda: print("# 題\n## セクション"), "検査")
    [path] = re.findall(r"報告は (\S+) に書いた", said.getvalue())
    sections = "セクション（Read の offset）: 2 セクション"
    assert sections in said.getvalue()
    if os.name != "posix":
        pytest.skip("SKIP posix-mode: posix でない OS はファイルの mode を持たない")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
