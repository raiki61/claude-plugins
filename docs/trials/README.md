# まっさらな環境での試し

持ち主以外の人が、説明書（README など）だけを頼りにプラグインを入れて使えるかを、まっさらな環境で試した記録と、試しに使う Windows の VM の手引き。試しでは直さない。詰まった所を記録し、直しはそのプラグインを受け持つ部署に頼んだ。

## 試しの記録

1 本が 1 回の試し。各回は前の回の詰まりの直しを確かめ、新しく見つけた物を次の回へ渡す鎖になっている。今の基準は 10 回目（3 つの OS で詰まり 0）。

- 試したのは、主に works-dispatch（Claude Code の会話を「部署」として立てて仕事を頼むプラグイン）。版は works-dispatch と tiers（要るツールの点検。works-dispatch の依存として入る）の物。Claude Code はどの回も 2.1.301。
- Linux は Colima の Docker の Debian 13（`debian:trixie-slim`）、Windows は下の手引きの VM（Windows 11 ARM64）。
- 日付: 1〜5 回目は 2026-10-16、6〜10 回目は 2026-10-17 に回した。ファイルの名前の日付は全部 2026-10-16 にそろえてある。名前は CHANGELOG や試験の docstring から指されているので変えない。

### 言葉

記録の言葉は works-dispatch の物。各記録の頭にも書いてある。

- 部署: 1 本の git のブランチの作業場（git worktree）と Claude Code の会話の組。部署ごとに役を 1 つ持ち、役は「担当」と「作業」の 2 つ。担当の部署は、決まった受け持ち（そのプラグインなど、部署が預かる範囲）のタスクを、常設のまま続けて受ける。作業の部署は、タスクごとに立って、済んだら片付ける。
- 窓口: 人と話し、部署に頼む Claude Code の会話。
- 結果報告: 部署が、決まった見出しの要約を窓口へ返すこと。各記録の中では前の語の「納品」で書いてある（語の対応は works-dispatch/docs/glossary.md）。
- 部署の窓: 部署の会話を出した herdr（端末の画面を分けて並べるツール）のペイン。attach は、裏で動く会話をその窓につなぐ Claude Code のコマンド。
- 道: 説明書どおりの一続きの使い方。入れる → 点検 → 会社の形（部署の役とメインブランチへの入れ方を書く設定）を作る → 窓口を名付ける → 担当を立てて頼む → メインブランチに入れる → 結果報告 → 作業を頼んで片付ける → 部署の名前を付け替える、まで。
- 落ちた部署の戻し方: PC や VM の再起動などで部署の会話が途中で止まった（落ちた）とき、その会話を部署の窓につなぎ直して（attach）続きから動かし、結果報告まで進める手順。「戻す」も、この意味で使う。
- 「人だけなら止まる」: 説明書と画面の言葉のとおりに手を打つだけでは先へ進まない詰まり。
- 「1 回目の 10」: 1 回目の記録の 10 番目の項。
- `--ask`・`--land` などは works-dispatch のコマンド（dispatch.py）のオプション。

### 各回

並びは回の順。

