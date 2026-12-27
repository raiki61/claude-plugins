"""coldread-gate.py の部品: 投稿先の画面。宛先(issue・PR・コメント)を決め、gh で今の会話を取って読み手に渡す画面を組む。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import typing
from collections.abc import Iterable, Sequence
from typing import Any, Literal, Union

from coldread_lib import git_text
from coldread_common import GH_BUDGET, GH_PAGES, GH_TIMEOUT, Target
from coldread_ghargs import after_words, global_flag_width
from coldread_ghview import Comment, compared_files, file_paths, Item, RepoInfo
from coldread_heads import FED_MARK, FED_WORD


# ---- 投稿先の画面 ------------------------------------------------------------
# 返信の読み手は文脈ゼロではない。スレッドへ付く返信は、題・番号・file と行・元の指摘・
# これまでの返信が同じ画面に見えている状態で読まれる。読み手にそれを渡さず本文だけで
# 読ませると、画面に有るもの(相手の名前・PR 番号・相手の印・相手の語)が全部詰まりに出る
# (経緯は冒頭の docstring)。そこで投稿先がスレッドなら gh で画面の中身を取って渡す。
# 新規の PR・issue も読み手は本文だけを見ているのではない。GitHub は本文の周りに題・リポジトリ・
# (PR なら)取り込む先と元のブランチ・変更ファイル・本文が指す #番号 の題を出す(閉じる issue は PR の横に題ごと並ぶ)。
# それを渡さずに読ませると、本文 1 行目の「Closes #660」まで「何の issue か分からない」と止まった
# (2026-10-17 に実測。works-factory の新しい PR 3 本の本文が、合わせて 7 回止まった)。そこで new_item_screen が
# その分だけを組んで渡す。release・gist・discussion の create は今までどおり文脈ゼロ。
# 取れなかったときは文脈ゼロに倒して検査は走らせ、その旨を書き手に伝える。
# 画面の中身は他人の文章なので読み手への指示が混ざりうるが、読み手はツールを持たず(--tools "")、
# 出力は詰まりの有無にしか効かない。
# 読み手(sonnet)は入力が 3〜4 万字でも所要はほぼ変わらない。旧上限(全体 9,000・本文 800・
# 1 コメント 1,500)は #1429 の本文 10,150 字の 8%、相手の返信 4,698 字の 32% しか見せず、
# 画面モードでも文脈ゼロと同じ詰まりが出る形だった(2026-09-07 に実測)
SCREEN_MAX = 40000         # 画面全体の上限(字)。超えたら古いコメントから落とす(末尾=答える相手を残す)
SCREEN_BODY_MAX = 6000     # 1 コメントの上限。最後の 1 件(答える相手)は切らない
SCREEN_ITEM_BODY_MAX = 12000  # PR/issue 本文
SCREEN_HUNK_LINES = 25     # 指摘が付いた行は hunk の末尾なので末尾側を残す
SCREEN_COMMENTS = 30       # PR/issue の会話で見せる直近コメント数の上限
SCREEN_REFS = 8            # 本文とスレッドが参照する #番号 のうち、題を引く数(本文の分を先に)
SCREEN_FILES = 100         # 変更ファイル一覧の上限
SCREEN_BODY_KEEP = 1000    # 予算のために本文を切るとき、最低これだけは残す
SCREEN_CLIP_NOTE = 60      # clip が付ける「以下略」の行ぶんの余白
# gh api の path から投稿先の種別を読む。群 o/r が owner/repo、群 n が番号か ID。
# review コメントへの返信は REST の正式形が pulls/N/comments/ID/replies(PR 番号入り)で、
# 今日の投稿 16 件がこの形だった。PR 番号無しの形も記録に 5 件あるので両方受ける
ViewKind = Literal["pr", "issue"]                    # gh の旗で書いたスレッド(gh pr view・gh issue view で引く)
ItemKind = Literal["item", "issue-comment-edit"]     # gh api のパスで書いたスレッド(gh api で引く)
ReviewKind = Literal["review-reply", "review-edit"]  # gh api のパスで書いた、PR のレビューの指摘のスレッド
_REPO = r"^repos/(?P<o>[^/]+)/(?P<r>[^/]+)/"
API_DEST_RES: tuple[tuple[re.Pattern[str], Union[ItemKind, ReviewKind]], ...] = (
    (re.compile(_REPO + r"pulls/\d+/comments/(?P<n>\d+)/replies$"), "review-reply"),
    (re.compile(_REPO + r"pulls/comments/(?P<n>\d+)/replies$"), "review-reply"),
    (re.compile(_REPO + r"pulls/comments/(?P<n>\d+)$"), "review-edit"),
    (re.compile(_REPO + r"pulls/(?P<n>\d+)/comments$"), "item"),
    (re.compile(_REPO + r"pulls/(?P<n>\d+)/reviews$"), "item"),
    (re.compile(_REPO + r"issues/(?P<n>\d+)/comments$"), "item"),
    (re.compile(_REPO + r"issues/comments/(?P<n>\d+)$"), "issue-comment-edit"),
    (re.compile(_REPO + r"(?:issues|pulls)/(?P<n>\d+)$"), "item"),   # 本文の置き換え(replaces_body)
)
# 非 api 経路で、既に在る PR/issue へ本文を付けるサブコマンド(create は入れない)
PR_THREAD_SUBS = {("pr", "comment"), ("pr", "review"), ("pr", "close"), ("pr", "reopen"),
                  ("pr", "merge"), ("pr", "revert"), ("pr", "edit")}
ISSUE_THREAD_SUBS = {("issue", "comment"), ("issue", "close"), ("issue", "reopen"), ("issue", "edit")}
# 新しく作るもので、GitHub が本文の周りに題などを出すもの(new_item_screen)。値は読み手に示す呼び名
Noun = Literal["PR", "issue"]
NEW_ITEM_SUBS: dict[tuple[str, ...], Noun] = {("pr", "create"): "PR", ("issue", "create"): "issue"}
# その 2 つの旗のうち値を取るもの(gh 2.x の `gh pr create --help`・`gh issue create --help`)。短縮形 → 長い形。
# 値を値として読み飛ばさないと、本文や題の値が「-t…」で始まるだけで別の旗に読める
CREATE_VALUE_FLAGS = {"-a": "--assignee", "-B": "--base", "-b": "--body", "-F": "--body-file", "-H": "--head",
                      "-l": "--label", "-m": "--milestone", "-p": "--project", "-r": "--reviewer",
                      "-T": "--template", "-t": "--title", "-R": "--repo", "--recover": "--recover"}


class Dest(typing.NamedTuple):
    """投稿先の、既に在るスレッド。"""
    kind: Union[ViewKind, ItemKind, ReviewKind]
    repo: str | None   # owner/repo。書いていなければ None(gh が走る場所のリポジトリ)
    ref: str | None    # 番号・URL・ブランチ・コメントの ID。書いていなければ None(今のブランチの PR)


class BudgetExhausted(RuntimeError):
    """画面取得の時間予算を使い切った。参照番号の題引きはこれで止め、有る分の画面で読ませる。"""


class Screen:
    """1 回の画面取得。gh の呼び出しを合計の時間予算で縛る(超えたら例外→文脈ゼロへ倒す)。"""

    def __init__(self, cwd: str | None) -> None:
        self.cwd = cwd if cwd and os.path.isdir(cwd) else None
        self.deadline = time.time() + GH_BUDGET
        self.refs_got = 0   # referenced_lines が題を取れた番号の数
        self.cut: list[str] = []   # GH_PAGES ページで辿り切れなかった一覧(画面に「取っていない」と書く。黙って切らない)

    def gh(self, gh_argv: list[str]) -> str:
        """gh を読み取りで呼び、stdout を返す。失敗は例外。"""
        left = self.deadline - time.time()
        if left <= 0:
            raise BudgetExhausted("画面取得の時間予算 %ds を使い切った" % GH_BUDGET)
        timeout = min(GH_TIMEOUT, left)
        override = os.environ.get("COLDREAD_GH_CMD")
        if override:
            proc = subprocess.run(["sh", "-c", override, "gh", *gh_argv],
                                  capture_output=True, encoding="utf-8", timeout=timeout, cwd=self.cwd)
        else:
            gh_bin = shutil.which("gh")
            if not gh_bin:
                raise RuntimeError("gh が PATH に無い")
            proc = subprocess.run([gh_bin, *gh_argv], capture_output=True, encoding="utf-8",
                                  timeout=timeout, cwd=self.cwd)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "gh failed").strip()[:150])
        return proc.stdout

    def json(self, gh_argv: list[str]) -> Any:
        """gh の答えの JSON。形は coldread_ghview で直して使う。"""
        return json.loads(self.gh(gh_argv))

    def pages(self, path: str) -> list[Any]:
        """一覧の endpoint を 100 件ずつ最大 GH_PAGES ページ辿る。100 件未満のページで止まる。"""
        out: list[Any] = []
        for page in range(1, GH_PAGES + 1):
            chunk = self.json(["api", "%s?per_page=100&page=%d" % (path, page)])
            out.extend(chunk)
            if len(chunk) < 100:
                break
        else:
            self.cut.append(path)
        return out

    def cut_lines(self) -> list[str]:
        return ["[注: コメントが %d 件を超え、それより新しい分は取っていない]" % (GH_PAGES * 100)] if self.cut else []


def flag_value(args: Sequence[str], short: str, long: str) -> str | None:
    """値を取る旗(-X 値・-X値・--xx 値・--xx=値)の値。無ければ None。"""
    for i, tok in enumerate(args):
        if tok in (short, long) and i + 1 < len(args):
            return args[i + 1]
        for f in (short, long):
            if tok.startswith(f + "="):
                return tok[len(f) + 1:]
        if tok.startswith(short) and tok != short and not tok.startswith("--"):
            return tok[len(short):]
    return None


def repo_flag(args: Sequence[str]) -> str | None:
    """-R/--repo の値。無ければ None(gh はカレントの git remote を使う)。"""
    return flag_value(args, "-R", "--repo")


def positional_after(args: list[str], sub: tuple[str, ...]) -> str | None:
    """サブコマンド語より後ろの最初の位置引数(番号・URL・ブランチ)。無ければ None。

    旗の値は位置引数と見ない。「旗の直後の語は値」と読むので、値を取らない旗(--web 等)の直後に
    番号が来る形は取りこぼして None になる(gh が今のブランチの PR に解決するのと同じ倒れ方)。
    """
    i, after_flag = after_words(args, len(sub)), False
    while i < len(args):
        tok = args[i]
        width = global_flag_width(tok)
        if width:
            i += width
            continue
        if tok.startswith("-") and tok != "-":
            after_flag = "=" not in tok  # --旗=値 は値込みなので次の語は位置引数
        elif after_flag:
            after_flag = False  # 直前の旗の値
        elif not tok.startswith("__HEREDOC"):
            return tok
        i += 1
    return None


def _api_path(sub: tuple[str, ...] | None) -> str | None:
    """gh api の宛先のパス(ホストと ? 以降を落とした物)。api でなければ None。"""
    if not sub or sub[0] != "api" or len(sub) < 2:
        return None
    return re.sub(r"^[a-z+]+://[^/]+", "", sub[1]).lstrip("/").split("?", 1)[0]


# 本文を送ると、PR・issue の本文そのものを置き換える呼び出し。これらの本文候補は本文の旗の値だけなので、
# 読む本文はいつも新しい本文になる
BODY_EDIT_SUBS = {("pr", "edit"), ("issue", "edit")}
_ITEM_BODY_RE = re.compile(_REPO + r"(?:issues|pulls)/(?P<n>\d+)$")


def replaces_body(sub: tuple[str, ...] | None) -> bool:
    """sub が PR・issue の本文を置き換える呼び出しか(gh pr edit・gh issue edit・gh api …/issues/N・…/pulls/N)。"""
    path = _api_path(sub)
    return sub in BODY_EDIT_SUBS if path is None else bool(_ITEM_BODY_RE.match(path))


def destination(args: list[str], sub: tuple[str, ...]) -> Dest | None:
    """投稿先が既に在るスレッドならその Dest。新規作成等は None。"""
    if not sub:
        return None
    if sub[0] == "api":
        return _api_thread(_api_path(sub) or "")
    kind: ViewKind | None = "pr" if sub in PR_THREAD_SUBS else "issue" if sub in ISSUE_THREAD_SUBS else None
    if kind is None:
        return None
    dest = Dest(kind, repo_flag(args), positional_after(args, sub))
    # xargs・find が差し込む番号(`xargs -I{} gh pr comment {}`)は、どのスレッドか決まらない(画面を引かない)
    return None if any(FED_WORD in (x or "") or FED_MARK in (x or "") for x in (dest.repo, dest.ref)) else dest


def _api_thread(path: str) -> Dest | None:
    """gh api の宛先のパスが既に在るスレッドなら、destination の答え。でなければ None。"""
    for rx, kind in API_DEST_RES:
        m = rx.match(path)
        if m:
            return Dest(kind, m.group(1) + "/" + m.group(2), m.group(3))
    return None


def target_label(sub: tuple[str, ...] | None, dest: Dest | None) -> Target:
    """log に残す投稿先の綴り。スレッドなら 種別:repo:番号、新規作成ならサブコマンド、不明なら -。"""
    if dest:
        kind, repo, ref = dest
        return Target("%s:%s:%s" % (kind, repo or "cwd", ref or "current"))
    return Target(":".join(sub) if sub else "-")


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…(以下略。全 %d 字)" % len(text)


REF_RE = re.compile(r"(?<![\w/])#(\d{1,7})\b")


def referenced_numbers(texts: Iterable[str | None], own: str | None) -> list[str]:
    """本文とスレッドが参照する #番号(自分の番号を除く。出た順で上限 SCREEN_REFS。本文の分を先に置く)。"""
    out: list[str] = []
    for text in texts:
        for m in REF_RE.finditer(text or ""):
            n = m.group(1)
            if n != own and n not in out:
                out.append(n)
                if len(out) == SCREEN_REFS:
                    return out
    return out


