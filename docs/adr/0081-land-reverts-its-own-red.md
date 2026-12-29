# 0081. main に入れたコマンドが CI の決着まで見届け、入れた物が原因の赤なら自分で戻す

部署（works-dispatch が仕事ごとに立てる、Claude Code の会話と作業場）が main に入れるコマンド `--land` に関わる決め。`--land` は push した後に会社の形（`.claude/company.toml`）の `[land]` の `verify`（このリポジトリでは `python3 tests/ci-wait.py`）を回し、main の CI の決着を待つ。赤の原因が今の push だと決まれば、入れた commit を戻す commit を作って、同じ列（main へ入れる順番待ち）とゲート（入れる前の検査）に通して main に入れる。

- 状態: 採用
- 一部の置き換え: [0080](0080-deliver-after-main-ci-green.md) （部署が main に入れた後、CI の緑を見てから結果報告する決め）のうち、決定 2（待ち方。`tests/ci-wait.py` を部署が別に打つ）と、決定 3（赤のとき）の 1 にある「最初の手は自分の commit の git revert」を部署が自分で打つ所（下の決定 1 で原因が今の push と決まり、`--land` が戻した赤に限る）と、決定 4（窓口が代わりに入れたとき）の、窓口がツールで見て直しを頼む所（`--land` が見届け、赤なら入れた部署に頼む）を置き換える。0080 の決定 1（見る run の選び方）と、`--land` が戻さなかった赤の扱い（0080 の決定 3 の残り。部署が読んで決め、自分の commit が原因か言い切れなければ自分で git revert を打つ）はそのまま
- 日付: 2026-12-29
- 決めた人: 持ち主（2026-12-29「いいよ」。「main が赤になったら原因の commit を自動で revert する手を足す」という勧めへの答え）。原因の決め方と、コマンドの分け方は、頼みを受けた部署「仕組み」の推し（覆せる）
- 実装: works-dispatch の `dispatch/landverify.py`、`tests/ci-wait.py` の終わりの値 10

## 文脈

- main の CI が緑から赤に変わった回は、2026-12-05 から 12-29 までの 400 の run に 17 回在り、そのうち 13 回は、前の緑との間の push が 1 つだけだった。この 13 回は、試験が揺れたのでなければ、原因の commit が機械で決まる。2026-12-29 に赤になった run 52470602262 に当てると、落ちた 6 つの試験が回し直しでも落ち、原因は間の push と出た（人が読んだ答えと同じ）。
- それでも戻すのは部署の会話が読んで決めていたので、会話のターンが回るまで main は赤のままで、その間に入れたほかの部署の CI も赤になる。

## 決定

1. **原因の決め方**: 次の条件 A と B が揃ったときだけ、今の push を原因とする。片方でも欠ければ原因を決めず、0080 の決定 3 のまま部署が読んで決める。
   - A: 1 つ前の決着した run が緑で、その後の push が今の 1 つだけ。
   - B: 同じ名前の試験が 2 度落ちる。後の run が在ればその run で、無ければ落ちた job を回し直した回で見る。別の試験が落ちた・試験の名前の無い落ち方をした（準備の段の失敗など）なら、揺れやランナーの都合と見分けられないので決めない。
2. **回し直し**: 条件 A が当たる赤と、GitHub がランナーを割り当てられなかった run は、後の run が無ければ `tests/ci-wait.py` が `gh run rerun --failed` で回し直す（同じ回を頼むのは 1 度）。ランナーを割り当てられなかった回は、落ちた回に数えない。緑になれば緑として終わり、前の回が赤だったと出す（揺れる試験を隠さない）。
3. **戻し方**: `--land` が、入れた commit をまとめて打ち消す commit を 1 つ作り、いつもの列とゲートに通して入れる。戻す commit の検証も赤なら、重ねて戻さずに部署に頼む。戻す commit には、ほかの部署を束（複数の部署をまとめて 1 回で入れる組）に乗せない。束で入れた回は、どの部署の commit が原因か決まらないので戻さず、部署に頼む。途中で切れて `--land` を打ち直した回も、入れる前の先頭が分からないので同じにする。
4. **分け方**: works-dispatch は CI を知らない。`verify` のコマンドを回し、終わりの値 10（入れた物が原因）だけで戻す。原因かどうかを決めるのは、このリポジトリの `tests/ci-wait.py`。

## 比べた案

- **赤ならすぐ戻す**（採らない）: 揺れる試験で落ちた回にも、良い commit を戻す。Chromium の LUCI Bisection も、原因の変更を自動で戻す前に確かめの build を回す（`culprit_verification_enabled` と、戻す側の `create_revert_settings` が分かれている）。
- **既製品を入れる**（採らない）: PyTorch の [autorevert](https://github.com/pytorch/test-infra/tree/main/aws/lambda/pytorch-auto-revert) は ClickHouse に貯めた CI の記録と GitHub App が前提。[revert-commit-action](https://github.com/tofu-apis/revert-commit-action) は、原因を確かめずに workflow から main へ直接 push するので、`--land` の列とゲートを通らない。GitHub の merge queue は組織の持つリポジトリでだけ使える。
- **GitHub Actions の側で戻す**（採らない）: main に書ける権限を workflow に渡すことになり、`--land` の列の外から main が動く。
- **間に push が複数在る赤を、CI で二分する**（採らない）: main の run は同じブランチで 1 本ずつしか回らず（`concurrency`）、1 本に 9〜14 分かかる。17 回のうち 4 回のために、その間の main の CI を止める。

## 結果

- 楽になる: 原因の決まる赤は、会話の判断を待たずに main が緑に戻る。部署は `--land` の終わりの知らせ 1 つで、入ったか・緑か・戻ったかが分かる。
- 難しくなる: 赤の回は、回し直しの分（10 分ほど）だけ決着が遅れる。`--land` が終わるまでの時間が、CI の分だけ延びる（列は push の後に次へ渡すので、ほかの部署は待たない）。戻す commit もゲートを通るので、ゲートが止めれば、部署が直すまで main は赤のまま残る。2026-12-29 に手で戻したときは、文書の検査（初見の読み手）が、前の版に戻った文を読んで 3 回止めた。その日のうちに、文書の検査を直し、main に前に在った版と全文が同じ文書は検査から外すようにした（タスク 2e3b09）。前の版に戻しただけの文書では、もう止まらない。

## 見直す条件

- 自動で戻した commit が、実は原因でなかった回が出たら、決定 1 の条件を足す。

## 出どころ

- 持ち主の言葉: 上の「決めた人」。タスク 6f0a6b。
- LUCI Bisection の Chromium の設定 <https://chromium.googlesource.com/chromium/src/+/bbad3a62162765c67780c4337a2bdcdb5ab8e760/infra/config/generated/luci/luci-bisection.cfg>
- Martin Fowler「Continuous Integration」<https://martinfowler.com/articles/continuousIntegration.html>（"Usually the best way to fix the build is to revert the faulty commit from the mainline"）
- `gh run rerun` <https://cli.github.com/manual/gh_run_rerun>