- [1 回目](2026-10-16-clean-env.md) — macOS、works-dispatch 0.9 のころ。README だけで入れて部署を 1 つ立てた。14 件、うち人だけなら止まるのは 3 件（Python 3.11 以上が要ると書いていない・手元の bare リポジトリでは部署が立たない・ルートの README に入れ方が無い）。今: 人だけなら止まる 3 件は後の版で直り、2〜4 回目で確かめた。ほかの詰まりも、下の「まだ閉じていない物」の 2 つを除いて、2〜6 回目で直ったのを確かめた。
- [2 回目](2026-10-16-clean-env-2.md) — macOS と Linux。会社の形を作る所から一から通した。人だけなら止まるのは 4 件（手元の bare リポジトリを origin にすると部署が立たない・納品の要約が URL を求める・gh 未ログインだと設定の下書きが壊れる・gh の鍵を環境変数で渡す人は部署が立たない）。ほかに、担当が別の部署の入れた変更を消した。今: これらは works-dispatch 0.18.0・0.19.0、tiers 0.4.2 で直り、3・4 回目で確かめた。
- [3 回目](2026-10-16-clean-env-3.md) — macOS・Linux・Windows（Windows は担当を立てるまで）、works-dispatch 0.19.0・tiers 0.4.2。新しく 7 件。人だけなら止まるのは、Windows で `python3` が Microsoft Store へ誘う代わりの物に当たる件。今: works-dispatch 0.19.1・tiers 0.4.3 で直り、4 回目で確かめた。
- [4 回目](2026-10-16-clean-env-4.md) — Windows で道を最後まで通し、macOS と Linux は 3 回目の直しの確かめ。Windows は works-dispatch 0.19.1、途中で 0.19.2 が出たので後から入れた macOS と Linux は 0.19.2。tiers 0.4.3。新しく 7 件。止まる所は、Windows で部署の窓に会話がつながらない（`launch_failed`）件と、macOS で担当がメインブランチに入れるコマンドを Claude Code の自動の権限の判定が止めた件など。今: works-dispatch 0.19.3 で直り、5 回目で確かめた。
- [5 回目](2026-10-16-clean-env-5.md) — 3 つの OS、works-dispatch 0.19.3・tiers 0.4.3。道の上の詰まりが初めて 0。道の外で 5 件。主な物は、VM の再起動で会話が落ちた担当の戻し方がどこにも書いていない件。今: works-dispatch 0.19.4・tiers 0.4.4 で直し、6 回目で確かめた。会話が落ちた部署の戻し方だけは 6 回目で働かず、7〜10 回目へ続く。
- [6 回目](2026-10-16-clean-env-6.md) — 3 つの OS、works-dispatch 0.19.4・tiers 0.4.4。道は詰まり 0 のまま。会話が落ちた部署の戻し方が 3 つの OS で働かず、人だけなら止まる。今: works-dispatch 0.19.5 で直し、7 回目で確かめた。
- [7 回目](2026-10-16-clean-env-7.md) — 3 つの OS、works-dispatch 0.19.5。戻し方に絞った。納品を済ませた後に担当の会話を落とした形（形 A）は通った。未納品の頼みを持ったまま落とした形（形 B）は、Windows（納品を促す 1 行が入力フィールドに残る）と Linux（戻さずに止まる）で止まった。今: works-dispatch 0.19.6 で直し、8 回目で確かめた。
- [8 回目](2026-10-16-clean-env-8.md) — 3 つの OS、works-dispatch 0.19.6。形 B は macOS と Windows で通った。Linux は、ペインを閉じてから止めた部署を戻せなかった。SKILL.md の「Ctrl-C で attach を終わらせる」も効かなかった。今: works-dispatch 0.19.7 で直し、9 回目で確かめた。
- [9 回目](2026-10-16-clean-env-9.md) — 3 つの OS、works-dispatch 0.19.7。ペインを閉じて止めた部署と、Ctrl+Z で attach を抜ける手。Windows で、戻した会話へ納品を促す 1 行が届かず、人だけなら止まる。macOS で、止めた会話が約 1 分後に自分で起き直った。今: Windows の促しは works-dispatch 0.19.8 で直り、10 回目で確かめた。起き直りは下の「まだ閉じていない物」。
- [10 回目](2026-10-16-clean-env-10.md) — 3 つの OS、works-dispatch 0.19.8・tiers 0.4.4。道を通し、形 B を OS ごとに別の止め方（macOS はペインを閉じる・Linux は Ctrl+Z・Windows は VM の再起動）で通した。詰まり 0。今の基準。

### まだ閉じていない物

10 回目の後も、次の 4 つは試しで確かめていない。どれも今壊れていると分かっている物ではない。

