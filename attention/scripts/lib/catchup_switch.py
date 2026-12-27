"""/catchup の --switch。該当ブランチへ切り替える（git switch と、その 1 本の git fetch）。切り替えないときは理由
（未コミットの変更・merge の途中・別の worktree に checkout 済みなど）を行にする。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import os

import filetree
from kit import gitremote, localgit
import catchup_fetch


# 並行作業から戻るとき、会話の位置と一緒にローカルのブランチも失われている。--switch を付けると、該当ブランチ
# （PR は head のブランチ、issue は名前に番号を持つローカルのブランチが 1 本のとき）へ git switch で切り替える。
#
# PR のブランチがローカルになければ、origin からその元を 1 本だけ fetch して git switch -c で作って切り替える（実測: ローカルに
# ないブランチで「gh pr checkout で取れる」と案内して止まり、戻るツールなのに戻れなかった）。作る名前と元は
# gh pr checkout と同じ——同じリポジトリの PR は refs/heads/<head> を origin/<head> に取って追跡させ、fork の
# PR は refs/pull/N/head を取って <head>（head が base の既定ブランチ名なら <fork の owner>/<head>）に作り、
# branch.<名前>.remote / merge を gh と同じ値にする。ローカルにあるブランチは fetch でも動かさない（更新するのは
# origin/<head> の追跡 ref だけ。pull・merge・stash・commit・gh pr checkout はしない）。ローカルの origin/<head> の
# ref を見るだけで作らないのは、fetch していない ref は古いから（--no-guess もそのため）。issue は origin を
# 探さない（番号で origin のブランチを選ぶのは当て推量）。fetch は端末に認証を聞かない（GIT_TERMINAL_PROMPT=0）
# ので、認証が要る origin では固まらず失敗して理由が行に出る。
#
# 追跡ファイルに未コミットの変更があれば切り替えない。git は衝突しない限り黙って持ち越す（実測: exit 0 で
# ` M a.txt` が次のブランチに付いて来る）ので、別のブランチに commit する事故の元になる。未追跡だけなら切り替える
# （git は失われる変更を作らない。衝突すれば拒む）。ignored のファイルは git 自身に守らせる
# （--no-overwrite-ignore。既定は警告なしに置き換え、git のどこにも残らない）。
#
# 成否は git の終了コードでなく前後のブランチ名で決める——post-checkout hook が非 0 を返すと終了コードも
# 非 0 だが HEAD は既に切り替えている。
#
# fork の PR は名前だけでは切り替えない——fork の head が trunk / main のような名前で来るのは普通で、名前一致で
# 切り替えると別物のブランチに「居る」と申告する。ローカルのブランチが PR の head の commit を含むときだけ切り替える
# （gh pr checkout で取ったブランチは head の commit を持っているので通る）。逆向き（ローカルの先端が head の
# 先祖）は見ない——fork の head は base から切られているのでローカルの main が先祖になり、head が main の
# fork PR でローカルの main に切り替えてしまう（実測）。gh pr checkout は fork の head が base の既定ブランチと
# 同名のとき <fork の owner>/<head> の名前で取るので、その名前を先に探す。
#
# 切り替える前に merge / rebase / cherry-pick の途中でないことを git の印（MERGE_HEAD 等）で見る。衝突を解決し
# 終えた merge は普通の staged 変更に見え、「commit か stash」と助言すると stash が MERGE_HEAD を消す。

STDERR_LINES = 4  # git の言い分を出す行数。拒否文の 1 行目は総称で、邪魔している path は 2 行目以降
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
# ローカルにないブランチの元を 1 本 fetch するのに待つ秒数。fetch は殺しても ref を書きかけにしない（ref は転送の
# 最後にまとめて更新される）ので、switch と違って timeout を付ける
FETCH_TIMEOUT = 120
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0"}  # 認証を端末に聞かず失敗する（stdin は閉じてあるが git は /dev/tty で聞く）


def local_branches(cwd=None):
    """(ローカルのブランチ名 → それを checkout している worktree の path（していなければ ""）, 今のブランチ名
    （detached なら ""）)。読めなければ (None, None)。for-each-ref 1 回で全部取る。
    %(refname:short) は同名のタグがあると heads/x になる（実測）ので、%(refname) から refs/heads/ を剥ぐ。"""
    out = localgit.git("for-each-ref", "--format=%(HEAD)\t%(refname)\t%(worktreepath)",
                        "refs/heads/", cwd=cwd)
    if out is None:
        return None, None
    found, current = {}, ""
    for line in out.splitlines():
        mark, ref, path = (line.split("\t") + ["", ""])[:3]
        if not ref.startswith("refs/heads/"):
            continue
        name = ref[len("refs/heads/"):]
        found[name] = path.strip()
        if mark == "*":
            current = name
    return found, current


def issue_branch(num, branches):
    """issue の切り替える先。名前に番号を持つローカルのブランチが 1 本のときだけ（this の解決と同じ規則の逆向き。
    0 本・2 本以上なら切り替えない）。戻り値は (名前 or None, 切り替えない理由)。"""
    hits = sorted(b for b in branches if catchup_fetch.branch_number(b) == num)
    if len(hits) == 1:
        return hits[0], ""
    if not hits:
        return None, f"名前に #{num} を持つローカルのブランチはない"
    return None, (f"名前に #{num} を持つローカルのブランチが {len(hits)} 本ある（{', '.join(hits)}）。"
                  "どれかを選んで手で git switch する")


def contains_head(branch, oid, cwd=None):
    """ローカルの branch が commit oid を含む（先端かその先祖）か。True／False／None（oid をローカルに持っていない）。"""
    if not localgit.has_commit(oid, cwd):
        return None
    return localgit.git("merge-base", "--is-ancestor", oid, f"refs/heads/{branch}", cwd=cwd) is not None


def in_progress(top):
    """merge / rebase / cherry-pick / revert の途中か。git が置く印の有無で見る（git 1 回）。読めなければ None。"""
    out = localgit.git("rev-parse", *(a for n in IN_PROGRESS for a in ("--git-path", n)), cwd=top)
    if out is None:
        return None
    return any(os.path.exists(os.path.join(top, p)) for p in out.splitlines() if p)


def tree_blocker(text, nxt):
    """git status --porcelain -z の出力から、切り替えるのを止める理由と未追跡の件数を返す。(理由 or None, 未追跡の数)。
    text が None（読めない・timeout）なら止める——空と同じに扱うと、状態を測れないまま切り替える（fail-open）。
    nxt は片付けた後の一手。ローカルにあるブランチなら git switch <名前> だが、origin から作るブランチはまだない
    （git switch は失敗するか、古い追跡 ref から DWIM で作る）ので、呼び手が「もう一度 /catchup」を渡す。"""
    if text is None:
        return "ローカルの状態が読めないので切り替えない", 0
    rows = filetree.porcelain_records(text)
    tracked = [r for r in rows if r[0] != "??"]
    untracked = len(rows) - len(tracked)
    if tracked:
        return (f"追跡ファイルに未コミットの変更 {len(tracked)} 件があるので切り替えない（git は持ち越せるが、"
                f"別のブランチに commit する事故になるので止めた。自分の編集か確かめてから commit か stash → "
                f"{nxt}）"), untracked
    return None, untracked


def switch_blocker(top, target, worktree, nxt):
    """切り替える直前にローカルを見て、止める理由（なければ None）と未追跡の件数を返す。理由は「ブランチ <名前>: 」の
    後ろに置く形。安い判定から順に見て、最後が git status（worktree は for-each-ref で既に取れている）。"""
    if worktree:
        if os.path.isdir(worktree):
            return f"別の worktree に checkout 済み: {worktree}（そこで続ける）", 0
        return (f"worktree {worktree} に checkout 済みだが、その dir がない"
                f"（git worktree prune → git switch {target} で切り替えられる）"), 0
    busy = in_progress(top)
    if busy is None:
        return "ローカルの状態が読めないので切り替えない", 0
    if busy:
        return ("merge / rebase / cherry-pick / revert の途中なので切り替えない"
                "（終えるか --quit で止める。別に取るなら git worktree add）"), 0
    # submodule の変更は switch がそのまま持ち越すので数えない
    return tree_blocker(localgit.git("status", "--porcelain", "-z", "--ignore-submodules=all", cwd=top), nxt)


def git_notes(err, failed=False):
    """git switch の stderr から、行に添える言い分。成功なら Switched to 以外（置き去りの commit・origin より
    遅れ・hook の出力）、失敗なら拒否文を Please / Aborting の手前まで（1 行目は総称で、邪魔している path は
    2 行目以降）。どちらも STDERR_LINES 行まで。"""
    notes = [ln.rstrip() for ln in err.splitlines() if ln.strip() and not ln.startswith("Switched to")]
    if failed:
        notes = notes[:next((i for i, n in enumerate(notes) if n.startswith(("Please", "Aborting"))),
                            len(notes))]
    return notes[:STDERR_LINES]


def pull_ref(num):
    """PR の head を GitHub が置く ref。fetch する元であり、branch.<ブランチ>.merge に書く値でもある——
    2 つが食い違うと追跡先が壊れるので、同じ 1 か所から取る。"""
    return f"refs/pull/{num}/head"


def pr_branch_names(head_ref, fork, default):
    """PR の head をローカルで探す名前の列と、どれもないときに作る名前（決められないなら None）。gh pr checkout と
    同じ——fork の PR は前に gh が付けた <fork の owner>/<head> も探すが、作るのは <head>。head が base の
    既定ブランチ名（main など）なら素の <head> は使わない（ローカルの main は base 側のブランチで fork の main とは
    別物。gh もその名前では作らない）ので <fork の owner>/<head> を作り、消えた fork でそれがなければ
    作る名前がない。"""
    if not fork:
        return [head_ref], head_ref
    prefixed = [f"{fork.split('/', 1)[0]}/{head_ref}"] if fork != catchup_fetch.GONE else []
    if default and head_ref == default:
        return prefixed, (prefixed[0] if prefixed else None)
    return prefixed + [head_ref], head_ref


def fetch_source(top, num, node, fork):
    """ローカルにない PR のブランチの元を origin から 1 本だけ fetch する。戻り値は (switch -c の元, 失敗の行の列)。
    同じリポジトリの PR は refs/heads/<head> を origin/<head> へ（ブランチはそれを追跡する）、fork の PR は
    refs/pull/N/head を FETCH_HEAD へ取り、その commit の oid を元にする（FETCH_HEAD は worktree に 1 つの
    file で、他のセッションの fetch が書き換えるので名前では使わない）。"""
    head_ref = node.get("headRefName")
    spec = pull_ref(num) if fork else f"+refs/heads/{head_ref}:refs/remotes/origin/{head_ref}"
    rc, _, err = localgit.run("fetch", "--no-tags", "origin", spec, cwd=top, timeout=FETCH_TIMEOUT,
                               env=NO_PROMPT)
    if rc is None:
        return None, [f"origin から取れなかった（{err}）"]
    if rc != 0:
        if "couldn't find remote ref" in err:
            if fork:
                return None, [f"origin に {pull_ref(num)} がない（origin は GitHub の base リポジトリか）"]
            gone = {"MERGED": "PR は merge 済みで、ブランチは削除済み", "CLOSED": "PR は close 済みで、ブランチは削除済み"
                    }.get(node.get("state"), "PR は open のままブランチだけが消えている")
            return None, [f"ローカルになく、origin にももうない（{gone}）。中身は git fetch origin "
                          f"{pull_ref(num)} → git switch -c {head_ref} FETCH_HEAD で取れる"]
        return None, ["origin から取れなかった（git fetch が失敗）", *git_notes(err, failed=True)]
    if not fork:
        # 完全名で渡す。短縮名 origin/<head> はローカルに同名のブランチかタグがあると ambiguous で拒まれる（実測）
        return f"refs/remotes/origin/{head_ref}", []
    oid = (localgit.git("rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}", cwd=top) or "").strip()
    if not oid:
        return None, [f"origin から取った {pull_ref(num)} の commit が読めない"]
    return oid, []


def track_fork(top, branch, num, node, fork, origin):
    """fork の PR から作ったブランチの追跡先を gh pr checkout と同じにする——PR が maintainer の push を許していれば
    fork の URL の refs/heads/<head>（pull も push もそこへ）、そうでなければ origin の refs/pull/N/head（pull は
    効き、push は上流名が違うので git が拒む）。書けなかった key を返す。"""
    remote, merge = "origin", pull_ref(num)
    if node.get("maintainerCanModify") and fork != catchup_fetch.GONE:
        remote, merge = gitremote.swap_repo(origin, fork), f"refs/heads/{node.get('headRefName')}"
    return [k for k, v in (("remote", remote), ("pushRemote", remote), ("merge", merge))
            if localgit.git("config", f"branch.{branch}.{k}", v, cwd=top) is None]


def branch_state(cwd=None):
    """(ルート, ローカルのブランチの一覧, 今のブランチ)。ルートがなければ (None, None, None)。"""
    top = localgit.repo_top(cwd)
    # ブランチの一覧と今のブランチは同じ for-each-ref 1 回で取る。一覧が読めなかったときだけ、位置を単独で聞く
    branches, cur = local_branches(top) if top else (None, None)
    if top and branches is None:
        cur = localgit.current_branch(top)
    return top, branches, cur


def where_now(top, cur):
    """切り替えなかった行の末尾に添える、今の位置。"""
    return ("ローカルに git の checkout がない" if not top
            else "ローカルの位置は読めない" if cur is None
            else f"ローカルは {cur or 'detached HEAD'} のまま")


def git_switch(top, target, args):
    """git switch を打つ。戻り値は (target に切り替えられたか, 終了コード, stderr)。成否は前後のブランチ名で決める。"""
    # 書く操作は timeout で殺さない——途中で殺すと HEAD は元のまま file だけ書き換わり、index.lock が残る
    # （実測: smudge filter に sleep を仕込んで 15 秒で殺した）
    rc, _, err = localgit.run("switch", "--no-guess", "--no-overwrite-ignore", *args, cwd=top, timeout=None)
    moved = localgit.current_branch(top) == target
    if moved:
        # プロセスの cwd の階層が切り替えた先のブランチにないと消え、以後の cwd なしの git が全部落ちる
        # （render_local が「持っていない」「変更なし」と嘘を出す）。ルートに寄せる
        try:
            os.getcwd()
        except FileNotFoundError:
            os.chdir(top)
    return moved, rc, err


def moved_line(head, cur, untracked):
    line = head + f"{cur or '（detached）'} から切り替えた"
    return line + (f"（未追跡 {untracked} 件は持ち越した）" if untracked else "")


def switch_branch(owner, name, num, node, cwd=None):
    """--switch のとき、該当ブランチへ git switch で切り替える。PR のブランチがローカルになければ origin から取って作る。
    戻り値は (見出しに足す行, 居るブランチ名 or None)。居る＝切り替えた、または既に居た（末尾にローカルのセクションを
    出す）。切り替えない理由は行に書く——黙って何もしないことはない。"""
    is_pr = node["__typename"] == "PullRequest"
    top, branches, cur = branch_state(cwd)

    def stay(lines):
        """切り替えなかった行。今どこに居るかを 1 行目の末尾に必ず添える——ないと読む手が推測で書く（実測: 別の
        ブランチに居るのに「ローカルは main のまま」と報告した）。位置を書くのはここだけで、判定の側は理由だけを返す。"""
        return [lines[0] + f"（{where_now(top, cur)}）", *lines[1:]], None

    if not top:
        return stay(["ブランチ: 切り替えない"])
    url = gitremote.origin_url(top)
    fork, refusal = _origin_side(node, owner, name, url, is_pr)
    if refusal:
        return stay([refusal])
    if branches is None:
        return stay(["ブランチ: ローカルのブランチ一覧が読めないので切り替えない"])
    who = "" if not fork else (catchup_fetch.GONE if fork == catchup_fetch.GONE else f"fork {fork}")
    target, fresh, why = _target_branch(node, num, branches, fork, who, is_pr)
    if target is None:
        return stay([why])
    label = f"ブランチ {target}: "
    if fork and not fresh:
        refusal = _stale_fork_branch(target, num, node, top, who, label)
        if refusal:
            return stay([refusal])
    if cur == target:
        return [label + "既にチェックアウトしている"], target
    # 片付けた後の一手。origin から作るブランチはまだないので git switch では取れない
    nxt = f"もう一度 /catchup {num}（機械が origin から取って作る）" if fresh else f"git switch {target}"
    block, untracked = switch_blocker(top, target, branches.get(target), nxt)
    if block:
        return stay([label + block])
    lines, moved = _switch(top, cur, url, num, node, fork, who, target, fresh, untracked)
    return (lines, target) if moved else stay(lines)


def _origin_side(node, owner, name, url, is_pr):
    """origin がどちらのリポジトリかを見る。戻り値は (PR の head が別の fork ならその名前 or None, 切り替えない訳の行 or None)。"""
    fork = catchup_fetch.fork_of(node, owner, name) if is_pr else None
    # 三角 workflow（origin が自分の fork で、PR の head がその fork）ならローカルは head の側。名前一致でよく、
    # ローカルになければ同じリポジトリの PR と同じく origin の refs/heads/<head> から作る
    on_fork = bool(fork) and fork != catchup_fetch.GONE and gitremote.origin_is(url, *fork.split("/", 1))
    if not on_fork and not gitremote.origin_is(url, owner, name):
        return fork, f"ブランチ: ローカルの origin が {owner}/{name} でない（{url or 'origin がない'}）ので切り替えない"
    return (None if on_fork else fork), None


def _stale_fork_branch(target, num, node, top, who, label):
    """fork の PR で、既にあるローカルの target が PR の head を含まなければ、切り替えない訳の行。含めば None。"""
    has = contains_head(target, catchup_fetch.head_oid(node), top)
    if has:
        return None
    why = ("とは照合できない（PR の head の commit をローカルに持っていない）" if has is None
           else "は PR の head の commit を含まない（別物か、head より古い）")
    return (label + f"{who} のブランチ。ローカルの {target} {why}ので切り替えない。"
            f"gh pr checkout {num} で取り直せる")


def _target_branch(node, num, branches, fork, who, is_pr):
    """切り替える先のブランチ。戻り値は (名前 or None, origin から取って作るか, 決められない訳の行)。
    PR は番号では探さない——別のブランチに切り替えるのは危ない。名前は gh pr checkout と同じ。"""
    if not is_pr:
        target, why = issue_branch(num, branches)
        return target, False, (None if target is not None else f"ブランチ: {why}")
    head_ref = node.get("headRefName")
    names, make = pr_branch_names(head_ref, fork, catchup_fetch.default_branch(node))
    target = next((n for n in names if n in branches), None)
    if target is not None:
        return target, False, None
    if make is None:
        return None, False, (f"ブランチ {head_ref}: {who} の PR で head が既定ブランチ名なので、作る名前を決められない"
                             f"（git fetch origin {pull_ref(num)} → git switch -c <名前> FETCH_HEAD で取る）")
    return make, True, None  # ローカルになく、origin から取って作る


def _switch(top, cur, url, num, node, fork, who, target, fresh, untracked):
    """守りを全部通った後で切り替える（fresh なら origin から取って作る）。戻り値は (行, 切り替えたか)。"""
    label = f"ブランチ {target}: "
    head_ref = node.get("headRefName")
    if fresh:
        # guard を全部通ってから fetch する——止まるツリーのために origin を叩かない
        src, fail = fetch_source(top, num, node, fork)
        if fail:
            return [label + fail[0], *("    " + n for n in fail[1:])], False
        args = ("-c", target, "--", src) if fork else ("--track", "-c", target, "--", src)
        # fork の側は「）」で閉じるので、続く「から」の前に空白を置かない
        whence = f"PR の head（origin の {pull_ref(num)}。{who}）" if fork else f"origin/{head_ref} "
        made = f"ローカルになかったので {whence}から作って "
    else:
        args, made = ("--", target), ""
    moved, rc, err = git_switch(top, target, args)
    if moved:
        notes = git_notes(err)
        if fork and fresh:
            failed_keys = track_fork(top, target, num, node, fork, url)
            if failed_keys:
                notes.append(f"追跡先を書けなかった（branch.{target}.{' / '.join(failed_keys)}）")
        return [moved_line(label + made, cur, untracked), *("    " + n for n in notes)], True
    verb, refused = (("作れなかった", "（origin からは取れたが git switch -c が拒んだ）") if fresh
                     else ("切り替えられなかった", "（git switch が拒んだ）"))
    if rc is None:
        return [label + f"{verb}（{err}）"], False
    return [label + verb + refused, *("    " + n for n in git_notes(err, failed=True))], False


def switch_to_branch(name, cwd=None):
    """ブランチ名で呼ばれたとき、そのブランチへ git switch で切り替える（仕様の原則 1）。ローカルになく origin にだけ有れば
    origin/<name> を追跡するブランチを作って切り替える。止まる条件は PR のブランチと同じ（switch_blocker）。戻り値は
    (見出しに足す行, 切り替えた・既に居たか)。"""
    top, branches, cur = branch_state(cwd)

    def stay(text):
        return [text + f"（{where_now(top, cur)}）"], False
    if not top:
        return stay("ブランチ: 切り替えない")
    if branches is None:
        return stay("ブランチ: ローカルのブランチ一覧が読めないので切り替えない")
    label = f"ブランチ {name}: "
    if cur == name:
        return [label + "既にチェックアウトしている"], True
    fresh = name not in branches
    block, untracked = switch_blocker(top, name, branches.get(name), f"git switch {name}")
    if block:
        return stay(label + block)
    args = ("--track", "-c", name, "--", f"origin/{name}") if fresh else ("--", name)
    moved, rc, err = git_switch(top, name, args)
    if moved:
        made = f"ローカルになかったので origin/{name} から作って " if fresh else ""
        return [moved_line(label + made, cur, untracked), *("    " + n for n in git_notes(err))], True
    if rc is None:
        return stay(label + f"切り替えられなかった（{err}）")
    return stay(label + ("作れなかった（origin には有るが git switch -c が拒んだ）" if fresh
                         else "切り替えられなかった（git switch が拒んだ）"))
