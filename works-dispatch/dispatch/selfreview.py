"""人にレビューを頼む前の見直し（arsenal のワークフロー deep-review）の記録を探す部品。

部署が PR を人に渡す口（取り込み方 pr の --land が PR を出すか push する・PR の draft を外す・レビュアーを頼む）の前に、部署のブランチの
先頭につながる deep-review の実行が在るかを、arsenal の実行の記録（arsenalx.py。実行が見た commit）から探す。部署の言い分（結果報告に
書いた実行 ID）は読まず、arsenal の記録だけを正にする。在れば実行 ID・見た commit・その後に足した commit を返し、無ければ止める訳と、
かけ方・費用の目安の文を返す。読むのは --land（landing.py）・--deliver（delivers.py）・打つ前のフック（selfreview_hook.py）で、
どれも口の束の ports.self_review から呼ぶ（試験は偽物を差す）。

「先端につながる」の決まり（find）:
- 見た commit が先端と同じか先端の祖先で、メインブランチとの分かれ目より後（ブランチの変更を見た実行）。後に足した commit は after に
  並べて見せる（指摘を直した commit は後に来るので通す。大きく直したからかけ直すかは、並びを見て部署と窓口が決める）。
- 祖先でなくても、メインブランチとの分かれ目から見た変更が先端の変更と同じ（gitx.change_id。リベースしただけ）なら通す。

費用の目安（COST）: 毎 push にかけず、人に渡す前に 1 回、その後に大きく直したらもう 1 回、先端が変わっていなければかけ直さない
（2026-12-15、guided-resolver の窓口からのタスク d51014）。同じ変更へのかけ直しには訳を 1 行書かせる（打つ前のフック reviewlaunch_hook.py）。
"""

import arsenalx
import gitx

WORKFLOW = "deep-review"
ITEM = WORKFLOW   # 結果報告に機械が足す項目の名前（delivers.py。取り込み方 pr の会社の部署で、見直しの実行か無い訳を書く）
COST = ("deep-review は 1 回で約 23 分・Opus 5.5 の API の値で約 30 ドル分かかる（2026-12-15 に guided-resolver の PR #3332 にかけた 1 回の実測）。"
        "毎 push にはかけず、人にレビューを頼む前に 1 回、その後に大きく直したらもう 1 回にする。先端が変わっていなければかけ直さない")
HOW = (f"arsenal のスキル arsenal:{WORKFLOW} で、部署の作業場の先端（commit し終えて未コミットの変更が無い形）に {WORKFLOW} をかけ、"
       "妥当な指摘を直して commit してから打ち直す")


class Missing(Exception):
    """先端につながる deep-review の実行が無いか、arsenal の記録を読めない。文は止める訳。"""


def find(path, base, head, records, g=gitx, workflow=WORKFLOW):
    """records（arsenalx.completed_runs の並び）から、head（部署の先頭）につながる workflow の実行を 1 つ選ぶ。base はメインブランチの
    ref（例 origin/main）。祖先の物のうち後の commit の少ない物を先に、無ければ変更が同じ（リベースしただけ）物。ファイルを丸ごと見た
    実行（arsenalx.read_change が偽）はブランチの変更を見ていないので数えない。
    {"run": 実行 ID, "reviewed": 見た commit, "after": 後に足した commit の「短い id 件名」の並び}。無ければ None。"""
    fork = g.merge_base(path, base, head)
    seen, same, best, mine = set(), None, None, []
    for r in records:
        commit = arsenalx.commit_of(r)
        if (r.get("workflow_name") != workflow or r.get("status") != "completed" or not commit or commit in seen
                or not arsenalx.read_change(r)):
            continue
        seen.add(commit)
        if not g.rev(path, commit):
            continue   # この clone に無い commit（ほかのリポジトリかブランチの実行）
        if g.is_ancestor(path, commit, head) and not (fork and g.is_ancestor(path, commit, fork)):
            after = g.subjects(path, commit, head)
            if best is None or len(after) < len(best["after"]):
                best = {"run": r.get("id"), "reviewed": commit, "after": after}
        elif best is None and same is None:
            if not mine:
                mine.append(g.change_id(path, base, head))
            if mine[0] and g.change_id(path, base, commit) == mine[0]:
                same = {"run": r.get("id"), "reviewed": commit, "after": []}
    return best or same


def check(path, base, head, folder, g=gitx, runs=arsenalx.completed_runs):
    """path の部署の先頭 head につながる deep-review の実行（find の形）。folder はこの会話のアカウントの設定のフォルダ（arsenal の置き場を
    引く）。無い・読めなければ Missing（文は止める訳）。"""
    try:
        records = runs(path, folder)
    except arsenalx.ArsenalError as e:
        raise Missing(str(e)) from e
    try:
        found = find(path, base, head, records, g)
    except g.GitError as e:
        raise Missing(f"git で部署のブランチを読めない（{e}）") from e
    if found is None:
        raise Missing(f"部署の先頭 {head[:12]} につながる {WORKFLOW} の実行が arsenal の記録に無い"
                      f"（終わった実行のうち、見た commit が先頭か先頭の祖先で、メインブランチ {base} との分かれ目より後の物か、"
                      "リベースしただけで変更が同じ物）")
    return found


def found_text(found, head, workflow=WORKFLOW):
    """見つけた実行を 1 行にする（--land の出力・結果報告の項目・かけ直しを止める訳）。"""
    after = found["after"]
    tail = (f"。その後に足した commit {len(after)} 件: " + "、".join(after[:5]) + ("…" if len(after) > 5 else "")) if after else \
        "。その後に足した commit は無い"
    return f"{workflow} の実行 {found['run']}（見た commit {found['reviewed'][:12]}、今の先頭 {head[:12]}{tail}）"


def missing_text(why):
    """止める訳の行の並び（訳・直し方・費用の目安）。"""
    return [f"- 訳: {why}", f"- 直し方: {HOW}", f"- 費用の目安: {COST}"]
