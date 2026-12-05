# ダッシュボード（--board）のページの見た目と使い心地の設計

頼み ca0132（my_notes の相談から。2026-12-06）。持ち主の言葉「あとは、ボードはもっとモダンなUIになるようにしたい」。目的は、持ち主が毎日開いて、目標と頼みの木・自分の番・問いを、迷わず速く読める画面にすること。

変えるのはページ（`dispatch/templates/board.html`）だけで、ページに渡す JSON（`board.py` の `model`。設計は `2026-12-05-goals-board-design.md` の 5）・台帳・コマンドは変えない。

## 1. 調べた物

公開されている製品の画面の説明と、公開のデザインの指針を読んだ（2026-12-06）。

製品:

- Linear の表示の設定 https://linear.app/docs/display-options — 状態などでまとめ、各行に出すフィールドを選べる。子の課題を親の下に入れ子で出す切り替えがある。
- Linear の親と子の課題 https://linear.app/docs/parent-and-sub-issues — 子の課題は出し入れでき、済んだ子は既定で隠せる。
- Linear の画面の作り直しの記事 https://linear.app/now/how-we-redesigned-the-linear-ui — 見た目の雑音を減らし、1 画面に入る量を増やした。字と色の無い印のコントラストを上げ、明るさの揃った色（LCH）で配色を作った。細かい情報は横のパネルに出す。
- GitHub の子の課題 https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/adding-sub-issues — 子の課題を入れ子にし、Projects では親の行に子の進みを出す。
- GitHub Projects の表の表示 https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-table-layout — まとめの中へ行を引っぱって移すと、そのフィールドの値が書き換わる（書き込みの操作）。
- Notion の子の項目 https://www.notion.com/help/tasks-and-dependencies — 子の項目を親の行の開け閉じで出すか、平らな並びで出すかを選べる。親だけを出すときは子の数を出す。
- Notion の表示・絞り込み・並べ替え https://www.notion.com/help/views-filters-and-sorts — フィールドの値でまとめ、まとめを隠せる。

デザインの指針:

- GitHub Primer の TreeView https://primer.style/components/tree-view — 木は既定で字下げし、意味を持つ印には字のラベルを付ける。
- GitHub Primer の StateLabel https://primer.style/components/state-label — 状態は、印と字を組で出す。
- GitHub Primer の Dialog https://primer.style/product/components/dialog/ — 右から出る横のシート。開いたらフォーカスを中へ移し、閉じたら元へ戻す。
- Atlassian の Lozenge https://atlassian.design/components/lozenge/usage — 状態の札は短い字で、全部を大文字にしない。意味の色は状態と危うさにだけ使い、色だけに頼らない。
- Carbon の Tree view https://carbondesignsystem.com/components/tree-view/usage/ — 木は 2 段以上のときだけ使う。行の高さは 32px（狭いときは 24px）。子を持つ行に向きの印を付ける。長い題は切って、全文を tooltip に出す。
- Carbon の Data table https://carbondesignsystem.com/components/data-table/style/ — 行の高さは 24・32・40・48・64px の段。
- WAI-ARIA APG の Tree View https://www.w3.org/WAI/ARIA/apg/patterns/treeview/ — role の tree・treeitem・group と、矢印キーでの移り方。
- WCAG 2.2 の 1.4.1 色の使い方 https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html — 色だけで意味を伝えない。字・印・形を添える。
- WCAG 2.2 の 1.4.3 コントラスト https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html — ふつうの字は 4.5:1 以上。

## 2. 採った型