- 8 回目: 会話の一覧（`claude agents`）で会話が `stopped` なのに、前の attach が「Waking session …」の画面のまま窓に残る形からの戻し方（0.19.6 で足した）。3 つの OS のどれでも、この形を作れなかった。
- 9 回目: macOS で止めた会話が自分で起き直る件。10 回目は止めてから次の頼みまでが約 4〜10 秒と短く、起き直らないとは言い切れない。
- 1 回目の 10: Claude Code がフォルダを信頼済みかの判定で、macOS の `/tmp` と、その記号のリンクの先の `/private/tmp` の字が違う件。部署の作業場に信頼の印を書く側は 0.19.4 で直り、6 回目で確かめた。窓口のいるリポジトリを `/tmp` の字で渡したときに「信頼していない」と誤って言うか（判定する側。0.19.3 で、記号のリンクを解いて比べる形になった）は、2 回目以降の試しで確かめていない。
- 1 回目の 4: 設定に PR を開く使い方（`[[repos]]`）が在るときの点検（`--check`）の言葉。2 回目以降確かめていない。

## OS をまたぐ書き方の直しの確かめ

- [2026-10-26-cross-os.md](2026-10-26-cross-os.md) — macOS でしか動かない書き方の直し 4 件が main に入った後の版を試した。4 件は、このリポジトリの書き方の決まりを受け持つ「標準」の部署（部署は works-dispatch が立てる、受け持ちを持った Claude Code の会話）が、OS ごとのずれを見つけて各プラグインを受け持つ部署に頼んだ直しで、tiers と works-dispatch、gates、graphloops と convergence-loops、attention の、Python の選び方などを直した。Linux（Mac の上で Docker を動かす Colima の、Debian 13 のコンテナ）と Windows（下の手引きの VM）に、このリポジトリのプラグイン gates・graphloops・convergence-loops・tiers・works-dispatch・attention を入れた。Claude Code は 2.1.310。フック（Claude Code が会話の決まった場面で起動するプラグインのスクリプト）は、フックを持つ gates・graphloops・tiers・works-dispatch の試した物が全部起きた。Windows の `python3` が Microsoft Store へ誘う代わりの物でも、本物の Python を選んで動いた。新しい詰まりは 3 件で、そのプラグインや文書を受け持つ部署（説明書・見直し・点検）に直しを頼んだ。
  - ターミナルで `claude plugin install` を打つだけで入れる（対話の Claude Code の中の `/plugin` を使わない）と、依存の pr-review-toolkit が入らず、convergence-loops と graphloops が読み込まれない。頼んだ先は説明書（ルートの README）と見直し（convergence-loops の README）。
  - Claude Code のログインの鍵を環境変数 `CLAUDE_CODE_OAUTH_TOKEN` だけで渡している人は、Linux と Windows で gates の初見読みが動かない。初見読みは、外へ出す文や書いた文書を文脈を持たない別の claude に読ませる gates の仕組みで、その別の claude が起動しない。頼んだ先は点検（gates の受け持ち）。
  - gates の知らせの文が、Windows で動かない素の `python3` を打たせる。頼んだ先は点検。
