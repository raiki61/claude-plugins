# ダッシュボード（--board）のページの見た目・画面の構成・画面の言葉の設計

頼み ca0132（2026-12-06。持ち主の相談を受けた my_notes の部署から、works-dispatch の受け持ちへ来た頼み。受付番号の末尾 6 文字で呼ぶ）。持ち主の言葉は 3 つ:

- 「あとは、ボードはもっとモダンなUIになるようにしたい」
- 「頼みが済みになったって変だよね」「それもそうだけど、日本語として。BIとして」（足しの頼み 4fd172）
- 「目標、単発の頼みと、AIが追っているものと、あなたの番は抽象化すると属性が違うと思う。もうちょいわかりやすい画面構成や表現方法はないか」（足しの頼み fd78e0）

目的は、持ち主が毎日開いて、自分の手が要る物・目標ごとの進み・済んだ物を、迷わず速く読める画面にすること。

変えるのはページ（`dispatch/templates/board.html`）と、その試験（`dispatch/tests/test_board.py` の `Page`）だけ。ページに渡す JSON（`board.py` の `model`。設計は `2026-12-05-goals-board-design.md` の 5）・台帳・コマンドは変えない。JSON のキー（`turn`・`goals`・`tracking`・`single`・`done`）は前の名前のままで、ページがそれを新しい表示に並べ替える。

## 1. 調べた物

公開されている製品の画面の説明と、公開のデザインの指針を読んだ（2026-12-06）。

画面の構成:

- Linear の Inbox https://linear.app/docs/inbox — 注意が要る仕事の知らせを集める受け皿。プロジェクトの一覧とは別の画面。
- Linear の My issues https://linear.app/docs/my-issues — 自分に割り当てた物などをタブで分ける。済んだ物は最後のまとまりに置く。
- Linear の表示の設定 https://linear.app/docs/display-options — 状態・担当・プロジェクトなどでまとめ、各行に出すフィールドを選べる。子の課題を親の下に入れ子で出せる。状態で並べると完了と取り消しは最後に回る。
- Linear の親と子の課題 https://linear.app/docs/parent-and-sub-issues — 子の課題は出し入れでき、済んだ子は既定で隠せる。
- Linear の画面の作り直しの記事 https://linear.app/now/how-we-redesigned-the-linear-ui — 見た目の雑音を減らし、1 画面に入る量を増やした。明るさの揃った色（LCH）で配色を作った。細かい情報は横のパネルに出す。
- Asana のマイタスク https://asana.com/ja/resources/asana-tips-my-tasks — 「マイタスク」（自分に割り当てた物）と「受信トレイ」（知らせ）を別の画面にし、組み合わせて使うよう勧めている。
- GitHub Projects の絞り込み https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/filtering-projects — 担当（`assignee:@me`・`no:assignee`）と状態（`-status:done`）は絞り込みで扱う。
- GitHub Projects のボードの表示 https://docs.github.com/ja/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-board-layout — 「Group by」でフィールドの値ごとのまとまりに分ける。
- GitHub Projects の表の表示 https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-table-layout — まとまりの中へ行を引っぱって移すと、そのフィールドの値が書き換わる（書き込みの操作）。
- GitHub のサブ課題 https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/adding-sub-issues — 子の課題を入れ子にし、Projects では親の行に子の進みを出す。
- Notion の子の項目 https://www.notion.com/help/tasks-and-dependencies — 子の項目を親の行の開け閉じで出すか、平らな並びで出すかを選べる。親だけを出すときは子の数を出す。
- Notion の表示・絞り込み・並べ替え https://www.notion.com/help/views-filters-and-sorts — フィールドの値でまとめ、まとまりを隠せる。

画面の言葉（日本語の画面）:

- Jira の状態と解決状況 https://support.atlassian.com/ja/jira-cloud-administration/docs/what-are-issue-statuses-priorities-and-resolutions — 状態は「進行中」「完了」など。
- Notion のステータス https://www.notion.com/ja/help/guides/status-property-gives-clarity-on-tasks — 3 つの区分は「未着手」「進行中」「完了」。下に「保留」「承認待ち」「待機中」の例。
- Backlog の課題の流れの手引き https://backlog.com/app/themes/backlog-child/assets/downloads/document/backlog-task-flow-guide-web.pdf — 「未対応」「処理中」「処理済み」「完了」。作業の単位は「課題」。
- Asana のマイタスク（上の URL）— 作業の単位は「タスク」と「サブタスク」。
- GitHub のサブ課題（日本語）https://docs.github.com/ja/issues/tracking-your-work-with-issues/using-issues/browsing-sub-issues — 「課題」「サブ課題」。

