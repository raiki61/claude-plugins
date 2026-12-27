"""結果報告した部署が畳まれずに残る訳と、畳んでよいか: ブランチがメインブランチに入ったか（landed・merged_into）、残る訳（leftover）、
結果報告の後に人が話しかけたか（talked_since）、畳んでよいかの合図の控え（FOLD_TOLD・FOLD_TRIED）。--clean・一覧を開く回・Stop フックが使う。

endings.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。タスク 2a3479）。
"""

from __future__ import annotations

import json
import os
import typing

from kit import filex, timex
import askedwork
import deptattrs
import ghx
import gitx
import wakequeue
from nodes import deliver

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    from talktypes import TalkRow
    from collections.abc import Iterable
    from gittypes import Git
    from porttypes import Gh


def landed(cwd: str, main: str, attrs: deptattrs.Attrs, g: Git = gitx, gh: Gh = ghx) -> bool:
    """部署のブランチの先頭がメインブランチ main に入ったか。origin/<main> のローカルの控えの祖先なら入った。祖先でなくても、先頭の commit を
    含む PR が GitHub で main にマージ済みなら入ったとみなす（squash でのマージと、束ねた別の PR で入れた形。どちらも先頭は祖先にならない。
    2026-10-19 に works-factory の #776・#789・#790 で、マージ済みの部署が --done・--retire・--clean で止まった）。gh に問う鍵は部署の
    属性 company.gh-user（無ければこの処理の環境のまま）。origin が GitHub でない・gh で読めないときは入っていないとみなす（消さない側に倒す）。"""
    if g.is_merged(cwd, f"refs/remotes/origin/{main}"):
        return True
    repo, sha = g.origin_repo(cwd), g.head_sha(cwd)
    if not repo or not sha:
        return False
    try:
        env = gh.env_for(attrs.gh_user, dict(os.environ)) if attrs.gh_user else None
        return gh.merged_pr_of(repo, sha, main, env=env) is not None
    except (gh.GhError, OSError):
        return False


def merged_into(cwd: str, attrs: deptattrs.Attrs, g: Git = gitx, gh: Gh | None = ghx) -> list[tuple[int, str]]:
    """部署のブランチの先頭の commit を含み、GitHub でマージ済みの PR の (番号, マージ先のブランチ) の並び。メインブランチ以外へのマージ
    （ほかの部署のブランチへ積み重ねた PR）も含む。squash で入ると先頭はどのブランチの祖先にもならず、マージの後に head のブランチも
    消えるので、成果の在りかはここでしか分からない（2026-11-01、example-app の #2280。タスク番号 bc8c0b）。gh に問う鍵は landed と同じ。
    origin が GitHub でない・gh で読めないときは空（消さない側に倒す）。"""
    repo, sha = g.origin_repo(cwd), g.head_sha(cwd)
    if not repo or not sha or gh is None:
        return []
    try:
        env = gh.env_for(attrs.gh_user, dict(os.environ)) if attrs.gh_user else None
        return gh.merged_prs_of(repo, sha, env=env)
    except (gh.GhError, OSError):
        return []


def leftover(cwd: str, attrs: deptattrs.Attrs, g: Git = gitx, gh: Gh = ghx) -> tuple[typing.Literal["waiting", "handed"], list[str]] | tuple[typing.Literal["unlanded", "finish"], str] | None:
    """受けたタスクを結果報告し終えた部署が、ターンを終えて残る訳。(種類, 中身) か None。種類は waiting（この部署が頼んだ返事を待つ。中身は
    タスク番号の並び）・handed（ブランチがメインブランチに入っていないが、この部署が今のタスクを受けてから出したタスクの答えがまだ出ていない
    〔handed_open〕。中身はタスク番号の並び）・unlanded（ブランチの先頭がメインブランチに入っていない〔landed〕。中身はメインブランチの名前）・
    finish（tmp の
    部署で、ブランチもメインブランチに入っているのに終わりの印〔--done〕が無い）。部署でない・窓口・結果報告していないタスクが在る・終わりの印が在る・
    順番待ちにタスクが在る（待ち受けが次を渡す）・メインブランチを読めない・always の部署でブランチが入っている、ときは None。
    --clean の一覧（入れ損ねた部署と、返事を待つだけの部署を分けて出す）と Stop フック（stops.stop_after）が使う。2026-10-17 に my_notes で、
    --land が止まって入れ損ねた部署が、未解決の質問に「担当者: 段取り」と書いただけで段取りに頼まず、1 日残った。--clean はこれを、
    返事を待つだけの部署と同じ一行で出していた。"""
    ask = attrs.ask
    if not attrs.role or not ask or attrs.delivered != ask or attrs.finished:
        return None
    common, place = g.common_dir(cwd), g.git_dir(cwd)
    if not common or not place or filex.same(place, common):
        return None
    inbox = deliver.inbox_of(common)
    if wakequeue.queued(inbox, place):
        return None
    root = g.toplevel(cwd) or cwd
    waiting = askedwork.asked_open(inbox, attrs, root)
    if waiting:
        return "waiting", waiting
    try:
        main = g.default_branch(gitx.root_of(common))
    except g.GitError:
        return None
    if not landed(root, main, attrs, g, gh):
        handed = askedwork.handed_open(common, attrs, root, g)
        return ("handed", handed) if handed else ("unlanded", main)
    return None if attrs.lifecycle == gitx.PERSISTENT else ("finish", main)


