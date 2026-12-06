"""git への口。dispatch で git を呼ぶのはこの 1 か所だけ。

作業場は元の clone の git worktree（作る・消すは herdr の口。herdr.py）。worktree は中身（objects・refs・stash）を元の clone と
共有するので、手元の作業の判定は「その worktree の HEAD とそのブランチ」に絞る（ほかのブランチや元の clone の作業を数えない）。

部署の属性（役・アカウント・依頼元など）は、部署（worktree）ごとの git の設定 `company.<名前>` に置く（worktree_attrs・
enable_worktree_config・set_worktree_attr）。値は元の clone の `.git/worktrees/<部署>/config.worktree` に入り、ほかの部署と元の clone に
混ざらず、commit されず、`git worktree remove` で一緒に消える（会社の形の設計 4.2）。

書く関数は fetch・fast_forward・fast_forward_to・reset_always・drop_stray_upstreams・delete_branch・enable_worktree_config・set_worktree_attr・unset_worktree_attr・exclude と、
メインブランチに入れる（取り込みのコマンド）ための push・drop_remote・advance_branch・add_detached・remove_detached・commit_all と、メインブランチが先に
進んだブランチをリベースするための rebase・rebase_continue・rebase_abort・add_path・push_rebased で、
呼んでよいノードはチェック（tests/fences.py の D4 の表 WRITES）が構文木で見る。
"""

import codecs
import json
import os
import re
import subprocess
import time

import filex

# git@host:o/r.git・ssh://git@host/o/r.git・https://host/o/r(.git)・手元のパス（Windows では C:\…\o\r.git）の末尾 2 つを OWNER/NAME として取る
_REPO = re.compile(r"[:/\\]([^/:\\]+)[/\\]([^/\\]+?)(?:\.git)?[/\\]?$")


def _default_runner(argv, env=None):
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


class GitError(Exception):
    pass


class AttrError(GitError):
    """git の設定に入れた属性の値（JSON）が読めない。書き足す道は、読めないまま空として上書きせずに止める。"""


def _git(cwd, args, runner):
    p = runner(["git", "-C", cwd, *args])
    return p.stdout.strip() if p.returncode == 0 else None


def branch(cwd, runner=_default_runner):
    """今のブランチの名前。ブランチに居ない（detached）・git でない時は None。"""
    return _git(cwd, ["branch", "--show-current"], runner) or None


def is_clean(cwd, runner=_default_runner):
    """未コミットの変更も、git にまだ足していない新しいファイルも無いか。読めない時は、汚れているとみなす（消さない側に倒す）。

    .gitignore に当たるファイル（.env.local など、写し元から作り直せる手元だけのファイル）は数えない。
    """
    out = _git(cwd, ["status", "--porcelain"], runner)
    return out == ""


def origin_repo(cwd, runner=_default_runner):
    """origin の OWNER/NAME。origin が無い・git でない時は None。"""
    url = _git(cwd, ["remote", "get-url", "origin"], runner)
    m = _REPO.search(url) if url else None
    return f"{m.group(1)}/{m.group(2)}" if m else None


def origin_url(cwd, runner=_default_runner):
    """origin の URL そのもの。無ければ None。"""
    return _git(cwd, ["remote", "get-url", "origin"], runner)


def _must(argv, runner):
    p = runner(argv)
    if p.returncode != 0:
        raise GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def fetch(cwd, branch, runner=_default_runner):
    """origin のそのブランチだけを取り、origin/<ブランチ> を今の head に揃える（git fetch の、決まった remote のブランチを取る時の
    remote-tracking のブランチの更新）。origin にブランチが無ければ GitError。書く口。"""
    _must(["git", "-C", cwd, "fetch", "--quiet", "origin", branch], runner)


def _is_ancestor(cwd, a, b, runner):
    return runner(["git", "-C", cwd, "merge-base", "--is-ancestor", a, b]).returncode == 0


def fast_forward(cwd, branch, runner=_default_runner):
    """そのブランチを開いている worktree（cwd）で、手元のブランチが origin/<ブランチ> の祖先なら fast-forward だけする。書く口。
    current（もう同じ）・updated（fast-forward した）・local_only（手元にしか無い commit が有るので動かさない）のどれか。
    未コミットの変更と重なって git が断れば GitError（変更は消さない）。"""
    if _git(cwd, ["rev-parse", "HEAD"], runner) == _git(cwd, ["rev-parse", f"refs/remotes/origin/{branch}"], runner):
        return "current"
    if not _is_ancestor(cwd, "HEAD", f"refs/remotes/origin/{branch}", runner):
        return "local_only"
    _must(["git", "-C", cwd, "merge", "--ff-only", "--quiet", f"refs/remotes/origin/{branch}"], runner)
    return "updated"


def fast_forward_to(cwd, ref, runner=_default_runner):
    """worktree（cwd）の今のブランチを、ref（例 refs/remotes/origin/main）の先頭を含むところまで fast-forward だけする。書く口。
    current（もう ref の先頭を含む）・updated（fast-forward した）・local_only（ref に無い commit が有るので動かさない）のどれか。
    未コミットの変更と重なって git が断れば GitError（変更は消さない）。ref が読めなければ GitError。"""
    if not _git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner):
        raise GitError(f"{cwd}: {ref} が無い")
    if _is_ancestor(cwd, ref, "HEAD", runner):
        return "current"
    if not _is_ancestor(cwd, "HEAD", ref, runner):
        return "local_only"
    _must(["git", "-C", cwd, "merge", "--ff-only", "--quiet", ref], runner)
    return "updated"


def reset_keep(cwd, branch, runner=_default_runner):
    """そのブランチを開いている worktree（cwd）を、origin/<ブランチ> へ `git reset --keep` で揃える。書く口。
    作者が force-push して、手元の HEAD が origin の祖先でなくなったときだけ使う（呼ぶ側が、HEAD が前に送った時の head と同じで、
    場所がきれいなことを確かめてから）。--keep は、未コミットの変更と重なるなら git が断る（変更は消さない）。"""
    _must(["git", "-C", cwd, "reset", "--quiet", "--keep", f"refs/remotes/origin/{branch}"], runner)