デザインの指針:

- GitHub Primer の TreeView https://primer.style/components/tree-view — 木は既定で字下げし、意味を持つ印には字のラベルを付ける。
- GitHub Primer の StateLabel https://primer.style/components/state-label — 状態は、印と字を組で出す。
- GitHub Primer の Dialog https://primer.style/product/components/dialog/ — 右から出る横のシート。開いたらフォーカスを中へ移し、閉じたら元へ戻す。
- Atlassian の Lozenge https://atlassian.design/components/lozenge/usage — 状態の札は短い字で、全部を大文字にしない。意味の色は状態と危うさにだけ使い、色だけに頼らない。
- Carbon の Tree view https://carbondesignsystem.com/components/tree-view/usage/ — 木は 2 段以上のときだけ使う。行の高さは 32px（狭いときは 24px）。子を持つ行に向きの印を付ける。長い題は切って、全文を tooltip に出す。
- Carbon の Data table https://carbondesignsystem.com/components/data-table/style/ — 行の高さは 24・32・40・48・64px の段。
- WAI-ARIA APG の Tree View https://www.w3.org/WAI/ARIA/apg/patterns/treeview/ と Tabs https://www.w3.org/WAI/ARIA/apg/patterns/tabs/ — role を付けるなら矢印キーでの移り方まで作る。
- WCAG 2.2 の 1.4.1 色の使い方 https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html — 色だけで意味を伝えない。字・印・形を添える。
- WCAG 2.2 の 1.4.3 コントラスト https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html — ふつうの字は 4.5:1 以上。

## 2. 画面の構成: 軸ごとに表し方を分ける

前のページは 5 つのセクション（「あなたの番」・目標・「AI が追っている物」・単発の頼み・済）を縦に並べていた。この 5 つは違う軸を同じ並びに置いていた。

- 「あなたの番」は、誰が手を打つか（あなたの手が要る物だけに絞った物）。
- 目標と単発の頼みは、どのまとまりに属すか。
- 「AI が追っている物」は、目標の持ち主が誰か（目標の属性）。
- 済は、状態。

調べた製品は、この軸を別々に表していた。自分の手が要る物は、プロジェクトの一覧と別の画面（Linear の Inbox・Asana の受信トレイ）。プロジェクトはまとまりの軸（Linear・GitHub Projects の Group by）。担当は札か絞り込み（GitHub の `assignee:`）。状態は札と絞り込みで、済んだ物は最後か別の所（Linear の My issues・GitHub の `-status:done`）。これに倣って、次の形にした。

1. **上の帯で 3 つの表示を切り替える**: 「要対応」（件数つき）・「すべて」・「完了」（件数つき）。要対応は、あなたの手が要る物だけを集めた受信箱で、中は「期限が近い目標」「目標にするか」「回答待ちのタスク」のカードに分ける。要対応に物が在るときは、件数を紫の丸で目立たせる。選んだ表示はブラウザーに覚え、覚えた物が無ければ、要対応に物が在るときは「要対応」、無いときは「すべて」を最初に出す。
2. **「すべて」は目標ごとのまとまり 1 本**: 一番上の目標 1 つを 1 枚のカードにし、目標の行を見出しに、その下に子の目標とタスクの木を出す。あなたの目標を先に開いた形で、AI の目標を後に畳んだ形で、同じ並びに置く。最後に「目標なし」のカード（どの目標にも入っていない、終わっていないタスク）を置く。
3. **目標の持ち主は札と絞り込み**: AI の目標の行に「AI」の札を付ける。「すべて」の表示のときだけ、上の帯に「持ち主: あなたと AI ｜ あなた ｜ AI」の切り替えを出し、目標のカードを絞り込む（「目標なし」はいつも出す）。選んだ絞り込みも覚える。
4. **状態は札と表示**: タスクの状態は行の札で出す。回答待ちは「要対応」、完了・中止は「完了」の表示が、状態での絞り込みを兼ねる。

## 3. 画面の言葉

前のページは、works-dispatch の中の言葉（頼み・済・入力待ち・取り消し・あなたの番・単発の頼み・AI が追っている物）を少し和らげただけだった。持ち主は「日本語として」「BI として」変だと言った。1 の日本語の画面の語に揃えた。

