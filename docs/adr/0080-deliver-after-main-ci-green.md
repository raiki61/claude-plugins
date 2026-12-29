# 0080. 部署は、main に入れた後、自分の commit を含む main の CI の緑を見てから結果報告する

部署（works-dispatch が仕事ごとに立てる、Claude Code の会話と作業場）に関わる決め。部署は、`--land`（部署のブランチを main に入れる works-dispatch のコマンド）で入れた後、`python3 tests/ci-wait.py` を裏のコマンドで打ち、main の CI が緑なのを見てから結果報告する。
赤なら、原因の commit を入れた部署が自分で直す。自分の commit が原因でないと言い切れる赤は、点検（CI とルートの `tests/` を受け持つ部署）に渡す。

- 状態: 採用（一部。[0081](0081-land-reverts-its-own-red.md) が、決定 2＝部署が `tests/ci-wait.py` を別に打つ決めと、決定 3 の 1 のうちツールが原因を決めた赤で部署が自分で git revert を打つ所と、決定 4 の、窓口（持ち主と話して部署に仕事を配る会話）が代わりに入れたときに CI を見て直しを頼む所を置き換えた。ほかの決定は今も効く）
- 一部の置き換え: [0073](0073-land-bumps-and-no-tags.md) と [0077](0077-tests-run-only-in-ci.md) の「main に入った後の赤は点検が戻す」と、0077 の「見直す条件」に当たったときの打ち手（下の「見直す条件」）を置き換える。`--land` は CI を待たない決め（0073）と、試験を手元と `--land` のゲートで回さない決め（0077）はそのまま
- 日付: 2026-12-22
- 決めた人: 持ち主（2026-12-22「そうします。」。「取り込んだ後の試験が通るのを見てから、完了と報告する」という勧めへの答え）。見る run の選び方・赤を誰が直すか・待ち方は、頼みを受けた説明書の部署の推し（覆せる）
- 実装: 入った（`tests/ci-wait.py`、ルートの `CLAUDE.md` の「判断の線」、`.claude/company.toml` の役「担当」「作業」「窓口」の本文）

## 文脈

- 試験は main に入った後の CI だけが回す（0077）。部署は CI の結果を見ずに結果報告して畳まれたので、壊した部署が気づかないまま、main の赤が続いた。
- CI の見張り（`tests/ci-watch.py`）は、main へ入れるたびに走る。そのとき、入れたばかりの commit の run はまだ途中なので、その赤が見つかるのは次に誰かが main へ入れたときになる。
- main の CI は 1 回に 9〜14 分ほどかかる。main への push が続くと、待っている run は後の push の run に替えられて取り消される（`.github/workflows/test.yml` の `concurrency`）。自分の commit ちょうどの run は、決着しないことがある。

## 決定

1. **見る run**: 自分の commit を含む main の run のうち、最初に決着した（成功か失敗）物。取り消された run は数えない。落ちた job がどれも、GitHub がランナーを割り当てられずに終わった物の run も、commit を試していないので数えず、後の run を待つか回し直す。最初に決着した run が赤でも、最新の決着した run が緑なら、main はもう直っているので緑とみて、自分の commit が戻されていないかだけを確かめる。
2. **待ち方**: `tests/ci-wait.py` を裏のコマンド（Claude Code の Bash の `run_in_background`）で打ってターンを終え、終わりの知らせで再開する。待つ間、会話を動かし続けない。1 時間のうちに決着しなければツールが訳を出して終わるので、run の様子を見て打ち直す。
3. **赤のとき**: ツールは、落ちた試験を、1 つ前の決着した run でも落ちていた物と、この run で新しく落ちた物に分けて出す。部署はそれと、間に入った commit の中身を読んで決める。
   1. 自分の commit が原因か、原因でないと言い切れない: その部署が自分で直す。最初の手は自分の commit の git revert。直す commit のメッセージに赤の run の番号を書き（CI の見張りが直し済みとみて、同じ赤を点検に回さない）、`--land` で入れ、`tests/ci-wait.py` で見るところ（1）からやり直す。
   2. 自分の commit が原因でないと言い切れる: CI の見張りを `dispatch.py --call "CI の見張り" ci-watch` で呼んで点検に渡す（同じ赤のタスクが開いていれば足されない）。結果報告の決め手には、run の URL と言い切れる訳を書く。残った赤は、未解決の質問として書く。書く所は、結果報告の要約のファイルの頭書き（先頭の `+++` で囲んだ TOML）で、`[[open]]` の表を 1 つ足し、`question` フィールドに赤の run の URL、`holder` フィールド（その質問を最後まで追う担当者）に点検のタスク番号を書く。そのうえで、緑を待たずに結果報告する。もう誰かが直して main に入れていれば、その直しの commit を含む run をツールで見直す。点検の部署は渡す先が自分なので、原因がどの commit でも自分で直す（3 の待ちが先）。
   3. 部署が直している間にほかの部署が main へ入れると、CI の見張りが同じ赤を点検にも回す。見張りの知らせの文が、候補の commit を入れた部署が結果報告の前ならその部署を待つよう言うので、点検は重ねて戻さずにターンを終える。部署は、直して緑になったときも、原因でないと言い切ったときも、点検の開いているタスクに `dispatch.py --note <タスク番号>` で知らせる。点検はその知らせで再開し、直っていればタスクを閉じ、原因でないなら自分で直す。