def is_main_worktree(cwd, runner=_default_runner):
    """cwd が、linked worktree でなく本体の checkout か（`git rev-parse` の git-dir と git-common-dir が同じ）。読めなければ None。"""
    out = _git(cwd, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"], runner)
    lines = (out or "").splitlines()
    if len(lines) != 2:
        return None
    return os.path.realpath(lines[0]) == os.path.realpath(lines[1])


def head_sha(cwd, runner=_default_runner):
    """その worktree の HEAD の commit。読めなければ None。"""
    return _git(cwd, ["rev-parse", "HEAD"], runner) or None


def delete_branch(source, branch, expected_sha, runner=_default_runner):
    """元の clone の手元のブランチを消す。先頭が expected_sha（PR の head）と同じときだけ消す。書く口。
    deleted・moved（先頭が違うので消さない）・absent（もう無い）のどれか。どこかの worktree が開いているブランチは git が断る（GitError）。"""
    now = _git(source, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], runner)
    if not now:
        return "absent"
    if now != expected_sha:
        return "moved"
    _must(["git", "-C", source, "branch", "--quiet", "-D", branch], runner)
    return "deleted"


def drop_stray_upstreams(source, branches, runner=_default_runner):
    """手元のブランチ（branches）のうち、upstream（git の設定 branch.<名前>.merge）が別の名前のブランチ（origin/main など）を指す物の
    upstream を外す（git branch --unset-upstream）。書く口。外したブランチと、外す前に指していた ref の [(ブランチ, ref)] を返す。

    git の worktree add -b <ブランチ> <場所> origin/main は、branch.autoSetupMerge の既定（true）で、新しいブランチの upstream を
    origin/main にする（https://git-scm.com/docs/git-config#Documentation/git-config.txt-branchautoSetupMerge ）。そのまま引数なしの
    git push を、push.default が upstream の設定で打つと、部署のブランチが main に入る（https://git-scm.com/docs/git-config#Documentation/git-config.txt-pushdefault 。
    既定の simple は名前の違う push を断るので、今は入らない）。外した後は、同じ名前の origin のブランチだけを upstream に持つ形
    （autoSetupMerge の simple と同じ）になる。同じ名前のブランチを指す upstream（PR のブランチの origin/<ブランチ>）は残す。
    設定を読めなければ外さない（空を返す）。1 つ外せなくても、ほかは外す（外せた物だけを返す）。"""
    raw = _git(source, ["config", "-z", "--get-regexp", r"^branch\..*\.merge$"], runner)
    merges = {}
    for item in (raw or "").split("\0"):
        key, _, value = item.partition("\n")
        if key.startswith("branch.") and key.endswith(".merge"):
            merges[key[len("branch."):-len(".merge")]] = value
    dropped = []
    for b in dict.fromkeys(x for x in branches if x):
        ref = merges.get(b)
        if ref and ref != f"refs/heads/{b}" and _git(source, ["branch", "--unset-upstream", b], runner) is not None:
            dropped.append((b, ref))
    return dropped


def stashed(cwd, branch, runner=_default_runner):
    """そのブランチの上で作った stash が有るか。stash は worktree の間で共有なので、stash の記録の「WIP on <ブランチ>:」「On <ブランチ>:」で絞る。
    読めない時は、有るとみなす（消さない側に倒す）。"""
    out = _git(cwd, ["stash", "list", "--format=%gs"], runner)
    if out is None:
        return True
    return any(line.startswith((f"WIP on {branch}: ", f"On {branch}: ")) for line in out.splitlines())


# HEAD の reflog の 1 行（reflog show --date=unix --format=%gd%x09%gs）のうち、ブランチを替えた行（git checkout・git switch が書く）
_CHECKOUT = re.compile(r"^HEAD@\{(\d+)\}\tcheckout: moving from (\S+) to (\S+)$")


def visited_branches(cwd, runner=_default_runner):
    """その worktree の HEAD が居たことのあるブランチ → 最後にそこへ移った・そこから移った時刻（unix 秒）。HEAD の reflog は worktree ごとの
    記録（.git/worktrees/<id>/logs/HEAD）で、ブランチを替えた行の、移る前と移った先の名前を取る（ブランチに居なかった間の commit の id も
    混ざるが、PR のブランチの名前とは当たらない）。reflog が無い・読めないときは空（reflog の行は git gc が既定で 90 日〔指す commit がどこからも辿れない行は 30 日〕で消し、core.logAllRefUpdates が
    false なら書かれない）。"""
    out = _git(cwd, ["reflog", "show", "--date=unix", "--format=%gd%x09%gs", "HEAD", "--"], runner)
    got = {}
    for line in (out or "").splitlines():
        m = _CHECKOUT.match(line)
        if m:
            at = int(m.group(1))
            for name in m.group(2, 3):
                got[name] = max(got.get(name, 0), at)
    return got


def unpushed(cwd, runner=_default_runner, landed=None):
    """その worktree に、手元にしか無い作業があるか。読めない時は、有るとみなす（消さない側に倒す）。

    HEAD の上の、どの remote のブランチにも入っていない commit（ブランチに乗っていない HEAD も同じ）と、今のブランチの上で作った stash を数える。
    ほかのブランチ（元の clone のブランチなど）は数えない。worktree はブランチと stash を元の clone と共有するため。
    landed（引数なしで呼ぶ関数）が真を返せば、その commit は数えない（マージ済みの PR に入った commit は GitHub に残る。マージの後に head の
    ブランチが消され、手元の origin/<ブランチ> の控えも fetch --prune で消えると、remote のどのブランチにも入っていない形になる）。
    """
    out = _git(cwd, ["rev-list", "-n", "1", "HEAD", "--not", "--remotes"], runner)
    if out is None or out != "" and not (landed and landed()):
        return True
    return stashed(cwd, branch(cwd, runner) or "(no branch)", runner)


def ignored_files(cwd, runner=_default_runner):
    """git が追わないファイル（.gitignore に当たるもの）。丸ごと無視したフォルダ（node_modules など）は中を数えない。"""
    out = _git(cwd, ["ls-files", "--others", "--ignored", "--exclude-standard", "--directory"], runner)
    return sorted(line for line in (out or "").splitlines() if line and not line.endswith("/"))


def common_dir(cwd, runner=_default_runner):
    """cwd の属するリポジトリの共通の .git の場所（linked worktree でも元の clone の .git）。git でなければ None。"""
    out = _git(cwd, ["rev-parse", "--path-format=absolute", "--git-common-dir"], runner)
    return os.path.normpath(out) if out else None