- 頼み → **タスク**、頼みの下の頼み → **サブタスク**（Asana）。Jira の「作業項目」、Backlog・GitHub の「課題」もあるが、個人の TODO の画面には「タスク」が一番短く通じる。
- 作業中 → **進行中**（Jira・Notion）。
- 入力待ち → **回答待ち**。調べた製品の標準の状態には、相手の答えを待つ語が無い（Notion の「承認待ち」「待機中」、Backlog の「処理済み」は意味が違う）。この状態は、AI があなたの選択・確認の答えを待っている物なので「回答待ち」にした。
- 済 → **完了**（Jira・Notion・Backlog のどれも「完了」）。
- 取り消し → **中止**。Jira の解決状況の「不実行」は堅い。目標の「取りやめ」も「中止」に揃えた。
- 失敗 → **失敗**（そのまま。標準の語は見つからなかった）。
- あなたの番 → **要対応**。単発の頼み → **目標なし**（GitHub の `no:` の考え方。まとまりの名前として）。AI が追っている物 → **AI の目標**（「AI」の札）。
- 目標の勢い: 危うい → **要注意**、遅れ → **遅延**（順調はそのまま）。目標の状態の「進行中」は既定なので札を出さない。
- 問い: 選んでほしい → **選択の依頼**、確認してほしい → **確認の依頼**。返事待ちの訳 → **待っている理由**。
- 知らせ・空の並び・失敗の文は「です・ます」で書く（「完了しました」「ありません」「読み込めませんでした」）。

中の言葉と画面の言葉の対応表は `docs/board.md` の「画面の言葉」。

## 4. 見た目の型

1. **状態の札は、形の印と字の組**（Primer の StateLabel・Atlassian の Lozenge・WCAG 1.4.1）。進行中は半分塗った丸、回答待ちは塗った丸、完了はチェック、中止は ✕、失敗は三角。色の違いが見えなくても形で分かる。札は淡い地の色に濃い字で、短い字のまま。
2. **1 行の形を揃える**（Linear・Carbon の行の高さ）。タスクの行は「札 ｜ タイトル ｜ 右の列（進み・会社・番号・何分前）」の 3 列にする。行の高さは 32px を最小にする。タイトルは 2 行で切り、全文は tooltip に出す（Carbon）。前のページは字を横に流して折り返していたので、行ごとに会社や番号の位置がばらばらだった。
3. **木は字下げと縦の線と回る印**（Primer の TreeView・Carbon）。子のある行の左に ▶ を置き、開くと 90 度回る。子の無い行も同じ幅を空けて、同じ深さのタイトルの始まりを揃える（頼み 674632 の直しを引き継ぐ）。
4. **親の行に子の進み**（GitHub のサブ課題・Notion の子の数）。子のあるタスクの行と、目標の行の右に、下のタスクのうち完了か中止になった数を「1/3」と細い棒で出す。ページに来た JSON から数え、射影は変えない。
5. **まとまりはカードと件数**（Linear・Notion のまとまり）。カードの見出しの横に件数を出す。「回答待ちのタスク」のカードは紫の縁と地で目立たせる。
6. **問いは、畳んだまま中身の頭を出す**（Linear の 1 行に入る量を増やす方針）。行の下の畳みの見出しに、件数（「選択の依頼 1」）と最初の質問の頭を 1 行で出す。開くと全部の質問を紫の縁の箱に出す。開かなくても、何を問われているかが分かる。
7. **本文は右から出るパネル**（Linear の横のパネル・Primer の Dialog の右のシート）。開くとフォーカスを「閉じる」に移し、開いている間は Tab でパネルの外へ出さない。閉じると押した番号のボタンへ戻す（開いている間に描き直して元のボタンが消えていれば、同じ番号の見えているボタンへ戻す）。下のページは暗くし、押すと閉じる（Esc でも閉じる）。
8. **雑音を減らす**（Linear の作り直し）。番号のコピーのボタンは小さな印にし、行に乗ったときだけ出す（触る画面と狭い画面では常に出す）。目標の状態の札は線だけの控えめな物にし、進行中は出さない。勢い（要注意・遅延）と期限の色を目立たせる。
9. **明るい配色と暗い配色**（Linear の明るさの揃った色・WCAG 1.4.3）。OS の設定（`prefers-color-scheme`）に従う。字の色は地に対して 4.5:1 以上を目安にした。
10. **狭い画面**。幅 720px 以下では、右の列をタイトルの下に回し、表示の切り替えを横に流せる 1 列にし、字下げを 14px に詰める。本文のパネルは画面の幅いっぱいにする。
11. **接続の印は読み上げで毎分知らせない**。右上の「最終更新」は 1 分ごとに描き直すので、読み上げの対象から外し（`aria-live="off"`）、接続が切れた・戻ったときだけ、見えない知らせの枠（`role="status"`）で知らせる。

