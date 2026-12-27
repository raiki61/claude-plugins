#!/usr/bin/env python3
"""このリポジトリの marketplace のプラグインを、ローカルの全アカウントに配る（会社の形 .claude/company.toml の役「配布」のツール）。

works-dispatch の機械窓口のツールとして、`dispatch.py --call 配布 spread-plugins` か、main に入れた後の合図（[[land.after]]）で
呼ばれる。入力の JSON（`{"dry_run": true}` で、することだけを出す）を標準入力で受ける。片づいたら 0、1 つでも失敗したら 1 で
終わり、works-dispatch がその仕事を AI の部署（役「作業」）に回す。

すること:
1. アカウントごとに（works-dispatch の設定の accounts と、ローカルの設定 `~/.config/claude-plugins/spread.toml` の accounts。
   設定のフォルダ config_dir ごとに Claude Code を起動する）、`claude plugin marketplace update <このリポジトリの marketplace>`
   を打ち（落ちたら 1 回だけ打ち直す。それでも落ちても、入った版が全部 main とそろえば失敗に数えない）、入っているこの marketplace のプラグインだけ `claude plugin update <id>` を打つ。
   marketplace の clone（HEAD の .claude-plugin/marketplace.json）に載っているのに入っていないプラグインは `claude plugin install <id>` で
   入れる（marketplace に足した新しいプラグインは update では入らない。2026-10-24 に rent-or-buy がどのアカウントにも入っていなかった）。
   入れたくないプラグインはローカルの設定の `no_install`（プラグインの名前の並び）に書く。入っているのに clone の一覧に無いプラグイン
   （marketplace から外した物）は update せず（打つと「Plugin not found」で落ちる）、失敗でない行で出す。外した物は marketplace.json の
   renames に null で載せておく（Claude Code がそれを読んで設定から外す）。marketplace の clone の作業ツリーから
   消えたファイルは戻し、入った写しに .claude-plugin/plugin.json が無ければ失敗に数える。works-dispatch の設定に載るのは
   部署を起動する先のアカウントだけなので、Claude Code を使うが部署は起動しないアカウントはローカルの設定の accounts に書く
   （書き方は works-dispatch の設定と同じ `{ name = "…", config_dir = "…" }`。同じ設定のフォルダは 1 回だけ配る）。
   全アカウントに配った後に、入ったプラグインの版が main（origin/main。先に git fetch する）の版と同じかを照合する。main の版は、
   plugin.json に version が在ればその値、無ければ commit の SHA の頭 12 字（Claude Code の決まり。
   https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version 。この marketplace のプラグインは version を
   書かない。docs/adr/0078-plugin-version-is-commit-sha.md）。SHA は origin/main の commit と、そのプラグインのフォルダを最後に触った
   commit のどちらでも合えば同じと見る（決まりの「installed directory の commit SHA」がどちらを指すかを文書が書いておらず、
   ローカルで見た入った物〔source が "./" の物〕では clone の HEAD と一致した）。ほかのリポジトリを指す項目（arsenal）は版を照合しない。このリポジトリの物の版が違えば、版のずれたアカウントだけ 1 回配り直して照合し直し、まだ違えば失敗に数える。plugin update か install が落ちたアカウントも
   1 回だけ配り直す（別の会話が marketplace の clone を取り直している間は「Plugin source not found」で落ちる）。main は配った後に読む。配る前に
   読むと、配る間に別の部署が main へ入れた版を marketplace が先に拾い、入った版が main より新しいのに「そろわない」と数える
   （2026-10-17 に works-dispatch 0.36.0 で実測）。配り直すのは、配る間に main が進むと先に配ったアカウントが前の版のまま
   残るため（2026-10-17 に works-dispatch 0.37.0 で実測）。全アカウントが main の版に合えば、版はそろっている（会話が installed_plugins.json を手で見なくて済む）。
2. herdr に開いている Claude Code の会話のうち、部署と窓口の会話（場所の git の設定に company.role が在る物）にだけ
   `/reload-plugins` を打つ（ターンの途中の会話と、入力フィールドに字が入っている会話は飛ばす）。打つ所と決まりの訳は隣の spread_talks.py。
   その後に、配る先の全アカウントのプラグインの置き場から、どの会話も使っていない古い版を消す（前の版の印から 1 時間を超え、
   いま読んでいる会話もプロセスも無い版だけ。Linux だけ）。消す決まりと訳は隣の spread_prune.py。消せなかった版は失敗に数える。
3. その人だけの除外はローカルの設定の `skip`（herdr の作業場の名前の並び）と `no_install`（入れないプラグインの名前の並び）に置く。持ち主の値を配布物に書かない。
4. 外のツールの形が変わったら、何も更新せずに「配った」と出さず、失敗に数える: `claude plugin list --json` の物に id か scope が無い・
   この marketplace のプラグインが user の scope に 0 件・herdr のペインに claude の会話が 0 個・herdr の知らない状態（spread_talks.KNOWN_STATUS の外）。
   そのため、配る先のアカウントには、この marketplace のプラグインを 1 つ以上入れておく（0 件のアカウントは毎回失敗に数える。
   形が変わって id が読めないときと見分けが付かないため）。試験は実物から採った見本（tests/fixtures/spread-plugins/）で回す。

使い方: python3 scripts/spread-plugins.py < 入力の JSON（省けば {}）
終了の値: 0 = 配った（飛ばした会話は数えない）/ 1 = 失敗が在る（失敗の行を出力の終わりに並べ直す）/ 2 = 入力か設定が読めない
"""

import sys

import spread_run

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")


if __name__ == "__main__":
    sys.exit(spread_run.main())