def git_dir(cwd, runner=_default_runner):
    """cwd の worktree の .git の場所（linked worktree なら元の clone の .git/worktrees/<名前>）。commit されず、git worktree remove で
    消える。git でなければ None。"""
    out = _git(cwd, ["rev-parse", "--path-format=absolute", "--git-dir"], runner)
    return os.path.normpath(out) if out else None


def toplevel(cwd, runner=_default_runner):
    """cwd の worktree のルート。git でなければ None。"""
    out = _git(cwd, ["rev-parse", "--show-toplevel"], runner)
    return os.path.normpath(out) if out else None


def root_of(common):
    """共通の .git の場所から、元の clone のルート。ふつうは .git の親。bare など .git で終わらなければ、その場所そのもの。"""
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


ATTR = "company."
# 部署の寿命（属性 company.lifecycle の値）。always の部署は片付けで畳まず、畳む部署はタスクを済ませたら畳む（会社の形の設計 4.10 の 1）
PERSISTENT, EPHEMERAL = "persistent", "ephemeral"


# 属性を書いた worktree の id（git の worktree の管理の場所 .git/worktrees/<id> の <id>。本社〔代表の clone〕は "."）。部署の属性を
# 書くとき（provision.mark）に一緒に書き、読むとき（worktree_attrs）に、git が値を読んだ config.worktree のパスから分かる worktree の id と違えば写しとみて空として読む
OWN_ID = "worktree-id"
MAIN_ID = "."
# --desk だけが本社に書く属性（窓口の会話の処理の番号）。--desk はブランチの worktree で止まる（reorg.desk）ので、本社でない worktree に
# 在れば、本社から写ったか前の版が残した物
DESK_ONLY = "pid"


def _id_of(admin):
    """worktree の管理の場所（git の git-dir）から、その worktree の id。管理の場所の中に commondir（共通の場所を指すファイル）が
    在るのは linked の worktree だけで、本社の .git には無い。"""
    return os.path.basename(os.path.normpath(admin)) if os.path.isfile(os.path.join(admin, "commondir")) else MAIN_ID


def worktree_id(cwd, runner=_default_runner):
    """その worktree の id（OWN_ID に書く値）。読めなければ None。"""
    admin = _git(cwd, ["rev-parse", "--absolute-git-dir"], runner)
    return _id_of(admin) if admin else None


def _read_attrs(cwd, runner):
    """その worktree の company.* を ({名前: 値}, 値を読んだ config.worktree のパスから分かる worktree の id) で。パスは --show-origin（linked の worktree なら
    絶対のパスの .git/worktrees/<id>/config.worktree、本社なら -C で中のフォルダを指しても相対のパスの .git/config.worktree）から。
    読めなければ ({}, None)。
    -z で読む（1 件は「file:パス NUL 鍵 改行 値 NUL」。-z 無しの「鍵 空白 値 改行」は、改行を含む値〔--wait の訳など〕で次の行を別の鍵と読む）。"""
    p = runner(["git", "-C", cwd, "config", "--worktree", "--show-origin", "-z", "--get-regexp", r"^company\."])
    attrs = {}
    origin = None
    items = (p.stdout or "").split("\0") if p.returncode == 0 else []
    for where, item in zip(items[0::2], items[1::2]):
        origin = origin or where
        key, _, value = item.partition("\n")
        if key.startswith(ATTR):
            attrs[key[len(ATTR):]] = value
    if not (origin and origin.startswith("file:")):
        return attrs, None
    here = origin[len("file:"):]
    return attrs, _id_of(os.path.dirname(here)) if os.path.isabs(here) else MAIN_ID


def _copy_of(attrs, here):
    """読んだ属性が、ほかの worktree から git の worktree add で写った物か: 書いた worktree の id OWN_ID が、値を読んだ config.worktree の
    worktree の id と違うか、本社でない worktree の窓口の属性（DESK_ONLY を持つ）で id が無い。id を書く前の版の本社から写った窓口の属性が、
    guided-resolver の本社でない worktree 2 か所に残っていた。処理の番号が使い回されると、そこで起きた会話が --desk の会話と同じ処理と
    見られて窓口の席に座りうる（my_notes のタスク 20261019-210027-55dd62）。id の在る物は読む（前の版で立てた部署に、本社から写った
    DESK_ONLY だけが残ることがある。部署の属性を書くたびに id も書くので、部署は id を持つ）。"""
    if here is None:
        return False
    if attrs.get(OWN_ID):
        return attrs[OWN_ID] != here
    return here != MAIN_ID and bool(attrs.get(DESK_ONLY))


def worktree_attrs(cwd, runner=_default_runner, copies=False):
    """その worktree の git の設定 company.<名前> を {名前: 値} で（名前は git が小文字にそろえる）。
    extensions.worktreeConfig が入っていない・属性が無い・読めないときは空。
    属性の worktree の id（OWN_ID）が値を読んだ config.worktree の worktree の id と違えば、git の worktree add が別の worktree の属性を写した物なので、空として
    読む（copies が真なら、写しもそのまま返す。写しを消す側〔add_detached〕が使う）。git は extensions.worktreeConfig のとき、作った
    元の worktree の config.worktree を新しい worktree に写す。部署が自分の作業場から試しの一時の worktree を切ると、部署の属性が全部
    そのまま載り、名前で部署を探す --move・--ask・--land が「同じ名前の部署が 2 つ以上ある」で止まった（2026-10-19、説明書の部署の
    value-rules を回す一時の worktree。タスク番号 7d0ac0）。id を書く前の版で書いた属性（OWN_ID が無い）は今までどおり読む（窓口の属性は除く。_copy_of）。
    返す属性に OWN_ID は含めない。"""
    return shape_attrs(*_read_attrs(cwd, runner), copies=copies)


def shape_attrs(attrs, here, copies=False):
    """読んだ属性（{名前: 値}、値を読んだ config.worktree の worktree の id）を、worktree_attrs の返す形にする（写しを空と読む・OWN_ID を外す）。
    git を起動しない（試験の git の偽物も同じ決め方で読む）。"""
    attrs = dict(attrs)
    if not copies and _copy_of(attrs, here):
        return {}
    attrs.pop(OWN_ID, None)   # 読む側だけが見る印なので、呼ぶ側には渡さない（属性を写し直す --reorg などが、ほかの場所の id を書かない）
    return attrs