def files_lines(files: list[str]) -> list[str]:
    files = files[:SCREEN_FILES]
    return ["[変更ファイル %d 件]" % len(files)] + files if files else []


def comment_label(label: str, t: Comment) -> str:
    return "[%s] %s(%s):" % (label, t.login, t.created[:10])


def comment_blocks(label: str, ts: Sequence[Comment]) -> list[list[str]]:
    """コメントのブロック列(古い順)。最後の 1 件(答える相手)は切らない——書き手はそれに逐条で答えている。"""
    return [[comment_label(label, t), clip(t.body, SCREEN_MAX if i == len(ts) - 1 else SCREEN_BODY_MAX)]
            for i, t in enumerate(ts)]


def referenced_lines(g: Screen, repo: str, nums: Iterable[str], label: str = "[本文とスレッドが参照している番号]") -> list[str]:
    """参照されている番号の題と状態。1 件ずつ取り、取れない番号は取れなかったと書く。予算切れなら有る分で止める。"""
    lines, got = [], 0
    for n in nums:
        try:
            it = Item.of(g.json(["api", "repos/%s/issues/%s" % (repo, n)]))
        except (BudgetExhausted, subprocess.TimeoutExpired):
            break
        except Exception:
            # 画面の材料なので止めずに続けるが、黙って飛ばさない(読み手が「無い番号」と「取れなかった番号」を分けられる)
            lines.append("#%s(題を取れなかった)" % n)
            continue
        got += 1
        lines.append("#%s「%s」(%s)" % (n, it.title, it.state))
    g.refs_got = got
    return [label] + lines if lines else []