def delivered_at(inboxes: Iterable[InboxDir | None], ask: AskId, place: str) -> float | None:
    """部署（作業場 place）がタスク ask を最初に結果報告した時刻（ログの kind deliver の行の at。--again の分より前の物）。見つからなければ None。
    結果報告の行は依頼元の受信箱に書くので、呼ぶ側が部署の作業場の行を引く起点（deliver.place_inboxes）を渡す。"""
    times = [r["at"] for inbox in inboxes if inbox and os.path.isdir(inbox) for r in deliver.records(inbox)
             if r.get("kind") == "deliver" and r.get("ask") == ask and isinstance(r.get("at"), (int, float))
             and isinstance(sender := r.get("from"), dict) and sender.get("place") and filex.inside(sender["place"], place)]
    return min(times) if times else None


def _parse_row(line: str, last: bool) -> TalkRow | None:
    """会話の記録の 1 行を読む。JSON として読めなければ None。改行の無い最後の行は書きかけ（Claude Code が書いている途中）なので、物でない行と
    同じく空の行にする（決めるのに使わない）。"""
    try:
        row = json.loads(line)
    except ValueError:
        return {} if last and not line.endswith("\n") else None
    return typing.cast("TalkRow", row) if isinstance(row, dict) else {}


def _origin_kind(row: TalkRow) -> str | None:
    """人かコマンドか知らせかを、origin の kind で返す。origin を書かない行・ユーザーの行でない行・書きかけの行は None。"""
    if row.get("type") != "user" or row.get("isSidechain"):
        return None
    origin = row.get("origin")
    return origin.get("kind") or "" if isinstance(origin, dict) else None


def talked_since(transcript: str, since: float) -> bool | None:
    """会話の記録（transcript。Claude Code の <会話の id>.jsonl）に、時刻 since より後の人の文が在るか。True（在る）・False（無い）・
    None（記録を読めない・人の文の印を書かない Claude Code で見分けられない）。人の文は、Claude Code が行に書く origin の kind が human の
    文（入力フィールドに打った文。窓に打ち込まれたタスクもここに入る）。待ち受けが渡した知らせ（origin の kind が task-notification）と、
    /clear・/compact・/exit などのコマンドの行（origin を書かない）は人の文と数えない。引数なしの dispatch が、結果報告した後に人がその会話へ
    打ったか（人と話している途中か）を、会話を再開させずに見分けるのに使う（--done の印が人の文で外れるのと同じ守り）。"""
    try:
        with open(transcript, encoding="utf-8") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError):
        return None
    marked = False   # origin を書く Claude Code か（一度も見なければ、人の文を見分けられない）
    rows = (_parse_row(line, i == len(lines) - 1) for i, line in enumerate(lines) if line.strip())
    for row in rows:
        if row is None:
            return None   # 読めない行が人の文かもしれない。見分けられないとして、畳まずに合図の側へ倒す
        kind = _origin_kind(row)
        marked = marked or kind is not None
        if kind == "human":
            at = timex.epoch(row.get("timestamp"))
            if at is None or at > since:
                return None if at is None else True
    return False if marked else None


# 部署の属性 company.fold-told: 引数なしの dispatch が、畳んでよいかの合図（fold_line）を送ったタスク番号。同じタスクには 2 度送らない
# （合図 1 本ごとに、手の空いた会話を再開させて文脈を読み直す費用がかかる）
FOLD_TOLD = "fold-told"


# 部署の属性 company.fold-tried: 引数なしの dispatch が会話を再開させずに畳もうとして、--retire の手が断ったタスク番号。同じタスクでは
# 試し直さない（回ごとにログへ同じ retired の行を足さない。断った訳は --retire が company.retire-kept とログに残す）
FOLD_TRIED = "fold-tried"


def fold_line(ask: AskId | None) -> str:
    """main に入ったのに終わりの印の無い部署へ、引数なしの dispatch が送る合図の本文（--say の知らせの本文。部署だけが読むので英語）。
    読み直す物を増やさないよう、短い決まった 1 行にする。"""
    # terms: english-begin
    return f"Ask {ask} is delivered and its branch is in main. Run --done unless you are in a talk with the owner."
    # terms: english-end