def former_names(attrs, strict=False):
    """部署の前の名前の並び（属性 company.former-names。--reorg と --desk が名前を替えたときに JSON の並びで書く）。
    読めない（JSON でない・空でない文字列の並びでない）とき、strict なら AttrError（書き足す道が、空として上書きして前の名前を
    消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.get("former-names") or "[]"
    try:
        got = json.loads(raw)
        ok = isinstance(got, list) and all(isinstance(n, str) and n for n in got)
    except ValueError:
        ok = False
    if ok:
        return got
    why = f"部署 {attrs.get('name') or '?'} の属性 company.former-names が空でない文字列の JSON の並びでない（{raw[:120]}）"
    if strict:
        raise AttrError(why + "。git config --worktree company.former-names で直してから打ち直す")
    filex.warn(f"注記: {why}。前の名前は無いものとして読んだ")
    return []


INHERITED = "inherited"   # 部署の属性: --handover で継いだ物の JSON の並び。1 件は {id, from, names〔宛先の並び〕, place, session, since, desk}


def inherited(attrs):
    """部署の属性 company.inherited の並び（継いだ物）。読めない物は標準エラーに知らせて外す。"""
    raw = attrs.get(INHERITED) or "[]"
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if not isinstance(got, list):
        filex.warn(f"注記: 部署 {attrs.get('name') or '?'} の属性 company.{INHERITED} が JSON の並びでない（{raw[:120]}）。継いだ物は無いものとして読んだ")
        return []
    return [x for x in got if isinstance(x, dict) and isinstance(x.get("names"), list) and isinstance(x.get("since"), int)]


def inherited_since(attrs):
    """待ち受けに渡す {宛先: 位置}: 継いだ宛先は、ログのその位置より後の行だけを自分宛てと見る。同じ宛先を 2 度継いだら後の位置。"""
    out = {}
    for x in inherited(attrs):
        for to in x["names"]:
            if isinstance(to, str):
                out[to] = max(out.get(to, 0), x["since"])
    return out


def inherited_names(attrs):
    """継いだ名前（会社を外した物）の並び。"""
    return list(dict.fromkeys(to.partition("/")[2] or to for x in inherited(attrs) for to in x["names"] if isinstance(to, str)))


def inherited_desk(attrs):
    """本社の窓口を継いだ部署か（継いだ物のどれかが desk）。"""
    return any(x.get("desk") for x in inherited(attrs))


def untracked(cwd, runner=_default_runner):
    """git にまだ足していないファイルの集合（cwd の worktree のルートからの相対。.gitignore に当たる物は入れない）。読めなければ GitError。"""
    out = _must(["git", "-C", cwd, "ls-files", "--others", "--exclude-standard", "-z"], runner)
    return {x for x in out.split("\0") if x}


def enable_worktree_config(source, runner=_default_runner):
    """元の clone に extensions.worktreeConfig = true を入れる（部署ごとの設定を使う前提）。書く口。
    already（もう入っている）・enabled（入れた）のどちらか。git の文書は、入れる前に共通の設定の core.bare と core.worktree を
    元の clone の config.worktree へ移すよう求めている。そのどちらかが共通の設定に在れば入れずに GitError（移すのは持ち主）。"""
    if (_git(source, ["config", "--local", "--type=bool", "--get", "extensions.worktreeConfig"], runner) or "") == "true":
        _rerere(source, runner)
        return "already"
    moved = [k for k in ("core.bare", "core.worktree")
             if _git(source, ["config", "--local", "--get", k], runner) not in (None, "false")]
    if moved:
        raise GitError(f"{source} の共通の設定に {', '.join(moved)} が有るので extensions.worktreeConfig を入れない"
                       "（git help worktree の CONFIGURATION FILE のセクションのとおり、先に元の clone の config.worktree へ移す）")
    _rerere(source, runner)
    _must(["git", "-C", source, "config", "--local", "extensions.worktreeConfig", "true"], runner)
    return "enabled"


def _rerere(source, runner):
    """前に手で解いたぶつかりを git に覚えさせる（--land のリベースが使い直す。git rerere）。持ち主がどこか（local・global・
    system）に値を書いていれば替えない。"""
    for key in ("rerere.enabled", "rerere.autoUpdate"):
        if _git(source, ["config", "--get", key], runner) is None:
            _git(source, ["config", "--local", key, "true"], runner)


def exclude(source, pattern, runner=_default_runner):
    """元の clone の .git/info/exclude（commit されない、手元だけの無視の決まり。worktree と共有）に pattern の行が無ければ足す。書く口。
    added（足した）・already（もう有る）。勤め先のリポジトリの .gitignore を触らずに、Claude Code が作る .claude/ を隠すのに使う。"""
    common = common_dir(source, runner)
    if not common:
        raise GitError(f"{source} が git でない")
    path = os.path.join(common, "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    if pattern in (line.strip() for line in text.splitlines()):
        return "already"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(("" if not text or text.endswith("\n") else "\n") + pattern + "\n")
    return "added"


def is_merged(cwd, target, runner=_default_runner):
    """その場所の HEAD が target（例: refs/remotes/origin/main）の祖先か。読めなければ偽（消さない側に倒す）。squash でマージした PR の
    ブランチは祖先にならない。部署のブランチが入ったかは endings.landed で見る（マージ済みの PR も見る）。"""
    return _is_ancestor(cwd, "HEAD", target, runner)


# 部署の属性を書く git config が、ほかの処理の書いている間の鍵（config.worktree.lock）で断ったときに打ち直す回数と間（秒）。部署を
# 立てた直後は、起動した会話のフック（待ち受けなど）が同じ config.worktree に書き、--task が会話の id を書くのとぶつかる。git config は
# 鍵を待たずに「could not lock config file」で断る（2026-10-20、works-factory：PIN を作り直し後の main へ上げる。company.session が
# 書かれず、--done も --retire も断った）
CONFIG_LOCKED = "could not lock config file"
CONFIG_TRIES = 20
CONFIG_PAUSE = 0.1


def _config_write(argv, runner, ok=(0,), pause=time.sleep):
    """設定を書く git config を打ち、鍵で断られたら打ち直す（最初の 1 回を含めて CONFIG_TRIES 回まで打つ）。ok の外の終了の値なら GitError。"""
    for i in range(CONFIG_TRIES):
        p = runner(argv, env={**os.environ, "LC_ALL": "C"})   # 断りの文を英語で読む（訳された git でも鍵と見分ける）
        if p.returncode in ok or CONFIG_LOCKED not in (p.stderr or "") or i == CONFIG_TRIES - 1:
            break
        pause(CONFIG_PAUSE)
    if p.returncode not in ok:
        raise GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def unset_worktree_attr(cwd, name, runner=_default_runner):
    """その worktree の git の設定 company.<名前> を消す。書く口。もともと無ければ何もしない（git config は終了の値 5 を返す）。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", "--unset", f"{ATTR}{name}"], runner, ok=(0, 5))