def assemble(head: list[str], body: str, comments: list[list[str]], tail: list[str]) -> str:
    """画面を組む。head と body は必ず残す(body は PR/issue 本文か、review スレッドの元の指摘)。
    comments は古い順のブロックで、予算を超えたら古い方から落とす(末尾=最新=答える相手を残す)。
    それでも超えれば body を切り、最後に全体を切る。旧版は組んだ後に末尾を切っていて、本文を長く
    見せるほど最新の返信が落ちる形だった。"""
    dropped = 0

    def text() -> str:
        omitted = ["…(古いコメント %d 件は省略)" % dropped] if dropped else []
        return "\n".join(head + [body] + omitted + [line for c in comments for line in c] + tail)

    while len(text()) > SCREEN_MAX and len(comments) > 1:
        comments, dropped = comments[1:], dropped + 1
    over = len(text()) - SCREEN_MAX
    if over > 0 and len(body) - over >= SCREEN_BODY_KEEP:
        body = clip(body, len(body) - over - SCREEN_CLIP_NOTE)
    return clip(text(), SCREEN_MAX)


class _Thread(typing.NamedTuple):
    """画面に出す PR・issue 1 件と、その会話。"""
    item: Item
    is_pr: bool
    repo: str | None          # owner/repo。分からなければ None(題は「このリポジトリ」で出し、参照番号の題は引かない)
    number: str
    files: list[str]          # 変更ファイルのパス
    comments: list[Comment]   # 古い順


