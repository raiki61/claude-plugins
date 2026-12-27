#!/usr/bin/env python3
"""provision ノード: ブランチごとの作業場（元の clone の git worktree と herdr の作業場）を、無ければ作り、有れば使い直す（設計書のセクション 3）。外に書く。

場所の鍵はブランチ。作る・並べる・開くは herdr アダプタ（herdr.py の worktrees・create_worktree・open_worktree）に任せ、ここは
「ブランチの場所を探す・作る・開く」の言葉だけで書く。
- 場所を探す: 元の clone の worktree のうち、そのブランチを開いている linked worktree。フォルダの名前では探さない。
  元の clone 自身がそのブランチを開いていれば、作らずに branch_busy（元の clone のブランチを勝手に替えない）。
- 無ければ作る: origin のそのブランチを取ってから、origin/<ブランチ> を元に worktree を作り、copy_files（git が追わないローカルだけのファイル）を写す。
  置き場は herdr の既定に任せる。依存は入れない。
- 有れば使い直す: origin のそのブランチを取り、作業場が開いていなければ開く。
- どちらでも、ローカルのブランチが origin のブランチの祖先なら fast-forward だけする（/catchup はブランチを移るときも pull・merge をしないので、origin の今の
  head に揃えてから渡す）。祖先でなくても、HEAD が前に送った時の head（行の sent_head）のままで場所がきれいなら、作者の
  force-push なので `git reset --keep` で origin に揃える。それ以外（ローカルにしか無い commit が有る）は動かさず、注記に書く。
- fork の PR（head が別のリポジトリ）は origin にブランチが無いので作らず provision_failed。
- どちらでも、そのブランチと元の clone のほかの作業場のブランチの upstream が別の名前のブランチ（origin/main など）を指していれば外す
  （_drop_upstreams。引数なしの git push がメインブランチに入らないように）。
- 最後に、herdr の worktree の並びにそのブランチの場所が在り、作業場が開いていて、checkout がそのブランチに居ることを読み戻してから返す。

always の部署（タスクを終えても同じ作業場で次のタスクを受ける）の作業場は、待ち受けが次のタスクを渡す前に follow_main が origin のメインブランチの
先頭まで fast-forward する（メインブランチに無い commit が在れば動かさない）。

サブエージェント（入口の --task）の場所は prepare_task が用意する。違いはその関数の説明に書いた。部署の属性（役・アカウント・会話の名前・
依頼元）は mark が、その場所の git の設定 company.<名前> に書く（会社の形の設計 4.2）。部署を立てる前には、refresh_shape が
origin の既定のブランチを取り直す（会社の形を読む前に。起動するときの設定と、立てた後に役を足すフックが同じ会社の形を読むように）。

issue から始めるとき（入口の --issue）に、issue に結んだブランチがまだ無ければ、link_branch が GitHub にブランチを作って issue に結ぶ
（gh issue develop。書く口）。作った後に issue に結んだブランチを読み戻して返す。

使い方: python3 nodes/provision.py --plan <plan の JSON> --number <番号> [--config <パス>] [--repo OWNER/NAME] [--out <パス>]
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys
import typing

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from kit import filex  # noqa: E402
import deptattrs  # noqa: E402
import gitx  # noqa: E402
from ports import chat  # noqa: E402

if typing.TYPE_CHECKING:
    import config
    from collections.abc import Container, Iterable, Mapping, Sequence
    from depttypes import AssignedRow, BranchRow, MainFollowed, MainLag, MovedSpot, PlaceRow, Prepared, TaskPlaceRow
    from gittypes import Git
    from porttypes import Gh, Opened, Place, Term


def label(repo: config.Repo, branch: str | None) -> str:
    """herdr の作業場の名前: <リポジトリの名前>/<ブランチ>。人が見るためだけで、探すのには使わない。
    リポジトリの名前で始めるのは、issue の番号で始まるブランチでも、数字で始まらないようにするため（設計書のセクション 3）。
    ブランチに乗っていない場所（branch が None。先頭がメインブランチに入った部署を片付けるとき）は detached と書く。"""
    return f"{repo.repo.split('/')[-1]}/{branch or 'detached'}"


def find(places: Iterable[Place], branch: str | None) -> Place | None:
    """worktree の並び（herdr.worktrees）から、そのブランチの場所（linked worktree）を 1 つ。無ければ None。"""
    return next((p for p in places if p.get("linked") and p.get("branch") == branch and not p.get("prunable")), None)


def source_holds(places: Iterable[Place], branch: str | None) -> bool:
    """元の clone 自身がそのブランチを開いているか。"""
    return any(not p.get("linked") and p.get("branch") == branch for p in places)


def would(row: BranchRow, places: Sequence[Place]) -> str:
    """--dry-run の報告用: create（作る）・reuse（使い直す）・branch_busy・provision_failed（fork の PR）のどれか。
    issue でまだブランチが無い行（head が None）は create。"""
    if row.get("fork"):
        return "provision_failed"
    branch = row.get("head")
    if branch is None:
        return "create"
    if source_holds(places, branch):
        return "branch_busy"
    return "reuse" if find(places, branch) else "create"


def link_branch(repo: config.Repo, number: int, base: str, gh: Gh, env: Mapping[str, str] | None = None) -> list[str]:
    """issue にブランチを結ぶ（GitHub に base からブランチを作る）。作った後に読み戻した、issue に結んだブランチの並びを返す。"""
    gh.issue_develop(repo.repo, number, base, env=env)
    return gh.issue_branches(repo.repo, number, env=env)


def _copy(repo: config.Repo, path: str) -> list[str]:
    import config
    notes = []
    for rel in repo.copy_files:
        src = os.path.join(config.copy_root(repo), rel)
        if not os.path.isfile(src):
            notes.append(f"写すファイルが {config.copy_root(repo)} に無い: {rel}")
            continue
        dst = os.path.join(path, rel)
        if os.path.exists(dst):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    return notes


def _drop_upstreams(repo: config.Repo, places: Iterable[Place], branch: str, g: Git) -> list[tuple[str, str]]:
    """作った・開いたブランチと、元の clone のほかの作業場（linked worktree）のブランチのうち、upstream が別の名前のブランチ（origin/main など）を
    指す物の upstream を外す（タスク 83ef4d）。herdr が origin の既定のブランチを元に worktree を作ると、git の branch.autoSetupMerge の
    既定（true）で upstream が origin/main になり、引数なしの git push がメインブランチに入りうる。前から在る作業場も、次にその
    リポジトリで場所を用意するときに外れる。外すのは誤って付いた設定を正すだけなので、注記にしない（部署を立てるたびに出る行になる）。
    外した [(ブランチ, 外す前の ref)] を返す。"""
    mine = [p.get("branch") for p in places if p.get("linked")]
    return g.drop_stray_upstreams(repo.source, [branch] + mine)


def _no_place(row: BranchRow, branch: str | None) -> str | None:
    """作業場を作らない訳の文。作るなら None。"""
    if row.get("fork"):
        return "fork の PR（head が別のリポジトリ）なので、origin にブランチが無く、作業場を作らない"
    return None if branch else "ブランチが決まっていない"


class _Attempt:
    """場所を用意する 1 回の途中: 返す値（out。ブランチ・場所・結末）と、そこまでの注記（notes）。失敗も出来上がりも、注記を detail に並べて返すので
    1 つに持つ。"""

    def __init__(self, number: int | None, branch: str | None) -> None:
        self.branch = branch
        self.notes: list[str] = []
        self.out: Prepared = {"number": number, "branch": branch, "path": None, "pane": None, "workspace": None,
                    "created": False, "status": "provision_failed", "detail": None}

    def refused(self, detail: str, status: str = "provision_failed") -> Prepared:
        """場所を用意しない訳を detail に書いて返す。"""
        self.out.update({"status": status, "detail": detail})
        return self.out

    def failed(self, error: Exception) -> Prepared:
        """場所を用意する途中の失敗（error）を、それまでの注記と並べて返す。"""
        return self.refused("／".join(self.notes + [str(error)]))

    def created(self, repo: config.Repo, made: Opened) -> Opened:
        """新しく作った作業場 made に、作った印を立てて copy_files を写す。"""
        self.out["created"] = True
        self.notes += _copy(repo, made["path"])
        return made

    def confirm(self, repo: config.Repo, made: Opened, h: Term, g: Git) -> Prepared:
        """作った・開いた場所 made を、herdr の worktree の並びと git から読み戻して、ready にするか、外れを detail に書いて返す。"""
        try:
            seen = find(h.worktrees(repo.source), self.branch)
        except (gitx.GitError, h.Error, OSError) as e:
            return self.failed(e)
        misses = _misses(made, seen, self.branch, g) or ([] if made.get("pane_id") else ["作業場のペインが返らなかった"])
        if misses or seen is None:   # 場所が見えなければ _misses が訳を返している
            return self.refused("／".join(self.notes + misses))
        self.out.update({"path": made["path"], "pane": made["pane_id"], "workspace": seen["workspace"], "status": "ready",
                         "detail": "／".join(self.notes) or None})
        return self.out


def _misses(made: Opened, seen: Place | None, branch: str | None, g: Git) -> list[str]:
    """読み戻した場所（seen。herdr の worktree の並びの 1 件か None）と git が、作った・開いた場所 made と合わない所の並び。"""
    if seen is None or not seen.get("workspace"):
        from ports import term
        return [f"作った後の読み戻しで、ブランチ {branch} の場所の作業場が {term.NAME} に見えない"]
    if not filex.same(seen["path"], made["path"]):
        return [f"作った後の読み戻しで、ブランチ {branch} の場所が {seen['path']}（{made['path']} のはず）"]
    if g.branch(made["path"]) != branch:
        return [f"作った後の読み戻しで、{made['path']} のブランチが {g.branch(made['path'])}（{branch} のはず）"]
    return []


def _open_place(repo: config.Repo, attempt: _Attempt, branch: str, places: Iterable[Place], h: Term) -> Opened:
    """ブランチの作業場を開く（無ければ作る）。herdr の返す作業場。"""
    place = find(places, branch)
    if place is not None:
        return h.open_worktree(repo.source, place["path"], label(repo, branch))
    return attempt.created(repo, h.create_worktree(repo.source, branch, f"origin/{branch}", label(repo, branch)))


def _catch_up(path: str, row: PlaceRow, branch: str, g: Git, notes: list[str]) -> None:
    """作業場 path を origin の head へ fast-forward する。ローカルにしか無い commit が有れば、前に送った head のままのときだけ origin に揃える。"""
    if g.fast_forward(path, branch) != "local_only":
        return
    sent_head = row.get("sent_head")
    if sent_head and g.head_sha(path) == sent_head and g.is_clean(path):
        # ローカルの HEAD が前に送った時の head のまま（ローカルで積んだ commit ではない）で、origin の祖先でなくなった:
        # 作者が force-push した。場所がきれいなら origin に揃える（--keep は未コミットの変更と重なれば断る）
        g.reset_keep(path, branch)
        notes.append(f"ブランチ {branch} は前に送った後に origin で書き換えられていた（force-push）ので、origin の head に揃えた")
    else:
        notes.append(f"ブランチ {branch} にローカルにしか無い commit が有るので、origin の head へ fast-forward しなかった")


def prepare(row: PlaceRow, repo: config.Repo, h: Term, g: Git = gitx) -> Prepared:
    branch = row.get("head")
    attempt = _Attempt(row["number"], branch)
    refused = _no_place(row, branch)
    if refused:
        return attempt.refused(refused)
    assert branch is not None   # ブランチの無い行は _no_place が断る
    try:
        g.fetch(repo.source, branch)
        places = h.worktrees(repo.source)
        if source_holds(places, branch):
            return attempt.refused(f"元の clone {repo.source} がブランチ {branch} を開いている（ブランチを替えない。"
                                "元の clone を別のブランチへ移すか、そこで作業する）", status="branch_busy")
        made = _open_place(repo, attempt, branch, places, h)
        _drop_upstreams(repo, places, branch, g)
        _catch_up(made["path"], row, branch, g, attempt.notes)
    except (gitx.GitError, h.Error, OSError) as e:
        return attempt.failed(e)
    return attempt.confirm(repo, made, h, g)


def prepare_task(row: TaskPlaceRow, repo: config.Repo, default_branch: str | None, h: Term, g: Git = gitx) -> Prepared:
    """サブエージェント（入口の --task）の場所を用意する。row は {head: ブランチ, label: 作業の名前}。PR の場所と同じく、ブランチの場所が在れば開き直し、
    無ければ herdr に作らせる（置き場は herdr の worktrees.directory）。元の clone 自身がそのブランチを開いていれば branch_busy。

    PR と違い、ブランチは origin に無くてよい（作業はこれから始める）。作るときの元は、origin にそのブランチが在れば origin/<ブランチ>、無ければ
    origin の既定のブランチ（default_branch）。ローカルに同じ名前のブランチが在れば、herdr はそれを開く。在る場所は git で動かさない
    （サブエージェントのブランチはローカルで積む物なので、origin へ fast-forward しない）。作業場の名前（herdr の label）は作業の名前にする。"""
    branch, name = row.get("head"), row.get("label")
    attempt = _Attempt(None, branch)
    if not branch:
        return attempt.refused("ブランチが決まっていない")
    try:
        places = h.worktrees(repo.source)
        if source_holds(places, branch):
            return attempt.refused(f"元の clone {repo.source} がブランチ {branch} を開いている（ブランチを替えない。"
                                "元の clone を別のブランチへ移すか、別のブランチの名前で頼む）", status="branch_busy")
        place = find(places, branch)
        if place is None:
            try:
                g.fetch(repo.source, branch)
                base = f"origin/{branch}"
            except gitx.GitError:
                assert default_branch is not None   # 在る場所を開き直す回だけが None を渡し、ここには来ない（deptstart.prepare）
                g.fetch(repo.source, default_branch)
                base = f"origin/{default_branch}"
            made = attempt.created(repo, h.create_worktree(repo.source, branch, base, name))
        else:
            made = h.open_worktree(repo.source, place["path"], name)
        _drop_upstreams(repo, places, branch, g)
    except (gitx.GitError, h.Error, OSError) as e:
        return attempt.failed(e)
    return attempt.confirm(repo, made, h, g)


# 起動し直し（--move・待ち受けの --if-changed）が、前の会話を止める前に断る訳。--task（prepare_task）と同じ道で場所を開くので、そこが断る形を先に見る
NO_BRANCH = "作業場のブランチが決まっていない（detached HEAD）ので移さない（--task と同じ道で起動し直せない）"


def task_blockers(dept: MovedSpot, places: Sequence[Place]) -> str | None:
    """部署を --task と同じ道（prepare_task）で起動し直せない訳の最初の 1 つ（人に見せる字）。起動し直せるなら None。前の会話を止める前に
    呼ぶ（止めてから断られると、戻した会話の始まりの待ち受けがまた起動し直そうとし、止めて戻すのを繰り返す）。窓口（head_office）は
    同じペインで起動し直すので、ブランチに依らず None。places は herdr の worktree の並び（元の clone 自身も入る）。読めないときは空で渡す
    （読めないことでは止めない）。見る形は prepare_task が断る形と同じ 2 つ: ブランチが決まっていない（PR の head を見るレビューの部署など。
    detached HEAD）・元の clone 自身がそのブランチを開いている（これは前は起動に失敗してから分かった。今は止める前に断る）。"""
    if dept.get("head_office"):
        return None
    branch = dept.get("branch")
    if not branch:
        return NO_BRANCH
    if source_holds(places, branch):
        source = next(p["path"] for p in places if not p.get("linked") and p.get("branch") == branch)
        return f"元の clone {source} がブランチ {branch} を開いている（--task と同じ道で起動し直せない）ので移さない"
    return None


# 部署を立てる前のディスクの空きの確かめ（タスク 96620c。2026-11-28 に部署の作業場と一時の置き場で / が埋まった）。
# 要る空き = 残す空き（ROOM_RESERVE）+ 新しく作る worktree に書き出す量（元の clone の HEAD の木の大きさ。読めなければ ROOM_FALLBACK）。
# 残す空きは、立てた後に部署が少しずつ足す依存・build・一時の置き場の分と、OS とほかの会話が書く分で、1 つの部署の作業場の測った
# 大きさ（依存とサブエージェントの作業場を含めて 2.5 GB 前後）の 2 つ分。作業場を新しく作らない回（立っている部署の場所を開き直す
# --task の打ち直し・--move）は確かめない（書き足す量が無く、止めると --move が止めた前の会話を戻す手間だけが増える）
GIB = 1024 ** 3
ROOM_RESERVE = 5 * GIB
ROOM_FALLBACK = int(2.5 * GIB)


def room_need(checkout: int | None) -> int:
    """作業場を新しく作って部署を 1 つ立てるのに要る空き（バイト）。checkout は新しく作る worktree の見積もり（読めなければ None）。"""
    return ROOM_RESERVE + (ROOM_FALLBACK if checkout is None else checkout)


def room_text(free: int, need: int) -> str:
    """空きと要る空きを人に見せる 1 行の中身（GB は 10 億でなく 2 の 30 乗のバイト）。"""
    return f"空き {free / GIB:.1f} GB・要る空き {need / GIB:.1f} GB"


def room_short(free: int | None, need: int) -> str | None:
    """空きが足りなければ止める訳の 1 文。足りる・空きを読めない（free が None）なら None（読めないことでは止めない）。"""
    if free is None or free >= need:
        return None
    return (f"ディスクの空きが足りない（{room_text(free, need)}）。--clean --apply で畳める部署とサブエージェントの作業場を片付けるか、"
            "要らない一時の置き場を消してから頼み直す")


def big_text(rows: Sequence[tuple[str, int]]) -> str:
    """空きが足りずに止めるときに添える、大きい一時の置き場の 1 文。rows は [(会話の名前, バイト)] の大きい順。0.1 GB に届く物が無ければ空。"""
    shown = [f"「{name}」{size / GIB:.1f} GB" for name, size in rows[:3] if size >= GIB / 10]
    return f"。会話の一時の置き場の大きい順: {'・'.join(shown)}（動いている会話の物は、その会話に消すよう頼む）" if shown else ""


def reopen(source: str, path: str, name: str, h: Term) -> tuple[str | None, str | None]:
    """閉じた部署の作業場（ペインを閉じると作業場も閉じる）を herdr に開き直し、(新しいペイン, 作業場) を返す。書く口（herdr の
    作業場）。開けなければ HerdrError。"""
    got = h.open_worktree(source, path, name)
    return got.get("pane_id"), got.get("workspace_id")


def refresh_shape(source: str, g: Git = gitx) -> str | None:
    """部署を立てる前に、会社の形を読む ref（origin の既定のブランチ。origin/HEAD が指す先）だけを origin から取り直す。書く口（ローカルの
    origin/<ブランチ> を動かす）。取り直せなければ注記を返し、ローカルの控えのまま読ませる。origin/HEAD が無ければ何もしない（読む側の
    注記が直し方を出す）。

    作業場を作った後に会社の形を読む並びにしないのは、役の名前の誤りを作業場を作る前に止め、--dry-run でも役の起動の設定を
    出すため。作業場を作るときの fetch（prepare_task）の前に読むので、ここで取り直さないと、別の所でメインブランチの会社の形を変えて
    取っていないとき、起動するときの設定（settings・model）は古い形で決まり、立てた後のフックは新しい形を読む。"""
    ref = g.origin_head(source)
    if not ref:
        return None
    try:
        g.fetch(source, ref.split("/", 1)[1])
    except g.GitError as e:
        return f"origin の既定のブランチを取り直せないので、ローカルの {ref}（最後に取った時の形）で会社の形を読む（{e}）"
    return None


def read_at_start(rel: str) -> bool:
    """リポジトリのルートからの相対のパス rel が、会話が起動するときにしか読まないファイル（chat.STARTUP_DIR の下と、ルートの
    chat.STARTUP_FILES。下のフォルダの CLAUDE.md は、そこを読むときに読まれる）か。"""
    return rel.startswith(chat.STARTUP_DIR) or rel in chat.STARTUP_FILES


def follow_main(path: str, g: Git = gitx) -> MainFollowed:
    """always の部署の作業場（path）のブランチを、origin のメインブランチを取り直してから、その先頭を含むところまで fast-forward する。書く口。
    {"status": current|updated|local_only, "main": メインブランチ, "ahead": メインブランチに無い commit の数,
    "behind": 足りない commit の数, "startup": 進めて替わった、会話が起動するときにしか読まないファイル〔比べられなければ None〕} を返す。
    ブランチにメインブランチに無い commit が在れば（書きかけの作業）、動かさずに local_only（書き換えない。受けた会話が決める）。
    取れない・未コミットの変更と重なって git が断ったときは GitError（変更は消さない）。"""
    top, main, ref, ahead, behind = _lag(path, g)
    head = g.head_sha(top)
    status = g.fast_forward_to(top, ref)
    # 進める前の HEAD を読めなければ（生まれたばかりのブランチなど）、替わったファイルを比べない。進めた後に比べられなければ None
    # （もう進めたので GitError にしない。替わったかが分からない）
    startup: list[str] | None = []
    if status == "updated" and head:
        try:
            startup = [x for x in g.changed_paths(top, head, ".") if read_at_start(x)]
        except g.GitError:
            startup = None
    return {"status": status, "main": main, "ahead": ahead, "behind": behind, "startup": startup}


def lag(path: str, g: Git = gitx) -> MainLag:
    """always の部署の作業場（path）のブランチが、origin のメインブランチからどれだけ遅れているか。origin のメインブランチを取り直す
    （参照だけで、作業場のファイルとブランチは動かさない）。{"main": メインブランチ, "ahead": メインブランチに無い commit の数,
    "behind": 足りない commit の数} を返す。取れなければ GitError。"""
    _, main, _, ahead, behind = _lag(path, g)
    return {"main": main, "ahead": ahead, "behind": behind}


def _lag(path: str, g: Git) -> tuple[str, str, str, int, int]:
    top = g.toplevel(path) or path
    main = g.default_branch(top)
    g.fetch(top, main)
    ref = f"refs/remotes/origin/{main}"
    return top, main, ref, len(g.subjects(top, ref, "HEAD")), len(g.subjects(top, "HEAD", ref))


# 確認の画面（フォルダの信頼など）で止まった起動の印（属性 company.blocked-start。JSON {"pane", "command"}）。--task の起動が blocked で
# 返ったときに書く。後で人が確認に答えて始まった会話の SessionStart のフック（roleseat.take_seat）が、自分を部署の会話として属性に
# 書き、印のペインに attach を打って印を消す。--task が会話の id を書く回も消す（2026-12-06、my_notes のタスク 265241。印が無く、
# 確認に答えた後に始まった会話を誰も属性に書かず、窓にもつながなかった）
BLOCKED_START = "blocked-start"
# 部署の作業場で会話の席を取り合う回（roleseat.take_seat）が持つロックのファイル（作業場の git の場所の下）
START_LOCK = "works-dispatch-start.lock"


def renew_session(attrs: deptattrs.Attrs, sid: str | None) -> dict[str, str | None]:
    """部署の会話の id が変わった（/clear・compact・resume）ときに書く属性。会話の id（company.session）と、裏の会話の短い id
    （company.job。attach に渡す。/clear の後も変わらない）。job の無い前の版の部署は、古い会話の id の頭の 8 字を job にする
    （短い id は最初の会話の id の頭と同じ字だった。2026-10-17 に 2.1.301 で、/clear の後の割り振りの部署で見た）。"""
    old = attrs.session
    job = attrs.job or (old.split("-")[0][:8] if old else None)
    return {"session": sid, **({"job": job} if job else {})}


def copied(office: Mapping[str, str], here: Mapping[str, str], keep: Container[str] = ()) -> dict[str, str | None]:
    """新しく作った worktree の属性（here）のうち、git worktree add が本社から写した物（本社の属性 office と同じ値）を消す、mark に渡す
    値（名前 → None）。keep の名前（これから書く属性）は消さない。git worktree add は、extensions.worktreeConfig のとき、作った元の
    worktree（本社）の config.worktree を新しい worktree に写す（2026-10-16 に git 2.50 と 2.56.0.windows.2 で見た）。本社に --desk が
    書いた窓口の属性が PR の作業場に写って残ると、その場所で起動した PR の会話が役を足すフックから窓口の本文を受け、窓口として振る舞った
    （example-app の PR #1987 の作業場で、自分の居るブランチに部署を立てようとした。my_notes のタスク 3d3ccc）。
    本社の属性に書いた worktree の id（gitx.OWN_ID）が在れば、here は写しを空と読み、写しは mark が丸ごと消す。これは id を書く前の版の
    本社から写った属性のための物（そのうち窓口の属性〔company.pid を持つ〕は、here が空と読む。gitattrs.copy_of）。"""
    return {k: None for k, v in here.items() if k not in keep and office.get(k) == v}


def desk_seat(place: str | None, common: str | None, attrs: deptattrs.Attrs) -> bool:
    """その場所が窓口の席か: 本社（代表の clone。git の場所と共通の場所が同じ）か、--desk だけが書く属性 company.pid（窓口の会話の
    処理の番号）を持つ場所。席の場所では、--desk が書いた会話（company.session）か、その会話の処理の中の会話だけを窓口と見る。
    worktree に本社の属性が写って残っていても（copied の前の版で作った作業場）、その場所の会話を窓口と取り違えない。
    本社でない worktree の窓口の属性は、gitx.worktree_attrs が写しと見て空と読むので、それで読んだ属性ならここには来ない。"""
    if not place or not common:
        return False
    return filex.same(place, common) or bool(attrs.pid)


def mark(path: str, source: str, attrs: Mapping[str, str | None], g: Git = gitx) -> None:
    """部署の属性を、その場所（worktree）の git の設定 company.<名前> に書く。値が None（か空）の属性は、前の回の値が残っていれば消す
    （使い直した場所に、前の回の gh のアカウントや設定の場所が残って効き続けないように）。書けなければ GitError。
    元の clone に extensions.worktreeConfig が無ければ先に入れる（部署ごとの設定は、これが無いと書けない）。
    その場所の属性がほかの worktree から写った物（書いた worktree の id が違う）なら、先に丸ごと消す（gitx.drop_copied_attrs）。"""
    g.enable_worktree_config(source)
    g.drop_copied_attrs(path)
    # 属性を書いた worktree の id も書く。git の worktree add がここから写した物を、読む側（gitx.worktree_attrs）が写しと見分ける。
    # 属性より先に書く（後に書くと、写しの上に書いている間、id の無い属性が前の版の部署に見える）
    own = g.worktree_id(path) if any(attrs.values()) else None
    if own:
        g.set_worktree_attr(path, g.OWN_ID, own)
    for name, value in attrs.items():
        if value:
            g.set_worktree_attr(path, name, value)
        else:
            g.unset_worktree_attr(path, name)


def drop_copies(path: str, g: Git = gitx) -> bool:
    """新しく作った worktree の属性が、ほかの worktree から写った物（書いた worktree の id が違う）なら丸ごと消す（gitx.drop_copied_attrs）。
    mark と違い、元の clone の設定（extensions.worktreeConfig）には触らない。消したら真。書けなければ GitError。"""
    return g.drop_copied_attrs(path)


# 元の clone の .git/info/exclude（commit されない、ローカルだけの無視の決まり。worktree と共有）に足す物
LOCAL_EXCLUDES = (
    chat.LOCAL_SETTINGS,             # 部署の会話が書く許可の記録（会社の形の設計 9.1 で確かめた）。.claude/ を丸ごと隠すと、exclude は
                                     # 全 worktree で共有なので、.claude/ の下に新しく作ったフックの台本などが未追跡に出ず、
                                     # commit し忘れに気づけない（my_notes で見つかった）。Claude Code のローカルのファイルは Claude Code が
                                     # 自分で exclude に足す（# claude-code-runtime の行）
    "__pycache__/",   # 部署が試しに走らせた Python が作る控え。.gitignore の無いリポジトリで、--land と --clean が
                      # 「git に足していないファイルが有る」として止まっていた（まっさらな環境での 4 回目の試しの 7）
)


def hide_claude_dir(source: str, g: Git = gitx) -> list[str]:
    """元の clone の .git/info/exclude に LOCAL_EXCLUDES を足す（無い物だけ）。部署の会話と、部署が走らせたツールが作るローカルだけの
    ファイルを、勤め先のリポジトリの .gitignore を触らずに git status から隠す。結末の語の並び（gitx.exclude の added・already）。"""
    return [g.exclude(source, pattern) for pattern in LOCAL_EXCLUDES]


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import config
    from ports import term
    import jsonio
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--number", type=int, required=True)
    ap.add_argument("--config")
    ap.add_argument("--repo")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    repo = config.pick_repo(config.load(a.config, os.environ), a.repo)
    rows: list[AssignedRow] = jsonio.load(a.plan)["plan"]
    row = next(r for r in rows if r["number"] == a.number and r["outcome"] == "assigned")
    jsonio.dump({"provision": prepare(row, repo, term)}, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