def drop_copied_attrs(cwd, runner=_default_runner):
    """その worktree の company.* が、ほかの worktree から写った物（worktree_attrs が空と読む物）なら、丸ごと消す。書く口。
    消したら真。写しの上に属性を書くと、書いた id が写しの残りまでこの worktree の物に見せる（provision.mark が書く前に呼ぶ）。"""
    if not _copy_of(*_read_attrs(cwd, runner)):
        return False
    _config_write(["git", "-C", cwd, "config", "--worktree", "--remove-section", "company"], runner)
    return True


def set_worktree_attr(cwd, name, value, runner=_default_runner):
    """その worktree の git の設定 company.<名前> に値を書く（同じ値なら同じ結果）。書く口。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", f"{ATTR}{name}", value], runner)


# メインブランチに入れる（取り込みのコマンド --land。nodes/land.py と nodes/bump.py）ための口


def rev(cwd, ref, runner=_default_runner):
    """ref の commit。無ければ None。"""
    return _git(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], runner) or None


def is_ancestor(cwd, a, b, runner=_default_runner):
    """a が b の祖先（同じ commit も含む）か。読めなければ偽。"""
    return _is_ancestor(cwd, a, b, runner)


def applied_in(cwd, sha, upstream, runner=_default_runner):
    """sha が upstream に入っているか: sha が upstream の祖先か、upstream に無い sha の側の commit（upstream..sha）が全部、同じ差分の
    commit として upstream に入っている（git cherry upstream sha の行が全部 -。rebase・cherry-pick で入ったブランチ）。
    git cherry は merge の commit を数えない（merge で足した中身が upstream に無くても - だけになる）ので、upstream..sha に merge の
    commit が有れば偽。git cherry の同じ差分の見分け（patch-id）は空白の違いを見ないので、空白だけ違えて入れた commit も入ったとみなす
    （upstream に在る版が残る）。読めなければ偽（消さない側に倒す）。https://git-scm.com/docs/git-cherry ・https://git-scm.com/docs/git-patch-id"""
    if _is_ancestor(cwd, sha, upstream, runner):
        return True
    merges = _git(cwd, ["rev-list", "--merges", f"{upstream}..{sha}", "--"], runner)
    if merges is None or merges:
        return False
    out = _git(cwd, ["cherry", upstream, sha], runner)
    return out is not None and all(line.startswith("- ") for line in out.splitlines())


def holding_branches(cwd, sha, own=None, runner=_default_runner):
    """手元のブランチ（refs/heads/*。worktree の間で共有）のうち、先頭か祖先に sha を持つ物の名前の並び（名前の順。own は除く）。
    読めなければ空（無いとみなし、消さない側に倒す）。--retire が、部署のブランチのほかに部署の先頭を持つ控えのブランチ
    （backup/<ブランチ> など）が在れば、手元にしか無い commit も消えないとみなすのに使う（タスク番号 bc8c0b・d70b23）。"""
    if not sha:
        return []
    out = _git(cwd, ["for-each-ref", "--contains", sha, "--format=%(refname:short)", "refs/heads/"], runner)
    return sorted(x for x in (out or "").splitlines() if x and x != own)


def remote_rev(cwd, branch, runner=_default_runner):
    """origin のそのブランチの先頭の commit を origin に問い合わせて読む（git ls-remote）。ブランチが無ければ None。手元の ref は書かない。"""
    out = _must(["git", "-C", cwd, "ls-remote", "--heads", "origin", f"refs/heads/{branch}"], runner)
    return out.split()[0] if out else None


def remote_heads(cwd, runner=_default_runner):
    """origin のブランチと先頭の commit を origin に問い合わせて読む（git ls-remote --heads）。{ブランチ: commit}。手元の ref は書かない。
    読めなければ GitError。"""
    out = _must(["git", "-C", cwd, "ls-remote", "--heads", "origin"], runner)
    return {ref[len("refs/heads/"):]: sha for sha, ref in (line.split() for line in out.splitlines() if line.strip())
            if ref.startswith("refs/heads/")}


def branch_names(cwd, runner=_default_runner):
    """手元のブランチ（refs/heads/ の下）と、remote を追うブランチ（refs/remotes/<remote>/ の下。<remote>/HEAD は除く）の名前の集まり。
    読めなければ空。remote の名前に / を含むリポジトリは考えない。"""
    out = _git(cwd, ["for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"], runner)
    names = set()
    for ref in (out or "").splitlines():
        if ref.startswith("refs/heads/"):
            names.add(ref[len("refs/heads/"):])
        elif ref.startswith("refs/remotes/"):
            rest = ref[len("refs/remotes/"):].partition("/")[2]
            if rest and rest != "HEAD":
                names.add(rest)
    return names


def clash(names, branch):
    """branch と ref の名前でぶつかる在るブランチの名前（names の中。無ければ None）。ブランチ work が在ると work/x を、work/x が在ると
    work を作れない（git は「cannot lock ref 'refs/heads/work/x': 'refs/heads/work' exists」で断る。2026-11-28 に git 2.43.0 と herdr 0.9.5 で見た）。
    同じ名前はぶつからない（在るブランチを開く）。大文字と小文字は同じとみなす（字の大小を分けないファイルシステムの loose な ref では
    Work と work/x もぶつかる）。"""
    want = branch.casefold()
    return next((n for n in sorted(names) if want.startswith(n.casefold() + "/") or n.casefold().startswith(want + "/")), None)


ASK_BRANCHES = ("work/ask-{}", "work-ask-{}")   # タスクの部署の既定のブランチ名の候補。前から順に、ぶつからない物を使う


