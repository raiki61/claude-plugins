#!/usr/bin/env python3
"""open な PR と issue の全件から、あなたのターンの件と判断用の入力データを機械で取り切って出す。

〈目的〉「自分の番の PR は」「担当 issue は」「呼ばれて返していないのは」に答える入力データを、
GitHub から取れる範囲で全部、決定的に集める。判断（返信が要るか・急ぎか）はしない——
それは読む人か、/whose-turn の AI の仕事。母集団と、見ていないものを必ず併記する。
各行の 2 行目はその PR / issue の URL——読む側が番号をリンクにするための入力データ。

〈PR のターン〉1 つの PR が複数人に載る。形式上の状態と会話の状態を別の信号として出す。信号は
ASCII のキーで持ち（判定が比べるだけで、印字はしない）、括弧の中は日本語の呼び名。
返答できる人は User のアカウント（Bot・Mannequin・Organization・退会済みでない人）。持ち主は、
返答できる assignee がいて作者がその中にいなければその全員（作者は渡し終えている）、それ以外は作者。
assignee の種別が取れない GitHub（assignedActors がない）では作者。
持ち主の側は作者と持ち主で、スレッドではこの側が答える:
  draft              持ち主。draft のまま。draft の間は下の review は、最後に draft へ戻した時（戻していなければ
                     作成）より後に出た依頼だけに立つ——戻す前の依頼は「直すから待って」で消えずに残ったもの
  ci_red（CI 赤）    持ち主。head commit のチェックに SUCCESS / NEUTRAL / SKIPPED / PENDING /
                     EXPECTED / CANCELLED / STALE 以外の結論がある（未知の値は赤に倒す）
  changes_requested（指摘対応）
                     持ち主。reviewDecision が CHANGES_REQUESTED で、最新の意見が変更要求の人のうち
                     レビュー依頼が出ていない人がいる（全員に再依頼が出ていればターンはレビュアー）
  review（レビュー） 依頼先。Bot 以外（人か Team）へのレビュー依頼が未消化（copilot 等の Bot 宛は数えない）。
                     draft の PR では上の draft の行の条件に合う依頼だけ
  awaiting_review（レビュー待ち）
                     持ち主。その依頼が残っている間。持ち主に動かせることはないが、行を立てないと
                     open な PR が持ち主のどの段にも出ず、依頼を出したことごと一覧から消える
  merge（マージ）    持ち主。APPROVED で依頼も残っていない（main 未追従なら併記）
  rerequest（再依頼）持ち主。持ち主の側でない人のレビューが付いて依頼が消えたまま
  review_requested（レビュー依頼）
                     持ち主。Bot 以外へ依頼を出したが、レビューが付かないまま依頼も消えた
  unrequested（未依頼）
                     持ち主。Bot 以外へレビューを依頼したことが一度もない。相手はこの PR を知らないので、
                     「待ち」は作成日ではなく最後に動かした日（head commit）から数える
  unclassified（分類なし）
                     持ち主。reviewDecision が上のどれでもない値
  pending_review（未送信）
                     レビューを書いた人。下書き（PENDING）のまま送っていない。相手には届いていない
  awaiting_reply（返答待ち）
                     指摘した人。未解決スレッドで自分の指摘の後に答える側がまだ返していない。持ち主が
                     自分で立てた問いには立てない
  thread_reply（スレッド返答）
                     持ち主（側の人が立てたスレッドでは、側の残りの人）。未解決スレッドで答える側の
                     最後の発言の後に指摘が来ている
  recheck（再確認）  指摘した人。未解決スレッドで自分の指摘の後に答える側が返した（再依頼は押されていない）
  recall（呼び戻し） レビューを出した人（持ち主でなく、レビュー依頼も残っていない）。その人の最後の発言の後に、
                     PR の head commit が新しくなり（push。commit の時刻で見る）、持ち主がコメントでその人を @ で呼んだ。
                     依頼のボタンを使わずに見直しや承認を頼む形（Gerrit の attention set の「作者が返事をしたら
                     レビュアーに戻す」を、GitHub の @ のメンションと push で写したもの）。push のないメンション
                     （直す前の「先にお知らせ」）では立てない
  assigned（担当）   返答できる assignee のうち持ち主でない人（作者も assignee の PR の、作者と別の人）。
                     種別が取れない GitHub では作者以外の assignee 全員
持ち主の側の人が立てたスレッドは、側の残りの人への問いとして扱う（渡した作者が受けた人の実装を
レビューする形と、受けた人が作者に聞く形）。側の残りに返答できる人がいなければ自注で、ターンを立てない。
ただし側を 1 人で持つ人の自注に側の外の人が返したら、その人への返事のスレッドとして、立てた持ち主が返す。
付け替わった PR では、持ち主の行の「待ち」をその人が assignee になった日より前へは戻さない。
「待ち」はその信号が出た日からの日数。PR の作成日ではない。信号の名前は報告に出さない——
読む人が要るのは「今日動かせるか」と、行に添えた事実の方で、語彙を覚えることではない。
並びは「その人が動けば進むか」の 4 段。各段の中では待ちの古い順:
  あなたを待っている人がいる            相手がその人のターンで止まっている。動かせるのはその人だけ
  あなたを待っている人がいる（動ける人はほかにもいる）
                                        同上だが、Bot 以外の依頼先が 2 人以上いるレビュー、持ち主が
                                        2 人以上いる PR で持ち主どうしが共有する行（CI 赤・指摘対応・
                                        マージなど。draft・未依頼だけの行は下の段）、または同じ PR の
                                        相手にも返すターンが残っているもの
  まだ誰にも渡していない                draft・未依頼・未送信のレビュー。待っている人はいないが、
                                        動かせるのはその人だけ
  相手が動くまで進まない                その人が最後に発言してターンもない（レビューを依頼されている人は
                                        依頼より後の発言だけ数え、本人が解決済みスレッドに書いた
                                        発言は数えない。依頼か呼び戻しより前に本人が返事を待ち始めた
                                        スレッドも数えない）、依頼したレビューが返って
                                        きていない、または持ち主しか外せない障害（その人が持ち主で
                                        ない PR の main 未追従・コンフリクト・CI 赤）が残っていて、その人の
                                        残りが再確認だけ、または assignee の種別が取れない GitHub で
                                        作者が自分を入れずに assignee を付けた未依頼の PR の作者
上 2 段と 3 段目を分けるのは、渡していない PR は誰も待っていないが動かせるのは本人だけで、
「相手待ち」と混ぜると本当に動かせる件が沈むため。最下段は形式上の状態だけで信号が立ち続け、
待ちの日数だけが伸びるので、混ぜると上を占めて実際に人を止めている行が沈む。

〈メンション〉issue の本文・コメント、PR のコメント・レビュー・スレッドで @login と呼ばれ、
その後に本人のコメントがないもの。Bot のメンションと、コード・引用（>）の中は数えない。
要返信かは判定せず、抜粋・本人の 👍・直前が本人の発言か・参照する open PR を添える。draft の PR の
メンションには、最後に draft へ戻した時より前のものかも添える（戻す前のレビューの頼みは、作者が直している間は
返さなくてよい。中身がレビューの頼みかは読む側が決める）。

〈入力データ〉--materials はメンションの全文に加え、返すターンがあるスレッドの最後の発言も全文で出す。
数だけでは「相手が直した報告（見て resolve するだけ）」と「相手が問いを返した（答えないと
止まる）」が区別できず、読む側が段の言い直ししか書けなくなる。

〈出力先〉入力データを付けた出力は Claude Code の Bash の 1 回あたりの上限（約 30,000 バイト）を
越える。上限はバイトで測るので、日本語はおよそ 1 万文字で当たる（実測 2026-09-16: 21,870 文字
＝39,375 バイトが退避された）。越えても中身は欠けずツール側がファイルへ退避してパスを返すが、
走らせてから気づく形になり、gh の呼び出しごと 2 回走る。--out は最初からファイルへ書いて
パスだけ返すので、実行が 1 回で済む。読み戻しは Read で行う——cat で読むと同じ量が再び
Bash の出力に乗って、また退避される。
"""

