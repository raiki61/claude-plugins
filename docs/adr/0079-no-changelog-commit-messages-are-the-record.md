# 0079. 各プラグインの CHANGELOG.md を消し、変更の記録は commit の本文に一本化する

プラグインを直す人と部署に関わる決め。急ぎの対応は要らない。works の外のプラグイン（attention・convergence-loops・gates・rent-or-buy・tiers・works-dispatch）の `CHANGELOG.md` を消した。変更の記録の正本は commit の本文（メッセージ）にする。部署は直すたびに CHANGELOG を書かない。
works だけは `works/CHANGELOG.md` を残す（works は誰の受け持ちでもなく、どの部署も触らないため）。

- 状態: 採用（一部。決定 3＝works の CHANGELOG を残す決めは、works を 2026-12-09 に消したので効かない。ほかの決定は今も効く）
- 置き換え: [0066](0066-release-tags-and-changelog.md) と [0073](0073-land-bumps-and-no-tags.md) の、変更の記録（`CHANGELOG.md`）を書く決まりを引き継いで置き換える。[0078](0078-plugin-version-is-commit-sha.md) の決定 5（「各プラグインの `CHANGELOG.md` は残し、`## [Unreleased]` の下に足し続ける」）も置き換える。0078 が「次の候補」とした案 c（CHANGELOG も消す）を採った
- 日付: 2026-12-06
- 決めた人: my_notes の司令塔のタスク 6f1b3c（CHANGELOG を消し、commit の本文に一本化する頼み）。works の CHANGELOG を残す線引きは、頼みの制約（works の下は触らない）
- 実装: 入った（6 本の `CHANGELOG.md` を消した。`docs/releasing.md` の「作業ブランチで」の決まりを書き換えた。`scripts/terms.py` の検査の対象から CHANGELOG を外す除外を消した。`tests/run.sh` の名前の照合の表から、消した CHANGELOG だけが名指していた名を外した）

## 文脈

- 0078 で版の番号を消し、版は commit の SHA の頭 12 字になった。版の見出しを切る決まりもやめたので、各 CHANGELOG は `## [Unreleased]` の下に足し続けるだけの記録になっていた。
- 部署は直すたびに、同じ中身を commit の本文と CHANGELOG の 2 か所に書いていた。並んで入れた部署の書き足しが `## [Unreleased]` の頭でぶつかり、`--land` がそのぶつかりを機械で解く仕組みまで持っていた。
- CHANGELOG を読む利用者は、持ち主のアカウントだけ。持ち主は変更を main の履歴で見られる。

## 決定

1. works の外の 6 本の `CHANGELOG.md` を消す。変更の記録の正本は commit の本文。利用者に効く違い（足した口・変えた動き・直した不具合）は commit の本文に書く。
2. `docs/releasing.md` の「作業ブランチで」の決まり（CHANGELOG の `## [Unreleased]` に書き足す）を、commit の本文に書く決まりに替える。
3. `works/CHANGELOG.md` は残す（0078 の決定 7 と同じ線。works の決まりは `works/CLAUDE.md` に在り、どの部署も触らない）。
4. works-dispatch の `--land` が `## [Unreleased]` の頭のぶつかりを解く仕組み（`dispatch/nodes/landrebase.py` の `resolve_changelog`）は消さない。works-dispatch はほかの会社（my_notes など）でも使う一般のツールで、CHANGELOG を持つ会社のために残す。説明の文から、このリポジトリに固有の前提だけを外した。
5. 初見読みのゲート（gates の `hooks/coldread_verdict.py`）が CHANGELOG を初見読みの対象から外す決まりも残す。一般のリポジトリの CHANGELOG を対象にする物で、このリポジトリに CHANGELOG が無くなっても害は無い。
6. 語の検査（`scripts/terms.py`）の対象から CHANGELOG を外していた除外は消す（消すファイルを指す決まりを残さない）。
7. `tests/run.sh` の、文書が名指す名の照合（doc-symbols）の外の名の表（`EXTERNAL_NAMES`）から、消した CHANGELOG だけが名指していた名（環境変数と git・GitHub の値の名 6 つ。「GIT_DIR」「GIT_WORK_TREE」「EOF」「DISPATCH_TEST_WORKERS」「LEFT」「NOT_FOUND」）を外す。どこからも名指されない名を表に残すと、照合が赤にするため。ここでも名を `` ` `` で囲まないのは、囲むと照合がこの ADR を名指しと数えるため。「LICENSE」も、main で既にどこからも名指されていなかったので一緒に外した。

## 比べた案

- **CHANGELOG を残す（0078 の決定 5 のまま）**（採らない）: 版の見出しが無いので、版ごとに変更を並べるという CHANGELOG の役目を果たさず、commit の本文と同じ事を 2 か所に書くだけになる。
- **CHANGELOG を commit の本文から機械で作る**（採らない）: 版を出さないので、作った記録を区切る単位が無い。`git log` を読むのと同じになる。
- **works の CHANGELOG も消す**（今回は採らない）: works の下は触らない頼みの制約の外。0078 の決定 7 と同じく別に決める。

## 理由

- Keep a Changelog は、CHANGELOG を「出した版ごとの変更を、新しい順に並べた物」と定義し、`Unreleased` は次の版に入る変更を溜める所としている。版を出さない今は、版の見出しが立たず、この形が当たらない。
- 同じ知識を 1 か所にだけ持つ（DRY）。commit の本文と CHANGELOG に同じ変更を書くと、片方だけを直したときに食い違う。git は commit の本文を、変更の要約と、変えた訳の説明を書く所としている。
- 書く所を 1 つにすると、部署が直すたびに CHANGELOG を書く手間（toil）と、`## [Unreleased]` の頭のぶつかりが消える。

## 結果

- 楽になる: 部署は直すたびに CHANGELOG を書かない。並んで入れた部署の書き足しのぶつかりも、このリポジトリでは起きない。
- 難しくなる: 利用者の手元（プラグインのキャッシュ）には git の履歴が無いので、手元だけでは変更の記録を読めない。読むときは GitHub の main の履歴を見る。
- 消した CHANGELOG の中身は git の履歴に残る（`git log --all -- '<プラグイン>/CHANGELOG.md'` で辿れる）。

## 見直す条件

- 版の番号を戻す（0078 の見直す条件）なら、版ごとの変更の記録を持つかも決め直す。
- 持ち主のほかに利用者ができ、git の履歴を読めない人が変更を知る必要が出たら、記録を持つかを決め直す。

## 出どころ

- 頼み: my_notes の司令塔のタスク 6f1b3c。
- 原典:
  - Keep a Changelog 1.1.0 <https://keepachangelog.com/en/1.1.0/>
  - DRY（The Pragmatic Programmer の「Don't Repeat Yourself」。著者の解説 <https://pragprog.com/tips/>）
  - git の文書「git-commit」の DISCUSSION（commit の本文の書き方）<https://git-scm.com/docs/git-commit#_discussion>