def ask_branch(tail, names):
    """タスクの部署の既定のブランチ名（tail はタスク番号の終わり 6 字、names は在るブランチの名前の集まり。branch_names の返し）。
    ASK_BRANCHES の前から、在るブランチとぶつからない（clash）物を選ぶ。どれもぶつかれば最初の物（作る所で git が断り、その訳が出る）。
    前は work/ask-<6 字> に決め打ちで、ブランチ work の在るリポジトリでは部署が立たなかった（my_notes のタスク e77306）。"""
    wants = [f.format(tail) for f in ASK_BRANCHES]
    return next((b for b in wants if not clash(names, b)), wants[0])


def fetch_heads(cwd, branches, runner=_default_runner):
    """origin のそのブランチたちを 1 度に取る（fetch の複数の ref を取る形）。取れなければ GitError。書く口。"""
    _must(["git", "-C", cwd, "fetch", "--quiet", "origin", *branches], runner)


def subjects(cwd, a, b, runner=_default_runner):
    """a..b の commit の「短い id 件名」を新しい順に。読めなければ GitError。"""
    return _must(["git", "-C", cwd, "log", "--format=%h %s", f"{a}..{b}"], runner).splitlines()


def commits_touching(cwd, path, since=None, runner=_default_runner):
    """path（cwd からの相対）を変えた commit の id を新しい順に。since を渡せば since..HEAD の中だけ。読めなければ GitError。"""
    return _must(["git", "-C", cwd, "log", "--format=%H", *([f"{since}..HEAD"] if since else []), "--", path], runner).split()


def changed_paths(cwd, since, path, runner=_default_runner):
    """since から HEAD までに変わった、path（cwd からの相対）の下のファイルの並び（リポジトリのルートからの相対）。読めなければ GitError。
    ASCII でない名前も引用符で囲まずに出させ、名前の付け替えは前の名前も出す（持ち主の設定 core.quotePath・diff.renames に依らない）。"""
    return _must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", since, "HEAD", "--", path],
                 runner).splitlines()


def forked_paths(cwd, base, branch, runner=_default_runner):
    """branch が base から分かれた所から変えたファイルの並び（git diff base...branch。リポジトリのルートからの相対）。読めなければ GitError。"""
    return _must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", f"{base}...{branch}"],
                 runner).splitlines()


def diff_zero(cwd, a, b, runner=_default_runner):
    """a から b への差分を、前後の行を付けずに（-U0）、名前の付け替えを追って（-M）。読めなければ GitError。
    読む側がファイルの名前を「a/」「b/」の後ろから取るので、持ち主の設定（diff.noprefix・core.quotePath）に依らず、
    名前に a/ と b/ を付け、ASCII でない名前も引用符で囲まずに出させる。"""
    return _must(["git", "-C", cwd, "-c", "core.quotePath=false", "diff", "-U0", "--no-color", "--no-ext-diff", "-M",
                  "--src-prefix=a/", "--dst-prefix=b/", a, b], runner)


def blame_line(cwd, rev, path, line, runner=_default_runner):
    """rev の path の line 行目を最後に変えた commit の (id, 件名)。読めなければ (None, None)。"""
    out = _git(cwd, ["blame", "--porcelain", "-L", f"{line},{line}", rev, "--", path], runner) or ""
    lines = out.splitlines()
    sha = lines[0].split()[0] if lines and lines[0].split() else None
    summary = next((x[len("summary "):] for x in lines if x.startswith("summary ")), None)
    return sha, summary


def origin_head(cwd, runner=_default_runner):
    """origin の既定のブランチを指す手元の ref（origin/HEAD が指す先。例 origin/main）。origin/HEAD が無い・git でない時は None。
    手元の ref を読むだけで、origin へは問い合わせない（最後に fetch・push した時の形）。"""
    return _git(cwd, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], runner) or None


def default_branch(cwd, runner=_default_runner):
    """origin の既定のブランチの名前（メインブランチ。例 main）。手元の origin/HEAD を先に、無ければ origin に `git ls-remote --symref origin HEAD`
    で問う（GitHub に限らず、手元の bare リポジトリでも答える）。どちらでも決まらなければ GitError（直し方を添える）。
    メインブランチの名前の元はこれ 1 つにする（会社の形を読む ref の origin/HEAD と同じ物を、部署のブランチを作る元と --land のメインブランチにも使う）。"""
    head = origin_head(cwd, runner)
    if head and head.startswith("origin/"):
        return head.split("/", 1)[1]
    out = _git(cwd, ["ls-remote", "--symref", "origin", "HEAD"], runner) or ""
    for line in out.splitlines():
        if line.startswith("ref: refs/heads/") and line.rstrip().endswith("HEAD"):
            return line[len("ref: refs/heads/"):].split("\t")[0].strip()
    raise GitError(f"{cwd}: origin の既定のブランチを決められない（手元の origin/HEAD が無く、origin も HEAD を答えない。"
                   f"origin にメインブランチを push してから git -C {cwd} remote set-head origin --auto を打つ）")


def file_at(cwd, commit, path, runner=_default_runner):
    """その commit の path（cwd からの相対）の中身。無ければ None。"""
    return _git(cwd, ["show", f"{commit}:./{path}"], runner)


def push(cwd, sha, ref, force=False, runner=_default_runner):
    """origin のブランチ ref を sha にする（git push origin <sha>:refs/heads/<ref>）。書く口。force が偽なら fast-forward でしか進めず、
    origin が先に進んでいれば git が断る（GitError）。"""
    _must(["git", "-C", cwd, "push", "--quiet", "origin", f"{'+' if force else ''}{sha}:refs/heads/{ref}"], runner)


# リベースで、前に手で解いたぶつかりを git に使い直させる（git rerere。rebase は rerere を自動で呼ぶ）。解いた所は index に足す
# 利用者の設定の autoStash・updateRefs は切る（やめたときに作業場を戻す reset が、リベースの間に書かれた字を消さないように。ほかのブランチを動かさないように）
REBASE_OPTS = ["-c", "rerere.enabled=true", "-c", "rerere.autoUpdate=true", "-c", "core.editor=true",
               "-c", "rebase.autoStash=false", "-c", "rebase.updateRefs=false"]