## 5. 採らなかった型

- **カンバンの列・引っぱって移す・行の中で書き換える・まとめて選ぶ**（GitHub Projects の表で引っぱると値が書き換わる）。ページは読むだけ（設計 2026-12-05 の 6）なので、書き込みの操作は置かない。
- **書き込むコマンドの一覧（コマンドパレット）**。同じ訳。
- **状態での自由な絞り込み**（GitHub の `status:`）。目標の木の中で状態で行を隠すと、親だけ・子だけが残って木が読めなくなる。手が要る回答待ちは「要対応」、済んだ物は「完了」の表示で足りる。
- **WAI-ARIA の tree・tablist の role と矢印キーでの移り方**。role を付けるなら、APG の決めた矢印キー・Home・End の動きを全部作らないと、読み上げの利用者に「木」「タブ」と伝えて動かない物になる。今は木を HTML の `details` と `summary` で、表示の切り替えを押した状態（`aria-pressed`）を持つボタンで作り、Tab で移って Enter か Space で操作できる。
- **タイトルを 1 行で切る**（Linear の既定）。タスクのタイトルは長い日本語の文が多く、1 行では中身が読めないので、2 行まで出す。
- **済んだ子を既定で隠す**（Linear の既定）。木の中の完了したタスクは、目標のどこまで進んだかを読む手がかりなので、出したままにする（数は右の進みにも出る）。
- **語の「課題」「作業項目」**（Backlog・GitHub・Jira）。3 の訳で「タスク」にした。
- **外のフォント・アイコンの集まり・CSS のライブラリ**。ページは 1 枚で完結させる（VS Code の Remote-SSH のポートの転送で開くため）。印は CSS の形（`clip-path` と `conic-gradient`）で描いた。

## 6. 残した働き

目標とタスクの木・状態の札・問いの畳み・番号を押して開く本文と結果の報告・番号のコピー・「さらに表示」・自動更新（`/events` の SSE と、1 分ごとの描き直し）・開け閉じとスクロールの位置を描き直しで保つこと・回答待ちと完了の知らせ（ブラウザーの通知か、ページの帯）は、前のページと同じに動く。前のセクションの中身は、全部どれかの表示に出る（「あなたの番」→「要対応」、目標と「AI が追っている物」→「すべて」の目標のカード、単発の頼み→「すべて」の「目標なし」、済→「完了」）。3 つの表示の中身はいつも全部描いておき、CSS で 1 つだけ出す。

右上の印は、自動更新が接続している間は緑の点、切れている間はだいだいの点にし、切れていれば「最終更新」の後ろに「接続が切れています（再接続中）」を出し続ける（前のページは 1 分ごとの描き直しで「切れた」の字が消えた）。

## 7. 確かめ方

試しのデータ（台帳の行を `board.model` に通した物）を、ページだけを返す試しのサーバーから headless の Chromium で開いて撮り、目で見た。データには、子のあるタスクと無いタスク・3 段のタスクの木・2 段の目標・達成した子の目標・3 行に渡る長いタイトル・「要対応」に 11 件・目標なしのタスク 25 件（「さらに表示」が出る）・完了 17 件・質問が 2 つのタスク・待っている理由・AI の目標を入れた。見た形は、3 つの表示それぞれ・幅 1280px と 390px・明るい配色と暗い配色・持ち主の絞り込み（あなた・AI）・全部の畳みを開いた形・本文のパネルを開いた形。試しのデータと撮った画は作業の一時の場所に置き、リポジトリには残していない。

ページの試験（`dispatch/tests/test_board.py` の `PageFile`・`Page`・`PageNotices`）は、画面の言葉と表示の並びに合わせて直した（見出しの語と件数・表示の順・状態ごとに別の札・期限の色の class・字のエスケープ・番号を押して本文を開く・知らせ）。試験は main に入った後の CI で回る（docs/adr/0077-tests-run-only-in-ci.md）。