# shared-copy: attention/scripts/whose-turn.py
# この本文は複数のプラグインに写しで在る。正本は attention/scripts/whose-turn.py、写しは works-dispatch/dispatch/vendor/whose-turn/whose-turn.py。
# 直すのは正本だけで、配るのは python3 scripts/shared-copies.py --sync attention/scripts/whose-turn.py。

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import datetime as dt
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from typing import Optional, TypeVar

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import ghnode  # noqa: E402 — GitHub の答えを直す型。/catchup と共用
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/catchup と共用
from ghcli import gh  # noqa: E402 — gh を呼ぶ共通部。/catchup と共用
from ghpage import MissingField, fetch_all, stop_on_errors, truncated  # noqa: E402 — 全ページの取得と上限の行
import turn  # noqa: E402 — PR のターンの持ち主と指摘対応の判定。/catchup と共用
# ここから下は /whose-turn だけの部品（置き場と依存の向きは docs/code-layout.md の「/whose-turn の判定と報告」）
import whose_turn_open as opened  # noqa: E402 — 問い（GraphQL）と、答えを直す型
import whose_turn_posts  # noqa: E402 — 発言・メンション・時刻と幅の読み
import whose_turn_report  # noqa: E402 — --json と文の報告の形（行に添える事実は whose_turn_facts）
import whose_turn_scan  # noqa: E402 — 全件の判定（信号は whose_turn_signals・段は whose_turn_tiers）

ItemT = TypeVar("ItemT", bound=ghnode.Item)

