"""PR と issue を開いて送る段の部品。catchups.py（PR と issue を開く回）の _Listing が呼ぶ。
名指した PR に自分の役割を足す（named_items）・issue の 1 件を PR の形にする（issue_item）・前の会話の報告を残す（earlier_report）・--then のコマンドを打つ（type_then）・
作業場に書く gh のアカウント（place_gh_user）・報告の行の部品。ほかの部品の持ち主は catchups.py の頭の一覧に在る。
catchups.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「モジュールの分け方」）。
"""

from __future__ import annotations

import concurrent.futures
import functools
import os
import typing

import config
import gitx
import roleload
import wiring
from nodes import role, tree, turn
from ports import chat_talk

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId
    from porttypes import NamedPr, OpenKind
    from collections.abc import Mapping, Sequence
    from gittypes import Git
    from plantypes import IssueItem, OpenItem, OpenWord, PlanOutcome, PlanRow, SessionRow
    from rounds import Round
    from vendor.multi_account_lib.ranking import Row
    from wiring import Ports


def named_items(repo: config.Repo, numbers: Sequence[int], ports: Ports) -> list[NamedPr]:
    """--pr で名指した PR を、番号の並びのまま、一覧の 1 件と同じく自分の役割（role）を持つ形にする。"""
    found = [ports.pr_info(repo, n) for n in numbers]
    roles = ports.pr_roles(repo, numbers)
    return [{"number": pr["number"], "title": pr["title"], "head": pr["head"], "url": pr["url"], "state": pr["state"], "fork": pr["fork"],
             "role": roles[pr["number"]]} for pr in found]


def issue_item(repo: config.Repo, number: int, ports: Ports, notes: list[str]) -> IssueItem:
    """--issue の 1 件を、prs の 1 件と同じ形（kind が issue）にする。ブランチは issue に結んだブランチ（2 本以上なら最初の 1 本）。
    結んだブランチが見えなければ、issue を閉じる開いた PR のブランチ（ブランチから PR を作ると、GitHub はブランチの結びつきを PR に置き換える）。
    どちらも無ければ head は None で、provision の前に GitHub にブランチを作って結ぶ。"""
    info = ports.issue_info(repo, number)
    if info.get("state") not in (None, "OPEN"):
        return {"number": number, "kind": "issue", "title": info["title"], "head": None, "url": info.get("url"), "closed": True}
    branches = ports.issue_branches(repo, number)
    head = branches[0] if branches else None
    if branches[1:]:
        notes.append(f"issue #{number}: 結んだブランチがほかにも有る（使ったのは {head}）: {', '.join(branches[1:])}")
    for n in ([] if head else info["prs"]):
        pr = ports.pr_info(repo, n)
        if pr.get("state") == "OPEN" and not pr.get("fork"):
            head = pr["head"]
            notes.append(f"issue #{number}: 結んだブランチは見えないので、issue を閉じる PR #{n} のブランチ {head} を使う")
            break
    return {"number": number, "kind": "issue", "title": info["title"], "head": head, "url": info.get("url")}


def account_of(row: PlanRow) -> Row:
    """割り振った行のアカウント。"""
    account = row["account"]
    assert account is not None   # 割り振り（assign.plan）が assigned の行に必ず書く
    return account


def place_of(row: PlanRow) -> str:
    """場所の在る行（開いた PR・送り直す PR）の場所。"""
    path = row["path"]
    assert path is not None   # 開いた行は provision の返した場所を、送り直す行は会話の居る場所を持つ
    return path


def catchup_of(ports: Ports, row: PlanRow) -> str:
    """割り振った行のアカウントの会話に送る catchup のコマンドの名前。"""
    command = ports.catchup_command(account_of(row).get("config_dir"))
    assert command is not None   # 始める前の確かめ（Ports.preflight）が、アカウントごとに 1 つに決まることを見てある
    return command


def earlier_report(cfg: config.Config, ports: Ports, r: PlanRow, notes: list[str]) -> str | None:
    """その PR の場所で前に開いた会話（全アカウントの、その場所の会話の記録。送り直しで終えた会話も、持ち主が閉じた会話も）のうち、
    報告の在るいちばん新しい物（/catchup だけで終えた会話は飛ばす）の報告を、場所の git の置き場（git が追わず、作業ツリーを汚さない。
    worktree を消せば一緒に消える）の works-dispatch/reports に残し（turn.keep_report）、そのパスを返す。前の会話が無いか、どの会話にも
    報告が無ければ None。"""
    path = place_of(r)
    talks = sorted(((at, os.path.join(chat_talk.talk_dir(acc.config_dir, path, ports.account_env), name), acc.config_dir)
                    for acc in cfg.accounts for at, name in chat_talk.talks(acc.config_dir, path, ports.account_env) or ()),
                   reverse=True)
    if not talks:
        return None
    try:
        place = ports.git.git_dir(path)
        if not place:
            raise OSError("場所の git の置き場が読めない")
        for _, talk, config_dir in talks:
            kept = turn.keep_report(talk, os.path.join(place, "works-dispatch", "reports"),
                                    ports.catchup_command(config_dir) or ports.catchup_command(account_of(r).get("config_dir")))
            if kept:
                return kept
        return None
    except (OSError, gitx.GitError) as e:
        notes.append(f"{name(r)}: 前に開いた会話の報告を残せなかった（{e}）。新しい会話には渡さない")
        return None