- [2026-10-26-works-python-entry.md](2026-10-26-works-python-entry.md) — works 0.7.4 で、works の殻とスキルの本文が Python を入口 `works/dev/run-python.sh`（3.11 以上を選ぶ）で起動する形になった後を、macOS で試した。PATH の `python3` が macOS 付属の 3.9 だけのとき、前の版 0.7.3 の `archon.sh` は TypeError で落ちたが、0.7.4 は「python 3.11 以上が見つからない」の 1 行で止まった。3.11 以上を PATH に足すと、それが選ばれて先へ進んだ。新しい詰まりは 1 件。3.11 以上が版の付いた名前（`python3.14` など）でだけ PATH に在ると選べない件で、止まるときの 1 行から PATH の直し方が分かるので、利用者が画面の言葉だけで先へ進める。標準の部署に問いを回し、標準の部署は決まり 1 に版の付いた名前を足して、各プラグインの入口の足しを担当に頼んだ。
- [2026-10-26-python-versioned-names.md](2026-10-26-python-versioned-names.md) — graphloops 0.45.2 と convergence-loops 0.52.3 で、Python の入口（`run-python.sh`）が `python3`・`python` の後に版の付いた名前（`python3.20`〜`python3.12`）も試し、`py -3` を最後に試す形になった後を、Linux（Colima の Docker の Debian 13）と Windows（下の手引きの VM）に入れて試した。ふつうに入れた Python と、uv で入れた `python3.13` だけが PATH に在る形の 2 つで、どちらの OS でも入口は 3.12 以上を選んだ。graphloops の読んだ記録のフック（Read の後に起きる PostToolUse）と `/graphloops:intake` のコマンドが動いた。直す前の版の入口は、Linux の `python3.13` だけの形と、Windows で `py`（Windows の Python のランチャー）も PATH から外した形で、「見つからない」の 1 行で止まった。convergence-loops の入口も同じ物を選んだ。新しい詰まりは 0 件で、どの部署にも直しを頼んでいない。読み手に求める物は無い。
- [2026-10-27-gates-reader-login.md](2026-10-27-gates-reader-login.md) — 上の 2026-10-26-cross-os.md の新しい詰まり 3 件のうち、2 件目（鍵を環境変数 `CLAUDE_CODE_OAUTH_TOKEN` だけで渡すと、gates の初見読みの読み手が起動しない件）と 3 件目（gates の知らせが、Windows で動かない素の `python3` を打たせる件）を、gates の受け持ちの点検の部署が gates 0.44.1 で直した。その後の版（gates 0.44.2）を、Linux（Colima の Docker の Debian 13）と Windows（下の手引きの VM）に入れて試した。Claude Code は 2.1.311。どちらの OS でも、鍵を環境変数でだけ渡して読み手が起動しないとき、`claude auth login` へ導く 1 行が出た。読み直しのコマンドは、読み手が文書を読めなかったときに gates の知らせが「手で読ませるなら」と打たせるコマンドで、直す前は素の `python3 <パス> read` だった。今は `bash <gates のフォルダ>/hooks/run-python.sh <gates のフォルダ>/hooks/coldread-gate.py read <パス>` の形になり、Windows の Git Bash でも Python が動いた。convergence-loops の README の、シェルから入れる手順と入れて失敗した後の直し方（前の記録の 1 件目、依存の pr-review-toolkit が入らない件の直し）も、`claude plugin` のコマンドで通った。新しい詰まりは 0 件。読み手に求める物は無い。

## モデルを替えたときの確かめ

- [2026-10-17-sonnet-replay.md](2026-10-17-sonnet-replay.md) — 試しの担当を Sonnet にした後、2 回目の試しをその時点の版のまま Sonnet でやり直した。前の記録の詰まり 11 件のうち、同じ条件に当たった 10 件で、見つけたのは 7 件、2 つの形のうち 1 つだけ書いたのが 1 件、画面に出たのに書かなかったのが 2 件。残る 1 件は、試しの中の担当の振る舞いで起きる物で、再演では起きなかった。前の記録が「人だけなら止まる」と印を付けた 4 件は全部見つけた。

## 試しのツール（手引き）

- [windows-vm.md](windows-vm.md) — Mac の上に Windows 11 ARM64 の VM を画面の操作なしで作り、ssh で入って試す手順。3〜10 回目の Windows の試しはこれで回した。
- [windows-vm/](windows-vm/) — 上の手引きが使う台本。VM を作る・起動する・止める・入るの `vm.sh`、無人の入れ方の `autounattend.xml`、入れた後の支度の `setup.ps1` と `tools.ps1`、ISO の URL を引く `get-iso-url.py`。