1. **状態の札は、形の印と字の組**（Primer の StateLabel・Atlassian の Lozenge・WCAG 1.4.1）。作業中は半分塗った丸、入力待ちは塗った丸、済はチェック、取り消しは ✕、失敗は三角。色の違いが見えなくても形で分かる。札は淡い地の色に濃い字で、短い字のまま。
2. **1 行の形を揃える**（Linear・Carbon の行の高さ）。頼みの行は「札 ｜ 題 ｜ 右の列（進み・会社・番号・何分前）」の 3 列にする。行の高さは 32px を最小にする。題は 2 行で切り、全文は tooltip に出す（Carbon）。前のページは字を横に流して折り返していたので、行ごとに会社や番号の位置がばらばらだった。
3. **木は字下げと縦の線と回る印**（Primer の TreeView・Carbon）。子のある行の左に ▶ を置き、開くと 90 度回る。子の無い行も同じ幅を空けて、同じ深さの題の始まりを揃える（頼み 674632 の直しを引き継ぐ）。
4. **親の行に子の進み**（GitHub の子の課題・Notion の子の数）。子のある頼みの行と、目標の行の右に、下の頼みのうち済か取り消しになった数を「1/3」と細い棒で出す。ページに来た JSON から数え、射影は変えない。
5. **セクションはカードと件数の札**（Linear・Notion のまとめ）。見出しの横に件数を出す。「あなたの番」は紫の縁と地で目立たせる。上の帯にセクションへ飛ぶ札（件数つき）を並べ、「あなたの番」に物が在るときはその札を紫にする。畳んだセクションへ飛ぶときは開いてから送る。
6. **問いは、畳んだまま中身の頭を出す**（Linear の 1 行に入る量を増やす方針）。行の下の畳みの見出しに、件数（「選んでほしい 1」）と最初の問いの頭を 1 行で出す。開くと全部の問いを紫の縁の箱に出す。開かなくても、何を問われているかが分かる。
7. **本文は右から出るパネル**（Linear の横のパネル・Primer の Dialog の右のシート）。開くとフォーカスを「閉じる」に移し、閉じると押した番号のボタンへ戻す。下のページは暗くし、押すと閉じる（Esc でも閉じる）。
8. **雑音を減らす**（Linear の作り直し）。番号のコピーのボタンは小さな印にし、行に乗ったときだけ出す（触る画面と狭い画面では常に出す）。目標の状態の札は線だけの控えめな物にし、勢い（危うい・遅れ）と期限の色を目立たせる。
9. **明るい配色と暗い配色**（Linear の明るさの揃った色・WCAG 1.4.3）。OS の設定（`prefers-color-scheme`）に従う。字の色は地に対して 4.5:1 以上を目安にした。
10. **狭い画面**。幅 720px 以下では、右の列を題の下に回し、上の帯の札を横に流せる 1 列にし、字下げを 14px に詰める。本文のパネルは画面の幅いっぱいにする。

## 3. 採らなかった型

- **カンバンの列・引っぱって移す・行の中で書き換える・まとめて選ぶ**（GitHub Projects の表で引っぱると値が書き換わる）。ページは読むだけ（設計 2026-12-05 の 6）なので、書き込みの操作は置かない。
- **書き込むコマンドの一覧（コマンドパレット）**。同じ訳。
- **WAI-ARIA の tree の role と矢印キーでの移り方**。role を付けるなら、APG の決めた矢印キー・Home・End の動きを全部作らないと、読み上げの利用者に「木」と伝えて動かない物になる。今は HTML の `details` と `summary` で開け閉じしていて、Tab で移って Enter か Space で開け閉じできる。全部の行を 1 つの木にして矢印キーで動かすのは、使ってみて要るとなってから足す。
- **題を 1 行で切る**（Linear の既定）。頼みの題は長い日本語の文が多く、1 行では中身が読めないので、2 行まで出す。
- **済んだ子を既定で隠す**（Linear の既定）。木の中の済んだ頼みは、目標のどこまで進んだかを読む手がかりなので、出したままにする（数は右の進みにも出る）。
- **外のフォント・アイコンの集まり・CSS のライブラリ**。ページは 1 枚で完結させる（VS Code の Remote-SSH のポートの転送で開くため）。印は CSS の形（`clip-path` と `conic-gradient`）で描いた。

## 4. 残した働き

目標と頼みの木・5 つのセクション（「あなたの番」・目標・AI が追っている物・単発の頼み・済）と並び・状態の札・問いの畳み・番号を押して開く本文と結果の報告・番号のコピー・「さらに表示」・自動更新（`/events` の SSE と、1 分ごとの描き直し）・開け閉じとスクロールの位置を描き直しで保つこと・入力待ちと済の知らせ（ブラウザーの通知か、ページの帯）は、前のページと同じに動く。JavaScript の描き方の関数の分け方も保った。

右上の印は、自動更新がつながっている間は緑の点、切れている間はだいだいの点にし、切れていれば「最終更新」の後ろに「切れた（つなぎ直している）」を出し続ける（前のページは 1 分ごとの描き直しで「切れた」の字が消えた）。

## 5. 確かめ方

試しのデータ（`board.model` に通した物）を、ページの試しのサーバーから headless の Chromium で開いて撮った。データには、子のある頼みと無い頼み・3 段の頼みの木・2 段の目標・達成した子の目標・3 行に渡る長い題・「あなたの番」に 11 件・単発の頼み 25 件（「さらに表示」が出る）・済 17 件・問いが 2 つの頼み・返事待ちの訳を入れ、幅 1280px と 390px、明るい配色と暗い配色、全部の畳みを開いた形、本文のパネルを開いた形を見た。

ページの試験（`dispatch/tests/test_board.py` の `PageFile`・`Page`・`PageNotices`）が見ている所（状態ごとに別の札・期限の色の class・セクションの順と件数・字のエスケープ・番号を押して本文を開く・知らせ）は変えていない。試験は main に入った後の CI で回る（docs/adr/0077-tests-run-only-in-ci.md）。