def _thread_by_api(g: Screen, kind: ItemKind, repo: str, ref: str) -> _Thread:
    """gh api の宛先(issue・PR の番号か、直すコメントの ID)の _Thread。直すコメントは comments から除く(新しい本文が置き換える)。"""
    skip = None
    if kind == "issue-comment-edit":
        c = Comment.of(g.json(["api", "repos/%s/issues/comments/%s" % (repo, ref)]))
        ref, skip = c.thread_number(), c.id
    # PR も issues 経由で取れる(state・draft・pull_request.merged_at も載るので pulls/N は要らない)
    item = Item.of(g.json(["api", "repos/%s/issues/%s" % (repo, ref)]))
    comments = [t for t in map(Comment.of, g.pages("repos/%s/issues/%s/comments" % (repo, ref))) if skip is None or t.id != skip]
    files = g.json(["api", "repos/%s/pulls/%s/files?per_page=%d" % (repo, ref, SCREEN_FILES)]) if item.is_pr else []
    return _Thread(item, item.is_pr, repo, ref, file_paths(files), comments)


def _thread_by_view(g: Screen, kind: ViewKind, repo: str | None, ref: str | None) -> _Thread:
    """gh pr / issue の宛先の _Thread。番号・URL・ブランチの解決は gh 自身に任せる。"""
    argv: list[str] = [kind, "view"] + ([ref] if ref else []) + (["-R", repo] if repo else [])
    fields = "number,title,body,comments,url,state" + (",isDraft,files" if kind == "pr" else "")
    item = Item.of(g.json(argv + ["--json", fields]))
    where = re.sub(r"^https?://[^/]+/", "", item.url).split("/pull/")[0].split("/issues/")[0] or None
    return _Thread(item, kind == "pr", where, item.number, item.files, item.comments)