4. **窓口が代わりに入れたとき**: 部署の `--land` が権限の判定に止められ、窓口（持ち主と話して部署に仕事を配る会話）が代わりに入れたときは、窓口が同じツールで見て、結果を返事に書く。赤なら、その commit が原因でないと言い切れない限り、受け持ちの担当（受け持ちの無いファイルなら作業）に直しを頼み、言い切れれば点検に渡す。

## 比べた案

- **`--land` が CI の緑を待ってから main に入れる**（採らない）: 0077 で捨てた案のまま。持ち主が選んだのは、入れた後に見る形。列で待つほかの `--land` も、1 本ごとに CI の時間だけ止まる。
- **`gh run watch` か `gh run list --commit` をそのまま使う**（採らない）: 前者は番号の決まった run 1 つを待ち、後者は commit ちょうどの run だけを出す。取り消された run の代わりになった後の run を追わない。`tests/ci-wait.py` は run の選び方だけを足し、run とログの読み方は `tests/ci-watch.py` の物を使う。
- **赤は全部、点検が直す**（0073・0077 の形。採らない）: 何を変えたかを一番知っている部署が畳まれた後に、点検が原因の commit を探すことになる。
- **ほかの部署の赤でも、緑に戻るまで結果報告しない**（採らない）: 点検が前のタスクの緑を待つ間、その赤を直すタスクが点検の順番待ちに並ぶと、互いに待って止まる。

## 理由

- 赤にした人がすぐ直し、直しに手間取るなら戻すのは、継続的インテグレーションの定石（Martin Fowler の「Continuous Integration」の「Fix Broken Builds Immediately」）。
- 原因でないと言い切れないときを自分の側に倒すのは、誰の物でもない赤を残さないため。

## 結果

- 楽になる: 壊した部署が、変更の中身を覚えているうちに自分で戻す。点検が直すのは、入れた部署が自分の commit でないと言い切った赤（外の値の変化・日付など）が主になる。
- 難しくなる: 結果報告が、CI の時間（走っている run の後ろに並ぶと 30 分ほど）だけ遅れる。その間、部署の作業場が残る。

## 見直す条件

- 0077 の条件（main の CI の赤が週に 2 回より多い。`tests/ci-watch.py` が数える）に当たったら、ゲートに `tests/land-check.py` を戻すかを持ち主に問う。

## 出どころ

- 持ち主の言葉: 上の「決めた人」。タスク 1e23d9。
- Martin Fowler「Continuous Integration」<https://martinfowler.com/articles/continuousIntegration.html>（"Should the integration build fail, then it needs to be fixed right away."・"Usually the best way to fix the build is to revert the faulty commit from the mainline, allowing the rest of the team to continue working."）
- GitHub Actions の concurrency <https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency>
- `gh run watch` <https://cli.github.com/manual/gh_run_watch>・`gh run list` <https://cli.github.com/manual/gh_run_list>