for _stream in (sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# ---- 取得 ------------------------------------------------------------------


def fetch_kinds(query: str, legacy: str, owner: str, name: str, field: str, read: Callable[[ghnode.Raw], ItemT]) -> list[ItemT]:
    """open な PR か issue の全件。assignedActors のない GitHub では種別なしで取り直す——止めると、その GitHub では
    /whose-turn が丸ごと走らない。取り直したものには kinds_unknown の印を付ける"""
    try:
        return fetch_all(query, owner, name, field, read, optional={turn.KINDS_FIELD})
    except MissingField:
        return [dataclasses.replace(item, kinds_unknown=True) for item in fetch_all(legacy, owner, name, field, read)]


def fetch_prs(owner: str, name: str) -> list[opened.OpenPr]:
    return fetch_kinds(opened.PR_QUERY, opened.LEGACY_PR_QUERY, owner, name, "pullRequests", opened.read_pr)


def fetch_issues(owner: str, name: str) -> list[opened.OpenIssue]:
    return fetch_kinds(opened.ISSUE_QUERY, opened.LEGACY_ISSUE_QUERY, owner, name, "issues", opened.read_issue)


def fetch_reactions(ids: Sequence[str]) -> list[opened.Reactions]:
    """投稿ごとのリアクション。50 件ずつ引く。"""
    found: list[opened.Reactions] = []
    for start in range(0, len(ids), 50):
        batch = [a for i in ids[start : start + 50] for a in ("-f", f"ids[]={i}")]
        answer = ghnode.answer(gh("api", "graphql", "-f", "query=" + opened.REACTIONS_QUERY, *batch, graphql_errors=True))
        # 本体の取得から今までの間に発言が消えると、その id は NOT_FOUND で null になる。それだけは進め、ほかのエラーは止める
        stop_on_errors([e for e in answer.errors if e.kind != "NOT_FOUND"])
        found += opened.read_reactions(answer.data)
    return found


def fill_reactions(waits: Sequence[whose_turn_scan.Wait]) -> tuple[list[whose_turn_scan.Wait], list[str]]:
    """メンション候補の投稿に、呼ばれた本人がリアクションしているかを埋めた並びと、上限到達の行。"""
    found = fetch_reactions(sorted({w.info.post_id for w in waits}))
    logins = {r.post_id: r.logins.nodes for r in found}
    cuts = [truncated(r.logins, "リアクション", r.post_id) for r in found]
    return [_with_reaction(w, logins.get(w.info.post_id, ())) for w in waits], [line for line in cuts if line]


def _with_reaction(w: whose_turn_scan.Wait, logins: Sequence[Optional[str]]) -> whose_turn_scan.Wait:
    reacted = any(whose_turn_posts.same_login(w.who, r) for r in logins)
    return w._replace(info=dataclasses.replace(w.info, reacted=reacted))


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__ + "\n" + whose_turn_scan.NOT_SEEN.format(teams="", unverified="", kinds=""),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "login", nargs="?", help="対象の GitHub ログイン（省略時は gh の認証ユーザー）"
    )
    ap.add_argument("--repo", help="OWNER/NAME（省略時はカレントリポジトリ）")
    ap.add_argument("--all", action="store_true", help="自分ではなく全員分を人別に出す")
    ap.add_argument(
        "--materials",
        action="store_true",
        help="末尾に、メンションの投稿と、返すターンがあるスレッドの最後の発言の全文を判定の入力データとして付ける（印より下は貼らない前提。gh で読み直さずに済む）",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="「自分の番」の PR だけを機械が読む JSON で出す（番号・URL・タイトル・head のブランチ・役割・日数）。"
        "集合と並びは報告の「自分の番」のセクションと同じ。limited に、判定に使う入力データ（コメント・レビュー・スレッド・チェック・"
        "履歴）が走査の上限に当たった open な PR の番号（自分の番かの判定が取りこぼしで外れうるもの。prs にないものも含む）。"
        "--materials・--all・--out と一緒に使え、報告と同じ中身（人ごとのセクション・メンション・担当 issue・上限・見ていないもの・入力データ）をキーで出す",
    )
    outfile.add_flag(ap)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> None:
    ap = parser()
    a = ap.parse_args(argv)
    if not a.out:
        return report(a)
    return outfile.run_to_file(
        lambda: report(a), "whose-turn", stop=(whose_turn_report.MATERIALS_MARK, "入力データ")
    )


def report(a: argparse.Namespace) -> None:
    s = scan(a)
    if a.json:
        print(json.dumps(whose_turn_report.json_report(s), ensure_ascii=False, indent=2))
        return
    whose_turn_report.text_report(s)


def scan(a: argparse.Namespace) -> whose_turn_scan.Scan:
    """引数の指すリポジトリの、open な PR と issue の全件を取って判定する。"""
    repo = a.repo or gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
    owner, name = repo.split("/", 1)
    me = a.login or gh("api", "user", "--jq", ".login").strip()
    view = whose_turn_scan.View(repo, me, dt.datetime.now(dt.timezone.utc), everyone=a.all, materials=a.materials)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        prs = pool.submit(fetch_prs, owner, name)
        issues = pool.submit(fetch_issues, owner, name)
        return whose_turn_scan.Scan(view, prs.result(), issues.result(), fill_reactions)


if __name__ == "__main__":
    main()