def screen_for(dest: Dest, cwd: str | None, body: str = "", replaces: bool = False) -> str:
    """投稿先の画面に既に見えているものを、読み手に渡す文章にして返す。取れなければ例外。
    body は投稿する本文——その中の #番号 の題を引くために見る。replaces は、body が PR・issue の本文を置き換える
    (replaces_body)。そのときは古い本文を画面に置かない(直す当のコメントを外す review-edit と同じ。古い本文を
    「画面に見えている」と渡すと、新しい本文から落とした定義を読み手が古い本文で補ってしまう)。"""
    g = Screen(cwd)
    if dest.kind in ("pr", "issue"):
        thread = _thread_by_view(g, dest.kind, dest.repo, dest.ref)
    elif dest.repo is None or dest.ref is None:
        raise RuntimeError("gh api の宛先のリポジトリか番号が分からない")
    elif dest.kind in ("review-reply", "review-edit"):
        return _review_screen(g, dest.kind, dest.repo, dest.ref, body)
    else:
        thread = _thread_by_api(g, dest.kind, dest.repo, dest.ref)
    item = thread.item
    head = ["%s #%s「%s」(%s、%s)" % ("PR" if thread.is_pr else "issue", thread.number, item.title,
                                  thread.repo or "このリポジトリ", item.state)]
    old = "" if replaces else item.body
    head += g.cut_lines() + files_lines(thread.files) + ([] if replaces else ["[本文]"])
    nums = referenced_numbers([body, old] + [t.body for t in thread.comments], thread.number)
    return assemble(head, clip(old, SCREEN_ITEM_BODY_MAX),
                    comment_blocks("これまでのコメント", thread.comments[-SCREEN_COMMENTS:]),
                    referenced_lines(g, thread.repo, nums) if thread.repo else [])