def conflicted(cwd, runner=_default_runner):
    """ぶつかって解けていないファイルの並び（作業場のルートからの道）。"""
    out = _git(cwd, ["diff", "--name-only", "--diff-filter=U"], runner)
    return [x for x in (out or "").splitlines() if x]


def rebase(cwd, onto, runner=_default_runner):
    """今のブランチを onto の上にリベースする（git rebase）。書く口。(リベースできたか, 解けていないファイルの並び)。ぶつかったら途中のまま返す
    （rebase_continue か rebase_abort で終える）。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--quiet", onto])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def rebase_onto(cwd, onto, upstream, tip=None, runner=_default_runner):
    """upstream から tip（省けば今のブランチ）までの commit を onto の上へ写す（git rebase --onto）。書く口。返しは rebase と同じ。
    tip は commit で渡す（ブランチの名前を渡すと、git はそのブランチを cwd で checkout しようとし、ほかの作業場が開いていれば断る）。
    tip を渡せば、cwd はブランチに乗らない HEAD のまま写した先頭に居る。やめれば（rebase_abort）始める前の HEAD に戻る。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--quiet", "--onto", onto, upstream, *([tip] if tip else [])])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def merge_base(cwd, a, b, runner=_default_runner):
    """a と b の分かれ目の commit。無ければ None。"""
    return _git(cwd, ["merge-base", a, b], runner) or None


def merges_clean(cwd, a, b, runner=_default_runner):
    """a と b を merge するとぶつからないか（git merge-tree --write-tree。作業ツリーも ref も替えない）。読めなければ None。"""
    code = runner(["git", "-C", cwd, "merge-tree", "--write-tree", "--name-only", a, b]).returncode
    return {0: True, 1: False}.get(code)


def detach(cwd, sha, runner=_default_runner):
    """cwd（ブランチに乗らない一時の場所）の HEAD を sha に移す（git checkout --detach）。書く口。"""
    _must(["git", "-C", cwd, "checkout", "--quiet", "--detach", sha], runner)


def reset_to(cwd, sha, runner=_default_runner):
    """cwd の今のブランチを sha へ `git reset --keep` で替える。書く口。--keep は、未コミットの変更と替わるファイルが重なれば
    git が断る（GitError。変更は消さない）。"""
    _must(["git", "-C", cwd, "reset", "--quiet", "--keep", sha], runner)