def cost_note(est: Mapping[str, float] | None, limit_percent: float) -> str:
    if est is None:
        return ("1 件あたりの使用率をまだ測っていないので、選べるアカウントに 1 件ずつ順に配った"
                "（今回の /catchup の前後で測って覚え、次からはアカウントの残りに合わせて入れる）")
    parts = [f"{label} {round(est[w], 2)}%" for w, label in (("seven_day", "週"), ("five_hour", "5 時間")) if w in est]
    return (f"1 件あたりの使用率の見積もり（{est['runs']} 回の測りの中央値）: {'・'.join(parts)}。"
            f"各アカウントに、使用率が {limit_percent}% に届かない件数まで入れた")


def type_then(rnd: Round, ready: Sequence[tuple[PlanRow, PaneId]], direct: Mapping[int, tuple[PaneId, SessionRow]], results: dict[int, OpenWord]) -> tuple[list[str], list[int]]:
    """--then のコマンドを、PR ごとに 1 本ずつ前のターンの終わりを待って順に打つ（turn.in_order。PR どうしは並べて走らせる）。
    ready は起動したばかりの会話（/catchup <番号> を頭に足して打つ）、direct は開いていた手すきの会話（PR の番号 → (ペイン, sessions の行)。
    --then のコマンドだけを打つ）。結末の語を results に書き、何本目まで打ったかを PR ごとに控え（wiring.THEN_FILE）に書く。
    (報告の頭に足す行, /catchup の終わった開いたばかりの PR の番号) を返す（送った控えは呼んだ側がその PR の部署に書く）。"""
    ports, then = rnd.ports, rnd.a.then
    dirs = {x.name: x.config_dir for x in rnd.cfg.accounts}
    jobs: dict[int, tuple[PaneId, list[str], str, str | None, bool]] = {}   # PR の番号 → (ペイン, 打つコマンドの並び, その会話の場所, アカウントの設定の置き場, 開いたばかりか)
    for r, pane in ready:
        jobs[r["number"]] = (pane, [f"{catchup_of(ports, r)} {r['number']}", *then], place_of(r),
                             account_of(r).get("config_dir"), True)
    for n, (pane, s) in direct.items():
        cwd = s["cwd"]
        assert cwd is not None   # 作業フォルダが PR の場所の中の会話だけを選んである（catchup_judge.py）
        jobs[n] = (pane, list(then), cwd, dirs.get(s["account"]), False)
    if not jobs:
        return [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {n: pool.submit(turn.in_order, turn.Talk(pane, ports.term, functools.partial(ports.state, d, at)), cmds)
                   for n, (pane, cmds, at, d, _) in jobs.items()}
        got = {n: f.result() for n, f in futures.items()}
    notes, caught = [], []
    for n, (word, typed) in sorted(got.items()):
        _, cmds, _, _, new = jobs[n]
        results[n] = word
        if new and (typed >= 2 or typed == 1 and word in ("busy", turn.TYPING)):
            # /catchup のターンは終わった（2 本目を打てた・打つ前に止めた）
            caught.append(n)
        rest = cmds[typed:]
        notes.append(f"#{n}: " + ("開いた会話に /catchup と --then の計 " if new else "開いていた会話に --then の ") + f"{len(cmds)} 本のうち {typed} 本を打った"
                     + (f"（打っていない: {', '.join(rest)}。訳は {word}）" if rest else ""))
        try:
            ports.save_then(rnd.cfg.limits_dir, f"{rnd.repo.repo}#{n}", {"at": ports.now(), "commands": cmds, "typed": typed, "outcome": word,
                                                             "conversation": "opened" if new else "open"})
        except OSError as e:
            notes.append(f"#{n}: --then の控え {wiring.THEN_FILE} を書けなかった（{e}）。打った本数は上の行だけに残る")
    return notes, caught


def place_gh_user(repo: config.Repo, config_path: str | None, g: Git) -> str | None:
    """その repo の作業場（部署・PR の作業場・本社）に書く gh のアカウント（属性 company.gh-user）。--task と同じ決め方
    （role.gh_user: dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user）。無ければ None。"""
    info = tree.read_info(repo.source, config.folder_of(config_path, os.environ), g)
    return role.gh_user(repo.gh_user, roleload.load(info["path"], info["text"]))


def name(row: PlanRow) -> str:
    return f"{'issue ' if row.get('kind') == 'issue' else ''}#{row['number']}"


def held_row(p: OpenItem, outcome: PlanOutcome, places: Mapping[str, str], kind: OpenKind = "pr") -> PlanRow:
    return {"number": p["number"], "kind": kind, "title": p["title"], "head": p["head"], "url": p.get("url"), "fork": False,
            "outcome": outcome, "account": None, "path": places.get(p["head"] or "")}