def _review_screen(g: Screen, kind: ReviewKind, repo: str, ref: str, body: str) -> str:
    """screen_for の、PR のレビューの指摘(ref はコメントの番号)への返信と直し。元の指摘に連なるスレッドの画面を返す。"""
    c = Comment.of(g.json(["api", "repos/%s/pulls/comments/%s" % (repo, ref)]))
    root_id = c.reply_to or c.id
    num = c.thread_number()
    pr = Item.of(g.json(["api", "repos/%s/pulls/%s" % (repo, num)]))
    # 同じ元の指摘に連なるものだけ。一覧に元の指摘が無ければ(ページの外)、直接取った c を元の指摘として置く
    thread = [t for t in map(Comment.of, g.pages("repos/%s/pulls/%s/comments" % (repo, num)))
              if t.id == root_id or t.reply_to == root_id]
    if not any(t.id == root_id for t in thread) and c.id == root_id:
        thread.insert(0, c)
    if kind == "review-edit":
        thread = [t for t in thread if t.id != c.id]  # 直す当のコメントは新本文が置き換える
    thread.sort(key=lambda t: t.created)
    head = ["PR #%s「%s」(%s、%s)の file %s の %s 行目に付いた指摘のスレッド" % (num, pr.title, repo, pr.state, c.path, c.line)]
    hunk = c.hunk.splitlines()
    if hunk:
        head += ["[指摘が付いた差分の末尾]"] + hunk[-SCREEN_HUNK_LINES:]
    head += g.cut_lines()
    # 元の指摘は body の位置に置いて落とさず、返信だけを予算で落とす対象にする
    root, replies = thread[:1], thread[1:]
    root_text = ""
    if root:
        head.append(comment_label("元の指摘", root[0]))
        root_text = clip(root[0].body, SCREEN_BODY_MAX if replies else SCREEN_MAX)
    nums = referenced_numbers([body] + [t.body for t in thread], num)
    return assemble(head, root_text, comment_blocks("これまでの返信", replies), referenced_lines(g, repo, nums))


class CreateFlags(typing.NamedTuple):
    """gh pr/issue create の旗のうち、画面に使う物(無い旗は None)。"""
    title: str | None
    repo: str | None
    base: str | None
    head: str | None
    draft: bool


def create_flags(args: list[str], sub: tuple[str, ...]) -> CreateFlags:
    """gh pr/issue create の旗を読む。サブコマンド語より後ろだけを見る。"""
    out: dict[str, str | None] = {}   # 長い形 → 値(値を取らない旗は None)
    longs = set(CREATE_VALUE_FLAGS.values())
    i = after_words(args, len(sub))
    while i < len(args):
        tok = args[i]
        if tok in CREATE_VALUE_FLAGS or tok in longs:
            i += 1   # 値は次の語
            if i < len(args):
                out[CREATE_VALUE_FLAGS.get(tok, tok)] = args[i]
        elif tok.startswith("-"):
            name, val = _joined_flag(tok)
            out[name] = val
        i += 1
    title, repo, base, head = map(out.get, ("--title", "--repo", "--base", "--head"))
    return CreateFlags(title, repo, base, head, "-d" in out or "--draft" in out)