def rebase_continue(cwd, runner=_default_runner):
    """途中のリベースを続ける（ぶつかりを解いて index に足した後）。書く口。返しは rebase と同じ。"""
    p = runner(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--continue"])
    return (True, []) if p.returncode == 0 else (False, conflicted(cwd, runner))


def rebase_abort(cwd, runner=_default_runner):
    """途中のリベースをやめて、リベースする前のブランチに戻す。書く口。"""
    _must(["git", "-C", cwd, *REBASE_OPTS, "rebase", "--abort"], runner)   # rerere を有効にして、途中のぶつかりの記録も消させる


def rebasing(cwd, runner=_default_runner):
    """その作業場がリベースの途中か（.git の rebase-merge か rebase-apply が在る）。"""
    d = _git(cwd, ["rev-parse", "--git-dir"], runner)
    if not d:
        return False
    d = d if os.path.isabs(d) else os.path.join(cwd, d)
    return any(os.path.isdir(os.path.join(d, n)) for n in ("rebase-merge", "rebase-apply"))


def add_path(cwd, path, runner=_default_runner):
    """解いたファイルを index に足す。書く口。"""
    _must(["git", "-C", cwd, "add", "--", path], runner)


def push_rebased(cwd, branch, old, new, runner=_default_runner):
    """リベースしたブランチを origin に出す（origin のブランチが old のままのときだけ上書きする。old が空なら、origin にブランチが無いときだけ作る。
    --force-with-lease）。書く口。"""
    _must(["git", "-C", cwd, "push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{old}", "origin",
           f"{new}:refs/heads/{branch}"], runner)


def drop_remote(cwd, ref, runner=_default_runner):
    """origin のブランチ ref を消す。書く口。もう無ければ何もしない。"""
    if _git(cwd, ["ls-remote", "--exit-code", "--heads", "origin", ref], runner) is None:
        return "absent"
    _must(["git", "-C", cwd, "push", "--quiet", "origin", "--delete", ref], runner)
    return "deleted"


def _holder(source, branch, runner):
    """そのブランチを開いている worktree の場所（無ければ None）。"""
    path = None
    for line in (_git(source, ["worktree", "list", "--porcelain"], runner) or "").splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def advance_branch(source, branch, sha, runner=_default_runner):
    """手元のブランチ branch を sha へ fast-forward だけする。書く口。current（もう同じ）・updated（進めた）・absent（手元にブランチが無い）・
    local_only（手元のブランチにしか無い commit が有るので動かさない）・dirty（ブランチを開いている worktree の書きかけがメインブランチの変更とぶつかるので
    動かさない）のどれか。ブランチを開いている worktree が有れば、そこで git merge --ff-only を打つ（中身もそろえる。書きかけがメインブランチの
    変更に触れなければ進む）。"""
    old = rev(source, f"refs/heads/{branch}", runner)
    if old is None:
        return "absent"
    if old == sha:
        return "current"
    if not _is_ancestor(source, old, sha, runner):
        return "local_only"
    holder = _holder(source, branch, runner)
    if holder is None:
        _must(["git", "-C", source, "update-ref", f"refs/heads/{branch}", sha, old], runner)
        return "updated"
    # ブランチを開いている worktree に書きかけ（未コミットの変更・git に足していないファイル）が有っても、fast-forward を試す。git merge --ff-only は、
    # メインブランチの変更が書きかけのファイルに触れるときだけ何も変えずに断るので、触れない書きかけ（持ち主の日記など）は壊さずに進む（5d75df）
    # 利用者の設定の autoStash は切る（書きかけを退避して戻すときにぶつかると、印と stash が残る）。無視するファイルも上書きしない
    p = runner(["git", "-C", holder, "-c", "merge.autoStash=false", "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", sha])
    return "updated" if p.returncode == 0 else "dirty"


def add_detached(source, path, sha, runner=_default_runner, lock=None):
    """ブランチに乗らない一時の worktree を path に sha で作る（取り込みのときに版を上げる commit を作る場所・機械のツールを走らせる場所）。
    lock を渡せば、作ると同時にその訳で鍵を掛ける（git worktree add --lock --reason。後から lock を打つのと違い、鍵の無い間が無い。
    2026-10-18 に git 2.50 で、作っている途中〔post-checkout のフックの中〕から訳の鍵が在るのを見た）。
    書く口。git の worktree add は、extensions.worktreeConfig が入っていると元の worktree の config.worktree を新しい worktree に
    写すので、source が部署（代表の clone の本社など）なら部署の属性 company.* も載り、一時の場所が同じ名前の部署に見える
    （2026-10-17 に my_notes で --call の間、段取りへの --ask が「名前が 2 つ以上ある」で止まった）。作ったらすぐ消す。git は中身を
    出す前に写すので、出し終えるまでは消せない。その間は部署の一覧と --land の部署探しの側が写しを数えない（tree.copied_from。2026-10-18、タスク番号 596ed5）。
    extensions.worktreeConfig が入っていなければ config --worktree は共通の設定を指すので、そのときは触らない（写しも起きない）。"""
    _must(["git", "-C", source, "worktree", "add", "--quiet", "--detach", *(["--lock", "--reason", lock] if lock else []), path, sha],
          runner)
    if (_git(path, ["config", "--local", "--type=bool", "--get", "extensions.worktreeConfig"], runner) or "") != "true":
        return
    p = runner(["git", "-C", path, "config", "--worktree", "--remove-section", "company"])
    if p.returncode != 0 and worktree_attrs(path, runner, copies=True):   # セクションが無いとき（終了の値 128）は消す物が無い
        runner(["git", "-C", source, "worktree", "remove", "--force", "--force", path])   # 部署に見える場所を残さない
        raise GitError(f"git -C {path} config --worktree --remove-section company: {(p.stderr or p.stdout).strip()[:300]}")


def remove_detached(source, path, runner=_default_runner):
    """add_detached で作った一時の worktree を消す（中の変更ごと。鍵が掛かっていても。場所がもう無ければ git の記録だけを消す）。
    書く口。path は git worktree list の出す形（絶対のパス）で渡す。"""
    _must(["git", "-C", source, "worktree", "remove", "--force", "--force", path], runner)


def remove_worktree(source, path, runner=_default_runner):
    """worktree を消す（--force を付けない。未コミットの変更か git に足していないファイルが在る・鍵が掛かっている物は git が断る〔GitError〕。
    .gitignore に当たる物は場所ごと消える）。書く口。--clean がサブエージェントの作業場を消すのに使う。"""
    _must(["git", "-C", source, "worktree", "remove", path], runner)


def tree_bytes(cwd, ref="HEAD", runner=_default_runner):
    """ref の木に載ったファイル（git が追う物）の大きさの和（バイト）。worktree を 1 つ作ると書き出される量の見積もり。
    読めないときは None。submodule（大きさのフィールドが - の行）は数えない。"""
    p = runner(["git", "-C", cwd, "ls-tree", "-r", "-l", "--full-tree", ref])
    if p.returncode != 0:
        return None
    total = 0
    for line in p.stdout.splitlines():
        size = line.split("\t", 1)[0].split()[-1:]
        if size and size[0].isdigit():
            total += int(size[0])
    return total


def _unquote(text):
    """git が引用符で囲んで出した字（日本語や改行を含むと C の書き方で 8 進に直す。core.quotePath）を元に戻す。囲まれていなければそのまま。"""
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    return codecs.escape_decode(text[1:-1].encode("ascii", "backslashreplace"))[0].decode("utf-8", "replace")


def listed_worktrees(source, runner=_default_runner):
    """source のリポジトリの worktree の並び（git worktree list --porcelain。元の clone 自身も入る）。1 件は {path, head, branch, locked}。
    head は先頭の commit、branch はブランチの名前（ブランチに居なければ None）、locked は鍵の訳（鍵が無ければ None、訳の無い鍵は空の字）。
    読めなければ空。"""
    out, cur = [], None
    for line in (_git(source, ["worktree", "list", "--porcelain"], runner) or "").splitlines():
        if line.startswith("worktree "):
            cur = {"path": _unquote(line[len("worktree "):]), "head": None, "branch": None, "locked": None}
            out.append(cur)
        elif cur is None:
            continue
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):]
        elif line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):]
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = _unquote(line[len("locked "):]) if line.startswith("locked ") else ""
    return out


def on_some_ref(source, sha, prefixes=("refs/heads", "refs/remotes", "refs/company"), runner=_default_runner):
    """sha が、prefixes の下のどれかの ref から辿れるか（その commit がほかに残っているか）。読めなければ偽（残す側に倒す）。"""
    return bool(_git(source, ["for-each-ref", "--count=1", "--format=%(refname)", f"--contains={sha}", *prefixes], runner))


def keep_commit(source, ref, sha, runner=_default_runner):
    """ref を sha に向けて書く（どのブランチにも無い commit を、場所を消した後も辿れるように残す）。書く口。"""
    _must(["git", "-C", source, "update-ref", ref, sha], runner)


def save_changes(cwd, message, runner=_default_runner):
    """cwd の未コミットの変更と git に足していないファイル（.gitignore に当たる物は除く）を、HEAD を親にした commit にして、その id を返す。
    ブランチも HEAD も動かさない（git commit-tree。commit のフックも走らない）。cwd の index は書き換わるので、消す前の場所に使う。
    git stash push -u と違い、ほかの worktree と共有の stash の並びに積まない。書く口。"""
    _must(["git", "-C", cwd, "add", "--all"], runner)
    tree = _must(["git", "-C", cwd, "write-tree"], runner)
    # 作るのは機械なので、作り手の名前は固定する（名前の設定の無い環境でも作れる。人の名前を機械の commit に載せない）
    return _must(["git", "-c", "user.name=works-dispatch", "-c", "user.email=works-dispatch@localhost", "-C", cwd, "commit-tree", tree,
                  "-p", "HEAD", "-m", message], runner)


def commit_all(cwd, message, runner=_default_runner):
    """cwd の変更を全部足して commit し、その commit の id を返す。書く口。"""
    _must(["git", "-C", cwd, "add", "--all"], runner)
    _must(["git", "-C", cwd, "commit", "--quiet", "-m", message], runner)
    return _git(cwd, ["rev-parse", "HEAD"], runner)