def _joined_flag(tok: str) -> tuple[str, str | None]:
    """create_flags の、値が次の語でない旗の語 → (長い形, 値)。`--title=x`・`-tx`・`-t=x` は値を、ほかの旗は None を返す。"""
    if tok.startswith("--"):
        name, eq, val = tok.partition("=")
        return name, val if eq else None
    if tok[:2] in CREATE_VALUE_FLAGS:
        return CREATE_VALUE_FLAGS[tok[:2]], tok[2:].removeprefix("=")
    return tok, None


def _pr_branch_lines(g: Screen, flags: CreateFlags, repo: str | None, default_branch: str | None, lines: list[str], missed: list[str]) -> None:
    """新しく作る PR の、取り込む先と元のブランチの行と変更ファイルの一覧を lines に足す。取れなかった物は missed に足す。
    取り込む先は -B、無ければ既定のブランチ default_branch。元は -H、無ければ g.cwd の今のブランチ。"""
    base, head = flags.base or default_branch, flags.head
    if not head and g.cwd:
        out = git_text(["rev-parse", "--abbrev-ref", "HEAD"], g.cwd)
        head = out.strip() if out else None
        head = None if head == "HEAD" else head  # ブランチの無い状態(detached)では gh もブランチを決められない
    if base and head:
        lines.append("[取り込む先 ← 元のブランチ] %s ← %s" % (base, head))
    try:
        if not (repo and base and head):
            raise RuntimeError("比べるブランチが分からない")
        lines += files_lines(compared_files(g.json(["api", "repos/%s/compare/%s...%s" % (repo, base, head)])))
    except Exception:
        missed.append("変更ファイルの一覧")


def new_item_screen(sub: tuple[str, ...], args: list[str], cwd: str | None, body: str) -> tuple[str | None, list[str]]:
    """新しく作る PR/issue を開いた読み手に、GitHub が本文の周りに出すものを返す (画面の文, 取れなかった物)。
    題・-R・-B・-H はコマンドから読み、省かれた分(リポジトリ・既定のブランチ・今のブランチ)は gh と git で引く。
    cwd はその gh が走る場所で、決まらない(None)ときは cwd に頼る引き方(リポジトリ・今のブランチ)をしない——
    `cd 別の場所 && gh pr create` で、フックの場所のブランチの中身を画面として渡さないため。
    1 つ取れなくても残りで組む。何も組めなければ画面は None(文脈ゼロで読む)。"""
    g = Screen(cwd)
    missed: list[str] = []
    flags = create_flags(args, sub)
    title, repo = flags.title, flags.repo
    default_branch = None
    try:
        if not (repo or g.cwd):
            raise RuntimeError("gh が走る場所が分からない")
        info = RepoInfo.of(g.json(["repo", "view"] + ([repo] if repo else []) + ["--json", "nameWithOwner,defaultBranchRef"]))
        repo, default_branch = info.name or repo, info.default_branch
    except Exception:
        if not repo:
            missed.append("リポジトリ")
    draft = sub == ("pr", "create") and flags.draft
    lines = ["新しい %s%s(%s%s)" % (NEW_ITEM_SUBS[sub], "「%s」" % title if title else "",
                                  repo or "このリポジトリ", "、draft" if draft else "")]
    if sub == ("pr", "create"):
        _pr_branch_lines(g, flags, repo, default_branch, lines, missed)
    nums = referenced_numbers([title, body], None)
    if nums:
        refs = referenced_lines(g, repo, nums, "[本文が参照している番号]") if repo else []
        if not refs or not g.refs_got:
            missed.append("本文が参照している番号の題")
        lines += refs
    return ("\n".join(lines) if len(lines) > 1 or title or repo else None), missed
